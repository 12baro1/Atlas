import json
import time
from types import SimpleNamespace

import pytest

import telegram_command_service as telegram
from pool_store import PoolStore


def _seed(store, chat, symbol, *, stamp, revision=1, state="ACTIVE"):
    plan = dict(direction="SHORT", status="PENDING", entry=.04814, stop_loss=.04883,
                tp1=.04753, tp2=.04746, tp3=.04659, tp4=.03843,
                trailing_stop=.04814, tps_hit=[1, 2, 3], entry_reached=True,
                entry_reached_at=stamp - 1000, mark_time=stamp, verified_until=stamp + 1,
                mark_price=.04780, partial_weights=[.20, .40, .24, .16],
                payload={"execution_costs": {
                    "entry_type": "LIMIT", "model": "per_fill_maker_taker_with_market_friction",
                }})
    with store._transaction() as conn:
        conn.execute("INSERT INTO chat_plans VALUES(?,?,?,?,?,?)",
                     (chat, symbol, revision, f"setup-{revision}", state, json.dumps(plan)))
    return plan


def test_command_closes_only_remaining_qty_and_only_in_requesting_chat(tmp_path, monkeypatch):
    store = PoolStore(str(tmp_path))
    stamp = int(time.time() * 1000) - 2_000
    symbol = "ERA/USDT:USDT"
    opened = _seed(store, "123", symbol, stamp=stamp)
    _seed(store, "456", symbol, stamp=stamp)
    monkeypatch.setattr(telegram, "get_opportunity_pool", lambda: SimpleNamespace(tracking=store))
    service = telegram.TelegramCommandService(None, "offline", "123")
    text = service.execute_command("/kapat ERA")
    assert "Gate’e emir gönderilmedi" in text
    assert "Kalan %16.0" in text and "0.0478" in text
    assert "giriş teyitli açık takip yok" in service.execute_command("/kapat ERA")
    store.close()
    again = PoolStore(str(tmp_path))
    _, _, state, result = again.tracked("123")[0]
    assert state == "CLOSED" and result["status"] == "MANUAL_CLOSE"
    assert again.tracked("456")[0][2] == "ACTIVE"
    assert result["tps_hit"] == [1, 2, 3]
    assert result["manual_exit_fraction"] == pytest.approx(.16)
    fills = [(opened["tp1"], .2), (opened["tp2"], .4), (opened["tp3"], .24), (.04780, .16)]
    risk = .04883 - .04814
    gross = sum((.04814 - price) * size / risk for price, size in fills)
    cost = (.04814 * .0002 + sum(price * size * .0002 for price, size in fills[:3])
            + .04780 * .16 * (.0005 + .0002 + .0003)) / risk
    assert result["realized_r"] == round(gross - cost, 4)
    monkeypatch.setattr(telegram, "get_opportunity_pool", lambda: SimpleNamespace(tracking=again))
    assert "TP1, TP2, TP3 alındı · Elle kapatıldı" in service.handle_islemler()
    again.close()


@pytest.mark.parametrize("offset,state,result", [
    (61_000, "ACTIVE", "NO_FRESH_MARK"),
    (-10_000, "ACTIVE", "NO_FRESH_MARK"),
    (2_000, "AMBIGUOUS", "NOT_ACTIVE"),
    (2_000, "WAITING", "NOT_ACTIVE"),
])
def test_manual_close_does_not_fabricate_when_evidence_is_missing(tmp_path, offset, state, result):
    store = PoolStore(str(tmp_path))
    symbol = "ERA/USDT:USDT"
    _seed(store, "123", symbol, stamp=int(time.time() * 1000) - offset, state=state)
    assert store.close_tracked("123", symbol) == (result, None)
    assert store.tracked("123")[0][2] == state
    store.close()


def test_group_close_only_queues_original_owner_command(monkeypatch):
    monkeypatch.setenv("ATLAS_TELEGRAM_OWNER_ID", "123")
    service = telegram.TelegramCommandService(None, "offline", "-100456")
    replies = []
    monkeypatch.setattr(service, "_send_command_reply", replies.append)
    now = int(time.time())
    message = dict(text="/kapat ERA", date=now, chat={"id": -100456, "type": "supergroup"})
    service._handle_update({"message": dict(message, **{"from": {"id": 456}})})
    service._handle_update({"edited_message": dict(message, **{"from": {"id": 123}})})
    assert service._command_queue.empty()
    assert len(replies) == 1 and "yalnızca bot sahibi" in replies[0]
    service._handle_update({"message": dict(message, **{"from": {"id": 123}})})
    assert service._command_queue.get_nowait() == ("/kapat ERA", "kapat ERA", None, now + 30)


def test_fresh_closed_candle_can_close_without_live_trade_cursor(tmp_path, monkeypatch):
    from core.candle import Candle
    from tracking_history import BAR
    import pool_store

    stamp = 1_800_000_000_000
    monkeypatch.setattr(pool_store.time, "time", lambda: (stamp + 2000) / 1000)
    store = PoolStore(str(tmp_path))
    symbol = "ERA/USDT:USDT"
    original = _seed(store, "123", symbol, stamp=stamp - BAR)
    original.update(opened_at=stamp - 2*BAR, next_bar_time=stamp - BAR)
    original.pop("verified_until")
    with store._transaction() as conn:
        conn.execute("UPDATE chat_plans SET payload=?", (json.dumps(original),))
    store.advance_tracking(symbol, [Candle(stamp - BAR, .0478, .0479, .0477, .0478, 100)])
    tracked = store.tracked("123")[0][3]
    assert tracked["mark_source"] == "closed_candle"
    assert "verified_until" not in tracked
    status, plan = store.close_tracked("123", symbol)
    assert status == "CLOSED"
    assert plan["manual_exit_mark_source"] == "closed_candle"
    assert plan["manual_exit_price"] == .0478
    assert plan["tps_hit"] == [1, 2, 3]
    store.close()


def test_stop_after_take_profit_reports_positive_result():
    from telegram_tracking import compact_closure

    message = compact_closure(dict(status="SL", tps_hit=[1, 2], realized_r=.46,
                                   execution_cost_rr=.051, entry=.533, trailing_stop=.533))
    assert message == ("Kârla kapandı · +0.46R (Atlas takibi)\n"
                       "TP1, TP2 alındı · kalanı girişte kapandı · Tahmini maliyet 0.051R")


def test_missing_group_owner_returns_message_without_closing(monkeypatch):
    bot = telegram.TelegramCommandService(None, "offline", "-100456")
    bot._tracking_owner_id = ""
    replies = []
    monkeypatch.setattr(bot, "_send_command_reply", replies.append)
    bot._handle_update({"message": {"text": "/kapat ERA", "date": int(time.time()),
                                    "chat": {"id": -100456, "type": "supergroup"}, "from": {"id": 123}}})
    assert bot._command_queue.empty()
    assert len(replies) == 1 and "kullanıcı ID’si ayarlanmalı" in replies[0]
