#!/usr/bin/env python3
"""Stock-level extension at signal time vs realised P&L (no look-ahead).

For every round trip, rebuilds the traded name's own daily bars up to the session BEFORE entry
(the pick date's close) and buckets the realised P&L by how extended the stock already was:
20-day run, distance above/below MA20 and MA60, distance from the 20-day high, turnover.

Usage: .venv/bin/python trading_test/extension_study.py <result_dir>
"""
import os
import pickle
import re
import sqlite3
import sys
import zlib

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, 'shared/db/db_cache.db')
sys.path.insert(0, ROOT)
from trading_test.tape_study import parse_trades  # noqa: E402

_COLS = None


def bars(symbol):
    con = sqlite3.connect(f'file:{DB}?mode=ro', uri=True)
    rows = con.execute("select trade_date, data from daily_data where data_type='ohlcv_data' "
                       "and symbol=?", (symbol,)).fetchall()
    con.close()
    recs = []
    for d, blob in rows:
        if blob[:3] == b'ZL\x01':
            blob = zlib.decompress(blob[3:])
        obj = pickle.loads(blob)
        if isinstance(obj, pd.DataFrame):
            for _, r in obj.iterrows():
                recs.append({'trade_date': str(r.get('trade_date', d)), 'close': r.get('close'),
                             'high': r.get('high'), 'low': r.get('low'),
                             'turnover_rate': r.get('turnover_rate')})
    if not recs:
        return None
    df = pd.DataFrame(recs).dropna(subset=['close'])
    df['trade_date'] = df['trade_date'].astype(str)
    df = df.drop_duplicates('trade_date').sort_values('trade_date').reset_index(drop=True)
    return df


def feats(df):
    c = df['close'].astype(float)
    f = df[['trade_date']].copy()
    f['ret5'] = c.pct_change(5) * 100
    f['ret20'] = c.pct_change(20) * 100
    f['ret60'] = c.pct_change(60) * 100
    for n in (20, 60):
        f[f'px_ma{n}'] = (c / c.rolling(n).mean() - 1) * 100
    f['dd20'] = (c / c.rolling(20).max() - 1) * 100
    f['atr20'] = (df['high'].astype(float) - df['low'].astype(float)).rolling(20).mean() / c * 100
    f['turnover'] = pd.to_numeric(df['turnover_rate'], errors='coerce')
    return f


def bucket(rows, col, bins, label):
    print(f"\n=== {label} ===")
    tot = sum(r['pnl'] for r in rows)
    print(f"{'bucket':>16} {'n':>4} {'P&L':>11} {'mean%':>7} {'win%':>6} {'share':>7}")
    for lo, hi in zip(bins[:-1], bins[1:]):
        sel = [r for r in rows if r[col] is not None and lo <= r[col] < hi]
        if not sel:
            continue
        pnl = sum(r['pnl'] for r in sel)
        print(f"[{lo:>6.1f},{hi:>6.1f}) {len(sel):4d} {pnl:>11,.0f} "
              f"{sum(r['pct'] for r in sel)/len(sel):+7.2f} "
              f"{100*sum(1 for r in sel if r['pnl']>0)/len(sel):5.0f}% {100*pnl/tot:>6.0f}%")


def main():
    d = sys.argv[1]
    trades = parse_trades(d)
    cache = {}
    rows = []
    for t in trades:
        code = t['code']
        if code not in cache:
            b = bars(code)
            cache[code] = feats(b) if b is not None and len(b) > 60 else None
        f = cache[code]
        if f is None:
            continue
        prev = f[f['trade_date'] < t['date']]
        if prev.empty:
            continue
        r0 = prev.iloc[-1]
        r = dict(t)
        for col in ('ret5', 'ret20', 'ret60', 'px_ma20', 'px_ma60', 'dd20', 'atr20', 'turnover'):
            v = r0.get(col)
            r[col] = None if v is None or pd.isna(v) else float(v)
        rows.append(r)
    print(f"trades matched to own bars: {len(rows)} / {len(trades)}   "
          f"realised ¥{sum(r['pnl'] for r in rows):,.0f}")
    bucket(rows, 'ret20', [-999, -10, 0, 10, 20, 40, 999], '20-day run into the buy')
    bucket(rows, 'px_ma20', [-999, -5, 0, 5, 10, 20, 999], 'price vs MA20')
    bucket(rows, 'px_ma60', [-999, 0, 10, 20, 40, 999], 'price vs MA60')
    bucket(rows, 'dd20', [-999, -10, -5, -2, 0.01], 'distance from 20-day high')
    bucket(rows, 'atr20', [0, 3, 4, 5, 6, 8, 99], '20-day ATR %')
    bucket(rows, 'turnover', [0, 3, 6, 10, 15, 99], 'turnover %')

    tot = sum(r['pnl'] for r in rows)
    print("\n--- hard rules ---")
    for col, thr, op, label in (
            ('px_ma60', 40, '>', 'skip if >40% above MA60'),
            ('px_ma20', 20, '>', 'skip if >20% above MA20'),
            ('ret20', 40, '>', 'skip if 20d run >40%'),
            ('atr20', 6, '>', 'skip if ATR >6%'),
            ('turnover', 15, '>', 'skip if turnover >15%'),
            ('dd20', -5, '<', 'skip if >5% below 20d high')):
        bl = [r for r in rows if r[col] is not None and
              ((r[col] > thr) if op == '>' else (r[col] < thr))]
        kp = [r for r in rows if not (r[col] is not None and
                                      ((r[col] > thr) if op == '>' else (r[col] < thr)))]
        print(f"{label:<32} blocks {len(bl):4d}  removed {sum(r['pnl'] for r in bl):>10,.0f}"
              f"  keeps {sum(r['pnl'] for r in kp):>10,.0f}  (base {tot:,.0f})")


if __name__ == '__main__':
    main()
