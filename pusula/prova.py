"""Paired, read-only path replays of one native Atlas futures plan."""
from dataclasses import dataclass, replace
from math import dist, log, log2, sqrt
from statistics import fmean

from backtest_runner import simulate_trade_partial
from execution_costs import realized_trade_cost
from target_ladder import KEYS, valid_geometry

from .seyir_forward import MODEL, RATES
from .seyir_v2 import number

STEP = 900_000
DAY = 96
HISTORY = 60 * DAY
HORIZON = 48
NEIGHBORS = 40


@dataclass(frozen=True)
class Plan:
    side: str
    entry: float
    stop: float
    targets: tuple
    weights: dict
    fees: dict

    @property
    def sign(self):
        return 1 if self.side == "LONG" else -1

    @property
    def first(self):
        return min(self.targets, key=lambda x: self.sign * x)

    @classmethod
    def from_setup(cls, item):
        costs = item.execution_costs
        keys = KEYS if item.tp4 is not None else KEYS[:3]
        targets = tuple(getattr(item, key) for key in keys)
        if (item.strategy_id != "smc" or item.model_id or item.entry_type != "LIMIT"
                or not all(number(x) and x > 0 for x in (item.entry_price, item.stop_loss, *targets))
                or not valid_geometry(item.direction, item.entry_price, item.stop_loss, targets)):
            raise ValueError("Üç veya dört hedefli SMC LIMIT planı gerekli")
        if not isinstance(costs, dict) or costs.get("model") != MODEL:
            raise ValueError("Maliyet modeli eksik")
        weights = costs.get("partial_exit_weights")
        if (not isinstance(weights, dict) or set(weights) != set(keys)
                or not all(number(w) and 0 < w < 1 for w in weights.values())
                or abs(sum(weights.values()) - 1) > 1e-8
                or not all(number(costs.get(k)) and 0 <= costs[k] < 1 for k in RATES)):
            raise ValueError("Eksik pay veya oran")
        return cls(item.direction, item.entry_price, item.stop_loss, targets,
                   dict(weights), {k: costs[k] for k in RATES})


def verify(bars, end, count, *, allow_gaps=False):
    if (type(end) is not int or end % STEP or end <= 0 or len(bars) != count):
        raise ValueError("Eksik dönem")
    for i, b in enumerate(bars):
        if allow_gaps and b is None:
            continue
        if (type(b.time) is not int or b.time != end - (count - i) * STEP
                or not all(number(x) and x > 0 for x in (b.open, b.high, b.low, b.close, b.volume))
                or not b.low <= min(b.open, b.close) <= max(b.open, b.close) <= b.high):
            raise ValueError("Geçersiz fiyat geçmişi")


def signature(past):
    """One day ending strictly before the first bar of a potential outcome."""
    vol = sqrt(fmean(log(b.close / b.open)**2 for b in past))
    low, high = min(b.low for b in past), max(b.high for b in past)
    close = past[-1].close
    if not vol or high <= low:
        return None
    returns = [log(close / past[-n].open) / (sqrt(n) * vol) for n in (4, 24, DAY)]
    state = (*returns, 2 * (close - low) / (high - low), log2(vol))
    if not all(number(x) for x in state):
        raise ValueError("Geçersiz durum")
    return state


def neighbors(bars):
    current = signature(bars[-DAY:])
    if current is None:
        return []
    candidates = []
    # Fixed slots, independent of when a trade would exit or even fill.
    for i in range(DAY, len(bars) - DAY - HORIZON + 1, HORIZON):
        if None in bars[i-DAY:i]:
            continue
        prior = signature(bars[i-DAY:i])
        if prior is not None and abs(current[-1] - prior[-1]) <= 1:
            distance = dist(current, prior)
            if distance <= 2.5:
                candidates.append((distance, i))
    return sorted(candidates)[:NEIGHBORS]


def _exit(plan, path, single):
    targets = [plan.first] if single else list(plan.targets)
    weights = {"tp1": 1.} if single else plan.weights
    result = simulate_trade_partial(plan.entry, plan.stop, targets, path, plan.side,
                                    weights, max_holding_bars=len(path))
    cost = realized_trade_cost(plan.entry, result["exit_price"], "LIMIT",
                               result["exit_reason"], targets, result["levels"],
                               weights, **plan.fees)["total"] / abs(plan.entry - plan.stop)
    gross = result["net_rr"]  # The shared OHLC simulator returns R before costs.
    if not number(gross) or not number(cost) or not number(gross - 2 * cost):
        raise ValueError("Geçersiz çıkış")
    return dict(net=gross-cost, stress=gross-2*cost, reason=result["exit_reason"],
                cost=cost, levels=result["levels"])


def paired(plan, bars, anchor, reference):
    """Scale historical prices to today's reference. Never move a plan's risk levels."""
    sign = plan.sign
    ratio = reference / anchor
    path = [replace(b, open=b.open*ratio, high=b.high*ratio,
                    low=b.low*ratio, close=b.close*ratio) for b in bars]
    if len(path) != HORIZON or not all(number(x) and x > 0 for b in path
                                       for x in (b.open, b.low, b.high, b.close)):
        raise ValueError("Eksik sonuç penceresi")
    # One full bar of latency. A would-be marketable order is outside the model.
    if sign * (path[1].open - plan.entry) <= 0:
        return dict(state="MISSED")
    for i, b in enumerate(path):
        # Unlike the two wicks, the open is known to precede any intrabar fill.
        if sign * (b.open - plan.first) >= 0:
            return dict(state="PASSED")
        adverse, favorable = (b.low, b.high) if sign == 1 else (b.high, b.low)
        if 1 <= i <= 8 and sign * (adverse - plan.entry) < 0:
            # An entry wick proves no earlier TP. Keep only the adverse excursion.
            clamp = min if sign == 1 else max
            fill = replace(b, open=clamp(b.open, plan.entry), close=clamp(b.close, plan.entry),
                           high=clamp(b.high, plan.entry), low=clamp(b.low, plan.entry))
            rest = [fill, *path[i+1:]]
            return dict(state="FILLED", offset=i, ladder=_exit(plan, rest, False),
                        first=_exit(plan, rest, True))
        if sign * (favorable - plan.first) >= 0:
            return dict(state="PASSED")
        if i == 8:
            break
    return dict(state="UNFILLED")


def stats(rows, key):
    filled = [r[key] for r in rows if r["state"] == "FILLED"]
    if not filled:
        return {"n": 0}
    net = [r["net"] for r in filled]
    trimmed = sorted(net)[:-1]
    return dict(n=len(net), wins=sum(x > 0 for x in net), mean=fmean(net),
                stress=fmean(r["stress"] for r in filled), worst=min(net),
                without_best=fmean(trimmed) if trimmed else None)


def rehearse(plan, bars, end):
    verify(bars, end, HISTORY, allow_gaps=True)
    missing = bars.count(None)
    if missing > 4 or None in bars[-DAY:]:
        raise ValueError("Eksik geçmiş veya güncel veri")
    reference = bars[-1].close
    if plan.sign * (reference - plan.entry) <= 0:
        return {"state": "CROSSED"}
    if plan.sign * (reference - plan.first) >= 0:
        return {"state": "PASSED"}
    matches = neighbors(bars)
    rows = []
    for distance, i in matches:
        if None in bars[i:i+HORIZON]:
            continue  # Never refill the shortlist after opening outcome windows.
        outcome = paired(plan, bars[i:i+HORIZON], bars[i-1].close, reference)
        rows.append(dict(start=bars[i].time, distance=distance, **outcome))
    return dict(state="REPLAY", rows=rows, missing=missing, omitted=len(matches)-len(rows),
                ladder=stats(rows, "ladder"),
                first=stats(rows, "first"), reference=reference)
