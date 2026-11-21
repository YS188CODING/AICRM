# -*- coding: utf-8 -*-
"""
报价计算 —— 确定性纯函数，绝不经 LLM。

LABEL：元/㎡ × 门幅(m) × 长度(m) → 卷价，叠加阶梯量价、刀模费、加急费
UV   ：LIST PRICE（按型号+配置） + 配件 + 服务费，按币种与税率换算

设计约束：
1. 所有金额用 Decimal，禁止 float 累加（报价单差一分钱客户都会问）
2. 规则外置到 rules.yaml，改价不改代码
3. 输出必须带完整算式（explain），销售能逐行核对

自检：python -m app.pricing.label_quote
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from enum import Enum
from pathlib import Path

try:
    import yaml
except ImportError:  # 允许无 pyyaml 时用内置默认值跑测试
    yaml = None


def D(x) -> Decimal:
    return x if isinstance(x, Decimal) else Decimal(str(x))


def money(x: Decimal, cur: str = "CNY") -> str:
    q = D(x).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{cur} {q:,.2f}"


# ---------------------------------------------------------------- LABEL

@dataclass
class LabelPriceRule:
    """一种材料的报价规则：整卷按平米计价，散料按片/卷，阶梯量价"""
    product_code: str
    unit_price_per_sqm: Decimal          # 元/㎡
    width_options_mm: list[int]          # 可切门幅
    moq_sqm: Decimal = D(100)            # 起订面积
    tiers: list[dict] = field(default_factory=list)   # [{"min_sqm": 1000, "price": 66}]
    die_cost: Decimal = D(0)             # 刀模费（一次性）
    currency: str = "CNY"


@dataclass
class LabelQuoteLine:
    label: str
    formula: str
    amount: Decimal


@dataclass
class LabelQuote:
    product_code: str
    width_mm: int
    length_m: Decimal
    rolls: int
    area_sqm: Decimal
    unit_price: Decimal
    lines: list[LabelQuoteLine]
    total: Decimal
    currency: str
    warnings: list[str] = field(default_factory=list)

    def render(self) -> str:
        out = [f"【{self.product_code}】{self.width_mm}mm × {self.length_m}m × {self.rolls} 卷",
               f"计价面积 {self.area_sqm} ㎡，单价 {self.unit_price} 元/㎡"]
        out += [f"  └ {l.label}：{l.formula} = {money(l.amount, self.currency)}" for l in self.lines]
        out.append(f"  合计：{money(self.total, self.currency)}")
        out += [f"  ⚠ {w}" for w in self.warnings]
        return "\n".join(out)


def pick_tier(area_sqm: Decimal, tiers: list[dict], base: Decimal) -> tuple[Decimal, str]:
    """阶梯量价：面积越大单价越低。未命中任何阶梯则用基础价。"""
    cand = [t for t in tiers if area_sqm >= D(t["min_sqm"])]
    if not cand:
        return base, "基础价"
    best = max(cand, key=lambda t: D(t["min_sqm"]))
    return D(best["price"]), f"阶梯价（≥{best['min_sqm']}㎡）"


def quote_label(rule: LabelPriceRule, *, width_mm: int, length_m, rolls: int = 1,
                need_die: bool = False) -> LabelQuote:
    width_mm = int(width_mm)
    length_m = D(length_m)
    rolls = int(rolls)
    warnings: list[str] = []

    if width_mm not in rule.width_options_mm:
        # 不硬拒绝：给出最接近的可切门幅，由销售确认（避免因门幅写错卡住流程）
        near = min(rule.width_options_mm, key=lambda w: abs(w - width_mm))
        warnings.append(f"门幅 {width_mm}mm 不在标准门幅 {rule.width_options_mm} 内，"
                        f"已按最接近的 {near}mm 估算，请与生产确认可切性")

    area = (D(width_mm) / D(1000)) * length_m * rolls
    unit, tier_label = pick_tier(area, rule.tiers, rule.unit_price_per_sqm)
    material = (area * unit).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    lines = [LabelQuoteLine("材料费", f"{area}㎡ × {unit}元/㎡ [{tier_label}]", material)]
    if need_die and rule.die_cost:
        lines.append(LabelQuoteLine("刀模费（一次性）", f"固定 {rule.die_cost} 元", rule.die_cost))
    total = sum((l.amount for l in lines), D(0))

    if area < rule.moq_sqm:
        warnings.append(f"计价面积 {area}㎡ 低于起订量 {rule.moq_sqm}㎡，需按 MOQ 计价或议价")
    return LabelQuote(rule.product_code, width_mm, length_m, rolls, area, unit,
                      lines, total, rule.currency, warnings)


# ---------------------------------------------------------------- UV SYSTEM

class Currency(str, Enum):
    CNY = "CNY"
    USD = "USD"
    THB = "THB"
    VND = "VND"


@dataclass
class UvProduct:
    model: str
    list_price: Decimal
    currency: Currency = Currency.USD
    options: dict[str, Decimal] = field(default_factory=dict)   # 配置项加价
    accessories: dict[str, Decimal] = field(default_factory=dict)


@dataclass
class UvQuote:
    model: str
    lines: list[LabelQuoteLine]
    subtotal: Decimal
    tax: Decimal
    total: Decimal
    currency: str
    warnings: list[str] = field(default_factory=list)

    def render(self) -> str:
        out = [f"【{self.model}】"]
        out += [f"  └ {l.label}：{l.formula} = {money(l.amount, self.currency)}" for l in self.lines]
        out.append(f"  小计 {money(self.subtotal, self.currency)}　税 {money(self.tax, self.currency)}"
                   f"　合计 {money(self.total, self.currency)}")
        out += [f"  ⚠ {w}" for w in self.warnings]
        return "\n".join(out)


# 示例汇率与税率表，生产环境应来自 core/fx.py 的每日汇率缓存
FX = {("USD", "CNY"): D("7.20"), ("USD", "THB"): D("35.8"), ("USD", "VND"): D("25400")}
TAX_RATE = {"CNY": D("0.13"), "USD": D("0"), "THB": D("0.07"), "VND": D("0.10")}


def quote_uv(prod: UvProduct, *, selected_options: list[str] | None = None,
             selected_accessories: list[str] | None = None,
             target_currency: Currency | None = None,
             discount: Decimal = D(0)) -> UvQuote:
    selected_options = selected_options or []
    selected_accessories = selected_accessories or []
    warnings: list[str] = []
    lines: list[LabelQuoteLine] = [
        LabelQuoteLine("List Price", f"{prod.model} 标准配置", prod.list_price)
    ]
    for opt in selected_options:
        if opt not in prod.options:
            warnings.append(f"配置项 {opt} 不存在，已忽略")
            continue
        lines.append(LabelQuoteLine(f"配置：{opt}", "选项加价", prod.options[opt]))
    for acc in selected_accessories:
        if acc not in prod.accessories:
            warnings.append(f"配件 {acc} 不存在，已忽略")
            continue
        lines.append(LabelQuoteLine(f"配件：{acc}", "配件价", prod.accessories[acc]))

    subtotal = sum((l.amount for l in lines), D(0))
    if discount:
        cut = (subtotal * D(discount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        lines.append(LabelQuoteLine("折扣", f"{D(discount)*100}% 折让", -cut))
        subtotal -= cut

    cur = target_currency or prod.currency
    if cur != prod.currency:
        rate = FX.get((prod.currency.value, cur.value))
        if rate is None:
            raise ValueError(f"缺少汇率 {prod.currency.value}→{cur.value}，请先在 core/fx.py 配置")
        converted = (subtotal * rate).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        lines.append(LabelQuoteLine("汇率换算", f"× {rate}", converted - subtotal))
        subtotal = converted

    tax = (subtotal * TAX_RATE.get(cur.value, D(0))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    total = subtotal + tax
    if cur.value in ("THB", "VND"):
        warnings.append("目标币种为泰铢/越南盾，报价需注明价格有效期（建议 15 天）")
    return UvQuote(prod.model, lines, subtotal, tax, total, cur.value, warnings)


# ---------------------------------------------------------------- 自检

if __name__ == "__main__":
    # 真实场景回归：某客户表里 E-2712 抗静电材料 150mm*500m 单价 58 元/平
    rule = LabelPriceRule(
        product_code="E-2712", unit_price_per_sqm=D("58"),
        width_options_mm=[150, 200, 254, 280],
        moq_sqm=D("100"), tiers=[{"min_sqm": 1000, "price": 52}, {"min_sqm": 3000, "price": 48}],
    )
    print(quote_label(rule, width_mm=150, length_m=500, rolls=1).render())
    print()
    # 汇凯案例：E-2310 硫化标签 980mm × 300m，1000 平订货价 66 元/平
    rule2 = LabelPriceRule(
        product_code="E-2310", unit_price_per_sqm=D("95"),
        width_options_mm=[980], moq_sqm=D("300"),
        tiers=[{"min_sqm": 1000, "price": 66}],
    )
    print(quote_label(rule2, width_mm=980, length_m=300, rolls=1).render())
    print()
    omnicure = UvProduct(
        model="OmniCure S2000 Elite", list_price=D("6800"), currency=Currency.USD,
        options={"UV LED 头": D("2400")}, accessories={"备用灯管 012-68000R": D("580")},
    )
    print(quote_uv(omnicure, selected_options=["UV LED 头"],
                   selected_accessories=["备用灯管 012-68000R"],
                   target_currency=Currency.CNY).render())
