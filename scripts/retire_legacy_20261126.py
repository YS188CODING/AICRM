# -*- coding: utf-8 -*-
"""一次性退役旧资产（T-23）：一个东西只留一个入口，避免旧页面与新版来回跳。

做四件事：
1. 删掉旧「项目看板」index.html，/wecom/done 改指 dashboard.html
2. 删掉旧「项目详情」project.html 的实现（URL 由 main.py 307 转到 /opportunity）
3. 删掉只给旧看板用的 /api/dashboard 泳道接口
4. 客户档案 / 我的 / 报价 / 语音 里的链接直接指向 /opportunity，少一跳

跑法：python scripts/retire_legacy_20261126.py
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "app" / "web" / "static"
MAIN = ROOT / "app" / "main.py"

report: list[str] = []

# ---- 1. main.py：删旧泳道接口 + 改 /wecom/done ----
src = MAIN.read_text(encoding="utf-8")
start = src.find('@app.get("/api/dashboard")\ndef dashboard(')
end = src.find('@app.get("/api/dashboard/summary")')
if start != -1 and end != -1 and start < end:
    removed = src[start:end]
    src = src[:start] + src[end:]
    report.append(f"删除 /api/dashboard 旧泳道接口（{removed.count(chr(10))} 行）")
else:
    report.append("跳过：/api/dashboard 未找到或已在之前删除")

old_done = 'return FileResponse("app/web/static/index.html")'
if old_done in src:
    src = src.replace(old_done, 'return FileResponse("app/web/static/dashboard.html")')
    report.append("/wecom/done 改指 dashboard.html")

MAIN.write_text(src, encoding="utf-8")

# ---- 2. 删旧页面文件 ----
for name in ("index.html", "project.html"):
    p = STATIC / name
    if p.exists():
        p.unlink()
        report.append(f"删除 app/web/static/{name}")

# ---- 3. 链接直连商机详情，少一跳 ----
for name in ("account.html", "me.html", "quote.html", "voice.html"):
    p = STATIC / name
    if not p.exists():
        continue
    t = p.read_text(encoding="utf-8")
    n = t.count("/project.html?id=")
    if n:
        t = t.replace("/project.html?id=", "/opportunity?id=")
        p.write_text(t, encoding="utf-8")
        report.append(f"{name}：{n} 处链接改指 /opportunity")

# ---- 4. 清掉冒烟临时库 ----
for db in ("_smoke_opp.db",):
    p = ROOT / db
    if p.exists():
        p.unlink()
        report.append(f"删除临时库 {db}")

print("\n".join(report))
