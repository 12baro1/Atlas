"""Regression tests for the SMC -> pool -> actual tracked signal cost model."""
import json

import pytest

from config import Config
from pusula.seyir_replay import Comparison, sensitivity
from strategy_lab import _risk_validate_candidate
from telegram_tracking import CandleSimulation
from tests.test_runtime_pool_integration import engine_shaped_result, make_runtime
from tests.test_profit_guard import BTC, FIVE, NOW, bar, market, setup

MODEL = "per_fill_maker_taker_with_market_friction"


@pytest.mark.parametrize("order", ["LIMIT", "MARKET"])
def test_reconciled_fees_survive_pool_roundtrip_and_match_the_planned_stop(monkeypatch, order):
    monkeypatch.setattr(Config, "STOP_SLIPPAGE_BUFFER_RATE", .00041)
    monkeypatch.setattr(Config, "TAKER_FEE_RATE", .00057)
    selected = engine_shaped_result(entry_type=order)["strategy_lab"]["selected"]
    selected.update(strategy_id="smc", atr=150, _market_maker_fee_rate=.00018, _market_spread_rate=.00026)
    check = _risk_validate_candidate(selected)
    assert check["eligible"]
    risk = check["risk_plan"]
    selected.update(risk_plan=risk, partial_exit_weights=risk["partial_exit_weights"])
    item = make_runtime()._setup_to_candidate(selected, BTC)
    saved = json.loads(json.dumps(item.to_dict(), allow_nan=False))
    costs = saved["execution_costs"]
    assert costs["model"] == MODEL
    assert (costs["maker_fee_rate"], costs["taker_fee_rate"], costs["spread_rate"],
            costs["slippage_rate"]) == (.00018, .00057, .00026, .00041)
    monkeypatch.setattr(Config, "STOP_SLIPPAGE_BUFFER_RATE", .08)
    plan = dict(selected, status="PENDING", hit_sl=True, realized_r=-1.,
                payload={"execution_costs": dict(costs, entry_type=order)})
    CandleSimulation()._finalize_signal_outcome(plan)
    assert plan["cost_model"] == MODEL
    assert plan["execution_cost_rr"] == risk["stop_execution_cost_r"]
    assert plan["realized_r"] == round(-1-risk["stop_cost_breakdown"]["total"]/500, 4)


def test_sensitivity_groups_by_entry_day_and_does_not_promote_a_single_day():
    rows = [dict(fill_time_ms=day*86400000, closed_at_ms=day*86400000+300000,
                 direction="LONG", symbol=symbol, net_r=r)
            for day, symbol, r in [(1, "X", 2.), (1, "Y", 3.), (3, "X", -1.)]]
    result = sensitivity(rows)
    assert (result["entry_days"], result["symbols"]) == (2, 2)
    assert result["net_without_best_trade"] == 1.
    assert result["net_without_best_day"] == -1.
    assert result["net_without_best_symbol"] == 1.
    assert result["by_direction"]["SHORT"]["n"] == 0
    assert sensitivity(rows[:2])["net_without_best_day"] is None
    assert sensitivity([])["net_without_best_trade"] is None


@pytest.mark.parametrize("invalid", [float("nan"), float("inf"), -.01, 1.])
def test_bad_execution_rates_do_not_get_published(invalid):
    c = engine_shaped_result()["strategy_lab"]["selected"]
    c.update(strategy_id="smc", atr=150, _market_taker_fee_rate=invalid)
    assert not _risk_validate_candidate(c)["eligible"]


@pytest.mark.parametrize("side", ["LONG", "SHORT"])
def test_hybrid_uses_pivot_break_only_and_never_looks_inside_the_following_bar(side):
    c = setup(side)
    c["seyir_v2"]["pivot"] = 99.25 if side == "LONG" else 100.75
    candles = [bar(0,100,100.2,98.9,99,side), bar(1,99.2,109,96,105,side)]
    history = {"5m": candles, "15m": market(side)["15m"]}
    comp = Comparison(NOW, limit_expiry_bars=8)
    comp.observe(BTC, c, history, 21)
    arms = comp.report()["arms"]
    trade = arms["pivot_protection_smc_slots"]["trades"][0]
    assert trade["exit_reason"] == "SHADOW_EXIT" and trade["gross_r"] == -.4
    assert trade["closed_at_ms"] == NOW+FIVE
    assert arms["smc"]["trades"][0]["gross_r"] == -1.


def test_hybrid_does_not_act_on_giveback_without_a_broken_pivot():
    c = setup()
    c.update(tp1=104., tp2=105., tp3=106., tp4=108.)
    candles = [bar(0,100,103,99,102.8), bar(1,102.8,103,100,101),
               bar(2,101,101,99,100)]
    comp = Comparison(NOW, limit_expiry_bars=8)
    comp.observe(BTC, c, {"5m":candles, "15m":market()["15m"]}, 21)
    arms = comp.report()["arms"]
    assert arms["exit_smc_slots"]["reviews"] == 1
    assert len(arms["pivot_protection_smc_slots"]["open_marks"]) == 1


def _active(side="LONG"):
    c = setup(side)
    c["seyir_v2"]["pivot"] = 99.25 if side == "LONG" else 100.75
    return dict(c, symbol=BTC, status="PENDING", entry_reached=True, opened_at=NOW, entry_reached_at=NOW,
                next_bar_time=NOW, partial_weights=c["partial_exit_weights"], realized_r=0.,
                payload={"execution_costs":dict(entry_type="LIMIT", model=MODEL,
                         maker_fee_rate=.0002, taker_fee_rate=.00055, spread_rate=.0002, slippage_rate=.0003)})


def _trigger(side="LONG"):
    from telegram_tracking import evaluate
    state, plan = evaluate(BTC, "ACTIVE", json.dumps(_active(side)), NOW+FIVE,
                           [bar(0,100,100.2,98.9,99,side)])
    assert state == "ACTIVE" and plan["seyir_exit"]["at"] == NOW+FIVE
    return plan


@pytest.mark.parametrize("side", ["LONG", "SHORT"])
def test_forward_pair_uses_next_open_even_if_actual_signal_stops_in_that_bar(monkeypatch, side):
    from telegram_tracking import evaluate
    from pusula.seyir_audit import panel, records
    monkeypatch.setattr(Config, "SEYIR_V2_SHADOW", True)
    raw = json.dumps(_trigger(side))
    candle = bar(1,99.2,99.3,97,98,side)
    state, plan = evaluate(BTC, "ACTIVE", raw, NOW+2*FIVE, [candle])
    assert state == "CLOSED" and plan["status"] == "SL"
    trial = plan["seyir_exit"]
    assert trial["price"] == candle.open and trial["source"] == "bar"
    assert trial["net_r"] == round(-.4 - (100*.0002+candle.open*.00105)/2,4)
    assert plan["gross_realized_r"] == -1
    tracked = [(BTC, 1, state, plan)]
    assert list(records(tracked))[0]["early_net"] == trial["net_r"]
    assert "1/1" in " ".join(panel(tracked))
    assert "daha iyi 1" in " ".join(panel(tracked))
    assert panel([(BTC, 1, state, dict(plan, exit_reason="MANUAL_CLOSE"))]) == []
    trial["net_r"] = 99.
    assert "0/1" in " ".join(panel(tracked))
    monkeypatch.setattr(Config, "SEYIR_V2_SHADOW", False)
    _, control = evaluate(BTC, "ACTIVE", raw, NOW+2*FIVE, [candle])
    assert "price" not in control["seyir_exit"]
    assert {k:v for k,v in control.items() if k != "seyir_exit"} == {
        k:v for k,v in plan.items() if k != "seyir_exit"}


def test_first_review_freezes_only_existing_target_fills_and_cannot_repeat():
    from pusula.seyir_forward import freeze_review, observe_open, observed_net
    plan = _active()
    ts = NOW + FIVE
    plan["seyir_path"] = dict(first_review=dict(at=ts, reason="GIVEBACK"))
    freeze_review(plan, ts, [1], [.2,.4,.24,.16])
    plan["tps_hit"] = [1,2]
    observe_open(plan, ts, 100.5, 2., "bar")
    charge = 100*.0002 + .2*101*.0002 + .8*100.5*.00105
    assert observed_net(plan, ts) == round((.2+.8*.5-charge)/2,4)
    observe_open(plan, ts, 102., 1., "trade")
    assert plan["seyir_exit"]["price"] == 100.5
    assert observed_net(plan, ts-1) is None


def test_incomplete_or_legacy_evidence_stays_unpriced():
    from pusula.seyir_forward import observe_open
    p = _trigger()
    for t, price, volume in [(NOW+2*FIVE,100,5), (NOW+FIVE,99,0),
                             (NOW+FIVE,float("nan"),2), (NOW+FIVE,None,1)]:
        observe_open(p, t, price, volume, "bar")
    assert "net_r" not in p["seyir_exit"]
    p["payload"]["execution_costs"]["model"] = "legacy_round_trip"
    observe_open(p,NOW+FIVE,99.,1.,"bar")
    assert "net_r" not in p["seyir_exit"]


@pytest.mark.parametrize("ambiguous", [True, False])
def test_trade_stream_never_substitutes_a_later_price_for_an_ambiguous_open(ambiguous):
    from tracking_history import TradeGroup
    from telegram_tracking import evaluate_live
    raw = json.dumps(_trigger())
    groups = [TradeGroup(NOW+FIVE+10, {99.,99.2} if ambiguous else {99.}, 2.),
              TradeGroup(NOW+FIVE+20, {98.9}, 1.)]
    state, p = evaluate_live(BTC,"ACTIVE",raw,NOW+FIVE+6000,lambda *a:groups)
    assert state == "ACTIVE"
    assert p["seyir_exit"].get("price") == (None if ambiguous else 99.)


def test_zero_weight_target_does_not_block_a_supported_three_target_trial():
    from pusula.seyir_forward import freeze_review, observe_open, observed_net
    from pusula.profit_guard import first_partial
    p = _active()
    p.pop("tp4")
    ts = NOW+FIVE
    p["seyir_path"] = dict(first_review=dict(at=ts, reason="GIVEBACK"))
    freeze_review(p, ts, [1,2], [0.,0.,0.])
    assert "seyir_exit" not in p
    freeze_review(p, ts, [1,2], [.5,0.,.5])
    observe_open(p,ts,100.,1.,"bar")
    info = first_partial("LONG",100.,98.,[101.,102.,104.],dict(tp1=.5,tp2=0.,tp3=.5),"LIMIT",
                         maker_fee=.0002,taker_fee=.00055,spread_rate=.0002,slippage_rate=.0003)
    assert info["fraction"] == .5
    assert observed_net(p,ts) == round(info["net_r"], 4)
