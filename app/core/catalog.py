"""产品主数据装载：从 Excel 读 133 条官网目录，写进 Product 表。

单独成模块，是因为有两个调用点：
  - 服务启动（app/main.py 的 startup）：新部署开箱就能查，不必先手工上传
  - 演示库脚本（scripts/seed_demo.py）：seed 完就是完整状态

只做一件事：表为空才装。已有数据一律不动——用户导入的自定义主数据
不该被一次重启覆盖掉。
"""
from __future__ import annotations

from pathlib import Path

from sqlmodel import Session, select

from app.domain.models import Product

DEFAULT_XLSX = Path("data/ETIA-选品库-产品主数据.xlsx")


def load_catalog(engine, xlsx: Path | None = None) -> int:
    """装载产品主数据，返回新增条数（表非空或文件缺失时返回 0）。"""
    from openpyxl import load_workbook

    path = xlsx or DEFAULT_XLSX
    if not path.exists():
        print(f"[catalog] 未找到 {path}，跳过装载")
        return 0

    with Session(engine) as s:
        if s.exec(select(Product)).first():
            return 0

        wb = load_workbook(path, data_only=True)
        if "我方产品" not in wb.sheetnames:
            print(f"[catalog] {path} 缺少「我方产品」工作表，跳过")
            return 0
        rows = list(wb["我方产品"].iter_rows(values_only=True))
        if not rows:
            return 0

        header = [str(h).strip() if h else "" for h in rows[0]]
        idx = {h: i for i, h in enumerate(header)}

        n = 0
        for r in rows[1:]:
            def g(key: str) -> str:
                i = idx.get(key)
                v = r[i] if i is not None and i < len(r) else None
                return "" if v is None else str(v).strip()

            sku = g("产品编码").upper()
            if not sku:
                continue
            sd = g("送样周期(天)")
            s.add(Product(
                sku=sku, name=g("产品名称"), brand=g("品牌") or "ETIA",
                business_unit=g("业务线") or "LABEL", category=g("品类") or None,
                spec=g("规格/参数") or None, features=g("性能/特性") or None,
                tags=g("工况标签") or None,
                sample_days=int(float(sd)) if sd else None,
                price_note=g("价格带") or None, match_note=g("对位说明") or None,
            ))
            n += 1
        s.commit()
        print(f"[catalog] 已装载产品主数据 {n} 条")
        return n
