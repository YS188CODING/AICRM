# -*- coding: utf-8 -*-
"""
ETIA CRM · Excel → 项目导入解析器（IMPORTER 模块的最小可用实现）

作用：把销售各自维护的「ETIA369 跟进反馈表」解析成标准项目实体，落库前可先 dry-run 看质量报告。
设计原则：
1. 永不静默丢数据 —— 每一行都有 disposition（import / merge / review / reject）和原因
2. 字段映射集中配置（FIELD_MAP），不散落在代码里
3. 中文表头/错字/合并单元格容错 —— 「客户关系表」实际是联系人，按联系人处理
4. 跟进记录按「业务关键词 + 进展数字」抽取阶段事件，不猜、只标注 confidence

用法：
    python -m app.importer data/销售A.xlsx data/销售B.xlsx --dry-run
    python -m app.importer data/*.xlsx --out out/import_report.json
"""
from __future__ import annotations

import argparse
import glob
import json
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field, asdict
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable

import openpyxl

# ---------------------------------------------------------------- 常量与枚举

STAGES = ["START", "30", "60", "90", "100", "CLOSE"]
STAGE_ALIASES = {
    "0": "START", "start": "START", "线索": "START",
    "30": "30", "60": "60", "90": "90", "100": "100",
    "close": "CLOSE", "关闭": "CLOSE", "丢单": "CLOSE",
}
# Excel 里的行业 → 客户类型（决定跟进节奏与报价方式）
CUSTOMER_TYPE_MAP = {
    "模切印刷": "CONVERTER",   # 加工商：按平米报价，看材料性能
    "条码": "CONVERTER",
    "条码公司": "CONVERTER",
    "条码商": "CONVERTER",
    "终端": "END_USER",        # 终端：看应用工况与产能
    "实验室": "END_USER",
    "试管耗材": "END_USER",
    "渠道": "CHANNEL",         # 渠道/贸易：看价差与起订量
    "渠道商": "CHANNEL",
    "贸易商": "CHANNEL",
    "供应链集成": "CHANNEL",
    "集成商": "INTEGRATOR",
    "自动化": "INTEGRATOR",
    "一物一码": "INTEGRATOR",
}
CN_REGION_TO_BUCKET = {
    "华东": ["上海", "苏州", "昆山", "无锡", "杭州", "太仓", "南京", "宁波", "常州",
             "常熟", "南通", "嘉兴", "盐城", "合肥", "溧阳", "芜湖", "济南", "扬州",
             "镇江", "金华"],
    "华南": ["中山", "东莞", "深圳", "广州", "惠州", "佛山"],
    "华中西": ["武汉", "长沙", "郑州", "重庆", "成都", "西安"],
}
# 线索来源（M 列有数据验证，线上/展会/品牌方提供/口碑推荐/老客户新项目/陌拜/其他）
SOURCE_ALIASES = {
    "线上": "ONLINE", "展会": "EXPO", "品牌方提供": "BRAND_REFERRAL",
    "口碑推荐": "REFERRAL", "老客户新项目": "EXISTING_CUSTOMER",
    "陌拜": "COLD_CALL", "其他": "OTHER",
    "客户介绍": "REFERRAL", "转介绍": "REFERRAL",
}


# ---------------------------------------------------------------- 数据容器

@dataclass
class RawRow:
    """一行原始 Excel 数据 + 定位信息（可回溯到具体单元格）"""
    source_file: str
    sheet: str
    row_no: int
    values: dict[str, Any]

    def get(self, key: str) -> Any:
        v = self.values.get(key)
        return v.strip() if isinstance(v, str) else v


@dataclass
class ParsedProject:
    source_file: str
    row_no: int
    customer_name: str
    customer_name_norm: str
    customer_type: str | None
    country: str
    region_raw: str
    region_bucket: str
    owner: str
    contact_name: str | None
    stage: str
    stage_raw: Any
    application_point: str | None
    competitor: str | None
    products: list[str]
    recommend_reason: str | None
    source: str
    annual_volume: str | None
    potential_amount: float | None
    next_follow_up: date | None
    interactions: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class RowDecision:
    source_file: str
    row_no: int
    customer_name: str
    disposition: str          # import | merge | review | reject
    reason: str
    merge_key: str | None = None


# ---------------------------------------------------------------- 工具函数

def norm_company(name: str) -> str:
    """公司名归一：去空白/换行/括号统一/去地域前缀后缀，用于同一客户判定"""
    if not name:
        return ""
    s = unicodedata.normalize("NFKC", str(name)).replace("\n", "").strip()
    s = re.sub(r"\s+", "", s)
    s = s.replace("（", "(").replace("）", ")")
    # 去掉常见后缀，比较「主体名」
    s = re.sub(r"(股份)?有限(责任)?公司$|集团$|公司$", "", s)
    return s


def parse_amount(v: Any) -> tuple[float | None, str | None]:
    """'5W' / '5万' / '120,000' → 数字（单位：本地货币元），无法解析时返回警示不瞎猜"""
    if v is None or v == "":
        return None, None
    if isinstance(v, (int, float)):
        return float(v), None
    s = str(v).strip().upper().replace(",", "").replace("，", "")
    m = re.match(r"^([\d.]+)\s*(W|万|K|千)?$", s)
    if not m:
        return None, f"潜在销售额无法解析：{v!r}"
    num = float(m.group(1))
    unit = m.group(2)
    if unit in ("W", "万"):
        num *= 10000
    elif unit in ("K", "千"):
        num *= 1000
    warn = None if unit else f"潜在销售额 {v!r} 无单位，按元处理，请人工确认"
    return num, warn


def parse_date(v: Any) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, str):
        for fmt in ("%Y/%m/%d", "%Y-%m-%d", "%Y.%m.%d"):
            try:
                return datetime.strptime(v.strip(), fmt).date()
            except ValueError:
                continue
    return None


def guess_customer_type(industry: str | None) -> str | None:
    if not industry:
        return None
    return CUSTOMER_TYPE_MAP.get(str(industry).strip())


def guess_region_bucket(region: str | None) -> tuple[str, str]:
    """返回 (country, region_bucket)。目前只有国内表，海外表扩展在这里加国家识别。"""
    if not region:
        return "CN", "UNKNOWN"
    r = str(region).strip()
    for bucket, cities in CN_REGION_TO_BUCKET.items():
        if r == bucket or any(c in r for c in cities):
            return "CN", bucket
    if r in ("华东", "华南", "华北", "华西", "华中西", "华西北", "华中西北"):
        return "CN", r
    return "CN", "UNKNOWN"


# 跟进文本 → 阶段事件的关键词规则（可配置、可审计，绝不让模型直接改状态）
STAGE_EVENT_RULES = [
    ("SAMPLE_SENT", r"寄样|送样|样品|打样|测样|安排.{0,4}样"),
    ("TESTING", r"测试|上机|试产|验证"),
    ("TEST_PASS", r"测试通过|测试OK|测试反馈OK|通过|适配"),
    ("TEST_FAIL", r"测试不通过|无法|不行|起翘|脱落|变色|起泡|残胶"),
    ("QUOTED", r"报价|价格|元/平|元/片|单价"),
    ("ORDERED", r"下单|订单|打款|采购|合同|已下"),
    ("CLOSED_LOST", r"在.{0,6}采购|流失|暂时没有关注|不接受价格|停止"),
    ("VISIT", r"拜访|现场|上门|到访"),
]
_RULES = [(k, re.compile(p)) for k, p in STAGE_EVENT_RULES]
_PRICE = re.compile(r"(\d+(?:\.\d+)?)\s*元\s*/\s*(平|平方米|㎡|片|卷|个)")
_PRODUCT = re.compile(r"\b(?:XF|E|HP|TZ)-?[A-Z]?\d{3,5}[A-Z]?\b")


def extract_interactions(row: RawRow) -> list[dict]:
    """把散落在「跟进1..N」列的内容还原成时间线事件。
    注意：Excel 里跟进列没有日期，导入时 created_at 记为导入日并打 imported 标记。"""
    out: list[dict] = []
    for key, val in row.values.items():
        if not re.match(r"^跟进\d+$", str(key)):
            continue
        if val is None or str(val).strip() in ("", "-"):
            continue
        text = str(val).strip()
        tags = [k for k, rx in _RULES if rx.search(text)]
        if row.get("最新状态") and str(row.get("最新状态")).strip() == text:
            continue  # P 列是「最新状态」镜像，避免重复
        out.append({
            "source": "EXCEL_IMPORT",
            "column": key,
            "content": text,
            "tags": tags,
            "products": sorted(set(_PRODUCT.findall(text))),
            "prices": [f"{a}元/{b}" for a, b in _PRICE.findall(text)],
            "occurred_at": None,
            "imported_at": date.today().isoformat(),
        })
    latest = row.get("最新状态")
    if latest:
        text = str(latest).strip()
        out.append({
            "source": "EXCEL_IMPORT",
            "column": "最新状态",
            "content": text,
            "tags": [k for k, rx in _RULES if rx.search(text)],
            "products": sorted(set(_PRODUCT.findall(text))),
            "prices": [f"{a}元/{b}" for a, b in _PRICE.findall(text)],
            "occurred_at": None,
            "imported_at": date.today().isoformat(),
        })
    return out


def stage_of(raw: Any) -> tuple[str, list[str]]:
    warns: list[str] = []
    if raw is None or str(raw).strip() == "":
        return "START", ["进展列为空，按 START 处理"]
    key = str(raw).strip().lower()
    if key in STAGE_ALIASES:
        return STAGE_ALIASES[key], warns
    # 有些行写成 "30/60" 之类
    for k, v in STAGE_ALIASES.items():
        if k and k in key:
            warns.append(f"进展值 {raw!r} 含多个状态，取首个匹配 {v}")
            return v, warns
    return "START", [f"无法识别的进展值 {raw!r}，暂置 START 待人工确认"]


# ---------------------------------------------------------------- 主解析

# 标准模板新增列（2026-11 版）：与老表共存，任一存在即可
HEADER_MAP_EXT = {
    "业务单元": "业务单元",
    "国家": "国家",
    "币种": "币种",
    "下一步动作": "下一步动作",
    "客户类型": "客户类型",
}

HEADER_MAP = {
    "序号": "序号",
    "客户名称": "客户名称",
    "销售": "销售",
    "区域": "区域",
    "行业": "行业",
    "客户关系表": "联系人",   # 原表头错字，实为联系人姓名
    "联系人": "联系人",       # 规范表头（四件套模板用）
    "联系人姓名": "联系人",
    "主联系人": "联系人",     # 客户档案模板用
    "应用点": "应用点",
    "竞争对手": "竞争对手",
    "推荐产品": "推荐产品",
    "推荐原因": "推荐原因",
    "年用量": "年用量",
    "潜在年销售额": "潜在年销售额",
    "信息渠道": "信息渠道",
    "进展情况（30,60,90）": "进展",
    "阶段": "进展",
    "预计成交日期": "预计成交日期",
    "最新状态": "最新状态",
}


def load_rows(path: Path) -> list[RawRow]:
    wb = openpyxl.load_workbook(path, data_only=True)
    # 多表工作簿（如四件套模板包）：跳过字典/说明页，选第一张「客户名称+应用点」都有的数据表；
    # 找不到就退回第一张（保持对老单表文件的兼容）
    ws = None
    for sh in wb.worksheets:
        hs = [str(c.value).replace("*", "").strip() if c.value is not None else "" for c in sh[1]]
        if "客户名称" in hs and "应用点" in hs:
            ws = sh
            break
    if ws is None:
        ws = wb.worksheets[0]
    # 模板表头可能带 * 必填标记（如「客户名称*」），统一去掉再匹配
    headers = [str(c.value).replace("*", "").strip() if c.value is not None else None for c in ws[1]]
    colmap: dict[int, str] = {}
    seen_latest = 0
    for idx, h in enumerate(headers, start=1):
        if h is None:
            continue
        h = str(h)
        if h == "最新状态":            # 出现 3 次，只取第一个（P 列）
            seen_latest += 1
            if seen_latest == 1:
                colmap[idx] = h
            continue
        if h in HEADER_MAP:
            colmap[idx] = HEADER_MAP[h]
        elif h in HEADER_MAP_EXT:
            colmap[idx] = HEADER_MAP_EXT[h]
        elif re.match(r"^跟进\d+$", h):
            colmap[idx] = h
    rows: list[RawRow] = []
    for r in range(2, ws.max_row + 1):
        vals: dict[str, Any] = {}
        for idx, name in colmap.items():
            vals[name] = ws.cell(r, idx).value
        if not any(v not in (None, "") for v in vals.values()):
            continue
        rows.append(RawRow(source_file=path.name, sheet=ws.title, row_no=r, values=vals))
    return rows


def parse_file(path: Path) -> list[ParsedProject]:
    projects: list[ParsedProject] = []
    pending: ParsedProject | None = None   # 合并单元格：一个客户多个应用点，
    for row in load_rows(path):            # 后续行的客户名称为空则挂到上一个客户
        name_raw = row.get("客户名称")
        warns: list[str] = []
        if not name_raw:
            if pending is None:
                continue
            name = pending.customer_name
            warns.append("客户名称为空（原表合并单元格），并入上一个客户作为追加应用点；"
                         "阶段/区域/销售/来源继承上一行")
        else:
            name = str(name_raw).replace("\n", "").strip()

        stage, w = stage_of(row.get("进展") if row.get("进展") is not None
                            else (pending.stage_raw if pending else None))
        warns += w
        amount, w = parse_amount(row.get("潜在年销售额"))
        if w:
            warns.append(w)
        region_raw = str(row.get("区域") or ("(继承)" if pending else "")).strip()
        if not row.get("区域") and pending:
            region_raw = pending.region_raw
        bu_raw = str(row.get("业务单元") or "").strip().upper()
        business_unit = ("UV_SYSTEM" if bu_raw.replace(" ", "") in ("UVSYSTEM", "UV", "设备")
                         else "LABEL")
        country_explicit = str(row.get("国家") or "").strip().upper()
        country, bucket = guess_region_bucket(region_raw)
        if country_explicit in ("CN", "TH", "VN", "MY", "US", "CA"):
            country = country_explicit
        products = [p.strip() for p in re.split(r"[,，、/\s]+", str(row.get("推荐产品") or "")) if p.strip()]
        p = ParsedProject(
            source_file=row.source_file,
            row_no=row.row_no,
            customer_name=name,
            customer_name_norm=norm_company(name),
            customer_type=(guess_customer_type(row.get("行业"))
                           or (pending.customer_type if (not row.get("行业") and pending) else None)),
            country=country,
            region_raw=region_raw,
            region_bucket=bucket,
            owner=str(row.get("销售") or (pending.owner if pending else "")).strip(),
            contact_name=(str(row.get("联系人")).strip() if row.get("联系人") else None),
            stage=stage,
            stage_raw=row.get("进展"),
            application_point=(str(row.get("应用点")).strip() if row.get("应用点") else None),
            competitor=(str(row.get("竞争对手")).strip() if row.get("竞争对手") else None),
            products=products,
            recommend_reason=(str(row.get("推荐原因")).strip() if row.get("推荐原因") else None),
            source=SOURCE_ALIASES.get(
                str(row.get("信息渠道") or "").strip(),
                (pending.source if (not row.get("信息渠道") and pending) else "UNKNOWN")),
            annual_volume=(str(row.get("年用量")).strip() if row.get("年用量") else None),
            potential_amount=amount,
            next_follow_up=parse_date(row.get("预计成交日期")),
            interactions=extract_interactions(row),
            warnings=warns,
        )
        if not p.contact_name:
            p.warnings.append("联系人为空，需补采（拜访/跟进的前置条件）")
        if p.source == "UNKNOWN":
            p.warnings.append("信息渠道为空，市场归因缺失")
        if bucket == "UNKNOWN" and region_raw:
            p.warnings.append(f"区域 {region_raw!r} 无法映射到大区")
        projects.append(p)
        pending = p
    return projects


def decide(projects: Iterable[ParsedProject]) -> list[RowDecision]:
    """去重决策：同名公司 → 同一 customer 下多个 project（这正是 2B 正确建模）"""
    by_key: dict[str, list[ParsedProject]] = defaultdict(list)
    for p in projects:
        by_key[p.customer_name_norm].append(p)
    decisions: list[RowDecision] = []
    for p in projects:
        group = by_key[p.customer_name_norm]
        first = group[0]
        if len(p.customer_name_norm) < 4:
            decisions.append(RowDecision(p.source_file, p.row_no,
                                         p.customer_name, "review",
                                         "公司名过短，可能是简称，需确认真实主体"))
            continue
        if len(group) == 1:
            decisions.append(RowDecision(p.source_file, p.row_no, p.customer_name, "import", "新客户", None))
            continue
        if p is first:
            decisions.append(RowDecision(p.source_file, p.row_no, p.customer_name, "import",
                                         f"首个出现，作为客户主档；同主体另有 {len(group)-1} 行将挂为项目",
                                         p.customer_name_norm))
        else:
            same_owner = p.owner == first.owner
            decisions.append(RowDecision(
                p.source_file, p.row_no, p.customer_name, "merge",
                ("同一销售、同一客户、不同应用点/产品 → 新增项目" if same_owner
                 else "不同销售出现同一客户 → 转交/协作判定，需主管确认归属"),
                p.customer_name_norm))
    return decisions


def quality_report(projects: list[ParsedProject], decisions: list[RowDecision]) -> dict:
    n = len(projects)
    def pct(x: int) -> str:
        return f"{x}/{n} ({x / n * 100:.0f}%)" if n else "0"
    return {
        "总行数": n,
        "唯一客户数": len({p.customer_name_norm for p in projects}),
        "阶段分布": dict(Counter(p.stage for p in projects)),
        "客户类型分布": dict(Counter(p.customer_type or "未识别" for p in projects)),
        "大区分布": dict(Counter(p.region_bucket for p in projects)),
        "销售分布": dict(Counter(p.owner for p in projects)),
        "缺失情况": {
            "联系人为空": pct(sum(1 for p in projects if not p.contact_name)),
            "应用点为空": pct(sum(1 for p in projects if not p.application_point)),
            "推荐产品为空": pct(sum(1 for p in projects if not p.products)),
            "信息渠道为空": pct(sum(1 for p in projects if p.source == "UNKNOWN")),
            "潜在年销售额为空": pct(sum(1 for p in projects if p.potential_amount is None)),
            "预计成交日期为空": pct(sum(1 for p in projects if p.next_follow_up is None)),
            "年用量为空": pct(sum(1 for p in projects if not p.annual_volume)),
        },
        "跟进记录": {
            "抽取条数": sum(len(p.interactions) for p in projects),
            "带阶段信号": sum(1 for p in projects for i in p.interactions if i["tags"]),
            "平均每客户": round(sum(len(p.interactions) for p in projects) / n, 1) if n else 0,
        },
        "导入决策": dict(Counter(d.disposition for d in decisions)),
        "警示最多的客户": sorted(
            [{"客户": p.customer_name, "行": p.row_no, "警示": p.warnings} for p in projects if p.warnings],
            key=lambda x: -len(x["警示"]))[:10],
    }


def run(paths: list[Path]) -> dict:
    all_projects: list[ParsedProject] = []
    per_file = {}
    for path in paths:
        ps = parse_file(path)
        per_file[path.name] = quality_report(ps, decide(ps))
        all_projects.extend(ps)
    combined = quality_report(all_projects, decide(all_projects))
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "files": per_file,
        "combined": combined,
        "cross_file_duplicates": [
            {"客户": k, "次数": v} for k, v in
            Counter(p.customer_name_norm for p in all_projects).items() if v > 1
        ],
        "rejects": [
            {"文件": d.source_file, "行": d.row_no, "客户": d.customer_name,
             "原因": d.reason}
            for d in decide(all_projects) if d.disposition == "review"
        ],
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="ETIA CRM Excel 导入解析（dry-run）")
    ap.add_argument("files", nargs="+", help="xlsx 路径，支持通配符")
    ap.add_argument("--out", default="out/import_report.json")
    args = ap.parse_args()
    paths: list[Path] = []
    for f in args.files:
        paths.extend(Path(p) for p in glob.glob(f))
    report = run(paths)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["combined"], ensure_ascii=False, indent=2))
    print(f"\n报告已写入 {out}")


if __name__ == "__main__":
    main()
