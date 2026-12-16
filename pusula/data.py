"""Public data only. No keys, order endpoints or shared Atlas state."""
import csv
import json
import math
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

from .model import BAR, SYMBOLS, Bar


def utc(day):
    return int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp())


def stamp(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%d %H:%M')


def candles(symbol, start, end):
    if symbol not in SYMBOLS:
        raise ValueError('Bilinmeyen kontrat')
    query = urlencode({'contract': symbol+'_USDT', 'from': start, 'to': end-1, 'interval': '4h'})
    url = 'https://api.gateio.ws/api/v4/futures/usdt/candlesticks?' + query
    for attempt in range(3):
        try:
            with urlopen(url, timeout=15) as response:
                return json.load(response)
        except (OSError, ValueError):
            if attempt == 2:
                raise
            time.sleep(1+attempt)


def validate(raw, start, end):
    rows = sorted((Bar.parse(row) for row in raw), key=lambda b: b.t)
    if [b.t for b in rows] != list(range(start, end, BAR)):
        raise ValueError('Eksik, mükerrer veya tarih dışı mum')
    return rows


def universe(start, end, cache=None):
    """Separate immutable replay caches from fresh observations."""
    def load(s):
        file = Path(cache)/f'{s}-{start}-{end}.json' if cache else None
        if file and file.is_file():
            return validate(json.loads(file.read_text()), start, end)
        raw = []
        for t in range(start, end, 1900*BAR):
            raw.extend(candles(s, t, min(t+1900*BAR, end)))
        bars = validate(raw, start, end)
        if file:
            file.parent.mkdir(exist_ok=True, parents=True)
            file.write_text(json.dumps(raw, separators=(',', ':')))
        return bars
    with ThreadPoolExecutor(max_workers=4) as pool:
        return dict(zip(SYMBOLS, pool.map(load, SYMBOLS)))


def funding(start, end):
    rates = {}
    with Path(__file__).with_name('funding.csv').open() as f:
        for row in csv.DictReader(f):
            t = int(row['utc_slot'])
            if t in rates:
                raise ValueError('Mükerrer fonlama')
            rates[t] = {s: float(row[s]) for s in SYMBOLS}
            if not all(math.isfinite(x) for x in rates[t].values()):
                raise ValueError('Geçersiz fonlama')
    if not set(range(start, end+1, 28800)).issubset(rates):
        raise ValueError('Fonlama aralığı eksik')
    return rates
