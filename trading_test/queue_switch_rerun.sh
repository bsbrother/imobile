#!/usr/bin/env bash
# Re-measure both switch windows after the delegation fix (engine: export the arm's whole
# .env section + release it from the scoped-out list).
#
# Sequential on purpose: every engine run wipes shared/db/test_imobile.db.
# Order: 2024 hold-out first (the only window the rule never saw), then 2025-26.
set -uo pipefail
cd "$(dirname "$0")/.."

OLD_HOLDOUT=backtest/results/20240101_20241231_ts_switch_momentum
OLD_FLATTEN=backtest/results/20250101_20260930_ts_switch_momentum
STAMP=$(date +%Y%m%d_%H%M%S)
LOG=logs/rerun_switch_${STAMP}.log
mkdir -p logs
exec > >(tee -a "$LOG") 2>&1

echo "== $(date '+%F %T') re-measure after delegation fix (log $LOG)"

# Keep the pre-fix readings: they are the evidence that the bug mattered.
[ -d "$OLD_HOLDOUT" ] && [ ! -d "${OLD_HOLDOUT}_prefix" ] && \
    mv "$OLD_HOLDOUT" "${OLD_HOLDOUT}_prefix" && echo "== 2024 pre-fix run kept as _prefix"
[ -d "$OLD_FLATTEN" ] && [ ! -d "${OLD_FLATTEN}_prefix" ] && \
    mv "$OLD_FLATTEN" "${OLD_FLATTEN}_prefix" && echo "== 2025-26 pre-fix run kept as _prefix"

pgrep -af "[b]acktest/engine.py" && { echo "== engine already running — abort"; exit 1; }

echo "== $(date '+%F %T') hold-out 2024 start"
bash trading_test/run_switch.sh holdout
echo "== $(date '+%F %T') hold-out done; flatten 2025-26 start"
bash trading_test/run_switch.sh flatten
echo "== $(date '+%F %T') queue done"
