import bz2
import gzip
import hashlib
import lzma
import os
import resource
import shutil
import subprocess
import tarfile
import uuid
import zipfile
from contextlib import ExitStack

from app.core.config import settings
from app.parsers.factory import PARSERS

CHUNK = 1024 * 1024
MAX_NAME = 255
MAX_ARCHIVE_ENTRIES = int(os.getenv("MAX_ARCHIVE_ENTRIES", str(settings.max_archive_entries)))
MIN_FREE_DISK_BYTES = int(os.getenv("MIN_FREE_DISK_BYTES", str(settings.min_free_disk_bytes)))
MAX_ARCHIVE_RATIO = int(os.getenv("MAX_ARCHIVE_RATIO", str(settings.max_archive_ratio)))
RATIO_THRESHOLD_BYTES = 50 * 1024 * 1024
TOOL_TIMEOUT = 1800
TAR_SUFFIXES = (".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tbz", ".tar.xz", ".txz", ".tar")
SINGLE = {".gz": gzip.open, ".bz2": bz2.open, ".xz": lzma.open}
ZIP_SUFFIXES = (".zip", ".zipx", ".cbz", ".jar", ".war")
TOOL_SUFFIXES = (
    ".rar", ".cbr", ".cab", ".iso", ".lzh", ".lha", ".arj", ".ace", ".cpio", ".deb", ".rpm",
    ".xar", ".sit", ".sitx", ".wim", ".dmg", ".img", ".z", ".zst", ".lz4", ".lz", ".tar.zst",
    ".tzst", ".tar.lz", ".tar.z", ".tar.lz4",
)
MAGIC = (
    (b"Rar!\x1a\x07", "tool"),
    (b"MSCF", "tool"),
    (b"\x28\xb5\x2f\xfd", "tool"),
    (b"\x04\x22\x4d\x18", "tool"),
    (b"\x1f\x9d", "tool"),
    (b"7z\xbc\xaf\x27\x1c", "7z"),
    (b"PK\x03\x04", "zip"),
    (b"\x1f\x8b", "single"),
    (b"BZh", "single"),
    (b"\xfd7zXZ\x00", "single"),
)
TOOLS = (
    ("unar", lambda exe, src, out, pw: [exe, "-no-directory", "-quiet", "-no-recursion", *(["-password", pw] if pw else []), "-output-directory", out, "--", src]),
    ("7zz", lambda exe, src, out, pw: [exe, "x", "-y", f"-p{pw}" if pw else "-p-", f"-o{out}", "--", src]),
    ("7z", lambda exe, src, out, pw: [exe, "x", "-y", f"-p{pw}" if pw else "-p-", f"-o{out}", "--", src]),
    ("bsdtar", lambda exe, src, out, pw: [exe, "-xf", src, "-C", out]),
)


class ArchiveError(Exception):
    pass


class PasswordRequired(ArchiveError):
    def __init__(self, wrong=False):
        super().__init__("Wrong password" if wrong else "Password required")
        self.wrong = wrong


def password_error(text):
    lowered = text.lower()
    return any(word in lowered for word in ("password", "passphrase", "encrypted", "decrypt"))


def available_disk_bytes(path):
    target = path if os.path.isdir(path) else (os.path.dirname(path) or ".")
    if not os.path.exists(target):
        target = settings.upload_dir if os.path.exists(settings.upload_dir) else "/"
    return max(0, shutil.disk_usage(target).free - MIN_FREE_DISK_BYTES)


def ensure_disk_space(path, needed=0):
    if available_disk_bytes(path) <= needed:
        raise ArchiveError("Not enough free disk space on the server to extract archive")


def check_ratio(extracted_bytes, compressed_bytes):
    if extracted_bytes > RATIO_THRESHOLD_BYTES:
        base = max(compressed_bytes, 1024)
        if extracted_bytes / base > MAX_ARCHIVE_RATIO:
            raise ArchiveError("Suspicious compression ratio (archive bomb detected)")


def _set_tool_limits(max_bytes):
    limit = max(1024 * 1024, int(max_bytes))
    try:
        resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
    except (ValueError, OSError):
        pass
    try:
        resource.setrlimit(resource.RLIMIT_CPU, (TOOL_TIMEOUT, TOOL_TIMEOUT))
    except (ValueError, OSError):
        pass


def kind_of(name):
    name = (name or "").lower()
    if name.endswith(ZIP_SUFFIXES):
        return "zip"
    if name.endswith(".7z"):
        return "7z"
    if name.endswith(TAR_SUFFIXES):
        return "tar"
    if name.endswith(TOOL_SUFFIXES):
        return "tool"
    if name.endswith(tuple(SINGLE)):
        return "single"
    return None


def stem_of(name):
    lowered = (name or "").lower()
    suffixes = sorted((*TAR_SUFFIXES, *TOOL_SUFFIXES, *ZIP_SUFFIXES, ".7z", *SINGLE), key=len, reverse=True)
    for suffix in suffixes:
        if lowered.endswith(suffix) and len(name) > len(suffix):
            return name[: -len(suffix)]
    return os.path.splitext(name)[0] or name


def magic_of(path):
    try:
        with open(path, "rb") as f:
            head = f.read(8)
    except OSError:
        return None
    for prefix, kind in MAGIC:
        if head.startswith(prefix):
            return kind
    return None


def sniff(path):
    if zipfile.is_zipfile(path):
        return "zip"
    try:
        import py7zr

        if py7zr.is_7zfile(path):
            return "7z"
    except ImportError:
        pass
    if tarfile.is_tarfile(path):
        return "tar"
    return magic_of(path)


def detect(path, name):
    kind = kind_of(name)
    if kind in ("zip", "7z", "tar") and sniff(path) is None:
        return "tool" if magic_of(path) == "tool" else None
    if kind or os.path.splitext(name or "")[1].lower() in PARSERS:
        return kind
    return sniff(path)


def safe_relpath(name):
    parts = [p for p in name.replace("\\", "/").split("/") if p not in ("", ".", "..")]
    return "/".join(parts)


def zip_name(info):
    name = info.filename
    if not info.flag_bits & 0x800:
        try:
            name = name.encode("cp437").decode("cp866")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    return name


class Entry:
    def __init__(self, name, opener, encrypted=False):
        self.name = name
        self.opener = opener
        self.encrypted = encrypted


class Reader:
    def __init__(self, path, name, stack, max_entries=MAX_ARCHIVE_ENTRIES, password=None):
        self.path = path
        self.name = name
        self.stack = stack
        self.max_entries = max_entries
        self.password = password
        self.archive_size = max(1, os.path.getsize(path)) if path and os.path.exists(path) else 1

    def entries(self):
        raise NotImplementedError


class ZipReader(Reader):
    def entries(self):
        try:
            zf = self.stack.enter_context(zipfile.ZipFile(self.path))
        except zipfile.BadZipFile:
            raise ArchiveError("Corrupted ZIP archive")
        all_infos = zf.infolist()
        if len(all_infos) > self.max_entries:
            raise ArchiveError(f"Archive contains too many entries (limit {self.max_entries})")
        infos = [i for i in all_infos if not i.is_dir()]
        avail = available_disk_bytes(self.path)
        total_declared = 0
        for info in infos:
            fsize = max(0, info.file_size or 0)
            csize = max(1, info.compress_size or 1)
            check_ratio(fsize, csize)
            total_declared += fsize
            if total_declared > avail:
                raise ArchiveError("Not enough free disk space on the server to extract archive")
        check_ratio(total_declared, self.archive_size)
        if any(i.compress_type not in (0, 8, 12, 14) for i in infos):
            yield from ToolReader(
                self.path, self.name, self.stack, self.max_entries, self.password
            ).entries()
            return
        if any(i.flag_bits & 1 for i in infos):
            if not self.password:
                raise PasswordRequired()
            zf.setpassword(self.password.encode("utf-8"))
        for info in infos:
            yield Entry(zip_name(info), lambda i=info: zf.open(i))


class TarReader(Reader):
    def entries(self):
        try:
            tf = self.stack.enter_context(tarfile.open(self.path, "r:*"))
        except (tarfile.TarError, EOFError, OSError):
            raise ArchiveError("Corrupted TAR archive")
        scanned = 0
        total_declared = 0
        avail = available_disk_bytes(self.path)
        for member in tf:
            scanned += 1
            if scanned > self.max_entries:
                raise ArchiveError(f"Archive contains too many entries (limit {self.max_entries})")
            if member.isfile():
                msize = max(0, member.size or 0)
                total_declared += msize
                if total_declared > avail:
                    raise ArchiveError("Not enough free disk space on the server to extract archive")
                check_ratio(total_declared, self.archive_size)
                yield Entry(member.name, lambda m=member: tf.extractfile(m))


class SingleReader(Reader):
    def entries(self):
        opener = SINGLE.get(os.path.splitext(self.name.lower())[1])
        if opener is None:
            with open(self.path, "rb") as fh:
                head = fh.read(6)
            opener = bz2.open if head.startswith(b"BZh") else lzma.open if head.startswith(b"\xfd7z") else gzip.open
        name = os.path.splitext(os.path.basename(self.name))[0] or "data"
        yield Entry(name, lambda: opener(self.path, "rb"))


class SevenZipReader(Reader):
    def entries(self):
        import py7zr

        tmp = os.path.join(os.path.dirname(self.path), f"x{uuid.uuid4().hex}")
        os.makedirs(tmp)
        self.stack.callback(shutil.rmtree, tmp, True)
        avail = available_disk_bytes(tmp)
        try:
            with py7zr.SevenZipFile(self.path, password=self.password or None) as z:
                if z.needs_password() and not self.password:
                    raise PasswordRequired()
                info_list = z.list()
                if len(info_list) > self.max_entries:
                    raise ArchiveError(f"Archive contains too many entries (limit {self.max_entries})")
                total_uncompressed = 0
                for info in info_list:
                    norm = info.filename.replace("\\", "/")
                    if norm.startswith("/") or ".." in norm.split("/"):
                        raise ArchiveError("Archive contains unsafe path")
                    if not info.is_directory:
                        u_size = max(0, info.uncompressed or 0)
                        c_size = max(1, info.compressed or self.archive_size)
                        check_ratio(u_size, c_size)
                        total_uncompressed += u_size
                        if total_uncompressed > avail:
                            raise ArchiveError("Not enough free disk space on the server to extract archive")
                check_ratio(total_uncompressed, self.archive_size)
                z.extractall(path=tmp)
        except ArchiveError:
            raise
        except Exception as e:
            if "password" in type(e).__name__.lower() or password_error(str(e)):
                raise PasswordRequired(wrong=bool(self.password))
            if self.password and "crc" in (type(e).__name__ + str(e)).lower():
                raise PasswordRequired(wrong=True)
            raise ArchiveError(f"Cannot read 7z archive: {e}")
        root = os.path.realpath(tmp)
        actual_files = 0
        actual_bytes = 0
        for base, _, files in os.walk(tmp):
            for name in files:
                full = os.path.join(base, name)
                if os.path.islink(full) or not os.path.realpath(full).startswith(root + os.sep):
                    continue
                actual_files += 1
                if actual_files > self.max_entries:
                    raise ArchiveError(f"Archive contains too many entries (limit {self.max_entries})")
                actual_bytes += os.path.getsize(full)
                ensure_disk_space(tmp)
                check_ratio(actual_bytes, self.archive_size)
                yield Entry(os.path.relpath(full, tmp), lambda p=full: open(p, "rb"))


class ToolReader(Reader):
    def entries(self):
        tmp = os.path.join(os.path.dirname(self.path), f"x{uuid.uuid4().hex}")
        os.makedirs(tmp)
        self.stack.callback(shutil.rmtree, tmp, True)
        ensure_disk_space(tmp)
        avail = available_disk_bytes(tmp)
        tried = False
        error = ""
        for tool, build in TOOLS:
            exe = shutil.which(tool)
            if not exe:
                continue
            tried = True
            try:
                result = subprocess.run(
                    build(exe, self.path, tmp, self.password),
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    errors="replace",
                    timeout=TOOL_TIMEOUT,
                    preexec_fn=lambda: _set_tool_limits(avail),
                )
            except subprocess.TimeoutExpired:
                shutil.rmtree(tmp, True)
                raise ArchiveError("Archive extraction timed out")
            if result.returncode == 0 and any(files for _, _, files in os.walk(tmp)):
                break
            output = f"{result.stderr}\n{result.stdout}"
            if password_error(output):
                raise PasswordRequired(wrong=bool(self.password))
            error = (result.stderr or result.stdout).strip().splitlines()[-1:] or [""]
            error = error[0]
            shutil.rmtree(tmp, True)
            os.makedirs(tmp)
        else:
            if not tried:
                raise ArchiveError("No extraction tool installed on the server")
            raise ArchiveError(f"Cannot read archive: {error or 'unknown error'}")
        root = os.path.realpath(tmp)
        actual_files = 0
        actual_bytes = 0
        for base, _, files in os.walk(tmp):
            for name in files:
                full = os.path.join(base, name)
                if os.path.islink(full) or not os.path.realpath(full).startswith(root + os.sep):
                    continue
                actual_files += 1
                if actual_files > self.max_entries:
                    raise ArchiveError(f"Archive contains too many entries (limit {self.max_entries})")
                actual_bytes += os.path.getsize(full)
                ensure_disk_space(tmp)
                check_ratio(actual_bytes, self.archive_size)
                yield Entry(os.path.relpath(full, tmp), lambda p=full: open(p, "rb"))


READERS = {
    "zip": ZipReader,
    "tar": TarReader,
    "7z": SevenZipReader,
    "single": SingleReader,
    "tool": ToolReader,
}


def write_member(entry, dest_dir, ext, archive_size=1, prev_extracted=0):
    target = os.path.join(dest_dir, f"{uuid.uuid4().hex}{ext}")
    digest = hashlib.sha256()
    written = 0
    try:
        with entry.opener() as src, open(target, "wb") as out:
            while chunk := src.read(CHUNK):
                ensure_disk_space(dest_dir, len(chunk))
                written += len(chunk)
                check_ratio(prev_extracted + written, archive_size)
                digest.update(chunk)
                out.write(chunk)
    except ArchiveError:
        try:
            os.remove(target)
        except OSError:
            pass
        raise
    except Exception as e:
        try:
            os.remove(target)
        except OSError:
            pass
        raise ArchiveError(f"Extraction failed: {e}")
    return target, digest.hexdigest(), written


def extract(path, name, dest_dir, kind=None, budget=None, password=None):
    kind = kind or detect(path, name)
    if kind is None:
        raise ArchiveError("Not a supported archive")
    os.makedirs(dest_dir, exist_ok=True)
    ensure_disk_space(dest_dir)
    archive_size = max(1, os.path.getsize(path)) if path and os.path.exists(path) else 1
    if budget is None:
        budget = {
            "entries_left": MAX_ARCHIVE_ENTRIES,
            "root_size": archive_size,
            "total_extracted": 0,
        }
    if budget["entries_left"] <= 0:
        raise ArchiveError(f"Archive contains too many entries (limit {MAX_ARCHIVE_ENTRIES})")
    members, skipped = [], []
    with ExitStack() as stack:
        try:
            reader = READERS[kind](
                path, name, stack, max_entries=budget["entries_left"], password=password
            )
            for entry in reader.entries():
                budget["entries_left"] -= 1
                if budget["entries_left"] < 0:
                    raise ArchiveError(f"Archive contains too many entries (limit {MAX_ARCHIVE_ENTRIES})")
                rel = safe_relpath(entry.name)[-MAX_NAME:]
                parts = rel.split("/")
                base = parts[-1] if rel else ""
                if not base or base.startswith(".") or "__MACOSX" in parts:
                    continue
                ext = os.path.splitext(base)[1].lower()
                if kind != "single" and ext not in PARSERS and kind_of(base) is None:
                    skipped.append({"name": rel, "reason": "Unsupported file type"})
                    continue
                target, sha, written = write_member(
                    entry,
                    dest_dir,
                    ext,
                    archive_size=min(archive_size, budget["root_size"]),
                    prev_extracted=budget["total_extracted"],
                )
                budget["total_extracted"] += written
                members.append({"name": rel, "path": target, "sha256": sha})
        except Exception as e:
            for item in members:
                try:
                    os.remove(item["path"])
                except OSError:
                    pass
            if password and kind == "zip" and not isinstance(e, PasswordRequired) and (
                isinstance(e, RuntimeError) or "password" in str(e).lower() or "crc" in str(e).lower()
            ):
                raise PasswordRequired(wrong=True)
            raise
    return members, skipped
