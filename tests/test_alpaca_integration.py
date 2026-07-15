import os
import unittest
from unittest.mock import patch

from api.providers.alpaca import (
    AlpacaClient,
    AlpacaConfigurationError,
    normalize_us_symbol,
)
from worker.alpaca_scheduled import run_strategies_once


class PagingClient(AlpacaClient):
    def __init__(self):
        super().__init__("key", "secret", paper=True, max_retries=0)
        self.calls = 0

    def _request(self, method, base, path, **kwargs):
        self.calls += 1
        if self.calls == 1:
            return {
                "bars": [{"t": "2026-01-02T00:00:00Z", "o": 1, "h": 2,
                          "l": 0.5, "c": 1.5, "v": 100, "vw": 1.4, "n": 7}],
                "next_page_token": "next",
            }
        return {
            "bars": [{"t": "2026-01-03T00:00:00Z", "o": 1.5, "h": 2.5,
                      "l": 1, "c": 2, "v": 200, "vw": 1.9, "n": 9}],
            "next_page_token": None,
        }


class FakeTradingClient:
    paper = True

    def __init__(self, duplicate=False):
        self.duplicate = duplicate
        self.submitted = []

    def get_account(self):
        return {"status": "ACTIVE"}

    def get_clock(self):
        return {"is_open": True}

    def list_positions(self):
        return []

    def get_stock_bars(self, symbol, timeframe, limit, feed):
        bars = []
        for i in range(59):
            bars.append({"date": f"2026-01-{(i % 28) + 1:02d}T00:00:00Z",
                         "open": 100, "high": 101, "low": 99,
                         "close": 100, "volume": 1000})
        bars.append({"date": "2026-03-01T00:00:00Z", "open": 100,
                     "high": 111, "low": 99, "close": 110, "volume": 1000})
        return bars

    def get_order_by_client_id(self, client_order_id):
        return {"id": "existing"} if self.duplicate else None

    def submit_order(self, payload):
        self.submitted.append(payload)
        return {"id": "paper-order", "status": "accepted"}

    def list_orders(self, *args, **kwargs):
        return []


class AlpacaProviderTests(unittest.TestCase):
    def test_symbol_normalization(self):
        self.assertEqual(normalize_us_symbol("aapl.us"), "AAPL")
        self.assertEqual(normalize_us_symbol("SPY"), "SPY")

    def test_live_is_locked(self):
        with patch.dict(os.environ, {"ALLOW_LIVE_TRADING": ""}, clear=False):
            with self.assertRaises(AlpacaConfigurationError):
                AlpacaClient("key", "secret", paper=False)

    def test_stock_bar_pagination_and_mapping(self):
        client = PagingClient()
        bars = client.get_stock_bars(
            "AAPL.US", "1day", limit=2,
            start="2026-01-01T00:00:00Z", end="2026-01-04T00:00:00Z",
            feed="sip",
        )
        self.assertEqual(len(bars), 2)
        self.assertEqual(bars[-1]["close"], 2.0)
        self.assertEqual(bars[-1]["trade_count"], 9)
        self.assertEqual(client.calls, 2)

    def test_scheduled_worker_previews_by_default(self):
        strategy = {
            "id": "spy-turtle", "asset_class": "stock", "symbol": "SPY",
            "strategy": "TURTLE", "timeframe": "1day",
            "params": {"entry_period": 20, "exit_period": 10},
            "notional": 500, "enabled": True,
        }
        fake = FakeTradingClient()
        with patch.dict(os.environ, {"ALPACA_EXECUTION_ENABLED": "false"}, clear=False):
            result = run_strategies_once([strategy], client=fake)
        self.assertEqual(result["results"][0]["action"], "preview")
        self.assertEqual(result["results"][0]["order_payload"]["side"], "buy")
        self.assertEqual(fake.submitted, [])

    def test_duplicate_order_is_skipped(self):
        strategy = {
            "id": "spy-turtle", "asset_class": "stock", "symbol": "SPY",
            "strategy": "TURTLE", "timeframe": "1day",
            "params": {"entry_period": 20, "exit_period": 10},
            "notional": 500,
        }
        result = run_strategies_once([strategy], client=FakeTradingClient(duplicate=True))
        self.assertEqual(result["results"][0]["action"], "skipped")
        self.assertIn("already exists", result["results"][0]["reason"])


if __name__ == "__main__":
    unittest.main()
