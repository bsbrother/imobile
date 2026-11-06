"""ts_7AZ_96MA_flow_review_size4 — a pinned variant, not a fork.

Pins FLOW_SIZE_SLOTS=4 (a 25 %-per-name ticket: cash/4 instead of cash/12) and delegates the
whole pipeline to ts_7AZ_96MA_flow_review.run(). These tests keep the wiring honest: the name
must be registered in the engine, the .env section must carry the knob, and importing the
script must set the default while still letting an explicit env value win.
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME = 'ts_7AZ_96MA_flow_review_size4'


def test_registered_in_the_engine():
    import backtest.engine as engine
    script, extra = engine._STRATEGY_SCRIPTS[NAME]
    assert script == f'backtest/strategies/{NAME}.py'
    assert extra == []
    assert os.path.exists(os.path.join(ROOT, script))


def test_review_overlay_applies_to_the_variant():
    """The measured arm had the review active; a name missing from the allowlist would silently
    trade a different book than the one that was measured."""
    src = open(os.path.join(ROOT, 'backtest', 'engine.py'), encoding='utf-8').read()
    assert f"'{NAME}'" in src.split('_review_src in (')[1].split(')')[0]


def test_sizing_knob_is_not_section_scoped():
    """A section-scoped FLOW_SIZE_SLOTS is a trap, not a convenience.

    strategy_env.apply_strategy_env() deletes any key that only lives inside ANOTHER strategy's
    section, so writing `FLOW_SIZE_SLOTS=4` under this section silently neutralises
    `env FLOW_SIZE_SLOTS=4 python backtest/engine.py ... ts_7AZ_96MA_flow_review` — every A/B arm
    would run at the position cap. Measured once the hard way: +40.55 % instead of +65.11 %.
    The script pins the value with setdefault; the section must stay clean.
    """
    from backtest.utils.strategy_env import parse_env
    sections, _ = parse_env(os.path.join(ROOT, '.env'))
    assert 'FLOW_SIZE_SLOTS' not in sections.get(NAME, {})

    # and the override must survive a run of the PARENT strategy
    from backtest.utils.strategy_env import apply_strategy_env
    env = {'FLOW_SIZE_SLOTS': '4'}
    apply_strategy_env('ts_7AZ_96MA_flow_review', environ=env)
    assert env.get('FLOW_SIZE_SLOTS') == '4'


def test_import_pins_four_and_an_explicit_value_wins():
    code = ("import os,sys;"
            "sys.path.insert(0, %r);"
            "import backtest.strategies.%s as m;"
            "print(os.environ['FLOW_SIZE_SLOTS'])") % (ROOT, NAME)
    env = {k: v for k, v in os.environ.items() if k != 'FLOW_SIZE_SLOTS'}
    out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, env=env,
                         cwd=ROOT, timeout=180)
    assert out.returncode == 0, out.stderr[-800:]
    assert out.stdout.strip().splitlines()[-1] == '4'

    env['FLOW_SIZE_SLOTS'] = '9'
    out2 = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, env=env,
                          cwd=ROOT, timeout=180)
    assert out2.returncode == 0, out2.stderr[-800:]
    assert out2.stdout.strip().splitlines()[-1] == '9'


def test_delegates_to_the_review_pipeline():
    import backtest.strategies.ts_7AZ_96MA_flow_review as base
    import backtest.strategies.ts_7AZ_96MA_flow_review_size4 as variant
    assert variant.run is base.run
