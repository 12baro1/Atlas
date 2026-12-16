"""Offline invariant tests for independent research mode."""
from dataclasses import replace

import pytest

from pusula import __main__ as app
from pusula.data import funding, validate
from pusula.model import BAR, SYMBOLS, WINDOW, Bar, Signal, signals, trail
from pusula.pair import leadership, pair_replay
from pusula.replay import SPLITS, simulate, stats, select, replay


def sample(n=80):
    return [Bar(i*BAR, 100., 101., 99., 100.) for i in range(n)]


def idea(side=1, model='Öncü', target=None):
    return Signal(model, 'BTC', side, 0, 100., 2., 3., target)


def test_missing_or_stale_market_and_misaligned_frame_block_decisions():
    frames = {s: sample(WINDOW) for s in SYMBOLS}
    assert signals(frames, WINDOW*BAR) == {}
    with pytest.raises(ValueError):
        signals(frames, (WINDOW+1)*BAR)
    frames.pop('BCH')
    with pytest.raises(ValueError):
        signals(frames, WINDOW*BAR)


@pytest.mark.parametrize('change', [dict(v=0), dict(c=float('nan')), dict(h=99), dict(t=1)])
def test_malformed_and_duplicate_observations_fail_closed(change):
    valid = dict(t=0, o=100, h=101, l=99, c=100, v=1)
    with pytest.raises(ValueError):
        validate([dict(valid, **change)], 0, BAR)
    with pytest.raises(ValueError):
        validate([valid, valid], 0, BAR)


def test_breakout_is_causal_and_waits_a_complete_bar_before_fill():
    frames = {s: sample(WINDOW+3) for s in SYMBOLS}
    for s in SYMBOLS[:7]:
        frames[s][WINDOW-1] = Bar((WINDOW-1)*BAR, 100, 104, 99, 103)
    def decide():
        return signals({s: b[:WINDOW] for s,b in frames.items()}, WINDOW*BAR)['Yayılım']
    sig = decide()
    assert sig.symbol == 'BTC' and sig.side == 1
    b = frames['BTC']
    b[WINDOW] = Bar(WINDOW*BAR, 103, 200, 1, 103)
    b[WINDOW+1] = Bar((WINDOW+1)*BAR, 103, 105, 102, 104)
    assert sig == decide()
    assert simulate(sig, b, WINDOW, WINDOW+2, None) is None
    assert simulate(sig, b, WINDOW+1, WINDOW+2, None)[1].entry == 103
    assert not sig.accepts(120)


@pytest.mark.parametrize('side', [1, -1])
def test_stop_first_and_costs_charged_once(side):
    bars = sample()
    bars[1] = Bar(BAR, 100., 104., 96., 100.)
    _, row = simulate(idea(side, 'Sapma', 100+side*2), bars, 1, 3, None)
    assert row.reason == 'STOP' and row.gross_r == pytest.approx(-1.)
    assert row.funding_r == pytest.approx(.01/3)
    assert row.net() == pytest.approx(-1 - (100+row.exit)*.00105/3 - .01/3)
    assert row.net(2) == pytest.approx(row.net() - row.fee_r - row.friction_r)


def test_stops_can_gap_past_minus_one_and_trail_never_loosens():
    bars = sample()
    bars[2] = Bar(2*BAR, 92., 94., 90., 93.)
    _, row = simulate(idea(), bars, 1, 4, None)
    assert row.gross_r == -2
    assert trail(idea(), 98, bars[:3]) == 98
    assert stats([row])['dd'] == -row.net()


def test_new_trailing_level_is_active_only_on_following_bar():
    bars = sample()
    bars[1] = Bar(BAR, 100., 112., 97., 110.)
    bars[2] = Bar(2*BAR, 109., 111., 101., 102.)
    i, row = simulate(idea(), bars, 1, 3, None)
    assert (i, row.reason, row.exit) == (2, 'TRAIL', 104.)


def test_funding_adverse_only_and_boundaries_complete():
    rates = funding(*SPLITS[-2:])
    assert len(rates) == 505
    for side in (-1, 1):
        _, row = simulate(idea(side), sample(), 1, 2, {2*BAR: {'BTC': .001}})
        assert row.funding_r == pytest.approx(.025 if side == 1 else 0.)
    with pytest.raises(ValueError):
        replay({'BTC': sample()}, *SPLITS[-2:])


def test_pair_uses_both_legs_and_fixed_quantities():
    frames = {s: sample() for s in SYMBOLS}
    for i in range(42, 80):
        frames['BTC'][i] = Bar(i*BAR, 110, 111, 109, 110)
    assert leadership(frames, 43) == 9
    frames['BTC'][46] = Bar(46*BAR, 110, 122, 109, 121)
    trade, = pair_replay(frames, 43*BAR, 47*BAR)
    assert trade.gross_r == pytest.approx(2.5)
    assert trade.fee_r == pytest.approx(4.1*.00055/.04)
    assert trade.funding_r == pytest.approx(2*.0001/.04)


def test_selection_never_takes_a_sixth_fold():
    with pytest.raises(ValueError):
        select([{}]*6)


def test_scan_fails_closed_on_transport_error(monkeypatch, capsys):
    def unavailable(*args):
        raise TimeoutError()
    monkeypatch.setattr(app, 'universe', unavailable)
    assert app.scan() == 1
    assert 'BEKLE' in capsys.readouterr().out
