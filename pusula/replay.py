"""Fixed, non-overlapping half-year experiments in units of original stop risk."""
from dataclasses import dataclass
from statistics import median
from .data import utc, stamp
from .model import BAR, MODELS, WINDOW, signals, trail

START = utc('2023-11-01')
SPLITS = [utc(d) for d in ('2024-01-01', '2024-07-01', '2025-01-01', '2025-07-01',
                           '2026-01-01', '2026-07-01', '2026-12-16')]
FEE, FRICTION = .00055, .00050


@dataclass(frozen=True)
class Trade:
    model: str
    symbol: str
    side: str
    decision_utc: str
    entry_utc: str
    exit_bar_end_utc: str
    entry: float
    stop: float
    exit: float
    reason: str
    gross_r: float
    fee_r: float
    friction_r: float
    funding_r: float

    def net(self, cost_factor=1):
        return self.gross_r - (self.fee_r+self.friction_r)*cost_factor - self.funding_r


def simulate(signal, bars, first, end, rates):
    """first is fill index, end is exclusive. No entry before the waiting bar closes."""
    entry, d, risk = bars[first].o, signal.side, signal.distance
    if bars[first].t != signal.decision + BAR or not signal.accepts(entry):
        return None
    stop = initial = entry - d*risk
    fund = 0.
    for i in range(first, min(first+signal.horizon, end)):
        b = bars[i]
        boundary = b.t + BAR
        if boundary % 28800 == 0:
            rate = .0001 if rates is None else max(0., d*rates[boundary][signal.symbol])
            fund += rate*b.c
        stop_hit = b.l <= stop if d == 1 else b.h >= stop
        target = signal.target
        if stop_hit:
            price = min(b.o, stop) if d == 1 else max(b.o, stop)
            reason = 'STOP' if initial == stop else 'TRAIL'
        elif target is not None and (b.h >= target if d == 1 else b.l <= target):
            price, reason = target, 'REVERT'
        elif i+1 == first + signal.horizon or i+1 == end:
            price = b.c
            reason = 'TIME' if i+1 == first + signal.horizon else 'CUTOFF'
        else:
            stop = trail(signal, stop, bars[max(0, i-17):i+1])
            continue
        return i, Trade(signal.model, signal.symbol, 'LONG' if d == 1 else 'SHORT',
                        stamp(signal.decision), stamp(bars[first].t), stamp(boundary),
                        entry, initial, price, reason, d*(price-entry)/risk,
                        (entry+price)*FEE/risk, (entry+price)*FRICTION/risk, fund/risk)


def replay(data, start, end, rates=None, models=MODELS):
    origin = data['BTC'][0].t
    lo, hi = (start-origin)//BAR, (end-origin)//BAR
    if lo < WINDOW or hi > len(data['BTC']) or any(t % BAR for t in (start, end)) or lo >= hi:
        raise ValueError('Yetersiz veya hizasız tarih aralığı')
    if end > SPLITS[-2] and rates is None:
        raise ValueError('Son kontrol için gerçek fonlama gerekli')
    rows = {m: [] for m in models}
    free = dict.fromkeys(models, lo)
    for i in range(lo, hi-1):
        # Decision uses only bars before i. Wait through i, fill at open of i+1.
        choices = signals({s: bars[i-WINDOW:i] for s, bars in data.items()}, origin+i*BAR)
        for m in models:
            if free[m] > i or m not in choices:
                continue
            idea = choices[m]
            result = simulate(idea, data[idea.symbol], i+1, hi, rates)
            if result is not None:
                last, trade = result
                rows[m].append(trade)
                free[m] = last+1
    return rows


def stats(rows, factor=1):
    pnl = [r.net(factor) for r in rows]
    total = high = dd = 0.
    for value in pnl:
        total += value
        high = max(high, total)
        dd = max(dd, high-total)
    wins = sum(x for x in pnl if x > 0)
    losses = -sum(x for x in pnl if x < 0)
    return dict(n=len(rows), net=total, avg=total/len(rows) if rows else None,
                pf=wins/losses if losses else None, dd=dd,
                win=sum(x > 0 for x in pnl)/len(rows) if rows else None)


def select(periods):
    """Only the five development folds may participate in model selection."""
    if len(periods) != 5:
        raise ValueError('Beş geliştirme dönemi gerekli')
    results = {}
    for m in MODELS:
        samples = [stats(p[m]) for p in periods]
        trades = [r for p in periods for r in p[m]]
        pooled, stress = stats(trades), stats(trades, 2)
        passed = (min(s['n'] for s in samples) >= 5 and pooled['n'] >= 50
                  and sum(s['net'] > 0 for s in samples) >= 3 and stress['net'] > 0)
        results[m] = dict(passed=passed, folds=samples, pooled=pooled, stress=stress,
                          median=median(s['avg'] or 0. for s in samples))
    pick = max(MODELS, key=lambda m: (results[m]['passed'], results[m]['median'], results[m]['pooled']['net']))
    return pick, results
