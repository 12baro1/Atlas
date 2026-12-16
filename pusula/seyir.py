"""Seyir. Delayed deep retracement experiment on USDT perpetuals."""
import argparse
import json
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from math import isfinite
from pathlib import Path

from .data import stamp, utc
from .futures import BEGIN, DAY, END, fetch, final_rate, parse
from .model import BAR, SYMBOLS, atr
from .replay import FEE, FRICTION

EXTRA = tuple('BNB TRX DOT ATOM ETC XLM UNI AAVE'.split())
LIFE = 6
SPLIT = utc('2025-01-01')


def market(cache, s):
    start = BEGIN if s in SYMBOLS else utc('2022-10-01')

    def collect(endpoint, days, interval):
        chunk = days*DAY
        return [row for a in range(start, END, chunk)
                for row in fetch(cache, s, endpoint, a, min(a+chunk, END), interval)]

    data = parse(s, collect('klines', 240, BAR), collect('fundingRate', 290, DAY),
                 start, END, BAR)
    data.rates[END] = final_rate(cache, s)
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


def outcome(s, p, data):
    """No touch fills, same-bar profits or beneficial price improvement."""
    if data.bars[p.window].l >= p.limit:
        return None
    fund = 0.
    for j in range(LIFE):
        t = p.window+j*BAR
        b = data.bars[t]
        for h in (t+7200, t+BAR):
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
        risk = p.limit-p.stop
        gross = (exit_price-p.limit)/risk
        cost = (p.limit+exit_price)*(FEE+FRICTION)/risk
        net = gross-cost-fund/risk
        low = b.l if reason == 'STOP' else exit_price
        extreme = (low-p.limit-fund-(p.limit+low)*(FEE+FRICTION))/risk
        return dict(symbol=s, **asdict(p), entry_bar=stamp(p.window), exit_end=t+BAR,
                    exit_bar_end=stamp(t+BAR), exit=exit_price, reason=reason,
                    gross=gross, cost=cost, funding=fund/risk, net=net, stress=net-cost,
                    extreme=extreme)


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


def experiment(cache):
    def evaluate(s):
        data = market(cache, s)
        if s in SYMBOLS:
            return dict(dev=replay(s, data, utc('2021-01-01'), SPLIT),
                        time=replay(s, data, SPLIT, END))
        return dict(extra=replay(s, data, utc('2023-01-01'), END))
    with ThreadPoolExecutor(max_workers=4) as pool:
        runs = list(pool.map(evaluate, SYMBOLS+EXTRA))
    result = {}
    for group in ('dev', 'time', 'extra'):
        rows = sorted([r for run in runs for r in run.get(group, [])],
                      key=lambda r: (r['window'], r['symbol']))
        summary = metrics(rows)
        result[group] = dict(summary=summary, passed=passed(summary), ledger=rows)
    return result
