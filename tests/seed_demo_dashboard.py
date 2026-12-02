"""看板 v7 渲染验证：造一份演示库 → 跑真实 summary() → 导出 payload。

只写 data/demo.db，不碰 etia_crm.db，也不碰线上。
"""
import json
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlmodel import Session, create_engine, select  # noqa: E402

import app.domain.models as M  # noqa: E402
from app.core.db import ensure_schema  # noqa: E402
from app.domain import dashboard_v6  # noqa: E402

DB = ROOT / "data" / "demo.db"
if DB.exists():
    DB.unlink()
eng = create_engine(f"sqlite:///{DB}", connect_args={"check_same_thread": False})
ensure_schema(eng)

today = date(2026, 12, 2)

with Session(eng) as s:
    users = [
        M.User(name="孙凯(SK)", team="CN_LABEL", role="SALES"),
        M.User(name="唐勇(Mark Tang)", team="CN_LABEL", role="SALES_MANAGER"),
        M.User(name="Vietnam - Job", team="OVERSEA_LABEL", role="SALES"),
    ]
    for u in users:
        s.add(u)
    s.commit()
    for u in users:
        s.refresh(u)

    accs = []
    for nm, ctry, team, ytd, limit in [
        ("宁波盛达包装", "CN", "CN_LABEL", 620000, 300000),
        ("上海恒彩印务", "CN", "CN_LABEL", 480000, 250000),
        ("嘉兴联创标签", "CN", "CN_LABEL", 265000, 150000),
        ("苏州华印科技", "CN", "CN_LABEL", 180000, 120000),
        ("昆山雅美包装", "CN", "CN_LABEL", 96000, 80000),
    ]:
        a = M.Account(name=nm, name_norm=nm, country=ctry, team=team, business_unit="LABEL",
                      region_bucket="CN", ytd_sales=Decimal(ytd), currency="CNY",
                      credit_limit=Decimal(limit), payment_terms="月结 60 天")
        s.add(a)
        accs.append(a)
    s.commit()
    for a in accs:
        s.refresh(a)

    stages = ["START", "30", "60", "90", "30", "60", "100", "LOST"]
    for i, a in enumerate(accs):
        for j, st in enumerate(stages[: 2 + (i % 3)]):
            p = M.Project(name=f"{a.name} 项目{j + 1}", code=f"P{1000 + i * 10 + j}",
                          account_id=a.id, stage=st, owner_id=users[0].id,
                          business_unit="LABEL", value_amount=Decimal(80000 + i * 20000),
                          currency="CNY",
                          stage_entered_at=date(2026, 10, 1) + timedelta(days=i * 7 + j * 3))
            s.add(p)
    s.commit()

    projs = s.exec(select(M.Project)).all()
    for i, p in enumerate(projs[:6]):
        due = today - timedelta(days=[97, 63, 58, 41, 26, -5][i])
        s.add(M.Payment(project_id=p.id, amount_due=Decimal([680000, 420000, 360000, 280000, 120000, 150000][i]),
                        amount_paid=Decimal([0, 60000, 0, 20000, 0, 0][i]), currency="CNY",
                        due_date=due,
                        paid_at=(today - timedelta(days=20)) if i == 0 else None,
                        follow_up_at=(today - timedelta(days=9)) if i in (0, 1) else None,
                        follow_up_note="客户财务说月底统一付" if i == 0 else None))
    s.commit()

print("演示库：", DB)
print("users:", len(users), "accounts:", len(accs), "projects:", len(projs))

d = dashboard_v6.summary(eng, view="team", actor_role="SALES", actor_team="CN_LABEL",
                         actor_name="孙凯(SK)", actor_scope="TEAM")
out = ROOT / "data" / "demo_payload.json"
out.write_text(json.dumps(d, ensure_ascii=False, default=str), encoding="utf-8")
print("payload →", out)
print("credit.paid:", json.dumps(d["credit"]["paid"], ensure_ascii=False, default=str))
print("credit.dso:", json.dumps(d["credit"]["dso"], ensure_ascii=False, default=str))
print("overdue rows:", len(d["credit"]["overdue"]["rows"]), "count:", d["credit"]["overdue"]["count"])
print("people:", [(p["name"], p["all"]["ytd"]["sale"]) for p in d["people"]])
print("funnel:", [(f["stage"], f["count"]) for f in d["customer"]["label"]["funnel"]])
print("states:", d["customer"]["label"]["states"])
