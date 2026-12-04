"""Historical replay for Atlas SMC setup models.

Signals are evaluated only on closed candles. The strategy replay uses the
first future open for MARKET and a verified price touch for LIMIT. The
legacy simulation contract remains available for comparing prior reports.
"""
from __future__ import annotations

import argparse
from bisect import bisect_left
import hashlib
import json
import logging
import math
import time
from collections import defaultdict

from config import Config
from timing import TF_PERIOD_MS, replay_candle_window
from backtest import (
    TIMEFRAME_DURATION_MS,
    _disable_backtest_live_features,
    _market_listing_time_ms,
    attach_historical_smt_universe,
    load_historical,
    _validate_backtest_coverage,
    _validate_backtest_history,
    _configured_partial_tp_weights,
)
from engine import AtlasEngine
from killzone_break import break_lost
from market_plan_safety import market_entry_risk_valid
from strategy_outcome_journal import StrategyOutcomeJournal
from historical_derivatives import load_historical_derivatives
from microstructure_archive import snapshot_at as archived_microstructure_at
from backtest_runner import simulate_trade_partial, market_fallback_check, rebase_remaining_targets
from execution_costs import realized_trade_cost, adverse_funding_cost_r


ENTRY_TIMEFRAME_MS = TIMEFRAME_DURATION_MS["15m"]


def _closed_at(candle, timeframe):
    return int(candle.time) + TF_PERIOD_MS[timeframe]


def _snapshot_at(history, index):
    snapshot = replay_candle_window(history, index)
    decision_candle = snapshot["15m"][-1]
    decision_ms = snapshot["snapshot_timestamp_ms"]
    snapshot["symbol"] = history.get("symbol")
    snapshot["tick_size"] = history.get("tick_size")
    replay_costs = history.get("replay_execution_costs") or {}
    snapshot["maker_fee_rate"] = replay_costs.get("maker_fee_rate")
    snapshot["taker_fee_rate"] = replay_costs.get("taker_fee_rate")
    snapshot["replay_execution_costs"] = replay_costs
    # The decision sees only the last closed candle. The next 15m open is
    # used by the fill simulator, never by the decision engine.
    snapshot["current_price"] = float(decision_candle.close)
    snapshot["current_price_source"] = "BACKTEST_DECISION_15M_CLOSE"
    snapshot["current_price_timestamp_ms"] = decision_ms
    # Historical derivatives are timestamp-filtered to prevent look-ahead.
    oi_rows = [
        item for item in (history.get("open_interest_records") or [])
        if int(item.get("timestamp") or 0) <= decision_ms
    ]
    funding_rows = [
        item for item in (history.get("funding_records") or [])
        if int(item.get("timestamp") or 0) <= decision_ms
    ]
    snapshot["open_interest"] = [float(item["value"]) for item in oi_rows]
    snapshot["open_interest_timestamps_ms"] = [int(item["timestamp"]) for item in oi_rows]
    snapshot["funding_rate"] = [float(item["value"]) for item in funding_rows]
    snapshot["funding_rate_timestamps_ms"] = [int(item["timestamp"]) for item in funding_rows]
    # Archived book/trade snapshots are only usable if they existed before the
    # decision close and are fresh enough. No current snapshot is backfilled.
    micro = archived_microstructure_at(history.get("symbol"), decision_ms)
    if micro:
        snapshot.update(micro)
    else:
        snapshot["orderbook"] = None
        snapshot["recent_trades"] = None
        snapshot["orderbook_timestamp_ms"] = None
        snapshot["recent_trades_timestamp_ms"] = None
    return snapshot


def _directional_r(direction, entry, exit_price, risk):
    move = exit_price - entry if direction == "LONG" else entry - exit_price
    return move / risk


def simulate_candidate(candidate, future_candles, *, maker_fee=0.0002, taker_fee=0.0005,
                       spread_rate=0.0002, slippage_rate=0.0003, max_bars=32,
                       limit_expiry_bars=8, funding_events=(), signal_candle=None,
                       execution_timeframe="15m", verified_limit=False, execution_diagnostics=None,
                       research_killzone_close_exit=False):
    """Replay with published LIMIT levels when verified execution is requested."""
    direction = str(candidate.get("direction") or "").upper()
    if direction not in {"LONG", "SHORT"} or not future_candles:
        return None
    try:
        planned_entry = float(candidate["entry"])
        stop = float(candidate["stop_loss"])
        targets = [float(candidate[key]) for key in ("tp1", "tp2", "tp3") if candidate.get(key) is not None]
        max_bars = max(1, int(max_bars))
        fill_open = float(future_candles[0].open)
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if not targets or not all(math.isfinite(value) and value > 0 for value in [planned_entry, stop, *targets, fill_open]):
        return None
    if direction == "LONG":
        if not stop < planned_entry < targets[0] or any(a >= b for a, b in zip(targets, targets[1:])):
            return None
    else:
        if not targets[0] < planned_entry < stop or any(a <= b for a, b in zip(targets, targets[1:])):
            return None

    planned_type = str(candidate.get("entry_type") or "MARKET").upper()
    tp_weights = candidate.get("partial_exit_weights") or _configured_partial_tp_weights()
    plan_state = {
        "entry": planned_entry, "stop_loss": stop,
        "tp1": candidate.get("tp1"), "tp2": candidate.get("tp2"), "tp3": candidate.get("tp3"),
        "target_rebased_weights": dict(tp_weights) if isinstance(tp_weights, dict) else {},
    }
    if planned_type == "LIMIT" and not verified_limit and signal_candle is not None:
        signal_target_hit = any(
            (float(signal_candle.high) >= target if direction == "LONG" else float(signal_candle.low) <= target)
            for target in targets
        )
        if signal_target_hit:
            rebased, _ = rebase_remaining_targets(
                plan_state, direction, signal_candle, tp_weights=tp_weights,
                maker_fee_rate=maker_fee, taker_fee_rate=taker_fee,
                spread_rate=spread_rate, slippage_rate=slippage_rate,
            )
            if not rebased:
                return None
            targets = [float(plan_state[key]) for key in ("tp1", "tp2", "tp3") if plan_state.get(key) is not None]
            tp_weights = plan_state["target_rebased_weights"]
    simulation_start_offset = 0
    fill_index = 0
    if planned_type == "LIMIT":
        fill_index = None
        for candidate_index, candidate_candle in enumerate(future_candles[:max(1, int(limit_expiry_bars))]):
            candidate_open = float(candidate_candle.open)
            low, high = float(candidate_candle.low), float(candidate_candle.high)
            marketable = candidate_open <= planned_entry if direction == "LONG" else candidate_open >= planned_entry
            touched = low <= planned_entry if direction == "LONG" else high >= planned_entry
            at_open = candidate_open == planned_entry
            if verified_limit:
                if marketable and not at_open:
                    # The open was already through the published level. A
                    # coarser candle alone cannot prove the entry order.
                    if execution_diagnostics is not None:
                        execution_diagnostics["reason"] = "LIMIT_LEVEL_SKIPPED"
                    return None
                if not low <= planned_entry <= high:
                    if execution_timeframe == "5m" and break_lost(
                        direction, candidate_candle.close, (candidate.get("killzone") or {}).get("break_price")
                    ):
                        if execution_diagnostics is not None:
                            execution_diagnostics["reason"] = "KILLZONE_5M_STRUCTURE_BREAK_LOST"
                        return None
                    continue
                exit_touched = (low <= stop or high >= targets[0] if direction == "LONG"
                                else high >= stop or low <= targets[0])
                if not at_open and exit_touched:
                    if execution_diagnostics is not None:
                        execution_diagnostics["reason"] = "LIMIT_ENTRY_EXIT_ORDER_UNVERIFIED"
                    return None
            if marketable and not verified_limit:
                fill_index = candidate_index
                fill_candle = candidate_candle
                fill_open = candidate_open
                entry = fill_open
                entry_type = "MARKETABLE_LIMIT"
                simulation_start_offset = candidate_index
                simulation_candles = future_candles[candidate_index:candidate_index + max_bars]
                simulation_horizon = max_bars
                break
            if touched:
                fill_index = candidate_index
                fill_candle = candidate_candle
                fill_open = candidate_open
                entry = planned_entry
                entry_type = "LIMIT"
                fill_stop_hit = (float(fill_candle.low) <= stop) if direction == "LONG" else (float(fill_candle.high) >= stop)
                if verified_limit and at_open:
                    simulation_start_offset = candidate_index
                    simulation_candles = future_candles[candidate_index:candidate_index + max_bars]
                    simulation_horizon = max_bars
                elif fill_stop_hit:
                    simulation_start_offset = candidate_index
                    simulation_candles = future_candles[candidate_index:candidate_index + 1]
                    simulation_horizon = 1
                else:
                    simulation_start_offset = candidate_index + 1
                    simulation_candles = future_candles[candidate_index + 1:candidate_index + max_bars]
                    simulation_horizon = max(1, max_bars - 1)
                break
            if verified_limit:
                continue
            fallback_ok, _, _ = market_fallback_check(
                candidate_open, planned_entry, stop, targets[0], direction,
                {"atr": candidate.get("atr")}, maker_fee_rate=maker_fee,
                taker_fee_rate=taker_fee, spread_rate=spread_rate, slippage_rate=slippage_rate,
            )
            if fallback_ok:
                fill_index = candidate_index
                fill_candle = candidate_candle
                fill_open = candidate_open
                entry = fill_open
                entry_type = "MARKET_FALLBACK"
                simulation_start_offset = candidate_index
                simulation_candles = future_candles[candidate_index:candidate_index + max_bars]
                simulation_horizon = max_bars
                break
            target_already_hit = any(
                (float(candidate_candle.high) >= target if direction == "LONG" else float(candidate_candle.low) <= target)
                for target in targets
            )
            if target_already_hit:
                rebased, _ = rebase_remaining_targets(
                    plan_state, direction, candidate_candle, tp_weights=tp_weights,
                    maker_fee_rate=maker_fee, taker_fee_rate=taker_fee,
                    spread_rate=spread_rate, slippage_rate=slippage_rate,
                )
                if not rebased:
                    return None
                targets = [float(plan_state[key]) for key in ("tp1", "tp2", "tp3") if plan_state.get(key) is not None]
                tp_weights = plan_state["target_rebased_weights"]
                if not targets:
                    return None
        if fill_index is None:
            return None
    elif planned_type == "MARKET":
        fill_index = 0
        fill_candle = future_candles[0]
        fill_open = float(fill_candle.open)
        entry = fill_open
        entry_type = "MARKET"
        if not market_entry_risk_valid(
            direction, planned_entry, fill_open, stop, targets[0],
            {"maker_fee_rate": maker_fee, "taker_fee_rate": taker_fee,
             "spread_rate": spread_rate, "slippage_rate": slippage_rate},
        ):
            return None
        simulation_start_offset = 0
        simulation_candles = future_candles[:max_bars]
        simulation_horizon = max_bars
    else:
        return None

    if direction == "LONG":
        if not stop < entry < targets[0] or any(a >= b for a, b in zip(targets, targets[1:])):
            return None
    else:
        if not targets[0] < entry < stop or any(a <= b for a, b in zip(targets, targets[1:])):
            return None
    risk = entry - stop if direction == "LONG" else stop - entry
    if risk <= 0 or not simulation_candles:
        return None

    break_level = None
    if research_killzone_close_exit and execution_timeframe == "5m" and candidate.get("model_id"):
        break_level = (candidate.get("killzone") or {}).get("break_price")
        if not isinstance(break_level, (int, float)) or not math.isfinite(break_level) or break_level <= 0:
            break_level = None
    outcome = simulate_trade_partial(
        entry=entry, stop_loss=stop, targets=targets,
        future_candles=simulation_candles, direction=direction,
        tp_weights=tp_weights, max_holding_bars=simulation_horizon,
        break_even_target=2,
        exit_on_structure_close=break_level,
        # An intrabar fill excludes that candle's high and low, but its
        # close is observable before the next bar opens.
        exit_at_first_open=(break_level is not None and simulation_start_offset == fill_index + 1
                            and break_lost(direction, fill_candle.close, break_level)),
    )
    if outcome.get("result") == "OPEN" or outcome.get("exit_offset") is None:
        return None
    full_exit_index = simulation_start_offset + int(outcome["exit_offset"])
    if full_exit_index >= len(future_candles):
        return None
    closed_candle = future_candles[full_exit_index]
    exit_price = float(outcome["exit_price"])
    gross_r = float(outcome["net_rr"])
    cost_parts = realized_trade_cost(
        entry_price=entry, exit_price=exit_price, entry_type=entry_type,
        exit_reason=outcome.get("exit_reason"), targets=targets,
        reached_levels=outcome.get("levels") or [], tp_weights=tp_weights,
        partial_exits=True, maker_fee_rate=maker_fee, taker_fee_rate=taker_fee,
        spread_rate=spread_rate, slippage_rate=slippage_rate,
    )
    trading_cost_r = float(cost_parts["total"]) / risk
    entry_time_ms = int(fill_candle.time)
    structural_exit = outcome.get("exit_reason") == "KILLZONE_STRUCTURE_EXIT"
    exit_time_ms = int(closed_candle.time) if structural_exit else _closed_at(closed_candle, execution_timeframe)
    funding = adverse_funding_cost_r(
        direction, entry, risk, entry_time_ms, exit_time_ms,
        candles=future_candles[:full_exit_index + 1],
        funding_records=funding_events, timeframe_ms=TF_PERIOD_MS[execution_timeframe],
        position_reductions=[(_closed_at(simulation_candles[offset], execution_timeframe), weight)
                             for offset, weight in outcome.get("position_reductions", ())],
    )
    funding_pnl = funding["funding_pnl_r"]
    cost_r = trading_cost_r + funding["funding_cost_r"]
    net_r = gross_r - cost_r
    weight_label = "-".join(str(round(float(tp_weights.get("tp" + str(i), 0.0)), 2)) for i in (1, 2, 3))
    return {
        "gross_r": round(gross_r, 8), "trading_cost_r": round(trading_cost_r, 8),
        "funding_pnl_r": round(funding_pnl, 8), "funding_cost_r": funding["funding_cost_r"],
        "funding_events_charged": funding["charged_events"],
        "cost_r": round(cost_r, 8), "net_r": round(net_r, 8),
        "entry": entry, "entry_type": entry_type,
        "stop_loss": stop, "average_exit": outcome.get("average_exit"),
        "direction": direction, "trade_model_id": candidate.get("trade_model_id") or candidate.get("model_id") or candidate.get("strategy_id"),
        "planned_entry": planned_entry, "targets": list(targets),
        "structure_break_price": (candidate.get("killzone") or {}).get("break_price"),
        "target_levels_hit": list(outcome.get("levels") or []),
        "target_rebased_after_pre_fill_touch": bool(plan_state.get("target_rebased_after_pre_fill_touch")),
        "exit_reason": outcome.get("exit_reason"),
        "fill_time_ms": entry_time_ms, "fill_offset": fill_index,
        "bars_held": full_exit_index - fill_index + 1,
        "bars_until_exit": full_exit_index + 1, "closed_at_ms": exit_time_ms,
        "cost_model_id": (
            f"shared_fill_partial{weight_label}_maker{maker_fee:.6f}_taker{taker_fee:.6f}_"
            f"spread{spread_rate:.6f}_slip{slippage_rate:.6f}_adverse_funding_v5_open_size_be_tp2"
            + ("_published_limit" if verified_limit else "")
            + ("_research_killzone_close_exit" if research_killzone_close_exit else "")
        ),
    }


def _summarize(rows):
    values = [float(item["net_r"]) for item in rows]
    winners = [value for value in values if value > 0]
    losers = [-value for value in values if value < 0]
    count = len(values)
    balance = peak = drawdown = 0.0
    for value in values:
        balance += value
        peak = max(peak, balance)
        drawdown = max(drawdown, peak - balance)
    return {
        "trades": count,
        "full_stop_count": sum(row.get("exit_reason") == "STOP" for row in rows),
        "partial_stop_count": sum(row.get("exit_reason") == "TRAILING_STOP" for row in rows),
        "win_rate_pct": round(100.0 * len(winners) / count, 2) if count else 0.0,
        "net_expectancy_r": round(sum(values) / count, 4) if count else 0.0,
        "net_profit_factor": round(sum(winners) / sum(losers), 4) if losers else (999.0 if winners else 0.0),
        "net_r": round(sum(values), 4),
        "max_drawdown_r": round(drawdown, 4),
        "average_cost_r": round(sum(float(item["cost_r"]) for item in rows) / count, 4) if count else 0.0,
    }


def _replay_selected(candidate, history, index, *, max_bars, limit_expiry_bars, verified_limit=True, **costs):
    """Simulate from the first future bar, keeping time budgets equal across TFs."""
    bars = history["15m"]
    if micro := history.get("5m"):
        decision = _closed_at(bars[index], "15m")
        first = bisect_left(micro, decision, key=lambda bar: bar.time)
        future = micro[first:first + (max_bars + limit_expiry_bars) * 3]
        if (not future or future[0].time != decision
                or any(b.time - a.time != 300_000 for a, b in zip(future, future[1:]))):
            return None
        return simulate_candidate(candidate, future, max_bars=max_bars * 3,
                                  limit_expiry_bars=limit_expiry_bars * 3,
                                  signal_candle=bars[index], execution_timeframe="5m",
                                  verified_limit=verified_limit, **costs)
    if candidate.get("model_id"):
        return None
    future = bars[index + 1:index + 1 + max_bars + limit_expiry_bars]
    return simulate_candidate(candidate, future, max_bars=max_bars,
                              limit_expiry_bars=limit_expiry_bars, signal_candle=bars[index],
                              verified_limit=verified_limit, **costs)



def _trade_clock(row):
    """Require the full signal/fill/close chronology for validation cohorts."""
    values = (row.get("signal_time_ms", row.get("decision_ms")),
              row.get("fill_time_ms"), row.get("closed_at_ms"))
    if any(isinstance(x, bool) or not isinstance(x, int) or x <= 0 for x in values):
        return None
    signal, fill, closed = values
    return values if signal <= fill <= closed else None


def _validation_split(row, cutoff):
    clock = _trade_clock(row)
    if clock is None:
        return "purged"
    signal, _, closed = clock
    if closed < cutoff:
        return "is"
    if signal >= cutoff:
        return "oos"
    return "purged"


def _walk_forward_summary(rows, start_ms, end_ms, folds=5):
    """Chronological cohorts, purged at boundaries; not a refit experiment."""
    span = max(0, int(end_ms) - int(start_ms))
    if span <= 0 or folds < 2:
        return []
    test_width = span / (folds + 1)
    output = []
    for fold_index in range(folds):
        test_start = int(start_ms + test_width * (fold_index + 1))
        test_end = int(start_ms + test_width * (fold_index + 2))
        train, test, purged = [], [], 0
        for row in rows:
            clock = _trade_clock(row)
            if clock is None:
                purged += 1
                continue
            signal, _, closed = clock
            if signal < start_ms or signal >= test_end:
                continue
            split = _validation_split(row, test_start)
            if split == "is":
                train.append(row)
            elif split == "oos" and closed < test_end:
                test.append(row)
            else:
                purged += 1
        output.append({
            "fold": fold_index + 1,
            "train_start_ms": int(start_ms), "train_end_ms": test_start,
            "test_start_ms": test_start, "test_end_ms": test_end,
            "train": _summarize(train), "test": _summarize(test),
            "purged_trades": purged,
            "scope": "FIXED_RULE_CHRONOLOGICAL_COHORTS_NO_REFIT",
        })
    return output


STRATEGY_IDS = (
    "trend_pullback", "volatility_breakout", "mean_reversion",
    "orderflow_momentum", "smc",
)


def _empty_pipeline_metrics():
    return {
        "analysis_snapshots": 0,
        "raw_setups": 0,
        "common_filter_passed": 0,
        "common_filter_rejected": 0,
        "selected": 0,
        "status_counts": {},
        "rejection_stage_counts": {},
        "rejection_reason_counts": {},
    }


def _accumulate_pipeline_metrics(metrics_by_strategy, report):
    """Count every strategy's generator/filter/selection exposure per snapshot."""
    diagnostics = report.get("diagnostics") if isinstance(report, dict) else None
    rows = diagnostics.get("strategies") if isinstance(diagnostics, dict) else None
    if not isinstance(rows, list):
        return

    for row in rows:
        if not isinstance(row, dict):
            continue
        strategy_id = row.get("strategy_id")
        if strategy_id not in metrics_by_strategy:
            continue
        metrics = metrics_by_strategy[strategy_id]
        metrics["analysis_snapshots"] += 1
        status = str(row.get("status") or "UNKNOWN")
        statuses = metrics["status_counts"]
        statuses[status] = statuses.get(status, 0) + 1

        # The live report changes raw candidates' status after filtering and
        # selection. These terminal statuses preserve the original pipeline
        # stage without relying on mutable candidate objects.
        if status in {"BLOCKED_COMMON_FILTER", "SELECTED", "FILTERED_NOT_SELECTED"}:
            metrics["raw_setups"] += 1
        if status in {"SELECTED", "FILTERED_NOT_SELECTED"}:
            metrics["common_filter_passed"] += 1
        elif status == "BLOCKED_COMMON_FILTER":
            metrics["common_filter_rejected"] += 1
        if row.get("selected") is True or status == "SELECTED":
            metrics["selected"] += 1

        stage = row.get("rejection_stage")
        if stage:
            stage = str(stage)
            stages = metrics["rejection_stage_counts"]
            stages[stage] = stages.get(stage, 0) + 1
        reasons = row.get("rejection_reasons") or []
        if not reasons and row.get("reason"):
            reasons = [row["reason"]]
        for reason in reasons:
            key = str(reason)
            counts = metrics["rejection_reason_counts"]
            counts[key] = counts.get(key, 0) + 1


def _validate_killzone_replay_coverage(history, symbol, first_decision_ms, final_close_ms):
    """Require real continuous 5m warmup and execution data for a Killzone run."""
    five = TF_PERIOD_MS["5m"]
    start = first_decision_ms - 96 * five
    expected = tuple(range(start, final_close_ms, five))
    observed = tuple(bar.time for bar in (history.get("5m") or [])
                     if start <= bar.time < final_close_ms)
    if not expected or observed != expected:
        raise RuntimeError(
            f"{symbol}: Killzone replay için kesintisiz 5m geçmişi yetersiz "
            f"({len(observed)}/{len(expected)} mum). Daha kısa bir dönem veya "
            "eksiksiz 5m arşivi kullanın; Killzone kapalı koşu bunun yerine geçmez."
        )


def run_seven_strategy_backtest(symbol, days=30, step=1, max_holding_bars=32,
                                limit_expiry_bars=8, maker_fee=0.0002, taker_fee=0.0005,
                                spread_rate=0.0002, slippage_rate=0.0003,
                                persist_outcomes=False, research_killzone_close_exit=False):
    if research_killzone_close_exit and persist_outcomes:
        raise ValueError("Research Killzone exits cannot be persisted to the live learning journal.")
    _disable_backtest_live_features()
    if research_killzone_close_exit and not Config.KILLZONE_ENABLED:
        raise ValueError("Research Killzone exits require Killzone enabled.")
    now_ms = int(time.time() * 1000)
    try:
        listing_time_ms = _market_listing_time_ms(symbol)
    except RuntimeError as exc:
        listing_time_ms = None
        logging.warning(
            "%s listing tarihi doğrulanamadı; istenen geçmişin tamamı zorunlu: %s",
            symbol, exc,
        )
    history = load_historical(symbol, days=days, now_ms=now_ms, listing_time_ms=listing_time_ms,
                              include_contract_tick=True)
    _validate_backtest_history(history, symbol)
    _validate_backtest_coverage(
        history, symbol, days, now_ms, listing_time_ms=listing_time_ms
    )
    attach_historical_smt_universe(history, days, now_ms)
    candles = history.get("15m") or []
    if len(candles) < 320:
        raise RuntimeError(f"{symbol}: yetersiz 15m warmup ({len(candles)} mum).")
    derivatives = load_historical_derivatives(
        symbol, int(candles[0].time), int(candles[-1].time) + ENTRY_TIMEFRAME_MS
    )
    history.update(derivatives)
    history["replay_execution_costs"] = {
        "maker_fee_rate": maker_fee, "taker_fee_rate": taker_fee,
        "spread_rate": spread_rate, "slippage_rate": slippage_rate,
    }
    # Split only the actually evaluable interval. This avoids pretending that
    # a provider-limited 1,000-candle history covers the full requested horizon.
    evaluation_start = max(now_ms - int(days * 86_400_000), _closed_at(candles[300], "15m"))
    evaluation_end = _closed_at(candles[-2], "15m")
    if evaluation_end <= evaluation_start:
        raise RuntimeError(f"{symbol}: IS/OOS için yeterli değerlendirme aralığı yok.")
    if Config.KILLZONE_ENABLED:
        # Match the replay's stepped indices, not a rounded wall-clock start.
        first = next((index for index in range(300, len(candles)-1, max(1, int(step)))
                      if _closed_at(candles[index], "15m") >= evaluation_start), None)
        if first is None:
            raise RuntimeError(f"{symbol}: Killzone replay için değerlendirilebilir mum yok.")
        _validate_killzone_replay_coverage(
            history, symbol, _closed_at(candles[first], "15m"), _closed_at(candles[-1], "15m"),
        )
    is_cutoff = evaluation_start + int((evaluation_end - evaluation_start) * 0.70)

    engine = AtlasEngine()
    journal = StrategyOutcomeJournal()
    revision = journal.current_revision()
    replay_fingerprint = "|".join(map(str, (
        symbol, days, step, max_holding_bars, limit_expiry_bars, maker_fee, taker_fee,
        spread_rate, slippage_rate, revision, evaluation_start, is_cutoff,
        history.get("tick_size"), Config.KILLZONE_ENABLED,
    )))
    run_id = hashlib.sha256(replay_fingerprint.encode("utf-8")).hexdigest()
    run_created_at_ms = int(time.time() * 1000)
    funding_available = (history.get("derivatives_data_quality") or {}).get("funding") == "HISTORICAL"
    persistence_enabled = bool(persist_outcomes and funding_available)
    persistence_block_reason = None
    if persist_outcomes and not funding_available:
        persistence_block_reason = "Historical funding series unavailable; cost-complete outcomes were not persisted."
    all_outcomes = defaultdict(list)
    pipeline_metrics = {strategy_id: _empty_pipeline_metrics() for strategy_id in STRATEGY_IDS}
    active_until = -1
    unresolved_execution = defaultdict(int)
    calls = 0
    for index in range(300, len(candles) - 1, max(1, int(step))):
        decision_ms = _closed_at(candles[index], "15m")
        if decision_ms < evaluation_start:
            continue
        snapshot = _snapshot_at(history, index)
        try:
            analysis_result = engine.analyze(snapshot)
        except Exception:
            # A failed market snapshot produces no strategy candidate.
            analysis_result = None
        report = (
            analysis_result.get("strategy_lab")
            if isinstance(analysis_result, dict)
            else None
        )
        if not isinstance(report, dict):
            calls += 1
            continue
        calls += 1
        _accumulate_pipeline_metrics(pipeline_metrics, report)
        # Replay only the one setup that passed the same common filter and
        # single-decision selector used by live analysis. Never open seven
        # simultaneous strategy trades from one market snapshot.
        candidate = report.get("selected")
        if not isinstance(candidate, dict) or decision_ms <= active_until:
            continue
        strategy_id = candidate["strategy_id"]
        execution_diagnostics = {}
        outcome = _replay_selected(
            candidate, history, index, execution_diagnostics=execution_diagnostics,
            maker_fee=maker_fee, taker_fee=taker_fee,
            spread_rate=spread_rate, slippage_rate=slippage_rate,
            max_bars=max_holding_bars,
            limit_expiry_bars=limit_expiry_bars,
            funding_events=history.get("funding_records") or [],
            research_killzone_close_exit=research_killzone_close_exit,
        )
        if outcome is None:
            if reason := execution_diagnostics.get("reason"):
                unresolved_execution[reason] += 1
            continue
        fill_time = int(outcome["fill_time_ms"])
        split = _validation_split(dict(outcome, signal_time_ms=decision_ms), is_cutoff)
        active_until = int(outcome["closed_at_ms"])
        record = {
            **outcome,
            "strategy_id": strategy_id,
            "symbol": symbol,
            "split": split,
            "signal_time_ms": decision_ms,
            "regime": (report.get("regime") or {}).get("label", "UNKNOWN"),
        }
        all_outcomes[strategy_id].append(record)
        if persistence_enabled and split != "purged":
            trade_id = f"{run_id}|{strategy_id}|{fill_time}"
            journal.record_outcome(
                strategy_id=strategy_id,
                trade_id=trade_id,
                run_id=run_id,
                run_created_at_ms=run_created_at_ms,
                split=split,
                net_r=outcome["net_r"],
                gross_r=outcome["gross_r"],
                cost_r=outcome["cost_r"],
                funding_pnl_r=outcome["funding_pnl_r"],
                cost_model_id=outcome["cost_model_id"],
                closed_at_ms=outcome["closed_at_ms"],
                costs_included=True,
                symbol=symbol,
                source_revision=revision,
                regime=record["regime"],
                exit_reason=outcome["exit_reason"],
            )

    results = {}
    for strategy_id in STRATEGY_IDS:
        rows = all_outcomes.get(strategy_id, [])
        results[strategy_id] = {
            "IS": _summarize([item for item in rows if item["split"] == "is"]),
            "OOS": _summarize([item for item in rows if item["split"] == "oos"]),
            "all": _summarize(rows),
            "purged": _summarize([item for item in rows if item["split"] == "purged"]),
            "trades": rows,
            "pipeline": {
                **pipeline_metrics[strategy_id],
                "realized_trades": len(rows),
                "trade_sample_scope": "ONLY_WHEN_THIS_STRATEGY_WON_THE_SHARED_SINGLE_SETUP_SELECTION",
            },
            "walk_forward": _walk_forward_summary(rows, evaluation_start, evaluation_end),
        }
    return {
        "symbol": symbol,
        "days": days,
        "effective_days": round((evaluation_end - evaluation_start) / 86_400_000, 2),
        "analysis_calls": calls,
        "evaluation_start_ms": evaluation_start,
        "research_killzone_close_exit": research_killzone_close_exit,
        "is_cutoff_ms": is_cutoff,
        "results": results,
        "pipeline_diagnostics": {
            "strategies": {key: value for key, value in pipeline_metrics.items()},
            "selection_policy": "one selected setup per market snapshot; only selected setups are replayed",
            "interpretation_warning": (
                "Per-strategy realized trade metrics are conditional on winning the shared selector. "
                "They are not independent counterfactual strategy backtests and must not be compared "
                "as unbiased standalone strategy profitability."
            ),
        },
        "unresolved_execution": dict(unresolved_execution),
        "performance_records": journal.performance_snapshot(
            symbol=symbol,
            source_revision=revision,
            run_id=run_id,
        ),
        "derivatives_data_quality": history.get("derivatives_data_quality") or {},
        "tick_size": history.get("tick_size"),
        "microstructure_archive": "LOCAL_TIMESTAMPED_ARCHIVE_ONLY",
        "persistence_enabled": persistence_enabled,
        "persistence_block_reason": persistence_block_reason,
        "historical_data_limitations": [
            "Walk-forward reports fixed-rule chronological cohorts, purges trades crossing fold boundaries, and does not refit or auto-tune parameters.",
            "Funding costs are applied only at historical settlement timestamps returned by the exchange; if funding history is unavailable, outcomes must not be treated as fully cost-complete.",
            "Order-flow replay requires previously archived timestamped order-book/trade snapshots. No historical book is fabricated or backfilled.",
            "Liquidation-pressure specialist is evidence-only; historical OI/funding proxy is not an exchange liquidation-event feed.",
            "Fees, spread and slippage remain configurable execution assumptions, not actual exchange fills.",
            ("Gate contract price tick uses current metadata as a proxy; historical precision changes are not available."
             if history.get("tick_size") else "Gate tick metadata unavailable; historical execution precision is unverified."),
        ],
    }


def compare_killzone_cached(symbol, *, samples, step, max_holding_bars, limit_expiry_bars, cache_dir=None):
    """Compare both flag settings against the same cached Gate.io OHLCV."""
    import resource
    from pathlib import Path
    from statistics import median

    import backtest
    from strategies.smc.killzone_models import MODEL_NAMES
    from config import Config
    from gateio_futures import request_metrics
    from killzone_engine import KillZoneEngine
    from motor_ablation import _sample_indices

    _disable_backtest_live_features()
    now_ms = int(time.time() * 1000)
    previous_cache = backtest.CACHE_DIR
    try:
        if cache_dir is not None:
            backtest.CACHE_DIR = cache_dir
        history = {tf: backtest._load_cached_candles(symbol, tf, 0, now_ms) or [] for tf in TF_PERIOD_MS}
    finally:
        backtest.CACHE_DIR = previous_cache
    history["symbol"] = symbol
    bars = history["15m"]
    horizon = max_holding_bars + limit_expiry_bars
    last = len(bars) - 1 - horizon
    indices = _sample_indices(last, samples, step=step, warmup=299)
    if len(indices) < 2 or not all(history[tf] for tf in ("1w", "1d", "4h", "15m", "5m")):
        raise RuntimeError(f"{symbol}: karşılaştırma için Gate.io mum geçmişi yetersiz")
    start, end = _closed_at(bars[indices[0]], "15m"), _closed_at(bars[indices[-1] + horizon], "15m")
    cutoff = start + int((end - start) * 0.7)
    timings, variants = {}, {}
    initial_flag = Config.KILLZONE_ENABLED

    def rss():
        status = Path("/proc/self/status")
        if not status.exists():
            return None
        return next((int(line.split()[1]) for line in status.read_text().splitlines()
                     if line.startswith("VmRSS:")), None)

    try:
        # Use one calendar for reporting strata even when analysis has the motor disabled.
        Config.KILLZONE_ENABLED = True
        calendar = KillZoneEngine()
        zones = {}
        for index in indices:
            context = calendar.detect(_closed_at(bars[index], "15m"))
            zones[index] = context["zone"] if context["active"] else context["silver"] or "OFF_SESSION"
        for enabled in (False, True):
            Config.KILLZONE_ENABLED = enabled
            engine = AtlasEngine()
            windows, cpu_windows = [], []
            trades, setup_counts = [], defaultdict(int)
            session_counts = defaultdict(int)
            model_funnel = {model: dict(opportunities=0, raw_setups=0, confirmed_5m=0,
                                        selected=0, rejected={}) for model in MODEL_NAMES}
            regimes = defaultdict(int)
            errors, busy_until = 0, -1
            unresolved_execution = defaultdict(int)
            request_before = request_metrics().count
            rss_before = rss()
            for index in indices:
                decision_ms = _closed_at(bars[index], "15m")
                snapshot = _snapshot_at(history, index)
                started = time.perf_counter()
                cpu_started = time.process_time()
                try:
                    result = engine.analyze(snapshot, track_signal=False)
                except (ValueError, RuntimeError) as exc:
                    errors += 1
                    logging.warning("Killzone replay skipped %s at %s: %s", symbol, index, exc)
                    continue
                finally:
                    windows.append((time.perf_counter() - started) * 1000)
                    cpu_windows.append((time.process_time() - cpu_started) * 1000)
                report = result.get("strategy_lab") or {}
                regime = (report.get("regime") or {}).get("label") or "UNKNOWN"
                regimes[regime] += 1
                for model in (report.get("diagnostics") or {}).get("killzone_models") or []:
                    counts = model_funnel[model["model_id"]]
                    counts["opportunities"] += 1
                    counts["raw_setups"] += int(model.get("raw", False))
                    counts["confirmed_5m"] += int(model.get("verified", False))
                    counts["selected"] += int(bool(model.get("selected")))
                    if model.get("reason") and model["status"] != "FILTERED_NOT_SELECTED":
                        reason = model["reason"].split(" (net RR=", 1)[0]
                        rejected = counts["rejected"]
                        rejected[reason] = rejected.get(reason, 0) + 1
                selected = report.get("selected")
                if not selected:
                    continue
                zone, model = zones[index], selected.get("model_id") or "NATIVE"
                split = "IS" if decision_ms < cutoff else "OOS"
                setup_counts[split] += 1
                session_counts[zone] += 1
                if decision_ms <= busy_until:
                    continue
                execution_diagnostics = {}
                trade = _replay_selected(selected, history, index, execution_diagnostics=execution_diagnostics,
                                         max_bars=max_holding_bars, limit_expiry_bars=limit_expiry_bars)
                if reason := execution_diagnostics.get("reason"):
                    unresolved_execution[reason] += 1
                if trade:
                    busy_until = int(trade["closed_at_ms"])
                    trade_split = _validation_split(dict(trade, signal_time_ms=decision_ms), cutoff).upper()
                    trades.append(dict(trade, signal_time_ms=decision_ms, session=zone,
                                       model=model, split=trade_split, regime=regime))

            label = "on" if enabled else "off"
            timings[label] = {
                "analysis_calls": len(indices), "failures": errors,
                "analysis_total_ms": round(sum(windows), 2), "analysis_median_ms": round(median(windows), 2),
                "analysis_cpu_median_ms": round(median(cpu_windows), 2),
                "api_requests": request_metrics().count - request_before,
                "rss_before_kib": rss_before, "rss_after_kib": rss(),
                "process_peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            }
            variants[label] = {
                "all": {"setups": sum(setup_counts.values()), **_summarize(trades)},
                "purged": _summarize([item for item in trades if item["split"] == "PURGED"]),
                **{split: {"setups": setup_counts[split], **_summarize([item for item in trades if item["split"] == split])}
                   for split in ("IS", "OOS")},
                "by_session": {zone: {"setups": count, **_summarize([item for item in trades if item["session"] == zone])}
                               for zone, count in sorted(session_counts.items())},
                "killzone_models": {
                    model: {"analyses": len(indices) - errors if enabled else 0,
                            **counts, **_summarize([item for item in trades if item["model"] == model])}
                    for model, counts in model_funnel.items()
                },
                "analysis_by_regime": dict(regimes),
                "unresolved_execution": dict(unresolved_execution),
                "outside_session": {"setups": session_counts["OFF_SESSION"],
                                    **_summarize([item for item in trades if item["session"] == "OFF_SESSION"])},
                "walk_forward": _walk_forward_summary(trades, start, end),
            }
    finally:
        Config.KILLZONE_ENABLED = initial_flag
    return {"symbol": symbol, "provider": "Gate.io cached OHLCV", "decision_samples": len(indices),
            "start_ms": start, "end_ms": end, "timing": timings, "results": variants,
            "coverage": "Cached 5m/15m/1h/4h/1d/1w; historical order flow, funding and peer market data "
                        "are not provided by this comparison. Small samples do not establish profitability."}


def main():
    parser = argparse.ArgumentParser(description="Atlas SMC işlem modelleri tarihsel replay")
    parser.add_argument("--symbol", default="BTC/USDT:USDT")
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--step", type=int, default=1, help="Her kaç 15m mumda bir analiz")
    parser.add_argument("--max-holding-bars", type=int, default=32)
    parser.add_argument("--limit-expiry-bars", type=int, default=8)
    parser.add_argument("--compare-killzone-cached", type=int, metavar="SAMPLES")
    parser.add_argument("--cache-dir", help="Gate.io mum önbelleği (Killzone karşılaştırması)")
    parser.add_argument("--research-killzone-close-exit", action="store_true",
                        help="Yalnız replay: 5m kırılımı kaybolursa sonraki 5m açılışında çık")
    parser.add_argument("--persist", action="store_true", help="Doğrulanmış maliyet modeliyle IS/OOS sonuçlarını performans günlüğüne yaz")
    args = parser.parse_args()
    if args.days <= 0 or args.step <= 0 or args.max_holding_bars <= 0 or args.limit_expiry_bars <= 0:
        parser.error("--days, --step, --max-holding-bars ve --limit-expiry-bars pozitif olmalı")
    if args.research_killzone_close_exit and (args.persist or args.compare_killzone_cached is not None):
        parser.error("Araştırma çıkışı canlı günlüğe yazılamaz; cache karşılaştırmasıyla birleştirilemez")
    if args.compare_killzone_cached is not None:
        if args.compare_killzone_cached < 2 or args.persist:
            parser.error("Killzone karşılaştırması için en az 2 örnek gerekir ve sonuçlar günlüğe yazılmaz")
        report = compare_killzone_cached(
            args.symbol, samples=args.compare_killzone_cached,
            step=None if args.step == 1 else args.step,
            max_holding_bars=args.max_holding_bars, limit_expiry_bars=args.limit_expiry_bars,
            cache_dir=args.cache_dir,
        )
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return
    report = run_seven_strategy_backtest(
        args.symbol, days=args.days, step=args.step,
        max_holding_bars=args.max_holding_bars,
        limit_expiry_bars=args.limit_expiry_bars,
        persist_outcomes=args.persist,
        research_killzone_close_exit=args.research_killzone_close_exit,
    )
    print(
        f"SMC MODEL BACKTEST | {report['symbol']} | istenen={report['days']} gün | "
        f"gerçekleşen={report['effective_days']} gün | analiz={report['analysis_calls']}"
    )
    print("İLK SL: TP almadan stop | TP+SL: kısmi TP sonrası stop")
    print("purged: dönem sınırını aşan veya zaman kanıtı eksik işlem; IS/OOS ve öğrenme dışında.")
    print(f"{'STRATEJİ':<24} {'BÖLÜM':<5} {'İŞLEM':>6} {'İLK SL':>6} {'TP+SL':>6} "
          f"{'WR':>8} {'PF':>8} {'EXP R':>9} {'NET R':>9}")
    for strategy_id, payload in report["results"].items():
        for split in ("IS", "OOS", "purged"):
            item = payload[split]
            print(
                f"{strategy_id:<24} {split:<5} {item['trades']:>6} "
                f"{item['full_stop_count']:>6} {item['partial_stop_count']:>6} "
                f"{item['win_rate_pct']:>7.2f}% {item['net_profit_factor']:>8.3f} "
                f"{item['net_expectancy_r']:>9.4f} {item['net_r']:>9.3f}"
            )
    if report.get("persistence_block_reason"):
        print(f"KAYIT ENGELLENDİ | {report['persistence_block_reason']}")
    print("PIPELINE DIAGNOSTICS | strateji bazında setup ve filtre akışı")
    for strategy_id, payload in report["results"].items():
        pipeline = payload["pipeline"]
        statuses = ", ".join(
            f"{status}={count}"
            for status, count in sorted(pipeline["status_counts"].items())
        ) or "durum kaydı yok"
        print(
            f"  {strategy_id}: analiz={pipeline['analysis_snapshots']} "
            f"raw={pipeline['raw_setups']} filtre_geçti={pipeline['common_filter_passed']} "
            f"filtre_red={pipeline['common_filter_rejected']} "
            f"seçildi={pipeline['selected']} | {statuses}"
        )
    for strategy_id, payload in report["results"].items():
        print(f"WALK-FORWARD | {strategy_id}")
        for fold in payload["walk_forward"]:
            test = fold["test"]
            print(
                f"  Fold {fold['fold']}: test={test['trades']} işlem "
                f"EXP={test['net_expectancy_r']:.4f}R PF={test['net_profit_factor']:.3f} "
                f"dışlanan={fold['purged_trades']}"
            )
    for note in report["historical_data_limitations"]:
        print(f"VERİ SINIRI | {note}")


if __name__ == "__main__":
    main()
