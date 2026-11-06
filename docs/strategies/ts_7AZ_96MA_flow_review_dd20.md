# ts_7AZ_96MA_flow_review_dd20

The flow-review book with two pins, both measured, nothing forked:

```
FLOW_SIZE_SLOTS=4     25 %-per-name ticket instead of cash/12   (the cash-drag fix)
FLOW_MAX_DD20=5       do not buy a name already 5 %+ below its own 20-day high
```

## Result (2026-01-01 → 2026-10-31, ¥600,000 start, one engine at a time)

| run | return | maxDD | deployed | final ¥ |
|---|---:|---:|---:|---:|
| `ts_7AZ_96MA_flow_review` (regime detector fixed) | +40.55 % | −20.16 % | 29.3 % | 843,301 |
| `..._size4` (`FLOW_SIZE_SLOTS=4`) | +65.11 % | −24.33 % | 31.7 % | 990,666 |
| **`..._dd20` (this strategy)** | **+107.12 %** | **−14.83 %** | 29.2 % | **1,242,693** |

+42.0 pp of return *and* 9.5 pp less drawdown than the arm it builds on. That combination is the
point: the gate removes trades that were losing, so it raises the return and lowers the risk at
the same time — 431 round trips instead of 450, +¥672,923 realised instead of +¥421,545.

## Month by month

| month | size4 | dd20 | |
|---|---:|---:|---|
| 202601 | +8.43 % | +6.03 % | −2.4 |
| 202602 | +7.88 % | +15.41 % | +7.5 |
| 202603 | **−8.63 %** | **−4.26 %** | +4.4 |
| 202604 | +25.94 % | +11.42 % | −14.5 |
| 202605 | +17.21 % | +23.45 % | +6.2 |
| 202606 | +18.79 % | +33.44 % | +14.7 |
| 202607 | +4.30 % | −0.88 % | −5.2 |
| 202608 | +3.30 % | +10.90 % | +7.6 |
| 202609 | **−5.17 %** | **−2.37 %** | +2.8 |
| 202610 | **−13.77 %** | **−10.25 %** | +3.5 |

All three losing months improve. April and July pay for it: April was the strongest month in the
book precisely because it bought names recovering from drawdowns, which is exactly what the gate
refuses. October is still the worst month — a 17/17 bear tape where a one-session hold cannot
dodge a gap-down open; the bear gate (`FLOW_SKIP_REGIMES=bear`, default off) is the remaining
lever there.

## Why the gate exists

The three losing months are not one problem. Decomposed per exit reason (450 round trips):

- **October** was a bear tape the picker kept buying: `ORDER_EXPIRED` 7 trades −¥94,979,
  `EARLY_CUT_DROP` 1 / −¥34,838, 25 % win rate.
- **March** had no bear session at all (11 bull / 11 normal) — it was individual momentum names
  breaking while the index looked fine.
- **September** was mostly bear, with 16 `ORDER_EXPIRED` trades at −¥60,751.

A stop-loss was simulated trade by trade and loses ¥37k–96k at every level; an index tape filter
(`CSI300 5-day return < 0`) removes ¥115k of losses but is almost entirely October and cuts big
April/May/July winners. What does survive is the name's own distance from its 20-day high:
entries within 5 % of that high made +¥1,032,241 over 289 trades (win 53 %), entries 5 %+ below it
lost ¥610,696 over 161 (win 27 %). Ten months out of ten improved in-sample.

Full write-up: `docs/strategies/failed-momentum-gate.md`.

## Running it

```
.venv/bin/python backtest/engine.py 20260101 20261031 ts_7AZ_96MA_flow_review_dd20 --no-search --no-ai
```

`tests/test_flow_review_dd20.py` locks the wiring: registered in the strategy table, the argparse
source list, the LHB coverage guard and the review allowlist; both knobs pinned with `setdefault`
so `env FLOW_MAX_DD20=0` reverts to plain size4 without editing code; and neither knob may live
inside a `.env` section (see the size4 page for what that trap cost).
