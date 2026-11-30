"""New York session calendar and causal session-liquidity evidence."""
from bisect import bisect_left
from datetime import datetime, time, timedelta, timezone
from functools import lru_cache
import math
from zoneinfo import ZoneInfo

from config import Config

BAR_MS = 900_000
NEW_YORK = ZoneInfo("America/New_York")
DEFAULT_WINDOWS = (
    ("ASIA", "20:00", "00:00"), ("LONDON", "02:00", "05:00"),
    ("NY_AM", "07:00", "10:00"), ("LONDON_CLOSE", "10:00", "12:00"),
    ("NY_LUNCH", "12:00", "13:30"), ("NY_PM", "13:30", "16:00"),
)
DEFAULT_SILVER = (
    ("SB_LONDON", "03:00", "04:00"), ("SB_NY_AM", "10:00", "11:00"),
    ("SB_NY_PM", "14:00", "15:00"),
)
REFERENCES = {
    "LONDON": ("ASIA",),
    "NY_AM": ("ASIA", "LONDON"),
    "LONDON_CLOSE": ("LONDON", "NY_AM"),
    "NY_LUNCH": ("NY_AM",),
    "NY_PM": ("NY_AM", "NY_LUNCH"),
}


def _windows(setting, defaults):
    raw = getattr(Config, setting, "")
    if not raw:
        return defaults
    return _parse_windows(raw)


@lru_cache(maxsize=16)
def _parse_windows(raw):
    windows = []
    for entry in raw.split(","):
        name, hours = entry.strip().split("=", 1)
        start, end = hours.split("-", 1)
        for boundary in (start, end):
            point = time.fromisoformat(boundary)
            if point.minute % 15 or point.second or point.microsecond or point.tzinfo:
                raise ValueError("Killzone boundaries must align with 15-minute candles")
        if not name or time.fromisoformat(start) == time.fromisoformat(end):
            raise ValueError("Killzone windows need a name and distinct boundaries")
        windows.append((name.upper(), start, end))
    if len({item[0] for item in windows}) != len(windows):
        raise ValueError("Killzone window names must be unique")
    return tuple(windows)


def _ms(day, clock):
    return int(datetime.combine(day, time.fromisoformat(clock), tzinfo=NEW_YORK).timestamp() * 1000)


@lru_cache(maxsize=64)
def _schedule(day, windows):
    schedule = []
    for name, start, end in windows:
        end_day = day + timedelta(days=time.fromisoformat(end) <= time.fromisoformat(start))
        opened, closed = _ms(day, start), _ms(end_day, end)
        if closed > opened:
            schedule.append((name, opened, closed))
    return tuple(schedule)


def _legacy(timestamp_ms):
    dt = datetime.fromtimestamp(timestamp_ms / 1000, timezone.utc)
    hour = dt.hour
    london = Config.LONDON_START <= hour < Config.LONDON_END
    ny = Config.NEWYORK_START <= hour < Config.NEWYORK_END
    return {
        "active": london or ny, "zone": "LONDON" if london else "NEWYORK" if ny else "OFF_SESSION",
        "hour": hour, "weekday": dt.weekday(), "weekend": dt.weekday() >= 5,
        "london": london, "newyork": ny, "overlap": london and ny, "enabled": False,
    }


def _bar(candle, cutoff):
    try:
        stamp = int(candle.time)
        if stamp % BAR_MS or stamp + BAR_MS > cutoff:
            return None
        o, h, low, c, v = (float(getattr(candle, attr)) for attr in ("open", "high", "low", "close", "volume"))
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None
    if not all(math.isfinite(item) for item in (o, h, low, c, v)) or not (0 < low <= min(o, c) <= max(o, c) <= h and v >= 0):
        return None
    return stamp, o, h, low, c, v


@lru_cache(maxsize=384)
def _session_metrics(rows):
    if not rows:
        return (None,) * 8
    opened, close = rows[0][1], rows[-1][4]
    high, low = max(row[2] for row in rows), min(row[3] for row in rows)
    true_ranges = [rows[0][2] - rows[0][3]]
    true_ranges.extend(max(row[2] - row[3], abs(row[2] - prev[4]), abs(row[3] - prev[4]))
                       for prev, row in zip(rows, rows[1:]))
    return opened, high, low, close, (high + low) / 2, high - low, sum(true_ranges) / len(rows), sum(row[5] for row in rows)


def _liquidity_state(price, side, rows, start, continuous):
    state, changed_at, wick, outside_closes = "UNTOUCHED", start, price, 0
    excursion_at, sequence_wick, probing = start, price, False
    for stamp, _, high, low, close, _ in rows:
        extreme = high if side == "HIGH" else low
        depth = extreme - price if side == "HIGH" else price - extreme
        outside = close > price if side == "HIGH" else close < price
        new_excursion = depth > 0 and not probing
        if new_excursion:
            excursion_at, sequence_wick = stamp, price
        probing = depth > 0
        if probing:
            extreme_of = max if side == "HIGH" else min
            wick = extreme_of(wick, extreme)
            sequence_wick = extreme_of(sequence_wick, extreme)
        previous = state
        if outside:
            outside_closes += 1
            state = "BREAKOUT" if outside_closes >= 2 else "TOUCHED"
        elif outside_closes:
            state = "FAILED_BREAKOUT"
            outside_closes = 0
        elif state == "FAILED_BREAKOUT":
            state = "RECLAIMED"
        elif depth > 0 and (new_excursion or state not in {"SWEPT", "RECLAIMED"}):
            state = "SWEPT"
        elif depth == 0 and state == "UNTOUCHED":
            state = "TOUCHED"
        if state != previous or (state == "SWEPT" and new_excursion):
            changed_at = stamp + BAR_MS
    if not continuous:
        state = "INVALIDATED"
    return state, changed_at, wick, excursion_at, sequence_wick


class KillZoneEngine:
    """Calculate bounded session evidence from already available closed 15m bars."""

    def detect(self, timestamp_ms, *, symbol=None, candles=()):
        if not Config.KILLZONE_ENABLED:
            return _legacy(timestamp_ms)
        dt = datetime.fromtimestamp(timestamp_ms / 1000, NEW_YORK)
        day = dt.date()
        try:
            windows = _windows("KILLZONE_WINDOWS", DEFAULT_WINDOWS)
            silver = _windows("KILLZONE_SILVER_WINDOWS", DEFAULT_SILVER)
        except (TypeError, ValueError):
            return {**_legacy(timestamp_ms), "configuration_error": "INVALID_KILLZONE_WINDOWS"}
        today = _schedule(day, windows)
        clock = (*_schedule(day - timedelta(days=1), windows), *today)
        active = [item for item in clock if item[1] <= timestamp_ms < item[2]]
        silver_clock = (*_schedule(day - timedelta(days=1), silver), *_schedule(day, silver))
        silver_active = next((item for item in silver_clock if item[1] <= timestamp_ms < item[2]), None)
        primary = max(active, key=lambda item: item[1], default=None)
        london = any(item[0] in {"LONDON", "LONDON_CLOSE"} for item in active)
        ny = any(item[0].startswith("NY_") for item in active)
        result = {
            "enabled": True, "active": bool(active),
            "zone": primary[0] if primary else "OFF_SESSION",
            "hour": datetime.fromtimestamp(timestamp_ms / 1000, timezone.utc).hour,
            "weekday": dt.weekday(), "weekend": dt.weekday() >= 5,
            "london": london, "newyork": ny, "overlap": london and ny,
            "event_id": f"session:{primary[0]}:{primary[1]}" if primary else None,
            "as_of_ms": timestamp_ms,
            "session_start_ms": primary[1] if primary else silver_active[1] if silver_active else None,
            "silver": silver_active[0] if silver_active else None,
            "silver_start_ms": silver_active[1] if silver_active else None,
            "silver_end_ms": silver_active[2] if silver_active else None,
            "calendar": [{"name": n, "start_ms": a, "end_ms": b}
                         for n, a, b in clock if (n, a, b) in today or a <= timestamp_ms < b],
        }
        if candles and symbol:
            sessions, levels = self._observations(symbol, candles, timestamp_ms, day, windows)
            result.update(sessions=sessions, levels=levels)
        return result

    @staticmethod
    def _observations(symbol, candles, as_of, day, windows):
        cutoff = as_of // BAR_MS * BAR_MS
        first = _ms(day - timedelta(days=2), "00:00")
        bars, duplicates = {}, set()
        end_index = bisect_left(candles, cutoff, key=lambda candle: candle.time)
        for candle in candles[max(0, end_index - 320):end_index]:
            bar = _bar(candle, cutoff)
            if bar is not None and bar[0] >= first:
                if bar[0] in bars and bars[bar[0]] != bar:
                    duplicates.add(bar[0])
                bars[bar[0]] = bar
        for stamp in duplicates:
            bars.pop(stamp)
        times = sorted(bars)
        rows = [bars[stamp] for stamp in times]
        sessions, levels = [], []
        current = [item for current_day in (day - timedelta(days=2), day - timedelta(days=1), day)
                   for item in _schedule(current_day, windows)]
        current.append(("PREVIOUS_DAY", _ms(day - timedelta(days=1), "00:00"), _ms(day, "00:00")))
        for name, start, end in sorted(current, key=lambda item: item[1]):
            if start > as_of:
                continue
            left = bisect_left(times, start)
            right = bisect_left(times, min(end, cutoff))
            sample = tuple(rows[left:right])
            expected = max(0, (min(end, cutoff) - start) // BAR_MS)
            completed = end <= as_of and expected > 0 and len(sample) == expected
            metrics = _session_metrics(sample)
            session = dict(zip(("open", "high", "low", "close", "midpoint", "range", "volatility", "volume"), metrics))
            session.update(name=name, start_ms=start, end_ms=end, active=start <= as_of < end,
                           completed=completed, provisional=not completed, bars=len(sample), expected_bars=expected,
                           coverage=len(sample) / expected if expected else 0.0, liquidity=[])
            sessions.append(session)
            if not completed:
                continue
            after = rows[right:]
            continuous = len(after) == (cutoff - end) // BAR_MS
            for side in ("HIGH", "LOW"):
                price = session[side.lower()]
                state, event_at, wick, excursion_at, sequence_wick = _liquidity_state(price, side, after, end, continuous)
                level = dict(level_id=f"{symbol}:{name}:{start}:{side}", source=name, side=side, price=price,
                             formed_ms=end, state=state, event_ms=event_at, wick=wick,
                             excursion_ms=excursion_at, sequence_wick=sequence_wick,
                             taken=state in {"SWEPT", "BREAKOUT", "FAILED_BREAKOUT", "RECLAIMED"}
                             or (state == "TOUCHED" and wick != price))
                level["event_id"] = f"{level['level_id']}:{event_at}:{state}"
                session["liquidity"].append(level)
                levels.append(level)
        return sessions, levels
