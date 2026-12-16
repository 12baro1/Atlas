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
    now = int(time.time())
    message = dict(text="/kapat ERA", date=now, chat={"id": -100456, "type": "supergroup"})
    service._handle_update({"message": dict(message, **{"from": {"id": 456}})})
    service._handle_update({"edited_message": dict(message, **{"from": {"id": 123}})})
    assert service._command_queue.empty()
    service._handle_update({"message": dict(message, **{"from": {"id": 123}})})
    assert service._command_queue.get_nowait() == ("/kapat ERA", "kapat ERA", None, now + 30)


@pytest.mark.parametrize("volume,age,accepted", [(1, 60_000, True), (1, 60_001, False), (0, 1, False), (None, 1, False)])
def test_close_after_history_replay_requires_a_recent_traded_bar(volume, age, accepted):
    from telegram_tracking import close_remaining_at_verified_mark, evaluate
    from tests.test_tracking_history import START, BAR, BTC, bar, plan

    end = START + BAR
    candle = bar(START, 103, 103, 103, 103, volume)
    state, active = evaluate(BTC, "ACTIVE", json.dumps(plan()), end, [candle])
    assert state == "ACTIVE"
    assert "verified_until" not in active  # Next bar remains eligible for replay.
    closed = close_remaining_at_verified_mark(active, end + age)
    assert bool(closed) == accepted
    if accepted:
        assert closed["manual_exit_price"] == 103
        assert closed["gross_realized_r"] == .3
        active["next_bar_time"] += BAR
        assert close_remaining_at_verified_mark(active, end + age) is None


def test_missing_group_owner_explains_configuration_without_executing(monkeypatch):
    import config
    monkeypatch.setattr(config, "_env_or_rc", lambda key, default: default)
    service = telegram.TelegramCommandService(None, "offline", "-100456")
    message = dict(text="/kapat ERA", date=int(time.time()), chat={"id": -100456, "type": "supergroup"})
    service._handle_update({"message": {**message, "from": {"id": 123}}})
    replies = []
    def reply(text):
        replies.append(text)
        service.stop_flag.set()
    monkeypatch.setattr(service, "_send_command_reply", reply)
    monkeypatch.setattr(service, "execute_command", lambda *_: pytest.fail("unauthorized close"))
    assert not service._command_queue.empty()
    service._command_worker_loop()
    assert len(replies) == 1 and "ATLAS_TELEGRAM_OWNER_ID" in replies[0]
