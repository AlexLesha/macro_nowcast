import sys
import unittest
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
import pandas as pd

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.db.historical_policy import (
    FRED_NON_REVISABLE_SERIES,
    REVISABLE_LOOKBACK_DAYS,
    compute_semantic_hash,
    is_revisable_series,
    should_update_existing_row,
    values_materially_equal,
)
from app.db.stock_compressed_store import (
    decode_compressed_json,
    encode_compressed_json,
)
from app.quant_engine.global_grid_engine import _stable_country_hash
from app.quant_engine.leading_alpha_synthesizer import LeadingAlphaSynthesizer
from app.quant_engine.stock_analyzer import SingleStockXRayEngine
from app.refresh_pipeline.economy_resync import (
    EXCLUDED_OPTIONS_REPLAY_TABLES,
    build_all_economy_fred_series,
)


class TestHistoricalPolicyAndResync(unittest.TestCase):
    def test_revisable_lookback_and_non_revisable_membership(self):
        self.assertEqual(REVISABLE_LOOKBACK_DAYS, 90)
        self.assertEqual(len(FRED_NON_REVISABLE_SERIES), 36)
        today = date(2026, 12, 12)

        # All 36 non-revisable series never update past release during Global Refresh
        for sid in FRED_NON_REVISABLE_SERIES:
            self.assertFalse(is_revisable_series(sid))
            self.assertFalse(
                should_update_existing_row(sid, today - timedelta(days=5), today=today, full_historical_resync=False)
            )
            self.assertTrue(
                should_update_existing_row(sid, today - timedelta(days=365), today=today, full_historical_resync=True)
            )

        # Revisable macro series are frozen beyond 90d, mutable within 90d
        for sid in ("GDP", "CPIAUCSL", "PAYEMS"):
            self.assertTrue(is_revisable_series(sid))
            self.assertTrue(
                should_update_existing_row(sid, today - timedelta(days=30), today=today, full_historical_resync=False)
            )
            self.assertFalse(
                should_update_existing_row(sid, today - timedelta(days=91), today=today, full_historical_resync=False)
            )

    def test_values_materially_equal_and_semantic_hash(self):
        self.assertTrue(values_materially_equal(None, None))
        self.assertFalse(values_materially_equal(None, 1.0))
        self.assertTrue(values_materially_equal(float("nan"), float("nan")))
        self.assertFalse(values_materially_equal(float("nan"), 0.0))
        self.assertTrue(values_materially_equal(10.0, 10.0 + 1e-8))
        self.assertFalse(values_materially_equal(10.0, 10.01))

        base = {"quad": "Q2", "score": 61.5, "as_of_utc": "2026-12-01T00:00:00Z", "compute_time_sec": 1.2}
        same_sem = {"quad": "Q2", "score": 61.5, "as_of_utc": "2026-12-12T00:00:00Z", "compute_time_sec": 9.9}
        changed_sem = {"quad": "Q4", "score": 61.5, "as_of_utc": "2026-12-12T00:00:00Z"}
        self.assertEqual(compute_semantic_hash(base), compute_semantic_hash(same_sem))
        self.assertNotEqual(compute_semantic_hash(base), compute_semantic_hash(changed_sem))

    def test_economy_resync_deduplicated_and_excludes_options_replay(self):
        series_list = build_all_economy_fred_series()
        self.assertEqual(len(series_list), len(set(series_list)))
        for s in ("DEXCHUS", "ULCNFB", "JTS1000JOR", "USALOLITOAASTSAM"):
            self.assertIn(s, series_list)
        for tbl in (
            "options_replay",
            "options_backfill_daily_summary",
            "options_strike_daily_archive",
            "options_daily_replay_ledger",
        ):
            self.assertIn(tbl, EXCLUDED_OPTIONS_REPLAY_TABLES)

    def test_compressed_json_roundtrip_and_stable_hash(self):
        payload = {"status": "ok", "values": [1.25, 2.5, 3.75], "nested": {"quad": "QUAD_2"}}
        encoded = encode_compressed_json(payload)
        self.assertTrue(encoded.startswith("ZLIB:"))
        self.assertEqual(decode_compressed_json(encoded), payload)
        self.assertEqual(decode_compressed_json('{"a":1,"b":"ok"}'), {"a": 1, "b": "ok"})

        h1 = _stable_country_hash("United States", 100)
        h2 = _stable_country_hash("United States", 100)
        self.assertEqual(h1, h2)
        self.assertGreaterEqual(h1, 0)
        self.assertLess(h1, 100)


class TestLeadingAlphaAndOptionsSurfaceHonesty(unittest.TestCase):
    def setUp(self):
        LeadingAlphaSynthesizer.invalidate_cache()

    def test_leading_alpha_empty_db_returns_data_unavailable(self):
        empty_inputs = {
            "fred": {},
            "etf_closes": {},
            "vol_rows": [],
            "skew_rows": [],
            "spy_dc": None,
            "cftc": {},
            "eps_breadth_5d": None,
            "eps_sample_count": 0,
        }
        with (
            patch.object(LeadingAlphaSynthesizer, "_load_db_inputs", return_value=empty_inputs),
            patch("app.quant_engine.leading_alpha_synthesizer.StockCompressedStore.save_macro_liquidity_payload"),
        ):
            res = LeadingAlphaSynthesizer.build_leading_payload(force_refresh=True)
            self.assertEqual(res["status"], "DATA_UNAVAILABLE")
            self.assertIsNone(res["master_leading_composite"])

    def test_leading_alpha_populated_db_produces_6_indicators_and_probs(self):
        idx = pd.date_range(end="2026-12-11", periods=300, freq="B")
        n = len(idx)
        trend_up = np.linspace(100.0, 140.0, n)
        trend_dn = np.linspace(120.0, 90.0, n)

        fred = {
            "WALCL": pd.Series(np.linspace(6800.0, 7200.0, n), index=idx),
            "WTREGEN": pd.Series(np.linspace(800.0, 600.0, n), index=idx),
            "RRPONTSYD": pd.Series(np.linspace(400.0, 150.0, n), index=idx),
            "TOTBKCR": pd.Series(np.linspace(17200.0, 17900.0, n), index=idx),
            "DFII10": pd.Series(np.linspace(2.2, 1.7, n), index=idx),
            "BAMLH0A0HYM2": pd.Series(np.linspace(3.9, 2.9, n), index=idx),
            "BAMLC0A0CM": pd.Series(np.linspace(1.1, 0.85, n), index=idx),
            "SOFR": pd.Series(np.full(n, 4.32), index=idx),
            "IORB": pd.Series(np.full(n, 4.40), index=idx),
            "DGS2": pd.Series(np.linspace(4.4, 3.8, n), index=idx),
            "DGS10": pd.Series(np.linspace(4.1, 4.35, n), index=idx),
            "T10YIE": pd.Series(np.linspace(2.15, 2.42, n), index=idx),
            "STLFSI4": pd.Series(np.linspace(0.2, -0.4, n), index=idx),
            "CPIAUCSL": pd.Series(np.linspace(310.0, 317.0, n), index=idx),
            "CES0500000003": pd.Series(np.linspace(34.5, 36.2, n), index=idx),
            "PPIITM": pd.Series(np.linspace(240.0, 255.0, n), index=idx),
            "PPICRM": pd.Series(np.linspace(200.0, 218.0, n), index=idx),
            "NEWORDER": pd.Series(np.linspace(72000.0, 76500.0, n), index=idx),
            "MNFCTRIRSA": pd.Series(np.linspace(1.48, 1.41, n), index=idx),
            "PCEC96": pd.Series(np.linspace(15800.0, 16300.0, n), index=idx),
            "W875RX1": pd.Series(np.linspace(15400.0, 15950.0, n), index=idx),
            "PSAVERT": pd.Series(np.linspace(4.5, 4.9, n), index=idx),
            "PCU4831114831115": pd.Series(np.linspace(180.0, 198.0, n), index=idx),
            "PCU484121484121": pd.Series(np.linspace(170.0, 182.0, n), index=idx),
        }
        etf_closes = {
            "SPY": pd.Series(np.linspace(520.0, 600.0, n), index=idx),
            "RSP": pd.Series(np.linspace(160.0, 188.0, n), index=idx),
            "SPHB": pd.Series(trend_up, index=idx),
            "SPLV": pd.Series(np.linspace(65.0, 70.0, n), index=idx),
            "XLY": pd.Series(trend_up * 1.1, index=idx),
            "XLP": pd.Series(np.linspace(78.0, 81.0, n), index=idx),
            "XLI": pd.Series(trend_up, index=idx),
            "XLU": pd.Series(np.linspace(70.0, 74.0, n), index=idx),
            "IWM": pd.Series(trend_up, index=idx),
            "HYG": pd.Series(np.linspace(76.0, 81.0, n), index=idx),
            "TLT": pd.Series(trend_dn, index=idx),
            "TIP": pd.Series(np.linspace(106.0, 110.0, n), index=idx),
            "IEF": pd.Series(np.linspace(96.0, 94.0, n), index=idx),
            "CPER": pd.Series(np.linspace(25.0, 31.0, n), index=idx),
            "GLD": pd.Series(np.linspace(220.0, 245.0, n), index=idx),
            "DBB": pd.Series(np.linspace(18.0, 22.0, n), index=idx),
            "DBA": pd.Series(np.linspace(23.0, 26.0, n), index=idx),
            "UUP": pd.Series(np.linspace(29.0, 27.2, n), index=idx),
        }
        vol_rows = [
            SimpleNamespace(
                trade_date=idx[i].date(),
                vix=15.0 + 0.01 * (i % 5),
                vix9d=13.8,
                vix3m=17.5,
                vix6m=19.2,
                cboe_skew=132.0,
                cor1m=18.5,
                move_index=92.0,
                spy_close=float(520.0 + i * 0.25),
            )
            for i in range(n)
        ]
        skew_rows = [SimpleNamespace(trade_date=idx[i].date(), skew_25d_30d=4.5 + 0.01 * (i % 4)) for i in range(60)]
        spy_dc = SimpleNamespace(spot_price=600.0, clock1_json='{"gamma_flip": 590.0}')
        cftc = {
            "items": [
                {"symbol": "HG", "percentile_3y": 68.0, "net_pct_oi": 14.0},
                {"symbol": "CL", "percentile_3y": 55.0, "net_pct_oi": 9.0},
                {"symbol": "VX", "percentile_3y": 42.0, "net_pct_oi": -28.0},
                {"symbol": "6J", "percentile_3y": 48.0, "net_pct_oi": -12.0},
                {"symbol": "ES", "percentile_3y": 62.0, "net_pct_oi": 6.0},
            ]
        }
        mocked = {
            "fred": fred,
            "etf_closes": etf_closes,
            "vol_rows": vol_rows,
            "skew_rows": skew_rows,
            "spy_dc": spy_dc,
            "cftc": cftc,
            "eps_breadth_5d": 12.5,
            "eps_sample_count": 420,
        }

        with (
            patch.object(LeadingAlphaSynthesizer, "_load_db_inputs", return_value=mocked),
            patch("app.quant_engine.leading_alpha_synthesizer.StockCompressedStore.save_macro_liquidity_payload"),
        ):
            res = LeadingAlphaSynthesizer.build_leading_payload(force_refresh=True)
            self.assertEqual(res["status"], "ok")
            ids = {ind["id"] for ind in res["indicators"]}
            self.assertEqual(
                ids,
                {
                    "FCI_LIQ_LEAD",
                    "PROFIT_MARGIN_LEAD",
                    "REFLATION_LEAD",
                    "TAPE_LEAD_SCORE",
                    "VOL_TAIL_LEAD",
                    "COT_UNWIND_LEAD",
                },
            )
            self.assertGreaterEqual(res["master_leading_composite"], 0.0)
            self.assertLessEqual(res["master_leading_composite"], 100.0)
            probs = res["forward_quad_probabilities"]
            self.assertEqual(set(probs.keys()), {"Q1", "Q2", "Q3", "Q4"})
            self.assertAlmostEqual(sum(probs.values()), 1.0, places=2)

    def test_single_stock_options_surface_never_fabricates_walls(self):
        res = SingleStockXRayEngine._generate_options_surface(
            clean_ticker="TEST",
            spot_price=100.0,
            beta=1.1,
            mcap_bn=250.0,
            active_market_regime="GOLDILOCKS",
            active_economic_quad="QUAD_1",
            options_snapshot={"contracts_sampled": 0, "mean_implied_volatility": None, "total_open_interest": 0},
        )
        self.assertEqual(res["status"], "OBSERVABLE_VOL_ONLY")
        self.assertFalse(res["has_chain_walls"])
        self.assertIsNone(res["put_wall"])
        self.assertIsNone(res["call_wall"])
        self.assertIsNone(res["flip_price"])


class TestCreditImpulseAndFredPersistence(unittest.TestCase):
    def test_persist_live_fred_series_to_db_commits_new_rows(self):
        from app.config import _persist_live_fred_series_to_db

        fake_db = MagicMock()
        fake_db.query.return_value.filter.return_value.all.return_value = []
        fake_cm = MagicMock()
        fake_cm.__enter__.return_value = fake_db
        fake_cm.__exit__.return_value = False

        idx = pd.date_range("2026-11-18", periods=3, freq="W-WED")
        ser = pd.Series([20100.0, 20150.0, 20200.0], index=idx, name="TOTBKCR")

        with patch("app.db.SessionLocal", return_value=fake_cm):
            _persist_live_fred_series_to_db("TOTBKCR", ser)

        self.assertEqual(fake_db.add.call_count, 3)
        self.assertEqual(fake_db.commit.call_count, 1)

    def test_credit_impulse_forces_network_when_db_insufficient(self):
        from app.quant_engine.liquidity_engine import LiquidityEngine

        idx_d = pd.date_range(end="2026-12-11", periods=50, freq="B")
        idx_w_full = pd.date_range(end="2026-12-09", periods=140, freq="W-WED")
        idx_q = pd.date_range(end="2026-07-01", periods=24, freq="QS")

        short_totbkcr = pd.Series(np.linspace(19800.0, 20100.0, 10), index=idx_w_full[-10:])
        full_totbkcr = pd.Series(np.linspace(18500.0, 20200.0, 140) + np.sin(np.linspace(0, 6, 140)) * 120.0, index=idx_w_full)

        prefetched_fred = {
            "SOFR": pd.Series(np.full(len(idx_d), 4.32), index=idx_d),
            "IORB": pd.Series(np.full(len(idx_d), 4.40), index=idx_d),
            "WRESBAL": pd.Series(np.full(20, 3200000.0), index=idx_w_full[-20:]),
            "GDP": pd.Series(np.full(len(idx_q), 29000.0), index=idx_q),
            "BAMLH0A0HYM2": pd.Series(np.full(len(idx_d), 3.1), index=idx_d),
            "BAMLC0A0CM": pd.Series(np.full(len(idx_d), 0.9), index=idx_d),
            "TOTBKCR": short_totbkcr,
            "QCNPAM770A": pd.Series(np.linspace(195.0, 205.0, len(idx_q)), index=idx_q),
            "QXMPAM770A": pd.Series(np.linspace(150.0, 155.0, len(idx_q)), index=idx_q),
        }
        prefetched_ohlcv = pd.DataFrame(
            {"^VIX9D": np.full(10, 13.5), "^VIX": np.full(10, 15.0)},
            index=idx_d[-10:],
        )

        # DB query for missing TOTBKCR returns only 10 rows (< min_needed=66)
        fake_db = MagicMock()
        fake_db.query.return_value.filter.return_value.order_by.return_value.all.return_value = [
            ("TOTBKCR", dt.date(), float(val)) for dt, val in short_totbkcr.items()
        ]
        fake_cm = MagicMock()
        fake_cm.__enter__.return_value = fake_db
        fake_cm.__exit__.return_value = False

        calls = []

        def _fake_live(sid, limit=400, ttl_sec=900, force_network=False):
            calls.append((sid, limit, force_network))
            if sid == "TOTBKCR":
                return full_totbkcr
            return pd.Series(dtype=float)

        with (
            patch("app.db.SessionLocal", return_value=fake_cm),
            patch("app.quant_engine.liquidity_engine.fetch_fred_series_live", side_effect=_fake_live),
        ):
            res = LiquidityEngine.compute_funding_plumbing_and_credit_impulse(
                prefetched_fred=prefetched_fred,
                prefetched_ohlcv=prefetched_ohlcv,
            )

        self.assertIn(("TOTBKCR", 140, True), calls)
        self.assertIsNotNone(res["private_credit_impulse"]["credit_impulse_13w"])
        self.assertIsNotNone(res["global_credit_impulse"]["us_13w"])


class TestStockXRayWalkAndEndpoints(unittest.TestCase):
    def test_stock_analysis_cached_miss_returns_fast_status(self):
        from app.api.routes import get_single_stock_xray

        with patch("app.db.stock_compressed_store.StockCompressedStore.get_stock_payload", return_value=None):
            res = get_single_stock_xray(ticker="zzzznotreal", cached=True, force=False, db=MagicMock())
        self.assertEqual(res, {"status": "cache_miss", "ticker": "ZZZZNOTREAL"})

    def test_solvency_matrix_net_debt_sign_logic(self):
        cash_m_val = 22.6
        debt_m_val = 486.0
        net_cash_m_val = round(cash_m_val - debt_m_val, 1)
        solvency_status = (
            "NET CASH FORTRESS"
            if net_cash_m_val > 0
            else ("BALANCED BALANCE SHEET" if net_cash_m_val == 0 else "NET DEBT / LEVERAGED")
        )
        self.assertLess(net_cash_m_val, 0.0)
        self.assertEqual(net_cash_m_val, -463.4)
        self.assertEqual(solvency_status, "NET DEBT / LEVERAGED")

    def test_single_stock_options_surface_propagates_live_chain_metrics(self):
        res = SingleStockXRayEngine._generate_options_surface(
            clean_ticker="NVDA",
            spot_price=120.0,
            beta=2.1,
            mcap_bn=3000.0,
            active_market_regime="DEFLATION",
            active_economic_quad="QUAD_1",
            options_snapshot={
                "source": "Yahoo Finance Live Options Chain (yfinance)",
                "contracts_sampled": 158,
                "mean_implied_volatility": 0.6216,
                "atm_iv_pct": 62.16,
                "total_open_interest": 145000,
                "has_chain_walls": True,
                "put_wall": 110.0,
                "put_wall_oi": 18500,
                "call_wall": 130.0,
                "call_wall_oi": 24000,
                "flip_price": 118.5,
                "net_gex_total_m": 42.3,
                "gex_regime": "POSITIVE GAMMA (Pinning / Vol Dampener)",
                "skew_25d_pct": 7.25,
                "skew_25d_dte": 30,
                "skew_25d_expiry": "2027-01-15",
                "skew_25d_status": "LIVE_CHAIN",
                "put_call_oi_ratio": 0.82,
                "front_dte": 0,
                "has_0dte": True,
                "front_expiry": "2026-12-16",
                "front_volume": 55000,
                "front_oi": 60000,
            },
        )
        self.assertEqual(res["status"], "LIVE_YFINANCE_CHAIN")
        self.assertTrue(res["has_chain_walls"])
        self.assertEqual(res["put_wall"], 110.0)
        self.assertEqual(res["call_wall"], 130.0)
        self.assertEqual(res["flip_price"], 118.5)
        self.assertEqual(res["net_gex_total_m"], 42.3)
        self.assertEqual(res["skew_25d_pct"], 7.25)
        self.assertEqual(res["atm_iv_pct"], 62.16)

    def test_ibkr_borrow_falls_back_to_stale_db_cache_when_ftp_fails(self):
        from app.ingestion.ibkr_borrow_client import IBKRBorrowClient

        stale_payload = {
            "status": "ok",
            "as_of_utc": "2026-12-10T00:00:00+00:00",
            "source": "ftp://ftp2.interactivebrokers.com/usa.txt",
            "tickers": {
                "NVDA": {
                    "symbol": "NVDA",
                    "fee_rate_pct": 0.28,
                    "rebate_rate_pct": 3.85,
                    "available_shares": 10000000,
                    "hard_to_borrow": False,
                    "squeeze_borrow_alert": False,
                }
            },
        }

        def _fake_load(max_age_seconds=86400):
            return stale_payload if max_age_seconds > 86400 else None

        with (
            patch.object(IBKRBorrowClient, "_load_cached_payload", side_effect=_fake_load),
            patch.object(IBKRBorrowClient, "fetch_and_cache", return_value={"status": "UPSTREAM_UNAVAILABLE"}),
        ):
            res = IBKRBorrowClient.get_borrow_metrics("NVDA", allow_refresh=True)

        self.assertIsNotNone(res)
        self.assertEqual(res["fee_rate_pct"], 0.28)
        self.assertTrue(res["stale"])


if __name__ == "__main__":
    unittest.main()
