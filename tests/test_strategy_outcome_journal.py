import json

from strategy_outcome_journal import StrategyOutcomeJournal


def test_journal_persists_and_aggregates_is_oos_separately(tmp_path):
    path = tmp_path / "outcomes.jsonl"
    journal = StrategyOutcomeJournal(str(path))
    for index, value in enumerate([0.8, -0.4, 0.5, -0.2], start=1):
        result = journal.record_outcome(
            strategy_id="trend_pullback",
            trade_id=f"is-{index}",
            run_id="run-1",
            run_created_at_ms=1_700_200_000_000,
            split="is",
            net_r=value,
            gross_r=value + 0.1,
            cost_r=0.1,
            cost_model_id="maker-taker-spread-slip-v1",
            closed_at_ms=1_700_000_000_000 + index,
            costs_included=True,
            symbol="BTC/USDT:USDT",
            source_revision="test-rev",
            regime="TREND",
        )
        assert result["accepted"] is True
    for index, value in enumerate([0.6, -0.3, 0.4], start=1):
        journal.record_outcome(
            strategy_id="trend_pullback",
            trade_id=f"oos-{index}",
            run_id="run-1",
            run_created_at_ms=1_700_200_000_000,
            split="oos",
            exit_reason="STOP" if index == 2 else "TP3",
            net_r=value,
            gross_r=value + 0.1,
            cost_r=0.1,
            cost_model_id="maker-taker-spread-slip-v1",
            closed_at_ms=1_700_100_000_000 + index,
            costs_included=True,
            symbol="BTC/USDT:USDT",
            source_revision="test-rev",
            regime="TREND",
        )

    stats = StrategyOutcomeJournal(str(path)).performance_snapshot()["trend_pullback"]
    assert stats["is_trades"] == 4
    assert stats["oos_trades"] == 3
    assert stats["is_expectancy_r"] == 0.175
    assert stats["oos_expectancy_r"] > 0
    from statistics import stdev
    assert stats["oos_expectancy_std_r"] == round(stdev([0.6, -0.3, 0.4]), 8)
    assert stats["is_profit_factor"] > 1
    assert stats["oos_drawdown_r"] == 0.3
    assert stats["oos_stop_before_tp1_pct"] == 33.33


def test_journal_rejects_outcomes_without_reconciled_costs_and_duplicate_ids(tmp_path):
    journal = StrategyOutcomeJournal(str(tmp_path / "outcomes.jsonl"))
    payload = dict(
        strategy_id="smc", trade_id="same", run_id="run-1",
        run_created_at_ms=1000, split="is", net_r=0.9,
        gross_r=1.0, cost_r=0.1, cost_model_id="maker-taker-v1",
        closed_at_ms=1000, symbol="BTC/USDT:USDT", source_revision="test",
    )
    assert journal.record_outcome(**payload, costs_included=False)["accepted"] is False
    assert journal.record_outcome(**payload, costs_included=True)["accepted"] is True
    assert journal.record_outcome(**payload, costs_included=True)["reason"] == "duplicate_trade_id"
    inconsistent = dict(payload, trade_id="bad-cost", net_r=1.0)
    assert journal.record_outcome(**inconsistent, costs_included=True)["accepted"] is False


def test_journal_rejects_unknown_strategy_and_non_finite_r(tmp_path):
    journal = StrategyOutcomeJournal(str(tmp_path / "outcomes.jsonl"))
    common = dict(
        trade_id="x", run_id="run-1", run_created_at_ms=1000,
        split="is", closed_at_ms=1000, costs_included=True,
        gross_r=1.1, cost_r=0.1, cost_model_id="cost-v1",
    )
    assert journal.record_outcome(strategy_id="made_up", net_r=1, **common)["accepted"] is False
    assert journal.record_outcome(strategy_id="smc", net_r=float("nan"), **common)["accepted"] is False


def test_journal_ignores_corrupt_lines(tmp_path):
    path = tmp_path / "outcomes.jsonl"
    path.write_text("{bad json\n", encoding="utf-8")
    journal = StrategyOutcomeJournal(str(path))
    assert journal.performance_snapshot() == {}


def test_journal_accepts_net_funding_credit_as_negative_cost(tmp_path):
    journal = StrategyOutcomeJournal(str(tmp_path / "funding-credit.jsonl"))
    result = journal.record_outcome(
        strategy_id="trend_pullback",
        trade_id="funding-credit",
        run_id="run-credit",
        run_created_at_ms=2_000,
        split="oos",
        net_r=1.05,
        gross_r=1.0,
        cost_r=-0.05,
        funding_pnl_r=0.10,
        cost_model_id="fees-spread-slip-minus-funding-v2",
        closed_at_ms=1_900,
        costs_included=True,
        symbol="BTC/USDT:USDT",
        source_revision="test-rev",
        regime="TREND",
    )
    assert result["accepted"] is True
    assert result["record"]["cost_r"] == -0.05
    assert result["record"]["trading_cost_r"] == 0.05
    assert result["record"]["funding_pnl_r"] == 0.10
    assert journal.performance_snapshot()["trend_pullback"]["oos_stop_before_tp1_pct"] is None


def test_performance_revision_changes_with_model_or_execution_logic_not_docs(tmp_path):
    from strategy_outcome_journal import _FINGERPRINT_FILES, _strategy_revision

    for name in _FINGERPRINT_FILES:
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("# baseline")
    model = tmp_path / "strategies/smc/models/mean_reversion.py"
    model.parent.mkdir(parents=True)
    model.write_text("# first logic")
    (tmp_path / "shared").mkdir()
    before = _strategy_revision(tmp_path)
    assert before.startswith("sha256:")
    (tmp_path / "README.md").write_text("Docs do not change the result")
    assert _strategy_revision(tmp_path) == before
    model.write_text("# new logic")
    changed = _strategy_revision(tmp_path)
    assert changed != before
    (tmp_path / "backtest_runner.py").write_text("# new execution rule")
    assert _strategy_revision(tmp_path) != changed
