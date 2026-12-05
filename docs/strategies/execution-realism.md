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

## The three arms, one selection

| arm | fills | return | maxDD | final ¥ | what it assumes |
|---|---:|---:|---:|---:|---|
| nominal | 431/470 | **+107.12 %** | −14.83 % | 1,242,693 | open always fills, no costs |
| `EXEC_REALISM=costs` | 410/450 | **+34.33 %** | −19.93 % | 805,968 | you chase the open, pay 0.025 % + 0.15 %/side + stamp |
| `EXEC_REALISM=1` | 228/622 | **−8.07 %** | −25.10 % | 551,551 | a pre-market limit at the picker's price |

So the 107 % splits into two independent gifts:

- **Costs cost 73 pp** (+107.12 % → +34.33 %) at 183x annual turnover. This one is simply paid by
  anyone who trades the book, whatever the fill.
- **The fill assumption costs another 42 pp** (+34.33 % → −8.07 %). 224 of the 394 rejections are
  "price low did not reach limit": the names gap above the limit and never come back. The book's
  edge *is* buying the gapping open, so a limit order at the picker's price cannot collect it.

Neither is 107 %. What is actually available is roughly **+34 % with a −20 % drawdown**, and only
if execution can reliably buy a gapping open at 09:30 (market-on-open style), which a retail
account cannot count on for the 20 %-band names this book prefers.

## The realistic run (limit fills)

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

## Why it collapses

Two independent effects, measured separately:

1. **Costs** — 183x capital turnover (¥110 M traded on a ¥600k account) at ~0.33 % a round trip.
   Charging only the costs, keeping the open fills, takes +107.12 % to +34.33 %.
2. **Fill selection** — the open-fill assumption buys the gap-ups, and the gap-ups are the winners.
   224 of the realistic arm's 394 rejections are "price low did not reach limit". A limit order at
   the picker's price cannot get into the trades that make the money, and does get into the ones
   that do not gap. That takes +34.33 % to −8.07 %.

Both are real for a retail account. What is left, if execution can reliably buy a gapping open at
09:30, is about **+34 % with a −20 % drawdown** — not 107 %. If it cannot, the answer is negative.

The path to a tradable version is not a better fill model, it is **less turnover**: fewer entries
(raise the pick threshold), longer holds (the one-session clock is the main cost driver: 183x
capital means the average position turns over every two sessions), and sizes that do not need the
top of the book. Every 0.1 % of round-trip friction at this turnover costs ~8–9 pp of annual
return, so a design that trades 3x less keeps ~50 pp of the same edge.

## Turnover reduction — tried, refuted

The natural fix for a book that pays ~0.43 % a round trip is to trade less. It does not work here,
because the edge decays faster than the cost falls. Both arms keep the same selection
(`FLOW_SIZE_SLOTS=4`, `FLOW_MAX_DD20=5`, `EXEC_REALISM=costs`) and change only how long the book
holds and how many names it opens per session:

| arm | buys | turnover | friction paid | realised | return | maxDD | exposure |
|---|---:|---:|---:|---:|---:|---:|---:|
| hold 1, no cap (**baseline**) | 410 | ¥88.4 M | ~¥177k | +¥306k | **+34.33 %** | −19.93 % | 29.7 % |
| hold 3, no cap | 375 | ¥74.9 M | ~¥150k | +¥194k | +18.22 % | −24.71 % | 26.2 % |
| hold 3, ≤2 entries/day | 201 | ¥56.5 M | ~¥113k | +¥115k | +8.49 % | −22.32 % | 20.6 % |

Per round trip, on ~¥108k tickets:

```
arm              gross/trip    friction/trip    net/trip
hold 1             +1.18k          -432          +746
hold 3             +0.92k          -400          +517
hold 3 + cap 2     +1.13k          -562          +572
```

Cutting trades does not improve the net per trade — it just does fewer of them. Hold 3 gave up
¥139k of gross P&L to save ¥27k of friction; the 2-entry cap gave up ¥255k of gross to save ¥64k.
Exposure fell in step (29.7 → 26.2 → 20.6 %), so the arms are also not risk-reducing: maxDD got
worse in both.

The structural reason: this is a one-session continuation book. The average gross move it captures
is ~1.1 %, the round trip costs ~0.43 %, so the net edge is ~0.66 % *per trade* and only exists if
the exit happens on that first session. Holding a second day gives the move back (hold 3 loses
16 pp); opening fewer names skips the same distribution of edges, best-first or not.

**Where that leaves it:** breakeven is around 0.5 % of round-trip friction — i.e. roughly 0.2 %/side
slippage plus fees. At 0.15 %/side the book keeps a thin positive net; at 0.3 %/side it is a loser;
at 0.05 %/side it is a genuinely decent strategy (~+50 %-ish). Everything therefore hinges on fill
quality, which is exactly the thing the backtest cannot model and which a 20 %-band retail order
cannot control.

## Reproducing

```
trading_test/run_flow_2026_realism.sh     # EXEC_REALISM=1 arm
trading_test/fill_stats.py <result-dir>   # attempts, fills, rejection reasons per run
trading_test/monthly_nav.py <result-dir>  # month-by-month NAV, maxDD, exposure
```

Tests: `tests/test_exec_model.py` pins the decision table (`open ≤ limit` → open fill, gap above
limit that returns → limit fill, gap that never returns → no fill), the cost arithmetic, and that
the shipped defaults are reproduced exactly when `EXEC_REALISM` is unset.
