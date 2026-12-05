"""Confirmed session-level observations for native SMC, never a setup source."""
import math

from config import Config
from strategies.smc.killzone_models import (
    BAR_MS, confirm_opportunity, five_minute_context, scan_opportunities,
)


def analyze_evidence(data, analysis):
    """Observe fresh session patterns; fetch 5m only when there is a pattern."""
    context = (analysis or {}).get("killzone") or {}
    if not (Config.KILLZONE_ENABLED and context.get("enabled")
            and (context.get("active") or context.get("silver"))):
        return "INACTIVE", [], []
    opportunities = list(scan_opportunities(analysis, data, context))
    if not opportunities:
        return "NO_PATTERN", [], []
    cutoff = context["as_of_ms"] // BAR_MS * BAR_MS
    micro, blocker = five_minute_context(data, cutoff)
    observations, diagnostics = [], []
    for item in opportunities:
        rows, reason = (
            confirm_opportunity(item, micro, context, data, observe_only=True)
            if micro else ([], blocker)
        )
        observations.extend(rows)
        diagnostics.append({
            "model_id": item["model_id"],
            "status": "ADVISORY_CONFIRMED" if rows else "UNCONFIRMED_5M",
            "reason": reason, "raw": False, "verified": bool(rows), "selected": False,
        })
    return ("AVAILABLE" if observations else "NO_CONFIRMATION"), observations, diagnostics


def entry_hint(direction, low, high, observations):
    """Give one bounded hint to an existing same-side SMC zone, not eight votes."""
    midpoint = (low + high) / 2
    matching = []
    for row in observations or ():
        price = row.get("price")
        if (row.get("direction") == direction and isinstance(price, (float, int))
                and not isinstance(price, bool) and math.isfinite(price) and low <= price <= high):
            matching.append(row)
    if not matching:
        return None
    row = min(matching, key=lambda item: (item["model_id"] != "SILVER_BULLET",
                                          abs(item["price"] - midpoint),
                                          item["model_id"], item["price"]))
    return {"source": f"Killzone {row['model_id']}", "bias": "SUPPORTIVE",
            "weight": 1.5, "price": row["price"], "model_id": row["model_id"],
            "level_id": row.get("level_id")}
