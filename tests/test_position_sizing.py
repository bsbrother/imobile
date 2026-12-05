"""Sizing contract: FLOW_SIZE_SLOTS and REVIEW_COMPOUND_SIZING.

The book sat at 29.3 % average exposure through 2026 because every BUY was sized at
`sizing_base / max_positions` while only ~6 names were held at a time. FLOW_SIZE_SLOTS lets a
run divide by the number of names it actually holds; unset must reproduce the old behaviour
exactly, because that is what every historical number was measured with.
"""
from backtest.cli import _slot_notional


def test_default_is_initial_cash_over_position_cap():
    assert _slot_notional(600_000, 900_000, 12, env={}) == 50000


def test_compound_sizing_follows_available_cash():
    env = {'REVIEW_COMPOUND_SIZING': 'true'}
    assert _slot_notional(600_000, 900_000, 12, env=env) == 75000


def test_compound_sizing_never_goes_below_initial_cash():
    env = {'REVIEW_COMPOUND_SIZING': 'true'}
    # cash has been spent down; the floor keeps early behaviour unchanged
    assert _slot_notional(600_000, 300_000, 12, env=env) == 50000


def test_compound_sizing_off_ignores_available_cash():
    assert _slot_notional(600_000, 900_000, 12, env={}) == 50000


def test_size_slots_override_shrinks_the_divisor():
    env = {'FLOW_SIZE_SLOTS': '6'}
    assert _slot_notional(600000, 600000, 12, env=env) == 100000     # 6 names, not 12
    env = {'FLOW_SIZE_SLOTS': '3', 'REVIEW_COMPOUND_SIZING': 'true'}
    # 900000/3 = 300000, but the 25 % concentration cap pulls it back to 225000
    assert _slot_notional(600000, 900000, 12, env=env) == 225000


def test_single_position_never_exceeds_25pc_of_base():
    # 2 slots on a 900k book would be 450k; the concentration cap wins
    env = {'FLOW_SIZE_SLOTS': '2', 'REVIEW_COMPOUND_SIZING': 'true'}
    assert _slot_notional(600000, 900000, 12, env=env) == 225000


def test_garbage_override_falls_back_to_the_cap():
    assert _slot_notional(600000, 600000, 12, {'FLOW_SIZE_SLOTS': 'six'}) == 50000


def test_zero_or_missing_positions_does_not_divide_by_zero():
    # a missing cap degrades to a single slot, which the 25 % cap then limits
    assert _slot_notional(600000, 600000, 0, env={}) == 150000
    assert _slot_notional(600000, 600000, None, env={}) == 150000


def test_concentration_cap_is_configurable():
    env = {'FLOW_MAX_POS_PCT': '0.33'}
    assert _slot_notional(600000, 600000, 12, env=dict(env, FLOW_SIZE_SLOTS='3')) == 198000


def test_garbage_cap_falls_back_to_25pc():
    env = {'FLOW_SIZE_SLOTS': '2', 'FLOW_MAX_POS_PCT': 'lots'}
    assert _slot_notional(600_000, 600_000, 12, env=env) == 150000
