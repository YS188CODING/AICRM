# -*- coding: utf-8 -*-
"""把「商机档案」JSON 导入 CRM。

原则：只导入信息足够成单的记录，信息不全的明确跳过并打印原因，绝不编造客户名或型号。

可导入条件（全部满足才落库）：
  1. kind == OPP
  2. customer 有值（客户主体明确）
  3. bu 在 LABEL / UV 之内
  4. items 至少一行，且每行型号都能在产品库找到

幂等：project.external_ref = 记录 rid，重复执行不会重复建商机。

用法：
  python scripts/import_opp_archive.py ..\\商机档案-20261124.json [--dry-run]
"""
from __future__ import annotations

import json
import re
import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlmodel import Session, create_engine, select          # noqa: E402

from app.core.config import settings                          # noqa: E402
from app.core.db import ensure_schema                         # noqa: E402
from app.domain.models import (Account, CodeSeq, Product, Project,  # noqa: E402
                               ProjectItem, StageTransitionLog)

BU_DB = {"UV": "UV_SYSTEM", "UV_SYSTEM": "UV_SYSTEM", "LABEL": "LABEL"}
BU_PREFIX = {"UV_SYSTEM": "U", "LABEL": "L"}


def norm(name: str) -> str:
    return re.sub(r"[\s（）()·,.，。\-]+", "", (name or "")).lower()


def gen_code(s: Session, bu_db: str) -> str:
    key = f"OPP-{BU_PREFIX[bu_db]}-{datetime.now():%y%m}"
    row = s.get(CodeSeq, key)
    if row is None:
        row = CodeSeq(key=key, value=0)
        s.add(row)
        s.flush()
    row.value = (row.value or 0) + 1
    s.add(row)
    return f"{key}-{row.value:04d}"


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    dry = "--dry-run" in sys.argv
    path = Path(args[0]) if args else Path(__file__).resolve().parents[2] / "商机档案-20261124.json"
    data = json.loads(path.read_text(encoding="utf-8"))

    url = settings.DATABASE_URL
    engine = create_engine(url, connect_args={"check_same_thread": False} if url.startswith("sqlite") else {})
    ensure_schema(engine)

    imported, skipped = [], []
    with Session(engine) as s:
        for rec in data["records"]:
            rid, kind = rec["rid"], rec.get("kind")
            # ---- 可导入性判定
            if kind != "OPP":
                skipped.append((rid, f"类型 {kind}：需先扩展业务线/单据模型，暂留档"))
                continue
            if not rec.get("customer"):
                skipped.append((rid, "缺客户主体（只有客户线索，没有公司名）"))
                continue
            bu_db = BU_DB.get((rec.get("bu") or "").upper())
            if not bu_db:
                skipped.append((rid, f"业务线 {(rec.get('bu') or '空')} 不在 LABEL/UV 枚举内"))
                continue
            if not rec.get("items"):
                skipped.append((rid, "无产品行（型号/价格未定，不能编造）"))
                continue
            items, bad = [], None
            for it in rec["items"]:
                prod = s.exec(select(Product).where(Product.sku == it["model"])).first()
                if not prod:
                    bad = f"型号 {it['model']} 不在产品库"
                    break
                price = prod.list_price or Decimal(0)
                qty = Decimal(str(it.get("qty") or 1))
                items.append(ProjectItem(
                    project_id=0, seq=len(items) + 1, model=prod.sku, brand=prod.brand,
                    business_unit=bu_db, qty=qty, unit_price=price, amount=price * qty,
                    currency=prod.price_currency or "CNY",
                    expected_month=it.get("expected_month"),
                ))
            if bad:
                skipped.append((rid, bad))
                continue

            # ---- 幂等：已导入过就跳过
            existed = s.exec(select(Project).where(Project.external_ref == rid)).first()
            if existed:
                skipped.append((rid, f"已导入（商机 id={existed.id}）"))
                continue

            # ---- 客户 upsert
            n = norm(rec["customer"])
            acct = s.exec(select(Account).where(Account.name_norm == n)).first()
            if acct is None:
                acct = Account(name=rec["customer"], name_norm=n,
                               customer_type=rec.get("customer_type", "UNKNOWN"),
                               country=rec.get("country") or "CN",
                               lifecycle="POTENTIAL")
                if not dry:
                    s.add(acct)
                    s.flush()

            total = sum((i.amount for i in items), Decimal(0))
            p = Project(
                account_id=acct.id or 0,
                code=gen_code(s, bu_db) if not dry else "(dry-run)",
                name=rec["name"],
                business_unit=bu_db,
                country=rec.get("country") or None,
                stage=(rec.get("stage") or "START").upper(),
                stage_entered_at=date.today(),
                application_point=" | ".join(filter(None, [
                    rec.get("application"), rec.get("installed"),
                    rec.get("annual_volume"), rec.get("amount_note")])),
                source="SALES_DICTATION",
                annual_volume=rec.get("annual_volume"),
                next_action=rec.get("next_action"),
                currency="CNY",
                value_amount=total,
                value_basis="数量×LIST PRICE（演示价）",
                value_confidence="LOW",
                external_ref=rid,
            )
            if not dry:
                s.add(p)
                s.flush()
                for i in items:
                    i.project_id = p.id
                    s.add(i)
                s.add(StageTransitionLog(project_id=p.id, from_stage="NEW",
                                         to_stage=p.stage, actor_id=0,
                                         note="档案导入 " + rid))
            imported.append((rid, acct.name, p.code, float(total)))

        if dry:
            s.rollback()
        else:
            s.commit()

    print(f"[{'dry-run' if dry else 'import'}] {path.name}")
    for rid, acct_name, code, amt in imported:
        print(f"  ✓ {rid} | {acct_name} | {code} | 合计 {amt:,.0f}")
    for rid, why in skipped:
        print(f"  - {rid} 跳过：{why}")
    print(f"合计：导入 {len(imported)} 条，跳过 {len(skipped)} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
