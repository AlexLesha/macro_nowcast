import json
import unittest
import zlib
from datetime import date
from unittest.mock import patch

import pandas as pd
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.db.historical_policy import APPEND_ONLY_MARKET_TABLES
from app.ingestion.institutional_etf_client import (
    INSTITUTIONAL_ETF_UNIVERSE,
    InstitutionalEtfClient,
    compute_leveraged_eod_rebalance,
    compute_net_flow_with_split_guard,
)
from app.models.db_models import CapitalFlowSnapshot, EtfConstituentWeight, EtfDailyFlow
from app.quant_engine.capital_flows_rotation_engine import (
    CapitalFlowsRotationEngine,
    classify_eisman_bucket,
)


def _make_memory_db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine)()


class TestInstitutionalEtfUniverseAndMath(unittest.TestCase):
    def test_universe_has_78_unique_crypto_free_etfs(self):
        self.assertEqual(len(INSTITUTIONAL_ETF_UNIVERSE), 78)
        crypto_ban = {"IBIT", "FBTC", "BITO", "ETHA", "GBTC", "MSTX", "CONL", "MSTR"}
        self.assertTrue(crypto_ban.isdisjoint(set(INSTITUTIONAL_ETF_UNIVERSE.keys())))
        valid_sleeves = {
            "CORE_INDEX",
            "GROWTH",
            "CYCLICAL",
            "SAFETY",
            "THEMATIC",
            "LEVERAGED_BULL",
            "LEVERAGED_BEAR",
            "SINGLE_STOCK_2X",
        }
        for tk, meta in INSTITUTIONAL_ETF_UNIVERSE.items():
            self.assertIn(meta["sleeve"], valid_sleeves, msg=f"Bad sleeve for {tk}")
            self.assertIn("leverage_factor", meta)
            self.assertIn("has_equity_holdings", meta)

    def test_policy_documents_append_only_tables(self):
        self.assertIn("etf_daily_flows", APPEND_ONLY_MARKET_TABLES)
        self.assertIn("etf_constituent_weights", APPEND_ONLY_MARKET_TABLES)

    def test_leveraged_eod_rebalance_formula(self):
        # Formula: AUM * L * (L - 1) * daily_return
        aum = 1_000_000_000.0
        r = 0.02
        self.assertAlmostEqual(compute_leveraged_eod_rebalance(aum, 3.0, r), 120_000_000.0, places=2)
        self.assertAlmostEqual(compute_leveraged_eod_rebalance(aum, -3.0, r), 240_000_000.0, places=2)
        self.assertAlmostEqual(compute_leveraged_eod_rebalance(aum, 2.0, r), 40_000_000.0, places=2)
        self.assertAlmostEqual(compute_leveraged_eod_rebalance(aum, -1.0, r), 40_000_000.0, places=2)
        self.assertEqual(compute_leveraged_eod_rebalance(aum, 1.0, r), 0.0)

    def test_split_anomaly_guard(self):
        # Normal creation: +2% shares
        flow, flag = compute_net_flow_with_split_guard(102.0, 100.0, 50.0, daily_volume=10.0)
        self.assertFalse(flag)
        self.assertEqual(flow, 100.0)

        # 2-for-1 split: +100% shares, delta >> 2x volume -> flagged and nulled
        flow_sp, flag_sp = compute_net_flow_with_split_guard(200.0, 100.0, 25.0, daily_volume=10.0)
        self.assertTrue(flag_sp)
        self.assertIsNone(flow_sp)


class TestAppendOnlyAndPfeEngine(unittest.TestCase):
    def test_append_only_daily_flows_and_weights(self):
        db = _make_memory_db()
        try:
            settled_dt = date(2026, 12, 18)
            db.add(
                EtfDailyFlow(
                    trade_date=settled_dt,
                    etf_ticker="SPY",
                    sleeve="CORE_INDEX",
                    leverage_factor=1.0,
                    close_price=600.0,
                    nav_price=600.0,
                    shares_outstanding=1_000_000.0,
                    aum_usd=600_000_000.0,
                    net_flow_usd=12345.0,
                    source_provider="SSGA",
                )
            )
            db.commit()

            idx = pd.to_datetime(["2026-12-17", "2026-12-18"])
            fake_cols = pd.MultiIndex.from_product([["Close", "Volume"], ["SPY"]])
            fake_px = pd.DataFrame(
                [[595.0, 50_000_000.0], [605.0, 55_000_000.0]],
                index=idx,
                columns=fake_cols,
            )
            with patch("app.ingestion.institutional_etf_client.yf.download", return_value=fake_px):
                res = InstitutionalEtfClient.sync_daily_etf_flows(db)

            self.assertEqual(res["skipped_existing"], 1)
            row = db.query(EtfDailyFlow).filter_by(etf_ticker="SPY", trade_date=settled_dt).one()
            # Existing settled close & flow MUST remain untouched
            self.assertEqual(row.close_price, 600.0)
            self.assertEqual(row.net_flow_usd, 12345.0)
        finally:
            db.close()

    def test_eisman_taxonomy_deterministic(self):
        self.assertEqual(
            classify_eisman_bucket(0.65, 3.0, 30.0, 18.0, 22.0, "Consumer Staples", "Food Retail"),
            "SAFETY",
        )
        self.assertEqual(
            classify_eisman_bucket(1.45, 28.0, 72.0, 32.0, 28.0, "Information Technology", "Semiconductors"),
            "GROWTH",
        )
        self.assertEqual(
            classify_eisman_bucket(1.20, 4.0, 25.0, 12.0, 20.0, "Industrials", "Machinery"),
            "CYCLICAL",
        )

    def test_pfe_super_node_and_snapshot_zlib_dedup(self):
        db = _make_memory_db()
        try:
            as_of = date(2026, 12, 18)
            for etf, stock, wt in [
                ("SPY", "TESTCO", 3.5),
                ("XLK", "TESTCO", 5.0),
                ("XLP", "TESTCO", 2.5),
                ("SPY", "PEERCO", 1.5),
                ("XLK", "PEERCO", 1.2),
            ]:
                db.add(
                    EtfConstituentWeight(
                        as_of_date=as_of,
                        etf_ticker=etf,
                        stock_ticker=stock,
                        weight_pct=wt,
                        source_provider="SSGA",
                    )
                )
            db.commit()

            fake_dates = pd.date_range("2026-10-01", "2026-12-18", freq="B")
            proxy_df = pd.DataFrame(
                {
                    "SPY": [1e9] * len(fake_dates),
                    "XLK": [5e8] * len(fake_dates),
                    "XLP": [2e8] * len(fake_dates),
                },
                index=fake_dates,
            )
            fake_cols = pd.MultiIndex.from_product([["Close", "Volume"], ["TESTCO", "PEERCO", "SPY"]])
            fake_px = pd.DataFrame(
                [[100.0, 50.0, 600.0, 1_000_000.0, 500_000.0, 10_000_000.0]] * 30,
                index=pd.date_range("2026-11-01", periods=30, freq="B"),
                columns=fake_cols,
            )
            fake_funds = {
                "TESTCO": {
                    "sector": "Information Technology",
                    "industry": "Semiconductors",
                    "free_float_cap_usd": 100_000_000_000.0,
                    "beta_1y": 1.3,
                    "rev_growth_yoy_pct": 25.0,
                    "gross_margin_pct": 65.0,
                    "forward_pe": 30.0,
                },
                "PEERCO": {
                    "sector": "Industrials",
                    "industry": "Machinery",
                    "free_float_cap_usd": 50_000_000_000.0,
                    "beta_1y": 1.1,
                    "rev_growth_yoy_pct": 5.0,
                    "gross_margin_pct": 30.0,
                    "forward_pe": 16.0,
                },
            }

            with (
                patch.object(CapitalFlowsRotationEngine, "_load_bootstrap_proxy_panel", return_value=(proxy_df, as_of)),
                patch.object(CapitalFlowsRotationEngine, "_load_constituent_fundamentals", return_value=fake_funds),
                patch("app.quant_engine.capital_flows_rotation_engine.yf.download", return_value=fake_px),
            ):
                snap1 = CapitalFlowsRotationEngine.compute_and_persist_snapshot(db)
                snap2 = CapitalFlowsRotationEngine.compute_and_persist_snapshot(db)

            self.assertTrue(snap1["persisted"])
            self.assertFalse(snap2["persisted"])
            self.assertEqual(snap1["flow_mode"], "BOOTSTRAP_PRICE_PROXY")
            self.assertGreater(snap1["warmup_days_remaining"], 0)
            self.assertTrue(any(n["ticker"] == "TESTCO" for n in snap1["super_nodes"]))

            db_snap = db.query(CapitalFlowSnapshot).filter_by(as_of_date=as_of).one()
            decoded = json.loads(zlib.decompress(db_snap.payload_zlib).decode("utf-8"))
            self.assertEqual(decoded["flow_mode"], "BOOTSTRAP_PRICE_PROXY")
            self.assertEqual(db_snap.semantic_hash, snap1["semantic_hash"])
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
