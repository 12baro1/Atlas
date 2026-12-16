"""Time-order and fill accounting across the two historical replay paths."""
import pytest

from backtest import _combine_stats
from backtest_runner import BacktestRunner
from core.candle import Candle
from execution_costs import adverse_funding_cost_r, realized_trade_cost
from strategy_backtest import simulate_candidate


def replay(plan, bars):
    runner = BacktestRunner(maker_fee_rate=0, taker_fee_rate=0, spread_rate=0, slippage_rate=0)
    result = {"decision": {"action": "EXECUTE"}, "signal": {"signal": plan["direction"]},
              "analysis": {"entry": {"entry_type": plan["entry_type"]}}, "risk": plan}
    trade = runner._to_trade(result, bars, entry_index=0)
    strategy = simulate_candidate(plan, bars, maker_fee=0, taker_fee=0, spread_rate=0, slippage_rate=0)
    return runner, trade, strategy


@pytest.mark.parametrize("low", [99.9, 100.05])
def test_market_replacement_at_open_is_independent_of_later_limit_touch(low):
    plan = dict(entry_type="LIMIT", direction="LONG", entry=100, stop_loss=98,
                tp1=106, tp2=108, tp3=110)
    bars = [Candle(0, 100.1, 101, low, 101, 1), Candle(900000, 101, 111, 101, 110, 1)]
    _, trade, strategy = replay(plan, bars)
    assert trade["entry_type"] == strategy["entry_type"] == "MARKET_FALLBACK"
    assert trade["entry"] == strategy["entry"] == 100.1


@pytest.mark.parametrize("side,sign", [("LONG", 1), ("SHORT", -1)])
def test_early_target_can_follow_a_structural_one_and_tp4_is_counted(side, sign):
    plan = dict(entry_type="MARKET", direction=side, entry=100, stop_loss=100 - sign * 2,
                tp1=100 + sign * 1.6, tp2=100 + sign, tp3=100 + sign * 4, tp4=100 + sign * 8)
    def bar(t, start, end):
        a, b = 100 + sign * start, 100 + sign * end
        return Candle(t, a, max(a, b), min(a, b), b, 1)
    runner, trade, strategy = replay(plan, [bar(0, 0, 2), bar(900000, 2, 9)])
    assert trade["_levels"] == [2, 1, 3, 4]
    assert trade["gross_rr"] == strategy["gross_r"] == pytest.approx(.2*.5 + .4*.8 + .24*2 + .16*4)
    assert trade["tp_behavior"] == "TP4_HIT"
    runner._record(trade)
    stats = runner.statistics()
    assert stats["tp4"] == 1
    assert _combine_stats([("BTC", stats), ("ETH", stats)])["tp4"] == 2


@pytest.mark.parametrize("future_close", [80, 200])
def test_funding_uses_only_the_latest_already_closed_bar(future_close):
    candles = [Candle(t, 100, 200, 80, close, 1) for t, close in [(200, future_close), (0, 105), (100, 110)]]
    costs = adverse_funding_cost_r("LONG", 100, 10, 0, 300, candles, [
        {"timestamp": t, "value": .001} for t in [50, 200, 250]], timeframe_ms=100)
    assert costs["funding_cost_r"] == pytest.approx(.010 + .011 + .011)


def test_market_exit_is_taker_even_with_zero_friction():
    costs = realized_trade_cost(100, 101, "LIMIT", "MANUAL_CLOSE", [105],
                                spread_rate=0, slippage_rate=0)
    assert costs["exit_execution_type"] == "TAKER"


def test_cost_reconciliation_preserves_large_gap_losses():
    runner = BacktestRunner(fee_rate=0)
    bars = [Candle(0, 100, 100, 100, 100, 1), Candle(900000, 98, 98, 97, 98, 1)]
    trade = runner._to_trade({"decision": {"action": "EXECUTE"}, "signal": {"signal": "LONG"},
                              "risk": {"entry": 100, "stop_loss": 99.99, "tp1": 101}}, bars, 0)
    assert trade["net_rr"] == trade["gross_rr"] == -200


def test_full_exit_hit_is_counted_without_partial_exits():
    runner = BacktestRunner(fee_rate=0, partial_exits=False)
    trade = runner._to_trade({"decision": {"action": "EXECUTE"}, "signal": {"signal": "LONG"},
                              "risk": {"entry": 100, "stop_loss": 99, "tp1": 101}},
                             [Candle(0, 100, 101, 100, 101, 1)], 0)
    runner._record(trade)
    assert runner.statistics()["tp1"] == 1


def test_four_target_market_reprices_and_reorders_shares_at_fill():
    plan = dict(entry_type="MARKET", direction="LONG", entry=100, stop_loss=98, tick_size=.1,
                tp1=101.6, tp2=101.7, tp3=104, tp4=108, partial_exit_weight_basis="price_rank",
                partial_exit_weights=dict(tp1=.2, tp2=.4, tp3=.24, tp4=.16))
    bars = [Candle(0, 100.2, 102, 100.1, 102, 1), Candle(900000, 102, 109, 102, 108, 1)]
    _, trade, strategy = replay(plan, bars)
    assert trade["_levels"] == [2, 1, 3, 4]
    assert trade["gross_rr"] == strategy["gross_r"]
