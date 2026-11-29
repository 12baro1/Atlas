# Atlas — Current Live Architecture (November 2026)

This document describes the **current** live processing contract, not the
historical seven-trade-strategy research design. Older audit reports and
`STRATEGY_PROFESSIONALIZATION.md` contain archived seven-generator proposals.

## Live flow

```text
Gate.io public market feeds / synchronized candle + L2/trade/OI/funding inputs
  -> data_engine + shared market/structure/microstructure analysis
  -> AtlasMainEngine specialist motor evidence (read-only)
  -> SevenStrategyLab (legacy class name, FIVE live generators)
      ├─ trend_pullback
      ├─ volatility_breakout
      ├─ mean_reversion
      ├─ orderflow_momentum
      └─ smc (its own submotors remain inside SMC)
      + relative_strength specialist (evidence only)
      + liquidation_cascade specialist (OI/funding proxy; evidence only)
  -> one common eligibility/risk/cost filter
  -> one final selected setup or SKIP
  -> validated opportunity pool
  -> explicit Telegram commands -> user-owned virtual trade tracking
  -> TP/SL/invalidation/change notifications and history
```

## Invariants

- Exactly five trade-generating strategy IDs, defined in
  `strategy_catalog.TRADE_STRATEGY_LABELS`.
- `relative_strength` and `liquidation_cascade` are analysis specialists,
  defined in `strategy_catalog.SPECIALIST_LABELS`. They cannot generate
  live setups, appear in live trade performance records, or be counted among
  trade strategy setup metrics.
- The legacy `strategies.relative_strength.strategy` and
  `strategies.liquidation.strategy` `generate()` entrypoints are disabled;
  their original algorithms remain available under
  `generate_research_candidate()` strictly for historical fixture tests.
- SMC's structural submotors are SMC-owned; shared specialists never
  independently decide trades.
- Telegram `/motorlar`, `/istatistik` and terminal TUI must distinguish
  **five trade strategies** from **two evidence specialists**.
- `/islemler` contains only user-requested follow-ups. Automatic pool
  publication may update an existing waiting trade but does not automatically
  enroll a new trade; terminal history stays separate.
- Gate.io trades, historical verification and waiting LIMIT structure checks
  run independently of the scan worker. Each published scan batch requests a
  tracking pass. The next scan can proceed while Gate.io history is pending.
- MARKET proposals expire after two minutes. LIMIT proposals whose analysis
  evidence is older than two hours expire. The archive is visible in
  `/gecmis`, while `/islemler` keeps the separate tracking lifecycle.
- `/havuzdurum` shows the last completed scan's decision counts.
  `/performans` shows revision-matched out-of-sample replay metrics when
  verified cost-adjusted outcomes have been recorded.
- Atlas does not place exchange orders; tracking is virtual, not execution.
- Liquidation OI contraction and funding changes are **not** confirmed
  exchange liquidation events.

## Audit and operational limits

This contract is verified by code-level and CI regression tests. CI cannot
prove live exchange feed continuity, real fill quality, future profitability,
or VPS deployment state. Validate the deployed service separately after
merging a passing pull request. Do not clear the pool database to apply
this software migration.

## Killzone session context

`KillZoneEngine.detect` learns nothing from the clock alone. The optional
engine combines the `America/New_York` calendar with closed 15m Gate.io
candles available at the decision timestamp. It reuses the existing candle
request. `SessionFilter` reads the same clock context and confluence applies
the active clock at most once. The five native strategies keep their
eligibility rules. Inactive sessions, weekends, missing session candles
and a disabled flag introduce no entry gate or confidence penalty.

Session rebuilding uses the current and two preceding New York dates, capped
at 320 closed bars. Completed OHLC, midpoint, range, mean true range and
volume are cached in a bounded thread-safe LRU. High and low stay
provisional until the timestamp interval is complete. Missing follow-up
bars invalidate the evidence for taking a level. The engine rebuilds
the bounded session history on restart from the same candle stream.
Candidate model metadata uses optional fields in existing SQLite JSON
payloads. Old rows load with defaults and require no table rewrite.

Liquidities have deterministic symbol, session, interval and side IDs.
A wick beyond the level followed by an inside close registers a sweep.
Two consecutive outside closes register breakout acceptance. Returning
inside after an outside close marks a failed breakout and a subsequent
inside close establishes a reclaim. Previous day high and low and
untouched completed levels remain visible outside active windows.

| SMC model | Evidence used for proposal |
| --- | --- |
| Session Reversal | Linked prior-session sweep/reclaim, 15m structure break and displacement |
| Session Continuation | Accepted 15m breakout and a retest that holds the level; 1H is not mandatory |
| Judas Swing | Early session failed break, subsequent reclaim and reversal impulse |
| Power of Three / AMD | Pre-event compression, liquidity grab and directional expansion beyond that range |
| Session Range Breakout | Accepted break of a linked range, structure and directional extension |
| Liquidity Sweep & Reclaim | Slower multi-bar reclaim with structural confirmation and a retest-based entry |
| Volatility Expansion | Accepted breakout with impulse extending beyond recent candle ranges |
| ICT Silver Bullet | Configured window, in-window FVG and an untouched session target included in the target ladder |

Every proposal is a conditional LIMIT inside a valid directional 5m FVG
or OB after a 15m session hypothesis and a confirmed 5m local close-break. Native SMC alone retains the 4H CHoCH gate. OTE is optional. Sweep wicks
or breakout invalidation and the POI edge anchor stops, with outward tick
rounding and the existing ATR floor. Opposing unconsumed session levels
and confirmed swings supply targets. Three distinct structural targets
and the common net 2.0R threshold are required. Fresh observed spread
feeds the common costing model when available. The native SMC plan and
additional proposals pass the same common eligibility gate. Duplicate
opportunities sharing a session level and direction yield one eligible
representative. All proposals retain strategy ID `smc` and carry separate
`model_id` metadata. The existing selector still chooses one winner.

The scan workers, two-minute MARKET and two-hour LIMIT evidence lifetimes,
and explicit chat tracking workflow remain in use. The standard journal
keeps its TP2 break-even rule. Telegram virtual tracking and replay keep
their existing TP1 break-even rule. No automatic exchange orders are sent.

### Measured replay

The cached comparison uses the same closed bars, timestamps, initial
warmup, fill rules, fees, spread and slippage in both modes. It uses
`backtest.py` for the Gate.io cache, `motor_ablation.py` for identical
decision sampling, and `strategy_backtest.py` for transaction simulation,
chronological IS/OOS and anchored walk-forward metrics. It makes no
live API requests or journal writes.

Gate.io cached BTC and BNB (22–27 November 2026 UTC) and TUT (14–21
November 2026 UTC) were sampled at 24 decision closes per symbol per
mode. Both modes selected one setup, a native BNB NY Lunch trade. Both
closed that trade in IS for −1.4316R net with 0% win rate, profit
factor 0.0000 and 1.4316R maximum drawdown. The trade appeared in the
second anchored walk-forward test fold. All other folds and OOS had
zero trades. The other sessions and outside-session sample produced
no selected trades. No Killzone model completed a trade, so model
performance cannot be estimated from this replay.

| Symbol | Median analysis CPU ms, off / on | End RSS KiB, off / on | API calls, off / on |
| --- | ---: | ---: | ---: |
| BTC | 541.54 / 484.49 | 111,624 / 112,536 | 0 / 0 |
| BNB | 859.86 / 832.15 | 112,668 / 112,700 | 0 / 0 |
| TUT | 948.28 / 778.81 | 118,216 / 119,028 | 0 / 0 |

These are local replay measurements. Each process ran off then on, so
allocator and cache warmup affect the comparison. Historical order flow,
funding and SMT peers were unavailable in these cache-only runs. Sample
coverage does not validate profitability, live timing, or load on a
1 GB server.


### Killzone 15m/5m refinement

When enabled, closed 15m candles determine session levels and hypotheses; only qualified live hypotheses request up to 120 genuine closed Gate.io 5m bars using the bounded cache. A directional 5m local close-break with displacement and FVG/OB is required (a local-break proxy, not pivot CHoCH). Native SMC retains H4 CHoCH; Killzone does not require H4 or H1 alignment. Missing or stale 5m data yields WAIT_5M without blocking other strategies. All candidates use the same common risk filter and one-winner pool. Replay uses closed 5m history when available; execution fills remain simulated on 15m bars. Cached comparison needs genuine 5m history.

New virtual trades and both replay execution paths now move stop to entry only after TP2. Existing positions already protected at entry retain their stop. Prior recorded metrics describe the earlier execution policy and must not be compared as if identical.
