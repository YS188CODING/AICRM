# -*- coding: utf-8 -*-
"""
六阶段状态机 —— 全系统唯一真相源。

设计要点：
- 阶段是 Project 的属性，不是 Customer 的（一个客户可以同时有多个项目停在不同阶段）
- 每次转移都要「证据 + 门禁校验」，并落 StageTransition 审计
- 任何阶段都可能进 CLOSE，但 CLOSE 必须有枚举原因
- AI 无权调用 transition()，只有人（销售/主管）可以

单独可跑：python -m app.domain.stage_machine
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from enum import Enum
from typing import Any


class Stage(str, Enum):
    START = "START"
    S30 = "30"
    S60 = "60"
    S90 = "90"
    S100 = "100"
    CLOSE = "CLOSE"


class SampleMode(str, Enum):
    """30 → 60 的举证方式。不是业务线名，是「这类生意怎么证明有效」。

    标签材料：寄样、客户试贴、出测试报告。
    设备：没有样品可寄，举证方式是选型确认（打样/试机/工程师结论）。
    第三家公司若卖耗材，可能两种都要——所以这里按 mode 分派，不按公司名。
    """
    SAMPLE = "SAMPLE"        # 需要送样记录
    CONSULT = "CONSULT"      # 需要选型/测试结论


# 业务线 code 由租户配置决定（LABEL / UV_SYSTEM / MOLD_STEEL / ...），
# 代码里不再枚举公司业务线——新增一条业务线只改 yaml。
# 这里只保留「举证方式」这个与行业规律有关的枚举。


class CloseReason(str, Enum):
    NO_PRODUCT = "NO_PRODUCT"           # 无匹配产品（Label/System Finder 未命中）
    TEST_FAILED = "TEST_FAILED"         # 测试/咨询不通过
    PRICE = "PRICE"                     # 价格
    LEAD_TIME = "LEAD_TIME"             # 交期
    MOQ = "MOQ"                         # 起订量
    COMPETITOR = "COMPETITOR"           # 竞品已锁定
    PROJECT_CANCELLED = "PROJECT_CANCELLED"
    NO_RESPONSE = "NO_RESPONSE"         # 客户失联
    OTHER = "OTHER"                     # 必须补充说明


# 正常前进路径（CLOSE 可来自任意阶段）
NEXT_STAGE = {
    Stage.START: Stage.S30,
    Stage.S30: Stage.S60,
    Stage.S60: Stage.S90,
    Stage.S90: Stage.S100,
    Stage.S100: None,
    Stage.CLOSE: None,
}

# 阶段停留阈值（天）：超时进入告警/沉默池。数值应与销售总监确认后配置化。
STAGE_SLA_DAYS = {
    Stage.START: 7,
    Stage.S30: 45,
    Stage.S60: 60,
    Stage.S90: 90,
    Stage.S100: None,
    Stage.CLOSE: None,
}


@dataclass
class ProjectState:
    """只有门禁需要的最小字段集，避免把整个 ORM 对象塞进来"""
    stage: Stage
    business_unit: str                      # 配置里的业务线 code，如 LABEL / MOLD_STEEL
    stage_entered_at: date
    sample_mode: SampleMode = SampleMode.SAMPLE   # 由业务线配置推导，见 sample_mode_of()
    application_point: str | None = None
    contact_id: int | None = None
    source: str | None = None
    sample_records: list[dict[str, Any]] = field(default_factory=list)   # 送样记录
    test_result: str | None = None          # PASS / FAIL / PENDING
    annual_volume: str | None = None
    delivery_terms: dict[str, Any] | None = None   # 交付地/付款/币种/交期
    quote_id: int | None = None
    quote_confirmed: bool = False
    trial_orders: int = 0
    paid_orders: int = 0
    value_amount: float | None = None


@dataclass
class GateResult:
    ok: bool
    missing: list[str] = field(default_factory=list)     # 硬性缺失
    hints: list[str] = field(default_factory=list)       # 软提示
    target: Stage | None = None

    def message(self) -> str:
        if self.ok:
            return f"可以进入 {self.target.value}" if self.target else "无后续阶段"
        head = "门禁未通过：" if any("不允许" in m or "需先" in m for m in self.missing) else "缺少必填项："
        return head + "、".join(self.missing)


class GateError(ValueError):
    """门禁未通过。API 层直接转 409，把 missing 原样返回给前端做高亮。"""

    def __init__(self, result: GateResult):
        super().__init__(result.message())
        self.result = result


def _check_30(p: ProjectState) -> GateResult:
    missing, hints = [], []
    if not p.application_point:
        missing.append("应用点/工况")
    if not p.contact_id:
        missing.append("联系人")
    if not p.source or p.source == "UNKNOWN":
        missing.append("信息来源渠道")
    if not p.value_amount:
        hints.append("建议补充目标年用量，否则 60 阶段算不出金额")
    return GateResult(not missing, missing, hints, Stage.S30)


def sample_mode_of(bu_code: str | None) -> SampleMode:
    """业务线 → 举证方式。配置里可显式写 sample_mode，没写就按设备/非设备推断。

    推断规则只有一条：需要「试机/打样」而不是「寄材料」的，走 CONSULT。
    这条规则写在代码里是对的——它是行业规律，不是某家公司的偏好。
    """
    try:
        from app.core.tenant import TENANT
        b = TENANT.bu(bu_code)
    except Exception:      # 配置模块不可用时不拖垮状态机
        b = None
    explicit = getattr(b, "sample_mode", "") if b else ""
    if explicit in (SampleMode.SAMPLE.value, SampleMode.CONSULT.value):
        return SampleMode(explicit)
    code = (bu_code or "").upper()
    return SampleMode.CONSULT if ("UV" in code or "SYSTEM" in code or "EQUIP" in code) \
        else SampleMode.SAMPLE


def _check_60(p: ProjectState) -> GateResult:
    """30 → 60：必须有送样或设备选型确认。这就是你说的『销售确认按钮』。"""
    missing, hints = [], []
    if p.sample_mode == SampleMode.SAMPLE:
        if not p.sample_records:
            missing.append("送样记录（型号+数量+日期）")
        elif not all(r.get("product") and r.get("sent_at") for r in p.sample_records):
            missing.append("送样记录不完整（需型号与寄出日期）")
        hints.append("确认按钮需选择触发证据：哪次送样")
    else:  # 设备/模具：无样品，改成选型确认（选型结论或工程师结论）
        if not p.application_point:
            missing.append("工况参数（能量/照射距离/固化方式）")
        hints.append("确认按钮需选择触发证据：哪份选型/试机结论")
    return GateResult(not missing, missing, hints, Stage.S60)


def _check_90(p: ProjectState) -> GateResult:
    missing, hints = [], []
    if p.test_result != "PASS":
        missing.append("测试结论＝通过")
    if not p.annual_volume:
        missing.append("现在用量/年用量")
    terms = p.delivery_terms or {}
    for key, label in (("delivery_place", "交付地"), ("payment_terms", "付款条件"),
                       ("currency", "币种")):
        if not terms.get(key):
            missing.append(label)
    if not (p.quote_id and p.quote_confirmed):
        missing.append("已确认的报价单")
    hints.append("金额未填时无法进入预测看板，建议同步 `value_amount`")
    return GateResult(not missing, missing, hints, Stage.S90)


def _check_100(p: ProjectState) -> GateResult:
    missing, hints = [], []
    if p.trial_orders < 2:
        missing.append("试单数量 ≥ 2（当前 %d）" % p.trial_orders)
    if p.paid_orders < 1:
        missing.append("至少 1 张已回款订单")
    hints.append("经验：2-3 张试验单后转稳定复购，可据此设置自动提醒")
    return GateResult(not missing, missing, hints, Stage.S100)


CHECKS = {
    Stage.S30: _check_30,
    Stage.S60: _check_60,
    Stage.S90: _check_90,
    Stage.S100: _check_100,
}


def check_gate(p: ProjectState) -> GateResult:
    """校验当前阶段能否前进到下一阶段"""
    target = NEXT_STAGE[p.stage]
    if target is None:
        return GateResult(False, [], ["当前阶段无后续阶段"], None)
    return CHECKS[target](p)


@dataclass
class StageTransition:
    """审计记录：任何阶段变化都必须有一条，报表与追责都依赖它"""
    project_id: int
    from_stage: Stage
    to_stage: Stage
    occurred_at: datetime
    actor_id: int
    evidence: dict[str, Any]          # 触发证据：sample_id / quote_id / interaction_id
    gate_snapshot: dict[str, Any]     # 转移时刻的项目快照（防篡改追溯）
    close_reason: CloseReason | None = None
    note: str | None = None


def transition(p: ProjectState, *, actor_id: int, to: Stage,
               evidence: dict[str, Any] | None = None,
               close_reason: CloseReason | None = None,
               note: str | None = None,
               now: datetime | None = None) -> StageTransition:
    """执行阶段转移。只允许：前进一格 或 任意阶段 → CLOSE。"""
    now = now or datetime.now()
    evidence = evidence or {}

    if to == Stage.CLOSE:
        if close_reason is None:
            raise GateError(GateResult(False, ["关闭原因（枚举）"], [], Stage.CLOSE))
        if close_reason == CloseReason.OTHER and not note:
            raise GateError(GateResult(False, ["选择 OTHER 时必须填写说明"], [], Stage.CLOSE))
    else:
        if p.stage == Stage.CLOSE:
            raise GateError(GateResult(False, ["已关闭项目需先走『重新激活』审批"], [], to))
        gate = check_gate(p)
        expected = gate.target
        if to != expected:
            raise GateError(GateResult(False, [f"不允许跨阶段：{p.stage.value} → {to.value}，"
                                               f"只能到 {expected.value if expected else '无'}"], [], to))
        if not gate.ok:
            raise GateError(gate)
        if not evidence:
            raise GateError(GateResult(False, ["触发证据（送样/报价/跟进记录）"], [], to))

    tr = StageTransition(
        project_id=0,
        from_stage=p.stage, to_stage=to, occurred_at=now, actor_id=actor_id,
        evidence=evidence,
        # dataclasses.asdict 而非 __dict__：后者在 slots/嵌套 dataclass 下会漏字段，
        # 且 Pydantic/ORM 包装后的对象不一定有完整 __dict__
        gate_snapshot={k: (v.value if isinstance(v, Enum) else v)
                       for k, v in asdict(p).items() if k != "sample_records"},
        close_reason=close_reason, note=note,
    )
    p.stage = to
    p.stage_entered_at = now.date()
    return tr


def sla_status(p: ProjectState, today: date | None = None) -> dict[str, Any]:
    """阶段停留健康度：首页卡片变色与拜访计划排序都靠它"""
    today = today or date.today()
    days = (today - p.stage_entered_at).days
    limit = STAGE_SLA_DAYS.get(p.stage)
    if limit is None:
        return {"days": days, "limit": None, "level": "n/a"}
    ratio = days / limit
    level = "ok" if ratio < 0.7 else ("warn" if ratio <= 1 else "overdue")
    return {"days": days, "limit": limit, "level": level}


if __name__ == "__main__":
    # 自检：一条 30 → 60 → 90 的正常路径 + 两个典型失败
    proj = ProjectState(
        stage=Stage.S30, business_unit="LABEL", stage_entered_at=date(2026, 9, 1),
        application_point="贴PCB过回流焊300℃、耐碱性清洗液", contact_id=101,
        source="EXPO", value_amount=180000,
    )
    print("30→60 无送样:", check_gate(proj).message())        # 应失败
    proj.sample_records = [{"product": "E-8531", "sent_at": "2026-09-12", "qty": "5m"}]
    tr = transition(proj, actor_id=1, to=Stage.S60, evidence={"sample": "E-8531"})
    print("30→60 成功:", tr.from_stage.value, "→", tr.to_stage.value)
    proj.test_result = "PASS"
    print("60→90 缺商务:", check_gate(proj).message())        # 应失败
    proj.annual_volume = "1200㎡/年"
    proj.delivery_terms = {"delivery_place": "苏州", "payment_terms": "月结30", "currency": "CNY"}
    proj.quote_id, proj.quote_confirmed = 9001, True
    tr = transition(proj, actor_id=1, to=Stage.S90, evidence={"quote_id": 9001})
    print("60→90 成功:", tr.from_stage.value, "→", tr.to_stage.value, sla_status(proj))
    print("跨阶段:", end=" ")
    try:
        transition(proj, actor_id=1, to=Stage.S100, evidence={"x": 1})
    except GateError as e:
        print(e)
    print("关闭需原因:", end=" ")
    try:
        transition(proj, actor_id=1, to=Stage.CLOSE)
    except GateError as e:
        print(e)
