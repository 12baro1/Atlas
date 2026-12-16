"""Separate equal-notional, fixed-unit BTC vs nine-contract experiment."""
from math import fsum
from .model import BAR, SYMBOLS
from .data import stamp
from .replay import Trade, FEE, FRICTION, SPLITS

BASKET = SYMBOLS[1:]
WEIGHTS = {s: (1. if s == 'BTC' else -1/len(BASKET)) for s in SYMBOLS}
RISK = .04


def leadership(frames, i):
    # i is excluded. Compare the last close with the close seven days earlier.
    if i < 43:
        raise ValueError('Yetersiz dönem')
    gain = {s: frames[s][i-1].c / frames[s][i-43].c for s in SYMBOLS}
    return sum(gain['BTC'] > gain[s] for s in BASKET)


def pair_replay(data, start, end, rates=None):
    origin = data['BTC'][0].t
    lo, hi = (start-origin)//BAR, (end-origin)//BAR
    if end > SPLITS[-2] and rates is None:
        raise ValueError('Son kontrol için gerçek fonlama gerekli')
    if lo < 43 or hi > len(data['BTC']) or start % BAR or end % BAR or lo >= hi:
        raise ValueError('Eksik tarih aralığı')
    rows = []
    i = lo
    while i+1 < hi:
        if leadership(data, i) < 7 or leadership(data, i+1) < 7:
            i += 1
            continue
        first = i+1
        size = {s: w / data[s][first].o for s, w in WEIGHTS.items()}
        fund = 0.
        for j in range(first, min(first+42, hi)):
            t = data['BTC'][j].t + BAR
            marked = {s: q*data[s][j].c for s, q in size.items()}
            if t % 28800 == 0:
                fund += fsum(abs(v)*.0001 if rates is None else max(0., v*rates[t][s])
                             for s, v in marked.items())
            if j+1 == hi:
                reason = 'CUTOFF'
            elif j+1 == first+42:
                reason = 'TIME'
            elif fsum(marked.values()) <= -RISK:
                reason = 'STOP_CLOSE'
            elif leadership(data, j+1) <= 3:
                reason = 'BREADTH'
            else:
                continue
            legs = marked if j+1 == hi else {s: q*data[s][j+1].o for s, q in size.items()}
            gross = fsum(legs.values())
            turnover = 2 + fsum(abs(x) for x in legs.values())
            rows.append(Trade('Denge', 'BTC/BASKET', 'PAIR', stamp(data['BTC'][i].t),
                              stamp(data['BTC'][first].t), stamp(t), 0., -RISK, gross, reason,
                              gross/RISK, turnover*FEE/RISK, turnover*FRICTION/RISK, fund/RISK))
            i = j+2
            break
    return rows
