# Removing the simulated holding deadline

In the verified replay, call with `max_bars=None` to turn off the time exit
for already-open positions. Limit-entry expiry and near-entry validation
remain unchanged. All targets, position shares and stop rules still apply.

If a position is open when contiguous archived data ends, the run records
that state rather than converting it into an artificial timed exit. The
single-position research ledger holds the slot until the end of the
evaluation; the position is not counted as a closed win or loss.

This mode is for historical testing. No live bot or trading setting changed.
