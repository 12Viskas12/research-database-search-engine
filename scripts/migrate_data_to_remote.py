#!/usr/bin/env python3
import asyncio
import io
import sys
from pathlib import Path

import asyncpg

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.core.config import settings

LOCAL_URL = settings.database_url
REMOTE_URL = settings.data_database_url
BATCH_SIZE = 10000


async def migrate():
    if not REMOTE_URL:
        raise SystemExit("DATA_DATABASE_URL is not set")

    lpool = await asyncpg.create_pool(LOCAL_URL, min_size=1, max_size=4)
    rpool = await asyncpg.create_pool(REMOTE_URL, min_size=1, max_size=4)

    # 1. Copy blocks table
    blocks = await lpool.fetch(
        "SELECT file_id, block_no, rows_count, raw_size, codec, bloom, payload FROM blocks"
    )
    if blocks:
        print(f"[migrate] Copying {len(blocks)} compressed blocks to remote DB...")
        async with rpool.acquire() as rconn:
            await rconn.executemany(
                "INSERT INTO blocks (file_id, block_no, rows_count, raw_size, codec, bloom, payload) "
                "VALUES ($1, $2, $3, $4, $5, $6, $7) ON CONFLICT (file_id, block_no) DO NOTHING",
                [tuple(b) for b in blocks],
            )

    # 2. Stream records.data in batches and clear local JSONB payload
    last_id = 0
    total = 0
    while True:
        rows = await lpool.fetch(
            "SELECT id, file_id, data::text AS data_text FROM records "
            "WHERE id > $1 AND data <> '{}'::jsonb ORDER BY id LIMIT $2",
            last_id,
            BATCH_SIZE,
        )
        if not rows:
            break

        buf = io.BytesIO()
        ids = []
        for r in rows:
            ids.append(r["id"])
            esc = (
                r["data_text"]
                .replace("\\", "\\\\")
                .replace("\t", "\\t")
                .replace("\n", "\\n")
                .replace("\r", "\\r")
            )
            buf.write(f"{r['id']}\t{r['file_id']}\t{esc}\n".encode("utf-8"))
        buf.seek(0)
        last_id = ids[-1]

        async with rpool.acquire() as rconn:
            async with rconn.transaction():
                await rconn.execute("SET LOCAL synchronous_commit = off")
                await rconn.execute(
                    "CREATE TEMP TABLE IF NOT EXISTS tmp_mig (id BIGINT, file_id INT, data JSONB) ON COMMIT DELETE ROWS"
                )
                await rconn.copy_to_table(
                    "tmp_mig",
                    source=buf,
                    columns=("id", "file_id", "data"),
                    format="text",
                )
                await rconn.execute(
                    "INSERT INTO records_data (id, file_id, data) SELECT id, file_id, data FROM tmp_mig "
                    "ON CONFLICT (id) DO NOTHING"
                )

        async with lpool.acquire() as lconn:
            await lconn.execute("SET LOCAL synchronous_commit = off")
            await lconn.execute(
                "UPDATE records SET data = '{}'::jsonb WHERE id = ANY($1::bigint[])",
                ids,
            )

        total += len(ids)
        if total % 50000 == 0:
            print(f"[migrate] Migrated {total} rows (last_id={last_id})...", flush=True)

    print(f"[migrate] Completed! Total migrated rows: {total}", flush=True)
    await lpool.close()
    await rpool.close()


if __name__ == "__main__":
    asyncio.run(migrate())
