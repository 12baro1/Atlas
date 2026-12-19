from copy import deepcopy
from types import SimpleNamespace

import pytest

import telegram_command_service as telegram
from telegram_tracking import close_remaining_at_verified_mark, open_net_summary

NOW = 1_800_000_000_000


def position(side="LONG"):
    sign = 1 if side == "LONG" else -1
    costs = dict(model="per_fill_maker_taker_with_market_friction", entry_type="LIMIT",
                 maker_fee_rate=.0002, taker_fee_rate=.00055, spread_rate=.0002, slippage_rate=.0003)
    return dict(direction=side, status="PENDING", entry=100., stop_loss=100.-2*sign,
                tp1=100.+sign, tp2=100.+2*sign, tp3=100.+4*sign, tp4=100.+8*sign,
                entry_reached=True, entry_reached_at=NOW-2000, tps_hit=[1],
                mark_price=100.+.8*sign, mark_time=NOW, verified_until=NOW+1,
                partial_weights=[.20, .40, .24, .16], payload=dict(execution_costs=costs))


@pytest.mark.parametrize("side", ["LONG", "SHORT"])
@pytest.mark.parametrize("order", ["LIMIT", "MARKET"])
def test_net_matches_manual_close_at_each_price_without_changing_tracking(side, order):
    plan = position(side)
    plan["payload"]["execution_costs"]["entry_type"] = order
    original = deepcopy(plan)
    line = open_net_summary(plan, NOW)
    for label, price in [("Şimdi kapansa", plan["mark_price"]), ("Stopta", plan["stop_loss"])]:
        net = close_remaining_at_verified_mark(dict(plan, mark_price=price), NOW)["realized_r"]
        assert f"{label} {net:+.4f}R" in line
    assert "Kâr zarara dönebilir" in line and "fonlama hariç" in line
    assert plan == original


def test_stale_price_preserves_only_stop_after_partial():
    plan = dict(position(), trailing_stop=100.,
                partial_weights=dict(tp1=.2, tp2=.4, tp3=.24, tp4=.16))
    text = open_net_summary(plan, NOW+60001)
    assert "Şimdi" not in text and "Stopta +0.0460R" in text
    assert "doğrulanmadı" in text
    assert "Şimdi" not in open_net_summary(plan, NOW-1)


def test_unknown_cost_or_size_does_not_create_estimate():
    for changes in [dict(payload={}), dict(partial_weights=[.1]*4),
                    dict(trailing_stop=float("nan")), dict(status="SL"),
                    dict(tps_hit=[1, 2, 3, 4]), dict(entry_reached=False, tps_hit=[])]:
        assert open_net_summary(dict(position(), **changes), NOW) == ""


def test_islemler_shows_net_only_for_active_tracking(monkeypatch):
    plan = position()
    rows = [("BTC/USDT:USDT", 1, "ACTIVE", plan), ("ETH/USDT:USDT", 1, "AMBIGUOUS", plan)]
    pool = SimpleNamespace(tracking=SimpleNamespace(iter_tracked=lambda chat: rows))
    monkeypatch.setattr(telegram, "get_opportunity_pool", lambda: pool)
    monkeypatch.setattr(telegram.time, "time", lambda: NOW/1000)
    msg = telegram.TelegramCommandService(None, "offline", "123").execute_command("/islemler")
    assert msg.count("Şimdi kapansa") == msg.count("Stopta ") == 1
    assert "Kâr zarara dönebilir" in msg
    assert plan == position()
