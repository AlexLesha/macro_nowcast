import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.quant_engine.command_summary_engine import (
    CommandSummaryEngine,
    _compute_upcoming_binary_catalysts,
)


class TestCommandSummaryEngine(unittest.TestCase):
    def setUp(self):
        CommandSummaryEngine.invalidate_cache()

    def test_upcoming_binary_catalysts_deterministic_10d(self):
        # 2026-12-11 -> Quad-Witching OPEX is Friday 2026-12-18 (5 trading days away)
        events, warn = _compute_upcoming_binary_catalysts(ref_date=date(2026, 12, 11), horizon_trading_days=10)
        self.assertTrue(any("OPEX" in e["category"] for e in events))
        self.assertFalse(warn)
        for ev in events:
            self.assertLessEqual(ev["trading_days_away"], 10)
            self.assertGreaterEqual(ev["trading_days_away"], 0)
            self.assertEqual(ev["source"], "Scheduled Calendar")

        # Within 3 trading days triggers event_vol_warning
        events_near, warn_near = _compute_upcoming_binary_catalysts(ref_date=date(2026, 12, 16), horizon_trading_days=10)
        self.assertTrue(warn_near)
        self.assertTrue(any(e["trading_days_away"] <= 3 for e in events_near))

    def test_zero_mock_fallback_when_cache_empty(self):
        with (
            patch(
                "app.quant_engine.command_summary_engine.StockCompressedStore.get_macro_liquidity_payloads_batch",
                return_value={},
            ),
            patch.object(
                CommandSummaryEngine,
                "_query_db_scalars",
                return_value={
                    "signal_ledger_total": 0,
                    "signal_ledger_settled": 0,
                    "dfii10_latest": None,
                    "dfii10_60d_ago": None,
                    "dfii10_chg_60d_bps": None,
                    "dgs3mo_latest": None,
                    "rf_rate_3m_fallback": None,
                    "vol_hist_rows": [],
                    "skew_latest": None,
                    "vp_snapshot": None,
                },
            ),
        ):
            res = CommandSummaryEngine.build_command_summary(force_refresh=False)
            self.assertEqual(res["status"], "CACHE_EMPTY")
            self.assertEqual(res["band_1_macro_command"]["status"], "CACHE_EMPTY")
            self.assertEqual(res["band_2_vol_gate"]["status"], "CACHE_EMPTY")
            self.assertEqual(res["band_5_countries_12m"]["status"], "CACHE_EMPTY")
            self.assertEqual(res["band_6_top_opportunities"]["status"], "CACHE_EMPTY")

    def test_live_circuit_breaker_overrides_stale_short_vol_posture(self):
        fake_gms = {
            "timestamp_utc": "2026-12-10T22:00:00+00:00",
            "regime": {"active_regime_label": "REFLATION", "hedgeye_monthly_quad_label": "Quad 2"},
            "funding_plumbing": {
                "repo_stress": {"sofr_iorb_bps": -10.0, "status": "NORMAL"},
                "bank_reserves_lclor": {"reserves_to_gdp_pct": 9.1, "status": "SCARCE_LCLOR_RISK"},
                "credit_spread_velocity": {"hy_oas_bps": 350.0, "hy_oas_chg_20d_bps": 25.0},
                "vol_term_structure": {"vix9d_vix_ratio": 1.07},
                "global_credit_impulse": {"global_cycle_bias": "EXPANSION", "us_13w": 1.2},
            },
            "early_risk_off_circuit_breaker": {
                "status": "RED",
                "label": "RED: Halt Short-Vol & Cut Beta",
                "triggers_count": 2,
                "triggers_fired": ["Bank Reserves < 9.5%", "VIX9D/VIX > 1.05x"],
            },
            "kiss_lite_summary": {"roro_days_in_state": 1, "actual_exposures_pct": {"VT": 16.25, "GLDM": 17.5, "USFR": 66.25}},
        }
        fake_opt = {
            "observable_surface": {
                "vrp_30d": 6.5,
                "vrp_30d_z_252d": 2.4,
                "rv_20d_pctile_1y": 50.0,
                "move_index": 85.0,
                "spot_vol": {"spot_vol_corr_20d": -0.8, "regime_flag": "NORMAL"},
                "rr_25d": 8.0,
                "circuit_breaker_status": "GREEN",  # Stale GREEN inside options cache
            },
            "module_3_move_vix_cosigner": {"move_index": 85.0, "move_1y_pct": 45.0},
            "module_4_term_structure_and_vrp": {"vix9d": 26.0, "vix_spot": 24.0, "vix9d_vix_ratio": 1.08},
        }
        b1 = CommandSummaryEngine._build_band_1(fake_gms, None, {"signal_ledger_settled": 2, "signal_ledger_total": 5})
        self.assertEqual(b1["ibkr_barbell"]["kiss_lite_pct"], 10.0)
        self.assertEqual(b1["ibkr_barbell"]["tbill_collateral_pct"], 90.0)

        b2 = CommandSummaryEngine._build_band_2(fake_opt, {"vol_hist_rows": []}, "RED")
        self.assertEqual(b2["permitted_options_posture"], "HALT_ALL_SHORT_VOL")
        self.assertTrue(b2["payoff_recommendation"]["short_vol_banned"])


if __name__ == "__main__":
    unittest.main()
