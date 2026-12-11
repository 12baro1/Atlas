import sys
import os
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.candle import Candle
from config import Config
from trade_journal import TradeJournal
from learning_engine import LearningEngine
from telegram_service import TelegramTradeCommandHandler
from canonical_features import parse_fingerprint
from datetime import datetime
from zoneinfo import ZoneInfo
from telegram_command_service import format_daily_signal_report, _format_telegram_card


def _candle(index, price=None):
    base = price if price is not None else 100
    return Candle(
        time=1_700_000_000_000 + (index * 60_000),
        open=base,
        high=base + 1,
        low=base - 1,
        close=base + 0.5,
        volume=120.0,
    )


def _precise_candle(index, high, low, close, open_=None):
    time = 1_700_000_000_000 + (index * 60_000)
    return Candle(time=time, open=open_ if open_ is not None else close, high=high, low=low, close=close, volume=120.0)


def test_signal_outcome_resolves_tp1_to_sl(tmp_path):
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")
    outcome = journal.register_signal_outcome(
        symbol="BTC/USDT:USDT",
        direction="LONG",
        entry=100.0,
        stop_loss=99.0,
        tp1=101.0,
        tp2=102.0,
        tp3=103.0,
        grade="A",
        confidence=88,
        opened_at=1_700_000_000_000,
    )
    assert outcome["status"] == "PENDING"

    candles = [
        _precise_candle(1, high=100.4, low=99.6, close=100.0),  # TP1/SL yok
        _precise_candle(2, high=101.2, low=100.1, close=101.2),  # TP1 hit -> BE
        _precise_candle(3, high=100.6, low=98.9, close=99.5),    # BE(100) stop hit
    ]
    resolved = journal.resolve_signal_outcome(outcome, candles)
    assert resolved is not None
    assert resolved["status"] == "SL"
    assert len(resolved.get("tps_hit") or []) == 1
    # Default 50/30/20 weights: TP1 closes half the position.
    assert resolved["gross_realized_r"] == pytest.approx(0.0, abs=1e-4)
    assert resolved["fee_rr"] == pytest.approx(0.2, abs=1e-4)
    assert resolved["realized_r"] == pytest.approx(0.0 - 0.2, abs=1e-4)


def test_signal_outcome_expires_after_expiry(tmp_path, monkeypatch):
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")
    monkeypatch.setattr(Config, "SIGNAL_OUTCOME_EXPIRY_HOURS", 1)
    opened = 1_700_000_000_000
    outcome = journal.register_signal_outcome(
        symbol="BTC/USDT:USDT", direction="LONG",
        entry=100.0, stop_loss=99.0, tp1=105.0,
        opened_at=opened,
    )
    old_factory = journal._signal_outcome_expiry_hours
    journal._signal_outcome_expiry_hours = lambda: 1.0
    late_candle = _precise_candle(20, high=100.5, low=99.5, close=100.0)  # SL/TP'ye dokunmaz
    late_candle.time = opened + 2 * 3600 * 1000
    resolved = journal.resolve_signal_outcome(outcome, [late_candle])
    assert resolved is not None
    assert resolved["status"] == "EXPIRED"
    journal._signal_outcome_expiry_hours = old_factory




def test_profitable_partial_signal_outcome_is_not_learned_as_loss(tmp_path):
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")
    outcome = journal.register_signal_outcome(
        symbol="BTC/USDT:USDT", direction="LONG",
        entry=100.0, stop_loss=99.0, tp1=101.0,
        opened_at=1_700_000_000_000,
    )
    outcome.update({
        "status": "SL",
        "final_result": "PARTIAL",
        "realized_r": 0.3,
        "resolved_at": 1_700_000_060_000,
    })
    journal._persist_signal_outcome(outcome)

    records = journal.learning_records(source="signal")
    assert len(records) == 1
    assert records[0]["result"] == "PARTIAL"
    assert records[0]["r"] == 0.3
    assert records[0]["win"] is True


def test_losing_partial_signal_outcome_remains_loss_in_learning(tmp_path):
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")
    outcome = journal.register_signal_outcome(
        symbol="BTC/USDT:USDT", direction="LONG",
        entry=100.0, stop_loss=99.0, tp1=101.0,
        opened_at=1_700_000_000_000,
    )
    outcome.update({
        "status": "SL",
        "final_result": "PARTIAL",
        "realized_r": -0.2,
        "resolved_at": 1_700_000_060_000,
    })
    journal._persist_signal_outcome(outcome)

    records = journal.learning_records(source="signal")
    assert len(records) == 1
    assert records[0]["result"] == "PARTIAL"
    assert records[0]["r"] == -0.2
    assert records[0]["win"] is False


def test_expired_signal_outcomes_are_not_learning_examples(tmp_path):
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")
    outcome = journal.register_signal_outcome(
        symbol="BTC/USDT:USDT", direction="LONG",
        entry=100.0, stop_loss=99.0, tp1=101.0,
        opened_at=1_700_000_000_000,
    )
    outcome["status"] = "EXPIRED"
    outcome["resolved_at"] = 1_700_003_600_000
    journal._persist_signal_outcome(outcome)

    assert journal.learning_records(source="signal") == []


def test_signal_outcomes_are_preferred_for_learning(tmp_path, monkeypatch):
    from engine import AtlasEngine
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")
    outcome = journal.register_signal_outcome(
        symbol="BTC/USDT:USDT", direction="LONG",
        entry=100.0, stop_loss=99.0, tp1=101.0,
        opened_at=1_700_000_000_000,
    )
    outcome.update({
        "status": "TP1", "resolved_at": 1_700_000_060_000,
        "final_result": "WIN", "realized_r": 1.0,
        "payload": {"setup_features": ["fvg"]},
    })
    journal._persist_signal_outcome(outcome)
    # Manual outcome is intentionally different: learning must reflect the
    # bot's emitted signal TP/SL result, not overwrite it with manual behavior.
    journal._manual_trades.append({
        "id": "manual-test", "signal_id": outcome["signal_id"],
        "symbol": "BTC/USDT:USDT", "side": "LONG", "status": "CLOSED",
        "opened_at": 1_700_000_000_000, "closed_at": 1_700_000_060_000,
        "result": "LOSS", "pnl_rr": -1.0, "setup_fingerprint": "fvg",
        "regime": "Expansion", "confidence": 80, "timeframe": "15m",
    })

    engine = AtlasEngine()
    # AtlasEngine initialization refreshes Config from environment; set the
    # test override after construction so this test truly exercises signal-first.
    monkeypatch.setattr(Config, "LEARNING_MANUAL_TRADE_PRIMARY", False)
    engine.trade_journal = journal
    engine.learning = LearningEngine(tmp_path / "learning.json")
    engine.refresh_learning()

    assert engine.learning.stats["feed_meta"]["selected"] == "signal"
    assert engine.learning.stats["feed_meta"]["signal"] == 1


def test_manual_trade_open_close_and_reflection(tmp_path):
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")
    outcome = journal.register_signal_outcome(
        symbol="ETH/USDT:USDT", direction="SHORT",
        entry=100.0, stop_loss=101.0, tp1=99.0,
        opened_at=1_700_000_000_000,
    )

    manual, code = journal.open_manual_trade(signal_id=outcome["signal_id"])
    assert code == "opened"
    assert journal.open_manual_trades()[0]["signal_id"] == outcome["signal_id"]

    closed, code = journal.close_manual_trade(signal_id=outcome["signal_id"], actual_exit=98.5)
    assert code == "closed"
    assert closed["result"] == "WIN"
    assert closed["pnl_rr"] == 1.5

    perf = journal.manual_trade_performance()
    assert perf["wins"] == 1
    assert perf["winrate"] == 100
    assert perf["positive_r"] == 1.5
    assert perf["negative_r"] == 0
    assert perf["net_r"] == 1.5


def test_refresh_learning_maps_records(tmp_path):
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")
    for i in range(6):
        outcome = journal.register_signal_outcome(
            symbol=f"BTC{1}:USDT", direction="LONG",
            entry=100.0, stop_loss=99.0, tp1=101.0, tp2=102.0, tp3=103.0,
            opened_at=1_700_000_000_000 + i * 60_000,
        )
        journal.open_manual_trade(signal_id=outcome["signal_id"])
        journal.close_manual_trade(signal_id=outcome["signal_id"], actual_exit=102.0)
    records = journal.learning_records(source="manual")
    assert len(records) == 6
    assert all(r["win"] for r in records)


def test_refresh_learning_rebuilds_buckets(tmp_path):
    learning = LearningEngine(tmp_path / "learning.json")
    records = [
        {"direction": "LONG", "timeframe": "15m", "regime": "TREND", "setup_fingerprint": "fvg", "win": True, "r": 2.0, "confidence": 88, "closed_at": 1_700_000_000_000},
        {"direction": "LONG", "timeframe": "15m", "regime": "TREND", "setup_fingerprint": "fvg", "win": True, "r": 1.5, "confidence": 92, "closed_at": 1_700_000_000_000},
    ] * 12
    setups = learning.rebuild_from_records(records)
    assert len(setups) >= 1
    key = next(iter(setups))
    assert setups[key]["bayesian"] > 70
    assert setups[key]["wilson_lower"] > 60
    assert setups[key]["average_confidence"] == 90
    suggestions = learning.edge_summary()["suggestions"]
    assert suggestions and suggestions[0]["action"] == "BOOST"


def test_missing_learning_records_handled(tmp_path):
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")
    assert journal.learning_records(source="manual") == []
    assert journal.signal_performance()["total"] == 0


def test_telegram_trade_command_handler(tmp_path):
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")
    handler = TelegramTradeCommandHandler(journal=journal)
    outcome = journal.register_signal_outcome(
        symbol="BTC/USDT:USDT", direction="LONG",
        entry=100.0, stop_loss=99.0, tp1=101.0,
        opened_at=1_700_000_000_000,
    )
    sid = outcome["signal_id"]

    help_reply = handler.handle(1, "/trade help")
    assert "open" in help_reply

    opened_reply = handler.handle(1, f"/trade open {sid}")
    assert "kaydedildi" in opened_reply

    closed_reply = handler.handle(1, f"/trade close {sid} 100.5")
    assert "İşlem kapatıldı" in closed_reply
    assert "0.5000R" in closed_reply

    perf_reply = handler.handle(1, "/trade performance")
    assert "ATLAS PERFORMANS" in perf_reply


def test_mark_not_traded_not_counted_as_loss(tmp_path):
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")
    outcome = journal.register_signal_outcome(
        symbol="SOL/USDT:USDT",
        direction="LONG",
        entry=100.0,
        stop_loss=99.0,
        tp1=101.0,
        opened_at=1_700_000_000_000,
    )
    manual, code = journal.mark_manual_not_traded(signal_id=outcome["signal_id"])
    assert code == "not_traded"
    assert manual["status"] == "NOT_TRADED"
    assert manual["result"] == "NOT_TRADED"

    perf = journal.manual_trade_performance()
    assert perf["total"] == 0
    assert perf["not_traded"] == 1
    assert perf["losses"] == 0


def test_duplicate_close_blocked(tmp_path):
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")
    outcome = journal.register_signal_outcome(
        symbol="BTC/USDT:USDT",
        direction="LONG",
        entry=100.0,
        stop_loss=99.0,
        tp1=101.0,
        opened_at=1_700_000_000_000,
    )
    journal.open_manual_trade(signal_id=outcome["signal_id"], actual_entry=100.0)

    first, first_code = journal.close_manual_trade(signal_id=outcome["signal_id"], result="WIN", actual_exit=101.0)
    assert first_code == "closed"
    assert first["status"] == "CLOSED"

    second, second_code = journal.close_manual_trade(signal_id=outcome["signal_id"], result="LOSS", actual_exit=98.0)
    assert second_code == "already_closed"
    assert second["result"] == "WIN"


def test_telegram_trade_command_disabled(monkeypatch, tmp_path):
    monkeypatch.setattr(Config, "MANUAL_TRADE_COMMAND_ENABLED", False)
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")
    handler = TelegramTradeCommandHandler(journal=journal)
    assert not handler.enabled()


def _long_setup_quality():
    from setup_quality_engine import SetupQualityEngine

    sq = SetupQualityEngine()
    candles = [Candle(1_700_000_000_000 + i * 60000, 1990, 2005, 1985, 2000, 120) for i in range(25)]
    return sq.evaluate(
        candles=candles, direction="LONG",
        mtf={"valid": True, "entry": "LONG"}, trend={"trend": "BULLISH"},
        structure=[{"label": "HH", "bos": True, "choch": False, "direction": "BULLISH"}] * 6,
        liquidity_sweep={"is_sweep": True, "strength_score": 70, "post_structure": {"confirmed": True}},
        orderblocks=[{"type": "BULLISH", "mitigated": False, "strength": 70, "low": 1998, "high": 2002}],
        fvg=[{"type": "BULLISH", "filled": False, "strength": 70, "size": 5}],
        premium_discount={"valid": True, "zone": "DISCOUNT"},
        market_phase={"phase": "Expansion"},
        session={"session": "LONDON"},
        entry={"valid": True, "direction": "LONG", "entry": 100, "entry_type": "MARKET"},
        confirmation={"confirmed": True},
    )


def test_learning_matches_canonical_features_exact(tmp_path):
    """Bucket anahtarları ile module_scores artık KESİŞMELİ (kanonik skema)."""
    learning = LearningEngine(tmp_path / "learning.json")
    base = _long_setup_quality()
    fingerprint = base["setup_fingerprint"]
    records = [
        {
            "direction": "LONG", "timeframe": "15m", "regime": "Expansion",
            "setup_fingerprint": fingerprint, "win": True, "r": 1.5,
            "confidence": 88, "closed_at": 1_700_000_000_000,
        }
    ] * 30
    setups = learning.rebuild_from_records(records)
    assert len(setups) >= 1
    module_names = set(base["module_scores"].keys())
    tokens = set()
    for key in setups:
        tokens.update(parse_fingerprint(key))
    overlap = tokens & module_names
    assert overlap, "kanonik bucket token'ları modül isimleriyle kesişmeli"
    assert "liquidity_sweep" in tokens or "fvg" in tokens


def test_learning_without_matching_bucket_keeps_score(tmp_path):
    """Hiç öğrenme verisi yoksa skor DEĞİŞMEZ (artefakt yok)."""
    empty = LearningEngine(tmp_path / "empty.json")
    base = _long_setup_quality()
    adjusted = empty.apply_to_setup_quality(base, market_phase="Expansion", timeframe="15m")
    assert adjusted["score"] == base["score"]
    assert adjusted["learning"]["matched"] is False
    assert all(v == 1.0 for v in adjusted["learning_adjustments"].values())


def test_learning_positive_history_raises_setup_quality(tmp_path):
    """ADIM-7: Aynı setup'a 30 başarılı manuel kayıt skoru yükseltmeli."""
    learning = LearningEngine(tmp_path / "learning.json")
    base = _long_setup_quality()
    fingerprint = base["setup_fingerprint"]
    records = [
        {
            "direction": "LONG", "timeframe": "15m", "regime": "Expansion",
            "setup_fingerprint": fingerprint, "win": True, "r": 1.5,
            "confidence": 85, "closed_at": 1_700_000_000_000,
        }
    ] * 30
    learning.rebuild_from_records(records)

    adjusted = learning.apply_to_setup_quality(base, market_phase="Expansion", timeframe="15m")
    assert adjusted["learning"]["matched"] is True
    assert adjusted["learning"]["level"] == "exact"
    assert adjusted["learning"]["sample_count"] == 30
    assert adjusted["learning"]["historical_edge"] > 0
    assert adjusted["learning"]["reliability"] > 0.5
    assert adjusted["learning"]["expected_r"] > 0
    assert adjusted["score"] > base["score"]
    assert any(v != 1.0 for v in adjusted["learning_adjustments"].values())


def test_learning_negative_history_lowers_setup_quality(tmp_path):
    """30 kaybeden kayıt skoru DÜŞÜRMELİ (pozitifin tersi)."""
    learning = LearningEngine(tmp_path / "learning.json")
    base = _long_setup_quality()
    fingerprint = base["setup_fingerprint"]
    records = [
        {
            "direction": "LONG", "timeframe": "15m", "regime": "Expansion",
            "setup_fingerprint": fingerprint, "win": False, "r": -1.0,
            "confidence": 85, "closed_at": 1_700_000_000_000,
        }
    ] * 30
    learning.rebuild_from_records(records)
    adjusted = learning.apply_to_setup_quality(base, market_phase="Expansion", timeframe="15m")
    assert adjusted["learning"]["matched"] is True
    assert adjusted["learning"]["historical_edge"] < 0
    assert adjusted["score"] < base["score"]


def test_learning_direction_isolation(tmp_path):
    """9: Başarılı LONG geçmişi SHORT setup'ı aynı şekilde yükseltmemeli."""
    learning = LearningEngine(tmp_path / "learning.json")
    base = _long_setup_quality()
    fingerprint = base["setup_fingerprint"]
    records_long = [
        {
            "direction": "LONG", "timeframe": "15m", "regime": "Expansion",
            "setup_fingerprint": fingerprint, "win": True, "r": 1.5,
            "confidence": 85, "closed_at": 1_700_000_000_000,
        }
    ] * 30
    learning.rebuild_from_records(records_long)

    long_adj = learning.apply_to_setup_quality(base, market_phase="Expansion", timeframe="15m")
    assert long_adj["score"] > base["score"]

    short = _long_setup_quality()
    short["direction"] = "SHORT"
    short_adj = learning.apply_to_setup_quality(short, market_phase="Expansion", timeframe="15m")
    assert short_adj["learning"]["matched"] is True or short_adj["learning"]["matched"] is False
    assert short_adj["score"] == short["score"], "SHORT setup LONG geçmişinden etkilenmemeli"


def test_learning_regime_isolation(tmp_path):
    """10: Bullish regimetteki başarılı gelmiş geçmiş, bearish setup'ı esnetmemeli."""
    learning = LearningEngine(tmp_path / "learning.json")
    base = _long_setup_quality()
    fingerprint = base["setup_fingerprint"]
    records = [
        {
            "direction": "LONG", "timeframe": "15m", "regime": "Expansion",
            "setup_fingerprint": fingerprint, "win": True, "r": 1.5,
            "confidence": 85, "closed_at": 1_700_000_000_000,
        }
    ] * 30
    learning.rebuild_from_records(records)
    bullish = learning.apply_to_setup_quality(base, market_phase="Expansion", timeframe="15m")
    assert bullish["score"] > base["score"]

    bearish = learning.apply_to_setup_quality(base, market_phase="Recession", timeframe="15m")
    assert bearish["score"] == base["score"], "farklı regime aynı sonucu almamalı"


def test_learning_timeframe_isolation(tmp_path):
    """4H geçmişi 15m setup'ı körü körüne aynı sonucu vermemeli."""
    learning = LearningEngine(tmp_path / "learning.json")
    base = _long_setup_quality()
    fingerprint = base["setup_fingerprint"]
    records = [
        {
            "direction": "LONG", "timeframe": "4h", "regime": "Expansion",
            "setup_fingerprint": fingerprint, "win": True, "r": 1.5,
            "confidence": 85, "closed_at": 1_700_000_000_000,
        }
    ] * 30
    learning.rebuild_from_records(records)

    _15m = learning.apply_to_setup_quality(base, market_phase="Expansion", timeframe="15m")
    assert _15m["learning"]["matched"] is False, "4h geçmişi 15m exact'ına exact olarak sızmamalı"
    assert _15m["score"] == base["score"]

    _4h = learning.apply_to_setup_quality(base, market_phase="Expansion", timeframe="4h")
    assert _4h["learning"]["matched"] is True
    assert _4h["learning"]["historical_edge"] > 0
    assert _4h["score"] > base["score"]


def test_learning_min_sample_guard(tmp_path):
    """2-3 işlemden aşırı öğrenme YAPILMAZ (ramp düşürür)."""
    import pytest
    learning = LearningEngine(tmp_path / "learning.json")
    base = _long_setup_quality()
    fingerprint = base["setup_fingerprint"]
    records = [
        {
            "direction": "LONG", "timeframe": "15m", "regime": "Expansion",
            "setup_fingerprint": fingerprint, "win": True, "r": 2.5,
            "confidence": 90, "closed_at": 1_700_000_000_000,
        }
    ] * 3
    learning.rebuild_from_records(records)
    adjusted = learning.apply_to_setup_quality(base, market_phase="Expansion", timeframe="15m")
    assert adjusted["learning"]["sample_count"] == 3
    assert adjusted["score"] < base["score"] + 6, "küçük örneklemde büyük uplift yok"


def test_learning_real_journal_chain(tmp_path):
    """12: gerçek journal -> learning record -> rebuild -> setup -> phone."""
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")
    base = _long_setup_quality()
    fingerprint = base["setup_fingerprint"]
    for i in range(30):
        outcome = journal.register_signal_outcome(
            symbol="ETH/USDT:USDT", direction="LONG",
            entry=2000.0, stop_loss=1990.0, tp1=2020.0,
            market_phase="Expansion", setup_fingerprint=fingerprint,
            opened_at=1_700_000_000_000 + i * 60_000, confidence=85,
        )
        journal.open_manual_trade(signal_id=outcome["signal_id"])
        journal.close_manual_trade(signal_id=outcome["signal_id"], actual_exit=2020.0, result="WIN")
    recs = journal.learning_records(source="manual")
    assert len(recs) == 30

    learning = LearningEngine(tmp_path / "learning.json")
    learning.rebuild_from_records(recs)
    adjusted = learning.apply_to_setup_quality(base, market_phase="Expansion", timeframe="15m")
    assert adjusted["learning"]["matched"] is True
    assert adjusted["learning"]["sample_count"] == 30
    assert adjusted["score"] > base["score"]
    assert adjusted["learning"]["historical_edge"] > 0


def test_future_trade_does_not_leak_into_past_asof(tmp_path):
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")
    o = journal.register_signal_outcome(
        symbol="ETH/USDT:USDT", direction="LONG", entry=2000.0, stop_loss=1990.0,
        tp1=2020.0, opened_at=1_700_000_000_000,
    )
    journal.open_manual_trade(signal_id=o["signal_id"])
    journal.close_manual_trade(signal_id=o["signal_id"], actual_exit=2020.0, result="WIN")

    future = journal.register_signal_outcome(
        symbol="SOL/USDT:USDT", direction="SHORT", entry=50.0, stop_loss=50.5,
        tp1=49.0, opened_at=2_000_000_000_000,
    )
    journal.open_manual_trade(signal_id=future["signal_id"])
    journal.close_manual_trade(
        signal_id=future["signal_id"], actual_exit=48.0, result="WIN",
        closed_at=2_100_000_000_000,
    )
    as_of = 1_800_000_000_000
    recs = journal.learning_records(source="manual")
    recs_asof = journal.learning_records(source="manual", as_of_ms=as_of)
    assert len(recs) == 2
    assert len(recs_asof) == 1
    assert all(r["closed_at"] <= as_of for r in recs_asof)


def test_same_signal_not_reopened_as_manual(tmp_path):
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")
    o = journal.register_signal_outcome(
        symbol="BNB/USDT:USDT", direction="LONG", entry=300.0, stop_loss=295.0,
        tp1=305.0, opened_at=1_700_000_000_000,
    )
    _, c1 = journal.open_manual_trade(signal_id=o["signal_id"])
    _, c2 = journal.open_manual_trade(signal_id=o["signal_id"])
    assert c1 == "opened"
    assert c2 == "already_open"
    count = [m for m in journal._manual_trades if m["signal_id"] == o["signal_id"]]
    assert len(count) == 1


def test_resolve_ignores_candles_before_opened_at(tmp_path):
    """Look-ahead koruması: opened_at öncesi mumlar sinyali çözemez."""
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")
    o = journal.register_signal_outcome(
        symbol="LTC/USDT:USDT", direction="LONG", entry=100.0, stop_loss=99.0,
        tp1=101.0, opened_at=1_700_000_000_000,
    )
    pre_open = Candle(1_699_000_000_000, 102.0, 103.0, 101.0, 102.5, 100)
    resolved = journal.resolve_signal_outcome(o, [pre_open])
    assert resolved is None or resolved.get("status") == "PENDING"


def test_same_candle_sl_and_tp_is_resolved_conservatively_as_loss(tmp_path):
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")
    outcome = journal.register_signal_outcome(
        symbol="BTC/USDT:USDT",
        direction="LONG",
        entry=100.0,
        stop_loss=99.0,
        tp1=101.0,
        tp2=102.0,
        tp3=103.0,
        opened_at=1_700_000_000_000,
    )
    both_hit = _precise_candle(1, high=101.5, low=98.5, close=100.5)
    resolved = journal.resolve_signal_outcome(outcome, [both_hit])
    assert resolved is not None
    assert resolved["status"] == "SL"
    assert resolved["final_result"] == "LOSS"
    assert resolved.get("tps_hit") == []
    assert resolved["gross_realized_r"] == -1.0
    assert resolved["fee_rr"] == pytest.approx(0.2, abs=1e-4)
    assert resolved["realized_r"] == pytest.approx(-1.2, abs=1e-4)



def test_signal_outcome_normalizes_custom_partial_weights(tmp_path):
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")
    outcome = journal.register_signal_outcome(
        symbol="BTC/USDT:USDT",
        direction="LONG",
        entry=100.0,
        stop_loss=99.0,
        tp1=101.0,
        tp2=102.0,
        tp3=103.0,
        opened_at=1_700_000_000_000,
    )
    outcome["partial_weights"] = [0.5, 0.3, 0.2]
    candles = [
        _precise_candle(1, high=101.2, low=100.1, close=101.0),
        _precise_candle(2, high=100.5, low=98.9, close=100.0),
    ]

    resolved = journal.resolve_signal_outcome(outcome, candles)

    assert resolved is not None
    assert resolved["status"] == "SL"
    assert resolved["tps_hit"] == [1]
    assert resolved["gross_realized_r"] == pytest.approx(0.0, abs=1e-4)
    assert resolved["realized_r"] == pytest.approx(-0.2, abs=1e-4)


def test_signal_outcome_normalizes_weights_over_only_present_tp_levels(tmp_path):
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")
    outcome = journal.register_signal_outcome(
        symbol="BTC/USDT:USDT",
        direction="LONG",
        entry=100.0,
        stop_loss=99.0,
        tp1=101.0,
        tp3=103.0,
        opened_at=1_700_000_000_000,
    )
    outcome["partial_weights"] = [1.0, 1.0, 1.0]

    weights = journal._norm_partial_weights(outcome)

    assert weights == pytest.approx([0.5, 0.0, 0.5])



def test_signal_outcome_does_not_count_later_tp_after_same_candle_breakeven_stop(tmp_path):
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")
    outcome = journal.register_signal_outcome(
        symbol="BTC/USDT:USDT",
        direction="LONG",
        entry=100.0,
        stop_loss=99.0,
        tp1=101.0,
        tp2=102.0,
        tp3=103.0,
        opened_at=1_700_000_000_000,
    )
    candle = _precise_candle(
        1, high=102.5, low=99.9, close=101.0, open_=100.0
    )

    resolved = journal.resolve_signal_outcome(outcome, [candle])

    assert resolved is not None
    assert resolved["tps_hit"] == [1, 2]
    assert resolved["hit_sl"] is True
    assert resolved["gross_realized_r"] == pytest.approx(1.1, abs=1e-4)
    assert resolved["realized_r"] == pytest.approx(1.1 - 0.2, abs=1e-4)



def test_signal_outcome_accumulates_realized_r_across_incremental_candle_batches(tmp_path):
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")
    opened = 1_700_000_000_000
    outcome = journal.register_signal_outcome(
        symbol="BTC/USDT:USDT",
        direction="LONG",
        entry=100.0,
        stop_loss=99.0,
        tp1=101.0,
        tp2=102.0,
        tp3=103.0,
        opened_at=opened,
    )

    first = _precise_candle(1, high=101.2, low=100.1, close=101.1)
    second = _precise_candle(2, high=102.2, low=101.2, close=102.1)
    third = _precise_candle(3, high=103.2, low=101.5, close=103.1)

    assert journal.resolve_signal_outcome(outcome, [first]) is None
    assert outcome["tps_hit"] == [1]
    assert outcome["progress_status"] == "TP1"
    assert outcome["status"] == "PENDING"  # TP2/TP3 takibi sürer.
    assert outcome["realized_r"] == pytest.approx(0.5, abs=1e-4)
    assert outcome["last_processed_candle_time"] == first.time

    # Replaying the same candle batch is idempotent.
    assert journal.resolve_signal_outcome(outcome, [first]) is None
    assert outcome["realized_r"] == pytest.approx(0.5, abs=1e-4)

    assert journal.resolve_signal_outcome(outcome, [first, second]) is None
    assert outcome["tps_hit"] == [1, 2]
    assert outcome["realized_r"] == pytest.approx(1.1, abs=1e-4)
    assert outcome["last_processed_candle_time"] == second.time
    assert journal.resolve_signal_outcome(outcome, [first, second]) is None
    assert outcome["realized_r"] == pytest.approx(1.1, abs=1e-4)

    resolved = journal.resolve_signal_outcome(outcome, [first, second, third])
    assert resolved is not None
    assert resolved["status"] == "TP3"
    assert resolved["tps_hit"] == [1, 2, 3]
    assert resolved["gross_realized_r"] == pytest.approx(1.7, abs=1e-4)
    assert resolved["realized_r"] == pytest.approx(1.5, abs=1e-4)



def test_signal_outcome_labels_sparse_tp_levels_by_highest_hit(tmp_path):
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")
    outcome = journal.register_signal_outcome(
        symbol="BTC/USDT:USDT",
        direction="LONG",
        entry=100.0,
        stop_loss=99.0,
        tp1=101.0,
        tp3=103.0,
        opened_at=1_700_000_000_000,
    )
    candle = _precise_candle(
        1, high=103.2, low=101.2, close=103.1
    )

    resolved = journal.resolve_signal_outcome(outcome, [candle])

    assert resolved is not None
    assert resolved["tps_hit"] == [1, 3]
    assert resolved["status"] == "TP3"
    assert resolved["final_result"] == "WIN"
    assert resolved["gross_realized_r"] == pytest.approx(1.5714, abs=1e-4)
    assert resolved["realized_r"] == pytest.approx(1.3714, abs=1e-4)



def test_signal_partial_weight_parser_keeps_valid_values_when_one_is_invalid(monkeypatch, tmp_path):
    monkeypatch.setattr(Config, "SIGNAL_OUTCOME_PARTIAL_WEIGHTS", "1.0,invalid,1.0")
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")

    assert journal._signal_partial_weights() == [1.0, 0.0, 1.0]
    outcome = journal.register_signal_outcome(
        symbol="BTC/USDT:USDT",
        direction="LONG",
        entry=100.0,
        stop_loss=99.0,
        tp1=101.0,
        tp2=102.0,
        tp3=103.0,
        opened_at=1_700_000_000_000,
    )
    assert journal._norm_partial_weights(outcome) == pytest.approx([0.5, 0.0, 0.5])



def test_tp_hit_with_negative_net_r_is_not_learned_as_a_win(monkeypatch, tmp_path):
    monkeypatch.setattr(Config, "ROUND_TRIP_COST_RATE", 0.002)
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")
    outcome = journal.register_signal_outcome(
        symbol="BTC/USDT:USDT",
        direction="LONG",
        entry=100.0,
        stop_loss=99.0,
        tp1=100.1,
        opened_at=1_700_000_000_000,
    )
    candle = _precise_candle(
        1, high=100.2, low=100.05, close=100.15
    )

    resolved = journal.resolve_signal_outcome(outcome, [candle])

    assert resolved is not None
    assert resolved["status"] == "TP1"
    assert resolved["gross_realized_r"] == pytest.approx(0.1, abs=1e-4)
    assert resolved["realized_r"] == pytest.approx(-0.1, abs=1e-4)
    assert resolved["final_result"] == "LOSS"

    records = journal.learning_records(source="signal")
    assert len(records) == 1
    assert records[0]["r"] == pytest.approx(-0.1, abs=1e-4)
    assert records[0]["win"] is False


def test_signal_outcome_applies_captured_spread_and_slippage_costs(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "ROUND_TRIP_COST_RATE", 0.002)
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")
    outcome = journal.register_signal_outcome(
        symbol="BTC/USDT:USDT",
        direction="LONG",
        entry=100.0,
        stop_loss=99.0,
        tp1=101.0,
        tp2=102.0,
        tp3=103.0,
        opened_at=1_700_000_000_000,
        payload={
            "execution_costs": {
                "round_trip_cost_rate": 0.002,
                "spread_buffer": 0.02,
                "slippage_buffer": 0.03,
                "model": "round_trip_fee_plus_spread_slippage",
            }
        },
    )
    candles = [
        _precise_candle(1, high=101.2, low=100.1, close=101.1),
        _precise_candle(2, high=100.5, low=98.9, close=100.0),
    ]

    resolved = journal.resolve_signal_outcome(outcome, candles)

    assert resolved is not None
    assert resolved["gross_realized_r"] == pytest.approx(0.0, abs=1e-4)
    assert resolved["fee_rr"] == pytest.approx(0.2, abs=1e-4)
    assert resolved["spread_slippage_rr"] == pytest.approx(0.05, abs=1e-4)
    assert resolved["execution_cost_rr"] == pytest.approx(0.25, abs=1e-4)
    assert resolved["realized_r"] == pytest.approx(-0.25, abs=1e-4)


def test_signal_outcome_uses_per_fill_costs_for_tp_then_trailing_stop(tmp_path):
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")
    outcome = journal.register_signal_outcome(
        symbol="BTC/USDT:USDT",
        direction="LONG",
        entry=100.0,
        stop_loss=99.0,
        tp1=101.0,
        tp2=102.0,
        tp3=103.0,
        opened_at=1_700_000_000_000,
        payload={
            "execution_costs": {
                "model": "per_fill_maker_taker_with_market_friction",
                "entry_type": "LIMIT",
                "maker_fee_rate": 0.0002,
                "taker_fee_rate": 0.00055,
                "spread_rate": 0.0002,
                "slippage_rate": 0.0003,
                "partial_exit_weights": {"tp1": 0.5, "tp2": 0.3, "tp3": 0.2},
            }
        },
    )
    candles = [
        _precise_candle(1, high=101.2, low=100.1, close=101.1),
        # Entry is first touched here; this candle must not also count TP/SL.
        _precise_candle(2, high=100.5, low=98.9, close=100.0),
        # Only the following closed candle can resolve the entered position.
        _precise_candle(3, high=101.2, low=98.9, close=99.0),
    ]
    resolved = journal.resolve_signal_outcome(outcome, candles)
    expected_cost = 100.0 * 0.0002 + 99.0 * (
        0.00055 + 0.0002 + 0.0003
    )
    assert resolved is not None
    assert resolved["gross_realized_r"] == pytest.approx(-1.0, abs=1e-4)
    assert resolved["execution_cost_rr"] == pytest.approx(expected_cost, abs=1e-4)
    assert resolved["realized_r"] == pytest.approx(-1.0 - expected_cost, abs=1e-4)


def test_manual_trade_net_r_uses_explicit_actual_fees_and_fill_size(tmp_path):
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")
    outcome = journal.register_signal_outcome(
        symbol="BTC/USDT:USDT",
        direction="LONG",
        entry=100.0,
        stop_loss=95.0,
        tp1=105.0,
        opened_at=1_700_000_000_000,
    )
    manual, code = journal.open_manual_trade(
        signal_id=outcome["signal_id"],
        actual_entry=100.0,
        actual_stop=95.0,
        position_size=2.0,
        actual_entry_fee_quote=0.2,
    )
    assert code == "opened"

    closed, code = journal.close_manual_trade(
        signal_id=outcome["signal_id"],
        actual_exit=110.0,
        result="WIN",
        actual_exit_fee_quote=0.2,
        actual_spread_cost_quote=0.1,
        actual_slippage_cost_quote=0.1,
    )
    assert code == "closed"
    assert closed["gross_pnl_rr"] == 2.0
    assert closed["execution_cost_quote"] == pytest.approx(0.6)
    assert closed["execution_cost_rr"] == pytest.approx(0.06)
    assert closed["pnl_rr"] == pytest.approx(1.94)
    assert closed["pnl_rr_basis"] == "net_actual_costs"
    assert closed["net_result"] == "WIN"
    performance = journal.manual_trade_performance()
    assert performance["actual_cost_accounting"]["net_actual_costs_count"] == 1
    assert performance["actual_cost_accounting"]["gross_price_only_count"] == 0
    learning_record = journal.learning_records(source="manual")[0]
    assert learning_record["pnl_rr_basis"] == "net_actual_costs"
    assert learning_record["execution_cost_rr"] == pytest.approx(0.06)


def test_manual_trade_refuses_actual_costs_without_position_size(tmp_path):
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")
    outcome = journal.register_signal_outcome(
        symbol="ETH/USDT:USDT",
        direction="LONG",
        entry=100.0,
        stop_loss=95.0,
        tp1=105.0,
        opened_at=1_700_000_000_000,
    )
    manual, code = journal.open_manual_trade(
        signal_id=outcome["signal_id"],
        actual_entry_fee_quote=0.2,
    )
    assert code == "opened"
    closed, code = journal.close_manual_trade(
        signal_id=outcome["signal_id"],
        actual_exit=110.0,
        actual_exit_fee_quote=0.2,
    )
    assert closed is None
    assert code == "actual_costs_require_position_size_and_valid_risk"
    assert journal.open_manual_trades()[0]["status"] == "OPEN"


def test_manual_actual_costs_can_turn_gross_win_into_net_loss(tmp_path):
    journal = TradeJournal(db_path=tmp_path / "j.sqlite")
    outcome = journal.register_signal_outcome(
        symbol="BTC/USDT:USDT",
        direction="LONG",
        entry=100.0,
        stop_loss=95.0,
        tp1=105.0,
        opened_at=1_700_000_000_000,
    )
    journal.open_manual_trade(
        signal_id=outcome["signal_id"],
        actual_entry=100.0,
        actual_stop=95.0,
        position_size=2.0,
        actual_entry_fee_quote=0.2,
    )
    closed, code = journal.close_manual_trade(
        signal_id=outcome["signal_id"],
        actual_exit=101.0,
        result="WIN",
        actual_exit_fee_quote=1.0,
        actual_spread_cost_quote=0.8,
        actual_slippage_cost_quote=0.3,
    )
    assert code == "closed"
    assert closed["gross_pnl_rr"] == pytest.approx(0.2)
    assert closed["pnl_rr"] == pytest.approx(-0.03)
    assert closed["result"] == "WIN"
    assert closed["net_result"] == "LOSS"
    assert journal.manual_trade_performance()["losses"] == 1
    learning_record = journal.learning_records(source="manual")[0]
    assert learning_record["result"] == "LOSS"
    assert learning_record["win"] is False



def test_limit_signal_is_not_tracked_until_entry_price_is_reached(tmp_path):
    journal = TradeJournal(db_path=tmp_path / "entry.sqlite")
    opened = 1_700_000_000_000
    outcome = journal.register_signal_outcome(
        symbol="BTC/USDT:USDT", direction="LONG",
        entry=100.0, stop_loss=99.0, tp1=101.0,
        opened_at=opened,
        payload={"execution_costs": {"entry_type": "LIMIT"}},
    )

    untouched = _precise_candle(1, high=100.8, low=100.2, close=100.5)
    assert journal.resolve_signal_outcome(outcome, [untouched]) is None
    assert outcome["status"] == "PENDING"
    assert outcome["entry_reached"] is False

    # This candle crosses both entry and SL. The first entry-touch candle is
    # deliberately not allowed to prove an intrabar stop-out.
    entry_touch = _precise_candle(2, high=100.2, low=98.5, close=99.0)
    assert journal.resolve_signal_outcome(outcome, [untouched, entry_touch]) is None
    assert outcome["entry_reached"] is True
    assert outcome["entry_reached_at"] == entry_touch.time
    assert outcome["status"] == "PENDING"

    later_stop = _precise_candle(3, high=99.5, low=98.5, close=99.0)
    resolved = journal.resolve_signal_outcome(outcome, [untouched, entry_touch, later_stop])
    assert resolved["status"] == "SL"
    assert resolved["hit_sl"] is True


def test_market_signal_is_marked_as_reference_not_exchange_fill(tmp_path):
    journal = TradeJournal(db_path=tmp_path / "market.sqlite")
    outcome = journal.register_signal_outcome(
        symbol="ETH/USDT:USDT", direction="SHORT",
        entry=100.0, stop_loss=101.0, tp1=99.0,
        opened_at=1_700_000_000_000,
        payload={"execution_costs": {"entry_type": "MARKET"}},
    )
    assert outcome["entry_reached"] is True
    assert outcome["entry_tracking_source"] == "market_reference"
    assert "fill" not in outcome["entry_tracking_source"]


def test_daily_report_shows_tp1_as_hit_while_following_later_targets():
    now = datetime.now(ZoneInfo("Europe/Istanbul"))
    outcome = {
        "signal_id": "ATL-TP1-001",
        "symbol": "BTC/USDT:USDT",
        "direction": "LONG",
        "status": "PENDING",
        "opened_at": int(now.timestamp() * 1000),
        "entry_reached": True,
        "entry_tracking_source": "closed_ohlc",
        "tps_hit": [1],
        "tp1": 101.0,
        "tp2": 102.0,
        "tp3": 103.0,
        "realized_r": 0.5,
        "payload": {"strategy": "SMC"},
    }

    report = format_daily_signal_report([outcome], now=now)

    assert "TP1 alındı, TP2/TP3 takipte: 1" in report
    assert "TP1 ALINDI  |  TP2/TP3 TAKİPTE" in report
    assert "Net: +0.00R" in report  # Açık sinyal kapanan net toplama eklenmez.
    assert "TP1 kısmi hedef olarak kaydedilir" in report


def test_telegram_signal_card_uses_compact_trade_plan_layout():
    card = {
        "symbol": "BTC/USDT:USDT",
        "strategy": "SMC",
        "direction": "LONG",
        "entry_type": "LIMIT",
        "decision_action": "EXECUTE",
        "entry": 65000.0,
        "stop_loss": 64500.0,
        "tp_levels": [66000.0, 67000.0, 68000.0],
        "net_rr": 1.8,
    }

    message = _format_telegram_card(card)

    assert "ATLAS | BTC/USDT — LONG" in message
    assert "Strateji: SMC" in message
    assert "Giriş (LIMIT): 65000.0" in message
    assert "SL: 64500.0" in message
    assert "TP1: 66000.0" in message
    assert "TP3: 68000.0" in message
    assert "Net RR: +1.80R" in message
    assert "LIMIT giriş bekleniyor" in message

def test_signal_performance_reports_cumulative_profit_loss_r(tmp_path):
    journal = TradeJournal(db_path=tmp_path / "signals.sqlite")
    journal._signal_outcomes = [
        {"status": "TP2", "final_result": "WIN", "realized_r": 1.25},
        {"status": "SL", "final_result": "LOSS", "realized_r": -1.0},
        {"status": "TP1", "final_result": "PARTIAL", "realized_r": 0.5},
    ]

    performance = journal.signal_performance()
    assert performance["positive_r"] == 1.75
    assert performance["negative_r"] == -1.0
    assert performance["net_r"] == 0.75


def test_short_stop_r_cost_is_not_charged_twice(tmp_path):
    journal = TradeJournal(db_path=tmp_path / "stop_r.sqlite")
    outcome = journal.register_signal_outcome(
        symbol="BTC/USDT:USDT", direction="SHORT", entry=100.0,
        stop_loss=101.0, tp1=98.0, opened_at=1_700_000_000_000,
        payload={"execution_costs": {
            "model": "per_fill_maker_taker_with_market_friction",
            "entry_type": "LIMIT", "maker_fee_rate": 0.0002,
            "taker_fee_rate": 0.0005, "spread_rate": 0.0002,
            "slippage_rate": 0.0003,
        }},
    )
    outcome["entry_reached"] = True
    outcome["realized_r"] = -1.0
    outcome["hit_sl"] = True
    first = journal._finalize_signal_outcome(outcome)
    assert first["gross_realized_r"] == pytest.approx(-1.0)
    assert first["realized_r"] == pytest.approx(-1.121, abs=0.0001)
    assert first["initial_risk_distance"] == 1.0
    second = journal._finalize_signal_outcome(first)
    assert second["realized_r"] == first["realized_r"]
    assert second["gross_realized_r"] == -1.0


def test_cost_and_gross_share_the_saved_four_target_fill_quantities():
    from telegram_tracking import CandleSimulation, tracked_cost_summary

    plan = dict(entry=.04814, stop_loss=.04883, direction="SHORT", trailing_stop=.04814,
                tp1=.04746, tp2=.04753, tp3=.04659, tp4=.03843,
                tps_hit=[1, 2, 3], hit_sl=True, partial_weights=[.40, .20, .24, .16],
                payload={"execution_costs": {
                    "model": "per_fill_maker_taker_with_market_friction", "entry_type": "LIMIT",
                    "partial_exit_weights": {"tp1": .20, "tp2": .40, "tp3": .24, "tp4": .16},
                }})
    risk = plan["stop_loss"] - plan["entry"]
    target_notional = .40 * plan["tp1"] + .20 * plan["tp2"] + .24 * plan["tp3"]
    stop_notional = .16 * plan["entry"]
    plan["realized_r"] = (.84 * plan["entry"] - target_notional) / risk
    gross = plan["realized_r"]
    expected_fee = ((plan["entry"] + target_notional) * .0002 + stop_notional * .0005) / risk
    expected_friction = stop_notional * (.0002 + .0003) / risk
    sim = CandleSimulation()
    sim._finalize_signal_outcome(plan)
    assert plan["fee_rr"] == round(expected_fee, 4)
    assert plan["spread_slippage_rr"] == round(expected_friction, 4)
    assert plan["realized_r"] == round(gross - expected_fee - expected_friction, 4)
    assert "Gate komisyonu ve fonlama bu sinyal kaydında doğrulanmadı." in tracked_cost_summary(plan)


def test_cost_fallback_uses_model_allocations_when_tracking_lacks_weights():
    from telegram_tracking import CandleSimulation

    plan = dict(tp1=101, tp2=102, tp3=103, payload={"execution_costs": {
        "model": "per_fill_maker_taker_with_market_friction",
        "partial_exit_weights": {"tp1": .6, "tp2": .3, "tp3": .1},
    }})
    assert CandleSimulation()._norm_partial_weights(plan) == pytest.approx([.6, .3, .1])
