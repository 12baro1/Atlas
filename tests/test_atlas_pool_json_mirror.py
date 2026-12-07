"""JSON is a best-effort mirror; SQLite publications always commit first."""

import json
from pathlib import Path

import pytest

import opportunity_pool
from opportunity_pool import OpportunityPool
from tests.test_opportunity_pool_hardening import make_candidate


@pytest.fixture
def pool(tmp_path):
    instance = OpportunityPool(base_path=tmp_path, auto_persist=False)
    yield instance
    instance.stop()


def observe_replaces(monkeypatch, fail_once=None):
    writes = []
    real_replace = opportunity_pool.os.replace
    failed = False

    def replace(source, dest):
        nonlocal failed
        filename = Path(dest).name
        if filename in {"candidates.json", "validated.json", "active.json", "history.json"}:
            writes.append(filename)
            if filename == fail_once and not failed:
                failed = True
                raise OSError("injected mirror failure")
        return real_replace(source, dest)

    monkeypatch.setattr(opportunity_pool.os, "replace", replace)
    return writes


def test_identical_mirrors_skip_only_json_and_commit_empty_checkpoint(pool, monkeypatch):
    writes = observe_replaces(monkeypatch)
    pool.save_all()
    assert writes == ["candidates.json", "validated.json", "active.json", "history.json"]
    first = {name: (pool.base_path / name).read_bytes() for name in writes}

    real_snapshot = pool.tracking.save_snapshot
    snapshots = []

    def save_snapshot(*args, **kwargs):
        snapshots.append(kwargs["publication"])
        return real_snapshot(*args, **kwargs)

    monkeypatch.setattr(pool.tracking, "save_snapshot", save_snapshot)
    writes.clear()
    pool.save_all()
    assert pool.publish_cycle(1, [], batch_cursor=10)
    assert pool.tracking.get_meta("published_scan_batch") == "1:10"
    assert len(snapshots) == 2 and snapshots[0] is None
    assert not writes
    assert {name: (pool.base_path / name).read_bytes() for name in first} == first

    # A removed or externally replaced mirror must be regenerated even with
    # the same SQLite content.
    (pool.base_path / "active.json").unlink()
    (pool.base_path / "history.json").write_text("broken", encoding="utf-8")
    pool.save_all()
    assert writes == ["active.json", "history.json"]
    assert json.loads((pool.base_path / "active.json").read_text())["active"] == {}
    assert json.loads((pool.base_path / "history.json").read_text())["history"] == []


def test_failed_single_mirror_retries_after_sqlite_publication(pool, monkeypatch):
    writes = observe_replaces(monkeypatch, fail_once="validated.json")
    candidate = make_candidate("pending")
    row = {"symbol": candidate.symbol, "cutoff": candidate.created_at_ms,
           "observed": candidate.created_at_ms, "setup": candidate.to_dict(), "broken": []}

    assert pool.publish_cycle(1, [row], batch_cursor=10)
    assert writes == ["candidates.json", "validated.json", "active.json", "history.json"]
    assert not (pool.base_path / "validated.json").exists()
    assert pool.tracking.get_meta("published_scan_batch") == "1:10"
    assert "pending" in pool.tracking.load_pool("validated")

    writes.clear()
    pool.save_all()
    assert writes == ["validated.json"]
    assert "pending" in json.loads((pool.base_path / "validated.json").read_text())["validated"]
    pool.save_all()
    assert writes == ["validated.json"]


def test_active_and_history_write_after_transition_and_survive_restart(pool, monkeypatch):
    writes = observe_replaces(monkeypatch)
    assert pool.add_candidate(make_candidate("tracked"))
    assert pool.validate_candidate("tracked")
    writes.clear()
    assert pool.accept_setup("tracked", "offline-test")
    assert writes == ["validated.json", "active.json"]
    persisted = pool.tracking.load_pool("active")
    assert persisted["tracked"]["user_id"] == "offline-test"

    writes.clear()
    assert pool.close_active_setup("tracked", "TP3", 53_000)
    pool.save_all()
    assert writes == ["active.json", "history.json"]
    assert pool.tracking.load_history()[0]["setup_id"] == "tracked"
    history = json.loads((pool.base_path / "history.json").read_text())
    assert history["history"][0]["setup_id"] == "tracked"
    pool.stop()

    reopened = OpportunityPool(base_path=pool.base_path, auto_persist=False)
    try:
        assert not reopened.get_active_setups()
        assert reopened.get_recent_history()[0]["setup_id"] == "tracked"
    finally:
        reopened.stop()
