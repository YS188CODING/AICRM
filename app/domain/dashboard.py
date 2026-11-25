# -*- coding: utf-8 -*-
"""DASHBOARD 汇总计算。

三条原则（与 DATA-ARCHITECTURE.md §6 对齐）：
1. 算不出的指标返回 None，并在 nulls 里列名 —— 不用 0 冒充，0 会让达成率、回款率变成假数字。
2. 一个页面只用一个时间窗口，KPI / 漏斗 / 客户 / 拜访 / 排行口径同源，避免「KPI 说 8.6、排行加起来 9.2」。
3. 金额一律折 CNY 后比较（多币种不能直接相加，见 leaderboard.FX_TO_CNY）。
"""
from __future__ import annotations

from collections import Counter
from datetime import date, timedelta
from decimal import Decimal

from sqlmodel import Session, select

from app.domain.leaderboard import to_cny
from app.domain.models import (Account, Payment, Project, SalesTarget,
                               StageTransitionLog, User, VisitPlan, VisitRecord)

STAGES = ["START", "30", "60", "90", "100"]
# 加权概率：内部预测口径，不是赢率，也不是财务承诺
PROB = {"START": 0.05, "30": 0.15, "60": 0.35, "90": 0.65, "100": 0.95}
STAGE_LABEL = {"START": "线索", "30": "验证中", "60": "测试通过", "90": "商务推进",
               "100": "已下单", "CLOSE": "关闭"}
PERIOD_DAYS = {"week": 7, "month": 30, "quarter": 90, "year": 365}


def period_range(period: str, today: date | None = None) -> tuple[date, date]:
    """自然周期，不是滚动 N 天。「本周」= 本周一至今。"""
    today = today or date.today()
    if period == "week":
        return today - timedelta(days=today.weekday()), today
    if period == "quarter":
        q = ((today.month - 1) // 3) * 3 + 1
        return date(today.year, q, 1), today
    if period == "year":
        return date(today.year, 1, 1), today
    return date(today.year, today.month, 1), today


def period_full_end(period: str, today: date | None = None) -> date:
    """周期最后一天（含未来）。拜访计划要用它：本周还有几站没跑，不能只看到今天为止。"""
    today = today or date.today()
    if period == "week":
        return today - timedelta(days=today.weekday()) + timedelta(days=6)
    if period == "quarter":
        q = ((today.month - 1) // 3) * 3 + 1
        first_next = date(today.year + (1 if q == 10 else 0), (q + 3 - 1) % 12 + 1, 1)
        return first_next - timedelta(days=1)
    if period == "year":
        return date(today.year, 12, 31)
    first_next = date(today.year + (1 if today.month == 12 else 0),
                      (today.month % 12) + 1, 1)
    return first_next - timedelta(days=1)


def period_key(period: str, today: date | None = None) -> tuple[str, str]:
    """目标表用的期间键：(period, granularity)"""
    today = today or date.today()
    if period == "week":
        return f"{today.year}-W{today.isocalendar().week:02d}", "week"
    if period == "quarter":
        return f"{today.year}-Q{(today.month - 1) // 3 + 1}", "quarter"
    if period == "year":
        return f"{today.year}", "year"
    return f"{today.year}-{today.month:02d}", "month"


def _f(v) -> float | None:
    return None if v is None else round(float(v), 2)


def _target(rows: list[SalesTarget], *, bu: str | None, country: str | None,
            team: str | None, user_id: int | None, period: str,
            today: date, only_user: bool = False) -> float | None:
    """取最细匹配：个人 > 团队 > 国家 > 业务线 > 全公司。取不到返回 None。

    only_user=True 用于「个人排行」：个人没目标就返回 None，
    不拿团队/公司目标冒充个人目标 —— 否则排行会把公司目标摊到每个人头上。
    """
    pkey, gran = period_key(period, today)
    best: tuple[int, float] | None = None
    for t in rows:
        if t.period != pkey:
            continue
        if t.business_unit != "ALL" and bu and t.business_unit != bu:
            continue
        if t.country != "ALL" and country and t.country != country:
            continue
        if t.team != "ALL" and team and t.team != team:
            continue
        if t.user_id is not None:
            if t.user_id != user_id:
                continue
            score = 8
        else:
            if only_user:
                continue
            score = 0
        score += 4 if t.team != "ALL" else 0
        score += 2 if t.country != "ALL" else 0
        score += 1 if t.business_unit != "ALL" else 0
        amt = float(to_cny(t.amount, t.currency))
        # 粒度不同时按天数线性折算，只用于看趋势，界面需标「折算」
        if t.granularity != gran:
            amt = amt * PERIOD_DAYS.get(period, 30) / PERIOD_DAYS.get(t.granularity, 30)
        if best is None or score > best[0]:
            best = (score, round(amt, 2))
    return best[1] if best else None


def summary(engine, *, business_unit: str | None = None, country: str | None = None,
            team: str | None = None, sales: str | None = None, period: str = "month",
            actor_name: str | None = None, actor_is_manager: bool = True,
            today: date | None = None) -> dict:
    today = today or date.today()
    start, end = period_range(period, today)
    nulls: list[str] = []

    with Session(engine) as s:
        accounts = s.exec(select(Account)).all()
        users = {u.id: u for u in s.exec(select(User)).all()}
        projects = s.exec(select(Project)).all()
        targets = s.exec(select(SalesTarget)).all()
        payments = s.exec(select(Payment)).all()
        plans = s.exec(select(VisitPlan)).all()
        records = s.exec(select(VisitRecord)).all()
        transitions = s.exec(select(StageTransitionLog)).all()

    # ---- 筛选：国家 / 团队 / 业务线 / 销售
    if country == "OVERSEAS":
        accounts = [a for a in accounts if (a.country or "CN").upper() != "CN"]
    elif country:
        accounts = [a for a in accounts if (a.country or "CN").upper() == country.upper()]
    if team:
        accounts = [a for a in accounts if (a.team or "") == team]
    acc_ids = {a.id for a in accounts}

    def owner_ok(p: Project) -> bool:
        if not sales:
            return True
        u = users.get(p.owner_id) if p.owner_id else None
        return bool(u and u.name == sales)

    projects = [p for p in projects
                if p.account_id in acc_ids
                and (not business_unit or p.business_unit == business_unit)
                and owner_ok(p)]
    pids = {p.id for p in projects}

    # ---- 成交：本期首次进入 100 的商机（以阶段审计为准，缺失才退回 stage_entered_at）
    first100: dict[int, date] = {}
    for tr in transitions:
        if tr.to_stage != "100" or not tr.occurred_at:
            continue
        d = tr.occurred_at.date()
        if tr.project_id not in first100 or d < first100[tr.project_id]:
            first100[tr.project_id] = d

    def won_date(p: Project) -> date | None:
        if p.id in first100:
            return first100[p.id]
        return p.stage_entered_at if p.stage == "100" else None

    won_period = [p for p in projects
                  if p.stage == "100" and won_date(p) and start <= won_date(p) <= end]
    sale_cny = sum((to_cny(p.value_amount, p.currency) for p in won_period), Decimal("0"))

    target_cny = _target(targets, bu=business_unit, country=country, team=team,
                         user_id=None, period=period, today=today)
    if target_cny is None:
        nulls.append("target")
        rate, gap = None, None
    else:
        rate = round(float(sale_cny) / target_cny, 4) if target_cny else None
        gap = round(target_cny - float(sale_cny), 2)

    # ---- 回款
    my_pay = [x for x in payments if x.project_id in pids]
    if my_pay:
        paid = sum((to_cny(x.amount_paid, x.currency) for x in my_pay
                    if x.paid_at and start <= x.paid_at <= end), Decimal("0"))
        due = sum((to_cny(x.amount_due, x.currency) for x in my_pay), Decimal("0"))
        payment_block = {"paid": _f(paid), "due": _f(due),
                         "rate": round(float(paid) / float(due), 4) if due else None,
                         "ar": _f(due - paid)}
    else:
        nulls.append("payment")
        payment_block = {"paid": None, "due": None, "rate": None, "ar": None}

    # ---- 在谈管线
    open_p = [p for p in projects if p.stage in ("START", "30", "60", "90")]
    pipe_cny = sum((to_cny(p.value_amount, p.currency) for p in open_p), Decimal("0"))
    weighted = sum((to_cny(p.value_amount, p.currency)
                    * Decimal(str(PROB.get(p.stage, 0.1))) for p in open_p), Decimal("0"))
    new_count = sum(1 for p in open_p if p.stage == "START" and start <= p.stage_entered_at <= end)

    # ---- 漏斗（存量口径，不拿阶段相除算转化率）
    funnel = []
    for st in STAGES:
        rows = [p for p in projects if p.stage == st]
        amt = sum((to_cny(p.value_amount, p.currency) for p in rows), Decimal("0"))
        funnel.append({"stage": st, "label": STAGE_LABEL[st], "count": len(rows),
                       "cny": _f(amt),
                       "weighted": _f(amt * Decimal(str(PROB.get(st, 0.1))))})
    total_funnel = sum(x["count"] for x in funnel) or 1
    for x in funnel:
        x["share"] = round(x["count"] / total_funnel, 4)

    # ---- 客户四档：由商机推导，不落库、不双写
    by_acc: dict[int, list[Project]] = {}
    for p in projects:
        by_acc.setdefault(p.account_id, []).append(p)
    mix = {"POTENTIAL": 0, "APPROACH": 0, "CLOSE": 0, "LOST": 0}
    for a in accounts:
        ps = by_acc.get(a.id, [])
        if (a.lifecycle or "").upper() == "LOST" or (ps and all(p.stage == "CLOSE" for p in ps)):
            mix["LOST"] += 1
        elif any(p.stage == "100" for p in ps):
            mix["CLOSE"] += 1
        elif any(p.stage in ("30", "60", "90") for p in ps):
            mix["APPROACH"] += 1
        else:
            mix["POTENTIAL"] += 1
    mix_labels = {"POTENTIAL": "潜在", "APPROACH": "接洽", "CLOSE": "成交", "LOST": "流失"}
    acc_total = len(accounts)
    buckets = [{"key": k, "label": mix_labels[k], "count": v,
                "share": round(v / acc_total, 4) if acc_total else 0} for k, v in mix.items()]

    # ---- 拜访
    # 计划算「全周期」（含本周还没跑的站），打卡/记录率算「已到期部分」：
    # 周五还没到就把周计划算成未完成，会把销售的执行力显示得比实际差。
    p_end = period_full_end(period, today)
    plan_rows = [x for x in plans if x.project_id in pids]
    plan_in = [x for x in plan_rows if start <= (x.visit_date or x.week_start) <= p_end]
    due_in = [x for x in plan_in if (x.visit_date or x.week_start) <= today]
    checked = [x for x in due_in if x.status in ("CHECKED", "DONE")]
    rec_in = [r for r in records if r.status == "SUBMITTED" and r.project_id in pids
              and r.created_at and start <= r.created_at.date() <= p_end]
    visited_acc = {r.account_id for r in rec_in if r.account_id}
    rec_rate = round(len(rec_in) / len(due_in), 4) if due_in else None
    ck_rate = round(len(checked) / len(due_in), 4) if due_in else None
    todo = [{"text": r.next_step, "due": r.next_at.isoformat() if r.next_at else None}
            for r in rec_in if r.next_step][:3]

    # ---- 排行：本期 / MTD / YTD 同一算法，避免三列互相打脸
    def window_rank(w_start: date, w_end: date, target_period: str) -> list[dict]:
        """target_period 必须跟着窗口走：MTD 拿月目标，YTD 拿年目标。
        早期版本三列共用页面期间去取目标，导致 YTD 用月目标算出 150% 这种假达成。"""
        rows = []
        for uid, u in users.items():
            mine = [p for p in projects if p.owner_id == uid]
            if not mine:
                continue
            won = [p for p in mine if p.stage == "100"
                   and won_date(p) and w_start <= won_date(p) <= w_end]
            amt = sum((to_cny(p.value_amount, p.currency) for p in won), Decimal("0"))
            goal = _target(targets, bu=business_unit, country=country, team=team,
                           user_id=uid, period=target_period, today=today, only_user=True)
            visible = bool(actor_is_manager or (actor_name and u.name == actor_name))
            rows.append({"name": u.name,
                         "won": _f(amt) if visible else None,
                         "index": None if visible else _f(amt),
                         "goal": goal,
                         "rate": round(float(amt) / goal, 4) if (goal and visible) else None,
                         "visible": visible})
        rows.sort(key=lambda r: -(r["won"] if r["won"] is not None else (r["index"] or 0)))
        for i, r in enumerate(rows, 1):
            r["rank"] = i
        return rows

    rank_period = window_rank(start, end, period)
    rank_mtd = window_rank(date(today.year, today.month, 1), end, "month")
    rank_ytd = window_rank(date(today.year, 1, 1), end, "year")
    # 三列的表头百分比用「团队目标」做分母，跟上面 KPI 同一口径；
    # 个人目标合计做分母会跟 KPI 打架（50 万 vs 60 万），客户一眼就看出两个数不一样。
    team_goal = {key: _target(targets, bu=business_unit, country=country, team=team,
                             user_id=None, period=p, today=today)
                 for key, p in (("period", period), ("mtd", "month"), ("ytd", "year"))}

    if rec_rate is None:
        nulls.append("visit_record")
    if not any(r.get("goal") for r in rank_period):
        if "target" not in nulls:
            nulls.append("target")

    return {
        "filters": {"business_unit": business_unit, "country": country,
                    "team": team, "sales": sales, "time": period},
        "range": {"label": {"week": "本周", "month": "本月", "quarter": "本季",
                            "year": "本年"}.get(period, "本月"),
                  "start": start.isoformat(), "end": end.isoformat()},
        "kpi": {
            "sale": {"cny": _f(sale_cny), "target": target_cny, "rate": rate,
                     "gap": gap, "count": len(won_period)},
            "payment": payment_block,
            "pipeline": {"cny": _f(pipe_cny), "count": len(open_p),
                         "new_count": new_count, "weighted": _f(weighted)},
            "visits": {"count": len(rec_in), "accounts": len(visited_acc),
                       "record_rate": rec_rate, "checkin_rate": ck_rate},
        },
        "funnel": funnel,
        "customer_mix": {
            "total": acc_total, "buckets": buckets,
            "coverage": {"visited": len(visited_acc),
                         "ratio": round(len(visited_acc) / acc_total, 4) if acc_total else 0},
            "lost": {"count": len([p for p in projects if p.stage == "CLOSE"]),
                     "cny": _f(sum((to_cny(p.value_amount, p.currency)
                                    for p in projects if p.stage == "CLOSE"), Decimal("0"))),
                     "top_reasons": _lost_reasons(projects)},
        },
        "visit_exec": {"plans": len(plan_in), "due": len(due_in), "checked": len(checked),
                       "records": len(rec_in), "record_rate": rec_rate,
                       "checkin_rate": ck_rate, "todo": todo},
        "rank": {"period": rank_period, "mtd": rank_mtd, "ytd": rank_ytd,
                 "team_goal": team_goal},
        "nulls": sorted(set(nulls)),
        "as_of": today.isoformat(),
    }


def _lost_reasons(projects: list[Project]) -> list[dict]:
    """关闭原因分布。原表这一栏 100% 空缺，所以没数据就返回空数组，不编。"""
    c = Counter((p.close_reason or "UNKNOWN") for p in projects if p.stage == "CLOSE")
    return [{"reason": k, "count": v} for k, v in c.most_common(3)]
