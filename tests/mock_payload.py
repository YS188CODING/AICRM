"""版式渲染用的演示 payload —— 数字是编的，只为看排版。

真实数字只从 /api/dashboard/v6 出；这个文件只在 tests/render_v7.py 里用。
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

rows = [
    {"account": "宁波盛达包装", "account_id": 1, "project": "XF-101G 标签线", "amount": 97000,
     "due": "2026-08-27", "days": -97, "owner": "孙凯(SK)", "follow_note": "对方财务说月底统一付，已拖两轮"},
    {"account": "上海恒彩印务", "account_id": 2, "project": "UV 固化改造", "amount": 63000,
     "due": "2026-09-30", "days": -63, "owner": "孙凯(SK)", "follow_note": "卡在采购审批，等对方副总签字"},
    {"account": "嘉兴联创标签", "account_id": 3, "project": "柔印 UV 单元", "amount": 42000,
     "due": "2026-10-05", "days": -58, "owner": "孙凯(SK)", "follow_note": ""},
    {"account": "苏州华印科技", "account_id": 4, "project": "样品线设备", "amount": 28000,
     "due": "2026-10-22", "days": -41, "owner": "孙凯(SK)", "follow_note": ""},
    {"account": "昆山雅美包装", "account_id": 5, "project": "备件与耗材", "amount": 12000,
     "due": "2026-11-06", "days": -26, "owner": "孙凯(SK)", "follow_note": ""},
]

payload = {
    "as_of": "2026-12-02",
    "view": "person",
    "team": None,
    "bu": "ALL",
    "scope": {"role": "SALES", "can_see_all": False, "team": "CN_LABEL",
              "teams": ["CN_LABEL"], "me": 1},
    "user": {"id": 1, "name": "孙凯(SK)"},
    "period": {"mtd": "2026-12", "ytd": "2026"},
    "teams": [
        {"code": "CN_LABEL", "name": "中国标签", "members": ["孙凯(SK)", "唐勇(Mark Tang)"],
         "mtd": {"sale": 986000, "target": 1200000, "rate": 0.8217},
         "ytd": {"sale": 8868000, "target": 12000000, "rate": 0.739},
         "pipeline": 4260000, "manager": None},
        {"code": "ASIA_LABEL", "name": "亚洲标签", "members": [], "mtd": {"sale": 402000},
         "ytd": {"sale": 5120000, "target": 8000000, "rate": 0.64}, "pipeline": 2100000, "manager": None},
        {"code": "OVERSEA_LABEL", "name": "海外标签", "members": [],
         "mtd": {"sale": 318000, "target": 700000, "rate": 0.4543},
         "ytd": {"sale": 3970000, "target": 7000000, "rate": 0.5671}, "pipeline": 1860000, "manager": None},
        {"code": "UV", "name": "UV 系统", "members": [], "mtd": {"sale": 205000, "target": 400000, "rate": 0.5125},
         "ytd": {"sale": 2410000, "target": 5000000, "rate": 0.482}, "pipeline": 980000, "manager": None},
    ],
    "people": [
        {"id": 1, "name": "孙凯(SK)", "team": "CN_LABEL", "role": "SALES",
         "label": {"funnel": [], "industry": [], "ytd": 3826000, "states": [], "customers": 18},
         "uv": {"funnel": [], "industry": [], "ytd": 442000, "states": [], "customers": 4},
         "all": {"mtd": {"sale": 386000, "target": 500000, "rate": 0.772},
                 "ytd": {"sale": 4268000, "target": 6000000, "rate": 0.7113},
                 "open": 1280000}},
    ],
    "customer": {
        "label": {"customers": 18, "ytd": 3826000,
                  "funnel": [{"stage": "START", "count": 6, "accounts": 6, "cny": 0},
                             {"stage": "30", "count": 5, "accounts": 4, "cny": 0},
                             {"stage": "60", "count": 3, "accounts": 3, "cny": 0},
                             {"stage": "90", "count": 2, "accounts": 2, "cny": 0},
                             {"stage": "100", "count": 1, "accounts": 1, "cny": 0},
                             {"stage": "LOST", "count": 4, "accounts": 3, "cny": 0},
                             {"stage": "CLOSE", "count": 0, "accounts": 0, "cny": 0}],
                  "states": [{"state": "APPROACH", "count": 9, "share": 0.5},
                             {"state": "CLOSE", "count": 7, "share": 0.39},
                             {"state": "LOST", "count": 2, "share": 0.11}],
                  "industry": []},
        "uv": {"customers": 4, "ytd": 442000, "funnel": [], "states": [], "industry": []},
    },
    "pipeline": {"label": {"months": [], "next3": {}, "next6": {}, "stages": [], "no_date": {}},
                 "uv": {"months": [], "next3": {}, "next6": {}, "stages": [], "no_date": {}}},
    "credit": {
        "paid": {"ytd": 3742000, "mtd": 412000, "basis": "按 paid_at 归属期间", "has_data": True},
        "dso": {"days": 48.8, "receivable": 620000, "daily_sales": 12702.4,
                "basis": "YTD 销售额 ÷ 336 天", "target": 60, "has_data": True},
        "limit": 900000, "used": 620000, "used_rate": 0.6889,
        "overdue": {"count": 12, "amount": 242000, "customers": 5, "worst_days": 97,
                    "untracked": 7, "rows": rows},
        "upcoming": {"count": 2, "amount": 86000,
                     "rows": [{"account": "嘉兴联创标签", "account_id": 3, "amount": 46000,
                               "due": "2026-12-05", "days": 3},
                              {"account": "苏州华印科技", "account_id": 4, "amount": 40000,
                               "due": "2026-12-08", "days": 6}]},
        "scope": "SELF",
    },
}

out = ROOT / "data" / "mock_payload.json"
out.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
print(out, "ok")
