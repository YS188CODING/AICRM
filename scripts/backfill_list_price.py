# -*- coding: utf-8 -*-
"""给产品库回填演示用 LIST PRICE（真实价目表上线后再上传覆盖）。

规则（临时口径，和前端原型一致）：
    耗材类（标签/膜/光油/灯管/胶/油墨/清洗）→ 500 元
    其余（设备类）                          → 5000 元
    币种统一 CNY

用法：
    python scripts/backfill_list_price.py            # 写库
    python scripts/backfill_list_price.py --dry-run  # 只打印
    DATABASE_URL=... python scripts/backfill_list_price.py
"""
from __future__ import annotations

import sys
from collections import Counter
from decimal import Decimal

from sqlmodel import Session, select

sys.path.insert(0, ".")

from app.core.config import settings           # noqa: E402
from app.core.db import ensure_schema           # noqa: E402
from app.domain.models import Product          # noqa: E402
from sqlmodel import create_engine             # noqa: E402

PART_HINTS = ("耗材", "灯管", "标签", "膜", "光油", "胶", "油墨", "清洗", "溶剂")
PRICE_PART = Decimal(500)
PRICE_DEVICE = Decimal(5000)


def guess_price(p: Product) -> Decimal:
    hay = f"{p.category or ''} {p.name or ''}"
    if any(h in hay for h in PART_HINTS):
        return PRICE_PART
    if (p.business_unit or "").upper() == "LABEL":
        return PRICE_PART
    return PRICE_DEVICE


def main(dry: bool = False) -> None:
    url = settings.DATABASE_URL
    engine = create_engine(url, connect_args={"check_same_thread": False} if url.startswith("sqlite") else {})
    ensure_schema(engine)          # 老库自动补 list_price / price_currency 列
    with Session(engine) as s:
        rows = list(s.exec(select(Product)).all())
        if not rows:
            print("产品库为空，先跑 scripts/load_catalog.py")
            return
        stat = Counter()
        sample: list[str] = []
        for p in rows:
            price = guess_price(p)
            stat[str(price)] += 1
            if len(sample) < 6:
                sample.append(f"{p.sku} | {p.brand} | {p.category} → {price}")
            p.list_price = price
            p.price_currency = "CNY"
            if not dry:
                s.add(p)
        if not dry:
            s.commit()
        print(f"{'[dry-run] ' if dry else ''}共 {len(rows)} 个 SKU：", dict(stat))
        for x in sample:
            print("   ", x)


if __name__ == "__main__":
    main(dry="--dry-run" in sys.argv)
