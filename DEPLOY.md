# ETIA CRM · 部署与运行手册（腾讯云 + 企业微信）

## 一、三个问题的答案

| 问题 | 答案 |
|---|---|
| **架构** | 企微 H5 自建应用（前端 4 个页面）+ FastAPI 后端（门禁/报价/AI 工位）+ TencentDB MySQL + COS。企微负责身份与录音/定位，励销保留签到后单向同步。 |
| **代码存哪** | 本仓库 `/workspace/etia-crm`。上腾讯云后：腾讯云 **CODING DevOps** 私有仓库（或 GitHub 私库），CI 推镜像到 TCR（容器镜像服务），CD 到轻量服务器或 CloudBase Run。 |
| **解析用什么** | **openpyxl + 自定义 FIELD_MAP**（已实现 `app/importer/parser.py`）。不用 pandas 做导入主路径——合并单元格、重复表头、逐行导入决策都会丢。脏表头可让 LLM 只产出「列→字段」映射建议。 |

## 二、目录速览

```
app/
├─ main.py            FastAPI：页面路由 + API（看板/门禁/拜访/导入/企微）
├─ wecom.py           企微 OAuth、access_token、JS-SDK 签名、消息推送
├─ core/config.py     环境变量配置
├─ domain/stage_machine.py   六阶段门禁（唯一真相源）
├─ domain/models.py   SQLModel 表定义（Account/Project/Interaction/...）
├─ pricing/label_quote.py    LABEL 平米价 + UV List Price
├─ importer/parser.py ★ Excel 解析（281 行实测通过）
└─ web/static/        index.html(看板) project.html(项目页) visits.html(拜访) import.html(导入)
```

## 三、本地跑起来（2 分钟）

```bash
cd etia-crm
pip install -r requirements.txt
uvicorn app.main:app --reload
# 打开 http://127.0.0.1:8000          看板（含真实导入数据）
# 打开 http://127.0.0.1:8000/visits   本周拜访计划
# 打开 http://127.0.0.1:8000/import   Excel 上传导入
```

## 四、腾讯云部署（单机起步）

1. **买资源**：轻量应用服务器（2C4G，Ubuntu 22.04）+ TencentDB MySQL（或先用 compose 里的 MySQL）+ COS 桶（广州区）
2. **域名 + HTTPS**：企微 H5 强制 HTTPS。域名备案后用腾讯云 CLB/证书签发，反代到 8000 端口
3. **部署**：
   ```bash
   scp -r etia-crm root@<服务器IP>:/opt/
   cd /opt/etia-crm && cp .env.example .env   # 填真实值
   docker compose up -d --build
   ```
4. **导入数据**：打开 `https://你的域名/import` 上传两份跟进表（或命令行 `python -m app.importer.parser "data/*.xlsx"`）
5. **数据库迁移**：SQLite→MySQL 时改 `DATABASE_URL` 环境变量即可，SQLModel 自动建表；已有 SQLite 数据用 `sqlite3 .dump` + pymysql 灌入（或联系我出迁移脚本）

### 环境变量一览

基础（必填）

| 变量 | 说明 |
|---|---|
| `DATABASE_URL` | `sqlite:///./etia.db` 或 `mysql+pymysql://user:pwd@host:3306/etia` |
| `WECOM_CORP_ID` / `WECOM_AGENT_ID` / `WECOM_SECRET` | 企微自建应用三件套 |
| `SESSION_SECRET` | 会话签名密钥，**换掉默认值** |
| `WECOM_ALLOWED_USERIDS` | 白名单，逗号分隔，不在名单内一律 403 |
| `DEMO_MODE` | `true` 时只读演示，写操作全拒 |

AI（不填也能跑，自动降级为规则模式）

| 变量 | 默认 | 说明 |
|---|---|---|
| `LLM_API_KEY` | 空 | 不填 → 规则模式，页面显示「规则模式」徽章 |
| `LLM_BASE_URL` | `https://api.deepseek.com/v1` | OpenAI 兼容即可（DeepSeek / 混元 / 腾讯云知识引擎） |
| `LLM_MODEL` | `deepseek-chat` | |
| `LLM_TIMEOUT` | `25` | 秒 |

语音转写（不填时前端提示改用文字输入，同样能触发结构化）

| 变量 | 默认 | 说明 |
|---|---|---|
| `ASR_PROVIDER` | `wecom` | `wecom` / `tencent` / `whisper` |
| `ASR_SECRET_ID` / `ASR_SECRET_KEY` | 空 | 腾讯云 SentenceRecognition（`tencent` 时必填） |

业务词表

| 变量 | 说明 |
|---|---|
| `COMPETITOR_BRANDS` | 竞品品牌，逗号分隔。填了之后按词表精确匹配，比句式抽取准得多；建议上线前把销售常提的竞品都列上 |

配置后无需改代码，`/api/ai/status` 会自动返回 `llm: true`，前端徽章从「规则模式」变成模型名。
自查：`curl https://你的域名/api/ai/status`

## 五、企业微信自建应用配置（10 分钟）

1. **管理后台 → 应用管理 → 自建 → 创建应用**「ETIA CRM」
   - 主页 URL：`https://你的域名/`
   - 可见范围：业务团队 + 市场部
2. 记下 `AgentId`、`Secret`（填入 .env）；「我的企业 → 企业信息」拿 `CorpId`
3. **OAuth 回调域名**：应用详情 → 网页授权及 JS-SDK → 填 `你的域名`
4. **配置可信域名**：同页填域名并放验证文件
5. **企微工作台**打开应用 → 自动跳 OAuth → 看板显示你的姓名 → 点卡片进项目页 → 「确认推进」走门禁
6. **语音纪要**：项目页点「🎙 语音纪要」→ JS-SDK 录音 → 后端转写（MVP 先存原文，接 LLM 后自动整理+打标签）

## 六、与励销的同步策略

- 阶段数据以本系统为唯一真相源，**不回写励销**
- 励销的签到/通话记录：每日报表导出 COS → `sync/lixiao_webhook.py` 解析入库（Phase 2 实现）
- 过渡期（2-3 个月）销售在励销只做签到与外勤，跟进与阶段全部在本系统

## 七、上线前检查清单

- [ ] HTTPS 证书有效（企微 JS-SDK 必须）
- [ ] `.env` 不在 git 里，Secret 用 CODING 环境变量注入
- [ ] MySQL 每日备份（TencentDB 自动备份已开）
- [ ] 阶段 SLA 阈值与销售总监确认（当前 7/45/60/90 天）
- [ ] 「赛默飞」「圣戈班」两个 review 客户已确认真名
- [ ] 金额字段 100% 待补 → 看板「待补」提示可见，60 阶段门禁已强制

## 八、代码分享与数据保密（权限设计）

本系统按「**代码可分享，数据不外流**」设计，三层防线：

### 第 1 层：代码与数据物理分离

| 内容 | 存放 | 是否进仓库 |
|---|---|---|
| 代码（app/ 配置/ 文档） | 代码仓库 | ✅ 可以分享 |
| `data/sample/` 脱敏演示数据（虚构公司名） | 代码仓库 | ✅ 可以分享 |
| `.env`（企微 Secret、数据库密码、会话密钥） | 仅服务器 | ❌ gitignore 排除 |
| `data/*.xlsx` 真实跟进表 | 仅服务器/导入页临时上传 | ❌ gitignore 排除 |
| `etia_crm.db` / MySQL 数据库 | 仅腾讯云 TencentDB | ❌ gitignore 排除 |
| `out/` 导入质量报告 | 仅服务器 | ❌ gitignore 排除 |

### 第 2 层：企业微信 OAuth + 白名单

- 系统所有接口（含只读）都要求企微登录（签名 Cookie，HttpOnly，无法伪造）
- 浏览器直接访问 → 401；伪造 Cookie → 401
- `WECOM_ALLOWED_USERIDS` 白名单（可选）：不在名单内的企微成员即使可见也进不来 → 403
- 不配置白名单时，由企微后台「**应用可见范围**」控制：把应用设为只对业务团队+市场部可见，其他员工在企业微信里根本看不到入口
- 写操作（改阶段/关闭/导入/纪要）额外校验，全部落审计日志

### 第 3 层：演示模式（给别人看效果，不给看数据）

```bash
DEMO_MODE=true   # 只开放只读页面，写操作全部 403
```

给别人演示时：用演示库（不同 DATABASE_URL）+ DEMO_MODE=true，对方看到的是 `data/sample/` 里的虚构数据，且点「确认推进」等任何写操作都会被拒绝。真实库在另一台服务器/另一个数据库里，物理隔离。

### 交接清单（分享代码给别人前检查）

- [ ] `.env` 不在压缩包里
- [ ] `*.db`、`data/*.xlsx`（真实表）、`out/` 不在压缩包里
- [ ] `data/sample/` 已检查无真实客户名（脚本已自动替换并抽检）
- [ ] 企微 Secret 如曾误提交过，先在企微后台「重置 Secret」
