"""Offline behavioral coverage; never requires downloads or market access."""
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from master_inference import (COLS, fundamental_gears, normalize_path,
                              run_master, technical_sketch, validate_history)


def history(slope=0.2):
    c = 100 + np.arange(100) * slope
    return pd.DataFrame(dict(timestamps=pd.date_range("2026-01-01", periods=100, freq="15min"),
                             open=c - 0.1, high=c + 0.5, low=c - 0.5, close=c,
                             volume=np.ones(100) * 10, amount=c * 10))


def context(score):
    return dict(signals=[dict(exchange="mt5", symbol="TEST", category=k, score=score,
                             confidence=1, source="Fixture, not live evidence", summary="Test assessment",
                             observed_at="2026-01-01T00:00:00Z", expires_at="2026-12-31T00:00:00Z")
                         for k in ("macro", "policy")])


class Predictor:
    def __init__(self):
        self.calls = 0

    def predict(self, df, y_timestamp, **kwargs):
        self.calls += 1
        c = float(df.close.iloc[-1]) + np.arange(1, len(y_timestamp) + 1) * (-1 if self.calls == 1 else 1)
        return pd.DataFrame(dict(open=c, high=c+0.4, low=c-0.4, close=c,
                                 volume=10, amount=c*10), index=y_timestamp)


class MasterTests(unittest.TestCase):
    def run_engine(self, score=None, horizon=6, slope=0.2):
        d = history(slope)
        future = pd.date_range(d.timestamps.iloc[-1] + pd.Timedelta(minutes=15), periods=horizon, freq="15min")
        return run_master(Predictor(), d, future, context(score) if score is not None else {},
                          "mt5", "TEST", candidates=2, as_of="2026-06-01T00:00:00Z")

    def test_no_evidence_does_not_claim_alignment(self):
        chosen, raw, scenario, meta = self.run_engine()
        self.assertEqual(meta["state"], "unconfirmed")
        self.assertEqual(meta["fundamentals"]["status"], "unavailable")
        self.assertIsNone(scenario)
        self.assertGreater(chosen.close.iloc[-1], raw.close.iloc[-1])

    def test_alignment_selects_matching_independent_path(self):
        chosen, raw, scenario, meta = self.run_engine(1)
        self.assertEqual(meta["state"], "alignment")
        self.assertEqual(meta["selected_candidate"], 2)
        self.assertTrue(meta["selected_matches_direction"])
        self.assertIsNone(scenario)

    def test_conflict_produces_separate_bull_trap(self):
        chosen, raw, scenario, meta = self.run_engine(-1)
        self.assertEqual(meta["state"], "conflict")
        self.assertEqual(meta["selected_candidate"], 1)
        px = history().close.iloc[-1]
        self.assertGreater(scenario.close.iloc[0], px)
        self.assertLess(scenario.close.iloc[-1], px)
        self.assertFalse(chosen.equals(scenario))
        self.assertTrue((scenario.high >= scenario[["open", "close"]].max(axis=1)).all())
        self.assertTrue((scenario.low <= scenario[["open", "close"]].min(axis=1)).all())
        self.assertTrue(scenario.volume.equals(chosen.volume))

    def test_bear_trap_is_symmetric(self):
        _, _, scenario, meta = self.run_engine(1, slope=-0.2)
        px = history(-0.2).close.iloc[-1]
        self.assertEqual(meta["state"], "conflict")
        self.assertLess(scenario.close.iloc[0], px)
        self.assertGreater(scenario.close.iloc[-1], px)

    def test_short_horizon_cannot_fake_trap(self):
        _, _, scenario, meta = self.run_engine(-1, horizon=1)
        self.assertIsNone(scenario)
        self.assertIn("3", meta["scenario_note"])

    def test_expired_future_wrong_asset_and_unattributed_excluded(self):
        for field, value in (("expires_at", "2025-01-01T00:00:00Z"), ("observed_at", "2027-01-01T00:00:00Z"),
                             ("symbol", "OTHER"), ("source", ""), ("score", float("nan")), ("observed_at", "NaT")):
            with self.subTest(field=field):
                document = context(-1)
                for signal in document["signals"]:
                    signal[field] = value
                result = fundamental_gears(document, "mt5", "TEST", "2026-06-01T00:00:00Z")
                self.assertEqual(result["status"], "unavailable")
                self.assertEqual(result["direction"], 0)
                self.assertEqual(len(result["rejected"]), 2)

    def test_missing_categories_not_reweighted(self):
        doc = context(1)
        doc["signals"] = doc["signals"][:1]
        doc["signals"][0]["confidence"] = 0.5
        result = fundamental_gears(doc, "mt5", "TEST", "2026-06-01T00:00:00Z")
        self.assertAlmostEqual(result["score"], .15)
        self.assertEqual(result["direction"], 0)

    def test_duplicate_signals_do_not_amplify_category_weight(self):
        doc = context(1)
        a = fundamental_gears(doc, "mt5", "TEST", "2026-06-01T00:00:00Z")
        doc["signals"] *= 10
        b = fundamental_gears(doc, "mt5", "TEST", "2026-06-01T00:00:00Z")
        self.assertAlmostEqual(a["score"], b["score"])

    def test_history_rejects_bad_geometry_and_duplicates(self):
        for kind in ("geometry", "duplicates", "nan", "negative"):
            d = history()
            if kind == "geometry": d.loc[0, "high"] = 1
            if kind == "duplicates": d.loc[1, "timestamps"] = d.loc[0, "timestamps"]
            if kind == "nan": d.loc[0, "volume"] = np.nan
            if kind == "negative": d.loc[0, "low"] = -1
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                validate_history(d)

    def test_flat_market_is_neutral_and_finite(self):
        ta = technical_sketch(history(0))
        self.assertEqual(ta["direction"], 0)
        self.assertGreater(ta["atr"], 0)

    def test_decoder_repairs_reported(self):
        d = history().tail(2)[COLS].copy()
        d.loc[d.index[0], "high"] = 1
        d.loc[d.index[0], "volume"] = -1
        p, count = normalize_path(d)
        self.assertEqual(count, 1)
        self.assertTrue((p.high >= p.close).all())
        self.assertTrue((p.volume >= 0).all())

    def test_forecast_timestamps_cannot_overlap_history(self):
        d = history()
        with self.assertRaises(ValueError):
            run_master(Predictor(), d, d.timestamps.tail(3), {}, "mt5", "TEST")

    def test_unfinished_bar_is_excluded(self):
        import strategyfi_app as app
        d = history()
        d.loc[d.index[-1], "timestamps"] = pd.Timestamp.now(tz="UTC").tz_localize(None)
        with patch.object(app, "get_df", return_value=d), \
             patch.object(app, "get_predictor", return_value=Predictor()), \
             patch.object(app, "fundamentals", return_value=None):
            response = app.app.test_client().get("/api/forecast?exchange=binance&symbol=TEST&tf=15m&horizon=1&candidates=1")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["total"], 99)


class AppTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import strategyfi_app
        cls.module = strategyfi_app
        cls.client = strategyfi_app.app.test_client()

    def test_home_and_lazy_model(self):
        self.assertIsNone(self.module.predictor)
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertIn(b"Context-aware forecast", self.client.get("/").data)

    def test_invalid_requests_fail_before_data_fetch(self):
        base = dict(exchange="binance", symbol="TEST", tf="15m", horizon=3)
        for changes in (dict(exchange="bad"), dict(symbol="../x"), dict(tf="bad"), dict(horizon=0),
                        dict(candidates=6), dict(context=[])):
            with self.subTest(changes=changes), patch.object(self.module, "get_df") as fetch:
                r = self.client.post("/api/forecast", json=dict(base, **changes))
                self.assertEqual(r.status_code, 400)
                fetch.assert_not_called()

    def test_api_returns_selected_baseline_analysis_and_volume(self):
        with patch.object(self.module, "get_df", return_value=history()), \
             patch.object(self.module, "get_predictor", return_value=Predictor()), \
             patch.object(self.module, "fundamentals", return_value=None):
            r = self.client.post("/api/forecast", json=dict(exchange="binance", symbol="TEST", tf="15m", horizon=3, candidates=2))
        self.assertEqual(r.status_code, 200, r.data)
        d = r.get_json()
        self.assertEqual(len(d["fc"]), 3)
        self.assertEqual(len(d["baseline"]), 3)
        self.assertIn("volume", d["fc"][0])
        self.assertEqual(d["analysis"]["state"], "unconfirmed")

    def test_monotonic_rsi_is_100_and_flat_rsi_is_50(self):
        self.assertEqual(self.module.indicators(history()).rsi.iloc[-1], 100)
        self.assertEqual(self.module.indicators(history(0)).rsi.iloc[-1], 50)


if __name__ == "__main__":
    unittest.main()
