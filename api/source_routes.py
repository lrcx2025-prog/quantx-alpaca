"""Data-source availability panel without exposing provider credentials."""

from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, Query

router = APIRouter(prefix="/api/data-sources", tags=["data-sources"])


def _configured(*names: str) -> bool:
    return all(bool(os.environ.get(name)) for name in names)


def _entry(configured: bool, *, note: str, available: bool | None = None,
           error: str | None = None) -> dict[str, Any]:
    result = {"configured": configured, "available": configured if available is None else available,
              "note": note}
    if error:
        result["error"] = error[:200]
    return result


@router.get("")
async def data_source_status(probe: bool = Query(False)):
    alpaca_cfg = bool((os.environ.get("ALPACA_API_KEY_ID") or os.environ.get("ALPACA_API_KEY"))
                      and (os.environ.get("ALPACA_API_SECRET_KEY") or os.environ.get("ALPACA_SECRET_KEY")))
    r2_cfg = _configured("R2_ENDPOINT", "R2_ACCESS_KEY", "R2_SECRET_KEY")
    lp_cfg = _configured("LONGPORT_APP_KEY", "LONGPORT_APP_SECRET", "LONGPORT_ACCESS_TOKEN")
    sources = {
        "alpaca_sip": _entry(alpaca_cfg, note="Historical SIP; recent SIP requires entitlement"),
        "alpaca_iex": _entry(alpaca_cfg, note="Basic real-time US stock feed"),
        "alpaca_indicative": _entry(alpaca_cfg, note="Free derived options feed"),
        "alpaca_opra": _entry(alpaca_cfg, available=False,
                               note="Requires OPRA/Algo Trader Plus entitlement; use probe to verify"),
        "longport": _entry(lp_cfg, note="Requires LongPort credentials and market-data entitlement"),
        "yahoo": _entry(True, note="Unofficial fallback; rate limits are possible"),
        "r2": _entry(r2_cfg, note="Authorized historical options-Greeks bucket"),
    }
    if not probe:
        return {"sources": sources, "probed": False}

    if alpaca_cfg:
        try:
            from api.providers.alpaca import AlpacaClient
            client = AlpacaClient.from_env()
            account = client.get_account()
            ok = account.get("status") in {"ACTIVE", "ACCOUNT_UPDATED"} or bool(account.get("id"))
            for name in ("alpaca_sip", "alpaca_iex", "alpaca_indicative"):
                sources[name]["available"] = ok
                sources[name]["probe"] = "account authenticated" if ok else "unexpected account status"
            try:
                client.get_option_chain("AAPL", feed="opra", limit=1)
                sources["alpaca_opra"]["available"] = True
                sources["alpaca_opra"]["probe"] = "OPRA request accepted"
            except Exception as exc:
                sources["alpaca_opra"]["available"] = False
                sources["alpaca_opra"]["error"] = str(exc)[:200]
        except Exception as exc:
            for name in ("alpaca_sip", "alpaca_iex", "alpaca_indicative", "alpaca_opra"):
                sources[name]["available"] = False
                sources[name]["error"] = str(exc)[:200]

    if r2_cfg:
        try:
            import boto3
            client = boto3.client(
                "s3", endpoint_url=os.environ["R2_ENDPOINT"],
                aws_access_key_id=os.environ["R2_ACCESS_KEY"],
                aws_secret_access_key=os.environ["R2_SECRET_KEY"], region_name="auto",
            )
            response = client.list_objects_v2(
                Bucket=os.environ.get("R2_BUCKET", "options-data"), MaxKeys=1
            )
            sources["r2"]["available"] = bool(response.get("Contents"))
            sources["r2"]["probe"] = "read-only list succeeded"
        except Exception as exc:
            sources["r2"]["available"] = False
            sources["r2"]["error"] = str(exc)[:200]

    if lp_cfg:
        try:
            import longport  # noqa: F401
            sources["longport"]["available"] = True
            sources["longport"]["probe"] = "SDK and credentials configured; quote entitlement checked on first request"
        except Exception as exc:
            sources["longport"]["available"] = False
            sources["longport"]["error"] = str(exc)[:200]

    return {"sources": sources, "probed": True}
