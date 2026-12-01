from types import SimpleNamespace

import pytest

import model_funnel_audit as audit


def test_zero_trades_are_unmeasured_not_zero_winrate():
    row = audit.summarize([])
    assert row['trades'] == 0 and row['net_r'] == 0
    assert row['win_rate_pct'] is None and row['net_profit_factor'] is None


def test_audit_snapshot_is_causal_and_reports_all_models(tmp_path, monkeypatch):
    import json
    from core.candle import Candle
    from config import Config
    from timing import TF_PERIOD_MS

    start = 500 * 900_000
    end = start + 20 * 3_600_000
    histories = {tf: [Candle(time=t, open=100, high=101, low=99, close=100, volume=1)
                    for t in range(0, end + period, period)] for tf, period in TF_PERIOD_MS.items()}
    monkeypatch.setattr(audit.bk, '_load_cached_candles', lambda symbol, tf, *args: histories[tf])
    monkeypatch.setattr(audit.sb, '_disable_backtest_live_features', lambda: None)
    (tmp_path/'BTC-meta.json').write_text(json.dumps({'tick_size': '.1'}))
    (tmp_path/'BTC-funding.json').write_text(json.dumps([
        {'timestamp': start, 'value': .0001}, {'timestamp': end, 'value': .009}]))
    seen = []

    def analyze(snap, **kwargs):
        decision = snap['snapshot_timestamp_ms']
        assert all(bar.time + TF_PERIOD_MS[tf] <= decision
                   for tf in TF_PERIOD_MS for bar in snap[tf])
        assert all(t <= decision for t in snap['funding_rate_timestamps_ms'])
        assert kwargs['track_signal'] is False
        seen.append(decision)
        return {'strategy_lab': {'selected': None, 'diagnostics': {
            'strategies': [{'strategy_id': 'orderflow_momentum', 'status': 'MISSING_DATA',
                           'reason': 'missing book'}], 'killzone_models': []}}}

    monkeypatch.setattr(audit.sb, 'AtlasEngine', lambda: SimpleNamespace(analyze=analyze))
    monkeypatch.setattr(Config, 'KILLZONE_ENABLED', False)
    result = audit.audit('BTC/USDT:USDT', start, end, 3, tmp_path)
    assert len(seen) == 3 and Config.KILLZONE_ENABLED is False
    assert len(result['models']) == 13
    assert result['models']['orderflow_momentum']['counts']['MISSING_DATA'] == 3
    assert result['api_requests'] == 0
    assert result['summary']['trades'] == 0
