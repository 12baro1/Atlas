"""Permanent Atlas integration regressions from the #309 audit."""
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import atlas_tui
from atlas_runtime import AtlasRuntime
from config import Config
from market_plan_safety import MAX_MARKET_SIGNAL_AGE_MS, MAX_TICKER_AGE_MS
from strategies.smc.strategy import generate

T0 = 1_800_000_000_000
A, B, C = ("AAA/USDT:USDT", "BBB/USDT:USDT", "CCC/USDT:USDT")


@pytest.mark.parametrize("code", ["TP1_ALREADY_REACHED_NO_REMAINING_TARGET", "INVALID_STOP_DIRECTION"])
def test_limit_keeps_explicit_rejection_despite_old_target_payload(code):
    from tests.test_smc_protected_stop import bars, raw_native

    data = {"15m": bars(), "current_price": 101.5}
    raw = raw_native()
    raw["analysis"]["entry"].update(valid=False, entry_reason_code=code)
    raw["dynamic_tp"] = {"tp1": 112, "tp2": 120, "tp3": 130}
    assert generate(raw, data) is None
    assert raw["analysis"]["smc_mandatory_gate_reason"] == code
    raw["analysis"]["entry"]["entry_reason_code"] = "ENTRY_SCORE_BELOW_MINIMUM"
    assert generate(raw, data) is not None
    assert "smc_mandatory_gate_reason" not in raw["analysis"]


def outcome(symbol, timestamp, *, kind="MARKET", score=95):
    plan = {
        "direction": "LONG", "entry_type": kind, "strategy_id": "smc", "status": "SELECTED",
        "entry": 100, "stop_loss": 98, "tp1": 105, "tp2": 109, "tp3": 114, "strength": score,
        "estimated_net_rr": 2,
        "risk_validation": {"eligible": True},
        "risk_plan": {"final_geometry_reconciled": True, "risk_setup_valid": True},
    }
    return {"ok": True, "symbol": symbol, "snapshot_timestamp_ms": timestamp,
            "result": {"symbol": symbol, "strategy_lab": {"selected": plan},
                       "signal": {"signal": "LONG"}, "decision": {"action": "EXECUTE"}}}


class FakeExchange:
    def __init__(self, clock, *, low=99, delays=None):
        self.clock, self.low, self.delays = clock, low, delays or {}
        self.tickers = []
        self.history = []

    def fetch_ticker(self, symbol):
        self.tickers.append(symbol)
        self.clock[0] += self.delays.get(symbol, 0)
        return {"last": 100, "timestamp": self.clock[0]}

    def fetch_ohlcv(self, symbol, timeframe, *, since, limit):
        assert timeframe == "1m" and limit == 4
        self.history.append((symbol, since))
        return [[t, 100, 102, self.low, 100, 1] for t in range(since, self.clock[0] + 1, 60_000)]


def tui(monkeypatch, clock, results, *, low=99, delays=None):
    monkeypatch.setattr(time, "time", lambda: clock[0] / 1000)
    monkeypatch.setattr(Config, "SIGNAL_TRACKING_ENABLED", True)
    market = FakeExchange(clock, low=low, delays=delays)
    monkeypatch.setattr("data_engine.exchange", market)
    monkeypatch.setattr(atlas_tui, "_best_symbols", lambda **kwargs: list(results))
    runtime = AtlasRuntime.__new__(AtlasRuntime)
    runtime.engine = SimpleNamespace(clear_scanner=Mock(), _register_tracked_signal=Mock())
    runtime._journal_lock = threading.RLock()
    runtime._lock = threading.RLock()
    runtime._strategy_telemetry = {}
    runtime._log = Mock()

    def analyze(symbol, **kwargs):
        assert kwargs == {"force_refresh": True, "track_signal": False}
        result = results[symbol]
        return result() if callable(result) else result
    runtime.analyze_symbol = analyze
    return SimpleNamespace(runtime=runtime, call_from_thread=Mock(), _show=Mock()), market


def test_tui_rejects_market_aged_out_by_slow_scan_without_tracking(monkeypatch):
    clock = [T0]
    def slow():
        clock[0] += MAX_MARKET_SIGNAL_AGE_MS + 1000
        return {"ok": False, "error": "no setup"}
    app, market = tui(monkeypatch, clock, {A: outcome(A, T0), B: slow})
    reply = atlas_tui.AtlasTUIApp._find_best_trade(app)
    assert "MARKET_SIGNAL_EXPIRED" in reply and A not in reply
    assert not market.tickers
    app.runtime.engine._register_tracked_signal.assert_not_called()


def test_tui_accepts_same_fresh_market_and_uses_original_minute(monkeypatch):
    clock = [T0 + 65_000]
    original = outcome(A, T0 + 500)
    app, market = tui(monkeypatch, clock, {A: original})
    reply = atlas_tui.AtlasTUIApp._find_best_trade(app)
    assert A in reply and "MARKET" in reply
    assert market.tickers == [A]
    assert market.history == [(A, T0)]
    app.runtime.engine._register_tracked_signal.assert_called_once_with(A, original["result"])


@pytest.mark.parametrize(("timestamp", "low", "reason"), [
    (None, 99, "MARKET_SIGNAL_TIME_UNKNOWN"),
    (T0, 97.5, "MARKET_STOP_ALREADY_HIT"),
])
def test_tui_rejects_unverified_market_even_if_card_looks_good(monkeypatch, timestamp, low, reason):
    clock = [T0 + 10_000]
    app, market = tui(monkeypatch, clock, {A: outcome(A, timestamp)}, low=low)
    reply = atlas_tui.AtlasTUIApp._find_best_trade(app)
    assert reason in reply and A not in reply
    app.runtime.engine._register_tracked_signal.assert_not_called()
    assert bool(market.tickers) == (timestamp is not None)


def test_tui_picks_next_valid_limit_when_top_ranked_market_expires(monkeypatch):
    clock = [T0 + MAX_MARKET_SIGNAL_AGE_MS + 5000]
    limit = outcome(B, clock[0], kind="LIMIT", score=80)
    app, market = tui(monkeypatch, clock, {A: outcome(A, T0), B: limit})
    reply = atlas_tui.AtlasTUIApp._find_best_trade(app)
    assert B in reply and "LIMIT" in reply and A not in reply
    assert not market.tickers
    app.runtime.engine._register_tracked_signal.assert_called_once_with(B, limit["result"])


def test_slow_final_check_invalidates_previous_quote_in_same_result_batch(monkeypatch):
    clock = [T0 + 5_000]
    latest = outcome(B, T0, score=90)
    limit = outcome(C, T0, kind="LIMIT", score=80)
    app, market = tui(monkeypatch, clock,
                      {A: outcome(A, T0), B: latest, C: limit},
                      delays={B: MAX_TICKER_AGE_MS + 1})
    reply = atlas_tui.AtlasTUIApp._find_best_trade(app, result_limit=2)
    assert A not in reply and B in reply and C in reply
    assert market.tickers == [A, B]
    assert [call.args[0] for call in app.runtime.engine._register_tracked_signal.call_args_list] == [B, C]


def test_tracking_declines_market_that_expires_waiting_for_journal_lock(monkeypatch):
    clock = [T0]
    app, _ = tui(monkeypatch, clock, {A: outcome(A, T0)})
    class Delay:
        def __enter__(self):
            clock[0] += MAX_TICKER_AGE_MS + 1
        def __exit__(self, *_):
            return False
    app.runtime._journal_lock = Delay()
    reply = atlas_tui.AtlasTUIApp._find_best_trade(app)
    assert "MARKET_DISPLAY_VERIFICATION_EXPIRED" in reply and A not in reply
    app.runtime.engine._register_tracked_signal.assert_not_called()
