"""ts_7AZ_96MA_flow_review_size4 — the flow-review pipeline with 25 %-per-name sizing.

What changed, and why it exists
-------------------------------
The shipped `ts_7AZ_96MA_flow_review` sizes every BUY at `cash / max_positions`, and the live
position cap in `backtest/config.json` is 12, so a ticket is ~1/12 of the account. But the
picker funds only 2-3 names per session and holds each for one session, so that divisor left
the book at **29.3 % deployed** through 2026 and 70 % of the account in cash.

`FLOW_SIZE_SLOTS=4` divides by four instead of twelve. Measured on 2026-01-01 → 2026-10-31
(¥600k start, one engine at a time, identical data vintage, review active as shipped):

    ts_7AZ_96MA_flow_review            +51.31 % / -19.63 %   expo 28.8 %   ticket ¥48.5k
    ts_7AZ_96MA_flow_review (regime
      detector fixed, see below)       +40.55 % / -20.16 %   expo 29.3 %   ticket ¥48.3k
    ts_7AZ_96MA_flow_review_size6      +56.43 % / -18.68 %   expo 29.1 %   ticket ¥93.6k
    ts_7AZ_96MA_flow_review_size4      +65.11 % / -24.33 %   expo 31.7 %   ticket ¥139.5k
    ... + FLOW_SKIP_REGIMES=bear       +60.73 % / -12.89 %   expo 26.1 %   ticket ¥133.1k

`size4` is the best-return arm and the one this strategy pins. The bear-gated variant gives up
4.4 pp of return for less than half the drawdown (return/DD 4.7 vs 2.7); it is one `.env` line
away (`FLOW_SKIP_REGIMES=bear`) and is NOT enabled here, so this strategy reproduces the
`+65.11 %` arm exactly.

Also relevant, because the numbers above depend on it: the predecessor's
`_detect_regime_cached` imported a module path that does not exist, and a bare `except` turned
that into a silent `'normal'`. That is fixed (commit `3f4a329`); every run from then on — this
strategy included — uses the real regime, which is why the un-gated baseline reads 40.55 % here
rather than the 51.31 % measured with the broken detector.

Nothing else is pinned: the picker, the LHB filter, the review overlay, exits and the hold
clock are exactly what `ts_7AZ_96MA_flow_review` runs.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

# Pin the one knob that changed. setdefault, so an explicit `env FLOW_SIZE_SLOTS=... ` still
# wins (the A/B harness and the .env section both rely on that).
os.environ.setdefault('FLOW_SIZE_SLOTS', '4')

from backtest.strategies.ts_7AZ_96MA_flow_review import run  # noqa: E402  (after the env pin)

if __name__ == "__main__":
    import pandas as pd
    from backtest.utils.trading_calendar import convert_trade_date

    _argv = [a for a in sys.argv[1:] if a != '--lookahead']
    _lookahead = '--lookahead' in sys.argv[1:]
    _target = (convert_trade_date(_argv[0]) if _argv
               else str(pd.Timestamp.today().strftime('%Y%m%d')))
    run(_target, lookahead=_lookahead)
