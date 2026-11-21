# -*- coding: utf-8 -*-
"""语音转写（ASR）。

选型建议：
1. **企业微信 JS-SDK 录音**（推荐）：销售在企微里按一下说话，前端拿 localId，
   服务端用 media/get 取音频再转写。不用装 App、不用授权麦克风，体验最顺。
2. **腾讯云语音识别**：泰语/越南语识别效果好，需开通并配密钥。
3. **Whisper 自建**：数据完全不出内网，适合客户名单高度保密的场景。

未配置任何 ASR 时返回 degraded，前端自动切「文字输入 + AI 结构化」——
功能不断，这是内部工具必须守住的底线。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass, field


@dataclass
class ASRResult:
    text: str = ""
    lang: str | None = None
    provider: str = ""
    degraded: bool = False
    notes: list[str] = field(default_factory=list)


# 语言 → 腾讯云识别引擎
ENGINE = {"zh": "16k_zh", "en": "16k_en", "th": "16k_th", "vi": "16k_vi"}


class ASR:
    def __init__(self) -> None:
        self.provider = os.getenv("ASR_PROVIDER", "wecom")
        self.secret_id = os.getenv("ASR_SECRET_ID", "")
        self.secret_key = os.getenv("ASR_SECRET_KEY", "")

    @property
    def available(self) -> bool:
        if self.provider == "tencent":
            return bool(self.secret_id and self.secret_key)
        if self.provider == "whisper":
            return bool(os.getenv("WHISPER_MODEL_PATH"))
        return False

    def transcribe(self, audio: bytes, lang_hint: str | None = None,
                   voice_format: str = "amr") -> ASRResult:
        if not self.available:
            return ASRResult(provider=self.provider, degraded=True, notes=[
                f"ASR 未配置（{self.provider}）：请改用文字输入，同样能触发 AI 结构化"])
        if self.provider == "tencent":
            return self._tencent(audio, lang_hint, voice_format)
        return ASRResult(provider=self.provider, degraded=True,
                         notes=["该 ASR 提供方尚未接入实现"])

    # ------------------------------------------------------------------
    def _tencent(self, audio: bytes, lang_hint: str | None, fmt: str) -> ASRResult:
        """腾讯云「一句话识别」。手写 TC3 签名，不引入官方 SDK（依赖太重）。"""
        import httpx

        host, service, action, version, region = (
            "asr.tencentcloudapi.com", "asr", "SentenceRecognition", "2019-06-14", "ap-guangzhou")
        payload = json.dumps({
            "EngSerViceType": ENGINE.get(lang_hint or "zh", "16k_zh"),
            "SourceType": 1,
            "VoiceFormat": fmt,
            "Data": base64.b64encode(audio).decode(),
            "DataLen": len(audio),
        }, ensure_ascii=False)
        ts = int(time.time())
        date = time.strftime("%Y-%m-%d", time.gmtime(ts))
        ct = "application/json; charset=utf-8"

        canonical_headers = f"content-type:{ct}\nhost:{host}\n"
        signed_headers = "content-type;host"
        hashed_payload = hashlib.sha256(payload.encode()).hexdigest()
        canonical_request = f"POST\n/\n\n{canonical_headers}\n{signed_headers}\n{hashed_payload}"

        credential_scope = f"{date}/{service}/tc3_request"
        string_to_sign = ("TC3-HMAC-SHA256\n"
                          f"{ts}\n{credential_scope}\n"
                          f"{hashlib.sha256(canonical_request.encode()).hexdigest()}")

        def _sign(key: bytes, msg: str) -> bytes:
            return hmac.new(key, msg.encode(), hashlib.sha256).digest()

        secret_date = _sign(f"TC3{self.secret_key}".encode(), date)
        secret_service = _sign(secret_date, service)
        secret_signing = _sign(secret_service, "tc3_request")
        signature = hmac.new(secret_signing, string_to_sign.encode(), hashlib.sha256).hexdigest()

        authorization = (f"TC3-HMAC-SHA256 Credential={self.secret_id}/{credential_scope}, "
                         f"SignedHeaders={signed_headers}, Signature={signature}")
        try:
            r = httpx.post(f"https://{host}", headers={
                "Authorization": authorization, "Content-Type": ct,
                "Host": host, "X-TC-Action": action,
                "X-TC-Version": version, "X-TC-Timestamp": str(ts), "X-TC-Region": region,
            }, content=payload.encode(), timeout=30)
            body = r.json().get("Response", {})
            if body.get("Error"):
                return ASRResult(provider="tencent", degraded=True,
                                 notes=[f"识别失败：{body['Error'].get('Message')}"])
            return ASRResult(text=body.get("Result", ""), provider="tencent",
                             lang=lang_hint, notes=["腾讯云一句话识别"])
        except Exception as exc:                      # noqa: BLE001
            return ASRResult(provider="tencent", degraded=True,
                             notes=[f"识别调用异常：{type(exc).__name__}"])


asr = ASR()
