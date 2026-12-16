"""python -m pusula [--scan] [--export path] [--cache path]."""
import argparse
import json
import time
from dataclasses import asdict
from pathlib import Path
from .data import funding, stamp, universe
from .model import BAR, MODELS, SYMBOLS, WINDOW, signals
from .pair import leadership, pair_replay
from .replay import START, SPLITS, replay, select, stats


def experiment(data):
    periods = []
    for a, b in zip(SPLITS[:5], SPLITS[1:6]):
        rows = replay(data, a, b)
        rows['Denge'] = pair_replay(data, a, b)
        periods.append(rows)
    pick, dev = select(periods)
    pair = [p['Denge'] for p in periods]
    pooled = sum(pair, [])
    good = (min(map(len, pair)) >= 5 and len(pooled) >= 50
            and sum(stats(p)['net'] > 0 for p in pair) >= 3 and stats(pooled, 2)['net'] > 0)
    # Evaluate every frozen rule for transparency. No reselection on the holdout.
    a, b = SPLITS[-2:]
    rates = funding(a, b)
    test = replay(data, a, b, rates)
    test['Denge'] = pair_replay(data, a, b, rates)
    report = {}
    for m in (*MODELS, 'Denge'):
        train = [r for p in periods for r in p[m]]
        passed = good if m == 'Denge' else dev[m]['passed']
        eligible = passed and (m == pick or m == 'Denge')
        live_test = stats(test[m])
        qualifies = (eligible and len(test[m]) >= 30 and live_test['net'] > 0
                     and stats(test[m], 2)['net'] > 0)
        report[m] = dict(dev=stats(train), dev_stress=stats(train, 2), passed=passed,
                         folds=[stats(p[m]) for p in periods], test=live_test,
                         test_stress=stats(test[m], 2), forward_trial=qualifies,
                         ledger=[asdict(r) for r in train+test[m]])
    return dict(models=report, diagnostic=pick, splits=[stamp(t) for t in SPLITS],
                symbols=SYMBOLS, interval_hours=4)


def scan():
    """Research observations, never a portfolio position or an order."""
    now = int(time.time())
    t = now // BAR * BAR
    print('PUSULA   /   ARAŞTIRMA    •    BEKLE')
    try:
        data = universe(t-WINDOW*BAR, t)
        options = signals(data, t)
        if int(time.time()) // BAR * BAR != t:
            raise ValueError('Mum sınırı geçildi')
        print(f'{stamp(t)} UTC kapanışı   •   BTC son hafta {leadership(data, WINDOW)}/9 altcoinden güçlü')
        for m in MODELS:
            idea = options.get(m)
            if idea is None:
                print(f'{m:10} koşul oluşmadı')
            else:
                label = 'yukarı' if idea.side == 1 else 'aşağı'
                print(f'{m:10} {idea.symbol} {label} gözlemi · referans {idea.reference:g} · '
                      f'ATR {idea.atr:g} · tekrar kontrol {stamp(t+BAR)} UTC')
        current = leadership(data, WINDOW)
        print('Denge      ' + ('BTC üstünlüğü gözlendi' if current >= 7 else 'koşul oluşmadı'))
        print('Yalnızca kapanmış mumların gözlemi. Pozisyon veya emir üretilmez.')
        return 0
    except (OSError, KeyError, ValueError, TypeError, OverflowError, EOFError) as exc:
        print(f'Eşzamanlı fiyat verisi doğrulanamadı ({type(exc).__name__}).')
        return 1


def main():
    parser = argparse.ArgumentParser(description='Pusula · bağımsız Gate USDT araştırması')
    parser.add_argument('--cache', default=str(Path.home()/'.cache'/'pusula'))
    parser.add_argument('--export', type=Path, help='Deney sonuçları ve işlem kayıtları (JSON)')
    parser.add_argument('--scan', action='store_true', help='Son kapalı 4 saatlik mumları izle')
    args = parser.parse_args()
    if args.scan:
        return scan()
    try:
        result = experiment(universe(START, SPLITS[-1], args.cache))
        if args.export:
            args.export.write_text(json.dumps(result, ensure_ascii=False, allow_nan=False), encoding='utf8')
    except (OSError, KeyError, ValueError, TypeError, OverflowError, EOFError) as exc:
        print(f'BEKLE · Deney tamamlanamadı ({type(exc).__name__}).')
        return 1
    print('PUSULA  /  10 kontrat  •  4 saat  •  Net R\n')
    print('Model      Geliştirme     Son test       Adet    2× gider    En büyük düşüş')
    for m, row in result['models'].items():
        hold = row['test']
        print(f"{m:10} {row['dev']['net']:+9.2f}  {hold['net']:+13.2f}  {hold['n']:9d}"
              f"  {row['test_stress']['net']:+10.2f}   {hold['dd']:9.2f}")
    trials = [m for m, row in result['models'].items() if row['forward_trial']]
    print('İleri gözlem için uygun modeller · '+', '.join(trials) if trials
          else 'BEKLE · Hiçbir model iki aşamayı birlikte geçmedi.')
    print('Geliştirme fonlaması tahmini. Son testte yalnızca aleyhte fonlama. Emir iletilmez.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
