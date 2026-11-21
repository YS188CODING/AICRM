# -*- coding: utf-8 -*-
"""租户配置加载：把"会因公司而变"的东西从代码里抽出来。

用法：
    from app.core.tenant import TENANT
    TENANT.name                      # 公司名
    TENANT.bu("LABEL").stage30       # 该业务线 30 阶段叫什么
    TENANT.stage_label("30")         # 阶段措辞
    TENANT.currency_of("TH")         # 泰国用 THB

设计取舍：
- 配置缺失时**不炸**，回落到内置默认值。一家公司配置文件写漏一项，
  不应该让整个系统起不来。
- 阶段 code 是硬契约（START/30/60/90/100/CLOSE），配置文件只能改 label，
  改 code 会被忽略并打印警告——否则阶段机会和数据对不上。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# ------------------------------------------------------------------ 默认值
# 这些是"任何公司都成立"的骨架，配置文件覆盖不了
STAGE_CODES = ["START", "30", "60", "90", "100", "CLOSE"]

DEFAULT_STAGES = {
    "START": ("线索", "Lead"),
    "30": ("验证中", "Validating"),
    "60": ("测试通过", "Passed"),
    "90": ("商务推进", "Commercial"),
    "100": ("已下单", "Won"),
    "CLOSE": ("关闭", "Closed"),
}


@dataclass
class BusinessUnit:
    code: str
    name: str
    name_en: str = ""
    currency: str = "CNY"
    stage30: str = "验证中"
    stage30_en: str = "validating"
    color: str = "#083090"
    sample_mode: str = ""          # SAMPLE / CONSULT，留空则由阶段机按行业规律推断


@dataclass
class Market:
    code: str
    name: str
    currency: str = "CNY"
    lang: str = "zh"


@dataclass
class Tenant:
    code: str = "default"
    name: str = "CRM"
    name_full: str = ""
    brand: dict = field(default_factory=dict)
    business_units: list[BusinessUnit] = field(default_factory=list)
    stages: dict = field(default_factory=dict)      # code -> (zh, en, meaning)
    close_reasons: list[tuple[str, str]] = field(default_factory=list)
    markets: list[Market] = field(default_factory=list)
    locales: list[str] = field(default_factory=lambda: ["zh", "en"])
    default_locale: str = "zh"
    customer_types: list[tuple[str, str, str]] = field(default_factory=list)
    pricing_key: str = "label_area"
    warnings: list[str] = field(default_factory=list)

    # -------------------------------------------------- 查询接口
    def bu(self, code: str | None) -> BusinessUnit | None:
        if not code:
            return None
        for b in self.business_units:
            if b.code == code:
                return b
        return None

    def bu_codes(self) -> list[str]:
        return [b.code for b in self.business_units]

    def stage_label(self, code: str, lang: str = "zh") -> str:
        pair = self.stages.get(code)
        if not pair:
            pair = DEFAULT_STAGES.get(code, (code, code))
        return pair[1] if lang == "en" and len(pair) > 1 and pair[1] else pair[0]

    def stage30_of(self, bu_code: str | None, lang: str = "zh") -> str:
        """某业务线的 30 阶段含义。KPI 卡片上显示的就是这句。"""
        b = self.bu(bu_code)
        if not b:
            return "、".join(
                (x.stage30_en if lang == "en" else x.stage30) for x in self.business_units
            ) or ("30" if lang != "en" else "30")
        return b.stage30_en if lang == "en" else b.stage30

    def currency_of(self, market_code: str | None) -> str:
        for m in self.markets:
            if m.code == (market_code or "").upper():
                return m.currency
        return "CNY"

    def type_label(self, code: str) -> str:
        for c, label, _ in self.customer_types:
            if c == code:
                return label
        return code


def _load_yaml(path: Path) -> dict:
    try:
        import yaml  # PyYAML
    except ImportError:
        # 没装 PyYAML 时用极简解析兜底：只支持两层 key: value，够读品牌/基础字段
        return _mini_yaml(path.read_text(encoding="utf-8"))
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _mini_yaml(text: str) -> dict:
    """无 PyYAML 时的降级解析：只为让服务起得来，不支持嵌套列表。"""
    out: dict = {}
    cur = None
    for line in text.splitlines():
        if not line.strip() or line.strip().startswith("#"):
            continue
        if line.startswith("  ") and cur and ":" in line:
            k, _, v = line.strip().partition(":")
            out.setdefault(cur, {})[k.strip()] = v.strip().strip('"\'')
        elif not line.startswith(" ") and ":" in line:
            k, _, v = line.partition(":")
            cur = k.strip() if not v.strip() else None
            if v.strip():
                out[k.strip()] = v.strip().strip('"\'')
    return out


def load_tenant(path: str | Path | None = None) -> Tenant:
    """读配置。找不到文件就用纯默认值，保证服务永远能起来。"""
    env = os.getenv("ETIA_CONFIG")
    candidates = [Path(p) for p in (path, env, "config/tenant.yaml") if p]
    cfg_path = next((p for p in candidates if p and p.exists()), None)
    t = Tenant()
    if cfg_path is None:
        t.warnings.append("未找到租户配置，使用内置默认值")
        return _apply_defaults(t)

    raw = _load_yaml(cfg_path)
    meta = raw.get("tenant") or {}
    t.code = meta.get("code") or t.code
    t.name = meta.get("name") or t.name
    t.name_full = meta.get("name_full") or t.name_full
    t.brand = raw.get("brand") or {}

    for b in raw.get("business_units") or []:
        if not b.get("code"):
            continue
        t.business_units.append(BusinessUnit(
            code=b["code"], name=b.get("name") or b["code"],
            name_en=b.get("name_en") or b.get("name") or b["code"],
            currency=b.get("currency") or "CNY",
            stage30=b.get("stage30") or "验证中",
            stage30_en=b.get("stage30_en") or b.get("stage30") or "validating",
            color=b.get("color") or "#083090",
            sample_mode=(b.get("sample_mode") or "").upper(),
        ))
        # 业务线自动补一个阶段措辞变量（前端 KPI 副标题用）
        t.stages.setdefault(f"__bu_{b['code']}", (b.get("stage30") or "", b.get("stage30_en") or ""))

    for s in raw.get("stages") or []:
        code = str(s.get("code") or "")
        if code not in STAGE_CODES:
            t.warnings.append(f"阶段 code {code!r} 不在契约内，已忽略（只能改 label）")
            continue
        t.stages[code] = (s.get("label") or code, s.get("label_en") or s.get("label") or code)

    for r in raw.get("close_reasons") or []:
        if r.get("code"):
            t.close_reasons.append((r["code"], r.get("label") or r["code"]))

    for m in raw.get("markets") or []:
        if m.get("code"):
            t.markets.append(Market(code=m["code"].upper(), name=m.get("name") or m["code"],
                                     currency=m.get("currency") or "CNY",
                                     lang=m.get("lang") or "zh"))

    t.locales = raw.get("locales") or t.locales
    t.default_locale = raw.get("default_locale") or t.default_locale

    for c in raw.get("customer_types") or []:
        if c.get("code"):
            t.customer_types.append((c["code"], c.get("label") or c["code"], c.get("note") or ""))

    t.pricing_key = (raw.get("pricing") or {}).get("key") or t.pricing_key
    return _apply_defaults(t)


def _apply_defaults(t: Tenant) -> Tenant:
    """补齐缺失项，保证下游拿到的对象永远完整。"""
    for code in STAGE_CODES:
        t.stages.setdefault(code, DEFAULT_STAGES[code])
    if not t.business_units:
        t.business_units.append(BusinessUnit(code="DEFAULT", name="默认业务线"))
    if not t.close_reasons:
        t.close_reasons = [
            ("NO_PRODUCT", "无匹配产品"), ("TEST_FAILED", "测试不通过"),
            ("PRICE", "价格"), ("LEAD_TIME", "交期"), ("MOQ", "起订量"),
            ("CANCELLED", "客户取消"),
        ]
    if not t.markets:
        t.markets.append(Market(code="CN", name="中国", currency="CNY", lang="zh"))
    if not t.customer_types:
        t.customer_types = [
            ("CONVERTER", "加工商", ""), ("END_USER", "终端", ""),
            ("CHANNEL", "渠道", ""), ("INTEGRATOR", "集成商", ""),
        ]
    return t


# 全局单例：进程启动时读一次
TENANT = load_tenant()


if __name__ == "__main__":
    import sys

    p = sys.argv[1] if len(sys.argv) > 1 else None
    tt = load_tenant(p)
    print(f"租户：{tt.name}（{tt.code}） {tt.name_full}")
    print(f"配置：{p or 'config/tenant.yaml'}")
    print(f"业务线：{[(b.code, b.name) for b in tt.business_units]}")
    for b in tt.business_units:
        print(f"  {b.code} 的 30 阶段 = {b.stage30}")
    print(f"阶段：{[tt.stage_label(c) for c in STAGE_CODES]}")
    print(f"市场：{[(m.code, m.currency) for m in tt.markets]}")
    print(f"语种：{tt.locales}")
    print(f"客户类型：{[x[1] for x in tt.customer_types]}")
    if tt.warnings:
        print("警告：", tt.warnings)
