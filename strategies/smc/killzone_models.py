"""Session-specific hypotheses inside SMC. The common filter still owns eligibility."""
import math
from bisect import bisect_left
from statistics import median

from killzone_break import break_lost
from killzone_engine import BAR_MS, REFERENCES
from timing import TF_PERIOD_MS, closed_htf_candles
from core.market_structure_engine import MarketStructureEngine
from fvg_engine import FVGEngine
from orderblock_engine import OrderBlockEngine
from mitigation_engine import MitigationEngine
from price_precision import normalize_tick_size, snap_price_to_tick
from strategies.smc.stop_geometry import structural_stop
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
FIVE_MS = TF_PERIOD_MS["5m"]
_RETEST_MODELS = {"SESSION_CONTINUATION", "LIQUIDITY_SWEEP_RECLAIM"}


def _recent_break(structure, direction, minimum_index=None):
    expected = "BULLISH" if direction == "LONG" else "BEARISH"
    events = [point for point in structure or [] if point.get("choch") or point.get("bos")]
    if not events:
        return False
    point = max(events, key=lambda item: item.get("break_index") if isinstance(item.get("break_index"), int) else -1)
    index = point.get("break_index")
    return point.get("direction") == expected and (
        minimum_index is None or isinstance(index, int) and index >= minimum_index
    )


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


def _model_matches(context, level, bars, event_index, direction, atr, analysis, *, latest_reference=True):
    event = bars[event_index]
    newest = bars[-1]
    latest_close = newest.close
    sign = 1 if direction == "LONG" else -1
    is_breakout = level["state"] == "BREAKOUT"
    source = level["source"]
    zone = context["zone"]
    relevant = source in REFERENCES.get(zone, ()) or source == "PREVIOUS_DAY"
    excursion = level.get("excursion_ms", event.time)
    first = excursion - context["session_start_ms"]
    local_break = _recent_break(analysis.get("smc_15m_structure"), direction, event_index)
    since = bars[event_index:]
    extreme = level.get("sequence_wick", level["wick"])
    ref_price = level["price"]
    tol = 0.25 * atr
    excursion_index = bisect_left(bars, excursion, key=lambda bar: bar.time)
    prior = bars[max(0, excursion_index - 8):excursion_index]
    if len(prior) < 6:
        return []
    reversal_direction = local_break or sign * (latest_close - event.open) > 0
    compressed = (max(bar.high for bar in prior) - min(bar.low for bar in prior) <= 2.4 * atr)
    prior_range = median(bar.high - bar.low for bar in prior)
    models = []
    if sign * (latest_close - ref_price) <= 0:
        return models
    if not is_breakout:
        if relevant and reversal_direction and sign * (latest_close - ref_price) > 0.25 * atr:
            models.append(("SESSION_REVERSAL", extreme, "MIDPOINT"))
        if relevant and reversal_direction and 0 <= first < 60 * 60_000:
            models.append(("JUDAS_SWING", extreme, "DISTAL"))
        prior_boundary = max(bar.high for bar in prior) if sign > 0 else min(bar.low for bar in prior)
        if compressed and any(
            sign * (bar.close - bar.open) >= 0.6 * atr and sign * (bar.close - prior_boundary) > 0
            for bar in since
        ) and sign * (latest_close - prior_boundary) > 0:
            models.append(("AMD", extreme, "MIDPOINT"))
        if level["state"] == "RECLAIMED" and excursion < event.time and reversal_direction:
            # A multi-bar reclaim has its own retest-based entry.
            models.append(("LIQUIDITY_SWEEP_RECLAIM", extreme, "RETEST"))
    else:
        if any((bar.low <= ref_price + tol if sign > 0 else bar.high >= ref_price - tol)
                              and sign * (bar.close - ref_price) > 0 for bar in since[1:]):
            models.append(("SESSION_CONTINUATION", ref_price, "RETEST"))
        if relevant and latest_reference and sign * (latest_close - ref_price) >= 0.5 * atr:
            models.append(("SESSION_RANGE_BREAKOUT", ref_price, "DISTAL"))
        expansion = next((bar for bar in since
                          if sign * (bar.close - bar.open) >= 0.6 * atr
                          and sign * (bar.close - ref_price) >= 0.5 * atr
                          and bar.high - bar.low >= 1.8 * prior_range), None)
        if expansion is not None and prior_range > 0 and sign * (latest_close - ref_price) >= 0.5 * atr:
            models.append(("VOLATILITY_EXPANSION", ref_price, "MIDPOINT"))
    if (context.get("silver") and context["silver_start_ms"] <= excursion < context["silver_end_ms"]):
        models.append(("SILVER_BULLET", ref_price if is_breakout else extreme, "MIDPOINT"))
    return models


def scan_opportunities(analysis, data, context):
    """Find model-specific 15m hypotheses before requesting any lower data."""
    cutoff = context["as_of_ms"] // BAR_MS * BAR_MS
    bars = data.get("15m") or []
    if len(bars) < 20 or bars[-1].time + BAR_MS != cutoff:
        return
    if any(b.time - a.time != BAR_MS for a, b in zip(bars[-20:], bars[-19:])):
        return
    atr, spot = _atr(bars), _current_price(data)
    if not atr or spot is None:
        return
    levels = context.get("levels") or []
    latest_source = {}
    for level in levels:
        source, formed = level["source"], level.get("formed_ms", 0)
        latest_source[source] = max(latest_source.get(source, 0), formed)
    for level in levels:
        breakout = level["state"] == "BREAKOUT"
        if not breakout and level["state"] not in _REVERSAL:
            continue
        elapsed = cutoff - level["event_ms"]
        start = min(context["session_start_ms"], context.get("silver_start_ms") or context["session_start_ms"])
        if not 0 <= elapsed <= 4 * BAR_MS or level["event_ms"] <= start:
            continue
        event_index = len(bars) - 1 - elapsed // BAR_MS
        direction = "LONG" if (level["side"] == "HIGH") == breakout else "SHORT"
        sign = 1 if direction == "LONG" else -1
        objectives = [target for target in levels if target["state"] == "UNTOUCHED"
                      and target["side"] == ("HIGH" if sign > 0 else "LOW")
                      and sign * (target["price"] - spot) > 0]
        latest = level.get("formed_ms", 0) == latest_source[level["source"]]
        for model, anchor, method in _model_matches(
            context, level, bars, event_index, direction, atr, analysis, latest_reference=latest,
        ):
            if model != "SILVER_BULLET" and (
                not context["active"] or level["event_ms"] <= context["session_start_ms"]
            ):
                continue
            yield dict(model_id=model, direction=direction, level=level, objectives=objectives,
                       event_wick=bars[event_index].low if sign > 0 else bars[event_index].high,
                       excursion_start=level.get("excursion_ms", bars[event_index].time),
                       anchor=anchor, method=method, breakout=breakout)


def _micro_structure(bars):
    """Confirm pivots before allowing a candle close to break them."""
    pivots = MarketStructureEngine().find_pivots(bars, left=2, right=2)
    pending = iter(pivots)
    point = next(pending, None)
    levels, latest_direction, events = {}, None, []
    for index in range(1, len(bars)):
        while point is not None and point.confirmation_index < index:
            levels[point.kind] = point
            point = next(pending, None)
        previous, close = bars[index - 1].close, bars[index].close
        for side, direction in (("HIGH", "BULLISH"), ("LOW", "BEARISH")):
            anchor = levels.get(side)
            if anchor is None:
                continue
            crossed = previous <= anchor.price < close if side == "HIGH" else previous >= anchor.price > close
            if not crossed:
                continue
            events.append(dict(
                index=anchor.index, break_index=index, break_price=anchor.price, direction=direction, bos=True,
                label="HH" if side == "HIGH" else "LL",
                choch=latest_direction is not None and latest_direction != direction,
                event_id=f"5m:structure:{bars[index].time}:{direction}:{anchor.price:.12g}",
            ))
            latest_direction = direction
            del levels[side]
    return pivots, events


def five_minute_context(data, cutoff):
    """Use supplied historic evidence or invoke the lazy live loader at most once."""
    supplied = data.get("5m")
    loader = data.get("killzone_5m_loader")
    if supplied is None and not callable(loader) and data.get("killzone_live_5m") and data.get("symbol"):
        from data_engine import fetch_killzone_5m
        loader = lambda: fetch_killzone_5m(data["symbol"])
    if supplied is None and callable(loader):
        try:
            supplied = loader()
        except Exception:
            return None, "KILLZONE_5M_FETCH_FAILED"
    bars = closed_htf_candles(supplied, cutoff, "5m")[-96:]
    if len(bars) < 24 or bars[-1].time + FIVE_MS != cutoff:
        return None, "KILLZONE_5M_MISSING_OR_STALE"
    # Restrict evidence to a contiguous suffix, never bridge missing candles.
    for index in range(len(bars) - 1, 0, -1):
        if bars[index].time - bars[index - 1].time != FIVE_MS:
            bars = bars[index:]
            break
    if len(bars) < 24:
        return None, "KILLZONE_5M_GAP"
    if any(not all(math.isfinite(value) for value in (bar.open, bar.high, bar.low, bar.close))
           or not (0 < bar.low <= min(bar.open, bar.close) <= max(bar.open, bar.close) <= bar.high)
           for bar in bars):
        return None, "KILLZONE_5M_INVALID_OHLC"
    atr = _atr(bars)
    if not atr:
        return None, "KILLZONE_5M_ATR_UNAVAILABLE"
    pivots, events = _micro_structure(bars)
    zones = {"smc_fvg": FVGEngine().detect(bars),
             "smc_orderblocks": MitigationEngine().detect(bars, OrderBlockEngine().detect(bars, events))}
    return (bars, atr, pivots, events, zones), None


def target_structure(data, micro_bars, cutoff):
    """Pair each swing history with price extremes observed after its last close."""
    histories = {
        timeframe: closed_htf_candles(data.get(timeframe), cutoff, timeframe)
        for timeframe in ("15m", "1h", "4h", "1d", "1w") if data.get(timeframe)
    }
    observations = [*histories.values(), closed_htf_candles(micro_bars, cutoff, "5m")]
    candle_sets, tails = [], []
    for timeframe, bars in histories.items():
        if not bars:
            continue
        last_close = bars[-1].time + TF_PERIOD_MS[timeframe]
        later_bars = [bar for series in observations
                      for bar in series[bisect_left(series, last_close, key=lambda bar: bar.time):]
                      if 0 < bar.low <= bar.high < math.inf]
        candle_sets.append(bars)
        tails.append((max((bar.high for bar in later_bars), default=-math.inf),
                      min((bar.low for bar in later_bars), default=math.inf)))
    return candle_sets, tails


def _retests_poi(bar, sign, level, low, high, *, level_tolerance=None):
    if bar.low > high or bar.high < low or sign * (bar.close - level) <= 0:
        return False
    extreme, exit_edge = (bar.low, high) if sign > 0 else (bar.high, low)
    near_level = level_tolerance is None or sign * (extreme - level) <= level_tolerance
    return near_level and sign * (bar.close - exit_edge) > 0


def _retest_zones(zones, bars):
    """A partial OB retest is required evidence, not structural invalidation.

    Keep the normal SMC mitigation contract untouched. Only retest models can
    reuse a touched block, and only while its distal edge remains intact.
    """
    blocks = []
    for block in zones.get("smc_orderblocks") or []:
        formed = block.get("break_index")
        if not isinstance(formed, int) or not 0 <= formed < len(bars):
            continue
        low, high = block.get("low"), block.get("high")
        if not all(isinstance(x, (int, float)) and math.isfinite(x) for x in (low, high)) or not 0 < low < high:
            continue
        side = block.get("type")
        if side not in {"BULLISH", "BEARISH"}:
            continue
        invalid = any(bar.low <= low if side == "BULLISH" else bar.high >= high
                      for bar in bars[formed + 1:])
        blocks.append(dict(block, mitigated=invalid))
    return dict(zones, smc_orderblocks=blocks)


def confirm_opportunity(opportunity, micro, context, data, *, observe_only=False):
    """Return distinct 5m LIMIT entries, newest first, or a confirmation blocker."""
    bars, atr, pivots, events, zones = micro
    direction = opportunity["direction"]
    model = opportunity["model_id"]
    level, method = opportunity["level"], opportunity["method"]
    sign = 1 if direction == "LONG" else -1
    expected = "BULLISH" if sign > 0 else "BEARISH"
    excursion = opportunity["excursion_start"]
    since = bisect_left(bars, excursion, key=lambda bar: bar.time)
    if since == len(bars) or bars[0].time > excursion:
        return [], "KILLZONE_5M_EVENT_HISTORY_MISSING"
    accepted = [sign * (bar.close - level["price"]) > 0 for bar in bars]
    if not accepted[-1]:
        return [], ("KILLZONE_5M_BREAKOUT_ACCEPTANCE_LOST" if opportunity["breakout"]
                    else "KILLZONE_5M_RECLAIM_LOST")

    if opportunity["breakout"]:
        # Prior BOS evidence is invalid after a close back inside the range.
        start = max((i + 1 for i in range(since, len(bars)) if not accepted[i]), default=since)
        if len(bars) - start < 2:
            return [], "KILLZONE_5M_BREAKOUT_NOT_ACCEPTED"
    else:
        # Wick first, then a reclaim close and a directional break.
        sweep = next((i for i in range(len(bars) - 1, since - 1, -1)
                      if sign * ((bars[i].low if sign > 0 else bars[i].high) - level["price"]) < 0), None)
        if sweep is None:
            return [], "KILLZONE_5M_SWEEP_MISSING"
        start = next(i for i in range(sweep, len(bars)) if accepted[i])

    latest = next((item for item in reversed(events) if item["break_index"] >= start), None)
    if not latest or latest["direction"] != expected:
        return [], "KILLZONE_5M_DIRECTIONAL_BREAK_MISSING"
    break_price = latest.get("break_price")
    if break_lost(direction, bars[-1].close, break_price):
        return [], "KILLZONE_5M_STRUCTURE_BREAK_LOST"
    break_index = latest["break_index"]
    if model == "SILVER_BULLET" and not (
        context["silver_start_ms"] <= bars[break_index].time < context["silver_end_ms"]
    ):
        return [], "SILVER_BULLET_STRUCTURE_OUTSIDE_WINDOW"
    displacement_body = max(
        (sign * (bar.close - bar.open)
         for bar in bars[max(start, break_index - 2):break_index + 3]), default=0,
    )
    if displacement_body < .6 * atr:
        return [], "KILLZONE_5M_DISPLACEMENT_MISSING"
    spot = _current_price(data)
    if spot is None:
        return [], "KILLZONE_PRICE_UNAVAILABLE"
    if model == "SILVER_BULLET" and not opportunity["objectives"]:
        return [], "SILVER_BULLET_NO_SESSION_DRAW"

    if observe_only:
        # Session evidence ends here: do not build a POI, stop, target or plan.
        return [{
            "model_id": model,
            "direction": direction,
            "price": level["price"],
            "level_id": level.get("id") or level.get("level_id"),
            "break_event_id": latest["event_id"],
            "distance_atr": (max(0, sign * (bars[-1].close - break_price) / atr)
                             if break_price is not None else None),
            "displacement_atr": max(.6, displacement_body / atr),
            "break_age_5m": (bars[-1].time - bars[break_index].time) / FIVE_MS,
        }], None

    stop_pivot = next((point for point in reversed(pivots)
                       if point.kind == ("LOW" if sign > 0 else "HIGH")
                       and since <= point.index and point.confirmation_index <= break_index), None)
    event_anchors = (opportunity["anchor"], opportunity["event_wick"])
    anchor = min(event_anchors) if sign > 0 else max(event_anchors)
    if stop_pivot is not None:
        anchor = min(anchor, stop_pivot.price) if sign > 0 else max(anchor, stop_pivot.price)
    entry_zones = _retest_zones(zones, bars) if model in _RETEST_MODELS else zones
    pois = sorted(_poi_candidates(entry_zones, direction, max(start, break_index - 1), len(bars) - 1),
                  key=lambda item: (item[1], item[0] == "FVG"), reverse=True)
    plans, seen = [], set()
    failed_retest = False
    failed_acceptance_entry = False
    stop_atr = max(atr, _atr(data["15m"]) or atr)
    for source, formed, low, high, poi_event in pois:
        if model == "SILVER_BULLET" and (source != "FVG"
                or not context["silver_start_ms"] <= bars[formed].time < context["silver_end_ms"]):
            continue
        entry = (low + high) / 2 if method == "MIDPOINT" else low if sign > 0 else high
        if method == "RETEST":
            entry = min(high, max(low, level["price"]))
        if sign * (spot - entry) <= 0:
            continue
        # A continuation entry must preserve the accepted side of the break.
        # A pre-breakout OB can remain unmitigated far inside the old range;
        # its freshness alone does not make it a breakout pullback entry.
        # Keep searching genuine alternative POIs instead of rebasing prices.
        tick = normalize_tick_size(data.get("tick_size"))
        executable_entry = snap_price_to_tick(entry, tick, "floor" if sign > 0 else "ceiling") if tick else entry
        if opportunity["breakout"] and sign * (executable_entry - level["price"]) < 0:
            failed_acceptance_entry = True
            continue
        if model in _RETEST_MODELS:
            tolerance = 0.25 * atr if model == "SESSION_CONTINUATION" else None
            if not any(_retests_poi(bar, sign, level["price"], low, high, level_tolerance=tolerance)
                       for bar in bars[max(formed, break_index) + 1:]):
                failed_retest = True
                continue
        stop_details = structural_stop(direction, entry, low if sign > 0 else high, stop_atr,
                                       bars, data["15m"], confirmed_anchor=anchor)
        if not stop_details:
            continue
        stop = stop_details["stop_loss"]
        if any((bar.low <= stop if sign > 0 else bar.high >= stop)
               for bar in bars[max(formed, break_index) + 1:]):
            continue
        geometry = (entry, stop, low, high)
        if geometry in seen:
            continue
        seen.add(geometry)
        htf = [key for key in ("smc_1h_structure", "smc_h4_structure") if _recent_break(data.get(key), direction)]
        ote = data.get("smc_ote") or {}
        try:
            ote_low, ote_high = sorted((float(ote["fib62"]), float(ote["fib79"])))
            ote_aligned = 0 < ote_low <= entry <= ote_high and math.isfinite(ote_high)
        except (TypeError, ValueError, KeyError, OverflowError):
            ote_aligned = False
        confirmed = "CHoCH" if latest["choch"] else "BOS"
        plans.append({
            "model_id": model, "direction": direction, "entry_type": "LIMIT",
            "entry": entry, **stop_details, "atr": stop_atr,
            "killzone_poi": (low, high), "higher_timeframe_alignment": len(htf), "ote_aligned": ote_aligned,
            "supporting_event_ids": list(dict.fromkeys(filter(None, (level["event_id"], latest["event_id"], poi_event)))),
            "killzone": {"break_price": break_price, "break_event_id": latest["event_id"],
                         "confirmed_until_ms": bars[-1].time + FIVE_MS,
                         "session": context["zone"] if context["active"] else context["silver"],
                         "model": MODEL_NAMES[model], "liquidity": f"{level['source']} {level['side']}",
                         "liquidity_state": level["state"], "level_id": level["level_id"],
                         "confirmation": f"15m {level['state']} · 5m {confirmed}, displacement, {source}",
                         "poi_source": source, "session_start_ms": context["session_start_ms"],
                         "silver_session": context.get("silver") if model == "SILVER_BULLET" else None,
                         "silver_start_ms": context.get("silver_start_ms") if model == "SILVER_BULLET" else None},
        })
    if plans:
        return plans, None
    if failed_acceptance_entry and not failed_retest:
        return [], "KILLZONE_5M_ENTRY_INSIDE_BROKEN_RANGE"
    return [], ("KILLZONE_5M_RETEST_UNCONFIRMED" if failed_retest else "KILLZONE_5M_FRESH_ENTRY_POI_MISSING")
