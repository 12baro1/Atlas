# Atlas — Live architecture

Earlier audits of competing models are historical research, not the current
production setup pipeline.

    Gate.io candles / order book / trades / OI / funding
      -> shared market and specialist evidence
      -> Trend Pullback / Volatility Breakout / Mean Reversion / Orderflow / Killzone
           evidence only; no entry, stop, targets or candidate
      -> native SMC (sole setup producer)
      -> shared geometry, cost, risk and net-RR validation
      -> selected native SMC setup or ATLA
      -> validated pool -> explicit virtual tracking

- Native SMC still needs its own valid H4 CHoCH and active OB or FVG. No motor
  can bypass these requirements or substitute its own entry.
- Supporting and opposing directional observations adjust the SMC heuristic
  quality by at most three points, shown in candidate reasoning and used by pool
  ranking. Candle-driven motors share a ±2 budget; order flow has ±1. Each
  family subtracts its strongest opposing observation from its strongest
  supporting observation. Missing evidence has no vote; geometry and risk stay fixed.
- Relative Strength and Liquidation Cascade are read-only specialists.
  OI/funding proxies are not observed exchange liquidation events.
- Optional Killzone reuses closed 15m session context. It requests closed 5m
  data only if a pattern needs verification, and sends a single observation
  per snapshot. Multiple pattern names cannot create extra votes or setups.
- The runtime rejects standalone candidates. Public pool reads do not
  re-propose old model setups. Virtual tracking and history are retained.
- Telegram motors/statistics and terminal reports separate SMC setups from
  evidence availability. Manual follow-up remains opt-in.
- Standard replay follows the current SMC-only execution policy. The prior
  standalone-model paper studies describe frozen older revisions, not
  profitability of the current pipeline.
- Atlas does not place exchange orders. CI does not prove actual fills, VPS
  deployment, market-feed continuity, or future returns.
