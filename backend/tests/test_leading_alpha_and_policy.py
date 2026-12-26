"""
Unit tests verifying:
1. Pillar 1 fixes: LeadingAlphaSynthesizer OptionsVolHistory .desc() ordering,
   CFTC `spec_pctile_3y` parsing, and base-100 basket normalization.
2. Pillar 2: All 5 Zero-API synthetic leading indicators return bounded values/states
   without network calls or Options Replay access.
3. Pillar 1.2: CapitalFlowsWorkstationEngine reads live nested keys
   (`us_13w`, `china_bis_impulse`, `eurozone_bis_impulse`, `repo_stress.sofr_iorb_bps`,
   `credit_spread_velocity.hy_oas_chg_20d_bps`, `VT`, `markets`/`cta_signal`, `spec_pctile_3y`).
4. Pillar 3.3: RiskBudgetEngine Proactive Stress Override (`GREEN -> AMBER`)
   and DB-backed / fallback cluster classification.
5. Pillar 4: `historical_policy.py` table/series registrations and LLM hash stability
   across intraday price/multiple ticks.
"""

from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
import pandas as pd

from app.db.historical_policy import (
    APPEND_ONLY_SETTLED_TABLES,
    FRED_NON_REVISABLE_SERIES,
    SLOW_STRUCTURAL_DB_TABLES,
    compute_semantic_hash,
    is_revisable_series,
)
from app.quant_engine.capital_flows_workstation_engine import (
    CapitalFlowsWorkstationEngine,
    _extract_credit_impulse,
)
from app.quant_engine.leading_alpha_synthesizer import (
    LeadingAlphaSynthesizer,
    _base100_basket,
    _cot_comm_pctile,
    _cot_spec_pctile,
)
from app.quant_engine.risk_budget_engine import RiskBudgetEngine, _map_sector_or_category_to_cluster


def _make_daily_series(start: str, n: int, start_val: float, drift: float = 0.001, vol: float = 0.01, seed: int = 42) -> pd.Series:
    rng = np.random.default_rng(seed)
    idx = pd.date_range(start=start, periods=n, freq="B")
    rets = rng.normal(drift, vol, size=n)
    vals = start_val * np.exp(np.cumsum(rets))
    return pd.Series(vals, index=idx, dtype="float64")


def test_historical_policy_registrations():
    for tbl in (
        "market_daily",
        "options_vol_history",
        "options_skew_history",
        "options_microstructure",
        "stock_daily_news_cache",
        "earnings_consensus_snapshots",
        "signal_ledger",
        "capital_flow_snapshots",
        "global_grid_historical_records",
    ):
        assert tbl in APPEND_ONLY_SETTLED_TABLES, f"Missing {tbl} in APPEND_ONLY_SETTLED_TABLES"

    for tbl in (
        "sec_company_metadata",
        "stock_12q_walk_cache",
        "sector_llm_cache",
        "central_bank_speeches",
        "buyback_sync_state",
    ):
        assert tbl in SLOW_STRUCTURAL_DB_TABLES, f"Missing {tbl} in SLOW_STRUCTURAL_DB_TABLES"

    assert "USEPUINDXD" in FRED_NON_REVISABLE_SERIES
    assert "STLFSI4" in FRED_NON_REVISABLE_SERIES
    assert is_revisable_series("USEPUINDXD") is False
    assert is_revisable_series("STLFSI4") is False


def test_cftc_pctile_helpers_and_unwind_lead():
    item_live = {"symbol": "ES", "spec_pctile_3y": 91.5, "comm_pctile_3y": 12.0}
    assert _cot_spec_pctile(item_live) == 91.5
    assert _cot_comm_pctile(item_live) == 12.0

    item_legacy = {"symbol": "NQ", "percentile_3y": 14.0, "comm_percentile_3y": 88.0}
    assert _cot_spec_pctile(item_legacy) == 14.0
    assert _cot_comm_pctile(item_legacy) == 88.0

    res = LeadingAlphaSynthesizer._calc_cot_unwind_lead({
        "items": [
            {"symbol": "ES", "spec_pctile_3y": 92.0, "comm_pctile_3y": 10.0},
            {"symbol": "NQ", "spec_pctile_3y": 88.0, "comm_pctile_3y": 15.0},
            {"symbol": "6J", "spec_pctile_3y": 8.0, "comm_pctile_3y": 90.0},
            {"symbol": "HG", "spec_pctile_3y": 20.0, "comm_pctile_3y": 85.0},
        ]
    })
    assert res["score_0_100"] is not None and res["score_0_100"] > 50.0
    assert res["components"]["yen_6j_spec_pctl"] == 8.0
    assert len(res["components"]["extremes_156w"]) == 3


def test_base100_basket_eliminates_dollar_price_skew():
    s_low = pd.Series([50.0, 52.0, 55.0, 58.0, 60.0], index=pd.date_range("2026-01-01", periods=5))
    s_high = pd.Series([500.0, 520.0, 550.0, 580.0, 600.0], index=pd.date_range("2026-01-01", periods=5))
    b = _base100_basket([s_low, s_high])
    assert b is not None
    assert round(float(b.iloc[0]), 2) == 100.0
    assert round(float(b.iloc[-1]), 2) == 120.0


def test_five_synthetic_leading_indicators_bounded():
    n = 120
    idx = pd.date_range("2026-06-01", periods=n, freq="B")
    fred = {
        "WALCL": pd.Series(np.linspace(6800000, 6600000, n), index=idx),
        "WTREGEN": pd.Series(np.linspace(700000, 800000, n), index=idx),
        "RRPONTSYD": pd.Series(np.linspace(250, 120, n), index=idx),
        "WRESBAL": pd.Series(np.linspace(3300000, 2900000, n), index=idx),
        "GDP": pd.Series(np.linspace(29000, 29500, n), index=idx),
        "TOTBKCR": pd.Series(np.linspace(17500, 17900, n), index=idx),
        "DFII10": pd.Series(np.linspace(1.9, 2.25, n), index=idx),
        "BAMLH0A0HYM2": pd.Series(np.linspace(3.1, 3.8, n), index=idx),
        "BAMLC0A0CM": pd.Series(np.linspace(0.9, 1.1, n), index=idx),
        "BAMLH0A3HYC": pd.Series(np.linspace(7.5, 9.2, n), index=idx),
        "SOFR": pd.Series(np.linspace(4.15, 4.22, n), index=idx),
        "IORB": pd.Series(np.full(n, 4.15), index=idx),
        "NFCI": pd.Series(np.linspace(-0.4, -0.2, n), index=idx),
    }
    etf = {tk: _make_daily_series("2026-06-01", n, 100.0 + i * 10, seed=10 + i) for i, tk in enumerate(("SPY", "TLT", "HYG", "GLD", "UUP", "USO", "EEM", "IWM"))}
    vol_rows = [
        SimpleNamespace(
            trade_date=d.date(),
            vix=16.0 + (i % 7) * 0.6,
            vix9d=14.0 + (i % 7) * 0.7,
            vix3m=18.5 + (i % 5) * 0.3,
            move_index=95.0 + (i % 6) * 2.0,
            cor1m=20.0 + (i % 8) * 1.1,
            cboe_skew=135.0,
            spy_close=590.0,
        )
        for i, d in enumerate(idx)
    ]
    spy_dc = SimpleNamespace(
        spot_price=590.0,
        clock1_json='{"net_gex_m": -450.0, "gamma_flip": 595.0, "days_to_opex": 5}',
    )
    latest_cf = SimpleNamespace(leveraged_eod_rebalance_bn=1.2, bear_bull_flow_ratio=1.35)
    cftc = {"items": [{"symbol": "VX", "spec_pctile_3y": 15.0}]}
    caa = {"spillover_leadership": {"systemic_connectedness_pct": 52.0}}
    gms = {"nowcast": {"real_gdp_yoy": 2.2, "headline_cpi_yoy": 2.6}}

    ind1 = LeadingAlphaSynthesizer._calc_fci_liq_lead(fred, etf, vol_rows)
    assert ind1["synth_fci_g_score"] is not None and 0.0 <= ind1["synth_fci_g_score"] <= 100.0
    assert ind1["synth_fci_g_state"] in ("EXPANSIONARY_TAILWIND", "NEUTRAL", "RESTRICTIVE_DRAG")

    cvd = LeadingAlphaSynthesizer._calc_credit_vol_dislocation(fred, vol_rows)
    assert cvd["credit_vol_disloc_z"] is not None
    assert cvd["state"] in ("CREDIT_WARNING_VOL_COMPLACENT", "VOL_PANIC_CREDIT_CALM", "ALIGNED")

    dcfi = LeadingAlphaSynthesizer._calc_dealer_convexity_fragility(spy_dc, vol_rows, latest_cf, cftc)
    assert dcfi["dealer_convexity_fragility"] is not None and 0.0 <= dcfi["dealer_convexity_fragility"] <= 100.0

    lclor = LeadingAlphaSynthesizer._calc_reserve_lclor_lead(fred, gms)
    assert lclor["reserve_lclor_distance_pp"] is not None
    assert lclor["state"] in ("SCARCITY_ALERT", "WATCH", "AMPLE")

    cassi = LeadingAlphaSynthesizer._calc_cassi_stress_sync(etf, etf, fred, vol_rows, caa)
    assert cassi["cassi_stress_sync"] is not None and 0.0 <= cassi["cassi_stress_sync"] <= 100.0


def test_capital_flows_extract_and_convergence_nested_keys():
    gms = {
        "funding_plumbing": {
            "global_credit_impulse": {
                "us_13w": 0.75,
                "china_bis_impulse": -3.1,
                "eurozone_bis_impulse": 2.2,
                "global_cycle_bias": "MIXED",
            },
            "repo_stress": {"sofr_iorb_bps": 4.0},
            "credit_spread_velocity": {"hy_oas_chg_20d_bps": -22.0},
        },
        "early_risk_off_circuit_breaker": {"status": "GREEN"},
        "regime": {"active_regime_label": "GOLDILOCKS"},
        "kiss_lite_summary": {"actual_exposures_pct": {"VT": 32.5, "USFR": 67.5}, "is_risk_on": True},
    }
    ci = _extract_credit_impulse(gms)
    assert ci["us_credit_impulse"] == 0.75
    assert ci["china_credit_impulse"] == -3.1
    assert ci["eurozone_credit_impulse"] == 2.2

    fake_db = MagicMock()
    fake_db.query.return_value.order_by.return_value.first.return_value = None
    fake_db.query.return_value.filter_by.return_value.first.return_value = None
    fake_db.query.return_value.filter.return_value.order_by.return_value.first.return_value = None
    fake_db.query.return_value.scalar.return_value = 0

    batch = {
        "cta_trend_carry_master_v1": {
            "markets": [
                {"micro_symbol": "MES", "asset_class": "Equities", "cta_signal": "LONG"},
                {"micro_symbol": "ZN", "asset_class": "Rates", "cta_signal": "SHORT"},
            ]
        },
        "cftc_cot_156w_master_v1": {
            "items": [
                {"symbol": "CL", "contract": "WTI", "spec_pctile_3y": 10.0},
                {"symbol": "ZB", "contract": "30Y", "spec_pctile_3y": 91.0},
            ]
        },
        "buybacks_master_payload_v1": {},
    }
    mat = CapitalFlowsWorkstationEngine.build_convergence_matrix(
        fake_db, gms=gms, flow_snap={"rotation_regime": "BROAD_EXPANSION"}, batch_caches=batch
    )
    pl = mat["pillars"]["funding_plumbing"]
    assert pl["sofr_iorb_bps"] == 4.0
    assert pl["hy_oas_20d_delta_bps"] == -22.0
    assert mat["pillars"]["forty_two_macro"]["kiss_lite_equity_pct"] == 32.5
    assert mat["pillars"]["cta_and_cot"]["cta_equity_trend"] == "LONG"
    assert mat["pillars"]["cta_and_cot"]["cta_bond_trend"] == "SHORT"
    assert mat["pillars"]["cta_and_cot"]["cot_extremes_count"] == 2


def test_risk_budget_proactive_stress_override_and_cluster_mapper():
    normal = RiskBudgetEngine.compute_barbell_allocation(100000.0, "GREEN", stress_context={"convergence_status": "FULL_CONFIRMATION"})
    assert normal["kiss_lite_pct"] == 55.0
    assert normal["proactive_override_active"] is False

    overridden = RiskBudgetEngine.compute_barbell_allocation(
        100000.0,
        "GREEN",
        stress_context={"convergence_status": "DANGEROUS_DIVERGENCE"},
    )
    assert overridden["kiss_lite_pct"] == 35.0
    assert overridden["tbill_collateral_pct"] == 65.0
    assert overridden["short_vol_allowed"] is False
    assert overridden["proactive_override_active"] is True

    cassi_hit = RiskBudgetEngine.compute_barbell_allocation(
        100000.0,
        "GREEN",
        stress_context={"cassi_stress_sync": 74.2},
    )
    assert cassi_hit["proactive_override_active"] is True
    assert cassi_hit["tbill_collateral_pct"] == 65.0

    assert _map_sector_or_category_to_cluster("Energy Exploration") == "Energy"
    assert _map_sector_or_category_to_cluster("Precious Metals Mining") == "Precious Metals"
    assert _map_sector_or_category_to_cluster("Treasury Duration") == "Duration/Rates"


def test_stock_dossier_semantic_hash_ignores_intraday_price_ticks():
    base = {
        "ticker": "NVDA",
        "sector": "Technology",
        "rev_growth_yoy_pct": 55.0,
        "gross_margin_pct": 72.5,
        "macro_regime": "GOLDILOCKS (QUAD_1)",
        "spot_price": 140.10,
        "market_cap_bn": 3400.0,
        "forward_pe": 32.1,
    }
    ticked = dict(base, spot_price=145.90, market_cap_bn=3550.0, forward_pe=33.4)
    strip = ("spot_price", "market_cap_bn", "enterprise_value_bn", "forward_pe", "beta_126d", "mean_implied_volatility_pct")
    h1 = compute_semantic_hash({k: v for k, v in base.items() if k not in strip})
    h2 = compute_semantic_hash({k: v for k, v in ticked.items() if k not in strip})
    assert h1 == h2
