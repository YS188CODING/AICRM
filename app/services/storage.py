# -*- coding: utf-8 -*-
"""对象存储：拜访照片、语音、测试报告、主数据原件的落脚点。

为什么把「key 规则」写死在代码里，而不是每次手拼：
    一份照片要在三个地方被引用（拜访记录、客户详情、看板缩略图），
    key 拼错一次就等于丢一份证据。规则只有这里一处，别人只能调用。

两条通道：
    COS（生产/演示）：桶私有读，前端拿临时签名 URL 看图，永不给裸链。
    本地盘（开发）：没有密钥时退化到 data/uploads/，同一套 key，行为可预期。
"""
from __future__ import annotations

import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from app.core.config import settings

# 允许的扩展名 → 存储用后缀（前端传 image/jpeg、audio/mp4 这类，不信任文件名）
EXT_IMAGE = {"image/jpeg": "jpg", "image/jpg": "jpg", "image/png": "png", "image/webp": "webp",
             "image/heic": "heic"}
EXT_AUDIO = {"audio/mp4": "m4a", "audio/mpeg": "mp3", "audio/aac": "aac", "audio/amr": "amr",
             "audio/wav": "wav", "audio/x-wav": "wav"}
EXT_DOC = {"application/pdf": "pdf", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx"}

SAFE = re.compile(r"[^0-9A-Za-z_\-\u4e00-\u9fa5]")


def _safe(text: str | None, fallback: str = "NA", limit: int = 40) -> str:
    """客户名/文件名进 key 前先洗：空格、斜杠、中文标点都会让 URL 变脏。"""
    s = (text or "").strip()
    s = SAFE.sub("", s.replace(" ", ""))
    return (s or fallback)[:limit]


def visit_photo_key(account_code: str, when: datetime | None = None,
                    seq: int = 1, content_type: str = "image/jpeg") -> str:
    """visit/2026/11/C-26-0003/20261125_0930_1.jpg"""
    when = when or datetime.now(timezone.utc)
    ext = EXT_IMAGE.get(content_type, "jpg")
    return f"visit/{when:%Y}/{when:%m}/{_safe(account_code, 'UNKNOWN')}/{when:%Y%m%d_%H%M}_{seq}.{ext}"


def voice_key(account_code: str, when: datetime | None = None,
              content_type: str = "audio/mp4") -> str:
    """voice/2026/11/C-26-0003/20261125_0930.m4a"""
    when = when or datetime.now(timezone.utc)
    ext = EXT_AUDIO.get(content_type, "m4a")
    return f"voice/{when:%Y}/{when:%m}/{_safe(account_code, 'UNKNOWN')}/{when:%Y%m%d_%H%M}.{ext}"


def report_key(account_code: str, name: str, when: datetime | None = None,
               content_type: str = "application/pdf") -> str:
    """report/2026/11/C-26-0003/质量报告.pdf"""
    when = when or datetime.now(timezone.utc)
    ext = EXT_DOC.get(content_type, "pdf")
    return f"report/{when:%Y}/{when:%m}/{_safe(account_code, 'UNKNOWN')}/{_safe(name, 'report')}.{ext}"


def import_key(batch_no: str | int, filename: str, when: datetime | None = None) -> str:
    """import/2026/11/B12/ETIA-选品库.xlsx —— 原件留档，出了事能翻回原始表"""
    when = when or datetime.now(timezone.utc)
    ext = "xlsx" if (filename or "").lower().endswith(".xlsx") else "bin"
    stem = _safe((filename or "upload").rsplit(".", 1)[0], "upload")
    return f"import/{when:%Y}/{when:%m}/B{batch_no}/{stem}.{ext}"


# ---------------------------------------------------------------- 后端
def cos_enabled() -> bool:
    return bool(settings.COS_SECRET_ID and settings.COS_SECRET_KEY and settings.COS_BUCKET)


def _client():
    from qcloud_cos import CosConfig, CosS3Client           # 延迟导入：没装也不影响本地开发
    cfg = CosConfig(Region=settings.COS_REGION,
                    SecretId=settings.COS_SECRET_ID,
                    SecretKey=settings.COS_SECRET_KEY,
                    Scheme="https")
    return CosS3Client(cfg)


def put(key: str, data: bytes, content_type: str = "application/octet-stream") -> dict:
    """写一个对象。COS 不可用时落到本地盘，返回值里标明落在哪，调用方不必猜。"""
    if cos_enabled():
        _client().put_object(Bucket=settings.COS_BUCKET, Body=data, Key=key,
                             ContentType=content_type)
        return {"key": key, "backend": "cos", "bucket": settings.COS_BUCKET}
    path = Path(settings.UPLOAD_DIR) / key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return {"key": key, "backend": "local", "path": str(path)}


def presign(key: str, expires: int = 600) -> str | None:
    """给前端一个临时可读链接。COS 桶私有读，裸链一律不给。"""
    if cos_enabled():
        return _client().get_presigned_url(Bucket=settings.COS_BUCKET, Key=key,
                                           Method="GET", ExpiresIn=expires)
    return f"/api/files/{key}" if (Path(settings.UPLOAD_DIR) / key).exists() else None


def delete(key: str) -> None:
    if cos_enabled():
        _client().delete_object(Bucket=settings.COS_BUCKET, Key=key)
        return
    p = Path(settings.UPLOAD_DIR) / key
    if p.exists():
        p.unlink()


def new_token() -> str:
    return uuid.uuid4().hex[:12]
