# -*- coding: utf-8 -*-
"""配置：数据库、COS、企微，全部环境变量优先，便于腾讯云部署时注入。"""
from __future__ import annotations

import os


class Settings:
    # 数据库：本地默认 SQLite；腾讯云用 TencentDB MySQL
    DATABASE_URL: str = os.getenv(
        "DATABASE_URL", "sqlite:///./etia_crm.db")
    # 对象存储（COS）：语音文件、样品照片、报价 PDF
    COS_SECRET_ID: str = os.getenv("COS_SECRET_ID", "")
    COS_SECRET_KEY: str = os.getenv("COS_SECRET_KEY", "")
    COS_BUCKET: str = os.getenv("COS_BUCKET", "")
    COS_REGION: str = os.getenv("COS_REGION", "ap-shanghai")
    # 没配 COS 时照片/语音落本地（开发与回滚用），key 规则不变
    UPLOAD_DIR: str = os.getenv("UPLOAD_DIR", "data/uploads")
    # 企微
    WECOM_CORP_ID: str = os.getenv("WECOM_CORP_ID", "")
    WECOM_AGENT_ID: str = os.getenv("WECOM_AGENT_ID", "")
    WECOM_SECRET: str = os.getenv("WECOM_SECRET", "")
    WECOM_BASE_URL: str = os.getenv("WECOM_BASE_URL", "http://localhost:8000")
    # LLM 网关（OpenAI 兼容）：腾讯云知识引擎 / DeepSeek / 混元 均可
    LLM_API_KEY: str = os.getenv("LLM_API_KEY", "")
    LLM_BASE_URL: str = os.getenv("LLM_BASE_URL", "https://api.deepseek.com/v1")
    LLM_MODEL: str = os.getenv("LLM_MODEL", "deepseek-chat")
    ASR_PROVIDER: str = os.getenv("ASR_PROVIDER", "wecom")   # wecom/tencent/whisper
    ASR_SECRET_ID: str = os.getenv("ASR_SECRET_ID", "")
    ASR_SECRET_KEY: str = os.getenv("ASR_SECRET_KEY", "")
    # 财务/AGENT 每日推 YTD 用的 token（不配则 /api/ytd/push 一律 503）
    YTD_IMPORT_TOKEN: str = os.getenv("YTD_IMPORT_TOKEN", "")
    # 腾讯位置服务 key（逆地址解析 + 静态地图 + 距离校验用；不配则打卡只记经纬度）
    TENCENT_MAP_KEY: str = os.getenv("TENCENT_MAP_KEY", "")
    # 阶段 SLA（天）——与销售总监确认后调整
    STAGE_SLA = {"START": 7, "30": 45, "60": 60, "90": 90, "100": None, "CLOSE": None}


settings = Settings()
