"""Deterministic controls for both long-only futures simulations."""
from dataclasses import replace
from io import BytesIO
from urllib.parse import parse_qs, urlsplit

import pytest

from pusula import futures, seyir as s
from pusula.futures import BAR, DAY, Bar, Market

P = s.Plan(0, 100, 90, 105)


def market():
    bars = {t: Bar(t, 101, 102, 99, 101) for t in range(0, DAY, BAR)}
    return Market(bars, {28800: 0., 57600: 0., DAY: 0.})


def minutes():
    bars = [s.Minute(t, 101, 102, 100, 101) for t in range(0, DAY, 60)]
    bars[0] = replace(bars[0], l=99)
    return bars


def test_reference_has_one_full_closed_bar_of_delay():
    bars = [Bar(t, 100, 101, 99, 100) for t in range(-22*BAR, -BAR, BAR)]
    assert s.plan(bars, 0) == s.Plan(0, 88, 76, 94)
    with pytest.raises(ValueError):
        s.plan(bars[1:]+[Bar(-BAR, 100, 200, 1, 50)], 0)
    assert s.plan([replace(b, h=110) for b in bars], 0) is None


def test_touch_rejected_and_entry_bar_cannot_take_profit():
    d = market()
    d.bars[0] = Bar(0, 101, 110, 100, 101)
    assert s.outcome('X', P, d) is None
    d.bars[0] = replace(d.bars[0], l=99)
    r = s.outcome('X', P, d)
    assert r['reason'] == 'TIME' and r['exit_end'] == DAY


def test_simultaneous_cross_stop_gap_and_cost_accounting():
    d = market()
    d.bars[BAR] = Bar(BAR, 87, 106, 85, 100)
    d.rates.update({3600: -.01, 7200: .001, 28800: .002})
    r = s.outcome('X', P, d)
    assert r['reason'] == 'STOP' and r['exit'] == 87
    assert r['funding'] == pytest.approx((101*.001+100*.002)/10)
    assert r['net'] == pytest.approx(-1.3-187*.00105/10-r['funding'])
    assert r['stress'] == pytest.approx(r['net']-r['cost'])
    assert r['extreme'] < r['net']


def test_missing_funding_fails_closed():
    d = market()
    del d.rates[28800]
    with pytest.raises(KeyError):
        s.outcome('X', P, d)


def test_confirmation_waits_and_uses_first_open_only():
    b = minutes()
    b[2] = replace(b[2], o=100.5)
    assert s.confirm(P, b) == 2
    b[2] = replace(b[2], o=101.01)
    assert s.confirm(P, b) is None
    b[2] = replace(b[2], o=100.5, traded=False)
    assert s.confirm(P, b) is None


@pytest.mark.parametrize('change', [dict(h=105), dict(l=90)])
def test_skip_if_target_or_stop_during_confirmation_delay(change):
    b = minutes()
    b[1] = replace(b[1], **change)
    assert s.confirm(P, b) is None


def test_stop_wins_in_same_minute_and_risk_is_reset():
    b = minutes()
    b[2] = replace(b[2], h=110, l=89)
    r = s.confirmed('X', P, b, {})
    assert r['entry'] == 101 and r['exit_end'] == 180
    assert r['reason'] == 'STOP' and r['gross'] == -1
    assert r['cost'] == pytest.approx(191*.00105/11)


def test_confirmation_may_not_see_the_next_window():
    b = minutes()
    b[0] = replace(b[0], l=100)
    b[238] = replace(b[238], l=99)
    assert s.confirm(P, b) is None


def test_valid_flat_no_trade_minute_is_not_a_fill():
    raw = [[t*1000, 100, 101, 99, 100, 1, (t+60)*1000-1] for t in range(0, DAY, 60)]
    raw[1][2:6] = [100, 100, 100, 0]
    first = Bar(0, 100, 101, 99, 100)
    assert not s.minute_bars(raw, first)[1].traded
    with pytest.raises(ValueError):
        s.minute_bars(raw, replace(first, h=102))
    with pytest.raises(ValueError):
        s.minute_bars(raw[:-1], first)
    raw[1][3] = 99
    with pytest.raises(ValueError):
        s.minute_bars(raw, first)


def test_time_exit_minute_funding_and_no_double_count():
    r = s.confirmed('X', P, minutes(), {0: .1, 28800: .01, 57600: -.01, DAY: .005})
    assert r['reason'] == 'TIME' and r['exit_end'] == DAY
    assert r['funding'] == pytest.approx(.015*101/11)


def test_same_exit_bucket_net_and_entry_day_concentration():
    rows = [dict(entry_bar='2025-01-01 00:00', net=n, stress=n-.1, extreme=n, exit_end=BAR)
            for n in (1., -2., 2.)]
    m = s.metrics(rows)
    assert m['dd'] == 0 and m['days'] == 1 and m['wins'] == 2
    assert m['without_best'] == -1 and m['without_top_days'] == 0
    assert not s.passed(m) and not s.passed(s.metrics([]))


def test_truncated_funding_page_requeried_in_disjoint_chunks(tmp_path, monkeypatch):
    calls = []
    def read(url, timeout):
        q = parse_qs(urlsplit(url).query)
        calls.append((int(q['startTime'][0]), int(q['endTime'][0])))
        return BytesIO(b'[1'+b',1'*999+b']' if len(calls)==1 else b'[2]')
    monkeypatch.setattr(futures, 'urlopen', read)
    assert futures.fetch(tmp_path, 'BTC', 'fundingRate', 0, 2*DAY, DAY) == [2, 2]
    assert calls[1:] == [(0, DAY*1000-1), (DAY*1000, 2*DAY*1000-1)]


def test_forward_waits_without_fetching_or_modifying_export(monkeypatch, tmp_path, capsys):
    import sys
    path = tmp_path/'r.json'
    path.write_text('keep')
    monkeypatch.setattr(sys, 'argv', ['seyir', '--forward', '--export', str(path)])
    monkeypatch.setattr(s.time, 'time', lambda: s.FORWARD+DAY+299)
    monkeypatch.setattr(s, 'experiment', lambda *a: pytest.fail('not a mature window'))
    assert s.main() == 0
    assert 'BEKLE' in capsys.readouterr().out
    assert path.read_text() == 'keep'


def test_forward_has_distinct_window_and_rejects_tuning_universe(monkeypatch):
    assert len(set(s.SYMBOLS+s.EXTRA+s.FRESH+s.COMPLETE)) == 50
    assert set(s.REPLICA)-set(s.COMPLETE) == {'FET', 'STX'}
    end = s.FORWARD+DAY
    seen = []
    def fake_market(cache, symbol, forward_end):
        assert forward_end == end
        seen.append(symbol)
        return None
    def fake_replay(sym, data, start, stop):
        assert (start, stop) == (s.FORWARD, end)
        return []
    monkeypatch.setattr(s, 'market', fake_market)
    monkeypatch.setattr(s, 'replay', fake_replay)
    out = s.experiment(None, forward_end=end)
    assert len(seen) == 50 and set(out) == {'forward', 'forward_confirmed'}
    assert out['forward']['summary']['win'] is None


def test_passing_requires_all_gates_and_two_calendar_years():
    valid = dict(n=60, win=.6, stress=.01, pf=1.2, without_best=.1, years={'a': .1, 'b': .2})
    assert s.passed(valid)
    for bad in (dict(n=59), dict(win=.59), dict(stress=0), dict(pf=1.19),
                dict(without_best=0), dict(years={'a': 1, 'b': 0})):
        assert not s.passed(dict(valid, **bad))


def test_partial_settlement_hours_survive_parse():
    rates = [dict(symbol='AXSUSDT', fundingTime=i*3600000, fundingRate=.0001)
             for i in range(24)]
    raw = [[0, 1, 1, 1, 1, 1, DAY*1000-1]]
    d = futures.parse('AXS', raw, rates, 0, DAY, DAY, funding_step=3600)
    assert len(d.rates) == 24
    with pytest.raises(ValueError):
        futures.parse('AXS', raw, rates, 0, DAY, DAY)
