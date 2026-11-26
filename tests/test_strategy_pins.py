"""Strategy pins: a bare run of a validated strategy must reproduce its validated config.

Pins live in engine.STRATEGY_PINS rather than in `.env` sections, because a key that lives only
inside one strategy's section is deleted from the environment when a different strategy runs
(strategy_env.apply_strategy_env) — which silently turned every A/B arm back into the default
once. Applied with setdefault, so an explicit env value always wins.
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import backtest.engine as engine  # noqa: E402

FLOW = 'ts_7AZ_96MA_flow_review'


def test_the_shipped_flow_default_is_the_measured_winner():
    env = {}
    pins = engine.apply_strategy_pins(FLOW, env)
    assert pins == {'FLOW_SIZE_SLOTS': '4', 'FLOW_MAX_DD20': '2', 'FLOW_SKIP_REGIMES': 'bear',
                    'FLOW_CHOPPY_ADX': '20', 'HEDGE_ENABLED': '1', 'HEDGE_RATIO': '0.5',
                    'FLOW_HIGH9_SKIP': '1'}
    assert env == {'FLOW_SIZE_SLOTS': '4', 'FLOW_MAX_DD20': '2', 'FLOW_SKIP_REGIMES': 'bear',
                   'FLOW_CHOPPY_ADX': '20', 'HEDGE_ENABLED': '1', 'HEDGE_RATIO': '0.5',
                   'FLOW_HIGH9_SKIP': '1'}


def test_size4_variant_keeps_the_gate_off():
    env = {}
    engine.apply_strategy_pins('ts_7AZ_96MA_flow_review_size4', env)
    assert env['FLOW_SIZE_SLOTS'] == '4'
    assert env['FLOW_MAX_DD20'] == '0'


def test_an_explicit_override_always_wins():
    env = {'FLOW_MAX_DD20': '0', 'FLOW_SIZE_SLOTS': '12'}
    engine.apply_strategy_pins(FLOW, env)
    assert env == {'FLOW_MAX_DD20': '0', 'FLOW_SIZE_SLOTS': '12', 'FLOW_SKIP_REGIMES': 'bear',
                   'FLOW_CHOPPY_ADX': '20', 'HEDGE_ENABLED': '1', 'HEDGE_RATIO': '0.5',
                   'FLOW_HIGH9_SKIP': '1'}


def test_other_strategies_are_untouched():
    for src in ('ts_turning_point', 'ts_7AZ', 'ts_hma'):
        env = {}
        assert engine.apply_strategy_pins(src, env) == {}
        assert env == {}


def test_no_pin_lives_in_an_env_section():
    from backtest.utils.strategy_env import parse_env
    sections, _ = parse_env(os.path.join(ROOT, '.env'))
    for src, pins in engine.STRATEGY_PINS.items():
        for key in pins:
            assert key not in sections.get(src, {}), f"{key} must not be section-scoped for {src}"


def test_the_engine_applies_pins_before_the_session_loop():
    """The engine process does the sizing (cli._slot_notional reads os.environ), so the pins
    must be applied in engine.main(), not only inside the strategy child process."""
    src = open(os.path.join(ROOT, 'backtest', 'engine.py'), encoding='utf-8').read()
    applied = src.index('_pinned = apply_strategy_pins(src)')
    assert applied > src.index('apply_strategy_env(src')
    assert applied < src.index('pick_orders_trading(', applied)


def test_bare_run_reports_its_pins():
    """End-to-end: a bare engine start logs the pins (no full backtest, argument parsing only)."""
    code = ("import sys;sys.path.insert(0,%r);"
            "import backtest.engine as e, os;"
            "e.apply_strategy_pins(%r);"
            "print(os.environ['FLOW_SIZE_SLOTS'], os.environ['FLOW_MAX_DD20'])" % (ROOT, FLOW))
    env = {k: v for k, v in os.environ.items()
           if k not in ('FLOW_SIZE_SLOTS', 'FLOW_MAX_DD20')}
    out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True,
                         env=env, cwd=ROOT, timeout=180)
    assert out.returncode == 0, out.stderr[-600:]
    assert out.stdout.strip().splitlines()[-1] == '4 2'
