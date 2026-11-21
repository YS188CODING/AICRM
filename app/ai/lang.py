# -*- coding: utf-8 -*-
"""多语言词表：语言识别、阶段信号抽取、金额/数量抽取、界面文案。

为什么不用模型做语言识别：一句话 20 个字，规则判定成本为 0 且 100% 可解释；
模型只用来做「理解」，不做「分类」。这样即使模型挂了，业务也不会乱。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# 支持的语言（也是 UI 选项）
LANGUAGES = {
    "zh": "中文",
    "en": "English",
    "th": "ไทย",
    "vi": "Tiếng Việt",
}


@dataclass
class LangHit:
    code: str
    confidence: float
    signals: list[str]


# 各语言的「高频功能词」——用字符集判定比用词库更稳，泰国团队说话夹英文也能识别
_THAI = re.compile(r"[\u0E00-\u0E7F]")
_VIET = re.compile(r"[ăâđêôơưĂÂĐÊÔƠƯàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]")
_CJK = re.compile(r"[\u4e00-\u9fff]")

# 越南语即使没有声调符号，也有大量字母组合特征
_VI_KEYS = ["khach", "hang", "bao gia", "mau", "thi nghiem", "dat hang", "cong ty",
            "chao", "anh", "chi", "gia", "so luong"]
_TH_KEYS = ["ลูกค้า", "报价", "ทดสอบ", "ตัวอย่าง", "ใบเสนอราคา", "สั่งซื้อ", "บริษัท",
            "บาท", "ตารางเมตร", "ราคา"]


def detect_language(text: str) -> LangHit:
    """粗判语言。返回置信度与命中依据，前端可让销售一键改判。"""
    if not text or not text.strip():
        return LangHit("zh", 0.0, ["空文本"])
    s = text.strip()
    th = len(_THAI.findall(s))
    cjk = len(_CJK.findall(s))
    vi = len(_VIET.findall(s))
    low = s.lower()
    vi_keys = sum(1 for k in _VI_KEYS if k in low)
    th_keys = sum(1 for k in _TH_KEYS if k in s)
    latin = len(re.findall(r"[a-zA-Z]", s))
    total = max(len(s), 1)

    signals: list[str] = []
    if th > 0:
        signals.append(f"泰文字符 {th} 个")
        return LangHit("th", min(0.99, 0.6 + th / total), signals)
    if vi > 0:
        signals.append(f"越南语声调字符 {vi} 个")
        return LangHit("vi", min(0.99, 0.6 + vi / total * 2), signals)
    if vi_keys >= 2:
        signals.append(f"越南语词汇命中 {vi_keys} 个（无声调写法）")
        return LangHit("vi", min(0.9, 0.45 + vi_keys * 0.12), signals)
    if cjk > 0:
        signals.append(f"中文字符 {cjk} 个")
        return LangHit("zh", min(0.99, 0.55 + cjk / total), signals)
    if th_keys:
        signals.append("泰语关键词命中")
        return LangHit("th", 0.7, signals)
    if latin:
        signals.append("拉丁字母为主")
        return LangHit("en", 0.75, signals)
    return LangHit("zh", 0.3, ["无法判定，默认中文"])


# ---------------------------------------------------------------------------
# 阶段信号：把销售的自然语言映射到 30/60/90/100/CLOSE 的关键动作
# 这是「AI 建议推进到 X 阶段」的唯一依据，必须可解释、可追溯
# ---------------------------------------------------------------------------
STAGE_SIGNALS: dict[str, dict[str, list[str]]] = {
    "30": {
        "zh": ["送样", "寄样", "样品", "选型", "打样", "A4样张", "试贴"],
        "en": ["sample", "send sample", "prototype", "trial", "selected"],
        "th": ["ตัวอย่าง", "ส่งตัวอย่าง", "ทดสอบตัวอย่าง"],
        "vi": ["mẫu", "gửi mẫu", "thử mẫu"],
    },
    "60": {
        "zh": ["报价", "价格", "单价", "多少一平", "交期", "付款", "用量"],
        "en": ["quote", "quotation", "price", "lead time", "payment", "volume"],
        "th": ["ใบเสนอราคา", "ราคา", "ระยะเวลาส่ง", "ปริมาณ"],
        "vi": ["báo giá", "giá", "thời gian giao", "số lượng"],
    },
    "90": {
        "zh": ["试验单", "试单", "小批量", "下了", "已下单", "PO", "订单"],
        "en": ["trial order", "small order", "po", "ordered"],
        "th": ["สั่งซื้อ", "ออเดอร์", "ทดลองสั่ง"],
        "vi": ["đơn hàng", "đặt hàng", "đơn thử"],
    },
    "100": {
        "zh": ["稳定下单", "量产", "翻单", "复购", "批量"],
        "en": ["mass production", "repeat order", "monthly order"],
        "th": ["ผลิตจำนวนมาก", "สั่งซื้อประจำ"],
        "vi": ["sản xuất hàng loạt", "đặt hàng định kỳ"],
    },
    "CLOSE": {
        "zh": ["没通过", "不通过", "失败", "放弃", "太贵", "价格高", "不愿测试", "被否", "无合适产品"],
        "en": ["failed", "rejected", "too expensive", "gave up", "no suitable"],
        "th": ["ไม่ผ่าน", "แพงเกิน", "ยกเลิก"],
        "vi": ["không đạt", "quá đắt", "hủy"],
    },
}

CLOSE_REASONS: dict[str, dict[str, str]] = {
    "PRICE": {"zh": "价格", "en": "price", "th": "ราคา", "vi": "giá"},
    "TECH": {"zh": "技术不达标", "en": "technical", "th": "เทคนิค", "vi": "kỹ thuật"},
    "NO_FIT": {"zh": "无合适产品", "en": "no product fit", "th": "ไม่มีสินค้าที่เหมาะ", "vi": "không phù hợp"},
    "MOQ": {"zh": "起订量", "en": "moq", "th": "ขั้นต่ำ", "vi": "số lượng tối thiểu"},
    "COMPETITOR": {"zh": "竞品锁定", "en": "competitor locked", "th": "คู่แข่งปิดดีล", "vi": "đối thủ"},
    "NO_BUDGET": {"zh": "无预算", "en": "no budget", "th": "ไม่มีงบ", "vi": "không có ngân sách"},
    "NO_RESPONSE": {"zh": "客户失联", "en": "no response", "th": "ติดต่อไม่ได้", "vi": "không phản hồi"},
    "OTHER": {"zh": "其他", "en": "other", "th": "อื่นๆ", "vi": "khác"},
}


def stage_signals(text: str, lang: str | None = None) -> dict[str, list[str]]:
    """返回 {阶段: [命中的词]}。只报命中，不猜。"""
    if not text:
        return {}
    low = text.lower()
    hits: dict[str, list[str]] = {}
    for stage, per_lang in STAGE_SIGNALS.items():
        found = []
        for lg, words in per_lang.items():
            if lang and lg != lang and lg != "en":
                continue
            for w in words:
                if w.lower() in low:
                    found.append(w)
        if found:
            hits[stage] = sorted(set(found))
    return hits


def guess_close_reason(text: str) -> str | None:
    """从"客户嫌贵放弃了"这类话里猜关闭原因，返回枚举键，不直接写库。"""
    low = (text or "").lower()
    rules = [
        ("PRICE", ["贵", "价格高", "price", "แพง", "đắt", "budget price"]),
        ("TECH", ["不达标", "起翘", "脱落", "耐温不够", "failed", "ไม่ผ่าน", "không đạt"]),
        ("NO_FIT", ["没有合适", "无合适", "no suitable", "ไม่มีสินค้า"]),
        ("MOQ", ["起订量", "moq", "量太少", "ขั้นต่ำ"]),
        ("COMPETITOR", ["竞品", "对手", "别人", "competitor", "คู่แข่ง", "đối thủ"]),
        ("NO_RESPONSE", ["失联", "联系不上", "不理", "no response", "ติดต่อไม่ได้"]),
    ]
    for key, words in rules:
        if any(w in low for w in words):
            return key
    return None


# ---------------------------------------------------------------------------
# 结构化抽取：金额 / 用量 / 日期 / 竞品
# ---------------------------------------------------------------------------
_CUR_SYM = {"¥": "CNY", "￥": "CNY", "฿": "THB", "₫": "VND", "RM": "MYR", "$": "USD", "USD": "USD"}
_UNIT_MUL = {"万": 10000, "w": 10000, "k": 1000, "千": 1000, "百万": 1000000, "m": 1000000}
# 「60.000 VND/m2」这类写法：符号在数字后面，靠单位反推币种
UNIT_CURRENCY = {"บาท": "THB", "泰铢": "THB", "VND": "VND", "đ": "VND", "越南盾": "VND",
                 "RM": "MYR", "马币": "MYR", "USD": "USD", "美元": "USD", "CNY": "CNY",
                 "元": "CNY", "人民币": "CNY"}
# 数字后面紧跟的单位符号（฿ 前缀已覆盖，这里处理「60.000 VND」「65 บาท」）
_CUR_AFTER = re.compile(r"\s*(VND|USD|MYR|CNY|THB|บาท|泰铢|越南盾|马币|美元|元|人民币|đ)")

_AMOUNT_PAT = re.compile(
    r"(?P<sym>¥|￥|฿|₫|RM|\$|USD)?\s*(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>万|w|k|千|百万)?\s*(?P<cur2>元|泰铢|越南盾|马币|美元)?")


def extract_amounts(text: str) -> list[dict]:
    """抽金额并带单位/币种。仅作建议值，落库要人工确认。"""
    out: list[dict] = []
    for m in _AMOUNT_PAT.finditer(text or ""):
        num = float(m.group("num"))
        unit = (m.group("unit") or "").lower()
        num *= _UNIT_MUL.get(unit, 1)
        sym = m.group("sym") or ""
        cur2 = m.group("cur2") or ""
        cur = _CUR_SYM.get(sym) or _CUR_SYM.get(cur2) or UNIT_CURRENCY.get(cur2)
        if num <= 0:
            continue
        after = _CUR_AFTER.match(text[m.end():] or "")
        if after:
            cur = cur or UNIT_CURRENCY.get(after.group(1))
        if cur:
            out.append({"amount": round(num, 2), "currency": cur,
                        "raw": (m.group(0) + (after.group(0) if after else "")).strip()})
    return out


_VOLUME_PAT = re.compile(
    r"(\d+(?:\.\d+)?)\s*(㎡|平米|平方|平|卷|pcs|台|units?|sqm|sq\.m|m2|ตารางเมตร|cái)")
_PERIOD_KEY = {"月": "MONTH", "month": "MONTH", "เดือน": "MONTH", "tháng": "MONTH",
               "年": "YEAR", "year": "YEAR", "ปี": "YEAR", "năm": "YEAR"}


def extract_volume(text: str) -> dict | None:
    m = _VOLUME_PAT.search(text or "")
    if not m:
        return None
    period = "UNKNOWN"
    low = (text or "").lower()
    for k, v in _PERIOD_KEY.items():
        if k in low:
            period = v
            break
    return {"quantity": float(m.group(1)), "unit": m.group(2), "period": period,
            "raw": m.group(0)}


def extract_competitor(text: str, known: list[str]) -> list[str]:
    low = (text or "").lower()
    return [k for k in known if k and k.lower() in low]


# ---------------------------------------------------------------------------
# 跨语言：非中文原文 → 中文摘要
# ---------------------------------------------------------------------------
# 为什么要有这个函数：
#   泰国/越南团队用母语说话，老板要能看懂。LLM 配置时由模型翻译；
#   没配 LLM 时必须有个不编造、不丢信息的兜底——
#   做法是只用「已抽取的结构化字段」拼中文，绝不把原文塞进中文摘要字段冒充翻译。
_ZH_FIELD_TMPL = {
    "contact_role": "见到{who}",
    "application_point": "工况 {v}",
    "competitor": "现用 {v}",
    "volume": "用量 {v}",
}


def zh_summary(draft: dict, lang: str) -> str | None:
    """把结构化字段拼成一句中文摘要。lang 为 zh 时直接返回原 summary。

    返回 None 表示「没法可靠转写」——调用方应当把它当成需要人工补的空缺，
    而不是拿外语原文顶替（那样老板看到的仍是一屏泰文）。
    """
    if (lang or "zh") == "zh":
        return (draft or {}).get("summary")

    parts: list[str] = []
    role = (draft or {}).get("contact_role")
    if role:
        parts.append(f"见到{role}")
    app_pt = (draft or {}).get("application_point")
    if app_pt:
        parts.append(f"工况 {app_pt}")
    comp = (draft or {}).get("competitor")
    if comp:
        parts.append(f"现用 {comp}")
    vol = (draft or {}).get("volume")
    if isinstance(vol, dict) and vol.get("value"):
        parts.append(f"用量 {vol['value']}{vol.get('unit') or ''}")
    price = (draft or {}).get("price")
    if isinstance(price, dict) and price.get("amount"):
        parts.append(f"价格 {price['amount']} {price.get('currency') or ''}".strip())
    sample = (draft or {}).get("sample")
    if isinstance(sample, dict) and sample.get("quantity"):
        parts.append(f"样品 {sample['quantity']}{sample.get('unit') or ''}")

    if not parts:
        return None
    head = "【原文为%s，以下为字段摘要，待补中文说明】" % LANGUAGES.get(lang, lang)
    return head + "；".join(parts)
