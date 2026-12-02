# -*- coding: utf-8 -*-
"""DASHBOARD v6：业绩完成 / 客户漏斗与行业 / 商机总结 / CREDIT 四段。

口径（与 DATA-ARCHITECTURE.md §6 一致）：
1. 算不出返回 None，界面显示「—」，不用 0 冒充（0 会让达成率变成假 0%）。
2. 金额一律折 CNY 再比（to_cny）。
3. 团队归属看「商机负责人所在团队」：UV 设备跨区域卖，客户所在团队和卖设备的团队
   可以是两队，按客户团队算团队业绩会漏单。

四段的数据源：
- 业绩：Project 首次进 100 的日期（StageTransitionLog）→ MTD / YTD 成交额；SalesTarget 取目标。
- 客户：Project 阶段 → 漏斗；Project → Account.industry → 行业比例。
- 商机：在谈商机（START/30/60/90）+ expected_close_date → 未来 3/6 个月预估。
- CREDIT：Payment 未收部分（amount_due - amount_paid）+ due_date → 逾期 / 7 天内到期。
"""
from __future__ import annotations

from collections import Counter
from datetime import date, timedelta
from decimal import Decimal

from sqlmodel import Session, select

from app.domain.leaderboard import to_cny
from app.domain.models import (Account, Contact, Payment, Project, SalesTarget,
                               StageTransitionLog, User)

STAGES = ["START", "30", "60", "90", "100"]
PROB = {"START": 0.05, "30": 0.15, "60": 0.35, "90": 0.65, "100": 0.95}
TEAMS = [("CN_LABEL", "CHINA LABEL"), ("ASIA_LABEL", "ASIA LABEL"),
         ("OVERSEA_LABEL", "OVERSEA LABEL"), ("UV", "UV")]

# 行业口径（用户 2026-11-28 定稿）：LABEL 5 类 / UV 5 类，统一用代码，界面按语言翻译
IND_CODES = {
    "LABEL": ["PCB", "STEEL_CERAMIC", "OUTDOOR", "MEDICAL", "AUTO"],
    "UV_SYSTEM": ["OPT_MODULE", "ELEC_MFG", "AUTO", "MEDICAL", "RESEARCH"],
}
IND_ALIAS = {
    "PCB": "PCB", "STEEL_CERAMIC": "STEEL_CERAMIC", "STEEL": "STEEL_CERAMIC",
    "CERAMIC": "STEEL_CERAMIC", "OUTDOOR": "OUTDOOR", "OUTDOOR_ENERGY": "OUTDOOR",
    "MEDICAL": "MEDICAL", "MEDICAL_DEVICES": "MEDICAL", "AUTO": "AUTO",
    "AUTOMOTIVE": "AUTO", "OPT_MODULE": "OPT_MODULE", "OPTICAL_MODULE": "OPT_MODULE",
    "ELEC_MFG": "ELEC_MFG", "ELECTRONICS": "ELEC_MFG", "RESEARCH": "RESEARCH",
    "SCIENCE": "RESEARCH",
    # 旧演示口径
    "医药": "MEDICAL", "汽车": "AUTO", "工业": "STEEL_CERAMIC",
}


def _ind_code(bu: str, raw: str | None) -> str:
    """把档案里的行业归到 5 类；不在该线清单里的统一记 UNKNOWN（界面显示「未分类」）。"""
    s = (raw or "").strip()
    if not s:
        return "UNKNOWN"
    code = s.upper()
    if code in IND_ALIAS:
        code = IND_ALIAS[code]
    elif s in IND_ALIAS:
        code = IND_ALIAS[s]
    elif s == "电子":
        code = "ELEC_MFG" if bu == "UV_SYSTEM" else "PCB"
    else:
        code = "UNKNOWN"
    # PCB / 钢铁陶瓷 不是 UV 的类目，反过来 光模块/电子制造/科研 也不是 LABEL 的
    return code if code in IND_CODES.get(bu, []) else "UNKNOWN"



def _f(v) -> float | None:
    return None if v is None else round(float(v), 2)


def _rate(a: float | None, t: float | None) -> float | None:
    if a is None or t is None or t == 0:
        return None
    return round(a / t, 4)


def _won_dates(transitions) -> dict[int, date]:
    """商机第一次进 100 的日期：成交月份以审计为准，缺失才退回 stage_entered_at。"""
    first: dict[int, date] = {}
    for tr in transitions:
        if tr.to_stage != "100" or not tr.occurred_at:
            continue
        d = tr.occurred_at.date()
        if tr.project_id not in first or d < first[tr.project_id]:
            first[tr.project_id] = d
    return first


def _target(rows, *, period: str, team: str | None, user_id: int | None,
            bu: str | None) -> float | None:
    """取目标：个人 > 团队 > 全公司；bu=None 表示不分业务线（接受 ALL）。"""
    best: tuple[int, float] | None = None
    for t in rows:
        if t.period != period:
            continue
        if bu is not None and t.business_unit != "ALL" and t.business_unit != bu:
            continue
        if t.user_id is not None and t.user_id != user_id:
            continue
        if t.user_id is None and user_id is not None:
            continue
        if t.team != "ALL" and t.team != team:
            continue
        if t.business_unit != "ALL":
            if bu is None or t.business_unit != bu:
                continue
        elif bu is not None:
            # 不分业务线的目标（ALL）不能拿来算单条业务线的达成率：
            # 否则一条 10 万的全公司目标会同时变成 LABEL 和 UV 的分母，两列都假
            continue
        score = 8 if t.user_id else 0
        score += 4 if t.team != "ALL" else 0
        score += 2 if t.business_unit != "ALL" else 0
        amt = float(to_cny(t.amount, t.currency))
        if best is None or score > best[0]:
            best = (score, round(amt, 2))
    return best[1] if best else None


def summary(engine, *, view: str = "team", team: str | None = None,
            user_id: int | None = None, today: date | None = None,
            actor_role: str = "ADMIN", actor_team: str | None = None,
            actor_name: str | None = None, bu: str = "ALL",
            actor_scope: str = "") -> dict:
    """权限：ADMIN/BOSS 看全公司；SALES_MANAGER 只看本团队；
    SALES 只看本团队汇总 + 自己的个人数据（看不到同事的金额）。

    演示模式是 ADMIN，四个团队都能看到；真实登录的销售会被收窄到本团队。
    actor_scope=UV/LABEL 时再按业务线收一层：UV 的人只看 UV，标识线只看三个标识团队。
    """
    today = today or date.today()
    full = actor_role in ("ADMIN", "BOSS")
    if actor_role == "MARKETING" and (actor_scope or "").upper() == "ALL":
        full = True
    line = (actor_scope or "").upper()
    if line not in ("UV", "LABEL", "CN_LABEL", "ASIA_LABEL", "OVERSEA_LABEL"):
        line = ""
    if line == "UV":
        line_teams = ["UV"]
    elif line == "LABEL":
        line_teams = ["CN_LABEL", "ASIA_LABEL", "OVERSEA_LABEL"]
    else:
        line_teams = [line] if line else []
    if line and not full:
        bu = "UV" if line == "UV" else "LABEL"
    if full:
        pass
    elif actor_role == "SALES_MANAGER":
        team = actor_team or team
    else:
        team = actor_team or team                      # 销售：团队汇总固定为本团队
        user_id = None                                  # 个人视图稍后强制为自己
    mtd_start = date(today.year, today.month, 1)
    ytd_start = date(today.year, 1, 1)
    month_key = f"{today.year}-{today.month:02d}"
    year_key = f"{today.year}"

    with Session(engine) as s:
        accounts = {a.id: a for a in s.exec(select(Account)).all()}
        users = {u.id: u for u in s.exec(select(User)).all()}
        projects = s.exec(select(Project)).all()
        targets = s.exec(select(SalesTarget)).all()
        payments = s.exec(select(Payment)).all()
        transitions = s.exec(select(StageTransitionLog)).all()
        contacts = s.exec(select(Contact)).all()
    # 一户取一个主联系人（没有主联系人就拿第一个），用于逾期催收一键拨号
    phone_of: dict[int, dict] = {}
    for c in sorted(contacts, key=lambda z: (not z.is_primary, z.id or 0)):
        if c.account_id and c.account_id not in phone_of:
            phone_of[c.account_id] = {"name": c.name, "role": c.role, "phone": c.phone}

    won_at = _won_dates(transitions)

    me = next((u for u in users.values() if actor_name and u.name == actor_name), None)
    if not full and not line:
        team = (me.team if me else team) or team
    if not full:
        if view == "person":
            user_id = me.id if me else None
        else:
            user_id = None
    # 销售只能看自己；团队经理看本团队；ADMIN 看全公司
    allowed_people = None if full else (
        {u.id for u in users.values() if me and u.team == me.team}
        if actor_role == "SALES_MANAGER" else ({me.id} if me else set()))
    if line:
        visible_teams = list(line_teams)
    else:
        visible_teams = [code for code, _ in TEAMS] if full else \
            [code for code, _ in TEAMS if me and code == me.team]

    def won_date(p: Project) -> date | None:
        if p.id in won_at:
            return won_at[p.id]
        return p.stage_entered_at if p.stage == "100" else None

    def team_of(p: Project) -> str:  # noqa: ANN001
        u = users.get(p.owner_id) if p.owner_id else None
        return (u.team if u and u.team else "") or "UNASSIGNED"

    # 团队视角：team 为空＝全公司；个人视角：只看这个人的商机
    if view == "person":
        in_scope = [p for p in projects if p.owner_id == user_id]
    else:
        in_scope = [p for p in projects
                    if p.account_id in accounts and (not team or team_of(p) == team)]
    # 授信/回款不随业务线切：账期是客户层面的钱，切 UV 不能把 LABEL 的应收藏掉
    base_scope = in_scope
    # CREDIT 按角色再收一层：销售只看自己名下客户的账，经理看本团队，管理员看全公司。
    # 回收率是敏感数据，销售能看到同事的欠款等于把别人的提成摊在桌上。
    credit_scope = base_scope
    if actor_role not in ("ADMIN", "BOSS") and me:
        if actor_role == "SALES":
            credit_scope = [p for p in base_scope if p.owner_id == me.id]
        else:
            credit_scope = [p for p in base_scope
                            if (users.get(p.owner_id).team if users.get(p.owner_id) else None)
                            == me.team]
    if line_teams:
        in_scope = [p for p in in_scope if team_of(p) in line_teams]
    if bu != "ALL":
        in_scope = [p for p in in_scope if p.business_unit == bu]

    # ---- 1A 团队业绩：四个团队 MTD / YTD（不分业务线，团队总口径）
    team_rows = []
    for code, name in TEAMS:
        if code not in visible_teams:
            continue
        ps = [p for p in in_scope if team_of(p) == code]
        mtd = sum((to_cny(p.value_amount, p.currency) for p in ps
                   if p.stage == "100" and won_date(p) and mtd_start <= won_date(p) <= today),
                  Decimal("0"))
        ytd = sum((to_cny(p.value_amount, p.currency) for p in ps
                   if p.stage == "100" and won_date(p) and ytd_start <= won_date(p) <= today),
                  Decimal("0"))
        mtd_t = _target(targets, period=month_key, team=code, user_id=None,
                        bu=None if bu == "ALL" else bu)
        ytd_t = _target(targets, period=year_key, team=code, user_id=None,
                        bu=None if bu == "ALL" else bu)
        # 经理兼 KA：团队数字必须含经理本人（否则漏单），但要单独拆出来，
        # 否则「团队 118%」看不出是团队打的还是经理一个人打的
        mgr = next((u for u in users.values()
                    if (u.team or "") == code and u.role in ("SALES_MANAGER", "ADMIN", "BOSS")),
                   None)
        mine = [p for p in ps if mgr and p.owner_id == mgr.id]
        my_mtd = sum((to_cny(p.value_amount, p.currency) for p in mine
                      if p.stage == "100" and won_date(p) and mtd_start <= won_date(p) <= today),
                     Decimal("0"))
        my_ytd = sum((to_cny(p.value_amount, p.currency) for p in mine
                      if p.stage == "100" and won_date(p) and ytd_start <= won_date(p) <= today),
                     Decimal("0"))
        my_pipe = sum((to_cny(p.value_amount, p.currency) for p in mine
                       if p.stage in ("START", "30", "60", "90")), Decimal("0"))
        ka_ids = {p.account_id for p in mine
                  if accounts.get(p.account_id) and accounts[p.account_id].is_ka}
        team_rows.append({
            "code": code, "name": name,
            "members": [u.name for u in users.values() if (u.team or "") == code],
            "mtd": {"sale": _f(mtd), "target": mtd_t, "rate": _rate(float(mtd), mtd_t)},
            "ytd": {"sale": _f(ytd), "target": ytd_t, "rate": _rate(float(ytd), ytd_t)},
            "pipeline": _f(sum((to_cny(p.value_amount, p.currency) for p in ps
                               if p.stage in ("START", "30", "60", "90")), Decimal("0"))),
            "manager": ({"id": mgr.id, "name": mgr.name, "ka_count": len(ka_ids),
                         "mtd": {"sale": _f(my_mtd),
                                 "share": _rate(float(my_mtd), float(mtd))},
                         "ytd": {"sale": _f(my_ytd),
                                 "share": _rate(float(my_ytd), float(ytd))},
                         "pipeline": _f(my_pipe)} if mgr else None),
        })

    # ---- 1B 个人业绩：LABEL / UV 两套 MTD / YTD 达成率
    person_rows = []
    for uid, u in sorted(users.items(), key=lambda kv: kv[0]):
        if allowed_people is not None and uid not in allowed_people:
            continue
        ps = [p for p in projects if p.owner_id == uid]
        if not ps and not any(t.user_id == uid for t in targets):
            continue
        row = {"id": uid, "name": u.name, "team": u.team or "", "role": u.role or "SALES"}
        row["ka"] = len({p.account_id for p in ps
                         if accounts.get(p.account_id) and accounts[p.account_id].is_ka})
        for bu, key in (("LABEL", "label"), ("UV_SYSTEM", "uv")):
            bps = [p for p in ps if p.business_unit == bu]
            mtd = sum((to_cny(p.value_amount, p.currency) for p in bps
                       if p.stage == "100" and won_date(p) and mtd_start <= won_date(p) <= today),
                      Decimal("0"))
            ytd = sum((to_cny(p.value_amount, p.currency) for p in bps
                       if p.stage == "100" and won_date(p) and ytd_start <= won_date(p) <= today),
                      Decimal("0"))
            mtd_t = _target(targets, period=month_key, team=u.team, user_id=uid, bu=bu)
            ytd_t = _target(targets, period=year_key, team=u.team, user_id=uid, bu=bu)
            row[key] = {
                "mtd": {"sale": _f(mtd), "target": mtd_t, "rate": _rate(float(mtd), mtd_t)},
                "ytd": {"sale": _f(ytd), "target": ytd_t, "rate": _rate(float(ytd), ytd_t)},
                "open": _f(sum((to_cny(p.value_amount, p.currency) for p in bps
                                if p.stage in ("START", "30", "60", "90")), Decimal("0"))),
            }
        row["pipeline"] = _f(sum((to_cny(p.value_amount, p.currency) for p in ps
                                  if p.stage in ("START", "30", "60", "90")), Decimal("0")))
        # 合计（ALL）：LABEL + UV 合并，目标按两线之和（缺一条就按另一条）
        def _sum2(period):
            vals = [row[k][period]["sale"] for k in ("label", "uv")]
            tg = [row[k][period]["target"] for k in ("label", "uv") if row[k][period]["target"]]
            s = float(sum(vals))
            return {"sale": round(s, 2), "target": round(float(sum(tg)), 2) if tg else None,
                    "rate": _rate(s, float(sum(tg))) if tg else None}
        row["all"] = {"mtd": _sum2("mtd"), "ytd": _sum2("ytd"),
                      "open": round(float(row["label"]["open"] + row["uv"]["open"]), 2)}
        person_rows.append(row)

    if view == "person" and user_id is not None:
        person_rows = [r for r in person_rows if r["id"] == user_id]

    # ---- 2 客户漏斗 + 行业比例（分 LABEL / UV）
    def funnel_of(bu: str) -> list[dict]:
        bps = [p for p in in_scope if p.business_unit == bu]
        out = []
        for st in STAGES:
            rows = [p for p in bps if p.stage == st]
            out.append({"stage": st, "count": len(rows),
                        # 家数：一个客户可能同时开两条商机，看板按「家」数才不虚高
                        "accounts": len({p.account_id for p in rows if p.account_id}),
                        "cny": _f(sum((to_cny(p.value_amount, p.currency) for p in rows),
                                      Decimal("0")))})
        closed = [p for p in bps if p.stage == "CLOSE"]
        out.append({"stage": "CLOSE", "count": len(closed),
                    "accounts": len({p.account_id for p in closed if p.account_id}),
                    "cny": _f(sum((to_cny(p.value_amount, p.currency) for p in closed),
                                  Decimal("0")))})
        return out

    def industry_of(bu: str) -> dict:
        """行业比例按「客户 YTD 销售额」算（档案里没填 YTD 的，用它名下商机金额兜底）。
        客户归属以档案上的业务线为准，避免同一个客户在两条线都被算一次。"""
        ids = {aid for aid in {p.account_id for p in in_scope}
               if accounts.get(aid) and accounts[aid].business_unit == bu}
        proj_amt: dict[int, Decimal] = {}
        for p in in_scope:
            proj_amt[p.account_id] = proj_amt.get(p.account_id, Decimal("0")) + to_cny(p.value_amount, p.currency)
        bag: dict[str, dict] = {}
        ytd_total = 0.0
        for aid in ids:
            a = accounts[aid]
            if not a:
                continue
            code = _ind_code(bu, a.industry)
            amt = float(a.ytd_sales or 0)
            if amt <= 0:
                amt = _f(proj_amt.get(aid, Decimal("0"))) or 0.0
            ytd_total += amt
            b = bag.setdefault(code, {"name": code, "amount": 0.0, "count": 0})
            b["amount"] += amt
            b["count"] += 1
        total = sum(b["amount"] for b in bag.values()) or 1
        rows = sorted(bag.values(), key=lambda x: (x["name"] == "UNKNOWN", -x["amount"]))
        return {"industry": [{"name": b["name"], "count": b["count"], "cny": round(b["amount"], 2),
                              "share": round(b["amount"] / total, 4)} for b in rows],
                "ytd": round(ytd_total, 2), "n": len(ids)}

    # 客户状态：四档 潜在 / 接触谈判 / 成交 / 流失（按客户算，不按商机阶段）
    def states_of(bu: str) -> list[dict]:
        ids = {aid for aid in {p.account_id for p in in_scope}
               if accounts.get(aid) and accounts[aid].business_unit == bu}
        idx = {i: -1 for i in ids}
        for p in in_scope:
            if p.account_id in idx and p.stage in STAGES:
                idx[p.account_id] = max(idx[p.account_id], STAGES.index(p.stage))
        cnt = {"POTENTIAL": 0, "APPROACH": 0, "CLOSE": 0, "LOST": 0}
        for i in ids:
            own = (accounts[i].lifecycle or "").upper()
            k = idx[i]
            if own == "LOST":
                cnt["LOST"] += 1
            elif own == "DORMANT" and k < 0:
                cnt["LOST"] += 1
            elif own == "CLOSE":
                cnt["CLOSE"] += 1
            elif own == "APPROACH":
                cnt["APPROACH"] += 1
            else:
                cnt["POTENTIAL" if k < 0 else ("CLOSE" if k >= 3 else "APPROACH")] += 1
        tot = len(ids) or 1
        return [{"state": s, "count": cnt[s], "share": round(cnt[s] / tot, 4)}
                for s in ("POTENTIAL", "APPROACH", "CLOSE", "LOST")]

    lb = industry_of("LABEL")
    uv = industry_of("UV_SYSTEM")
    customer_block = {
        "label": {"funnel": funnel_of("LABEL"), "industry": lb["industry"], "ytd": lb["ytd"],
                  "states": states_of("LABEL"), "customers": lb["n"]},
        "uv": {"funnel": funnel_of("UV_SYSTEM"), "industry": uv["industry"], "ytd": uv["ytd"],
               "states": states_of("UV_SYSTEM"), "customers": uv["n"]},
    }

    # ---- 3 商机总结：各阶段「客户数」+ 未来 6 个月潜在量（含加权）
    def forecast_of(bu: str) -> dict:
        openp = [p for p in in_scope
                 if p.business_unit == bu and p.stage in ("START", "30", "60", "90")]
        months = []
        for k in range(1, 7):
            y = today.year + (today.month - 1 + k) // 12
            m = (today.month - 1 + k) % 12 + 1
            mk = f"{y}-{m:02d}"
            rows = [p for p in openp if p.expected_close_date
                    and f"{p.expected_close_date.year}-{p.expected_close_date.month:02d}" == mk]
            amt = sum((to_cny(p.value_amount, p.currency) for p in rows), Decimal("0"))
            wamt = sum((to_cny(p.value_amount, p.currency) * Decimal(str(PROB.get(p.stage, 0.1)))
                        for p in rows), Decimal("0"))
            months.append({"month": mk, "count": len(rows), "cny": _f(amt),
                           "weighted": _f(wamt)})
        no_date = [p for p in openp if not p.expected_close_date]
        # 每个客户算一次：按它最靠后的阶段归档，避免一个客户在五格里各算一遍
        ids = {aid for aid in {p.account_id for p in in_scope}
               if accounts.get(aid) and accounts[aid].business_unit == bu}
        idx = {i: -1 for i in ids}
        amt_by_acc: dict[int, Decimal] = {}
        for p in in_scope:
            if p.account_id not in idx:
                continue
            v = to_cny(p.value_amount, p.currency)
            amt_by_acc[p.account_id] = amt_by_acc.get(p.account_id, Decimal("0")) + v
            if p.stage in STAGES:
                idx[p.account_id] = max(idx[p.account_id], STAGES.index(p.stage))
        stages = []
        for st in STAGES:
            rows = [i for i, k in idx.items() if STAGES[k] == st]
            stages.append({"stage": st, "count": len(rows),
                           "cny": _f(sum((amt_by_acc.get(i, Decimal("0")) for i in rows),
                                         Decimal("0")))})
        return {
            "months": months,
            "next3": {"count": sum(x["count"] for x in months[:3]),
                      "cny": round(sum(x["cny"] or 0 for x in months[:3]), 2),
                      "weighted": round(sum(x["weighted"] or 0 for x in months[:3]), 2)},
            "next4_6": {"count": sum(x["count"] for x in months[3:]),
                        "cny": round(sum(x["cny"] or 0 for x in months[3:]), 2),
                        "weighted": round(sum(x["weighted"] or 0 for x in months[3:]), 2)},
            "next6": {"count": sum(x["count"] for x in months),
                      "cny": round(sum(x["cny"] or 0 for x in months), 2),
                      "weighted": round(sum(x["weighted"] or 0 for x in months), 2)},
            "stages": stages,
            "no_date": {"count": len(no_date),
                        "cny": _f(sum((to_cny(p.value_amount, p.currency) for p in no_date),
                                      Decimal("0")))},
        }

    pipeline_block = {"label": forecast_of("LABEL"), "uv": forecast_of("UV_SYSTEM")}

    # ---- 4 CREDIT：授信占用 / 逾期 / 7 天内到期
    scoped_pids = {p.id for p in credit_scope}
    scoped_accs = {p.account_id for p in credit_scope}
    pays = [x for x in payments if x.project_id in scoped_pids]
    limit_total = sum((to_cny(accounts[a].credit_limit, "CNY") for a in scoped_accs
                       if accounts.get(a) and accounts[a].credit_limit), Decimal("0"))

    def outstanding(x: Payment) -> Decimal:
        return to_cny((x.amount_due or 0) - (x.amount_paid or 0), x.currency)

    open_pays = [x for x in pays if outstanding(x) > 0]
    overdue = [x for x in open_pays if x.due_date and x.due_date < today]
    upcoming = [x for x in open_pays if x.due_date and today <= x.due_date <= today + timedelta(days=7)]

    def pay_row(x: Payment) -> dict:
        p = next((q for q in credit_scope if q.id == x.project_id), None)
        a = accounts.get(p.account_id) if p else None
        ct = phone_of.get(a.id, {}) if a else {}
        return {"account": a.name if a else "—",
                "account_id": a.id if a else None,
                "project": (p.name or p.code) if p else "—",
                "team": team_of(p) if p else "",
                "amount": _f(outstanding(x)),
                "due": x.due_date.isoformat() if x.due_date else None,
                "days": (x.due_date - today).days if x.due_date else None,
                "owner": users.get(p.owner_id).name if p and users.get(p.owner_id) else "—",
                "contact": ct.get("name"),
                "contact_role": ct.get("role"),
                "phone": ct.get("phone"),
                "terms": a.payment_terms if a else None,
                "region": a.country if a else None,
                "follow_up": x.follow_up_at.isoformat() if x.follow_up_at else None,
                "follow_days": (today - x.follow_up_at).days if x.follow_up_at else None,
                "follow_note": x.follow_up_note,
                "pay_id": x.id}

    def acc_of(x: Payment):
        p = next((q for q in credit_scope if q.id == x.project_id), None)
        return p.account_id if p else None

    over_sorted = sorted(overdue, key=lambda z: (z.due_date or today))

    # ---- v29 DSO：应收 ÷ 日均销售额。日均用 YTD 销售额 ÷ 年初至今天数，
    # 不用"本月销售额"——月初月末跳变太狠，1 号能算出 200 天，没有指导意义。
    dso_used = sum((outstanding(x) for x in open_pays), Decimal("0"))
    ytd_sales_scope = sum(
        (to_cny(accounts[a].ytd_sales, accounts[a].currency)
         for a in scoped_accs if accounts.get(a) and accounts[a].ytd_sales),
        Decimal("0"))
    day_no = max(today.timetuple().tm_yday, 1)
    dso_days = (float(dso_used) / (float(ytd_sales_scope) / day_no)
                if ytd_sales_scope else None)

    # ---- v29 回款额：按 paid_at 归期间。不能拿 amount_paid 直接加总，
    # 那是"累计收到"，混上往年就会让 YTD 回款额虚高。
    year_start = date(today.year, 1, 1)
    month_start = date(today.year, today.month, 1)

    def paid_since(since: date) -> Decimal:
        return sum((to_cny(x.amount_paid, x.currency) for x in pays
                    if x.paid_at and x.paid_at >= since), Decimal("0"))

    credit_block = {
        "paid": {"ytd": _f(paid_since(year_start)), "mtd": _f(paid_since(month_start)),
                 "basis": "按 paid_at 归属期间",
                 "has_data": any(x.paid_at for x in pays)},
        "dso": {"days": round(dso_days, 1) if dso_days is not None else None,
                "receivable": _f(dso_used),
                "daily_sales": _f(float(ytd_sales_scope) / day_no) if ytd_sales_scope else None,
                "basis": f"YTD 销售额 ÷ {day_no} 天",
                "target": 60,
                "has_data": dso_days is not None},
        "limit": _f(limit_total),
        "used": _f(sum((outstanding(x) for x in open_pays), Decimal("0"))),
        "used_rate": _rate(float(sum((outstanding(x) for x in open_pays), Decimal("0"))),
                           float(limit_total) if limit_total else None),
        "overdue": {"count": len(overdue),
                    "amount": _f(sum((outstanding(x) for x in overdue), Decimal("0"))),
                    "customers": len({acc_of(x) for x in overdue if acc_of(x)}),
                    "worst_days": max([(today - x.due_date).days for x in overdue
                                       if x.due_date] or [0]),
                    "untracked": len([x for x in overdue
                                      if not x.follow_up_at
                                      or (today - x.follow_up_at).days > 7]),
                    "rows": [pay_row(x) for x in over_sorted[:6]]},
        "upcoming": {"count": len(upcoming),
                     "amount": _f(sum((outstanding(x) for x in upcoming), Decimal("0"))),
                     "rows": [pay_row(x) for x in sorted(upcoming, key=lambda z: z.due_date or today)]},
        "scope": ("ALL" if actor_role in ("ADMIN", "BOSS") else
                  "SELF" if actor_role == "SALES" else "TEAM"),
    }

    return {
        "as_of": today.isoformat(),
        "view": view,
        "team": team,
        "bu": bu,
        "scope": {"role": actor_role, "can_see_all": full, "team": me.team if me else None,
                  "teams": visible_teams, "me": me.id if me else None},
        "user": {"id": user_id, "name": users[user_id].name if user_id in users else None},
        "period": {"mtd": month_key, "ytd": year_key},
        "teams": team_rows,
        "people": person_rows,
        "customer": customer_block,
        "pipeline": pipeline_block,
        "credit": credit_block,
    }
