import time

from telegram_command_service import (
    TelegramCommandService,
    is_recognized_command,
    normalize_command,
    split_message,
    format_daily_signal_report,
    _format_telegram_card,
)


def test_normalize_plain_and_addressed_commands():
    assert normalize_command("  BTC   ") == "BTC"
    assert normalize_command("/help@Oakmontincbot") == "help"


def test_reply_http_failure_keeps_token_and_private_text_out_of_logs(monkeypatch, caplog):
    import requests
    service = TelegramCommandService(None, "private-test-token", "123")
    def fail(url, **kwargs):
        raise requests.ConnectionError(f"could not send {kwargs['json']['text']} to {url}")
    monkeypatch.setattr(service._reply_session, "post", fail)
    service._send_command_reply("private-test-message")
    assert "sendMessage failed" in caplog.text
    assert "private-test-token" not in caplog.text
    assert "private-test-message" not in caplog.text


def test_command_reply_retries_only_an_explicit_short_retry(monkeypatch):
    from unittest.mock import Mock
    from telegram_command_service import TelegramDeliveryError

    service = TelegramCommandService(None, "offline", "123")
    wait = Mock(return_value=False)
    monkeypatch.setattr(service.stop_flag, "wait", wait)
    api = Mock(side_effect=[TelegramDeliveryError("retry", 1), {"message_id": 1}])
    monkeypatch.setattr(service, "_api", api)
    assert service._send_command_reply("ATLAS")
    wait.assert_called_once_with(1)
    assert api.call_count == 2
    api.reset_mock(side_effect=True)
    api.side_effect = TelegramDeliveryError("uncertain")
    assert not service._send_command_reply("ATLAS")
    assert api.call_count == 1


def test_recognizes_terminal_commands():
    for command in (
        "/BTC",
        "/ETH",
        "/tara",
        "/tara 20",
        "/setup BTC",
        "/havuz",
        "/gecmis",
        "/motorlar",
        "/veri",
        "/BTC@Oakmontincbot",
        "en iyi 5 işlem",
        "20 tara",
        "30 tara",
        "20 coin tara",
        "50 analiz et",
        "tüm piyasayı tara",
        "likidite BTC",
        "performans",
        "öğrenme",
        "yardım",
    ):
        assert is_recognized_command(command), command


def test_ignores_unrecognized_group_chat():
    assert not is_recognized_command("Günaydın herkes")
    assert not is_recognized_command("fiyat kaç olur?")
    assert not is_recognized_command("BTC")
    assert not is_recognized_command("ETH")
    assert not is_recognized_command("btc analiz eder misin")


def test_split_message_respects_telegram_limit():
    chunks = split_message(("satır\n" * 1200), limit=100)
    assert len(chunks) > 1
    assert all(len(chunk) <= 100 for chunk in chunks)


def test_service_requires_explicit_group_target():
    service = TelegramCommandService(object(), "token", "-100123")
    assert service.enabled
    service_without_chat = TelegramCommandService(object(), "token", "")
    assert not service_without_chat.enabled


def test_learning_report_uses_validation_metadata_and_latest_score_delta(monkeypatch):
    from threading import Lock
    from types import SimpleNamespace
    from atlas_runtime import AtlasRuntime
    from config import Config

    monkeypatch.setattr(Config, "LEARNING_OOS_REQUIRED", True)
    monkeypatch.setattr(Config, "LEARNING_OOS_MIN_SAMPLES", 10)
    runtime = AtlasRuntime.__new__(AtlasRuntime)
    runtime._lock = Lock()
    runtime._journal_lock = Lock()
    runtime._current_signal = {"symbol": "BTC/USDT:USDT", "learning_adjustment": 3}
    runtime.engine = SimpleNamespace(
        trade_journal=SimpleNamespace(manual_trade_performance=lambda: {}),
        learning=SimpleNamespace(stats={
            "source": "signal",
            "feed_meta": {"signal": 24},
            "meta": {"records_fed": 24, "oos_records": 8, "oos_passed_buckets": 0},
            "index": {"exact": {"example": {"total": 4, "weight": 1.0}}},
        }),
    )
    service = TelegramCommandService(runtime, "offline", "123")

    report = service.handle_learning()
    assert "Setup grubu (tam eşleşme): 1" in report
    assert "BTC/USDT · +3 puan" in report
    assert "doğrulama · zorunlu" in report
    assert "8 kayıt · Grup başına en az 10" in report
    assert "geçen grup (tüm eşleşme düzeyleri) · 0" in report

    runtime._current_signal = None
    runtime.engine.learning.stats.clear()

    report = service.handle_learning()
    assert "öğrenme düzeltmesi · veri yok" in report
    assert "örneklemi · henüz hesaplanmadı" in report


def test_mevcut_daily_report_uses_turkey_local_day_and_net_r():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Europe/Istanbul")
    now = datetime(2026, 11, 16, 1, 0, tzinfo=tz)
    stamp = int(datetime(2026, 11, 16, 0, 10, tzinfo=tz).timestamp() * 1000)
    previous_day = int(datetime(2026, 11, 15, 23, 50, tzinfo=tz).timestamp() * 1000)
    rows = [
        {"signal_id": "A1", "symbol": "BTC/USDT", "direction": "LONG", "opened_at": stamp,
         "status": "PENDING", "entry_reached": True, "realized_r": 0.0},
        {"signal_id": "A2", "symbol": "ETH/USDT", "direction": "SHORT", "opened_at": stamp,
         "status": "TP1", "entry_reached": True, "realized_r": 0.5},
        {"signal_id": "A3", "symbol": "SOL/USDT", "direction": "LONG", "opened_at": stamp,
         "status": "SL", "entry_reached": True, "realized_r": -1.0},
        {"signal_id": "A4", "symbol": "XRP/USDT", "direction": "SHORT", "opened_at": stamp,
         "status": "EXPIRED", "entry_reached": False, "realized_r": 0.0},
        {"signal_id": "A5", "symbol": "ADA/USDT", "direction": "LONG", "opened_at": stamp,
         "status": "PENDING", "entry_reached": True, "entry_tracking_source": "market_reference",
         "realized_r": 0.0},
        {"signal_id": "OLD", "symbol": "OLD/USDT", "direction": "LONG", "opened_at": previous_day,
         "status": "TP3", "entry_reached": True, "realized_r": 2.0},
    ]

    report = format_daily_signal_report(rows, now=now)
    assert "Bugünkü setup + önceki günlerden açık: 5" in report
    assert "Giriş seviyesi mumda görüldü: 3" in report
    assert "MARKET referansı (fill teyitsiz): 1" in report
    assert "Giriş olmadı (süresi doldu): 1" in report
    assert "Net: -0.50R" in report
    assert "OLD/USDT" not in report
    assert "XRP/USDT" in report
    assert "Giriş seviyesi görülmedi" in report


def test_telegram_card_is_compact_and_keeps_trade_levels():
    card = {
        "symbol": "BTC/USDT:USDT", "direction": "LONG",
        "decision_action": "EXECUTE", "entry_type": "LIMIT",
        "entry": 100.0, "stop_loss": 99.0,
        "tp_levels": [101.0, 102.0, 103.0],
        "net_rr": 1.25, "strategy": "SMC",
        "setup_thesis": "Uzun teknik açıklama",
        "supporting_evidence": ["çok fazla kanıt"],
    }
    text = _format_telegram_card(card)
    assert "BTC/USDT — LONG" in text
    assert "Strateji: SMC" in text
    assert "Giriş (LIMIT): 100" in text
    assert "SL: 99" in text
    assert "TP3: 103" in text
    assert "Net RR: +1.25R" in text
    assert "Risk/Getiri" not in text
    assert "SETUP GEREKÇESİ" not in text
    assert "Uzun teknik açıklama" not in text
    assert "LIMIT giriş bekleniyor" in text


def test_recognizes_mevcut_command():
    assert is_recognized_command("/mevcut@Oakmontincbot")


def test_recognizes_cached_best_five_command():
    assert is_recognized_command("/eniyi5")
    assert is_recognized_command("/eniyi5@Oakmontincbot")



def test_telegram_service_queues_fresh_commands_without_blocking_poll(monkeypatch):
    service = TelegramCommandService(object(), "token", "-100123")
    called = []
    api_calls = []
    monkeypatch.setattr("telegram_command_service.is_recognized_command", lambda command: True)
    monkeypatch.setattr(service, "execute_command", lambda command: called.append(command) or "ok")
    monkeypatch.setattr(service, "_api", lambda *args, **kwargs: api_calls.append((args, kwargs)))

    service._handle_update({
        "update_id": 11,
        "message": {
            "date": int(time.time()),
            "text": "/BTC",
            "chat": {"id": -100123},
            "from": {"is_bot": False},
        },
    })

    queued_command, label = service._command_queue.get_nowait()
    service._command_queue.task_done()
    assert queued_command == "/BTC"
    assert label == "BTC"
    assert called == []
    assert api_calls == []  # only the final command result is sent


def test_telegram_service_ignores_queued_stale_analysis_commands(monkeypatch):
    service = TelegramCommandService(object(), "token", "-100123")
    called = []
    monkeypatch.setattr(service, "execute_command", lambda command: called.append(command) or "ok")
    monkeypatch.setattr(service, "_api", lambda *args, **kwargs: None)

    service._handle_update({
        "update_id": 10,
        "message": {
            "date": int(time.time()) - 1200,
            "text": "/BTC",
            "chat": {"id": -100123},
            "from": {"is_bot": False},
        },
    })

    assert called == []


def test_runtime_signal_tracking_is_opt_in_by_default():
    import inspect
    from atlas_runtime import AtlasRuntime

    parameter = inspect.signature(AtlasRuntime.analyze_symbol).parameters["track_signal"]
    assert parameter.default is False



def test_telegram_card_omits_verbose_evidence_details():
    card = {
        "symbol": "ETH/USDT:USDT", "direction": "SHORT",
        "decision_action": "EXECUTE_WITH_CAUTION", "entry_type": "MARKET",
        "entry": 3420.0, "stop_loss": 3455.0,
        "tp_levels": [3385.0, 3350.0, 3310.0],
        "net_rr": 2.1, "strategy_id": "orderflow_momentum",
        "setup_thesis": "Satıcı baskısı devam ediyor",
        "supporting_evidence": ["CVD negatif", "Agresif satış işlemleri"],
        "opposing_evidence": ["Yakın destek bölgesi"],
    }
    message = _format_telegram_card(card)
    assert "Strateji: ORDERFLOW MOMENTUM" in message
    assert "Net RR: +2.10R" in message
    assert "CVD negatif" not in message
    assert "DİKKAT" not in message
    assert "Karşı kanıt" not in message
    assert "borsaya emir gönderilmedi" in message


def test_mevcut_report_shows_levels_strategy_and_tp_progress():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Europe/Istanbul")
    now = datetime(2026, 11, 16, 12, 0, tzinfo=tz)
    stamp = int(now.timestamp() * 1000)
    rows = [{
        "signal_id": "ATL-20261116-000001",
        "symbol": "BTC/USDT:USDT",
        "direction": "LONG",
        "opened_at": stamp,
        "status": "PENDING",
        "entry_reached": True,
        "entry_tracking_source": "closed_ohlc",
        "entry": 96250.0,
        "stop_loss": 95700.0,
        "tp1": 96800.0,
        "tp2": 97350.0,
        "tp3": 98000.0,
        "tps_hit": [1],
        "realized_r": 0.5,
        "payload": {"strategy": "SMC"},
    }]
    report = format_daily_signal_report(rows, now=now)
    assert "AKTİF İŞLEMLER (1)" in report
    assert "Strateji: SMC" in report
    assert "Giriş: 96,250" in report
    assert "Stop Loss: 95,700" in report
    assert "TP1: 96,800" in report
    assert "TP1 ALINDI  |  TP2/TP3 TAKİPTE" in report
    assert "Gerçekleşen kısmi getiri (brüt): +0.50R" in report
    assert "Net: +0.00R" in report


def test_price_formatter_preserves_small_coin_precision():
    from telegram_command_service import _format_price
    assert _format_price(0.00001234) == "0.00001234"


def test_daily_report_keeps_previous_day_open_setups_visible():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Europe/Istanbul")
    now = datetime(2026, 11, 18, 12, 0, tzinfo=tz)
    opened = int(datetime(2026, 11, 17, 21, 0, tzinfo=tz).timestamp() * 1000)
    report = format_daily_signal_report([{
        "signal_id": "OLD-OPEN",
        "symbol": "BTC/USDT:USDT",
        "direction": "LONG",
        "opened_at": opened,
        "status": "PENDING",
        "entry_reached": True,
        "entry": 100.0,
        "stop_loss": 98.0,
        "tp1": 102.0,
        "tp2": 104.0,
        "tp3": 106.0,
        "tps_hit": [1],
        "trailing_stop": 100.0,
        "realized_r": 0.5,
    }], now=now)
    assert "BTC/USDT" in report
    assert "TP1 ALINDI" in report
    assert "Koruma stopu: 100" in report


def test_takip_shows_tp_progress_and_recent_stop_result():
    class Runtime:
        def signal_outcomes(self, **kwargs):
            return [
                {
                    "signal_id": "OPEN-1", "symbol": "BTC/USDT:USDT",
                    "direction": "LONG", "status": "PENDING",
                    "opened_at": 1_800_000_000_000, "entry": 100.0,
                    "stop_loss": 98.0, "tp1": 102.0, "tp2": 104.0,
                    "tp3": 106.0, "tps_hit": [1], "trailing_stop": 100.0,
                    "realized_r": 0.5, "payload": {"strategy": "SMC"},
                },
                {
                    "signal_id": "CLOSED-1", "symbol": "ETH/USDT:USDT",
                    "direction": "SHORT", "status": "SL",
                    "opened_at": 1_799_000_000_000, "resolved_at": 1_799_100_000_000,
                    "entry": 200.0, "stop_loss": 202.0, "tp1": 198.0,
                    "tp2": 196.0, "tp3": 194.0, "tps_hit": [1],
                    "trailing_stop": 200.0, "realized_r": 0.3,
                    "payload": {"strategy": "Order Flow"},
                },
            ]

    service = TelegramCommandService(Runtime(), "token", "chat")
    message = service.handle_takip()
    assert "Açık: 1 | Son kapanan: 1" in message
    assert "TP1 ALINDI" in message
    assert "Koruma stopu: 100" in message
    assert "Sonuç: SL" in message
    assert "Net sonuç: +0.30R" in message


def test_setuplar_reads_validated_pool_not_recent_analyses(monkeypatch):
    from types import SimpleNamespace
    import telegram_command_service as telegram_module

    candidate = SimpleNamespace(
        symbol="BTC/USDT:USDT", direction="LONG", strategy_name="SMC",
        entry_price=100.0, stop_loss=98.0, tp1=102.0, tp2=104.0,
        tp3=106.0, net_rr_after_costs=2.1, status="VALIDATED",
    )
    pool = SimpleNamespace(
        get_best_setups=lambda **kwargs: [candidate],
        get_active_setups=lambda: [],
    )
    monkeypatch.setattr(telegram_module, "get_opportunity_pool", lambda: pool)
    service = TelegramCommandService(SimpleNamespace(), "token", "chat")
    message = service.handle_setuplar()
    assert "BTC/USDT | LONG" in message
    assert "TP1: 102" in message
    assert "Durum: VALIDATED" in message


def test_mevcut_shows_signal_outcomes_without_mixing_pool_setups(monkeypatch):
    import telegram_command_service as telegram_module

    class Runtime:
        def signal_outcomes(self, **kwargs):
            return []

    def unexpected_pool_access():
        raise AssertionError("/mevcut must not read the opportunity pool")

    monkeypatch.setattr(telegram_module, "get_opportunity_pool", unexpected_pool_access)
    service = TelegramCommandService(Runtime(), "token", "chat")
    message = service.handle_mevcut()
    assert "ATLAS | BUGÜNÜN İŞLEM TAKİBİ" in message
    assert "Doğrulanmış havuz setup'ları" not in message


def test_takip_does_not_mix_untracked_pool_setups(monkeypatch):
    import telegram_command_service as telegram_module

    class Runtime:
        def signal_outcomes(self, **kwargs):
            return []

    def unexpected_pool_access():
        raise AssertionError("/takip must only read journal-tracked signals")

    monkeypatch.setattr(telegram_module, "get_opportunity_pool", unexpected_pool_access)
    message = TelegramCommandService(Runtime(), "token", "chat").handle_takip()
    assert "ATLAS | SİNYAL TAKİBİ" in message
    assert "Açık veya sonuçlanmış sinyal kaydı yok" in message
    assert "/islemler" in message

def test_setuplar_keeps_distinct_validated_setup_for_same_symbol_and_direction(monkeypatch):
    from types import SimpleNamespace
    import telegram_command_service as telegram_module

    candidate = SimpleNamespace(
        symbol="BTC/USDT:USDT", direction="LONG", strategy_name="SMC",
        entry_price=105.0, stop_loss=103.0, tp1=107.0, tp2=109.0,
        tp3=111.0, net_rr_after_costs=2.0, status="VALIDATED",
    )
    pool = SimpleNamespace(
        get_best_setups=lambda **kwargs: [candidate],
        get_active_setups=lambda: [],
    )
    monkeypatch.setattr(telegram_module, "get_opportunity_pool", lambda: pool)
    service = TelegramCommandService(SimpleNamespace(), "token", "chat")
    message = service.handle_setuplar()
    assert "BTC/USDT | LONG" in message
    assert "Giriş: 105" in message
    assert "TP3: 111" in message


def test_telegram_card_requires_three_ordered_targets():
    card = {
        "symbol": "BTC/USDT", "direction": "LONG",
        "decision_action": "EXECUTE", "entry_type": "MARKET",
        "entry": 100.0, "stop_loss": 99.0,
        "tp_levels": [101.0, 102.0],
        "net_rr": 2.0, "strategy": "SMC",
    }
    message = _format_telegram_card(card)
    assert "GEÇERLİ İŞLEM PLANI YOK" in message
    assert "TP1:" not in message
    assert "Giriş (MARKET)" not in message


def test_best_setups_output_includes_levels_per_displayed_plan(monkeypatch):
    from types import SimpleNamespace
    import telegram_command_service as telegram_module

    setup = SimpleNamespace(
        symbol="BTC/USDT:USDT", direction="LONG", strategy_name="SMC",
        setup_type="LIMIT", entry_price=100.0, stop_loss=98.0,
        tp1=102.0, tp2=104.0, tp3=106.0,
        rr_tp1=1.0, rr_tp2=2.0, rr_tp3=3.0,
        net_rr_after_costs=1.8, status="VALIDATED",
        created_at_ms=0, updated_at_ms=0,
    )
    pool = SimpleNamespace(
        prepare_best_reply=lambda chat, count, **options: ([setup], []),
        follow_best_reply=lambda chat, shown, requested_at: {setup.symbol: (None, None, True, "TRACKING_MUTED")},
    )
    monkeypatch.setattr(telegram_module, "get_opportunity_pool", lambda: pool)
    service = TelegramCommandService(object(), "token", "chat")
    message = service._format_best_setups(5)
    assert message.splitlines() == ["EN İYİ 5 SETUP", "1. BTC/USDT | LONG | SMC | +1.80R",
                                    "Giriş: 100.0 | Stop: 98.0", "TP1: 102.0 | TP2: 104.0 | TP3: 106.0",
                                    "Yeni setup takibe alınmadı. Bu sembolün takibi kapalı."]


def test_scan_status_contains_only_queue_and_market_status():
    class Runtime:
        def scan_status(self):
            return {
                "total": 300, "done": 77, "running": 1, "pending": 222,
                "failed": 0, "percent": 25.7, "workers_running": True,
                "inventory": {"symbol_count": 544, "ranking_source": "gateio_24h_quote_volume"},
                "strategy_telemetry": {"per_strategy": {"smc": {"setups": 99}}},
            }

    message = TelegramCommandService(Runtime(), "token", "chat").handle_scan_status()
    assert "77/300" in message
    assert "Gate.io" in message
    assert "24 saatlik USDT işlem hacmi" in message
    assert "SMC" not in message
    assert "/havuzdurum" in message


def test_pool_status_shows_only_persistent_pool_contents(monkeypatch):
    from types import SimpleNamespace
    import telegram_command_service as telegram_module

    pool = SimpleNamespace(
        get_stats=lambda: {"candidates": 3, "validated": 2, "active": 1, "history": 4},
        get_best_setups=lambda **kwargs: [],
    )
    monkeypatch.setattr(telegram_module, "get_opportunity_pool", lambda: pool)
    message = TelegramCommandService(SimpleNamespace(), "token", "chat").handle_pool_status()
    assert "ATLAS | FIRSAT HAVUZU" in message
    assert "Güncel giriş adayı: 2" in message
    assert "SMC" not in message
    assert "/islemler" in message


def test_statistics_shows_seven_strategy_funnel():
    class Runtime:
        def scan_status(self):
            return {
                "strategy_telemetry": {
                    "analyses": 10,
                    "raw_setups_generated": 7,
                    "common_filter_passed": 3,
                    "common_filter_rejected": 4,
                    "per_strategy": {"smc": {"setups": 2, "passed": 1, "rejected": 1}},
                }
            }

    message = TelegramCommandService(Runtime(), "token", "chat").handle_statistics()
    for name in (
        "SMC", "RELATIVE STRENGTH", "TREND PULLBACK",
        "ORDERFLOW MOMENTUM", "MEAN REVERSION",
        "LIQUIDATION CASCADE", "VOLATILITY BREAKOUT",
    ):
        assert name in message
    assert "ORTAK FİLTRE" in message

def test_performance_report_shows_cumulative_profit_loss_in_r():
    class Runtime:
        def signal_performance(self):
            return {
                "closed": 12, "wins": 7, "losses": 5, "winrate": 58.3,
                "positive_r": 8.25, "negative_r": -4.5, "net_r": 3.75,
                "profit_factor": 1.83, "tp1": 8, "tp2": 3, "tp3": 1, "sl": 5,
            }

        def manual_performance(self):
            return {
                "total": 4, "wins": 2, "losses": 2, "open": 1, "winrate": 50.0,
                "positive_r": 3.0, "negative_r": -2.0, "net_r": 1.0,
                "profit_factor": 1.5, "performance_basis": "mixed",
            }

        def strategy_performance(self):
            return {"smc": {
                "oos_trades": 3, "oos_expectancy_r": 0.25, "oos_profit_factor": 1.6,
                "oos_drawdown_r": 0.5, "oos_stop_before_tp1_pct": 33.33,
            }}

    message = TelegramCommandService(Runtime(), "token", "chat").handle_performance()
    assert "Toplam kazanç: +8.25R" in message
    assert "Toplam kayıp: -4.50R" in message
    assert "Net sonuç: +3.75R" in message
    assert "Toplam kazanç: +3.00R" in message
    assert "Net sonuç: +1.00R" in message
    assert "TL/USDT tutarı değildir" in message
    assert "3 işlem · ortalama net +0.25R · PF 1.60" in message
    assert "azami düşüş 0.50R · TP1 öncesi stop %33.3 · örneklem küçük" in message

def test_unfollowed_removed_setups_are_private(monkeypatch):
    from types import SimpleNamespace
    import telegram_command_service as telegram_module

    removed_setup = {
        "symbol": "AVAX/USDT:USDT",
        "direction": "LONG",
        "strategy_name": "smc",
        "status": "INVALIDATED",
        "invalidation_reason": "STRATEGY_STRUCTURE_BROKEN",
        "closed_at_ms": 3000,
    }
    pool = SimpleNamespace(
        tracking=SimpleNamespace(iter_tracked=lambda chat: []),
        get_best_setups=lambda **kwargs: [],
        get_active_setups=lambda: [],
        get_recent_history=lambda **kwargs: [removed_setup],
    )
    monkeypatch.setattr(telegram_module, "get_opportunity_pool", lambda: pool)

    class Runtime:
        def signal_outcomes(self, **kwargs):
            return []

    message = TelegramCommandService(Runtime(), "token", "chat").handle_islemler()
    assert "İŞLEMLERİM — 0" in message
    assert all(symbol not in message for symbol in ("BTC", "ETH", "SOL", "AVAX"))


def test_global_open_waiting_and_closed_do_not_subscribe_chat(monkeypatch):
    from types import SimpleNamespace
    import telegram_command_service as telegram_module

    pool = SimpleNamespace(
        tracking=SimpleNamespace(iter_tracked=lambda chat: []),
        get_best_setups=lambda **kwargs: [],
        get_active_setups=lambda: [],
    )
    monkeypatch.setattr(telegram_module, "get_opportunity_pool", lambda: pool)

    class Runtime:
        def signal_outcomes(self, **kwargs):
            return [
                {
                    "signal_id": "A1", "symbol": "BTC/USDT:USDT", "direction": "LONG",
                    "status": "PENDING", "entry_reached": True, "opened_at": 3000,
                    "entry": 100, "stop_loss": 99, "tp1": 102, "tp2": 103, "tp3": 104,
                    "payload": {"strategy": "smc"},
                },
                {
                    "signal_id": "A2", "symbol": "ETH/USDT:USDT", "direction": "SHORT",
                    "status": "PENDING", "entry_reached": False, "opened_at": 2000,
                    "entry": 100, "stop_loss": 101, "tp1": 98, "tp2": 97, "tp3": 96,
                    "payload": {"strategy": "orderflow_momentum"},
                },
                {
                    "signal_id": "A3", "symbol": "SOL/USDT:USDT", "direction": "SHORT",
                    "status": "SL", "entry_reached": True, "opened_at": 1000,
                    "resolved_at": 1500, "entry": 75, "stop_loss": 76,
                    "tp1": 74, "tp2": 73, "tp3": 72, "realized_r": -1.0,
                    "payload": {"strategy": "smc"},
                },
            ]

    message = TelegramCommandService(Runtime(), "token", "chat").handle_islemler()
    assert "İŞLEMLERİM — 0" in message
    assert all(symbol not in message for symbol in ("BTC", "ETH", "SOL", "AVAX"))


def test_retired_setup_commands_are_aliases_to_islemler():
    from telegram_commands import get_command_by_name

    for name in ("mevcut", "setuplar", "takip"):
        command = get_command_by_name(name)
        assert command is not None
        assert command.handler == "handle_islemler"

def test_liquidity_failure_hides_raw_traceback():
    from types import SimpleNamespace

    runtime = SimpleNamespace(
        current_symbol=lambda: "BTC/USDT",
        analyze_symbol=lambda *args, **kwargs: {"ok": False, "error": "Traceback SECRET"},
    )
    message = TelegramCommandService(runtime, "token", "chat").handle_liquidity("BTC")
    assert "Analiz tamamlanamadı" in message
    assert "Traceback SECRET" not in message



def test_unfollowed_invalidated_signal_is_private(monkeypatch):
    from types import SimpleNamespace
    import telegram_command_service as telegram_module

    pool = SimpleNamespace(
        tracking=SimpleNamespace(iter_tracked=lambda chat: []),
        get_best_setups=lambda **kwargs: [],
        get_active_setups=lambda: [],
        get_recent_history=lambda **kwargs: [],
    )
    monkeypatch.setattr(telegram_module, "get_opportunity_pool", lambda: pool)

    class Runtime:
        def signal_outcomes(self, **kwargs):
            return [{
                "signal_id": "OLD-AVAX",
                "symbol": "AVAX/USDT:USDT",
                "direction": "LONG",
                "status": "INVALIDATED",
                "entry_reached": False,
                "opened_at": 1000,
                "resolved_at": 2000,
                "invalidation_reason": "STRATEGY_STRUCTURE_BROKEN",
                "payload": {"strategy_id": "smc", "strategy": "SMC"},
            }]

    message = TelegramCommandService(Runtime(), "token", "chat").handle_islemler()
    assert "İŞLEMLERİM — 0" in message
    assert all(symbol not in message for symbol in ("BTC", "ETH", "SOL", "AVAX"))


def test_slow_symbol_analysis_does_not_block_telegram_command_worker(monkeypatch):
    import threading

    service = TelegramCommandService(object(), "token", "-100123")
    analysis_started = threading.Event()
    release_analysis = threading.Event()
    status_completed = threading.Event()
    replies = []

    def execute(command):
        if command.upper().startswith("/BTC"):
            analysis_started.set()
            assert release_analysis.wait(timeout=3)
            return "BTC analysis result"
        if command.lower().startswith("/durum"):
            status_completed.set()
            return "system status"
        raise AssertionError(command)

    monkeypatch.setattr(service, "execute_command", execute)
    monkeypatch.setattr(service, "_send_command_reply", replies.append)
    service._command_queue.put_nowait(("/BTC", "BTC"))
    service._command_queue.put_nowait(("/durum", "durum"))

    worker = threading.Thread(target=service._command_worker_loop, daemon=True)
    worker.start()
    try:
        assert analysis_started.wait(timeout=2)
        assert status_completed.wait(timeout=2), "status command was blocked by BTC analysis"
    finally:
        release_analysis.set()
        service.stop_flag.set()
        worker.join(timeout=2)
        with service._analysis_lock:
            analysis_threads = list(service._analysis_threads.values())
        for thread in analysis_threads:
            thread.join(timeout=2)

    assert "system status" in replies
    assert "BTC analysis result" in replies


def test_status_uses_actual_command_polling_thread_not_legacy_config(monkeypatch):
    import threading
    from atlas_runtime import AtlasRuntime
    from config import Config

    service = TelegramCommandService(object(), "token", "-100123")
    service._thread = threading.current_thread()

    runtime = object.__new__(AtlasRuntime)
    runtime._telegram_service = service
    runtime._current_signal = None
    runtime._error = None

    # The headless VPS intentionally disables the legacy Telegram poller.
    monkeypatch.setattr(Config, "TELEGRAM_POLLING_ENABLED", False, raising=False)
    monkeypatch.setattr(Config, "TELEGRAM_BOT_TOKEN", "token", raising=False)

    status = runtime.telegram_status()
    assert status["polling_enabled"] is True
    assert status["service_running"] is True

    service.stop_flag.set()
    status = runtime.telegram_status()
    assert status["polling_enabled"] is False
    assert status["service_running"] is False


def test_trade_report_separates_today_history_and_preserves_cards(monkeypatch):
    import time
    from types import SimpleNamespace
    import telegram_command_service as telegram

    base = dict(direction="SHORT", entry=100, stop_loss=110, tp1=90, tp2=80, tp3=70)
    now = int(time.time() * 1000)
    rows = [
        ("AXIS", 1, "CLOSED", dict(base, status="SL", resolved_at=now, realized_r=-1)),
        ("OLD", 1, "CLOSED", dict(base, status="TP3", resolved_at=now-86400000, realized_r=2)),
        ("LAB", 1, "CLOSED", dict(base, status="SL", resolved_at=now, realized_r=-1)),
        ("CAP", 1, "AMBIGUOUS", dict(base, manual_review=True, ambiguity_reason="Eksik mum",
                                     entry_reached=True, entry_reached_at=now)),
        ("BNB/USDT:USDT", 1, "ACTIVE", dict(base, open_r=0.5, tps_hit=[1], trailing_stop=100,
                                           partial_weights=[0.5, 0.3, 0.2])),
        ("ELSA", 1, "WAITING", base),
    ]
    tracking = SimpleNamespace(iter_tracked=lambda _: rows)
    monkeypatch.setattr(telegram, "get_opportunity_pool", lambda: SimpleNamespace(
        tracking=tracking, get_recent_history=lambda limit: []))
    report = TelegramCommandService(None, "offline", "chat").handle_islemler()
    sections = ["İŞLEMLERİM — 5", "AÇIK İŞLEMLER (1)", "GİRİŞ BEKLEYENLER (1)", "DOĞRULAMA BEKLİYOR (1)",
                "BUGÜN KAPANANLAR (2)", "Tüm dönem · kapanan işlemler", "Kapanan: 3"]
    assert [report.index(s) for s in sections] == sorted(report.index(s) for s in sections)
    assert report.index("OLD") > report.index("Önceki günlerde kapanan TP işlemleri (1/1)")
    assert "OLD · SHORT · TP3 alındı · +2.00R" in report and "Kalıcı inceleme" in report
    assert "1 açık · 1 giriş bekliyor · 1 doğrulanıyor" in report
    assert "BNB/USDT · SHORT\n✓ TP1 alındı · Açık kalan %50" in report
    assert "Güncel stop: 100.0\nİlk stop: 110.0" in report
    assert "✓ TP1: 90.0\n○ TP2: 80.0\n○ TP3: 70.0" in report
    assert "0 kâr · 2 zarar · Net -2.00R" in report
    for block in report.split("\n\n"):
        if "Giriş:" in block:
            assert any(block in chunk for chunk in split_message(report, limit=250))


def test_trade_report_keeps_archived_entered_position_visible(monkeypatch):
    from types import SimpleNamespace
    import telegram_command_service as telegram

    active = dict(direction="SHORT", entry=100, stop_loss=110, tp1=90, tp2=80, tp3=70)
    archived = dict(active, entry_reached=True, entry_reached_at=1000, resolved_at=2000,
                    status="UNVERIFIED", tps_hit=[1], ambiguity_reason="Alt mum geçmişi eksik")
    rows = [
        ("BNB/USDT:USDT", 2, "WAITING", active),
        ("BNB/USDT:USDT", 1, "UNVERIFIED", archived),
        ("OTHER/USDT:USDT", 1, "UNVERIFIED", dict(active, resolved_at=2000)),
    ]
    tracking = SimpleNamespace(iter_tracked=lambda _: rows)
    monkeypatch.setattr(telegram, "get_opportunity_pool", lambda: SimpleNamespace(tracking=tracking))

    report = TelegramCommandService(None, "offline", "chat").execute_command("/islemler")
    assert "0 açık · 1 giriş bekliyor · 0 doğrulanıyor" in report
    assert "DOĞRULANAMAYAN İŞLEMLER (1)\nBNB/USDT · SHORT · TP1 alındı" in report
    assert "Takip durdu · Çıkış teyit edilemedi\nAlt mum geçmişi eksik" in report
    assert "OTHER" not in report
    assert "Açık sinyal PnL" not in report


def test_partial_targets_survive_stop_and_midnight_in_both_reports(monkeypatch):
    import time
    from types import SimpleNamespace
    import telegram_command_service as telegram

    yesterday = int(time.time()*1000) - 86400000
    base = dict(direction="LONG", strategy="SMC", opened_at=yesterday-900000)
    rows = [
        ("OPEN", 1, "ACTIVE", dict(base, tps_hit=[1], status="PENDING")),
        ("EXIT", 1, "CLOSED", dict(base, tps_hit=[1, 2], status="SL", resolved_at=yesterday, realized_r=0.6)),
        ("OTHER", 1, "CLOSED", dict(base, status="SL", resolved_at=yesterday, realized_r=0.1)),
    ]
    tracking = SimpleNamespace(iter_tracked=lambda _: rows)
    monkeypatch.setattr(telegram, "get_opportunity_pool", lambda: SimpleNamespace(
        tracking=tracking, get_recent_history=lambda limit: []))
    service = TelegramCommandService(None, "offline", "chat")
    report = service.handle_islemler()
    assert "OPEN · LONG\n✓ TP1 alındı" in report
    assert "EXIT · LONG · TP1, TP2 alındı · Stop · +0.60R" in report
    assert "OTHER" not in report
    assert "TP1, TP2 alındı · Stop" in service.handle_history()


def test_streamed_history_keeps_recent_targets_and_full_totals(monkeypatch):
    from types import SimpleNamespace
    import telegram_command_service as telegram

    def records(chat):
        for i in range(30):
            yield f"TEST{i}/USDT", 1, "CLOSED", dict(status="TP3", realized_r=1, resolved_at=(i+1)*1000,
                                                      opened_at=1, direction="LONG", strategy="SMC")
    monkeypatch.setattr(telegram, "get_opportunity_pool", lambda: SimpleNamespace(
        tracking=SimpleNamespace(iter_tracked=records), get_recent_history=lambda limit: []))
    service = TelegramCommandService(None, "offline", "chat")
    positions = service.handle_islemler()
    assert "(10/30)" in positions and "Kapanan: 30 | Kazanan: 30" in positions
    assert "TEST20 ·" in positions and "TEST19 ·" not in positions
    history = service.handle_history()
    assert "TEST15 |" in history and "TEST14 |" not in history


def test_notifications_run_while_polling_has_no_updates(monkeypatch):
    import threading

    service = TelegramCommandService(None, "offline", "chat")
    delivered = threading.Event()
    monkeypatch.setattr(service, "_fetch_bot_info", lambda: None)
    monkeypatch.setattr(service, "_poll_loop", service.stop_flag.wait)
    monkeypatch.setattr(service, "_deliver_notifications", delivered.set)
    try:
        assert service.start()
        assert delivered.wait(2)
    finally:
        assert service.stop(timeout=3)


def test_market_opportunity_check_does_not_hold_up_trade_report(monkeypatch):
    import threading

    bot = TelegramCommandService(None, "offline", "chat")
    started, release, reported = threading.Event(), threading.Event(), threading.Event()

    def execute(command):
        if command == "/eniyi10":
            started.set()
            release.wait(3)
        elif command == "/islemler":
            reported.set()

    monkeypatch.setattr(bot, "_command_and_reply", execute)
    worker = threading.Thread(target=bot._command_worker_loop)
    worker.start()
    try:
        bot._command_queue.put_nowait(("/eniyi10", "eniyi10"))
        assert started.wait(1)
        bot._command_queue.put_nowait(("/islemler", "islemler"))
        assert reported.wait(1)
    finally:
        release.set()
        bot.stop_flag.set()
        worker.join(2)


def test_polling_reconnect_preserves_first_fresh_command_and_offset(monkeypatch):
    import requests
    service = TelegramCommandService(None, "offline", "123")
    calls = []
    def poll(method, payload, timeout):
        calls.append(dict(payload))
        if len(calls) == 1:
            raise requests.ConnectionError()
        if len(calls) == 2:
            return [{"update_id":18,"message":{"chat":{"id":"123"},"text":"/islemler","date":int(time.time())}}]
        service.stop_flag.set()
        return []
    monkeypatch.setattr(service, "_api", poll)
    monkeypatch.setattr(service.stop_flag, "wait", lambda delay: None)
    service._poll_loop()
    assert service._command_queue.get_nowait()[0] == "/islemler"
    assert calls[2]["offset"] == 19 and "offset" not in calls[0]


def test_queue_saturation_does_not_send_from_polling_thread(monkeypatch):
    import queue
    service = TelegramCommandService(None, "offline", "123")
    service._command_queue = queue.Queue(maxsize=1)
    service._command_queue.put_nowait(("/durum", "durum"))
    monkeypatch.setattr(service,"_api",lambda *a,**kw: (_ for _ in ()).throw(AssertionError("network on poller")))
    service._handle_update({"message":{"chat":{"id":"123"},"date":int(time.time()),"text":"/tara"}})
    assert service._queue_overflow.is_set()
    assert service._analysis_symbol_for_command("/likidite BTC") == "BTC"


def test_killzone_card_shows_limit_invalidation_direction_and_exact_level():
    from telegram_command_service import _killzone_card_lines

    context = {"model": "Session Reversal", "break_price": 0.015234}
    for direction, side in (("LONG", "altında"), ("SHORT", "üstünde")):
        line = _killzone_card_lines(context, direction)[-1]
        assert "0.015234" in line and side in line
    assert all("iptal" not in line for line in _killzone_card_lines({"model": "Legacy"}, "LONG"))


def test_islemler_separates_modeled_cost_from_gate_cost(monkeypatch):
    import time
    from types import SimpleNamespace
    import telegram_command_service as telegram

    row = dict(direction="SHORT", status="SL", entry=1.00, stop_loss=1.01,
               realized_r=-1.07, gross_realized_r=-1, execution_cost_rr=.07,
               fee_rr=.05, spread_slippage_rr=.02, resolved_at=int(time.time() * 1000))
    tracking = SimpleNamespace(iter_tracked=lambda _: [("ERA/USDT:USDT", 1, "CLOSED", row)])
    monkeypatch.setattr(telegram, "get_opportunity_pool", lambda: SimpleNamespace(tracking=tracking))
    report = TelegramCommandService(None, "offline", "chat").handle_islemler()
    assert "Tahmini sinyal neti: -1.07R · Brüt: -1.00R" in report
    assert "komisyon 0.050R + spread/kayma 0.020R" in report
    assert "Gate komisyonu ve fonlama bu sinyal kaydında doğrulanmadı." in report
