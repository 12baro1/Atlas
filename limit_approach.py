"""Pure pending LIMIT revalidation policy for paper replay.

The execution side supplies only information known as of the 5m open.
This module does not place, amend, or cancel an exchange order.
"""
import math
from collections.abc import Mapping

QUARTER_HOUR = 900_000
APPROACH_ATR = .25


def _number(value):
    try:
        n = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return n if math.isfinite(n) else None


def approach_trigger(candidate, opening, touch):
    """True if within a quarter of the original 15m ATR or entry is touched."""
    atr = _number(candidate.get("atr"))
    if atr is None:
        atr = _number((candidate.get("risk_plan") or {}).get("atr"))
    entry = _number(candidate.get("entry"))
    opening = _number(opening)
    return bool(touch or (atr is not None and atr > 0 and entry is not None and opening is not None
                          and abs(opening - entry) <= APPROACH_ATR * atr))


def fresh_plan_matches(original, result):
    """Keep only a valid fresh SMC LIMIT that still covers the old entry.

    A different valid price inside the same price zone does not replace the
    published entry, stop, or targets. When the fresh zone isn't available,
    require the same snapped entry rather than treating missing as confirmation.
    """
    if not isinstance(result, Mapping):
        return False, "REVALIDATION_DATA_MISSING"
    lab = result.get("strategy_lab") or {}
    chosen = lab.get("selected")
    if not isinstance(chosen, Mapping):
        diagnostics = (lab.get("diagnostics") or {}).get("native_strategies") or (
            lab.get("diagnostics") or {}).get("strategies") or []
        for row in diagnostics:
            if row.get("strategy_id") != "smc":
                continue
            reasons = row.get("rejection_reasons") or []
            if reasons or row.get("reason"):
                return False, str(next(iter(reasons), row.get("reason")))
        return False, "NO_FRESH_SMC_SETUP"
    if chosen.get("strategy_id") != "smc" or chosen.get("direction") != original.get("direction"):
        return False, "FRESH_SMC_DIRECTION_CHANGED"
    if chosen.get("entry_type") != "LIMIT":
        return False, "FRESH_SMC_PLAN_NOT_LIMIT"
    old_entry, new_entry = _number(original.get("entry")), _number(chosen.get("entry"))
    if old_entry is None or new_entry is None:
        return False, "FRESH_ENTRY_UNAVAILABLE"
    zone = ((result.get("analysis") or {}).get("entry") or {}).get("poi_zone")
    low, high = ((_number(zone.get("low")), _number(zone.get("high")))
                 if isinstance(zone, Mapping) else (None, None))
    if low is not None and high is not None and low <= high:
        return ((True, "OLD_LIMIT_STILL_IN_FRESH_ZONE") if low <= old_entry <= high
                else (False, "OLD_LIMIT_OUTSIDE_FRESH_ZONE"))
    if math.isclose(old_entry, new_entry, rel_tol=0, abs_tol=1e-12):
        return True, "FRESH_LIMIT_SAME_PRICE"
    return False, "FRESH_ZONE_UNVERIFIED_FOR_OLD_LIMIT"
