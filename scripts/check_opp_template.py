# -*- coding: utf-8 -*-
"""按「商机模板 v1」门禁校验：能推进到哪一阶段、逐项列出还缺什么。

用法：
  python scripts/check_opp_template.py ..\\商机档案-20261124.json
  python scripts/check_opp_template.py ..\\商机模板-空白.json

输出每条记录：当前阶段 / 可推进上限 / 下一阶段缺失项（逐项，不整段罗列）。
退出码：0 正常；2 文件读不到或格式不对。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

BU_OK = {"UV", "UV_SYSTEM", "LABEL"}
DECISION_ROLES = ("采购", "决策", "老板", "总经理", "总监")


def s(v) -> str:
    return (v or "").strip() if isinstance(v, str) else ("" if v is None else str(v))


def has(rec: dict, key: str) -> bool:
    v = rec.get(key)
    if isinstance(v, (list, dict)):
        return any(s(x) for x in (v if isinstance(v, list) else v.values()))
    return bool(s(v))


def contacts_ok(rec: dict) -> bool:
    return any(s(c.get("name")) for c in (rec.get("contacts") or []))


def items_ok(rec: dict) -> bool:
    for i in rec.get("items") or []:
        m = s(i.get("model"))
        if m and not m.startswith("待"):
            return True
    return False


def buyer_engaged(rec: dict) -> bool:
    return any(s(c.get("name")) and c.get("engaged")
               and any(k in s(c.get("role")) for k in DECISION_ROLES)
               for c in (rec.get("contacts") or []))


def contact_reachable(rec: dict) -> bool:
    """联系方式：有姓名，且至少一种可触达方式（电话/邮箱/微信）。"""
    for c in rec.get("contacts") or []:
        if s(c.get("name")) and (s(c.get("phone")) or s(c.get("email")) or s(c.get("wechat"))):
            return True
    return False


# (阶段, [(缺失项名称, 判定函数)]) —— 顺序即推进顺序，全部通过才允许进入该阶段
# 口径由业务方定义（2026-11-24 定稿），不是技术推导，改动须业务确认。
GATES: list[tuple[str, list[tuple[str, object]]]] = [
    ("START", [
        ("客户名称", lambda r: has(r, "customer")),
        ("商机名称", lambda r: has(r, "name")),
    ]),
    ("30", [
        ("产线（哪条线/研发或量产）", lambda r: has(r, "production_line")),
        ("应用场景", lambda r: has(r, "application")),
        ("意向设备（型号或待选型说明）", lambda r: items_ok(r) or has(r, "device")),
        ("工艺（关键参数）", lambda r: has(r, "params")),
        ("联系方式（姓名+电话/邮箱）", contact_reachable),
    ]),
    ("60", [
        ("设备装机数量", lambda r: has(r, "installed")),
        ("年用量", lambda r: has(r, "annual_volume")),
        ("决策流程", lambda r: has(r, "decision_process")),
        ("付款条件", lambda r: has(r, "payment_terms")),
        ("最终客户", lambda r: has(r, "end_customer")),
        ("图纸（编号/版本）", lambda r: has(r, "drawing_ref")),
        ("测试结论", lambda r: s(r.get("test_result")).upper() in ("PASS", "FAIL", "PENDING")),
    ]),
    ("90", [
        ("物流方式", lambda r: has(r, "logistics")),
        ("发票类型与税率", lambda r: has(r, "invoice_type")),
        ("预付款", lambda r: has(r, "prepayment")),
        ("交期", lambda r: has(r, "lead_time")),
        ("设备测试报告", lambda r: has(r, "test_report_ref")),
    ]),
    ("100", [
        ("复购或耗材订单", lambda r: bool(r.get("is_repurchase")) or has(r, "consumables_order")),
    ]),
]


def review(rec: dict) -> tuple[str, str, str | None, list[str]]:
    """返回 (当前阶段, 可推上限, 卡在哪个阶段, 该阶段缺失项)。"""
    reach, stuck, missing = "START", None, []
    for stage, rules in GATES:
        fail = [label for label, fn in rules if not fn(rec)]      # type: ignore[operator]
        if fail:
            stuck, missing = stage, fail
            break
        reach = stage
    return s(rec.get("stage") or "START").upper(), reach, stuck, missing


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print("用法：python scripts/check_opp_template.py <档案.json>")
        return 2
    path = Path(args[0])
    if not path.exists():
        print(f"文件不存在：{path}")
        return 2
    data = json.loads(path.read_text(encoding="utf-8"))
    recs = data.get("records") or [data]

    print(f"校验 {path.name}：{len(recs)} 条记录\n")
    over = 0
    for rec in recs:
        rid = s(rec.get("rid")) or "(无 id)"
        if rec.get("kind") and rec["kind"] != "OPP":
            print(f"{rid:16} 类型 {rec['kind']:8} → 不适用商机门禁（测试单/维修单另行校验）")
            continue
        cur, reach, stuck, missing = review(rec)
        bad = cur not in ("", "START") and reach != "CLOSE" and cur in [g[0] for g in GATES] \
            and [g[0] for g in GATES].index(cur) > [g[0] for g in GATES].index(reach)
        if bad:
            over += 1
        print(f"{rid:16} 当前 {cur:5} ｜ 可推到 {reach}" + ("   ⚠️ 阶段已超推，缺依据" if bad else ""))
        if missing:
            print(f"{'':16} 卡在 {stuck}，缺：{'、'.join(missing)}")

    print(f"\n合计 {len(recs)} 条，阶段超推 {over} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
