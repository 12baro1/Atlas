"""Read-only, closed-candle check of a liquidity sweep on a native SMC plan."""
from datetime import datetime, timedelta, timezone

from .seyir_v2 import SIDES, WIDTH, _window, fresh, number

TSI = timezone(timedelta(hours=3))
LABELS = {
    "UNKNOWN": "BEKLE · güncel 15 dk verisi yok",
    "NONE": "BEKLE · süpürme yok",
    "BOTH": "BEKLE · iki taraf da süpürüldü",
    "EXPIRED": "BEKLE · üç mumda teyit gelmedi",
    "LOST": "BEKLE · dönüş bozuldu",
    "WAIT": "BEKLE · kapanış bekleniyor",
    "CONFIRMED": "Dönüş teyitli",
}


def assess(data, side, end):
    """Use only the newest relevant event, never confirm from its own wick."""
    if side not in SIDES or type(end) is not int or end <= 0 or end % WIDTH:
        return {}
    try:
        bars = _window(data, "15m", 24, end)
        if any(b.volume <= 0 for b in bars):
            return {}
    except (ValueError, TypeError, ArithmeticError, AttributeError):
        return {}
    long = side == "LONG"
    next_level = min(b.low for b in bars[-20:]) if long else max(b.high for b in bars[-20:])
    for i in range(23, 19, -1):
        prior, event = bars[i-20:i], bars[i]
        low, high = min(b.low for b in prior), max(b.high for b in prior)
        swept = event.low < low if long else event.high > high
        if not swept:
            continue
        if event.low < low and event.high > high:
            return {"state": "BOTH"}
        if not low < event.close < high:
            return {"state": "NONE", "next_level": next_level}
        level = low if long else high
        extreme = event.low if long else event.high
        trigger = event.high if long else event.low
        later = bars[i+1:]
        invalid = any((b.low <= extreme or b.close <= level) if long
                      else (b.high >= extreme or b.close >= level) for b in later)
        beyond = bars[-1].close > trigger if long else bars[-1].close < trigger
        state = "LOST" if invalid else "CONFIRMED" if later and beyond else "WAIT"
        if state == "WAIT" and len(later) == 3:
            return {"state": "EXPIRED"}
        return dict(state=state, level=level, extreme=extreme, trigger=trigger,
                    swept_at=event.time+WIDTH, close=bars[-1].close)
    return {"state": "NONE", "next_level": next_level}


def status(note):
    """A legacy or inconsistent observation cannot be displayed as a confirmation."""
    if not isinstance(note, dict) or not isinstance(note.get("sweep_15m"), dict):
        return "UNKNOWN"
    obs = note["sweep_15m"]
    state = obs.get("state")
    if state in ("NONE", "BOTH", "EXPIRED"):
        return state
    if state not in ("WAIT", "LOST", "CONFIRMED") or note.get("side") not in SIDES:
        return "UNKNOWN"
    at, swept = note.get("at"), obs.get("swept_at")
    if (type(at) is not int or type(swept) is not int or swept <= 0 or swept % WIDTH
            or at % WIDTH or not 0 <= at-swept <= 3*WIDTH):
        return "UNKNOWN"
    if not all(number(obs.get(k)) and obs[k] > 0 for k in ("extreme","level","trigger","close")):
        return "UNKNOWN"
    sign = 1 if note["side"] == "LONG" else -1
    if not sign*obs["extreme"] < sign*obs["level"] < sign*obs["trigger"]:
        return "UNKNOWN"
    if state == "CONFIRMED" and (at == swept or sign*(obs["close"]-obs["trigger"]) <= 0):
        return "UNKNOWN"
    return state


def _clock(ms):
    return datetime.fromtimestamp(ms/1000, TSI).strftime("%H:%M")


def describe(note, symbol, side, now, *, detail=False):
    if not fresh(note, symbol, side, now):
        return LABELS["UNKNOWN"]
    state = status(note)
    text = LABELS[state]
    if detail and state == "NONE":
        level = note["sweep_15m"].get("next_level")
        if number(level) and level > 0:
            action = "altına sarkıp üstünde" if side == "LONG" else "üstüne çıkıp altında"
            return f"{text}\nİzlenen seviye {level:.10g} · fiyat {action} kapanmalı."
    if state in ("UNKNOWN","BOTH","NONE","EXPIRED"):
        return text
    obs = note["sweep_15m"]
    long = side == "LONG"
    edge = "üstü" if long else "altı"
    threshold = f"{obs['trigger']:.10g} {edge}"
    if not detail:
        return f"{text} · {threshold}" if state == "WAIT" else text
    direction = "Dip" if long else "Tepe"
    lines = [text, f"{direction} {obs['level']:.10g} · süpürme {_clock(obs['swept_at'])} TSİ",
             f"Son kapanış {obs['close']:.10g} · {_clock(note['at'])} TSİ"]
    if state == "LOST":
        lines.append("Yeni süpürme ve dönüş bekleniyor.")
    else:
        lines.append(f"15 dk teyit eşiği · {threshold}")
        lines.append(f"Fitil sınırı {obs['extreme']:.10g} · tekrar temas dönüşü bozar.")
        lines.append(f"{obs['level']:.10g} veya {'altında' if long else 'üstünde'} kapanış dönüşü bozar.")
    return "\n".join(lines)
