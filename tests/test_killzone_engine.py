from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from config import Config
from core.candle import Candle
from killzone_engine import BAR_MS, KillZoneEngine, _liquidity_state, _session_metrics
from session_filter import SessionFilter
from strategies.smc.killzone_models import _model_matches
from strategy_lab import LegacyResearchModelSuite as SevenStrategyLab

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
    bars[-11] = candle(bars[-11].time, h=100.3, low=95)
    bars[-2] = candle(bars[-2].time, h=101, low=97, c=100.8)
    bars[-1] = candle(bars[-1].time, o=100.8, h=103.5, low=100.5, c=103)
    swept = {"state": "SWEPT", "event_ms": stamp - BAR_MS, "side": "LOW", "price": 98,
             "wick": 97, "source": "ASIA", "event_id": "sweep", "level_id": "asia-low"}
    targets = [{"state": "UNTOUCHED", "side": "HIGH", "price": target, "source": "PREVIOUS_DAY"}
               for target in (113, 121, 128)]
    context = {"enabled": True, "active": True, "zone": "NY_AM", "as_of_ms": stamp,
               "session_start_ms": stamp - 2 * BAR_MS, "levels": [swept, *targets]}
    micro = [candle(stamp - (28 - i) * 300_000, h=100.5, low=99.5) for i in range(28)]
    micro[-9] = candle(micro[-9].time, h=101.5, low=99.5)
    micro[-6] = candle(micro[-6].time, h=100.5, low=97, c=100.3)
    micro[-5] = candle(micro[-5].time, o=100.3, h=101, low=100.1, c=100.5)
    micro[-4] = candle(micro[-4].time, o=100.5, h=103, low=100.3, c=102.7)
    for i in (-3, -2, -1):
        micro[i] = candle(micro[i].time, o=102.7, h=103.2, low=102, c=103)
    data = {"symbol": "BTC/USDT:USDT", "15m": bars, "5m": micro, "current_price": 103, "tick_size": 0.1}
    smc = {"analysis": {
        "killzone": context,
        "smc_h4_structure": [{"choch": True, "direction": "BULLISH", "age_bars": 1}],
        "smc_15m_structure": [{"choch": True, "direction": "BULLISH", "break_index": 19}],
        "smc_fvg": [{"type": "BULLISH", "from": 100.1, "to": 100.5, "filled": False,
                     "index": 19, "event_id": "fvg"}],
    }}
    return data, smc


def test_killzone_candidate_uses_5m_without_h4_choch():
    data, smc = smc_snapshot()
    smc["analysis"]["smc_h4_structure"] = []
    report = SevenStrategyLab().analyze(data, smc_result=smc)
    assert report["diagnostics"]["strategy_count"] == 1
    assert report["diagnostics"]["model_group_count"] == 5
    assert report["diagnostics"]["specialist_count"] == 2
    selected = report["selected"]
    assert selected["strategy_id"] == "smc"
    assert selected["model_id"] in {"SESSION_REVERSAL", "AMD", "JUDAS_SWING"}
    assert selected["stop_loss"] < 97
    assert selected["tp1"] == 113
    assert selected["supporting_event_ids"][0] == "sweep"
    assert any(event.startswith("5m:structure:") for event in selected["supporting_event_ids"])
    assert "5m" in selected["killzone"]["confirmation"]
    assert len([row for row in report["diagnostics"]["killzone_models"] if row["selected"]]) == 1
    smc_row = next(row for row in report["diagnostics"]["strategies"] if row["strategy_id"] == "smc")
    assert smc_row["status"] == "SELECTED"

    # Empty or failed 5m evidence never turns a 15m hypothesis into a plan.
    data.pop("5m")
    data["killzone_5m_loader"] = lambda: []
    blocked = SevenStrategyLab().analyze(data, smc_result=smc)
    assert blocked["selected"] is None
    assert any(row["reason"] == "KILLZONE_5M_MISSING_OR_STALE" for row in blocked["diagnostics"]["killzone_models"])


def test_native_smc_remains_available_inside_outside_and_with_flag_disabled(monkeypatch):
    data, smc = smc_snapshot()
    smc.update(risk={"entry": 100.3, "stop_loss": 96.5, "atr": 1, "tp1": 113, "tp2": 121, "tp3": 128},
               signal={"signal": "LONG", "confidence": 90})
    smc["analysis"]["entry"] = {"entry_type": "LIMIT", "direction": "LONG", "entry": 100.3}
    inside = SevenStrategyLab().analyze(data, smc_result=smc)
    assert inside["selected"]["strategy_id"] == "smc"
    assert inside["selected"].get("model_id")
    assert inside["diagnostics"]["killzone_models"]
    smc["analysis"]["killzone"]["active"] = False
    outside = SevenStrategyLab().analyze(data, smc_result=smc)
    assert outside["selected"]["entry"] == 100.3
    assert not outside["diagnostics"]["killzone_models"]
    monkeypatch.setattr(Config, "KILLZONE_ENABLED", False)
    disabled = SevenStrategyLab().analyze(data, smc_result=smc)
    assert disabled["selected"]["entry"] == outside["selected"]["entry"]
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
    reclaimed = dict(event, state="RECLAIMED", excursion_ms=slow[-2].time)
    slow_reclaim = {item[0] for item in _model_matches(ctx, reclaimed, slow, 19, "LONG", 1, analysis)}
    assert "LIQUIDITY_SWEEP_RECLAIM" in slow_reclaim and "AMD" not in slow_reclaim

    ctx.update(silver="SB_TEST", silver_start_ms=bars[-2].time, silver_end_ms=bars[-1].time + BAR_MS)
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


def test_lazy_5m_runs_only_for_an_opportunity_and_native_survives_feed_failure():
    from unittest.mock import Mock

    data, smc = smc_snapshot()
    micro = data.pop("5m")
    loader = Mock(side_effect=TimeoutError)
    data["killzone_5m_loader"] = loader
    smc.update(risk={"entry": 100.3, "stop_loss": 96.5, "atr": 1, "tp1": 113, "tp2": 121, "tp3": 128},
               signal={"signal": "LONG", "confidence": 95})
    smc["analysis"]["entry"] = {"direction": "LONG", "entry": 100.3, "entry_type": "LIMIT"}
    context = smc["analysis"]["killzone"]
    context["active"] = False
    outside = SevenStrategyLab().analyze(data, smc_result=smc)
    assert outside["selected"]["strategy_id"] == "smc"
    loader.assert_not_called()
    context["active"] = True
    failed = SevenStrategyLab().analyze(data, smc_result=smc)
    loader.assert_called_once_with()
    assert failed["selected"]["entry"] == 100.3
    assert {item["reason"] for item in failed["diagnostics"]["killzone_models"]} == {"KILLZONE_5M_FETCH_FAILED"}
    loader.reset_mock(side_effect=True)
    loader.return_value = micro
    valid = SevenStrategyLab().analyze(data, smc_result=smc)
    loader.assert_called_once_with()
    assert valid["selected"]["model_id"]


def test_5m_confirmation_excludes_future_ohlc():
    from strategies.smc.killzone_models import five_minute_context

    data, smc = smc_snapshot()
    cutoff = smc["analysis"]["killzone"]["as_of_ms"]
    original = five_minute_context(data, cutoff)[0]
    data["5m"].append(candle(cutoff, h=250, low=1))
    amended = five_minute_context(data, cutoff)[0]
    assert amended[0] == original[0] and amended[3] == original[3]


def test_breakout_continuation_can_confirm_with_bos_and_no_higher_choch(monkeypatch):
    data, smc = smc_snapshot()
    smc["analysis"]["smc_h4_structure"] = []
    context = smc["analysis"]["killzone"]
    event = context["levels"][0]
    event.update(state="BREAKOUT", side="HIGH", price=101.2)
    # A shallow touch of the gap leaves the session level untested.
    report = SevenStrategyLab().analyze(data, smc_result=smc)
    assert any(row["reason"] == "KILLZONE_5M_RETEST_UNCONFIRMED"
               for row in report["diagnostics"]["killzone_models"]
               if row["model_id"] == "SESSION_CONTINUATION")

    # This closed candle revisits the breakout within 5m ATR tolerance,
    # overlaps the existing gap and rejects it in the breakout direction.
    recross = data["5m"][-2]
    data["5m"][-2] = candle(recross.time, o=102.7, h=103.2, low=101.1, c=103)
    report = SevenStrategyLab().analyze(data, smc_result=smc)
    continuation = [row for row in report["diagnostics"]["killzone_models"]
                    if row["model_id"] == "SESSION_CONTINUATION"]
    assert any(row["verified"] for row in continuation)
    assert "5m BOS" in report["selected"]["killzone"]["confirmation"]

    from strategies.smc import killzone_models
    # A zone formed after the retest cannot use it as confirmation.
    monkeypatch.setattr(killzone_models, "_poi_candidates", lambda *args: iter([
        ("FVG", len(data["5m"]) - 1, 101, 102, "new-gap"),
    ]))
    report = SevenStrategyLab().analyze(data, smc_result=smc)
    assert any(row["reason"] == "KILLZONE_5M_RETEST_UNCONFIRMED"
               for row in report["diagnostics"]["killzone_models"]
               if row["model_id"] == "SESSION_CONTINUATION")


def test_live_5m_fetch_uses_one_cached_request_per_candle(monkeypatch):
    from unittest.mock import Mock
    import data_engine

    clock = [1_800_000_000]
    monkeypatch.setattr(data_engine.time, "time", lambda: clock[0])
    provider = Mock()
    provider.parse_timeframe.return_value = 300
    provider.milliseconds.side_effect = lambda: clock[0] * 1000
    provider.fetch_ohlcv.side_effect = lambda *_a, **_k: [[(clock[0] - 300) * 1000, 1, 2, 1, 2, 1]]
    monkeypatch.setattr(data_engine, "_killzone_exchange", provider)
    data_engine.invalidate_all()
    try:
        assert data_engine.fetch_killzone_5m("BTC/USDT:USDT")
        assert data_engine.fetch_killzone_5m("BTC/USDT:USDT")
        assert provider.fetch_ohlcv.call_count == 1
        clock[0] += 300
        assert data_engine.fetch_killzone_5m("BTC/USDT:USDT")
        assert provider.fetch_ohlcv.call_count == 2
        provider.fetch_ohlcv.assert_called_with("BTC/USDT:USDT", "5m", limit=96)
    finally:
        data_engine.invalidate_all()


@pytest.mark.parametrize("direction, swept, expected", [
    ("LONG", 108, 112),
    ("SHORT", 92, 88),
])
def test_target_tapped_after_higher_timeframe_close_is_not_reused(direction, swept, expected):
    from strategies.smc.killzone_models import target_structure
    from strategy_lab import _finalize_candidate_geometry

    stamp = ms("2026-11-28T07:30")
    hourly = [candle(stamp - 30 * 60_000 - (5 - i) * 3_600_000) for i in range(5)]
    hourly[2] = candle(hourly[2].time, h=108, low=92)
    # The next 1h bar is open. A closed 5m wick already touched the pivot.
    lower = candle(stamp - 300_000, h=108 if direction == "LONG" else 103,
                   low=92 if direction == "SHORT" else 97)
    # A future, still-open 5m wick may not consume the remaining targets.
    future = candle(stamp, h=125, low=75)
    structure, tails = target_structure({"1h": hourly}, [lower, future], stamp)

    sign = 1 if direction == "LONG" else -1
    candidate = {"direction": direction, "entry": 100, "stop_loss": 100 - sign * 4, "atr": 1}
    liquidity = [100 + sign * delta for delta in (12, 16, 20)]
    old = dict(candidate)
    assert _finalize_candidate_geometry(
        old, structure, preserve_initial_stop=True, liquidity_targets=liquidity,
    ) is None
    assert old["tp1"] == swept
    assert _finalize_candidate_geometry(
        candidate, structure, preserve_initial_stop=True, liquidity_targets=liquidity,
        target_tails=tails,
    ) is None
    assert candidate["tp1"] == expected
    assert candidate["stop_loss"] == old["stop_loss"]


@pytest.mark.parametrize("rejection", ["geometry", "common_risk"])
def test_killzone_retries_another_confirmed_5m_zone(monkeypatch, rejection):
    from strategies.smc import killzone_models
    import strategy_lab

    data, smc = smc_snapshot()
    match = killzone_models._model_matches
    monkeypatch.setattr(killzone_models, "_model_matches",
                        lambda *args, **kw: [item for item in match(*args, **kw) if item[0] == "SESSION_REVERSAL"])
    monkeypatch.setattr(killzone_models, "_poi_candidates", lambda *args: iter([
        ("FVG", 27, 102.7, 102.9, "latest-fvg"),
        ("OB", 26, 101.1, 101.5, "older-ob"),
    ]))
    if rejection == "geometry":
        smc["analysis"]["killzone"]["levels"][1]["price"] = 109
    else:
        original = strategy_lab._risk_validate_candidate

        def reject_latest(candidate):
            if candidate.get("model_id") and candidate["entry"] >= 102.7:
                return {"eligible": False, "reason": "COMMON_STOP_COST_TEST"}
            return original(candidate)

        monkeypatch.setattr(strategy_lab, "_risk_validate_candidate", reject_latest)

    report = SevenStrategyLab().analyze(data, smc_result=smc)
    selected = report["selected"]
    assert selected["model_id"] == "SESSION_REVERSAL"
    assert selected["killzone"]["poi_source"] == "OB"
    assert selected["entry"] == pytest.approx(101.3)
    assert selected["estimated_net_rr"] >= Config.MINIMUM_NET_RR
    rows = [row for row in report["diagnostics"]["killzone_models"] if row["model_id"] == "SESSION_REVERSAL"]
    assert len(rows) == 1 and rows[0]["selected"]


def test_eth_short_gap_touch_does_not_validate_the_session_retest():
    from strategies.smc.killzone_models import _retests_poi

    # The 2026-11-17 15:55 UTC candle touched the gap but neither reached
    # the broken level nor closed below the gap.
    touch = candle(0, o=1757.27, h=1786.69, low=1755.56, c=1784.51)
    returns_to_level_only = candle(0, o=1805, h=1810.3, low=1798, c=1800)
    close_inside_zone = candle(0, o=1808, h=1810.3, low=1785, c=1790)
    valid_rejection = candle(0, o=1808, h=1810.3, low=1775, c=1780)
    for bar in (touch, returns_to_level_only, close_inside_zone):
        assert not _retests_poi(bar, -1, 1810.3, 1781.73, 1796.53, level_tolerance=3)
    assert _retests_poi(valid_rejection, -1, 1810.3, 1781.73, 1796.53, level_tolerance=3)


def test_new_sweep_gets_fresh_event_and_its_own_wick():
    rows = [
        (0, 100, 102, 90, 100, 1),
        (BAR_MS, 100, 102, 99, 100, 1),
        (2 * BAR_MS, 100, 102, 97, 100, 1),
    ]
    state, event_at, historical_wick, excursion, active_wick = _liquidity_state(98, "LOW", rows, 0, True)
    assert (state, event_at, historical_wick, excursion, active_wick) == (
        "SWEPT", 3 * BAR_MS, 90, 2 * BAR_MS, 97,
    )


def test_judas_checks_sweep_time_and_silver_checks_its_own_window():
    data, smc = smc_snapshot()
    analysis, bars = smc["analysis"], data["15m"]
    context = analysis["killzone"]
    sweep = dict(context["levels"][0], excursion_ms=bars[-2].time)

    def models():
        return {x[0] for x in _model_matches(context, sweep, bars, 18, "LONG", 1, analysis)}

    context["session_start_ms"] = bars[-2].time - 4 * BAR_MS
    assert "JUDAS_SWING" not in models()
    context["session_start_ms"] += BAR_MS
    assert "JUDAS_SWING" in models()

    context.update(silver="SB_TEST", silver_start_ms=bars[-1].time, silver_end_ms=bars[-1].time + BAR_MS)
    assert "SILVER_BULLET" not in models()
    context["silver_start_ms"] -= BAR_MS
    assert "SILVER_BULLET" in models()


def test_session_range_breakout_uses_latest_related_range_and_expansion_uses_the_body():
    data, smc = smc_snapshot()
    analysis, bars = smc["analysis"], data["15m"]
    context = analysis["killzone"]
    level = dict(context["levels"][0], state="BREAKOUT", price=100.6)

    def models(series, *, latest=True):
        return {x[0] for x in _model_matches(context, level, series, 18, "LONG", 1, analysis,
                                              latest_reference=latest)}

    assert {"SESSION_RANGE_BREAKOUT", "VOLATILITY_EXPANSION"} <= models(bars)
    assert "SESSION_RANGE_BREAKOUT" not in models(bars, latest=False)
    weak_body = [*bars[:-1], candle(bars[-1].time, o=102.9, h=103.5, low=100.5, c=103)]
    assert "SESSION_RANGE_BREAKOUT" in models(weak_body)
    assert "VOLATILITY_EXPANSION" not in models(weak_body)


@pytest.mark.parametrize("model", ["SESSION_REVERSAL", "JUDAS_SWING", "AMD", "SILVER_BULLET"])
def test_reversal_models_require_the_sweep_in_closed_5m_data(model):
    from strategies.smc.killzone_models import confirm_opportunity, five_minute_context, scan_opportunities

    data, smc = smc_snapshot()
    analysis = smc["analysis"]
    context = analysis["killzone"]
    context.update(silver="SB_TEST", silver_start_ms=data["15m"][-2].time, silver_end_ms=context["as_of_ms"])
    opportunity = next(item for item in scan_opportunities(analysis, data, context) if item["model_id"] == model)
    micro, _ = five_minute_context(data, context["as_of_ms"])
    assert confirm_opportunity(opportunity, micro, context, data)[0]

    bars, *rest = micro
    without_sweep = [*bars]
    without_sweep[-6] = candle(bars[-6].time, h=100.5, low=99.8, c=100.3)
    assert confirm_opportunity(opportunity, (without_sweep, *rest), context, data) == (
        [], "KILLZONE_5M_SWEEP_MISSING",
    )

    # Keep the 15m hypothesis but replace the 5m break with one preceding the sweep.
    atr, pivots, events, zones = rest
    earlier = [dict(events[-1], break_index=len(bars) - 7)]
    assert confirm_opportunity(opportunity, (bars, atr, pivots, earlier, zones), context, data) == (
        [], "KILLZONE_5M_DIRECTIONAL_BREAK_MISSING",
    )


@pytest.mark.parametrize("model", ["SESSION_CONTINUATION", "SESSION_RANGE_BREAKOUT", "VOLATILITY_EXPANSION"])
def test_breakout_models_discard_structure_from_before_acceptance_failed(model):
    from strategies.smc.killzone_models import confirm_opportunity, five_minute_context, scan_opportunities

    data, smc = smc_snapshot()
    analysis = smc["analysis"]
    context = analysis["killzone"]
    context["levels"][0].update(state="BREAKOUT", side="HIGH", price=101.0)
    opportunity = next(item for item in scan_opportunities(analysis, data, context) if item["model_id"] == model)
    micro, _ = five_minute_context(data, context["as_of_ms"])
    bars, *rest = micro
    if model != "SESSION_CONTINUATION":
        assert confirm_opportunity(opportunity, micro, context, data)[0]
    interrupted = [*bars]
    interrupted[-2] = candle(bars[-2].time, o=102.7, c=100.5)
    assert confirm_opportunity(opportunity, (interrupted, *rest), context, data) == (
        [], "KILLZONE_5M_BREAKOUT_NOT_ACCEPTED",
    )
    interrupted[-3] = candle(bars[-3].time, o=102.7, c=100.5)
    interrupted[-2] = bars[-2]
    assert confirm_opportunity(opportunity, (interrupted, *rest), context, data) == (
        [], "KILLZONE_5M_DIRECTIONAL_BREAK_MISSING",
    )


def test_multibar_reclaim_requires_a_later_rejection_from_the_entry_zone():
    from strategies.smc.killzone_models import confirm_opportunity, five_minute_context, scan_opportunities

    data, smc = smc_snapshot()
    analysis = smc["analysis"]
    context = analysis["killzone"]
    level = context["levels"][0]
    level.update(state="RECLAIMED", event_ms=context["as_of_ms"], excursion_ms=data["15m"][-2].time)
    opportunity = next(item for item in scan_opportunities(analysis, data, context)
                       if item["model_id"] == "LIQUIDITY_SWEEP_RECLAIM")
    micro, _ = five_minute_context(data, context["as_of_ms"])
    assert confirm_opportunity(opportunity, micro, context, data)[0]
    bars, *rest = micro
    no_retest = [*bars[:-2], *(candle(bar.time, o=102.7, h=103.2, low=102.1, c=103)
                                for bar in bars[-2:])]
    assert confirm_opportunity(opportunity, (no_retest, *rest), context, data) == (
        [], "KILLZONE_5M_RETEST_UNCONFIRMED",
    )

@pytest.mark.parametrize("model", ["SESSION_CONTINUATION", "LIQUIDITY_SWEEP_RECLAIM"])
def test_ob_only_retest_confirms_without_accepting_a_consumed_block(model):
    from copy import deepcopy
    from strategies.smc.killzone_models import confirm_opportunity, five_minute_context, scan_opportunities

    data, smc = smc_snapshot()
    context = smc['analysis']['killzone']
    level = context['levels'][0]
    if model == 'SESSION_CONTINUATION':
        level.update(state='BREAKOUT', side='HIGH', price=100.6)
    else:
        level.update(state='RECLAIMED', event_ms=context['as_of_ms'],
                     excursion_ms=data['15m'][-2].time)
    # Last opposing candle forms an OB at the later BOS. The subsequent
    # rejection touches its near edge, but leaves its distal edge intact.
    data['5m'][-5] = candle(data['5m'][-5].time, o=100.8, h=101, low=100.1, c=100.5)
    data['5m'][-2] = candle(data['5m'][-2].time, o=102.7, h=103.2, low=100.5, c=103)
    opportunity = next(row for row in scan_opportunities(smc['analysis'], data, context)
                       if row['model_id'] == model)
    micro, error = five_minute_context(data, context['as_of_ms'])
    assert error is None
    original = deepcopy(micro[4])
    assert any(ob['mitigated'] for ob in original['smc_orderblocks'])
    plans, error = confirm_opportunity(opportunity, micro, context, data)
    assert plans, error
    assert all(plan['killzone']['poi_source'] == 'OB' for plan in plans)
    assert micro[4] == original  # no shared/native SMC evidence mutation
    broken = list(data['5m'])
    broken[-2] = candle(broken[-2].time, o=102.7, h=103.2, low=100, c=103)
    invalid_micro, _ = five_minute_context(dict(data, **{'5m': broken}), context['as_of_ms'])
    assert not confirm_opportunity(opportunity, invalid_micro, context, data)[0]


def test_retest_ob_distal_invalidation_is_symmetric():
    from strategies.smc.killzone_models import _retest_zones

    zones = {'smc_orderblocks': [{'type': 'BEARISH', 'low': 99, 'high': 101,
                                 'break_index': 0, 'mitigated': True}]}
    bars = [candle(0), candle(300_000, o=98, h=100, low=97, c=98)]
    assert not _retest_zones(zones, bars)['smc_orderblocks'][0]['mitigated']
    bars[-1].high = 101
    assert _retest_zones(zones, bars)['smc_orderblocks'][0]['mitigated']
    assert zones['smc_orderblocks'][0]['mitigated']


def test_model_diagnostics_include_zeroes_and_preserve_native_smc_failure():
    data, smc = smc_snapshot()
    smc['analysis']['smc_h4_structure'] = []
    report = SevenStrategyLab().analyze(data, smc_result=smc)
    diag = report['diagnostics']
    assert report['selected']['model_id']
    assert len(diag['native_strategies']) == 5
    native_smc = next(row for row in diag['native_strategies'] if row['strategy_id'] == 'smc')
    assert not native_smc['selected'] and native_smc['status'] != 'SELECTED'
    assert len(diag['killzone_evaluations']) == 8
    silver = next(row for row in diag['killzone_evaluations'] if row['model_id'] == 'SILVER_BULLET')
    assert silver['reason'] == 'OUTSIDE_MODEL_WINDOW' and silver['opportunities'] == 0
    smc['analysis']['killzone']['levels'] = []
    diag = SevenStrategyLab().analyze(data, smc_result=smc)['diagnostics']
    assert all(row['opportunities'] == 0 for row in diag['killzone_evaluations'])
    assert {row['reason'] for row in diag['killzone_evaluations']} == {
        'NO_15M_MODEL_PATTERN', 'OUTSIDE_MODEL_WINDOW'}


@pytest.mark.parametrize('direction', ['LONG', 'SHORT'])
def test_breakout_entry_retains_acceptance_and_retries_a_real_fvg(direction):
    from strategies.smc.killzone_models import confirm_opportunity, five_minute_context, scan_opportunities

    data, smc = smc_snapshot()
    context = smc['analysis']['killzone']
    level = context['levels'][0]
    level.update(state='BREAKOUT', side='HIGH', price=101.2)
    data['5m'][-5] = candle(data['5m'][-5].time, o=100.8, h=101, low=100.1, c=100.5)
    if direction == 'SHORT':
        for tf in ('5m', '15m'):
            data[tf] = [candle(b.time, o=200-b.open, h=200-b.low, low=200-b.high, c=200-b.close)
                        for b in data[tf]]
        data['current_price'] = 97
        level.update(side='LOW', price=98.8, wick=103)
    opportunity = next(row for row in scan_opportunities(smc['analysis'], data, context)
                       if row['model_id'] == 'VOLATILITY_EXPANSION')
    micro, error = five_minute_context(data, context['as_of_ms'])
    assert error is None
    assert micro[4]['smc_orderblocks']
    plans, error = confirm_opportunity(opportunity, micro, context, data)
    assert plans, error
    sign = 1 if direction == 'LONG' else -1
    assert all(sign * (p['entry'] - level['price']) >= 0 for p in plans)
    assert all(p['killzone']['poi_source'] == 'FVG' for p in plans)
    # A genuine but pre-breakout OB is not a confirmed continuation entry.
    only_ob = (*micro[:4], dict(micro[4], smc_fvg=[]))
    assert confirm_opportunity(opportunity, only_ob, context, data) == (
        [], 'KILLZONE_5M_ENTRY_INSIDE_BROKEN_RANGE')


def test_tick_rounding_cannot_move_breakout_entry_back_inside_range():
    from strategies.smc.killzone_models import confirm_opportunity, five_minute_context, scan_opportunities

    data, smc = smc_snapshot()
    context = smc['analysis']['killzone']
    context['levels'][0].update(state='BREAKOUT', side='HIGH', price=101.49)
    opportunity = next(row for row in scan_opportunities(smc['analysis'], data, context)
                       if row['model_id'] == 'VOLATILITY_EXPANSION')
    micro, _ = five_minute_context(data, context['as_of_ms'])
    assert confirm_opportunity(opportunity, micro, context, data)[0]
    data['tick_size'] = 1
    assert confirm_opportunity(opportunity, micro, context, data) == (
        [], 'KILLZONE_5M_ENTRY_INSIDE_BROKEN_RANGE')


def test_reversal_keeps_valid_ob_entry_without_breakout_side_gate():
    from strategies.smc.killzone_models import confirm_opportunity, five_minute_context, scan_opportunities

    data, smc = smc_snapshot()
    context = smc['analysis']['killzone']
    data['5m'][-5] = candle(data['5m'][-5].time, o=100.8, h=101, low=100.1, c=100.5)
    opportunity = next(row for row in scan_opportunities(smc['analysis'], data, context)
                       if row['model_id'] == 'SESSION_REVERSAL')
    assert not opportunity['breakout']
    micro, _ = five_minute_context(data, context['as_of_ms'])
    plans, error = confirm_opportunity(opportunity, micro, context, data)
    assert plans, error
    assert any(plan['killzone']['poi_source'] == 'OB' for plan in plans)


def test_last_closed_micro_candle_must_hold_confirming_structural_break():
    from strategies.smc.killzone_models import confirm_opportunity, five_minute_context, scan_opportunities

    data, smc = smc_snapshot()
    analysis = smc["analysis"]
    context = analysis["killzone"]
    opportunity = next(item for item in scan_opportunities(analysis, data, context)
                       if item["model_id"] == "SESSION_REVERSAL")
    micro, _ = five_minute_context(data, context["as_of_ms"])
    bars, atr, pivots, events, zones = micro
    plans, _ = confirm_opportunity(opportunity, micro, context, data)
    level = plans[0]["killzone"]["break_price"]
    assert level == events[-1]["break_price"]
    failed = [*bars[:-1], candle(bars[-1].time, o=level, h=level+1, low=level-1, c=level)]
    assert confirm_opportunity(opportunity, (failed, atr, pivots, events, zones), context, data) == (
        [], "KILLZONE_5M_STRUCTURE_BREAK_LOST")


def test_live_killzone_reports_structure_but_cannot_open_a_setup():
    from strategy_lab import SMCModelSuite
    data, smc = smc_snapshot()
    report = SMCModelSuite().analyze(data, smc_result=smc)
    assert report["selected"] is None
    assert report["candidate_count"] == 0
    assert any(row["verified"] for row in report["diagnostics"]["killzone_models"])
    assert not any(row["raw"] or row["selected"] for row in report["diagnostics"]["killzone_models"])
    assert report["smc_model_evidence"]["killzone"]["direction"] == "LONG"
