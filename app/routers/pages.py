from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.templating import Jinja2Templates

router = APIRouter()
templates = Jinja2Templates(
    directory=str(Path(__file__).resolve().parent.parent / "templates")
)


def version():
    root = Path(__file__).resolve().parent.parent / "static"
    stamps = [int(f.stat().st_mtime) for f in root.glob("*") if f.is_file()]
    return max(stamps, default=0)


@router.get("/", include_in_schema=False)
async def index(request: Request):
    return templates.TemplateResponse(request, "index.html", {"v": version()})


FURRY_DIR = Path(__file__).resolve().parent.parent / "static" / "furry"
BUILTIN = {"fox.svg", "wolf.svg", "cat.svg"}
IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"}


@router.get("/api/furry", include_in_schema=False)
async def furry_images():
    if not FURRY_DIR.is_dir():
        return []
    names = sorted(
        f.name for f in FURRY_DIR.iterdir()
        if f.is_file() and f.suffix.lower() in IMAGES and f.name not in BUILTIN
    )
    return [f"/static/furry/{name}" for name in names]
