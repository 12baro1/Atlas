"""Seyir. Delayed deep retracement experiment on USDT perpetuals."""
import argparse
import json
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from math import isfinite
from pathlib import Path

from .data import stamp, utc
from .futures import BEGIN, DAY, END, fetch, final_rate, parse
from .model import BAR, SYMBOLS, Bar, atr
from .replay import FEE, FRICTION

EXTRA = tuple('BNB TRX DOT ATOM ETC XLM UNI AAVE'.split())
FRESH = tuple('NEAR FIL SAND AXS GALA CRV ALGO HBAR RUNE ICP'.split())
REPLICA = tuple(('1000SHIB ZEC DASH XTZ COMP SNX KSM ZIL IOTA THETA EGLD MANA '
                 'CHZ LDO APE OP AR FET GRT IMX STX SUSHI 1INCH DYDX').split())
# Not enough pre-2023 history. Never substitute symbols based on returns.
EXCLUDED = {'FET', 'STX'}
COMPLETE = tuple(s for s in REPLICA if s not in EXCLUDED)
LIFE = 6
SPLIT = utc('2025-01-01')
FORWARD = utc('2026-12-17')


def market(cache, s, forward_end=None):
    end = forward_end or END
    start = BEGIN if s in SYMBOLS else utc('2022-10-01')
    if forward_end:
        start = FORWARD-4*DAY  # warm-up only, no overlap in reported trades

    def collect(endpoint, days, interval):
        chunk = days*DAY
        return [row for a in range(start, end, chunk)
                for row in fetch(cache, s, endpoint, a, min(a+chunk, end), interval)]

    data = parse(s, collect('klines', 240, BAR), collect('fundingRate', 290, DAY),
                 start, end, BAR, funding_step=3600)
    data.rates[end] = final_rate(cache, s, end)
    return data


@dataclass(frozen=True)
class Plan:
    window: int
    limit: float
    stop: float
    target: float


def plan(bars, window):
    # 21 closed bars for ATR, then one entire waiting bar.
    if window % BAR or len(bars) != 21 or any(
            b.t != window-(22-i)*BAR for i, b in enumerate(bars)):
        raise ValueError('Referans zamanı uyuşmuyor')
    ref = bars[-1].c
    depth = 6*atr(bars)
    if not isfinite(ref) or not isfinite(depth) or depth <= 0 or ref <= 2*depth:
        return None
    return Plan(window, ref-depth, ref-2*depth, ref-depth/2)


def settlement(s, p, time_in, entry, end, price, reason, low, fund):
    risk = entry-p.stop
    if risk <= 0 or not all(map(isfinite, (entry, price, low, risk, fund))):
        raise ValueError('Geçersiz işlem')
    gross = (price-entry)/risk
    cost = (entry+price)*(FEE+FRICTION)/risk
    net = gross-cost-fund/risk
    adverse = low if reason == 'STOP' else price
    extreme_cost = (entry+adverse)*(FEE+FRICTION)/risk
    extreme = (adverse-entry-fund)/risk-extreme_cost
    return dict(symbol=s, **asdict(p), entry_bar=stamp(time_in), entry=entry,
                exit_end=end, exit_bar_end=stamp(end), exit=price, reason=reason,
                gross=gross, cost=cost, funding=fund/risk, net=net,
                stress=net-cost, extreme=extreme, extreme_cost=extreme_cost)


def outcome(s, p, data):
    """No touch fills, same-bar profits or beneficial price improvement."""
    if data.bars[p.window].l >= p.limit:
        return None
    fund = 0.
    for j in range(LIFE):
        t = p.window+j*BAR
        b = data.bars[t]
        for h in range(t+3600, t+BAR+1, 3600):
            rate = data.rates[h] if h % 28800 == 0 else data.rates.get(h, 0.)
            fund += max(0., rate)*b.c
        if b.l <= p.stop:
            exit_price, reason = min(p.stop, b.o), 'STOP'
        elif j and b.h >= p.target:
            exit_price, reason = p.target, 'TARGET'
        elif j == LIFE-1:
            exit_price, reason = b.c, 'TIME'
        else:
            continue
        return settlement(s, p, p.window, p.limit, t+BAR, exit_price, reason, b.l, fund)


def replay(s, data, start, end):
    if start >= end or start % BAR or end % BAR:
        raise ValueError('Dönem hatalı')
    rows = []
    t = start
    while t+LIFE*BAR <= end:
        p = plan([data.bars[u] for u in range(t-22*BAR, t-BAR, BAR)], t)
        row = outcome(s, p, data) if p else None
        if row:
            rows.append(row)
            t = row['exit_end']
        else:
            t += BAR
    return rows


def metrics(rows):
    by_day, exits, years = defaultdict(float), defaultdict(float), defaultdict(float)
    for row in rows:
        by_day[row['entry_bar'][:10]] += row['net']
        years[row['entry_bar'][:4]] += row['net']
        exits[row['exit_end']] += row['net']
    equity = peak = dd = 0.
    for t in sorted(exits):
        equity += exits[t]
        peak = max(peak, equity)
        dd = max(dd, peak-equity)
    n = len(rows)
    gains = [r['net'] for r in rows if r['net'] > 0]
    losses = [-r['net'] for r in rows if r['net'] < 0]
    net = sum(gains)-sum(losses)
    return dict(n=n, wins=len(gains), win=len(gains)/n if n else None,
                net=net, avg=net/n if n else None, days=len(by_day), dd=dd,
                stress=sum(r['stress'] for r in rows), extreme=sum(r['extreme'] for r in rows),
                pf=sum(gains)/sum(losses) if losses else None,
                mean_win=sum(gains)/len(gains) if gains else None,
                mean_loss=sum(losses)/len(losses) if losses else None,
                without_best=net-max(gains, default=0.),
                without_top_days=sum(sorted(by_day.values())[:-3]),
                worst_day=min(by_day.values(), default=None), years=dict(sorted(years.items())))


def passed(m):
    return (m['n'] >= 60 and m['win'] >= .60 and m['stress'] > 0
            and m['pf'] is not None and m['pf'] >= 1.20 and m['without_best'] > 0
            and sum(x > 0 for x in m['years'].values()) >= 2)


@dataclass(frozen=True)
class Minute(Bar):
    traded: bool = True


def minute_bars(raw, first):
    if len(raw) != 1440:
        raise ValueError('Bir tam günlük dakika verisi gerekli')
    bars = []
    for j, row in enumerate(raw):
        t = first.t+60*j
        o, h, l, c, volume = map(float, row[1:6])
        if (row[0] != t*1000 or row[6] != (t+60)*1000-1 or
                not all(isfinite(x) and x > 0 for x in (o, h, l, c))
                or not isfinite(volume) or volume < 0
                or l > min(o, c) or h < max(o, c)):
            raise ValueError('Eksik veya geçersiz dakika mumu')
        if not volume and (not bars or not o == h == l == c == bars[-1].c):
            raise ValueError('İşlemsiz dakikada fiyat değişti')
        bars.append(Minute(t, o, h, l, c, volume > 0))
    opening = bars[:240]
    aggregate = Bar(first.t, opening[0].o, max(b.h for b in opening),
                    min(b.l for b in opening), opening[-1].c)
    if aggregate != first:
        raise ValueError('Dakika ve dört saat verileri uyuşmuyor')
    return bars


def confirm(p, bars):
    touched = False
    # A live observation or an incomplete archive may end during the two-bar wait.
    for j in range(min(238, len(bars)-2)):
        b = bars[j]
        if not b.traded:
            continue
        if b.l <= p.stop:
            return None
        touched |= b.l < p.limit
        if touched and b.c > p.limit:
            wait, entry = bars[j+1], bars[j+2]
            if (not entry.traded or b.c >= p.target or wait.l <= p.stop or wait.h >= p.target
                    or not p.limit <= entry.o <= p.limit+.1*(p.limit-p.stop)):
                return None
            return j+2
    return None


class IncompleteSeries(ValueError):
    """A confirmed position did not reach any observable exit."""


def confirmed(s, p, bars, rates, *, max_minutes=None, delay=False):
    i = confirm(p, bars)
    if i is None:
        return None
    if delay:
        # The original entry has to exist. Recheck the band after one more minute.
        wait = bars[i]
        i += 1
        if i < 240 and i >= len(bars):
            raise IncompleteSeries('Gecikmeli giriş dakikası eksik')
        if (i >= 240 or not bars[i].traded or wait.l <= p.stop or wait.h >= p.target
                or not p.limit <= bars[i].o <= p.limit+.1*(p.limit-p.stop)):
            return None
    entry = bars[i].o
    deadline = p.window+DAY
    if max_minutes is not None:
        if type(max_minutes) is not int or max_minutes < 1:
            raise ValueError('Geçersiz çıkış süresi')
        deadline = min(deadline, bars[i].t+60*max_minutes)
    fund = 0.
    for b in bars[i:]:
        end = b.t+60
        if end % 3600 == 0:
            rate = rates[end] if end % 28800 == 0 else rates.get(end, 0.)
            fund += max(rate, 0.)*b.c
        if not b.traded:
            continue
        if b.l <= p.stop:
            price, reason = min(b.o, p.stop), 'STOP'
        elif b.h >= p.target:
            price, reason = p.target, 'TARGET'
        elif end >= deadline:
            price, reason = b.c, 'TIME'
        else:
            continue
        return settlement(s, p, bars[i].t, entry, end, price, reason, b.l, fund)
    raise IncompleteSeries('Dakika serisi yarım kaldı')


def filtered(cache, s, data, base):
    rows = []
    free = 0
    for r in base:
        t = r['window']
        if t < free:
            continue
        # No knowledge of a shadow position's future outcome is used here.
        p = Plan(t, r['limit'], r['stop'], r['target'])
        raw = fetch(cache, s, 'klines', t, t+DAY, 60)
        row = confirmed(s, p, minute_bars(raw, data.bars[t]), data.rates)
        if row is not None:
            free = row['exit_end']
            rows.append(row)
    return rows


def experiment(cache, minute=True, replica=True, forward_end=None):
    def evaluate(s):
        data = market(cache, s, forward_end)
        if forward_end:
            groups = [('forward', FORWARD, forward_end)]
        elif s in SYMBOLS:
            groups = [('dev', utc('2021-01-01'), SPLIT), ('time', SPLIT, END)]
        else:
            name = 'extra' if s in EXTRA else 'fresh' if s in FRESH else 'replica'
            groups = [(name, utc('2023-01-01'), END)]
        out = {}
        for name, start, end in groups:
            base = replay(s, data, start, end)
            out[name] = base
            if minute:
                out[name+'_confirmed'] = filtered(cache, s, data, base)
        return out
    universe = SYMBOLS+EXTRA+FRESH+(COMPLETE if replica else ())
    with ThreadPoolExecutor(max_workers=5) as pool:
        runs = list(pool.map(evaluate, universe))
    result = {}
    groups = ('dev', 'time', 'extra', 'fresh') + (('replica',) if replica else ())
    if forward_end:
        groups = ('forward',)
    for group in groups:
        for name in ([group, group+'_confirmed'] if minute else [group]):
            rows = sorted([r for run in runs for r in run.get(name, [])],
                          key=lambda r: (r['window'], r['symbol']))
            summary = metrics(rows)
            result[name] = dict(summary=summary, passed=passed(summary), ledger=rows)
    return result


def main():
    parser = argparse.ArgumentParser(description='Seyir · tarihsel long toparlanma deneyi')
    parser.add_argument('--cache', default=Path.home()/'.cache'/'pusula')
    parser.add_argument('--export', type=Path)
    parser.add_argument('--base-only', action='store_true', help='Dakikalık testi atla')
    parser.add_argument('--initial', action='store_true', help='Sadece ilk 28 sembol')
    parser.add_argument('--forward', action='store_true', help='Yalnız 17 Aralık 2026 sonrası tam günler')
    args = parser.parse_args()
    forward_end = None
    if args.forward:
        if args.initial:
            parser.error('İleri test sabit 50 sembol kullanır')
        # Wait until the latest settlement can be queried, even near midnight.
        forward_end = (int(time.time())-300)//DAY*DAY
        if forward_end < FORWARD+DAY:
            print('BEKLE · 17 Aralık 2026 UTC ile başlayan ilk tam gün henüz hazır değil.')
            return 0
    try:
        result = experiment(args.cache, not args.base_only, not args.initial, forward_end)
        if args.export:
            args.export.write_text(json.dumps(result, ensure_ascii=False, allow_nan=False), encoding='utf8')
    except (OSError, ValueError, KeyError, IndexError, TypeError, OverflowError, EOFError) as exc:
        print(f'BEKLE · Veri veya hesap doğrulanamadı ({type(exc).__name__}).')
        return 1
    if forward_end:
        print(f'SEYİR · İleri test · 17 Aralık 2026 – {stamp(forward_end-DAY)[:10]} dahil UTC')
    else:
        print('SEYİR · USDT sürekli vadeli · 15 Aralık 2026 dahil · UTC')
    if not args.initial:
        print('FET ve STX için başlangıç verisi eksik · Evren 50 kontrat')
    print('Küme              Adet Gün  İsabet   Net R   2× R    KF    Düşüş R')
    labels = dict(dev='Geliştirme', time='Zaman', extra='Ek 8', fresh='Yeni 10', replica='Tekrar 22',
                  forward='İleri test')
    for name, row in result.items():
        m = row['summary']
        group = labels[name.split('_')[0]]+(' / 1dk' if '_' in name else '')
        pf = f"{m['pf']:.2f}" if m['pf'] is not None else '—'
        win = f"{m['win']:.1%}" if m['win'] is not None else '—'
        print(f"{group:17} {m['n']:4} {m['days']:3} {win:>7} {m['net']:7.2f}"
              f" {m['stress']:7.2f} {pf:>5} {m['dd']:8.2f}")
    print('\nEn iyi üç giriş günü çıkarılırsa · Net R')
    for key, label in labels.items():
        if key in result:
            base = result[key]['summary']['without_top_days']
            alt = result.get(key+'_confirmed')
            comparison = f" · teyit {alt['summary']['without_top_days']:+.2f}" if alt else ''
            print(f'{label:12} doğrudan {base:+.2f}'+comparison)
    print('1dk = 1 dakika teyidi · KF = kâr faktörü · Gün = farklı giriş günü')
    print('Her grup ayrı ölçülür. En az 60 işlem ve iki pozitif yıl gerekir.')
    print('İşlemler aynı piyasa hareketini paylaşabilir. Net R hesap getirisi değildir.')
    print('Geçmiş simülasyonu · Emir gönderilmez.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
