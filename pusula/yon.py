"""Gate USDT direction study. Public archives, no account or order operations."""
import argparse
import json
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from itertools import product

import numpy as np
import pandas as pd

from .data import stamp, utc
from .gate_replay import archive, funding, month
from .model import SYMBOLS
from .vadeli_data import EXTRA, HOUR, bounds, hourly

NEW = tuple("SUI APT ARB OP INJ RUNE ICP CRV LDO WLD".split())
START, SPLIT, END = map(utc, ("2022-01-01", "2025-01-01", "2026-12-01"))
LEG_COST = .00105
HOLD = 24


def panel(cache, names, start, end):
    """Time x contract x (open, high, low, close, volume, hourly funding)."""
    if (names not in (SYMBOLS, EXTRA, NEW) or start >= end
            or start != bounds(start)[0] or end != bounds(end)[0]):
        raise ValueError("Invalid universe or date")
    dates = np.arange(start, end, HOUR)
    cache.mkdir(exist_ok=True, parents=True)

    def load(name):
        values = np.full((len(dates), 6), np.nan)
        values[:, 5] = 0.
        t = start
        while t < end:
            nxt = bounds(t)[1]
            rows = list(archive(cache, name, "candlesticks_1h", month(t)))
            # A non-positive print count (e.g. ICP Aug 2025) cannot support
            # a volume claim. Leave the whole hour missing, never impute it.
            if len({row[0] for row in rows}) != len(rows):
                raise ValueError("Duplicate timestamp")
            rows = [row for row in rows if float(row[1]) > 0]
            prices = hourly(rows, t, nxt)
            for ts, volume, *_ in rows:
                b = prices[int(ts)]
                values[(b.t-start)//HOUR, :5] = b.o, b.h, b.l, b.c, float(volume)
            events = funding(archive(cache, name, "funding_applies", month(t)))
            for u in range(t, nxt, 8*HOUR):
                if u not in events:
                    values[(u-start)//HOUR, 5] = np.nan
            for u, rate in events.items():
                if not t <= u < nxt:
                    raise ValueError("Funding outside month")
                values[(u-start)//HOUR, 5] = rate
            t = nxt
        return values

    with ThreadPoolExecutor(max_workers=5) as pool:
        return dates, np.stack(list(pool.map(load, names)), axis=1)


def lag(a, n):
    out = np.roll(a, n, axis=0)
    if n > 0:
        out[:n] = np.nan
    elif n < 0:
        out[n:] = np.nan
    return out


def rolling(a, n, op):
    return getattr(pd.DataFrame(a).rolling(n), op)().to_numpy()


def features(x):
    """Observation i ends when the candle with opening timestamp i closes."""
    o, h, low, c, v, rates = x.transpose(2, 0, 1)
    prev = lag(c, 1)
    atr = rolling(np.maximum(h, prev) - np.minimum(low, prev), 24, "mean")
    top, floor = rolling(h, 24, "max"), rolling(low, 24, "min")
    moves = {n: 100*(c / lag(c, n)-1) for n in (4, 24, 168)}
    known = np.isfinite(x).all(axis=(1, 2))
    complete = rolling(known[:, None].astype(float), 192, "sum")[:, 0] == 192
    return dict(c=c, atr=atr, top=top, floor=floor, valid=complete, h=h, low=low,
                med=np.median(moves[24], axis=1, keepdims=True),
                r4=moves[4], day=moves[24], week=moves[168],
                funding=np.round(rolling(rates, 24, "sum") * 10000, 8),
                volume=rolling(v, 4, "mean") / lag(rolling(v, 168, "mean"), 4))


def triggers(f, sign):
    a = (f["day"] <= -5) & (f["funding"] < 0) if sign == 1 else (
        (f["day"] >= 5) & (f["funding"] >= 6))
    b = (sign*f["med"] <= -4) & (sign*f["r4"] <= -2)
    return a, b


def choices(f, sign, rule, *, prefer_both=True):
    a, b = triggers(f, sign)
    active = {"A": a, "B": b, "AB": a | b}[rule] & f["valid"][:, None]
    eligible = active
    if prefer_both:
        both = a & b & active
        eligible = np.where(both.any(axis=1, keepdims=True), both, active)
    # Stable first match in the frozen universe for equal price changes.
    which = np.where(eligible, -sign*f["day"], -np.inf).argmax(axis=1)
    return np.where(active.any(axis=1), which, -1)


def setup(f, i, j, sign, exit_type):
    ref, atr = f["c"][i, j], f["atr"][i, j]
    lo, hi = f["floor"][i, j], f["top"][i, j]
    stop = (lo if sign == 1 else hi) - sign*2*atr
    target = {"MID": (hi+lo)/2, "PREV": f["c"][i-24, j], "TIME": None}[exit_type]
    if (stop <= 0 or atr <= 0 or not np.isfinite(atr) or sign*(ref-stop) <= 0
            or (target is not None and sign*(target-ref) <= 0)):
        return None
    return ref, atr, stop, target


def trade(path, plan, sign, variant=None, wait_low=None):
    """One delayed entry and its subsequent bars, no forward filling."""
    ref, atr, stop, target = plan
    entry = path[0, 0]
    if not np.isfinite(entry):
        return "MISSING", None
    if variant:
        if sign != 1 or variant not in ("BASE", "WAIT", "WIDE"):
            raise ValueError("Unknown pullback")
        if not stop < entry < ref:
            return "SKIP", None
        if variant == "WIDE":
            stop = min(stop, entry - 4*atr)
        if variant == "WAIT":
            if wait_low is None or not np.isfinite(wait_low):
                return "MISSING", None
            stop = min(stop, wait_low - 2*atr)
        if stop <= 0:
            return "SKIP", None
    if ((not variant and abs(entry-ref) > atr) or sign*(entry-stop) <= 0
            or (target is not None and sign*(target-entry) <= 0)):
        return "SKIP", None
    risk, carry = abs(entry-stop), 0.
    for k, (op, high, low, cl, _, rate) in enumerate(path[:HOLD]):
        if not np.isfinite([op, high, low, cl, rate]).all():
            return "MISSING", None
        carry += max(0., sign*rate)*op
        bad, good = (low, high) if sign == 1 else (high, low)
        if sign*(bad-stop) <= 0:
            why, price = "STOP", (op if sign*(op-stop) < 0 else stop)
        elif target is not None and sign*(good-target) > 0:
            why, price = "TARGET", target
        elif k == HOLD-1:
            why, price = "TIME", cl
        else:
            continue
        gross = sign*(price-entry)/risk
        cost = LEG_COST*(entry+price)/risk
        return why, dict(hours=k+1, entry=float(entry), stop=float(stop),
                         target=float(target) if target is not None else None, price=float(price),
                         gross=float(gross), cost=float(cost), carry=float(carry/risk),
                         net=float(gross-cost-carry/risk), stress=float(gross-2*cost-carry/risk))
    return "MISSING", None


def stats(rows):
    n = len(rows)
    if not n:
        return dict(n=0)
    r = np.array([x["net"] for x in rows])
    equity = np.r_[0., np.cumsum(r)]
    losses = -r[r < 0].sum()
    years = {}
    symbols = {}
    for x in rows:
        for key, totals in ((x["entry_at"][:4], years), (x["symbol"], symbols)):
            totals[key] = totals.get(key, 0.) + x["net"]
    return dict(n=n, wins=int((r > 0).sum()), win=float((r > 0).mean()), avg=float(r.mean()),
                net=float(r.sum()), stress=sum(x["stress"] for x in rows),
                gross=sum(x["gross"] for x in rows), carry=sum(x["carry"] for x in rows),
                cost=sum(x["cost"] for x in rows), dd=float(max(np.maximum.accumulate(equity)-equity)),
                pf=float(r[r > 0].sum()/losses) if losses else None,
                trimmed=float(np.sort(r)[:-3].sum()), years=years, symbols=symbols)


def replay(d, x, names, f, start, end, model):
    sign, rule, exit_type = model[:3]
    variant = model[3] if len(model) == 4 else None
    picks = choices(f, sign, rule, prefer_both=variant is None)
    decisions = d + HOUR
    valid = (decisions % (4*HOUR) == 0) & (decisions >= start) & (decisions+25*HOUR <= end)
    rows, skipped, free, missing = [], 0, start, []
    for i in np.flatnonzero(valid & (picks >= 0)):
        if decisions[i] < free:
            continue
        j = picks[i]
        plan = setup(f, i, j, sign, exit_type)
        if plan is None:
            skipped += 1
            continue
        if not np.isfinite(x[i+1, j]).all():
            skipped += 1
            continue
        reason, result = trade(x[i+2:i+2+HOLD, j], plan, sign, variant, x[i+1, j, 2])
        if reason == "MISSING":
            missing.append([names[j], stamp(int(decisions[i]))])
            free = decisions[i] + 26*HOUR
            continue
        if reason == "SKIP":
            skipped += 1
            continue
        close = int(d[i+2]) + result["hours"]*HOUR
        free = int(d[i+2]) + (HOLD+1)*HOUR if variant else close + HOUR
        rows.append(dict(symbol=names[j], decision=stamp(int(decisions[i])),
                         entry_at=stamp(int(d[i+2])), exit_at=stamp(close), reason=reason, **result))
    return dict(model=list(model), metrics=stats(rows), missing=missing,
                blocked=int((valid & ~f["valid"]).sum()), skipped=skipped, rows=rows)


def passed(r, train=False):
    m = r["metrics"]
    return bool(not r["missing"] and m["n"] >= (90 if train else 60)
                and m["win"] >= .55 and (m["pf"] or 0.) >= 1.20
                and (not train or m["avg"] >= .05)
                and len(m["years"]) == (3 if train else 2)
                and min(m["years"].values()) > 0 and m["stress"] > 0 and m["trimmed"] > 0)


def select(d, x, *, second=False):
    f = features(x)
    exits = ("MID", "PREV", "TIME")
    models = (product((1,), ("A",), exits, ("BASE", "WAIT", "WIDE")) if second
              else product((1, -1), ("A", "B", "AB"), exits))
    runs = [replay(d, x, SYMBOLS, f, START, SPLIT, model) for model in models]
    valid = [r for r in runs if r["metrics"]["n"] >= 90 and not r["missing"]]
    if not valid:
        raise ValueError("No sufficiently observed candidate")
    best = max(valid, key=lambda r: (passed(r, True), min(r["metrics"]["years"].values()),
                                     r["metrics"]["stress"]))
    return best, [dict(model=r["model"], metrics=r["metrics"], passed=passed(r, True))
                  for r in runs]


def conditions(f, btc):
    """Descriptive hypotheses, including adverse cases. No tuning on controls."""
    day, r4, week, fund, med = (f[k] for k in ("day", "r4", "week", "funding", "med"))
    vol, c = f["volume"], f["c"]
    floor, top = lag(f["floor"], 1), lag(f["top"], 1)
    b = (day > 0).sum(axis=1, keepdims=True)
    return {
        "base": np.ones_like(c, dtype=bool),
        "day_up": day >= 5, "day_dn": day <= -5,
        "week_up": week >= 10, "week_dn": week <= -10,
        "trend_up": (week > 10) & (day > 3), "trend_dn": (week < -10) & (day < -3),
        "fade": (week < -10) & (day > 3), "pull": (week > 10) & (day < -3),
        "rising": b >= 9, "falling": b <= 1,
        "broad_up": med >= 4, "broad_dn": med <= -4,
        "btc_up": btc >= 3, "btc_dn": btc <= -3,
        "with_up": (btc >= 3) & (day >= 5), "with_dn": (btc <= -3) & (day <= -5),
        "leader": day-med >= 4, "laggard": day-med <= -4,
        "high_vol_up": (vol >= 2) & (r4 > 0), "high_vol_dn": (vol >= 2) & (r4 < 0),
        "break_up": c > top, "break_dn": c < floor,
        "failed_up": (f["h"] > top) & (c < top), "failed_dn": (f["low"] < floor) & (c > floor),
        "fund_up": fund >= 6, "fund_dn": fund <= -3,
        "fund_rally": triggers(f, -1)[0], "fund_dip": triggers(f, 1)[0],
        "wave_up": triggers(f, -1)[1], "wave_dn": triggers(f, 1)[1],
        "turn_up": (day <= -5) & (r4 >= 1), "turn_dn": (day >= 5) & (r4 <= -1),
    }


def observations(d, x, btc, start, end):
    f = features(x)
    o = x[:, :, 0]
    close_time = d + HOUR
    ok = (f["valid"] & (close_time >= start) & (close_time+73*HOUR <= end)
          & (close_time % (4*HOUR) == 0) & np.isfinite(btc[:, 0]))
    # Same sample at all horizons. Do not span missing prices in the outcome.
    complete = lag(rolling(np.isfinite(o).astype(float), 74, "sum"), -74) == 74
    ix = np.flatnonzero(ok)
    enter = lag(o, -2)[ix]
    future = [(lag(o, -2-h)[ix]/enter-1)*100 for h in (6, 24, 72)]
    conditions_at = {k: np.broadcast_to(v, o.shape)[ix] & complete[ix]
                     for k, v in conditions(f, btc).items()}
    return close_time[ix], np.stack(future, axis=2), conditions_at


def summarize(samples):
    """Paired cluster-robust SE for a conditional mean minus the full mean."""
    clock = np.concatenate([s[0] for s in samples])
    moves = np.concatenate([s[1] for s in samples])
    weeks = (clock - clock.min()) // (7*24*HOUR)
    w = int(weeks.max())+1
    report = {}
    for key in samples[0][2]:
        mask = np.concatenate([s[2][key] for s in samples])
        i, j = np.nonzero(mask)
        n = len(i)
        if not n:
            report[key] = dict(n=0)
            continue
        y = moves[i, j, :]
        means = y.mean(axis=0)
        influence = np.stack([np.bincount(weeks[i], weights=y[:, k]-means[k], minlength=w)
                              for k in range(3)], axis=1)/n
        if key == "base":
            ref, ref_inf = means, influence
        count = len(np.unique(weeks[i]))
        diff = means-ref
        margin = 1.96*np.sqrt(w/max(1, w-1) * ((influence-ref_inf)**2).sum(axis=0))
        report[key] = dict(n=n, days=len(np.unique(clock[i]//86400)), weeks=count,
                           up=(y > 0).mean(axis=0).tolist(), down=(y < 0).mean(axis=0).tolist(),
                           avg=means.tolist(), median=np.median(y, axis=0).tolist(),
                           delta=diff.tolist(), margin=margin.tolist() if count >= 30 else None)
    return report


def analyze(cache):
    d, x = panel(cache, SYMBOLS, START, SPLIT)
    first, grid1 = select(d, x)
    second, grid2 = select(d, x, second=True)
    main = features(x)["day"][:, :1]
    profiles = {"dev": summarize([observations(d, x, main, START, SPLIT)])}
    runs = {"dev": [first, second]}
    gaps = {"dev": np.isnan(x[:, :, 0]).sum(axis=0).tolist()}
    pooled = []
    by_year = {"2025": [], "2026": []}
    for index, names in enumerate((SYMBOLS, EXTRA, NEW)):
        label = f"c{index}"
        d, x = panel(cache, names, utc("2024-12-01"), END)
        f = features(x)
        if not index:
            benchmark = f["day"][:, :1]
        sample = observations(d, x, benchmark, SPLIT, END)
        pooled.append(sample)
        for key in by_year:
            left, right = utc(key+"-01-01"), min(END, utc(str(int(key)+1)+"-01-01"))
            by_year[key].append(observations(d, x, benchmark, left, right))
        profiles[label] = summarize([sample])
        runs[label] = [replay(d, x, names, f, SPLIT, END, r["model"]) for r in (first, second)]
        gaps[label] = np.isnan(x[d >= SPLIT, :, 0]).sum(axis=0).tolist()
    profiles["all"] = summarize(pooled)
    profiles.update({k: summarize(v) for k, v in by_year.items()})
    for key, pair in runs.items():
        for r in pair:
            r["passed"] = passed(r, key == "dev")
    return dict(profiles=profiles, groups=[SYMBOLS, EXTRA, NEW], runs=runs, missing=gaps,
                training=grid1+grid2, eligible=[all(pair[i]["passed"] for pair in runs.values())
                                              for i in range(2)])


def main():
    parser = argparse.ArgumentParser(description="Atlas Yön · Gate perpetual replay")
    parser.add_argument("--cache", type=Path, default=Path.home()/".cache"/"pusula"/"vadeli")
    parser.add_argument("--export", type=Path)
    args = parser.parse_args()
    report = analyze(args.cache)
    if args.export:
        args.export.write_text(json.dumps(report, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    for group, runs in report["runs"].items():
        for result in runs:
            print(group, result["model"], result["metrics"], "passed", result["passed"])
    print("eligible", report["eligible"])


if __name__ == "__main__":
    main()
