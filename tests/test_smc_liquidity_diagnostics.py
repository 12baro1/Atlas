from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from strategies.smc.liquidity_diagnostics import liquidity_diagnostics
from telegram_command_service import TelegramCommandService
from timing import TF_PERIOD_MS

H4, M15 = TF_PERIOD_MS["4h"], TF_PERIOD_MS["15m"]


@pytest.fixture(params=["LONG", "SHORT"])
def snapshot(request):
    side = request.param
    mirror = lambda n: n if side == "LONG" else 200 - n

    def candle(time, wick, close):
        return SimpleNamespace(time=time, high=mirror(wick if side == "LONG" else 95),
                               low=mirror(95 if side == "LONG" else wick), close=mirror(close))

    h4 = [candle(i * H4, wick, 100)
          for i, wick in enumerate([102, 103, 112, 104, 102, 103, 108, 102, 103, 104])]
    m15 = [candle(10 * H4 - M15, 104, 100)]
    plan = {"strategy_id": "smc", "direction": side, "entry": 100,
            "stop_loss": mirror(96), "tp1": mirror(115)}
    return h4, m15, plan, mirror, candle


def test_unclosed_h4_is_ignored_and_closed_15m_touch_consumes_pivot(snapshot):
    h4, m15, plan, mirror, candle = snapshot
    h4.append(candle(10 * H4, 150, 140))  # Incomplete H4 must not supply a wick or a close.
    info = liquidity_diagnostics(h4, m15, plan)
    assert info == {"reference": mirror(102), "pivot": mirror(108),
                    "gross_r": 2.0, "state": "FOUND"}

    m15.append(candle(10 * H4, 108, 100))
    info = liquidity_diagnostics(h4, m15, plan)
    assert info["reference"] == mirror(102)
    assert info["pivot"] == mirror(112)
    assert info["gross_r"] == 3.0
    assert plan["tp1"] == mirror(115)


def test_pivot_must_be_ahead_of_entry_and_missing_tail_is_unknown(snapshot):
    h4, m15, plan, mirror, candle = snapshot
    plan["entry"] = mirror(109)
    assert liquidity_diagnostics(h4, m15, plan)["pivot"] == mirror(112)
    m15.append(candle(10 * H4 + M15, 107, 104))  # missing first 15m of this H4
    assert liquidity_diagnostics(h4, m15, plan)["state"] == "UNAVAILABLE"


def test_telegram_analiz_distinguishes_reference_and_pivot(snapshot):
    h4, m15, plan, mirror, _ = snapshot
    runtime = MagicMock()
    info = liquidity_diagnostics(h4, m15, plan)
    runtime.analyze_symbol.return_value = {
        "ok": True,
        "result": {"symbol": "SOL/USDT:USDT", "smc_liquidity_diagnostics": info},
    }
    output = TelegramCommandService(runtime, "token", "-100123").execute_command("/analiz SOL")
    assert f"eski tepe/dip referansı: {mirror(102)}" in output
    assert f"henüz dokunulmamış pivot: {mirror(108)} (+2.00R brüt, girişten; TP değil)" in output


def test_terminal_analysis_shows_same_diagnostic(snapshot):
    from atlas_tui import AtlasTUIApp

    h4, m15, plan, _, _ = snapshot
    info = liquidity_diagnostics(h4, m15, plan)
    output = AtlasTUIApp._format_strategy_report(None, {
        "result": {"symbol": "SOL/USDT:USDT", "smc_liquidity_diagnostics": info},
    })
    assert "4s eski tepe/dip referansı:" in output
    assert "(+2.00R brüt, girişten; TP değil)" in output
