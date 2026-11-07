# ts_7AZ_96MA_flow_review_dd20

> **Read this first:** the +107.12 % below is a *fill-model* number. The shipped model books every
> buy at the session open whatever limit the order carried, charges 0.00341 % commission and no
> slippage. 198 of the 431 fills (46 %) printed above the order's own limit price. Re-run with
> limit-order fills and real costs the same selection returns **−8.07 %** (maxDD −25.10 %, 228
> fills from 622 attempts). See `docs/strategies/execution-realism.md` before quoting the 107 %.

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
refuses.

### October is still the hole — and the bear gate is not the answer

October ended −10.25 % on 7 round trips, every one a loser, −¥140,672 realised. That is not a
selection failure you can fix by sizing or stopping: a one-session hold cannot dodge a gap-down
open, and `EARLY_CUT_DROP` fires on the close of a day that is already −10 %.

The obvious lever, `FLOW_SKIP_REGIMES=bear`, was checked against this run's own trades and does
not pay any more:

| sessions | trades | realised |
|---|---:|---:|
| bear, October | 7 | **−¥140,672** |
| bear, June–September | 62 | **+¥225,640** |

Net bear-regime P&L is +¥84,968 over 69 trades, i.e. **positive**. Blanket-skipping bear entries
would have removed October's loss and about ¥226k of profit from the other bear months. The gate
was a useful crutch before the momentum filter existed (it took size4 from −24.33 % to −12.89 %
drawdown); with the momentum filter in place the bear tape no longer carries the same names, and
the crutch costs money. Left default-off, and the October problem is recorded as open rather than
"fixed" by a rule that only looks good in one month.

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

**This is now also what the plain strategy name does.** `engine.STRATEGY_PINS` pins
`FLOW_SIZE_SLOTS=4` and `FLOW_MAX_DD20=5` for `ts_7AZ_96MA_flow_review` (the DEFAULT_STRATEGY), so
a bare run reproduces this book; the separate `_dd20` script is kept as documentation and for
explicit naming. Pins are applied with `setdefault`, so `env FLOW_MAX_DD20=0 FLOW_SIZE_SLOTS=12`
still reproduces the old +40.55 % book for an A/B.

They live in `engine.py` and not in a `.env` section on purpose — see the `.env` note: a key that
lives only inside one strategy's section is deleted from the environment when a different
strategy runs, which silently disabled every A/B override.

`tests/test_strategy_pins.py` and `tests/test_flow_review_dd20.py` lock the wiring: registered in
the strategy table, the argparse source list, the LHB coverage guard and the review allowlist;
both knobs pinned with `setdefault`; other strategies untouched; no pin allowed inside a `.env`
section.
