#!/usr/bin/env python3
"""Build a full-market daily panel for the InStock strategy port.

    python trading_test/instock_build_panel.py 20260101 20261031

Writes one parquet per session under trading_test/data/panel/, so a re-run resumes
instead of refetching. Tushare `daily` is unadjusted, so `adj_factor` is fetched per
session as well and multiplied in — the InStock rules compare prices across 60-day
windows, and an unadjusted ex-dividend gap breaks an MA60 comparison.

Columns: code, date, open, high, low, close, pre_close, pct_chg, vol, amount, adj
(adjadj = price * adj_factor; use ao/ah/al/ac below, they are already adjusted).
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / 'trading_test' / 'data' / 'panel'


def _token() -> str:
    tok = os.environ.get('TUSHARE_TOKEN')
    if tok:
        return tok
    for line in (ROOT / '.env').read_text().splitlines():
        if line.startswith('TUSHARE_TOKEN='):
            return line.split('=', 1)[1].strip().strip('"').strip("'")
    raise SystemExit('no TUSHARE_TOKEN')


def main(start: str, end: str) -> None:
    import tushare as ts

    pro = ts.pro_api(_token())
    cal = pro.trade_cal(exchange='SSE', start_date=start, end_date=end, is_open='1')
    days = sorted(cal['cal_date'].tolist())
    OUT.mkdir(parents=True, exist_ok=True)
    print(f'{len(days)} sessions {days[0]}..{days[-1]}', flush=True)

    for i, d in enumerate(days, 1):
        f = OUT / f'{d}.parquet'
        if f.exists():
            continue
        try:
            daily = pro.daily(trade_date=d)
            time.sleep(0.12)
            adj = pro.adj_factor(trade_date=d)
            time.sleep(0.12)
        except Exception as e:  # rate limit / transient
            print(f'{d} retry after {e}', flush=True)
            time.sleep(3)
            daily = pro.daily(trade_date=d)
            time.sleep(0.3)
            adj = pro.adj_factor(trade_date=d)
        if daily is None or daily.empty:
            print(f'{d} EMPTY', flush=True)
            continue
        if adj is not None and not adj.empty:
            daily = daily.merge(adj[['ts_code', 'adj_factor']], on='ts_code', how='left')
        else:
            daily['adj_factor'] = 1.0
        daily = daily.rename(columns={'ts_code': 'code', 'trade_date': 'date', 'vol': 'volume'})
        daily['adj_factor'] = daily['adj_factor'].fillna(1.0)
        for c in ('open', 'high', 'low', 'close', 'pre_close'):
            daily[c] = pd.to_numeric(daily[c], errors='coerce') * daily['adj_factor']
        daily['volume'] = pd.to_numeric(daily['volume'], errors='coerce')
        daily['amount'] = pd.to_numeric(daily['amount'], errors='coerce') * 1000.0  # k¥ -> ¥
        daily['pct_chg'] = pd.to_numeric(daily['pct_chg'], errors='coerce')
        daily[['code', 'date', 'open', 'high', 'low', 'close', 'pre_close',
               'pct_chg', 'volume', 'amount', 'adj_factor']].to_parquet(f, index=False)
        if i % 20 == 0 or i == len(days):
            print(f'{i}/{len(days)} {d} rows={len(daily)}', flush=True)


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else '20260101',
         sys.argv[2] if len(sys.argv) > 2 else '20261031')
