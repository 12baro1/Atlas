"""Session-specific hypotheses inside SMC. The common filter still owns eligibility."""
import math
from statistics import median

from config import Config
from killzone_engine import BAR_MS, REFERENCES
from shared.analysis_services import _atr, _current_price
from fvg_engine import FVGEngine
from orderblock_engine import OrderBlockEngine
from mitigation_engine import MitigationEngine
from strategies.smc.stop_geometry import structural_stop

FIVE_MS = 300_000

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
        if any((bar.low <= ref_price + tol if sign > 0 else bar.high >= ref_price - tol)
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


def _opportunities(analysis, data, context):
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
        yield level, event_index, direction, objectives, models


def _five_minute_bars(data, as_of):
    """Real closed 5m bars, loaded only for a qualified live hypothesis."""
    supplied = data.get("5m")
    if supplied is None and data.get("killzone_live_5m") and data.get("symbol"):
        from data_engine import fetch_candles
        try:
            supplied = fetch_candles(data["symbol"], "5m", 120)
        except Exception:
            supplied = []
    bars = [b for b in (supplied or []) if b.time + FIVE_MS <= as_of][-120:]
    if len(bars) < 20 or bars[-1].time + FIVE_MS != as_of // FIVE_MS * FIVE_MS:
        return []
    if any(b.time - a.time != FIVE_MS for a, b in zip(bars, bars[1:])):
        return []
    if any(not all(math.isfinite(float(v)) for v in (b.open, b.high, b.low, b.close))
           or min(b.open, b.high, b.low, b.close) <= 0
           or b.high < max(b.open, b.close, b.low) or b.low > min(b.open, b.close, b.high)
           for b in bars):
        return []
    return bars


def _five_minute_evidence(bars, direction, event_ms):
    """Directional local close-break proxy with displacement, not pivot CHoCH."""
    expected = "BULLISH" if direction == "LONG" else "BEARISH"
    atr = _atr(bars)
    if not atr:
        return None
    breaks = []
    for i in range(3, len(bars)):
        bar = bars[i]
        if bar.time + FIVE_MS < event_ms:
            continue
        prior = bars[i-3:i]
        if bar.close > max(b.high for b in prior) and bar.close-bar.open >= 0.5*atr:
            side = "BULLISH"
        elif bar.close < min(b.low for b in prior) and bar.open-bar.close >= 0.5*atr:
            side = "BEARISH"
        else:
            continue
        breaks.append({"bos": True, "choch": False, "direction": side,
                       "index": i, "break_index": i, "label": "HH" if side == "BULLISH" else "LL",
                       "event_id": f"5m:local_break:{bar.time}:{side}"})
    if not breaks or breaks[-1]["direction"] != expected:
        return None
    return atr, breaks[-1], {
        "smc_fvg": FVGEngine().detect(bars),
        "smc_orderblocks": MitigationEngine().detect(bars, OrderBlockEngine().detect(bars, breaks)),
    }


def candidates(analysis, data, context, diagnostics=None):
    """Screen 15m session events, then confirm and place entries on 5m."""
    diagnostics = diagnostics if diagnostics is not None else []
    opportunities = list(_opportunities(analysis, data, context))
    if not opportunities:
        return
    bars15 = data.get("15m") or []
    bars = _five_minute_bars(data, context["as_of_ms"])
    spot = _current_price(data)
    for level, index15, direction, objectives, models in opportunities:
        evidence = _five_minute_evidence(bars, direction, level["event_ms"]) if bars else None
        if evidence is None:
            for model, _, _ in models:
                diagnostics.append({"model_id": model, "status": "WAIT_5M", "selected": False,
                                    "reason": "KILLZONE_5M_DIRECTIONAL_BREAK_MISSING" if bars
                                    else "KILLZONE_5M_UNAVAILABLE_OR_STALE"})
            continue
        atr, confirmation, poi_analysis = evidence
        sign = 1 if direction == "LONG" else -1
        event_index = next((i for i, b in enumerate(bars) if b.time + FIVE_MS >= level["event_ms"]), len(bars))
        pois = sorted(_poi_candidates(poi_analysis, direction, event_index, len(bars) - 1),
                      key=lambda item: (item[0] == "FVG", item[1]), reverse=True)
        for model, anchor, method in models:
            if model == "SILVER_BULLET" and not objectives:
                continue
            produced = False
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
                # Breakout model references alone are not stop anchors. Protect
                # the actual 15m event wick plus nearby confirmed 5m/15m swings.
                event_wick = bars15[index15].low if sign > 0 else bars15[index15].high
                event_anchor = min(anchor, event_wick) if sign > 0 else max(anchor, event_wick)
                stop_atr = max(atr, _atr(bars15) or atr)
                stop_details = structural_stop(
                    direction, entry, low if sign > 0 else high, stop_atr,
                    bars, bars15, confirmed_anchor=event_anchor,
                )
                if not stop_details:
                    continue
                if model in {"JUDAS_SWING", "AMD"} and level["state"] == "RECLAIMED":
                    # The fake move is invalid if its wick has already been re-breached.
                    if any(sign * ((bar.low if sign > 0 else bar.high) - anchor) < 0
                           for bar in bars15[index15 + 1:]):
                        continue
                yield {
                    "model_id": model, "direction": direction, "entry_type": "LIMIT",
                    "entry": entry, **stop_details, "atr": stop_atr, "objectives": objectives,
                    "killzone_poi": (low, high),
                    "supporting_event_ids": list(dict.fromkeys(filter(None, (level["event_id"], confirmation["event_id"], poi_event)))),
                    "killzone": {"session": context["zone"] if context.get("active") else context["silver"],
                                 "model": MODEL_NAMES[model],
                                 "liquidity": f"{level['source']} {level['side']}",
                                 "liquidity_state": level["state"], "level_id": level["level_id"],
                                 "confirmation": f"15m session / 5m close-break + {source} · {method}", "poi_source": source,
                                 "entry_timeframe": "5m",
                                 "session_start_ms": context["session_start_ms"]},
                }
                produced = True
                break
            if not produced:
                diagnostics.append({"model_id": model, "status": "WAIT_5M", "selected": False,
                                    "reason": "KILLZONE_5M_VALID_POI_MISSING"})
