from contextlib import asynccontextmanager
import hmac
import ipaddress
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from app.core import logs
from app.core.config import settings
from app.core.redis_client import close_redis, get_redis
from app.db import database
from app.routers import admin, auth, compress, files, pages, search, volumes
from app.services import auth_service, metrics_service, vocab_service

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def _same_origin(request: Request) -> bool:
    sec_site = request.headers.get("sec-fetch-site", "").lower()
    if sec_site and sec_site not in ("same-origin", "none"):
        return False
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
    allowed_hosts = {h.strip().lower() for h in host.split(",") if h.strip()}
    if settings.site_url:
        parsed_site = urlsplit(settings.site_url)
        if parsed_site.netloc:
            allowed_hosts.add(parsed_site.netloc.lower())
    for header in ("origin", "referer"):
        val = request.headers.get(header)
        if val:
            parsed = urlsplit(val)
            if not parsed.netloc or (allowed_hosts and parsed.netloc.lower() not in allowed_hosts):
                return False
            break
    return True


def _is_internal_ip(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
        return addr.is_loopback or addr.is_private
    except ValueError:
        return False


async def backfill_vocab():
    try:
        if await vocab_service.needs_rebuild():
            redis = await get_redis()
            await redis.enqueue_job("rebuild_vocab", _job_id="rebuild_vocab_startup")
    except Exception:
        pass


@asynccontextmanager
async def lifespan(app):
    await database.init_pool()
    await auth_service.bootstrap_admin()
    await backfill_vocab()
    yield
    await close_redis()
    await database.close_pool()


logs.setup()
app = FastAPI(
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


@app.middleware("http")
async def security_and_ip_guard(request: Request, call_next):
    path = request.url.path
    if path not in ("/health", "/metrics"):
        ip = request.client.host if request.client else ""
        if await auth_service.is_ip_banned(ip):
            if path.startswith("/api/"):
                return JSONResponse({"detail": "Your IP is banned"}, status_code=403)
            return HTMLResponse(
                "<!doctype html><html><body style='background:#09090d;color:#e5e7eb;"
                "font-family:sans-serif;display:grid;place-items:center;height:100vh;margin:0'>"
                "<div style='text-align:center'><h1>403 Forbidden</h1>"
                "<p>Your IP has been banned due to too many failed login attempts.</p>"
                "</div></body></html>",
                status_code=403,
            )
    if request.method not in SAFE_METHODS and path.startswith("/api/"):
        if not _same_origin(request):
            return JSONResponse({"detail": "Cross-origin request blocked"}, status_code=403)
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response


app.middleware("http")(logs.request_logger)


@app.exception_handler(auth_service.AuthError)
async def auth_error(request: Request, exc: auth_service.AuthError):
    return JSONResponse({"detail": str(exc)}, status_code=exc.status)


@app.get("/health")
async def health():
    try:
        await database.get_pool().fetchval("SELECT 1")
        redis = await get_redis()
        await redis.ping()
    except Exception:
        return JSONResponse({"status": "down"}, status_code=503)
    return {"status": "ok"}


@app.get("/metrics")
async def metrics_endpoint(request: Request):
    if settings.metrics_token:
        header = request.headers.get("authorization", "")
        expected = f"Bearer {settings.metrics_token}"
        if not hmac.compare_digest(header.encode(), expected.encode()):
            return JSONResponse({"detail": "Forbidden"}, status_code=403)
    else:
        ip = request.client.host if request.client else ""
        if not _is_internal_ip(ip):
            return JSONResponse({"detail": "Forbidden"}, status_code=403)
    return PlainTextResponse(
        await metrics_service.collect(), media_type="text/plain; version=0.0.4"
    )


app.mount(
    "/static",
    StaticFiles(directory=str(Path(__file__).resolve().parent / "static")),
    name="static",
)
app.include_router(pages.router)
app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(files.router)
app.include_router(volumes.router)
app.include_router(compress.router)
app.include_router(search.router)
