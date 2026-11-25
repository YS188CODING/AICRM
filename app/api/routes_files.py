# -*- coding: utf-8 -*-
"""文件上传/读取：拜访照片、语音、报告原件。

一个入口覆盖三种素材，靠 kind 决定 key 前缀，避免前端拼路径。
返回 {key, url, backend}：url 是 10 分钟临时签名（COS）或本地 /api/files/…，
调用方把 key 存进 visit_plan.photo_key / visit_record.voice_key，别存 url——url 会过期。
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse

from app.auth import require_login_write
from app.core.config import settings
from app.services import storage

router = APIRouter(prefix="/api/files", tags=["files"])

KINDS = {"visit_photo", "voice", "report", "import"}
MAX_BYTES = 20 * 1024 * 1024          # 手机照片/录音上限 20MB，超了直接拒，别写爆桶


@router.post("/upload")
async def upload(kind: str = Query(..., description="visit_photo / voice / report / import"),
                 account_code: str = Query("", description="客户编码，如 C-26-0003"),
                 name: str = Query("", description="报告名或原文件名，用于 report/import"),
                 seq: int = Query(1, ge=1, le=99),
                 file: UploadFile = File(...),
                 actor=Depends(require_login_write)) -> dict:
    if kind not in KINDS:
        raise HTTPException(400, f"kind 只支持 {sorted(KINDS)}")
    data = await file.read()
    if not data:
        raise HTTPException(400, "空文件")
    if len(data) > MAX_BYTES:
        raise HTTPException(413, f"文件超过 {MAX_BYTES // 1024 // 1024}MB")

    ctype = file.content_type or "application/octet-stream"
    now = datetime.now(timezone.utc)
    if kind == "visit_photo":
        key = storage.visit_photo_key(account_code, now, seq, ctype)
    elif kind == "voice":
        key = storage.voice_key(account_code, now, ctype)
    elif kind == "report":
        key = storage.report_key(account_code, name or (file.filename or "report"), now, ctype)
    else:
        key = storage.import_key(storage.new_token(), name or (file.filename or "upload"), now)

    put = storage.put(key, data, ctype)
    return {"key": key, "url": storage.presign(key), "backend": put["backend"],
            "bytes": len(data), "content_type": ctype}


@router.get("/{key:path}")
def read_file(key: str):
    """本地后端才用得上；COS 模式前端直接拿签名 URL，不经过这里。"""
    if storage.cos_enabled():
        raise HTTPException(404, "COS 模式下请用签名 URL")
    from pathlib import Path
    path = Path(settings.UPLOAD_DIR) / key
    if not path.exists() or ".." in key:
        raise HTTPException(404, "文件不存在")
    return FileResponse(path)
