"""Telegram displays evaluated SMC votes without changing selection or following."""

from unittest.mock import MagicMock

import pytest

import opportunity_pool
from config import Config
from opportunity_pool import OpportunityPool
from strategy_lab import SMCModelSuite
from telegram_command_service import TelegramCommandService, _format_telegram_card
from telegram_motors import motor_score_lines
from tests.test_smc_command_lifecycle import BTC, NOW, candidate
from tests.test_smc_live_family import native_example
from utils.signal_card import build_selected_strategy_card


def votes(support=6.2, opposition=9.1):
    return {
        "direction": "LONG", "support": support, "opposition": opposition,
        "votes": [
            {"motor": "trend_pullback", "direction": "LONG", "score": support},
            {"motor": "relative_strength", "direction": "SHORT", "score": opposition},
        ],
    }


@pytest.mark.parametrize(("status", "reason", "support"), [
    ("WAIT_NO_MOTOR_SUPPORT", "SMC yönünü destekleyen alt motor yok.", 0),
    ("WAIT_MOTOR_CONFLICT", "Karşı motor puanı", 5.9876),
])
def test_wait_cards_include_real_reason_and_decimal_scores(status, reason, support):
    c = build_selected_strategy_card({"symbol": BTC, "strategy_lab": {"selected": None,
        "diagnostics": {"strategies": [{"strategy_id": "smc", "status": status,
            "smc_motor_conflict": votes(support, 10)}]}}})
    reply = _format_telegram_card(c)
    assert c["decision_action"] == "SKIP"
    assert reason in reply and "Karar: BEKLE" in reply
    assert f"LONG destek {str(support).replace('.', ',')}/10" in reply
    assert "SHORT karşı 10/10" in reply


def test_symbol_motor_command_only_reads_the_cached_report():
    runtime = MagicMock()
    plan = {"smc_motor_conflict": votes()}
    runtime.latest_analysis.return_value = {"strategy_lab": {"selected": plan,
        "smc_advisory": {"orderflow_momentum": {"state": "ERROR"}, "mean_reversion": {"state": "AVAILABLE"}}},
        "analysis": {"mtf": {"daily": "BEARISH", "weekly": "BEARISH"}}}
    bot = TelegramCommandService(runtime, "offline", "11")
    reply = bot.execute_command("/motorlar@AtlasBot BTC")
    assert "Trend Pullback: LONG 6,2/10" in reply
    assert "Relative Strength: SHORT 9,1/10" in reply
    assert "Orderflow Momentum: motor hatası" in reply
    assert "Mean Reversion: puan yok" in reply
    assert "karşı puana dahil değil): Günlük SHORT · Haftalık SHORT" in reply
    runtime.latest_analysis.assert_called_once_with("BTC")
    runtime.analyze_symbol.assert_not_called()
    runtime.track_requested_result.assert_not_called()
    assert "/motorlar [symbol]" in bot.execute_command("/yardim")
    runtime.latest_analysis.return_value = None
    assert "Önce /analiz AVAX kullan." in bot.execute_command("/motorlar AVAX")
    assert "KULLANIM" in bot.execute_command("/motorlar not a symbol")


def test_pool_and_tracking_keep_setup_time_motor_scores(tmp_path, monkeypatch):
    import time

    monkeypatch.setattr(time, "time", lambda: NOW / 1000)
    monkeypatch.setattr(Config, "KILLZONE_ENABLED", False)
    pool = OpportunityPool(tmp_path, auto_persist=False, live_smc_only=True)
    monkeypatch.setattr(opportunity_pool, "_pool_instance", pool)
    runtime = MagicMock()
    runtime.normalize_symbol.return_value = BTC
    runtime._opportunity_pool.return_value = pool
    bot = TelegramCommandService(runtime, "offline", "11")
    try:
        data, smc = native_example()
        result = SMCModelSuite().analyze(data, smc_result=smc)
        selected = result["selected"]
        assert selected["entry_type"] == "LIMIT"
        selected["smc_motor_conflict"] = votes()
        ledger = candidate(selected, BTC, NOW)
        assert pool.publish_cycle(1, [ledger])
        direct = _format_telegram_card(build_selected_strategy_card({"symbol": BTC, "strategy_lab": result}))
        assert "Trend Pullback: LONG 6,2/10" in direct
        assert "Trend Pullback: LONG 6,2/10" in bot.execute_command("/setup BTC")
        assert "SHORT karşı 9,1/10" in bot.execute_command("/havuz")
        assert not pool.tracking.tracked("11")
        assert pool.follow_best("11", 1)
        assert "Setup anındaki motor puanı: LONG destek 6,2/10" in bot.execute_command("/islemler")
        assert pool.tracking.tracked("11")[0][3]["smc_motor_conflict"] == votes()
        assert not motor_score_lines({})
    finally:
        pool.stop()
