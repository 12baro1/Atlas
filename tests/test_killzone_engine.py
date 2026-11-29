from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from config import Config
from core.candle import Candle
from killzone_engine import BAR_MS, KillZoneEngine, _liquidity_state, _session_metrics
from session_filter import SessionFilter
from strategies.smc.killzone_models import _model_matches
from strategy_lab import SevenStrategyLab

NY = ZoneInfo("America/New_York")


def ms(text, tz=NY):
    return int(datetime.fromisoformat(text).replace(tzinfo=tz).timestamp() * 1000)


def candle(stamp, o=100, h=102, low=98, c=100):
    return Candle(time=stamp, open=o, high=h, low=low, close=c, volume=10)


@pytest.fixture(autouse=True)
def enable(monkeypatch):
    monkeypatch.setattr(Config, "KILLZONE_ENABLED", True)
    monkeypatch.setattr(Config, "KILLZONE_WINDOWS", "")
    monkeypatch.setattr(Config, "KILLZONE_SILVER_WINDOWS", "")


@pytest.mark.parametrize("utc,active", [
    ("2026-01-10T07:00", "LONDON"), ("2026-07-11T06:00", "LONDON"),
    ("2026-07-11T09:00", "OFF_SESSION"), ("2026-07-12T03:59", "ASIA"),
    ("2026-07-12T04:00", "OFF_SESSION"),
])
def test_dst_weekend_and_midnight(utc, active):
    stamp = ms(utc, timezone.utc)
    engine = KillZoneEngine()
    state = engine.detect(stamp)
    assert state["zone"] == active
    assert SessionFilter(engine).check(stamp, context=state)["active"] is (active != "OFF_SESSION")


def test_calendar_custom_configuration_and_invalid_config(monkeypatch):
    monkeypatch.setattr(Config, "KILLZONE_WINDOWS", "CUSTOM=06:15-07:00")
    stamp = ms("2026-11-13T06:20")
    assert KillZoneEngine().detect(stamp)["zone"] == "CUSTOM"
    monkeypatch.setattr(Config, "KILLZONE_WINDOWS", "CUSTOM=06:10-07:00")
    assert KillZoneEngine().detect(stamp)["enabled"] is False


def test_completed_levels_survive_replay_and_london_leaves_asia_untouched_for_ny():
    start, end = ms("2026-11-27T20:00"), ms("2026-11-28T07:45")
    bars = [candle(t) for t in range(start, end, BAR_MS)]
    for bar in bars:
        if bar.time >= ms("2026-11-28T00:00"):
            bar.high, bar.low = 101, 99
    bars[-2].low = 97
    london_end = ms("2026-11-28T05:00")
    engine = KillZoneEngine()
    london = engine.detect(london_end, symbol="BTC", candles=bars)
    asia_low = next(row for row in london["levels"] if row["source"] == "ASIA" and row["side"] == "LOW")
    assert asia_low["state"] == "UNTOUCHED"
    ny = engine.detect(end, symbol="BTC", candles=[*bars, candle(end, h=999)])
    swept = next(row for row in ny["levels"] if row["level_id"] == asia_low["level_id"])
    assert ny["zone"] == "NY_AM"
    assert swept["state"] == "SWEPT"
    assert swept["wick"] == 97
    current = next(row for row in ny["sessions"] if row["active"])
    assert current["provisional"] and current["high"] == 101
    assert current["bars"] == 3
    assert ny == KillZoneEngine().detect(end, symbol="BTC", candles=bars)
    before = _session_metrics.cache_info().hits
    KillZoneEngine().detect(end, symbol="BTC", candles=bars)
    assert _session_metrics.cache_info().hits > before


def test_missing_candle_does_not_seal_a_session_and_invalidates_followup():
    start, end = ms("2026-11-27T20:00"), ms("2026-11-28T02:15")
    bars = [candle(t) for t in range(start, end, BAR_MS)]
    engine = KillZoneEngine()
    incomplete = engine.detect(end, symbol="BTC", candles=bars[1:])
    asia = [row for row in incomplete["sessions"] if row["name"] == "ASIA"][-1]
    assert not asia["completed"] and asia["coverage"] == 15 / 16
    assert not asia["liquidity"]
    gap_after_session = engine.detect(end, symbol="BTC", candles=bars[:17] + bars[18:])
    assert {row["state"] for row in gap_after_session["levels"] if row["source"] == "ASIA"} == {"INVALIDATED"}


@pytest.mark.parametrize("closes,state", [
    ([101], "SWEPT"), ([97, 97], "BREAKOUT"), ([97, 101], "FAILED_BREAKOUT"),
    ([97, 101, 101], "RECLAIMED"),
])
def test_liquidity_crossing_has_distinct_states(closes, state):
    rows = [(n * BAR_MS, 100, 102, 96, close, 1) for n, close in enumerate(closes)]
    assert _liquidity_state(98, "LOW", rows, 0, True)[0] == state


def smc_snapshot():
    stamp = ms("2026-11-28T07:30")
    bars = [candle(stamp - 20 * BAR_MS + i * BAR_MS, h=100.3, low=99.7) for i in range(20)]
    bars[-2] = candle(bars[-2].time, h=101, low=97, c=100.8)
    bars[-1] = candle(bars[-1].time, o=100.8, h=103.5, low=100.5, c=103)
    swept = {"state": "SWEPT", "event_ms": stamp - BAR_MS, "side": "LOW", "price": 98,
             "wick": 97, "source": "ASIA", "event_id": "sweep", "level_id": "asia-low"}
    targets = [{"state": "UNTOUCHED", "side": "HIGH", "price": target, "source": "PREVIOUS_DAY"}
               for target in (113, 121, 128)]
    context = {"enabled": True, "active": True, "zone": "NY_AM", "as_of_ms": stamp,
               "session_start_ms": stamp - 2 * BAR_MS, "levels": [swept, *targets]}
    data = {"symbol": "BTC/USDT:USDT", "15m": bars, "current_price": 103, "tick_size": 0.1}
    five = [candle(stamp - 60 * 300_000 + i * 300_000, h=100.3, low=99.7) for i in range(60)]
    for i, (o, h, low, c) in enumerate([(100,100.3,99.7,100), (100,100.1,97,98), (98,101,97.9,100.8), (100.8,101.3,100.5,101.1), (101.1,102.4,101,102), (102,103.5,101.9,103)]):
        five[54+i] = candle(five[54+i].time, o=o, h=h, low=low, c=c)
    data["5m"] = five
    smc = {"analysis": {
        "killzone": context,
        "smc_h4_structure": [{"choch": True, "direction": "BULLISH", "age_bars": 1}],
        "smc_15m_structure": [{"choch": True, "direction": "BULLISH", "break_index": 19}],
        "smc_fvg": [{"type": "BULLISH", "from": 100.1, "to": 100.5, "filled": False,
                     "index": 19, "event_id": "fvg"}],
    }}
    return data, smc


def test_killzone_candidate_reaches_common_filter_with_5m():
    data, smc = smc_snapshot()
    report = SevenStrategyLab().analyze(data, smc_result=smc)
    assert report["diagnostics"]["strategy_count"] == 5
    assert report["diagnostics"]["specialist_count"] == 2
    selected = report["selected"]
    assert selected["strategy_id"] == "smc"
    assert selected["model_id"] in {"SESSION_REVERSAL", "AMD"}
    assert selected["stop_loss"] < 97
    assert selected["tp1"] == 113
    assert selected["supporting_event_ids"][0] == "sweep"
    assert selected["killzone"]["entry_timeframe"] == "5m"
    assert len([row for row in report["diagnostics"]["killzone_models"] if row["selected"]]) == 1
    smc_row = next(row for row in report["diagnostics"]["strategies"] if row["strategy_id"] == "smc")
    assert smc_row["status"] == "SELECTED"

    smc["analysis"]["smc_h4_structure"] = []
    independent = SevenStrategyLab().analyze(data, smc_result=smc)
    assert independent["selected"]["model_id"]
    data.pop("5m")
    blocked = SevenStrategyLab().analyze(data, smc_result=smc)
    assert blocked["selected"] is None
    assert any(row["reason"] == "KILLZONE_5M_UNAVAILABLE_OR_STALE"
               for row in blocked["diagnostics"]["killzone_models"])


def test_five_minute_data_rejects_stale_and_future_bars():
    from strategies.smc.killzone_models import _five_minute_bars
    data, smc = smc_snapshot()
    stamp = smc["analysis"]["killzone"]["as_of_ms"]
    bars = data.pop("5m")
    assert _five_minute_bars(data, stamp) == []
    data["5m"] = bars + [candle(stamp)]
    assert _five_minute_bars(data, stamp)[-1].time == stamp - 300_000
    data["5m"] = bars[:-1]
    assert _five_minute_bars(data, stamp) == []
    data["5m"] = bars[:20] + bars[21:]
    assert _five_minute_bars(data, stamp) == []


def test_native_smc_remains_available_inside_outside_and_with_flag_disabled(monkeypatch):
    data, smc = smc_snapshot()
    smc.update(risk={"entry": 100.3, "stop_loss": 96.5, "atr": 1, "tp1": 113, "tp2": 121, "tp3": 128},
               signal={"signal": "LONG", "confidence": 90})
    smc["analysis"]["entry"] = {"entry_type": "LIMIT", "direction": "LONG", "entry": 100.3,
                                "stop_source": "sweep_wick_invalidation", "stop_loss": 96.5, "stop_buffer": 0.5}
    inside = SevenStrategyLab().analyze(data, smc_result=smc)
    assert inside["selected"]["strategy_id"] == "smc"
    assert not inside["selected"].get("model_id")
    assert inside["diagnostics"]["killzone_models"]
    smc["analysis"]["killzone"]["active"] = False
    outside = SevenStrategyLab().analyze(data, smc_result=smc)
    assert outside["selected"]["entry"] == inside["selected"]["entry"]
    assert not outside["diagnostics"]["killzone_models"]
    monkeypatch.setattr(Config, "KILLZONE_ENABLED", False)
    disabled = SevenStrategyLab().analyze(data, smc_result=smc)
    assert disabled["selected"]["entry"] == inside["selected"]["entry"]
    assert not disabled["diagnostics"]["killzone_models"]


def test_breakout_and_sweep_require_different_model_evidence():
    data, smc = smc_snapshot()
    bars = data["15m"]
    ctx = smc["analysis"]["killzone"]
    event = ctx["levels"][0]
    reversal = {item[0] for item in _model_matches(ctx, event, bars, 18, "LONG", 1, smc["analysis"])}
    breakout = {item[0] for item in _model_matches(ctx, dict(event, state="BREAKOUT"), bars, 18, "LONG", 1, smc["analysis"])}
    assert "SESSION_REVERSAL" in reversal and "SESSION_RANGE_BREAKOUT" not in reversal
    assert "SESSION_RANGE_BREAKOUT" in breakout and "SESSION_REVERSAL" not in breakout


def test_specialized_models_require_their_own_sequences():
    data, smc = smc_snapshot()
    analysis = smc["analysis"]
    ctx, bars = analysis["killzone"], data["15m"]
    event = ctx["levels"][0]
    analysis["smc_1h_structure"] = [{"bos": True, "direction": "BULLISH"}]
    confirmed = {item[0] for item in _model_matches(ctx, dict(event, price=100.6, state="BREAKOUT"),
                                                   bars, 18, "LONG", 1, analysis)}
    assert {"SESSION_CONTINUATION", "VOLATILITY_EXPANSION"} <= confirmed
    reversal = {item[0] for item in _model_matches(ctx, dict(event, state="RECLAIMED"),
                                                  bars, 18, "LONG", 1, analysis)}
    assert {"JUDAS_SWING", "AMD"} <= reversal
    slow = [*bars[:-2], candle(bars[-2].time, h=101, low=97, c=100.2),
            candle(bars[-1].time, h=101, low=99, c=100.4)]
    slow_reclaim = {item[0] for item in _model_matches(ctx, dict(event, state="RECLAIMED"),
                                                      slow, 18, "LONG", 1, analysis)}
    assert slow_reclaim == {"LIQUIDITY_SWEEP_RECLAIM"}

    ctx.update(silver="SB_TEST", silver_start_ms=bars[-1].time, silver_end_ms=bars[-1].time + BAR_MS)
    report = SevenStrategyLab().analyze(data, smc_result=smc)
    assert report["selected"]["model_id"] == "SILVER_BULLET"
    assert any(row["reason"] == "KILLZONE_DUPLICATE_OPPORTUNITY"
               for row in report["diagnostics"]["killzone_models"])


def test_telegram_calendar_and_symbol_without_following_a_trade():
    from unittest.mock import Mock
    from telegram_command_service import TelegramCommandService
    from telegram_commands import get_botfather_commands

    _, smc = smc_snapshot()
    runtime = Mock()
    runtime.analyze_symbol.return_value = {"ok": True, "result": {
        "symbol": "BTC/USDT:USDT", "analysis": smc["analysis"],
    }}
    service = TelegramCommandService(runtime, "offline", "123")
    assert "TSİ" in service.execute_command("/killzone")
    assert any(cmd["command"] == "killzone" for cmd in get_botfather_commands())
    assert "Seçilmiş Killzone giriş planı yok" in service.execute_command("/killzone BTC")
    runtime.analyze_symbol.assert_called_once_with("BTC", force_refresh=False, track_signal=False)


def test_killzone_pool_metadata_survives_sqlite_restart_without_migrating_old_plans(tmp_path, monkeypatch):
    from opportunity_pool import OpportunityPool, SetupCandidate
    from tests.test_scan_virtual_portfolio import observation

    row = observation()
    legacy = SetupCandidate.from_dict(dict(row["setup"]))
    assert legacy.model_id is None and legacy.killzone == {}
    row["setup"].update(model_id="SESSION_REVERSAL", killzone={"session": "NY_AM"})
    pool = OpportunityPool(base_path=tmp_path, auto_persist=False)
    pool.publish_cycle(1, [row])
    pool.stop()
    reopened = OpportunityPool(base_path=tmp_path, auto_persist=False)
    try:
        setup = reopened.get_best_setups()[0]
        assert setup.model_id == "SESSION_REVERSAL"
        assert setup.killzone["session"] == "NY_AM"
        monkeypatch.setattr(Config, "KILLZONE_ENABLED", False)
        assert not reopened.get_best_setups()
        assert reopened.get_setup(setup.setup_id) is not None
    finally:
        reopened.stop()


def test_5m_request_only_when_a_15m_model_exists(monkeypatch):
    from strategies.smc.strategy import generate_killzone
    from unittest.mock import Mock
    import data_engine

    data, smc = smc_snapshot()
    five = data.pop("5m")
    data["killzone_live_5m"] = True
    fetch = Mock(return_value=five)
    monkeypatch.setattr(data_engine, "fetch_candles", fetch)
    context = smc["analysis"]["killzone"]
    context["active"] = False
    assert generate_killzone(smc, data) == ([], [])
    fetch.assert_not_called()
    context["active"] = True
    plans, diagnostics = generate_killzone(smc, data)
    fetch.assert_called_once_with(data["symbol"], "5m", 120)
    assert plans
    assert all(plan["killzone"]["entry_timeframe"] == "5m" for plan in plans)


def test_killzone_replay_only_contains_closed_5m_bars():
    from timing import replay_candle_window
    data, _ = smc_snapshot()
    stamp = data["15m"][-1].time + BAR_MS
    data["5m"].append(candle(stamp))
    snapshot = replay_candle_window(data, len(data["15m"])-1)
    assert snapshot["5m"][-1].time == stamp-300_000
    assert all(bar.time + 300_000 <= stamp for bar in snapshot["5m"])
    assert not snapshot.get("killzone_live_5m")
