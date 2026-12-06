
import pytest

from config import Config
from opportunity_pool import OpportunityPool
from strategy_lab import SMCModelSuite
from strategy_backtest import simulate_candidate
from target_ladder import FOUR_WEIGHTS, early_target
from telegram_command_service import _format_telegram_card
from telegram_tracking import apply_bar
from tests.test_smc_command_lifecycle import BTC, NOW, candidate as pool_candidate
from tests.test_smc_live_family import native_example
from tests.test_strategy_backtest import Bar
from utils.signal_card import build_selected_strategy_card


def test_four_targets_preserve_existing_levels_through_smc_pool_and_telegram(monkeypatch, tmp_path):
    import time

    monkeypatch.setattr(time, "time", lambda: NOW / 1000)
    monkeypatch.setattr(Config, "KILLZONE_ENABLED", False)
    monkeypatch.setattr(Config, "SMC_FOUR_TARGETS", False)
    suite = SMCModelSuite()

    def report():
        data, smc = native_example()
        data["tick_size"] = .1
        return suite.analyze(data, smc_result=smc)

    old = report()["selected"]
    monkeypatch.setattr(Config, "SMC_FOUR_TARGETS", True)
    new_report = report()
    new = new_report["selected"]
    assert (new["entry"], new["stop_loss"]) == (old["entry"], old["stop_loss"])
    assert [new[k] for k in ("tp2", "tp3", "tp4")] == [old[k] for k in ("tp1", "tp2", "tp3")]
    assert .8 <= new["risk_plan"]["tp1_net_rr"] < .83
    assert new["partial_exit_weights"] == pytest.approx(FOUR_WEIGHTS)
    card = build_selected_strategy_card({"symbol": BTC, "strategy_lab": new_report})
    assert len(card["tp_levels"]) == 4 and card["decision_action"] == "EXECUTE"
    assert "TP4:" in _format_telegram_card(card)
    pool = OpportunityPool(tmp_path, auto_persist=False, live_smc_only=True)
    try:
        assert pool.publish_cycle(1, [pool_candidate(new, BTC, NOW)])
        assert pool.get_best_setups()[0].tp4 == old["tp3"]
        assert pool.follow_best("11", 1)
        tracked = pool.tracking.tracked("11")[0][3]
        assert tracked["tp4"] == old["tp3"] and tracked["break_even_target"] == 3
        assert tracked["partial_weights"] == pytest.approx(FOUR_WEIGHTS)
    finally:
        pool.stop()


def test_overlap_notifies_and_fills_both_shares_without_moving_stop_until_tp3():
    plan = dict(symbol=BTC, direction="LONG", entry=100., stop_loss=98., tp1=102., tp2=102.,
                tp3=104., tp4=108., break_even_target=3, partial_weights=FOUR_WEIGHTS,
                status="PENDING", entry_reached=True, opened_at=NOW, entry_reached_at=NOW,
                payload={"execution_costs":{"entry_type":"LIMIT"}})
    card = dict(symbol=BTC, direction="LONG", entry_type="LIMIT", decision_action="EXECUTE",
                entry=100., stop_loss=98., tp_levels=[102, 102, 104, 108])
    assert "TP1 ve TP2 aynı fiyatta" in _format_telegram_card(card)
    assert apply_bar(plan, Bar(101, 102.1, 100.5, 101.8, NOW + 300_000), 300_000)
    assert plan["tps_hit"] == [1, 2]
    assert plan["realized_r"] == pytest.approx(.60)
    assert plan["trailing_stop"] == 98
    assert apply_bar(plan, Bar(102.6, 104.1, 101, 104, NOW + 600_000), 300_000)
    assert plan["trailing_stop"] == 100
    assert apply_bar(plan, Bar(105, 108.1, 103., 107, NOW + 900_000), 300_000)
    assert plan["status"] == "TP4" and plan["tps_hit"] == [1, 2, 3, 4]


def test_four_target_replay_charges_all_four_parts_and_preserves_break_even():
    fees = dict(maker_fee=.0002, taker_fee=.0005, spread_rate=.0002, slippage_rate=.0003)
    plan = dict(direction="LONG", entry_type="LIMIT", entry=100, stop_loss=98,
                tp1=102, tp2=102, tp3=104, tp4=108, partial_exit_weights=FOUR_WEIGHTS)
    bars = [Bar(100, 101, 99, 101, NOW), Bar(101.5, 102.5, 100.2, 102, NOW + 300000),
            Bar(103, 104.2, 102.7, 104, NOW + 600000), Bar(106, 108.1, 105, 108, NOW + 900000)]
    row = simulate_candidate(plan, bars, verified_limit=True, **fees)
    assert row["exit_reason"] == "TP4"
    assert row["gross_r"] == pytest.approx(.2 + .4 + .48 + .64)
    assert row["exit_fee_quote"] == pytest.approx(.0002 * (102*.60 + 104*.24 + 108*.16))
    bars[-1] = Bar(101, 101.5, 99.8, 100.2, NOW + 900000)
    row = simulate_candidate(plan, bars, verified_limit=True, **fees)
    assert row["exit_reason"] == "TRAILING_STOP"
    assert row["gross_r"] == pytest.approx(.20 + .40 + .48)


@pytest.mark.parametrize("direction,stop,target", [("LONG", 98., 101.6), ("SHORT", 102., 98.4)])
def test_net_early_target_is_symmetric_without_fees(direction, stop, target):
    fees = dict(maker_fee_rate=0., taker_fee_rate=0., spread_rate=0., slippage_rate=0.)
    assert early_target(direction, 100., stop, "LIMIT", .1, fees) == target


def test_market_follow_reprices_only_early_target_from_virtual_entry(monkeypatch):
    monkeypatch.setattr(Config, "MAX_MARKET_ENTRY_DISTANCE_PERCENT", .01)
    costs = dict(entry_type="MARKET", tick_size=.1,
                 maker_fee_rate=0., taker_fee_rate=0., spread_rate=0., slippage_rate=0.)
    plan = dict(symbol=BTC, direction="LONG", entry=100., stop_loss=98., tp1=101.6, tp2=104.,
                tp3=106., tp4=108., break_even_target=3, partial_weights=FOUR_WEIGHTS,
                status="PENDING", entry_reached=False, opened_at=NOW, payload={"execution_costs":costs})
    assert apply_bar(plan, Bar(100.5, 101.3, 100.2, 101, NOW + 300_000), 300_000)
    assert plan["entry_reached"] and plan["entry"] == 100.5
    assert [plan[k] for k in ("tp1", "tp2", "tp3", "tp4")] == [102.5, 104, 106, 108]
    assert plan["stop_loss"] == 98.
