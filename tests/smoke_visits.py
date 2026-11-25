# -*- coding: utf-8 -*-
"""拜访写链路自测：周视图 → 新建计划 → 打卡 → 写记录 → 重复保存不重复 → 取消。

跑法（先起服务）：
    python tests/smoke_visits.py http://127.0.0.1:8013
"""
from __future__ import annotations

import sys
from datetime import date, timedelta

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8013"


def main() -> None:
    ok, fail = 0, []

    def check(name, cond, extra=""):
        nonlocal ok
        if cond:
            ok += 1
        else:
            fail.append(f"{name} {extra}")

    c = httpx.Client(base_url=BASE, timeout=30)
    week = c.get("/api/visits/week").json()
    check("周视图 200", "days" in week and len(week["days"]) == 7, str(week)[:150])
    check("七天是周一到周日", week["days"][0]["weekday"] == "一" and week["days"][-1]["weekday"] == "日")
    check("统计带打卡/记录率", set(week["stats"]) >= {"plans", "checked", "records", "record_check" if False else "checkin_rate"}, str(week["stats"]))

    # 拿一个带计划的项目做样本；没有就借第一条商机的 id
    sample = None
    for d in week["days"]:
        if d["plans"]:
            sample = d["plans"][0]
            break
    pid = sample["project_id"] if sample else 1

    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    r = c.post("/api/visits/plans", json={"project_id": pid, "visit_date": tomorrow,
                                          "time_slot": "15:00", "goal": "自测：确认年用量"})
    check("新建计划 200", r.status_code == 200, r.text[:150])
    plan_id = r.json().get("id")
    check("计划有 id", isinstance(plan_id, int), str(r.json()))

    # 新计划出现在周视图里
    w2 = c.get("/api/visits/week").json()
    found = [p for d in w2["days"] for p in d["plans"] if p["id"] == plan_id]
    check("周视图能看到新计划", bool(found), str(len(found)))

    # 打卡：带坐标
    r = c.post(f"/api/visits/plans/{plan_id}/checkin", json={"lat": 31.2304, "lng": 121.4737})
    check("打卡 200", r.status_code == 200 and r.json()["status"] == "CHECKED", r.text[:150])
    r2 = c.post(f"/api/visits/plans/{plan_id}/checkin", json={"lat": 31.2304, "lng": 121.4737})
    check("重复打卡不报错", r2.status_code == 200, r2.text[:120])

    # 写记录
    body = {"consensus": "客户认可试样良率", "needs": "要一份同批次检测报告",
            "next_step": "下周带商务谈账期", "next_at": tomorrow,
            "supports": [{"kind": "生产", "requirement": "8 千片排产确认"}]}
    r = c.post(f"/api/visits/plans/{plan_id}/record", json=body)
    check("写记录 200", r.status_code == 200 and r.json()["status"] == "SUBMITTED", r.text[:150])

    w3 = c.get("/api/visits/week").json()
    p3 = [p for d in w3["days"] for p in d["plans"] if p["id"] == plan_id][0]
    check("计划变 DONE", p3["status"] == "DONE", p3["status"])
    check("记录回读到共识", p3["record"] and p3["record"]["consensus"] == "客户认可试样良率", str(p3["record"])[:120])
    check("支持项落库", p3["record"]["supports"] and p3["record"]["supports"][0]["kind"] == "生产")

    # 再保存一次：更新而不是新建
    body2 = dict(body, consensus="客户认可试样良率（改）", supports=[{"kind": "报价", "requirement": "年度价"}])
    c.post(f"/api/visits/plans/{plan_id}/record", json=body2)
    w4 = c.get("/api/visits/week").json()
    p4 = [p for d in w4["days"] for p in d["plans"] if p["id"] == plan_id][0]
    check("重复保存是更新", p4["record"]["consensus"].endswith("（改）"), p4["record"]["consensus"])
    check("支持项被替换而非叠加", [x["kind"] for x in p4["record"]["supports"]] == ["报价"],
          str(p4["record"]["supports"]))

    # 非法支持类型被拒
    r = c.post(f"/api/visits/plans/{plan_id}/record",
               json={"supports": [{"kind": "玄学", "requirement": "x"}]})
    check("非法支持类型 400", r.status_code == 400, r.text[:120])

    # 取消
    r = c.patch(f"/api/visits/plans/{plan_id}", json={"action": "cancel"})
    check("取消 200", r.status_code == 200 and r.json()["status"] == "CANCELLED", r.text[:120])
    r = c.post(f"/api/visits/plans/{plan_id}/checkin", json={})
    check("取消后不能打卡", r.status_code == 409, r.text[:120])

    # 记录列表
    recs = c.get("/api/visits/records").json()
    check("记录列表有数据", recs["records"], str(recs)[:120])

    print(f"PASS {ok} / {ok + len(fail)}")
    for f in fail:
        print("  FAIL:", f)
    sys.exit(0 if not fail else 1)


if __name__ == "__main__":
    main()
