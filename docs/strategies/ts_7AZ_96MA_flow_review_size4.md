# ts_7AZ_96MA_flow_review_size4

The flow-review pipeline — CANSLIM/96MA selection, regime-adaptive 龙虎榜 institutional flow,
post-market review overlay, one-session hold clock — with **one knob changed: position size**.

## The change

`FLOW_SIZE_SLOTS=4`. The shared sizing path divides the day's cash by the position count:

    per_ticket = max(initial_cash, cash) / FLOW_SIZE_SLOTS      (capped at 25 % of that base)

Shipped behaviour has no override, so the divisor is the live position cap — 12 in
`backtest/config.json` — and every ticket is ~1/12 of the account. But the picker funds only
2-3 names per session and holds each for a single session, so that divisor left the book at
**29.3 % deployed** through 2026: 70 % of the account sat in cash earning nothing, whatever the
picks did.

Dividing by 4 instead is not more leverage on a fixed book; it is the same book deploying a
larger share of itself, and because the engine funds picks in list order, the bigger ticket lands
on the highest-ranked names before cash runs out.

## Measured ladder (2026-01-01 → 2026-10-31, ¥600,000 start)

Every arm: same data vintage (`db_cache` untouched between arms), one engine at a time, review
overlay active, `--no-search --no-ai`, results compared from the daily NAVs in
`report_orders_*.md`.

| arm | return | maxDD | mean deployed | median ticket |
|---|---|---|---|---|
| `ts_7AZ_96MA_flow_review` (regime detector fixed) | +40.55 % | −20.16 % | 29.3 % | ¥48.3k |
| `..._size6` (`FLOW_SIZE_SLOTS=6`) | +56.43 % | −18.68 % | 29.1 % | ¥93.6k |
| **`..._size4` (`FLOW_SIZE_SLOTS=4`) — this strategy** | **+65.11 %** | **−24.33 %** | **31.7 %** | **¥139.5k** |
| `..._size4` + `FLOW_SKIP_REGIMES=bear` | +60.73 % | −12.89 % | 26.1 % | ¥133.1k |
| `..._hold2_bear` (2-day clock + gate) | +63.03 % | −16.80 % | 23.8 % | ¥131.2k |
| `..._size3par_bear` (`FLOW_SIZE_SLOTS=3`, 40 % cap) | +29.47 % | −19.87 % | 26.6 % | ¥144.0k |

`size4` is the best return and the configuration this strategy pins. Two arms beat it on
risk-adjusted terms and both are one `.env` line away, not enabled:

- `FLOW_SKIP_REGIMES=bear` → +60.73 %/−12.89 %, return/DD 4.71 vs 2.68
- the bear gate plus `FLOW_MAX_HOLD_DAYS=2` → +63.03 %/−16.80 %

Nothing else in the pipeline is pinned: picking, filtering, exits, the review overlay and the
hold clock are byte-identical to `ts_7AZ_96MA_flow_review`.

## Prerequisite that shapes the number

The predecessor's `_detect_regime_cached()` imported `backtest.market_regime`, which does not
exist, and a bare `except` turned the `ModuleNotFoundError` into a silent `'normal'`. Every
regime-conditional threshold therefore ran the normal profile, and every skip-regime experiment
reproduced its baseline to the cent. Fixed in commit `3f4a329` — this strategy is measured with
the real detector, which is why its un-gated parent reads +40.55 % here and not the +51.31 %
measured before the fix.

## Running it

```
.venv/bin/python backtest/engine.py 20260101 20261031 ts_7AZ_96MA_flow_review_size4 --no-search --no-ai
```

The `.env` section `# ── ts_7AZ_96MA_flow_review_size4 ──` carries `FLOW_SIZE_SLOTS=4`; the
script also pins it with `os.environ.setdefault`, so an explicit `env FLOW_SIZE_SLOTS=12` reverts
to shipped sizing for an A/B without touching the file.

Exit and test wiring: registered in the engine's strategy table, the argparse source list, the
LHB coverage guard and the review allowlist; `tests/test_flow_review_size4.py` locks all four.

## Known cost

Drawdown scales with deployment: −24.33 % here against −20.16 % for the shipped sizing, and
October 2026 alone was −13.77 % because a one-session hold cannot dodge a gap-down tape. That is
what the (default-off) bear gate is for.
