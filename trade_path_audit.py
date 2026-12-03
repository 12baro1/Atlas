"""Offline outcome diagnosis. Post-exit prices are never signal evidence."""
import argparse
from bisect import bisect_left
from collections import Counter
import json
from pathlib import Path

import backtest as bk
from model_funnel_audit import summarize


def diagnose(audits, cache_dir, *, post_exit_hours=24):
    if type(post_exit_hours) is not int or post_exit_hours <= 0:
        raise ValueError('Positive integer post-exit hours required')
    records, seen = [], set()
    previous_cache = bk.CACHE_DIR
    bk.CACHE_DIR = str(cache_dir)
    try:
        for audit in audits:
            symbol = audit['symbol']
            plans = {row['decision']: row['selected'] for row in audit['decisions'] if row['selected']}
            bars = bk._load_cached_candles(symbol, '5m', 0, audit['end_ms'] + post_exit_hours*3_600_000) or []
            if any(b.time <= a.time for a, b in zip(bars, bars[1:])):
                raise ValueError('Unsorted or duplicate 5m history')
            for trade in audit['trades']:
                key = (symbol, trade['decision_ms'])
                if key in seen:
                    raise ValueError('Duplicate trade decision')
                seen.add(key)
                plan = plans[trade['decision_ms']]
                entry, stop = trade['entry'], trade['stop_loss']
                risk = abs(entry-stop)
                if risk <= 0:
                    raise ValueError('Invalid trade risk')
                sign = 1 if plan['direction'] == 'LONG' else -1
                row = dict(trade, risk_pct=100*risk/entry,
                           post_exit_tp1=None, post_exit_observation='NOT_A_STOP')
                if trade['exit_reason'] in {'STOP', 'TRAILING_STOP'}:
                    # Exit timestamp is the exit candle CLOSE. Exclude that
                    # candle: its OHLC cannot prove what happened after exit.
                    first = bisect_left(bars, trade['closed_at_ms'], key=lambda b: b.time)
                    count = post_exit_hours*12
                    window = bars[first:first+count]
                    complete = (len(window) == count and window[0].time == trade['closed_at_ms']
                                and all(b.time-a.time == 300_000 for a, b in zip(window, window[1:])))
                    row['post_exit_observation'] = 'COMPLETE' if complete else 'MISSING_OR_GAPPED'
                    if complete:
                        row['post_exit_tp1'] = any(sign*((b.high if sign > 0 else b.low)-plan['tp1']) >= 0
                                                  for b in window)
                records.append(row)
    finally:
        bk.CACHE_DIR = previous_cache
    stopped = [row for row in records if row['exit_reason'] in {'STOP', 'TRAILING_STOP'}]
    measured = [row for row in stopped if row['post_exit_tp1'] is not None]
    return dict(scope='POST_EXIT_DIAGNOSTIC_NOT_A_COUNTERFACTUAL_PROFIT_OR_SIGNAL',
                post_exit_hours=post_exit_hours, summary=summarize(records),
                exits=dict(Counter(row['exit_reason'] for row in records)),
                stopped=len(stopped), stops_with_complete_followup=len(measured),
                stopped_then_tp1=sum(row['post_exit_tp1'] for row in measured),
                by_model={model:summarize([r for r in records if r['model']==model])
                          for model in sorted({r['model'] for r in records})}, trades=records)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--audits', nargs='+', required=True)
    parser.add_argument('--cache-dir', required=True)
    parser.add_argument('--post-exit-hours', type=int, default=24)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    result = diagnose([json.loads(Path(p).read_text()) for p in args.audits], args.cache_dir,
                      post_exit_hours=args.post_exit_hours)
    Path(args.output).write_text(json.dumps(result, indent=2, allow_nan=False)+'\n')


if __name__ == '__main__':
    main()
