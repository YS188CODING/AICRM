# DATA-ARCHITECTURE · 306090 / ETIA CRM

> 这份文件是数据落点与口径的**唯一事实来源**。新增任何表、字段、接口，先改这里，再改代码。
> 代码里能推断出来的东西（客户四档、阶段）不落库、不双写，避免两套状态互相打架。

---

## 1. 三条铁律

1. **唯一真源**：生产数据只在云上 MySQL `etia_crm`。本机 SQLite 只是开发镜像，永远不进生产。
2. **只走 API**：页面、脚本、AI、BI 一律通过同域 `/api/*` 读写。没有任何程序直连 3306，MySQL 不对外暴露端口。
3. **服务端生成编码**：客户 `C-26-0001`、商机 `OPP-U-2611-0001`、订单 `SO-26-0001-1`，终身不回收、不可手改。

---

## 2. 运行拓扑

| 环境 | 位置 | 数据库 | 用途 |
|---|---|---|---|
| 生产 | 腾讯云轻量 `43.142.166.28` · `/opt/etia-crm` | MySQL 8.0 容器 `etia-crm-db-1`，卷 `dbdata` | 真实业务 |
| 生产入口 | Caddy 443 → `etia-crm-app-1:8000` | — | 企微 H5 免登 |
| 预览 | 同机 `BIND_ADDR=0.0.0.0` + `APP_PORT` | 同上 | 临时看效果，用完关掉 |
| 开发 | 本机 `306090/` | `sqlite:///./etia_crm.db` | 单测、演示、原型 |

数据物理落点：`/var/lib/docker/volumes/306090_dbdata/_data`（Docker 命名卷，容器重建不丢，盘坏会丢）。

---

## 3. 数据落点

| 类型 | 落点 | 备注 |
|---|---|---|
| 客户 / 联系人 / 商机 / 产品行 / 报价 / 阶段日志 | MySQL `etia_crm` | 主数据 |
| 拜访计划 / 拜访记录 / 支持协作单 | MySQL（见 §5） | 待建 |
| 销售目标 / 回款 | MySQL（见 §5） | 待建 |
| 语音、拜访照片、测试报告、报价 PDF | COS `COS_BUCKET` | 库里只存对象 key，不存二进制 |
| Excel 导入原件 | 服务器 `./data`（挂载） | 溯源用 |
| 导入质量报告 | 服务器 `./out` | 每次导入一份 JSON |
| 数据库备份 | `/opt/etia-backup/etia_crm_<时间>.sql.gz` | 保留 14 天 |

---

## 4. 已有表（不改结构，除非有迁移）

- `account` 客户：`lifecycle` 只保留 POTENTIAL/ACTIVE/DORMANT/LOST 四个**经营状态**（不是商机四档）
- `contact` 联系人
- `project` 商机：阶段 `START/30/60/90/100/CLOSE`、`business_unit`（LABEL / UV_SYSTEM）、`country`、`value_amount` + `currency`
- `project_item` 商机产品行（金额 = 数量 × LIST PRICE 快照）
- `quote` 报价：`status` DRAFT/CONFIRMED/SENT/WON/LOST
- `stage_transition` 阶段审计（evidence + gate_snapshot）
- `interaction` 交互（CALL/VISIT/SAMPLE/TEST/QUOTE/ORDER/NOTE）
- `visit_plan` 周拜访计划（`week_start`、`project_id`、`goal`、`status`）
- `product` / `competitor_product` / `sku_observation` / `code_seq` / `import_batch` / `ai_job` / `vocabulary`

**客户四档（POTENTIAL / APPROACH / CLOSE / LOST）不建字段**，一律由商机推导：

```
LOST     : account.lifecycle == LOST 或 名下商机全部 CLOSE
CLOSE    : 任一商机 stage == 100
APPROACH : 任一商机 stage in (30, 60, 90)
POTENTIAL: 其余（只有 START 或没有商机）
```

---

## 5. 待建表（本次开发新增）

### 5.1 `visit_plan` 扩字段

| 字段 | 类型 | 说明 |
|---|---|---|
| `visit_date` | date | 具体到日；`week_start` 仍是周一 |
| `time_slot` | str | `10:00` 这类，可空 |
| `status` | str | PLANNED / CHECKED / DONE / CANCELLED（打卡=CHECKED，写完记录=DONE） |
| `checkin_at` | datetime | 打卡时刻 |
| `checkin_lat` / `checkin_lng` | Decimal(9,6) | 打卡经纬度，500 米内才允许 |
| `photo_key` | str | COS 对象 key（门牌照） |
| `note` | str | 计划内容 |

### 5.2 `visit_record` 拜访记录

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | int PK | |
| `plan_id` | int FK visit_plan | 一条记录对应一次计划 |
| `project_id` | int FK project | 冗余，便于按商机统计 |
| `account_id` | int FK account | 冗余，便于客户覆盖 |
| `author_id` | int FK user | 记录人 |
| `product` / `service` | str | 本次谈的产品/服务 |
| `price` / `qty` / `currency` | Decimal / Decimal / str | 报出的价格与数量，可空 |
| `consensus` | str | 共识（客户认了什么） |
| `needs` | str | 需要支持（配合 §5.3 结构化的五类） |
| `next_step` | str | 下一步 |
| `next_at` | date | 下一步时间点，可空 |
| `attendees` | str | 参与人，逗号分隔 |
| `status` | str | DRAFT / SUBMITTED |
| `created_at` / `updated_at` | datetime | |

### 5.3 `visit_support` 支持协作单（五类）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | int PK | |
| `record_id` | int FK visit_record | |
| `kind` | str | 产品 / 报价 / 方案 / 生产 / 售后（枚举，前端固定五个按钮） |
| `owner_dept` / `owner_name` | str | 承接部门与人 |
| `account_id` | int | 客户，便于按客户汇总 |
| `requirement` | str | 具体要求 |
| `status` | str | OPEN / DOING / DONE |
| `due_at` | date | |

### 5.4 `sales_target` 销售目标

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | int PK | |
| `period` | str | `2026-11`（月） / `2026-Q4`（季） / `2026`（年） |
| `granularity` | str | month / quarter / year |
| `business_unit` | str | LABEL / UV_SYSTEM / ALL |
| `country` | str | CN / TH / VN / OVERSEAS / ALL |
| `team` | str | ALL 或团队名 |
| `user_id` | int \| None | 个人目标，空=团队目标 |
| `amount` | Decimal | 目标额（CNY 口径） |
| `currency` | str | 录入币种，展示按 CNY 折算 |

### 5.5 `payment` 回款

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | int PK | |
| `project_id` | int FK | |
| `order_code` | str | 订单号 `SO-26-0001-1` |
| `amount_due` | Decimal | 应收 |
| `amount_paid` | Decimal | 已收，可分批累加用多条记录 |
| `currency` | str | |
| `due_date` | date | 到期日 |
| `paid_at` | date \| None | 实收日，空=未收 |
| `note` | str | |

---

## 6. 口径定义（DASHBOARD 用，写死在这里，改口径先改文档）

| 指标 | 定义 |
|---|---|
| 销售额（本期） | 本期进入 `100` 阶段的商机 `value_amount`，按 `stage_transition` 首次进入 100 的时间归属期间；多币种按 `leaderboard.FX_TO_CNY` 折 CNY |
| 目标 | `sales_target` 按 期间 × 业务线 × 国家 × 团队 × 销售 取最细匹配；取不到返回 `null`，界面显示 `—`，**绝不用 0 冒充** |
| 达成率 | 销售额 ÷ 目标；目标为空时返回 null |
| GAP | 目标 − 销售额；目标为空时 null |
| 回款 / 回款率 / 应收 | `payment` 汇总；无记录返回 null |
| 在谈金额 | 阶段 START/30/60/90 的商机金额合计 |
| 加权金额 | 金额 × 阶段概率（START .05 / 30 .15 / 60 .35 / 90 .65 / 100 .95） |
| 商机漏斗 | 各阶段条数 + 金额（存量口径，不是转化率；转化率另算，禁止阶段相除） |
| 客户覆盖 | 本期有 DONE 拜访的客户数 ÷ 客户总数 |
| 记录完成率 | 本期 SUBMITTED 记录数 ÷ 本期计划数（打卡未写记录算缺口） |
| 打卡合规 | 本期 CHECKED/DONE 计划数 ÷ 计划数 |
| MTD / YTD | 自然月 1 号至今 / 自然年 1 月 1 日至今；「本周」= 本周一起 |
| 排行金额可见性 | SALES 只看自己精确金额，他人显示 0-100 指数；SALES_MANAGER 看本团队；ADMIN/BOSS 全量 |

---

## 7. API 契约

### `GET /api/dashboard/summary`

参数：`business_unit`（LABEL/UV_SYSTEM）、`country`（CN/TH/VN/OVERSEAS）、`team`、`sales`（销售名）、`time`（week/month/quarter/year）

```json
{
  "filters": {"business_unit": "LABEL", "country": null, "team": null, "sales": null, "time": "month"},
  "range": {"label": "本月", "start": "2026-11-01", "end": "2026-11-30"},
  "kpi": {
    "sale": {"cny": 8.6, "target": 15, "rate": 0.57, "gap": 6.4},
    "payment": {"paid": null, "due": null, "rate": null},
    "pipeline": {"cny": 34, "count": 10, "new_count": 6, "weighted": 12.1},
    "visits": {"count": 23, "accounts": 18, "record_rate": 0.54}
  },
  "funnel": [{"stage": "START", "label": "线索", "count": 9, "cny": 11.5, "share": 0.31, "weighted": 0.58}],
  "customer_mix": {"total": 42, "buckets": [{"key": "POTENTIAL", "label": "潜在", "count": 14, "share": 0.33}],
                   "coverage": {"visited": 18, "ratio": 0.43},
                   "lost": {"count": 4, "cny": 6, "top_reasons": [{"reason": "PRICE", "count": 2}]}},
  "visit_exec": {"plans": 26, "checked": 23, "records": 14, "record_rate": 0.54,
                 "todo": [{"text": "12-05 前出晶科年度框架合同", "due": "2026-12-05"}]},
  "rank": {"period": [{"name": "周敏", "won": 4.2, "goal": 5, "rate": 0.84, "visible": true}],
           "mtd": [...], "ytd": [...]},
  "nulls": ["payment", "target"],
  "as_of": "2026-11-25"
}
```

规则：**算不出的指标返回 `null`，并在 `nulls` 里列名**，前端显示 `—` 且带「未接入」小字。演示值不写进代码。

---

## 8. 迁移与备份

- 结构变更：`app/domain/models.py` 是唯一来源；SQLite 走 `ensure_schema`（建表 + 补列），MySQL 走 Alembic `alembic revision --autogenerate`
- 上线顺序：先 `bash deploy/backup.sh` → `git pull` → `docker compose up -d --build` → 跑迁移 → 冒烟
- 备份：`/opt/etia-backup/etia_crm_*.sql.gz`，保留 14 天；每月至少做一次**恢复演练**（灌到临时库比对行数）
- 对象存储：COS 桶设为私有读，前端取签名 URL，禁止公开裸链

---

## 9. 待办（按顺序）

1. `visit_record` / `visit_support` / `sales_target` / `payment` 建表 + Alembic 基线
2. `/api/dashboard/summary` 落地（能算的先算，缺的返回 null）
3. `dashboard.html` 接真实接口
4. 拜访页（计划/打卡/记录）改真实接口
5. 客户页四档改推导口径
6. 商机页接 `project_item` 金额与门禁

## 10 · 对象存储（COS）落地

桶：`306090-1303055923`（ap-shanghai，私有读）。**不建多层目录**，用 key 前缀当目录：

| 素材 | key 规则 | 由谁产生 |
|---|---|---|
| 拜访门牌照 | `visit/YYYY/MM/<客户编码>/YYYYMMDD_HHMM_n.jpg` | 拜访打卡 |
| 拜访录音 | `voice/YYYY/MM/<客户编码>/YYYYMMDD_HHMM.m4a` | 语音录入 |
| 测试/质量报告 | `report/YYYY/MM/<客户编码>/<报告名>.pdf` | 上传报告 |
| 主数据原件 | `import/YYYY/MM/B<批次号>/<原文件名>.xlsx` | /data-admin 提交 |

规则：
- 库里只存 `key`（如 `visit_plan.photo_key`），**不存 url** —— 签名链接 10 分钟就过期。
- 前端取图走 `GET /api/files/<key>`（本地后端）或 COS 临时签名 URL；桶私有读，永不给裸链。
- key 规则只写在 `app/services/storage.py`，别在各处手拼。
- 上传入口统一 `POST /api/files/upload?kind=visit_photo|voice|report|import`，单文件上限 20MB。
