"""Reproduce the fixed seven-contract Gate SMC holdout using public data only.

Run as a module in a fresh process. No credentials, private journals or orders.
Gate archive timestamps are opening times in seconds. The engine uses ms.
"""
import argparse
from bisect import bisect_right
from concurrent.futures import ProcessPoolExecutor
from contextlib import chdir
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
WARMUP = START - 12 * 86400
UNIVERSE = ("XRP", "ADA", "DOGE", "LINK", "AVAX", "LTC", "BCH")
PEERS = ("BTC", "ETH")
CAPS = {"1h": 1000, "4h": 1000, "1d": 500, "1w": 300}
MAKER, TAKER = .0002, .00055
SPREAD, SLIPPAGE = .0002, .0003


def sources(symbol):
    if symbol not in UNIVERSE + PEERS:
        raise ValueError("Unexpected Gate contract")
    for month in ("202608", "202609", "202610", "202611"):
        for kind in ("candlesticks_5m", "funding_applies"):
            if kind == "funding_applies" and symbol in PEERS:
                continue
            name = f"{symbol}_USDT-{month}.csv.gz"
            yield kind + "-" + name, f"{ARCHIVE}{kind}/{month}/{name}"
    for tf, count in CAPS.items():
        if tf == "1w" and symbol in PEERS:
            continue
        step = TF_PERIOD_MS[tf] // 1000
        # Keep the same full November API pages as the original experiment.
        limit = utc("2026-12-01")
        for t in range(START - count*step, limit, 1900*step):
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


def load_market(cache, symbol):
    files = [cache/name for name, _ in sources(symbol)]

    def rows(kind):
        for file in files:
            if file.name.startswith(kind+"-"):
                for line in gzip.decompress(file.read_bytes()).decode("ascii").splitlines():
                    yield line.split(",")

    micro = checked((Candle(int(t)*1000, *map(float, (o, h, l, c, v)))
                     for t, v, c, h, l, o in rows("candlesticks_5m") if WARMUP <= int(t) < END),
                    "5m", WARMUP, END)
    frames = {"5m": micro, "15m": list(aggregate(micro, 3))}
    for tf, n in CAPS.items():
        if tf == "1w" and symbol in PEERS:
            continue
        bars = (Candle(r["t"]*1000, *(float(r[k]) for k in "ohlcv"))
                for path in files if path.name.startswith(f"{symbol}-{tf}-")
                for r in json.loads(path.read_bytes()))
        frames[tf] = checked(bars, tf, START-n*TF_PERIOD_MS[tf]//1000, END)
    gaps = {}
    for tf in ("1h", "4h", "1d"):
        official = {b.time: (b.open, b.high, b.low, b.close) for b in frames[tf]}
        gaps[tf] = sum((b.open, b.high, b.low, b.close) != official.get(b.time)
                       for b in aggregate(micro, TF_PERIOD_MS[tf]//300000) if b.time >= START*1000)
    if gaps["1h"] or gaps["4h"]:
        raise ValueError(f"Gate intraday OHLC mismatch for {symbol}")
    tick, rates = None, []
    if symbol in UNIVERSE:
        tick = float(json.loads((cache/f"{symbol}-tick.json").read_bytes())["order_price_round"])
        rates = sorted((int(t)*1000, float(v)) for t, v in rows("funding_applies")
                       if utc("2026-08-01") <= int(t) < END+28800)
        slots = [t//28_800_000 for t, _ in rates]
        if (not isfinite(tick) or tick <= 0 or any(not isfinite(v) or abs(v) >= 1
                or t % 28_800_000 > 60_000 for t, v in rates)
                or slots != list(range(utc("2026-08-01")//28800, END//28800+1))):
            raise ValueError(f"Invalid tick or incomplete funding for {symbol}")
        # The cost model includes a settlement exactly at an exit timestamp.
        # A publication a few seconds later must stay outside the test.
        rates = [(t, v) for t, v in rates if t <= END*1000]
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


def scan_symbol(cache, symbol):
    markets = {s: load_market(cache, s) for s in (*PEERS, symbol)}
    calls, winners = 0, []
    with TemporaryDirectory() as folder, chdir(folder):
        engine = engine_for_worker()
        for t in range(START, END, 14400):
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


def compare(markets, winners, multiplier):
    from .seyir_replay import Comparison
    # Fixed chronological split. The complete symbol holdout is also reported.
    cutoff = (START + (END-START)*7//10)*1000
    comp = Comparison(cutoff, limit_expiry_bars=8, maker_fee=MAKER, taker_fee=TAKER,
                      spread_rate=SPREAD*multiplier, slippage_rate=SLIPPAGE*multiplier)
    history = {s: {"5m": d["h"]["5m"], "15m": d["h"]["15m"],
                   "funding_records": [dict(timestamp=t, value=v) for t,v in d["rates"]]}
               for s, d in markets.items()}
    for dt, symbol, candidate in sorted(winners, key=lambda row: row[:2]):
        index = bisect_right(markets[symbol]["times"]["15m"], dt*1000)-1
        if not START <= dt < END or markets[symbol]["times"]["15m"][index] != dt*1000:
            raise ValueError("Unexpected signal time")
        comp.observe(symbol+"/USDT:USDT", candidate, history[symbol], index)
    return dict(comp.report(), costs=comp.costs)


def report(markets, calls, winners):
    return dict(start_ms=START*1000, end_exclusive_ms=END*1000, symbols=list(markets),
                decision_count=len(markets)*(END-START)//900, full_analyses=calls,
                raw_selections=len(winners), historical_orderbook=False, historical_oi=False,
                tick={s: m["tick"] for s,m in markets.items()},
                ohlc_mismatches={s: m["mismatches"] for s,m in markets.items()},
                normal=compare(markets, winners, 1), double_friction=compare(markets, winners, 2))


def main():
    parser = argparse.ArgumentParser(description="Gate USDT vadeli · sabit SMC kontrol dönemi")
    parser.add_argument("--cache", type=Path, default=Path.home()/".cache"/"pusula"/"smc-202609")
    parser.add_argument("--offline", action="store_true", help="Sadece indirilen arşivi kullan")
    parser.add_argument("--workers", type=int, choices=range(1, 8), default=1)
    parser.add_argument("--symbols", nargs="+", choices=UNIVERSE, default=UNIVERSE)
    args = parser.parse_args()
    symbols = list(dict.fromkeys(args.symbols))
    cache = args.cache.expanduser().resolve()
    if not args.offline:
        cache.mkdir(parents=True, exist_ok=True)
        for s in (*PEERS, *symbols):
            for name, url in sources(s):
                read(cache, name, url)
    with ProcessPoolExecutor(max_workers=min(len(symbols), args.workers)) as pool:
        jobs = [pool.submit(scan_symbol, cache, s) for s in symbols]
        results = [job.result() for job in jobs]
    markets = {s: load_market(cache, s) for s in symbols}
    winners = [row for _, rows in results for row in rows]
    output = report(markets, sum(n for n, _ in results), winners)
    print(json.dumps(output, ensure_ascii=False, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
