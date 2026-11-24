# -*- coding: utf-8 -*-
"""SQLModel 表定义：六实体 + 阶段审计。字段命名保持英文，注释中文，方便后续接 BI。"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from sqlmodel import Field, SQLModel
from sqlmodel import DateTime

def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Account(SQLModel, table=True):
    __tablename__ = "account"
    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(index=True)
    name_norm: str = Field(index=True, unique=True, description="归一化公司名，去重键")
    credit_code: str | None = Field(default=None, description="统一社会信用代码")
    customer_type: str = Field(default="UNKNOWN", description="CONVERTER/CHANNEL/END_USER/INTEGRATOR")
    country: str = "CN"
    region_raw: str | None = None          # 原表写的「苏州」「华中西」
    region_bucket: str | None = None       # 映射后的大区
    team: str | None = None
    owner_id: int | None = Field(default=None, foreign_key="user.id")
    lifecycle: str = Field(default="POTENTIAL", description="POTENTIAL/ACTIVE/DORMANT/LOST")
    currency: str = "CNY"
    payment_terms: str | None = None
    created_at: datetime = Field(default_factory=utcnow)


class Contact(SQLModel, table=True):
    __tablename__ = "contact"
    id: int | None = Field(default=None, primary_key=True)
    account_id: int = Field(foreign_key="account.id", index=True)
    name: str
    role: str | None = None                # 技术/采购/老板/生产
    phone: str | None = None
    email: str | None = None
    is_primary: bool = False


class Project(SQLModel, table=True):
    __tablename__ = "project"
    id: int | None = Field(default=None, primary_key=True)
    account_id: int = Field(foreign_key="account.id", index=True)
    owner_id: int | None = Field(default=None, foreign_key="user.id")
    code: str | None = Field(default=None, index=True, description="商机编码 OPP-U-2611-0001，服务端生成后不可改")
    name: str | None = Field(default=None, description="商机名称（客户项目名），销售填写")
    business_unit: str = "LABEL"           # LABEL / UV_SYSTEM（一条商机只属一条业务线）
    country: str | None = Field(default=None, description="项目落地国：CN/TH/VN/OVERSEAS，空则继承客户")
    stage: str = Field(default="START", index=True)
    stage_entered_at: date = Field(default_factory=date.today)
    application_point: str | None = None   # 工况描述，原样保留销售口述
    competitor: str | None = None
    products: str | None = None            # 逗号分隔，后续可拆关联表
    recommend_reason: str | None = None
    source: str = Field(default="UNKNOWN")
    annual_volume: str | None = None
    currency: str = Field(default="CNY")   # CNY/THB/VND/USD/MYR
    next_action: str | None = None         # 下一步动作，拜访计划页直接展示
    value_amount: Decimal | None = None
    value_basis: str | None = None         # 年用量×单价 / 历史复购 / 客户自述 / 预估
    value_confidence: str | None = None    # HIGH/MEDIUM/LOW
    expected_close_date: date | None = None
    delivery_terms: str | None = None      # JSON 字符串（SQLite 兼容），PG 用 JSONB
    test_result: str | None = None         # PASS / FAIL / PENDING，60→90 门禁的硬条件
    close_reason: str | None = None
    external_ref: str | None = Field(default=None, unique=True, description="幂等键：来源文件+行号")


class Interaction(SQLModel, table=True):
    __tablename__ = "interaction"
    id: int | None = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    contact_id: int | None = Field(default=None, foreign_key="contact.id")
    type: str = "NOTE"                     # CALL/VISIT/SAMPLE/TEST/QUOTE/ORDER/NOTE
    source: str = "EXCEL_IMPORT"           # EXCEL_IMPORT / MANUAL / VOICE / LIXIAO_SYNC
    content_raw: str | None = None         # 原文（可能是泰语/越南语/英语）
    content_summary: str | None = None     # AI 整理稿，需人确认
    content_lang: str | None = None        # zh/en/th/vi，原文语言
    content_zh: str | None = None          # 统一的中文摘要（老板看中文）
    tags: str | None = None                # 逗号分隔的阶段信号
    ai_model: str | None = None            # 产出该草稿的模型，便于追溯
    ai_confidence: float | None = None
    ai_evidence: str | None = None         # JSON：字段 → 原文依据
    occurred_at: datetime | None = None    # Excel 导入时为空，UI 上显示「无日期（导入）」
    created_by: int | None = None
    confirmed: bool = False


class Quote(SQLModel, table=True):
    __tablename__ = "quote"
    id: int | None = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    version: int = 1
    status: str = "DRAFT"                  # DRAFT/CONFIRMED/SENT/WON/LOST
    currency: str = "CNY"
    amount: Decimal = Decimal(0)
    breakdown: str | None = None           # JSON：逐行算式，可渲染成报价单
    created_by: int | None = None
    confirmed_by: int | None = None
    created_at: datetime = Field(default_factory=utcnow)


class StageTransitionLog(SQLModel, table=True):
    __tablename__ = "stage_transition"
    id: int | None = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    from_stage: str
    to_stage: str
    actor_id: int
    evidence: str | None = None            # JSON
    gate_snapshot: str | None = None       # JSON
    close_reason: str | None = None
    note: str | None = None
    occurred_at: datetime = Field(default_factory=utcnow)


class User(SQLModel, table=True):
    __tablename__ = "user"
    id: int | None = Field(default=None, primary_key=True)
    name: str
    email: str | None = None
    team: str | None = None
    role: str = "SALES"                    # SALES/SALES_MANAGER/MARKETING/ADMIN/BOSS
    wecom_userid: str | None = Field(default=None, index=True)
    ui_lang: str = "zh"                    # 界面语言：zh/en/th/vi
    input_lang: str = "zh"                 # 语音录入默认识别语言


class VisitPlan(SQLModel, table=True):
    """周拜访计划。由 AI 生成草稿、销售确认后落库，拜访完成回写 status。"""
    __tablename__ = "visit_plan"
    id: int | None = Field(default=None, primary_key=True)
    week_start: date = Field(index=True)          # 周一
    owner_id: int | None = Field(default=None, foreign_key="user.id")
    project_id: int = Field(foreign_key="project.id", index=True)
    goal: str | None = None                        # 本次拜访可验收的目标
    questions: str | None = None                   # JSON 数组，按销售工作语言
    status: str = "PLANNED"                        # PLANNED/DONE/CANCELLED
    created_at: datetime = Field(default_factory=utcnow)


class Vocabulary(SQLModel, table=True):
    """多语言词表：本地团队常用说法 → 标准中文含义，用于提升摘录准确率。"""
    __tablename__ = "vocabulary"
    id: int | None = Field(default=None, primary_key=True)
    lang: str = Field(index=True)                  # th/vi/en
    term: str                                      # 当地说法，如「ตารางเมตร」
    meaning_zh: str                                # 标准中文，如「平方米」
    category: str = "TERM"                         # TERM/UNIT/CHEM/STAGE
    created_at: datetime = Field(default_factory=utcnow)


class Product(SQLModel, table=True):
    """选品库：我方产品主数据。spec/features/tags 由产品经理维护（Excel 导入），
    实战统计（用在哪些项目/工况/遇到哪些竞品）由系统从项目数据自动聚合，不手工填。"""
    __tablename__ = "product"
    id: int | None = Field(default=None, primary_key=True)
    sku: str = Field(index=True, unique=True)          # 产品编码，如 E-4812
    name: str = ""                                      # 品名，如 哑银 PET 不干胶
    brand: str = "ETIA"                                 # 品牌归属：ETIA 自有 / Polyonics·OmniCure 等代理
    business_unit: str = "LABEL"                        # LABEL / UV_SYSTEM
    category: str | None = None                         # 类别：纸质/薄膜/特种/设备
    spec: str | None = None                             # 关键规格（材质/厚度/胶/耐温）
    features: str | None = None                         # 性能特性，销售话术口径
    tags: str | None = None                             # 工况标签，逗号分隔：耐高温,防水,抗静电
    sample_days: int | None = None                      # 打样周期（天）
    price_note: str | None = None                       # 价格带说明（区间，不写死单价）
    list_price: Decimal | None = Field(default=None, description="LIST PRICE 单价，元；外币看 price_currency")
    price_currency: str = "CNY"
    match_note: str | None = None                       # 对位说明：替代谁、什么时候用它


class ProjectItem(SQLModel, table=True):
    """商机产品行：一条商机多行产品，行金额 = 数量 × 单价（LIST PRICE），商机金额 = 各行合计。

    不把产品塞进 project.products 字符串，否则金额算不准、也无法按型号统计。
    """
    __tablename__ = "project_item"
    id: int | None = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    seq: int = 0                                        # 行号，界面按此排序
    model: str = Field(index=True)                      # 型号 / SKU
    brand: str | None = None
    business_unit: str | None = None
    qty: Decimal = Field(default=Decimal(1))
    unit_price: Decimal = Field(default=Decimal(0))     # 下单时的 LIST PRICE 快照
    amount: Decimal = Field(default=Decimal(0))         # qty × unit_price
    currency: str = "CNY"
    expected_month: str | None = Field(default=None, description="预计成交月 YYYY-MM，只到月")


class CodeSeq(SQLModel, table=True):
    """商机编码序列：按 业务线+年月 分段递增，避免「查最大号+1」的并发撞号。"""
    __tablename__ = "code_seq"
    key: str = Field(primary_key=True, description="如 OPP-U-2611")
    value: int = 0


class CompetitorProduct(SQLModel, table=True):
    """竞品库：对手型号 → 我方对应型号。销售输竞品型号，系统给出我方产品的性能/特性/对位打法。"""
    __tablename__ = "competitor_product"
    id: int | None = Field(default=None, primary_key=True)
    brand: str = Field(index=True)                      # 竞品品牌：蓝泰 / 贝迪 / หลานไท
    model: str = Field(index=True)                      # 竞品型号
    country: str | None = None                          # 主要活跃市场
    our_sku: str | None = Field(default=None, index=True)   # 我方对位产品编码 → product.sku
    advantage: str | None = None                        # 对手强在哪（实话实说）
    weakness: str | None = None                         # 对手弱在哪（我们的切入点）
    talk_point: str | None = None                       # 对位话术 / 切入策略
    note: str | None = None


class ImportBatch(SQLModel, table=True):
    """每次上传的批次台账：可追溯、可回滚、可看增量。

    数据会不断上传，所以必须知道「这批文件带来了什么变化」：
    新增多少客户/项目、更新多少、哪些行没导、以及本次出现的未知产品编码。
    """
    __tablename__ = "import_batch"
    id: int | None = Field(default=None, primary_key=True)
    filename: str = ""
    sha256: str = Field(default="", index=True)     # 文件指纹，重复上传直接提示
    actor: str | None = None
    status: str = "PARSED"                          # PARSED / COMMITTED / DRY_RUN / FAILED
    rows_total: int = 0
    accounts_new: int = 0
    accounts_matched: int = 0
    projects_new: int = 0
    projects_updated: int = 0
    projects_skipped: int = 0
    interactions_new: int = 0
    unknown_skus: str | None = None                 # JSON: [{sku, count}]
    report_json: str | None = None                  # 完整质量报告，排查用
    created_at: datetime = Field(default_factory=utcnow)


class SKUObservation(SQLModel, table=True):
    """产品编码观察表：从项目里学，不靠人工录入。

    数据会一直进来，产品库不可能一次录全。每次导入都把 project.products 里的编码
    记一笔，系统据此回答两件事：
    1. 哪些编码在真实项目里高频出现但产品库没有 → 待补清单
    2. 哪些编码只是写法不同（L90 其实是 HP-L90）→ 待确认后固化别名
    observed_name 记录第一次见到的原文（可能带 "E-3635等" 这种噪声），供人工判断。
    """
    __tablename__ = "sku_observation"
    id: int | None = Field(default=None, primary_key=True)
    sku: str = Field(index=True, unique=True)       # 归一化后的大写编码
    observed_raw: str | None = None                 # 首次出现的原文
    seen_count: int = 0                             # 累计被多少个项目用到
    first_seen_at: datetime = Field(default_factory=utcnow)
    last_seen_at: datetime = Field(default_factory=utcnow)
    business_unit: str | None = None
    status: str = Field(default="UNKNOWN", index=True)
    # UNKNOWN 未收录 / CURATED 已进产品库 / ALIAS 确认是别名 / COMPETITOR 竞品编码 / DISCONTINUED 停产
    resolved_sku: str | None = None                 # ALIAS 时指向真实编码
    note: str | None = None


class AIJob(SQLModel, table=True):
    """AI 调用审计：谁在什么时间、用哪个模型、花了多少 token、产出是否被采纳。"""
    __tablename__ = "ai_job"
    id: int | None = Field(default=None, primary_key=True)
    agent: str                                     # visit_note/visit_plan/lead
    actor_id: int | None = None
    project_id: int | None = None
    lang: str | None = None
    model: str | None = None
    degraded: bool = False
    confidence: float | None = None
    accepted: bool | None = None                   # 人工是否采纳
    input_text: str | None = None
    output_json: str | None = None
    created_at: datetime = Field(default_factory=utcnow)
