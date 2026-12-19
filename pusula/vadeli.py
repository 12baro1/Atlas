"""Hourly recovery plans for the fixed Gate USDT perpetual universe. No orders."""
from dataclasses import dataclass
from math import isfinite

from .data import stamp
from .replay import FEE, FRICTION
from .vadeli_data import HOUR, bounds

HOLD = 48
LOOKBACK = 73
CHARGE = FEE + FRICTION


@dataclass(frozen=True)
class Plan:
    symbol: str
    decision: int
    close: float
    drop: float

    @property
    def entry_at(self):
        return self.decision + HOUR

    @property
    def deadline(self):
        return self.entry_at + HOLD*HOUR

    @property
    def stop(self):
        return self.close - self.drop

    @property
    def target(self):
        return self.close + .5*self.drop

    @property
    def band(self):
        return self.close - .2*self.drop, self.close + .2*self.drop


def signal(bars, at):
    """Data are keyed by opening time. Only candles closing at or before at are used."""
    if at % HOUR or len(bars) != 10:
        raise ValueError("Eksik evren veya zaman hatası")
    if any(t not in series for series in bars.values() for t in range(at-LOOKBACK*HOUR,at,HOUR)):
        return "GAP", None
    leader, biggest = None, -1.
    for symbol, series in bars.items():
        before, close = series[at-25*HOUR].c, series[at-HOUR].c
        change = 1-close/before
        if leader is None or change > biggest:
            leader, biggest = Plan(symbol,at,close,before-close), change
    if leader.close > .90*(leader.close+leader.drop):
        return "QUIET", leader
    if not 0 < leader.stop < leader.close < leader.target or not isfinite(leader.target):
        return "INVALID", None
    if leader.deadline > bounds(at)[1]:
        return "MONTH_END", None
    return "PLAN", leader


def simulate(plan, series, end, rates=None):
    """Return only what was observable by end, including pending and open states."""
    if end % HOUR:
        raise ValueError("Yalnız kapanmış saatler kullanılabilir")
    start = plan.entry_at
    if end < start:
        return "PLAN", None
    if end == start:
        return "PENDING", None
    if start not in series:
        return "UNPRICED", None
    entry = series[start].o
    low, high = plan.band
    if not low <= entry <= high:
        return "SKIP", None
    risk = entry-plan.stop
    funding = 0.
    for t in range(start, min(end,plan.deadline), HOUR):
        bar = series.get(t)
        if bar is None:
            return "UNPRICED", None
        if rates is not None:
            if t % (8*HOUR) == 0 and t not in rates:
                raise ValueError(f"{plan.symbol} fonlama eksik {stamp(t)}")
            funding += max(0., rates.get(t,0.))*bar.o
        if bar.l <= plan.stop:
            reason, price = "STOP", min(bar.o,plan.stop)
        elif bar.h > plan.target:
            reason, price = "TARGET", plan.target
        elif t+HOUR == plan.deadline:
            reason, price = "TIME", bar.c
        else:
            continue
        done = t+HOUR
        # Current observations have no funding archive. Never present an
        # incomplete result as a historical net profit.
        row = dict(symbol=plan.symbol, decision=stamp(plan.decision), entry_bar=stamp(start),
                   entry=entry, stop=plan.stop, target=plan.target, exit_price=price,
                   exit_end=stamp(done), closed_at=done, reason=reason)
        if rates is not None:
            gross = (price-entry)/risk
            cost = CHARGE*(entry+price)/risk
            carry = funding/risk
            worst = bar.l if reason == "STOP" else price
            row.update(gross=gross,cost=cost,funding=carry,net=gross-cost-carry,
                       stress=gross-2*cost-carry,
                       extreme=(worst-entry-CHARGE*(entry+worst)-funding)/risk)
        return "CLOSED", row
    return "OPEN", dict(entry=entry)


def run(bars, start, end, rates=None):
    """Replay a UTC month, or its observed prefix, without overlapping plans."""
    if start != bounds(start)[0] or end % HOUR or not start < end <= bounds(start)[1]:
        raise ValueError("Beklenmeyen ay aralığı")
    rows, gaps, skipped = [], 0, 0
    at = start
    month_end = bounds(start)[1]
    while at <= end and at < month_end:
        state, plan = signal(bars,at)
        detail = None
        if state == "GAP":
            gaps += 1
        if state == "PLAN":
            state, detail = simulate(plan, bars[plan.symbol],end,
                                     None if rates is None else rates[plan.symbol])
            if state in ("UNPRICED","OPEN","PLAN","PENDING"):
                break
            if state == "CLOSED":
                rows.append(detail)
                at = detail["closed_at"]
            elif state == "SKIP":
                skipped += 1
        at += HOUR
    return dict(state=state,plan=plan,detail=detail,trades=rows,gaps=gaps,skipped=skipped)
