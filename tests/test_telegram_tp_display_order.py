"""Telegram numbering is a view over saved targets, not a tracking change."""
import copy
import json
import sqlite3

from telegram_command_service import (
    _confirmed_targets, _format_islemler_levels, _format_outcome_item,
    _format_telegram_card, _post_exit_note,
)
from telegram_prices import tracked_levels
from telegram_tracking import save


def test_era_short_card_relabels_prices_and_keeps_shares_with_their_prices():
    card = dict(symbol="ERA/USDT", direction="SHORT", decision_action="EXECUTE", entry_type="LIMIT",
                entry=0.04814, stop_loss=0.04883, tp_levels=[0.04746, 0.04753, 0.04659, 0.03843])
    original = copy.deepcopy(card)
    result = _format_telegram_card(card)
    assert "TP1: 0.04753\nTP2: 0.04746\nTP3: 0.04659\nTP4: 0.03843" in result
    assert "Paylar: %40 / %20 / %24 / %16 · Stop TP3'te girişe" in result
    assert card == original


def test_long_keeps_stop_trigger_and_weights_on_original_price_after_renumbering():
    card = dict(symbol="ABC/USDT", direction="LONG", decision_action="EXECUTE", entry_type="LIMIT",
                entry=100, stop_loss=97, tp_levels=[107, 102, 103, 110])
    result = _format_telegram_card(card)
    assert "TP1: 102.0\nTP2: 103.0\nTP3: 107.0\nTP4: 110.0" in result
    assert "Paylar: %40 / %24 / %20 / %16 · Stop TP2'de girişe" in result


def test_iota_progress_post_exit_and_rr_use_same_visible_label():
    plan = dict(symbol="IOTA/USDT", direction="SHORT", entry=0.02662, stop_loss=0.027,
                tp1=0.02626, tp2=0.02632, tp3=0.02597, tp4=0.02281, tps_hit=[2],
                post_exit_hits=[1], status="TP2", rr=0.9)
    original = copy.deepcopy(plan)
    assert _confirmed_targets(plan) == ["TP1"]
    assert _post_exit_note(plan) == "Kapanıştan sonra fiyat: TP2"
    assert _format_islemler_levels(plan, "ACTIVE")[-4:-2] == ["✓ TP1: 0.02632", "○ TP2: 0.02626"]
    assert "TP1: 0.02632 | TP2: 0.02626" in tracked_levels(plan)
    assert "Durum: TP1" in _format_outcome_item(plan, None)
    assert "TP2 RR (brüt): +0.90R" in _format_outcome_item(plan, None)
    assert plan == original


def test_equal_prices_keep_both_labels_and_legacy_three_is_unchanged():
    card = dict(symbol="X/USDT", direction="LONG", decision_action="EXECUTE", entry_type="LIMIT",
                entry=100, stop_loss=98, tp_levels=[106, 102, 106, 110])
    result = _format_telegram_card(card)
    assert "TP2: 106.0\nTP3: 106.0" in result
    assert "TP2 ve TP3 aynı fiyatta" in result
    assert "Paylar: %40 / %20 / %24 / %16" in result
    legacy = dict(direction="SHORT", entry=1.2346, stop_loss=1.2613, tp1=1.1623, tp2=1.12, tp3=0.494)
    assert "TP1: 1.1623 | TP2: 1.12 | TP3: 0.494" in tracked_levels(legacy)


def test_new_notification_relabels_text_but_preserves_stored_event_key():
    plan = dict(direction="SHORT", entry=100, stop_loss=103, tp1=95, tp2=97,
                tp3=93, tp4=90, entry_reached=True, entry_reached_at=1, status="PENDING", tps_hit=[])
    raw = json.dumps(plan)
    with sqlite3.connect(":memory:") as conn:
        conn.executescript("""
            CREATE TABLE chat_plans(chat,symbol,revision,state,payload);
            CREATE TABLE chat_events(chat,symbol,revision,event,message);
        """)
        conn.execute("INSERT INTO chat_plans VALUES (?,?,?,?,?)", ("c", "X/USDT:USDT", 1, "ACTIVE", raw))
        save(conn, "X/USDT:USDT", ("c", 1, "ACTIVE", raw), ("ACTIVE", dict(plan, tps_hit=[2])))
        event, message = conn.execute("SELECT event,message FROM chat_events").fetchone()
        assert event == "TP2" and "TP1 alındı." in message and "TP1: 97.0" in message
        tracked = json.loads(conn.execute("SELECT payload FROM chat_plans").fetchone()[0])
        assert tracked["tps_hit"] == [2] and tracked["tp2"] == 97


def test_new_short_weights_and_estimated_cost_use_price_order():
    import pytest
    from execution_costs import estimate_plan_cost
    from risk_engine import RiskEngine

    entry, stop = 100, 103
    targets = dict(tp1=95, tp2=97, tp3=93, tp4=90)
    fees = dict(maker_fee_rate=.001, taker_fee_rate=.002, spread_rate=.003, slippage_rate=.004)
    risk = RiskEngine().reconcile_final_geometry_payload(dict(entry_type="LIMIT", **fees), entry, stop, targets)
    weights = dict(tp1=.40, tp2=.20, tp3=.24, tp4=.16)
    assert risk["partial_exit_weight_basis"] == "price_rank"
    assert risk["partial_exit_weights"] == pytest.approx(weights)
    assert risk["plan_cost_quote_per_unit"] == pytest.approx(
        estimate_plan_cost(entry, targets, weights, "LIMIT", **fees)["total"])
    card = dict(symbol="X/USDT", direction="SHORT", decision_action="EXECUTE", entry_type="LIMIT",
                entry=entry, stop_loss=stop, tp_levels=list(targets.values()), partial_exit_weights=risk["partial_exit_weights"])
    result = _format_telegram_card(card)
    assert "TP1: 97.0\nTP2: 95.0" in result
    assert "Paylar: %20 / %40 / %24 / %16" in result
    assert "Maliyet: plan tahmini, Gate hesap kaydı değil." in result


def test_new_market_reprices_weights_only_at_virtual_entry(monkeypatch):
    from config import Config
    from target_ladder import FOUR_WEIGHTS
    from telegram_tracking import apply_bar
    from tests.test_strategy_backtest import Bar

    monkeypatch.setattr(Config, "MAX_MARKET_ENTRY_DISTANCE_PERCENT", .01)
    now = 1_800_000_000_000
    common = dict(entry_type="MARKET", tick_size=.1, maker_fee_rate=0., taker_fee_rate=0.,
                  spread_rate=0., slippage_rate=0., partial_exit_weights=FOUR_WEIGHTS.copy())
    plan = dict(direction="LONG", entry=100., stop_loss=98., tp1=101.6, tp2=102.,
                tp3=106., tp4=108., break_even_target=3, partial_weights=FOUR_WEIGHTS.copy(),
                status="PENDING", entry_reached=False, opened_at=now, payload={"execution_costs":common})
    new = copy.deepcopy(plan)
    new["payload"]["execution_costs"]["partial_exit_weight_basis"] = "price_rank"
    bar = Bar(100.5, 101.3, 100.2, 101, now + 300_000)
    assert apply_bar(new, bar, 300_000) and apply_bar(plan, bar, 300_000)
    assert new["tp1"] == plan["tp1"] == 102.5
    assert new["partial_weights"] == dict(tp1=.40, tp2=.20, tp3=.24, tp4=.16)
    assert new["partial_weights"] == new["payload"]["execution_costs"]["partial_exit_weights"]
    assert plan["partial_weights"] == FOUR_WEIGHTS
    assert new["break_even_target"] == plan["break_even_target"] == 3
