"""Check evidence quality, correlation limits, and unchanged trading rules."""
from config import Config
from strategy_lab import SMCModelSuite
from strategies.smc.models import trend, orderflow
from strategies.smc.models.evidence import apply_support_to_smc, publish
from tests.test_smc_only_live import _native


def _trend(direction="LONG", adx=30, slope=1.5):
    return {"direction": direction, "adx": adx, "slope_atr": slope}


def test_price_motors_share_one_budget_and_real_orders_are_separate():
    plan = {"direction": "LONG", "strength": 80}
    apply_support_to_smc(plan, {
        "smc": {"direction": "LONG"}, "trend_pullback": _trend(),
        "volatility_breakout": {"direction": "LONG", "acceptance": "ACCEPTED", "compression": True},
        "mean_reversion": {"direction": "LONG", "zscore": -2, "rsi": 37},
        "killzone": {"direction": "LONG", "state": "CONFIRMED", "directional_break_count": 5},
        "orderflow_momentum": {"direction": "LONG", "imbalance": .2, "trade_delta": .15, "footprint_confirmed": True},
    })
    assert plan["strength"] == 83
    assert plan["smc_evidence_groups"]["price_structure"] == {
        "support": "killzone", "oppose": None, "points": 2}
    assert plan["smc_evidence_groups"]["orderflow"]["points"] == 1


def test_weak_and_missing_inputs_do_not_get_full_or_negative_votes():
    weak = {"direction": "LONG", "strength": 80}
    apply_support_to_smc(weak, {"trend_pullback": _trend(adx=16, slope=.15)})
    assert weak["strength"] == 80.55
    apply_support_to_smc(weak, {
        "trend_pullback": _trend(adx=float("nan")), "not_a_motor": {"direction": "SHORT"},
        "killzone": {"direction": "SHORT", "state": "UNCONFIRMED", "directional_break_count": 2},
        "orderflow_momentum": {"direction": "SHORT", "imbalance": .3, "trade_delta": -.1},
    })
    assert weak["strength"] == 80
    assert not weak["smc_supporting_motors"] and not weak["smc_opposing_motors"]


def test_opposition_uses_one_best_vote_per_side_not_majority():
    plan = {"direction": "LONG", "strength": 80}
    apply_support_to_smc(plan, {
        "trend_pullback": _trend(),
        "mean_reversion": {"direction": "LONG", "zscore": -2, "rsi": 37},
        "killzone": {"direction": "SHORT", "state": "CONFIRMED", "directional_break_count": 1},
    })
    assert plan["strength"] == 79.5
    assert plan["smc_evidence_groups"]["price_structure"] == {
        "support": "trend_pullback", "oppose": "killzone", "points": -.5}


def test_ablation_changes_real_pool_order_without_changing_setup_or_risk(monkeypatch, tmp_path):
    from atlas_runtime import AtlasRuntime
    from opportunity_pool import OpportunityPool

    monkeypatch.setattr(Config, "KILLZONE_ENABLED", False)
    def evaluate(symbol, quality):
        result = _native(True)
        result["signal"]["confidence"] = quality
        return SMCModelSuite().analyze({"symbol": symbol, "current_price": 100.5}, smc_result=result)["selected"]

    btc, eth = "BTC/USDT:USDT", "ETH/USDT:USDT"
    without = evaluate(btc, 79)
    control = evaluate(eth, 80)
    monkeypatch.setattr(trend, "analyze_evidence", lambda data: publish(data, "trend_pullback", "LONG", adx=30, slope_atr=1.5))
    monkeypatch.setattr(orderflow, "analyze_evidence", lambda data: publish(
        data, "orderflow_momentum", "LONG", imbalance=.2, trade_delta=.15, footprint_confirmed=True))
    enabled = evaluate(btc, 79)
    assert enabled["strength"] == 81.5 and without["strength"] == 79
    assert all(enabled[key] == without[key] for key in (
        "strategy_id", "trade_model_id", "entry", "direction", "stop_loss", "tp1", "tp2", "tp3",
        "estimated_net_rr", "risk_validation"))
    runtime = AtlasRuntime.__new__(AtlasRuntime)
    pool = OpportunityPool(base_path=tmp_path / "pool", auto_persist=False)
    try:
        def store(plan, symbol):
            row = runtime._setup_to_candidate(plan, symbol)
            pool.add_candidate(row)
            pool.validate_candidate(row.setup_id)
            return row.setup_id
        prior_id = store(without, btc)
        store(control, eth)
        assert pool.get_best_setups(native_only=True)[0].symbol == eth
        assert store(enabled, btc) == prior_id  # refresh, no duplicate or lifecycle reset
        rows = pool.get_best_setups(native_only=True)
        assert [row.symbol for row in rows] == [btc, eth]
        assert rows[0].confidence == 81.5
    finally:
        pool.stop()


def test_quality_cap_does_not_reset_original_base():
    plan = {"direction": "LONG", "strength": 99.5}
    pool = {"trend_pullback": _trend()}
    apply_support_to_smc(plan, pool)
    apply_support_to_smc(plan, pool)
    assert plan["strength"] == 100
    assert plan["smc_base_quality"] == 99.5 and plan["smc_evidence_quality_adjustment"] == .5
    assert len(plan["reasons"]) == 1


def test_single_symbol_card_explains_native_quality_and_evidence(monkeypatch):
    from telegram_command_service import _format_telegram_card
    from utils.signal_card import build_selected_strategy_card

    monkeypatch.setattr(Config, "KILLZONE_ENABLED", False)
    monkeypatch.setattr(trend, "analyze_evidence", lambda data: publish(
        data, "trend_pullback", "LONG", adx=30, slope_atr=1.5))
    lab = SMCModelSuite().analyze({"symbol": "BTC/USDT:USDT", "current_price": 100.5}, smc_result=_native(True))
    card = build_selected_strategy_card({"symbol": "BTC/USDT:USDT", "strategy_lab": lab})
    assert card["setup_quality"] == card["confidence"] == 81.5
    assert "Kalite puanı · 81.5 (SMC 80, kanıt +1.5)" in _format_telegram_card(card)
