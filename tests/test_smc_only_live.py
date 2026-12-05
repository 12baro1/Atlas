"""Production contract: evidence cannot substitute for native SMC setup."""
from types import SimpleNamespace

from config import Config
from strategy_lab import SMCModelSuite
from strategies.smc.models import trend, breakout, mean_reversion, orderflow


def _sample():
    def candle(close):
        return SimpleNamespace(open=close-.2, high=close+.5, low=close-.5, close=close, volume=100)
    return {"symbol": "BTC/USDT:USDT", "current_price": 100.5,
            "4h": [candle(90+i) for i in range(71)], "1h": [candle(130+i) for i in range(31)]}


def _native(confirmed=True):
    return {"analysis": {
                "entry": {"direction": "LONG", "entry_type": "LIMIT", "entry": 100},
                "smc_h4_structure": [{"choch": True, "direction": "BULLISH"}] if confirmed else [],
                "smc_orderblocks": [{"type": "BULLISH", "low": 99, "high": 101}],
            }, "risk": {"entry": 100, "stop_loss": 98, "tp1": 106, "tp2": 110, "tp3": 114, "atr": 1.5},
            "signal": {"confidence": 80}}


def test_live_calls_evidence_not_legacy_generators(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("standalone generator reached by live analysis")
    for module in (trend, breakout, mean_reversion, orderflow):
        monkeypatch.setattr(module, "generate", forbidden)
    monkeypatch.setattr(Config, "KILLZONE_ENABLED", False)
    bad = SMCModelSuite().analyze(_sample(), smc_result=_native(False))
    assert bad["smc_model_evidence"]["trend_pullback"]["direction"] == "LONG"
    assert bad["candidate_count"] == 0 and bad["selected"] is None
    assert {r["strategy_id"] for r in bad["strategies"]} == {"smc"}
    assert all(not motor["setup_generation"] for motor in bad["evidence_motors"].values())
    assert all(not ({"entry", "stop_loss", "tp1", "tp2", "tp3"} & row.keys())
               for row in bad["smc_model_evidence"].values())
    report = SMCModelSuite().analyze(_sample(), smc_result=_native(True))
    plan = report["selected"]
    assert plan["strategy_id"] == "smc" and plan["trade_model_id"] == "native_smc"
    assert plan["strength"] == 81.5 and plan["smc_evidence_quality_adjustment"] == 1.5
    assert plan["smc_supporting_motors"] == ["trend_pullback"]
    assert plan["entry"] == 100 and plan["stop_loss"] == 98 and plan["tp1"] == 106


def test_missing_evidence_is_neutral_and_no_extra_candidate(monkeypatch):
    monkeypatch.setattr(Config, "KILLZONE_ENABLED", False)
    report = SMCModelSuite().analyze({"current_price": 100.5}, smc_result=_native(True))
    assert report["candidate_count"] == 1
    assert report["selected"]["strength"] == 80
    assert report["selected"]["smc_evidence_quality_adjustment"] == 0


def test_opposing_motor_adjusts_quality_without_replacing_smc_direction(monkeypatch):
    from strategies.smc.models.evidence import publish
    monkeypatch.setattr(Config, "KILLZONE_ENABLED", False)
    monkeypatch.setattr(trend, "analyze_evidence", lambda data: publish(data, "trend_pullback", "SHORT", adx=30, slope_atr=-1.5))
    report = SMCModelSuite().analyze({"current_price": 100.5}, smc_result=_native(True))
    plan = report["selected"]
    assert plan["direction"] == "LONG" and plan["trade_model_id"] == "native_smc"
    assert plan["strength"] == 78.5 and plan["smc_evidence_quality_adjustment"] == -1.5
    assert plan["smc_opposing_motors"] == ["trend_pullback"]
