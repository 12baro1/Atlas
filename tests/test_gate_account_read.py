from datetime import datetime
import hashlib
import hmac
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import gate_account_read as gate
from telegram_command_service import TelegramCommandService


def response(status, payload):
    result = Mock(status_code=status)
    result.iter_content.return_value = [json.dumps(payload).encode()]
    result.__enter__ = Mock(return_value=result)
    result.__exit__ = Mock(return_value=None)
    return result


def test_private_gate_calls_are_signed_gets_only():
    http = Mock()
    http.get.side_effect = [response(200, []) for _ in range(4)]
    reader = gate.GateFuturesRead("test-key", "test-secret", http=http, clock=lambda: 42)
    assert [rows for _, _, rows, _ in reader.sections()] == [[], [], [], []]
    endpoints = [
        ("positions", "holding=true&limit=10"),
        ("orders", "status=open&limit=10"),
        ("my_trades", "limit=10"),
        ("position_close", "limit=10"),
    ]
    for call, (endpoint, query) in zip(http.get.call_args_list, endpoints, strict=True):
        path = "/api/v4/futures/usdt/" + endpoint
        assert call.args == ("https://api.gateio.ws" + path + "?" + query,)
        assert call.kwargs["allow_redirects"] is False
        assert call.kwargs["timeout"] == (2, 3)
        signed = f"GET\n{path}\n{query}\n{hashlib.sha512(b'').hexdigest()}\n42"
        assert call.kwargs["headers"]["SIGN"] == hmac.new(b"test-secret", signed.encode(), hashlib.sha512).hexdigest()
        assert call.kwargs["headers"]["X-Gate-Size-Decimal"] == "1"
    with pytest.raises(ValueError):
        reader._get("accounts")
    assert [c[0] for c in http.mock_calls] == ["get", "get", "get", "get"]


def test_failure_does_not_leak_keys_or_look_like_an_empty_account():
    http = Mock()
    http.get.side_effect = [
        response(401, {"message": "hidden-credential"}),
        response(302, {"location": "https://other.invalid"}),
        response(200, {"unexpected": True}),
        response(500, {}),
    ]
    reader = gate.GateFuturesRead("private-key", "private-secret", http=http)
    sections = list(reader.sections())
    assert all(rows is None and error for _, _, rows, error in sections)
    assert not any(word in repr(sections) for word in ("hidden-credential", "private-key", "private-secret", "other.invalid"))
    assert http.get.call_count == 4


def test_disabled_view_never_opens_gate_connection(monkeypatch):
    monkeypatch.setattr(gate, "enabled", lambda: False)
    factory = Mock(side_effect=AssertionError("unexpected connection"))
    monkeypatch.setattr(gate, "GateFuturesRead", factory)
    assert "kapalı" in gate.render_account()
    factory.assert_not_called()


@pytest.mark.parametrize(("size", "closed", "label"), [
    ("-1.25", "0", "SHORT açılış"), ("-1.25", "-1.25", "LONG kapanış"),
    ("2", "1", "SHORT kapat + LONG aç"), ("2", None, "Alış dolumu"),
])
def test_labels_follow_exchange_fields(size, closed, label):
    row = dict(contract="ACT_USDT", size=size, close_size=closed, price="0.01021", fee="-0.00023",
               point_fee="0.01", create_time=1780000000)
    rendered = gate._row("my_trades", row)
    assert label in rendered and "0.01021" in rendered
    assert "Komisyon -0.00023 + 0.01 puan" in rendered
    assert gate._row("positions", dict(contract="ACT_USDT", size="0", entry_price="0")) is None


def _telegram_update(chat, kind, sender, *, text="/gercekislemler", edited=False):
    message = {"chat": {"id": chat, "type": kind}, "from": {"id": sender},
               "date": int(datetime.now().timestamp()), "text": text}
    return {"edited_message" if edited else "message": message}


def test_real_report_routes_only_to_owner_private_chat(monkeypatch):
    monkeypatch.setenv("ATLAS_GATE_READ_CHAT_ID", "123")
    service = TelegramCommandService(SimpleNamespace(), "token", "-456")
    read = Mock(return_value="Gate account rows")
    monkeypatch.setattr(gate, "render_account", read)
    for update in (
        _telegram_update(-456, "supergroup", 123),
        _telegram_update(456, "private", 456),
        _telegram_update(123, "private", 999),
        _telegram_update(123, "private", 123, edited=True),
        _telegram_update(123, "private", 123, text="/gercekislemler@anotherBot"),
        _telegram_update(123, "private", 123, text="/islemler"),
    ):
        service._handle_update(update)
    assert service._command_queue.empty()
    read.assert_not_called()

    def finish(method, payload, **kwargs):
        assert method == "sendMessage"
        assert payload["chat_id"] == "123"
        assert payload["protect_content"] is True
        assert payload["text"] == "Gate account rows"
        service.stop_flag.set()
    service._api = Mock(side_effect=finish)
    service._handle_update(_telegram_update(123, "private", 123))
    service._command_worker_loop()
    read.assert_called_once()
    service._api.assert_called_once()


def test_account_feature_does_not_change_group_tracking_command(monkeypatch):
    monkeypatch.setenv("ATLAS_GATE_READ_CHAT_ID", "123")
    service = TelegramCommandService(SimpleNamespace(), "token", "-456")
    service._handle_update(_telegram_update(-456, "supergroup", 123, text="/islemler"))
    assert service._command_queue.get_nowait() == ("/islemler", "islemler")

@pytest.mark.parametrize("fee,funding,cost", [
    ("-0.12", "0.02", "+0.10 USDT"),
    ("0.07", "-0.02", "-0.05 USDT"),
    ("0", "0", "+0 USDT"),
    (None, "0", "doğrulanamadı"),
])
def test_closed_position_uses_signed_gate_components_without_double_charging(fee, funding, cost):
    card = gate._row("position_close", dict(contract="ERA_USDT", side="short", time=1800000000,
                     pnl_fee=fee, pnl_fund=funding, pnl="7.13"))
    assert f"Net komisyon + fonlama maliyeti: {cost}" in card
    assert "Gate net PnL: 7.13 USDT" in card
