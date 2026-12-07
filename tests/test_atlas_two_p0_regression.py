"""Permanent Atlas integration regressions from the #309 audit."""
import sqlite3
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import atlas_service
from scan_queue import ScanQueue
from scan_service import ScanService


def cycle_observation(symbol):
    return {"symbol": symbol, "setup": None, "cutoff": 1, "observed": 2, "broken": []}


@pytest.mark.parametrize("invalid", ["nan", "object", "not_object", "broken_shape", "analysis_error"])
def test_bad_symbol_does_not_strand_next_claim(tmp_path, monkeypatch, invalid):
    q = ScanQueue(str(tmp_path / "db"), max_retries=1)
    gen = q.rebuild(["BAD", "GOOD"])["generation"]
    visits = []

    def analyze(symbol):
        visits.append(symbol)
        if symbol == "GOOD":
            return {"ok": True, "cycle_result": cycle_observation(symbol)}
        if invalid == "analysis_error":
            raise ValueError("bad candle")
        if invalid == "not_object":
            payload = ["not a staged observation"]
        elif invalid == "broken_shape":
            payload = dict(cycle_observation(symbol), broken=None)
        else:
            payload = dict(cycle_observation(symbol), value=float("nan") if invalid == "nan" else object())
        return {"ok": True, "cycle_result": payload}

    s = ScanService(SimpleNamespace(analyze_for_cycle=analyze), q, None, continuous=True, analysis_gap_seconds=0)
    monkeypatch.setattr(s, "roll_cycle", lambda: None)
    monkeypatch.setattr(s._stop_event, "wait", lambda seconds: seconds == 2.0)
    try:
        s._worker_loop()
        assert visits == ["BAD", "BAD", "GOOD"]
        assert q.progress()["complete"]
        assert q.progress()["running"] == 0
        assert q.failed_symbols() == [{"symbol": "BAD", "attempts": 2, "retries": 1,
                                       "error": "bad candle" if invalid == "analysis_error" else "invalid_cycle_result"}]
        assert [x for _, x in q.staged_batch(gen, 0, 10)] == [None, cycle_observation("GOOD")]
    finally:
        q.close()


@pytest.mark.parametrize("where", ["analysis", "commit"])
def test_database_errors_keep_original_claim_for_lease_recovery(tmp_path, monkeypatch, where):
    from scan_queue import time as queue_time
    clock = [1000]
    monkeypatch.setattr(queue_time, "time", lambda: clock[0])
    path = str(tmp_path / "db")
    q = ScanQueue(path, lease_seconds=30)
    q.rebuild(["TEST"])
    def database_error(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")
    runtime = SimpleNamespace(analyze_for_cycle=database_error if where == "analysis" else
                              lambda symbol: {"ok": True, "cycle_result": cycle_observation(symbol)})
    if where == "commit":
        monkeypatch.setattr(q, "complete", database_error)
    s = ScanService(runtime, q, None, continuous=True)
    monkeypatch.setattr(s, "roll_cycle", lambda: None)
    with pytest.raises(sqlite3.OperationalError, match="disk I/O error"):
        s._worker_loop()
    assert q.progress()["running"] == 1 and q.progress()["failed"] == 0
    q.close()
    q2 = ScanQueue(path, lease_seconds=30)
    try:
        assert q2.claim_next() is None
        clock[0] += 31
        reclaimed = q2.claim_next()
        assert reclaimed["symbol"] == "TEST" and reclaimed["attempts"] == 2
        assert q2.complete("TEST", True, claim=reclaimed)
    finally:
        q2.close()


def test_persisted_operator_pause_preserves_queue_and_requires_explicit_resume(tmp_path, monkeypatch):
    path = str(tmp_path / "db")
    status = SimpleNamespace(status=lambda: {})
    q = ScanQueue(path)
    gen = q.rebuild(["A", "B"], ranking_source="test")["generation"]
    first = q.claim_next()
    assert q.complete("A", True, claim=first, result={"setup": None})
    s = ScanService(None, q, status, continuous=True)
    assert s.stop_scan(pause=True)["progress"]["operator_paused"]
    s.stop_scan(timeout_seconds=0)
    q.close()

    q = ScanQueue(path)
    s = ScanService(None, q, status, continuous=True)
    entered = threading.Event()
    def worker():
        entered.set()
        s._stop_event.wait(2)
    monkeypatch.setattr(s, "_worker_loop", worker)
    runtime = SimpleNamespace(_scan_service=s, scan_progress=s.status)
    try:
        assert q.operator_paused and not s.ensure_workers()
        assert atlas_service._supervise_scan(runtime, Mock())["operator_paused"]
        assert s.start_scan()["reason"] == "operator_paused"
        assert not entered.is_set()
        assert q.progress()["generation"] == gen and q.progress()["done"] == 1
        assert q.progress()["pending"] == 1 and q.cycle_results(gen) == [{"setup": None}]
        assert s.ensure_workers(resume=True) and entered.wait(1)
        assert not q.operator_paused and s.is_running()
        s.stop_scan()
        assert not q.operator_paused
    finally:
        s.stop_scan(timeout_seconds=1)
        q.close()


def test_watchdog_does_not_raise_when_user_pause_wins_recovery_race():
    scan = Mock()
    scan.ensure_workers.return_value = False
    runtime = SimpleNamespace(_scan_service=scan, scan_progress=Mock(side_effect=[
        {"operator_paused": False, "workers_running": False},
        {"operator_paused": True, "workers_running": False},
    ]))
    assert atlas_service._supervise_scan(runtime, Mock())["operator_paused"]
    scan.ensure_workers.assert_called_once_with()


def test_vps_entrypoint_paused_restart_skips_schedule_and_still_pings_watchdog(tmp_path, monkeypatch):
    """Run the actual headless main and Telegram commands, with network and clock stubbed."""
    import atlas_runtime
    import market_inventory
    import telegram_botfather
    import telegram_command_service

    path = str(tmp_path / "db")
    q = ScanQueue(path)
    generation = q.rebuild(["A"], ranking_source="test")["generation"]
    assert q.complete("A", True, claim=q.claim_next(), result={"setup": None})
    q.close()

    class Loop:
        def __init__(self):
            self.calls = 0
        def is_set(self):
            return False
        def wait(self, seconds):
            assert seconds == 5
            self.calls += 1
            return self.calls > 1

    moves, pings, command_outputs = [], [], []

    class RuntimeStub:
        def __init__(self, **kwargs):
            self._scan_queue = ScanQueue(path)
            self._scan_service = ScanService(self, self._scan_queue, SimpleNamespace(status=lambda: {}), continuous=True)
            self._scan_service._worker_loop = lambda: self._scan_service._stop_event.wait(2)
        def start(self, daemon=True):
            moves.append(("startup_worker", self._scan_service.ensure_workers()))
        def attach_telegram_service(self, telegram):
            pass
        def scan_progress(self):
            return self._scan_service.status()
        def start_scan(self, limit=None):
            moves.append(("scheduler", limit))
            return self._scan_service.start_scan(limit)
        def stop(self, timeout):
            self._scan_service.stop_scan(timeout_seconds=timeout)
            self._scan_queue.close()

    mode = ["pause"]
    def telegram(runtime, logger):
        svc = telegram_command_service.TelegramCommandService(runtime, "offline", "-1")
        def start():
            command = {"pause": "/taramadurdur", "resume": "/taramadevam"}.get(mode[0])
            if command:
                command_outputs.append(svc.execute_command(command))
        return SimpleNamespace(start=start)

    monkeypatch.setenv("ATLAS_SCAN_INTERVAL_SECONDS", "1")
    monkeypatch.setattr(atlas_service, "threading", SimpleNamespace(Event=Loop))
    monkeypatch.setattr(atlas_service, "time", SimpleNamespace(monotonic=iter([0, 2, 2] * 6).__next__))
    monkeypatch.setattr(atlas_service, "_load_environment", lambda: None)
    monkeypatch.setattr(atlas_service.signal, "signal", lambda *_: None)
    monkeypatch.setattr(atlas_service, "notify_systemd", pings.append)
    monkeypatch.setattr(atlas_service, "load_startup_symbols", lambda *a, **k: (["A"], {}))
    monkeypatch.setattr(market_inventory, "get_market_inventory", lambda **kwargs: object())
    monkeypatch.setattr(atlas_runtime, "AtlasRuntime", RuntimeStub)
    monkeypatch.setattr(telegram_botfather, "auto_register_on_startup", lambda: None)
    monkeypatch.setattr(telegram_command_service, "create_telegram_command_service", telegram)

    assert atlas_service.main() == 0
    assert "TARAMA DURDURULDU" in command_outputs[-1]
    assert ("scheduler", 300) not in moves
    mode[0] = "restart"
    monkeypatch.setattr(atlas_service, "time", SimpleNamespace(monotonic=iter([0, 2]).__next__))
    assert atlas_service.main() == 0
    assert moves == [("startup_worker", True), ("startup_worker", False)]
    assert pings == ["READY=1", "WATCHDOG=1", "READY=1", "WATCHDOG=1"]
    q = ScanQueue(path)
    try:
        assert q.operator_paused and q.current_generation() == generation
        assert q.progress()["done"] == 1
    finally:
        q.close()

    mode[0] = "resume"
    monkeypatch.setattr(atlas_service, "time", SimpleNamespace(monotonic=iter([0, 2, 2]).__next__))
    assert atlas_service.main() == 0
    assert "TARAMA DEVAM EDİYOR" in command_outputs[-1]
    q = ScanQueue(path)
    try:
        assert not q.operator_paused and q.current_generation() == generation
        assert q.progress()["done"] == 1
    finally:
        q.close()


def test_sqlite_failure_in_real_runtime_reaches_worker_as_database_error(monkeypatch):
    import atlas_runtime
    runtime = atlas_runtime.AtlasRuntime.__new__(atlas_runtime.AtlasRuntime)
    runtime.normalize_symbol = lambda value: value
    runtime.symbol_exists = lambda _: True
    runtime._get_analysis_lock = lambda _: threading.Lock()
    runtime._lock = threading.Lock()
    runtime._scanner_stats = {}
    runtime._inc = Mock()
    runtime._log = Mock()
    monkeypatch.setattr(atlas_runtime, "get_correlation_universe", lambda **_: {})
    monkeypatch.setattr(atlas_runtime, "get_market_data",
                        Mock(side_effect=sqlite3.OperationalError("disk I/O error")))
    with pytest.raises(sqlite3.OperationalError, match="disk I/O error"):
        runtime.analyze_for_cycle("TEST")
    assert runtime._analyze_symbol("TEST")["ok"] is False


def test_pause_blocks_claim_through_second_connection(tmp_path):
    path = str(tmp_path / "queue")
    first, second = ScanQueue(path), ScanQueue(path)
    try:
        first.rebuild(["A"])
        first.set_operator_paused(True)
        assert second.claim_next() is None
        assert second.progress()["pending"] == 1
        first.set_operator_paused(False)
        assert second.claim_next()["symbol"] == "A"
    finally:
        first.close()
        second.close()


def test_resume_while_paused_worker_is_draining_keeps_pause(tmp_path, monkeypatch):
    q = ScanQueue(str(tmp_path / "queue"))
    service = ScanService(None, q, SimpleNamespace(status=lambda: {}))
    entered, release = threading.Event(), threading.Event()

    def finish_inflight():
        entered.set()
        release.wait(3)

    monkeypatch.setattr(service, "_worker_loop", finish_inflight)
    try:
        assert service.ensure_workers() and entered.wait(1)
        assert not service.stop_scan(timeout_seconds=0, pause=True)["stopped"]
        assert not service.ensure_workers(resume=True) and q.operator_paused
        release.set()
        assert service.stop_scan(timeout_seconds=1)["stopped"]
        assert service.ensure_workers(resume=True) and not q.operator_paused
    finally:
        release.set()
        service.stop_scan(timeout_seconds=1)
        q.close()


def test_invalid_symbol_does_not_block_real_pool_publication(tmp_path, monkeypatch):
    import json
    import time

    from opportunity_pool import OpportunityPool
    from tests.test_scan_virtual_portfolio import BTC, observation

    q = ScanQueue(str(tmp_path / "queue"), max_retries=1)
    pool = OpportunityPool(str(tmp_path / "pool"), auto_persist=False)
    gen = q.rebuild(["BAD", BTC])["generation"]
    now = int(time.time() * 1000)
    calls = []

    def analyze(symbol):
        calls.append(symbol)
        row = (observation(BTC, stamp=now) if symbol == BTC else
               dict(cycle_observation(symbol), structure_close=float("nan")))
        return {"ok": True, "cycle_result": row}

    runtime = SimpleNamespace(analyze_for_cycle=analyze, _opportunity_pool=lambda: pool)
    scan = ScanService(runtime, q, SimpleNamespace(get_ranked_symbols=lambda **_: []),
                       continuous=True, analysis_gap_seconds=0.0)
    roll_cycle = scan.roll_cycle

    def run_to_publication():
        roll_cycle()
        if pool.tracking.get_meta("published_generation") == str(gen):
            scan._stop_event.set()

    try:
        monkeypatch.setattr(scan, "roll_cycle", run_to_publication)
        scan._worker_loop()
        assert calls == ["BAD", "BAD", BTC]
        assert q.progress()["done"] == q.progress()["failed"] == 1
        assert q.progress()["running"] == 0
        assert q.staged_batch(gen, 0, 10) == []
        assert pool.tracking.get_meta("cycle:BAD") is None
        assert pool.get_best_setups()[0].symbol == BTC
        report = json.loads(pool.tracking.get_meta("last_opportunity_cycle_summary"))
        assert report["analyzed"] == report["selected"] == report["failed"] == 1
    finally:
        pool.stop()
        q.close()
