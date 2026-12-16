"""Display-only bridge between native Atlas opportunities and Seyir."""
from math import isfinite

from timing import closed_htf_candles

from .data import validate
from .gate_seyir import LIMIT, clock, observe, ticker
from .model import BAR
from .seyir import plan


def eligible(item):
    return (item.strategy_id == 'smc' and item.direction == 'LONG'
            and not getattr(item, 'model_id', None)
            and item.symbol.endswith('/USDT:USDT') and ticker(item.symbol) is not None)


def scan_context(item, data):
    """Reuse the scan's closed candles after selection. Never request 1m data here."""
    try:
        if not eligible(item) or data.get('symbol') != item.symbol:
            return {}
        observed = data['snapshot_timestamp_ms']
        window = item.evidence_at_ms//(BAR*1000)*BAR
        if type(observed) is not int or not window*1000 <= observed <= item.evidence_at_ms:
            return {}
        start = window-22*BAR
        candles = closed_htf_candles(data.get('4h') or data.get('4H'), observed, '4h')
        rows = []
        for b in candles:
            if b.time < start*1000:
                continue
            if type(b.time) is not int or b.time % 1000:
                return {}
            rows.append(dict(t=b.time//1000, o=b.open, h=b.high, l=b.low, c=b.close, v=b.volume))
        history = validate(rows, start, window)
        p = plan(history[:-1], window)
        return dict(window=window, limit=p.limit) if p else {}
    except (AttributeError, KeyError, TypeError, ValueError, ArithmeticError):
        return {}


def pool_line(item, now_ms):
    """Only show a level from this exact window. It is never a minute confirmation."""
    context = getattr(item, 'seyir', None)
    if not context:
        return ''
    try:
        if not eligible(item):
            return ''
        window, level = context['window'], context['limit']
        if (type(window) is not int or window % BAR or type(level) not in (int, float)
                or not isfinite(level) or level <= 0
                or not window*1000 <= item.evidence_at_ms <= now_ms < (window+BAR)*1000):
            return ''
        offset = item.entry_price/level-1
        if not isfinite(offset):
            return ''
        return (f'Seyir · 4 saatlik eşik {level:.8g} · SMC giriş farkı {offset:+.2%}'
                f' · {clock(window+BAR)} TSİ’ye kadar')
    except (AttributeError, KeyError, TypeError, ValueError, ArithmeticError, OSError):
        return ''


def observe_pool(pool, symbols, performance):
    """Inspect only existing, eligible plans. Release the pool lock before Gate I/O."""
    universe = set(symbols)
    ranked = pool.get_best_setups(limit=pool.max_validated, performance=performance, snapshot_only=True)
    selected = {}
    for item in ranked:
        if item.symbol in universe and eligible(item):
            selected.setdefault(ticker(item.symbol), item)
        if len(selected) == LIMIT:
            break
    if not selected:
        return 'SEYİR | HAVUZ\nBEKLE · Güncel SMC LONG planı yok.'

    def attach(name, line):
        item = selected[name]
        if not pool.is_current_opportunity(item):
            return f'{name} · BEKLE · Havuz planı değişti veya süresi doldu.'
        return f'{line}\nHavuz · SMC LONG · {item.entry_type} · /setup {name}'

    return observe([item.symbol for item in selected.values()], annotate=attach)
