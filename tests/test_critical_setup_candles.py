"""A damaged live candle response must not reach setup selection."""
import threading
from unittest.mock import Mock

import pytest

import atlas_runtime as runtime_mod
import data_engine
from config import Config
from telegram_command_service import TelegramCommandService
from tests.test_runtime_pool_integration import engine_shaped_result, make_runtime

SYMBOL = "BTC/USDT:USDT"
NOW = 1_800_000_000_000
WIDTHS = {"4h": 14_400_000, "15m": 900_000}


def series(tf, indices, *, limit=None):
    width = WIDTHS[tf]
    close = NOW // width * width
    raw = [[close - i * width, 50000, 50100, 49900, 50010, 10] for i in indices]
    exchange = Mock()
    exchange.parse_timeframe.return_value = width // 1000
    exchange.milliseconds.return_value = NOW
    exchange.fetch_ohlcv.return_value = raw
    return data_engine._fetch(SYMBOL, tf, limit or len(raw), provider=exchange)


@pytest.fixture
def runtime(monkeypatch):
    rt = make_runtime()
    rt._journal_lock = threading.Lock()
    rt._scanner_stats = {}
    rt._latest_analysis_by_symbol = {}
    rt._latest_analysis_at = {}
    rt.engine = Mock()
    result = engine_shaped_result(SYMBOL)
    result["strategy_lab"]["selected"] = None
    rt.engine.analyze.return_value = result
    for name in ("_inc", "_log", "_remember_h4", "_accumulate_strategy_telemetry",
                 "_register_result", "_prune_latest_analyses", "_set_status"):
        monkeypatch.setattr(rt, name, Mock())
    monkeypatch.setattr(rt, "_get_analysis_lock", lambda _: threading.Lock())
    monkeypatch.setattr(rt, "symbol_exists", lambda _: True)
    monkeypatch.setattr(runtime_mod.time, "time", lambda: NOW / 1000)
    for name in ("get_correlation_universe", "get_smt_universe"):
        monkeypatch.setattr(runtime_mod, name, lambda **_: {})
    monkeypatch.setattr(runtime_mod, "get_opportunity_pool", Mock())
    monkeypatch.setattr(Config, "SIGNAL_TRACKING_ENABLED", False)
    return rt


@pytest.mark.parametrize("tf,indices,reason", [
    ("15m", (3, 1), "GAPPED_OHLCV_HISTORY"),
    ("4h", (3, 1), "GAPPED_OHLCV_HISTORY"),
    ("15m", (3, 2), "LATEST_CLOSED_OHLCV_MISSING"),
    ("4h", (), "EMPTY_OHLCV_RESPONSE"),
])
def test_runtime_blocks_bad_snapshot_then_analyzes_recovered_snapshot(runtime, monkeypatch, tf, indices, reason):
    clean = {"symbol": SYMBOL, "15m": series("15m", (3, 2, 1)), "4h": series("4h", (3, 2, 1))}
    bad = {**clean, tf: series(tf, indices)}
    monkeypatch.setattr(runtime_mod, "get_market_data", Mock(side_effect=[bad, clean]))
    rejected = runtime.analyze_for_cycle(SYMBOL)
    assert rejected["ok"] is False
    assert rejected["candle_issues"] == {tf: reason}
    assert "cycle_result" not in rejected
    runtime.engine.analyze.assert_not_called()
    runtime.engine.trade_journal.invalidate_pending_signal_outcomes.assert_not_called()
    runtime._register_result.assert_not_called()
    recovered = runtime.analyze_for_cycle(SYMBOL)
    assert recovered["ok"] and recovered["cycle_result"]["setup"] is None
    assert runtime.engine.analyze.call_args.args[0][tf] == clean[tf]


def test_continuous_short_history_and_optional_feed_outage_do_not_trigger_new_gate(runtime, monkeypatch):
    market = {"symbol": SYMBOL, "15m": series("15m", (3, 2, 1, 0)), "4h": series("4h", (2, 1), limit=5),
              "liquidation_events": []}
    assert market["4h"].reason == "SHORT_OHLCV_HISTORY"
    monkeypatch.setattr(runtime_mod, "get_market_data", lambda *_, **__: market)
    assert runtime.analyze_for_cycle(SYMBOL)["ok"]
    runtime.engine.analyze.assert_called_once()


def test_manual_telegram_analysis_explains_critical_gap(runtime, monkeypatch):
    market = {"symbol": SYMBOL, "15m": series("15m", (3, 1)), "4h": series("4h", (2, 1))}
    monkeypatch.setattr(runtime_mod, "get_market_data", lambda *_, **__: market)
    import opportunity_pool
    monkeypatch.setattr(opportunity_pool, "get_opportunity_pool", Mock())
    bot = TelegramCommandService(runtime, "offline", "123")
    message = bot.handle_analyze_symbol("BTC")
    assert "Karar: BEKLE" in message
    assert "15m: Mum serisinde boşluk var" in message
    runtime.engine.analyze.assert_not_called()
