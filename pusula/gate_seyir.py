"""Read-only, on-demand Gate USDT perpetual observations. No account state."""
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
from math import isfinite
from urllib.parse import urlencode
from urllib.request import urlopen

from .data import validate
from .model import BAR
from .seyir import Minute, confirm, plan

URL = 'https://api.gateio.ws/api/v4/futures/usdt/candlesticks'
ISTANBUL = timezone(timedelta(hours=3))
LIMIT = 5


def ticker(value):
    name = str(value).strip().upper()
    for suffix in ('/USDT:USDT', '/USDT', '_USDT', 'USDT'):
        if name.endswith(suffix):
            name = name[:-len(suffix)]
            break
    return name if re.fullmatch('[A-Z0-9]{1,24}', name) else None


def candles(symbol, interval, start, end):
    query = urlencode({'contract': symbol+'_USDT', 'interval': interval,
                       'from': start, 'to': end-1})
    with urlopen(URL+'?'+query, timeout=12) as response:
        raw = json.load(response)
    if not isinstance(raw, list) or any(type(r['t']) is not int for r in raw):
        raise ValueError('Geçersiz Gate yanıtı')
    return raw


def minute(t, o, h, low, c, volume):
    o, h, low, c, v = map(float, (o, h, low, c, volume))
    if (t % 60 or not all(isfinite(x) for x in (o, h, low, c, v))
            or low <= 0 or low > min(o, c) or h < max(o, c) or v < 0
            or (not v and low != h)):
        raise ValueError('Geçersiz dakika')
    return Minute(t, o, h, low, c, v > 0)


def snapshot(symbol, window, end):
    history = validate(candles(symbol, '4h', window-22*BAR, window), window-22*BAR, window)
    p = plan(history[:-1], window)
    if not p:
        return f'{symbol} · gözlem seviyesi oluşmadı'
    raw = sorted(candles(symbol, '1m', window, end), key=lambda r: r['t'])
    if [r['t'] for r in raw] != list(range(window, end, 60)):
        raise ValueError('Eksik dakika')
    bars = []
    last = history[-1].c
    for row in raw:
        b = minute(*(row[k] for k in 'tohlcv'))
        if not b.traded and b.c != last:
            raise ValueError('İşlemsiz fiyat değişimi')
        bars.append(b)
        last = b.c
    if not bars or not bars[-1].traded:
        raise ValueError('Eski fiyat')
    floor = min(b.l for b in bars if b.traded)
    i = confirm(p, bars)
    if floor <= p.stop:
        state = 'alt sınır aşıldı'
    elif i is not None:
        state = 'teyit görüldü ' + clock(bars[i].t)
    elif floor < p.limit:
        state = 'eşik geçildi, teyit yok'
    else:
        state = 'eşik geçilmedi'
    return (f'{symbol} · kapanış {last:.8g} · eşik {p.limit:.8g}\n'
            f'{state} · eşiğe göre {last/p.limit-1:+.2%}')


def clock(t):
    return datetime.fromtimestamp(t, ISTANBUL).strftime('%H:%M')


def observe(symbols, symbol=None, *, annotate=None):
    names = list(dict.fromkeys(n for s in symbols if (n := ticker(s))))
    if not names:
        return 'BEKLE · Gate vadeli envanteri hazır değil.'
    if symbol is not None:
        name = ticker(symbol)
        if name not in names:
            return 'BEKLE · Atlas vadeli listesinde bulunamadı. Örnek /seyir BTC'
        names = [name]
    names = names[:LIMIT]
    now = int(time.time())
    window, end = now//BAR*BAR, (now-5)//60*60
    if end <= window:
        return 'BEKLE · Yeni dört saatlik dönemin ilk dakika kapanışı bekleniyor.'

    def read(name):
        try:
            return snapshot(name, window, end)
        except (OSError, HTTPException, ValueError, TypeError, KeyError, OverflowError):
            return f'{name} · BEKLE · veri doğrulanamadı'

    with ThreadPoolExecutor(max_workers=LIMIT) as pool:
        lines = list(pool.map(read, names))
    if annotate is not None:
        lines = [annotate(name, line) for name, line in zip(names, lines)]
    current = int(time.time())
    if not end <= current < min(window+BAR, end+120):
        return 'BEKLE · Gözlem süresi geçti. Sorguyu yenileyin.'
    return '\n'.join([f'ATLAS | SEYİR · Gate USDT vadeli · {clock(end)} TSİ',
                      f'Dönem sonu {clock(window+BAR)} TSİ · {len(names)} kontrat',
                      *lines, 'BEKLE · Araştırma gözlemi. İşlem sinyali üretmez.'])
