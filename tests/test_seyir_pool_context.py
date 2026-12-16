"""Gate observation metadata follows the SMC winner without becoming a decision."""
import threading
import time
from unittest.mock import MagicMock

import pytest

import atlas_runtime
import opportunity_pool
from config import Config
from core.candle import Candle
from opportunity_pool import OpportunityPool, SetupCandidate
from pusula import gate_seyir
from pusula.model import BAR
from pusula.pool_context import pool_line, scan_context
from scan_queue import ScanQueue
from scan_service import ScanService, _validate_cycle_result
from strategy_lab import SMCModelSuite
from telegram_command_service import TelegramCommandService
from tests.test_gate_seyir import WINDOW, mock_gate
from tests.test_runtime_pool_integration import make_runtime
from tests.test_smc_command_lifecycle import BTC, ETH
from tests.test_smc_live_family import native_example

NOW = (WINDOW+185)*1000


@pytest.fixture
def pool(monkeypatch, tmp_path):
    monkeypatch.setattr(time, 'time', lambda: NOW/1000)
    monkeypatch.setattr(Config, 'KILLZONE_ENABLED', False)
    instance = OpportunityPool(tmp_path/'pool', auto_persist=False, live_smc_only=True)
    monkeypatch.setattr(opportunity_pool, '_pool_instance', instance)
    yield instance
    instance.stop()


def report():
    data, smc = native_example()
    data['tick_size'] = .1
    return SMCModelSuite().analyze(data, smc_result=smc)


def market(symbol=BTC):
    history = [Candle(t*1000, 100, 101, 99, 100, 1)
               for t in range(WINDOW-22*BAR, WINDOW, BAR)]
    return {'symbol': symbol, 'snapshot_timestamp_ms': NOW, '4h': history,
            '15m': [Candle((WINDOW-900)*1000, 100, 101, 99, 100, 1)]}


def candidate(symbol=BTC):
    return make_runtime()._setup_to_candidate(report()['selected'], symbol, market_data=market(symbol))


def service(symbols=(BTC,)):
    runtime = MagicMock()
    runtime.symbols = symbols
    runtime.normalize_symbol.side_effect = lambda name: name+'/USDT:USDT'
    return TelegramCommandService(runtime, 'offline', '11')


@pytest.mark.parametrize('four', [False, True])
def test_scan_queue_pool_restart_and_explicit_follow(pool, tmp_path, monkeypatch, four):
    monkeypatch.setattr(Config, 'SMC_FOUR_TARGETS', four)
    calls = mock_gate(monkeypatch)
    lab = report()
    runtime = make_runtime()
    runtime._journal_lock = threading.Lock()
    runtime._scanner_stats = {}
    runtime._latest_analysis_by_symbol = {}
    runtime._latest_analysis_at = {}
    runtime.engine = MagicMock()
    runtime.engine.analyze.return_value = dict(symbol=BTC, strategy_lab=lab)
    for name in ('_inc', '_log', '_set_status', '_accumulate_strategy_telemetry',
                 '_register_result', '_prune_latest_analyses'):
        monkeypatch.setattr(runtime, name, MagicMock())
    monkeypatch.setattr(runtime, '_get_analysis_lock', lambda _: threading.Lock())
    monkeypatch.setattr(runtime, 'symbol_exists', lambda _: True)
    monkeypatch.setattr(atlas_runtime, 'get_market_data', lambda *a, **kw: market())
    for name in ('get_correlation_universe', 'get_smt_universe'):
        monkeypatch.setattr(atlas_runtime, name, lambda **kw: {})
    result = runtime.analyze_for_cycle(BTC)
    assert result['ok'], result.get('error')
    row = result['cycle_result']
    _validate_cycle_result(BTC, row)
    baseline = runtime._setup_to_candidate(lab['selected'], BTC, regime=lab['regime']).to_dict()
    assert row['setup']['seyir'] == {'window': WINDOW, 'limit': 88}
    assert {k: v for k, v in row['setup'].items() if k != 'seyir'} == baseline
    queue = ScanQueue(tmp_path/'queue')
    try:
        queue.rebuild([BTC])
        generation = queue.current_generation()
        queue.complete(BTC, True, claim=queue.claim_next(), result=row)
        ScanService(runtime, queue, MagicMock(), continuous=True)._publish_scan_batches(
            pool, generation, complete=True)
    finally:
        queue.close()

    reloaded = OpportunityPool(pool.base_path, auto_persist=False, live_smc_only=True)
    try:
        monkeypatch.setattr(opportunity_pool, '_pool_instance', reloaded)
        chosen, = reloaded.get_best_setups()
        assert chosen.setup_id == baseline['setup_id'] and chosen.seyir == row['setup']['seyir']
        bot = service()
        for command in ('/havuz', '/setup BTC'):
            text = bot.execute_command(command)
            assert 'Seyir · 4 saatlik eşik 88' in text and ('TP4' in text) == four
        assert not reloaded.tracking.tracked('11') and not calls
        text = bot.execute_command('/seyir havuz')
        assert 'teyit görüldü' in text and '/setup BTC' in text
        assert not reloaded.tracking.tracked('11') and len(calls) == 2
        for command in ('/eniyi5', '/eniyi10'):
            assert 'Seyir · 4 saatlik eşik 88' in bot.execute_command(command)
        tracked, = reloaded.tracking.tracked('11')
        assert tracked[2] == 'WAITING'
        for key in ('stop_loss', 'tp1', 'tp2', 'tp3', 'tp4'):
            assert tracked[3].get(key) == baseline.get(key)
        assert tracked[3]['entry'] == baseline['entry_price']
        assert len(calls) == 2
        bot.runtime.analyze_symbol.assert_not_called()
        bot.runtime.start_scan.assert_not_called()
    finally:
        reloaded.stop()


def test_closed_aligned_bars_only_and_optional_context(pool):
    item = candidate()
    data = market()
    data['4h'][-1].high = 500  # waiting candle is not an ATR input
    data['4h'].append(Candle(WINDOW*1000, 100, 500, 1, 105, 5))
    assert scan_context(item, data) == item.seyir == dict(window=WINDOW, limit=88)
    for bad in (dict(symbol=ETH), {'4h': data['4h'][1:]}, {'4h': data['4h']*2},
                dict(snapshot_timestamp_ms=NOW+1), dict(snapshot_timestamp_ms=WINDOW*1000-1)):
        assert not scan_context(item, {**data, **bad})
    data['4h'][0].volume = float('nan')
    assert not scan_context(item, data)
    assert not pool_line(item, (WINDOW+BAR)*1000)
    assert not pool_line(item, NOW-1)
    raw = item.to_dict()
    for malformed in (None, 'wrong', {'window': WINDOW, 'limit': float('inf')}):
        restored = SetupCandidate.from_dict(dict(raw, seyir=malformed))
        assert restored and not pool_line(restored, NOW)
    item.direction = 'SHORT'
    assert not scan_context(item, market()) and not pool_line(item, NOW)
    item.direction, item.strategy_id = 'LONG', 'seyir'
    assert not scan_context(item, market())
    pool.replace_selected(item)
    assert not pool.get_best_setups()


def test_same_setup_revalidated_without_context_clears_only_its_note(pool):
    item = candidate()
    pool.replace_selected(item)
    assert 'Seyir' in service().handle_pool()
    newer = candidate()
    newer.seyir = {}
    pool.replace_selected(newer)
    chosen, = pool.get_best_setups()
    assert chosen.setup_id == item.setup_id and not chosen.seyir
    assert 'Seyir' not in service().handle_pool()


def test_observe_pool_rechecks_after_io_and_never_falls_back(pool, monkeypatch):
    bot = service()
    calls = mock_gate(monkeypatch)
    pool.replace_selected(candidate(ETH))
    assert 'LONG planı yok' in bot.execute_command('/seyir havuz') and not calls
    item = candidate()
    pool.replace_selected(item)
    def update(*args):
        # Same object is refreshed in place while the network call is running.
        updated = candidate()
        updated.requires_revalidation = True
        pool.replace_selected(updated)
        return 'should not be shown'
    monkeypatch.setattr(gate_seyir, 'snapshot', update)
    text = bot.execute_command('/seyir havuz')
    assert 'değişti' in text and 'should not be shown' not in text
    assert not pool.tracking.tracked('11')


def test_pool_query_uses_existing_ranking_and_five_symbol_bound(pool, monkeypatch):
    symbols = [f'S{i}/USDT:USDT' for i in range(7)]
    for i, symbol in enumerate(symbols):
        item = candidate(symbol)
        item.confidence = 50+i
        pool.replace_selected(item)
    calls = mock_gate(monkeypatch)
    bot = service(symbols)
    expected = [c.symbol.split('/')[0] for c in pool.get_best_setups(limit=5)]
    monkeypatch.setattr(pool, 'cleanup_expired', lambda: pytest.fail('read-only query'))
    result = bot.execute_command('/seyir HAVUZ')
    assert [line.split()[-1] for line in result.splitlines() if '/setup ' in line] == expected
    assert len(calls) == 10 and not pool.tracking.tracked('11')


def test_market_requires_existing_entry_check_and_expired_market_is_hidden(pool, monkeypatch):
    from market_plan_safety import MAX_MARKET_SIGNAL_AGE_MS
    item = candidate()
    item.entry_type = item.setup_type = 'MARKET'
    pool.replace_selected(item)
    bot = service()
    calls = mock_gate(monkeypatch)
    assert '/setup BTC' in bot.execute_command('/seyir havuz')
    bot.runtime.verify_market_opportunity.assert_not_called()
    bot.runtime.verify_market_opportunity.return_value = False
    denied = bot.execute_command('/setup BTC')
    assert 'ATLA' in denied and 'Seyir' not in denied
    bot.runtime.verify_market_opportunity.assert_called_once()
    monkeypatch.setattr(time, 'time', lambda: (NOW+MAX_MARKET_SIGNAL_AGE_MS+1)/1000)
    assert 'LONG planı yok' in bot.execute_command('/seyir havuz')
    assert len(calls) == 2 and not pool.tracking.tracked('11')


def test_gate_timeout_does_not_change_pool_or_follow(pool, monkeypatch):
    pool.replace_selected(candidate())
    before = pool.get_best_setups()[0].to_dict()
    bot = service()
    monkeypatch.setattr(gate_seyir, 'urlopen', MagicMock(side_effect=TimeoutError))
    assert 'veri doğrulanamadı' in bot.execute_command('/seyir havuz')
    assert pool.get_best_setups()[0].to_dict() == before
    assert not pool.tracking.tracked('11')
    assert 'takip' in bot.execute_command('/ekle BTC').lower()
    assert 'BTC' in bot.execute_command('/islemler')
    assert len(pool.tracking.tracked('11')) == 1
