from copy import deepcopy
import time

import pytest

from config import Config
from core.candle import Candle
from opportunity_pool import SetupCandidate
from pusula import seyir_v2 as v
from pusula.seyir_audit import records, attribution, panel
from tests.test_scan_virtual_portfolio import BTC, observation, pool, service
from tests.test_smc_live_family import native_example
from strategy_lab import SMCModelSuite

NOW = 1800000000000
FIVE = 300000


def market(side="LONG"):
    data = dict(symbol=BTC, snapshot_timestamp_ms=NOW)
    for tf, count in (("4h", 50), ("15m", 22)):
        width = v.TF_PERIOD_MS[tf]
        data[tf] = [Candle(t, 100., 101., 99., 100., 10) for t in range(NOW-count*width, NOW, width)]
    last = data["15m"][-1]
    if side == "LONG":
        last.low, last.close = 96., 100.5
    else:
        last.high, last.close = 104., 99.5
    return data


def plan(side="LONG"):
    return dict(strategy_id="smc", direction=side, entry=100., stop_loss=97 if side=="LONG" else 103,
                target_model="SMC_STRUCTURAL", smc_motor_conflict={"votes": []})


@pytest.mark.parametrize("side", v.SIDES)
def test_bidirectional_observation_and_future_isolation(side):
    data, c = market(side), plan(side)
    saved = deepcopy(c)
    result = v.review(data, c)
    assert result["verdict"] == "PASS" and result["seyir_side"] == side
    assert result["score"] == result["support"] <= 10 and c == saved
    for tf in ("15m", "4h"):
        data[tf].append(Candle(NOW, 1, 999, 1, 999, 333))
    assert result == v.review(data, c)
    assert v.summary(result, BTC, side, NOW)
    assert not v.summary(result, BTC, side, NOW+v.WIDTH)
    assert not v.summary(result, "ETH", side, NOW)
    assert not v.summary(result, BTC, side, NOW-1)


@pytest.mark.parametrize("problem", ["old", "gap", "duplicate", "nan", "empty", "bad", "double"])
def test_unknown_and_outside_bar_cannot_vote(problem):
    data = market()
    if problem == "old":
        data["snapshot_timestamp_ms"] += v.WIDTH
    elif problem == "gap":
        data["4h"].pop(15)
    elif problem == "duplicate":
        data["15m"][-2] = data["15m"][-3]
    elif problem == "nan":
        data["4h"][4].high = float("nan")
    elif problem == "empty":
        data["15m"][-1].volume = 0
    elif problem == "bad":
        data["4h"][-1].low = 105
    else:
        data["15m"][-1].high = 105
    r = v.review(data, plan())
    assert r["verdict"] == "WAIT" and not r.get("score")


def test_correlated_votes_never_stack_and_oi_is_not_a_vote():
    c = plan()
    c["smc_motor_conflict"]["votes"] = [
        dict(direction=d, score=n, motor=m)
        for d,n,m in [("LONG", 8, "mean_reversion"), ("LONG", 9, "trend_pullback"),
                      ("SHORT", 7, "relative_strength")]]
    data = market()
    data["shared_market_evidence"] = {"open_interest": {"state": "FRESH", "change_pct": -7}}
    note = v.review(data, c)
    assert note["reason"] == "CONFLICT" and note["support"] == 9 and note["opposition"] == 7
    assert note["oi_change_pct"] == -7 and len(note["motors"]) == 4
    assert not v.review(dict(data, symbol="BTC/USDT"), c)
    assert not v.review(data, dict(c, strategy_id="other"))
    assert v.review(data, dict(c, stop_loss=99.5))["reason"] == "STRUCTURE"


def test_regime_routes():
    bars = market()["15m"]
    vote = v.rejection(bars)
    assert v._route("TRENDING_UP","LONG",bars,vote) == ("PULLBACK","OK")
    assert v._route("TRENDING_DOWN","LONG",bars,vote) == ("REVERSAL","OK")
    assert v._route("COMPRESSION","LONG",bars,vote)[1] == "BREAK"
    assert v._route("HIGH_VOLATILITY","SHORT",bars,vote)[1] == "VOL"
    assert v._route("TRANSITION","LONG",bars,vote) == ("REVERSAL","OK")
    assert v._route("TRANSITION","SHORT",bars,vote)[1] == "UNCLEAR"


def test_selection_is_unchanged_and_serializes(monkeypatch):
    data, smc = native_example()
    data.update(symbol=BTC, snapshot_timestamp_ms=NOW)
    monkeypatch.setattr(Config, "KILLZONE_ENABLED", False)
    def winner(enabled):
        monkeypatch.setattr(Config, "SEYIR_V2_SHADOW", enabled)
        return SMCModelSuite().analyze(deepcopy(data), smc_result=deepcopy(smc))["selected"]
    control, shadow = winner(False), winner(True)
    assert shadow.pop("seyir_v2")["verdict"] == "WAIT"
    assert shadow == control
    item = observation()["setup"]
    assert "seyir_v2" not in SetupCandidate.from_dict(dict(item, seyir_v2="bad")).to_dict()


def test_chat_isolation_journal_and_never_automatic_close(pool, monkeypatch):
    monkeypatch.setattr(time, "time", lambda: NOW/1000)
    monkeypatch.setattr(Config, "SEYIR_V2_SHADOW", True)
    chat = service()
    row = observation()
    row["setup"].update(strategy_id="smc", seyir_v2=dict(v.review(market(), plan()), pivot=49900, atr=100))
    store = pool.tracking
    store.follow_analysis(chat.chat_id, row)
    assert not store.shadow_positions(chat.chat_id)

    def advance(i, low, high):
        monkeypatch.setattr(time, "time", lambda: (NOW+(i+1)*FIVE)/1000)
        price = (low+high)/2
        store.advance_tracking(BTC, [Candle(NOW+i*FIVE, price, high, low, price, 10)])
        return store.tracked(chat.chat_id)[0]

    assert advance(1, 49999, 50050)[2] == "ACTIVE"
    assert store.shadow_positions(chat.chat_id) == [(BTC, "LONG")]
    assert not store.shadow_positions("another")
    _, _, state, p = advance(2, 49750, 49850)
    assert state == "ACTIVE" and p["seyir_path"]["action"] == "REVIEW"
    assert "çıkışı incele" in chat.handle_islemler()
    assert not v.tracking_line(p, NOW+4*FIVE)
    assert advance(3, 49400, 49800)[2] == "CLOSED"
    tracked = store.tracked(chat.chat_id)
    assert list(records(tracked))[0]["early_review"]
    assert panel(tracked) and not store.shadow_positions(chat.chat_id)
    assert not list(records([(BTC, 1, "CLOSED", dict(tracked[0][3], exit_reason="MANUAL_CLOSE"))]))


def test_portfolio_budget_and_sign():
    positions = [(BTC, "SHORT")]
    pair = frozenset((BTC,"ETH"))
    assert v.exposure("ETH","LONG",positions,{pair:-.94}) == "CORRELATED"
    assert v.exposure("ETH","LONG",positions,{pair:.96}) == "OK"
    assert v.exposure("ETH","LONG",positions,{}) == "UNKNOWN"
    assert v.exposure("ETH","LONG",positions*3,{}) == "LIMIT"


def test_attribution_purges_boundary_and_never_mixes_symbols():
    rows = [dict(context=(BTC,), at=i*3, closed_at_ms=i*3+1, net_r=-1,
                 motors=[["a","LONG",6], ["a","LONG",9]]) for i in range(600)]
    assert list(attribution(rows))[0]["research_delta"] == -.25
    rows[299]["closed_at_ms"] = 900
    result, other = attribution([*rows,dict(rows[0], context=("ETH",))])
    assert result["train"]["n"] == 299 and result["validation"]["n"] == 300
    assert not result["research_delta"] and not other["research_delta"]


def test_next_open_review_costs_and_stop_priority():
    from strategy_backtest import simulate_candidate
    from tests.test_strategy_backtest import candidate
    c = dict(candidate(), seyir_v2=dict(v.review(market(), plan()), pivot=99.5))
    bars = [Candle(NOW,100,100.5,98.5,99,1), Candle(NOW+FIVE,98.8,101,97,98,1)]
    def replay():
        return simulate_candidate(c,bars,execution_timeframe="5m", shadow_exit=True)
    r = replay()
    assert r["exit_reason"] == "SHADOW_EXIT" and r["closed_at_ms"] == NOW+FIVE
    assert r["gross_r"] == -.6 and r["net_r"] < r["gross_r"]
    assert not r["cost_reconciliation_error_r"]
    bars[0].low = 97
    assert replay()["exit_reason"] == "STOP"


def test_comparison_isolated_slots_and_purging():
    from pusula.seyir_replay import Comparison
    from tests.test_strategy_backtest import candidate
    c = dict(candidate(), strategy_id="smc", seyir_v2=dict(v.review(market(), plan()),
             pivot=99.5, verdict="WAIT", reason="CONFLICT"))
    bars = [Candle(NOW,100,100.5,98.5,99,1), Candle(NOW+FIVE,98.8,101,97,98,1)]
    history = {"5m":bars,"15m":market()["15m"]}
    compare = Comparison(NOW+2*FIVE, limit_expiry_bars=8)
    compare.observe(BTC,c,history,21)
    result = compare.report()["arms"]
    assert result["smc"]["purged"]["n"] == 1 and result["exit"]["is"]["n"] == 1
    assert result["entry"]["all"]["n"] == result["entry_exit"]["all"]["n"] == 0
    assert result["exit"]["reviews"] == 1
    with pytest.raises(ValueError):
        compare.observe(BTC,c,history,20)


def test_transition_uses_closed_hour_and_planned_limit(monkeypatch):
    data = market()
    data["15m"][-1].low = 99
    hour = 3600000
    data["1h"] = [Candle(t,100,101,99,100,2) for t in range(NOW-50*hour,NOW,hour)]
    monkeypatch.setattr(v.MarketRegimeEngine, "analyze", lambda self,bars: dict(active=True, regime="TRANSITION"))
    c = dict(plan(), entry=99.7, entry_type="LIMIT")
    assert v.review(data, c)["reason"] == "UNCLEAR"
    c["smc_motor_conflict"]["votes"] = [dict(motor="relative_strength",direction="LONG",score=6)]
    note = v.review(data, c)
    assert note["route"] == "LIMIT_RETEST" and note["verdict"] == "PASS"
    assert v.review(data, dict(c, entry_type="MARKET"))["reason"] == "UNCLEAR"
    data["1h"][-1].time = NOW
    assert v.review(data, c)["reason"] == "DATA"


def test_end_mark_not_counted_as_closed():
    from pusula.seyir_replay import Comparison
    from tests.test_strategy_backtest import candidate
    c = dict(candidate(), strategy_id="smc", seyir_v2=v.review(market(), plan()))
    hist = {"5m":[Candle(NOW,100,101,99.8,100.8,1)], "15m":market()["15m"]}
    comp = Comparison(NOW, limit_expiry_bars=8)
    comp.observe(BTC, c, hist, 21)
    arm = comp.report()["arms"]["smc"]
    assert arm["all"]["n"] == 0 and len(arm["open_marks"]) == 1
    assert 0 < arm["net_if_closed"] < .4


def test_pool_shadow_no_follow_and_switch(pool, monkeypatch):
    monkeypatch.setattr(time, "time", lambda: NOW/1000)
    monkeypatch.setattr(Config, "SEYIR_V2_SHADOW", True)
    row = observation(stamp=NOW)
    row["setup"]["seyir_v2"] = v.review(market(), plan())
    item = SetupCandidate.from_dict(row["setup"])
    chat = service()
    assert "uyumlu" in chat._shadow_lines(pool,[item])[BTC]
    monkeypatch.setattr(Config, "SEYIR_V2_SHADOW", False)
    assert not chat._shadow_lines(pool,[item])
    assert not pool.tracking.tracked(chat.chat_id)


def test_offline_comparison_with_killzone_off(monkeypatch):
    import backtest
    import strategy_backtest as sb
    from tests.test_strategy_backtest import candidate
    from unittest.mock import MagicMock

    bars = [Candle(NOW+i*v.WIDTH,100,101,99,100,10) for i in range(-319,1)]
    future = [Candle(NOW+i*FIVE,100,101,97,98,5) for i in range(3)]
    hist = {"15m":bars, "symbol":BTC}
    monkeypatch.setattr(Config, "SEYIR_V2_SHADOW", True)
    monkeypatch.setattr(Config, "KILLZONE_ENABLED", False)
    monkeypatch.setattr(time, "time", lambda: (NOW+v.WIDTH)/1000)
    for name in ("_disable_backtest_live_features", "_market_listing_time_ms", "_validate_backtest_history",
                 "_validate_backtest_coverage", "attach_historical_smt_universe", "archived_microstructure_at"):
        monkeypatch.setattr(sb, name, lambda *a, **kw: None)
    monkeypatch.setattr(sb, "load_historical", lambda *a, **kw: hist)
    micro = [Candle(NOW-i*FIVE,100,101,99,100,10) for i in range(319*3,0,-1)]
    monkeypatch.setattr(backtest, "load_killzone_history", lambda *a: micro+future)
    monkeypatch.setattr(backtest.exchange, "market", lambda s: {"precision":{"price":".01"}})
    monkeypatch.setattr(sb, "load_historical_derivatives", lambda *a: {
        "derivatives_data_quality":{"funding":"HISTORICAL"},
        "funding_records":[{"timestamp":NOW,"value":.001}]})
    engine = MagicMock()
    monkeypatch.setattr(sb,"AtlasEngine",lambda:engine)
    journal = MagicMock()
    monkeypatch.setattr(sb,"StrategyOutcomeJournal",lambda:journal)
    c = dict(candidate(), strategy_id="smc", seyir_v2=v.review(market(), plan()))
    def analyze(snap, track_signal):
        assert not track_signal and snap["tick_size"] == .01
        return {"strategy_lab": {"selected":c if snap["snapshot_timestamp_ms"]==NOW else None}}
    engine.analyze.side_effect = analyze
    result = sb.run_seven_strategy_backtest(BTC, days=1, compare_seyir=True)
    assert result["seyir_v2"]["arms"]["smc"]["all"]["n"] == 1
    stress = result["seyir_v2"]["double_friction"]
    assert stress["costs"]["spread_rate"] == .0004 and stress["costs"]["slippage_rate"] == .0006
    assert stress["arms"]["smc"]["all"]["net"] < result["seyir_v2"]["arms"]["smc"]["all"]["net"]
    assert list(stress["arms"]) == list(result["seyir_v2"]["arms"])
    journal.record_outcome.assert_not_called()
    with pytest.raises(ValueError):
        sb.run_seven_strategy_backtest(BTC, compare_seyir=True, persist_outcomes=True)


def test_300_markets_keep_shadow_coverage_and_bound_pair_work(monkeypatch):
    import threading
    from atlas_runtime import AtlasRuntime
    monkeypatch.setattr(Config, "SEYIR_V2_SHADOW", True)
    monkeypatch.setattr(time, "time", lambda: NOW/1000)
    runtime = object.__new__(AtlasRuntime)
    runtime._h4_close_cache = {}
    runtime._h4_close_lock = threading.Lock()
    bars = market()["4h"]
    for i, b in enumerate(bars):
        b.close += .1*(i % 3)
    names = [f"TEST{i}/USDT:USDT" for i in range(300)]
    for name in names:
        runtime._remember_h4(name, bars, NOW)
    assert len(runtime._h4_close_cache) == 80
    assert not runtime.market_correlations(shadow_symbols=names)
    result = runtime.market_correlations(shadow_symbols={names[0], names[-1]})
    assert len(result) == 1 and next(iter(result.values())) > .99


@pytest.mark.parametrize("side", v.SIDES)
def test_verified_intrabar_review_precedes_next_bar_stop(side):
    from strategy_backtest import simulate_candidate
    from tests.test_strategy_backtest import candidate
    sign = 1 if side == "LONG" else -1
    c = dict(candidate(side, "LIMIT"), seyir_v2=dict(v.review(market(side), plan(side)), pivot=100-.5*sign))
    fill = Candle(NOW,100+sign,101.5,98.5,100-sign,1)
    following = Candle(NOW+FIVE,100-sign,102.2,97.8,100,1)
    def replay(shadow):
        return simulate_candidate(c, [fill,following], execution_timeframe="5m", verified_limit=True,
                                  max_bars=None, shadow_exit=shadow)
    assert replay(False)["exit_reason"] == "STOP"
    outcome = replay(True)
    assert outcome["exit_reason"] == "SHADOW_EXIT" and outcome["closed_at_ms"] == NOW+FIVE
    assert outcome["gross_r"] == -.5 and outcome["net_r"] < -.5
    # Reject ambiguous entry/exit order even when a close would trigger review.
    fill.low, fill.high = 97, 103
    assert replay(True) is None
