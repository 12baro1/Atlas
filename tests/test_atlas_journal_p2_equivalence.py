"""Characterization cases pinned to the unmodified #309 signal journal."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from trade_journal import TradeJournal


@pytest.mark.parametrize("model", ["legacy_round_trip", "per_fill_maker_taker_with_market_friction"])
@pytest.mark.parametrize("case,hit,levels,status,result,net", [
    ("stop", True, [], "SL", "LOSS", (-1.13, -1.2)),
    ("partial", True, [1, 2], "SL", "PARTIAL", (1.1045, 1.0743)),
    ("sparse", False, [1, 3], "TP3", "WIN", (1.1045, 1.114)),
    ("fourth", False, [1, 2, 3, 4], "TP4", "WIN", (1.1045, 1.114)),
    ("pending", False, [], "PENDING", None, (-1.13, -1.199)),
])
def test_recorded_signal_costs_and_resolution_match_baseline(monkeypatch, model, case, hit, levels, status, result, net):
    journal = TradeJournal.__new__(TradeJournal)
    journal._persist_signal_outcome = Mock()
    monkeypatch.setattr("trade_journal.time.time", lambda: 1000)
    outcome = dict(
        entry=100, stop_loss=99, tp1=101, tp2=102, tp3=103, tp4=104,
        status="PENDING", realized_r=1.2345 if levels else -1.0,
        hit_sl=hit, tps_hit=levels, trailing_stop=100,
        payload={"execution_costs": {"model": model, "entry_type": "MARKET",
            "partial_exit_weights": {1: .2, 2: .4, 3: .24, 4: .16},
            "round_trip_cost_rate": .001, "spread_buffer": .01, "slippage_buffer": .02}},
    )
    assert journal._finalize_signal_outcome(outcome) is outcome
    assert outcome["realized_r"] == net[model.startswith("per_fill")]
    assert (outcome["status"], outcome["final_result"]) == (status, result)
    assert outcome.get("resolved_at") == (None if case == "pending" else 1000000)
    assert [outcome[key] for key in ("entry", "stop_loss", "tp1", "tp2", "tp3", "tp4")] == [100, 99, 101, 102, 103, 104]
    journal._persist_signal_outcome.assert_called_once_with(outcome)
    if case != "pending":
        assert journal._finalize_signal_outcome(outcome)["realized_r"] == net[model.startswith("per_fill")]


@pytest.mark.parametrize("side,stop,target", [("LONG", 99, 102), ("SHORT", 101, 98)])
@pytest.mark.parametrize("both", [True, False])
def test_tracked_exit_price_and_reason_remain_stop_first(side, stop, target, both):
    journal = TradeJournal.__new__(TradeJournal)
    journal.close_trade = Mock(return_value={"closed": True})
    trade = dict(id="trade", opened_at=1000, side=side, entry=100, stop_loss=stop, tp1=target)
    candle = SimpleNamespace(time=2000, high=102 if side == "LONG" or both else 100,
                             low=98 if side == "SHORT" or both else 100)
    assert journal.resolve_open_signal(trade, [candle]) == {"closed": True}
    journal.close_trade.assert_called_once_with(
        "trade", stop if both else target, result="LOSS" if both else "WIN",
        timestamp=2000, reason="stop_loss_hit" if both else "target_hit",
    )
