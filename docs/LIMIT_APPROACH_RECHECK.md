# Pending LIMIT approach recheck (offline research only)

When a confirmed paper LIMIT is still pending, its setup is re-evaluated
within one quarter of its original 15-minute ATR of its entry. Before a
simulated touch, if no check has been done for the latest 15-minute cutoff,
run a fresh SMC analysis using only candles closed by that cutoff. Neither
the developing 5-minute candle's high/low nor its close is supplied to SMC.
If approach was inferred from the candle range rather than known at the open,
do not release the single pending-order portfolio slot before that bar closes.

A passing check keeps the original prices and expiry. It requires a valid
same-direction SMC LIMIT whose entry zone still contains the published limit,
or the same exact price if the zone is missing. A failed check removes the
pending entry from the simulation; it does not switch the trade direction or
move the target. Already filled positions are not rechecked by this policy.
The callback is opt-in to verified historical replay. This work does not
implement live rechecks, publish bot changes, or touch actual exchange orders.
