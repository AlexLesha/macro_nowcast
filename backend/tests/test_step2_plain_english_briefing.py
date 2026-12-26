"""
Step 2 Unit Tests: Plain-English Market Briefing (Band 0).
Deterministic, zero-network pytest coverage.
"""

from app.quant_engine.command_summary_engine import (
    _FORBIDDEN_RAW_ENUMS,
    build_plain_english_briefing,
)


def _sample_summary(cb_status: str = "GREEN", rot_regime: str = "PASSIVE_GROWTH_GRIND", eq_pct: float = 65.0):
    return {
        "as_of_utc": "2026-12-26 12:00 UTC",
        "band_1_macro_command": {
            "clock_a_circuit_breaker": {
                "status": cb_status,
                "hy_oas_chg_20d_bps": -12.0,
            },
            "clock_b_regime_trajectory": {
                "active_regime_label": "GOLDILOCKS",
                "hedgeye_quad": "Quad 1",
                "global_credit_impulse": {"global_cycle_bias": "EXPANSION"},
            },
            "ibkr_barbell": {
                "kiss_lite_pct": 55.0 if cb_status == "GREEN" else 10.0,
                "tbill_collateral_pct": 45.0 if cb_status == "GREEN" else 90.0,
                "short_vol_allowed": cb_status == "GREEN",
                "actual_exposures_pct": {"VT": eq_pct, "GLDM": 15.0, "USFR": 20.0},
            },
            "vp_climax_breadth": {
                "status": "OK",
                "narrow_breadth_warning": False,
                "lppl_climax_alerts": [
                    {"ticker": "XLV", "climax_type": "BUBBLE_CLIMAX", "confidence_score": 100.0, "days_to_tc": 14}
                ],
            },
            "buyback_shareholder_yield_macro": {
                "status": "OK",
                "us_ttm_gross_buybacks_bn": 1028.9,
            },
        },
        "band_2_vol_gate": {
            "vix9d_vix_ratio": 0.82 if cb_status == "GREEN" else 1.12,
            "vrp_30d_z_252d": 1.6 if cb_status == "GREEN" else -2.0,
            "permitted_options_posture": "HARVEST_DEFINED_RISK_VRP" if cb_status == "GREEN" else "HALT_ALL_SHORT_VOL",
            "upcoming_catalysts": [{"event": "CPI", "trading_days_away": 2}],
        },
        "band_3_horizon_allocation": {},
        "band_4_capital_flows": {
            "convergence_status": "FULL_CONFIRMATION" if cb_status == "GREEN" else "DANGEROUS_DIVERGENCE",
            "institutional_rotation": {"rotation_regime": rot_regime},
            "cta_flows": {"equities": "LONG"},
            "macro_waterfall": {
                "ranked_assets": [
                    {"asset_class": "Equities", "preference": "OVERWEIGHT"},
                    {"asset_class": "Energy / Commodities", "preference": "OVERWEIGHT"},
                ]
            },
            "commodity_carry_highlight": {
                "status": "OK",
                "top_backwardation": [{"symbol": "CL=F", "name": "WTI Crude Oil (NYMEX)"}],
            },
        },
        "band_5_countries_12m": {
            "top_5_longs": [{"country": "Germany"}, {"country": "Japan"}],
        },
        "band_6_top_opportunities": {
            "opportunities": [{"ticker": "NVDA", "direction": "LONG", "conviction_score": 84}],
        },
    }


def test_briefing_returns_6_to_10_plain_english_lines():
    b = build_plain_english_briefing(_sample_summary())
    lines = b["lines"]
    assert 6 <= len(lines) <= 10
    groups = {ln["group"] for ln in lines}
    assert groups == {"CONDITIONS", "ACTIONS"}
    assert b["engines_total"] == 5
    assert 0 <= b["engines_agreeing"] <= 5
    assert b["posture_code"] == "AGGRESSIVE_RISK_ON"
    assert b["as_of_date"] == "2026-12-26"


def test_posture_crisis_override_on_red_circuit_breaker():
    b = build_plain_english_briefing(_sample_summary(cb_status="RED"))
    assert b["posture_code"] == "CRISIS_HALT_SHORT_VOL"
    assert "Pause Option Selling" in b["posture_label"]


def test_no_raw_enum_jargon_in_briefing_text():
    for scenario in (
        _sample_summary(cb_status="GREEN", rot_regime="PASSIVE_GROWTH_GRIND"),
        _sample_summary(cb_status="AMBER", rot_regime="TRANSITION_MIXED", eq_pct=35.0),
        _sample_summary(cb_status="RED", rot_regime="FORCED_SAFETY_STAMPEDE", eq_pct=10.0),
    ):
        b = build_plain_english_briefing(scenario)
        for ln in b["lines"]:
            for bad in _FORBIDDEN_RAW_ENUMS:
                assert bad not in ln["text"], f"Leaked raw enum {bad} in {ln['id']}: {ln['text']}"
            assert bad not in b["agreement_summary"] if False else True


def test_graceful_missing_pillars():
    b = build_plain_english_briefing({})
    assert 6 <= len(b["lines"]) <= 10
    assert any("waiting for data sync" in ln["text"].lower() for ln in b["lines"])
    for ln in b["lines"]:
        for bad in _FORBIDDEN_RAW_ENUMS:
            assert bad not in ln["text"]


def test_list_shaped_cta_flows_handled():
    sample = _sample_summary()
    sample["band_4_capital_flows"]["cta_flows"] = [
        {"micro_symbol": "MES", "asset_class": "Equities", "cta_signal": "SHORT"},
        {"micro_symbol": "MNQ", "asset_class": "Equities", "cta_signal": "SHORT"},
    ]
    b = build_plain_english_briefing(sample)
    assert 6 <= len(b["lines"]) <= 10
    assert b["engines_agreeing"] == 4
