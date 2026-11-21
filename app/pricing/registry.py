# -*- coding: utf-8 -*-
"""
定价算法注册表 —— 让「用哪套算法」成为配置项。

为什么要有这层：
    标签材料按平米报价，模具钢按公斤报价，设备按 LIST PRICE + 配置报价。
    这三种算法都是确定的纯函数，差别只在「输入什么、怎么算」。
    把它们注册成 key，租户配置里写 `pricing.key: steel_weight` 就切换算法，
    不需要改任何调用方代码。

设计约束（与 stage_machine 同一条纪律）：
    - 算法本身是纯函数，不碰数据库、不碰 LLM
    - 注册表只认 key，不认公司名。禁止 `if tenant == "恒达": ...`
    - 找不到 key 时**降级**到 default，不抛异常，但要在 warnings 里留痕

自检：python -m app.pricing.registry
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Callable

D = lambda x: x if isinstance(x, Decimal) else Decimal(str(x))


def money(x: Decimal, cur: str = "CNY") -> str:
    q = D(x).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{cur} {q:,.2f}"


# ------------------------------------------------------------------ 结果结构
# 所有算法都返回这一个结构，界面只认它，不认算法细节。
@dataclass
class PriceLine:
    label: str
    formula: str
    amount: Decimal


@dataclass
class PriceResult:
    key: str                                  # 用的哪套算法
    title: str                                # 报价单标题行，如「E-2712 150mm × 500m × 1 卷」
    lines: list[PriceLine] = field(default_factory=list)
    total: Decimal = D(0)
    currency: str = "CNY"
    warnings: list[str] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)   # 中间量（面积/重量），供界面展示

    def render(self) -> str:
        out = [f"【{self.title}】算法 {self.key}"]
        out += [f"  └ {l.label}：{l.formula} = {money(l.amount, self.currency)}" for l in self.lines]
        out.append(f"  合计：{money(self.total, self.currency)}")
        out += [f"  ⚠ {w}" for w in self.warnings]
        return "\n".join(out)


class PriceError(ValueError):
    """参数缺失/非法。API 层转 400，把 message 直接给销售看。"""


# ------------------------------------------------------------------ 算法一：按面积（卷材）
def price_by_area(*, unit_price, width_mm, length_m, rolls: int = 1,
                  moq_area=None, tiers: list[dict] | None = None,
                  die_cost=0, currency: str = "CNY", **_ignored) -> PriceResult:
    """
    卷材：单价 × 门幅 × 长度 × 卷数。
    阶梯价：面积越大单价越低，取满足条件里门槛最高的那一档。
    """
    if not unit_price:
        raise PriceError("缺少单价（元/㎡），无法按面积报价")
    if not width_mm or not length_m:
        raise PriceError("缺少门幅或长度，无法算面积")

    warnings: list[str] = []
    width_mm, length_m, rolls = int(width_mm), D(length_m), int(rolls or 1)
    # 负数一定是手误（多打一个减号、或者复制了带负号的表格），负面积算出负报价比报错更危险
    if width_mm <= 0 or length_m <= 0 or rolls <= 0:
        raise PriceError(f"门幅/长度/卷数必须为正数（当前 {width_mm}mm、{length_m}m、{rolls} 卷）")
    area = (D(width_mm) / D(1000)) * length_m * rolls

    unit, tier_label = D(unit_price), "基础价"
    for t in sorted(tiers or [], key=lambda x: D(x["min_sqm"]), reverse=True):
        if area >= D(t["min_sqm"]):
            unit, tier_label = D(t["price"]), f"阶梯价（≥{t['min_sqm']}㎡）"
            break

    lines = [PriceLine("材料费", f"{area}㎡ × {unit} 元/㎡ [{tier_label}]", area * unit)]
    if die_cost:
        lines.append(PriceLine("刀模费（一次性）", f"固定 {die_cost}", D(die_cost)))

    total = sum((l.amount for l in lines), D(0))
    if moq_area and area < D(moq_area):
        warnings.append(f"计价面积 {area}㎡ 低于起订量 {moq_area}㎡，需按 MOQ 计价或议价")

    return PriceResult(
        key="label_area", title=f"{width_mm}mm × {length_m}m × {rolls} 卷",
        lines=lines, total=total, currency=currency, warnings=warnings,
        meta={"area_sqm": str(area), "unit_price": str(unit), "tier": tier_label},
    )


# ------------------------------------------------------------------ 算法二：按重量（钢材/型材）
def price_by_weight(*, unit_price, part_weight_kg, qty: int = 1,
                    material_loss=0.03, process_fee=0, currency: str = "CNY",
                    **_ignored) -> PriceResult:
    """
    模架/模胚：单价（元/kg）× 成品单重 × 数量 × (1 + 损耗率)。
    损耗率默认 3%（下料、铣面、热处理变形），可配置。
    """
    if not unit_price:
        raise PriceError("缺少单价（元/kg），无法按重量报价")
    if not part_weight_kg:
        raise PriceError("缺少单重（kg），无法按重量报价")

    warnings: list[str] = []
    qty = int(qty or 1)
    if D(part_weight_kg) <= 0 or qty <= 0:
        raise PriceError(f"单重与数量必须为正数（当前 {part_weight_kg}kg、{qty} 件）")
    net = D(part_weight_kg) * qty
    loss = D(material_loss)
    gross = net * (D(1) + loss)
    material = gross * D(unit_price)

    lines = [PriceLine("材料费", f"{net}kg × {qty} 件 × (1+{loss*100}% 损耗) = {gross}kg"
                               f" × {unit_price} 元/kg", material)]
    if process_fee:
        lines.append(PriceLine("加工费", f"固定 {process_fee}", D(process_fee)))
    total = sum((l.amount for l in lines), D(0))

    if loss > D("0.08"):
        warnings.append(f"损耗率 {loss*100}% 偏高，确认是否含试模料")
    if net < D(50):
        warnings.append("单重偏小，确认单位是否为 kg（是否误填成 g）")

    return PriceResult(
        key="steel_weight", title=f"{part_weight_kg}kg × {qty} 件",
        lines=lines, total=total, currency=currency, warnings=warnings,
        meta={"net_weight_kg": str(net), "gross_weight_kg": str(gross)},
    )


# ------------------------------------------------------------------ 算法三：LIST PRICE（设备）
def price_by_list(*, list_price, options: dict | None = None,
                  selected: list[str] | None = None, discount=0,
                  tax_rate=0, currency: str = "CNY", **_ignored) -> PriceResult:
    """
    设备：目录价 + 配置项加价 − 折扣 + 税。
    选项不存在时不静默吞掉，写进 warnings——销售最容易错的就是型号后缀。
    """
    if not list_price:
        raise PriceError("缺少 LIST PRICE，无法按目录价报价")

    warnings: list[str] = []
    lines = [PriceLine("List Price", "标准配置", D(list_price))]
    opts = options or {}
    for k in selected or []:
        if k not in opts:
            warnings.append(f"配置项「{k}」不在型号选项表内，已忽略，请核对后缀")
            continue
        lines.append(PriceLine(f"配置：{k}", "选项加价", D(opts[k])))

    sub = sum((l.amount for l in lines), D(0))
    if discount:
        cut = (sub * D(discount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        lines.append(PriceLine("折扣", f"{D(discount)*100}% 折让", -cut))
        sub -= cut
    if tax_rate:
        tax = (sub * D(tax_rate)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        lines.append(PriceLine("税", f"{D(tax_rate)*100}%", tax))
        sub += tax

    return PriceResult(
        key="list_price", title="标准配置 + 选项",
        lines=lines, total=sum((l.amount for l in lines), D(0)),
        currency=currency, warnings=warnings,
    )


# ------------------------------------------------------------------ 注册表
REGISTRY: dict[str, Callable[..., PriceResult]] = {
    "label_area": price_by_area,
    "steel_weight": price_by_weight,
    "list_price": price_by_list,
}

DEFAULT_KEY = "label_area"

# 每种算法要哪些入参——界面据此生成表单，不用为每个租户写一套报价格式
REQUIRED_PARAMS: dict[str, list[dict]] = {
    "label_area": [
        {"name": "unit_price", "label": "单价（元/㎡）", "type": "number", "required": True},
        {"name": "width_mm", "label": "门幅（mm）", "type": "number", "required": True},
        {"name": "length_m", "label": "长度（m）", "type": "number", "required": True},
        {"name": "rolls", "label": "卷数", "type": "number", "default": 1},
        {"name": "moq_area", "label": "起订面积（㎡）", "type": "number"},
        {"name": "die_cost", "label": "刀模费", "type": "number"},
    ],
    "steel_weight": [
        {"name": "unit_price", "label": "单价（元/kg）", "type": "number", "required": True},
        {"name": "part_weight_kg", "label": "单重（kg）", "type": "number", "required": True},
        {"name": "qty", "label": "数量", "type": "number", "default": 1},
        {"name": "material_loss", "label": "损耗率", "type": "number", "default": 0.03},
        {"name": "process_fee", "label": "加工费", "type": "number"},
    ],
    "list_price": [
        {"name": "list_price", "label": "LIST PRICE", "type": "number", "required": True},
        {"name": "discount", "label": "折扣（0.1=九折）", "type": "number"},
        {"name": "tax_rate", "label": "税率", "type": "number"},
    ],
}


def resolve(key: str | None) -> tuple[Callable[..., PriceResult], list[str]]:
    """按 key 取算法。不认识的 key 降级到默认，但不静默——返回警告。"""
    if not key:
        return REGISTRY[DEFAULT_KEY], []
    fn = REGISTRY.get(key)
    if fn is None:
        return REGISTRY[DEFAULT_KEY], [
            f"定价算法 {key!r} 未实现，已降级为 {DEFAULT_KEY}，请检查租户配置 pricing.key"
        ]
    return fn, []


def required_of(key: str) -> list[str]:
    """该算法缺哪几个必填参数。缺了就报"缺什么"，不要抛 TypeError 让前端看 500。"""
    return [p["name"] for p in REQUIRED_PARAMS.get(key, []) if p.get("required")]


def quote(key: str | None, **params) -> PriceResult:
    fn, warns = resolve(key)
    k = _key_of(fn)
    # 空串等于没填：销售在手机上清空输入框后提交的常常是 ""，不是 missing
    clean = {n: v for n, v in params.items() if v not in ("", None)}
    missing = [n for n in required_of(k) if n not in clean]
    if missing:
        labels = {p["name"]: p["label"] for p in REQUIRED_PARAMS.get(k, [])
                  if p.get("required")}
        raise PriceError("缺少必填参数：" + "、".join(labels.get(m, m) for m in missing))
    res = fn(**clean)
    res.warnings = warns + res.warnings
    return res


def _key_of(fn: Callable[..., PriceResult]) -> str:
    for k, f in REGISTRY.items():
        if f is fn:
            return k
    return DEFAULT_KEY


def catalog() -> list[dict]:
    return [
        {"key": k, "params": REQUIRED_PARAMS.get(k, [])}
        for k in REGISTRY
    ]


if __name__ == "__main__":
    print(quote("label_area", unit_price="58", width_mm=150, length_m=500, rolls=1,
                moq_area="100", tiers=[{"min_sqm": 1000, "price": "52"}]).render())
    print()
    print(quote("steel_weight", unit_price="8.6", part_weight_kg="820", qty=2,
                material_loss="0.03", process_fee="1200").render())
    print()
    print(quote("list_price", list_price="6800", options={"UV LED 头": "2400"},
                selected=["UV LED 头", "不存在的选项"], discount="0.1", tax_rate="0.13",
                currency="USD").render())
    print()
    print(quote("nonsense_key", unit_price="10", width_mm=100, length_m=100).render())
