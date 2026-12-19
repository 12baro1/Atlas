"""Deterministic checks of the frozen peer context and the independent entry replay."""
from copy import deepcopy
import time

import pytest

from config import Config
from core.candle import Candle
from pusula import gate_smc as gate
from pusula import seyir_v2 as v
from pusula.seyir_audit import panel
from tests.test_profit_guard import NOW, FIVE, bar, setup
from tests.test_seyir_v2 import market, plan
from tests.test_scan_virtual_portfolio import observation, pool, service

H4 = v.TF_PERIOD_MS["4h"]
ADA = "ADA/USDT:USDT"


def series(change):
    bars = [Candle(NOW+(i-7)*H4,100,110,90,100,1) for i in range(7)]
    bars[-1].close += change
    # The next bar is still open. Its close would reverse the signal.
    return bars + [Candle(NOW,100,200,20,50 if change > 0 else 150,1)]


def snapshot(btc, eth, side="LONG"):
    return dict(market(side), symbol=ADA, correlation_universe={"BTC":series(btc), "ETH":series(eth)})


@pytest.mark.parametrize("btc,eth,long,short", [
    (3,1,"ALIGNED","OPPOSED"), (-1,-2,"OPPOSED","ALIGNED"),
    (1,-1,"MIXED","MIXED"), (0,2,"MIXED","MIXED")])
def test_symmetry_and_no_change_to_smc_or_shadow_verdict(btc, eth, long, short):
    for side, expected in (("LONG",long), ("SHORT",short)):
        data = snapshot(btc, eth, side)
        note = v.review(data, plan(side))
        baseline = v.review(dict(data,correlation_universe={}), plan(side))
        assert v.market_state(note) == expected
        assert note["market_24h"]["btc"] == pytest.approx(btc/100)
        assert v.MARKET_LABELS[expected] in v.summary(note, ADA, side, NOW)
        assert not v.summary(note, ADA, side, NOW+3*FIVE)
        assert dict(note, market_24h={}) == baseline


def test_closed_h4_only_and_bad_peer_data_stays_unknown():
    data = snapshot(1,2)
    note = v.review(data, plan())
    assert v.market_context(data,"LONG",NOW+H4-1) == note["market_24h"]
    assert v.market_state(dict(note,at=NOW+H4)) == "UNKNOWN"
    assert v.market_state(dict(note,market_24h=dict(note["market_24h"],eth=float("nan")))) == "UNKNOWN"
    assert not v.market_context(dict(data, symbol="BTC/USDT:USDT"),"SHORT",NOW)
    for field,value in (("time",NOW),("volume",0),("close",float("inf")),("low",110)):
        broken = deepcopy(data)
        setattr(broken["correlation_universe"]["ETH"][2], field, value)
        other = v.review(broken, plan())
        assert v.market_state(other) == "UNKNOWN"
        assert other["verdict"] == note["verdict"]
    assert not v.market_context(dict(data,correlation_universe={}), "LONG", NOW)


def test_rejected_plan_cannot_lock_out_a_later_signal(monkeypatch):
    monkeypatch.setattr(gate, "START", NOW//1000)
    monkeypatch.setattr(gate, "END", NOW//1000+1800)
    frames = {"15m":[Candle(NOW+i*3*FIVE,100,101,99,100,1) for i in (-1,0)],
              "5m":[bar(i,100,100.3,99.8,100) for i in range(4)] + [bar(4,100,101,96,98)]}
    markets = {"ADA":dict(h=frames,rates=[],tick=.01,times={"15m":[NOW,NOW+3*FIVE]},mismatches={})}
    first = dict(setup(),seyir_v2=v.review(snapshot(-1,-1),plan()))
    # New H4 data cannot appear 15m later. An opposite-side plan can qualify.
    second = dict(setup("SHORT"),seyir_v2=dict(v.review(snapshot(-1,-1,"SHORT"),plan("SHORT")), at=NOW+3*FIVE))
    rows = [(NOW//1000,"ADA",first), (NOW//1000+900,"ADA",second)]
    result = gate.report(markets, 2, rows)
    for mode in ("normal","double_friction"):
        base = result[mode]
        trial = base["market_filter"]
        assert trial["complete"] and trial["raw_states"] == {"OPPOSED":1,"ALIGNED":1}
        assert base["arms"]["smc"]["trades"][0]["direction"] == "LONG"
        assert base["baseline_groups"]["smc"][0]["market"] == "OPPOSED"
        assert trial["portfolio"]["smc"]["limited"]["accepted"] == 1
        arm = trial["arms"]["smc"]
        assert (arm["trades"] + arm["open_marks"])[0]["signal_time_ms"] == NOW+3*FIVE
    first["seyir_v2"].pop("market_24h")
    trial = gate.compare(markets, rows[:1], 1)["market_filter"]
    assert trial["raw_states"] == {"UNKNOWN":1} and not trial["complete"]
    assert not trial["portfolio"]["smc"]["limited"]["accepted"]


def test_learning_panel_excludes_unknown_history_from_both_sets():
    note = v.review(snapshot(-1,-1),plan())
    p = dict(strategy_id="smc", direction="LONG", status="SL", opened_at=NOW,
             entry_reached_at=NOW+1, resolved_at=NOW+FIVE, execution_cost_rr=.1,
             realized_r=-1.1, gross_realized_r=-1, seyir_v2=note)
    legacy = dict(p,seyir_v2=dict(note,market_24h=None))
    text = "\n".join(panel([(ADA,1,"CLOSED",p),(ADA,2,"CLOSED",legacy)]))
    assert "veri 1/2" in text and "LONG · ters 1 işlem -1.10R" in text
    assert "diğer" not in text


def test_fixed_windows_and_contract_archives():
    assert gate.APRIL.end < gate.JUNE.warmup and gate.JUNE.end <= gate.JULY.start
    for study in (gate.APRIL,gate.JUNE):
        assert study.funding_start <= study.warmup
        files = {name for name,_ in gate.sources("ADA",study) if name.endswith(".csv.gz")}
        assert files == {f"{kind}-ADA_USDT-{month}.csv.gz" for month in study.months
                         for kind in ("candlesticks_5m","funding_applies")}
        assert not any("funding_applies" in name for name,_ in gate.sources("BTC",study))


def test_closed_change_separates_the_veto_from_new_and_displaced_fills():
    from pusula.seyir_replay import entry_changes

    def fill(i, state, net):
        return dict(symbol=ADA, direction="SHORT", signal_time_ms=NOW+i*3*FIVE,
                    fill_time_ms=NOW+i*3*FIVE, closed_at_ms=NOW+(3*i+1)*FIVE,
                    entry_type="LIMIT", entry=100, stop_loss=102, market=state, net_r=net)

    same = fill(0,"MIXED",.2)
    baseline = [same, fill(1,"OPPOSED",-1), fill(4,"ALIGNED",1.5)]
    trial = [same, fill(2,"ALIGNED",-1.1)]
    result = entry_changes(baseline, trial)
    assert result["common"] == 1 and result["unknown"]["n"] == 0
    assert result["opposed"]["net"] == -1
    assert result["displaced"]["net"] == 1.5
    assert result["added"]["net"] == -1.1
    assert result["closed_delta"] == -1.6
    with pytest.raises(ValueError):
        entry_changes(baseline+[same], trial)


def test_pool_freezes_peer_context_for_the_owning_chat(pool, monkeypatch):
    monkeypatch.setattr(time, "time", lambda: NOW/1000)
    monkeypatch.setattr(Config, "SEYIR_V2_SHADOW", True)
    chat, other = service(), service("-1000")
    row = observation(ADA, stamp=NOW)
    original = v.review(snapshot(-1,-1), plan())
    row["setup"].update(strategy_id="smc", seyir_v2=original)
    pool.tracking.follow_analysis(chat.chat_id, row)
    row["setup"]["seyir_v2"] = v.review(snapshot(1,1), plan())
    pool.tracking.follow_analysis(other.chat_id, row)
    first = pool.tracking.tracked(chat.chat_id)[0]
    second = pool.tracking.tracked(other.chat_id)[0]
    assert first[2] == second[2] == "WAITING"
    assert v.market_state(first[3]["seyir_v2"]) == "OPPOSED"
    assert v.market_state(second[3]["seyir_v2"]) == "ALIGNED"
    assert first[3]["entry"] == second[3]["entry"]
    assert first[3]["stop_loss"] == second[3]["stop_loss"]
