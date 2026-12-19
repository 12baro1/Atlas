"""Chat-local, observational attribution. Never feed tracked outcomes into live scores."""
from collections import defaultdict
from statistics import mean

from .seyir_forward import observed_net
from .entry_check import status as sweep_status
from .seyir_v2 import SIDES, fresh, market_state, number


def summarize(rows):
    values = [r["net_r"] for r in sorted(rows, key=lambda row: row["closed_at_ms"])]
    gain = sum(v for v in values if v > 0)
    loss = -sum(v for v in values if v < 0)
    equity = peak = drawdown = 0.
    for v in values:
        equity += v
        peak = max(peak, equity)
        drawdown = max(drawdown, peak-equity)
    return dict(n=len(values), net=round(equity, 4),
                expectancy=round(mean(values), 4) if values else None,
                win_pct=round(100*sum(v > 0 for v in values)/len(values), 2) if values else None,
                profit_factor=round(gain/loss, 3) if loss else None, drawdown=round(drawdown, 4))


def records(tracked):
    """Only finalized, costed, native signal outcomes. One revision per symbol and chat."""
    seen = set()
    for symbol, revision, state, p in tracked:
        note = p.get("seyir_v2")
        side = p.get("direction")
        if (state != "CLOSED" or p.get("strategy_id") != "smc" or p.get("model_id")
                or p.get("status") not in ("SL", "TP1", "TP2", "TP3", "TP4")
                or p.get("exit_reason") == "MANUAL_CLOSE" or side not in SIDES
                or not fresh(note, symbol, side, p.get("opened_at"))
                or note.get("reason") == "DATA" or note.get("verdict") not in ("PASS", "WAIT")
                or (symbol, revision) in seen):
            continue
        fill, close = p.get("entry_reached_at"), p.get("resolved_at")
        net, cost, gross = (p.get(k) for k in ("realized_r", "execution_cost_rr", "gross_realized_r"))
        if (not all(number(v) for v in (net, cost, gross)) or cost < 0 or abs(gross-cost-net) > .001
                or type(fill) is not int or type(close) is not int or not p["opened_at"] <= fill < close):
            continue
        seen.add((symbol, revision))
        path = p.get("seyir_path") or {}
        if not isinstance(path, dict):
            path = {}
        context = (symbol, side, str(note.get("regime")), str(note.get("tactical")), str(note.get("route")),
                   str((p.get("payload") or {}).get("execution_costs", {}).get("entry_type")),
                   str(p.get("cost_model")), 4 if p.get("tp4") is not None else 3)
        yield dict(context=context, market=market_state(note), sweep=sweep_status(note),
                   at=note["at"], closed_at_ms=close, net_r=net,
                   decision=note["verdict"], motors=note.get("motors") or [],
                   exit=p.get("exit_reason") or p["status"], peak=path.get("peak"),
                   trough=path.get("trough"),
                   early_net=observed_net(p, close), early_review=bool(path.get("first_review")))


def attribution(rows):
    """Chronological, non-overlapping discovery and later validation per motor/side.

    A candidate adjustment is for research only. Skip overlapping discovery trades.
    A cohort is conditional on the original SMC selection and is not causal.
    """
    groups = defaultdict(list)
    for row in rows:
        seen = set()
        for vote in row["motors"] if isinstance(row["motors"], list) else []:
            if (not isinstance(vote, list) or len(vote) != 3 or not isinstance(vote[0], str)
                    or vote[1] not in SIDES or not number(vote[2]) or not 0 < vote[2] <= 10):
                continue
            key = (*row["context"], vote[0], vote[1])
            if key not in seen:
                groups[key].append(row)
                seen.add(key)
    for key, group in groups.items():
        group.sort(key=lambda r: r["at"])
        boundary = group[len(group)//2]["at"]
        train = [r for r in group if r["closed_at_ms"] < boundary]
        test = [r for r in group if r["at"] >= boundary]
        first, later = summarize(train), summarize(test)
        delta = 0.
        if min(first["n"], later["n"]) >= 300:
            if all(s["expectancy"] >= .2 and (s["profit_factor"] or 0) >= 1.5
                   and s["win_pct"] >= 60 and s["drawdown"] < 10 for s in (first, later)):
                delta = .25
            elif max(first["expectancy"], later["expectancy"]) < 0:
                delta = -.25
        yield dict(key=key, train=first, validation=later, research_delta=delta)


def panel(tracked):
    rows = list(records(tracked))
    if not rows:
        return []
    lines = ["Seyir V2 · gölge takip · fonlama hariç"]
    for verdict, label in (("PASS", "Uyumlu"), ("WAIT", "Bekle")):
        stats = summarize([r for r in rows if r["decision"] == verdict])
        if stats["n"]:
            lines.append(f"{label} · {stats['n']} işlem · {stats['net']:+.2f}R · başarı %{stats['win_pct']:g}")
    # Old plans lack a frozen peer snapshot. Do not assign them a new label.
    known = [r for r in rows if r["market"] != "UNKNOWN"]
    if known:
        lines.append(f"BTC/ETH 24 saat · veri {len(known)}/{len(rows)} işlem")
        for side in SIDES:
            subset = [r for r in known if r["context"][1] == side]
            if subset:
                opposed = [r for r in subset if r["market"] == "OPPOSED"]
                kept = [r for r in subset if r["market"] != "OPPOSED"]
                groups = []
                for label, sample in (("ters", opposed), ("diğer", kept)):
                    if sample:
                        stats = summarize(sample)
                        groups.append(f"{label} {stats['n']} işlem {stats['net']:+.2f}R · %{stats['win_pct']:g}")
                lines.append(f"{side} · " + " · ".join(groups))
    measured = [r for r in rows if r["sweep"] != "UNKNOWN"]
    if measured:
        lines.append(f"15 dk dönüş · veri {len(measured)}/{len(rows)} işlem")
        for confirmed, label in ((True, "Teyitli"), (False, "Teyitsiz")):
            group = [r for r in measured if (r["sweep"] == "CONFIRMED") == confirmed]
            if group:
                stats = summarize(group)
                lines.append(f"{label} · {stats['n']} işlem · {stats['net']:+.2f}R · başarı %{stats['win_pct']:g}")
    observed = [r for r in rows if number(r["peak"]) and number(r["trough"])]
    if observed:
        peak = mean(r["peak"] for r in observed)
        trough = mean(r["trough"] for r in observed)
        lines.append(f"5 dk kapanışları · {len(observed)} işlem · ort. lehte {peak:+.2f}R / aleyhte {trough:+.2f}R")
        lines.append(f"Çıkış incelemesi görülen işlem · {sum(r['early_review'] for r in observed)}")
    reviews = [r for r in rows if r["early_review"]]
    paired = [r for r in reviews if number(r["early_net"])]
    if reviews:
        lines.append(f"İlk V2 çıkışı · {len(paired)}/{len(reviews)} kapanış karşılaştırılabildi")
    if paired:
        actual = sum(r["net_r"] for r in paired)
        trial = sum(r["early_net"] for r in paired)
        lines.append(f"Aynı girişler · SMC {actual:+.2f}R · V2 {trial:+.2f}R · fark {trial-actual:+.2f}R")
        lines.append(f"V2 daha iyi {sum(r['early_net'] > r['net_r'] for r in paired)}"
                     f" · daha kötü {sum(r['early_net'] < r['net_r'] for r in paired)}")
    groups = list(attribution(rows))
    eligible = sum(bool(g["research_delta"]) for g in groups)
    lines.append(f"Motor grubu {len(groups)} · araştırma için ağırlık önerisi {eligible} · canlı etki yok")
    if groups:
        top = max(groups, key=lambda g: g["validation"]["n"])
        symbol, side, _, _, route, _, _, _, motor, direction = top["key"]
        stats = top["validation"]
        lines.append(f"En geniş doğrulama · {symbol.split('/')[0]} {side} · {route} · "
                     f"{motor} {direction} · {stats['n']} işlem · {stats['net']:+.2f}R")
    return lines
