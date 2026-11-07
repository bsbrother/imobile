# Execution realism — what the +107.12 % actually assumes

`ts_7AZ_96MA_flow_review_size4_dd20` returns **+107.12 % / −14.83 % maxDD** on 2026-01-01 → 10-31
under the shipped backtest's fill model. That model makes three assumptions a live account cannot
make. This page measures what happens when they are removed — nothing about selection changes.

## The three assumptions

1. **Every buy fills at the open**, whatever limit the order carried (`BUY_OPEN_PRICE=true`).
   Measured on the nominal run: **198 of 431 fills (46 %) printed above the order's own limit
   price**, some by 30–42 %.
2. **No slippage** — `BUY_SLIPPAGE_PCT` and `SELL_SLIPPAGE_PCT` both default to 0.
3. **Commission 0.00341 %** (a placeholder; real retail is ~0.025 %, minimum ¥5). Stamp duty
   0.05 % on sells was already modelled, T+1 too, and limit-up opens were already refused.

## The realistic run

```
env FLOW_SIZE_SLOTS=4 FLOW_MAX_DD20=5 EXEC_REALISM=1 python backtest/engine.py \
    20260101 20261031 ts_7AZ_96MA_flow_review --no-search --no-ai
```
`EXEC_REALISM=1` sets `BUY_OPEN_PRICE=0`, `COMMISSION_RATE=0.00025`,
`BUY_SLIPPAGE_PCT=0.0015`, `SELL_SLIPPAGE_PCT=0.0015`.

| | nominal | realistic |
|---|---:|---:|
| return | **+107.12 %** | **−8.07 %** |
| maxDD | −14.83 % | −25.10 % |
| final ¥ (from 600k) | 1,242,693 | 551,551 |
| mean deployed | 29.2 % | 16.9 % |
| buy attempts / fills | 430 / 431 (91.7 %) | **622 / 228 (36.7 %)** |
| zero-fill sessions | 46 | **111** |

Of the 394 rejected attempts in the realistic arm, **224 were "price low did not reach limit
price"** — the stock gapped above the order's limit and never traded back down to it that day.
That is the strategy's own signature: the names it picks are the ones that gap up.

Month by month (nominal → realistic):

```
Jan  +6.03 -> -0.20      May +23.45 -> +20.92     Sep  -2.37 -> +0.22
Feb +15.41 -> +9.53      Jun +33.44 ->  +0.70     Oct -10.25 -> -2.29
Mar  -4.26 -> -8.51      Jul  -0.88 ->  -8.17
Apr +11.42 -> -17.49     Aug +10.90 ->  +1.74
```

## What this means

The 107 % is not "the strategy makes 107 % and costs take a bite". The edge *is* the fill: the
book buys continuation right at the open and is paid for it. Take the chase away and the same
selection loses money — the losers still get bought (they did not gap), the winners are the ones
you cannot get filled on.

Costs alone are ~15 pp of the number at this turnover (183x capital per year, ¥110M of notional on
a ¥600k account, 0.15 %/side + 0.025 % commission + 0.05 % stamp ≈ 0.4 % per round trip).

So there are two honest statements, and they answer different questions:

- **If you chase the open** (market order at 09:30, real costs) the strategy is still directionally
  the same book, and the achievable number is the "costs-only" arm — see below.
- **If you trade it the way a pre-market limit order actually works** (limit at the picker's
  target, ~prev close + 3 %), you cannot get into most of the trades that make the money, and the
  result is negative.

Neither is 107 %. The strategy needs either a lower-turnover design or an execution that can
reliably buy a gapping open — and the second is not something a retail account can count on.

## Reproducing

```
trading_test/run_flow_2026_realism.sh     # EXEC_REALISM=1 arm
trading_test/fill_stats.py <result-dir>   # attempts, fills, rejection reasons per run
trading_test/monthly_nav.py <result-dir>  # month-by-month NAV, maxDD, exposure
```

Tests: `tests/test_exec_model.py` pins the decision table (`open ≤ limit` → open fill, gap above
limit that returns → limit fill, gap that never returns → no fill), the cost arithmetic, and that
the shipped defaults are reproduced exactly when `EXEC_REALISM` is unset.
