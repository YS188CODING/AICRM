# -*- coding: utf-8 -*-
"""SQLModel 表定义：六实体 + 阶段审计。字段命名保持英文，注释中文，方便后续接 BI。"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from sqlmodel import Field, SQLModel
from sqlmodel import DateTime

def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Potential(SQLModel, table=True):
    """潜在客户 POTENTIAL —— 0 阶段，还没有需求，**不算客户数**。

    为什么和 account 分表（v29）：
        大量展会名片最终是无效的（经验上 80%）。混在客户表里会让客户数虚高，
        也会让"客户"这个字段的下拉框越用越脏。分表后两张表各自数各自的。
    """
    __tablename__ = "potential"
    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(index=True, description="公司名，保留本国语言写法")
    name_norm: str = Field(index=True, description="归一化名，只用于查重提示，不设唯一约束")
    name_en: str | None = Field(default=None, description="英文名，英/泰/越界面显示")
    country: str = "CN"
    region_bucket: str | None = None
    business_unit: str | None = Field(default=None, description="LABEL / UV_SYSTEM，空=未定")
    source: str = Field(default="UNKNOWN", description="EXPO 展会 / WEBSITE 官网 / REFERRAL 转介绍 / CANVASS 扫楼 / OLD_CUSTOMER 老客户推荐")
    contact_name: str | None = None
    contact_phone: str | None = None
    owner_id: int | None = Field(default=None, foreign_key="user.id", description="认领人；为空＝还在公海")
    team: str | None = None
    status: str = Field(default="POTENTIAL", index=True, description="POTENTIAL / INVALID / CONVERTED")
    claimed_at: datetime | None = Field(default=None, description="认领时间，15 天无跟进据此回收")
    last_follow_at: datetime | None = Field(default=None, description="最后一次跟进时间")
    invalid_reason: str | None = Field(default=None, description="INVALID 原因，固定选项，不许自由填写")
    invalid_note: str | None = None
    invalid_at: datetime | None = None
    invalid_by: int | None = Field(default=None, foreign_key="user.id", description="谁标的无效：软删除留痕，便于查错标")
    converted_at: datetime | None = None
    note: str | None = None
    created_at: datetime = Field(default_factory=utcnow)


class Account(SQLModel, table=True):
    __tablename__ = "account"
    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(index=True)
    name_norm: str = Field(index=True, unique=True, description="归一化公司名，去重键")
    name_en: str | None = Field(default=None, description="v26：英文名（拉丁字母），英文/泰/越界面显示；name 保留本国语言写法")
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
    industry: str | None = Field(default=None, description="行业：电子/日化/食品/医药/工业/汽车，客户结构圆环按它分")
    business_unit: str | None = Field(default=None, description="v18：客户属于哪条线 LABEL/UV_SYSTEM。建档先选业务，漏斗和行业环按线切")
    ytd_sales: Decimal | None = Field(default=None, description="v18：YTD 销售额（折 CNY），客户 ID 由导入表带进来；空则按今年成交商机汇总")
    annual_target: Decimal | None = Field(default=None, description="v35：这家客户今年的销售目标（折 CNY），销售自己定，和 YTD 对比看进度")
    is_ka: bool = Field(default=False, description="KA 客户：经理亲自带的重点客户，团队业绩里单独拆出来看")
    credit_limit: Decimal | None = Field(default=None, description="授信额度（折 CNY），CREDIT 板块算占用率")
    # 打卡校验与客户自动识别要用：地址文本 + 坐标。空着不报错，只是附近校验降级为「未校验」
    address: str | None = Field(default=None, description="详细地址，逆地址解析后回填")
    lat: Decimal | None = Field(default=None, description="客户坐标纬度")
    lng: Decimal | None = Field(default=None, description="客户坐标经度")
    # v17：客户档案分区。客户 ID 的编码规则还没定，code 先手填，留空由后端发临时号
    code: str | None = Field(default=None, index=True, description="CRM 客户编号 C-YY-####，建档即发，永不变")
    erp_code: str | None = Field(default=None, index=True, description="v34：ERP 客户编码，拿下首个订单/ERP 建档后回填，只用于对账开票")
    industry_trend: str | None = Field(default=None, description="行业趋势（这条线在往哪走）")
    company_dev: str | None = Field(default=None, description="公司发展（这家公司自己在怎么变）")
    competitor_names: str | None = Field(default=None, description="竞品：对手是谁")
    competitor_products: str | None = Field(default=None, description="竞品：对手卖什么、什么价位")
    financial_strength: str | None = Field(default=None, description="财务能力：体量、盈利能力")
    payment_ability: str | None = Field(default=None, description="付款能力：准时率、习惯")
    credit_note: str | None = Field(default=None, description="信贷信息说明，额度另存 credit_limit")
    order_nos: str | None = Field(default=None, description="订单号，逗号分隔；接 ERP 后由系统回填")
    rating_sales: str | None = Field(default=None, description="销售评级，v17 先占位，后续自动化打分")
    rating_finance: str | None = Field(default=None, description="财务评级，v17 先占位")
    notes: str | None = Field(default=None, description="详细资料：其它要记住的事")
    # v29：潜在客户的需求（建潜在时填，转商机时带过去；不建商机也能先记下来）
    demand: str | None = Field(default=None, description="客户需求描述")
    demand_amount: Decimal | None = Field(default=None, description="客户需求预算（折 CNY）")
    demand_month: str | None = Field(default=None, description="期望成交月，YYYY-MM")
    # v31：客户档案的「特点」与流失原因
    feature: str | None = Field(default=None, description="客户特点：一句话抓这家客户的关键差异")
    churn_reason: str | None = Field(default=None, description="流失原因：价格/质量/交期/服务/竞品/项目取消/客户转产/其他")
    # v32：三入口录入的来源，客户卡上要显示标签，导入完还要按批次筛
    source: str | None = Field(default=None, description="来源 TEXT/VOICE/EXCEL/CARD/MANUAL")
    source_batch: str | None = Field(default=None, description="批次名，如「2026-12 越南展会」")
    created_at: datetime = Field(default_factory=utcnow)


class Contact(SQLModel, table=True):
    __tablename__ = "contact"
    id: int | None = Field(default=None, primary_key=True)
    account_id: int = Field(foreign_key="account.id", index=True)
    name: str
    role: str | None = None                # 技术/采购/老板/生产
    phone: str | None = None
    email: str | None = None
    wechat: str | None = Field(default=None, description="v34：微信号或微信绑定的手机号，东南亚客户常只给微信")
    is_primary: bool = False
    # v17：关系建立。一个人在这单里是什么角色，他图什么
    role_type: str | None = Field(default=None, description="DECISION 决策人 / INFLUENCER 影响人 / BLOCKER 反对者 / EXECUTOR 执行人")
    motivators: str | None = Field(default=None, description="他图什么：SAFETY 安全 / ACHIEVE 成就 / MONEY 挣钱 / RESPECT 尊重，逗号分隔")
    detail: str | None = Field(default=None, description="详细资料：脾气、忌讳、谁的人、怎么搭上话")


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
    contact_person: str | None = Field(default=None, description="本商机对接的联系人（客户方），销售填")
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
    # ---- 阶段门禁字段（30 需求 / 60 商务 / 90 交付 / 100 复购），缺一项就不许推进阶段
    production_line: str | None = Field(default=None, description="产线标识：哪条线、几号线、研发/试产/量产")
    decision_process: str | None = Field(default=None, description="决策流程：谁拍板、几级审批、谁能否决")
    payment_terms: str | None = Field(default=None, description="付款条件：预付比例、账期、结算方式")
    end_customer: str | None = Field(default=None, description="最终客户：渠道/加工商项目的真实买单方")
    drawing_ref: str | None = Field(default=None, description="图纸编号与版本，选型与报价依据")
    test_report_ref: str | None = Field(default=None, description="设备测试报告：编号或 COS 对象 key")
    logistics: str | None = Field(default=None, description="物流方式：自提/快递/专线/关务")
    invoice_type: str | None = Field(default=None, description="发票类型与税率：13% 专票 / 普票 / 形式发票")
    prepayment: str | None = Field(default=None, description="预付款：比例与到账条件")
    lead_time: str | None = Field(default=None, description="交期：现货/备货周期/定制周期")
    is_repurchase: bool | None = Field(default=None, description="复购：是否老客户二次采购")
    consumables_order: str | None = Field(default=None, description="耗材订单：随设备或单独下达的耗材量")
    evidence: str | None = Field(default=None, description="证据分层 JSON：原话/实测/推断/待确认，禁止混写")
    # ---- v29：90 之前没有客户档案，商机必须先挂在潜在上；拿到订单才回填客户 ----
    potential_id: int | None = Field(default=None, foreign_key="potential.id", index=True,
                                     description="v29：来源潜在客户。30/60 阶段客户档案还不存在，商机挂这里")
    customer_id: int | None = Field(default=None, index=True,
                                    description="v29：90 建档后回填。过渡期与 account_id 双写，客户表改名后指向 customer")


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


class ProjectFile(SQLModel, table=True):
    """商机文件与证据：报告、样品照片、录音、报价单原件。

    只存对象 key，不存 URL（本地 /api/files/… 或 COS 签名 URL 都会过期，用时再换）。
    """
    __tablename__ = "project_file"
    id: int | None = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    key: str = Field(index=True)
    name: str = ""                          # 显示名，默认原文件名
    content_type: str = ""
    bytes: int = 0
    kind: str = Field(default="report", index=True)   # report/photo/voice/other
    uploaded_by: int | None = Field(default=None, foreign_key="user.id")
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
    title: str | None = None               # 职位（总经理 / 团队主管 / 市场经理…）
    scope: str | None = None               # 数据权限：ALL 全公司 / UV 只看 UV / LABEL 只看标识线
    active: bool = True                    # 在岗；false = 暂不参与派单与通知
    wecom_userid: str | None = Field(default=None, index=True)
    ui_lang: str = "zh"                    # 界面语言：zh/en/th/vi
    input_lang: str = "zh"                 # 语音录入默认识别语言


class VisitPlan(SQLModel, table=True):
    """周拜访计划。由 AI 生成草稿、销售确认后落库，拜访完成回写 status。"""
    __tablename__ = "visit_plan"
    id: int | None = Field(default=None, primary_key=True)
    week_start: date = Field(index=True)          # 周一
    visit_date: date | None = Field(default=None, index=True)   # 具体到日，空则按 week_start 算
    time_slot: str | None = None                  # 10:00 / 14:00，空=未定
    owner_id: int | None = Field(default=None, foreign_key="user.id")
    project_id: int = Field(foreign_key="project.id", index=True)
    goal: str | None = None                        # 本次拜访可验收的目标
    note: str | None = None                        # 计划内容（客户名+商机+阶段之外的补充）
    questions: str | None = None                   # JSON 数组，按销售工作语言
    # v15-02：拜访目的与策略要和目标分开存，否则销售写的「目的」慢慢变成「目标」的同义词
    purpose: str | None = None                     # 拜访目的：为什么去
    strategy: str | None = None                    # 拜访策略：怎么谈
    contact_id: int | None = Field(default=None, foreign_key="contact.id")
    contact_name: str | None = None                # 联系人姓名快照，联系人换人也能追溯这次找的是谁
    status: str = "PLANNED"                        # PLANNED/CHECKED/DONE/CANCELLED
    checkin_at: datetime | None = None             # 打卡时刻
    checkin_lat: Decimal | None = None             # 打卡纬度（500 米门禁）
    checkin_lng: Decimal | None = None             # 打卡经度
    checkin_addr: str | None = None                # v15-05 逆地址解析出的门店地址
    checkin_accuracy: Decimal | None = None        # GPS 精度（米），太差就不做距离判定
    photo_key: str | None = None                   # 门牌照 COS 对象 key
    photo_at: datetime | None = None               # 照片上传时刻（服务端时间，防旧照）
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
    # ---- 主数据批次的计数（业务数据导入用上面几个字段，主数据用下面几个）
    kind: str = Field(default="SALES", description="SALES 业务数据 / MASTERDATA 主数据")
    products_upserted: int = 0
    competitors_upserted: int = 0
    prices_changed: int = 0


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


# ---------------------------------------------------------------- 拜访记录 / 支持 / 目标 / 回款
# 口径见 DATA-ARCHITECTURE.md §5，改字段先改文档

class VisitRecord(SQLModel, table=True):
    """拜访记录：一次拜访写下来的三段（共识 / 需要支持 / 下一步）与报价信息。"""
    __tablename__ = "visit_record"
    id: int | None = Field(default=None, primary_key=True)
    plan_id: int | None = Field(default=None, foreign_key="visit_plan.id", index=True)
    project_id: int | None = Field(default=None, foreign_key="project.id", index=True)
    account_id: int | None = Field(default=None, foreign_key="account.id", index=True)
    author_id: int | None = Field(default=None, foreign_key="user.id")
    product: str | None = None                      # 谈的产品/服务
    price: Decimal | None = None                    # 报出的价格
    qty: Decimal | None = None
    currency: str = "CNY"
    consensus: str | None = None                     # 共识（客户认了什么）
    needs: str | None = None                         # 需要支持的自由文本汇总
    next_step: str | None = None                     # 下一步
    next_at: date | None = None                      # next step 时间点
    attendees: str | None = None                     # 参与人，逗号分隔
    # v15-04：一次完整拜访要能回答「客户变了什么、双方答应什么、回去谁干什么」
    company_update: str | None = None                # A 公司及行业发展
    people_update: str | None = None                 # B 决策人/支持人/反对人 + 采购工程变化
    price_update: str | None = None                  # C 价格及付款方式变化
    cust_commit: str | None = None                   # 客户承诺
    our_commit: str | None = None                    # 我们承诺
    exec_dept: str | None = None                     # 下一步承接部门
    exec_who: str | None = None                      # 承接人
    exec_what: str | None = None                     # 具体交付物
    status: str = Field(default="DRAFT", index=True) # DRAFT / SUBMITTED
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class VisitSupport(SQLModel, table=True):
    """支持协作单：记录里的「需要支持」按五类拆开，逐条派给承接人。"""
    __tablename__ = "visit_support"
    id: int | None = Field(default=None, primary_key=True)
    record_id: int = Field(foreign_key="visit_record.id", index=True)
    kind: str = Field(index=True)                    # 产品/报价/方案/生产/售后
    owner_dept: str | None = None                    # 产品部/商务/应用工程/生产计划/客服
    owner_name: str | None = None
    account_id: int | None = Field(default=None, foreign_key="account.id", index=True)
    requirement: str | None = None
    status: str = Field(default="OPEN", index=True)  # OPEN/DOING/DONE
    due_at: date | None = None
    created_at: datetime = Field(default_factory=utcnow)


class SalesTarget(SQLModel, table=True):
    """销售目标：按 期间 × 业务线 × 国家 × 团队 × 个人 取最细匹配。

    没有目标就返回 None，界面显示「—」，绝不用 0 冒充（0 会让达成率变成除零假象）。
    """
    __tablename__ = "sales_target"
    id: int | None = Field(default=None, primary_key=True)
    period: str = Field(index=True)                  # 2026-11 / 2026-Q4 / 2026
    granularity: str = "month"                       # month/quarter/year
    business_unit: str = "ALL"                       # LABEL/UV_SYSTEM/ALL
    country: str = "ALL"                             # CN/TH/VN/OVERSEAS/ALL
    team: str = "ALL"
    user_id: int | None = Field(default=None, foreign_key="user.id")
    amount: Decimal = Field(default=Decimal(0))
    currency: str = "CNY"
    created_at: datetime = Field(default_factory=utcnow)


class Payment(SQLModel, table=True):
    """回款：一条应收对应一条或多条实收，便于分批到账。"""
    __tablename__ = "payment"
    id: int | None = Field(default=None, primary_key=True)
    project_id: int | None = Field(default=None, foreign_key="project.id", index=True)
    order_code: str | None = Field(default=None, index=True)
    amount_due: Decimal = Field(default=Decimal(0))
    amount_paid: Decimal = Field(default=Decimal(0))
    currency: str = "CNY"
    due_date: date | None = None
    paid_at: date | None = Field(default=None, index=True)
    follow_up_at: date | None = Field(default=None, description="最近一次催收/跟进日期，逾期的关键是有人追")
    follow_up_note: str | None = Field(default=None, description="催收结果：客户承诺哪天付、卡在谁那里")
    note: str | None = None
    created_at: datetime = Field(default_factory=utcnow)


class ProductPriceLog(SQLModel, table=True):
    """产品价格变更留痕：报价要能回溯「当时按哪版价格报的」，所以改价先记账。

    project_item 里存的是下单时的 LIST PRICE 快照，本表存的是产品主数据的每次改价，
    两者配合才能回答「这单为什么按这个价」。
    """
    __tablename__ = "product_price_log"
    id: int | None = Field(default=None, primary_key=True)
    sku: str = Field(index=True)
    old_price: Decimal | None = None
    new_price: Decimal | None = None
    currency: str = "CNY"
    effective_from: date | None = None              # 生效日期，空=立即生效
    batch_id: int | None = Field(default=None, foreign_key="import_batch.id")
    actor: str | None = None
    created_at: datetime = Field(default_factory=utcnow)


class MktLead(SQLModel, table=True):
    """市场部录入的需求线索：一张「需求单」，核实后才有结论。

    客户档案（Account）负责「这家公司」，本表负责「这条需求」：
    同一条需求可能被判定有效（进接触）或无效（打回市场部），
    市场部的年度有效率就按这张表算，客户数不能拿来当分母。
    """
    __tablename__ = "mkt_lead"
    id: int | None = Field(default=None, primary_key=True)
    account_id: int = Field(foreign_key="account.id", index=True)
    owner_id: int | None = Field(default=None, foreign_key="user.id", index=True)
    requirement: str | None = None
    source: str = "MARKETING"
    created_by: str | None = None                  # 录入人（登录账号）
    status: str = Field(default="PENDING", index=True)   # PENDING / VALID / INVALID
    checked_at: datetime | None = None
    checked_by: str | None = None
    reason_type: str | None = None                 # 无效原因类型（必选，见 MKT_REASONS）
    reason: str | None = None                      # 无效原因说明（必填，写清为什么）
    reminded_at: datetime | None = None            # 24 小时未核实 → 已短信提醒老板
    created_at: datetime = Field(default_factory=utcnow, index=True)


class SmsOutbox(SQLModel, table=True):
    """短信出站箱：提醒先落库再发，通道没配也留痕，事后能对账。"""
    __tablename__ = "sms_outbox"
    id: int | None = Field(default=None, primary_key=True)
    to_phone: str | None = None
    content: str = ""
    kind: str = "MKT_24H"          # MKT_24H / MKT_INVALID / TEST
    ref_id: int | None = None
    status: str = Field(default="QUEUED", index=True)   # QUEUED / SENT / FAILED / SIMULATED
    provider: str | None = None
    err: str | None = None
    created_at: datetime = Field(default_factory=utcnow, index=True)
    sent_at: datetime | None = None

