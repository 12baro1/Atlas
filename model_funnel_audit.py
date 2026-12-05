"""Offline per-strategy/model audit using Atlas's actual selector and fill replay.

Cache format is backtest.py's Gate OHLCV cache plus TICKER-meta.json
(tick_size) and TICKER-funding.json (timestamp/value events). Never fetches data,
changes live learning state, fabricates flow evidence or submits orders.
"""
import argparse
from bisect import bisect_right
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import time

import backtest as bk
import strategy_backtest as sb
from config import Config
from data_engine import TIMEFRAMES
from motor_ablation import _sample_indices
from strategy_catalog import SMC_MODEL_LABELS
from strategies.smc.killzone_models import MODEL_NAMES
from timing import TF_PERIOD_MS


def timestamp(text):
    return int(datetime.fromisoformat(text).replace(tzinfo=timezone.utc).timestamp() * 1000)


def summarize(trades):
    result = sb._summarize(sorted(trades, key=lambda row: row['closed_at_ms']))
    # Absence of trades does not mean a measured 0% win rate/profit factor.
    if not trades:
        for key in ('win_rate_pct', 'net_expectancy_r', 'net_profit_factor'):
            result[key] = None
    elif not any(row['net_r'] < 0 for row in trades):
        result['net_profit_factor'] = None
    return result


def audit(symbol, start, end, samples, cache_dir, *, killzone=True):
    root = Path(cache_dir)
    ticker = symbol.split('/')[0]
    bk.CACHE_DIR = str(root)
    history = {tf: bk._load_cached_candles(symbol, tf, 0, end) or [] for tf in TF_PERIOD_MS}
    if any(not history[tf] for tf in ('5m', '15m', '1h', '4h')):
        raise ValueError('Real 5m, 15m, 1h and 4h cache required')
    for tf, bars in history.items():
        if any(b.time <= a.time for a, b in zip(bars, bars[1:])):
            raise ValueError(f'Unsorted/duplicate {tf} cache')
    times = {tf: [bar.time + TF_PERIOD_MS[tf] for bar in bars] for tf, bars in history.items()}
    rates = json.loads((root / f'{ticker}-funding.json').read_text())
    tick = json.loads((root / f'{ticker}-meta.json').read_text())['tick_size']
    first = max(299, bisect_right(times['15m'], start))
    last = bisect_right(times['15m'], end - 10 * 3_600_000) - 1
    indices = _sample_indices(last, samples, warmup=first)
    if not indices:
        raise ValueError('Insufficient decision/future coverage')
    sb._disable_backtest_live_features()
    previous_flag = Config.KILLZONE_ENABLED
    Config.KILLZONE_ENABLED = killzone
    engine = sb.AtlasEngine()
    counts = {name: Counter() for name in sorted(set(SMC_MODEL_LABELS) | set(MODEL_NAMES))}
    reasons = {name: Counter() for name in counts}
    trades, decisions = [], []
    unresolved = Counter()
    busy_until = -1
    started = time.monotonic()
    try:
        for number, index in enumerate(indices, 1):
            decision = times['15m'][index]
            snap = {}
            for tf, closes in times.items():
                pos = bisect_right(closes, decision)
                cap = 96 if tf == '5m' else TIMEFRAMES[tf]
                snap[tf] = history[tf][max(0, pos-cap):pos]
            known_rates = [row for row in rates if row['timestamp'] <= decision][-100:]
            snap.update(symbol=symbol, snapshot_timestamp_ms=decision,
                        current_price=snap['15m'][-1].close,
                        current_price_timestamp_ms=decision,
                        current_price_source='BACKTEST_DECISION_15M_CLOSE', tick_size=tick,
                        maker_fee_rate=.0002, taker_fee_rate=.0005,
                        funding_rate=[row['value'] for row in known_rates],
                        funding_rate_timestamps_ms=[row['timestamp'] for row in known_rates],
                        open_interest=[], orderbook=None, recent_trades=None)
            report = engine.analyze(snap, track_signal=False)['strategy_lab']
            diag = report['diagnostics']
            for row in diag.get('native_strategies', diag['strategies']):
                name, status = row.get('model_id') or row['strategy_id'], row['status']
                counts[name]['analyses'] += 1
                counts[name][status] += 1
                reasons[name].update(row.get('rejection_reasons') or ([row['reason']] if row.get('reason') else []))
            for row in diag.get('killzone_evaluations', []):
                name = row['model_id']
                counts[name]['analyses'] += 1
                counts[name]['in_window'] += row['in_window']
                counts[name]['opportunities'] += row['opportunities']
                if row['reason']:
                    reasons[name][row['reason']] += 1
            for row in diag['killzone_models']:
                name = row['model_id']
                counts[name][row['status']] += 1
                counts[name]['raw'] += bool(row.get('raw'))
                counts[name]['verified'] += bool(row.get('verified'))
                if row.get('reason'):
                    reasons[name][row['reason'].split(' (net RR=', 1)[0]] += 1
            plan = report.get('selected')
            decisions.append(dict(index=index, decision=decision, diagnostics=diag, selected=plan))
            if plan:
                name = plan.get('model_id') or plan['strategy_id']
                counts[name]['selected'] += 1
                if decision < busy_until:
                    unresolved['SYMBOL_BUSY'] += 1
                else:
                    detail = {}
                    outcome = sb._replay_selected(plan, history, index, max_bars=32, limit_expiry_bars=8,
                        execution_diagnostics=detail, funding_events=rates, spread_rate=.0002, slippage_rate=.0003)
                    if outcome:
                        busy_until = outcome['closed_at_ms']
                        trades.append(dict(outcome, model=name, symbol=symbol, decision_ms=decision))
                    else:
                        reason = detail.get('reason', 'NO_RESOLVED_FILL')
                        unresolved[reason] += 1
                        counts[name]['unresolved_execution'] += 1
            if number % 21 == 0:
                print(symbol, number, '/', len(indices), 'trades', len(trades), flush=True)
    finally:
        Config.KILLZONE_ENABLED = previous_flag
    return dict(symbol=symbol, start_ms=start, end_ms=end, samples=len(indices), killzone=killzone,
                elapsed_seconds=round(time.monotonic()-started, 3), api_requests=0,
                coverage='Cached OHLCV and funding; order book/trades unavailable, not simulated.',
                summary=summarize(trades), unresolved=dict(unresolved),
                models={name: dict(counts=counts[name], reasons=reasons[name],
                        performance=summarize([row for row in trades if row['model']==name])) for name in counts},
                trades=trades, decisions=decisions)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--symbol', required=True)
    parser.add_argument('--start', required=True)
    parser.add_argument('--end', required=True)
    parser.add_argument('--samples', type=int, default=84)
    parser.add_argument('--cache-dir', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--no-killzone', action='store_true')
    args = parser.parse_args()
    if args.samples < 1 or timestamp(args.start) >= timestamp(args.end):
        parser.error('Positive samples and start < end required')
    result = audit(args.symbol, timestamp(args.start), timestamp(args.end), args.samples,
                   args.cache_dir, killzone=not args.no_killzone)
    Path(args.output).write_text(json.dumps(result, indent=2, default=str, allow_nan=False))
    print(result['summary'], flush=True)


if __name__ == '__main__':
    main()
