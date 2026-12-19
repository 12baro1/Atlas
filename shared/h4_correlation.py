"""Correlation of aligned closed H4 returns, shared by runtime and replay."""
import math


def correlations(source, now_ms):
    """Input maps symbols to candle opening timestamps (ms) and closed prices."""
    period = 4 * 3_600_000
    returns = {}
    for symbol, prices in source.items():
        if not prices or now_ms - max(prices) > 8 * 3_600_000:
            continue
        values = {stamp: price / prices[stamp - period] - 1.0
                  for stamp, price in prices.items() if stamp - period in prices}
        if len(values) >= 20:
            returns[symbol] = values
    correlations = {}
    symbols = sorted(returns)
    for i, left in enumerate(symbols):
        for right in symbols[i + 1:]:
            common = sorted(returns[left].keys() & returns[right].keys())
            if len(common) < 20:
                continue
            x = [returns[left][t] for t in common]
            y = [returns[right][t] for t in common]
            avg_x, avg_y = sum(x) / len(x), sum(y) / len(y)
            dx, dy = [v - avg_x for v in x], [v - avg_y for v in y]
            variance = sum(v * v for v in dx) * sum(v * v for v in dy)
            if variance <= 0:
                continue
            corr = sum(a * b for a, b in zip(dx, dy)) / math.sqrt(variance)
            if math.isfinite(corr):
                correlations[frozenset((left, right))] = max(-1.0, min(1.0, corr))
    return correlations
