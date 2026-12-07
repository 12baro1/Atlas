"""Background scan service (requirement F): real scan queue, Telegram-independent.

- The queue, universe inventory and workers live in the runtime service,
  NOT in the Telegram bot: restarting Telegram never resets a scan.
- Every scan command enqueues the ranked Gate.io universe and also rechecks
  symbols that still own live opportunity-pool setups.
- Pending work resumes without resetting checkpoints; completed/failed setup
  symbols are selectively reopened in the same generation for fresh validation.
- Workers claim atomically, so parallel scans are safe, and the bounded
  analysis gap keeps Gate.io API usage inside rate limits.
"""

from __future__ import annotations

from collections import Counter
import logging
from pathlib import Path
from gateio_futures import request_metrics
from market_plan_safety import MAX_MARKET_SIGNAL_AGE_MS
from scan_queue import InvalidScanResult
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger("atlas.scan_service")

DEFAULT_SCAN_UNIVERSE_LIMIT = 50
MAX_SCAN_UNIVERSE_LIMIT = 300
SCAN_PUBLICATION_BATCH_SIZE = 10
POOL_REVALIDATION_INTERVAL = 60  # seconds, across all continuous workers
POOL_REVALIDATION_LEAD = 15 * 60  # seconds before the freshness limit
POOL_REVALIDATION_COOLDOWN = 15 * 60  # seconds per symbol


def _validate_cycle_result(symbol, result):
    """Check the internal publication contract before persisting an observation."""
    if (not isinstance(result, dict) or result.get("symbol") != symbol
            or any(type(result.get(key)) is not int for key in ("cutoff", "observed"))
            or "setup" not in result):
        raise InvalidScanResult("invalid_cycle_result")
    for values in (result.get("broken"), result.get("blocked_strategies", ())):
        if not isinstance(values, (list, tuple)) or any(not isinstance(item, str) for item in values):
            raise InvalidScanResult("invalid_cycle_result")
    setup = result["setup"]
    if setup is not None:
        from opportunity_pool import SetupCandidate

        try:
            valid_setup = (isinstance(setup, dict) and setup.get("symbol") == symbol
                           and SetupCandidate.from_dict(dict(setup)) is not None)
        except (TypeError, ValueError, OverflowError, RecursionError) as exc:
            raise InvalidScanResult("invalid_cycle_result") from exc
        if not valid_setup:
            raise InvalidScanResult("invalid_cycle_result")
    if "funnel" in result:
        funnel = result["funnel"]
        if (not isinstance(funnel, dict)
                or any(type(funnel.get(key)) is not int for key in ("raw", "passed"))
                or not isinstance(funnel.get("rejected"), (list, tuple))
                or any(not isinstance(reason, str) for reason in funnel["rejected"])):
            raise InvalidScanResult("invalid_cycle_result")


class ScanService:
    """Claim-based background scanner over the persistent scan queue."""

    def __init__(
        self,
        runtime,
        queue,
        inventory,
        worker_count: int = 1,
        analysis_gap_seconds: float = 0.5,
        continuous=False,
        refresh_tracked_setups=None,
        universe_limit: int = DEFAULT_SCAN_UNIVERSE_LIMIT,
    ):
        self.universe_limit = min(max(1, int(universe_limit)), MAX_SCAN_UNIVERSE_LIMIT)
        self.continuous = continuous
        self.refresh_tracked_setups = refresh_tracked_setups
        self._cycle_lock = threading.Lock()
        self._last_rank_attempt = float("-inf")
        self._next_memory_sample = 0.0
        self._next_pool_revalidation = 0.0
        self._pool_revalidation_attempts = {}
        self._monitored_job = None
        self.runtime = runtime
        self.queue = queue
        self._operator_paused = getattr(queue, "operator_paused", False) is True
        self.inventory = inventory
        self.worker_count = max(1, int(worker_count))
        self.analysis_gap_seconds = max(0.0, float(analysis_gap_seconds))
        self._stop_event = threading.Event()
        self._workers: List[threading.Thread] = []
        self._worker_lock = threading.Lock()
        self._workers_started = False

    # ------------------------------------------------------------------
    # Lifecycle (independent of Telegram)
    # ------------------------------------------------------------------

    @property
    def operator_paused(self) -> bool:
        return self._operator_paused

    def ensure_workers(self, *, resume=False) -> bool:
        """Start worker threads if they are not running yet.

        Startup, scheduler and recovery do not clear an operator pause.
        Only the operator's resume command can clear it.
        """
        with self._worker_lock:
            alive = [worker for worker in self._workers if worker.is_alive()]
            if self._operator_paused:
                if not resume or alive:
                    return False
                self.queue.set_operator_paused(False)
                self._operator_paused = False
            if alive:
                # Never clear the shared stop event while a previous worker is
                # still finishing an in-flight analysis. Doing so would revive
                # an orphan and start a second worker set over the same queue.
                self._workers = alive
                self._workers_started = True
                return False
            self._workers = []
            self._workers_started = False
            self._stop_event.clear()
            for index in range(self.worker_count):
                thread = threading.Thread(
                    target=self._worker_loop,
                    daemon=True,
                    name=f"AtlasScanWorker-{index}",
                )
                thread.start()
                self._workers.append(thread)
            self._workers_started = True
            return True

    def stop_scan(self, timeout_seconds: float = 10.0, *, pause=False) -> Dict[str, Any]:
        """Signal workers to stop after their current job.

        Claimed jobs keep their lease; an unfinished lease expires and is
        requeued automatically, so stopping never loses work.
        """
        with self._worker_lock:
            # Serialize shutdown against ensure_workers(): otherwise a new
            # start could clear the stop event between set() and join().
            if pause and not self._operator_paused:
                self.queue.set_operator_paused(True)
                self._operator_paused = True
            self._stop_event.set()
            workers = list(self._workers)
            deadline = time.monotonic() + max(0, timeout_seconds)
            for worker in workers:
                worker.join(timeout=max(0, deadline - time.monotonic()))
            alive_workers = [worker for worker in workers if worker.is_alive()]
            alive = [worker.name for worker in alive_workers]
            # Retain references to workers that did not finish within the
            # timeout. ensure_workers() must see them and must not clear the
            # stop event until they have actually exited.
            self._workers = alive_workers
            self._workers_started = bool(alive_workers)
        return {
            "stopped": not alive,
            "workers_still_alive": alive,
            "progress": self.status(),
        }

    def is_running(self) -> bool:
        with self._worker_lock:
            return any(w.is_alive() for w in self._workers)

    # ------------------------------------------------------------------
    # Scan commands
    # ------------------------------------------------------------------

    def enforce_universe_limit(self) -> Optional[Dict[str, Any]]:
        """Migrate oversized legacy generations to the top volume-ranked N.

        Historical generations remain in SQLite. The active generation
        must fit the configured cap; user-owned trade tracking stays separate.
        """
        progress = self.queue.progress()
        if int(progress.get("total") or 0) <= self.universe_limit:
            return None
        universe = self.inventory.get_symbols()
        ranker = getattr(self.inventory, "get_ranked_symbols", None)
        if not universe or not callable(ranker):
            return {"rebuilt": False, "reason": "volume_ranking_unavailable"}
        symbols = list(ranker(limit=self.universe_limit, require_volume=True) or [])
        if len(symbols) < min(self.universe_limit, len(universe)):
            return {"rebuilt": False, "reason": "insufficient_24h_volume_data"}

        result = self.queue.rebuild(
            symbols, batch_tag=f"top_{self.universe_limit}_{int(time.time())}",
            preserve_unfinished=False, ranking_source="gateio_24h_quote_volume",
        )
        if result.get("rebuilt"):
            logger.warning(
                "Legacy scan generation superseded by top-volume universe | "
                "previous_total=%s new_total=%s ranking=gateio_24h_quote_volume",
                progress.get("total"), len(symbols),
            )
        return result

    def synchronize_ranked_universe(self, limit: Optional[int] = None) -> Dict[str, Any]:
        """Align the durable active queue with the current Gate.io turnover ranking.

        A changed membership takes effect after unfinished work drains.
        Pending jobs are reordered by turnover while completed/running states stay intact.
        """
        limit = self.universe_limit if limit is None else min(
            max(0, int(limit)), self.universe_limit
        )
        universe = self.inventory.get_symbols()
        ranker = getattr(self.inventory, "get_ranked_symbols", None)
        ranked = list(ranker(limit=limit, require_volume=True) or []) if universe and callable(ranker) else []
        if not ranked:
            return {"synchronized": False, "reason": "empty_universe"}

        existing = set(self.queue.generation_symbols())
        ranked_set = set(ranked)
        source = self.inventory.status().get("ranking_source", "unknown")

        if not existing or not existing.issubset(ranked_set):
            result = self.queue.rebuild(
                ranked, batch_tag=f"ranked_top_{limit}_{int(time.time())}",
                preserve_unfinished=True, ranking_source=source,
            )
            generation = result.get("generation")
            if not result["rebuilt"]:
                return {"synchronized": False, "rebuilt": False, "reason": "unfinished_generation",
                        "scan_generation": generation, "progress": result["progress"]}
            return {
                "synchronized": True,
                "rebuilt": True,
                "selected": len(ranked),
                "ranking_source": source,
                "scan_generation": generation,
                "progress": result.get("progress"),
            }

        added, _ = self.queue.extend_ranked(ranked, f"ranked_sync_{int(time.time())}", source)
        return {
            "synchronized": True,
            "rebuilt": False,
            "selected": len(ranked),
            "added": added,
            "ranking_source": source,
            "scan_generation": self.queue.current_generation(),
            "progress": self.queue.progress(),
        }

    def _setup_symbols_for_revalidation(self) -> List[str]:
        """Return symbols with live setups so every scan cycle rechecks them."""
        getter = getattr(self.runtime, "_opportunity_pool", None)
        if not callable(getter):
            return []
        try:
            pools = getter().get_all_setups()
        except Exception:
            logger.exception("Could not read opportunity pool for scan revalidation")
            return []
        symbols = []
        seen = set()
        for pool_name in ("candidates", "validated", "active"):
            for setup in pools.get(pool_name, []) or []:
                symbol = str(getattr(setup, "symbol", "") or "").strip().upper()
                if symbol and symbol not in seen:
                    seen.add(symbol)
                    symbols.append(symbol)
        return symbols

    def start_scan(self, limit: Optional[int] = None) -> Dict[str, Any]:
        """Enqueue the requested scan and make sure workers are running.

        - limit=None uses the configured Gate.io 24h quote turnover shortlist.
        - If the current scan generation still has unfinished work, the
          command resumes it instead of restarting — even when the inventory
          is temporarily unavailable.
        - If the current generation is fully complete, a new scan generation
        is opened and the requested number of symbols is queued by 24h quote
        turnover ranking when available, with deterministic alphabetical fallback.
        - A larger request during an unfinished generation extends that same
        generation without resetting completed jobs or checkpoints.
        """
        if self._operator_paused:
            return {"started": False, "reason": "operator_paused", "progress": self.queue.progress()}
        # "Scan all" means all of the configured liquid universe.
        if self.continuous:
            # The worker owns network ranking and publication; commands read the durable queue.
            with self._worker_lock:
                if self._operator_paused:
                    return {"started": False, "reason": "operator_paused", "progress": self.queue.progress()}
                ranking = self.queue.generation_ranking()
                ranked = (ranking.get("symbols") or [])[:self.universe_limit]
                requested = self.universe_limit if limit is None else min(max(0, int(limit)), self.universe_limit)
                selected = ranked[:requested]
                self.queue.reorder_pending(selected + ranked[len(selected):])
            self.ensure_workers()
            return {"started": bool(ranked), "selected": len(selected), "universe_size": len(ranked),
                    "continuous": True, "universe_limit": self.universe_limit,
                    "ranking_source": ranking.get("ranking_source"), "progress": self.queue.progress()}
        if limit is None:
            limit = self.universe_limit
        else:
            limit = min(max(0, int(limit)), self.universe_limit)

        progress_before = self.queue.progress()
        has_unfinished = (
            progress_before["pending"] > 0 or progress_before["running"] > 0
        )
        universe = self.inventory.get_symbols()
        if not universe and not has_unfinished:
            return {
                "started": False,
                "reason": "empty_universe",
                "message": "Gate.io evreni boş; envanter yenilenemedi.",
                "progress": progress_before,
            }
        ranker = getattr(self.inventory, "get_ranked_symbols", None)
        if universe and callable(ranker):
            ranked_symbols = list(ranker(limit=limit, require_volume=True) or [])
        else:
            ranked_symbols = []
        if not ranked_symbols and not has_unfinished:
            return {
                "started": False,
                "reason": "volume_ranking_unavailable",
                "message": "Gate.io 24 saatlik hacim sıralaması henüz hazır değil.",
                "progress": progress_before,
            }
        # Revalidation cannot expand the scheduled scan beyond the ranked
        # market universe. Existing user trades are followed separately.
        ranked_set = set(ranked_symbols)
        revalidation_symbols = [
            symbol for symbol in self._setup_symbols_for_revalidation()
            if symbol in ranked_set
        ]
        scan_symbols = list(dict.fromkeys(ranked_symbols))
        if not universe and not has_unfinished and not revalidation_symbols:
            return {
                "started": False,
                "reason": "empty_universe",
                "message": "Gate.io evreni boş; envanter yenilenemedi.",
                "progress": progress_before,
            }
        if has_unfinished:
            # Resume ordinary work, but reopen completed/failed symbols that
            # still own live setups so stale pool entries are freshly evaluated.
            batch_tag = f"scan_extend_{int(time.time())}"
            inventory_status = self.inventory.status()
            added = requeued = 0
            if scan_symbols:
                added, requeued = self.queue.extend_ranked(
                    scan_symbols, batch_tag, inventory_status.get("ranking_source", "unknown"),
                    revalidation_symbols)
            self.ensure_workers()
            progress_after = self.queue.progress()
            return {
                "started": True,
                "universe_size": len(universe),
                "selected": len(ranked_symbols),
                "selected_preview": ranked_symbols[:5],
                "added": added,
                "requeued_setup_symbols": requeued,
                "revalidation_symbols": len(revalidation_symbols),
                "resumed": True,
                "ranking_source": inventory_status.get("ranking_source", "alphabetical_fallback"),
                "workers": self.worker_count,
                "scan_generation": self.queue.current_generation(),
                "progress": progress_after,
            }

        inventory_status = self.inventory.status()
        queue_result = self.queue.rebuild(
            scan_symbols, batch_tag=f"scan_{int(time.time())}", preserve_unfinished=True,
            ranking_source=inventory_status.get("ranking_source", "unknown"))
        self.ensure_workers()
        progress_after = self.queue.progress()
        return {
            "started": True,
            "universe_size": len(universe),
            "selected": len(ranked_symbols),
            "selected_preview": ranked_symbols[:5],
            "added": queue_result["added"],
            "revalidation_symbols": len(revalidation_symbols),
            "resumed": not queue_result["rebuilt"],
            "ranking_source": inventory_status.get("ranking_source", "alphabetical_fallback"),
            "workers": self.worker_count,
            "scan_generation": queue_result.get("generation"),
            "progress": progress_after,
        }

    def status(self) -> Dict[str, Any]:
        progress = self.queue.progress()
        progress["workers_running"] = self.is_running()
        progress["operator_paused"] = self._operator_paused
        inventory_status = self.inventory.status()
        ranking = self.queue.generation_ranking()
        if ranking.get("ranking_source"):
            inventory_status["ranking_source"] = ranking["ranking_source"]
        inventory_status["active_generation_symbols"] = len(ranking.get("symbols") or [])
        progress["inventory"] = inventory_status
        job = self._monitored_job
        if job is not None:
            symbol, claimed, metrics = job
            idle = time.monotonic() - max(claimed, metrics.last_response)
            if idle > 2 * self.queue.lease_seconds:
                progress["stalled_symbol"] = symbol
        return progress

    # ------------------------------------------------------------------
    # Worker loop
    # ------------------------------------------------------------------

    def _publish_scan_batches(self, pool, generation, *, complete):
        staged = pool.tracking.get_meta("published_scan_batch", "0:0")
        batch_gen, cursor = map(int, staged.split(":"))
        if batch_gen != generation:
            cursor = 0
        elif not self._check_published_batch(pool, staged):
            return False
        while not self._stop_event.is_set():
            rows = self.queue.staged_batch(generation, cursor, SCAN_PUBLICATION_BATCH_SIZE)
            observations = [row for _, row in rows if row is not None]
            if not rows or (len(rows) < SCAN_PUBLICATION_BATCH_SIZE and not complete
                            and not self._has_priority_setup(observations)):
                if complete:
                    members = self.queue.generation_symbols(generation)
                    # A shorter ranking can be a partial ticker response.
                    # Its omissions are insufficient to retire other plans.
                    universe = members if len(members) >= self.universe_limit else None
                    pool.publish_cycle(generation, [], universe, summary=self._cycle_summary(generation))
                return complete
            cursor = rows[-1][0]
            pool.publish_cycle(generation, observations, batch_cursor=cursor)
            if not self._check_published_batch(pool, f"{generation}:{cursor}"):
                return False
        return False

    def _cycle_summary(self, generation):
        rows = self.queue.cycle_results(generation)
        progress = self.queue.progress(generation)
        funnels = [row["funnel"] for row in rows if "funnel" in row]
        rejected = Counter(reason for funnel in funnels for reason in funnel["rejected"])
        return {
            "generation": generation, "analyzed": len(rows), "failed": progress["failed"],
            "raw": sum(item["raw"] for item in funnels) if len(funnels) == len(rows) else None,
            "passed": sum(item["passed"] for item in funnels) if len(funnels) == len(rows) else None,
            "selected": sum(bool(row.get("setup")) for row in rows),
            "top_rejection": rejected.most_common(1)[0] if rejected else None,
        }

    @staticmethod
    def _has_priority_setup(observations):
        """Publish fresh MARKET or selected Killzone setups before the next scan."""
        now = int(time.time() * 1000)
        for row in observations:
            setup = row.get("setup") or {}
            if setup.get("strategy_id") == "smc" and setup.get("model_id"):
                return True
            if setup.get("entry_type") == "MARKET" and setup.get("created_at_ms"):
                age = now - setup["created_at_ms"]
                if 0 <= age <= MAX_MARKET_SIGNAL_AGE_MS:
                    return True
        return False

    def _check_published_batch(self, pool, marker):
        if pool.tracking.get_meta("checked_scan_batch") != marker:
            if self.refresh_tracked_setups is not None and not self._stop_event.is_set():
                self.refresh_tracked_setups(self._stop_event)
            if self._stop_event.is_set():
                return False
            pool.tracking.set_meta("checked_scan_batch", marker)
        return True

    def _revalidate_pool_limit(self, pool, generation):
        """Spend at most one bounded extra scan without reopening a queue job."""
        now = time.monotonic()
        if self._stop_event.is_set() or now < self._next_pool_revalidation:
            return
        self._next_pool_revalidation = now + POOL_REVALIDATION_INTERVAL
        recent = {symbol: attempted for symbol, attempted in self._pool_revalidation_attempts.items()
                  if now - attempted < POOL_REVALIDATION_COOLDOWN}
        self._pool_revalidation_attempts = recent
        eligible = set(self.queue.generation_symbols(generation)) - recent.keys()
        symbols = pool.due_limit_revalidation_symbols(
            eligible, int(time.time() * 1000), POOL_REVALIDATION_LEAD * 1000)
        if not symbols:
            return
        symbol = symbols[0]
        recent[symbol] = now
        if self.queue.prioritize_pending(symbol, generation):
            return  # the ordinary worker will pick this up first
        if symbol not in self.queue.done_symbols(generation):
            return  # running/failed jobs must not be duplicated or reopened
        outcome = self.runtime.analyze_for_cycle(symbol)
        row = outcome.get("cycle_result")
        if outcome.get("ok") and row and not self._stop_event.is_set():
            if self.queue.current_generation() == generation:
                pool.publish_revalidation(generation, row)

    def roll_cycle(self):
        """Publish scan results before claiming further work or starting a new round."""
        with self._cycle_lock:
            pool = self.runtime._opportunity_pool()
            pool.clean_published_if_due()
            status = self.queue.progress()
            gen = status["generation"]
            published = int(pool.tracking.get_meta("published_generation", "0"))
            if status["total"] and gen > published:
                if status["complete"] and self.queue.restore_unstaged_jobs(gen):
                    return
                finalized = self._publish_scan_batches(pool, gen, complete=status["complete"])
                if not finalized:
                    self._revalidate_pool_limit(pool, gen)
                    return
            if not status["complete"] and status["total"]:
                return
            if status["complete"]:
                self.queue.discard_applied_results(gen)
            if time.monotonic() - self._last_rank_attempt < 30:
                return
            self._last_rank_attempt = time.monotonic()
            ranked = self.inventory.get_ranked_symbols(limit=self.universe_limit, require_volume=True)
            if ranked:
                self.queue.rebuild(ranked, batch_tag=f"continuous_{self.universe_limit}", preserve_unfinished=True,
                                   ranking_source="gateio_24h_quote_volume")

    def _worker_loop(self):
        while not self._stop_event.is_set():
            try:
                self._process_jobs()
                return
            except sqlite3.OperationalError as exc:
                code = getattr(exc, "sqlite_errorcode", 0) & 0xff
                if code not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                    raise
                logger.warning("Scan queue locked, retrying after 2 seconds")
                self._stop_event.wait(2)

    def _process_jobs(self):
        while not self._stop_event.is_set():
            if self._stop_event.is_set():
                break
            if self.continuous:
                try:
                    self.roll_cycle()
                except Exception:
                    logger.exception("Scan publication, tracking refresh or ranking unavailable")
                    self._stop_event.wait(2.0)
                    continue
                if self._stop_event.is_set():
                    continue
            job = self.queue.claim_next(worker_id=threading.current_thread().name)
            if job is None:
                # Queue drained: idle short sleep then re-check (a parallel
                # command may enqueue more work later).
                if self._stop_event.wait(2.0):
                    break
                if self.continuous:
                    continue
                progress = self.queue.progress()
                if progress["complete"]:
                    # Nothing left to do; keep the thread alive but cheap so
                    # the next scan command starts instantly.
                    if self._stop_event.wait(5.0):
                        break
                    continue
                continue
            symbol = job["symbol"]
            started = time.monotonic()
            metrics = request_metrics()
            requests_before, seconds_before = metrics.count, metrics.seconds
            if self.continuous and self.worker_count == 1:
                self._monitored_job = (symbol, started, metrics)
            try:
                if self.continuous:
                    outcome = self.runtime.analyze_for_cycle(symbol)
                    result = outcome.get("cycle_result")
                else:
                    outcome = self.runtime.analyze_symbol(symbol, force_refresh=True,
                                                          track_signal=False, use_websocket=False)
                    result = None
                ok = bool(outcome.get("ok")) and (not self.continuous or result is not None)
                error = None if ok else str(outcome.get("error") or "analysis_failed")
            except sqlite3.Error:
                # A database/connection failure is not an invalid market result.
                raise
            except Exception as exc:
                ok, result, error = False, None, str(exc)[:180]
            finally:
                self._monitored_job = None
            # If SQLite is busy the lease can expire and the job can be reclaimed.
            # Do not turn a database write failure into a failed market analysis.
            publication = {"result": result, "stage_failure": True} if self.continuous else {}
            try:
                if ok and self.continuous:
                    _validate_cycle_result(symbol, result)
                self.queue.complete(symbol, ok=ok, claim=job, error=error, **publication)
            except InvalidScanResult:
                ok, error = False, "invalid_cycle_result"
                self.queue.complete(symbol, ok=False, claim=job, error=error, stage_failure=True)
            finished = time.monotonic()
            logger.info("Scan symbol=%s ok=%s elapsed_ms=%.0f gate_requests=%d gate_ms=%.0f", symbol, ok,
                        (finished-started)*1000, metrics.count-requests_before,
                        (metrics.seconds-seconds_before)*1000)
            if finished >= self._next_memory_sample:
                self._next_memory_sample = finished + 60
                try:
                    fields = [line.strip() for line in Path("/proc/self/status").read_text().splitlines()
                              if line.startswith(("VmRSS:", "VmSwap:"))]
                    logger.info("Scan process memory | %s", " | ".join(fields))
                except OSError:
                    pass
            if not ok:
                logger.warning("Scan %s failed: %s", symbol, error[:180])
            # Bounded gap between analyses keeps Gate.io usage rate-limit safe.
            if self._stop_event.wait(self.analysis_gap_seconds):
                break
