"""Paired SMC replays. State is isolated across arms and symbols."""
from collections import Counter

from .seyir_audit import summarize
from .seyir_v2 import fresh, monitor, number


def exit_review(candidate, entry, stop, fill_ms):
    note = candidate["seyir_v2"]
    plan = dict(symbol=note["symbol"], direction=candidate["direction"], entry=entry,
                stop_loss=stop, opened_at=note["at"], entry_reached_at=fill_ms, seyir_v2=note)

    def on_close(bar):
        volume = getattr(bar, "volume", None)
        if number(volume) and volume > 0:
            monitor(plan, bar.close, bar.time + 300_000)
        return (plan.get("seyir_path") or {}).get("action") == "REVIEW"
    return on_close


class Comparison:
    """Process every winner, even if an earlier winner still occupies another arm."""

    def __init__(self, cutoff, **costs):
        self.cutoff = cutoff
        self.costs = costs
        self.trades = {arm: [] for arm in ("smc", "entry", "exit", "entry_exit")}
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
        geometry = tuple(candidate.get(k) for k in
                         ("direction", "entry_type", "entry", "stop_loss", "tp1", "tp2", "tp3", "tp4"))
        for arm, rows in self.trades.items():
            if arm in ("entry", "entry_exit") and note["verdict"] != "PASS":
                continue
            slot = arm, symbol
            if signal <= self.busy.get(slot, -1) or (slot, geometry) in self.seen:
                continue
            detail = {}
            outcome = _replay_selected(
                candidate, history, index, max_bars=None, verified_limit=True,
                funding_events=history.get("funding_records") or [], execution_diagnostics=detail,
                shadow_exit=arm in ("exit", "entry_exit"), **self.costs)
            if not outcome:
                reason = detail.get("reason", "NO_FILL")
                self.diagnostics[arm][reason] += 1
                if reason == "POSITION_OPEN_AT_DATA_CUTOFF":
                    self.busy[slot] = float("inf")
                    mark = _replay_selected(
                        candidate, history, index, max_bars=None, verified_limit=True, mark_at_end=True,
                        funding_events=history.get("funding_records") or [],
                        shadow_exit=arm in ("exit", "entry_exit"), **self.costs)
                    if mark and mark["exit_reason"] == "TIME_EXIT":
                        self.marks[arm].append(dict(mark, symbol=symbol))
                elif candidate["entry_type"] == "LIMIT":
                    self.busy[slot] = signal+self.costs["limit_expiry_bars"]*900_000-1
                continue
            self.busy[slot] = outcome["closed_at_ms"]
            self.seen.add((slot, geometry))
            row = dict(outcome, symbol=symbol, direction=candidate["direction"], signal_time_ms=signal,
                       route=note["route"], regime=note["regime"])
            row["split"] = _validation_split(row, self.cutoff)
            rows.append(row)

    def report(self):
        return dict(cutoff=self.cutoff, reasons=dict(self.reasons), diagnostics=self.diagnostics,
                    arms={name: dict(all=summarize(rows),
                                     **{split: summarize([r for r in rows if r["split"] == split])
                                        for split in ("is", "oos", "purged")},
                                     reviews=sum(r["exit_reason"] == "SHADOW_EXIT" for r in rows),
                                     open_marks=self.marks[name],
                                     net_if_closed=(summarize(rows+self.marks[name])["net"]
                                                    if len(self.marks[name]) == self.diagnostics[name]["POSITION_OPEN_AT_DATA_CUTOFF"]
                                                    else None), trades=rows)
                          for name, rows in self.trades.items()})
