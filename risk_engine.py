"""
risk_engine.py
Atlas Risk Engine v4
"""

import logging
import math

from core.analysis_utils import clamp
from rr_engine import RREngine
from utils.atr import atr as calculate_atr
from config import Config
from execution_costs import estimate_plan_cost, estimate_stop_cost
from target_ladder import KEYS, FOUR_WEIGHTS, four_weights_by_price

class RiskEngine:

    def __init__(self):
        self.rr_engine = RREngine()
        self.logger = logging.getLogger("atlas.risk")


    def _resolve_partial_exit_weights(self, rr_by_tp, *, four_weights=None):
        """Match the signal journal's normalized TP exit weights."""
        four = "tp4" in (rr_by_tp or {})
        names = KEYS if four else KEYS[:3]
        raw = (four_weights or FOUR_WEIGHTS) if four else getattr(Config, "SIGNAL_OUTCOME_PARTIAL_WEIGHTS", "0.5,0.3,0.2")
        if isinstance(raw, dict):
            supplied = [raw.get(name, 1.0) for name in names]
        elif isinstance(raw, str):
            supplied = raw.split(",")
        elif isinstance(raw, (list, tuple)):
            supplied = list(raw)
        else:
            supplied = []

        parsed = {}
        for index, name in enumerate(names):
            value = supplied[index] if index < len(supplied) else 1.0
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                number = 0.0
            parsed[name] = number if math.isfinite(number) and number > 0 else 0.0

        available = [name for name in names if name in (rr_by_tp or {})]
        if not available:
            return {}, None

        total = sum(parsed[name] for name in available)
        if not math.isfinite(total) or total <= 0:
            parsed = {name: 1.0 for name in available}
            total = float(len(available))

        normalized = {name: parsed[name] / total for name in available}
        weighted_rr = sum(float(rr_by_tp[name]) * normalized[name] for name in available)
        return normalized, weighted_rr

    def reconcile_final_geometry_payload(self, risk, entry, stop_loss, targets):
        """Final geometri kilitlendikten sonra türetilmiş risk metriklerini tazele.

        finalize_setup_geometry SL/TP merdivenini dedupe edip yeniden sıraladığı
        için payload içindeki rr/weighted_rr/weighted_net_rr/position_size değerleri
        önceki (bayat) geometriye ait kalabilir. Bu metrikler burada YENİDEN
        hesaplanır; analyze() ile aynı altyapı ve aynı maliyet modeli kullanılır
        (RREngine.calculate_breakdown, _resolve_partial_exit_weights,
        estimate_plan_cost, estimate_stop_cost). Maliyet sıfırdan bir kez dahil
        edilir; mevcut değerler üzerinden tekrar düşülmez (çift sayım yok).

        Dönüş: güncellenmiş risk payload'ı (yerinde değiştirir).
        """
        if not isinstance(risk, dict):
            return risk
        try:
            entry_price = float(entry)
            final_stop = float(stop_loss)
        except (TypeError, ValueError, OverflowError):
            return risk
        if not (math.isfinite(entry_price) and math.isfinite(final_stop) and entry_price > 0 and final_stop > 0):
            return risk
        risk_distance = abs(entry_price - final_stop)
        if risk_distance <= 0:
            return risk

        resolved_entry_type = str(risk.get("entry_type") or "LIMIT").upper()

        def _payload_rate(name, config_name, default):
            value = risk.get(name)
            try:
                return float(value) if value is not None else float(getattr(Config, config_name, default))
            except (TypeError, ValueError, OverflowError):
                return float(getattr(Config, config_name, default))

        maker_fee_rate = _payload_rate("maker_fee_rate", "MAKER_FEE_RATE", 0.0002)
        taker_fee_rate = _payload_rate("taker_fee_rate", "TAKER_FEE_RATE", 0.0005)
        spread_rate = _payload_rate("spread_rate", "STOP_SPREAD_BUFFER_RATE", 0.0002)
        slippage_rate = _payload_rate("slippage_rate", "STOP_SLIPPAGE_BUFFER_RATE", 0.0003)

        if not all(math.isfinite(rate) and 0 <= rate < 1 for rate in
                   (maker_fee_rate, taker_fee_rate, spread_rate, slippage_rate)):
            risk.update(risk_setup_valid=False, final_geometry_reconciled=False,
                        risk_setup_reason="Invalid execution cost rate")
            return risk

        tp_values = {}
        if isinstance(targets, dict):
            for name in KEYS:
                try:
                    value = float(targets.get(name))
                except (TypeError, ValueError, OverflowError):
                    value = None
                if value is not None and math.isfinite(value) and value > 0:
                    tp_values[name] = value

        rr = None
        net_rr = None
        weighted_rr = None
        weighted_net_rr = None
        partial_exit_weights = {}
        plan_cost = None
        fee_in_r = None
        risk["tp1_net_rr"] = None

        rr_breakdown = self.rr_engine.calculate_breakdown(
            entry=entry_price,
            stop_loss=final_stop,
            tp1=tp_values.get("tp1"),
            tp2=tp_values.get("tp2"),
            tp3=tp_values.get("tp3"), tp4=tp_values.get("tp4"),
            selection_rule=str(risk.get("rr_selection_rule") or "max_rr"),
        )

        if rr_breakdown is not None:
            rr = rr_breakdown["selected_rr"]
            rr_by_tp = rr_breakdown.get("rr_by_tp") or {}
            risk["rr_by_tp"] = rr_by_tp
            risk["rr1"] = rr_by_tp.get("tp1")
            risk["rr2"] = rr_by_tp.get("tp2")
            risk["rr3"] = rr_by_tp.get("tp3")
            risk["selected_tp"] = rr_breakdown.get("selected_tp")
            risk["selected_rr"] = rr_breakdown.get("selected_rr")
            risk["target_max_rr"] = rr_breakdown.get("selected_rr")
            risk["rr"] = rr
            risk["rr_basis"] = "max_target"

            price_weights = (four_weights_by_price(
                "LONG" if entry_price > final_stop else "SHORT",
                [tp_values.get(key) for key in KEYS],
            ) if "tp4" in rr_by_tp and all(k in tp_values for k in KEYS) else None)
            partial_exit_weights, weighted_rr = self._resolve_partial_exit_weights(
                rr_by_tp, four_weights=price_weights,
            )
            if price_weights:
                risk["partial_exit_weight_basis"] = "price_rank"
            else:
                risk.pop("partial_exit_weight_basis", None)
            if weighted_rr is not None:
                plan_cost = estimate_plan_cost(
                    entry_price=entry_price,
                    targets=tp_values,
                    weights=partial_exit_weights,
                    entry_type=resolved_entry_type,
                    maker_fee_rate=maker_fee_rate,
                    taker_fee_rate=taker_fee_rate,
                    spread_rate=spread_rate,
                    slippage_rate=slippage_rate,
                )
                fee_in_r = plan_cost["total"] / risk_distance
                # Net R includes planned TP-path costs and worst-case stop-exit
                # friction. estimate_stop_cost includes entry fees, already
                # charged in plan_cost, so only its stop-exit portion is added
                # to the losing-risk denominator.
                stop_cost_for_rr = estimate_stop_cost(
                    entry_price=entry_price,
                    stop_price=final_stop,
                    entry_type=resolved_entry_type,
                    maker_fee_rate=maker_fee_rate,
                    taker_fee_rate=taker_fee_rate,
                    spread_rate=spread_rate,
                    slippage_rate=slippage_rate,
                )
                stop_exit_cost = max(
                    0.0, stop_cost_for_rr["total"] - stop_cost_for_rr["entry_fee"]
                )
                net_reward_quote = weighted_rr * risk_distance - plan_cost["total"]
                net_risk_quote = risk_distance + stop_exit_cost
                weighted_net_rr = (
                    round(net_reward_quote / net_risk_quote, 4)
                    if net_risk_quote > 0 else None
                )
                tp1 = tp_values.get("tp1")
                if tp1 is not None and rr_by_tp.get("tp1") is not None and net_risk_quote > 0:
                    tp1_cost = estimate_plan_cost(
                        entry_price=entry_price, targets={"tp1": tp1}, weights={"tp1": 1.0},
                        entry_type=resolved_entry_type, maker_fee_rate=maker_fee_rate,
                        taker_fee_rate=taker_fee_rate, spread_rate=spread_rate,
                        slippage_rate=slippage_rate,
                    )
                    risk["tp1_net_rr"] = (abs(tp1 - entry_price) - tp1_cost["total"]) / net_risk_quote
                net_rr = weighted_net_rr
                risk["weighted_rr"] = round(weighted_rr, 4)
                risk["weighted_net_rr"] = weighted_net_rr
                risk["net_rr"] = net_rr
                risk["execution_rr"] = weighted_net_rr
                risk["cost_drag_rr"] = round(fee_in_r, 4)
                risk["plan_cost_quote_per_unit"] = round(plan_cost["total"], 10)
            else:
                risk["weighted_rr"] = None
                risk["weighted_net_rr"] = None
                risk["net_rr"] = None
                risk["execution_rr"] = rr
                risk["cost_drag_rr"] = None
                risk["plan_cost_quote_per_unit"] = None
        else:
            for name in (
                "rr_by_tp", "rr1", "rr2", "rr3", "selected_tp", "selected_rr",
                "rr", "target_max_rr", "net_rr", "weighted_rr", "weighted_net_rr",
                "execution_rr", "cost_drag_rr", "plan_cost_quote_per_unit", "rr_basis",
            ):
                risk[name] = None
        risk["partial_exit_weights"] = dict(partial_exit_weights)

        # Pozisyon boyutu nihai net-RR ve nihai stop mesafesine göre yeniden ölçeklenir.
        minimum_net_rr = _payload_rate("minimum_net_rr", "MINIMUM_NET_RR", 1.5)
        risk_reduction_factor = 1.0
        if net_rr is not None and minimum_net_rr > 0 and net_rr < minimum_net_rr:
            risk_reduction_factor = clamp(net_rr / minimum_net_rr, 0.0, 1.0)

        base_risk_percent = _payload_rate("risk_percent_base", "RISK_PERCENT", 1.0)
        effective_risk_percent = max(0.0, base_risk_percent * risk_reduction_factor)
        account_balance = float(getattr(Config, "INITIAL_BALANCE", 1000.0))
        target_capital_at_risk = account_balance * (effective_risk_percent / 100)

        stop_cost = estimate_stop_cost(
            entry_price=entry_price,
            stop_price=final_stop,
            entry_type=resolved_entry_type,
            maker_fee_rate=maker_fee_rate,
            taker_fee_rate=taker_fee_rate,
            spread_rate=spread_rate,
            slippage_rate=slippage_rate,
        )
        stop_execution_cost_r = stop_cost["total"] / risk_distance
        max_stop_execution_cost_r = max(
            0.0, float(getattr(Config, "MAX_STOP_EXECUTION_COST_R", 0.50))
        )
        risk["stop_execution_cost_r"] = round(stop_execution_cost_r, 4)
        risk["max_stop_execution_cost_r"] = max_stop_execution_cost_r
        if max_stop_execution_cost_r > 0 and stop_execution_cost_r > max_stop_execution_cost_r:
            invalid = self._invalid_risk_setup(
                entry_price, final_stop,
                side=str(risk.get("side") or ("LONG" if entry_price > final_stop else "SHORT")),
                reason="Execution cost exceeds stop-risk budget",
                atr=float(risk.get("atr") or 0.0),
                minimum_stop_distance=float(risk.get("minimum_stop_distance") or 0.0),
                tick_size=float(risk.get("tick_size") or 0.0),
                spread_buffer=float(risk.get("spread_buffer") or 0.0),
                slippage_buffer=float(risk.get("slippage_buffer") or 0.0),
                requested_risk=risk_distance,
                execution_cost_r=stop_execution_cost_r,
                max_execution_cost_r=max_stop_execution_cost_r,
                stop_adjusted=bool(risk.get("stop_adjusted")),
            )
            risk.update(invalid)
            return risk
        minimum_tick_distance = risk.get("minimum_tick_distance")
        try:
            minimum_tick_distance = float(minimum_tick_distance) if minimum_tick_distance is not None else 1e-12
        except (TypeError, ValueError, OverflowError):
            minimum_tick_distance = 1e-12
        effective_risk_per_unit = max(risk_distance + stop_cost["total"], minimum_tick_distance)
        position_size_raw = target_capital_at_risk / effective_risk_per_unit

        try:
            sizing_factor = float(risk.get("sizing_factor")) if risk.get("sizing_factor") is not None else 1.0
        except (TypeError, ValueError, OverflowError):
            sizing_factor = 1.0
        adjusted_position_size = position_size_raw * sizing_factor
        max_position_size_limit = _payload_rate("position_size_limit", "MAX_POSITION_SIZE", 1000.0)
        capped_position_size = min(adjusted_position_size, max_position_size_limit)

        risk["risk"] = round(risk_distance, 8)
        risk["stop_atr_ratio"] = round(risk_distance / float(risk.get("atr") or 0.0), 4) if float(risk.get("atr") or 0.0) > 0 else None
        risk["risk_percent"] = round(effective_risk_percent, 4)
        risk["risk_reduction_factor"] = round(risk_reduction_factor, 4)
        risk["capital_at_risk_target"] = round(target_capital_at_risk, 2)
        risk["position_size_raw"] = round(position_size_raw, 4)
        risk["position_size_pre_cap"] = round(adjusted_position_size, 4)
        risk["position_size"] = round(capped_position_size, 4)
        risk["position_size_capped"] = capped_position_size < adjusted_position_size
        risk["capital_at_risk"] = round(capped_position_size * effective_risk_per_unit, 2)
        risk["stop_cost_quote_per_unit"] = round(stop_cost["total"], 10)
        risk["stop_cost_breakdown"] = stop_cost
        risk["effective_risk_per_unit"] = round(effective_risk_per_unit, 8)
        # The pool persists these fields on first publication. Without the
        # model identifier the journal would charge the legacy flat rate.
        risk.update(cost_model="per_fill_maker_taker_with_market_friction",
                    maker_fee_rate=maker_fee_rate, taker_fee_rate=taker_fee_rate,
                    spread_rate=spread_rate, slippage_rate=slippage_rate)
        risk["final_geometry_reconciled"] = True
        return risk

    def calculate(
        self,
        entry,
        stop_loss,
        dynamic_tp=None,
        volume_profile=None,
        institutional=None,
        candles=None,
        atr_value=None,
        tick_size=None,
        spread=None,
        slippage=None,
        auto_expand_stop=None,
        entry_type="LIMIT",
        direction=None,
        maker_fee_rate=None,
        taker_fee_rate=None,
    ):

        if entry is None or stop_loss is None:
            return None
        try:
            entry = float(entry)
            stop_loss = float(stop_loss)
        except (TypeError, ValueError, OverflowError):
            return None
        if not math.isfinite(entry) or not math.isfinite(stop_loss) or entry <= 0 or stop_loss <= 0:
            return None

        requested_direction = str(direction or "").strip().upper()
        if requested_direction not in {"LONG", "SHORT"}:
            requested_direction = "LONG" if entry > stop_loss else "SHORT"
        side = requested_direction
        if entry == stop_loss:
            return self._invalid_risk_setup(entry, stop_loss, side=side, reason="Stop Loss invalid")
        if (side == "LONG" and stop_loss >= entry) or (side == "SHORT" and stop_loss <= entry):
            return self._invalid_risk_setup(
                entry, stop_loss, side=side,
                reason="Stop Loss is on the wrong side of the selected direction",
            )

        def _resolve_fee(value, config_name, default):
            try:
                rate = float(value) if value is not None else float(getattr(Config, config_name, default))
            except (TypeError, ValueError, OverflowError):
                rate = float(getattr(Config, config_name, default))
            return max(0.0, rate) if math.isfinite(rate) else float(default)

        maker_fee_rate = _resolve_fee(maker_fee_rate, "MAKER_FEE_RATE", 0.0002)
        taker_fee_rate = _resolve_fee(taker_fee_rate, "TAKER_FEE_RATE", 0.0005)
        atr_period = int(getattr(Config, "ATR_PERIOD", 14))
        min_stop_atr_multiplier = float(getattr(Config, "MIN_STOP_ATR_MULTIPLIER", 0.75))
        min_tick_fallback = float(getattr(Config, "MIN_TICK_DISTANCE_FALLBACK", 0.01))
        spread_rate = float(getattr(Config, "STOP_SPREAD_BUFFER_RATE", 0.0002))
        slippage_rate = float(getattr(Config, "STOP_SLIPPAGE_BUFFER_RATE", 0.0003))
        max_position_size_limit = float(getattr(Config, "MAX_POSITION_SIZE", 1000.0))
        min_stop_percent = float(getattr(Config, "MIN_STOP_PERCENT", 0.0005))
        reject_tight_stops = bool(getattr(Config, "REJECT_TIGHT_STOPS", True))
        should_auto_expand = bool(getattr(Config, "AUTO_EXPAND_TIGHT_STOPS", True) if auto_expand_stop is None else auto_expand_stop)

        inferred_tick_size = self._infer_tick_size(
            entry,
            stop_loss,
            (dynamic_tp or {}).get("tp1") if isinstance(dynamic_tp, dict) else None,
            (dynamic_tp or {}).get("tp2") if isinstance(dynamic_tp, dict) else None,
            (dynamic_tp or {}).get("tp3") if isinstance(dynamic_tp, dict) else None,
        )
        resolved_tick_size = self._resolve_tick_size(tick_size, inferred_tick_size, min_tick_fallback)

        atr_snapshot = self._resolve_atr(atr_value=atr_value, candles=candles, atr_period=atr_period)
        minimum_tick_distance = max(resolved_tick_size, 1e-12)
        percent_floor_distance = max(abs(entry) * min_stop_percent, minimum_tick_distance)
        atr_floor_distance = max(atr_snapshot * min_stop_atr_multiplier, percent_floor_distance)
        spread_buffer = self._resolve_buffer(spread, entry, spread_rate, minimum_tick_distance)
        slippage_buffer = self._resolve_buffer(slippage, entry, slippage_rate, minimum_tick_distance)
        execution_spread_rate = spread_buffer / abs(entry) if entry else 0.0
        execution_slippage_rate = slippage_buffer / abs(entry) if entry else 0.0
        # Keep the structural ATR/percent floor distinct from execution friction.
        # A separate round-trip cost floor below rejects economically impossible
        # tight stops without shifting the structural invalidation price.
        minimum_stop_distance = max(atr_floor_distance, minimum_tick_distance)

        # A structurally valid stop can still be economically untradeable when
        # round-trip execution friction consumes too much of its risk distance.
        # Reject such geometry; never move a structural invalidation level just
        # to satisfy a cost threshold.
        stop_cost_floor_multiple = max(
            0.0, float(getattr(Config, "MIN_STOP_COST_MULTIPLIER", 2.0))
        )
        estimated_stop_cost = estimate_stop_cost(
            entry_price=entry,
            stop_price=stop_loss,
            entry_type=entry_type,
            maker_fee_rate=maker_fee_rate,
            taker_fee_rate=taker_fee_rate,
            spread_rate=execution_spread_rate,
            slippage_rate=execution_slippage_rate,
        )
        minimum_stop_cost_distance = (
            estimated_stop_cost["total"] * stop_cost_floor_multiple
        )
        minimum_stop_distance = max(
            minimum_stop_distance, minimum_stop_cost_distance
        )

        requested_risk = abs(entry - stop_loss)
        # Structural invalidation distance is evaluated first. A deliberately
        # tight proposed stop may be safely widened to the ATR floor; comparing
        # its tiny pre-expansion distance with execution fees here would reject
        # a setup before the configured auto-expansion can run.
        stop_too_tight = requested_risk < atr_floor_distance
        adjusted_stop_loss = stop_loss
        stop_adjusted = False

        if stop_too_tight:
            if should_auto_expand:
                adjusted_stop_loss = self._expand_stop(
                    entry, side, atr_floor_distance, resolved_tick_size
                )
                stop_adjusted = True
                self.logger.info(
                    "Risk: stop auto-expanded | entry=%s stop=%s adjusted_stop=%s requested=%s min=%s",
                    entry, stop_loss, adjusted_stop_loss, requested_risk, atr_floor_distance,
                )
            elif reject_tight_stops:
                self.logger.info(
                    "Risk skipped: stop below structural ATR floor | entry=%s stop=%s requested=%s min=%s",
                    entry, stop_loss, requested_risk, atr_floor_distance,
                )
                return self._invalid_risk_setup(
                    entry, stop_loss, side=side, reason="Invalid Risk Setup",
                    atr=atr_snapshot, minimum_stop_distance=atr_floor_distance,
                    tick_size=resolved_tick_size, spread_buffer=spread_buffer,
                    slippage_buffer=slippage_buffer, requested_risk=requested_risk,
                    stop_adjusted=False,
                )

        # Re-evaluate round-trip execution friction against the final stop.
        # Fees/spread/slippage may reject the geometry, but never move a
        # structurally valid stop or prevent an allowed ATR auto-expansion.
        final_risk_distance = abs(entry - adjusted_stop_loss)

        # Execution friction is not a structural invalidation distance. A
        # valid swing/ATR stop must remain at its original price; fees, spread
        # and slippage are accounted for in net RR and effective position risk.
        # Rejecting here conflates market costs with chart structure and can
        # discard otherwise valid setups before the net-RR decision gate.
        minimum_stop_distance = atr_floor_distance
        risk = final_risk_distance

        if risk <= 0:
            return self._invalid_risk_setup(entry, adjusted_stop_loss, side=side, reason="Stop Loss invalid")

        resolved_entry_type = str(entry_type or "LIMIT").upper()
        stop_cost = estimate_stop_cost(
            entry_price=entry,
            stop_price=adjusted_stop_loss,
            entry_type=resolved_entry_type,
            maker_fee_rate=maker_fee_rate,
            taker_fee_rate=taker_fee_rate,
            spread_rate=execution_spread_rate,
            slippage_rate=execution_slippage_rate,
        )
        stop_execution_cost_r = stop_cost["total"] / risk
        max_stop_execution_cost_r = max(
            0.0, float(getattr(Config, "MAX_STOP_EXECUTION_COST_R", 0.50))
        )
        if max_stop_execution_cost_r > 0 and stop_execution_cost_r > max_stop_execution_cost_r:
            return self._invalid_risk_setup(
                entry, adjusted_stop_loss, side=side,
                reason="Execution cost exceeds stop-risk budget",
                atr=atr_snapshot, minimum_stop_distance=atr_floor_distance,
                tick_size=resolved_tick_size, spread_buffer=spread_buffer,
                slippage_buffer=slippage_buffer, requested_risk=requested_risk,
                execution_cost_r=stop_execution_cost_r,
                max_execution_cost_r=max_stop_execution_cost_r,
                stop_adjusted=stop_adjusted,
            )

        vp_factor = self._volume_profile_position_factor(volume_profile, side=side)
        institutional_factor = self._institutional_position_factor(institutional, side=side)

        account_balance = float(getattr(Config, "INITIAL_BALANCE", 1000.0))
        base_risk_percent = float(getattr(Config, "RISK_PERCENT", 1.0))
        minimum_rr = float(getattr(Config, "MINIMUM_RR", 3.0))
        minimum_net_rr = float(getattr(Config, "MINIMUM_NET_RR", 1.5))
        resolved_entry_type = str(entry_type or "LIMIT").upper()

        tp1 = None
        tp2 = None
        tp3 = None
        rr = None
        net_rr = None
        weighted_rr = None
        weighted_net_rr = None
        partial_exit_weights = {}
        rr_breakdown = None
        rr_selection_rule = "max_rr"
        plan_cost = None
        fee_in_r = None

        if dynamic_tp is not None:

            tp1 = dynamic_tp.get("tp1")
            tp2 = dynamic_tp.get("tp2")
            tp3 = dynamic_tp.get("tp3")

            rr_breakdown = self.rr_engine.calculate_breakdown(
                entry=entry,
                stop_loss=adjusted_stop_loss,
                tp1=tp1,
                tp2=tp2,
                tp3=tp3,
                selection_rule=rr_selection_rule,
            )

            if rr_breakdown is not None:
                rr = rr_breakdown["selected_rr"]
                partial_exit_weights, weighted_rr = self._resolve_partial_exit_weights(
                    rr_breakdown.get("rr_by_tp") or {}
                )
                if weighted_rr is not None:
                    # Same per-fill model is used by the historical execution simulator:
                    # LIMIT=maker, MARKET=taker; spread/slippage only on market legs.
                    plan_cost = estimate_plan_cost(
                        entry_price=entry,
                        targets={"tp1": tp1, "tp2": tp2, "tp3": tp3},
                        weights=partial_exit_weights,
                        entry_type=resolved_entry_type,
                        maker_fee_rate=maker_fee_rate,
                        taker_fee_rate=taker_fee_rate,
                        spread_rate=execution_spread_rate,
                        slippage_rate=execution_slippage_rate,
                    )
                    fee_in_r = plan_cost["total"] / risk
                    # Include stop-exit friction in the losing-risk denominator;
                    # the entry fee is already charged by plan_cost.
                    stop_exit_cost = max(0.0, stop_cost["total"] - stop_cost["entry_fee"])
                    net_reward_quote = weighted_rr * risk - plan_cost["total"]
                    net_risk_quote = risk + stop_exit_cost
                    weighted_net_rr = (
                        round(net_reward_quote / net_risk_quote, 4)
                        if net_risk_quote > 0 else None
                    )
                    net_rr = weighted_net_rr

        # Risk is scaled against the actual minimum NET-R requirement, not the
        # unrelated max-target RR display threshold. Negative net edge => zero size.
        risk_reduction_factor = 1.0
        if net_rr is not None and minimum_net_rr > 0 and net_rr < minimum_net_rr:
            risk_reduction_factor = clamp(net_rr / minimum_net_rr, 0.0, 1.0)

        effective_risk_percent = max(0.0, base_risk_percent * risk_reduction_factor)
        target_capital_at_risk = account_balance * (effective_risk_percent / 100)

        # Position sizing reserves the same worst-case stop cost validated above.
        effective_risk_per_unit = max(risk + stop_cost["total"], minimum_tick_distance)
        position_size_raw = target_capital_at_risk / effective_risk_per_unit

        raw_sizing_factor = vp_factor * institutional_factor
        capped_sizing_factor = clamp(raw_sizing_factor, 0.65, 1.0)
        adjusted_position_size = position_size_raw * capped_sizing_factor
        capped_position_size = min(adjusted_position_size, max_position_size_limit)
        position_size_capped = capped_position_size < adjusted_position_size
        effective_capital_at_risk = adjusted_position_size * effective_risk_per_unit
        capped_capital_at_risk = capped_position_size * effective_risk_per_unit

        return {

            "side": side,

            "entry": round(entry, 8),

            "requested_stop_loss": round(stop_loss, 8),

            "stop_loss": round(adjusted_stop_loss, 8),

            "original_stop_loss": round(stop_loss, 8),

            "stop_adjusted": stop_adjusted,

            "risk_setup_valid": True,

            "risk_setup_reason": "Auto-expanded stop" if stop_adjusted else "OK",

            "reason_code": "AUTO_EXPANDED" if stop_adjusted else "OK",

            "atr": round(atr_snapshot, 8),

            "tick_size": resolved_tick_size,

            "minimum_tick_distance": minimum_tick_distance,

            "minimum_stop_distance": round(minimum_stop_distance, 8),
            "minimum_stop_cost_distance": round(minimum_stop_cost_distance, 8),
            "minimum_stop_cost_multiplier": stop_cost_floor_multiple,
            "stop_execution_cost_r": round(stop_execution_cost_r, 4),
            "max_stop_execution_cost_r": max_stop_execution_cost_r,

            "minimum_stop_percent": round(min_stop_percent, 8),

            "spread_buffer": round(spread_buffer, 8),

            "slippage_buffer": round(slippage_buffer, 8),

            "risk": round(risk, 8),
            "stop_atr_ratio": round(risk / atr_snapshot, 4) if atr_snapshot > 0 else None,

            "capital_at_risk": round(round(capped_position_size, 4) * effective_risk_per_unit, 2),

            "capital_at_risk_target": round(target_capital_at_risk, 2),

            "risk_percent": round(effective_risk_percent, 4),

            "risk_percent_base": round(base_risk_percent, 4),

            "position_size": round(capped_position_size, 4),

            "position_size_raw": round(position_size_raw, 4),

            "position_size_pre_cap": round(adjusted_position_size, 4),

            "position_size_limit": round(max_position_size_limit, 4),

            "position_size_capped": position_size_capped,

            "volume_profile_factor": round(vp_factor, 4),

            "institutional_factor": round(institutional_factor, 4),

            "sizing_factor": round(capped_sizing_factor, 4),

            "sizing_factor_raw": round(raw_sizing_factor, 4),

            "portfolio_risk": (institutional or {}).get("portfolio_risk", {}),

            "adaptive_position_sizing": (institutional or {}).get("adaptive_position_sizing", {}),

            "tp1": tp1,

            "tp2": tp2,

            "tp3": tp3,

            "rr1": rr_breakdown.get("rr_by_tp", {}).get("tp1") if rr_breakdown else None,

            "rr2": rr_breakdown.get("rr_by_tp", {}).get("tp2") if rr_breakdown else None,

            "rr3": rr_breakdown.get("rr_by_tp", {}).get("tp3") if rr_breakdown else None,

            "rr_by_tp": rr_breakdown.get("rr_by_tp") if rr_breakdown else None,

            "selected_tp": rr_breakdown.get("selected_tp") if rr_breakdown else None,

            "selected_rr": rr_breakdown.get("selected_rr") if rr_breakdown else rr,

            "rr_selection_rule": rr_selection_rule,

            "rr": rr,

            "net_rr": net_rr,

            "target_max_rr": rr_breakdown.get("selected_rr") if rr_breakdown else rr,
            "weighted_rr": round(weighted_rr, 4) if weighted_rr is not None else None,
            "weighted_net_rr": weighted_net_rr,
            "execution_rr": weighted_net_rr if weighted_net_rr is not None else rr,
            "cost_drag_rr": round(fee_in_r, 4) if weighted_net_rr is not None else None,
            "cost_model": "per_fill_maker_taker_with_market_friction",
            "entry_type": resolved_entry_type,
            "maker_fee_rate": maker_fee_rate,
            "taker_fee_rate": taker_fee_rate,
            "spread_rate": round(execution_spread_rate, 8),
            "slippage_rate": round(execution_slippage_rate, 8),
            "plan_cost_quote_per_unit": round(plan_cost["total"], 10) if plan_cost else None,
            "stop_cost_quote_per_unit": round(stop_cost["total"], 10),
            "stop_cost_breakdown": stop_cost,
            "partial_exit_weights": partial_exit_weights,
            "rr_basis": "max_target" if rr is not None else None,

            "round_trip_cost_rate": round(
                (maker_fee_rate + (taker_fee_rate if resolved_entry_type in {"MARKET", "MARKET_FALLBACK"} else maker_fee_rate)), 8
            ),
            "minimum_rr": minimum_rr,
            "minimum_net_rr": minimum_net_rr,

            "risk_reduction_factor": round(risk_reduction_factor, 4),

            "requested_risk": round(requested_risk, 8),

            "effective_risk_per_unit": effective_risk_per_unit,

        }

    def _resolve_atr(self, atr_value=None, candles=None, atr_period=14):
        if atr_value is not None:
            try:
                value = float(atr_value)
                return max(0.0, value) if math.isfinite(value) else 0.0
            except (TypeError, ValueError, OverflowError):
                return 0.0

        if candles:
            try:
                return max(0.0, float(calculate_atr(candles, period=atr_period)))
            except Exception:
                return 0.0

        return 0.0

    def _resolve_tick_size(self, tick_size, inferred_tick_size, minimum_fallback):
        """Resolve tick size without inflating micro-priced symbols.

        Priority:
        1) explicit exchange tick_size
        2) inferred precision from prices
        3) configured fallback
        """
        for candidate in (tick_size, inferred_tick_size, minimum_fallback):
            try:
                numeric = float(candidate)
            except (TypeError, ValueError, OverflowError):
                continue
            if math.isfinite(numeric) and numeric > 0:
                return numeric

        return 1e-12

    def _resolve_buffer(self, buffer_value, entry, rate, minimum_tick_distance):
        if buffer_value is None:
            # Configured percentage friction is already in price units.
            # Do not inflate it to one whole tick: that makes small-price
            # contracts pay an artificial spread/slippage premium.
            resolved = abs(entry) * rate
            return resolved if math.isfinite(resolved) else 0.0

        try:
            resolved = abs(float(buffer_value))
        except (TypeError, ValueError, OverflowError):
            resolved = abs(entry) * rate
        if not math.isfinite(resolved):
            resolved = abs(entry) * rate
        # An explicitly supplied non-zero market quote cannot be smaller than
        # one tick; zero remains a deliberate "no friction" test override.
        return max(resolved, minimum_tick_distance if resolved > 0 else 0.0)

    def _infer_tick_size(self, *prices):
        precision = 0
        for price in prices:
            if price is None:
                continue
            try:
                numeric = float(price)
            except (TypeError, ValueError, OverflowError):
                continue
            if not math.isfinite(numeric) or numeric <= 0:
                continue

            text = f"{numeric:.10f}".rstrip("0").rstrip(".")
            if "." in text:
                precision = max(precision, len(text.split(".")[1]))

        if precision <= 0:
            return None

        return 10 ** (-precision)

    def _expand_stop(self, entry, side, minimum_stop_distance, tick_size):
        if side == "LONG":
            candidate = entry - minimum_stop_distance
            return self._snap_to_tick(candidate, tick_size, "down")

        candidate = entry + minimum_stop_distance
        return self._snap_to_tick(candidate, tick_size, "up")

    def _snap_to_tick(self, price, tick_size, direction):
        from price_precision import snap_price_to_tick
        return snap_price_to_tick(
            price, tick_size, "floor" if direction == "down" else "ceiling"
        )

    def _invalid_risk_setup(
        self,
        entry,
        stop_loss,
        side,
        reason,
        atr=0.0,
        minimum_stop_distance=0.0,
        tick_size=0.0,
        spread_buffer=0.0,
        slippage_buffer=0.0,
        requested_risk=0.0,
        stop_adjusted=False,
        execution_cost_r=None,
        max_execution_cost_r=None,
    ):
        reason_code = {
            "Stop Loss invalid": "INVALID_STOP",
            "Invalid Risk Setup": "TIGHT_STOP_BELOW_MINIMUM",
            "Execution cost exceeds stop-risk budget": "STOP_EXECUTION_COST_TOO_HIGH",
        }.get(reason, "RISK_INVALID")

        self.logger.warning(
            "Risk skipped | reason_code=%s reason=%s entry=%s stop=%s side=%s "
            "requested_stop_distance=%s minimum_stop_distance=%s tick_size=%s "
            "min_stop_percent=%s atr=%s",
            reason_code,
            reason,
            entry,
            stop_loss,
            side,
            round(requested_risk, 8),
            round(minimum_stop_distance, 8),
            tick_size,
            float(getattr(Config, "MIN_STOP_PERCENT", 0.0005)),
            round(atr, 8),
        )

        return {
            "side": side,
            "entry": round(entry, 8),
            "requested_stop_loss": round(stop_loss, 8),
            "stop_loss": round(stop_loss, 8),
            "original_stop_loss": round(stop_loss, 8),
            "stop_adjusted": stop_adjusted,
            "risk_setup_valid": False,
            "risk_setup_reason": reason,
            "reason_code": reason_code,
            "atr": round(atr, 8),
            "stop_atr_ratio": None,
            "tick_size": tick_size,
            "minimum_tick_distance": max(tick_size, 0.0),
            "minimum_stop_distance": round(minimum_stop_distance, 8),
            "minimum_stop_percent": float(getattr(Config, "MIN_STOP_PERCENT", 0.0005)),
            "spread_buffer": round(spread_buffer, 8),
            "slippage_buffer": round(slippage_buffer, 8),
            "risk": None,
            "capital_at_risk": None,
            "capital_at_risk_target": None,
            "risk_percent": None,
            "risk_percent_base": None,
            "position_size": None,
            "position_size_raw": None,
            "position_size_pre_cap": None,
            "position_size_limit": float(getattr(Config, "MAX_POSITION_SIZE", 1000.0)),
            "position_size_capped": False,
            "volume_profile_factor": None,
            "institutional_factor": None,
            "sizing_factor": None,
            "sizing_factor_raw": None,
            "portfolio_risk": {},
            "adaptive_position_sizing": {},
            "tp1": None,
            "tp2": None,
            "tp3": None,
            "rr": None,
            "net_rr": None,
            "round_trip_cost_rate": float(getattr(Config, "ROUND_TRIP_COST_RATE", 0.0020)),
            "minimum_rr": float(getattr(Config, "MINIMUM_RR", 3.0)),
            "risk_reduction_factor": None,
            "requested_risk": round(requested_risk, 8),
            "effective_risk_per_unit": None,
            "stop_execution_cost_r": round(execution_cost_r, 4) if execution_cost_r is not None else None,
            "max_stop_execution_cost_r": max_execution_cost_r,
        }

    def _volume_profile_position_factor(self, volume_profile, side):
        """Volume profile güveni ve yön uyumuna göre pozisyon boyut çarpanı döndürür."""
        if not volume_profile or not volume_profile.get("active"):
            return 1.0

        vp_direction = volume_profile.get("direction", "NONE")
        vp_confidence = volume_profile.get("confidence", 0)
        vp_state = volume_profile.get("state", "NONE")

        direction_match = (
            (side == "LONG" and vp_direction == "BULLISH")
            or (side == "SHORT" and vp_direction == "BEARISH")
        )

        if direction_match:
            state_bonus = 0.05 if (
                (side == "LONG" and vp_state in ["DISCOUNT", "VALUE_LOW", "BELOW_POC"])
                or (side == "SHORT" and vp_state in ["PREMIUM", "VALUE_HIGH", "ABOVE_POC"])
            ) else 0.0

            return clamp(1.0 + (vp_confidence / 450) + state_bonus, 1.0, 1.25)

        state_penalty = 0.05 if vp_state not in ["NONE", ""] else 0.0
        return clamp(1.0 - (vp_confidence / 300) - state_penalty, 0.65, 1.0)

    def _institutional_position_factor(self, institutional, side):
        """Kurumsal akış ve risk koşullarına göre pozisyon boyutunu ayarlar."""
        if not institutional or not institutional.get("active"):
            return 1.0

        factor = 1.0
        flow_direction = institutional.get("direction", "NONE")
        flow_confidence = institutional.get("confidence", 0)
        execution_score = institutional.get("execution_quality", {}).get("score", 0)
        portfolio_score = institutional.get("portfolio_risk", {}).get("score", 100)
        adaptive_factor = institutional.get("adaptive_position_sizing", {}).get("factor", 1.0)

        if (side == "LONG" and flow_direction == "LONG") or (side == "SHORT" and flow_direction == "SHORT"):
            factor += min(0.12, flow_confidence / 900)
        elif flow_direction in ["LONG", "SHORT"]:
            factor -= min(0.18, flow_confidence / 650)

        factor += (execution_score - 50) / 1000
        factor += (portfolio_score - 50) / 1200
        factor += (adaptive_factor - 1.0) / 2

        return clamp(factor, 0.65, 1.25)
