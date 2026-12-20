from copy import deepcopy
from types import SimpleNamespace

import pytest

from core.candle import Candle
from pusula import prova_gate as gate
from pusula.prova import (DAY, HISTORY, HORIZON, MODEL, STEP, Plan, neighbors,
                          paired, rehearse, stats)
from target_ladder import FOUR_WEIGHTS
from tests.test_opportunity_pool_hardening import _make_validated_candidate
from tests.test_scan_virtual_portfolio import BTC, pool, service

END = 1800000000000


def setup(side="LONG"):
    sign = 1 if side == "LONG" else -1
    costs = dict(model=MODEL, maker_fee_rate=.0002, taker_fee_rate=.00055,
                 slippage_rate=.0003, spread_rate=.0002, partial_exit_weights=dict(FOUR_WEIGHTS))
    return SimpleNamespace(strategy_id="smc", model_id=None, entry_type="LIMIT", entry_price=100.,
                           stop_loss=100.-2*sign, direction=side, tp1=100.+sign, tp2=100.+2*sign,
                           tp3=100.+4*sign, tp4=100.+6*sign, execution_costs=costs)


def tape():
    return [Candle(END + (i-HISTORY)*STEP, 100., 100.8, 99.5, 100.5, 1.) for i in range(HISTORY)]


def path():
    return [Candle(END+i*STEP, 100.5, 100.8, 100.1, 100.6, 1.) for i in range(HORIZON)]


@pytest.mark.parametrize("side", ["LONG", "SHORT"])
def test_same_fill_separate_exits_costs_and_no_target_on_entry_wick(side):
    plan = Plan.from_setup(setup(side))
    bars = path()
    bars[1].low, bars[1].high = 99., 108.
    bars[2].high = 101.1
    bars[3].low = 97.
    if side == "SHORT":
        bars = [Candle(b.time, 200-b.open, 200-b.low, 200-b.high, 200-b.close, 1.) for b in bars]
    frozen = deepcopy(bars)
    result = paired(plan, bars, 100., 100.)
    assert bars == frozen and result["offset"] == 1
    a, b = result["ladder"], result["first"]
    assert a["levels"] == [1] and b["levels"] == [1]
    partial = (.02 + plan.first*.2*.0002 + plan.stop*.8*.00105)/2
    assert a["net"] == pytest.approx(-.7-partial)
    assert a["stress"] == pytest.approx(-.7-2*partial)
    assert b["net"] == pytest.approx(.5-(100+plan.first)*.0002/2)


def test_latency_marketability_strict_limit_window_and_timeout():
    plan = Plan.from_setup(setup())
    bars = path()
    bars[0].low = 99.
    bars[1].low = 100.
    bars[9].low = 99.
    assert paired(plan, bars, 1, 1)["state"] == "UNFILLED"
    bars[8].low = 99.
    assert paired(plan, bars, 1, 1)["ladder"]["reason"] == "TIME_EXIT"
    bars[1].open = 100.
    assert paired(plan, bars, 1, 1)["state"] == "MISSED"
    bars[1].open = 100.5
    bars[0].high = 101.
    assert paired(plan, bars, 1, 1)["state"] == "PASSED"


def test_price_order_and_adverse_open_gap():
    item = setup()
    item.tp1 = 103
    plan = Plan.from_setup(item)
    assert plan.first == 102
    bars = path()
    bars[1].low = 99.
    bars[2].high = 102.5
    bars[3].open = bars[3].low = 96.
    result = paired(plan, bars, 100, 100)
    assert result["first"]["net"] > .95
    assert result["ladder"]["levels"] == [2]
    assert result["ladder"]["net"] < -.8
    bars[1].low = 97.
    assert paired(plan, bars, 100, 100)["first"]["net"] < -1.


def test_non_overlapping_matches_and_embargo():
    bars = tape()
    picks = neighbors(bars)
    idx = sorted(i for _, i in picks)
    assert len(idx) == 40 and idx[-1]+HORIZON <= HISTORY-DAY
    assert all(b - a >= HORIZON for a, b in zip(idx, idx[1:]))
    # Changing a future price cannot affect this particular match distance.
    bars[idx[0]].high = 200.
    assert (0., idx[0]) in neighbors(bars)
    bars[idx[0]] = None
    out = rehearse(Plan.from_setup(setup()), bars, END)
    assert out["missing"] == 1 and out["omitted"] == 1 and len(out["rows"]) == 39


def test_invalid_timestamps_costs_or_prices_and_stale_query():
    bars = tape()
    plan = Plan.from_setup(setup())
    for key, value in [("time", END), ("volume", 0.), ("low", float("nan")), ("close", True)]:
        bad = deepcopy(bars[-1])
        setattr(bad, key, value)
        with pytest.raises(ValueError):
            rehearse(plan, [*bars[:-1], bad], END)
    with pytest.raises(ValueError):
        rehearse(plan, [*bars[:-1], None], END)
    with pytest.raises(ValueError):
        rehearse(plan, [None]*5 + bars[5:], END)
    item = setup()
    del item.execution_costs["maker_fee_rate"]
    with pytest.raises(ValueError):
        Plan.from_setup(item)
    bars[-1].close = 100.
    assert rehearse(plan, bars, END)["state"] == "CROSSED"


def test_means_only_use_filled_paths_and_remove_best():
    r = [dict(state="UNFILLED"), dict(state="MISSED")]
    assert stats(r, "first") == {"n": 0}
    r.extend(dict(state="FILLED", first=dict(net=n, stress=n-.2)) for n in (-1., .5, 3.))
    result = stats(r, "first")
    assert result["n"] == 3 and result["wins"] == 2
    assert result["without_best"] == -.25


def test_chat_reads_cache_and_rechecks_candidate_and_time(pool, monkeypatch):
    gate.history.cache_clear()
    calls = []
    def load(name, tf, start, end):
        calls.append((name, tf, start, end))
        return [dict(t=t, o="100.2", h="100.8", l="99.5", c="100.5", v=2)
                for t in reversed(range(start, end, 900))]
    monkeypatch.setattr(gate, "candles", load)
    monkeypatch.setattr(gate.time, "time", lambda: END/1000)
    chat = service()
    chat.runtime.normalize_symbol.return_value = BTC
    assert "BEKLE" in chat.execute_command("/prova BTC") and not calls
    assert chat._analysis_symbol_for_command("/prova BTC") == "PROVA"
    item = _make_validated_candidate(pool, "p")
    vars(item).update(vars(setup()))
    frozen = deepcopy(item)
    assert "/prova BTC" in chat.execute_command("/prova") and not calls
    text = chat.execute_command("/prova@atlas BTC")
    assert "Dört hedef" in text and "İlk hedefte tamamı" in text
    assert len(calls) == 3 and item == frozen
    assert max(x[-1] for x in calls) == END // 1000
    assert text == chat.execute_command("/prova BTC") and len(calls) == 3
    cache = gate.history
    def update(name, end):
        item.entry_price = 99.
        return cache(name, end)
    monkeypatch.setattr(gate, "history", update)
    assert "geçersiz" in chat.execute_command("/prova BTC")
    monkeypatch.setattr(gate.time, "time", lambda: (END+STEP)/1000)
    assert "yenilenmedi" in chat.execute_command("/prova BTC")
    cache.cache_clear()


def test_gate_outage_and_duplicate_timestamps(pool, monkeypatch):
    monkeypatch.setattr(gate.time, "time", lambda: END/1000)
    item = _make_validated_candidate(pool, "p")
    vars(item).update(vars(setup()))
    row = dict(t=(END-STEP)//1000, o=100., l=100., h=101., c=101., v=1.)
    monkeypatch.setattr(gate, "candles", lambda *a: [row, row])
    with pytest.raises(ValueError):
        gate._page("BTC", END)
    def outage(*args):
        raise TimeoutError
    monkeypatch.setattr(gate, "candles", outage)
    assert "BEKLE" in gate.observe(pool, BTC)


def test_recorded_slots_are_chronological_not_selected_by_exit_time(monkeypatch):
    from pusula import prova_replay as replay
    item = setup()
    row = {**vars(item), "entry": item.entry_price,
           "risk_plan": dict(item.execution_costs, cost_model=MODEL)}
    until = END + HORIZON*STEP
    bars = tape() + path()
    monkeypatch.setattr(replay, "series", lambda *_: {b.time: b for b in bars})
    result = replay.replay(None, [(END//1000, "LTC", row), (END//1000, "ADA", row),
                                  ((END+STEP)//1000, "ADA", row), (until//1000, "LTC", row)])
    assert result["raw"] == 4 and result["non_overlapping"] == 2
    first, last = result["rows"]
    assert first["symbol"] == "ADA" and first["actual"]["state"] == "UNFILLED"
    assert last["state"] == "UNPRICED" and "actual" not in last


def test_sparse_history_rejects_ranking_and_moved_stop():
    from pusula.prova_gate import describe
    plan = Plan.from_setup(setup())
    bars = path()
    bars[1].low = 99.
    bars[2].high, bars[2].low = 105., 99.9
    result = paired(plan, bars, 100., 100.)
    assert result["ladder"]["reason"] == "TRAILING_STOP"
    assert result["ladder"]["levels"] == [1, 2, 3]
    rows = [result]
    trial = dict(state="REPLAY", rows=rows, missing=0, ladder=stats(rows, "ladder"),
                 first=stats(rows, "first"))
    assert "BEKLE" in describe("ADA", plan, END, trial)


def test_first_target_giveback_is_counted_only_on_fills():
    plan = Plan.from_setup(setup())
    bars = path()
    bars[1].low, bars[2].high, bars[3].low = 99., 101.1, 97.
    rows = [paired(plan, bars, 100., 100.), {"state": "UNFILLED"}]
    report = dict(state="REPLAY", rows=rows, missing=0, ladder=stats(rows, "ladder"),
                  first=stats(rows, "first"))
    assert "İlk hedefe ulaşan 1 işlemden 1 tanesi" in gate.describe("BTC", plan, END, report)


def test_read_does_not_outlive_its_candle(pool, monkeypatch):
    monkeypatch.setattr(gate.time, "time", lambda: END/1000)
    item = _make_validated_candidate(pool, "p")
    vars(item).update(vars(setup()))

    def slow_read(name, end):
        monkeypatch.setattr(gate.time, "time", lambda: (END+STEP)/1000)
        return tape()

    monkeypatch.setattr(gate, "history", slow_read)
    assert "geçersiz" in gate.observe(pool, BTC)
    assert "BEKLE" in gate.shortlist(pool)


@pytest.mark.parametrize("side", ["LONG", "SHORT"])
def test_default_three_targets_use_saved_weights_and_break_even_after_tp2(side):
    item = setup(side)
    item.tp4 = None
    with pytest.raises(ValueError):
        Plan.from_setup(item)  # Never reinterpret four shares as three.
    item.execution_costs["partial_exit_weights"] = dict(tp1=.5, tp2=.3, tp3=.2)
    plan = Plan.from_setup(item)
    bars = path()
    bars[1].low, bars[2].high, bars[2].low = 99., 103., 99.9
    if side == "SHORT":
        bars = [Candle(b.time, 200-b.open, 200-b.low, 200-b.high, 200-b.close, 1.) for b in bars]
    result = paired(plan, bars, 100, 100)
    a = result["ladder"]
    assert a["levels"] == [1, 2] and a["reason"] == "TRAILING_STOP"
    assert a["net"] + a["cost"] == pytest.approx(.55)
    rows = [result]
    trial = dict(state="REPLAY", rows=rows, missing=0, ladder=stats(rows, "ladder"),
                 first=stats(rows, "first"))
    msg = gate.describe("BTC", plan, END, trial)
    assert "Üç hedef" in msg and "dört" not in msg.lower()


@pytest.mark.parametrize("side", ["LONG", "SHORT"])
@pytest.mark.parametrize("offset", [1, 2, 8])
def test_target_open_blocks_later_limit_even_when_bar_crosses_entry(side, offset):
    bars = path()
    bars[offset].open = bars[offset].high = 102.
    bars[offset].low = 99.
    if side == "SHORT":
        bars = [Candle(b.time, 200-b.open, 200-b.low, 200-b.high, 200-b.close, 1.) for b in bars]
    assert paired(Plan.from_setup(setup(side)), bars, 1., 1.) == {"state": "PASSED"}


def test_terminal_dispatch_uses_same_read_only_pool(pool, monkeypatch):
    from atlas_tui import AtlasTUIApp, _is_supported_input
    from unittest.mock import Mock
    assert _is_supported_input("prova") and _is_supported_input("prova BTC")
    assert not _is_supported_input("prova BTC ETH")
    monkeypatch.setattr(gate.time, "time", lambda: END/1000)
    item = _make_validated_candidate(pool, "p")
    vars(item).update(vars(setup()))
    saved = deepcopy(item)
    monkeypatch.setattr(gate, "history", lambda name, end: tape())
    app = Mock()
    app.runtime._opportunity_pool.return_value = pool
    app.runtime.normalize_symbol.return_value = BTC
    for command, expected in [("prova", "/prova BTC"), ("prova BTC", "PROVA · BTC LONG"),
                              ("/prova btc", "PROVA · BTC LONG")]:
        AtlasTUIApp._run_command(app, command)
        assert expected in app.call_from_thread.call_args.args[1]
    app.runtime.analyze_symbol.assert_not_called()
    assert item == saved
