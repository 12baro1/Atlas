"""Entry confirmation, decision timestamps, and read-only chat integration."""
import time
from copy import deepcopy

import pytest

from config import Config
from core.candle import Candle
from pusula.entry_check import WIDTH, assess, describe, status
from pusula.seyir_audit import panel
from pusula.seyir_v2 import review
from tests.test_opportunity_pool_hardening import _make_validated_candidate
from tests.test_scan_virtual_portfolio import pool, service
from tests.test_seyir_v2 import BTC, NOW, market, plan


def data(side="LONG", age=1):
    snapshot = market(side)
    bars = [Candle(NOW+(i-24)*WIDTH,100.,101.,99.,100.,1) for i in range(24)]
    event = bars[-1-age]
    event.low = 98.
    if age:
        bars[-1].high, bars[-1].close = 102.,101.5
    if side == "SHORT":
        for b in bars:
            b.high,b.low,b.close = 200-b.low,200-b.high,200-b.close
    snapshot["15m"] = bars
    return snapshot


@pytest.mark.parametrize("side", ["LONG","SHORT"])
def test_requires_distinct_closed_candle_and_exact_threshold(side):
    d = data(side,0)
    assert assess(d,side,NOW)["state"] == "WAIT"
    d["15m"].append(Candle(NOW,100,108,94,107,1))
    assert assess(d,side,NOW)["state"] == "WAIT"
    d = data(side)
    note = review(d,plan(side))
    assert status(note) == "CONFIRMED"
    assert "Dönüş teyitli" in describe(note,BTC,side,NOW)
    for now in (NOW-1,NOW+WIDTH):
        assert "BEKLE" in describe(note,BTC,side,now)
    d["15m"][-1].close = note["sweep_15m"]["trigger"]
    assert assess(d,side,NOW)["state"] == "WAIT"
    note["sweep_15m"]["swept_at"] = NOW
    assert status(note) == "UNKNOWN"


def test_ambiguous_retest_invalid_close_and_timeout():
    d = data()
    d["15m"][-2].high = 102
    assert assess(d,"LONG",NOW)["state"] == "BOTH"
    for attr,value in (("low",98.),("close",99.)):
        d = data(age=2)
        setattr(d["15m"][-2],attr,value)
        assert assess(d,"LONG",NOW)["state"] == "LOST"
    d = data(age=3)
    assert assess(d,"LONG",NOW)["state"] == "CONFIRMED"
    d["15m"][-1].close = 100
    assert assess(d,"LONG",NOW)["state"] == "EXPIRED"
    assert assess(data(age=4),"LONG",NOW)["state"] == "NONE"


@pytest.mark.parametrize("field,value", [("time",NOW),("close",float("nan")),("volume",0)])
def test_damaged_history_never_confirms(field,value):
    d = data()
    setattr(d["15m"][1],field,value)
    assert assess(d,"LONG",NOW) == {}
    assert status(review(d,plan())) == "UNKNOWN"


def test_read_only_entry_commands_and_stale_note(pool,monkeypatch):
    monkeypatch.setattr(time,"time",lambda: NOW/1000)
    monkeypatch.setattr(Config,"SEYIR_V2_SHADOW",True)
    chat = service()
    chat.runtime.normalize_symbol.return_value = BTC
    assert "BEKLE" in chat.execute_command("/giris")
    item = _make_validated_candidate(pool,"ABC")
    item.seyir_v2 = review(data(),plan())
    original = deepcopy(item)
    assert "Dönüş teyitli" in chat.execute_command("/giris")
    text = chat.execute_command("/giris@atlas BTC")
    assert "15 dk teyit eşiği · 101 üstü" in text and "/setup BTC" in text
    assert chat.execute_command("/giriş BTC") == text
    assert "Kullanım" in chat.execute_command("/giris BTC SOL")
    assert not pool.tracking.tracked(chat.chat_id) and original == item
    monkeypatch.setattr(time,"time",lambda: NOW/1000+900)
    assert "Dönüş teyitli" not in chat.execute_command("/giris BTC")
    monkeypatch.setattr(Config,"SEYIR_V2_SHADOW",False)
    assert "kapalı" in chat.execute_command("/giris")


def test_panel_excludes_unmeasured_history_and_manual_closes():
    note = review(data(),plan())
    row = dict(strategy_id="smc",direction="LONG",status="SL",opened_at=NOW,
               entry_reached_at=NOW+1,resolved_at=NOW+WIDTH,execution_cost_rr=.1,
               realized_r=-1.1,gross_realized_r=-1,seyir_v2=note)
    tracked = [(BTC,1,"CLOSED",row),(BTC,2,"CLOSED",dict(row,exit_reason="MANUAL_CLOSE")),
               (BTC,3,"CLOSED",dict(row,seyir_v2=dict(note,sweep_15m=None)))]
    lines = "\n".join(panel(tracked))
    assert "15 dk dönüş · veri 1/2" in lines and "Teyitli · 1 işlem · -1.10R" in lines
