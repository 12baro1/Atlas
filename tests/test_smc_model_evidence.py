"""Regression: a model can influence SMC ranking without producing a setup."""
from types import SimpleNamespace

import pytest

import strategy_lab
from strategies.smc.models.evidence import apply_peer_evidence, publish_native


def _trend_without_pullback():
    def candle(close):
        return SimpleNamespace(open=close - .2, high=close + .5,
                               low=close - .5, close=close, volume=100)

    # H4 trend is clear, but price is already far beyond the H1 EMA.
    return {"symbol": "BTC/USDT:USDT", "current_price": 160,
            "4h": [candle(90+i) for i in range(71)],
            "1h": [candle(130+i) for i in range(31)]}


@pytest.mark.parametrize("with_trend, expected", [(False, "mean_reversion"), (True, "smc")])
def test_no_setup_trend_evidence_can_change_final_selection(monkeypatch, with_trend, expected):
    def plan(strength, direction="LONG"):
        stop, t1, t2, t3 = (156, 170, 175, 180) if direction == "LONG" else (164, 150, 145, 140)
        return dict(direction=direction, entry_type="MARKET", entry=160,
                    stop_loss=stop, tp1=t1, tp2=t2, tp3=t3,
                    strength=strength, atr=1)

    monkeypatch.setattr(strategy_lab, "_smc_candidate", lambda *_: plan(70))
    monkeypatch.setattr(strategy_lab, "_mean_reversion", lambda *_: plan(70.5, "SHORT"))
    monkeypatch.setattr(strategy_lab, "_volatility_breakout", lambda *_: None)
    monkeypatch.setattr(strategy_lab, "_orderflow_momentum", lambda *_: None)
    monkeypatch.setattr(strategy_lab, "_regime_fit", lambda *_: 1)
    monkeypatch.setattr(strategy_lab.Config, "KILLZONE_ENABLED", False)
    monkeypatch.setattr(strategy_lab, "_risk_validate_candidate",
                        lambda _: {"eligible": True, "risk_plan": {}, "weighted_net_rr": 3})

    data = _trend_without_pullback()
    if not with_trend:
        data["4h"] = []
    report = strategy_lab.LegacyResearchModelSuite().analyze(data)
    rows = {row["strategy_id"]: row for row in report["strategies"]}
    assert rows["trend_pullback"]["status"] not in {"SELECTED", "FILTERED_NOT_SELECTED"}
    assert report["selected"]["strategy_id"] == expected
    assert report["selected"]["strategy_family"] == "smc"
    assert rows["smc"]["strength"] == 70
    assert rows["smc"]["stop_loss"] == 156
    assert rows["smc"]["smc_peer_rank_adjustment"] == int(with_trend)
    assert "_smc_model_evidence" not in data


def test_native_no_entry_evidence_and_opposing_peers():
    pool = {}
    publish_native({"_smc_model_evidence": pool}, {"analysis": {
        "smc_h4_structure": [{"choch": True, "direction": "BEARISH", "age_bars": 2}]
    }})
    candidate = {"strategy_id": "orderflow_momentum", "direction": "LONG", "strength": 73}
    apply_peer_evidence(candidate, pool)
    assert candidate["smc_peer_rank_adjustment"] == -1
    assert candidate["strength"] == 73

    pool = {}
    publish_native({"_smc_model_evidence": pool}, {"analysis": {
        "smc_h4_structure": [
            {"choch": True, "direction": "BEARISH"},
            {"bos": True, "direction": "BULLISH"},
        ]
    }})
    assert not pool
