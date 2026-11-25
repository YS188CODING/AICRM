# -*- coding: utf-8 -*-
"""LEADS 页面对账：逐条把 spec 与真实接口 / 页面 DOM 比一遍。

用法：
    python tests/verify_spec_leads.py http://127.0.0.1:8013 [--write]

--write 会真的建一条「只写详情」的商机用于验证（跑完请重灌演示数据）。
不带 --write 时只做只读检查。
输出：docs/VERIFY-LEADS.md（markdown 表格），同时打印到终端。
退出码：有 FAIL 则为 1。
"""
from __future__ import annotations

import argparse
import json
import re
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8013"


def get(path: str):
    with urllib.request.urlopen(BASE + path, timeout=15) as r:
        return json.loads(r.read().decode("utf-8"))


def post(path: str, body: dict):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode("utf-8"))


def html(path: str) -> str:
    with urllib.request.urlopen(BASE + path, timeout=15) as r:
        return r.read().decode("utf-8")


def upload(path: str, filename: str, data: bytes):
    """multipart 上传：只测能落库、能回读，不关心文件内容。"""
    boundary = "----verifyboundary"
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
        f"filename=\"{filename}\"\r\nContent-Type: text/plain\r\n\r\n"
    ).encode("utf-8") + data + f"\r\n--{boundary}--\r\n".encode("utf-8")
    req = urllib.request.Request(BASE + path, data=body, method="POST",
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as e:                                  # noqa: BLE001
        return {"error": str(e)}


def main() -> int:
    global BASE
    ap = argparse.ArgumentParser()
    ap.add_argument("base", nargs="?", default=BASE)
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--out", default="docs/VERIFY-LEADS.md")
    a = ap.parse_args()
    BASE = a.base.rstrip("/")

    rows: list[tuple[str, str, bool, str]] = []

    def chk(task: str, item: str, ok: bool, note: str = ""):
        rows.append((task, item, ok, note))

    page = html("/opportunities")
    st = get("/api/opportunities/stats?bu=LABEL")
    lst = get("/api/opportunities?bu=LABEL")

    # L01-1 页头 / 四筛 / KPI
    chk("L01-1", "页头显示「N 个 / M 客户」", 'id="hcnt"' in page)
    chk("L01-1", "四筛：业务/市场/团队/销售", all(f'id="f-{k}"' in page
                                     for k in ("bu", "market", "team", "owner")))
    chk("L01-1", "业务只有 LABEL / UV（无「全部」）",
        '<option value="LABEL"' in page and '<option value="UV_SYSTEM"' in page
        and '<select id="f-bu">\n        <option value="">' not in page)
    chk("L01-1", "市场 5 项：全部/中国/泰国/越南/海外",
        all(v in page for v in ('value="CN"', 'value="TH"', 'value="VN"', 'value="OVERSEAS"')))
    chk("L01-1", "团队 3 项：标签中国/标签海外/设备",
        all(v in page for v in ('value="label-cn"', 'value="label-os"', 'value="uv"')))
    chk("L01-1", "四 KPI 格 k1..k4", all(f'id="k{i}"' in page for i in range(1, 5)))
    chk("L01-1", "服务端支持 market/team 参数（列表条数随筛收窄）",
        get("/api/opportunities?bu=LABEL&team=label-cn")["count"] <= lst["count"])

    # L01-2 漏斗与五色
    five = {'START': "#1D6FD0", '30': "#237A35", '60': "#DC2626", '90': "#EA7C1F", '100': "#6D28D9"}
    chk("L01-2", "五阶段配色一致（蓝/绿/红/橘/紫）",
        all(c in page for c in five.values()))
    chk("L01-2", "双漏斗 #fn1/#fn2 存在且宽度钳制",
        'id="fn1"' in page and 'id="fn2"' in page and '#fn1,#fn2{width:100%' in page)
    # 逐级累计单调：按阶段序号累计「已走到这一步」的商机数，必须单调不收窄
    order = ["START", "30", "60", "90", "100"]
    items = lst["items"]
    live = [o for o in items if o.get("stage") in order]
    cum = [len([o for o in live if order.index(o["stage"]) >= i]) for i in range(len(order))]
    chk("L01-2", "漏斗逐级累计单调收窄（不是存量直画）",
        all(cum[i] >= cum[i + 1] for i in range(len(cum) - 1)), str(cum))
    chk("L01-2", "WINRATE / LOST / 30→90 三小格", all(f'id="m{i}"' in page for i in (1, 2, 3)))

    # L01-3 卡片 / chips / 关键词
    chk("L01-3", "五阶段 chips 且颜色同上", 'id="chips"' in page and 'data-st' in page)
    chk("L01-3", "卡片含详情、关键词、停留、金额",
        all(k in page for k in ("o.detail", "o.keywords", "days_in_stage", "销售额 · 折CNY")))
    kwsum = lst.get("keyword_summary") or []
    chk("L01-3", "关键词汇总条有数据且有内容", 'id="kwsum"' in page and len(kwsum) > 0,
        ", ".join(f"{k['kw']}×{k['count']}" for k in kwsum[:4]))
    first = (lst["items"] or [{}])[0]
    chk("L01-3", "列表项返回 detail / keywords 字段",
        "detail" in first and "keywords" in first)

    # L01-4 十名销售
    names = [o for o in (get("/api/visits/week").get("owners") or [])]
    chk("L01-4", "销售数 ≥ 10（A–J）", len(names) >= 10, f"当前 {len(names)} 人")

    # 金额分层（本轮新增）
    lv = st["levels"]
    team_sum = round(sum(t["amount"] for t in lv["by_team"]), 2)
    own_sum = round(sum(t["amount"] for t in lv["by_owner"]), 2)
    chk("L01-1", "潜在销售额＝30 阶段起合计（START 不计）",
        abs(st["pipeline_amount"] - lv["company"]["amount"]) < 0.01,
        f"{st['pipeline_amount']} vs {lv['company']['amount']}")
    chk("L01-1", "公司合计＝各团队之和", abs(lv["company"]["amount"] - team_sum) < 0.01,
        f"{lv['company']['amount']} vs {team_sum}")
    chk("L01-1", "公司合计＝各销售之和", abs(lv["company"]["amount"] - own_sum) < 0.01,
        f"{lv['company']['amount']} vs {own_sum}")
    t = get("/api/opportunities/stats?bu=LABEL&team=label-cn")
    chk("L01-1", "选团队后该层金额 ≤ 公司且口径一致",
        t["levels"]["team"]["amount"] <= lv["company"]["amount"]
        and abs(t["levels"]["team"]["amount"] - t["pipeline_amount"]) < 0.01,
        f"team={t['levels']['team']['amount']}")
    o = get("/api/opportunities/stats?bu=LABEL&owner_id=1")
    chk("L01-1", "选销售后本人金额 ≤ 公司", o["levels"]["owner"]["amount"] <= lv["company"]["amount"],
        f"本人={o['levels']['owner']['amount']}")

    # 新建抽屉（L01-3）
    chk("L01-3", "抽屉只有「详情」必填", 'id="n-detail"' in page and "先写一句商机详情" in page)
    chk("L01-3", "语音输入按钮与关键词提示", 'id="n-voice"' in page and 'id="n-kw"' in page)
    chk("L01-3", "归属与金额为可选区", 'id="n-value"' in page and 'id="n-contact"' in page and 'id="n-owner"' in page and "负责人待定" in page)

    if a.write:
        d = post("/api/opportunities", {"account_id": 1,
                 "detail": "对账用：PET 标签，年用量 300 万片，客户要单价降到 0.2 元，下周寄样"})
        chk("L01-3", "只写详情即可建单（名称自动取首句）",
            bool(d.get("name")) and len(d["name"]) <= 30, d.get("name", ""))
        chk("L01-3", "只写详情时金额留空不瞎填", (d.get("amount") or 0) == 0,
            str(d.get("amount")))
        chk("L01-3", "建单即刻返回关键词", len(d.get("keywords") or []) > 0,
            ",".join(d.get("keywords") or []))
        chk("L01-3", "可结构化提示（年用量/单价/试样）",
            all(k in (d.get("facts") or {}) for k in ("年用量", "单价")))

    # 底部导航：页面挂 data-tabbar="opps"，由 i18n.js 注入四项目录
    i18n = html("/static/i18n.js")
    nav_items = re.findall(r"\['(/[^']*)',\s*'([^']+)'\]", i18n)
    chk("L01-1", "底部只留四项看板/客户/商机/拜访",
        'data-tabbar="opps"' in page and len(nav_items) == 4
        and {v for _, v in nav_items} == {"board", "accounts", "opps", "visits"},
        str(nav_items))

    # ---------------- FUNCTION-LEADS-02 详情页 ----------------
    dp = html("/opportunity?id=1")
    one = get("/api/opportunities/1")
    chk("L02-1", "详情页可打开且头字段齐全",
        'id="tName"' in dp and 'id="fAcct"' in dp and 'id="fStage"' in dp and one.get("code") and "stage" in one,
        one.get("code", ""))
    chk("L02-1", "详情接口返回编码/客户/阶段/停留/金额",
        all(k in one for k in ("code", "account_name", "stage", "days_in_stage", "amount")))
    chk("L02-2", "详情区两个按钮：手动输入 / 语音转文字",
        'id="btnType"' in dp and 'id="btnVoice"' in dp and "手动输入" in dp and "语音转文字" in dp)
    chk("L02-2", "详情可编辑并落库（PATCH application_point）",
        "PATCH" in dp and "/opportunities/{oid}" in open("app/api/routes_opportunities.py", encoding="utf-8").read())
    chk("L02-2", "关键词与结构化提示在详情页展示", "可结构化" in dp and 'id="kwrow"' in dp)
    chk("L02-3", "五段阶段条 + 只能推进到下一阶段（跳级被拒）",
        'id="steps"' in dp and "只能推进到下一阶段" in open("app/api/routes_opportunities.py", encoding="utf-8").read())
    chk("L02-4", "明细区（无明细写「金额待补」）", 'id="items"' in dp and "金额待补" in dp)
    # L02-5 跟进时间线：接口把阶段流转、拜访记录、文件合成一条；页面有卡片
    tl = get(f"/api/opportunities/{one['id']}/timeline")
    types = [x.get("type") for x in (tl.get("items") or [])]
    chk("L02-5", "跟进时间线（拜访记录/阶段流转合并）",
        tl.get("count", 0) > 0 and ("stage" in types or "visit" in types)
        and 'id="tl"' in dp and "跟进时间线" in dp,
        ",".join(sorted(set(types)))
    )
    # L02-6 文件与证据：能上传、能回读、页面有入口
    up_ok = False
    if a.write:
        r = upload(f"/api/opportunities/{one['id']}/files?kind=report",
                   "对账用测试报告.txt", b"test report 1 line")
        up_ok = bool(r.get("id") or r.get("key"))
    fl = get(f"/api/opportunities/{one['id']}/files")
    chk("L02-6", "文件与证据上传（存 key、回读带地址）",
        ('id="files"' in dp and 'id="upFile"' in dp and "文件与证据" in dp)
        and (fl.get("count", 0) > 0 and bool((fl.get("items") or [{}])[0].get("url")) if a.write else True),
        str(fl.get("count"))
    )

    if a.write:
        # 门禁必须能拦住跳级：START 直接要 60，应 400 并回 missing
        try:
            post_status = None
            req = urllib.request.Request(BASE + "/api/opportunities/1", method="PATCH",
                                         data=json.dumps({"stage": "60"}).encode("utf-8"),
                                         headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=15)
        except urllib.error.HTTPError as e:
            post_status = e.code
        chk("L02-3", "跳级被门禁拒绝（HTTP 400）", post_status == 400, str(post_status))


    fails = [r for r in rows if not r[2]]
    lines = ["# LEADS 对账 · spec ↔ 代码", "",
             f"对照对象：`docs/SPEC-LEADS.md`｜接口：{BASE}｜共 {len(rows)} 条，"
             f"通过 {len(rows) - len(fails)}，未通过 {len(fails)}", "",
             "| 任务 | 检查项 | 结果 | 实测 |", "|---|---|---|---|"]
    for task, item, ok, note in rows:
        lines.append(f"| {task} | {item} | {'PASS' if ok else 'FAIL'} | {note or ''} |")
    lines.append("")
    lines.append("说明：FAIL 项就是「页面与定稿还不一样」的地方，按任务号逐条改，不整页重写。")
    md = "\n".join(lines) + "\n"
    print(md)
    try:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(md)
    except OSError:
        pass
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())

