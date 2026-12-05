#!/usr/bin/env python3
"""Does any InStock rule improve the picks the flow book already makes?

    python trading_test/instock_overlay.py

Reads the 198 daily pick files of ts_7AZ_96MA_flow_hold_trade, joins each pick to the full-market
panel, and asks one question per InStock rule: are the picks that also satisfy the rule better than
the picks that do not? Metric is gross forward return (close→close, 1 and 5 sessions), so the answer
is about selection, not about costs — the flow book's costs are identical either side of the split.

A rule earns a place in a combined book only if the filtered subset is better by more than noise
(column `gap 5d`, with the count it is based on).
"""
from __future__ import annotations

import glob
import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import instock_backtest as ib  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PICKS = sorted(glob.glob(str(ROOT / 'backtest' / 'results'
                          / '20260101_20261031_ts_7AZ_96MA_flow_hold_trade' / 'pick_stocks_*.json')))


def load_picks() -> pd.DataFrame:
    rows = []
    for f in PICKS:
        d = json.load(open(f))
        for s in d.get('selected_stocks', []):
            rows.append({'date': d['target_trading_date'], 'code': s['symbol'],
                         'score': s.get('score')})
    df = pd.DataFrame(rows)
    df['date'] = df['date'].astype(str)
    return df.drop_duplicates(['date', 'code'])


def main() -> None:
    if not PICKS:
        raise SystemExit('no pick files — run the trade strategy first')
    panel = ib.load_panel()
    panel = ib.features(panel)
    g = panel.groupby('code', sort=False)
    panel['fwd1'] = g['close'].transform(lambda s: s.shift(-1) / s - 1)
    panel['fwd5'] = g['close'].transform(lambda s: s.shift(-5) / s - 1)

    picks = load_picks()
    print(f'{len(picks)} picks over {picks.date.nunique()} sessions', flush=True)

    m = picks.merge(panel, on=['date', 'code'], how='left', indicator=True)
    missing = (m['_merge'] == 'left_only').sum()
    m = m[m['_merge'] == 'both'].copy()
    print(f'matched {len(m)}, unmatched {missing} (suspended / renamed / not in panel)', flush=True)
    print(f"baseline picks: fwd1 {m.fwd1.mean()*100:+.2f}%  fwd5 {m.fwd5.mean()*100:+.2f}%  "
          f"win5 {(m.fwd5 > 0).mean()*100:.1f}%\n", flush=True)

    rows = []
    for name, fn in ib.RULES.items():
        mask = ib.apply_refiner(panel, name, fn(panel))
        mm = m.assign(hit=mask.loc[m.index].values)
        hit = mm[mm.hit]
        if len(hit) < 15:
            rows.append((name, len(hit), hit.fwd5.mean() if len(hit) else float('nan'), float('nan')))
            continue
        base = mm[~mm.hit]
        rows.append((name, len(hit), hit.fwd5.mean(), hit.fwd5.mean() - base.fwd5.mean()))

    out = pd.DataFrame(rows, columns=['rule', 'picks_also_hit', 'fwd5_if_hit', 'gap_5d'])
    out['fwd5_if_hit'] *= 100
    out['gap_5d'] *= 100
    out = out.sort_values('gap_5d', ascending=False)
    print(out.to_string(index=False, float_format=lambda x: f'{x:+.2f}'))
    out.to_csv(ROOT / 'trading_test' / 'data' / 'instock_overlay.csv', index=False)


if __name__ == '__main__':
    main()
