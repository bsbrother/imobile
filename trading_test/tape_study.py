#!/usr/bin/env python3
"""Does the tape at signal time separate winners from losers?

Joins every realised round trip in a result directory to market-index features as of the
session BEFORE entry (the pick date's close — the only information the picker had), then
buckets P&L by those features. Read-only: touches no cache, runs no backtest.

Usage: .venv/bin/python trading_test/tape_study.py <result_dir> [--codes 000300.SH,399006.SZ]
"""
import argparse
import glob
import os
import pickle
import re
import sqlite3
import sys
import zlib
from collections import defaultdict

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, 'shared/db/db_cache.db')

RE_STOCK = re.compile(r"^### (\d{6}\.(?:SH|SZ)) - (.+)$", re.M)
RE_SELL = re.compile(r"SELL ORDER FILLED")
RE_REASON = re.compile(r"Exit Reason: (\w+)")
RE_PNL = re.compile(r"Realized P&L:\*\* ¥(-?[\d,]+\.\d\d) \((-?\d+\.\d+)%\)")
RE_DATE = re.compile(r"Trading Date:\*\* (\d{8})")


def load_index(symbol):
    con = sqlite3.connect(f'file:{DB}?mode=ro', uri=True)
    rows = con.execute(
        "select trade_date, data from daily_data where data_type='index_data' and symbol=?",
        (symbol,)).fetchall()
    con.close()
    out = []
    for d, blob in rows:
        if blob[:3] == b'ZL\x01':
            blob = zlib.decompress(blob[3:])
        df = pickle.loads(blob)
        if isinstance(df, pd.DataFrame) and len(df):
            out.append((d, df.iloc[-1].to_dict()))
    if not out:
        return None
    frame = pd.DataFrame([{**v, 'trade_date': d} for d, v in out])
    frame['trade_date'] = frame['trade_date'].astype(str)
    frame = frame.drop_duplicates('trade_date').sort_values('trade_date').reset_index(drop=True)
    return frame


def features(frame):
    c = frame['close'].astype(float)
    f = pd.DataFrame({'trade_date': frame['trade_date']})
    f['ret5'] = c.pct_change(5) * 100
    f['ret10'] = c.pct_change(10) * 100
    f['ret20'] = c.pct_change(20) * 100
    for n in (5, 10, 20, 60):
        f[f'ma{n}'] = c.rolling(n).mean()
        f[f'px_ma{n}'] = (c / f[f'ma{n}'] - 1) * 100
    f['dd20'] = (c / c.rolling(20).max() - 1) * 100
    f['vol10'] = c.pct_change().rolling(10).std() * 100
    return f


def parse_trades(d):
    out = []
    for path in sorted(glob.glob(os.path.join(d, 'report_orders_*.md'))):
        text = open(path, encoding='utf-8').read()
        m = RE_DATE.search(text)
        date = m.group(1) if m else os.path.basename(path)[14:22]
        parts = RE_STOCK.split(text)
        for i in range(1, len(parts), 3):
            code, name, body = parts[i], parts[i + 1].strip(), parts[i + 2]
            if not RE_SELL.search(body):
                continue
            r, p = RE_REASON.search(body), RE_PNL.search(body)
            if not (r and p):
                continue
            out.append(dict(date=date, code=code, name=name, reason=r.group(1),
                            pnl=float(p.group(1).replace(',', '')), pct=float(p.group(2))))
    return out


def asof(feat, date):
    prev = feat[feat['trade_date'] < date]
    if prev.empty:
        return None
    return prev.iloc[-1]


def bucket_report(rows, col, bins, label):
    print(f"\n=== {label} ({col}) ===")
    tot = sum(r['pnl'] for r in rows)
    print(f"{'bucket':>16} {'n':>4} {'P&L':>11} {'mean%':>7} {'win%':>6} {'share of base':>13}")
    for lo, hi in zip(bins[:-1], bins[1:]):
        sel = [r for r in rows if r[col] is not None and lo <= r[col] < hi]
        if not sel:
            continue
        pnl = sum(r['pnl'] for r in sel)
        mean = sum(r['pct'] for r in sel) / len(sel)
        win = 100 * sum(1 for r in sel if r['pnl'] > 0) / len(sel)
        print(f"[{lo:>6.1f},{hi:>6.1f}) {len(sel):4d} {pnl:>11,.0f} {mean:+7.2f} {win:5.0f}% "
              f"{100*pnl/tot:>12.0f}%")


def rule(rows, cond, name):
    blocked = [r for r in rows if cond(r)]
    kept = [r for r in rows if not cond(r)]
    b = sum(r['pnl'] for r in blocked)
    k = sum(r['pnl'] for r in kept)
    print(f"{name:<44} blocks {len(blocked):4d}  removed {b:>10,.0f}  leaves {k:>10,.0f}"
          f"  (kept mean {sum(r['pct'] for r in kept)/max(1,len(kept)):+.2f}%)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('result_dir')
    ap.add_argument('--codes', default='000300.SH,399006.SZ,000905.SH')
    a = ap.parse_args()

    trades = parse_trades(a.result_dir)
    print(f"trades: {len(trades)}  realised ¥{sum(t['pnl'] for t in trades):,.0f}")

    for code in a.codes.split(','):
        frame = load_index(code)
        if frame is None:
            print(f"\n{code}: no index rows")
            continue
        feat = features(frame)
        rows = []
        for t in trades:
            f = asof(feat, t['date'])
            if f is None:
                continue
            r = dict(t)
            for col in ('ret5', 'ret10', 'ret20', 'px_ma5', 'px_ma10', 'px_ma20', 'px_ma60',
                        'dd20', 'vol10'):
                v = f.get(col)
                r[col] = None if v is None or (isinstance(v, float) and np.isnan(v)) else float(v)
            rows.append(r)
        print(f"\n########## {code}  ({len(rows)} trades matched) ##########")
        bucket_report(rows, 'px_ma20', [-99, -6, -3, 0, 3, 6, 99], 'index vs MA20')
        bucket_report(rows, 'ret5', [-99, -4, -2, 0, 2, 4, 99], 'index 5-day return')
        bucket_report(rows, 'dd20', [-99, -6, -3, -1, 0.01], 'index drawdown from 20d high')
        print("\n--- hard rules ---")
        rule(rows, lambda r: r['px_ma20'] is not None and r['px_ma20'] < 0,
             'skip if index below MA20')
        rule(rows, lambda r: r['px_ma20'] is not None and r['px_ma20'] < -3,
             'skip if index 3% below MA20')
        rule(rows, lambda r: r['ret5'] is not None and r['ret5'] < -2,
             'skip if index -2% over 5d')
        rule(rows, lambda r: r['ret5'] is not None and r['ret5'] < 0,
             'skip if index down over 5d')
        rule(rows, lambda r: r['dd20'] is not None and r['dd20'] < -3,
             'skip if index 3% off 20d high')
        rule(rows, lambda r: r['dd20'] is not None and r['dd20'] < -1,
             'skip if index 1% off 20d high')


if __name__ == '__main__':
    main()
