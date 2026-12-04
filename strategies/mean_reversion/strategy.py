"""Compatibility alias for the SMC-owned setup model."""
import sys
from strategies.smc.models import mean_reversion as _implementation

sys.modules[__name__] = _implementation
