import pytest

from strategy_backtest import simulate_candidate
from target_ladder import FOUR_WEIGHTS
from tests.test_strategy_backtest import Bar

T = 1_800_000_000_000
M = 300_000
FEES = dict(maker_fee=0., taker_fee=0., spread_rate=0., slippage_rate=0.)
PLAN = dict(direction="LONG", entry=100, stop_loss=98, tp1=102, tp2=104,
            tp3=106, tp4=108, strategy_id="smc", entry_type="LIMIT", partial_exit_weights=FOUR_WEIGHTS)


def run(bars, max_bars, diagnostics=None):
    return simulate_candidate(PLAN, bars, max_bars=max_bars, limit_expiry_bars=2,
                              execution_timeframe="5m", verified_limit=True,
                              execution_diagnostics=diagnostics, **FEES)


def test_unlimited_open_position_can_reach_targets_later():
    bars = [Bar(100, 101, 99, 101, T),
            Bar(101, 105, 100.5, 104, T+M),
            Bar(104, 108.1, 103.9, 108, T+2*M)]
    assert run(bars, 1)["exit_reason"] == "TIME_EXIT"
    uncapped = run(bars, None)
    assert uncapped["exit_reason"] == "TP4"
    assert uncapped["closed_at_ms"] == T + 3*M
    assert uncapped["gross_r"] == pytest.approx(.20 + .80 + .72 + .64)


def test_end_of_data_keeps_a_partially_reduced_open_trade():
    bars = [Bar(100, 102.1, 99, 101.8, T),
            Bar(101.8, 103, 100.5, 102, T+M)]
    audit = {}
    assert run(bars, None, audit) is None
    assert audit["reason"] == "POSITION_OPEN_AT_DATA_CUTOFF"
    assert audit["fill_time_ms"] == T
    assert audit["observed_through_ms"] == T+2*M
    assert audit["open_state"]["targets_hit"] == [1]
    assert audit["open_state"]["closed_fraction"] == pytest.approx(.20)


def test_removing_holding_limit_does_not_extend_unfilled_limit_expiry():
    bars = [Bar(102, 103, 101, 102, T),
            Bar(101.5, 103, 101, 102, T+M),
            Bar(100, 101, 99, 100.5, T+2*M)]
    audit = {}
    assert run(bars, None, audit) is None
    assert "fill_time_ms" not in audit
