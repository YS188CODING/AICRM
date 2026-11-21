#!/usr/bin/env bash
# 推送到 CNB。
#
# 令牌只从环境变量读：不写进 .git/config，不落盘，推完即失效（可随时吊销）。
# 用法：
#   export CNB_TOKEN=你的访问令牌
#   ./scripts/push_to_cnb.sh
#
# 令牌在 CNB「个人设置 → 访问令牌」生成。私有仓库必须勾选「代码仓库（读写）」，
# 否则只有只读权限，推送会被拒。
set -euo pipefail

: "${CNB_TOKEN:?请先 export CNB_TOKEN=<访问令牌>，再运行本脚本}"

REPO="${CNB_REPO:-cnb.cool/aietia/306090.git}"
REPO="${REPO#https://}"
REPO="${REPO#http://}"

BRANCH="$(git rev-parse --abbrev-ref HEAD)"
echo "推送分支 ${BRANCH} 与全部标签 → ${REPO}"

# 用户名固定为 cnb（CNB 的约定），密码是访问令牌
git push "https://cnb:${CNB_TOKEN}@${REPO}" "${BRANCH}" --tags

echo "完成。建议现在去 CNB 吊销这个令牌，或确认它只对当前仓库有写权限。"
