#!/usr/bin/env python3
"""Single source of truth for the valuation-rule table in docs/strategies/valuation-screen-study.md.

Definitions match valuation_screen.py: PE = pe_ttm with a fallback to pe, DYR = dv_ttm.
Blocked P&L is the realised P&L of the trips the rule removes.
"""
import pandas as pd

CSV = 'backtest/results/20260101_20261031_ts_7AZ_96MA_flow_review__valuation.csv'
df = pd.read_csv(CSV)
pe = df['pe_ttm'].fillna(df['pe'])
pb = df['pb']
dv = df['dv_ttm']
base = df.pnl.sum()

rules = [
    ('loss-making (PE <= 0)', pe <= 0),
    ('no dividend and PB > 10', (dv.fillna(0) <= 0.05) & (pb > 10)),
    ('PB > 20', pb > 20),
    ('PB > 15 and PE > 60', (pb > 15) & (pe > 60)),
    ('PB > 15', pb > 15),
    ('PE > 100', pe > 100),
    ('PE > 60', pe > 60),
    ('PB > 10', pb > 10),
]
print(f'base ¥{base:,.0f} over {len(df)} trips\n')
print('| rule | trips blocked | P&L blocked | realised if shipped |')
print('|---|---|---|---|')
for name, mask in rules:
    b = df[mask]
    kept = df[~mask]
    print(f'| {name} | {len(b)} | +¥{b.pnl.sum():,.0f} | +¥{kept.pnl.sum():,.0f} |')

vz = (pe < 20) & (pb < 1.5) & (dv > 0.5)
print(f'\nvalue zone (PE<20, PB<1.5, DYR>0.5): {int(vz.sum())} trips, ¥{df[vz].pnl.sum():,.0f}')
