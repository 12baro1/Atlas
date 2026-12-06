"""Rule-based evidence strengths (0–10), not probabilities or setup producers."""
from .evidence import _clamp, _finite, _observation_points

SIDES = ("LONG", "SHORT")


def _ramp(value, low, high):
    return _clamp((value - low) / (high - low))


def _value(row, name, default=0):
    value = _finite(row.get(name))
    return default if value is None else value


def directional_vote(motor, row):
    # Keep the source motor's directional eligibility and data validation.
    if _observation_points(motor, row) <= 0:
        return None
    side = row["direction"]
    sign = 1 if side == "LONG" else -1
    if motor == "trend_pullback":
        parts = {
            "adx": 2.5 * _ramp(row["adx"], 12, 34),
            "ema_slope": 3 * _ramp(abs(row["slope_atr"]), 0, 1.5),
            "dmi_gap": 2 * _ramp(_value(row, "dmi_gap") * sign, 0, 24),
            "efficiency": 1.5 * _ramp(_value(row, "efficiency"), .10, .70),
        }
    elif motor == "volatility_breakout":
        distance = _value(row, "distance_atr")
        if distance <= 0:
            return None
        same_candle = row.get("candle_direction") == ("BULLISH" if sign > 0 else "BEARISH")
        parts = {
            "distance": 4 * _ramp(distance, 0, .80),
            "volume": 2 * _ramp(_value(row, "relative_volume"), 1, 2),
            "directional_body": 2 * _ramp(_value(row, "candle_body"), .25, .75) if same_candle else 0,
            "compression": 1 if row.get("compression") is True else 0,
        }
    elif motor == "mean_reversion":
        parts = {
            "stretch": 3 * _ramp(abs(row["zscore"]), 1, 3),
            "rsi_turn": 3 * _ramp(_value(row, "rsi_delta") * sign, 0, 10),
            "band_reentry": 2 * _ramp(_value(row, "reentry_atr"), 0, .7),
            "divergence": 1 if row.get("divergence") == ("BULLISH_REGULAR" if sign > 0 else "BEARISH_REGULAR") else 0,
        }
    elif motor == "relative_strength":
        parts = {"relative_alpha": 9 * _ramp(abs(row["relative_alpha_12x4h"]), .01, .06)}
    elif motor == "orderflow_momentum":
        absorbed = row.get("absorption") == ("SELLER_FLOW_ABSORBED" if sign > 0 else "BUYER_FLOW_ABSORBED")
        # Only use absorption thresholds when the delta actually confirms that pattern.
        absorbed = absorbed and row["trade_delta"] * sign <= -.18 and row["imbalance"] * sign >= .10
        parts = {
            "taker_delta": 4 * _ramp(abs(row["trade_delta"]), .18 if absorbed else .08, .45),
            "book_imbalance": 3 * _ramp(abs(row["imbalance"]), .10 if absorbed else .14, .50),
            "footprint": 2 if row.get("footprint_confirmed") is True else 0,
        }
    else:
        return None
    return {"motor": motor, "direction": side, "score": min(10.0, 1 + sum(parts.values())),
            "components": parts}


def killzone_votes(row):
    if not isinstance(row, dict):
        return []
    by_side = {side: {} for side in SIDES}
    for obs in row.get("observations") or ():
        if not isinstance(obs, dict):
            continue
        side, level, event = (obs.get(k) for k in ("direction", "level_id", "break_event_id"))
        if (side not in SIDES or not isinstance(level, str) or not level
                or not isinstance(event, str) or not event):
            continue
        distance = _finite(obs.get("distance_atr"))
        impulse = _finite(obs.get("displacement_atr"))
        age = _finite(obs.get("break_age_5m"))
        if distance is None or distance < 0 or impulse is None or impulse < .6 or age is None or age < 0:
            continue
        parts = {
            "structure_distance": 3.5 * _ramp(distance, 0, .8),
            "impulse": 2.5 * _ramp(impulse, .60, 1.60),
            "freshness": 1.5 * (1 - _ramp(age, 0, 8)),
        }
        score = 1 + sum(parts.values())
        key = (level, event)
        old = by_side[side].get(key)
        if old is None or score > old[0]:
            by_side[side][key] = (score, parts)

    votes = []
    for side, confirmations in by_side.items():
        if not confirmations:
            continue
        # The same 5m break can clear multiple levels. Conversely, multiple
        # model labels for the same level add nothing on their own.
        def grade(item):
            (level, event), (score, parts) = item
            distinct = [(other_level, other_event, other_score)
                        for (other_level, other_event), (other_score, _) in confirmations.items()
                        if other_level != level and other_event != event]
            alternate = max(distinct, key=lambda v: (v[2], v[0], v[1]), default=None)
            bonus = 1.5 * _ramp(alternate[2], 1, 8.5) if alternate else 0
            return score + bonus, {**parts, "independent_confirmation": bonus}, alternate
        score, parts, alternate = max((grade(item) for item in confirmations.items()), key=lambda g: g[0])
        votes.append({"motor": "killzone", "direction": side, "score": min(10.0, score),
                      "components": parts, "confirmation_count": 2 if alternate else 1})
    return votes
