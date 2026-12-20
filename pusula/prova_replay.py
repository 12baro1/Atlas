"""Historical walk-forward check. Uses original Atlas SMC selections, never fills holes."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
import json
from pathlib import Path
from types import SimpleNamespace

from core.candle import Candle
from . import gate_smc
from .data import stamp
from .gate_replay import archive

SYMBOLS = gate_smc.UNIVERSE[:-1]
STUDIES = (gate_smc.APRIL, gate_smc.JUNE)


def candidates(cache, workers):
    winners = []
    for study in STUDIES:
        for symbol in (*SYMBOLS, *gate_smc.PEERS):
            for name, url in gate_smc.sources(symbol, study):
                gate_smc.read(cache, name, url)
        with ProcessPoolExecutor(max_workers=workers) as pool:
            jobs = [pool.submit(gate_smc.scan_symbol, cache, s, study) for s in SYMBOLS]
            for job in jobs:
                winners.extend(job.result()[1])
    return winners


@lru_cache(maxsize=6)
def series(cache, symbol):
    from .prova import STEP

    if symbol not in SYMBOLS:
        raise ValueError("Beklenmeyen sembol")
    micro = {}
    for month in ("202602", "202603", "202604", "202605", "202606"):
        for t, v, c, h, low, o in archive(cache, symbol, "candlesticks_5m", month):
            ts = int(t) * 1000
            if ts in micro or ts % 300_000:
                raise ValueError("5 dk arşiv zamanı")
            b = Candle(ts, *map(float, (o, h, low, c, v)))
            gate_smc.checked([b], "5m", ts // 1000, ts // 1000 + 300)
            micro[ts] = b
    bars = {}
    for t in sorted(micro):
        if not t % STEP and t + 300_000 in micro and t + 600_000 in micro:
            group = [micro[t + k * 300_000] for k in range(3)]
            bars[t] = next(gate_smc.aggregate(group, 3))
    return bars


def replay(cache, winners):
    # Prova imports the trading configuration. Let scan_symbol set its frozen
    # environment in each child process before the first configuration import.
    from .prova import DAY, HISTORY, HORIZON, STEP, Plan, paired, rehearse, verify

    until = 0
    rows = []
    for dt, symbol, c in sorted(winners, key=lambda r: r[:2]):
        end = dt * 1000
        if end < until:
            continue
        until = end + HORIZON * STEP
        costs = c["risk_plan"]
        item = SimpleNamespace(**{**c, "entry_price": c["entry"], "model_id": c.get("model_id"),
                                  "execution_costs": dict(costs, model=costs["cost_model"])})
        plan = Plan.from_setup(item)
        bars = series(cache, symbol)
        row = dict(at=stamp(dt), symbol=symbol, side=plan.side)
        rows.append(row)
        past = [bars.get(t) for t in range(end - HISTORY * STEP, end, STEP)]
        if past.count(None) > 4 or None in past[-DAY:]:
            row["state"] = "GAP"
            continue
        prediction = rehearse(plan, past, end)
        row["state"] = prediction["state"]
        if row["state"] != "REPLAY":
            continue
        row.update(matches=len(prediction["rows"]), missing=prediction["missing"],
                   omitted=prediction["omitted"], ladder=prediction["ladder"],
                   first=prediction["first"])
        try:
            future = [bars[t] for t in range(end, until, STEP)]
        except KeyError:
            row["state"] = "UNPRICED"
            continue
        verify(future, until, HORIZON)
        row["actual"] = paired(plan, future, past[-1].close, past[-1].close)
    return dict(raw=len(winners), non_overlapping=len(rows), rows=rows)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--cache", type=Path, default=Path.home()/".cache"/"pusula"/"prova")
    p.add_argument("--workers", type=int, choices=range(1, 7), default=1)
    args = p.parse_args()
    cache = args.cache.expanduser().resolve()
    cache.mkdir(exist_ok=True, parents=True)
    result = replay(cache, candidates(cache, args.workers))
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
