"""Portfolio controls for the minute-confirmed Seyir research model."""
import argparse
import json
import time
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from itertools import groupby
from math import fsum
from pathlib import Path

from .data import stamp, utc
from .futures import DAY, END, fetch
from .replay import FEE, FRICTION
from .seyir import (COMPLETE, EXTRA, FORWARD, FRESH, SPLIT, SYMBOLS, Plan,
                    confirmed, market, metrics, minute_bars, passed, replay)

TRAIN = SYMBOLS + EXTRA + FRESH + COMPLETE
CONTROL = tuple(('1000LUNC ALICE API3 BAND BEL CELO CHR CTSI ENJ FLOW GTC INJ IOTX '
                 'KAVA LPT MASK NEO ONE PEOPLE RLC RSR SFP SPELL VET XMR ZEN').split())
HOUR = 3600
BUDGET = 12
HOLD = 240
CASES = {'original': 'Seyir', 'fast': '4 saat', 'limited': 'Ortak risk', 'late': '1 dk geç'}


@dataclass(frozen=True, order=True)
class Signal:
    t: int
    symbol: str


def allocate(signals):
    """Accept only timestamps/symbols. Never read P&L, holding time or future exits."""
    recent, used = deque(), deque()
    weights = {}
    for now, batch in groupby(sorted(signals), key=lambda sig: sig.t):
        group = list(batch)
        if len(set(group)) != len(group) or now % 60:
            raise ValueError('Mükerrer veya hizasız karar')
        while recent and recent[0].t < now-HOUR:
            recent.popleft()
        while used and used[0][0] <= now-DAY:
            used.popleft()
        recent.extend(group)
        peers = len({sig.symbol for sig in recent})
        available = BUDGET-fsum(w for _, w in used)
        size = min(1., max(0., available)/len(group)) if peers >= 2 else 0.
        if size > 0:
            used.append((now, size*len(group)))
        for sig in group:
            weights[sig] = dict(peers=peers, size=size, reason=(
                'SOLO' if peers < 2 else 'FULL' if not size else 'SHARED' if size < 1 else 'OK'))
    return weights


def weighted(row, size):
    if not 0 < size <= 1:
        raise ValueError('Geçersiz risk payı')
    amounts = ('gross', 'cost', 'funding', 'net', 'stress', 'extreme', 'extreme_cost')
    return dict(row, size=size, **{k: row[k]*size for k in amounts})


def mark_path(row, bars, rates):
    """Estimated liquidation value at each minute close, not used for decisions."""
    entry = row['entry']
    risk = entry-row['stop']
    first = (utc(row['entry_bar'])-row['window'])//60
    last = (row['exit_end']-row['window'])//60
    funding = 0.
    marks = []
    for b in bars[first:last-1]:
        funding += max(0., rates.get(b.t+60, 0.))*b.c
        marks.append((b.c-entry-funding-(entry+b.c)*(FEE+FRICTION))/risk)
    marks.append(row['net'])
    return marks


def marked_drawdown(rows):
    changes = defaultdict(float)
    for row in rows:
        marks = row.get('_marks')
        if marks is None:
            return None
        start = utc(row['entry_bar'])
        previous = 0.
        for j, mark in enumerate(marks, 1):
            changes[start+j*60] += (mark-previous)*row['size']
            previous = mark
    value = high = dd = 0.
    for t in sorted(changes):
        value += changes[t]
        high = max(high, value)
        dd = max(dd, high-value)
    return dd


def assess(rows):
    m = metrics(rows)
    changes = defaultdict(float)
    for r in rows:
        changes[utc(r['entry_bar'])] += r['size']
        changes[r['exit_end']] -= r['size']
    current = peak = 0.
    for t in sorted(changes):
        current += changes[t]
        peak = max(peak, current)
    total = fsum(r['size'] for r in rows)
    m.update(peak_risk=peak, allocated=total, net_per_risk=m['net']/total if total else None,
             marked_dd=marked_drawdown(rows))
    ledger = [{k: v for k, v in row.items() if k != '_marks'} for row in rows]
    return dict(summary=m, passed=passed(m) and m['without_top_days'] > 0, ledger=ledger)


def symbol_events(cache, symbol, forward_end=None):
    data = market(cache, symbol, forward_end)
    if forward_end:
        periods = [(FORWARD, forward_end)]
    elif symbol in SYMBOLS:
        # Match the initial separate time control, including its cutoff.
        periods = [(utc('2021-01-01'), SPLIT), (SPLIT, END)]
    else:
        periods = [(utc('2023-01-01'), END)]
    for start, end in periods:
        free = start
        for shadow in replay(symbol, data, start, end):
            t = shadow['window']
            if t < free:
                continue
            raw = fetch(cache, symbol, 'klines', t, t+DAY, 60)
            event = confirmed_event(symbol, shadow, minute_bars(raw, data.bars[t]), data.rates)
            if event:
                free = event[1]['exit_end']
                yield event


def confirmed_event(symbol, shadow, bars, rates):
    p = Plan(shadow['window'], shadow['limit'], shadow['stop'], shadow['target'])
    original = confirmed(symbol, p, bars, rates)
    if original is None:
        return None
    fast = confirmed(symbol, p, bars, rates, max_minutes=HOLD)
    late = confirmed(symbol, p, bars, rates, max_minutes=HOLD, delay=True)
    for row in (original, fast, late):
        if row is not None:
            row['_marks'] = mark_path(row, bars, rates)
    return Signal(utc(original['entry_bar']), symbol), original, fast, late


def portfolio(events):
    events = list(events)
    weights = allocate(sig for sig, *_ in events)
    decisions = []
    cases = {k: [] for k in CASES}
    for sig, original, fast, late in sorted(events, key=lambda x: x[0]):
        if fast['entry_bar'] != original['entry_bar'] or utc(fast['entry_bar']) != sig.t:
            raise ValueError('Giriş takvimi uyuşmuyor')
        cases['original'].append(weighted(original, 1.))
        cases['fast'].append(weighted(fast, 1.))
        w = weights[sig]
        decisions.append(dict(symbol=sig.symbol, time=stamp(sig.t), **w))
        if w['size']:
            cases['limited'].append(weighted(fast, w['size']))
            if late:
                cases['late'].append(weighted(late, w['size']))
    return dict(decisions=decisions, cases={k: assess(rows) for k, rows in cases.items()})


def experiment(cache, forward_end=None, development=False):
    if forward_end is not None and (forward_end < FORWARD+DAY or forward_end % DAY):
        raise ValueError('İleri test en az bir tam UTC günü gerektirir')
    if forward_end and development:
        raise ValueError('İleri dönem ayrı değerlendirilir')
    universe = TRAIN if development else CONTROL
    def load(s):
        return list(symbol_events(cache, s, forward_end))
    with ThreadPoolExecutor(max_workers=5) as pool:
        events = [item for part in pool.map(load, universe) for item in part]
    return dict(symbols=universe, end_exclusive=stamp(forward_end or END),
                period='forward' if forward_end else 'development' if development else 'control',
                **portfolio(events))


def report(result):
    names = {'gate': 'Gate USDT vadeli', 'forward': 'İleri test', 'development': 'Geliştirme', 'control': 'Yeni semboller'}
    print(f"SEYİR · {names[result['period']]} · {len(result['symbols'])} kontrat")
    print('Sürüm        İşlem Gün  İsabet   Net R   2× R  Düşüş R   KF  Üç gün hariç R')
    for key, label in CASES.items():
        m = result['cases'][key]['summary']
        pf = f"{m['pf']:.2f}" if m['pf'] is not None else '—'
        win = f"{m['win']:.1%}" if m['win'] is not None else '—'
        print(f"{label:12} {m['n']:4} {m['days']:3} {win:>7} {m['net']:7.2f} {m['stress']:6.2f}"
              f" {m['dd']:8.2f} {pf:>5} {m['without_top_days']:10.2f}")
    row = result['cases']['limited']
    m = row['summary']
    print(f"Ortak risk · En yüksek açık stop riski {m['peak_risk']:.2f}R · "
          f"Toplam ayrılan {m['allocated']:.2f}R")
    print(f"Dakika kapanışlarında açık işlemler dahil düşüş {m['marked_dd']:.2f}R")
    print(' · '.join(f'{year} {v:+.2f}R' for year, v in m['years'].items()))
    print('Bu grup araştırma eşiklerini geçti.' if row['passed'] else 'BEKLE · Eşikler geçilmedi.')
    print('KF = kâr faktörü · Düşüş kapanışlardan ölçülür · Simülasyon, emir gönderilmez.')


def main():
    parser = argparse.ArgumentParser(description='Seyir · ortak risk karşılaştırması')
    parser.add_argument('--cache', default=Path.home()/'.cache'/'pusula')
    parser.add_argument('--export', type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--development', action='store_true', help='İlk 50 sözleşme')
    mode.add_argument('--forward', action='store_true', help='Yeni 26 kontrat, 17 Aralık 2026 sonrası')
    args = parser.parse_args()
    end = (int(time.time())-300)//DAY*DAY if args.forward else None
    if args.forward and end < FORWARD+DAY:
        print('BEKLE · 17 Aralık 2026 UTC ile başlayan ilk tam gün henüz hazır değil.')
        return 0
    try:
        result = experiment(args.cache, end, args.development)
        if args.export:
            args.export.write_text(json.dumps(result, ensure_ascii=False, allow_nan=False), encoding='utf8')
    except (OSError, ValueError, KeyError, IndexError, TypeError, OverflowError, EOFError) as exc:
        print(f'BEKLE · Tüm veriler doğrulanamadı ({type(exc).__name__}).')
        return 1
    report(result)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
