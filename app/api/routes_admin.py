# -*- coding: utf-8 -*-
"""主数据维护入口：产品库 / 竞品库 / 价格 的批量上传、改动预览、提交、导出。

为什么不做「直接导入」而先预览：
    价格是最容易出错的一列，一个错位的小数点会顺着报价单流到客户手里。
    所以流程固定为 上传 → 预览差异（新增/改价/停用/无主键行）→ 人工确认 → 提交。

三条硬规则：
1. 唯一键：产品 = sku，竞品 = brand+model。同一键重复上传就是更新，不会产生重复行。
2. 改价必须留痕：写 product_price_log，报价才能回溯「当时按哪版价格报的」。
3. 不删行：下架的型号标 DISCONTINUED，不物理删除，否则历史报价单会指向空。
"""
from __future__ import annotations

import hashlib
import io
import json
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import Response, StreamingResponse
from sqlmodel import Session, select

from app.auth import require_login_write
from app.domain.models import CompetitorProduct, ImportBatch, Product, ProductPriceLog

router = APIRouter(prefix="/api/admin/masterdata", tags=["masterdata"])

TEMPLATE = Path("data/ETIA-选品库竞品库-导入模板.xlsx")
ALT_TEMPLATE = Path("data/ETIA-选品库-产品主数据.xlsx")

# Excel 表头 → 字段。别名是为了兼容产品经理历史上用过的几种写法，不是无限兜底。
# 只映射 Product 模型真实存在的列 —— 映射到不存在的列会让 setattr 直接抛 ValueError。
PRODUCT_MAP = {
    "sku": ["产品编码", "sku", "SKU", "型号"],
    "name": ["产品名称", "品名", "name"],
    "brand": ["品牌", "brand"],
    "business_unit": ["业务线", "business_unit"],
    "category": ["品类", "category"],
    "spec": ["规格/参数", "规格", "spec"],
    "features": ["性能/特性", "特性", "features"],
    "tags": ["工况标签", "tags"],
    "sample_days": ["送样周期(天)", "送样周期"],
    "price_note": ["价格带", "price_note"],
    "list_price": ["单价", "LIST PRICE", "list_price", "价格"],
    "price_currency": ["币种", "currency"],
    "match_note": ["对位说明", "match_note"],
}
TEXT_FIELDS = ("name", "brand", "business_unit", "category", "spec", "features",
               "tags", "price_note", "match_note")
COMP_MAP = {
    "brand": ["竞品品牌", "brand"],
    "model": ["竞品型号", "model"],
    "country": ["国家", "country"],
    "our_sku": ["我方对应型号", "our_sku", "我方型号"],
    "advantage": ["对手强项", "advantage"],
    "weakness": ["对手弱点", "weakness"],
    "talk_point": ["切入话术", "talk_point"],
    "note": ["备注", "note"],
}


def _pick(row: dict, aliases: list[str]) -> str:
    for a in aliases:
        v = row.get(a)
        if v not in (None, ""):
            return str(v).strip()
    return ""


def _dec(text: str) -> Decimal | None:
    if not text:
        return None
    cleaned = str(text).replace("¥", "").replace(",", "").replace("元", "").strip()
    try:
        return Decimal(cleaned)
    except (InvalidOperation, ValueError):
        return None


def _sheets(content: bytes) -> dict[str, list[dict]]:
    from openpyxl import load_workbook
    try:
        wb = load_workbook(io.BytesIO(content), data_only=True)
    except Exception as e:                                     # noqa: BLE001
        raise HTTPException(400, f"读不了这个文件（需要 .xlsx）：{e}")
    out: dict[str, list[dict]] = {}
    for name in ("我方产品", "竞品映射", "价格调整"):
        if name not in wb.sheetnames:
            continue
        ws = wb[name]
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            out[name] = []
            continue
        header = [str(h).strip() if h is not None else "" for h in rows[0]]
        parsed = []
        for r in rows[1:]:
            if all(v is None or str(v).strip() == "" for v in r):
                continue
            parsed.append({header[i]: ("" if v is None else str(v).strip())
                           for i, v in enumerate(r) if i < len(header) and header[i]})
        out[name] = parsed
    return out


def _diff(engine, sheets: dict[str, list[dict]]) -> dict:
    """只读比对：返回每个 sheet 的新增/更新/无主键，以及价格字段的逐条变化。"""
    changes: list[dict] = []
    counts = {"products_new": 0, "products_update": 0, "products_no_key": 0,
              "competitors_new": 0, "competitors_update": 0, "competitors_no_key": 0,
              "prices_changed": 0}
    with Session(engine) as s:
        existing = {p.sku: p for p in s.exec(select(Product)).all()}
        comps = {(c.brand, c.model): c for c in s.exec(select(CompetitorProduct)).all()}

        for row in sheets.get("我方产品", []):
            sku = _pick(row, PRODUCT_MAP["sku"]).upper()
            if not sku:
                counts["products_no_key"] += 1
                continue
            cur = existing.get(sku)
            if cur is None:
                counts["products_new"] += 1
                changes.append({"sheet": "我方产品", "key": sku, "field": "整行", "old": "—", "new": "新增"})
                continue
            counts["products_update"] += 1
            price_txt = _pick(row, PRODUCT_MAP["list_price"])
            if price_txt:
                new_price = _dec(price_txt)
                cur_price = Decimal(cur.list_price) if cur.list_price is not None else None
                if new_price is not None and new_price != cur_price:
                    counts["prices_changed"] += 1
                    changes.append({"sheet": "我方产品", "key": sku, "field": "单价",
                                    "old": "—" if cur_price is None else str(cur_price),
                                    "new": str(new_price)})
            for f, label in (("name", "产品名称"), ("spec", "规格")):
                nv = _pick(row, PRODUCT_MAP[f])
                if nv and nv != (getattr(cur, f) or ""):
                    changes.append({"sheet": "我方产品", "key": sku, "field": label,
                                    "old": getattr(cur, f) or "—", "new": nv})

        for row in sheets.get("竞品映射", []):
            brand = _pick(row, COMP_MAP["brand"])
            model = _pick(row, COMP_MAP["model"])
            if not brand and not model:
                counts["competitors_no_key"] += 1
                continue
            if brand.startswith("示例"):
                continue
            if (brand, model) in comps:
                counts["competitors_update"] += 1
            else:
                counts["competitors_new"] += 1
                changes.append({"sheet": "竞品映射", "key": f"{brand}/{model}", "field": "整行",
                                "old": "—", "new": "新增"})

        # 价格调整 sheet：只要 sku + 单价，专门给「只改价」的月度更新用
        for row in sheets.get("价格调整", []):
            sku = _pick(row, PRODUCT_MAP["sku"]).upper()
            price_txt = _pick(row, PRODUCT_MAP["list_price"])
            if not sku or not price_txt:
                counts["products_no_key"] += 1
                continue
            new_price = _dec(price_txt)
            cur = existing.get(sku)
            if cur is None:
                counts["products_no_key"] += 1
                changes.append({"sheet": "价格调整", "key": sku, "field": "单价",
                                "old": "产品库无此编码", "new": str(new_price)})
                continue
            cur_price = Decimal(cur.list_price) if cur.list_price is not None else None
            if new_price is not None and new_price != cur_price:
                counts["prices_changed"] += 1
                changes.append({"sheet": "价格调整", "key": sku, "field": "单价",
                                "old": "—" if cur_price is None else str(cur_price),
                                "new": str(new_price)})
    return {"counts": counts, "changes": changes[:200], "changes_total": len(changes)}


def _apply(engine, sheets: dict[str, list[dict]], *, filename: str, sha: str,
           actor: str) -> dict:
    prices = 0
    products = 0
    competitors = 0
    # 全部写在一个 session 里：跨 session 复用 batch 对象会触发
    # "Object already attached to session" —— 教训写在这里，别再拆成两层。
    with Session(engine) as s:
        batch = ImportBatch(filename=filename, sha256=sha, actor=actor, status="COMMITTED",
                            kind="MASTERDATA")
        s.add(batch)
        s.flush()                     # 拿到 batch.id，但先不提交

        for row in sheets.get("我方产品", []):
            sku = _pick(row, PRODUCT_MAP["sku"]).upper()
            if not sku:
                continue
            p = s.exec(select(Product).where(Product.sku == sku)).first()
            is_new = p is None
            if is_new:
                p = Product(sku=sku)
            new_price_txt = _pick(row, PRODUCT_MAP["list_price"])
            if new_price_txt:
                np = _dec(new_price_txt)
                # 新 SKU 首次给价不算「改价」，不进价格日志：日志只记已有价的变动，
                # 否则价格变更表会被新品首发价淹掉。
                if np is not None and not is_new and np != (Decimal(p.list_price) if p.list_price is not None else None):
                    s.add(ProductPriceLog(sku=sku, old_price=p.list_price, new_price=np,
                                          currency=_pick(row, PRODUCT_MAP["price_currency"]) or p.price_currency,
                                          batch_id=batch.id, actor=actor))
                    p.list_price = np
                    prices += 1
                elif np is not None and is_new:
                    p.list_price = np
            cur = _pick(row, PRODUCT_MAP["price_currency"])
            if cur:
                p.price_currency = cur
            for f in TEXT_FIELDS:
                if f == "brand":
                    continue                 # 品牌单独处理，避免被 TEXT_FIELDS 的循环漏掉
                v = _pick(row, PRODUCT_MAP[f])
                if v:
                    setattr(p, f, v)
            brand_v = _pick(row, PRODUCT_MAP["brand"])
            if brand_v:
                p.brand = brand_v
            days = _pick(row, PRODUCT_MAP["sample_days"])
            if days:
                try:
                    p.sample_days = int(float(days))
                except ValueError:
                    pass
            s.add(p)
            products += 1

        for row in sheets.get("价格调整", []):
            sku = _pick(row, PRODUCT_MAP["sku"]).upper()
            np = _dec(_pick(row, PRODUCT_MAP["list_price"]))
            if not sku or np is None:
                continue
            p = s.exec(select(Product).where(Product.sku == sku)).first()
            if not p:
                continue
            if np != (Decimal(p.list_price) if p.list_price is not None else None):
                s.add(ProductPriceLog(sku=sku, old_price=p.list_price, new_price=np,
                                      currency=_pick(row, PRODUCT_MAP["price_currency"]) or p.price_currency,
                                      effective_from=None, batch_id=batch.id, actor=actor))
                p.list_price = np
                s.add(p)
                prices += 1

        for row in sheets.get("竞品映射", []):
            brand = _pick(row, COMP_MAP["brand"])
            model = _pick(row, COMP_MAP["model"])
            if not brand or brand.startswith("示例"):
                continue
            c = s.exec(select(CompetitorProduct).where(
                CompetitorProduct.brand == brand,
                CompetitorProduct.model == model)).first() or CompetitorProduct(brand=brand, model=model)
            for f, aliases in COMP_MAP.items():
                v = _pick(row, aliases)
                if v:
                    setattr(c, f, v.upper() if f == "our_sku" else v)
            s.add(c)
            competitors += 1

        batch.products_upserted = products
        batch.competitors_upserted = competitors
        batch.prices_changed = prices
        s.add(batch)
        s.commit()
        batch_id = batch.id

    return {"ok": True, "batch_id": batch_id, "products": products,
            "competitors": competitors, "prices_changed": prices}


@router.post("/preview")
async def preview(file: UploadFile = File(...), actor=Depends(require_login_write)) -> dict:
    content = await file.read()
    sha = hashlib.sha256(content).hexdigest()
    sheets = _sheets(content)
    if not sheets:
        raise HTTPException(400, "没找到「我方产品」「竞品映射」或「价格调整」sheet")
    result = _diff(engine_ref(), sheets)
    with Session(engine_ref()) as s:
        dup = s.exec(select(ImportBatch).where(ImportBatch.sha256 == sha)).first()
    return {"file": file.filename, "sha256": sha, "sheets": list(sheets.keys()),
            "rows": {k: len(v) for k, v in sheets.items()},
            "duplicate_batch": bool(dup), "duplicate_of": dup.id if dup else None, **result}


@router.post("/commit")
async def commit(file: UploadFile = File(...), actor=Depends(require_login_write)) -> dict:
    content = await file.read()
    sha = hashlib.sha256(content).hexdigest()
    sheets = _sheets(content)
    if not sheets:
        raise HTTPException(400, "没找到可导入的 sheet")
    name = getattr(actor, "name", None) or str(actor)
    return _apply(engine_ref(), sheets, filename=file.filename or "upload.xlsx",
                  sha=sha, actor=name)


@router.get("/batches")
def batches(actor=Depends(require_login_write)) -> dict:
    with Session(engine_ref()) as s:
        rows = s.exec(select(ImportBatch).where(ImportBatch.kind == "MASTERDATA")
                      .order_by(ImportBatch.id.desc())).all()[:20]
    return {"batches": [{"id": r.id, "file": r.filename, "actor": r.actor,
                         "products": r.products_upserted, "competitors": r.competitors_upserted,
                         "prices_changed": r.prices_changed,
                         "created_at": r.created_at.isoformat() if r.created_at else None} for r in rows]}


@router.get("/export")
def export(actor=Depends(require_login_write)) -> StreamingResponse:
    """全量导出：产品、竞品、价格变更日志各一张 sheet，可直接再上传回来。"""
    from openpyxl import Workbook
    wk = Workbook()
    ws1 = wk.active
    ws1.title = "我方产品"
    ws1.append(["产品编码", "产品名称", "品牌", "业务线", "品类", "规格/参数",
                "性能/特性", "工况标签", "送样周期(天)", "价格带", "单价", "币种", "对位说明"])
    ws2 = wk.create_sheet("竞品映射")
    ws2.append(["竞品品牌", "竞品型号", "国家", "我方对应型号", "对手强项", "对手弱点", "切入话术", "备注"])
    ws3 = wk.create_sheet("价格变更")
    ws3.append(["产品编码", "原价", "新价", "币种", "批次", "操作人", "时间"])
    with Session(engine_ref()) as s:
        for p in s.exec(select(Product)).all():
            ws1.append([p.sku, p.name, p.brand, p.business_unit, p.category, p.spec,
                        p.features, p.tags, p.sample_days, p.price_note,
                        float(p.list_price) if p.list_price is not None else None,
                        p.price_currency, p.match_note])
        for c in s.exec(select(CompetitorProduct)).all():
            ws2.append([c.brand, c.model, c.country, c.our_sku, c.advantage,
                        c.weakness, c.talk_point, c.note])
        for g in s.exec(select(ProductPriceLog)).all():
            ws3.append([g.sku, float(g.old_price) if g.old_price is not None else None,
                        float(g.new_price) if g.new_price is not None else None,
                        g.currency, g.batch_id, g.actor,
                        g.created_at.isoformat() if g.created_at else None])
    buf = io.BytesIO()
    wk.save(buf)
    buf.seek(0)
    fname = f"ETIA-主数据-{date.today().isoformat()}.xlsx"
    return StreamingResponse(
        buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": _disposition(fname, f"ETIA-masterdata-{date.today().isoformat()}.xlsx")})


@router.get("/template")
def template(actor=Depends(require_login_write)):
    path = TEMPLATE if TEMPLATE.exists() else ALT_TEMPLATE
    if not path.exists():
        raise HTTPException(404, "模板文件不在 data/ 目录")
    return Response(path.read_bytes(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": _disposition(path.name, "ETIA-masterdata-template.xlsx")})


def _disposition(cn_name: str, ascii_name: str) -> str:
    """中文文件名不能直接塞 header（latin-1 编码会炸），按 RFC 5987 给两份：ASCII 兜底 + UTF-8 原名。"""
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(cn_name)}"


def engine_ref():
    from app.main import engine
    return engine
