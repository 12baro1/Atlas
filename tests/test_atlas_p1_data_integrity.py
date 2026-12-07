"""Permanent Atlas integration regressions from the #309 audit."""
from collections import OrderedDict
from unittest.mock import Mock

import pytest
import requests

import data_engine as data
from opportunity_pool import OpportunityPool
from trade_journal import TradeJournal
from tests.test_portfolio_ranking_and_market_tracking import candidate, publish
from tests.test_scan_virtual_portfolio import observation
from tests.test_trade_journal import _analysis

BTC = "BTC/USDT:USDT"
ETH = "ETH/USDT:USDT"
T0 = 1_800_000_000_000
H = 3_600_000


def row(time):
    return [time, 100, 103, 98, 101, 0]


@pytest.fixture
def market(monkeypatch):
    clock = [T0 + 10_000]
    fake = Mock()
    fake.parse_timeframe.return_value = 3600
    fake.milliseconds.side_effect = lambda: clock[0]
    monkeypatch.setattr(data, "exchange", fake)
    monkeypatch.setattr(data.time, "time", lambda: clock[0] / 1000)
    monkeypatch.setattr(data.time, "monotonic", lambda: clock[0] / 1000)
    monkeypatch.setattr(data, "_feed_health", OrderedDict())
    monkeypatch.setattr(data, "_cache", OrderedDict())
    monkeypatch.setattr(data, "_smt_cache", {})
    return fake, clock


def test_empty_then_data_error_then_partial_then_complete_ohlcv(market, caplog):
    fake, _ = market
    response = requests.Response()
    response.status_code = 429
    fake.fetch_ohlcv.side_effect = [[], requests.HTTPError("opaque credentials redacted", response=response),
                                  [row(T0 - H)], [row(T0 - 2 * H), row(T0 - H)]]
    assert data.fetch_candles(BTC, "1h", 2) == []
    assert data.candle_feed_health(BTC)["OHLCV:1h:2"]["consecutive_failures"] == 1
    with pytest.raises(requests.HTTPError):
        data.fetch_candles(BTC, "1h", 2)
    assert data.candle_feed_health(BTC)["OHLCV:1h:2"]["reason"] == "FETCH_ERROR:HTTP_429"
    assert len(data.fetch_candles(BTC, "1h", 2)) == 1
    health = data.candle_feed_health(BTC)["OHLCV:1h:2"]
    assert health["consecutive_failures"] == 3 and health["reason"] == "SHORT_OHLCV_HISTORY"
    assert health["source"] == "GATEIO_PUBLIC_REST" and not data._cache
    candles = data.fetch_candles(BTC, "1h", 2)
    assert len(candles) == 2 and data.fetch_candles(BTC, "1h", 2) is candles
    assert data.candle_feed_health(BTC)["OHLCV:1h:2"]["consecutive_failures"] == 0
    assert fake.fetch_ohlcv.call_count == 4
    assert "consecutive_failures=3" in caplog.text and "opaque credentials" not in caplog.text


@pytest.mark.parametrize(("bad_rows", "expected"), [
    ([row(T0 - 3 * H), row(T0 - H)], "GAPPED_OHLCV_HISTORY"),
    ([row(T0 - 3 * H), row(T0 - 2 * H)], "LATEST_CLOSED_OHLCV_MISSING"),
    ([row(T0 - H), [T0, float("nan"), 101, 99, 100, 0]], "INVALID_OHLCV_ROWS"),
])
def test_incomplete_price_history_does_not_poison_the_cache(market, bad_rows, expected):
    fake, _ = market
    fake.fetch_ohlcv.side_effect = [bad_rows, [row(T0 - H), row(T0)]]
    assert data.fetch_candles(BTC, "1h", 2)
    assert data.candle_feed_health(BTC)["OHLCV:1h:2"]["reason"] == expected
    assert not data._cache
    recovered = data.fetch_candles(BTC, "1h", 2)
    assert len(recovered) == 1  # The ordinary open candle is excluded, not a failure.
    assert data.fetch_candles(BTC, "1h", 2) is recovered


def test_failed_forced_fetch_does_not_hide_behind_old_ohlcv_cache(market):
    fake, _ = market
    complete = [row(T0 - 2 * H), row(T0 - H)]
    fake.fetch_ohlcv.side_effect = [complete, [], complete]
    previous = data.fetch_candles(BTC, "1h", 2)
    assert data.fetch_candles(BTC, "1h", 2, force_refresh=True) == []
    assert data.fetch_candles(BTC, "1h", 2) is not previous
    assert fake.fetch_ohlcv.call_count == 3


def test_smt_failed_refresh_preserves_only_original_unexpired_same_period_fallback(market, monkeypatch):
    fake, clock = market
    monkeypatch.setattr(data, "_SMT_SYMBOLS", (BTC,))
    monkeypatch.setattr(data, "_SMT_TIMEFRAMES", ("1h",))
    monkeypatch.setattr(data, "TIMEFRAMES", {"1h": 2})
    complete = [row(T0 - 2 * H), row(T0 - H)]
    next_period = [row(T0 - H), row(T0)]
    fake.fetch_ohlcv.side_effect = [complete, [], [], [], next_period]
    cached = data.get_smt_universe()[BTC]["1h"]
    before = data._smt_cache[(BTC, "1h")]
    clock[0] += 1000
    assert data.get_smt_universe(force_refresh=True)[BTC]["1h"] is cached
    assert data.get_smt_universe()[BTC]["1h"] is cached
    health = data.candle_feed_health(BTC)["SMT:1h:2"]
    assert health["fallback"] == "FRESH_CACHE" and health["consecutive_failures"] == 2
    assert data._smt_cache[(BTC, "1h")] == before
    clock[0] = T0 + H
    assert data.get_smt_universe()[BTC]["1h"] == []
    assert data.candle_feed_health(BTC)["SMT:1h:2"]["fallback"] is None
    assert data.get_smt_universe()[BTC]["1h"][-1].time == T0
    assert data.candle_feed_health(BTC)["SMT:1h:2"]["consecutive_failures"] == 0


def test_same_id_refresh_replaces_present_and_missing_rank_metadata(tmp_path, monkeypatch):
    import time
    clock = [T0]
    monkeypatch.setattr(time, "time", lambda: clock[0] / 1000)
    with_pool = OpportunityPool(base_path=tmp_path, auto_persist=False)
    try:
        first = observation(stamp=clock[0])
        first["setup"].update(entry_distance_pct=.001, regime_fit=.9, regime="TREND", market_phase="Expansion")
        with_pool.publish_cycle(1, [first])
        initial = with_pool.get_best_setups()[0]
        clock[0] += 1000
        refresh = observation(stamp=clock[0])
        refresh["setup"].update(entry_distance_pct=.026, regime_fit=.2, regime="RANGE", market_phase="Ranging")
        with_pool.publish_cycle(2, [refresh])
        updated = with_pool.get_best_setups()[0]
        assert updated.setup_id == initial.setup_id and updated.created_at_ms == first["setup"]["created_at_ms"]
        assert (updated.entry_distance_pct, updated.regime_fit, updated.regime, updated.market_phase) == (
            .026, .2, "RANGE", "Ranging",
        )
        clock[0] += 1000
        with_pool.publish_cycle(3, [observation(stamp=clock[0])])
        current = with_pool.get_best_setups()[0]
        assert current.entry_distance_pct is None and current.regime_fit is None
        assert current.evidence_at_ms == clock[0]
        clock[0] += 1000
        no_evidence = observation(stamp=clock[0])
        no_evidence["setup"].update(evidence_at_ms=0, entry_distance_pct=0, regime_fit=1)
        with_pool.publish_cycle(4, [no_evidence])
        assert with_pool.get_best_setups() == []
        assert with_pool.get_stats()["needs_revalidation"] == 1
    finally:
        with_pool.stop()


def test_rank_has_no_bonus_for_missing_observation_timestamp(tmp_path):
    pool = OpportunityPool(base_path=tmp_path, auto_persist=False)
    try:
        unknown = candidate("UNKNOWN", rr=2.5, distance=0, fit=1)
        unknown.evidence_at_ms = 0
        valid = candidate("VALID", rr=2.6)
        publish(pool, unknown, valid)
        assert [x.symbol for x in pool.get_best_setups()] == [valid.symbol, unknown.symbol]
    finally:
        pool.stop()


@pytest.mark.parametrize("symbol_source", ["trade", "analysis", "explicit"])
def test_trade_snapshot_uses_resolved_symbol_not_last_record(tmp_path, symbol_source):
    journal = TradeJournal(db_path=tmp_path / "journal.sqlite")
    btc = journal.record_analysis(_analysis(81, 88), symbol=BTC, timestamp=T0)
    journal.record_analysis(_analysis(53, 63), symbol=ETH, timestamp=T0 + 60_000)
    kwargs = {
        "trade": {"trade": {"symbol": BTC, "direction": "LONG"}},
        "analysis": {"trade": {"direction": "LONG"}, "analysis": {"symbol": BTC}},
        "explicit": {"symbol": BTC, "trade": {"symbol": ETH, "direction": "LONG"},
                     "analysis": {"symbol": ETH}},
    }[symbol_source]
    tracked = journal.register_trade(**kwargs, timestamp=T0 + 120_000)
    assert tracked["symbol"] == BTC and tracked["analysis_snapshot_id"] == btc["id"]
    assert tracked["confidence"] == 81
    unknown = journal.register_trade({"direction": "SHORT"}, timestamp=T0 + 120_000)
    unrecorded = journal.register_trade({"symbol": "SOL/USDT:USDT"}, timestamp=T0 + 120_000)
    assert unknown["symbol"] == "UNKNOWN"
    assert unknown["analysis_snapshot_id"] is None and unrecorded["analysis_snapshot_id"] is None


def test_smt_reusing_ohlcv_cache_does_not_extend_origin_ttl(market, monkeypatch):
    fake, clock = market
    monkeypatch.setattr(data, "_SMT_SYMBOLS", (BTC,))
    monkeypatch.setattr(data, "_SMT_TIMEFRAMES", ("1h",))
    monkeypatch.setattr(data, "TIMEFRAMES", {"1h": 2})
    complete = [row(T0 - 2 * H), row(T0 - H)]
    fake.fetch_ohlcv.side_effect = [complete, []]
    candles = data.fetch_candles(BTC, "1h", 2)
    origin = data._cache[(BTC, "1h", 2)][1]
    clock[0] += 290_000
    assert data.get_smt_universe()[BTC]["1h"] is candles
    assert data._smt_cache[(BTC, "1h")][1] == origin
    clock[0] += 11_000
    assert data.get_smt_universe()[BTC]["1h"] == []
    assert fake.fetch_ohlcv.call_count == 2


def test_same_id_clears_old_composite_ranking_bonus(tmp_path):
    pool = OpportunityPool(base_path=tmp_path, auto_persist=False)
    try:
        first = candidate("FIRST", rr=2.5, distance=0, fit=1)
        second = candidate("SECOND", rr=2.6)
        publish(pool, first, second)
        assert pool.get_best_setups()[0].symbol == first.symbol
        assert not pool.add_candidate(candidate("FIRST", rr=2.5))
        assert pool.get_best_setups()[0].symbol == second.symbol
    finally:
        pool.stop()


def test_short_and_empty_killzone_responses_are_not_reused(market, monkeypatch):
    fake, _ = market
    monkeypatch.setattr(data, "_killzone_exchange", fake)
    monkeypatch.setattr(data, "_killzone_cache", OrderedDict())
    fake.parse_timeframe.return_value = 300
    full = [row(T0 - 300_000 * offset) for offset in range(96, 0, -1)]
    fake.fetch_ohlcv.side_effect = [[row(T0 - 300_000)], [], full]
    assert data.fetch_killzone_5m(BTC)
    assert not data._killzone_cache
    assert data.candle_feed_health(BTC)["OHLCV:5m:96"]["reason"] == "SHORT_OHLCV_HISTORY"
    assert data.fetch_killzone_5m(BTC) == []
    assert not data._killzone_cache
    healthy = data.fetch_killzone_5m(BTC)
    assert len(healthy) == 96 and data.fetch_killzone_5m(BTC) is healthy
    assert fake.fetch_ohlcv.call_count == 3
