#!/usr/bin/env bash
# 306090 演示版「轻量直跑」部署：不用 Docker、不用 MySQL，sqlite + systemd + 8000 端口
# 目的：明天能上线。Docker/MySQL 版留在 deploy/bootstrap.sh，等演示过了再切。
#
# 用法（在服务器上，仓库根目录）：
#   sudo bash deploy/demo-lite.sh
#
# 前置：仓库已经 clone 到 /opt/etia-crm（或任意目录，脚本用自身位置定位）
# 结果：http://<服务器公网IP>:8000 打开即演示版（DEMO_MODE 免登录 + 合成种子）
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_USER="${APP_USER:-ubuntu}"
PORT="${PORT:-8000}"
SERVICE="etia-crm"
# 国内服务器默认走清华镜像，装依赖快且稳；外网环境可 PIP_INDEX_URL= 置空
PIP_INDEX_URL_DEFAULT="${PIP_INDEX_URL_DEFAULT:-https://pypi.tuna.tsinghua.edu.cn/simple}"

blue(){ printf "\n\033[1;34m==> %s\033[0m\n" "$*"; }
ok(){   printf "    \033[1;32m%s\033[0m\n" "$*"; }
warn(){ printf "    \033[1;33m%s\033[0m\n" "$*"; }
die(){  printf "\033[1;31m[x] %s\033[0m\n" "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "请用 sudo 执行：sudo bash deploy/demo-lite.sh"
cd "$REPO_DIR"

blue "0/7 环境检查"
# 退役页面清场：解包不会删旧文件，这两个页面已从版本库删除，
# 但老目录里如果还躺着，访问到就是旧界面，必须就地清掉。
for f in app/web/static/index.html app/web/static/project.html; do
  if [ -f "$f" ]; then rm -f "$f" && warn "移除退役页面 $f"; fi
done
command -v python3 >/dev/null || die "缺 python3"
python3 -c 'import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)' || die "python3 需要 3.10+（Ubuntu 22.04 自带 3.10 够用）"
ok "python3 $(python3 -V 2>&1 | awk '{print $2}')"
HAS_SYSTEMD=1
[ "$(ps -p 1 -o comm= 2>/dev/null || true)" = "systemd" ] || HAS_SYSTEMD=0
[ "$HAS_SYSTEMD" = "1" ] && ok "systemd 可用" || warn "当前环境没有 systemd（容器/演练用），第 5 步改用 nohup 起服务"

blue "1/7 安装系统依赖"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3-venv python3-pip git curl >/dev/null
timedatectl set-timezone Asia/Shanghai 2>/dev/null || true
ok "依赖就绪，时区 Asia/Shanghai"

blue "2/7 写 .env"
if [ ! -f .env ]; then
  SECRET="$(python3 -c 'import secrets;print(secrets.token_hex(32))')"
  cat > .env <<EOF
# 演示版（sqlite + 免登录），演示通过后改 DEMO_MODE=false 接企微
SESSION_SECRET=$SECRET
DATABASE_URL=sqlite:///$REPO_DIR/etia_crm.db
DEMO_MODE=true
DEMO_READONLY=false
UPLOAD_DIR=$REPO_DIR/data/uploads
COS_BUCKET=306090-1303055923
COS_REGION=ap-shanghai
WECOM_BASE_URL=http://$PORT
EOF
  ok "已生成 .env（SESSION_SECRET 随机）"
else
  # 已存在则只保证这两项，别覆盖用户填过的企微/COS 值
  grep -q '^DEMO_MODE=' .env && sed -i 's/^DEMO_MODE=.*/DEMO_MODE=true/' .env || echo 'DEMO_MODE=true' >> .env
  grep -q '^DATABASE_URL=' .env && sed -i "s#^DATABASE_URL=.*#DATABASE_URL=sqlite:///$REPO_DIR/etia_crm.db#" .env || echo "DATABASE_URL=sqlite:///$REPO_DIR/etia_crm.db" >> .env
  ok ".env 已存在，只校正 DEMO_MODE 与 DATABASE_URL"
fi
chmod 600 .env
chown "$APP_USER":"$APP_USER" .env 2>/dev/null || true

blue "3/7 建虚拟环境并装依赖"
[ -d .venv ] || python3 -m venv .venv
if [ -n "${PIP_INDEX_URL_DEFAULT}" ]; then
  .venv/bin/pip install -q --upgrade pip -i "$PIP_INDEX_URL_DEFAULT"
  .venv/bin/pip install -q -r requirements.txt -i "$PIP_INDEX_URL_DEFAULT"
else
  .venv/bin/pip install -q --upgrade pip
  .venv/bin/pip install -q -r requirements.txt
fi
ok "依赖安装完成"

blue "4/7 初始化库 + 灌演示数据"
set -a; . ./.env; set +a
.venv/bin/python scripts/seed_demo_synth.py --reset 2>&1 | tail -5
ok "演示数据就绪"

blue "5/7 起服务"
# 数据与上传目录归运行用户，避免 sqlite 写不进去
mkdir -p "$REPO_DIR/data/uploads" /var/log
chown -R "$APP_USER":"$APP_USER" "$REPO_DIR" "$REPO_DIR/data" 2>/dev/null || true
if [ "$HAS_SYSTEMD" = "1" ]; then
cat > /etc/systemd/system/$SERVICE.service <<EOF
[Unit]
Description=ETIA CRM 306090 (demo)
After=network.target

[Service]
Type=simple
User=$APP_USER
WorkingDirectory=$REPO_DIR
EnvironmentFile=$REPO_DIR/.env
ExecStart=$REPO_DIR/.venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port $PORT
Restart=always
RestartSec=3
StandardOutput=append:/var/log/etia-crm.log
StandardError=append:/var/log/etia-crm.log

[Install]
WantedBy=multi-user.target
EOF
  touch /var/log/etia-crm.log && chown "$APP_USER":"$APP_USER" /var/log/etia-crm.log
  systemctl daemon-reload
  systemctl enable --now $SERVICE >/dev/null
  ok "服务已启动并开机自启（systemd: $SERVICE）"
else
  # 无 systemd 的演练/容器环境：nohup 兜底，日志同样写 /var/log/etia-crm.log
  touch /var/log/etia-crm.log && chown "$APP_USER":"$APP_USER" /var/log/etia-crm.log
  pkill -f "uvicorn app.main:app --host 0.0.0.0 --port $PORT" 2>/dev/null || true
  su "$APP_USER" -s /bin/bash -c "cd '$REPO_DIR' && set -a && . ./.env && set +a && nohup .venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port $PORT >> /var/log/etia-crm.log 2>&1 &"
  ok "服务已用 nohup 启动（无 systemd 环境）"
fi

blue "6/7 健康检查"
CODE=""
for i in $(seq 1 25); do
  CODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 http://127.0.0.1:$PORT/api/dashboard/summary || true)"
  [ "$CODE" = "200" ] && break
  sleep 2
done
if [ "$CODE" != "200" ]; then
  echo "[x] 健康检查失败（HTTP $CODE），最近日志：" >&2
  tail -30 /var/log/etia-crm.log >&2
  exit 1
fi
ok "HTTP 200  /api/dashboard/summary"

blue "7/7 就绪"
IP="$(curl -s --max-time 5 ifconfig.me || true)"
echo
echo "    演示地址：http://${IP:-<服务器公网IP>}:$PORT"
echo "    看板    ：http://${IP:-<服务器公网IP>}:$PORT/"
echo "    客户    ：http://${IP:-<服务器公网IP>}:$PORT/accounts"
echo "    拜访    ：http://${IP:-<服务器公网IP>}:$PORT/visits"
echo
echo "    端口 $PORT 需要在腾讯云控制台「防火墙」放行；若打不开先查这一步。"
echo "    更新代码后重启：sudo systemctl restart $SERVICE"
echo "    看日志：tail -f /var/log/etia-crm.log"
