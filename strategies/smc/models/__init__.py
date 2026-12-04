"""SMC owns setup generation; models retain their own rules and identifiers."""

MODEL_IDS = ("trend_pullback", "volatility_breakout", "mean_reversion", "orderflow_momentum", "smc")


def setup_models(*, trend, breakout, reversion, orderflow, native):
    """Bind the SMC model graph in stable evaluation order."""
    return dict(zip(MODEL_IDS, (trend, breakout, reversion, orderflow, native), strict=True))
