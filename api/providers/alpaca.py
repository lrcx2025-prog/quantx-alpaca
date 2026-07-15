"""Small, dependency-light Alpaca Market Data and Trading API adapter.

The adapter intentionally uses HTTP instead of embedding credentials in generated
bot scripts. Credentials are read at request/run time from environment variables.
It supports:

* Historical US equity bars (IEX or SIP)
* Latest stock snapshots
* Historical option bars and latest option-chain snapshots
* Paper account, positions, orders, and option contract discovery
* Single-leg and multi-leg paper orders

Environment variables:
    ALPACA_API_KEY_ID
    ALPACA_API_SECRET_KEY
    ALPACA_PAPER=true                     # must remain true unless explicitly unlocked
    ALPACA_DATA_FEED=sip                  # sip or iex
    ALPACA_OPTION_FEED=indicative         # indicative or opra
    ALPACA_SIP_REALTIME=false             # true only with a recent SIP subscription
    ALLOW_LIVE_TRADING=                   # live requires literal I_UNDERSTAND

No secret is ever returned by this module.
"""

from __future__ import annotations

import hashlib
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Optional

import requests


class AlpacaConfigurationError(RuntimeError):
    """Alpaca credentials or safety settings are invalid."""


class AlpacaAPIError(RuntimeError):
    """An Alpaca API request failed."""

    def __init__(self, message: str, status_code: int | None = None, code: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code


_STOCK_TIMEFRAMES = {
    "1min": "1Min", "1m": "1Min",
    "5min": "5Min", "5m": "5Min",
    "15min": "15Min", "15m": "15Min",
    "30min": "30Min", "30m": "30Min",
    "1hour": "1Hour", "1h": "1Hour", "60min": "1Hour",
    "4hour": "4Hour", "4h": "4Hour",
    "1day": "1Day", "1d": "1Day", "day": "1Day",
    "1week": "1Week", "1w": "1Week", "week": "1Week",
}


def _truthy(value: Any) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "y", "on"}


def normalize_us_symbol(symbol: str) -> str:
    """Convert QuantX/LongPort US symbols (AAPL.US) to Alpaca symbols (AAPL)."""
    value = str(symbol or "").strip().upper()
    if value.endswith(".US"):
        return value[:-3]
    return value


def _iso_utc(value: datetime | str | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _default_window(timeframe: str, limit: int, end: datetime) -> tuple[datetime, datetime]:
    """Use a conservative calendar window so enough market bars are returned."""
    tf = _STOCK_TIMEFRAMES.get(timeframe.lower(), timeframe)
    n = max(50, int(limit or 500))
    if tf == "1Week":
        days = n * 9 + 30
    elif tf == "1Day":
        days = int(n * 1.7) + 30
    elif tf in {"1Hour", "4Hour"}:
        days = int(n / 5) + 45
    elif tf == "30Min":
        days = int(n / 10) + 20
    elif tf == "15Min":
        days = int(n / 20) + 15
    elif tf == "5Min":
        days = int(n / 60) + 10
    else:
        days = int(n / 250) + 7
    return end - timedelta(days=max(days, 7)), end


class AlpacaClient:
    DATA_BASE = "https://data.alpaca.markets"
    PAPER_BASE = "https://paper-api.alpaca.markets"
    LIVE_BASE = "https://api.alpaca.markets"

    def __init__(
        self,
        key_id: str,
        secret_key: str,
        *,
        paper: bool = True,
        data_base: str | None = None,
        trading_base: str | None = None,
        timeout: int = 30,
        max_retries: int = 3,
    ) -> None:
        self.key_id = str(key_id or "").strip()
        self.secret_key = str(secret_key or "").strip()
        if not self.key_id or not self.secret_key:
            raise AlpacaConfigurationError(
                "Alpaca is not configured. Set ALPACA_API_KEY_ID and ALPACA_API_SECRET_KEY."
            )
        self.paper = bool(paper)
        if not self.paper and os.environ.get("ALLOW_LIVE_TRADING", "") != "I_UNDERSTAND":
            raise AlpacaConfigurationError(
                "Live trading is locked. Use paper keys, or set ALLOW_LIVE_TRADING=I_UNDERSTAND explicitly."
            )
        self.data_base = (data_base or self.DATA_BASE).rstrip("/")
        self.trading_base = (trading_base or (self.PAPER_BASE if self.paper else self.LIVE_BASE)).rstrip("/")
        self.timeout = int(timeout)
        self.max_retries = max(0, int(max_retries))
        self.session = requests.Session()
        self.session.headers.update({
            "APCA-API-KEY-ID": self.key_id,
            "APCA-API-SECRET-KEY": self.secret_key,
            "Accept": "application/json",
            "User-Agent": "quantx-alpaca/1.0",
        })

    @classmethod
    def from_env(cls) -> "AlpacaClient":
        paper = _truthy(os.environ.get("ALPACA_PAPER", "true"))
        return cls(
            os.environ.get("ALPACA_API_KEY_ID") or os.environ.get("ALPACA_API_KEY", ""),
            os.environ.get("ALPACA_API_SECRET_KEY") or os.environ.get("ALPACA_SECRET_KEY", ""),
            paper=paper,
            data_base=os.environ.get("ALPACA_DATA_URL") or None,
            trading_base=os.environ.get("ALPACA_TRADING_BASE_URL") or None,
            timeout=int(os.environ.get("ALPACA_TIMEOUT", "30")),
            max_retries=int(os.environ.get("ALPACA_MAX_RETRIES", "3")),
        )

    @staticmethod
    def configured() -> bool:
        key = os.environ.get("ALPACA_API_KEY_ID") or os.environ.get("ALPACA_API_KEY")
        secret = os.environ.get("ALPACA_API_SECRET_KEY") or os.environ.get("ALPACA_SECRET_KEY")
        return bool(key and secret)

    @property
    def credential_fingerprint(self) -> str:
        """Non-secret identifier suitable for logs."""
        return hashlib.sha256(self.key_id.encode()).hexdigest()[:10]

    def _request(
        self,
        method: str,
        base: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
        allow_404: bool = False,
    ) -> Any:
        url = f"{base}{path}"
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                response = self.session.request(
                    method, url, params=params, json=json, timeout=self.timeout
                )
            except requests.RequestException as exc:
                last_error = exc
                if attempt >= self.max_retries:
                    raise AlpacaAPIError(f"Alpaca network error: {type(exc).__name__}") from exc
                time.sleep(min(2 ** attempt, 8))
                continue

            if response.status_code == 404 and allow_404:
                return None
            if response.status_code in {429, 500, 502, 503, 504} and attempt < self.max_retries:
                retry_after = response.headers.get("Retry-After")
                try:
                    wait = float(retry_after) if retry_after else min(2 ** attempt, 8)
                except ValueError:
                    wait = min(2 ** attempt, 8)
                time.sleep(max(0.25, wait))
                continue
            if response.ok:
                if response.status_code == 204 or not response.content:
                    return None
                try:
                    return response.json()
                except ValueError as exc:
                    raise AlpacaAPIError("Alpaca returned a non-JSON response", response.status_code) from exc

            try:
                body = response.json()
            except ValueError:
                body = {}
            message = body.get("message") or body.get("error") or response.reason or "request failed"
            raise AlpacaAPIError(
                f"Alpaca API error ({response.status_code}): {message}",
                response.status_code,
                body.get("code"),
            )
        raise AlpacaAPIError(f"Alpaca request failed: {last_error}")

    # ------------------------------ Market data ------------------------------

    def get_stock_bars(
        self,
        symbol: str,
        timeframe: str = "1day",
        *,
        limit: int = 1000,
        start: datetime | str | None = None,
        end: datetime | str | None = None,
        feed: str | None = None,
        adjustment: str = "all",
    ) -> list[dict[str, Any]]:
        symbol = normalize_us_symbol(symbol)
        tf = _STOCK_TIMEFRAMES.get(str(timeframe).lower())
        if not tf:
            raise ValueError(f"Unsupported Alpaca timeframe: {timeframe}")
        feed = str(feed or os.environ.get("ALPACA_DATA_FEED", "sip")).lower()
        if feed not in {"sip", "iex", "boats", "overnight"}:
            raise ValueError(f"Unsupported Alpaca stock feed: {feed}")

        now = datetime.now(timezone.utc)
        if end is None:
            # Never feed an incomplete current daily/weekly bar into a backtest.
            if tf in {"1Day", "1Week"}:
                end_dt = datetime(now.year, now.month, now.day, tzinfo=timezone.utc)
            else:
                # Basic accounts may query historical SIP when the end is >=15m old.
                real_time_sip = _truthy(os.environ.get("ALPACA_SIP_REALTIME", "false"))
                end_dt = now if feed != "sip" or real_time_sip else now - timedelta(minutes=16)
        elif isinstance(end, datetime):
            end_dt = end if end.tzinfo else end.replace(tzinfo=timezone.utc)
        else:
            end_dt = None

        if start is None:
            if end_dt is None:
                end_dt = now - timedelta(minutes=16 if feed == "sip" else 0)
            start_dt, _ = _default_window(timeframe, int(limit), end_dt)
            start = start_dt
        if end is None:
            end = end_dt

        wanted = max(1, min(int(limit), 100_000))
        page_token: str | None = None
        rows: list[dict[str, Any]] = []
        while len(rows) < wanted:
            params: dict[str, Any] = {
                "timeframe": tf,
                "start": _iso_utc(start),
                "end": _iso_utc(end),
                "limit": min(10_000, wanted - len(rows)),
                "adjustment": adjustment,
                "feed": feed,
                "sort": "asc",
            }
            if page_token:
                params["page_token"] = page_token
            payload = self._request("GET", self.data_base, f"/v2/stocks/{symbol}/bars", params=params)
            batch = payload.get("bars", []) if isinstance(payload, dict) else []
            for bar in batch:
                rows.append({
                    "date": bar.get("t", ""),
                    "open": float(bar.get("o", 0) or 0),
                    "high": float(bar.get("h", 0) or 0),
                    "low": float(bar.get("l", 0) or 0),
                    "close": float(bar.get("c", 0) or 0),
                    "volume": float(bar.get("v", 0) or 0),
                    "vwap": float(bar.get("vw", 0) or 0),
                    "trade_count": int(bar.get("n", 0) or 0),
                })
            page_token = payload.get("next_page_token") if isinstance(payload, dict) else None
            if not page_token or not batch:
                break
        return rows[-wanted:]

    def get_stock_snapshot(self, symbol: str, feed: str | None = None) -> dict[str, Any]:
        params = {"feed": (feed or os.environ.get("ALPACA_DATA_FEED", "iex")).lower()}
        return self._request(
            "GET", self.data_base, f"/v2/stocks/{normalize_us_symbol(symbol)}/snapshot", params=params
        )

    def get_option_bars(
        self,
        symbols: Iterable[str] | str,
        timeframe: str = "1Day",
        *,
        start: datetime | str | None = None,
        end: datetime | str | None = None,
        limit: int = 1000,
        feed: str | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        if isinstance(symbols, str):
            symbols = [symbols]
        params: dict[str, Any] = {
            "symbols": ",".join(str(s).upper() for s in symbols),
            "timeframe": _STOCK_TIMEFRAMES.get(str(timeframe).lower(), timeframe),
            "limit": min(max(1, int(limit)), 10_000),
            "feed": (feed or os.environ.get("ALPACA_OPTION_FEED", "indicative")).lower(),
            "sort": "asc",
        }
        if start is not None:
            params["start"] = _iso_utc(start)
        if end is not None:
            params["end"] = _iso_utc(end)
        payload = self._request("GET", self.data_base, "/v1beta1/options/bars", params=params)
        return payload.get("bars", {}) if isinstance(payload, dict) else {}

    def get_option_chain(
        self,
        underlying: str,
        *,
        feed: str | None = None,
        expiration_date_gte: str | None = None,
        expiration_date_lte: str | None = None,
        option_type: str | None = None,
        strike_price_gte: float | None = None,
        strike_price_lte: float | None = None,
        limit: int = 1000,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "feed": (feed or os.environ.get("ALPACA_OPTION_FEED", "indicative")).lower(),
            "limit": min(max(1, int(limit)), 1000),
        }
        optional = {
            "expiration_date_gte": expiration_date_gte,
            "expiration_date_lte": expiration_date_lte,
            "type": option_type,
            "strike_price_gte": strike_price_gte,
            "strike_price_lte": strike_price_lte,
        }
        params.update({k: v for k, v in optional.items() if v is not None})
        snapshots: dict[str, Any] = {}
        page_token: str | None = None
        while True:
            if page_token:
                params["page_token"] = page_token
            payload = self._request(
                "GET", self.data_base,
                f"/v1beta1/options/snapshots/{normalize_us_symbol(underlying)}",
                params=params,
            )
            snapshots.update(payload.get("snapshots", {}) if isinstance(payload, dict) else {})
            page_token = payload.get("next_page_token") if isinstance(payload, dict) else None
            if not page_token or len(snapshots) >= limit:
                break
        return dict(list(snapshots.items())[:limit])

    # ------------------------------- Trading --------------------------------

    def get_account(self) -> dict[str, Any]:
        return self._request("GET", self.trading_base, "/v2/account")

    def get_clock(self) -> dict[str, Any]:
        return self._request("GET", self.trading_base, "/v2/clock")

    def list_positions(self) -> list[dict[str, Any]]:
        result = self._request("GET", self.trading_base, "/v2/positions")
        return result if isinstance(result, list) else []

    def get_position(self, symbol: str) -> dict[str, Any] | None:
        return self._request(
            "GET", self.trading_base, f"/v2/positions/{normalize_us_symbol(symbol)}", allow_404=True
        )

    def close_position(self, symbol: str, *, percentage: float | None = None) -> dict[str, Any] | None:
        params = {"percentage": percentage} if percentage is not None else None
        return self._request(
            "DELETE", self.trading_base, f"/v2/positions/{normalize_us_symbol(symbol)}", params=params
        )

    def list_orders(self, status: str = "all", limit: int = 100) -> list[dict[str, Any]]:
        result = self._request(
            "GET", self.trading_base, "/v2/orders",
            params={"status": status, "limit": min(max(1, limit), 500), "nested": "true"},
        )
        return result if isinstance(result, list) else []

    def get_order_by_client_id(self, client_order_id: str) -> dict[str, Any] | None:
        return self._request(
            "GET", self.trading_base, "/v2/orders:by_client_order_id",
            params={"client_order_id": client_order_id}, allow_404=True,
        )

    def submit_order(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.paper and os.environ.get("ALLOW_LIVE_TRADING", "") != "I_UNDERSTAND":
            raise AlpacaConfigurationError("Live order blocked by safety lock")
        return self._request("POST", self.trading_base, "/v2/orders", json=payload)

    def submit_stock_order(
        self,
        symbol: str,
        side: str,
        *,
        qty: float | None = None,
        notional: float | None = None,
        order_type: str = "market",
        time_in_force: str = "day",
        limit_price: float | None = None,
        client_order_id: str | None = None,
    ) -> dict[str, Any]:
        if (qty is None) == (notional is None):
            raise ValueError("Set exactly one of qty or notional")
        payload: dict[str, Any] = {
            "symbol": normalize_us_symbol(symbol),
            "side": side.lower(),
            "type": order_type.lower(),
            "time_in_force": time_in_force.lower(),
        }
        payload["qty" if qty is not None else "notional"] = str(qty if qty is not None else notional)
        if limit_price is not None:
            payload["limit_price"] = str(limit_price)
        if client_order_id:
            payload["client_order_id"] = client_order_id[:128]
        return self.submit_order(payload)

    def submit_mleg_order(
        self,
        legs: list[dict[str, Any]],
        *,
        qty: int = 1,
        limit_price: float,
        client_order_id: str | None = None,
    ) -> dict[str, Any]:
        if not 2 <= len(legs) <= 4:
            raise ValueError("Alpaca multi-leg orders require 2 to 4 legs")
        normalized = []
        valid_intents = {"buy_to_open", "buy_to_close", "sell_to_open", "sell_to_close"}
        for leg in legs:
            intent = str(leg.get("position_intent", "")).lower()
            if intent not in valid_intents:
                raise ValueError(f"Invalid option position_intent: {intent}")
            side = "buy" if intent.startswith("buy") else "sell"
            normalized.append({
                "symbol": str(leg["symbol"]).upper(),
                "ratio_qty": str(int(leg.get("ratio_qty", 1))),
                "side": side,
                "position_intent": intent,
            })
        payload: dict[str, Any] = {
            "order_class": "mleg",
            "qty": str(int(qty)),
            "type": "limit",
            "limit_price": str(round(abs(float(limit_price)), 2)),
            "time_in_force": "day",
            "legs": normalized,
        }
        if client_order_id:
            payload["client_order_id"] = client_order_id[:128]
        return self.submit_order(payload)

    def get_option_contracts(
        self,
        underlying: str,
        *,
        expiration_date_gte: str | None = None,
        expiration_date_lte: str | None = None,
        status: str = "active",
        limit: int = 1000,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "underlying_symbols": normalize_us_symbol(underlying),
            "status": status,
            "limit": min(max(1, int(limit)), 1000),
        }
        if expiration_date_gte:
            params["expiration_date_gte"] = expiration_date_gte
        if expiration_date_lte:
            params["expiration_date_lte"] = expiration_date_lte
        rows: list[dict[str, Any]] = []
        page_token: str | None = None
        while len(rows) < limit:
            if page_token:
                params["page_token"] = page_token
            payload = self._request("GET", self.trading_base, "/v2/options/contracts", params=params)
            batch = payload.get("option_contracts", []) if isinstance(payload, dict) else []
            rows.extend(batch)
            page_token = payload.get("next_page_token") or payload.get("page_token") if isinstance(payload, dict) else None
            if not page_token or not batch:
                break
        return rows[:limit]
