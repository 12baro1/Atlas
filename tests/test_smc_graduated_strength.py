import pytest

from config import Config
from strategies.smc.models import orderflow, trend
from strategies.smc.models.evidence import normalized_conflict, publish
from strategies.smc.models.strength import directional_vote, killzone_votes
from strategy_lab import SMCModelSuite
from tests.test_smc_live_family import native_example


@pytest.mark.parametrize("motor,direction,weak,strong,neutral", [
    ("trend_pullback", "LONG", {"adx": 12, "slope_atr": .005},
     {"adx": 34, "slope_atr": 1.5, "dmi_gap": 24, "efficiency": .7}, {"slope_atr": 0}),
    ("volatility_breakout", "SHORT", {"acceptance": "ACCEPTED", "distance_atr": .001},
     {"acceptance": "ACCEPTED", "distance_atr": .8, "relative_volume": 2.,
      "candle_body": .75, "candle_direction": "BEARISH", "compression": True}, {"acceptance": "FAILED_DOWNSIDE"}),
    ("mean_reversion", "SHORT", {"zscore": 1, "rsi": 55},
     {"zscore": 3, "rsi": 55, "rsi_delta": -10, "reentry_atr": .7, "divergence": "BEARISH_REGULAR"}, {"zscore": -3}),
    ("relative_strength", "LONG",
     {"relative_alpha_12x4h": .01, "state": "AVAILABLE", "sample_count": 48},
     {"relative_alpha_12x4h": .06, "state": "AVAILABLE", "sample_count": 48}, {"state": "UNAVAILABLE"}),
    ("orderflow_momentum", "SHORT", {"imbalance": -.14, "trade_delta": -.08},
     {"imbalance": -.50, "trade_delta": -.45, "footprint_confirmed": True}, {"trade_delta": .45}),
])
def test_directional_scale_uses_strength_not_signal_presence(motor, direction, weak, strong, neutral):
    weak = dict(weak, direction=direction)
    strong = dict(strong, direction=direction)
    assert directional_vote(motor, weak)["score"] == pytest.approx(1, abs=.03)
    assert directional_vote(motor, strong)["score"] == pytest.approx(10)
    assert directional_vote(motor, {**strong, **neutral}) is None
    assert directional_vote(motor, {}) is None


def test_killzone_counts_distinct_breaks_on_distinct_levels_and_grades_quality():
    weak = {"direction": "SHORT", "distance_atr": 0, "displacement_atr": .6,
            "break_age_5m": 8, "level_id": "london", "break_event_id": "break-1"}
    strong = {**weak, "distance_atr": .8, "displacement_atr": 1.6, "break_age_5m": 0}
    assert killzone_votes({"observations": [weak]})[0]["score"] == 1
    assert not killzone_votes({"observations": [{**weak, "break_event_id": None}]})
    for duplicate in ({**strong, "level_id": "new-york"}, {**strong, "break_event_id": "break-2"}):
        row = killzone_votes({"observations": [strong, duplicate]})[0]
        assert row["score"] == 8.5 and row["confirmation_count"] == 1
    distinct = {**strong, "level_id": "new-york", "break_event_id": "break-2"}
    row = killzone_votes({"observations": [strong, distinct]})[0]
    assert row["score"] == 10 and row["confirmation_count"] == 2


def test_real_selector_applies_graduated_score_but_preserves_gates(monkeypatch):
    monkeypatch.setattr(Config, "KILLZONE_ENABLED", False)
    monkeypatch.setattr(Config, "SMC_MOTOR_CONFLICT_WAIT", True)
    monkeypatch.setattr(Config, "SMC_MOTOR_REQUIRE_SUPPORT", True)
    monkeypatch.setattr(Config, "SMC_MOTOR_GRADUATED_SCORE", True)
    monkeypatch.setattr(orderflow, "analyze_evidence", lambda *_: None)
    monkeypatch.setattr(trend, "analyze_evidence", lambda *_: None)
    suite = SMCModelSuite()

    def analyze():
        data, smc = native_example()
        return suite.analyze(data, smc_result=smc)

    assert analyze()["diagnostics"]["status_counts"] == {"WAIT_NO_MOTOR_SUPPORT": 1}
    monkeypatch.setattr(trend, "analyze_evidence", lambda data: publish(
        data, "trend_pullback", "LONG", adx=12, slope_atr=.05))
    monkeypatch.setattr(orderflow, "analyze_evidence", lambda data: publish(
        data, "orderflow_momentum", "SHORT", imbalance=-.14, trade_delta=-.08))
    plan = analyze()["selected"]
    assert plan["direction"] == "LONG"
    assert plan["smc_motor_conflict"]["support"] == 1.1
    assert plan["smc_motor_conflict"]["opposition"] == 1
    monkeypatch.setattr(orderflow, "analyze_evidence", lambda data: publish(
        data, "orderflow_momentum", "SHORT", imbalance=-.5, trade_delta=-.45,
        footprint_confirmed=True))
    assert analyze()["diagnostics"]["status_counts"] == {"WAIT_MOTOR_CONFLICT": 1}
    assert normalized_conflict("LONG", {}, graduated=True)["votes"] == []


def test_graduated_opposition_between_four_and_eight_can_block():
    evidence = {
        "relative_strength": {"direction": "LONG", "state": "AVAILABLE",
                              "sample_count": 48, "relative_alpha_12x4h": .0115},
        "trend_pullback": {"direction": "SHORT", "adx": 28.56, "slope_atr": -1.52,
                           "dmi_gap": -10.12, "efficiency": .18},
    }
    row = normalized_conflict("LONG", evidence, graduated=True)
    assert 4 <= row["opposition"] < 8 and row["gap"] >= 4 and row["would_wait"]
    evidence["relative_strength"]["relative_alpha_12x4h"] = .03
    assert not normalized_conflict("LONG", evidence, graduated=True)["would_wait"]


def test_graduated_floor_and_gap_include_exactly_four():
    opposite = {"direction": "SHORT", "state": "AVAILABLE", "sample_count": 48,
                "relative_alpha_12x4h": -(.01 + .05 / 3)}
    assert normalized_conflict("LONG", {"relative_strength": opposite}, graduated=True)["would_wait"]
    opposite["relative_alpha_12x4h"] += .00001
    assert not normalized_conflict("LONG", {"relative_strength": opposite}, graduated=True)["would_wait"]
