import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import data_engine
import pytest


class FakeExchange:
    def __init__(self, rows, now_ms):
        self.rows = rows
        self.now_ms = now_ms

    def fetch_ohlcv(self, symbol, timeframe, limit):
        return self.rows

    def parse_timeframe(self, timeframe):
        return {"15m": 900, "1h": 3600, "4h": 14400}[timeframe]

    def milliseconds(self):
        return self.now_ms


def test_fetch_discards_current_incomplete_candle(monkeypatch):
    now = 10_000_000
    rows = [
        [now - 1_800_000, 100, 103, 99, 102, 10],
        [now, 102, 105, 101, 104, 12],
    ]
    monkeypatch.setattr(data_engine, "exchange", FakeExchange(rows, now))
    candles = data_engine._fetch("BTC/USDT:USDT", "15m", 100)
    assert [c.time for c in candles] == [now - 1_800_000]


def test_unverifiable_close_returns_no_candles(monkeypatch):
    exchange = FakeExchange([[10_000, 100, 104, 98, 102, 1]], 0)
    monkeypatch.setattr(data_engine, "exchange", exchange)
    assert data_engine._fetch("BTC/USDT:USDT", "15m", 100) == []
    exchange.now_ms = 10_000_000
    assert data_engine._fetch("BTC/USDT:USDT", "unknown", 100) == []


def test_fetch_discards_invalid_duplicate_and_out_of_order_rows(monkeypatch):
    now = 10_000_000
    rows = [
        [now - 3_600_000, 100, 103, 99, 102, 10],
        [now - 3_600_000, 102, 105, 101, 104, 12],
        [now - 7_200_000, 102, 105, 101, 104, 12],
        [now - 1_800_000, 100, float("nan"), 99, 102, 10],
        [now - 1_800_000, 100, 103, 99, 102, 10],
    ]
    monkeypatch.setattr(data_engine, "exchange", FakeExchange(rows, now))
    candles = data_engine._fetch("BTC/USDT:USDT", "15m", 100)
    assert len(candles) == 2
    assert candles[0].time < candles[1].time


def test_fetch_keeps_valid_closed_candle_with_zero_volume(monkeypatch):
    now = 10_000_000
    rows = [[now - 1_800_000, 100, 103, 99, 102, 0]]
    monkeypatch.setattr(data_engine, "exchange", FakeExchange(rows, now))
    candles = data_engine._fetch("BTC/USDT:USDT", "15m", 100)
    assert len(candles) == 1
    assert candles[0].volume == 0


def test_get_market_data_tracks_per_feed_provenance_and_snapshot_timestamps(monkeypatch):
    from core.candle import Candle
    from strategies.orderflow.gateio_public_stream import GatePublicStream

    now = 1_700_000_000_000

    class FakeExchange:
        def contract_size(self, _symbol):
            return 1.0

        def market(self, _symbol):
            return {
                "precision": {"price": "0.000001"},
                "info": {
                    "order_price_round": "0.000001",
                    "maker_fee_rate": "0.00013",
                    "taker_fee_rate": "0.00072",
                },
            }

        def milliseconds(self):
            return now

        def fetch_order_book(self, _symbol, limit=50):
            return {"bids": [[99, 2]], "asks": [[101, 2]], "timestamp": now - 1_000}

        def fetch_trades(self, _symbol, limit=200):
            return [
                {"timestamp": now - 1_000, "price": 100.0, "amount": 1.0, "side": "buy"}
                for _ in range(20)
            ]

        def fetch_open_interest_history(self, *_args, **_kwargs):
            return []

        def fetch_open_interest(self, _symbol):
            return {"openInterestValue": 1234.0, "timestamp": now - 2_000}

        def fetch_funding_rate_history(self, _symbol, limit=100):
            return [{"timestamp": now - 3_000, "fundingRate": 0.0001}]

        def fetch_ticker(self, _symbol):
            return {"last": 100.0, "timestamp": now}

    class FakeStream:
        def set_contract_size(self, _size):
            return None

        def start(self):
            return True

        def snapshot(self, _now, wait_ms=None):
            # A connected socket with no topic data must not be reported as a
            # live order book/trade/liquidation feed.
            return {
                "connected": True,
                "source": "GATEIO_FUTURES_PUBLIC_WEBSOCKET",
                "orderbook": None,
                "recent_trades": [],
                "trade_flow_history": [],
                "liquidation_events": [],
            }

    monkeypatch.setenv("ATLAS_MICROSTRUCTURE_ARCHIVE_ENABLED", "0")
    monkeypatch.setattr(data_engine, "exchange", FakeExchange())
    monkeypatch.setattr(data_engine, "fetch_candles", lambda *_args, **_kwargs: [
        Candle(time=now - 3_600_000, open=100, high=102, low=98, close=101, volume=10)
    ])
    monkeypatch.setattr(data_engine, "configured_sector_peers", lambda _symbol: [])
    stream_requests = []
    monkeypatch.setattr(
        GatePublicStream, "for_symbol",
        classmethod(lambda cls, _symbol: stream_requests.append(_symbol) or FakeStream()),
    )

    data = data_engine.get_market_data(
        "BTC/USDT:USDT", force_refresh=True, use_websocket=False
    )
    assert stream_requests == []

    assert data["tick_size"] == 0.000001
    assert data["maker_fee_rate"] == 0.00013
    assert data["taker_fee_rate"] == 0.00072
    assert data["fee_rate_source"] == "GATEIO_CONTRACT_METADATA"
    assert data["price_precision_source"] == "GATEIO_ORDER_PRICE_ROUND"
    assert data["data_provenance"]["orderbook"] == "GATEIO_REST"
    assert data["data_provenance"]["recent_trades"] == "GATEIO_REST"
    assert data["data_provenance"]["open_interest"] == "GATEIO_REST_SNAPSHOT"
    assert data["open_interest_timestamps_ms"] == [now - 2_000]
    assert data["funding_rate_timestamps_ms"] == [now - 3_000]
    assert data["shared_market_evidence"]["sources"]["orderbook"]["state"] == "FRESH"
    assert data["shared_market_evidence"]["sources"]["trades"]["state"] == "FRESH"
    assert data["shared_market_evidence"]["open_interest"]["count"] == 1
    assert "change_pct" not in data["shared_market_evidence"]["open_interest"]
    assert data["shared_market_evidence"]["funding"]["state"] == "FRESH"
    assert data["microstructure_source"] == "REST_FALLBACK"


def test_bounded_candle_cache_preserves_recent_series_and_bypasses_15m(monkeypatch):
    import data_engine as provider
    monkeypatch.setattr(provider, "MAX_CANDLE_CACHE_ENTRIES", 2)
    monkeypatch.setattr(provider, "_fetch", lambda *args: [object()])
    provider.invalidate_all()
    try:
        a = provider.fetch_candles("A", "1h", 1)
        b = provider.fetch_candles("B", "4h", 1)
        assert provider.fetch_candles("A", "1h", 1) is a
        provider.fetch_candles("C", "1w", 1)
        assert provider.fetch_candles("B", "4h", 1) is not b
        assert provider.fetch_candles("D", "15m", 1) is not provider.fetch_candles("D", "15m", 1)
        assert len(provider._cache) == 2
        assert all(key[1] != "15m" for key in provider._cache)
    finally:
        provider.invalidate_all()


@pytest.mark.parametrize("use_websocket", [False, True])
def test_slow_history_does_not_make_fresh_rest_orderflow_stale(monkeypatch, use_websocket):
    from core.candle import Candle
    from strategies.orderflow.gateio_public_stream import GatePublicStream

    clock = [1_700_000_000_000]
    calls = []

    class Exchange:
        def contract_size(self, _symbol):
            return 1

        def milliseconds(self):
            return clock[0]

        def fetch_order_book(self, _symbol, limit):
            calls.append("book")
            return {"bids": [[99, 2]], "asks": [[101, 2]], "timestamp": clock[0]}

        def fetch_trades(self, _symbol, limit):
            calls.append("trades")
            return [{"timestamp": clock[0], "price": 100, "amount": 1, "side": "buy"}]

        def fetch_funding_rate_history(self, _symbol, limit):
            clock[0] += 20_000
            calls.append("funding")
            return []

    class StalledStream:
        def set_contract_size(self, _size):
            pass

        def start(self):
            pass

        def set_orderbook_snapshot(self, _book):
            pass

        def snapshot(self, now, wait_ms=None):
            return {
                "orderbook": {"bids": [[88, 2]], "asks": [[89, 2]]},
                "orderbook_timestamp_ms": now-20_000,
                "recent_trades": [{"timestamp": now-40_000, "price": 88, "amount": 1, "side": "sell"}],
                "recent_trades_timestamp_ms": now-40_000,
            }

    def candles(_symbol, timeframe, _limit, **_options):
        clock[0] += 8_000
        calls.append(timeframe)
        return [Candle(time=clock[0]-3_600_000, open=100, high=102, low=98, close=101, volume=10)]

    monkeypatch.setenv("ATLAS_MICROSTRUCTURE_ARCHIVE_ENABLED", "0")
    monkeypatch.setattr(data_engine, "exchange", Exchange())
    monkeypatch.setattr(data_engine, "fetch_candles", candles)
    monkeypatch.setattr(data_engine, "configured_sector_peers", lambda _symbol: [])
    monkeypatch.setattr(GatePublicStream, "for_symbol", classmethod(lambda *_: StalledStream()))
    data = data_engine.get_market_data("BTC/USDT:USDT", use_websocket=use_websocket)
    assert calls == [*data_engine.TIMEFRAMES, "funding", "book", "trades"]
    sources = data["shared_market_evidence"]["sources"]
    assert sources["orderbook"]["state"] == sources["trades"]["state"] == "FRESH"
    assert data["data_provenance"]["orderbook"] == data["data_provenance"]["recent_trades"] == "GATEIO_REST"
