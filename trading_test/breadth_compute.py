#!/usr/bin/env python3
"""Precompute daily market breadth (advancing fraction) for the flow gate.

Reads the full-market panel (instock_build_panel.py output) and writes
trading_test/data/breadth.csv with one row per session:

    date, adv_pct          # fraction of traded stocks with pct_chg > 0

`adv_pct` for day D uses only D's close (plus pre_close for the sign), so a
gate keyed on adv_pct(ref_date) at the close of D is look-ahead-safe for the
D+1 entry decision (ref_date = target_date - 1, matching FLOW_SKIP_REGIMES).
"""
from __future__ import annotations

import glob
import os

import pandas as pd

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PANEL = os.path.join(REPO, 'trading_test', 'data', 'panel')
OUT = os.path.join(REPO, 'trading_test', 'data', 'breadth.csv')


def main() -> None:
    files = sorted(glob.glob(os.path.join(PANEL, '*.parquet')))
    if not files:
        raise SystemExit('no panel — run trading_test/instock_build_panel.py first')
    df = pd.concat((pd.read_parquet(f) for f in files), ignore_index=True)
    adv = (df['pct_chg'] > 0).groupby(df['date']).mean()
    adv.index.name = 'date'
    adv = adv.rename('adv_pct').reset_index()
    adv.to_csv(OUT, index=False)
    print(f"wrote {len(adv)} sessions -> {OUT}")
    print(adv.tail(20).to_string(index=False))


if __name__ == '__main__':
    main()