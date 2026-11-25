# -*- coding: utf-8 -*-
"""主数据上传入口的端到端自测（起服务后跑）：预览 → 提交 → 批次 → 导出。

只带 httpx，不引入测试框架，方便服务器上直接跑一遍确认。
使用方式：
    python tests/smoke_admin.py http://127.0.0.1:8013
"""
from __future__ import annotations

import io
import sys
import time

import httpx
from openpyxl import Workbook, load_workbook

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8013"
# 每次跑用不同 SKU，否则第二次跑「新增」会变成「更新」，断言就不成立了
SUF = str(int(time.time()))[-6:]
SKU_A = f"ETIA-T-{SUF}-A"
SKU_B = f"ETIA-T-{SUF}-B"


def make_xlsx(*, price: float) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "我方产品"
    ws.append(["产品编码", "产品名称", "品牌", "业务线", "品类", "规格/参数", "价格带",
               "单价", "币种", "状态"])
    ws.append([SKU_A, "测试用离型膜", "ETIA", "LABEL", "离型膜",
               "厚度 50um", "中档", price, "CNY", "ACTIVE"])
    ws.append([SKU_B, "测试用哑光膜", "ETIA", "LABEL", "哑光膜",
               "厚度 38um", "低档", 12.5, "CNY", "ACTIVE"])
    ws2 = wb.create_sheet("竞品映射")
    ws2.append(["竞品品牌", "竞品型号", "国家", "我方对应型号", "对手强项", "对手弱点"])
    ws2.append(["Brady", f"B359-{SUF}", "VN", SKU_A, "耐溶剂", "价格高"])
    ws3 = wb.create_sheet("价格调整")
    ws3.append(["产品编码", "单价", "币种"])
    ws3.append([SKU_B, 9.9, "CNY"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def main() -> None:
    ok = 0
    fail = []

    def check(name, cond, extra=""):
        nonlocal ok
        if cond:
            ok += 1
        else:
            fail.append(f"{name} {extra}")

    c = httpx.Client(base_url=BASE, timeout=30)

    # 1 模板
    t = c.get("/api/admin/masterdata/template")
    check("模板可取", t.status_code == 200 and t.content[:2] == b"PK", f"{t.status_code}")

    # 2 首次预览：全部新增
    f1 = make_xlsx(price=18.8)
    r = c.post("/api/admin/masterdata/preview",
               files={"file": ("master.xlsx", f1, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    d = r.json()
    check("预览 200", r.status_code == 200, r.text[:200])
    check("sheet 三张", set(d.get("sheets", [])) == {"我方产品", "竞品映射", "价格调整"}, str(d.get("sheets")))
    check("新增两条产品", d["counts"]["products_new"] == 2, str(d["counts"]))
    check("新增一条竞品", d["counts"]["competitors_new"] == 1, str(d["counts"]))
    check("首传非重复", d["duplicate_batch"] is False)

    # 3 提交
    r = c.post("/api/admin/masterdata/commit",
               files={"file": ("master.xlsx", f1, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    d = r.json()
    check("提交 200", r.status_code == 200, r.text[:200])
    check("落库产品 2", d.get("products") == 2, str(d))
    check("落库竞品 1", d.get("competitors") == 1, str(d))
    check("改价 1", d.get("prices_changed") == 1, str(d))

    # 4 再预览同一份：应识别为更新 + 重复批次
    r = c.post("/api/admin/masterdata/preview",
               files={"file": ("master.xlsx", f1, "application/vnd.openxmlformats-officedocument.xlsx")})
    d = r.json()
    check("重复批次被识别", d["duplicate_batch"] is True, str(d["counts"]))
    check("第二次是更新", d["counts"]["products_update"] == 2, str(d["counts"]))

    # 5 改价预览：至少 1 条价格差异，且带原值
    f2 = make_xlsx(price=15.5)
    d = c.post("/api/admin/masterdata/preview",
               files={"file": ("master-v2.xlsx", f2, "application/vnd.openxmlformats-officedocument.xlsx")}).json()
    check("改价预览有差异", d["counts"]["prices_changed"] >= 1, str(d["counts"]))
    row = [x for x in d["changes"] if x["field"] == "单价"]
    check("改价差异带原值", row and row[0]["old"] != "—", str(row[:1]))

    # 6 批次列表
    b = c.get("/api/admin/masterdata/batches").json()
    check("批次列表非空", len(b.get("batches", [])) >= 1, str(b)[:120])

    # 7 导出能回读
    x = c.get("/api/admin/masterdata/export")
    check("导出 200", x.status_code == 200 and x.content[:2] == b"PK", f"{x.status_code}")
    ls = x.headers.get("content-disposition", "")
    check("导出带文件名", ".xlsx" in ls, ls)
    wb = load_workbook(io.BytesIO(x.content))
    check("导出三张 sheet", {"我方产品", "竞品映射", "价格变更"} <= set(wb.sheetnames), str(wb.sheetnames))
    skus = [r[0] for r in wb["我方产品"].iter_rows(min_row=2, values_only=True)]
    check("导出含新 SKU", SKU_A in skus, str(skus[:3]))

    print(f"PASS {ok} / {ok + len(fail)}")
    for f in fail:
        print("  FAIL:", f)
    sys.exit(0 if not fail else 1)


if __name__ == "__main__":
    main()
