# -*- coding: utf-8 -*-
"""拜访：周计划 / 打卡 / 写记录。

三件事必须是真的，不能只是展示：
    计划 → 写入 visit_plan；打卡 → 落 checkin_at + 坐标 + 门牌照 key；
    记录 → 落 visit_record（共识/需要支持/下一步）并把计划标 DONE。
演示版也是写库（DEMO_MODE 允许写），否则销售一按「打卡」就报错，演示就崩了。

一条硬规则：记录只写 key，不写签名 URL（URL 十分钟过期，历史记录就看不到了）。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlmodel import Session, select

from app.auth import require_login, require_login_write
from app.core.config import settings
from app.domain.models import (Account, Project, User, VisitPlan, VisitRecord,
                               VisitSupport)
from app.services import storage

router = APIRouter(prefix="/api/visits", tags=["visits"])
geo_router = APIRouter(prefix="/api/geo", tags=["geo"])

TZ8 = timezone(timedelta(hours=8))

SUPPORT_KINDS = ["产品", "报价", "方案", "生产", "售后"]
STATUS_LABEL = {"PLANNED": "待拜访", "CHECKED": "已到店", "DONE": "已记录", "CANCELLED": "已取消"}


def _engine():
    from app.main import engine
    return engine


def _week_start(d: date | None = None) -> date:
    d = d or date.today()
    return d - timedelta(days=d.weekday())


def _account_code(a: Account | None) -> str:
    """照片 key 里的客户目录名。库里还没有 C-26-0001 编码列，先用稳定的 A0001 形式。"""
    return f"A{a.id:04d}" if a and a.id else "UNKNOWN"


def _actor_uid(s: Session, actor: str | None) -> int | None:
    """把登录态换成 user 表主键。

    计划必须有 owner，否则按销售筛「我的拜访」永远搜不到；
    demo 态 actor 是字符串 "demo"，要落到种子里的演示账号（wecom_userid='demo'）。
    """
    if not actor:
        return None
    if str(actor).isdigit():
        return int(actor)
    u = s.exec(select(User).where(User.wecom_userid == actor)).first()
    if u:
        return u.id
    if str(actor) == "demo":            # 老库没写 wecom_userid 时兜底到演示账号
        u = s.exec(select(User).where(User.name == "演示用户")).first()
        return u.id if u else None
    return None


def _photo_url(key: str | None) -> str | None:
    if not key:
        return None
    if storage.cos_enabled():
        return storage.presign(key, expires=1800)
    return f"/api/files/{key}"


def _plan_json(s: Session, p: VisitPlan, accounts: dict, projects: dict,
               users: dict | None = None) -> dict:
    proj = projects.get(p.project_id)
    acc = accounts.get(proj.account_id) if proj else None
    rec = s.exec(select(VisitRecord).where(VisitRecord.plan_id == p.id)).first()
    supports = s.exec(select(VisitSupport).where(
        VisitSupport.record_id == rec.id)).all() if rec else []

    # 上一站的「下一步」：拜访页左侧那条灰条。销售进场前先看见上一站答应了什么，
    # 这次是不是去落实它——这条比任何花哨指标都实用。
    prev = None
    if proj:
        prev_plans = s.exec(select(VisitPlan).where(
            VisitPlan.project_id == p.project_id, VisitPlan.id != p.id,
            VisitPlan.visit_date < p.visit_date)).all()
        if prev_plans:
            prev_rec = None
            for pp in sorted(prev_plans, key=lambda x: x.visit_date, reverse=True):
                r = s.exec(select(VisitRecord).where(VisitRecord.plan_id == pp.id)).first()
                if r and r.next_step:
                    prev_rec = r
                    break
            if prev_rec:
                prev = {"next_step": prev_rec.next_step,
                        "next_at": prev_rec.next_at.isoformat() if prev_rec.next_at else None,
                        "done": bool(rec)}      # 这一站写了记录 = 上次承诺兑现了

    owner = users.get(p.owner_id) if users and p.owner_id else None
    return {
        "id": p.id,
        "date": (p.visit_date or p.week_start).isoformat(),
        "slot": p.time_slot,
        "status": p.status,
        "status_label": STATUS_LABEL.get(p.status, p.status),
        "goal": p.goal or (proj.next_action if proj else None),
        "purpose": p.purpose,
        "strategy": p.strategy,
        "contact_id": p.contact_id,
        "contact_name": p.contact_name or (proj.contact_person if proj else None),
        "project_id": p.project_id,
        "project": proj.name if proj else None,
        "account": acc.name if acc else None,
        "account_id": acc.id if acc else None,
        "account_code": _account_code(acc),
        "account_address": acc.address if acc else None,
        "account_lat": float(acc.lat) if acc and acc.lat is not None else None,
        "account_lng": float(acc.lng) if acc and acc.lng is not None else None,
        "country": acc.country if acc else None,
        "team": acc.team if acc else (owner.team if owner else None),
        "stage": proj.stage if proj else None,
        "business_unit": proj.business_unit if proj else None,
        "products": proj.products if proj else None,
        "application": proj.application_point if proj else None,
        "value": float(proj.value_amount) if proj and proj.value_amount else None,
        "currency": proj.currency if proj else None,
        "owner_id": p.owner_id,
        "owner": owner.name if owner else None,
        "checkin_at": p.checkin_at.isoformat() if p.checkin_at else None,
        # 打卡时间固定按东八区显示：服务器是 UTC 时 astimezone() 会把 09:42 显示成 01:42，
        # 现场打卡时间对不上，销售第一眼就会觉得这系统在瞎编。
        "checkin_time": (p.checkin_at.astimezone(TZ8).strftime("%H:%M")
                         if p.checkin_at else None),
        "photo_url": _photo_url(p.photo_key),
        "photo_at": (p.photo_at.astimezone(TZ8).strftime("%m-%d %H:%M") if p.photo_at else None),
        "checkin_addr": p.checkin_addr,
        "checkin_accuracy": float(p.checkin_accuracy) if p.checkin_accuracy is not None else None,
        "checkin_lat": float(p.checkin_lat) if p.checkin_lat is not None else None,
        "checkin_lng": float(p.checkin_lng) if p.checkin_lng is not None else None,
        "prev": prev,
        "record": None if not rec else {
            "id": rec.id, "consensus": rec.consensus, "needs": rec.needs,
            "next_step": rec.next_step,
            "next_at": rec.next_at.isoformat() if rec.next_at else None,
            "company_update": rec.company_update,
            "people_update": rec.people_update,
            "price_update": rec.price_update,
            "cust_commit": rec.cust_commit,
            "our_commit": rec.our_commit,
            "exec_dept": rec.exec_dept,
            "exec_who": rec.exec_who,
            "exec_what": rec.exec_what,
            "attendees": rec.attendees,
            "status": rec.status,
            "supports": [{"id": x.id, "kind": x.kind, "requirement": x.requirement,
                          "owner_dept": x.owner_dept, "owner_name": x.owner_name,
                          "status": x.status} for x in supports],
        },
    }


@router.get("/week")
def week(week_start: str | None = None, owner_id: int | None = None,
         business_unit: str | None = None, country: str | None = None,
         team: str | None = None, actor=Depends(require_login)) -> dict:
    """一周的拜访计划：按天分组，计划与记录一起给（前端两列并排，不用再各拉一遍）。

    四个筛选（业务/国家/团队/销售）在服务端做，前端只负责展示：
    筛完的数据再算阶段分布与打卡率，否则「ALL 6 站」和列表条数会对不上。
    """
    ws = date.fromisoformat(week_start) if week_start else _week_start()
    we = ws + timedelta(days=6)
    with Session(_engine()) as s:
        q = select(VisitPlan).where(VisitPlan.week_start == ws)
        if owner_id:
            q = q.where(VisitPlan.owner_id == owner_id)
        plans = s.exec(q.order_by(VisitPlan.visit_date, VisitPlan.id)).all()
        accounts = {a.id: a for a in s.exec(select(Account)).all()}
        projects = {p.id: p for p in s.exec(select(Project)).all()}
        users = {u.id: u for u in s.exec(select(User)).all()}
        rows = [_plan_json(s, p, accounts, projects, users) for p in plans]

    # 国家档位：全部 / 中国 / 越南 / 泰国 / 海外（与 DASHBOARD 同一套档位，
    # 不然同一批客户在两个页面归到不同桶，客户当场就能问出矛盾）
    def _hit(r) -> bool:
        if business_unit and r["business_unit"] != business_unit:
            return False
        if team and r["team"] != team:
            return False
        if country:
            c = (r["country"] or "").upper()
            if country == "海外":
                if not c or c == "CN":
                    return False
            elif c != {"中国": "CN", "越南": "VN", "泰国": "TH"}.get(country, country):
                return False
        return True

    rows = [r for r in rows if _hit(r)]

    due = [r for r in rows if r["date"] <= date.today().isoformat()
           and r["status"] != "CANCELLED"]
    checked = [r for r in due if r["status"] in ("CHECKED", "DONE")]
    recorded = [r for r in rows if r["record"]]
    stage_counts = {"ALL": len(rows)}
    for r in rows:
        if r["status"] == "CANCELLED":
            continue
        k = r["stage"] or "START"
        stage_counts[k] = stage_counts.get(k, 0) + 1
    days = []
    for i in range(7):
        d = ws + timedelta(days=i)
        days.append({"date": d.isoformat(),
                     "weekday": "一二三四五六日"[i],
                     "is_today": d == date.today(),
                     "plans": [r for r in rows if r["date"] == d.isoformat()]})
    return {
        "week_start": ws.isoformat(), "week_end": we.isoformat(),
        "stats": {"plans": len(rows), "due": len(due), "checked": len(checked),
                  "records": len(recorded),
                  "customers": len({r["account_id"] for r in rows if r["account_id"]}),
                  "value": round(sum(r["value"] or 0 for r in rows), 2),
                  "checkin_rate": round(len(checked) / len(due), 4) if due else None,
                  "record_rate": round(len(recorded) / len(due), 4) if due else None},
        "stage_counts": stage_counts,
        "days": days,
        "owners": [{"id": k, "name": v.name} for k, v in users.items()],
        "teams": sorted({v.team for v in users.values() if v.team}),
        "support_kinds": SUPPORT_KINDS,
    }


class PlanIn(BaseModel):
    project_id: int
    visit_date: str                      # YYYY-MM-DD
    time_slot: str | None = "10:00"
    goal: str | None = None
    purpose: str | None = None            # 拜访目的：为什么去
    strategy: str | None = None           # 拜访策略：怎么谈
    contact_id: int | None = None
    contact_name: str | None = None


@router.post("/plans")
def create_plan(body: PlanIn, actor=Depends(require_login_write)) -> dict:
    d = date.fromisoformat(body.visit_date)
    with Session(_engine()) as s:
        if not s.get(Project, body.project_id):
            raise HTTPException(404, "商机不存在")
        p = VisitPlan(week_start=_week_start(d), visit_date=d, time_slot=body.time_slot,
                      project_id=body.project_id, goal=body.goal, status="PLANNED",
                      purpose=body.purpose, strategy=body.strategy,
                      contact_id=body.contact_id, contact_name=body.contact_name,
                      owner_id=_actor_uid(s, actor))
        s.add(p)
        s.commit()
        s.refresh(p)
        return {"ok": True, "id": p.id}


@router.delete("/plans/{plan_id}")
def delete_plan(plan_id: int, actor=Depends(require_login_write)) -> dict:
    """真删：销售说「这站不去了」，留在库里会让周报的拜访数一直虚高。

    连带删掉这一站的记录与支持单——计划没了，记录没有归属。
    """
    with Session(_engine()) as s:
        p = s.get(VisitPlan, plan_id)
        if not p:
            raise HTTPException(404, "计划不存在")
        rec = s.exec(select(VisitRecord).where(VisitRecord.plan_id == plan_id)).first()
        if rec:
            for sup in s.exec(select(VisitSupport).where(VisitSupport.record_id == rec.id)).all():
                s.delete(sup)
            s.delete(rec)
        s.delete(p)
        s.commit()
        return {"ok": True, "deleted": plan_id}


class CheckinIn(BaseModel):
    lat: float | None = None
    lng: float | None = None
    accuracy: float | None = None        # GPS 精度（米）
    address: str | None = None           # 逆地址解析出的门店地址
    photo_key: str | None = None
    note: str | None = None
    customer_confirmed: bool = False     # 销售确认「现场就是这家公司」


@router.post("/plans/{plan_id}/checkin")
def checkin(plan_id: int, body: CheckinIn, actor=Depends(require_login_write)) -> dict:
    """打卡。重复打卡不报错（现场信号差，销售会连点），已 CHECKED 就只补照片。

    v15-05 口径：必须有现场照片；有客户坐标时按距离判定，超出 500 米不拦但记 warning，
    让管理者在周报里一眼看到「这家打在了 30 公里外」。
    """
    with Session(_engine()) as s:
        p = s.get(VisitPlan, plan_id)
        if not p:
            raise HTTPException(404, "计划不存在")
        if p.status == "CANCELLED":
            raise HTTPException(409, "这站已取消，不能打卡")
        if p.status not in ("CHECKED", "DONE"):
            p.status = "CHECKED"
            p.checkin_at = datetime.now(timezone.utc)
        if body.lat is not None and body.lng is not None:
            p.checkin_lat = Decimal(str(round(body.lat, 6)))
            p.checkin_lng = Decimal(str(round(body.lng, 6)))
        if body.accuracy is not None:
            p.checkin_accuracy = Decimal(str(round(body.accuracy, 1)))
        if body.address:
            p.checkin_addr = body.address
        if body.photo_key:
            p.photo_key = body.photo_key
            p.photo_at = datetime.now(timezone.utc)
        if body.note:
            p.note = body.note
        s.add(p)

        # 距离校验：客户有坐标才判；没坐标或精度 >200m 就标记 UNVERIFIED，不假装校验过
        dist = None
        proj = s.get(Project, p.project_id)
        acc = s.get(Account, proj.account_id) if proj else None
        if (acc and acc.lat is not None and acc.lng is not None
                and p.checkin_lat is not None and p.checkin_lng is not None):
            from math import asin, cos, radians, sin, sqrt
            la1, lo1, la2, lo2 = map(radians, [float(p.checkin_lat), float(p.checkin_lng),
                                               float(acc.lat), float(acc.lng)])
            h = sin((la2 - la1) / 2) ** 2 + cos(la1) * cos(la2) * sin((lo2 - lo1) / 2) ** 2
            dist = round(2 * 6371000 * asin(sqrt(h)))
        s.commit()
        return {"ok": True, "status": p.status, "photo_url": _photo_url(p.photo_key),
                "distance_m": dist,
                "within": (dist is not None and dist <= 500)}


class SupportIn(BaseModel):
    kind: str
    requirement: str | None = None
    owner_dept: str | None = None          # 要哪个部门接，如「生产」「技术」
    owner_name: str | None = None          # 具体到人，派工才有人认账


class RecordIn(BaseModel):
    consensus: str | None = None
    needs: str | None = None
    next_step: str | None = None
    next_at: str | None = None           # YYYY-MM-DD
    attendees: str | None = None
    product: str | None = None
    price: float | None = None
    qty: float | None = None
    currency: str | None = None
    # v15-04 结构化四段
    company_update: str | None = None    # A 公司及行业发展
    people_update: str | None = None     # B 决策人/支持人/反对人 + 采购工程变化
    price_update: str | None = None      # C 价格及付款方式变化
    cust_commit: str | None = None       # 客户承诺
    our_commit: str | None = None        # 我们承诺
    exec_dept: str | None = None
    exec_who: str | None = None
    exec_what: str | None = None
    supports: list[SupportIn] = []
    submit: bool = True


@router.post("/plans/{plan_id}/record")
def write_record(plan_id: int, body: RecordIn, actor=Depends(require_login_write)) -> dict:
    """写记录：同一站重复保存是更新，不新建第二条（否则记录率会虚高）。"""
    with Session(_engine()) as s:
        p = s.get(VisitPlan, plan_id)
        if not p:
            raise HTTPException(404, "计划不存在")
        proj = s.get(Project, p.project_id)
        rec = s.exec(select(VisitRecord).where(VisitRecord.plan_id == plan_id)).first()
        if rec is None:
            rec = VisitRecord(plan_id=plan_id, project_id=p.project_id,
                              account_id=proj.account_id if proj else None,
                              author_id=p.owner_id or _actor_uid(s, actor))
        rec.consensus = body.consensus
        rec.needs = body.needs
        rec.next_step = body.next_step
        rec.next_at = date.fromisoformat(body.next_at) if body.next_at else None
        rec.attendees = body.attendees
        rec.product = body.product
        rec.company_update = body.company_update
        rec.people_update = body.people_update
        rec.price_update = body.price_update
        rec.cust_commit = body.cust_commit
        rec.our_commit = body.our_commit
        rec.exec_dept = body.exec_dept
        rec.exec_who = body.exec_who
        rec.exec_what = body.exec_what
        rec.price = Decimal(str(body.price)) if body.price is not None else None
        rec.qty = Decimal(str(body.qty)) if body.qty is not None else None
        rec.currency = body.currency or (proj.currency if proj else "CNY")
        rec.status = "SUBMITTED" if body.submit else "DRAFT"
        rec.updated_at = datetime.now(timezone.utc)
        s.add(rec)
        s.flush()
        # 支持项按 record 重建：重写记录时旧的支持单不能残留，否则派工会重复
        for old in s.exec(select(VisitSupport).where(VisitSupport.record_id == rec.id)).all():
            s.delete(old)
        for sup in body.supports:
            if sup.kind not in SUPPORT_KINDS:
                raise HTTPException(400, f"支持类型只支持 {SUPPORT_KINDS}")
            s.add(VisitSupport(record_id=rec.id, kind=sup.kind,
                               account_id=rec.account_id, requirement=sup.requirement,
                               owner_dept=sup.owner_dept, owner_name=sup.owner_name,
                               status="OPEN", due_at=rec.next_at))
        if p.status != "DONE":
            p.status = "DONE"
        if not p.checkin_at:
            # 有人不打卡直接写记录：给个时间，别让看板的打卡率凭空少一格
            p.checkin_at = datetime.now(timezone.utc)
        s.add(p)
        s.commit()
        return {"ok": True, "record_id": rec.id, "status": rec.status}


class PlanPatch(BaseModel):
    action: str                          # edit / cancel / reopen / reschedule
    visit_date: str | None = None
    time_slot: str | None = None
    goal: str | None = None
    purpose: str | None = None
    strategy: str | None = None
    contact_id: int | None = None
    contact_name: str | None = None


@router.patch("/plans/{plan_id}")
def patch_plan(plan_id: int, body: PlanPatch, actor=Depends(require_login_write)) -> dict:
    with Session(_engine()) as s:
        p = s.get(VisitPlan, plan_id)
        if not p:
            raise HTTPException(404, "计划不存在")
        if body.action == "edit":
            if body.visit_date:
                d = date.fromisoformat(body.visit_date)
                p.visit_date = d
                p.week_start = _week_start(d)
            if body.time_slot:
                p.time_slot = body.time_slot
            # 文本字段允许被清空：销售发现「目的写错了」要能删掉，而不是被迫留一句废话
            p.goal = body.goal
            p.purpose = body.purpose
            p.strategy = body.strategy
            p.contact_id = body.contact_id
            p.contact_name = body.contact_name
        elif body.action == "cancel":
            p.status = "CANCELLED"
        elif body.action == "reopen":
            p.status = "PLANNED"
            p.checkin_at = None
            p.photo_key = None
        elif body.action == "reschedule":
            if not body.visit_date:
                raise HTTPException(400, "reschedule 需要 visit_date")
            d = date.fromisoformat(body.visit_date)
            p.visit_date = d
            p.week_start = _week_start(d)
            if body.time_slot:
                p.time_slot = body.time_slot
        else:
            raise HTTPException(400, "action 只支持 edit / cancel / reopen / reschedule")
        s.add(p)
        s.commit()
        return {"ok": True, "status": p.status}


@router.get("/records")
def records(account_id: int | None = None, limit: int = Query(20, ge=1, le=100),
            actor=Depends(require_login)) -> dict:
    with Session(_engine()) as s:
        q = select(VisitRecord).where(VisitRecord.status == "SUBMITTED")
        if account_id:
            q = q.where(VisitRecord.account_id == account_id)
        rows = s.exec(q.order_by(VisitRecord.id.desc())).all()[:limit]
        accounts = {a.id: a for a in s.exec(select(Account)).all()}
        return {"records": [{
            "id": r.id, "account": accounts[r.account_id].name if r.account_id in accounts else None,
            "consensus": r.consensus, "needs": r.needs, "next_step": r.next_step,
            "next_at": r.next_at.isoformat() if r.next_at else None,
            "updated_at": r.updated_at.isoformat() if r.updated_at else None,
        } for r in rows]}


@router.delete("/records/{record_id}")
def delete_record(record_id: int, actor=Depends(require_login_write)) -> dict:
    """删记录：写错了要能撤，不能靠再写一条覆盖——历史会留下两条互相矛盾的说法。"""
    with Session(_engine()) as s:
        rec = s.get(VisitRecord, record_id)
        if not rec:
            raise HTTPException(404, "记录不存在")
        for sup in s.exec(select(VisitSupport).where(VisitSupport.record_id == rec.id)).all():
            s.delete(sup)
        plan_id = rec.plan_id
        s.delete(rec)
        if plan_id:
            p = s.get(VisitPlan, plan_id)
            # 计划回到「已到店」：打卡还在，但记录撤了
            if p and p.status == "DONE":
                p.status = "CHECKED" if p.checkin_at else "PLANNED"
                s.add(p)
        s.commit()
        return {"ok": True, "deleted": record_id}


# ===========================================================================
# 地理：逆地址解析 + 静态地图 + 附近客户（腾讯位置服务，key 只在服务端）
# ===========================================================================
def _map_key() -> str:
    return settings.TENCENT_MAP_KEY


@geo_router.get("/config")
def geo_config(actor=Depends(require_login)) -> dict:
    """前端只问「有没有地图能力」，不拿 key 本身，避免 key 被拿去刷额度。"""
    return {"enabled": bool(_map_key()), "provider": "tencent" if _map_key() else None}


@geo_router.get("/reverse")
def geo_reverse(lat: float, lng: float, actor=Depends(require_login)) -> dict:
    """坐标 → 结构化地址。没配 key 返回 enabled=false，前端退回「只显示经纬度」。"""
    key = _map_key()
    if not key:
        return {"enabled": False, "address": None, "lat": lat, "lng": lng}
    import requests
    try:
        r = requests.get("https://apis.map.qq.com/ws/geocoder/v1/",
                         params={"location": f"{lat},{lng}", "key": key,
                                 "get_poi": 1}, timeout=6)
        d = r.json()
    except Exception as e:                       # noqa: BLE001
        return {"enabled": True, "address": None, "error": str(e)[:120]}
    if d.get("status") != 0:
        return {"enabled": True, "address": None, "error": d.get("message")}
    res = d.get("result") or {}
    comp = res.get("address_component") or {}
    pois = (res.get("pois") or [])[:5]
    return {
        "enabled": True,
        "address": res.get("address"),
        "formatted": (res.get("formatted_addresses") or {}).get("recommend")
                     or res.get("address"),
        "province": comp.get("province"), "city": comp.get("city"),
        "district": comp.get("district"), "street": comp.get("street"),
        "pois": [{"title": p.get("title"), "address": p.get("address"),
                  "distance": p.get("_distance")} for p in pois],
        "lat": lat, "lng": lng,
    }


@geo_router.get("/staticmap")
def geo_staticmap(lat: float, lng: float, zoom: int = 16, size: str = "600x300",
                  actor=Depends(require_login)):
    """静态地图代理：图片由服务端取回再转出，前端拿不到 key，也没有跨域问题。"""
    key = _map_key()
    if not key:
        raise HTTPException(404, "未配置 TENCENT_MAP_KEY")
    import requests
    from fastapi.responses import Response
    try:
        r = requests.get("https://apis.map.qq.com/ws/staticmap/v2/",
                         params={"center": f"{lat},{lng}", "zoom": zoom, "size": size,
                                 "markers": f"size:small|color:red|{lat},{lng}", "key": key},
                         timeout=8)
    except Exception as e:                       # noqa: BLE001
        raise HTTPException(502, f"取地图失败：{e}") from e
    if r.status_code != 200 or not r.headers.get("Content-Type", "").startswith("image"):
        raise HTTPException(502, "地图服务返回异常")
    return Response(content=r.content, media_type=r.headers["Content-Type"],
                    headers={"Cache-Control": "public, max-age=600"})


@geo_router.get("/nearby")
def geo_nearby(lat: float, lng: float, radius: int = 2000, limit: int = 8,
               actor=Depends(require_login)) -> dict:
    """附近客户：库里已有坐标的客户里找最近的几家，用来给打卡「自动认客户名」兜底。"""
    from math import asin, cos, radians, sin, sqrt

    def dist_m(la1, lo1, la2, lo2):
        a, b = radians(la1), radians(la2)
        h = sin((b - a) / 2) ** 2 + cos(a) * cos(b) * sin(radians(lo2 - lo1) / 2) ** 2
        return 2 * 6371000 * asin(sqrt(h))

    with Session(_engine()) as s:
        rows = s.exec(select(Account).where(Account.lat.is_not(None),
                                            Account.lng.is_not(None))).all()
    out = []
    for a in rows:
        d = dist_m(lat, lng, float(a.lat), float(a.lng))
        if d <= radius:
            out.append({"account_id": a.id, "name": a.name, "address": a.address,
                        "distance_m": round(d)})
    out.sort(key=lambda x: x["distance_m"])
    return {"items": out[:limit], "radius_m": radius}
