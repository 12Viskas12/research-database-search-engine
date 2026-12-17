import asyncio
import hashlib
import os

import aiofiles
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile

from app.core.deps import admin_user
from app.core.redis_client import get_redis
from app.db import database
from app.services import archive_service, audit_service, download_service, intake_service
from app.services.volume_service import VolumeError, order_parts, sevenzip_shortfall

router = APIRouter(prefix="/api/volumes", dependencies=[Depends(admin_user)])


@router.post("", status_code=201)
async def upload_volumes(files: list[UploadFile] = File(...), admin=Depends(admin_user)):
    by_name = {}
    for item in files:
        by_name[download_service.clean_name(item.filename or "")] = item
    try:
        base, ordered = order_parts(list(by_name))
    except VolumeError as e:
        raise HTTPException(400, str(e))
    path = intake_service.stored_path(base)
    digest = hashlib.sha256()
    total = 0
    try:
        async with aiofiles.open(path, "wb") as out:
            for name in ordered:
                while chunk := await by_name[name].read(1024 * 1024):
                    total += len(chunk)
                    digest.update(chunk)
                    await out.write(chunk)
    except Exception:
        if os.path.exists(path):
            os.remove(path)
        raise
    if total == 0:
        os.remove(path)
        raise HTTPException(400, "Empty file")
    missing = sevenzip_shortfall(path, total)
    if missing:
        os.remove(path)
        raise HTTPException(
            400,
            f"The volumes are incomplete: about {missing // (1024 * 1024) + 1} MB are missing, "
            f"upload the remaining parts together with the others",
        )
    sha = digest.hexdigest()
    duplicate = await database.find_duplicate(sha)
    if duplicate:
        os.remove(path)
        raise HTTPException(
            409, f"This file is already uploaded: {duplicate['name']} (id {duplicate['id']})"
        )
    if not await asyncio.to_thread(archive_service.detect, path, base):
        os.remove(path)
        raise HTTPException(400, "The joined volumes are not a supported archive")
    redis = await get_redis()
    file_id = await intake_service.register_archive(redis, path, base, sha)
    await audit_service.log(admin, "archive_uploaded", file=file_id, name=base)
    return {"id": file_id, "status": "extracting"}
