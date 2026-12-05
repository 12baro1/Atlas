"""
decision_engine.py
Atlas Decision Engine v3
"""

from strategy_catalog import KILLZONE_MODEL_NAMES
import math

from config import Config
from rr_engine import RREngine


class DecisionEngine:
    """Atlas içindeki tüm modülleri birleştirerek nihai işlem kararını üretir."""

    ACTION_EXECUTE = "EXECUTE"
    ACTION_EXECUTE_WITH_CAUTION = "EXECUTE_WITH_CAUTION"
    ACTION_WAIT = "WAIT"
    ACTION_SKIP = "SKIP"

    def __init__(self):
        self.rr_engine = RREngine()

    def select_strategy_candidate(self, candidates):
        """Select one already-filtered strategy setup; this is the sole ranking authority."""
        eligible = [
            item for item in (candidates or [])
            if isinstance(item, dict) and item.get("status") == "FILTERED_SETUP"
        ]
        if not eligible:
            return None

        def rank(item):
            def finite(value, default=0.0):
                try:
                    number = float(value)
                except (TypeError, ValueError, OverflowError):
                    return default
                return number if math.isfinite(number) else default

            net_rr = finite(item.get("estimated_net_rr"))
            strength = finite(item.get("strength"))
            regime_fit = finite(item.get("regime_fit"))
            killzone = item.get("strategy_id") == "smc" and item.get("model_id") in KILLZONE_MODEL_NAMES
            return (
                int(killzone),
                round(strength * regime_fit, 4),
                round(net_rr, 6),
                not killzone and bool((item.get("model_context") or {}).get("corroborated")),
                "smc" if killzone else str(item.get("model_id") or item.get("strategy_id") or ""),
            )

        return max(eligible, key=rank)

    def decide(self, analysis=None, skip_eligibility_gates=False, **kwargs):
        """Bundle tabanlı karar üretir; eski kwargs tabanlı çağrıları da destekler.

        Args:
            analysis: Analysis bundle or None for kwargs mode
            skip_eligibility_gates: When True, skip confidence/RR/MTF/confluence
                eligibility checks. Used by AtlasMainEngine after the common
                filter has already validated all candidates.
            **kwargs: Legacy kwargs-style inputs
        """
        context = self._normalize_context(analysis, kwargs)
        # If common filter already ran, skip duplicate eligibility gates.
        skip_gates = bool(skip_eligibility_gates)

        signal = context["signal"]
        confluence = context["confluence"]
        entry = context["entry"]
        risk = context["risk"]
        mtf = context["mtf"]
        ote = context["ote"]
        htf_orderblock = context["htf_orderblock"]
        liquidity_sweep = context["liquidity_sweep"]
        cisd = context["cisd"]
        volume_profile = context["volume_profile"]
        institutional = context["institutional"]
        unicorn = context["unicorn"]
        smt = context["smt"]
        market_phase = context["market_phase"]
        market_regime = context["market_regime"]
        trade_quality = context["trade_quality"]
        setup_consensus = context["setup_consensus"]

        signal_dir = self._normalize_direction(signal.get("signal", "WAIT"))
        signal_confidence = self._safe_number(signal.get("confidence"), 0.0)
        signal_grade = str(signal.get("grade", "")).strip().upper()
        signal_strength = str(signal.get("strength", "")).strip().upper()
        confluence_score = self._clamp_score(self._safe_number(confluence.get("score"), 0.0))
        entry_valid = bool(entry.get("valid", False))

        minimum_rr = float(getattr(Config, "MINIMUM_RR", 3.0))
        weighted_net_rr = self._safe_number(risk.get("weighted_net_rr") if isinstance(risk, dict) else None, None)
        # New risk payloads are gated on conservative net R; legacy payloads
        # retain the old target-RR threshold for backward compatibility.
        if weighted_net_rr is not None:
            minimum_rr = float(getattr(Config, "MINIMUM_NET_RR", 2.0))
        minimum_confidence = float(getattr(Config, "MINIMUM_CONFIDENCE", 80))
        execute_threshold = float(getattr(Config, "DECISION_SCORE_EXECUTE", 90))
        caution_threshold = float(getattr(Config, "DECISION_SCORE_EXECUTE_WITH_CAUTION", 75))
        wait_threshold = float(getattr(Config, "DECISION_SCORE_WAIT", 60))

        rr_value = self._resolve_rr_value(risk)
        execution_rr = self._resolve_execution_rr_value(risk, fallback=rr_value)
        position_size = self._safe_number(risk.get("position_size") if isinstance(risk, dict) else None, None)

        risk_blockers, risk_valid = self._collect_risk_blockers(
            risk=risk,
            rr_value=execution_rr,
            minimum_rr=minimum_rr,
            position_size=position_size,
        )

        # Skip quality/eligibility gates when common filter already validated.
        if skip_gates:
            quality_blockers = []
            # Still need risk_valid for downstream logic
            critical_blockers = []
            waiting_for_setup = signal_dir == "WAIT"
            if not waiting_for_setup:
                self._append_unique(critical_blockers, "Signal direction invalid" if signal_dir not in ["LONG", "SHORT"] else None)
                self._append_unique(critical_blockers, "Entry invalid" if not entry_valid else None)
                for blocker in risk_blockers:
                    self._append_unique(critical_blockers, blocker)
        else:
            quality_blockers = self._collect_quality_blockers(
                signal_grade=signal_grade,
                signal_confidence=signal_confidence,
                rr_value=execution_rr,
                minimum_rr=minimum_rr,
                direction=signal_dir,
                mtf=mtf,
                cisd=cisd,
                market_phase=market_phase,
                confluence=confluence,
            )

            # WAIT means the setup is not ready yet, not that its trade geometry is broken.
            # Keep execution blocked, but avoid reporting missing direction/entry/RR as failures.
            waiting_for_setup = signal_dir == "WAIT"
            quality_gate_active = isinstance(trade_quality, dict) and "allowed" in trade_quality
            critical_blockers = []
            if not waiting_for_setup:
                self._append_unique(critical_blockers, "Signal direction invalid" if signal_dir not in ["LONG", "SHORT"] else None)
                self._append_unique(critical_blockers, "Entry invalid" if not entry_valid else None)
                # Legacy score/confidence thresholds are diagnostic only when the
                # cross-motor execution gate is present. Actual execution is then
                # determined by structure, entry geometry, risk and target validity.
                if not quality_gate_active:
                    self._append_unique(
                        critical_blockers,
                        f"Confidence below minimum: {self._fmt_number(signal_confidence)} < {self._fmt_number(minimum_confidence)}"
                        if signal_confidence < minimum_confidence
                        else None,
                    )
                for blocker in risk_blockers:
                    self._append_unique(critical_blockers, blocker)
                if not quality_gate_active:
                    for blocker in quality_blockers:
                        self._append_unique(critical_blockers, blocker)
                if quality_gate_active and not trade_quality.get("allowed", False):
                    for blocker in trade_quality.get("blockers", []) or [trade_quality.get("reason", "Trade quality gate rejected setup")]:
                        self._append_unique(critical_blockers, f"Trade quality: {blocker}")
            # Directional sweep quality is evaluated symmetrically by
            # TradeQualityEngine. Do not impose a second SHORT-only hard gate
            # here: it suppresses valid trend-continuation shorts and has no
            # equivalent LONG rule. The single quality gate owns reversal
            # evidence and MTF alignment for both directions.

        adjustments = self._collect_adjustments(
            signal_grade=signal_grade,
            signal_strength=signal_strength,
            signal_confidence=signal_confidence,
            rr_value=execution_rr,
            minimum_rr=minimum_rr,
            direction=signal_dir,
            mtf=mtf,
            cisd=cisd,
            volume_profile=volume_profile,
            institutional=institutional,
            unicorn=unicorn,
            smt=smt,
            liquidity_sweep=liquidity_sweep,
            ote=ote,
            htf_orderblock=htf_orderblock,
            confluence=confluence,
            market_phase=market_phase,
            market_regime=market_regime,
        )

        total_score = self._clamp_score(confluence_score + sum(item["delta"] for item in adjustments))
        bonuses = [item for item in adjustments if item["delta"] > 0]
        soft_blockers = [item for item in adjustments if item["delta"] < 0]
        override_applies = self._high_quality_mismatch_override(
            signal_grade=signal_grade,
            signal_strength=signal_strength,
            signal_confidence=signal_confidence,
            rr_value=execution_rr,
            soft_blockers=soft_blockers,
        )

        if waiting_for_setup:
            action = self.ACTION_WAIT
        elif critical_blockers:
            action = self.ACTION_SKIP
        elif quality_gate_active:
            # Structural validity is necessary but not sufficient: the central
            # decision authority must also reject weak confluence. Do not let
            # an already-passed geometry gate bypass the decision score.
            action = (self.ACTION_EXECUTE if total_score >= execute_threshold
                      else self.ACTION_WAIT if total_score >= wait_threshold
                      else self.ACTION_SKIP)
        elif override_applies:
            action = self.ACTION_EXECUTE
        elif total_score >= execute_threshold:
            action = self.ACTION_EXECUTE
        elif total_score >= caution_threshold:
            action = self.ACTION_EXECUTE_WITH_CAUTION
        elif total_score >= wait_threshold:
            action = self.ACTION_WAIT
        else:
            action = self.ACTION_SKIP

        reason = self._build_decision_reason(
            score=total_score,
            bonuses=bonuses,
            soft_blockers=soft_blockers,
            critical_blockers=critical_blockers,
            action=action,
            override_applies=override_applies,
        )

        return {
            "action": action,
            "reason": reason,
            "signal": signal_dir,
            "confidence": signal_confidence,
            "score": total_score,
            "base_score": confluence_score,
            "confluence_score": confluence_score,
            "entry_valid": entry_valid,
            "risk_valid": risk_valid,
            "mtf_valid": bool(mtf.get("valid", False)) if isinstance(mtf, dict) else False,
            "rr": rr_value,
            "execution_rr": execution_rr,
            "rr_basis": "weighted_net_rr_after_costs" if weighted_net_rr is not None else "legacy_max_target",
            "weighted_rr": self._safe_number(risk.get("weighted_rr") if isinstance(risk, dict) else None, None),
            "weighted_net_rr": self._safe_number(risk.get("weighted_net_rr") if isinstance(risk, dict) else None, None),
            "target_max_rr": self._safe_number(risk.get("target_max_rr") if isinstance(risk, dict) else None, rr_value),
            "selected_rr": self._safe_number(risk.get("selected_rr") if isinstance(risk, dict) else None, rr_value),
            "selected_tp": risk.get("selected_tp") if isinstance(risk, dict) else None,
            "rr_by_tp": risk.get("rr_by_tp") if isinstance(risk, dict) else None,
            "minimum_rr": minimum_rr,
            "quality_filters_enabled": bool(getattr(Config, "QUALITY_FILTERS_ENABLED", True)),
            "execution_quality_mode": "cross_motor_hard_gate" if quality_gate_active else "legacy_score_thresholds",
            "quality_blockers": quality_blockers,
            "critical_blockers": critical_blockers,
            "soft_blockers": soft_blockers,
            "bonuses": bonuses,
            "cisd_active": bool(cisd.get("active", False)),
            "cisd_direction": cisd.get("direction", "NONE"),
            "cisd_match": self._match_direction(cisd, signal_dir),
            "volume_profile_active": bool(volume_profile.get("active", False)),
            "volume_profile_direction": volume_profile.get("direction", "NONE"),
            "volume_profile_match": self._match_direction(volume_profile, signal_dir),
            "institutional_active": bool(institutional.get("active", False)),
            "institutional_direction": institutional.get("direction", "NONE"),
            "institutional_match": self._match_direction(institutional, signal_dir),
            "unicorn_active": bool(unicorn.get("active", False)),
            "unicorn_direction": self._extract_direction(unicorn),
            "smt_active": bool(smt.get("active", False)),
            "smt_direction": smt.get("direction", "NONE"),
            "market_phase": market_phase.get("phase", "Ranging"),
            "market_regime": market_regime,
            "trade_quality": trade_quality,
            "setup_consensus": setup_consensus,
            "liquidity_sweep_strength": liquidity_sweep.get("strength_score", 0),
            "module_scores": {"decision_adjustments": adjustments},
        }

    def _normalize_context(self, analysis, kwargs):
        """Eski kwargs ve yeni analysis bundle çağrılarını tek formata dönüştürür."""
        bundle = {}

        if isinstance(analysis, dict):
            bundle.update(analysis)

        bundle.update(kwargs)

        signal = bundle.get("signal") or {}
        confluence = bundle.get("confluence") or {}
        entry = bundle.get("entry") or {}
        risk = bundle.get("risk")
        cisd = bundle.get("cisd") or {}
        volume_profile = bundle.get("volume_profile") or {}
        institutional = bundle.get("institutional") or {}
        unicorn = bundle.get("unicorn") or {}
        smt = bundle.get("smt") or {}
        mtf = bundle.get("mtf") or {}
        ote = bundle.get("ote") or {}
        htf_orderblock = bundle.get("htf_orderblock") or {}
        liquidity_sweep = bundle.get("liquidity_sweep") or {}
        market_phase = bundle.get("market_phase") or {}
        market_regime = bundle.get("market_regime") or {}
        trade_quality = bundle.get("trade_quality") or {}
        setup_consensus = bundle.get("setup_consensus") or {}

        modules = bundle.get("modules") or self._discover_modules(bundle)

        return {
            "signal": signal,
            "confluence": confluence,
            "entry": entry,
            "risk": risk,
            "mtf": mtf,
            "ote": ote,
            "htf_orderblock": htf_orderblock,
            "liquidity_sweep": liquidity_sweep,
            "market_phase": market_phase,
            "market_regime": market_regime,
            "trade_quality": trade_quality,
            "setup_consensus": setup_consensus,
            "cisd": cisd,
            "volume_profile": volume_profile,
            "institutional": institutional,
            "unicorn": unicorn,
            "smt": smt,
            "modules": modules,
        }

    def _discover_modules(self, bundle):
        """Future modules için üst seviye dict alanlarını otomatik toplar."""
        ignored = {
            "signal",
            "confluence",
            "entry",
            "risk",
            "mtf",
            "ote",
            "htf_orderblock",
            "liquidity_sweep",
            "market_phase",
            "market_regime",
            "trade_quality",
            "setup_consensus",
            "cisd",
            "volume_profile",
            "institutional",
            "unicorn",
            "smt",
            "modules",
            "analysis",
            "decision",
        }

        discovered = {}
        for key, value in bundle.items():
            if key in ignored:
                continue
            if isinstance(value, dict):
                discovered[key] = value
        return discovered

    def _collect_risk_blockers(self, risk, rr_value, minimum_rr, position_size):
        blockers = []

        if risk is None:
            return ["Risk cannot be calculated", "Stop Loss invalid", "Position size invalid"], False

        if risk.get("risk_setup_valid") is False:
            self._append_unique(blockers, risk.get("risk_setup_reason") or "Invalid Risk Setup")
            return blockers, False

        risk_amount = self._safe_number(risk.get("risk"), None)
        stop_loss = self._safe_number(risk.get("stop_loss"), None)

        if risk_amount is None or risk_amount <= 0:
            self._append_unique(blockers, "Risk cannot be calculated")

        if stop_loss is None:
            self._append_unique(blockers, "Stop Loss invalid")

        if position_size is None or position_size <= 0:
            self._append_unique(blockers, "Position size invalid")

        if rr_value is None:
            self._append_unique(blockers, "Risk cannot be calculated")
        elif rr_value < minimum_rr:
            self._append_unique(
                blockers,
                f"RR below minimum RR: {self._fmt_number(rr_value)} < {self._fmt_number(minimum_rr)}",
            )

        weighted_rr = self._safe_number(
            risk.get("weighted_rr") if isinstance(risk, dict) else None,
            None,
        )
        weighted_net_rr = self._safe_number(
            risk.get("weighted_net_rr") if isinstance(risk, dict) else None,
            None,
        )
        if weighted_rr is not None and weighted_net_rr is None:
            self._append_unique(blockers, "Net RR after costs cannot be calculated")
        elif weighted_net_rr is not None and weighted_net_rr <= 0:
            self._append_unique(
                blockers,
                f"Net RR after costs is non-positive: {self._fmt_number(weighted_net_rr)}",
            )

        return blockers, len(blockers) == 0

    def _resolve_rr_value(self, risk):
        """Display RR: preserve the best structurally valid target RR."""
        if not isinstance(risk, dict):
            return None
        selected_rr = self._safe_number(risk.get("selected_rr"), None)
        if selected_rr is not None and selected_rr > 0:
            return selected_rr
        rr = self._safe_number(risk.get("rr"), None)
        if rr is not None and rr > 0:
            return rr
        rr_by_tp = risk.get("rr_by_tp")
        if isinstance(rr_by_tp, dict):
            positive_rrs = [self._safe_number(value, None) for value in rr_by_tp.values()]
            positive_rrs = [value for value in positive_rrs if value is not None and value > 0]
            if positive_rrs:
                return max(positive_rrs)
        breakdown = self.rr_engine.calculate_breakdown(
            risk.get("entry"), risk.get("stop_loss"),
            tp1=risk.get("tp1"), tp2=risk.get("tp2"), tp3=risk.get("tp3"),
            selection_rule=risk.get("rr_selection_rule") or "max_rr",
        )
        return self._safe_number(breakdown.get("selected_rr"), None) if breakdown else None

    def _resolve_execution_rr_value(self, risk, fallback=None):
        """Use cost-adjusted partial-exit R for execution gates."""
        if not isinstance(risk, dict):
            return fallback
        value = self._safe_number(risk.get("weighted_net_rr"), None)
        if value is None:
            value = self._safe_number(risk.get("execution_rr"), None)
        return fallback if value is None else value

    def _collect_adjustments(
        self,
        signal_grade,
        signal_strength,
        signal_confidence,
        rr_value,
        minimum_rr,
        direction,
        mtf,
        cisd,
        volume_profile,
        institutional,
        unicorn,
        smt,
        liquidity_sweep,
        ote,
        htf_orderblock,
        confluence,
        market_phase,
        market_regime=None,
    ):
        adjustments = []
        seen_directional_event_ids = set()

        if signal_grade == "S+":
            self._add_adjustment(adjustments, Config.DECISION_BONUS_GRADE_S_PLUS, "Grade S+")

        if signal_strength == "ELITE":
            self._add_adjustment(adjustments, Config.DECISION_BONUS_ELITE, "ELITE")

        if signal_confidence >= Config.DECISION_EXCEPTION_MIN_CONFIDENCE:
            self._add_adjustment(adjustments, Config.DECISION_BONUS_CONFIDENCE_95, "Confidence >=95")

        if rr_value is not None:
            if rr_value >= 5:
                self._add_adjustment(adjustments, Config.DECISION_BONUS_RR_5, "RR >=5")
            elif rr_value >= minimum_rr:
                self._add_adjustment(adjustments, Config.DECISION_BONUS_RR_3, "RR >=3")

        if direction in ["LONG", "SHORT"]:
            if self._is_alignment_bonus(mtf, direction):
                self._add_adjustment(adjustments, Config.DECISION_BONUS_HTF_LTF_ALIGNMENT, "HTF + LTF same direction")
            else:
                # Hizalama yoksa kritik engel yerine yumuşak skor cezası; güçlü
                # stack/entry olan kontra LONG'lar yine de değerlendirilebilir.
                # Sert engel davranışını isteyenler QUALITY_REQUIRE_MTF_ALIGNMENT
                # bayrağıyla penaltıyı açıkça kapatabilir.
                if bool(getattr(Config, "QUALITY_REQUIRE_MTF_ALIGNMENT", True)):
                    self._add_adjustment(adjustments, Config.DECISION_PENALTY_HTF_ALIGNMENT_MISSING, "HTF + LTF alignment missing")

        self._apply_directional_adjustment(adjustments, seen_directional_event_ids, unicorn, direction, "Unicorn", Config.DECISION_BONUS_UNICORN_ALIGNMENT, Config.DECISION_PENALTY_UNICORN_MISMATCH)
        self._apply_directional_adjustment(adjustments, seen_directional_event_ids, cisd, direction, "CISD", Config.DECISION_BONUS_CISD_ALIGNMENT, Config.DECISION_PENALTY_CISD_MISMATCH)
        self._apply_directional_adjustment(adjustments, seen_directional_event_ids, volume_profile, direction, "Volume Profile", Config.DECISION_BONUS_VOLUME_PROFILE_ALIGNMENT, Config.DECISION_PENALTY_VOLUME_PROFILE_MISMATCH)
        self._apply_directional_adjustment(adjustments, seen_directional_event_ids, institutional, direction, "Institutional", Config.DECISION_BONUS_INSTITUTIONAL_ALIGNMENT, Config.DECISION_PENALTY_INSTITUTIONAL_MISMATCH)

        phase = str((market_phase or {}).get("phase", "")).strip()
        allowed_phases = set(getattr(Config, "QUALITY_ALLOWED_MARKET_PHASES", ("Expansion", "Trending", "Reversal")))
        if phase in allowed_phases:
            self._add_adjustment(adjustments, Config.DECISION_BONUS_MARKET_PHASE_FRIENDLY, f"Market Phase {phase}")
        else:
            self._add_adjustment(adjustments, Config.DECISION_PENALTY_MARKET_PHASE_UNFRIENDLY, f"Market Phase {phase or 'Unknown'}")

        self._apply_market_context_adjustment(adjustments, market_phase or {}, market_regime or {}, direction)

        if not ote or not ote.get("valid", False):
            self._add_adjustment(adjustments, Config.DECISION_PENALTY_OTE_MISSING, "OTE missing")

        if not htf_orderblock or not htf_orderblock.get("valid", False):
            self._add_adjustment(adjustments, Config.DECISION_PENALTY_HTF_ORDERBLOCK_MISSING, "HTF Order Block missing")

        if not smt or not smt.get("active", False):
            self._add_adjustment(adjustments, Config.DECISION_PENALTY_SMT_MISSING, "SMT missing")

        if not liquidity_sweep or not liquidity_sweep.get("is_sweep", False):
            self._add_adjustment(adjustments, Config.DECISION_PENALTY_LIQUIDITY_SWEEP_MISSING, "Liquidity Sweep missing")

        if not self._has_stack_confluence(confluence):
            self._add_adjustment(adjustments, Config.DECISION_PENALTY_STACK_CONFLUENCE_MISSING, "Stack Confluence missing")

        return adjustments

    def _apply_market_context_adjustment(self, adjustments, phase, regime, direction):
        """Combine overlapping SMC phase and OHLCV regime evidence once."""
        phase_trend = str((phase or {}).get("trend", "")).upper()
        regime_bias = str((regime or {}).get("directional_bias", "NEUTRAL")).upper()
        phase_name = str((phase or {}).get("phase", "")).strip().lower()
        regime_name = str((regime or {}).get("regime", "UNKNOWN")).upper()

        if self._regime_is_represented_by_phase(phase, regime):
            return
        if (
            phase_name in {"expansion", "trending"}
            and regime_name in {"TRENDING_UP", "TRENDING_DOWN"}
            and phase_trend in {"BULLISH", "BEARISH"}
            and regime_bias in {"BULLISH", "BEARISH"}
        ):
            self._add_adjustment(adjustments, -8, "Market Phase/Regime directional conflict")
            return
        self._apply_market_regime_adjustment(adjustments, regime, direction)

    def _regime_is_represented_by_phase(self, phase, regime):
        """Avoid scoring the same trend/range state twice through two classifiers."""
        if not isinstance(phase, dict) or not isinstance(regime, dict) or not regime.get("active"):
            return False
        phase_name = str(phase.get("phase", "")).strip().lower()
        regime_name = str(regime.get("regime", "UNKNOWN")).upper()
        phase_trend = str(phase.get("trend", "")).upper()
        regime_bias = str(regime.get("directional_bias", "NEUTRAL")).upper()

        if phase_name in {"expansion", "trending"} and regime_name in {"TRENDING_UP", "TRENDING_DOWN"}:
            # The phase and regime both describe the same trend. A conflict
            # remains visible through the regime adjustment instead of being hidden.
            return phase_trend in {"BULLISH", "BEARISH"} and phase_trend == regime_bias
        if phase_name in {"ranging", "consolidation"} and regime_name in {"RANGING", "COMPRESSION"}:
            return True
        return False

    def _apply_market_regime_adjustment(self, adjustments, regime, direction):
        """Use OHLCV regime as a modest score modifier, never as a standalone signal."""
        if not isinstance(regime, dict) or not regime.get("active") or direction not in ("LONG", "SHORT"):
            return

        name = str(regime.get("regime", "UNKNOWN")).upper()
        bias = str(regime.get("directional_bias", "NEUTRAL")).upper()
        if name in ("TRENDING_UP", "TRENDING_DOWN"):
            aligned = (direction == "LONG" and bias == "BULLISH") or (direction == "SHORT" and bias == "BEARISH")
            if aligned:
                self._add_adjustment(adjustments, 4, f"Market Regime aligned: {name}")
            else:
                self._add_adjustment(adjustments, -8, f"Market Regime opposing: {name}")
        elif name == "HIGH_VOLATILITY":
            self._add_adjustment(adjustments, -5, "Market Regime high volatility")
        elif name == "RANGING":
            self._add_adjustment(adjustments, -4, "Market Regime ranging")
        elif name == "COMPRESSION":
            self._add_adjustment(adjustments, -2, "Market Regime compression")
        elif name == "TRANSITION":
            self._add_adjustment(adjustments, -2, "Market Regime transition")

    def _apply_directional_adjustment(self, adjustments, seen_event_ids, module, direction, label, bonus, penalty):
        if not module or not isinstance(module, dict) or not module.get("active", False):
            return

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
        if event_id:
            identity = str(event_id).strip()
            if identity in seen_event_ids:
                return
            seen_event_ids.add(identity)

        module_direction = self._extract_direction(module)
        if module_direction == "NONE":
            return

        if self._match_direction_raw(module_direction, direction):
            self._add_adjustment(adjustments, bonus, f"{label} same direction")
        else:
            self._add_adjustment(adjustments, penalty, f"{label} mismatch")

    def _is_alignment_bonus(self, mtf, direction):
        if not mtf or not isinstance(mtf, dict):
            return False

        if not mtf.get("valid", False):
            return False

        mtf_direction = mtf.get("entry") or mtf.get("direction")
        if not mtf_direction:
            return False

        return self._match_direction_raw(mtf_direction, direction)

    def _has_stack_confluence(self, confluence):
        if not isinstance(confluence, dict):
            return False

        checks = confluence.get("checks") or []
        return any("✔ Stack Confluence" in str(item) for item in checks)

    def _high_quality_mismatch_override(self, signal_grade, signal_strength, signal_confidence, rr_value, soft_blockers):
        if len(soft_blockers) != Config.DECISION_EXCEPTION_MAX_SOFT_BLOCKERS:
            return False

        if signal_grade not in ["S+", "S"]:
            return False

        if signal_strength != "ELITE":
            return False

        if signal_confidence < Config.DECISION_EXCEPTION_MIN_CONFIDENCE:
            return False

        if rr_value is None or rr_value < Config.DECISION_EXCEPTION_MIN_RR:
            return False

        return any("mismatch" in item["label"].lower() for item in soft_blockers)

    def _collect_quality_blockers(
        self,
        signal_grade,
        signal_confidence,
        rr_value,
        minimum_rr,
        direction,
        mtf,
        cisd,
        market_phase,
        confluence,
    ):
        if not bool(getattr(Config, "QUALITY_FILTERS_ENABLED", True)):
            return []

        blockers = []

        min_grade = str(getattr(Config, "QUALITY_MIN_GRADE", "S")).strip().upper()
        if not self._grade_at_least(signal_grade, min_grade):
            self._append_unique(blockers, f"Grade below quality minimum: {signal_grade or 'NONE'} < {min_grade}")

        min_confidence = float(getattr(Config, "QUALITY_MIN_CONFIDENCE", 95))
        if signal_confidence < min_confidence:
            self._append_unique(
                blockers,
                f"Confidence below quality minimum: {self._fmt_number(signal_confidence)} < {self._fmt_number(min_confidence)}",
            )

        legacy_minimum_rr = float(getattr(Config, "MINIMUM_RR", 3.0))
        # Net-R mode uses its own lower floor; applying the legacy gross-target
        # floor here would silently undo the cost-adjusted execution policy.
        quality_min_rr = (
            float(minimum_rr)
            if float(minimum_rr) < legacy_minimum_rr
            else max(float(getattr(Config, "QUALITY_MIN_RR", 3.0)), float(minimum_rr))
        )
        if rr_value is None or rr_value < quality_min_rr:
            self._append_unique(
                blockers,
                f"RR below quality minimum: {self._fmt_number(rr_value)} < {self._fmt_number(quality_min_rr)}",
            )

        min_confluence_score = float(getattr(Config, "QUALITY_MIN_CONFLUENCE_SCORE", 80))
        confluence_score = self._safe_number((confluence or {}).get("score"), 0.0)
        if confluence_score < min_confluence_score:
            self._append_unique(
                blockers,
                f"Confluence below quality minimum: {self._fmt_number(confluence_score)} < {self._fmt_number(min_confluence_score)}",
            )

        if direction not in ["LONG", "SHORT"]:
            # Yön yokken (sinyal zaten WAIT/geçersiz) alignment filtreleri anlamsız
            # ve sinyalin 'Signal direction invalid' engeline ek olarak gereksiz
            # "alignment missing" etiketi üretir. Bu zinciri bozma.
            return blockers

        if bool(getattr(Config, "QUALITY_REQUIRE_CISD_ALIGNMENT", True)):
            if not (cisd and cisd.get("active") and self._match_direction(cisd, direction)):
                self._append_unique(blockers, "CISD alignment missing")

        if bool(getattr(Config, "QUALITY_REQUIRE_STACK_CONFLUENCE", True)) and not self._has_stack_confluence(confluence):
            self._append_unique(blockers, "Stack Confluence missing")

        phase = str((market_phase or {}).get("phase", "")).strip()
        allowed_phases = set(getattr(Config, "QUALITY_ALLOWED_MARKET_PHASES", ("Expansion", "Trending", "Reversal")))
        if phase not in allowed_phases:
            self._append_unique(blockers, f"Market phase not tradeable: {phase or 'Unknown'}")

        return blockers

    def _grade_at_least(self, grade, minimum_grade):
        rank = {
            "D": 1,
            "C": 2,
            "B": 3,
            "A": 4,
            "A+": 5,
            "S": 6,
            "S+": 7,
        }
        return rank.get(str(grade or "").strip().upper(), 0) >= rank.get(str(minimum_grade or "").strip().upper(), 0)

    def _build_decision_reason(self, score, bonuses, soft_blockers, critical_blockers, action, override_applies):
        lines = [f"Decision Score: {self._fmt_number(score, force_int=True)}"]

        for item in bonuses:
            lines.append(self._format_adjustment_line(item))

        for item in soft_blockers:
            lines.append(self._format_adjustment_line(item))

        if critical_blockers:
            lines.append("Critical Blockers:")
            for item in critical_blockers:
                lines.append(f"- {item}")

        if override_applies:
            lines.append("Override: high-quality mismatch exception met")

        lines.append(f"Final Action: {action}")
        return "\n".join(lines)

    def _format_adjustment_line(self, item):
        delta = int(item["delta"])
        sign = "+" if delta > 0 else ""
        return f"{sign}{delta} {item['label']}"

    def _add_adjustment(self, adjustments, delta, label):
        if delta == 0:
            return
        adjustments.append({"delta": delta, "label": label})

    def _append_unique(self, items, value):
        if value is not None and value not in items:
            items.append(value)

    def _clamp_score(self, value):
        minimum_score = float(getattr(Config, "DECISION_SCORE_MIN", 0))
        maximum_score = float(getattr(Config, "DECISION_SCORE_MAX", 100))
        return max(minimum_score, min(maximum_score, value))

    def _safe_number(self, value, default=None):
        if isinstance(value, bool):
            return default
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return default
        return number if math.isfinite(number) else default

    def _fmt_number(self, value, force_int=False):
        if value is None:
            return "None"
        try:
            numeric_value = float(value)
        except (TypeError, ValueError):
            return str(value)

        if force_int:
            return str(int(round(numeric_value)))
        if numeric_value.is_integer():
            return str(int(numeric_value))
        return str(round(numeric_value, 2))

    def _normalize_direction(self, signal_dir):
        if signal_dir in ["LONG", "SHORT"]:
            return signal_dir
        return "WAIT"

    def _extract_direction(self, module):
        if not isinstance(module, dict):
            return "NONE"

        for key in ("direction", "signal", "trend", "state_direction"):
            value = module.get(key)
            if value:
                return value

        best = module.get("best")
        if isinstance(best, dict):
            for key in ("direction", "signal", "trend"):
                value = best.get(key)
                if value:
                    return value

        return "NONE"

    def _match_direction(self, module, direction):
        module_direction = self._extract_direction(module)
        return self._match_direction_raw(module_direction, direction)

    def _match_direction_raw(self, module_direction, direction):
        return (
            (module_direction in ["BULLISH", "LONG"] and direction == "LONG")
            or (module_direction in ["BEARISH", "SHORT"] and direction == "SHORT")
        )
