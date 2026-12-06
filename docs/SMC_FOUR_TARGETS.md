# Four SMC exits (experimental)

Enable for a paper comparison with `ATLAS_SMC_FOUR_TARGETS=1`.
The existing three structural target prices become TP2, TP3, and TP4.
The new TP1 is the nearest executable tick that meets +0.80R net or the
configured stricter TP1 minimum. The estimate includes the existing
fee, spread, and slippage model; future funding and actual exchange
execution are not guaranteed by this estimate.

Shares are 20%, 40%, 24%, and 16%. The stop moves to entry on TP3
(the old TP2 price), not on the newly labeled TP2. Targets at the same
price are displayed with a warning, not invalidated for overlap. The
simulators account for both shares at a shared price and do not treat the
coincident target labels as two separate price movements. If TP1 is beyond a
structural price, exits are applied in price order while preserving the
original labels and shares. Existing risk and stale-price gates still apply.

The three-target baseline is unchanged when the mode is off.
