"""Shadow review of a native SMC winner. No orders, I/O or mutable model state."""
from math import isfinite
from statistics import median

from market_regime_engine import MarketRegimeEngine
from shared.specialist_metrics import analyze_liquidation_pressure
from timing import TF_PERIOD_MS, closed_htf_candles

SIDES = ("LONG", "SHORT")
WIDTH = TF_PERIOD_MS["15m"]
REASONS = {
    "DATA": "veri eksik veya eski", "STRUCTURE": "yapısal hedef veya stop yetersiz",
    "TREND": "trend yönünde geri çekilme yok", "SWEEP": "süpürme ve dönüş bekleniyor",
    "BREAK": "sıkışma kırılımı bekleniyor", "VOL": "oynaklık yüksek",
    "UNCLEAR": "yön belirsiz", "CONFLICT": "net motor desteği zayıf",
    "OK": "koşullar uyumlu", "PRESSURE": "açık pozisyonlarda sert azalma",
}
REGIMES = {"TRENDING_UP": "yükseliş", "TRENDING_DOWN": "düşüş", "RANGING": "yatay",
           "HIGH_VOLATILITY": "yüksek oynaklık", "COMPRESSION": "sıkışma",
           "TRANSITION": "geçiş", "UNKNOWN": "belirsiz"}


def number(x):
    return ((type(x) is float and isfinite(x))
            or (type(x) is int and x.bit_length() < 1024))


def _window(data, tf, count, end):
    width = TF_PERIOD_MS[tf]
    boundary = end // width * width
    bars = closed_htf_candles(data.get(tf), end, tf)[-count:]
    if len(bars) != count:
        raise ValueError("short history")
    for i, c in enumerate(bars):
        if (type(c.time) is not int or c.time != boundary - (count-i)*width
                or not all(number(v) for v in (c.open, c.high, c.low, c.close, c.volume))
                or not 0 < c.low <= min(c.open, c.close) <= max(c.open, c.close) <= c.high
                or c.volume < 0 or (not c.volume and c.high != c.low)):
            raise ValueError("invalid history")
    if not bars[-1].volume:
        raise ValueError("no trade")
    return bars


MARKET_LABELS = {"ALIGNED": "aynı yönde", "OPPOSED": "ters yönde", "MIXED": "karışık"}


def market_context(data, side, end):
    """Two fixed benchmarks, six closed H4 intervals. Never vote on the setup."""
    peers = data.get("correlation_universe")
    if (side not in SIDES or not isinstance(peers, dict)
            or data.get("symbol") in ("BTC/USDT:USDT", "ETH/USDT:USDT")
            or type(end) is not int or end <= 0):
        return {}
    moves = {}
    for symbol in ("BTC", "ETH"):
        try:
            bars = _window({"4h": peers.get(symbol)}, "4h", 7, end)
            if any(b.volume <= 0 for b in bars):
                return {}
            change = bars[-1].close / bars[0].close - 1
            if not number(change) or change <= -1:
                return {}
            moves[symbol] = change
        except (AttributeError, TypeError, ValueError, ArithmeticError):
            return {}
    return dict(close_ms=end // TF_PERIOD_MS["4h"] * TF_PERIOD_MS["4h"],
                btc=moves["BTC"], eth=moves["ETH"])


def market_state(note):
    """Derive alignment from the frozen returns only, never from today's prices."""
    if not isinstance(note, dict):
        return "UNKNOWN"
    context = note.get("market_24h")
    side, at = note.get("side"), note.get("at")
    if (not isinstance(context, dict) or side not in SIDES
            or note.get("symbol") in ("BTC/USDT:USDT", "ETH/USDT:USDT")
            or type(at) is not int or at <= 0 or type(context.get("close_ms")) is not int
            or context["close_ms"] != at // TF_PERIOD_MS["4h"] * TF_PERIOD_MS["4h"]):
        return "UNKNOWN"
    moves = (context.get("btc"), context.get("eth"))
    if any(not number(v) or v <= -1 for v in moves):
        return "UNKNOWN"
    sign = 1 if side == "LONG" else -1
    if all(sign*r > 0 for r in moves):
        return "ALIGNED"
    if all(sign*r < 0 for r in moves):
        return "OPPOSED"
    return "MIXED"


def rejection(bars):
    """Last closed 15m sweep versus prior 20 bars, scaled by pre-event ATR."""
    prior, event = bars[:-1], bars[-1]
    atr = sum(max(b.high, a.close) - min(b.low, a.close)
              for a, b in zip(prior, prior[1:])) / (len(prior)-1)
    if not number(atr) or atr <= 0:
        raise ValueError("invalid ATR")
    center = median(b.close for b in prior[1:])
    low, high = min(b.low for b in prior[1:]), max(b.high for b in prior[1:])
    down, up = event.low < low, event.high > high
    vote = dict(direction=None, score=0., atr=atr, low=low, high=high, center=center)
    # An outside bar can sweep both sides. OHLC cannot order the two events.
    if down == up or not low < event.close < high:
        return vote
    sign = 1 if down else -1
    extreme = event.low if down else event.high
    distance = sign * (center-extreme) / atr
    reclaim = sign * (event.close-extreme) / (event.high-event.low)
    if distance >= 1.5 and reclaim >= .60 and sign * (event.close-event.open) > 0:
        vote.update(direction="LONG" if down else "SHORT",
                    score=round(min(10., 5*min(1., distance/3) + 5*reclaim), 2))
    return vote


def _route(regime, side, bars, v):
    last = bars[-1]
    reversal = v["direction"] == side
    if regime == "COMPRESSION":
        broken = last.close > v["high"] if side == "LONG" else last.close < v["low"]
        return "BREAKOUT", "OK" if broken else "BREAK"
    if regime == "HIGH_VOLATILITY":
        return "REVERSAL", "OK" if reversal and v["score"] >= 8 else "VOL"
    if regime == "RANGING":
        return "REVERSAL", "OK" if reversal else "SWEEP"
    if regime in ("TRENDING_UP", "TRENDING_DOWN"):
        if (regime == "TRENDING_UP") != (side == "LONG"):
            return "REVERSAL", "OK" if reversal else "SWEEP"
        pullback = (min(b.low for b in bars[-4:]) <= v["center"] < last.close if side == "LONG"
                    else max(b.high for b in bars[-4:]) >= v["center"] > last.close)
        return "PULLBACK", "OK" if pullback else "TREND"
    if reversal:
        return "REVERSAL", "OK"
    return "TRANSITION", "UNCLEAR"


def review(data, candidate):
    """Decision at the last closed 15m boundary. Never replace SMC eligibility."""
    if (candidate.get("strategy_id") != "smc" or candidate.get("model_id")
            or candidate.get("direction") not in SIDES
            or not str(data.get("symbol", "")).endswith("/USDT:USDT")):
        return {}
    now = data.get("snapshot_timestamp_ms")
    if type(now) is not int or now <= 0:
        return {}
    end = now // WIDTH * WIDTH
    side = candidate["direction"]
    base = dict(version=2, symbol=data["symbol"], side=side, at=end,
                regime="UNKNOWN", route="UNKNOWN", verdict="WAIT", reason="DATA")
    try:
        bars = _window(data, "15m", 22, end)
        slow = _window(data, "4h", 50, end)
        state = MarketRegimeEngine().analyze(slow)
        if not state["active"]:
            return base
        regime = state["regime"]
        # A recent H4 structure change often predates H4 trend classification.
        # Resolve only the transition state with a fully closed hourly window.
        tactical = regime
        if regime == "TRANSITION":
            hourly = MarketRegimeEngine().analyze(_window(data, "1h", 50, end))
            if not hourly["active"]:
                return base
            tactical = hourly["regime"]
        v = rejection(bars)
        route, reason = _route(tactical, side, bars, v)
        pressure = analyze_liquidation_pressure(data).get("oi_change_pct")
        votes = {}
        for row in candidate.get("smc_motor_conflict", {}).get("votes", []):
            name, direction, score = row["motor"], row["direction"], row["score"]
            if direction in SIDES and number(score) and 0 < score <= 10:
                votes[(name, direction)] = max(score, votes.get((name, direction), 0))
        if (route == "TRANSITION" and ("volatility_breakout", side) in votes
                and (bars[-1].close > v["high"] if side == "LONG" else bars[-1].close < v["low"])):
            route, reason = "BREAKOUT", "OK"
        if v["direction"]:
            votes["seyir_v2", v["direction"]] = v["score"]
        # Strongest per side including Seyir: correlated observations cannot stack.
        support = max((n for (_, d), n in votes.items() if d == side), default=0.)
        opposition = max((n for (_, d), n in votes.items() if d != side), default=0.)
        entry, stop = candidate["entry"], candidate["stop_loss"]
        if not all(number(n) and n > 0 for n in (entry, stop)):
            return base
        sign = 1 if side == "LONG" else -1
        risk = (entry-stop)*sign
        # A resting limit can plan the retracement before it occurs. Require
        # the value half of the prior range, an aligned motor and an SMC POI.
        # Never treat a planned price as a sweep, a confirmed fill or a breakout.
        aligned = {m for (m, d) in votes if d == side}
        at_value = (candidate.get("entry_type") == "LIMIT"
                    and sign*(bars[-1].close-entry) > 0 and sign*(v["center"]-entry) >= 0
                    and v["low"] <= entry <= v["high"])
        if at_value and reason == "TREND" and aligned:
            route, reason = "LIMIT_PULLBACK", "OK"
        elif (at_value and reason == "UNCLEAR"
              and aligned.intersection({"relative_strength", "orderflow_momentum", "trend_pullback"})):
            route, reason = "LIMIT_RETEST", "OK"
        if candidate.get("target_model") != "SMC_STRUCTURAL" or risk < .75*v["atr"]:
            reason = "STRUCTURE"
        elif pressure is not None and pressure <= -5 and not v["direction"]:
            reason = "PRESSURE"
        elif reason == "OK" and support - opposition < 4:
            reason = "CONFLICT"
        from .profit_guard import preview
        partial = preview(candidate)
        tick = candidate.get("tick_size")
        if number(tick) and tick > 0:
            base["tick"] = tick
        if partial:
            base["first_partial"] = partial
        from .entry_check import assess
        return {**base, "sweep_15m": assess(data, side, end),
                "market_24h": market_context(data, side, end),
                "regime": regime, "tactical": tactical, "route": route, "reason": reason,
                "verdict": "PASS" if reason == "OK" else "WAIT",
                "seyir_side": v["direction"], "score": v["score"],
                "support": support, "opposition": opposition, "oi_change_pct": pressure,
                "motors": [[m, d, n] for (m, d), n in sorted(votes.items())],
                "atr": v["atr"], "pivot": v["low"] if side == "LONG" else v["high"]}
    except (AttributeError, TypeError, ValueError, KeyError, ArithmeticError, IndexError):
        return base


def fresh(note, symbol, side, now):
    return (isinstance(note, dict) and note.get("version") == 2
            and note.get("symbol") == symbol and note.get("side") == side
            and type(note.get("at")) is int and type(now) is int
            and 0 <= now - note["at"] < WIDTH and note["at"] % WIDTH == 0)


def summary(note, symbol, side, now):
    if not fresh(note, symbol, side, now):
        return ""
    reason = str(note.get("reason"))
    if reason not in REASONS:
        return ""
    regime = REGIMES.get(str(note.get("regime")), "belirsiz")
    if note.get("regime") == "TRANSITION" and str(note.get("tactical")) in REGIMES:
        regime += " · 1s " + REGIMES[note["tactical"]]
    verdict = "uyumlu" if reason == "OK" else f"BEKLE · {REASONS[reason]}"
    score = note.get("score")
    vote = (f" · {note['seyir_side']} {score:g}/10" if note.get("seyir_side") in SIDES
            and number(score) and 0 < score <= 10 else "")
    line = f"Seyir V2 (gölge) · {regime}{vote} · {verdict}"
    state = market_state(note)
    if state in MARKET_LABELS:
        line += f" · BTC/ETH 24 saat {MARKET_LABELS[state]}"
    partial = note.get("first_partial")
    if isinstance(partial, dict) and number(partial.get("net_r")):
        line += f" · İlk hedef sonrası kalan girişte kapanırsa {partial['net_r']:+.3f}R (masraf dahil, fonlama hariç)"
    return line


def monitor(plan, price, stamp):
    """Track verified 5m closes only. Never move the real stop or resolve the plan."""
    note = plan.get("seyir_v2")
    if not isinstance(note, dict) or note.get("reason") == "DATA" or plan.get("direction") not in SIDES:
        return
    entry, stop = plan.get("entry"), plan.get("stop_loss")
    atr, pivot = note.get("atr"), note.get("pivot")
    filled = plan.get("entry_reached_at")
    if (not all(number(x) and x > 0 for x in (entry, stop, price, atr, pivot))
            or entry == stop or type(filled) is not int or stamp <= filled
            or not fresh(note, plan.get("symbol"), plan.get("direction"), plan.get("opened_at"))):
        return
    side = plan["direction"]
    sign = 1 if side == "LONG" else -1
    risk = abs(entry-stop)
    change = sign*(price-entry)/risk
    previous = plan.get("seyir_path") or {}
    if not isinstance(previous, dict) or not number(change):
        return
    if not all(number(previous.get(k, 0)) for k in ("peak", "trough", "at")) or stamp <= previous.get("at", 0):
        return
    peak, trough = max(previous.get("peak", 0), change), min(previous.get("trough", 0), change)
    # A pivot on the profitable side of a deep LIMIT is not a loss boundary.
    broken = sign*(pivot-entry) < 0 and sign*(price-pivot) < 0
    distance = max(.5, (2 if note.get("route") in ("PULLBACK", "LIMIT_PULLBACK") else 1.25)*atr/risk)
    faded = peak >= 1 and peak-change >= distance
    action = "REVIEW" if broken or faded else "TRAIL" if peak >= 1 else "WATCH"
    path = dict(at=stamp, action=action, peak=peak, trough=trough)
    if action == "REVIEW":
        path["review_reason"] = "PIVOT" if broken else "GIVEBACK"
    if "first_review" in previous:
        path["first_review"] = previous["first_review"]
    elif action == "REVIEW":
        path["first_review"] = dict(at=stamp, price=price, reason=path["review_reason"])
    plan["seyir_path"] = path


def tracking_line(plan, now):
    path = plan.get("seyir_path")
    if (not isinstance(path, dict) or type(path.get("at")) is not int
            or not 0 <= now-path["at"] < TF_PERIOD_MS["5m"]):
        return ""
    action = {"REVIEW": "çıkışı incele", "TRAIL": "trend takibi", "WATCH": "izle"}.get(str(path.get("action")))
    if not action:
        return ""
    line = f"V2 gölge · {action} (5 dk kapanışı)"
    guard = plan.get("profit_guard")
    if (isinstance(guard, dict) and guard.get("at") == path["at"]
            and not guard.get("done") and number(guard.get("level"))):
        line += f" · Deneme stopu {guard['level']:.10g}"
    return line


def exposure(symbol, direction, positions, correlations, limit=3):
    """One theoretical risk unit per active signal. Do not infer account sizes."""
    if len(positions) >= limit:
        return "LIMIT"
    unknown = False
    for peer, side in positions:
        if peer == symbol:
            return "DUPLICATE"
        corr = correlations.get(frozenset((symbol, peer)))
        if not number(corr) or abs(corr) > 1 or side not in SIDES:
            unknown = True
        elif (corr if side == direction else -corr) >= .90:
            return "CORRELATED"
    return "UNKNOWN" if unknown else "OK"
