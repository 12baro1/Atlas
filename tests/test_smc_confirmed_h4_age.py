import pytest

from engine import _h4_structure_with_confirmed_age
from strategies.smc.strategy import _mandatory_confluence_reason


def snapshot(rows):
    return dict(smc_h4_structure=rows,
                smc_fvg=[{"from": 99, "to": 101, "type": "BULLISH"}])


@pytest.mark.parametrize(("age","reason"), [(30,None), (31,"SMC_CHoCH_STALE")])
def test_boundary_uses_later_of_pivot_confirmation_and_close_break(age, reason):
    event={"choch": True, "direction": "BULLISH", "index": 12, "break_index": 15, "confirmation_index": 17}
    rows=_h4_structure_with_confirmed_age([event],[object()]*(18+age))
    assert rows[0]["age_bars"] == age
    assert _mandatory_confluence_reason(snapshot(rows),"LONG",100)==reason
    assert "age_bars" not in event


def test_later_close_break_and_unconfirmed_fields_are_handled_separately():
    known={"choch":True,"direction":"BULLISH","break_index":19,"confirmation_index":17}
    unknown={**known,"break_index":None}
    future={**known,"confirmation_index":21}
    other={**known,"choch":False}
    rows=_h4_structure_with_confirmed_age([known,unknown,future,other],[object()]*20)
    assert rows[0]["age_bars"]==0
    assert all("age_bars" not in x for x in rows[1:])
    assert len(rows)==4
