# -*- coding: utf-8 -*-
"""商机（Opportunity = project）接口：手机竖屏「商机」页所需的最小闭环。

设计口径（与前端原型一致，改动请同步前端）：
- 一条商机只属一条业务线：LABEL 材料线 / UV_SYSTEM 设备线。设备与材料同时卖 → 建两条商机。
- 商机金额不手填 = Σ(行数量 × 行单价 LIST PRICE)。
- 商机编码服务端生成，格式 OPP-{U|L}-{YYMM}-{0001}，生成后不可改（序列表 code_seq 递增）。
- 市场（country）记在商机上，默认继承客户；筛选值 CN/TH/VN/OVERSEAS。
- 潜在销售额 = 30/60/90/100 阶段金额合计，原值不打折；START 不计。
- WINRATE = 90 阶段客户数 ÷ 起点项目数；LOST RATE = CLOSE 个数 ÷ 起点项目数。
- 30→90 平均天数取自 stage_transition 实测；无历史的项目不参与，返回 null 让前端标注估算。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import re
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlmodel import Session, create_engine, select

from app.auth import require_login_write
from app.core.config import settings
from app.domain.keywords import extract_facts, extract_keywords, summarize
from app.domain.leaderboard import to_cny
from app.domain.models import (Account, CodeSeq, Interaction, Product, Project,
                               ProjectFile, ProjectItem, Quote, StageTransitionLog,
                               User, VisitPlan, VisitRecord)
from app.services import storage

def _engine():
    url = settings.DATABASE_URL
    if url.startswith("sqlite"):
        return create_engine(url, connect_args={"check_same_thread": False})
    return create_engine(url)

engine = _engine()

router = APIRouter(prefix="/api", tags=["opportunities"])

STAGE_ORDER = ["START", "30", "60", "90", "100", "CLOSE"]
AMT_STAGES = ["30", "60", "90", "100"]
BU_DB = {"UV": "UV_SYSTEM", "UV_SYSTEM": "UV_SYSTEM", "LABEL": "LABEL"}
BU_API = {"UV_SYSTEM": "UV", "LABEL": "LABEL"}
MARKET_API = {"CN": "中国", "TH": "泰国", "VN": "越南", "OVERSEAS": "海外"}
MARKET_DB = {v: k for k, v in MARKET_API.items()}
MARKET_ALIAS = {"中国": "CN", "泰国": "TH", "越南": "VN", "海外": "OVERSEAS"}   # 也接受中文直接传


def _bu_api(v: str | None) -> str:
    return BU_API.get(v or "", v or "")


def _bu_db(v: str | None) -> str:
    if not v or v.upper() == "ALL":
        return ""
    x = BU_DB.get(v) or BU_DB.get(v.upper())
    if not x:
        raise HTTPException(400, f"未知业务线：{v}（应为 UV / LABEL）")
    return x


def _market_db(v: str | None) -> str:
    if not v or v.upper() == "ALL":
        return ""
    return MARKET_ALIAS.get(v) or MARKET_ALIAS.get(MARKET_API.get(v, ""), v)


def _market_api(v: str | None, country_fallback: str | None) -> str:
    c = v or country_fallback or "CN"
    return MARKET_API.get(c, c)


def _dec(v: Any) -> Decimal:
    return v if isinstance(v, Decimal) else Decimal(str(v or 0))


def gen_code(s: Session, bu_db: str) -> str:
    """服务端序列生成编码：OPP-U-2611-0007。并发安全靠「单行 + 唯一键」，不用查最大号。"""
    now = datetime.now()
    key = f"OPP-{'U' if bu_db == 'UV_SYSTEM' else 'L'}-{now.strftime('%y%m')}"
    row = s.get(CodeSeq, key)
    if row is None:
        row = CodeSeq(key=key, value=0)
        s.add(row)
        s.flush()
    row.value = (row.value or 0) + 1
    s.add(row)
    return f"{key}-{row.value:04d}"


def _items_of(s: Session, pid: int) -> list[ProjectItem]:
    return list(s.exec(select(ProjectItem).where(ProjectItem.project_id == pid)
                       .order_by(ProjectItem.seq, ProjectItem.id)).all())


def _amount(s: Session, pid: int, fallback: Decimal | None,
            currency: str | None = None) -> Decimal:
    """商机金额，统一折 CNY。越南盾/泰铢不折算会把管线金额吹成 1.2 亿这种假数。"""
    rows = _items_of(s, pid)
    if rows:
        return sum((to_cny(_dec(r.amount), r.currency or currency) for r in rows), Decimal(0))
    return to_cny(_dec(fallback), currency)


def opp_json(s: Session, p: Project, acct: Account | None = None,
             items: list[ProjectItem] | None = None, owner: User | None = None) -> dict:
    acct = acct or s.get(Account, p.account_id)
    items = items if items is not None else _items_of(s, p.id)
    owner = owner or (s.get(User, p.owner_id) if p.owner_id else None)
    amount = sum((_dec(r.amount) for r in items), Decimal(0)) if items else _dec(p.value_amount)
    earliest = min((r.expected_month for r in items if r.expected_month), default=None)
    return {
        "id": p.id,
        "code": p.code,
        "name": p.name or p.application_point,
        "account_id": p.account_id,
        "account_name": acct.name if acct else None,
        "business_unit": _bu_api(p.business_unit),
        "country": _market_api(p.country, acct.country if acct else None),
        "country_code": p.country or (acct.country if acct else "CN"),
        "stage": p.stage,
        "amount": float(amount),
        "currency": p.currency or "CNY",
        "expected_month": earliest or (p.expected_close_date.strftime("%Y-%m") if p.expected_close_date else None),
        "days_in_stage": (date.today() - p.stage_entered_at).days if p.stage_entered_at else None,
        "owner_id": p.owner_id,
        "owner_name": owner.name if owner else None,
        "next_action": p.next_action,
        "detail": p.application_point,
        "contact_person": p.contact_person,
        "estimate": float(_dec(p.value_amount)) if not items else None,
        "keywords": extract_keywords(p.application_point),
        "facts": extract_facts(p.application_point),
        "close_reason": p.close_reason,
        "items": [{
            "id": r.id, "seq": r.seq, "model": r.model, "brand": r.brand,
            "business_unit": _bu_api(r.business_unit),
            "qty": float(_dec(r.qty)), "unit_price": float(_dec(r.unit_price)),
            "amount": float(_dec(r.amount)), "currency": r.currency,
            "expected_month": r.expected_month,
        } for r in items],
    }


def _team_of(p: Project, acct: Account | None) -> str:
    """团队口径（库里没有部门字段，按业务线＋落地国推）：uv / label-cn / label-os。"""
    if p.business_unit == "UV_SYSTEM":
        return "uv"
    eff = p.country or (acct.country if acct else None) or "CN"
    return "label-cn" if eff == "CN" else "label-os"


def _filtered(s: Session, bu: str | None, market: str | None, owner_id: int | None,
              stage: str | None, q: str | None, team: str | None = None) -> list[Project]:
    rows = list(s.exec(select(Project)).all())
    bu_db = _bu_db(bu)
    mk = _market_db(market)
    out: list[Project] = []
    acct_cache: dict[int, Account] = {}

    def acct_of(p: Project) -> Account | None:
        if p.account_id not in acct_cache:
            a = s.get(Account, p.account_id)
            if a:
                acct_cache[p.account_id] = a
        return acct_cache.get(p.account_id)

    for p in rows:
        if bu_db and p.business_unit != bu_db:
            continue
        if owner_id and p.owner_id != owner_id:
            continue
        if stage and stage.upper() != "ALL" and p.stage != stage.upper():
            continue
        if team and _team_of(p, acct_of(p)) != team:
            continue
        if mk:
            eff = p.country or (acct_of(p).country if acct_of(p) else None) or "CN"
            if eff != mk:
                continue
        if q:
            acct = acct_of(p)
            hay = " ".join([p.name or "", p.application_point or "",
                            (acct.name if acct else ""), p.code or ""]).lower()
            if q.lower() not in hay:
                continue
        out.append(p)
    return out


# ---------------------------------------------------------------- 列表
@router.get("/opportunities")
def list_opportunities(bu: str | None = None, market: str | None = None,
                       team: str | None = None,
                       owner_id: int | None = None, stage: str | None = None,
                       q: str | None = None, limit: int = Query(500, le=2000)):
    with Session(engine) as s:
        rows = _filtered(s, bu, market, owner_id, stage, q, team)
        rows.sort(key=lambda p: (-(p.stage_entered_at and (date.today() - p.stage_entered_at).days or 0), p.id))
        return {"count": len(rows),
                "items": [opp_json(s, p) for p in rows[:limit]],
                # 主页概括：这批商机详情里的高频关键词（规则抽取，可解释）
                "keyword_summary": summarize(p.application_point for p in rows)}


# ---------------------------------------------------------------- 统计（漏斗 / 转化 / GAP）
@router.get("/opportunities/stats")
def opportunity_stats(bu: str | None = None, market: str | None = None,
                      team: str | None = None,
                      owner_id: int | None = None, target: float | None = None,
                      signed: float | None = None):
    with Session(engine) as s:
        rows = _filtered(s, bu, market, owner_id, None, None, team)
        by_stage: dict[str, list[Project]] = {}
        for p in rows:
            by_stage.setdefault(p.stage, []).append(p)

        def amt(ps: list[Project]) -> float:
            return float(sum((_amount(s, p.id, p.value_amount, p.currency) for p in ps), Decimal(0)))

        base_n = len([p for p in rows if p.stage != "CLOSE"])
        non_close = [p for p in rows if p.stage != "CLOSE"]
        pipeline = float(sum((_amount(s, p.id, p.value_amount, p.currency)
                              for p in non_close if p.stage in AMT_STAGES), Decimal(0)))
        win_custs = len({p.account_id for p in by_stage.get("90", [])})
        lost = len(by_stage.get("CLOSE", []))

        # 30→90 实测：每条商机取第一次到 30、第一次到 90 的时间差
        logs = list(s.exec(select(StageTransitionLog)).all())
        first30: dict[int, datetime] = {}
        first90: dict[int, datetime] = {}
        for lg in logs:
            if lg.to_stage == "30" and lg.project_id not in first30:
                first30[lg.project_id] = lg.occurred_at
            if lg.to_stage == "90" and lg.project_id not in first90:
                first90[lg.project_id] = lg.occurred_at
        gaps = [(first90[k] - first30[k]).days for k in first90 if k in first30
                and first90[k] and first30[k] and (first90[k] - first30[k]).days >= 0]
        cycle_real = round(sum(gaps) / len(gaps), 1) if gaps else None

        # 分层口径：公司 → 团队 → 销售，逐级只加一层筛选，同一算法、同一批商机，
        # 保证「公司合计 ≥ 团队合计 ≥ 销售本人」且相加对得上，不各自估算。
        def live_rows(rows_: list[Project]) -> list[Project]:
            return [p for p in rows_ if p.stage != "CLOSE" and p.stage in AMT_STAGES]

        comp = live_rows(_filtered(s, bu, market, None, None, None, None))
        team_l = live_rows(_filtered(s, bu, market, None, None, None, team)) if team else comp
        own_l = live_rows(_filtered(s, bu, market, owner_id, None, None, team))
        by_team: dict[str, list[Project]] = {}
        for p in comp:
            by_team.setdefault(_team_of(p, s.get(Account, p.account_id)), []).append(p)
        by_owner: dict[int | None, list[Project]] = {}
        for p in comp:
            by_owner.setdefault(p.owner_id, []).append(p)
        owners_out = []
        for oid, ps in by_owner.items():
            u = s.get(User, oid) if oid else None
            owners_out.append({"owner_id": oid, "owner_name": u.name if u else None,
                               "amount": round(amt(ps), 2), "count": len(ps)})
        owners_out.sort(key=lambda r: -r["amount"])
        levels = {
            "company": {"amount": round(amt(comp), 2), "count": len(comp)},
            "team": {"key": team, "amount": round(amt(team_l), 2), "count": len(team_l)},
            "owner": {"key": owner_id, "amount": round(amt(own_l), 2), "count": len(own_l)},
            "by_team": [{"team": k, "amount": round(amt(v), 2), "count": len(v)}
                        for k, v in sorted(by_team.items())],
            "by_owner": owners_out,
        }

        return {
            "projects": {code: len(by_stage.get(code, [])) for code in STAGE_ORDER},
            "customers": {code: len({p.account_id for p in by_stage.get(code, [])}) for code in STAGE_ORDER},
            "amounts": {code: round(amt(by_stage.get(code, [])), 2) for code in STAGE_ORDER},
            "project_count": len(rows),
            "customer_count": len({p.account_id for p in rows}),
            "pipeline_amount": round(pipeline, 2),
            "levels": levels,
            "avg_deal": round(pipeline / base_n, 2) if base_n else 0,
            "winrate": round(win_custs / base_n * 100, 1) if base_n else 0,
            "lost_rate": round(lost / base_n * 100, 1) if base_n else 0,
            "cycle_30_90": cycle_real,
            "cycle_samples": len(gaps),
            "gap": round(max(0.0, (target or 0) - (signed or 0) - pipeline), 2) if target else None,
        }


# ---------------------------------------------------------------- 详情
@router.get("/opportunities/{oid}")
def get_opportunity(oid: int):
    with Session(engine) as s:
        p = s.get(Project, oid)
        if not p:
            raise HTTPException(404, "商机不存在")
        return opp_json(s, p)


# ---------------------------------------------------------------- 详情关键词（写完即时抽）
class KWIn(BaseModel):
    text: str = ""


@router.post("/opportunities/keywords")
def preview_keywords(body: KWIn):
    return {"keywords": extract_keywords(body.text), "facts": extract_facts(body.text)}


# ---------------------------------------------------------------- 详情页：编辑与阶段推进
# 阶段门禁（与 FUNCTION-LIST 一致，缺一项不许推进）
GATES: dict[str, tuple[list[str], str]] = {
    "30": (["application_point"], "需求（商机详情）"),
    "60": (["annual_volume", "decision_process", "payment_terms"], "年用量 / 决策流程 / 付款条件"),
    "90": (["logistics", "invoice_type", "prepayment", "lead_time", "test_report_ref"],
           "物流 / 发票 / 预付款 / 交期 / 测试报告"),
    "100": (["is_repurchase", "consumables_order"], "复购标记 / 耗材订单"),
}
FIELD_CN = {
    "application_point": "商机详情", "annual_volume": "年用量", "decision_process": "决策流程",
    "payment_terms": "付款条件", "logistics": "物流方式", "invoice_type": "发票类型",
    "prepayment": "预付款", "lead_time": "交期", "test_report_ref": "测试报告",
    "is_repurchase": "是否复购", "consumables_order": "耗材订单",
}


class OppPatch(BaseModel):
    """详情页保存：正文/名称/下一步 + 结构化字段；stage 只在门禁齐时才准动。"""
    detail: str | None = Field(default=None, max_length=4000)
    name: str | None = Field(default=None, max_length=80)
    next_action: str | None = None
    contact_person: str | None = None
    value_amount: float | None = None    # 预估金额；已有明细行时忽略（金额以行算）
    account_id: int | None = None        # 换客户
    business_unit: str | None = None     # LABEL / UV
    country: str | None = None
    annual_volume: str | None = None
    decision_process: str | None = None
    payment_terms: str | None = None
    logistics: str | None = None
    invoice_type: str | None = None
    prepayment: str | None = None
    lead_time: str | None = None
    test_report_ref: str | None = None
    is_repurchase: bool | None = None
    consumables_order: str | None = None
    stage: str | None = None            # 只能推进到相邻下一阶段
    note: str | None = None


@router.patch("/opportunities/{oid}")
def patch_opportunity(oid: int, body: OppPatch):
    with Session(engine) as s:
        p = s.get(Project, oid)
        if not p:
            raise HTTPException(404, "商机不存在")

        stage = (body.stage or "").upper() or None
        if stage:
            if stage == "CLOSE":
                raise HTTPException(400, "关闭请用关闭接口并填原因")
            if stage not in STAGE_ORDER or p.stage not in STAGE_ORDER:
                raise HTTPException(400, f"未知阶段：{body.stage}")
            cur_i, tgt_i = STAGE_ORDER.index(p.stage), STAGE_ORDER.index(stage)
            if tgt_i != cur_i + 1:
                raise HTTPException(400, f"只能推进到下一阶段：{STAGE_ORDER[max(0, cur_i + 1)]}")

        # 先落文本与结构化字段，再判门禁（否则销售写了年用量还被挡在外面）
        for f in ("detail", "name", "next_action", "annual_volume", "decision_process",
                  "payment_terms", "logistics", "invoice_type", "prepayment", "lead_time",
                  "test_report_ref", "is_repurchase", "consumables_order", "contact_person"):
            v = getattr(body, f)
            if v is not None:
                col = "application_point" if f == "detail" else f
                setattr(p, col, (v.strip() or None) if isinstance(v, str) else v)
        if body.account_id is not None:
            if not s.get(Account, body.account_id):
                raise HTTPException(404, "客户不存在")
            p.account_id = body.account_id
        if body.business_unit is not None:
            if body.business_unit.upper() not in ("LABEL", "UV", "UV_SYSTEM"):
                raise HTTPException(400, f"未知业务线：{body.business_unit}")
            p.business_unit = _bu_db(body.business_unit)
        if body.country is not None:
            p.country = _market_db(body.country) or None
        if body.value_amount is not None:
            if _items_of(s, p.id):
                raise HTTPException(400, "已有明细行，金额由明细算，不能手填")
            p.value_amount = _dec(body.value_amount)
            p.value_basis = "销售预估"

        if stage:
            need = GATES.get(stage, ([], ""))
            missing = [FIELD_CN.get(f, f) for f in need[0]
                       if getattr(p, "application_point" if f == "application_point" else f) in (None, "", 0)]
            if missing:
                s.add(p)
                s.commit()          # 字段先存住，别让销售白写
                raise HTTPException(400, {"message": f"推进到 {stage} 还缺：{need[1]}",
                                          "missing": missing})
            old = p.stage
            p.stage = stage
            p.stage_entered_at = date.today()
            s.add(StageTransitionLog(project_id=p.id, from_stage=old, to_stage=stage,
                                     actor_id=p.owner_id or 0, note=body.note or "详情页推进"))
        s.add(p)
        s.commit()
        s.refresh(p)
        return opp_json(s, p)



# ---------------------------------------------------------------- 新建
class ItemIn(BaseModel):
    model: str
    qty: float = 1
    unit_price: float | None = None      # 不传则取产品库 LIST PRICE
    expected_month: str | None = None    # YYYY-MM


class OppIn(BaseModel):
    account_id: int
    # 销售先自由书写：详情必填，名称可省（缺省取详情首句），明细可省（金额留空，事后再补）
    name: str | None = Field(default=None, max_length=80)
    detail: str | None = Field(default=None, max_length=2000, description="商机详情，销售原话，可手写或语音")
    business_unit: str = "LABEL"         # LABEL / UV（一条商机一条线）
    stage: str = "START"
    country: str | None = None           # CN/TH/VN/OVERSEAS，空则继承客户
    owner_id: int | None = None
    next_action: str | None = None
    contact_person: str | None = None    # 客户方对接人，填空即可
    items: list[ItemIn] = Field(default_factory=list)


@router.post("/opportunities")
def create_opportunity(body: OppIn):
    bu_db = _bu_db(body.business_unit)
    stage = (body.stage or "START").upper()
    if stage not in STAGE_ORDER:
        raise HTTPException(400, f"未知阶段：{body.stage}")
    detail = (body.detail or "").strip()
    name = (body.name or "").strip()
    if not name and detail:
        # 名称缺省：取详情的第一小句（到第一次停顿为止），避免把整段截断成半句
        first = re.split(r"[。，；,;\n]", detail)[0].strip()
        name = (first or detail)[:30]
    if not name:
        raise HTTPException(400, "至少写一句商机详情，名称可以省")
    with Session(engine) as s:
        acct = s.get(Account, body.account_id)
        if not acct:
            raise HTTPException(404, "客户不存在，请先在客户页建客户")

        lines: list[ProjectItem] = []
        total = Decimal(0)
        for i, it in enumerate(body.items):
            prod = s.exec(select(Product).where(Product.sku == it.model)).first()
            price = _dec(it.unit_price if it.unit_price is not None
                         else (prod.list_price if prod else 0))
            qty = _dec(it.qty or 1)
            amt = price * qty
            total += amt
            lines.append(ProjectItem(
                project_id=0, seq=i + 1, model=it.model,
                brand=prod.brand if prod else None,
                business_unit=bu_db,
                qty=qty, unit_price=price, amount=amt,
                currency=(prod.price_currency if prod else "CNY") or "CNY",
                expected_month=it.expected_month,
            ))

        months = sorted([r.expected_month for r in lines if r.expected_month])
        close_date = None
        if months:
            y, m = months[0].split("-")
            nxt = date(int(y) + (1 if m == "12" else 0), 1 if m == "12" else int(m) + 1, 1)
            close_date = nxt - timedelta(days=1)          # 最早月份的月末

        p = Project(
            account_id=body.account_id,
            owner_id=body.owner_id,
            code=gen_code(s, bu_db),
            name=name,
            business_unit=bu_db,
            country=_market_db(body.country) or None,
            stage=stage,
            stage_entered_at=date.today(),
            application_point=detail or None,     # 销售原话原样存，后续再结构化
            contact_person=(body.contact_person or "").strip() or None,
            next_action=body.next_action or None,
            currency=lines[0].currency if lines else (acct.currency or "CNY"),
            value_amount=total if lines else None,
            value_basis="数量×LIST PRICE" if lines else None,
            expected_close_date=close_date,
        )
        s.add(p)
        s.flush()
        for r in lines:
            r.project_id = p.id
            s.add(r)
        s.add(StageTransitionLog(project_id=p.id, from_stage="NEW", to_stage=stage,
                                 actor_id=body.owner_id or 0, note="创建商机"))
        s.commit()
        s.refresh(p)
        return opp_json(s, p, acct)


# ---------------------------------------------------------------- 产品库（含 LIST PRICE）
@router.get("/products")
def list_products(bu: str | None = None, q: str | None = None):
    with Session(engine) as s:
        rows = list(s.exec(select(Product)).all())
    bu_db = _bu_db(bu)
    out = []
    for x in rows:
        if bu_db and x.business_unit != bu_db:
            continue
        if q and q.lower() not in f"{x.sku} {x.name} {x.brand}".lower():
            continue
        out.append({
            "model": x.sku, "sku": x.sku, "name": x.name, "brand": x.brand,
            "business_unit": _bu_api(x.business_unit), "kind": x.category,
            "price": float(_dec(x.list_price)), "currency": x.price_currency or "CNY",
            "spec": x.spec, "sample_days": x.sample_days,
        })
    out.sort(key=lambda r: (r["business_unit"], r["brand"] or "", r["model"]))
    return {"count": len(out), "items": out}


# ---------------------------------------------------------------- 跟进时间线（L02-5）
STAGE_CN = {"START": "需求", "30": "测试送样", "60": "谈判", "90": "订单", "100": "复购", "CLOSE": "已关闭"}


def _uname(s: Session, uid: int | None) -> str:
    if not uid:
        return ""
    u = s.get(User, uid)
    return u.name if u else ""


@router.get("/opportunities/{oid}/timeline")
def timeline(oid: int, limit: int = Query(30, ge=1, le=100)) -> dict:
    """把阶段流转、拜访记录、文件上传合成一条时间线，按时间倒序。

    - 阶段流转：stage_transition（谁把商机从 X 推到 Y、什么时候、备注）
    - 拜访记录：同客户同商机的 visit_record（共识 / 下一步），已提交的才算
    - 文件：project_file（报告、照片、录音），显示文件名与大小
    """
    with Session(engine) as s:
        p = s.get(Project, oid)
        if not p:
            raise HTTPException(404, "商机不存在")
        items: list[dict] = []

        for r in s.exec(select(StageTransitionLog).where(StageTransitionLog.project_id == oid)).all():
            items.append({
                "type": "stage", "at": r.occurred_at.isoformat() if r.occurred_at else "",
                "from": r.from_stage, "to": r.to_stage,
                "stage_cn": STAGE_CN.get(r.to_stage, r.to_stage),
                "title": f"{STAGE_CN.get(r.from_stage, r.from_stage)} → {STAGE_CN.get(r.to_stage, r.to_stage)}",
                "text": r.note or "", "who": _uname(s, r.actor_id),
            })

        for r in s.exec(select(VisitRecord).where(VisitRecord.project_id == oid)).all():
            if r.status != "SUBMITTED":
                continue
            items.append({
                "type": "visit", "at": r.created_at.isoformat() if r.created_at else "",
                "title": "拜访记录",
                "text": (r.consensus or "").strip(),
                "next": (r.next_step or "").strip(),
                "who": _uname(s, r.author_id),
            })

        for r in s.exec(select(ProjectFile).where(ProjectFile.project_id == oid)).all():
            n = r.bytes or 0
            sz = f"{n} B" if n < 1024 else (f"{n // 1024} KB" if n < 1024 * 1024 else f"{n / 1048576:.1f} MB")
            items.append({
                "type": "file", "at": r.created_at.isoformat() if r.created_at else "",
                "title": r.name or "文件", "text": f"{sz} · {r.kind}",
                "key": r.key, "mode": "file",
                "url": storage.presign(r.key) or f"/api/files/{r.key}",
                "who": _uname(s, r.uploaded_by),
            })

        items.sort(key=lambda x: x["at"], reverse=True)
        return {"count": len(items), "items": items[:limit]}


# ---------------------------------------------------------------- 文件与证据（L02-6）
FILE_KINDS = {"report", "photo", "voice", "other"}
MAX_BYTES = 20 * 1024 * 1024


@router.get("/opportunities/{oid}/files")
def list_files(oid: int) -> dict:
    with Session(engine) as s:
        if not s.get(Project, oid):
            raise HTTPException(404, "商机不存在")
        rows = list(s.exec(select(ProjectFile).where(ProjectFile.project_id == oid)).all())
    out = [{
        "id": r.id, "name": r.name, "kind": r.kind, "bytes": r.bytes,
        "content_type": r.content_type,
        "url": storage.presign(r.key) or f"/api/files/{r.key}",
        "created_at": r.created_at.isoformat() if r.created_at else "",
    } for r in rows]
    return {"count": len(out), "items": out}


@router.post("/opportunities/{oid}/files")
async def upload_file(oid: int,
                      kind: str = Query("report", description="report / photo / voice / other"),
                      file: UploadFile = File(...),
                      actor=Depends(require_login_write)) -> dict:
    """上传报告/照片/录音，落库只存 key；本地后端走 /api/files/…，COS 走签名 URL。"""
    if kind not in FILE_KINDS:
        raise HTTPException(400, f"kind 只支持 {sorted(FILE_KINDS)}")
    data = await file.read()
    if not data:
        raise HTTPException(400, "空文件")
    if len(data) > MAX_BYTES:
        raise HTTPException(413, f"文件超过 {MAX_BYTES // 1024 // 1024}MB")

    with Session(engine) as s:
        p = s.get(Project, oid)
        if not p:
            raise HTTPException(404, "商机不存在")
        acct = s.get(Account, p.account_id)
        code = (acct.name_norm if acct else "") or f"A{oid}"
        ctype = file.content_type or "application/octet-stream"
        name = file.filename or "上传文件"
        now = datetime.now(timezone.utc)
        if kind == "photo":
            key = storage.visit_photo_key(code, now, 1, ctype)
        elif kind == "voice":
            key = storage.voice_key(code, now, ctype)
        elif kind == "report":
            stem = name.rsplit(".", 1)[0] if "." in name else name
            key = storage.report_key(code, stem, now, ctype)
        else:
            key = storage.import_key(storage.new_token(), name, now)

        u = s.exec(select(User).where(User.name == actor)).first() if isinstance(actor, str) else None
        put = storage.put(key, data, ctype)
        row = ProjectFile(project_id=oid, key=key, name=name, content_type=ctype,
                          bytes=len(data), kind=kind,
                          uploaded_by=u.id if u else None)
        s.add(row)
        s.commit()
        s.refresh(row)
    return {"id": row.id, "key": key, "name": row.name, "kind": kind, "bytes": row.bytes,
            "backend": put.get("backend"),
            "url": storage.presign(key) or f"/api/files/{key}"}


@router.delete("/opportunities/{oid}/files/{fid}")
def delete_file(oid: int, fid: int, actor=Depends(require_login_write)) -> dict:
    """删文件：DB 记录先删，存储失败不算错（对象留着不占业务口径）。"""
    with Session(engine) as s:
        row = s.get(ProjectFile, fid)
        if not row or row.project_id != oid:
            raise HTTPException(404, "文件不存在")
        key = row.key
        s.delete(row)
        s.commit()
    try:
        storage.delete(key)
    except Exception:                                   # noqa: BLE001
        pass


@router.delete("/opportunities/{oid}")
def delete_opportunity(oid: int, actor=Depends(require_login_write)) -> dict:
    """删商机。

    只删「还没发生业务」的商机：建错了、重复了、客户选错了。
    已经拜访过或有报价/订单的，一律拒绝——那些是公司资产，要留痕，
    正确做法是走 CLOSE 关闭并填原因，而不是把历史抹掉。
    """
    with Session(engine) as s:
        p = s.get(Project, oid)
        if not p:
            raise HTTPException(404, "商机不存在")
        if s.exec(select(VisitPlan).where(VisitPlan.project_id == oid)).first() \
                or s.exec(select(VisitRecord).where(VisitRecord.project_id == oid)).first():
            raise HTTPException(409, "这个商机已有拜访计划或记录，不能删除；请用 CLOSE 关闭并填原因")
        if s.exec(select(Quote).where(Quote.project_id == oid)).first():
            raise HTTPException(409, "这个商机已有报价单，不能删除；请用 CLOSE 关闭")
        for it in s.exec(select(ProjectItem).where(ProjectItem.project_id == oid)).all():
            s.delete(it)
        for it in s.exec(select(ProjectFile).where(ProjectFile.project_id == oid)).all():
            try:
                storage.delete(it.key)
            except Exception:                            # noqa: BLE001
                pass
            s.delete(it)
        for it in s.exec(select(StageTransitionLog).where(
                StageTransitionLog.project_id == oid)).all():
            s.delete(it)
        for it in s.exec(select(Interaction).where(Interaction.project_id == oid)).all():
            s.delete(it)
        s.delete(p)
        s.commit()
    return {"ok": True, "deleted": oid}
    return {"ok": True, "key": key}
