"""Session-specific hypotheses inside SMC. The common filter still owns eligibility."""
import math
from statistics import median

from config import Config
from killzone_engine import BAR_MS, REFERENCES
from shared.analysis_services import _atr, _current_price

MODEL_NAMES = {
    "SESSION_REVERSAL": "Session Reversal",
    "SESSION_CONTINUATION": "Session Continuation",
    "JUDAS_SWING": "Judas Swing",
    "AMD": "Power of Three / AMD",
    "SESSION_RANGE_BREAKOUT": "Session Range Breakout",
    "LIQUIDITY_SWEEP_RECLAIM": "Liquidity Sweep & Reclaim",
    "VOLATILITY_EXPANSION": "Volatility Expansion",
    "SILVER_BULLET": "ICT Silver Bullet",
}
_REVERSAL = {"SWEPT", "RECLAIMED"}


def _recent_break(structure, direction, minimum_index=None):
    expected = "BULLISH" if direction == "LONG" else "BEARISH"
    for point in reversed(structure or []):
        if point.get("choch") or point.get("bos"):
            index = point.get("break_index")
            return (point.get("direction") == expected
                    and (minimum_index is None or isinstance(index, int) and index >= minimum_index))
    return False


def _poi_candidates(analysis, direction, event_index, last_index):
    expected = "BULLISH" if direction == "LONG" else "BEARISH"
    for source, key, limits, invalid in (
        ("FVG", "smc_fvg", ("from", "to"), "filled"),
        ("OB", "smc_orderblocks", ("low", "high"), "mitigated"),
    ):
        for item in analysis.get(key) or []:
            if not isinstance(item, dict) or item.get("type") != expected or item.get(invalid):
                continue
            formed = item.get("break_index") if source == "OB" else item.get("index")
            if not isinstance(formed, int) or not event_index <= formed <= last_index:
                continue
            try:
                low, high = sorted(float(item[name]) for name in limits)
            except (KeyError, ValueError, TypeError, OverflowError):
                continue
            if 0 < low < high and math.isfinite(high):
                yield source, formed, low, high, item.get("event_id")


def _model_matches(context, level, bars, event_index, direction, atr, analysis):
    event = bars[event_index]
    newest = bars[-1]
    latest_close = newest.close
    sign = 1 if direction == "LONG" else -1
    is_breakout = level["state"] == "BREAKOUT"
    source = level["source"]
    zone = context["zone"]
    relevant = source in REFERENCES.get(zone, ()) or source == "PREVIOUS_DAY"
    first = event.time + BAR_MS - context["session_start_ms"]
    local_break = _recent_break(analysis.get("smc_15m_structure"), direction, event_index)
    aligned_h1 = _recent_break(analysis.get("smc_1h_structure"), direction)
    since = bars[event_index:]
    impulse = next((item for item in reversed(since)
                    if sign * (item.close - item.open) >= 0.6 * atr), None)
    dispersion = sign * (latest_close - event.open)
    extreme = level["wick"]
    ref_price = level["price"]
    tol = 0.25 * atr
    prior = bars[max(0, event_index - 8):event_index]
    if len(prior) < 6 or not local_break:
        return []
    compressed = (max(bar.high for bar in prior) - min(bar.low for bar in prior) <= 2.4 * atr)
    prior_range = median(bar.high - bar.low for bar in prior)
    models = []
    if not is_breakout:
        if relevant and impulse is not None and sign * (latest_close - ref_price) > 0.25 * atr:
            models.append(("SESSION_REVERSAL", extreme, "MIDPOINT"))
        if relevant and 0 < first <= 60 * 60_000 and level["state"] == "RECLAIMED" and impulse is not None:
            models.append(("JUDAS_SWING", extreme, "DISTAL"))
        if compressed and impulse is not None and dispersion > atr and sign * (
            latest_close - (max(bar.high for bar in prior) if sign > 0 else min(bar.low for bar in prior))
        ) > 0:
            models.append(("AMD", extreme, "MIDPOINT"))
        if level["state"] == "RECLAIMED" and impulse is None and sign * (latest_close - ref_price) > 0:
            # A slower multi-bar reclaim has its own retest-based entry.
            models.append(("LIQUIDITY_SWEEP_RECLAIM", extreme, "RETEST"))
    else:
        if aligned_h1 and any((bar.low <= ref_price + tol if sign > 0 else bar.high >= ref_price - tol)
                              and sign * (bar.close - ref_price) > 0 for bar in since[1:]):
            models.append(("SESSION_CONTINUATION", ref_price, "RETEST"))
        if relevant and impulse is not None and sign * (latest_close - ref_price) >= 0.5 * atr:
            models.append(("SESSION_RANGE_BREAKOUT", ref_price, "DISTAL"))
        if (impulse is not None and prior_range > 0 and dispersion >= 1.2 * atr
                and impulse.high - impulse.low >= 1.8 * prior_range):
            models.append(("VOLATILITY_EXPANSION", event.open, "MIDPOINT"))
    if context.get("silver") and impulse is not None and sign * (latest_close - ref_price) > 0:
        models.append(("SILVER_BULLET", ref_price if is_breakout else extreme, "MIDPOINT"))
    return models


def candidates(analysis, data, context):
    """Return POI/stop hypotheses and target evidence, using closed bars only."""
    as_of = context["as_of_ms"]
    bars = data.get("15m") or []
    if len(bars) < 20 or bars[-1].time + BAR_MS != as_of // BAR_MS * BAR_MS:
        return
    # The engine validates candles upstream. Refuse partial slices and replay gaps.
    if any(b.time - a.time != BAR_MS for a, b in zip(bars[-20:], bars[-19:])):
        return
    atr, spot = _atr(bars), _current_price(data)
    if not atr or spot is None:
        return
    levels = context.get("levels") or []
    for level in levels:
        is_breakout = level["state"] == "BREAKOUT"
        if not is_breakout and level["state"] not in _REVERSAL:
            continue
        elapsed = bars[-1].time + BAR_MS - level["event_ms"]
        if not 0 <= elapsed <= 4 * BAR_MS or level["event_ms"] <= context["session_start_ms"]:
            continue
        event_index = len(bars) - 1 - elapsed // BAR_MS
        direction = "LONG" if (level["side"] == "HIGH") == is_breakout else "SHORT"
        sign = 1 if direction == "LONG" else -1
        objectives = [target for target in levels if target["state"] == "UNTOUCHED"
                      and target["side"] == ("HIGH" if sign > 0 else "LOW")
                      and sign * (target["price"] - spot) > 0]
        models = _model_matches(context, level, bars, event_index, direction, atr, analysis)
        if not context.get("active"):
            models = [item for item in models if item[0] == "SILVER_BULLET"]
        if not models:
            continue
        pois = sorted(_poi_candidates(analysis, direction, event_index - 1, len(bars) - 1),
                      key=lambda item: (item[0] == "FVG", item[1]), reverse=True)
        for model, anchor, method in models:
            if model == "SILVER_BULLET" and not objectives:
                continue
            for source, formed, low, high, poi_event in pois:
                if model == "SILVER_BULLET" and (source != "FVG" or formed < event_index
                        or not context["silver_start_ms"] <= bars[formed].time < context["silver_end_ms"]):
                    continue
                entry = ((low + high) / 2 if method == "MIDPOINT" else
                         low if sign > 0 else high)
                if method == "RETEST":
                    entry = min(high, max(low, level["price"]))
                if sign * (spot - entry) <= 0:
                    continue
                structural_edge = min(low, anchor) if sign > 0 else max(high, anchor)
                clearance = atr * float(Config.STOP_STRUCTURE_BUFFER_ATR)
                minimum = atr * float(Config.MIN_STOP_ATR_MULTIPLIER) * (1.0 + 1e-9)
                stop = entry - sign * max(abs(entry - structural_edge) + clearance, minimum)
                if not (0 < stop and sign * (entry - stop) > 0):
                    continue
                if model in {"JUDAS_SWING", "AMD"} and level["state"] == "RECLAIMED":
                    # The fake move is invalid if its wick has already been re-breached.
                    if any(sign * ((bar.low if sign > 0 else bar.high) - anchor) < 0
                           for bar in bars[event_index + 1:]):
                        continue
                yield {
                    "model_id": model, "direction": direction, "entry_type": "LIMIT",
                    "entry": entry, "stop_loss": stop, "atr": atr, "objectives": objectives,
                    "killzone_poi": (low, high),
                    "supporting_event_ids": list(dict.fromkeys(filter(None, (level["event_id"], poi_event)))),
                    "killzone": {"session": context["zone"] if context.get("active") else context["silver"],
                                 "model": MODEL_NAMES[model],
                                 "liquidity": f"{level['source']} {level['side']}",
                                 "liquidity_state": level["state"], "level_id": level["level_id"],
                                 "confirmation": f"15m {source} · {method}", "poi_source": source,
                                 "session_start_ms": context["session_start_ms"]},
                }
                break
