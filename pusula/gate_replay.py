"""Recheck frozen Seyir rules using Gate USDT futures, never spot or Binance."""
import argparse
import gzip
import json
import time
from concurrent.futures import ThreadPoolExecutor
from math import isfinite
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

from .data import stamp, utc, validate
from .futures import DAY, Market
from .gate_seyir import URL, minute
from .model import BAR, SYMBOLS, Bar
from .seyir import IncompleteSeries, plan, replay
from .seyir_risk import confirmed_event, portfolio, report

START, END = utc('2024-01-01'), utc('2026-12-01')
ARCHIVE = 'https://download.gatedata.org/futures_usdt/'


def read(cache, name, url):
    path = cache/name
    if path.exists():
        return path.read_bytes()
    for attempt in range(3):
        try:
            with urlopen(url, timeout=30) as response:
                raw = response.read()
            break
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2**attempt)
    tmp = path.with_suffix(path.suffix+'.tmp')
    tmp.write_bytes(raw)
    tmp.replace(path)
    return raw


def history(cache, symbol):
    raw = []
    start = START-4*DAY
    for a in range(start, END, 1900*BAR):
        b = min(a+1900*BAR, END)
        query = urlencode({'contract': symbol+'_USDT', 'interval': '4h', 'from': a, 'to': b-1})
        raw.extend(json.loads(read(cache, f'{symbol}-{a}-{b}.json', URL+'?'+query)))
    if any(type(r['t']) is not int for r in raw):
        raise ValueError('Hatalı zaman')
    return {b.t: b for b in validate(raw, start, END)}


def month(t):
    return stamp(t)[:7].replace('-', '')


def archive(cache, symbol, kind, m):
    name = f'{symbol}_USDT-{m}.csv.gz'
    raw = read(cache, kind+'-'+name, f'{ARCHIVE}{kind}/{m}/{name}')
    for line in gzip.decompress(raw).decode('ascii').splitlines():
        yield line.split(',')


def funding(records):
    rates = {}
    for ts, value in records:
        t, rate = int(ts), float(value)
        slot = t//3600*3600
        if t-slot > 60 or slot in rates or not isfinite(rate) or abs(rate) >= 1:
            raise ValueError('Geçersiz Gate fonlaması')
        rates[slot] = rate
    return rates


def load_rates(cache, symbol, bars):
    # Only download funding months that could affect a crossing, including midnight exits.
    months = set()
    for t in range(START, END-DAY+1, BAR):
        p = plan([bars[u] for u in range(t-22*BAR, t-BAR, BAR)], t)
        if p and bars[t].l < p.limit:
            months.update((month(t), month(t+DAY)))
    return funding(row for m in sorted(months)
                   for row in archive(cache, symbol, 'funding_applies', m))


def prefix(records, t, bars):
    """Never jump over an unknown minute or fill a price from the next trade."""
    minutes = []
    for u in range(t, t+DAY, 60):
        if u not in records:
            break
        b = records[u]
        start = u//BAR*BAR
        ref = bars[start]
        if b.t != u or b.l < ref.l or b.h > ref.h or (u == start and b.o != ref.o):
            raise ValueError('Gate dakika aralığı hatalı')
        minutes.append(b)
        if len(minutes) % 240 == 0:
            chunk = minutes[-240:]
            aggregate = Bar(start, chunk[0].o, max(x.h for x in chunk),
                            min(x.l for x in chunk), chunk[-1].c)
            if ref != aggregate:
                raise ValueError('Gate dakika ve dört saat fiyatları uyuşmuyor')
    return minutes


def evaluate(cache, symbol):
    bars = history(cache, symbol)
    rates = load_rates(cache, symbol, bars)
    shadow = replay(symbol, Market(bars, rates), START, END)
    events, gaps, blocked = [], [], []
    free = START
    records = {}
    loaded = None
    needed = {r['window']+dt for r in shadow for dt in range(0, DAY, 60)}
    for row in shadow:
        t = row['window']
        if t < free:
            blocked.append(stamp(t))
            continue
        # Keep at most two months in memory.
        months = (month(t), month(t+DAY-60))
        if loaded != months:
            records = {}
            for m in sorted(set(months)):
                for ts, v, c, h, low, o in archive(cache, symbol, 'candlesticks_1m', m):
                    u = int(ts)
                    if u not in needed:
                        continue
                    if u in records:
                        raise ValueError('Mükerrer Gate dakikası')
                    b = minute(u, o, h, low, c, v)
                    if b.traded:
                        records[u] = b
            loaded = months
        series = prefix(records, t, bars)
        try:
            event = confirmed_event(symbol, row, series, rates)
            if len(series) < 240 and event is None:
                raise IncompleteSeries('Eksik teyit veya gecikme aralığı')
        except IncompleteSeries:
            gaps.append(stamp(t))
            free = t+DAY  # unknown prior position, no accelerated re-entry
            continue
        if event:
            events.append(event)
            free = event[1]['exit_end']
    return events, dict(candidates=len(shadow), gaps=gaps, blocked=blocked)


def experiment(cache):
    cache.mkdir(exist_ok=True, parents=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        parts = list(pool.map(lambda s: evaluate(cache, s), SYMBOLS))
    result = portfolio(event for events, _ in parts for event in events)
    coverage = {s: part[1] for s, part in zip(SYMBOLS, parts)}
    if any(r['gaps'] for r in coverage.values()):
        for case in result['cases'].values():
            case['passed'] = False
    return dict(symbols=SYMBOLS, period='gate', start=stamp(START), end_exclusive=stamp(END),
                coverage=coverage, **result)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Seyir · Gate USDT vadeli arşiv kontrolü')
    parser.add_argument('--cache', type=Path, default=Path.home()/'.cache'/'pusula'/'gate')
    parser.add_argument('--export', type=Path)
    args = parser.parse_args()
    result = experiment(args.cache)
    for s, item in result['coverage'].items():
        print(f"{s} · {item['candidates']} aday · {len(item['gaps'])} eksik · "
              f"{len(item['blocked'])} çakışma")
    if any(item['gaps'] for item in result['coverage'].values()):
        print('Eksik arşiv · Sonuçlar yalnızca gözlenebilen işlemleri kapsar.')
    report(result)
    if args.export:
        args.export.write_text(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
