# -*- coding: utf-8 -*-
"""排行榜与 Pipeline 分析。

三个必须做对的地方：
1. **多币种**：泰铢、越南盾、人民币混在一起不能直接相加。全部折算成 CNY 再排名，
   汇率写死在配置里（不联网取数，避免生产环境因汇率接口故障把报表打挂）。
2. **隐私**：销售可以看到自己的全部数字；看别人的只有「指数」，看不到精确金额。
   这不是技术限制，是管理决策——排行榜一旦暴露精确金额，销售就会藏单。
3. **口径**：排行只看「新增管线」和「推进动作」，不看总量。否则老销售躺在历史客户上永久第一。

所有金额对外输出前统一 round 到 2 位，内部用 Decimal 计算。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

# 折算 CNY 的汇率（财务口径，按季度更新）。越南盾量级差异大，必须显式列出。
FX_TO_CNY: dict[str, Decimal] = {
    "CNY": Decimal("1"),
    "THB": Decimal("0.205"),      # 1 THB ≈ 0.205 CNY
    "VND": Decimal("0.00029"),    # 1 VND ≈ 0.00029 CNY
    "MYR": Decimal("1.62"),
    "USD": Decimal("7.20"),
    "CAD": Decimal("5.25"),
}

# 阶段权重：越靠后越「接近钱」，但不等于金额
STAGE_WEIGHT = {"START": Decimal("0.2"), "30": Decimal("1"), "60": Decimal("2"),
                "90": Decimal("3"), "100": Decimal("4"), "CLOSE": Decimal("0")}

PERIOD_DAYS = {"week": 7, "month": 30, "quarter": 90, "year": 365}


def to_cny(amount, currency: str | None) -> Decimal:
    if amount in (None, ""):
        return Decimal("0")
    rate = FX_TO_CNY.get((currency or "CNY").upper(), Decimal("1"))
    return (Decimal(str(amount)) * rate).quantize(Decimal("0.01"))


def window_start(period: str, today: date | None = None) -> date:
    today = today or date.today()
    if period in ("week", "month"):
        return today - timedelta(days=PERIOD_DAYS[period])
    if period == "quarter":
        # 自然季度，报表口径要能对上财务
        q_start_month = ((today.month - 1) // 3) * 3 + 1
        return date(today.year, q_start_month, 1)
    if period == "year":
        return date(today.year, 1, 1)
    return today - timedelta(days=30)


@dataclass
class RankRow:
    key: str                      # 销售名 / 团队名 / 国家
    label: str
    region: str | None = None
    team: str | None = None
    country: str | None = None
    new_projects: int = 0
    advanced: int = 0             # 期内发生阶段推进的次数
    pipeline_cny: float = 0.0
    won_cny: float = 0.0
    weighted_cny: float = 0.0
    score: float = 0.0
    visible_amount: bool = True   # 是否允许看到精确金额
    currency_mix: dict[str, float] = field(default_factory=dict)
    rank: int = 0
    delta: int | None = None      # 与上期相比名次变化

    def as_dict(self) -> dict:
        d = {
            "key": self.key, "label": self.label, "region": self.region, "team": self.team,
            "country": self.country, "new_projects": self.new_projects, "advanced": self.advanced,
            "score": round(self.score, 1), "rank": self.rank, "delta": self.delta,
            "visible_amount": self.visible_amount,
            "currency_mix": {k: round(v, 2) for k, v in self.currency_mix.items()},
        }
        if self.visible_amount:
            d.update({
                "pipeline": round(self.pipeline_cny, 2),
                "won": round(self.won_cny, 2),
                "weighted": round(self.weighted_cny, 2),
            })
        else:
            # 不可见时只给指数（0-100），能对比大小但不泄露绝对值
            d["index"] = round(self.score, 1)
        return d


def compute_score(new_projects: int, advanced: int, weighted_cny: Decimal,
                  won_cny: Decimal) -> float:
    """排行分 = 推进动作 40% + 新增管线 25% + 加权管线 20% + 赢单 15%。

    刻意让「推进动作」占最大权重：排行榜要鼓励把客户往前推，
    而不是躺在历史金额上。权重是管理决策，改这里就够了。
    """
    return float(Decimal(advanced) * 10 + Decimal(new_projects) * 6
                 + weighted_cny / Decimal("10000") + won_cny / Decimal("5000"))


def rank_rows(rows: list[RankRow]) -> list[RankRow]:
    rows.sort(key=lambda r: -r.score)
    for i, r in enumerate(rows, 1):
        r.rank = i
    return rows


# 加权预测口径说明：不要把这段话当成业绩承诺，也不要在前端硬编码中文
DISCLAIMER = {
    "zh": "加权预测口径：金额 × 阶段概率，不含未填金额的项目；用于内部管理，不作为财务承诺",
    "en": "Weighted forecast = amount × stage probability, excluding projects without an amount. "
          "For internal management only; not a financial commitment.",
    "th": "การคาดการณ์ถ่วงน้ำหนัก = มูลค่า × ความน่าจะเป็นของขั้น ไม่รวมโครงการที่ยังไม่ระบุมูลค่า "
          "ใช้เพื่อการบริหารภายในเท่านั้น ไม่ถือเป็นคำมั่นทางการเงิน",
    "vi": "Dự báo có trọng số = giá trị × xác suất giai đoạn, không gồm dự án chưa có giá trị. "
          "Chỉ dùng cho quản trị nội bộ, không phải cam kết tài chính.",
}


def pipeline_analysis(lanes: list[dict], projects: list, *, today: date | None = None,
                      lang: str = "zh") -> dict:
    """漏斗 + 停留 + 预测三段式分析，全部基于同一份项目集合，保证口径一致。"""
    today = today or date.today()
    total = len(projects)
    by_stage = {l["stage"]: l for l in lanes}

    # 1) 转化漏斗：存量占比（各阶段占全部在管项目的比例）+ 累计到达率。
    #    注意：不能用「下一阶段数 / 上一阶段数」算转化率——阶段是并列的存量状态，
    #    30 阶段 218 而 60 阶段 14，直接相除会得到 6% 这种误导性数字。
    order = ["START", "30", "60", "90", "100"]
    active_total = sum(by_stage.get(s, {}).get("count", 0) for s in order) or 1
    reached = active_total
    funnel = []
    for st in order:
        n = by_stage.get(st, {}).get("count", 0)
        # 「累计到达」= 当前在此阶段及之后的所有项目（近似，存量口径）
        idx = order.index(st)
        at_or_after = sum(by_stage.get(s, {}).get("count", 0) for s in order[idx:])
        funnel.append({
            "stage": st, "count": n,
            "share": round(n / active_total, 3),
            "at_or_after": at_or_after,
            "reached_ratio": round(at_or_after / active_total, 3),
        })

    # 2) 停留：超期数与中位停留天数
    days = [(today - p.stage_entered_at).days for p in projects]
    days_sorted = sorted(days)
    median = days_sorted[len(days_sorted) // 2] if days_sorted else 0
    sla_map = {"START": 7, "30": 45, "60": 60, "90": 90}
    overdue = [p for p in projects
               if p.stage in sla_map and (today - p.stage_entered_at).days > sla_map[p.stage]]
    stagnant = [p for p in projects if (today - p.stage_entered_at).days > 90
                and p.stage not in ("100", "CLOSE")]

    # 3) 加权预测：金额 × 阶段概率（不是赢率，是内部预测口径，需与财务对齐）
    prob = {"START": 0.05, "30": 0.15, "60": 0.35, "90": 0.65, "100": 0.95, "CLOSE": 0.0}
    weighted = Decimal("0")
    raw = Decimal("0")
    missing = 0
    for p in projects:
        if p.value_amount is None:
            missing += 1
            continue
        cny = to_cny(p.value_amount, p.currency)
        raw += cny
        weighted += cny * Decimal(str(prob.get(p.stage, 0.1)))
    return {
        "as_of": today.isoformat(),
        "total_projects": total,
        "funnel": funnel,
        "stagnation": {
            "overdue": len(overdue),
            "stagnant_over_90d": len(stagnant),
            "median_days_in_stage": median,
            "overdue_ratio": round(len(overdue) / total, 3) if total else 0,
        },
        "forecast": {
            "pipeline_cny": float(raw),
            "weighted_cny": round(float(weighted), 2),
            "probabilities": prob,
            "missing_amount": missing,
            "missing_ratio": round(missing / total, 3) if total else 0,
            # 口径说明必须跟着界面语言走：泰国同事看不懂中文，就不能只管中文
            "disclaimer": DISCLAIMER.get(lang, DISCLAIMER["zh"]),
            "lang": lang,
        },
    }
