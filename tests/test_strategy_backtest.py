from strategy_backtest import simulate_candidate, _snapshot_at
from backtest_runner import BacktestRunner
from backtest import _configured_partial_tp_weights


def candidate(direction="LONG", entry_type="MARKET"):
    if direction == "LONG":
        return {
            "direction": direction, "entry_type": entry_type,
            "entry": 100.0, "stop_loss": 98.0,
            "tp1": 102.5, "tp2": 104.0, "tp3": 106.0,
        }
    return {
        "direction": direction, "entry_type": entry_type,
        "entry": 100.0, "stop_loss": 102.0,
        "tp1": 97.5, "tp2": 96.0, "tp3": 94.0,
    }


class Bar:
    def __init__(self, open_, high, low, close, time=1_700_000_000_000):
        self.open = open_
        self.high = high
        self.low = low
        self.close = close
        self.time = time


def test_same_bar_stop_and_target_resolves_to_stop():
    outcome = simulate_candidate(
        candidate(),
        [Bar(100, 103, 97, 101)],
        maker_fee=0, taker_fee=0, spread_rate=0, slippage_rate=0,
    )
    assert outcome["exit_reason"] == "STOP"
    assert outcome["gross_r"] == -1.0
    assert outcome["net_r"] == -1.0


def test_strategy_replay_keeps_first_stop_until_tp2():
    outcome = simulate_candidate(
        candidate(), [Bar(100, 101, 99, 101), Bar(101, 103, 101, 103),
                      Bar(103, 103, 99.5, 100), Bar(100, 105, 100, 105)],
        maker_fee=0, taker_fee=0, spread_rate=0, slippage_rate=0,
    )
    assert outcome["exit_reason"] == "TRAILING_STOP"
    assert outcome["bars_until_exit"] == 4
    assert outcome["gross_r"] == 1.225


def test_two_replays_pass_identical_closed_primary_benchmark_and_sector_bars():
    from timing import TF_PERIOD_MS

    period = TF_PERIOD_MS["15m"]
    base = [Bar(10, 12, 9, 11, i * period) for i in range(302)]
    close_ms = base[300].time + period

    def shuffled(tf):
        width = TF_PERIOD_MS[tf]
        return [Bar(10, 12, 9, 11, close_ms - width + offset)
                for offset in (1, 0, -width)]

    frames = {tf: shuffled(tf) for tf in TF_PERIOD_MS}
    history = {**frames, "15m": base, "symbol": "SOL/USDT:USDT",
               "smt_universe": {"BTC/USDT:USDT": frames, "ETH/USDT:USDT": frames},
               "sector_peer_universe": {"ADA/USDT:USDT": {"4h": frames["4h"]}}}
    calls = []
    BacktestRunner(analyze_fn=calls.append).run(history, step=2)
    combined, = calls
    separate = _snapshot_at(history, 300)
    for result in (combined, separate):
        assert result["snapshot_timestamp_ms"] == close_ms
        assert result["15m"] == base[:301]
        for tf in ("1h", "4h", "1d", "1w"):
            assert result[tf] == [frames[tf][2], frames[tf][1]]
        for symbol in ("BTC", "ETH"):
            for tf, series in frames.items():
                assert result["smt_universe"][f"{symbol}/USDT:USDT"][tf] == [series[2], series[1]]
            assert result["correlation_universe"][symbol] == result["4h"]
        assert result["sector_peer_universe"]["ADA/USDT:USDT"]["4h"] == result["4h"]


def test_market_fill_uses_nearby_next_open_without_shifting_structural_stop():
    outcome = simulate_candidate(
        candidate(),
        [Bar(100.2, 100.5, 100.0, 100.4), Bar(100.4, 104, 100.3, 103), Bar(103, 103, 97.5, 99)],
        maker_fee=0, taker_fee=0, spread_rate=0, slippage_rate=0,
    )
    assert outcome["entry"] == 100.2
    assert outcome["stop_loss"] == 98.0
    assert outcome["gross_r"] > 0


def test_market_replay_rejects_a_late_open_even_before_tp1():
    assert simulate_candidate(
        candidate(), [Bar(101, 101.5, 100.5, 101.2)],
        maker_fee=0, taker_fee=0, spread_rate=0, slippage_rate=0,
    ) is None


def test_limit_order_is_not_filled_without_price_touch():
    outcome = simulate_candidate(
        candidate(entry_type="LIMIT"),
        [Bar(101, 103, 100.5, 102)],
        maker_fee=0, taker_fee=0, spread_rate=0, slippage_rate=0,
    )
    assert outcome is None


def test_costs_reduce_gross_expectancy():
    outcome = simulate_candidate(
        candidate(),
        [Bar(100, 103, 99.5, 102.5), Bar(102.5, 103, 97.5, 98)],
        maker_fee=0.0002, taker_fee=0.00055,
        spread_rate=0.0002, slippage_rate=0.0003,
    )
    assert outcome is not None
    assert outcome["cost_r"] > 0
    assert outcome["net_r"] < outcome["gross_r"]


def test_short_targets_are_directionally_simulated():
    outcome = simulate_candidate(
        candidate("SHORT"),
        [Bar(100, 100.5, 97, 98), Bar(98, 102.5, 97, 102)],
        maker_fee=0, taker_fee=0, spread_rate=0, slippage_rate=0,
    )
    assert outcome is not None
    assert outcome["gross_r"] > 0

from strategy_backtest import _summarize, _walk_forward_summary


def test_funding_cost_is_applied_at_historical_settlement():
    bar = Bar(100, 103, 99.5, 102.5, time=1_700_000_000_000)
    closing_long = Bar(102.5, 103, 97.5, 98, time=1_700_000_900_000)
    closing_short = Bar(98, 102.5, 97, 102, time=1_700_000_900_000)
    funding = [{"timestamp": 1_700_000_450_000, "value": 0.001}]
    long_result = simulate_candidate(
        candidate("LONG"), [bar, closing_long],
        maker_fee=0, taker_fee=0, spread_rate=0, slippage_rate=0,
        funding_events=funding,
    )
    short_result = simulate_candidate(
        candidate("SHORT"), [Bar(100, 100.5, 97, 98, time=1_700_000_000_000), closing_short],
        maker_fee=0, taker_fee=0, spread_rate=0, slippage_rate=0,
        funding_events=funding,
    )
    assert long_result["funding_pnl_r"] < 0
    assert short_result["funding_pnl_r"] == 0
    short_pays = simulate_candidate(
        candidate("SHORT"), [Bar(100, 100.5, 97, 98, time=1_700_000_000_000), closing_short],
        maker_fee=0, taker_fee=0, spread_rate=0, slippage_rate=0,
        funding_events=[{"timestamp": 1_700_000_450_000, "value": -0.001}],
    )
    assert short_pays["funding_pnl_r"] < 0
    assert long_result["net_r"] < long_result["gross_r"]
    assert short_pays["net_r"] < short_pays["gross_r"]


def test_strategy_summary_separates_full_stop_from_stop_after_partial_targets():
    summary = _summarize([
        {"net_r": -1.15, "cost_r": 0.15, "exit_reason": "STOP"},
        {"net_r": -0.10, "cost_r": 0.10, "exit_reason": "TRAILING_STOP"},
        {"net_r": 0.80, "cost_r": 0.10, "exit_reason": "TRAILING_STOP"},
        {"net_r": 1.50, "cost_r": 0.10, "exit_reason": "TP3"},
    ])
    assert summary["trades"] == 4
    assert summary["full_stop_count"] == 1
    assert summary["partial_stop_count"] == 2
    assert summary["win_rate_pct"] == 50.0


def test_walk_forward_uses_expanding_train_and_sequential_test_windows():
    start = 1_700_000_000_000
    end = start + 600_000
    rows = [
        {"closed_at_ms": start + 50_000, "net_r": 1.0, "cost_r": 0.1},
        {"closed_at_ms": start + 250_000, "net_r": -1.0, "cost_r": 0.1},
        {"closed_at_ms": start + 450_000, "net_r": 2.0, "cost_r": 0.1},
    ]
    for row in rows:
        row.update(signal_time_ms=row["closed_at_ms"]-20_000,
                   fill_time_ms=row["closed_at_ms"]-10_000)
    folds = _walk_forward_summary(rows, start, end, folds=2)
    assert len(folds) == 2
    assert folds[0]["train_end_ms"] == folds[0]["test_start_ms"]
    assert folds[1]["train_start_ms"] == start
    assert folds[1]["train"]["trades"] >= folds[0]["train"]["trades"]
    assert folds[0]["test_end_ms"] == folds[1]["test_start_ms"]


def test_limit_gap_through_fills_at_open_as_marketable_limit():
    outcome = simulate_candidate(
        candidate(entry_type="LIMIT"),
        [Bar(99.0, 103.0, 98.5, 102.0), Bar(102, 103, 96.5, 97)],
        maker_fee=0.0002, taker_fee=0.00055, spread_rate=0.0002, slippage_rate=0.0003,
    )
    assert outcome is not None
    assert outcome["entry"] == 99.0
    assert outcome["entry_type"] == "MARKETABLE_LIMIT"
    assert outcome["exit_reason"] == "TRAILING_STOP"


def test_intrabar_limit_fill_excludes_fill_candle_targets():
    outcome = simulate_candidate(
        candidate(entry_type="LIMIT"),
        [
            Bar(101.0, 102.0, 99.5, 101.5),
            Bar(101.5, 103.0, 100.5, 102.8),
            Bar(102.8, 103.0, 97.5, 98.0),
        ],
        maker_fee=0, taker_fee=0, spread_rate=0, slippage_rate=0,
    )
    assert outcome is not None
    assert outcome["entry"] == 100.0
    assert outcome["entry_type"] == "LIMIT"
    assert outcome["bars_held"] == 3
    assert outcome["exit_reason"] == "TRAILING_STOP"


def test_shared_max_holding_horizon_closes_unresolved_position_at_last_close():
    bars = [Bar(100.0, 101.0, 99.0, 101.0, time=1_700_000_000_000 + i * 900_000) for i in range(32)]
    outcome = simulate_candidate(
        candidate(), bars, maker_fee=0, taker_fee=0, spread_rate=0, slippage_rate=0, max_bars=32
    )
    assert outcome is not None
    assert outcome["exit_reason"] == "TIME_EXIT"
    assert outcome["bars_held"] == 32
    assert outcome["gross_r"] == 0.5


def test_strategy_snapshot_uses_decision_close_not_next_bar_open():
    bars = [
        Bar(99.0, 101.0, 98.0, 100.0, time=1_700_000_000_000),
        Bar(500.0, 510.0, 490.0, 505.0, time=1_700_000_900_000),
    ]
    history = {"symbol": "BTC/USDT:USDT", "15m": bars}
    snapshot = _snapshot_at(history, 0)
    assert snapshot["current_price"] == 100.0
    assert snapshot["current_price_source"] == "BACKTEST_DECISION_15M_CLOSE"
    assert snapshot["current_price_timestamp_ms"] == bars[0].time + 900_000


def test_smc_and_strategy_replays_share_marketable_limit_fill_cost_and_funding():
    bar_time = 1_700_000_000_000
    bars = [
        Bar(99.0, 99.5, 98.5, 99.2, time=bar_time),
        Bar(99.2, 103.0, 98.5, 102.0, time=bar_time + 900_000),
        Bar(102.0, 103.0, 96.5, 97.0, time=bar_time + 1_800_000),
    ]
    funding = [{"timestamp": bar_time + 1_800_000, "value": 0.001}]
    fees = {
        "maker_fee": 0.0002, "taker_fee": 0.00055,
        "spread_rate": 0.0002, "slippage_rate": 0.0003,
    }
    strategy = simulate_candidate(
        candidate(entry_type="LIMIT"), bars, funding_events=funding, **fees
    )
    runner = BacktestRunner(
        maker_fee_rate=fees["maker_fee"], taker_fee_rate=fees["taker_fee"],
        spread_rate=fees["spread_rate"], slippage_rate=fees["slippage_rate"],
        tp_weights=_configured_partial_tp_weights(),
    )
    smc = runner._to_trade(
        {
            "decision": {"action": "EXECUTE"},
            "signal": {"signal": "LONG"},
            "risk": {"entry": 100.0, "stop_loss": 98.0, "tp1": 102.5, "tp2": 104.0, "tp3": 106.0},
            "analysis": {"entry": {"entry_type": "LIMIT"}},
        },
        bars, entry_index=0, funding_records=funding,
    )
    assert strategy is not None and smc is not None
    assert strategy["entry"] == smc["entry"] == 99.0
    assert strategy["entry_type"] == smc["entry_type"] == "MARKETABLE_LIMIT"
    assert strategy["gross_r"] == smc["gross_rr"]
    assert abs(strategy["trading_cost_r"] - smc["execution_cost_rr"]) < 1e-4
    assert strategy["funding_cost_r"] == smc["funding_cost_r"]
    assert abs(strategy["net_r"] - smc["net_rr"]) < 1e-4


def test_smc_and_strategy_replays_share_bounded_market_fallback():
    bar_time = 1_700_100_000_000
    bars = [
        Bar(100.1, 100.5, 100.2, 100.3, time=bar_time),
        Bar(100.3, 106.5, 100.2, 105.0, time=bar_time + 900_000),
        Bar(105.0, 105.5, 97.9, 98.0, time=bar_time + 1_800_000),
    ]
    plan = candidate(entry_type="LIMIT")
    plan.update({"tp1": 106.0, "tp2": 108.0, "tp3": 110.0, "atr": 1.0})
    strategy = simulate_candidate(
        plan, bars, maker_fee=0, taker_fee=0, spread_rate=0, slippage_rate=0, max_bars=3
    )
    runner = BacktestRunner(
        maker_fee_rate=0, taker_fee_rate=0, spread_rate=0, slippage_rate=0,
        tp_weights=_configured_partial_tp_weights(),
    )
    smc = runner._to_trade(
        {
            "decision": {"action": "EXECUTE"},
            "signal": {"signal": "LONG"},
            "risk": {"entry": 100.0, "stop_loss": 98.0, "tp1": 106.0, "tp2": 108.0, "tp3": 110.0, "atr": 1.0},
            "analysis": {"entry": {"entry_type": "LIMIT"}},
        },
        bars, entry_index=0,
    )
    assert strategy is not None and smc is not None
    assert strategy["entry_type"] == smc["entry_type"] == "MARKET_FALLBACK"
    assert strategy["entry"] == smc["entry"] == 100.1
    assert strategy["gross_r"] == smc["gross_rr"]
    assert abs(strategy["net_r"] - smc["net_rr"]) < 1e-4


def test_pending_limit_fill_after_multiple_bars_matches_smc_expiry_and_time_exit():
    bars = [
        Bar(100.0, 101.0, 99.0, 100.0, time=1_700_199_100_000),
        Bar(105.0, 106.0, 104.0, 105.0, time=1_700_200_000_000),
        Bar(101.0, 102.0, 99.5, 101.0, time=1_700_200_900_000),
        Bar(101.0, 103.0, 100.5, 102.8, time=1_700_201_800_000),
    ]
    plan = candidate(entry_type="LIMIT")
    plan.update({"tp1": 110.0, "tp2": 112.0, "tp3": 115.0})
    strategy = simulate_candidate(
        plan, bars[1:], maker_fee=0.0002, taker_fee=0.00055,
        spread_rate=0.0002, slippage_rate=0.0003,
        max_bars=2, limit_expiry_bars=2,
    )
    runner = BacktestRunner(
        maker_fee_rate=0.0002, taker_fee_rate=0.00055,
        spread_rate=0.0002, slippage_rate=0.0003,
        tp_weights=_configured_partial_tp_weights(),
        limit_expiry_bars=2, max_holding_bars=2,
    )
    smc = runner._to_trade(
        {
            "decision": {"action": "EXECUTE"},
            "signal": {"signal": "LONG"},
            "risk": {"entry": 100.0, "stop_loss": 98.0, "tp1": 110.0, "tp2": 112.0, "tp3": 115.0},
            "analysis": {"entry": {"entry_type": "LIMIT"}},
        },
        bars, entry_index=1,
    )
    assert strategy is not None and smc is not None
    assert strategy["fill_offset"] == 1
    assert strategy["fill_time_ms"] == bars[2].time
    assert strategy["entry_type"] == smc["entry_type"] == "LIMIT"
    assert strategy["entry"] == smc["entry"] == 100.0
    assert strategy["gross_r"] == smc["gross_rr"]
    assert abs(strategy["net_r"] - smc["net_rr"]) < 1e-4


def test_pre_fill_target_touches_rebase_targets_identically():
    bars = [
        Bar(100.0, 103.0, 99.0, 102.0, time=1_700_300_000_000),
        Bar(105.0, 105.5, 104.5, 105.0, time=1_700_300_900_000),
        Bar(101.0, 102.0, 99.5, 101.0, time=1_700_301_800_000),
        Bar(101.0, 107.0, 100.5, 106.5, time=1_700_302_700_000),
    ]
    plan = candidate(entry_type="LIMIT")
    strategy = simulate_candidate(
        plan, bars[1:], maker_fee=0, taker_fee=0, spread_rate=0, slippage_rate=0,
        max_bars=2, limit_expiry_bars=3, signal_candle=bars[0],
    )
    runner = BacktestRunner(
        maker_fee_rate=0, taker_fee_rate=0, spread_rate=0, slippage_rate=0,
        tp_weights=_configured_partial_tp_weights(),
        limit_expiry_bars=3, max_holding_bars=2,
    )
    smc = runner._to_trade(
        {
            "decision": {"action": "EXECUTE"},
            "signal": {"signal": "LONG"},
            "risk": {"entry": 100.0, "stop_loss": 98.0, "tp1": 102.5, "tp2": 104.0, "tp3": 106.0},
            "analysis": {"entry": {"entry_type": "LIMIT"}},
        },
        bars, entry_index=1,
    )
    assert strategy is not None and smc is not None
    assert strategy["target_rebased_after_pre_fill_touch"] is True
    assert strategy["entry_type"] == smc["entry_type"] == "LIMIT"
    assert strategy["gross_r"] == smc["gross_rr"] == 3.0
    assert abs(strategy["net_r"] - smc["net_rr"]) < 1e-4


from strategy_backtest import _empty_pipeline_metrics, _accumulate_pipeline_metrics


def test_backtest_counts_raw_common_filter_and_selected_stages_per_strategy():
    metrics = {"smc": _empty_pipeline_metrics(), "trend_pullback": _empty_pipeline_metrics()}
    report = {
        "diagnostics": {
            "strategies": [
                {
                    "strategy_id": "smc", "status": "SELECTED", "selected": True,
                    "rejection_stage": None, "rejection_reasons": [],
                },
                {
                    "strategy_id": "trend_pullback", "status": "BLOCKED_COMMON_FILTER",
                    "selected": False, "rejection_stage": "COMMON_FILTER",
                    "rejection_reasons": ["NET_RR_TOO_LOW", "EXECUTION_COST_TOO_HIGH"],
                },
            ]
        }
    }

    _accumulate_pipeline_metrics(metrics, report)

    assert metrics["smc"]["analysis_snapshots"] == 1
    assert metrics["smc"]["raw_setups"] == 1
    assert metrics["smc"]["common_filter_passed"] == 1
    assert metrics["smc"]["common_filter_rejected"] == 0
    assert metrics["smc"]["selected"] == 1

    trend = metrics["trend_pullback"]
    assert trend["analysis_snapshots"] == 1
    assert trend["raw_setups"] == 1
    assert trend["common_filter_passed"] == 0
    assert trend["common_filter_rejected"] == 1
    assert trend["selected"] == 0
    assert trend["rejection_stage_counts"] == {"COMMON_FILTER": 1}
    assert trend["rejection_reason_counts"] == {
        "NET_RR_TOO_LOW": 1, "EXECUTION_COST_TOO_HIGH": 1,
    }


def test_backtest_pipeline_metrics_count_generator_no_setup_without_calling_it_raw():
    metrics = {"orderflow_momentum": _empty_pipeline_metrics()}
    _accumulate_pipeline_metrics(metrics, {
        "diagnostics": {"strategies": [{
            "strategy_id": "orderflow_momentum", "status": "MISSING_DATA",
            "selected": False, "rejection_stage": "STRATEGY_GENERATOR",
            "reason": "MISSING_DATA: orderbook",
        }]}
    })
    row = metrics["orderflow_momentum"]
    assert row["analysis_snapshots"] == 1
    assert row["raw_setups"] == 0
    assert row["common_filter_passed"] == 0
    assert row["common_filter_rejected"] == 0
    assert row["status_counts"] == {"MISSING_DATA": 1}
def test_replay_validates_coverage_at_requested_time(monkeypatch):
    import pytest
    import strategy_backtest as replay

    monkeypatch.setattr(replay, "_disable_backtest_live_features", lambda: None)
    monkeypatch.setattr(replay.time, "time", lambda: 2_000_000_000)
    monkeypatch.setattr(replay, "_market_listing_time_ms", lambda symbol: None)
    monkeypatch.setattr(replay, "load_historical", lambda *args, **kwargs: {})
    monkeypatch.setattr(replay, "_validate_backtest_history", lambda *args: None)
    def check(data, symbol, days, now_ms, listing_time_ms):
        assert now_ms == 2_000_000_000_000
        raise ValueError("coverage checked")
    monkeypatch.setattr(replay, "_validate_backtest_coverage", check)
    with pytest.raises(ValueError, match="coverage checked"):
        replay.run_seven_strategy_backtest("BTC/USDT:USDT")


def test_killzone_replay_starts_at_next_5m_open_and_never_falls_back_to_15m(monkeypatch):
    from unittest.mock import Mock
    import strategy_backtest
    from core.candle import Candle

    start = 1_800_000_000_000
    def candle_at(offset):
        return Candle(time=start + offset, open=100, high=102, low=99, close=101, volume=1)

    decision_bar = candle_at(0)
    plan = {"model_id": "SESSION_REVERSAL"}
    simulator = Mock(return_value={"closed_at_ms": start + 1_200_000})
    monkeypatch.setattr(strategy_backtest, "simulate_candidate", simulator)
    history = {"15m": [decision_bar, candle_at(900_000)]}
    assert strategy_backtest._replay_selected(plan, history, 0, max_bars=4, limit_expiry_bars=2) is None
    simulator.assert_not_called()

    history["5m"] = [candle_at(i * 300_000) for i in range(21)]
    assert strategy_backtest._replay_selected(plan, history, 0, max_bars=4, limit_expiry_bars=2)
    args, kwargs = simulator.call_args
    assert args[1][0].time == start + 900_000
    assert kwargs == {"max_bars": 12, "limit_expiry_bars": 6, "signal_candle": decision_bar,
                      "execution_timeframe": "5m", "verified_limit": True}


def test_verified_limit_does_not_convert_a_nearby_open_to_market():
    plan = candidate(entry_type="LIMIT")
    plan.update(tp1=106, tp2=108, tp3=110, atr=1)
    bars = [Bar(100.1, 110.1, 100.05, 109.9)]
    assert simulate_candidate(plan, bars)["entry_type"] == "MARKET_FALLBACK"
    assert simulate_candidate(plan, bars, verified_limit=True) is None


def test_verified_limit_marks_gap_and_same_bar_entry_exit_as_unresolved():
    plan = candidate(entry_type="LIMIT")
    for bar, reason in (
        (Bar(99, 99.5, 97.5, 98), "LIMIT_LEVEL_SKIPPED"),
        (Bar(100.4, 103, 99.5, 102.5), "LIMIT_ENTRY_EXIT_ORDER_UNVERIFIED"),
        (Bar(100.4, 100.8, 97.5, 98.5), "LIMIT_ENTRY_EXIT_ORDER_UNVERIFIED"),
    ):
        diagnostics = {}
        assert simulate_candidate(plan, [bar], verified_limit=True, execution_diagnostics=diagnostics) is None
        assert diagnostics["reason"] == reason


def test_verified_limit_uses_published_targets_even_if_touched_before_entry():
    plan = candidate(entry_type="LIMIT")
    bars = [
        Bar(104.1, 105.5, 103.5, 105.0),
        Bar(101, 101.5, 99.5, 101, time=1_700_000_900_000),
        Bar(101, 102.6, 100.5, 102.5, time=1_700_001_800_000),
        Bar(101, 101.8, 97.5, 98, time=1_700_002_700_000),
    ]
    result = simulate_candidate(
        plan, bars, verified_limit=True,
        maker_fee=0, taker_fee=0, spread_rate=0, slippage_rate=0,
    )
    assert result["entry"] == 100
    assert result["fill_offset"] == 1
    assert result["entry_type"] == "LIMIT"
    assert result["target_rebased_after_pre_fill_touch"] is False
    assert result["exit_reason"] == "TRAILING_STOP"
    assert result["gross_r"] == 0.125


def test_legacy_replay_keeps_rebased_exit_weights():
    plan = candidate(entry_type="LIMIT")
    plan.update(tp1=105, tp2=106, tp3=112, partial_exit_weights={"tp1": 0.6, "tp2": 0.1, "tp3": 0.3})
    bars = [Bar(101, 101.5, 99.5, 101), Bar(102, 106.1, 101, 105),
            Bar(101, 102, 97.5, 98)]
    result = simulate_candidate(
        plan, bars, signal_candle=Bar(102, 105.5, 101, 104),
        maker_fee=0, taker_fee=0, spread_rate=0, slippage_rate=0,
    )
    assert result["target_rebased_after_pre_fill_touch"] is True
    assert result["gross_r"] == 0.0


def test_execution_keeps_subcent_prices_and_candle_ranges_unrounded():
    plan = {"direction": "LONG", "entry_type": "LIMIT", "entry": 0.07342, "stop_loss": 0.07337,
            "tp1": 0.07350, "tp2": 0.07354, "tp3": 0.07359,
            "partial_exit_weights": {"tp1": 1.0, "tp2": 0.0, "tp3": 0.0}}
    bars = [Bar(0.07342, 0.07346, 0.07338, 0.07345),
            Bar(0.07345, 0.07350, 0.07343, 0.07350, time=1_700_000_300_000)]
    result = simulate_candidate(plan, bars, verified_limit=True, execution_timeframe="5m",
                                maker_fee=0, taker_fee=0, spread_rate=0, slippage_rate=0)
    assert result["exit_reason"] == "TP1"
    assert result["entry"] == 0.07342
    assert result["stop_loss"] == 0.07337
    assert result["gross_r"] == 1.6


def test_funding_uses_the_remaining_size_after_a_confirmed_partial_exit():
    stamp = 1_700_000_000_000
    plan = candidate()
    plan["partial_exit_weights"] = {"tp1": 0.5, "tp2": 0.3, "tp3": 0.2}
    bars = [Bar(100, 103, 99, 103, time=stamp),
            Bar(103, 103, 99, 100, time=stamp + 300_000),
            Bar(100, 101, 97.8, 98, time=stamp + 600_000)]
    result = simulate_candidate(plan, bars, execution_timeframe="5m",
                                maker_fee=0, taker_fee=0, spread_rate=0, slippage_rate=0,
                                funding_events=[{"timestamp": stamp + 450_000, "value": 0.001}])
    assert result["exit_reason"] == "TRAILING_STOP"
    assert result["funding_cost_r"] == 0.025


def test_validation_purges_boundary_crossing_and_missing_chronology():
    from strategy_backtest import _validation_split
    def row(signal, fill, close):
        return dict(signal_time_ms=signal, fill_time_ms=fill, closed_at_ms=close)
    assert _validation_split(row(10, 20, 99), 100) == 'is'
    assert _validation_split(row(100, 110, 120), 100) == 'oos'
    assert _validation_split(row(90, 110, 120), 100) == 'purged'
    assert _validation_split(row(80, 90, 100), 100) == 'purged'
    assert _validation_split(row(120, 110, 130), 100) == 'purged'
    assert _validation_split({'closed_at_ms': 120}, 100) == 'purged'


def test_walk_forward_never_counts_a_previous_window_signal_as_oos():
    def row(signal, fill, close, net):
        return dict(signal_time_ms=signal, fill_time_ms=fill, closed_at_ms=close,
                    net_r=net, cost_r=.1)
    rows = [row(110, 120, 150, 1), row(290, 310, 350, 20),
            row(310, 320, 350, -1), row(450, 460, 510, 30)]
    folds = _walk_forward_summary(rows, 100, 700, folds=2)
    assert folds[0]['train']['net_r'] == 1
    assert folds[0]['test']['net_r'] == -1
    assert folds[0]['purged_trades'] == 2
    # Formerly crossing trades can enter training once their results are known.
    assert folds[1]['train']['trades'] == 3
    assert folds[1]['test']['trades'] == 0


def test_replay_keeps_cross_boundary_trade_but_never_persists_it_as_edge(monkeypatch):
    from types import SimpleNamespace
    import strategy_backtest as replay
    period = 900_000
    bars = [SimpleNamespace(time=(i+1)*period) for i in range(330)]
    monkeypatch.setattr(replay.time, 'time', lambda: 331*period/1000)
    monkeypatch.setattr(replay, '_disable_backtest_live_features', lambda: None)
    monkeypatch.setattr(replay, '_market_listing_time_ms', lambda symbol: None)
    monkeypatch.setattr(replay, 'load_historical', lambda *a, **k: {'15m':bars})
    monkeypatch.setattr(replay, '_validate_backtest_history', lambda *a: None)
    monkeypatch.setattr(replay, '_validate_backtest_coverage', lambda *a, **k: None)
    monkeypatch.setattr(replay, 'attach_historical_smt_universe', lambda *a: None)
    monkeypatch.setattr(replay, 'load_historical_derivatives', lambda *a: {
        'derivatives_data_quality': {'funding':'HISTORICAL'}, 'funding_records':[]})
    monkeypatch.setattr(replay, '_snapshot_at', lambda history, index: {'index':index})
    monkeypatch.setattr(replay, 'AtlasEngine', lambda: SimpleNamespace(analyze=lambda data: {
        'strategy_lab': {'selected': {'strategy_id':'smc'} if data['index'] in (319, 323) else None}}))
    def outcome(plan, history, index, **kwargs):
        return dict(fill_time_ms=(index+2)*period, closed_at_ms=(index+4)*period,
                    net_r=-1.1, gross_r=-1, cost_r=.1, funding_pnl_r=0,
                    cost_model_id='test', exit_reason='STOP')
    monkeypatch.setattr(replay, '_replay_selected', outcome)
    saved = []
    monkeypatch.setattr(replay, 'StrategyOutcomeJournal', lambda: SimpleNamespace(
        current_revision=lambda:'test', performance_snapshot=lambda **kwargs:{},
        record_outcome=lambda **row:saved.append(row)))
    result = replay.run_seven_strategy_backtest('X/USDT:USDT', persist_outcomes=True)
    payload = result['results']['smc']
    assert payload['all']['trades'] == 2
    assert payload['purged']['trades'] == 1
    assert payload['IS']['trades'] == 0 and payload['OOS']['trades'] == 1
    assert len(saved) == 1 and saved[0]['split'] == 'oos'


def test_verified_killzone_limit_loses_break_before_fill():
    diagnostics = {}
    result = simulate_candidate(dict(candidate(entry_type="LIMIT"), killzone={"break_price": 102}),
        [Bar(104, 105, 101, 102), Bar(100, 101, 99, 100)], execution_timeframe="5m",
        verified_limit=True, execution_diagnostics=diagnostics)
    assert result is None and diagnostics["reason"] == "KILLZONE_5M_STRUCTURE_BREAK_LOST"


def test_killzone_replay_rejects_uncovered_5m_warmup_or_execution():
    from types import SimpleNamespace
    import pytest
    from strategy_backtest import _validate_killzone_replay_coverage

    five = 300_000
    decision, end = 200*five, 210*five
    bars = [SimpleNamespace(time=i*five) for i in range(104, 210)]
    check = lambda items: _validate_killzone_replay_coverage(
        {"5m": items}, "BTC/USDT:USDT", decision, end)
    check(bars)
    for incomplete in ([], bars[1:], bars[:-1], bars[:50]+bars[51:]):
        with pytest.raises(RuntimeError, match="kesintisiz 5m geçmişi yetersiz"):
            check(incomplete)


def test_replay_passes_tick_and_costs_to_shared_selector(monkeypatch):
    from types import SimpleNamespace
    import strategy_backtest as replay

    monkeypatch.setattr(replay, "replay_candle_window", lambda *_: {
        "15m": [SimpleNamespace(close=100)], "snapshot_timestamp_ms": 1_700_000_000_000})
    monkeypatch.setattr(replay, "archived_microstructure_at", lambda *_: None)
    costs = {"maker_fee_rate": .0002, "taker_fee_rate": .00055,
             "spread_rate": .0004, "slippage_rate": .0006}
    snapshot = replay._snapshot_at({"symbol": "BTC/USDT:USDT", "tick_size": .1,
                                   "replay_execution_costs": costs}, 0)
    assert snapshot["tick_size"] == .1
    assert snapshot["maker_fee_rate"] == costs["maker_fee_rate"]
    assert snapshot["taker_fee_rate"] == costs["taker_fee_rate"]
    assert snapshot["replay_execution_costs"] == costs


def test_research_exit_waits_for_confirmed_close_then_next_open():
    idea = dict(candidate("LONG"), model_id="SESSION_REVERSAL",
                trade_model_id="SESSION_REVERSAL", killzone={"break_price": 99.5})
    bars = [Bar(100, 101, 98.8, 99.3, time=0),
            Bar(99.2, 100, 95, 96, time=300_000)]
    costs = dict(maker_fee=0, taker_fee=0, spread_rate=0, slippage_rate=0)
    normal = simulate_candidate(idea, bars, execution_timeframe="5m", **costs)
    research = simulate_candidate(idea, bars, execution_timeframe="5m",
                                  research_killzone_close_exit=True, **costs)
    assert normal["exit_reason"] == "STOP"
    assert research["exit_reason"] == "KILLZONE_STRUCTURE_EXIT"
    assert research["closed_at_ms"] == 300_000
    assert research["average_exit"] == 99.2
    assert research["trade_model_id"] == "SESSION_REVERSAL"
    assert research["gross_r"] == -0.4  # original stop 98; retain original R denominator


def test_hard_stop_in_trigger_candle_takes_priority_over_research_exit():
    idea = dict(candidate("LONG"), model_id="SESSION_REVERSAL", killzone={"break_price": 99.5})
    bars = [Bar(100, 101, 97, 99.3, time=0),
            Bar(100, 103, 99, 102, time=300_000)]
    research = simulate_candidate(idea, bars, execution_timeframe="5m",
                                  research_killzone_close_exit=True,
                                  maker_fee=0, taker_fee=0, spread_rate=0, slippage_rate=0)
    assert research["exit_reason"] == "STOP"
    assert research["gross_r"] == -1


def test_research_exit_cannot_write_live_learning_journal():
    import pytest
    from strategy_backtest import run_seven_strategy_backtest
    with pytest.raises(ValueError, match="cannot be persisted"):
        run_seven_strategy_backtest("BTC/USDT:USDT", persist_outcomes=True,
                                    research_killzone_close_exit=True)
