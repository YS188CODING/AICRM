# -*- coding: utf-8 -*-
"""报价单 → 门禁 → 阶段推进 全链路回归。

这份测试守的是「门禁不是装饰品」这条底线：
    - 报价不确认，90 阶段就必须挡住
    - 确认后门禁必须放行
    - 材料没填全，必须挡住并说清缺哪项
    - 负数/缺参必须报错，不能算出负报价

用法：python3 tests/test_quote_gate.py
"""
import os
import sys
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
os.chdir(BASE)
os.environ["DEMO_MODE"] = "false"
os.environ["DATABASE_URL"] = f"sqlite:///{BASE}/_test_quote.db"

if Path("_test_quote.db").exists():
    try:
        Path("_test_quote.db").unlink()
    except PermissionError:
        print("  [WARN] 上次的测试库仍被占用，将直接复用：_test_quote.db")

from fastapi.testclient import TestClient  # noqa: E402

from app.auth import make_session  # noqa: E402
from app.core.db import ensure_schema  # noqa: E402
from app.main import app, engine  # noqa: E402
from sqlmodel import Session, select  # noqa: E402
from app.domain.models import Account, Project  # noqa: E402

ensure_schema(engine)
c = TestClient(app)
H = {"Cookie": f"etia_session={make_session('tester')}"}

PASS = FAIL = 0


def ck(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} {extra}")


_seq = [0]


def mk_project(stage="60", **kw):
    """造一个干净项目，避免受其他用例数据影响。
    name_norm 有唯一约束，所以必须带自增序号，不能用固定值。"""
    _seq[0] += 1
    with Session(engine) as s:
        acc = Account(name=f"测试客户-{stage}-{_seq[0]}", name_norm=f"测试客户{stage}{_seq[0]}")
        s.add(acc)
        s.commit()
        s.refresh(acc)
        p = Project(account_id=acc.id, stage=stage, business_unit="LABEL",
                    stage_entered_at=date(2026, 1, 1),
                    application_point="贴PCB过回流焊", source="EXPO",
                    products="E-4812", currency="CNY", **kw)
        s.add(p)
        s.commit()
        s.refresh(p)
        return p.id


print("\n① 报价算法：正常与边界")
q = c.post("/api/pricing/quote", headers=H,
           json={"params": {"unit_price": "58", "width_mm": 150, "length_m": 500,
                            "moq_area": "100"}})
ck("按面积报价 200", q.status_code == 200, q.text[:120])
ck("金额 = 4350.00（75㎡ × 58）", q.json()["total"] == "4350.00", q.json().get("total"))
ck("低于 MOQ 有警告", any("起订量" in w for w in q.json()["warnings"]))

r = c.post("/api/pricing/quote", headers=H,
           json={"params": {"unit_price": "58", "width_mm": 150}})
ck("缺长度 → 400 且指明缺什么", r.status_code == 400 and "长度" in r.text, r.text[:100])

r = c.post("/api/pricing/quote", headers=H,
           json={"params": {"unit_price": "58", "width_mm": 150, "length_m": 500, "rolls": -2}})
ck("负卷数被拒（不产出负报价）", r.status_code == 400 and "正数" in r.text, r.text[:100])

print("\n② 未确认的报价挡不住门禁")
pid = mk_project("60")
d = c.get(f"/api/projects/{pid}", headers=H).json()
ck("60 阶段缺报价单", "已确认的报价单" in d["gate"]["missing"], d["gate"]["missing"])

r = c.post(f"/api/projects/{pid}/quotes", headers=H,
           json={"params": {"unit_price": "62", "width_mm": 980, "length_m": 300, "rolls": 4}})
ck("存报价成功且为 DRAFT", r.status_code == 200 and r.json()["quote"]["status"] == "DRAFT",
   r.text[:120])
qid, ver1 = r.json()["quote"]["id"], r.json()["quote"]["version"]

d = c.get(f"/api/projects/{pid}", headers=H).json()
ck("草稿不算有效报价", "已确认的报价单" in d["gate"]["missing"], d["gate"]["missing"])

print("\n③ 确认后门禁放行，但材料仍要齐")
r = c.post(f"/api/quotes/{qid}/confirm", headers=H, json={"actor_id": 1})
ck("确认成功", r.status_code == 200 and r.json()["quote"]["status"] == "CONFIRMED", r.text[:120])
d = c.get(f"/api/projects/{pid}", headers=H).json()
ck("报价项已从门禁消失", "已确认的报价单" not in d["gate"]["missing"], d["gate"]["missing"])
ck("仍缺商务条款", "交付地" in d["gate"]["missing"], d["gate"]["missing"])

print("\n④ 补商务条款后可以推进")
r = c.post(f"/api/projects/{pid}/terms", headers=H,
           json={"annual_volume": "1200㎡/年", "delivery_place": "苏州",
                 "payment_terms": "月结30", "currency": "CNY", "value_amount": 186000,
                 "test_result": "PASS"})
ck("保存条款后门禁清零", r.json()["gate"] == [], r.json()["gate"])

r = c.post(f"/api/projects/{pid}/stage", headers=H,
           json={"to_stage": "90", "actor_id": 1, "evidence": {"quote_id": qid}})
ck("推进到 90 成功", r.status_code == 200 and r.json()["stage"] == "90", r.text[:160])

r = c.post(f"/api/projects/{pid}/terms", headers=H, json={"test_result": "MAYBE"})
ck("测试结论非法值被拒", r.status_code == 400, r.status_code)

print("\n⑤ 版本管理：新版本替代旧版本，不覆盖历史")
r = c.post(f"/api/projects/{pid}/quotes", headers=H,
           json={"params": {"unit_price": "66", "width_mm": 980, "length_m": 300, "rolls": 4}})
ck("新报价版本号递增", r.json()["quote"]["version"] == ver1 + 1, r.json()["quote"]["version"])
qid2 = r.json()["quote"]["id"]

c.post(f"/api/quotes/{qid2}/confirm", headers=H, json={"actor_id": 1})
lst = c.get(f"/api/projects/{pid}/quotes", headers=H).json()["quotes"]
st = {x["version"]: x["status"] for x in lst}
ck("旧版本标记 SUPERSEDED 而非删除", st.get(ver1) == "SUPERSEDED", st)
ck("新版本为 CONFIRMED", st.get(ver1 + 1) == "CONFIRMED", st)
ck("历史版本仍可查到（2 条）", len(lst) == 2, len(lst))

print("\n⑥ 门禁不可被前端参数绕过")
# 直接调 stage 接口，不填条款、不带 quote_id，应被挡
pid2 = mk_project("60")
r = c.post(f"/api/projects/{pid2}/stage", headers=H,
           json={"to_stage": "90", "actor_id": 1, "evidence": {"x": 1},
                 "quote_confirmed": True})
ck("伪造 quote_confirmed 无效（409）", r.status_code == 409, r.status_code)
ck("报错列出缺失项", "报价单" in r.text, r.text[:150])

print("\n⑦ 时间线留下报价痕迹")
its = c.get(f"/api/projects/{pid}/interactions", headers=H).json()["interactions"]
ck("确认报价写入时间线", any(i["type"] == "QUOTE" for i in its),
   [i["type"] for i in its])

print(f"\n结果：{'全部通过' if FAIL == 0 else f'{FAIL} 项失败'}（{PASS} 通过）")
try:
    engine.dispose()
    Path("_test_quote.db").unlink(missing_ok=True)
except PermissionError:
    print("  [WARN] 测试库仍被占用，未删除：_test_quote.db（Windows 上属正常，下次运行会重建）")
sys.exit(1 if FAIL else 0)
