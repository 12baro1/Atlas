"""Reproduce the fixed Gate SMC studies using public data only.

Run as a module in a fresh process. No credentials, private journals or orders.
Gate archive timestamps are opening times in seconds. The engine uses ms.
"""
import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from contextlib import chdir
from dataclasses import dataclass
import gzip
import json
import logging
from math import isfinite
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode

from core.candle import Candle
from timing import TF_PERIOD_MS
from .data import utc
from .gate_replay import ARCHIVE, read
from .gate_seyir import URL

START, END = utc("2026-09-01"), utc("2026-11-28")
UNIVERSE = ("XRP", "ADA", "DOGE", "LINK", "AVAX", "LTC", "BCH")
PEERS = ("BTC", "ETH")
CAPS = {"1h": 1000, "4h": 1000, "1d": 500, "1w": 300}
MAKER, TAKER = .0002, .00055
SPREAD, SLIPPAGE = .0002, .0003


@dataclass(frozen=True)
class Study:
    start: int
    end: int
    months: tuple
    api_end: int

    @property
    def warmup(self):
        return self.start - 12*86400

    @property
    def funding_start(self):
        month = self.months[0]
        return utc(f"{month[:4]}-{month[4:]}-01")


def original():
    return Study(START, END, ("202608", "202609", "202610", "202611"), utc("2026-12-01"))


JULY = Study(utc("2026-07-01"), utc("2026-08-12"),
             ("202606", "202607", "202608"), utc("2026-08-12"))


APRIL = Study(utc("2026-04-13"), utc("2026-04-27"), ("202604",), utc("2026-04-27"))
JUNE = Study(utc("2026-06-09"), utc("2026-06-30"), ("202605", "202606"), utc("2026-06-30"))
PERIODS = {"2026-04": APRIL, "2026-06": JUNE, "2026-07": JULY, "2026-09": original()}


def sources(symbol, study=None):
    study = study or original()
    if symbol not in UNIVERSE + PEERS:
        raise ValueError("Unexpected Gate contract")
    for month in study.months:
        for kind in ("candlesticks_5m", "funding_applies"):
            if kind == "funding_applies" and symbol in PEERS:
                continue
            name = f"{symbol}_USDT-{month}.csv.gz"
            yield kind + "-" + name, f"{ARCHIVE}{kind}/{month}/{name}"
    for tf, count in CAPS.items():
        if tf == "1w" and symbol in PEERS:
            continue
        step = TF_PERIOD_MS[tf] // 1000
        limit = study.api_end
        for t in range(study.start - count*step, limit, 1900*step):
            query = urlencode({"contract": symbol+"_USDT", "interval": tf,
                               "from": t, "to": min(limit, t+1900*step)-1})
            yield f"{symbol}-{tf}-{t}.json", URL + "?" + query
    if symbol in UNIVERSE:
        yield f"{symbol}-tick.json", URL.rsplit("/", 1)[0] + "/contracts/" + symbol + "_USDT"


def checked(rows, tf, start, end):
    ordered = sorted(rows, key=lambda b: b.time)
    step = TF_PERIOD_MS[tf]
    if (not ordered or ordered[0].time > start*1000 or ordered[-1].time + step < end*1000
            or any(b.time - a.time != step for a, b in zip(ordered, ordered[1:]))):
        raise ValueError(f"Incomplete Gate {tf} series")
    for b in ordered:
        if (type(b.time) is not int or (tf != "1w" and b.time % step)
                or not all(isfinite(x) for x in (b.open, b.high, b.low, b.close, b.volume))
                or not 0 < b.low <= min(b.open, b.close) <= max(b.open, b.close) <= b.high
                or (tf == "1w" and (b.time - 4*86400000) % step)
                or b.volume < 0 or (tf == "5m" and b.volume == 0)):
            raise ValueError(f"Invalid Gate {tf} candle")
    return ordered


def aggregate(micro, width):
    if len(micro) % width:
        raise ValueError("Incomplete aggregation")
    for i in range(0, len(micro), width):
        group = micro[i:i+width]
        yield Candle(group[0].time, group[0].open, max(b.high for b in group),
                     min(b.low for b in group), group[-1].close, sum(b.volume for b in group))


def load_market(cache, symbol, study=None):
    study = study or original()
    files = [cache/name for name, _ in sources(symbol, study)]
    contract = (json.loads((cache/f"{symbol}-tick.json").read_bytes())
                if symbol in UNIVERSE else {})

    def rows(kind):
        for file in files:
            if file.name.startswith(kind+"-"):
                for line in gzip.decompress(file.read_bytes()).decode("ascii").splitlines():
                    yield line.split(",")

    micro = checked((Candle(int(t)*1000, *map(float, (o, h, l, c, v)))
                     for t, v, c, h, l, o in rows("candlesticks_5m") if study.warmup <= int(t) < study.end),
                    "5m", study.warmup, study.end)
    frames = {"5m": micro, "15m": list(aggregate(micro, 3))}
    for tf, n in CAPS.items():
        if tf == "1w" and symbol in PEERS:
            continue
        bars = (Candle(r["t"]*1000, *(float(r[k]) for k in "ohlcv"))
                for path in files if path.name.startswith(f"{symbol}-{tf}-")
                for r in json.loads(path.read_bytes()))
        first = study.start-n*TF_PERIOD_MS[tf]//1000
        if tf == "1w" and contract.get("create_time"):
            # A contract may be younger than 300 weeks. Still require every
            # available week from listing and at least 280 closed weeks.
            listed = int(contract["create_time"])
            if listed > study.start - 280*604800:
                raise ValueError(f"Short weekly history for {symbol}")
            first = max(first, listed)
        frames[tf] = checked(bars, tf, first, study.end)
    gaps = {}
    for tf in ("1h", "4h", "1d"):
        official = {b.time: (b.open, b.high, b.low, b.close) for b in frames[tf]}
        gaps[tf] = sum((b.open, b.high, b.low, b.close) != official.get(b.time)
                       for b in aggregate(micro, TF_PERIOD_MS[tf]//300000) if b.time >= study.start*1000)
    if gaps["1h"] or gaps["4h"]:
        raise ValueError(f"Gate intraday OHLC mismatch for {symbol}")
    tick, rates = None, []
    if symbol in UNIVERSE:
        tick = float(contract["order_price_round"])
        rates = sorted((int(t)*1000, float(v)) for t, v in rows("funding_applies")
                       if study.funding_start <= int(t) < study.end+28800)
        slots = [t//28_800_000 for t, _ in rates]
        if (not isfinite(tick) or tick <= 0 or any(not isfinite(v) or abs(v) >= 1
                or t % 28_800_000 > 60_000 for t, v in rates)
                or slots != list(range(study.funding_start//28800, study.end//28800+1))):
            raise ValueError(f"Invalid tick or incomplete funding for {symbol}")
        # The cost model includes a settlement exactly at an exit timestamp.
        # A publication a few seconds later must stay outside the test.
        rates = [(t, v) for t, v in rates if t <= study.end*1000]
    return dict(h=frames, rates=rates, tick=tick, mismatches=gaps,
                times={tf: [b.time+TF_PERIOD_MS[tf] for b in bars] for tf, bars in frames.items()})


def window(market, tf, at, count):
    # Slicing the right boundary on *close* times excludes a forming bar.
    end = bisect_right(market["times"][tf], at)
    return market["h"][tf][max(0, end-count):end]


def snapshot(markets, symbol, at):
    market = markets[symbol]
    snap = {tf: window(market, tf, at, n) for tf, n in {**CAPS, "5m": 96, "15m": 1000}.items()}
    if snap["15m"][-1].time+900000 != at:
        raise ValueError("Misaligned decision time")
    end = bisect_right(market["rates"], (at, float("inf")))
    rates = market["rates"][max(0, end-100):end]
    peers = {s+"/USDT:USDT": {tf: window(markets[s], tf, at, 200) for tf in ("15m","1h","4h","1d")}
             for s in PEERS}
    return dict(snap, symbol=symbol+"/USDT:USDT", snapshot_timestamp_ms=at,
                current_price=snap["15m"][-1].close, current_price_timestamp_ms=at,
                current_price_source="BACKTEST_DECISION_15M_CLOSE", tick_size=market["tick"],
                maker_fee_rate=MAKER, taker_fee_rate=TAKER, orderbook=None, recent_trades=None,
                funding_rate=[v for _, v in rates], funding_rate_timestamps_ms=[t for t, _ in rates],
                open_interest=[], open_interest_timestamps_ms=[], smt_universe=peers,
                correlation_universe={s: peers[s+"/USDT:USDT"]["4h"] for s in PEERS})


def directions(engine, bars):
    """Only prune mandatory H4 failures independent of the 15m entry price."""
    from engine import _h4_structure_with_confirmed_age
    from strategies.smc.strategy import _mandatory_confluence_reason
    engine.main_engine.reset_evidence()
    structure = engine._analyze_timeframe(bars, "4h")["structure"]
    analysis = {"smc_h4_structure": _h4_structure_with_confirmed_age(structure, bars)}
    failures = {"SMC_REQUIRED_CHoCH_DIRECTION_MISMATCH", "SMC_REQUIRED_CHoCH_MISSING",
                "SMC_CHoCH_STALE", "SMC_CHoCH_INVALIDATED_BY_OPPOSITE_BREAK"}
    return [side for side in ("LONG", "SHORT")
            if _mandatory_confluence_reason(analysis, side, bars[-1].close) not in failures]


def engine_for_worker():
    # Run only in the child process. Keep Atlas' user state out of this study.
    os.environ.update(ATLAS_SMC_FOUR_TARGETS="1", ATLAS_SMC_MOTOR_CONFLICT_WAIT="1",
                      ATLAS_SMC_MOTOR_REQUIRE_SUPPORT="1", ATLAS_SMC_MOTOR_GRADUATED_SCORE="1",
                      ATLAS_KILLZONE_ENABLED="0",
                      ATLAS_MAKER_FEE_RATE=str(MAKER), ATLAS_TAKER_FEE_RATE=str(TAKER),
                      ATLAS_STOP_SPREAD_BUFFER_RATE=str(SPREAD),
                      ATLAS_STOP_SLIPPAGE_BUFFER_RATE=str(SLIPPAGE),
                      ATLAS_SEYIR_V2_SHADOW="1")
    from strategy_backtest import AtlasEngine, _disable_backtest_live_features
    _disable_backtest_live_features()
    logging.disable(logging.WARNING)
    return AtlasEngine()


def scan_symbol(cache, symbol, study=None):
    study = study or original()
    markets = {s: load_market(cache, s, study) for s in (*PEERS, symbol)}
    calls, winners = 0, []
    with TemporaryDirectory() as folder, chdir(folder):
        engine = engine_for_worker()
        for t in range(study.start, study.end, 14400):
            sides = directions(engine, window(markets[symbol], "4h", t*1000, 1000))
            if not sides:
                continue
            for dt in range(t, t+14400, 900):
                result = engine.analyze(snapshot(markets, symbol, dt*1000), track_signal=False)
                calls += 1
                selected = result["strategy_lab"].get("selected")
                if selected:
                    if (selected["direction"] not in sides or selected["strategy_id"] != "smc"
                            or selected.get("model_id") or not selected.get("tp4")
                            or not selected.get("smc_motor_support_verified")):
                        raise ValueError("Unexpected strategy configuration")
                    winners.append((dt, symbol, selected))
    return calls, winners


def _regime_groups(rows):
    """Hold the side and both timeframes fixed. Never count an open mark as a win."""
    from .seyir_audit import summarize
    groups = defaultdict(list)
    for row in rows:
        key = (row["direction"], row["regime"], row["tactical"], row["market"])
        groups[key].append(row)
    return [dict(direction=side, regime=h4, tactical=tactical, market=state,
                 closed=summarize(groups[side, h4, tactical, state]))
            for side, h4, tactical, state in sorted(groups)]


def compare(markets, winners, multiplier, study=None):
    study = study or original()
    from .seyir_replay import Comparison, entry_changes
    from .seyir_v2 import market_state
    from .seyir_portfolio import portfolio_report
    # Fixed chronological split. The complete symbol holdout is also reported.
    cutoff = (study.start + (study.end-study.start)*7//10)*1000
    comp = Comparison(cutoff, collect_portfolio=True, limit_expiry_bars=8, maker_fee=MAKER, taker_fee=TAKER,
                      spread_rate=SPREAD*multiplier, slippage_rate=SLIPPAGE*multiplier)
    # A veto must release the symbol for later signals. Removing rows after
    # simulating the baseline would keep a rejected trade's busy interval.
    filtered = Comparison(cutoff, collect_portfolio=True, paired_only=True, **comp.costs)
    states = Counter()
    history = {s: {"5m": d["h"]["5m"], "15m": d["h"]["15m"],
                   "funding_records": [dict(timestamp=t, value=v) for t,v in d["rates"]]}
               for s, d in markets.items()}
    for dt, symbol, candidate in sorted(winners, key=lambda row: row[:2]):
        index = bisect_right(markets[symbol]["times"]["15m"], dt*1000)-1
        if not study.start <= dt < study.end or markets[symbol]["times"]["15m"][index] != dt*1000:
            raise ValueError("Unexpected signal time")
        state = market_state(candidate.get("seyir_v2"))
        states[state] += 1
        name = symbol+"/USDT:USDT"
        comp.observe(name, candidate, history[symbol], index)
        if state in ("ALIGNED", "MIXED"):
            filtered.observe(name, candidate, history[symbol], index)

    def portfolios(run):
        return {arm: portfolio_report(attempts, markets, history, run.costs)
                for arm, attempts in run.attempts.items()}

    trial = dict(filtered.report(), portfolio=portfolios(filtered),
                 closed_changes={arm: entry_changes(comp.trades[arm], filtered.trades[arm])
                                 for arm in filtered.trades},
                 raw_states=dict(states), complete=not states["UNKNOWN"])
    return dict(comp.report(), costs=comp.costs, portfolio=portfolios(comp),
                baseline_groups={arm: _regime_groups(comp.trades[arm]) for arm in comp.attempts},
                market_filter=trial)


def report(markets, calls, winners, study=None):
    study = study or original()
    return dict(start_ms=study.start*1000, end_exclusive_ms=study.end*1000, symbols=list(markets),
                decision_count=len(markets)*(study.end-study.start)//900, full_analyses=calls,
                raw_selections=len(winners), historical_orderbook=False, historical_oi=False,
                tick={s: m["tick"] for s,m in markets.items()},
                ohlc_mismatches={s: m["mismatches"] for s,m in markets.items()},
                normal=compare(markets, winners, 1, study), double_friction=compare(markets, winners, 2, study))


def main():
    parser = argparse.ArgumentParser(description="Gate USDT vadeli · sabit SMC kontrol dönemi")
    parser.add_argument("--cache", type=Path, default=Path.home()/".cache"/"pusula"/"smc-202609")
    parser.add_argument("--offline", action="store_true", help="Sadece indirilen arşivi kullan")
    parser.add_argument("--workers", type=int, choices=range(1, 8), default=1)
    parser.add_argument("--period", choices=tuple(PERIODS), default="2026-09")
    parser.add_argument("--symbols", nargs="+", choices=UNIVERSE)
    args = parser.parse_args()
    study = PERIODS[args.period]
    # Keep the same six-contract panel for all pre-September periods.
    default = [s for s in UNIVERSE if args.period == "2026-09" or s != "BCH"]
    symbols = list(dict.fromkeys(args.symbols or default))
    cache = args.cache.expanduser().resolve()
    if not args.offline:
        cache.mkdir(parents=True, exist_ok=True)
        for s in (*PEERS, *symbols):
            for name, url in sources(s, study):
                read(cache, name, url)
    with ProcessPoolExecutor(max_workers=min(len(symbols), args.workers)) as pool:
        jobs = [pool.submit(scan_symbol, cache, s, study) for s in symbols]
        results = [job.result() for job in jobs]
    markets = {s: load_market(cache, s, study) for s in symbols}
    winners = [row for _, rows in results for row in rows]
    output = report(markets, sum(n for n, _ in results), winners, study)
    print(json.dumps(output, ensure_ascii=False, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
