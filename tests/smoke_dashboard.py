# -*- coding: utf-8 -*-
"""DASHBOARD 汇总口径冒烟：不启服务，直接对内存库跑 summary()。

覆盖四件事：
1. 期间归属：本期进入 100 的商机算销售额，上月的 100 不算；
2. 缺数据必须返回 null + nulls 标记，不能用 0 冒充；
3. 客户四档由商机推导，不依赖新字段；
4. 排行 MTD/YTD 同源，且非管理者看不到他人金额。

跑法：python tests/smoke_dashboard.py
"""
from __future__ import annotations

import sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import create_engine                              # noqa: E402
from sqlmodel import Session, SQLModel                            # noqa: E402

from app.domain.dashboard import period_range, summary            # noqa: E402
from app.domain.models import (Account, Payment, Project, SalesTarget,  # noqa: E402
                               StageTransitionLog, User, VisitPlan, VisitRecord)

TODAY = date(2026, 11, 25)


def build():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(User(id=1, name="孙凯", team="华东"))
        s.add(User(id=2, name="周敏", team="华东"))
        s.add(Account(id=1, name="上海晶科", name_norm="上海晶科", country="CN", team="华东", lifecycle="ACTIVE"))
        s.add(Account(id=2, name="苏州瑞和", name_norm="苏州瑞和", country="CN", team="华东", lifecycle="ACTIVE"))
        s.add(Account(id=3, name="杭州景明", name_norm="杭州景明", country="CN", team="华东", lifecycle="POTENTIAL"))
        s.add(Account(id=4, name="泰国客户", name_norm="泰国客户", country="TH", team="华东", lifecycle="POTENTIAL"))
        # 本期成交（100）
        s.add(Project(id=1, account_id=1, owner_id=2, business_unit="LABEL", stage="100",
                      stage_entered_at=date(2026, 11, 20), value_amount=Decimal("86000"), currency="CNY"))
        # 上月成交，不该计入本期
        s.add(Project(id=2, account_id=2, owner_id=1, business_unit="LABEL", stage="100",
                      stage_entered_at=date(2026, 10, 10), value_amount=Decimal("20000"), currency="CNY"))
        # 在谈 90 / 30
        s.add(Project(id=3, account_id=2, owner_id=1, business_unit="LABEL", stage="90",
                      stage_entered_at=date(2026, 11, 18), value_amount=Decimal("90000"), currency="CNY"))
        s.add(Project(id=4, account_id=3, owner_id=1, business_unit="LABEL", stage="30",
                      stage_entered_at=date(2026, 11, 10), value_amount=Decimal("40000"), currency="CNY"))
        # 关闭：客户四档应落 LOST
        s.add(Project(id=5, account_id=4, owner_id=1, business_unit="LABEL", stage="CLOSE",
                      stage_entered_at=date(2026, 11, 5), value_amount=Decimal("60000"),
                      currency="CNY", close_reason="PRICE"))
        s.add(SalesTarget(period="2026-11", granularity="month", business_unit="LABEL",
                          country="ALL", team="ALL", amount=Decimal("150000")))
        s.add(VisitPlan(id=1, week_start=date(2026, 11, 23), visit_date=date(2026, 11, 25),
                        owner_id=1, project_id=3, status="DONE"))
        s.add(VisitPlan(id=2, week_start=date(2026, 11, 23), visit_date=date(2026, 11, 24),
                        owner_id=1, project_id=4, status="CHECKED"))
        s.add(VisitRecord(id=1, plan_id=1, project_id=3, account_id=2, author_id=1,
                          consensus="认了测试数据", next_step="出正式报价", next_at=date(2026, 11, 26),
                          status="SUBMITTED", created_at=datetime(2026, 11, 25, 10, 0, tzinfo=timezone.utc)))
        s.add(StageTransitionLog(project_id=1, from_stage="90", to_stage="100", actor_id=2,
                                 occurred_at=datetime(2026, 11, 20, 9, 0, tzinfo=timezone.utc)))
        s.commit()
    return engine


def check(cond, msg):
    print(("  [ok] " if cond else "  [x] ") + msg)
    if not cond:
        raise SystemExit(1)


def main():
    engine = build()
    print("== 本月 ==")
    d = summary(engine, business_unit="LABEL", period="month", today=TODAY)
    print("  range:", d["range"])
    check(d["range"]["start"] == "2026-11-01", "本月窗口从 1 号开始")
    check(d["kpi"]["sale"]["cny"] == 86000, "销售额只算本期进入 100 的 8.6 万（上月 2 万不算）")
    check(d["kpi"]["sale"]["target"] == 150000, "目标取月目标 15 万")
    check(abs(d["kpi"]["sale"]["rate"] - 0.5733) < 0.0001, "达成率 57.33%")
    check(d["kpi"]["payment"]["paid"] is None, "没有回款记录 → paid 为 null，不用 0")
    check("payment" in d["nulls"], "nulls 里标了 payment")
    check(d["kpi"]["pipeline"]["cny"] == 130000, "在谈 90+30 = 13 万")
    check(d["visit_exec"]["plans"] == 2 and d["visit_exec"]["checked"] == 2, "本期 2 站、2 站打卡")
    check(d["visit_exec"]["record_rate"] == 0.5, "记录率 1/2 = 50%")
    buckets = {b["key"]: b["count"] for b in d["customer_mix"]["buckets"]}
    check(buckets["CLOSE"] == 2, "晶科、瑞和都有 100 → 成交档 2")
    check(buckets["APPROACH"] == 1, "景明只有 30 → 接洽档 1")
    check(buckets["LOST"] == 1, "泰国客户商机全部 CLOSE → 流失档 1")
    check(d["customer_mix"]["lost"]["top_reasons"][0]["reason"] == "PRICE", "流失原因取 close_reason")
    print("  buckets:", buckets, "total:", d["customer_mix"]["total"])
    check(d["funnel"][4]["count"] == 2, "100 阶段存量 2 条（含上月成交）")
    check(all(r["won"] is not None for r in d["rank"]["period"]), "管理员可见全部金额")

    print("== 本周 ==")
    w = summary(engine, business_unit="LABEL", period="week", today=TODAY)
    print("  range:", w["range"])
    check(w["range"]["start"] == "2026-11-23", "本周 = 本周一起")
    check(w["kpi"]["sale"]["cny"] == 0, "本周无成交")

    print("== 销售视角（非管理者）==")
    s_view = summary(engine, business_unit="LABEL", period="month", today=TODAY,
                     actor_name="孙凯", actor_is_manager=False)
    rows = {r["name"]: r for r in s_view["rank"]["period"]}
    check(rows["周敏"]["won"] is None and rows["周敏"]["index"] is not None, "孙凯看不到周敏的金额")
    check(rows["孙凯"]["won"] is not None, "能看到自己的金额")

    print("== 海外筛选 ==")
    o = summary(engine, business_unit="LABEL", country="OVERSEAS", period="month", today=TODAY)
    check(o["customer_mix"]["total"] == 1, "OVERSEAS 只留非 CN 客户")

    print("== 空库 ==")
    empty = create_engine("sqlite://")
    SQLModel.metadata.create_all(empty)
    e = summary(empty, period="month", today=TODAY)
    check(e["kpi"]["sale"]["cny"] == 0 and e["kpi"]["sale"]["rate"] is None, "空库不炸，目标缺 → rate null")
    check("target" in e["nulls"], "空库 nulls 标 target")

    print("\nDASHBOARD 冒烟：全部通过")


if __name__ == "__main__":
    main()



