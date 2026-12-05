from atlas_main_engine import AtlasMainEngine
from decision_engine import DecisionEngine
from strategies.smc.model_evidence import assess_model_context
from strategy_lab import SMCModelLab
from strategy_catalog import SMC_MODEL_LABELS, setup_group


def test_observations_published_once_even_when_models_abstain():
    engine = AtlasMainEngine(motors={}, setup_reasoner=None, decision_engine=DecisionEngine())
    lab = SMCModelLab(observe_models=engine.observe_models)
    report = lab.analyze({}, smc_result={"analysis": {"smc_h4_structure": [
        {"direction": "BULLISH", "bos": True, "event_id": "break"},
    ]}})
    assert report["selected"] is None
    assert engine.motor_call_counts["smc_model_evidence"] == 1
    snapshot = engine.evidence_snapshot()[0]["output"]
    assert set(snapshot) == set(SMC_MODEL_LABELS)
    assert snapshot == report["model_evidence"]
    assert snapshot["smc"]["event_id"] == "break"
    assert assess_model_context(snapshot, "trend_pullback", "LONG")["aligned"] == ["smc"]
    assert {row["strategy_id"] for row in report["strategies"]} == {"smc"}


def test_peer_evidence_is_one_tiebreak_after_strength_and_rr():
    observations = {"orderflow_momentum": {"state": "FRESH", "direction": "BUY_DOMINANT"},
                    "volatility_breakout": {"direction": "LONG"}}
    context = assess_model_context(observations, "smc", "LONG")
    assert context["corroborated"]
    assert assess_model_context(observations, "volatility_breakout", "LONG")["aligned"] == ["orderflow_momentum"]
    common = dict(status="FILTERED_SETUP", strategy_id="smc", estimated_net_rr=3, strength=80, regime_fit=1)
    native = dict(common, model_id="smc", model_context=context)
    trend = dict(common, model_id="trend_pullback")
    select = DecisionEngine().select_strategy_candidate
    assert select([trend, native]) is native
    trend["estimated_net_rr"] = 3.1
    assert select([native, trend]) is trend
    assert select([native, dict(trend, model_id="AMD", strength=50)])["model_id"] == "AMD"


def test_new_and_existing_setup_records_resolve_to_same_generator():
    for model in SMC_MODEL_LABELS:
        assert setup_group({"strategy_id": model}) == setup_group({"strategy_id": "smc", "model_id": model})
