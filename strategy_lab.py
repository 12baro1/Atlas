"""One live SMC setup family, one shared eligibility filter, one final selector.

The five sources include one integrated SMC setup assembled by Atlas's SMC
specialist world. Specialist motors are evidence producers inside that SMC world,
not additional strategy candidates or independent trade-decision authorities.
"""
from __future__ import annotations

import logging
import math
from statistics import median

from strategies.orderflow.strategy import _ORDERBOOK_ENGINE
from strategies.candidate import STRATEGY_NAMES, _configured_partial_tp_weights, _raw_candidate
from market_plan_safety import market_entry_distance_ok
from strategy_catalog import COMMON_FILTER_PASSED, MOTOR_WAIT_STATUSES, SETUP_PRODUCED
from strategy_catalog import TRADE_STRATEGY_IDS, LIVE_SETUP_STRATEGY_IDS, SPECIALIST_IDS
from shared.analysis_services import _current_price, _entry_reference
from shared.microstructure_services import _trade_flow
from risk_engine import RiskEngine
from decision_engine import DecisionEngine
from config import Config
from target_ladder import EARLY_NET_R, KEYS as TP_KEYS, early_target, prices as target_prices, valid_geometry
from trace_context import ensure_trace, record_stage, trace_id
from shared.market_structure_services import (trend_structure, displacement, volatility_regime, breakout_acceptance, statistical_deviation, rsi_divergence)
from strategies.smc.submotors import dealing_range, liquidity_draw, poi_freshness, breaker_validation, reclaim_acceptance, inducement_proxy, narrative as smc_narrative
from shared.microstructure_services import cumulative_volume_delta, liquidation_events, beta_stability, relative_volume
from strategies.orderflow.analytics import build_footprint, liquidity_walls, build_orderflow_evidence
from shared.analysis_context import analysis_scope, cached_analysis
from shared.specialist_evidence import STRATEGY_SPECIALIST_MOTORS
from shared.analysis_services import (
    _value, _valid_ohlc, _series, _ema, _atr, _atr_window, _adx, _candle_quality,
    _relative_volume, _directional_movement, _efficiency_ratio, _rsi,
    _vwap, _bollinger,
)

def _ensure_observed_atr(candidate, data):
    """Use actual 15m volatility when an upstream strategy omitted its ATR.

    This never decreases the minimum stop distance: a valid ATR is still
    required by the shared 0.75-ATR floor. No synthetic volatility is used.
    """
    try:
        existing = float(candidate.get("atr"))
    except (TypeError, ValueError, OverflowError):
        existing = None
    if existing is not None and math.isfinite(existing) and existing > 0:
        return existing
    observed = _atr((data or {}).get("15m") or [])
    if observed is None:
        return None
    try:
        observed = float(observed)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(observed) or observed <= 0:
        return None
    candidate["atr"] = observed
    candidate["atr_source"] = "OBSERVED_CLOSED_15M"
    return observed


def _risk_validate_candidate(candidate):
    """Apply the same final RR and execution-friction model used by SMC risk."""
    try:
        entry = float(candidate.get("entry"))
        stop = float(candidate.get("stop_loss"))
        atr_value = candidate.get("atr")
        if atr_value is None:
            return {"eligible": False, "reason": "STOP_ATR_UNAVAILABLE", "weighted_net_rr": None, "risk_plan": None}
        atr = float(atr_value)
        if not math.isfinite(atr) or atr <= 0:
            return {"eligible": False, "reason": "STOP_ATR_UNAVAILABLE", "weighted_net_rr": None, "risk_plan": None}
        multiplier = float(getattr(Config, "MIN_STOP_ATR_MULTIPLIER", 0.75))
        if candidate.get("strategy_id") == "smc":
            multiplier = max(multiplier, float(Config.SMC_MIN_STOP_ATR_MULTIPLIER))
        minimum_stop = atr * multiplier
        distance = abs(entry - stop)
        tick = candidate.get("tick_size")
        try:
            tick = float(tick) if tick is not None else 0.0
        except (TypeError, ValueError, OverflowError):
            tick = 0.0
        # The swing stop was finalized / tick-snapped upstream. Enforce
        # the ATR floor on that *final* geometry; reconciliation alone checks
        # net RR/costs and previously let sub-ATR stops slip through.
        if not math.isfinite(distance) or distance + max(0.0, tick) * 0.5 < minimum_stop:
            return {"eligible": False, "reason": "STOP_BELOW_ATR_FLOOR", "weighted_net_rr": None, "risk_plan": None}
        targets = {key: float(candidate[key]) for key in TP_KEYS if candidate.get(key) is not None}
        risk = {
            "entry_type": str(candidate.get("entry_type") or "MARKET").upper(),
            "side": str(candidate.get("direction") or "").upper(),
            "atr": candidate.get("atr"),
            "risk_setup_valid": True,
            "minimum_net_rr": float(Config.MINIMUM_NET_RR),
            "risk_percent_base": float(Config.RISK_PERCENT),
            "position_size_limit": float(Config.MAX_POSITION_SIZE),
            "maker_fee_rate": candidate.get("_market_maker_fee_rate"),
            "taker_fee_rate": candidate.get("_market_taker_fee_rate"),
            "spread_rate": candidate.get("_market_spread_rate"),
        }
        reconciled = RiskEngine().reconcile_final_geometry_payload(risk, entry, stop, targets)
        net_rr = reconciled.get("weighted_net_rr")
        net_rr = float(net_rr) if net_rr is not None else None
        eligible = (
            reconciled.get("risk_setup_valid") is True
            and net_rr is not None and math.isfinite(net_rr)
            and net_rr >= float(Config.MINIMUM_NET_RR)
            and reconciled.get("final_geometry_reconciled") is True
        )
        reason = None if eligible else (
            reconciled.get("risk_setup_reason")
            or f"Common net-RR/stop-cost gate failed (net RR={net_rr})"
        )
        tp1_net_rr = reconciled.get("tp1_net_rr")
        tp1_minimum = max(EARLY_NET_R if candidate.get("tp4") is not None else 0, float(Config.MIN_TP1_RR))
        if eligible and tp1_minimum > 0 and (
            tp1_net_rr is None or not math.isfinite(tp1_net_rr) or tp1_net_rr < tp1_minimum - (1e-12 if candidate.get("tp4") is not None else 0)
        ):
            eligible = False
            reason = "TP1_NET_RR_BELOW_MINIMUM"
        return {
            "eligible": bool(eligible),
            "reason": reason,
            "weighted_net_rr": net_rr,
            "tp1_net_rr": tp1_net_rr,
            "minimum_tp1_net_rr": tp1_minimum,
            "risk_plan": reconciled,
        }
    except Exception as exc:
        return {"eligible": False, "reason": f"risk validation error: {type(exc).__name__}: {exc}", "weighted_net_rr": None, "risk_plan": None}


def _finalize_candidate_geometry(
    candidate, candle_sets, *, preserve_initial_stop=False, liquidity_targets=(), target_reference=None,
    target_tails=None,
):
    """Apply shared swing invalidation and real-liquidity targets after generation.

    Returns a rejection reason, or None after mutating the candidate with its
    final stop and three confirmed opposing swing targets.
    """
    if not isinstance(candidate, dict):
        return "INVALID_RAW_CANDIDATE"
    direction = str(candidate.get("direction") or "").upper()
    try:
        entry = float(candidate.get("entry"))
        initial_stop = float(candidate.get("initial_stop_loss", candidate.get("stop_loss")))
        atr = float(candidate.get("atr"))
    except (TypeError, ValueError, OverflowError):
        return "INVALID_RAW_GEOMETRY_INPUT"
    if direction not in {"LONG", "SHORT"} or not all(
        math.isfinite(value) and value > 0 for value in (entry, initial_stop, atr)
    ):
        return "INVALID_RAW_GEOMETRY_INPUT"
    if (direction == "LONG" and initial_stop >= entry) or (
        direction == "SHORT" and initial_stop <= entry
    ):
        return "INVALID_INITIAL_STOP_DIRECTION"

    # Detect pivots independently per timeframe; never concatenate intervals.
    swing_highs, swing_lows = [], []
    intact_swing_highs, intact_swing_lows = [], []
    valid_structure_sets = 0
    for set_index, candle_set in enumerate(candle_sets or []):
        sample = list(candle_set or [])[-120:]
        # Do not combine or interpolate malformed timeframe data.
        if any(not _valid_ohlc(item) for item in sample):
            continue
        valid_structure_sets += 1
        highs = [_value(item, "high") for item in sample]
        lows = [_value(item, "low") for item in sample]
        later_high = max(highs[-2:], default=-math.inf)
        later_low = min(lows[-2:], default=math.inf)
        target_high, target_low = target_tails[set_index] if target_tails is not None else (-math.inf, math.inf)
        for index in range(len(sample) - 3, 1, -1):
            high, low = highs[index], lows[index]
            if high > max(highs[index - 2:index] + highs[index + 1:index + 3]):
                if target_tails is None or high > max(later_high, target_high):
                    swing_highs.append(high)
                if high >= later_high:
                    intact_swing_highs.append(high)
            if low < min(lows[index - 2:index] + lows[index + 1:index + 3]):
                if target_tails is None or low < min(later_low, target_low):
                    swing_lows.append(low)
                if low <= later_low:
                    intact_swing_lows.append(low)
            later_high = max(later_high, high)
            later_low = min(later_low, low)

    if not valid_structure_sets:
        return "INVALID_OHLC_IN_STRUCTURE_DATA"

    buffer = atr * 0.05
    minimum_stop = atr * float(getattr(Config, "MIN_STOP_ATR_MULTIPLIER", 0.75))
    invalidation = []
    if preserve_initial_stop and abs(entry - initial_stop) >= minimum_stop:
        # A confirmed SMC sweep already supplied its own structural invalidation.
        structural_stop = initial_stop
    elif direction == "LONG":
        invalidation = [value - buffer for value in intact_swing_lows if value < entry]
        stops = [stop for stop in invalidation if stop > 0 and entry - stop >= minimum_stop]
        structural_stop = max(stops, default=None)
    else:
        invalidation = [value + buffer for value in intact_swing_highs if value > entry]
        stops = [stop for stop in invalidation if stop - entry >= minimum_stop]
        structural_stop = min(stops, default=None)
    if structural_stop is None:
        return "STOP_BELOW_ATR_FLOOR" if invalidation else "NO_CONFIRMED_STOP_INVALIDATION"

    if candidate.get("strategy_id") == "mean_reversion" and candidate.get("rejection_extreme") is not None:
        wick = candidate["rejection_extreme"]
        if direction == "LONG":
            structural_stop = min(structural_stop, wick - buffer)
        else:
            structural_stop = max(structural_stop, wick + buffer)
        if structural_stop <= 0:
            return "INVALID_STRUCTURAL_STOP_DISTANCE"

    risk_distance = entry - structural_stop if direction == "LONG" else structural_stop - entry
    if not math.isfinite(risk_distance) or risk_distance <= 0:
        return "INVALID_STRUCTURAL_STOP_DISTANCE"

    reference = entry if target_reference is None else target_reference
    if direction == "LONG":
        structural_targets = sorted({value for value in (*swing_highs, *liquidity_targets)
                                     if value > max(entry, reference)})
    else:
        structural_targets = sorted({value for value in (*swing_lows, *liquidity_targets)
                                     if value < min(entry, reference)}, reverse=True)

    if len(structural_targets) < 3:
        return f"INSUFFICIENT_OPPOSING_SWING_TARGETS:{len(structural_targets)}/3"
    targets = structural_targets[:3]
    rr_values = [abs(value - entry) / risk_distance for value in targets]
    if rr_values[0] < 1.25:
        return "NEAREST_STRUCTURAL_TARGET_RR_TOO_LOW"
    candidate.update({
        "stop_loss": round(structural_stop, 10),
        "tp1": round(targets[0], 10),
        "tp2": round(targets[1], 10),
        "tp3": round(targets[2], 10),
        "rr_tp1": round(rr_values[0], 4),
        "rr_tp2": round(rr_values[1], 4),
        "rr_tp3": round(rr_values[2], 4),
        "stop_model": "CONFIRMED_SWING_INVALIDATION_ATR_BUFFER",
        "target_model": "CONFIRMED_OPPOSING_SWING_LIQUIDITY",
        "geometry_finalized_by": "COMMON_FILTER",
    })
    candidate.pop("initial_stop_loss", None)
    return None



def _snap_candidate_to_exchange_tick(candidate, tick_size):
    """Snap all setup prices to Gate.io's exact tick before shared validation."""
    from price_precision import normalize_tick_size, snap_price_to_tick
    tick = normalize_tick_size(tick_size)
    if tick is None or not isinstance(candidate, dict):
        return candidate
    side = str(candidate.get("direction") or "").upper()
    if side not in {"LONG", "SHORT"}:
        return candidate
    entry_type = str(candidate.get("entry_type") or "MARKET").upper()
    entry_rounding = "nearest"
    if entry_type == "LIMIT":
        entry_rounding = "floor" if side == "LONG" else "ceiling"
    try:
        entry = snap_price_to_tick(candidate.get("entry"), tick, entry_rounding)
        stop = snap_price_to_tick(
            candidate.get("stop_loss"), tick, "floor" if side == "LONG" else "ceiling"
        )
    except (TypeError, ValueError, OverflowError):
        return candidate
    candidate["entry"] = entry
    candidate["stop_loss"] = stop
    risk_distance = abs(entry - stop)
    for key in ("tp1", "tp2", "tp3"):
        value = candidate.get(key)
        if value is None:
            continue
        try:
            value = snap_price_to_tick(
                value, tick, "ceiling" if side == "LONG" else "floor"
            )
        except (TypeError, ValueError, OverflowError):
            continue
        candidate[key] = value
        if risk_distance > 0:
            candidate[f"rr_{key}"] = round(abs(value - entry) / risk_distance, 4)
    candidate["tick_size"] = tick
    candidate["price_precision_source"] = "GATEIO_ORDER_PRICE_ROUND"
    return candidate

def _valid_plan(direction, entry, stop, atr, candles, source, strength, entry_type="MARKET", entry_reference="LAST_CLOSED_15M_FALLBACK", structure_candles=None):
    """Compatibility helper for research/tests; live generators use raw candidates."""
    candidate = _raw_candidate(
        direction, entry, stop, atr, source, strength,
        entry_type=entry_type, entry_reference=entry_reference,
    )
    if candidate is None:
        return None
    reason = _finalize_candidate_geometry(
        candidate, structure_candles or [candles],
    )
    return None if reason else candidate


@cached_analysis
def _structure_candle_sets(data):
    """Return available OHLCV series separately, preserving timeframe identity."""
    return [
        data.get(timeframe) or []
        for timeframe in ("15m", "1h", "4h", "1d", "1w")
        if data.get(timeframe)
    ]


@cached_analysis
def _structure_target_tails(data):
    """Observed lower-timeframe wicks can consume an already closed HTF pivot."""
    from timing import TF_PERIOD_MS

    histories = [(tf, data.get(tf) or []) for tf in ("15m", "1h", "4h", "1d", "1w") if data.get(tf)]
    observations = [bars for _, bars in histories]
    if data.get("5m"):
        from timing import closed_htf_candles
        cutoff = data.get("snapshot_timestamp_ms")
        if cutoff:
            observations.append(closed_htf_candles(data["5m"], cutoff, "5m"))
    tails = []
    for tf, bars in histories:
        stamp = _value(bars[-1], "time")
        if stamp is None:
            tails.append((-math.inf, math.inf))
            continue
        last_close = stamp + TF_PERIOD_MS[tf]
        later = [bar for series in observations for bar in series
                 if (_value(bar, "time") or -math.inf) >= last_close and _valid_ohlc(bar)]
        tails.append((max((_value(bar, "high") for bar in later), default=-math.inf),
                      min((_value(bar, "low") for bar in later), default=math.inf)))
    return tails


@cached_analysis
def _regime(data):
    candles = data.get("4h") or []
    closes = _series(candles)
    atr_window = _atr_window(candles, count=81)
    atr = atr_window[-1] if atr_window else None
    fast, slow = _ema(closes, 20), _ema(closes, 50)
    adx_value = _adx(candles)
    efficiency = _efficiency_ratio(closes, 20)
    if None in (atr, fast, slow, adx_value, efficiency) or not closes:
        return {"label": "UNKNOWN", "directional_regime": "UNKNOWN", "trend": "NEUTRAL", "strength": 0.0}
    distance = abs(fast - slow) / atr
    trend = "BULLISH" if fast > slow else "BEARISH" if fast < slow else "NEUTRAL"
    # EMA separation alone confuses directional trends with noisy, high-beta chop.
    if distance >= 0.65 and adx_value >= 18.0 and efficiency >= 0.25:
        label = "TREND"
    elif distance <= 0.65 and adx_value < 22.0 and efficiency <= 0.35:
        label = "RANGE"
    else:
        label = "TRANSITION"
    # Volatility is an independent axis: it must not erase an established trend.
    directional_regime = label
    # A high-volatility flag requires relative ATR expansion, not a fixed coin price threshold.
    atr_percentages = [
        value / close for value, close in zip(atr_window, closes[-len(atr_window):])
        if value and close > 0
    ]
    if len(atr_percentages) >= 10 and atr_percentages[-1] > median(atr_percentages[:-1]) * 1.5:
        label = "HIGH_VOLATILITY"
    return {
        "label": label, "directional_regime": directional_regime,
        "trend": trend, "strength": round(distance, 3),
        "adx": round(adx_value, 2), "efficiency_ratio": round(efficiency, 3),
        "atr_pct": round(atr / closes[-1], 6) if closes[-1] > 0 else None,
    }


def _trend_pullback(data):
    from strategies.trend import generate
    return generate(data)
def _volatility_breakout(data):
    from strategies.breakout import generate
    return generate(data)
def _mean_reversion(data, regime):
    from strategies.mean_reversion import generate
    return generate(data, regime)
def _orderflow_momentum(data):
    from strategies.orderflow.strategy import generate
    return generate(data)

# Backward-compatible research hooks; intentionally absent from the live
# five-generator registry. These may never enter the shared trade selector.
def _liquidation_cascade(data):
    from strategies.liquidation.strategy import generate
    return generate(data)

def _relative_strength(data):
    from strategies.relative_strength.strategy import generate
    return generate(data)

@cached_analysis
def _absorption_proxy(flow, candle, atr):
    from strategies.orderflow.strategy import _absorption_proxy as infer_absorption
    return infer_absorption(flow, candle, atr)



def _smc_candidate(result, data=None):
    from strategies.smc.strategy import generate
    return generate(result, data)

def _regime_fit(strategy_id, regime):
    label, trend = regime.get("label"), regime.get("trend")
    preferred = {
        "trend_pullback": {"TREND": 1.0, "TRANSITION": 0.55},
        "volatility_breakout": {"HIGH_VOLATILITY": 1.0, "TREND": 0.85, "TRANSITION": 0.70},
        "mean_reversion": {"RANGE": 1.0, "TRANSITION": 0.45},
        "liquidation_cascade": {"HIGH_VOLATILITY": 1.0, "TRANSITION": 0.70},
        "orderflow_momentum": {"TREND": 0.9, "HIGH_VOLATILITY": 1.0, "TRANSITION": 0.70},
        "relative_strength": {"TREND": 0.9, "HIGH_VOLATILITY": 0.75, "TRANSITION": 0.60},
        "smc": {"TREND": 0.85, "RANGE": 0.85, "HIGH_VOLATILITY": 0.85, "UNKNOWN": 0.75},
    }
    fit = preferred.get(strategy_id, {}).get(label, 0.55)
    if strategy_id == "trend_pullback":
        if (trend == "BULLISH" and regime.get("label") == "TREND") or (trend == "BEARISH" and regime.get("label") == "TREND"):
            fit = 1.0
    return fit


# Strateji başına veri kullanım raporu upstream `_STRATEGY_INPUT_FIELDS`
# eşlemesiyle üretilir; yalnızca stratejinin gerçekten okuduğu alanlar raporlanır.
def _setup_produced(status):
    return status in SETUP_PRODUCED


def _common_filter_result(status):
    if status in COMMON_FILTER_PASSED:
        return "PASSED"
    if status == "BLOCKED_COMMON_FILTER":
        return "REJECTED"
    return "NOT_REACHED"


def _setup_diagnostic(strategy_id, data, regime, smc_result=None):
    """Explain why a native generator returned no setup without changing its rules."""
    def candles(tf):
        return data.get(tf) or []

    def history(tf, minimum):
        count = len(candles(tf))
        return (f"INSUFFICIENT_HISTORY: {tf} has {count} candles; needs {minimum}.") if count < minimum else None

    def missing(name, value):
        return f"MISSING_DATA: {name} is unavailable." if not value else None

    checks = []
    if strategy_id == "trend_pullback":
        checks += [history("4h", 60), history("1h", 30)]
        if len(candles("1h")) >= 15 and _atr(candles("1h")) is None:
            checks.append("INVALID_DATA: 1h ATR cannot be calculated.")
        if len(candles("4h")) >= 29 and _adx(candles("4h")) is None:
            checks.append("INSUFFICIENT_HISTORY: 4h ADX needs at least 29 valid candles.")
        if len(candles("4h")) >= 60 and len(candles("1h")) >= 30 and _atr(candles("1h")) and _adx(candles("4h")) is not None:
            checks.append("CONDITION_NOT_MET: 4H EMA trend/slope and DMI direction, 1H EMA20 pullback within 1.5 ATR, reclaim candle body>=0.20 and close-location confirmation did not align. ADX affects score only.")
    elif strategy_id == "volatility_breakout":
        checks.append(history("1h", 45))
        if len(candles("1h")) >= 15 and _atr(candles("1h")) is None:
            checks.append("INVALID_DATA: 1h ATR cannot be calculated.")
        if len(candles("1h")) >= 45 and _atr(candles("1h")):
            checks.append("CONDITION_NOT_MET: 20-candle close breakout, executable price within 1 ATR of the boundary, relative volume >=1.15x LONG / >=1.30x SHORT and directional candle anatomy did not align. Compression affects score only.")
    elif strategy_id == "mean_reversion":
        checks.append(history("15m", 25))
        if (regime.get("directional_regime") or regime.get("label")) == "TREND" and regime.get("trend") in {"BULLISH", "BEARISH"}:
            checks.append(f"REGIME_CONTEXT: mean reversion cannot enter against the established 4H {regime['trend']} trend.")
        if len(candles("15m")) >= 25 and _atr(candles("15m")) and _bollinger(_series(candles("15m"))) and _rsi(_series(candles("15m"))) is not None:
            checks.append("CONDITION_NOT_MET: Bollinger re-entry, RSI reversal slope, rejection wick/close-location and VWAP-side confirmation did not align.")
    elif strategy_id == "liquidation_cascade":
        checks.append(history("1h", 21))
        oi = data.get("open_interest") or []
        oi_times = data.get("open_interest_timestamps_ms") or []
        aligned_pairs = sum(1 for stamp, value in zip(oi_times, oi) if stamp is not None and value is not None)
        if len(oi) < 2 or len(oi_times) < 2 or aligned_pairs < 2:
            # Tek anlık OI snapshot'ı tarihsel değişim kuramaz; açıkça raporlanır.
            checks.append(
                "MISSING_DATA: INSUFFICIENT_OI_HISTORY - "
                f"open_interest has {len(oi)} value(s) with open_interest_timestamps_ms aligned to {aligned_pairs} "
                "timestamped observation(s); at least 2 timestamped observations are required. "
                "A single OI snapshot cannot establish contraction."
            )
        elif len(oi) >= 2 and len(oi_times) >= 2 and data.get("snapshot_timestamp_ms"):
            checks.append("CONDITION_NOT_MET: timestamped OI contraction <=-1.0%, >=0.75 ATR impulse, >=1.15x relative volume, directional candle close, taker-flow and funding context did not align.")
    elif strategy_id == "orderflow_momentum":
        # Report the exact native generator gates. This is diagnostic only:
        # it does not relax thresholds or create synthetic market evidence.
        from strategies.orderflow.analytics import (
            footprint_directional_evidence, liquidation_pressure,
            opposing_liquidity_wall,
        )
        from strategies.orderflow.strategy import _absorption_proxy

        book = data.get("orderbook")
        trades = data.get("recent_trades") or []
        now_ms = int(data.get("snapshot_timestamp_ms") or 0)
        book_ms = int(data.get("orderbook_timestamp_ms") or 0)
        trades_ms = int(data.get("recent_trades_timestamp_ms") or 0)
        candles_15m = candles("15m")
        atr = _atr(candles_15m)
        candle = candles_15m[-1] if candles_15m else None
        close = _value(candle, "close") if candle is not None else None
        opened = _value(candle, "open") if candle is not None else None
        quality = _candle_quality(candle) if candle is not None else None
        entry = _current_price(data)
        shared = data.get("shared_market_evidence") or {}
        sources = shared.get("sources") or {}
        book_state = (sources.get("orderbook") or {}).get("state")
        trade_state = (sources.get("trades") or {}).get("state")

        if not isinstance(book, dict):
            checks.append("MISSING_DATA: orderbook snapshot is unavailable.")
        elif book_state and book_state != "FRESH":
            checks.append(f"ORDERBOOK_NOT_FRESH: shared orderbook state={book_state}.")
        if not trades:
            checks.append("MISSING_DATA: recent executed trades are unavailable.")
        elif trade_state and trade_state != "FRESH":
            checks.append(f"TRADES_NOT_FRESH: shared trades state={trade_state}.")
        if not now_ms:
            checks.append("MISSING_DATA: snapshot_timestamp_ms is unavailable.")
        if not book_ms:
            checks.append("MISSING_DATA: orderbook_timestamp_ms is unavailable.")
        elif now_ms and not 0 <= now_ms - book_ms <= 15000:
            checks.append(f"ORDERBOOK_STALE: age_ms={now_ms - book_ms}; maximum=15000.")
        if not trades_ms:
            checks.append("MISSING_DATA: recent_trades_timestamp_ms is unavailable.")
        elif now_ms and not 0 <= now_ms - trades_ms <= 30000:
            checks.append(f"TRADES_STALE: age_ms={now_ms - trades_ms}; maximum=30000.")
        if len(candles_15m) < 15:
            checks.append(f"INSUFFICIENT_HISTORY: 15m has {len(candles_15m)} candles; needs 15.")
        elif atr is None:
            checks.append("INVALID_DATA: 15m ATR cannot be calculated.")
        if candle is not None and (close is None or opened is None or quality is None):
            checks.append("INVALID_DATA: latest 15m candle anatomy is unavailable.")
        if entry is None:
            checks.append("MISSING_DATA: current entry reference price is unavailable.")

        flow = None
        if isinstance(book, dict) and now_ms:
            flow = _ORDERBOOK_ENGINE.analyze(
                book, direction="NONE", now_ms=now_ms, trades=trades,
            )
            if not flow.get("active"):
                checks.append(f"ORDERBOOK_ANALYSIS_INACTIVE: {flow.get('reason') or 'valid two-sided depth unavailable'}.")
            if not flow.get("trade_flow_active"):
                checks.append("NO_VALID_TRADE_FLOW: no timestamp-valid BUY/SELL trades were usable by OrderBookEngine.")
            trade_count = int(flow.get("trade_count") or 0)
            if trade_count < 20:
                checks.append(f"INSUFFICIENT_VALID_TRADES: usable_trade_count={trade_count}; minimum=20.")
            spread = flow.get("spread_pct")
            if spread is not None and spread > _ORDERBOOK_ENGINE.MARKET_MAX_SPREAD_PCT:
                checks.append(
                    f"SPREAD_LIMIT_EXCEEDED: spread_pct={spread}; maximum={_ORDERBOOK_ENGINE.MARKET_MAX_SPREAD_PCT}."
                )
            imbalance = float(flow.get("imbalance") or 0.0)
            delta = float(flow.get("trade_delta") or 0.0)
            if abs(imbalance) < 0.14:
                checks.append(f"BOOK_IMBALANCE_TOO_WEAK: imbalance={imbalance:+.4f}; needs >=0.14 absolute.")
            if abs(delta) < 0.08:
                checks.append(f"TAKER_DELTA_TOO_WEAK: trade_delta={delta:+.4f}; needs >=0.08 absolute.")
            aggressor = "LONG" if delta > 0 else "SHORT" if delta < 0 else None
            footprint = build_footprint(trades)
            confirmation = (
                footprint_directional_evidence(footprint, aggressor)
                if aggressor else {"state": "UNAVAILABLE", "confirmed": False}
            )
            if not confirmation.get("confirmed"):
                checks.append(
                    "FOOTPRINT_NOT_CONFIRMED: "
                    f"imbalance={confirmation.get('imbalance')}; "
                    f"aligned_levels={confirmation.get('aligned_levels', 0)}; "
                    f"aligned_notional_share={confirmation.get('aligned_notional_share')}; "
                    "requires >=0.05 directional imbalance, >=2 aligned levels and >=45% aligned notional."
                )
            if quality is not None and close is not None and opened is not None:
                long_momentum = (
                    imbalance >= 0.14 and delta >= 0.08 and close > opened and entry is not None and entry >= opened
                    and quality["body_ratio"] >= 0.25 and quality["close_location"] >= 0.60
                )
                short_momentum = (
                    imbalance <= -0.14 and delta <= -0.08 and close < opened and entry is not None and entry <= opened
                    and quality["body_ratio"] >= 0.25 and quality["close_location"] <= 0.40
                )
                absorption = _absorption_proxy(flow, candle, atr) if atr else None
                liquidation = liquidation_pressure(data.get("liquidation_events") or [], trades)
                long_liquidation = (
                    liquidation.get("confirmed") and liquidation.get("direction") == "LONG"
                    and close > opened and imbalance >= 0.10 and delta >= 0.05
                    and quality["close_location"] >= 0.55
                )
                short_liquidation = (
                    liquidation.get("confirmed") and liquidation.get("direction") == "SHORT"
                    and close < opened and imbalance <= -0.10 and delta <= -0.05
                    and quality["close_location"] <= 0.45
                )
                branch_available = bool(
                    long_momentum or short_momentum or absorption
                    or long_liquidation or short_liquidation
                )
                if not branch_available:
                    checks.append(
                        "NO_DIRECTIONAL_SETUP_BRANCH: "
                        f"book_imbalance={imbalance:+.4f}, taker_delta={delta:+.4f}, "
                        f"body_ratio={quality['body_ratio']:.3f}, "
                        f"close_location={quality['close_location']:.3f}, "
                        f"absorption={absorption or 'NONE'}, "
                        f"liquidation_direction={liquidation.get('direction') or 'NONE'}; "
                        "continuation, absorption and liquidation conditions did not align."
                    )
                cvd = shared.get("cvd") or {}
                cvd_direction = cvd.get("direction") if cvd.get("state") in {"AVAILABLE", "FRESH"} else None
                if cvd_direction:
                    if long_momentum and cvd_direction == "SELL_DOMINANT":
                        checks.append("CVD_OPPOSES_LONG: fresh CVD is SELL_DOMINANT.")
                    if short_momentum and cvd_direction == "BUY_DOMINANT":
                        checks.append("CVD_OPPOSES_SHORT: fresh CVD is BUY_DOMINANT.")
                else:
                    checks.append("CVD_UNAVAILABLE_OPTIONAL: no fresh timestamped WS trade-flow history; CVD veto is not applied.")
                direction = "LONG" if long_momentum or long_liquidation or absorption == "SELLER_FLOW_ABSORBED" else (
                    "SHORT" if short_momentum or short_liquidation or absorption == "BUYER_FLOW_ABSORBED" else None
                )
                if direction and atr:
                    wall = opposing_liquidity_wall(book, direction, data.get("current_price") or close, atr)
                    if wall.get("blocking"):
                        checks.append(
                            f"OPPOSING_LIQUIDITY_WALL: {wall.get('side')} wall at {wall.get('price')} "
                            f"is {wall.get('distance_atr')} ATR away and {wall.get('size_multiple')}x median."
                        )
        if not checks:
            checks.append("CONDITION_NOT_MET: no specific failed orderflow gate was identified.")
    elif strategy_id == "relative_strength":
        checks.append(history("4h", 55))
        symbol = str(data.get("symbol") or "").upper()
        keys = ["ETH"] if symbol.startswith("BTC/") else ["BTC"] if symbol.startswith("ETH/") else ["BTC", "ETH"]
        universe = data.get("correlation_universe") or {}
        for key in keys:
            if len(universe.get(key) or []) < 55:
                checks.append(f"MISSING_DATA: correlation_universe[{key}] needs at least 55 aligned 4h candles.")
        if len(candles("4h")) >= 55 and all(len(universe.get(key) or []) >= 55 for key in keys):
            checks.append("CONDITION_NOT_MET: 48 aligned returns, valid beta, >=0.8% or 0.55x volatility-scaled 12-bar residual alpha, same-direction recent 6-bar alpha and rising/falling EMA20 confirmation were not all present.")
    elif strategy_id == "smc":
        smc_analysis = smc_result.get("analysis") if isinstance(smc_result, dict) else {}
        if not candles("4h") or not smc_analysis:
            checks.append("MISSING_DATA: SMC higher-timeframe input or analysis is unavailable.")
        gate_reason = smc_analysis.get("smc_mandatory_gate_reason") if isinstance(smc_analysis, dict) else None
        checks.append(gate_reason or "NO_SMC_GEOMETRY: integrated SMC specialist world did not provide a valid directional entry/stop/three-target plan.")
    checks = [item for item in checks if item]
    if not checks:
        checks = ["CONDITION_NOT_MET: strategy-native pattern conditions were not satisfied."]
    # Prefer missing-data/history explanations over a generic pattern message.
    return checks[0] if len(checks) == 1 else " | ".join(checks)


_STRATEGY_ANALYSIS_FEATURES = {
    "trend_pullback": (
        "4H EMA20/EMA50, Wilder ADX/DMI and directional efficiency",
        "1H EMA20 pullback/reclaim, ATR and candle structure",
    ),
    "volatility_breakout": (
        "1H Bollinger bandwidth compression and 20-bar close acceptance",
        "Relative volume, ATR and breakout candle anatomy",
    ),
    "mean_reversion": (
        "15m Bollinger re-entry, RSI reversal slope and VWAP deviation",
        "Range-regime and rejection-wick confirmation",
    ),
    "liquidation_cascade": (
        "Timestamped OI contraction, 1H ATR impulse and relative volume",
        "Recent taker flow and fresh funding context",
        "Real exchange liquidation events as optional directional confluence",
    ),
    "orderflow_momentum": (
        "Fresh L2 order-book imbalance, spread and recent taker trades",
        "Executed footprint and fresh timestamped CVD",
        "Opposing displayed liquidity wall and real liquidation pressure",
        "15m candle anatomy and absorption proxy (not direct passive-fill observation)",
    ),
    "relative_strength": (
        "Aligned 4H returns versus BTC/ETH benchmarks",
        "Configured sector-peer returns, rolling beta stability and residual alpha",
    ),
    "smc": (
        "Closed multi-timeframe market structure and liquidity evidence",
        "SMC-owned specialist submotors for OB/FVG/OTE, breakers and reclaim narrative",
    ),
}


_STRATEGY_INPUT_FIELDS = {
    "trend_pullback": ("4h", "1h", "current_price"),
    "volatility_breakout": ("1h", "current_price"),
    "mean_reversion": ("15m", "current_price"),
    "liquidation_cascade": ("1h", "open_interest", "open_interest_timestamps_ms",
                            "recent_trades", "funding_rate", "liquidation_events"),
    "orderflow_momentum": ("15m", "orderbook", "orderbook_timestamp_ms",
                           "recent_trades", "recent_trades_timestamp_ms",
                           "trade_flow_history", "liquidation_events"),
    "relative_strength": ("4h", "correlation_universe", "sector_peer_universe"),
    "smc": ("15m", "1h", "4h", "1d", "1w", "smt_universe"),
}


def _strategy_data_usage(strategy_id, data, smc_result=None):
    """Expose actual generator input availability without imposing shared gates."""
    fields = _STRATEGY_INPUT_FIELDS.get(strategy_id, ())
    inputs = {}
    minimum_candles = {
        "trend_pullback": {"4h": 60, "1h": 30},
        "volatility_breakout": {"1h": 45},
        "mean_reversion": {"15m": 25},
        "liquidation_cascade": {"1h": 21},
        "orderflow_momentum": {"15m": 15},
        "relative_strength": {"4h": 55},
        "smc": {"15m": 1, "1h": 1, "4h": 1, "1d": 1, "1w": 1},
    }.get(strategy_id, {})
    shared_snapshot = data.get("shared_market_evidence") or {}
    shared_sources = shared_snapshot.get("sources") or {}
    symbol = str(data.get("symbol") or "").upper()
    benchmark_keys = (
        ["ETH"] if symbol.startswith("BTC/") else
        ["BTC"] if symbol.startswith("ETH/") else ["BTC", "ETH"]
    )
    for field in fields:
        value = data.get(field)
        if field in minimum_candles:
            available = len(value or []) >= minimum_candles[field]
            status = "AVAILABLE" if available else "INSUFFICIENT_HISTORY"
        elif field == "current_price":
            # _current_price falls back to the last fully closed 15m candle.
            available = value is not None or bool(data.get("15m"))
            status = "AVAILABLE" if available else "UNAVAILABLE"
        elif field == "orderbook":
            source_state = (shared_sources.get("orderbook") or {}).get("state")
            available = (
                source_state == "FRESH" if source_state is not None
                else isinstance(value, dict) and bool(value.get("bids")) and bool(value.get("asks"))
            )
            status = "AVAILABLE" if available else source_state or "UNAVAILABLE"
        elif field == "open_interest":
            oi_evidence = shared_snapshot.get("open_interest") or {}
            available = (
                oi_evidence.get("state") == "FRESH" and int(oi_evidence.get("count") or 0) >= 2
                if shared_snapshot else len(value or []) >= 2
            )
            status = (
                "AVAILABLE" if available else
                "INSUFFICIENT_HISTORY" if int(oi_evidence.get("count") or len(value or [])) < 2
                else oi_evidence.get("state") or "INSUFFICIENT_HISTORY"
            )
        elif field == "open_interest_timestamps_ms":
            available = len(value or []) >= 2
            status = "AVAILABLE" if available else "INSUFFICIENT_HISTORY"
        elif field == "recent_trades":
            trade_evidence = shared_snapshot.get("trades") or {}
            valid_count = int(trade_evidence.get("trade_count") or 0)
            available = (
                trade_evidence.get("state") == "FRESH" and valid_count >= 20
                if shared_snapshot else len(value or []) >= 20
            )
            status = (
                "AVAILABLE" if available else
                "INSUFFICIENT_DATA" if valid_count < 20
                else trade_evidence.get("state") or "INSUFFICIENT_DATA"
            )
        elif field == "funding_rate":
            funding_evidence = shared_snapshot.get("funding") or {}
            available = (
                funding_evidence.get("state") == "FRESH"
                if shared_snapshot and value else bool(value)
            )
            status = "AVAILABLE" if available else funding_evidence.get("state") or "UNAVAILABLE"
        elif field.endswith("_timestamps_ms"):
            available = bool(value)
            status = "AVAILABLE" if available else "UNAVAILABLE"
        elif field == "correlation_universe":
            has_universe = isinstance(value, dict) and bool(value)
            available = has_universe and all(
                len(value.get(key) or []) >= 55 for key in benchmark_keys
            )
            status = (
                "AVAILABLE" if available else
                "INSUFFICIENT_HISTORY" if has_universe else "UNAVAILABLE"
            )
        elif field == "sector_peer_universe":
            available = isinstance(value, dict) and bool(value)
            status = "AVAILABLE" if available else "OPTIONAL_UNAVAILABLE"
        elif field in {"smt_universe"}:
            available = isinstance(value, dict) and bool(value)
            status = "AVAILABLE" if available else "OPTIONAL_UNAVAILABLE"
        else:
            available = bool(value)
            status = "AVAILABLE" if available else "UNAVAILABLE"
        inputs[field] = status
    if strategy_id == "smc":
        inputs["smc_specialist_result"] = (
            "AVAILABLE" if isinstance(smc_result, dict) and smc_result else "UNAVAILABLE"
        )
    shared = data.get("shared_market_evidence") or {}
    sources = shared.get("sources") or {}
    relevant_sources = {
        key: value for key, value in sources.items()
        if key in {
            "ohlcv", "orderbook", "trades", "cvd", "liquidations",
            "open_interest", "funding",
        }
    }
    specialist_inputs = {}
    for motor in STRATEGY_SPECIALIST_MOTORS.get(strategy_id, ()):
        records = [
            item for item in (data.get("specialist_evidence") or [])
            if isinstance(item, dict) and item.get("motor") == motor
            and item.get("status") == "COMPLETED"
        ]
        specialist_inputs[motor] = {
            "state": "AVAILABLE" if records else "NOT_INVOKED_OR_UNAVAILABLE",
            "calls": len(records),
            "event_id_count": sum(len(item.get("event_ids") or []) for item in records),
        }
    return {
        "generator_inputs": inputs,
        "analysis_features": list(_STRATEGY_ANALYSIS_FEATURES.get(strategy_id, ())),
        "shared_source_status": relevant_sources,
        "specialist_motor_inputs": specialist_inputs,
        "note": "Specialist outputs are read-only shared evidence; strategy rules and decisions remain independent.",
    }


class SevenStrategyLab:
    """Legacy comparison harness. Live and standard replay use SMCModelSuite."""

    live_smc_only = False

    def __init__(self, decision_engine=None):
        # The main engine injects its one decision authority. Standalone use
        # remains supported for strategy-lab tests and research tooling.
        self.decision_engine = decision_engine or DecisionEngine()

    @analysis_scope
    def classify_regime(self, data):
        """Expose the same regime classifier used by analyze for scoped statistics."""
        return _regime(data)

    def prepare_smc_advisory_evidence(self, data, *, regime=None, specialist_evidence=None,
                                      killzone_analysis=None):
        """Run read-only advisory models before SMC builds its entry/risk plan.

        The returned snapshot is reused by ``analyze`` so each model runs once.
        Advisory models publish observations only; they never create a setup,
        choose a trade direction, or bypass the shared filter.
        """
        ensure_trace(data)
        scope = dict(data) if isinstance(data, dict) else {}
        if not isinstance(scope.get("shared_market_evidence"), dict):
            from shared.market_data_services import build_shared_market_evidence
            scope["shared_market_evidence"] = build_shared_market_evidence(scope)
        regime = regime if isinstance(regime, dict) else _regime(scope)
        if not self.live_smc_only:
            return {
                "data": scope,
                "regime": regime,
                "model_evidence": {},
                "motor_status": {},
                "specialist_evidence": {},
            }
        if specialist_evidence is None:
            specialist_evidence = scope.get("specialist_evidence") or ()
        scope["specialist_evidence"] = specialist_evidence
        from shared.specialist_metrics import analyze_relative_strength
        try:
            relative = analyze_relative_strength(scope)
            if not isinstance(relative, dict):
                raise TypeError("Relative strength evidence must be a mapping")
        except Exception as exc:
            logging.getLogger(__name__).warning(
                "SMC advisory motor relative_strength failed: %s", type(exc).__name__
            )
            relative = {"state": "ERROR", "direction": None}
        relative["role"] = "SHARED_SPECIALIST"
        relative["setup_generation"] = False
        relative["data_usage"] = _strategy_data_usage("relative_strength", scope)
        specialist_snapshot = {"relative_strength": relative}
        scope["shared_specialist_evidence"] = specialist_snapshot
        model_evidence, motor_status = {}, {}
        scope["_smc_model_evidence"] = model_evidence
        from strategies.smc.models import trend, breakout, mean_reversion, orderflow
        model_evidence["relative_strength"] = {
            key: relative[key]
            for key in ("state", "direction", "sample_count", "relative_alpha_12x4h")
            if key in relative
        }
        motor_status["relative_strength"] = relative.get("state") or "UNAVAILABLE"
        record_stage(
            scope, "SMC_MOTOR_EVIDENCE", source="relative_strength",
            availability=motor_status["relative_strength"],
        )
        motors = {
            "trend_pullback": lambda: trend.analyze_evidence(scope),
            "volatility_breakout": lambda: breakout.analyze_evidence(scope),
            "mean_reversion": lambda: mean_reversion.analyze_evidence(scope, regime),
            "orderflow_momentum": lambda: orderflow.analyze_evidence(scope),
        }
        for key, run in motors.items():
            try:
                run()
                motor_status[key] = "AVAILABLE" if key in model_evidence else "UNAVAILABLE"
            except Exception as exc:
                model_evidence.pop(key, None)
                motor_status[key] = "ERROR"
                logging.getLogger(__name__).warning(
                    "SMC advisory motor %s failed: %s", key, type(exc).__name__
                )
            record_stage(scope, "SMC_MOTOR_EVIDENCE", source=key, availability=motor_status[key])
        killzone_models = []
        if Config.KILLZONE_ENABLED:
            from strategies.smc.models.killzone import analyze_evidence
            try:
                state, observations, killzone_models = analyze_evidence(scope, killzone_analysis)
            except Exception as exc:
                logging.getLogger(__name__).warning("Killzone evidence unavailable | %s", type(exc).__name__)
                state, observations = "ERROR", []
            model_evidence["killzone"] = {"observations": observations, "setup_generation": False}
            motor_status["killzone"] = state
            record_stage(scope, "SMC_MOTOR_EVIDENCE", source="killzone", availability=state)
        return {
            "data": scope,
            "regime": regime,
            "killzone_models": killzone_models,
            "model_evidence": model_evidence,
            "motor_status": motor_status,
            "specialist_evidence": specialist_snapshot,
        }

    @analysis_scope
    def _generate_native_candidates(self, evaluators, data, regime, smc_result, specialist_evidence):
        """Run native evaluators without applying any shared eligibility policy."""
        # Stage 1: each strategy only creates its own setup. No common risk,
        # edge, ranking, fee, or portfolio gate runs in these evaluators.
        generated = []
        results = []
        for strategy_id, evaluator in evaluators.items():
            try:
                candidate = evaluator()
                if candidate is None:
                    reason = _setup_diagnostic(strategy_id, data, regime, smc_result=smc_result)
                    status = (
                        "MISSING_DATA" if "MISSING_DATA:" in reason
                        else "INVALID_DATA" if "INVALID_DATA:" in reason
                        else "INSUFFICIENT_HISTORY" if "INSUFFICIENT_HISTORY:" in reason
                        else "CONDITION_NOT_MET" if (
                            "CONDITION_NOT_MET:" in reason or "REGIME_MISMATCH:" in reason
                            or strategy_id == "orderflow_momentum"
                        )
                        else "NO_SETUP"
                    )
                    results.append({
                        "strategy_id": strategy_id,
                        "strategy": STRATEGY_NAMES[strategy_id],
                        "status": status,
                        "reason": reason,
                        "rejection_stage": "STRATEGY_GENERATOR",
                        "rejection_reasons": [reason],
                        "data_usage": _strategy_data_usage(strategy_id, data, smc_result),
                    })
                    record_stage(
                        data,
                        "STRATEGY_SETUP",
                        timestamp_ms=data.get("snapshot_timestamp_ms"),
                        source=f"STRATEGY:{strategy_id}",
                        freshness="UNKNOWN",
                        availability="UNAVAILABLE",
                        reason=reason,
                        strategy=strategy_id,
                        filter_result="NOT_REACHED",
                        decision=None,
                    )
                    continue
                candidate = dict(candidate)
                candidate["shared_specialist_evidence"] = {
                    key: {field: value for field, value in evidence.items() if field != "data_usage"}
                    for key, evidence in specialist_evidence.items()
                }
                candidate["strategy_id"] = strategy_id
                candidate["strategy"] = STRATEGY_NAMES[strategy_id]
                candidate["status"] = "RAW_SETUP"
                # Gözlemlenebilirlik: adayın kurulum kimliği (aynı analizde benzersiz).
                candidate["setup_id"] = "setup-{}-{:02d}".format(strategy_id, len(generated) + 1)
                candidate["regime_fit"] = round(_regime_fit(strategy_id, regime), 3)
                candidate["data_usage"] = _strategy_data_usage(strategy_id, data, smc_result)
                generated.append(candidate)
                results.append(candidate)
                record_stage(
                    data,
                    "STRATEGY_SETUP",
                    timestamp_ms=data.get("snapshot_timestamp_ms"),
                    source=f"STRATEGY:{strategy_id}",
                    freshness="UNKNOWN",
                    availability="AVAILABLE",
                    strategy=strategy_id,
                    setup_id=candidate["setup_id"],
                    detail={"direction": candidate.get("direction"), "entry_type": candidate.get("entry_type")},
                )
            except Exception as exc:
                results.append({
                    "strategy_id": strategy_id,
                    "strategy": STRATEGY_NAMES[strategy_id],
                    "status": "ERROR",
                    "reason": f"{type(exc).__name__}: {exc}",
                    "data_usage": _strategy_data_usage(strategy_id, data, smc_result),
                })
                record_stage(
                    data,
                    "STRATEGY_SETUP",
                    timestamp_ms=data.get("snapshot_timestamp_ms"),
                    source=f"STRATEGY:{strategy_id}",
                    freshness="UNKNOWN",
                    availability="ERROR",
                    reason=f"{type(exc).__name__}: {exc}",
                    strategy=strategy_id,
                    filter_result="NOT_REACHED",
                )
        return generated, results

    def _filter_candidates(self, generated, data, regime, model_evidence):
        """Apply the common gate in generator order and preserve rejected candidates for diagnostics."""
        # Stage 2: the only shared eligibility gate. All five strategies
        # arrive here under identical rules. It owns geometry, stop-risk,
        # execution friction, and minimum net-RR checks.
        def _record_common_filter(candidate, filter_result, reason=None):
            # Gözlemlenebilirlik: her adayın ortak filtre sonucu trace'e yazılır.
            record_stage(
                data,
                "COMMON_FILTER",
                timestamp_ms=data.get("snapshot_timestamp_ms"),
                source="COMMON_FILTER",
                freshness="UNKNOWN",
                availability="AVAILABLE" if filter_result == "PASSED" else "REJECTED",
                reason=reason,
                strategy=candidate.get("strategy_id"),
                setup_id=candidate.get("setup_id"),
                filter_result=filter_result,
                decision=None,
            )

        book = (data.get("shared_market_evidence") or {}).get("orderbook") or {}
        spread = book.get("spread_pct") if isinstance(book, dict) else None
        observed_spread_rate = None
        if isinstance(spread, (int, float)) and math.isfinite(spread) and spread >= 0 and book.get("state") == "FRESH":
            observed_spread_rate = max(float(Config.STOP_SPREAD_BUFFER_RATE), spread / 100)

        eligible = []
        smc_geometries = set()
        session_events = set()
        for candidate in generated:
            # All five strategies share one structural geometry filter.
            # Raw candidates must have valid entry/stop/three targets after
            # applying confirmed swing invalidation and opposing liquidity targets.
            if not all(
                candidate.get(key) is not None for key in ("stop_loss", "tp1", "tp2", "tp3")
            ):
                geometry_reason = _finalize_candidate_geometry(
                    candidate, _structure_candle_sets(data), target_tails=_structure_target_tails(data),
                )
                if geometry_reason:
                    candidate["status"] = "BLOCKED_COMMON_FILTER"
                    candidate["rejection_stage"] = "COMMON_FILTER"
                    candidate["rejection_reasons"] = [geometry_reason]
                    _record_common_filter(candidate, "REJECTED", geometry_reason)
                    continue
                # _finalize_candidate_geometry mutates candidate with stop_loss, tp1, tp2, tp3
                # Fall through to geometry validation below.

            _snap_candidate_to_exchange_tick(candidate, data.get("tick_size"))
            if self.live_smc_only and candidate["strategy_id"] == "smc" and Config.SMC_FOUR_TARGETS:
                fees = {
                    "maker_fee_rate": data.get("maker_fee_rate") if data.get("maker_fee_rate") is not None else Config.MAKER_FEE_RATE,
                    "taker_fee_rate": data.get("taker_fee_rate") if data.get("taker_fee_rate") is not None else Config.TAKER_FEE_RATE,
                    "spread_rate": observed_spread_rate if observed_spread_rate is not None else Config.STOP_SPREAD_BUFFER_RATE,
                    "slippage_rate": Config.STOP_SLIPPAGE_BUFFER_RATE,
                }
                entry_type = str(candidate.get("entry_type") or "MARKET").upper()
                tp = early_target(candidate.get("direction"), candidate.get("entry"), candidate.get("stop_loss"),
                                  entry_type, candidate.get("tick_size"), fees, max(EARLY_NET_R, Config.MIN_TP1_RR))
                if tp is None:
                    candidate.update(status="BLOCKED_COMMON_FILTER", rejection_stage="COMMON_FILTER",
                                     rejection_reasons=["EARLY_TP1_UNAVAILABLE"])
                    _record_common_filter(candidate, "REJECTED", "EARLY_TP1_UNAVAILABLE")
                    continue
                candidate.update(tp1=tp, tp2=candidate["tp1"], tp3=candidate["tp2"], tp4=candidate["tp3"])
                risk_distance = abs(float(candidate["entry"]) - float(candidate["stop_loss"]))
                for key in TP_KEYS:
                    candidate[f"rr_{key}"] = round(abs(float(candidate[key]) - float(candidate["entry"])) / risk_distance, 4)
            # Validate geometry for ALL candidates (including SMC with pre-populated targets).
            direction = str(candidate.get("direction") or "").upper()
            try:
                entry = float(candidate.get("entry"))
                stop = float(candidate.get("stop_loss"))
                targets = list(map(float, target_prices(candidate)))
                geometry_ok = valid_geometry(direction, entry, stop, targets)
            except (TypeError, ValueError, OverflowError):
                geometry_ok = False
            if not geometry_ok:
                candidate["status"] = "BLOCKED_COMMON_FILTER"
                candidate["rejection_stage"] = "COMMON_FILTER"
                candidate["rejection_reasons"] = ["INVALID_OR_INCONSISTENT_SETUP_GEOMETRY"]
                _record_common_filter(candidate, "REJECTED", "INVALID_OR_INCONSISTENT_SETUP_GEOMETRY")
                continue
            model_id = candidate.get("model_id")
            poi = candidate.get("killzone_poi")
            if model_id and (not poi or not poi[0] <= entry <= poi[1]):
                candidate.update(status="BLOCKED_COMMON_FILTER", rejection_stage="COMMON_FILTER",
                                 rejection_reasons=["KILLZONE_ENTRY_OUTSIDE_TICK_ALIGNED_POI"])
                _record_common_filter(candidate, "REJECTED", "KILLZONE_ENTRY_OUTSIDE_TICK_ALIGNED_POI")
                continue

            # Execution eligibility also belongs to this one shared gate.
            # Far LIMIT plans stay valid; an impossible-side LIMIT or stale/far
            # MARKET entry is rejected here for every strategy by identical rules.
            entry_type = str(candidate.get("entry_type") or "MARKET").upper()
            current_price = _current_price(data)
            # Preserve observable regime and proximity evidence for ranking.
            # These are heuristic context features, not win probabilities.
            candidate["regime_fit"] = _regime_fit(candidate.get("strategy_id"), regime)
            execution_rejection = None
            if entry_type not in {"MARKET", "LIMIT"}:
                execution_rejection = "UNSUPPORTED_ENTRY_TYPE"
            elif current_price is not None:
                distance_pct = abs(entry - current_price) / current_price
                candidate["entry_distance_pct"] = distance_pct
                if (direction == "LONG" and current_price >= min(targets)) or (
                    direction == "SHORT" and current_price <= max(targets)
                ):
                    execution_rejection = "TP1_ALREADY_REACHED"
                elif entry_type == "MARKET":
                    if not market_entry_distance_ok(entry, current_price):
                        execution_rejection = "MARKET_ENTRY_TOO_FAR"
                elif direction == "LONG" and entry >= current_price:
                    execution_rejection = "LONG_LIMIT_NOT_BELOW_MARKET"
                elif direction == "SHORT" and entry <= current_price:
                    execution_rejection = "SHORT_LIMIT_NOT_ABOVE_MARKET"
            if execution_rejection:
                candidate["status"] = "BLOCKED_COMMON_FILTER"
                candidate["rejection_stage"] = "COMMON_FILTER"
                candidate["rejection_reasons"] = [execution_rejection]
                _record_common_filter(candidate, "REJECTED", execution_rejection)
                continue

            # SMC can carry fully verified structural levels without an ATR
            # field in its legacy risk payload. Recover volatility only from
            # the actual closed 15m candles; do not bypass the ATR floor.
            _ensure_observed_atr(candidate, data)
            candidate["_market_maker_fee_rate"] = data.get("maker_fee_rate")
            candidate["_market_taker_fee_rate"] = data.get("taker_fee_rate")
            candidate["_market_spread_rate"] = observed_spread_rate
            validation = _risk_validate_candidate(candidate)
            candidate.pop("_market_maker_fee_rate", None)
            candidate.pop("_market_taker_fee_rate", None)
            candidate.pop("_market_spread_rate", None)
            candidate["risk_validation"] = {
                key: value for key, value in validation.items() if key != "risk_plan"
            }
            if not validation.get("eligible"):
                candidate["status"] = "BLOCKED_COMMON_FILTER"
                candidate["rejection_stage"] = "COMMON_FILTER"
                candidate["rejection_reasons"] = [
                    validation.get("reason") or "COMMON_RISK_FILTER_REJECTED"
                ]
                _record_common_filter(
                    candidate, "REJECTED",
                    validation.get("reason") or "COMMON_RISK_FILTER_REJECTED",
                )
                continue

            risk_plan = validation["risk_plan"] or {}
            candidate["risk_plan"] = risk_plan
            candidate["partial_exit_weights"] = (
                risk_plan.get("partial_exit_weights") or _configured_partial_tp_weights()
            )
            candidate["estimated_net_rr"] = validation.get("weighted_net_rr")
            candidate["entry_type"] = entry_type
            geometry = (direction, entry, stop)
            session_event = (direction, (candidate.get("killzone") or {}).get("level_id"))
            if model_id and (geometry in smc_geometries or session_event in session_events):
                candidate.update(status="BLOCKED_COMMON_FILTER", rejection_stage="COMMON_FILTER",
                                 rejection_reasons=["KILLZONE_DUPLICATE_OPPORTUNITY"])
                _record_common_filter(candidate, "REJECTED", "KILLZONE_DUPLICATE_OPPORTUNITY")
                continue
            if candidate["strategy_id"] == "smc":
                if model_id:
                    smc_geometries.add(geometry)
                    session_events.add(session_event)
                # Do not discard native SMC when duplicate Killzone geometry is seen.
                # The latter can still fail the final execution preflight.
                if self.live_smc_only:
                    from strategies.smc.models.evidence import apply_support_to_smc, normalized_conflict
                    apply_support_to_smc(candidate, model_evidence)
                    conflict = normalized_conflict(
                        direction, model_evidence, graduated=Config.SMC_MOTOR_GRADUATED_SCORE,
                    )
                    candidate["smc_motor_conflict"] = conflict
                    has_support = any(vote["direction"] == direction for vote in conflict["votes"])
                    candidate["smc_motor_support_verified"] = has_support
                    if Config.SMC_MOTOR_REQUIRE_SUPPORT and not has_support:
                        candidate.update(
                            status="WAIT_NO_MOTOR_SUPPORT",
                            reason="SMC yönünü destekleyen alt motor yok.",
                            rejection_stage="MOTOR_SUPPORT",
                            rejection_reasons=["SMC_NO_ALIGNED_MOTOR_SUPPORT"],
                        )
                        _record_common_filter(candidate, "PASSED")
                        continue
                    if Config.SMC_MOTOR_CONFLICT_WAIT and conflict["would_wait"]:
                        candidate.update(
                            status="WAIT_MOTOR_CONFLICT",
                            rejection_stage="MOTOR_CONFLICT",
                            rejection_reasons=["NORMALIZED_STRONG_COUNTEREVIDENCE"],
                        )
                        _record_common_filter(candidate, "PASSED")
                        continue
                    candidate["smc_motor_graduated_verified"] = Config.SMC_MOTOR_GRADUATED_SCORE
            candidate["status"] = "FILTERED_SETUP"
            eligible.append(candidate)
            _record_common_filter(candidate, "PASSED")
        return eligible

    def _select_candidate(self, eligible, market_preflight):
        """Select one candidate, retrying in ranking order after a failed MARKET preflight."""
        # Stage 3: one deterministic authority selects exactly one complete
        # candidate. No strategy can bypass the common filter or win via an
        # unvalidated historical-performance promotion flag.
        selected = self.decision_engine.select_strategy_candidate(eligible)
        while selected is not None and selected["entry_type"] == "MARKET" and market_preflight is not None:
            safe, reason = market_preflight(selected)
            if safe:
                break
            selected.update(status="BLOCKED_ENTRY_PREFLIGHT", rejection_stage="MARKET_PREFLIGHT",
                            rejection_reasons=[reason])
            selected = self.decision_engine.select_strategy_candidate(eligible)
        for candidate in eligible:
            candidate["selected"] = candidate is selected
            if candidate is selected:
                candidate["status"] = "SELECTED"
            elif candidate["status"] != "BLOCKED_ENTRY_PREFLIGHT":
                candidate["status"] = "FILTERED_NOT_SELECTED"
                candidate["rejection_stage"] = "SINGLE_DECISION"
                candidate["rejection_reasons"] = ["Another eligible setup ranked higher"]
        return selected

    def analyze(self, data, smc_result=None, performance_by_strategy=None, *, market_preflight=None, smc_advisory=None):
        """Run five independent setup generators, one shared filter, one selector."""
        ensure_trace(data)
        if not isinstance(smc_advisory, dict):
            smc_advisory = self.prepare_smc_advisory_evidence(
                data, killzone_analysis=(smc_result or {}).get("analysis")
            )
        if isinstance(smc_advisory.get("data"), dict):
            data = smc_advisory["data"]
        if not isinstance(data.get("shared_market_evidence"), dict):
            from shared.market_data_services import build_shared_market_evidence
            data = dict(data)
            data["shared_market_evidence"] = build_shared_market_evidence(data)
        regime = smc_advisory.get("regime") if isinstance(smc_advisory.get("regime"), dict) else _regime(data)
        record_stage(
            data,
            "SHARED_MARKET_EVIDENCE",
            timestamp_ms=data.get("snapshot_timestamp_ms"),
            source="SHARED_ANALYSIS_SERVICES",
            freshness="UNKNOWN",
            availability="AVAILABLE",
            detail={
                "regime": regime.get("label"),
                "regime_trend": regime.get("trend"),
                "note": "Shared services produce market evidence only; strategy decisions stay in each generator.",
            },
        )
        evaluators = {
            "trend_pullback": lambda: _trend_pullback(data),
            "volatility_breakout": lambda: _volatility_breakout(data),
            "mean_reversion": lambda: _mean_reversion(data, regime),
            "orderflow_momentum": lambda: _orderflow_momentum(data),
            "smc": lambda: _smc_candidate(smc_result, data),
        }

        if self.live_smc_only:
            evaluators = {"smc": evaluators["smc"]}
        expected = LIVE_SETUP_STRATEGY_IDS if self.live_smc_only else TRADE_STRATEGY_IDS
        if set(evaluators) != expected:
            raise RuntimeError("Trade generator registry does not match its role policy.")

        # Evidence-only specialists never return trade candidates.
        specialist_evidence = smc_advisory.get("specialist_evidence") or {}
        model_evidence = smc_advisory.get("model_evidence") or {}
        motor_status = smc_advisory.get("motor_status") or {}
        if not specialist_evidence:
            from shared.specialist_metrics import (
                analyze_relative_strength, analyze_liquidation_pressure,
            )
            try:
                relative = analyze_relative_strength(data)
                if not isinstance(relative, dict):
                    raise TypeError("Relative strength evidence must be a mapping")
            except Exception as exc:
                if not self.live_smc_only:
                    raise
                logging.getLogger(__name__).warning(
                    "SMC advisory motor relative_strength failed: %s", type(exc).__name__
                )
                relative = {"state": "ERROR", "direction": None}
            specialist_evidence = {"relative_strength": relative}
            if not self.live_smc_only:
                # OI/funding change alone cannot identify a directional liquidation.
                specialist_evidence["liquidation_cascade"] = analyze_liquidation_pressure(data)
        allowed_specialists = {"relative_strength"} if self.live_smc_only else SPECIALIST_IDS
        if set(specialist_evidence) != allowed_specialists:
            raise RuntimeError("Evidence-only specialist registry is inconsistent.")
        for specialist_id, evidence in specialist_evidence.items():
            evidence["role"] = "SHARED_SPECIALIST"
            evidence["setup_generation"] = False
            evidence["data_usage"] = _strategy_data_usage(specialist_id, data, smc_result)
        data = dict(data, shared_specialist_evidence=specialist_evidence)
        if self.live_smc_only:
            data["_smc_model_evidence"] = model_evidence


        generated, results = self._generate_native_candidates(
            evaluators, data, regime, smc_result, specialist_evidence,
        )

        # The legacy research lab can still reproduce historical comparisons.
        # The live SMC suite never calls the legacy Killzone plan generator.
        native_results = list(results)
        killzone_models = list(smc_advisory.get("killzone_models") or [])
        alternatives = []
        killzone_error = None
        if Config.KILLZONE_ENABLED and not self.live_smc_only:
            from strategies.smc.strategy import generate_killzone

            try:
                alternatives, killzone_models = generate_killzone(smc_result, data)
            except (TypeError, ValueError, KeyError, AttributeError, OverflowError) as exc:
                logging.getLogger(__name__).warning("Killzone evidence unavailable | %s", type(exc).__name__)
                killzone_error = f"KILLZONE_EVALUATION_ERROR:{type(exc).__name__}"
                alternatives = []
            for item in alternatives:
                item["setup_id"] = f"setup-smc-{len(generated) + 1:02d}"
                item["data_usage"] = _strategy_data_usage("smc", data, smc_result)
                generated.append(item)

        eligible = self._filter_candidates(generated, data, regime, model_evidence)

        selected = self._select_candidate(eligible, market_preflight)
        if self.live_smc_only and selected and Config.SEYIR_V2_SHADOW:
            from pusula.seyir_v2 import review
            if note := review(data, selected):
                selected["seyir_v2"] = note

        status_rank = {
            "SELECTED": 4, "FILTERED_NOT_SELECTED": 3, "BLOCKED_ENTRY_PREFLIGHT": 2,
            "BLOCKED_COMMON_FILTER": 1, **dict.fromkeys(MOTOR_WAIT_STATUSES, 2),
        }
        if alternatives:
            smc_index = next(i for i, item in enumerate(results) if item["strategy_id"] == "smc")
            results[smc_index] = max(
                [results[smc_index], *alternatives],
                key=lambda item: status_rank.get(item["status"], 0),
            )

        status_counts = {}
        rejection_stage_counts = {}
        diagnostic_rows = []
        for item in results:
            status = item.get("status", "UNKNOWN")
            status_counts[status] = status_counts.get(status, 0) + 1
            stage = item.get("rejection_stage")
            if stage:
                rejection_stage_counts[stage] = rejection_stage_counts.get(stage, 0) + 1
            diagnostic_rows.append({
                "strategy_id": item["strategy_id"],
                "status": status,
                "direction": item.get("direction"),
                **({"smc_motor_conflict": item["smc_motor_conflict"]} if "smc_motor_conflict" in item else {}),
                "entry_type": item.get("entry_type"),
                "rejection_stage": stage,
                "reason": item.get("reason"),
                "rejection_reasons": list(item.get("rejection_reasons") or []),
                "selected": item is selected,
            })

        # Group entry variants by the original opportunity so one market event
        # does not inflate model production, rejection or selection statistics.
        model_candidates = {}
        for item in alternatives:
            key = (item["model_id"], item["direction"], item["killzone"]["level_id"])
            model_candidates.setdefault(key, []).append(item)
        for variants in model_candidates.values():
            item = max(variants, key=lambda option: status_rank.get(option["status"], 0))
            killzone_models.append({
                "model_id": item["model_id"], "status": item["status"],
                "reason": next(iter(item.get("rejection_reasons") or ()), None),
                "raw": True, "verified": True, "selected": item is selected,
            })

        from strategies.smc.killzone_models import MODEL_NAMES
        context = ((smc_result or {}).get("analysis") or {}).get("killzone") or {}
        model_evaluations = []
        if Config.KILLZONE_ENABLED and context.get("enabled"):
            for model_id in MODEL_NAMES:
                rows = [row for row in killzone_models if row["model_id"] == model_id]
                in_window = bool(context.get("silver") if model_id == "SILVER_BULLET" else context.get("active"))
                model_evaluations.append({
                    "model_id": model_id, "in_window": in_window,
                    "opportunities": len(rows),
                    "verified": sum(bool(row.get("verified")) for row in rows),
                    "selected": sum(bool(row.get("selected")) for row in rows),
                    "reason": killzone_error or (None if rows else "NO_15M_MODEL_PATTERN" if in_window else "OUTSIDE_MODEL_WINDOW"),
                })

        # Veri kullanım raporu: yalnızca gözlemlenebilirlik. Seçim bittikten
        # sonra, her stratejinin NİHAİ durumu, jeneratör girdi durumu ve ortak
        # filtre sonucu birleştirilir; karar mantığını etkilemez.
        data_usage = []
        for item in results:
            status = item.get("status")
            usage = item.get("data_usage") or {}
            row = {
                "strategy_id": item["strategy_id"],
                "strategy": item.get("strategy") or STRATEGY_NAMES[item["strategy_id"]],
                "status": status,
                "setup_produced": _setup_produced(status),
                "common_filter_result": _common_filter_result(status),
                "trace_id": trace_id(data),
                "generator_inputs": dict(usage.get("generator_inputs") or {}),
                "analysis_features": list(usage.get("analysis_features") or []),
                "shared_source_status": dict(usage.get("shared_source_status") or {}),
            }
            if status in MOTOR_WAIT_STATUSES or status in {"BLOCKED_COMMON_FILTER", "BLOCKED_ENTRY_PREFLIGHT"}:
                row["filter_reasons"] = list(item.get("rejection_reasons") or [])
            elif status == "FILTERED_NOT_SELECTED":
                row["filter_reasons"] = [
                    "SINGLE_DECISION: " + " ".join(item.get("rejection_reasons") or [])
                ]
            else:
                row["filter_reasons"] = []
            if row["setup_produced"]:
                row["missing_reason"] = None
            else:
                reasons = [item.get("reason")] + list(item.get("rejection_reasons") or [])
                row["missing_reason"] = next((text for text in reasons if text), None)
            data_usage.append(row)

        return {
            "version": 3,
            "symbol": data.get("symbol"),
            "trace_id": trace_id(data),
            "pipeline": ["SMC_WITH_KILLZONE_AND_ADVISORY_MOTORS" if self.live_smc_only
                         else "FIVE_INDEPENDENT_GENERATORS", "ONE_COMMON_FILTER", "ONE_FINAL_DECISION"],
            "diagnostics": {
                "strategy_count": len(diagnostic_rows),
                "raw_setup_count": len(generated),
                "common_filter_passed_count": sum(item.get("status") in COMMON_FILTER_PASSED for item in generated),
                "specialist_count": len(specialist_evidence),
                "candidate_count": len(generated),
                "validated_candidate_count": len(eligible),
                "selected_strategy_id": selected.get("strategy_id") if selected else None,
                "status_counts": status_counts,
                "rejection_stage_counts": rejection_stage_counts,
                "strategies": diagnostic_rows,
                "killzone_models": killzone_models,
                "killzone_evaluations": model_evaluations,
                "native_strategies": [
                    {"strategy_id": item["strategy_id"], "status": item["status"],
                     "reason": item.get("reason"), "rejection_reasons": list(item.get("rejection_reasons") or []),
                     "selected": item is selected}
                    for item in native_results
                ],
            },
            "regime": regime,
            "specialist_evidence": specialist_evidence,
            "smc_motor_wait_reason": next((
                row["reason"] for row in diagnostic_rows
                if selected is None and row["status"] == "WAIT_NO_MOTOR_SUPPORT"
            ), None),
            "smc_advisory": {key: {"state": value, **model_evidence.get(key, {})}
                             for key, value in motor_status.items()},
            "strategies": results,
            "data_usage": data_usage,
            "candidate_count": len(generated),
            "validated_candidate_count": len(eligible),
            "selected": selected,
            "selection_method": ("native_smc_with_session_evidence_then_common_filter" if self.live_smc_only
                                 else "single_common_filter_then_killzone_priority_strength_net_rr_rank"),
            "performance_status": "OBSERVATIONAL_ONLY_NOT_AN_ELIGIBILITY_GATE",
            "warning": (
                "Strategy-native setup rules remain inside each generator. All shared risk, "
                "execution-cost and minimum-net-RR checks run once in the common filter. "
                "Historical strategy performance is observational and does not suppress setup generation."
            ),
        }


class SMCModelSuite(SevenStrategyLab):
    """One SMC setup family with session models and read-only advisory motors."""

    live_smc_only = True
