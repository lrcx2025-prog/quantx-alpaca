"""Run one R2 options backtest in GitHub Actions and write a JSON artifact."""

from __future__ import annotations

import json
import os
from pathlib import Path

from api.options_backtest import run_options_backtest_stream


def load_config() -> dict:
    raw = os.environ.get("OPTIONS_BACKTEST_CONFIG_JSON", "").strip()
    if not raw:
        path = Path(os.environ.get("OPTIONS_BACKTEST_CONFIG_FILE", "config/options_backtest.example.json"))
        if not path.exists():
            raise FileNotFoundError(f"No options config: {path}")
        raw = path.read_text(encoding="utf-8")
    cfg = json.loads(raw)
    cfg["data_source"] = "r2"
    return cfg


def main() -> int:
    config = load_config()
    final = None
    trades = []
    for event in run_options_backtest_stream(config):
        kind = event.get("type")
        if kind == "trade":
            trades.append(event.get("trade"))
        elif kind == "error":
            raise RuntimeError(event.get("message", "Options backtest failed"))
        elif kind == "complete":
            final = event
    if final is None:
        raise RuntimeError("Options engine ended without a complete event")
    final.setdefault("trade_log", trades)
    out = Path("artifacts/options_backtest_result.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(final, indent=2, default=str), encoding="utf-8")
    print(f"Wrote {out} with {len(final.get('trade_log', []))} trades")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
