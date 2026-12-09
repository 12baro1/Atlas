"""Read-only analysis of price references; never used for setup selection."""

import math

from strategies.smc.stop_geometry import positive
from strategies.smc.submotors import liquidity_draw
from timing import TF_PERIOD_MS, closed_htf_candles


def liquidity_diagnostics(h4, closed_15m, selected):
    """Compare the old 4h reference with a confirmed, still untouched pivot."""
    if not selected or selected.get("strategy_id") != "smc" or not closed_15m:
        return None
    direction = selected.get("direction")
    entry, stop = positive(selected.get("entry")), positive(selected.get("stop_loss"))
    if direction not in {"LONG", "SHORT"} or entry is None or stop is None:
        return None
    sign = 1 if direction == "LONG" else -1
    risk = sign * (entry - stop)
    if risk <= 0:
        return None
    step = TF_PERIOD_MS["15m"]
    period = TF_PERIOD_MS["4h"]
    cutoff = closed_15m[-1].time + step
    bars = closed_htf_candles(h4, cutoff, "4h")[-120:]
    reference = liquidity_draw(bars, direction).get("target")
    output = {"reference": reference, "pivot": None, "gross_r": None,
              "state": "UNAVAILABLE"}

    # Ignore history across a gap: it cannot establish a level stayed intact.
    start = len(bars) - 1
    while start > 0 and bars[start].time - bars[start - 1].time == period:
        start -= 1
    bars = bars[start:]
    if len(bars) < 5:
        return output
    last_h4_close = bars[-1].time + period
    tail_size = (cutoff - last_h4_close) // step
    if tail_size >= period // step or cutoff != last_h4_close + step * tail_size:
        return output
    tail = closed_15m[-tail_size:] if tail_size else []
    if [bar.time for bar in tail] != list(range(last_h4_close, cutoff, step)):
        return output
    field = "high" if sign == 1 else "low"
    values = [positive(getattr(bar, field, None)) for bar in bars + list(tail)]
    last_price = positive(closed_15m[-1].close)
    if last_price is None or any(value is None for value in values):
        return output
    # Normalize SHORT to the same comparison as LONG. Strict inequalities
    # treat equal touches as consumed and require two closed bars on each side.
    values = [sign * value for value in values]
    threshold = max(sign * entry, sign * last_price, *values[len(bars) - 2:])
    nearest = None
    for i in range(len(bars) - 3, 1, -1):
        level = values[i]
        if level > threshold and level > max(values[i - 2:i]):
            nearest = level if nearest is None else min(nearest, level)
        threshold = max(threshold, level)
    if nearest is None:
        output["state"] = "NOT_FOUND"
        return output
    gross_r = (nearest - sign * entry) / risk
    if math.isfinite(gross_r):
        output.update(state="FOUND", pivot=sign * nearest, gross_r=gross_r)
    return output


def format_liquidity_diagnostics(info):
    if not info:
        return []
    reference = info["reference"]
    lines = [f"4s eski tepe/dip referansı: {reference:.12g}" if reference is not None
             else "4s eski tepe/dip referansı: yok"]
    if info["state"] == "FOUND":
        lines.append(f"4s henüz dokunulmamış pivot: {info['pivot']:.12g} "
                     f"({info['gross_r']:+.2f}R brüt, girişten; TP değil)")
    elif info["state"] == "NOT_FOUND":
        lines.append("4s henüz dokunulmamış pivot: incelenen mumlarda yok")
    else:
        lines.append("4s henüz dokunulmamış pivot: mum kapsamı yetersiz")
    return lines
