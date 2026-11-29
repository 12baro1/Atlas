import pytest

from config import Config
from core.candle import Candle
from strategies.smc.stop_geometry import confirmed_swings, structural_stop
from strategies.smc.strategy import generate
from strategy_lab import _risk_validate_candidate


@pytest.fixture(autouse=True)
def stop_policy(monkeypatch):
    monkeypatch.setattr(Config, "SMC_MIN_STOP_ATR_MULTIPLIER", 1.25)
    monkeypatch.setattr(Config, "SMC_STOP_STRUCTURE_BUFFER_ATR", 0.30)
    monkeypatch.setattr(Config, "MIN_STOP_ATR_MULTIPLIER", 0.75)


def bars(direction="LONG", pivot=97, count=20, period=900_000):
    out = []
    for index in range(count):
        low, high = 99.5, 101.0
        if index == 8:
            if direction == "LONG":
                low = pivot
            else:
                high = pivot
        out.append(Candle(time=1_700_000_000_000 + index*period,
                          open=100, high=high, low=low, close=100, volume=10))
    return out


@pytest.mark.parametrize("direction,anchor,edge", [("LONG",97,99), ("SHORT",103,101)])
def test_stop_protects_confirmed_swing_not_poi(direction, anchor, edge):
    sign = 1 if direction == "LONG" else -1
    result = structural_stop(direction, 100, edge, 1, bars(direction, anchor))
    assert result["stop_anchor"] == anchor
    assert result["stop_loss"] == pytest.approx(anchor-sign*0.30)
    assert result["stop_atr_ratio"] >= 1.25


def test_secondary_structure_and_explicit_sweep_preserve_protection():
    primary = bars(pivot=98)
    secondary = bars(pivot=97.5, period=14_400_000)
    result = structural_stop("LONG",100,99,1,primary,secondary)
    assert result["stop_anchor"] == 97.5
    assert result["stop_loss"] == pytest.approx(97.2)
    sweep = structural_stop("LONG",100,99,1,primary,secondary,confirmed_anchor=95,existing_stop=94)
    assert sweep["stop_anchor"] == 95
    assert sweep["stop_loss"] == 94


def test_stop_floor_and_missing_structure():
    shallow = bars(pivot=99.4)
    result = structural_stop("LONG",100,99.5,1,shallow)
    assert result["stop_loss"] <= 98.75
    no_pivot = bars(pivot=99.5)
    assert structural_stop("LONG",100,99,1,no_pivot) is None
    # A later lower low consumes the earlier swing; do not use it as intact.
    breached = bars()
    breached[-1] = Candle(time=breached[-1].time,open=100,high=101,low=96,close=100,volume=10)
    assert confirmed_swings(breached,"LONG") == []


def raw_native(targets=(112,120,130)):
    return {
        "analysis": {
            "entry": {"entry_type":"LIMIT", "direction":"LONG", "entry":100},
            "smc_h4_structure":[{"choch":True,"direction":"BULLISH"}],
            "smc_fvg":[{"type":"BULLISH","from":99,"to":101}],
        },
        "risk": {"entry":100,"stop_loss":98.9,"atr":1,"tp1":targets[0],"tp2":targets[1],"tp3":targets[2]},
        "signal":{"signal":"LONG","confidence":90},
    }


def test_native_adapter_recalculates_risk_and_rejects_poi_only_stop():
    market = {"15m":bars(),"current_price":101.5}
    raw = raw_native()
    candidate = generate(raw,market)
    assert candidate["stop_loss"] < 97
    assert candidate["stop_model"] == "SMC_PROTECTED_STRUCTURE"
    assert candidate["rr_tp1"] == pytest.approx((candidate["tp1"]-100)/(100-candidate["stop_loss"]),abs=.001)
    assert _risk_validate_candidate(candidate)["eligible"]
    no_structure = raw_native()
    assert generate(no_structure,{"15m":bars(pivot=99.5),"current_price":101.5}) is None
    assert no_structure["analysis"]["smc_mandatory_gate_reason"] == "SMC_PROTECTED_STOP_ANCHOR_UNAVAILABLE"
    insufficient = raw_native((101.6,101.8,102))
    assert generate(insufficient,market) is None
    assert insufficient["analysis"]["smc_mandatory_gate_reason"] == "SMC_PROTECTED_STOP_INSUFFICIENT_TARGETS"


def test_common_floor_only_changes_smc():
    base = {"direction":"LONG","entry_type":"LIMIT","entry":100,"stop_loss":99,"atr":1,
            "tp1":108,"tp2":112,"tp3":116}
    assert _risk_validate_candidate(dict(base,strategy_id="smc"))["reason"] == "STOP_BELOW_ATR_FLOOR"
    for name in ("trend_pullback","volatility_breakout","mean_reversion","orderflow_momentum"):
        assert _risk_validate_candidate(dict(base,strategy_id=name))["eligible"]
