"""ts_7AZ_96MA_flow_review_dd20 — size4 sizing + the failed-momentum gate.

Measured on 2026-01-01..10-31 from ¥600k: +107.12 % / -14.83 % DD against +65.11 % / -24.33 %
for the same pipeline without the gate. These tests keep the two pins honest and make sure the
variant stays a delegator rather than a fork.
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME = 'ts_7AZ_96MA_flow_review_dd20'


def test_registered_in_the_engine():
    import backtest.engine as engine
    script, extra = engine._STRATEGY_SCRIPTS[NAME]
    assert script == f'backtest/strategies/{NAME}.py'
    assert extra == []
    assert os.path.exists(os.path.join(ROOT, script))


def test_review_overlay_and_lhb_guard_cover_the_variant():
    src = open(os.path.join(ROOT, 'backtest', 'engine.py'), encoding='utf-8').read()
    assert f"'{NAME}'" in src.split('_review_src in (')[1].split(')')[0]
    assert f"'{NAME}'" in src.split('if start_date and end_date and src in (')[1].split(')')[0]


def test_pins_both_knobs_and_lets_env_win():
    code = ("import os,sys;"
            "sys.path.insert(0, %r);"
            "import backtest.strategies.%s as m;"
            "print(os.environ['FLOW_SIZE_SLOTS'], os.environ['FLOW_MAX_DD20'])") % (ROOT, NAME)
    clean = {k: v for k, v in os.environ.items()
             if k not in ('FLOW_SIZE_SLOTS', 'FLOW_MAX_DD20')}
    out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True,
                         env=clean, cwd=ROOT, timeout=180)
    assert out.returncode == 0, out.stderr[-800:]
    assert out.stdout.strip().splitlines()[-1] == '4 5'

    clean['FLOW_MAX_DD20'] = '0'
    clean['FLOW_SIZE_SLOTS'] = '12'
    out2 = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True,
                          env=clean, cwd=ROOT, timeout=180)
    assert out2.returncode == 0, out2.stderr[-800:]
    assert out2.stdout.strip().splitlines()[-1] == '12 0'


def test_delegates_to_the_review_pipeline():
    import backtest.strategies.ts_7AZ_96MA_flow_review as base
    import backtest.strategies.ts_7AZ_96MA_flow_review_dd20 as variant
    assert variant.__dict__.get('run') is None or variant.run is base.run


def test_knobs_are_not_section_scoped():
    """Same trap as the size4 section: a section-only key is deleted from the environment when
    the parent strategy runs, which would silently disable the A/B override."""
    from backtest.utils.strategy_env import parse_env
    sections, _ = parse_env(os.path.join(ROOT, '.env'))
    for key in ('FLOW_SIZE_SLOTS', 'FLOW_MAX_DD20'):
        assert key not in sections.get(NAME, {})
