#!/usr/bin/env bash
# ETIA CRM · 给 306090.etia-tech.com 装 SSL（nginx 终止 TLS，反代到本机 8000）
#
# 用法（证书先传到服务器 /tmp）：
#   sudo bash deploy/https-306090.sh /tmp/306090.etia-tech.com_bundle.crt /tmp/306090.etia-tech.com.key
#
# 做四件事：
#   1. 校验证书域名、私钥是否配对（不配对就停，不写半个配置）
#   2. 装 nginx（没有才装），证书落到 /etc/nginx/ssl，权限 600
#   3. 写站点配置：80 跳 443，443 反代 127.0.0.1:8000
#   4. nginx -t → reload → 本机 curl 验证 https 与跳转
set -euo pipefail

DOMAIN="${DOMAIN:-306090.etia-tech.com}"
CRT="${1:-}"
KEY="${2:-}"
UPSTREAM="${UPSTREAM:-127.0.0.1:8000}"

die() { echo "✗ $*" >&2; exit 1; }
ok()  { echo "✓ $*"; }

[[ $EUID -eq 0 ]] || die "请用 sudo 跑：sudo bash $0 <crt> <key>"
[[ -f "$CRT" ]] || die "证书文件不存在：$CRT（先把下载的 crt 传到 /tmp）"
[[ -f "$KEY" ]] || die "私钥文件不存在：$KEY"

# 1. 证书体检
openssl x509 -in "$CRT" -noout -subject -enddate >/dev/null 2>&1 || die "crt 不是 PEM 证书（腾讯云下载的 bundle.crt 才是）"
SAN=$(openssl x509 -in "$CRT" -noout -ext subjectAltName 2>/dev/null | tr -d ' ' || true)
echo "$SAN" | grep -q "$DOMAIN" || die "证书里没有 $DOMAIN（SAN=$SAN），域名对不上"
CRT_PUB=$(openssl x509 -in "$CRT" -noout -pubkey | openssl sha256)
KEY_PUB=$(openssl pkey -in "$KEY" -pubout 2>/dev/null | openssl sha256) || die "私钥读不出来（是否误传了 .pfx 或密码保护的 key）"
[[ "$CRT_PUB" == "$KEY_PUB" ]] || die "证书与私钥不配对"
ok "证书域名、有效期、私钥配对 通过（$(openssl x509 -in "$CRT" -noout -enddate | cut -d= -f2) 到期）"

# 2. 端口与 nginx
ss -ltn | grep -q ':443 ' && die "443 已被占用（看 ss -ltnp | grep :443），别硬抢"
command -v nginx >/dev/null || { apt-get update -y && DEBIAN_FRONTEND=noninteractive apt-get install -y nginx; }
install -d -m 700 /etc/nginx/ssl
install -m 600 "$CRT" "/etc/nginx/ssl/$DOMAIN.crt"
install -m 600 "$KEY" "/etc/nginx/ssl/$DOMAIN.key"
ok "nginx 就绪，证书已放到 /etc/nginx/ssl/$DOMAIN.{crt,key}"

# 3. 站点配置
cat > "/etc/nginx/sites-available/$DOMAIN.conf" <<EOF
server {
    listen 80;
    listen [::]:80;
    server_name $DOMAIN;
    return 301 https://\$host\$request_uri;
}

server {
    listen 443 ssl http2;
    listen [::]:443 ssl http2;
    server_name $DOMAIN;

    ssl_certificate     /etc/nginx/ssl/$DOMAIN.crt;
    ssl_certificate_key /etc/nginx/ssl/$DOMAIN.key;
    ssl_protocols       TLSv1.2 TLSv1.3;
    ssl_session_cache   shared:SSL:10m;
    ssl_session_timeout 10m;

    add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;
    add_header X-Content-Type-Options nosniff always;
    add_header Referrer-Policy same-origin always;
    server_tokens off;

    client_max_body_size 50m;
    gzip on;
    gzip_types text/plain text/css application/json application/javascript text/xml application/xml image/svg+xml;

    # 企微可信域名校验文件：把 WW_verify_xxx.txt 丢进 /opt/etia-crm/verify/ 即可在域名根路径访问
    location ~ ^/WW_verify_[A-Za-z0-9]+\.txt\$ {
        root /opt/etia-crm/verify;
        default_type text/plain;
        try_files \$uri =404;
    }

    location / {
        proxy_pass http://$UPSTREAM;
        # 企微/微信内置浏览器会把页面缓存住，改了代码看不到新版；边缘也强制 no-store
        add_header Cache-Control "no-store, no-cache, must-revalidate, max-age=0" always;
        add_header Pragma "no-cache" always;
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_read_timeout 120s;
    }
}
EOF
mkdir -p /opt/etia-crm/verify
# 注意：sites-enabled 里可能是「实体文件」而不是软链，先删再链，否则改动不生效
rm -f "/etc/nginx/sites-enabled/$DOMAIN.conf"
ln -s "/etc/nginx/sites-available/$DOMAIN.conf" "/etc/nginx/sites-enabled/$DOMAIN.conf"
rm -f /etc/nginx/sites-enabled/default
ok "站点配置已写入（80→443 跳转 + 443 反代 $UPSTREAM）"

# 4. 校验 + 生效 + 自测
nginx -t || die "nginx 配置检查失败，去看上面的报错（证书链不完整最常见：要用 bundle/fullchain，不是只有叶子证书）"
systemctl enable --now nginx >/dev/null 2>&1 || true
systemctl reload nginx
ok "nginx 已 reload"

sleep 1
CODE=$(curl -sk -o /dev/null -w '%{http_code}' "https://127.0.0.1/" -H "Host: $DOMAIN" || true)
[[ "$CODE" == "200" ]] || die "本机 https 探活返回 $CODE（8000 上的 etia-crm 起了吗：systemctl status etia-crm）"
ok "本机 https://$DOMAIN/ → 200"
curl -sk -o /dev/null -w '80 跳转：%{http_code} → %{redirect_url}\n' "http://127.0.0.1/" -H "Host: $DOMAIN" || true

cat <<TXT

下一步（缺一不可）：
  1) 腾讯云控制台 → 轻量应用服务器 → 防火墙：放行 TCP 80、443
  2) 外部访问验证：curl -I https://$DOMAIN/   应返回 200
  3) 企微后台 → 应用 → 工作台应用主页：https://$DOMAIN/
     网页授权及 JS-SDK 可信域名：$DOMAIN（需下载校验文件放到站点根，且域名须已备案）
  4) 服务器 /opt/etia-crm/.env 加一行：WECOM_BASE_URL=https://$DOMAIN
     然后 sudo systemctl restart etia-crm
  5) 证书到期前 30 天换证：把新 crt/key 覆盖 /etc/nginx/ssl/$DOMAIN.{crt,key}，nginx -t && systemctl reload nginx
TXT
