"""Run QuantX strategies once, then exit.

This runner is designed for GitHub Actions or a protected Vercel endpoint. It
is not a daemon and does not need WebSockets, making it suitable for daily or
hourly strategies on free/serverless infrastructure.

Safety defaults:
* Paper endpoint is mandatory unless AlpacaClient's explicit live unlock is set.
* Orders are previews unless ALPACA_EXECUTION_ENABLED=true.
* Per-order notional is capped by ALPACA_MAX_ORDER_NOTIONAL (default $10,000).
* Deterministic client_order_id prevents duplicate orders after retries.
"""

from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path
from typing import Any

from api.backtest import STRATEGY_MAP
from api.providers.alpaca import AlpacaClient, normalize_us_symbol


def _truthy(value: Any) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "y", "on"}


def load_strategy_config(path: str | None = None) -> dict[str, Any]:
    raw = os.environ.get("ALPACA_STRATEGIES_JSON", "").strip()
    if raw:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"ALPACA_STRATEGIES_JSON is invalid JSON: {exc}") from exc
    else:
        file_path = Path(path or os.environ.get(
            "ALPACA_STRATEGIES_FILE", "config/alpaca_strategies.json"
        ))
        if not file_path.exists():
            raise FileNotFoundError(
                f"Strategy config not found: {file_path}. Copy config/alpaca_strategies.example.json."
            )
        data = json.loads(file_path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        data = {"strategies": data}
    if not isinstance(data, dict) or not isinstance(data.get("strategies"), list):
        raise ValueError("Strategy config must contain a 'strategies' array")
    return data


def _safe_id(value: str, maximum: int = 30) -> str:
    value = re.sub(r"[^A-Za-z0-9_-]+", "-", str(value)).strip("-")
    return (value or "strategy")[:maximum]


def _bar_id(bar: dict[str, Any]) -> str:
    raw = str(bar.get("date") or "bar")
    return re.sub(r"[^0-9A-Za-z]", "", raw)[-20:] or "bar"


def _position_map(client: AlpacaClient) -> dict[str, dict[str, Any]]:
    return {str(p.get("symbol", "")).upper(): p for p in client.list_positions()}


def _signal_for(client: AlpacaClient, cfg: dict[str, Any]) -> tuple[str | None, list[dict], dict]:
    symbol = normalize_us_symbol(cfg.get("underlying") or cfg.get("symbol"))
    strategy = str(cfg.get("strategy", "EMA_CROSS")).upper()
    fn = STRATEGY_MAP.get(strategy)
    if not fn:
        raise ValueError(f"Unknown strategy '{strategy}'. Available: {', '.join(sorted(STRATEGY_MAP))}")
    params = dict(cfg.get("params") or {})
    timeframe = str(cfg.get("timeframe", "1day"))
    lookback = max(60, min(int(cfg.get("lookback_bars", 400)), 5000))
    feed = str(cfg.get("feed") or os.environ.get("ALPACA_DATA_FEED", "sip")).lower()
    bars = client.get_stock_bars(symbol, timeframe, limit=lookback, feed=feed)
    if len(bars) < 50:
        raise ValueError(f"Only {len(bars)} bars returned for {symbol}/{timeframe}")
    signals = fn(bars, **params)
    return signals[-1], bars, {"symbol": symbol, "strategy": strategy, "feed": feed}


def _existing_order(client: AlpacaClient, client_order_id: str) -> dict[str, Any] | None:
    try:
        return client.get_order_by_client_id(client_order_id)
    except Exception:
        # An availability error must not lead to blind duplicate submission.
        # Let the caller fail rather than assume the order is absent.
        raise


def _execution_enabled() -> bool:
    return _truthy(os.environ.get("ALPACA_EXECUTION_ENABLED", "false"))


def _stock_action(
    client: AlpacaClient,
    cfg: dict[str, Any],
    signal: str | None,
    bars: list[dict],
    meta: dict[str, Any],
    positions: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    symbol = meta["symbol"]
    position = positions.get(symbol)
    strategy_id = _safe_id(cfg.get("id") or f"{meta['strategy']}-{symbol}")
    result: dict[str, Any] = {
        "id": strategy_id, "asset_class": "stock", "symbol": symbol,
        "signal": signal, "bar": bars[-1].get("date"), "action": "none",
    }

    if signal == "buy" and position is None:
        side = "buy"
    elif signal in {"sell", "cover"} and position is not None:
        side = "sell" if float(position.get("qty", 0) or 0) > 0 else "buy"
    elif signal == "short" and position is None:
        side = "sell"
    else:
        result["reason"] = "signal does not require a position change"
        return result

    client_order_id = f"qx-{strategy_id}-{_bar_id(bars[-1])}-{side}"[:128]
    if _existing_order(client, client_order_id):
        result.update({"action": "skipped", "reason": "order already exists",
                       "client_order_id": client_order_id})
        return result

    if position is not None:
        qty = abs(float(position.get("qty", 0) or 0))
        payload = {"symbol": symbol, "qty": str(qty), "side": side,
                   "type": "market", "time_in_force": "day",
                   "client_order_id": client_order_id}
    else:
        configured_qty = cfg.get("qty")
        notional = float(cfg.get("notional") or cfg.get("allocation") or 1000)
        cap = float(os.environ.get("ALPACA_MAX_ORDER_NOTIONAL", "10000"))
        if notional <= 0 or notional > cap:
            raise ValueError(f"Order notional ${notional:.2f} exceeds safety cap ${cap:.2f}")
        payload = {"symbol": symbol, "side": side, "type": "market",
                   "time_in_force": "day", "client_order_id": client_order_id}
        if configured_qty is not None:
            qty = float(configured_qty)
            if qty <= 0:
                raise ValueError("qty must be positive")
            payload["qty"] = str(qty)
        else:
            # Fractional stock orders accept notional with day TIF.
            payload["notional"] = str(round(notional, 2))

    result.update({"action": "preview", "client_order_id": client_order_id,
                   "order_payload": payload})
    if _execution_enabled():
        order = client.submit_order(payload)
        result.update({"action": "submitted", "order_id": order.get("id"),
                       "order_status": order.get("status")})
    return result


def _option_mleg_action(
    client: AlpacaClient,
    cfg: dict[str, Any],
    signal: str | None,
    bars: list[dict],
    meta: dict[str, Any],
    positions: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    strategy_id = _safe_id(cfg.get("id") or f"option-{meta['symbol']}")
    entry_signal = str(cfg.get("entry_signal", "buy")).lower()
    exit_signal = str(cfg.get("exit_signal", "sell")).lower()
    entry = cfg.get("entry_order") or {}
    exit_order = cfg.get("exit_order") or {}
    tracked_symbols = {
        str(leg.get("symbol", "")).upper()
        for leg in (entry.get("legs") or []) if leg.get("symbol")
    }
    has_position = any(symbol in positions for symbol in tracked_symbols)

    if signal == entry_signal and not has_position:
        order_cfg, phase = entry, "entry"
    elif signal == exit_signal and has_position and exit_order:
        order_cfg, phase = exit_order, "exit"
    else:
        return {"id": strategy_id, "asset_class": "option_mleg",
                "underlying": meta["symbol"], "signal": signal,
                "action": "none", "reason": "no option position change required"}

    legs = list(order_cfg.get("legs") or [])
    if not 2 <= len(legs) <= 4:
        raise ValueError(f"{phase}_order must contain 2 to 4 option legs")
    limit_price = float(order_cfg.get("limit_price", 0) or 0)
    if limit_price <= 0:
        raise ValueError(f"{phase}_order.limit_price must be positive")
    qty = int(order_cfg.get("qty", 1))
    client_order_id = f"qx-{strategy_id}-{_bar_id(bars[-1])}-{phase}"[:128]
    if _existing_order(client, client_order_id):
        return {"id": strategy_id, "asset_class": "option_mleg", "signal": signal,
                "action": "skipped", "reason": "order already exists",
                "client_order_id": client_order_id}

    # Construct exactly the payload Alpaca receives, but do not submit unless the
    # global execution switch is explicitly enabled.
    normalized = []
    for leg in legs:
        intent = str(leg.get("position_intent", "")).lower()
        normalized.append({
            "symbol": str(leg["symbol"]).upper(),
            "ratio_qty": str(int(leg.get("ratio_qty", 1))),
            "side": "buy" if intent.startswith("buy") else "sell",
            "position_intent": intent,
        })
    payload = {"order_class": "mleg", "qty": str(qty), "type": "limit",
               "limit_price": str(round(abs(limit_price), 2)), "time_in_force": "day",
               "legs": normalized, "client_order_id": client_order_id}
    result = {"id": strategy_id, "asset_class": "option_mleg",
              "underlying": meta["symbol"], "signal": signal, "phase": phase,
              "action": "preview", "client_order_id": client_order_id,
              "order_payload": payload}
    if _execution_enabled():
        order = client.submit_order(payload)
        result.update({"action": "submitted", "order_id": order.get("id"),
                       "order_status": order.get("status")})
    return result


def run_strategies_once(
    strategies: list[dict[str, Any]] | None = None,
    *,
    config_path: str | None = None,
    client: AlpacaClient | None = None,
) -> dict[str, Any]:
    if strategies is None:
        strategies = load_strategy_config(config_path)["strategies"]
    client = client or AlpacaClient.from_env()
    account = client.get_account()
    clock = client.get_clock()
    positions = _position_map(client)
    results = []

    for cfg in strategies:
        if not cfg.get("enabled", True):
            continue
        try:
            if cfg.get("market_open_only", False) and not clock.get("is_open", False):
                results.append({"id": cfg.get("id"), "action": "skipped",
                                "reason": "market is closed"})
                continue
            signal, bars, meta = _signal_for(client, cfg)
            asset_class = str(cfg.get("asset_class", "stock")).lower()
            if asset_class == "stock":
                result = _stock_action(client, cfg, signal, bars, meta, positions)
            elif asset_class == "option_mleg":
                result = _option_mleg_action(client, cfg, signal, bars, meta, positions)
            else:
                raise ValueError(f"Unsupported asset_class: {asset_class}")
            results.append(result)
        except Exception as exc:
            results.append({"id": cfg.get("id"), "action": "error",
                            "error": f"{type(exc).__name__}: {exc}"})

    return {
        "paper": client.paper,
        "execution_enabled": _execution_enabled(),
        "account_status": account.get("status"),
        "market_is_open": bool(clock.get("is_open", False)),
        "strategies_checked": len(results),
        "results": results,
    }


def main() -> int:
    result = run_strategies_once()
    print(json.dumps(result, indent=2, default=str))
    return 1 if any(r.get("action") == "error" for r in result["results"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
