import asyncio
import hashlib
import os
import re
import shutil
import uuid

from app.core.config import settings
from app.db import database
from app.parsers.chain import ChainParser
from app.services import archive_service, audit_service
from app.services.ingestion_service import ingest

MAX_DEPTH = 3


def file_hash(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def stored_path(name):
    ext = os.path.splitext(name)[1].lower()
    if not re.fullmatch(r"\.[a-z0-9]{1,8}", ext):
        ext = ""
    os.makedirs(settings.upload_dir, exist_ok=True)
    return os.path.join(settings.upload_dir, f"{uuid.uuid4().hex}{ext}")


def remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


async def collect(path, name, members, skipped, folders, depth=0, budget=None, password=None):
    if budget is None:
        root_size = max(1, os.path.getsize(path)) if path and os.path.exists(path) else 1
        budget = {
            "entries_left": archive_service.MAX_ARCHIVE_ENTRIES,
            "root_size": root_size,
            "total_extracted": 0,
        }
    kind = await asyncio.to_thread(archive_service.detect, path, name)
    if kind is None:
        members.append((name, path))
        return
    if depth >= MAX_DEPTH:
        skipped.append({"name": name, "reason": f"Archive nesting exceeds limit ({MAX_DEPTH})"})
        if depth > 0:
            await asyncio.to_thread(remove, path)
        return
    tmp = os.path.join(settings.upload_dir, f"x{uuid.uuid4().hex}")
    folders.append(tmp)
    try:
        found, rejected = await asyncio.to_thread(
            archive_service.extract, path, name, tmp, kind, budget, password
        )
    except archive_service.PasswordRequired:
        raise
    except archive_service.ArchiveError as e:
        skipped.append({"name": name, "reason": str(e)})
        if depth > 0:
            await asyncio.to_thread(remove, path)
        return
    if depth > 0:
        await asyncio.to_thread(remove, path)
    skipped.extend({"name": f"{name}/{s['name']}", "reason": s["reason"]} for s in rejected)
    for member in found:
        await collect(
            member["path"], member["name"], members, skipped, folders, depth + 1, budget, password
        )


async def expand(queue, file_id, password=None):
    record = await database.get_file(file_id)
    if record is None:
        return 0
    members, skipped, folders = [], [], []
    count = 0
    try:
        await collect(record["path"], record["name"], members, skipped, folders, 0, None, password)
        if not members:
            reasons = "; ".join(f"{s['name']}: {s['reason']}" for s in skipped[:5])
            await database.set_file_status(file_id, "failed", error=reasons or "Nothing to load")
            return 0
        chain = ChainParser(members)
        title = archive_service.stem_of(record["name"])
        await database.get_pool().execute("UPDATE files SET name = $2 WHERE id = $1", file_id, title)
        await database.set_file_status(file_id, "processing")
        count = await ingest(file_id, chain)
        skipped.extend(chain.skipped)
        if count == 0:
            reasons = "; ".join(f"{s['name']}: {s['reason']}" for s in skipped[:5])
            await database.set_file_status(file_id, "failed", error=reasons or "No rows found")
            return 0
        await database.set_file_status(file_id, "done", rows_count=count)
        await database.get_pool().execute("UPDATE files SET path = '' WHERE id = $1", file_id)
        await asyncio.to_thread(remove, record["path"])
    except archive_service.PasswordRequired as e:
        await database.set_file_status(file_id, "password", error=str(e))
        return 0
    except Exception as e:
        await database.set_file_status(file_id, "failed", error=str(e))
        raise
    finally:
        for folder in folders:
            await asyncio.to_thread(shutil.rmtree, folder, True)
    await audit_service.log(
        None, "archive_expanded", name="system", file=file_id,
        members=len(members), skipped=len(skipped), rows=count,
    )
    return count


async def register_archive(queue, path, name, sha=None):
    target = stored_path(name)
    if target != path:
        await asyncio.to_thread(shutil.move, path, target)
    file_id = await database.create_file(name, target, sha)
    await database.set_file_status(file_id, "extracting")
    await queue.enqueue_job("expand_archive", file_id)
    return file_id
