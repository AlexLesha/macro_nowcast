import json
import unittest
import zlib
from datetime import date, timedelta
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.db.historical_policy import APPEND_ONLY_SETTLED_TABLES, SLOW_STRUCTURAL_DB_TABLES
from app.ingestion.institutional_etf_client import (
    InstitutionalEtfClient,
    seed_etf_universe_registry_if_empty,
)
from app.main import app
from app.models.db_models import (
    CapitalFlowSnapshot,
    EtfConstituentWeight,
    EtfOptionsPairingHistory,
    EtfUniverseRegistry,
    MacroSeries,
    RotationTransitionLedger,
)
from app.models.gics_seed import seed_gics_industries
from app.quant_engine import capital_flows_rotation_engine as cf_rot
from app.quant_engine import options_flow_pairing as ofp
from app.quant_engine.capital_flows_rotation_engine import CapitalFlowsRotationEngine
from app.quant_engine.capital_flows_workstation_engine import CapitalFlowsWorkstationEngine
from app.quant_engine.options_flow_pairing import OptionsFlowPairingEngine, _get_live_risk_free_rate
from app.quant_engine.risk_budget_engine import RiskBudgetEngine


def _make_memory_db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine)()


class TestPhase5C1CapitalFlowsWorkstation(unittest.TestCase):
    def test_etf_universe_registry_seed_idempotent(self):
        db = _make_memory_db()
        try:
            inserted_1 = seed_etf_universe_registry_if_empty(db)
            inserted_2 = seed_etf_universe_registry_if_empty(db)
            self.assertGreaterEqual(inserted_1, 78)
            self.assertEqual(inserted_2, 0)

            rows = db.query(EtfUniverseRegistry).all()
            self.assertEqual(len(rows), inserted_1)

            gics_etfs = {
                r.etf_ticker for r in rows if r.primary_gics_sector is not None
            }
            expected_11 = {"XLK", "XLF", "XLI", "XLE", "XLV", "XLP", "XLU", "XLC", "XLY", "XLB", "XLRE"}
            self.assertTrue(expected_11.issubset(gics_etfs))
            self.assertIn("SMH", gics_etfs)

            # Policy registration check
            self.assertIn("etf_options_pairing_history", APPEND_ONLY_SETTLED_TABLES)
            self.assertIn("rotation_transition_ledger", APPEND_ONLY_SETTLED_TABLES)
            self.assertIn("etf_universe_registry", SLOW_STRUCTURAL_DB_TABLES)
        finally:
            db.close()

    def test_no_hardcoded_rf_or_static_dicts(self):
        # Assert removed static constants do not exist
        for attr in ("SLEEVE_FLOW_GROUPS", "_DEFENSIVE_GICS_KEYWORDS"):
            self.assertFalse(hasattr(cf_rot, attr), msg=f"Unexpected static attr {attr} on capital_flows_rotation_engine")
        for attr in ("_RISK_FREE_FALLBACK", "SECTOR_TO_PRIMARY_ETF", "KEY_ROTATION_ETFS"):
            self.assertFalse(hasattr(ofp, attr), msg=f"Unexpected static attr {attr} on options_flow_pairing")

        db = _make_memory_db()
        try:
            # Empty DB returns None (never 0.045)
            self.assertIsNone(_get_live_risk_free_rate(db))

            # Populated DGS3MO returns exact live decimal
            db.add(MacroSeries(series_id="DGS3MO", source="FRED", date=date(2026, 12, 18), value=4.25))
            db.commit()
            self.assertAlmostEqual(_get_live_risk_free_rate(db), 0.0425, places=6)
        finally:
            db.close()

    def test_weight_drift_calculation(self):
        db = _make_memory_db()
        try:
            t_now = date(2026, 12, 18)
            t_4w = t_now - timedelta(days=28)
            db.add_all([
                EtfConstituentWeight(as_of_date=t_4w, etf_ticker="XLK", stock_ticker="DRIFTCO", weight_pct=4.0, source_provider="SSGA"),
                EtfConstituentWeight(as_of_date=t_now, etf_ticker="XLK", stock_ticker="DRIFTCO", weight_pct=5.25, source_provider="SSGA"),
                EtfConstituentWeight(as_of_date=t_now, etf_ticker="XLK", stock_ticker="NEWCO", weight_pct=2.0, source_provider="SSGA"),
            ])
            db.commit()

            drift = CapitalFlowsRotationEngine.compute_weight_drift(db, ["DRIFTCO", "NEWCO"])
            self.assertAlmostEqual(drift["DRIFTCO"]["weight_drift_4w_bps"], 125.0, places=2)
            self.assertEqual(drift["DRIFTCO"]["drift_status"], "ACTIVE_4W")
            self.assertIsNone(drift["NEWCO"]["weight_drift_4w_bps"])
            self.assertEqual(drift["NEWCO"]["drift_status"], "WARMING_UP")
        finally:
            db.close()

    def test_append_only_pairing_history_and_transition_ledger(self):
        db = _make_memory_db()
        try:
            today = date(2026, 12, 21)
            past = today - timedelta(days=1)

            # Seed settled past row & today row
            past_item = [{
                "etf_ticker": "SPY",
                "sleeve": "CORE_INDEX",
                "flow_z_5d": 0.5,
                "flow_z_20d": 0.4,
                "atm_iv30": 15.0,
                "iv30_pctile": 35.0,
                "rr_25d_skew": 3.0,
                "call_put_oi_ratio_30d": 1.1,
                "pairing_signal": "NEUTRAL",
            }]
            OptionsFlowPairingEngine.upsert_etf_options_pairing_history(db, past, past_item, today=today)
            OptionsFlowPairingEngine.upsert_etf_options_pairing_history(db, today, past_item, today=today)

            # Attempt to overwrite settled past date -> MUST stay untouched
            mutated_item = [{**past_item[0], "pairing_signal": "CROWDED_EXHAUSTION", "flow_z_5d": 2.9}]
            w_past = OptionsFlowPairingEngine.upsert_etf_options_pairing_history(db, past, mutated_item, today=today)
            self.assertEqual(w_past, 0)
            past_row = db.query(EtfOptionsPairingHistory).filter_by(etf_ticker="SPY", as_of_date=past).one()
            self.assertEqual(past_row.pairing_label, "NEUTRAL")
            self.assertAlmostEqual(past_row.flow_z_5d, 0.5, places=3)

            # Unchanged today -> skip write
            w_same = OptionsFlowPairingEngine.upsert_etf_options_pairing_history(db, today, past_item, today=today)
            self.assertEqual(w_same, 0)

            # Changed today -> update allowed
            w_changed = OptionsFlowPairingEngine.upsert_etf_options_pairing_history(db, today, mutated_item, today=today)
            self.assertEqual(w_changed, 1)
            today_row = db.query(EtfOptionsPairingHistory).filter_by(etf_ticker="SPY", as_of_date=today).one()
            self.assertEqual(today_row.pairing_label, "CROWDED_EXHAUSTION")

            # RotationTransitionLedger append-only behavior
            pb1 = {
                "active_regime": "PASSIVE_GROWTH_GRIND",
                "convergence_status": "FULL_CONFIRMATION",
                "tactical_next_regime": "PASSIVE_GROWTH_CONTINUATION",
                "structural_next_regime": "STRUCTURAL_GROWTH_EXPANSION",
                "primary_tripwire": "Negative Gamma Flip",
                "tripwire_distance_pct": 55.0,
            }
            pb2 = {**pb1, "convergence_status": "DANGEROUS_DIVERGENCE"}
            self.assertTrue(CapitalFlowsWorkstationEngine.upsert_rotation_transition_ledger(db, past, pb1, today=today))
            self.assertFalse(CapitalFlowsWorkstationEngine.upsert_rotation_transition_ledger(db, past, pb2, today=today))
            self.assertEqual(db.query(RotationTransitionLedger).filter_by(as_of_date=past).one().convergence_status, "FULL_CONFIRMATION")

            self.assertTrue(CapitalFlowsWorkstationEngine.upsert_rotation_transition_ledger(db, today, pb1, today=today))
            self.assertFalse(CapitalFlowsWorkstationEngine.upsert_rotation_transition_ledger(db, today, pb1, today=today))
            self.assertTrue(CapitalFlowsWorkstationEngine.upsert_rotation_transition_ledger(db, today, pb2, today=today))
            self.assertEqual(db.query(RotationTransitionLedger).filter_by(as_of_date=today).one().convergence_status, "DANGEROUS_DIVERGENCE")
        finally:
            db.close()

    def test_convergence_dangerous_divergence_trigger(self):
        db = _make_memory_db()
        try:
            seed_gics_industries(db)
            seed_etf_universe_registry_if_empty(db)
            gms_red = {
                "early_risk_off_circuit_breaker": {"status": "RED", "sofr_iorb_spread_bps": 14.0, "hy_oas_chg_20d_bps": 58.0},
                "regime": {"active_regime_label": "GOLDILOCKS", "forty_two_macro_grid": "GOLDILOCKS"},
                "kiss_lite_summary": {"is_risk_on": True, "actual_exposures_pct": {"equities": 55.0}, "roro_days_in_state": 10},
            }
            conv = CapitalFlowsWorkstationEngine.build_convergence_matrix(
                db,
                gms=gms_red,
                flow_snap={"rotation_regime": "PASSIVE_GROWTH_GRIND"},
                batch_caches={},
            )
            self.assertEqual(conv["convergence_status"], "DANGEROUS_DIVERGENCE")
            self.assertEqual(conv["pillars"]["funding_plumbing"]["circuit_breaker_level"], "RED")
        finally:
            db.close()

    def test_workstation_and_log_signal_endpoints(self):
        client = TestClient(app)
        fake_ws = {
            "status": "ok",
            "rotation_regime": "PASSIVE_GROWTH_GRIND",
            "convergence_matrix": {"convergence_status": "FULL_CONFIRMATION"},
        }
        fake_sig = {"id": 1, "ticker": "NVDA", "engine_source": "CAPITAL_FLOWS_M6", "direction": "LONG"}
        with (
            patch.object(CapitalFlowsWorkstationEngine, "build_workstation_payload", return_value=fake_ws),
            patch.object(RiskBudgetEngine, "log_signal", return_value=fake_sig) as mock_log,
        ):
            r_ws = client.get("/api/v1/capital-flows/workstation")
            r_log = client.post(
                "/api/v1/capital-flows/log-signal",
                json={"ticker": "NVDA", "entry_price": 140.0, "direction": "LONG"},
            )
        self.assertEqual(r_ws.status_code, 200)
        self.assertEqual(r_ws.json()["convergence_matrix"]["convergence_status"], "FULL_CONFIRMATION")
        self.assertEqual(r_log.status_code, 200)
        self.assertEqual(mock_log.call_args[0][0]["engine_source"], "CAPITAL_FLOWS_M6")


if __name__ == "__main__":
    unittest.main()
