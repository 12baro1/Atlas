"""Offline fixtures for the Gate SMC validation command."""
import pytest

from core.candle import Candle
from pusula import gate_smc as gate
from tests.test_profit_guard import bar, setup, NOW, FIVE, BTC
from timing import TF_PERIOD_MS


def test_gate_ranges_and_invalid_evidence():
    from copy import copy
    bars = [bar(i,100,101+i,99-i,100+i) for i in range(3)]
    lo, hi = NOW//1000, NOW//1000 + 900
    assert gate.checked(reversed(bars), "5m", lo, hi) == bars
    assert list(gate.aggregate(bars, 3)) == [Candle(NOW,100,103,97,102,3)]
    for broken in [bars[:2], bars[1:], bars[::2], bars+[bars[-1]]]:
        with pytest.raises(ValueError):
            gate.checked(broken, "5m", lo, hi)
    for key, value in [("time", NOW+1), ("volume", 0), ("close", float("nan")), ("high", 99)]:
        bad = copy(bars[0])
        setattr(bad, key, value)
        with pytest.raises(ValueError):
            gate.checked([bad]+bars[1:], "5m", lo, hi)


def test_gate_snapshot_excludes_open_candles_future_funding_and_peer_data():
    def dataset():
        frames = {tf: [Candle(NOW-width,99,102,98,100,5), Candle(NOW,100,999,97,500,1)]
                  for tf, width in TF_PERIOD_MS.items()}
        return dict(h=frames, times={tf:[NOW, NOW+w] for tf,w in TF_PERIOD_MS.items()},
                    rates=[(NOW,.0001),(NOW+1,.25)], tick=.01)
    snap = gate.snapshot({s:dataset() for s in ("ADA", *gate.PEERS)}, "ADA", NOW)
    assert snap["funding_rate"] == [.0001]
    assert snap["symbol"] == "ADA/USDT:USDT" and snap["current_price"] == 100
    assert all(len(snap[tf]) == 1 for tf in TF_PERIOD_MS)
    assert snap["smt_universe"][BTC]["4h"][-1].high == 102
    assert snap["correlation_universe"]["ETH"][-1].time < NOW
    assert snap["orderbook"] is None and not snap["open_interest"]
    with pytest.raises(ValueError):
        gate.snapshot({s:dataset() for s in ("ADA", *gate.PEERS)}, "ADA", NOW+1)


def test_report_does_not_combine_independent_slots_or_count_open_marks(monkeypatch):
    monkeypatch.setattr(gate, "START", NOW//1000)
    monkeypatch.setattr(gate, "END", NOW//1000+900)
    frames = {"15m":[Candle(NOW-3*FIVE,100,101,99,100,1)],
              "5m":[bar(0,100,101.7,99,101.6),bar(1,101.6,101.9,100.4,100.6)]}
    markets, winners = {}, []
    for symbol in ["XRP","ADA"]:
        markets[symbol] = dict(h=frames, rates=[], tick=.01, times={"15m":[NOW]}, mismatches={})
        c = setup()
        c["seyir_v2"]["symbol"] = symbol + "/USDT:USDT"
        winners.append((NOW//1000, symbol, c))
    result = gate.report(markets, 2, winners)
    assert result["decision_count"] == result["raw_selections"] == 2
    for portfolio in result["normal"]["portfolio"].values():
        assert portfolio["unlimited"]["peak_reserved"] == 2
        assert portfolio["limited"]["blocked"] == {"UNKNOWN": 1}
    baseline = result["normal"]["portfolio"]["smc"]["unlimited"]
    assert baseline["open_count"] == 2 and baseline["closed"]["n"] == 0
    assert baseline["net_if_closed"] > 0 and baseline["peak_filled"] == 2
    arms = result["normal"]["arms"]
    assert not arms["smc"]["all"]["n"] and len(arms["smc"]["open_marks"]) == 2
    trial = arms["pivot_protection_smc_slots"]
    assert trial["protected_stops"] == trial["sensitivity"]["symbols"] == 2
    assert trial["all"]["net"] > result["double_friction"]["arms"]["pivot_protection_smc_slots"]["all"]["net"]


def test_sources_are_public_futures_only():
    with pytest.raises(ValueError):
        list(gate.sources("../BTC"))
    for s in (*gate.PEERS, *gate.UNIVERSE):
        for name, url in gate.sources(s):
            assert "/" not in name
            assert url.startswith(("https://api.gateio.ws/api/v4/futures/usdt/",
                                   "https://download.gatedata.org/futures_usdt/"))


def test_worker_overrides_inherited_fees_and_friction(monkeypatch):
    import os
    import strategy_backtest as sb
    monkeypatch.setattr(gate.os, "environ", dict(os.environ, ATLAS_STOP_SPREAD_BUFFER_RATE=".07",
                                               ATLAS_STOP_SLIPPAGE_BUFFER_RATE=".08",
                                               ATLAS_MAKER_FEE_RATE=".02", ATLAS_TAKER_FEE_RATE=".05"))
    monkeypatch.setattr(gate.logging, "disable", lambda *_: None)
    monkeypatch.setattr(sb, "_disable_backtest_live_features", lambda: None)
    monkeypatch.setattr(sb, "AtlasEngine", lambda: tuple(float(os.environ["ATLAS_"+key]) for key in (
        "MAKER_FEE_RATE", "TAKER_FEE_RATE", "STOP_SPREAD_BUFFER_RATE", "STOP_SLIPPAGE_BUFFER_RATE")))
    assert gate.engine_for_worker() == (.0002, .00055, .0002, .0003)


def test_july_window_is_separate_and_keeps_warmup():
    period = gate.JULY
    assert period.end <= gate.original().warmup
    assert period.end-period.start == 42*86400
    assert period.funding_start <= period.warmup < period.start
    assert len([name for name, _ in gate.sources("ADA", period) if "candlesticks_5m" in name]) == 3
    data = gate.report({}, 0, [], period)
    assert data["end_exclusive_ms"] == period.end*1000
    assert data["start_ms"] == period.start*1000
