# 部署速查（腾讯云轻量 · Ubuntu 22.04 · 单机）

> 目标：`https://crm.你的域名` 打开就是可登录的 CRM。
> 预计 30 分钟，除域名解析外全部在服务器上完成。
> 详细架构与变量说明见 [`DEPLOY.md`](DEPLOY.md)。

## 0. 买机器前先确认

| 项 | 要求 |
|---|---|
| 服务器 | 轻量应用服务器，**2 核 4G**，Ubuntu **22.04 LTS**，地域广州/上海 |
| 镜像 | 选「基于操作系统镜像」，不要选 LAMP / 宝塔 / WordPress 等应用镜像 |
| 域名 | 子域名加一条 **A 记录** 指向服务器公网 IP（主域名已备案，子域继承，无需再备案） |
| 端口 | 轻量控制台「防火墙」放行 **22 / 80 / 443**；不放行 80/443 域名永远打不开 |
| 企微 | 已建自建应用，能拿到 CorpID / AgentId / Secret |

## 1. 初始化系统（SSH 上去执行）

```bash
sudo apt update && sudo apt -y upgrade
sudo timedatectl set-timezone Asia/Shanghai
sudo ufw allow OpenSSH && sudo ufw allow 80 && sudo ufw allow 443
sudo ufw --force enable
```

## 2. 装 Docker 与 compose 插件

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER
newgrp docker          # 或退出重登一次，否则 docker 命令要 sudo
docker compose version
```

## 3. 拉代码

```bash
sudo mkdir -p /opt && sudo chown $USER /opt
cd /opt
git clone https://cnb.cool/aietia/306090.git etia-crm
```

私有库需要令牌：用 `https://cnb:<token>@cnb.cool/aietia/306090.git` 克隆，**克隆完立刻把令牌从 remote 里去掉**：

```bash
git remote set-url origin https://cnb.cool/aietia/306090.git
git remote -v      # 确认输出里没有 token
```

## 4. 写 `.env`

```bash
cd /opt/etia-crm
cp .env.example .env
python3 -c "import secrets; print(secrets.token_hex(32))"   # SESSION_SECRET
python3 -c "import secrets; print(secrets.token_urlsafe(24))"  # MYSQL_PASSWORD
```

必填项：

| 变量 | 值 |
|---|---|
| `SESSION_SECRET` | 上面第一条随机串（为空会拒绝登录） |
| `MYSQL_ROOT_PASSWORD` | 随机串 |
| `MYSQL_PASSWORD` | 上面第二条随机串 |
| `WECOM_CORP_ID` / `WECOM_AGENT_ID` / `WECOM_SECRET` | 企微自建应用三件套 |
| `WECOM_BASE_URL` | `https://crm.你的域名`（OAuth 回调按它拼，填错登录会跳回错误地址） |
| `DEMO_MODE` | 生产填 `false`；只想给人看演示再设 `true`（`true` 时禁写） |

`DATABASE_URL` 不用改，compose 已指向容器内的 db 服务。

## 5. 启动与验收

```bash
docker compose up -d --build
docker compose ps
curl -I http://127.0.0.1:8000/        # 期望 200
docker compose logs -f app            # 看启动日志，Ctrl+C 退出
```

## 6. HTTPS（Caddy 自动证书）

```bash
sudo apt install -y debian-keyring debian-archive-keyring apt-transport-https curl
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo apt update && sudo apt install -y caddy
```

把 [`deploy/Caddyfile`](deploy/Caddyfile) 里的域名换成你的，覆盖过去：

```bash
sudo cp deploy/Caddyfile /etc/caddy/Caddyfile
sudo sed -i 's/crm.example.com/crm.你的域名/' /etc/caddy/Caddyfile
sudo systemctl reload caddy
curl -I https://crm.你的域名/         # 首次签发证书约 10-30 秒
```

证书会自动续期，不用管。**8000 端口只绑了 127.0.0.1**，公网访问一律走 443。

## 7. 企微后台四处填写

| 位置 | 填什么 |
|---|---|
| 应用主页 / 工作台地址 | `https://crm.你的域名` |
| 网页授权及 JS-SDK 可信域名 | `crm.你的域名`（不填 https，只填域名；需完成域名归属校验） |
| 应用可见范围 | 只勾用这套系统的销售与主管 |
| 白名单（可选） | `.env` 里 `WECOM_ALLOWED_USERIDS` 填 userid 逗号分隔；留空则交给可见范围控制 |

回调路径固定是 `/wecom/done`，由 `WECOM_BASE_URL` 拼出，不需要单独配置。

## 8. 每日备份（MySQL 单机最实在的一条）

```bash
chmod +x deploy/backup.sh
crontab -e
# 加一行：每天 02:10 备份，保留 14 天
10 2 * * * /opt/etia-crm/deploy/backup.sh >> /var/log/etia-backup.log 2>&1
```

手工验证一次：`/opt/etia-crm/deploy/backup.sh && ls -lh /opt/etia-crm/backup/`

## 9. 以后怎么升级

```bash
cd /opt/etia-crm
git pull
docker compose up -d --build
docker compose ps
```

数据库在 `dbdata` 卷里，`docker compose down` 不会删数据；只有 `down -v` 才会，别手抖。

## 10. 三个常见故障

| 现象 | 原因 | 处理 |
|---|---|---|
| 域名 502 / 打不开 | 80/443 没放行，或 Caddy 没起来 | `sudo systemctl status caddy`、检查轻量控制台防火墙 |
| app 起来就退出 | MySQL 还没初始化完 | compose 已加 healthcheck 等库就绪；若仍反复重启，`docker compose logs db` 看初始化进度 |
| 能打开但登录进不去 | `SESSION_SECRET` 为空，或 `WECOM_BASE_URL` 与真实域名不一致 | `docker compose exec app printenv SESSION_SECRET`（应为非空）；核对 base_url |
