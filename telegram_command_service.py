"""On-demand Telegram command interface for the headless Atlas service.

The configured chat receives Atlas commands and durable virtual-position events.
The opt-in Gate account command is routed to a separate private owner chat only.

Slash command support:
- /btc, /eth, /sol — quick symbol analysis
- /analiz BTC — analyze specific symbol
- /20tara, /30tara, /50tara, /100tara — scan N markets
- /tumtara — scan all supported USDT perpetual markets
- /eniyi5 — get best 5 from existing pool (no new scan)
- /mevcut, /setuplar, /takip, /likidite BTC — setup tracking
- /performans, /istatistik, /ogrenme — performance & learning
- /durum, /sistem, /yardim — system status & help

Commands are case-insensitive. Bot username suffix (e.g., /btc@BotName) is supported.
Legacy plain-text commands (e.g., "btc", "en iyi 5 işlem") are preserved for backward compatibility.
"""

from __future__ import annotations

import heapq
import logging
import math
import os
import queue
import re
import threading
import time
from datetime import datetime
from types import SimpleNamespace
from typing import Optional
from zoneinfo import ZoneInfo

from strategy_catalog import TRADE_STRATEGY_LABELS, SPECIALIST_LABELS, SMC_ADVISORY_MODELS
from telegram_prices import (
    confirmed_target_levels, displayed_overlap, displayed_targets, displayed_target_number,
    format_price as _format_price, format_plan_levels, target_display_order, tracked_levels,
)

import requests

from opportunity_pool import get_opportunity_pool
from pusula.pool_context import pool_line
from pusula.seyir_v2 import summary as shadow_summary, exposure, tracking_line
from config import Config
from telegram_commands import (
    TELEGRAM_COMMANDS,
    TelegramCommand,
    format_help_text,
    get_botfather_commands,
    get_command_by_name,
)

TELEGRAM_API = "https://api.telegram.org"
MAX_MESSAGE_LENGTH = 3900
MAX_COMMAND_AGE_SECONDS = 900
MAX_QUEUED_COMMANDS = 8
_MISSING_CLOSE_OWNER = object()
GATE_ACCOUNT_COMMAND = '/gercekislemler'

LOGGER = logging.getLogger("atlas.telegram.commands")


def normalize_command(value: str) -> str:
    """Normalize plain text and /commands addressed to this bot.

    Strips leading '/', removes @botusername suffix, trims whitespace.
    """
    command = " ".join(str(value or "").strip().split())
    if command.startswith("/"):
        command = re.sub(r"@[A-Za-z0-9_]+(?=\s|$)", "", command[1:], count=1)
    return command.strip()


def split_message(value: str, limit: int = MAX_MESSAGE_LENGTH) -> list[str]:
    text = str(value or "")
    if not text:
        return [""]
    chunks = []
    while len(text) > limit:
        split_at = text.rfind("\n\n", 0, limit + 1)
        if split_at <= 0:
            split_at = text.rfind("\n", 0, limit)
            if split_at < limit // 2:
                split_at = limit
        chunks.append(text[:split_at])
        text = text[split_at:].lstrip("\n")
    if text:
        chunks.append(text)
    return chunks


def _motor_wait_lines(item):
    unsupported = item.get("no_motor_support", 0)
    conflict = item.get("motor_conflict", 0)
    if not (unsupported or conflict):
        return []
    return [f"Filtre sonrası bekleyenler · Destek yok: {unsupported} | Motor çatışması: {conflict}"]


def _confirmed_targets(plan):
    return [f"TP{level}" for level in sorted(displayed_target_number(plan, i)
                                             for i in confirmed_target_levels(plan))]


def _post_exit_note(plan):
    if "post_exit_hits" not in plan:
        return None
    levels = ", ".join(f"TP{i}" for i in sorted(displayed_target_number(plan, i)
                                                for i in plan["post_exit_hits"]))
    note = levels or "henüz doğrulanmış ek hedef yok"
    if plan.get("post_exit_incomplete"):
        note += " (veri kısmi)"
    return f"Kapanıştan sonra fiyat: {note}"


def _trade_progress(plan):
    targets = _confirmed_targets(plan)
    parts = [", ".join(targets) + " alındı"] if targets else []
    if plan.get("status") == "SL":
        parts.append("Stop")
    elif plan.get("status") == "MANUAL_CLOSE":
        parts.append("Elle kapatıldı")
    return " · ".join(parts)


def _format_islemler_levels(plan, state):
    costs = (plan.get("payload") or {}).get("execution_costs") or {}
    entry_type = costs.get("entry_type")
    entry_label = {"LIMIT": "Limit giriş", "MARKET": "Piyasa girişi"}.get(entry_type, "Giriş")
    original_stop = plan.get("stop_loss")
    current_stop = plan.get("trailing_stop")
    if current_stop is None:
        current_stop = original_stop
    stop_label = "Güncel stop" if current_stop != original_stop else "Stop"
    lines = [f"{entry_label}: {_format_price(plan.get('entry'))} · {stop_label}: {_format_price(current_stop)}"]
    if current_stop != original_stop:
        lines.append(f"İlk stop: {_format_price(original_stop)}")
    hits = set(confirmed_target_levels(plan))
    targets = []
    for label, level, value in displayed_targets(plan):
        if value is not None:
            mark = ""
            if state != "WAITING":
                mark = "✓ " if level in hits else "○ "
            targets.append(f"{mark}TP{label}: {_format_price(value)}")
    if state == "WAITING":
        if targets:
            lines.append(" · ".join(targets))
    else:
        lines.extend(targets)
    return lines


def _format_rr(value):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return "Hesaplanmadı"
    if not math.isfinite(number):
        return "Hesaplanmadı"
    return f"{number:+.2f}R"


def _format_strategy_name(value):
    """Translate internal strategy IDs into readable Telegram labels."""
    raw = str(value or "Belirtilmedi").strip()
    key = raw.lower().replace("-", "_").replace(" ", "_")
    labels = {
        "liquidation_cascade": "LIQUIDATION CASCADE",
        "mean_reversion": "MEAN REVERSION",
        "orderflow_momentum": "ORDERFLOW MOMENTUM",
        "relative_strength": "RELATIVE STRENGTH",
        "smc": "SMC",
        "trend_pullback": "TREND PULLBACK",
        "volatility_breakout": "VOLATILITY BREAKOUT",
    }
    return labels.get(key, raw.upper() if "_" in raw else raw)


def _format_ranking_source(value):
    """Hide internal ranking identifiers from Telegram users."""
    labels = {
        "gateio_24h_quote_volume": "24 saatlik USDT işlem hacmi",
        "alphabetical_fallback": "Alfabetik yedek sıralama",
    }
    raw = str(value or "").strip()
    return labels.get(raw, raw or "Bilinmiyor")


def _outcome_strategy(item):
    payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
    strategy = (
        payload.get("strategy")
        or payload.get("strategy_id")
        or payload.get("setup_type")
    )
    if not strategy:
        analysis = payload.get("analysis")
        if isinstance(analysis, dict):
            strategy = analysis.get("strategy") or analysis.get("strategy_id") or analysis.get("setup_type")
    if not strategy:
        selected = payload.get("selected_strategy")
        if isinstance(selected, dict):
            strategy = selected.get("strategy") or selected.get("strategy_id")
    if not strategy:
        lab = payload.get("strategy_lab")
        selected = lab.get("selected") if isinstance(lab, dict) else None
        if isinstance(selected, dict):
            strategy = selected.get("strategy") or selected.get("strategy_id")
    return _format_strategy_name(strategy)


def _outcome_progress(item):
    hit_levels = sorted({
        int(level) for level in (item.get("tps_hit") or [])
        if str(level).isdigit() and int(level) in (1, 2, 3, 4)
    })
    labels = sorted(displayed_target_number(item, level) for level in hit_levels)
    remaining = [label for label, saved, price in displayed_targets(item)
                 if price is not None and saved not in hit_levels]
    if not labels:
        return "Hedef bekleniyor", hit_levels
    progress = "/".join(f"TP{label}" for label in labels) + " ALINDI"
    if remaining:
        progress += "  |  " + "/".join(f"TP{label}" for label in remaining) + " TAKİPTE"
    return progress, hit_levels


def _same_tracked_setup(candidate, outcome):
    """Match a pool setup to its journal outcome by full trade geometry."""
    if (
        str(candidate.symbol).replace(":USDT", "") != str(outcome.get("symbol") or "").replace(":USDT", "")
        or str(candidate.direction).upper() != str(outcome.get("direction") or "").upper()
    ):
        return False
    pairs = (
        (candidate.entry_price, outcome.get("entry")),
        (candidate.stop_loss, outcome.get("stop_loss")),
        (candidate.tp1, outcome.get("tp1")),
        (candidate.tp2, outcome.get("tp2")),
        (candidate.tp3, outcome.get("tp3")),
    )
    if getattr(candidate, "tp4", None) is not None or outcome.get("tp4") is not None:
        pairs += ((getattr(candidate, "tp4", None), outcome.get("tp4")),)
    try:
        return all(
            left is not None and right is not None
            and math.isclose(float(left), float(right), rel_tol=1e-9, abs_tol=1e-10)
            for left, right in pairs
        )
    except (TypeError, ValueError, OverflowError):
        return False


def _format_outcome_item(item, state):
    status = str(item.get("status") or "PENDING").upper()
    symbol = str(item.get("symbol") or "?").replace(":USDT", "")
    direction = str(item.get("direction") or "?").upper()
    progress, hit_levels = _outcome_progress(item)
    shown_status = (f"TP{displayed_target_number(item, int(status[-1]))}"
                    if status in {"TP1", "TP2", "TP3", "TP4"} else status)
    lines = [
        f"{symbol} | {direction}",
        f"Strateji: {_outcome_strategy(item)}",
        f"Durum: {state or shown_status}",
    ]
    if item.get("entry_type"):
        lines.append(f"Emir: {str(item.get('entry_type')).upper()}")
    if item.get("entry") is not None:
        lines.append(f"Giriş: {_format_price(item.get('entry'))}")
    if item.get("stop_loss") is not None:
        lines.append(f"Stop Loss: {_format_price(item.get('stop_loss'))}")
    for label, _, value in displayed_targets(item):
        if value is not None:
            lines.append(f"TP{label}: {_format_price(value)}")
    rr = item.get("rr")
    if rr is None:
        try:
            entry = float(item.get("entry"))
            stop = float(item.get("stop_loss"))
            tp1 = float(item.get("tp1"))
            risk = abs(entry - stop)
            if all(math.isfinite(value) and value > 0 for value in (entry, stop, tp1)) and risk > 0:
                rr = abs(tp1 - entry) / risk
        except (TypeError, ValueError, OverflowError):
            rr = None
    lines.append(f"TP{displayed_target_number(item, 1)} RR (brüt): {_format_rr(rr) if rr is not None else 'Hesaplanmadı'}")
    if item.get("net_rr") is not None:
        lines.append(f"Net RR: {_format_rr(item.get('net_rr'))}")
    if status == "PENDING":
        if hit_levels:
            lines.append(f"Hedef ilerlemesi: {progress}")
            lines.append(f"Gerçekleşen kısmi getiri (brüt): {_format_rr(item.get('realized_r') or 0)}")
        elif item.get("entry_tracking_source") == "market_reference":
            lines.append("Giriş: MARKET referansı (borsa fill teyidi değil)")
        elif item.get("entry_reached"):
            lines.append("Giriş seviyesi görüldü (borsa fill teyidi değildir)")
        else:
            lines.append("Giriş bekleniyor")
        if item.get("trailing_stop") is not None:
            lines.append(f"Koruma stopu: {_format_price(item.get('trailing_stop'))}")
    elif status in {"TP1", "TP2", "TP3", "TP4", "SL"}:
        if hit_levels:
            lines.append(f"Hedef ilerlemesi: {progress}")
        if item.get("trailing_stop") is not None:
            lines.append(f"Son koruma stopu: {_format_price(item.get('trailing_stop'))}")
        lines.append(f"Sonuç: {status}")
        lines.append(f"Net sonuç: {_format_rr(item.get('realized_r') or 0)}")
    elif status == "EXPIRED":
        lines.append("Sonuç: Süre doldu")
        lines.append("Giriş seviyesi görüldü" if item.get("entry_reached") else "Giriş seviyesi görülmedi")
    return "\n".join(lines)

def format_daily_signal_report(outcomes, now=None):
    """Render a readable daily setup and outcome report in Europe/Istanbul time."""
    tz = ZoneInfo("Europe/Istanbul")
    current = now.astimezone(tz) if now is not None else datetime.now(tz)
    today = current.date()
    daily = []
    for item in outcomes or []:
        try:
            stamp = int(item.get("opened_at") or 0)
            if stamp < 100_000_000_000:
                stamp *= 1000
            opened = datetime.fromtimestamp(stamp / 1000, tz=tz)
        except (TypeError, ValueError, OSError, OverflowError):
            continue
        status = str(item.get("status") or "PENDING").upper()
        # Keep every still-open signal visible across day boundaries; closed
        # history remains in the daily report only for the current Istanbul day.
        if opened.date() == today or status == "PENDING":
            daily.append(item)

    divider = "━━━━━━━━━━━━━━━━━━━━"
    if not daily:
        return (
            f"{divider}\nATLAS | BUGÜNÜN İŞLEM TAKİBİ\n{today:%d.%m.%Y}\n"
            f"{divider}\n\nBugün henüz kayıtlı setup yok."
        )

    terminal = {"TP1", "TP2", "TP3", "TP4", "SL"}
    tracking, waiting, no_entry, completed, expired_after_entry = [], [], [], [], []
    for item in sorted(daily, key=lambda row: int(row.get("opened_at") or 0), reverse=True):
        status = str(item.get("status") or "PENDING").upper()
        reached = bool(item.get("entry_reached", status in terminal))
        if status in terminal:
            completed.append(item)
        elif status == "EXPIRED":
            (expired_after_entry if reached else no_entry).append(item)
        elif status == "PENDING":
            (tracking if reached else waiting).append(item)

    tp1_tracking = sum(
        str(item.get("status") or "PENDING").upper() == "PENDING"
        and 1 in [int(level) for level in (item.get("tps_hit") or []) if str(level).isdigit()]
        for item in daily
    )
    net = sum(float(item.get("realized_r") or 0.0) for item in completed)
    positive = sum(max(0.0, float(item.get("realized_r") or 0.0)) for item in completed)
    negative = sum(min(0.0, float(item.get("realized_r") or 0.0)) for item in completed)
    reached_count = sum(
        item.get("entry_tracking_source") == "closed_ohlc"
        or (
            "entry_tracking_source" not in item
            and bool(item.get("entry_reached", str(item.get("status") or "").upper() in terminal))
        )
        for item in daily
    )
    market_reference_count = sum(
        item.get("entry_tracking_source") == "market_reference"
        for item in daily
    )

    reordered = any(displayed_target_number(item, 1) != 1 for item in daily)
    progress_label = "Referans hedef alındı, takip sürüyor" if reordered else "TP1 alındı, TP2/TP3 takipte"
    lines = [
        divider,
        "ATLAS | SETUP VE İŞLEM TAKİBİ",
        f"{today:%d.%m.%Y}",
        divider,
        f"Bugünkü setup + önceki günlerden açık: {len(daily)}",
        f"Aktif takip: {len(tracking)}",
        f"Giriş bekliyor: {len(waiting)}",
        f"Sonuçlanan: {len(completed)}",
        f"Giriş olmadı (süresi doldu): {len(no_entry)}",
        f"{progress_label}: {tp1_tracking}",
        f"Giriş seviyesi mumda görüldü: {reached_count}",
        f"MARKET referansı (fill teyitsiz): {market_reference_count}",
    ]
    for heading, items, state in (
        ("AKTİF İŞLEMLER", tracking, "İŞLEM TAKİPTE"),
        ("GİRİŞ BEKLEYENLER", waiting, "GİRİŞ BEKLENİYOR"),
        ("SONUÇLANANLAR", completed, None),
        ("GİRİŞ OLMADAN SÜRESİ DOLANLAR", no_entry, "GİRİŞ OLMADI"),
        ("GİRİŞİ GÖRÜLMÜŞ / SÜRESİ DOLANLAR", expired_after_entry, "SÜRE DOLDU"),
    ):
        if items:
            lines.extend(["", divider, f"{heading} ({len(items)})"])
            for item in items:
                item_state = state
                if state == "İŞLEM TAKİPTE" and item.get("entry_tracking_source") == "market_reference":
                    item_state = "MARKET REFERANSI — FILL TEYİTSİZ"
                lines.extend([_format_outcome_item(item, item_state), ""])

    lines.extend([
        divider,
        "GÜNLÜK NET SONUÇ — YALNIZCA KAPANAN SİNYALLER",
        f"Kazanç: {_format_rr(positive)}",
        f"Kayıp: {_format_rr(negative)}",
        f"Net: {_format_rr(net)}",
        divider,
        ("Kısmi hedef alındığında kalan hedefler takip edilir." if reordered else
         "TP1 kısmi hedef olarak kaydedilir; işlem kapanmaz ve kalan hedefler takip edilir."),
        "Giriş seviyesinin mumda görülmesi, borsada emir/fill gerçekleştiği anlamına gelmez.",
    ])
    return "\n".join(lines)


def _format_telegram_card(card, elapsed_ms=0):
    """Render one complete, actionable trade plan without exposing debug details."""
    symbol = str(card.get("symbol") or "?").replace(":USDT", "")
    direction = str(card.get("direction") or "").upper()
    action = str(card.get("decision_action") or "").upper()
    entry_type = str(card.get("entry_type") or "").upper()
    targets = list(card.get("tp_levels") or [])
    try:
        numbers = [float(card.get("entry")), float(card.get("stop_loss")), *map(float, targets)]
        valid_numbers = len(targets) in {3, 4} and all(math.isfinite(value) and value > 0 for value in numbers)
    except (TypeError, ValueError, OverflowError):
        valid_numbers = False
    from target_ladder import FOUR_WEIGHTS, valid_geometry
    geometry_valid = valid_numbers and valid_geometry(direction, numbers[0], numbers[1], numbers[2:])
    executable = (
        direction in {"LONG", "SHORT"}
        and entry_type in {"MARKET", "LIMIT"}
        and action in {"EXECUTE", "EXECUTE_WITH_CAUTION"}
        and geometry_valid
    )
    if not executable:
        reason = str(card.get("reason") or "Ortak karar mekanizması geçerli işlem planı üretmedi.")
        reason = reason.splitlines()[0][:160]
        return "\n".join([
            f"ATLAS | {symbol}",
            "GEÇERLİ İŞLEM PLANI YOK",
            f"Neden: {reason}",
            "Giriş, SL ve üç TP birlikte doğrulanmadı.",
            "Karar: İŞLEME GİRME",
        ])

    strategy = _format_strategy_name(card.get("strategy") or card.get("strategy_id"))
    rr = card.get("net_rr")
    if rr is None:
        rr = card.get("weighted_net_rr")
    if rr is None:
        rr = card.get("rr")
    order = target_display_order(direction, targets)
    shown = [targets[level - 1] for level in order]
    details = []
    if len(shown) == 4:
        weights = card.get("partial_exit_weights") or FOUR_WEIGHTS
        shares = " / ".join(f"%{weights.get(f'tp{level}', FOUR_WEIGHTS[f'tp{level}']) * 100:.0f}"
                            for level in order)
        break_even_label = order.index(3) + 1
        suffix = "de" if break_even_label in {1, 2} else "te"
        details.append(f"Paylar: {shares} · Stop TP{break_even_label}'{suffix} girişe")
    lines = [
        "━━━━━━━━━━━━━━━━━━━━",
        f"ATLAS | {symbol} — {direction}",
        f"Strateji: {strategy}",
        f"Emir: {entry_type}",
        "━━━━━━━━━━━━━━━━━━━━",
        f"Giriş ({entry_type}): {_format_price(card.get('entry'), grouping=False)}",
        f"SL: {_format_price(card.get('stop_loss'), grouping=False)}",
        *(f"TP{i}: {_format_price(price, grouping=False)}" for i, price in enumerate(shown, 1)),
        *details,
        *([notice] if (notice := displayed_overlap(shown)) else []),
        f"Net RR: {_format_rr(rr) if rr is not None else 'Hesaplanmadı'}",
        "Maliyet: plan tahmini, Gate hesap kaydı değil.",
        "Durum: LIMIT giriş bekleniyor." if entry_type == "LIMIT"
        else "Durum: MARKET planı hazır; borsaya emir gönderilmedi.",
        "━━━━━━━━━━━━━━━━━━━━",
    ]
    if context := card.get("killzone"):
        lines[3:3] = _killzone_card_lines(context, card.get("direction"))
        if card.get("confidence") is not None:
            lines.insert(-2, f"Kalite puanı · {card['confidence']:g}")
    return "\n".join(lines)


def _killzone_card_lines(context, direction=None):
    if not context.get("model"):
        return []
    lines = [
        f"Model · Killzone — {context['model']}",
        f"Seans · {context.get('session', '—')}",
        f"Alınan likidite · {context.get('liquidity', '—')} ({context.get('liquidity_state', '—')})",
        f"Hedef likidite · {context.get('target', '—')}",
        f"Giriş doğrulaması · {context.get('confirmation', '—')}",
    ]
    if context.get("break_price") is not None and direction in {"LONG", "SHORT"}:
        side = "altında" if direction == "LONG" else "üstünde"
        level = _format_price(context["break_price"], grouping=False)
        lines.append(f"Girişten önce 5M mum {level} seviyesinde veya {side} kapanırsa LIMIT iptal edilir.")
    return lines


def _killzone_model_counts(telemetry):
    from config import Config

    if not Config.KILLZONE_ENABLED:
        return []
    from strategies.smc.killzone_models import MODEL_NAMES

    models = telemetry.get("killzone_models") or {}
    lines = ["", "KILLZONE · SMC KARAR DESTEĞİ"]
    for key, name in MODEL_NAMES.items():
        row = models.get(key) or {}
        lines.append(f"{name} · {row.get('opportunities', 0)} fırsat · {row.get('produced', 0)} 5M doğrulandı · "
                     f"{row.get('rejected', 0)} elendi · {row.get('applied', 0)} SMC girişinde kullanıldı")
    return lines


def is_recognized_command(command: str) -> bool:
    """Check if a command is recognized (slash or legacy plain-text).

    Supports:
    - Slash commands: /btc, /btc@BotName, /analiz BTC, /20tara, etc.
    - Legacy plain-text: "btc", "en iyi 5 işlem", "20 tara", "likidite BTC", etc.
    """
    from atlas_tui import (
        _is_report_command,
        _is_symbol_input,
        _parse_liquidity_command,
        _parse_scan_command,
    )

    raw = str(command or "").strip()
    if not raw:
        return False

    normalized = normalize_command(raw).lower()

    # Direct slash command match
    if raw.startswith("/"):
        cmd_name = normalized.partition(" ")[0]
        if get_command_by_name(cmd_name):
            return True
        # Parameterized commands like "/analiz BTC"
        parts = normalized.split(maxsplit=1)
        if len(parts) == 2:
            cmd_def = get_command_by_name(parts[0])
            if cmd_def and cmd_def.takes_parameter:
                return True

    # Legacy plain-text commands (backward compatibility)
    if normalized in {"yardım", "yardim", "help", "?", "mevcut"}:
        return True
    return (
        _is_report_command(normalized)
        or _parse_liquidity_command(normalized) is not False
        or _parse_scan_command(normalized) is not None
        or normalized in {"eniyi5", "en iyi 5", "en iyi 5 işlem", "en iyi 5 islem"}
        or normalized in {"eniyi10", "en iyi 10", "en iyi 10 işlem", "en iyi 10 islem"}
        or normalized in {"tarama durumu", "taramadurum", "tarama durdur", "taramadurdur",
                          "tarama devam", "taramadevam", "yenile", "envanter yenile",
                          "havuz durumu", "havuzdurum"}
        # Bare ticker in group chat is ordinary chat; only analyze explicit slash commands
        or (raw.startswith("/") and _is_symbol_input(normalized))
    )


class TelegramDeliveryError(requests.RequestException):
    def __init__(self, state, retry_after=0):
        super().__init__("Telegram sendMessage failed")
        self.state = state
        self.retry_after = retry_after


class TelegramCommandService:
    """Long-poll Telegram and execute recognized commands against one runtime."""

    def __init__(self, runtime, token: str, chat_id: str, logger=None):
        self.runtime = runtime
        self.token = str(token or "").strip()
        self.chat_id = str(chat_id or "").strip()
        from config import _env_or_rc
        from gate_account_read import private_chat_id
        self._gate_private_chat_id = private_chat_id(self.chat_id)
        owner = _env_or_rc("ATLAS_TELEGRAM_OWNER_ID", "") or self._gate_private_chat_id
        self._tracking_owner_id = owner if re.fullmatch(r"[1-9][0-9]{0,18}", owner) else ""
        self.logger = logger or LOGGER
        self.stop_flag = threading.Event()
        self._thread = None
        self._offset = None
        self._session = requests.Session()
        self._reply_session = requests.Session()
        self._command_queue = queue.Queue(maxsize=MAX_QUEUED_COMMANDS)
        self._notification_session = requests.Session()
        self._queue_overflow = threading.Event()
        self._notification_thread = None
        self._command_thread = None
        self._analysis_lock = threading.Lock()
        self._analysis_threads = {}
        self._reply_lock = threading.Lock()
        self._delivery = threading.local()
        self._bot_username = None
        self._bot_info_cache = None
        self._bot_info_cache_time = 0

    @property
    def enabled(self) -> bool:
        return bool(self.token and self.chat_id)

    @property
    def polling_active(self) -> bool:
        """Return whether the dedicated Telegram long-polling thread is alive."""
        return bool(
            self.enabled
            and not self.stop_flag.is_set()
            and self._thread is not None
            and self._thread.is_alive()
        )

    def start(self) -> bool:
        if not self.enabled:
            self.logger.info("Telegram command interface disabled: token or group chat ID missing")
            return False
        if self._thread and self._thread.is_alive():
            return True
        self.stop_flag.clear()
        # Resolve bot identity before starting long polling; requests.Session is
        # then owned by the polling thread instead of being used concurrently.
        self._fetch_bot_info()
        self._command_thread = threading.Thread(
            target=self._command_worker_loop,
            name="atlas-telegram-command-worker",
            daemon=True,
        )
        self._command_thread.start()
        self._notification_thread = threading.Thread(target=self._notification_loop,
                                                     name="atlas-telegram-notifications", daemon=True)
        self._notification_thread.start()
        self._thread = threading.Thread(
            target=self._poll_loop,
            name="atlas-telegram-commands",
            daemon=True,
        )
        self._thread.start()
        return True

    def stop(self, timeout: float = 25.0) -> bool:
        """Stop polling, command execution and active analyses within one deadline."""
        deadline = time.monotonic() + max(0.0, float(timeout))

        def remaining():
            return max(0.0, deadline - time.monotonic())

        self.stop_flag.set()
        for thread in (self._thread, self._command_thread, self._notification_thread):
            if thread is not None and thread.is_alive():
                thread.join(timeout=remaining())

        with self._analysis_lock:
            analysis_threads = list(self._analysis_threads.values())
        for thread in analysis_threads:
            if thread.is_alive():
                thread.join(timeout=remaining())

        polling_alive = bool(self._thread and self._thread.is_alive())
        command_alive = bool(self._command_thread and self._command_thread.is_alive())
        analysis_alive = [thread.name for thread in analysis_threads if thread.is_alive()]

        # A Session must not be closed while another thread is using it.
        if not polling_alive:
            self._session.close()
        else:
            self.logger.warning("Telegram polling thread still active at shutdown")

        notifications_alive = bool(self._notification_thread and self._notification_thread.is_alive())
        if not notifications_alive:
            self._notification_session.close()
        if not analysis_alive and not command_alive and not polling_alive and not notifications_alive:
            self._reply_session.close()
        else:
            if analysis_alive:
                self.logger.warning(
                    "Telegram analyses still finishing at shutdown: %s", analysis_alive
                )
            if command_alive:
                self.logger.warning("Keeping Telegram reply session open while command worker exits")
        return not polling_alive and not command_alive and not analysis_alive and not notifications_alive

    def _fetch_bot_info(self) -> None:
        """Fetch bot username for @BotName command parsing."""
        try:
            result = self._api("getMe", {})
            self._bot_username = result.get("username", "").lower()
            self._bot_info_cache = result
            self._bot_info_cache_time = time.time()
            self.logger.info("Telegram bot info: @%s", self._bot_username)
            try:
                self._api("setMyCommands", {"commands": get_botfather_commands()})
                self.logger.info("Telegram command menu synchronized | commands=%s", len(get_botfather_commands()))
            except Exception:
                self.logger.exception("Telegram command menu synchronization failed")
        except Exception:
            self.logger.exception("Failed to fetch bot info")

    def _api(self, method: str, payload: dict, timeout=25, session=None):
        """Make Telegram API call with diagnostics logging."""
        start = time.perf_counter()
        self.logger.debug("Telegram API call: %s", method)
        try:
            http_session = session or self._session
            response = http_session.post(
                f"{TELEGRAM_API}/bot{self.token}/{method}",
                json=payload,
                timeout=(5, timeout),
            )
            elapsed = time.perf_counter() - start
            if method == "sendMessage":
                try:
                    body = response.json()
                except ValueError:
                    body = None
                rejected = isinstance(body, dict) and body.get("ok") is False
                code = body.get("error_code", response.status_code) if rejected else response.status_code
                if code == 429:
                    params = body.get("parameters") if isinstance(body, dict) else None
                    try:
                        delay = int((params or {}).get("retry_after", 0))
                    except (AttributeError, ValueError, TypeError):
                        delay = 0
                    raise TelegramDeliveryError("retry", max(1, delay))
                if rejected:
                    raise TelegramDeliveryError("retry" if isinstance(code,int) and code >= 500 else "failed")
            response.raise_for_status()
            result = response.json()
            if not result.get("ok"):
                raise RuntimeError(f"Telegram {method} was rejected")
            self.logger.debug("Telegram API success: %s (%.3fs)", method, elapsed)
            if method == "sendMessage":
                self.logger.info("Telegram reply sent | characters=%s", len(str(payload.get("text") or "")))
            return result.get("result")
        except TelegramDeliveryError:
            raise
        except requests.RequestException as exc:
            elapsed = time.perf_counter() - start
            status = getattr(exc.response, "status_code", None)
            self.logger.error("Telegram %s failed | type=%s status=%s (%.3fs)",
                              method, type(exc).__name__, status, elapsed)
            if method == "sendMessage":
                if isinstance(exc, requests.ConnectTimeout):
                    raise TelegramDeliveryError("retry") from None
                if status and 400 <= status < 500:
                    raise TelegramDeliveryError("failed") from None
                raise TelegramDeliveryError("uncertain") from None
            # requests exceptions can contain the entire bot-token URL.
            raise requests.RequestException(f"Telegram {method} failed (HTTP {status})") from None

    def _poll_loop(self) -> None:
        self.logger.info("Telegram command polling started for configured group")
        # Age and chat checks apply to the first batch too, including fresh commands sent during restart.
        while not self.stop_flag.is_set():
            try:
                payload = {
                    "timeout": 15,
                    "allowed_updates": ["message", "edited_message"],
                }
                if self._offset is not None:
                    payload["offset"] = self._offset
                updates = self._api("getUpdates", payload, timeout=20) or []
                for update in updates:
                    self._offset = int(update.get("update_id", 0)) + 1
                    if self.stop_flag.is_set():
                        break
                    self._handle_update(update)
            except requests.RequestException as exc:
                self.logger.warning("Telegram polling network error: %s", type(exc).__name__)
                self.stop_flag.wait(3)
            except Exception:
                self.logger.exception("Telegram polling error")
                self.stop_flag.wait(3)
        self.logger.info("Telegram command polling stopped")

    def _notification_loop(self):
        while not self.stop_flag.is_set():
            try:
                self._deliver_notifications()
            except Exception as exc:
                self.logger.warning("Notification delivery deferred | type=%s", type(exc).__name__)
            self.stop_flag.wait(3)

    def _deliver_notifications(self):
        tracking = get_opportunity_pool().tracking
        for _ in range(5):
            if self.stop_flag.is_set():
                return
            claim = tracking.claim_notification(self.chat_id)
            if not claim:
                return
            event_id, message, attempt = claim
            try:
                receipt = self._api("sendMessage", {"chat_id": self.chat_id, "text": message},
                                    timeout=10, session=self._notification_session)
                if (not isinstance(receipt, dict) or type(receipt.get("message_id")) is not int
                        or receipt["message_id"] <= 0
                        or str((receipt.get("chat") or {}).get("id")) != self.chat_id):
                    raise TelegramDeliveryError("uncertain")
            except TelegramDeliveryError as exc:
                state = exc.state
                self.logger.warning("Telegram notification delivery | event=%d attempt=%d state=%s", event_id, attempt, state)
                delay = max(exc.retry_after, min(600, 2 ** min(attempt, 10))) if state == "retry" else 0
                tracking.finish_notification(
                    self.chat_id, event_id, attempt, state, retry_after=delay,
                    rate_limit_seconds=exc.retry_after if state == "retry" else 0,
                )
                return
            except Exception:
                tracking.finish_notification(self.chat_id,event_id,attempt,"uncertain")
                return
            tracking.finish_notification(self.chat_id,event_id,attempt,"sent",message_id=receipt["message_id"])

    def _handle_update(self, update: dict) -> None:
        """Process a single Telegram update with full diagnostics."""
        message = update.get("message") or update.get("edited_message") or {}
        chat = message.get("chat") or {}
        sender = message.get("from") or {}

        chat_id = str(chat.get("id", ""))
        sender_id = sender.get("id")
        is_bot = sender.get("is_bot", False)

        # INFO-level diagnostics are intentional: the production service runs
        # at INFO, so DEBUG-only update logs made delivery failures invisible.
        self.logger.info(
            "Telegram update received | chat_id=%s sender_id=%s is_bot=%s has_text=%s",
            chat_id, sender_id, is_bot, bool(message.get("text"))
        )

        raw_command = str(message.get("text") or "").strip()
        head, _, suffix = raw_command.partition("@")
        gate_command = head.lower() == GATE_ACCOUNT_COMMAND and (
            not suffix or bool(self._bot_username and suffix.lower() == self._bot_username)
        )
        if gate_command and (not update.get("message") or chat.get("type") != "private"
                             or not self._gate_private_chat_id or chat_id != self._gate_private_chat_id
                             or str(sender_id) != chat_id):
            return
        # Only the account command can enter from the dedicated private chat.
        if chat_id != self.chat_id and not gate_command:
            self.logger.warning(
                "Telegram message ignored: configured group chat ID does not match "
                "(configured=%s received=%s)",
                self.chat_id, chat_id,
            )
            return
        if is_bot:
            self.logger.debug("Ignoring message from bot")
            return

        # Stale command protection
        try:
            message_ts = int(message.get("date") or 0)
        except (TypeError, ValueError, OverflowError):
            message_ts = 0
        now_ts = int(datetime.now().timestamp())
        if not message_ts or now_ts - message_ts > MAX_COMMAND_AGE_SECONDS or message_ts - now_ts > 30:
            self.logger.info("Ignoring stale Telegram update (age=%ss)", now_ts - message_ts)
            return

        if gate_command:
            try:
                self._command_queue.put_nowait((raw_command, "gercekislemler", chat_id))
            except queue.Full:
                self.logger.warning("Private Gate account command queue full")
            return

        if not raw_command:
            return

        head = raw_command.split()[0]
        if head.startswith("/") and "@" in head and self._bot_username:
            if head.partition("@")[2].lower() != self._bot_username:
                return
        command = normalize_command(raw_command)
        if not command or not is_recognized_command(raw_command):
            self.logger.debug("Telegram text ignored: unrecognized command")
            return

        is_manual_close = raw_command.startswith("/") and command.split()[0].lower() == "kapat"
        if is_manual_close:
            owner = chat_id if chat.get("type") == "private" else self._tracking_owner_id
            if not update.get("message") or not sender_id:
                return
            if not owner:
                # Keep network I/O out of the polling thread. Never enqueue
                # an executable command without a configured owner.
                try:
                    self._command_queue.put_nowait(_MISSING_CLOSE_OWNER)
                except queue.Full:
                    self._queue_overflow.set()
                return
            if str(sender_id) != owner:
                return
        self.logger.info("Telegram command queued: %s (chat_id=%s)", command[:80], chat_id)
        try:
            queued = (raw_command, command, None, message_ts + 30) if is_manual_close else (raw_command, command)
            self._command_queue.put_nowait(queued)
            # Keep the group clean: send only the final command result.
        except queue.Full:
            self.logger.warning("Telegram command queue full; rejecting command: %s", command[:80])
            self._queue_overflow.set()

    def _send_command_reply(self, message: str, *, private_recipient=None) -> bool:
        if private_recipient is not None and (
            not self._gate_private_chat_id or private_recipient != self._gate_private_chat_id
        ):
            return False
        # requests.Session is not thread-safe. Background analyses may finish
        # concurrently, so serialize access to the dedicated reply session.
        with self._reply_lock:
            for part in split_message(message):
                for attempt in range(2):
                    try:
                        payload = {"chat_id": private_recipient or self.chat_id, "text": part,
                                   "disable_web_page_preview": True}
                        if private_recipient is not None:
                            payload["protect_content"] = True
                        self._api("sendMessage", payload, timeout=10, session=self._reply_session)
                        break
                    except TelegramDeliveryError as exc:
                        self.logger.warning("Telegram command delivery | state=%s retry_after=%s", exc.state, exc.retry_after)
                        if (attempt or exc.state != "retry" or exc.retry_after > 2
                                or self.stop_flag.wait(max(0.25, exc.retry_after))):
                            return False
                    except Exception:
                        self.logger.exception("Telegram command reply could not be sent")
                        return False
        return True

    def _command_and_reply(self, command):
        self._delivery.actions = []
        try:
            message = self.execute_command(command)
            if self._send_command_reply(message):
                for callback in self._delivery.actions:
                    callback()
        except Exception as exc:
            self.logger.warning("Telegram delivery or subscription failed | type=%s",type(exc).__name__)
        finally:
            del self._delivery.actions

    def _analysis_symbol_for_command(self, raw_command: str):
        """Identify commands that can wait on external market data."""
        normalized = normalize_command(raw_command)
        if not str(raw_command or "").strip().startswith("/"):
            from atlas_tui import _parse_liquidity_command
            symbol = _parse_liquidity_command(normalized)
            return (symbol or self.runtime.current_symbol()) if symbol is not False else None
        parts = normalized.split(maxsplit=1)
        if not parts:
            return None
        command = get_command_by_name(parts[0].lower())
        if command is None and len(parts) == 1:
            from atlas_tui import _is_symbol_input
            return parts[0].upper() if _is_symbol_input(parts[0]) else None
        if command and command.handler in {"handle_best_five", "handle_best_ten"}:
            return "FIRSAT KONTROLÜ"
        if command and command.handler == "handle_prova":
            return "PROVA"
        if command and command.handler == "handle_seyir":
            return "SEYİR"
        if command and command.handler == "handle_killzone" and len(parts) == 1:
            return None
        if not command or command.handler not in {"handle_analyze_symbol", "handle_liquidity", "handle_setup_symbol", "handle_killzone"}:
            return None
        symbol = parts[1] if command.takes_parameter and len(parts) > 1 else parts[0]
        return str(symbol or "").strip().upper() or None

    def _run_background_analysis(self, raw_command: str, command_label: str, symbol: str):
        try:
            self.logger.info(
                "Telegram background analysis started: %s | symbol=%s",
                command_label[:80], symbol,
            )
            self._command_and_reply(raw_command)
            self.logger.info(
                "Telegram background analysis completed: %s | symbol=%s",
                command_label[:80], symbol,
            )
        finally:
            with self._analysis_lock:
                self._analysis_threads.pop(symbol, None)

    def _dispatch_background_analysis(self, raw_command: str, command_label: str) -> bool:
        """Keep market requests outside the serial command worker."""
        symbol = self._analysis_symbol_for_command(raw_command)
        if not symbol:
            return False
        with self._analysis_lock:
            if symbol in self._analysis_threads:
                message = f"ATLAS | {symbol} analizi zaten çalışıyor."
            elif self._analysis_threads:
                message = "Bir piyasa kontrolü sürüyor. Tamamlandığında tekrar deneyebilirsiniz."
            else:
                thread = threading.Thread(
                    target=self._run_background_analysis, args=(raw_command, command_label, symbol),
                    name=f"atlas-telegram-analysis-{symbol.lower()}", daemon=True,
                )
                self._analysis_threads[symbol] = thread
                try:
                    thread.start()
                except RuntimeError:
                    self._analysis_threads.pop(symbol, None)
                    raise
                return True
        self._send_command_reply(message)
        return True

    def _command_worker_loop(self) -> None:
        while not self.stop_flag.is_set():
            try:
                queued = self._command_queue.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                if queued is _MISSING_CLOSE_OWNER:
                    self._send_command_reply(
                        "Takip kapatılmadı. Grup için ATLAS_TELEGRAM_OWNER_ID ayarına "
                        "sayısal Telegram kullanıcı kimliğini girip Atlas’ı yeniden başlatın."
                    )
                    continue
                if len(queued) == 3:
                    _, _, private_recipient = queued
                    if private_recipient and private_recipient == self._gate_private_chat_id:
                        from gate_account_read import render_account
                        self._send_command_reply(render_account(), private_recipient=private_recipient)
                    continue
                if len(queued) == 4:
                    raw_command, _, _, deadline = queued
                    if time.time() <= deadline:
                        self._command_and_reply(raw_command)
                    else:
                        self._send_command_reply("Kapatma komutunun süresi geçti. Takip bu komutla kapatılmadı.")
                    continue
                raw_command, command_label = queued
                self.logger.info("Telegram command execution started: %s", command_label[:80])
                if self._dispatch_background_analysis(raw_command, command_label):
                    self.logger.info(
                        "Telegram analysis delegated to background worker: %s",
                        command_label[:80],
                    )
                    continue
                self._command_and_reply(raw_command)
                self.logger.info("Telegram command execution completed: %s", command_label[:80])
            except Exception as exc:
                self.logger.warning("Telegram command worker recovered | type=%s", type(exc).__name__)
            finally:
                self._command_queue.task_done()
                if self._queue_overflow.is_set() and not self.stop_flag.is_set():
                    self._queue_overflow.clear()
                    self._send_command_reply("Komut kuyruğu doldu. Yanıtsız kalan komutunuzu tekrar gönderebilirsiniz.")

    def execute_command(self, command: str) -> str:
        try:
            return self._execute_command(command)
        except Exception as exc:
            self.logger.warning("Telegram command unavailable | type=%s", type(exc).__name__)
            return "Komut tamamlanamadı. Biraz sonra tekrar deneyin."

    def _execute_command(self, command: str) -> str:
        """Execute a recognized command and return formatted response."""
        from atlas_tui import (
            AtlasTUIApp,
            _is_report_command,
            _is_symbol_input,
            _parse_liquidity_command,
            _parse_scan_command,
            _best_symbols,
        )
        from utils.signal_card import build_selected_strategy_card, build_signal_card

        raw = str(command or "").strip()
        normalized = normalize_command(raw)
        lowered = normalized.lower()

        # Handle slash commands with parameters (e.g., "/analiz BTC")
        if raw.startswith("/"):
            parts = normalized.split(maxsplit=1)
            if not parts:
                return self.handle_help()
            cmd_name = parts[0].lower()
            param = parts[1] if len(parts) > 1 else None
            cmd_def = get_command_by_name(cmd_name)
            if cmd_def:
                handler_name = cmd_def.handler
                handler = getattr(self, handler_name, None)
                if handler:
                    if cmd_def.takes_parameter:
                        if param:
                            return handler(param)
                        if cmd_def.optional_parameter:
                            return handler()
                        return f"KULLANIM: /{cmd_def.name} <{cmd_def.parameter_name}>"
                    else:
                        if param:
                            return f"KULLANIM: /{cmd_def.name}"
                        # For commands like /btc, /eth, /sol that share handle_analyze_symbol
                        # but don't take a parameter in the command, extract symbol from command name
                        if handler_name == "handle_analyze_symbol":
                            # The command name itself is the symbol (btc, eth, sol)
                            return handler(cmd_name.upper())
                        # Scan commands need the requested limit (e.g. /200tara)
                        if handler_name == "handle_scan":
                            return handler(cmd_name)
                        return handler()
                else:
                    self.logger.error("Handler not found: %s", handler_name)
                    return f"Komut işleyici eksik: {handler_name}"

        # Legacy plain-text commands (backward compatibility)
        if lowered in {"yardım", "yardim", "help", "?"}:
            return self.handle_help()

        if lowered in {"mevcut", "setuplar", "takip", "islemler"}:
            return self.handle_islemler()

        # Best-N legacy text ("en iyi 5", "en iyi 10"): strictly read-only
        # pool reads, never a new scan and never the old scan path.
        if lowered in {"en iyi 5", "eniyi5", "en iyi 5 işlem", "en iyi 5 islem"}:
            return self.handle_best_five()
        if lowered in {"en iyi 10", "eniyi10", "en iyi 10 işlem", "en iyi 10 islem"}:
            return self.handle_best_ten()
        # Scan lifecycle legacy text
        if lowered in {"tarama durumu", "taramadurum"}:
            return self.handle_scan_status()
        if lowered in {"tarama durdur", "taramadurdur"}:
            return self.handle_scan_stop()
        if lowered in {"tarama devam", "taramadevam"}:
            return self.handle_scan_resume()
        if lowered in {"yenile", "envanter yenile"}:
            return self.handle_refresh()
        if lowered in {"havuz durumu", "havuzdurum"}:
            return self.handle_pool_status()

        # Reuse TUI formatting and scan logic
        adapter = SimpleNamespace(
            runtime=self.runtime,
            _show=lambda _message: None,
            call_from_thread=lambda callback, *args, **kwargs: callback(*args, **kwargs),
        )

        plain_scan = re.fullmatch(r"([+-]?[0-9]+)\s+tara", lowered)
        if plain_scan:
            return self.handle_scan(plain_scan[1])
        scan_request = _parse_scan_command(lowered)
        liquidity_symbol = _parse_liquidity_command(normalized)

        if _is_report_command(normalized):
            return AtlasTUIApp._format_performance(adapter, normalized)

        if liquidity_symbol is not False:
            symbol = liquidity_symbol or self.runtime.current_symbol()
            if not symbol:
                return "KULLANIM: likidite BTC"
            outcome = self.runtime.analyze_symbol(symbol, force_refresh=True, track_signal=False)
            return (
                AtlasTUIApp._format_liquidity(adapter, outcome)
                if outcome.get("ok")
                else (
                    f"ATLAS | {symbol.upper()}\n"
                    "Likidite analizi tamamlanamadı. Sembolü ve piyasa verisini kontrol et."
                )
            )

        if scan_request is not None:
            # All legacy scan text also goes through the real scan queue.
            return self._queue_scan_report(scan_request[0])

        # Single symbol analysis (legacy plain-text like "BTC")
        if _is_symbol_input(normalized) and not raw.startswith("/"):
            # Bare symbol without slash is treated as chat in groups
            return "Slash komut kullanın: /btc, /eth, /analiz BTC"

        if raw.startswith("/") and _is_symbol_input(normalized):
            return self.handle_analyze_symbol(normalized)
        return "Komut tanınmadı. /yardim"

    # --- Command Handlers ---

    def handle_start(self) -> str:
        """Handle Telegram's conventional /start command."""
        return (
            "ATLAS | KOMUT MERKEZİ\n\n"
            "Fırsatlar: /havuz · /eniyi10\n"
            "Takip: /islemler · /gecmis\n"
            "Sembol analizi: /analiz BTC\n"
            "Tarama ve filtre: /taramadurum · /istatistik\n\n"
            "Tüm komutlar: /yardim"
        )

    def handle_help(self) -> str:
        return format_help_text()

    def handle_seyir(self, symbol=None) -> str:
        from pusula.gate_seyir import observe
        if str(symbol).lower() == "havuz":
            from pusula.pool_context import observe_pool
            return observe_pool(get_opportunity_pool(), tuple(self.runtime.symbols), self._pool_performance())
        return observe(tuple(self.runtime.symbols), symbol)

    def handle_analyze_symbol(self, symbol: str) -> str:
        """Handle /btc, /eth, /sol, /analiz BTC"""
        from atlas_tui import _is_symbol_input
        from utils.signal_card import build_selected_strategy_card, build_signal_card

        if not _is_symbol_input(symbol):
            return f"Geçersiz sembol: {symbol}\nÖrnek: /btc, /analiz ETH"

        from opportunity_pool import get_opportunity_pool

        pool = get_opportunity_pool()
        normalized_symbol = self.runtime.normalize_symbol(symbol)
        outcome = self.runtime.analyze_symbol(
            symbol, force_refresh=True, track_signal=True
        )
        if not outcome.get("ok"):
            reason = str(outcome.get("error") or "")
            candle_issues = outcome.get("candle_issues")
            if candle_issues:
                descriptions = {
                    "GAPPED_OHLCV_HISTORY": "Mum serisinde boşluk var",
                    "LATEST_CLOSED_OHLCV_MISSING": "Son kapanmış mum eksik",
                    "INVALID_OHLCV_ROWS": "Geçersiz mum verisi",
                }
                details = "\n".join(
                    f"{tf}: {descriptions.get(issue, 'Mum verisi doğrulanamadı')}"
                    for tf, issue in candle_issues.items()
                )
                return f"ATLAS | {symbol.upper()}\nKarar: BEKLE\n{details}"
            if reason.startswith("MARKET_"):
                detail = {
                    "MARKET_STOP_ALREADY_HIT": "Stop seviyesi daha önce görüldü.",
                    "MARKET_TP1_ALREADY_HIT": "TP1 seviyesi daha önce görüldü.",
                    "MARKET_ENTRY_PRICE_STALE": "Giriş fiyatı güncel piyasa fiyatından uzaklaştı.",
                    "MARKET_SIGNAL_EXPIRED": "MARKET sinyalinin süresi doldu.",
                    "MARKET_ENTRY_QUALITY_REJECTED": "Güncel fiyatta stop riski veya net TP1 eşiği geçilmedi.",
                    "MARKET_VERIFICATION_UNAVAILABLE": "Güncel fiyat doğrulanamadı.",
                }.get(reason, "Girişin güncelliği ve fiyat geçmişi doğrulanamadı.")
                return f"ATLAS | {symbol.upper()}\nMARKET GİRİŞİ REDDEDİLDİ\nNeden: {detail}\nKarar: İŞLEME GİRME"
            return (
                f"ATLAS | {symbol.upper()}\n"
                "ANALİZ TAMAMLANAMADI\n"
                "Piyasa verisi alınamadı veya analiz koşulları tamamlanmadı.\n"
                "Sembolün Gate.io USDT perpetual olduğunu kontrol et."
            )
        raw_result = outcome.get("result") or {}
        card = (
            build_selected_strategy_card(raw_result)
            if isinstance(raw_result.get("strategy_lab"), dict)
            else build_signal_card(raw_result)
        )
        if not card.get("strategy") and not card.get("strategy_id"):
            analysis = raw_result.get("analysis") or {}
            card["strategy"] = analysis.get("strategy") or "SMC"

        message = _format_telegram_card(card, outcome.get("elapsed_ms", 0))
        from strategies.smc.liquidity_diagnostics import format_liquidity_diagnostics
        levels = format_liquidity_diagnostics(raw_result.get("smc_liquidity_diagnostics"))
        if levels:
            message += "\n\n" + "\n".join(levels)
        if "cycle_result" in outcome:
            row = outcome["cycle_result"]
            if row.get("setup") and card.get("decision_action") not in {"EXECUTE","EXECUTE_WITH_CAUTION"}:
                return message
            if hasattr(self._delivery,"actions"):
                self._delivery.actions.append(lambda: pool.tracking.follow_analysis(self.chat_id, row))
            else:
                pool.tracking.follow_analysis(self.chat_id, row)
            return message
        return message

    def handle_scan(self, cmd_name=None) -> str:
        """Handle /tara [N] and legacy /20tara ... commands."""
        limit = self._parse_scan_limit(cmd_name)
        if limit is None:
            return "KULLANIM: /tara <1-1000>"
        return self._queue_scan_report(limit)

    def handle_scan_all(self) -> str:
        """Handle /tumtara — scan the whole Gate.io universe via the queue."""
        return self._queue_scan_report(None)

    def handle_scan_status(self) -> str:
        """Show only scan-queue state; strategy and pool data live in /havuzdurum."""
        status = self.runtime.scan_status()
        inventory = status.get("inventory") or {}
        total = int(status.get("total", 0) or 0)
        done = int(status.get("done", 0) or 0)
        running = int(status.get("running", 0) or 0)
        pending = int(status.get("pending", 0) or 0)
        failed = int(status.get("failed", 0) or 0)
        state = "ÇALIŞIYOR" if status.get("workers_running") else (
            "BEKLEMEDE" if pending else "TAMAMLANDI"
        )
        lines = [
            "ATLAS | TARAMA DURUMU",
            f"Durum: {state}",
            "",
            f"İlerleme: %{float(status.get('percent', 0.0) or 0.0):.1f}",
            f"Tamamlanan: {done}/{total}",
            f"Aktif: {running} | Bekleyen: {pending} | Hatalı: {failed}",
            f"Worker'lar: {'çalışıyor' if status.get('workers_running') else 'durduruldu'}",
            "",
            "PİYASA",
            f"Borsa: Gate.io | USDT Perpetual: {inventory.get('symbol_count', 0)}",
            f"Sıralama: {_format_ranking_source(inventory.get('ranking_source'))}",
        ]
        age = inventory.get("last_refresh_age_seconds")
        if age is not None:
            lines.append(f"Envanter güncellemesi: {float(age):.0f} sn önce")
        lines.extend(["", "Havuz ve strateji raporu: /havuzdurum"])
        return "\n".join(lines)

    def handle_scan_stop(self) -> str:
        """Handle /taramadurdur — stop workers; claimed leases requeue on expiry."""
        result = self.runtime.stop_scan()
        progress = result.get("progress") or {}
        alive = result.get("workers_still_alive") or []
        lines = [
            "ATLAS | TARAMA DURDURULDU" if result.get("stopped") else "ATLAS | TARAMA DURDURMA İSTEĞİ",
            "",
            "Worker'lar durdu." if result.get("stopped") else
            "Aktif worker mevcut analizini bitiriyor; yeni worker başlatılmayacak.",
            f"Tamamlanan: {progress.get('done', 0)}",
            f"Aktif: {progress.get('running', 0)}",
            f"Bekleyen: {progress.get('pending', 0)}",
            "Kuyruk ve fırsat havuzu korunuyor.",
            "Devam etmek için: /taramadevam",
        ]
        if alive:
            lines.append("Çalışan: " + ", ".join(alive))
        return "\n".join(lines)

    def handle_scan_resume(self) -> str:
        """Handle /taramadevam — resume pending queue work (checkpoint kept)."""
        result = self.runtime.resume_scan()
        if not result.get("started"):
            return (
                "ATLAS | TARAMA SÜRDÜRÜLEMEDİ\n"
                "Bekleyen iş bulunmuyor veya tarama başlatılamadı.\n"
                "Mevcut kuyruk: /taramadurum"
            )
        return self._format_scan_progress(result, resumed=True)

    def handle_refresh(self) -> str:
        """Refresh Gate.io market inventory and report a concise result."""
        status = self.runtime.refresh_market_inventory()
        if status.get("last_error"):
            return (
                "ATLAS | ENVANTER YENİLENEMEDİ\n"
                "Mevcut piyasa snapshot'ı korundu.\n"
                "Ayrıntı için VPS servis günlüklerini kontrol et."
            )
        return (
            "ATLAS | ENVANTER YENİLENDİ\n"
            f"Borsa: GATE.IO\nUSDT Perpetual: {status.get('symbol_count', 0)}\n"
            "Kaynak: Gate.io\nDurum: BAŞARILI"
        )

    def handle_best_five(self) -> str:
        """Show and track the best five currently eligible opportunities."""
        return self._format_best_setups(5)

    def handle_best_ten(self) -> str:
        """Show and track the best ten currently eligible opportunities."""
        return self._format_best_setups(10)


    def handle_pool(self) -> str:
        """Show the current validated opportunity pool without starting a scan."""
        return self._format_best_setups(20)

    def handle_prova(self, symbol=None) -> str:
        from atlas_tui import _is_symbol_input
        from pusula.prova_gate import observe, shortlist

        if not symbol:
            return shortlist(get_opportunity_pool())
        if not _is_symbol_input(symbol):
            return "Kullanım · /prova ADA"
        return observe(get_opportunity_pool(), self.runtime.normalize_symbol(symbol))

    def handle_entry_check(self, symbol=None) -> str:
        """Inspect the stored sweep only. Never subscribe, scan or publish a live entry."""
        from atlas_tui import _is_symbol_input
        from pusula.entry_check import describe
        if not Config.SEYIR_V2_SHADOW:
            return "Giriş kontrolü kapalı. Seyir V2 gözlemi gerekiyor."
        if symbol and not _is_symbol_input(symbol):
            return "Kullanım · /giris veya /giris ADA"
        target = self.runtime.normalize_symbol(symbol) if symbol else None
        if symbol and (not target or not target.endswith("/USDT:USDT")):
            return "Gate USDT vadeli sembolü kullan. Örnek /giris ADA"
        pool = get_opportunity_pool()
        items = pool.get_validated_setups(symbol=target, strategy="smc", limit=20)
        rows = []
        for item in items:
            if (item.model_id or not item.symbol.endswith("/USDT:USDT")
                    or not pool.is_current_opportunity(item)):
                continue
            ticker = item.symbol.split("/")[0]
            title = f"{ticker} · {item.direction}"
            if target:
                review = self._shadow_lines(pool, [item]).get(item.symbol)
                if not pool.is_current_opportunity(item):
                    return f"{ticker} · BEKLE · plan güncellendi."
                check = describe(item.seyir_v2, item.symbol, item.direction,
                                 int(time.time()*1000), detail=True)
                rows.extend([title, check])
                if review:
                    rows.append(review)
                rows.append(f"Güncel plan ve giriş kontrolü · /setup {ticker}")
                break
            check = describe(item.seyir_v2, item.symbol, item.direction, int(time.time()*1000))
            rows.append(f"{title} · {check}")
            if len(rows) == 10:
                break
        if not rows:
            scope = target.split("/")[0] if target else "Havuz"
            return f"{scope} · BEKLE · güncel SMC planı yok."
        if not target:
            rows.append("Ayrıntı için /giris ve sembol yaz. Örnek /giris ADA")
        return "\n".join(["ATLAS | 15 DK DÖNÜŞ", *rows,
                          "Fiyat gözlemi · emir gönderilmez, takip başlamaz."])

    def handle_setup_symbol(self, symbol: str) -> str:
        """Show every live pool setup for one symbol, grouped by lifecycle."""
        from atlas_tui import _is_symbol_input
        if not _is_symbol_input(symbol):
            return "KULLANIM: /setup BTC"
        normalized = self.runtime.normalize_symbol(symbol)
        pool = get_opportunity_pool()
        items = pool.get_validated_setups(symbol=normalized, limit=1)
        if not items:
            return f"{normalized} — Doğrulanmış setup yok."
        item = items[0]
        if item.entry_type == "MARKET" and not self._verify_market_proposal(item):
            return f"{normalized} — MARKET girişi doğrulanamadı. Karar: ATLA."
        if not pool.is_current_opportunity(item):
            return f"{normalized} — Setup güncellendi veya süresi doldu. Karar: ATLA."
        card = _format_telegram_card(dict(symbol=item.symbol, direction=item.direction,
            strategy=item.strategy_name, decision_action="EXECUTE", entry_type=item.entry_type,
            entry=item.entry_price, stop_loss=item.stop_loss, tp_levels=[item.tp1,item.tp2,item.tp3] + ([item.tp4] if getattr(item, "tp4", None) is not None else []),
            killzone=getattr(item, "killzone", None), confidence=item.confidence,
            net_rr=item.net_rr_after_costs,
            partial_exit_weights=(getattr(item, "execution_costs", None) or {}).get("partial_exit_weights")))

        context = pool_line(item, int(time.time() * 1000))
        shadow = self._shadow_lines(pool, [item]).get(item.symbol)
        return "\n".join(filter(None, (card, context, shadow)))

    def _shadow_lines(self, pool, items):
        if not Config.SEYIR_V2_SHADOW:
            return {}
        now = int(time.time()*1000)
        lines = {}
        for item in items:
            note = getattr(item, "seyir_v2", None)
            if line := shadow_summary(note, item.symbol, item.direction, now):
                lines[item.symbol] = line
        if not lines:
            return {}
        try:
            positions = pool.tracking.shadow_positions(self.chat_id, include_pending=True)
            symbols = set(lines).union(symbol for symbol, _ in positions)
            correlations = self.runtime.market_correlations(shadow_symbols=symbols) if len(symbols) > 1 else {}
            correlations = correlations if isinstance(correlations, dict) else {}
            labels = {"LIMIT": "3 sinyal sınırı (bekleyenler dahil)", "CORRELATED": "ortak risk",
                      "DUPLICATE": "zaten takipte", "UNKNOWN": "korelasyon eksik"}
            for item in items:
                if item.symbol not in lines or item.seyir_v2.get("verdict") != "PASS":
                    continue
                risk = exposure(item.symbol, item.direction, positions, correlations)
                if risk == "OK":
                    positions.append((item.symbol, item.direction))
                else:
                    lines[item.symbol] = f"V2 gölge · BEKLE · {labels[risk]}"
        except Exception as exc:
            self.logger.warning("Shadow portfolio unavailable | %s", type(exc).__name__)
            return {key: "V2 gölge · BEKLE · risk verisi yok" for key in lines}
        return lines

    def handle_history(self) -> str:
        """Show recent completed and invalidated signal records."""
        pool = get_opportunity_pool()
        rows = pool.tracking.iter_tracked(self.chat_id)
        history = heapq.nlargest(15, (row for row in rows if row[2] in {"CLOSED", "INVALIDATED", "UNVERIFIED", "REMOVED"}),
                                 key=lambda row: row[3].get("resolved_at") or row[3]["opened_at"])
        lines = ["SİNYAL GEÇMİŞİ"]
        for symbol, revision, state, plan in history:
            if state == "INVALIDATED":
                label = "Geçersizleşti"
            elif state == "REMOVED":
                label = "Kullanıcı takipten çıkardı"
                if _trade_progress(plan):
                    label += f" · {_trade_progress(plan)}"
            elif state == "UNVERIFIED":
                progress = _trade_progress(plan)
                label = "Doğrulanamadı · takipten kaldırıldı"
                if progress:
                    label += f" · {progress}"
                label += " · " + plan["ambiguity_reason"]
            else:
                label = f"{_trade_progress(plan) or plan['status']} | {plan['realized_r']:+.2f}R"
            lines.append(f"{symbol.split('/')[0]} | {plan['direction']} | {plan['strategy']} | {label} (v{revision})")
            lines.append(tracked_levels(plan))
        if not history:
            lines.append("Henüz kapanan veya geçersizleşen takip kaydı yok.")
        expired_labels = {"MARKET_WINDOW_EXPIRED": "MARKET giriş süresi doldu",
                          "SETUP_EVIDENCE_EXPIRED": "Analiz kanıtının süresi doldu"}
        expired = [row for row in pool.get_recent_history(25)
                   if row.get("invalidation_reason") in expired_labels][-5:]
        if expired:
            lines.extend(["", "SÜRESİ DOLAN HAVUZ FIRSATLARI"])
            for row in reversed(expired):
                lines.append(f"{row['symbol'].removesuffix(':USDT')} · {row['direction']} · "
                             f"{expired_labels[row['invalidation_reason']]}")
        return "\n".join(lines)

    def handle_motors(self) -> str:
        """Show the one SMC setup family and advisory-only evidence."""
        status = self.runtime.scan_status()
        telemetry = status.get("strategy_telemetry") or {}
        validations = status.get("pool_validations") or {}
        rows = telemetry.get("per_strategy") or {}
        specialists = telemetry.get("smc_advisory") or {}
        live = "smc_advisory" in telemetry
        if not live:
            specialists = telemetry.get("specialists") or {}
        lines = [
            "ATLAS | TEK SETUP ÜRETİCİSİ: SMC" if live else "ATLAS | 5 İŞLEM STRATEJİSİ + 2 ANALİZ UZMANI",
            f"Toplam analiz: {telemetry.get('analyses', 0)}",
            "",
            "İŞLEM STRATEJİLERİ — setup üretir",
        ]
        if live:
            from config import Config
            support = "zorunlu" if Config.SMC_MOTOR_REQUIRE_SUPPORT else "isteğe bağlı"
            conflict = "açık" if Config.SMC_MOTOR_CONFLICT_WAIT else "kapalı"
            lines.insert(2, f"Yeni planlar · {4 if Config.SMC_FOUR_TARGETS else 3} TP | "
                            f"Yön desteği: {support} | Çatışma filtresi: {conflict}")
        for key, label in ({"smc": "SMC"} if live else TRADE_STRATEGY_LABELS).items():
            item = rows.get(key) or {}
            no_setup = sum(int(item.get(field, 0) or 0) for field in (
                "no_setup", "condition_not_met", "missing_data",
                "insufficient_history", "errors", "other_no_setup"))
            lines.extend([
                "",
                label.upper(),
                f"Analiz: {item.get('analyses', 0)} | LONG: {item.get('long', 0)} | SHORT: {item.get('short', 0)}",
                f"Karara ulaşan: {item.get('selected', 0)} | Havuz doğrulaması: {validations.get(key, 0)}",
                f"Setup: {item.get('setups', 0)} | Filtreyi geçti: {item.get('passed', 0)} | Elendi: {item.get('rejected', 0)}",
                f"Setup yok: {no_setup} | Veri eksik: {item.get('missing_data', 0)} | Hata: {item.get('errors', 0)}",
            ])
            lines.extend(_motor_wait_lines(item))
        lines.extend(["", "ANALİZ UZMANLARI — yalnızca kanıt üretir"])
        for key, label in (SMC_ADVISORY_MODELS if live else SPECIALIST_LABELS).items():
            item = specialists.get(key) or {}
            lines.append(
                f"{label.upper()}: analiz={item.get('analyses', 0)} | "
                f"son veri durumu={item.get('last_state') or 'HENÜZ ÖLÇÜLMEDİ'} | işlem setup'ı=YOK"
                + (f" | puana katkı={item.get('adjustments', 0)}" if live else "")
            )
        lines.extend(["", "Ortak filtre istatistiği: /istatistik"])
        lines.extend(_killzone_model_counts(telemetry))
        return "\n".join(lines)

    def handle_data_status(self) -> str:
        """Report Gate.io market inventory freshness and scan data availability."""
        status = self.runtime.scan_status()
        inventory = status.get("inventory") or {}
        error = inventory.get("last_error")
        age = inventory.get("last_refresh_age_seconds")
        age_text = (str(int(float(age))) + " saniye önce") if age is not None else "Bilinmiyor"
        lines = [
            "ATLAS | PİYASA VERİSİ",
            "",
            "Borsa: Gate.io",
            f"USDT Perpetual sözleşme: {inventory.get('symbol_count', 0)}",
            f"Envanter sıralaması: {_format_ranking_source(inventory.get('ranking_source'))}",
            f"Son yenileme: {age_text}",
            f"Envanter durumu: {'HATA' if error else 'KULLANILABİLİR'}",
        ]
        if error:
            lines.append("Son hata: " + str(error)[:180])
        lines.extend(["", "Tarama kuyruğu: /taramadurum"])
        return "\n".join(lines)

    def handle_pool_status(self) -> str:
        """Show only persistent opportunity-pool contents."""
        pool = get_opportunity_pool()
        stats = pool.get_stats()
        best = pool.get_best_setups(limit=1)
        lines = [
            "ATLAS | FIRSAT HAVUZU",
            "",
            f"Güncel giriş adayı: {stats.get('validated', 0)}",
        ]
        if stats.get("last_batch_ms"):
            published = datetime.fromtimestamp(stats["last_batch_ms"] / 1000, ZoneInfo("Europe/Istanbul"))
            lines.append(f"Son havuz güncellemesi {published:%d.%m %H:%M} TSİ")
        publication_reasons = {
            "MARKET_WINDOW_EXPIRED": "MARKET giriş süresi doldu",
            "SETUP_EVIDENCE_EXPIRED": "analiz verisinin süresi doldu",
            "NEWER_POOL_EVIDENCE": "havuzda daha yeni analiz var",
            "POOL_VALIDATION_UNAVAILABLE": "havuz uygunluğu doğrulanamadı",
            "REPLACED_BY_NEW_ANALYSIS": "yeni analizle değişti",
            "EVICTED_CAPACITY": "havuz kapasitesi doldu",
            "MARKET_TP1_ALREADY_HIT": "MARKET TP1 seviyesi görüldü",
            "MARKET_STOP_ALREADY_HIT": "MARKET stop seviyesi görüldü",
        }
        if batch := stats.get("last_batch_outcomes"):
            lines.append(f"Son yayında {batch['analyzed']} analiz · {batch['selected']} seçilen setup"
                         f" · {batch['admitted']} havuza alınan")
        elif stats.get("last_batch_result"):
            analyzed, selected = stats["last_batch_result"]
            lines.append(f"Son yayında {analyzed} analiz · {selected} seçilen setup")
        if stats.get("needs_revalidation"):
            lines.append(f"Tekrar doğrulama bekleyen havuz kaydı · {stats['needs_revalidation']}")
        if best:
            item = best[0]
            entry_type = str(getattr(item, "entry_type", "") or getattr(item, "setup_type", "—")).upper()
            lines.extend([
                "",
                "EN YÜKSEK SIRALAMALI SETUP",
                f"{str(item.symbol).replace(':USDT', '')} | {item.direction}",
                f"Strateji: {_format_strategy_name(item.strategy_name)} | Emir: {entry_type}",
                f"Giriş: {_format_price(item.entry_price)} | SL: {_format_price(item.stop_loss)}",
                format_plan_levels(item.entry_price, item.stop_loss, item.tp1, item.tp2, item.tp3,
                                   tp4=getattr(item, "tp4", None), direction=item.direction).split("\n", 1)[1],
                f"Net RR: {_format_rr(item.net_rr_after_costs)}",
            ])
            if entry_type == "MARKET":
                lines.append("Güncel MARKET giriş kontrolü: /setup " + item.symbol.split("/")[0])
        else:
            lines.extend(["", "Şu an girilebilir doğrulanmış setup yok."])
            if summary := stats.get("last_cycle_summary"):
                cycle = [f"{summary['analyzed']} analiz", f"{summary['selected']} seçilen setup"]
                if summary.get("raw") is not None:
                    cycle.insert(1, f"{summary['raw']} ham aday")
                    cycle.insert(2, f"{summary['passed']} ortak filtreden geçen")
                if summary.get("failed"):
                    cycle.append(f"{summary['failed']} hatalı")
                if "pool_admitted" in summary:
                    cycle.append(f"{summary['pool_admitted']} havuza alınan")
                lines.append("Son tamamlanan tur · " + " · ".join(cycle))
                if "pool_admitted" not in summary and summary["selected"]:
                    counted = summary.get("pool_counted", 0)
                    lines.append(f"Havuz kabul kaydı eksik · {counted}/{summary['selected']} seçim kayda geçmiş")
                if rejected := summary.get("pool_rejected"):
                    reasons = [f"{publication_reasons.get(reason, reason)} ({count})"
                               for reason, count in sorted(rejected.items(), key=lambda row: -row[1])]
                    lines.append("Yayın retleri · " + " · ".join(reasons))
                if exits := summary.get("pool_exit_reasons"):
                    reasons = [f"{publication_reasons.get(reason, reason)} ({count})"
                               for reason, count in sorted(exits.items(), key=lambda row: -row[1])]
                    lines.append("Yayından sonraki havuz çıkışları · " + " · ".join(reasons))
                if top := summary.get("top_rejection"):
                    reason, count = top
                    labels = {
                        "STOP_BELOW_ATR_FLOOR": "stop mesafesi ATR eşiğinin altında",
                        "Common net-RR/stop-cost gate failed": "maliyet sonrası net RR yetersiz",
                        "TP1_NET_RR_BELOW_MINIMUM": "TP1 net RR eşiği geçilmedi",
                        "NEAREST_STRUCTURAL_TARGET_RR_TOO_LOW": "en yakın yapısal hedef stop riskine göre yetersiz",
                        "TP1_ALREADY_REACHED": "girişten önce TP1 seviyesine ulaşıldı",
                    }
                    lines.append(f"En sık ret · {labels.get(reason, reason)} ({count})")
            lines.append("Nedenler: /istatistik | Tarama: /taramadurum | Veri: /veri")
        lines.extend([
            "",
            "İşlem ve setup listesi: /islemler",
            "En iyi fırsatlar: /eniyi5",
        ])
        return "\n".join(lines)

    @staticmethod
    def _parse_scan_limit(cmd_name) -> Optional[int]:
        """Extract the requested scan size from a command name like '200tara'."""
        match = re.fullmatch(r"([0-9]{1,4})(?:tara)?", str(cmd_name or ""))
        if match and 1 <= int(match[1]) <= 1000:
            return int(match[1])
        return None

    def _queue_scan_report(self, limit: Optional[int]) -> str:
        """Start/queue a scan via the runtime scan service and report progress."""
        result = self.runtime.start_scan(limit)
        if result.get("continuous") and not result.get("started"):
            return "Tarama işçisi başlatıldı. Gate.io sıralaması bekleniyor. /taramadurum"
        if not result.get("started"):
            return "ATLAS | TARAMA BAŞLATILAMADI\nMevcut tarama kuyruğu değiştirilmedi. /taramadurum ile durumu kontrol et."
        if result.get("continuous"):
            progress = result["progress"]
            from scan_service import DEFAULT_SCAN_UNIVERSE_LIMIT
            cap = result.get("universe_limit", DEFAULT_SCAN_UNIVERSE_LIMIT)
            limit_note = (f"İstenen: {limit} | En fazla {cap} coin taranabilir.\n"
                          if limit is not None and int(limit) > cap else "")
            return (limit_note + f"En fazla {cap} hacimli coin | Döngü {progress['generation']}\n"
                    f"Öncelik: hacim sıralamasındaki ilk {result['selected']} sembolün bekleyen işleri.\n"
                    f"Başarılı: {progress['done']} | Başarısız: {progress['failed']} | Bekleyen: {progress['pending']}")
        return self._format_scan_progress(result)

    def _format_scan_progress(self, result: dict, resumed: bool = False) -> str:
        progress = result.get("progress") or {}
        title = "TARAMA DEVAM EDİYOR" if resumed else "TARAMA BAŞLADI"
        lines = [
            f"ATLAS | {title}",
            "",
            f"Hedef: {result.get('selected') if result.get('selected') is not None else (result.get('universe_size') or 'Tüm uygun piyasalar')}",
            f"Toplam uygun sözleşme: {result.get('universe_size', '—')}",
            f"Kuyruğa yeni eklenen: {result.get('added', 0)}",
            f"Tamamlanan: {progress.get('done', 0)} | Bekleyen: {progress.get('pending', 0)}",
            f"İlerleme: %{float(progress.get('percent', 0.0) or 0.0):.1f}",
            f"Sıralama: {_format_ranking_source(result.get('ranking_source'))}",
            "",
            "Ayrıntı: /taramadurum",
            "Durdur: /taramadurdur",
            "Fırsatlar: /eniyi5",
        ]
        if resumed:
            lines.insert(2, "Kuyruk kaldığı yerden sürdürülüyor.")
        return "\n".join(lines)

    def _verify_market_proposal(self, item):
        try:
            return self.runtime.verify_market_opportunity(item) is True
        except Exception as exc:
            self.logger.warning("MARKET pre-display check unavailable | type=%s", type(exc).__name__)
            return False

    def _pool_performance(self):
        # Performance snapshots are revision-scoped, cost-adjusted IS/OOS
        # samples. Unknown/sparse history is neutral rather than a win-rate.
        performance = None
        try:
            snapshot = self.runtime.strategy_performance()
            if isinstance(snapshot, dict):
                performance = snapshot
        except Exception as exc:
            self.logger.warning("Opportunity performance snapshot unavailable | type=%s", type(exc).__name__)
        return performance

    def _format_best_setups(self, count: int) -> str:
        """Show pool plans and report the tracking result for explicit selections."""
        pool = get_opportunity_pool()
        tracking_status = {}
        market_checks = 0
        performance = self._pool_performance()
        if count == 20:
            best = pool.get_best_setups(limit=pool.max_validated, performance=performance)
        else:
            correlations = None
            try:
                snapshot = self.runtime.market_correlations()
                if isinstance(snapshot, dict):
                    correlations = snapshot
            except Exception as exc:
                self.logger.warning("Opportunity correlation snapshot unavailable | type=%s", type(exc).__name__)
            requested_at = int(time.time() * 1000)

            def check_market(item):
                nonlocal market_checks
                if market_checks >= count:
                    return False
                market_checks += 1
                return self._verify_market_proposal(item)

            best, shown = pool.prepare_best_reply(
                self.chat_id, count, performance=performance, correlations=correlations, market_check=check_market
            )
            if best:
                # Persist the user's explicit selection before replying. The
                # portfolio must not disappear if Telegram delivery fails after
                # Atlas has acknowledged the command. Duplicate requests are
                # idempotent in the shared tracking transaction.
                tracking_status = pool.follow_best_reply(self.chat_id, shown, requested_at)
                best = [item for item in best if item.symbol in tracking_status]
        title = "HAVUZ" if count == 20 else f"EN İYİ {count} SETUP"
        if not best:
            if market_checks:
                return f"{title}\nBu sorguda güncel MARKET girişi doğrulanamadı. Karar: ATLA."
            return f"{title}\nDoğrulanmış setup havuzu boş."
        lines = [title]
        shadow = self._shadow_lines(pool, best)
        for index, item in enumerate(best, 1):
            lines.append(f"{index}. {item.symbol.replace(':USDT','')} | {item.direction} | "
                         f"{_format_strategy_name(item.strategy_name)} | {_format_rr(item.net_rr_after_costs)}")
            lines.append(format_plan_levels(item.entry_price, item.stop_loss, item.tp1, item.tp2, item.tp3, tp4=getattr(item, "tp4", None), direction=item.direction))
            if context := pool_line(item, int(time.time() * 1000)):
                lines.append(context)
            if item.symbol in shadow:
                lines.append(shadow[item.symbol])
            if count == 20 and item.entry_type == "MARKET":
                lines.append("MARKET · Güncel giriş kontrolü için /setup " + item.symbol.split("/")[0])
            if getattr(item, "killzone", None):
                lines.extend(_killzone_card_lines(item.killzone, item.direction))
            if item.symbol not in tracking_status:
                continue
            lines.append(self._setup_tracking_message(item, tracking_status[item.symbol]))
        return "\n".join(lines)

    @staticmethod
    def _setup_tracking_message(item, status):
        tracked_id, state, muted, block_reason = status
        if muted:
            return "Yeni setup takibe alınmadı. Bu sembolün takibi kapalı."
        if tracked_id == item.setup_id and state in {"WAITING", "ACTIVE", "AMBIGUOUS"}:
            return "Bu setup /islemler listesinde takip ediliyor."
        reasons = {
            "KILLZONE_5M_STRUCTURE_BREAK_LOST": "Bu planın 5M kırılımı girişten önce geçersizleşti.",
            "SETUP_PREVIOUSLY_CLOSED": "Aynı giriş, stop ve hedeflere sahip işlem daha önce kapandı.",
            "SETUP_PREVIOUSLY_UNVERIFIED": "Bu setup'ın önceki giriş kaydı doğrulanamadı ve takip sonlandı.",
            "NEWER_TRACKING_EVIDENCE": "Takipteki son kontrol, bu havuz planından daha yeni. Güncel setup bekleniyor.",
            "TRACKING_PREFERENCE_CHANGED": "İstek sırasında takip tercihi değişti. /ekle komutunu yeniden kullan.",
            "PREVIOUS_AMBIGUOUS": "Önceki kayıt doğrulama bekliyor.",
            "PREVIOUS_ACTIVE": "Önceki işlem hâlâ açık.",
            "PREVIOUS_WAITING": "Önceki giriş takip ediliyor.",
        }
        if block_reason in reasons:
            return f"Yeni setup takibe alınmadı. {reasons[block_reason]}"
        if tracked_id != item.setup_id and state == "AMBIGUOUS":
            return "Yeni setup takibe alınmadı. Önceki kayıt doğrulama bekliyor."
        if tracked_id != item.setup_id and state == "ACTIVE":
            return "Yeni setup takibe alınmadı. Önceki işlem hâlâ açık."
        if tracked_id != item.setup_id and state == "WAITING":
            return "Yeni setup takibe alınmadı. Önceki giriş takip ediliyor."
        return "Bu setup için /islemler listesinde güncel takip yok."

    def handle_close_tracked(self, raw):
        from telegram_tracking import tracked_cost_summary

        ticker = re.fullmatch(r"([\w]{1,40}?)(?:/USDT(?::USDT)?|_USDT|USDT)?", raw.strip().upper())
        if not ticker:
            return "Kullanım: /kapat ERA"
        base = ticker[1]
        status, plan = get_opportunity_pool().tracking.close_tracked(self.chat_id, f"{base}/USDT:USDT")
        if status == "NOT_ACTIVE":
            return f"{base} için bu sohbette giriş teyitli açık takip yok."
        if status == "MULTIPLE":
            return f"{base} için birden fazla açık takip var. Hiçbiri kapatılmadı."
        if status == "NO_FRESH_MARK":
            return f"{base} için son 60 saniyede doğrulanmış fiyat yok. Takip açık kaldı."
        return (f"{base} · Atlas takibi kapatıldı. Gate’e emir gönderilmedi.\n"
                f"Kalan %{plan['manual_exit_fraction'] * 100:.1f} · "
                f"Kapanış referansı: {_format_price(plan['manual_exit_price'])}\n"
                f"{tracked_cost_summary(plan)}")

    def handle_remove_symbol(self, raw):
        return self._set_symbol_tracking(raw, enabled=False)

    def handle_add_symbol(self, raw):
        return self._set_symbol_tracking(raw, enabled=True)

    def _set_symbol_tracking(self, raw, *, enabled):
        ticker = re.fullmatch(r"([A-Z0-9]+?)(?:/USDT(?::USDT)?|_USDT|USDT)?", raw.strip().upper())
        if not ticker:
            return "Kullanım: /ekle ARB" if enabled else "Kullanım: /kaldir BNB"
        base = ticker[1]
        symbol = f"{base}/USDT:USDT"
        pool = get_opportunity_pool()
        changed = pool.tracking.set_symbol_tracking(self.chat_id, symbol, enabled=enabled)
        if not enabled:
            return (f"{base} bu sohbetin işlem takibinden çıkarıldı. Yeniden takip için /ekle {base}"
                    if changed else f"{base} bu sohbetin takip listesinde yok.")

        preference = f"{base} için takip açıldı." if changed else f"{base} için takip zaten açık."
        requested_at = int(time.time() * 1000)
        items = pool.get_validated_setups(symbol=symbol, limit=1)
        if not items:
            return f"{preference}\nHavuzda güncel doğrulanmış setup yok. Yeni analiz için /analiz {base}"
        item = items[0]
        if item.entry_type == "MARKET" and not self._verify_market_proposal(item):
            return f"{preference}\nMARKET girişi doğrulanamadı. Yeni setup takibe alınmadı."
        displayed = pool.tracking.displayed_observations([item])
        status = pool.follow_best_reply(self.chat_id, displayed, requested_at).get(symbol)
        if status is None:
            return f"{preference}\nHavuzdaki setup değişti veya süresi doldu. Güncel plan için /ekle {base}"
        levels = format_plan_levels(item.entry_price, item.stop_loss, item.tp1, item.tp2, item.tp3, tp4=getattr(item, "tp4", None), direction=item.direction)
        return f"{preference}\n{item.direction} · {item.entry_type}\n{levels}\n{self._setup_tracking_message(item, status)}"

    def handle_islemler(self) -> str:
        from telegram_tracking import (CandleSimulation, LIMIT_ENTRY_GAP_UNVERIFIED,
                                       QUICK_VERIFICATION_ATTEMPTS, entry_confirmed, open_net_summary, tracked_cost_summary)

        rows = get_opportunity_pool().tracking.iter_tracked(self.chat_id)
        tz = ZoneInfo("Europe/Istanbul")
        today = datetime.now(tz).date()
        sections = {
            "ACTIVE": ("🟢 AÇIK İŞLEMLER", []),
            "MARKET": ("🔵 MARKET SİNYALİ — REFERANS DOĞRULANIYOR", []),
            "WAITING": ("🟡 LIMIT GİRİŞ BEKLEYENLER", []),
            "AMBIGUOUS": ("🟠 DOĞRULAMA BEKLİYOR", []),
            "UNVERIFIED": ("🔴 DOĞRULANAMAYAN İŞLEMLER", []),
            "CLOSED": ("📊 BUGÜN KAPANANLAR", []),
            "UNVERIFIED": ("⚪ GİRİŞİ DOĞRULANAMAYANLAR", []),
            "INVALIDATED": ("⚪ BUGÜN GEÇERSİZLEŞENLER", []),
        }
        closed_count = wins = losses = target_count = 0
        total = 0.0
        has_rows = False
        earlier_targets = []
        for symbol, _, state, plan in rows:
            has_rows = True
            entry_type = str((plan.get("payload") or {}).get("execution_costs", {}).get("entry_type") or "").upper()
            # An ambiguous entry must remain visible as ambiguous. Previously
            # unconfirmed LIMIT plans were silently displayed as plain WAITING,
            # hiding missing Gate history and retry state from the user.
            if state == "WAITING" and entry_type == "MARKET":
                # MARKET is an executable signal, not a pending LIMIT order;
                # no live fill is claimed until the price reference is verified.
                state = "MARKET"
            if state not in sections:
                continue
            if state == "UNVERIFIED" and not (entry_confirmed(plan) or confirmed_target_levels(plan)):
                continue
            if state == "CLOSED":
                net = plan.get("realized_r", 0)
                closed_count += 1
                total += net
                wins += net > 0
                losses += net < 0
            if plan.get("tracking_muted"):
                continue
            if state == "UNVERIFIED" and plan.get("exit_reason") == LIMIT_ENTRY_GAP_UNVERIFIED:
                continue  # visible in /gecmis, not in current trades
            if state in {"CLOSED", "INVALIDATED", "UNVERIFIED"}:
                resolved = datetime.fromtimestamp((plan.get("resolved_at") or 0) / 1000, tz)
                if resolved.date() != today:
                    if state == "CLOSED" and plan.get("resolved_at") and resolved.date() < today and _confirmed_targets(plan):
                        target_count += 1
                        row = (resolved, -target_count, symbol, plan)
                        if len(earlier_targets) < 10:
                            heapq.heappush(earlier_targets, row)
                        else:
                            heapq.heappushpop(earlier_targets, row)
                    continue
            sections[state][1].append((symbol, plan))

        count = sum(len(items) for _, items in sections.values())
        active, waiting, verifying = (len(sections[state][1]) for state in ("ACTIVE", "WAITING", "AMBIGUOUS"))
        market = len(sections["MARKET"][1])
        blocks = [f"ATLAS · İŞLEMLERİM — {count}\n"
                  f"{active} açık · {waiting} giriş bekliyor · {verifying} doğrulanıyor"]
        if market:
            blocks[0] += f"\nMARKET sinyali, sanal referans bekleyen: {market}"
        for state, (heading, items) in sections.items():
            if not items:
                continue
            section = f"{heading} ({len(items)})"
            if state == "CLOSED":
                results = [plan.get("realized_r", 0) for _, plan in items]
                section += (f"\n{sum(result > 0 for result in results)} kâr · "
                            f"{sum(result < 0 for result in results)} zarar · Net {_format_rr(sum(results))}")
            for index, (symbol, plan) in enumerate(items):
                card = [section] if index == 0 else []
                label = f"{symbol.removesuffix(':USDT').removesuffix(':usdt')} · {plan['direction']}"
                progress = _trade_progress(plan) or (plan["status"] if state == "CLOSED" else "")
                if state in {"ACTIVE", "AMBIGUOUS"}:
                    hits = confirmed_target_levels(plan)
                    if hits and plan.get("partial_weights"):
                        weights = CandleSimulation()._norm_partial_weights(plan)
                        remaining = max(0, 1 - sum(weights[level - 1] for level in hits))
                        percentage = f"{remaining * 100:.1f}".removesuffix(".0").replace(".", ",")
                        progress += f" · Açık kalan %{percentage}"
                    card.append(label)
                    if progress:
                        card.append(f"✓ {progress}")
                else:
                    card.append(f"{label} · {progress}" if progress else label)
                if state in {"ACTIVE", "WAITING", "MARKET", "AMBIGUOUS"}:
                    card.extend(_format_islemler_levels(plan, state))
                    if state == "ACTIVE" and (net := open_net_summary(plan, int(time.time()*1000))):
                        card.append(net)
                    if state == "ACTIVE" and Config.SEYIR_V2_SHADOW:
                        if line := tracking_line(plan, int(time.time()*1000)):
                            card.append(line)
                    if state == "MARKET":
                        card.append("Emir gönderilmedi; sanal MARKET referansı henüz doğrulanmadı.")
                else:
                    card.append(tracked_levels(plan))
                if state in {"ACTIVE", "WAITING"} and plan.get("live_price") is not None and plan.get("verified_until"):
                    traded = datetime.fromtimestamp((plan["verified_until"] - 1) / 1000, tz)
                    card.append(f"Son işlem fiyatı: {_format_price(plan['live_price'])} · {traded:%d.%m %H:%M:%S} TSİ")
                if state == "WAITING" and plan.get("history_checked_at"):
                    checked = datetime.fromtimestamp(plan["history_checked_at"] / 1000, tz)
                    card.append(f"Son takip kontrolü {checked:%d.%m %H:%M} TSİ")
                if state == "CLOSED":
                    if costs := tracked_cost_summary(plan):
                        card.append(costs)
                    if note := _post_exit_note(plan):
                        card.append(note)
                if state == "AMBIGUOUS":
                    card.append(
                        "Giriş henüz teyit edilmedi; SL/TP sonucu yazılmadı."
                        if not entry_confirmed(plan)
                        else "Giriş teyitli; kalan stop/TP sırası doğrulanıyor."
                    )
                    card.append("Neden: " + str(plan.get("ambiguity_reason") or "Geçmiş mumlar doğrulanacak"))
                    attempts = int(plan.get("retry_count") or 0)
                    if attempts:
                        card.append(f"Doğrulama denemesi: {attempts}")
                    if attempts >= QUICK_VERIFICATION_ATTEMPTS and not entry_confirmed(plan):
                        card.append("Sonuç belirsiz · Arka plan kontrolü sürüyor.")
                    if plan.get("history_checked_at"):
                        checked = datetime.fromtimestamp(plan["history_checked_at"] / 1000, tz)
                        card.append(f"Son arka plan kontrolü {checked:%d.%m %H:%M} TSİ")
                    if plan.get("manual_review"):
                        card.append("Kalıcı inceleme")
                    elif plan.get("retry_at"):
                        retry = datetime.fromtimestamp(plan["retry_at"] / 1000, tz)
                        card.append(f"Sonraki kontrol {retry:%H:%M} TSİ")
                if state == "UNVERIFIED":
                    card.append("Takip durdu · Çıkış teyit edilemedi")
                    if plan.get("ambiguity_reason"):
                        card.append(plan["ambiguity_reason"])
                    if plan.get("resolved_at"):
                        archived = datetime.fromtimestamp(plan["resolved_at"] / 1000, tz)
                        card.append(f"Takibin durduğu zaman {archived:%d.%m %H:%M} TSİ")
                blocks.append("\n".join(card))
        if count == len(sections["UNVERIFIED"][1]):
            blocks.append("Takipte güncel setup yok.")
        if earlier_targets:
            shown = sorted(earlier_targets, reverse=True)
            history = [f"Önceki günlerde kapanan TP işlemleri ({len(shown)}/{target_count})"]
            for resolved, _, symbol, plan in shown:
                history.append(f"{resolved:%d.%m.%Y} · {symbol.split('/')[0]} · {plan['direction']} · "
                               f"{_trade_progress(plan)} · {plan['realized_r']:+.2f}R")
                if note := _post_exit_note(plan):
                    history.append(note)
            blocks.append("\n".join(history))
        if has_rows:
            summary = ["Tüm dönem · kapanan işlemler",
                       f"Kapanan: {closed_count} | Kazanan: {wins} | Kaybeden: {losses}"]
            if closed_count:
                summary.append(f"Başarı: %{100*wins/closed_count:.1f}")
            summary.append(f"Kapanan net: {total:+.2f}R")
            blocks.append("\n".join(summary))

            live = [plan for _, plan in sections["ACTIVE"][1]]
            live.extend(plan for _, plan in sections["AMBIGUOUS"][1] if entry_confirmed(plan))
            if live:
                partial = sum(p.get("realized_r", 0) for p in live)
                marks = [p.get("open_r") for p in live]
                pnl = (f"{sum(marks):+.2f}R" if all(value is not None for value in marks)
                       else "doğrulanmış kapanış bekleniyor")
                blocks.append(f"Açık takip · kısmi TP (brüt): {partial:+.2f}R\nAçık sinyal PnL: {pnl}")
        blocks.append("Sanal sinyal takibi. Gerçek emir gönderilmez.")
        return "\n\n".join(blocks)

    def handle_mevcut(self) -> str:
        """Show today's signal outcomes and still-open signals only."""
        return format_daily_signal_report(self.runtime.signal_outcomes(limit=5000))

    def handle_setuplar(self) -> str:
        """List validated pool setups separately from signal-outcome tracking."""
        pool = get_opportunity_pool()
        validated = pool.get_best_setups(limit=20)
        active = pool.get_active_setups()
        if not validated and not active:
            return "ATLAS | SETUPLAR\n\nDoğrulanmış veya kabul edilmiş setup yok."
        lines = ["ATLAS | SETUPLAR"]
        if validated:
            lines.extend(["", f"DOĞRULANMIŞ SETUPLAR ({len(validated)})"])
            for item in validated:
                entry_type = str(getattr(item, "entry_type", "") or getattr(item, "setup_type", "—")).upper()
                lines.extend([
                    f"{str(item.symbol).replace(':USDT', '')} | {item.direction}",
                    f"Strateji: {_format_strategy_name(item.strategy_name)} | Emir: {entry_type}",
                    f"Giriş: {_format_price(item.entry_price)}",
                    f"Stop Loss: {_format_price(item.stop_loss)}",
                    *(f"TP{label}: {_format_price(price)}" for label, _, price in displayed_targets(vars(item))
                      if price is not None),
                    f"RR (ağırlıklı): {_format_rr(getattr(item, 'risk_reward', None))}",
                    f"Net RR: {_format_rr(item.net_rr_after_costs)} | Durum: {item.status}",
                    "",
                ])
        if active:
            lines.extend(["", f"KABUL EDİLMİŞ / AKTİF ({len(active)})"])
            for item in active:
                progress = (f"TP{displayed_target_number(vars(item), item.current_tp)} ALINDI"
                            if item.current_tp else "Hedef bekleniyor")
                lines.extend([
                    f"{str(item.symbol).replace(':USDT', '')} | {item.direction}",
                    f"Strateji: {_format_strategy_name(item.strategy_name)} | Durum: {item.status}",
                    f"Giriş: {_format_price(item.entry_filled_price or item.entry_price)}",
                    f"Koruma Stop Loss: {_format_price(item.trailing_stop or item.stop_loss)}",
                    *(f"TP{label}: {_format_price(price)}" for label, _, price in displayed_targets(vars(item))
                      if price is not None),
                    f"Net RR: {_format_rr(getattr(item, 'net_rr_after_costs', None))}",
                    f"İlerleme: {progress}",
                    "",
                ])
        return "\n".join(lines).rstrip()

    def handle_takip(self) -> str:
        """Show journal-tracked signals only; pool setups belong to /setuplar."""
        outcomes = self.runtime.signal_outcomes(limit=500)
        if not outcomes:
            return "ATLAS | SİNYAL TAKİBİ\n\nAçık veya sonuçlanmış sinyal kaydı yok.\nBirleşik görünüm: /islemler"

        terminal = {"TP1", "TP2", "TP3", "TP4", "SL", "EXPIRED"}
        pending = sorted(
            [item for item in outcomes if str(item.get("status") or "PENDING").upper() == "PENDING"],
            key=lambda item: int(item.get("opened_at") or 0),
            reverse=True,
        )
        closed = sorted(
            [item for item in outcomes if str(item.get("status") or "").upper() in terminal],
            key=lambda item: int(item.get("resolved_at") or item.get("opened_at") or 0),
            reverse=True,
        )[:8]
        lines = [
            "ATLAS | SİNYAL TAKİBİ",
            f"Açık: {len(pending)} | Son kapanan: {len(closed)}",
        ]
        if pending:
            lines.extend(["", "AÇIK SİNYALLER"])
            for item in pending[:10]:
                lines.extend([_format_outcome_item(item, "TAKİPTE"), ""])
            if len(pending) > 10:
                lines.append(f"Diğer açık sinyaller: +{len(pending) - 10}")
        if closed:
            lines.extend(["", "SON KAPANAN SİNYALLER"])
            for item in closed:
                lines.extend([_format_outcome_item(item, "SONUÇLANDI"), ""])
        lines.extend([
            "",
            "TP/SL sonuçları son işlenen kapalı 15m mumlarına dayanır.",
            "Giriş seviyesinin görülmesi borsada fill gerçekleştiğini kanıtlamaz.",
        ])
        return "\n".join(lines).rstrip()

    def handle_killzone(self, symbol=None) -> str:
        from config import Config
        from killzone_engine import KillZoneEngine, REFERENCES
        from utils.signal_card import build_selected_strategy_card

        if not Config.KILLZONE_ENABLED:
            return "ATLAS | KILLZONE\nKillzone genişletmesi kapalı."
        tz = ZoneInfo("Europe/Istanbul")

        def clock(stamp):
            return datetime.fromtimestamp(stamp / 1000, tz).strftime("%d.%m %H:%M")

        if symbol is None:
            context = KillZoneEngine().detect(int(time.time() * 1000))
            if not context["enabled"]:
                return "ATLAS | KILLZONE\nSeans saatleri yapılandırmasını kontrol et."
            return "\n".join([
                "ATLAS | KILLZONE · TSİ", f"Aktif seans · {context['zone']}",
                *(f"{row['name']} · {clock(row['start_ms'])}–{clock(row['end_ms'])}"
                  for row in context["calendar"]),
            ])

        from atlas_tui import _is_symbol_input
        if not _is_symbol_input(symbol):
            return "Kullanım /killzone BTC"
        outcome = self.runtime.analyze_symbol(symbol, force_refresh=False, track_signal=False)
        result = outcome.get("result") or {}
        analysis = result.get("analysis") or {}
        context = analysis.get("killzone") or {}
        if not outcome.get("ok") or not context.get("enabled"):
            return "ATLAS | KILLZONE\nSeans kanıtı alınamadı."

        name = str(result.get("symbol") or symbol).removesuffix(":USDT")
        lines = [f"ATLAS | KILLZONE — {name}", f"Aktif seans · {context['zone']}"]
        sessions = {item["name"]: item for item in context.get("sessions", ())}
        for item in sessions.values():
            status = "tamamlandı" if item["completed"] else "geçici" if item["active"] else "eksik veri"
            lines.append(
                f"{item['name']} · {clock(item['start_ms'])}–{clock(item['end_ms'])} TSİ · {status}"
                f" · {item['bars']}/{item['expected_bars']} mum"
            )
            lines.append(f"High {_format_price(item['high'])} · Low {_format_price(item['low'])}")
            if item["liquidity"]:
                lines.append("Likidite · " + " · ".join(f"{row['side']} {row['state']}" for row in item["liquidity"]))

        references = set(REFERENCES.get(context["zone"], ())) | {"PREVIOUS_DAY"}
        levels = [row for row in context.get("levels", ()) if row["source"] in references]
        taken = max((row for row in levels if row.get("taken") and row["state"] != "INVALIDATED"),
                    key=lambda row: row["event_ms"], default=None)
        if taken:
            lines.append(f"Alınan likidite · {taken['source']} {taken['side']} · {taken['state']}")
        targets = [f"{row['source']} {row['side']}" for row in reversed(levels) if row["state"] == "UNTOUCHED"]
        if targets:
            lines.append("İzlenen alınmamış seviyeler · " + ", ".join(dict.fromkeys(targets)))
        lines.append(f"Piyasa yapısı · {(analysis.get('mtf') or {}).get('entry', '—')}")
        report = result.get("strategy_lab") or {}
        applied = (report.get("selected") or {}).get("killzone_advisory") or {}
        if applied:
            lines.append(f"Karar · {applied['model_id']} seviyesi SMC girişinde kullanıldı.")
        else:
            from strategies.smc.killzone_models import MODEL_NAMES
            diagnostics = (report.get("diagnostics") or {}).get("killzone_models") or []
            model = next((item for item in diagnostics if item.get("verified")), None) or next(iter(diagnostics), None)
            if model:
                lines.append(f"Model · {MODEL_NAMES.get(model['model_id'], model['model_id'])}")
                if model.get("reason"):
                    lines.append(f"Doğrulama · {model['reason']}")
            lines.append("Karar · Killzone verisi SMC girişinde kullanılmadı.")
        return "\n".join(lines)

    def handle_liquidity(self, symbol: str) -> str:
        """Show a compact liquidity map for one Gate.io perpetual symbol."""
        from atlas_tui import _is_symbol_input
        if not _is_symbol_input(symbol):
            return "ATLAS | LİKİDİTE\nKullanım: /likidite BTC"
        outcome = self.runtime.analyze_symbol(symbol, force_refresh=True, track_signal=False)
        if not outcome.get("ok"):
            return (
                f"ATLAS | {symbol.upper()} LİKİDİTE\n"
                "Analiz tamamlanamadı. Piyasa verisini ve sembolü kontrol et."
            )
        result = outcome.get("result") or {}
        analysis = result.get("analysis") or {}
        layers = analysis.get("liquidity_layers") or {}
        sweep = analysis.get("liquidity_sweep") or {}
        lines = [
            f"ATLAS | {str(result.get('symbol') or symbol).replace(':USDT', '')} LİKİDİTE",
            "",
        ]
        for key, label in (("bsl", "ÜST LİKİDİTE / BSL"), ("ssl", "ALT LİKİDİTE / SSL"),
                           ("eqh", "EŞİT ZİRVELER / EQH"), ("eql", "EŞİT DİPLER / EQL")):
            levels = layers.get(key) or []
            prices = []
            for item in sorted(levels, key=lambda row: float(row.get("touches", 0) or 0), reverse=True)[:3]:
                prices.append(
                    f"{_format_price(item.get('price'))} ({item.get('touches', 0)} temas)"
                )
            lines.append(f"{label}: " + (", ".join(prices) if prices else "Bulunamadı"))
        post = sweep.get("post_structure") or {}
        direction = "BEARISH" if sweep.get("buy_side") else ("BULLISH" if sweep.get("sell_side") else "YOK")
        lines.extend([
            "",
            "SON SÜPÜRME",
            f"Durum: {'VAR' if sweep.get('is_sweep') else 'YOK'} | Yön: {direction}",
            f"BSL alındı: {'Evet' if sweep.get('buy_side') else 'Hayır'}",
            f"SSL alındı: {'Evet' if sweep.get('sell_side') else 'Hayır'}",
            f"Yapı teyidi: {'Var' if post.get('confirmed') else 'Yok'}",
            "",
            "Bu çıktı likidite haritasıdır; tek başına işlem sinyali değildir.",
        ])
        return "\n".join(lines)

    def handle_performance(self) -> str:
        """Show cumulative profit/loss in R for automated and manual records."""
        signal = self.runtime.signal_performance()
        manual = self.runtime.manual_performance()
        lines = [
            "ATLAS | PERFORMANS",
            "",
            "OTOMATİK SİNYALLER",
            f"Kapanan: {signal.get('closed', 0)} | Kazançlı: {signal.get('wins', 0)} | Kayıplı: {signal.get('losses', 0)}",
            f"Toplam kazanç: {_format_rr(signal.get('positive_r', 0))}",
            f"Toplam kayıp: {_format_rr(signal.get('negative_r', 0))}",
            f"Net sonuç: {_format_rr(signal.get('net_r', 0))}",
            f"Başarı: %{float(signal.get('winrate', 0) or 0):.1f} | PF: {float(signal.get('profit_factor', 0) or 0):.2f}",
            f"TP1/TP2/TP3: {signal.get('tp1', 0)}/{signal.get('tp2', 0)}/{signal.get('tp3', 0)} | SL: {signal.get('sl', 0)}",
            "",
            "MANUEL İŞLEMLER",
            f"Kapanan: {manual.get('total', 0)} | Kazançlı: {manual.get('wins', 0)} | Kayıplı: {manual.get('losses', 0)} | Açık: {manual.get('open', 0)}",
            f"Toplam kazanç: {_format_rr(manual.get('positive_r', 0))}",
            f"Toplam kayıp: {_format_rr(manual.get('negative_r', 0))}",
            f"Net sonuç: {_format_rr(manual.get('net_r', 0))}",
            f"Başarı: %{float(manual.get('winrate', 0) or 0):.1f} | PF: {float(manual.get('profit_factor', 0) or 0):.2f}",
            "",
            "R toplamlarıdır; TL/USDT tutarı değildir. Otomatik sinyal ve manuel kayıtlar ayrı hesaplanır.",
        ]
        basis = manual.get("performance_basis")
        if basis == "mixed":
            lines.append("Manuel kayıtların bir kısmında gerçek komisyon/slippage, bir kısmında yalnızca fiyat farkı kullanılmış.")
        elif basis == "gross_price_only":
            lines.append("Manuel sonuçlar komisyon ve slippage düşülmeden hesaplanmış.")
        if int(signal.get("closed", 0) or 0) < 20:
            lines.append("Otomatik sinyal örneklemi 20 kapanan işlemin altında.")
        try:
            evidence = self.runtime.strategy_performance()
        except Exception as exc:
            self.logger.warning("Strategy replay summary unavailable | type=%s", type(exc).__name__)
            evidence = None
        lines.extend(["", "ÖRNEKLEM DIŞI STRATEJİ REPLAY"])
        shown = False
        if isinstance(evidence, dict):
            from strategy_performance import DEFAULT_GATES
            for strategy, label in TRADE_STRATEGY_LABELS.items():
                sample = evidence.get(strategy) or {}
                count = sample.get("oos_trades") or 0
                if not count:
                    continue
                shown = True
                details = [f"{label} · {count} işlem", f"ortalama net {_format_rr(sample.get('oos_expectancy_r'))}"]
                if (profit_factor := sample.get("oos_profit_factor")) is not None:
                    details.append("PF kayıp yok" if profit_factor == 999.0 else f"PF {profit_factor:.2f}")
                if (drawdown := sample.get("oos_drawdown_r")) is not None:
                    details.append(f"azami düşüş {drawdown:.2f}R")
                if (stop_rate := sample.get("oos_stop_before_tp1_pct")) is not None:
                    details.append(f"TP1 öncesi stop %{stop_rate:.1f}")
                if count < DEFAULT_GATES["min_oos_trades"]:
                    details.append("örneklem küçük")
                lines.append(" · ".join(details))
        if not shown:
            lines.append("Bu sürüm için kayıtlı örneklem dışı replay sonucu yok.")
        return "\n".join(lines)

    def handle_statistics(self) -> str:
        """Show only live setup generators in trade counters."""
        status = self.runtime.scan_status()
        telemetry = status.get("strategy_telemetry") or {}
        rows = telemetry.get("per_strategy") or {}
        specialists = telemetry.get("smc_advisory") or {}
        live = "smc_advisory" in telemetry
        if not live:
            specialists = telemetry.get("specialists") or {}
        lines = [
            "ATLAS | TEK SETUP ÜRETİCİSİ: SMC" if live else "ATLAS | 5 STRATEJİ + 2 ANALİZ UZMANI",
            "",
            f"Analiz: {telemetry.get('analyses', 0)}",
            f"Ham setup: {telemetry.get('raw_setups_generated', 0)}",
            "",
            "İŞLEM STRATEJİLERİ",
        ]
        for key, label in ({"smc": "SMC"} if live else TRADE_STRATEGY_LABELS).items():
            item = rows.get(key) or {}
            no_setup = sum(int(item.get(k, 0) or 0) for k in (
                "no_setup", "condition_not_met", "missing_data",
                "insufficient_history", "errors", "other_no_setup",
            ))
            lines.append(
                f"{label.upper()}: {item.get('setups', 0)} setup | "
                f"{item.get('passed', 0)} geçti | {item.get('rejected', 0)} elendi | "
                f"{no_setup} setup yok"
            )
            lines.extend(_motor_wait_lines(item))
            for reason in (item.get("top_reasons") or [])[:1]:
                lines.append(f"  {reason['count']} kez · {reason['reason']}")
        lines.extend(["", "ANALİZ UZMANLARI (setup üretmez)"])
        for key, label in (SMC_ADVISORY_MODELS if live else SPECIALIST_LABELS).items():
            item = specialists.get(key) or {}
            lines.append(f"{label.upper()}: {item.get('last_state') or 'HENÜZ ÖLÇÜLMEDİ'} | analiz={item.get('analyses', 0)}")
        lines.extend([
            "", "ORTAK FİLTRE",
            f"Geçen: {telemetry.get('common_filter_passed', 0)}",
            f"Elenen: {telemetry.get('common_filter_rejected', 0)}",
            "Not: Uzman verisi işlem kararı değildir; nihai seçim tek karar motorundadır.",
        ])
        reasons = telemetry.get("rejection_reasons") or {}
        for reason, count in sorted(reasons.items(), key=lambda pair: -pair[1])[:3]:
            lines.append(f"{count} kez · {reason}")
        preflight = telemetry.get("market_preflight_rejections") or {}
        if preflight:
            lines.append("")
            lines.append("MARKET CANLI GİRİŞ KONTROLÜ")
            for reason, count in sorted(preflight.items(), key=lambda pair: -pair[1])[:5]:
                lines.append(f"{count} kez · {reason}")
            lines.append("Bu retler strateji filtresinden sonra oluşur; havuza girmez.")
        lines.extend(_killzone_model_counts(telemetry))
        return "\n".join(lines)

    def handle_learning(self) -> str:
        """Show only the learning engine's input and validation state."""
        learning = self.runtime.learning_panel()
        required = learning.get("oos_required")
        requirement = "zorunlu" if required is True else "isteğe bağlı" if required is False else "bilinmiyor"
        oos_records = learning.get("oos_records")
        oos_minimum = learning.get("oos_min_samples")
        passed = learning.get("oos_passed_buckets")
        delta = learning.get("last_analysis_score_delta")
        symbol = (learning.get("last_analysis_symbol") or "").removesuffix(":USDT")
        score_detail = f"{symbol} · {delta:+g} puan" if symbol and delta is not None else "veri yok"
        validation_detail = f"{oos_records} kayıt · Grup başına en az {oos_minimum}" if oos_records is not None else "henüz hesaplanmadı"
        shadow = []
        if Config.SEYIR_V2_SHADOW:
            from pusula.seyir_audit import panel
            try:
                shadow = panel(get_opportunity_pool().tracking.iter_tracked(self.chat_id))
            except Exception as exc:
                self.logger.warning("Shadow audit unavailable | %s", type(exc).__name__)
        return "\n".join([
            "ATLAS | ÖĞRENME MOTORU",
            "",
            f"Kaynak: {learning.get('source') or 'Henüz veri yok'}",
            f"Öğrenmeye alınan kayıt: {learning.get('records_fed', 0)}",
            f"Kapanan manuel işlem: {learning.get('closed_manual_trades', 0)}",
            f"Setup grubu (tam eşleşme): {learning.get('matched_setups', 0)}",
            f"Tarihsel edge: {learning.get('historical_edge', '—')}",
            f"Güvenilirlik: {learning.get('reliability', '—')}",
            f"Son analizde öğrenme düzeltmesi · {score_detail}",
            f"Ayrı veriyle doğrulama · {requirement}",
            f"Doğrulama örneklemi · {validation_detail}",
            f"Doğrulamayı geçen grup (tüm eşleşme düzeyleri) · {passed if passed is not None else '—'}",
            "",
            *shadow,
            "Öğrenme çıktısı tek başına işlem sinyali veya kârlılık garantisi değildir.",
        ])

    @staticmethod
    def _format_uptime(seconds: float) -> str:
        seconds = max(0.0, float(seconds or 0.0))
        if seconds < 60:
            return f"{seconds:.0f} sn"
        minutes = seconds / 60
        if minutes < 60:
            return f"{minutes:.1f} dk"
        hours = minutes / 60
        if hours < 24:
            return f"{hours:.1f} sa"
        days = hours / 24
        return f"{days:.1f} gün"

    def handle_status(self) -> str:
        """Show bot connectivity and Atlas service state, not host resource details."""
        snap = self.runtime.snapshot()
        scanner = snap.get("scanner") or {}
        tg = self.runtime.telegram_status()
        status = str(scanner.get("status") or "UNKNOWN").upper()
        service = "ÇALIŞIYOR" if tg.get("service_running") else "DURDU"
        polling = "AÇIK" if tg.get("polling_enabled") else "KAPALI"
        uptime = self._format_uptime(
            max(0, int(time.time() * 1000 - int(scanner.get("started_at") or 0)) / 1000)
            if scanner.get("started_at") else 0
        )
        bot = self._bot_info_cache or {}
        generation = (snap.get("scan_queue") or {}).get("generation", scanner.get("cycle", 0))
        return "\n".join([
            "ATLAS | SERVİS DURUMU",
            "",
            f"Bot: {bot.get('first_name', 'Atlas')} (@{bot.get('username', '?')})",
            f"Servis: {service} | Telegram polling: {polling}",
            f"Tarama: {status} | Döngü: {generation}",
            f"İşlenen: {scanner.get('processed', 0)} | Başarılı: {scanner.get('success', 0)} | Hatalı: {scanner.get('failed', 0)}",
            f"Çalışma süresi: {uptime}",
            "",
            f"Teslimi doğrulanamayan bildirim: {get_opportunity_pool().tracking.unconfirmed_notifications(self.chat_id)}",
            "Kuyruk ayrıntısı: /taramadurum",
            "Sunucu kaynakları: /sistem",
        ])

    def handle_system(self) -> str:
        """Show host resource usage; service connectivity belongs to /durum."""
        import os
        import shutil
        import resource
        import threading
        try:
            import psutil
        except ImportError:
            total_pages = os.sysconf("SC_PHYS_PAGES")
            page_size = os.sysconf("SC_PAGE_SIZE")
            total_ram = total_pages * page_size
            available_pages = os.sysconf("SC_AVPHYS_PAGES")
            available_ram = available_pages * page_size
            disk = shutil.disk_usage("/")
            load_avg = os.getloadavg() if hasattr(os, "getloadavg") else (0, 0, 0)
            usage = resource.getrusage(resource.RUSAGE_SELF)
            return "\n".join([
                "ATLAS | SİSTEM KAYNAKLARI",
                "",
                f"CPU: {os.cpu_count() or 0} çekirdek | Load: {load_avg[0]:.2f}/{load_avg[1]:.2f}/{load_avg[2]:.2f}",
                f"RAM: {total_ram / 1024**3:.1f} GB | Boş: {available_ram / 1024**3:.1f} GB",
                f"Disk: {disk.total / 1024**3:.1f} GB | Boş: {disk.free / 1024**3:.1f} GB",
                f"Atlas tepe belleği: {usage.ru_maxrss / 1024:.1f} MB | Thread: {threading.active_count()}",
                "Anlık CPU/RAM yüzdeleri gösterilemiyor (psutil kurulu değil).",
            ])
        cpu_count = psutil.cpu_count()
        cpu_percent = psutil.cpu_percent(interval=0.5)
        mem = psutil.virtual_memory()
        disk = psutil.disk_usage("/")
        load_avg = os.getloadavg() if hasattr(os, "getloadavg") else (0, 0, 0)
        process = psutil.Process()
        p_mem = process.memory_info().rss / 1024 / 1024
        p_cpu = process.cpu_percent(interval=0.1)
        return "\n".join([
            "ATLAS | SİSTEM KAYNAKLARI",
            "",
            f"CPU: {cpu_count} çekirdek | Kullanım: %{cpu_percent:.1f} | Load: {load_avg[0]:.2f}/{load_avg[1]:.2f}/{load_avg[2]:.2f}",
            f"RAM: {mem.total / 1024**3:.1f} GB | Kullanım: %{mem.percent:.1f} | Boş: {mem.available / 1024**3:.1f} GB",
            f"Disk: {disk.total / 1024**3:.1f} GB | Kullanım: %{disk.percent:.1f} | Boş: {disk.free / 1024**3:.1f} GB",
            f"Atlas süreci: {p_mem:.1f} MB | CPU: %{p_cpu:.1f} | Thread: {process.num_threads()}",
        ])

def create_telegram_command_service(runtime, logger=None):
    """Build the opt-in command service from environment configuration."""
    enabled = os.getenv("ATLAS_TELEGRAM_COMMANDS_ENABLED", "0").strip().lower() in {
        "1", "true", "yes", "on"
    }
    if not enabled:
        return None
    token = os.getenv("ATLAS_TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("ATLAS_TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        raise RuntimeError(
            "ATLAS_TELEGRAM_COMMANDS_ENABLED=1 requires "
            "ATLAS_TELEGRAM_BOT_TOKEN and ATLAS_TELEGRAM_CHAT_ID"
        )
    return TelegramCommandService(runtime, token, chat_id, logger=logger)
