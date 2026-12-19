"""Signal-time reservations and synchronized 5m valuations for the V2 exit study."""
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from math import isfinite

from execution_costs import adverse_funding_cost_r, estimate_stop_cost, realized_trade_cost
from shared.h4_correlation import correlations
from .seyir_audit import summarize
from .seyir_v2 import exposure, number

FIVE = 300_000


def _correlations(markets, symbols, signal):
    source = {}
    for symbol in symbols:
        market = markets[symbol.split("/")[0]]
        end = bisect_right(market["times"].get("4h", ()), signal)
        bars = market["h"].get("4h", ())[max(0, end-73):end]
        source[symbol] = {b.time: b.close for b in bars if b.close > 0 and isfinite(b.close)}
    return correlations(source, signal)


def _rank(item):
    # Fixed net-RR ordering. A future fill, return or exit time must never
    # break a tie between simultaneous signals.
    c = item["candidate"]
    rr = (c.get("risk_plan") or {}).get("weighted_net_rr", c.get("estimated_net_rr"))
    strength = c.get("strength")
    return (item["signal"], -rr if number(rr) else 0, -strength if number(strength) else 0,
            item["symbol"])


def _admit(attempts, markets, expiry, limited):
    active, accepted, blocked = [], [], Counter()
    peak = 0
    for item in sorted(attempts, key=_rank):
        at, c, symbol = item["signal"], item["candidate"], item["symbol"]
        active = [(t, sym, d) for t, sym, d in active if t >= at]
        positions = [(sym, d) for _, sym, d in active]
        if limited and positions:
            names = {symbol, *(sym for sym, _ in positions)}
            matrix = _correlations(markets, names, at) if len(positions) < 3 else {}
            reason = exposure(symbol, c["direction"], positions, matrix)
            if reason != "OK":
                blocked[reason] += 1
                continue
        accepted.append(item)
        # Install release events only AFTER admission. Same-close signals
        # cannot reuse a just-closed position. A missed LIMIT holds its
        # original reservation through expiry, like the SMC reference.
        if item["outcome"]:
            until = item["outcome"]["closed_at_ms"]
        elif item["detail"].get("reason") == "POSITION_OPEN_AT_DATA_CUTOFF":
            until = float("inf")
        elif c["entry_type"] == "LIMIT":
            until = at + expiry * 900_000 - 1
        else:
            until = at
        active.append((until, symbol, c["direction"]))
        peak = max(peak, len(active))
    return accepted, dict(blocked), peak


def _marks(item, history, rates):
    """Value remaining units at each closed candle, retaining executed TP legs.

    Funding uses the simulator's settlement rule. Hypothetical liquidation
    costs are recomputed on the open residual and never accumulated as fees.
    """
    row = item["outcome"] or item["mark"]
    trace = item["detail"]
    start, end = row["fill_time_ms"], row["closed_at_ms"]
    side = item["candidate"]["direction"]
    sign = 1 if side == "LONG" else -1
    entry = row["entry"]
    distance = abs(entry-row["stop_loss"])
    targets, weights = trace["targets"], trace["weights"]
    reductions, levels = trace["reductions"], trace["levels"]
    micro = history["5m"]
    first = bisect_left(micro, start, key=lambda b: b.time)
    last = bisect_left(micro, end, key=lambda b: b.time)
    bars = micro[first:last]
    if not bars or bars[0].time != start or len(bars)*FIVE != end-start:
        raise ValueError("Incomplete valuation history")
    events = [e for e in history["funding_records"] if start < e["timestamp"] < end]
    partial, remaining, funding = 0., 1., 0.
    filled = []
    for bar in bars[:-1]:
        at = bar.time + FIVE
        while len(filled) < len(reductions) and reductions[len(filled)][0] <= at:
            level = levels[len(filled)]
            size = reductions[len(filled)][1]
            partial += size*(targets[level-1]-entry)
            remaining -= size
            filled.append(level)
        while events and events[0]["timestamp"] <= at:
            event = events.pop(0)
            funding += adverse_funding_cost_r(
                side, entry, distance, start, event["timestamp"], candles=bars,
                funding_records=[event], timeframe_ms=FIVE,
                position_reductions=reductions)["funding_cost_r"]
        friction = realized_trade_cost(entry, bar.close, row["entry_type"], "TIME_EXIT",
                                       targets, filled, weights, **rates)["total"]
        yield at, (sign*(partial+remaining*(bar.close-entry))-friction)/distance - funding
    # Respect simulator priority, gaps and final charges, even on the fill bar.
    yield end, row["net_r"]


def _summary(selected, blocked, reserved, histories, rates):
    closed, marked = [], []
    changes, counts = defaultdict(float), Counter()
    missing = 0
    for item in selected:
        row = item["outcome"] or item["mark"]
        if not row:
            missing += int(item["detail"].get("reason") == "POSITION_OPEN_AT_DATA_CUTOFF")
            continue
        c = item["candidate"]
        # Size at the published entry, before observing the actual MARKET fill.
        stop_cost = estimate_stop_cost(c["entry"], c["stop_loss"], c["entry_type"], **rates)["total"]
        budget = abs(c["entry"]-c["stop_loss"]) + stop_cost
        factor = abs(row["entry"]-row["stop_loss"])/budget
        result = dict(symbol=item["symbol"], signal_time_ms=item["signal"],
                      closed_at_ms=row["closed_at_ms"], net_r=factor*row["net_r"])
        (closed if item["outcome"] else marked).append(result)
        counts[row["fill_time_ms"]] += 1
        counts[row["closed_at_ms"]] -= 1
        previous = 0.
        for at, value in _marks(item, histories[item["symbol"].split("/")[0]], rates):
            changes[at] += (value-previous)*factor
            previous = value
    equity = high = drawdown = 0.
    for at in sorted(changes):
        equity += changes[at]
        high = max(high, equity)
        drawdown = max(drawdown, high-equity)
    count = concurrent = 0
    for at in sorted(counts):
        count += counts[at]
        concurrent = max(concurrent, count)
    # Closing multiple trades at the same timestamp must not create a fake
    # drawdown through arbitrary within-timestamp ordering.
    same_time = Counter()
    for r in closed:
        same_time[r["closed_at_ms"]] += r["net_r"]
    stats = summarize(closed)
    stats["drawdown"] = summarize([dict(closed_at_ms=t, net_r=v) for t,v in same_time.items()])["drawdown"]
    return dict(accepted=len(selected), blocked=blocked, peak_reserved=reserved,
                peak_filled=None if missing else concurrent, closed=stats,
                open_count=len(marked)+missing, unpriced=missing,
                net_if_closed=None if missing else round(equity, 4),
                drawdown_5m=None if missing else round(drawdown, 4),
                trades=closed, open_marks=marked)


def portfolio_report(attempts, markets, histories, costs):
    rates = dict(maker_fee_rate=costs["maker_fee"], taker_fee_rate=costs["taker_fee"],
                 spread_rate=costs["spread_rate"], slippage_rate=costs["slippage_rate"])
    return {name: _summary(*_admit(attempts, markets, costs["limit_expiry_bars"], limited),
                           histories, rates)
            for name, limited in (("unlimited", False), ("limited", True))}
