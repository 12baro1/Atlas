"""Weekly futures portfolios. Sizing uses only information available one day earlier."""
import argparse
import json
from pathlib import Path
from statistics import median, stdev

from .data import stamp, utc
from .futures import DAY, END, SYMBOLS, final_rate, history
from .replay import FEE, FRICTION

RULES = ('Akış', 'Yarış', 'Kalabalık', 'Yarım yarış', 'Yarım kalabalık', 'Örgü')


def weights(markets, t, rule):
    def price(s, n):
        return markets[s].bars[t-(n+2)*DAY].c

    if rule in ('Yarım yarış', 'Yarım kalabalık', 'Örgü'):
        momentum = weights(markets, t, 'Yarış')
        carry = weights(markets, t, 'Kalabalık')
        mix = {'Yarım yarış': 1., 'Yarım kalabalık': 0., 'Örgü': .5}[rule]
        return {s: .5*(mix*momentum[s] + (1-mix)*carry[s]) for s in SYMBOLS}
    if rule == 'Akış':
        out = {}
        for s in SYMBOLS:
            a, b = (price(s, 0) - price(s, i) for i in (28, 84))
            vol = stdev(price(s, i)/price(s, i+1)-1 for i in range(30))
            out[s] = ((1 if a > 0 else -1)*min(.10, .003/vol)
                      if vol > 0 and a*b > 0 else 0.)
        return out
    if rule == 'Yarış':
        scores = {s: price(s, 0)/price(s, 28)-1 for s in SYMBOLS}
    elif rule == 'Kalabalık':
        scores = {s: -sum(markets[s].rates.get(i, 0.)
                          for i in range(t-22*DAY, t-DAY, 7200)) for s in SYMBOLS}
    else:
        raise ValueError('Bilinmeyen model')
    ranked = sorted(SYMBOLS, key=scores.get)
    return {s: (-1/6 if s in ranked[:3] else 1/6 if s in ranked[-3:] else 0.)
            for s in SYMBOLS}


def simulate(markets, first, end, rule, factor=1):
    equity = peak = 1.
    costs = funding = dd = 0.
    qty = dict.fromkeys(SYMBOLS, 0.)
    weeks, curve, changes = [], [], []
    for i, t in enumerate(range(first, end, DAY)):
        bars = {s: markets[s].bars[t] for s in SYMBOLS}
        # Prior day was marked at close. Carry any gap to today's open.
        if i:
            equity += sum(q*(bars[s].o-markets[s].bars[t-DAY].c) for s, q in qty.items())
        if i % 7 == 0:
            w = weights(markets, t, rule)
            if sum(map(abs, w.values())) > 1.0000001 or equity <= 0:
                raise ValueError('Portföy sınırı')
            new = {s: equity*w[s]/bars[s].o for s in SYMBOLS}
            turnover = sum(abs(new[s]-qty[s])*bars[s].o for s in SYMBOLS)
            fee = turnover*(FEE+FRICTION)*factor
            weeks.append(dict(day=stamp(t)[:10], before=equity, weights=w, cost=fee))
            qty = new
            equity -= fee
            costs += fee
        for s, q in qty.items():
            b, rates = bars[s], markets[s].rates
            # Only settlements AFTER entry, including midnight before the next rebalance.
            paid = q*(b.o*sum(rates.get(u, 0.) for u in range(t+7200, t+DAY, 7200))
                      + b.c*rates[t+DAY])
            equity += q*(b.c-b.o) - paid
            funding += paid
        if t+DAY == end:
            fee = sum(abs(q)*bars[s].c for s, q in qty.items())*(FEE+FRICTION)*factor
            equity -= fee
            costs += fee
        if equity <= 0:
            raise ValueError('Sermaye tükendi')
        peak = max(peak, equity)
        dd = max(dd, 1-equity/peak)
        curve.append(equity)
    for j, week in enumerate(weeks):
        after = weeks[j+1]['before'] if j+1 < len(weeks) else equity
        week['change'] = after-week['before']
        if any(week['weights'].values()):
            changes.append(week['change'])
    loss = -sum(x for x in changes if x < 0)
    return dict(net=equity-1, dd=dd, costs=costs, funding=funding, n=len(changes),
                pf=sum(x for x in changes if x > 0)/loss if loss else None,
                curve=curve, weeks=weeks)


def evaluate(markets, years, rules=RULES):
    report = {}
    for rule in rules:
        rows = {}
        for year in years:
            a, b = utc(f'{year}-01-01'), min(END, utc(f'{year+1}-01-01'))
            row = simulate(markets, a, b, rule)
            stress = simulate(markets, a, b, rule, 2)
            row.update(stress=stress['net'], stress_dd=stress['dd'])
            rows[year] = row
        report[rule] = rows
    return report


def passed(rows, development):
    years = list(rows.values())
    enough = all(r['n'] >= 40 and max(r['dd'], r['stress_dd']) < .25 for r in years)
    if development:
        return (enough and len(years) == 4 and sum(r['net'] > 0 for r in years) >= 3
                and sum(r['stress'] for r in years) > 0)
    return enough and len(years) == 2 and all(r['stress'] > 0 for r in years)


def choose(dev):
    candidates = [rule for rule, rows in dev.items() if passed(rows, True)]
    return max(candidates, key=lambda m: median(r['stress'] for r in dev[m].values()), default=None)


def experiment(cache):
    markets = history(cache)
    dev = evaluate(markets, range(2021, 2025))
    winner = choose(dev)
    if winner != 'Örgü':
        raise ValueError('Geliştirme seçimi değişti, kontrol kapalı')
    for s in SYMBOLS:
        markets[s].rates[END] = final_rate(cache, s)
    control = evaluate(markets, (2025, 2026), (winner,))[winner]
    # Diagnostic only. Never reselect the launch day from these outcomes.
    for y, row in control.items():
        a, b = utc(f'{y}-01-01'), min(END, utc(f'{y+1}-01-01'))
        row['offsets'] = [row['net']] + [
            simulate(markets, a+i*DAY, b, winner)['net'] for i in range(1, 7)]
    return dict(dev=dev, winner=winner, control=control, passed=passed(control, False))


def main():
    parser = argparse.ArgumentParser(description='Ritim · vadeli portföy deneyi')
    parser.add_argument('--cache', default=Path.home()/'.cache'/'pusula')
    parser.add_argument('--export', type=Path)
    args = parser.parse_args()
    try:
        r = experiment(args.cache)
        if args.export:
            args.export.write_text(json.dumps(r, ensure_ascii=False, allow_nan=False), encoding='utf8')
    except (OSError, KeyError, ValueError, TypeError, OverflowError, IndexError, EOFError) as exc:
        print(f'BEKLE · Deney doğrulanamadı ({type(exc).__name__}).')
        return 1
    print('RİTİM  /  Binance USDT sürekli vadeli · 2026 son gün 15 Aralık UTC')
    print('Geliştirme        2021     2022     2023     2024  · net')
    for model, rows in r['dev'].items():
        print(f'{model:15}' + ''.join(f"{v['net']:9.2%}" for v in rows.values()))
    print(f"Kontrol · {r['winner']}   Net     2× gider   Düşüş    Aktif hafta")
    for y, v in r['control'].items():
        print(f"{y:16} {v['net']:8.2%} {v['stress']:9.2%} {v['dd']:8.2%} {v['n']:8}")
        print(f"  Fiyat {v['net']+v['costs']+v['funding']:+.2%} · Fonlama {-v['funding']:+.2%}"
              f" · İşlem gideri {-v['costs']:+.2%} · Artıda başlangıç {sum(x > 0 for x in v['offsets'])}/7")
    print('İleri gözlem adayı' if r['passed'] else 'BEKLE · Kontrol geçilmedi')
    print('Geçmiş simülasyonu. Emir gönderilmez.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
