import time
from datetime import timezone

import opportunity_pool
import strategy_lab
from config import Config
from killzone_engine import KillZoneEngine
from strategies.smc import strategy
from strategies.smc.models import trend, orderflow
from tests.test_killzone_engine import candle, ms, smc_snapshot
from tests.test_scan_virtual_portfolio import observation, service


def native_example():
    data, smc = smc_snapshot()
    smc.update(risk={"entry": 100.3, "stop_loss": 96.5, "atr": 1, "tp1": 113, "tp2": 121, "tp3": 128},
               signal={"signal": "LONG", "confidence": 90})
    smc["analysis"]["entry"] = {"entry_type": "LIMIT", "direction": "LONG", "entry": 100.3}
    return data, smc


def test_only_smc_and_session_model_have_setup_authority(monkeypatch):
    monkeypatch.setattr(Config, "KILLZONE_ENABLED", True)
    def no_generator(*args, **kwargs):
        raise AssertionError("standalone generator called")
    for key in ("_trend_pullback", "_volatility_breakout", "_mean_reversion", "_orderflow_momentum"):
        monkeypatch.setattr(strategy_lab, key, no_generator)
    suite = strategy_lab.SMCModelSuite()
    data, smc = native_example()
    report = suite.analyze(data, smc_result=smc)
    assert {row["strategy_id"] for row in report["strategies"]} == {"smc"}
    assert report["selected"]["model_id"]
    assert len(report["smc_advisory"]) == 5 and "liquidation_cascade" not in report["specialist_evidence"]
    smc["analysis"]["killzone"]["active"] = False
    report = suite.analyze(data, smc_result=smc)
    assert not report["selected"].get("model_id") and report["selected"]["entry"] == 100.3
    assert suite.analyze(data, smc_result={})["selected"] is None


def test_rejected_killzone_market_keeps_same_geometry_native_limit(monkeypatch):
    monkeypatch.setattr(Config, "KILLZONE_ENABLED", True)
    data, smc = native_example()
    native = strategy.generate(smc, data)
    assert native["entry_type"] == "LIMIT"
    monkeypatch.setattr(strategy_lab, "market_entry_distance_ok", lambda *args: True)
    monkeypatch.setattr(strategy, "generate_killzone", lambda *_: ([
        {**native, "entry_type": "MARKET", "model_id": "JUDAS_SWING", "killzone_poi": (99, 101), "killzone": {"level_id": "test"}}
    ], []))
    def reject(plan):
        assert plan["model_id"] == "JUDAS_SWING"
        return False, "TEST_PREFLIGHT_REJECTED"
    report = strategy_lab.SMCModelSuite().analyze(data, smc_result=smc, market_preflight=reject)
    assert report["selected"]["entry_type"] == "LIMIT"
    assert not report["selected"].get("model_id")
    assert any(row["status"] == "BLOCKED_ENTRY_PREFLIGHT" for row in report["diagnostics"]["killzone_models"])


def test_live_evidence_improves_score_not_geometry_or_eligibility(monkeypatch):
    from strategies.smc.models.evidence import publish
    monkeypatch.setattr(Config, "KILLZONE_ENABLED", False)
    no_evidence = lambda *args: None
    monkeypatch.setattr(trend, "analyze_evidence", no_evidence)
    monkeypatch.setattr(orderflow, "analyze_evidence", no_evidence)
    data, smc = native_example()
    suite = strategy_lab.SMCModelSuite()
    neutral = suite.analyze(data, smc_result=smc)["selected"]
    monkeypatch.setattr(trend, "analyze_evidence", lambda data: publish(
        data, "trend_pullback", "LONG", adx=30, slope_atr=1.5))
    monkeypatch.setattr(orderflow, "analyze_evidence", lambda data: publish(
        data, "orderflow_momentum", "LONG", imbalance=.2, trade_delta=.15, footprint_confirmed=True))
    supported = suite.analyze(data, smc_result=smc)["selected"]
    assert supported["strength"] > neutral["strength"]
    assert supported["smc_evidence_groups"]["orderflow"]["points"] == 1
    for field in ("entry", "stop_loss", "tp1", "tp2", "tp3", "direction", "estimated_net_rr", "risk_validation"):
        assert neutral[field] == supported[field]


def test_native_smc_consumes_canonical_orderblock_and_fvg_shapes():
    data, smc = native_example()
    bars = data["15m"]
    # Last close crosses above a bearish top, converting it to a bullish breaker.
    bars[-2] = candle(bars[-2].time, h=101.5, low=99.1, c=101)
    smc["analysis"]["smc_orderblocks"] = [{"type": "BEARISH", "high": 102, "low": 100,
                                          "index": 8, "mitigated": False}]
    smc["analysis"]["smc_fvg"].append({"type": "BULLISH", "from": 104, "to": 103, "filled": True})
    chosen = strategy.generate(smc, data)
    evidence = chosen["smc_evidence"]
    zones = evidence["poi_freshness"]["zones"]
    assert any((z["bottom"], z["top"], z["fresh"]) == (103.0, 104.0, False) for z in zones)
    assert evidence["breaker_validation"]["validated"][0]["kind"] == "BULLISH_BREAKER"


def test_silver_pool_window_closes_without_auto_follow_or_retiring_followed_plan(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "KILLZONE_ENABLED", True)
    monkeypatch.setattr(Config, "KILLZONE_WINDOWS", "LONDON=02:00-05:00")
    monkeypatch.setattr(Config, "KILLZONE_SILVER_WINDOWS", "SILVER_LONDON=03:00-04:00")
    ts = [ms("2026-12-05T08:15", timezone.utc)]
    monkeypatch.setattr(time, "time", lambda: ts[0]/1000)
    clock = KillZoneEngine().detect(ts[0])
    pool = opportunity_pool.OpportunityPool(tmp_path, auto_persist=False, live_smc_only=True)
    monkeypatch.setattr(opportunity_pool, "_pool_instance", pool)
    try:
        legacy = observation("ETH/USDT:USDT", stamp=ts[0])
        row = observation(stamp=ts[0])
        row["setup"].update(strategy_id="smc", setup_id="silver", model_id="SILVER_BULLET",
                            killzone={"silver_session": clock["silver"], "silver_start_ms": clock["silver_start_ms"]})
        assert pool.publish_cycle(1, [legacy, row])
        assert [c.setup_id for c in pool.get_best_setups()] == ["silver"]
        bot = service()
        assert not pool.tracking.tracked(bot.chat_id)
        assert "BTC" in bot.execute_command("/eniyi5")
        assert "BTC" in bot.execute_command("/islemler")
        ts[0] = ms("2026-12-05T09:01", timezone.utc)
        assert KillZoneEngine().detect(ts[0])["active"]
        assert pool.get_validated_setups() == [] and pool.get_best_setups() == []
        assert "BTC" in bot.execute_command("/islemler")
    finally:
        pool.stop()


def test_advisory_models_publish_observations_only_never_candidates(monkeypatch):
    monkeypatch.setattr(Config, "KILLZONE_ENABLED", False)
    from strategies.smc.models import trend, breakout, mean_reversion, orderflow
    calls = []

    def counting(*args, **kwargs):
        calls.append((args[0] if args else {}))
        return None

    for module in (trend, breakout, mean_reversion, orderflow):
        monkeypatch.setattr(module, "analyze_evidence", counting)
    data, smc = native_example()
    report = strategy_lab.SMCModelSuite().analyze(data, smc_result=smc)
    assert report["selected"] is not None
    # Advisory modules ran but produced no setup candidate; SMC remains sole producer.
    assert len(calls) == 4
    assert report["diagnostics"]["strategy_count"] == 1
    assert {row["strategy_id"] for row in report["diagnostics"]["strategies"]} == {"smc"}
    assert report["selected"]["strategy_id"] == "smc"


def test_killzone_candidate_must_pass_common_risk_and_entry_checks(monkeypatch):
    monkeypatch.setattr(Config, "KILLZONE_ENABLED", True)
    data, smc = native_example()
    native = strategy.generate(smc, data)
    assert native["entry_type"] == "LIMIT"
    # Killzone plan with impossible geometry: targets already behind entry for a LONG.
    bad_killzone = {
        **native, "entry_type": "LIMIT", "model_id": "JUDAS_SWING",
        "entry": native["entry"] + 1000,
        "stop_loss": native["stop_loss"],
        "tp1": native["tp1"], "tp2": native["tp2"], "tp3": native["tp3"],
        "killzone_poi": (native["entry"] + 900, native["entry"] + 1100),
        "killzone": {"level_id": "test", "poi_source": "OB"},
    }
    import strategies.smc.strategy as smc_strategy
    monkeypatch.setattr(smc_strategy, "generate_killzone", lambda *_: ([bad_killzone], []))
    report = strategy_lab.SMCModelSuite().analyze(data, smc_result=smc)
    killzone_rows = report["diagnostics"]["killzone_models"]
    # Killzone is inside the SMC family and runs through the same common filter;
    # an impossible geometry candidate is rejected, never executed.
    assert len(killzone_rows) >= 1
    assert all(not row.get("selected") for row in killzone_rows)
    assert any(row["status"] == "BLOCKED_COMMON_FILTER" for row in killzone_rows)
    # The native SMC candidate remains the only selectable setup.
    assert report["selected"]["strategy_id"] == "smc"
    assert report["selected"].get("entry") == native["entry"]
    assert report["selected"].get("model_id") is None


def test_disabled_killzone_queue_row_preserves_native_opportunity(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "KILLZONE_ENABLED", False)
    now = int(time.time() * 1000)
    native = observation(stamp=now)
    native["setup"].update(strategy_id="smc", setup_id="native", model_id=None)
    queued = dict(native, observed=now+1, setup=dict(native["setup"], setup_id="queued",
                       model_id="SILVER_BULLET"))
    pool = opportunity_pool.OpportunityPool(tmp_path, auto_persist=False, live_smc_only=True)
    try:
        assert pool.publish_cycle(1, [native])
        assert pool.publish_cycle(2, [queued])
        assert [plan.setup_id for plan in pool.get_best_setups()] == ["native"]
        assert "KILLZONE_DISABLED" in pool.tracking.get_meta("last_opportunity_batch_outcomes")
    finally:
        pool.stop()
