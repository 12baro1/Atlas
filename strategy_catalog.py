"""SMC owns all executable models. Specialists publish analysis only."""
from __future__ import annotations

TRADE_STRATEGY_LABELS = {"smc": "SMC"}
SMC_MODEL_LABELS = {
    "trend_pullback": "Trend Pullback",
    "volatility_breakout": "Volatility Breakout",
    "mean_reversion": "Mean Reversion",
    "orderflow_momentum": "Orderflow Momentum",
    "smc": "Native SMC",
}

SPECIALIST_LABELS = {
    "relative_strength": "Relative Strength",
    "liquidation_cascade": "Liquidation Cascade",
}

TRADE_STRATEGY_IDS = frozenset(TRADE_STRATEGY_LABELS)
SPECIALIST_IDS = frozenset(SPECIALIST_LABELS)

assert TRADE_STRATEGY_IDS.isdisjoint(SPECIALIST_IDS)

KILLZONE_MODEL_NAMES = {
    "SESSION_REVERSAL": "Session Reversal",
    "SESSION_CONTINUATION": "Session Continuation",
    "JUDAS_SWING": "Judas Swing",
    "AMD": "Power of Three / AMD",
    "SESSION_RANGE_BREAKOUT": "Session Range Breakout",
    "LIQUIDITY_SWEEP_RECLAIM": "Liquidity Sweep & Reclaim",
    "VOLATILITY_EXPANSION": "Volatility Expansion",
    "SILVER_BULLET": "ICT Silver Bullet",
}

def model_group(strategy_id, model_id=None):
    """Stable generator bucket for both historical and SMC-family records."""
    return model_id if model_id in SMC_MODEL_LABELS else strategy_id


def setup_group(setup):
    return model_group(setup.get("strategy_id"), setup.get("model_id"))
