# YTD 销售推送接口（财务 / AGENT 专用）

销售端不再有「导入 YTD」按钮。YTD 由后台财务或 AGENT 每天推一次，走固定地址 + token。

## 地址

```
POST https://306090.etia-tech.com/api/ytd/push
```

鉴权：请求头 `X-Import-Token: <token>`，或查询串 `?token=<token>`。
token 存在服务器 `/opt/etia-crm/.env` 的 `YTD_IMPORT_TOKEN`，改完要 `systemctl restart etia-crm`。

自检（不写库）：

```
GET https://306090.etia-tech.com/api/ytd/ping?token=<token>
→ {"ok":true,"accounts":14}
```

## 两种推法

1) 传文件（ERP 导出的 xlsx / csv，multipart 字段名 `file`）

```bash
curl -X POST "https://306090.etia-tech.com/api/ytd/push" \
  -H "X-Import-Token: $TOKEN" \
  -F "file=@ytd_20261128.xlsx"
```

2) 传 JSON（AGENT 直接拼数，不用生成文件）

```bash
curl -X POST "https://306090.etia-tech.com/api/ytd/push" \
  -H "X-Import-Token: $TOKEN" -H "Content-Type: application/json" \
  -d '{"rows":[{"客户ID":"C-26-0001","YTD销售额":268000,"行业":"ELEC_MFG","业务线":"UV"}]}'
```

返回：

```json
{"ok": true, "matched": 12, "unmatched": ["C-26-0099"], "unmatched_n": 1, "accounts_without_code": 0}
```

## 表头认法（大小写、中英文都吃）

| 用途 | 认的列名 |
| --- | --- |
| 客户键（必填） | 客户ID / 客户编号 / 编码 / code / 客户名称（英文名也可匹配） |
| YTD 金额（必填） | YTD销售额 / 销售额 / 金额 / sale / amount |
| 行业（可选） | 行业 / industry（写了就覆盖旧值，需用新口径代码如 ELEC_MFG） |
| 业务线（可选） | 业务线 / business（写 LABEL 或 UV） |

## 规则

- 只更新已有客户，**不会自动建新档案**；匹配不上的客户 ID 原样返回在 `unmatched`，由人确认后建档（避免重名重复建）。
- 金额折 CNY 后写入 `account.ytd_sales`；客户页、看板、客户卡都用这一个数，没有才回落到「今年成交商机汇总」。
- 每天推一次即可，重复推同一天数据是覆盖，不会累加。
- token 泄露就改 `.env` 里的值并重启，旧 token 立刻失效。
