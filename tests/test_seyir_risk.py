"""Causal sizing, exit timing and reporting regression tests."""
import sys
from dataclasses import replace

import pytest

from pusula import seyir as s, seyir_risk as risk
from pusula.seyir_risk import DAY, HOUR, Signal, allocate

P = s.Plan(0, 100., 90., 105.)


def minutes():
    bars = [s.Minute(t, 101., 102., 100., 101.) for t in range(0, DAY, 60)]
    bars[0] = replace(bars[0], l=99.)
    return bars


def signals(n, t=0):
    return [Signal(t, str(i)) for i in range(n)]


def test_second_symbol_cannot_retroactively_fill_first():
    a, b = Signal(0, 'A'), Signal(HOUR, 'B')
    assert allocate([a])[a] == allocate([b, a])[a]
    assert allocate([b, a])[b]['size'] == 1.
    later = Signal(HOUR+60, 'B')
    assert allocate([later, a])[later]['size'] == 0.
    assert allocate([a, Signal(60, 'A')])[a]['size'] == 0.


def test_same_minute_batch_is_order_invariant_and_split_equally():
    batch = signals(16)
    a = allocate(batch)
    assert a == allocate(reversed(batch))
    assert all(v['size'] == .75 and v['peers'] == 16 for v in a.values())
    for invalid in ([Signal(1, 'A')], [batch[0], batch[0]]):
        with pytest.raises(ValueError):
            allocate(invalid)


def test_rolling_budget_is_not_a_calendar_day_or_freed_by_early_exit():
    a = signals(11, 23*HOUR)
    b = signals(4, DAY)
    c = signals(2, DAY+23*HOUR-60)
    d = signals(2, DAY+23*HOUR)
    weights = allocate(a+b+c+d)
    assert all(weights[x]['size'] == .25 for x in b)
    assert all(weights[x]['reason'] == 'FULL' for x in c)
    assert all(weights[x]['size'] == 1. for x in d)


def test_fast_exit_clock_begins_at_entry_and_keeps_last_minute_stop_priority():
    b = minutes()
    fast = s.confirmed('A', P, b, {}, max_minutes=240)
    assert fast['exit_end'] == 242*60 and fast['reason'] == 'TIME'
    b[241] = replace(b[241], l=89, h=108)
    assert s.confirmed('A', P, b, {}, max_minutes=240)['reason'] == 'STOP'
    with pytest.raises(ValueError):
        s.confirmed('A', P, b, {}, max_minutes=0)


@pytest.mark.parametrize('change', [dict(l=89), dict(h=106)])
def test_delayed_replay_cannot_trade_through_barriers(change):
    b = minutes()
    b[2] = replace(b[2], **change)
    assert s.confirmed('A', P, b, {}, max_minutes=240, delay=True) is None


def test_delayed_open_is_independent_of_next_candle_close():
    b = minutes()
    b[3] = replace(b[3], o=100.5, h=107.)
    row = s.confirmed('A', P, b, {}, max_minutes=240, delay=True)
    assert row['entry'] == 100.5 and row['exit_end'] == 240
    assert row['reason'] == 'TARGET'
    b[3] = replace(b[3], o=101.01)
    assert s.confirmed('A', P, b, {}, max_minutes=240, delay=True) is None


def test_scaled_risk_applies_to_all_cash_flows_but_not_price_or_timestamp():
    row = s.confirmed('A', P, minutes(), {3600: .001}, max_minutes=240)
    part = risk.weighted(row, .4)
    for k in ('net', 'stress', 'funding', 'cost', 'gross', 'extreme', 'extreme_cost'):
        assert part[k] == pytest.approx(.4*row[k])
    assert part['entry'] == row['entry'] and part['exit_end'] == row['exit_end']
    with pytest.raises(ValueError):
        risk.weighted(row, 1.5)


def test_delay_does_not_reallocate_skipped_trades():
    b = minutes()
    rows = []
    for sig in signals(16, 120):
        r = s.confirmed(sig.symbol, P, b, {}, max_minutes=240)
        late = s.confirmed(sig.symbol, P, b, {}, max_minutes=240, delay=True)
        rows.append((sig, r, r, late if int(sig.symbol) < 2 else None))
    result = risk.portfolio(rows)
    assert result['cases']['limited']['summary']['peak_risk'] == 12.
    assert result['cases']['late']['summary']['peak_risk'] == 1.5
    assert result['cases']['original']['summary']['peak_risk'] == 16.


def test_unknown_data_cannot_be_a_pass():
    assert not risk.assess([])['passed']
    assert risk.assess([])['summary']['net_per_risk'] is None
    assert len(set(risk.CONTROL)) == 26 and not set(risk.TRAIN).intersection(risk.CONTROL)


def test_incomplete_forward_day_never_fetches(monkeypatch, capsys):
    monkeypatch.setattr(sys, 'argv', ['seyir_risk', '--forward'])
    monkeypatch.setattr(risk.time, 'time', lambda: risk.FORWARD+DAY+299)
    monkeypatch.setattr(risk, 'experiment', lambda *args: pytest.fail('unsettled day'))
    assert risk.main() == 0
    assert 'BEKLE' in capsys.readouterr().out


def test_network_error_preserves_prior_export(tmp_path, monkeypatch):
    path = tmp_path/'test.json'
    path.write_text('previous')
    monkeypatch.setattr(sys, 'argv', ['seyir_risk', '--export', str(path)])
    def fail(*args):
        raise TimeoutError()
    monkeypatch.setattr(risk, 'experiment', fail)
    assert risk.main() == 1
    assert path.read_text() == 'previous'


def test_open_drawdown_includes_transient_loss_even_when_exit_profitable():
    b = minutes()
    b[2] = replace(b[2], l=92., c=93.)
    b[3] = replace(b[3], h=106.)
    r = s.confirmed('A', P, b, {}, max_minutes=240)
    r['_marks'] = risk.mark_path(r, b, {})
    assert r['_marks'][-1] == r['net']
    z = risk.assess([risk.weighted(r, .5)])
    assert z['summary']['dd'] == 0.
    assert z['summary']['marked_dd'] == pytest.approx(.5*(8+194*.00105)/11)
    assert '_marks' not in z['ledger'][0]


def test_marks_charge_funding_only_after_boundary():
    b = minutes()
    rates = {3600:.001}
    r = s.confirmed('A', P, b, rates, max_minutes=240)
    marks = risk.mark_path(r, b, rates)
    assert marks[57]-marks[56] == pytest.approx(-101*.001/11)
    assert len(marks) == 240
