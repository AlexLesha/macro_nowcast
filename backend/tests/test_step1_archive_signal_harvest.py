"""
Step 1 Unit Tests: Archive Signal Harvest Into the 6 Main Modules.
Strictly zero-network, deterministic tests using an in-memory SQLite DB.
"""

import json
from datetime import date, datetime, timezone
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models.db_models import (
    Base,
    BuybackCompanyQuarter,
    BuybackQuarterlyAggregate,
    SecCompanyMetadata,
    StockFundamentalsCache,
    VPRadarSnapshot,
)
from app.quant_engine.archive_signal_harvester import (
    COMMODITIES_HARVEST_CACHE_KEY,
    extract_physical_commodity_carry_feed,
    extract_shareholder_yield_feed,
    extract_vp_climax_and_breadth_feed,
)
from app.quant_engine.global_macro_state import GlobalMacroStateManager
from app.quant_engine.trade_ideas_2_engine import TradeIdeas2Engine


def _make_sqlite_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    return Session()


def test_vp_climax_and_breadth_extractor_handles_data_and_missing():
    db = _make_sqlite_session()
    try:
        # 1. Missing table row -> explicit DATA_UNAVAILABLE
        empty_res = extract_vp_climax_and_breadth_feed(db)
        assert empty_res["status"] == "DATA_UNAVAILABLE"
        assert empty_res["lppl_climax_alerts"] == []
        assert empty_res["breadth_thrust_active"] is False

        # 2. Seed VPRadarSnapshot(id="LATEST") with active LPPL alerts + thrust
        payload = {
            "macro_risk": {"score": 62.5, "regime": "RISK_ON"},
            "breadth_squeeze": {
                "vp_thrust_z": 2.45,
                "breadth_divergence_z": -0.4,
                "pct_above_50d_sma": 68.0,
                "narrow_breadth_warning": False,
                "vp_thrust_alert": "EXHAUSTION_THRUST_HIGH",
            },
            "lppl_alerts": [
                {"ticker": "XLV", "signal": "BUBBLE_CLIMAX", "confidence_pct": 92.0, "tc_min_days": 14},
                {"ticker": "IWM", "signal": "CRASH_CLIMAX", "confidence_pct": 75.0, "tc_min_days": 5},
                {"ticker": "SMH", "signal": "BUBBLE_CLIMAX", "confidence_pct": 60.0, "tc_min_days": 22},
                {"ticker": "QQQ", "signal": "NONE", "confidence_pct": 0.0},
                {"ticker": "BTC-USD", "signal": "CRASH_CLIMAX", "confidence_pct": 50.0, "tc_min_days": 10},
            ],
        }
        db.add(
            VPRadarSnapshot(
                id="LATEST",
                as_of_date=date(2026, 12, 26),
                macro_risk_score=62.5,
                macro_risk_regime="RISK_ON",
                lei_growth_diffusion=60.0,
                lei_inflation_diffusion=40.0,
                excess_liquidity_z=0.5,
                bcfi_easing_pct=55.0,
                mehrling_multiplier=1.0,
                breadth_divergence_z=-0.4,
                vp_thrust_z=2.45,
                vp_autocorrelation=0.1,
                payload_json=json.dumps(payload),
            )
        )
        db.commit()

        res = extract_vp_climax_and_breadth_feed(db)
        assert res["status"] == "OK"
        assert res["macro_risk_score"] == 62.5
        assert res["macro_risk_regime"] == "RISK_ON"
        assert res["breadth_thrust_active"] is True
        assert res["narrow_breadth_warning"] is False
        assert len(res["lppl_climax_alerts"]) == 3
        assert res["lppl_climax_alerts"][0]["ticker"] == "XLV"
        assert res["lppl_climax_alerts"][0]["climax_type"] == "BUBBLE_CLIMAX"
        assert res["lppl_climax_alerts"][0]["confidence_score"] == 92.0
        assert res["lppl_climax_alerts"][0]["days_to_tc"] == 14
    finally:
        db.close()


def test_shareholder_yield_net_cannibal_vs_diluter():
    db = _make_sqlite_session()
    try:
        now_utc = datetime.now(timezone.utc)
        now_ts = int(now_utc.timestamp())
        # Net Cannibal: CANN (buybacks 4x $1.0B = $4.0B, issuance 4x $0.1B = $0.4B, net = $3.6B, mcap $100B, div 1.2%)
        db.add(SecCompanyMetadata(ticker="CANN", cik10="0000001111", entity_name="Cannibal Corp", gics_sector="Information Technology", updated_at=now_ts))
        db.add(
            StockFundamentalsCache(
                ticker="CANN",
                gics_industry="Software",
                market_cap_bn=100.0,
                raw_payload_json=json.dumps({"dividend_yield_pct": 1.2}),
                updated_at=now_ts,
            )
        )
        for q, pend in (
            ("2025-Q4", date(2025, 12, 31)),
            ("2026-Q1", date(2026, 3, 31)),
            ("2026-Q2", date(2026, 6, 30)),
            ("2026-Q3", date(2026, 9, 30)),
        ):
            db.add(
                BuybackCompanyQuarter(
                    country_iso3="USA",
                    entity_key="CANN",
                    calendar_quarter=q,
                    cik10="0000001111",
                    gics_sector="Information Technology",
                    period_end=pend,
                    gross_buybacks_usd_bn=1.0,
                    issuance_usd_bn=0.1,
                    net_buybacks_usd_bn=0.9,
                )
            )

        # Net Diluter: DILT (buybacks 4x $0.1B = $0.4B, issuance 4x $0.6B = $2.4B, net = -$2.0B, mcap $50B, div 0.0%)
        db.add(SecCompanyMetadata(ticker="DILT", cik10="0000002222", entity_name="Diluter Corp", gics_sector="Health Care", updated_at=now_ts))
        db.add(
            StockFundamentalsCache(
                ticker="DILT",
                gics_industry="Biotechnology",
                market_cap_bn=50.0,
                raw_payload_json=json.dumps({"dividend_yield_pct": 0.0}),
                updated_at=now_ts,
            )
        )
        for q, pend in (
            ("2025-Q4", date(2025, 12, 31)),
            ("2026-Q1", date(2026, 3, 31)),
            ("2026-Q2", date(2026, 6, 30)),
            ("2026-Q3", date(2026, 9, 30)),
        ):
            db.add(
                BuybackCompanyQuarter(
                    country_iso3="USA",
                    entity_key="DILT",
                    calendar_quarter=q,
                    cik10="0000002222",
                    gics_sector="Health Care",
                    period_end=pend,
                    gross_buybacks_usd_bn=0.1,
                    issuance_usd_bn=0.6,
                    net_buybacks_usd_bn=-0.5,
                )
            )

        # Seed aggregate row for aggregate mode smoke check
        db.add(
            BuybackQuarterlyAggregate(
                id="USA:ALL:2026-Q3",
                country_iso3="USA",
                gics_sector="ALL",
                calendar_quarter="2026-Q3",
                period_end=date(2026, 9, 30),
                gross_buybacks_usd_bn=220.0,
                net_buybacks_usd_bn=180.0,
                ttm_buybacks_usd_bn=900.0,
                yoy_roc_pct=8.5,
                ttm_yoy_roc_pct=6.2,
            )
        )
        db.commit()

        cann = extract_shareholder_yield_feed(db, ticker="CANN")
        assert cann["status"] == "OK"
        assert cann["ttm_gross_buybacks_usd_bn"] == 4.0
        assert cann["ttm_issuance_usd_bn"] == 0.4
        assert cann["ttm_net_buybacks_usd_bn"] == 3.6
        assert cann["net_buyback_yield_pct"] == 3.6
        assert cann["shareholder_yield_pct"] == 4.8
        assert cann["dilution_warning"] is False

        dilt = extract_shareholder_yield_feed(db, ticker="DILT")
        assert dilt["status"] == "OK"
        assert dilt["net_buyback_yield_pct"] == -4.0
        assert dilt["shareholder_yield_pct"] == -4.0
        assert dilt["dilution_warning"] is True

        agg = extract_shareholder_yield_feed(db, ticker=None)
        assert agg["status"] == "OK"
        assert agg["latest_quarter"] == "2026-Q3"
        assert agg["us_ttm_gross_buybacks_bn"] == 900.0
    finally:
        db.close()


def test_commodities_carry_feed_fallback_in_trade_ideas():
    db = _make_sqlite_session()
    try:
        with patch("app.quant_engine.archive_signal_harvester.StockCompressedStore.get_macro_liquidity_payload", return_value=None):
            assert extract_physical_commodity_carry_feed(db)["status"] == "DATA_UNAVAILABLE"

        harvest_blob = {
            "status": "OK",
            "as_of_utc": datetime.now(timezone.utc).isoformat(),
            "ranked_carry": [
                {
                    "symbol": "CL=F",
                    "futures_etf": "USO",
                    "name": "WTI Crude Oil",
                    "curve_state": "BACKWARDATION",
                    "roll_yield_ann_pct": 6.4,
                    "rate_adjusted_carry_pct": 10.7,
                    "eia_inventory_z": -1.2,
                    "cftc_net_z": 42.0,
                },
                {
                    "symbol": "NG=F",
                    "futures_etf": "UNG",
                    "name": "Natural Gas",
                    "curve_state": "CONTANGO",
                    "roll_yield_ann_pct": -18.5,
                    "rate_adjusted_carry_pct": -14.2,
                    "eia_inventory_z": 1.1,
                    "cftc_net_z": 18.0,
                },
            ],
            "top_backwardation": [],
            "top_contango": [],
            "copper_gold_barometer": {},
            "gold_oil_ratio": 38.0,
            "howell_shadow_liquidity": {"status": "OK"},
        }
        with patch("app.quant_engine.archive_signal_harvester.StockCompressedStore.get_macro_liquidity_payload", return_value=harvest_blob):
            loaded = extract_physical_commodity_carry_feed(db)
        assert loaded["status"] == "OK"

        cta_payload = {
            "markets": [
                {
                    "micro_symbol": "MCL",
                    "futures_ticker": "CL=F",
                    "etf_proxy": "USO",
                    "carry_status": "UNAVAILABLE",
                    "carry_ann_pct": None,
                },
                {
                    "micro_symbol": "QG",
                    "futures_ticker": "NG=F",
                    "etf_proxy": "UNG",
                    "carry_status": "UNAVAILABLE",
                    "carry_ann_pct": None,
                },
            ]
        }
        s6_ideas = [{"ticker": "CL=F", "carry_status": "UNAVAILABLE"}]
        updated = TradeIdeas2Engine._apply_commodities_carry_fallback(cta_payload, loaded, s6_ideas)
        assert updated == 2
        assert cta_payload["markets"][0]["carry_status"] == "LIVE"
        assert cta_payload["markets"][0]["carry_source"] == "PHYSICAL_STRUCTURE_1"
        assert cta_payload["markets"][0]["curve_state"] == "BACKWARDATION"
        assert cta_payload["markets"][0]["carry_ann_pct"] == 6.4
        assert cta_payload["markets"][1]["curve_state"] == "CONTANGO"
        assert s6_ideas[0]["curve_state"] == "BACKWARDATION"
        assert s6_ideas[0]["carry_source"] == "PHYSICAL_STRUCTURE_1"
    finally:
        db.close()


def test_global_macro_state_includes_three_harvest_feeds():
    fake_db_blob = {
        "regime": {"active_regime_label": "GOLDILOCKS"},
        "liquidity": {"net_liquidity_usd_bn": 5900.0},
        "funding_plumbing": {"repo_stress": {"sofr_iorb_bps": 2.0}},
        "early_risk_off_circuit_breaker": {"status": "GREEN"},
        "capital_flows_state": {"convergence_status": "FULL_CONFIRMATION"},
        "leading_indicators": {"cassi_stress_sync": 22.0},
    }
    fake_harvest = {
        "vp_climax_breadth": {"status": "OK", "lppl_climax_alerts": []},
        "buyback_shareholder_yield_macro": {"status": "OK", "latest_quarter": "2026-Q3"},
        "commodity_carry_feed": {"status": "OK", "ranked_carry": []},
    }
    with patch("app.quant_engine.global_macro_state._IN_MEMORY_STATE_CACHE", {"payload": None, "timestamp": 0.0, "ttl_sec": 300}), \
         patch("app.quant_engine.global_macro_state.StockCompressedStore.get_macro_liquidity_payload", return_value=fake_db_blob), \
         patch("app.quant_engine.global_macro_state._harvest_archive_feeds_safe", return_value=fake_harvest):
        state = GlobalMacroStateManager.get_global_macro_state(force_refresh=False)
        assert "vp_climax_breadth" in state
        assert "buyback_shareholder_yield_macro" in state
        assert "commodity_carry_feed" in state
        assert state["vp_climax_breadth"]["status"] == "OK"
        assert state["buyback_shareholder_yield_macro"]["latest_quarter"] == "2026-Q3"
        assert state["commodity_carry_feed"]["status"] == "OK"
