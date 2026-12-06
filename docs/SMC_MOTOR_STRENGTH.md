# Graduated SMC motor evidence (experimental)

SMC remains the only setup producer. This gate compares the strongest valid
motor on each side, not the sum. No valid same-side vote means WAIT when
support is required. The graduated scale requires an opposing vote of at least 4
and a lead of at least 4 to trigger a conflict WAIT. The legacy control retains
its original 8-point floor. No motor can flip an SMC setup.

| Motor | What increases strength |
| --- | --- |
| Trend Pullback | 4h ADX, EMA slope per ATR, directional-movement gap and trend efficiency |
| Volatility Breakout | Close beyond range per ATR, relative volume, directional body and prior compression |
| Mean Reversion | Statistical stretch, RSI turn, depth of re-entry and matching divergence |
| Relative Strength | Directional beta-adjusted alpha over 48 aligned 4h observations |
| Orderflow | Confirmed directional order-book imbalance and trade delta, plus footprint confirmation |
| Killzone | Distance from 5m break per ATR, displacement, freshness and independent confirmation |

A near-threshold valid signal can be near 1; no valid directional evidence
does not vote. A single Killzone break can score up to 8.5. To earn an extra
contribution the second observation must have both a different 5m break ID
and a different level ID. A single break never gets extra points for crossing
more levels or matching more models. The vote carries its components.

The thresholds describe evidence quality, not measured win probabilities.
No archive order-flow data should be substituted with synthetic evidence;
missing required evidence does not vote. This scale affects the entry gate, not the
separate pre-existing SMC candidate rank or geometry. Enable the research
policy with `ATLAS_SMC_MOTOR_CONFLICT_WAIT=1`; support and the graduated
scale follow unless explicitly overridden. Set
`ATLAS_SMC_MOTOR_GRADUATED_SCORE=0` for a paired legacy-scale comparison.
New offers saved under the prior policy must be revalidated; already
tracked positions are unaffected.
