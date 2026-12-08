"""Price levels shown in Telegram trade messages."""
import math

from target_ladder import target_price_order as target_display_order


def format_price(value, *, grouping=True):
    """Format prices without hiding small-coin precision."""
    if value is None:
        return "—"
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return str(value)
    if not math.isfinite(number):
        return "—"
    if number and abs(number) < 0.0000001:
        return str(number)
    rendered = f"{number:,.8f}" if grouping else f"{number:.8f}"
    rendered = rendered.rstrip("0").rstrip(".")
    if "." not in rendered:
        rendered += ".0"
    return rendered or "0"


def displayed_targets(plan):
    """Yield (display number, saved number, price)."""
    targets = [plan.get(f"tp{i}") for i in range(1, 5 if plan.get("tp4") is not None else 4)]
    return [(label, saved, targets[saved - 1])
            for label, saved in enumerate(target_display_order(plan.get("direction"), targets), 1)]


def displayed_target_number(plan, saved_level):
    return next((label for label, saved, _ in displayed_targets(plan) if saved == saved_level), saved_level)


def displayed_overlap(targets):
    if len(targets) != 4:
        return ""
    groups = {}
    for label, price in enumerate(targets, 1):
        if price is not None:
            try:
                value = float(price)
            except (TypeError, ValueError, OverflowError):
                continue
            groups.setdefault(value, []).append(f"TP{label}")
    same = [" ve ".join(labels) for labels in groups.values() if len(labels) > 1]
    return ("⚠️ " + "; ".join(same) + " aynı fiyatta. Hedefler korunuyor.") if same else ""


def format_plan_levels(entry, stop, tp1, tp2, tp3, trailing_stop=None, *, tp4=None, direction=None):
    prices = [tp1, tp2, tp3] + ([tp4] if tp4 is not None else [])
    ordered = [prices[i - 1] for i in target_display_order(direction, prices)]
    lines = [f"Giriş: {format_price(entry, grouping=False)} | Stop: {format_price(stop, grouping=False)}",
             " | ".join(f"TP{i}: {format_price(price, grouping=False)}"
                        for i, price in enumerate(ordered, 1))]
    if notice := displayed_overlap(ordered):
        lines.append(notice)
    if trailing_stop is not None and trailing_stop != stop:
        lines.append(f"Güncel stop: {format_price(trailing_stop, grouping=False)}")
    return "\n".join(lines)


def tracked_levels(plan):
    return format_plan_levels(plan.get("entry"), plan.get("stop_loss"), plan.get("tp1"),
                              plan.get("tp2"), plan.get("tp3"), plan.get("trailing_stop"),
                              tp4=plan.get("tp4"), direction=plan.get("direction"))


def confirmed_target_levels(plan):
    hits = set(plan.get("tps_hit") or ())
    return [level for level in (1, 2, 3, 4) if level in hits or plan.get(f"hit_tp{level}")
            or plan.get("status") == f"TP{level}"]
