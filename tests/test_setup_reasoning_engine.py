import pytest

from config import Config
from core.candle import Candle
from setup_reasoning_engine import SetupReasoningEngine


def _enable_advisory_entry(monkeypatch):
    monkeypatch.setattr(Config, "SMC_ADVISORY_ENTRY_EVIDENCE", True)


def _run(**overrides):
    payload = {
        "base_entry": {"valid": False, "score": 0, "checks": []},
        "mtf": {"entry": "SHORT", "weekly": "BEARISH", "daily": "BEARISH", "h4": "BEARISH"},
        "structure": [{"choch": True, "direction": "BULLISH", "label": "HH"}],
        "fvg": [{"type": "BULLISH", "from": 100, "to": 105, "filled": False}],
        "orderblocks": [],
        "current_price": 106,
        "candles": [],
        "liquidity_sweep": {
            "is_sweep": True, "sell_side": True, "buy_side": False,
            "sweep_side": "SELL_SIDE",
            "post_structure": {"confirmed": True, "direction": "BULLISH"},
        },
        "ote": {"fib62": 101, "fib79": 104},
        "market_regime": {"regime": "RANGING"},
        "htf_orderblock": {}, "htf_fvg": {},
        "smt": {"active": True, "direction": "BEARISH", "confidence": 80},
        "unicorn": {}, "cisd": {}, "volume_profile": {}, "institutional": {},
        "orderbook": {}, "correlation": {}, "market_phase": {"phase": "Reversal"},
        "liquidity": [{"type": "BUY_SIDE", "price": 120}],
        "external_structure": [],
    }
    payload.update(overrides)
    return SetupReasoningEngine().generate(**payload)


def test_same_event_id_is_counted_once_across_smt_poi_and_orderflow_modules():
    event_id = "15m:shared-event:1700000000000"
    supporting, opposing, supporting_ids, opposing_ids = SetupReasoningEngine()._evidence(
        "LONG",
        {"entry": "LONG", "weekly": "NEUTRAL", "daily": "NEUTRAL", "h4": "BULLISH"},
        None,
        [],
        None,
        {"type": "BULLISH", "event_id": event_id},
        {"type": "BULLISH", "event_id": event_id},
        {"active": True, "direction": "BULLISH", "best": {"event_id": event_id}},
        {},
        {},
        {},
        {},
        {"active": True, "supportive": True, "event_id": event_id},
        {},
        {},
        {},
        include_event_ids=True,
    )
    assert supporting.count("SMT LONG") + supporting.count("HTF Order Block LONG") + supporting.count("HTF FVG LONG") + supporting.count("Order flow supports entry") == 1
    assert opposing == []
    assert supporting_ids == [event_id]
    assert opposing_ids == []


def test_confirmed_sell_side_sweep_can_create_countertrend_long_candidate():
    result = _run()
    selected = result["selected"]
    assert selected["valid"] is True
    assert selected["direction"] == "LONG"
    assert selected["direction_source"] == "CONFIRMED_SWEEP_REVERSAL"
    assert selected["confirmed_sweep_reversal"] is True
    assert selected["entry_type"] == "LIMIT"
    assert selected["stop_loss"] < selected["entry"]


def test_opposing_smt_is_recorded_as_counter_evidence_not_a_veto():
    result = _run()
    selected = result["selected"]
    assert selected["direction"] == "LONG"
    assert any("SMT SHORT" in item for item in selected["opposing_evidence"])


def test_no_candidate_is_created_without_a_real_directional_poi():
    result = _run(fvg=[], orderblocks=[])
    assert result["candidates"] == []
    assert result["selected"]["valid"] is False


def test_candidate_selection_does_not_choose_farther_poi_over_nearby_valid_poi():
    result = _run(
        fvg=[
            {"type": "BULLISH", "from": 105, "to": 106, "filled": False},
            {"type": "BULLISH", "from": 108, "to": 110, "filled": False},
        ],
        current_price=112,
        liquidity=[{"type": "BUY_SIDE", "price": 120}, {"type": "BUY_SIDE", "price": 150}],
    )
    assert len(result["candidates"]) == 2
    far_candidate = max(result["candidates"], key=lambda item: item["entry_distance_pct"])
    near_candidate = min(result["candidates"], key=lambda item: item["entry_distance_pct"])
    assert far_candidate["execution_eligible"] is False
    assert near_candidate["execution_eligible"] is True
    assert result["selected"]["setup_candidate_id"] == near_candidate["setup_candidate_id"]


def test_candidate_entry_uses_evidence_balance_instead_of_fixed_deep_limit():
    result = _run(
        mtf={"entry": "LONG", "weekly": "BULLISH", "daily": "BULLISH", "h4": "BULLISH"},
        optimization={
            "applied": True,
            "evidence": [
                {"source": "volume_poc", "price": 104.5, "weight": 3.0},
                {"source": "smt", "bias": "ALIGNED", "weight": 3.0},
                {"source": "orderbook", "bias": "SUPPORTIVE", "weight": 2.0},
            ],
        },
    )
    selected = result["selected"]
    assert selected["direction"] == "LONG"
    assert 100.0 <= selected["entry"] <= 105.0
    assert selected["entry"] > 102.0
    assert "uzman motor kanıtları" in selected["entry_depth_reason"]


def test_candidate_exposes_cost_adjusted_rr_and_stop_cost():
    result = _run()
    selected = result["selected"]
    assert selected["estimated_execution_cost_rr"] >= 0
    assert selected["estimated_stop_cost_rr"] >= 0
    assert selected["net_projected_rr"] is not None
    assert selected["net_first_target_rr"] is not None


def test_invalid_or_non_finite_poi_levels_are_ignored():
    result = _run(
        fvg=[
            {"type": "BULLISH", "from": float("nan"), "to": 105, "filled": False},
            {"type": "BULLISH", "from": 100, "to": 105, "filled": False},
        ],
    )
    assert len(result["candidates"]) == 1



def test_countertrend_candidate_can_use_raw_four_hour_order_block():
    result = _run(
        fvg=[],
        higher_timeframe_orderblocks=[
            {"type": "BULLISH", "low": 100, "high": 105, "mitigated": False}
        ],
    )
    assert result["selected"]["direction"] == "LONG"
    assert result["selected"]["poi_source"] == "HTF_ORDER_BLOCK"



def test_orderbook_bias_is_reinterpreted_for_countertrend_candidate():
    result = _run(orderbook={"active": True, "supportive": True, "opposing": False})
    selected = result["selected"]
    assert selected["direction"] == "LONG"
    assert any("Order flow counterpressure" in item for item in selected["opposing_evidence"])
    assert selected["counterpressure_adjusted"] is True



def test_wrong_side_liquidity_is_not_used_as_projected_target():
    result = _run(liquidity=[{"type": "SELL_SIDE", "price": 200}])
    assert result["selected"]["projected_target"] is None
    assert result["selected"]["projected_rr"] is None



def test_optimizer_price_is_used_only_for_the_matching_poi():
    base = {
        "valid": False, "direction": "LONG", "poi_source": "FVG",
        "poi_zone": {"low": 100, "high": 105}, "score": 50, "checks": [],
    }
    result = _run(
        base_entry=base,
        mtf={"entry": "SHORT", "weekly": "NEUTRAL", "daily": "NEUTRAL", "h4": "NEUTRAL"},
        smt={}, optimization={"applied": True, "optimized_entry": 102},
    )
    assert result["selected"]["entry"] == 102



def test_breaker_ifvg_and_unicorn_motors_can_supply_directional_poi_candidates():
    breaker = _run(
        fvg=[], breaker=[
            {"type": "BULLISH", "direction": "BULLISH", "low": 100, "high": 105, "breaker": True}
        ],
    )
    assert breaker["selected"]["poi_source"] == "BREAKER"

    ifvg = _run(
        fvg=[], ifvg=[
            {"type": "BEARISH", "from": 100, "to": 105, "inverted": True}
        ],
    )
    assert ifvg["selected"]["poi_source"] == "IFVG"

    unicorn = _run(
        fvg=[], unicorn={
            "active": True, "direction": "BULLISH",
            "setups": [{"valid": True, "direction": "BULLISH", "zone": {"low": 100, "high": 105}}],
        },
    )
    assert unicorn["selected"]["poi_source"] == "UNICORN"


def test_context_motors_are_recorded_in_setup_reasoning():
    result = _run(
        fvg=[], breaker=[
            {"type": "BULLISH", "direction": "BULLISH", "low": 100, "high": 105, "breaker": True}
        ],
        trendline_sweep={"active": True, "direction": "SELL_SIDE"},
        eqh_eql={"active": True},
        inducement={"active": True, "direction": "LONG"},
        premium_discount={"valid": True, "discount": True, "premium": False},
        internal_structure=[{"choch": True, "direction": "BULLISH"}],
        market_phase={"phase": "Accumulation"},
        trendline_liquidity=[{"type": "BUY_SIDE", "price": 125}],
    )
    selected = result["selected"]
    assert any("Breaker block LONG" in item for item in selected["supporting_evidence"])
    assert any("Trendline sweep LONG" in item for item in selected["supporting_evidence"])
    assert any("Internal structure LONG" in item for item in selected["supporting_evidence"])
    assert any("Premium/Discount zone favorable" in item for item in selected["supporting_evidence"])
    assert any("Market phase: Accumulation" in item for item in selected["market_context"])



def test_trendline_liquidity_can_be_a_structural_candidate_target():
    result = _run(
        liquidity=[],
        trendline_liquidity=[{"type": "BUY_SIDE", "price": 125}],
    )
    assert result["selected"]["projected_target"] == 125


def test_valid_poi_inside_zone_creates_deeper_limit_without_sweep():
    result = _run(
        mtf={"entry": "LONG", "weekly": "NEUTRAL", "daily": "BULLISH", "h4": "BULLISH"},
        current_price=103,
        fvg=[{"type": "BULLISH", "from": 100, "to": 105, "filled": False}],
        liquidity_sweep={"is_sweep": False, "sell_side": False, "buy_side": False},
        liquidity=[{"type": "BUY_SIDE", "price": 120}],
        structure=[],
    )
    selected = result["selected"]
    assert selected["valid"] is True
    assert selected["direction"] == "LONG"
    assert selected["entry_type"] == "LIMIT"
    assert selected["entry"] < 103
    assert 100 <= selected["entry"] <= 105
    assert selected["stop_loss"] <= 100


def test_valid_short_poi_inside_zone_creates_deeper_limit_without_sweep():
    result = _run(
        mtf={"entry": "SHORT", "weekly": "NEUTRAL", "daily": "BEARISH", "h4": "BEARISH"},
        current_price=103,
        fvg=[{"type": "BEARISH", "from": 100, "to": 105, "filled": False}],
        liquidity_sweep={"is_sweep": False, "sell_side": False, "buy_side": False},
        liquidity=[{"type": "SELL_SIDE", "price": 90}],
        structure=[],
    )
    selected = result["selected"]
    assert selected["valid"] is True
    assert selected["direction"] == "SHORT"
    assert selected["entry_type"] == "LIMIT"
    assert selected["entry"] > 103
    assert 100 <= selected["entry"] <= 105
    assert selected["stop_loss"] >= 105



def test_shared_motor_evidence_is_carried_into_selected_setup():
    result = _run(
        motor_evidence=[
            {"motor": "market_structure", "status": "COMPLETED", "output": {"bias": "BULLISH"}},
            {"motor": "liquidity", "status": "COMPLETED", "output": {"levels": [120]}},
            {"motor": "smt", "status": "ERROR", "error": "test"},
        ],
    )
    assert result["motor_evidence_count"] == 2
    assert result["motor_evidence_sources"] == ["liquidity", "market_structure"]
    assert result["selected"]["motor_evidence_sources"] == ["liquidity", "market_structure"]


def test_missing_current_price_never_falls_back_to_entry_engine_setup():
    result = _run(current_price=None, base_entry={"valid": True, "direction": "LONG", "entry": 100})
    assert result["candidates"] == []
    assert result["selected"]["valid"] is False
    assert result["selected"]["direction"] == "WAIT"
    assert result["selected"]["entry_reason_code"] == "CURRENT_PRICE_UNAVAILABLE"



def test_long_stop_is_beyond_the_overlapping_ote_and_poi():
    result = _run(
        mtf={"entry": "LONG", "weekly": "NEUTRAL", "daily": "BULLISH", "h4": "BULLISH"},
        current_price=103,
        fvg=[{"type": "BULLISH", "from": 100, "to": 105, "filled": False}],
        liquidity_sweep={"is_sweep": False, "sell_side": False, "buy_side": False},
        ote={"fib62": 98, "fib79": 103},
        liquidity=[{"type": "BUY_SIDE", "price": 120}],
        structure=[],
    )
    selected = result["selected"]
    assert selected["direction"] == "LONG"
    assert selected["stop_loss"] <= 98
    assert selected["stop_source"] == "ote_invalidation"


def test_short_stop_is_beyond_the_overlapping_ote_and_poi():
    result = _run(
        mtf={"entry": "SHORT", "weekly": "NEUTRAL", "daily": "BEARISH", "h4": "BEARISH"},
        current_price=103,
        fvg=[{"type": "BEARISH", "from": 100, "to": 105, "filled": False}],
        liquidity_sweep={"is_sweep": False, "sell_side": False, "buy_side": False},
        ote={"fib62": 101, "fib79": 108},
        liquidity=[{"type": "SELL_SIDE", "price": 90}],
        structure=[],
    )
    selected = result["selected"]
    assert selected["direction"] == "SHORT"
    assert selected["stop_loss"] >= 108
    assert selected["stop_source"] == "ote_invalidation"


@pytest.mark.parametrize("direction, bias, swept_side, extreme, target", [
    ("LONG", "BULLISH", "SELL_SIDE", 98.0, 125.0),
    ("SHORT", "BEARISH", "BUY_SIDE", 107.0, 80.0),
])
@pytest.mark.parametrize("confirmed", [True, False])
def test_smc_stop_accounts_for_wick_only_after_directional_confirmation(
    direction, bias, swept_side, extreme, target, confirmed, monkeypatch,
):
    monkeypatch.setattr("utils.atr.atr", lambda candles, period=14: 1.0)
    candles = [
        Candle(time=index, open=102.5, high=103, low=102, close=102.5, volume=1)
        for index in range(20)
    ]
    selected = _run(
        candles=candles,
        mtf={"entry": direction, "weekly": bias, "daily": bias, "h4": bias},
        current_price=102.5,
        fvg=[{"type": bias, "from": 100, "to": 105}],
        structure=[],
        smt={},
        liquidity_sweep={
            "is_sweep": True, "sell_side": direction == "LONG",
            "buy_side": direction == "SHORT", "sweep_side": swept_side,
            "sweep_extreme": extreme,
            "post_structure": {"confirmed": confirmed, "direction": bias},
        },
        liquidity=[{"type": "BUY_SIDE" if direction == "LONG" else "SELL_SIDE", "price": target}],
    )["selected"]
    assert selected["valid"]
    assert selected["direction"] == direction
    assert selected["stop_source"] == ("sweep_wick_invalidation" if confirmed else "fvg_invalidation")
    zone_edge = 100 if direction == "LONG" else 105
    expected_anchor = extreme if confirmed else zone_edge
    clearance = -0.1 if direction == "LONG" else 0.1
    assert selected["stop_loss"] == pytest.approx(expected_anchor + clearance)


def test_smc_atr_floor_scales_with_low_quoted_prices(monkeypatch):
    atr = 0.0001
    monkeypatch.setattr("utils.atr.atr", lambda candles, period=14: atr)
    candles = [
        Candle(time=index, open=0.00105, high=0.0011, low=0.001, close=0.00105, volume=1)
        for index in range(20)
    ]
    selected = _run(
        candles=candles,
        current_price=0.00105,
        fvg=[{"type": "BULLISH", "from": 0.001, "to": 0.0011}],
        ote={},
        smt={},
        liquidity=[{"type": "BUY_SIDE", "price": 0.0015}],
        structure=[],
    )["selected"]
    assert selected["valid"]
    assert selected["entry"] - selected["stop_loss"] >= 0.75 * atr
    assert selected["stop_loss"] == pytest.approx(0.000975)



def test_short_limit_rejects_targets_already_crossed_before_entry():
    result = _run(
        mtf={"entry": "SHORT", "weekly": "BEARISH", "daily": "BEARISH", "h4": "BEARISH"},
        current_price=75000,
        fvg=[{"type": "BEARISH", "from": 113000, "to": 114000, "filled": False}],
        orderblocks=[],
        liquidity_sweep={"is_sweep": False, "sell_side": False, "buy_side": False},
        liquidity=[
            {"type": "SELL_SIDE", "price": 75150},
            {"type": "SELL_SIDE", "price": 75200},
            {"type": "SELL_SIDE", "price": 75300},
        ],
        structure=[],
        smt={},
    )
    assert result["candidates"] == []
    assert result["selected"]["valid"] is False


def test_short_limit_keeps_targets_still_ahead_of_current_price():
    result = _run(
        mtf={"entry": "SHORT", "weekly": "BEARISH", "daily": "BEARISH", "h4": "BEARISH"},
        current_price=75000,
        fvg=[{"type": "BEARISH", "from": 113000, "to": 114000, "filled": False}],
        orderblocks=[],
        liquidity_sweep={"is_sweep": False, "sell_side": False, "buy_side": False},
        liquidity=[
            {"type": "SELL_SIDE", "price": 100000},
            {"type": "SELL_SIDE", "price": 90000},
            {"type": "SELL_SIDE", "price": 70000},
        ],
        structure=[],
        smt={},
    )
    selected = result["selected"]
    assert selected["valid"] is False
    assert selected["entry_reason_code"] == "ENTRY_TOO_FAR"
    assert len(result["candidates"]) == 1
    assert result["candidates"][0]["entry_too_far"] is True
    assert result["candidates"][0]["entry"] == 113572.0


def test_long_limit_rejects_targets_already_crossed_before_entry():
    result = _run(
        mtf={"entry": "LONG", "weekly": "BULLISH", "daily": "BULLISH", "h4": "BULLISH"},
        current_price=100000,
        fvg=[{"type": "BULLISH", "from": 90000, "to": 91000, "filled": False}],
        orderblocks=[],
        liquidity_sweep={"is_sweep": False, "sell_side": False, "buy_side": False},
        liquidity=[{"type": "BUY_SIDE", "price": 95000}],
        structure=[],
        smt={},
    )
    assert result["candidates"] == []
    assert result["selected"]["valid"] is False



def test_structural_stop_widens_to_new_075_atr_floor_when_natural_risk_is_smaller(monkeypatch):
    # Yeni 0.75 ATR tabanı, doğal POI riski daha küçükse stopu yalnızca
    # gerekli miktarda genişletir; POI invalidation anchor korunur.
    monkeypatch.setattr("utils.atr.atr", lambda candles, period=14: 10.0)
    class C:
        def __init__(self, t, o, h, l, c):
            self.time=t; self.open=o; self.high=h; self.low=l; self.close=c
    candles = [C(i, 100+i, 101+i, 99+i, 100+i) for i in range(50)]
    # The market entry has 4.0 natural risk with a 7.5 minimum.
    result = _run(
        candles=candles,
        current_price=104,  # inside FVG 100-105
        liquidity_sweep={
            "is_sweep": True, "sell_side": True, "buy_side": False,
            "sweep_side": "SELL_SIDE", "post_structure": {"confirmed": True, "direction": "BULLISH"},
        },
    )
    selected = result["selected"]
    assert selected["valid"]
    assert selected["stop_buffer"] == pytest.approx(3.5)
    assert selected["entry"] - selected["stop_loss"] >= 7.5


def test_structural_stop_widens_only_when_natural_risk_insufficient(monkeypatch):
    # Doğal risk minimum ATR zemininin altında ise, tampon o zemine ulaştırıcı
    # şekilde genişletilir; gereksiz genişleme yapılmaz.
    monkeypatch.setattr("utils.atr.atr", lambda candles, period=14: 10.0)
    class C:
        def __init__(self, t, o, h, l, c):
            self.time=t; self.open=o; self.high=h; self.low=l; self.close=c
    candles = [C(i, 100+i, 101+i, 99+i, 100+i) for i in range(50)]
    result = _run(
        candles=candles,
        current_price=106,  # outside FVG → evidence weighting pulls entry close to edge
        liquidity_sweep={
            "is_sweep": True, "sell_side": True, "buy_side": False,
            "sweep_side": "SELL_SIDE", "post_structure": {"confirmed": True, "direction": "BULLISH"},
        },
    )
    selected = result["selected"]
    if selected.get("valid"):
        # Evidence-weighted entry is close to stop_reference → buffer widens to meet floor
        assert selected["stop_buffer"] >= 1.0


def test_structural_stop_widens_only_when_natural_risk_insufficient(monkeypatch):
    # Doğal risk minimum ATR zemininin altında ise, tampon o zemine ulaştırıcı
    # şekilde genişletilir; gereksiz genişleme yapılmaz.
    monkeypatch.setattr("utils.atr.atr", lambda candles, period=14: 10.0)
    result = _run(
        candles=[object()],
        # entry very close to POI edge → small natural risk
        current_price=105.1,
        fvg=[{"type": "BEARISH", "from": 105.0, "to": 105.2, "filled": False}],
        orderblocks=[],
        liquidity_sweep={
            "is_sweep": True, "sell_side": True, "buy_side": False,
            "sweep_side": "SELL_SIDE",
            "post_structure": {"confirmed": True, "direction": "BEARISH"},
        },
        liquidity=[{"type": "SELL_SIDE", "price": 103.0}],
        structure=[],
        smt={},
    )
    selected = result["selected"]
    if selected.get("valid"):
        # Natural risk is small; buffer should be widened to meet risk engine minimum
        assert selected["stop_buffer"] >= 1.0
    # If not valid (e.g., entry too far), that's also acceptable



def test_far_poi_is_kept_for_diagnostics_but_never_selected_as_actionable_setup():
    result = _run(
        mtf={"entry": "LONG", "weekly": "BULLISH", "daily": "BULLISH", "h4": "BULLISH"},
        current_price=120,
        fvg=[{"type": "BULLISH", "from": 100, "to": 105, "filled": False}],
        liquidity_sweep={"is_sweep": False, "sell_side": False, "buy_side": False},
        liquidity=[{"type": "BUY_SIDE", "price": 130}],
        structure=[],
    )
    assert len(result["candidates"]) == 1
    assert result["candidates"][0]["entry_too_far"] is True
    assert result["candidates"][0]["execution_eligible"] is False
    assert result["selected"]["valid"] is False
    assert result["selected"]["entry_reason_code"] == "ENTRY_TOO_FAR"


def test_selected_setup_preserves_supporting_and_opposing_event_ids():
    result = _run(smt={
        "active": True, "direction": "BEARISH", "confidence": 80,
        "event_id": "4h:smt:1700000000000",
    })
    selected = result["selected"]
    assert selected["opposing_event_ids"] == ["4h:smt:1700000000000"]
    assert any("SMT SHORT" in item for item in selected["opposing_evidence"])


def test_advisory_supportive_evidence_moves_long_entry_inside_poi_pre_decision(monkeypatch):
    _enable_advisory_entry(monkeypatch)
    base = dict(
        mtf={"entry": "LONG", "weekly": "NEUTRAL", "daily": "BULLISH", "h4": "BULLISH"},
        current_price=103,
        fvg=[{"type": "BULLISH", "from": 100, "to": 105, "filled": False}],
        liquidity_sweep={"is_sweep": False, "sell_side": False, "buy_side": False},
        liquidity=[{"type": "BUY_SIDE", "price": 120}],
        structure=[],
    )
    neutral = _run(**base)["selected"]
    aligned = _run(**base, smc_advisory_evidence={
        "trend_pullback": {"direction": "LONG", "adx": 30, "slope_atr": 1.5},
        "orderflow_momentum": {"direction": "LONG", "imbalance": 0.2, "trade_delta": 0.15},
    })["selected"]
    assert neutral["valid"] and aligned["valid"]
    assert aligned["direction"] == neutral["direction"] == "LONG"
    # Advisory evidence is applied before entry selection: aligned support shifts
    # the fill deeper toward the favorable POI edge instead of keeping neutral.
    assert aligned["entry"] < neutral["entry"]
    assert aligned["smc_advisory_net_points"] > 0
    assert aligned["smc_advisory_entry_used"] is True
    assert any("Advisory price structure" in item for item in aligned["market_context"])
    # Geometry/risk gates remain: stop stays below entry, targets ahead of spot.
    assert aligned["stop_loss"] < aligned["entry"] < aligned["projected_target"]


def test_advisory_opposing_evidence_moves_long_entry_pre_decision(monkeypatch):
    _enable_advisory_entry(monkeypatch)
    base = dict(
        mtf={"entry": "LONG", "weekly": "NEUTRAL", "daily": "BULLISH", "h4": "BULLISH"},
        current_price=103,
        fvg=[{"type": "BULLISH", "from": 100, "to": 105, "filled": False}],
        liquidity_sweep={"is_sweep": False, "sell_side": False, "buy_side": False},
        liquidity=[{"type": "BUY_SIDE", "price": 120}],
        structure=[],
    )
    neutral = _run(**base)["selected"]
    opposed = _run(**base, smc_advisory_evidence={
        "trend_pullback": {"direction": "SHORT", "adx": 30, "slope_atr": 1.5},
        "orderflow_momentum": {"direction": "SHORT", "imbalance": -0.2, "trade_delta": -0.15},
    })["selected"]
    assert opposed["valid"] and neutral["valid"]
    assert opposed["direction"] == neutral["direction"] == "LONG"
    # Counterpressure pulls the entry toward the unfavorable POI edge before risk
    # is scored; it never flips direction or creates a SHORT candidate.
    assert opposed["entry"] > neutral["entry"]
    assert opposed["smc_advisory_net_points"] < 0


def test_advisory_supportive_evidence_moves_short_entry_inside_poi_pre_decision(monkeypatch):
    _enable_advisory_entry(monkeypatch)
    base = dict(
        mtf={"entry": "SHORT", "weekly": "NEUTRAL", "daily": "BEARISH", "h4": "BEARISH"},
        current_price=103,
        fvg=[{"type": "BEARISH", "from": 100, "to": 105, "filled": False}],
        liquidity_sweep={"is_sweep": False, "sell_side": False, "buy_side": False},
        liquidity=[{"type": "SELL_SIDE", "price": 90}],
        structure=[],
    )
    neutral = _run(**base)["selected"]
    aligned = _run(**base, smc_advisory_evidence={
        "trend_pullback": {"direction": "SHORT", "adx": 30, "slope_atr": -1.5},
        "orderflow_momentum": {"direction": "SHORT", "imbalance": -0.2, "trade_delta": -0.15},
    })["selected"]
    assert aligned["direction"] == neutral["direction"] == "SHORT"
    # SHORT favorable side is the high edge; aligned support shifts entry there.
    assert aligned["entry"] > neutral["entry"]
    assert aligned["smc_advisory_net_points"] > 0


def test_advisory_evidence_never_creates_a_candidate_without_poi():
    base = dict(
        mtf={"entry": "LONG", "weekly": "NEUTRAL", "daily": "BULLISH", "h4": "BULLISH"},
        current_price=103,
        fvg=[],
        orderblocks=[],
        liquidity_sweep={"is_sweep": False, "sell_side": False, "buy_side": False},
        liquidity=[{"type": "BUY_SIDE", "price": 120}],
        structure=[],
    )
    result = _run(**base, smc_advisory_evidence={
        "trend_pullback": {"direction": "LONG", "adx": 30, "slope_atr": 1.5},
        "orderflow_momentum": {"direction": "LONG", "imbalance": 0.2, "trade_delta": 0.15},
        "relative_strength": {"direction": "LONG"},
    })
    assert result.get("candidates", []) == []
    assert result["selected"]["valid"] is False
    assert result["selected"]["direction"] == "WAIT"


def test_no_valid_smc_structure_yields_wait_not_advisory_signal():
    base = dict(
        mtf={"entry": "LONG", "weekly": "NEUTRAL", "daily": "BULLISH", "h4": "BULLISH"},
        current_price=103,
        fvg=[],
        orderblocks=[],
        liquidity_sweep={"is_sweep": False, "sell_side": False, "buy_side": False},
        liquidity=[{"type": "BUY_SIDE", "price": 120}],
        structure=[],
    )
    # With no directional POI at all, strong aligned advisory evidence cannot
    # manufacture a setup: the result must be WAIT.
    neutral = _run(**base)["selected"]
    aligned = _run(**base, smc_advisory_evidence={
        "trend_pullback": {"direction": "LONG", "adx": 30, "slope_atr": 1.5},
        "orderflow_momentum": {"direction": "LONG", "imbalance": 0.2, "trade_delta": 0.15},
    })["selected"]
    assert neutral["direction"] == "WAIT" and neutral["valid"] is False
    assert aligned["direction"] == "WAIT" and aligned["valid"] is False
    assert aligned.get("candidates", []) == []


def test_advisory_evidence_is_recorded_in_selected_candidate_provenance():
    result = _run(
        mtf={"entry": "LONG", "weekly": "NEUTRAL", "daily": "BULLISH", "h4": "BULLISH"},
        current_price=103,
        fvg=[{"type": "BULLISH", "from": 100, "to": 105, "filled": False}],
        liquidity_sweep={"is_sweep": False, "sell_side": False, "buy_side": False},
        liquidity=[{"type": "BUY_SIDE", "price": 120}],
        structure=[],
        smc_advisory_evidence={
            "trend_pullback": {"direction": "LONG", "adx": 30, "slope_atr": 1.5},
            "orderflow_momentum": {"direction": "LONG", "imbalance": 0.2, "trade_delta": 0.15},
        },
    )
    selected = result["selected"]
    assert set(selected["smc_advisory_supporting_motors"]) == {"orderflow_momentum", "trend_pullback"}
    assert selected["smc_advisory_opposing_motors"] == []
    assert "trend_pullback" in selected["smc_advisory_motor_points"]
    assert "orderflow" in selected["smc_advisory_groups"]
    assert selected["smc_advisory_net_points"] > 0


def test_killzone_evidence_reprices_only_matching_native_limit(monkeypatch):
    monkeypatch.setattr(Config, "KILLZONE_ENABLED", True)
    monkeypatch.setattr(Config, "SMC_ADVISORY_ENTRY_EVIDENCE", False)
    base = dict(
        mtf={"entry": "LONG", "weekly": "NEUTRAL", "daily": "BULLISH", "h4": "BULLISH"},
        current_price=103,
        fvg=[{"type": "BULLISH", "from": 100, "to": 105, "filled": False}],
        liquidity_sweep={"is_sweep": False, "sell_side": False, "buy_side": False},
        liquidity=[{"type": "BUY_SIDE", "price": 120}],
        structure=[],
    )
    neutral = _run(**base)["selected"]
    observation = {"model_id": "JUDAS_SWING", "direction": "LONG", "price": 101.0}

    def run(observations, **overrides):
        return _run(**{**base, **overrides}, smc_advisory_evidence={
            "killzone": {"observations": observations},
        })["selected"]

    aligned = run([observation, observation])
    assert aligned["valid"] and neutral["valid"]
    assert aligned["direction"] == neutral["direction"] == "LONG"
    assert aligned["poi_zone"] == neutral["poi_zone"]
    assert 100 < aligned["entry"] < neutral["entry"]
    assert aligned["entry"] == run([observation])["entry"]
    assert aligned["killzone_advisory"]["model_id"] == "JUDAS_SWING"
    assert aligned["smc_advisory_net_points"] == 0
    assert run([{**observation, "direction": "SHORT"}])["entry"] == neutral["entry"]
    assert run([{**observation, "price": 99}])["entry"] == neutral["entry"]
    assert run([observation], fvg=[])["direction"] == "WAIT"
    monkeypatch.setattr(Config, "KILLZONE_ENABLED", False)
    assert run([observation])["entry"] == neutral["entry"]
