from dataclasses import replace

import pytest

from pusula import ayna, ikiz, ritim
from pusula.data import utc
from pusula.futures import BAR, DAY, Market, parse
from pusula.model import SYMBOLS, WINDOW, Bar, Signal
from pusula.replay import FEE, FRICTION


def raw(t):
    return [1000*t, 100, 101, 99, 100, 2, 1000*(t+DAY)-1]


def event(t, r=.0001, s='BTC'):
    return dict(symbol=s+'USDT', fundingTime=1000*t+2, fundingRate=r)


@pytest.mark.parametrize('bad', ['duplicate', 'missing', 'nan', 'symbol', 'offset'])
def test_bad_history_is_blocked(bad):
    events = [event(t) for t in range(0, DAY, 2*BAR)]
    if bad == 'duplicate':
        events.append(events[0])
    elif bad == 'missing':
        events.pop()
    elif bad == 'nan':
        events[1] = event(2*BAR, float('nan'))
    elif bad == 'symbol':
        events[1] = event(2*BAR, s='ETH')
    else:
        events[1] = event(2*BAR+100)
    with pytest.raises(ValueError):
        parse('BTC', [raw(0)], events, 0, DAY, DAY)


def test_extra_sol_funding_is_required_and_preserved():
    start = utc('2022-11-11')
    events = [event(t, s='SOL') for t in range(start, start+DAY, 7200)]
    assert len(parse('SOL', [raw(start)], events, start, start+DAY, DAY).rates) == 12
    del events[1]
    with pytest.raises(ValueError):
        parse('SOL', [raw(start)], events, start, start+DAY, DAY)


def sample():
    return {s: Market({j*DAY: Bar(j*DAY, 100, 110, 90, 100+j*(i-5)*.01)
                       for j in range(-90, 8)}, {j*7200: i*.00001 for j in range(-300, 100)})
            for i, s in enumerate(SYMBOLS)}


def test_weights_exclude_latest_day_and_future_prices_and_funding():
    d = sample()
    before = [ritim.weights(d, 0, rule) for rule in ritim.RULES]
    for v in d.values():
        for t in (-DAY, 0, DAY):
            v.bars[t] = replace(v.bars[t], c=4000)
            v.rates[t] = -.5
    assert before == [ritim.weights(d, 0, rule) for rule in ritim.RULES]
    assert sum(before[-1].values()) == pytest.approx(0)
    assert sum(map(abs, before[-1].values())) <= .500001


def test_hedged_orders_cancel_before_costs():
    d = sample()
    assert all(w == 0 for w in ritim.weights(d, 0, 'Örgü').values())
    assert ritim.simulate(d, 0, DAY, 'Örgü')['costs'] == 0


def test_midnight_charged_to_previous_holder_and_costs_once(monkeypatch):
    d = sample()
    d['BTC'].rates.update({0: .99, 7200: .001, DAY: .002})
    monkeypatch.setattr(ritim, 'weights', lambda *_: {s: float(s == 'BTC') for s in SYMBOLS})
    row = ritim.simulate(d, 0, DAY, 'unused')
    assert row['funding'] == pytest.approx(.003)
    assert row['costs'] == pytest.approx(2*(FEE+FRICTION))
    assert row['net'] == pytest.approx(-.003-2*(FEE+FRICTION))
    assert row['dd'] == pytest.approx(-row['net'])


def test_eligibility_rejects_fragile_and_partial_controls():
    row = dict(n=50, net=.05, stress=.02, dd=.1, stress_dd=.11)
    assert ritim.passed({2025: row, 2026: row}, False)
    for change in [dict(stress=-.01), dict(n=39), dict(stress_dd=.25)]:
        assert not ritim.passed({2025: row, 2026: dict(row, **change)}, False)
    assert ritim.choose({'a': {2021: row}}) is None


def test_spread_uses_lagged_rates_and_pays_four_legs():
    t = ikiz.WEEK-BAR
    times = range(0, 2*ikiz.WEEK, BAR)
    gate = {s: {j: Bar(j, 100, 101, 99, 100) for j in times} for s in SYMBOLS}
    rates = {j: dict.fromkeys(SYMBOLS, 0.) for j in times}
    other = {s: Market(gate[s].copy(), dict.fromkeys(times, 0.)) for s in SYMBOLS}
    for j in times:
        rates[j]['BTC'] = .0003 if j < t else -.0001
        if j > t:
            rates[j]['ETH'] = .01
    row = ikiz.trade(gate, rates, other, t)
    assert row['symbol'] == 'BTC' and row['gate_side'] == -1 and row['active']
    assert row['spread'] == pytest.approx(63)
    assert row['funding'] == pytest.approx(-21)
    assert row['net'] == pytest.approx(-63)
    assert row['stress'] == pytest.approx(-105)
    other['BTC'].bars[t+ikiz.WEEK] = Bar(t+ikiz.WEEK, 101, 101, 101, 101)
    assert ikiz.trade(gate, rates, other, t)['basis'] == pytest.approx(100)


def test_fixed_cards_are_disjoint_and_keep_skipped_entries(monkeypatch):
    def choose(frames, t):
        assert all(v[-1].t == t-BAR for v in frames.values())
        return {'Öncü': Signal('Öncü', 'BTC', 1, t, 100, 2, 1)}
    monkeypatch.setattr(ayna, 'signals', choose)
    n = WINDOW+62
    d = {s: [Bar(i*BAR, 100, 101, 99, 100) for i in range(n)] for s in SYMBOLS}
    d['BTC'][WINDOW+1] = Bar((WINDOW+1)*BAR, 120, 121, 119, 120)
    rows = ayna.trials(d, WINDOW*BAR, n*BAR, None)
    assert len(rows) == 2
    assert rows[0]['sides']['LONG']['reason'] == 'GAP'
    assert rows[0]['past'][-1] == [100, 101, 99, 100]
    assert len(rows[0]['future']) == 31
    assert ayna.summarize(rows)['filled'] == 1
    d['LTC'].pop()
    with pytest.raises(ValueError):
        ayna.trials(d, WINDOW*BAR, n*BAR, None)
