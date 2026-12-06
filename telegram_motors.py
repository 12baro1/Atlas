"""Plain-text views of existing SMC decisions. Never recompute a vote."""

from __future__ import annotations

import math

from strategy_catalog import SMC_ADVISORY_MODELS

_LABELS = {**SMC_ADVISORY_MODELS, "killzone": "Killzone"}
_WAIT_REASONS = {
    "WAIT_NO_MOTOR_SUPPORT": "SMC yönünü destekleyen alt motor yok.",
    "WAIT_MOTOR_CONFLICT": "Karşı motor puanı, SMC desteğine göre bekleme eşiğini geçti.",
}


def score_text(value):
    try:
        n = float(value)
    except (TypeError, ValueError, OverflowError):
        return "—"
    if not math.isfinite(n):
        return "—"
    # Keep all precision recorded by the engine, especially around the veto.
    return f"{n:.4f}".rstrip("0").rstrip(".").replace(".", ",") if n else "0"


def conflict_card(report):
    """Return the actual evaluated vote data, not reconstructed evidence."""
    selected = report.get("selected")
    if isinstance(selected, dict):
        return selected.get("smc_motor_conflict"), None
    rows = (report.get("diagnostics") or {}).get("strategies") or []
    for row in rows:
        if isinstance(row, dict) and row.get("strategy_id") == "smc":
            return row.get("smc_motor_conflict"), _WAIT_REASONS.get(row.get("status"))
    return None, None


def motor_score_lines(conflict, *, detail=False, prefix="Motor puanı"):
    if not isinstance(conflict, dict):
        return []
    direction = conflict.get("direction")
    if direction not in {"LONG", "SHORT"}:
        return []
    opposite = "SHORT" if direction == "LONG" else "LONG"
    support = score_text(conflict.get("support"))
    opposition = score_text(conflict.get("opposition"))
    if "—" in (support, opposition):
        return []
    lines = [f"{prefix}: {direction} destek {support}/10 · {opposite} karşı {opposition}/10"]
    if detail:
        for vote in conflict.get("votes") or []:
            if not isinstance(vote, dict):
                continue
            motor = vote.get("motor")
            side = vote.get("direction")
            label = _LABELS.get(motor) if isinstance(motor, str) else None
            score = score_text(vote.get("score"))
            if label and side in {"LONG", "SHORT"} and score != "—":
                lines.append(f"• {label}: {side} {score}/10")
        if len(lines) == 1:
            lines.append("Puan veren alt motor yok.")
    return lines


def unscored_motor_lines(report, conflict):
    """Details for a symbol: distinguish no vote from a motor error."""
    advisory = report.get("smc_advisory")
    if not isinstance(advisory, dict):
        return []
    votes = conflict.get("votes") or [] if isinstance(conflict, dict) else []
    cast = {vote.get("motor") for vote in votes
            if isinstance(vote, dict) and isinstance(vote.get("motor"), str)}
    lines = []
    for motor, label in _LABELS.items():
        row = advisory.get(motor)
        if motor in cast or not isinstance(row, dict):
            continue
        state = str(row.get("state") or "").upper()
        note = "motor hatası" if state == "ERROR" else "puan yok"
        lines.append(f"• {label}: {note}")
    return lines
