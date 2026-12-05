# trading_test — what each script is for

One line per script: what it measures, the window, and the strategy it drives. These are experiment
logs, not a library — most are single-purpose runs whose numbers are quoted in `docs/strategies/`
and `CHANGELOG.md`. Run them from the repo root; each writes a results dir and a log under `logs/`.

Housekeeping (2026-11-13): the eight one-off orchestration/superseded scripts were removed —
`finish_all.sh`, `queue_switch_runs.sh`, `queue_switch_rerun.sh`, `run_detached_switch.sh` (all
"wait for X, then run Y in a detached session" wrappers whose runs finished), plus
`run_flow_2026_noreview.sh` (superseded by `run_flow_2026_turnover.sh`), `run_2026_jan_oct.sh`
(superseded by the `run_flow_2026_*` families), `run_flow_review_both.sh` (that is the plain CLI
command) and `run_regime_switch.sh` (superseded by `run_switch.sh` + `ab_2024_arms.sh`). They are in
git history at `b64b26d`.

## The live book (2026, flow-hold family)

| script | what it measures | result |
|---|---|---|
| `run_flow_2026_holdstrategy.sh` | the multi-session hold book at two clocks, real costs | hold 5 (+42.18 %) vs hold 9 (−9.24 %) |
| `run_flow_2026_holdconv.sh` | concentration ladder on the hold book with the bear gate | 3 names +57.43 %, 2 names +110.60 % |
| `run_flow_2026_holddef.sh` | two defensive variants of the hold book | — |
| `run_flow_2026_c2strict.sh` | the 2-name book with **limit** fills instead of fill-at-open | +23.52 % |
| `run_flow_2026_c2liq.sh` | 2 names + liquidity gate + 0.50 %/side | +17.11 % / −30.15 % |
| `run_flow_2026_4liq.sh` | same cost model, 4 names | +28.05 % / −20.66 % |

The last two numbers are why `ts_7AZ_96MA_flow_hold_trade` exists; both are also reproducible by
name now (`python backtest/engine.py 20260101 20261031 ts_7AZ_96MA_flow_hold_trade`).

## The flow book before the hold clock (2026)

| script | what it measures |
|---|---|
| `run_flow_2026_oct.sh` | the baseline Jan–Oct 2026 run of `ts_7AZ_96MA_flow` |
| `run_flow_2026_bear.sh` | does withholding new entries in a bear tape pay? |
| `run_flow_2026_size.sh` | capital deployment: cash/12 left 70 % of NAV idle |
| `run_flow_2026_conc.sh` | concentration arms (slots × cap) |
| `run_flow_2026_dd20.sh` | failed-momentum gate on the size4 pipeline — the +107.12 % record |
| `run_flow_2026_turnover.sh` | turnover reduction, priced realistically |
| `run_flow_2026_realism.sh` | the dd20 config under honest execution |
| `run_flow_2026_regimefix.sh` | re-measure with a working regime detector, with/without bear gate |
| `run_flow_2026_hold.sh` | hold-clock and concentration arms |
| `early_cut_ab.sh`, `early_cut_ab_2023.sh` | does the T+1 early-weakness cut help? (2026 / 2023) |

## Turning point / switch families

| script | what it measures |
|---|---|
| `run_turning_point_both.sh` | `ts_turning_point` on both windows, plain command, no env |
| `run_turning_2024_2026.sh` | continuous 2024-01 → 2026-09 run of the 2-slot arm |
| `ab_turning_2025_pair.sh` | 2025 A/B, both arms in one batch (same data vintage) |
| `ab_turning_2026_conc.sh` | the same arm on 2026-01→09 |
| `run_conc2_2024.sh` | 2024 A/B: 2-slot concentration vs the plain 2024 run |
| `ab_2024_arms.sh` | 2024 arms, sequential (they share the ledger) |
| `ab_switch_momentum.sh` | `ts_switch_momentum` over both measured windows |
| `run_switch.sh` | one parameterised switch run (holdout / flatten modes) |
| `ab_flowturn_2026.sh`, `ab_flowturn_fill.sh` | `ts_flow_turning`: control vs insert / fill modes |

## Harnesses and utilities

| script | what it does |
|---|---|
| `run_sweep.sh` | run a queue of backtests one at a time, backing each up |
| `run_pair.sh` | shipped-stop vs no-stop configs back to back, with test seams |
| `test_run_pair.sh` | exercises `run_pair.sh`'s failure paths without launching an engine |
| `verify_size4_strategy.sh` | proves a strategy name reproduces the arm it was built from |
| `prune_results.sh` | keep one best-return run per window, prune the rest (archives first) |
