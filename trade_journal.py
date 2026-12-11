"""
trade_journal.py
Atlas Trade Journal & Performance Analytics Engine
"""

from __future__ import annotations

import copy
import gzip
import json
import math
import sqlite3
import statistics
import time
import uuid
from collections import defaultdict
from pathlib import Path

from canonical_features import build_fingerprint, normalize_features, parse_fingerprint


def _gzip_payload(payload):
    """Snapshot'ı gzip'li BLOB'a çevirir (arşivde yer kazandırır)."""
    return gzip.compress(json.dumps(payload, default=str).encode("utf-8"))


def breached_setup_stop(direction, stop, opened_at, evidence):
    """A later fully closed bar must confirm loss of this particular plan's stop."""
    if not opened_at or evidence["cutoff"] < opened_at or stop is None:
        return False
    price = evidence["structure_close"]
    return ((direction == "LONG" and price <= stop) or
            (direction == "SHORT" and price >= stop))


class TradeJournal:
    """Atlas analiz, trade ve performans kayıtlarını tek bir yerde toplar."""

    _BREAK_EVEN_TARGET = 2
    _INCLUDE_OPENING_TIMESTAMP = False

    def __init__(self, db_path=None):
        self.db_path = str(db_path) if db_path else None
        self._snapshots = []
        self._trades = []
        self._signal_outcomes = []
        self._manual_trades = []
        self._engine_stats = defaultdict(lambda: {"wins": 0, "losses": 0, "total": 0})
        self._ensure_store()
        self._enforce_retention()

    @staticmethod
    def _compact_modules(modules):
        """Persist only outcome-relevant module evidence, not full candle payloads."""
        if not isinstance(modules, dict):
            return {}
        compact = {}
        allowed = ("active", "direction", "signal", "trend", "confidence", "score", "grade", "reason")
        for name, payload in modules.items():
            if not isinstance(payload, dict):
                continue
            item = {key: copy.deepcopy(payload[key]) for key in allowed if key in payload}
            best = payload.get("best")
            if isinstance(best, dict):
                item["best"] = {
                    key: copy.deepcopy(best[key])
                    for key in ("direction", "type", "confidence", "price", "level", "reason")
                    if key in best
                }
            if item:
                compact[str(name)] = item
        return compact

    @classmethod
    def _compact_trade_analysis(cls, analysis):
        """Keep the fields used by journal attribution and learning; drop raw modules/candles."""
        if not isinstance(analysis, dict):
            return {}
        source = analysis.get("analysis") if isinstance(analysis.get("analysis"), dict) else analysis
        compact = {
            key: copy.deepcopy(source.get(key))
            for key in ("signal", "confluence", "risk", "decision", "market_phase")
            if key in source
        }
        setup = source.get("setup_quality")
        if isinstance(setup, dict):
            compact_setup = {
                key: copy.deepcopy(setup[key])
                for key in ("features", "setup_fingerprint", "score", "confidence", "trade_allowed")
                if key in setup
            }
            scores = setup.get("module_scores")
            if isinstance(scores, dict):
                compact_setup["module_scores"] = {
                    str(name): {
                        key: copy.deepcopy(value[key])
                        for key in ("score", "active", "reason")
                        if key in value
                    }
                    for name, value in scores.items() if isinstance(value, dict)
                }
            compact["setup_quality"] = compact_setup
        if source is not analysis:
            compact["analysis"] = copy.deepcopy(compact)
        return compact

    def record_analysis(self, analysis, symbol=None, timeframe="multi", timestamp=None, metadata=None):
        """İşlem açılışındaki tüm analiz çıktısını snapshot olarak kaydeder."""
        snapshot = {
            "id": self._uuid("snapshot"),
            "timestamp": int(timestamp or time.time() * 1000),
            "symbol": symbol or analysis.get("symbol", "UNKNOWN"),
            "timeframe": timeframe,
            "decision": copy.deepcopy(analysis.get("decision") or {}),
            "signal": copy.deepcopy(analysis.get("signal") or {}),
            "confluence": copy.deepcopy(analysis.get("confluence") or {}),
            "risk": copy.deepcopy(analysis.get("risk") or {}),
            "entry": copy.deepcopy(analysis.get("entry") or {}),
            "market_phase": copy.deepcopy(analysis.get("market_phase") or {}),
            "session": self._extract_session(analysis),
            "killzone": self._extract_killzone(analysis),
            "modules": self._compact_modules(analysis.get("modules") or {}),
            "structure": self._compact_structure(analysis),
            "metadata": copy.deepcopy(metadata or {}),
        }

        self._snapshots.append(snapshot)
        self._persist_snapshot(snapshot)
        self._enforce_retention()
        return snapshot

    @staticmethod
    def _analysis_segment_value(analysis, section, key, default=None):
        if not isinstance(analysis, dict):
            return default
        source = analysis.get("analysis") if isinstance(analysis.get("analysis"), dict) else analysis
        payload = source.get(section) if isinstance(source, dict) else None
        return payload.get(key, default) if isinstance(payload, dict) else default

    def register_trade(self, trade, analysis=None, symbol=None, timestamp=None, metadata=None):
        """Açılan işlemi trade journal'a yazar."""
        now = int(timestamp or time.time() * 1000)
        trade_symbol = symbol or trade.get("symbol") or (analysis or {}).get("symbol")
        snapshot = self._latest_snapshot(symbol=trade_symbol) if trade_symbol else None

        record = {
            "id": self._uuid("trade"),
            "symbol": trade_symbol or "UNKNOWN",
            "side": trade.get("side") or trade.get("direction", "NONE"),
            "status": "OPEN",
            "opened_at": now,
            "closed_at": None,
            "entry": trade.get("entry"),
            "stop_loss": trade.get("stop_loss"),
            "take_profit": trade.get("tp4") or trade.get("tp3") or trade.get("take_profit"),
            "entry_type": trade.get("entry_type") or self._analysis_segment_value(analysis, "entry", "entry_type", "UNKNOWN"),
            "poi_source": trade.get("poi_source") or self._analysis_segment_value(analysis, "entry", "poi_source", "UNKNOWN"),
            "regime": trade.get("regime") or self._analysis_segment_value(analysis, "market_regime", "regime", "UNKNOWN"),
            "volatility_ratio": trade.get("volatility_ratio") if trade.get("volatility_ratio") is not None else self._analysis_segment_value(analysis, "market_regime", "volatility_ratio", None),
            "tp1": trade.get("tp1"),
            "tp2": trade.get("tp2"),
            "tp3": trade.get("tp3"),
            **({"tp4": trade["tp4"]} if trade.get("tp4") is not None else {}),
            "result": None,
            "rr": trade.get("rr"),
            "pnl_rr": None,
            "hold_seconds": None,
            "confidence": self._value_from(trade, "confidence", default=self._snapshot_value(snapshot, "signal", "confidence")),
            "confluence_score": self._value_from(trade, "confluence_score", default=self._snapshot_value(snapshot, "confluence", "score")),
            "market_phase": self._snapshot_value(snapshot, "market_phase", "phase") or trade.get("market_phase", "UNKNOWN"),
            "session": self._snapshot_value(snapshot, "session", "session") or trade.get("session", "UNKNOWN"),
            "killzone": self._snapshot_value(snapshot, "killzone", "name") or trade.get("killzone", "UNKNOWN"),
            "analysis_snapshot_id": snapshot["id"] if snapshot else None,
            "analysis": self._compact_trade_analysis(analysis or {}),
            "metadata": copy.deepcopy(metadata or {}),
            "closed_payload": None,
        }

        self._trades.append(record)
        self._persist_trade(record)
        return record

    def close_trade(self, trade_id, exit_price, result=None, timestamp=None, reason=None, exit_metadata=None):
        """Açık trade'i kapatır ve sonuç metriklerini hesaplar."""
        trade = self._find_trade(trade_id)
        # Closing is an idempotent lifecycle transition. Repeated terminal
        # events must not overwrite the first fill/exit or increment metrics twice.
        if trade is None or trade.get("status") != "OPEN":
            return None

        closed_at = int(timestamp or time.time() * 1000)
        result = result or self._infer_result(trade, exit_price)
        pnl_rr = self._calculate_trade_rr(trade, exit_price, result)

        trade["status"] = "CLOSED"
        trade["closed_at"] = closed_at
        trade["exit_price"] = exit_price
        trade["result"] = result
        trade["pnl_rr"] = pnl_rr
        trade["hold_seconds"] = max(0.0, (closed_at - trade["opened_at"]) / 1000.0)
        trade["close_reason"] = reason
        trade["closed_payload"] = copy.deepcopy(exit_metadata or {})

        self._persist_trade(trade)
        self._update_engine_stats(trade)
        return trade

    def open_trades(self, symbol=None):
        """Açık (OPEN) trade listesini döner; isteğe bağlı sembol filtreli."""
        out = []
        for trade in self._trades:
            if trade.get("status") != "OPEN":
                continue
            if symbol and trade.get("symbol") != symbol:
                continue
            out.append(trade)
        return out

    def closed_trades(self, symbol=None):
        """Kapanmış (CLOSED) trade listesini döner; isteğe bağlı sembol filtreli."""
        out = []
        for trade in self._trades:
            if trade.get("status") != "CLOSED":
                continue
            if symbol and trade.get("symbol") != symbol:
                continue
            out.append(trade)
        return out

    def resolve_open_signal(self, trade, candles):
        """Açık bir trade'i verilen mumlar üzerinden SL/TP vuruşuyla kapatır.

        Mum zamanları trade açılışından sonraki (>) kapanış mumu baz alınır ve
        ilk vuruş (SL ya da TP) sonucu belirler. Kapanmamışsa None döner.
        """
        opened_at = trade.get("opened_at") or 0
        side = trade.get("side", "LONG")
        stop_loss = trade.get("stop_loss")
        tps = [trade.get(k) for k in ("tp1", "tp2", "tp3")]
        tps = [tp for tp in tps if isinstance(tp, (int, float)) and tp]

        for candle in candles:
            ts = getattr(candle, "time", None)
            if ts is None or ts <= opened_at:
                continue

            high = getattr(candle, "high", None)
            low = getattr(candle, "low", None)
            if high is None or low is None:
                continue

            if side == "LONG":
                hit_sl = stop_loss is not None and low <= stop_loss
                hit_tp = bool(tps) and high >= tps[0]
            else:
                hit_sl = stop_loss is not None and high >= stop_loss
                hit_tp = bool(tps) and low <= tps[0]

            # When both levels are touched, preserve the conservative SL-first rule.
            if hit_sl:
                exit_price = stop_loss
                return self.close_trade(
                    trade["id"], exit_price, result="LOSS",
                    timestamp=ts, reason="stop_loss_hit",
                )
            if hit_tp:
                exit_price = tps[0]
                return self.close_trade(
                    trade["id"], exit_price, result="WIN",
                    timestamp=ts, reason="target_hit",
                )
        return None

    def resolve_open_signals(self, candles_by_symbol):
        """Geçerli mum verisiyle tüm açık sinyalleri çözer; kapananları döner."""
        closed = []
        for symbol, candles in candles_by_symbol.items():
            for trade in self.open_trades(symbol=symbol):
                closed_trade = self.resolve_open_signal(trade, candles)
                if closed_trade is not None:
                    closed.append(closed_trade)
        return closed

    def summary(self):
        """Trade geçmişinden ana performans özetini üretir."""
        closed_trades = [trade for trade in self._trades if trade.get("status") == "CLOSED"]
        if not closed_trades:
            return self._empty_summary()

        metrics = self._metrics(closed_trades)
        strengths = self.strength_report()
        weaknesses = self.weakness_report()
        return {
            "total_trades": len(closed_trades),
            "performance_gate": self.performance_gate(),
            "direction_statistics": self.direction_statistics(),
            "open_trades": len([trade for trade in self._trades if trade.get("status") == "OPEN"]),
            "wins": len([trade for trade in closed_trades if trade.get("result") == "WIN"]),
            "losses": len([trade for trade in closed_trades if trade.get("result") == "LOSS"]),
            "winrate": metrics["winrate"],
            "expectancy": metrics["expectancy"],
            "profit_factor": metrics["profit_factor"],
            "average_r": metrics["average_r"],
            "max_drawdown": metrics["max_drawdown"],
            "sharpe_like": metrics["sharpe_like"],
            "average_hold_seconds": metrics["average_hold_seconds"],
            "best_streak": metrics["best_streak"],
            "worst_streak": metrics["worst_streak"],
            "session_statistics": self.session_statistics(),
            "killzone_statistics": self.killzone_statistics(),
            "coin_statistics": self.coin_statistics(),
            "timeframe_statistics": self.timeframe_statistics(),
            "market_phase_statistics": self.market_phase_statistics(),
            "setup_statistics": self.setup_statistics(),
            "engine_statistics": self.engine_statistics(),
            "confidence_quality": self.confidence_quality(),
            "confluence_quality": self.confluence_quality(),
            "risk_quality": self.risk_quality(),
            "tp_sl_analysis": self.tp_sl_analysis(),
            "performance_trend": self.performance_trend(),
            "weaknesses": weaknesses,
            "strengths": strengths,
        }

    def performance_gate(self, minimum_trades=200, minimum_profit_factor=1.5,
                         maximum_drawdown_pct=10.0, risk_percent=1.0):
        """Persistent-journal validation; small samples can never be marked ready."""
        closed = sorted(self._closed_trades(), key=lambda item: item.get("closed_at") or 0)
        metrics = self._metrics(closed) if closed else {"profit_factor": 0.0}
        equity = peak = 100.0
        max_drawdown = 0.0
        risk_fraction = max(0.0, float(risk_percent)) / 100.0
        for trade in closed:
            pnl_r = self._num(trade.get("pnl_rr"))
            if pnl_r is None:
                rr = abs(self._num(trade.get("rr")) or 0.0)
                pnl_r = rr if trade.get("result") == "WIN" else -rr
            equity *= max(0.0, 1.0 + pnl_r * risk_fraction)
            peak = max(peak, equity)
            if peak > 0:
                max_drawdown = max(max_drawdown, (peak - equity) / peak * 100.0)
        sample_ok = len(closed) >= int(minimum_trades)
        pf = float(metrics.get("profit_factor") or 0.0)
        pf_ok = pf >= float(minimum_profit_factor)
        dd_ok = max_drawdown <= float(maximum_drawdown_pct)
        return {
            "ready": bool(sample_ok and pf_ok and dd_ok),
            "sample_sufficient": sample_ok,
            "closed_trades": len(closed),
            "minimum_trades": int(minimum_trades),
            "profit_factor": round(pf, 4),
            "minimum_profit_factor": float(minimum_profit_factor),
            "max_drawdown_pct": round(max_drawdown, 2),
            "maximum_drawdown_pct": float(maximum_drawdown_pct),
            "risk_percent_per_trade": float(risk_percent),
            "checks": {"sample": sample_ok, "profit_factor": pf_ok, "drawdown": dd_ok},
        }

    def direction_statistics(self):
        """LONG and SHORT performance are measured independently."""
        closed = self._closed_trades()
        output = {}
        for side in ("LONG", "SHORT"):
            trades = [trade for trade in closed if str(trade.get("side") or "").upper() == side]
            output[side] = {
                "total": len(trades),
                **(self._metrics(trades) if trades else {
                    "winrate": 0.0, "expectancy": 0.0, "profit_factor": 0.0,
                    "average_r": 0.0, "max_drawdown": 0.0,
                }),
            }
        return output

    def daily_report(self):
        return self._periodic_report("day")

    def weekly_report(self):
        return self._periodic_report("week")

    def monthly_report(self):
        return self._periodic_report("month")

    def session_statistics(self):
        grouped = defaultdict(list)
        for trade in self._closed_trades():
            grouped[trade.get("session", "UNKNOWN")].append(trade)
        return self._group_metrics(grouped)

    def killzone_statistics(self):
        grouped = defaultdict(list)
        for trade in self._closed_trades():
            grouped[trade.get("killzone", "UNKNOWN")].append(trade)
        return self._group_metrics(grouped)

    def coin_statistics(self):
        grouped = defaultdict(list)
        for trade in self._closed_trades():
            grouped[trade.get("symbol", "UNKNOWN")].append(trade)
        return self._group_metrics(grouped)

    def timeframe_statistics(self):
        grouped = defaultdict(list)
        for snapshot in self._snapshots:
            grouped[snapshot.get("timeframe", "UNKNOWN")].append(snapshot)
        return {
            timeframe: self._snapshot_group_metrics(items)
            for timeframe, items in grouped.items()
        }

    def market_phase_statistics(self):
        grouped = defaultdict(list)
        for trade in self._closed_trades():
            grouped[trade.get("market_phase", "UNKNOWN")].append(trade)
        return self._group_metrics(grouped)

    def setup_statistics(self):
        grouped = defaultdict(list)
        for trade in self._closed_trades():
            setup = trade.get("analysis", {}).get("decision", {}).get("action") or trade.get("side", "UNKNOWN")
            grouped[setup].append(trade)
        return self._group_metrics(grouped)

    def engine_statistics(self):
        return {engine: stats.copy() for engine, stats in self._engine_stats.items()}

    def confidence_quality(self):
        return self._bucket_quality("confidence")

    def confluence_quality(self):
        return self._bucket_quality("confluence_score")

    def risk_quality(self):
        closed = self._closed_trades()
        if not closed:
            return {"average_rr": 0, "average_risk_reward": 0, "risk_adjusted_winrate": 0}

        risk_values = [trade.get("rr") or trade.get("pnl_rr") or 0 for trade in closed]
        avg_rr = sum(risk_values) / len(risk_values)
        risk_adjusted_winrate = sum(1 for trade in closed if trade.get("result") == "WIN") / len(closed) * 100
        return {
            "average_rr": round(avg_rr, 2),
            "average_risk_reward": round(avg_rr, 2),
            "risk_adjusted_winrate": round(risk_adjusted_winrate, 2),
        }

    def tp_sl_analysis(self):
        closed = self._closed_trades()
        if not closed:
            return {"tp1_hit_rate": 0, "tp2_hit_rate": 0, "tp3_hit_rate": 0, "stop_rate": 0}

        total = len(closed)
        return {
            "tp1_hit_rate": round(sum(1 for trade in closed if trade.get("tp1_hit") or trade.get("result") == "WIN") / total * 100, 2),
            "tp2_hit_rate": round(sum(1 for trade in closed if trade.get("tp2_hit") or trade.get("pnl_rr", 0) >= 2) / total * 100, 2),
            "tp3_hit_rate": round(sum(1 for trade in closed if trade.get("tp3_hit") or trade.get("pnl_rr", 0) >= 3) / total * 100, 2),
            "stop_rate": round(sum(1 for trade in closed if trade.get("result") == "LOSS") / total * 100, 2),
        }

    def performance_trend(self):
        closed = self._closed_trades()
        if len(closed) < 3:
            return {"direction": "FLAT", "slope": 0, "series": []}

        rolling = []
        for index in range(0, len(closed)):
            window = closed[max(0, index - 4): index + 1]
            rolling.append(sum(self._trade_value(trade) for trade in window) / len(window))

        slope = rolling[-1] - rolling[0]
        direction = "UP" if slope > 0 else "DOWN" if slope < 0 else "FLAT"
        return {"direction": direction, "slope": round(slope, 4), "series": [round(value, 4) for value in rolling]}

    def weakness_report(self):
        closed = self._closed_trades()
        if not closed:
            return []

        weaknesses = []
        if self.confidence_quality().get("calibration_gap", 0) > 15:
            weaknesses.append("Confidence calibration is loose")
        if self.confluence_quality().get("calibration_gap", 0) > 15:
            weaknesses.append("Confluence does not predict outcome well enough")
        if self.tp_sl_analysis().get("stop_rate", 0) > 55:
            weaknesses.append("Stop loss rate is elevated")
        if self.performance_trend().get("direction") == "DOWN":
            weaknesses.append("Recent performance is deteriorating")
        return weaknesses

    def strength_report(self):
        closed = self._closed_trades()
        if not closed:
            return []

        strengths = []
        metrics = self._metrics(closed)
        if metrics.get("winrate", 0) >= 55:
            strengths.append("Win rate is competitive")
        if metrics.get("profit_factor", 0) >= 1.3:
            strengths.append("Profit factor is healthy")
        if self._best_setup_name():
            strengths.append(f"Best setup: {self._best_setup_name()}")
        if self.performance_trend().get("direction") == "UP":
            strengths.append("Recent performance is improving")
        return strengths

    def recommendations_for_decision_engine(self):
        summary = self.summary()
        return {
            "preferred_setups": self._top_keys(self.setup_statistics()),
            "preferred_sessions": self._top_keys(self.session_statistics()),
            "preferred_killzones": self._top_keys(self.killzone_statistics()),
            "preferred_phases": self._top_keys(self.market_phase_statistics()),
            "confidence_floor": self._confidence_floor(),
            "confluence_floor": self._confluence_floor(),
            "risk_floor": 1.0 if summary["profit_factor"] >= 1.0 else 1.2,
            "weight_adjustments": self._weight_adjustments(),
            "notes": self.strength_report() + self.weakness_report(),
        }

    def report_bundle(self):
        """Decision Engine'in kullanabileceği yapılandırılmış çıktı üretir."""
        return {
            "analysis": self.analysis_summary(),
            "summary": self.summary(),
            "daily": self.daily_report(),
            "weekly": self.weekly_report(),
            "monthly": self.monthly_report(),
            "recommendations": self.recommendations_for_decision_engine(),
            "engine_statistics": self.engine_statistics(),
            "confidence_quality": self.confidence_quality(),
            "confluence_quality": self.confluence_quality(),
            "risk_quality": self.risk_quality(),
            "tp_sl_analysis": self.tp_sl_analysis(),
            "performance_trend": self.performance_trend(),
            "strengths": self.strength_report(),
            "weaknesses": self.weakness_report(),
        }

    def analysis_summary(self):
        """Kaydedilen analiz snapshot'larının agregasyonunu döndürür."""
        if not self._snapshots:
            return {
                "total_snapshots": 0,
                "symbols": {},
                "timeframes": {},
                "latest_snapshot": None,
            }

        symbols = defaultdict(int)
        timeframes = defaultdict(int)
        for snapshot in self._snapshots:
            symbols[snapshot.get("symbol", "UNKNOWN")] += 1
            timeframes[snapshot.get("timeframe", "UNKNOWN")] += 1

        return {
            "total_snapshots": len(self._snapshots),
            "symbols": dict(symbols),
            "timeframes": dict(timeframes),
            "latest_snapshot": copy.deepcopy(self._snapshots[-1]),
        }

    def _connect(self):
        """Kilitli veritabanına erişim için busy_timeout ile bağlantı açar."""
        connection = sqlite3.connect(self.db_path, timeout=30.0)
        connection.execute("PRAGMA busy_timeout = 30000")
        return connection

    def _ensure_store(self):
        if self.db_path:
            path = Path(self.db_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            with self._connect() as connection:
                self._create_tables(connection)
            self._load_from_db()

    def _retention_settings(self):
        try:
            from config import Config
        except Exception:
            Config = None
        retention_days = int(getattr(Config, "JOURNAL_RETENTION_DAYS", 30) if Config else 30)
        max_snapshots = int(getattr(Config, "JOURNAL_RETENTION_MAX_SNAPSHOTS", 30000) if Config else 30000)
        return retention_days, max_snapshots

    def _enforce_retention(self):
        """Büyüme kontrolü: eski snapshot'lar kalıcı analiz tablosundan arşive taşınır.

        - Eşik: JOURNAL_RETENTION_DAYS (gün) ve JOURNAL_RETENTION_MAX_SNAPSHOTS.
        - Arşivleme geri alınamaz silme DEĞİL: satırlar analysis_snapshots_archive
          tablosuna (gzip'lenmiş payload ile) taşınır ve bellekteki _snapshots /
          ana tablodan ayıklanır. Böylece atlas_journal.db büyümesi sınırlanır,
          geçmiş veri kaybolmaz.
        """
        if not self.db_path or not Path(self.db_path).exists():
            return
        retention_days, max_snapshots = self._retention_settings()
        if retention_days <= 0 and max_snapshots <= 0:
            return

        cutoff_ms = int(time.time() * 1000) - int(retention_days) * 86400 * 1000 if retention_days > 0 else 0
        self._snapshots.sort(key=lambda s: s.get("timestamp", 0))
        stale = [
            s for index, s in enumerate(self._snapshots)
            if (retention_days > 0 and s.get("timestamp", 0) < cutoff_ms)
            or (max_snapshots > 0 and len(self._snapshots) - index - 1 >= max_snapshots)
        ]

        if not stale:
            return
        archived_ids = set()
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS analysis_snapshots_archive (
                    id TEXT PRIMARY KEY,
                    timestamp INTEGER NOT NULL,
                    symbol TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    payload BLOB NOT NULL
                )
                """
            )
            for s in stale:
                try:
                    connection.execute(
                        "INSERT OR REPLACE INTO analysis_snapshots_archive (id, timestamp, symbol, timeframe, payload) VALUES (?, ?, ?, ?, ?)",
                        (
                            s.get("id"),
                            s.get("timestamp", 0),
                            s.get("symbol", "UNKNOWN"),
                            s.get("timeframe", "multi"),
                            _gzip_payload(s),
                        ),
                    )
                    connection.execute("DELETE FROM analysis_snapshots WHERE id = ?", (s.get("id"),))
                    archived_ids.add(s.get("id"))
                except Exception:
                    continue
            connection.commit()
        self._snapshots = [s for s in self._snapshots if s.get("id") not in archived_ids]
        if archived_ids:
            self._vacuum_if_large()

    def compact_database(self):
        """Create a verified SQLite backup, then reclaim free pages explicitly."""
        if not self.db_path or not Path(self.db_path).exists():
            return {"success": False, "reason": "journal database unavailable"}
        database_path = Path(self.db_path)
        stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
        backup_path = database_path.with_name(
            f"{database_path.name}.pre-vacuum-{stamp}.bak"
        )
        before_bytes = database_path.stat().st_size
        source = None
        backup = None
        try:
            source = sqlite3.connect(str(database_path), timeout=30.0)
            backup = sqlite3.connect(str(backup_path), timeout=30.0)
            source.backup(backup)
            integrity = backup.execute("PRAGMA integrity_check").fetchone()
            if not integrity or integrity[0] != "ok":
                raise RuntimeError("SQLite backup integrity check failed")
            backup.close()
            backup = None
            if not backup_path.exists() or backup_path.stat().st_size <= 0:
                raise RuntimeError("SQLite backup was not created")
            source.execute("VACUUM")
            source.execute("PRAGMA optimize")
            source.commit()
            after_bytes = database_path.stat().st_size
            return {
                "success": True,
                "backup_path": str(backup_path),
                "before_bytes": before_bytes,
                "after_bytes": after_bytes,
                "reclaimed_bytes": max(0, before_bytes - after_bytes),
            }
        except Exception as exc:
            return {
                "success": False,
                "reason": f"{type(exc).__name__}: {exc}",
                "backup_path": str(backup_path) if backup_path.exists() else None,
            }
        finally:
            if backup is not None:
                backup.close()
            if source is not None:
                source.close()

    def _vacuum_if_large(self):
        """Arşiv sonrası DB fiziksel olarak küçülür mü? (freepages isteğe bağlı)"""
        try:
            with self._connect() as connection:
                connection.execute("PRAGMA auto_vacuum=INCREMENTAL")
                connection.execute("PRAGMA incremental_vacuum")
                connection.execute("PRAGMA optimize")
                connection.commit()
        except Exception:
            pass

    def archive_stats(self):
        """Arşiv hakkında bilgi döner: gerçek silinmemiş, tabloya taşınmış satırlar."""
        if not self.db_path or not Path(self.db_path).exists():
            return {"archived_snapshots": 0, "active_snapshots": len(self._snapshots)}
        try:
            with self._connect() as connection:
                count = connection.execute("SELECT COUNT(*) FROM analysis_snapshots_archive").fetchone()[0]
            return {"archived_snapshots": count, "active_snapshots": len(self._snapshots)}
        except Exception:
            return {"archived_snapshots": 0, "active_snapshots": len(self._snapshots)}

    def _load_from_db(self):
        """Kalıcı SQLite'dan snapshot ve trade kayıtlarını belleğe geri yükler."""
        if not self.db_path or not Path(self.db_path).exists():
            return
        try:
            with self._connect() as connection:
                for table, order, target in (
                    ("analysis_snapshots", "timestamp", self._snapshots),
                    ("trades", "opened_at", self._trades),
                    ("signal_outcomes", "opened_at", self._signal_outcomes),
                    ("manual_trades", "opened_at", self._manual_trades),
                ):
                    for (payload,) in connection.execute(f"SELECT payload FROM {table} ORDER BY {order}"):
                        try:
                            target.append(json.loads(payload))
                        except (TypeError, ValueError):
                            continue
        except Exception:
            return

    def _create_tables(self, connection):
        # Yeni DB'lerde auto_vacuum=INCREMENTAL: arşivleme sonrası DELETEdilen
        # sayfalar `PRAGMA incremental_vacuum` ile fiziksel olarak geri kazanılır.
        # (auto_vacuum=0 ise incremental_vacuum no-op kalır ve dosya küçülmez.)
        try:
            connection.execute("PRAGMA auto_vacuum=INCREMENTAL")
        except Exception:
            pass
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS analysis_snapshots (
                id TEXT PRIMARY KEY,
                timestamp INTEGER NOT NULL,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                payload TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS trades (
                id TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                side TEXT NOT NULL,
                status TEXT NOT NULL,
                opened_at INTEGER NOT NULL,
                closed_at INTEGER,
                payload TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS signal_outcomes (
                signal_id TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                direction TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                status TEXT NOT NULL,
                opened_at INTEGER NOT NULL,
                resolved_at INTEGER,
                payload TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS manual_trades (
                id TEXT PRIMARY KEY,
                signal_id TEXT,
                symbol TEXT NOT NULL,
                side TEXT NOT NULL,
                status TEXT NOT NULL,
                opened_at INTEGER NOT NULL,
                closed_at INTEGER,
                payload TEXT NOT NULL
            )
            """
        )
        connection.commit()

    def _persist_snapshot(self, snapshot):
        if not self.db_path:
            return
        with self._connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO analysis_snapshots (id, timestamp, symbol, timeframe, payload) VALUES (?, ?, ?, ?, ?)",
                (snapshot["id"], snapshot["timestamp"], snapshot["symbol"], snapshot["timeframe"], json.dumps(snapshot, default=str)),
            )
            connection.commit()

    def _persist_trade(self, trade):
        if not self.db_path:
            return
        with self._connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO trades (id, symbol, side, status, opened_at, closed_at, payload) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (trade["id"], trade["symbol"], trade["side"], trade["status"], trade["opened_at"], trade.get("closed_at"), json.dumps(trade, default=str)),
            )
            connection.commit()

    def _persist_signal_outcome(self, outcome):
        if not self.db_path:
            return
        with self._connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO signal_outcomes (signal_id, symbol, direction, timeframe, status, opened_at, resolved_at, payload) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    outcome.get("signal_id"),
                    outcome.get("symbol"),
                    outcome.get("direction"),
                    outcome.get("timeframe"),
                    outcome.get("status"),
                    outcome.get("opened_at"),
                    outcome.get("resolved_at"),
                    json.dumps(outcome, default=str),
                ),
            )
            connection.commit()

    def _persist_manual_trade(self, manual_trade):
        if not self.db_path:
            return
        with self._connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO manual_trades (id, signal_id, symbol, side, status, opened_at, closed_at, payload) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    manual_trade.get("id"),
                    manual_trade.get("signal_id"),
                    manual_trade.get("symbol"),
                    manual_trade.get("side"),
                    manual_trade.get("status"),
                    manual_trade.get("opened_at"),
                    manual_trade.get("closed_at"),
                    json.dumps(manual_trade, default=str),
                ),
            )
            connection.commit()

    def _latest_snapshot(self, symbol=None):
        if not self._snapshots:
            return None
        if symbol is None:
            return self._snapshots[-1]
        for snapshot in reversed(self._snapshots):
            if snapshot.get("symbol") == symbol:
                return snapshot
        # Başka bir sembolün snapshot'unu bu trade'e iliştirme; yanlış
        # session/killzone/market_phase atıflarını önle.
        return None

    def _find_trade(self, trade_id):
        for trade in self._trades:
            if trade["id"] == trade_id:
                return trade
        return None

    def _infer_result(self, trade, exit_price):
        side = trade.get("side", "NONE")
        entry = trade.get("entry")
        stop_loss = trade.get("stop_loss")
        if entry is None or stop_loss is None or exit_price is None:
            # Yetersiz/geçersiz veriden kazanç uydurma; ölçümlere dahil etme.
            return "UNKNOWN"
        if side == "LONG":
            return "WIN" if exit_price >= entry else "LOSS"
        if side == "SHORT":
            return "WIN" if exit_price <= entry else "LOSS"
        return "WIN" if exit_price >= entry else "LOSS"

    def _calculate_trade_rr(self, trade, exit_price, result):
        entry = trade.get("entry")
        stop_loss = trade.get("stop_loss")
        if entry is None or stop_loss is None:
            return 0.0

        risk = abs(entry - stop_loss)
        if risk <= 0:
            return 0.0

        side = trade.get("side", "NONE")
        if side == "SHORT":
            rr = (entry - exit_price) / risk
        else:
            rr = (exit_price - entry) / risk

        if result == "LOSS":
            rr = -abs(rr)
        return round(rr, 4)

    def _update_engine_stats(self, trade):
        analysis = trade.get("analysis") or {}
        breakdown = {
            "signal": analysis.get("signal", {}),
            "confluence": analysis.get("confluence", {}),
            "risk": analysis.get("risk", {}),
            "decision": analysis.get("decision", {}),
        }

        for engine_name in breakdown:
            stats = self._engine_stats[engine_name]
            stats["total"] += 1
            if trade.get("result") == "WIN":
                stats["wins"] += 1
            elif trade.get("result") == "LOSS":
                stats["losses"] += 1

    def _closed_trades(self):
        return [trade for trade in self._trades if trade.get("status") == "CLOSED"]

    def _metrics(self, trades):
        wins = [trade for trade in trades if trade.get("result") == "WIN"]
        losses = [trade for trade in trades if trade.get("result") == "LOSS"]
        r_values = [trade.get("pnl_rr") or 0 for trade in trades]

        profit = sum(value for value in r_values if value > 0)
        loss = abs(sum(value for value in r_values if value < 0))
        profit_factor = profit / loss if loss > 0 else profit
        expectancy = sum(r_values) / len(r_values)
        average_r = expectancy
        winrate = (len(wins) / len(trades)) * 100
        max_drawdown = self._max_drawdown(r_values)
        sharpe_like = self._sharpe_like(r_values)
        average_hold_seconds = statistics.mean(trade.get("hold_seconds", 0) for trade in trades)
        best_streak, worst_streak = self._streaks(trades)

        return {
            "winrate": round(winrate, 2),
            "expectancy": round(expectancy, 4),
            "profit_factor": round(profit_factor, 4),
            "average_r": round(average_r, 4),
            "max_drawdown": round(max_drawdown, 4),
            "sharpe_like": round(sharpe_like, 4),
            "average_hold_seconds": round(average_hold_seconds, 2),
            "best_streak": best_streak,
            "worst_streak": worst_streak,
        }

    def _group_metrics(self, grouped):
        output = {}
        for key, trades in grouped.items():
            if not trades:
                continue
            metrics = self._metrics(trades)
            output[key] = {
                "total": len(trades),
                "wins": len([trade for trade in trades if trade.get("result") == "WIN"]),
                "losses": len([trade for trade in trades if trade.get("result") == "LOSS"]),
                **metrics,
            }
        return output

    def _snapshot_group_metrics(self, snapshots):
        if not snapshots:
            return {"total": 0, "avg_confidence": 0, "avg_confluence": 0, "avg_risk_rr": 0}
        return {
            "total": len(snapshots),
            "avg_confidence": round(statistics.mean(self._snapshot_value(snapshot, "signal", "confidence") or 0 for snapshot in snapshots), 2),
            "avg_confluence": round(statistics.mean(self._snapshot_value(snapshot, "confluence", "score") or 0 for snapshot in snapshots), 2),
            "avg_risk_rr": round(statistics.mean((snapshot.get("risk") or {}).get("rr") or 0 for snapshot in snapshots), 2),
        }

    def _bucket_quality(self, field_name):
        closed = self._closed_trades()
        if not closed:
            return {"calibration_gap": 0, "buckets": []}

        buckets = []
        for lower in range(0, 101, 20):
            upper = lower + 19
            items = [trade for trade in closed if lower <= (trade.get(field_name, 0) or 0) <= upper]
            if not items:
                continue
            winrate = len([trade for trade in items if trade.get("result") == "WIN"]) / len(items) * 100
            avg_conf = statistics.mean(trade.get(field_name, 0) or 0 for trade in items)
            buckets.append({"range": f"{lower}-{upper}", "total": len(items), "winrate": round(winrate, 2), "avg": round(avg_conf, 2)})

        if not buckets:
            return {"calibration_gap": 0, "buckets": []}

        calibration_gap = statistics.mean(abs(bucket["winrate"] - bucket["avg"]) for bucket in buckets)
        return {"calibration_gap": round(calibration_gap, 2), "buckets": buckets}

    def _streaks(self, trades):
        best = 0
        worst = 0
        current = 0
        current_sign = None

        for trade in trades:
            sign = 1 if trade.get("result") == "WIN" else -1
            if current_sign == sign or current_sign is None:
                current += sign
                current_sign = sign
            else:
                best = max(best, current)
                worst = min(worst, current)
                current = sign
                current_sign = sign

        best = max(best, current)
        worst = min(worst, current)
        return best, worst

    def _max_drawdown(self, r_values):
        peak = 0.0
        equity = 0.0
        drawdown = 0.0
        for value in r_values:
            equity += value
            peak = max(peak, equity)
            drawdown = min(drawdown, equity - peak)
        return abs(drawdown)

    def _sharpe_like(self, r_values):
        if len(r_values) < 2:
            return 0.0
        mean = statistics.mean(r_values)
        stdev = statistics.pstdev(r_values)
        if stdev == 0:
            return 0.0
        return mean / stdev

    def _periodic_report(self, period):
        closed = self._closed_trades()
        if not closed:
            return {"period": period, "total": 0}

        return {
            "period": period,
            "total": len(closed),
            "summary": self.summary(),
            "recommendations": self.recommendations_for_decision_engine(),
        }

    def _top_keys(self, mapping):
        if not mapping:
            return []
        ordered = sorted(mapping.items(), key=lambda item: (item[1].get("winrate", 0), item[1].get("profit_factor", 0)), reverse=True)
        return [key for key, _ in ordered[:3]]

    def _confidence_floor(self):
        quality = self.confidence_quality()
        if not quality.get("buckets"):
            return 0
        return round(min(bucket["avg"] for bucket in quality["buckets"]), 2)

    def _confluence_floor(self):
        quality = self.confluence_quality()
        if not quality.get("buckets"):
            return 0
        return round(min(bucket["avg"] for bucket in quality["buckets"]), 2)

    def _weight_adjustments(self):
        summary = self.summary()
        confidence_floor = self._confidence_floor()
        confluence_floor = self._confluence_floor()
        return {
            "confidence": 0.1 if confidence_floor >= 75 else -0.05,
            "confluence": 0.1 if confluence_floor >= 70 else -0.05,
            "risk": -0.1 if summary.get("max_drawdown", 0) > 5 else 0.05,
        }

    def _best_setup_name(self):
        setups = self.setup_statistics()
        if not setups:
            return None
        return self._top_keys(setups)[0] if self._top_keys(setups) else None

    def _empty_summary(self):
        return {
            "total_trades": 0,
            "performance_gate": self.performance_gate(),
            "direction_statistics": self.direction_statistics(),
            "open_trades": 0,
            "wins": 0,
            "losses": 0,
            "winrate": 0,
            "expectancy": 0,
            "profit_factor": 0,
            "average_r": 0,
            "max_drawdown": 0,
            "sharpe_like": 0,
            "average_hold_seconds": 0,
            "best_streak": 0,
            "worst_streak": 0,
            "session_statistics": {},
            "killzone_statistics": {},
            "coin_statistics": {},
            "timeframe_statistics": {},
            "market_phase_statistics": {},
            "setup_statistics": {},
            "engine_statistics": {},
            "confidence_quality": {"calibration_gap": 0, "buckets": []},
            "confluence_quality": {"calibration_gap": 0, "buckets": []},
            "risk_quality": {"average_rr": 0, "average_risk_reward": 0, "risk_adjusted_winrate": 0},
            "tp_sl_analysis": {"tp1_hit_rate": 0, "tp2_hit_rate": 0, "tp3_hit_rate": 0, "stop_rate": 0},
            "performance_trend": {"direction": "FLAT", "slope": 0, "series": []},
            "weaknesses": [],
            "strengths": [],
        }

    def _uuid(self, prefix):
        return f"{prefix}_{uuid.uuid4().hex}"

    def _snapshot_value(self, snapshot, *path):
        value = snapshot or {}
        for key in path:
            if not isinstance(value, dict):
                return None
            value = value.get(key)
        return value

    def _value_from(self, mapping, key, default=None):
        if isinstance(mapping.get(key), (int, float, str)):
            return mapping.get(key)
        return default

    def _compact_structure(self, analysis):
        structure = analysis.get("structure") or []
        compact = []
        for item in structure[-15:]:
            compact.append(
                {
                    "index": item.get("index"),
                    "label": item.get("label"),
                    "direction": item.get("direction"),
                    "bos": item.get("bos", False),
                    "choch": item.get("choch", False),
                }
            )
        return compact

    def _extract_session(self, analysis):
        session = analysis.get("session") or {}
        if isinstance(session, dict):
            return session.get("session") or session.get("name") or "UNKNOWN"
        return str(session) if session else "UNKNOWN"

    def _extract_killzone(self, analysis):
        killzone = analysis.get("killzone") or {}
        if isinstance(killzone, dict):
            return killzone.get("name") or killzone.get("session") or "UNKNOWN"
        return str(killzone) if killzone else "UNKNOWN"

    def resolve_signal_outcome(self, outcome, candles, max_steps=None):
        """Teorik sinyal sonucunu mumlar üzerinde ilerletir.

        Partial TP mantığı desteklenir: TP ağırlıkları normalize edilerek
        pozisyon paylarına çevrilir (varsayılan 3 TP → her biri %33.3).
        Koruyucu stop, belirlenen hedef alındığında girişe taşınır.
        TP sonrası SL gelen senaryo 'WIN' olarak değil gerçekleşen kısmi R
        ile işaretlenir.

        Dönüş: güncellenmiş outcome (kapanmışsa) veya None (henüz açık).
        """
        if outcome.get("status") != "PENDING":
            return outcome

        symbol = outcome.get("symbol")
        entry = self._num(outcome.get("entry"))
        stop_loss = self._num(outcome.get("stop_loss"))
        if entry is None or stop_loss is None:
            return None

        candles = self._candles_for_symbol(candles, symbol)
        opened_at = int(outcome.get("opened_at") or 0)
        first_eligible_at = opened_at + (0 if self._INCLUDE_OPENING_TIMESTAMP else 1)
        last_processed_at = int(outcome.get("last_processed_candle_time") or 0)
        matching = [
            candle for candle in candles
            if int(getattr(candle, "time", 0) or 0) >= first_eligible_at
            and int(getattr(candle, "time", 0) or 0) > last_processed_at
        ]
        matching.sort(key=lambda candle: int(getattr(candle, "time", 0) or 0))
        matching = matching[:max_steps] if max_steps else matching
        if not matching:
            return None

        side = outcome.get("direction", "LONG")
        from target_ladder import fill_order, prices as target_prices
        tps = [(i, self._num(tp)) for i, tp in enumerate(target_prices(outcome), 1) if tp is not None]
        break_even_target = outcome.get("break_even_target", 3 if outcome.get("tp4") is not None else self._BREAK_EVEN_TARGET)
        if outcome.get("tp4") is not None:
            tps = fill_order(tps, side, break_even_target)
        weights = self._norm_partial_weights(outcome)

        risk = abs(entry - stop_loss)
        if risk <= 0:
            return None

        reached = list(outcome.get("tps_hit") or [])
        trailing_stop = self._num(outcome.get("trailing_stop")) or stop_loss
        # Carry forward all previously realized partial R; only newly closed
        # candles are processed on this invocation.
        realized = self._num(outcome.get("realized_r"), 0.0) or 0.0
        hit_sl = bool(outcome.get("hit_sl"))
        mfe = float(outcome.get("max_favorable_excursion") or 0.0)
        mae = float(outcome.get("max_adverse_excursion") or 0.0)
        closed_all = len(reached) >= len(tps) and len(tps) > 0

        for candle in matching:
            low = self._num(getattr(candle, "low", None))
            high = self._num(getattr(candle, "high", None))
            close = self._num(getattr(candle, "close", None))
            if low is None or high is None:
                continue

            # A LIMIT setup is not an open theoretical position until its
            # entry price is actually traded. Do not count TP/SL on the
            # candle that first reaches entry: OHLC cannot prove intrabar order.
            if not outcome.get("entry_reached"):
                entry_touched = (
                    low <= entry if side == "LONG" else high >= entry
                )
                if entry_touched:
                    outcome["entry_reached"] = True
                    outcome["entry_reached_at"] = int(getattr(candle, "time", 0) or 0)
                    outcome["entry_tracking_source"] = "closed_ohlc"
                continue

            # MFE / MAE takibi
            if side == "LONG":
                if high is not None:
                    mfe = max(mfe, (high - entry))
                if low is not None:
                    mae = min(mae, (entry - low))
            else:
                if high is not None:
                    mae = min(mae, (entry - high))
                if low is not None:
                    mfe = max(mfe, (entry - low))

            if closed_all:
                break

            # SL önceliği: kalan pozisyon önce stop'tan çıkar.
            sl_zone_hit = False
            current_stop = trailing_stop
            if side == "LONG":
                if current_stop is not None and low <= current_stop:
                    sl_zone_hit = True
            elif current_stop is not None and high >= current_stop:
                sl_zone_hit = True

            if sl_zone_hit and not hit_sl:
                hit_sl = True
                closed_frac_of_current = sum(self._weight_for(weights, i) for i in reached)
                remaining = max(0.0, 1.0 - closed_frac_of_current)
                if side == "LONG":
                    rr_stop = (current_stop - entry) / risk
                else:
                    rr_stop = (entry - current_stop) / risk
                realized += remaining * rr_stop
                closed_all = True
                break

            # TP'leri sırayla dene
            for level_no, tp_price in tps:
                if level_no in reached:
                    continue
                valid_zone = (high >= tp_price) if side == "LONG" else (low <= tp_price)
                if not valid_zone:
                    continue
                weight = self._weight_for(weights, level_no)
                if side == "LONG":
                    rr_tp = (tp_price - entry) / risk
                else:
                    rr_tp = (entry - tp_price) / risk
                realized += weight * rr_tp
                reached.append(level_no)
                stop_moved_this_target = level_no == break_even_target
                if stop_moved_this_target:
                    if side == "LONG":
                        trailing_stop = max(current_stop if current_stop is not None else stop_loss, entry)
                    else:
                        trailing_stop = min(current_stop if current_stop is not None else stop_loss, entry)

                if len(reached) >= len(tps):
                    closed_all = True
                    break

                # OHLC cannot prove that a later TP was reached before the
                # protective stop moved by an earlier TP. Be conservative:
                # once the new stop is inside this candle's range, close the
                # remaining fraction here and do not count further targets.
                remaining = max(
                    0.0,
                    1.0 - sum(self._weight_for(weights, level) for level in reached),
                )
                moved_stop_hit = (
                    stop_moved_this_target
                    and remaining > 0.0
                    and (
                        (side == "LONG" and trailing_stop is not None and low <= trailing_stop)
                        or (side != "LONG" and trailing_stop is not None and high >= trailing_stop)
                    )
                )
                if moved_stop_hit:
                    if side == "LONG":
                        rr_stop = (trailing_stop - entry) / risk
                    else:
                        rr_stop = (entry - trailing_stop) / risk
                    realized += remaining * rr_stop
                    hit_sl = True
                    closed_all = True
                    break

        # Advance the candle cursor so subsequent calls cannot replay old bars.
        processed_times = [
            int(getattr(candle, "time", 0) or 0)
            for candle in matching
        ]
        if processed_times:
            outcome["last_processed_candle_time"] = max(processed_times)

        # Güncelle
        for level_no, _tp in tps:
            outcome[f"hit_tp{level_no}"] = level_no in reached
        outcome["hit_sl"] = hit_sl
        outcome["tps_hit"] = reached
        # Expose the highest achieved target while keeping multi-target signals
        # PENDING until their remaining targets or protective stop resolve.
        outcome["progress_status"] = (
            f"TP{max(int(level) for level in reached)}"
            if reached else None
        )
        outcome["trailing_stop"] = trailing_stop
        outcome["realized_r"] = round(realized, 4)
        outcome["max_favorable_excursion"] = round(mfe, 8)
        outcome["max_adverse_excursion"] = round(mae, 8)

        if closed_all or hit_sl:
            return self._finalize_signal_outcome(outcome)

        # Expiry kontrolü
        opened_at = int(outcome.get("opened_at") or 0)
        expiry_hours = self._signal_outcome_expiry_hours()
        last_ts = getattr(matching[-1], "time", 0) or int(time.time() * 1000)
        if expiry_hours > 0 and last_ts > opened_at + int(expiry_hours * 3600 * 1000):
            outcome["status"] = "EXPIRED"
            outcome["resolved_at"] = last_ts
            outcome["final_result"] = "EXPIRED"
            self._persist_signal_outcome(outcome)
            return outcome

        self._persist_signal_outcome(outcome)
        return None

    def _signal_round_trip_cost_rate(self):
        try:
            from config import Config
            rate = float(getattr(Config, "ROUND_TRIP_COST_RATE", 0.0012))
        except (TypeError, ValueError, OverflowError):
            return 0.0
        return max(0.0, rate) if math.isfinite(rate) else 0.0

    def _finalize_signal_outcome(self, outcome):
        """TP/sl ile kapanmış sinyali kalıcı duruma geçirir."""
        # Never charge execution costs twice if a terminal outcome is finalized again.
        finalized = outcome.get("status") in {"SL", "TP1", "TP2", "TP3", "TP4", "MANUAL_CLOSE"} and outcome.get("gross_realized_r") is not None
        gross_realized = float((outcome.get("gross_realized_r") if finalized else outcome.get("realized_r")) or 0.0)
        entry = self._num(outcome.get("entry"))
        stop_loss = self._num(outcome.get("stop_loss"))
        risk_distance = abs(entry - stop_loss) if entry is not None and stop_loss is not None else 0.0
        payload = outcome.get("payload") if isinstance(outcome.get("payload"), dict) else {}
        execution_costs = payload.get("execution_costs") if isinstance(payload.get("execution_costs"), dict) else {}
        cost_model = str(execution_costs.get("model") or "")
        fee_rr, spread_slippage_rr, execution_cost_rr = self._outcome_costs_in_r(
            outcome, entry, stop_loss, risk_distance, execution_costs, cost_model,
        )
        outcome["initial_risk_distance"] = round(risk_distance, 12)
        outcome["cost_model"] = cost_model or "legacy_round_trip"
        outcome["gross_realized_r"] = round(gross_realized, 4)
        outcome["fee_rr"] = round(fee_rr, 4)
        outcome["spread_slippage_rr"] = round(spread_slippage_rr, 4)
        outcome["execution_cost_rr"] = round(execution_cost_rr, 4)
        outcome["realized_r"] = round(gross_realized - execution_cost_rr, 4)
        if self._set_terminal_signal_status(outcome):
            outcome["resolved_at"] = int(time.time() * 1000)
        self._persist_signal_outcome(outcome)
        return outcome

    def _outcome_costs_in_r(self, outcome, entry, stop_loss, risk_distance, execution_costs, cost_model):
        """Value the recorded fill path without mutating the outcome."""
        if cost_model == "per_fill_maker_taker_with_market_friction":
            from execution_costs import realized_trade_cost
            from target_ladder import prices as target_prices
            targets = target_prices(outcome)
            reached_levels = list(outcome.get("tps_hit") or [])
            hit_sl = bool(outcome.get("hit_sl"))
            if outcome.get("exit_reason") == "MANUAL_CLOSE":
                exit_reason = "MANUAL_CLOSE"
                exit_price = self._num(outcome.get("manual_exit_price"))
            elif hit_sl:
                exit_reason = "TRAILING_STOP" if reached_levels else "STOP"
                exit_price = self._num(outcome.get("trailing_stop"), stop_loss)
            else:
                highest_hit = max((int(level) for level in reached_levels), default=0)
                exit_reason = f"TP{highest_hit}" if highest_hit else "STOP"
                exit_price = self._num(outcome.get(f"tp{highest_hit}"), stop_loss)
            costs = realized_trade_cost(
                entry_price=entry,
                exit_price=exit_price,
                entry_type=execution_costs.get("entry_type", "LIMIT"),
                exit_reason=exit_reason,
                targets=targets,
                reached_levels=reached_levels,
                tp_weights={f"tp{i}": weight for i, weight in enumerate(self._norm_partial_weights(outcome), 1)},
                partial_exits=True,
                maker_fee_rate=execution_costs.get("maker_fee_rate", 0.0002),
                taker_fee_rate=execution_costs.get("taker_fee_rate", 0.0005),
                spread_rate=execution_costs.get("spread_rate", 0.0002),
                slippage_rate=execution_costs.get("slippage_rate", 0.0003),
            )
            fee_cost = costs["entry_fee"] + costs["exit_fee"]
            spread_slippage_cost = costs["spread"] + costs["slippage"]
            fee_rr = fee_cost / risk_distance if risk_distance > 0 else 0.0
            spread_slippage_rr = spread_slippage_cost / risk_distance if risk_distance > 0 else 0.0
            execution_cost_rr = costs["total"] / risk_distance if risk_distance > 0 else 0.0
        else:
            # Legacy records keep their original cost assumptions for reproducibility.
            fee_rate = self._num(execution_costs.get("round_trip_cost_rate"))
            if fee_rate is None:
                fee_rate = self._signal_round_trip_cost_rate()
            fee_rate = max(0.0, fee_rate)
            spread_buffer = self._num(execution_costs.get("spread_buffer"), 0.0) or 0.0
            slippage_buffer = self._num(execution_costs.get("slippage_buffer"), 0.0) or 0.0
            fee_cost = abs(entry) * fee_rate if entry is not None else 0.0
            spread_slippage_cost = max(0.0, spread_buffer) + max(0.0, slippage_buffer)
            fee_rr = fee_cost / risk_distance if entry is not None and risk_distance > 0 else 0.0
            spread_slippage_rr = spread_slippage_cost / risk_distance if risk_distance > 0 else 0.0
            execution_cost_rr = fee_rr + spread_slippage_rr
        return fee_rr, spread_slippage_rr, execution_cost_rr

    @staticmethod
    def _set_terminal_signal_status(outcome):
        """Apply the recorded exit classification and report whether it is terminal."""
        realized = outcome["realized_r"]
        if outcome.get("exit_reason") == "MANUAL_CLOSE":
            outcome["status"] = "MANUAL_CLOSE"
            outcome["final_result"] = "WIN" if realized > 0 else "LOSS" if realized < 0 else "BREAKEVEN"
        elif outcome.get("hit_sl") and not outcome.get("tps_hit"):
            outcome["status"] = "SL"
            outcome["final_result"] = "LOSS"
        elif outcome.get("hit_sl") and outcome.get("tps_hit"):
            # TP sonrası SL: '%WIN' değil, gerçekleşen kısmi R işaretlenir.
            outcome["status"] = "SL"
            outcome["final_result"] = "PARTIAL"
        elif outcome.get("tps_hit"):
            # TP status is the highest numbered target actually reached, not
            # the count of targets. TP1+TP3 with no TP2 must still report TP3.
            highest_hit = max(int(level) for level in outcome.get("tps_hit") if int(level) in (1, 2, 3, 4))
            outcome["status"] = f"TP{highest_hit}"
            # A target can be touched while fees still make the whole trade net-negative.
            outcome["final_result"] = "WIN" if realized > 0 else "LOSS"
        else:
            outcome["status"] = "PENDING"
            outcome["final_result"] = None
            return False
        return True

    def expire_stale_signal_outcomes(self, now_ms=None, candles=None):
        """Expiry süresi geçm PENDING sinyalleri EXPIRED yapar."""
        now_ms = int(now_ms or time.time() * 1000)
        expiry_hours = self._signal_outcome_expiry_hours()
        expired = []
        for outcome in self._signal_outcomes:
            if outcome.get("status") != "PENDING":
                continue
            opened_at = int(outcome.get("opened_at") or 0)
            age = now_ms - opened_at
            if expiry_hours > 0 and age > expiry_hours * 3600 * 1000:
                outcome["status"] = "EXPIRED"
                outcome["resolved_at"] = now_ms
                outcome["final_result"] = "EXPIRED"
                self._persist_signal_outcome(outcome)
                expired.append(outcome)
        return expired

    def resolve_signal_outcomes(self, candles_by_symbol):
        """Tüm açık sinyal sonuçlarını ilerletir; kapananları döner."""
        resolved = []
        opened = list(self.open_signal_outcomes())
        for outcome in opened:
            symbol = outcome.get("symbol")
            candles = (candles_by_symbol or {}).get(symbol) or []
            updated = self.resolve_signal_outcome(outcome, candles)
            if updated is not None and updated.get("status") != "PENDING":
                resolved.append(updated)
        return resolved

    # ------------------------------------------------------------------
    # Manuel işlemler (MANUAL TRADE)
    # ------------------------------------------------------------------

    def open_manual_trade(self, *, signal_id, actual_entry=None, actual_stop=None, actual_tp=None,
                          position_size=None, opened_at=None, exit=None,
                          actual_entry_fee_quote=None):
        """Kullanıcının gerçek işlemini bir sinyale bağlar.

        actual_entry_fee_quote, varsa giriş komisyonunun settlement/quote para
        birimindeki gerçek tutarıdır. Gerçek maliyetlerle net R hesaplamak için
        pozisyon miktarı da kaydedilmelidir.
        """
        entry_fee = self._num(actual_entry_fee_quote) if actual_entry_fee_quote is not None else None
        if actual_entry_fee_quote is not None and (
            entry_fee is None or not math.isfinite(entry_fee) or entry_fee < 0
        ):
            return None, "invalid_actual_execution_cost"
        outcome = self.find_signal_outcome(signal_id) if signal_id else None
        if outcome is None:
            return None, "signal_not_found"
        for manual in self._manual_trades:
            if manual.get("signal_id") == signal_id:
                return manual, "already_open"

        now = int(opened_at or time.time() * 1000)
        manual = {
            "id": self._uuid("manual"),
            "signal_id": signal_id,
            "symbol": outcome.get("symbol"),
            "side": outcome.get("direction"),
            "status": "OPEN",
            "opened_at": now,
            "closed_at": None,
            "entry": self._norm_price(actual_entry) or self._num(outcome.get("entry")),
            "stop_loss": self._norm_price(actual_stop) or self._num(outcome.get("stop_loss")),
            "tp1": self._norm_price(actual_tp or outcome.get("tp1")),
            "tp2": self._norm_price(outcome.get("tp2")),
            "tp3": self._norm_price(outcome.get("tp3")),
            "position_size": position_size,
            "actual_entry_fee_quote": entry_fee,
            "actual_exit_fee_quote": None,
            "actual_spread_cost_quote": None,
            "actual_slippage_cost_quote": None,
            "execution_cost_quote": None,
            "execution_cost_rr": None,
            "gross_pnl_rr": None,
            "pnl_rr_basis": None,
            "result": None,
            "pnl_rr": None,
            "pnl": None,
            "manual_exit_reason": None,
            "actual_exit": None,
            "setup_fingerprint": outcome.get("setup_fingerprint"),
            "regime": outcome.get("regime") or outcome.get("market_phase"),
            "grade": outcome.get("grade"),
            "confidence": outcome.get("confidence"),
            "timeframe": outcome.get("timeframe", "15m"),
            "original_entry": self._norm_price(outcome.get("entry")),
            "original_stop_loss": self._norm_price(outcome.get("stop_loss")),
            "original_tp1": self._norm_price(outcome.get("tp1")),
            "original_tp2": self._norm_price(outcome.get("tp2")),
            "original_tp3": self._norm_price(outcome.get("tp3")),
            "original_setup_fingerprint": outcome.get("setup_fingerprint"),
            "original_signal_snapshot": {
                "signal_id": outcome.get("signal_id"),
                "symbol": outcome.get("symbol"),
                "direction": outcome.get("direction"),
                "timeframe": outcome.get("timeframe"),
                "entry": outcome.get("entry"),
                "stop_loss": outcome.get("stop_loss"),
                "tp1": outcome.get("tp1"),
                "tp2": outcome.get("tp2"),
                "tp3": outcome.get("tp3"),
                "rr": outcome.get("rr"),
                "grade": outcome.get("grade"),
                "confidence": outcome.get("confidence"),
                "market_phase": outcome.get("market_phase"),
                "setup_fingerprint": outcome.get("setup_fingerprint"),
                "payload": copy.deepcopy(outcome.get("payload") or {}),
            },
        }
        self._manual_trades.append(manual)
        self._persist_manual_trade(manual)
        return manual, "opened"

    def mark_manual_not_traded(self, *, signal_id, closed_at=None, reason=None):
        """Sinyal için kullanıcı girmeme kararını kalıcı yazar.

        NOT_TRADED kaydı learning'e LOSS olarak beslenmez.
        """
        outcome = self.find_signal_outcome(signal_id) if signal_id else None
        if outcome is None:
            return None, "signal_not_found"

        existing = self.find_manual_trade(signal_id=signal_id)
        if existing is not None:
            return existing, "already_open"

        now = int(closed_at or time.time() * 1000)
        manual = {
            "id": self._uuid("manual"),
            "signal_id": signal_id,
            "symbol": outcome.get("symbol"),
            "side": outcome.get("direction"),
            "status": "NOT_TRADED",
            "opened_at": now,
            "closed_at": now,
            "entry": None,
            "stop_loss": None,
            "tp1": None,
            "tp2": None,
            "tp3": None,
            "position_size": None,
            "result": "NOT_TRADED",
            "pnl_rr": None,
            "pnl": None,
            "manual_exit_reason": reason or "USER_SKIPPED",
            "actual_exit": None,
            "setup_fingerprint": outcome.get("setup_fingerprint"),
            "regime": outcome.get("regime") or outcome.get("market_phase"),
            "grade": outcome.get("grade"),
            "confidence": outcome.get("confidence"),
            "timeframe": outcome.get("timeframe", "15m"),
            "original_entry": self._norm_price(outcome.get("entry")),
            "original_stop_loss": self._norm_price(outcome.get("stop_loss")),
            "original_tp1": self._norm_price(outcome.get("tp1")),
            "original_tp2": self._norm_price(outcome.get("tp2")),
            "original_tp3": self._norm_price(outcome.get("tp3")),
            "original_setup_fingerprint": outcome.get("setup_fingerprint"),
            "original_signal_snapshot": {
                "signal_id": outcome.get("signal_id"),
                "symbol": outcome.get("symbol"),
                "direction": outcome.get("direction"),
                "timeframe": outcome.get("timeframe"),
                "entry": outcome.get("entry"),
                "stop_loss": outcome.get("stop_loss"),
                "tp1": outcome.get("tp1"),
                "tp2": outcome.get("tp2"),
                "tp3": outcome.get("tp3"),
                "rr": outcome.get("rr"),
                "grade": outcome.get("grade"),
                "confidence": outcome.get("confidence"),
                "market_phase": outcome.get("market_phase"),
                "setup_fingerprint": outcome.get("setup_fingerprint"),
                "payload": copy.deepcopy(outcome.get("payload") or {}),
            },
        }
        self._manual_trades.append(manual)
        self._persist_manual_trade(manual)
        return manual, "not_traded"

    def close_manual_trade(self, manual_id=None, signal_id=None, *, actual_exit=None, result=None,
                           pnl=None, closed_at=None, manual_exit_reason=None,
                           actual_exit_fee_quote=None, actual_spread_cost_quote=None,
                           actual_slippage_cost_quote=None):
        """Kullanıcının gerçek işlemini kapatır.

        Fee/spread/slippage alanları settlement/quote para birimindeki gerçek
        tutarlardır. Net R, gerçek çıkış fiyatı ve pozisyon miktarı olmadan
        hesaplanmaz; eksik veride kapanış reddedilir.

        result: WIN | LOSS | BREAKEVEN | EARLY_EXIT | MANUAL_CLOSE | CANCELLED.
        """
        manual = None
        for candidate in self._manual_trades:
            if manual_id and candidate.get("id") == manual_id:
                manual = candidate
                break
            if signal_id and candidate.get("signal_id") == signal_id:
                manual = candidate
                break
        if manual is None:
            return None, "manual_not_found"
        if manual.get("status") == "CLOSED":
            return manual, "already_closed"
        if manual.get("status") != "OPEN":
            return manual, "not_open"

        closed_at = int(closed_at or time.time() * 1000)
        entry = self._num(manual.get("entry"))
        stop_loss = self._num(manual.get("stop_loss"))
        exit_price = self._num(actual_exit)
        if exit_price is None:
            exit_price = self._num(manual.get("actual_exit"))

        side = manual.get("side", "LONG")
        if result is None and exit_price is not None:
            if exit_price == entry:
                result = "BREAKEVEN"
            elif side == "LONG":
                result = "WIN" if exit_price > entry else "LOSS"
            else:
                result = "WIN" if exit_price < entry else "LOSS"
        result = (result or "MANUAL_CLOSE").upper()
        allowed = ("WIN", "LOSS", "BREAKEVEN", "EARLY_EXIT", "MANUAL_CLOSE", "CANCELLED")
        if result not in allowed:
            result = "MANUAL_CLOSE"

        gross_pnl_rr = 0.0
        risk_distance = abs(entry - stop_loss) if entry is not None and stop_loss is not None else 0.0
        if risk_distance > 0 and exit_price is not None:
            if side == "LONG":
                gross_pnl_rr = (exit_price - entry) / risk_distance
            else:
                gross_pnl_rr = (entry - exit_price) / risk_distance
            if result == "LOSS":
                gross_pnl_rr = -abs(gross_pnl_rr)
            elif result == "BREAKEVEN":
                gross_pnl_rr = 0.0
        gross_pnl_rr = round(gross_pnl_rr, 4)

        cost_inputs = {
            "actual_entry_fee_quote": manual.get("actual_entry_fee_quote"),
            "actual_exit_fee_quote": actual_exit_fee_quote,
            "actual_spread_cost_quote": actual_spread_cost_quote,
            "actual_slippage_cost_quote": actual_slippage_cost_quote,
        }
        actual_costs_provided = any(value is not None for value in cost_inputs.values())
        if actual_costs_provided and (
            exit_price is None or not math.isfinite(exit_price)
        ):
            return None, "actual_costs_require_actual_exit_price"
        normalized_costs = {}
        for name, value in cost_inputs.items():
            normalized = self._num(value, 0.0) if value is not None else 0.0
            if normalized is None or not math.isfinite(normalized) or normalized < 0:
                return None, "invalid_actual_execution_cost"
            normalized_costs[name] = normalized

        execution_cost_quote = sum(normalized_costs.values())
        execution_cost_rr = 0.0
        pnl_rr = gross_pnl_rr
        if actual_costs_provided:
            quantity = self._num(manual.get("position_size"))
            if quantity is None or not math.isfinite(quantity) or quantity <= 0 or risk_distance <= 0:
                return None, "actual_costs_require_position_size_and_valid_risk"
            risk_quote = risk_distance * quantity
            if not math.isfinite(risk_quote) or risk_quote <= 0:
                return None, "actual_costs_require_position_size_and_valid_risk"
            execution_cost_rr = execution_cost_quote / risk_quote
            pnl_rr = round(gross_pnl_rr - execution_cost_rr, 4)

        manual["status"] = "CLOSED"
        manual["closed_at"] = closed_at
        manual["actual_exit"] = exit_price
        manual["result"] = result
        manual["net_result"] = (
            "WIN" if pnl_rr > 0 else "LOSS" if pnl_rr < 0 else "BREAKEVEN"
        ) if actual_costs_provided else None
        manual["gross_pnl_rr"] = gross_pnl_rr
        manual["execution_cost_quote"] = round(execution_cost_quote, 8) if actual_costs_provided else None
        manual["execution_cost_rr"] = round(execution_cost_rr, 6) if actual_costs_provided else None
        manual["actual_exit_fee_quote"] = normalized_costs["actual_exit_fee_quote"] if actual_costs_provided else None
        manual["actual_spread_cost_quote"] = normalized_costs["actual_spread_cost_quote"] if actual_costs_provided else None
        manual["actual_slippage_cost_quote"] = normalized_costs["actual_slippage_cost_quote"] if actual_costs_provided else None
        manual["pnl_rr_basis"] = "net_actual_costs" if actual_costs_provided else "gross_price_only"
        manual["pnl_rr"] = pnl_rr
        manual["pnl"] = pnl
        manual["manual_exit_reason"] = manual_exit_reason
        self._persist_manual_trade(manual)
        return manual, "closed"

    def open_manual_trades(self, symbol=None):
        out = []
        for manual in self._manual_trades:
            if manual.get("status") != "OPEN":
                continue
            if symbol and manual.get("symbol") != symbol:
                continue
            out.append(manual)
        return out

    def not_traded_manual_trades(self, symbol=None):
        out = []
        for manual in self._manual_trades:
            if manual.get("status") != "NOT_TRADED":
                continue
            if symbol and manual.get("symbol") != symbol:
                continue
            out.append(manual)
        return out

    def closed_manual_trades(self, symbol=None):
        out = []
        for manual in self._manual_trades:
            if manual.get("status") != "CLOSED":
                continue
            if symbol and manual.get("symbol") != symbol:
                continue
            out.append(manual)
        return out

    # ------------------------------------------------------------------
    # Ayrı performans istatistikleri
    # ------------------------------------------------------------------

    def signal_performance(self):
        """SIGNAL PERFORMANCE: teorik sinyal sonuçları (tps / sl / expired)."""
        resolved = [o for o in self._signal_outcomes if o.get("status") != "PENDING"]
        if not resolved:
            return self._empty_signal_performance()
        terminal = [o for o in resolved if o.get("final_result") in ("WIN", "LOSS", "PARTIAL")]
        wins = [o for o in terminal if o.get("final_result") == "WIN"]
        losses = [o for o in terminal if o.get("final_result") == "LOSS"]
        partials = [o for o in terminal if o.get("final_result") == "PARTIAL"]
        r_values = [self._num(o.get("realized_r"), 0.0) for o in terminal]
        positive_r = sum(max(0.0, value) for value in r_values)
        negative_r = sum(min(0.0, value) for value in r_values)
        net_r = sum(r_values)
        winrate = (len(wins) / len(terminal) * 100) if terminal else 0.0
        return {
            "total": len(resolved),
            "pending": len([o for o in resolved if o.get("status") == "PENDING"]),
            "closed": len(terminal),
            "wins": len(wins),
            "losses": len(losses),
            "partials": len(partials),
            "expired": len([o for o in resolved if o.get("status") == "EXPIRED"]),
            "cancelled": len([o for o in resolved if o.get("status") == "CANCELLED"]),
            "winrate": round(winrate, 2),
            "expectancy": round(sum(r_values) / len(r_values), 4) if r_values else 0.0,
            "profit_factor": self._profit_factor(r_values),
            "average_r": round(sum(r_values) / len(r_values), 4) if r_values else 0.0,
            "positive_r": round(positive_r, 4),
            "negative_r": round(negative_r, 4),
            "net_r": round(net_r, 4),
            "long": len([o for o in terminal if o.get("direction") == "LONG"]),
            "short": len([o for o in terminal if o.get("direction") == "SHORT"]),
            "tp1": len([o for o in terminal if o.get("hit_tp1")]),
            "tp2": len([o for o in terminal if o.get("hit_tp2")]),
            "tp3": len([o for o in terminal if o.get("hit_tp3")]),
            "sl": len([o for o in terminal if o.get("hit_sl")]),
        }

    def manual_trade_performance(self):
        """MANUAL TRADE PERFORMANCE (kullanıcının gerçek işlemleri)."""
        closed = self.closed_manual_trades()
        not_traded_count = len(self.not_traded_manual_trades())
        open_count = len(self.open_manual_trades())
        if not closed:
            payload = self._empty_manual_performance()
            payload["not_traded"] = not_traded_count
            payload["open"] = open_count
            return payload
        wins = [m for m in closed if (m.get("net_result") or m.get("result")) == "WIN"]
        losses = [m for m in closed if (m.get("net_result") or m.get("result")) == "LOSS"]
        breakeven = [m for m in closed if (m.get("net_result") or m.get("result")) == "BREAKEVEN"]
        early_exit = [m for m in closed if (m.get("net_result") or m.get("result")) == "EARLY_EXIT"]
        r_values = [self._num(m.get("pnl_rr"), 0.0) for m in closed]
        positive_r = sum(max(0.0, value) for value in r_values)
        negative_r = sum(min(0.0, value) for value in r_values)
        net_r = sum(r_values)
        actual_cost_trades = [m for m in closed if m.get("pnl_rr_basis") == "net_actual_costs"]
        price_only_trades = [m for m in closed if m.get("pnl_rr_basis") != "net_actual_costs"]
        actual_cost_r = [self._num(m.get("pnl_rr"), 0.0) for m in actual_cost_trades]
        price_only_r = [self._num(m.get("pnl_rr"), 0.0) for m in price_only_trades]
        return {
            "total": len(closed),
            "wins": len(wins),
            "losses": len(losses),
            "breakeven": len(breakeven),
            "early_exit": len(early_exit),
            "cancelled": len([m for m in closed if (m.get("net_result") or m.get("result")) == "CANCELLED"]),
            "open": open_count,
            "not_traded": not_traded_count,
            "winrate": round(len(wins) / len(closed) * 100, 2) if closed else 0.0,
            "expectancy": round(sum(r_values) / len(r_values), 4) if r_values else 0.0,
            "profit_factor": self._profit_factor(r_values),
            "average_r": round(sum(r_values) / len(r_values), 4) if r_values else 0.0,
            "positive_r": round(positive_r, 4),
            "negative_r": round(negative_r, 4),
            "net_r": round(net_r, 4),
            "actual_cost_accounting": {
                "net_actual_costs_count": len(actual_cost_trades),
                "gross_price_only_count": len(price_only_trades),
                "actual_cost_quote_total": round(sum(self._num(m.get("execution_cost_quote"), 0.0) for m in actual_cost_trades), 8),
                "net_actual_costs_expectancy": round(sum(actual_cost_r) / len(actual_cost_r), 4) if actual_cost_r else None,
                "net_actual_costs_profit_factor": self._profit_factor(actual_cost_r) if actual_cost_r else None,
                "gross_price_only_expectancy": round(sum(price_only_r) / len(price_only_r), 4) if price_only_r else None,
                "gross_price_only_profit_factor": self._profit_factor(price_only_r) if price_only_r else None,
            },
            "performance_basis": "mixed" if actual_cost_trades and price_only_trades else (
                "net_actual_costs" if actual_cost_trades else "gross_price_only"
            ),
        }

    # ------------------------------------------------------------------
    # Learning verisi (future-data guard: yalnızca kapanan + as-of)
    # ------------------------------------------------------------------

    def learning_records(self, *, as_of_ms=None, source="manual", symbol=None):
        """LearningEngine için geçmiş kayıtları döndürür.

        as_of_ms verilirse yalnızca bu andan ÖNCE kapanan kayıtlar gelir
        (future-data / look-ahead koruması). source="manual" manuel işlemleri,
        "tracked" gerçek (scanner ile açılıp SL/TP ile kapanan) işlemleri,
        "signal" teorik sinyal sonuçlarını döndürür.
        """
        as_of_ms = int(as_of_ms) if as_of_ms else None
        if source == "manual":
            records = []
            for manual in self._manual_trades:
                if manual.get("status") != "CLOSED":
                    continue
                if str(manual.get("result") or "").upper() == "NOT_TRADED":
                    continue
                closed_at = int(manual.get("closed_at") or 0)
                if as_of_ms is not None and closed_at > as_of_ms:
                    continue
                if symbol and manual.get("symbol") != symbol:
                    continue
                records.append(self._manual_to_learning_record(manual))
            return records
        if source == "tracked":
            records = []
            for trade in self._trades:
                if trade.get("status") != "CLOSED":
                    continue
                closed_at = int(trade.get("closed_at") or 0)
                if as_of_ms is not None and closed_at > as_of_ms:
                    continue
                if symbol and trade.get("symbol") != symbol:
                    continue
                records.append(self._tracked_to_learning_record(trade))
            return records
        records = []
        for outcome in self._signal_outcomes:
            # Yalnızca gerçek TP/SL ile sonuçlanmış sinyaller öğrenmeye girer.
            # Süresi dolan (EXPIRED) veya hâlâ açık kayıtlar kazanma/kaybetme
            # etiketi taşımadığından performansı çarpıtmamalıdır.
            if outcome.get("status") not in {"TP1", "TP2", "TP3", "SL"}:
                continue
            closed_at = int(outcome.get("resolved_at") or outcome.get("opened_at") or 0)
            if as_of_ms is not None and closed_at > as_of_ms:
                continue
            if symbol and outcome.get("symbol") != symbol:
                continue
            records.append(self._signal_to_learning_record(outcome))
        return records

    @staticmethod
    def _classify_trade_cause(reason, realized_r, payload=None):
        """Stable outcome taxonomy for post-trade analysis; never changes trade result."""
        text = str(reason or "").strip().upper()
        payload = payload if isinstance(payload, dict) else {}
        try:
            r_value = float(realized_r or 0.0)
        except (TypeError, ValueError, OverflowError):
            r_value = 0.0
        if "TRAIL" in text:
            return "TRAILING_STOP"
        if "STOP" in text or text in {"SL", "LOSS"}:
            if r_value > 0 or payload.get("tp_hits") or payload.get("reached_levels"):
                return "PARTIAL_PROFIT_GIVEBACK"
            return "STOP_OUT"
        if "TP" in text or "TARGET" in text:
            return "TARGET_EXIT" if r_value > 0 else "TARGET_EXIT_NET_LOSS"
        if "TIME" in text or "EXPIRE" in text:
            return "TIME_EXIT"
        if r_value > 0:
            return "PROFIT_OTHER"
        if r_value < 0:
            return "LOSS_OTHER"
        return "UNKNOWN"

    def _manual_to_learning_record(self, manual):
        r_value = self._num(manual.get("pnl_rr"), 0.0)
        result = str(manual.get("net_result") or manual.get("result") or "").upper()
        if result == "WIN":
            wins = True
        elif result == "EARLY_EXIT":
            wins = r_value > 0
        else:
            wins = False
        features = manual.get("features") or []
        if not features and manual.get("setup_fingerprint"):
            features = list(parse_fingerprint(manual.get("setup_fingerprint")))
        return {
            "source": "manual",
            "direction": manual.get("side", "NONE"),
            "symbol": manual.get("symbol"),
            "closed_at": int(manual.get("closed_at") or manual.get("opened_at") or 0),
            "opened_at": int(manual.get("opened_at") or 0),
            "result": result,
            "reported_result": manual.get("result"),
            "win": wins,
            "r": r_value,
            "timeframe": self._manual_timeframe(manual),
            "setup_fingerprint": manual.get("setup_fingerprint"),
            "features": features,
            "regime": manual.get("regime"),
            "grade": manual.get("grade"),
            "confidence": manual.get("confidence"),
            "cause_code": self._classify_trade_cause(manual.get("manual_exit_reason") or manual.get("close_reason") or manual.get("exit_reason"), r_value, manual.get("payload")),
            "pnl_rr_basis": manual.get("pnl_rr_basis") or "gross_price_only",
            "execution_cost_rr": manual.get("execution_cost_rr"),
            "execution_cost_quote": manual.get("execution_cost_quote"),
        }

    def find_manual_trade(self, *, signal_id=None, manual_id=None):
        for manual in self._manual_trades:
            if signal_id and manual.get("signal_id") == signal_id:
                return manual
            if manual_id and manual.get("id") == manual_id:
                return manual
        return None

    def manual_trades(self, *, status=None, symbol=None, limit=None):
        items = []
        for manual in self._manual_trades:
            if status and manual.get("status") != status:
                continue
            if symbol and manual.get("symbol") != symbol:
                continue
            items.append(manual)
        items.sort(key=lambda item: int(item.get("opened_at") or 0), reverse=True)
        if limit is not None:
            return items[:int(limit)]
        return items

    def signal_outcomes(self, *, status=None, symbol=None, limit=None):
        items = []
        for outcome in self._signal_outcomes:
            if status and outcome.get("status") != status:
                continue
            if symbol and outcome.get("symbol") != symbol:
                continue
            items.append(outcome)
        items.sort(key=lambda item: int(item.get("opened_at") or 0), reverse=True)
        if limit is not None:
            return items[:int(limit)]
        return items

    def _tracked_to_learning_record(self, trade):
        """Gerçek (scanner ile açılıp kapanan) işlemi öğrenme kaydına çevirir.

        Kayıtlı analiz anlık görüntüsünden kanonik feature kümesi çıkarılır
        (setup_quality.setup_fingerprint ya da module_scores fallback), böylece
        geçmiş kapanan işlemler yeni setup'ların aynı modüllerine bağlanır.
        """
        analysis = trade.get("analysis") or {}
        if not isinstance(analysis, dict):
            analysis = {}
        inner = analysis.get("analysis") if isinstance(analysis.get("analysis"), dict) else analysis
        setup_quality = inner.get("setup_quality") or {}
        signal = inner.get("signal") or {}
        features = self._setup_quality_features(setup_quality)
        r_value = self._num(trade.get("pnl_rr"), 0.0)
        result = trade.get("result") or ("WIN" if r_value > 0 else "LOSS")
        stored_phase = str(trade.get("market_phase") or "")
        if not stored_phase or stored_phase.upper() in ("UNKNOWN", "NONE"):
            stored_phase = str((inner.get("market_phase") or {}).get("phase") or "UNKNOWN")
        regime = stored_phase or "UNKNOWN"
        return {
            "source": "tracked",
            "direction": trade.get("side") or "UNKNOWN",
            "symbol": trade.get("symbol"),
            "closed_at": int(trade.get("closed_at") or trade.get("opened_at") or 0),
            "opened_at": int(trade.get("opened_at") or 0),
            "result": result,
            "win": bool(r_value > 0) or result in ("WIN",),
            "r": r_value,
            "timeframe": "15m",
            "setup_fingerprint": setup_quality.get("setup_fingerprint")
            or build_fingerprint(features),
            "features": features,
            "regime": regime,
            "grade": signal.get("grade") or setup_quality.get("grade"),
            "confidence": self._num(signal.get("confidence") or trade.get("confidence"), 0),
            "cause_code": self._classify_trade_cause(trade.get("close_reason"), r_value, trade.get("closed_payload")),
        }

    def _setup_quality_features(self, setup_quality):
        if not isinstance(setup_quality, dict):
            return []
        fingerprint = setup_quality.get("setup_fingerprint")
        if isinstance(fingerprint, str) and fingerprint:
            return list(parse_fingerprint(fingerprint))
        module_scores = setup_quality.get("module_scores") or {}
        return list(
            normalize_features(
                name
                for name, item in module_scores.items()
                if isinstance(item, dict) and item.get("score", 0) >= 50
            )
        )

    def _signal_to_learning_record(self, outcome):
        r_value = self._num(outcome.get("realized_r"), 0.0)
        final_result = str(outcome.get("final_result") or "").upper()
        # TP ardından SL ile kapanan kısmi işlemler, gerçekleşen R pozitifse
        # öğrenme istatistiğinde zarar sayılmamalı. Sonuç etiketi PARTIAL olarak
        # korunur; ikili win/loss metriği net pozitif getiriyi esas alır.
        win = r_value > 0
        payload = outcome.get("payload") or {}
        if not isinstance(payload, dict):
            payload = {}
        features = payload.get("setup_features") or []
        return {
            "source": "signal",
            "direction": outcome.get("direction"),
            "symbol": outcome.get("symbol"),
            "closed_at": int(outcome.get("resolved_at") or outcome.get("opened_at") or 0),
            "opened_at": int(outcome.get("opened_at") or 0),
            "result": outcome.get("final_result"),
            "win": win,
            "r": r_value,
            "timeframe": outcome.get("timeframe"),
            "setup_fingerprint": outcome.get("setup_fingerprint"),
            "features": features,
            "regime": outcome.get("regime") or outcome.get("market_phase"),
            "grade": outcome.get("grade"),
            "confidence": outcome.get("confidence"),
            "cause_code": self._classify_trade_cause(outcome.get("exit_reason") or outcome.get("final_result"), r_value, payload),
        }

    def _manual_timeframe(self, manual):
        direct = manual.get("timeframe")
        if direct:
            return str(direct)
        payload = (manual.get("payload") or {}) if isinstance(manual.get("payload"), dict) else {}
        return payload.get("timeframe") or "15m"

    def _candles_for_symbol(self, candles, symbol):
        if isinstance(candles, dict):
            return candles.get(symbol) or candles.get("15m") or []
        if not candles:
            return []
        return candles

    def _norm_partial_weights(self, outcome):
        """Normalize partial-close weights over TP levels present in this signal."""
        from target_ladder import FOUR_WEIGHTS
        count = 4 if outcome.get("tp4") is not None else 3
        raw = outcome.get("partial_weights")
        if not raw:
            payload = outcome.get("payload") or {}
            costs = payload.get("execution_costs") if isinstance(payload, dict) else None
            if isinstance(costs, dict) and costs.get("model") == "per_fill_maker_taker_with_market_friction":
                raw = costs.get("partial_exit_weights")
        raw = raw or (FOUR_WEIGHTS if count == 4 else None)
        if isinstance(raw, dict):
            supplied = [raw.get(f"tp{i}", 1.0) for i in range(1, count + 1)]
        elif isinstance(raw, (list, tuple)):
            supplied = list(raw)
        else:
            supplied = self._signal_partial_weights()

        values = []
        for index in range(count):
            value = supplied[index] if index < len(supplied) else 1.0
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                number = 0.0
            values.append(number if math.isfinite(number) and number > 0 else 0.0)

        active_levels = [
            i for i in range(1, count + 1)
            if self._num(outcome.get(f"tp{i}")) is not None
        ]
        if not active_levels:
            active_levels = list(range(1, count + 1))

        total = sum(values[i - 1] for i in active_levels)
        if total <= 0:
            for i in active_levels:
                values[i - 1] = 1.0
            total = float(len(active_levels))

        active = set(active_levels)
        return [
            values[i - 1] / total if i in active else 0.0
            for i in range(1, count + 1)
        ]

    def _weight_for(self, weights, level_no):
        index = level_no - 1
        if 0 <= index < len(weights):
            return float(weights[index])
        return 1.0

    def _signal_partial_weights(self):
        from config import Config

        raw = getattr(Config, "SIGNAL_OUTCOME_PARTIAL_WEIGHTS", "0.5,0.3,0.2")
        if isinstance(raw, dict):
            supplied = [raw.get(f"tp{i}", 1.0) for i in range(1, 4)]
        elif isinstance(raw, str):
            supplied = raw.split(",")
        elif isinstance(raw, (list, tuple)):
            supplied = list(raw)
        else:
            supplied = []

        weights = []
        for index in range(3):
            value = supplied[index] if index < len(supplied) else 1.0
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                number = 0.0
            weights.append(number if math.isfinite(number) and number > 0 else 0.0)

        if sum(weights) <= 0:
            return [1.0, 1.0, 1.0]
        return weights

    def _signal_outcome_expiry_hours(self):
        try:
            from config import Config
            return float(getattr(Config, "SIGNAL_OUTCOME_EXPIRY_HOURS", 72))
        except Exception:
            return 72.0

    def _profit_factor(self, r_values):
        wins_total = sum(v for v in r_values if v > 0)
        losses_total = abs(sum(v for v in r_values if v < 0))
        if losses_total > 0:
            return round(wins_total / losses_total, 4)
        return round(wins_total, 4) if wins_total else 0.0

    def _norm_price(self, value):
        price = self._num(value)
        return price

    def _num(self, value, default=None):
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    def _empty_signal_performance(self):
        return {
            "total": 0, "pending": 0, "closed": 0, "wins": 0, "losses": 0, "partials": 0,
            "expired": 0, "cancelled": 0, "winrate": 0, "expectancy": 0, "profit_factor": 0,
            "average_r": 0, "positive_r": 0, "negative_r": 0, "net_r": 0,
            "long": 0, "short": 0, "tp1": 0, "tp2": 0, "tp3": 0, "sl": 0,
        }

    def _empty_manual_performance(self):
        return {
            "total": 0,
            "wins": 0,
            "losses": 0,
            "breakeven": 0,
            "early_exit": 0,
            "cancelled": 0,
            "open": 0,
            "not_traded": 0,
            "winrate": 0, "expectancy": 0, "profit_factor": 0, "average_r": 0,
            "positive_r": 0, "negative_r": 0, "net_r": 0,
            "actual_cost_accounting": {
                "net_actual_costs_count": 0,
                "gross_price_only_count": 0,
                "actual_cost_quote_total": 0,
                "net_actual_costs_expectancy": None,
                "net_actual_costs_profit_factor": None,
                "gross_price_only_expectancy": None,
                "gross_price_only_profit_factor": None,
            },
            "performance_basis": "none",
        }

    # ------------------------------------------------------------------
    # Signal ID + teorik sinyal sonucu (SIGNAL OUTCOME)
    # ------------------------------------------------------------------

    def generate_signal_id(self, opened_at=None):
        """ATL-YYYYMMDD-SSSSSSS formatında benzersiz sinyal ID üretir.

        Aynı günde üretilen ID'lerin collision yapmaması için mevcut
        signal_outcomes + manual_trades içindeki kullanılmış ID'lerden
        devam sırası seçer (yalnızca bellekte tutulan kayıtlar üzerinden).
        """
        import datetime
        opened_at = int(opened_at or time.time() * 1000)
        day = datetime.datetime.fromtimestamp(opened_at / 1000, tz=datetime.timezone.utc).strftime("%Y%m%d")
        prefix = f"ATL-{day}-"
        used = set()
        for outcome in self._signal_outcomes:
            prefix_str = str(outcome.get("signal_id") or "")
            if prefix_str.startswith(prefix):
                try:
                    used.add(int(prefix_str[len(prefix):]))
                except ValueError:
                    continue
        for manual in self._manual_trades:
            sid = str(manual.get("signal_id") or "")
            if sid.startswith(prefix):
                try:
                    used.add(int(sid[len(prefix):]))
                except ValueError:
                    continue
        counter = max(used, default=0) + 1
        return f"{prefix}{counter:06d}"

    def register_signal_outcome(self, *, symbol, direction, timeframe="15m", entry, stop_loss, tp1=None, tp2=None, tp3=None,
                                rr=None, confidence=None, grade=None, market_phase=None, setup_fingerprint=None,
                                opened_at=None, signal_id=None, payload=None, tp4=None):
        """Yeni sinyal için teorik sonuç takip kaydı oluşturur (PENDING).

        Aynı signal_id zaten kayıtlıysa tekrar eklemez (duplicate koruması).
        """
        expectations = {
            "LONG": (lambda: entry > stop_loss),
            "SHORT": (lambda: entry < stop_loss),
        }
        direction_norm = str(direction or "").upper()
        if direction_norm not in ("LONG", "SHORT"):
            raise ValueError("register_signal_outcome: direction LONG/SHORT olmalı")
        if entry is None or stop_loss is None:
            raise ValueError("register_signal_outcome: entry ve stop_loss zorunlu")

        opened_at = int(opened_at or time.time() * 1000)
        signal_id = signal_id or self.generate_signal_id(opened_at=opened_at)
        if self.find_signal_outcome(signal_id) is not None:
            return self.find_signal_outcome(signal_id)

        tp1 = self._norm_price(tp1)
        tp2 = self._norm_price(tp2)
        tp3 = self._norm_price(tp3)

        payload = copy.deepcopy(payload or {})
        execution_costs = payload.get("execution_costs") if isinstance(payload, dict) else {}
        # Callers without execution metadata retain the legacy assumed-entry
        # behavior; live scanner records always provide MARKET or LIMIT.
        entry_type = str((execution_costs or {}).get("entry_type") or "MARKET").upper()
        market_reference = entry_type == "MARKET"

        outcome = {
            "signal_id": signal_id,
            "symbol": symbol,
            "direction": direction_norm,
            "timeframe": timeframe or "15m",
            "status": "PENDING",
            "opened_at": opened_at,
            "resolved_at": None,
            # MARKET is a theoretical signal reference, not a confirmed exchange fill.
            # LIMIT remains pending until a closed candle trades through its entry.
            "entry_reached": market_reference,
            "entry_reached_at": opened_at if market_reference else None,
            "entry_tracking_source": "market_reference" if market_reference else None,
            "entry": self._norm_price(entry),
            "stop_loss": self._norm_price(stop_loss),
            "tp1": tp1,
            "tp2": tp2,
            "tp3": tp3,
            "rr": rr,
            "confidence": confidence,
            "grade": grade,
            "market_phase": market_phase,
            "setup_fingerprint": setup_fingerprint,
            "expiry_hours": self._signal_outcome_expiry_hours(),
            "partial_weights": self._signal_partial_weights(),
            "realized_r": 0.0,
            "max_favorable_excursion": 0.0,
            "max_adverse_excursion": 0.0,
            "hit_tp1": False,
            "hit_tp2": False,
            "hit_tp3": False,
            "hit_sl": False,
            "final_result": None,
            "tps_hit": [],
            "payload": payload,
        }
        if tp4 is not None:
            from target_ladder import FOUR_WEIGHTS
            outcome.update(tp4=self._norm_price(tp4), hit_tp4=False, break_even_target=3,
                           partial_weights=(execution_costs or {}).get("partial_exit_weights") or FOUR_WEIGHTS)
        self._signal_outcomes.append(outcome)
        self._persist_signal_outcome(outcome)
        return outcome

    def find_signal_outcome(self, signal_id):
        for outcome in self._signal_outcomes:
            if outcome.get("signal_id") == signal_id:
                return outcome
        return None

    def open_signal_outcomes(self, symbol=None):
        out = []
        for outcome in self._signal_outcomes:
            if outcome.get("status") != "PENDING":
                continue
            if symbol and outcome.get("symbol") != symbol:
                continue
            out.append(outcome)
        return out

    def resolved_signal_outcomes(self, symbol=None):
        out = []
        for outcome in self._signal_outcomes:
            if outcome.get("status") == "PENDING":
                continue
            if symbol and outcome.get("symbol") != symbol:
                continue
            out.append(outcome)
        return out

    def invalidate_pending_signal_outcomes(self, *, symbol, strategy_id, reason, evidence=None):
        """Mark only unentered pending signals invalid when their own strategy breaks."""
        normalized_symbol = str(symbol or "").upper().replace(":USDT", "")
        normalized_strategy = str(strategy_id or "").strip().lower()
        if not normalized_symbol or not normalized_strategy:
            return []

        now_ms = int(time.time() * 1000)
        invalidated = []
        for outcome in self._signal_outcomes:
            if str(outcome.get("status") or "").upper() != "PENDING":
                continue
            if bool(outcome.get("entry_reached")):
                # An entered/being-managed trade must remain in trade tracking.
                continue
            outcome_symbol = str(outcome.get("symbol") or "").upper().replace(":USDT", "")
            if outcome_symbol != normalized_symbol:
                continue
            payload = outcome.get("payload") or {}
            recorded_strategy = str(
                payload.get("strategy_id") or outcome.get("strategy_id") or ""
            ).strip().lower() if isinstance(payload, dict) else str(outcome.get("strategy_id") or "").strip().lower()
            if recorded_strategy != normalized_strategy:
                continue
            if evidence and not breached_setup_stop(outcome.get("direction"), outcome.get("stop_loss"),
                                                    outcome.get("opened_at"), evidence):
                continue

            outcome["status"] = "INVALIDATED"
            outcome["resolved_at"] = now_ms
            outcome["final_result"] = "INVALIDATED"
            outcome["invalidation_reason"] = str(reason or "STRATEGY_STRUCTURE_BROKEN")
            self._persist_signal_outcome(outcome)
            invalidated.append(outcome)
        return invalidated
