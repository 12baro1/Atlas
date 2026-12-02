import json

from core.candle import Candle
import replay_horizon_audit as module


def inputs(tmp_path, monkeypatch):
    histories = {tf: [Candle(time=t, open=100, high=101, low=99, close=100, volume=1)
                      for t in range(0, 20_000_000, step)]
                 for tf, step in [('5m', 300_000), ('15m', 900_000)]}
    monkeypatch.setattr(module.bk, '_load_cached_candles', lambda symbol, tf, *args: histories[tf])
    (tmp_path/'BTC-funding.json').write_text(json.dumps([]))
    calls = []

    def replay(plan, history, index, **kwargs):
        calls.append((index, kwargs['max_bars']))
        return dict(net_r=1, cost_r=0, closed_at_ms=3_600_000, exit_reason='TP3')

    monkeypatch.setattr(module.sb, '_replay_selected', replay)
    plan = {'strategy_id': 'smc', 'entry': 100}
    audits = [{'symbol': 'BTC/USDT:USDT', 'decisions': [dict(decision=stamp, index=999, selected=plan)]}
              for stamp in [1_800_000, 900_000]]
    return histories, calls, audits


def test_horizons_deduplicate_and_keep_symbol_busy_across_input_files(tmp_path, monkeypatch):
    _, calls, audits = inputs(tmp_path, monkeypatch)
    result = module.compare([*audits, audits[1]], tmp_path, (1, 2))
    assert calls == [(0, 4), (0, 8)]  # chronological order, real index, no duplicate fills
    for row in result.values():
        assert row['summary']['trades'] == 1
        assert row['counts']['selected_with_common_coverage'] == 2
        assert row['skipped']['SYMBOL_BUSY'] == 1


def test_horizons_exclude_a_missing_bar_from_every_scenario(tmp_path, monkeypatch):
    histories, calls, audits = inputs(tmp_path, monkeypatch)
    histories['5m'] = [b for b in histories['5m'] if b.time != 1_200_000]
    result = module.compare([audits[1]], tmp_path, (1, 2))
    assert not calls
    for row in result.values():
        assert row['summary']['trades'] == 0
        assert row['summary']['win_rate_pct'] is None
        assert row['skipped']['COMMON_WINDOW_DATA_GAP'] == 1
