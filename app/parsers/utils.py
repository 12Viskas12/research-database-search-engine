import csv
import io
import os
import re
import shutil
import zipfile

from app.core.config import settings
from app.parsers.text import detect_encoding

DELIMITERS = ",;\t|"
KEY_VALUE = re.compile(r"^\s*([^:=\n]{1,40}?)\s*[:=]\s*(.+?)\s*$")
MAX_CONTAINER_ENTRIES = 2000
MAX_CONTAINER_RATIO = 200
RATIO_MIN_BYTES = 20 * 1024 * 1024


def check_zip_container(
    path: str,
    max_entries: int = MAX_CONTAINER_ENTRIES,
    max_ratio: int = MAX_CONTAINER_RATIO,
):
    archive_size = max(1, os.path.getsize(path)) if path and os.path.exists(path) else 1
    folder = os.path.dirname(path) or "."
    avail = max(0, shutil.disk_usage(folder).free - settings.min_free_disk_bytes)
    try:
        with zipfile.ZipFile(path) as zf:
            infos = zf.infolist()
    except zipfile.BadZipFile as e:
        raise ValueError(f"Corrupted document container: {e}")
    if len(infos) > max_entries:
        raise ValueError(f"Document container has too many entries ({len(infos)})")
    total = 0
    for info in infos:
        fsize = max(0, info.file_size or 0)
        csize = max(1, info.compress_size or 1)
        if fsize > RATIO_MIN_BYTES and fsize / csize > max_ratio:
            raise ValueError("Suspicious compression ratio in document container")
        total += fsize
        if total > avail:
            raise ValueError("Not enough free disk space to unpack document container")
    if total > RATIO_MIN_BYTES and total / archive_size > max_ratio:
        raise ValueError("Suspicious compression ratio in document container")


def safe_duckdb_connect(memory_limit: str = "512MB", threads: int = 2, lock_external: bool = True):
    import duckdb

    con = duckdb.connect(database=":memory:")
    con.execute(f"SET memory_limit = '{memory_limit}';")
    con.execute(f"SET threads = {int(threads)};")
    if lock_external:
        try:
            con.execute("SET enable_external_access = false;")
        except Exception:
            pass
    return con


def detect_delimiter(lines):
    lines = [x for x in lines if x.strip()][:50]
    if len(lines) < 2:
        return None
    for delimiter in DELIMITERS:
        try:
            counts = {len(r) for r in csv.reader(io.StringIO("\n".join(lines)), delimiter=delimiter)}
        except csv.Error:
            continue
        if len(counts) == 1 and counts.pop() >= 2:
            return delimiter
    return None


def scalar(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    return value


def quote_ident(name):
    return '"' + str(name).replace('"', '""') + '"'


__all__ = [
    "DELIMITERS",
    "KEY_VALUE",
    "check_zip_container",
    "detect_delimiter",
    "detect_encoding",
    "quote_ident",
    "safe_duckdb_connect",
    "scalar",
]
