#!/usr/bin/env python3
"""Forward-return curve of the flow book's own picks.

The one-session hold pays ~0.43 % a round trip, so whether a longer hold can ever work is a
data question, not a design opinion: how far does the average pick actually run after the fill?

Reads every filled BUY from a run's reports (symbol, entry session, entry price = that day's
open), pulls the same daily bars the engine sees, and reports the mean/median return at
+1..+20 sessions from the fill, plus the best/worst excursion in between.

Usage: forward_curve.py <result-dir> [--costs 0.0043] [--max-h 20]
"""
import re
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import backtest  # noqa: F401,E402  (loads .env, data provider singleton)
from backtest import data_provider

BUY_RE = re.compile(r"### (\S+) - (.+?)\n.*?Buy Price Target: ¥([\d.]+).*?"
                    r"\*\*BUY ORDER FILLED\*\*\n- Fill Price: ¥([\d.]+)", re.S)
DATE_RE = re.compile(r"report_orders_(\d{8})\.md$")


def picks(run_dir: Path):
    out = []
    for f in sorted(run_dir.glob("report_orders_*.md")):
        m = DATE_RE.search(f.name)
        if not m:
            continue
        day = m.group(1)
        text = f.read_text(encoding="utf-8", errors="replace")
        for blk in text.split("### ")[1:]:
            if "BUY ORDER FILLED" not in blk:
                continue
            sym = blk.split(" - ")[0].strip()
            sub = re.search(r"- Fill Price: ¥([\d.]+)", blk)
            if sub:
                out.append((day, sym, float(sub.group(1))))
    return out


def main():
    run_dir = Path(sys.argv[1])
    cost = 0.0043
    horizons = list(range(1, 21))
    ps = picks(run_dir)
    syms = sorted({s for _, s, _ in ps})
    print(f"{len(ps)} filled buys, {len(syms)} symbols\n")
    bars = {}
    for i, s in enumerate(syms):
        df = data_provider.get_stock_data(s, '20251201', '20261231')
        if df is None or df.empty:
            continue
        df = df.sort_values('trade_date' if 'trade_date' in df.columns else 'date').reset_index(drop=True)
        dcol = 'trade_date' if 'trade_date' in df.columns else 'date'
        df[dcol] = df[dcol].astype(str).str.replace('-', '')
        bars[s] = (df, dcol)
        if (i + 1) % 40 == 0:
            print(f"  fetched {i + 1}/{len(syms)}", flush=True)

    curves = {h: [] for h in horizons}
    mfe = {h: [] for h in horizons}
    mae = {h: [] for h in horizons}
    used = 0
    for day, sym, px in ps:
        if sym not in bars:
            continue
        df, dcol = bars[sym]
        idx = df.index[df[dcol] == day]
        if len(idx) == 0:
            continue
        i0 = idx[0]
        used += 1
        for h in horizons:
            j = i0 + h
            if j >= len(df):
                continue
            row = df.iloc[j]
            ret = (float(row['close']) / px - 1) * 100
            curves[h].append(ret - cost * 100)
            window = df.iloc[i0 + 1: j + 1]
            if len(window):
                mfe[h].append((float(window['high'].max()) / px - 1) * 100 - cost * 100)
                mae[h].append((float(window['low'].min()) / px - 1) * 100 - cost * 100)

    print(f"\nmatched {used} picks\n")
    print(f"{'hold':>5} {'n':>5} {'mean%':>8} {'median%':>9} {'win%':>6} {'MFE%':>7} {'MAE%':>7}")
    for h in horizons:
        c = curves[h]
        if not c:
            continue
        win = 100 * sum(1 for x in c if x > 0) / len(c)
        print(f"{h:>5} {len(c):>5} {statistics.mean(c):>8.2f} {statistics.median(c):>9.2f} "
              f"{win:>6.1f} {statistics.mean(mfe[h]):>7.2f} {statistics.mean(mae[h]):>7.2f}")
    print(f"\nnet of {cost * 100:.2f}% round-trip friction, entry at the fill price, exit at the close.")


if __name__ == "__main__":
    main()
