#!/usr/bin/env bash
# ETIA CRM 一键更新：备份 → 拉取 → 重建 → 健康检查
# 用法：bash deploy/update.sh          # 常规更新
#       bash deploy/update.sh --seed   # 更新并把演示数据重置到干净状态
# 说明：代码只有一处真源（CNB 仓库），服务器不手改文件；改东西一律 push 后跑这个脚本。
set -euo pipefail

REPO_DIR="${REPO_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
HEALTH_URL="${HEALTH_URL:-http://127.0.0.1:8000/api/dashboard/summary?time=month}"
SEED=0
for a in "$@"; do
  case "$a" in
    --seed) SEED=1 ;;
    --no-backup) BACKUP=0 ;;
    *) echo "[x] 未知参数：$a（支持 --seed / --no-backup）" >&2; exit 2 ;;
  esac
done
BACKUP="${BACKUP:-1}"

cd "$REPO_DIR"
echo "== 1/5 当前版本"
BEFORE="$(git rev-parse --short HEAD)"
echo "   HEAD=$BEFORE  branch=$(git branch --show-current)"

if [ "$BACKUP" = "1" ]; then
  echo "== 2/5 备份数据库"
  bash deploy/backup.sh || { echo "[x] 备份失败，已中止（先修备份再更新）" >&2; exit 1; }
else
  echo "== 2/5 跳过备份（--no-backup）"
fi

echo "== 3/5 拉取代码"
git fetch --prune origin
BRANCH="$(git branch --show-current)"
git merge --ff-only "origin/$BRANCH"
AFTER="$(git rev-parse --short HEAD)"
if [ "$BEFORE" = "$AFTER" ]; then
  echo "   代码无变化（$AFTER），仍重建一次确保镜像与代码一致"
else
  echo "   $BEFORE → $AFTER"
  git --no-pager log --oneline "$BEFORE..$AFTER" | sed 's/^/   /'
fi

echo "== 4/5 重建并启动"
sudo docker compose up -d --build

echo "== 5/5 健康检查"
for i in $(seq 1 30); do
  CODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "$HEALTH_URL" || true)"
  [ "$CODE" = "200" ] && break
  sleep 2
done
if [ "$CODE" != "200" ]; then
  echo "[x] 健康检查失败（HTTP $CODE）。回滚：git reset --hard $BEFORE && sudo docker compose up -d --build" >&2
  sudo docker compose logs --tail=40 app >&2 || true
  exit 1
fi
echo "   HTTP 200  $HEALTH_URL"

if [ "$SEED" = "1" ]; then
  echo "== 附加：重置演示数据"
  docker compose exec -T app python scripts/seed_demo_synth.py --reset
fi

echo "[ok] $(date '+%F %T')  已更新到 $AFTER"
