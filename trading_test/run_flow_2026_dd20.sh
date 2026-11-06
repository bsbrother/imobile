#!/usr/bin/env bash
# A/B: the failed-momentum gate (FLOW_MAX_DD20) on top of the size4 winner.
#
#   arm 1  size4 + DD20<=5%            -> _dd20_5
#   arm 2  size4 + DD20<=5% + bear gate -> _dd20_5_bear
#
# Sequential: every engine.py run wipes shared/db/test_imobile.db.
set -u
cd /home/kasm-user/apps/imobile || exit 1
export PYTHONUNBUFFERED=1
unset PYTHONPATH
unset FLOW_MAX_DD20 FLOW_SKIP_REGIMES FLOW_SIZE_SLOTS
START=${START:-20260101}
END=${END:-20261031}
LOG=logs/run_flow_dd20.log
mkdir -p logs

run_arm () {
  local tag="$1"; shift
  local out="backtest/results/${START}_${END}_ts_7AZ_96MA_flow_review_${tag}"
  if pgrep -f "[e]ngine\.py" >/dev/null; then
    echo "[$(date -u +%H:%M:%S)] another engine is running — abort" | tee -a "$LOG"
    return 1
  fi
  echo "[$(date -u +%H:%M:%S)] start ${tag}: $*" | tee -a "$LOG"
  rm -rf "$out"
  env PYTHONPATH= "$@" .venv/bin/python backtest/engine.py "$START" "$END" \
      ts_7AZ_96MA_flow_review_size4 --no-search --no-ai >> "$LOG" 2>&1
  local rc=$?
  local n
  n=$(ls "$out"/report_orders_*.md 2>/dev/null | wc -l)
  echo "[$(date -u +%H:%M:%S)] ${tag}: rc=$rc reports=$n -> $out" | tee -a "$LOG"
  [ "$rc" = 0 ] && [ "$n" -ge 150 ]
}

run_arm dd20_5 FLOW_MAX_DD20=5
run_arm dd20_5_bear FLOW_MAX_DD20=5 FLOW_SKIP_REGIMES=bear
echo "[$(date -u +%H:%M:%S)] done" | tee -a "$LOG"
