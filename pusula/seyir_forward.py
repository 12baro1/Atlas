"""Forward observation of the first V2 exit. No order or journal transitions."""
from execution_costs import realized_trade_cost
from target_ladder import KEYS, prices, valid_geometry
from timing import TF_PERIOD_MS

from .seyir_v2 import fresh, number

WIDTH = TF_PERIOD_MS["5m"]
MODEL = "per_fill_maker_taker_with_market_friction"
RATES = ("maker_fee_rate", "taker_fee_rate", "spread_rate", "slippage_rate")


def _trigger(plan):
    note, path = plan.get("seyir_v2"), plan.get("seyir_path")
    side = plan.get("direction")
    if (plan.get("strategy_id") != "smc" or plan.get("model_id")
            or side not in ("LONG", "SHORT") or not isinstance(path, dict)
            or not fresh(note, plan.get("symbol"), side, plan.get("opened_at"))
            or note.get("reason") == "DATA" or type(plan.get("entry_reached_at")) is not int):
        return
    first = path.get("first_review")
    if not isinstance(first, dict) or first.get("reason") not in ("PIVOT", "GIVEBACK"):
        return
    at = first.get("at")
    if (type(at) is int and not at % WIDTH
            and plan["opened_at"] <= plan["entry_reached_at"] < at):
        return at


def _valid_position(hits, weights, count):
    return (isinstance(hits, list) and isinstance(weights, list) and len(weights) == count
            and all(number(w) and 0 <= w <= 1 for w in weights) and abs(sum(weights)-1.) <= 1e-8
            and all(type(i) is int and 1 <= i <= count for i in hits)
            and len(set(hits)) == len(hits))


def freeze_review(plan, stamp, hits, weights):
    """Freeze the position at the decision close, before any next-bar events."""
    if "seyir_exit" in plan or _trigger(plan) != stamp or plan.get("status") != "PENDING":
        return
    if not _valid_position(hits, weights, len(prices(plan))):
        return
    plan["seyir_exit"] = dict(at=stamp, hits=list(hits), weights=list(weights))


def estimate_exit(plan, trial, price):
    """Use the plan's recorded per-fill rates, never current configuration."""
    entry, stop, side = plan.get("entry"), plan.get("stop_loss"), plan.get("direction")
    targets = prices(plan)
    payload = plan.get("payload")
    costs = payload.get("execution_costs") if isinstance(payload, dict) else None
    if (not isinstance(costs, dict) or costs.get("model") != MODEL
            or costs.get("entry_type") not in ("LIMIT", "MARKET")
            or not all(number(costs.get(k)) and 0 <= costs[k] < 1 for k in RATES)
            or not all(number(x) and x > 0 for x in (entry, stop, price, *targets))
            or not valid_geometry(side, entry, stop, targets)):
        return
    hits, weights = trial.get("hits"), trial.get("weights")
    if not _valid_position(hits, weights, len(targets)):
        return
    remaining = 1 - sum(weights[i-1] for i in hits)
    if remaining <= 1e-9:
        return
    risk = abs(entry-stop)
    sign = 1 if side == "LONG" else -1
    partial = sum((targets[i-1]-entry)*weights[i-1] for i in hits)
    gross = sign*(partial + (price-entry)*remaining)/risk
    charge = realized_trade_cost(
        entry, price, costs["entry_type"], "SHADOW_EXIT", targets, hits, dict(zip(KEYS, weights)),
        **{k: costs[k] for k in RATES})["total"]/risk
    net = gross - charge
    if all(number(x) for x in (gross, charge, net)):
        return dict(price=price, gross_r=round(gross, 4), cost_r=round(charge, 4), net_r=round(net, 4))


def observe_open(plan, stamp, price, volume, source):
    """Caller proved the first trade or the exact next closed bar's open."""
    trial = plan.get("seyir_exit")
    if (not isinstance(trial, dict) or "net_r" in trial or type(stamp) is not int
            or trial.get("at") != stamp or _trigger(plan) != stamp
            or not number(volume) or volume <= 0):
        return
    result = estimate_exit(plan, trial, price)
    if result:
        trial.update(result, source=source)


def observed_net(plan, through):
    """Reconcile stored figures before using them in an attribution report."""
    trial = plan.get("seyir_exit")
    if (not isinstance(trial, dict) or trial.get("source") not in ("bar", "trade")
            or type(through) is not int or type(trial.get("at")) is not int
            or trial["at"] > through or trial["at"] != _trigger(plan)):
        return
    result = estimate_exit(plan, trial, trial.get("price"))
    if result and all(trial.get(k) == v and number(trial.get(k)) for k, v in result.items()):
        return result["net_r"]
