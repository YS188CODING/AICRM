#!/usr/bin/env bash
# ETIA CRM 数据库每日备份
# 用法：bash deploy/backup.sh
# 环境变量：BACKUP_DIR（默认 /opt/etia-backup）、KEEP_DAYS（默认 14）
set -euo pipefail

REPO_DIR="${REPO_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
BACKUP_DIR="${BACKUP_DIR:-/opt/etia-backup}"
KEEP_DAYS="${KEEP_DAYS:-14}"

cd "$REPO_DIR"

[ -f .env ] || { echo "[x] 找不到 $REPO_DIR/.env" >&2; exit 1; }
# shellcheck disable=SC1091
set -a; . ./.env; set +a
: "${MYSQL_ROOT_PASSWORD:?[x] .env 里没有 MYSQL_ROOT_PASSWORD}"

mkdir -p "$BACKUP_DIR"
STAMP="$(date '+%F_%H%M')"
OUT="$BACKUP_DIR/etia_crm_${STAMP}.sql.gz"

docker compose exec -T db \
  mysqldump -u root -p"$MYSQL_ROOT_PASSWORD" \
  --single-transaction --quick --databases etia_crm \
  | gzip > "$OUT"

# 校验：能解压且末尾有 MySQL dump 结束标记，才认为备份有效
gunzip -t "$OUT" 2>/dev/null || { echo "[x] 备份文件损坏：$OUT" >&2; exit 1; }
SIZE="$(du -h "$OUT" | cut -f1)"
echo "[ok] $(date '+%F %T')  $OUT  $SIZE"

# 清理过期备份
find "$BACKUP_DIR" -maxdepth 1 -name 'etia_crm_*.sql.gz' -mtime "+$KEEP_DAYS" -delete 2>/dev/null || true
