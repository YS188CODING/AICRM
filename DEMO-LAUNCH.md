# 演示版上线清单（明天第一版）

目标：企业微信里点开就能用，销售看到的是**有数据的** DASHBOARD + 客户 / 商机 / 拜访四页，
数据是演示假数据（DEMO_MODE），可以点、可以填、可以改，不改动任何真实业务表。

---

## 一、代码侧已完成（本地已验证）

| 项 | 状态 | 验证方式 |
|---|---|---|
| `GET /api/dashboard/summary` + `/dashboard` 页 | 完成 | `python tests/smoke_dashboard.py` 20 项 PASS |
| 主数据上传：模板 / 预览差异 / 提交 / 导出 / 批次 | 完成 | `python tests/smoke_admin.py http://127.0.0.1:8012` 19 项 PASS |
| `/data-admin` 页面（手机竖屏，四步：模板→上传→确认→批次） | 完成 | 本地截图确认 |
| 演示数据种子（3 销售 / 10 客户 / 15 商机 / 6 站计划 / 3 记录 / 目标 / 回款） | 完成 | `python scripts/seed_demo_synth.py` |
| 项目看板首页顶部的 DASHBOARD 入口 | 完成 | — |
| 拜访页：周计划 / 打卡（坐标+门牌照）/ 写记录（共识·支持·下一步） | 完成 | `python tests/smoke_visits.py http://127.0.0.1:8013` 18 项 PASS；库里 `visit_plan.owner_id`、`checkin_at/lat`、`visit_record`、`visit_support` 均已落库核对 |

结论：**明天可演示「看 DASHBOARD + 实地打卡写记录 + 传主数据」三段完整链路。**

---

## 二、服务器上要做的三步（约 15 分钟）

```bash
ssh ubuntu@43.142.166.28
cd /opt/etia-crm
./deploy/backup.sh                 # 先备份，习惯动作
git pull
sudo docker compose up -d --build  # 重建，含新接口与新页面
docker compose exec app python scripts/seed_demo_synth.py   # 灌演示数据（已有客户会自动跳过）
```

`.env` 里演示期需要这几行（演示完把 `DEMO_MODE` 改回 `false` 即恢复真实鉴权）：

```
DEMO_MODE=true
DEMO_READONLY=false        # 允许销售在演示里改数据；只想给人看就设 true
```

自检（在服务器上）：

```bash
curl -s localhost:8000/api/dashboard/summary?time=month | head -c 300
curl -s -o /dev/null -w "%{http_code}\n" localhost:8000/dashboard
curl -s -o /dev/null -w "%{http_code}\n" localhost:8000/data-admin
```

---

## 三、企业微信后台要配的三处（你在管理后台点，需要管理员身份）

入口：<https://work.weixin.qq.com> → 应用管理 → 自建 → 创建应用（名字建议 `ETIA CRM`）

1. **应用主页**：`https://crm.etia.cn/dashboard`（销售点开应用直接落在看板，不用再找菜单）
2. **可信域名 / 网页授权回调**：`crm.etia.cn`（OAuth 回调走 `/wecom/done`，已实现）
   - 「企业微信授权登录」→ 设置授权回调域；「网页授权及JS-SDK」→ 可信域名
   - 两处都要做**域名归属校验**：它会给你一个 `WW_verify_xxxx.txt`，放到 `app/web/static/` 下即可（Caddy 已托管静态目录）
3. **自定义菜单**：`看板 /dashboard`、`客户 /accounts`、`拜访 /visits`、`主数据 /data-admin`（只给产品经理可见）

三个值在哪拿：

| .env 变量 | 后台位置 | 形如 |
|---|---|---|
| `WECOM_CORP_ID` | 我的企业 → 企业信息 → 底部「企业ID」 | `ww1234567890abcdef` |
| `WECOM_AGENT_ID` | 应用详情页 → AgentId | `1000002` |
| `WECOM_SECRET` | 应用详情页 → Secret（点「查看」，只显示一次） | 43 位串 |

再补 `WECOM_BASE_URL=https://crm.etia.cn`。可见范围建议先只放 3 个销售 + 你自己。
域名侧还要一条 DNS：`crm.etia.cn` A 记录 → `43.142.166.28`（Caddy 会自动签发证书）。

---

## 四、你要去控制台创建的资源（我这边只等地址）

### 1）MySQL —— 不用你建，已有的就是它

- 实例：腾讯云轻量 `43.142.166.28` 上的 `mysql:8.0` 容器（`etia-crm-db-1`，只在内网 3306）
- 库名：`etia_crm`（compose 里 `MYSQL_DATABASE` 自动建）
- 表：`create_all` + `ensure_schema` 自动建；**MySQL 不补列**，以后加字段走 Alembic 迁移
- 你在控制台**不需要做任何操作**；要连进去看数据：
  ```bash
  docker compose exec db mysql -u root -p etia_crm
  ```

### 2）COS 桶 —— 你已经建好，只差一把子账号密钥

| 项 | 实际值（已验证） |
|---|---|
| 桶名 | `306090-1303055923`（私有读） |
| 地域 | `ap-shanghai` |
| 目录 | 你建的 `VISIT PHOTO` 带空格和大写，代码统一走小写前缀 `visit/`（对象存储没有真文件夹，两者互不影响） |
| 现状 | 读通道已验证（GET 200、36.6KB），**写通道缺 SecretId / SecretKey** |

你要去建的就一个：**CAM 子账号密钥**（别用主账号密钥，泄露就是整账号权限）

1. 打开 <https://console.cloud.tencent.com/cam> → 用户 → 新建子用户
   - 名称：`etia-crm-app`；访问方式勾「编程访问」（会生成 SecretId / SecretKey）
2. 给这个子用户一条**自定义策略**（只允许这一个桶的读写，别给 `QcloudCOSFullAccess`）：

```json
{
  "version": "1.0",
  "statement": [
    {
      "effect": "allow",
      "action": ["cos:GetObject", "cos:PutObject", "cos:DeleteObject", "cos:HeadObject"],
      "resource": [
        "qcs::cos:ap-shanghai:uid/1303055923:306090-1303055923/visit/*",
        "qcs::cos:ap-shanghai:uid/1303055923:306090-1303055923/voice/*",
        "qcs::cos:ap-shanghai:uid/1303055923:306090-1303055923/report/*",
        "qcs::cos:ap-shanghai:uid/1303055923:306090-1303055923/import/*"
      ]
    }
  ]
}
```

3. 把 `SecretId` / `SecretKey` 发我，我填进服务器 `.env` 的 `COS_SECRET_ID` / `COS_SECRET_KEY`，跑一次真实上传验证。

> 顺带两件事，等你一句话：
> - 你给的 `electronics-industry.jpg` 文件头是 RIFF/WEBP（后缀是 .jpg），浏览器能显示但部分老系统/打印预览会认不出，要不要我统一转真 JPEG；
> - `VISIT PHOTO` 这个目录要不要改成全小写 `visit`（我建议改，省得以后 URL 里一堆 `%20`）。

### 3）主数据入口 —— 已经在 `/data-admin`

产品经理每月更新价格/型号的流程：

1. 打开 `/data-admin` → 「导出当前主数据」，拿到现在的全量（三张 sheet）
2. 改「价格调整」sheet（只填 产品编码 + 单价）或补「我方产品」新行
3. 上传 → **先看差异**（新增几条、改价几条、哪几行缺主键）→ 确认提交
4. 提交后：`product_price_log` 记下原价/新价/批次/操作人，报价单能回溯「当时按哪版价格报的」

---

## 五、演示脚本（给销售讲的时候按这个顺序）

1. 企微点开应用 → 落 DASHBOARD：先讲「一块屏幕看完业绩、商机、客户、拜访」
2. 点顶部筛选：业务切 LABEL/UV、国家切「海外」看越南泰国合并口径、时间切本周/本月/本年
3. 排行：三列对照（本期 / MTD / YTD），点人看个人
4. 客户结构 + 商机漏斗：说清「客户四档不是手工填的，是从商机阶段推出来的」
5. 拜访执行：计划几站、打卡几站、记录几条，下一步从记录里自动汇总
6. **现场演打卡**：进 `/visits` → 点「打卡」（会带坐标）→ 「拍门牌照」（真上传）→ 「写记录」三段（共识 / 需要什么支持 / 下一步）→ 保存后卡片立刻变「已记录」，DASHBOARD 的打卡率同步涨一格
6. 建议三条：全部由数据算出来，缺数据就直说缺，不编
7. 客户 / 商机 / 拜访页：阶段门禁（START→30→60→90→100 各自要什么材料）
8. 最后打开 `/data-admin`：产品经理每月自己更新价格，不用找开发

---

## 六、演示期风险与对策

| 风险 | 对策 |
|---|---|
| 销售在演示里乱改，数据不好看 | 演示前跑一次 `seed_demo_synth.py --reset`，一分钟回到干净状态 |
| 演示库和真实库混在一起 | 现在还没真实数据，混着也无害；有真实数据后必须拆库（独立 `DATABASE_URL`） |
| 企微 OAuth 没配好，点开白屏 | 先用 `DEMO_MODE=true` 免登录验证页面，再配 OAuth；`/api/me` 在 demo 下返回 `oauth_url=null` |
| 迁移丢列（MySQL 不补列） | 上线后第一件事是把 Alembic 接进来，之后加字段只走 migration |
