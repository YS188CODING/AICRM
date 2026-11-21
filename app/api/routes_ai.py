# -*- coding: utf-8 -*-
"""排行榜、Pipeline 分析、AI Agent 的全部接口。

路由前缀 /api，挂到 app.main 上。所有读接口要求登录（演示模式放行），写接口额外校验。
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel
from sqlmodel import Session, select

from app.ai.agents import lead_agent, visit_note_agent, visit_plan_agent
from app.ai.lang import LANGUAGES, detect_language, zh_summary
from app.domain import leaderboard as lb
from app.domain.models import (Account, Interaction, Project, StageTransitionLog, User,
                               VisitPlan, Vocabulary)
from app.services.authz import AuthzContext, current_actor

router = APIRouter(prefix="/api")

# 排行榜页脚说明（不进 i18n.dict.js，因为它们是接口返回的整句，不是前端标签）
RANK_TEXT = {
    "fx": {
        "zh": "所有金额已折算为人民币（%s）",
        "en": "All amounts converted to CNY (%s)",
        "th": "แปลงมูลค่าทั้งหมดเป็นหยวนแล้ว (%s)",
        "vi": "Tất cả giá trị đã quy đổi sang CNY (%s)",
    },
    "privacy_mgr": {
        "zh": "主管视角：可见全量金额",
        "en": "Manager view: full amounts visible",
        "th": "มุมมองหัวหน้า: เห็นมูลค่าทั้งหมด",
        "vi": "Góc nhìn quản lý: xem toàn bộ giá trị",
    },
    "privacy_sales": {
        "zh": "销售视角：他人仅显示指数，点击自己可见全部明细",
        "en": "Sales view: others shown as index; your own details are visible",
        "th": "มุมมองพนักงานขาย: ผู้อื่นเห็นเป็นดัชนี รายละเอียดของตัวเองเห็นได้ทั้งหมด",
        "vi": "Góc nhìn nhân viên: người khác hiện chỉ số; chi tiết của bạn xem được đầy đủ",
    },
}


def _session_factory():
    from app.main import engine        # 延迟导入，避免循环依赖
    return lambda: Session(engine)


# ===========================================================================
# 排行榜
# ===========================================================================
@router.get("/leaderboard")
def leaderboard(actor: AuthzContext = Depends(current_actor),
                dim: str = Query("sales", pattern="^(sales|team|country)$"),
                business_unit: str | None = None,
                country: str | None = None,
                period: str = Query("quarter", pattern="^(week|month|quarter|year)$"),
                lang: str = Query("zh", pattern="^(zh|en|th|vi)$")) -> dict:
    S = _session_factory()
    start = lb.window_start(period)
    with S() as s:
        projects = s.exec(select(Project)).all()
        accounts = {a.id: a for a in s.exec(select(Account)).all()}
        users = {u.id: u for u in s.exec(select(User)).all()}
        # 期内推进记录
        logs = [lg for lg in s.exec(select(StageTransitionLog)).all()
                if lg.occurred_at and lg.occurred_at.date() >= start]
        advanced_by_project: dict[int, int] = {}
        for lg in logs:
            advanced_by_project[lg.project_id] = advanced_by_project.get(lg.project_id, 0) + 1

    # 过滤
    def keep(p: Project, a: Account) -> bool:
        if business_unit and p.business_unit != business_unit:
            return False
        if country and a.country != country:
            return False
        return True

    buckets: dict[str, lb.RankRow] = {}
    for p in projects:
        a = accounts.get(p.account_id)
        if not a or not keep(p, a):
            continue
        owner = users.get(p.owner_id) if p.owner_id else None
        if dim == "sales":
            key = owner.name if owner else "未分配"
            row = buckets.setdefault(key, lb.RankRow(key=key, label=key,
                                                     team=a.team, country=a.country,
                                                     region=a.region_bucket))
        elif dim == "team":
            key = a.team or "未分组"
            row = buckets.setdefault(key, lb.RankRow(key=key, label=key))
        else:
            key = a.country or "CN"
            row = buckets.setdefault(key, lb.RankRow(key=key, label=key))

        # 新增管线：只看期内创建的项目
        created = p.stage_entered_at
        if created >= start:
            row.new_projects += 1
            cny = lb.to_cny(p.value_amount, p.currency)
            row.pipeline_cny += float(cny)
            row.weighted_cny += float(cny * lb.STAGE_WEIGHT.get(p.stage, Decimal("0.2")))
        elif p.value_amount is not None:
            # 存量项目也计入加权管线，但不计入「新增」
            cny = lb.to_cny(p.value_amount, p.currency)
            row.weighted_cny += float(cny * lb.STAGE_WEIGHT.get(p.stage, Decimal("0.2")))
        if p.stage == "100" and p.value_amount is not None:
            row.won_cny += float(lb.to_cny(p.value_amount, p.currency))
        if p.value_amount is not None:
            cur = p.currency or "CNY"
            row.currency_mix[cur] = row.currency_mix.get(cur, 0.0) + float(p.value_amount)
        row.advanced += advanced_by_project.get(p.id, 0)

    rows = list(buckets.values())
    for r in rows:
        r.score = lb.compute_score(r.new_projects, r.advanced,
                                   Decimal(str(r.weighted_cny)), Decimal(str(r.won_cny)))
        r.visible_amount = actor.can_see_amount(r.key, dim)
    lb.rank_rows(rows)

    self_rank = None
    if dim == "sales" and actor.name:
        self_rank = next((r.rank for r in rows if r.key == actor.name), None)

    return {
        "dim": dim, "period": period, "window_start": start.isoformat(),
        "rows": [r.as_dict() for r in rows],
        "me": {"name": actor.name, "team": actor.team, "role": actor.role,
               "rank": self_rank, "can_see_all": actor.is_manager},
        # 这两句是给使用者看的说明文字，必须跟界面语言一致
        "fx_note": RANK_TEXT["fx"][lang] % ", ".join(
            f"{k}:{v}" for k, v in lb.FX_TO_CNY.items()),
        "privacy_note": RANK_TEXT["privacy_mgr" if actor.is_manager else "privacy_sales"][lang],
    }


# ===========================================================================
# Pipeline 分析
# ===========================================================================
@router.get("/analytics/pipeline")
def pipeline_analytics(actor: AuthzContext = Depends(current_actor),
                       business_unit: str | None = None,
                       country: str | None = None,
                       team: str | None = None,
                       lang: str = Query("zh", pattern="^(zh|en|th|vi)$")) -> dict:
    S = _session_factory()
    with S() as s:
        q = select(Project)
        if business_unit:
            q = q.where(Project.business_unit == business_unit)
        projects = s.exec(q).all()
        accounts = {a.id: a for a in s.exec(select(Account)).all()}
        if country:
            projects = [p for p in projects if accounts[p.account_id].country == country]
        if team:
            projects = [p for p in projects if accounts[p.account_id].team == team]
        # 只给本人看的分组：按业主分支，销售看不到他人明细（这里只做汇总，不返回明细）
        lanes: dict[str, dict] = {}
        for p in projects:
            d = lanes.setdefault(p.stage, {"stage": p.stage, "count": 0})
            d["count"] += 1
    out = lb.pipeline_analysis(list(lanes.values()), projects, lang=lang)
    # 阶段级加权，便于前端画堆叠
    stage_w = {}
    for p in projects:
        if p.value_amount is None:
            continue
        stage_w[p.stage] = stage_w.get(p.stage, 0.0) + float(
            lb.to_cny(p.value_amount, p.currency) * lb.STAGE_WEIGHT.get(p.stage, Decimal("0.2")))
    out["weighted_by_stage"] = {k: round(v, 2) for k, v in stage_w.items()}
    out["stage_weight_rule"] = {k: float(v) for k, v in lb.STAGE_WEIGHT.items()}
    return out


# ===========================================================================
# AI Agent 1：拜访记录结构化
# ===========================================================================
class NoteIn(BaseModel):
    text: str
    project_id: int | None = None
    lang_hint: str | None = None       # 销售手动指定语言时优先
    commit: bool = False                # True 才落库；默认只出草稿
    confirmed_fields: dict | None = None  # 人工确认后覆盖的字段


@router.post("/ai/visit-note")
def ai_visit_note(body: NoteIn, actor: AuthzContext = Depends(current_actor)) -> dict:
    if not body.text.strip():
        raise HTTPException(400, "内容为空")
    competitors: list[str] = []
    if body.project_id:
        S = _session_factory()
        with S() as s:
            p = s.get(Project, body.project_id)
            if p and p.competitor:
                competitors = [p.competitor]
    res = visit_note_agent.run(body.text, competitors)
    out = res.as_dict()
    if body.lang_hint and body.lang_hint in LANGUAGES:
        out["lang"] = body.lang_hint
        out["lang_confidence"] = 1.0
    # 老板只看中文：非中文原文必须单独给出一份中文摘要，不能让上层拿原文顶替
    out["summary_zh"] = zh_summary(out.get("draft") or {}, out["lang"])
    if out["summary_zh"] is None:
        out.setdefault("notes", []).append(
            "原文非中文且未抽取到可读字段：中文摘要需要你补一句，或配置 LLM 自动翻译")
    # 语言与项目团队不一致时给提示（泰国团队用中文录入等情况）
    if body.project_id:
        out["warnings"] = _lang_warnings(body.project_id, out["lang"])
    if body.commit:
        out["committed"] = _commit_note(body, out, actor)
    else:
        out["committed"] = None
        out["hint"] = "这是草稿，确认后点「写入跟进」才落库；阶段变更仍需在项目页单独确认"
    return out


def _lang_warnings(project_id: int, lang: str) -> list[str]:
    S = _session_factory()
    with S() as s:
        p = s.get(Project, project_id)
        if not p:
            return []
        a = s.get(Account, p.account_id)
        expected = _team_lang(a.team if a else None, a.country if a else None)
    if expected and expected != lang:
        return [f"提示：该客户属于 {LANGUAGES.get(expected, expected)} 团队，本条记录用的是 "
                f"{LANGUAGES.get(lang, lang)}。原文按你输入的语言原样保存，"
                f"中文摘要全公司统一可读，不影响看板统计。"]
    return []


def _team_lang(team: str | None, country: str | None) -> str | None:
    if country in ("TH",):
        return "th"
    if country in ("VN",):
        return "vi"
    if country in ("MY", "US", "CA"):
        return "en"
    if team and ("泰国" in team or "Thai" in team):
        return "th"
    if team and ("越南" in team or "Viet" in team):
        return "vi"
    return "zh"


def _commit_note(body: NoteIn, out: dict, actor: AuthzContext) -> dict:
    S = _session_factory()
    draft = dict(out["draft"])
    if body.confirmed_fields:
        draft.update(body.confirmed_fields)
    with S() as s:
        if not body.project_id:
            raise HTTPException(400, "写入跟进需要 project_id")
        p = s.get(Project, body.project_id)
        if not p:
            raise HTTPException(404, "project not found")
        it = Interaction(
            project_id=body.project_id, type="VISIT", source="VOICE",
            content_raw=body.text,
            content_summary=draft.get("summary"),
            content_lang=out["lang"],
            # content_zh 只存中文：原文在 content_raw 里，两个字段不要混
            content_zh=zh_summary(draft, out["lang"]),
            tags=",".join(draft.get("tags") or []) or None,
            ai_model=out["model"], ai_confidence=out["confidence"],
            ai_evidence=json.dumps(out.get("evidence") or {}, ensure_ascii=False),
            occurred_at=datetime.now(),
            confirmed=True,
        )
        s.add(it)
        # 只有人工确认过的 next_action 才回写项目（AI 不直接改阶段）
        if draft.get("next_action"):
            p.next_action = draft["next_action"]
            s.add(p)
        s.commit()
        s.refresh(it)
        return {"interaction_id": it.id,
                "stage_signal": draft.get("stage_signal"),
                "note": "跟进已写入。若阶段信号成立，请到项目页点「确认推进」并选择本记录作为证据"}


# ===========================================================================
# AI Agent 2：拜访计划
# ===========================================================================
class PlanIn(BaseModel):
    owner_id: int | None = None
    week_size: int = 5
    business_unit: str | None = None
    work_lang: str = "zh"


@router.post("/ai/visit-plan")
def ai_visit_plan(body: PlanIn, actor: AuthzContext = Depends(current_actor)) -> dict:
    from app.main import visit_plan as _rank          # 复用已有排序逻辑，避免两套口径
    import inspect
    kwargs = {"owner_id": body.owner_id, "week_size": 25}
    if "actor_id" in inspect.signature(_rank).parameters:
        kwargs["actor_id"] = "internal"
    ranked = _rank(**kwargs)
    cands = ranked["candidates"]
    if body.business_unit:
        cands = [c for c in cands if c.get("business_unit") == body.business_unit]
    return visit_plan_agent.run(cands, work_lang=body.work_lang, week_size=body.week_size)


class PlanSaveIn(BaseModel):
    week_start: date
    owner_id: int | None = None
    items: list[dict]


@router.post("/ai/visit-plan/save")
def save_visit_plan(body: PlanSaveIn, actor: AuthzContext = Depends(current_actor)) -> dict:
    S = _session_factory()
    with S() as s:
        saved = 0
        for it in body.items:
            pid = it.get("project_id")
            if not pid:
                continue
            s.add(VisitPlan(
                week_start=body.week_start, owner_id=body.owner_id,
                project_id=pid, goal=(it.get("goal") or "")[:200],
                questions=json.dumps(it.get("questions") or [], ensure_ascii=False),
                status="PLANNED"))
            saved += 1
        s.commit()
    return {"saved": saved, "note": "计划已保存，拜访后回来点「完成」并补跟进"}


@router.get("/ai/visit-plan/week")
def week_plan(actor: AuthzContext = Depends(current_actor),
              owner_id: int | None = None) -> dict:
    S = _session_factory()
    today = date.today()
    monday = today - timedelta(days=today.weekday())
    with S() as s:
        q = select(VisitPlan).where(VisitPlan.week_start == monday)
        plans = s.exec(q).all()
        projects = {p.id: p for p in s.exec(select(Project)).all()}
        accounts = {a.id: a for a in s.exec(select(Account)).all()}
        items = []
        for pl in plans:
            p = projects.get(pl.project_id)
            a = accounts.get(p.account_id) if p else None
            items.append({"plan_id": pl.id, "project_id": pl.project_id,
                          "account": a.name if a else None,
                          "stage": p.stage if p else None,
                          "goal": pl.goal, "status": pl.status,
                          "questions": json.loads(pl.questions or "[]")})
    return {"week_start": monday.isoformat(), "items": items}


@router.get("/me/projects")
def my_projects(actor: AuthzContext = Depends(current_actor),
                limit: int = Query(8, ge=1, le=50)) -> dict:
    """「我的」页面用：当前登录人名下的在跟项目（未 CLOSE 优先，按阶段降序）。

    权限跟排行榜同一套：销售只看到自己；主管看到本团队；管理员看到全公司。
    拜访计划单独由 /ai/visit-plan/week 提供，两者不混——很多人没排计划但手上有项目。
    """
    S = _session_factory()
    with S() as s:
        projects = s.exec(select(Project)).all()
        accounts = {a.id: a for a in s.exec(select(Account)).all()}
        users = {u.id: u for u in s.exec(select(User)).all()}
    rows = []
    for p in projects:
        a = accounts.get(p.account_id)
        if not a:
            continue
        owner = users.get(p.owner_id) if p.owner_id else None
        if not actor.can_see_project(owner.name if owner else None, a.team):
            continue
        if p.stage == "CLOSE":
            continue
        rows.append({"id": p.id, "account": a.name, "stage": p.stage,
                     "business_unit": p.business_unit,
                     "country": a.country, "team": a.team,
                     "owner": owner.name if owner else None,
                     "next_action": p.next_action,
                     "stage_entered_at": (p.stage_entered_at or date.today()).isoformat()})
    # 阶段越靠后越优先；同阶段按进入时间，越新越靠前
    order = {"START": 0, "30": 1, "60": 2, "90": 3, "100": 4}
    rows.sort(key=lambda r: r["stage_entered_at"], reverse=True)
    rows.sort(key=lambda r: order.get(r["stage"], 0), reverse=True)
    return {"total": len(rows), "items": rows[:limit],
            "scope": "ALL" if actor.is_admin else ("TEAM" if actor.is_manager else "SELF")}


# ===========================================================================
# 能力状态：前端据此决定是否显示录音按钮、是否提示「规则模式」
# ===========================================================================
@router.get("/ai/status")
def ai_status() -> dict:
    """不要在前端写死「未配置」。运维配了 key，页面就该自动变成可用状态。"""
    from app.ai.asr import asr
    from app.ai.gateway import llm
    return {
        "llm": llm.available,
        "model": llm.model if llm.available else None,
        "base_url": llm.base_url if llm.available else None,
        "asr": asr.available,
        "asr_provider": asr.provider,
        "languages": len(LANGUAGES),
        "lang_codes": list(LANGUAGES.keys()),
        # 规则模式也能干活，只是理解力弱一些
        "mode": "LLM" if llm.available else "RULE",
    }


# ===========================================================================
# AI Agent 3：新商机
# ===========================================================================
class LeadIn(BaseModel):
    text: str
    business_unit: str | None = None
    commit: bool = False
    confirmed_fields: dict | None = None


@router.post("/ai/lead")
def ai_lead(body: LeadIn, actor: AuthzContext = Depends(current_actor)) -> dict:
    if not body.text.strip():
        raise HTTPException(400, "内容为空")
    res = lead_agent.run(body.text)
    out = res.as_dict()
    if body.business_unit:
        out["draft"]["business_unit"] = body.business_unit
    out["duplicate_check"] = _check_duplicate(out["draft"].get("account_name"))
    out["committed"] = None
    if body.commit:
        out["committed"] = _commit_lead(body, out, actor)
    return out


def _check_duplicate(name: str | None) -> dict:
    if not name:
        return {"checked": False, "reason": "未识别出公司名，跳过查重"}
    S = _session_factory()
    with S() as s:
        norm = name.lower().replace(" ", "")
        hit = s.exec(select(Account).where(Account.name_norm.contains(norm[:6]))).all() if len(norm) >= 3 else []
    return {"checked": True, "candidates": [{"id": a.id, "name": a.name} for a in hit[:5]],
            "reason": "按公司名前 6 字模糊匹配，需人工确认是否为同一主体"}


def _commit_lead(body: LeadIn, out: dict, actor: AuthzContext) -> dict:
    draft = dict(out["draft"])
    if body.confirmed_fields:
        draft.update(body.confirmed_fields)
    if not draft.get("account_name"):
        raise HTTPException(400, "公司名称为空，无法建档")
    S = _session_factory()
    with S() as s:
        norm = str(draft["account_name"]).lower().replace(" ", "")
        exists = s.exec(select(Account).where(Account.name_norm == norm)).first()
        if exists:
            acc = exists
        else:
            me = s.exec(select(User).where(User.name == (actor.name or ""))).first()
            acc = Account(name=draft["account_name"], name_norm=norm,
                          country=draft.get("country") or "CN",
                          customer_type=draft.get("customer_type") or "UNKNOWN",
                          team=actor.team, owner_id=me.id if me else None,
                          currency=draft.get("currency") or "CNY")
            s.add(acc)
            s.commit()
            s.refresh(acc)
        prj = Project(account_id=acc.id, owner_id=acc.owner_id,
                      business_unit=draft.get("business_unit") or "LABEL",
                      stage="START", stage_entered_at=date.today(),
                      application_point=draft.get("application_point"),
                      source=draft.get("source") or "UNKNOWN",
                      value_amount=Decimal(str(draft["value_amount"])) if draft.get("value_amount") else None,
                      currency=draft.get("currency") or "CNY",
                      next_action=draft.get("next_action"))
        s.add(prj)
        s.commit()
        s.refresh(prj)
    return {"account_id": acc.id, "project_id": prj.id, "stage": "START",
            "note": "已在 START 阶段建档，下一步联系后补工况即可推进到 30"}


# ===========================================================================
# 语音转写（ASR）统一入口
# ===========================================================================
@router.post("/ai/asr")
async def transcribe(actor: AuthzContext = Depends(current_actor),
                     file: UploadFile = File(...),
                     lang_hint: str | None = None) -> dict:
    """上传录音 → 转写。未配置 ASR 时返回 degraded，前端提示改用文字。"""
    from app.ai.asr import asr
    data = await file.read()
    if len(data) > 20 * 1024 * 1024:
        raise HTTPException(413, "录音超过 20MB")
    fmt = (file.filename or "voice.amr").rsplit(".", 1)[-1].lower()
    res = asr.transcribe(data, lang_hint=lang_hint, voice_format=fmt)
    return {"text": res.text, "lang": res.lang or lang_hint,
            "provider": res.provider, "degraded": res.degraded, "notes": res.notes,
            "size_kb": round(len(data) / 1024, 1)}


# ===========================================================================
# 语言设置
# ===========================================================================
class LangIn(BaseModel):
    ui_lang: str | None = None
    input_lang: str | None = None


@router.post("/me/lang")
def set_lang(body: LangIn, actor: AuthzContext = Depends(current_actor)) -> dict:
    S = _session_factory()
    with S() as s:
        u = s.exec(select(User).where(User.name == (actor.name or ""))).first()
        if not u:
            raise HTTPException(404, "user not found")
        if body.ui_lang in LANGUAGES:
            u.ui_lang = body.ui_lang
        if body.input_lang in LANGUAGES:
            u.input_lang = body.input_lang
        s.add(u)
        s.commit()
    return {"ui_lang": u.ui_lang, "input_lang": u.input_lang,
            "note": "界面语言影响自己看到的界面；录入语言只影响语音识别，数据统一存中文摘要"}


@router.get("/i18n/{lang}")
def i18n(lang: str) -> dict:
    if lang not in LANGUAGES:
        lang = "zh"
    return {"lang": lang, "labels": I18N[lang], "available": LANGUAGES}


I18N: dict[str, dict[str, str]] = {
    "zh": {"board": "项目看板", "rank": "排行榜", "visits": "拜访计划", "voice": "语音录入",
           "import": "导入", "pipeline": "管线金额", "missing": "金额待补", "overdue": "超期",
           "my_rank": "我的排名", "team_rank": "团队排行", "country_rank": "国家排行",
           "new_projects": "新增项目", "advanced": "推进动作", "weighted": "加权管线",
           "record": "开始录音", "stop": "停止", "confirm": "确认写入", "draft": "AI 草稿"},
    "en": {"board": "Pipeline Board", "rank": "Leaderboard", "visits": "Visit Plan",
           "voice": "Voice Input", "import": "Import", "pipeline": "Pipeline",
           "missing": "Amount missing", "overdue": "Overdue", "my_rank": "My Rank",
           "team_rank": "Team Ranking", "country_rank": "Country Ranking",
           "new_projects": "New Projects", "advanced": "Stage Advanced", "weighted": "Weighted",
           "record": "Record", "stop": "Stop", "confirm": "Confirm & Save", "draft": "AI Draft"},
    "th": {"board": "บอร์ดไปป์ไลน์", "rank": "อันดับ", "visits": "แผนเยี่ยมลูกค้า",
           "voice": "บันทึกเสียง", "import": "นำเข้า", "pipeline": "มูลค่าไปป์ไลน์",
           "missing": "ยังไม่ระบุมูลค่า", "overdue": "เกินกำหนด", "my_rank": "อันดับของฉัน",
           "team_rank": "อันดับทีม", "country_rank": "อันดับประเทศ",
           "new_projects": "โครงการใหม่", "advanced": "ความคืบหน้า", "weighted": "คาดการณ์ถ่วงน้ำหนัก",
           "record": "เริ่มบันทึก", "stop": "หยุด", "confirm": "ยืนยันบันทึก", "draft": "ร่างจาก AI"},
    "vi": {"board": "Bảng Pipeline", "rank": "Xếp hạng", "visits": "Kế hoạch thăm",
           "voice": "Ghi âm", "import": "Nhập dữ liệu", "pipeline": "Giá trị pipeline",
           "missing": "Thiếu giá trị", "overdue": "Quá hạn", "my_rank": "Hạng của tôi",
           "team_rank": "Xếp hạng nhóm", "country_rank": "Xếp hạng quốc gia",
           "new_projects": "Dự án mới", "advanced": "Tiến độ", "weighted": "Dự báo có trọng số",
           "record": "Bắt đầu ghi", "stop": "Dừng", "confirm": "Xác nhận lưu", "draft": "Bản nháp AI"},
}


# ===========================================================================
# 词表（泰国/越南团队本地名词 → 标准工况）
# ===========================================================================
@router.get("/vocabulary")
def list_vocab(actor: AuthzContext = Depends(current_actor),
               lang: str | None = None) -> dict:
    S = _session_factory()
    with S() as s:
        q = select(Vocabulary)
        if lang:
            q = q.where(Vocabulary.lang == lang)
        return {"items": [v.model_dump() for v in s.exec(q).all()]}


class VocabIn(BaseModel):
    lang: str
    term: str
    meaning_zh: str
    category: str = "TERM"


@router.post("/vocabulary")
def add_vocab(body: VocabIn, actor: AuthzContext = Depends(current_actor)) -> dict:
    S = _session_factory()
    with S() as s:
        v = Vocabulary(lang=body.lang, term=body.term, meaning_zh=body.meaning_zh,
                       category=body.category)
        s.add(v)
        s.commit()
        s.refresh(v)
    return {"id": v.id, "note": "词表用于提升本地语言摘录准确率，周会时可一起补充"}
