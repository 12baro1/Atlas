"""Chronology and accounting tests. All setups and bars are offline fixtures."""
import time

import pytest

from config import Config
from core.candle import Candle
from pusula.seyir_portfolio import _admit, _correlations, _marks, portfolio_report
from pusula.seyir_replay import Comparison
from tests.test_profit_guard import BTC, NOW, FIVE, COSTS, bar, market, setup
from tests.test_scan_virtual_portfolio import pool, observation, service

FOUR = 14400000


def intent(symbol, at=NOW, rr=3., side="LONG", duration=FIVE):
    return dict(symbol=symbol, signal=at, candidate=dict(setup(side), estimated_net_rr=rr),
                outcome={"closed_at_ms":at+duration} if duration else None,
                detail={}, mark=None)


def prices(symbols):
    # Non-constant, non-collinear lines over identical closed H4 periods.
    result = {}
    for i, symbol in enumerate(symbols, 2):
        bars = [Candle(NOW+(n-73)*FOUR,100,110,90,100+(n%i),1) for n in range(74)]
        result[symbol.split("/")[0]] = dict(h={"4h":bars}, times={"4h":[c.time+FOUR for c in bars]})
    return result


def test_pending_orders_use_capacity_before_any_future_fills():
    names = ["A","B","C","D"]
    data = prices(names)
    orders = [intent(s, rr=10-i, duration=0) for i,s in enumerate(names)]
    accepted, counts, peak = _admit(orders[::-1], data, 8, True)
    assert peak == 3 and counts == {"LIMIT": 1}
    assert [a["symbol"] for a in accepted] == names[:3]
    # Learning later that D would have won cannot change its priority.
    orders[-1]["outcome"] = dict(closed_at_ms=NOW+FIVE, net_r=100.)
    assert _admit(orders, data, 8, True)[1] == counts
    later = intent("D", NOW+8*3*FIVE)
    assert _admit([*orders, later], data, 8, True)[0][-1] == later


def test_use_only_closed_h4_data_and_direction_adjusted_correlation():
    data = prices(["A"])
    from copy import deepcopy
    data["B"] = deepcopy(data["A"])
    data["B"]["h"]["4h"][-1].close = 999
    assert _correlations(data, ("A","B"), NOW)[frozenset(("A","B"))] == 1.
    a, b = intent("A"), intent("B")
    assert _admit([a,b], data, 8, True)[1] == {"CORRELATED":1}
    assert not _admit([a,intent("B",side="SHORT")], data, 8, True)[1]
    data["B"] = dict(h={}, times={})
    assert _admit([a,b], data, 8, True)[1] == {"UNKNOWN":1}
    # A same-close release cannot retroactively admit the next plan.
    assert _admit([a,intent("B",NOW+FIVE)], data,8,True)[1] == {"UNKNOWN":1}
    assert not _admit([a,intent("B",NOW+3*FIVE)], data,8,True)[1]


def study(candles, funding=()):
    c = setup()
    c["seyir_v2"]["pivot"] = 97
    history = {"5m":candles,"15m":market()["15m"],"funding_records":funding}
    comp = Comparison(NOW, collect_portfolio=True, limit_expiry_bars=8, **COSTS)
    comp.observe(BTC,c,history,21)
    return portfolio_report(comp.attempts["exit_smc_slots"], {}, {"BTC":history}, comp.costs), comp


def test_full_stop_risks_one_including_entry_exit_and_friction():
    result, comp = study([bar(0,100,100.3,97,98)])
    assert comp.trades["exit_smc_slots"][0]["net_r"] < -1
    assert result["unlimited"] == result["limited"]
    arm = result["limited"]
    assert arm["closed"]["net"] == arm["net_if_closed"] == -1
    assert arm["drawdown_5m"] == 1 and arm["peak_filled"] == 1


def test_winning_trade_can_have_drawdown_before_the_final_close():
    result,_ = study([bar(0,100,100.3,98.1,98.3),bar(1,101,109,100.5,108)])
    arm = result["limited"]
    assert arm["closed"]["net"] > 0 and arm["closed"]["drawdown"] == 0
    assert arm["drawdown_5m"] > .8


def test_mark_includes_partial_target_and_funding_only_after_settlement():
    bars = [bar(0,100,101.6,99,101.4),bar(1,101.4,101.6,101,101.4),
            bar(2,101.4,101.6,101,101.4)]
    rates = [dict(timestamp=NOW+FIVE+1000,value=.001)]
    result,comp = study(bars,rates)
    arm = result["limited"]
    assert not arm["closed"]["n"] and arm["open_count"] == 1
    assert arm["net_if_closed"] > .4
    history = {"5m":bars,"funding_records":rates}
    costs = dict(maker_fee_rate=.0002,taker_fee_rate=.00055,spread_rate=.0002,slippage_rate=.0003)
    values = list(_marks(comp.attempts["exit_smc_slots"][0], history, costs))
    expected = (.2*1 + .8*1.4 - 100*.0002 - .2*101*.0002 - .8*101.4*.00105)/2
    assert values[0][1] == pytest.approx(expected)
    assert values[1][1] == pytest.approx(expected - .8*101.4*.001/2)
    assert values[2][1] == pytest.approx(values[1][1])


def test_waiting_orders_are_reserved_only_for_the_owning_chat(pool, monkeypatch):
    monkeypatch.setattr(time, "time", lambda: NOW/1000)
    monkeypatch.setattr(Config, "SEYIR_V2_SHADOW", True)
    chat = service()
    for name in ("A","B","C"):
        pool.tracking.follow_analysis(chat.chat_id, observation(name+"/USDT:USDT",stamp=NOW))
    assert not pool.tracking.shadow_positions(chat.chat_id)
    assert not pool.tracking.shadow_positions("other", include_pending=True)
    assert len(pool.tracking.shadow_positions(chat.chat_id, include_pending=True)) == 3
    from opportunity_pool import SetupCandidate
    item = SetupCandidate.from_dict(dict(observation(stamp=NOW)["setup"],seyir_v2=setup()["seyir_v2"]))
    assert "3" in chat._shadow_lines(pool,[item])[BTC]
    assert not pool.tracking.tracked("other")


def test_unpriced_open_risk_is_not_a_zero_return():
    item = intent(BTC, duration=0)
    item["detail"]["reason"] = "POSITION_OPEN_AT_DATA_CUTOFF"
    result = portfolio_report([item], {}, {}, dict(COSTS, limit_expiry_bars=8))
    for arm in result.values():
        assert arm["open_count"] == arm["unpriced"] == 1
        assert arm["net_if_closed"] is arm["drawdown_5m"] is arm["peak_filled"] is None
