# 演示版上线 Runbook（8000 端口 · sqlite · 免登录）

目标：明天在企微里点开就能演示。不碰生产的 MySQL 容器，不动 80/443，单独 8000 端口跑一份 sqlite 演示库。

已在云主机（Ubuntu 22.04 / Python 3.10.12）从零跑通一遍，7 个步骤全绿，`/api/dashboard/summary` 返回 200，页面 `/` `/accounts` `/opportunities` `/visits` 全部 200，自查 34 项 PASS、拜访 18/18、文件 13/13。

---

## 一、服务器上要做的 4 步

前提：能 ssh 登录 `ubuntu@43.142.166.28`。

```bash
# 1. 拿代码（二选一）
#    a) 有 CNB 访问令牌
sudo git clone https://<用户名>:<令牌>@cnb.cool/aietia/306090.git /opt/etia-crm
#    b) 没有令牌：本机打包后传上去（见第二节）

# 2. 一键部署（装依赖、建库、灌演示数据、装 systemd、健康检查）
cd /opt/etia-crm && sudo APP_USER=ubuntu bash deploy/demo-lite.sh

# 3. 看服务状态
sudo systemctl status etia-crm --no-pager
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/api/dashboard/summary

# 4. 腾讯云控制台 → 轻量应用服务器 → 防火墙 → 放行 8000（TCP）
```

放行后访问：`http://43.142.166.28:8000/`（首页已经是 DASHBOARD 定稿版）。

## 二、没有 CNB 令牌时怎么把代码上去

在 Windows 本机（仓库根目录）：

```powershell
# 打包（只打版本库里的文件，不含 data/uploads）
git archive --format=tar.gz -o $env:TEMP\crm.tar.gz HEAD
# 传上去
scp $env:TEMP\crm.tar.gz ubuntu@43.142.166.28:/tmp/
```

服务器上：

```bash
sudo mkdir -p /opt/etia-crm && sudo tar xzf /tmp/crm.tar.gz -C /opt/etia-crm
cd /opt/etia-crm && sudo APP_USER=ubuntu bash deploy/demo-lite.sh
```

## 三、常见坑（这次都踩过）

| 现象 | 原因 | 处理 |
|---|---|---|
| `sqlmodel==0.0.50` 装不上，报 Requires-Python >=3.11 | Ubuntu 22.04 自带 python3.10 | requirements.txt 已改成 `sqlmodel>=0.0.49,<0.0.51`，3.10 环境会装 0.0.49，功能一致（34 项自查仍全 PASS） |
| `System has not been booted with systemd` | 在容器/演练环境里跑 | 脚本已加兜底：没有 systemd 时用 `nohup` 起服务；真服务器有 systemd，走 systemctl |
| 装 Python 依赖很慢/超时 | 国内直连 PyPI | 脚本默认走清华镜像 `https://pypi.tuna.tsinghua.edu.cn/simple` |
| 浏览器打不开 `:8000`，本机 curl 200 | 腾讯云防火墙没放行 8000 | 控制台放行 TCP 8000 |
| `/var/log/etia-crm.log` 没内容 | 服务没起来 | `sudo journalctl -u etia-crm -n 50` 或看日志尾部 |
| 演示数据被测试污染 | 跑过 `tests/verify_spec_leads.py --write` | `sudo systemctl stop etia-crm`，`.venv/bin/python scripts/seed_demo_synth.py --reset`，再 start |

## 四、上线前自查（服务器上）

```bash
cd /opt/etia-crm && set -a && . ./.env && set +a
.venv/bin/python tests/verify_spec_leads.py http://127.0.0.1:8000   # 34 项应全 PASS
.venv/bin/python tests/smoke_visits.py  http://127.0.0.1:8000       # 18 项
.venv/bin/python tests/smoke_files.py   http://127.0.0.1:8000       # 13 项
```

跑完记得 `seed_demo_synth.py --reset` 清掉测试数据。

## 五、回滚

演示版是独立服务 + 独立 sqlite 文件，回滚就是：

```bash
sudo systemctl stop etia-crm && sudo systemctl disable etia-crm
```

生产 MySQL 容器（`etia-crm-db-1`）和 `/opt/etia-crm` 之外的东西都不受影响。

## 六、之后接真数据（不在明天范围）

1. `.env` 改 `DEMO_MODE=false`，配 `WECOM_CORP_ID / WECOM_AGENT_ID / WECOM_SECRET`
2. `DATABASE_URL` 指到 MySQL 容器
3. 域名 `crm.etia.cn` 的 A 记录指过来，加 Caddy 上 443（腾讯云防火墙放行 80/443）
