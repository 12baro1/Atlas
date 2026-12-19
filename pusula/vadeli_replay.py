"""Repeat the frozen recovery test from the public Gate futures archive."""
import argparse
import json
from pathlib import Path

from .data import stamp, utc
from .model import SYMBOLS
from .seyir import metrics, passed
from .vadeli import run
from .vadeli_data import EXTRA, HOUR, bounds, history

START, SPLIT, END = map(utc, ("2022-01-01","2025-01-01","2026-12-01"))


def evaluate(bars, rates, start, end):
    if start >= end or start != bounds(start)[0] or end != bounds(end)[0]:
        raise ValueError("Tam UTC ayları gerekli")
    rows, gaps, skipped, missing = [], 0, 0, []
    t = start
    while t < end:
        nxt = bounds(t)[1]
        result = run(bars,t,nxt,rates)
        gaps += result["gaps"]
        skipped += result["skipped"]
        if result["state"] == "UNPRICED":
            p = result["plan"]
            missing.append([p.symbol,stamp(p.decision)])
        rows.extend(result["trades"])
        t = nxt
    aggregate = metrics(rows)
    absent = {s:sum(t not in candles for t in range(start,end,HOUR)) for s,candles in bars.items()}
    return dict(start=stamp(start),end_exclusive=stamp(end),symbols=list(bars),
                skipped_band=skipped,missing_hours=absent,blocked_decisions=gaps,
                unpriced=missing,metrics=aggregate,passed=not missing and not any(absent.values()) and passed(aggregate),
                trades=rows)


def backtest(cache):
    bars,rates = history(cache,SYMBOLS,START,END)
    train = evaluate(bars,rates,START,SPLIT)
    later = evaluate(bars,rates,SPLIT,END)
    peers,carry = history(cache,EXTRA,utc("2024-12-01"),END)
    extra = evaluate(peers,carry,SPLIT,END)
    return dict(train=train,later=later,extra=extra,controls_passed=later["passed"] and extra["passed"])


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--cache",type=Path,default=Path.home()/".cache"/"pusula"/"vadeli")
    p.add_argument("--export",type=Path)
    args = p.parse_args()
    report = backtest(args.cache)
    for label, key in (("Geliştirme","train"),("Ayrı dönem","later"),("Ek kontratlar","extra")):
        r = report[key]
        print(label,json.dumps({k:v for k,v in r.items() if k!="trades"},ensure_ascii=False,allow_nan=False))
    if args.export:
        args.export.write_text(json.dumps(report,ensure_ascii=False,allow_nan=False,indent=2),encoding="utf-8")


if __name__=="__main__":
    main()
