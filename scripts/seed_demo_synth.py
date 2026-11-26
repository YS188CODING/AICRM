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
from app.core.db import ensure_schema                      # noqa: E402
from app.domain.models import (Account, Contact, Payment, Project, ProjectFile,  # noqa: E402
                               SalesTarget, StageTransitionLog, User, VisitPlan, VisitRecord,
                               VisitSupport)


def make_engine():
    url = settings.DATABASE_URL
    kw = {"check_same_thread": False} if url.startswith("sqlite") else {}
    return create_engine(url, connect_args=kw)


def clear(s: Session) -> None:
    for model in (VisitSupport, VisitRecord, VisitPlan, Payment, SalesTarget,
                  ProjectFile, StageTransitionLog, Project, Contact, Account, User):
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
    ensure_schema(e)          # 老库自动补新列（contact_person 等），MySQL 需手工 ALTER

    with Session(e) as s:
        if args.reset:
            clear(s)
        if s.exec(select(Account)).first():
            print("已有客户数据，跳过（要重建加 --reset）")
            return

        # wecom_userid 是「演示态 actor='demo'」落到具体人的唯一钩子：
        # 没有它，销售在企微里打卡生成的计划 owner 为空，"我的拜访"就筛不到人。
        for i, (n, w, t, r) in enumerate([("孙凯", "sun.kai", "CN_LABEL", "ADMIN"),
                                          ("周敏", "zhou.min", "CN_LABEL", "SALES"),
                                          ("林伟", "lin.wei", "ASIA_LABEL", "SALES_MANAGER"),
                                          # 演示账号自己也要有业绩：否则「我的排名」把演示用户显示成 —，
                                          # 客户第一眼会以为系统没数据
                                          ("演示用户", "demo", "UV", "SALES"),
                                          # 销售 A–J 共 10 人（用户在商机页定下的口径）；每人至少一条商机
                                          ("陈立", "chen.li", "CN_LABEL", "SALES"),
                                          ("黄凯", "huang.kai", "UV", "SALES_MANAGER"),
                                          ("许敏", "xu.min", "CN_LABEL", "SALES"),
                                          ("郑楠", "zheng.nan", "OVERSEA_LABEL", "SALES_MANAGER"),
                                          ("吴斌", "wu.bin", "OVERSEA_LABEL", "SALES"),
                                          ("罗晨", "luo.chen", "ASIA_LABEL", "SALES")], 1):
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
                          currency={"CN": "CNY", "VN": "VND", "TH": "THB"}[c],
                          payment_terms="NET%d" % (30 if i < 4 else 60)))
            s.add(Contact(id=i, account_id=i, name="王工", role="技术", is_primary=True,
                                phone="138%04d000%d" % (i, i % 10)))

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
            # 销售 E–J（user 5–10）各一条，让「销售 A–J 十人」下拉有真人、有真单
            (19, 4, 5, "LABEL", "START", 2, 35000, "CNY", None, "汽车标打样跟进", "寄样并约复访"),
            (20, 7, 6, "LABEL", "30", 9, 70000, "THB", None, "曼谷药标试产", "确认年用量"),
            (21, 8, 7, "LABEL", "60", 7, 90000000, "VND", None, "胡志明食品标二线", "测试报告回签"),
            (22, 9, 8, "LABEL", "90", 4, 150000, "CNY", None, "东莞标签年度框架", "谈付款条件"),
            (23, 3, 9, "UV_SYSTEM", "30", 11, 220000, "CNY", None, "宁波产线灯头替换", "出选型方案"),
            (24, 1, 10, "UV_SYSTEM", "60", 5, 260000, "CNY", None, "上海晶科 UV 试产线", "功率密度验证"),
        ]
        for pid, aid, owner, bu, st, days_ago, amt, cur, reason, name, nxt in rows:
            s.add(Project(id=pid, account_id=aid, owner_id=owner, business_unit=bu, stage=st,
                          code=f"OPP-{'L' if bu == 'LABEL' else 'U'}-{today:%y%m}-{pid:04d}",
                          stage_entered_at=today - timedelta(days=days_ago),
                          value_amount=Decimal(str(amt)), currency=cur, close_reason=reason,
                          name=name, next_action=nxt, application_point=nxt,
                          value_basis="年用量×单价", value_confidence="MEDIUM"))
            prev = {"30": "START", "60": "30", "90": "60", "100": "90"}.get(st)
            if prev:
                s.add(StageTransitionLog(project_id=pid, from_stage=prev, to_stage=st,
                                         actor_id=owner, note="演示：按门禁推进",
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

        # 打卡时间用本地时间（UTC+8）构造：之前用 UTC 存，页面上 09:30 的站显示成 16:30，
        # 客户一眼就看出来是假数据。打卡时间比时段晚 10~20 分钟，符合实际。
        tz_local = timezone(timedelta(hours=8))

        # 每站的「目标」必须对得上客户，不能都是「推进阶段并落地下一步」——
        # 拜访页左侧那行目标，是销售进场前唯一要读的一句话。
        plans = [
            # (plan_id, project, 天内偏移, 时段, 状态, 目标)
            (1, 1, 0, "09:30", "DONE",   "确认年用量与预付比例"),
            (2, 2, 1, "14:00", "DONE",   "试产良率数据谈年度单价"),
            (3, 5, 1, "10:00", "DONE",   "二线复制定基材规格"),
            (4, 3, 2, "16:00", "CHECKED", "框架合同用印与首批排产"),
            (5, 6, 3, "10:00", "PLANNED", "首访摸决策链与年用量"),
            (6, 4, 4, "16:00", "PLANNED", "预算确认与交期"),
        ]
        for plan_id, project, offset, slot, st, goal in plans:
            d = week_start + timedelta(days=offset)
            cin = None
            if st in ("CHECKED", "DONE"):
                hh, mm = int(slot[:2]), int(slot[3:]) + 12      # 到场 12 分钟后打卡
                cin = datetime.combine(d, datetime.min.time()).replace(
                    hour=hh + mm // 60, minute=mm % 60, tzinfo=tz_local)
            s.add(VisitPlan(id=plan_id, week_start=week_start, visit_date=d, time_slot=slot,
                            owner_id=1, project_id=project, goal=goal,
                            status=st, checkin_at=cin,
                            checkin_lat=Decimal("31.2304"),
                            checkin_lng=Decimal("121.4737") if cin else None))

        # 上一周的拜访与记录：本周列表里那条「上次 xx 的下一步」就来自这里。
        # 没有它，销售看不到上一站答应过什么，灰条永远是空的。
        prev_week = week_start - timedelta(days=7)
        pmap = {p.id: p.account_id for p in s.exec(select(Project)).all()}
        prev_plans = [
            (101, 1, 1, "10:00", "带年用量预测回客户，确认预付比例"),
            (102, 2, 2, "14:00", "出正式报价并申请 45 天账期"),
        ]
        for plan_id, project, offset, slot, goal in prev_plans:
            d = prev_week + timedelta(days=offset)
            cin = datetime.combine(d, datetime.min.time()).replace(
                hour=int(slot[:2]), minute=int(slot[3:]) + 12, tzinfo=tz_local)
            s.add(VisitPlan(id=plan_id, week_start=prev_week, visit_date=d, time_slot=slot,
                            owner_id=1, project_id=project, goal=goal,
                            status="DONE", checkin_at=cin,
                            checkin_lat=Decimal("31.2304"),
                            checkin_lng=Decimal("121.4737")))
        s.add(VisitRecord(id=101, plan_id=101, project_id=1, account_id=pmap.get(1), author_id=1,
                          consensus="客户认可年度框架思路，等财务批预付比例",
                          next_step="年底框架续签，预付 30%", status="SUBMITTED",
                          next_at=prev_week + timedelta(days=1 + 3),
                          updated_at=datetime.now(timezone.utc)))
        s.add(VisitRecord(id=102, plan_id=102, project_id=2, account_id=pmap.get(2), author_id=1,
                          consensus="报价已给，客户拿竞品价比，要求再降 3%",
                          next_step="补良率数据谈单价", status="SUBMITTED",
                          next_at=prev_week + timedelta(days=2 + 3),
                          updated_at=datetime.now(timezone.utc)))

        # 记录挂到计划上时，客户 id 必须从商机反查，
        # 手写映射在改过项目顺序后就会张冠李戴（记录挂到别人客户名下）。

        recs = [
            # (record_id, plan_id, project_id, 共识, 需要支持, 下一步, 几天后, 支持类型)
            (1, 2, 2, "不锈钢铭牌蚀刻试样 3 万片，合格率 98%，客户要单价再降 3%",
             "生产确认 12 月中前 8 千片排产与交期", "拿良率数据谈单价，争取年度框架", 2, "生产"),
            (2, 1, 1, "年度框架续签，量 2 万 m²，预付 30% 已确认",
             "商务按 2 万 m² 出年度框架价，账期争 45 天", "走合同用印，开票发首批", 7, "报价"),
            (3, 3, 5, "线缆标签二线复制，客户认可一线性价比",
             "产品部核对二线基材同批次一致性", "下周带样品复访定规格", 5, "产品"),
        ]
        for rid, plan_id, project_id, consensus, needs, nxt, plus, kind in recs:
            acc = pmap.get(project_id)
            s.add(VisitRecord(id=rid, plan_id=plan_id, project_id=project_id, account_id=acc,
                              author_id=1, consensus=consensus, needs=needs, next_step=nxt,
                              next_at=today + timedelta(days=plus), status="SUBMITTED",
                              currency="CNY", price=Decimal("0"), qty=Decimal("1"),
                              updated_at=datetime.now(timezone.utc)))
            s.add(VisitSupport(record_id=rid, kind=kind, account_id=acc, requirement=needs,
                               owner_dept={"生产": "生产", "报价": "商务", "产品": "产品"}.get(kind),
                               owner_name={"生产": "郑主管", "报价": "赵敏", "产品": "陈工"}.get(kind),
                               status="OPEN", due_at=today + timedelta(days=plus)))

        s.add(Payment(project_id=1, order_code="SO-26-0001-1", amount_due=Decimal("200000"),
                      amount_paid=Decimal("120000"), currency="CNY",
                      due_date=today + timedelta(days=20), paid_at=today - timedelta(days=5)))
        s.add(Payment(project_id=10, order_code="SO-26-0002-1", amount_due=Decimal("50000"),
                      amount_paid=Decimal("50000"), currency="CNY",
                      due_date=today - timedelta(days=3), paid_at=today - timedelta(days=4)))

        # ================================================================
        # v6 看板所需：四个团队 / 行业 / 授信与账期 / 未来 3-6 个月预计成交
        # 这一段只改「维度字段」和「补数据」，不动前面已经对好的金额与阶段，
        # 免得老截图和自查里的数字全变。
        # ================================================================
        TEAMS = {"CN_LABEL": "CHINA LABEL", "ASIA_LABEL": "ASIA LABEL",
                 "OVERSEA_LABEL": "OVERSEA LABEL", "UV": "UV"}
        # 人归队：LABEL 三个团队按区域，UV 独立一队；允许 LABEL 的人卖 UV（跨卖，个人业绩会分开算）
        for uid, team in {1: "CN_LABEL", 2: "CN_LABEL", 5: "CN_LABEL", 7: "CN_LABEL",
                          3: "ASIA_LABEL", 10: "ASIA_LABEL",
                          8: "OVERSEA_LABEL", 9: "OVERSEA_LABEL",
                          4: "UV", 6: "UV"}.items():
            u = s.get(User, uid)
            if u:
                u.team = team
                s.add(u)

        # 客户：行业 + 授信额度（折 CNY）+ 团队，和它的商机负责人保持一队
        IND = {1: "电子", 2: "日化", 3: "食品", 4: "医药", 5: "工业",
               6: "电子", 7: "日化", 8: "食品", 9: "电子", 10: "工业",
               11: "医药", 12: "食品", 13: "电子", 14: "食品"}
        TEAM_OF_ACC = {1: "CN_LABEL", 2: "CN_LABEL", 3: "CN_LABEL", 4: "CN_LABEL",
                       5: "CN_LABEL", 6: "ASIA_LABEL", 7: "ASIA_LABEL", 8: "ASIA_LABEL",
                       9: "CN_LABEL", 10: "CN_LABEL", 11: "OVERSEA_LABEL", 12: "OVERSEA_LABEL",
                       13: "OVERSEA_LABEL", 14: "CN_LABEL"}
        LIMIT = {1: 600000, 2: 300000, 3: 250000, 4: 200000, 5: 180000,
                 6: 400000, 7: 300000, 8: 350000, 9: 200000, 10: 150000,
                 11: 500000, 12: 450000, 13: 300000, 14: 220000}
        for aid, ind in IND.items():
            a = s.get(Account, aid)
            if a:
                a.industry = ind
                a.team = TEAM_OF_ACC.get(aid, a.team)
                a.credit_limit = Decimal(str(LIMIT.get(aid, 200000)))
                a.is_ka = aid in (1, 6, 11)      # 经理亲自带的 KA，团队业绩里要单独拆
                s.add(a)

        # 补三家海外客户 + UV 客户，否则 OVERSEA LABEL 与 UV 两队是空壳
        extra_acc = [
            (11, "德国莱茵标签", "DE", "OVERSEA_LABEL", "医药"),
            (12, "美国太平洋包装", "US", "OVERSEA_LABEL", "食品"),
            (13, "新加坡联合印刷", "SG", "OVERSEA_LABEL", "电子"),
            (14, "上海紫江彩印", "CN", "UV", "食品"),
        ]
        for aid, name, c, team, ind in extra_acc:
            if not s.get(Account, aid):
                s.add(Account(id=aid, name=name, name_norm=name, country=c, team=team,
                              industry=ind, lifecycle="ACTIVE", currency="CNY", payment_terms="NET60",
                              credit_limit=Decimal(str(LIMIT.get(aid, 200000)))))
                s.add(Contact(id=aid, account_id=aid, name="李经理", role="采购", is_primary=True,
                                phone="139%04d000%d" % (aid, aid % 10)))

        # 海外 + UV 的六条商机（id 25 起），负责人按队分，阶段铺开
        extra_rows = [
            # pid, aid, owner, bu, stage, days_ago, 金额, 币种, 商机名, 下一步
            (25, 11, 8, "LABEL", "90", 9, 320000, "CNY", "德国医药标年度框架", "谈 60 天账期与首批量"),
            (26, 12, 9, "LABEL", "60", 18, 280000, "CNY", "美国食品标二线", "等 FDA 材质确认"),
            (27, 13, 8, "LABEL", "30", 6, 150000, "CNY", "新加坡电子标打样", "寄样并约视频评审"),
            (28, 14, 4, "UV_SYSTEM", "60", 12, 210000, "CNY", "紫江彩印固化改造", "出功率密度方案"),
            (29, 9, 6, "UV_SYSTEM", "90", 5, 260000, "CNY", "永联灯头年度单", "谈备件年度价"),
            (30, 10, 6, "UV_SYSTEM", "START", 3, 90000, "CNY", "三益产线试机", "约现场测能量"),
        ]
        for pid, aid, owner, bu, st, days_ago, amt, cur, name, nxt in extra_rows:
            if s.get(Project, pid):
                continue
            s.add(Project(id=pid, account_id=aid, owner_id=owner, business_unit=bu, stage=st,
                          code=f"OPP-{'L' if bu == 'LABEL' else 'U'}-{today:%y%m}-{pid:04d}",
                          stage_entered_at=today - timedelta(days=days_ago),
                          value_amount=Decimal(str(amt)), currency=cur, name=name,
                          next_action=nxt, application_point=nxt,
                          value_basis="年用量×单价", value_confidence="MEDIUM"))
            prev = {"30": "START", "60": "30", "90": "60", "100": "90"}.get(st)
            if prev:
                s.add(StageTransitionLog(project_id=pid, from_stage=prev, to_stage=st,
                                         actor_id=owner, note="演示：按门禁推进",
                                         occurred_at=datetime.combine(
                                             today - timedelta(days=days_ago),
                                             datetime.min.time()).replace(tzinfo=timezone.utc)))

        # 负责人归队：LABEL 商机归客户所在团队的人，UV 商机归 UV 队（设备跨区域卖）。
        # 少留两条「LABEL 的人卖 UV」的跨卖单，个人表 LABEL/UV 两列都有数。
        UV_CROSS = {11: 2, 24: 1}
        TEAM_MEMBERS = {"CN_LABEL": [1, 2, 5, 7], "ASIA_LABEL": [3, 10],
                        "OVERSEA_LABEL": [8, 9]}
        uv_seq = [4, 6]
        seq_by_acc: dict[int, list[int]] = {}
        for p in sorted(s.exec(select(Project)).all(), key=lambda x: x.id):
            if p.business_unit == "UV_SYSTEM":
                if p.id in UV_CROSS:
                    owner = UV_CROSS[p.id]
                else:
                    owner = uv_seq[len(seq_by_acc.setdefault(-1, [])) % 2]
                    seq_by_acc[-1].append(1)
            else:
                team = TEAM_OF_ACC.get(p.account_id, "CN_LABEL")
                members = TEAM_MEMBERS[team]
                k = len(seq_by_acc.setdefault(p.account_id, []))
                owner = members[k % len(members)]
                seq_by_acc[p.account_id].append(1)
            p.owner_id = owner
            s.add(p)


        MONTH_AHEAD = {"90": 1, "60": 2, "30": 4, "START": 6}
        for p in s.exec(select(Project)).all():
            if p.stage in MONTH_AHEAD and not p.expected_close_date:
                p.expected_close_date = today + timedelta(days=30 * MONTH_AHEAD[p.stage])
                s.add(p)

        # 账期与授信：两笔已逾期、两笔 7 天内到期、一笔正常，CREDIT 板块才有话可说
        pay_plan = [
            # project, order, 应收, 已收, 到期日, 收款日, 最近跟进, 跟进结果
            (25, "SO-26-0011-1", 160000, 60000, today - timedelta(days=21), None,
             today - timedelta(days=2), "财务总监出差，承诺本周五付 4 万"),
            (26, "SO-26-0012-1", 140000, 40000, today - timedelta(days=9), None,
             today - timedelta(days=6), "对方要求先补交期说明才付款"),
            (27, "SO-26-0013-1", 150000, 0, today + timedelta(days=3), None,
             today - timedelta(days=1), "已提醒，等采购走付款流程"),
            (28, "SO-26-0014-1", 105000, 0, today + timedelta(days=6), None, None, None),
            (29, "SO-26-0015-1", 130000, 30000, today + timedelta(days=35), None, None, None),
            (30, "SO-26-0016-1", 45000, 45000, today - timedelta(days=2),
             today - timedelta(days=3), None, None),
        ]
        for pid, code, due, paid_amt, due_date, paid_at, fua, note in pay_plan:
            if not s.exec(select(Payment).where(Payment.order_code == code)).first():
                s.add(Payment(project_id=pid, order_code=code, amount_due=Decimal(str(due)),
                              amount_paid=Decimal(str(paid_amt)), currency="CNY",
                              due_date=due_date, paid_at=paid_at,
                              follow_up_at=fua, follow_up_note=note))

        # 目标：团队 × 业务线（月/年），个人 × 业务线（月/年）——个人 LABEL/UV 四个百分比要有分母
        team_month = {"CN_LABEL": 220000, "ASIA_LABEL": 120000,
                      "OVERSEA_LABEL": 90000, "UV": 70000}
        team_year = {"CN_LABEL": 2600000, "ASIA_LABEL": 1400000,
                     "OVERSEA_LABEL": 1100000, "UV": 900000}
        # 团队目标要能按业务线拆开看：ALL＝LABEL＋UV 两份之和，切 LABEL/UV 才不会没分母
        team_split = {"CN_LABEL": (190000, 30000), "ASIA_LABEL": (110000, 10000),
                      "OVERSEA_LABEL": (85000, 5000), "UV": (10000, 60000)}
        for team, amt in team_month.items():
            s.add(SalesTarget(period=month_key, granularity="month", business_unit="ALL",
                              team=team, country="ALL", amount=Decimal(str(amt))))
            s.add(SalesTarget(period=f"{today.year}", granularity="year", business_unit="ALL",
                              team=team, country="ALL", amount=Decimal(str(team_year[team]))))
            for bu, share in (("LABEL", team_split[team][0]), ("UV_SYSTEM", team_split[team][1])):
                s.add(SalesTarget(period=month_key, granularity="month", business_unit=bu,
                                  team=team, country="ALL", amount=Decimal(str(share))))
                s.add(SalesTarget(period=f"{today.year}", granularity="year", business_unit=bu,
                                  team=team, country="ALL",
                                  amount=Decimal(str(int(team_year[team] * share / amt)))))
        person = {1: ("LABEL", 80000, 700000), 2: ("LABEL", 70000, 600000),
                  3: ("LABEL", 60000, 500000), 4: ("UV_SYSTEM", 50000, 450000),
                  5: ("LABEL", 50000, 400000), 6: ("UV_SYSTEM", 40000, 350000),
                  7: ("LABEL", 40000, 350000), 8: ("LABEL", 45000, 400000),
                  9: ("LABEL", 45000, 380000), 10: ("LABEL", 40000, 320000)}
        for uid, (bu, m, y) in person.items():
            s.add(SalesTarget(period=month_key, granularity="month", business_unit=bu,
                              team="ALL", country="ALL", user_id=uid, amount=Decimal(str(m))))
            s.add(SalesTarget(period=f"{today.year}", granularity="year", business_unit=bu,
                              team="ALL", country="ALL", user_id=uid, amount=Decimal(str(y))))
            # 跨卖只给真的带 UV 单的两个人（孙凯、周敏），别给所有人发一条 0 目标，
            # 否则 UV 销售榜会挂 10 行 0%，看不出谁在卖设备
            cross = {1: ("UV_SYSTEM", 24000, 210000), 2: ("UV_SYSTEM", 21000, 180000)}
            if uid in cross:
                ob, om, oy = cross[uid]
                s.add(SalesTarget(period=month_key, granularity="month", business_unit=ob,
                                  team="ALL", country="ALL", user_id=uid, amount=Decimal(str(om))))
                s.add(SalesTarget(period=f"{today.year}", granularity="year", business_unit=ob,
                                  team="ALL", country="ALL", user_id=uid, amount=Decimal(str(oy))))

        s.commit()

    with Session(e) as s:
        n_user = len(s.exec(select(User)).all())
        n_acct = len(s.exec(select(Account)).all())
        n_proj = len(s.exec(select(Project)).all())
    print(f"演示数据已写入：{n_user} 人（含销售 A–J） / {n_acct} 客户 / {n_proj} 商机 / 6 站计划 / 3 条记录 / 目标 + 回款")


if __name__ == "__main__":
    main()



