"""Canonical live roles; historical identifiers remain readable."""
from __future__ import annotations

TRADE_STRATEGY_LABELS = {"smc": "SMC"}
SMC_EVIDENCE_LABELS = {
    "trend_pullback": "Trend Pullback",
    "volatility_breakout": "Volatility Breakout",
    "mean_reversion": "Mean Reversion",
    "orderflow_momentum": "Orderflow Momentum",
    "killzone": "Killzone",
}
SPECIALIST_LABELS = {
    "relative_strength": "Relative Strength",
    "liquidation_cascade": "Liquidation Cascade",
}

TRADE_STRATEGY_IDS = frozenset(TRADE_STRATEGY_LABELS)
HISTORICAL_STRATEGY_IDS = TRADE_STRATEGY_IDS | (frozenset(SMC_EVIDENCE_LABELS) - {"killzone"})
SPECIALIST_IDS = frozenset(SPECIALIST_LABELS)

assert HISTORICAL_STRATEGY_IDS.isdisjoint(SPECIALIST_IDS)
