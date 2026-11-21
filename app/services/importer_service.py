# -*- coding: utf-8 -*-
"""导入落库：把 ParsedProject 变成 Account / Contact / Project / Interaction。

设计要点（数据会持续上传，所以每个判断都要能重跑）：
1. **幂等**：项目以 external_ref（文件指纹+行号+客户归一化名）为唯一键，
   同一份文件重复上传不会多出项目；内容变了的算"更新"，没变的算"跳过"。
2. **增量**：客户按 name_norm 匹配，有就挂靠、没有才新建，不会把老客户拆成两份。
3. **只升不降**：导入进来的阶段若比库里现有阶段靠前（更落后），不覆盖——
   库里已经推进到 90，不能被一张旧表打回 30，只记录冲突待人工看。
4. **观察编码**：顺手把 products 里的编码记进 SKUObservation，产品库没收录的自动进待补清单。
5. **不删数据**：任何情况下都不物理删除，未导入的行只写进批次台账。
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

from sqlmodel import Session, select

from app.domain.models import (
    Account, Contact, ImportBatch, Interaction, Project, SKUObservation, User, utcnow,
)
from app.importer.parser import ParsedProject

STAGE_ORDER = ["START", "30", "60", "90", "100", "CLOSE"]

# 编码归一化：去掉括号备注、中文后缀、全角符号，只留字母数字和连字符
_SKU_CLEAN = re.compile(r"[^A-Z0-9\-\.]")
# "E-3635等" "E-3635(P02)" 这类噪声里提取主编码
_SKU_MAIN = re.compile(r"^([A-Z]{1,4}[\-]?\d{2,}[A-Z0-9\-\.]*)")


def norm_sku(raw: str) -> str | None:
    """把销售写在项目里的各种写法归一成一个可比对的编码。

    'e-3635等' → 'E-3635'
    'E-3635(P02)' → 'E-3635'
    'XF-603FR' → 'XF-603FR'
    'V400透明' → 'V400'
    """
    if not raw:
        return None
    s = str(raw).strip().upper().replace("，", ",").replace("、", ",")
    s = s.split(",")[0].strip()
    s = re.sub(r"[（(].*?[)）]", "", s)          # 去括号内容
    s = re.sub(r"[\u4e00-\u9fa5].*$", "", s)     # 去中文后缀（等/透明/…）
    s = s.replace(" ", "")
    if not s:
        return None
    m = _SKU_MAIN.match(s)
    if m:
        s = m.group(1)
    s = _SKU_CLEAN.sub("", s).strip("-.")
    return s or None


def file_sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def _dec(v) -> Decimal | None:
    if v in (None, ""):
        return None
    try:
        return Decimal(str(v))
    except Exception:
        return None


@dataclass
class CommitResult:
    batch_id: int | None = None
    status: str = "COMMITTED"
    accounts_new: int = 0
    accounts_matched: int = 0
    accounts_reused_in_batch: int = 0
    projects_new: int = 0
    projects_updated: int = 0
    projects_skipped: int = 0
    interactions_new: int = 0
    stage_conflicts: list[dict] = field(default_factory=list)
    unknown_skus: list[dict] = field(default_factory=list)
    review_rows: list[dict] = field(default_factory=list)
    message: str = ""

    def as_dict(self) -> dict:
        d = self.__dict__.copy()
        d["stage_conflicts"] = self.stage_conflicts[:20]
        d["review_rows"] = self.review_rows[:40]
        return d


def commit_import(
    session: Session,
    projects: list[ParsedProject],
    decisions: list,
    *,
    batch: ImportBatch | None = None,
    actor: str | None = None,
    dry_run: bool = False,
) -> CommitResult:
    """把解析结果写进库。dry_run=True 时只算差异、不提交（用于预览）。"""
    res = CommitResult()
    users = {u.name: u for u in session.exec(select(User)).all()} if True else {}
    # 该文件内已建/已匹配的客户，避免同一文件同名多行反复查库
    batch_accounts: dict[str, Account] = {}
    dec_by_row = {(d.source_file, d.row_no): d for d in decisions}
    batch_sku: dict[str, dict] = {}

    for p in projects:
        d = dec_by_row.get((p.source_file, p.row_no))
        disp = d.disposition if d else "import"
        if disp == "reject":
            res.projects_skipped += 1
            continue
        if disp == "review":
            # 公司名过短的仍入库（不能丢线索），但记进待确认清单
            res.review_rows.append({"行": p.row_no, "客户": p.customer_name,
                                    "原因": d.reason if d else ""})

        # ── 客户：先看本批次缓存，再查库，最后新建
        acc = batch_accounts.get(p.customer_name_norm)
        if acc is not None:
            res.accounts_reused_in_batch += 1
        else:
            acc = session.exec(
                select(Account).where(Account.name_norm == p.customer_name_norm)).first()
            if acc:
                res.accounts_matched += 1
            else:
                acc = Account(
                    name=p.customer_name,
                    name_norm=p.customer_name_norm,
                    customer_type=p.customer_type or "UNKNOWN",
                    country=p.country or "CN",
                    region_raw=p.region_raw or None,
                    region_bucket=p.region_bucket or None,
                    owner_id=(users.get(p.owner).id if users.get(p.owner) else None),
                    currency=_guess_currency(p.country),
                )
                session.add(acc)
                session.flush()          # 取到 id
                res.accounts_new += 1
            batch_accounts[p.customer_name_norm] = acc

        # ── 主联系人（同一客户同一姓名不重复建）
        if p.contact_name:
            cname = p.contact_name.strip()
            exists = session.exec(select(Contact).where(
                Contact.account_id == acc.id, Contact.name == cname)).first()
            if not exists:
                session.add(Contact(account_id=acc.id, name=cname, is_primary=True))

        # ── 项目匹配：业务键优先（客户+应用点），行号只作后备
        #    不能用"文件名+行号"当唯一键：销售每次导出表行序都会变，
        #    那样每次上传都会把老项目当新项目插一遍（同一客户同一应用点重复三条）。
        ref = f"{p.source_file}#{p.row_no}#{p.customer_name_norm[:24]}"
        products = ",".join(dict.fromkeys(x for x in (p.products or []) if x)) or None
        app_norm = (p.application_point or "").strip().lower()
        proj = None
        if app_norm:
            # 同客户 + 同应用点视为同一个项目（2B 里"一个客户多个应用点"是常态，
            # 所以应用点是项目级唯一性的核心维度）
            cands = session.exec(select(Project).where(Project.account_id == acc.id)).all()
            for cp in cands:
                if (cp.application_point or "").strip().lower() == app_norm:
                    proj = cp
                    break
        if proj is None:
            # 应用点为空的再退回 external_ref（老数据兼容）
            proj = session.exec(select(Project).where(Project.external_ref == ref)).first()
        # 编码观察（不依赖产品库是否收录）
        for raw in (p.products or []):
            sk = norm_sku(raw)
            if not sk:
                continue
            item = batch_sku.setdefault(sk, {"sku": sk, "raw": str(raw), "count": 0})
            item["count"] += 1

        if proj is None:
            proj = Project(
                account_id=acc.id,
                owner_id=(users.get(p.owner).id if users.get(p.owner) else None),
                business_unit=_guess_bu(products),
                stage=p.stage or "START",
                stage_entered_at=date.today(),
                application_point=p.application_point,
                competitor=p.competitor,
                products=products,
                recommend_reason=p.recommend_reason,
                source=p.source or "UNKNOWN",
                annual_volume=p.annual_volume,
                currency=_guess_currency(p.country),
                next_action=None,
                value_amount=_dec(p.potential_amount),
                value_basis="客户自述" if p.potential_amount else None,
                value_confidence="LOW" if p.potential_amount else None,
                external_ref=ref,
            )
            session.add(proj)
            session.flush()
            res.projects_new += 1
        else:
            # 已存在：只补空字段 + 阶段只升不降
            proj.external_ref = proj.external_ref or ref
            changed = False
            if not proj.application_point and p.application_point:
                proj.application_point = p.application_point
                changed = True
            if not proj.products and products:
                proj.products = products
                changed = True
            if not proj.competitor and p.competitor:
                proj.competitor = p.competitor
                changed = True
            if proj.value_amount is None and p.potential_amount:
                proj.value_amount = _dec(p.potential_amount)
                proj.value_basis = "客户自述"
                changed = True
            old = STAGE_ORDER.index(proj.stage) if proj.stage in STAGE_ORDER else 0
            new = STAGE_ORDER.index(p.stage) if p.stage in STAGE_ORDER else 0
            if new > old:
                proj.stage = p.stage
                proj.stage_entered_at = date.today()
                changed = True
            elif new < old:
                res.stage_conflicts.append({
                    "项目": f"{acc.name} / {proj.application_point or ''}"[:40],
                    "库内": proj.stage, "表内": p.stage,
                    "处理": "保留库内（导入不降级）",
                })
            if changed:
                res.projects_updated += 1
            else:
                res.projects_skipped += 1
            session.add(proj)

        # ── 跟进记录：同一项目同一条内容只入一次
        for it in (p.interactions or []):
            content = (it.get("content") or "").strip()
            if not content:
                continue
            dup = session.exec(select(Interaction).where(
                Interaction.project_id == proj.id,
                Interaction.content_raw == content[:2000])).first()
            if dup:
                continue
            session.add(Interaction(
                project_id=proj.id,
                type="NOTE",
                source="EXCEL_IMPORT",
                content_raw=content[:2000],
                tags=",".join(it.get("tags") or []) or None,
                occurred_at=None,      # 原表无日期，UI 显示「无日期（导入）」
                confirmed=False,
            ))
            res.interactions_new += 1

    # ── 编码观察落库
    for sk, item in batch_sku.items():
        obs = session.exec(select(SKUObservation).where(SKUObservation.sku == sk)).first()
        if obs:
            obs.seen_count = (obs.seen_count or 0) + item["count"]
            obs.last_seen_at = utcnow()
            session.add(obs)
        else:
            session.add(SKUObservation(
                sku=sk, observed_raw=item["raw"][:80], seen_count=item["count"],
                business_unit=_guess_bu(sk), status="UNKNOWN",
            ))

    unk = _unknown_skus(session)
    res.unknown_skus = unk

    if batch is not None:
        batch.status = "DRY_RUN" if dry_run else "COMMITTED"
        batch.actor = actor
        batch.rows_total = len(projects)
        batch.accounts_new = res.accounts_new
        batch.accounts_matched = res.accounts_matched
        batch.projects_new = res.projects_new
        batch.projects_updated = res.projects_updated
        batch.projects_skipped = res.projects_skipped
        batch.interactions_new = res.interactions_new
        batch.unknown_skus = json.dumps(unk[:50], ensure_ascii=False)
        session.add(batch)
        session.flush()
        res.batch_id = batch.id

    if dry_run:
        session.rollback()
        res.status = "DRY_RUN"
        res.message = "预览模式：未写入数据库"
    else:
        session.commit()
        res.status = "COMMITTED"
        res.message = (f"新增客户 {res.accounts_new}、项目 {res.projects_new}，"
                       f"更新 {res.projects_updated}，跟进 {res.interactions_new} 条")
    return res


def _unknown_skus(session: Session) -> list[dict]:
    """产品库里没有、但项目里在用的编码，按使用次数排序。"""
    from app.domain.models import Product
    curated = {p.sku.upper() for p in session.exec(select(Product)).all()}
    obs = session.exec(select(SKUObservation).order_by(SKUObservation.seen_count.desc())).all()
    return [{"sku": o.sku, "count": o.seen_count, "raw": o.observed_raw,
             "status": o.status, "business_unit": o.business_unit,
             "suggest": _suggest(o.sku, curated)}
            for o in obs if o.sku not in curated and o.status != "COMPETITOR"]


def _suggest(sku: str, curated: set[str]) -> str | None:
    """给个模糊建议：L90 → HP-L90，E-8531 → E-8531G。"""
    cands = [c for c in curated if sku in c or c in sku]
    if not cands:
        return None
    # 前缀更长的优先
    cands.sort(key=lambda c: (-len(set(c) & set(sku)), len(c)))
    return cands[0]


def _guess_bu(products: str | None) -> str:
    """设备编码是字母开头+数字的型号（S2000/AC9/LX505），标签是 E-/XF-/HP- 前缀。
    拿不准时按 LABEL，因为历史项目 100% 是标签业务。"""
    if not products:
        return "LABEL"
    p = products.upper()
    if re.search(r"\b(AC\d|S\d{4}|LX\d|FL\d|FJ\d|FE\d|LC6|DRS)", p):
        return "UV_SYSTEM"
    return "LABEL"


def _guess_currency(country: str | None) -> str:
    return {"TH": "THB", "VN": "VND", "MY": "MYR", "US": "USD", "CA": "CAD"}.get(
        (country or "CN").upper(), "CNY")


# ---------------------------------------------------------------- 预览暂存
# 「预览 → 确认入库」必须用同一份解析结果。若确认时重新上传重解析，
# 两次之间库已变化（客户建了、项目插了），预览说新增 3 个、实际只进 1 个，数字永远对不上。
# 暂存放进程内存：单机部署够用；过期 10 分钟自动失效，且取用后立即删除（一次性）。
STAGING: dict[str, dict] = {}
_STAGING_TTL = 600
_TOKEN_LOCK = threading.Lock()


def stage_upload(projects: list, decisions: list, actor: str | None,
                 meta: tuple[str, str] = ("", "")) -> str:
    token = uuid.uuid4().hex[:16]
    with _TOKEN_LOCK:
        # 顺手清理过期项，避免长期运行内存膨胀
        now = time.time()
        for k in [k for k, v in STAGING.items() if now - v["at"] > _STAGING_TTL]:
            STAGING.pop(k, None)
        STAGING[token] = {"projs": projects, "decisions": decisions,
                          "actor": actor, "at": now, "meta": meta}
    return token


def take_upload(token: str, actor: str | None) -> tuple[list, list, tuple[str, str]] | None:
    """取出并销毁暂存。返回 (projects, decisions, (sha, filename))。"""
    with _TOKEN_LOCK:
        item = STAGING.pop(token, None)
    if not item:
        return None
    if time.time() - item["at"] > _STAGING_TTL:
        return None
    if item["actor"] and actor and item["actor"] != actor:
        return None                      # 不允许把别人的预览提交入库
    return item["projs"], item["decisions"], item.get("meta", ("", ""))
