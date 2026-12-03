# Validation boundaries and stop-path audit — 3 December 2026

This work does not establish real-money readiness. It fixes validation attribution and adds a reproducible loss diagnostic without changing entry/stop/target rules to fit historical losses.

## Concrete defect

The main strategy replay assigned IS/OOS by fill time. A pre-cutoff signal could fill after the cutoff and count as OOS; an IS trade could include results only known after the cutoff. The cached Killzone comparison used decision time but likewise retained cross-boundary outcomes in IS. Walk-forward cohorts assigned trades by close time alone, allowing signals from the preceding window to enter the following test cohort.

All validation now requires `signal <= fill <= close`. IS must close strictly before the cutoff; OOS must originate on/after it. Crossing or missing/invalid-clock records remain in total results, are explicitly reported as `purged`, and are excluded from IS/OOS learning persistence. Walk-forward test trades must also close before their test window ends. A previously crossing trade may enter a later training cohort once its outcome is known. Existing journal files are not rewritten.

These are fixed-rule chronological cohorts, not trained/refitted walk-forward experiments. The CLI now displays excluded counts. Tests cover boundary equality, delayed limit fills, missing/invalid clocks, and an end-to-end replay proving that crossing records cannot reach the performance journal.

## Stop-path diagnostic

```bash
python trade_path_audit.py --audits audit-BTC.json audit-ETH.json --cache-dir /path/to/gate-cache --post-exit-hours 24 --output paths.json
```

This offline tool joins executed trades to their original plans, preserves actual net results and measures whether price reaches the original TP1 during the 24 hours **after** a stopped trade's exit candle closes. It requires complete contiguous real 5M follow-up. Missing data yields unknown, duplicate trades are rejected, and the exit candle is excluded because OHLC cannot establish its post-exit path. The cache location is restored on exit. There are no new live API requests or runtime workers.

In the April audit from PR #296, all eight stopped trades had complete follow-up and five subsequently reached TP1. The 13 trades still total -5.3112R. This supports investigating entry timing and stop placement, but does not show that a wider stop would be profitable: wider stops alter risk, target R and the outcome of other trades. Post-exit prices are diagnostic labels only and never enter candidate generation.

## Frozen-rule November replay

Baseline decision rules: `6b6a0ee` (PR #296). No entry/stop/TP, model priority, fee, RR or strategy-selection threshold was tuned during this audit. Four symbols, 168 sampled decision instants each, November 2 inclusive to December 1 exclusive UTC. This is a broader re-evaluation of a period previously inspected with older code, **not untouched OOS or forward paper trading**.

Public Gate November 5M candle and funding archives provide 8,640 candles per symbol. Complete contiguous buckets generate 15M/1H/4H/1D and completed UTC Monday weeks; prior archive data supplies warmup. Current contract metadata supplies tick size and volume multipliers, which is a historical-metadata limitation. Cached order-book and trade-flow evidence is unavailable and is never fabricated.

Execution assumptions match PR #296: maker 0.02%, taker 0.05%, spread 0.02%, slippage 0.03%, historical funding, two-hour limit expiry, eight-hour holding cap, TP2 break-even. Replay is sampled, not continuous live scanning or an account-capital simulation. Real orders remain disabled.

Reproduce each symbol's sampled replay against the prepared archive:

```bash
python model_funnel_audit.py --symbol BTC/USDT:USDT --start 2026-11-02 --end 2026-12-01 --samples 168 --cache-dir /path/to/gate-cache --output audit-BTC.json
```

Local verification: 36 focused tests passed; the full suite passed 1,752 tests with five skipped. Compile and diff checks passed. Test results validate implementation behavior only. No VPS deployment or trading-account changes were made.

## Measured result

| Symbol | Trades | Net R | Profit factor |
|---|---:|---:|---:|
| BTC/USDT:USDT | 6 | -6.0203 | 0.0170 |
| ETH/USDT:USDT | 8 | -3.8363 | 0.3499 |
| BNB/USDT:USDT | 7 | -0.3218 | 0.9194 |
| SOL/USDT:USDT | 7 | +2.8199 | 1.5971 |

672 decisions produced 28 executed trades: net **-7.3586R**, win rate 32.14%, PF **0.6453**, chronological additive drawdown 12.6733R. Gross result was -1.7026R and modeled costs 5.6560R. Costs worsen a result already negative before costs. These figures do not imply a capital-weighted account drawdown.

The first 70% chronological cohort had 19 trades and +0.9987R; the final cohort had nine and -8.3573R. No trade crossed that particular boundary, so the split fix does not improve this result. Those labels are chronological subdivisions of previously seen history, not independent proof of an edge. All five walk-forward cohorts and all thirteen model/strategy funnels are retained in the JSON.

There were 17 stops and 11 time exits. Fifteen stops had complete subsequent 24-hour data; four later reached TP1. Two have insufficient follow-up and remain unknown. This differs from April (five of eight), so a blanket wider-stop adjustment is not justified. SOL and a few models were positive in small samples; selecting only those winners after seeing these results would be selection bias.

[Machine-readable metrics and trade paths](reports/validation_paths_2026_12_03.json). Replay API requests: zero (downloads are separate); wall durations appear per symbol. Concurrent process RSS was observed around 166–173 MiB each, not a measured peak or live VPS benchmark.

**Release assessment: not established for real-money use.** The engineering fixes improve evidence integrity, not strategy profitability. A defensible next strategy change needs a concrete entry/model hypothesis followed by frozen rules and genuinely unused data plus forward paper observations. Neither weakening risk checks nor reporting a favourable test subset would make this system ready.
