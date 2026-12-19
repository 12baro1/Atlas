"""Cost feasibility and next-bar profit protection for shadow comparisons only."""
from math import isfinite

from execution_costs import realized_trade_cost
from price_precision import snap_price_to_tick
from target_ladder import KEYS, four_weights_by_price, prices, valid_geometry

from .seyir_v2 import fresh, number as _number


def first_partial(side, entry, stop, targets, weights, entry_type, *,
                  maker_fee, taker_fee, spread_rate, slippage_rate):
    """Net R if the nearest price fills, then the residual stops at entry.

    A feasibility check, not expected profit. Funding, future gaps and the
    actual order of intrabar touches are unknown at signal time.
    """
    if (side not in ("LONG", "SHORT") or entry_type not in ("LIMIT", "MARKET")
            or not isinstance(targets, (list, tuple)) or len(targets) not in (3, 4)
            or not all(_number(x) for x in (entry, stop, *targets))
            or not valid_geometry(side, entry, stop, targets)
            or not all(_number(x) and 0 <= x < 1 for x in
                       (maker_fee, taker_fee, spread_rate, slippage_rate))):
        return None
    if weights is None and len(targets) == 4:
        weights = four_weights_by_price(side, targets)
    if not isinstance(weights, dict):
        return None
    shares = [weights.get(k) for k in KEYS[:len(targets)]]
    if not all(_number(w) and 0 <= w <= 1 for w in shares) or sum(shares) <= 0:
        return None
    sign = 1 if side == "LONG" else -1
    first = min(targets, key=lambda p: sign*p)
    # Saved TP labels need not be in fill order. Tied targets fill together.
    hits = [i for i, p in enumerate(targets, 1) if p == first]
    fraction = sum(shares[i-1] for i in hits)/sum(shares)
    risk = abs(entry-stop)
    gross = fraction*abs(first-entry)/risk
    cost = realized_trade_cost(
        entry, entry, entry_type, "TRAILING_STOP", targets, hits, weights,
        maker_fee_rate=maker_fee, taker_fee_rate=taker_fee,
        spread_rate=spread_rate, slippage_rate=slippage_rate,
    )["total"]/risk
    if not (isfinite(cost) and isfinite(gross)):
        return None
    return dict(first=first, fraction=fraction, net_r=round(gross-cost, 8),
                cost_r=round(cost, 8), covered=round(gross-cost, 8) > 0)


def preview(candidate, costs=None):
    """Read pricing from the SMC risk plan or the explicit replay assumptions."""
    from config import Config
    plan = candidate.get("risk_plan") or {}
    if not isinstance(plan, dict):
        return None
    replay = costs is not None
    if not replay:
        def rate(key, fallback):
            return plan[key] if plan.get(key) is not None else fallback
        costs = dict(maker_fee=rate("maker_fee_rate", Config.MAKER_FEE_RATE),
                     taker_fee=rate("taker_fee_rate", Config.TAKER_FEE_RATE),
                     spread_rate=rate("spread_rate", Config.STOP_SPREAD_BUFFER_RATE),
                     slippage_rate=rate("slippage_rate", Config.STOP_SLIPPAGE_BUFFER_RATE))
    weights = candidate.get("partial_exit_weights")
    if weights is None and not replay:
        weights = plan.get("partial_exit_weights")
    if replay and weights is None and candidate.get("tp4") is None:
        from backtest import _configured_partial_tp_weights
        weights = _configured_partial_tp_weights()
    return first_partial(
        candidate.get("direction"), candidate.get("entry"), candidate.get("stop_loss"),
        prices(candidate), weights,
        candidate.get("entry_type"), **costs)


def protective_stop(side, entry, targets, atr, tick, close, previous):
    """Tighten only after a favorable close at or beyond the nearest target.

    Use at most half of the favorable move and allow two pre-entry ATR of
    retracement above breakeven. Apply the resulting stop from the next bar.
    """
    if (side not in ("LONG", "SHORT") or not targets
            or not all(_number(x) and x > 0 for x in (entry, *targets, atr, tick, close, previous))):
        return previous
    sign = 1 if side == "LONG" else -1
    first = min(sign*(p-entry) for p in targets)
    move = sign*(close-entry)
    if first <= 0 or move < first:
        return previous
    locked = max(0., min(move/2, move-2*atr))
    raw = entry + sign*locked
    proposed = snap_price_to_tick(raw, tick, "floor" if sign == 1 else "ceiling")
    if (not _number(proposed) or sign*(proposed-previous) <= 0
            or sign*(proposed-entry) < 0 or sign*(close-proposed) <= 0):
        return previous
    return proposed


def track_protection(plan, candle, stamp):
    """Save a separate 5m shadow path without touching the tracked trade."""
    note = plan.get("seyir_v2")
    side = plan.get("direction")
    if (not fresh(note, plan.get("symbol"), side, plan.get("opened_at"))
            or note.get("reason") == "DATA" or type(stamp) is not int
            or not _number(getattr(candle, "volume", None)) or candle.volume <= 0
            or side not in ("LONG", "SHORT") or not plan.get("entry_reached")
            or type(plan.get("entry_reached_at")) is not int or plan["entry_reached_at"] >= stamp
            or not _number(note.get("tick")) or not _number(note.get("atr"))
            or not all(_number(x) and x > 0 for x in
                       (plan.get("entry"), plan.get("stop_loss"), candle.close, candle.high, candle.low))):
        return
    prior = plan.get("profit_guard") or {}
    if (not isinstance(prior, dict) or prior.get("done")
            or type(prior.get("at", 0)) is not int or prior.get("at", 0) >= stamp):
        return
    previous = prior.get("level", plan["stop_loss"])
    if not _number(previous) or previous <= 0:
        return
    if prior and stamp - prior.get("at", 0) != 300_000:
        # A missing observation can conceal a stop. Never resume as if it survived.
        plan["profit_guard"] = dict(at=stamp, done=True, reason="GAP")
        return
    if prior and (candle.low <= previous if side == "LONG" else candle.high >= previous):
        plan["profit_guard"] = dict(at=stamp, done=True, level=previous)
        return
    level = protective_stop(side, plan["entry"], prices(plan), note["atr"], note["tick"],
                            candle.close, previous)
    if level != plan["stop_loss"]:
        plan["profit_guard"] = dict(at=stamp, level=level)
