# -*- coding: utf-8 -*-
"""三个 AI Agent：拜访记录、拜访计划、新商机。

共同约定（和 gateway 的铁律一致）：
- 全部只产出草稿，返回 draft + evidence + confidence，绝不直接写库、绝不改阶段；
- 每条字段都带 evidence（来自原文哪一句），销售一眼能判断 AI 有没有乱编；
- 未配置模型时走规则回退，功能可用但置信度标低，UI 上会显示「规则模式」。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.ai import lang
from app.ai.gateway import LLMGateway, llm

VISIT_SYSTEM = """你是 ETIA（工业标签材料与 UV 固化设备）的销售助理。
输入是销售在客户现场用语音说的一段话（可能是中文/英文/泰文/越南文混说，转写可能有错别字）。
要求：
1. 先判断这段话主要讲什么语言，输出 lang（zh/en/th/vi）。
2. 输出中文摘要 summary（老板看中文，所以无论原文什么语言都要给中文）。
3. 抽取结构化字段，抽不到就返回 null，绝对不要编造：
   - contact_role: 本次见的对方角色（技术/采购/老板/生产/品质）
   - application_point: 客户工况（温度、化学品、基材、灭菌方式等）
   - competitor: 客户现在用谁的料/设备
   - sample: {product, quantity, unit, sent_at} 送样信息
   - volume: {quantity, unit, period} 用量
   - price: {amount, currency, unit} 价格
   - next_action: 下一步动作（一句话）
   - next_date: 下次跟进日期 YYYY-MM-DD
   - stage_signal: 这段话支持推进到哪个阶段，枚举 START/30/60/90/100/CLOSE/null
   - close_reason: 若判为 CLOSE，给 PRICE/TECH/NO_FIT/MOQ/COMPETITOR/NO_BUDGET/NO_RESPONSE/OTHER
   - tags: 3-6 个标签
4. 每个字段附 evidence 字段（原文中的依据短句），无依据则 evidence 为 null。
5. 不要给报价建议，不要判断能否成交。
只返回 JSON，不要多余文字。"""

PLAN_SYSTEM = """你是 ETIA 的销售经理助理，帮销售安排本周拜访。
输入是候选客户列表（含阶段、停留天数、金额、最后联系时间）和销售的工作语言。
要求：
1. 选 5 家，按优先级排序，给出每家：
   - account / project_id
   - why: 为什么是它（用规则依据，不要空话）
   - goal: 本次拜访要拿到什么（可验收的结果，如「拿到 3 个工况参数」「定下试单数量」）
   - questions: 3-5 个具体提问，围绕工况、用量、决策链、竞品、时间表
   - risk: 这次可能卡在哪
2. 提问清单用销售的工作语言写（lang 字段），goal/why 用中文。
3. 不要承诺价格、不要承诺交期。
只返回 JSON：{"lang":"...","items":[...],"route_note":"路线或时间安排建议"}"""

LEAD_SYSTEM = """你是 ETIA 的线索录入助手。
输入是销售或市场部的一段口语描述（可能是展会名片、电话、线上询盘），可能多语言。
要求输出 JSON：
- account_name: 公司名（抽不到返回 null，不要猜）
- country: 两位国家代码（CN/TH/VN/MY/US/CA…）
- business_unit: LABEL 或 UV_SYSTEM
- customer_type: CONVERTER/CHANNEL/END_USER/INTEGRATOR/UNKNOWN
- contact_name / contact_phone / contact_email
- application_point: 工况描述
- source: EXPO/ONLINE/REFERRAL/EXISTING/COLD_CALL
- value_amount / currency: 若原文提到金额
- summary_zh: 中文摘要
- missing: 还缺哪些必填字段（数组）
- next_action: 建议的第一步动作
只返回 JSON。"""


@dataclass
class AgentResult:
    agent: str
    lang: str
    lang_confidence: float
    draft: dict = field(default_factory=dict)
    evidence: dict = field(default_factory=dict)
    confidence: float = 0.0
    degraded: bool = True
    notes: list[str] = field(default_factory=list)
    model: str = "rule-based"

    def as_dict(self) -> dict:
        return {
            "agent": self.agent,
            "lang": self.lang,
            "lang_confidence": round(self.lang_confidence, 2),
            "draft": self.draft,
            "evidence": self.evidence,
            "confidence": round(self.confidence, 2),
            "degraded": self.degraded,
            "notes": self.notes,
            "model": self.model,
        }


def _rule_visit(text: str, known_competitors: list[str]) -> AgentResult:
    """无模型时的确定性回退：只抽能百分之百对上的东西，抽不到就留 null。"""
    lg = lang.detect_language(text)
    sig = lang.stage_signals(text, lg.code)
    amounts = lang.extract_amounts(text)
    volume = _volume(text)
    comp = _competitor(text, known_competitors)
    close_key = lang.guess_close_reason(text) if "CLOSE" in sig else None

    # 阶段建议：取最靠前的信号（越靠后越重要）
    order = ["CLOSE", "100", "90", "60", "30"]
    stage_signal = next((s for s in order if s in sig), None)

    draft = {
        "summary": text.strip()[:200],
        "contact_role": _role(text),
        "application_point": _application(text),
        "competitor": comp,
        "sample": _sample(text),
        "volume": volume if _has_period(text) else None,
        "price": amounts[0] if amounts else None,
        "next_action": _next_action(text),
        "next_date": _date(text),
        "stage_signal": stage_signal,
        "close_reason": close_key,
        "tags": sorted({k for k, v in sig.items()}) or [],
    }
    evidence = {k: _evidence(text, v) for k, v in draft.items()
                if v and k not in ("tags", "summary")}
    # 阶段信号单独取证：命中的那个词所在子句
    if stage_signal:
        words = sig.get(stage_signal) or []
        hits = [c for c in _clauses(text) if any(w.lower() in c.lower() for w in words)]
        if hits:
            evidence["stage_signal"] = min(hits, key=len)[:90]
    if draft["volume"]:
        hits = [c for c in _clauses(text) if _has_period(c)]
        if hits:
            evidence["volume"] = min(hits, key=len)[:90]
    if draft["sample"] and not evidence.get("sample"):
        hits = [c for c in _clauses(text) if any(k in c for k in ["样品", "送样", "寄样", "sample"])]
        if hits:
            evidence["sample"] = min(hits, key=len)[:90]
    filled = sum(1 for v in draft.values() if v not in (None, [], {}))
    return AgentResult(
        agent="visit_note", lang=lg.code, lang_confidence=lg.confidence,
        draft=draft, evidence=evidence,
        confidence=round(min(0.55, 0.12 * filled), 2),
        degraded=True, notes=["规则模式：只抽取明确出现的字段，未做语义归纳",
                              f"语言判定依据：{'; '.join(lg.signals)}"],
    )


# 竞品品牌词表：默认从配置读（COMPETITOR_BRANDS，逗号分隔），
# 也可以在项目上记录 competitor 后，由项目上下文补充——不要硬编码在代码里，
# 因为每个市场（中国/泰国/越南）的对手都不一样，硬编码必然过时。
def _brand_pool(known: list[str] | None) -> list[str]:
    import os
    env = [x.strip() for x in os.getenv("COMPETITOR_BRANDS", "").split(",") if x.strip()]
    return list(dict.fromkeys([k for k in (known or []) if k] + env))


# 通用句式：抽「用的是 XX」后面的品牌词。
# 难点是中文没有空格，所以分两步：先按句式切出候选片段，再切到第一个非品牌字为止。
# 长词必须排在前面，否则「现在用」会先匹配掉，把「的是」留给品牌名
# 泰语没有词间空格，"แบรนด์หลานไท"（品牌 A）会整段粘在一起，
# 所以除了「ใช้ของ」还要单独认「แบรนด์」前缀
_LEAD_PAT = re.compile(
    r"(?:用的是|用的|现在用的是|现在用|目前用的是|目前用|using|ใช้ของ|แบรนด์|ยี่ห้อ|đang dùng)\s*")
_STOP_CHARS = set("的料材胶标设膜纸和跟与及，。；;,. ")
# 品牌名后面常跟的这些字，出现即截断
_STOP_WORDS = ["的料", "的材料", "的标签", "的设备", "的胶", "的膜", "的纸", "产品",
               "牌", "家", "那边", "东西", "材料", "设备", "料"]


# 泛称不是品牌。抽取到这些词等于没抽取，必须留 null 让人工去问，
# 否则中文摘要里会出现「现用 竞争对手」这种没有信息量的句子。
_GENERIC_NON_BRAND = {
    # 中文
    "我们", "他们", "这个", "那个", "其他", "别家", "国产", "进口", "竞争对手", "对手",
    "别人", "同行", "以前", "现在", "原来", "之前", "这家", "那家", "一些小厂", "小厂",
    # 泰语（คู่แข่ง=竞争对手, อื่น=其他, เรา=我们, เขา=他们, เจ้าเดิม=原来那家）
    "คู่แข่ง", "อื่น", "อื่นๆ", "เรา", "เขา", "เจ้าเดิม", "ของเขา", "รายอื่น",
    # 越南语（đối thủ=对手, khác=其他, họ=他们, chúng tôi=我们）
    "đối thủ", "khác", "họ", "chúng tôi", "bên kia", "hãng khác",
    # 英语
    "competitor", "others", "other", "them", "us", "theirs", "someone",
}


def _competitor(text: str, known: list[str]) -> str | None:
    """客户现用品牌：词表优先（长词优先），其次按句式抽片段。"""
    pool = _brand_pool(known)
    low = text.lower()
    for brand in sorted(pool, key=len, reverse=True):
        if brand.lower() in low:
            return brand
    for m in _LEAD_PAT.finditer(text):
        rest = text[m.end():]
        # 截断到第一个停顿词
        cut = len(rest)
        for w in _STOP_WORDS:
            i = rest.find(w)
            if 0 <= i < cut:
                cut = i
        cand = rest[:cut].strip()
        # 再按标点/空格切一次
        cand = re.split(r"[\s，。；;,.]", cand)[0] if cand else ""
        cand = re.sub(r"^(?:的是|是|了|的|ของ|cuả)", "", cand).strip()
        # 泛称一律不认，宁可留空让人工补
        if cand.lower() in _GENERIC_NON_BRAND:
            continue
        if 2 <= len(cand) <= 14 and cand not in _GENERIC_NON_BRAND:
            return cand
    return None


def _role(text: str) -> str | None:
    for k, v in [("采购", "采购"), ("老板", "老板"), ("总经理", "老板"), ("技术", "技术"),
                 ("工程师", "技术"), ("品质", "品质"), ("生产", "生产"), ("车间", "生产"),
                 ("purchasing", "采购"), ("boss", "老板"), ("engineer", "技术"),
                 ("ผู้จัดการ", "老板"), ("จัดซื้อ", "采购"), ("kỹ thuật", "技术"), ("mua hàng", "采购")]:
        if k in text.lower():
            return v
    return None


APP_KEYS = ["℃", "°C", "°c", "度", "-80", "200", "300", "回流焊", "液氮", "酸碱", "清洗",
            "耐候", "灭菌", "户外", "低温", "高温", "degree", "chemical", "ตารางเมตร",
            "สารเคมี", "อุณหภูมิ", "hóa chất", "nhiệt độ"]


def _clauses(text: str) -> list[str]:
    """按标点和连接词切子句，保留原文用词，便于做 evidence。"""
    parts = re.split(r"[。.;；\n，,]|(?:然后|接着|另外|还有|以及|但是|不过)", text)
    return [p.strip() for p in parts if p and p.strip()]


def _application(text: str) -> str | None:
    """工况：挑含温度/化学品/材料特征的最短子句（最短往往最精准）。"""
    cands = [c for c in _clauses(text) if any(k in c.lower() for k in APP_KEYS)]
    return min(cands, key=len)[:80] if cands else None


def _volume(text: str) -> dict | None:
    """只从带周期词的子句里取用量，避免把"送 300 平样品"误判为月用量。"""
    for cl in _clauses(text):
        if _has_period(cl):
            v = lang.extract_volume(cl)
            if v:
                return v
    return None


def _has_period(text: str) -> bool:
    """用量必须带周期词（月/年/month/เดือน/năm），否则只是这次送样数量。"""
    low = text.lower()
    return any(k in low for k in ["每月", "月用", "年用", "每年", "/月", "per month",
                                  "monthly", "ต่อเดือน", "mỗi tháng", "hàng tháng"])


def _sample(text: str) -> dict | None:
    if not any(k in text for k in ["送样", "寄样", "样品", "sample", "ตัวอย่าง", "mẫu"]):
        return None
    q = re.search(r"(\d+(?:\.\d+)?)\s*(㎡|平米|平|卷|pcs|张|片|m2|ตารางเมตร)", text)
    return {"product": None,
            "quantity": float(q.group(1)) if q else None,
            "unit": q.group(2) if q else None,
            "sent_at": _date(text)}


def _next_action(text: str) -> str | None:
    m = re.search(r"(下周|明天|后天|本周)[^。.;；\n]{0,20}", text)
    if m:
        return m.group(0).strip()
    for kw in ["安排", "跟进", "报价", "寄", "约", "确认", "提供", "安排技术"]:
        idx = text.find(kw)
        if idx >= 0:
            return text[max(0, idx - 6): idx + 16].strip()
    return None


def _date(text: str) -> str | None:
    m = re.search(r"(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})", text)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    m = re.search(r"(\d{1,2})[/月](\d{1,2})[日号]?", text)
    if m:
        return f"2026-{int(m.group(1)):02d}-{int(m.group(2)):02d}"
    return None


def _evidence(text: str, value) -> str | None:
    """从原文里找包含该值的最短子句作为依据。找不到返回 None，不编造。"""
    if value is None:
        return None
    if isinstance(value, dict):
        key = value.get("raw") or str(value.get("quantity") or value.get("amount") or "")
    else:
        key = str(value)
    if not key:
        return None
    tokens = [t for t in re.split(r"[\s/]+", key) if t and len(t) >= 2]
    hits = [c for c in _clauses(text) if any(t in c for t in tokens)]
    if not hits:
        return None
    return min(hits, key=len)[:90]


class VisitNoteAgent:
    name = "visit_note"

    def __init__(self, gateway: LLMGateway = llm) -> None:
        self.gw = gateway

    def run(self, text: str, known_competitors: list[str] | None = None) -> AgentResult:
        base = _rule_visit(text, known_competitors or [])
        if not self.gw.available:
            return base
        res = self.gw.chat_json(VISIT_SYSTEM, text)
        if res.degraded:
            base.notes.extend(res.notes)
            return base
        d = res.data or {}
        draft = {
            "summary": d.get("summary") or base.draft["summary"],
            "contact_role": d.get("contact_role"),
            "application_point": d.get("application_point"),
            "competitor": d.get("competitor"),
            "sample": d.get("sample"),
            "volume": d.get("volume"),
            "price": d.get("price"),
            "next_action": d.get("next_action"),
            "next_date": d.get("next_date"),
            "stage_signal": d.get("stage_signal"),
            "close_reason": d.get("close_reason"),
            "tags": d.get("tags") or base.draft["tags"],
        }
        ev = {k: v for k, v in (d.get("evidence") or {}).items() if v}
        return AgentResult(
            agent=self.name, lang=d.get("lang") or base.lang,
            lang_confidence=base.lang_confidence if not d.get("lang") else 0.9,
            draft=draft, evidence=ev or base.evidence,
            confidence=round(sum(1 for v in draft.values() if v not in (None, [], {})) / len(draft), 2),
            degraded=False, model=res.model,
            notes=["模型已生成，请核对 evidence 与原文一致后再入库"],
        )


class VisitPlanAgent:
    name = "visit_plan"

    def __init__(self, gateway: LLMGateway = llm) -> None:
        self.gw = gateway

    def run(self, candidates: list[dict], work_lang: str = "zh", week_size: int = 5) -> dict:
        picked = candidates[:week_size]
        # 规则模式：目标与提问按阶段模板生成，逐条可解释
        items = []
        for c in picked:
            items.append({
                "account": c.get("account"),
                "project_id": c.get("project_id"),
                "why": c.get("reason"),
                "goal": _goal_template(c),
                "questions": _questions_template(c, work_lang),
                "risk": _risk_template(c),
            })
        route = _route_hint(picked)
        out = {"lang": work_lang, "items": items, "route_note": route,
               "degraded": True, "model": "rule-based",
               "notes": ["规则模式：目标与提问来自阶段模板，接入模型后会结合历史跟进生成"]}
        if not self.gw.available:
            return out
        import json as _j
        payload = _j.dumps({"work_lang": work_lang, "week_size": week_size,
                            "candidates": picked}, ensure_ascii=False)
        res = self.gw.chat_json(PLAN_SYSTEM, payload)
        if res.degraded:
            out["notes"].extend(res.notes)
            return out
        if isinstance(res.data.get("items"), list) and res.data["items"]:
            return {"lang": res.data.get("lang", work_lang),
                    "items": res.data["items"], "route_note": res.data.get("route_note", route),
                    "degraded": False, "model": res.model, "notes": []}
        out["notes"].append("模型返回结构不完整，已回退规则模式")
        return out


def _goal_template(c: dict) -> str:
    st = c.get("stage")
    if st == "30":
        return "确认工况 3 个关键参数（温度/化学品/基材），定下送样规格与数量"
    if st == "60":
        return "拿到月用量与交付地，确认付款条件，推动出具正式报价"
    if st == "90":
        return "确认首单数量与交期，争取本月内开出第二轮试验单"
    if st == "START":
        return "判断是否真实商机：确认应用场景、决策人、预计时间"
    return "确认当前状态，明确下一步或关单原因"


def _questions_template(c: dict, work_lang: str) -> list[str]:
    app = c.get("application_point") or ""
    base_zh = [
        f"现在这批料/设备是哪家的？用了多久，有没有出过问题？",
        f"这块（{app[:20] or '目标应用'}）的具体工况：最高/最低温度、接触什么化学品？",
        "月用量大概多少？旺季和淡季差多少？",
        "这类材料的决定权在技术还是采购？谁签字？",
        "如果测试通过，大概多久能进入正式采购？",
    ]
    if work_lang == "th":
        return ["ตอนนี้ใช้วัสดุของเจ้าหน้าที่รายไหน ใช้มานานแค่ไหน มีปัญหาไหม",
                "สภาพการใช้งานเป็นอย่างไร อุณหภูมิสูงสุด/ต่ำสุด สัมผัสสารเคมีอะไร",
                "ปริมาณการใช้ต่อเดือนเท่าไหร่ ช่วงพีคต่างจากปกติไหม",
                "การตัดสินใจเลือกวัสดุอยู่ที่ฝ่ายเทคนิคหรือจัดซื้อ",
                "ถ้าทดสอบผ่าน จะเริ่มสั่งซื้อจริงได้เมื่อไหร่"]
    if work_lang == "vi":
        return ["Hiện đang dùng vật liệu của hãng nào? Dùng bao lâu rồi, có vấn đề gì không?",
                "Điều kiện sử dụng cụ thể: nhiệt độ cao nhất/thấp nhất, tiếp xúc hóa chất gì?",
                "Sản lượng mỗi tháng khoảng bao nhiêu? Mùa cao điểm khác thế nào?",
                "Ai quyết định chọn vật liệu: kỹ thuật hay mua hàng?",
                "Nếu test đạt, khoảng bao lâu thì chuyển sang đặt hàng chính thức?"]
    if work_lang == "en":
        return ["Who supplies the material currently, and for how long? Any issues?",
                "What are the exact conditions: max/min temperature, chemicals, substrate?",
                "What's your monthly volume, and how does peak season differ?",
                "Who signs off on material selection - engineering or purchasing?",
                "If the test passes, how soon would you move to regular orders?"]
    return base_zh


def _risk_template(c: dict) -> str:
    st = c.get("stage")
    days = (c.get("sla") or {}).get("days")
    if days and days > 90:
        return f"已停留 {days} 天，可能已不是真需求，注意判断是否该关单"
    if st == "30":
        return "停在选型阶段，最怕客户拿样后不回测试结果"
    if st == "60":
        return "报价后容易陷入比价，需同步确认交付地与付款条件"
    if st == "90":
        return "试验单可能只是小批量试水，要明确转正式单的条件"
    return "需确认对方是否还有预算与时间表"


def _route_hint(items: list[dict]) -> str:
    if not items:
        return "本周暂无推荐"
    regions = [i.get("account") and "" for i in items]
    return "按地区就近安排，同一地区尽量排在同一天，减少在路上时间"


class LeadAgent:
    name = "lead"

    def __init__(self, gateway: LLMGateway = llm) -> None:
        self.gw = gateway

    def run(self, text: str) -> AgentResult:
        lg = lang.detect_language(text)
        res = self.gw.chat_json(LEAD_SYSTEM, text)
        if not res.degraded and res.data:
            d = res.data
            draft = {k: d.get(k) for k in
                     ("account_name", "country", "business_unit", "customer_type",
                      "contact_name", "contact_phone", "contact_email", "application_point",
                      "source", "value_amount", "currency", "summary_zh", "next_action")}
            missing = [k for k, v in draft.items() if v in (None, "")]
            return AgentResult(agent=self.name, lang=lg.code, lang_confidence=lg.confidence,
                               draft=draft, evidence={}, confidence=0.8,
                               degraded=False, model=res.model,
                               notes=[f"仍需补充：{'、'.join(missing[:5])}" if missing else "字段齐全"])
        # 规则回退：只抽电话、金额、国家、业务单元
        phone = re.search(r"(?:\+?\d[\d\-\s]{7,15}\d)", text)
        amounts = lang.extract_amounts(text)
        country = "CN"
        for cc, kw in [("TH", ["泰国", "曼谷", "thai", "bangkok"]), ("VN", ["越南", "胡志明", "vietnam"]),
                       ("MY", ["马来", "吉隆坡", "malaysia"]), ("US", ["美国", "usa", "america"]),
                       ("CA", ["加拿大", "canada"])]:
            if any(k in text.lower() for k in kw):
                country = cc
                break
        bu = "UV_SYSTEM" if any(k in text for k in ["UV", "uv", "设备", "固化机", "S2000"]) else "LABEL"
        draft = {
            "account_name": None, "country": country, "business_unit": bu,
            "customer_type": "UNKNOWN",
            "contact_name": None,
            "contact_phone": phone.group(0).strip() if phone else None,
            "contact_email": (re.search(r"[\w.\-]+@[\w.\-]+", text) or [None])[0]
            if re.search(r"[\w.\-]+@[\w.\-]+", text) else None,
            "application_point": _application(text),
            "source": ("EXPO" if any(k in text for k in ["展会", "expo", "展位"]) else
                       "ONLINE" if any(k in text for k in ["官网", "线上", "询盘", "website"]) else
                       "COLD_CALL"),
            "value_amount": amounts[0]["amount"] if amounts else None,
            "currency": amounts[0]["currency"] if amounts else {"TH": "THB", "VN": "VND",
                                                               "MY": "MYR", "US": "USD", "CA": "USD"}.get(country, "CNY"),
            "summary_zh": text[:160],
            "next_action": "48 小时内首次联系并录入工况",
        }
        missing = [k for k, v in draft.items() if v in (None, "")]
        return AgentResult(agent=self.name, lang=lg.code, lang_confidence=lg.confidence,
                           draft=draft, evidence={}, confidence=0.35,
                           degraded=True, notes=[f"规则模式，仍需补充：{'、'.join(missing[:5])}"])


visit_note_agent = VisitNoteAgent()
visit_plan_agent = VisitPlanAgent()
lead_agent = LeadAgent()
