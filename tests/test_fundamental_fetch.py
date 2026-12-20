import json
import unittest
from unittest.mock import patch

import pandas as pd

from fundamental_fetch import fetch_context
from master_inference import fundamental_gears

NOW = pd.Timestamp("2026-10-09T08:00:00Z")


def fred_csv(series, rising=True):
    values = [2.4, 2.5, 2.6, 2.7, 2.8] if series != "DTWEXBGS" else [120, 121, 122, 123, 124]
    if not rising: values.reverse()
    return "observation_date," + series + "\n" + "\n".join(f"2026-10-0{i},{v}" for i, v in zip(range(2, 7), values))


def fred_response(url, params=None):
    return fred_csv(params["id"])


class FetchTests(unittest.TestCase):
    @patch("fundamental_fetch._text", side_effect=fred_response)
    def test_gold_automatically_fills_all_fields_and_is_accepted(self, _):
        result = fetch_context("mt5", "XAUUSDm", NOW)
        self.assertEqual(result["status"], "ready")
        signals = result["context"]["signals"]
        self.assertEqual(len(signals), 2)
        for signal in signals:
            self.assertEqual(signal["symbol"], "XAUUSDm")
            self.assertLess(signal["score"], 0)
            self.assertIn("https://fred.stlouisfed.org/series/", signal["source"])
            self.assertTrue(signal["summary"])
            self.assertLessEqual(signal["confidence"], .65)
        assessed = fundamental_gears(result["context"], "mt5", "XAUUSDm", NOW)
        self.assertEqual(len(assessed["accepted"]), 2)
        self.assertEqual(assessed["direction"], -1)

    @patch("fundamental_fetch._text", side_effect=fred_response)
    def test_usd_base_and_quote_reverse_direction(self, _):
        base = fetch_context("mt5", "USDJPYm", NOW)
        quote = fetch_context("mt5", "EURUSDm", NOW)
        self.assertTrue(all(s["score"] > 0 for s in base["context"]["signals"]))
        self.assertTrue(all(s["score"] < 0 for s in quote["context"]["signals"]))

    @patch("fundamental_fetch._text", side_effect=lambda url, params: fred_csv(params["id"], False))
    def test_falling_macro_values_support_gold(self, _):
        result = fetch_context("mt5", "XAUUSDm", NOW)
        self.assertTrue(all(s["score"] > 0 for s in result["context"]["signals"]))

    @patch("fundamental_fetch._text", return_value="observation_date,DFII10\n2020-01-01,1\n2020-01-02,2\n2020-01-03,3\n2020-01-04,4\n2020-01-05,5")
    def test_old_data_does_not_become_fresh_when_fetched(self, _):
        result = fetch_context("mt5", "XAUUSDm", NOW)
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["context"]["signals"], [])
        self.assertTrue(any("too old" in x for x in result["warnings"]))

    def test_partial_provider_failure_is_visible(self):
        def one_provider(url, params):
            if params["id"] == "DFII10": raise ValueError("unavailable")
            return fred_csv(params["id"])
        with patch("fundamental_fetch._text", side_effect=one_provider):
            result = fetch_context("mt5", "XAUUSDm", NOW)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(len(result["context"]["signals"]), 1)
        self.assertIn("DFII10: unavailable", result["warnings"])

    @patch("fundamental_fetch._text")
    def test_unsupported_ticker_returns_no_invented_data(self, fetch):
        result = fetch_context("mt5", "EURGBPm", NOW)
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["context"]["signals"], [])
        fetch.assert_not_called()

    @patch("fundamental_fetch._text")
    def test_invalid_tickers_are_rejected_before_network(self, fetch):
        for exchange, symbol in [("other", "BTC"), ("psx", "../test"), ("mt5", ""), ("mt5", "https://host")]:
            with self.assertRaises(ValueError): fetch_context(exchange, symbol, NOW)
        fetch.assert_not_called()

    def test_binance_uses_provider_timestamps_and_retains_symbol(self):
        def response(url, params):
            if "fundingRate" in url:
                return json.dumps([dict(symbol="BTCUSDT", fundingRate="0.0004", fundingTime=int((NOW-pd.Timedelta(hours=2)).timestamp()*1000))])
            return fred_csv(params["id"])
        with patch("fundamental_fetch._text", side_effect=response):
            result = fetch_context("binance", "BTCUSDT", NOW)
        self.assertEqual(result["status"], "ready")
        funding = result["context"]["signals"][0]
        self.assertLess(funding["score"], 0)
        self.assertEqual(pd.Timestamp(funding["observed_at"]), NOW-pd.Timedelta(hours=2))
        self.assertEqual(funding["category"], "supply_demand")

    def test_wrong_symbol_or_stale_funding_excluded(self):
        for sym, timestamp in [("OTHER", NOW), ("BTCUSDT", NOW-pd.Timedelta(days=4))]:
            def response(url, params):
                if "fundingRate" in url:
                    return json.dumps([dict(symbol=sym, fundingRate="0.0004", fundingTime=int(timestamp.timestamp()*1000))])
                return fred_csv(params["id"])
            with patch("fundamental_fetch._text", side_effect=response):
                result = fetch_context("binance", "BTCUSDT", NOW)
            self.assertEqual(result["status"], "partial")
            self.assertEqual(len(result["context"]["signals"]), 1)

    @patch("fundamental_fetch._text", return_value='<table><tr><th></th><th>2026</th><th>2025</th></tr><tr><td>Sales</td><td></td><td>100</td></tr><tr><td>EPS</td><td><span>18.86</span></td><td>14.71</td></tr></table>')
    def test_psx_extracts_eps_and_discloses_timestamp_basis(self, _):
        result = fetch_context("psx", "HUBC", NOW)
        self.assertEqual(result["status"], "ready")
        signal = result["context"]["signals"][0]
        self.assertEqual(signal["value"], 18.86)
        self.assertGreater(signal["score"], 0)
        self.assertEqual(signal["data_as_of"], "Fiscal year 2026")
        self.assertIn("not publication time", signal["timestamp_basis"])

    @patch("fundamental_fetch._text", return_value='<table><tr><th></th><th>2021</th><th>2020</th></tr><tr><td>EPS</td><td>10</td><td>5</td></tr></table>')
    def test_old_psx_earnings_are_rejected(self, _):
        self.assertEqual(fetch_context("psx", "HUBC", NOW)["status"], "unavailable")

    def test_endpoint_returns_context_without_model_loading(self):
        import strategyfi_app as app
        with patch.object(app, "fetch_context", return_value={"status": "ready", "context": {"signals": []}}) as fetch, patch.object(app, "get_predictor") as model:
            r = app.app.test_client().get("/api/fundamental-context?exchange=mt5&symbol=XAUUSDm")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.headers["Cache-Control"], "no-store")
            fetch.assert_called_once_with("mt5", "XAUUSDm")
            model.assert_not_called()
        self.assertEqual(app.app.test_client().get("/api/fundamental-context?exchange=bad&symbol=X").status_code, 400)


if __name__ == "__main__":
    unittest.main()
