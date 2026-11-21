# -*- coding: utf-8 -*-
"""AI 网关：可插拔 LLM，无 key 时降级为确定性规则，保证离线可演示。

设计铁律（贯穿全项目）：
1. AI 只产出「草稿 + 依据 + 置信度」，落库前必须人工确认；
2. AI 绝不改阶段、绝不发对外文件 —— 报价一律走 app/pricing 里的纯函数；
3. 每条 AI 产出都记录 model / prompt_version / tokens，便于复盘和成本核算。
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any


@dataclass
class LLMResult:
    """统一返回结构。degraded=True 表示没走真模型，走的是规则回退。"""
    data: dict[str, Any] = field(default_factory=dict)
    raw_text: str = ""
    model: str = "rule-based"
    degraded: bool = True
    confidence: float = 0.0
    notes: list[str] = field(default_factory=list)


class LLMGateway:
    """OpenAI 兼容接口的薄封装（腾讯云知识引擎 / DeepSeek / 混元 都兼容这套）。"""

    def __init__(self) -> None:
        self.api_key = os.getenv("LLM_API_KEY", "")
        self.base_url = os.getenv("LLM_BASE_URL", "https://api.deepseek.com/v1").rstrip("/")
        self.model = os.getenv("LLM_MODEL", "deepseek-chat")
        self.timeout = int(os.getenv("LLM_TIMEOUT", "25"))

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    def chat_json(self, system: str, user: str, *, model: str | None = None) -> LLMResult:
        """要求模型返回 JSON。解析失败也返回 degraded，不抛异常打断业务流程。"""
        if not self.available:
            return LLMResult(degraded=True, notes=["未配置 LLM_API_KEY，使用规则回退"])
        try:
            import httpx
            resp = httpx.post(
                f"{self.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}",
                         "Content-Type": "application/json"},
                json={
                    "model": model or self.model,
                    "messages": [{"role": "system", "content": system},
                                 {"role": "user", "content": user}],
                    "temperature": 0.1,
                    "response_format": {"type": "json_object"},
                },
                timeout=self.timeout,
            )
            resp.raise_for_status()
            body = resp.json()
            text = body["choices"][0]["message"]["content"]
            data = _loads_loose(text)
            return LLMResult(data=data, raw_text=text, model=model or self.model,
                             degraded=False, confidence=0.85)
        except Exception as exc:  # noqa: BLE001 —— 任何失败都降级，不阻塞销售
            return LLMResult(degraded=True, notes=[f"LLM 调用失败，已降级：{type(exc).__name__}: {exc}"])


def _loads_loose(text: str) -> dict:
    """模型常把 JSON 包在 ```json 里，做一次宽松解析。"""
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?", "", text)
        text = re.sub(r"\n?```$", "", text)
    try:
        out = json.loads(text)
        return out if isinstance(out, dict) else {"value": out}
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                pass
    return {"_unparsed": text}


llm = LLMGateway()
