"""Replay saved Atlas decisions over equal-coverage holding horizons, offline."""
import argparse
from bisect import bisect_left
from collections import Counter, defaultdict
import json
from pathlib import Path

import backtest as bk
import strategy_backtest as sb
from model_funnel_audit import summarize


def compare(audits, cache_dir, hours=(8, 24, 72)):
    if not hours or any(not isinstance(h, int) or h <= 0 for h in hours):
        raise ValueError('Holding hours must be positive integers')
    bk.CACHE_DIR = str(cache_dir)
    groups = defaultdict(dict)
    for audit in audits:
        for row in audit['decisions']:
            if row['selected']:
                # Repeated source files must not create duplicate decisions.
                known = groups[audit['symbol']].get(row['decision'])
                if known and known['selected'] != row['selected']:
                    raise ValueError('Conflicting plans at the same symbol/decision')
                groups[audit['symbol']][row['decision']] = row
    histories, funding = {}, {}
    for symbol, rows in groups.items():
        end = max(rows) + (max(hours)+2)*3_600_000
        histories[symbol] = {tf: bk._load_cached_candles(symbol, tf, 0, end) or [] for tf in ('5m', '15m')}
        funding[symbol] = json.loads((Path(cache_dir)/f"{symbol.split('/')[0]}-funding.json").read_text())
    result = {}
    for horizon in hours:
        trades, skipped, counts = [], Counter(), Counter()
        for symbol, rows in groups.items():
            history, busy_until = histories[symbol], -1
            micro, primary = history['5m'], history['15m']
            for decision, row in sorted(rows.items()):
                first = bisect_left(micro, decision, key=lambda b: b.time)
                expected = (max(hours)+2)*12
                window = micro[first:first+expected]
                if (len(window) != expected or window[0].time != decision
                        or any(b.time-a.time != 300_000 for a, b in zip(window, window[1:]))):
                    skipped['COMMON_WINDOW_DATA_GAP'] += 1
                    continue
                index = bisect_left(primary, decision-900_000, key=lambda b: b.time)
                if index == len(primary) or primary[index].time != decision-900_000:
                    skipped['MISSING_DECISION_CANDLE'] += 1
                    continue
                counts['selected_with_common_coverage'] += 1
                if decision < busy_until:
                    skipped['SYMBOL_BUSY'] += 1
                    continue
                detail = {}
                plan = row['selected']
                trade = sb._replay_selected(plan, history, index, max_bars=horizon*4, limit_expiry_bars=8,
                    execution_diagnostics=detail, funding_events=funding[symbol], spread_rate=.0002, slippage_rate=.0003)
                if trade:
                    busy_until = trade['closed_at_ms']
                    trades.append(dict(trade, model=plan.get('model_id') or plan['strategy_id'], symbol=symbol))
                else:
                    skipped[detail.get('reason', 'NO_RESOLVED_FILL')] += 1
        result[str(horizon)] = dict(summary=summarize(trades), exits=dict(Counter(t['exit_reason'] for t in trades)),
                                    skipped=dict(skipped), counts=dict(counts))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--audits', nargs='+', required=True)
    parser.add_argument('--cache-dir', required=True)
    parser.add_argument('--hours', type=int, nargs='+', default=[8, 24, 72])
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    if any(h <= 0 for h in args.hours):
        parser.error('--hours must be positive')
    audits = [json.loads(Path(path).read_text()) for path in args.audits]
    result = compare(audits, args.cache_dir, args.hours)
    Path(args.output).write_text(json.dumps(result, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
