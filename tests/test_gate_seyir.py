import json
import time
from io import BytesIO
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from pusula import gate_replay as replay, gate_seyir as gate
from pusula.model import BAR, Bar
from pusula.seyir import IncompleteSeries, Minute, Plan, confirm
from pusula.seyir_risk import confirmed_event
from telegram_command_service import TelegramCommandService

WINDOW = 100*BAR


def mock_gate(monkeypatch, now=WINDOW+185, broken=None):
    calls = []
    monkeypatch.setattr(gate, 'time', SimpleNamespace(time=lambda: now))

    def get(url, timeout):
        parsed = urlsplit(url)
        assert parsed.scheme == 'https' and parsed.netloc == 'api.gateio.ws'
        assert parsed.path == '/api/v4/futures/usdt/candlesticks'
        q = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        step = {'1m': 60, '4h': BAR}[q['interval']]
        start, end = int(q['from']), int(q['to'])+1
        assert (start, end) == ((WINDOW-22*BAR, WINDOW) if step == BAR
                                else (WINDOW, now//60*60))
        calls.append(q['contract'])
        rows = [dict(t=t, o=100, h=101, l=99, c=100, v=1) for t in range(start, end, step)]
        if step == 60:
            for r in rows:
                r.update(o=89, h=90, l=88, c=89)
            rows[0]['l'] = 87
            if broken:
                broken(rows)
        return BytesIO(json.dumps(rows[::-1]).encode())

    monkeypatch.setattr(gate, 'urlopen', get)
    return calls


def service():
    return TelegramCommandService(SimpleNamespace(symbols=[
        s+'/USDT:USDT' for s in ('BTC', 'ETH', 'SOL', 'XRP', 'DOGE', 'ADA')]), 'test', '-100123')


def test_existing_bot_only_on_demand_and_bounded(monkeypatch):
    calls = mock_gate(monkeypatch)
    bot = service()
    assert bot._analysis_symbol_for_command('/seyir@atlas BTC') == 'SEYİR'
    for invalid in ('/seyir BTC ETH', '/seyir BTC/EUR', '/seyir XYZ', '/seyir ../'):
        assert 'BEKLE' in bot.execute_command(invalid)
    assert not calls
    response = bot.execute_command('/seyir@atlas btc_usdt')
    assert 'eşik 88' in response and 'teyit görüldü' in response and 'BEKLE' in response
    assert calls == ['BTC_USDT']*2
    calls.clear()
    response = bot.execute_command('/seyir')
    assert '5 kontrat' in response and 'ADA' not in response
    assert len(calls) == 10 and len(set(calls)) == 5


def test_existing_group_only():
    bot = service()
    def update(chat):
        bot._handle_update(dict(message=dict(chat=dict(id=chat), date=int(time.time()),
                                             text='/seyir BTC')))
    update(55)
    assert bot._command_queue.empty()
    update(-100123)
    assert bot._command_queue.get_nowait()[0] == '/seyir BTC'


@pytest.mark.parametrize('broken', [lambda rows: rows.pop(), lambda rows: rows.append(rows[-1]),
                                    lambda rows: rows[-1].update(h='nan'),
                                    lambda rows: rows[-1].update(v=0),
                                    lambda rows: rows[-1].update(t=WINDOW+180)])
def test_invalid_observations_fail_closed(monkeypatch, broken):
    mock_gate(monkeypatch, broken=broken)
    result = gate.observe(['BTC'])
    assert 'veri doğrulanamadı' in result and 'eşik' not in result


def test_expiry_and_partial_confirmation(monkeypatch):
    calls = mock_gate(monkeypatch, WINDOW+60)
    assert 'BEKLE' in gate.observe(['BTC']) and not calls
    mock_gate(monkeypatch, WINDOW+125)
    assert 'teyit yok' in gate.observe(['BTC'])
    mock_gate(monkeypatch)
    ticks = iter([WINDOW+185, WINDOW+301])
    monkeypatch.setattr(gate, 'time', SimpleNamespace(time=lambda: next(ticks)))
    assert 'süresi geçti' in gate.observe(['BTC'])


def test_gate_funding_preserves_hourly_events():
    assert replay.funding([('3602', '.001'), ('7200', '-.02')]) == {3600: .001, 7200: -.02}
    for rows in [[('3602', '.001'), ('3603', '.001')], [('3700', '0')], [('0', 'nan')]]:
        with pytest.raises(ValueError):
            replay.funding(rows)


def test_incomplete_history_does_not_create_entry_or_exit():
    shadow = dict(window=0, limit=100, stop=90, target=105)
    records = {t: Minute(t, 101, 102, 99, 101) for t in range(0, BAR, 60)}
    history = {0: Bar(0, 101, 102, 99, 101)}
    assert len(replay.prefix(records, 0, history)) == 240
    with pytest.raises(ValueError):
        replay.prefix(records, 0, {0: Bar(0, 101, 103, 99, 101)})
    del records[60]
    partial = replay.prefix(records, 0, history)
    assert len(partial) == 1 and confirm(Plan(0, 100, 90, 105), partial) is None
    records[60] = Minute(60, 101, 102, 99, 101)
    del records[300]
    with pytest.raises(IncompleteSeries):
        confirmed_event('BTC', shadow, replay.prefix(records, 0, history), {})
    records[240] = Minute(240, 101, 102, 89, 99)
    partial = replay.prefix(records, 0, {0: Bar(0, 101, 102, 89, 101)})
    assert confirmed_event('BTC', shadow, partial, {})[1]['reason'] == 'STOP'


def test_no_delayed_fill_beyond_archive():
    shadow = dict(window=0, limit=100, stop=90, target=105)
    bars = [Minute(t, 101, 102, 99, 101) for t in (0, 60)]
    bars.append(Minute(120, 101, 106, 99, 105))
    with pytest.raises(IncompleteSeries):
        confirmed_event('BTC', shadow, bars, {})


def test_gap_forces_insufficient_evidence_and_cooldown(monkeypatch, tmp_path):
    monkeypatch.setattr(replay, 'SYMBOLS', ('BTC',))
    monkeypatch.setattr(replay, 'history', lambda *_: {})
    monkeypatch.setattr(replay, 'load_rates', lambda *_: {})
    monkeypatch.setattr(replay, 'archive', lambda *_: [])
    rows = [dict(window=t, limit=100, stop=90, target=105)
            for t in (replay.START, replay.START+BAR)]
    monkeypatch.setattr(replay, 'replay', lambda *_: rows)
    result = replay.experiment(tmp_path)
    coverage = result['coverage']['BTC']
    assert len(coverage['gaps']) == len(coverage['blocked']) == 1
    assert not result['decisions'] and not any(c['passed'] for c in result['cases'].values())
