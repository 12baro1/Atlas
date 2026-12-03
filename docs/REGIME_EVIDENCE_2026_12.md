# Regime and historical-evidence audit — 2026-12-03

Atlas profitability is **not established**. This patch fixes two decision-consistency defects; it does not claim a positive trading edge or superiority to a human trader.

## Changes

- Preserve `directional_regime` before the legacy HIGH_VOLATILITY label is applied. Mean Reversion's existing opposite-established-trend exclusion now survives volatility expansion. RANGE, TRANSITION and aligned-trend behavior remain supported. Other strategies retain the legacy regime label.
- Require OOS dispersion as well as IS dispersion before awarding the optional historical-performance ranking bonus. Both approximate expectancy lower bounds must clear the configured threshold; negative dispersion/PF and invalid counts fail validation. Legacy evidence without OOS dispersion remains readable but earns no historical bonus. The outcome journal computes the new field from existing records, without a migration.
- No strategy is disabled for lacking historical evidence. Five strategies, two evidence specialists, central risk checks, Killzone rules and TP2 break-even behavior are unchanged. No live order execution is enabled.

The normal-approximation bound (mean minus 1.96 standard errors) is a conservative screening heuristic, not proof: correlated trades, selection bias and repeated optimization remain limitations.

## Paired replay

Baseline: `569b824b20e5b7f9fb090b19bffedccb62fc9c59` (PR #295).
Gate public April 2026 5M candle and funding archives were added to the existing local higher-timeframe archive. Complete hourly aggregates matched the archived 1H data. BNB has a missing 5M candle on April 27 at 09:00 UTC; the decision interval ends before this gap. Data warmup begins April 1.

Both versions used April 12 inclusive through April 27 exclusive UTC, 84 sampled decision instants per symbol (336 total), the same price-step metadata, 15M/real-5M analysis, maker 0.02%, taker 0.05%, spread 0.02%, slippage 0.03%, historical funding, two-hour limit expiry and eight-hour holding limit. This is a previously unused older period, **not forward OOS**. Historical order-book/trade-flow data was unavailable; it was not fabricated. Sampling does not reproduce continuous live scanning.

| Symbol | Trades | Before net R | After net R |
|---|---:|---:|---:|
| BTC | 3 | -2.9379 | -2.9379 |
| ETH | 0 | 0 | 0 |
| BNB | 3 | -3.9630 | -3.9630 |
| SOL | 7 | +1.5897 | +1.5897 |

All trade records and sampled indices match exactly. Aggregate: 13 trades, 15.38% win rate, PF 0.5495, net -5.3112R, chronological additive closed-trade drawdown 10.7678R. This is not a capital-allocation portfolio simulation. Zero ETH trades gives no evidence of profitability. The replay does not inject historical ranking evidence, so it does not measure the bonus-validation change's effect.

The ten selected Mean Reversion trades in the previously inspected May–August audit set also contained zero instances of the corrected opposite-trend/high-volatility condition. No avoided-loss or improved-return claim is supported.

[Machine-readable comparison](reports/regime_evidence_2026_12_03.json) contains all model funnel counts, rejection reasons, per-model performance and measured elapsed times. Replay API calls were zero because it consumed cached data; archive downloads were separate. Peak memory and live API load were not measured in this comparison.

## Validation and remaining work

Deterministic regressions cover real OHLC regime classification, mirrored long/short opposite-trend rejection, aligned/range/transition preservation, uncertain/missing OOS dispersion and invalid evidence fields. The journal's dispersion is checked against sample standard deviation.

Inspection and an execution probe confirmed the simulator already labels stops after a partial target as TRAILING_STOP. An initially suspected classification defect was not reproduced; no stop-classification change is included.

The next profitability assessment must freeze its hypotheses and execution rules before using a fresh period, include realistic costs and correlated-sample uncertainty, and be followed by forward paper tracking. Reusing losing periods until they become profitable would not establish a deployable edge. Current evidence does not support real-money readiness.

Local verification: 111 focused tests passed; full suite 1,745 passed and five skipped. Compile checks and `git diff --check` passed. These validate implementation behavior, not profitability.
