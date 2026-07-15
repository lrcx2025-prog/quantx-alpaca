"""FastAPI routes for Alpaca data, diagnostics, and protected paper execution."""

from __future__ import annotations

import hmac
import os
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from api.providers.alpaca import (
    AlpacaAPIError,
    AlpacaClient,
    AlpacaConfigurationError,
)

router = APIRouter(prefix="/api/alpaca", tags=["alpaca"])


def _truthy(value: Any) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "y", "on"}


def _client() -> AlpacaClient:
    try:
        return AlpacaClient.from_env()
    except AlpacaConfigurationError as exc:
        raise HTTPException(503, str(exc)) from exc


def _translate_error(exc: Exception):
    if isinstance(exc, AlpacaAPIError):
        status = 429 if exc.status_code == 429 else 400
        raise HTTPException(status, str(exc)) from exc
    if isinstance(exc, (ValueError, AlpacaConfigurationError)):
        raise HTTPException(400, str(exc)) from exc
    raise HTTPException(500, f"Alpaca request failed: {type(exc).__name__}") from exc


def _require_cron_secret(request: Request) -> None:
    expected = os.environ.get("CRON_SECRET", "")
    if len(expected) < 24:
        raise HTTPException(503, "CRON_SECRET is not configured or is too short")
    supplied = request.headers.get("X-Cron-Secret", "")
    auth = request.headers.get("Authorization", "")
    if not supplied and auth.lower().startswith("bearer "):
        supplied = auth[7:].strip()
    if not hmac.compare_digest(supplied, expected):
        raise HTTPException(401, "Invalid cron secret")


@router.get("/status")
async def alpaca_status():
    return {
        "configured": AlpacaClient.configured(),
        "paper": _truthy(os.environ.get("ALPACA_PAPER", "true")),
        "stock_feed": os.environ.get("ALPACA_DATA_FEED", "sip"),
        "option_feed": os.environ.get("ALPACA_OPTION_FEED", "indicative"),
        "sip_realtime": _truthy(os.environ.get("ALPACA_SIP_REALTIME", "false")),
        "execution_enabled": _truthy(os.environ.get("ALPACA_EXECUTION_ENABLED", "false")),
        "credentials_exposed": False,
    }


@router.get("/test")
async def alpaca_test():
    try:
        client = _client()
        account = client.get_account()
        return {
            "ok": True,
            "paper": client.paper,
            "status": account.get("status"),
            "currency": account.get("currency"),
            "buying_power": account.get("buying_power"),
            "options_trading_level": account.get("options_trading_level"),
            "fingerprint": client.credential_fingerprint,
        }
    except Exception as exc:
        _translate_error(exc)


@router.get("/bars/{symbol}")
async def alpaca_bars(
    symbol: str,
    timeframe: str = Query("1day"),
    limit: int = Query(300, ge=1, le=10000),
    feed: str = Query("sip"),
):
    try:
        rows = _client().get_stock_bars(symbol, timeframe, limit=limit, feed=feed)
        return {"symbol": symbol.upper(), "timeframe": timeframe, "feed": feed,
                "bars": rows, "bar_count": len(rows), "source": f"alpaca_{feed}"}
    except Exception as exc:
        _translate_error(exc)


@router.get("/options/chain/{underlying}")
async def alpaca_option_chain(
    underlying: str,
    feed: str = Query("indicative"),
    expiration_date_gte: str | None = Query(None),
    expiration_date_lte: str | None = Query(None),
    option_type: str | None = Query(None, alias="type"),
    strike_price_gte: float | None = Query(None),
    strike_price_lte: float | None = Query(None),
    limit: int = Query(500, ge=1, le=1000),
):
    try:
        snapshots = _client().get_option_chain(
            underlying, feed=feed,
            expiration_date_gte=expiration_date_gte,
            expiration_date_lte=expiration_date_lte,
            option_type=option_type,
            strike_price_gte=strike_price_gte,
            strike_price_lte=strike_price_lte,
            limit=limit,
        )
        return {"underlying": underlying.upper(), "feed": feed,
                "snapshots": snapshots, "count": len(snapshots)}
    except Exception as exc:
        _translate_error(exc)


@router.get("/options/contracts/{underlying}")
async def alpaca_option_contracts(
    underlying: str,
    expiration_date_gte: str | None = Query(None),
    expiration_date_lte: str | None = Query(None),
    status: str = Query("active"),
    limit: int = Query(500, ge=1, le=1000),
):
    try:
        contracts = _client().get_option_contracts(
            underlying,
            expiration_date_gte=expiration_date_gte,
            expiration_date_lte=expiration_date_lte,
            status=status,
            limit=limit,
        )
        return {"underlying": underlying.upper(), "contracts": contracts,
                "count": len(contracts)}
    except Exception as exc:
        _translate_error(exc)


@router.post("/orders/preview")
async def alpaca_order_preview(request: Request):
    """Validate the basic shape without transmitting an order to Alpaca."""
    body = await request.json()
    if body.get("order_class") == "mleg":
        legs = body.get("legs") or []
        if not 2 <= len(legs) <= 4:
            raise HTTPException(400, "Multi-leg orders require 2 to 4 legs")
        for i, leg in enumerate(legs):
            if not leg.get("symbol") or not leg.get("position_intent"):
                raise HTTPException(400, f"Leg {i + 1} requires symbol and position_intent")
    elif not body.get("symbol"):
        raise HTTPException(400, "symbol is required")
    return {"ok": True, "paper": True, "submitted": False, "order": body}


@router.post("/orders/submit")
async def alpaca_order_submit(request: Request):
    _require_cron_secret(request)
    if not _truthy(os.environ.get("ALPACA_EXECUTION_ENABLED", "false")):
        raise HTTPException(403, "Order execution is disabled. Preview first, then set ALPACA_EXECUTION_ENABLED=true.")
    try:
        client = _client()
        if not client.paper:
            raise HTTPException(403, "This deployment route is restricted to Alpaca Paper")
        body = await request.json()
        order = client.submit_order(body)
        return {"ok": True, "paper": True, "order_id": order.get("id"),
                "status": order.get("status"), "client_order_id": order.get("client_order_id")}
    except HTTPException:
        raise
    except Exception as exc:
        _translate_error(exc)


@router.post("/run-once")
async def alpaca_run_once(request: Request):
    """Run configured daily/hourly strategies once. Intended for GitHub Actions."""
    _require_cron_secret(request)
    try:
        body = await request.json()
    except Exception:
        body = {}
    strategies = body.get("strategies") if isinstance(body, dict) else None
    try:
        from worker.alpaca_scheduled import run_strategies_once
        return run_strategies_once(strategies=strategies)
    except Exception as exc:
        _translate_error(exc)
