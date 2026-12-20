"""Read-only Telegram bridge. Only fetch a single, current, validated SMC plan."""
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from http.client import HTTPException
import time

from core.candle import Candle

from .gate_seyir import candles, clock, ticker
from .prova import STEP, DAY, HISTORY, Plan, rehearse, verify

PAGE = HISTORY // 3


def _page(name, end):
    raw = candles(name, "15m", (end - PAGE * STEP) // 1000, end // 1000)
    bars = [None] * PAGE
    for row in raw:
        values = [row[k] for k in "ohlcv"]
        if type(row["t"]) is not int or any(type(x) not in (int, float, str) for x in values):
            raise ValueError("Geçersiz Gate mumu")
        t = row["t"] * 1000
        i = PAGE + (t - end) // STEP
        if not 0 <= i < PAGE or bars[i] is not None:
            raise ValueError("Yinelenen veya dönem dışı mum")
        bars[i] = Candle(t, *map(float, values))
    verify(bars, end, PAGE, allow_gaps=True)
    return bars


@lru_cache(maxsize=8)
def history(name, end):
    with ThreadPoolExecutor(max_workers=3) as workers:
        pages = workers.map(lambda t: _page(name, t), [end - i * PAGE * STEP for i in (2, 1, 0)])
        bars = tuple(b for page in pages for b in page)
        if bars.count(None) > 4 or None in bars[-DAY:]:
            raise ValueError("Eksik Gate geçmişi")
        return bars


def _summary(label, arm):
    return (f"{label} · {arm['wins']}/{arm['n']} kâr · ort. {arm['mean']:+.2f}R\n"
            f"Çift maliyet {arm['stress']:+.2f}R · en kötü {arm['worst']:+.2f}R")


def describe(name, plan, end, result):
    title = f"ATLAS | PROVA · {name} {plan.side} · {clock(end // 1000)} TSİ"
    if result["state"] != "REPLAY":
        return f"{title}\nBEKLE · Son kapanış limit ile ilk hedef arasında değil."
    ladder = "Dört hedef" if len(plan.targets) == 4 else "Üç hedef"
    n = len(result["rows"])
    a, b = result["ladder"], result["first"]
    rows = [title, f"Limit {plan.entry:.10g} · Stop {plan.stop:.10g} · İlk fiyat hedefi {plan.first:.10g}",
            f"60 gün · {n} benzer dönem (12 sa.) · {a['n']} limit dolumu"]
    if result["missing"]:
        rows.append(f"Eksik {result['missing']} mum · boşluk içeren dönemler dışarıda.")
    if a["n"]:
        rows += [_summary(ladder, a), _summary("İlk hedefte tamamı", b)]
        hit = [r for r in result["rows"] if r["state"] == "FILLED" and r["first"]["levels"]]
        losses = sum(r["ladder"]["net"] < 0 for r in hit)
        if hit:
            rows.append(f"İlk hedefe ulaşan {len(hit)} işlemden {losses} tanesi kademeli çıkışla zararda kapandı.")
        rows.append(f"{ladder}in tek hedefe göre farkı {a['mean']-b['mean']:+.2f}R/işlem")
        if a["n"] > 1:
            rows.append(f"En iyi dolum hariç ortalama · kademeli {a['without_best']:+.2f}R"
                        f" · tek hedef {b['without_best']:+.2f}R")
    if a["n"] < 20:
        rows.append("BEKLE · 20 dolumdan az. Karşılaştırma için veri yetersiz.")
    elif a["mean"] <= 0:
        rows.append("Kademeli çıkış bu örneklerde masrafları karşılayamadı.")
    elif min(a["stress"], a["without_best"]) <= 0:
        rows.append("Kademeli çıkışın artısı maliyete veya tek bir sonuca bağlı.")
    rows.append("Geçmiş fiyat senaryosu · fonlama hariç. SMC isabet oranı veya emir sinyali değildir.")
    return "\n".join(rows)


def shortlist(pool):
    """List eligible symbols locally. A preview must never start a portfolio scan."""
    now = int(time.time() * 1000)
    end = now // STEP * STEP
    rows = []
    seen = set()
    for item in pool.get_validated_setups(strategy="smc", limit=20):
        stamp = item.evidence_at_ms or item.validated_at_ms
        name = ticker(item.symbol)
        if (not name or name in seen or item.symbol != f"{name}/USDT:USDT"
                or type(stamp) is not int or not end <= stamp <= now
                or not pool.is_current_opportunity(item)):
            continue
        try:
            plan = Plan.from_setup(item)
        except (ValueError, TypeError, ArithmeticError, AttributeError):
            continue
        rows.append(f"/prova {name} · {plan.side} · limit {plan.entry:.10g}")
        seen.add(name)
        if len(rows) == 10:
            break
    if not rows:
        return "BEKLE · Bu 15 dakikada provaya uygun SMC LIMIT planı bulunamadı."
    return "\n".join(["ATLAS | PROVA · Gate USDT vadeli", *rows,
                       "Sembolü yazarak iki çıkışı karşılaştır. Takip başlatılmaz."])


def observe(pool, symbol):
    name = ticker(symbol)
    if not name or symbol != f"{name}/USDT:USDT":
        return "Kullanım · /prova ADA"
    items = pool.get_validated_setups(symbol=symbol, strategy="smc", limit=20)
    item = next((x for x in items if x.symbol == symbol and x.entry_type == "LIMIT"
                 and not x.model_id and pool.is_current_opportunity(x)), None)
    if item is None:
        return f"{name} · BEKLE · Havuzda güncel SMC LIMIT planı yok."
    now = int(time.time() * 1000)
    end = now // STEP * STEP
    stamp = item.evidence_at_ms or item.validated_at_ms
    if type(stamp) is not int or not end <= stamp <= now:
        return f"{name} · BEKLE · Bu 15 dakikalık dönemde plan yenilenmedi."
    try:
        plan = Plan.from_setup(item)
        result = rehearse(plan, history(name, end), end)
    except (OSError, HTTPException, ArithmeticError, TypeError, KeyError, AttributeError, ValueError):
        return f"{name} · BEKLE · Plan, giderler veya 60 günlük Gate geçmişi doğrulanamadı."
    if (not pool.is_current_opportunity(item)
            or not now <= int(time.time() * 1000) < end + STEP):
        return f"{name} · BEKLE · Plan veya mum değişti. Prova geçersiz."
    return describe(name, plan, end, result)
