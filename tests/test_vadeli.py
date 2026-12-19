import pytest

from pusula.data import utc
from pusula.model import SYMBOLS, Bar
from pusula.vadeli import CHARGE, Plan, run, signal, simulate
from pusula.vadeli_data import HOUR as H, bounds, hourly
from pusula.vadeli_replay import evaluate

T = utc("2025-01-01")
PLAN = Plan("BTC", T, 90, 10)


def universe(at=T):
    base = {t: Bar(t, 100, 100, 100, 100) for t in range(at-73*H, at, H)}
    data = {name: dict(base) for name in SYMBOLS}
    data["BTC"][at-H] = Bar(at-H, 100, 100, 90, 90)
    return data


def test_signal_uses_closed_hours_only_and_requires_all_markets():
    bars = universe()
    bars["ETH"][T] = Bar(T, 100, 100, 50, 50)
    assert signal(bars, T) == ("PLAN", PLAN)
    del bars["XRP"][T-73*H]
    assert signal(bars, T) == ("GAP", None)
    end = bounds(T)[1]-48*H
    assert signal(universe(end), end) == ("MONTH_END", None)


@pytest.mark.parametrize("row", [[T, 0, 9, 10, 8, 9], [T, 1, 12, 10, 8, 9],
                                 [T, 1, "nan", 10, 8, 9], [T+1, 1, 9, 10, 8, 9],
                                 [T, True, 9, 10, 8, 9]])
def test_invalid_hour_rejected(row):
    with pytest.raises(ValueError):
        hourly([row], T, T+H)


def test_archive_order_and_duplicate():
    row = [str(T), "25", "9", "11", "8", "10"]
    assert hourly([row], T, T+H)[T] == Bar(T, 10, 11, 8, 9)
    with pytest.raises(ValueError):
        hourly([row, row], T, T+H)


def test_wait_one_hour_and_no_intrabar_entry():
    series = {T: Bar(T, 90, 100, 60, 99), T+H: Bar(T+H, 93, 96, 90, 95)}
    for k, state in enumerate(["PLAN", "PENDING", "SKIP"]):
        assert simulate(PLAN, series, T+k*H)[0] == state
    with pytest.raises(ValueError):
        simulate(PLAN, series, T+H+1)


def test_ambiguous_candle_loses_and_gap_uses_worse_open():
    series = {T+H: Bar(T+H, 90, 95, 81, 92), T+2*H: Bar(T+2*H, 76, 98, 75, 89)}
    assert simulate(PLAN, series, T+2*H)[0] == "OPEN"
    reason, row = simulate(PLAN, series, T+3*H, {T+H: -.001, T+2*H: .001})
    assert reason == "CLOSED" and row["reason"] == "STOP" and row["exit_price"] == 76
    assert row["net"] == pytest.approx((-14 - CHARGE*166 - .076)/10)
    assert row["stress"] == pytest.approx(row["net"] - CHARGE*166/10)


def test_time_exit_requires_complete_prices_and_funding():
    bars = {t: Bar(t, 90, 95, 89, 91) for t in range(T+H, PLAN.deadline, H)}
    with pytest.raises(ValueError, match="fonlama"):
        simulate(PLAN, bars, PLAN.deadline, {})
    rates = {t: .001 for t in bars if not t % (8*H)}
    state, row = simulate(PLAN, bars, PLAN.deadline, rates)
    assert state == "CLOSED" and row["reason"] == "TIME"
    assert row["funding"] == pytest.approx(6*.09/10)
    del bars[T+6*H]
    assert simulate(PLAN, bars, PLAN.deadline, rates)[0] == "UNPRICED"


def test_one_position_and_no_same_close_reentry():
    bars = universe()
    for series in bars.values():
        for t in range(T, T+6*H, H):
            series[t] = Bar(t, 90, 91, 89, 90)
    bars["BTC"][T+3*H] = Bar(T+3*H, 90, 96, 89, 90)
    rates = {s: {} for s in bars}
    result = run(bars, T, T+6*H, rates)
    assert len(result["trades"]) == 1 and result["trades"][0]["reason"] == "TARGET"
    assert result["state"] == "PENDING" and result["plan"].decision == T+5*H
    del bars["BTC"][T+H]
    r = evaluate(bars, rates, T, bounds(T)[1])
    assert not r["passed"] and r["unpriced"] and not r["trades"]
