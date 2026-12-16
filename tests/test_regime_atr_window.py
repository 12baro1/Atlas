import pytest

from core.candle import Candle
from shared.analysis_services import _atr, _atr_window


@pytest.mark.parametrize("size", [0, 14, 15, 16, 95, 96, 300])
def test_wilder_window_matches_individual_prefixes(size):
    bars = [Candle(i, 100, 102 + i % 5, 98 - i % 3, 100 + i % 2, 1) for i in range(size)]
    expected = [_atr(bars[:end]) for end in range(max(15, size - 80), size + 1)]
    assert _atr_window(bars, count=81) == expected


def test_wilder_window_preserves_zero_periods_and_rejects_invalid_input():
    bars = [Candle(i, 100, 100, 100, 100, 1) for i in range(16)]
    bars[-1].high = 114
    assert _atr_window(bars, count=81) == [None, 1.0]
    bars[4].low = float("nan")
    assert _atr_window(bars, count=81) == []
    assert _atr(bars) is None
