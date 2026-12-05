#!/usr/bin/env bash
# Keep ONE best-return run per window and prune everything else.
#
# windows: 2024, 2025, 2026 and 2024_2026 (the continuous 33-month run).
# Targets: backtest/results/ (the raw runs) and backtest/results_backups/ (one run per
# window, per that directory's README convention).
#
# Deletion is preceded by a tar.gz of every directory removed, so nothing is lost:
#   $ARCHIVE/results_pruned_<stamp>.tar.gz
# Usage: bash trading_test/prune_results.sh [--dry-run]
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1

DRY=0
[ "${1:-}" = "--dry-run" ] && DRY=1

KEEP=(
  20240101_20241231_ts_turning_point          # 2024 best: +18.16%
  20250101_20251231_ts_turning_point_conc2    # 2025 best: +37.99%
  20260101_20260930_ts_7AZ_96MA_flow_review   # 2026 best: +67.14%
  20240101_20260930_ts_turning_point          # 2024_2026 continuous
)
# not a run directory: the engine's own daily scratch area
NEVER=(daily)

STAMP=$(date +%Y%m%d_%H%M%S)
# Durable location, following the house convention (backtest/_results_backups_archive/).
# Not /tmp or the agent scratch dir: those get reaped after a day.
ARCHIVE="$PWD/backtest/_results_pruned_$STAMP"
mkdir -p "$ARCHIVE/results" "$ARCHIVE/results_backups"

is_kept() {
    local name=$1 x
    for x in "${KEEP[@]}";    do [ "$name" = "$x" ] && return 0; done
    for x in "${NEVER[@]}";   do [ "$name" = "$x" ] && return 0; done
    return 1
}

echo "== pruning backtest/results/ (archive: $ARCHIVE)"
removed=0
for d in backtest/results/*/; do
    name=$(basename "$d")
    is_kept "$name" && { echo "   keep   $name"; continue; }
    echo "   remove $name"
    removed=$((removed+1))
    [ "$DRY" = 1 ] && continue
    mv "$d" "$ARCHIVE/results/$name"
done

if [ "$DRY" = 0 ] && [ "$removed" -gt 0 ]; then
    tar czf "$ARCHIVE/results_pruned.tar.gz" -C "$ARCHIVE" results
    rm -rf "$ARCHIVE/results"
fi

echo "== refreshing backtest/results_backups/ with the kept runs"
for name in "${KEEP[@]}"; do
    [ -d "backtest/results/$name" ] || { echo "   !! missing $name"; continue; }
    [ "$DRY" = 1 ] && { echo "   would copy $name"; continue; }
    rm -rf "backtest/results_backups/$name"
    cp -a "backtest/results/$name" "backtest/results_backups/$name"
    echo "   copied $name"
done

echo "== pruning backtest/results_backups/ (keeps the four runs, the report and README)"
for d in backtest/results_backups/*/; do
    name=$(basename "$d")
    keep_backup=0
    for x in "${KEEP[@]}"; do [ "$name" = "$x" ] && keep_backup=1; done
    [ "$keep_backup" = 1 ] && { echo "   keep   $name"; continue; }
    echo "   remove $name"
    [ "$DRY" = 1 ] && continue
    mv "$d" "$ARCHIVE/results_backups/$name"
done
if [ "$DRY" = 0 ]; then
    # stray files that are neither the report nor the README
    for f in backtest/results_backups/*; do
        [ -f "$f" ] || continue
        case "$(basename "$f")" in
            report-2024-2026.md|README.txt) echo "   keep   $(basename "$f")" ;;
            *) echo "   remove $(basename "$f")"; mv "$f" "$ARCHIVE/results_backups/" ;;
        esac
    done
    if [ -d "$ARCHIVE/results_backups" ] && [ -n "$(ls -A "$ARCHIVE/results_backups")" ]; then
        tar czf "$ARCHIVE/results_backups_pruned.tar.gz" -C "$ARCHIVE" results_backups
        rm -rf "$ARCHIVE/results_backups"
    fi
    rmdir "$ARCHIVE" 2>/dev/null || true
fi

echo "== remaining in backtest/results/:"
ls -d backtest/results/*/ | sed 's|.*/results/||;s|/$||'
echo "== remaining in backtest/results_backups/:"
ls backtest/results_backups/ | sed 's|^|   |'
