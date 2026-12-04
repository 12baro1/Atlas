# Mean Reversion rejection wick audit

The Mean Reversion entry requires a close outside a Bollinger band followed by a 15M rejection back inside. A generic confirmed swing could put the stop inside the two candles that established this signal. One April SOL short filled at 89.98, had a rejection high of 90.70 and stopped at 90.47. The original loss was 1.3712R including costs.

The strategy now supplies the low of both candles for LONG and their high for SHORT. The common geometry filter places the stop at least its existing 0.05 ATR clearance beyond that extreme, retaining a deeper structural stop where applicable. It reassesses the real target distances against the adjusted risk and the common net RR gate. The replay and live strategy use the same geometry code.

## Price paths before the change

Using all 15 full stops in the April and November baseline samples, we measured maximum favourable movement in initial risk units. Complete 5M bars strictly between the fill and exit candles provide a lower bound. Including both endpoint candles gives an upper bound because OHLC does not order their extremes around the fill or exit. In April two of three stopped trades stayed below 1R even at the upper bound. In November ten of twelve did so; the other two definitely advanced at least 1R. These are observations conditional on stopping. They cannot establish why market prices moved or predict entry quality by themselves.

## Paired evaluation

The reference decision code was 84dd6db. All runs used BTC, ETH, BNB and SOL Gate USDT perpetual contracts. We repeated the existing April and November decision schedule and the original maker/taker fees, spread, slippage, funding, eight-hour holding limit and two-hour LIMIT expiry. After freezing the wick rule we also selected March 16 through March 31 inclusive, with 84 sampled decisions per symbol. The older March period was reserved for this check before inspecting its returns. Input data includes all March public 5M candles (8,928 per symbol), complete higher-timeframe aggregates, prior daily/weekly warmup and historical funding. Volume conversion and price precision use contract metadata available at download time. Historical trade-flow/order-book evidence was unavailable. Concurrent market signals across symbols may be correlated.

The SOL short kept its observed 89.98 fill. The corrected 90.74 stop protected the 90.70 wick with the existing buffer and exchange tick rounding. The position reached its eight-hour time limit at +0.8413R. Its prior stop at 90.47 closed at −1.3712R. This trade was used to diagnose the defect.

In the November baseline the twelve full stops cost 14.7428R net and eight time exits gained 10.6890R net. Gross results across those twenty trades were only about +0.27R before roughly 4.32R in modeled costs. A positive score or a distant structural target does not address that narrow margin.

To repeat each March run with the respective checkout and locally prepared Gate archive:

```bash
python model_funnel_audit.py --symbol BTC/USDT:USDT --start 2026-03-16 --end 2026-04-01 --samples 84 --cache-dir /path/to/gate-cache --output march-btc.json
```

The April and November runs used the same 84 and 168 samples per symbol respectively as PR #299. Both earlier periods were already inspected. March is a retrospective check on an older interval. Historical samples and heuristically simulated fills cannot guarantee future returns.

| Period | Sampled decisions | Trades before → after | Net R before → after | Net profit factor before → after | Max drawdown (R) before → after |
|---|---:|---:|---:|---:|---:|
| March | 336 | 9 → 9 | −4.8368 → −4.8368 | 0.4373 → 0.4373 | 6.2452 → 6.2452 |
| April | 336 | 7 → 7 | +1.4475 → +3.6600 | 1.2877 → 2.0000 | 4.3292 → 2.1167 |
| November | 672 | 20 → 21 | −4.0538 → −5.5017 | 0.7269 → 0.6623 | 10.6332 → 12.0811 |

The additional November BTC short filled at 61,435.4 and hit 61,710.3. It lost 1R gross and 0.4480R in modeled trading costs. The remaining twenty November records matched the baseline. Across the three samples, the revised strategy suite generated 37 trades and lost 6.6785R net. The reserved March check was negative. The evidence supports correcting structural invalidation and does not establish profitability.

[Trade records, model breakdown and baseline stop paths](reports/rejection_wick_check.json)
