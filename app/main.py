# -*- coding: utf-8 -*-
"""FastAPI 入口。首版只暴露驱动首页所需的最小接口，便于前端先动起来。

运行：uvicorn app.main:app --reload
"""
from __future__ import annotations

import json as _json
import re
import secrets
import uuid
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlmodel import Session, SQLModel, create_engine, select

from fastapi import Cookie, Depends, Response

from app.auth import AUTH, require_login, require_login_write, make_session, verify_session

async def require_login_read(request: Request) -> str:
    """读接口：演示模式放行只读；真实环境一律要登录"""
    if AUTH.demo_mode:
        return "demo"
    return await require_login(request)
from app.core.config import settings
from app.domain import stage_machine as sm
from app.domain.leaderboard import to_cny
from app.domain.models import (Account, CompetitorProduct, Contact, ImportBatch, Interaction,
                               MktLead, Payment, Product, Project, Quote, SKUObservation,
                               SmsOutbox, StageTransitionLog, User, VisitPlan, VisitRecord)
from app.importer.parser import parse_file
from app.wecom import wecom

def _engine():
    url = settings.DATABASE_URL
    if url.startswith("sqlite"):
        return create_engine(url, connect_args={"check_same_thread": False})
    return create_engine(url)

engine = _engine()
app = FastAPI(title="ETIA CRM API", version="0.2.0")
app.mount("/static", StaticFiles(directory="app/web/static"), name="static")

# ---------------- 登录闸门（TASK v13-01） ----------------
# 对外只开：登录页、登录提交、静态资源、企微校验文件、企微 OAuth 回调。
# 其余一切（页面 + /api/*）都要有有效 etia_session；未登录的网页请求 302 到 /login，
# 未登录的接口请求返回 401 JSON（前端会跳到登录页），不在公网裸奔任何客户与授信数据。
_OPEN_PREFIX = ("/login", "/auth/", "/static/", "/WW_verify_", "/wecom/", "/robots.txt", "/favicon.ico", "/api/ytd/")


@app.middleware("http")
async def auth_gate(request: Request, call_next):
    path = request.url.path
    if AUTH.demo_mode or path.startswith(_OPEN_PREFIX):
        return await call_next(request)
    if verify_session(request.cookies.get("etia_session")):
        return await call_next(request)
    if request.method == "GET" and "text/html" in request.headers.get("accept", ""):
        from urllib.parse import quote
        # 企微内置浏览器（UA 含 wxwork）未登录 → 自动走静默授权，不让员工撞登录页
        ua = (request.headers.get("user-agent") or "").lower()
        if "wxwork" in ua and not wecom.cfg.missing():
            return RedirectResponse("/wecom/login?next=" + quote(path), status_code=303)
        return RedirectResponse("/login?next=" + quote(path), status_code=303)
    return JSONResponse({"detail": "请先登录", "login": "/login"}, status_code=401)


@app.get("/robots.txt", include_in_schema=False)
def robots():
    from fastapi.responses import PlainTextResponse
    return PlainTextResponse("User-agent: *\nDisallow: /\n")


@app.get("/login", include_in_schema=False)
def page_login():
    return FileResponse("app/web/static/login.html", headers={"Cache-Control": "no-store"})


@app.post("/auth/login", include_in_schema=False)
async def do_login(email: str = Form(...), password: str = Form(...), next: str = Form("/")):
    from urllib.parse import quote
    from app.auth import check_password
    if not check_password(email, password):
        return RedirectResponse("/login?err=1&next=" + quote(next or "/"), status_code=303)
    resp = RedirectResponse(next or "/", status_code=303)
    resp.set_cookie("etia_session", make_session(email.strip().lower()), max_age=AUTH.session_hours * 3600,
                    httponly=True, samesite="lax", secure=True, path="/")
    return resp


@app.get("/auth/logout", include_in_schema=False)
def do_logout():
    resp = RedirectResponse("/login?bye=1", status_code=303)
    resp.delete_cookie("etia_session", path="/")
    return resp


@app.middleware("http")
async def no_store_html(request: Request, call_next):
    """所有 HTML 一律 no-store：企微/微信内置浏览器会把旧页面缓存住，
    改了代码同事却看不到新版，全靠这一条兜住。"""
    resp = await call_next(request)
    if "text/html" in resp.headers.get("content-type", ""):
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        resp.headers["Pragma"] = "no-cache"
    return resp


# 企微可信域名校验文件（WW_verify_xxx.txt）必须放在根路径，放在 app/web/verify/ 直接可访问
@app.get("/WW_verify_{code}.txt", include_in_schema=False)
def wecom_verify_file(code: str):
    from pathlib import Path
    f = Path("app/web/verify") / f"WW_verify_{code}.txt"
    if not f.is_file():
        return JSONResponse({"detail": "not found"}, status_code=404)
    return FileResponse(f, media_type="text/plain")


# ---- 页面路由（企微 H5 自建应用的菜单指向这里）----
V6_HTML = "app/web/static/dashboard_v6.html"
V7_HTML = "app/web/static/dashboard_v7.html"
CUSTOMERS_HTML = "app/web/static/customers.html"
# 企微内置浏览器缓存极顽固：页面本身一律 no-store，避免手机上看到旧版
NO_CACHE = {"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0", "Pragma": "no-cache"}

@app.get("/")
def page_index():
    """首页＝我的工作看板 v7（第一人称）。老版留在 /dashboard-v6 供回滚。"""
    return FileResponse(V7_HTML, headers=NO_CACHE)

@app.get("/visits")
def page_visits():
    return FileResponse("app/web/static/visits.html")


@app.get("/dashboard")
def page_dashboard():
    """同首页 v7；手机竖屏。"""
    return FileResponse(V7_HTML, headers=NO_CACHE)


@app.get("/dashboard-v6")
def page_dashboard_v6():
    """回滚用：v6 公司经营看板（业绩完成 / 客户漏斗行业 / 商机总结 / CREDIT）。"""
    return FileResponse(V6_HTML, headers=NO_CACHE)


@app.get("/dashboard-v7")
def page_dashboard_v7():
    """v7 直链，和首页同一个文件；保留是为了老链接不至于 404。"""
    return FileResponse(V7_HTML, headers=NO_CACHE)


@app.get("/dashboard-v5")
def page_dashboard_v5():
    """旧版已下线：任何旧链接/旧书签一律跳回新版，避免再看到没改好的看板。"""
    from fastapi.responses import RedirectResponse
    return RedirectResponse("/", status_code=301)


@app.get("/dashboard.html")
def page_dashboard_legacy():
    from fastapi.responses import RedirectResponse
    return RedirectResponse("/", status_code=301)

@app.get("/import")
def page_import():
    return FileResponse("app/web/static/import.html")

@app.get("/data-admin")
def page_data_admin():
    """主数据维护：产品库/竞品库/价格 的模板下载、上传预览、提交、导出。"""
    return FileResponse("app/web/static/data_admin.html")

@app.get("/project.html")
def page_project(id: int | None = None):
    """旧「项目详情」页已退役：同一个东西只留一个入口，一律转到商机详情页。

    保留这个 URL 只为吃住历史链接（客户档案、报价页、我的、语音页都指向它），
    免得旧书签 404；页面本体不再有两份实现。
    """
    from fastapi.responses import RedirectResponse
    if id:
        return RedirectResponse(url=f"/opportunity?id={id}", status_code=307)
    return RedirectResponse(url="/opportunities", status_code=307)


@app.get("/quote")
def page_quote():
    """报价页：算法由租户配置决定，所以一个页面服务所有行业。"""
    return FileResponse("app/web/static/quote.html")


@app.get("/accounts")
@app.get("/customers")
def page_customers():
    """客户页 v29：公海 SUSPECT → 潜在 → 接触谈判 → 商机 → 建档 → 交易。老页面留 /accounts-old。"""
    return FileResponse(CUSTOMERS_HTML, headers=NO_CACHE)


@app.get("/accounts-old")
def page_accounts_old():
    """回滚用：v28 客户状态板。"""
    return FileResponse("app/web/static/accounts.html", headers=NO_CACHE)


@app.get("/opportunities")
def page_opportunities():
    return FileResponse("app/web/static/opportunities.html")


@app.get("/uv-competitors")
def page_uv_competitors():
    """UV 点光源竞品对照（汞灯 + LED 两组，数据来自 点光源竞品比对.xlsx）。"""
    return FileResponse("app/web/static/uv_competitors.html")


@app.get("/opportunity")
def page_opportunity():
    """商机详情页（FUNCTION-LEADS-02，?id=）。"""
    return FileResponse("app/web/static/opportunity.html")


@app.get("/library")
def page_library():
    """LABEL 竞品对位（全量 8 品牌 924 型号，静态数据 label_products.json）。"""
    return FileResponse("app/web/static/label_competitors.html")


@app.get("/account")
def page_account_clean():
    """客户档案页（?id=）。历史链接写的是 /account.html，两个都留，老链接不断。"""
    return FileResponse("app/web/static/account.html")


@app.get("/account.html")
def page_account():
    return FileResponse("app/web/static/account.html")


# ---- 排行榜 / 分析 / AI Agent 路由 ----
from app.api.routes_ai import router as ai_router      # noqa: E402
from app.api.routes_admin import router as admin_router   # noqa: E402
from app.api.routes_files import router as files_router   # noqa: E402
from app.api.routes_opportunities import router as opp_router   # noqa: E402
from app.api.routes_pool import router as pool_router   # noqa: E402
from app.api.routes_visits import geo_router, router as visits_router   # noqa: E402
from app.services.authz import current_actor, AuthzContext  # noqa: E402
app.include_router(ai_router)
app.include_router(admin_router)
app.include_router(files_router)
app.include_router(opp_router)
app.include_router(pool_router)
app.include_router(visits_router)
app.include_router(geo_router)


@app.get("/rank")
def page_rank():
    return FileResponse("app/web/static/rank.html")


@app.get("/voice")
def page_voice():
    return FileResponse("app/web/static/voice.html")


@app.get("/me")
def page_me():
    return FileResponse("app/web/static/me.html")


@app.on_event("startup")
def _init_db() -> None:
    from app.core.db import ensure_schema
    ensure_schema(engine)
    _autoload_catalog()
    _mkt_reminder_start()
    if AUTH.demo_mode:
        _seed_library_demo()


def _autoload_catalog() -> None:
    """首次启动装载产品主数据；实现已移到 app/core/catalog.py，脚本与启动共用。"""
    from app.core.catalog import load_catalog
    load_catalog(engine)


def _seed_library_demo() -> None:
    """演示模式预置竞品映射（真实环境请用 /api/library/import 导入主数据）。"""
    from sqlmodel import Session
    with Session(engine) as s:
        if s.exec(select(CompetitorProduct)).first():
            return
        demo = [
            CompetitorProduct(brand="蓝泰", model="LT-4802", country="CN",
                our_sku="E-4802", advantage="渠道铺货广，交期快",
                weakness="哑面一致性一般，低温场景会翘标",
                talk_point="用哑银同规格打样对比低温工况，现场看附着力", note="演示映射，上线前用 /api/library/import 替换"),
            CompetitorProduct(brand="贝迪", model="B-500", country="CN",
                our_sku="E-4812", advantage="实验室标签品牌认知度高",
                weakness="液氮场景起订量大、单价高",
                talk_point="小批量打样 + 液氮实测报告切入", note="演示映射"),
            CompetitorProduct(brand="หลานไท", model="LT-100", country="TH",
                our_sku="E-4802", advantage="本地价格低",
                weakness="防水耐晒差，海运 45 天场景不稳",
                talk_point="防水耐晒实测对比，报价按 THB 含税到港", note="演示映射"),
        ]
        for c in demo:
            s.add(c)
        s.commit()


def _sqlite_add_missing_columns() -> None:
    """兼容旧调用点：迁移实现已移到 app/core/db.py，与脚本/测试共用。"""
    from app.core.db import add_missing_columns
    add_missing_columns(engine)


class TransitionIn(BaseModel):
    """阶段转移入参。evidence 必填，对应 UI 上的『确认』弹窗。"""
    to_stage: sm.Stage
    actor_id: int
    evidence: dict = {}
    close_reason: sm.CloseReason | None = None
    note: str | None = None


@app.get("/api/dashboard/summary")
async def dashboard_summary(request: Request,
                            business_unit: str | None = None, country: str | None = None,
                            team: str | None = None, sales: str | None = None,
                            time: str = "month",
                            actor_id: str = Depends(require_login_read)) -> dict:
    """DASHBOARD 汇总：业绩 / 商机漏斗 / 客户结构 / 拜访执行 / 排行。

    口径与缺失项定义见 DATA-ARCHITECTURE.md §6：算不出的返回 null 并列进 nulls，
    不用 0 冒充（0 会让达成率、回款率变成假数字）。
    """
    from app.domain.dashboard import summary as _summary
    actor = await current_actor(request)
    return _summary(engine, business_unit=business_unit, country=country, team=team,
                    sales=sales, period=time, actor_name=actor.name,
                    actor_is_manager=actor.is_manager)


@app.get("/api/dashboard/v6")
async def dashboard_v6(request: Request, view: str = "team", team: str | None = None,
                       user_id: int | None = None, bu: str = "ALL",
                       actor_id: str = Depends(require_login_read)) -> dict:
    """DASHBOARD v6：业绩完成 / 客户漏斗与行业 / 商机总结 / CREDIT。

    view=team 看四个团队（team 可再筛一个队）；view=person 看单个销售（user_id）。
    bu=ALL/LABEL/UV_SYSTEM：业绩段按业务线切，团队榜与销售榜跟着变。
    权限：ADMIN/BOSS 全公司；SALES_MANAGER 本团队；SALES 本团队汇总 + 只看自己。
    """
    from app.domain.dashboard_v6 import summary as _summary_v6
    actor = await current_actor(request)
    return _summary_v6(engine, view=view, team=team,
                       user_id=user_id if view == "person" else None, bu=bu,
                       actor_role=actor.role, actor_team=actor.team,
                       actor_name=actor.name,
                       actor_scope=(actor.scope or ""))


LABEL_TEAMS = ("CN_LABEL", "ASIA_LABEL", "OVERSEA_LABEL")
UV_TEAMS = ("UV",)


def _scope_teams(actor) -> set[str] | None:
    """按账号的数据权限返回可见团队集合；None = 全公司。

    规则：总经理/管理员/市场部看全部；销售按业务线（UV / LABEL）分开，
    没显式配 scope 的按所属团队推断，避免老账号跨线看到别人的数。
    """
    role = (getattr(actor, "role", "") or "").upper()
    sc = (getattr(actor, "scope", "") or "").upper()
    if sc == "ALL":
        return None
    if role in ("ADMIN", "BOSS") and not sc:
        return None
    if sc == "UV":
        return set(UV_TEAMS)
    if sc == "LABEL":
        return set(LABEL_TEAMS)
    if sc in LABEL_TEAMS:
        return {sc}                                  # 只给本团队：中国/亚洲/海外分开算
    team = (getattr(actor, "team", "") or "").upper()
    if team in UV_TEAMS:
        return set(UV_TEAMS)
    if team in LABEL_TEAMS:
        return set(LABEL_TEAMS)
    return None


@app.get("/api/accounts")
def accounts_board(business_unit: str | None = None, country: str | None = None,
                   team: str | None = None, q: str | None = None,
                   actor=Depends(current_actor),
                   actor_id: str = Depends(require_login_read)) -> dict:
    """客户状态板：按客户聚合（不是按项目），每个客户带上自己的项目条。

    客户停在哪个阶段 = 它名下推进得最远的那个项目的阶段（活跃），
    没有活跃项目的客户按最近一次成交/关闭的阶段归入 100 或 CLOSE。
    """
    with Session(engine) as s:
        projs = s.exec(select(Project)).all()
        accs = s.exec(select(Account)).all()
        users = {u.id: u for u in s.exec(select(User)).all()}
        contacts = s.exec(select(Contact)).all()
        inters = s.exec(select(Interaction)).all()
        mkt_leads = s.exec(select(MktLead).order_by(MktLead.created_at.desc())).all()

    p_by_acc: dict[int, list[Project]] = {}
    for p in projs:
        if business_unit and p.business_unit != business_unit:
            continue
        p_by_acc.setdefault(p.account_id, []).append(p)

    last_touch: dict[int, datetime] = {}
    for it in inters:
        if it.occurred_at and (it.project_id and it.project_id in {p.id for lst in p_by_acc.values() for p in lst}):
            cur = last_touch.get(it.project_id)
            if not cur or it.occurred_at > cur:
                last_touch[it.project_id] = it.occurred_at
    primary_contact = {}
    for c in contacts:
        if c.is_primary or c.account_id not in primary_contact:
            primary_contact[c.account_id] = c

    ORDER = {"CLOSE": 0, "START": 1, "30": 2, "60": 3, "90": 4, "100": 5}
    # 每个客户挂最近一条市场部需求，前端据此决定卡片上要不要出「核实」按钮
    lead_by_acc: dict[int, MktLead] = {}
    for l in mkt_leads:
        lead_by_acc.setdefault(l.account_id, l)
    allowed = _scope_teams(actor)
    out = []
    for acc in accs:
        if allowed and (acc.team or "") not in allowed:
            continue                                  # 销售按业务线隔离：UV 看不到标识线
        if country and acc.country != country:
            continue
        if team and acc.team != team:
            continue
        if q and q.lower() not in acc.name.lower():
            continue
        plist = p_by_acc.get(acc.id) or []
        if not plist and (business_unit or q):
            continue                                    # 有筛选时不显示空客户，避免噪音
        active = [p for p in plist if p.stage not in ("CLOSE",)]
        won = [p for p in plist if p.stage == "100"]
        # 客户阶段：活跃项目里最靠后的一个；全部关闭则按关闭
        if active:
            top_p = max(active, key=lambda p: (ORDER.get(p.stage, 0), -p.id))
            stage = top_p.stage
        elif won:
            stage = "100"
        elif plist:
            stage = "CLOSE"
        else:
            stage = "START"
        # 客户档金额是「跨项目汇总」，越南盾和泰铢混在一起必须折汇，
        # 否则一个越南客户就把「稳定」这一列顶成 1.22 亿（前端按 ¥ 显示）
        val = sum(float(to_cny(p.value_amount, p.currency)) for p in plist)
        miss = sum(1 for p in plist if p.value_amount is None)
        newest = max((p.stage_entered_at for p in plist), default=None)
        last = max((last_touch.get(p.id) for p in plist if last_touch.get(p.id)), default=None)
        owner = users.get(acc.owner_id) if acc.owner_id else None
        mine_lead = lead_by_acc.get(acc.id)
        lead_hours = None
        if mine_lead and mine_lead.created_at:
            born = mine_lead.created_at
            if born.tzinfo is None:
                born = born.replace(tzinfo=timezone.utc)
            lead_hours = round((datetime.now(timezone.utc) - born).total_seconds() / 3600, 1)
        cn = primary_contact.get(acc.id)
        # v18：客户属于哪条线。老客户没存，按名下商机最集中的那条线反推，都没有就按 LABEL
        bu = acc.business_unit
        if not bu:
            cnt = {}
            for p in plist:
                cnt[p.business_unit] = cnt.get(p.business_unit, 0) + 1
            bu = max(cnt, key=cnt.get) if cnt else "LABEL"
        # YTD 销售：优先用导入表里按客户 ID 带来的数；没有再用今年成交（100）的项目金额汇总，折 CNY
        if acc.ytd_sales is not None:
            ytd = float(acc.ytd_sales)
        else:
            ytd = sum(float(to_cny(p.value_amount, p.currency)) for p in plist
                      if p.stage == "100" and p.stage_entered_at
                      and p.stage_entered_at.year == sm.date.today().year)
        out.append({
            "account_id": acc.id,
            "code": acc.code or f"C-{sm.date.today().year % 100:02d}-{acc.id:04d}",
            "name": acc.name,
            "name_en": acc.name_en,
            "business_unit": bu,
            "industry": acc.industry,
            "ytd_sales": ytd,
            "country": acc.country,
            "region": acc.region_bucket,
            "team": acc.team,
            "customer_type": acc.customer_type,
            "lifecycle": acc.lifecycle,
            "owner": owner.name if owner else None,
            "currency": acc.currency,
            "stage": stage,
            "project_count": len(plist),
            "value": val if plist else None,
            "value_missing": miss,
            "days_in_stage": (sm.date.today() - newest).days if newest else None,
            "last_contact": last.isoformat() if last else None,
            "lead_id": (lead_by_acc[acc.id].id if lead_by_acc.get(acc.id) else None),
            "lead_status": (lead_by_acc[acc.id].status if lead_by_acc.get(acc.id) else None),
            "lead_requirement": (lead_by_acc[acc.id].requirement if lead_by_acc.get(acc.id) else None),
            "lead_hours": lead_hours,
            "contact": ({"name": cn.name, "role": cn.role, "phone": cn.phone} if cn else None),
            "projects": [{
                "project_id": p.id,
                "stage": p.stage,
                "business_unit": p.business_unit,
                "application_point": p.application_point,
                "products": p.products,          # 应用点为空时卡片用产品名兜底
                "competitor": p.competitor,
                "next_action": p.next_action,
                "value": float(p.value_amount) if p.value_amount is not None else None,
                "currency": p.currency,
                "days_in_stage": (sm.date.today() - p.stage_entered_at).days,
                "overdue": (sm.date.today() - p.stage_entered_at).days > 45
                           and p.stage not in ("100", "CLOSE"),
            } for p in sorted(plist, key=lambda x: (ORDER.get(x.stage, 0), -(x.value_amount or 0)))],
        })
    # 阶段列（前端画横向泳道用），与项目看板同一套颜色语义
    cols = []
    for k in ("START", "30", "60", "90", "100", "CLOSE"):
        items = [a for a in out if a["stage"] == k]
        cols.append({"stage": k, "count": len(items),
                     "value": sum(a["value"] or 0 for a in items)})
    return {"columns": cols, "accounts": out,
            "total": len(out),
            "filters": {"business_unit": business_unit, "country": country, "team": team}}


@app.get("/api/library/lookup")
def library_lookup(q: str, actor_id: str = Depends(require_login_read)) -> dict:
    """对位查询：销售输竞品型号/品牌 → 我方对应产品的性能、特性、实战数据。

    三层来源，都不需要手工维护就能用：
    1. 选品库 Product 主数据（产品经理 Excel 导入后生效）
    2. 竞品库 CompetitorProduct 映射（品牌+型号 → our_sku）
    3. 项目实战聚合：281 个真实项目里的产品编码使用次数、应用工况、对手、阶段分布
    """
    qn = (q or "").strip()
    if not qn:
        return {"sku": None, "competitor": None, "q": qn}
    qu = qn.upper()
    with Session(engine) as s:
        projs = s.exec(select(Project)).all()
        curated = s.exec(select(Product).where(Product.sku == qu)).first()
        cmaps = s.exec(select(CompetitorProduct)).all()
        # 选品库主数据整表读出来（量在几百条级，够用且省一次连接）
        prod_map = {p.sku.upper(): p for p in s.exec(select(Product)).all()}

    def _prod_into(blk: dict, sku: str) -> dict:
        cur = prod_map.get(sku.upper())
        if cur:
            blk.update({
                "name": cur.name, "brand": cur.brand,
                "business_unit": cur.business_unit,
                "category": cur.category, "spec": cur.spec,
                "features": cur.features, "tags": cur.tags,
                "sample_days": cur.sample_days, "price_note": cur.price_note,
                "match_note": cur.match_note,
            })
        return blk

    def agg(sku: str) -> dict | None:
        rows = [p for p in projs if p.products and sku in p.products.upper()]
        if not rows:
            return None
        from collections import Counter
        apps = Counter()
        comps = Counter()
        for p in rows:
            if p.application_point:
                apps[p.application_point.strip()] += 1
            if p.competitor and p.competitor.strip() not in ("", "-"):
                comps[p.competitor.strip()] += 1
        vals = [float(p.value_amount) for p in rows if p.value_amount]
        stage_d = {}
        for p in rows:
            stage_d[p.stage] = stage_d.get(p.stage, 0) + 1
        return {
            "sku": sku,
            "name": (curated.name if curated and curated.sku == sku else None),
            "business_units": sorted({p.business_unit for p in rows}),
            "usage_count": len(rows),
            "stage_dist": stage_d,
            "top_applications": [a for a, _ in apps.most_common(5)],
            "competitors_seen": [c for c, _ in comps.most_common(5)],
            "value_sum": sum(vals) if vals else None,
            "value_median": sorted(vals)[len(vals)//2] if vals else None,
            "currency": rows[0].currency if rows else "CNY",
            "sample_next_actions": [p.next_action for p in rows[:3] if p.next_action],
        }

    # ① 竞品映射命中：输的是对手型号/品牌
    cmatch = []
    for c in cmaps:
        hay = f"{c.brand or ''} {c.model or ''}".upper()
        if qu in hay or (c.model or "").upper() in qu:
            cmatch.append(c)
    comp_block = None
    if cmatch:
        def _merge(our_sku: str) -> dict | None:
            """竞品卡里的我方块：实战统计 + 主数据（规格/特性/价格带）合并，
            只维护了映射、没录主数据时也能用（只有实战数据）。"""
            if not our_sku:
                return None
            return _prod_into(agg(our_sku) or {"sku": our_sku.upper(), "usage_count": 0}, our_sku)

        comp_block = [{
            "brand": c.brand, "model": c.model, "country": c.country,
            "our_sku": c.our_sku,
            "our": _merge(c.our_sku) if c.our_sku else None,
            "advantage": c.advantage, "weakness": c.weakness,
            "talk_point": c.talk_point, "note": c.note,
        } for c in cmatch]

    # ② 我方产品：精确编码 → 模糊编码 → 关键词（名称/特性/工况标签/规格）
    #    只有"像型号"的输入（纯 ASCII）才去项目实战做字符串匹配，
    #    否则「液氮」「耐300」这类中文工况词会被当成 SKU 误命中项目
    looks_like_sku = bool(re.match(r"^[A-Za-z0-9][A-Za-z0-9\-\.\s/+]*$", qn))
    sku_block = agg(qu) if looks_like_sku else None
    if curated:
        sku_block = _prod_into(sku_block or {"sku": qu, "usage_count": 0}, qu)

    # 关键词搜索：中文按字块、英文数字按词块切，要求全部命中（"耐300" = 含"耐"且含"300"）
    ql = qn.lower()
    toks = [t.lower() for t in re.findall(r"[\u4e00-\u9fa5]+|[A-Za-z0-9][A-Za-z0-9\-\.]*", qn)]
    matches = []
    for p in prod_map.values():
        hay = " ".join(filter(None, [
            p.sku, p.name, p.brand, p.category, p.spec, p.features, p.tags
        ])).lower()
        if toks and all(t in hay for t in toks):
            # 排序权重：编码命中 > 编码前缀 > 名称命中 > 其余
            sku_l = p.sku.lower()
            w = 0 if sku_l == ql else (1 if sku_l.startswith(ql) else (2 if ql in sku_l else 3))
            matches.append((w, p.business_unit != "LABEL", p.sku,
                            {"sku": p.sku, "name": p.name, "brand": p.brand,
                             "business_unit": p.business_unit, "category": p.category,
                             "spec": p.spec, "tags": p.tags}))
    matches.sort(key=lambda x: (x[0], x[1], x[2]))
    match_list = [m[3] for m in matches[:30]]

    # ③ 输的是竞品品牌（竞品库没建映射时）：给"对峙档案"——我们在哪些项目撞上它、用的什么型号
    rival_block = None
    rows = [p for p in projs if p.competitor and qn.upper() in p.competitor.upper()]
    if rows and not cmatch:
        from collections import Counter
        skus = Counter()
        for p in rows:
            if p.products:
                for x in p.products.split(","):
                    x = x.strip().upper()
                    if x:
                        skus[x] += 1
        rival_block = {
            "keyword": qn,
            "project_count": len(rows),
            "our_skus_used": [{"sku": k, "n": v} for k, v in skus.most_common(5)],
            "stage_dist": _stage_dist(rows),
            "top_applications": [a for a, _ in Counter(
                p.application_point.strip() for p in rows
                if p.application_point and p.application_point.strip()).most_common(5)],
        }
    return {"sku": sku_block, "competitor": comp_block, "rival": rival_block,
            "matches": match_list, "q": qn}


@app.post("/api/library/import")
async def library_import(file: UploadFile = File(...), _: str = Depends(require_login_write)) -> dict:
    """选品库 / 竞品库主数据导入。

    模板：ETIA-选品库竞品库-导入模板.xlsx，两张 sheet：
    - 我方产品：sku 必填（唯一键，重复即覆盖更新），其余列选填
    - 竞品映射：brand+model 必填（唯一键，重复即覆盖更新），our_sku 建议必填
    产品经理维护好 Excel 直接上传，导入后 /api/library/lookup 立即生效。
    """
    import io

    from openpyxl import load_workbook

    def _cells(ws: "object") -> list[dict]:
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            return []
        header = [str(h).strip() if h else "" for h in rows[0]]
        out = []
        for r in rows[1:]:
            if all(v is None or str(v).strip() == "" for v in r):
                continue
            out.append({header[i]: ("" if v is None else str(v).strip())
                        for i, v in enumerate(r) if i < len(header) and header[i]})
        return out

    wb = load_workbook(io.BytesIO(await file.read()), data_only=True)
    stats = {"products_upserted": 0, "competitors_upserted": 0}
    with Session(engine) as s:
        if "我方产品" in wb.sheetnames:
            for d in _cells(wb["我方产品"]):
                sku = (d.get("产品编码") or d.get("sku") or "").strip().upper()
                if not sku:
                    continue
                row = s.exec(select(Product).where(Product.sku == sku)).first() or Product(sku=sku)
                row.sku = sku
                row.name = d.get("产品名称") or row.name
                row.brand = d.get("品牌") or row.brand
                row.business_unit = d.get("业务线") or row.business_unit
                row.category = d.get("品类") or row.category
                row.spec = d.get("规格/参数") or row.spec
                row.features = d.get("性能/特性") or row.features
                row.tags = d.get("工况标签") or row.tags
                row.sample_days = d.get("送样周期(天)") or row.sample_days
                row.price_note = d.get("价格带") or row.price_note
                row.match_note = d.get("对位说明") or row.match_note
                s.add(row)
                stats["products_upserted"] += 1
        if "竞品映射" in wb.sheetnames:
            for d in _cells(wb["竞品映射"]):
                brand = (d.get("竞品品牌") or d.get("brand") or "").strip()
                model = (d.get("竞品型号") or d.get("model") or "").strip()
                if not brand and not model:
                    continue
                # 模板里的示例行（以"示例"开头或备注含"示例行"）不导入，避免污染真实竞品库
                if brand.startswith("示例") or "示例行" in (d.get("备注") or ""):
                    continue
                row = s.exec(select(CompetitorProduct).where(
                    CompetitorProduct.brand == brand,
                    CompetitorProduct.model == model)).first() \
                    or CompetitorProduct(brand=brand, model=model)
                row.brand, row.model = brand, model
                row.country = d.get("国家") or row.country
                row.our_sku = (d.get("我方对应型号") or row.our_sku or "").strip().upper() or row.our_sku
                row.advantage = d.get("对手强项") or row.advantage
                row.weakness = d.get("对手弱点") or row.weakness
                row.talk_point = d.get("切入话术") or row.talk_point
                row.note = d.get("备注") or row.note
                s.add(row)
                stats["competitors_upserted"] += 1
        s.commit()
    if stats["products_upserted"] == 0 and stats["competitors_upserted"] == 0:
        raise HTTPException(400, "未识别到「我方产品」或「竞品映射」sheet，请使用官方模板")
    return {"ok": True, **stats}


def _stage_dist(rows) -> dict:
    d = {}
    for p in rows:
        d[p.stage] = d.get(p.stage, 0) + 1
    return d


@app.get("/api/accounts/{account_id}")
def account_detail(account_id: int, actor_id: str = Depends(require_login_read)) -> dict:
    """一个客户一个落地页：基本信息 + 全部项目 + 时间线 + 下一步。"""
    with Session(engine) as s:
        acc = s.get(Account, account_id)
        if not acc:
            raise HTTPException(404, "account not found")
        plist = s.exec(select(Project).where(Project.account_id == account_id)).all()
        contacts = s.exec(select(Contact).where(Contact.account_id == account_id)).all()
        users = {u.id: u for u in s.exec(select(User)).all()}
        owner = users.get(acc.owner_id) if acc.owner_id else None
        ids = [p.id for p in plist]
        inters = (s.exec(select(Interaction).where(Interaction.project_id.in_(ids))
                         .order_by(Interaction.occurred_at.desc())).all() if ids else [])
        trans = (s.exec(select(StageTransitionLog).where(StageTransitionLog.project_id.in_(ids))
                        .order_by(StageTransitionLog.occurred_at.desc())).all() if ids else [])
        visits = (s.exec(select(VisitRecord).where(
            (VisitRecord.account_id == account_id) | (VisitRecord.project_id.in_(ids))
            if ids else (VisitRecord.account_id == account_id))
            .order_by(VisitRecord.created_at.desc())).all())
        pays = (s.exec(select(Payment).where(Payment.project_id.in_(ids))
                       .order_by(Payment.created_at.desc())).all() if ids else [])
        pmap = {p.id: p for p in plist}

    timeline = []
    for it in inters[:40]:
        timeline.append({
            "kind": "interaction",
            "at": it.occurred_at.isoformat() if it.occurred_at else None,
            "project_id": it.project_id,
            "stage": pmap[it.project_id].stage if it.project_id in pmap else None,
            "text": it.content_zh or it.content_summary or (it.content_raw or "")[:120],
            "raw": it.content_raw,
            "lang": it.content_lang,
            "type": it.type,
        })
    for tr in trans[:40]:
        timeline.append({
            "kind": "stage",
            "at": tr.occurred_at.isoformat() if tr.occurred_at else None,
            "project_id": tr.project_id,
            "text": f"{tr.from_stage} → {tr.to_stage}",
            "note": tr.note, "close_reason": tr.close_reason,
        })
    timeline.sort(key=lambda x: x["at"] or "", reverse=True)

    val = sum(float(to_cny(p.value_amount, p.currency)) for p in plist)
    # 资料完善度：客户档案关键 6 项 + 项目金额是否齐
    checks = [bool(acc.name), bool(acc.credit_code), bool(acc.team or acc.region_bucket),
              bool(contacts), acc.customer_type != "UNKNOWN",
              all(p.value_amount is not None for p in plist) if plist else False]
    return {
        "account": {
            "id": acc.id, "name": acc.name, "name_en": acc.name_en, "country": acc.country,
            "region": acc.region_bucket, "region_raw": acc.region_raw,
            "team": acc.team, "customer_type": acc.customer_type,
            "lifecycle": acc.lifecycle, "currency": acc.currency,
            "credit_code": acc.credit_code, "payment_terms": acc.payment_terms,
            "owner": owner.name if owner else None,
            "created_at": acc.created_at.isoformat() if acc.created_at else None,
            # v17 客户档案分区
            "code": acc.code or f"C-{sm.date.today().year % 100:02d}-{acc.id:04d}",
            "erp_code": acc.erp_code,
            "source": acc.source, "source_batch": acc.source_batch,
            "business_unit": acc.business_unit,
            "industry": acc.industry, "address": acc.address,
            "industry_trend": acc.industry_trend, "company_dev": acc.company_dev,
            "competitor_names": acc.competitor_names, "competitor_products": acc.competitor_products,
            "financial_strength": acc.financial_strength, "payment_ability": acc.payment_ability,
            "credit_limit": float(acc.credit_limit) if acc.credit_limit is not None else None,
            "ytd_sales": float(acc.ytd_sales) if acc.ytd_sales is not None else None,
            "annual_target": float(acc.annual_target) if acc.annual_target is not None else None,
            "credit_note": acc.credit_note, "order_nos": acc.order_nos,
            "rating_sales": acc.rating_sales, "rating_finance": acc.rating_finance,
            "notes": acc.notes,
        },
        "contacts": [{"id": c.id, "name": c.name, "role": c.role, "phone": c.phone,
                      "wechat": c.wechat, "email": c.email, "is_primary": c.is_primary,
                      "role_type": c.role_type, "motivators": c.motivators,
                      "detail": c.detail} for c in contacts],
        # 每次拜访自动挂在这个客户下面，不用另开页面去翻
        "visits": [{
            "id": v.id,
            "at": (v.created_at or v.updated_at).isoformat() if (v.created_at or v.updated_at) else None,
            "project_id": v.project_id,
            "product": v.product,
            "company_update": v.company_update, "people_update": v.people_update,
            "price_update": v.price_update,
            "cust_commit": v.cust_commit, "our_commit": v.our_commit,
            "next_step": v.next_step, "next_at": v.next_at.isoformat() if v.next_at else None,
            "attendees": v.attendees, "author": users.get(v.author_id).name if (v.author_id and users.get(v.author_id)) else None,
            "status": v.status,
        } for v in visits[:30]],
        "orders": [{
            "order_code": p.order_code,
            "project_id": p.project_id,
            "amount_due": float(p.amount_due or 0),
            "amount_paid": float(p.amount_paid or 0),
            "currency": p.currency,
            "due_date": p.due_date.isoformat() if p.due_date else None,
            "paid_at": p.paid_at.isoformat() if p.paid_at else None,
        } for p in pays[:20]],
        "projects": [{
            "project_id": p.id, "stage": p.stage, "business_unit": p.business_unit,
            "application_point": p.application_point, "competitor": p.competitor,
            "products": p.products, "next_action": p.next_action,
            "value": float(p.value_amount) if p.value_amount is not None else None,
            "currency": p.currency,
            "days_in_stage": (sm.date.today() - p.stage_entered_at).days,
            "stage_entered_at": p.stage_entered_at.isoformat(),
        } for p in plist],
        "timeline": timeline,
        "stats": {"project_count": len(plist), "value": val,
                  "active": sum(1 for p in plist if p.stage not in ("100", "CLOSE")),
                  "won": sum(1 for p in plist if p.stage == "100"),
                  "completeness": round(sum(checks) / len(checks), 2)},
    }


# =====================================================================
# v17 客户档案：建档 / 改档 / 删档 + 联系人（人员与关系）
# 客户 ID 规则用户还没给，code 先手填；留空发 C-YY-序号 的临时号，
# 等规则定了只改 _issue_account_code 一个函数，历史数据不用动。
# =====================================================================

class AccountIn(BaseModel):
    name: str
    name_en: str | None = None
    code: str | None = None
    erp_code: str | None = None
    country: str | None = None
    business_unit: str | None = None
    ytd_sales: Decimal | None = None
    annual_target: Decimal | None = None
    industry: str | None = None
    customer_type: str | None = None
    team: str | None = None
    owner_id: int | None = None
    lifecycle: str | None = None
    currency: str | None = None
    payment_terms: str | None = None
    credit_limit: Decimal | None = None
    address: str | None = None
    industry_trend: str | None = None
    company_dev: str | None = None
    competitor_names: str | None = None
    competitor_products: str | None = None
    financial_strength: str | None = None
    payment_ability: str | None = None
    credit_note: str | None = None
    feature: str | None = None
    order_nos: str | None = None
    notes: str | None = None
    credit_code: str | None = None
    demand: str | None = None
    demand_amount: Decimal | None = None
    demand_month: str | None = None
    source: str | None = None


class AccountPatch(BaseModel):
    name: str | None = None
    name_en: str | None = None
    code: str | None = None
    erp_code: str | None = None
    country: str | None = None
    business_unit: str | None = None
    ytd_sales: Decimal | None = None
    annual_target: Decimal | None = None
    industry: str | None = None
    customer_type: str | None = None
    team: str | None = None
    owner_id: int | None = None
    lifecycle: str | None = None
    currency: str | None = None
    payment_terms: str | None = None
    credit_limit: Decimal | None = None
    address: str | None = None
    industry_trend: str | None = None
    company_dev: str | None = None
    competitor_names: str | None = None
    competitor_products: str | None = None
    financial_strength: str | None = None
    payment_ability: str | None = None
    credit_note: str | None = None
    feature: str | None = None
    order_nos: str | None = None
    notes: str | None = None
    rating_sales: str | None = None
    rating_finance: str | None = None
    credit_code: str | None = None
    demand: str | None = None
    demand_amount: Decimal | None = None
    demand_month: str | None = None


class ContactIn(BaseModel):
    name: str
    role: str | None = None
    phone: str | None = None
    wechat: str | None = None
    email: str | None = None
    is_primary: bool | None = None
    role_type: str | None = None
    motivators: str | None = None
    detail: str | None = None


def _norm_name(name: str) -> str:
    """重名判定用的归一化：全半角、空格、括号统一，避免同一家建两张档。"""
    s = (name or "").strip().lower()
    s = re.sub(r"[\s\-（）()【】\[\]·.,，。&]", "", s)
    return s


def _issue_account_code(s: Session) -> str:
    """临时客户 ID：C-YY-####，按现有最大 id 递增。规则定了就换这一个函数。"""
    n = max((a.id or 0) for a in s.exec(select(Account)).all()) + 1
    return f"C-{sm.date.today().year % 100:02d}-{n:04d}"


@app.post("/api/accounts")
def account_create(body: AccountIn, actor_id: str = Depends(require_login_write)) -> dict:
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(400, "客户名称必填")
    with Session(engine) as s:
        norm = _norm_name(name)
        if s.exec(select(Account).where(Account.name_norm == norm)).first():
            raise HTTPException(409, "同名客户已存在，先搜一下再建档")
        data = body.model_dump(exclude_none=True)
        acc = Account(name=name, name_norm=norm,
                      country=body.country or "CN", currency=body.currency or "CNY",
                      **{k: v for k, v in data.items()
                         if k not in ("name", "country", "currency", "source")})
        # v34：CRM 建档即发号（C-YY-####），这个号永不变；ERP 编码等拿到订单再回填 erp_code
        acc.code = (body.code or "").strip() or None
        acc.source = (body.source or "MANUAL").upper()[:8]
        s.add(acc); s.commit(); s.refresh(acc)
        if not acc.code:
            acc.code = f"C-{sm.date.today().year % 100:02d}-{acc.id:04d}"
            s.add(acc); s.commit(); s.refresh(acc)
        return {"ok": True, "id": acc.id, "code": acc.code, "erp_code": acc.erp_code}


def _ytd_apply(raw: bytes, filename: str) -> dict:
    """按客户 ID 导入 YTD 销售额，顺手把行业补上。登录页与 token 推送共用这一份。

    认列名（大小写、中英文都吃）：
      客户ID / 客户编号 / 编码 / code / 客户名称
      YTD销售额 / 销售额 / 金额 / sale / amount
      行业（可选）、业务线（可选，写 LABEL 或 UV）
    只认已有客户：匹配不上就返回名单，不自动建重复档案——建档要人确认。
    """
    import csv as _csv
    import io as _io

    if not raw:
        raise HTTPException(400, "文件是空的")
    if (filename or "").lower().endswith((".xlsx", ".xlsm")):
        import openpyxl
        wb = openpyxl.load_workbook(_io.BytesIO(raw), data_only=True)
        rows = [list(r) for r in wb.active.iter_rows(values_only=True)]
    else:
        rows = list(_csv.reader(_io.StringIO(raw.decode("utf-8-sig", errors="replace"))))
    if not rows:
        raise HTTPException(400, "文件是空的")

    head = [str(x or "").strip().lower() for x in rows[0]]

    def col(*names):
        for n in names:
            for i, h in enumerate(head):
                if n in h:
                    return i
        return None

    ci = col("客户id", "客户 id", "客户编号", "编号", "code", "编码", "客户名称", "客户")
    vi = col("ytd", "销售额", "金额", "sale", "amount")
    ii = col("行业", "industry")
    bi = col("业务线", "business")
    if ci is None or vi is None:
        raise HTTPException(400, "表里至少要有一列「客户ID」和一列「YTD销售额」")

    def num(v):
        if v is None:
            return None
        if isinstance(v, (int, float, Decimal)):
            return float(v)
        s2 = re.sub(r"[^\d.\-]", "", str(v))
        try:
            return float(s2) if s2 not in ("", "-", ".") else None
        except ValueError:
            return None

    matched, unmatched = 0, []
    with Session(engine) as s3:
        accs = s3.exec(select(Account)).all()
        yy = sm.date.today().year % 100
        by_code = {(a.code or f"C-{yy:02d}-{a.id:04d}").strip().lower(): a for a in accs}
        by_name = {a.name_norm: a for a in accs}
        by_en = {(a.name_en or "").strip().lower(): a for a in accs if a.name_en}
        by_id = {str(a.id): a for a in accs}
        for r in rows[1:]:
            if not r or len(r) <= max(ci, vi):
                continue
            key = str(r[ci] or "").strip()
            amt = num(r[vi])
            if not key or amt is None:
                continue
            acc = by_code.get(key.lower())
            if acc is None and key.isdigit():
                acc = by_id.get(key)
            if acc is None:
                acc = by_name.get(_norm_name(key))
            if acc is None:
                acc = by_en.get(key.lower())
            if acc is None:
                unmatched.append(key)
                continue
            acc.ytd_sales = Decimal(str(round(amt, 2)))
            if ii is not None and r[ii]:
                acc.industry = str(r[ii]).strip()
            if bi is not None and r[bi]:
                b = str(r[bi]).strip().upper()
                acc.business_unit = "UV_SYSTEM" if b in ("UV", "UV_SYSTEM", "紫外线") else "LABEL"
            s3.add(acc)
            matched += 1
        s3.commit()
        no_code = sum(1 for a in accs if not a.code)
    return {"ok": True, "matched": matched, "unmatched": unmatched[:20],
            "unmatched_n": len(unmatched), "accounts_without_code": no_code}


@app.post("/api/accounts/ytd-import")
async def account_ytd_import(file: UploadFile = File(...),
                             actor_id: str = Depends(require_login_write)) -> dict:
    """财务在后台手动补一次数时用；销售页面不再放这个按钮。"""
    return _ytd_apply(await file.read(), file.filename or "")


# ---------------- 给 AGENT / 财务系统的固定推送地址（TASK v26-01） ----------------
# 财务每天把 YTD 订单汇总导成 xlsx/csv，POST 到这个地址即可；不需要登录 cookie，
# 只认 token。token 写在 .env 的 YTD_IMPORT_TOKEN，没配就一律 503，不裸奔。
def _ytd_token_ok(request: Request) -> bool:
    want = ((settings.YTD_IMPORT_TOKEN or "") or "").strip()
    if not want:
        return False
    got = (request.headers.get("x-import-token") or "").strip()
    if not got:
        got = (request.query_params.get("token") or "").strip()
    return got and secrets.compare_digest(got, want)


@app.get("/api/ytd/ping")
def ytd_ping(request: Request) -> dict:
    """给 AGENT 自检：token 对不对、现在库里有几家客户。"""
    if not _ytd_token_ok(request):
        raise HTTPException(401, "token 不对")
    with Session(engine) as s4:
        n = len(s4.exec(select(Account)).all())
    return {"ok": True, "accounts": n}


@app.post("/api/ytd/push")
async def ytd_push(request: Request, file: UploadFile | None = File(default=None)) -> dict:
    """token 鉴权版 YTD 推送：multipart 上传文件，或直接 POST JSON rows。

    JSON 形如 {"rows":[{"客户ID":"C-26-0001","YTD销售额":120000}, ...]}
    """
    if not _ytd_token_ok(request):
        raise HTTPException(401, "token 不对")
    if file is not None:
        raw = await file.read()
        return _ytd_apply(raw, file.filename or "")
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(400, "要么传文件，要么传 JSON")
    rows = payload.get("rows") if isinstance(payload, dict) else payload
    if not isinstance(rows, list) or not rows:
        raise HTTPException(400, "rows 是空数组")
    head = ["客户ID", "YTD销售额", "行业", "业务线"]
    table = [head]
    for r in rows:
        if isinstance(r, dict):
            table.append([r.get("客户ID") or r.get("customer_id") or r.get("code"),
                          r.get("YTD销售额") or r.get("ytd") or r.get("amount"),
                          r.get("行业") or r.get("industry"),
                          r.get("业务线") or r.get("business_unit")])
    import io as _io2
    import csv as _csv2
    buf = _io2.StringIO()
    _csv2.writer(buf).writerows(table)
    return _ytd_apply(buf.getvalue().encode("utf-8"), "rows.csv")


@app.patch("/api/accounts/{account_id}")
def account_patch(account_id: int, body: AccountPatch,
                  actor_id: str = Depends(require_login_write)) -> dict:
    with Session(engine) as s:
        acc = s.get(Account, account_id)
        if not acc:
            raise HTTPException(404, "account not found")
        data = body.model_dump(exclude_unset=True)
        if "name" in data and data["name"]:
            acc.name = data["name"].strip()
            acc.name_norm = _norm_name(acc.name)
        for k, v in data.items():
            if k in ("name", "id", "name_norm"):
                continue
            setattr(acc, k, v)
        s.add(acc); s.commit()
        return {"ok": True}


class CustomerAssign(BaseModel):
    owner_id: int


@app.get("/api/customers")
def customers_board(actor=Depends(current_actor),
                    actor_id: str = Depends(require_login_read)) -> dict:
    """客户页 v29：按生命周期分池 + 商机分段计数 + 人员名单（认领/指派要点人）。

    池子口径：SUSPECT 公海 / POTENTIAL 潜在 / APPROACH 接触 / ACTIVE 交易 / CHURN 流失。
    商机按项目 stage 直接数：START / 30 / 60 / 90 / 100 / LOST。
    """
    with Session(engine) as s:
        accs = s.exec(select(Account)).all()
        users = {u.id: u for u in s.exec(select(User)).all()}
        projs = s.exec(select(Project)).all()
        contacts = s.exec(select(Contact)).all()
        visits = s.exec(select(VisitRecord)).all()

    allowed = _scope_teams(actor)
    p_by: dict[int, list[Project]] = {}
    for p in projs:
        p_by.setdefault(p.account_id, []).append(p)
    c_by: dict[int, Contact] = {}
    for c in contacts:
        cur = c_by.get(c.account_id)
        if cur is None or (c.is_primary and not cur.is_primary):
            c_by[c.account_id] = c
    v_cnt: dict[int, int] = {}
    for v in visits:
        if v.account_id:
            v_cnt[v.account_id] = v_cnt.get(v.account_id, 0) + 1

    counts = {"SUSPECT": 0, "POTENTIAL": 0, "APPROACH": 0, "ACTIVE": 0, "CHURN": 0}
    stages = {"START": 0, "30": 0, "60": 0, "90": 0, "100": 0, "LOST": 0}
    rows = []
    for acc in accs:
        if allowed and (acc.team or "") not in allowed:
            continue
        lc = (acc.lifecycle or "POTENTIAL").upper()
        if lc in ("ACTIVE", "CLOSE"):
            bucket = "ACTIVE"
        elif lc in ("DORMANT", "LOST", "CHURNED", "CHURN"):
            bucket = "CHURN"
        elif lc in counts:
            bucket = lc
        else:
            bucket = "POTENTIAL"
        counts[bucket] += 1

        plist = p_by.get(acc.id) or []
        for p in plist:
            if p.stage in stages:
                stages[p.stage] += 1

        owner = users.get(acc.owner_id or 0)
        rows.append({
            "id": acc.id, "code": acc.code, "name": acc.name, "name_en": acc.name_en,
            "lifecycle": lc, "bucket": bucket,
            "owner_id": acc.owner_id, "owner": owner.name if owner else None,
            "team": acc.team, "business_unit": acc.business_unit, "country": acc.country,
            "industry": acc.industry, "ytd_sales": float(acc.ytd_sales or 0),
            "projects": len(plist), "open": len([p for p in plist if p.stage != "CLOSE"]),
            "demand": acc.demand, "demand_amount": float(acc.demand_amount or 0),
            "demand_month": acc.demand_month,
            "contact": (c_by[acc.id].name if acc.id in c_by else None),
            "contact_phone": (c_by[acc.id].phone if acc.id in c_by else None),
            "visits": v_cnt.get(acc.id, 0),
            "orders": acc.order_nos, "terms": acc.payment_terms,
            "feature": acc.feature, "churn_reason": acc.churn_reason,
            "credit": float(acc.credit_limit or 0),
            "source": acc.source, "source_batch": acc.source_batch,
            "need_fill": [n for n, ok in (("联系人", acc.id in c_by),
                                          ("行业", bool(acc.industry)),
                                          ("需求", bool(acc.demand)),
                                          ("国家", bool(acc.country))) if not ok],
            "created_at": acc.created_at.isoformat() if acc.created_at else None,
        })
    rows.sort(key=lambda r: (r["bucket"], -(r["ytd_sales"] or 0), r["name"] or ""))

    people = [{"id": u.id, "name": u.name, "team": u.team or "", "role": (u.role or "SALES").upper()}
              for u in users.values() if bool(u.active)]
    people.sort(key=lambda p: (p["team"] or "~", p["name"] or ""))
    return {"counts": counts, "stages": stages, "rows": rows, "people": people}


def _actor_user(s: Session, actor) -> User:
    """把登录上下文映射到 user 表：先认企微 userid，再认姓名。"""
    u = None
    if getattr(actor, "userid", None):
        u = s.exec(select(User).where(User.wecom_userid == actor.userid)).first()
    if not u and getattr(actor, "name", None):
        u = s.exec(select(User).where(User.name == actor.name)).first()
    if not u:
        raise HTTPException(400, "当前账号还没在用户表里建档，无法认领/指派；先让管理员建档")
    return u


@app.post("/api/customers/{account_id}/claim")
def customer_claim(account_id: int, actor=Depends(current_actor),
                   actor_id: str = Depends(require_login_write)) -> dict:
    """认领：公海/无主客户挂到自己名下，同时从 SUSPECT 进到 POTENTIAL。"""
    with Session(engine) as s:
        acc = s.get(Account, account_id)
        if not acc:
            raise HTTPException(404, "客户不存在")
        if acc.owner_id:
            raise HTTPException(409, "这家客户已有负责人，要换人请用指派")
        me = _actor_user(s, actor)
        acc.owner_id = me.id
        acc.team = acc.team or me.team
        if (acc.lifecycle or "").upper() in ("", "SUSPECT"):
            acc.lifecycle = "POTENTIAL"
        s.add(acc); s.commit()
        return {"ok": True, "owner": me.name, "lifecycle": acc.lifecycle}


@app.post("/api/customers/{account_id}/churn")
def customer_churn(account_id: int, body: dict, actor_id: str = Depends(require_login_write)) -> dict:
    """登记流失：写原因 + 备注，状态置 CHURN。原因由销售在下拉里选。"""
    reason = (body.get("reason") or "").strip()
    if not reason:
        raise HTTPException(400, "流失原因必选")
    note = (body.get("note") or "").strip()
    with Session(engine) as s:
        acc = s.get(Account, account_id)
        if not acc:
            raise HTTPException(404, "客户不存在")
        acc.churn_reason = reason + ("（" + note + "）" if note else "")
        acc.lifecycle = "CHURN"
        s.add(acc); s.commit()
        return {"ok": True, "id": acc.id, "churn_reason": acc.churn_reason}


@app.post("/api/accounts/{account_id}/projects")
def account_project_create(account_id: int, body: dict, actor_id: str = Depends(require_login_write)) -> dict:
    """客户档案里的项目信息：建档时一起录，先挂 START。"""
    with Session(engine) as s:
        acc = s.get(Account, account_id)
        if not acc:
            raise HTTPException(404, "客户不存在")
        p = Project(account_id=acc.id, customer_id=acc.id, name=(body.get("name") or "").strip() or None,
                    business_unit=(body.get("business_unit") or acc.business_unit or "LABEL"),
                    application_point=body.get("application_point") or None,
                    products=body.get("products") or None,
                    stage="START", currency=acc.currency or "CNY",
                    value_amount=body.get("value_amount") or None,
                    expected_close_date=body.get("expected_close_date") or None,
                    owner_id=acc.owner_id)
        s.add(p); s.commit(); s.refresh(p)
        return {"ok": True, "id": p.id}


@app.post("/api/customers/{account_id}/assign")
def customer_assign(account_id: int, body: CustomerAssign, actor=Depends(current_actor),
                    actor_id: str = Depends(require_login_write)) -> dict:
    """指派：把客户挂到指定销售名下（通讯录选人），SUSPECT 一并转 POTENTIAL。"""
    with Session(engine) as s:
        acc = s.get(Account, account_id)
        if not acc:
            raise HTTPException(404, "客户不存在")
        target = s.get(User, body.owner_id)
        if not target:
            raise HTTPException(400, "没有这个销售")
        acc.owner_id = target.id
        if target.team:
            acc.team = target.team
        if (acc.lifecycle or "").upper() in ("", "SUSPECT"):
            acc.lifecycle = "POTENTIAL"
        s.add(acc); s.commit()
        return {"ok": True, "owner": target.name, "lifecycle": acc.lifecycle}


@app.delete("/api/accounts/{account_id}")
def account_delete(account_id: int, actor_id: str = Depends(require_login_write)) -> dict:
    """删客户：只有「空档」能删。

    有商机、有拜访、有回款的客户一律 409——删掉等于把商机与历史拜访从系统里抹掉，
    这类客户应该改成 DORMANT/LOST，而不是消失。
    """
    with Session(engine) as s:
        acc = s.get(Account, account_id)
        if not acc:
            raise HTTPException(404, "account not found")
        if s.exec(select(Project).where(Project.account_id == account_id)).first():
            raise HTTPException(409, "这个客户名下还有商机，不能删；要停合作请把生命周期改成 DORMANT/LOST")
        if s.exec(select(VisitRecord).where(VisitRecord.account_id == account_id)).first():
            raise HTTPException(409, "这个客户已有拜访记录，不能删")
        for c in s.exec(select(Contact).where(Contact.account_id == account_id)).all():
            s.delete(c)
        s.delete(acc); s.commit()
        return {"ok": True, "deleted": account_id}


@app.post("/api/accounts/{account_id}/contacts")
def contact_create(account_id: int, body: ContactIn,
                   actor_id: str = Depends(require_login_write)) -> dict:
    if not (body.name or "").strip():
        raise HTTPException(400, "人名必填")
    with Session(engine) as s:
        if not s.get(Account, account_id):
            raise HTTPException(404, "account not found")
        c = Contact(account_id=account_id, name=body.name.strip(),
                    role=body.role, phone=body.phone, wechat=body.wechat,
                    email=body.email,
                    is_primary=bool(body.is_primary), role_type=body.role_type,
                    motivators=body.motivators, detail=body.detail)
        s.add(c); s.commit(); s.refresh(c)
        return {"ok": True, "id": c.id}


@app.patch("/api/contacts/{contact_id}")
def contact_patch(contact_id: int, body: ContactIn,
                  actor_id: str = Depends(require_login_write)) -> dict:
    with Session(engine) as s:
        c = s.get(Contact, contact_id)
        if not c:
            raise HTTPException(404, "contact not found")
        for k, v in body.model_dump(exclude_unset=True).items():
            setattr(c, k, v)
        s.add(c); s.commit()
        return {"ok": True}


@app.delete("/api/contacts/{contact_id}")
def contact_delete(contact_id: int, actor_id: str = Depends(require_login_write)) -> dict:
    with Session(engine) as s:
        c = s.get(Contact, contact_id)
        if not c:
            raise HTTPException(404, "contact not found")
        s.delete(c); s.commit()
        return {"ok": True}


# =====================================================================
# 报价单：算法纯函数 → 存版本 → 确认 → 门禁认这张单
# 60→90 的硬条件是「已确认的报价单」，所以报价必须落库、必须有版本，
# 否则门禁只是个装饰品。
# =====================================================================
QUOTE_LIVE = ("CONFIRMED", "SENT", "WON")


def _quote_out(q: Quote) -> dict:
    """报价单出参：breakdown 是 JSON 字符串，前端需要的是结构"""
    try:
        bd = _json.loads(q.breakdown) if q.breakdown else {}
    except (ValueError, TypeError):
        bd = {}
    return {
        "id": q.id, "project_id": q.project_id, "version": q.version,
        "status": q.status, "currency": q.currency,
        "amount": float(q.amount or 0),
        "lines": bd.get("lines", []), "warnings": bd.get("warnings", []),
        "algo": bd.get("algo"), "title": bd.get("title"),
        "created_at": str(q.created_at)[:19] if q.created_at else None,
        "is_live": q.status in QUOTE_LIVE,
    }


def _has_confirmed_quote(s: Session, project_id: int) -> bool:
    return s.exec(select(Quote).where(Quote.project_id == project_id,
                                      Quote.status == "CONFIRMED")).first() is not None


def _build_state(p: Project, s: Session) -> sm.ProjectState:
    """从库里拼出门禁需要的状态。所有入口共用，避免各处手写导致口径不一。

    关键：门禁要的每一项都必须在库里有落点，否则门禁永远红着、逼人绕过。
      - 送样记录 → Interaction(type="SAMPLE")，不是让前端传数组
      - 测试结论 → Project.test_result
      - 报价单   → Quote 表最新有效版本
      - 试单/回款 → Interaction(type="ORDER") 计数
    """
    q = s.exec(select(Quote).where(Quote.project_id == p.id,
                                   Quote.status.in_(QUOTE_LIVE))
               .order_by(Quote.version.desc())).first()
    terms = {}
    if p.delivery_terms:
        try:
            terms = _json.loads(p.delivery_terms)
        except (ValueError, TypeError):
            terms = {}

    its = s.exec(select(Interaction).where(Interaction.project_id == p.id)).all()
    samples = [{"product": i.content_summary or i.content_raw,
                "sent_at": str(i.occurred_at)[:10] if i.occurred_at else None}
               for i in its if i.type == "SAMPLE"]
    orders = [i for i in its if i.type == "ORDER"]
    # tags 为空的老数据按试单计（导入时没有这个字段，不能因此把它们漏掉）
    trials = sum(1 for i in orders
                 if "TRIAL" in (i.tags or "TRIAL").upper()
                 or "试单" in (i.content_summary or ""))
    paid = sum(1 for i in orders
               if "PAID" in (i.tags or "").upper() or "回款" in (i.content_summary or ""))

    return sm.ProjectState(
        stage=sm.Stage(p.stage),
        business_unit=p.business_unit,
        stage_entered_at=p.stage_entered_at,
        sample_mode=sm.sample_mode_of(p.business_unit),
        application_point=p.application_point,
        source=p.source,
        value_amount=float(p.value_amount) if p.value_amount else None,
        annual_volume=p.annual_volume,
        delivery_terms=terms or None,
        test_result=p.test_result,
        sample_records=samples,
        trial_orders=trials,
        paid_orders=paid,
        quote_id=q.id if q else None,
        quote_confirmed=bool(q and q.status == "CONFIRMED"),
    )


class QuoteSaveIn(BaseModel):
    params: dict = {}
    key: str | None = None
    actor_id: int = 0


@app.post("/api/projects/{project_id}/quotes")
def save_quote(project_id: int, body: QuoteSaveIn,
               actor: str = Depends(require_login_write)) -> dict:
    """算价并存成新版本（历史版本不覆盖，报价必须可追溯）"""
    from app.core.tenant import TENANT
    from app.pricing.registry import PriceError, quote as do_quote

    with Session(engine) as s:
        p = s.get(Project, project_id)
        if not p:
            raise HTTPException(404, "project not found")
        try:
            res = do_quote(body.key or TENANT.pricing_key, **body.params)
        except PriceError as e:
            raise HTTPException(400, str(e))

        last = s.exec(select(Quote).where(Quote.project_id == project_id)
                      .order_by(Quote.version.desc())).first()
        ver = (last.version + 1) if last else 1
        q = Quote(
            project_id=project_id, version=ver, status="DRAFT",
            currency=res.currency, amount=res.total,
            breakdown=_json.dumps({
                "algo": res.key, "title": res.title,
                "lines": [{"label": l.label, "formula": l.formula, "amount": str(l.amount)}
                          for l in res.lines],
                "warnings": res.warnings, "meta": res.meta,
            }, ensure_ascii=False),
            created_by=body.actor_id or None,
        )
        s.add(q)
        s.commit()
        s.refresh(q)
        return {"ok": True, "quote": _quote_out(q)}


class QuoteConfirmIn(BaseModel):
    actor_id: int = 0
    note: str | None = None


@app.post("/api/quotes/{quote_id}/confirm")
def confirm_quote(quote_id: int, body: QuoteConfirmIn,
                  actor: str = Depends(require_login_write)) -> dict:
    """确认报价：确认后这张单才算「有效报价」，90 阶段门禁才认。
    同一项目只允许一张 CONFIRMED，旧版本自动作废（标记 SUPERSEDED，不删除）。"""
    with Session(engine) as s:
        q = s.get(Quote, quote_id)
        if not q:
            raise HTTPException(404, "quote not found")
        if q.status == "CONFIRMED":
            return {"ok": True, "quote": _quote_out(q), "note": "已是确认状态"}
        if q.status in ("LOST",):
            raise HTTPException(409, "已丢单的报价不能确认，请新建版本")

        for old in s.exec(select(Quote).where(Quote.project_id == q.project_id,
                                              Quote.status == "CONFIRMED")).all():
            old.status = "SUPERSEDED"
            s.add(old)
        q.status = "CONFIRMED"
        q.confirmed_by = body.actor_id or None
        s.add(q)
        # 确认报价 = 一次商务动作，进时间线；否则客户档案里看不到"哪天报的价"
        s.add(Interaction(
            project_id=q.project_id, type="QUOTE", source="MANUAL",
            content_summary=f"报价单 v{q.version} 确认：{q.currency} {float(q.amount):,.2f}",
            content_raw=body.note, occurred_at=datetime.now(timezone.utc), confirmed=True,
        ))
        s.commit()
        s.refresh(q)
        return {"ok": True, "quote": _quote_out(q)}


@app.get("/api/projects/{project_id}/quotes")
def list_quotes(project_id: int, actor_id: str = Depends(require_login_read)) -> dict:
    with Session(engine) as s:
        qs = s.exec(select(Quote).where(Quote.project_id == project_id)
                    .order_by(Quote.version.desc())).all()
        return {"quotes": [_quote_out(q) for q in qs],
                "has_confirmed": any(q.status == "CONFIRMED" for q in qs)}


class TermsIn(BaseModel):
    """商务条款 + 测试结论：60→90 门禁要的每一项都必须有录入入口。

    只把字段加进模型、不给入口，等于门禁永远红着——
    销售会去别处口头报数，系统就失去了意义。
    """
    annual_volume: str | None = None
    delivery_place: str | None = None
    payment_terms: str | None = None
    currency: str | None = None
    value_amount: float | None = None
    test_result: str | None = None       # PASS / FAIL / PENDING
    actor_id: int = 0


@app.post("/api/projects/{project_id}/terms")
def save_terms(project_id: int, body: TermsIn,
               actor: str = Depends(require_login_write)) -> dict:
    with Session(engine) as s:
        p = s.get(Project, project_id)
        if not p:
            raise HTTPException(404, "project not found")
        terms = {}
        if p.delivery_terms:
            try:
                terms = _json.loads(p.delivery_terms)
            except (ValueError, TypeError):
                terms = {}
        for k in ("delivery_place", "payment_terms", "currency"):
            v = getattr(body, k)
            if v is not None:
                terms[k] = v.strip()
        if body.annual_volume is not None:
            p.annual_volume = body.annual_volume.strip() or None
        if body.test_result is not None:
            if body.test_result not in ("PASS", "FAIL", "PENDING", ""):
                raise HTTPException(400, "test_result 只能是 PASS / FAIL / PENDING")
            p.test_result = body.test_result or None
            # 测试结论变化是阶段信号，进时间线，方便回溯"哪天通过的"
            if body.test_result:
                s.add(Interaction(
                    project_id=p.id, type="TEST", source="MANUAL",
                    content_summary=f"测试结论：{body.test_result}",
                    occurred_at=datetime.now(timezone.utc), confirmed=True,
                ))
        if body.value_amount is not None:
            p.value_amount = Decimal(str(body.value_amount))
            p.value_basis = p.value_basis or "销售填写"
        if terms:
            p.delivery_terms = _json.dumps(terms, ensure_ascii=False)
            if terms.get("currency"):
                p.currency = terms["currency"]
        s.add(p)
        s.commit()
        s.refresh(p)
        return {"ok": True, "annual_volume": p.annual_volume,
                "test_result": p.test_result,
                "delivery_terms": terms, "gate": sm.check_gate(_build_state(p, s)).missing}


class OrderIn(BaseModel):
    kind: str                     # TRIAL / PAID / FORMAL
    amount: float | None = None
    note: str | None = None
    actor_id: int = 0


@app.post("/api/projects/{project_id}/orders")
def add_order(project_id: int, body: OrderIn,
              actor: str = Depends(require_login_write)) -> dict:
    """登记订单：90→100 要「试单 ≥2 张、回款 ≥1 张」，必须有地方录。

    不建独立的 order 表——订单在本系统里只承担「阶段举证」这一个作用，
    真正的订单/发货/开票在 ERP。这里记成一条 Interaction，避免造一个半吊子订单中心。
    """
    if body.kind not in ("TRIAL", "PAID", "FORMAL"):
        raise HTTPException(400, "kind 只能是 TRIAL / PAID / FORMAL")
    with Session(engine) as s:
        p = s.get(Project, project_id)
        if not p:
            raise HTTPException(404, "project not found")
        label = {"TRIAL": "试单", "PAID": "回款", "FORMAL": "正式订单"}[body.kind]
        amt = f" {p.currency} {body.amount:,.2f}" if body.amount else ""
        s.add(Interaction(
            project_id=project_id, type="ORDER", source="MANUAL",
            content_summary=f"{label}{amt}",
            content_raw=body.note, tags=body.kind,
            occurred_at=datetime.now(timezone.utc), confirmed=True,
        ))
        s.commit()
        st = _build_state(p, s)
        return {"ok": True, "gate": sm.check_gate(st).missing,
                "trial_orders": st.trial_orders, "paid_orders": st.paid_orders}


@app.get("/api/projects/{project_id}")
def project_detail(project_id: int, actor_id: str = Depends(require_login_read)) -> dict:
    with Session(engine) as s:
        p = s.get(Project, project_id)
        if not p:
            raise HTTPException(404, "project not found")
        acc = s.get(Account, p.account_id)
        history = s.exec(select(StageTransitionLog)
                         .where(StageTransitionLog.project_id == project_id)).all()
        state = _build_state(p, s)
        gate = sm.check_gate(state)
        pj = p.model_dump()
        if pj.get("value_amount") is not None:
            pj["value_amount"] = round(float(pj["value_amount"]), 2)
        quotes = s.exec(select(Quote).where(Quote.project_id == project_id)
                        .order_by(Quote.version.desc())).all()
        return {
            "project": pj,
            "account": acc.model_dump() if acc else None,
            "gate": {"ok": gate.ok, "missing": gate.missing, "hints": gate.hints},
            "sla": sm.sla_status(state),
            "history": [h.model_dump() for h in history],
            "quotes": [_quote_out(q) for q in quotes],
            "quote_ready": _has_confirmed_quote(s, project_id),
        }


@app.post("/api/projects/{project_id}/stage")
def change_stage(project_id: int, body: TransitionIn,
                 actor: str = Depends(require_login_write)) -> dict:
    """唯一的阶段入口：校验门禁 → 写审计 → 返回可高亮的缺失字段"""
    with Session(engine) as s:
        p = s.get(Project, project_id)
        if not p:
            raise HTTPException(404, "project not found")
        state = _build_state(p, s)
        try:
            tr = sm.transition(state, actor_id=body.actor_id, to=body.to_stage,
                               evidence=body.evidence, close_reason=body.close_reason,
                               note=body.note)
        except sm.GateError as e:
            # 409：前端据此弹「还缺这几项」而不是泛化报错
            raise HTTPException(409, detail={"message": e.result.message(),
                                            "missing": e.result.missing,
                                            "hints": e.result.hints})
        p.stage = state.stage.value
        p.stage_entered_at = state.stage_entered_at
        if body.close_reason:
            p.close_reason = body.close_reason.value
        s.add(p)
        s.add(StageTransitionLog(project_id=project_id, from_stage=tr.from_stage.value,
                                 to_stage=tr.to_stage.value, actor_id=body.actor_id,
                                 evidence=str(body.evidence),
                                 close_reason=body.close_reason.value if body.close_reason else None,
                                 note=body.note))
        s.commit()
        return {"ok": True, "stage": p.stage}


@app.get("/api/visits/plan")
def visit_plan(actor_id: str = Depends(require_login_read),
               owner_id: int | None = None, week_size: int = Query(5, ge=1, le=10)) -> dict:
    """AI 拜访计划的『候选池』：规则排序在前（可解释），AI 只做话术与目标生成。
    排序依据：阶段停留超期 > 阶段越靠后 > 金额越大 > 越久未联系。"""
    with Session(engine) as s:
        q = select(Project).where(Project.stage.in_(["30", "60", "90"]))
        if owner_id:
            q = q.where(Project.owner_id == owner_id)
        ranked = []
        acc_map = {a.id: a for a in s.exec(select(Account)).all()}
        last_touch: dict[int, str] = {}
        for it in s.exec(select(Interaction).order_by(Interaction.id.desc())).all():
            last_touch.setdefault(it.project_id, str(it.occurred_at)[:10] if it.occurred_at else "")
        for p in s.exec(q).all():
            state = _build_state(p, s)
            sla = sm.sla_status(state)
            overdue = 1 if sla["level"] == "overdue" else 0
            score = (overdue * 1000 + {"30": 1, "60": 2, "90": 3}.get(p.stage, 0) * 100
                     + (float(p.value_amount or 0) / 10000) + sla["days"] * 0.5)
            acc = acc_map.get(p.account_id)
            ranked.append({
                "project_id": p.id,
                "account": acc.name if acc else f"项目 #{p.id}",
                "customer_type": acc.customer_type if acc else None,
                "country": acc.country if acc else None,
                "region": (acc.region_raw or acc.region_bucket) if acc else None,
                "business_unit": p.business_unit,
                "application_point": p.application_point,
                "next_action": p.next_action,
                "value_amount": float(p.value_amount) if p.value_amount else None,
                "currency": p.currency,
                "last_touch": last_touch.get(p.id),
                "score": round(score, 1), "sla": sla, "stage": p.stage,
                "reason": f"停在 {p.stage} 阶段 {sla['days']} 天",
            })
        ranked.sort(key=lambda x: -x["score"])
        return {"candidates": ranked[:40], "recommended": ranked[:week_size],
                "note": "AI 在此池内生成拜访目标与提问清单，销售可增删"}


# =====================================================================
# 企业微信集成：OAuth 静默授权 + JS-SDK 签名
# =====================================================================
class MinutesIn(BaseModel):
    project_id: int
    voice_id: str | None = None          # 企微 JS-SDK 上传的语音 localId
    text: str | None = None              # 兜底：直接文字输入


def _match_user_by_name(s: Session, wecom_name: str):
    """按企微显示名找已有账号，避免一个人登录两次就多出一条重复档案。

    库里姓名可能带括号别名（唐勇(Mark Tang)），企微显示名通常只有中文名，
    所以先全等、再做括号前缀匹配；只匹配还没绑定 userid 的账号。
    """
    nm = (wecom_name or "").strip()
    if not nm:
        return None
    users = [u for u in s.exec(select(User)).all() if not (u.wecom_userid or "").strip()]
    for u in users:
        if (u.name or "").strip() == nm:
            return u
    for u in users:
        n = (u.name or "").strip()
        for br in ("(", "（"):
            if n.startswith(nm + br) or nm.startswith(n + br):
                return u
    return None


@app.get("/api/me")
def me(response: Response, code: str | None = None,
       actor=Depends(current_actor)) -> dict:
    """两条路径，别混：

    1) 带 code → 登录入口：OAUTH code 换 userid → 白名单 → 种签名 cookie，只返回身份。
    2) 不带 code → 当前登录人资料：直接读 cookie 里的身份（与排行榜同一个 authz 上下文），
       返回已登录者自己的姓名/团队/角色，供「我的」页面展示。
    企微外首次打开且未登录 → 401 指引，不带任何数据。
    """
    if AUTH.demo_mode and not code:
        return {"userid": actor.userid, "name": actor.name, "team": actor.team,
                "role": actor.role, "demo": True, "oauth_url": None}
    if not code:
        raise HTTPException(401, {"message": "请在企业微信中打开本应用",
                                  "oauth_url": wecom.oauth_url() if not wecom.cfg.missing() else None})
    info = wecom.code_to_userid(code)
    userid = info.get("userid") or ""
    from app.auth import AUTH as A, is_allowed
    if not is_allowed(userid):
        raise HTTPException(403, "你的企业微信账号不在本系统授权名单内，请联系管理员")
    # 首次登录自动建档；已存在则关联 userid
    with Session(engine) as s:
        u = s.exec(select(User).where(User.wecom_userid == userid)).first()
        if not u:
            u = _match_user_by_name(s, info.get("name") or "")
            if u:
                u.wecom_userid = userid
        if not u:
            u = User(name=info.get("name") or userid, wecom_userid=userid)
            s.add(u)
        u.team = u.team or "企微"
        s.add(u); s.commit(); s.refresh(u)
    # 签名 cookie，HttpOnly：前端 JS 拿不到，无法伪造
    response.set_cookie("etia_session", make_session(userid),
                        httponly=True, samesite="none", secure=True, max_age=12*3600)
    return {"userid": userid, "name": info.get("name"), "id": u.id}


@app.get("/wecom/login", include_in_schema=False)
def wecom_login(request: Request):
    """企微工作台入口：静默授权，用户不需要输任何东西。

    - 已登录 → 直接进看板
    - 企微未配置 → 退回邮箱密码登录页（外网入口照旧可用）
    """
    from urllib.parse import quote
    if verify_session(request.cookies.get("etia_session")):
        return RedirectResponse("/dashboard", status_code=303)
    if wecom.cfg.missing():
        return RedirectResponse("/login?err=wecom", status_code=303)
    return RedirectResponse(wecom.oauth_url("/wecom/done"), status_code=303)


@app.get("/wecom/done", include_in_schema=False)
def wecom_done(code: str, next: str = "/dashboard"):
    """OAuth 回调：code → userid → 白名单 → 建档 → 种签名 cookie → 回看板。"""
    import os as _os
    from app.auth import is_allowed
    target = next if next.startswith("/") and not next.startswith("//") else "/dashboard"
    try:
        info = wecom.code_to_userid(code)
    except Exception as e:                              # noqa: BLE001
        print(f"[wecom] code 换 userid 失败：{e}")
        return RedirectResponse("/login?err=wecom", status_code=303)
    userid = (info.get("userid") or "").strip()
    if not userid:
        return RedirectResponse("/login?err=wecom", status_code=303)
    if not is_allowed(userid):
        return RedirectResponse("/login?err=deny", status_code=303)
    # 建档/关联：authz 靠 User.wecom_userid 反查角色，没有这条记录会被当成 SALES 只看自己
    default_role = _os.getenv("WECOM_DEFAULT_ROLE", "SALES").strip().upper() or "SALES"
    try:
        with Session(engine) as s:
            u = s.exec(select(User).where(User.wecom_userid == userid)).first()
            if not u:
                u = _match_user_by_name(s, info.get("name") or "")
            if u:
                u.wecom_userid = userid
                if info.get("name"):
                    u.name = u.name or info["name"]
            else:
                u = User(name=info.get("name") or userid, wecom_userid=userid, role=default_role)
            s.add(u); s.commit()
    except Exception as e:                              # noqa: BLE001
        print(f"[wecom] 建档失败（不影响登录）：{e}")
    resp = RedirectResponse(target, status_code=303)
    resp.set_cookie("etia_session", make_session(userid), max_age=AUTH.session_hours * 3600,
                    httponly=True, samesite="none", secure=True, path="/")
    return resp


@app.get("/api/wecom/jsconfig")
def wecom_jsconfig(url: str) -> dict:
    return wecom.jsapi_config(url, uuid.uuid4().hex[:8], int(__import__("time").time()))


@app.post("/api/ai/minutes")
def ai_minutes(body: MinutesIn,
               actor: str = Depends(require_login_write)) -> dict:
    """AI 纪要：语音→文字（企微 translateVoice 或 ASR）→ 结构化草稿。
    MVP 阶段：先落 NOTE 原文，标注 AI 整理、待人工确认。接入 LLM 后补 content_summary。"""
    if not (body.voice_id or body.text):
        raise HTTPException(400, "voice_id 或 text 至少一项")
    with Session(engine) as s:
        p = s.get(Project, body.project_id)
        if not p:
            raise HTTPException(404, "project not found")
        it = Interaction(project_id=body.project_id, type="NOTE", source="VOICE",
                         content_raw=body.text or f"[语音纪要 voice_id={body.voice_id} 待转写]",
                         confirmed=False)
        s.add(it)
        s.commit()
        s.refresh(it)
        return {"ok": True, "interaction_id": it.id,
                "summary": it.content_raw,
                "note": "AI 整理草稿，需在时间线中人工确认后生效"}


@app.get("/api/projects/{project_id}/interactions")
def project_interactions(project_id: int, actor_id: str = Depends(require_login_read)) -> dict:
    with Session(engine) as s:
        its = s.exec(select(Interaction).where(
            Interaction.project_id == project_id).order_by(Interaction.id)).all()
        return {"interactions": [i.model_dump() for i in its]}


@app.get("/api/tenant")
def tenant_config() -> dict:
    """租户配置：前端据此渲染业务线、阶段措辞、品牌色、币种。

    这一层是"任何公司可用"的关键——换客户只换 config/tenant.yaml，
    前端不用改一行代码就知道新的业务线叫什么、30 阶段该显示什么话。
    """
    from app.core.tenant import STAGE_CODES, TENANT

    return {
        "code": TENANT.code,
        "name": TENANT.name,
        "name_full": TENANT.name_full,
        "brand": TENANT.brand,
        "business_units": [{
            "code": b.code, "name": b.name, "name_en": b.name_en,
            "currency": b.currency, "stage30": b.stage30,
            "stage30_en": b.stage30_en, "color": b.color,
            "sample_mode": b.sample_mode,
        } for b in TENANT.business_units],
        "stages": [{
            "code": c,
            "label": TENANT.stage_label(c, "zh"),
            "label_en": TENANT.stage_label(c, "en"),
        } for c in STAGE_CODES],
        "close_reasons": [{"code": c, "label": l} for c, l in TENANT.close_reasons],
        "markets": [{"code": m.code, "name": m.name,
                     "currency": m.currency, "lang": m.lang} for m in TENANT.markets],
        "locales": TENANT.locales,
        "default_locale": TENANT.default_locale,
        "customer_types": [{"code": c, "label": l, "note": n}
                           for c, l, n in TENANT.customer_types],
        "pricing_key": TENANT.pricing_key,
        "warnings": TENANT.warnings,
    }


# =====================================================================
# 报价：确定性纯函数，绝不经 LLM
# 算法按租户配置 pricing.key 切换（label_area / steel_weight / list_price），
# 界面只认 PriceResult 这个结构，所以换行业不用换前端。
# =====================================================================
class QuoteBody(BaseModel):
    key: str | None = None           # 不传则用租户配置的 pricing.key
    params: dict = {}
    project_id: int | None = None    # 传了就带出项目上下文（客户/应用点），便于落报价单


@app.get("/api/pricing/catalog")
def pricing_catalog() -> dict:
    from app.core.tenant import TENANT
    from app.pricing.registry import catalog
    return {"tenant_key": TENANT.pricing_key, "algorithms": catalog()}


@app.post("/api/pricing/quote")
def pricing_quote(body: QuoteBody, actor_id: str = Depends(require_login_read)) -> dict:
    from app.core.tenant import TENANT
    from app.pricing.registry import PriceError, quote

    key = body.key or TENANT.pricing_key
    ctx: dict = {}
    if body.project_id:
        with Session(engine) as s:
            p = s.get(Project, body.project_id)
            if p:
                acc = s.get(Account, p.account_id) if p.account_id else None
                ctx = {"project": p.name, "account": acc.name if acc else None,
                       "application_point": p.application_point,
                       "currency": TENANT.currency_of(acc.country if acc else None)}
    try:
        res = quote(key, **body.params)
    except PriceError as e:
        raise HTTPException(400, str(e))
    return {
        "key": res.key, "title": res.title, "currency": ctx.get("currency") or res.currency,
        "lines": [{"label": l.label, "formula": l.formula, "amount": str(l.amount)}
                  for l in res.lines],
        "total": str(res.total), "warnings": res.warnings, "meta": res.meta,
        "text": res.render(), "context": ctx,
        "note": "报价由确定性公式计算，AI 不参与算价；价格条款以正式报价单为准",
    }


@app.get("/api/meta/teams")
def meta_teams() -> dict:
    with Session(engine) as s:
        return {"teams": [u.team for u in s.exec(select(User)).all() if u.team]}


# =====================================================================
# 市场部潜在客户录入（TASK v28-09）
# 市场部只填四件事：业务线、国家、客户需求、对应销售。
# 落库即 POTENTIAL，挂在指定销售名下，销售在「客户 → 潜在」里直接看到。
# 单条与 Excel 批量共用同一套校验，避免两条路写出两种数据。
# =====================================================================
_MKT_BU = {
    "label": "LABEL", "标签": "LABEL", "标签线": "LABEL",
    "uv": "UV_SYSTEM", "uv_system": "UV_SYSTEM", "固化": "UV_SYSTEM", "紫外线": "UV_SYSTEM",
}
_MKT_CUR = {"CN": "CNY", "VN": "VND", "TH": "THB", "US": "USD", "SG": "SGD",
            "MY": "MYR", "ID": "IDR", "PH": "PHP", "DE": "EUR", "GB": "GBP",
            "JP": "JPY", "KR": "KRW", "IN": "INR", "TW": "TWD", "HK": "HKD",
            "AU": "AUD", "CA": "CAD", "MX": "MXN", "BR": "BRL"}
_MKT_ROLES = ("SALES", "SALES_MANAGER", "ADMIN", "BOSS", "MARKETING")
_MKT_HEAD = ["客户名称*", "英文名", "业务线", "国家", "行业", "客户需求", "对应销售"]


@app.get("/mkt-lead", include_in_schema=False)
def page_mkt_lead():
    """市场部潜在客户录入：单条 + Excel 批量。"""
    return FileResponse("app/web/static/mkt_lead.html", headers=NO_CACHE)


@app.get("/api/mkt/sales")
def mkt_sales(actor_id: str = Depends(require_login_read)) -> dict:
    with Session(engine) as s:
        us = s.exec(select(User)).all()
    rows = [{"id": u.id, "name": u.name, "team": u.team or "",
             "role": (u.role or "SALES").upper()} for u in us
            if (u.role or "SALES").upper() in _MKT_ROLES and bool(u.active)]
    rows.sort(key=lambda r: (r["team"] or "~", r["name"] or ""))
    return {"sales": rows, "teams": sorted({r["team"] for r in rows if r["team"]})}


def _mkt_owner(s: Session, owner_id: int | None, owner_text: str | None) -> User:
    """按 ID 或姓名/企微账号找销售，必须唯一命中，模糊歧义直接报错。"""
    us = s.exec(select(User)).all()
    if owner_id:
        for u in us:
            if u.id == int(owner_id):
                return u
        raise HTTPException(400, f"没有这个销售 ID：{owner_id}")
    t = (owner_text or "").strip()
    if not t:
        raise HTTPException(400, "请指定对应销售")
    tl = t.lower()
    hit = [u for u in us if (u.name or "").strip() == t
           or (u.wecom_userid or "").lower() == tl
           or (u.email or "").lower().split("@")[0] == tl]
    if len(hit) == 1:
        return hit[0]
    if len(hit) > 1:
        raise HTTPException(400, f"销售「{t}」匹配到 {len(hit)} 人，请写全名或登录账号")
    near = [u for u in us if t in (u.name or "")]
    if len(near) == 1:
        return near[0]
    if len(near) > 1:
        raise HTTPException(400, f"销售「{t}」匹配到 {len(near)} 人，请写全名")
    raise HTTPException(400, f"找不到销售：{t}")


def _mkt_create(s: Session, *, name, name_en, business_unit, country, industry,
                requirement, owner_id, owner_text, actor) -> dict:
    nm = (name or "").strip()
    if not nm:
        raise HTTPException(400, "客户名称必填")
    norm = _norm_name(nm)
    exist = s.exec(select(Account).where(Account.name_norm == norm)).first()
    if exist:
        raise HTTPException(409, f"客户已存在：{exist.name}（{exist.code or exist.id}）")
    owner = _mkt_owner(s, owner_id, owner_text)
    bu = _MKT_BU.get((business_unit or "").strip().lower())
    if not bu:
        bu = "UV_SYSTEM" if "UV" in (owner.team or "").upper() else "LABEL"
    cc = (country or "CN").strip().upper()[:3]
    note = (requirement or "").strip()
    acc = Account(
        name=nm, name_norm=norm,
        name_en=(name_en or "").strip() or None,
        country=cc, currency=_MKT_CUR.get(cc, "CNY"),
        business_unit=bu, industry=(industry or "").strip() or None,
        team=owner.team, owner_id=owner.id, lifecycle="POTENTIAL",
        notes=(f"市场部录入（{actor or 'market'}）：{note}" if note
               else f"市场部录入（{actor or 'market'}）"),
    )
    acc.code = _issue_account_code(s)
    s.add(acc)
    s.flush()
    lead = MktLead(account_id=acc.id, owner_id=owner.id, requirement=note or None,
                   source="MARKETING", created_by=actor or "market", status="PENDING")
    s.add(lead)
    s.flush()
    return {"ok": True, "id": acc.id, "code": acc.code, "name": acc.name, "lead_id": lead.id,
            "owner": owner.name, "owner_id": owner.id, "team": owner.team,
            "business_unit": bu, "country": cc}


class MktLeadIn(BaseModel):
    name: str
    name_en: str | None = None
    business_unit: str | None = None
    country: str | None = None
    industry: str | None = None
    requirement: str | None = None
    owner_id: int | None = None
    owner: str | None = None


@app.post("/api/mkt/lead")
def mkt_lead_create(body: MktLeadIn, actor: str = Depends(require_login_write)) -> dict:
    with Session(engine) as s:
        out = _mkt_create(s, name=body.name, name_en=body.name_en,
                          business_unit=body.business_unit, country=body.country,
                          industry=body.industry, requirement=body.requirement,
                          owner_id=body.owner_id, owner_text=body.owner, actor=actor)
        s.commit()
    return out


@app.get("/api/mkt/template")
def mkt_template():
    import io as _io
    import openpyxl
    from openpyxl.utils import get_column_letter
    from urllib.parse import quote

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "潜在客户"
    ws.append(_MKT_HEAD)
    ws.append(["Bangkok Pack Co.", "Bangkok Pack", "LABEL", "TH", "OUTDOOR",
               "食品标改柔版，年用量 30 万 m²", "林伟"])
    ws.append(["河内光源", "Hanoi Light Source", "UV", "VN", "ELEC_MFG",
               "印刷线灯头改造，要 8 支点光源", "黄凯"])
    for i, w in enumerate([26, 22, 12, 10, 14, 42, 14], start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws2 = wb.create_sheet("填写说明")
    for a, b in [
        ("怎么填", ""),
        ("客户名称*", "必填；重名的会被跳过，不会覆盖已有档案"),
        ("业务线", "填 LABEL 或 UV；空着按对应销售所在团队推断"),
        ("国家", "两位代码：CN / VN / TH / US / DE / SG / MY …"),
        ("行业", "PCB / STEEL_CERAMIC / OUTDOOR / MEDICAL / AUTO / OPT_MODULE / ELEC_MFG / RESEARCH / DAILY"),
        ("客户需求", "一句话写清要什么、量大概多少，会写进客户档案备注"),
        ("对应销售", "写销售姓名（或企业微信账号），必须唯一匹配到人"),
        ("录入结果", "自动成为「潜在」客户，挂在对应销售名下，销售在客户页「潜在」里看到"),
    ]:
        ws2.append([a, b])
    ws2.column_dimensions["A"].width = 14
    ws2.column_dimensions["B"].width = 86
    buf = _io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    fn = quote("市场部潜在客户导入模板.xlsx")
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{fn}"})


@app.post("/api/mkt/lead-import")
async def mkt_lead_import(file: UploadFile = File(...), dry_run: bool = Query(True),
                          actor: str = Depends(require_login_write)) -> dict:
    """Excel/CSV 批量录入。默认 dry_run=true 只预演，前端确认后再 dry_run=false 落库。"""
    import csv as _csv
    import io as _io

    raw = await file.read()
    if not raw:
        raise HTTPException(400, "文件是空的")
    if (file.filename or "").lower().endswith((".xlsx", ".xlsm")):
        import openpyxl
        wb = openpyxl.load_workbook(_io.BytesIO(raw), data_only=True)
        rows = [list(r) for r in wb.active.iter_rows(values_only=True)]
    else:
        rows = list(_csv.reader(_io.StringIO(raw.decode("utf-8-sig", errors="replace"))))
    if not rows:
        raise HTTPException(400, "文件是空的")
    head = [str(x or "").strip().lower().replace(" ", "") for x in rows[0]]

    def col(*names):
        for n in names:
            for i, h in enumerate(head):
                if n in h:
                    return i
        return None

    ci = col("客户名称", "客户名", "name")
    oi = col("对应销售", "销售", "owner", "sales")
    if ci is None or oi is None:
        raise HTTPException(400, "表里至少要有「客户名称」「对应销售」两列")
    ei = col("英文名", "english", "name_en")
    bi = col("业务线", "business")
    coi = col("国家", "country")
    ii = col("行业", "industry")
    ri = col("客户需求", "需求", "requirement", "note")

    results, created, dup, bad = [], 0, 0, 0
    seen: set[str] = set()
    with Session(engine) as s:
        accs = {a.name_norm for a in s.exec(select(Account)).all()}
        for idx, r in enumerate(rows[1:], start=2):
            def cell(i: int | None) -> str:
                if i is None or i >= len(r) or r[i] is None:
                    return ""
                return str(r[i]).strip()
            nm = cell(ci)
            if not nm:
                continue
            norm = _norm_name(nm)
            if norm in seen or norm in accs:
                dup += 1
                results.append({"row": idx, "name": nm, "status": "跳过",
                                "msg": "重名：已有档案或表内重复", "owner": cell(oi)})
                continue
            try:
                out = _mkt_create(s, name=nm, name_en=cell(ei), business_unit=cell(bi),
                                  country=cell(coi), industry=cell(ii),
                                  requirement=cell(ri), owner_id=None,
                                  owner_text=cell(oi), actor=actor)
            except HTTPException as e:
                bad += 1
                results.append({"row": idx, "name": nm, "status": "错误",
                                "msg": str(e.detail), "owner": cell(oi)})
                continue
            seen.add(norm)
            created += 1
            results.append({"row": idx, "name": out["name"], "status": "新增",
                            "msg": f"{out['business_unit']} · {out['country']}",
                            "owner": out["owner"]})
        if dry_run:
            s.rollback()
        else:
            s.commit()
    return {"ok": True, "dry_run": dry_run, "created": created, "dup": dup, "bad": bad,
            "rows": results[:200], "rows_n": len(results)}


# ---------------- 需求核实：有效 → 进接触；无效 → 打回市场部 ----------------
def _notify_send(s: Session, to: str | None, content: str, kind: str,
                 ref_id: int | None = None) -> dict:
    """统一通知出站：企业微信应用消息优先，短信作为备份通道。

    NOTIFY_CHANNEL=wecom（默认）→ 走企微自建应用 message/send，to 为企微 userid，多个用 | 分隔
    NOTIFY_CHANNEL=sms          → 走 SMS_PROVIDER（http 网关 / none 只模拟）
    不管成功失败都先落 sms_outbox（现已当「通知出站箱」用），事后可对账。
    """
    import os as _os

    row = SmsOutbox(to_phone=(to or None), content=content, kind=kind, ref_id=ref_id)
    channel = (_os.getenv("NOTIFY_CHANNEL") or "wecom").strip().lower()
    row.provider = "wecom" if channel == "wecom" else (_os.getenv("SMS_PROVIDER") or "none")
    if not to:
        row.status = "SIMULATED"
        row.err = "未配置接收人"
        s.add(row)
        s.flush()
        return {"id": row.id, "status": row.status, "provider": row.provider}

    try:
        if channel == "wecom":
            from app.wecom import wecom as _wc
            ids = "|".join([x.strip() for x in str(to).replace(",", "|").split("|") if x.strip()])
            d = _wc.send_text(ids, content)
            if d.get("errcode"):
                raise RuntimeError(f"企微返回 {d.get('errcode')}: {d.get('errmsg')}")
        else:
            import requests
            provider = (_os.getenv("SMS_PROVIDER") or "none").strip().lower()
            if provider in ("", "none", "off"):
                row.status = "SIMULATED"
                s.add(row)
                s.flush()
                return {"id": row.id, "status": row.status, "provider": row.provider}
            url = _os.getenv("SMS_HTTP_URL", "").strip()
            if not url:
                raise RuntimeError("SMS_HTTP_URL 未配置")
            hdr = {"Content-Type": "application/json"}
            tok = _os.getenv("SMS_HTTP_TOKEN", "").strip()
            if tok:
                hdr["Authorization"] = f"Bearer {tok}"
            r = requests.post(url, json={"to": to, "content": content}, headers=hdr, timeout=8)
            if r.status_code >= 300:
                raise RuntimeError(f"网关返回 {r.status_code}: {r.text[:120]}")
        row.status = "SENT"
        row.sent_at = datetime.now(timezone.utc)
    except Exception as e:                     # 发送失败也留痕，别让提醒静默丢掉
        row.status = "FAILED"
        row.err = str(e)[:300]
    s.add(row)
    s.flush()
    return {"id": row.id, "status": row.status, "provider": row.provider}


def _notify_targets(s: Session, kind: str, team: str | None = None) -> str:
    """按角色/职位取接收人的企微 userid。

    boss    → 总经理（ADMIN/BOSS 且职位含「总经理」），没有就退回 ADMIN
    mkt     → MARKETING
    manager → 该需求所属团队的团队主管（BOSS/SALES_MANAGER 且 team 一致），
              取不到就退回任意 SALES_MANAGER
    都优先读 .env 的 WECOM_NOTIFY_BOSS / _MKT / _MANAGER（写死最稳）。
    """
    import os as _os

    env_map = {"boss": "WECOM_NOTIFY_BOSS", "mkt": "WECOM_NOTIFY_MKT",
               "manager": "WECOM_NOTIFY_MANAGER"}
    env = env_map.get(kind, "")
    v = (_os.getenv(env) or "").strip() if env else ""
    if v:
        return v

    us = [u for u in s.exec(select(User)).all()
          if (u.wecom_userid or "").strip() and bool(u.active)]
    if kind == "mkt":
        pick = [u for u in us if (u.role or "").upper() == "MARKETING"]
    elif kind == "boss":
        pick = [u for u in us if (u.role or "").upper() in ("BOSS", "ADMIN")
                and "总经理" in (u.title or "")]
        if not pick:
            pick = [u for u in us if (u.role or "").upper() == "ADMIN"]
    else:
        pick = [u for u in us if (u.role or "").upper() in ("BOSS", "SALES_MANAGER")
                and team and (u.team or "") == team]
        if not pick:
            pick = [u for u in us if (u.role or "").upper() == "SALES_MANAGER"]
    return "|".join(sorted({u.wecom_userid.strip() for u in pick}))


def _mkt_notice(s: Session, lead: MktLead, acc: Account | None, owner: User | None,
                text: str) -> list[dict]:
    """把一条提醒同时发给市场部与直线经理；没人绑定企微就只留在出站箱。"""
    team = (owner.team if owner else None) or ""
    out = []
    for kind in ("mkt", "manager"):
        out.append(_notify_send(s, _notify_targets(s, kind, team), text, "MKT_INVALID", lead.id))
    return out


def _mkt_scan_overdue() -> dict:
    """24 小时未核实 → 企微应用消息提醒老板。幂等：reminded_at 写过就不再重复发。"""
    import os as _os

    hours = float(_os.getenv("MKT_REMIND_HOURS", "24") or 24)
    sent = 0
    with Session(engine) as s:
        users = {u.id: u for u in s.exec(select(User)).all()}
        accs = {a.id: a for a in s.exec(select(Account)).all()}
        now = datetime.now(timezone.utc)
        for lead in s.exec(select(MktLead).where(MktLead.status == "PENDING")).all():
            if lead.reminded_at:
                continue
            born = lead.created_at
            if born is None:
                continue
            if born.tzinfo is None:
                born = born.replace(tzinfo=timezone.utc)
            if (now - born).total_seconds() < hours * 3600:
                continue
            acc = accs.get(lead.account_id)
            owner = users.get(lead.owner_id) if lead.owner_id else None
            req = (lead.requirement or "（未填需求）")[:50]
            txt = (f"【ETIA CRM】市场部需求已超 {int(hours)} 小时未核实："
                   f"{acc.name if acc else '未知客户'}｜销售：{owner.name if owner else '未指派'}｜需求：{req}")
            _notify_send(s, _notify_targets(s, "boss"), txt, "MKT_24H", lead.id)
            lead.reminded_at = now
            s.add(lead)
            sent += 1
        s.commit()
    return {"scanned_at": datetime.now(timezone.utc).isoformat(), "reminded": sent}


def _mkt_reminder_start() -> None:
    """后台常驻：每 20 分钟扫一遍超时未核实的需求。"""
    import asyncio

    async def _loop():
        while True:
            try:
                _mkt_scan_overdue()
            except Exception as e:              # 后台任务绝不能让进程挂掉
                print(f"[mkt] reminder loop error: {e}")
            await asyncio.sleep(1200)

    try:
        asyncio.get_running_loop().create_task(_loop())
    except RuntimeError:
        pass


@app.get("/mkt-check", include_in_schema=False)
def page_mkt_check():
    """需求核实页：有效 → 进接触；无效 → 必填原因，打回市场部。"""
    return FileResponse("app/web/static/mkt_check.html", headers=NO_CACHE)


@app.get("/api/mkt/leads")
def mkt_leads(status: str | None = None, mine: bool = False,
              actor_id: str = Depends(require_login_read)) -> dict:
    with Session(engine) as s:
        users = {u.id: u for u in s.exec(select(User)).all()}
        accs = {a.id: a for a in s.exec(select(Account)).all()}
        rows = []
        for l in s.exec(select(MktLead).order_by(MktLead.created_at.desc())).all():
            if status and (l.status or "").upper() != status.upper():
                continue
            acc = accs.get(l.account_id)
            owner = users.get(l.owner_id) if l.owner_id else None
            born = l.created_at
            if born and born.tzinfo is None:
                born = born.replace(tzinfo=timezone.utc)
            hours = round((datetime.now(timezone.utc) - born).total_seconds() / 3600, 1) if born else None
            rows.append({"id": l.id, "account_id": l.account_id,
                         "account": acc.name if acc else "", "code": acc.code if acc else "",
                         "owner": owner.name if owner else "", "team": owner.team if owner else "",
                         "requirement": l.requirement or "", "status": l.status,
                         "created_at": born.isoformat() if born else None,
                         "hours": hours, "reason": l.reason,
                         "reason_type": l.reason_type,
                         "reason_label": MKT_REASONS.get(l.reason_type or "", ""),
                         "reminded": bool(l.reminded_at),
                         "checked_at": l.checked_at.isoformat() if l.checked_at else None})
    return {"leads": rows, "n": len(rows)}


class MktCheckIn(BaseModel):
    result: str            # VALID / INVALID
    reason: str | None = None
    reason_type: str | None = None


# 无效原因只能从这几类里选，配合一句说明；不让销售只写「无」糊过去。
MKT_REASONS = {
    "NO_PROJECT": "仅询价，无实际项目",
    "SMALL_VOLUME": "用量或预算太小",
    "NO_PRODUCT": "没有对应产品线",
    "NO_CONTACT": "联系不上客户",
    "DUPLICATE": "重复需求",
    "OUT_OF_SCOPE": "非目标市场/地区",
    "OTHER": "其他（须注明）",
}


@app.post("/api/mkt/leads/{lead_id}/check")
def mkt_lead_check(lead_id: int, body: MktCheckIn,
                   actor: str = Depends(require_login_write)) -> dict:
    r = (body.result or "").strip().upper()
    if r not in ("VALID", "INVALID"):
        raise HTTPException(400, "result 只能是 VALID 或 INVALID")
    reason_type = (body.reason_type or "").strip().upper()
    reason = (body.reason or "").strip()
    if r == "INVALID":
        if reason_type not in MKT_REASONS:
            raise HTTPException(400, "判定无效必须先选原因类型：" + " / ".join(MKT_REASONS.values()))
        if len(reason) < 6:
            raise HTTPException(400, "判定无效必须写清原因（不少于 6 个字）：市场部要知道为什么被拒")
        import re as _re
        if not _re.search(r"\w", reason):
            raise HTTPException(400, "无效原因说明不能只写符号")
    with Session(engine) as s:
        lead = s.get(MktLead, lead_id)
        if not lead:
            raise HTTPException(404, "这条需求不存在")
        if (lead.status or "").upper() != "PENDING":
            raise HTTPException(409, f"这条需求已核实过（{lead.status}）")
        acc = s.get(Account, lead.account_id)
        owner = s.get(User, lead.owner_id) if lead.owner_id else None
        lead.status = r
        lead.checked_at = datetime.now(timezone.utc)
        lead.checked_by = actor
        lead.reason_type = reason_type or None
        lead.reason = reason or None
        s.add(lead)
        if acc:
            acc.lifecycle = "ACTIVE" if r == "VALID" else "DORMANT"
            s.add(acc)
        s.commit()
        acc_id = lead.account_id
        notified = []
        if r == "INVALID":
            txt = (f"【ETIA CRM】需求判无效：{acc.name if acc else '未知客户'}"
                   f"｜销售：{owner.name if owner else '未指派'}｜原因：{reason[:60]}")
            notified = _mkt_notice(s, lead, acc, owner, txt)
            s.commit()
    return {"ok": True, "status": r, "lead_id": lead_id,
            "account_id": acc_id,
            "stage": "接触" if r == "VALID" else "无效需求",
            "notified": notified}


@app.post("/api/mkt/notify-test")
def mkt_notify_test(actor: str = Depends(require_login_write)) -> dict:
    """发一条测试通知，确认企业微信通道通（默认发给老板接收人）。"""
    with Session(engine) as s:
        to = _notify_targets(s, "boss")
        r = _notify_send(s, to, "【ETIA CRM】企微通知通道测试：收到这条说明提醒已能正常送达。",
                         "TEST", None)
        s.commit()
    return {"ok": r.get("status") == "SENT", "to": to, **r}


@app.get("/api/mkt/stats")
def mkt_stats(year: int | None = None, actor_id: str = Depends(require_login_read)) -> dict:
    """市场部指标：年度需求数、有效、无效、待核实、有效率。分母只算已核实的。"""
    y = year or sm.date.today().year
    with Session(engine) as s:
        users = {u.id: u for u in s.exec(select(User)).all()}
        accs = {a.id: a for a in s.exec(select(Account)).all()}
        leads = [l for l in s.exec(select(MktLead)).all()
                 if l.created_at and (l.created_at.year == y)]
        total = len(leads)
        valid = sum(1 for l in leads if l.status == "VALID")
        invalid = sum(1 for l in leads if l.status == "INVALID")
        pending = sum(1 for l in leads if l.status == "PENDING")
        checked = valid + invalid
        rate = round(valid / checked * 100, 1) if checked else None
        months = {}
        for l in leads:
            m = l.created_at.month
            cell = months.setdefault(m, {"total": 0, "valid": 0, "invalid": 0, "pending": 0})
            cell["total"] += 1
            key = {"VALID": "valid", "INVALID": "invalid"}.get(l.status, "pending")
            cell[key] += 1
        invalid_rows = []
        reason_count = {}
        for l in leads:
            if l.status != "INVALID":
                continue
            acc = accs.get(l.account_id)
            owner = users.get(l.owner_id) if l.owner_id else None
            rt = l.reason_type or "UNSET"
            reason_count[rt] = reason_count.get(rt, 0) + 1
            invalid_rows.append({"lead_id": l.id, "account": acc.name if acc else "",
                                 "owner": owner.name if owner else "",
                                 "reason": l.reason or "",
                                 "reason_type": l.reason_type or "",
                                 "checked_at": l.checked_at.isoformat() if l.checked_at else None})
        invalid_rows.sort(key=lambda x: x["checked_at"] or "", reverse=True)
    invalid_reasons = [{"type": k,
                        "label": MKT_REASONS.get(k, "未填原因类型"),
                        "count": v}
                       for k, v in sorted(reason_count.items(), key=lambda x: -x[1])]
    return {"year": y, "total": total, "valid": valid, "invalid": invalid,
            "pending": pending, "checked": checked, "valid_rate": rate,
            "months": {str(k): months[k] for k in sorted(months)},
            "invalid_reasons": invalid_reasons,
            "invalid_rows": invalid_rows[:40]}


# =====================================================================
# Excel 导入：上传 → 解析 → （预演）→ 落库
# 数据是持续进来的，所以默认 dry_run=true，人先看清楚"会新增什么、会更新什么"再提交；
# 同一份文件按 sha256 识别，重复上传不会造重复数据。
# =====================================================================
@app.post("/api/import")
async def import_excel(files: list[UploadFile] = File(...),
                       dry_run: bool = Query(True, description="true=只预演不入库"),
                       actor: str = Depends(require_login_write)) -> dict:
    import tempfile
    from pathlib import Path as _P

    from app.importer.parser import decide, quality_report
    from app.services.importer_service import (
        STAGING, commit_import, file_sha, stage_upload,
    )

    tmpdir = _P(tempfile.mkdtemp())
    paths = []
    for f in files:
        p = tmpdir / (f.filename or "upload.xlsx")
        p.write_bytes(await f.read())
        paths.append(p)

    projs = []
    for p in paths:
        projs.extend(parse_file(p))
    decisions = decide(projs)
    report = quality_report(projs, decisions)
    report["detail"] = [{"行": pr.row_no, "客户": pr.customer_name, "决策": d.disposition,
                         "原因": d.reason}
                        for pr, d in zip(projs, decisions)][:50]

    sha = file_sha(paths[0]) if len(paths) == 1 else "multi:" + ",".join(
        file_sha(p) for p in paths)[:32]
    # 预演时把解析结果暂存：用户点「确认入库」时直接用它，
    # 不能重新上传重解析——否则两次解析之间老客户已经入库，数字会对不上
    token = None
    if dry_run:
        token = stage_upload(projs, decisions, actor)

    with Session(engine) as s:
        prev = s.exec(select(ImportBatch).where(
            ImportBatch.sha256 == sha,
            ImportBatch.status == "COMMITTED")).first()
        batch = ImportBatch(filename=", ".join(p.name for p in paths), sha256=sha)
        try:
            res = commit_import(s, projs, decisions, batch=batch, actor=actor, dry_run=dry_run)
        except Exception as e:                 # 落库失败必须回滚，不能留半截数据
            s.rollback()
            raise HTTPException(500, f"导入失败，已回滚，库内数据未变：{type(e).__name__}: {e}")

    report.update({
        "imported": not dry_run,
        "dry_run": dry_run,
        "stage_token": token,
        "batch_id": res.batch_id,
        "summary": res.message,
        "changes": {
            "accounts_new": res.accounts_new,
            "accounts_matched": res.accounts_matched,
            "projects_new": res.projects_new,
            "projects_updated": res.projects_updated,
            "projects_skipped": res.projects_skipped,
            "interactions_new": res.interactions_new,
        },
        "stage_conflicts": res.stage_conflicts,
        "review_rows": res.review_rows,
        "unknown_skus": res.unknown_skus,
        "duplicate_upload": bool(prev) and dry_run,
    })
    if prev and not dry_run:
        report["summary"] += "（注意：该文件此前已导入过，本次只补差异，未产生重复数据）"
    return report


@app.post("/api/import/commit")
def import_commit(token: str = Query(..., description="预演时返回的 stage_token"),
                  actor: str = Depends(require_login_write)) -> dict:
    """用预演结果直接入库，不重新上传、不重新解析。

    这是"预览 → 确认"的正确做法：预览里看到新增 3 个项目，入库就必须真的是 3 个。
    重新上传会让中间状态漂移（客户已建、项目已插），数字永远对不上。
    """
    from app.services.importer_service import STAGING, commit_import, take_upload

    item = take_upload(token, actor)
    if item is None:
        raise HTTPException(410, "预览已过期或已被使用，请重新上传文件预览")
    projs, decisions, sha = item
    with Session(engine) as s:
        batch = ImportBatch(filename=sha[1] or "-", sha256=sha[0])
        try:
            res = commit_import(s, projs, decisions, batch=batch, actor=actor, dry_run=False)
        except Exception as e:
            s.rollback()
            raise HTTPException(500, f"导入失败，已回滚：{type(e).__name__}: {e}")
    return {
        "ok": True, "batch_id": res.batch_id, "summary": res.message,
        "changes": {
            "accounts_new": res.accounts_new, "accounts_matched": res.accounts_matched,
            "projects_new": res.projects_new, "projects_updated": res.projects_updated,
            "projects_skipped": res.projects_skipped,
            "interactions_new": res.interactions_new,
        },
        "stage_conflicts": res.stage_conflicts,
        "review_rows": res.review_rows,
        "unknown_skus": res.unknown_skus,
    }


@app.get("/api/import/batches")
def import_batches(limit: int = 20, actor: str = Depends(require_login_read)) -> dict:
    """导入台账：谁在什么时候传了什么、带来多少增量。"""
    with Session(engine) as s:
        rows = s.exec(select(ImportBatch).order_by(ImportBatch.id.desc()).limit(limit)).all()
        return {"items": [{
            "id": b.id, "filename": b.filename, "sha256": b.sha256, "actor": b.actor,
            "status": b.status, "rows_total": b.rows_total,
            "accounts_new": b.accounts_new, "accounts_matched": b.accounts_matched,
            "projects_new": b.projects_new, "projects_updated": b.projects_updated,
            "interactions_new": b.interactions_new,
            "created_at": b.created_at.isoformat() if b.created_at else None,
        } for b in rows]}


@app.get("/api/import/unknown-skus")
def import_unknown_skus(limit: int = 100, actor: str = Depends(require_login_read)) -> dict:
    """产品编码待补清单：项目里在用、产品库还没有的编码，按使用频次排序。"""
    from app.services.importer_service import _unknown_skus
    with Session(engine) as s:
        items = _unknown_skus(s)
    return {"total": len(items), "items": items[:limit]}
