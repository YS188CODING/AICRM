# -*- coding: utf-8 -*-
"""客户页 v29 本地预览：注入一份假数据，渲染出 docs/_render_customers.html 供截图。

只用来看版式与交互骨架；数字是编的，不代表真实数据。
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "app/web/static/customers.html"
OUT = ROOT / "docs/_render_customers.html"

ROWS = [
    # 公海：待认领
    {"id": 91, "contact": None, "contact_phone": None, "visits": 0, "orders": None, "terms": None, "credit": 0, "code": None, "name": "东莞市锐科包装材料", "name_en": None, "lifecycle": "SUSPECT",
     "bucket": "SUSPECT", "owner_id": None, "owner": None, "team": None, "business_unit": "LABEL",
     "country": "CN", "industry": "电子", "ytd_sales": 0, "projects": 0, "open": 0,
     "demand": "找耐高温标签，产线 260℃", "created_at": "2026-11-28T09:00:00"},
    {"id": 92, "contact": None, "contact_phone": None, "visits": 0, "orders": None, "terms": None, "credit": 0, "code": None, "name": "Bangkok Print Solution", "name_en": "Bangkok Print Solution",
     "lifecycle": "SUSPECT", "bucket": "SUSPECT", "owner_id": None, "owner": None, "team": None,
     "business_unit": "LABEL", "country": "TH", "industry": "日化", "ytd_sales": 0, "projects": 0,
     "open": 0, "demand": "日化标签，月用量 20 万张", "created_at": "2026-11-27T10:00:00"},
    {"id": 93, "contact": None, "contact_phone": None, "visits": 0, "orders": None, "terms": None, "credit": 0, "code": None, "name": "宁波华工自动化", "name_en": None, "lifecycle": "SUSPECT",
     "bucket": "SUSPECT", "owner_id": None, "owner": None, "team": None, "business_unit": "UV_SYSTEM",
     "country": "CN", "industry": "工业", "ytd_sales": 0, "projects": 0, "open": 0,
     "demand": "UV 固化线改造，两条", "created_at": "2026-11-26T16:20:00"},
    # 潜在 / 接触 / 交易 / 流失
    {"id": 11, "contact": "王工", "contact_phone": "138-0000-1111", "visits": 2, "orders": None, "terms": None, "credit": 0, "code": None, "name": "苏州恒美标签", "name_en": "Suzhou Hengmei Label",
     "lifecycle": "POTENTIAL", "bucket": "POTENTIAL", "owner_id": 1, "owner": "孙凯", "team": "CN_LABEL",
     "business_unit": "LABEL", "country": "CN", "industry": "电子", "ytd_sales": 0, "projects": 0,
     "open": 0, "demand": "耐高温标签打样", "created_at": "2026-11-20T09:00:00"},
    {"id": 12, "contact": "李经理", "contact_phone": "139-2222-3333", "visits": 5, "orders": None, "terms": None, "credit": 0, "code": None, "name": "宁波盛达包装", "name_en": None, "lifecycle": "APPROACH",
     "bucket": "APPROACH", "owner_id": 1, "owner": "孙凯", "team": "CN_LABEL", "business_unit": "LABEL",
     "country": "CN", "industry": "食品", "ytd_sales": 380000, "projects": 2, "open": 2,
     "demand": "食品级标签，年框", "created_at": "2026-06-01T09:00:00"},
    {"id": 13, "contact": "张总", "contact_phone": "137-8888-9999", "visits": 9, "orders": "SO-2026-0142, SO-2026-0188", "terms": "月结 60 天", "credit": 300000, "code": "C-0013", "name": "上海恒彩印务", "name_en": "Shanghai Hengcai Printing",
     "lifecycle": "CLOSE", "bucket": "ACTIVE", "owner_id": 1, "owner": "孙凯", "team": "CN_LABEL",
     "business_unit": "LABEL", "country": "CN", "industry": "日化", "ytd_sales": 1260000,
     "projects": 3, "open": 1, "demand": None, "created_at": "2025-04-11T09:00:00"},
    {"id": 14, "contact": "陈厂长", "contact_phone": "136-5555-6666", "visits": 7, "orders": "SO-2026-0073", "terms": "预付 30%", "credit": 200000, "code": "C-0014", "name": "嘉兴联创标签", "name_en": None, "lifecycle": "ACTIVE",
     "bucket": "ACTIVE", "owner_id": 14, "owner": "刘伟", "team": "UV", "business_unit": "UV_SYSTEM",
     "country": "CN", "industry": "工业", "ytd_sales": 520000, "projects": 2, "open": 2,
     "demand": None, "created_at": "2025-09-02T09:00:00"},
    {"id": 15, "contact": "Nguyen Van A", "contact_phone": "+84 90 123 4567", "visits": 6, "orders": "SO-2026-0201", "terms": "月结 30 天", "credit": 250000, "code": "C-0015", "name": "胡志明新大成印务", "name_en": "New Thanh Dat Printing",
     "lifecycle": "ACTIVE", "bucket": "ACTIVE", "owner_id": 15, "owner": "锦芸", "team": "ASIA_LABEL",
     "business_unit": "LABEL", "country": "VN", "industry": "食品", "ytd_sales": 640000,
     "projects": 2, "open": 1, "demand": None, "created_at": "2025-03-18T09:00:00"},
    {"id": 16, "contact": "老赵", "contact_phone": "135-1111-2222", "visits": 8, "orders": None, "terms": None, "credit": 0, "code": "C-0016", "name": "无锡老客户纸品", "name_en": None, "lifecycle": "DORMANT",
     "bucket": "CHURN", "owner_id": 1, "owner": "孙凯", "team": "CN_LABEL", "business_unit": "LABEL",
     "country": "CN", "industry": "工业", "ytd_sales": 0, "projects": 1, "open": 0,
     "demand": None, "created_at": "2024-11-05T09:00:00"},
]

MOCK = {
    "counts": {"SUSPECT": 3, "POTENTIAL": 7, "APPROACH": 1, "ACTIVE": 4, "CHURN": 1},
    "stages": {"START": 6, "30": 4, "60": 3, "90": 2, "100": 1, "LOST": 2},
    "rows": ROWS,
    "people": [
        {"id": 1, "name": "孙凯", "team": "CN_LABEL", "role": "ADMIN"},
        {"id": 12, "name": "汪焱生", "team": "CN_LABEL", "role": "BOSS"},
        {"id": 13, "name": "sompoch", "team": "ASIA_LABEL", "role": "SALES_MANAGER"},
        {"id": 14, "name": "刘伟", "team": "UV", "role": "SALES"},
        {"id": 15, "name": "锦芸", "team": "ASIA_LABEL", "role": "SALES"},
    ],
}

STUB = """
<script>
window.fetch = async function(url, opt){
  const body = %s;
  return { ok: true, status: 200, text: async () => JSON.stringify(body), json: async () => body };
};
</script>
""" % json.dumps(MOCK, ensure_ascii=False)


def main() -> None:
    import sys
    mode = ""
    filt = ""
    for a in sys.argv[1:]:
        if a.startswith("--open="):
            mode = a.split("=", 1)[1]
        if a.startswith("--filter="):
            filt = a.split("=", 1)[1]
    html = SRC.read_text(encoding="utf-8")
    marker = "<script>\nconst $ = id"
    if marker not in html:
        raise SystemExit("找不到注入点，页面结构变了？")
    stub = STUB
    if mode:
        MODAL = {"pool": "openPool()", "pot": "openPotential()", "file": "openFile()",
                 "churn": "openChurn(13)", "pick": "pick(93)"}
        call = MODAL.get(mode, "openPool()")
        stub += "<script>window.addEventListener('load',function(){setTimeout(function(){%s},400)})</script>" % call
    if filt:
        stub += ("<script>window.addEventListener('load',function(){setTimeout(function(){"
                 "setFilter(\'%s\')},400)})</script>" % filt)
    html = html.replace(marker, stub + marker, 1)
    OUT.write_text(html, encoding="utf-8")
    print(OUT)


if __name__ == "__main__":
    main()
