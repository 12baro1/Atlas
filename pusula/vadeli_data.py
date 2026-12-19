"""Validated Gate USDT perpetual hourly inputs. No credentials or account APIs."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from math import isfinite

from .gate_replay import archive, funding, month
from .model import SYMBOLS, Bar

HOUR = 3600
EXTRA = tuple("BNB TRX DOT ATOM ETC XLM UNI AAVE FIL NEAR".split())


def bounds(t):
    first = datetime.fromtimestamp(t, timezone.utc).replace(day=1,hour=0,minute=0,second=0,microsecond=0)
    nxt = first.replace(year=first.year + (first.month == 12), month=first.month % 12+1)
    return int(first.timestamp()), int(nxt.timestamp())


def hourly(rows, start, end):
    result = {}
    for ts, volume, close, high, low, opening in rows:
        t = int(ts)
        if (str(t) != str(ts) or t % HOUR or not start <= t < end or t in result):
            raise ValueError("Saatlik zaman dizisi geçersiz")
        values = opening, high, low, close, volume
        if any(type(x) not in (int, float, str) for x in values):
            raise ValueError("Geçersiz mum")
        o, h, l, c, v = map(float, values)
        if (not all(isfinite(x) and x > 0 for x in (o,h,l,c,v))
                or not l <= min(o,c) <= max(o,c) <= h):
            raise ValueError("Geçersiz mum")
        result[t] = Bar(t,o,h,l,c)
    return result


def history(cache, names, start, end):
    """Both bounds are UTC month boundaries. Retain gaps, never forward fill."""
    if (tuple(names) not in (SYMBOLS, EXTRA) or start >= end
            or start != bounds(start)[0] or end != bounds(end)[0]):
        raise ValueError("Geçersiz dönem veya sembol listesi")
    cache.mkdir(exist_ok=True, parents=True)

    def fetch(symbol):
        bars, rates = {}, {}
        t = start
        while t < end:
            nxt = bounds(t)[1]
            rows = archive(cache, symbol, "candlesticks_1h", month(t))
            bars.update(hourly(rows,t,nxt))
            events = funding(archive(cache,symbol,"funding_applies",month(t)))
            if not all(t <= u < nxt for u in events):
                raise ValueError("Dönem dışı fonlama")
            rates.update(events)
            t = nxt
        return bars, rates

    with ThreadPoolExecutor(max_workers=5) as pool:
        values = list(pool.map(fetch,names))
    return ({s:v[0] for s,v in zip(names,values)}, {s:v[1] for s,v in zip(names,values)})
