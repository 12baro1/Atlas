"""Shared strategy plan geometry and labeled exits."""
import math
from decimal import Decimal

from execution_costs import estimate_plan_cost, estimate_stop_cost
from price_precision import normalize_tick_size, snap_price_to_tick

KEYS = ("tp1", "tp2", "tp3", "tp4")
FOUR_WEIGHTS = dict(zip(KEYS, (.20, .40, .24, .16)))
EARLY_NET_R = .80


def target_price_order(direction, targets):
    """Return saved TP numbers from nearest to farthest on the profit side."""
    order = list(range(1, len(targets) + 1))
    direction = str(direction or "").upper()
    if len(targets) != 4 or direction not in {"LONG", "SHORT"}:
        return order
    try:
        numeric = [float(price) for price in targets]
    except (TypeError, ValueError, OverflowError):
        return order
    if not all(math.isfinite(price) and price > 0 for price in numeric):
        return order
    return sorted(order, key=lambda level: numeric[level - 1], reverse=direction == "SHORT")


def four_weights_by_price(direction, targets):
    """Allocate rank weights without moving any saved target or stop trigger."""
    return {KEYS[saved - 1]: FOUR_WEIGHTS[KEYS[rank]]
            for rank, saved in enumerate(target_price_order(direction, targets))}


def prices(plan):
    return [plan.get(k) for k in KEYS[:4 if plan.get("tp4") is not None else 3]]


def valid_geometry(side, entry, stop, targets):
    if side not in {"LONG", "SHORT"} or not targets:
        return False
    if not all(math.isfinite(x) and x > 0 for x in (entry, stop, *targets)):
        return False
    sign = 1 if side == "LONG" else -1
    # With 4 targets the original three keep their strict structural order.
    # The separate net-R target can coincide with or pass one of them.
    structural = targets[1:] if len(targets) == 4 else targets
    return (sign * (entry - stop) > 0 and all(sign * (p - entry) > 0 for p in targets)
            and all(sign * (b - a) > 0 for a, b in zip(structural, structural[1:])))


def fill_order(levels, side, break_even):
    sign = 1 if side in {"LONG", "BUY"} else -1
    # Same-price exits close together before the stop migration can affect a
    # farther target; original label/weight stays attached to each execution.
    return sorted(levels, key=lambda pair: (sign * pair[1], pair[0] == break_even, pair[0]))


def overlap_notice(targets):
    if len(targets) != 4:
        return ""
    same = [f"TP{i}" for i, value in enumerate(targets[1:], 2) if value == targets[0]]
    return ("⚠️ TP1 ve " + " / ".join(same) + " aynı fiyatta. Hedefler korunuyor.") if same else ""


def early_target(side, entry, stop, order_type, tick, fees, minimum_net=EARLY_NET_R):
    """Invert the same TP net-R formula used by RiskEngine."""
    if side not in {"LONG", "SHORT"}:
        return None
    sign = 1 if side == "LONG" else -1
    try:
        entry, stop, minimum_net = float(entry), float(stop), float(minimum_net)
        if not all(math.isfinite(x) and x > 0 for x in (entry, stop, minimum_net)):
            return None
        distance = sign * (entry - stop)
        maker = max(0.0, float(fees["maker_fee_rate"]))
        slope = 1 - sign * maker
        if distance <= 0 or slope <= 0:
            return None
        base = estimate_plan_cost(entry, {"tp1": entry}, {"tp1": 1.0}, order_type, **fees)
        stopped = estimate_stop_cost(entry, stop, order_type, **fees)
        denominator = distance + stopped["total"] - stopped["entry_fee"]
        delta = (minimum_net * denominator + base["total"]) / slope
        ideal = entry + sign * delta
        if not math.isfinite(ideal) or ideal <= 0:
            return None
        step = normalize_tick_size(tick)
        direction = "ceiling" if sign > 0 else "floor"
        target = snap_price_to_tick(ideal, step, direction) if step else math.nextafter(ideal, math.inf if sign > 0 else -math.inf)
        # Account for floating boundary error with the actual cost function.
        cost = estimate_plan_cost(entry, {"tp1": target}, {"tp1": 1.0}, order_type, **fees)
        if (sign * (target - entry) - cost["total"]) / denominator < minimum_net - 1e-13:
            target = (float(Decimal(str(target)) + sign * Decimal(str(step))) if step else
                      math.nextafter(target, math.inf if sign > 0 else -math.inf))
        return target if target > 0 else None
    except (TypeError, ValueError, KeyError, OverflowError):
        return None
