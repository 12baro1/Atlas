"""One-way observation pass followed by peer evaluation for the SMC family."""

from shared.analysis_services import _series
from shared.market_structure_services import breakout_acceptance, statistical_deviation, trend_structure


def collect_model_evidence(data, smc_result):
    """Compute observations without executing generators or reading their decisions."""
    trend = trend_structure(data.get("4h") or [])
    breakout = breakout_acceptance(data.get("1h") or [], 20)
    deviation = statistical_deviation(_series(data.get("15m") or []), 20)
    cvd = (data.get("shared_market_evidence") or {}).get("cvd") or {}
    structure = ((smc_result or {}).get("analysis") or {}).get("smc_h4_structure") or []
    latest = next((event for event in reversed(structure) if isinstance(event, dict)
                   and (event.get("bos") or event.get("choch"))), {})
    return {
        "trend_pullback": trend,
        "volatility_breakout": breakout,
        "mean_reversion": deviation,
        "orderflow_momentum": {key: cvd[key] for key in ("state", "direction") if key in cvd}
                            if cvd.get("state") == "FRESH" else {"state": "UNAVAILABLE"},
        "smc": {key: latest[key] for key in ("direction", "event_id", "bos", "choch", "age_bars") if key in latest},
    }


def assess_model_context(observations, model_id, direction):
    """Expose peers' directional context; one non-additive final tie-break."""
    sides = {"BULLISH": "LONG", "BEARISH": "SHORT", "LONG": "LONG", "SHORT": "SHORT",
             "BUY_DOMINANT": "LONG", "SELL_DOMINANT": "SHORT"}
    aligned, opposed = [], []
    for source, record in observations.items():
        if source == model_id:
            continue
        side = sides.get(record.get("direction") or record.get("state"))
        if source == "mean_reversion" and record.get("state") == "EXTREME":
            z = record.get("zscore")
            if z is not None:
                side = "SHORT" if z > 0 else "LONG"
        if side:
            (aligned if side == direction else opposed).append(source)
    return {"aligned": aligned, "opposed": opposed, "corroborated": bool(aligned) and not opposed}
