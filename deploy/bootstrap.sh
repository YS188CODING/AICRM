#!/usr/bin/env bash
# ETIA CRM 一键部署（Ubuntu 22.04 / 腾讯云轻量）
#
# 用法（在服务器上、仓库根目录执行）：
#   sudo bash deploy/bootstrap.sh              # 先看效果：用 IP + 8000 端口访问，不管域名
#   sudo bash deploy/bootstrap.sh crm.etia.cn  # 正式：域名 + 自动 HTTPS，8000 不对外
#
# 做的事：装 Docker → 生成 .env（密码自动随机）→ 构建启动 → 等健康检查 →（可选）装 Caddy 签证书 → 装每日备份
set -euo pipefail

DOMAIN="${1:-}"
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_DIR"

blue() { printf "\n\033[1;34m==> %s\033[0m\n" "$*"; }
warn() { printf "\033[1;33m[!] %s\033[0m\n" "$*"; }
die()  { printf "\033[1;31m[x] %s\033[0m\n" "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "请用 root 执行：sudo bash deploy/bootstrap.sh"

# ---------- 0. 基础环境 ----------
blue "安装基础工具"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq curl ca-certificates gnupg git openssl >/dev/null

blue "设置时区 Asia/Shanghai"
timedatectl set-timezone Asia/Shanghai 2>/dev/null || true

# ---------- 0.5 swap ----------
# 4G 机器在「构建镜像 + MySQL 初始化」同时进行时容易顶到内存上限，
# 加 2G swap 兜底，避免 OOM kill 让服务莫名其妙退出
if swapon --show 2>/dev/null | grep -q .; then
  blue "swap 已存在，跳过"
else
  blue "创建 2G swap"
  fallocate -l 2G /swapfile 2>/dev/null || dd if=/dev/zero of=/swapfile bs=1M count=2048 status=none
  chmod 600 /swapfile
  mkswap /swapfile >/dev/null
  swapon /swapfile
  grep -q '/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

# ---------- 1. Docker ----------
# 国内直连 get.docker.com 常被 reset，优先走腾讯云自己的 docker-ce 镜像源
if ! command -v docker >/dev/null 2>&1; then
  blue "安装 Docker（腾讯云镜像源）"
  install -m 0755 -d /etc/apt/keyrings
  CODENAME="$(. /etc/os-release && echo "${VERSION_CODENAME:-jammy}")"
  if curl -fsSL --max-time 25 https://mirrors.cloud.tencent.com/docker-ce/linux/ubuntu/gpg \
       | gpg --dearmor -o /etc/apt/keyrings/docker.gpg 2>/dev/null; then
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://mirrors.cloud.tencent.com/docker-ce/linux/ubuntu $CODENAME stable" \
      > /etc/apt/sources.list.d/docker.list
    apt-get update -qq
    apt-get install -y -qq \
      docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin >/dev/null \
      || warn "镜像源安装未完成，继续尝试官方脚本"
  else
    warn "腾讯云镜像源不可用"
  fi
  if ! command -v docker >/dev/null 2>&1; then
    warn "回退到官方脚本 get.docker.com"
    curl -fsSL --max-time 60 https://get.docker.com | sh || die "Docker 安装失败：网络不通，稍后重试本脚本"
  fi
else
  blue "Docker 已安装，跳过"
fi
systemctl enable docker >/dev/null 2>&1 || true
systemctl start docker

if ! docker compose version >/dev/null 2>&1; then
  blue "补装 docker compose 插件"
  apt-get install -y -qq docker-compose-plugin >/dev/null || warn "compose 插件安装失败"
fi

# 镜像加速：不配这个，拉 mysql:8.0 / python:3.11-slim 会非常慢甚至超时
if [ ! -f /etc/docker/daemon.json ]; then
  blue "配置 Docker 镜像加速（腾讯云内网）"
  mkdir -p /etc/docker
  cat > /etc/docker/daemon.json <<'EOF'
{
  "registry-mirrors": ["https://mirror.ccs.tencentyun.com"],
  "log-driver": "json-file",
  "log-opts": { "max-size": "20m", "max-file": "3" }
}
EOF
  systemctl restart docker
  sleep 3
fi

# ---------- 2. .env ----------
if [ -f .env ]; then
  blue ".env 已存在，保留原值（如需重置请先备份后删除）"
else
  blue "生成 .env（密码随机，无需手填）"
  cat > .env <<EOF
# 由 deploy/bootstrap.sh 自动生成于 $(date '+%F %T')
SESSION_SECRET=$(openssl rand -hex 32)
MYSQL_ROOT_PASSWORD=$(openssl rand -hex 16)
MYSQL_PASSWORD=$(openssl rand -hex 16)

# 试用期：免登录演示。正式启用企微登录后改为 false
DEMO_MODE=true
DEMO_READONLY=false

# 端口绑定：0.0.0.0 = 允许外部用 IP 直连（临时预览）；127.0.0.1 = 只给 Caddy
BIND_ADDR=0.0.0.0
APP_PORT=8000

WECOM_CORP_ID=
WECOM_AGENT_ID=
WECOM_SECRET=
WECOM_ALLOWED_USERIDS=
WECOM_BASE_URL=${DOMAIN:+https://$DOMAIN}${DOMAIN:-http://localhost:8000}

COS_SECRET_ID=
COS_SECRET_KEY=
COS_BUCKET=
COS_REGION=ap-guangzhou
EOF
  chmod 600 .env
fi

# ---------- 3. 端口暴露策略 ----------
# 一律通过 .env 的 BIND_ADDR 控制，不再生成 docker-compose.override.yml。
# 原因：compose 的 override 对 ports 是「追加」不是「替换」，会变成同一端口
# 绑两次，直接报 failed to bind host port ... address already in use。
rm -f docker-compose.override.yml
if [ -z "$DOMAIN" ]; then
  blue "无域名模式：8000 绑到 0.0.0.0，可直接用 IP:8000 预览"
  if grep -q '^BIND_ADDR=' .env; then
    sed -i 's/^BIND_ADDR=.*/BIND_ADDR=0.0.0.0/' .env
  else
    echo 'BIND_ADDR=0.0.0.0' >> .env
  fi
else
  blue "域名模式：8000 只绑 127.0.0.1，外部统一走 Caddy 的 443"
  if grep -q '^BIND_ADDR=' .env; then
    sed -i 's/^BIND_ADDR=.*/BIND_ADDR=127.0.0.1/' .env
  else
    echo 'BIND_ADDR=127.0.0.1' >> .env
  fi
fi
grep -q '^APP_PORT=' .env || echo 'APP_PORT=8000' >> .env

# ---------- 4. 构建并启动 ----------
blue "构建并启动（首次约 3-5 分钟，会看到 pip 安装日志）"
docker compose up -d --build

blue "等待服务就绪"
ok=0
for i in $(seq 1 90); do
  if curl -fsS -o /dev/null http://127.0.0.1:8000/ 2>/dev/null; then ok=1; break; fi
  sleep 2
done
[ "$ok" -eq 1 ] || {
  docker compose ps
  docker compose logs --tail=60 app
  die "服务 180 秒内没起来，日志见上（常见原因：数据库没初始化完，或 requirements 缺包）"
}

blue "服务已就绪，本机自检通过"
curl -fsS http://127.0.0.1:8000/api/tenant >/dev/null 2>&1 && echo "  /api/tenant  OK" || warn "/api/tenant 返回异常（不影响页面打开）"

# ---------- 4.5 演示数据（仅 DEMO_MODE=true 时）----------
# 优先合成种子（3 销售 / 10 客户 / 12 商机 / 本周计划+记录）；旧 seed_demo 兜底。
# 两个脚本都自带保护：库里有真实数据时不覆盖。
if grep -q '^DEMO_MODE=true' .env; then
  blue "演示模式：确保演示数据存在"
  docker compose exec -T app python scripts/seed_demo_synth.py --reset 2>&1 | tail -12 \
    || docker compose exec -T app python -m scripts.seed_demo 2>&1 | tail -12 \
    || warn "演示数据生成失败，页面会是空看板"
fi

# ---------- 5. 域名 + HTTPS（可选）----------
if [ -n "$DOMAIN" ]; then
  blue "安装 Caddy 并配置 $DOMAIN"
  if ! command -v caddy >/dev/null 2>&1; then
    curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' \
      | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
    curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' \
      > /etc/apt/sources.list.d/caddy-stable.list
    apt-get update -qq
    apt-get install -y -qq caddy >/dev/null
  fi

  mkdir -p /etc/caddy
  cat > /etc/caddy/Caddyfile <<EOF
{
	email admin@${DOMAIN}
}

${DOMAIN} {
	encode zstd gzip
	reverse_proxy 127.0.0.1:8000
	request_body {
		max_size 50MB
	}
	header {
		Strict-Transport-Security "max-age=31536000; includeSubDomains"
		X-Content-Type-Options nosniff
		Referrer-Policy strict-origin-when-cross-origin
		-Server
	}
	log {
		output file /var/log/caddy/access.log {
			roll_size 20mb
			roll_keep 5
		}
	}
}
EOF
  systemctl enable caddy >/dev/null 2>&1 || true
  systemctl restart caddy
  sleep 3
  systemctl is-active --quiet caddy || die "Caddy 启动失败：journalctl -u caddy -n 40"
  blue "HTTPS 访问：https://$DOMAIN"
  warn "证书签发依赖两件事：域名 A 记录已指向本机 IP；80/443 已在腾讯云控制台防火墙放行。"
fi

# ---------- 6. 每日备份 ----------
blue "安装每日备份（凌晨 3:17，保留 14 天）"
if [ -f deploy/backup.sh ]; then
  chmod +x deploy/backup.sh
  CRON_LINE="17 3 * * * cd $REPO_DIR && REPO_DIR=$REPO_DIR /bin/bash $REPO_DIR/deploy/backup.sh >> /var/log/etia-backup.log 2>&1"
  ( crontab -l 2>/dev/null | grep -v 'deploy/backup.sh' ; echo "$CRON_LINE" ) | crontab -
  echo "  crontab 已写入"
else
  warn "deploy/backup.sh 不存在，跳过备份配置"
fi

# ---------- 7. 收尾信息 ----------
# 把仓库归属还给登录用户，之后 git pull 不用 sudo；同时加入 docker 组，
# 日常 docker compose 命令也不用手动提权（当前会话需重新登录或 newgrp 才生效）
OWNER="${SUDO_USER:-root}"
if [ "$OWNER" != "root" ]; then
  chown -R "$OWNER":"$OWNER" "$REPO_DIR" 2>/dev/null || true
  usermod -aG docker "$OWNER" 2>/dev/null || true
  blue "仓库归属已移交给 $OWNER，并加入 docker 组（重新登录 SSH 后生效）"
fi

IP="$(curl -fsS --max-time 5 https://api.ipify.org 2>/dev/null || hostname -I | awk '{print $1}')"
blue "完成"
if [ -z "$DOMAIN" ]; then
  echo "  访问地址：http://$IP:8000"
  warn "如果打不开，去腾讯云控制台 → 防火墙 → 放行 8000 端口（这一步脚本改不了）"
  echo
  echo "  这是临时预览模式，没有 HTTPS，别发给同事当正式入口。"
  echo "  拿到域名后重新执行：sudo bash deploy/bootstrap.sh crm.你的域名"
else
  echo "  访问地址：https://$DOMAIN"
fi
echo
echo "  查看日志：cd $REPO_DIR && docker compose logs -f app"
echo "  重启服务：cd $REPO_DIR && docker compose restart app"
echo "  更新代码：cd $REPO_DIR && git pull && docker compose up -d --build"
echo
echo "  数据库密码等配置在 $REPO_DIR/.env（权限 600，勿外传）"
