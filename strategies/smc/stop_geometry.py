"""SMC-only stop placement. No strategy-specific changes leak into shared risk."""
import math

from config import Config
from shared.analysis_services import _value


def positive(value):
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) and value > 0 else None


def confirmed_swings(bars, direction, *, intact=True):
    """Two-left/two-right confirmed pivots from closed candles, newest first."""
    sample = list(bars or [])[-120:]
    if len(sample) < 5:
        return []
    field = "low" if direction == "LONG" else "high"
    values = [positive(_value(bar, field)) for bar in sample]
    if any(value is None for value in values):
        return []
    result = []
    for i in range(len(values)-3, 1, -1):
        pivot = values[i]
        neighbors = values[i-2:i] + values[i+1:i+3]
        later = values[i+1:]
        if direction == "LONG":
            valid = pivot < min(neighbors) and (not intact or pivot <= min(later))
        else:
            valid = pivot > max(neighbors) and (not intact or pivot >= max(later))
        if valid:
            result.append(pivot)
    return result


def structural_stop(direction, entry, poi_edge, atr, primary, secondary=(),
                    confirmed_anchor=None, existing_stop=None):
    """Protect a real swing/sweep, then add clearance and a volatility floor.

    Prefer a local intact swing beyond the POI. Use a secondary-timeframe
    swing when local evidence is absent or the higher-timeframe level is
    within one local ATR behind it. A confirmed sweep/event anchor can
    never be moved inward. No arbitrary POI-only fallback.
    """
    entry, edge, atr = positive(entry), positive(poi_edge), positive(atr)
    if None in (entry, edge, atr) or direction not in {"LONG", "SHORT"}:
        return None
    sign = 1 if direction == "LONG" else -1
    if sign * (entry-edge) < 0:
        return None

    def beyond(value):
        return value is not None and sign * (entry-value) > 0 and sign * (edge-value) >= 0

    local = [v for v in confirmed_swings(primary, direction) if beyond(v)]
    higher = [v for v in confirmed_swings(secondary, direction) if beyond(v)]
    anchor = local[0] if local else higher[0] if higher else None
    source = "LOCAL_CONFIRMED_SWING" if local else "SECONDARY_CONFIRMED_SWING"
    event = positive(confirmed_anchor)
    if event is not None and sign * (entry-event) > 0:
        protected = min(edge, event) if sign > 0 else max(edge, event)
        if anchor is None or sign * (anchor-protected) >= 0:
            anchor, source = protected, "CONFIRMED_SWEEP_OR_EVENT"
    if anchor is None:
        return None
    # A nearby deeper liquidity level is part of the same stop-risk region.
    for level in higher:
        distance = sign * (anchor-level)
        if 0 < distance <= atr:
            anchor, source = level, "SECONDARY_NEARBY_SWING"
            break
    floor = atr * max(float(Config.MIN_STOP_ATR_MULTIPLIER),
                      float(Config.SMC_MIN_STOP_ATR_MULTIPLIER))
    clearance = atr * float(Config.SMC_STOP_STRUCTURE_BUFFER_ATR)
    stop = entry - sign * max(sign * (entry-anchor) + clearance, floor * (1 + 1e-9))
    old = positive(existing_stop)
    if old is not None and sign * (entry-old) > 0:
        stop = min(stop, old) if sign > 0 else max(stop, old)
    if not math.isfinite(stop) or stop <= 0 or sign * (entry-stop) <= 0:
        return None
    return {"stop_loss": stop, "stop_anchor": anchor, "stop_model": "SMC_PROTECTED_STRUCTURE",
            "stop_anchor_source": source, "stop_atr_ratio": abs(entry-stop)/atr}


def poi_edge_for_entry(analysis, entry_state, direction, entry):
    """Respect the selected zone; otherwise find matching active SMC zones."""
    selected = entry_state.get("poi_zone")
    if isinstance(selected, dict):
        low, high = positive(selected.get("low")), positive(selected.get("high"))
        if low is not None and high is not None and low <= entry <= high:
            return low if direction == "LONG" else high
    expected = "BULLISH" if direction == "LONG" else "BEARISH"
    edges = []
    for key, lo, hi, invalid in (("smc_fvg", "from", "to", "filled"),
                                  ("smc_orderblocks", "low", "high", "mitigated")):
        for zone in analysis.get(key) or []:
            if not isinstance(zone, dict) or zone.get("type") != expected or zone.get(invalid):
                continue
            a, b = positive(zone.get(lo)), positive(zone.get(hi))
            if a is None or b is None:
                continue
            low, high = sorted((a,b))
            if low <= entry <= high:
                edges.append(low if direction == "LONG" else high)
    if not edges:
        return None
    return min(edges) if direction == "LONG" else max(edges)
