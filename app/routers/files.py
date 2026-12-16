import asyncio
import hashlib
import os
import re
import shutil
import uuid

import aiofiles
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field

from app.core.config import settings
from app.core.deps import admin_user
from app.core.redis_client import get_redis
from app.db import database
from app.services import archive_service, audit_service, download_service, intake_service
from app.parsers.factory import get_parser

router = APIRouter(prefix="/api/files", dependencies=[Depends(admin_user)])


@router.post("", status_code=201)
async def upload(file: UploadFile = File(...), admin=Depends(admin_user)):
    filename = download_service.clean_name(file.filename or "upload")
    ext = os.path.splitext(filename)[1].lower()
    if not re.fullmatch(r"\.[a-z0-9]{1,8}", ext):
        ext = ""
    os.makedirs(settings.upload_dir, exist_ok=True)
    if shutil.disk_usage(settings.upload_dir).free <= settings.min_free_disk_bytes:
        raise HTTPException(507, "Not enough free disk space on the server")
    path = os.path.join(settings.upload_dir, f"{uuid.uuid4().hex}{ext}")
    digest = hashlib.sha256()
    total_bytes = 0
    min_free = settings.min_free_disk_bytes
    try:
        async with aiofiles.open(path, "wb") as out:
            while chunk := await file.read(1024 * 1024):
                if shutil.disk_usage(settings.upload_dir).free - len(chunk) <= min_free:
                    raise HTTPException(507, "Not enough free disk space on the server")
                total_bytes += len(chunk)
                digest.update(chunk)
                await out.write(chunk)
    except Exception:
        if os.path.exists(path):
            os.remove(path)
        raise
    if total_bytes == 0:
        os.remove(path)
        raise HTTPException(400, "Empty file")
    sha = digest.hexdigest()
    duplicate = await database.find_duplicate(sha)
    if duplicate:
        os.remove(path)
        raise HTTPException(
            409, f"This file is already uploaded: {duplicate['name']} (id {duplicate['id']})"
        )
    redis = await get_redis()
    if await asyncio.to_thread(archive_service.detect, path, filename):
        file_id = await intake_service.register_archive(redis, path, filename, sha)
        await audit_service.log(admin, "archive_uploaded", file=file_id, name=filename)
        return {"id": file_id, "status": "extracting"}
    try:
        get_parser(path)
    except ValueError as e:
        os.remove(path)
        raise HTTPException(400, str(e))
    file_id = await database.create_file(filename, path, sha)
    await redis.enqueue_job("process_file", file_id)
    await audit_service.log(admin, "file_uploaded", file=file_id, name=filename)
    return {"id": file_id, "status": "pending"}


class RenameBody(BaseModel):
    name: str = Field(..., max_length=255)


@router.patch("/{file_id}")
async def rename(file_id: int, body: RenameBody, admin=Depends(admin_user)):
    name = download_service.clean_name(body.name.strip())
    if not body.name.strip():
        raise HTTPException(400, "Name is empty")
    record = await database.get_file(file_id)
    if record is None:
        raise HTTPException(404, "File not found")
    await database.get_pool().execute("UPDATE files SET name = $2 WHERE id = $1", file_id, name)
    await audit_service.log(admin, "file_renamed", file=file_id, old=record["name"], new=name)
    return {"id": file_id, "name": name}


class UrlBody(BaseModel):
    url: str = Field(..., max_length=2048)


@router.post("/url", status_code=202)
async def from_url(body: UrlBody, admin=Depends(admin_user)):
    url = body.url.strip()
    try:
        await asyncio.to_thread(download_service.check_url, url)
    except download_service.DownloadError as e:
        raise HTTPException(400, str(e))
    name = download_service.clean_name(os.path.basename(url.split("?")[0].rstrip("/")) or url)
    file_id = await database.create_file(name, "")
    await database.set_file_status(file_id, "downloading")
    redis = await get_redis()
    await redis.enqueue_job("download_file", file_id, url)
    await audit_service.log(admin, "file_url", file=file_id, url=url[:300])
    return {"id": file_id, "status": "downloading"}


@router.get("")
async def list_files():
    return await database.list_files()


@router.post("/{file_id}/retry", status_code=202)
async def retry(file_id: int, admin=Depends(admin_user)):
    record = await database.get_file(file_id)
    if record is None:
        raise HTTPException(404, "File not found")
    if record["status"] != "failed":
        raise HTTPException(409, "Only a failed file can be retried")
    if not record["path"] or not os.path.exists(record["path"]):
        raise HTTPException(400, "The source file is gone, upload it again")
    redis = await get_redis()
    if await asyncio.to_thread(archive_service.detect, record["path"], record["name"]):
        await database.set_file_status(file_id, "extracting")
        await redis.enqueue_job("expand_archive", file_id)
        await audit_service.log(admin, "file_retry", file=file_id)
        return {"id": file_id, "status": "extracting"}
    await database.set_file_status(file_id, "pending")
    await redis.enqueue_job("process_file", file_id)
    await audit_service.log(admin, "file_retry", file=file_id)
    return {"id": file_id, "status": "pending"}


class PasswordBody(BaseModel):
    password: str = Field(min_length=1, max_length=256)


@router.post("/{file_id}/password", status_code=202)
async def archive_password(file_id: int, body: PasswordBody, admin=Depends(admin_user)):
    record = await database.get_file(file_id)
    if record is None:
        raise HTTPException(404, "File not found")
    if record["status"] != "password":
        raise HTTPException(409, "The file does not wait for a password")
    if not record["path"] or not os.path.exists(record["path"]):
        raise HTTPException(400, "The source file is gone, upload it again")
    await database.set_file_status(file_id, "extracting")
    redis = await get_redis()
    await redis.enqueue_job("expand_archive", file_id, body.password)
    await audit_service.log(admin, "file_password", file=file_id)
    return {"id": file_id, "status": "extracting"}


@router.delete("/{file_id}", status_code=202)
async def delete(file_id: int, admin=Depends(admin_user)):
    record = await database.get_file(file_id)
    if record is None:
        raise HTTPException(404, "File not found")
    if record["status"] not in ("done", "failed", "password"):
        raise HTTPException(409, "The file is being processed now")
    await database.set_file_status(file_id, "deleting")
    redis = await get_redis()
    await redis.enqueue_job("delete_file", file_id)
    await audit_service.log(admin, "file_deleted", file=file_id, name=record["name"])
    return {"id": file_id, "status": "deleting"}


@router.get("/{file_id}")
async def get_file(file_id: int):
    record = await database.get_file(file_id)
    if record is None:
        raise HTTPException(404, "File not found")
    record.pop("path", None)
    return record
