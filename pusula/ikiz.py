"""Matched Gate/Binance perpetuals. One unit per venue, no spot exposure."""
import argparse
from pathlib import Path

from .data import funding, stamp, universe
from .futures import history
from .model import BAR, SYMBOLS
from .replay import FEE, FRICTION, START, SPLITS

WEEK = 42*BAR
SLOT = 2*BAR


def pick(gate_rates, other, t):
    recent = range(t-WEEK+BAR, t, SLOT)
    if t % SLOT != BAR:
        raise ValueError('Yanlış fonlama sınırı')
    spreads = {s: sum(gate_rates[u][s]-other[s].rates[u] for u in recent) for s in SYMBOLS}
    s = max(SYMBOLS, key=lambda key: abs(spreads[key]))
    return s, -1 if spreads[s] > 0 else 1, abs(spreads[s])


def trade(gate, gate_rates, other, t):
    s, d, edge = pick(gate_rates, other, t)
    a, b = gate[s], other[s].bars
    end = t+WEEK
    scale = 20000 / (a[t].o+b[t].o)
    delta = d*((a[end].o-a[t].o)-(b[end].o-b[t].o)) * scale
    funding_bp = d*scale*sum(b[u-BAR].c*other[s].rates[u] - a[u-BAR].c*gate_rates[u][s]
                             for u in range(t+BAR, end, SLOT))
    costs = (a[t].o+b[t].o+a[end].o+b[end].o)*(FEE+FRICTION)*scale
    return dict(symbol=s, day=stamp(t), gate_side=d, spread=edge*10000,
                active=edge > 4*(FEE+FRICTION), funding=funding_bp, basis=delta,
                cost=costs, net=funding_bp+delta-costs, stress=funding_bp+delta-2*costs)


def experiment(cache):
    start, end = SPLITS[-2:]
    other = history(cache, start, end, BAR)
    if any(set(x.rates) != set(range(start, end, SLOT)) for x in other.values()):
        raise ValueError('Farklı fonlama takvimi')
    gate = {s: {b.t: b for b in rows if b.t >= start}
            for s, rows in universe(START, end, cache).items()}
    rates = funding(start, end)
    return [trade(gate, rates, other, t) for t in range(start+WEEK-BAR, end-WEEK, WEEK)]


def main():
    parser = argparse.ArgumentParser(description='İkiz · iki vadeli borsada fonlama farkı')
    parser.add_argument('--cache', default=Path.home()/'.cache'/'pusula')
    args = parser.parse_args()
    try:
        rows = experiment(args.cache)
    except (OSError, KeyError, ValueError, TypeError, OverflowError, IndexError, EOFError) as exc:
        print(f'BEKLE · Eşleşme doğrulanamadı ({type(exc).__name__}).')
        return 1
    print('İKİZ   /   Gate × Binance   ·   2026   ·   Tek bacak baz puanı')
    print('Senaryo       Hafta   Fonlama   Fiyat farkı    Gider       Net      2×')
    for label, group in [('Eşikli', [r for r in rows if r['active']]), ('Her hafta', rows)]:
        values = [sum(r[k] for r in group) for k in ('funding', 'basis', 'cost', 'net', 'stress')]
        print(f'{label:12} {len(group):5}' + ''.join(f'{v:10.2f}' for v in values))
    print('Tarihsel gözlem · Hesap getirisi hesaplanmaz. Emir iletilmez.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
