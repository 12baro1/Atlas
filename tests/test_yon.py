"""Deterministic offline checks of hourly Gate direction research."""
import numpy as np
import pytest

from pusula import yon as y


def sample(n=400):
    d = np.arange(y.START, y.START+n*y.HOUR, y.HOUR)
    x = np.tile([100., 101., 99., 100., 10., 0.], (n, 10, 1))
    return d, x


def test_feature_clock_and_candidate_ties_exclude_all_future_data():
    _, x = sample()
    i = 199
    x[i, :2, :4] = 99., 100., 93., 94.
    x[i-7, :2, 5] = -.0001
    f = y.features(x)
    assert not f["valid"][190] and f["valid"][191]
    assert y.choices(f, 1, "A")[i] == 0
    assert f["funding"][i, 0] == -1
    x[i+1:] *= 2
    f2 = y.features(x)
    for key in f:
        np.testing.assert_array_equal(f[key][:i+1], f2[key][:i+1])
    x[i-7, 0, 5] = .0001
    assert y.choices(y.features(x), 1, "A")[i] == 1
    x[i-2, 4, 0] = np.nan
    assert y.choices(y.features(x), 1, "A")[i] == -1


@pytest.mark.parametrize("sign", [1, -1])
def test_same_bar_prefers_stop_and_charges_only_unfavourable_funding(sign):
    _, x = sample()
    path = x[:24, 0]
    path[0] = 100., 102., 98., 100., 20., -.01*sign
    path[1] = 100., 110., 90., 100., 20., .001*sign
    reason, row = y.trade(path, (100., 1., 100.-sign*4, 100.+sign*5), sign)
    assert reason == "STOP" and row["hours"] == 2
    assert row["carry"] == pytest.approx(.025)
    cost = y.LEG_COST*(200-sign*4)/4
    assert row["net"] == pytest.approx(-1.-cost-.025)
    assert row["stress"] == pytest.approx(-1.-2*cost-.025)
    path[1, 0] = 100-sign*7
    assert y.trade(path, (100., 1., 100.-sign*4, None), sign)[1]["gross"] == -1.75


def test_wide_risk_floor_strict_entry_and_target():
    _, x = sample()
    path = x[:24, 0]
    plan = (101., 2., 97., 104.)
    path[0, 1] = 104.
    reason, row = y.trade(path, plan, 1, "WIDE")
    assert row["stop"] == 92. and row["hours"] == 24 and reason == "TIME"
    path[0, 1] = 104.01
    assert y.trade(path, plan, 1, "WIDE")[0] == "TARGET"
    for opening in [101., 102., 97., 96.]:
        path[0, 0] = opening
        assert y.trade(path, plan, 1, "WIDE")[0] == "SKIP"
    path[0, 0] = np.nan
    assert y.trade(path, plan, 1, "WIDE")[0] == "MISSING"


def test_one_hour_delay_and_embargo_after_early_exit():
    d, x = sample()
    for i in (199, 207, 227):
        x[i, 0, :4] = 98., 99., 93., 94.
        x[i, 0, 5] = -.001
        x[i+1, 0, :4] = 94., 96., 92., 93.
        x[i+2, 0, :4] = 93., 105., 92., 99.
    r = y.replay(d, x, y.SYMBOLS, y.features(x), y.START, d[-1], (1, "A", "PREV", "WIDE"))
    assert r["rows"][0]["decision"] == y.stamp(d[200])
    assert r["rows"][0]["entry_at"] == y.stamp(d[201])
    assert r["rows"][0]["reason"] == "TARGET"
    assert len(r["rows"]) == 2 and r["rows"][1]["decision"] == y.stamp(d[228])


def test_clustering_same_week_and_exact_return_horizons():
    d, x = sample(24*280)
    idx = 199
    x[idx+1, 0, 0] = 42.
    x[idx+2, 0, 0] = 100.
    x[idx+8, 0, 0], x[idx+26, 0, 0], x[idx+74, 0, 0] = 106., 124., 172.
    a = y.observations(d, x, y.features(x)["day"][:, :1], d[0], d[-1])
    p = np.flatnonzero(a[0] == d[idx+1])[0]
    np.testing.assert_allclose(a[1][p, 0], [6, 24, 72])
    r, duplicated = y.summarize([a]), y.summarize([a, a])
    assert r["base"]["weeks"] == duplicated["base"]["weeks"]
    assert r["base"]["n"]*2 == duplicated["base"]["n"]
    np.testing.assert_allclose(r["base"]["margin"], [0, 0, 0])


def test_no_trades_or_missing_position_never_passes():
    assert not y.passed({"metrics": y.stats([]), "missing": []})
    rows = [dict(entry_at=str(2025+i%2), symbol="AAA", net=1 if i % 5 else -.5,
                 stress=.1, gross=1., cost=.2, carry=0.) for i in range(64)]
    m = y.stats(rows)
    assert y.passed({"metrics": m, "missing": []})
    assert not y.passed({"metrics": m, "missing": [["AAA", "gap"]]})


def test_second_hypothesis_ranks_by_daily_drop_even_if_only_runner_up_meets_b():
    d, x = sample()
    i = 199
    x[i, :, :4] = 96., 97., 94., 95.
    x[i, :2, 5] = -.0001
    x[i, 0, :4] = 97., 98., 93., 94.
    x[i-4, 1, :4] = 92., 93., 90., 91.
    x[i, 1, :4] = 91., 92., 89., 90.
    x[i+1:i+3, :2, :4] = [[93., 95., 92., 93.], [89., 91., 88., 89.]]
    f = y.features(x)
    for variant, index in [((), 0), (("BASE",), 1), (("WAIT",), 1), (("WIDE",), 1)]:
        r = y.replay(d, x, y.SYMBOLS, f, y.START, d[-1], (1, "A", "PREV", *variant))
        assert r["rows"][0]["symbol"] == y.SYMBOLS[index]
