#!/usr/bin/env bash
# 独立验收脚本（macOS / Linux）
#
# 目的：让**别人**在 60 秒内独立复现全部结论。
# 用法：
#   bash scripts/verify_all.sh
#   SKIP_STRESS=1 bash scripts/verify_all.sh

set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
export PYTHONIOENCODING=utf-8
export WCM_LOG_LEVEL=WARNING
PY="${WCM_PYTHON:-python3}"
FAILED=0

step() {
  local name="$1"; shift
  echo
  echo "== $name"
  if "$@"; then
    echo "   ok"
  else
    echo "   FAILED: $name" >&2
    FAILED=$((FAILED + 1))
  fi
}

step "1/7 pipeline（L1–L4 全链路）" "$PY" -m wcm.cli pipeline
step "2/7 单元测试" "$PY" -m unittest discover -s tests
step "3/7 验收检查" "$PY" -m wcm.cli verify
step "4/7 分类器校准" "$PY" -m wcm.cli calibrate --labels data/labels.jsonl --output docs/CALIBRATION.md
if [ "${SKIP_STRESS:-0}" = "1" ]; then
  echo
  echo "== 5/7 降级与压测  [skipped]"
else
  step "5/7 降级与压测" "$PY" -m wcm.cli stress
fi
step "6/7 脱敏往返" bash -c "$PY -m wcm.cli redact --out-dir data/redacted >/dev/null && \
  WCM_STUDENTS=data/redacted/students.json WCM_TEACHERS=data/redacted/teachers.json \
  $PY -m wcm.cli pipeline --messages data/redacted/messages.jsonl >/dev/null"
step "7/7 Skill manifest 校验" "$PY" -m wcm.cli skills

echo
if [ "$FAILED" -eq 0 ]; then
  echo "ALL CHECKS PASSED"
  echo "产物：data/out/ ｜ 验收：docs/VERIFICATION.md ｜ 压测：docs/STRESS.md ｜ 校准：docs/CALIBRATION.md"
else
  echo "$FAILED STEP(S) FAILED" >&2
  exit 1
fi
