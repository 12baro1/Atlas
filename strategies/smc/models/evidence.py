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


def apply_support_to_smc(candidate, pool):
    """Attach bounded advisory confluence to the actual SMC quality score."""
    direction = candidate.get("direction")
    peers = {key: item for key, item in pool.items() if key != "smc"}
    aligns, opposes = [], []
    for key, item in peers.items():
        peer_direction = item.get("direction")
        if direction in ("LONG", "SHORT") and peer_direction in ("LONG", "SHORT"):
            (aligns if peer_direction == direction else opposes).append(key)
    candidate["smc_peer_evidence"] = peers
    candidate["smc_supporting_motors"] = aligns
    candidate["smc_opposing_motors"] = opposes
    total_votes = len(aligns) + len(opposes)
    raw_strength = candidate.get("strength")
    adjustment = 0.0
    if total_votes and isinstance(raw_strength, (int, float)) and math.isfinite(raw_strength) and 0 < raw_strength <= 100:
        vote = (len(aligns) - len(opposes)) / total_votes
        strength = min(100.0, max(0.0, raw_strength + vote))
        adjustment = round(strength - raw_strength, 4)
        candidate["strength"] = strength
        candidate["reasons"] = [*(candidate.get("reasons") or []),
            f"SMC analiz kanıtı: destek={', '.join(aligns) or 'yok'}; karşı={', '.join(opposes) or 'yok'}; kalite {adjustment:+.2f}"]
    candidate["smc_evidence_quality_adjustment"] = adjustment
