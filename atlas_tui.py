"""Single-screen, command-driven terminal UI. No chatbot and no Telegram."""

from __future__ import annotations

import math
import os
import re
import threading
import time
import traceback
from collections import deque

from textual.app import App, ComposeResult
from textual.containers import Grid, Vertical
from textual.widgets import Footer, Header, Input, RichLog, Static
from rich import box
from rich.console import Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from strategy_catalog import TRADE_STRATEGY_LABELS, SPECIALIST_LABELS
from data_engine import exchange
from universe_engine import select_symbols
from utils.signal_card import build_signal_card, build_selected_strategy_card, format_card_text


_SYMBOL_INPUT_RE = re.compile(r"[A-Z0-9]{2,24}(?:/USDT(?::USDT)?)?\Z")
_BEST_TRADE_COMMANDS = {"işlem ver", "islem ver", "en iyi işlem", "en iyi islem", "best", "best trade"}
DEFAULT_SCAN_LIMIT = 30
DEFAULT_RANK_SCAN_LIMIT = 50
MAX_SCAN_LIMIT = 50


def _configured_scan_limit(default=DEFAULT_SCAN_LIMIT):
    raw = os.getenv("ATLAS_SCAN_LIMIT", str(default)).strip().lower()
    if raw in {"all", "tümü", "tumu", "0"}:
        return None
    return _normalize_scan_limit(raw, default=default, maximum=MAX_SCAN_LIMIT)


def _parse_scan_command(value: str):
    """Return (scan_limit, result_limit) for supported market scan commands."""
    normalized = " ".join(str(value or "").strip().lower().split())
    if normalized in _BEST_TRADE_COMMANDS:
        return _configured_scan_limit(), 1
    if normalized in {"tüm piyasa", "tum piyasa", "tüm piyasayı tara", "tum piyasayi tara",
                      "tüm piyasayı analiz et", "tum piyasayi analiz et", "full scan", "scan all"}:
        return None, 5
    match = re.fullmatch(r"(?:en iyi )?(\d+)\s+(?:tane\s+)?(?:işlem|islem)(?:i|leri)?(?:\s+ver)?", normalized)
    if match:
        count = _normalize_scan_limit(match.group(1), default=1, maximum=20)
        return _configured_scan_limit(default=DEFAULT_RANK_SCAN_LIMIT), count
    # Short Telegram/terminal aliases: "20 tara", "30 tara".
    match = re.fullmatch(r"(\d+)\s+tara", normalized)
    if match:
        count = _normalize_scan_limit(match.group(1), default=DEFAULT_SCAN_LIMIT, maximum=MAX_SCAN_LIMIT)
        return count, 5
    match = re.fullmatch(r"(\d+)\s+(?:tane\s+)?(?:(?:coin|piyasa|sembol)\s+)?(?:analiz et|tara)", normalized)
    if match:
        count = _normalize_scan_limit(match.group(1), default=DEFAULT_SCAN_LIMIT, maximum=MAX_SCAN_LIMIT)
        return count, 5
    match = re.fullmatch(r"(?:ilk )?(\d+)\s+(?:piyasa|coin)(?:yı|yi)?\s+tara", normalized)
    if match:
        count = _normalize_scan_limit(match.group(1), default=DEFAULT_SCAN_LIMIT, maximum=MAX_SCAN_LIMIT)
        return count, 5
    return None


def _normalize_scan_limit(value, default=DEFAULT_SCAN_LIMIT, maximum=MAX_SCAN_LIMIT):
    try:
        limit = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if limit <= 0:
        return default
    return min(limit, maximum)


def _finite_number(value):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _is_symbol_input(value: str) -> bool:
    """Accept a plain coin ticker or an explicit USDT perpetual symbol."""
    return bool(_SYMBOL_INPUT_RE.fullmatch(str(value or "").strip().upper()))


def _is_report_command(value: str) -> bool:
    return str(value or "").strip().lower() in {"performans", "istatistik", "öğrenme", "ogrenme", "öğrenme durumu", "ogrenme durumu"}


def _parse_liquidity_command(value: str):
    normalized = " ".join(str(value or "").strip().upper().split())
    if normalized in {"LİKİDİTE", "LIKIDITE"}:
        return None
    for prefix in ("LİKİDİTE ", "LIKIDITE "):
        if normalized.startswith(prefix):
            symbol = normalized[len(prefix):].strip()
            return symbol if _is_symbol_input(symbol) else False
    return False


def _parse_prova_command(value: str):
    parts = str(value or "").strip().split()
    if not parts or parts[0].lower() not in {"prova", "/prova"}:
        return False
    if len(parts) == 1:
        return None
    return parts[1].upper() if len(parts) == 2 and _is_symbol_input(parts[1]) else False


def _is_supported_input(value: str) -> bool:
    """Recognize supported commands before treating input as a coin ticker."""
    return (
        _parse_scan_command(value) is not None
        or _is_report_command(value)
        or _parse_prova_command(value) is not False
        or _parse_liquidity_command(value) is not False
        or _is_symbol_input(value)
    )


_FEED_LABELS_TR = {
    "15m": "Mumlar 15m",
    "1h": "Mumlar 1h",
    "4h": "Mumlar 4h",
    "1d": "Mumlar 1d",
    "1w": "Mumlar 1w",
    "current_price": "Güncel fiyat",
    "orderbook": "Orderbook",
    "orderbook_timestamp_ms": "Orderbook zamanı",
    "recent_trades": "Recent trades",
    "recent_trades_timestamp_ms": "İşlem zamanı",
    "trade_flow_history": "CVD geçmişi",
    "liquidation_events": "Likidasyon olayları",
    "open_interest": "Open Interest",
    "open_interest_timestamps_ms": "OI zaman damgaları",
    "funding_rate": "Funding",
    "funding_rate_timestamps_ms": "Funding zaman damgaları",
    "correlation_universe": "Korelasyon evreni",
    "sector_peer_universe": "Sektör evreni",
    "smt_universe": "SMT evreni",
    "smc_specialist_result": "SMC uzman sonucu",
}

_SOURCE_LABELS_TR = {
    "ohlcv": "Mumlar",
    "orderbook": "Orderbook",
    "trades": "Recent trades",
    "cvd": "CVD",
    "liquidations": "Likidasyon",
    "open_interest": "Open Interest",
    "funding": "Funding",
}

_FILTER_RESULT_LABELS_TR = {
    "PASSED": "ortak filtre: geçti",
    "REJECTED": "ortak filtre: reddedildi",
    "NOT_REACHED": "ortak filtre: erişilmedi",
}


def _add_data_usage_section(lines, report):
    """Strateji başına veri kullanım bölümünü ekler (gözlemsel, salt okunur).

    Rapor yalnızca stratejinin gerçekten okuduğu girdileri ve paylaşılan
    kaynak durumlarını gösterir; okunmayan veri türleri hiç listelenmez ve
    asla kullanılmış gibi görünmez. Bu bölüm karar mantığını etkilemez.
    """
    rows = report.get("data_usage")
    if not isinstance(rows, list) or not rows:
        return
    lines.extend(["", "VERİ KULLANIM RAPORU"])
    summary_source = next(
        (source.get("source") for row in rows if isinstance(row, dict)
         for source in (row.get("shared_source_status") or {}).values()
         if isinstance(source, dict) and source.get("source")),
        None,
    )
    if summary_source:
        lines.append(f"Mikroyapı kaynak özeti: {summary_source}")
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = row.get("strategy") or row.get("strategy_id") or "UNKNOWN"
        setup_state = "üretildi" if row.get("setup_produced") else "üretmedi"
        filter_text = _FILTER_RESULT_LABELS_TR.get(
            str(row.get("common_filter_result") or "").upper(),
            "ortak filtre: bilinmiyor",
        )
        lines.append(f"▸ {name} — setup {setup_state} | {filter_text}")
        for source_name, source in (row.get("shared_source_status") or {}).items():
            if not isinstance(source, dict):
                continue
            label = _SOURCE_LABELS_TR.get(source_name, source_name)
            parts = [f"{source.get('state') or 'UNKNOWN'}"]
            if source.get("source"):
                parts.append(f"kaynak: {source['source']}")
            if source.get("timestamp_ms") is not None:
                parts.append(f"zaman: {source['timestamp_ms']}")
            lines.append(f"  {label}: {' | '.join(parts)}")
        for field, status in (row.get("generator_inputs") or {}).items():
            label = _FEED_LABELS_TR.get(field, field)
            lines.append(f"  {label}: {status}")
        for reason in row.get("filter_reasons") or []:
            lines.append(f"  filtre: {reason}")
        if row.get("missing_reason"):
            lines.append(f"  eksik/koşul nedeni: {row['missing_reason']}")


def _best_symbols(limit=DEFAULT_SCAN_LIMIT):
    # Even 'scan all' means the top 50 liquid perpetual contracts.
    limit = MAX_SCAN_LIMIT if limit is None else _normalize_scan_limit(limit)
    markets = exchange.load_markets()
    symbols, _ = select_symbols(
        markets=markets,
        suffix="/USDT:USDT",
        require_active=True,
        require_swap=True,
        require_crypto=True,
        max_symbols=0,
    )
    tickers = exchange.fetch_tickers(symbols)
    ranked = []
    for symbol in symbols:
        ticker = (tickers or {}).get(symbol) or {}
        quote_volume = ticker.get("quoteVolume")
        quote_volume = _finite_number(quote_volume or 0)
        if quote_volume is not None and quote_volume > 0:
            ranked.append((quote_volume, symbol))
    ranked.sort(reverse=True)
    selected = ranked if limit is None else ranked[:limit]
    return [symbol for _, symbol in selected]


class AtlasTUIApp(App):
    """One screen, one command input, output shown locally only."""

    TITLE = "ATLAS"
    SUB_TITLE = "5 trade strategies + 2 specialists | local-only | no AI"

    CSS = """
    Screen { background: #05080d; color: #dce6ef; }
    Header { background: #101820; color: #dce6ef; }
    Footer { background: #101820; color: #9eb4ca; }
    #main { height: 1fr; padding: 0 1; }
    #brand { height: 3; }
    #market { height: 5; margin-top: 1; }
    #dashboard {
        height: 1fr;
        margin-top: 1;
        grid-size: 3 2;
        grid-columns: 1fr 2fr 1fr;
        grid-rows: 1fr 1fr;
        grid-gutter: 1 1;
    }
    #dashboard.compact {
        grid-size: 1 6;
        grid-columns: 1fr;
        grid-rows: auto;
        height: auto;
    }
    #dashboard.compact > Static { height: 14; }
    #dashboard.compact > #chart { height: 26; min-height: 26; }
    #dashboard.compact > RichLog { height: 14; }
    #motors, #chart, #details, #pipeline, #events, #output {
        height: 1fr;
        border: round #34495a;
        background: #080e14;
        padding: 0 1;
    }
    #chart { border: round #1c7652; }
    #motors { border: round #286b53; }
    #details { border: round #53677c; }
    #pipeline { border: round #395d88; }
    #events { border: round #46535f; }
    #output { overflow-y: auto; }
    #status { height: 1; color: #65d7ff; text-style: bold; margin-top: 1; }
    #command {
        dock: bottom; height: 3; margin: 1 0 0 0;
        border: round #55c8ff; background: #101c2b;
    }
    #command:focus { border: round #a0e3ff; }
    """

    BINDINGS = [
        ("ctrl+c", "quit", "Çıkış"),
        ("escape", "clear_command", "Komutu temizle"),
        ("pageup", "scroll_output_up", "Yukarı"),
        ("pagedown", "scroll_output_down", "Aşağı"),
        ("ctrl+u", "scroll_output_up", "Yukarı"),
        ("ctrl+d", "scroll_output_down", "Aşağı"),
    ]

    def __init__(self, runtime, initial_symbol=None):
        super().__init__()
        self.runtime = runtime
        self.initial_symbol = initial_symbol
        self._busy = False

    def compose(self) -> ComposeResult:
        yield Header()
        with Vertical(id="main"):
            yield Static(
                Panel(
                    Text("ATLAS  /  LIVE MARKET & STRATEGY TERMINAL", style="bold bright_cyan"),
                    subtitle="GATE.IO PUBLIC DATA  •  5 TRADE STRATEGIES  •  2 SPECIALISTS  •  ONE DECISION",
                    border_style="bright_cyan",
                    box=box.DOUBLE,
                    padding=(0, 1),
                ),
                id="brand",
            )
            yield Static(self._market_renderable(None), id="market")
            with Grid(id="dashboard"):
                yield Static(self._motors_renderable("STANDBY"), id="motors")
                yield Static(self._chart_renderable([]), id="chart")
                yield Static(self._details_renderable(None), id="details")
                yield Static(self._pipeline_renderable("READY"), id="pipeline")
                yield RichLog(id="output", wrap=True, markup=False, auto_scroll=True, max_lines=3000)
                yield RichLog(id="events", wrap=True, markup=False, auto_scroll=True, max_lines=120)
            yield Static("● CONNECTING TO GATE.IO PUBLIC MARKET DATA", id="status")
            yield Input(placeholder="Coin / command  •  Enter to analyze", id="command")
        yield Footer()

    @staticmethod
    def _market_renderable(data):
        table = Table(box=box.SIMPLE, expand=True, show_header=True, pad_edge=False)
        table.add_column("MARKET", style="bold white")
        table.add_column("LAST", justify="right")
        table.add_column("24H", justify="right")
        for symbol in ("BTC/USDT:USDT", "ETH/USDT:USDT"):
            ticker = (data or {}).get(symbol) or {}
            last = ticker.get("last")
            change = ticker.get("percentage")
            last_text = f"{last:,.2f}" if isinstance(last, (int, float)) else "—"
            change_text = f"{change:+.2f}%" if isinstance(change, (int, float)) else "—"
            style = "green" if isinstance(change, (int, float)) and change >= 0 else "red"
            table.add_row(symbol.split("/")[0], last_text, Text(change_text, style=style))
        return Panel(table, title="[bold bright_cyan]LIVE MARKET WATCH[/bold bright_cyan]",
                     subtitle="Refresh: 5s  |  Gate.io", border_style="cyan", box=box.ROUNDED)

    @staticmethod
    def _motors_renderable(state):
        """Overall analysis-cycle state, never fictional per-engine progress."""
        table = Table(box=box.SIMPLE, expand=True, show_header=False, pad_edge=False)
        table.add_column("ENGINE", ratio=4)
        table.add_column("LED", justify="right", ratio=2)
        cycle_label = (
            "[bold yellow]● CYCLE[/bold yellow]" if state == "RUNNING"
            else "[bright_cyan]● DONE[/bright_cyan]" if state == "DONE"
            else "[dim]○ IDLE[/dim]"
        )
        for name in TRADE_STRATEGY_LABELS.values():
            table.add_row(name, cycle_label)
        for name in SPECIALIST_LABELS.values():
            table.add_row(name + " [dim](evidence)[/dim]", "[dim]◇ READ ONLY[/dim]")
        return Panel(
            table,
            title="[bold bright_green]5 SETUP ENGINES + 2 SPECIALISTS[/bold bright_green]",
            subtitle="LED = overall analysis cycle, not individual motor execution",
            border_style="green", box=box.ROUNDED,
        )

    @staticmethod
    def _pipeline_renderable(state):
        active = state == "RUNNING"
        color = "bright_green" if active else "bright_cyan"
        return Panel(
            Group(
                Text("01  SHARED MARKET + SPECIALIST EVIDENCE", style=f"bold {color}"),
                Text("             ↓", style="dim"),
                Text("02  FIVE TRADE SETUP GENERATORS", style=f"bold {color}"),
                Text("             ↓", style="dim"),
                Text("03  SHARED FILTER / RISK GATE", style="bold yellow"),
                Text("             ↓", style="dim"),
                Text("04  SINGLE FINAL SELECTOR", style="bold bright_magenta"),
                Text("             ↓", style="dim"),
                Text("05  EXECUTABLE SETUP / NO TRADE", style="bold white"),
            ),
            title="[bold bright_blue]DECISION PIPELINE[/bold bright_blue]",
            border_style="blue", box=box.ROUNDED,
        )

    @staticmethod
    def _details_renderable(data):
        data = data or {}
        rows = [
            ("SYMBOL", data.get("symbol", "BTC/USDT")),
            ("TIMEFRAME", "5m"),
            ("LAST", data.get("last", "—")),
            ("24H CHANGE", data.get("change", "—")),
            ("HIGH / LOW", data.get("range", "—")),
            ("VOLUME", data.get("volume", "—")),
        ]
        table = Table(box=box.SIMPLE, expand=True, show_header=False)
        table.add_column("FIELD", style="dim")
        table.add_column("VALUE", justify="right", style="bold white")
        for key, value in rows:
            table.add_row(key, str(value))
        return Panel(table, title="[bold]MARKET DETAILS[/bold]", border_style="bright_black")

    @staticmethod
    def _chart_renderable(ohlcv, symbol="BTC/USDT:USDT", max_bars=30, plot_height=16):
        header = Text(
            f"LIVE CANDLES  |  {symbol}  |  5m",
            style="bold bright_green",
        )
        if not ohlcv:
            return Group(
                header,
                Text("Waiting for live OHLCV candles…", style="dim"),
            )

        max_bars = max(8, min(int(max_bars), 48))
        candles = ohlcv[-max_bars:]
        lows = [float(row[3]) for row in candles]
        highs = [float(row[2]) for row in candles]
        low, high = min(lows), max(highs)
        span = max(high - low, 1e-12)
        height = max(7, min(int(plot_height), 32))
        # Two terminal columns per candle make the plot use the chart frame width.
        grid = [[" " for _ in candles for _ in range(2)] for _ in range(height)]

        for x, row in enumerate(candles):
            opened, top, bottom, close = map(float, (row[1], row[2], row[3], row[4]))
            y_high = max(0, min(height - 1, int((high - top) / span * (height - 1))))
            y_low = max(0, min(height - 1, int((high - bottom) / span * (height - 1))))
            y_open = max(0, min(height - 1, int((high - opened) / span * (height - 1))))
            y_close = max(0, min(height - 1, int((high - close) / span * (height - 1))))
            bullish = close >= opened
            wick_style = "green" if bullish else "red"
            body_style = "bold bright_green" if bullish else "bold bright_red"
            left = x * 2
            for y in range(min(y_high, y_low), max(y_high, y_low) + 1):
                grid[y][left] = ("│", wick_style)
                grid[y][left + 1] = ("│", wick_style)
            for y in range(min(y_open, y_close), max(y_open, y_close) + 1):
                grid[y][left] = ("█", body_style)
                grid[y][left + 1] = ("█", body_style)

        lines = []
        for row in grid:
            line = Text()
            for cell in row:
                if isinstance(cell, tuple):
                    line.append(cell[0], style=cell[1])
                else:
                    line.append(cell)
            lines.append(line)

        max_volume = max(float(row[5]) for row in candles) or 1.0
        volume = Text("VOL ", style="dim")
        volume_chars = "▁▂▃▄▅▆▇█"
        for row in candles:
            level = min(7, int(float(row[5]) / max_volume * 7))
            volume.append(volume_chars[level] * 2, style="bright_cyan")

        last = candles[-1]
        footer = Text(
            f"O {float(last[1]):,.4f}  H {float(last[2]):,.4f}  "
            f"L {float(last[3]):,.4f}  C {float(last[4]):,.4f}",
            style="bold white",
        )
        return Group(
            header,
            Text(f"HIGH {high:,.4f}                                      LOW {low:,.4f}", style="dim"),
            *lines,
            volume,
            footer,
        )

    def on_mount(self) -> None:
        self._active_symbol = "BTC/USDT:USDT"
        self._market_refresh_busy = False
        self._code_frames = deque([
            "atlas.engine.dispatch(symbol, timeframe='5m')",
            "strategy_lab.generate_candidates(context)",
            "filter_gate.validate(setups, risk_profile)",
            "selector.rank(valid_candidates, net_rr=True)",
            "market_data.refresh(exchange='gateio')",
            "ohlcv = feed.fetch(symbol, limit=48)",
            "risk_engine.check(stop, targets, fees)",
            "decision = selector.single_best(candidates)",
            "smc_context.update(structure, liquidity, fvg)",
            "render.dashboard(market, candles, decision)",
            "for motor in strategy_engines: motor.evaluate()",
            "execution_model.validate(entry, stop, targets)",
        ])
        self._code_frame_index = 0
        self._set_status("GATE.IO PUBLIC FEED  |  CONNECTING")
        self._log_event("SYSTEM READY  |  Analysis trace will appear when a command starts.")
        self.set_interval(0.22, self._animate_code_panel)
        self.query_one("#command", Input).focus()
        self._on_resize()
        self.set_interval(5.0, self._request_market_refresh)
        self._request_market_refresh()
        if self.initial_symbol:
            self._start_command(self.initial_symbol)

    def on_resize(self, event) -> None:
        self._on_resize()

    def _on_resize(self) -> None:
        try:
            dashboard = self.query_one("#dashboard", Grid)
            if self.size.width < 105:
                dashboard.add_class("compact")
            else:
                dashboard.remove_class("compact")
        except Exception:
            pass

    def _log_event(self, message: str) -> None:
        try:
            self.query_one("#events", RichLog).write(message)
        except Exception:
            pass

    def _animate_code_panel(self) -> None:
        if not getattr(self, "_trace_active", False):
            return
        try:
            panel = self.query_one("#events", RichLog)
            line = self._code_frames[self._code_frame_index % len(self._code_frames)]
            self._code_frame_index += 1
            panel.write(Text(f">> {line}", style="green"))
        except Exception:
            pass

    def _request_market_refresh(self) -> None:
        if self._market_refresh_busy:
            return
        self._market_refresh_busy = True
        threading.Thread(target=self._fetch_market_snapshot, daemon=True).start()

    def _fetch_market_snapshot(self) -> None:
        try:
            tickers = {}
            for symbol in ("BTC/USDT:USDT", "ETH/USDT:USDT"):
                try:
                    tickers[symbol] = exchange.fetch_ticker(symbol)
                except Exception:
                    tickers[symbol] = {}
            selected = self._active_symbol
            candles = exchange.fetch_ohlcv(selected, timeframe="5m", limit=48) or []
            ticker = tickers.get(selected) or {}
            if not ticker:
                try:
                    ticker = exchange.fetch_ticker(selected) or {}
                except Exception:
                    ticker = {}
            payload = {"tickers": tickers, "selected_ticker": ticker, "candles": candles, "symbol": selected}
            self.call_from_thread(self._update_dashboard, payload)
        except Exception as exc:
            self.call_from_thread(self._set_status, f"MARKET FEED ERROR  |  {str(exc)[:100]}")
        finally:
            self._market_refresh_busy = False

    def _update_dashboard(self, payload: dict) -> None:
        tickers = payload.get("tickers") or {}
        ticker = payload.get("selected_ticker") or {}
        last = ticker.get("last")
        change = ticker.get("percentage")
        high = ticker.get("high")
        low = ticker.get("low")
        volume = ticker.get("quoteVolume")
        def fmt(value):
            return f"{value:,.4f}" if isinstance(value, (int, float)) else "—"
        detail = {
            "symbol": payload.get("symbol", self._active_symbol),
            "last": fmt(last),
            "change": f"{change:+.2f}%" if isinstance(change, (int, float)) else "—",
            "range": f"{fmt(high)} / {fmt(low)}",
            "volume": f"{volume:,.0f} USDT" if isinstance(volume, (int, float)) else "—",
        }
        self.query_one("#market", Static).update(self._market_renderable(tickers))
        chart_widget = self.query_one("#chart", Static)
        chart_width = max(16, chart_widget.size.width - 4)
        chart_height = max(10, chart_widget.size.height - 3)
        # Each candle occupies two terminal columns; use the available plot area.
        max_bars = max(8, min(48, chart_width // 2))
        plot_height = max(7, min(32, chart_height - 4))
        chart_widget.update(
            self._chart_renderable(
                payload.get("candles") or [],
                payload.get("symbol"),
                max_bars=max_bars,
                plot_height=plot_height,
            )
        )
        self.query_one("#details", Static).update(self._details_renderable(detail))
        if last is not None:
            self._set_status(f"GATE.IO LIVE  |  {payload.get('symbol')}  |  LAST {fmt(last)}  |  REFRESH 5s")
        else:
            self._set_status("GATE.IO FEED CONNECTED  |  SELECTED TICKER UNAVAILABLE")

    def on_input_submitted(self, event: Input.Submitted) -> None:
        command = event.value.strip()
        event.input.value = ""
        if command:
            self._start_command(command)

    def action_clear_command(self) -> None:
        self.query_one("#command", Input).value = ""

    def action_scroll_output_up(self) -> None:
        self.query_one("#output", RichLog).scroll_relative(y=-10, animate=False)

    def action_scroll_output_down(self) -> None:
        self.query_one("#output", RichLog).scroll_relative(y=10, animate=False)

    def _show(self, message) -> None:
        output = self.query_one("#output", RichLog)
        output.clear()
        output.write(
            Panel(
                Text(str(message), style="white"),
                title="[bold bright_cyan]FINAL DECISION / ATLAS RESULT[/bold bright_cyan]",
                border_style="bright_cyan",
                box=box.ROUNDED,
                padding=(1, 1),
            ),
            scroll_end=True,
        )

    def _set_status(self, message: str) -> None:
        self.query_one("#status", Static).update(
            Text(f"◆  {message}", style="bold bright_cyan")
        )

    def _start_command(self, command: str) -> None:
        if self._busy:
            self._show("Önce devam eden analiz bitsin.")
            return
        normalized = command.strip().lower()
        if normalized in {"yardım", "yardim", "help", "?"}:
            self._show(
                "KOMUTLAR\n"
                "TEK COIN\n"
                "• BTC / ETH / BRC — 5 strateji + 2 uzman, tek plan seç\n\n"
                "PIYASA TARAMA\n"
                "• işlem ver — 30 piyasayı tara, en iyi 1 kurulumu göster\n"
                "• 50 analiz et — 50 piyasayı tara, en iyi 5 kurulumu göster\n"
                "• 100 tara — 100 piyasayı tara, en iyi 5 kurulumu göster\n"
                "• en iyi 5 işlem — 100 piyasadan en iyi 5 kurulumu göster\n"
                "• tüm piyasayı tara — tüm uygun USDT perpetual piyasalarını tara\n"
                "• en iyi 10 işlem — 100 piyasadan en iyi 10 kurulumu göster\n\n"
                "Sayısal tarama en fazla 500 piyasa; tüm piyasa taraması uzun sürebilir.\n"
                "PERFORMANS / ANALİZ\n"
                "• performans — sinyal ve manuel işlem sonuçlarını ayrı göster\n"
                "• öğrenme — geçmiş işlem öğrenme verisini göster\n"
                "• prova veya prova ADA — havuzdaki limit planlarının çıkışlarını karşılaştır\n"
                "• likidite BTC — BSL/SSL, EQH/EQL ve sweep haritası\n\n"
                "Atlas emir göndermez. Sıralama puanı kazanma olasılığı değildir.\n"
                "Çıktıda gezinme: PageUp / PageDown veya Ctrl+U / Ctrl+D.\n"
                "• çıkış — Atlas'ı kapat"
            )
            return
        if normalized in {"çıkış", "cikis", "exit", "quit"}:
            self.exit()
            return
        if not _is_supported_input(command):
            self._show(
                "KOMUT TANINMADI\n\n"
                "Örnek: BTC | 50 analiz et | en iyi 5 işlem | tüm piyasayı tara | yardım"
            )
            return
        self._busy = True
        self.query_one("#events", RichLog).clear()
        self._code_frame_index = 0
        self._log_event(f"ANALYSIS TRACE STARTED  |  {command.upper()}")
        is_prova = _parse_prova_command(command) is not False
        self._motor_cycle_active = not _is_report_command(command) and not is_prova
        self._trace_active = self._motor_cycle_active
        if not is_prova and _is_symbol_input(command):
            symbol = command.strip().upper()
            self._active_symbol = symbol if "/" in symbol else f"{symbol}/USDT:USDT"
            self.query_one("#chart", Static).update(self._chart_renderable([], self._active_symbol))
            self.query_one("#events", RichLog).clear()
            self._code_frame_index = 0
            self._log_event(f"ANALYSIS TRACE STARTED  |  {self._active_symbol}")
            self._log_event(f"ANALYSIS START  |  {self._active_symbol}")
            self._request_market_refresh()
        elif _parse_scan_command(command) is not None:
            self._log_event(f"MARKET SCAN START  |  {command.upper()}")
        if self._motor_cycle_active:
            self.query_one("#motors", Static).update(self._motors_renderable("RUNNING"))
            self.query_one("#pipeline", Static).update(self._pipeline_renderable("RUNNING"))
        self._show("PROVA · Havuz planları kontrol ediliyor…" if is_prova else
                   f"{command.upper()}\nAnaliz ediliyor…\nVeri kaynağına bağlanılıyor.")
        threading.Thread(target=self._run_command, args=(command,), daemon=True).start()

    def _run_command(self, command: str) -> None:
        try:
            lowered = command.strip().lower()
            scan_request = _parse_scan_command(lowered)
            liquidity_symbol = _parse_liquidity_command(command)
            prova_symbol = _parse_prova_command(command)
            if prova_symbol is not False:
                from pusula.prova_gate import observe, shortlist
                pool = self.runtime._opportunity_pool()
                if prova_symbol is None:
                    result_text = shortlist(pool)
                else:
                    result_text = observe(pool, self.runtime.normalize_symbol(prova_symbol))
            elif _is_report_command(command):
                result_text = self._format_performance(command)
            elif liquidity_symbol is not False:
                symbol = liquidity_symbol or self.runtime.current_symbol()
                if not symbol:
                    result_text = "KULLANIM: likidite BTC"
                else:
                    outcome = self.runtime.analyze_symbol(symbol, force_refresh=True, track_signal=False)
                    result_text = self._format_liquidity(outcome) if outcome.get("ok") else f"{symbol} likidite analizi yapılamadı: {outcome.get('error')}"
            elif scan_request is not None:
                result_text = self._find_best_trade(*scan_request)
            else:
                outcome = self.runtime.analyze_symbol(command, force_refresh=True, track_signal=True)
                if not outcome.get("ok"):
                    result_text = (
                        f"{command.upper()} ANALİZ EDİLEMEDİ\n\n"
                        f"Neden: {outcome.get('error', 'bilinmeyen hata')}\n"
                        "Sembolün USDT perpetual piyasasında bulunduğunu kontrol et."
                    )
                else:
                    strategy_report = (outcome.get("result") or {}).get("strategy_lab")
                    if isinstance(strategy_report, dict):
                        result_text = self._format_strategy_report(outcome)
                    else:
                        card = build_signal_card(outcome["result"])
                        action = str(card.get("decision_action") or "").upper()
                        direction = card.get("direction") in {"LONG", "SHORT"}
                        entry_type = str(card.get("entry_type") or "").upper()
                        has_levels = bool(card.get("entry")) and bool(card.get("stop_loss")) and len(card.get("tp_levels") or []) >= 1
                        market_signal = action in {"EXECUTE", "EXECUTE_WITH_CAUTION"} and direction and entry_type == "MARKET" and has_levels
                        limit_signal = action in {"EXECUTE", "EXECUTE_WITH_CAUTION"} and entry_type == "LIMIT" and direction and has_levels
                        if market_signal or limit_signal:
                            result_text = format_card_text(card)
                        else:
                            result_text = "Şu an girilebilir MARKET/LIMIT sinyali yok."
                        result_text += f"\n\nAnaliz süresi: {outcome.get('elapsed_ms', 0) / 1000:.1f} sn"
            self.call_from_thread(self._finish, result_text)
        except Exception:
            self.call_from_thread(self._finish, traceback.format_exc())


    def _format_strategy_report(self, outcome: dict) -> str:
        result = outcome.get("result") or {}
        report = result.get("strategy_lab") or {}
        regime = report.get("regime") or {}
        trace = result.get("trace_id") or report.get("trace_id")
        lines = [
            f"5 STRATEJİ + 2 UZMAN ANALİZİ | {result.get('symbol') or outcome.get('symbol') or 'UNKNOWN'}",
            f"Trace: {trace or 'yok'}",
            f"Piyasa rejimi: {regime.get('label', 'UNKNOWN')} | Yön: {regime.get('trend', 'NEUTRAL')}",
            "",
            "STRATEJİ SONUÇLARI",
        ]
        for item in report.get("strategies") or []:
            name = item.get("strategy") or item.get("strategy_id") or "UNKNOWN"
            status = item.get("status")
            if status == "SELECTED":
                lines.append(f"• {name}: SEÇİLDİ | {item.get('direction')} | ortak filtreyi geçti")
            elif status == "FILTERED_NOT_SELECTED":
                lines.append(f"• {name}: FİLTREYİ GEÇTİ, SEÇİLMEDİ | {item.get('direction')}")
            elif status == "BLOCKED_COMMON_FILTER":
                reasons = " / ".join(item.get("rejection_reasons") or [])
                lines.append(f"• {name}: ORTAK FİLTRE REDDETTİ | {reasons}")
            elif status == "RAW_SETUP":
                lines.append(f"• {name}: HAM SETUP | {item.get('direction')}")
            elif status == "ERROR":
                lines.append(f"• {name}: HATA | {item.get('reason', 'bilinmeyen hata')}")
            elif status in {"MISSING_DATA", "INSUFFICIENT_HISTORY", "CONDITION_NOT_MET", "NO_SETUP"}:
                reason = item.get("reason") or "Strateji koşulları oluşmadı."
                lines.append(f"• {name}: {status} | {reason}")
            else:
                lines.append(f"• {name}: {status or 'NO_SETUP'} | {item.get('reason') or 'Ayrıntı yok'}")
        lines.extend(["", "ANALİZ UZMANLARI (işlem setup'ı üretmez)"])
        specialists = report.get("specialist_evidence") or {}
        for key, name in SPECIALIST_LABELS.items():
            evidence = specialists.get(key) or {}
            lines.append(f"• {name}: {evidence.get('state') or 'VERİ YOK'} | sadece kanıt")
        selected = report.get("selected")
        lines.extend(["", "SEÇİLEN STRATEJİ"])
        if not isinstance(selected, dict):
            lines.append("Geçerli aday yok. Zorla işlem planı üretilmedi.")
        else:
            from pusula.seyir_v2 import summary
            from pusula.entry_check import describe
            args = (selected.get("seyir_v2"), result.get("symbol") or outcome.get("symbol"),
                    selected.get("direction"), int(time.time()*1000))
            if line := summary(*args):
                lines.extend([line, "15 dk dönüş · " + describe(*args, detail=True)])
            if selected.get("experimental"):
                lines.append("DENEYSEL STRATEJİ — önce demo/backtest doğrulaması gerekir.")
            lines.extend([
                f"Strateji: {selected.get('strategy')}",
                f"Yön: {selected.get('direction')} | Emir: {selected.get('entry_type')}",
                f"Giriş: {selected.get('entry')}",
                f"Stop Loss: {selected.get('stop_loss')}",
                f"TP1: {selected.get('tp1')} | TP2: {selected.get('tp2')} | TP3: {selected.get('tp3')}",
                f"Brüt RR: {selected.get('rr_tp1')} / {selected.get('rr_tp2')} / {selected.get('rr_tp3')}",
            ])
            if selected.get("entry_reference"):
                lines.append(f"Giriş fiyatı kaynağı: {selected.get('entry_reference')}")
            if selected.get("target_model") == "R_MULTIPLE_FALLBACK":
                lines.append("TP modeli: yeterli swing likiditesi bulunmadı; açıkça etiketlenmiş R-katı fallback.")
            elif selected.get("target_model") == "SWING_LIQUIDITY":
                lines.append("TP modeli: karşı yöndeki swing likidite seviyeleri.")
            elif selected.get("target_model") == "SMC_STRUCTURAL":
                lines.append("TP modeli: mevcut SMC yapısal hedefleri.")
            if selected.get("estimated_net_rr_tp1") is not None:
                lines.append(f"TP1 net RR (yalnız ücret tahmini): {selected.get('estimated_net_rr_tp1')} — spread/slippage dahil değildir.")
            if selected.get("estimated_net_rr") is not None:
                lines.append(f"Maliyet sonrası ağırlıklı net RR: {selected.get('estimated_net_rr')} — gerçek fill/slippage garantisi değildir.")
            for reason in selected.get("reasons") or []:
                lines.append(f"• {reason}")
        from strategies.smc.liquidity_diagnostics import format_liquidity_diagnostics
        lines.extend(format_liquidity_diagnostics(result.get("smc_liquidity_diagnostics")))
        _add_data_usage_section(lines, report)
        active_setup = result.get("active_setup")
        if isinstance(active_setup, dict) and active_setup.get("restored"):
            lines.extend([
                "",
                "AKTİF İŞLEM (ayrı takip)",
                "Not: yukarıdaki kart yeni analizin sonucudur; aktif işlem bu sonuca dönüştürülmedi ve üzerine yazılmadı.",
                f"Sinyal: {active_setup.get('signal') or 'UNKNOWN'} | Giriş: {active_setup.get('entry')} | SL: {active_setup.get('stop_loss')} | TP1: {active_setup.get('tp1')}",
                f"Açılış: {active_setup.get('created_at') or 'bilinmiyor'} | kurulum trace: {active_setup.get('trace_id') or 'yok'}",
            ])
        lines.extend(["", "ORTAK İŞLEM KARTI", format_card_text(build_selected_strategy_card(result))])
        lines.extend([
            "",
            f"Akış: {' → '.join(report.get('pipeline') or [])} | ham setup: {report.get('candidate_count', 0)} | ortak filtreden geçen: {report.get('validated_candidate_count', 0)}",
            report.get("warning") or "",
            f"Analiz süresi: {outcome.get('elapsed_ms', 0) / 1000:.1f} sn",
        ])
        return "\n".join(line for line in lines if line)

    def _format_performance(self, command: str) -> str:
        signal = self.runtime.signal_performance()
        manual = self.runtime.manual_performance()
        learning = self.runtime.learning_panel()
        delta = learning.get("last_analysis_score_delta")
        adjustment = f"{delta:+g} puan" if delta is not None else "veri yok"
        title = "ÖĞRENME DURUMU" if "öğren" in command.lower() or "ogren" in command.lower() else "PERFORMANS"
        lines = [
            title,
            "",
            "OTOMATİK SİNYAL SONUÇLARI (teorik)",
            f"Kapanan: {signal.get('closed', 0)} | WIN: {signal.get('wins', 0)} | LOSS: {signal.get('losses', 0)} | PARTIAL: {signal.get('partials', 0)}",
            f"Winrate: %{signal.get('winrate', 0)} | Expectancy: {signal.get('expectancy', 0)} R | PF: {signal.get('profit_factor', 0)}",
            f"TP1/TP2/TP3: {signal.get('tp1', 0)}/{signal.get('tp2', 0)}/{signal.get('tp3', 0)} | SL: {signal.get('sl', 0)}",
            "",
            "MANUEL İŞLEMLER (gerçek kullanıcı kayıtları)",
            f"Kapanan: {manual.get('total', 0)} | WIN: {manual.get('wins', 0)} | LOSS: {manual.get('losses', 0)} | Açık: {manual.get('open', 0)}",
            f"Winrate: %{manual.get('winrate', 0)} | Expectancy: {manual.get('expectancy', 0)} R | PF: {manual.get('profit_factor', 0)}",
            "",
            "ÖĞRENME",
            f"Kaynak: {learning.get('source') or 'henüz yok'} | Öğrenmeye giren kayıt: {learning.get('records_fed', 0)}",
            f"Manuel kapanan: {learning.get('closed_manual_trades', 0)} | Eşleşen setup: {learning.get('matched_setups', 0)}",
            f"Güvenilirlik: {learning.get('reliability', 0)} | Son analizde öğrenme düzeltmesi: {adjustment}",
            "",
            "Not: Otomatik sinyal sonuçları ve manuel işlemler ayrı tutulur. Sıralama/kalite puanı kazanma olasılığı değildir.",
        ]
        if signal.get("closed", 0) < 20:
            lines.append("Otomatik sinyal örneklemi 20 kapanan işlemin altında; geçmiş performans kesin sonuç çıkarmaz.")
        return "\n".join(lines)

    def _format_liquidity(self, outcome: dict) -> str:
        result = outcome.get("result") or {}
        analysis = result.get("analysis") or {}
        layers = analysis.get("liquidity_layers") or {}
        sweep = analysis.get("liquidity_sweep") or {}
        symbol = result.get("symbol") or outcome.get("symbol") or "UNKNOWN"
        lines = [f"LİKİDİTE HARİTASI | {symbol}", ""]
        for key, label in (("bsl", "BUY-SIDE LIQUIDITY / BSL"), ("ssl", "SELL-SIDE LIQUIDITY / SSL"), ("eqh", "EQUAL HIGHS / EQH"), ("eql", "EQUAL LOWS / EQL")):
            levels = layers.get(key) or []
            lines.append(f"{label}:")
            if not levels:
                lines.append("  Bulunamadı")
                continue
            for item in sorted(levels, key=lambda row: float(row.get("touches", 0)), reverse=True)[:5]:
                lines.append(
                    f"  {item.get('price')} | temas: {item.get('touches', 0)} | "
                    f"katman: {item.get('liquidity_kind', 'UNKNOWN')}"
                )
        post = sweep.get("post_structure") or {}
        sweep_direction = "BEARISH" if sweep.get("buy_side") else ("BULLISH" if sweep.get("sell_side") else "YOK")
        lines.extend([
            "",
            "SON LİKİDİTE SÜPÜRMESİ",
            f"Sweep: {'EVET' if sweep.get('is_sweep') else 'HAYIR'} | Yön: {sweep_direction} | Güç: {sweep.get('strength_score', 0)}",
            f"BSL süpürüldü: {'EVET' if sweep.get('buy_side') else 'HAYIR'} | SSL süpürüldü: {'EVET' if sweep.get('sell_side') else 'HAYIR'}",
            f"Kırılım: {'EVET' if sweep.get('is_breakout') else 'HAYIR'} | "
            f"BSL üstü: {sweep.get('breakout_high') or '-'} | SSL altı: {sweep.get('breakout_low') or '-'}",
            f"Çift taraflı süpürme: {'EVET — yön belirsiz' if sweep.get('ambiguous_sweep') else 'HAYIR'}",
            f"Sonraki yapı teyidi: {'VAR' if post.get('confirmed') else 'YOK'}",
            "",
            "Bu harita mevcut analiz mumlarına dayanır; tek başına işlem sinyali değildir.",
        ])
        return "\n".join(lines)

    def _find_best_trade(self, scan_limit=DEFAULT_SCAN_LIMIT, result_limit=1) -> str:
        # Clear previous scan results (thread-safe)
        self.runtime.engine.clear_scanner()
        symbols = _best_symbols(limit=scan_limit)
        if not symbols:
            return "Uygun piyasa bulunamadı. Veri sağlayıcısını kontrol et."
        candidates = []
        errors = []
        blocker_counts = {}
        diagnostics = {
            "long": 0, "short": 0, "execute": 0,
            "entry_too_far": 0, "entry_zone_crossed": 0,
            "no_entry": 0, "wait_or_skip": 0,
        }
        for index, symbol in enumerate(symbols, start=1):
            self.call_from_thread(
                self._show,
                f"EN İYİ İŞLEM ARANIYOR\n\nTarama {index}/{len(symbols)}: {symbol}\n"
                "Her sembol gerçek piyasa verisiyle ayrı analiz ediliyor…",
            )
            outcome = self.runtime.analyze_symbol(symbol, force_refresh=True, track_signal=False)
            if not outcome.get("ok"):
                error_text = str(outcome.get("error") or "analiz başarısız").splitlines()[0][:180]
                errors.append(f"{symbol}: {error_text}")
                continue
            raw = outcome["result"]
            # Single-symbol analysis and bulk ranking consume the same selected plan.
            card = build_selected_strategy_card(raw) if isinstance(raw.get("strategy_lab"), dict) else build_signal_card(raw)
            direction = str(card.get("direction") or "").upper()
            if direction == "LONG":
                diagnostics["long"] += 1
            elif direction == "SHORT":
                diagnostics["short"] += 1
            if card.get("entry_distance_label") == "FAR" or (card.get("entry_distance_atr") is not None and card.get("entry_distance_atr") > 3):
                diagnostics["entry_too_far"] += 1
            if not card.get("entry"):
                diagnostics["no_entry"] += 1
            pending_limit = card.get("decision_action") in {"EXECUTE", "EXECUTE_WITH_CAUTION"} and card.get("entry_type") == "LIMIT" and card.get("direction") in {"LONG", "SHORT"} and bool(card.get("entry")) and bool(card.get("stop_loss")) and bool(card.get("tp_levels"))
            executable_market = card.get("decision_action") in {"EXECUTE", "EXECUTE_WITH_CAUTION"} and card.get("entry_type") == "MARKET" and card.get("direction") in {"LONG", "SHORT"}
            if not (executable_market or pending_limit):
                diagnostics["wait_or_skip"] += 1
                reasons = card.get("critical_blocks") or [card.get("reason")]
                for reason in reasons:
                    label = str(reason or "").strip()
                    if label:
                        blocker_counts[label] = blocker_counts.get(label, 0) + 1
                continue
            if executable_market:
                diagnostics["execute"] += 1
            rr = _finite_number(
                card.get("net_rr")
                if card.get("net_rr") is not None
                else card.get("rr")
            )
            quality = _finite_number(card.get("setup_quality") or 0)
            confidence = _finite_number(card.get("confidence") or 0)
            if rr is None or quality is None or confidence is None:
                continue
            if not card.get("entry") or not card.get("stop_loss") or rr <= 0:
                continue
            # Ranking is a heuristic sort key, not a win probability.
            score = quality * 0.55 + confidence * 0.25 + min(rr, 5.0) * 4
            candidates.append((score, card, outcome))
        candidates.sort(key=lambda item: item[0], reverse=True)
        verified = []
        limit = max(1, min(int(result_limit), 20))
        expired_reason = "MARKET_DISPLAY_VERIFICATION_EXPIRED"

        def still_fresh(items):
            now_ms = int(time.time() * 1000)
            valid = [item for item in items if item[3] is None or now_ms <= item[3]]
            dropped = len(items) - len(valid)
            if dropped:
                blocker_counts[expired_reason] = blocker_counts.get(expired_reason, 0) + dropped
            return valid

        for score, card, outcome in candidates:
            verified_until = None
            if card.get("entry_type") == "MARKET":
                verified_until, reason = self.runtime.verify_requested_market(outcome)
                if verified_until is None:
                    blocker_counts[reason] = blocker_counts.get(reason, 0) + 1
                    continue
            verified.append((score, card, outcome, verified_until))
            # A later MARKET request can consume an earlier candidate's freshness.
            verified = still_fresh(verified)
            if len(verified) >= limit:
                break

        tracked = []
        for score, card, outcome, verified_until in still_fresh(verified):
            raw = outcome["result"]
            if verified_until is None:
                self.runtime.track_requested_result(raw)
            elif self.runtime.track_requested_result(raw, market_verified_until=verified_until) is False:
                blocker_counts[expired_reason] = blocker_counts.get(expired_reason, 0) + 1
                continue
            tracked.append((score, card, outcome, verified_until))
        shown = still_fresh(tracked)
        if not shown:
            message = (
                "ŞU AN GEÇERLİ İŞLEM YOK\n\n"
                "Taranan piyasalarda Atlas'ın işlem koşullarını geçen kurulum bulunmadı. "
                "Zorla LONG/SHORT üretmek yerine İŞLEME GİRME."
            )
            message += (
                "\n\nTARAMA TEŞHİSİ"
                f"\nLONG yön adayı: {diagnostics['long']}"
                f"\nSHORT yön adayı: {diagnostics['short']}"
                f"\nUzak LIMIT nedeniyle elenen: {diagnostics['entry_too_far']}"
                f"\nPOI geçilmiş: {diagnostics['entry_zone_crossed']}"
                f"\nGiriş seviyesi üretilemeyen: {diagnostics['no_entry']}"
                f"\nKarar filtresinde kalan: {diagnostics['wait_or_skip']}"
            )
            if blocker_counts:
                top_blockers = sorted(
                    blocker_counts.items(), key=lambda item: (-item[1], item[0])
                )[:5]
                message += "\n\nEN SIK ENGELLER"
                for reason, count in top_blockers:
                    message += f"\n{count}x {reason}"
            if errors:
                message += "\n\nAnaliz edilemeyenler: " + "; ".join(errors[:3])
            return message
        heading = "EN İYİ KURULUMLAR" if len(shown) > 1 else "EN İYİ BULUNAN KURULUM"
        sections = [heading]
        for rank, (score, card, outcome, _) in enumerate(shown, start=1):
            elapsed = outcome.get("elapsed_ms", 0)
            sections.append(
                "\n============ #" + str(rank) + " | SIRALAMA PUANI "
                + f"{score:.1f}" + " ============\n"
                + format_card_text(card)
                + f"\nAnaliz süresi: {elapsed / 1000:.1f} sn"
            )
        sections.append(
            f"\nTarama: {len(symbols)} piyasa | İlk kontrolden geçen: {len(candidates)}"
            + f" | Gösterilen: {len(shown)}"
            + "\nSıralama puanı kazanma olasılığı değildir."
        )
        if errors:
            sections.append("Analiz hatası: " + "; ".join(errors[:3]))
        return "\n".join(sections)

    def _finish(self, message: str) -> None:
        self._show(message)
        if getattr(self, "_motor_cycle_active", False):
            self.query_one("#motors", Static).update(self._motors_renderable("DONE"))
            self.query_one("#pipeline", Static).update(self._pipeline_renderable("DONE"))
            self._log_event("ANALYSIS COMPLETE  |  Five setup generators and two specialists evaluated.")
        self._set_status("ANALYSIS COMPLETE  |  MARKET FEED CONTINUES")
        self._busy = False
        self._trace_active = False
        self._log_event("ANALYSIS TRACE PAUSED  |  Waiting for next command.")
