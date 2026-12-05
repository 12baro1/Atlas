"""Killzone observations for SMC, not standalone orders or setup plans."""
from config import Config
from strategies.smc.killzone_models import BAR_MS, confirm_structure, five_minute_context, scan_opportunities
from .evidence import publish


def analyze_evidence(data, result):
    analysis = (result or {}).get("analysis") or {}
    context = analysis.get("killzone") or {}
    if not Config.KILLZONE_ENABLED or not context.get("enabled"):
        return [], "DISABLED"
    if not (context.get("active") or context.get("silver")):
        return [], "OUTSIDE_MODEL_WINDOW"
    opportunities = list(scan_opportunities(analysis, data, context))
    if not opportunities:
        return [], "NO_15M_MODEL_PATTERN"
    cutoff = context["as_of_ms"] // BAR_MS * BAR_MS
    micro, missing = five_minute_context(data, cutoff)
    rows, verified = [], {}
    for item in opportunities:
        structure, reason = confirm_structure(item, micro, context) if micro else (None, missing)
        rows.append({"model_id": item["model_id"], "verified": bool(structure),
                     "raw": False, "selected": False, "setup_generation": False,
                     "status": "EVIDENCE_CONFIRMED" if structure else "UNCONFIRMED_5M",
                     "reason": reason})
        if structure:
            # Several patterns may describe the same actual break; count it
            # once and retain pattern names only for explanation.
            _, _, event = structure
            verified[event["event_id"]] = item["direction"]
    directions = set(verified.values())
    publish(data, "killzone", next(iter(directions)) if len(directions) == 1 else None,
            state="CONFIRMED" if verified else "UNCONFIRMED", session=context.get("zone"),
            patterns=sorted({item["model_id"] for item in opportunities}),
            directional_break_count=len(verified))
    return rows, "AVAILABLE" if verified else "UNCONFIRMED"
