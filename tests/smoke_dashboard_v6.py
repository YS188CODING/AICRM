# -*- coding: utf-8 -*-
"""DASHBOARD v6 冒烟：四段结构 + 三种角色可见范围。

跑法：
    DATABASE_URL=sqlite:///demo.db DEMO_MODE=true python tests/smoke_dashboard_v6.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.domain.dashboard_v6 import summary   # noqa: E402
from app.main import engine                    # noqa: E402

FAIL = []
OK = []


def chk(name, cond):
    (OK if cond else FAIL).append(name)
    print(("  [ok] " if cond else "  [!!] ") + name)


def main() -> int:
    d = summary(engine, actor_role="ADMIN", actor_name="孙凯")
    print("== 结构 ==")
    chk("四段都在", all(k in d for k in ("teams", "customer", "pipeline", "credit")))
    chk("四个团队", len(d["teams"]) == 4)
    chk("每个团队有 MTD/YTD", all("mtd" in x and "ytd" in x for x in d["teams"]))
    chk("LABEL/UV 漏斗各 6 段（含 CLOSE）", len(d["customer"]["label"]["funnel"]) == 6
        and len(d["customer"]["uv"]["funnel"]) == 6)
    chk("行业比例有数据", bool(d["customer"]["label"]["industry"]))
    chk("未来 6 个月", len(d["pipeline"]["label"]["months"]) == 6)
    chk("3 个月合计 ≤ 6 个月合计",
        d["pipeline"]["label"]["next3"]["cny"] <= d["pipeline"]["label"]["next6"]["cny"])
    chk("CREDIT 四块", all(k in d["credit"] for k in ("limit", "used", "overdue", "upcoming")))

    print("== 角色可见范围 ==")
    chk("管理员看四个团队", d["scope"]["can_see_all"] and len(d["scope"]["teams"]) == 4)

    m = summary(engine, actor_role="SALES_MANAGER", actor_team="UV", actor_name="黄凯")
    chk("经理只看到本团队", len(m["teams"]) == 1 and m["teams"][0]["code"] == "UV")
    chk("经理看本团队全部人", len(m["people"]) >= 2)
    chk("经理看本队商机", all(x["team"] == "UV" for x in m["people"]))

    s = summary(engine, view="person", actor_role="SALES", actor_team="UV",
                actor_name="演示用户")
    chk("销售团队口径只有本队", len(s["teams"]) == 1)
    chk("销售个人口径只有自己", len(s["people"]) == 1 and s["people"][0]["name"] == "演示用户")
    chk("销售看不到同事金额", all(p["name"] == "演示用户" for p in s["people"]))
    chk("销售 CREDIT 只算自己客户", s["credit"]["scope"] == "SELF")
    chk("销售授信额度小于全公司", s["credit"]["limit"] < d["credit"]["limit"])
    m2 = summary(engine, actor_role="SALES_MANAGER", actor_team="UV", actor_name="黄凯")
    chk("经理 CREDIT 是本团队", m2["credit"]["scope"] == "TEAM")
    chk("管理员 CREDIT 是全公司", d["credit"]["scope"] == "ALL")
    chk("逾期有追踪字段", all("follow_up" in r and "follow_note" in r
                             for r in d["credit"]["overdue"]["rows"]))
    chk("7 天内到期带联系人电话", all(r.get("phone") for r in d["credit"]["upcoming"]["rows"]))

    # 经理兼 KA：团队数字要能拆出经理本人
    with_mgr = [x for x in d["teams"] if x.get("manager")]
    chk("团队业绩可拆经理本人 KA", bool(with_mgr))
    if with_mgr:
        x = with_mgr[0]
        chk("经理 KA 有金额或明确为 0", x["manager"]["mtd"]["sale"] is not None)
        chk("经理 KA 占比是团队内占比", 0 <= (x["manager"]["mtd"]["share"] or 0) <= 1.5)

    print(f"\nDASHBOARD v6 冒烟：{len(OK)} 通过，{len(FAIL)} 失败")
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
