# -*- coding: utf-8 -*-
"""产品总册生成器：一张表管住「功能 / 代码 / 加速器 / 部署」。

跑法：python scripts/build_register.py
产出：docs/PRODUCT-REGISTER.md、docs/product-register.html、docs/product-register.csv

数据只在这里维护一份。改功能状态就改 ROWS，再跑一次，三份文件同时更新。
状态取值：完成 / 补 / 新建 / 阻塞
"""
from __future__ import annotations

import csv
import html
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"

# id, 层, 模块, 名称, 做什么（用户视角）, 代码落点, 任务, 状态, 证据/下一步
ROWS: list[dict] = []


def add(id, layer, module, name, detail, code, task, status, note):
    ROWS.append({"id": id, "layer": layer, "module": module, "name": name,
                 "detail": detail, "code": code, "task": task,
                 "status": status, "note": note})


FN = "功能"
AC = "加速器"
DP = "部署"

# ---------------- M0 基础与演示链路 ----------------
M0 = "M0 基础"
add("F0-1", FN, M0, "演示模式免登录", "DEMO_MODE=true 时读写接口放行，actor 落演示用户，页面右上标「演示数据」",
    "app/auth.py · main.require_login_read", "T-00", "完成", "演示库可读可写")
add("F0-2", FN, M0, "演示种子一键重置", "10 人 / 10 客户 / 24 商机 / 6 站计划 / 3 条记录 / 目标 + 回款",
    "scripts/seed_demo_synth.py --reset", "T-01", "完成", "清库含 project_file、stage_transition")
add("F0-3", FN, M0, "底栏四项导航", "看板 / 客户 / 商机 / 拜访，当前页高亮",
    "static/i18n.js tabbar()", "T-00", "完成", "旧 6 项已收回 4 项")
add("F0-4", FN, M0, "租户配置下发", "业务线、阶段措辞、品牌色、币种、市场全由配置决定，换公司不改前端",
    "GET /api/tenant · config/tenant.yaml", "T-00", "完成", "换客户只换 yaml")
add("F0-5", FN, M0, "多语言", "中 / 英 / 越 / 泰 一套字典，按人存语言偏好",
    "static/i18n.dict.js · /api/i18n/{lang} · /api/me/lang", "T-00", "完成", "字典 65KB")
add("F0-6", FN, M0, "身份与鉴权", "企微 code 换身份 + HttpOnly 签名 cookie；企微外打开给 401 指引",
    "/api/me · app/auth.py", "T-16", "补", "演示可用，真企微未验")
add("F0-7", FN, M0, "单一入口：旧页面退役", "旧「项目看板」与「项目详情」两份实现已删；/project.html 只做 307 跳商机详情，旧书签不 404",
    "main.py /project.html 307 · 删 index.html / project.html", "T-23", "完成", "客户/我的/报价/语音 7 处链接已直连 /opportunity")

# ---------------- M1 看板 ----------------
M1 = "M1 看板"
add("F1-1", FN, M1, "五筛 + 四 KPI", "业务线 / 国家 / 团队 / 销售 / 时间 → 销售额（目标·达成·GAP）、回款、在谈、拜访",
    "dashboard.html · /api/dashboard/summary · app/domain/dashboard.py", "T-02", "完成", "口径文档见 DATA-ARCHITECTURE §6")
add("F1-2", FN, M1, "销售排行三列", "本月 / MTD / YTD 各用对应口径目标；只列有成交或有目标的人，最多 4 行",
    "dashboard.py rank · dashboard.html topRows()", "T-02", "完成", "个人排行不拿公司目标")
add("F1-3", FN, M1, "客户结构 · 商机漏斗", "四桶（潜在/接洽/成交/流失）+ 五段漏斗；流失条数＝CLOSE 商机数",
    "dashboard.py customer_mix / funnel", "T-02", "完成", "已修「流失 0 条 / 6 万」矛盾")
add("F1-4", FN, M1, "拜访执行 + 三条建议", "计划 / 打卡合规 / 记录完成 + 下一步汇总；建议按 GAP、记录率、覆盖生成",
    "dashboard.py visit_exec · dashboard.html adv", "T-02", "完成", "记录率分支按 due>records")
add("F1-5", FN, M1, "缺失值不冒充 0", "算不出的返回 null 并列进 nulls，页面显示 —",
    "dashboard.py nulls", "T-02", "完成", "缺数据写 — 的唯一来源")

# ---------------- M2 客户页 ----------------
M2 = "M2 客户页"
add("F2-1", FN, M2, "四格 KPI", "MTD 达成 / YTD 完成率 / YEARLY LE（YTD + 在谈加权）/ 年度目标",
    "accounts.html · /api/accounts", "T-03", "完成", "多币种折 CNY")
add("F2-2", FN, M2, "客户状态漏斗", "POTENTIAL→APPROACH→CLOSE 递减；LOST 红虚线旁路不计入收窄",
    "/api/accounts columns", "T-03", "完成", "四档计数和＝客户数")
add("F2-3", FN, M2, "行业比例圆环", "6 行业实/目标数，灰淡＝暂无客户",
    "accounts.html 圆环", "T-04", "补", "缺 Account.industry，暂用业务线比例顶替")
add("F2-4", FN, M2, "四档页签与行结构", "POTENTIAL / APPROACH / CLOSE / LOST 行内容各自不同，默认落有客户那一档",
    "accounts.html", "T-03", "完成", "行内带停留天数与超期红点")
add("F2-5", FN, M2, "客户流转流程图", "点横条出图：POTENTIAL→判定→客户ID→商机→CLOSE/LOST",
    "accounts.html 横条", "T-05", "补", "现在只弹一句说明")

# ---------------- M3 客户档案 / 建档 / 潜在池 ----------------
M3 = "M3 客户档案"
add("F3-1", FN, M3, "客户档案页", "基本信息 + 完善度 + 项目 + 联系人 + 跟进时间线",
    "account.html · /api/accounts/{id}", "T-06", "补", "缺信贷额度区、缺「去拜访 / 开商机」两按钮")
add("F3-2", FN, M3, "四档档案差异", "APPROACH 显示卡在哪关与下一关缺项；CLOSE 显示订单与信用；LOST 显示丢单额且不给开商机",
    "—", "T-06", "新建", "按档案页四档分区做")
add("F3-3", FN, M3, "潜在池 P- 号", "未建档只给 P- 临时号；产品 / 供应 / 价格三项判定，全 OK 才发 C 号",
    "—", "T-07", "新建", "需要 account 状态位与编号规则")
add("F3-4", FN, M3, "新建客户建档页", "五项判定流程，建档后可直接开 START 商机",
    "—", "T-07", "新建", "依赖 F3-3")
add("F3-5", FN, M3, "LOST 原因表单", "分类 + 说明 + 对手 + 能否复活，写进流失归因",
    "Project.close_reason（只有枚举）", "T-08", "新建", "现在无法记录原因明细")

# ---------------- M4 商机主页 ----------------
M4 = "M4 商机主页"
add("L01-1", FN, M4, "页头 + 四筛 + 四 KPI", "商机·N 个 / M 客户；业务、市场、团队、销售；商机·客户、潜在销售额、平均商机金额、潜在 GAP",
    "opportunities.html · /api/opportunities · /stats", "L01-1", "完成", "筛选与计数一致")
add("L01-2", FN, M4, "逐级累计双漏斗 + 五色", "商机数、销售额两列单调收窄；START 蓝 / 30 绿 / 60 红 / 90 橘 / 100 紫；带 WINRATE·LOST·30→90",
    "/api/opportunities/stats levels", "L01-2", "完成", "stage 配色与详情页一致")
add("L01-3", FN, M4, "商机卡 + 阶段 chips + 高频词", "卡六行（名/客户·业务/详情/关键词/要点/停留+金额），chips 与漏斗同色，顶部「详情高频词」",
    "opportunities.html · /api/opportunities/keywords", "L01-3", "完成", "新建抽屉同期改详情模式")
add("L01-4", FN, M4, "十人销售与分配", "A–J 十个销售，商机按人分配，下拉按字母排",
    "scripts/seed_demo_synth.py", "L01-4", "完成", "覆盖 10 客户 24 商机")

# ---------------- M5 商机详情 ----------------
M5 = "M5 商机详情"
add("L02-1", FN, M5, "详情页骨架 + 取数", "/opportunity?id=；头：商机名 / 编码 / 客户 / 阶段 / 金额 / 负责人 / 停留天数",
    "opportunity.html · /api/opportunities/{oid}", "L02-1", "完成", "12 条商机路由已注册")
add("L02-2", FN, M5, "表单定稿排布", "客户·业务·状态三下拉一行；商机名·联系人·预估金额三填空一行；详情框内右上角「⌨ 手动输入 / 🎙 语音转文字」；无「下一步」；底部 SAVE / EDIT / 提交",
    "opportunity.html .row3/.row3n/.dbar/.act3", "L02-2", "完成", "按钮类名 .chipbtn，避免与 KPI 冲突")
add("L02-3", FN, M5, "阶段条与门禁", "五段中文名（START 需求 / 30 测试送样 / 60 谈判 / 90 订单 / 100 复购）；只能推相邻一级；缺项逐条提示；写 stage_transition",
    "PATCH /api/opportunities/{oid} · GATES", "L02-3", "完成", "缺项返回 400 detail.missing")
add("L02-4", FN, M5, "明细 / 金额", "型号、数量、单价、金额折 CNY；无明细显示「金额待补」",
    "opportunity.html 明细区", "L02-4", "完成", "只读，改明细需回列表页")
add("L02-5", FN, M5, "跟进时间线", "拜访记录 + 阶段流转 + 文件合并倒序，限 30 条；空态「还没有记录」",
    "GET /api/opportunities/{oid}/timeline", "L02-5", "完成", "中文段名 + 谁 + 备注")
add("L02-6", FN, M5, "文件与证据", "图纸 / 测试报告 / 现场照上传，20MB 上限，只存 key、回读现签地址，可删",
    "GET/POST/DELETE /api/opportunities/{oid}/files · routes_files", "L02-6", "完成", "本地后端已通，COS 待密钥")

# ---------------- M6 拜访 ----------------
M6 = "M6 拜访"
add("F6-1", FN, M6, "四筛 + 时间 + 阶段色字", "业务 / 国家 / 团队 / 销售 + 本周 / 下周 / 上周；30·60·90·100 计数上色",
    "visits.html · /api/visits/week", "T-12", "完成", "按东八区算周")
add("F6-2", FN, M6, "六格阶段栏", "ALL / START / 30 / 60 / 90 / 100 站数，点格筛，底部翻页条同步",
    "visits.html", "T-12", "完成", "与计划列表同源")
add("F6-3", FN, M6, "计划 / 记录双列", "左计划（时间、客户、阶段号、目标、上次下一步灰条）；右记录三段色块（共识 / 支持 / 下一步）",
    "visits.html · /api/visits/records", "T-12", "完成", "无记录留空不占位")
add("F6-4", FN, M6, "打卡写库", "未打＝白底蓝边红点；已打＝浅绿 ✓ 已打卡 HH:MM；带定位与照片",
    "POST /api/visits/plans/{id}/checkin", "T-13", "完成", "smoke_visits 18/18")
add("F6-5", FN, M6, "记录写库", "共识 / 需要支持（五类协作带对口同事）/ 下一步；提交即进客户档案",
    "POST /api/visits/plans/{id}/record", "T-13", "完成", "三段结构化落库")
add("F6-6", FN, M6, "建计划与改期", "新建拜访计划、改时间与目标",
    "POST /api/visits/plans · PATCH /plans/{id}", "T-13", "完成", "列表即时刷新")

# ---------------- M7 排行 / 我的 / 语音 / AI ----------------
M7 = "M7 排行与我"
add("F7-1", FN, M7, "排行榜", "个人与团队双榜，按各自目标算完成率",
    "rank.html · /api/leaderboard", "T-02", "完成", "与看板同口径")
add("F7-2", FN, M7, "我的", "我的商机清单 + 语言切换 + 身份信息",
    "me.html · /api/me/projects · /api/me/lang", "T-00", "完成", "演示态直接给身份")
add("F7-3", FN, M7, "语音录入", "录音 → ASR → 草稿写进时间线，人工确认后生效",
    "voice.html · /api/ai/asr · /api/ai/minutes", "T-17", "完成", "本地 ASR；云 ASR 待配 key")
add("F7-4", FN, M7, "AI 拜访计划", "候选池规则排序（超期 > 阶段 > 金额 > 久未联系）+ AI 话术，可存周计划",
    "/api/ai/visit-plan · /save · /week · /api/visits/plan", "T-18", "完成", "规则可解释，AI 只写话术")
add("F7-5", FN, M7, "AI 拜访纪要", "一段口述 → 共识 / 支持 / 下一步三段草稿",
    "/api/ai/visit-note", "T-18", "完成", "草稿需人工确认")
add("F7-6", FN, M7, "AI 线索判断", "线索打分 + 建议动作",
    "/api/ai/lead", "T-18", "完成", "空态兜底不报错")

# ---------------- M8 报价 / 选品 / 主数据 / 文件 ----------------
M8 = "M8 报价与主数据"
add("F8-1", FN, M8, "报价单", "确定性公式算价 → 存版本 → 确认 → 60→90 门禁认这张单，旧版本作废不删除",
    "quote.html · /api/pricing/* · /api/projects/{id}/quotes", "T-22", "完成", "AI 不参与算价")
add("F8-2", FN, M8, "选品对位查询", "输竞品型号或品牌 → 我方对应 SKU + 实战用量 / 工况 / 对手 / 阶段分布",
    "library.html · /api/library/lookup", "T-21", "完成", "三层来源：主数据 / 竞品映射 / 项目实战")
add("F8-3", FN, M8, "主数据维护", "产品库 / 竞品库 / 价格的模板下载、上传预览、提交、导出",
    "data_admin.html · /api/admin/masterdata/*", "T-14", "完成", "smoke_admin 19/19")
add("F8-4", FN, M8, "通用文件通道", "上传 / 回读；COS 私有读，缺密钥回落本地，key 规则不变",
    "/api/files/upload · /api/files/{key}", "T-14", "补", "smoke_files 13/13；COS 通道缺密钥")

# ---------------- M9 数据导入 ----------------
M9 = "M9 数据导入"
add("F9-1", FN, M9, "Excel 导入预演 / 提交", "上传 → 解析 → 预演（新增/更新/跳过）→ 用 stage_token 确认入库，不重新解析",
    "import.html · /api/import · /api/import/commit", "T-19", "完成", "同文件 sha256 去重，失败整批回滚")
add("F9-2", FN, M9, "导入台账", "谁在什么时候传了什么、带来多少增量",
    "GET /api/import/batches", "T-19", "完成", "最多 20 条")
add("F9-3", FN, M9, "未知编码清单", "项目里在用、主数据还没有的编码，按使用频次排",
    "GET /api/import/unknown-skus", "T-19", "完成", "直接可交产品经理补主数据")
add("F9-4", FN, M9, "历史商机存档导入", "281 条老商机批量入库（一次性脚本）",
    "scripts/import_opp_archive.py", "T-19", "完成", "跑前先备份")

# ---------------- 加速器 ----------------
A0 = "A1 演示与数据"
add("ACC-01", AC, A0, "DEMO_MODE 开关", "一键切「免登录演示」与「真实鉴权」，不用改代码",
    "app/auth.py · .env DEMO_MODE", "T-00", "完成", "上线前切 false")
add("ACC-02", AC, A0, "合成种子", "一条命令重置全套演示数据，包含阶段流转与文件记录",
    "scripts/seed_demo_synth.py --reset", "T-01", "完成", "清库顺序已修，不再重复流转")
add("ACC-11", AC, A0, "多语言字典", "中英越泰一套 65KB 字典，页面统一引用",
    "static/i18n.dict.js · i18n.js", "T-00", "完成", "新增语言只加一份 key")

A1 = "A2 自查与回归"
add("ACC-03", AC, A1, "规格自查 34 项", "逐条断言页面结构与接口行为对定稿，含时间线与文件上传",
    "tests/verify_spec_leads.py", "T-20", "完成", "34/34 PASS（云主机 3.10 环境同样 PASS）")
add("ACC-04", AC, A1, "商机冒烟", "造临时库验建单 / 编码前缀 / 金额 / 筛选 / 统计 / 产品库",
    "tests/smoke_opportunities.py", "T-20", "完成", "本轮修了库残留导致的重跑失败")
add("ACC-05", AC, A1, "拜访 / 文件 / 主数据冒烟", "18 / 13 / 19 项，覆盖打卡、记录、上传、模板、导入",
    "tests/smoke_visits.py · smoke_files.py · smoke_admin.py", "T-20", "完成", "全 PASS")
add("ACC-06", AC, A1, "看板冒烟", "四 KPI、漏斗单调、三条建议随数据变",
    "tests/smoke_dashboard.py", "T-20", "完成", "全部通过")
add("ACC-07", AC, A1, "报价门禁 / 导入回归", "门禁拦截与导入事务回滚",
    "tests/test_quote_gate.py · test_import_flow.py", "T-20", "完成", "改门禁必跑")
add("ACC-08", AC, A1, "定稿截图流水线", "Edge headless、2x、520 宽、--disable-gpu，出图与定稿逐块对比",
    "命令模板见 docs/SPEC-LEADS.md", "T-20", "完成", "小于 520 宽会裁右侧")
add("ACC-09", AC, A1, "内联脚本提取", "把页面内联 JS 抽出来做 node --check，防闭合标签丢失",
    "scripts/extract_inline_js.py", "T-20", "完成", "opportunity.html 曾因缺 </script> 整页不执行")

A2 = "A3 运维与交付"
add("ACC-10", AC, A2, "主数据模板与校验", "选品库 / 竞品库 xlsx 模板 + 结构检查脚本",
    "static/ETIA-选品库-产品主数据.xlsx · scripts/check_opp_template.py", "T-14", "完成", "产品经理直接填")
add("ACC-12", AC, A2, "一键推送", "push 到 CNB main，remote 已内嵌令牌",
    "scripts/push_to_cnb.sh", "T-00", "完成", "提交信息带任务号")
add("ACC-13", AC, A2, "线上体检", "不用 SSH，对公网地址验四页三接口，可顺手截图",
    "deploy/verify-live.ps1", "D-05", "完成", "对线上旧版跑出 4 项失败，说明脚本有效")
add("ACC-14", AC, A2, "部署演练", "在云主机 Ubuntu 22.04 从零跑通部署脚本，暴露并修掉 3.10 依赖问题",
    "deploy/demo-lite.sh", "D-02", "完成", "7 步全绿，34/18/13 全 PASS")

# ---------------- 部署 ----------------
D0 = "D1 演示上线"
add("DEP-01", DP, D0, "演示版一键部署", "sqlite + systemd + 8000，装依赖、灌种子、健康检查一条命令",
    "deploy/demo-lite.sh", "D-02", "完成", "线上 43.142.166.28:8000 已 7 步跑通；旧编号 T-15")
add("DEP-05", DP, D0, "线上体检", "四页 + 三接口 + 截图，部署完与演示前各跑一次",
    "deploy/verify-live.ps1", "D-05", "完成", "当前线上 4 项失败＝旧版证据")
add("DEP-06", DP, D0, "端口与防火墙", "22 通、8000 通、80/443 未通；8000 外网可访问",
    "腾讯云控制台防火墙", "D-06", "完成", "8000 已实测可达，无需再放行")
add("DEP-07", DP, D0, "SSH 通道", "etia_deploy 私钥带口令（bcrypt），非交互 ssh 一律 publickey 拒绝；服务器已认这把公钥",
    "C:\\Users\\inner\\.ssh\\etia_deploy", "D-01", "阻塞", "走 OrcaTerm 网页终端粘贴可绕过；要自动化仍需 ssh-agent 或口令")
add("DEP-08", DP, D0, "服务器代码版本", "线上＝f632c64 干净装机：summary 200、/project.html 307 跳商机详情、旧 /api/dashboard 404、首页 DASHBOARD",
    "43.142.166.28:8000", "D-02", "完成", "外网四项判据全对；旧目录整目录重建，无残留")

D1 = "D2 生产与集成"
add("DEP-02", DP, D1, "生产版 compose", "Docker + MySQL + Caddy 单机部署，含域名证书模式",
    "docker-compose.yml · deploy/bootstrap.sh", "D-03", "未跑", "演示过了再切，别提前动")
add("DEP-03", DP, D1, "更新流程", "备份 → ff-only 拉取 → 重建 → 健康检查",
    "deploy/update.sh", "D-04", "未跑", "依赖生产版先跑起来")
add("DEP-04", DP, D1, "备份", "库 + 上传目录打包留存",
    "deploy/backup.sh", "D-04", "未跑", "上生产前必须先验一次")
add("DEP-09", DP, D1, "域名与证书", "crm.etia.cn A 记录指过来，Caddy 自动签 443",
    "deploy/Caddyfile", "D-06", "待办", "DNS 是否已配未确认；80/443 未放行")
add("DEP-10", DP, D1, "企微 OAuth", "CORP_ID / AGENT_ID / SECRET + 可信域名 + 应用主页",
    "app/wecom · /api/me", "T-16", "待办", "三个参数未提供")
add("DEP-11", DP, D1, "COS 对象存储", "桶 306090-1303055923 · ap-shanghai · 私有读",
    "app/storage · routes_files presign", "D-07", "待办", "缺 SecretId / SecretKey")
add("DEP-13", DP, D0, "旧容器与镜像清理", "旧 Docker 版 etia-crm-app-1 已删容器、删镜像（约 250MB），只剩 mysql 容器；8000 由 systemd 独占",
    "docker rm/rmi · docker ps -a", "D-02", "完成", "镜像列表仅剩 mysql:8.0")
add("DEP-12", DP, D1, "生产 MySQL", "容器 etia-crm-db-1，只在 3306 内网",
    "docker-compose.yml", "D-03", "未验", "环境已有，迁移脚本尚未在真库跑")

STATUS_ORDER = ["完成", "补", "新建", "待办", "未跑", "未验", "阻塞"]
STATUS_NOTE = {"完成": "已交付且可验收", "补": "主体可用，缺定稿里的某一块",
               "新建": "从零要做", "待办": "等外部参数或配置", "未跑": "代码在，从未在目标环境执行",
               "未验": "环境存在，没做端到端验证", "阻塞": "卡在外部条件，做不了"}


def pct(n, d):
    return f"{n}/{d}（{round(n / d * 100)}%）" if d else "—"


def build_md():
    lines = ["# 306090 · 产品总册（功能 / 代码 / 加速器 / 部署）",
             "",
             "一句话：**这张表把「用户能做什么、代码落在哪、用什么工具验、部署到哪」压成一条主线**，每条都有任务号，能勾、能对账、能交给别人接着跑。",
             "",
             f"由 `scripts/build_register.py` 生成，共 {len(ROWS)} 条；改数据只改脚本里的 ROWS，再跑一次。",
             "",
             "| 层 | 条数 | 完成 | 补 | 新建 | 待办/未跑/未验 | 阻塞 |",
             "|---|---|---|---|---|---|---|"]
    for layer in (FN, AC, DP):
        sub = [r for r in ROWS if r["layer"] == layer]
        c = lambda s: sum(1 for r in sub if r["status"] == s) or "—"  # noqa: E731
        other = sum(1 for r in sub if r["status"] in ("待办", "未跑", "未验"))
        lines.append(f"| {layer} | {len(sub)} | {c('完成')} | {c('补')} | {c('新建')} | {other or '—'} | {c('阻塞')} |")
    lines.append("")
    lines.append("状态含义：" + "；".join(f"**{k}**＝{v}" for k, v in STATUS_NOTE.items()))
    lines.append("")

    for layer, title in ((FN, "一、功能层：用户能做什么"), (AC, "二、加速器层：用什么把它做快做稳"), (DP, "三、部署层：跑在哪、怎么上")):
        lines += [f"## {title}", ""]
        cur = None
        for r in [x for x in ROWS if x["layer"] == layer]:
            if r["module"] != cur:
                cur = r["module"]
                lines += ["", f"### {cur}", "", "| ID | 功能 | 内容与验收点 | 代码落点 | 任务 | 状态 | 备注 |",
                          "|---|---|---|---|---|---|---|"]
            lines.append("| {id} | {name} | {detail} | `{code}` | {task} | {status} | {note} |".format(**r))
        lines.append("")

    # 任务表
    tasks = {}
    for r in ROWS:
        t = r["task"]
        if t in ("—", ""):
            continue
        d = tasks.setdefault(t, {"ids": [], "names": [], "status": set(), "layer": r["layer"]})
        d["ids"].append(r["id"])
        d["names"].append(r["name"])
        d["status"].add(r["status"])
    lines += ["## 四、任务清单（按这个顺序跑）", "",
              "| 任务 | 覆盖条目 | 内容 | 状态 | 先决 |", "|---|---|---|---|---|"]
    order = sorted(tasks, key=lambda x: (x.startswith("D"), x))
    for t in order:
        d = tasks[t]
        if d["status"] == {"完成"}:
            st = "完成"
        elif "阻塞" in d["status"]:
            st = "阻塞"
        elif d["status"] <= {"完成", "补"}:
            st = "部分完成"
        elif "新建" in d["status"]:
            st = "未开始"
        else:
            st = "待外部参数"
        dep = {"D-02": "D-01 通道", "D-03": "D-02", "D-04": "D-03", "D-05": "—",
               "D-01": "口令 / ssh-agent", "D-06": "—", "D-07": "COS 密钥",
               "T-04": "T-03", "T-05": "T-03", "T-06": "T-03", "T-07": "T-06",
               "T-08": "T-06", "T-16": "D-02 + 企微参数"}.get(t, "—")
        lines.append(f"| {t} | {'、'.join(d['ids'][:4])}{'…' if len(d['ids']) > 4 else ''} | {'；'.join(d['names'][:2])}{'…' if len(d['names']) > 2 else ''} | {st} | {dep} |")
    lines.append("")
    lines += ["### 旧编号对照（FUNCTION-LIST v1 里的 T 号）", "",
              "| 旧任务 | 当时内容 | 现在落在哪 |", "|---|---|---|",
              "| T-09 | 商机列表验收 + 新建实测 | L01-1 ~ L01-4 |",
              "| T-10 | 门禁回归 | L02-3（GATE 那一套） |",
              "| T-11 | 商机详情复排 | L02-1 ~ L02-2 |",
              "| T-15 | 服务器部署 | D-02（旧编号就是它，别再单开） |",
              ""]

    lines += ["## 五、现在卡在哪（按影响排序）", "",
              "1. **DEP-07 SSH 自动化通道**：私钥带口令，非交互解不开。部署本身已用 OrcaTerm 粘贴跑通，所以只影响「我能不能一条命令帮你更新」，不影响明天演示。",
              "2. **F3-x 客户档案三件套**（档案四档差异、潜在池与建档、LOST 表单）：全是从零，是产品上最大的一块欠账。",
              "3. **外部参数**：企微三件套（DEP-10）、COS 密钥（DEP-11）、域名 DNS（DEP-09）。这三项不阻塞演示，但决定「企微里能不能直接点开」和「文件能不能存云上」。",
              "4. **生产库**：MySQL 容器在、但迁移脚本没在真库跑过（DEP-12），切真数据前必须先演练一次。",
              "",
              "## 六、怎么用这张表跑进程", "",
              "1. 每天开工先跑 `python scripts/build_register.py`，看状态分布有没有变。",
              "2. 取一条任务，改完跑对应自查（ACC-03～ACC-07），截图（ACC-08），提交信息写任务号。",
              "3. 状态从 新建 → 进行中（在 note 里写卡点）→ 完成，只改脚本里的 ROWS 一处。",
              "4. 部署类任务（D-x）单独一栏，只有真在目标环境跑过才允许写「完成」，演练环境一律写「演练通过」。",
              ""]
    return "\n".join(lines)


def build_csv():
    path = DOCS / "product-register.csv"
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["id", "layer", "module", "name", "detail", "code", "task", "status", "note"])
        w.writeheader()
        w.writerows(ROWS)
    return path


HTML_TPL = """<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>306090 · 产品总册</title>
<style>
:root{--deep:#083090;--blue:#0B47A8;--bright:#1D6FD0;--green:#237A35;--lime:#8CD456;
      --ink:#12263F;--mute:#5B6B85;--line:#DCE5F5;--bg:#F5F8FE;--card:#fff}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
     font-family:-apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
.head{background:linear-gradient(120deg,var(--deep),var(--blue) 60%,var(--bright));
      color:#fff;padding:22px 22px 18px}
.head h1{margin:0;font-size:19px;letter-spacing:.5px}
.head .sub{margin-top:6px;font-size:12px;opacity:.85}
.wrap{max-width:1180px;margin:0 auto;padding:16px 14px 60px}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(128px,1fr));gap:10px;margin:14px 0 8px}
.stat{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 14px}
.stat b{display:block;font-size:22px;line-height:1.1;color:var(--deep)}
.stat span{font-size:11px;color:var(--mute)}
.bar{height:8px;background:#E6EDFA;border-radius:6px;overflow:hidden;margin:10px 0 18px}
.bar i{display:block;height:100%;background:linear-gradient(90deg,var(--bright),var(--lime));width:0;transition:width .3s}
.tools{display:flex;flex-wrap:wrap;gap:8px;margin:4px 0 14px}
.tools input,.tools select{border:1px solid var(--line);background:#fff;border-radius:9px;
      padding:8px 10px;font-size:12px;color:var(--ink);outline:none}
.tools input{min-width:220px;flex:1}
.tools button{border:1px solid var(--line);background:#fff;border-radius:9px;padding:8px 12px;
      font-size:12px;cursor:pointer;color:var(--mute)}
.tools button.on{background:var(--deep);color:#fff;border-color:var(--deep)}
.module{margin-top:18px}
.module h2{font-size:13px;letter-spacing:2px;color:var(--blue);margin:0 0 8px;
      text-transform:uppercase;display:flex;align-items:center;gap:8px}
.module h2 em{font-style:normal;font-size:11px;color:var(--mute);letter-spacing:0}
.row{display:grid;grid-template-columns:26px 76px 1fr 136px 220px;gap:10px;align-items:start;
     background:var(--card);border:1px solid var(--line);border-radius:11px;padding:11px 12px;margin-bottom:8px}
.row .chk{width:17px;height:17px;margin-top:2px;accent-color:var(--green);cursor:pointer}
.row .id{font-size:11px;font-weight:700;color:var(--deep);letter-spacing:.3px}
.row .nm{font-size:13px;font-weight:600;margin-bottom:3px}
.row .dt{font-size:11.5px;color:var(--mute);line-height:1.55}
.row .cd{font-size:10.5px;color:#7A88A0;font-weight:400;font-family:ui-monospace,Consolas,monospace;
     margin-top:5px;word-break:break-all}
.row .right{text-align:right}
.tag{display:inline-block;font-size:10.5px;padding:2px 8px;border-radius:999px;white-space:nowrap}
.s-完成{background:#E9F6EC;color:var(--green)}
.s-补{background:#FFF3E2;color:#A15C00}
.s-新建{background:#EEF1F8;color:#54627D}
.s-待办,.s-未跑,.s-未验{background:#EAF1FE;color:var(--blue)}
.s-阻塞{background:#FDECEC;color:#B42318}
.tsk{font-size:10.5px;color:var(--mute);margin-top:4px}
.row.done{background:#F4FAF5}
.row.done .nm{color:var(--green)}
.row.done .nm::after{content:" ✓";font-weight:400}
.foot{margin-top:22px;font-size:11px;color:var(--mute);text-align:center}
@media(max-width:900px){.row{grid-template-columns:24px 70px 1fr}.row .right,.row .tsk{grid-column:2/4;text-align:left}}
</style></head><body>
<div class="head"><h1>306090 · 产品总册</h1>
  <div class="sub">功能 / 代码 / 加速器 / 部署 一条主线 · 每条带任务号 · 勾选自动存本机</div></div>
<div class="wrap">
  <div class="stats" id="stats"></div>
  <div class="bar"><i id="pbar"></i></div>
  <div class="tools">
    <input id="q" placeholder="搜功能、代码、任务号…">
    <select id="ly"><option value="">全部层</option><option>功能</option><option>加速器</option><option>部署</option></select>
    <button data-st="">全部</button>
    <button data-st="完成">完成</button>
    <button data-st="补">补</button>
    <button data-st="新建">新建</button>
    <button data-st="阻塞">阻塞</button>
  </div>
  <div id="list"></div>
  <div class="foot">由 scripts/build_register.py 生成 · 勾选状态存在浏览器 localStorage</div>
</div>
<script>
const ROWS = __DATA__;
const KEY = 'etia-register-v1';
const checked = JSON.parse(localStorage.getItem(KEY) || '{}');
let stFilter = '', layerFilter = '', kw = '';

function save(){ localStorage.setItem(KEY, JSON.stringify(checked)); }
function match(r){
  if (layerFilter && r.layer !== layerFilter) return false;
  if (stFilter && r.status !== stFilter) return false;
  if (kw){ const h = (r.id+r.name+r.detail+r.code+r.task+r.module).toLowerCase();
           if (!h.includes(kw.toLowerCase())) return false; }
  return true;
}
function render(){
  const rows = ROWS.filter(match);
  const groups = {};
  rows.forEach(r => (groups[r.module] = groups[r.module] || []).push(r));
  let out = '';
  for (const m of Object.keys(groups)){
    const g = groups[m];
    const done = g.filter(r => checked[r.id]).length;
    out += `<div class="module"><h2>${m}<em>${done}/${g.length} 已勾</em></h2>`;
    for (const r of g){
      const on = !!checked[r.id];
      out += `<div class="row ${on?'done':''}">
        <input class="chk" type="checkbox" data-id="${r.id}" ${on?'checked':''}>
        <div class="id">${r.id}</div>
        <div><div class="nm">${r.name}</div><div class="dt">${r.detail}</div>
             <div class="cd">${r.code}</div></div>
        <div class="right"><span class="tag s-${r.status}">${r.status}</span>
             <div class="tsk">${r.task}</div></div>
        <div class="tsk">${r.note}</div>
      </div>`;
    }
    out += '</div>';
  }
  document.getElementById('list').innerHTML = out || '<p class="foot">没有匹配的条目</p>';
  document.querySelectorAll('.chk').forEach(c => c.onchange = e => {
    checked[e.target.dataset.id] = e.target.checked; save(); render(); });
  const total = ROWS.length, ticked = Object.values(checked).filter(Boolean).length;
  document.getElementById('pbar').style.width = (ticked/total*100).toFixed(1) + '%';
  const done = ROWS.filter(r => r.status==='完成').length;
  const blocked = ROWS.filter(r => r.status==='阻塞').length;
  const tickedDone = ROWS.filter(r => checked[r.id]).length;
  document.getElementById('stats').innerHTML = `
    <div class="stat"><b>${total}</b><span>条目合计</span></div>
    <div class="stat"><b>${done}</b><span>状态＝完成</span></div>
    <div class="stat"><b>${blocked}</b><span>阻塞</span></div>
    <div class="stat"><b>${tickedDone}</b><span>我已勾选</span></div>
    <div class="stat"><b>${(tickedDone/total*100).toFixed(0)}%</b><span>勾选进度</span></div>`;
}
document.getElementById('q').oninput = e => { kw = e.target.value; render(); };
document.getElementById('ly').onchange = e => { layerFilter = e.target.value; render(); };
document.querySelectorAll('.tools button').forEach(b => b.onclick = () => {
  document.querySelectorAll('.tools button').forEach(x => x.classList.remove('on'));
  b.classList.add('on'); stFilter = b.dataset.st; render(); });
document.querySelector('.tools button').classList.add('on');
render();
</script></body></html>
"""


def build_html():
    path = DOCS / "product-register.html"
    data = json.dumps(ROWS, ensure_ascii=False).replace("<", "\\u003c")
    path.write_text(HTML_TPL.replace("__DATA__", data), encoding="utf-8")
    return path


if __name__ == "__main__":
    md = build_md()
    (DOCS / "PRODUCT-REGISTER.md").write_text(md, encoding="utf-8")
    print(build_csv())
    print(build_html())
    print(f"条目 {len(ROWS)}；完成 {sum(1 for r in ROWS if r['status']=='完成')}"
          f"；阻塞 {sum(1 for r in ROWS if r['status']=='阻塞')}")
