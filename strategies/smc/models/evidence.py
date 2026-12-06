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


# Fixed advisory limits, not empirically calibrated win probabilities.
# Four correlated candle-derived motors share one budget. Orderflow's fresh
# order book and trades are a separate source of observations.
_FAMILIES = {
    "price_structure": ("trend_pullback", "volatility_breakout", "mean_reversion", "relative_strength"),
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
    if motor == "relative_strength":
        alpha = _finite(row.get("relative_alpha_12x4h"))
        if (row.get("state") != "AVAILABLE" or row.get("sample_count") != 48
                or alpha is None or alpha * sign < 0.01):
            return 0.0
        return 0.25 + 0.50 * _clamp((abs(alpha) - 0.01) / 0.04)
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


_MOTOR_CEILINGS = {
    "trend_pullback": 1.5, "volatility_breakout": 1.5,
    "mean_reversion": 0.75, "relative_strength": 0.75, "orderflow_momentum": 1.0,
}


def normalized_conflict(direction, pool, *, graduated=False):
    """Compare strongest valid evidence per side (never sum correlated votes).

    0–10 is within-motor evidence strength, not a calibrated probability.
    A single verified Killzone level scores 8; two distinct same-side
    verified levels score 10. Multiple model names on a level are one fact.
    """
    pool = pool if isinstance(pool, dict) else {}
    if graduated:
        from .strength import directional_vote, killzone_votes
        votes = [
            vote for motor in _MOTOR_CEILINGS
            if isinstance(row := pool.get(motor), dict)
            and (vote := directional_vote(motor, row)) is not None
        ]
        votes.extend(killzone_votes(pool.get("killzone")))
    else:
        votes = []
        for motor, ceiling in _MOTOR_CEILINGS.items():
            row = pool.get(motor)
            if not isinstance(row, dict):
                continue
            score = 10 * _clamp(_observation_points(motor, row) / ceiling)
            if score > 0:
                votes.append({"motor": motor, "direction": row["direction"], "score": score})

        kz = pool.get("killzone")
        levels = {"LONG": set(), "SHORT": set()}
        if isinstance(kz, dict):
            for row in kz.get("observations") or ():
                if not isinstance(row, dict):
                    continue
                side, level_id = row.get("direction"), row.get("level_id")
                if side in levels and isinstance(level_id, str) and level_id:
                    levels[side].add(level_id)
        for side, seen in levels.items():
            if seen:
                votes.append({"motor": "killzone", "direction": side,
                              "score": 10.0 if len(seen) >= 2 else 8.0,
                              "level_count": len(seen)})
    opposite = {"LONG": "SHORT", "SHORT": "LONG"}.get(direction)
    supporting = max((v["score"] for v in votes if v["direction"] == direction), default=0.0)
    opposing = max((v["score"] for v in votes if v["direction"] == opposite), default=0.0)
    gap = opposing - supporting
    # The frozen legacy scale remains available for paired replay controls.
    floor = 4.0 if graduated else 8.0
    # Avoid treating a mathematical 4.0 as below the inclusive boundary
    # because of binary round-off. Keep the original legacy comparison exact.
    veto_opposition, veto_gap = (round(opposing, 12), round(gap, 12)) if graduated else (opposing, gap)
    return {
        "direction": direction,
        "support": round(supporting, 4), "opposition": round(opposing, 4),
        "gap": round(gap, 4),
        "would_wait": bool(opposite) and veto_opposition >= floor and veto_gap >= 4.0,
        "votes": [{**v, "score": round(v["score"], 4)} for v in votes],
    }


def score_evidence(direction, pool):
    """Return directional advisory evidence without mutating any candidate.

    The score is only a bounded observation summary: it is not a probability,
    not an execution permission, and never creates or removes a setup.
    """
    peers = {
        key: item for key, item in (pool or {}).items()
        if key != "smc" and isinstance(item, dict)
    } if isinstance(pool, dict) else {}
    aligns, opposes, groups, points_by_motor = [], [], {}, {}
    for family, motors in _FAMILIES.items():
        support, oppose = (None, 0.0), (None, 0.0)
        for motor in motors:
            row = peers.get(motor, {})
            points = _observation_points(motor, row)
            if direction not in ("LONG", "SHORT") or points <= 0:
                continue
            points_by_motor[motor] = round(points, 4)
            if row.get("direction") == direction:
                aligns.append(motor)
                if points > support[1]:
                    support = motor, points
            else:
                opposes.append(motor)
                if points > oppose[1]:
                    oppose = motor, points
        net = _clamp(support[1] - oppose[1], -_FAMILY_LIMIT[family], _FAMILY_LIMIT[family])
        groups[family] = {"support": support[0], "oppose": oppose[0], "points": round(net, 4)}
    return {
        "direction": direction,
        "peers": peers,
        "supporting_motors": aligns,
        "opposing_motors": opposes,
        "motor_points": points_by_motor,
        "groups": groups,
        "net_points": round(sum(group["points"] for group in groups.values()), 4),
    }


def advisory_entry_evidence(direction, scored):
    """Translate bounded advisory points into POI-local entry weights.

    This is a pre-decision heuristic for choosing where inside a valid SMC POI
    a LIMIT belongs. It cannot create a POI, change trade direction, or bypass
    the common geometry/risk filter.
    """
    if direction not in ("LONG", "SHORT") or not isinstance(scored, dict):
        return []
    rows = []
    for family, group in (scored.get("groups") or {}).items():
        points = _finite(group.get("points")) or 0.0
        if abs(points) < 0.05:
            continue
        supportive = points > 0
        # Aligned evidence can wait for the favorable side of the POI; mixed
        # evidence asks for a quicker, less deep fill. Position is low-to-high
        # inside the POI, so the favorable side is mirrored for SHORT zones.
        if direction == "LONG":
            position = 0.18 if supportive else 0.62
        else:
            position = 0.82 if supportive else 0.38
        rows.append({
            "source": f"Advisory {family.replace('_', ' ')}",
            "bias": "SUPPORTIVE" if supportive else "COUNTERPRESSURE",
            "position": position,
            "weight": round(min(1.5, 0.35 + abs(points)), 4),
            "points": round(points, 4),
        })
    return rows


def advisory_labels(direction, scored):
    """Return one bounded supporting/opposing label per correlated family."""
    if direction not in ("LONG", "SHORT") or not isinstance(scored, dict):
        return [], []
    support, oppose = [], []
    for family, group in (scored.get("groups") or {}).items():
        points = _finite(group.get("points")) or 0.0
        if abs(points) < 0.05:
            continue
        label = f"Advisory {family.replace('_', ' ')} {direction} ({points:+.2f})"
        (support if points > 0 else oppose).append(label)
    return support, oppose


def apply_support_to_smc(candidate, pool):
    """Score strongest evidence each way, once per correlated source family.

    Advisory is applied through exactly one channel. When the pre-decision
    entry-zone channel is enabled (SMC_ADVISORY_ENTRY_EVIDENCE), advisory has
    already shifted the entry / net-RR before selection, so the post-filter
    strength adjustment is skipped here to avoid double-counting the same motor
    contribution in the final selection rank. When disabled, this is the PR
    #305 baseline: advisory adjusts strength after candidate selection only.
    """
    from config import Config
    direction = candidate.get("direction")
    scored = score_evidence(direction, pool)
    peers = scored["peers"]
    aligns = scored["supporting_motors"]
    opposes = scored["opposing_motors"]
    groups = scored["groups"]
    points_by_motor = scored["motor_points"]
    advisory_entry_channel = bool(getattr(Config, "SMC_ADVISORY_ENTRY_EVIDENCE", False))

    base = _finite(candidate.get("smc_base_quality", candidate.get("strength")))
    if base is not None and not 0 < base <= 100:
        base = None
    adjustment = 0.0
    if base is not None and not advisory_entry_channel:
        final = round(_clamp(base + sum(group["points"] for group in groups.values()), 0.0, 100.0), 4)
        candidate["strength"] = final
        adjustment = round(final - base, 4)

    candidate.update(smc_base_quality=base, smc_peer_evidence=peers,
                     smc_supporting_motors=aligns, smc_opposing_motors=opposes,
                     smc_evidence_motor_points=points_by_motor, smc_evidence_groups=groups,
                     smc_evidence_quality_adjustment=adjustment,
                     smc_evidence_entry_channel=advisory_entry_channel)
    reasons = [item for item in (candidate.get("reasons") or [])
               if not str(item).startswith(_REASON_PREFIX)]
    if points_by_motor:
        reasons.append(f"{_REASON_PREFIX} fiyat yapısı {groups['price_structure']['points']:+.2f}; "
                       f"emir akışı {groups['orderflow']['points']:+.2f}; uygulanan {adjustment:+.2f}")
    if reasons or "reasons" in candidate:
        candidate["reasons"] = reasons
