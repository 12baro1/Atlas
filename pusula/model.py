"""Deterministic four-hour decisions. Timestamps are UTC seconds, bars stamped at open."""
from dataclasses import dataclass
from math import isfinite
from statistics import fmean, median

SYMBOLS = tuple("BTC ETH SOL XRP ADA DOGE LINK AVAX LTC BCH".split())
BAR = 14400
WINDOW = 61
MODELS = ("Öncü", "Sapma", "Yayılım")


@dataclass(frozen=True)
class Bar:
    t: int
    o: float
    h: float
    l: float
    c: float

    @classmethod
    def parse(cls, row):
        b = cls(int(row['t']), *(float(row[k]) for k in 'ohlc'))
        if (b.t % BAR or not all(isfinite(x) and x > 0 for x in
                                  (b.o, b.h, b.l, b.c, float(row['v'])))
                or b.l > min(b.o, b.c) or b.h < max(b.o, b.c)):
            raise ValueError('Geçersiz Gate mumu')
        return b


@dataclass(frozen=True)
class Signal:
    model: str
    symbol: str
    side: int
    decision: int
    reference: float
    atr: float
    score: float
    target: float | None = None

    @property
    def distance(self):
        return self.atr * (1.5 if self.model == 'Sapma' else 2.0)

    @property
    def horizon(self):
        return {'Öncü': 30, 'Sapma': 9, 'Yayılım': 60}[self.model]

    def accepts(self, price):
        return (isfinite(price) and price > self.distance
                and abs(price - self.reference) <= self.atr
                and (self.target is None or self.side * (self.target - price) > 0))


def atr(bars):
    return fmean(max(curr.h, prev.c) - min(curr.l, prev.c)
                 for prev, curr in zip(bars[-21:-1], bars[-20:]))


def signals(frames, closed_at):
    """Each frame ends at the decision boundary. Reject partial universe observations."""
    if closed_at % BAR or set(frames) != set(SYMBOLS):
        raise ValueError('Eşzamanlı 10 kontrat gerekli')
    for bars in frames.values():
        if len(bars) != WINDOW or any(b.t != closed_at - (WINDOW-i)*BAR for i, b in enumerate(bars)):
            raise ValueError('Eksik veya eski mum')
    daily = {s: b[-1].c / b[-7].c - 1 for s, b in frames.items()}
    weekly = {s: b[-1].c / b[-43].c - 1 for s, b in frames.items()}
    center = median(daily.values())
    up = sum(x > 0 for x in daily.values())
    widths = {d: (sum(d*x > 0 for x in daily.values()), sum(d*x > 0 for x in weekly.values()))
              for d in (1, -1)}
    best = {}

    def offer(candidate):
        old = best.get(candidate.model)
        if old is None or candidate.score > old.score:
            best[candidate.model] = candidate

    for s in SYMBOLS:
        b = frames[s]
        last = b[-1]
        a = atr(b)
        if not isfinite(a) or a <= 0:
            raise ValueError('ATR hesaplanamadı')
        # Distance to the price implied by the basket's median one-day return.
        residual = last.c - b[-7].c * (1 + center)
        d = -1 if residual > 0 else 1
        wick = last.h - last.c if d == 1 else last.c - last.l
        if (4 <= up <= 6 and abs(residual) >= 2.5*a and d*(last.c-last.o) > 0
                and 3*wick <= last.h-last.l):
            offer(Signal('Sapma', s, d, closed_at, last.c, a,
                         abs(residual)/a, last.c - residual/2))
        d = 1 if weekly[s] > 0 else -1
        day_count, week_count = widths[d]
        if not weekly[s] or week_count < 6:
            continue
        strength = abs(last.c - b[-43].c)/a
        def breaks(n):
            prior = b[-n-1:-1]
            return last.c > max(x.h for x in prior) if d == 1 else last.c < min(x.l for x in prior)
        if week_count >= 7 and breaks(60):
            offer(Signal('Yayılım', s, d, closed_at, last.c, a, strength))
        if day_count >= 6 and breaks(3):
            for j in (-4, -3, -2):
                avg = fmean(x.c for x in b[j-19:j+1])
                if b[j].l <= avg <= b[j].h:
                    offer(Signal('Öncü', s, d, closed_at, last.c, a, strength))
                    break
    return best


def trail(signal, stop, bars):
    d = signal.side
    if signal.model == 'Sapma':
        return stop
    if signal.model == 'Öncü':
        candidate = bars[-1].c - d * 3 * signal.atr
    else:
        channel = bars[-18:]
        candidate = min(x.l for x in channel) if d == 1 else max(x.h for x in channel)
    return max(stop, candidate) if d == 1 else min(stop, candidate)
