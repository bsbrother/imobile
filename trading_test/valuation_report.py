#!/usr/bin/env python3
"""Read the valuation CSV written by valuation_screen.py and print the study tables.

    .venv/bin/python trading_test/valuation_report.py [run_name]
"""
from __future__ import annotations

import os
import sys

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUN = sys.argv[1] if len(sys.argv) > 1 else '20260101_20261031_ts_7AZ_96MA_flow_review'
CSV = os.path.join(ROOT, 'backtest', 'results', f'{RUN}__valuation.csv')

df = pd.read_csv(CSV, dtype={'sym': str})
df['month'] = df['month'].astype(str).str.zfill(6)
print(f'{len(df)} round trips, valuation on {int(df["pe_ttm"].notna().sum())} of them\n')

print('distribution of the three indicators at pick time:')
print(df[['pe_ttm', 'pb', 'dv_ttm']].describe().T[['count', 'mean', '50%', 'min', 'max']].round(2).to_string())

win, los = df[df.pnl > 0], df[df.pnl < 0]
print(f'\nwinners n={len(win)}  median PE {win.pe_ttm.median():.1f}  PB {win.pb.median():.2f}  DYR {win.dv_ttm.median():.2f}')
print(f'losers  n={len(los)}  median PE {los.pe_ttm.median():.1f}  PB {los.pb.median():.2f}  DYR {los.dv_ttm.median():.2f}')

def bucket(col, bins, labels, title):
    df['_b'] = pd.cut(df[col], bins, labels=labels)
    g = df.groupby('_b', observed=True).agg(n=('pnl', 'size'), pnl=('pnl', 'sum'),
                                            win_rate=('pnl', lambda s: (s > 0).mean() * 100),
                                            avg=('pct', 'mean'))
    print(f'\nby {title}:')
    print(g.round(1).to_string())

bucket('pe_ttm', [-np.inf, 0, 20, 40, 60, 100, np.inf], ['<=0', '0-20', '20-40', '40-60', '60-100', '>100'], 'PE (ttm)')
bucket('pb', [-np.inf, 1, 3, 5, 8, 15, np.inf], ['<1', '1-3', '3-5', '5-8', '8-15', '>15'], 'PB')
bucket('dv_ttm', [-np.inf, 0, 0.5, 1, 2, 4, np.inf], ['0', '0-0.5', '0.5-1', '1-2', '2-4', '>4'], 'dividend yield %')

rules = ['loss_making', 'pe_gt_100', 'pe_gt_60', 'pb_gt_15', 'pb_gt_8',
         'trap_cyclical_peak', 'trap_junk', 'trap_fraud']
print('\nrule effect (block the flagged trips, keep the rest):')
print('  rule                    blocked  P&L blocked  winners blocked  P&L kept   win% after')
for r in rules:
    if r not in df:
        continue
    blocked = df[df[r] == True]  # noqa: E712
    kept = df[df[r] != True]  # noqa: E712
    if blocked.empty:
        continue
    wb = int((blocked['pnl'] > 0).sum())
    print(f'  {r:<22} {len(blocked):6d}  {blocked["pnl"].sum():>12,.0f}  {wb:6d}/{len(blocked):<6d}  '
          f'{kept["pnl"].sum():>10,.0f}   {(kept["pnl"] > 0).mean() * 100:5.1f}')

print('\nper-month realised P&L, and what each rule would have removed:')
print('  month     trips      base    pe>60    pb>8   pb>15   loss-making')
for m in sorted(df['month'].unique()):
    sub = df[df['month'] == m]
    cells = []
    for r in ('pe_gt_60', 'pb_gt_8', 'pb_gt_15', 'loss_making'):
        b = sub[sub[r] == True]  # noqa: E712
        cells.append(f'{b["pnl"].sum():>9,.0f}' if len(b) else '        -')
    print(f'  {m}  {len(sub):5d}  {sub["pnl"].sum():>9,.0f}  ' + '  '.join(cells))

print('\nbad months in detail:')
for m in ('202603', '202609', '202610'):
    sub = df[df['month'] == m]
    if sub.empty:
        continue
    print(f'\n=== {m}: {len(sub)} trips, realised ¥{sub.pnl.sum():,.0f}, '
          f'win {100 * (sub.pnl > 0).mean():.0f}%')
    print('  exit reasons:', dict(sub.reason.value_counts()))
    for _, r in sub.nsmallest(6, 'pnl').iterrows():
        print(f'   {r.exit_date} {r.sym} {str(r["name"])[:8]:<9} PE {r.pe_ttm!s:>8} PB {r.pb!s:>6} '
              f'DY {r.dv_ttm!s:>5} ¥{r.pnl:>9,.0f} ({r.pct:+.1f}%) {r.reason}')

print('\nlargest losses and what they looked like:')
worst = df.nsmallest(12, 'pnl')
for _, r in worst.iterrows():
    print(f'  {r.exit_date} {r.sym} {str(r["name"])[:8]:<9} PE {r.pe_ttm!s:>8} PB {r.pb!s:>6} '
          f'DYR {r.dv_ttm!s:>5}  ¥{r.pnl:>10,.0f} ({r.pct:+.1f}%) {r.reason}')
