from types import SimpleNamespace
import pytest
import trade_path_audit as audit


def fixture(monkeypatch, direction='LONG', gap=False):
    bars = [SimpleNamespace(time=i*300_000, high=103, low=99) for i in range(14)]
    bars[0].high = 110  # Exit candle must never count as an after-exit target.
    if gap:
        bars.pop(3)
    monkeypatch.setattr(audit.bk, '_load_cached_candles', lambda *args: bars)
    plan = dict(direction=direction, tp1=105 if direction=='LONG' else 95)
    trade = dict(decision_ms=1, closed_at_ms=300_000, entry=100,
                 stop_loss=98 if direction=='LONG' else 102, exit_reason='STOP',
                 net_r=-1.1, cost_r=.1, model='smc')
    return dict(symbol='X/USDT:USDT', end_ms=4_200_000,
                decisions=[dict(decision=1, selected=plan)], trades=[trade]), bars


@pytest.mark.parametrize('direction', ['LONG', 'SHORT'])
def test_post_exit_prices_are_separate_and_exit_candle_excluded(monkeypatch, direction):
    source, bars = fixture(monkeypatch, direction)
    previous = audit.bk.CACHE_DIR
    result = audit.diagnose([source], '/unused', post_exit_hours=1)
    assert result['stopped_then_tp1'] == 0
    if direction=='LONG':
        bars[4].high = 106
    else:
        bars[4].low = 94
    result = audit.diagnose([source], '/unused', post_exit_hours=1)
    assert result['stopped_then_tp1'] == 1
    assert result['summary']['net_r'] == -1.1
    assert audit.bk.CACHE_DIR == previous


def test_missing_followup_is_unknown_not_a_failure_to_reach_target(monkeypatch):
    source, _ = fixture(monkeypatch, gap=True)
    result = audit.diagnose([source], '/unused', post_exit_hours=1)
    assert result['stops_with_complete_followup'] == 0
    assert result['trades'][0]['post_exit_tp1'] is None


def test_duplicate_decisions_cannot_inflate_statistics(monkeypatch):
    source, _ = fixture(monkeypatch)
    with pytest.raises(ValueError, match='Duplicate'):
        audit.diagnose([source, source], '/unused', post_exit_hours=1)
