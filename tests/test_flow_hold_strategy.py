"""ts_7AZ_96MA_flow_hold — the multi-session book must actually hold, and be runnable.

The point of this strategy is the exit contract, not the selection: if any of these pins fail to
reach the engine the run silently becomes the one-session book again and the comparison is void.
"""
import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SRC = 'ts_7AZ_96MA_flow_hold'


def _engine() -> str:
    return (REPO / 'backtest' / 'engine.py').read_text(encoding='utf-8')


def test_registered_everywhere_the_engine_looks():
    s = _engine()
    assert f"'{SRC}': ('backtest/strategies/{SRC}.py'" in s, "missing from _STRATEGY_SCRIPTS"
    assert f"'{SRC}'" in s[s.index('_valid_sources'):s.index('_valid_sources') + 1200], \
        "missing from _valid_sources — argparse rejects the src"
    assert re.search(rf"if _review_src in \((?:[^)]*'{SRC}')", s), "missing from the review allowlist"
    tail = s[s.index('check_lhb_coverage') - 900:s.index('check_lhb_coverage')]
    assert f"'{SRC}'" in tail, "missing from the LHB coverage guard"


def test_pins_the_hold_clock_and_kills_the_churn_exits():
    from backtest.engine import STRATEGY_PINS
    pins = STRATEGY_PINS[SRC]
    assert pins['FLOW_MAX_HOLD_DAYS'] == '5'
    assert pins['FLOW_SIZE_SLOTS'] == '4'
    assert pins['FLOW_MAX_DD20'] == '5'
    for k, v in (('EARLY_CUT_CLOSE_PCT', '-99'), ('EARLY_CUT_GAP_PCT', '-99'),
                 ('STAGNATION_CUT_LIMIT', '-99')):
        assert pins[k] == v, f"{k} must neutralise the exit that made the 1-day book churn"
    assert pins['SL_ENABLED'] == 'false'
    assert pins['ER_EXIT_ENABLED'] == 'false'


def test_er_exit_is_forced_off_because_dotenv_defines_it():
    """.env sets ER_EXIT_ENABLED=true globally; a setdefault pin would lose to it."""
    from backtest.engine import apply_strategy_pins
    env = {'ER_EXIT_ENABLED': 'true'}
    apply_strategy_pins(SRC, env)
    assert env['ER_EXIT_ENABLED'] == 'false'


def test_hold_clock_can_still_be_overridden_for_an_ab():
    from backtest.engine import apply_strategy_pins
    env = {'FLOW_MAX_HOLD_DAYS': '9'}
    apply_strategy_pins(SRC, env)
    assert env['FLOW_MAX_HOLD_DAYS'] == '9', "an explicit env value must still win for the A/B"


def test_module_reads_its_own_pins_when_run_directly():
    src = (REPO / 'backtest' / 'strategies' / f'{SRC}.py').read_text(encoding='utf-8')
    assert "os.environ.setdefault('FLOW_MAX_HOLD_DAYS', '5')" in src
    assert "sys.path.insert(0" in src, "engine runs the file as a script — repo root must be added"
