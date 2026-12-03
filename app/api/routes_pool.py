# -*- coding: utf-8 -*-
"""公海 / 潜在客户的三入口录入（v32）：一句话、Excel 批量、名片拍照。

设计口径（与客户页弹窗一致，改动请同步前端）：
- 销售不该被表单绑住：只给一段话、一张表格或一叠名片，系统自己整理成客户列表。
- AI 只产出草稿：一句话和名片先解析、把结果摊给销售看，确认后才落库；
  Excel 走「干跑（dry_run）→ 人看清单 → 提交」两段，绝不闷头建号。
- 一律按 name_norm（归一化公司名）查重，命中的算「疑似重复」，默认跳过，由人决定合并还是另存。
- 入公海 = lifecycle SUSPECT，入潜在 = POTENTIAL；owner 留空，等销售自己认领。
- 每条都记 source（TEXT/VOICE/EXCEL/CARD）+ source_batch（批次名，如「2026-12 越南展会」），
  客户卡上要显示来源标签，导入完成后还要能按批次筛。
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import (APIRouter, Depends, File, Form, HTTPException, Query,
                     UploadFile)
from pydantic import BaseModel
from sqlmodel import Session, create_engine, select

from app.ai.gateway import llm
from app.auth import require_login_write
from app.core.config import settings
from app.domain.models import Account, Contact

router = APIRouter(prefix="/api/pool", tags=["pool"])


def _engine():
    url = settings.DATABASE_URL
    if url.startswith("sqlite"):
        return create_engine(url, connect_args={"check_same_thread": False})
    return create_engine(url)


engine = _engine()

TODAY = date.today()


# ---------------------------------------------------------------- 归一化字典
COUNTRY_ALIASES: dict[str, str] = {
    "中国": "CN", "china": "CN", "cn": "CN", "中国大陆": "CN", "国内": "CN",
    "越南": "VN", "vietnam": "VN", "vn": "VN", "viet nam": "VN",
    "泰国": "TH", "thailand": "TH", "th": "TH",
    "印尼": "ID", "印度尼西亚": "ID", "indonesia": "ID", "id": "ID",
    "马来西亚": "MY", "malaysia": "MY", "my": "MY",
    "印度": "IN", "india": "IN", "in": "IN",
    "台湾": "TW", "taiwan": "TW", "tw": "TW",
    "香港": "HK", "hong kong": "HK", "hk": "HK",
    "新加坡": "SG", "singapore": "SG", "sg": "SG",
    "日本": "JP", "japan": "JP", "jp": "JP",
    "韩国": "KR", "korea": "KR", "kr": "KR",
    "美国": "US", "usa": "US", "us": "US", "united states": "US",
}
COUNTRY_STD = {"CN", "VN", "TH", "ID", "MY", "IN", "TW", "HK", "SG", "JP", "KR", "US"}

INDUSTRY_ALIASES: dict[str, str] = {
    "电子": "电子", "electronics": "电子", "电子电器": "电子", "3c": "电子", "半导体": "电子",
    "日化": "日化", "化妆品": "日化", "personal care": "日化", "cosmetic": "日化", "个护": "日化",
    "食品": "食品", "food": "食品", "饮料": "食品", "beverage": "食品",
    "医药": "医药", "医疗": "医药", "medical": "医药", "pharma": "医药", "制药": "医药",
    "工业": "工业", "industrial": "工业", "制造": "工业", "机械": "工业",
    "汽车": "汽车", "automotive": "汽车", "汽配": "汽车", "车灯": "汽车",
    "印刷": "印刷", "printing": "印刷", "标签": "印刷", "label": "印刷", "包装": "印刷",
}
INDUSTRY_STD = {"电子", "日化", "食品", "医药", "工业", "汽车", "印刷"}

BU_ALIASES = {
    "label": "LABEL", "标签": "LABEL", "材料": "LABEL", "标签材料": "LABEL", "label material": "LABEL",
    "uv": "UV_SYSTEM", "uv_system": "UV_SYSTEM", "uv system": "UV_SYSTEM", "设备": "UV_SYSTEM",
    "uv设备": "UV_SYSTEM", "固化设备": "UV_SYSTEM",
}

# 表头别名：列名千奇百怪，能认的都认，认不出让销售手点映射
HEADER_ALIASES: dict[str, list[str]] = {
    "name": ["客户名称", "公司名称", "企业名称", "公司", "客户", "客户名", "名称", "company",
             "company name", "customer", "customer name", "end user", "终端客户", "参展商"],
    "name_en": ["英文名", "英文名称", "english name", "name_en", "name en", "english"],
    "country": ["国家", "国别", "国家/地区", "country", "市场", "地区", "nation"],
    "industry": ["行业", "所属行业", "industry", "sector", "业务领域"],
    "contact": ["联系人", "对接人", "姓名", "contact", "contact person", "contact name", "名字"],
    "phone": ["电话", "手机", "手机号", "联系电话", "联系方式", "phone", "mobile", "tel",
              "telephone", "whatsapp", "phone number"],
    "email": ["邮箱", "邮件", "电子邮箱", "email", "e-mail", "mail"],
    "address": ["地址", "公司地址", "address", "add"],
    "business_unit": ["业务线", "产品线", "business", "business unit", "bu", "line"],
    "note": ["备注", "说明", "note", "notes", "remark", "remarks", "comment"],
    "demand": ["需求", "客户需求", "采购需求", "demand", "requirement", "needs"],
}


def _norm_name(name: str) -> str:
    """与 main._norm_name 同一口径：全半角、空格、括号统一后再比。"""
    s = (name or "").strip().lower()
    s = re.sub(r"[\s\-（）()【】\[\]·.,，。&'\"]", "", s)
    return s


def _norm_phone(p: str | None) -> str:
    d = re.sub(r"\D", "", p or "")
    return d[-9:] if len(d) >= 9 else d


def _norm_country(v: str | None) -> str | None:
    if not v:
        return None
    k = str(v).strip().lower()
    if k in COUNTRY_ALIASES:
        return COUNTRY_ALIASES[k]
    up = k.upper()
    return up if up in COUNTRY_STD else None


def _norm_industry(v: str | None) -> str | None:
    if not v:
        return None
    k = str(v).strip().lower()
    if k in INDUSTRY_ALIASES:
        return INDUSTRY_ALIASES[k]
    for alias, std in INDUSTRY_ALIASES.items():
        if alias and alias in k:
            return std
    return None


def _norm_bu(v: str | None) -> str | None:
    if not v:
        return None
    k = str(v).strip().lower()
    if k in BU_ALIASES:
        return BU_ALIASES[k]
    for alias, std in BU_ALIASES.items():
        if alias and alias in k:
            return std
    return None


def _clean(v: Any) -> str | None:
    if v is None:
        return None
    s = str(v).strip().strip('"').strip("'").strip()
    if not s or s.lower() in ("nan", "none", "null", "-", "—"):
        return None
    # Excel 里电话常被读成 8613800138000.0
    if re.fullmatch(r"\d{8,15}\.0", s):
        s = s[:-2]
    return s


# ---------------------------------------------------------------- 表格解析
def _read_rows(raw: bytes, filename: str) -> list[list[Any]]:
    low = (filename or "").lower()
    if low.endswith((".xlsx", ".xlsm")):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(raw), data_only=True)
        ws = wb.active
        return [list(r) for r in ws.iter_rows(values_only=True)]
    if low.endswith((".xls",)):
        raise HTTPException(400, "老版 .xls 读不了，请另存为 .xlsx 或 .csv")
    text = None
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise HTTPException(400, "文件编码认不出，请另存为 CSV(UTF-8) 或 xlsx")
    sample = text[:2000]
    delim = ","
    if sample.count("\t") > sample.count(","):
        delim = "\t"
    elif sample.count(";") > sample.count(","):
        delim = ";"
    return [r for r in csv.reader(io.StringIO(text), delimiter=delim)]


def _map_headers(head: list[Any]) -> dict[str, int]:
    """自动认列；长别名优先，避免「客户」把「客户需求」抢走。"""
    cols = [str(_clean(h) or "").strip().lower() for h in head]
    mapping: dict[str, int] = {}
    used: set[int] = set()
    pairs = [(field, alias) for field, aliases in HEADER_ALIASES.items() for alias in aliases]
    pairs.sort(key=lambda p: -len(p[1]))
    for field, alias in pairs:
        if field in mapping:
            continue
        for i, h in enumerate(cols):
            if i in used or not h:
                continue
            if h == alias.lower() or alias.lower() in h:
                mapping[field] = i
                used.add(i)
                break
    return mapping


def _rows_to_records(rows: list[list[Any]]) -> tuple[dict[str, int], list[dict]]:
    if not rows:
        raise HTTPException(400, "文件是空的")
    head, body = rows[0], rows[1:]
    mapping = _map_headers(head)
    if "name" not in mapping:
        raise HTTPException(400, "表里找不到「客户名称 / 公司名称」这一列，把表头改一下或告诉我列名")
    out: list[dict] = []
    for r in body:
        if not r or all(_clean(c) is None for c in r):
            continue
        rec: dict[str, Any] = {}
        for field, idx in mapping.items():
            rec[field] = _clean(r[idx]) if idx < len(r) else None
        if not rec.get("name"):
            continue
        rec["country"] = _norm_country(rec.get("country"))
        rec["industry"] = _norm_industry(rec.get("industry"))
        rec["business_unit"] = _norm_bu(rec.get("business_unit"))
        rec["phone_norm"] = _norm_phone(rec.get("phone"))
        out.append(rec)
    return mapping, out


# ---------------------------------------------------------------- 一句话解析
PARSE_SYSTEM = (
    "你是 ETIA 的客户信息抽取器。销售随口说一句或一段话，你只负责抽字段，不做润色、不编造。\n"
    "输出 JSON 对象，字段如下，没提到的给空字符串：\n"
    "name 公司全名（带上有限公司/Ltd/Co.,Ltd 这类后缀）、name_en 英文名、contact 联系人姓名、"
    "phone 电话、email 邮箱、country 国家代码(CN/VN/TH/ID/MY/IN/TW/HK/SG/JP/KR/US)、"
    "industry 行业(电子/日化/食品/医药/工业/汽车/印刷)、demand 客户需要什么产品或想解决什么问题、"
    "business_unit 业务线(LABEL 材料 / UV_SYSTEM 设备，判断不了给空)、address 地址、notes 其他有用信息。\n"
    "只输出 JSON。"
)
PARSE_FIELDS = ("name", "name_en", "contact", "phone", "email", "country",
                "industry", "demand", "business_unit", "address", "notes")


def _parse_by_rule(text: str) -> dict[str, str]:
    """无 LLM 时的兜底：够用的正则，宁可少抽也不要抽错。"""
    t = (text or "").strip()
    out: dict[str, str] = {}
    m = re.search(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}", t)
    if m:
        out["email"] = m.group(0)
    m = re.search(r"(\+?\d[\d\s\-()]{6,}\d)", t)
    if m:
        out["phone"] = m.group(1).strip()
    for alias, code in COUNTRY_ALIASES.items():
        if len(alias) >= 2 and alias in t.lower():
            out["country"] = code
            break
    for alias, std in INDUSTRY_ALIASES.items():
        if alias in t.lower():
            out["industry"] = std
            break
    for alias, std in BU_ALIASES.items():
        if alias in t.lower():
            out["business_unit"] = std
            break
    m = re.search(r"([\u4e00-\u9fa5A-Za-z0-9（）()·\s]{2,40}?"
                  r"(?:股份有限公司|有限责任公司|有限公司|集团|公司|工厂|厂商|"
                  r"Co\.,?\s*Ltd\.?|Ltd\.?|Inc\.?|Corp\.?|JSC))", t, re.I)
    if m:
        out["name"] = m.group(1).strip(" ，,。；;：:")
    m = re.search(r"(?:联系人|对接人|找|联系)\s*[：:]?\s*([\u4e00-\u9fa5]{2,4})", t)
    if m:
        out["contact"] = m.group(1)
    m = re.search(r"(?:需要|要买|想买|想上|采购|需求为|需求是|需求)[：:，,]?\s*(.{2,80})", t)
    if m:
        out["demand"] = m.group(1).strip(" ，,。；;")
    if not out.get("name"):
        # 兜底：没后缀就把第一段当公司名（销售往往就说「越南大同包装」这么几个字）
        first = re.split(r"[，,。；;\n]", t)[0].strip()
        if 2 <= len(first) <= 40:
            out["name"] = first
    return out


def _parse_text(text: str) -> tuple[dict[str, str], bool, list[str]]:
    text = (text or "").strip()
    if not text:
        return {}, True, ["没有内容"]
    res = llm.chat_json(PARSE_SYSTEM, text)
    data = {k: _clean(res.data.get(k)) for k in PARSE_FIELDS}
    data = {k: v for k, v in data.items() if v}
    if not res.degraded and data.get("name"):
        return data, False, res.notes
    rule = _parse_by_rule(text)
    merged = {**rule, **data}
    return merged, True, res.notes or ["按规则整理，请核对"]


# ---------------------------------------------------------------- 名片识别（vision）
CARD_SYSTEM = (
    "你是名片识别器。看图，抽出名片上的信息，输出 JSON："
    "name 公司名（原文照抄，含后缀）、name_en 英文公司名、contact 人名、role 职位、"
    "phone 电话/手机、email 邮箱、address 地址、country 国家代码(CN/VN/TH/ID/MY/IN/TW/HK/SG/JP/KR/US，判断不了给空)。"
    "看不清的字段给空字符串，不要猜。只输出 JSON。"
)


def _vision_model() -> str:
    return os.getenv("LLM_VISION_MODEL", "") or os.getenv("LLM_MODEL", "deepseek-chat")


def _vision_extract(image: bytes, mime: str) -> tuple[dict, bool, list[str]]:
    if not llm.available:
        return {}, True, ["没配 LLM_API_KEY，名片先当图片存档，字段手填"]
    import base64
    import httpx
    b64 = base64.b64encode(image).decode()
    try:
        resp = httpx.post(
            f"{llm.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {llm.api_key}", "Content-Type": "application/json"},
            json={
                "model": _vision_model(),
                "messages": [
                    {"role": "system", "content": CARD_SYSTEM},
                    {"role": "user", "content": [
                        {"type": "text", "text": "识别这张名片"},
                        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                    ]},
                ],
                "temperature": 0.1,
                "response_format": {"type": "json_object"},
            },
            timeout=max(llm.timeout, 40),
        )
        resp.raise_for_status()
        text = resp.json()["choices"][0]["message"]["content"]
        from app.ai.gateway import _loads_loose
        data = _loads_loose(text)
        data = {k: _clean(v) for k, v in data.items() if _clean(v)}
        if data.get("name") or data.get("contact"):
            return data, False, []
        return data, True, ["这张没认出公司名，请核对或手填"]
    except Exception as exc:  # noqa: BLE001
        return {}, True, [f"识别失败（{type(exc).__name__}），先手填：{exc}"[:120]]


NOTE_SYSTEM = (
    "你是拜访笔记转写器。看图（手写笔记、白板、便签、名片背面、展会记录都算），"
    "把上面的文字按原顺序转成纯文本：保留分点、数字、型号、人名，中英越泰混写照原样，"
    "不翻译、不总结、不补充、不编造；实在看不清的字写 [?]。"
    "只输出 JSON：{\"text\": \"转写出来的文字\"}。整张图没有字就给空字符串。"
)


def _vision_text(image: bytes, mime: str, system: str, ask: str) -> tuple[str, bool, list[str]]:
    """通用视觉调用：图 → 文本。没 key / 失败都返回空串 + degraded，让前端退回手填。"""
    if not llm.available:
        return "", True, ["没配 LLM_API_KEY，照片先存着，文字请手填"]
    import base64
    import httpx
    b64 = base64.b64encode(image).decode()
    try:
        resp = httpx.post(
            f"{llm.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {llm.api_key}", "Content-Type": "application/json"},
            json={
                "model": _vision_model(),
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": [
                        {"type": "text", "text": ask},
                        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                    ]},
                ],
                "temperature": 0.1,
                "response_format": {"type": "json_object"},
            },
            timeout=max(llm.timeout, 40),
        )
        resp.raise_for_status()
        from app.ai.gateway import _loads_loose
        data = _loads_loose(resp.json()["choices"][0]["message"]["content"])
        text = str(data.get("text") or "").strip()
        if text:
            return text, False, []
        return "", True, ["这张没看到字，换张清楚点的或手填"]
    except Exception as exc:  # noqa: BLE001
        return "", True, [f"识别失败（{type(exc).__name__}），先手填：{exc}"[:120]]


# ---------------------------------------------------------------- 落库
class QuickIn(BaseModel):
    text: str | None = None
    name: str | None = None
    name_en: str | None = None
    contact: str | None = None
    phone: str | None = None
    email: str | None = None
    country: str | None = None
    industry: str | None = None
    address: str | None = None
    demand: str | None = None
    business_unit: str | None = None
    notes: str | None = None
    lifecycle: str = "SUSPECT"
    source: str = "TEXT"
    batch: str | None = None
    force_new: bool = False


def _create(s: Session, rec: dict, *, lifecycle: str, source: str,
            batch: str | None, team: str | None = None) -> Account:
    name = (rec.get("name") or "").strip()
    acc = Account(
        name=name,
        name_norm=_norm_name(name),
        name_en=rec.get("name_en"),
        country=_norm_country(rec.get("country")) or "CN",
        industry=_norm_industry(rec.get("industry")),
        business_unit=_norm_bu(rec.get("business_unit")),
        address=rec.get("address"),
        demand=rec.get("demand"),
        notes=rec.get("notes"),
        lifecycle=lifecycle,
        currency="CNY",
        source=source,
        source_batch=batch,
        team=team,
    )
    s.add(acc)
    s.flush()
    # v34：CRM 建档即发号，ERP 编码等有订单再回填
    acc.code = f"C-{date.today().year % 100:02d}-{acc.id:04d}"
    if rec.get("contact") or rec.get("phone") or rec.get("email"):
        s.add(Contact(account_id=acc.id, name=(rec.get("contact") or "未留名"),
                      phone=rec.get("phone"), email=rec.get("email"),
                      is_primary=True, role=rec.get("role")))
    return acc


@router.post("/quick")
def pool_quick(body: QuickIn, actor_id: str = Depends(require_login_write)) -> dict:
    """一句话 / 语音 / 名片确认后的统一落库入口。有 name 就先信人不信模型。"""
    parsed: dict[str, Any] = {}
    degraded = False
    notes: list[str] = []
    if body.text and not (body.name or "").strip():
        parsed, degraded, notes = _parse_text(body.text)
    rec: dict[str, Any] = {k: getattr(body, k) for k in
                           ("name", "name_en", "contact", "phone", "email", "country",
                            "industry", "address", "demand", "business_unit", "notes")}
    rec = {**parsed, **{k: v for k, v in rec.items() if v}}
    name = (rec.get("name") or "").strip()
    if not name:
        raise HTTPException(400, detail={
            "message": "没抽出公司名，补一句公司叫什么就行",
            "parsed": parsed, "raw": body.text,
        })
    lc = (body.lifecycle or "SUSPECT").upper()
    if lc not in ("SUSPECT", "POTENTIAL"):
        lc = "SUSPECT"
    with Session(engine) as s:
        exist = s.exec(select(Account).where(Account.name_norm == _norm_name(name))).first()
        if exist and not body.force_new:
            raise HTTPException(409, detail={
                "message": f"「{exist.name}」已经在库里了",
                "exist_id": exist.id, "exist_name": exist.name,
                "lifecycle": exist.lifecycle,
            })
        if exist and body.force_new:
            # 销售点了「另存为新客户」：名字自动加（2）（3），别让唯一键把整单挡住
            name = _free_name(s, name)
            rec["name"] = name
        acc = _create(s, rec, lifecycle=lc, source=(body.source or "TEXT").upper(), batch=body.batch)
        s.commit()
        s.refresh(acc)
    return {"ok": True, "id": acc.id, "name": acc.name, "lifecycle": acc.lifecycle,
            "parsed": parsed, "degraded": degraded, "notes": notes,
            "fields": {k: v for k, v in rec.items() if v}}


def _free_name(s: Session, base: str) -> str:
    """另存为新客户时，给名字找个不撞的后缀：先原名，再（2）（3）…"""
    cand, i = base, 2
    while s.exec(select(Account).where(Account.name_norm == _norm_name(cand))).first():
        cand = f"{base}（{i}）"
        i += 1
    return cand


MERGE_FIELDS = ("name_en", "industry", "business_unit", "address", "demand")


def _merge_into(s: Session, acc: Account, rec: dict, batch: str | None) -> list[str]:
    """合并补全：只补空，不覆盖销售已经填好的；备注按来源追加一行。返回补了哪些字段。"""
    filled: list[str] = []
    for k in MERGE_FIELDS:
        cur = getattr(acc, k, None)
        if k == "industry":
            # 行业表里没有的写法也保留原话，别把销售填的词吞掉
            new = _norm_industry(rec.get(k)) or _clean(rec.get(k))
        elif k == "business_unit":
            new = _norm_bu(rec.get(k)) or _clean(rec.get(k))
        else:
            new = _clean(rec.get(k))
        if (cur is None or str(cur).strip() == "") and new:
            setattr(acc, k, new)
            filled.append(k)
    if (not acc.country or acc.country == "CN") and rec.get("country"):
        c = _norm_country(rec.get("country"))
        if c and c != acc.country:
            acc.country = c
            filled.append("country")
    has_contact = s.exec(select(Contact).where(Contact.account_id == acc.id)).first()
    if not has_contact and (rec.get("contact") or rec.get("phone") or rec.get("email")):
        s.add(Contact(account_id=acc.id, name=(rec.get("contact") or "未留名"),
                      phone=rec.get("phone"), email=rec.get("email"), is_primary=True))
        filled.append("contact")
    tail = f"[{date.today().isoformat()}] 由{batch or '批量导入'}合并补全" + (
        "：" + "、".join(rec.get(k) for k in ("contact", "phone") if rec.get(k)) if rec.get("contact") or rec.get("phone") else "")
    acc.notes = (acc.notes + "\n" + tail) if acc.notes else tail
    s.add(acc)
    return filled


@router.post("/import")
async def pool_import(files: list[UploadFile] = File(...),
                      dry_run: bool = Query(True),
                      batch: str | None = Query(None),
                      lifecycle: str = Query("SUSPECT"),
                      decisions: str = Form("{}"),
                      actor_id: str = Depends(require_login_write)) -> dict:
    """Excel/CSV → 客户列表。

    dry_run 只给清单，不动库：能建几条、哪几条疑似重复（带 row_key）、缺什么。
    提交时带 decisions：{row_key: "skip" | "merge" | "new"}，默认 skip。
    - merge 合并补全到老客户（只补空字段，备注追加来源）
    - new   另存为新客户，名字自动带批次/国家后缀，避免撞唯一键
    """
    records: list[dict] = []
    columns: dict[str, int] = {}
    file_names: list[str] = []
    for f in files or []:
        raw = await f.read()
        if not raw:
            continue
        rows = _read_rows(raw, f.filename or "")
        mapping, recs = _rows_to_records(rows)
        columns = columns or mapping
        records.extend(recs)
        file_names.append(f.filename or "")

    if not records:
        raise HTTPException(400, "这些文件里没读出客户行")

    try:
        plan = json.loads(decisions or "{}")
        if not isinstance(plan, dict):
            plan = {}
    except json.JSONDecodeError:
        plan = {}

    with Session(engine) as s:
        exist = {a.name_norm: a for a in s.exec(select(Account)).all()}
        by_id = {a.id: a for a in exist.values()}
        exist_phone = {_norm_phone(c.phone): c.account_id
                       for c in s.exec(select(Contact)).all() if _norm_phone(c.phone)}

        ok_rows, dup_rows, seen = [], [], {}
        for idx, rec in enumerate(records):
            norm = _norm_name(rec["name"])
            rec["_key"] = f"{norm}#{idx}"
            hit = exist.get(norm)
            if hit:
                dup_rows.append({**rec, "exist_id": hit.id, "exist_name": hit.name,
                                 "why": "同名客户", "why_code": "name"})
                continue
            ph = exist_phone.get(rec.get("phone_norm") or "")
            if ph and ph in by_id:
                dup_rows.append({**rec, "exist_id": ph, "exist_name": by_id[ph].name,
                                 "why": "电话已在别的客户上", "why_code": "phone"})
                continue
            if norm in seen:
                dup_rows.append({**rec, "exist_id": None, "exist_name": None,
                                 "why": f"本批第 {seen[norm]} 行重名", "why_code": "batch"})
                continue
            seen[norm] = len(ok_rows) + 1
            ok_rows.append(rec)

        def lacks(rec: dict) -> list[str]:
            miss = []
            if not rec.get("contact") and not rec.get("phone"):
                miss.append("联系人")
            if not rec.get("industry"):
                miss.append("行业")
            if not rec.get("country"):
                miss.append("国家")
            return miss

        missing = [{"name": r["name"], "fields": lacks(r)} for r in ok_rows if lacks(r)]

        if dry_run:
            slim = [{k: r.get(k) for k in ("_key", "name", "country", "industry", "contact",
                                           "phone", "exist_id", "exist_name", "why", "why_code")}
                    for r in dup_rows[:60]]
            return {"dry_run": True, "files": file_names,
                    "columns": list(columns.keys()), "total": len(records),
                    "will_create": len(ok_rows), "dup": len(dup_rows),
                    "missing": len(missing),
                    "dup_rows": slim, "missing_rows": missing[:50],
                    "preview": [{k: r.get(k) for k in ("name", "country", "industry",
                                                       "contact", "phone")} for r in ok_rows[:8]]}

        lc = (lifecycle or "SUSPECT").upper()
        if lc not in ("SUSPECT", "POTENTIAL"):
            lc = "SUSPECT"
        created, merged, skipped, failed = [], [], 0, []
        for rec in ok_rows:
            acc = _create(s, rec, lifecycle=lc, source="EXCEL", batch=batch)
            created.append({"id": acc.id, "name": acc.name})

        for rec in dup_rows:
            act = (plan.get(rec["_key"]) or "skip").lower()
            if act == "merge":
                target = by_id.get(rec.get("exist_id") or 0)
                if not target:
                    # 本批内重名没有老档可并，退化成跳过，不让整单失败
                    skipped += 1
                    continue
                filled = _merge_into(s, target, rec, batch)
                merged.append({"id": target.id, "name": target.name, "filled": filled})
            elif act == "new":
                suffix = f"（{batch}）" if batch else ""
                rec2 = dict(rec)
                rec2["name"] = _free_name(s, (rec["name"] or "").strip() + suffix)
                acc = _create(s, rec2, lifecycle=lc, source="EXCEL", batch=batch)
                created.append({"id": acc.id, "name": acc.name})
            else:
                skipped += 1
        s.commit()
    return {"ok": True, "created": len(created), "merged": len(merged),
            "skipped": skipped, "failed": len(failed),
            "dup": len(dup_rows), "missing": len(missing),
            "ids": created, "merged_rows": merged,
            "batch": batch, "lifecycle": lc}


@router.post("/{account_id}/append")
def pool_append(account_id: int, body: dict,
                actor_id: str = Depends(require_login_write)) -> dict:
    """档案「补充信息」：不覆盖原备注，按日期追加一行。拜访回来补一句就走这条。"""
    text = (body.get("text") or "").strip()
    if not text:
        raise HTTPException(400, "没写内容")
    with Session(engine) as s:
        acc = s.get(Account, account_id)
        if not acc:
            raise HTTPException(404, "客户不存在")
        line = f"[{date.today().isoformat()}] {text}"
        acc.notes = (acc.notes + "\n" + line) if acc.notes else line
        s.add(acc)
        s.commit()
        return {"ok": True, "id": acc.id, "notes_chars": len(acc.notes or "")}


@router.post("/note")
async def pool_note(file: UploadFile = File(...),
                    actor_id: str = Depends(require_login_write)) -> dict:
    """拍一张笔记/白板 → 转成文字（不落库）。前端把文字塞进「补充信息」框，销售改完再提交。"""
    raw = await file.read()
    if not raw:
        raise HTTPException(400, "图片是空的")
    if len(raw) > 12 * 1024 * 1024:
        raise HTTPException(400, "这张太大了，压一下再传（12MB 以内）")
    mime = file.content_type or "image/jpeg"
    if not mime.startswith("image/"):
        ext = (file.filename or "").lower().rsplit(".", 1)[-1]
        mime = {"png": "image/png", "webp": "image/webp", "jpg": "image/jpeg",
                "jpeg": "image/jpeg", "heic": "image/heic"}.get(ext, "image/jpeg")
    text, degraded, notes = _vision_text(raw, mime, NOTE_SYSTEM, "把这张笔记上的字转成文字")
    return {"ok": True, "degraded": degraded, "notes": notes, "text": text,
            "chars": len(text), "filename": file.filename}


@router.post("/card")
async def pool_card(file: UploadFile = File(...),
                    actor_id: str = Depends(require_login_write)) -> dict:
    """一张名片 → 字段草稿（不落库）。前端把草稿摊开让销售核，确认后走 /api/pool/quick。"""
    raw = await file.read()
    if not raw:
        raise HTTPException(400, "图片是空的")
    mime = file.content_type or "image/jpeg"
    if not mime.startswith("image/"):
        ext = (file.filename or "").lower().rsplit(".", 1)[-1]
        mime = {"png": "image/png", "webp": "image/webp", "jpg": "image/jpeg",
                "jpeg": "image/jpeg", "heic": "image/heic"}.get(ext, "image/jpeg")
    data, degraded, notes = _vision_extract(raw, mime)
    if data.get("country"):
        data["country"] = _norm_country(data["country"]) or data["country"]
    if data.get("name"):
        data["name"] = str(data["name"]).strip()
    return {"ok": True, "degraded": degraded, "notes": notes, "fields": data,
            "filename": file.filename}
