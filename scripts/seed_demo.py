# -*- coding: utf-8 -*-
"""一键生成演示库 —— 让任何人 clone 下来就能看到有数据的界面。

为什么单独写脚本，而不是塞进启动钩子：
    启动钩子只能装「产品主数据」这种无副作用的参考数据。
    客户/项目是业务数据，自动种进生产库是事故隐患。
    所以演示数据必须是**显式命令**，且默认只在空库上跑。

用法：
    python3 -m scripts.seed_demo              # 用 data/sample 下的两份演示表
    python3 -m scripts.seed_demo --reset      # 先清空业务表再种（保产品库）
    python3 -m scripts.seed_demo --file a.xlsx b.xlsx

纪律：
    - 不清 product 表（那是官网主数据，与演示无关）
    - 已有客户/项目时拒绝执行，除非 --reset（防手滑把真实库覆盖）
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from sqlmodel import Session, select

from app.domain.models import (Account, Contact, Interaction, Product, Project,
                               Quote, StageTransitionLog, User)
from app.importer.parser import decide, parse_file
from app.services.importer_service import commit_import
from app.core.config import settings

# 演示用的销售团队：与阶段分布一起构成一个"真实感"的看板
DEMO_USERS = [
    ("张伟", "华东", "sales"),
    ("王强", "华南", "sales"),
    ("陈明", "东南亚", "sales"),
    ("王婷", "华北", "manager"),
]

# 演示报价单：直接落 CONFIRMED，好让 90 阶段门禁能走通
DEMO_QUOTES = [
    # (金额, 币种, 算法, 标题)
    (186000, "CNY", "label_area", "980mm × 300m × 20 卷"),
    (92000, "CNY", "label_area", "150mm × 500m × 12 卷"),
    (680000, "THB", "list_price", "S2000 Elite + UV LED 头"),
]


def _engine():
    from sqlmodel import create_engine
    url = settings.DATABASE_URL
    return create_engine(url, connect_args={"check_same_thread": False}
                         if url.startswith("sqlite") else {})


def _reset(s: Session) -> None:
    """清业务表，保留产品库与竞品映射（那是主数据，不是演示数据）"""
    for model in (Quote, StageTransitionLog, Interaction, Project, Contact, Account):
        for row in s.exec(select(model)).all():
            s.delete(row)
    s.commit()
    print("  已清空业务表（产品库保留）")


def _ensure_users(s: Session) -> dict[str, User]:
    users = {u.name: u for u in s.exec(select(User)).all()}
    for name, team, role in DEMO_USERS:
        if name not in users:
            u = User(name=name, team=team, role=role)
            s.add(u)
            s.commit()
            s.refresh(u)
            users[name] = u
    return users


def _spread_stages(s: Session) -> dict[str, int]:
    """把项目摊到六个阶段上。

    真实库若全是 START，看板会像一个"没人跟进的公司"，
    演示时要能看出阶段分布、SLA 超期、金额漏斗。
    """
    from datetime import date, timedelta
    projects = s.exec(select(Project)).all()
    # 目标分布比例：漏斗上宽下窄
    ratio = ["START", "START", "30", "30", "30", "60", "60", "90", "90", "100"]
    today = date.today()
    dist: dict[str, int] = {}
    for i, p in enumerate(projects):
        st = ratio[i % len(ratio)]
        p.stage = st
        # 停留天数递增，制造一部分超期（SLA 告警才有东西可看）
        p.stage_entered_at = today - timedelta(days=(i * 7) % 80)
        dist[st] = dist.get(st, 0) + 1
        s.add(p)
    s.commit()
    return dist


def _spread_owners(s: Session, users: dict[str, User]) -> None:
    """销售按区域分派，否则排行榜只有一个人有数据"""
    names = [n for n in ("张伟", "王强", "陈静") if n in users]
    for i, p in enumerate(s.exec(select(Project)).all()):
        p.owner_id = users[names[i % len(names)]].id
        s.add(p)
    s.commit()


def _seed_gate_evidence(s: Session) -> dict[str, int]:
    """给走到后面的项目补「门禁证据」。

    没有这些，30→60、60→90 永远红着，演示时点不动。
    这些数据本来该由业务操作产生（寄样、出报告、谈条款），
    演示库只能代替业务先铺好。

    补的依据是阶段：到了 30 说明送过样，到了 60 说明测试通过……
    即「阶段本身携带了它已经满足过的门禁」。
    """
    import json
    from datetime import datetime, timedelta, timezone

    order = {"START": 0, "30": 1, "60": 2, "90": 3, "100": 4}
    stat = {"samples": 0, "tests": 0, "terms": 0, "orders": 0}
    now = datetime.now(timezone.utc)

    for p in s.exec(select(Project)).all():
        lvl = order.get(p.stage, 0)

        if lvl >= 1:                                    # 过了 30 → 必然送过样
            if not s.exec(select(Interaction).where(Interaction.project_id == p.id,
                                                    Interaction.type == "SAMPLE")).first():
                sku = (p.products or "E-4812").split(",")[0].strip()
                s.add(Interaction(
                    project_id=p.id, type="SAMPLE", source="MANUAL",
                    content_summary=f"{sku} 送样 3m",
                    content_raw=f"寄样 {sku}，{p.application_point or ''}"[:200],
                    occurred_at=now - timedelta(days=20), confirmed=True,
                ))
                stat["samples"] += 1

        if lvl >= 2 and not p.test_result:              # 过了 60 → 测试必然通过
            p.test_result = "PASS"
            stat["tests"] += 1

        if lvl >= 3:                                    # 过了 90 → 商务条款已谈
            if not p.annual_volume:
                p.annual_volume = f"{800 + (p.id * 37) % 2200}㎡/年"
                stat["terms"] += 1
            if not p.delivery_terms:
                p.delivery_terms = json.dumps({
                    "delivery_place": "苏州工厂" if (p.id % 3) else "曼谷仓库",
                    "payment_terms": "月结30" if (p.id % 2) else "预付30%",
                    "currency": p.currency or "CNY",
                }, ensure_ascii=False)

        if lvl >= 4:                                    # 已成交 → 试单 + 回款
            if not s.exec(select(Interaction).where(Interaction.project_id == p.id,
                                                    Interaction.type == "ORDER")).first():
                for k in range(2):
                    s.add(Interaction(
                        project_id=p.id, type="ORDER", source="MANUAL",
                        content_summary=("第%d笔试单已回款" % (k + 1)) if k else ("第%d笔试单已发货" % (k + 1)),
                        tags="PAID" if k else "",
                        occurred_at=now - timedelta(days=30 - k * 12), confirmed=True,
                    ))
                    stat["orders"] += 1
        s.add(p)
    s.commit()
    return stat


def _seed_amounts(s: Session) -> int:
    """补齐金额与阶段历史。

    真实表里 99% 项目没有金额——那是业务现状，不是系统问题。
    但演示库如果照搬，看板第一眼就是「金额待补 99%」，
    看的人会以为系统不好用，其实是他自己的表没填。
    所以这里按阶段给一个合理的金额区间，并造出阶段转移历史，
    让「周期」「赢单率」这些指标有样本。
    """
    from datetime import datetime, timedelta, timezone
    from decimal import Decimal

    # 阶段越靠后，预期金额越大（漏斗常识）
    base = {"START": 60_000, "30": 120_000, "60": 260_000, "90": 420_000, "100": 520_000}
    n_amt = n_log = 0
    now = datetime.now(timezone.utc)

    for p in s.exec(select(Project)).all():
        if not p.value_amount:
            b = base.get(p.stage, 80_000)
            # 用 id 做伪随机，保证每次 seed 结果一致（可复现）
            p.value_amount = Decimal(b + (p.id * 7919) % b)
            p.value_basis = "预估"
            p.value_confidence = "MEDIUM"
            n_amt += 1

        # 阶段转移历史：按当前阶段倒推，每个阶段间隔 12~30 天
        if s.exec(select(StageTransitionLog).where(
                StageTransitionLog.project_id == p.id)).first():
            s.add(p)
            continue
        # 从最早一次转移往今天推：每阶段间隔 18~26 天，周期才像真的
        path = ["START", "30", "60", "90", "100"]
        cur = path.index(p.stage) if p.stage in path else 0
        gap = 18 + (p.id % 9)                     # 每个项目节奏略不同
        start = now - timedelta(days=gap * cur + 5)
        for k in range(cur):
            s.add(StageTransitionLog(
                project_id=p.id, from_stage=path[k], to_stage=path[k + 1],
                actor_id=1, evidence='{"seed": true}',
                occurred_at=start + timedelta(days=gap * k),
            ))
            n_log += 1
        s.add(p)
    s.commit()
    return {"amounts": n_amt, "logs": n_log}


def _seed_quotes(s: Session) -> int:
    """给靠后的项目补报价单：90 阶段没有报价单，门禁永远是红的，演示会很怪"""
    import json
    from decimal import Decimal
    projects = s.exec(select(Project).where(Project.stage.in_(["90", "100"]))).all()
    n = 0
    for i, p in enumerate(projects):
        if s.exec(select(Quote).where(Quote.project_id == p.id)).first():
            continue
        amount, cur, algo, title = DEMO_QUOTES[i % len(DEMO_QUOTES)]
        q = Quote(
            project_id=p.id, version=1, status="CONFIRMED",
            currency=cur, amount=Decimal(amount),
            breakdown=json.dumps({
                "algo": algo, "title": title,
                "lines": [{"label": "材料费", "formula": "演示数据", "amount": str(amount)}],
                "warnings": [],
            }, ensure_ascii=False),
        )
        s.add(q)
        n += 1
    s.commit()
    return n


def main() -> int:
    ap = argparse.ArgumentParser(description="生成演示库")
    ap.add_argument("--reset", action="store_true", help="先清空客户/项目/跟进")
    ap.add_argument("--file", nargs="*", help="指定跟进表，默认用 data/sample 下两份")
    args = ap.parse_args()

    engine = _engine()
    # 先确保表结构是最新的（加字段后老库要补列，否则一查就 no such column）
    from app.core.db import ensure_schema
    ensure_schema(engine)
    with Session(engine) as s:
        acc_n = len(s.exec(select(Account)).all())
        proj_n = len(s.exec(select(Project)).all())
        if (acc_n or proj_n) and not args.reset:
            print(f"库里已有 {acc_n} 个客户 / {proj_n} 个项目，未做任何修改。")
            print("确认要重建演示库，请加 --reset（产品库不受影响）。")
            return 1
        if args.reset:
            _reset(s)
        # 产品库是主数据，_reset 不动它；但全新部署时这里是空的，顺手装上，
        # 否则 seed 完显示「产品 0」，要等第一次起服务才有数据，容易让人以为坏了。
        from app.core.catalog import load_catalog
        s.commit()
        load_catalog(engine)

        files = [Path(f) for f in (args.file or [])] or \
                sorted(Path("data/sample").glob("*.xlsx"))
        files = [f for f in files if f.exists()]
        if not files:
            print("找不到演示表。请放到 data/sample/ 或用 --file 指定。")
            return 1

        users = _ensure_users(s)
        total_new = 0
        for f in files:
            projs = parse_file(f)
            res = commit_import(s, projs, decide(projs), actor="seed", dry_run=False)
            total_new += res.projects_new
            print(f"  {f.name}: 客户 +{res.accounts_new}，项目 +{res.projects_new}，"
                  f"跟进 +{res.interactions_new}")

        _spread_owners(s, users)
        dist = _spread_stages(s)
        ev = _seed_gate_evidence(s)
        am = _seed_amounts(s)
        qn = _seed_quotes(s)

        print()
        print(f"客户 {len(s.exec(select(Account)).all())} / "
              f"项目 {len(s.exec(select(Project)).all())} / "
              f"产品 {len(s.exec(select(Product)).all())} / 报价单 {qn}")
        print("阶段分布：" + "、".join(f"{k}×{v}" for k, v in sorted(dist.items())))
        print(f"门禁证据：送样 {ev['samples']}、测试结论 {ev['tests']}、"
              f"商务条款 {ev['terms']}、订单 {ev['orders']}")
        print(f"金额补齐 {am['amounts']} 个项目，阶段历史 {am['logs']} 条")
    print("\n演示库就绪。启动：uvicorn app.main:app --port 8100")
    return 0


if __name__ == "__main__":
    sys.exit(main())
