"""SMC setup through the scan queue, persistent pool and Telegram paper lifecycle."""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import opportunity_pool
from config import Config
from opportunity_pool import OpportunityPool
from scan_queue import ScanQueue
from scan_service import ScanService
from strategy_lab import SMCModelSuite
from strategies.smc.models.evidence import apply_support_to_smc, publish
from telegram_command_service import TelegramCommandService
from tests.test_runtime_pool_integration import make_runtime
from tests.test_smc_live_family import native_example

BTC = "BTC/USDT:USDT"
ETH = "ETH/USDT:USDT"
NOW = 1_797_000_000_000


def candidate(plan, symbol, now):
    cand = make_runtime()._setup_to_candidate(plan, symbol, trace_id="trace-smc-lifecycle")
    assert cand is not None
    return dict(symbol=symbol, observed=now, cutoff=now, setup=cand.to_dict(), broken=[])


@pytest.mark.parametrize("ending", ["TP3", "SL"])
def test_native_smc_selected_published_followed_and_closed(tmp_path, monkeypatch, ending):
    import time

    clock = [NOW]
    monkeypatch.setattr(time, "time", lambda: clock[0] / 1000)
    monkeypatch.setattr(Config, "KILLZONE_ENABLED", False)
    root = tmp_path / "pool"
    pool = OpportunityPool(root, auto_persist=False, live_smc_only=True)
    queue = ScanQueue(tmp_path / "scan")
    monkeypatch.setattr(opportunity_pool, "_pool_instance", pool)
    runtime = MagicMock()
    runtime._opportunity_pool.return_value = pool
    bot = TelegramCommandService(runtime, "offline", "11")
    bot._api = MagicMock(return_value={"message_id": 1, "chat": {"id": bot.chat_id}})
    try:
        data, smc = native_example()
        report = SMCModelSuite().analyze(data, smc_result=smc)
        plan = report["selected"]
        assert plan and plan["strategy_id"] == "smc" and plan["entry_type"] == "LIMIT"
        queue.rebuild([BTC])
        generation = queue.current_generation()
        claim = queue.claim_next()
        queue.complete(BTC, True, claim=claim, result=candidate(plan, BTC, NOW))
        scanner = ScanService(runtime, queue, MagicMock(), continuous=True)
        scanner._publish_scan_batches(pool, generation, complete=True)
        chosen = pool.get_best_setups()[0]
        assert chosen.trace_id == "trace-smc-lifecycle"
        assert "BTC" in bot.execute_command("/havuz")
        assert "BTC" not in bot.execute_command("/islemler")
        assert "takip" in bot.execute_command("/ekle BTC").lower()
        assert "BTC" in bot.execute_command("/islemler")
        waiting = pool.tracking.tracked(bot.chat_id)[0]
        assert waiting[2] == "WAITING"
        assert waiting[3]["entry"] == chosen.entry_price
        assert waiting[3]["stop_loss"] == chosen.stop_loss
        assert waiting[3]["tp3"] == chosen.tp3
        bot.execute_command("/eniyi5")
        assert len(pool.tracking.tracked(bot.chat_id)) == 1
        assert not pool.tracking.tracked("12")
        runtime.analyze_symbol.assert_not_called()

        def advance(n, low, high):
            start = NOW + n * 300000
            clock[0] = start + 300000
            pool.tracking.advance_tracking(BTC, [
                SimpleNamespace(time=start, low=low, high=high, open=(low+high)/2, close=(low+high)/2)
            ])
            return pool.tracking.tracked(bot.chat_id)[0]

        e, sl, t1, t2, t3 = (plan[k] for k in ("entry", "stop_loss", "tp1", "tp2", "tp3"))
        middle = (e + t1) / 2
        assert advance(1, (e + sl) / 2, middle)[2] == "ACTIVE"
        if ending == "TP3":
            first = advance(2, middle, t1)[3]
            assert first["tps_hit"] == [1] and first["trailing_stop"] == sl
            second = advance(3, middle, t2)[3]
            assert second["tps_hit"] == [1, 2] and second["trailing_stop"] == e
            closed = advance(4, middle, t3)
        else:
            closed = advance(2, sl, middle)
        assert closed[2] == "CLOSED" and closed[3]["status"] == ending
        bot._deliver_notifications()
        sent = bot._api.call_count
        assert sent >= 2
        bot._deliver_notifications()
        assert bot._api.call_count == sent
        assert "BTC" in bot.execute_command("/gecmis")
        reloaded = OpportunityPool(root, auto_persist=False, live_smc_only=True)
        try:
            assert reloaded.tracking.tracked(bot.chat_id)[0][3]["status"] == ending
            assert not reloaded.tracking.pending_notifications(bot.chat_id)
        finally:
            reloaded.stop()
    finally:
        queue.close()
        pool.stop()


def test_motor_points_can_rank_close_plans_without_altering_geometry(tmp_path, monkeypatch):
    import time

    monkeypatch.setattr(time, "time", lambda: NOW / 1000)
    monkeypatch.setattr(Config, "KILLZONE_ENABLED", False)
    data, smc = native_example()
    plan = SMCModelSuite().analyze(data, smc_result=smc)["selected"]
    plan = {**plan, "strength": 75, "smc_base_quality": 75}
    other = {**plan, "strength": 76}
    evidence = {}
    publish({"_smc_model_evidence": evidence}, "trend_pullback", "LONG", adx=30, slope_atr=1.5)
    supported = dict(plan)
    apply_support_to_smc(supported, evidence)
    assert supported["strength"] > other["strength"]
    for k in ("entry", "stop_loss", "tp1", "tp2", "tp3", "direction", "estimated_net_rr"):
        assert plan[k] == supported[k]
    for label, btc_plan, expected in [("neutral", plan, ETH), ("supported", supported, BTC)]:
        pool = OpportunityPool(tmp_path / label, auto_persist=False, live_smc_only=True)
        try:
            assert pool.publish_cycle(1, [candidate(btc_plan, BTC, NOW), candidate(other, ETH, NOW)])
            assert pool.get_best_setups(limit=1)[0].symbol == expected
        finally:
            pool.stop()


def test_failed_relative_strength_does_not_block_smc(monkeypatch):
    from shared import specialist_metrics

    monkeypatch.setattr(Config, "KILLZONE_ENABLED", False)
    data, smc = native_example()
    suite = SMCModelSuite()
    baseline = suite.analyze(data, smc_result=smc)["selected"]

    def fail(_):
        raise ArithmeticError("fixture: optional source failure")

    monkeypatch.setattr(specialist_metrics, "analyze_relative_strength", fail)
    result = suite.analyze(data, smc_result=smc)
    assert result["smc_advisory"]["relative_strength"]["state"] == "ERROR"
    selected = result["selected"]
    for key in ("strategy_id", "direction", "entry", "stop_loss", "tp1", "tp2", "tp3", "estimated_net_rr"):
        assert selected[key] == baseline[key]
    assert "relative_strength" not in selected["smc_supporting_motors"]


def test_support_policy_revalidates_pool_offers_without_removing_existing_follow(tmp_path, monkeypatch):
    import time

    from strategies.smc.models import trend

    monkeypatch.setattr(time, "time", lambda: NOW / 1000)
    monkeypatch.setattr(Config, "KILLZONE_ENABLED", False)
    monkeypatch.setattr(Config, "SMC_MOTOR_REQUIRE_SUPPORT", False)
    monkeypatch.setattr(trend, "analyze_evidence", lambda *_: None)
    pool = OpportunityPool(tmp_path, auto_persist=False, live_smc_only=True)
    try:
        data, smc = native_example()
        legacy = SMCModelSuite().analyze(data, smc_result=smc)["selected"]
        assert legacy["smc_motor_support_verified"] is False
        assert pool.publish_cycle(1, [candidate(legacy, BTC, NOW)])
        assert pool.follow_best("11", 1)
        assert pool.tracking.tracked("11")[0][2] == "WAITING"

        monkeypatch.setattr(Config, "SMC_MOTOR_REQUIRE_SUPPORT", True)
        assert not pool.get_best_setups()
        assert not pool.follow_best("22", 1)
        assert pool.tracking.tracked("11")[0][2] == "WAITING"

        monkeypatch.setattr(trend, "analyze_evidence", lambda data: publish(
            data, "trend_pullback", "LONG", adx=32, slope_atr=1.4))
        data, smc = native_example()
        supported = SMCModelSuite().analyze(data, smc_result=smc)["selected"]
        assert supported["smc_motor_support_verified"] is True
        assert pool.publish_cycle(2, [candidate(supported, BTC, NOW + 1)])
        assert pool.get_best_setups()[0].smc_motor_support_verified is True
        assert pool.tracking.tracked("11")[0][2] == "WAITING"

        # Losing the same-side support in a newer scan stops new follows,
        # while the setup previously accepted into tracking remains intact.
        assert pool.publish_cycle(3, [dict(symbol=BTC, cutoff=NOW + 2,
                                          observed=NOW + 2, setup=None, broken=[],
                                          blocked_strategies=["smc"])])
        assert not pool.get_best_setups()
        assert not pool.follow_best("22", 1)
        assert pool.tracking.tracked("11")[0][2] == "WAITING"
    finally:
        pool.stop()


def test_graduated_policy_revalidates_prior_scale_offers_only(tmp_path, monkeypatch):
    import time

    from strategies.smc.models import trend

    monkeypatch.setattr(time, "time", lambda: NOW / 1000)
    monkeypatch.setattr(Config, "KILLZONE_ENABLED", False)
    monkeypatch.setattr(Config, "SMC_MOTOR_REQUIRE_SUPPORT", True)
    monkeypatch.setattr(Config, "SMC_MOTOR_CONFLICT_WAIT", True)
    monkeypatch.setattr(Config, "SMC_MOTOR_GRADUATED_SCORE", False)
    monkeypatch.setattr(trend, "analyze_evidence", lambda data: publish(
        data, "trend_pullback", "LONG", adx=30, slope_atr=1.4))
    pool = OpportunityPool(tmp_path, auto_persist=False, live_smc_only=True)
    lab = SMCModelSuite()

    def plan():
        data, smc = native_example()
        return lab.analyze(data, smc_result=smc)["selected"]

    try:
        previous = plan()
        assert previous["smc_motor_support_verified"] and not previous["smc_motor_graduated_verified"]
        assert pool.publish_cycle(1, [candidate(previous, BTC, NOW)])
        assert pool.follow_best("11", 1)
        monkeypatch.setattr(Config, "SMC_MOTOR_GRADUATED_SCORE", True)
        assert not pool.get_best_setups()
        assert not pool.follow_best("22", 1)
        assert pool.tracking.tracked("11")[0][2] == "WAITING"
        assert pool.publish_cycle(2, [candidate(plan(), BTC, NOW + 1)])
        assert pool.get_best_setups()[0].smc_motor_graduated_verified
    finally:
        pool.stop()
