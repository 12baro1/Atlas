"""Candidate-based setup reasoning for Atlas.

Motor outputs are interpreted as scenarios, not votes. The engine creates
independent POI candidates, records the evidence chain, and selects one using
structural validity, target geometry and execution quality.
"""
import math

from config import Config
from dynamic_tp_engine import DynamicTPEngine
from execution_costs import estimate_plan_cost, estimate_stop_cost
from strategies.smc.models.killzone import entry_hint as killzone_entry_hint
from strategies.smc.models.evidence import (
    advisory_entry_evidence,
    advisory_labels,
    score_evidence,
)


class SetupReasoningEngine:
    DIRECTIONS = ("LONG", "SHORT")

    @staticmethod
    def _number(value):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return number if math.isfinite(number) else None

    @staticmethod
    def _direction(value):
        raw = str(value or "").strip().upper()
        if raw in {"LONG", "BULLISH", "BUY"}:
            return "LONG"
        if raw in {"SHORT", "BEARISH", "SELL"}:
            return "SHORT"
        return "NONE"

    @staticmethod
    def _bounds(item, source):
        if not isinstance(item, dict):
            return None
        if source in {"FVG", "HTF_FVG", "IFVG"}:
            first, second = item.get("from"), item.get("to")
        else:
            first, second = item.get("low"), item.get("high")
        try:
            low, high = sorted((float(first), float(second)))
        except (TypeError, ValueError, OverflowError):
            return None
        if not (math.isfinite(low) and math.isfinite(high) and 0 < low < high):
            return None
        return low, high

    @staticmethod
    def _module_side(module):
        if not isinstance(module, dict):
            return "NONE"
        side = SetupReasoningEngine._direction(
            module.get("direction") or module.get("bias") or module.get("directional_bias") or module.get("type")
        )
        if side != "NONE":
            return side
        best = module.get("best")
        return SetupReasoningEngine._direction(best.get("direction") or best.get("type")) if isinstance(best, dict) else "NONE"

    def _candidate_directions(self, mtf, sweep):
        directions = []
        primary = self._direction((mtf or {}).get("entry"))
        if primary != "NONE":
            primary_source = (
                "CONFIRMED_SWEEP_REVERSAL"
                if str((mtf or {}).get("entry_source", "")).upper() == "CONFIRMED_15M_REVERSAL"
                else "H4_STRUCTURE"
            )
            directions.append((primary, primary_source))
        # A counter-trend scenario is admitted only after an actual one-sided
        # sweep and a causally confirmed post-sweep structure break.
        if isinstance(sweep, dict) and sweep.get("is_sweep") and not sweep.get("ambiguous_sweep"):
            post = sweep.get("post_structure") or {}
            if post.get("confirmed"):
                reversal = self._direction(post.get("direction"))
                if reversal != "NONE" and reversal not in [side for side, _ in directions]:
                    sweep_side = str(sweep.get("sweep_side", "")).upper()
                    expected = "LONG" if sweep_side == "SELL_SIDE" or sweep.get("sell_side") else (
                        "SHORT" if sweep_side == "BUY_SIDE" or sweep.get("buy_side") else "NONE"
                    )
                    if reversal == expected:
                        directions.append((reversal, "CONFIRMED_SWEEP_REVERSAL"))
        return directions

    def _targets(self, direction, entry, liquidity, external_structure,
                 fvg=None, orderblocks=None, structure=None):
        levels = []
        expected_liquidity = "BUY_SIDE" if direction == "LONG" else "SELL_SIDE"
        for item in liquidity or []:
            if not isinstance(item, dict) or str(item.get("type", "")).upper() != expected_liquidity:
                continue
            price = self._number(item.get("price"))
            if price is not None and ((direction == "LONG" and price > entry) or (direction == "SHORT" and price < entry)):
                levels.append(price)

        expected_fvg = "BEARISH" if direction == "LONG" else "BULLISH"
        for item in fvg or []:
            if not isinstance(item, dict) or str(item.get("type", "")).upper() != expected_fvg or item.get("filled"):
                continue
            key = "from" if direction == "LONG" else "to"
            price = self._number(item.get(key))
            if price is not None and ((direction == "LONG" and price > entry) or (direction == "SHORT" and price < entry)):
                levels.append(price)

        expected_ob = "BEARISH" if direction == "LONG" else "BULLISH"
        for item in orderblocks or []:
            if not isinstance(item, dict) or str(item.get("type", "")).upper() != expected_ob or item.get("mitigated"):
                continue
            key = "low" if direction == "LONG" else "high"
            price = self._number(item.get(key))
            if price is not None and ((direction == "LONG" and price > entry) or (direction == "SHORT" and price < entry)):
                levels.append(price)

        for collection in (structure, external_structure):
            for item in collection or []:
                if not isinstance(item, dict):
                    continue
                label = str(item.get("label", "")).upper()
                price = self._number(item.get("price"))
                if price is None:
                    continue
                if direction == "LONG" and label in {"HH", "LH"} and price > entry:
                    levels.append(price)
                elif direction == "SHORT" and label in {"LL", "HL"} and price < entry:
                    levels.append(price)
        return sorted(set(levels), reverse=(direction == "SHORT"))

    def _entry_from_evidence(self, direction, low, high, optimization, default_position=0.38):
        """Choose a price inside each POI from specialist evidence, not a fixed deep-limit offset."""
        evidence = optimization.get("evidence") if isinstance(optimization, dict) else None
        if not isinstance(evidence, list) or not evidence:
            position = max(0.12, min(0.88, float(default_position)))
            return low + (high - low) * position

        weighted = [(0.50, 2.0)]
        for item in evidence:
            if not isinstance(item, dict):
                continue
            try:
                weight = max(0.0, float(item.get("weight", 0.0) or 0.0))
            except (TypeError, ValueError, OverflowError):
                weight = 0.0
            if weight <= 0:
                continue
            price = self._number(item.get("price"))
            if price is not None and low <= price <= high:
                # Evidence prices are absolute POI coordinates; keep their
                # low-to-high position unchanged for both trade directions.
                position = (price - low) / (high - low)
                weighted.append((position, weight))
                continue
            position_hint = self._number(item.get("position"))
            if position_hint is not None:
                weighted.append((max(0.12, min(0.88, position_hint)), weight))
                continue
            bias = str(item.get("bias") or "").upper()
            if bias in {"ALIGNED", "SUPPORTIVE", "CONFIRMED"}:
                weighted.append((0.62, weight))
            elif bias in {"OPPOSED", "COUNTERPRESSURE", "MANIPULATION_RISK", "WEAK"}:
                weighted.append((0.18, weight))
            elif bias == "CONTEXT":
                weighted.append((0.50, weight))

        total = sum(weight for _, weight in weighted)
        position = sum(value * weight for value, weight in weighted) / max(total, 1e-9)
        position = max(0.12, min(0.88, position))
        return low + (high - low) * position

    def _evidence(self, direction, mtf, sweep, structure, ote, htf_orderblock,
                  htf_fvg, smt, unicorn, cisd, volume_profile, institutional,
                  orderbook, correlation, market_phase, market_regime, breaker=None,
                  ifvg=None, trendline_sweep=None, eqh_eql=None, inducement=None,
                  premium_discount=None, internal_structure=None,
                  include_event_ids=False):
        supporting, opposing = [], []
        supporting_event_ids, opposing_event_ids = [], []
        seen_event_ids = set()

        def append_evidence(target, label, event_id=None):
            identity = str(event_id or "").strip()
            if identity:
                if identity in seen_event_ids:
                    return
                seen_event_ids.add(identity)
                (supporting_event_ids if target is supporting else opposing_event_ids).append(identity)
            target.append(label)

        expected = "BULLISH" if direction == "LONG" else "BEARISH"
        for label, module in (
            ("weekly", {"direction": (mtf or {}).get("weekly")}),
            ("daily", {"direction": (mtf or {}).get("daily")}),
            ("4H", {"direction": (mtf or {}).get("h4")}),
            ("SMT", smt), ("Unicorn", unicorn), ("CISD", cisd),
            ("Volume Profile", volume_profile), ("Institutional Flow", institutional),
            ("HTF Order Block", htf_orderblock), ("HTF FVG", htf_fvg),
            ("Market Regime", market_regime),
        ):
            side = self._module_side(module)
            if side == "NONE":
                continue
            event_id = None
            if isinstance(module, dict):
                event_id = module.get("event_id")
                best = module.get("best")
                if not event_id and isinstance(best, dict):
                    event_id = best.get("event_id")
                if not event_id:
                    for nested_key in ("cvd", "volume_delta", "snapshot"):
                        nested = module.get(nested_key)
                        if isinstance(nested, dict) and nested.get("event_id"):
                            event_id = nested["event_id"]
                            break
            append_evidence(
                supporting if side == direction else opposing,
                f"{label} {side}",
                event_id,
            )
        for item in breaker or []:
            if isinstance(item, dict) and item.get("breaker"):
                side = self._direction(item.get("direction") or item.get("type"))
                if side != "NONE":
                    append_evidence(
                        supporting if side == direction else opposing,
                        f"Breaker block {side}",
                        item.get("event_id"),
                    )

        for item in ifvg or []:
            if not isinstance(item, dict) or not item.get("inverted"):
                continue
            original_side = self._direction(item.get("type"))
            side = "SHORT" if original_side == "LONG" else "LONG" if original_side == "SHORT" else "NONE"
            if side != "NONE":
                append_evidence(
                    supporting if side == direction else opposing,
                    f"IFVG inversion {side}",
                    item.get("event_id"),
                )

        if isinstance(trendline_sweep, dict) and trendline_sweep.get("active"):
            side = "LONG" if str(trendline_sweep.get("direction", "")).upper() == "SELL_SIDE" else (
                "SHORT" if str(trendline_sweep.get("direction", "")).upper() == "BUY_SIDE" else "NONE"
            )
            if side != "NONE":
                append_evidence(
                    supporting if side == direction else opposing,
                    f"Trendline sweep {side}",
                    trendline_sweep.get("event_id"),
                )

        if isinstance(inducement, dict) and inducement.get("active"):
            side = self._direction(inducement.get("direction"))
            if side != "NONE":
                append_evidence(
                    supporting if side == direction else opposing,
                    f"Inducement {side}",
                    inducement.get("event_id"),
                )

        if isinstance(premium_discount, dict) and premium_discount.get("valid"):
            favorable = bool(premium_discount.get("discount")) if direction == "LONG" else bool(premium_discount.get("premium"))
            unfavorable = bool(premium_discount.get("premium")) if direction == "LONG" else bool(premium_discount.get("discount"))
            if favorable:
                append_evidence(supporting, "Premium/Discount zone favorable")
            elif unfavorable:
                append_evidence(opposing, "Premium/Discount zone unfavorable")

        if isinstance(internal_structure, list):
            internal_events = [
                item for item in internal_structure
                if isinstance(item, dict) and (item.get("choch") or item.get("bos"))
            ]
            if internal_events:
                side = self._direction(internal_events[-1].get("direction"))
                if side != "NONE":
                    append_evidence(supporting if side == direction else opposing, f"Internal structure {side}", internal_events[-1].get("event_id"))

        post = (sweep or {}).get("post_structure") or {}
        if (sweep or {}).get("is_sweep"):
            sweep_side = str((sweep or {}).get("sweep_side", "")).upper()
            sweep_direction = "LONG" if sweep_side == "SELL_SIDE" or (sweep or {}).get("sell_side") else (
                "SHORT" if sweep_side == "BUY_SIDE" or (sweep or {}).get("buy_side") else "NONE"
            )
            if bool((sweep or {}).get("ambiguous_sweep")) or (
                (sweep or {}).get("buy_side") and (sweep or {}).get("sell_side")
            ):
                sweep_direction = "NONE"
            if sweep_direction == direction:
                if post.get("confirmed"):
                    append_evidence(
                        supporting, "Liquidity sweep + confirmed post-sweep structure",
                        post.get("event_id") or (sweep or {}).get("event_id"),
                    )
                else:
                    append_evidence(
                        supporting, "Liquidity sweep without post-sweep confirmation",
                        (sweep or {}).get("event_id"),
                    )
            elif sweep_direction != "NONE":
                append_evidence(opposing, "Opposing liquidity sweep", (sweep or {}).get("event_id"))
        if isinstance(structure, list):
            events = [x for x in structure if isinstance(x, dict) and (x.get("choch") or x.get("bos"))]
            if events:
                event_side = self._direction(events[-1].get("direction"))
                if event_side != "NONE":
                    append_evidence(
                        supporting if event_side == direction else opposing,
                        f"15m {events[-1].get('label', 'structure break')} {event_side}",
                        events[-1].get("event_id"),
                    )
        reference_side = self._direction((mtf or {}).get("entry"))
        if isinstance(orderbook, dict) and (orderbook.get("active") or orderbook.get("trade_flow_active")):
            book_supportive = bool(orderbook.get("supportive"))
            book_opposing = bool(orderbook.get("opposing"))
            if reference_side != direction:
                book_supportive, book_opposing = book_opposing, book_supportive
            if book_supportive:
                append_evidence(supporting, "Order flow supports entry", orderbook.get("event_id"))
            if book_opposing:
                append_evidence(opposing, "Order flow counterpressure", orderbook.get("event_id"))
        if isinstance(correlation, dict) and correlation.get("active"):
            corr_supportive = bool(correlation.get("supportive"))
            corr_opposing = bool(correlation.get("counterpressure"))
            if reference_side != direction:
                corr_supportive, corr_opposing = corr_opposing, corr_supportive
            if corr_supportive:
                append_evidence(
                    supporting, "Cross-market correlation supports entry",
                    correlation.get("event_id"),
                )
            if corr_opposing:
                append_evidence(
                    opposing, "Cross-market counterpressure",
                    correlation.get("event_id"),
                )
        if include_event_ids:
            return supporting, opposing, supporting_event_ids, opposing_event_ids
        return supporting, opposing

    def generate(self, *, base_entry, mtf, structure, fvg, orderblocks,
                 current_price, candles=None, liquidity_sweep=None, ote=None,
                 market_regime=None, htf_orderblock=None, htf_fvg=None, smt=None,
                 unicorn=None, cisd=None, volume_profile=None, institutional=None,
                 orderbook=None, correlation=None, market_phase=None,
                 liquidity=None, external_structure=None,
                 higher_timeframe_orderblocks=None, higher_timeframe_fvg=None,
                 optimization=None, breaker=None, ifvg=None, trendline_sweep=None,
                 eqh_eql=None, inducement=None, premium_discount=None,
                 internal_structure=None, trendline_liquidity=None,
                 motor_evidence=None, smc_advisory_evidence=None):
        base_entry = base_entry if isinstance(base_entry, dict) else {}
        advisory_pool = (
            smc_advisory_evidence if isinstance(smc_advisory_evidence, dict) else {}
        )
        advisory_by_direction = {
            side: score_evidence(side, advisory_pool) for side in self.DIRECTIONS
        }
        # Advisory entry-zone influence is a single, pre-decision channel. When
        # disabled, advisory only adjusts strength after selection (post-filter
        # channel, PR #305 baseline) and is never applied to entry here, so the
        # same motor contribution cannot reach the final rank twice.
        advisory_enabled = bool(getattr(Config, "SMC_ADVISORY_ENTRY_EVIDENCE", False))
        evidence_records = [
            item for item in (motor_evidence or [])
            if isinstance(item, dict) and item.get("status") == "COMPLETED"
        ]
        motor_evidence_sources = sorted({
            str(item.get("motor")) for item in evidence_records if item.get("motor")
        })
        current = self._number(current_price)
        if current is None or current <= 0:
            return {
                "candidates": [],
                "selected": {
                    "valid": False,
                    "direction": "WAIT",
                    "reason": "Current price unavailable; main engine cannot construct a setup",
                    "entry_reason_code": "CURRENT_PRICE_UNAVAILABLE",
                },
                "reason": "current_price_unavailable",
                "motor_evidence_count": len(evidence_records),
                "motor_evidence_sources": motor_evidence_sources,
            }
        mtf = mtf if isinstance(mtf, dict) else {}
        fvg = fvg if isinstance(fvg, list) else []
        orderblocks = orderblocks if isinstance(orderblocks, list) else []
        sweep = liquidity_sweep if isinstance(liquidity_sweep, dict) else {}
        regime = market_regime if isinstance(market_regime, dict) else {}
        ote_bounds = None
        if isinstance(ote, dict):
            a, b = self._number(ote.get("fib62")), self._number(ote.get("fib79"))
            if a and b and a != b:
                ote_bounds = min(a, b), max(a, b)
        require_ote = str(regime.get("regime", "")).upper() in {"TRENDING_UP", "TRENDING_DOWN"}
        atr_value = None
        if candles:
            try:
                from utils.atr import atr as calculate_atr
                atr_value = self._number(
                    calculate_atr(candles, period=int(getattr(Config, "ATR_PERIOD", 14)))
                )
            except (TypeError, ValueError, OverflowError, ZeroDivisionError):
                pass

        candidates = []
        for direction, direction_source in self._candidate_directions(mtf, sweep):
            expected = "BULLISH" if direction == "LONG" else "BEARISH"
            poi_items = []
            breaker_items = [item for item in (breaker or []) if isinstance(item, dict) and item.get("breaker")]
            ifvg_items = []
            for item in ifvg or []:
                if not isinstance(item, dict) or not item.get("inverted"):
                    continue
                original = self._direction(item.get("type"))
                effective = "BEARISH" if original == "LONG" else "BULLISH" if original == "SHORT" else "NONE"
                if effective != "NONE":
                    ifvg_items.append({**item, "type": effective})
            unicorn_items = []
            if isinstance(unicorn, dict):
                for setup in unicorn.get("setups", []) or []:
                    if not isinstance(setup, dict) or not setup.get("valid"):
                        continue
                    zone = setup.get("zone") or {}
                    if isinstance(zone, dict):
                        side = self._direction(setup.get("direction"))
                        if side != "NONE":
                            unicorn_items.append({
                                "type": "BULLISH" if side == "LONG" else "BEARISH",
                                "low": zone.get("low"), "high": zone.get("high"),
                                "valid": True, "timeframe": setup.get("timeframe"),
                            })
            poi_groups = (
                ("ORDER_BLOCK", orderblocks), ("FVG", fvg),
                ("HTF_ORDER_BLOCK", higher_timeframe_orderblocks or []),
                ("HTF_FVG", higher_timeframe_fvg or []),
                ("BREAKER", breaker_items), ("IFVG", ifvg_items),
                ("UNICORN", unicorn_items),
            )
            for source, items in poi_groups:
                for index, item in enumerate(items):
                    if not isinstance(item, dict):
                        continue
                    if str(item.get("type", "")).upper() != expected:
                        continue
                    if item.get("mitigated") if source in {"ORDER_BLOCK", "HTF_ORDER_BLOCK"} else item.get("filled") if source in {"FVG", "HTF_FVG"} else False:
                        continue
                    bounds = self._bounds(item, "FVG" if source in {"FVG", "HTF_FVG", "IFVG"} else "OB")
                    if not bounds:
                        continue
                    low, high = bounds
                    ote_overlap = bool(ote_bounds and ote_bounds[0] <= high and ote_bounds[1] >= low)
                    if require_ote and direction == self._direction(mtf.get("entry")) and ote_bounds and not ote_overlap:
                        continue
                    poi_items.append((source, index, item, low, high, ote_overlap))
            for source, index, item, low, high, ote_overlap in poi_items:
                inside = low <= current <= high
                post = sweep.get("post_structure") or {}
                sweep_expected = (direction == "LONG" and bool(sweep.get("sell_side"))) or (
                    direction == "SHORT" and bool(sweep.get("buy_side"))
                )
                market_confirmed = bool(
                    sweep.get("is_sweep") and sweep_expected and post.get("confirmed")
                    and self._direction(post.get("direction")) == direction
                )
                support, opposition, support_event_ids, opposition_event_ids = self._evidence(
                    direction, mtf, sweep, structure, ote, htf_orderblock, htf_fvg,
                    smt, unicorn, cisd, volume_profile, institutional, orderbook,
                    correlation, market_phase, regime, breaker=breaker,
                    ifvg=ifvg, trendline_sweep=trendline_sweep, eqh_eql=eqh_eql,
                    inducement=inducement, premium_discount=premium_discount,
                    internal_structure=internal_structure, include_event_ids=True,
                )
                # Advisory models are read-only observations. They can shape the
                # price selected inside an already-valid POI, but never create a
                # direction or a POI of their own.
                scored_advisory = advisory_by_direction[direction]
                advisory_support, advisory_opposition = advisory_labels(
                    direction, scored_advisory
                )
                advisory_entry = advisory_entry_evidence(direction, scored_advisory)
                # Keep specialist price levels and add the full directional evidence
                # from the main reasoner, including motors unavailable to EntryOptimizer.
                entry_evidence = [
                    item for item in ((optimization or {}).get("evidence") or [])
                    if isinstance(item, dict) and item.get("price") is not None
                ] if isinstance(optimization, dict) else []
                entry_evidence.extend(
                    {"source": label, "bias": "SUPPORTIVE", "weight": 1.0}
                    for label in support
                )
                entry_evidence.extend(
                    {"source": label, "bias": "COUNTERPRESSURE", "weight": 1.0}
                    for label in opposition
                )
                # Advisory entry-zone weights are applied only when the
                # pre-decision channel is enabled; otherwise advisory never
                # touches the entry (post-filter strength channel remains).
                if advisory_enabled:
                    entry_evidence.extend(advisory_entry)
                killzone_hint = None
                if Config.KILLZONE_ENABLED and not (inside and market_confirmed):
                    killzone_hint = killzone_entry_hint(
                        direction, low, high, (advisory_pool.get("killzone") or {}).get("observations"),
                    )
                    if killzone_hint:
                        entry_evidence.append(killzone_hint)
                candidate_optimization = {"evidence": entry_evidence}
                if direction == "LONG":
                    if inside and market_confirmed:
                        entry_price = current
                    elif inside:
                        # No sweep is not a veto: wait for a deeper retrace
                        # inside the same valid POI instead of discarding it.
                        entry_price = low + (high - low) * 0.38
                    else:
                        entry_price = high
                    # Stop must invalidate the full overlapping OTE/POI zone.
                    # ATR is only a small optional clearance, never the stop anchor.
                    stop_reference = min(low, ote_bounds[0]) if ote_overlap and ote_bounds else low
                    stop_source = "ote_invalidation" if stop_reference < low else f"{source.lower()}_invalidation"
                else:
                    if inside and market_confirmed:
                        entry_price = current
                    elif inside:
                        entry_price = high - (high - low) * 0.38
                    else:
                        entry_price = low
                    # Stop must invalidate the full overlapping OTE/POI zone.
                    # ATR is only a small optional clearance, never the stop anchor.
                    stop_reference = max(high, ote_bounds[1]) if ote_overlap and ote_bounds else high
                    stop_source = "ote_invalidation" if stop_reference > high else f"{source.lower()}_invalidation"

                # Re-score every candidate POI with the same specialist evidence.
                # The optimizer's one-zone price is reused only for that exact POI;
                # other POIs receive their own evidence-weighted price.
                optimized_price = self._number((optimization or {}).get("optimized_entry")) if isinstance(optimization, dict) else None
                base_zone = base_entry.get("poi_zone") if isinstance(base_entry.get("poi_zone"), dict) else {}
                base_source = str(base_entry.get("poi_source") or "").upper()
                same_base_poi = (
                    self._direction(base_entry.get("direction")) == direction
                    and base_source == source
                    and self._number(base_zone.get("low")) == low
                    and self._number(base_zone.get("high")) == high
                )
                if not (inside and market_confirmed):
                    if not killzone_hint and optimized_price is not None and same_base_poi and low <= optimized_price <= high:
                        entry_price = optimized_price
                    elif entry_evidence:
                        entry_price = self._entry_from_evidence(
                            direction, low, high, candidate_optimization,
                            default_position=0.38 if inside else 0.50,
                        )

                # An inside-POI LIMIT must remain on the retracement side
                # of current price. Evidence weighting may otherwise place a
                # SHORT entry below spot (or LONG above spot), invalidating it.
                if inside and not market_confirmed:
                    clearance = max((high - low) * 0.02, abs(current) * 1e-6)
                    if direction == "SHORT":
                        entry_price = max(entry_price, min(high, current + clearance))
                    else:
                        entry_price = min(entry_price, max(low, current - clearance))

                # A confirmed reversal also depends on the sweeping candle's wick.
                sweep_extreme = self._number(sweep.get("sweep_extreme"))
                if market_confirmed and not sweep.get("ambiguous_sweep") and sweep_extreme is not None:
                    if (
                        direction == "LONG" and sweep.get("sweep_side") == "SELL_SIDE"
                        and 0 < sweep_extreme < stop_reference
                    ) or (
                        direction == "SHORT" and sweep.get("sweep_side") == "BUY_SIDE"
                        and sweep_extreme > stop_reference
                    ):
                        stop_reference = sweep_extreme
                        stop_source = "sweep_wick_invalidation"

                # Apply clearance and the ATR floor after the entry and anchor are final.
                natural_risk = abs(entry_price - stop_reference)
                min_risk = (
                    atr_value * float(getattr(Config, "MIN_STOP_ATR_MULTIPLIER", 0.75))
                    if atr_value
                    else 0.0
                )
                structural_clearance = (
                    atr_value * float(getattr(Config, "STOP_STRUCTURE_BUFFER_ATR", 0.10))
                    if atr_value
                    else 0.0
                )
                # Keep a price-scaled margin for the risk engine's strict floor comparison.
                atr_buffer = max(structural_clearance, min_risk * (1.0 + 1e-9) - natural_risk)
                if direction == "LONG":
                    stop = stop_reference - atr_buffer
                else:
                    stop = stop_reference + atr_buffer
                executable = (
                    (inside and market_confirmed)
                    or (direction == "LONG" and current > entry_price)
                    or (direction == "SHORT" and current < entry_price)
                )
                if not executable or entry_price <= 0 or stop <= 0:
                    continue
                risk = abs(entry_price - stop)
                if risk <= 0 or (direction == "LONG" and stop >= entry_price) or (
                    direction == "SHORT" and stop <= entry_price
                ):
                    continue

                support.append(f"{source} POI supports {direction}")
                market_context = []
                if isinstance(market_phase, dict) and market_phase.get("phase"):
                    market_context.append(f"Market phase: {market_phase.get('phase')}")
                if isinstance(eqh_eql, dict) and eqh_eql.get("active"):
                    market_context.append("EQH/EQL liquidity cluster active")
                if isinstance(premium_discount, dict) and premium_discount.get("valid"):
                    zone_name = "Discount" if premium_discount.get("discount") else "Premium" if premium_discount.get("premium") else "Equilibrium"
                    market_context.append(f"Premium/Discount: {zone_name}")
                active_trendline_pools = [
                    item for item in (trendline_liquidity or [])
                    if isinstance(item, dict) and item.get("price") is not None
                ]
                if active_trendline_pools:
                    market_context.append(f"Trendline liquidity pools: {len(active_trendline_pools)}")
                # Advisory labels appear in context only when the pre-decision
                # channel is enabled; otherwise advisory is post-filter only.
                if advisory_enabled:
                    market_context.extend(advisory_support + advisory_opposition)
                if killzone_hint:
                    market_context.append(killzone_hint["source"] + " (SMC giriş kanıtı)")
                # Counterpressure is already reflected in the evidence-weighted
                # price above; do not overwrite it with the same fixed 38% level.
                entry_depth_reason = None
                if opposition and not (inside and market_confirmed):
                    entry_depth_reason = "Karşı baskı ve uzman motor kanıtları POI içi girişe yansıtıldı"

                risk = abs(entry_price - stop)
                if risk <= 0 or (direction == "LONG" and stop >= entry_price) or (
                    direction == "SHORT" and stop <= entry_price
                ):
                    continue

                target_fvg = list(fvg) + list(higher_timeframe_fvg or [])
                target_obs = list(orderblocks) + list(higher_timeframe_orderblocks or [])
                target_liquidity = list(liquidity or []) + list(trendline_liquidity or [])
                # First collect structurally valid targets relative to the planned
                # entry. Then remove levels already crossed by spot before a LIMIT
                # can fill. Targets for either order type must still be ahead of
                # current spot in the trade direction; otherwise they were reached
                # before the pending order could execute.
                potential_targets = self._targets(
                    direction, entry_price, target_liquidity, external_structure,
                    fvg=target_fvg, orderblocks=target_obs, structure=structure,
                )
                candidate_entry_type = "MARKET" if inside and market_confirmed else "LIMIT"
                targets = [
                    price for price in potential_targets
                    if (direction == "LONG" and price > current)
                    or (direction == "SHORT" and price < current)
                ]
                # If valid structural levels existed but all were already crossed,
                # this is a stale setup: do not issue an executable signal.
                if potential_targets and not targets:
                    continue
                # Use the same objective clustering as the final DynamicTPEngine:
                # TP1 is the nearest meaningful opposing objective; TP2/TP3 must
                # represent separate price clusters rather than adjacent ticks.
                targets = DynamicTPEngine().select_structural_targets(
                    direction=direction,
                    entry=entry_price,
                    risk=risk,
                    targets=targets,
                    atr_snapshot=atr_value or 0.0,
                )
                projected_rr = abs(targets[-1] - entry_price) / risk if targets else None
                target_map = {
                    f"tp{index}": price
                    for index, price in enumerate(targets[:3], start=1)
                }
                # Keep candidate net-RR estimates on the same TP allocation
                # policy as RiskEngine and realized trade outcomes.
                raw_cost_weights = getattr(
                    Config, "SIGNAL_OUTCOME_PARTIAL_WEIGHTS", "0.5,0.3,0.2"
                )
                weight_names = ("tp1", "tp2", "tp3")
                if isinstance(raw_cost_weights, dict):
                    cost_weights = {
                        name: raw_cost_weights.get(name, 1.0)
                        for name in weight_names
                    }
                elif isinstance(raw_cost_weights, str):
                    cost_weights = dict(zip(weight_names, raw_cost_weights.split(",")))
                elif isinstance(raw_cost_weights, (list, tuple)):
                    cost_weights = dict(zip(weight_names, raw_cost_weights))
                else:
                    cost_weights = {"tp1": 0.5, "tp2": 0.3, "tp3": 0.2}
                maker_fee = getattr(Config, "MAKER_FEE_RATE", 0.0002)
                taker_fee = getattr(Config, "TAKER_FEE_RATE", 0.0005)
                spread_rate = getattr(Config, "STOP_SPREAD_BUFFER_RATE", 0.0002)
                slippage_rate = getattr(Config, "STOP_SLIPPAGE_BUFFER_RATE", 0.0003)
                plan_cost = estimate_plan_cost(
                    entry_price=entry_price, targets=target_map,
                    weights=cost_weights, entry_type=candidate_entry_type,
                    maker_fee_rate=maker_fee, taker_fee_rate=taker_fee,
                    spread_rate=spread_rate, slippage_rate=slippage_rate,
                )
                stop_cost = estimate_stop_cost(
                    entry_price=entry_price, stop_price=stop,
                    entry_type=candidate_entry_type,
                    maker_fee_rate=maker_fee, taker_fee_rate=taker_fee,
                    spread_rate=spread_rate, slippage_rate=slippage_rate,
                )
                execution_cost_rr = float(plan_cost.get("total", 0.0)) / risk
                stop_cost_rr = float(stop_cost.get("total", 0.0)) / risk
                nearest_target_rr = abs(targets[0] - entry_price) / risk if targets else None
                net_first_target_rr = (
                    nearest_target_rr - execution_cost_rr
                    if nearest_target_rr is not None else None
                )
                net_projected_rr = (
                    projected_rr - execution_cost_rr
                    if projected_rr is not None else None
                )

                structure_events = [
                    event for event in (structure or [])
                    if isinstance(event, dict) and (event.get("choch") or event.get("bos"))
                ]
                latest_structure = structure_events[-1] if structure_events else {}
                structure_aligned = self._direction(latest_structure.get("direction")) == direction
                orderflow_supportive = bool(
                    isinstance(orderbook, dict) and (
                        orderbook.get("supportive") if self._direction(mtf.get("entry")) == direction
                        else orderbook.get("opposing")
                    )
                )
                candidate_distance = abs(entry_price - current)
                atr_distance = candidate_distance / atr_value if atr_value and atr_value > 0 else None
                distance_pct = candidate_distance / current if current > 0 else None
                max_setup_distance_atr = float(getattr(Config, "MAX_SETUP_ENTRY_DISTANCE_ATR", 2.0))
                max_setup_distance_pct = float(getattr(Config, "MAX_SETUP_ENTRY_DISTANCE_PERCENT", 0.05))
                distance_exceeded = (
                    distance_pct is not None and distance_pct > max_setup_distance_pct
                ) or (
                    atr_distance is not None and atr_distance > max_setup_distance_atr
                )
                execution_eligible = not distance_exceeded
                distance_label = (
                    "YAKIN GİRİŞ"
                    if distance_pct is not None and distance_pct <= 0.02
                    and (atr_distance is None or atr_distance <= 2.0)
                    else "UZAK GİRİŞ"
                )
                entry_type_reason = (
                    "Süpürme sonrası reclaim POI içinde doğrulandı"
                    if inside and market_confirmed
                    else entry_depth_reason or (
                        "Süpürme olmadan POI içi derin LIMIT; 15m kanıtları yürütme girdisi"
                        if inside else "Fiyatın seçilen POI giriş bölgesine dönmesi gerekiyor"
                    )
                )
                candidate = {
                    "valid": True, "direction": direction, "entry": entry_price,
                    "stop_loss": stop, "stop_source": stop_source,
                    "entry_type": "MARKET" if inside and market_confirmed else "LIMIT",
                    "entry_type_reason": entry_type_reason,
                    "requires_pullback": not (inside and market_confirmed),
                    "poi_source": source, "poi_zone": {"low": low, "high": high},
                    "ote_confluence": ote_overlap, "stop_buffer": atr_buffer,
                    "entry_zone_crossed": False,
                    "entry_too_far": bool(distance_exceeded),
                    "execution_eligible": execution_eligible,
                    "entry_reason_code": "ENTRY_READY" if execution_eligible else "ENTRY_TOO_FAR",
                    "score": max(50, int(base_entry.get("score", 50) or 50)),
                    "reason": "Structurally valid POI candidate",
                    "checks": list(base_entry.get("checks") or []),
                    "setup_candidate_id": f"{direction}:{source}:{index}",
                    "direction_source": direction_source,
                    "confirmed_sweep_reversal": direction_source == "CONFIRMED_SWEEP_REVERSAL",
                    "projected_target": targets[-1] if targets else None,
                    "projected_rr": projected_rr,
                    "estimated_execution_cost_rr": round(execution_cost_rr, 4),
                    "estimated_stop_cost_rr": round(stop_cost_rr, 4),
                    "net_first_target_rr": round(net_first_target_rr, 4) if net_first_target_rr is not None else None,
                    "net_projected_rr": round(net_projected_rr, 4) if net_projected_rr is not None else None,
                    "execution_economics_valid": bool(net_first_target_rr is not None and net_first_target_rr > 0),
                    "structure_aligned": structure_aligned,
                    "orderflow_supportive": orderflow_supportive,
                    "killzone_advisory": killzone_hint,
                    "smc_advisory_supporting_motors": list(scored_advisory["supporting_motors"]),
                    "smc_advisory_opposing_motors": list(scored_advisory["opposing_motors"]),
                    "smc_advisory_motor_points": dict(scored_advisory["motor_points"]),
                    "smc_advisory_groups": {
                        family: dict(group)
                        for family, group in scored_advisory["groups"].items()
                    },
                    "smc_advisory_net_points": scored_advisory["net_points"],
                    # entry_used is True only when the pre-decision channel is
                    # enabled AND advisory actually shifted this candidate's
                    # entry; otherwise advisory never touched the entry.
                    "smc_advisory_entry_used": bool(advisory_enabled and advisory_entry),
                    "counterpressure_adjusted": bool(entry_depth_reason),
                    "entry_depth_reason": entry_depth_reason,
                    "entry_distance_pct": round(distance_pct * 100, 4) if distance_pct is not None else None,
                    "entry_distance_atr": round(atr_distance, 3) if atr_distance is not None else None,
                    "entry_distance_label": distance_label,
                    "supporting_evidence": support,
                    "opposing_evidence": opposition,
                    "supporting_event_ids": support_event_ids,
                    "opposing_event_ids": opposition_event_ids,
                    "motor_evidence_sources": motor_evidence_sources,
                    "market_context": market_context,
                    "reasoning": (
                        f"{direction} {source}: POI {low:g}-{high:g}; "
                        + ("süpürme sonrası dönüş teyitli" if inside and market_confirmed else
                           "POI içinden derin LIMIT bekleniyor" if inside else
                           "fiyatın POI bölgesine geri çekilmesi bekleniyor")
                        + (f"; {entry_depth_reason}" if entry_depth_reason else "")
                    ),
                }
                candidates.append(candidate)

        if not candidates:
            return {
                "candidates": [],
                "selected": {
                    "valid": False,
                    "direction": "WAIT",
                    "reason": "No structurally valid POI candidate",
                    "entry_reason_code": "NO_MAIN_ENGINE_SETUP",
                },
                "reason": "no_structurally_valid_poi",
                "motor_evidence_count": len(evidence_records),
            "motor_evidence_sources": motor_evidence_sources,
            }

        # Structurally valid distant POIs remain in candidates for diagnostics,
        # but only execution-eligible candidates with sufficient net edge after
        # costs may become the selected setup. This filters out marginal setups
        # where execution costs consume the RR edge - a risk/reward quality
        # filter, not an artificial trade-count reduction.
        min_setup_net_rr = float(getattr(Config, "MIN_SETUP_NET_RR", 2.0))
        eligible_candidates = [
            item for item in candidates
            if item.get("execution_eligible", True)
            and item.get("execution_economics_valid", False)
            and item.get("net_projected_rr") is not None
            and item.get("net_projected_rr") >= min_setup_net_rr
        ]
        if not eligible_candidates:
            # Candidates exist but none pass the net-RR quality filter, or all
            # are too far from current price. Return WAIT with no target.
            nearest = min(candidates, key=lambda item: abs(item["entry"] - current)) if candidates else None
            return {
                "candidates": candidates,
                "selected": {
                    "valid": False,
                    "direction": "WAIT",
                    "reason": (
                        "All structurally valid POIs are too far from current market price"
                        if nearest and nearest.get("entry_too_far")
                        else "No setup meets minimum net RR after execution costs"
                    ),
                    "entry_reason_code": "ENTRY_TOO_FAR" if (nearest and nearest.get("entry_too_far")) else "NET_RR_BELOW_MINIMUM",
                    "projected_target": None,
                    "projected_rr": None,
                    "nearest_candidate_distance_pct": nearest.get("entry_distance_pct") if nearest else None,
                    "nearest_candidate_distance_atr": nearest.get("entry_distance_atr") if nearest else None,
                },
                "reason": "no_eligible_candidates",
                "motor_evidence_count": len(evidence_records),
                "motor_evidence_sources": motor_evidence_sources,
            }

        # Main authority ranks trade quality among actionable-distance candidates.
        # Distance is a hard execution boundary, not merely a late tie-breaker.
        def rank(candidate):
            net_rr = candidate.get("net_projected_rr")
            first_rr = candidate.get("net_first_target_rr")
            distance = abs(candidate["entry"] - current) / current
            evidence_balance = (
                len(candidate.get("supporting_evidence") or [])
                - len(candidate.get("opposing_evidence") or [])
            )
            return (
                candidate.get("projected_target") is not None,
                candidate.get("execution_economics_valid", False),
                first_rr if first_rr is not None else -1.0,
                net_rr if net_rr is not None else -1.0,
                candidate.get("structure_aligned", False),
                candidate.get("direction_source") == "CONFIRMED_SWEEP_REVERSAL",
                candidate.get("ote_confluence", False),
                evidence_balance,
                candidate.get("orderflow_supportive", False),
                candidate.get("poi_source") in {"ORDER_BLOCK", "HTF_ORDER_BLOCK"},
                -distance,
            )
        selected = max(eligible_candidates, key=rank)
        selected = dict(selected)
        selected["reasoning"] = selected["reasoning"] + (
            f"; {len(candidates)} candidates compared; selected by target geometry, "
            "projected R, confirmed structure and POI location"
        )
        return {
            "candidates": candidates,
            "selected": selected,
            "reason": "best_structural_candidate",
            "motor_evidence_count": len(evidence_records),
            "motor_evidence_sources": motor_evidence_sources,
        }
