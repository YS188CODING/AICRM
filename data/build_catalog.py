"""由 catalog_etia.py 生成选品库导入模板（xlsx），字段与 /api/library/import 对齐。

用法：
    python3 data/build_catalog.py            # 生成 ETIA-选品库-产品主数据.xlsx
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from data.catalog_etia import LABEL, UV

HDR = ["产品编码", "产品名称", "品牌", "业务线", "品类", "规格/参数",
       "性能/特性", "工况标签", "送样周期(天)", "价格带", "对位说明"]
WIDTH = [20, 34, 12, 11, 12, 42, 52, 32, 12, 14, 40]


def style_header(ws, ncol, color):
    for c in ws[1][:ncol]:
        c.font = Font(bold=True, color="FFFFFF", size=10)
        c.fill = PatternFill("solid", fgColor=color)
        c.alignment = Alignment(wrap_text=True, vertical="center")
    ws.freeze_panes = "A2"
    ws.row_dimensions[1].height = 26


def build():
    wb = Workbook()
    ws = wb.active
    ws.title = "我方产品"
    ws.append(HDR)
    style_header(ws, len(HDR), "083090")

    rows = list(LABEL) + list(UV)
    for r in rows:
        if len(r) != 11:
            raise ValueError(f"字段数不对（{len(r)}≠11）：{r[0]}")
        ws.append(list(r))

    for i, w in enumerate(WIDTH, start=1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
            c.font = Font(size=10)

    # 品牌 / 业务线 下拉，避免手填出「ETIA 」「etia」两个值
    brands = sorted({r[2] for r in rows})
    dv1 = DataValidation(type="list", formula1='"' + ",".join(brands) + '"', allow_blank=True)
    ws.add_data_validation(dv1)
    dv1.add(f"C2:C{len(rows) + 400}")
    dv2 = DataValidation(type="list", formula1='"LABEL,UV_SYSTEM"', allow_blank=True)
    ws.add_data_validation(dv2)
    dv2.add(f"D2:D{len(rows) + 400}")

    # 竞品映射留空表头，等销售/产品经理填
    ws2 = wb.create_sheet("竞品映射")
    h2 = ["竞品品牌", "竞品型号", "国家", "我方对应型号", "对手强项", "对手弱点", "切入话术", "备注"]
    ws2.append(h2)
    style_header(ws2, len(h2), "48A820")
    for i, w in enumerate([14, 16, 10, 16, 30, 30, 40, 24], start=1):
        ws2.column_dimensions[ws2.cell(row=1, column=i).column_letter].width = w
    ws2.append(["示例：3M", "示例：7871", "CN", "E-4812", "", "", "", "示例行，导入前请删除或替换"])

    # 说明
    ws3 = wb.create_sheet("说明")
    ws3.column_dimensions["A"].width = 110
    notes = [
        "ETIA 选品库 · 产品主数据",
        "",
        "数据来源：www.etialabel.com（LABEL 业务线）、www.etiatech.com（UV_SYSTEM 业务线）产品目录。",
        "参数取自官网产品页原文；官网未公布的字段（送样周期、价格带）留空，不做推测。",
        "",
        "品牌归属：",
        "  ETIA        —— 自有品牌（E- / HP- / EA / EF- 前缀）",
        "  POLYONICS   —— 代理品牌（XF- 前缀，高温聚酰亚胺）",
        "  OmniCure / Phoseon / Noblelight / Fusion UV —— 授权代理的 UV 固化与红外系统",
        "",
        "导入方式：上传本文件到 /api/library/import，按「产品编码」去重更新，重复导入不会产生重复行。",
        "",
        "维护建议：",
        "  1. 新增型号直接在「我方产品」sheet 末尾追加，编码必须唯一；",
        "  2. 工况标签用逗号分隔，销售搜「液氮」「耐300℃」时靠它命中；",
        "  3. 竞品映射按真实遇到的对手填，强弱项实事求是，话术写能落地的那一句；",
        "  4. 价格带只写区间（如 ¥3.2-4.5/㎡），不写死单价，避免报价被截图外传。",
    ]
    for n in notes:
        ws3.append([n])
    ws3["A1"].font = Font(bold=True, size=13, color="083090")
    for row in ws3.iter_rows(min_row=2):
        row[0].alignment = Alignment(wrap_text=True)

    out = Path(__file__).resolve().parent.parent / "ETIA-选品库-产品主数据.xlsx"
    wb.save(out)
    n_label = len(LABEL)
    n_uv = len(UV)
    print(f"已生成 {out.name}：LABEL {n_label} 条 + UV_SYSTEM {n_uv} 条 = {len(rows)} 条")
    return out


if __name__ == "__main__":
    build()
