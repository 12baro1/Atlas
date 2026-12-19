"""Paired SMC replays. State is isolated across arms and symbols."""
from collections import Counter

from .profit_guard import preview
from .seyir_audit import summarize
from .entry_check import status as sweep_status
from .seyir_v2 import fresh, market_state, monitor, number


PAIRED = ("exit_smc_slots", "protection_smc_slots", "pivot_protection_smc_slots")


def exit_review(candidate, entry, stop, fill_ms, *, pivot_only=False):
    note = candidate["seyir_v2"]
    plan = dict(symbol=note["symbol"], direction=candidate["direction"], entry=entry,
                stop_loss=stop, opened_at=note["at"], entry_reached_at=fill_ms, seyir_v2=note)

    def on_close(bar):
        volume = getattr(bar, "volume", None)
        if not number(volume) or volume <= 0:
            return False
        stamp = bar.time + 300_000
        monitor(plan, bar.close, stamp)
        path = plan.get("seyir_path") or {}
        return (path.get("at") == stamp and path.get("action") == "REVIEW"
                and (not pivot_only or path.get("review_reason") == "PIVOT"))
    return on_close


def _fill_key(row):
    return tuple(row[k] for k in ("symbol", "direction", "signal_time_ms", "fill_time_ms",
                                  "entry_type", "entry", "stop_loss"))


def entry_changes(baseline, trial):
    """Attribute closed P&L to the entry veto and subsequent changes in availability."""
    base = {_fill_key(row): row for row in baseline}
    new = {_fill_key(row): row for row in trial}
    if len(base) != len(baseline) or len(new) != len(trial):
        raise ValueError("Duplicate closed fill")
    missing = [r for k, r in base.items() if k not in new]
    added = [r for k, r in new.items() if k not in base]
    return dict(common=len(base.keys() & new.keys()),
                opposed=summarize([r for r in missing if r["market"] == "OPPOSED"]),
                unknown=summarize([r for r in missing if r["market"] == "UNKNOWN"]),
                displaced=summarize([r for r in missing if r["market"] in ("ALIGNED", "MIXED")]),
                added=summarize(added),
                closed_delta=round(sum(r["net_r"] for r in trial) - sum(r["net_r"] for r in baseline), 4))


def matched_exits(baseline, trial):
    """Compare only identical fills closed in both arms, excluding open marks."""
    original = {_fill_key(row): row["net_r"] for row in baseline}
    pairs = [(original[_fill_key(r)], r["net_r"]) for r in trial if _fill_key(r) in original]
    return dict(n=len(pairs), baseline_only=len(baseline)-len(pairs), trial_only=len(trial)-len(pairs),
                net_delta=round(sum(b-a for a, b in pairs), 4) if pairs else None,
                improved=sum(b > a for a, b in pairs), worse=sum(b < a for a, b in pairs),
                winners_cut=sum(a > 0 and b < a for a, b in pairs),
                losses_reversed=sum(a < 0 < b for a, b in pairs))


def sensitivity(rows):
    """Remove one contributor at a time. Do not optimize or re-enter freed slots."""
    by_day, by_symbol = Counter(), Counter()
    for row in rows:
        by_day[row["fill_time_ms"] // 86_400_000] += row["net_r"]
        by_symbol[row["symbol"]] += row["net_r"]

    def excluding_best(values):
        # A lone trade/day/symbol leaves no sample to evaluate.
        return round(sum(values) - max(values), 4) if len(values) > 1 else None

    return dict(entry_days=len(by_day), symbols=len(by_symbol),
                net_without_best_trade=excluding_best([r["net_r"] for r in rows]),
                net_without_best_day=excluding_best(by_day.values()),
                net_without_best_symbol=excluding_best(by_symbol.values()),
                by_symbol={s: summarize([r for r in rows if r["symbol"] == s]) for s in sorted(by_symbol)},
                by_direction={d: summarize([r for r in rows if r["direction"] == d]) for d in ("LONG", "SHORT")})


class Comparison:
    """Process every winner, even if an earlier winner still occupies another arm."""

    def __init__(self, cutoff, *, collect_portfolio=False, paired_only=False, **costs):
        self.attempts = {arm: [] for arm in ("smc", "exit_smc_slots")} if collect_portfolio else {}
        self.cutoff = cutoff
        self.costs = costs
        arms = ("smc", "exit_smc_slots") if paired_only else (
            "smc", "entry", "exit", "entry_exit", "quality", "protection", "quality_protection", *PAIRED)
        self.trades = {arm: [] for arm in arms}
        self.marks = {arm: [] for arm in self.trades}
        self.busy = {}
        self.seen = set()
        self.reasons = Counter()
        self.diagnostics = {arm: Counter() for arm in self.trades}

    def observe(self, symbol, candidate, history, index):
        from strategy_backtest import _replay_selected, _validation_split
        if not candidate or candidate.get("strategy_id") != "smc" or candidate.get("model_id"):
            return
        if not history.get("5m"):
            raise ValueError("Seyir V2 requires 5m execution history")
        signal = history["15m"][index].time + 900_000
        note = candidate.get("seyir_v2")
        if not fresh(note, symbol, candidate["direction"], signal):
            raise ValueError("Missing or stale Seyir V2 review")
        self.reasons[note["reason"]] += 1
        context = dict(market=market_state(note), sweep=sweep_status(note), regime=note["regime"],
                       tactical=note.get("tactical", "UNKNOWN"), route=note["route"])
        # Reprice from this replay's rates, including stress runs. Never
        # reuse the display estimate, which belongs to a different fee model.
        partial = preview(candidate, {
            "maker_fee": self.costs.get("maker_fee", .0002),
            "taker_fee": self.costs.get("taker_fee", .0005),
            "spread_rate": self.costs.get("spread_rate", .0002),
            "slippage_rate": self.costs.get("slippage_rate", .0003),
        })
        geometry = tuple(candidate.get(k) for k in
                         ("direction", "entry_type", "entry", "stop_loss", "tp1", "tp2", "tp3", "tp4"))
        # Snapshot eligibility BEFORE replaying the new signal. The paired
        # exits cannot reuse a symbol while its original SMC plan is active.
        baseline = "smc", symbol
        smc_available = signal > self.busy.get(baseline, -1) and (baseline, geometry) not in self.seen
        for arm, rows in self.trades.items():
            if arm in PAIRED and not smc_available:
                self.diagnostics[arm]["SMC_SLOT_BLOCKED"] += 1
                continue
            if arm in ("entry", "entry_exit") and note["verdict"] != "PASS":
                continue
            slot = arm, symbol
            if signal <= self.busy.get(slot, -1) or (slot, geometry) in self.seen:
                continue
            check = arm in ("quality", "quality_protection")
            hybrid = arm == "pivot_protection_smc_slots"
            protect = hybrid or arm in ("protection", "quality_protection", "protection_smc_slots")
            if check and (not partial or not partial["covered"]):
                self.diagnostics[arm]["PARTIAL_COST" if partial else "PARTIAL_UNKNOWN"] += 1
                continue
            if protect and not (number(note.get("atr")) and note["atr"] > 0
                                and number(candidate.get("tick_size")) and candidate["tick_size"] > 0):
                self.diagnostics[arm]["PROTECTION_UNAVAILABLE"] += 1
                continue
            capture = arm in self.attempts
            detail = {"capture_fills": True} if capture else {}
            options = dict(max_bars=None, verified_limit=True,
                           funding_events=history.get("funding_records") or [],
                           shadow_exit=hybrid or arm in ("exit", "entry_exit", "exit_smc_slots"),
                           pivot_only=hybrid,
                           check_partial=check, protect_profit=protect, **self.costs)
            outcome = _replay_selected(candidate, history, index, execution_diagnostics=detail, **options)
            if capture:
                # Include rejected fills and pending orders. A portfolio that
                # reserves only eventual winners would know future fills.
                attempt = dict(symbol=symbol, signal=signal, candidate=candidate, detail=detail,
                               outcome=outcome, mark=None)
                self.attempts[arm].append(attempt)
            if not outcome:
                reason = detail.get("reason", "NO_FILL")
                self.diagnostics[arm][reason] += 1
                if reason == "POSITION_OPEN_AT_DATA_CUTOFF":
                    self.busy[slot] = float("inf")
                    mark = _replay_selected(candidate, history, index, mark_at_end=True,
                                            execution_diagnostics=detail if capture else None, **options)
                    if mark and mark["exit_reason"] == "TIME_EXIT":
                        if capture:
                            attempt["mark"] = mark
                        self.marks[arm].append(dict(mark, symbol=symbol, direction=candidate["direction"],
                                                    signal_time_ms=signal, **context))
                elif candidate["entry_type"] == "LIMIT":
                    self.busy[slot] = signal+self.costs["limit_expiry_bars"]*900_000-1
                continue
            self.busy[slot] = outcome["closed_at_ms"]
            self.seen.add((slot, geometry))
            row = dict(outcome, symbol=symbol, direction=candidate["direction"], signal_time_ms=signal,
                       **context)
            row["split"] = _validation_split(row, self.cutoff)
            rows.append(row)

    def report(self):
        return dict(cutoff=self.cutoff, reasons=dict(self.reasons), diagnostics=self.diagnostics,
                    matched_exits={name: matched_exits(self.trades["smc"], self.trades[name])
                                   for name in ("exit", "protection", *PAIRED) if name in self.trades},
                    arms={name: dict(all=summarize(rows), sensitivity=sensitivity(rows),
                                     by_sweep={key: summarize([r for r in rows if r["sweep"] == key])
                                               for key in sorted({r["sweep"] for r in rows})},
                                     **{split: summarize([r for r in rows if r["split"] == split])
                                        for split in ("is", "oos", "purged")},
                                     reviews=sum(r["exit_reason"] == "SHADOW_EXIT" for r in rows),
                                     protected_stops=sum(r["exit_reason"] == "PROTECTED_STOP" for r in rows),
                                     open_marks=self.marks[name],
                                     net_if_closed=(summarize(rows+self.marks[name])["net"]
                                                    if len(self.marks[name]) == self.diagnostics[name]["POSITION_OPEN_AT_DATA_CUTOFF"]
                                                    else None), trades=rows)
                          for name, rows in self.trades.items()})
