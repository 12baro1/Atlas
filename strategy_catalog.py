"""Canonical live Atlas roles.

Only TRADE_STRATEGY_LABELS may create candidates, reach the shared filter,
enter the outcome journal, or be counted as trade strategies.
SPECIALIST_LABELS are read-only market evidence; they never open trades.
"""
from __future__ import annotations

TRADE_STRATEGY_LABELS = {
    "trend_pullback": "Trend Pullback",
    "volatility_breakout": "Volatility Breakout",
    "mean_reversion": "Mean Reversion",
    "orderflow_momentum": "Orderflow Momentum",
    "smc": "SMC",
}

SPECIALIST_LABELS = {
    "relative_strength": "Relative Strength",
    "liquidation_cascade": "Liquidation Cascade",
}

TRADE_STRATEGY_IDS = frozenset(TRADE_STRATEGY_LABELS)  # historical/report compatibility
LIVE_SETUP_STRATEGY_IDS = frozenset({'smc'})
SMC_ADVISORY_MODELS = {key: value for key, value in TRADE_STRATEGY_LABELS.items() if key != 'smc'}
SMC_ADVISORY_MODELS['relative_strength'] = SPECIALIST_LABELS['relative_strength']
SPECIALIST_IDS = frozenset(SPECIALIST_LABELS)

assert TRADE_STRATEGY_IDS.isdisjoint(SPECIALIST_IDS)

# These candidates already passed the shared price/risk checks. A subsequent
# motor veto or entry preflight can still prevent selection.
MOTOR_WAIT_STATUSES = frozenset({"WAIT_NO_MOTOR_SUPPORT", "WAIT_MOTOR_CONFLICT"})
COMMON_FILTER_PASSED = MOTOR_WAIT_STATUSES | {
    "FILTERED_SETUP", "SELECTED", "FILTERED_NOT_SELECTED", "BLOCKED_ENTRY_PREFLIGHT",
}
SETUP_PRODUCED = COMMON_FILTER_PASSED | {"RAW_SETUP", "BLOCKED_COMMON_FILTER"}
