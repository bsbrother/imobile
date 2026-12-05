"""
iMobile Backtest Engine — A-Shares backtest with T+1 compliance.

Orchestrates: stock picking → smart orders → order execution → daily/period reports.

Usage:
  python backtest/engine.py <start_date> <end_date> [src] [user_id] [backtest_search] [backtest_ai]

  src     — Strategy: ts_7AZ (default), ts_7AZ_96MA, ts_daily,
            ts_longup, ts_hma, ts_96MA, ts_go, ts_ao_er
  resume  — Use as last positional arg to skip already-processed dates

Examples:
  python backtest/engine.py 20250101 20250331
  python backtest/engine.py 20250101 20250331 ts_7AZ
  python backtest/engine.py 20250101 20250331 ts_daily 1 false false
"""

import os
import sys
import json
import re
import argparse
import subprocess
import pandas as pd
from datetime import datetime
import time
import warnings
warnings.filterwarnings("ignore", message=".*Accessing the.*attribute on the instance is deprecated.*")
warnings.filterwarnings("ignore", message=".*model_computed_fields.*")
warnings.filterwarnings("ignore", message=".*model_fields.*")
warnings.filterwarnings("ignore", message=".*PydanticDeprecatedSince211.*")
from typing import Dict, List, Any, Optional
from loguru import logger
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backtest import data_provider
from backtest.utils.trading_calendar import calendar, convert_trade_date
from backtest.utils.logging_config import configure_logger
from backtest.utils.config import ConfigManager
from backtest.utils.util import convert_to_datetime
from backtest.utils.market_regime import detect_market_regime
from backtest.utils.limit_board import (
    board_band, board_state, buy_block_reason, sell_block_reason, fill_block_reason,
    board_guard_enabled, gap_exit_enabled, gap_exit_reason,
)
from backtest.utils.trailing_stop import calculate_trailing_stop
from backtest.utils.tp_sl import adaptive_tp_sl as _adaptive_tp_sl
from shared.db.db import DBTEST as DB

load_dotenv()

# ── Market regime memoization ────────────────────────────────────────────────
# detect_market_regime() fetches 120 days of SSE Composite OHLCV from Tushare
# on every call. Within a single backtest run, the same date is queried 2-3x
# (from pick_stocks_to_file + pick_orders_trading + strategy scripts).
# Memoizing per-date eliminates ~120 redundant API calls over a full run.
_REGIME_CACHE: dict = {}


def _detect_market_regime_cached(date: str) -> dict:
    """Memoized wrapper for detect_market_regime — results cached per date."""
    if date not in _REGIME_CACHE:
        _REGIME_CACHE[date] = detect_market_regime(date)
    return _REGIME_CACHE[date]


# ── Per-strategy execution defaults ─────────────────────────────────────────
# Two strategies only mean anything with honest fills, and they have to be runnable the same way
# every other strategy is:
#
#     python backtest/engine.py 20260101 20261031 ts_7AZ_96MA_flow_hold_trade
#
# That cannot be done from STRATEGY_PINS. Those are applied just before the session loop, while
# EXEC_REALISM is consumed a few lines below, at import time — by the time a strategy module or its
# pins exist, the commission and slippage constants have already been read. So the name is taken
# from argv here and the defaults are applied with `setdefault`: an explicit `env EXEC_REALISM=...`
# or `env BUY_SLIPPAGE_PCT=...` still wins, which keeps A/B arms possible.
_EXEC_DEFAULTS = {
    # +27.70 % / -21.42 % at 0.025 % commission + 0.50 %/side (vs 0.15 % shipped). The picks live in
    # names turning over ¥5-15M a day; a ¥150k ticket is 1-3 % of that tape, so 0.15 % is fiction.
    'ts_7AZ_96MA_flow_hold_trade': {
        'EXEC_REALISM': 'costs',
        'BUY_SLIPPAGE_PCT': '0.005',
        'SELL_SLIPPAGE_PCT': '0.005',
    },
    # The record arm: highest 2026 return (+110.60 %), shipped 0.15 %/side, fill at the open. Kept to
    # document the top of the fill assumption — read the note in .env before running it for real.
    'ts_7AZ_96MA_flow_hold_hold5_bear_c2': {
        'EXEC_REALISM': 'costs',
    },
    # The DEFAULT strategy. Its open-fill number (+104.85 % nominal, re-run 2026-11) is not realizable:
    # 46 % of buys print above the order's own limit and 0.15 %/side is fiction on a ¥5-15M tape.
    # EXEC_REALISM=costs (0.025 % + 0.15 %/side, open fills kept) is the +34.33 % / -19.93 % arm in
    # docs/strategies/execution-realism.md — the plain run is now honest by default. Override with
    # `env EXEC_REALISM= BUY_SLIPPAGE_PCT=0 SELL_SLIPPAGE_PCT=0` to recover the nominal book.
    'ts_7AZ_96MA_flow_review': {
        'EXEC_REALISM': 'costs',
    },
}
_STRATEGY_ARG = next((a for a in sys.argv[1:] if a in _EXEC_DEFAULTS), None)
if _STRATEGY_ARG:
    for _k, _v in _EXEC_DEFAULTS[_STRATEGY_ARG].items():
        os.environ.setdefault(_k, _v)

# 1. Load configures from .env, $BACKTEST_PATH/config.json, e.g. REPORT_PATH, initial cash, strategy parameters etc.
# --- EXEC_REALISM=1: model the fills a live account would actually get -------------
# Off by default so every measured baseline stays reproducible. When set, it flips the four
# assumptions that inflated the backtest: a fill at the open whatever the limit was, no slippage,
# a placeholder commission rate, and no penalty for being filled into a gap.
# `EXEC_REALISM=1`     limit-order fills (no chase) + real costs
# `EXEC_REALISM=costs` real costs only, keeping the shipped fill-at-open behaviour, so the two
#                      effects can be attributed separately
_EXEC_MODE = os.getenv("EXEC_REALISM", "").strip().lower()
if _EXEC_MODE in ("1", "true", "yes", "on", "costs", "cost-only"):
    if _EXEC_MODE != "costs" and _EXEC_MODE != "cost-only":
        os.environ["BUY_OPEN_PRICE"] = "0"  # .env ships "true"; realism wins over it
    os.environ.setdefault("COMMISSION_RATE", "0.00025")   # ~0.025% retail, min 5 yuan
    os.environ.setdefault("BUY_SLIPPAGE_PCT", "0.0015")   # 0.15% each way
    os.environ.setdefault("SELL_SLIPPAGE_PCT", "0.0015")

CONFIG_FILE = os.getenv("CONFIG_FILE", default="/backtest/config.json")
BACKTEST_PATH = os.getenv('BACKTEST_PATH', './backtest')
REPORT_PATH = os.getenv('REPORT_DIR', os.path.join(BACKTEST_PATH, 'results'))
LOG_LEVEL = os.getenv("LOG_LEVEL", default="INFO")
LOG_PATH = os.getenv("LOG_PATH", default="./logs")
configure_logger(log_level=LOG_LEVEL, log_path=LOG_PATH)
global_cm = ConfigManager(config_file=CONFIG_FILE)
MAX_POSITIONS = global_cm.get('trading_rules.position_sizing.max_positions', 10)
INITIAL_CASH = global_cm.get('portfolio_config.initial_cash', 600000)

# ── Hedge-overlay accounting for the DAILY reports ──────────────────────────
# The hedge P&L (backtest/analysis/hedge.py) is settled cash; it must be visible in the
# per-session "True Total Portfolio Value" that result_backtest.py rebuilds from, not only in
# the period report. Without this the two tools disagree (58.66% long-book vs 67.15% hedged).
# Set once per run (see _HEDGE_WINDOW in the run function); 0.0 when HEDGE_ENABLED is off.
_HEDGE_WINDOW = None
_HEDGE_OVERLAY_RUN = None


def _hedge_pnl_for(date: str) -> float:
    """Cumulative hedge-overlay P&L up to `date` (0.0 when HEDGE_ENABLED is off)."""
    global _HEDGE_OVERLAY_RUN
    if os.getenv('HEDGE_ENABLED', '').strip().lower() not in ('1', 'true', 'yes'):
        return 0.0
    if _HEDGE_WINDOW is None:
        return 0.0
    if _HEDGE_OVERLAY_RUN is None:
        try:
            from backtest.analysis.hedge import (
                HedgeOverlay, HEDGE_INDEX, HEDGE_TRIGGER, HEDGE_RATIO, HEDGE_COST_ANNUAL,
            )
            _HEDGE_OVERLAY_RUN = HedgeOverlay(
                HEDGE_INDEX, _HEDGE_WINDOW[0], _HEDGE_WINDOW[1],
                HEDGE_RATIO, HEDGE_TRIGGER, HEDGE_COST_ANNUAL, INITIAL_CASH,
            )
        except Exception:
            return 0.0
    return _HEDGE_OVERLAY_RUN.cumulative_pnl(date)
# Real A-share retail commission is ~0.025% (min ¥5). The shipped 0.00341% was a placeholder; keep
# the historical value as the default so pinned runs still reproduce, and let a realism pass ask
# for the real one: `env COMMISSION_RATE=0.00025`.
_env_commission = os.getenv('COMMISSION_RATE')
COMMISSION = float(_env_commission) if _env_commission else global_cm.get('portfolio_config.commission', 0.0000341)  # 10W * 0.000341% = 3.41 # Max 5 yuan
TAX = global_cm.get('portfolio_config.tax', 0.0005)  # 10W * 0.005% = 50 # Only on sell

# V2: Realistic sell-side slippage — simulates market impact when selling.
# A-shares real slippage is 0.2-0.8% (see docs/TODO.md 实盘关键改进点).
# Env-overridable: SELL_SLIPPAGE_PCT (e.g. 0.002 = 0.2%). Default 0 (no slippage)
# for backward compatibility with existing backtest results.
SELL_SLIPPAGE = float(os.getenv('SELL_SLIPPAGE_PCT', '0.0'))
BUY_SLIPPAGE = float(os.getenv('BUY_SLIPPAGE_PCT', '0.0'))  # buy-side, usually 0

# =====================================================================
# Dynamic risk budgeting / max-drawdown hard constraint
# (docs/adjust_ts_7AZ_96MA.md "Continue Adjust#2": ex-ante risk management)
# ---------------------------------------------------------------
# Tracks the running peak portfolio NAV across the backtest and de-risks when
# the account is in a drawdown from that peak:
#   dd < -3.5% -> force DEFENSIVE (min positions, defensive cap)
#   dd < -2.0% -> shrink exposure by 30% (scale MAX_POSITIONS down)
#   else       -> no intervention (regime-based MAX_POSITIONS unchanged)
# Uses ONLY the previous day's realized NAV (past data, no lookahead).
# Update frequency: DAILY (per trading day).
# =====================================================================
PEAK_NAV = 0.0                 # running high-water mark of portfolio NAV
DRAWDOWN_BUDGET = {
    'force_defensive_dd': -3.5,   # % drawdown -> force defensive cap
    'shrink30_dd': -2.0,          # % drawdown -> scale exposure by 0.7
    'shrink_factor': 0.7,
    'defensive_max_positions': 2, # hard-min when forced defensive
}


# ── switch flatten ──────────────────────────────────────────────────────────
# When a delegating strategy changes arm at a month boundary, the book it inherits is the
# previous arm's: a 2-slot book leaves two ¥300k positions that cannot become twelve ¥50k ones
# until they exit on their own rules. SWITCH_FLATTEN=1 closes them on the first session of the
# new arm (at the auction price, through the existing force-sell path) so the new arm starts
# from cash instead of from a book built for a different strategy.
_FLATTEN_STATE: dict = {}


def _apply_delegate_section(delegate: str) -> dict:
    """Export a switch delegate's whole .env section into this session's environment.

    A switch run scopes the arm sections out (src=ts_switch_momentum owns none), and a
    section is not just book size: the turning arm's exits live there too
    (TAKE_PROFIT_PCT, TP_SKIP_REGIMES, SL_ENABLED, REVIEW_COMPOUND_SIZING). Restoring the
    values is only half of it — every child replays the parent's scoped-out list on import
    (backtest/__init__.py), so the keys must also be released from that list, or cli.py
    deletes them again and sizes a 2-slot book at the 10-slot default.

    Returns the values applied ({} when the delegate has no section).
    """
    from backtest.utils.strategy_env import release_scoped_out, section_values

    vals = section_values(delegate)
    for key, value in vals.items():
        os.environ[key] = value
    release_scoped_out(list(vals))
    return vals


def _switch_flatten_today(this_date: str) -> bool:
    """True on the first session of a month whose scheduled delegate differs from the last."""
    if os.getenv('SWITCH_FLATTEN', '0').strip().lower() not in ('true', '1', 'yes'):
        return False
    cache = _FLATTEN_STATE.setdefault('by_date', {})
    if this_date in cache:
        return cache[this_date]

    sched = _FLATTEN_STATE.get('sched')
    if sched is None:
        import csv as _csv
        path = os.getenv('SWITCH_SCHEDULE_CSV', 'trading_test/momentum_schedule.csv')
        try:
            with open(path, newline='') as f:
                sched = {r['month']: r['delegate'] for r in _csv.DictReader(f)}
        except Exception as exc:
            logger.warning(f"[switch] flatten: cannot read schedule {path} ({exc}); disabled")
            sched = {}
        _FLATTEN_STATE['sched'] = sched

    month = this_date[:6]
    months = sorted(sched)
    changed = False
    if month in sched:
        idx = months.index(month)
        changed = idx > 0 and sched[months[idx - 1]] != sched[month]
    first_of_month = not any(d[:6] == month and d < this_date for d in cache)
    if first_of_month:
        # Resume safety: a run killed mid-month leaves reports for the earlier sessions of
        # that same month, i.e. this month's boundary was already handled. Without this a
        # resumed run re-fires the flatten on its first resumed session and liquidates a
        # book the boundary already reset.
        try:
            done = [n[14:22] for n in os.listdir(REPORT_PATH)
                    if n.startswith(f'report_orders_{month}') and n.endswith('.md')]
        except OSError:
            done = []
        first_of_month = not any(d < this_date for d in done)

    result = bool(changed and first_of_month)
    cache[this_date] = result
    if result:
        logger.warning(f"[{this_date}] switch flatten: closing the inherited book "
                       f"({sched.get(months[months.index(month) - 1])} -> {sched[month]})")
    return result


def _drawdown_cap(base_max: int, nav: float) -> int:
    """Apply max-drawdown de-risking to a base position limit using prior NAV."""
    global PEAK_NAV
    if nav <= 0:
        return base_max
    PEAK_NAV = max(PEAK_NAV, nav)
    dd = (nav / PEAK_NAV - 1) * 100
    force_dd = DRAWDOWN_BUDGET['force_defensive_dd']
    shrink_dd = DRAWDOWN_BUDGET['shrink30_dd']
    if dd < force_dd:
        capped = DRAWDOWN_BUDGET['defensive_max_positions']
        logger.info(f"[dd-risk] NAV ¥{nav:,.0f} dd {dd:+.2f}% < {force_dd}% -> FORCE DEFENSIVE ({capped} pos)")
        return capped
    if dd < shrink_dd:
        capped = max(int(base_max * DRAWDOWN_BUDGET['shrink_factor']), 1)
        logger.info(f"[dd-risk] NAV ¥{nav:,.0f} dd {dd:+.2f}% < {shrink_dd}% -> shrink exposure to {capped} pos")
        return capped
    logger.info(f"[dd-risk] NAV ¥{nav:,.0f} dd {dd:+.2f}% peak ¥{PEAK_NAV:,.0f} -> no intervention ({base_max} pos)")
    return base_max

# Check report path exist, if not,then create it
if not os.path.exists(REPORT_PATH):
    os.makedirs(REPORT_PATH)

# Use the current interpreter for strategy subprocesses — avoids hard-coded paths
# and makes the engine portable across machines / venvs.
VENV_PYTHON = sys.executable


def kaufman_efficiency_ratio(close_series: pd.Series, period: int = 14) -> float:
    """Calculate Kaufman Efficiency Ratio for the latest bar.

    ER = |net_change| / sum(|daily_changes|). Range 0..1.
    Higher ER means more efficient/trending price action.
    Returns NaN if insufficient data.
    """
    if len(close_series) < period + 1:
        return float('nan')
    net_change = abs(float(close_series.iloc[-1]) - float(close_series.iloc[-period - 1]))
    daily_changes = close_series.diff().abs().iloc[-period:]
    total_volatility = float(daily_changes.sum())
    if total_volatility == 0:
        return float('nan')
    return net_change / total_volatility

def _run_strategy_script(script_path: str, *args: str) -> None:
    """Run a strategy script with the current interpreter.

    Replaces os.system() calls — raises RuntimeError on non-zero exit with
    captured stderr for debugging, and avoids shell injection by passing args
    as a list (no shell=True).
    """
    cmd = [sys.executable, script_path, *args]
    logger.debug(f"Running strategy: {' '.join(cmd)}")
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        stderr_tail = result.stderr[-500:] if result.stderr else "(no stderr)"
        raise RuntimeError(
            f"Strategy script {script_path} exited with code {result.returncode}.\n"
            f"stderr: {stderr_tail}"
        )


def _run_cli_command(*args: str) -> None:
    """Run a backtest.cli command with the current interpreter.

    Replaces os.system() for CLI invocations (e.g., `analyze` subcommand).
    """
    cmd = [sys.executable, "-m", "backtest.cli", *args]
    logger.debug(f"Running CLI: {' '.join(cmd)}")
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        stderr_tail = result.stderr[-500:] if result.stderr else "(no stderr)"
        raise RuntimeError(
            f"CLI command {' '.join(args[:2])} exited with code {result.returncode}.\n"
            f"stderr: {stderr_tail}"
        )


# Strategy src -> (script, extra args). Module level so tests and callers can read it.
_STRATEGY_SCRIPTS = {
    'ts_longup':        ('backtest/strategies/ts_longup.py', []),
    'ts_hma':           ('backtest/strategies/ts_hma.py', []),
    'ts_96MA':           ('backtest/strategies/ts_96MA.py', []),
    'ts_7AZ_96MA':       ('backtest/strategies/ts_7AZ_96MA.py', []),
    'ts_7AZ_96MA_flow':  ('backtest/strategies/ts_7AZ_96MA_flow.py', []),
    'ts_7AZ_96MA_flow_v2': ('backtest/strategies/ts_7AZ_96MA_flow_v2.py', []),
    'ts_7AZ_96MA_flow_review': ('backtest/strategies/ts_7AZ_96MA_flow_review.py', []),
    'ts_7AZ_96MA_flow_review_size4': ('backtest/strategies/ts_7AZ_96MA_flow_review_size4.py', []),
    'ts_7AZ_96MA_flow_review_dd20': ('backtest/strategies/ts_7AZ_96MA_flow_review_dd20.py', []),
    'ts_7AZ_96MA_flow_hold': ('backtest/strategies/ts_7AZ_96MA_flow_hold.py', []),
    'ts_7AZ_96MA_flow_hold_trade': ('backtest/strategies/ts_7AZ_96MA_flow_hold_trade.py', []),
    'ts_7AZ_96MA_flow_hold_hold5_bear_c2':
        ('backtest/strategies/ts_7AZ_96MA_flow_hold_hold5_bear_c2.py', []),
    'ts_7AZ_96MA_flow_review_longterm': ('backtest/strategies/ts_7AZ_96MA_flow_review_longterm.py', []),
    'ts_daily':         ('backtest/strategies/ts_daily.py', []),
    'ts_7AZ':           ('backtest/strategies/ts_7AZ.py', ['ts_7AZ']),
    'ts_7AZ_grok':      ('backtest/strategies/ts_7AZ_grok.py', ['ts_7AZ_grok']),
    'ts_ao_er':         ('backtest/strategies/ts_ao_er.py', []),
    'ts_multi_swing_defensive': ('backtest/strategies/ts_multi_swing_defensive.py', []),
    'ts_multi_skills':    ('backtest/strategies/ts_multi_skills.py', []),
    'ts_switch_by_regime': ('backtest/strategies/ts_switch_by_regime.py', []),
    'ts_turning_point':  ('backtest/strategies/ts_turning_point.py', []),
    'ts_flow_turning':   ('backtest/strategies/ts_flow_turning.py', []),
    'ts_switch_momentum': ('backtest/strategies/ts_switch_momentum.py', []),
}


# ── Per-strategy runtime pins ──────────────────────────────────────────────────
# Knobs that define what a strategy IS, applied with setdefault at run start so a bare
# `python backtest/engine.py ... ts_7AZ_96MA_flow_review` reproduces the validated run, while
# `env FLOW_SIZE_SLOTS=12`-style overrides still win for experiments.
#
# They live here rather than in the .env sections because a key that appears only inside one
# section is DELETED from the environment when a different strategy runs
# (strategy_env.apply_strategy_env) — which silently turned every A/B arm back into the
# default after the pins were moved into a section once.
STRATEGY_PINS = {
    # Shipped default: dd20 selection at honest costs (EXEC_REALISM=costs via _EXEC_DEFAULTS),
    # a bear-regime entry gate, and the failed-momentum gate tightened to 2% (reject names >2%
    # below their 20-day close-high). dd20 ladder 2026-01-01..10-31 (bear, compounding on, same
    # panel): 5 -> +39.11%/-13.61%, 3 -> +40.88%/-14.76%, 2 -> +49.23%/-12.43%, 1 -> +35.91%.
    # dd20=2 is the peak — it cuts the just-rolled-over names the book bleeds on, while dd20=1
    # over-tightens. Plus a choppy-regime gate: FLOW_CHOPPY_ADX=20 skips NEW entries when the
    # CSI1000 ADX14 is below 20 (no-trend/choppy market). Trade-level on 2026: ADX<20 entries
    # win 14% (mean -2642) vs 43% (mean +227). Full book: +52.66%/-7.98% vs +49.23%/-12.43%
    # without it — March -8.15->+0.46, Sep -6.47->0, Jul -0.34->+1.10 (Aug untouched, Apr -11.1pp
    # cost). env FLOW_MAX_DD20=<n> / FLOW_CHOPPY_ADX=<n> / FLOW_SKIP_REGIMES= override.
    # Plus a short-index hedge overlay (backtest/analysis/hedge.py): HEDGE_ENABLED=1 +
    # HEDGE_RATIO=0.5 short CSI1000 (000852.SH) on the MA5<MA20 death-cross trigger while the
    # book is risk-off, marked to market daily at 6%/yr cost. 2026 ladder (costs, bear, dd20=2,
    # choppy20): ratio 0.25 -> +56.90%, 0.5 -> +61.15%/-7.36%, unhedged +52.66%/-7.98%. The
    # overlay edge is crash-dependent (Sep-Oct); override one-shot with env HEDGE_ENABLED=0 /
    # HEDGE_RATIO=n.
    # Plus the 神奇九转 bear-top gate (FLOW_HIGH9_SKIP=1): skip NEW entries when CSI1000 shows
    # a "high nine" (9 consecutive closes above close[4]) AND sits below MA96 — bear-market
    # rally exhaustion. 2026 it fired only 8/13-8/18 (the August top; ADX 26-30 there so the
    # choppy gate missed it). Same-panel A/B vs gate off: +61.73% -> +67.15%, and the entire
    # gain is August (-5.26% -> -1.92%, +3.34pp) compounding through Sep-Oct; every other month
    # is identical. Above-MA96 high-nines (4/20, 6/25) are left alone — those were real
    # uptrends. env FLOW_HIGH9_SKIP=0 disables.
    'ts_7AZ_96MA_flow_review': {'FLOW_SIZE_SLOTS': '4', 'FLOW_MAX_DD20': '2',
                                'FLOW_SKIP_REGIMES': 'bear', 'FLOW_CHOPPY_ADX': '20',
                                'HEDGE_ENABLED': '1', 'HEDGE_RATIO': '0.5',
                                'FLOW_HIGH9_SKIP': '1'},
    'ts_7AZ_96MA_flow_review_size4': {'FLOW_SIZE_SLOTS': '4', 'FLOW_MAX_DD20': '0'},
    'ts_7AZ_96MA_flow_review_dd20': {'FLOW_SIZE_SLOTS': '4', 'FLOW_MAX_DD20': '5'},
    # The multi-session book: same selection, different exit contract. Applied in the engine
    # process because the engine itself reads these (exit rules), not just the picker.
    'ts_7AZ_96MA_flow_hold': {'FLOW_SIZE_SLOTS': '4', 'FLOW_MAX_DD20': '5',
                              'FLOW_MAX_HOLD_DAYS': '5', 'EARLY_CUT_CLOSE_PCT': '-99',
                              'EARLY_CUT_GAP_PCT': '-99', 'STAGNATION_CUT_LIMIT': '-99',
                              'ER_EXIT_ENABLED': 'false', 'SL_ENABLED': 'false',
                              'TRAILING_STOP_ENABLED': 'false', 'HOLD_SL_ADAPT': 'false'},
    # The tradable overlay: same picks, same clock, sized to the tape instead of to the fantasy.
    # +28.05 % / -20.66 % at 0.50 %/side (README-style ladder in docs/strategies/ts_7AZ_96MA_flow_hold.md).
    'ts_7AZ_96MA_flow_hold_trade': {'FLOW_SIZE_SLOTS': '4', 'FLOW_MAX_POS_PCT': '0.25',
                                    'FLOW_MAX_DD20': '5', 'FLOW_SKIP_REGIMES': 'bear',
                                    'FLOW_MIN_ADV': '5000000', 'FLOW_MAX_ADV_PCT': '0.05',
                                    'FLOW_MAX_HOLD_DAYS': '5', 'EARLY_CUT_CLOSE_PCT': '-99',
                                    'EARLY_CUT_GAP_PCT': '-99', 'STAGNATION_CUT_LIMIT': '-99',
                                    'ER_EXIT_ENABLED': 'false', 'SL_ENABLED': 'false',
                                    'TRAILING_STOP_ENABLED': 'false', 'HOLD_SL_ADAPT': 'false'},
    # The record arm (docs/strategies/ts_7AZ_96MA_flow_hold.md). Same pins as the hold book except
    # the concentration: two names at 55 % and a bear gate.
    'ts_7AZ_96MA_flow_hold_hold5_bear_c2': {
                                    'FLOW_SIZE_SLOTS': '2', 'FLOW_MAX_POS_PCT': '0.55',
                                    'FLOW_MAX_DD20': '5', 'FLOW_SKIP_REGIMES': 'bear',
                                    'FLOW_MAX_HOLD_DAYS': '5', 'EARLY_CUT_CLOSE_PCT': '-99',
                                    'EARLY_CUT_GAP_PCT': '-99', 'STAGNATION_CUT_LIMIT': '-99',
                                    'ER_EXIT_ENABLED': 'false', 'SL_ENABLED': 'false',
                                    'TRAILING_STOP_ENABLED': 'false', 'HOLD_SL_ADAPT': 'false'},
}


# Keys whose value .env defines globally but which a strategy must be able to switch OFF for
# itself. `setdefault` cannot express that — .env always wins, so the pin silently loses
# (observed: ER_EXIT_ENABLED stayed 'true' inside a hold strategy that pins it false).
_PIN_FORCE = {'ER_EXIT_ENABLED', 'TRAILING_STOP_ENABLED', 'HOLD_SL_ADAPT'}


def apply_strategy_pins(src: str, environ=None) -> dict:
    """Apply this strategy's pinned knobs. Env wins for normal keys; _PIN_FORCE keys are forced."""
    import os as _os
    env = _os.environ if environ is None else environ
    for key, value in STRATEGY_PINS.get(src, {}).items():
        if key in _PIN_FORCE:
            env[key] = value
        else:
            env.setdefault(key, value)
    return dict(STRATEGY_PINS.get(src, {}))


def pick_stocks_to_file(this_date: str, src: str = 'ts_7AZ_96MA_flow_review', backtest_search: bool = True, backtest_ai: bool = True) -> str:
    """
    Pick stocks and save to a file for a specific date.

    Arguments:
    this_date -- The trading date to pick stocks for (format: YYYYMMDD)

    Returns:
    str -- Path to the output file
    """
    strong_stocks = {}
    logger.info(f"Picking stocks for {this_date} ...")
    pick_output_file = os.path.join(REPORT_PATH, f'pick_stocks_{this_date}.json')

    # Optimization: Reuse already generated stock pick files if they exist in backups
    # Only reuse cache for the same strategy (backup dir name contains strategy name)
    backup_dirs = [
        "/home/kasm-user/apps/imobile/backtest/results_backups/20260101_20260619_ts_7AZ_70.60_baseline",
        "/home/kasm-user/apps/imobile/backtest/results_backups/20260101_20260619_ts_7AZ_68.98_stagnation_cut_2to1"
    ]
    if src == 'ts_7AZ':  # Only reuse for ts_7AZ — other strategies must generate fresh picks
        for b_dir in backup_dirs:
            b_file = f"{b_dir}/pick_stocks_{this_date}.json"
            if os.path.exists(b_file):
                import shutil
                shutil.copy(b_file, pick_output_file)
                logger.info(f"[{this_date}] Reused cached ts_7AZ picks from {os.path.basename(b_dir)}")
                return pick_output_file

    # Detect market regime (memoized — pick_stocks_to_file and pick_orders_trading
    # both call detect_market_regime for the same date; memoization saves ~120
    # redundant index-data API calls over a full backtest).
    regime_data = _detect_market_regime_cached(this_date)
    regime_name = regime_data['regime']
    logger.info(f"Market Regime for {this_date}: {regime_name}")

    # Backtest AI mode: if backtest_ai=False, switch AI-dependent strategies
    # to pure-technical alternatives (no LLM/search needed).
    # NOTE: ts_daily is NOT redirected — it implements its own --no-ai technical
    # mode (pick_stocks() technical scoring, TP 10%/SL 5%), so we pass --no-ai
    # through to run the genuine ts_daily strategy rather than ts_hma.
    _ai_strategies = set()
    _noai_map = {}
    if not backtest_ai and src in _ai_strategies:
        logger.info(f"backtest_ai=False: Strategy '{src}' requires AI, falling back to 'ts_longup'")
        src = 'ts_longup'

    VENV_PYTHON = sys.executable  # noqa: F811 — keep local ref for clarity
    # Build optional flags for strategy scripts
    _flags = []
    if not backtest_search:
        _flags.append("--no-search")
    if not backtest_ai:
        _flags.append("--no-ai")
    _flags_str = " ".join(_flags)
    # Strategy dispatch table — maps src to (script, extra_args).
    # All scripts receive this_date + flags; some get an extra strategy-name arg.

    # Per-run pick output path. Every strategy used to write the SHARED /tmp/tmp, so
    # two concurrent runs clobbered each other — one silently consuming the other's
    # picks, or FileNotFoundError on the move below. Each strategy now reads
    # PICK_OUTPUT (falling back to /tmp/tmp only if it is unset).
    tmp_file = f'/tmp/tmp_{src}_{this_date}_{os.getpid()}'
    os.environ['PICK_OUTPUT'] = tmp_file

    if src in _STRATEGY_SCRIPTS:
        script, extra_args = _STRATEGY_SCRIPTS[src]
        _run_strategy_script(script, this_date, *extra_args, *_flags)
    elif src == 'ts_go':
        # Compile and run the Go stock picker (kept as os.system for shell chaining).
        # Uses the NEWEST picker variant (pick_stocks_best = enhanced multi-factor
        # scoring) and only passes Go-native flags (-date/-lookahead), NOT the Python
        # --no-search/--no-ai flags — passing those makes Go's flag package exit 512.
        cmd = f'cd utils/go-stock && go build -o pick_stocks ./cmd/pick_stocks_best/main.go && ./pick_stocks -date {this_date} -output /tmp/tmp'
        logger.info(f"Running Go stock picker: {cmd}")
        result = os.system(cmd)
        if result != 0:
            raise ValueError(f"Go stock picker failed for {this_date} (exit {result}).")
    else:
        # Default: ts_ths_dc with src as the strategy name
        _run_strategy_script('backtest/strategies/ts_ths_dc.py', this_date, src, *_flags)
    # The strategy was told to write tmp_file (PICK_OUTPUT, set above). If it did,
    # there is nothing to move. Only a legacy script that ignored PICK_OUTPUT leaves
    # a SHARED /tmp/tmp — and moving that while another run is writing it is exactly
    # the corruption this per-run path removes.
    if not os.path.exists(tmp_file):
        try:
            os.rename('/tmp/tmp', tmp_file)
        except OSError:
            # ts_7AZ / ts_ao_er fallback paths
            fallback = '/tmp/ts_7AZ_tmp.json'
            if not os.path.exists(fallback):
                fallback = '/tmp/ts_7AZ_grok_tmp.json'
            if not os.path.exists(fallback):
                fallback = '/tmp/ts_ao_er_tmp.json'
            if os.path.exists(fallback):
                os.rename(fallback, tmp_file)
            else:
                pass  # already renamed by another process
    with open(tmp_file, 'r') as f:
        strong_stocks = json.load(f)
    # Apply CANSLIM score filter from env (SCORE_MIN=5 keeps only top quality)
    _score_min = int(os.getenv('SCORE_MIN', '0'))
    if _score_min > 0:
        _before = len(strong_stocks['selected_stocks'])
        strong_stocks['selected_stocks'] = [
            s for s in strong_stocks['selected_stocks']
            if s.get('score', 0) >= _score_min
        ]
        logger.info(f"SCORE_MIN={_score_min}: filtered {_before} → {len(strong_stocks['selected_stocks'])} stocks")
    data = {
        'pick_date': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'base_date': calendar.get_trading_days_before(this_date, 1),
        'target_trading_date': this_date,
        'market_pattern': regime_name,
        'regime_data': regime_data,
        'selected_stocks': strong_stocks['selected_stocks'][:MAX_POSITIONS]
    }
    with open(pick_output_file, 'w') as f:
        json.dump(data, f)

    actual_picked = len(data['selected_stocks'])
    logger.info(f"Picked {actual_picked} stocks, saved to {pick_output_file}")
    return pick_output_file


def create_smart_orders_from_picks(pick_input_file: str, user_id: int = 1, current_capital: float = 0.0, app_positions: list = None, app_running_orders: list = None, is_live: bool = False) -> str:
    """
    Create smart orders based on picked stocks for a specific date.
    # TODO:
    # - not batch sell, avoid exist multi same symbol orders.

    Arguments:
    pick_input_file -- The JSON file containing picked stocks
    user_id -- The user ID for whom to create smart orders
    current_capital -- Current available capital (Initial + Realized P&L), default uses INITIAL_CASH

    Returns:
    str -- Path to the output file
    """
    this_date = os.path.basename(pick_input_file).split('_')[-1].replace('.json', '')
    smart_output_file = os.path.join(REPORT_PATH, f'smart_orders_{this_date}.json')
    logger.info(f"Creating smart orders from {pick_input_file}...")

    held_symbols_set = set()
    def _clean_sym(sym: str) -> str:
        return sym.split('.')[0] if sym else ''

    if app_positions is not None or app_running_orders is not None:
        from trading.sync_app_to_db import get_stock_code_by_name

    if app_positions is not None:
        for p in app_positions:
            code = p.get('code')
            if not code or code == '000000':
                code = get_stock_code_by_name(p['name'], user_id)
            if code:
                held_symbols_set.add(_clean_sym(code))
    
    if app_running_orders is not None:
        for order in app_running_orders:
            if order.get('status') == '运行中' and not order.get('reason_of_ending'):
                code = order.get('code')
                if not code or code == '000000':
                    code = get_stock_code_by_name(order['name'], user_id)
                if code:
                    held_symbols_set.add(_clean_sym(code))
    
    if app_positions is None and app_running_orders is None:
        # Backtest mode: fetch from DB
        with DB.cursor() as cursor:
            cursor.execute("SELECT code FROM holding_stocks WHERE user_id=? AND holdings > 0", (user_id,))
            for row in cursor.fetchall():
                held_symbols_set.add(_clean_sym(row[0]))
            
            cursor.execute("SELECT code FROM smart_orders WHERE status='running' AND user_id=?", (user_id,))
            for row in cursor.fetchall():
                held_symbols_set.add(_clean_sym(row[0]))

    cli_args = ['analyze', '--stocks-file', pick_input_file, '-o', smart_output_file]
    if current_capital:
        cli_args.extend(['--current-cash', str(current_capital)])

    if held_symbols_set:
        held_str = ",".join(held_symbols_set)
        cli_args.extend(['--held-symbols', held_str])

    _run_cli_command(*cli_args)
    logger.info(f"Created smart orders, saved to {smart_output_file}")

    running_orders = {}
    data = {}
    no_buy_cancel_symbols = []

    def clean_symbol(sym: str) -> str:
        return sym.split('.')[0] if sym else ''

    def parse_sl_from_trigger(trigger: str) -> float:
        if not trigger or '触发止损' not in trigger:
            return None
        try:
            parts = trigger.split(',')
            for p in parts:
                if '触发止损' in p:
                    val = p.split('<=')[1].split('元')[0]
                    return float(val)
        except Exception:
            pass
        return None

    def parse_tp_from_trigger(trigger: str) -> float:
        if not trigger or '触发止盈' not in trigger:
            return None
        try:
            parts = trigger.split(',')
            for p in parts:
                if '触发止盈' in p:
                    val = p.split('>=')[1].split('元')[0]
                    return float(val)
        except Exception:
            pass
        return None

    with open(smart_output_file, 'r') as f:
        data = json.load(f)

    # Get holding days from regime data if available, else default to 4
    regime_data = data.get('regime_data', {})
    holding_days = regime_data.get('max_hold_days', 4)

    with DB.cursor() as cursor:
        # Mark all expired running orders as 'expired'
        cursor.execute("""
            UPDATE smart_orders
            SET status = 'expired',
                reason_of_ending = 'expired_valid_until_reached',
                last_updated = ?
            WHERE status = 'running' AND valid_until < ? AND user_id = ?
        """, (convert_to_datetime(this_date), this_date, user_id))

        recovered_orders_list = []
        if app_running_orders is not None:
            # Sync from app directly
            from trading.sync_app_to_db import get_stock_code_by_name
            for order in app_running_orders:
                if order.get('status') != '运行中':
                    continue
                if order.get('reason_of_ending'):
                    continue
                code = order['code']
                if not code or code == '000000':
                    code = get_stock_code_by_name(order['name'], user_id)
                    if not code:
                        continue
                
                trigger_condition = order['trigger_condition']
                order_number = order['order_number']
                valid_until = order['valid_until']
                
                # Check stale buy orders
                if '触发买入' in trigger_condition:
                    m_date = re.search(r'ORD_(\d{8})', order_number)
                    last_updated_date = m_date.group(1) if m_date else this_date
                    days_since_update = (datetime.strptime(this_date, '%Y%m%d') - datetime.strptime(last_updated_date, '%Y%m%d')).days
                    
                    if this_date >= valid_until.replace('-', '') or days_since_update >= 2:
                        no_buy_cancel_symbols.append(clean_symbol(code))
                        continue
                
                running_orders[clean_symbol(code)] = {
                    'id': order_number,
                    'trigger_condition': trigger_condition,
                    'valid_until': valid_until.replace('-', ''),
                    'buy_or_sell_quantity': order['buy_or_sell_quantity'],
                    'name': order['name']
                }
        else:
            # Fallback to DB
            cursor.execute("""
                SELECT id, code, trigger_condition, valid_until, buy_or_sell_quantity, name, last_updated
                FROM smart_orders
                WHERE status='running' AND user_id=?
            """, (user_id,))
            for order in cursor.fetchall():
                if '触发买入' in order[2]:
                    last_updated = datetime.strptime(order[6], '%Y-%m-%d %H:%M:%S') if isinstance(order[6], str) else order[6]
                    days_since_update = (datetime.strptime(this_date, '%Y%m%d') - last_updated).days
    
                    if this_date >= order[3] or days_since_update >= 2:
                        no_buy_cancel_symbols.append(clean_symbol(order[1]))
                        cursor.execute("""
                            UPDATE smart_orders
                            SET status='cancelled',
                                reason_of_ending='order_expired_or_stale',
                                last_updated=?
                            WHERE id=? AND user_id=?
                        """, (convert_to_datetime(this_date), order[0], user_id))
                        continue
                running_orders[clean_symbol(order[1])] = {
                    'id': order[0],
                    'trigger_condition': order[2],
                    'valid_until': order[3],
                    'buy_or_sell_quantity': order[4],
                    'name': order[5]
                }
        
        # Create TP/SL orders for ALL holdings — backtest AND real trading.
        # This ensures every holding gets fresh daily TP/SL orders, and it is also the
        # only code path that produces a scheduled exit for a held position (the force-sell
        # branch below, which prices the trigger at the auction/open so the app sells ~at
        # the open).
        #
        # The gate used to be `if app_positions is None:`, which silently disabled BOTH of
        # those in live trading: runner.py always passes app_positions, so no held position
        # ever got a renewed bracket, and no scheduled exit was ever emitted. Observed
        # consequence: 32 of 34 live pre-market runs emitted no TP/SL at all, none after
        # 2026-07-13, and positions were held with no stop.
        #
        # Positions still come from holding_stocks. That is correct in live mode too:
        # runner.py syncs app -> DB (check_app_vs_db, then cron_sync_app_to_db on mismatch)
        # before calling this, so the table mirrors the broker account — including the real
        # cost basis that _adaptive_tp_sl anchors the bracket on.
        if app_positions is None or is_live:
            take_profit_pct = regime_data.get('take_profit_pct', 0.10)
            stop_loss_pct = regime_data.get('stop_loss_pct', 0.10)

            cursor.execute("""
                SELECT code, name, holdings, available_shares,
                       cost_basis_diluted, cost_basis_total
                FROM holding_stocks
                WHERE user_id=? AND holdings > 0
            """, (user_id,))

            for row in cursor.fetchall():
                pos_code, pos_name = row[0], row[1]
                h_holdings, h_available = row[2], row[3]
                h_cost = float(row[4]) if row[4] else 0.0

                if h_holdings <= 0:
                    continue

                # Look up purchase date from transactions
                cursor.execute("""
                    SELECT MAX(transaction_date) FROM transactions
                    WHERE code=? AND user_id=? AND transaction_type='sell'
                """, (pos_code, user_id))
                last_sell = cursor.fetchone()[0]
                if last_sell:
                    cursor.execute("""
                        SELECT MIN(transaction_date) FROM transactions
                        WHERE code=? AND user_id=? AND transaction_type='buy'
                        AND transaction_date > ?
                    """, (pos_code, user_id, last_sell))
                else:
                    cursor.execute("""
                        SELECT MIN(transaction_date) FROM transactions
                        WHERE code=? AND user_id=? AND transaction_type='buy'
                    """, (pos_code, user_id))
                p_date = cursor.fetchone()[0]
                purchase_date_str = p_date.replace('-', '').replace('T', ' ').split(' ')[0][:8] if p_date else this_date

                # Calculate days held — count trading days AFTER the purchase
                # day (buy day = day 0), so max_hold_days=N means "hold N
                # trading days then sell". Inclusive counting made a buy on
                # 08-11 hit a cap of 2 on 08-12 (T+1) and force-sell next day.
                if purchase_date_str <= this_date:
                    days_held = max(0, len(calendar.get_trading_days_between(purchase_date_str, this_date)) - 1)
                else:
                    days_held = 0

                # Fetch previous day's close price (previous_trading_date_close_price)
                h_current_price = h_cost  # default fallback
                try:
                    md = data_provider.get_stock_data(pos_code, 
                        calendar.get_trading_days_before(this_date, 1),
                        calendar.get_trading_days_before(this_date, 1))
                    if not md.empty:
                        h_current_price = float(md.iloc[-1]['close'])
                except Exception:
                    pass

                # Calculate stagnation days & current return pct
                stagnation_days = max(3, holding_days // 2 + 1)
                current_return_pct = ((h_current_price - h_cost) / h_cost) * 100 if h_cost else 0.0

                # `widen_pct` is the price band's floor as a fraction of the previous close. Taken
                # from the shared table so 689 STAR and 30% 北交所 names are not mis-banded.
                widen_pct = 1 - board_band(pos_code)

                is_force_sell = False
                reason_of_ending = ''
                pos_name_suffix = ''

                er_exit_enabled = os.getenv('ER_EXIT_ENABLED', 'true').lower() in ('true', '1', 'yes')
                is_er_exit = False
                if er_exit_enabled and days_held >= 2 and current_return_pct > 3.0:
                    try:
                        start_date_er = calendar.get_trading_days_before(this_date, 20)
                        market_df = data_provider.get_stock_data(pos_code, start_date_er, this_date)
                        if market_df is not None and len(market_df) >= 15:
                            market_df = market_df.sort_index()
                            latest_row = market_df.iloc[-1]
                            prev_row = market_df.iloc[-2]
                            close_price = float(latest_row['close'])
                            prev_close = float(prev_row['close'])
                            er_val = kaufman_efficiency_ratio(market_df['close'].astype(float))
                            if not pd.isna(er_val) and er_val > 0.7 and close_price > prev_close:
                                is_er_exit = True
                    except Exception:
                        pass

                if _switch_flatten_today(this_date):
                    is_force_sell = True
                    reason_of_ending = 'switch_flatten'
                    pos_name_suffix = '_expired'
                elif days_held > holding_days:
                    is_force_sell = True
                    reason_of_ending = 'order_expired_before_sell'
                    pos_name_suffix = '_expired'
                elif days_held >= stagnation_days and current_return_pct < float(os.getenv('STAGNATION_CUT_LIMIT', '1.0')):
                    is_force_sell = True
                    reason_of_ending = 'stagnation_cut'
                    pos_name_suffix = '_expired'
                elif is_er_exit:
                    is_force_sell = True
                    reason_of_ending = 'er_trend_exit'
                    pos_name_suffix = '_expired'

                valid_until = this_date
                order_number = f"ORD_{this_date}_{pos_code}_{user_id}_holding"

                if is_force_sell:
                    # Force sell: set trigger price to daily open/auction price to avoid selling too low
                    open_price = None
                    if not is_live:
                        # In backtest mode, fetch historical open price of this_date
                        try:
                            md = data_provider.get_stock_data(pos_code, this_date, this_date)
                            if not md.empty:
                                open_price = float(md.iloc[-1]['open'])
                        except Exception:
                            pass
                    else:
                        # In live mode, fetch real-time open/auction price from EastMoney
                        from utils.tools import get_realtime_quote
                        open_price = get_realtime_quote(pos_code.split('.')[0])

                    if open_price:
                        lose_price = open_price
                        profit_price = open_price
                        logger.info(f"Using open/auction price for force sell {pos_code}: {open_price}")
                    else:
                        # Fallback below limit-down
                        lose_price = h_current_price * widen_pct
                        profit_price = lose_price

                    trigger_condition = f'股价>={lose_price:.2f}元'
                else:
                    # Normal TP/SL — day/profit-adaptive (see _adaptive_tp_sl):
                    # breakeven shield + trailing stop + TP ratchet by hold days.
                    last_sl = last_tp = None
                    # Carry forward trailing stop from yesterday's smart order
                    cursor.execute("""
                        SELECT trigger_condition FROM smart_orders
                        WHERE code=? AND user_id=? AND id != ?
                        ORDER BY last_updated DESC LIMIT 1
                    """, (pos_code, user_id, order_number))
                    last_order_row = cursor.fetchone()
                    if last_order_row and last_order_row[0]:
                        last_trigger = last_order_row[0]
                        last_sl = parse_sl_from_trigger(last_trigger)
                        last_tp = parse_tp_from_trigger(last_trigger)
                    profit_price, lose_price = _adaptive_tp_sl(
                        h_cost, h_current_price, days_held,
                        take_profit_pct, stop_loss_pct, last_sl, last_tp)

                    trigger_condition = f'股价>={profit_price:.2f}元(触发止盈),股价<={lose_price:.2f}元(触发止损)'

                cursor.execute("""
                    INSERT OR REPLACE INTO smart_orders (user_id, code, name, trigger_condition,
                    buy_or_sell_price_type, buy_or_sell_quantity, order_number,
                    status, valid_until, reason_of_ending, last_updated)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    user_id, pos_code, pos_name, trigger_condition,
                    '即时买一价', h_holdings, order_number,
                    'running', valid_until, reason_of_ending,
                    convert_to_datetime(this_date)
                ))

                running_orders[clean_symbol(pos_code)] = {
                    'id': order_number,
                    'trigger_condition': trigger_condition,
                    'valid_until': valid_until,
                    'buy_or_sell_quantity': h_holdings,
                    'name': pos_name
                }

                potential_gain_pct = round(((profit_price - h_cost) / h_cost) * 100, 2) if h_cost else 0.0
                potential_loss_pct = round(((lose_price - h_cost) / h_cost) * 100, 2) if h_cost else 0.0

                recovered_orders_list.append({
                    'symbol': pos_code,
                    'name': pos_name + pos_name_suffix,
                    'buy_price': round(h_cost, 2),
                    'buy_quantity': h_holdings,
                    'current_price': round(h_current_price, 2),
                    'sell_take_profit_price': round(profit_price, 2),
                    'sell_stop_loss_price': round(lose_price, 2),
                    'valid_until': valid_until,
                    'risk_metrics': {
                        'potential_gain_pct': potential_gain_pct,
                        'potential_loss_pct': potential_loss_pct
                    }
                })

        if app_positions is not None:
            from trading.sync_app_to_db import get_stock_code_by_name
            take_profit_pct = regime_data.get('take_profit_pct', 0.10)
            stop_loss_pct = regime_data.get('stop_loss_pct', 0.10)
            for pos in app_positions:
                pos_code = get_stock_code_by_name(pos['name'], user_id)
                if not pos_code:
                    continue # can't map code
                    
                h_holdings = pos['holdings']
                if h_holdings <= 0:
                    continue
                    
                h_cost = pos['cost']
                h_current_price = pos['current_price']
                if h_cost is None and h_current_price is None:
                    continue
                h_current_price = float(h_current_price) if h_current_price is not None else float(h_cost)
                h_cost = float(h_cost) if h_cost is not None else float(h_current_price)

                # Find buy date from DB transactions (since app_positions doesn't have it easily)
                cursor.execute("""
                    SELECT MAX(transaction_date) FROM transactions
                    WHERE code=? AND user_id=? AND transaction_type='buy'
                """, (pos_code, user_id))
                buy_date_row = cursor.fetchone()
                buy_date = buy_date_row[0] if buy_date_row and buy_date_row[0] else None
                
                if buy_date:
                    buy_date_str = buy_date.replace('-', '').replace('T', ' ').split(' ')[0][:8]
                    if buy_date_str <= this_date:
                        days_held = len(calendar.get_trading_days_between(buy_date_str, this_date))
                    else:
                        days_held = 0
                else:
                    days_held = 0

                # Calculate stagnation days & current return pct
                stagnation_days = max(3, holding_days // 2 + 1)
                current_return_pct = ((h_current_price - h_cost) / h_cost) * 100 if h_cost else 0.0

                # `widen_pct` is the price band's floor as a fraction of the previous close. Taken
                # from the shared table so 689 STAR and 30% 北交所 names are not mis-banded.
                widen_pct = 1 - board_band(pos_code)

                is_force_sell = False
                reason_of_ending = ''
                pos_name_suffix = ''

                er_exit_enabled = os.getenv('ER_EXIT_ENABLED', 'true').lower() in ('true', '1', 'yes')
                is_er_exit = False
                if er_exit_enabled and days_held >= 2 and current_return_pct > 3.0:
                    try:
                        start_date_er = calendar.get_trading_days_before(this_date, 20)
                        market_df = data_provider.get_stock_data(pos_code, start_date_er, this_date)
                        if market_df is not None and len(market_df) >= 15:
                            market_df = market_df.sort_index()
                            latest_row = market_df.iloc[-1]
                            prev_row = market_df.iloc[-2]
                            close_price = float(latest_row['close'])
                            prev_close = float(prev_row['close'])
                            er_val = kaufman_efficiency_ratio(market_df['close'].astype(float))
                            if not pd.isna(er_val) and er_val > 0.7 and close_price > prev_close:
                                is_er_exit = True
                                logger.info(f"[{this_date}] Live mode: ER Trend Exit triggered for {pos_code}: ER={er_val:.3f}, return={current_return_pct:.2f}%")
                    except Exception as e:
                        logger.error(f"Failed to check ER exit for {pos_code}: {e}")

                if _switch_flatten_today(this_date):
                    is_force_sell = True
                    reason_of_ending = 'switch_flatten'
                    pos_name_suffix = '_expired'
                elif days_held > holding_days:
                    is_force_sell = True
                    reason_of_ending = 'order_expired_before_sell'
                    pos_name_suffix = '_expired'
                elif days_held >= stagnation_days and current_return_pct < float(os.getenv('STAGNATION_CUT_LIMIT', '1.0')):
                    is_force_sell = True
                    reason_of_ending = 'stagnation_cut'
                    pos_name_suffix = '_expired'
                elif is_er_exit:
                    is_force_sell = True
                    reason_of_ending = 'er_trend_exit'
                    pos_name_suffix = '_expired'

                valid_until = this_date

                if is_force_sell:
                    # Force sell: set trigger price to daily open/auction price to avoid selling too low
                    open_price = None
                    if not is_live:
                        # In backtest mode, fetch historical open price of this_date
                        try:
                            md = data_provider.get_stock_data(pos_code, this_date, this_date)
                            if not md.empty:
                                open_price = float(md.iloc[-1]['open'])
                        except Exception:
                            pass
                    else:
                        # In live mode, fetch real-time open/auction price from EastMoney
                        from utils.tools import get_realtime_quote
                        open_price = get_realtime_quote(pos_code.split('.')[0])

                    if open_price:
                        lose_price = open_price
                        profit_price = open_price
                        logger.info(f"Using open/auction price for force sell {pos_code}: {open_price}")
                    else:
                        # Fallback below limit-down
                        lose_price = h_current_price * widen_pct
                        profit_price = lose_price

                    trigger_condition = f'股价>={lose_price:.2f}元'
                else:
                    profit_price, lose_price = _adaptive_tp_sl(
                        h_cost, h_current_price, days_held,
                        take_profit_pct, stop_loss_pct)
                    trigger_condition = f'股价>={profit_price:.2f}元(触发止盈),股价<={lose_price:.2f}元(触发止损)'

                order_number = f"ORD_{this_date}_{pos_code}_{user_id}_recovered"
                
                cursor.execute("""
                    INSERT OR REPLACE INTO smart_orders (user_id, code, name, trigger_condition,
                    buy_or_sell_price_type, buy_or_sell_quantity, order_number,
                    status, valid_until, reason_of_ending, last_updated)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    user_id, pos_code, pos['name'], trigger_condition,
                    '即时买一价', h_holdings, order_number,
                    'running', valid_until, reason_of_ending, convert_to_datetime(this_date)
                ))

                running_orders[clean_symbol(pos_code)] = {
                    'id': order_number,
                    'trigger_condition': trigger_condition,
                    'valid_until': valid_until,
                    'buy_or_sell_quantity': h_holdings,
                    'name': pos['name']
                }

                potential_gain_pct = round(((profit_price - h_cost) / h_cost) * 100, 2) if h_cost else 0.0
                potential_loss_pct = round(((lose_price - h_cost) / h_cost) * 100, 2) if h_cost else 0.0

                recovered_orders_list.append({
                    'symbol': pos_code,
                    'name': pos['name'] + pos_name_suffix,
                    'buy_price': round(h_current_price, 2),
                    'buy_quantity': h_holdings,
                    'current_price': round(h_current_price, 2),
                    'sell_take_profit_price': round(profit_price, 2),
                    'sell_stop_loss_price': round(lose_price, 2),
                    'valid_until': valid_until,
                    'risk_metrics': {
                        'potential_gain_pct': potential_gain_pct,
                        'potential_loss_pct': potential_loss_pct
                    }
                })

        # Filter out gap-down buy orders if SKIP_GAPS_DOWN_OPEN_PRICE is enabled
        _skip_gap_down = os.getenv('SKIP_GAPS_DOWN_OPEN_PRICE', 'true').lower() in ('true', '1', 'yes')
        if _skip_gap_down:
            _new_smart_orders = []
            for order in data.get('smart_orders', []):
                cleaned_sym = clean_symbol(order['symbol'])
                if cleaned_sym not in running_orders:
                    # Check if it gaps down on this_date
                    _df = data_provider.get_stock_data(order['symbol'], calendar.get_trading_days_before(this_date, 5), this_date)
                    if not _df.empty and len(_df) >= 2:
                        _df = _df.sort_index()
                        _today_row = _df.iloc[-1]
                        _prev_row = _df.iloc[-2]
                        if _today_row['trade_date'] == this_date:
                            _open = float(_today_row['open'])
                            _prev_close = float(_prev_row['close'])
                            if _open < _prev_close:
                                logger.info(f"Skipping BUY order for {order['symbol']} due to gap-down: Open ({_open}) < Prev Close ({_prev_close})")
                                continue
                _new_smart_orders.append(order)
            data['smart_orders'] = _new_smart_orders

        added_orders = adjusted_orders = prev_orders = 0
        logger.info(f"Current running orders (including {len(recovered_orders_list)} recovered): {len(running_orders)}/{MAX_POSITIONS}")
        for order in data['smart_orders']:
            # Append to smart_orders table in shared/db/imobile.db
            cleaned_sym = clean_symbol(order['symbol'])
            order_quantity = order.get('buy_quantity', 0)

            # Held stocks (buy_quantity=0) skip BUY insertion but still get
            # TP/SL adjustment via the "adjusted" path below (lines ~895-947).
            is_held = order_quantity <= 0

            if cleaned_sym not in running_orders:
                if is_held:
                    # Held stock not in running_orders — nothing to adjust, skip.
                    logger.info(f"Skipping held stock {order['symbol']}: no running order to adjust.")
                    continue
                if added_orders < MAX_POSITIONS:
                    order_number = f"ORD_{this_date}_{order['symbol']}_{user_id}"
                    trigger_condition = f'股价<={order["buy_price"]}元(触发买入)'
                    valid_until = this_date
                    cursor.execute("""
                        INSERT OR REPLACE INTO smart_orders (user_id, code, name, trigger_condition,
                        buy_or_sell_price_type, buy_or_sell_quantity, order_number,
                        status, valid_until, reason_of_ending, last_updated)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        user_id, order['symbol'], order['name'], trigger_condition,
                        '即时买一价', order['buy_quantity'], order_number,
                        'running', valid_until, '', convert_to_datetime(this_date)
                    ))
                    added_orders += 1
                else:
                    # find by symbol and pop to remove it from data['smart_orders'] if not added.
                    data['smart_orders'] = [o for o in data['smart_orders'] if o['symbol'] != order['symbol']]
                continue

            adjusted_orders += 1
            # If this stock is selected for more than 2 consecutive days,
            # it indicates sustained popularity. Accordingly:
            id = running_orders[cleaned_sym]['id']
            trigger_condition = running_orders[cleaned_sym]['trigger_condition']
            valid_until = running_orders[cleaned_sym]['valid_until']
            buy_quantity = int(running_orders[cleaned_sym]['buy_or_sell_quantity'])

            if '触发买入' in trigger_condition:
                # the order is buy order, adjust the buy price lower, keep the same buy quantity.
                buy_price = trigger_condition.split('<=')[1].split('元(触发买入)')[0]
                buy_price = min(float(buy_price), order['buy_price'])
                trigger_condition = f'股价<={buy_price:.2f}元(触发买入)'
                order['buy_quantity'] = buy_quantity # keep original buy quantity for it not buy filled yet.
                order['buy_price'] = round(buy_price, 2)
                cursor.execute("""
                    UPDATE smart_orders
                    SET buy_or_sell_quantity=?, trigger_condition=?, last_updated=?
                    WHERE id=? AND user_id=?
                """, (order['buy_quantity'], trigger_condition, convert_to_datetime(this_date), id, user_id))
            else:
                # increase the take-profit and stop-loss values proportionally, keep the same sell quantity.
                if '触发止盈' not in trigger_condition or '触发止损' not in trigger_condition:
                    # This might happen if we have a different order type, but for now we assume standard TP/SL
                    # If it's a simple "sell at market" or similar, we might want to just update valid_until
                    if '股价>=' in trigger_condition and '触发止盈' not in trigger_condition:
                         # Handle cases where it might be a simple limit sell or force sell from previous day
                         pass
                    else:
                         # raise ValueError(f"Invalid trigger_condition format for order id {id}: {trigger_condition}")
                         pass

                # valid_until = today design: no extension needed
                new_valid_until = this_date
                order['valid_until'] = new_valid_until

                # FIX: Preserve actual holding quantity for the sell/holding order
                order['buy_quantity'] = buy_quantity

                # Update TP/SL if applicable
                if '触发止盈' in trigger_condition and '触发止损' in trigger_condition:
                    profit_price = trigger_condition.split(',')[0].split('>=')[1].replace('元(触发止盈)', '')
                    lose_price = trigger_condition.split(',')[1].split('<=')[1].replace('元(触发止损)', '')

                    # Increase TP by 10% (let winners run more)
                    profit_price = round(float(profit_price) * 1.10, 2)
                    # Re-pick SL widening (gated by SL_WITH_RE_PICK env var)
                    # Default false = SL frozen (aligned to .env; part of the shipped
                    # 139.04%/137.55% config). true widens SL 0.5%/re-pick, capped 6%.
                    _sl_with_repick = os.getenv('SL_WITH_RE_PICK', 'false').lower() in ('true', '1', 'yes')
                    if _sl_with_repick:
                        # Each re-pick drops SL by SL_WIDEN_STEP of entry price (capped at 6%).
                        # Re-picked = CANSLIM confirms quality → give more room.
                        # Not re-picked = SL stays tight → cut fast.
                        _entry_price = None
                        cursor.execute(
                            "SELECT cost_basis_diluted FROM holding_stocks WHERE code=? AND user_id=?",
                            (order['symbol'], user_id)
                        )
                        _row = cursor.fetchone()
                        if _row and _row[0]:
                            _entry_price = float(_row[0])
                        if _entry_price:
                            _widen_step = float(os.getenv('SL_WIDEN_STEP', '0.005'))
                            _widen_after = int(os.getenv('SL_WIDEN_AFTER', '2'))
                            _max_sl_pct = 0.06   # cap at 6% below entry
                            _init_sl_pct = regime_data.get('stop_loss_pct', 0.025)
                            # Compute re-picks so far from SL drift
                            _expected_init = _entry_price * (1 - _init_sl_pct)
                            _re_picks = max(0, round((_expected_init - float(lose_price)) / (_entry_price * _widen_step)))
                            if _re_picks >= _widen_after:
                                _new_sl = float(lose_price) - _entry_price * _widen_step
                                _min_sl = _entry_price * (1 - _max_sl_pct)
                                lose_price = max(_new_sl, _min_sl)
                            else:
                                lose_price = float(lose_price)
                        else:
                            lose_price = float(lose_price)
                    else:
                        # SL frozen — keep original (no widening on re-pick)
                        lose_price = float(lose_price)

                    reason_of_ending = ''
                    trigger_condition = f'股价>={profit_price:.2f}元(触发止盈),股价<={lose_price:.2f}元(触发止损)'

                    cursor.execute("""
                        UPDATE smart_orders
                        SET trigger_condition=?, reason_of_ending=?, last_updated=?
                        WHERE id=? AND user_id=?
                    """, (trigger_condition, reason_of_ending, convert_to_datetime(this_date), id, user_id))
                    order['sell_take_profit_price'] = round(profit_price, 2)
                    order['sell_stop_loss_price'] = round(lose_price, 2)

            # find the order in data['smart_orders'] and update it.
            for i, existing_order in enumerate(data['smart_orders']):
                if existing_order['symbol'] == order['symbol']:
                    data['smart_orders'][i] = order
                    break

        # Finally, append any recovered orders that aren't already in data['smart_orders']
        data_keys = [ o['symbol'] for o in data['smart_orders']]
        for rec_order in recovered_orders_list:
            if rec_order['symbol'] not in data_keys:
                data['smart_orders'].append(rec_order)

    with open(smart_output_file, 'w') as f:
        json.dump(data, f)
    logger.info(f"Added {added_orders}, adjusted {adjusted_orders}, previous {prev_orders}, recovered {len(recovered_orders_list)} smart orders in db.")
    return smart_output_file


def execute_buy_order(user_id: int, symbol: str, name: str,
                     buy_price: float, quantity: int,
                     take_profit: float, stop_loss: float,
                     transaction_date: str, order_number: str,
                     holding_days: int = 4,
                     prev_close: float | None = None) -> bool:
    """
    Execute buy order following T+1 rules and update database.

    Args:
        user_id: User ID
        symbol: Stock code
        name: Stock name
        buy_price: Actual buy price
        quantity: Buy quantity
        transaction_date: Trading date (YYYYMMDD)
        order_number: Order number
        holding_days: Max holding days for this order
        prev_close: The day's previous close, for the price-limit board rule. Pass it: without it the
            board guard cannot fire, and a fill printed at the limit-up (no sellers) would be booked.

    Returns:
        bool: True if successful
    """
    # A BUY needs a seller at buy_price. At the limit-up there are none. The engine's caller already
    # refuses a limit-up session before creating the order; this makes the invariant hold at the fill
    # itself, so no call site can book an impossible buy by forgetting the earlier check.
    impossible = fill_block_reason('buy', buy_price, prev_close, symbol)
    if impossible and board_guard_enabled():
        logger.warning(f"Cannot buy {symbol} on {transaction_date}: {impossible}")
        return False

    has_exceptions = True
    if BUY_SLIPPAGE > 0 and buy_price:
        # Buy-side slippage: you pay up versus the price the model saw. Applied to the fill so the
        # cost basis, the P&L and the cash all reflect it.
        buy_price = round(buy_price * (1.0 + BUY_SLIPPAGE), 4)
    with DB.cursor() as cursor:
        # Calculate transaction costs
        amount = buy_price * quantity
        commission = amount * COMMISSION
        commission = max(commission, 5.0)  # Minimum 5 yuan
        tax = 0.0  # No tax on buy
        net_amount = amount + commission

        # Insert into transactions table
        cursor.execute("""
            INSERT INTO transactions (
                user_id, code, name, transaction_type, transaction_date,
                price, quantity, amount, commission, tax, net_amount,
                notes
            ) VALUES (?, ?, ?, 'buy', ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            user_id, symbol, name, convert_to_datetime(transaction_date),
            buy_price, quantity, amount, commission, tax, net_amount,
            f'Order {order_number} executed'
        ))

        # Check if stock already exists in holding_stocks
        cursor.execute("""
            SELECT holdings, cost_basis_total, available_shares
            FROM holding_stocks
            WHERE code = ? AND user_id = ?
        """, (symbol, user_id))
        existing = cursor.fetchone()
        if existing:
            # Update existing holding
            old_holdings, old_cost_total, old_available = existing
            new_holdings = old_holdings + quantity
            new_cost_total = old_cost_total + net_amount
            new_cost_basis = new_cost_total / new_holdings if new_holdings > 0 else 0.0

            # T+1 rule: today's purchase not available until next trading day
            # available_shares remains unchanged
            cursor.execute("""
                UPDATE holding_stocks
                SET holdings = ?,
                    cost_basis_diluted = ?,
                    cost_basis_total = ?,
                    market_value = ?,
                    last_updated = ?
                WHERE code = ? AND user_id = ?
            """, (
                new_holdings, new_cost_basis, new_cost_total,
                new_holdings * buy_price, convert_to_datetime(transaction_date),
                symbol, user_id
            ))
        else:
            # Insert new holding
            cursor.execute("""
                INSERT INTO holding_stocks (
                    user_id, code, name, current_price, holdings,
                    cost_basis_diluted, cost_basis_total, market_value,
                    available_shares, last_updated
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                user_id, symbol, name, buy_price, quantity,
                net_amount / quantity, net_amount, buy_price * quantity,
                0,  # T+1: not available today
                convert_to_datetime(transaction_date)
            ))

        # Update smart order status
        cursor.execute("""
            UPDATE smart_orders
            SET status = 'completed',
                reason_of_ending = 'buy_order_filled',
                last_updated = ?
            WHERE order_number = ?
        """, (convert_to_datetime(transaction_date), order_number))
        logger.info(f"✓ Buy order executed: {symbol} x{quantity} @ ¥{buy_price}")

        # NOTE: With valid_until=today design, TP/SL orders for holdings
        # are created fresh each day during pre-market by
        # create_smart_orders_from_picks(). No auto-creation here.
        has_exceptions = False

    if has_exceptions:
        logger.error(f"Failed to execute buy order for {symbol}")
        return False
    return True


def execute_sell_order(user_id: int, symbol: str, name: str,
                      sell_price: float, quantity: int,
                      transaction_date: str, order_number: str,
                      reason: str = 'take_profit',
                      prev_close: float | None = None) -> bool:
    """
    Execute sell order following T+1 rules and update database.

    Args:
        user_id: User ID
        symbol: Stock code
        name: Stock name
        sell_price: Actual sell price
        quantity: Sell quantity
        transaction_date: Trading date (YYYYMMDD)
        order_number: Order number
        reason: Reason for selling ('take_profit', 'stop_loss', 'manual')
        prev_close: The day's previous close, for the price-limit board rule. Pass it: without it
            the board guard cannot fire, and a fill at the limit-down (no buyers) would be booked.

    Returns:
        bool: True if successful
    """
    # A SELL needs a buyer at sell_price. At the limit-down there are none, so the exit is impossible
    # regardless of what triggered it — the position is trapped for the session and carried. Checked
    # at the fill PRICE, so a branch that books the open/close at the limit-down is refused while a
    # take-profit the stock reached later that same session still fills.
    impossible = fill_block_reason('sell', sell_price, prev_close, symbol)
    if impossible and board_guard_enabled():
        logger.warning(f"Cannot sell {symbol} on {transaction_date} ({reason}): {impossible} "
                       f"— position carried to the next session.")
        return False

    has_exceptions = True
    with DB.cursor() as cursor:
        # Get current holding
        cursor.execute("""
            SELECT holdings, available_shares, cost_basis_diluted, cost_basis_total
            FROM holding_stocks
            WHERE code = ? AND user_id = ?
        """, (symbol, user_id))

        holding = cursor.fetchone()
        if not holding:
            logger.warning(f"No holding found for {symbol}")
            return False

        holdings, available_shares, cost_basis_diluted, cost_basis_total = holding

        # T+1 check: can only sell available shares
        if available_shares < quantity:
            logger.warning(f"Insufficient available shares for {symbol}: need {quantity}, have {available_shares}")
            return False

        # Calculate transaction costs
        # V2: Apply sell-side slippage (reduces effective sell price)
        gross_amount = sell_price * quantity
        slippage_deduction = gross_amount * SELL_SLIPPAGE
        amount = gross_amount - slippage_deduction
        commission = amount * COMMISSION
        commission = max(commission, 5.0)  # Minimum 5 yuan
        tax = amount * TAX
        net_amount = amount - commission - tax

        # Calculate P&L
        cost_basis = cost_basis_diluted * quantity
        pnl = net_amount - cost_basis
        pnl_percent = (pnl / cost_basis) * 100 if cost_basis > 0 else 0

        # Insert into transactions table
        cursor.execute("""
            INSERT INTO transactions (
                user_id, code, name, transaction_type, transaction_date,
                price, quantity, amount, commission, tax, net_amount,
                notes
            ) VALUES (?, ?, ?, 'sell', ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            user_id, symbol, name, convert_to_datetime(transaction_date),
            sell_price, quantity, amount, commission, tax, net_amount,
            f'Order {order_number} executed: {reason}, P&L: ¥{pnl:.2f} ({pnl_percent:.2f}%)'
        ))

        # Update holding_stocks
        new_holdings = holdings - quantity
        new_available = available_shares - quantity

        if new_holdings <= 0:
            # All sold - remove from holding_stocks
            cursor.execute("""
                DELETE FROM holding_stocks
                WHERE code = ? AND user_id = ?
            """, (symbol, user_id))
            logger.info(f"✓ Position closed: {symbol}")
        else:
            # Partial sell - update holding_stocks
            new_cost_total = cost_basis_total - (cost_basis_diluted * quantity)
            new_market_value = new_holdings * sell_price

            cursor.execute("""
                UPDATE holding_stocks
                SET holdings = ?,
                    available_shares = ?,
                    cost_basis_total = ?,
                    market_value = ?,
                    last_updated = ?
                WHERE code = ? AND user_id = ?
            """, (
                new_holdings, new_available, new_cost_total, new_market_value,
                convert_to_datetime(transaction_date), symbol, user_id
            ))
            logger.info(f"✓ Partial sell: {symbol} x{quantity}, remaining {new_holdings}")

        # Update smart order status
        cursor.execute("""
            UPDATE smart_orders
            SET status = 'completed',
                reason_of_ending = ? || ', ' || COALESCE(reason_of_ending, ''),
                last_updated = ?
            WHERE code = ? AND user_id = ? AND status = 'running'
        """, (reason, convert_to_datetime(transaction_date), symbol, user_id))

        logger.info(f"✓ Sell order executed: {symbol} x{quantity} @ ¥{sell_price}, P&L: ¥{pnl:.2f}")
        has_exceptions = False
    if has_exceptions:
        logger.error(f"Failed to execute sell order for {symbol}")
        return False
    return True

def update_available_shares_for_new_day(date: str, user_id: int = 1) -> int:
    """
    Update available_shares at the start of new trading day (T+1 becomes available).

    Args:
        date: Current trading date (YYYY-MM-DD)
        user_id: User ID

    Returns:
        int: Number of holdings updated
    """
    updated = 0
    date = calendar.get_trading_days_before(date, 1)
    with DB.cursor() as cursor:
        # Make all holdings = available_shares (T+1 period passed)
        cursor.execute("""
            UPDATE holding_stocks
            SET available_shares = holdings,
                last_updated = ?
            WHERE user_id = ? AND available_shares < holdings
        """, (convert_to_datetime(date), user_id))
        updated = cursor.rowcount
        logger.info(f"Updated {updated} holdings: T+1 shares now available")
    return updated


class OrderAnalyzer:
    """Analyze smart order execution and performance with T+1 compliance."""

    def __init__(self, smart_orders_file: str, user_id: int = 1):
        """Initialize with smart orders JSON file."""

        self.user_id = user_id
        with open(smart_orders_file, 'r') as f:
            self.smart_orders_data = json.load(f)
        self.target_date = self.smart_orders_data['target_trading_date']
        self.market_pattern = self.smart_orders_data['market_pattern']
        self.strategy_config = self.smart_orders_data.get('strategy_config', {})
        self.orders = self.smart_orders_data['smart_orders']
        self.regime_data = self.smart_orders_data.get('regime_data', {})
        self.holding_days = self.regime_data.get('max_hold_days', 4)

    def get_market_data(self, symbol: str, date: str) -> Optional[pd.Series]:
        """Get OHLCV data for a symbol on a specific date."""

        try:
            # Get data for the date and a few days before for context
            start_date = calendar.get_trading_days_before(date, 5)
            df = data_provider.get_stock_data(symbol, start_date, date)
            if df.empty:
                logger.warning(f"No data found for {symbol} on {date}")
                return None
            # Get the last row (target date)
            return df.iloc[-1]
        except Exception as e:
            logger.error(f"Error fetching data for {symbol}: {e}")
            return None

    def get_market_data_df(self, symbol: str, date: str) -> Optional[pd.DataFrame]:
        """Get multi-day OHLCV DataFrame for ER calculation (needs 14+ days)."""
        try:
            start_date = calendar.get_trading_days_before(date, 20)
            df = data_provider.get_stock_data(symbol, start_date, date)
            if df.empty:
                return None
            return df
        except Exception:
            return None

    def check_order_execution(self, order: Dict, market_data: Optional[pd.Series],
                             date: str) -> Dict[str, Any]:
        """
        Check if an order would have been executed based on market data with T+1 compliance.

        Args:
            order: Order dictionary
            market_data: Market OHLCV data
            date: Current trading date (YYYY-MM-DD)
            user_id: User ID

        Returns:
            Dict with execution results
        """
        if market_data is None:
            return {
                'executed': False,
                'reason': 'No market data available'
            }

        symbol = order['symbol']
        name = order['name']
        order['buy_price']          # backtest/cli.py no-rsi-rule, set to open_price
        _current_price = order['current_price']  # prev_close_price
        take_profit = order['sell_take_profit_price']
        stop_loss = order['sell_stop_loss_price']
        quantity = order['buy_quantity']
        if quantity <= 0:
            return {
                'executed': False,
                'reason': 'Quantity is 0 or negative'
            }
        order_number = order.get('order_number', f"ORD_{date}_{symbol}_{self.user_id}")

        # Get market prices
        open_price = float(market_data['open'])
        high_price = float(market_data['high'])
        low_price = float(market_data['low'])
        close_price = float(market_data['close'])
        prev_close = float(market_data['pre_close'])

        holding = ()
        with DB.cursor() as cursor:
            # Check if we already hold this stock
            cursor.execute("""
                SELECT holdings, available_shares, cost_basis_diluted, last_updated
                FROM holding_stocks
                WHERE code = ? AND user_id = ?
            """, (symbol, self.user_id))
            holding = cursor.fetchone()

        # T+1 Rule: Can only sell if stock was purchased BEFORE today
        can_sell_today = False
        if holding:
            holdings, available_shares, cost_basis, last_updated = holding

            # Fetch TRUE purchase date from transactions table to calculate exact holding days
            purchase_date = None
            with DB.cursor() as cursor:
                cursor.execute("""
                    SELECT MAX(transaction_date) FROM transactions
                    WHERE code=? AND user_id=? AND transaction_type='sell'
                """, (symbol, self.user_id))
                last_sell = cursor.fetchone()[0]
                if last_sell:
                    cursor.execute("""
                        SELECT MIN(transaction_date) FROM transactions
                        WHERE code=? AND user_id=? AND transaction_type='buy' AND transaction_date > ?
                    """, (symbol, self.user_id, last_sell))
                else:
                    cursor.execute("""
                        SELECT MIN(transaction_date) FROM transactions
                        WHERE code=? AND user_id=? AND transaction_type='buy'
                    """, (symbol, self.user_id))
                p_date = cursor.fetchone()[0]
                if p_date:
                    purchase_date = convert_trade_date(p_date)

            if not purchase_date:
                purchase_date = convert_trade_date(last_updated)

            can_sell_today = available_shares > 0 and purchase_date < date
            if can_sell_today:
                # PRICE-LIMIT BOARD GUARD — a sealed limit-down board traps the position: there are
                # no buyers, so no exit exists at ANY trigger price. Shared with the BUY guard and
                # with the live path (backtest/utils/limit_board.py); the legacy inline check used a
                # hardcoded 10%/20% band and so mis-banded 689 STAR and 30% 北交所 names.
                if board_guard_enabled():
                    _board_s = board_state(open_price, high_price, low_price, prev_close, symbol)
                    _sell_block = sell_block_reason(_board_s)
                    if _sell_block:
                        logger.warning(f"Stock {symbol} {date}: limit board {_board_s} — {_sell_block}")
                        return {
                            'executed': False,
                            'reason': f'limit board ({_board_s}): {_sell_block}',
                            'market_summary': {
                                'prev_close': prev_close,
                                'open': open_price,
                                'high': high_price,
                                'low': low_price,
                                'close': close_price
                            }
                        }
                else:
                    # REAL-WORLD FIX: Cannot sell if stock is locked at limit down all day
                    is_wide = symbol.startswith('3') or symbol.startswith('688')
                    limit_down_price = round(prev_close * (0.80 if is_wide else 0.90), 2)
                    if high_price <= limit_down_price:
                        logger.warning(f"Stock {symbol} locked at limit down {limit_down_price} all day. Cannot sell.")
                        return {
                            'executed': False,
                            'reason': 'locked_limit_down',
                            'market_summary': {
                                'prev_close': prev_close,
                                'open': open_price,
                                'high': high_price,
                                'low': low_price,
                                'close': close_price
                            }
                        }

                # Check sell triggers (take-profit or stop-loss)
                tp_hit = high_price >= take_profit
                sl_hit = low_price <= stop_loss

                # Pre-open gap exit. Today's auction print (the open) is the first price on offer:
                # if the position is already at/below its stop — or within GAP_EXIT_NEAR_PCT of it —
                # exit HERE, at that print, whether or not the session later trades back through the
                # trigger. Waiting only risks filling lower, and the stop's trigger price is fiction
                # once the market has opened past it. An open at the limit-down asks for the same
                # exit and cannot get it (no buyers): the reason says so and fill_block_reason
                # enforces it, so the position carries instead of booking an impossible fill.
                gap_exit = None
                if gap_exit_enabled() and '_expired' not in name:
                    gap_exit = gap_exit_reason(open_price, stop_loss, prev_close, symbol)
                    if gap_exit:
                        logger.info(f"Order {order_number} for {symbol}: {gap_exit}")

                if tp_hit or sl_hit or '_expired' in name or gap_exit:
                    if '_expired' in name:
                        logger.info(f"Order {order_number} for {symbol} is expired, force sell today.")
                        sell_price = open_price
                        reason = 'order_expired_before_sell'
                    else:
                        # The 09:25 auction price is the reference. If the market opens through the
                        # trigger, that open IS the executable price — a stop at 97 does not fill at
                        # 97 when the stock opens at 90, and a take-profit at 105 does not fill at
                        # 105 when it opens at 112. SELL_AT_OPEN_WHEN_GAPPED=0 restores the legacy
                        # trigger-price fill (optimistic: it books a price the market had left).
                        _at_open = os.getenv('SELL_AT_OPEN_WHEN_GAPPED')
                        if _at_open is None:
                            # legacy key, explicit 'false' keeps the old behaviour
                            _at_open = 'false' if os.getenv('SELL_OPEN_PRICE', '').strip().lower() == 'false' else 'true'
                        gapped_fill_at_open = _at_open.strip().lower() not in ('false', '0', 'no')
                        if gapped_fill_at_open:
                            if open_price >= take_profit:
                                sell_price = open_price
                                reason = 'take_profit (gap up)'
                            elif gap_exit:
                                sell_price = open_price
                                reason = 'gap_exit'
                            elif open_price <= stop_loss:
                                sell_price = open_price
                                reason = 'stop_loss (gap down)'
                            else:
                                sell_price = take_profit if tp_hit else stop_loss
                                reason = 'take_profit' if tp_hit else 'stop_loss'
                        else:
                            # legacy behaviour
                            sell_price = take_profit if tp_hit else stop_loss
                            reason = 'take_profit' if tp_hit else 'stop_loss'

                    success = execute_sell_order(
                        self.user_id, symbol, name, sell_price,
                        min(available_shares, quantity), date,
                        order_number, reason, prev_close=prev_close
                    )
                    if success:
                        # Calculate P&L
                        cost = cost_basis * quantity
                        exit_value = sell_price * quantity
                        pnl = exit_value - cost
                        pnl_pct = (pnl / cost) * 100 if cost > 0 else 0.0
                        return {
                            'executed': True,
                            'action': 'sell',
                            'buy_fill_price': cost_basis,
                            'exit_price': sell_price,
                            'exit_reason': reason,
                            'quantity': quantity,
                            'cost_basis': cost,
                            'exit_value': exit_value,
                            'pnl': pnl,
                            'pnl_pct': pnl_pct,
                            't1_restriction': False,
                            'purchase_date': purchase_date,
                            'holding_days': calendar.get_trading_days_between(purchase_date, date),
                            'market_summary': {
                                'prev_close': prev_close,
                                'open': open_price,
                                'high': high_price,
                                'low': low_price,
                                'close': close_price,
                                'turnover_rate': float(market_data.get('turnover_rate', 0))
                            }
                        }
                    else:
                        return {
                            'executed': False,
                            'reason': 'Sell order execution failed'
                        }

                # Calculate holding days once for use in multiple checks
                # get_trading_days_between returns a list of dates, so take len()
                holding_days_val = len(calendar.get_trading_days_between(purchase_date, date))

                # Early Weakness Cut (T+1 Protection)
                # If stock shows significant weakness on the first sellable day (T+1), cut immediately.
                if holding_days_val == 2:
                    current_gap_pct = ((open_price - prev_close) / prev_close) * 100
                    current_close_pct = ((close_price - prev_close) / prev_close) * 100

                    # 1. Gap Down Cut: Open < early-cut gap threshold (default -4.0%).
                    # Regime-specific first: EARLY_CUT_GAP_PCT_<REGIME> -> EARLY_CUT_GAP_PCT -> default.
                    # Unset everywhere = byte-identical to the previous behaviour.
                    _cut_gap = float(os.getenv(f'EARLY_CUT_GAP_PCT_{str(self.market_pattern).upper()}',
                                               os.getenv('EARLY_CUT_GAP_PCT', '-4.0')))
                    if current_gap_pct < _cut_gap:
                        logger.info(f"Early Weakness Cut (Gap Down) triggered for {symbol}: Gap {current_gap_pct:.2f}% < {_cut_gap}%")
                        sell_price = open_price # Sell at Open
                        reason = 'early_cut_gap'

                        success = execute_sell_order(
                            self.user_id, symbol, name, sell_price,
                            min(available_shares, quantity), date,
                            order_number, reason, prev_close=prev_close
                        )
                        if success:
                            cost = cost_basis * quantity
                            exit_value = sell_price * quantity
                            pnl = exit_value - cost
                            pnl_pct = (pnl / cost) * 100 if cost > 0 else 0.0
                            return {
                                'executed': True,
                                'action': 'sell',
                                'buy_fill_price': cost_basis,
                                'exit_price': sell_price,
                                'exit_reason': reason,
                                'quantity': quantity,
                                'cost_basis': cost,
                                'exit_value': exit_value,
                                'pnl': pnl,
                                'pnl_pct': pnl_pct,
                                't1_restriction': False,
                                'purchase_date': purchase_date,
                                'holding_days': holding_days_val,
                                'market_summary': {
                                    'prev_close': prev_close,
                                    'open': open_price,
                                    'high': high_price,
                                    'low': low_price,
                                    'close': close_price,
                                    'turnover_rate': float(market_data.get('turnover_rate', 0))
                                }
                            }

                    # 2. Intraday Drop Cut: Close < early-cut close threshold (default -5.0%).
                    # Regime-specific first: EARLY_CUT_CLOSE_PCT_<REGIME> -> EARLY_CUT_CLOSE_PCT -> default.
                    _cut_close = float(os.getenv(f'EARLY_CUT_CLOSE_PCT_{str(self.market_pattern).upper()}',
                                                 os.getenv('EARLY_CUT_CLOSE_PCT', '-5.0')))
                    if current_close_pct < _cut_close:
                        logger.info(f"Early Weakness Cut (Big Drop) triggered for {symbol}: Close {current_close_pct:.2f}% < {_cut_close}%")
                        sell_price = close_price # Sell at Close
                        reason = 'early_cut_drop'

                        success = execute_sell_order(
                            self.user_id, symbol, name, sell_price,
                            min(available_shares, quantity), date,
                            order_number, reason, prev_close=prev_close
                        )
                        if success:
                            cost = cost_basis * quantity
                            exit_value = sell_price * quantity
                            pnl = exit_value - cost
                            pnl_pct = (pnl / cost) * 100 if cost > 0 else 0.0
                            return {
                                'executed': True,
                                'action': 'sell',
                                'buy_fill_price': cost_basis,
                                'exit_price': sell_price,
                                'exit_reason': reason,
                                'quantity': quantity,
                                'cost_basis': cost,
                                'exit_value': exit_value,
                                'pnl': pnl,
                                'pnl_pct': pnl_pct,
                                't1_restriction': False,
                                'purchase_date': purchase_date,
                                'holding_days': holding_days_val,
                                'market_summary': {
                                    'prev_close': prev_close,
                                    'open': open_price,
                                    'high': high_price,
                                    'low': low_price,
                                    'close': close_price,
                                    'turnover_rate': float(market_data.get('turnover_rate', 0))
                                }
                            }

                # Strict Max-Hold Close to avoid Unrealized P&L
                # Force sell at Market Close when the position has been held for
                # MAX_HOLD trading days AFTER entry (buy day = day 0), so a cap
                # of N sells on the Nth trading day after buying — not on T+1,
                # which inclusive counting used to trigger. (T+1 protection above
                # uses inclusive holding_days_val == 2 on purpose; this uses the
                # exclusive count.)
                hold_days_after = max(0, holding_days_val - 1)
                # '>' not '>=': a cap of N lets the position hold N full trading
                # days after entry, then liquidates on the FOLLOWING session
                # (buy 08-11, cap 2 -> hold 08-12 & 08-13, sell 08-14).
                if hold_days_after > self.holding_days:
                    logger.info(f"Strict Max-Hold Close triggered for {symbol}: held {hold_days_after} days after entry")
                    sell_price = close_price
                    reason = 'strict_max_hold_close'

                    success = execute_sell_order(
                        self.user_id, symbol, name, sell_price,
                        min(available_shares, quantity), date,
                        order_number, reason, prev_close=prev_close
                    )
                    if success:
                        cost = cost_basis * quantity
                        exit_value = sell_price * quantity
                        pnl = exit_value - cost
                        pnl_pct = (pnl / cost) * 100 if cost > 0 else 0.0
                        return {
                            'executed': True,
                            'action': 'sell',
                            'buy_fill_price': cost_basis,
                            'exit_price': sell_price,
                            'exit_reason': reason,
                            'quantity': quantity,
                            'cost_basis': cost,
                            'exit_value': exit_value,
                            'pnl': pnl,
                            'pnl_pct': pnl_pct,
                            't1_restriction': False,
                            'purchase_date': purchase_date,
                            'holding_days': holding_days_val,
                            'market_summary': {
                                'prev_close': prev_close,
                                'open': open_price,
                                'high': high_price,
                                'low': low_price,
                                'close': close_price,
                                'turnover_rate': float(market_data.get('turnover_rate', 0))
                            }
                        }

                # Check for Stagnation Cut
                # Trigger: Held >= half holding period AND Return < 1% (only cut flat/losing)
                # Action: Sell at CLOSE price
                current_return_pct = ((close_price - cost_basis) / cost_basis) * 100
                stagnation_days = max(3, self.holding_days // 2 + 1)
                if holding_days_val >= stagnation_days and current_return_pct < float(os.getenv('STAGNATION_CUT_LIMIT', '1.0')):
                    logger.info(f"Stagnation Cut triggered for {symbol}: held {holding_days_val} days, return {current_return_pct:.2f}%")
                    sell_price = close_price
                    reason = 'stagnation_cut'

                    success = execute_sell_order(
                        self.user_id, symbol, name, sell_price,
                        min(available_shares, quantity), date,
                        order_number, reason, prev_close=prev_close
                    )
                    if success:
                        cost = cost_basis * quantity
                        exit_value = sell_price * quantity
                        pnl = exit_value - cost
                        pnl_pct = (pnl / cost) * 100 if cost > 0 else 0.0
                        return {
                            'executed': True,
                            'action': 'sell',
                            'buy_fill_price': cost_basis,
                            'exit_price': sell_price,
                            'exit_reason': reason,
                            'quantity': quantity,
                            'cost_basis': cost,
                            'exit_value': exit_value,
                            'pnl': pnl,
                            'pnl_pct': pnl_pct,
                            't1_restriction': False,
                            'purchase_date': purchase_date,
                            'holding_days': holding_days_val,
                            'market_summary': {
                                'prev_close': prev_close,
                                'open': open_price,
                                'high': high_price,
                                'low': low_price,
                                'close': close_price,
                                'turnover_rate': float(market_data.get('turnover_rate', 0))
                            }
                        }

                # Check for ER Trend Exit (Kaufman Efficiency Ratio)
                # Trigger: ER > 0.7 AND stock in profit > 3% AND price rising AND held >= 2 days
                # Rationale: Stock has entered efficient uptrend — lock profits before reversal
                er_exit_enabled = os.getenv('ER_EXIT_ENABLED', 'true').lower() in ('true', '1', 'yes')
                if er_exit_enabled and holding_days_val >= 2 and current_return_pct > 3.0:
                    market_df = self.get_market_data_df(symbol, date)
                    if market_df is not None and len(market_df) >= 15:
                        er_val = kaufman_efficiency_ratio(market_df['close'].astype(float))
                        if not pd.isna(er_val) and er_val > 0.7 and close_price > prev_close:
                            logger.info(f"ER Trend Exit triggered for {symbol}: ER={er_val:.3f}, return={current_return_pct:.2f}%, held {holding_days_val}d")
                            sell_price = close_price
                            reason = 'er_trend_exit'

                            success = execute_sell_order(
                                self.user_id, symbol, name, sell_price,
                                min(available_shares, quantity), date,
                                order_number, reason, prev_close=prev_close
                            )
                            if success:
                                cost = cost_basis * quantity
                                exit_value = sell_price * quantity
                                pnl = exit_value - cost
                                pnl_pct = (pnl / cost) * 100 if cost > 0 else 0.0
                                return {
                                    'executed': True,
                                    'action': 'sell',
                                    'buy_fill_price': cost_basis,
                                    'exit_price': sell_price,
                                    'exit_reason': reason,
                                    'quantity': quantity,
                                    'cost_basis': cost,
                                    'exit_value': exit_value,
                                    'pnl': pnl,
                                    'pnl_pct': pnl_pct,
                                    't1_restriction': False,
                                    'purchase_date': purchase_date,
                                    'holding_days': holding_days_val,
                                    'market_summary': {
                                        'prev_close': prev_close,
                                        'open': open_price,
                                        'high': high_price,
                                        'low': low_price,
                                        'close': close_price,
                                        'turnover_rate': float(market_data.get('turnover_rate', 0))
                                    }
                                }

                # Holding continues - Update Trailing Stop.
                # TRAILING_STOP_ENABLED=false keeps the initial stop: the trailing ladder locks
                # 0.5-16% of profit the moment the day's HIGH clears it, so a position opened for a
                # multi-session hold is stopped out at break-even on the first green day (that is
                # what made the "hold 5 sessions" arm exit after one: 20 STOP_LOSS exits at
                # exactly the entry price).
                if os.getenv('TRAILING_STOP_ENABLED', 'true').strip().lower() in ('false', '0', 'no'):
                    new_stop_loss, reason = stop_loss, 'trailing_disabled'
                else:
                    new_stop_loss, reason = calculate_trailing_stop(
                        entry_price=cost_basis,
                        current_price=high_price,
                        initial_stop_loss=stop_loss
                    )

                if new_stop_loss > stop_loss:
                    # Update smart order with new stop loss
                    with DB.cursor() as cursor:
                        trigger_condition = f'股价>={take_profit:.2f}元(触发止盈),股价<={new_stop_loss:.2f}元(触发止损)'
                        cursor.execute("""
                            UPDATE smart_orders
                            SET trigger_condition = ?,
                                last_updated = ?
                            WHERE order_number = ?
                        """, (trigger_condition, convert_to_datetime(date), order_number))
                    logger.info(f"Updated trailing stop for {symbol}: {stop_loss} -> {new_stop_loss} ({reason})")

                return {
                    'executed': True,
                    'action': 'hold',
                    'exit_reason': 'held',
                    'exit_price': close_price,
                    't1_restriction': False,
                    'purchase_date': purchase_date,
                    'unrealized_pnl': (close_price - cost_basis) * holdings,
                    'unrealized_pnl_pct': ((close_price - cost_basis) / cost_basis) * 100,
                    'market_summary': {
                        'prev_close': prev_close,
                        'open': open_price,
                        'high': high_price,
                        'low': low_price,
                        'close': close_price
                    }
                }
            else:
                # T+1 restriction: bought today, cannot sell
                return {
                    'executed': True,
                    'action': 'hold',
                    'exit_reason': 'held_t1',
                    'exit_price': close_price,
                    't1_restriction': True,
                    'purchase_date': purchase_date,
                    'unrealized_pnl': (close_price - cost_basis) * holdings,
                    'unrealized_pnl_pct': ((close_price - cost_basis) / cost_basis) * 100,
                    'market_summary': {
                        'prev_close': prev_close,
                        'open': open_price,
                        'high': high_price,
                        'low': low_price,
                        'close': close_price
                    }
                }

        # add gap‑up + fade filters ...
        gap = (open_price - prev_close) / prev_close if prev_close > 0 else 0.0
        if gap > 0.05:
            #return {"executed": False, "reason": f"gap_up_filter: {gap:.2%}, {prev_close}, {open_price}"}
            pass
        if open_price > prev_close * 1.03 and close_price < open_price:
            #return {"executed": False, "reason": f"gap_up_fade_filter: {(open_price/prev_close):.2%}, {prev_close}, {open_price}, {close_price}"}
            pass

        # PRICE-LIMIT BOARD GUARD — see backtest/utils/limit_board.py.
        # Legacy behaviour refused only a limit-UP open, with a hardcoded 10%/20% band, which
        # missed two real cases: a crash open AT limit-down (a knife-catch the pick's momentum
        # premise never contemplated) and the 30% 北交所 / 689 STAR bands. LIMIT_BOARD_GUARD=0
        # restores the legacy behaviour exactly, for an A/B against a pinned run.
        if board_guard_enabled():
            _board = board_state(open_price, high_price, low_price, prev_close, symbol)
            _board_block = buy_block_reason(_board)
            if _board_block:
                logger.info(f"Skip BUY {symbol} {date}: limit board {_board} — {_board_block}")
                return {
                    'executed': False,
                    'reason': f'limit board ({_board}): {_board_block}',
                    'market_summary': {
                        'prev_close': prev_close,
                        'open': open_price,
                        'high': high_price,
                        'low': low_price,
                        'close': close_price
                    }
                }
        else:
            # REAL-WORLD FIX: Filter out impossible limit-up opens (retail cannot reliably buy a limit-up open)
            is_wide = symbol.startswith('3') or symbol.startswith('688')
            limit_up_price = round(prev_close * (1.20 if is_wide else 1.10), 2)
            if open_price >= limit_up_price:
                return {
                    'executed': False,
                    'reason': f'Open price {open_price} hit limit up {limit_up_price}',
                    'market_summary': {
                        'prev_close': prev_close,
                        'open': open_price,
                        'high': high_price,
                        'low': low_price,
                        'close': close_price
                    }
                }

        # REGIME OPEN-GAP RISK CONTROL (mirrors trading/pre_market_run.py):
        # if the day opens more than max_open_gap_pct above prev close (per
        # regime, env-overridable via MAX_GAP_{REGIME}), the pre-market BUY is
        # skipped — the real flow refuses to chase extreme gap-ups. This keeps
        # the backtest fill model aligned with live pre_market_run behavior.
        _gap_regime = 'NORMAL'
        try:
            _gap_regime = _detect_market_regime_cached(date.replace('-', '')).get('regime', 'normal').upper()
            _gap_env = os.getenv(f'MAX_GAP_{_gap_regime}')
            if _gap_env is not None:
                _gap_cap = float(_gap_env)
            else:
                try:
                    _gap_cap = float(_detect_market_regime_cached(date.replace('-', '')).get('max_open_gap_pct', 0.05))
                except Exception:
                    _gap_cap = 0.05
        except Exception:
            _gap_cap = 0.05
        if prev_close > 0:
            open_gap = (open_price - prev_close) / prev_close
            if open_gap > _gap_cap:
                return {
                    'executed': False,
                    'reason': f'Open gap {open_gap:.1%} exceeds regime cap {_gap_cap:.1%} ({_gap_regime})',
                    'market_summary': {
                        'prev_close': prev_close,
                        'open': open_price,
                        'high': high_price,
                        'low': low_price,
                        'close': close_price
                    }
                }

        # Calculate actual fill price based on per-regime BALANCE_PRICE_RATIO
        # REGIME-ADAPTIVE: each market regime can carry its own BUY fill ratio
        # (0 = open-fill, <1 = limit between open and target). Bull/normal -> 0
        # (ride momentum gaps); bear -> e.g. 0.2 (avoid overpay into whipsaw).
        # Override per-regime via BUY_RATIO_{BULL,NORMAL,VOLATILE,BEAR}; falls back
        # to global BALANCE_PRICE_RATIO (backward compatible).
        try:
            _regime_now = _detect_market_regime_cached(date.replace('-', '')).get('regime', 'normal').upper()
            balance_ratio = float(os.getenv(f'BUY_RATIO_{_regime_now}', os.getenv('BALANCE_PRICE_RATIO', '0.0')))
        except Exception:
            balance_ratio = float(os.getenv('BALANCE_PRICE_RATIO', '0.0'))
        target_buy_price = float(order['buy_price'])
        
        use_open_price_default = os.getenv('BUY_OPEN_PRICE', os.getenv('BACKTEST_BUY_OPEN_PRICE', 'true')).lower() == 'true'

        # The decision lives in backtest/utils/exec_model.py so it can be unit-tested without the
        # engine: force_open reproduces the shipped behaviour exactly, otherwise a pre-market limit
        # either gets the open (when it opens at or below the limit), gets its price on a dip, or
        # does not fill at all -- which is what happens to 46 % of the shipped fills.
        from backtest.utils.exec_model import resolve_buy_fill
        is_triggered, buy_fill_price, _fill_reason = resolve_buy_fill(
            open_price=open_price,
            high_price=high_price,
            low_price=low_price,
            target_price=target_buy_price,
            ratio=balance_ratio,
            force_open=use_open_price_default,
        )
        limit_price = target_buy_price

        if not is_triggered:
            return {
                'executed': False,
                'reason': f"Price low ({low_price}) did not reach limit price ({limit_price:.2f})",
                'market_summary': {
                    'prev_close': prev_close,
                    'open': open_price,
                    'high': high_price,
                    'low': low_price,
                    'close': close_price
                }
            }

        # Execute buy order
        # Recalculate SL/TP based on ACTUAL fill price
        # This prevents wide stops when filling way above limit price (e.g. gap up)
        sl_pct = self.strategy_config.get('stop_loss_pct', 9.0)
        tp_pct = self.strategy_config.get('profit_target_pct', 18.0)

        # Adjust for market regime if available
        # Note: In real live trading this implies checking regime again, but here we use config defaults
        # if regime was bull, config might be different.
        # For simplicity, we stick to the percentages stored in order if possible, or recalculate.
        # Ideally, we should use the percentages implied by the original order, but recalculated on new base.

        # Calculate implied percentages from original order
        orig_sl_pct = (order['buy_price'] - order['sell_stop_loss_price']) / order['buy_price'] * 100
        orig_tp_pct = (order['sell_take_profit_price'] - order['buy_price']) / order['buy_price'] * 100

        # Use limit percentages if reasonable, otherwise default
        final_sl_pct = orig_sl_pct if 3 < orig_sl_pct < 15 else sl_pct
        final_tp_pct = orig_tp_pct if 5 < orig_tp_pct < 30 else tp_pct

        new_take_profit = round(buy_fill_price * (1 + final_tp_pct/100), 2)
        new_stop_loss = round(buy_fill_price * (1 - final_sl_pct/100), 2)

        success = execute_buy_order(
            self.user_id, symbol, name,
            buy_fill_price, quantity,
            new_take_profit, new_stop_loss, # Use recalculated values
            date, order_number,
            holding_days=self.holding_days,
            prev_close=prev_close
        )
        if success:
            # Report the price actually paid: execute_buy_order adds BUY_SLIPPAGE to the fill it
            # books, so the report must not show the pre-slippage price or the day's P&L would
            # disagree with the ledger.
            _paid = round(buy_fill_price * (1.0 + BUY_SLIPPAGE), 4) if BUY_SLIPPAGE else buy_fill_price
            return {
                'executed': True,
                'action': 'buy',
                'buy_fill_price': _paid,
                'exit_price': close_price,
                'exit_reason': 'held_t1',
                'quantity': quantity,
                'cost_basis': _paid * quantity,
                'exit_value': close_price * quantity,
                'pnl': (close_price - _paid) * quantity,
                'pnl_pct': ((close_price - _paid) / _paid) * 100,
                't1_restriction': True,
                'purchase_date': date,
                'market_summary': {
                    'prev_close': prev_close,
                    'open': open_price,
                    'high': high_price,
                    'low': low_price,
                    'close': close_price,
                    'turnover_rate': float(market_data.get('turnover_rate', 0))
                }
            }
        else:
            return {
                'executed': False,
                'reason': 'Buy order execution failed'
            }


    def generate_daily_report(self, date: str, output_file: str, cumulative_realized_pnl: float = 0.0):
        """Generate order completion report for a specific date with T+1 compliance.
        The reports will show:
        - Which orders were executed (filled)
        - P&L for each executed order
        - Whether take-profit or stop-loss was hit
        - Portfolio performance over the 2-day period
        - Recommendations for order adjustments
        """
        logger.info(f"Generating report for {date} (Cum P&L: {cumulative_realized_pnl})...")

        # Update available shares at start of new trading day
        update_available_shares_for_new_day(date=date, user_id=self.user_id)

        results = []
        total_invested = 0
        total_pnl = 0
        executed_count = 0
        t1_restricted_count = 0
        for order in self.orders:
            symbol = order['symbol']
            name = order['name']

            # Get market data
            #market_data = self.get_market_data(symbol, date)
            md_df = data_provider.get_stock_data(symbol, date, date)
            market_data = md_df.iloc[-1] if not md_df.empty else None

            # Check execution with T+1 compliance
            execution = self.check_order_execution(order, market_data, date)

            results.append({
                'symbol': symbol,
                'name': name,
                'order': order,
                'execution': execution
            })

            if execution.get('executed'):
                if execution.get('action') == 'buy':
                    executed_count += 1
                    total_invested += execution['cost_basis']
                    t1_restricted_count += 1
                elif execution.get('action') == 'sell':
                    executed_count += 1
                    total_pnl += execution.get('pnl', 0)
                elif execution.get('t1_restriction'):
                    t1_restricted_count += 1

        # When date execute finish, read sell actions from transactions table by date, then remove them from this date smart output file.
        smart_output_file = os.path.join(REPORT_PATH, f'smart_orders_{date}.json')
        if not os.path.exists(smart_output_file):
            raise ValueError(f"Smart orders file for {date} not found: {smart_output_file}")
        data = {}
        with open(smart_output_file, 'r') as f:
            data = json.load(f)
        sold_symbols = set()
        with DB.cursor() as cursor:
            cursor.execute("""
                SELECT code
                FROM transactions
                WHERE transaction_type='sell' AND transaction_date=?
                AND user_id=?
            """, (convert_to_datetime(date), self.user_id))
            for row in cursor.fetchall():
                sold_symbols.add(row[0])
        if sold_symbols:
            data['smart_orders'] = [ o for o in data['smart_orders'] if o['symbol'] not in sold_symbols ]
            with open(smart_output_file, 'w') as f:
                json.dump(data, f)
            logger.info(f"Removed {len(sold_symbols)} sold orders from previous smart orders file.")

        # Generate markdown report
        self._write_markdown_report_t1(date, results, total_invested, total_pnl,
                                       executed_count, t1_restricted_count, output_file, cumulative_realized_pnl)

        logger.info(f"✓ Report saved to {output_file}")
        return results

    def _write_markdown_report_t1(self, date: str, results: List[Dict],
                                   total_invested: float, total_pnl: float,
                                   executed_count: int, t1_restricted_count: int,
                                   output_file: str, cumulative_realized_pnl: float = 0.0):
        """Write results to markdown file with T+1 compliance info."""

        with open(output_file, 'w', encoding='utf-8') as f:
            f.write(f"# Smart Orders Completion Report - {date}\n\n")
            f.write(f"**Analysis Date:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
            f.write(f"**Trading Date:** {date}\n")
            f.write(f"**Market Pattern:** {self.smart_orders_data['market_pattern']}\n")
            f.write("**T+1 Compliance:** ✓ Enforced\n\n")

            total_cumulative_realized_pnl = cumulative_realized_pnl + total_pnl + _hedge_pnl_for(date)
            current_portfolio_nav = INITIAL_CASH + total_cumulative_realized_pnl
            cash_remaining = current_portfolio_nav - total_invested

            # Calculate total unrealized P&L from ALL current holdings
            total_unrealized_pnl = 0.0
            with DB.cursor() as cursor:
                cursor.execute("SELECT code, holdings, cost_basis_total FROM holding_stocks WHERE user_id=?", (self.user_id,))
                for row in cursor.fetchall():
                    sym = row[0]
                    holdings = row[1]
                    cost = row[2]
                    md = data_provider.get_stock_data(sym, date, date)
                    if not md.empty:
                        total_unrealized_pnl += (float(md.iloc[-1]['close']) * holdings) - cost

            true_total_portfolio_value = current_portfolio_nav + total_unrealized_pnl

            f.write("## Portfolio Summary\n\n")
            f.write(f"- **Current Portfolio:** ¥{current_portfolio_nav:,.2f} *(Initial + Cumulative Realized P&L)*\n")
            f.write(f"- **True Total Portfolio Value:** ¥{true_total_portfolio_value:,.2f} *(Includes Unrealized P&L)*\n")
            f.write(f"- **Total Unrealized P&L:** ¥{total_unrealized_pnl:,.2f}\n")
            f.write(f"- **Orders Executed:** {executed_count}/{len(self.orders)}\n")
            f.write(f"- **T+1 Restricted Positions:** {t1_restricted_count}\n")
            f.write(f"- **Total Invested:** ¥{total_invested:,.2f}\n")
            f.write(f"- **Realized P&L (Today):** ¥{total_pnl:,.2f}\n")
            f.write(f"- **Cumulative Realized P&L:** ¥{total_cumulative_realized_pnl:,.2f}\n")
            f.write(f"- **Cash Remaining:** ¥{cash_remaining:,.2f}\n\n")

            f.write("## Order Execution Details\n\n")

            for result in results:
                order = result['order']
                execution = result['execution']

                f.write(f"### {result['symbol']} - {result['name']}\n\n")

                f.write("**Order Details:**\n")
                f.write(f"- Buy Price Target: ¥{order['buy_price']}\n")
                f.write(f"- Take Profit: ¥{order['sell_take_profit_price']} (+{order['risk_metrics']['potential_gain_pct']}%)\n")
                f.write(f"- Stop Loss: ¥{order['sell_stop_loss_price']} ({order['risk_metrics']['potential_loss_pct']}%)\n")
                f.write(f"- Quantity: {order['buy_quantity']} shares\n\n")

                if execution.get('executed'):
                    action = execution.get('action', 'unknown')

                    if action == 'buy':
                        f.write("**Execution:** ✅ **BUY ORDER FILLED**\n")
                        f.write(f"- Fill Price: ¥{execution['buy_fill_price']}\n")
                        f.write(f"- Quantity: {execution['quantity']} shares\n")
                        f.write(f"- Cost: ¥{execution['cost_basis']:,.2f}\n")
                        f.write("- ⚠️ **T+1 Restriction:** Cannot sell until next trading day\n")
                        f.write(f"- Current Price: ¥{execution['exit_price']}\n")
                        f.write(f"- Unrealized P&L: ¥{execution['pnl']:,.2f} ({execution['pnl_pct']:.2f}%)\n\n")

                    elif action == 'sell':
                        f.write("**Execution:** ✅ **SELL ORDER FILLED**\n")
                        f.write(f"- Entry Price: ¥{execution['buy_fill_price']}\n")
                        f.write(f"- Exit Price: ¥{execution['exit_price']}\n")
                        f.write(f"- Exit Reason: {execution['exit_reason'].upper()}\n")
                        f.write(f"- Holding Period: {execution['holding_days']} days\n")
                        f.write(f"- **Realized P&L:** ¥{execution['pnl']:,.2f} ({execution['pnl_pct']:.2f}%)\n\n")

                    elif action == 'hold':
                        if execution.get('t1_restriction'):
                            f.write("**Status:** 📌 **HOLDING (T+1 Restricted)**\n")
                            f.write(f"- Purchase Date: {execution['purchase_date']}\n")
                            f.write("- ⚠️ Cannot sell today due to T+1 rule\n")
                            if 'unrealized_pnl' in execution:
                                f.write(f"- Unrealized P&L: ¥{execution['unrealized_pnl']:,.2f} ({execution['unrealized_pnl_pct']:.2f}%)\n")
                        else:
                            f.write("**Status:** 📊 **HOLDING (Available for Sale)**\n")
                            f.write(f"- Purchase Date: {execution['purchase_date']}\n")
                            f.write("- Holding Period: T+1 restriction lifted\n")
                        f.write(f"- Current Price: ¥{execution['exit_price']}\n\n")

                    if 'market_summary' in execution:
                        market = execution['market_summary']
                        f.write("**Market Data:**\n")
                        f.write(f"- Prev Close: {market['prev_close']}, Open: ¥{market['open']}, High: ¥{market['high']}, Low: ¥{market['low']}, Close: ¥{market['close']}\n")
                        if 'turnover_rate' in market:
                            f.write(f"- Turnover Rate: {market['turnover_rate']}%\n")
                        f.write("\n")
                else:
                    f.write(f"**Execution:** ❌ Not Filled - {execution['reason']}\n")
                    if 'market_summary' in execution:
                        market = execution['market_summary']
                        f.write(f"- Market: Prev Close ¥{market['prev_close']}, Open ¥{market['open']}, Low ¥{market['low']}, Close ¥{market['close']}\n")
                    f.write("\n")

                f.write("---\n\n")

            f.write("## T+1 Trading Rules\n\n")
            f.write("- ✅ All buy orders executed with T+1 restriction\n")
            f.write("- ✅ Shares purchased today become available next trading day\n")
            f.write("- ✅ Only available shares can be sold\n")
            f.write("- ✅ No same-day buy-sell violations\n")


    def generate_period_report(self, start_date: str | None, end_date: str | None, output_file: str):
        """
        Generate comprehensive report for a trading period.

        This function ONLY reads historical data from the database.
        It does NOT execute any trades - all trading is done by check_order_execution().

        Includes:
        - Realized P&L from completed sell transactions
        - Unrealized P&L from current holdings at market close
        - Daily breakdown with both realized and unrealized P&L
        """
        start_date = convert_trade_date(start_date) if start_date else None
        end_date = convert_trade_date(end_date) if end_date else None
        if not start_date or not end_date:
            raise ValueError("Start date and end date must be provided for period report.")

        trading_dates = calendar.get_trading_days_between(start_date, end_date)
        logger.info(f"Generating period report from {start_date} to {end_date}...")

        timeline: List[Dict[str, Any]] = []
        cumulative_realized_pnl = 0.0

        # Hedge overlay (opt-in, via HEDGE_ENABLED=1): a short-index P&L added to the
        # long book's realized equity. Lookahead-safe (signal from prior close; settled at
        # day close). The long book's daily report_orders are unaffected — this only lifts
        # the period-report equity/return.
        _hedge_overlay = None
        if os.getenv('HEDGE_ENABLED', '').strip().lower() in ('1', 'true', 'yes'):
            try:
                from backtest.analysis.hedge import (
                    HedgeOverlay, HEDGE_INDEX, HEDGE_TRIGGER, HEDGE_RATIO, HEDGE_COST_ANNUAL,
                )
                _hedge_overlay = HedgeOverlay(HEDGE_INDEX, start_date, end_date,
                                              HEDGE_RATIO, HEDGE_TRIGGER,
                                              HEDGE_COST_ANNUAL, INITIAL_CASH)
                logger.info(
                    f"[hedge] enabled: short {HEDGE_INDEX} ratio={HEDGE_RATIO} "
                    f"trigger={HEDGE_TRIGGER} cost_apr={HEDGE_COST_ANNUAL:.0%} "
                    f"short_days={_hedge_overlay.short_days}"
                )
            except Exception as _he:  # noqa: BLE001 — a hedge failure must not break the run
                logger.warning(f"[hedge] disabled: {_he}")
                _hedge_overlay = None

        def get_holdings_on_date(date: str) -> Dict[str, Dict]:
            """Get holdings snapshot from database for a specific date."""
            holdings = {}
            with DB.cursor() as cursor:
                # Get holdings updated on or before this date
                cursor.execute("""
                    SELECT code, name, holdings, available_shares,
                           cost_basis_diluted, cost_basis_total, last_updated
                    FROM holding_stocks
                    WHERE user_id = ? AND last_updated <= ?
                """, (self.user_id, convert_to_datetime(date)))

                for row in cursor.fetchall():
                    symbol = row[0]

                    purchase_date = None
                    cursor.execute("""
                        SELECT MAX(transaction_date) FROM transactions
                        WHERE code=? AND user_id=? AND transaction_type='sell'
                    """, (symbol, self.user_id))
                    last_sell = cursor.fetchone()[0]
                    if last_sell:
                        cursor.execute("""
                            SELECT MIN(transaction_date) FROM transactions
                            WHERE code=? AND user_id=? AND transaction_type='buy' AND transaction_date > ?
                        """, (symbol, self.user_id, last_sell))
                    else:
                        cursor.execute("""
                            SELECT MIN(transaction_date) FROM transactions
                            WHERE code=? AND user_id=? AND transaction_type='buy'
                        """, (symbol, self.user_id))
                    p_date = cursor.fetchone()[0]
                    if p_date:
                        purchase_date = convert_trade_date(p_date)
                    if not purchase_date:
                        purchase_date = convert_trade_date(row[6])

                    # Shield: Ensure purchase_date is never after the reporting date (e.g. during date-rescaling anomalies)
                    if purchase_date and purchase_date > date:
                        purchase_date = start_date

                    holdings[symbol] = {
                        'name': row[1],
                        'quantity': row[2],
                        'available': row[3],
                        'cost_per_share': row[4],
                        'cost_total': row[5],
                        'purchase_date': purchase_date
                    }
            return holdings

        def get_realized_pnl_for_date(date: str) -> tuple[float, int]:
            """
            Calculate realized P&L from sell transactions on this date.

            Returns:
                Tuple of (pnl, number_of_sells)
            """
            pnl = 0.0
            sell_count = 0

            with DB.cursor() as cursor:
                # Get all sell transactions for this date
                cursor.execute("""
                    SELECT code, quantity, price, net_amount, notes
                    FROM transactions
                    WHERE user_id = ?
                      AND transaction_type = 'sell'
                      AND transaction_date = ?
                """, (self.user_id, convert_to_datetime(date)))

                sells = cursor.fetchall()
                sell_count = len(sells)

                for sell in sells:
                    symbol = sell[0]
                    quantity = int(sell[1])
                    _ = float(sell[2]) # sell price per share
                    net_amount = float(sell[3])
                    notes = sell[4]

                    # Extract P&L from notes (format: "... P&L: ¥123.45 (12.34%)")
                    # Prioritize notes as holding_stocks might be updated (re-entry) or deleted
                    transaction_pnl = 0.0
                    pnl_found = False

                    if 'P&L:' in notes:
                        try:
                            pnl_str = notes.split('P&L: ¥')[1].split(' ')[0]
                            transaction_pnl = float(pnl_str)
                            pnl_found = True
                        except Exception as e:
                            logger.warning(f"Could not parse P&L from notes for {symbol}: {e}")

                    if not pnl_found:
                        # Fallback to cost basis from holding_stocks (RISKY if re-entered)
                        cursor.execute("""
                            SELECT cost_basis_diluted
                            FROM holding_stocks
                            WHERE code = ? AND user_id = ?
                        """, (symbol, self.user_id))

                        cost_row = cursor.fetchone()
                        if cost_row:
                            cost_basis = float(cost_row[0]) * quantity
                            transaction_pnl = net_amount - cost_basis
                        else:
                            transaction_pnl = 0

                    pnl += transaction_pnl

            return pnl, sell_count

        def calculate_unrealized_pnl(holdings: Dict[str, Dict], date: str) -> tuple[float, float, float]:
            """
            Calculate unrealized P&L for all holdings.

            Returns:
                Tuple of (unrealized_pnl, total_cost, total_market_value)
            """
            unrealized_pnl = 0.0
            total_cost = 0.0
            total_market_value = 0.0

            for symbol, holding in holdings.items():
                market_data = self.get_market_data(symbol, date)
                if market_data is None:
                    logger.warning(f"No market data for {symbol} on {date}, using cost basis")
                    current_price = holding['cost_per_share']
                else:
                    current_price = float(market_data['close'])

                quantity = holding['quantity']
                cost_per_share = holding['cost_per_share']

                holding_cost = quantity * cost_per_share
                market_value = quantity * current_price
                holding_unrealized = market_value - holding_cost

                total_cost += holding_cost
                total_market_value += market_value
                unrealized_pnl += holding_unrealized

            return unrealized_pnl, total_cost, total_market_value

        # Process each trading day - READ ONLY
        for trading_day in trading_dates:
            # Get realized P&L from executed sells
            daily_realized_pnl, sell_count = get_realized_pnl_for_date(trading_day)
            cumulative_realized_pnl += daily_realized_pnl

            # Get current holdings
            holdings = get_holdings_on_date(trading_day)

            # Calculate unrealized P&L
            unrealized_pnl, total_held_cost, total_held_market_value = calculate_unrealized_pnl(
                holdings, trading_day
            )

            # Calculate total P&L (long book + hedge overlay)
            hedge_pnl = _hedge_overlay.cumulative_pnl(trading_day) if _hedge_overlay is not None else 0.0
            total_pnl = cumulative_realized_pnl + unrealized_pnl + hedge_pnl
            portfolio_value = INITIAL_CASH + total_pnl

            # Count all transactions (buy + sell) for this day
            with DB.cursor() as cursor:
                cursor.execute("""
                    SELECT COUNT(*)
                    FROM transactions
                    WHERE user_id = ? AND transaction_date = ?
                """, (self.user_id, convert_to_datetime(trading_day)))
                total_transactions = cursor.fetchone()[0]

            timeline.append({
                'date': trading_day,
                'executed_orders': total_transactions,
                'sell_count': sell_count,
                'daily_realized_pnl': daily_realized_pnl,
                'daily_unrealized_pnl': unrealized_pnl,
                'daily_total_pnl': daily_realized_pnl + unrealized_pnl,
                'cumulative_realized_pnl': cumulative_realized_pnl,
                'cumulative_unrealized_pnl': unrealized_pnl,
                'cumulative_total_pnl': total_pnl,
                'total_held_cost': total_held_cost,
                'total_held_market_value': total_held_market_value,
                'portfolio_value': portfolio_value,
                'positions_count': len(holdings),
                'hedge_pnl': hedge_pnl,
            })

        if not timeline:
            raise ValueError("Unable to build period timeline from transactions.")

        # Get final holdings for report
        final_holdings = get_holdings_on_date(end_date)

        # --- Benchmark Comparison & Summary ---
        # Create Portfolio DataFrame
        df_portfolio = pd.DataFrame(timeline)
        df_portfolio['date'] = pd.to_datetime(df_portfolio['date'])
        df_portfolio.set_index('date', inplace=True)
        df_portfolio['return'] = df_portfolio['portfolio_value'].pct_change().fillna(0)

        # Calculate Strategy Return
        final_day = timeline[-1]
        total_return_pct = (final_day['cumulative_total_pnl'] / INITIAL_CASH * 100) if INITIAL_CASH > 0 else 0
        strat_ret = total_return_pct / 100

        # Fetch Benchmark Data
        benchmarks = {
            'SSE Composite': '000001.SH',
            'CSI 300': '000300.SH',
            'CSI 500': '000905.SH',
        }

        benchmark_results = {}

        for name, code in benchmarks.items():
            try:
                df_index = data_provider.get_index_data(code, start_date, end_date)
                if not df_index.empty:
                    df_index['trade_date'] = pd.to_datetime(df_index['trade_date'])
                    df_index.set_index('trade_date', inplace=True)
                    df_index['return'] = df_index['close'].pct_change().fillna(0)

                    # Align dates
                    common_dates = df_portfolio.index.intersection(df_index.index)
                    if len(common_dates) > 1:
                        port_returns = df_portfolio.loc[common_dates, 'return']
                        bench_returns = df_index.loc[common_dates, 'return']

                        # Calculate Metrics
                        close_end = pd.to_numeric(df_index.loc[common_dates[-1], 'close'])
                        if 'pre_close' in df_index.columns and pd.to_numeric(df_index.loc[common_dates[0], 'pre_close']) > 0:
                            close_start = pd.to_numeric(df_index.loc[common_dates[0], 'pre_close'])
                        else:
                            close_start = pd.to_numeric(df_index.loc[common_dates[0], 'close'])
                        bench_total_return = (float(close_end) / float(close_start)) - 1
                        excess_return = strat_ret - bench_total_return

                        covariance = float(pd.to_numeric(port_returns.cov(bench_returns)))
                        variance = float(pd.to_numeric(bench_returns.var()))
                        beta = covariance / variance if variance != 0 else 0

                        # Alpha (simple approximation: R_p - Beta * R_b)
                        alpha = float(pd.to_numeric(port_returns.mean())) - beta * float(pd.to_numeric(bench_returns.mean()))

                        correlation = float(pd.to_numeric(port_returns.corr(bench_returns)))

                        benchmark_results[name] = {
                            'return': bench_total_return,
                            'excess': excess_return,
                            'beta': beta,
                            'alpha': alpha,
                            'correlation': correlation
                        }
            except Exception as e:
                logger.warning(f"Failed to calculate metrics for {name}: {e}")

        # Print Summary to Console
        print("\n" + "="* 80)
        print(f"{'BACKTEST RESULTS SUMMARY':^80}")
        print("="*80)
        print(f"{'Metric':<20} {'Strategy':<15} {'SSE Composite':<15} {'CSI 300':<15} {'CSI 500':<15}")
        print("-" * 80)

        sse = benchmark_results.get('SSE Composite', {})
        csi300 = benchmark_results.get('CSI 300', {})
        csi500 = benchmark_results.get('CSI 500', {})

        print(f"{'Total Return':<20} {strat_ret:>14.2%} {sse.get('return', 0):>14.2%} {csi300.get('return', 0):>14.2%} {csi500.get('return', 0):>14.2%}")
        print(f"{'Excess Return':<20} {'-':>15} {sse.get('excess', 0):>14.2%} {csi300.get('excess', 0):>14.2%} {csi500.get('excess', 0):>14.2%}")
        print(f"{'Beta':<20} {'-':>15} {sse.get('beta', 0):>14.4f} {csi300.get('beta', 0):>14.4f} {csi500.get('beta', 0):>14.4f}")
        print(f"{'Alpha':<20} {'-':>15} {sse.get('alpha', 0):>14.4f} {csi300.get('alpha', 0):>14.4f} {csi500.get('alpha', 0):>14.4f}")
        print(f"{'Correlation':<20} {'-':>15} {sse.get('correlation', 0):>14.4f} {csi300.get('correlation', 0):>14.4f} {csi500.get('correlation', 0):>14.4f}")
        print("="*80 + "\n")

        self._write_period_report(
            start_date, end_date, timeline, final_holdings, output_file, benchmark_results
        )
        logger.info(f"✓ Period report saved to {output_file}")

    def _write_period_report(self, start_date: str, end_date: str,
                             timeline: List[Dict], final_holdings: Dict,
                             output_file: str, benchmark_results: Dict = {}):
        """Write enhanced period report including realized, unrealized, and total P&L."""

        final_day = timeline[-1]
        total_return_pct = (final_day['cumulative_total_pnl'] / INITIAL_CASH * 100) if INITIAL_CASH > 0 else 0
        realized_return_pct = (final_day['cumulative_realized_pnl'] / INITIAL_CASH * 100) if INITIAL_CASH > 0 else 0
        unrealized_return_pct = (final_day['cumulative_unrealized_pnl'] / INITIAL_CASH * 100) if INITIAL_CASH > 0 else 0

        # Calculate statistics
        total_sells = sum(day.get('sell_count', 0) for day in timeline)
        total_transactions = sum(day.get('executed_orders', 0) for day in timeline)

        with open(output_file, 'w', encoding='utf-8') as f:
            f.write(f"# Backtest Period Report: {start_date} to {end_date}\n\n")
            f.write(f"**Analysis Date:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
            f.write(f"**Strategy:** {self.market_pattern}\n")
            f.write(f"**Max Hold Days:** {self.holding_days} days\n")
            f.write("**T+1 Compliance:** ✓ Enforced\n\n")

            f.write("## 📊 Portfolio Performance Summary\n\n")
            f.write("| Metric | Value |\n")
            f.write("|--------|-------|\n")
            f.write(f"| **Initial Capital** | ¥{INITIAL_CASH:,.2f} |\n")
            f.write(f"| **Final Portfolio Value** | ¥{final_day['portfolio_value']:,.2f} |\n")
            f.write(f"| **Total Return** | {total_return_pct:.2f}% |\n")
            f.write(f"| **Realized P&L** | ¥{final_day['cumulative_realized_pnl']:,.2f} ({realized_return_pct:.2f}%) |\n")
            f.write(f"| **Unrealized P&L** | ¥{final_day['cumulative_unrealized_pnl']:,.2f} ({unrealized_return_pct:.2f}%) |\n")
            f.write(f"| **Total P&L** | ¥{final_day['cumulative_total_pnl']:,.2f} |\n")
            f.write(f"| **Active Positions** | {final_day['positions_count']} |\n")
            f.write(f"| **Held Cost Basis** | ¥{final_day['total_held_cost']:,.2f} |\n")
            f.write(f"| **Market Value (Held)** | ¥{final_day['total_held_market_value']:,.2f} |\n")
            f.write(f"| **Total Transactions** | {total_transactions} |\n")
            f.write(f"| **Sell Transactions** | {total_sells} |\n\n")

            if benchmark_results:
                f.write("## 🏆 Benchmark Comparison\n\n")
                f.write("| Metric | Strategy | SSE Composite | CSI 300 | CSI 500 |\n")
                f.write("|--------|----------|---------------|---------|--------|\n")

                sse = benchmark_results.get('SSE Composite', {})
                csi = benchmark_results.get('CSI 300', {})
                csi500 = benchmark_results.get('CSI 500', {})
                strat_ret = total_return_pct / 100

                f.write(f"| **Total Return** | {strat_ret:.2%} | {sse.get('return', 0):.2%} | {csi.get('return', 0):.2%} | {csi500.get('return', 0):.2%} |\n")
                f.write(f"| **Excess Return** | - | {sse.get('excess', 0):.2%} | {csi.get('excess', 0):.2%} | {csi500.get('excess', 0):.2%} |\n")
                f.write(f"| **Beta** | - | {sse.get('beta', 0):.4f} | {csi.get('beta', 0):.4f} | {csi500.get('beta', 0):.4f} |\n")
                f.write(f"| **Alpha** | - | {sse.get('alpha', 0):.4f} | {csi.get('alpha', 0):.4f} | {csi500.get('alpha', 0):.4f} |\n")
                f.write(f"| **Correlation** | - | {sse.get('correlation', 0):.4f} | {csi.get('correlation', 0):.4f} | {csi500.get('correlation', 0):.4f} |\n\n")

            f.write("## 📈 Daily Performance Breakdown\n\n")
            f.write("| Date | Txns | Sells | Realized P&L | Unrealized P&L | Total P&L | Portfolio Value | Positions |\n")
            f.write("|------|------|-------|--------------|----------------|-----------|-----------------|----------|\n")

            for day in timeline:
                portfolio_pct = ((day['portfolio_value'] - INITIAL_CASH) / INITIAL_CASH * 100) if INITIAL_CASH > 0 else 0
                f.write(f"| {day['date']} | {day['executed_orders']} | {day['sell_count']} | ")
                f.write(f"¥{day['daily_realized_pnl']:>10,.2f} | ")
                f.write(f"¥{day['daily_unrealized_pnl']:>13,.2f} | ")
                f.write(f"¥{day['daily_total_pnl']:>9,.2f} | ")
                f.write(f"¥{day['portfolio_value']:>13,.2f} ({portfolio_pct:>6.2f}%) | ")
                f.write(f"{day['positions_count']} |\n")

            f.write("\n## 💼 Current Holdings Summary\n\n")
            if final_holdings:
                f.write("| Symbol | Name | Quantity | Avg Cost | Market Price | Market Value | Unrealized P&L | Days Held | Status |\n")
                f.write("|--------|------|----------|----------|--------------|--------------|----------------|-----------|--------|\n")

                for symbol, holding in final_holdings.items():
                    market_data = self.get_market_data(symbol, end_date)
                    market_price = float(market_data['close']) if market_data is not None else holding['cost_per_share']

                    market_value = holding['quantity'] * market_price
                    cost_total = holding['cost_total']
                    unrealized = market_value - cost_total
                    unrealized_pct = (unrealized / cost_total * 100) if cost_total > 0 else 0

                    days_held = len(calendar.get_trading_days_between(holding['purchase_date'], end_date))

                    # Status indicator based on days held
                    status = "✅ Normal"
                    if days_held >= self.holding_days:
                        status = "🔴 Expired"
                    elif days_held >= self.holding_days - 1:
                        status = "⚠️ Expires Next"

                    f.write(f"| {symbol} | {holding['name']} | {holding['quantity']} | ")
                    f.write(f"¥{holding['cost_per_share']:.2f} | ¥{market_price:.2f} | ")
                    f.write(f"¥{market_value:,.2f} | ")
                    f.write(f"¥{unrealized:,.2f} ({unrealized_pct:.2f}%) | ")
                    f.write(f"{days_held} | {status} |\n")
            else:
                f.write("No open positions.\n")

            # Add transaction history
            f.write("\n## 📜 Transaction History\n\n")
            with DB.cursor() as cursor:
                cursor.execute("""
                    SELECT transaction_date, transaction_type, code, name,
                           quantity, price, net_amount, notes
                    FROM transactions
                    WHERE user_id = ?
                      AND transaction_date BETWEEN ? AND ?
                    ORDER BY transaction_date, id
                """, (self.user_id, convert_to_datetime(start_date), convert_to_datetime(end_date)))

                transactions = cursor.fetchall()

                if transactions:
                    f.write("| Date | Type | Symbol | Name | Qty | Price | Amount | Notes |\n")
                    f.write("|------|------|--------|------|-----|-------|--------|-------|\n")

                    for txn in transactions:
                        date, txn_type, code, name, qty, price, amount, notes = txn
                        txn_type_emoji = "🟢" if txn_type == "buy" else "🔴"
                        f.write(f"| {date} | {txn_type_emoji} {txn_type.upper()} | {code} | {name} | ")
                        f.write(f"{qty} | ¥{price:.2f} | ¥{amount:,.2f} | {notes[:50]} |\n")
                else:
                    f.write("No transactions in this period.\n")

            f.write("\n## ⚙️ Strategy Configuration\n\n")
            f.write(f"- **Profit Target:** {self.strategy_config.get('profit_target_pct', 'N/A')}%\n")
            f.write(f"- **Stop Loss:** {self.strategy_config.get('stop_loss_pct', 'N/A')}%\n")
            f.write(f"- **Max Position Size:** {self.strategy_config.get('max_position_pct', 0.08)*100}%\n")
            f.write(f"- **Max Holding Period:** {self.holding_days} days\n")
            f.write(f"- **Commission Rate:** {COMMISSION*100:.4f}%\n")
            f.write(f"- **Tax Rate (Sell):** {TAX*100:.2f}%\n\n")

            f.write("## 📝 Notes\n\n")
            f.write("- **Realized P&L:** Actual gains/losses from completed sell transactions\n")
            f.write("- **Unrealized P&L:** Paper gains/losses from open positions at market close prices\n")
            f.write("- **Total P&L:** Sum of realized and unrealized P&L\n")
            f.write("- **Force-Sell:** Handled by `create_smart_orders_from_picks()` when orders expire\n")
            f.write("- **T+1 Compliance:** Purchases cannot be sold on the same day\n")
            f.write("- **Status Indicators:**\n")
            f.write("  - ✅ Normal: Within holding period\n")
            f.write("  - ⚠️ Expires Next: Will expire next trading day\n")
            f.write("  - 🔴 Expired: Has exceeded max holding period\n")


def ensure_searxng_container_running():
    """
    Check if the self-hosted SearXNG service is currently reachable.
    SearXNG may run in Docker or natively (pip install).  This function
    first tries a quick HTTP health probe; if that fails, it falls back
    to the Docker container check for legacy setups.
    """
    import os
    import subprocess
    import time
    import urllib.request

    # 1. Quick HTTP health probe — works for both Docker and native installs
    base_urls = os.getenv("SEARXNG_BASE_URLS", "http://localhost:8080").split(",")
    for url in base_urls:
        url = url.strip().rstrip("/")
        if not url:
            continue
        try:
            req = urllib.request.Request(url, method="GET")
            req.add_header("User-Agent", "imobile-healthcheck/1.0")
            resp = urllib.request.urlopen(req, timeout=5)
            resp.read(64)
            logger.info(f"✅ SearXNG is REACHABLE at {url}")
            return True
        except Exception:
            pass

    # 2. Legacy Docker container check (only if HTTP probe failed)
    try:
        status = subprocess.check_output(
            ["docker", "inspect", "-f", "{{.State.Running}}", "searxng"],
            stderr=subprocess.DEVNULL
        ).decode().strip()
        if status == "true":
            logger.info("✅ SearXNG Docker container is RUNNING but HTTP probe failed — may need port mapping fix")
            return True
    except Exception:
        pass

    # 3. Attempt to spin up via Docker Compose as last resort
    logger.warning("⚠️ SearXNG not reachable. Attempting Docker Compose startup...")
    compose_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "utils", "searxng", "docker-compose.yml")
    if os.path.exists(compose_file):
        try:
            subprocess.run(
                ["docker", "compose", "-f", compose_file, "up", "-d"],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL
            )
            logger.info("🚀 Successfully launched SearXNG container! Waiting 3 seconds for warm-up...")
            time.sleep(3.0)
            return True
        except Exception as e_docker:
            logger.warning(f"Failed to auto-start SearXNG container via Docker Compose: {e_docker}")
    else:
        logger.warning(f"SearXNG Docker Compose file not found at: {compose_file}")
    return False


def discover_working_search_providers():
    """
    Read the provider capability cache (created by tests/test_search_api.py)
    and set WORKING_SEARCH_PROVIDERS to only include providers that are
    backtest-capable (both can_search AND history_date_for_backtest are true).

    Usage:
        1. Run `python tests/test_search_api.py` before starting the backtest.
           This creates/updates utils/search_providers_cache.json with the
           actual capability of each provider.
        2. At backtest start, this function reads that cache and restricts
           SearchService to only use backtest-capable providers.
    """
    import json
    import os
    import subprocess
    import sys

    cache_path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "utils", "search_providers_cache.json",
    )

    # If cache does not exist, run test_search_api.py to create it
    if not os.path.exists(cache_path):
        logger.warning("search_providers_cache.json not found — running test_search_api.py to create it...")
        test_script = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "tests", "test_search_api.py",
        )
        if os.path.exists(test_script):
            ret = subprocess.run(
                [sys.executable, test_script],
                timeout=300,
            )
            if ret.returncode != 0:
                logger.error("test_search_api.py failed — search providers will not be filtered")
                return
        else:
            logger.error(f"test_search_api.py not found at {test_script} — search providers will not be filtered")
            return

    # Read the cache
    try:
        with open(cache_path) as f:
            cache = json.load(f)
    except Exception as e:
        logger.error(f"Failed to read provider cache: {e}")
        return

    # Only include providers that are backtest-capable (both flags true)
    backtest_providers = [
        name for name, caps in cache.items()
        if caps.get("can_search") and caps.get("history_date_for_backtest")
    ]

    if backtest_providers:
        provider_filter = ",".join(p.lower() for p in backtest_providers)
        os.environ["WORKING_SEARCH_PROVIDERS"] = provider_filter
        logger.info(f"✅ Search provider whitelist (backtest-capable): {backtest_providers}")
        logger.info(f"   WORKING_SEARCH_PROVIDERS='{provider_filter}'")
    else:
        logger.warning(
            "⚠️ No backtest-capable providers found in cache! "
            "Run 'python tests/test_search_api.py' to update the cache."
        )


def _after_market_close() -> bool:
    """True once the A-share market has closed for the day (Asia/Shanghai,
    strictly after 15:00). After close the day's OHLCV bar is available, so a
    backtest ending today may settle/simulate today instead of skipping it as
    'future'."""
    try:
        from zoneinfo import ZoneInfo
        now = datetime.now(ZoneInfo("Asia/Shanghai"))
    except Exception:  # noqa: BLE001
        now = datetime.now()
    return now.hour * 60 + now.minute > 15 * 60


# `_adaptive_tp_sl` (the held-position bracket policy) now lives in backtest/utils/tp_sl.py and is
# imported above, so the live pre-market path recomputes a holding's bracket with the same rule.


def apply_review_env_overrides(hold_mult: float, tp_agg: float, sl_tight: float,
                               environ=os.environ) -> None:
    """Write the review's per-date multipliers into the environment, clearing stale ones.

    `market_regime.get_regime_config` reads `REVIEW_HOLD_MULT or HOLD_DAYS_MULT`
    (and REVIEW_SL_TIGHT multiplies stop_loss_pct), so a value written for one date
    keeps overriding the global setting on every later date unless it is removed.
    Setting only when `!= 1.0` therefore leaked the last non-1.0 override across the
    rest of the run — which silently invalidated any HOLD_DAYS_MULT / SL A/B.

    Clearing on `== 1.0` (rather than skipping) is what makes each date's brackets
    depend on that date's review, not on an earlier one.
    """
    for key, val in (
        ('REVIEW_HOLD_MULT', hold_mult),
        ('REVIEW_TP_AGGRESSIVE', tp_agg),
        ('REVIEW_SL_TIGHT', sl_tight),
    ):
        if val != 1.0:
            environ[key] = str(val)
        else:
            environ.pop(key, None)


def pick_orders_trading(start_date: Optional[str]=None, end_date: Optional[str]=None, user_id: int = 1, src: str = 'ts_7AZ_96MA_flow_review', resume: bool = False, backtest_search: bool = True, backtest_ai: bool = True, is_live: bool = False, app_cash: float = None, app_positions: list = None, app_running_orders: list = None):
    """
    Pick stocks, create smart orders and trading for the specified date range.

    Arguments:
    start_date -- The start date (format: YYYY-MM-DD), default is today.
    end_date -- The end date (format: YYYY-MM-DD), default is today.
    user_id -- The user ID for the trading account.
    src -- The source of stocks, default is 'ts_7AZ'.
    resume -- Skip dates that already have report_orders generated
    backtest_search -- Enable search providers for news/sentiment (default True).
                       If False, skip all search calls, AI gets no news context.
    backtest_ai -- Enable AI analysis for stock picking (default True).
                   If False, switch AI-dependent strategies to pure-technical alternatives.
    is_live -- If True, uses the real production database (DB) instead of the test database (DBTEST).
    """
    global DB
    if is_live:
        from shared.db.db import DB as REAL_DB
        DB = REAL_DB
        logger.warning("Live mode active: Using real imobile.db instead of test database.")

    # Pre-flight: the LHB institutional-flow filter is a PASSTHROUGH for a
    # candidate with no LHB record, so a cache that does not span the run window
    # silently removes the flow signal for the uncovered dates and the run then
    # measures a different strategy. Duplicate cache keys double-count the summed
    # net-buy. Fail loudly rather than produce a number nobody can compare;
    # LHB_COVERAGE_GUARD=warn|off relaxes it.
    if start_date and end_date and src in (
        'ts_7AZ_96MA_flow_review', 'ts_7AZ_96MA_flow_review_size4',
        'ts_7AZ_96MA_flow_review_dd20', 'ts_7AZ_96MA_flow_hold', 'ts_7AZ_96MA_flow_hold_trade', 'ts_7AZ_96MA_flow_hold_hold5_bear_c2',
        'ts_7AZ_96MA_flow_v2', 'ts_7AZ_96MA_flow',
    ):
        from backtest.strategies.ts_7AZ_96MA_flow_v2 import check_lhb_coverage
        check_lhb_coverage(start_date, end_date)

    # Auto discover and white-list working search providers before beginning the backtest
    if backtest_search:
        discover_working_search_providers()
    else:
        logger.info("backtest_search=False: Skipping search provider discovery, all search disabled.")
        os.environ["WORKING_SEARCH_PROVIDERS"] = ""  # empty = no search providers

    today = convert_trade_date(datetime.now().strftime('%Y-%m-%d'))
    if not start_date:
        start_date = end_date = today
    if not end_date:
        end_date = today
    # check start_date and end_date format valid and start_date <= end_date
    start_date = convert_trade_date(start_date)
    end_date = convert_trade_date(end_date)
    if start_date > end_date: # pyright: ignore
        end_date = start_date
    global _HEDGE_WINDOW
    _HEDGE_WINDOW = (start_date, end_date)
    analyzer = None
    logger.info(f"Starting picking from {start_date} to {end_date}...")
    
    # Invalidate recent OHLCV cache to avoid stale prices (last 3 trading days)
    from backtest.data.sqlite_cache import SQLiteDataCache
    from backtest import DB_CACHE_FILE
    _cache = SQLiteDataCache(DB_CACHE_FILE)
    _cache.invalidate_recent(data_type='ohlcv_data', days=3)
    
    dates = calendar.get_trading_days_between(start_date, end_date)
    global PEAK_NAV
    PEAK_NAV = 0.0  # reset drawdown high-water mark for this backtest run
    for this_date in dates:
        # Dynamically set MAX_POSITIONS based on market regime (memoized)
        regime_data = _detect_market_regime_cached(this_date)
        regime = regime_data.get('regime', 'normal')
        # Regime breadth (env-overridable). IMPORTANT: these values are
        # effectively SUPERSEDED — post_market_review.py computes
        #     max_positions_override = int(BACKTEST_MAX_POSITIONS * pos_scale)
        # and engine.py applies it whenever the review file exists (i.e. every
        # day). So the real breadth knob is BACKTEST_MAX_POSITIONS (default 10),
        # and every pre-2026-09-13 run ran at 10 * pos_scale regardless of these
        # regime values. Measured 2026-09-13: raising these to 16/14/10/6 changed
        # nothing (log showed "positions 14→10"); setting BACKTEST_MAX_POSITIONS=16
        # produced "positions 12→16" and 135.04% vs 134.98%.
        # Re-force the strategy's .env section first. Every `backtest/strategies/*.py`
        # calls `load_dotenv()` at import, and dotenv re-adds any key it does not find —
        # so importing a strategy module after `apply_strategy_env` has scoped another
        # section's keys out puts them straight back. This is not hypothetical: importing
        # ts_7AZ_96MA_flow_review re-added MAX_POS_BULL=2 from the ts_turning_point
        # section and a flow backtest ran a whole window at 2 positions instead of 12.
        try:
            from backtest.utils.strategy_env import reenforce_strategy_env
            _touched = reenforce_strategy_env(src)
            if _touched:
                logger.debug(f"[{this_date}] re-enforced .env section [{src}]: {', '.join(_touched)}")
        except Exception as _exc:
            logger.warning(f"[{this_date}] could not re-enforce .env section: {_exc}")

        regime_max_positions = {
            'bull': int(os.getenv('MAX_POS_BULL', '12')),
            'normal': int(os.getenv('MAX_POS_NORMAL', '10')),
            'volatile': int(os.getenv('MAX_POS_VOLATILE', '8')),
            'bear': int(os.getenv('MAX_POS_BEAR', '5')),
        }
        global MAX_POSITIONS
        MAX_POSITIONS = regime_max_positions.get(regime, 10)

        # A delegating strategy also hands over its BOOK SIZE and decides whether the
        # review file applies at all. The turning arm is a 2-slot book and writes no review;
        # the flow arm is a 12-slot book and does. Resolve the delegate ONCE here and use it
        # for both decisions.
        _switch_delegate = None
        _sched = os.getenv('SWITCH_SCHEDULE_CSV')
        if _sched and src == 'ts_switch_momentum' and os.path.exists(_sched):
            try:
                import csv as _csv
                with open(_sched, newline='') as _sf:
                    _row = {r['month']: r for r in _csv.DictReader(_sf)}.get(this_date[:6])
                if _row:
                    _switch_delegate = _row['delegate']
                else:
                    logger.warning(f"[{this_date}] {this_date[:6]} not in the switch schedule")
            except Exception as _exc:
                logger.warning(f"[{this_date}] schedule read failed ({_exc})")

        if _switch_delegate:
            try:
                _key = f'MAX_POS_{regime.upper()}'
                _vals = _apply_delegate_section(_switch_delegate)
                if _key in _vals:
                    logger.info(f"[{this_date}] Book size from delegate {_switch_delegate}: "
                                f"{_vals[_key]} positions (engine {regime.upper()} "
                                f"default {MAX_POSITIONS}); MAX_POS_* exported to children")
                    MAX_POSITIONS = int(_vals[_key])
                else:
                    logger.debug(f"[{this_date}] delegate {_switch_delegate} sets no {_key}; "
                                 f"engine default {MAX_POSITIONS}")
            except Exception as _exc:
                logger.warning(f"[{this_date}] schedule sizing failed ({_exc}); "
                               f"using {MAX_POSITIONS}")
        logger.info(f"[{this_date}] Dynamic position limit: {MAX_POSITIONS} positions (Regime: {regime.upper()})")

        report_file = os.path.join(REPORT_PATH, f'report_orders_{this_date}.md')
        if resume and os.path.exists(report_file):
            logger.info(f"[{this_date}] Found existing report {report_file}, skipping...")
            # We still need to instantiate OrderAnalyzer to generate period report at the end
            smart_output_file = os.path.join(REPORT_PATH, f'smart_orders_{this_date}.json')
            if os.path.exists(smart_output_file):
                analyzer = OrderAnalyzer(smart_orders_file=smart_output_file, user_id=user_id)
            continue

        # Step 1: Pick stocks
        pick_output_file = pick_stocks_to_file(this_date, src=src, backtest_search=backtest_search, backtest_ai=backtest_ai)

        # Step 1.5: Calculate Cumulative Realized P&L and Current Capital
        cumulative_realized_pnl = 0.0
        current_holdings_cost = 0.0
        with DB.cursor() as cursor:
            # Calculate realized P&L from all sell transactions strictly BEFORE today
            # We want to use the capital that is available at start of day (or end of yesterday) for sizing today's orders
            cursor.execute("""
                SELECT notes FROM transactions
                WHERE user_id=? AND transaction_type='sell' AND transaction_date < ?
            """, (user_id, convert_to_datetime(this_date)))
            sells = cursor.fetchall()
            for row in sells:
                notes = row[0]
                if notes and 'P&L: ¥' in notes:
                    try:
                        pnl_val = float(notes.split('P&L: ¥')[1].split(' ')[0])
                        cumulative_realized_pnl += pnl_val
                    except Exception:
                        pass

            # Calculate cost of currently held stocks to determine available cash
            cursor.execute("""
                SELECT sum(cost_basis_total) FROM holding_stocks WHERE user_id=?
            """, (user_id,))
            res = cursor.fetchone()
            if res and res[0]:
                current_holdings_cost = float(res[0])

        current_portfolio_nav = INITIAL_CASH + cumulative_realized_pnl
        current_capital = current_portfolio_nav - current_holdings_cost

        if is_live:
            # Determine if this run date is today (current date) or a past date (backtest run)
            check_date = this_date.replace('-', '')
            today_str = datetime.now().strftime('%Y%m%d')
            if check_date >= today_str:
                # Target date is today/future: get real cash directly from app homepage
                real_cash = None
                if app_cash is not None:
                    real_cash = app_cash
                    logger.info(f"[{this_date}] Live mode: Using app_cash from arguments: ¥{real_cash:,.2f}")
                else:
                    try:
                        from utils.tools import get_available_cash_from_homepage
                        real_cash = get_available_cash_from_homepage()
                    except Exception as e:
                        logger.error(f"[{this_date}] Live mode: Failed to get real cash from app: {e}. Falling back to DB summary_account.")
                
                if real_cash is not None:
                    current_capital = real_cash
                    logger.info(f"[{this_date}] Live mode (Today/Future): using real cash from app homepage: ¥{current_capital:,.2f}")
                    # Sync it to DB summary_account
                    with DB.cursor() as cursor:
                        cursor.execute("""
                            INSERT INTO summary_account (user_id, cash, last_updated)
                            VALUES (?, ?, ?)
                            ON CONFLICT(user_id) DO UPDATE SET
                                cash = excluded.cash,
                                last_updated = excluded.last_updated
                        """, (user_id, real_cash, datetime.now().isoformat()))
                else:
                    # Fallback to DB
                    with DB.cursor() as cursor:
                        cursor.execute("SELECT cash FROM summary_account WHERE user_id=?", (user_id,))
                        res = cursor.fetchone()
                        if res and res[0] is not None:
                            current_capital = float(res[0])
                            logger.info(f"[{this_date}] Live mode fallback: using available cash from DB summary_account: ¥{current_capital:,.2f}")
                        else:
                            logger.warning(f"[{this_date}] Live mode fallback but no cash found in summary_account. Falling back to simulated capital: ¥{current_capital:,.2f}")
            else:
                # Past date (backtest run): read cash from summary_account table in DB
                with DB.cursor() as cursor:
                    cursor.execute("SELECT cash FROM summary_account WHERE user_id=?", (user_id,))
                    res = cursor.fetchone()
                    if res and res[0] is not None:
                        current_capital = float(res[0])
                        logger.info(f"[{this_date}] Live mode (Backtest): using available cash from DB summary_account: ¥{current_capital:,.2f}")
                    else:
                        logger.warning(f"[{this_date}] Live mode but no cash found in summary_account. Falling back to simulated capital: ¥{current_capital:,.2f}")
        else:
            logger.info(f"[{this_date}] Cumulative Realized P&L: ¥{cumulative_realized_pnl:,.2f}, Total Equity (Cash+Holdings): ¥{current_portfolio_nav:,.2f}, Avail Cash: ¥{current_capital:,.2f}")

        # Dynamic risk budgeting: max-drawdown hard constraint.
        # NAV here uses only realized P&L from sells strictly before today (past
        # data, no lookahead). Shrink exposure when in a drawdown from the peak.
        MAX_POSITIONS = _drawdown_cap(MAX_POSITIONS, current_portfolio_nav)

        # ── Review-based strategy adjustments (ts_7AZ_96MA_flow_review) ──
        # The review strategy writes /tmp/review_adjustments.json after daily
        # analysis. Apply sentiment-driven position/hold-day overrides here.
        #
        # ts_switch_by_regime is in this allowlist because it DELEGATES to a review
        # strategy: the delegate writes the very same file. Gating on the src name
        # alone left every review adjustment unapplied in a switch run — and the
        # review is a big lever (on the 2026 default run it RAISED MAX_POSITIONS 105
        # times, LOWERED it 58), so the switch traded under the base cap the whole
        # way and lost ~35pp of its 2026 window against the un-switched default.
        # Non-review srcs are deliberately absent: for them the file is another
        # strategy's state and applying it would be a cross-strategy leak.
        _review_path = os.getenv('REVIEW_ADJUSTMENTS_PATH', '/tmp/review_adjustments.json')
        # For a delegating wrapper the review belongs to the DELEGATE: the turning arm
        # writes none, so a stale flow review must not resize a 2-slot book. `_switch_delegate`
        # is resolved above from the same schedule that picks tonight's arm.
        _review_src = _switch_delegate or src
        if _review_src in ('ts_7AZ_96MA_flow_review', 'ts_7AZ_96MA_flow_review_size4',
                           'ts_7AZ_96MA_flow_review_dd20', 'ts_7AZ_96MA_flow_hold', 'ts_7AZ_96MA_flow_hold_trade', 'ts_7AZ_96MA_flow_hold_hold5_bear_c2',
                           'ts_7AZ_96MA_flow_review_longterm',
                           'ts_switch_by_regime', 'ts_flow_turning') \
                and os.path.exists(_review_path):
            try:
                with open(_review_path) as _rf:
                    _review = json.load(_rf)
                _sentiment = _review.get('sentiment', 'fermenting')
                _pos_override = _review.get('max_positions_override')
                _hold_mult = _review.get('holding_days_mult', 1.0)
                _tp_agg = _review.get('tp_aggressiveness', 1.0)
                _sl_tight = _review.get('sl_tightness', 1.0)

                if _pos_override is not None:
                    logger.info(
                        f"[{this_date}] Review sentiment={_sentiment}: "
                        f"positions {MAX_POSITIONS}→{_pos_override}"
                    )
                    # Optional regime cap on the review's breadth (POS_REGIME_CAP=true).
                    # Off by default = unchanged. The per-regime limits already exist as
                    # MAX_POS_<REGIME>; the review supersedes them, so CAP rather than replace.
                    if os.getenv('POS_REGIME_CAP', 'false').lower() in ('true', '1', 'yes'):
                        _regime_cap = regime_max_positions.get(regime, 10)
                        if _pos_override > _regime_cap:
                            logger.info(f"[{this_date}] POS_REGIME_CAP (regime {regime}): "
                                        f"positions {_pos_override}→{_regime_cap}")
                        _pos_override = min(_pos_override, _regime_cap)
                    MAX_POSITIONS = _pos_override

                # Apply holding_days_mult and TP/SL adjustments via env override
                # for this date only. get_regime_config reads HOLD_DAYS_MULT each
                # call, and _adaptive_tp_sl uses the regime's stop_loss_pct.
                # The helper also CLEARS each key when the review returns 1.0 —
                # skipping instead of clearing would let an earlier date's
                # override leak into every later date (see its docstring).
                apply_review_env_overrides(_hold_mult, _tp_agg, _sl_tight)
            except Exception as _re:
                logger.warning(f"[{this_date}] Failed to apply review adjustments: {_re}")

        pass_app_positions = app_positions if (is_live and this_date >= today) else None
        pass_app_running_orders = app_running_orders if (is_live and this_date >= today) else None

        # Step 2: Create smart orders from picks and save to database
        smart_output_file = create_smart_orders_from_picks(
            pick_output_file, 
            user_id=user_id, 
            current_capital=current_capital,
            app_positions=app_positions,
            app_running_orders=app_running_orders,
            is_live=is_live
        )

        # Step 3: Analyze orders and generate reports
        analyzer = OrderAnalyzer(smart_orders_file=smart_output_file, user_id=user_id)
        # Step 3.1: Generate daily execution report — meaningful for past dates
        # AND for today once the market has closed (>15:00, OHLCV now available).
        include_today = (this_date == today) and _after_market_close()
        if (this_date < today) or include_today:
            analyzer.generate_daily_report(this_date, os.path.join(REPORT_PATH, f'report_orders_{this_date}.md'), cumulative_realized_pnl)
        else:
            logger.info(f"[{this_date}] Future/today date — skipping daily report (no OHLCV data yet).")

        # Step 3.2: Adjust orders based on this_date close
        #analyzer.adjust_orders(this_date, os.path.join(REPORT_PATH, f'adjusted_orders_{this_date.replace("-", "")}.json'))

        if this_date != dates[-1]:
            # Skip API rate limit sleep if running offline backtest
            sleep_time = 0.01 if (not backtest_search and not backtest_ai) else 30.0
            time.sleep(sleep_time)

    if not analyzer:
        logger.info("No orders were processed in the given date range.")
        return
    # Step 4: Generate period report — meaningful for historical ranges, and for
    # a range ending today once the market has closed (>15:00, OHLCV available).
    include_end = (end_date == today) and _after_market_close()
    if (end_date < today) or include_end:
        analyzer.generate_period_report(start_date, end_date, os.path.join(REPORT_PATH, f'report_period_{start_date}_{end_date}.md'))
    else:
        logger.info(f"Period report skipped: end_date {end_date} is today/future — no historical OHLCV or benchmark data available.")

    logger.info("All reports generated successfully!")


if __name__ == '__main__':
    _valid_sources = ['ts_go', 'ts_daily',
                      'ts_longup', 'ts_hma', 'ts_96MA', 'ts_7AZ_96MA', 'ts_7AZ_96MA_flow', 'ts_7AZ_96MA_flow_v2', 'ts_7AZ_96MA_flow_review', 'ts_7AZ_96MA_flow_review_size4', 'ts_7AZ_96MA_flow_review_dd20', 'ts_7AZ_96MA_flow_hold', 'ts_7AZ_96MA_flow_hold_trade', 'ts_7AZ_96MA_flow_hold_hold5_bear_c2', 'ts_7AZ_96MA_flow_review_longterm', 'ts_7AZ', 'ts_7AZ_grok', 'ts_ao_er', 'ts_multi_swing_defensive', 'ts_multi_skills',
 'ts_switch_by_regime', 'ts_turning_point', 'ts_flow_turning', 'ts_switch_momentum']

    parser = argparse.ArgumentParser(
        description='Backtest Trading Script — A-Shares T+1 backtesting engine.\n'
                    'Picks stocks from hot sectors, creates/adjusts smart orders,\n'
                    'executes buy/sell triggers, and generates per-day + period reports.',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python backtest/engine.py 20250101 20250331 ts_7AZ
  python backtest/engine.py 20250101 20250331 ts_7AZ_96MA
  python backtest/engine.py 20250101 20250331 ts_daily --no-search
  python backtest/engine.py 20250101 20250331 ts_go --resume
  python backtest/engine.py 20250101 20250331 ts_7AZ_96MA --user-id 2
        """
    )

    parser.add_argument('start_date',
                        help='Start date in YYYYMMDD format')
    parser.add_argument('end_date',
                        help='End date in YYYYMMDD format')
    parser.add_argument('src', nargs='?', default=None,
                        choices=_valid_sources,
                        help='Strategy source. Omit it to use DEFAULT_STRATEGY from .env '
                             '(falling back to ts_7AZ_96MA_flow_review — production)')
    parser.add_argument('--user-id', type=int, default=1,
                        help='User ID for trading account (default: 1)')
    parser.add_argument('--search', action=argparse.BooleanOptionalAction, default=True,
                        help='Enable search providers (default: True)')
    parser.add_argument('--ai', action=argparse.BooleanOptionalAction, default=True,
                        help='Enable AI analysis (default: True)')
    parser.add_argument('--resume', action='store_true', default=False,
                        help='Resume an interrupted backtest without wiping DB')
    parser.add_argument('--cash', type=float, default=None,
                        help='Initial cash for the simulated account '
                             '(default: config portfolio_config.initial_cash, e.g. 600000)')

    args = parser.parse_args()

    if args.cash is not None:
        INITIAL_CASH = float(args.cash)   # module-level: rebinds the global used by pick_orders_trading
        logger.info(f"Initial cash overridden via --cash: ¥{INITIAL_CASH:,.2f}")

    start_date = args.start_date
    end_date = args.end_date
    src = args.src
    user_id = args.user_id
    backtest_search = args.search
    backtest_ai = args.ai
    resume = args.resume

    # Strategy resolution: CLI positional wins, else DEFAULT_STRATEGY from .env.
    # Then force that strategy's .env section into the environment so its values
    # replace same-named keys set globally in .env or read from config.json.
    from backtest.utils.strategy_env import apply_strategy_env, default_strategy, redact

    if not src:
        src = default_strategy(fallback='ts_7AZ_96MA_flow_review', known=_valid_sources)
        logger.info(f"Strategy taken from .env DEFAULT_STRATEGY: {src}")
    _scoped_out: list[str] = []
    _section_keys = apply_strategy_env(src, neutralized=_scoped_out)
    # Tell every child process (backtest.cli's per-session sizing, strategy subprocesses)
    # that the sections were resolved deliberately. Without this mark, cli.py strips
    # section-scoped MAX_POS_* so a live run can never inherit a backtest's book size.
    from backtest.utils.strategy_env import ENV_APPLIED_MARK, export_scoped_out
    os.environ[ENV_APPLIED_MARK] = src or '1'
    # Children re-read .env flat; tell them which keys this run deliberately removed.
    export_scoped_out(_scoped_out)
    # Strategy identity knobs (sizing, gates) — setdefault, so an explicit env value wins.
    _pinned = apply_strategy_pins(src)
    if _pinned:
        logger.info(f"Strategy pins [{src}]: " +
                    ", ".join(f"{k}={os.environ.get(k)}" for k in _pinned))
    if _section_keys:
        _shown = ", ".join(
            f"{k}=<redacted>" if redact(k) else f"{k}={os.environ.get(k)}"
            for k in _section_keys
        )
        logger.info(f"Applied .env section [{src}]: {_shown}")
    if _scoped_out:
        logger.info(f"Scoped out .env keys owned by other strategies: "
                    f"{', '.join(sorted(set(_scoped_out)))}")

    print(f"DEBUG: Running with start_date={start_date}, end_date={end_date}, src={src}, "
          f"resume={resume}, backtest_search={backtest_search}, backtest_ai={backtest_ai}")
    REPORT_PATH = os.path.join(REPORT_PATH, f'{start_date}_{end_date}_{src}')
    os.makedirs(REPORT_PATH, exist_ok=True)
    # Cross-run review state must not leak into a fresh run.
    # /tmp/review_adjustments.json persists between runs, and the day-1 engine
    # loop reads it BEFORE the strategy writes a fresh one — so a new backtest
    # inherited the PREVIOUS run's ending sentiment (e.g. max_positions_override
    # =7, sl_tightness 0.6) for its first day, silently changing day-1 sizing and
    # compounding into a different total. Two identically-configured runs
    # therefore diverged depending on whatever ran before them. Deleting it here
    # makes day 1 start from the strategy's own fresh (no-history) assessment.
    # Not deleted on --resume: a resumed run should keep its own last state.
    if not resume:
        _stale_review = os.getenv('REVIEW_ADJUSTMENTS_PATH', '/tmp/review_adjustments.json')
        if os.path.exists(_stale_review):
            try:
                os.unlink(_stale_review)
                logger.info(f"Removed stale {_stale_review} (cross-run review-state cleanup).")
            except OSError as _e_stale:
                logger.warning(f"Could not remove {_stale_review}: {_e_stale}")
    # Set env for post_market_review._advance_rate() — prevents picking up
    # stale pick_stocks files from other backtest runs (causes non-reproducible
    # sentiment drift across runs with different end dates).
    os.environ['REVIEW_RESULTS_DIR'] = REPORT_PATH

    # We must wipe the actual DB file being used by DBTEST (usually db/test_imobile.db)
    # since it's already instantiated at import time.
    from shared.db.db import DBTEST_IMOBILE_FILE

    # Programmatic DB Clean Wipe and Reinitialization Guard
    if not resume:
        import os
        logger.info(f"Clean backtest initiated. Programmatically wiping old reports and "
                    f"re-initializing database: {DBTEST_IMOBILE_FILE}")

        # Remove old reports in REPORT_PATH
        if os.path.exists(REPORT_PATH):
            for file in os.listdir(REPORT_PATH):
                file_path = os.path.join(REPORT_PATH, file)
                try:
                    if os.path.isfile(file_path):
                        os.unlink(file_path)
                except Exception as e_del:
                    logger.debug(f"Failed to delete {file_path}: {e_del}")

        # Remove any SQLite WAL/journal files
        for ext in ['', '-wal', '-shm']:
            db_file = f"{DBTEST_IMOBILE_FILE}{ext}"
            if os.path.exists(db_file):
                try:
                    os.unlink(db_file)
                except Exception as e_del:
                    logger.debug(f"Failed to delete {db_file}: {e_del}")

        # Re-initialize empty SQLite database from schema
        os.system(f"sqlite3 {DBTEST_IMOBILE_FILE} < shared/db/imobile.sql")
        logger.info("Successfully re-initialized empty backtesting database.")
    else:
        logger.info(f"Resuming backtest. Existing files in {REPORT_PATH} and database "
                    f"{DBTEST_IMOBILE_FILE} will be preserved.")

    try:
        pick_orders_trading(start_date=start_date, end_date=end_date, user_id=user_id,
                            src=src, resume=resume, backtest_search=backtest_search,
                            backtest_ai=backtest_ai)
    except Exception as e:
        import traceback
        traceback.print_exc()
        logger.error(f"Error during automatic order picking: {e}")
        raise e
    finally:
        pass
