from config import Config
from strategies.smc.models import orderflow
from strategies.smc.models.evidence import normalized_conflict, publish
from strategy_lab import SMCModelSuite
from tests.test_smc_live_family import native_example


def test_six_against_ten_waits_but_does_not_flip():
    evidence = {
        "trend_pullback": {"direction": "LONG", "adx": 21.6, "slope_atr": .6},
        "relative_strength": {"direction": "SHORT", "state": "AVAILABLE",
                              "sample_count": 48, "relative_alpha_12x4h": -.05},
    }
    row = normalized_conflict("LONG", evidence)
    assert (row["support"], row["opposition"], row["gap"]) == (6, 10, 4)
    assert row["direction"] == "LONG" and row["would_wait"]
    assert not normalized_conflict("SHORT", evidence)["would_wait"]


def test_correlated_observations_do_not_stack_and_missing_does_not_vote():
    evidence = {
        "trend_pullback": {"direction": "SHORT", "adx": 16, "slope_atr": -.3},
        "mean_reversion": {"direction": "SHORT", "zscore": 1.1, "rsi": 75},
        "relative_strength": {"state": "UNAVAILABLE", "direction": "SHORT",
                              "sample_count": 48, "relative_alpha_12x4h": -.08},
    }
    row = normalized_conflict("LONG", evidence)
    assert row["opposition"] == 7
    assert not row["would_wait"]
    assert not normalized_conflict("LONG", None)["would_wait"]


def test_killzone_counts_each_verified_level_once():
    r = {"direction": "SHORT", "level_id": "same"}
    pool = {"killzone": {"observations": [r, {**r, "model_id": "SECOND"}]}}
    assert normalized_conflict("LONG", pool)["opposition"] == 8
    pool["killzone"]["observations"].append({"direction": "SHORT", "level_id": "different"})
    assert normalized_conflict("LONG", pool)["opposition"] == 10


def test_live_candidate_waits_without_mutating_smc_plan_or_flipping(monkeypatch):
    monkeypatch.setattr(Config, "KILLZONE_ENABLED", False)
    monkeypatch.setattr(orderflow, "analyze_evidence", lambda data: publish(
        data, "orderflow_momentum", "SHORT", imbalance=-.3, trade_delta=-.2,
        footprint_confirmed=True))
    data, smc = native_example()
    lab = SMCModelSuite()
    monkeypatch.setattr(Config, "SMC_MOTOR_CONFLICT_WAIT", False)
    off = lab.analyze(data, smc_result=smc)["selected"]
    assert off["direction"] == "LONG" and off["smc_motor_conflict"]["would_wait"]
    monkeypatch.setattr(Config, "SMC_MOTOR_CONFLICT_WAIT", True)
    on = lab.analyze(data, smc_result=smc)
    assert on["selected"] is None
    assert on["diagnostics"]["status_counts"] == {"WAIT_MOTOR_CONFLICT": 1}
    assert on["diagnostics"]["strategies"][0]["direction"] == "LONG"
    assert lab.analyze(data, smc_result={})["selected"] is None


def test_required_support_only_accepts_directional_positive_evidence(monkeypatch):
    from strategies.smc.models import trend
    from utils.signal_card import build_selected_strategy_card

    monkeypatch.setattr(Config, "KILLZONE_ENABLED", False)
    monkeypatch.setattr(Config, "SMC_MOTOR_CONFLICT_WAIT", True)
    observed = {}
    monkeypatch.setattr(trend, "analyze_evidence", lambda data: (
        publish(data, "trend_pullback", **observed) if observed else None
    ))
    monkeypatch.setattr(orderflow, "analyze_evidence", lambda *_: None)
    suite = SMCModelSuite()

    def analyze():
        data, smc = native_example()
        return suite.analyze(data, smc_result=smc)

    monkeypatch.setattr(Config, "SMC_MOTOR_REQUIRE_SUPPORT", False)
    assert analyze()["selected"] is not None
    monkeypatch.setattr(Config, "SMC_MOTOR_REQUIRE_SUPPORT", True)
    for observation in ({}, {"direction": None, "adx": 70, "slope_atr": 1},
                        {"direction": "LONG", "adx": 30},
                        {"direction": "SHORT", "adx": 16, "slope_atr": -.3}):
        observed.clear()
        observed.update(observation)
        report = analyze()
        assert report["selected"] is None
        assert report["diagnostics"]["status_counts"] == {"WAIT_NO_MOTOR_SUPPORT": 1}
        assert report["diagnostics"]["strategies"][0]["smc_motor_conflict"]["support"] == 0
        card = build_selected_strategy_card({"strategy_lab": report})
        assert card["decision_action"] == "SKIP"
        assert card["reason"] == "SMC yönünü destekleyen alt motor yok."

    observed.clear()
    observed.update(direction="LONG", adx=21.6, slope_atr=.6)
    selected = analyze()["selected"]
    assert selected["direction"] == "LONG" and selected["smc_motor_support_verified"] is True
    assert selected["smc_motor_conflict"]["support"] == 6
    monkeypatch.setattr(orderflow, "analyze_evidence", lambda data: publish(
        data, "orderflow_momentum", "SHORT", imbalance=-.3, trade_delta=-.2,
        footprint_confirmed=True))
    conflict = analyze()
    assert conflict["selected"] is None
    assert conflict["diagnostics"]["status_counts"] == {"WAIT_MOTOR_CONFLICT": 1}


def test_motor_wait_is_a_produced_setup_across_live_and_replay_reports(monkeypatch):
    from collections import defaultdict
    from types import SimpleNamespace

    from backtest_runner import BacktestRunner
    from strategy_backtest import _accumulate_pipeline_metrics, _empty_pipeline_metrics
    from telegram_command_service import TelegramCommandService
    from tests.test_runtime_pool_integration import make_runtime

    runtime = make_runtime()
    runtime._strategy_telemetry = dict(
        analyses=0, raw_setups_generated=0, common_filter_passed=0, common_filter_rejected=0,
        rejection_reasons=defaultdict(int), per_strategy=defaultdict(lambda: defaultdict(int)),
    )
    metrics = {"smc": _empty_pipeline_metrics()}
    runner = BacktestRunner()
    monkeypatch.setattr(Config, "KILLZONE_ENABLED", False)
    monkeypatch.setattr(Config, "SMC_MOTOR_CONFLICT_WAIT", True)
    monkeypatch.setattr(orderflow, "analyze_evidence", lambda data: publish(
        data, "orderflow_momentum", "SHORT", imbalance=-.3, trade_delta=-.2, footprint_confirmed=True))
    for require_support in (True, False):
        monkeypatch.setattr(Config, "SMC_MOTOR_REQUIRE_SUPPORT", require_support)
        data, smc = native_example()
        report = SMCModelSuite().analyze(data, smc_result=smc)
        assert report["selected"] is None and report["validated_candidate_count"] == 0
        assert report["diagnostics"]["common_filter_passed_count"] == 1
        assert report["data_usage"][0]["setup_produced"]
        assert report["data_usage"][0]["filter_reasons"]
        runtime._accumulate_strategy_telemetry({"strategy_lab": report})
        _accumulate_pipeline_metrics(metrics, report)
        runner._record_strategy_diagnostics({"strategy_lab": report})

    for row in (metrics["smc"], runner.strategy_observations["smc"]):
        assert row["raw_setups"] == row["common_filter_passed"] == 2
        assert row["selected"] == row["common_filter_rejected"] == 0
    telemetry = runtime.strategy_telemetry()
    assert telemetry["common_filter_rejected"] == 0
    assert telemetry["per_strategy"]["smc"]["setups"] == 2
    service = TelegramCommandService(SimpleNamespace(scan_status=lambda: {"strategy_telemetry": telemetry}),
                                     "offline", "123")
    for text in (service.handle_motors(), service.handle_statistics()):
        assert "Destek yok: 1 | Motor çatışması: 1" in text
    assert "Karara ulaşan: 0" in service.handle_motors()
