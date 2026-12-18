"""Closed-bar timeline, fees and independent comparison states. No network."""
from copy import deepcopy

import pytest

from core.candle import Candle
from pusula.profit_guard import first_partial, preview, protective_stop, track_protection
from pusula.seyir_replay import Comparison
from pusula.seyir_v2 import review, summary, tracking_line, monitor
from strategy_backtest import simulate_candidate
from target_ladder import four_weights_by_price, prices
from tests.test_seyir_v2 import BTC, NOW, FIVE, market

COSTS = dict(maker_fee=.0002, taker_fee=.00055, spread_rate=.0002, slippage_rate=.0003)


def setup(side="LONG"):
    sign = 1 if side == "LONG" else -1
    levels = [100 + sign*p for p in (1, 2, 4, 8)]
    candidate = dict(strategy_id="smc", direction=side, entry=100., stop_loss=100-2*sign,
                     entry_type="LIMIT", target_model="SMC_STRUCTURAL", tick_size=.01,
                     partial_exit_weights=four_weights_by_price(side, levels),
                     **dict(zip(["tp1","tp2","tp3","tp4"], levels)))
    candidate["seyir_v2"] = dict(review(market(side), candidate), atr=.2)
    return candidate


def bar(i, o, h, l, c, side="LONG", volume=1):
    if side == "SHORT":
        o, h, l, c = 200-o, 200-l, 200-h, 200-c
    return Candle(NOW+i*FIVE, o, h, l, c, volume)


def replay(candidate, bars, **options):
    return simulate_candidate(candidate, bars, max_bars=None, execution_timeframe="5m",
                              verified_limit=True, **COSTS, **options)


def test_partial_cost_uses_nearest_label_saved_weights_and_residual_only():
    targets = [102., 101., 104., 106.]
    weights = four_weights_by_price("LONG", targets)
    info = first_partial("LONG", 100., 98., targets, weights, "LIMIT", **COSTS)
    cost = 100*.0002 + .2*101*.0002 + .8*100*.00105
    assert info["first"] == 101 and info["fraction"] == pytest.approx(.2)
    assert info["cost_r"] == pytest.approx(cost/2)
    assert info["net_r"] == pytest.approx((.2-cost)/2)
    targets[0] = 101
    tied = first_partial("LONG", 100., 98., targets, weights, "LIMIT", **COSTS)
    assert tied["fraction"] == pytest.approx(.6)
    assert tied["net_r"] > info["net_r"]


@pytest.mark.parametrize("invalid", [float("nan"), float("inf"), -1, None, True])
def test_bad_rate_or_weight_is_unknown(invalid):
    c = setup()
    assert preview(c, dict(COSTS, taker_fee=invalid)) is None
    c["partial_exit_weights"]["tp2"] = invalid
    assert preview(c, COSTS) is None


@pytest.mark.parametrize("side", ["LONG", "SHORT"])
def test_only_next_candle_can_hit_new_level_and_gap_gets_actual_open(side):
    c = setup(side)
    bars = [bar(0,100,101.7,99.1,101.6,side), bar(1,101.6,101.7,100.4,100.6,side)]
    original = deepcopy(c)
    assert replay(c, bars) is None
    outcome = replay(c, bars, protect_profit=True)
    assert outcome["exit_reason"] == "PROTECTED_STOP"
    assert outcome["closed_at_ms"] == NOW+2*FIVE
    assert outcome["gross_r"] == pytest.approx((.2 + .8*.8)/2)
    assert outcome["net_r"] < outcome["gross_r"]
    assert outcome["cost_reconciliation_error_r"] == 0
    bars[1] = bar(1,99.5,100.5,99.2,100,side)
    gap = replay(c, bars, protect_profit=True)
    assert gap["gross_r"] == pytest.approx((.2-.8*.5)/2)
    assert c == original


@pytest.mark.parametrize("side", ["LONG", "SHORT"])
def test_can_keep_running_to_last_target_and_never_relaxes(side):
    c = setup(side)
    bars = [bar(0,100,101.7,99,101.6,side),bar(1,101.6,109,101,108,side)]
    result = replay(c,bars,protect_profit=True)
    assert result["exit_reason"] == "TP4"
    assert result["net_r"] == replay(c,bars)["net_r"]
    sign = 1 if side=="LONG" else -1
    level = protective_stop(side,100,prices(c),.23,.1,100+sign*1.77,c["stop_loss"])
    assert level == pytest.approx(100+sign*.8)
    assert protective_stop(side,100,prices(c),.23,.1,100+sign*1.2,level) == level


def test_wick_or_zero_volume_does_not_arm_protection():
    c = setup()
    for close, volume in [(100.8,1),(101.5,0)]:
        bars = [bar(0,100,101.6,99,close,volume=volume),bar(1,100.2,100.5,99,100)]
        assert replay(c,bars,protect_profit=True) is None


@pytest.mark.parametrize("side", ["LONG", "SHORT"])
def test_cancel_stale_limit_only_after_target_precedes_entry(side):
    c = setup(side)
    bars = [bar(0,100.8,101.5,100.6,101.2,side),bar(1,100,100.5,97,98,side)]
    assert replay(c,bars)["exit_reason"] == "STOP"
    details = {}
    assert replay(c,bars,check_partial=True,execution_diagnostics=details) is None
    assert details["reason"] == "TARGET_BEFORE_ENTRY"
    bars[0] = bar(0,100.8,101.5,99.5,100.2,side)
    assert replay(c,bars,check_partial=True,execution_diagnostics=details) is None
    assert details["reason"] == "LIMIT_ENTRY_EXIT_ORDER_UNVERIFIED"


def test_comparison_separates_stressed_costs_from_default_display():
    c = setup()
    note = c["seyir_v2"]
    assert note["first_partial"]["covered"]
    assert "İlk hedef" in summary(note, BTC, "LONG", NOW)
    history = {"5m":[bar(0,100,101.6,99,101.6),bar(1,101.6,101.9,97,98)],"15m":market()["15m"]}
    comp = Comparison(NOW, limit_expiry_bars=8, **dict(COSTS, taker_fee=.005))
    comp.observe(BTC,c,history,21)
    report = comp.report()
    assert report["diagnostics"]["quality"]["PARTIAL_COST"] == 1
    assert not report["arms"]["quality_protection"]["all"]["n"]
    assert report["arms"]["smc"]["trades"][0]["exit_reason"] == "TRAILING_STOP"
    assert report["arms"]["protection"]["protected_stops"] == 1
    assert note["first_partial"]["covered"]


def test_shadow_position_does_not_modify_live_targets_stop_or_status():
    p = dict(setup(), symbol=BTC, entry_reached=True, entry_reached_at=NOW,
             opened_at=NOW, status="PENDING")
    original = deepcopy(p)
    for i, b in enumerate((bar(0,100,101.6,99,101.6),bar(1,101.6,101.8,100.4,101))):
        stamp=NOW+(i+1)*FIVE
        monitor(p,b.close,stamp)
        track_protection(p,b,stamp)
        assert ("Deneme stopu" in tracking_line(p,stamp)) == (i==0)
        assert not tracking_line(p,stamp+FIVE)
    assert p["profit_guard"]["done"]
    assert {k:p[k] for k in original} == original


def test_matched_exits_exclude_unrelated_signals_and_count_clipped_winners():
    from pusula.seyir_replay import matched_exits
    row = dict(symbol=BTC, direction="LONG", entry_type="LIMIT", entry=100, stop_loss=98,
               signal_time_ms=NOW, fill_time_ms=NOW+FIVE, net_r=1.2)
    other = dict(row, symbol="ETH/USDT:USDT", net_r=-1.)
    trial = [dict(row, net_r=.3), dict(other, net_r=.1), dict(row, signal_time_ms=NOW-FIVE)]
    assert matched_exits([row, other], trial) == dict(
        n=2, baseline_only=0, trial_only=1, net_delta=.2, improved=1, worse=1,
        winners_cut=1, losses_reversed=1)
    assert matched_exits([row], [dict(row, fill_time_ms=NOW)])["net_delta"] is None


def test_gap_after_arming_invalidates_the_trial_stop():
    plan = dict(setup(), symbol=BTC, entry_reached=True, entry_reached_at=NOW, opened_at=NOW)
    track_protection(plan, bar(0,100,101.6,99,101.6), NOW+FIVE)
    track_protection(plan, bar(2,101.6,101.8,101,101.7), NOW+3*FIVE)
    assert plan["profit_guard"]["reason"] == "GAP"
    assert plan["profit_guard"]["done"]


@pytest.mark.parametrize("keep_open", [True, False])
def test_paired_stop_waits_for_original_smc_slot_and_releases_after_close(keep_open):
    first = setup()
    history = {"15m":market()["15m"], "5m":[
        bar(0,100,101.7,99.1,101.6), bar(1,101.6,101.7,100.4,100.6),
        bar(2,100.6,100.8,100,100.2), bar(3,100,100.4,99.5,100.2),
        bar(4,100.2,100.5,97,98), bar(5,98,100.5,98,100),
        bar(6,100,101,97,98)]}
    if keep_open:
        history["5m"] = history["5m"][:4]
    comp = Comparison(NOW, limit_expiry_bars=8, **COSTS)
    comp.observe(BTC, first, history, 21)
    for i in range(1, 2 if keep_open else 3):
        stamp = NOW + 3*i*FIVE
        history["15m"].append(Candle(stamp-3*FIVE, 100,102,97,100,5))
        later = dict(first, tp4=108+i, seyir_v2=dict(first["seyir_v2"], at=stamp))
        comp.observe(BTC, later, history, 21+i)
    report = comp.report()
    paired = report["arms"]["protection_smc_slots"]
    assert report["diagnostics"]["protection_smc_slots"]["SMC_SLOT_BLOCKED"] == 1
    assert paired["trades"][0]["exit_reason"] == "PROTECTED_STOP"
    assert paired["all"]["n"] == (1 if keep_open else 2)
    assert not paired["open_marks"]
    if keep_open:
        assert report["arms"]["smc"]["open_marks"]
        assert report["arms"]["protection"]["open_marks"]
    else:
        assert report["arms"]["protection"]["all"]["n"] == 3
        assert paired["trades"][1]["signal_time_ms"] == NOW+6*FIVE
