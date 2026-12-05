"""Snapshot-scoped model observations, separate from setup eligibility."""
import math


def publish(data, source, direction=None, **facts):
    """Emit at most one observation per model (including when no setup is valid)."""
    pool = data.get("_smc_model_evidence")
    if isinstance(pool, dict):
        pool[source] = {
            "direction": direction if direction in ("LONG", "SHORT") else None,
            **{key: value for key, value in facts.items() if value is not None
               and (not isinstance(value, float) or math.isfinite(value))},
        }


def publish_native(data, result):
    """Share an intact native structural break without requiring an entry."""
    analysis = (result or {}).get("analysis") or {}
    structure = analysis.get("smc_h4_structure") or []
    following_breaks = set()
    for event in reversed(structure):
        if not isinstance(event, dict):
            continue
        side = str(event.get("direction") or "").upper()
        if event.get("choch") is not True:
            if event.get("bos") is True:
                following_breaks.add(side)
            continue
        age = event.get("age_bars")
        if age is not None and (not isinstance(age, (int, float)) or not 0 <= age <= 30):
            return
        direction = {"BULLISH": "LONG", "BEARISH": "SHORT"}.get(side)
        opposing_side = "BEARISH" if side == "BULLISH" else "BULLISH"
        if direction and opposing_side not in following_breaks:
            publish(data, "smc", direction, observation="H4_CHoCH")
        return


def apply_peer_evidence(candidate, pool):
    """Use directional peers once in ranking; never alter geometry or eligibility."""
    source = candidate["strategy_id"]  # legacy model key used by history/risk policies
    direction = candidate.get("direction")
    # Same immutable-in-practice snapshot for everyone; no feedback from ranking.
    # Excluding the model's own observation prevents scoring its signal twice.
    peers = {key: item for key, item in pool.items() if key != source}
    votes = [1 if item["direction"] == direction else -1
             for item in peers.values() if direction in ("LONG", "SHORT")
             and item.get("direction") in ("LONG", "SHORT")]
    candidate["smc_peer_evidence"] = peers
    candidate["smc_peer_rank_adjustment"] = sum(votes) / len(votes) if votes else 0.0


# Fixed advisory limits, not empirically calibrated win probabilities.
# Four correlated candle-derived motors share one budget. Orderflow's fresh
# order book and trades are a separate source of observations.
_FAMILIES = {
    "price_structure": ("trend_pullback", "volatility_breakout", "mean_reversion", "killzone"),
    "orderflow": ("orderflow_momentum",),
}
_FAMILY_LIMIT = {"price_structure": 2.0, "orderflow": 1.0}
_REASON_PREFIX = "SMC kanıt puanı:"


def _finite(value):
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _clamp(value, lo=0.0, hi=1.0):
    return min(hi, max(lo, value))


def _observation_points(motor, row):
    direction = row.get("direction")
    if direction not in ("LONG", "SHORT"):
        return 0.0
    sign = 1 if direction == "LONG" else -1
    if motor == "trend_pullback":
        adx, slope = _finite(row.get("adx")), _finite(row.get("slope_atr"))
        if adx is None or not 0 <= adx <= 100 or slope is None or slope * sign <= 0:
            return 0.0
        return 0.5 + 0.5 * _clamp((adx - 16.0) / 14.0) + 0.5 * _clamp(abs(slope) / 1.5)
    if motor == "volatility_breakout":
        if row.get("acceptance") != "ACCEPTED":
            return 0.0
        return 1.25 + (0.25 if row.get("compression") is True else 0.0)
    if motor == "mean_reversion":
        z, rsi = _finite(row.get("zscore")), _finite(row.get("rsi"))
        if z is None or z * sign >= 0 or rsi is None or not 0 <= rsi <= 100:
            return 0.0
        return 0.5 + 0.25 * _clamp((abs(z) - 1.0) / 1.0)
    if motor == "killzone":
        count = _finite(row.get("directional_break_count"))
        return 2.0 if row.get("state") == "CONFIRMED" and count is not None and count >= 1 else 0.0
    if motor == "orderflow_momentum":
        imbalance, delta = _finite(row.get("imbalance")), _finite(row.get("trade_delta"))
        if imbalance is None or delta is None or abs(imbalance) > 1 or abs(delta) > 1:
            return 0.0
        expected_absorption = "SELLER_FLOW_ABSORBED" if direction == "LONG" else "BUYER_FLOW_ABSORBED"
        absorbed = row.get("absorption") == expected_absorption and delta * sign <= -0.18 and imbalance * sign >= 0.10
        aligned = imbalance * sign >= 0.14 and delta * sign >= 0.08
        if not (absorbed or aligned):
            return 0.0
        return 0.5 + (0.5 if row.get("footprint_confirmed") is True else 0.0)
    return 0.0


def apply_support_to_smc(candidate, pool):
    """Score strongest evidence each way, once per correlated source family."""
    direction = candidate.get("direction")
    peers = {key: item for key, item in pool.items() if key != "smc" and isinstance(item, dict)}
    aligns, opposes, groups, points_by_motor = [], [], {}, {}
    for family, motors in _FAMILIES.items():
        support, oppose = (None, 0.0), (None, 0.0)
        for motor in motors:
            row = peers.get(motor, {})
            points = _observation_points(motor, row)
            if direction not in ("LONG", "SHORT") or points <= 0:
                continue
            points_by_motor[motor] = round(points, 4)
            if row["direction"] == direction:
                aligns.append(motor)
                if points > support[1]:
                    support = motor, points
            else:
                opposes.append(motor)
                if points > oppose[1]:
                    oppose = motor, points
        net = _clamp(support[1] - oppose[1], -_FAMILY_LIMIT[family], _FAMILY_LIMIT[family])
        groups[family] = {"support": support[0], "oppose": oppose[0], "points": round(net, 4)}

    base = _finite(candidate.get("smc_base_quality", candidate.get("strength")))
    if base is not None and not 0 < base <= 100:
        base = None
    adjustment = 0.0
    if base is not None:
        final = round(_clamp(base + sum(group["points"] for group in groups.values()), 0.0, 100.0), 4)
        candidate["strength"] = final
        adjustment = round(final - base, 4)

    candidate.update(smc_base_quality=base, smc_peer_evidence=peers,
                     smc_supporting_motors=aligns, smc_opposing_motors=opposes,
                     smc_evidence_motor_points=points_by_motor, smc_evidence_groups=groups,
                     smc_evidence_quality_adjustment=adjustment)
    reasons = [item for item in (candidate.get("reasons") or [])
               if not str(item).startswith(_REASON_PREFIX)]
    if points_by_motor:
        reasons.append(f"{_REASON_PREFIX} fiyat yapısı {groups['price_structure']['points']:+.2f}; "
                       f"emir akışı {groups['orderflow']['points']:+.2f}; uygulanan {adjustment:+.2f}")
    if reasons or "reasons" in candidate:
        candidate["reasons"] = reasons
