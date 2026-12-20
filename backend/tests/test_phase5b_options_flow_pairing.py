import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app
from app.quant_engine.options_flow_pairing import (
    OptionsFlowPairingEngine,
    classify_etf_pairing_label,
    classify_rotation_regime,
    score_stock_options_flow_pairing,
)


class TestRotationRegimeClassifier(unittest.TestCase):
    def test_forced_safety_stampede(self):
        res = classify_rotation_regime(
            macro_state={"early_risk_off_circuit_breaker": {"status": "RED", "hy_oas_chg_20d_bps": 55.0}},
            dual_clock_spy={"clock1_opex": {"net_gex_m": -120.0}, "clock2_macro_vol": {"window_4w": {"vix": 28.0, "vix9d": 31.0, "cor1m": 42.0}}},
            flow_snapshot={"growth_flow_z_5d": -1.2, "cyclical_flow_z_5d": -0.8, "safety_flow_z_5d": 1.6},
        )
        self.assertEqual(res["rotation_regime"], "FORCED_SAFETY_STAMPEDE")
        self.assertEqual(res["mode_code"], "Mode 2B")

    def test_post_flush_snapback(self):
        res = classify_rotation_regime(
            macro_state={"early_risk_off_circuit_breaker": {"status": "AMBER"}, "liquidity": {"global_credit_impulse": {"global_cycle_bias": "EXPANDING"}}},
            dual_clock_spy={"clock1_opex": {"net_gex_m": -10.0, "total_vex_m": 85.0}, "clock2_macro_vol": {"window_4w": {"vix": 20.0, "vix9d": 18.0, "cor1m": 30.0}}},
            flow_snapshot={"growth_flow_z_5d": 0.4, "cyclical_flow_z_5d": 0.2, "safety_flow_z_5d": -0.5},
            vix_20d_max=27.5,
            cor1m_10d_drop_pts=8.5,
        )
        self.assertEqual(res["rotation_regime"], "POST_FLUSH_SNAPBACK")
        self.assertEqual(res["mode_code"], "Mode 2A")

    def test_cyclical_broadening(self):
        res = classify_rotation_regime(
            macro_state={"early_risk_off_circuit_breaker": {"status": "GREEN"}},
            dual_clock_spy={"clock1_opex": {"net_gex_m": 45.0}, "clock2_macro_vol": {"window_4w": {"vix": 15.0, "vix9d": 14.0, "cor1m": 22.0}}},
            flow_snapshot={"growth_flow_z_5d": 0.3, "cyclical_flow_z_5d": 1.2, "safety_flow_z_5d": -0.4},
            spy_rsp_below_50dma=True,
        )
        self.assertEqual(res["rotation_regime"], "CYCLICAL_BROADENING")
        self.assertEqual(res["mode_code"], "Mode 1B")

    def test_passive_growth_grind(self):
        res = classify_rotation_regime(
            macro_state={"early_risk_off_circuit_breaker": {"status": "GREEN"}},
            dual_clock_spy={"clock1_opex": {"net_gex_m": 80.0}, "clock2_macro_vol": {"window_4w": {"vix": 14.0, "vix9d": 13.0, "cor1m": 20.0}}},
            flow_snapshot={"growth_flow_z_5d": 0.9, "cyclical_flow_z_5d": 0.1, "safety_flow_z_5d": -0.2, "thematic_vs_core_div_z": 0.0},
            spy_rsp_below_50dma=False,
        )
        self.assertEqual(res["rotation_regime"], "PASSIVE_GROWTH_GRIND")
        self.assertEqual(res["mode_code"], "Mode 1A")

    def test_transition_mixed_default(self):
        res = classify_rotation_regime(
            macro_state={"early_risk_off_circuit_breaker": {"status": "AMBER"}},
            dual_clock_spy={"clock1_opex": {"net_gex_m": 5.0}, "clock2_macro_vol": {"window_4w": {"vix": 18.5, "vix9d": 18.2, "cor1m": 29.0}}},
            flow_snapshot={"growth_flow_z_5d": 0.1, "cyclical_flow_z_5d": 0.1, "safety_flow_z_5d": 0.2},
            spy_rsp_below_50dma=False,
        )
        self.assertEqual(res["rotation_regime"], "TRANSITION_MIXED")
        self.assertEqual(res["mode_code"], "Mode 0")
        self.assertTrue(len(res["next_trade_advisor"]) >= 3)


class TestPairingLabelsScoringAndEndpoints(unittest.TestCase):
    def test_all_four_etf_pairing_labels(self):
        self.assertEqual(
            classify_etf_pairing_label(1.4, 0.8, 2.5, 45.0, -0.4, 0.05, bear_bull_flow_ratio=0.5),
            "STEALTH_ACCUMULATION",
        )
        self.assertEqual(
            classify_etf_pairing_label(1.2, 2.5, 3.0, 80.0, 0.35, 0.10, bear_bull_flow_ratio=0.3),
            "CROWDED_EXHAUSTION",
        )
        self.assertEqual(
            classify_etf_pairing_label(-1.5, -1.0, 6.5, 60.0, -0.5, -0.25, bear_bull_flow_ratio=1.0),
            "FORCED_DISTRIBUTION",
        )
        self.assertEqual(
            classify_etf_pairing_label(-1.8, -1.2, 9.0, 90.0, -0.7, -0.30, bear_bull_flow_ratio=2.1),
            "HEDGED_CAPITULATION",
        )
        self.assertEqual(
            classify_etf_pairing_label(1.4, 0.8, 2.5, 45.0, -0.4, 0.05, has_chain=False),
            "DATA_UNAVAILABLE",
        )

    def test_conviction_scoring_and_borrow_gate(self):
        low_disp = score_stock_options_flow_pairing(
            pfe_5d_pct_adv=1.2,
            eisman_bucket="GROWTH",
            rotation_regime="PASSIVE_GROWTH_GRIND",
            iv_dispersion_pts=5.0,
            rr_25d_skew=2.0,
            call_put_oi_ratio=1.6,
            revision_signal=2.0,
            insider_net_buy=True,
            borrow_fee_pct=0.25,
            cb_status="GREEN",
            vrp_z=0.5,
            is_short_candidate=False,
        )
        self.assertGreaterEqual(low_disp["pairing_score"], 85.0)
        self.assertIn("Bull Call Spread", low_disp["ibkr_structure"])

        high_disp = score_stock_options_flow_pairing(
            pfe_5d_pct_adv=0.8,
            eisman_bucket="GROWTH",
            rotation_regime="PASSIVE_GROWTH_GRIND",
            iv_dispersion_pts=30.0,
            rr_25d_skew=6.0,
            call_put_oi_ratio=1.0,
            revision_signal=1.0,
            insider_net_buy=False,
            borrow_fee_pct=0.3,
            cb_status="GREEN",
            vrp_z=1.5,
            is_short_candidate=False,
        )
        self.assertIn("Short Put Spread", high_disp["ibkr_structure"])

        blocked_short = score_stock_options_flow_pairing(
            pfe_5d_pct_adv=-1.5,
            eisman_bucket="GROWTH",
            rotation_regime="FORCED_SAFETY_STAMPEDE",
            iv_dispersion_pts=22.0,
            rr_25d_skew=9.0,
            call_put_oi_ratio=0.5,
            revision_signal=-3.0,
            insider_net_buy=False,
            borrow_fee_pct=14.5,
            cb_status="RED",
            is_short_candidate=True,
        )
        self.assertTrue(blocked_short["short_blocked_htb"])
        self.assertLessEqual(blocked_short["pairing_score"], 39.0)
        self.assertIn("SHORT_BLOCKED_HTB", blocked_short["ibkr_structure"])

    def test_capital_flows_endpoints(self):
        client = TestClient(app)
        fake_reg = {"status": "ok", "rotation_regime": "PASSIVE_GROWTH_GRIND", "etf_options_pairings": [], "super_nodes": []}
        fake_sn = {"status": "ok", "pfe_leaders": [], "crowded_exits": [], "super_nodes": []}
        fake_fp = {"status": "ok", "ticker": "NVDA", "holding_etfs": []}
        with (
            patch.object(OptionsFlowPairingEngine, "get_regime_payload", return_value=fake_reg),
            patch.object(OptionsFlowPairingEngine, "get_super_nodes_payload", return_value=fake_sn),
            patch.object(OptionsFlowPairingEngine, "get_stock_footprint", return_value=fake_fp),
        ):
            r1 = client.get("/api/v1/capital-flows/regime")
            r2 = client.get("/api/v1/capital-flows/super-nodes")
            r3 = client.get("/api/v1/capital-flows/stock/NVDA")
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r3.status_code, 200)
        self.assertEqual(r1.json()["rotation_regime"], "PASSIVE_GROWTH_GRIND")
        self.assertEqual(r3.json()["ticker"], "NVDA")

    def test_s8_build_scorecard_signature(self):
        import pandas as pd
        from app.quant_engine.trade_ideas_2_engine import _build_scorecard

        idx = pd.date_range("2026-10-01", periods=40, freq="B")
        s = pd.Series([100.0 + i * 0.5 for i in range(40)], index=idx)
        spy = pd.Series([500.0 + i * 0.8 for i in range(40)], index=idx)
        card = _build_scorecard(
            ticker="NVDA",
            name="NVDA (GROWTH)",
            asset_class="US_EQUITY",
            algo_code="S8",
            algo_label="S8 • Capital Flows & PFE",
            theme="Capital Flows (GROWTH)",
            order_tier="1st Order",
            close_s=s,
            spy_s=spy,
            raw_score=76.5,
            macro_boost=0,
            macro_throttle=1.0,
            plain_english_summary="Test S8 summary",
            actionable_direction="IBKR Bull Call Spread / 80Δ LEAPS",
            invalidation_stop="Close below 20D pivot",
            metric_tags=["CAPITAL_FLOWS_PFE", "GROWTH"],
            is_short=False,
        )
        self.assertEqual(card["algorithm"], "S8")
        self.assertEqual(card["algorithm_label"], "S8 • Capital Flows & PFE")


if __name__ == "__main__":
    unittest.main()
