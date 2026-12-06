from strategy_backtest import simulate_candidate
from limit_approach import fresh_plan_matches
from tests.test_strategy_backtest import Bar

T = 1_800_000_000_000
FIVE = 300_000
FEE = dict(maker_fee=0, taker_fee=0, spread_rate=0, slippage_rate=0)
PLAN = dict(direction="LONG", entry=100.0, stop_loss=98.0, tp1=102.0, tp2=104.0, tp3=106.0,
            entry_type="LIMIT", strategy_id="smc", atr=4)
SIGNAL = Bar(105, 105, 103, 104, T - 3*FIVE)


def simulate(bars, callback, diag=None):
    return simulate_candidate(PLAN, bars, signal_candle=SIGNAL, verified_limit=True,
                              execution_timeframe="5m", max_bars=2, limit_expiry_bars=6,
                              pending_limit_revalidate=callback, execution_diagnostics=diag, **FEE)


def test_near_pending_limit_uses_last_closed_bar_and_cancels_before_fill():
    bars = [Bar(103, 104, 102, 103, T + i*FIVE) for i in range(3)]
    bars += [Bar(100.8, 101.0, 100.4, 100.7, T + 3*FIVE),
             Bar(100.6, 101.7, 99.8, 100.5, T + 4*FIVE),
             Bar(100, 103, 99, 102, T + 5*FIVE)]
    calls = []
    def reject(plan, cutoff):
        calls.append((plan["entry"], cutoff))
        return False, "NO_FRESH_SMC_SETUP"
    audit = {}
    assert simulate(bars, None)["fill_time_ms"] == T + 4*FIVE
    assert simulate(bars, reject, audit) is None
    assert calls == [(100, T + 3*FIVE)]
    assert audit["reason"] == "LIMIT_REVALIDATION_FAILED"
    assert audit["pending_end_ms"] == T + 3*FIVE


def test_same_closed_snapshot_is_not_rechecked_and_intrabar_release_is_not_backdated():
    bars = [Bar(104, 104, 102, 103, T + i*FIVE) for i in range(3)]
    bars += [Bar(103.5, 104, 101.2, 103, T + 3*FIVE),
             Bar(101.5, 101.7, 99.9, 100.4, T + 4*FIVE),
             Bar(101, 103, 100, 102, T + 5*FIVE)]
    audit = {}
    assert simulate(bars, lambda *_: (False, "NO_FRESH_SMC_SETUP"), audit) is None
    assert audit["limit_rechecks"][0]["closed_through_ms"] == T + 3*FIVE
    assert audit["pending_end_ms"] == T + 5*FIVE
    audit = {}
    replay = simulate(bars, lambda *_: (True, "SAME_ZONE"), audit)
    assert len(audit["limit_rechecks"]) == 1
    assert replay["entry"] == PLAN["entry"] and replay["stop_loss"] == PLAN["stop_loss"]


def test_existing_fill_is_not_rechecked_after_entry():
    bars = [Bar(100, 101, 99, 100, T),
            Bar(100, 101, 99, 100, T+FIVE),
            Bar(100, 101, 99, 100, T+2*FIVE)]
    outcome = simulate(bars, lambda *_: (_ for _ in ()).throw(AssertionError("already filled")))
    assert outcome["fill_time_ms"] == T


def test_only_current_same_direction_limit_zone_can_preserve_a_pending_plan():
    fresh = dict(strategy_lab={"selected": {**PLAN, "entry": 100.1}},
                 analysis={"entry": {"poi_zone": {"low": 99.8, "high": 100.3}}})
    assert fresh_plan_matches(PLAN, fresh)[0]
    fresh["analysis"]["entry"]["poi_zone"]["low"] = 100.01
    assert fresh_plan_matches(PLAN, fresh) == (False, "OLD_LIMIT_OUTSIDE_FRESH_ZONE")
    fresh["strategy_lab"]["selected"]["direction"] = "SHORT"
    assert fresh_plan_matches(PLAN, fresh) == (False, "FRESH_SMC_DIRECTION_CHANGED")
