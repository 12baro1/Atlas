"""Read-only Binance USDT perpetual history. No account or order endpoints."""
import json
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from math import isfinite
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

from .data import utc
from .model import BAR, SYMBOLS, Bar

DAY = 86400
BEGIN = utc('2020-10-01')
END = utc('2026-12-16')


@dataclass(frozen=True)
class Market:
    bars: dict[int, Bar]
    rates: dict[int, float]


def fetch(cache, symbol, endpoint, start, stop, step):
    interval = {DAY: '1d', BAR: '4h', 60: '1m'}[step]
    key = f'{symbol}-{endpoint}-{start}-{stop}-{interval}.json'
    path = Path(cache) / key
    if path.exists():
        return json.loads(path.read_text())
    params = dict(symbol=symbol+'USDT', startTime=start*1000, endTime=stop*1000-1, limit=1000)
    if endpoint == 'klines':
        params.update(interval=interval, limit=1500 if step <= BAR else 1000)
    url = 'https://fapi.binance.com/fapi/v1/' + endpoint + '?' + urlencode(params)
    for attempt in range(3):
        try:
            with urlopen(url, timeout=25) as f:
                rows = json.load(f)
            if (endpoint == 'fundingRate' and isinstance(rows, list)
                    and len(rows) == params['limit'] and stop-start >= 2*DAY):
                # An exchange can increase settlement frequency within the interval.
                mid = start + ((stop-start)//(2*DAY))*DAY
                rows = (fetch(cache, symbol, endpoint, start, mid, step)
                        + fetch(cache, symbol, endpoint, mid, stop, step))
            elif not isinstance(rows, list) or not rows or len(rows) >= params['limit']:
                raise ValueError('Eksik veya kırpılmış yanıt')
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(rows))
            return rows
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2**attempt)


def parse(symbol, candles, events, start, stop, step, *, funding_step=7200):
    bars, rates = {}, {}
    for row in candles:
        t = int(row[0]) // 1000
        if t in bars or row[0] != t*1000 or row[6] != (t+step)*1000-1:
            raise ValueError('Hatalı mum zamanı')
        bars[t] = Bar.parse(dict(zip('tohlcv', [t, *row[1:6]])))
    for row in events:
        ms = int(row['fundingTime'])
        t = ms // (funding_step*1000) * funding_step
        rate = float(row['fundingRate'])
        if (row['symbol'] != symbol+'USDT' or t in rates or ms-t*1000 > 60000
                or not isfinite(rate) or abs(rate) >= 1):
            raise ValueError('Fonlama kaydı geçersiz')
        rates[t] = rate
    if set(bars) != set(range(start, stop, step)):
        raise ValueError('Eksik veya fazladan fiyat')
    # SOL also has historical 2h and 4h settlements. Never collapse them onto the 8h grid.
    if not set(range(start, stop, 2*BAR)) <= rates.keys() <= set(range(start, stop, funding_step)):
        raise ValueError('Fonlama takvimi eksik')
    if symbol == 'SOL':
        # During the November 2022 schedule change, eight-hour checks alone
        # would miss a lost two-hour settlement.
        required = set(range(utc('2022-11-09T16:00'), utc('2022-11-10T04:00'), 14400))
        required.update(range(utc('2022-11-10T04:00'), utc('2022-11-18T08:00'), 7200))
        if any(start <= t < stop and t not in rates for t in required):
            raise ValueError('SOL ara fonlaması eksik')
    return Market(bars, rates)


def history(cache, start=BEGIN, stop=END, step=DAY):
    def load(symbol):
        def collect(endpoint, chunk):
            return [row for a in range(start, stop, chunk)
                    for row in fetch(cache, symbol, endpoint, a, min(stop, a+chunk), step)]
        return parse(symbol, collect('klines', 950*DAY), collect('fundingRate', 290*DAY),
                     start, stop, step)
    with ThreadPoolExecutor(max_workers=4) as pool:
        return dict(zip(SYMBOLS, pool.map(load, SYMBOLS)))


def final_rate(cache, symbol, end=END):
    rows = fetch(cache, symbol, 'fundingRate', end, end+60, DAY)
    if len(rows) != 1 or rows[0]['symbol'] != symbol+'USDT' or not (
            end*1000 <= rows[0]['fundingTime'] < (end+60)*1000):
        raise ValueError('Son fonlama eksik')
    r = float(rows[0]['fundingRate'])
    if not isfinite(r) or abs(r) >= 1:
        raise ValueError('Son fonlama geçersiz')
    return r
