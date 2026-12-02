"""把 dashboard_v7.html 灌上演示 payload 渲染成静态副本，供截图验证。

不改线上页面：真实页面永远走 /api/dashboard/v6。
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
payload = json.loads((ROOT / "data" / "mock_payload.json").read_text(encoding="utf-8"))

rows = payload["credit"]["overdue"]["rows"][:3]
visits = {
    "candidates": [{"account": r["account"], "stage": "60", "reason": "停在 60 阶段 42 天"} for r in rows],
    "recommended": [
        {"account": r["account"], "stage": "60", "sla": {"level": "overdue", "days": 42},
         "next_action": r.get("follow_note") or "确认样品测试结果，推动转 90",
         "reason": f"停在 60 阶段 42 天"}
        for r in rows
    ],
}
mock = {"dash": payload, "visits": visits}

html = (ROOT / "app" / "web" / "static" / "dashboard_v7.html").read_text(encoding="utf-8")
inject = (
    "const __M = " + json.dumps(mock, ensure_ascii=False) + ";\n"
    "api = async function(u){\n"
    "  if (u.indexOf('/api/dashboard') >= 0) return __M.dash;\n"
    "  if (u.indexOf('/api/visits') >= 0) return __M.visits;\n"
    "  throw new Error('no mock for ' + u);\n"
    "};\n"
)
patched = html.replace("function ring(id, rate){", inject + "function ring(id, rate){", 1)
assert "__M = " in patched, "注入失败"

out = ROOT / "docs" / "_render_v7.html"
out.write_text(patched, encoding="utf-8")
print(out)
