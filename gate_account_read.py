"""Read-only view of a Gate USDT perpetual account. No trade or wallet methods."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import hmac
import json
import os
import re
import time
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import requests

from config import _env_or_rc, _read_from_dotenv

_HOST = "https://api.gateio.ws"
_PREFIX = "/api/v4/futures/usdt/"
_EMPTY_SHA512 = hashlib.sha512(b"").hexdigest()
_TZ = ZoneInfo("Europe/Istanbul")
_VIEW = (
    ("Açık pozisyonlar", "positions", {"holding": "true", "limit": 10}),
    ("Bekleyen normal emirler", "orders", {"status": "open", "limit": 10}),
    ("Son gerçekleşen dolumlar", "my_trades", {"limit": 10}),
    ("Son kapanan pozisyonlar · borsa maliyeti", "position_close", {"limit": 10}),
)
_MAX_RESPONSE_BYTES = 256 * 1024


def enabled():
    return _env_or_rc("ATLAS_GATE_READ_ENABLED", "0").strip().lower() in {"1", "true", "yes"}


def private_chat_id(default_chat):
    value = _env_or_rc("ATLAS_GATE_READ_CHAT_ID", default_chat)
    return value if re.fullmatch(r"[1-9][0-9]{0,18}", value) else ""


class GateReadUnavailable(Exception):
    """Redacted failure that is safe to display."""


class GateFuturesRead:
    def __init__(self, key, secret, *, http=None, clock=time.time):
        self._key = key
        self._secret = secret.encode()
        self._http = http if http is not None else requests.Session()
        if http is None:
            self._http.trust_env = False  # do not hand signed credentials to an environment proxy
        self._clock = clock

    def _get(self, resource):
        # Only fixed account-read endpoints, fixed query parameters, and GET.
        try:
            params = next(params for _, name, params in _VIEW if name == resource)
        except StopIteration:
            raise ValueError("Unsupported account resource") from None
        path = _PREFIX + resource
        query = urlencode(params)
        timestamp = str(int(self._clock()))
        data = "\n".join(("GET", path, query, _EMPTY_SHA512, timestamp)).encode()
        headers = {
            "KEY": self._key, "Timestamp": timestamp,
            "SIGN": hmac.new(self._secret, data, hashlib.sha512).hexdigest(),
            "Accept": "application/json", "X-Gate-Size-Decimal": "1",
        }
        try:
            with self._http.get(_HOST + path + "?" + query, headers=headers, allow_redirects=False,
                                timeout=(2, 3), stream=True) as response:
                if response.status_code in {401, 403}:
                    raise GateReadUnavailable("Gate erişimi reddetti. Anahtar, okuma izni ve VPS IP ayarını kontrol et.")
                if response.status_code != 200:
                    raise GateReadUnavailable(f"Gate yanıtı: HTTP {response.status_code}.")
                raw = bytearray()
                for chunk in response.iter_content(chunk_size=8192):
                    raw.extend(chunk)
                    if len(raw) > _MAX_RESPONSE_BYTES:
                        raise GateReadUnavailable("Gate yanıt boyutu aşıldı.")
            payload = json.loads(raw)
        except (requests.RequestException, ValueError, UnicodeError):
            raise GateReadUnavailable("Gate verisi şu an alınamadı.") from None
        if not isinstance(payload, list) or not all(isinstance(row, dict) for row in payload):
            raise GateReadUnavailable("Gate beklenen veri biçiminde yanıt vermedi.")
        return payload[:10]

    def sections(self):
        for heading, resource, _ in _VIEW:
            try:
                yield heading, resource, self._get(resource), None
            except GateReadUnavailable as exc:
                yield heading, resource, None, str(exc)

    def close(self):
        self._http.close()


def _decimal(value):
    if isinstance(value, bool) or value is None or len(str(value)) > 40:
        return None
    try:
        parsed = Decimal(str(value))
    except InvalidOperation:
        return None
    return parsed if parsed.is_finite() and abs(parsed.adjusted()) <= 24 else None


def _number(value):
    number = _decimal(value)
    return "—" if number is None else format(number, "f")


def _symbol(row):
    name = str(row.get("contract", ""))
    if not name.endswith("_USDT") or len(name) > 45 or not name[:-5].replace("_", "").isalnum():
        return None
    return name[:-5] + "/USDT"


def _time(row, key="create_time"):
    try:
        return datetime.fromtimestamp(float(row[key]), timezone.utc).astimezone(_TZ).strftime("%d.%m %H:%M:%S")
    except (KeyError, ValueError, TypeError, OSError, OverflowError):
        return "saat bilinmiyor"


def _row(resource, row):
    symbol, size = _symbol(row), _decimal(row.get("size"))
    if symbol is None:
        return None
    if resource == "position_close":
        side = str(row.get("side", "")).lower()
        if side not in {"long", "short"}:
            return None
        fees = _decimal(row.get("pnl_fee"))
        funding = _decimal(row.get("pnl_fund"))
        # Gate returns signed PnL components. A rebate or received funding
        # reduces net cost; do not treat an absent field as zero.
        net_cost = "doğrulanamadı" if fees is None or funding is None else f"{-(fees + funding):+f} USDT"
        return (f"{symbol} · {side.upper()} · {_time(row, 'time')} TSİ"
                f"\nKomisyon etkisi: {_number(row.get('pnl_fee'))} USDT · "
                f"Fonlama etkisi: {_number(row.get('pnl_fund'))} USDT"
                f"\nNet komisyon + fonlama maliyeti: {net_cost} · "
                f"Gate net PnL: {_number(row.get('pnl'))} USDT")
    if resource == "positions":
        if size is None or not size:
            return None
        direction = "LONG" if size > 0 else "SHORT"
        return f"{symbol} · {direction} · {abs(size):f} kontrat · Ort. giriş {_number(row.get('entry_price'))}"
    if resource == "orders":
        order_type = "Kapatma emri" if row.get("is_close") is True else (
            "Alış" if size is not None and size > 0 else "Satış" if size is not None and size < 0 else "Emir")
        if row.get("is_reduce_only") is True and row.get("is_close") is not True:
            order_type += " (azaltma)"
        return f"{symbol} · {order_type} · Limit {_number(row.get('price'))} · Kalan {_number(row.get('left'))} kontrat"
    if size is None or not size:
        return None
    close = _decimal(row.get("close_size"))
    action = "Alış dolumu" if size > 0 else "Satış dolumu"
    if close is not None and close == 0:
        action = "LONG açılış" if size > 0 else "SHORT açılış"
    elif close is not None and close * size > 0:
        if abs(close) >= abs(size):
            action = "SHORT kapanış" if size > 0 else "LONG kapanış"
        else:
            action = "SHORT kapat + LONG aç" if size > 0 else "LONG kapat + SHORT aç"
    fee = _number(row.get("fee"))
    point_fee = _decimal(row.get("point_fee"))
    fees = f"Komisyon {fee}" + (f" + {point_fee:f} puan" if point_fee else "")
    return f"{symbol} · {action} · {abs(size):f} kontrat × {_number(row.get('price'))} · {fees} · {_time(row)} TSİ"


def render_account():
    if not enabled():
        return "Gate gerçek işlem görünümü kapalı."
    key = os.getenv("ATLAS_GATE_READ_KEY") or _read_from_dotenv("ATLAS_GATE_READ_KEY")
    secret = os.getenv("ATLAS_GATE_READ_SECRET") or _read_from_dotenv("ATLAS_GATE_READ_SECRET")
    if not key or not secret:
        return "Gate sadece-okuma anahtarı VPS’te yapılandırılmamış."
    reader = GateFuturesRead(key, secret)
    try:
        lines = ["ATLAS | GATE GERÇEK İŞLEMLER · USDT PERPETUAL"]
        for title, resource, rows, error in reader.sections():
            if error:
                lines.extend(("", title, error))
                continue
            shown = [line for row in rows if (line := _row(resource, row)) is not None]
            lines.extend(("", title, *(shown or ["Kayıt yok." if not rows else "Okunabilir kayıt yok."])))
            if len(rows) == 10:
                lines.append("İlk 10 kayıt gösteriliyor.")
        lines.extend(("", "Kaynak: Gate hesabı. Atlas setup’larıyla otomatik eşleştirilmez.",
                      "Komisyon ve fonlama etkileri Gate’in işaretiyle gösterilir; Gate net PnL’den tekrar düşülmez."))
        return "\n".join(lines)
    finally:
        reader.close()
