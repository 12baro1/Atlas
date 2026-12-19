"""Chat-scoped theoretical signals. All transitions share the pool transaction."""
from datetime import datetime
from zoneinfo import ZoneInfo

import json
import math
import time

import requests

from core.candle import Candle
from killzone_break import break_lost
from tracking_history import BAR, MINUTE, TEN_SECONDS, QUARTER_HOUR, EvidenceMissing, candle_history_expired, indexed, matches, trades_match
from market_plan_safety import MAX_MARKET_SIGNAL_AGE_MS, market_entry_risk_valid
from telegram_prices import confirmed_target_levels, displayed_target_number, format_price, tracked_levels
from trade_journal import TradeJournal


# Gate history and websocket backfill can lag behind 5m candle closure.
# Do not declare an unconfirmed entry permanently unverifiable in ~3 minutes.
# The retry schedule is bounded (up to 16m), preserving eventual termination.
QUICK_VERIFICATION_ATTEMPTS = 3
LIMIT_ENTRY_GAP_MESSAGE = "İşlem fiyatları giriş seviyesini atladı"
LIMIT_ENTRY_GAP_UNVERIFIED = "LIMIT_ENTRY_GAP_UNVERIFIED"


class LimitEntryGap(EvidenceMissing):
    """A verified tape crosses an unconfirmed LIMIT without an exact print."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS chat_follows(
 chat TEXT NOT NULL, symbol TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0,
 PRIMARY KEY(chat,symbol));
CREATE TABLE IF NOT EXISTS chat_tracking_preferences(
 chat TEXT NOT NULL, symbol TEXT NOT NULL, muted INTEGER NOT NULL,
 changed_at INTEGER NOT NULL, suppress_through INTEGER NOT NULL,
 PRIMARY KEY(chat,symbol));
CREATE TABLE IF NOT EXISTS chat_plans(
 chat TEXT NOT NULL, symbol TEXT NOT NULL, revision INTEGER NOT NULL,
 setup_id TEXT NOT NULL, state TEXT NOT NULL, payload TEXT NOT NULL,
 PRIMARY KEY(chat,symbol,revision));
CREATE INDEX IF NOT EXISTS chat_plan_state ON chat_plans(symbol,state);
CREATE TABLE IF NOT EXISTS post_exit_watch(
 chat TEXT NOT NULL, symbol TEXT NOT NULL, revision INTEGER NOT NULL,
 cursor_ms INTEGER NOT NULL, next_at INTEGER NOT NULL DEFAULT 0,
 attempts INTEGER NOT NULL DEFAULT 0, hits TEXT NOT NULL DEFAULT '[]', incomplete INTEGER NOT NULL DEFAULT 0, done INTEGER NOT NULL DEFAULT 0,
 PRIMARY KEY(chat,symbol,revision));
CREATE INDEX IF NOT EXISTS post_exit_due ON post_exit_watch(done,next_at);
CREATE TABLE IF NOT EXISTS chat_events(
 id INTEGER PRIMARY KEY, chat TEXT NOT NULL, symbol TEXT NOT NULL,
 revision INTEGER NOT NULL, event TEXT NOT NULL, message TEXT NOT NULL, delivered INTEGER DEFAULT 0,
 UNIQUE(chat,symbol,revision,event));
CREATE TABLE IF NOT EXISTS chat_event_delivery(
 event_id INTEGER PRIMARY KEY REFERENCES chat_events(id),
 state TEXT NOT NULL CHECK(state IN ('sending','retry','uncertain','failed','sent')),
 attempts INTEGER NOT NULL, next_at INTEGER NOT NULL, message_id INTEGER);
CREATE INDEX IF NOT EXISTS chat_event_pending ON chat_events(chat,delivered,id);
"""




class CandleSimulation(TradeJournal):
    """Reuse journal execution rules with persistence owned by the pool transaction."""
    _INCLUDE_OPENING_TIMESTAMP = True

    def __init__(self):
        pass

    def _persist_signal_outcome(self, outcome):
        pass

    def _signal_outcome_expiry_hours(self):
        return 0


def event(conn, chat, symbol, revision, kind, message, plan):
    message += "\n" + tracked_levels(plan)
    conn.execute("INSERT OR IGNORE INTO chat_events(chat,symbol,revision,event,message) VALUES(?,?,?,?,?)",
                 (chat, symbol, revision, kind, f"{symbol.replace(':USDT', '')} — {message}"))


def _same_trade_setup(previous, setup, previous_id):
    """Closed plans must not be reopened by republishing identical trade geometry."""
    if previous_id == setup.get("setup_id"):
        return True
    if previous.get("strategy_id") != setup.get("strategy_id"):
        return False
    if previous.get("direction") != setup.get("direction"):
        return False
    levels = (("entry", "entry_price"), ("stop_loss", "stop_loss"),
              ("tp1", "tp1"), ("tp2", "tp2"), ("tp3", "tp3"))
    if previous.get("tp4") is not None or setup.get("tp4") is not None:
        levels += (("tp4", "tp4"),)
    try:
        return all(math.isclose(float(previous[old]), float(setup[new]),
                                rel_tol=1e-9, abs_tol=0.0)
                   for old, new in levels)
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


def transition(conn, chat, symbol, revision, setup, *, announce, user_requested=False):
    """Apply the tracking transition and report why a requested setup was blocked."""
    now = int(time.time() * 1000)
    separate = False
    current = conn.execute("SELECT setup_id,state,payload FROM chat_plans WHERE chat=? AND symbol=? AND revision=?",
                           (chat, symbol, revision)).fetchone()
    if current:
        previous_id, state, raw = current
        old = json.loads(raw)
        if setup and previous_id == setup["setup_id"] and state not in {"INVALIDATED", "REMOVED"}:
            if state == "CLOSED":
                return "SETUP_PREVIOUSLY_CLOSED"
            if state == "UNVERIFIED":
                return "SETUP_PREVIOUSLY_UNVERIFIED"
            return None
        old_market = (old.get("payload") or {}).get("execution_costs", {}).get("entry_type") == "MARKET"
        pending_market = state == "WAITING" and old_market
        separate = bool(
            user_requested and setup and state == "AMBIGUOUS" and old_market
            and old.get("opened_at") and now - old["opened_at"] > MAX_MARKET_SIGNAL_AGE_MS
            and not entry_confirmed(old) and not _same_trade_setup(old, setup, previous_id)
        )
        if (state in {"ACTIVE", "AMBIGUOUS"} or pending_market) and not separate:
            # Preserve open positions and plans pending verification.
            # Notify the follower once per distinct new pool setup.
            if setup and previous_id != setup["setup_id"] and announce:
                kind = "SETUP_CHANGED:" + str(setup["setup_id"])
                event(conn, chat, symbol, revision, kind,
                      "HAVUZDA YENİ SETUP VAR\n"
                      "Bu semboldeki mevcut takip kaydı devam ediyor.",
                      old)
            return "PREVIOUS_" + state
        if state == "WAITING" and not setup:
            old["resolved_at"] = now
            conn.execute("UPDATE chat_plans SET state='INVALIDATED',payload=? WHERE chat=? AND symbol=? AND revision=?",
                         (json.dumps(old),chat, symbol, revision))
            if announce and not setup:
                event(conn, chat, symbol, revision, "INVALIDATED", "SETUP KALDIRILDI\nNeden: Strateji yapısı bozuldu. Yeni setup bekleniyor.", old)
    if not setup:
        return
    # Pool publications are informational. Only a user-requested command may
    # start tracking an untracked symbol or restart after a terminal plan.
    # A still-WAITING user-selected plan may be replaced as its setup evolves.
    if not user_requested and (not current or state != "WAITING" or setup.get("entry_type") == "MARKET"):
        return
    # Prior revisions may still be replaying. Preserve confirmed positions
    # and prevent duplicate geometry across historical and live revisions.
    prior = conn.execute(
        "SELECT setup_id,state,payload FROM chat_plans WHERE chat=? AND symbol=? "
        "AND (state IN ('CLOSED','INVALIDATED') OR (revision<>? AND state IN ('ACTIVE','WAITING','AMBIGUOUS')))",
        (chat, symbol, revision),
    ).fetchall()
    for prior_id, prior_state, raw in prior:
        prior_plan = json.loads(raw)
        if prior_state == "INVALIDATED":
            if prior_plan.get("exit_reason") == "KILLZONE_5M_STRUCTURE_BREAK_LOST":
                old_event = (prior_plan.get("killzone") or {}).get("break_event_id")
                if prior_id == setup["setup_id"] or (old_event and old_event == (setup.get("killzone") or {}).get("break_event_id")):
                    return "KILLZONE_5M_STRUCTURE_BREAK_LOST"
            continue
        same_setup = _same_trade_setup(prior_plan, setup, prior_id)
        if prior_state == "CLOSED" and same_setup:
            return "SETUP_PREVIOUSLY_CLOSED"
        if same_setup or prior_state == "ACTIVE" or (prior_state == "AMBIGUOUS" and entry_confirmed(prior_plan)):
            return "PREVIOUS_" + prior_state
    if current and state == "WAITING":
        old["resolved_at"] = now
        conn.execute("UPDATE chat_plans SET state='INVALIDATED',payload=? WHERE chat=? AND symbol=? AND revision=?",
                     (json.dumps(old), chat, symbol, revision))
    revision += 1
    costs = dict(setup.get("execution_costs") or {}, entry_type=setup["entry_type"])
    outcome = dict(symbol=symbol, direction=setup["direction"], entry=setup["entry_price"],
                   stop_loss=setup["stop_loss"], tp1=setup["tp1"], tp2=setup["tp2"], tp3=setup["tp3"],
                   strategy=setup["strategy_name"], strategy_id=setup["strategy_id"], opened_at=now, status="PENDING",
                   partial_weights=costs.get("partial_exit_weights") or CandleSimulation()._signal_partial_weights(), realized_r=0.0,
                   entry_reached=False, payload={"execution_costs":costs})
    from pusula.seyir_v2 import fresh
    from config import Config
    if Config.SEYIR_V2_SHADOW and fresh(setup.get("seyir_v2"), symbol, setup["direction"], now):
        outcome["seyir_v2"] = setup["seyir_v2"]
    if setup.get("tp4") is not None:
        outcome.update(tp4=setup["tp4"], break_even_target=3)
    if setup.get("model_id"):
        outcome.update(model_id=setup["model_id"], killzone=setup.get("killzone") or {})
        confirmed = outcome["killzone"].get("confirmed_until_ms")
        if (setup["entry_type"] == "LIMIT" and outcome["killzone"].get("break_price") is not None
                and type(confirmed) is int and 0 < confirmed <= now and confirmed % BAR == 0):
            # Audit intervening closes. resolve_bar uses opened_at as the
            # earliest executable time so this never backdates a fill.
            outcome["next_bar_time"] = confirmed
    conn.execute("UPDATE chat_follows SET revision=? WHERE chat=? AND symbol=?", (revision, chat, symbol))
    conn.execute("INSERT INTO chat_plans VALUES(?,?,?,?,?,?)",
                 (chat, symbol, revision, setup["setup_id"], "WAITING", json.dumps(outcome)))
    if announce:
        if separate:
            event(conn, chat, symbol, revision, "SETUP",
                  "YENİ SETUP TAKİBE ALINDI\nÖnceki kaydın doğrulaması sürüyor.", outcome)
            return
        label = "YENİ SETUP" if not current or state in {"INVALIDATED","CLOSED","UNVERIFIED","REMOVED"} else "SETUP GÜNCELLENDİ"
        previous = f"\nEski: {old['direction']} | {old['strategy']}" if current else ""
        event(conn, chat, symbol, revision, "SETUP", f"{label}{previous}\nYeni: {outcome['direction']} | {outcome['strategy']}", outcome)


def watch_closed_targets(conn, chat, symbol, revision, plan):
    hits = confirmed_target_levels(plan)
    if not hits or not plan.get("resolved_at"):
        return
    if not any(plan.get(f"tp{i}") is not None and i not in hits for i in (1, 2, 3, 4)):
        return
    end = int(plan["resolved_at"])
    conn.execute("INSERT OR IGNORE INTO post_exit_watch(chat,symbol,revision,cursor_ms) "
                 "VALUES(?,?,?,?)", (chat, symbol, revision, end))


def next_bar(plan):
    if "next_bar_time" in plan:
        start = plan["next_bar_time"]
        if "parent_prices" not in plan:
            start = max(start, plan.get("verified_until", 0) // BAR * BAR)
        return start
    if "last_processed_candle_time" in plan:
        # Older plans with only this cursor already consumed the entire 15m bar.
        return (plan["last_processed_candle_time"] // QUARTER_HOUR + 1) * QUARTER_HOUR
    return (plan["opened_at"] // BAR + 1) * BAR


def _exit_levels_in_bar(plan, candle):
    long = plan["direction"] == "LONG"
    stop = plan.get("trailing_stop") or plan["stop_loss"]
    targets = [plan[f"tp{i}"] for i in (1, 2, 3, 4)
               if plan.get(f"tp{i}") is not None and i not in plan.get("tps_hit", [])]
    touched = [price for price in targets if (candle.high >= price if long else candle.low <= price)]
    stopped = candle.low <= stop if long else candle.high >= stop
    return targets, touched, stopped


def _market_entry_risk_valid(plan, entry):
    return market_entry_risk_valid(
        plan["direction"], plan["entry"], entry, plan["stop_loss"], plan["tp1"],
        plan["payload"]["execution_costs"],
    )


def apply_bar(plan, candle, width):
    """Return False without mutating the plan if OHLC cannot order its events."""
    if getattr(candle, "volume", None) == 0:
        plan["last_processed_candle_time"] = candle.time
        return True
    long = plan["direction"] == "LONG"
    market = not plan["entry_reached"] and plan["payload"]["execution_costs"]["entry_type"] == "MARKET"
    entry = candle.open if market else plan["entry"]
    adjusted = plan
    if market and entry is not None and plan.get("tp4") is not None:
        from market_plan_safety import four_target_market_tp1
        from target_ladder import valid_geometry
        costs = plan["payload"]["execution_costs"]
        tp1 = four_target_market_tp1(plan["direction"], entry, plan["stop_loss"], costs)
        if tp1 is None or not valid_geometry(plan["direction"], entry, plan["stop_loss"],
                                             [tp1, plan["tp2"], plan["tp3"], plan["tp4"]]):
            plan.update(status="ENTRY_REJECTED", resolved_at=candle.time)
            return True
        adjusted = {**plan, "tp1": tp1}
    _, touched, stopped = _exit_levels_in_bar(adjusted, candle)
    if not plan["entry_reached"]:
        if market:
            if entry is None:
                return False
            if not _market_entry_risk_valid(adjusted, entry):
                plan.update(status="ENTRY_REJECTED", resolved_at=candle.time)
                return True
        elif not candle.low <= entry <= candle.high:
            plan["last_processed_candle_time"] = candle.time
            return True
        elif touched or stopped:
            return False

    if len(set(touched)) > 1 and width > 1:
        return False
    if touched:
        entry_stop_touched = (plan[f"tp{plan.get('break_even_target', CandleSimulation._BREAK_EVEN_TARGET)}"] in touched
                              and (candle.low <= entry if long else candle.high >= entry))
        if stopped or entry_stop_touched:
            return False
    if market:
        plan.update(entry=entry, tp1=adjusted["tp1"], entry_reached=True, entry_reached_at=candle.time)
        costs = plan["payload"]["execution_costs"]
        # Only newly marked plans may use price-ranked weights. A legacy
        # pending/active record keeps the allocation it was originally shown.
        if plan.get("tp4") is not None and costs.get("partial_exit_weight_basis") == "price_rank":
            from target_ladder import four_weights_by_price, prices
            weights = four_weights_by_price(plan["direction"], prices(plan))
            plan["partial_weights"] = weights
            plan["payload"] = {**plan["payload"], "execution_costs": {**costs, "partial_exit_weights": weights}}
    CandleSimulation().resolve_signal_outcome(plan, [candle])
    if plan["status"] != "PENDING":
        plan["resolved_at"] = candle.time + width
    return True


def resolve_bar(plan, symbol, candle, width, history, now):
    verified = max(plan["opened_at"], plan.get("verified_until", 0))
    if candle.time + width <= verified:
        return False
    if getattr(candle, "volume", None) == 0 and candle.low == candle.high:
        plan["last_processed_candle_time"] = candle.time
        plan["verified_until"] = candle.time + width
        return False
    if candle.time >= verified and apply_bar(plan, candle, width):
        plan["verified_until"] = candle.time + width
        return False
    if width == BAR and candle.time < verified:
        can_skip_tail = False
        if entry_confirmed(plan):
            _, touched, stopped = _exit_levels_in_bar(plan, candle)
            can_skip_tail = not touched and not stopped
        elif plan["payload"]["execution_costs"]["entry_type"] == "LIMIT":
            can_skip_tail = not candle.low <= plan["entry"] <= candle.high
        if can_skip_tail:
            # The complete range also bounds the unprocessed portion.
            plan["last_processed_candle_time"] = candle.time
            plan["verified_until"] = candle.time + width
            return False
    if history is None:
        raise EvidenceMissing("Mum içinde giriş, hedef veya stop sırası belirsiz")
    if width in (MINUTE, TEN_SECONDS):
        if width == MINUTE:
            # Gate futures publishes 10s candles. These can prove entry and
            # exit order within a conflicting 1m candle without downloading
            # thousands of individual fills. Verify the complete 1m aggregate
            # before trusting the subdivision; otherwise fall back to trades.
            try:
                fine = child_range(history, symbol, candle.time, MINUTE, TEN_SECONDS, now)
            except requests.HTTPError as exc:
                if not candle_history_expired(exc):
                    raise
                fine = []
            except (EvidenceMissing, KeyError, TypeError, ValueError, AttributeError):
                fine = []
            if len(fine) == MINUTE // TEN_SECONDS and all(fine) and matches(candle, fine):
                for child in fine:
                    resolve_bar(plan, symbol, child, TEN_SECONDS, history, now)
                    if plan["status"] != "PENDING":
                        break
                return True
        children = (history.ticks(symbol, candle.time) if width == MINUTE
                    else history.trade_range(symbol, candle.time, candle.time + width))
        return _replay_trade_groups(plan, candle, width, verified, children)
    for step in ((5 * MINUTE, MINUTE) if width == QUARTER_HOUR else (MINUTE,)):
        try:
            children = child_range(history, symbol, candle.time, width, step, now)
        except requests.HTTPError as exc:
            if not candle_history_expired(exc):
                raise
            continue
        if all(children) and matches(candle, children):
            break
    else:
        if width == BAR and hasattr(history, "trade_range"):
            trades = history.trade_range(symbol, candle.time, candle.time + width)
            if isinstance(trades, list) and trades_match(candle, trades):
                return _replay_trade_groups(plan, candle, width, verified, trades)
        raise EvidenceMissing("Alt mum veya işlem geçmişi üst mumla doğrulanamadı")
    for child in children:
        resolve_bar(plan, symbol, child, step, history, now)
        if plan["status"] != "PENDING":
            break
    return True


def _replay_trade_groups(plan, candle, width, verified, children):
    if not isinstance(children, list) or not trades_match(candle, children):
        raise EvidenceMissing(
            f"İşlem geçmişi {width // 1000}s mumun fiyat ve hacmini doğrulamıyor"
        )
    previous_low = previous_high = candle.open
    for index, group in enumerate(children):
        low, high = min(group.prices), max(group.prices)
        entry = plan["entry"]
        skipped_entry = (entry not in group.prices
                         and min(previous_low, low) < entry < max(previous_high, high))
        previous_low, previous_high = low, high
        if group.time < verified:
            continue
        only_price = low if low == high else None
        first = candle.open if index == 0 else only_price
        last = candle.close if index == len(children) - 1 else only_price
        if not plan["entry_reached"]:
            market = plan["payload"]["execution_costs"]["entry_type"] == "MARKET"
            if market and first is None:
                raise EvidenceMissing("Aynı milisaniyede piyasa giriş fiyatı doğrulanamadı")
            if not market and skipped_entry:
                raise LimitEntryGap(LIMIT_ENTRY_GAP_MESSAGE)
        # The enclosing candle proves its endpoints. Inside a tied
        # group the simulator can use the range if event order is immaterial.
        tick = Candle(group.time, first, high, low, last, group.volume)
        if not apply_bar(plan, tick, 1):
            if low != high:
                raise EvidenceMissing("Aynı milisaniyede işlem seviyelerinin sırası doğrulanamadı")
            raise EvidenceMissing("İşlem fiyatı plan seviyeleriyle uyuşmuyor")
        plan["verified_until"] = group.time + 1
        if plan["status"] != "PENDING":
            break
    return True


def child_range(history, symbol, start, span, width, now):
    bars = indexed(history.candles(symbol, start, width, span // width), width, now)
    return [bars.get(t) for t in range(start, start + span, width)]


def recover_missing_bar(history, symbol, start, now, span):
    for width in ((BAR, MINUTE) if span == QUARTER_HOUR else (MINUTE,)):
        children = child_range(history, symbol, start, span, width, now)
        if all(children):
            return Candle(start, children[0].open, max(c.high for c in children),
                          min(c.low for c in children), children[-1].close, sum(c.volume for c in children))
    raise EvidenceMissing(f"{span // MINUTE}m geçmişi eksik, alt mumlar aralığı tamamlamıyor")


def mark_position(plan, price, stamp, *, source="trade"):
    weights = CandleSimulation()._norm_partial_weights(plan)
    remaining = 1 - sum(weights[i-1] for i in plan.get("tps_hit", []))
    sign = 1 if plan["direction"] == "LONG" else -1
    plan["open_r"] = sign * (price - plan["entry"]) * remaining / abs(plan["entry"] - plan["stop_loss"])
    plan["mark_source"] = source
    plan["mark_time"] = stamp
    plan["mark_price"] = price


def evaluate_live(symbol, state, raw, now, read_trades):
    """Replay a completed slice of public trades; the open candle is never a fill."""
    plan = json.loads(raw)
    cursor = plan["opened_at"]
    if plan["entry_reached"] or any(
        key in plan for key in ("next_bar_time", "last_processed_candle_time", "verified_until")
    ):
        cursor = max(cursor, next_bar(plan), plan.get("verified_until", 0))
    # Leave two seconds for the exchange to publish trades. The historical
    # worker owns older gaps and ambiguous evidence.
    end = (now // 1000 - 2) * 1000
    if state not in {"ACTIVE", "WAITING"} or not 0 < end - cursor <= BAR:
        return
    guarded = not plan["entry_reached"] and (plan.get("killzone") or {}).get("break_price") is not None
    if guarded:
        # Let history verify the 5m close before processing trades in the next bar.
        start_bar = plan.get("next_bar_time", plan["opened_at"] // BAR * BAR)
        if end >= start_bar + BAR:
            return
    start = cursor // 1000 * 1000
    try:
        groups = read_trades(symbol, start, end)
    except EvidenceMissing:
        return
    previous = plan.get("live_price")
    first_group = True
    for group in groups:
        if group.time < cursor:
            continue
        low, high = min(group.prices), max(group.prices)
        price = low if low == high else None
        if not plan["entry_reached"]:
            entry = plan["entry"]
            if price is None and (low <= entry <= high or
                                  plan["payload"]["execution_costs"]["entry_type"] == "MARKET"):
                break
            if previous is not None and (previous < entry < low or high < entry < previous):
                break
        tick = Candle(group.time, price, high, low, price, group.volume)
        if not apply_bar(plan, tick, 1):
            break
        # Only the first time group in a complete range beginning exactly
        # at the review boundary can establish the next opening price.
        if first_group and plan.get("seyir_exit") and group.time < cursor + BAR:
            from config import Config
            from pusula.seyir_forward import observe_open
            if Config.SEYIR_V2_SHADOW:
                observe_open(plan, cursor, price, group.volume, "trade")
        first_group = False
        previous = price
        plan["verified_until"] = group.time + 1
        plan["next_bar_time"] = plan["verified_until"] // BAR * BAR
        plan["live_price"] = price
        if plan["status"] != "PENDING":
            return ("INVALIDATED" if plan["status"] == "ENTRY_REJECTED" else "CLOSED"), plan
    if plan.get("verified_until", 0) > cursor:
        if plan["entry_reached"] and previous is not None:
            mark_position(plan, previous, plan["verified_until"] - 1)
        elif previous is None:
            plan.pop("open_r", None)
        return ("ACTIVE" if plan["entry_reached"] else "WAITING"), plan


def evaluate(symbol, state, raw, now, candles=None, history=None):
    plan = json.loads(raw)
    if plan.get("manual_review") or plan.get("retry_at", 0) > now:
        return
    if history is None and plan.get("verified_until"):
        return
    start = next_bar(plan)
    if not plan["entry_reached"] and not any(
        key in plan for key in ("next_bar_time", "last_processed_candle_time", "verified_until")
    ) and (plan["opened_at"] % BAR or (plan.get("killzone") or {}).get("break_price") is not None):
        # Resolve the signal's partial opening candle when live trades were unavailable.
        start = plan["opened_at"] // BAR * BAR
    width = plan.get("parent_width", QUARTER_HOUR) if "parent_prices" in plan else BAR
    count = min(1 if width == QUARTER_HOUR else 96, (now - start) // width)
    if count <= 0:
        return
    # Older code set entry_reached before proving the order and omitted its timestamp.
    if state == "AMBIGUOUS" and not plan.get("entry_reached_at"):
        plan["entry_reached"] = entry_confirmed(plan)
    try:
        if history:
            plan["history_checked_at"] = now
            candles = history.candles(symbol, start, width, count)
        bars = indexed(candles or [], width, now)
        last_available = max(bars, default=0)
        if not history and last_available < start:
            return
        for stamp in range(start, start + count * width, width):
            candle = bars.get(stamp)
            recovered = False
            if candle is None:
                if history is None or stamp in bars:
                    raise EvidenceMissing(f"{width // MINUTE}m geçmişinde eksik veya çelişkili mum")
                candle = recover_missing_bar(history, symbol, stamp, now, width)
                recovered = True
            # Pin the parent while verified children advance the journal cursor.
            plan["next_bar_time"] = stamp
            prices = [candle.open, candle.high, candle.low, candle.close]
            if plan.get("parent_prices", prices) != prices:
                raise EvidenceMissing(f"Kısmen doğrulanmış {width // MINUTE}m mumun fiyatları değişti")
            plan["parent_width"] = width
            plan["parent_prices"] = prices
            refined = resolve_bar(plan, symbol, candle, width, history, now)
            if width == BAR and plan.get("seyir_exit"):
                from config import Config
                from pusula.seyir_forward import observe_open
                if Config.SEYIR_V2_SHADOW:
                    observe_open(plan, stamp, candle.open, getattr(candle, "volume", None), "bar")
            plan["next_bar_time"] = stamp + width
            plan.pop("parent_prices")
            plan.pop("parent_width")
            plan.pop("verified_until", None)
            plan.pop("live_price", None)
            for key in ("ambiguity_reason", "blocked_at", "retry_at", "retry_count", "network_failures", "limit_gap_attempts"):
                plan.pop(key, None)
            if plan["status"] != "PENDING":
                return ("INVALIDATED" if plan["status"] == "ENTRY_REJECTED" else "CLOSED"), plan
            if (width == BAR and not plan["entry_reached"]
                    and break_lost(plan["direction"], candle.close, (plan.get("killzone") or {}).get("break_price"))):
                plan.update(status="ENTRY_REJECTED", exit_reason="KILLZONE_5M_STRUCTURE_BREAK_LOST",
                            resolved_at=stamp + width, invalidating_close=candle.close)
                return "INVALIDATED", plan
            if plan["entry_reached"]:
                volume = getattr(candle, "volume", None)
                if volume is None:
                    # Legacy OHLC-only feeds can value a position for display,
                    # but cannot establish a traded price for manual closure.
                    mark_position(plan, candle.close, stamp + width, source="indicative")
                elif math.isfinite(volume) and volume > 0:
                    mark_position(plan, candle.close, stamp + width, source="bar_close")
                    if width == BAR and plan.get("seyir_v2"):
                        from pusula.seyir_v2 import monitor
                        from config import Config
                        if Config.SEYIR_V2_SHADOW:
                            from pusula.profit_guard import track_protection
                            from pusula.seyir_forward import freeze_review
                            monitor(plan, candle.close, stamp + width)
                            path = plan.get("seyir_path")
                            if (isinstance(path, dict) and path.get("action") == "REVIEW"
                                    and "seyir_exit" not in plan):
                                freeze_review(plan, stamp + width, confirmed_target_levels(plan),
                                              CandleSimulation()._norm_partial_weights(plan))
                            track_protection(plan, candle, stamp + width)
                else:
                    # A carried-forward close is not a new executable price.
                    for key in ("mark_source", "mark_time", "mark_price", "open_r"):
                        plan.pop(key, None)
            if recovered or refined or (not history and stamp == last_available):
                break
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        if not plan.get("verified_until"):
            plan.pop("parent_prices", None)
        plan.pop("open_r", None)
        prior_block = plan.get("blocked_at")
        prior_reason = plan.get("ambiguity_reason")
        plan["blocked_at"] = next_bar(plan)
        plan["ambiguity_reason"] = str(exc) if isinstance(exc, EvidenceMissing) else f"Gate.io geçmiş verisi alınamadı ({type(exc).__name__})"
        temporary = isinstance(exc, (TimeoutError, ConnectionError, requests.Timeout, requests.ConnectionError))
        if isinstance(exc, requests.HTTPError) and exc.response is not None:
            status = exc.response.status_code
            temporary = status in {408, 429, 500, 502, 503, 504}
            plan["ambiguity_reason"] = (
                "Gate.io mum geçmişi saklama sınırının dışında (HTTP 400)"
                if candle_history_expired(exc) else f"Gate.io geçmiş verisi alınamadı (HTTP {status})"
            )
        if history and temporary:
            # Preserve a proven gap's streak through transient transport errors.
            if prior_reason == LIMIT_ENTRY_GAP_MESSAGE:
                plan["ambiguity_reason"] = prior_reason
            failures = plan.get("network_failures", 0) + 1
            plan["network_failures"] = failures
            plan["retry_at"] = now + MINUTE * 2 ** min(failures - 1, 4)
            return "AMBIGUOUS", plan
        if history:
            if not isinstance(exc, LimitEntryGap):
                plan.pop("limit_gap_attempts", None)
            plan.pop("network_failures", None)
            attempts = plan.get("retry_count", 0) + 1
            plan["retry_count"] = attempts
            if (isinstance(exc, LimitEntryGap) and not entry_confirmed(plan)
                    and (plan.get("payload") or {}).get("execution_costs", {}).get("entry_type") == "LIMIT"):
                # Count consecutive observations of the same gap only, including
                # legacy rows on their next scheduled check.
                same_gap = prior_reason == LIMIT_ENTRY_GAP_MESSAGE and prior_block == plan["blocked_at"]
                gap_attempts = (plan.get("limit_gap_attempts", attempts - 1) + 1) if same_gap else 1
                plan["limit_gap_attempts"] = gap_attempts
                if gap_attempts >= QUICK_VERIFICATION_ATTEMPTS:
                    plan.update(status="UNVERIFIED", exit_reason=LIMIT_ENTRY_GAP_UNVERIFIED, resolved_at=now)
                    plan.pop("retry_at", None)
                    return "UNVERIFIED", plan
            if attempts < QUICK_VERIFICATION_ATTEMPTS:
                delay = MINUTE * 2 ** (attempts - 1)
            elif entry_confirmed(plan):
                delay = 15 * MINUTE
            else:
                delay = 15 * MINUTE * 2 ** min((attempts - QUICK_VERIFICATION_ATTEMPTS) // 3, 4)
            plan["retry_at"] = now + delay
        return "AMBIGUOUS", plan
    return ("ACTIVE" if plan["entry_reached"] else "WAITING"), plan


def evaluate_with_rechecks(symbol, state, raw, now, history, stop_event):
    """Use the initial retry allowance together, then keep the scheduled backoff."""
    result = evaluate(symbol, state, raw, now, history=history)
    for _ in range(QUICK_VERIFICATION_ATTEMPTS - 1):
        if not result or stop_event.is_set():
            break
        state, plan = result
        if (state != "AMBIGUOUS" or plan.get("network_failures")
                or not 0 < plan.get("retry_count", 0) < QUICK_VERIFICATION_ATTEMPTS):
            break
        history.clear_cached_evidence()
        retry_plan = dict(plan)
        retry_plan.pop("retry_at", None)
        checked = evaluate(symbol, state, json.dumps(retry_plan), now, history=history)
        if checked is None:
            break
        result = checked
    return result


def entry_confirmed(plan):
    return bool((plan.get("entry_reached") and plan.get("entry_reached_at")) or confirmed_target_levels(plan))


MAX_MANUAL_CLOSE_MARK_AGE_MS = 60_000


def close_remaining_at_verified_mark(plan, now):
    """Close only the remaining paper quantity at the last verified price."""
    from target_ladder import prices

    if plan.get("status") != "PENDING" or not entry_confirmed(plan):
        return None
    stamp, verified = plan.get("mark_time"), plan.get("verified_until")
    if type(stamp) is not int or not 0 <= now - stamp <= MAX_MANUAL_CLOSE_MARK_AGE_MS:
        return None
    if plan.get("mark_source") == "bar_close":
        # Full bars advance next_bar_time and deliberately clear verified_until.
        # A partially replayed next bar supersedes the old close.
        if verified is not None or plan.get("next_bar_time") != stamp or "parent_prices" in plan:
            return None
    elif (plan.get("mark_source", "trade") != "trade" or type(verified) is not int
          or verified not in (stamp, stamp + 1)):
        return None
    sim = CandleSimulation()
    price = sim._num(plan.get("mark_price"))
    entry, stop = (sim._num(plan.get(key)) for key in ("entry", "stop_loss"))
    side = plan.get("direction")
    if (side not in {"LONG", "SHORT"} or not all(
            value is not None and math.isfinite(value) and value > 0 for value in (price, entry, stop))
            or entry == stop):
        return None
    sign = 1 if side == "LONG" else -1
    targets = prices(plan)
    hits = confirmed_target_levels(plan)
    weights = sim._norm_partial_weights(plan)
    remaining = max(0.0, 1.0 - sum(weights[i - 1] for i in hits))
    if remaining <= 1e-9:
        return None
    risk = abs(entry - stop)
    # Reconstruct realized partials from their saved prices and sizes, then
    # value only the still-open quantity at the confirmed reference.
    realized = sum(sign * (float(targets[i - 1]) - entry) * weights[i - 1] / risk for i in hits)
    realized += sign * (price - entry) * remaining / risk
    closed = dict(plan, exit_reason="MANUAL_CLOSE", manual_exit_price=price,
                  manual_exit_fraction=remaining, realized_r=realized,
                  tps_hit=list(hits))
    sim._finalize_signal_outcome(closed)
    closed["resolved_at"] = now
    closed.pop("open_r", None)
    return closed


def open_net_summary(plan, now):
    """Value the current stop and a verified mark without touching the tracked record."""
    from pusula.seyir_forward import estimate_exit
    from pusula.seyir_v2 import number
    from target_ladder import prices

    try:
        if not isinstance(plan, dict) or plan.get("status") != "PENDING" or not entry_confirmed(plan):
            return ""
        weights = plan.get("partial_weights")
        if isinstance(weights, dict):
            weights = [weights.get(f"tp{i}") for i in range(1, len(prices(plan)) + 1)]
        trial = dict(hits=confirmed_target_levels(plan), weights=weights)
        stop = plan.get("trailing_stop")
        if stop is None:
            stop = plan.get("stop_loss")
        projected = estimate_exit(plan, trial, stop)
        if not projected:
            return ""
        possible = close_remaining_at_verified_mark(plan, now)
        at_stop = round(projected["net_r"], 4)
        lines = [f"Stopta {at_stop:+.4f}R"]
        if possible and number(possible.get("realized_r")):
            current = possible["realized_r"]
            lines.insert(0, f"Şimdi kapansa {current:+.4f}R")
            if current > 0 and at_stop < 0:
                lines.append("Kâr zarara dönebilir")
        else:
            lines.append("Güncel kapanış fiyatı doğrulanmadı")
        return "Tahmini net · " + " · ".join(lines) + " (fonlama hariç)"
    except (TypeError, KeyError, ValueError, ArithmeticError, AttributeError, IndexError):
        return ""


def tracked_cost_summary(plan):
    """Show saved estimates only; a tracked signal cannot verify account costs."""
    def number(key):
        try:
            value = float(plan.get(key))
        except (TypeError, ValueError, OverflowError):
            return None
        return value if math.isfinite(value) else None

    net = number("realized_r")
    if net is None:
        return ""
    gross = number("gross_realized_r")
    cost = number("execution_cost_rr")
    if gross is None or cost is None:
        return f"Sinyal neti: {net:+.2f}R · Maliyet dökümü kaydedilmemiş"
    fee, friction = number("fee_rr"), number("spread_slippage_rr")
    lines = [f"Tahmini sinyal neti: {net:+.2f}R · Brüt: {gross:+.2f}R",
             f"Tahmini kesinti: {cost:.3f}R"]
    if fee is not None and friction is not None:
        label = "sabit ücret varsayımı" if plan.get("cost_model") == "legacy_round_trip" else "komisyon"
        lines[-1] += f" ({label} {fee:.3f}R + spread/kayma {friction:.3f}R)"
    return "\n".join(lines) + "\nGate komisyonu ve fonlama bu sinyal kaydında doğrulanmadı."


def save(conn, symbol, row, result):
    chat, revision, state, raw = row
    new_state, plan = result
    updated = conn.execute("UPDATE chat_plans SET state=?,payload=? WHERE chat=? AND symbol=? AND revision=? AND state=? AND payload=?",
                           (new_state, json.dumps(plan), chat, symbol, revision, state, raw))
    if not updated.rowcount:
        return
    old = json.loads(raw)
    def record(kind, message):
        event(conn, chat, symbol, revision, kind, message, plan)
    confirmed = entry_confirmed(plan)
    was_confirmed = entry_confirmed(old)
    if confirmed and not was_confirmed:
        record("ENTRY", "Sinyal takibi: giriş seviyesi görüldü.")
    new_targets = sorted(set(plan.get("tps_hit", [])) - set(old.get("tps_hit", [])))
    closure = "\nSinyal kapandı\n" + tracked_cost_summary(plan) if new_state == "CLOSED" else ""
    for level in new_targets:
        closing_target = plan["status"] != "SL" and level == new_targets[-1]
        record(f"TP{level}", f"Sinyal takibi: TP{displayed_target_number(plan, level)} alındı." + (closure if closing_target else ""))
    if plan["status"] == "SL":
        record("STOP", "Sinyal takibi: stop görüldü." + closure)
    if new_state == "INVALIDATED" and plan.get("status") == "ENTRY_REJECTED":
        if plan.get("exit_reason") == "KILLZONE_5M_STRUCTURE_BREAK_LOST":
            closed_at = datetime.fromtimestamp(plan["resolved_at"] / 1000, ZoneInfo("Europe/Istanbul"))
            level = format_price(plan["killzone"]["break_price"], grouping=False)
            close = format_price(plan["invalidating_close"], grouping=False)
            record("ENTRY_REJECTED", f"LIMIT iptal edildi · {plan['direction']}\n"
                   f"5M kapanış {close} · Kırılım seviyesi {level} · {closed_at:%d.%m %H:%M} TSİ\n"
                   "Giriş gerçekleşmedi.")
        else:
            record("ENTRY_REJECTED", "MARKET giriş reddedildi: fiyat sapması, stop riski veya net TP1 eşiği.")
    if new_state == "CLOSED":
        watch_closed_targets(conn, chat, symbol, revision, plan)
        if plan["status"] != "SL" and not new_targets:
            record("CLOSED", closure.strip())
    was_verifying_open_position = state == "AMBIGUOUS" and was_confirmed
    if confirmed and new_state == "AMBIGUOUS" and not was_verifying_open_position:
        record(f"VERIFY_{plan['blocked_at']}", "DOĞRULAMA BEKLİYOR — " + plan["ambiguity_reason"])
    if was_verifying_open_position and new_state == "ACTIVE":
        record(f"VERIFIED_{old.get('blocked_at', next_bar(old))}", "Geçmiş doğrulandı, sinyal takibi sürüyor.")
