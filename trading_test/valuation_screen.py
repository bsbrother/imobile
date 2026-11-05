#!/usr/bin/env python3
"""Valuation screen study: would a PE / PB / dividend-yield filter have dodged the bad months?

Applies the framework in docs/PE_PB_DYR.md to the round trips a backtest actually made:

  - PE (pe_ttm)   earnings the price is paying for
  - PB (pb)       asset floor
  - DYR (dv_ttm)  cash actually returned to shareholders

The doc's trap quadrants:
  low PE  + high PB          cyclical peak  (earnings spike, assets thin)
  low PB  + high PE          junk / impairment risk
  low PE  + low PB + low DYR fraud / paper profit
  low PE  + low PB + high DYR genuine value

Method
  1. Parse report_orders_*.md for BUY fills and SELL fills, pair them per symbol (FIFO),
     so every round trip has an entry date, exit date, realised P&L and exit reason.
  2. Attach PE/PB/DYR as of the session BEFORE the entry date — that is the session whose
     close produced the pick, so the filter is knowable at decision time (no look-ahead).
     Snapshots come from Tushare daily_basic(trade_date=...), cached under
     shared/data/valuation/.
  3. Score each candidate rule by the realised P&L it would have blocked, the winners it
     would also have blocked, and the per-month effect on the months that hurt.

Usage
  .venv/bin/python trading_test/valuation_screen.py 20260101_20261031_ts_7AZ_96MA_flow_review
"""
from __future__ import annotations

import glob
import os
import re
import sys
from collections import defaultdict

import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
CACHE = os.path.join(ROOT, 'shared', 'data', 'valuation')
os.makedirs(CACHE, exist_ok=True)


# ── 1. round trips ────────────────────────────────────────────────────────────
def parse_round_trips(run_dir: str):
    trips, open_buys = [], defaultdict(list)
    for f in sorted(glob.glob(os.path.join(run_dir, 'report_orders_*.md'))):
        date = os.path.basename(f)[14:22]
        txt = open(f, encoding='utf-8').read()
        for m in re.finditer(r'###\s+(\d{6}\.[A-Z]{2})\s*-\s*(.+?)\n(.*?)(?=\n### |\Z)', txt, re.S):
            sym, name, body = m.group(1), m.group(2).strip(), m.group(3)
            if 'BUY ORDER FILLED' in body:
                fp = re.search(r'Fill Price:\s*¥([\d.]+)', body)
                q = re.search(r'Quantity:\s*([\d,]+) shares', body)
                if fp and q:
                    open_buys[sym].append((date, float(fp.group(1)), int(q.group(1).replace(',', ''))))
            if 'SELL ORDER FILLED' in body:
                ep = re.search(r'Entry Price:\s*¥([\d.]+)', body)
                xp = re.search(r'Exit Price:\s*¥([\d.]+)', body)
                pnl = re.search(r'\*\*Realized P&L:\*\*\s*¥(-?[\d,]+\.\d\d)\s*\((-?[\d.]+)%\)', body)
                reason = re.search(r'Exit Reason:\s*(\S+)', body)
                if not (ep and xp and pnl):
                    continue
                entry_date = None
                if open_buys[sym]:
                    entry_date = open_buys[sym].pop(0)[0]
                trips.append(dict(sym=sym, name=name, entry_date=entry_date, exit_date=date,
                                  pnl=float(pnl.group(1).replace(',', '')), pct=float(pnl.group(2)),
                                  reason=reason.group(1) if reason else '?',
                                  month=date[:6]))
    return trips


# ── 2. valuation snapshots ────────────────────────────────────────────────────
def snapshot(trade_date: str) -> pd.DataFrame:
    path = os.path.join(CACHE, f'daily_basic_{trade_date}.csv.gz')
    if os.path.exists(path):
        return pd.read_csv(path, dtype={'ts_code': str})
    from backtest.data.provider import TushareDataProvider
    token = None
    for line in open(os.path.join(ROOT, '.env'), encoding='utf-8'):
        if line.strip().startswith('TUSHARE_TOKEN='):
            token = line.split('=', 1)[1].strip()
            break
    if not token:
        raise SystemExit('TUSHARE_TOKEN missing in .env')
    pro = TushareDataProvider(token).pro
    df = pro.daily_basic(trade_date=trade_date,
                         fields='ts_code,close,pe,pe_ttm,pb,dv_ratio,dv_ttm,total_mv,circ_mv')
    if df is not None and not df.empty:
        df.to_csv(path, index=False, compression='gzip')
    return df


def trading_days(run_dir: str):
    return [os.path.basename(f)[14:22] for f in sorted(glob.glob(os.path.join(run_dir, 'report_orders_*.md')))]


# ── 3. rules from docs/PE_PB_DYR.md ──────────────────────────────────────────
def flags(row) -> dict:
    pe, pb, dv = row.get('pe_ttm'), row.get('pb'), row.get('dv_ttm')
    if pd.isna(pe):
        pe = row.get('pe')
    f = {}
    f['no_data'] = pd.isna(pe) or pd.isna(pb)
    f['loss_making'] = bool(not pd.isna(pe) and pe <= 0)
    f['pe_gt_60'] = bool(not pd.isna(pe) and pe > 60)
    f['pe_gt_100'] = bool(not pd.isna(pe) and pe > 100)
    f['pb_gt_8'] = bool(not pd.isna(pb) and pb > 8)
    f['pb_gt_15'] = bool(not pd.isna(pb) and pb > 15)
    f['no_dyr'] = bool(pd.isna(dv) or dv <= 0.05)
    # the doc's quadrants
    f['trap_cyclical_peak'] = bool(not pd.isna(pe) and not pd.isna(pb) and pe < 20 and pb > 5)
    f['trap_junk'] = bool(not pd.isna(pe) and not pd.isna(pb) and pb < 1 and pe > 40)
    f['trap_fraud'] = bool(not pd.isna(pe) and not pd.isna(pb) and pe < 20 and pb < 1.5 and f['no_dyr'])
    f['value_zone'] = bool(not pd.isna(pe) and not pd.isna(pb) and pe < 20 and pb < 1.5 and not f['no_dyr'])
    return f


def main() -> int:
    run = sys.argv[1] if len(sys.argv) > 1 else '20260101_20261031_ts_7AZ_96MA_flow_review'
    run_dir = os.path.join(ROOT, 'backtest', 'results', run)
    trips = parse_round_trips(run_dir)
    days = trading_days(run_dir)
    prev = {d: days[i - 1] for i, d in enumerate(days) if i > 0}

    need = sorted({prev.get(t['entry_date']) for t in trips if t['entry_date']} - {None})
    print(f'{len(trips)} round trips, valuation needed for {len(need)} pick dates', flush=True)

    snaps = {}
    for i, d in enumerate(need, 1):
        try:
            snaps[d] = snapshot(d)
        except Exception as e:  # noqa: BLE001 — a missing date must not kill the study
            print(f'  !! {d}: {e}', flush=True)
        if i % 20 == 0:
            print(f'  fetched {i}/{len(need)}', flush=True)

    rows = []
    for t in trips:
        pick_date = prev.get(t['entry_date'])
        snap = snaps.get(pick_date)
        vals = {}
        if snap is not None and not snap.empty:
            hit = snap[snap['ts_code'] == t['sym']]
            if not hit.empty:
                vals = hit.iloc[0].to_dict()
        rec = dict(t)
        rec.update({k: vals.get(k) for k in ('pe', 'pe_ttm', 'pb', 'dv_ttm', 'close', 'circ_mv')})
        rec.update(flags(vals))
        rows.append(rec)

    df = pd.DataFrame(rows)
    out = os.path.join(ROOT, 'backtest', 'results', f'{run}__valuation.csv')
    df.to_csv(out, index=False)
    print(f'wrote {out}')

    covered = df['pe_ttm'].notna().sum() if 'pe_ttm' in df else 0
    print(f'valuation coverage: {covered}/{len(df)} trips\n')

    # realised P&L by month, with and without each candidate screen
    months = sorted(df['month'].unique())
    base = {m: df[df['month'] == m]['pnl'].sum() for m in months}
    print('month      trips    realised   ')
    for m in months:
        n = (df['month'] == m).sum()
        print(f'  {m}   {n:4d}   ¥{base[m]:>11,.0f}')

    rules = ['loss_making', 'pe_gt_100', 'pe_gt_60', 'pb_gt_15', 'pb_gt_8',
             'trap_cyclical_peak', 'trap_junk', 'trap_fraud']
    print('\nrule                      blocked   P&L blocked   winners blocked   win-rate after')
    for r in rules:
        if r not in df:
            continue
        blocked = df[df[r] == True]  # noqa: E712
        kept = df[df[r] != True]  # noqa: E712
        if blocked.empty:
            continue
        win_blocked = int((blocked['pnl'] > 0).sum())
        wr = (kept['pnl'] > 0).mean() * 100 if len(kept) else float('nan')
        print(f'  {r:<24} {len(blocked):5d}   ¥{blocked["pnl"].sum():>11,.0f}   '
              f'{win_blocked:5d}/{len(blocked):<5d}      {wr:5.1f}%')

    print('\nbad months, effect of blocking each rule (realised only):')
    for m in ('202603', '202609', '202610'):
        sub = df[df['month'] == m]
        if sub.empty:
            continue
        print(f'  {m}: base ¥{sub["pnl"].sum():,.0f} over {len(sub)} trips')
        for r in rules:
            if r not in sub:
                continue
            b = sub[sub[r] == True]  # noqa: E712
            if len(b) == 0:
                continue
            print(f'     {r:<22} blocks {len(b):3d} trips, ¥{b["pnl"].sum():>10,.0f}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
