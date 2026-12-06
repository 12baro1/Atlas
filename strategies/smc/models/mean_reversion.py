"""Independent mean_reversion setup generator. Strategy logic lives in this package."""

from .evidence import publish
from shared.analysis_services import (
    _value,
    _series,
    _atr,
    _bollinger,
    _candle_quality,
    _rsi_series,
    _vwap,
    _current_price,
    _entry_reference,
)
from shared.market_structure_services import statistical_deviation, rsi_divergence
from strategies.candidate import _raw_candidate
from shared.specialist_evidence import evidence_for_strategy, attach_strategy_evidence


def _evaluate(data, regime, *, evidence_only):
    # Specialist motors are optional, read-only context. Their absence or
    # directional disagreement must never gate a setup; native mean-reversion
    # rules below exclusively determine strategy eligibility.
    specialist_evidence = evidence_for_strategy(data, "mean_reversion")
    candles = data.get("15m") or []
    closes = _series(candles)
    atr = _atr(candles)
    bands = _bollinger(closes)
    if len(candles) < 25 or len(closes) != len(candles):
        return None
    rsi_history = _rsi_series(closes)
    rsi, previous_rsi = rsi_history[-1], rsi_history[-2]
    if atr is None or bands is None or rsi is None:
        return None
    previous_bands = _bollinger(closes[:-1])
    deviation_evidence = statistical_deviation(closes, 20)
    divergence_evidence = rsi_divergence(candles, rsi_history)
    if previous_bands is None or previous_rsi is None:
        return None
    lower, _, upper = bands
    prev_lower, _, prev_upper = previous_bands
    previous, last = candles[-2], candles[-1]
    prev_close, close = _value(previous, "close"), _value(last, "close")
    quality = _candle_quality(last)
    if None in (prev_close, close) or quality is None:
        return None
    zscore = deviation_evidence.get("zscore")
    # A stretched band alone is not reversal evidence: require re-entry.
    reentry = ("LONG" if zscore is not None and zscore < 0 and prev_close < prev_lower < close else
               "SHORT" if zscore is not None and zscore > 0 and prev_close > prev_upper > close else None)
    vwap = _vwap(candles[-20:])
    publish(data, "mean_reversion", reentry, zscore=zscore, rsi=rsi,
            divergence=divergence_evidence.get("state"), vwap=vwap, rsi_delta=rsi - previous_rsi,
            reentry_atr=((close - prev_lower) if reentry == "LONG" else (prev_upper - close)) / atr
            if reentry else None)
    if evidence_only:
        return None
    direction = None
    if (prev_close < prev_lower and close > lower and rsi <= 45
            and rsi > previous_rsi and quality["direction"] == "BULLISH"
            and quality["lower_wick_ratio"] >= 0.15 and quality["close_location"] >= 0.55):
        direction = "LONG"
    elif (prev_close > prev_upper and close < upper and rsi >= 55
            and rsi < previous_rsi and quality["direction"] == "BEARISH"
            and quality["upper_wick_ratio"] >= 0.15 and quality["close_location"] <= 0.45):
        direction = "SHORT"
    else:
        return None
    regime_label = str((regime or {}).get("label") or "").upper()
    directional_regime = str((regime or {}).get("directional_regime") or regime_label).upper()
    trend = str((regime or {}).get("trend") or "").upper()
    opposing_trend = "BEARISH" if direction == "LONG" else "BULLISH"
    if directional_regime == "TREND" and trend == opposing_trend:
        return None
    entry = _current_price(data)
    if entry is None or vwap is None:
        return None
    middle = bands[1]
    vwap_distance_atr = abs(entry - vwap) / atr
    if direction == "LONG":
        if not lower <= entry <= middle or entry >= vwap or not 0.15 <= vwap_distance_atr <= 3.0:
            return None
    else:
        if not middle <= entry <= upper or entry <= vwap or not 0.15 <= vwap_distance_atr <= 3.0:
            return None
    extremity = max(0.0, 42.0 - rsi) if direction == "LONG" else max(0.0, rsi - 58.0)
    strength = min(88.0, 65.0 + min(extremity * 0.5, 12.0) + min(abs(close - prev_close) / atr * 4.0, 8.0))
    # A trend-aligned pullback still needs the full re-entry confirmation.
    if regime_label not in {"RANGE", "TRANSITION"}:
        strength = max(0.0, strength - 12.0)
    elif regime_label == "TRANSITION" and float((regime or {}).get("adx") or 0.0) > 20.0:
        strength = max(0.0, strength - 6.0)
    # _valid_plan in common filter computes structural stop; pass dummy stop (ignored)
    dummy_stop = entry - atr if direction == "LONG" else entry + atr
    plan = _raw_candidate(direction, entry, dummy_stop, atr, "mean_reversion", strength, entry_reference=_entry_reference(data))
    if plan:
        field = "low" if direction == "LONG" else "high"
        extremes = [_value(bar, field) for bar in (previous, last)]
        if any(value is None or value <= 0 for value in extremes):
            return None
        plan["rejection_extreme"] = min(extremes) if direction == "LONG" else max(extremes)
        rejection_wick = quality["lower_wick_ratio"] if direction == "LONG" else quality["upper_wick_ratio"]
        plan["reasons"] = [
            f"15m Bollinger outside-close re-entry, 4H regime {regime_label or 'UNKNOWN'}",
            f"RSI14={rsi:.1f} turning from {previous_rsi:.1f}",
            f"VWAP deviation={vwap_distance_atr:.2f} ATR with mean-side confirmation",
            f"Rejection wick={rejection_wick:.2f}; close-location={quality['close_location']:.2f}",
        ]
        plan["mean_reversion_metrics"] = {"rsi": round(rsi, 2), "prior_rsi": round(previous_rsi, 2),
                                          "directional_regime": directional_regime,
                                          "vwap_distance_atr": round(vwap_distance_atr, 3),
                                          "rejection_wick_ratio": round(rejection_wick, 3),
                                          "statistical_deviation": deviation_evidence, "rsi_divergence": divergence_evidence}
    if plan:
        attach_strategy_evidence(plan, specialist_evidence)
    return plan

def analyze_evidence(data, regime):
    """Publish observations only; never reach setup construction."""
    _evaluate(data, regime, evidence_only=True)


def generate(data, regime):
    """Legacy standalone setup, for explicitly isolated research only."""
    return _evaluate(data, regime, evidence_only=False)
