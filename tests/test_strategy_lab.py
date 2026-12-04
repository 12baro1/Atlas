import pytest

from strategy_lab import SevenStrategyLab, _valid_plan


class Candle:
    def __init__(self, open_, high, low, close, volume=100.0):
        self.open = open_
        self.high = high
        self.low = low
        self.close = close
        self.volume = volume


def test_lab_reports_five_trade_strategies_and_two_specialists():
    report = SevenStrategyLab().analyze({"symbol": "BTC/USDT:USDT", "15m": [], "1h": [], "4h": []})

    assert len(report["strategies"]) == 5
    assert {item["strategy_id"] for item in report["strategies"]} == {
        "trend_pullback", "volatility_breakout", "mean_reversion",
        "orderflow_momentum", "smc",
    }
    assert report["selected"] is None
    assert report["performance_status"] == "OBSERVATIONAL_ONLY_NOT_AN_ELIGIBILITY_GATE"


def test_plan_rejects_wrong_side_or_non_finite_geometry():
    candles = [Candle(100, 101, 99, 100)]
    assert _valid_plan("LONG", 100, 101, 1, candles, "trend_pullback", 70) is None
    assert _valid_plan("SHORT", 100, 99, 1, candles, "trend_pullback", 70) is None
    assert _valid_plan("LONG", float("nan"), 98, 1, candles, "trend_pullback", 70) is None


def test_plan_does_not_invent_targets_when_structure_is_missing():
    candles = [Candle(100, 101, 99, 100)]
    assert _valid_plan("LONG", 100, 98, 1, candles, "trend_pullback", 70) is None
    assert _valid_plan("SHORT", 100, 102, 1, candles, "trend_pullback", 70) is None


def test_lab_isolates_strategy_errors_and_keeps_full_registry(monkeypatch):
    import strategy_lab

    monkeypatch.setattr(strategy_lab, "_trend_pullback", lambda data: (_ for _ in ()).throw(RuntimeError("boom")))
    report = SevenStrategyLab().analyze({"symbol": "ETH/USDT:USDT"})

    trend = next(item for item in report["strategies"] if item["strategy_id"] == "trend_pullback")
    assert trend["status"] == "ERROR"
    assert len(report["strategies"]) == 5


def test_smc_is_kept_as_independent_trade_strategy(monkeypatch):
    import strategy_lab

    smc_plan = {
        "status": "CANDIDATE", "strategy_id": "smc",
        "strategy": strategy_lab.STRATEGY_NAMES["smc"], "direction": "LONG",
        "entry_type": "LIMIT", "entry": 100.0, "stop_loss": 98.0,
        "tp1": 102.0, "tp2": 104.0, "tp3": 106.0,
        "strength": 90.0, "experimental": False, "reasons": ["existing SMC"],
    }
    monkeypatch.setattr(strategy_lab, "_smc_candidate", lambda result, data=None: dict(smc_plan))
    monkeypatch.setattr(strategy_lab, "_risk_validate_candidate", lambda plan: {
        "eligible": True, "reason": None, "weighted_net_rr": 2.5,
        "risk_plan": {"final_geometry_reconciled": True, "risk_setup_valid": True,
                      "weighted_net_rr": 2.5, "weighted_rr": 2.7},
    })
    report = SevenStrategyLab().analyze({"symbol": "BTC/USDT:USDT"}, smc_result={"unchanged": True})

    smc = next(item for item in report["strategies"] if item["strategy_id"] == "smc")
    assert smc["status"] == "SELECTED"
    assert smc["entry"] == 100.0
    assert smc["experimental"] is False
    assert report["selected"] is smc


def test_selector_returns_one_original_candidate_without_mixing_levels(monkeypatch):
    import strategy_lab

    trend_plan = {
        "status": "CANDIDATE", "strategy_id": "trend_pullback",
        "strategy": strategy_lab.STRATEGY_NAMES["trend_pullback"], "direction": "SHORT",
        "entry_type": "MARKET", "entry": 200.0, "stop_loss": 204.0,
        "tp1": 192.0, "tp2": 188.0, "tp3": 184.0,
        "strength": 100.0, "experimental": True, "reasons": ["trend only"],
    }
    monkeypatch.setattr(strategy_lab, "_trend_pullback", lambda data: dict(trend_plan))
    monkeypatch.setattr(strategy_lab, "_regime", lambda data: {"label": "TREND", "trend": "BEARISH", "strength": 1.0})
    monkeypatch.setattr(strategy_lab, "_risk_validate_candidate", lambda plan: {
        "eligible": True, "reason": None, "weighted_net_rr": 2.5,
        "risk_plan": {"final_geometry_reconciled": True, "risk_setup_valid": True,
                      "weighted_net_rr": 2.5, "weighted_rr": 2.7},
    })
    validated = {
        "trend_pullback": {
            "is_trades": 120, "is_expectancy_r": 0.24, "is_profit_factor": 1.42,
            "is_expectancy_std_r": 0.8, "oos_trades": 40,
            "oos_expectancy_r": 0.16, "oos_profit_factor": 1.23,
        }
    }
    report = SevenStrategyLab().analyze(
        {"symbol": "ETH/USDT:USDT"}, performance_by_strategy=validated
    )

    assert report["selected"]["strategy_id"] == "trend_pullback"
    assert report["selected"]["entry"] == 200.0
    assert report["selected"]["stop_loss"] == 204.0
    assert report["selected"]["tp1"] == 192.0
    assert report["selected"]["reasons"] == ["trend only"]



def test_plan_rejects_fee_drag_that_erases_tp1_reward():
    candles = [Candle(100, 101, 99, 100)]
    # Without confirmed swing levels, fee arithmetic cannot justify fabricated targets.
    assert _valid_plan("LONG", 100, 99.99, 0.01, candles, "trend_pullback", 70) is None


def test_current_price_prefers_fresh_ticker_over_last_closed_candle():
    from strategy_lab import _current_price

    candles = [Candle(100, 102, 99, 101)]
    assert _current_price({"current_price": 103.5, "15m": candles}) == 103.5
    assert _current_price({"15m": candles}) == 101



def test_experimental_candidate_is_not_selected_without_validated_performance(monkeypatch):
    import strategy_lab

    candidate = {
        "status": "CANDIDATE", "strategy_id": "trend_pullback",
        "strategy": strategy_lab.STRATEGY_NAMES["trend_pullback"], "direction": "LONG",
        "entry_type": "MARKET", "entry": 100.0, "stop_loss": 98.0,
        "tp1": 102.5, "tp2": 104.0, "tp3": 106.0,
        "strength": 99.0, "experimental": True, "reasons": ["synthetic"],
    }
    monkeypatch.setattr(strategy_lab, "_trend_pullback", lambda data: dict(candidate))
    monkeypatch.setattr(strategy_lab, "_regime", lambda data: {"label": "TREND", "trend": "BULLISH", "strength": 1.0})
    monkeypatch.setattr(strategy_lab, "_risk_validate_candidate", lambda plan: {
        "eligible": True, "reason": None, "weighted_net_rr": 2.5,
        "risk_plan": {"final_geometry_reconciled": True, "risk_setup_valid": True,
                      "weighted_net_rr": 2.5, "weighted_rr": 2.7},
    })
    report = SevenStrategyLab().analyze({"symbol": "BTC/USDT:USDT"})

    assert report["candidate_count"] == 1
    assert report["selected"]["strategy_id"] == "trend_pullback"
    assert report["validated_candidate_count"] == 1
    trend = next(item for item in report["strategies"] if item["strategy_id"] == "trend_pullback")
    assert trend["status"] == "SELECTED"
    assert report["diagnostics"]["selected_strategy_id"] == "trend_pullback"



def test_plan_uses_real_swing_invalidation_and_three_opposing_liquidity_levels():
    highs = [101, 102, 103, 105, 103, 102, 104, 105, 108, 106, 105, 107, 108, 111, 109, 108, 107]
    lows = [99, 98, 99, 99, 97, 99, 99, 98, 99, 99, 98, 99, 99, 98, 99, 99, 98]
    candles = [Candle(100, high, low, 101) for high, low in zip(highs, lows)]
    plan = _valid_plan("LONG", 100, 98, 1, candles, "trend_pullback", 70)

    assert plan is not None
    assert plan["stop_model"] == "CONFIRMED_SWING_INVALIDATION_ATR_BUFFER"
    assert plan["target_model"] == "CONFIRMED_OPPOSING_SWING_LIQUIDITY"
    assert plan["stop_loss"] < 98
    assert plan["tp1"] == 105
    assert plan["tp2"] == 108
    assert plan["tp3"] == 111
    assert plan["rr_tp1"] > 1.25

    short_highs = [201, 202, 203, 205, 203, 202, 204, 205, 208, 206, 205, 207, 208, 211, 209, 208, 207]
    short_lows = [199, 198, 199, 190, 197, 198, 196, 195, 185, 194, 195, 193, 192, 180, 193, 194, 195]
    short_candles = [Candle(200, high, low, 199) for high, low in zip(short_highs, short_lows)]
    # The two closer highs were pierced. The remaining stop makes 190 too close.
    assert _valid_plan("SHORT", 200, 202, 1, short_candles, "trend_pullback", 70) is None

    short_lows[3] = 186
    short_candles = [Candle(200, high, low, 199) for high, low in zip(short_highs, short_lows)]
    short_plan = _valid_plan("SHORT", 200, 202, 1, short_candles, "trend_pullback", 70)

    assert short_plan is not None
    assert short_plan["stop_loss"] == pytest.approx(211.05)
    assert short_plan["tp3"] < short_plan["tp2"] < short_plan["tp1"] < 200 < short_plan["stop_loss"]
    assert short_plan["stop_model"] == "CONFIRMED_SWING_INVALIDATION_ATR_BUFFER"
    assert short_plan["target_model"] == "CONFIRMED_OPPOSING_SWING_LIQUIDITY"


def test_structural_plan_ignores_synthetic_stop_distance_and_uses_higher_timeframe_levels():
    from strategy_lab import _structure_candle_sets

    local = [
        Candle(100, high, low, 100)
        for high, low in zip(
            [101, 102, 103, 105, 103, 102, 104, 105, 108, 106, 105, 107, 108, 109, 109, 108, 107],
            [99, 98, 99, 99, 97, 99, 99, 98, 99, 99, 98, 99, 99, 98, 99, 99, 98],
        )
    ]
    higher = [
        Candle(100, high, low, 100)
        for high, low in zip(
            [112, 113, 114, 118, 114, 113, 115, 116, 121, 117, 116, 119, 120, 125, 122, 121, 120],
            [99, 98, 99, 99, 97, 99, 99, 98, 99, 99, 98, 99, 99, 98, 99, 99, 98],
        )
    ]
    structure = _structure_candle_sets({"15m": local, "4h": higher})
    assert structure == [local, higher]

    near_stop = _valid_plan("LONG", 100, 98, 1, local, "trend_pullback", 70, structure_candles=structure)
    far_stop = _valid_plan("LONG", 100, 90, 1, local, "trend_pullback", 70, structure_candles=structure)
    assert near_stop is not None and far_stop is not None
    assert near_stop["stop_loss"] == far_stop["stop_loss"]
    assert near_stop["tp3"] == 118


def test_plan_requires_three_real_levels_and_never_falls_back_to_r_multiples():
    highs = [101, 102, 103, 105, 103, 102, 104, 105, 108, 106, 105]
    lows = [99, 98, 99, 99, 97, 99, 99, 98, 99, 99, 98]
    candles = [Candle(100, high, low, 100) for high, low in zip(highs, lows)]
    assert _valid_plan("LONG", 100, 98, 1, candles, "trend_pullback", 70) is None



def test_diagnostics_report_every_strategy_and_status_counts():
    report = SevenStrategyLab().analyze({"symbol": "BTC/USDT:USDT", "15m": [], "1h": [], "4h": []})

    diagnostics = report["diagnostics"]
    assert diagnostics["strategy_count"] == 5
    assert diagnostics["candidate_count"] == 0
    assert diagnostics["validated_candidate_count"] == 0
    assert diagnostics["selected_strategy_id"] is None
    assert len(diagnostics["strategies"]) == 5
    assert diagnostics["status_counts"] == {
        "INSUFFICIENT_HISTORY": 3,
        "MISSING_DATA": 2,
    }
    by_id = {item["strategy_id"]: item for item in report["strategies"]}
    assert report["specialist_evidence"]["liquidation_cascade"]["setup_generation"] is False
    assert "orderbook" in by_id["orderflow_momentum"]["reason"]
    assert report["specialist_evidence"]["relative_strength"]["setup_generation"] is False


def test_risk_rejection_is_visible_in_strategy_diagnostics(monkeypatch):
    import strategy_lab

    candidate = {
        "status": "CANDIDATE", "strategy_id": "trend_pullback",
        "strategy": strategy_lab.STRATEGY_NAMES["trend_pullback"], "direction": "LONG",
        "entry_type": "MARKET", "entry": 100.0, "stop_loss": 98.0,
        "tp1": 102.5, "tp2": 104.0, "tp3": 106.0,
        "strength": 99.0, "experimental": True, "reasons": ["test"],
    }
    monkeypatch.setattr(strategy_lab, "_trend_pullback", lambda data: dict(candidate))
    monkeypatch.setattr(strategy_lab, "_regime", lambda data: {"label": "TREND", "trend": "BULLISH", "strength": 1.0})
    monkeypatch.setattr(strategy_lab, "_risk_validate_candidate", lambda plan: {
        "eligible": False, "reason": "TEST_STOP_COST_REJECT", "weighted_net_rr": 0.5, "risk_plan": None
    })

    report = SevenStrategyLab().analyze({"symbol": "BTC/USDT:USDT"})
    trend = next(item for item in report["strategies"] if item["strategy_id"] == "trend_pullback")

    assert trend["status"] == "BLOCKED_COMMON_FILTER"
    assert trend["rejection_stage"] == "COMMON_FILTER"
    assert trend["rejection_reasons"] == ["TEST_STOP_COST_REJECT"]
    assert report["diagnostics"]["rejection_stage_counts"]["COMMON_FILTER"] == 1
    assert report["diagnostics"]["rejection_stage_counts"]["STRATEGY_GENERATOR"] >= 1


def test_smc_raw_setup_is_not_suppressed_by_legacy_decision_filters():
    import strategy_lab

    raw = {
        "analysis": {
            "entry": {
                "direction": "LONG", "entry_type": "LIMIT", "entry": 100.0,
                "stop_loss": 98.0, "valid": False,
                "setup_reasoning": {"thesis": "4H CHoCH + OTE + FVG"},
            },
            "setup_quality": {"score": 88},
            "smc_h4_structure": [{"choch": True, "direction": "BULLISH"}],
            "smc_orderblocks": [{"type": "BULLISH", "low": 98.0, "high": 102.0, "mitigated": False}],
            "smc_fvg": [{"type": "BULLISH", "from": 99.0, "to": 101.0, "filled": False}],
            "smc_ote": {"fib62": 101.0, "fib79": 99.5},
        },
        "risk": {
            "entry": 100.0, "stop_loss": 98.0,
            "tp1": 104.0, "tp2": 106.0, "tp3": 108.0,
            "atr": 1.5, "partial_exit_weights": {"tp1": 0.5, "tp2": 0.3, "tp3": 0.2},
        },
        "dynamic_tp": {"tp1": 104.0, "tp2": 106.0, "tp3": 108.0},
        "signal": {"signal": "WAIT", "confidence": 88},
        "decision": {"action": "SKIP", "reason": "legacy filter rejected"},
    }

    candidate = strategy_lab._smc_candidate(raw)

    assert candidate is not None
    assert candidate["strategy_id"] == "smc"
    assert candidate["direction"] == "LONG"
    assert candidate["entry"] == 100.0
    assert candidate["status"] == "RAW_SETUP"
    assert "4H CHoCH + OTE + FVG" in candidate["reasons"]


def test_execution_distance_gate_is_shared_and_preserves_far_limit_plans(monkeypatch):
    import strategy_lab

    market_plan = {
        "direction": "LONG", "entry_type": "MARKET", "entry": 100.0,
        "stop_loss": 98.0, "tp1": 109.0, "tp2": 112.0, "tp3": 115.0,
        "strength": 80.0, "reasons": ["test"],
    }
    monkeypatch.setattr(strategy_lab, "_trend_pullback", lambda data: dict(market_plan))
    monkeypatch.setattr(strategy_lab, "_risk_validate_candidate", lambda plan: {
        "eligible": True, "reason": None, "weighted_net_rr": 2.5,
        "risk_plan": {"final_geometry_reconciled": True, "risk_setup_valid": True,
                      "weighted_net_rr": 2.5, "weighted_rr": 2.7},
    })
    report = SevenStrategyLab().analyze({"symbol": "BTC/USDT:USDT", "current_price": 107.0})
    trend = next(item for item in report["strategies"] if item["strategy_id"] == "trend_pullback")
    assert trend["status"] == "BLOCKED_COMMON_FILTER"
    assert trend["rejection_reasons"] == ["MARKET_ENTRY_TOO_FAR"]

    limit_plan = dict(market_plan, entry_type="LIMIT")
    monkeypatch.setattr(strategy_lab, "_trend_pullback", lambda data: dict(limit_plan))
    report = SevenStrategyLab().analyze({"symbol": "BTC/USDT:USDT", "current_price": 107.0})
    trend = next(item for item in report["strategies"] if item["strategy_id"] == "trend_pullback")
    assert trend["status"] == "SELECTED"
    assert trend["entry_type"] == "LIMIT"



def test_diagnostics_distinguish_missing_live_inputs_from_pattern_mismatch():
    from strategy_lab import SevenStrategyLab

    report = SevenStrategyLab().analyze({
        "symbol": "BTC/USDT:USDT",
        "15m": [Candle(100, 101, 99, 100) for _ in range(40)],
        "1h": [Candle(100, 101, 99, 100) for _ in range(60)],
        "4h": [Candle(100, 101, 99, 100) for _ in range(80)],
        "open_interest": [1000.0],
        "open_interest_timestamps_ms": [],
        "recent_trades": [],
        "orderbook": None,
        "correlation_universe": {},
    })
    by_id = {item["strategy_id"]: item for item in report["strategies"]}

    assert report["specialist_evidence"]["liquidation_cascade"]["state"] == "UNAVAILABLE"
    assert report["specialist_evidence"]["liquidation_cascade"]["setup_generation"] is False
    assert by_id["orderflow_momentum"]["status"] == "MISSING_DATA"
    assert report["specialist_evidence"]["relative_strength"]["state"] == "INSUFFICIENT_HISTORY"

def test_strategy_evidence_helpers_are_scale_invariant_and_directional():
    import strategy_lab

    candle = Candle(100.0, 110.0, 98.0, 108.0, volume=150.0)
    quality = strategy_lab._candle_quality(candle)
    assert quality["direction"] == "BULLISH"
    assert quality["body_ratio"] == 8.0 / 12.0
    assert quality["close_location"] == 10.0 / 12.0
    assert quality["lower_wick_ratio"] == 2.0 / 12.0

    history = [Candle(100.0, 101.0, 99.0, 100.0, volume=100.0) for _ in range(20)]
    history.append(Candle(100.0, 102.0, 99.5, 101.5, volume=150.0))
    assert strategy_lab._relative_volume(history, 20) == 1.5


def test_directional_movement_and_efficiency_ratio_measure_trend_quality():
    import strategy_lab

    rising = [
        Candle(100.0 + i, 101.0 + i, 99.5 + i, 100.5 + i)
        for i in range(20)
    ]
    dmi = strategy_lab._directional_movement(rising, period=14)
    assert dmi is not None
    assert dmi["plus_di"] > dmi["minus_di"]
    assert strategy_lab._efficiency_ratio([float(i) for i in range(25)], 20) == 1.0

def test_market_regime_requires_trend_strength_and_directional_efficiency():
    import strategy_lab

    rising = [
        Candle(100.0 + i, 101.5 + i, 99.5 + i, 101.0 + i, volume=100.0)
        for i in range(80)
    ]
    regime = strategy_lab._regime({"4h": rising})
    assert regime["label"] == "TREND"
    assert regime["trend"] == "BULLISH"
    assert regime["adx"] >= 18.0
    assert regime["efficiency_ratio"] >= 0.25




def test_directional_movement_uses_wilder_recursive_smoothing():
    import strategy_lab

    candles = []
    price = 100.0
    for index in range(40):
        opened = price
        close = price + (1.0 if index < 20 else 0.2)
        candles.append(Candle(opened, close + 0.5, opened - 0.2, close))
        price = close

    result = strategy_lab._directional_movement(candles, period=14)
    assert result is not None
    assert result["method"] == "WILDER_SMOOTHED"
    assert result["period"] == 14
    assert result["plus_di"] > result["minus_di"]


def test_structural_geometry_rejects_malformed_ohlc_bars():
    import strategy_lab

    malformed = [
        Candle(100.0, 99.0, 98.0, 98.5),  # open above high
        Candle(100.0, 102.0, 101.0, 100.5),  # close below low
        Candle(100.0, 102.0, 103.0, 101.0),  # high below low
    ]
    for candle in malformed:
        assert strategy_lab._valid_ohlc(candle) is False
        assert _valid_plan(
            "LONG", 100.0, 98.0, 1.0, [candle],
            "trend_pullback", 70.0,
        ) is None


def test_structural_geometry_accepts_well_formed_ohlc_bars():
    import strategy_lab

    assert strategy_lab._valid_ohlc(Candle(100.0, 103.0, 98.0, 102.0)) is True



def test_atr_uses_wilder_smoothing_across_full_history():
    import strategy_lab

    candles = []
    close = 100.0
    for index in range(25):
        opened = close
        close += 1.0 if index < 15 else 0.0
        candles.append(Candle(opened, max(opened, close) + 1.0,
                              min(opened, close) - 1.0, close))
    actual = strategy_lab._atr(candles, period=14)
    ranges = [
        max(
            candle.high - candle.low,
            abs(candle.high - previous.close),
            abs(candle.low - previous.close),
        )
        for previous, candle in zip(candles[:-1], candles[1:])
    ]
    expected = sum(ranges[:14]) / 14
    for current in ranges[14:]:
        expected = (expected * 13 + current) / 14
    assert actual == expected


def test_rsi_uses_wilder_smoothing_and_handles_flat_series():
    import strategy_lab

    values = [100.0]
    for index in range(30):
        values.append(values[-1] + (2.0 if index < 14 else -0.5))
    actual = strategy_lab._rsi(values, period=14)
    gains = [max(right - left, 0.0) for left, right in zip(values, values[1:])]
    losses = [max(left - right, 0.0) for left, right in zip(values, values[1:])]
    avg_gain = sum(gains[:14]) / 14
    avg_loss = sum(losses[:14]) / 14
    for index in range(14, len(gains)):
        avg_gain = (avg_gain * 13 + gains[index]) / 14
        avg_loss = (avg_loss * 13 + losses[index]) / 14
    expected = 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)
    assert actual == expected
    assert strategy_lab._rsi([10.0] * 20, period=14) == 50.0



def test_adx_uses_wilder_smoothing_and_rejects_invalid_period():
    import strategy_lab

    candles = []
    price = 100.0
    for index in range(80):
        step = 1.0 if index < 30 else (0.25 if index % 3 else -0.1)
        opened = price
        close = price + step
        candles.append(Candle(opened, max(opened, close) + 0.5,
                              min(opened, close) - 0.5, close, volume=100.0))
        price = close

    result = strategy_lab._adx(candles, period=14)
    assert result is not None
    assert 0.0 <= result <= 100.0
    assert strategy_lab._adx(candles, period=0) is None
    assert strategy_lab._adx(candles[:28], period=14) is None


def test_close_series_fails_closed_instead_of_compressing_bad_candles():
    import strategy_lab

    valid = Candle(100.0, 102.0, 99.0, 101.0, volume=100.0)
    malformed = Candle(100.0, 99.0, 98.0, 98.5, volume=100.0)
    assert strategy_lab._series([valid, malformed]) == []
    assert strategy_lab._series([valid, valid]) == [101.0, 101.0]


def test_extracted_strategy_packages_are_the_live_generators():
    from strategies.trend import generate as trend_generate
    from strategies.breakout import generate as breakout_generate
    from strategies.mean_reversion import generate as mean_reversion_generate
    from strategies.orderflow.strategy import generate as orderflow_generate
    from strategies.liquidation.strategy import generate as liquidation_generate
    from strategies.relative_strength.strategy import generate as relative_strength_generate
    from strategies.smc.strategy import generate as smc_generate
    import strategy_lab

    assert strategy_lab._trend_pullback({}) is None
    assert strategy_lab._volatility_breakout({}) is None
    assert strategy_lab._mean_reversion({}, {"label": "UNKNOWN"}) is None
    assert trend_generate({}) is None
    assert breakout_generate({}) is None
    assert mean_reversion_generate({}, {"label": "UNKNOWN"}) is None
    assert strategy_lab._orderflow_momentum({}) is None
    assert strategy_lab._liquidation_cascade({}) is None
    assert strategy_lab._relative_strength({}) is None
    assert strategy_lab._smc_candidate({}) is None
    assert orderflow_generate({}) is None
    assert liquidation_generate({}) is None
    assert relative_strength_generate({}) is None
    assert smc_generate({}) is None


def test_seven_strategy_selector_uses_injected_decision_engine_once(monkeypatch):
    import strategy_lab

    class RecordingDecisionEngine:
        def __init__(self):
            self.calls = []

        def select_strategy_candidate(self, candidates):
            self.calls.append(list(candidates))
            return max(candidates, key=lambda item: item["estimated_net_rr"])

    decision_engine = RecordingDecisionEngine()
    plan = {
        "direction": "LONG", "entry_type": "LIMIT", "entry": 100.0,
        "stop_loss": 98.0, "tp1": 104.0, "tp2": 106.0, "tp3": 108.0,
        "strength": 80.0, "reasons": ["test"],
    }
    monkeypatch.setattr(strategy_lab, "_trend_pullback", lambda data: dict(plan))
    monkeypatch.setattr(strategy_lab, "_risk_validate_candidate", lambda candidate: {
        "eligible": True, "reason": None, "weighted_net_rr": 2.5,
        "risk_plan": {"final_geometry_reconciled": True, "risk_setup_valid": True,
                      "weighted_net_rr": 2.5, "weighted_rr": 2.7},
    })

    lab = strategy_lab.SevenStrategyLab(decision_engine=decision_engine)
    report = lab.analyze({"symbol": "BTC/USDT:USDT", "current_price": 101.0})

    assert len(decision_engine.calls) == 1
    assert len(decision_engine.calls[0]) == 1
    assert decision_engine.calls[0][0]["strategy_id"] == "trend_pullback"
    assert report["selected"]["strategy_id"] == "trend_pullback"


def test_decision_engine_selects_only_common_filter_passed_candidates():
    from decision_engine import DecisionEngine

    engine = DecisionEngine()
    blocked = {
        "strategy_id": "blocked", "status": "BLOCKED_COMMON_FILTER",
        "estimated_net_rr": 99.0, "strength": 100.0, "regime_fit": 1.0,
    }
    first = {
        "strategy_id": "trend", "status": "FILTERED_SETUP",
        "estimated_net_rr": 2.1, "strength": 90.0, "regime_fit": 0.9,
    }
    second = {
        "strategy_id": "smc", "status": "FILTERED_SETUP",
        "estimated_net_rr": 2.4, "strength": 70.0, "regime_fit": 0.8,
    }

    assert engine.select_strategy_candidate([blocked, first, second]) is first
    assert engine.select_strategy_candidate([blocked]) is None


def test_each_strategy_reports_its_own_market_input_availability():
    report = SevenStrategyLab().analyze({
        "symbol": "BTC/USDT:USDT",
        "15m": [Candle(100, 101, 99, 100) for _ in range(25)],
        "1h": [Candle(100, 101, 99, 100) for _ in range(30)],
        "4h": [Candle(100, 101, 99, 100) for _ in range(60)],
        "open_interest": [1000.0],
        "open_interest_timestamps_ms": [1_700_000_000_000],
        "funding_rate": [0.0001],
        "funding_rate_timestamps_ms": [1_700_000_000_000],
        "snapshot_timestamp_ms": 1_700_000_000_000,
    })
    by_id = {item["strategy_id"]: item for item in report["strategies"]}

    assert by_id["trend_pullback"]["data_usage"]["generator_inputs"]["4h"] == "AVAILABLE"
    assert by_id["orderflow_momentum"]["data_usage"]["generator_inputs"]["orderbook"] == "UNAVAILABLE"
    assert report["specialist_evidence"]["liquidation_cascade"]["data_usage"]["generator_inputs"]["open_interest_timestamps_ms"] == "INSUFFICIENT_HISTORY"
    assert report["specialist_evidence"]["relative_strength"]["data_usage"]["generator_inputs"]["correlation_universe"] == "UNAVAILABLE"
    assert all("shared_source_status" in item["data_usage"] for item in report["strategies"])
    assert any(
        "Executed footprint" in feature
        for feature in by_id["orderflow_momentum"]["data_usage"]["analysis_features"]
    )
    assert any(
        "sector-peer returns" in feature
        for feature in report["specialist_evidence"]["relative_strength"]["data_usage"]["analysis_features"]
    )


def test_liquidation_strategy_rejects_stale_shared_oi_evidence(monkeypatch):
    from strategies.liquidation import strategy as liquidation
    from strategies.liquidation.strategy import generate

    monkeypatch.setattr(liquidation, "_atr", lambda _candles: 1.0)
    now = 1_700_000_000_000
    data = {
        "1h": [Candle(100, 102, 98, 101) for _ in range(21)],
        "open_interest": [1000.0, 970.0],
        "open_interest_timestamps_ms": [now - 3_600_000, now - 1_800_000],
        "snapshot_timestamp_ms": now,
        "shared_market_evidence": {
            "open_interest": {"state": "STALE", "count": 2, "change_pct": -3.0},
        },
    }

    assert generate(data) is None


def test_raw_strategy_setup_reaches_common_filter_before_geometry():
    import strategy_lab

    raw = strategy_lab._raw_candidate(
        "LONG", 100.0, 98.0, 1.0, "trend_pullback", 75.0,
    )
    assert raw is not None
    assert raw["status"] == "RAW_SETUP"
    assert "stop_loss" not in raw
    assert not any(key in raw for key in ("tp1", "tp2", "tp3"))

    from strategy_lab import _finalize_candidate_geometry
    reason = _finalize_candidate_geometry(dict(raw), [])
    assert reason == "INVALID_OHLC_IN_STRUCTURE_DATA"


def test_strategy_native_setup_is_counted_before_common_geometry_rejection(monkeypatch):
    import strategy_lab

    raw = strategy_lab._raw_candidate(
        "LONG", 100.0, 98.0, 1.0, "trend_pullback", 75.0,
    )
    monkeypatch.setattr(strategy_lab, "_trend_pullback", lambda data: dict(raw))
    monkeypatch.setattr(strategy_lab, "_regime", lambda data: {
        "label": "TREND", "trend": "BULLISH", "strength": 1.0,
    })
    report = SevenStrategyLab().analyze({"symbol": "BTC/USDT:USDT"})

    trend = next(item for item in report["strategies"] if item["strategy_id"] == "trend_pullback")
    assert report["candidate_count"] == 1
    assert report["validated_candidate_count"] == 0
    assert trend["status"] == "BLOCKED_COMMON_FILTER"
    assert trend["rejection_stage"] == "COMMON_FILTER"
    assert trend["rejection_reasons"] == ["INVALID_OHLC_IN_STRUCTURE_DATA"]
    usage = next(item for item in report["data_usage"] if item["strategy_id"] == "trend_pullback")
    assert usage["setup_produced"] is True
    assert usage["common_filter_result"] == "REJECTED"


def test_common_filter_rejects_high_rr_plan_with_tight_volatility_stop(monkeypatch):
    import strategy_lab

    monkeypatch.setattr(strategy_lab.Config, "MIN_STOP_ATR_MULTIPLIER", 0.75)
    plan = {
        "direction": "LONG", "entry_type": "MARKET", "entry": 100.0,
        "tp1": 105.0, "tp2": 110.0, "tp3": 115.0, "atr": 2.0, "strength": 80.0,
    }
    monkeypatch.setattr(strategy_lab, "_trend_pullback", lambda data: dict(plan, stop_loss=99.5))
    monkeypatch.setattr(strategy_lab, "_relative_strength", lambda data: dict(plan, stop_loss=98.5))
    report = SevenStrategyLab().analyze(
        {"symbol": "BTC/USDT:USDT", "current_price": 100.0, "tick_size": 0.01}
    )

    trend = next(row for row in report["strategies"] if row["strategy_id"] == "trend_pullback")
    assert trend["rejection_reasons"] == ["STOP_TOO_TIGHT_FOR_ATR"]
    assert trend["rejection_stage"] == "COMMON_FILTER"
    assert report["selected"]["strategy_id"] == "relative_strength"
    assert report["selected"]["stop_loss"] == 98.5


def test_common_filter_finalizes_raw_strategy_geometry_and_selects_complete_plan(monkeypatch):
    import strategy_lab

    # Three intact targets, highest first; later rallies must not consume them.
    highs = [101, 102, 103, 111, 103, 102, 104, 105, 108, 104, 103, 102, 103, 105, 103, 102, 101]
    lows = [99, 98, 99, 99, 97, 99, 99, 98, 99, 99, 98, 99, 99, 98, 99, 99, 98]
    candles = [Candle(100, high, low, 100) for high, low in zip(highs, lows)]
    raw = strategy_lab._raw_candidate(
        "LONG", 100.0, 98.0, 1.0, "trend_pullback", 75.0,
    )
    monkeypatch.setattr(strategy_lab, "_trend_pullback", lambda data: dict(raw))
    monkeypatch.setattr(strategy_lab, "_regime", lambda data: {
        "label": "TREND", "trend": "BULLISH", "strength": 1.0,
    })
    monkeypatch.setattr(strategy_lab, "_risk_validate_candidate", lambda plan: {
        "eligible": True, "reason": None, "weighted_net_rr": 2.5,
        "risk_plan": {"final_geometry_reconciled": True, "risk_setup_valid": True,
                      "weighted_net_rr": 2.5, "weighted_rr": 2.7},
    })

    report = SevenStrategyLab().analyze({
        "symbol": "BTC/USDT:USDT", "current_price": 100.0, "15m": candles,
    })
    selected = report["selected"]
    assert selected["strategy_id"] == "trend_pullback"
    assert selected["geometry_finalized_by"] == "COMMON_FILTER"
    assert selected["stop_loss"] < selected["entry"] < selected["tp1"] < selected["tp2"] < selected["tp3"]
    assert "initial_stop_loss" not in selected


@pytest.mark.parametrize("direction", ["LONG", "SHORT"])
def test_raw_geometry_chooses_nearest_confirmed_stop_that_meets_atr_floor(direction):
    from strategy_lab import _finalize_candidate_geometry, _raw_candidate, _risk_validate_candidate

    highs = [102, 103, 110, 103, 102, 103, 112, 103, 102, 103, 114, 103, 102]
    lows = [99.8] * len(highs)
    lows[2], lows[6] = 99.6, 98.0
    if direction == "SHORT":
        highs, lows = [200 - low for low in lows], [200 - high for high in highs]
    candles = [Candle(100, high, low, 100) for high, low in zip(highs, lows)]
    raw = _raw_candidate(direction, 100, 99.5 if direction == "LONG" else 100.5,
                         1, "trend_pullback", 75)

    assert _finalize_candidate_geometry(raw, [candles]) is None
    assert raw["stop_loss"] == (97.95 if direction == "LONG" else 102.05)
    assert [raw[key] for key in ("tp1", "tp2", "tp3")] == (
        [110, 112, 114] if direction == "LONG" else [90, 88, 86]
    )
    assert _risk_validate_candidate(raw)["eligible"] is True

    # A two-bar rejection can extend beyond the nearest confirmed pivot.
    wick = 97 if direction == "LONG" else 103
    reversal = dict(raw, strategy_id="mean_reversion", rejection_extreme=wick)
    assert _finalize_candidate_geometry(reversal, [candles]) is None
    assert reversal["stop_loss"] == (96.95 if direction == "LONG" else 103.05)
    assert reversal["rr_tp1"] == round(10 / 3.05, 4)
    reversal["rejection_extreme"] = 90 if direction == "LONG" else 110
    assert _finalize_candidate_geometry(reversal, [candles]) == "NEAREST_STRUCTURAL_TARGET_RR_TOO_LOW"

    sweep_stop = 96.0 if direction == "LONG" else 104.0
    raw["initial_stop_loss"] = sweep_stop
    assert _finalize_candidate_geometry(raw, [candles], preserve_initial_stop=True) is None
    assert raw["stop_loss"] == sweep_stop

    raw["initial_stop_loss"] = 91.0 if direction == "LONG" else 109.0
    assert _finalize_candidate_geometry(raw, [candles], preserve_initial_stop=True) == (
        "NEAREST_STRUCTURAL_TARGET_RR_TOO_LOW"
    )


@pytest.mark.parametrize("direction", ["LONG", "SHORT"])
@pytest.mark.parametrize("breached", [False, True])
def test_raw_geometry_excludes_pivots_crossed_by_a_later_wick(direction, breached):
    from strategy_lab import _finalize_candidate_geometry, _raw_candidate

    highs = [102, 103, 110, 103, 102, 103, 112, 103, 102, 103, 114, 103, 102]
    lows = [99.8] * len(highs)
    lows[2], lows[8] = 97.0, 99.0
    if breached:
        lows[-1] = 98.5  # A wick breaks the near pivot while the close recovers.
    expected_stop = 96.95 if breached else 98.95
    initial_stop = 99.5
    if direction == "SHORT":
        highs, lows = [200 - low for low in lows], [200 - high for high in highs]
        expected_stop = 200 - expected_stop
        initial_stop = 200 - initial_stop
    candles = [Candle(100, high, low, 100) for high, low in zip(highs, lows)]
    raw = _raw_candidate(direction, 100, initial_stop, 1, "trend_pullback", 75)

    assert _finalize_candidate_geometry(raw, [candles]) is None
    assert raw["stop_loss"] == pytest.approx(expected_stop)


def test_common_filter_rejects_targets_that_collapse_to_same_exchange_price(monkeypatch):
    import strategy_lab

    raw = strategy_lab._raw_candidate("LONG", 100.0, 98.0, 1.0, "trend_pullback", 75.0)
    raw.update(stop_loss=98.0, tp1=102.2, tp2=102.8, tp3=110.0)
    monkeypatch.setattr(strategy_lab, "_trend_pullback", lambda data: dict(raw))
    report = SevenStrategyLab().analyze({
        "symbol": "BTC/USDT:USDT", "current_price": 100.0, "tick_size": 1.0,
    })
    trend = next(row for row in report["strategies"] if row["strategy_id"] == "trend_pullback")
    assert trend["status"] == "BLOCKED_COMMON_FILTER"
    assert trend["rejection_reasons"] == ["INVALID_OR_INCONSISTENT_SETUP_GEOMETRY"]


@pytest.mark.parametrize("side", ["LONG", "SHORT"])
def test_geometry_does_not_skip_near_target_to_manufacture_acceptable_rr(side):
    from strategy_lab import _finalize_candidate_geometry, _raw_candidate

    highs = [101, 102, 103, 102, 101, 102, 110, 102, 101, 102, 112, 102, 101, 102, 115, 102, 101]
    lows = [99.8] * len(highs)
    lows[2] = 96
    stop = 99.5
    if side == "SHORT":
        highs, lows = [200 - low for low in lows], [200 - high for high in highs]
        stop = 200 - stop
    candles = [Candle(100, high, low, 100) for high, low in zip(highs, lows)]
    raw = _raw_candidate(side, 100, stop, 1, "trend_pullback", 75)

    assert _finalize_candidate_geometry(raw, [candles]) == "NEAREST_STRUCTURAL_TARGET_RR_TOO_LOW"


@pytest.mark.parametrize("side,spot", [("LONG", 102.0), ("SHORT", 98.0)])
def test_common_filter_rejects_pending_limit_when_spot_has_reached_first_target(monkeypatch, side, spot):
    import strategy_lab

    sign = 1 if side == "LONG" else -1
    raw = strategy_lab._raw_candidate(side, 100.0, 100 - sign, 1.0, "trend_pullback", 75, entry_type="LIMIT")
    raw.update(stop_loss=100 - sign, tp1=100 + 2 * sign, tp2=100 + 4 * sign, tp3=100 + 6 * sign)
    monkeypatch.setattr(strategy_lab, "_trend_pullback", lambda data: dict(raw))
    report = SevenStrategyLab().analyze({"symbol": "BTC/USDT:USDT", "current_price": spot})
    trend = next(row for row in report["strategies"] if row["strategy_id"] == "trend_pullback")
    assert trend["status"] == "BLOCKED_COMMON_FILTER"
    assert trend["rejection_reasons"] == ["TP1_ALREADY_REACHED"]


def test_common_filter_distant_targets_cannot_offset_weak_net_tp1(monkeypatch):
    import strategy_lab

    monkeypatch.setattr(strategy_lab.Config, "MIN_TP1_RR", 0.80)
    monkeypatch.setattr(strategy_lab.Config, "MINIMUM_NET_RR", 2.0)
    plan = {
        "direction": "LONG", "entry_type": "MARKET", "entry": 100.0, "stop_loss": 98.0,
        "tp1": 101.6, "tp2": 110.0, "tp3": 115.0, "atr": 2.0, "strength": 80.0,
        "_market_maker_fee_rate": 0.0002, "_market_taker_fee_rate": 0.0005,
    }
    weak = strategy_lab._risk_validate_candidate(plan)
    assert weak["weighted_net_rr"] >= 2.0
    assert weak["tp1_net_rr"] < 0.80
    assert weak["reason"] == "TP1_NET_RR_BELOW_MINIMUM" and not weak["eligible"]

    strong = strategy_lab._risk_validate_candidate(dict(plan, tp1=102.0))
    assert strong["tp1_net_rr"] > 0.80
    assert strong["eligible"]


def test_market_preflight_rejects_top_candidate_before_final_choice(monkeypatch):
    import strategy_lab

    def plan(strategy, strength, entry_type, entry):
        raw = strategy_lab._raw_candidate("LONG", entry, 95.0, 2.0, strategy, strength)
        return dict(raw, entry_type=entry_type, stop_loss=95.0, tp1=108.0, tp2=112.0, tp3=117.0)

    monkeypatch.setattr(strategy_lab, "_regime_fit", lambda *args: 1.0)
    monkeypatch.setattr(strategy_lab, "_trend_pullback",
                        lambda data: plan("trend_pullback", 90, "MARKET", 100.0))
    monkeypatch.setattr(strategy_lab, "_volatility_breakout",
                        lambda data: plan("volatility_breakout", 80, "LIMIT", 99.0))
    monkeypatch.setattr(strategy_lab, "_risk_validate_candidate", lambda plan: {
        "eligible": True, "weighted_net_rr": 2.5,
        "risk_plan": {"final_geometry_reconciled": True, "risk_setup_valid": True},
    })
    checked = []

    def preflight(candidate):
        checked.append(candidate["strategy_id"])
        return False, "MARKET_1M_HISTORY_GAP"

    result = SevenStrategyLab().analyze(
        {"symbol": "BTC/USDT:USDT", "current_price": 100.0}, market_preflight=preflight,
    )
    assert checked == ["trend_pullback"]
    assert result["selected"]["strategy_id"] == "volatility_breakout"
    assert result["diagnostics"]["common_filter_passed_count"] == 2
    blocked = next(row for row in result["diagnostics"]["strategies"] if row["strategy_id"] == "trend_pullback")
    assert blocked["status"] == "BLOCKED_ENTRY_PREFLIGHT"
    assert blocked["rejection_reasons"] == ["MARKET_1M_HISTORY_GAP"]


@pytest.mark.parametrize("evidence_state,passes", [("FRESH", False), ("STALE", True)])
def test_shared_risk_uses_fresh_observed_spread_for_native_strategies(monkeypatch, evidence_state, passes):
    import strategy_lab

    raw = strategy_lab._raw_candidate("LONG", 100.0, 98.0, 1.0, "trend_pullback", 75.0)
    raw.update(stop_loss=98.0, tp1=104.0, tp2=108.0, tp3=112.0)
    monkeypatch.setattr(strategy_lab, "_trend_pullback", lambda data: dict(raw))

    report = SevenStrategyLab().analyze({
        "symbol": "BTC/USDT:USDT",
        "current_price": 100.0,
        "shared_market_evidence": {"orderbook": {"state": evidence_state, "spread_pct": 2.0}},
    })
    trend = next(row for row in report["strategies"] if row["strategy_id"] == "trend_pullback")
    assert (trend["status"] == "SELECTED") is passes
    if not passes:
        assert "cost" in trend["rejection_reasons"][0].lower()


@pytest.mark.parametrize('direction', ['LONG', 'SHORT'])
def test_shared_target_recovery_excludes_consumed_levels_for_native_strategies(direction):
    from strategy_lab import _finalize_candidate_geometry, _structure_target_tails
    from core.candle import Candle as TimedCandle

    # 103 was consumed by 115. The remaining intact objectives are 108/112/115.
    highs = [101, 102, 103, 102, 101, 102, 115, 102, 101, 102, 112, 102, 101, 102, 108, 102, 101]
    lows = [99] * len(highs)
    if direction == 'SHORT':
        highs, lows = [200-x for x in lows], [200-x for x in highs]
    bars = [TimedCandle(time=i*900000, open=100, high=h, low=l, close=100, volume=1)
            for i, (h, l) in enumerate(zip(highs, lows))]
    candidate = dict(direction=direction, entry=100, stop_loss=96 if direction == 'LONG' else 104, atr=1)
    assert _finalize_candidate_geometry(candidate, [bars], preserve_initial_stop=True,
        target_tails=_structure_target_tails({'15m': bars})) is None
    assert [candidate[k] for k in ('tp1','tp2','tp3')] == ([108,112,115] if direction == 'LONG' else [92,88,85])


def test_shared_target_tails_use_closed_micro_wicks_only():
    from core.candle import Candle as TimedCandle
    from strategy_lab import _structure_target_tails

    def bar(stamp, high):
        return TimedCandle(time=stamp, open=100, high=high, low=99, close=100, volume=1)

    cutoff = 7_200_000
    data = {'1h': [bar(0, 105)], '5m': [bar(cutoff-300_000, 108), bar(cutoff, 200)],
            'snapshot_timestamp_ms': cutoff}
    assert _structure_target_tails(data) == [(108, 99)]
    data['5m'] = [bar(cutoff, 200)]
    assert _structure_target_tails(data) == [(-float('inf'), float('inf'))]


def test_high_volatility_does_not_erase_established_directional_regime():
    import strategy_lab

    rising = [Candle(100+i, 101.5+i, 99.5+i, 101+i, volume=100) for i in range(80)]
    rising[-1] = Candle(179, 230, 130, 180, volume=100)
    regime = strategy_lab._regime({'4h': rising})
    assert regime['label'] == 'HIGH_VOLATILITY'
    assert regime['directional_regime'] == 'TREND'
    assert regime['trend'] == 'BULLISH'
