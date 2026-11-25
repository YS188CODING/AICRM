# -*- coding: utf-8 -*-
"""演示库种子数据（合成版）：不依赖 Excel，直接按「运行当天」造一套可演示的数据。

为什么另起一个脚本：`scripts/seed_demo.py` 依赖 data/sample 下的两份演示表，
那两份表不进仓库；明天上线要的是「一条命令、立刻有数据」，所以这里直接写死一套
贴近真实的客户/商机/拜访，日期相对 today 推算，下周打开仍然是「本周有拜访」。

用法：
    docker compose exec app python scripts/seed_demo_synth.py
    DATABASE_URL=sqlite:///./demo.db python scripts/seed_demo_synth.py
    ... --reset    先清业务表（保产品库）

幂等：已有客户就跳过，除非 --reset。
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import create_engine                       # noqa: E402
from sqlmodel import Session, SQLModel, select             # noqa: E402

from app.core.config import settings                       # noqa: E402
from app.domain.models import (Account, Contact, Payment, Project, SalesTarget,  # noqa: E402
                               StageTransitionLog, User, VisitPlan, VisitRecord,
                               VisitSupport)


def make_engine():
    url = settings.DATABASE_URL
    kw = {"check_same_thread": False} if url.startswith("sqlite") else {}
    return create_engine(url, connect_args=kw)


def clear(s: Session) -> None:
    for model in (VisitSupport, VisitRecord, VisitPlan, Payment, SalesTarget,
                  Project, Contact, Account, User):
        try:
            for row in s.exec(select(model)).all():
                s.delete(row)
            s.commit()
        except Exception:                                   # noqa: BLE001
            s.rollback()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true", help="先清空业务表再种（保留产品库）")
    args = ap.parse_args()

    today = date.today()
    week_start = today - timedelta(days=today.weekday())
    e = make_engine()
    SQLModel.metadata.create_all(e)

    with Session(e) as s:
        if args.reset:
            clear(s)
        if s.exec(select(Account)).first():
            print("已有客户数据，跳过（要重建加 --reset）")
            return

        # wecom_userid 是「演示态 actor='demo'」落到具体人的唯一钩子：
        # 没有它，销售在企微里打卡生成的计划 owner 为空，"我的拜访"就筛不到人。
        for i, (n, w, t, r) in enumerate([("孙凯", "sun.kai", "华东组", "ADMIN"),
                                          ("周敏", "zhou.min", "华东组", "SALES"),
                                          ("林伟", "lin.wei", "华南组", "SALES"),
                                          # 演示账号自己也要有业绩：否则「我的排名」把演示用户显示成 —，
                                          # 客户第一眼会以为系统没数据
                                          ("演示用户", "demo", "华东组", "SALES")], 1):
            s.add(User(id=i, name=n, wecom_userid=w, team=t, role=r))

        accounts = [
            ("上海晶科标签", "CN", "华东组", "ACTIVE"),
            ("苏州瑞和标签", "CN", "华东组", "ACTIVE"),
            ("宁波恒晟包装", "CN", "华东组", "ACTIVE"),
            ("杭州景明包装", "CN", "华东组", "POTENTIAL"),
            ("无锡佳禾薄膜", "CN", "华东组", "ACTIVE"),
            ("河内光源", "VN", "华南组", "ACTIVE"),
            ("曼谷印刷", "TH", "华南组", "POTENTIAL"),
            ("胡志明包装", "VN", "华南组", "ACTIVE"),
            ("东莞永联", "CN", "华南组", "POTENTIAL"),
            ("佛山三益", "CN", "华南组", "DORMANT"),
        ]
        for i, (n, c, t, life) in enumerate(accounts, 1):
            s.add(Account(id=i, name=n, name_norm=n, country=c, team=t, lifecycle=life,
                          currency={"CN": "CNY", "VN": "VND", "TH": "THB"}[c]))
            s.add(Contact(id=i, account_id=i, name="王工", role="技术", is_primary=True))

        # pid, aid, owner, bu, stage, 阶段进入距今天数, 金额, 币种, 关闭原因, 商机名, 下一步
        rows = [
            (1, 1, 2, "LABEL", "100", 6, 200000, "CNY", None, "年度耗材框架续签", "走合同用印，开票发首批"),
            (2, 2, 1, "LABEL", "90", 3, 90000, "CNY", None, "不锈钢铭牌蚀刻", "拿良率数据谈单价"),
            (3, 3, 1, "LABEL", "90", 8, 90000, "CNY", None, "铭牌单价谈判", "等测试报告回签"),
            (4, 4, 1, "LABEL", "START", 1, 40000, "CNY", None, "汽车内饰标首访", "补决策链与年用量"),
            (5, 5, 1, "LABEL", "30", 12, 30000, "CNY", None, "线缆标签二线", "带样品复访定规格"),
            (6, 6, 3, "UV_SYSTEM", "60", 15, 260000, "CNY", None, "印刷线灯头改造", "出功率密度测试方案"),
            (7, 7, 3, "LABEL", "START", 20, 80000, "THB", None, "丝印标试样", "等客户预算确认"),
            (8, 8, 3, "LABEL", "100", 5, 120000000, "VND", None, "食品标签首批", "安排第二批发货"),
            (9, 9, 3, "LABEL", "CLOSE", 25, 60000, "CNY", "PRICE", "丝印标账期", None),
            (10, 10, 1, "LABEL", "100", 90, 50000, "CNY", None, "复购耗材补单", "年度补单对账"),
            (11, 1, 2, "UV_SYSTEM", "30", 10, 180000, "CNY", None, "光伏线固化改造", "现场测 UV 能量"),
            (12, 3, 1, "LABEL", "60", 6, 70000, "CNY", None, "铭牌蚀刻二轮", "商务条款洽谈"),
            # 本年内的已成交，让「本年」列不是空壳
            (13, 8, 3, "LABEL", "100", 1, 100000, "CNY", None, "食品标签二期", "安排第二批发货"),
            (14, 6, 3, "UV_SYSTEM", "100", 60, 300000, "CNY", None, "灯头改造年度单", "年度保养排期"),
            (15, 2, 1, "LABEL", "100", 120, 250000, "CNY", None, "铭牌年度框架", "季度对账"),
            # 演示账号（user 4）自己的两条，让「我的排名」不是空壳
            (16, 6, 4, "UV_SYSTEM", "100", 2, 80000, "CNY", None, "灯头改造首单", "排产交付"),
            (17, 5, 4, "LABEL", "60", 4, 120000, "CNY", None, "线缆标签年度量", "等测试报告"),
            (18, 5, 4, "LABEL", "100", 3, 60000, "CNY", None, "佳禾薄膜补单", "开票发货"),
        ]
        for pid, aid, owner, bu, st, days_ago, amt, cur, reason, name, nxt in rows:
            s.add(Project(id=pid, account_id=aid, owner_id=owner, business_unit=bu, stage=st,
                          stage_entered_at=today - timedelta(days=days_ago),
                          value_amount=Decimal(str(amt)), currency=cur, close_reason=reason,
                          name=name, next_action=nxt, application_point=nxt,
                          value_basis="年用量×单价", value_confidence="MEDIUM"))
            if st == "100":
                s.add(StageTransitionLog(project_id=pid, from_stage="90", to_stage="100",
                                         actor_id=owner,
                                         occurred_at=datetime.combine(today - timedelta(days=days_ago),
                                                                      datetime.min.time()).replace(tzinfo=timezone.utc)))

        month_key = f"{today.year}-{today.month:02d}"
        s.add(SalesTarget(period=month_key, granularity="month", business_unit="ALL",
                          team="ALL", country="ALL", amount=Decimal("500000")))
        for uid, amt in ((1, 200000), (2, 150000), (3, 150000), (4, 100000)):
            s.add(SalesTarget(period=month_key, granularity="month", business_unit="ALL",
                              team="ALL", country="ALL", user_id=uid, amount=Decimal(str(amt))))
        qkey = f"{today.year}-Q{(today.month - 1) // 3 + 1}"
        s.add(SalesTarget(period=qkey, granularity="quarter", business_unit="ALL",
                          team="ALL", country="ALL", amount=Decimal("1500000")))
        for uid in (1, 2, 3, 4):
            s.add(SalesTarget(period=qkey, granularity="quarter", business_unit="ALL",
                              team="ALL", country="ALL", user_id=uid,
                              amount=Decimal("400000")))
        s.add(SalesTarget(period=f"{today.year}-W{today.isocalendar().week:02d}",
                          granularity="week", business_unit="ALL", team="ALL", country="ALL",
                          amount=Decimal("150000")))
        s.add(SalesTarget(period=f"{today.year}", granularity="year", business_unit="ALL",
                          team="ALL", country="ALL", amount=Decimal("3000000")))
        for uid in (1, 2, 3, 4):
            s.add(SalesTarget(period=f"{today.year}", granularity="year", business_unit="ALL",
                              team="ALL", country="ALL", user_id=uid,
                              amount=Decimal("1000000")))

        plans = [(1, 3, 0, "09:30", "DONE"), (2, 2, 1, "14:00", "DONE"),
                 (3, 1, 2, "10:00", "DONE"), (4, 5, 2, "16:00", "CHECKED"),
                 (5, 6, 3, "10:00", "PLANNED"), (6, 4, 4, "16:00", "PLANNED")]
        for i, (plan_id, project, offset, slot, st) in enumerate(plans, 1):
            d = week_start + timedelta(days=offset)
            cin = None
            if st in ("CHECKED", "DONE"):
                cin = datetime.combine(d, datetime.min.time()).replace(
                    hour=int(slot[:2]), minute=int(slot[3:]), tzinfo=timezone.utc)
            s.add(VisitPlan(id=plan_id, week_start=week_start, visit_date=d, time_slot=slot,
                            owner_id=1, project_id=project,
                            goal="确认年用量与预付比例" if project == 1 else "推进阶段并落地下一步",
                            status=st, checkin_at=cin,
                            checkin_lat=Decimal("31.2304"), checkin_lng=Decimal("121.4737") if cin else None))

        recs = [
            (1, 2, 3, "不锈钢铭牌蚀刻试样 3 万片，合格率 98%，客户要单价再降 3%",
             "生产确认 12 月中前 8 千片排产与交期", "拿良率数据谈单价，争取年度框架", 2, "生产"),
            (2, 1, 1, "年度框架续签，量 2 万 m²，预付 30% 已确认",
             "商务按 2 万 m² 出年度框架价，账期争 45 天", "走合同用印，开票发首批", 7, "报价"),
            (3, 5, 5, "线缆标签二线复制，客户认可一线性价比",
             "产品部核对二线基材同批次一致性", "下周带样品复访定规格", 5, "产品"),
        ]
        for rid, plan_id, project_id, consensus, needs, nxt, plus, kind in recs:
            acc = {1: 3, 2: 1, 3: 5}[rid]
            s.add(VisitRecord(id=rid, plan_id=plan_id, project_id=project_id, account_id=acc,
                              author_id=1, consensus=consensus, needs=needs, next_step=nxt,
                              next_at=today + timedelta(days=plus), status="SUBMITTED",
                              currency="CNY", price=Decimal("0"), qty=Decimal("1"),
                              updated_at=datetime.now(timezone.utc)))
            s.add(VisitSupport(record_id=rid, kind=kind, account_id=acc, requirement=needs,
                               status="OPEN", due_at=today + timedelta(days=plus)))

        s.add(Payment(project_id=1, order_code="SO-26-0001-1", amount_due=Decimal("200000"),
                      amount_paid=Decimal("120000"), currency="CNY",
                      due_date=today + timedelta(days=20), paid_at=today - timedelta(days=5)))
        s.add(Payment(project_id=10, order_code="SO-26-0002-1", amount_due=Decimal("50000"),
                      amount_paid=Decimal("50000"), currency="CNY",
                      due_date=today - timedelta(days=3), paid_at=today - timedelta(days=4)))
        s.commit()

    print("演示数据已写入：3 销售 / 10 客户 / 12 商机 / 6 站计划 / 3 条记录 / 目标 + 回款")


if __name__ == "__main__":
    main()
