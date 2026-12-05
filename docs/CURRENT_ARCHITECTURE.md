# Atlas — Current Live Architecture (December 2026)

This document describes the **current** live processing contract, not the
historical seven-trade-strategy research design. Older audit reports and
`STRATEGY_PROFESSIONALIZATION.md` contain archived seven-generator proposals.

## Live flow

```text
Gate.io public market feeds / synchronized candle + L2/trade/OI/funding inputs
  -> data_engine + shared market/structure/microstructure analysis
  -> AtlasMainEngine specialist motor evidence (read-only)
  -> SMCModelLab (SevenStrategyLab compatibility alias)
      ├─ trend_pullback
      ├─ volatility_breakout
      ├─ mean_reversion
      ├─ orderflow_momentum
      └─ smc (native SMC and optional Killzone models)
      + relative_strength specialist (evidence only)
      + liquidation_cascade specialist (OI/funding proxy; evidence only)
  -> one common eligibility/risk/cost filter
  -> one final selected setup or SKIP
  -> validated opportunity pool
  -> explicit Telegram commands -> user-owned virtual trade tracking
  -> TP/SL/invalidation/change notifications and history
```

The observation phase records model evidence in AtlasMainEngine before any model is evaluated. Each generator reads the same snapshot. The report carries model observations even when all generators abstain. Peer agreement is a single tie-break after Killzone priority, native strength × regime fit, and net RR. It never changes eligibility or risk geometry. Historical pool and journal records resolve to their original generator using the legacy strategy ID when the model ID is absent.

## Invariants

- One live trade strategy ID, `smc`,, defined in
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
  **SMC trade models** from **two evidence specialists**.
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
candles available at the decision timestamp. It reuses the existing 15M candle
request. A model-specific 15M opportunity can request Gate.io 5M candles once
per analysis through the lazy data loader. The cache retains up to 24 series
of 96 closed bars and refreshes at 5M boundaries. The optional request has a
3-second timeout and one attempt. A missing feed leaves native analysis available. `SessionFilter` reads the same clock context and confluence applies
the active clock at most once. The five base generators keep their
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
| Session Reversal | Linked 15M sweep and reclaim with directional 5M break and displacement |
| Session Continuation | Accepted 15M breakout and 5M BOS with a retest that holds the level |
| Judas Swing | Early session failed break, subsequent reclaim and reversal impulse |
| Power of Three / AMD | Pre-event compression, liquidity grab and directional expansion beyond that range |
| Session Range Breakout | Accepted break of a linked range, structure and directional extension |
| Liquidity Sweep & Reclaim | Slower multi-bar reclaim with structural confirmation and a retest-based entry |
| Volatility Expansion | Accepted breakout with impulse extending beyond recent candle ranges |
| ICT Silver Bullet | Configured window, in-window FVG and an untouched session target included in the target ladder |

Each proposal is a conditional LIMIT inside a valid directional 5M FVG or
OB. The model sees 5M bars closed by the last closed 15M bar. It uses a
directional swing break and 5M displacement. Continuation can use BOS.
Breakout models use two successive 5M closes on the breakout side.
An invalidating close resets the eligible 5M structure. Reversal models
require an observed 5M sweep, reclaim and a directional structural break
in that order. Displacement must occur near that structural break. A
fresh 15M excursion has its own start and wick. Liquidity diagnostics
also retain the historical extreme.

| Killzone model | Required model evidence |
| --- | --- |
| Session Reversal | A relevant session level, reclaim and a directional structural break |
| Session Continuation | Accepted breakout, retest within 0.25 5M ATR of the broken level and rejection beyond the established POI |
| Judas Swing | A false move within the first session hour, measured from the initial sweep |
| AMD | Compression before the sweep and a directional 15M candle closing beyond the accumulation range |
| Session Range Breakout | Accepted breakout of the latest completed related session range |
| Liquidity Sweep & Reclaim | A multi-bar reclaim and a subsequent 5M rejection from the established POI |
| Volatility Expansion | A large directional body and expanded 15M range on the same breakout-side candle |
| ICT Silver Bullet | Excursion, 5M structure break and FVG formation inside its own window, with eligible session liquidity as a target |

Continuation and Sweep & Reclaim tests use a closed retest candle after
both the break and POI formation. The 1H and 4H structure and OTE contribute as advisory evidence. Native
SMC continues to require its existing 4H CHoCH and directional POI.
Sweep wicks, accepted breakout levels, 5M pivots and POI edges anchor
stops. Tick rounding and both observed ATRs protect the stop floor.
Opposing session levels and confirmed swing levels supply targets when
price has yet to touch them. Closed lower-timeframe wicks can consume
a target before the higher-timeframe candle closes. Valid 5M entry
zones are tried in freshness order through the same geometry and risk
checks. Three distinct structural targets, a minimum 1.25R to the first
target, and the common net 2.0R threshold are required. Fresh observed spread
feeds the common costing model when available. The native SMC plan and
additional proposals pass the same common eligibility gate. Duplicate
opportunities sharing a session level and direction yield one eligible
representative. All proposals retain strategy ID `smc` and carry separate
`model_id` metadata. The central selector gives eligible Killzone proposals
priority and falls back to the native candidates when no eligible Killzone
plan exists. The scanner can publish a selected Killzone plan before a batch
fills. The default pool ranking shows eligible Killzone plans first.

The scan workers, two-minute MARKET and two-hour LIMIT evidence lifetimes,
and explicit chat tracking workflow remain in use. The standard journal
and Telegram virtual tracking move the stop to entry after TP2. Replay
uses the same rule. Already recorded protective stops remain in force. No automatic exchange orders are sent.

### Previous 15M-only replay (PR #285)

[Current synchronized 15M/5M report](KILLZONE_15M_5M_REPLAY.md)

The cached comparison uses the same closed bars, timestamps, initial
warmup, fill rules, fees, spread and slippage in both modes. It uses
`backtest.py` for the Gate.io cache, `motor_ablation.py` for identical
decision sampling, and `strategy_backtest.py` for transaction simulation,
chronological IS/OOS and anchored walk-forward metrics. It makes no
live API requests or journal writes.

Gate.io cached BTC and BNB (22–27 December 2026 UTC) and TUT (14–21
December 2026 UTC) were sampled at 24 decision closes per symbol per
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

### Model production audit

`diagnostics.native_strategies` preserves each of the five native generator
results even when a Killzone candidate represents the public SMC row.
`killzone_evaluations` includes all eight enabled models, their time-window
availability, opportunity counts and zero-production reasons. Neither field
changes selection, scoring or the single-strategy contract.

Continuation and Sweep & Reclaim can confirm a partially retested 5M OB.
An OB touch is required evidence for these models, not automatic invalidation.
A touch of its distal edge invalidates it; confirmation still requires the
subsequent directional rejection, structure, displacement and shared risk.
The shared normal-SMC mitigation evidence is not mutated.

Shared raw-candidate target recovery excludes opposing swing liquidity already
consumed by subsequent closed candles, including lower-timeframe wicks after
an HTF candle closed. It still rejects an intact first target with inadequate
RR and never invents replacement targets.

`model_funnel_audit.py` consumes local Gate candle, contract-tick and funding
files. It uses the existing engine, sampler and strict published-price replay,
reports all thirteen native-strategy/model rows, and keeps zero-trade
performance unmeasured. Missing historical order flow remains missing data.
[Production and profitability audit](MODEL_FUNNEL_AUDIT_2026_11.md).

Breakout-type Killzone entries must remain on the accepted side of the
session level after exchange tick rounding. A fresh pre-breakout OB inside
the old range is skipped; another genuine FVG/OB may still qualify. Reversal
hypotheses retain their existing rules. This is an entry consistency check,
not evidence of profitability. See [the comparative replay](BREAKOUT_ACCEPTANCE_2026_12.md).

`directional_regime` preserves TREND/RANGE/TRANSITION independently of the
legacy HIGH_VOLATILITY label. Mean Reversion retains its existing exclusion
against an established trend even during volatility expansion. Optional
historical ranking bonuses require both IS and OOS dispersion-based lower
bounds; missing OOS dispersion earns no bonus and does not disable normal
strategy generation. See [validation and limitations](REGIME_EVIDENCE_2026_12.md).

Replay validation uses full signal/fill/close chronology. Boundary-crossing
trades remain in total performance but are purged from IS/OOS evidence and
learning persistence. Walk-forward output is explicitly fixed-rule cohorts,
not a refit experiment. `trade_path_audit.py` reads saved replay decisions
and real 5M candles to measure post-stop target touches, never feeding future
prices into the decision engine. [Details](VALIDATION_BOUNDARIES_2026_12.md).

Killzone candidates carry the price and event ID of the confirming 5M BOS or
CHoCH. The last closed 5M candle must hold above that price for LONG or below
it for SHORT. For newly tracked LIMIT plans, history resolves entry events
before evaluating each completed 5M close. A close at or through the level
while still waiting invalidates that break and emits an entry cancellation.
The public trade worker defers to candle history at the boundary. Verified
5M replay applies the same comparison on candles that precede a verified fill.
Older stored plans without the break price continue under their original rules.

New Killzone LIMIT plans record the close time of the last 5M confirmation
candle. When a user follows a plan later, the history worker checks intervening
closed candles for invalidation before live ticks may fill the plan. Fills
are eligible from the user's tracking start time. A plan saved without the
confirmation timestamp keeps its existing cursor.
