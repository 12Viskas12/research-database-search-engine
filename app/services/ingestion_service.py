import asyncio
from collections import Counter
import io
import json
import os
import time
from itertools import islice

from app.core.config import settings
from app.db import database
from app.services import normalize, vocab_service
from app.services.cleaner import clean_rows

BATCH = 25000
CHUNK_ROWS = 50000
SEEN_CAP = 2_000_000
BYTES_PER_ROW = 60
MIN_PER_WORKER = 25000
RECHECK = 2
VOCAB_FLUSH_WORDS = 150_000
MAX_SEARCH_TEXT = 250_000


def _build(file_id, rows):
    cleaned = clean_rows(rows)
    records = []
    for data in cleaned:
        extra = normalize.index_extra(data.values())
        text = " ".join((*data.values(), extra)).strip() if extra else " ".join(data.values())
        if len(text) > MAX_SEARCH_TEXT:
            text = text[:MAX_SEARCH_TEXT]
        records.append((file_id, data, text))
    return records


class Progress:
    def __init__(self, file_id):
        self.file_id = file_id
        self.last = -1

    async def set(self, fraction):
        percent = max(self.last, min(99, int(fraction * 100)))
        if percent != self.last:
            self.last = percent
            await database.set_file_progress(self.file_id, percent)


class Source:
    def __init__(self, file_id, parser):
        self.file_id = file_id
        self.parser = parser
        self.rows = iter(parser.rows() if hasattr(parser, "rows") else parser)
        self.seen = set()
        self.lock = asyncio.Lock()
        self.finished = False

    def pull(self):
        while True:
            rows = list(islice(self.rows, CHUNK_ROWS))
            if not rows:
                return None
            records = []
            for record in _build(self.file_id, rows):
                if len(self.seen) < SEEN_CAP:
                    key = hash(record[2])
                    if key in self.seen:
                        continue
                    self.seen.add(key)
                records.append(record)
            if records:
                return records

    async def next(self):
        async with self.lock:
            if self.finished:
                return None
            chunk = await asyncio.to_thread(self.pull)
            if chunk is None:
                self.finished = True
            return chunk

    @property
    def fraction(self):
        return getattr(self.parser, "progress", 0.0)


def cpu_count():
    try:
        return len(os.sched_getaffinity(0))
    except AttributeError:
        return os.cpu_count() or 1


def pick_workers(total, cpu, active, free, cap):
    by_size = max(1, total // MIN_PER_WORKER)
    by_cpu = max(1, cpu // max(1, active))
    return max(1, min(by_size, by_cpu, max(1, free - 1), cap))


class Governor:
    def __init__(self, total, cap):
        self.total = total
        self.cap = cap
        self.value = 1
        self.stamp = None

    async def allowed(self):
        now = time.monotonic()
        if self.stamp is None or now - self.stamp >= RECHECK:
            self.stamp = now
            pool = database.get_pool()
            active = await pool.fetchval("SELECT count(*) FROM files WHERE status = 'processing'")
            try:
                free = pool.get_max_size() - (pool.get_size() - pool.get_idle_size())
            except AttributeError:
                free = self.cap + 1
            self.value = pick_workers(self.total, cpu_count(), active or 1, free, self.cap)
        return self.value


def _serialize_batch(part):
    """Serialize data dict → JSON string for COPY (asyncpg COPY binary has no jsonb encoder)."""
    return [
        (file_id, json.dumps(data, default=str, ensure_ascii=False), search_text)
        for file_id, data, search_text in part
    ]


async def _insert_batch(part):
    rows = await asyncio.to_thread(_serialize_batch, part)
    if not database.has_remote_data():
        def _make_copy_data(rows):
            buf = io.BytesIO()
            for file_id, data_json, search_text in rows:
                data_esc = data_json.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")
                text_esc = search_text.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")
                buf.write(f"{file_id}\t{data_esc}\t{text_esc}\n".encode("utf-8"))
            buf.seek(0)
            return buf

        copy_data = await asyncio.to_thread(_make_copy_data, rows)
        async with database.get_pool().acquire() as conn:
            async with conn.transaction():
                await conn.execute("SET LOCAL synchronous_commit = off")
                await conn.copy_to_table(
                    "records",
                    source=copy_data,
                    columns=("file_id", "data", "search_text"),
                    format="text",
                    schema_name="public",
                )
        return

    async with database.get_pool().acquire() as conn:
        id_rows = await conn.fetch(
            "SELECT nextval('records_id_seq') AS id FROM generate_series(1, $1)",
            len(rows),
        )
        ids = [r["id"] for r in id_rows]

        def _make_split_buffers(ids, rows):
            local_buf = io.BytesIO()
            remote_buf = io.BytesIO()
            for rec_id, (file_id, data_json, search_text) in zip(ids, rows):
                data_esc = data_json.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")
                text_esc = search_text.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")
                local_buf.write(f"{rec_id}\t{file_id}\t{{}}\t{text_esc}\n".encode("utf-8"))
                remote_buf.write(f"{rec_id}\t{file_id}\t{data_esc}\n".encode("utf-8"))
            local_buf.seek(0)
            remote_buf.seek(0)
            return local_buf, remote_buf

        local_buf, remote_buf = await asyncio.to_thread(_make_split_buffers, ids, rows)
        async with database.get_data_pool().acquire() as dconn:
            async with dconn.transaction():
                await dconn.execute("SET LOCAL synchronous_commit = off")
                await dconn.copy_to_table(
                    "records_data",
                    source=remote_buf,
                    columns=("id", "file_id", "data"),
                    format="text",
                    schema_name="public",
                )
        async with conn.transaction():
            await conn.execute("SET LOCAL synchronous_commit = off")
            await conn.copy_to_table(
                "records",
                source=local_buf,
                columns=("id", "file_id", "data", "search_text"),
                format="text",
                schema_name="public",
            )


async def _worker(index, file_id, source, progress, governor, counter, vocab_buf, vocab_lock):
    while not source.finished:
        if index >= await governor.allowed():
            await asyncio.sleep(0.5)
            continue
        chunk = await source.next()
        if chunk is None:
            return
        for i in range(0, len(chunk), BATCH):
            await _insert_batch(chunk[i : i + BATCH])
        counter[0] += len(chunk)
        local_counts = await asyncio.to_thread(
            vocab_service.count_texts, [r[2] for r in chunk]
        )
        flush_counts = None
        async with vocab_lock:
            vocab_buf.update(local_counts)
            if len(vocab_buf) >= VOCAB_FLUSH_WORDS:
                flush_counts = vocab_buf.copy()
                vocab_buf.clear()
        if flush_counts:
            await vocab_service.write_counts(flush_counts)
        await progress.set(source.fraction)


async def ingest(file_id, parser):
    pool = database.get_pool()
    await pool.execute("DELETE FROM records WHERE file_id = $1", file_id)
    if database.has_remote_data():
        await database.get_data_pool().execute(
            "DELETE FROM records_data WHERE file_id = $1", file_id
        )
    source = Source(file_id, parser)
    cap = min(4, max(1, getattr(settings, "ingest_workers_max", 8)))
    size = getattr(parser, "size", 0)
    governor = Governor(max(1, size // BYTES_PER_ROW) if size else CHUNK_ROWS, cap)
    progress = Progress(file_id)
    counter = [0]
    vocab_buf = Counter()
    vocab_lock = asyncio.Lock()
    tasks = [
        asyncio.create_task(
            _worker(i, file_id, source, progress, governor, counter, vocab_buf, vocab_lock)
        )
        for i in range(cap)
    ]
    try:
        await asyncio.gather(*tasks)
        if vocab_buf:
            await vocab_service.write_counts(vocab_buf)
    except BaseException:
        source.finished = True
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await pool.execute("DELETE FROM records WHERE file_id = $1", file_id)
        raise
    return counter[0]
