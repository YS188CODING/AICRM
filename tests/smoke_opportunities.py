# -*- coding: utf-8 -*-
"""商机接口冒烟测试：造临时库 → 建客户/产品 → 建两条商机 → 查列表/统计/产品库。"""
import os, sys
os.environ["DATABASE_URL"] = "sqlite:///./_smoke_opp.db"
os.environ["DEMO_MODE"] = "true"
# 每次从干净库起跑，否则上一次留下的客户名会撞 name_norm 唯一键
if os.path.exists("_smoke_opp.db"):
    os.remove("_smoke_opp.db")
sys.path.insert(0, ".")

from decimal import Decimal
from fastapi.testclient import TestClient
from sqlmodel import Session

from app.main import app, engine
from app.domain.models import Account, Product

with TestClient(app) as c:
    with Session(engine) as s:
        a = Account(name="上海晶科标签", name_norm="shanghai jingke", country="CN")
        s.add(a)
        for sku, bu, price, brand, cat in [
            ("OmniCure LX505", "UV_SYSTEM", 5000, "OmniCure", "UV LED 点光源"),
            ("OmniCure 灯管 012-64000R", "UV_SYSTEM", 500, "OmniCure", "耗材 · 灯管"),
            ("Polyonics XF-101G", "LABEL", 500, "Polyonics", "耐高温白色标签"),
        ]:
            s.add(Product(sku=sku, name=sku, brand=brand, business_unit=bu,
                          category=cat, list_price=Decimal(price), price_currency="CNY"))
        s.commit()
        aid = a.id

    # 1) 新建 UV 商机：2 台 LX505 + 10 支灯管
    r1 = c.post("/api/opportunities", json={
        "account_id": aid, "name": "光伏背板标签（四线复制）", "business_unit": "UV",
        "stage": "90", "country": "VN",
        "items": [{"model": "OmniCure LX505", "qty": 2, "expected_month": "2026-12"},
                  {"model": "OmniCure 灯管 012-64000R", "qty": 10, "expected_month": "2026-12"}],
    })
    print("POST#1", r1.status_code, r1.json().get("code"), r1.json().get("amount"), r1.json().get("country"))

    # 2) 新建 LABEL 商机
    r2 = c.post("/api/opportunities", json={
        "account_id": aid, "name": "3C 标签耗材", "business_unit": "LABEL",
        "stage": "30", "items": [{"model": "Polyonics XF-101G", "qty": 20, "expected_month": "2027-01"}],
    })
    print("POST#2", r2.status_code, r2.json().get("code"), r2.json().get("amount"), r2.json().get("country"))

    # 3) 编码递增 & 前缀随业务线
    assert r1.json()["code"].startswith("OPP-U-") and r2.json()["code"].startswith("OPP-L-"), "前缀错"
    assert r1.json()["amount"] == 15000 and r2.json()["amount"] == 10000, "金额错"

    # 4) 列表 / 筛选
    lst = c.get("/api/opportunities").json()
    print("LIST", lst["count"], [i["stage"] for i in lst["items"]])
    assert lst["count"] == 2
    assert c.get("/api/opportunities", params={"market": "越南"}).json()["count"] == 1
    assert c.get("/api/opportunities", params={"bu": "LABEL"}).json()["count"] == 1

    # 5) 统计
    st = c.get("/api/opportunities/stats", params={"target": 60000, "signed": 4000}).json()
    print("STATS", {k: st[k] for k in ("project_count", "pipeline_amount", "avg_deal",
                                      "winrate", "lost_rate", "cycle_30_90", "gap")})

    # 6) 产品库带单价
    pr = c.get("/api/products", params={"bu": "UV"}).json()
    print("PRODUCTS", pr["count"], [(p["model"], p["price"]) for p in pr["items"]][:3])

    # 7) 详情 + 空项目拒绝
    d = c.get(f"/api/opportunities/{r1.json()['id']}").json()
    assert len(d["items"]) == 2 and d["items"][0]["amount"] == 10000
    bad = c.post("/api/opportunities", json={"account_id": aid, "name": "空单", "business_unit": "UV", "items": []})
    print("EMPTY_ITEMS", bad.status_code)
print("SMOKE OK")
