#!/usr/bin/env bash
# 2024 hold-out for ts_switch_by_regime.
#
# WHY: it is the best measured configuration on 2025-26 (+79.8% / -11.3% DD, vs flow
# +40.9%/-28.4% and turning 2-slot +47.5%/-13.3%), and it has never been run on 2024 —
# the one window none of these rules were fitted on. Its bear delegate is ts_ao_er, so
# 2024's 65 bear sessions are exactly the case it claims to handle.
#
# It waits for any in-flight engine first: every engine run wipes shared/db/test_imobile.db.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
LOG=logs/regime_switch_2024.log
START=20240101
END=20241231
OUT=backtest/results/${START}_${END}_ts_switch_by_regime

if [ -z "${DETACHED:-}" ]; then
    export DETACHED=1
    mkdir -p logs
    exec setsid "$0" "$@" >> "$LOG" 2>&1 < /dev/null
fi

echo "== $(date '+%F %T') regime-switch 2024 waiting for the ledger"
for _ in $(seq 1 240); do
    pgrep -f "[b]acktest/engine.py" >/dev/null || break
    sleep 30
done
if pgrep -f "[b]acktest/engine.py" >/dev/null; then
    echo "== $(date '+%F %T') still busy after 2h — abort"
    exit 1
fi

[ -d "$OUT" ] && mv "$OUT" "${OUT}_prev_$(date +%Y%m%d_%H%M%S)"
echo "== $(date '+%F %T') regime-switch 2024 start"
PYTHONPATH= REPORT_DIR=backtest/results \
    .venv/bin/python backtest/engine.py "$START" "$END" ts_switch_by_regime \
    --no-search --no-ai >> "$RUNLOG" 2>&1
echo "== $(date '+%F %T') regime-switch 2024 rc=$? dir=$OUT"
grep -m1 'Total Return' "$OUT"/report_period_*.md 2>/dev/null
