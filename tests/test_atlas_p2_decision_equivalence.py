"""Characterization snapshots recorded on the original, pre-P2 selector."""
import pytest

import strategy_lab
from config import Config
from engine import AtlasEngine
from tests.test_engine_new_features import synthetic_data
from tests.test_smc_live_family import native_example


def test_live_four_target_geometry_and_trace_match_baseline(monkeypatch):
    for key, value in {
        "KILLZONE_ENABLED": False,
        "SMC_FOUR_TARGETS": True,
        "SMC_MOTOR_REQUIRE_SUPPORT": False,
        "SMC_MOTOR_CONFLICT_WAIT": False,
        "SMC_MOTOR_GRADUATED_SCORE": False,
        "MIN_TP1_RR": .8,
        "MAKER_FEE_RATE": .0002,
        "TAKER_FEE_RATE": .0005,
        "STOP_SPREAD_BUFFER_RATE": .0002,
        "STOP_SLIPPAGE_BUFFER_RATE": .0003,
    }.items():
        monkeypatch.setattr(Config, key, value)
    data, raw = native_example()
    data["tick_size"] = .1
    report = strategy_lab.SMCModelSuite().analyze(data, smc_result=raw)
    plan = report["selected"]
    assert plan is report["strategies"][0]
    assert (plan["strategy_id"], plan["direction"], plan["entry_type"], plan["status"]) == (
        "smc", "LONG", "LIMIT", "SELECTED",
    )
    assert [plan[k] for k in ("entry", "stop_loss", "tp1", "tp2", "tp3", "tp4")] == [
        100.3, 94.6, 105.0, 113.0, 121.0, 128.0,
    ]
    assert plan["estimated_net_rr"] == 2.6532
    assert plan["partial_exit_weights"] == {"tp1": .2, "tp2": .4, "tp3": .24, "tp4": .16}
    assert report["diagnostics"]["status_counts"] == {"SELECTED": 1}
    assert report["diagnostics"]["rejection_stage_counts"] == {}
    assert [(s["stage"], s.get("filter_result"), s.get("strategy"))
            for s in data["trace"]["stages"][-3:]] == [
        ("SHARED_MARKET_EVIDENCE", None, None),
        ("STRATEGY_SETUP", None, "smc"),
        ("COMMON_FILTER", "PASSED", "smc"),
    ]


def test_preflight_retry_order_and_diagnostics_match_baseline(monkeypatch):
    monkeypatch.setattr(Config, "KILLZONE_ENABLED", False)
    monkeypatch.setattr(strategy_lab, "_regime_fit", lambda *args: 1.0)
    monkeypatch.setattr(strategy_lab, "_risk_validate_candidate", lambda plan: {
        "eligible": True, "weighted_net_rr": 2.5,
        "risk_plan": {"risk_setup_valid": True},
    })

    def candidate(strategy_id, strength, entry_type, entry):
        return dict(strategy_lab._raw_candidate("LONG", entry, 95., 2., strategy_id, strength),
                    entry_type=entry_type, stop_loss=95., tp1=108., tp2=112., tp3=117.)

    monkeypatch.setattr(strategy_lab, "_trend_pullback",
                        lambda data: candidate("trend_pullback", 95, "MARKET", 100.))
    monkeypatch.setattr(strategy_lab, "_volatility_breakout",
                        lambda data: candidate("volatility_breakout", 90, "MARKET", 100.))
    monkeypatch.setattr(strategy_lab, "_mean_reversion",
                        lambda data, regime: candidate("mean_reversion", 80, "LIMIT", 99.))
    checked = []

    def preflight(plan):
        checked.append((plan["strategy_id"], plan["entry"]))
        return False, dict(trend_pullback="MARKET_1M_HISTORY_GAP",
                           volatility_breakout="MARKET_TICKER_UNAVAILABLE")[plan["strategy_id"]]

    report = strategy_lab.SevenStrategyLab().analyze(
        {"symbol": "BTC/USDT:USDT", "current_price": 100.}, market_preflight=preflight,
    )
    assert checked == [("trend_pullback", 100.), ("volatility_breakout", 100.)]
    assert report["selected"] is report["strategies"][2]
    assert report["selected"]["entry"] == 99.
    assert report["diagnostics"]["common_filter_passed_count"] == 3
    assert [(r["strategy_id"], r["status"], r["rejection_stage"], r["rejection_reasons"])
            for r in report["diagnostics"]["strategies"][:3]] == [
        ("trend_pullback", "BLOCKED_ENTRY_PREFLIGHT", "MARKET_PREFLIGHT", ["MARKET_1M_HISTORY_GAP"]),
        ("volatility_breakout", "BLOCKED_ENTRY_PREFLIGHT", "MARKET_PREFLIGHT", ["MARKET_TICKER_UNAVAILABLE"]),
        ("mean_reversion", "SELECTED", None, []),
    ]


@pytest.mark.parametrize("select", [False, True])
def test_engine_final_payload_matches_baseline(monkeypatch, select):
    monkeypatch.setattr(Config, "STATE_ENGINE_ENABLED", False)
    monkeypatch.setattr(Config, "INCREMENTAL_ANALYSIS_ENABLED", False)
    monkeypatch.setattr(Config, "KILLZONE_ENABLED", False)
    engine = AtlasEngine()
    selected = {
        "strategy_id": "smc", "strategy": "SMC", "direction": "SHORT", "entry_type": "LIMIT",
        "entry": 100.3, "stop_loss": 106., "tp1": 95.6, "tp2": 87.6, "tp3": 81.6, "tp4": 76.6,
        "strength": 90., "rr_tp1": .8246, "risk_plan": {"weighted_net_rr": 2.66},
        "partial_exit_weights": {"tp1": .2, "tp2": .4, "tp3": .24, "tp4": .16},
        "stop_model": "SMC_PROTECTED_STRUCTURE", "stop_anchor": 105.,
        "stop_anchor_source": "TEST_SWING", "reasons": ["Structure"],
    }
    report = {
        "selected": selected if select else None,
        "candidate_count": 1, "validated_candidate_count": int(select),
        "diagnostics": {"strategies": [] if select else [{
            "status": "WAIT_MOTOR_CONFLICT", "smc_motor_conflict": {"support": 1.2, "opposition": 7.8},
        }]},
    }
    monkeypatch.setattr(engine.strategy_lab, "analyze", lambda *args, **kwargs: report)
    result = engine.analyze(synthetic_data(), track_signal=False)
    assert result["strategy_lab"] is report
    assert result["decision"]["decision_authority"] == "SMC_SETUP_SELECTOR"
    assert [(r["stage"], r["decision"]) for r in result["trace"]["stages"]
            if r["stage"] in {"FINAL_DECISION", "SIGNAL_OUTPUT"}] == [
        ("FINAL_DECISION", "EXECUTE" if select else "SKIP"),
        ("SIGNAL_OUTPUT", "EXECUTE" if select else "SKIP"),
    ]
    if select:
        assert result["decision"]["reason"] == "Best setup selected after the shared filter"
        assert result["decision"]["signal"] == result["signal"]["signal"] == "SHORT"
        assert result["decision"]["selected_strategy_id"] == "smc"
        assert result["dynamic_tp"] == {"tp1": 95.6, "tp2": 87.6, "tp3": 81.6, "tp4": 76.6,
                                        "synthetic_targets": False}
        assert result["risk"] == {"weighted_net_rr": 2.66, "entry": 100.3, "stop_loss": 106.,
                                  "tp1": 95.6, "tp2": 87.6, "tp3": 81.6, "tp4": 76.6,
                                  "risk_setup_valid": True}
        assert result["analysis"]["entry"]["stop_buffer"] == 1.
        assert result["analysis"]["entry"]["setup_reasoning"]["supporting_evidence"] == ["Structure"]
    else:
        reason = "Motor çatışması: destek 1.2/10, karşı 7.8/10"
        assert result["decision"]["reason"] == result["signal"]["wait_reason"] == reason
        assert result["decision"]["signal"] == result["signal"]["signal"] == "WAIT"
        assert result["decision"]["selected_strategy_id"] is None
        assert result["risk"] == result["rr"] == result["dynamic_tp"] == {}
