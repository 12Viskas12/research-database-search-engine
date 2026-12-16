import asyncio
import http.client
import ipaddress
import os
import re
import shutil
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from email.message import Message

from app.core.config import settings
from app.db import database

CHUNK = 1024 * 1024
MAX_REDIRECTS = 8
TIMEOUT = 30
MAX_DOWNLOAD_SECONDS = 21600
AGENT = "Mozilla/5.0 (compatible; viskas-fetch)"


class DownloadError(Exception):
    pass


def check_host(host):
    if not host:
        raise DownloadError("Host not found")
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        raise DownloadError("Host not found")
    if not infos:
        raise DownloadError("Host not found")
    verified_ips = []
    for info in infos:
        try:
            raw_ip = info[4][0].split("%")[0]
            address = ipaddress.ip_address(raw_ip)
        except ValueError:
            raise DownloadError("This address is not allowed")
        if address.version == 6 and address.ipv4_mapped:
            address = address.ipv4_mapped
        if (
            not address.is_global
            or address.is_private
            or address.is_loopback
            or address.is_link_local
            or address.is_reserved
            or address.is_multicast
            or address.is_unspecified
        ):
            raise DownloadError("This address is not allowed")
        verified_ips.append(raw_ip)
    return verified_ips[0]


def check_url(url):
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise DownloadError("Only http and https links are supported")
    check_host(parts.hostname)


class SafeHTTPConnection(http.client.HTTPConnection):
    def connect(self):
        ip = check_host(self.host)
        self.sock = socket.create_connection((ip, self.port), self.timeout, self.source_address)
        if self._tunnel_host:
            check_host(self._tunnel_host)
            self._tunnel()


class SafeHTTPSConnection(http.client.HTTPSConnection):
    def connect(self):
        ip = check_host(self.host)
        sock = socket.create_connection((ip, self.port), self.timeout, self.source_address)
        server_hostname = self.host
        if self._tunnel_host:
            self.sock = sock
            check_host(self._tunnel_host)
            self._tunnel()
            server_hostname = self._tunnel_host
        self.sock = self._context.wrap_socket(sock, server_hostname=server_hostname)


class SafeHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(SafeHTTPConnection, req)


class SafeHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self):
        super().__init__(context=ssl.create_default_context())

    def https_open(self, req):
        return self.do_open(SafeHTTPSConnection, req, context=self._context)


class Redirects(urllib.request.HTTPRedirectHandler):
    max_redirections = MAX_REDIRECTS

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(urllib.parse.urljoin(req.full_url, newurl))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def filename_from(response, url):
    header = response.headers.get("Content-Disposition", "")
    if header:
        message = Message()
        message["content-disposition"] = header
        name = message.get_filename()
        if name:
            return os.path.basename(urllib.parse.unquote(name))
    path = urllib.parse.urlsplit(response.geturl() or url).path
    name = os.path.basename(urllib.parse.unquote(path))
    return name or "download"


def clean_name(name):
    name = re.sub(r"[\x00-\x1f\\/]", "_", name).strip(" .") or "download"
    return name[-200:]


def _drop(path):
    try:
        os.remove(path)
    except OSError:
        pass


def fetch(url, dest_dir, on_progress):
    check_url(url)
    opener = urllib.request.build_opener(SafeHTTPHandler, SafeHTTPSHandler, Redirects)
    request = urllib.request.Request(url, headers={"User-Agent": AGENT})
    os.makedirs(dest_dir, exist_ok=True)
    min_free = settings.min_free_disk_bytes
    if shutil.disk_usage(dest_dir).free <= min_free:
        raise DownloadError("Not enough free disk space on the server")
    tmp = os.path.join(dest_dir, f"{uuid.uuid4().hex}.part")
    started = time.monotonic()
    try:
        with opener.open(request, timeout=TIMEOUT) as response, open(tmp, "wb") as out:
            name = clean_name(filename_from(response, url))
            total = int(response.headers.get("Content-Length") or 0)
            if total > 0 and shutil.disk_usage(dest_dir).free - total <= min_free:
                raise DownloadError("Not enough free disk space for remote file")
            done = 0
            while chunk := response.read(CHUNK):
                if shutil.disk_usage(dest_dir).free - len(chunk) <= min_free:
                    raise DownloadError("Not enough free disk space on the server")
                done += len(chunk)
                if time.monotonic() - started > MAX_DOWNLOAD_SECONDS:
                    raise DownloadError("Download timed out")
                out.write(chunk)
                on_progress(done, total)
            if done == 0:
                raise DownloadError("Downloaded file is empty")
    except DownloadError:
        _drop(tmp)
        raise
    except (urllib.error.URLError, OSError, ValueError) as e:
        _drop(tmp)
        raise DownloadError(f"Download failed: {e}")
    except BaseException:
        _drop(tmp)
        raise
    return tmp, name


async def run(file_id, url):
    loop = asyncio.get_running_loop()
    state = {"last": -1}

    def on_progress(done, total):
        percent = min(99, done * 100 // total) if total else 0
        if percent != state["last"]:
            state["last"] = percent
            asyncio.run_coroutine_threadsafe(database.set_file_progress(file_id, percent), loop)

    return await asyncio.to_thread(fetch, url, settings.upload_dir, on_progress)
