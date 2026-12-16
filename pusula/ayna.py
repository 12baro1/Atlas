"""Fixed, non-overlapping trials with same-time and opposite-direction controls."""
import argparse
import json
from dataclasses import asdict, replace
from pathlib import Path

from .data import funding, stamp, universe
from .model import BAR, SYMBOLS, WINDOW, atr, signals
from .replay import START, SPLITS, simulate


def outcome(idea, bars, first, rates):
    result = simulate(idea, bars, first, first+idea.horizon, rates)
    if result is None:
        return dict(net=0., stress=0., reason='GAP')
    last, trade = result
    return dict(**asdict(trade), net=trade.net(), stress=trade.net(2), duration=last-first+1)


def trials(data, start, end, rates):
    if end > SPLITS[-2] and rates is None:
        raise ValueError('Gerçek fonlama gerekli')
    origin = data['BTC'][0].t
    lo, hi = (start-origin)//BAR, (end-origin)//BAR
    if lo < WINDOW or start % BAR or end % BAR or start >= end:
        raise ValueError('Tarih aralığı geçersiz')
    for s in SYMBOLS:
        if len(data[s]) < hi or any(data[s][j].t != origin+j*BAR for j in range(lo-WINDOW, hi)):
            raise ValueError('Eksik veya hizasız veri')
    cards = []
    i = lo
    while i+31 <= hi:
        frames = {s: data[s][i-WINDOW:i] for s in SYMBOLS}
        idea = signals(frames, origin+i*BAR).get('Öncü')
        if idea is None:
            i += 1
            continue
        symbol = idea.symbol
        bars = data[symbol]
        sides = {side: outcome(replace(idea, side=d), bars, i+1, rates)
                 for side, d in [('LONG', 1), ('SHORT', -1)]}
        peers = []
        for s, frame in frames.items():
            if s != symbol:
                proxy = replace(idea, symbol=s, reference=frame[-1].c, atr=atr(frame))
                peers.append(outcome(proxy, data[s], i+1, rates)['net'])
        def ohlc(rows):
            return [[b.o, b.h, b.l, b.c] for b in rows]
        cards.append(dict(symbol=symbol, time=stamp(idea.decision), atr=idea.atr,
                          past=ohlc(frames[symbol]), future=ohlc(bars[i:i+31]),
                          daily=bars[i-1].c/bars[i-7].c-1, weekly=bars[i-1].c/bars[i-43].c-1,
                          breadth=sum(b[-1].c > b[-7].c for b in frames.values()),
                          robot='LONG' if idea.side > 0 else 'SHORT', sides=sides,
                          peers=sum(peers)/len(peers)))
        i += 31
    return cards


def summarize(cards):
    same = [c['sides'][c['robot']] for c in cards]
    return dict(n=len(cards), filled=sum(r['reason'] != 'GAP' for r in same),
                robot=sum(r['net'] for r in same), stress=sum(r['stress'] for r in same),
                inverse=sum(c['sides']['SHORT' if c['robot']=='LONG' else 'LONG']['net']
                            for c in cards), basket=sum(c['peers'] for c in cards))


def play(cards):
    total = bot = saved = missed = 0.
    for i, c in enumerate(cards, 1):
        print(f"\n{i}/{len(cards)}   24 saat {c['daily']:+.2%}   7 gün {c['weekly']:+.2%}"
              f"   24 saatte yükselen {c['breadth']}/10")
        closes = [b[3] for b in c['past']]
        low, high = min(closes), max(closes)
        print(''.join('▁▂▃▄▅▆▇█'[round(7*(v-low)/(high-low)) if high > low else 0]
                      for v in closes))
        key = ''
        while key not in ('l', 's', 'p', 'q'):
            key = input('Long [l]  Short [s]  Pas [p]  Çık [q] > ').lower().strip()
        if key == 'q':
            return
        side = {'l': 'LONG', 's': 'SHORT', 'p': 'PAS'}[key]
        pnl = c['sides'][side]['net'] if side != 'PAS' else 0.
        base = c['sides'][c['robot']]['net']
        if side == 'PAS':
            saved += max(-base, 0)
            missed += max(base, 0)
        total += pnl
        bot += base
        print(f"{c['symbol']} {c['time']} UTC · Sen {side} {pnl:+.2f}R · Öncü {c['robot']} {base:+.2f}R")
        print(f"Toplam {total:+.2f}R · Öncü {bot:+.2f}R · Pasla önlenen {saved:.2f}R · Kaçan {missed:.2f}R")


def main():
    parser = argparse.ArgumentParser(description='Ayna · geçmiş vadeli işlem kararları')
    parser.add_argument('--cache', default=Path.home()/'.cache'/'pusula')
    parser.add_argument('--export', type=Path)
    parser.add_argument('--play', action='store_true')
    args = parser.parse_args()
    try:
        data = universe(START, SPLITS[-1], args.cache)
        periods = [trials(data, a, b, funding(a, b) if b == SPLITS[-1] else None)
                   for a, b in zip(SPLITS, SPLITS[1:])]
        if args.export:
            args.export.write_text(json.dumps(periods, allow_nan=False), encoding='utf8')
        print('AYNA   /   4 saat · Öncü · geçmiş deneyi · 1R ilk stop mesafesi')
        if args.play:
            play([c for p in periods for c in p])
            return 0
        print('Başlangıç     Karar  Dolum   Öncü R   Tersi R   Sepet R    2× R')
        for a, cards in zip(SPLITS, periods):
            r = summarize(cards)
            print(f"{stamp(a)[:10]} {r['n']:8} {r['filled']:6} {r['robot']:8.2f}"
                  f" {r['inverse']:9.2f} {r['basket']:9.2f} {r['stress']:7.2f}")
        return 0
    except (OSError, KeyError, ValueError, TypeError, OverflowError, IndexError, EOFError) as exc:
        print(f'BEKLE · Deney tamamlanamadı ({type(exc).__name__}).')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
