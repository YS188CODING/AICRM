"""商机 / 拜访详情的「关键词 + 待结构化字段」抽取。

销售先自由书写，系统只做两件事：
1) 抽出关键词（用于主页概括、列表标签、后续检索）；
2) 抽出可能是结构化字段的片段（年用量、单价、账期、交期、良率、试样数量、竞品），
   只做「提示」，不自动写进字段——避免猜错口径。

规则全部可解释、可扩充；不做 LLM 猜测，缺省就是没有。
"""
from __future__ import annotations

import re
from typing import Iterable

# 关键词词典：canon -> 别名（正则片段，大小写不敏感）
_KW: dict[str, list[str]] = {
    "UV": [r"\buv\b", "紫外", "紫外固化", "光固化"],
    "固化": ["固化", "烘干", "照射"],
    "标签": ["标签", "标贴", "不干胶"],
    "薄膜": ["薄膜", "膜材", "基材"],
    "打样": ["打样", "试样", "寄样", "样品"],
    "测试": ["测试", "实测", "试产", "验证"],
    "良率": ["良率", "合格率"],
    "报价": ["报价", "报单价", "价格表"],
    "单价": ["单价", "降到", "降 %", "价格再"],
    "年用量": ["年用量", "年度用量", "全年用量"],
    "账期": ["账期", "月结", "赊账"],
    "预付": ["预付", "首付", "定金"],
    "交期": ["交期", "货期", "排产"],
    "框架": ["框架", "年度协议", "年度框架"],
    "复购": ["复购", "补单", "返单"],
    "竞品": ["brady", "avery", "zebra", "phoseon", "polyonics", "omnicure", "竞品", "对手"],
    "决策": ["拍板", "决策", "审批", "签字"],
    "产线": ["产线", "几号线", "试产线", "量产线"],
    "医疗": ["医疗", "医药", "药瓶", "输液"],
    "线缆": ["线缆", "电缆", "光纤"],
    "汽车": ["汽车", "内饰", "车灯"],
    "电子": ["pcb", "电子", "fpc", "线路板"],
}

# 结构化候选：名称 -> 正则（抓片段，不做单位换算）
_FACTS: dict[str, str] = {
    "年用量": r"(年用量|年度用量|全年用量)[^，。；\n]{0,20}",
    "单价": r"(单价|每个|每片|每米)[^，。；\n]{0,16}",
    "账期": r"(账期|月结|预付)[^，。；\n]{0,16}",
    "交期": r"(交期|货期)[^，。；\n]{0,16}",
    "良率": r"(良率|合格率)[^，。；\n]{0,12}",
    "试样": r"(试样|打样|寄样)[^，。；\n]{0,14}",
    "竞品": r"(Brady|Avery|Zebra|Phoseon|Polyonics|Omnicure|竞品|对手)[^，。；\n]{0,14}",
}


def extract_keywords(text: str | None, limit: int = 8) -> list[str]:
    """返回命中的规范关键词，按出现次数与靠前位置排序。"""
    if not text:
        return []
    low = text.lower()
    hits: list[tuple[str, int, int]] = []
    for canon, aliases in _KW.items():
        count = 0
        first = 10**6
        for a in aliases:
            for m in re.finditer(a, low):
                count += 1
                first = min(first, m.start())
        if count:
            hits.append((canon, count, first))
    hits.sort(key=lambda x: (-x[1], x[2]))
    return [h[0] for h in hits[:limit]]


def extract_facts(text: str | None) -> dict[str, str]:
    """返回可能是结构化字段的原始片段；只做提示，不写库。"""
    if not text:
        return {}
    out: dict[str, str] = {}
    for name, pat in _FACTS.items():
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            out[name] = m.group(0).strip()
    return out


def summarize(texts: Iterable[str | None], limit: int = 8) -> list[dict]:
    """多条详情的关键词汇总：返回 [{kw, count}]，用于主页概括。"""
    counter: dict[str, int] = {}
    for t in texts:
        for kw in extract_keywords(t):
            counter[kw] = counter.get(kw, 0) + 1
    rows = sorted(counter.items(), key=lambda x: (-x[1], x[0]))
    return [{"kw": k, "count": v} for k, v in rows[:limit]]
