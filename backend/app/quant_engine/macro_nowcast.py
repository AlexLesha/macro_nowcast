import logging
from datetime import datetime, date, timedelta, timezone
from typing import Dict, Any, List, Optional, Tuple, Union
import numpy as np
import pandas as pd
from scipy.spatial.distance import mahalanobis

try:
    from backend.app.config import fetch_fred_series_live, fetch_ohlcv_Slot_with_failover
except ImportError:
    from app.config import fetch_fred_series_live, fetch_ohlcv_Slot_with_failover

logger = logging.getLogger(__name__)


def _get_labor_pmi_cached_summary() -> Dict[str, Any]:
    """DB-only (<5ms) lookup of cached Labor Waterfall & 75/25 PMI summary."""
    try:
        try:
            from app.quant_engine.labor_pmi_engine import LaborAndPMIEngine
        except ImportError:
            from backend.app.quant_engine.labor_pmi_engine import LaborAndPMIEngine
        return LaborAndPMIEngine.get_summary_for_global_state() or {}
    except Exception:
        return {}

def _preload_fred_series_from_db(series_ids: List[str], limit_per_series: int = 260) -> Dict[str, pd.Series]:
    """Single batched DB query loading recent MacroSeries observations for nowcasts (<0.2s)."""
    clean_ids = [s.strip().upper() for s in series_ids if s]
    if not clean_ids:
        return {}
    try:
        try:
            from app.db import SessionLocal
            from app.models.db_models import MacroSeries
        except ImportError:
            from backend.app.db import SessionLocal
            from backend.app.models.db_models import MacroSeries

        by_id: Dict[str, List[Tuple[Any, float]]] = {}
        with SessionLocal() as db:
            rows = (
                db.query(MacroSeries.series_id, MacroSeries.date, MacroSeries.value)
                .filter(MacroSeries.series_id.in_(clean_ids), MacroSeries.value.isnot(None))
                .order_by(MacroSeries.date.asc())
                .all()
            )
            for sid, dt, val in rows:
                by_id.setdefault(str(sid).strip().upper(), []).append((dt, float(val)))

        out: Dict[str, pd.Series] = {}
        for sid, pts in by_id.items():
            tail = pts[-limit_per_series:] if limit_per_series > 0 else pts
            idx = pd.to_datetime([p[0] for p in tail])
            out[sid] = pd.Series([p[1] for p in tail], index=idx, dtype=float)
        return out
    except Exception as exc:
        logger.debug(f"[MacroNowcast] Batched DB preload notice: {exc}")
        return {}


# ==============================================================================
# 1. GROWTH NOWCAST ENGINE
# ==============================================================================

def compute_growth_nowcast(
    df_macro: Union[pd.DataFrame, Dict[str, Any], None] = None,
    df_market: Optional[pd.DataFrame] = None
) -> Dict[str, Any]:
    """Reconstructs monthly/weekly/daily US Real and Nominal GDP growth nowcasts.
    
    Methodology: Prometheus Research's Income + Consumption + Modern Business Cycle:
      - Real PCE / Retail Sales (weight: 30%)
      - Real Personal Income ex-Transfers (weight: 20%)
      - Inverted 4W Initial Claims (weight: 20%)
      - Industrial Production + Info Processing Equipment (weight: 15%)
      - 3Fourteen's Residential Construction Payrolls + Building Permits (weight: 15%)
      
    Also calculates:
      - Kalecki-Levy Household Profit Impulse (Personal Income vs PCE & PSAVERT RoC)
      - 3Fourteen Housing Recession Alert (drawdown > 5% from cycle peak of CES2023610001)
    """
    # Extract series values or reasonable defaults from df_macro
    series_map: Dict[str, float] = {}
    history_ces: List[float] = []

    if isinstance(df_macro, pd.DataFrame):
        if not df_macro.empty:
            # Handle long format with columns ['series_id', 'value', 'yoy_roc', ...]
            if "series_id" in df_macro.columns:
                for _, row in df_macro.iterrows():
                    s_id = str(row["series_id"]).strip().upper()
                    val = float(row.get("yoy_roc", row.get("value", 0.0)) or 0.0)
                    series_map[s_id] = val
                    if s_id == "CES2023610001" and pd.notnull(row.get("value")):
                        history_ces.append(float(row["value"]))
            else:
                # Wide format with series IDs as column headers
                latest = df_macro.iloc[-1]
                for col in df_macro.columns:
                    series_map[col.upper()] = float(latest[col]) if pd.notnull(latest[col]) else 0.0
                if "CES2023610001" in df_macro.columns:
                    history_ces = df_macro["CES2023610001"].dropna().tolist()
    elif isinstance(df_macro, dict):
        series_map = {k.upper(): float(v) for k, v in df_macro.items() if v is not None}

    db_series: Dict[str, pd.Series] = {}
    if df_macro is None:
        db_series = _preload_fred_series_from_db(
            [
                "PCEC96", "W875RX1", "ICSA", "INDPRO", "Y001RC1Q027SBEA",
                "CES2023610001", "UNDCONTSA", "CPIAUCSL", "PSAVERT",
            ],
            limit_per_series=80,
        )

    def _live_fred_yoy(series_id: str, periods_per_year: int = 12, default_val: float = 2.0) -> float:
        if series_id in series_map:
            return series_map[series_id]
        s = db_series.get(series_id)
        if s is None or len(s) < periods_per_year + 1:
            s = fetch_fred_series_live(series_id, limit=periods_per_year + 4)
        if s is not None and len(s) >= periods_per_year + 1:
            curr_v = float(s.iloc[-1])
            prev_v = float(s.iloc[-(periods_per_year + 1)])
            if abs(prev_v) > 1e-6:
                return round(((curr_v / prev_v) - 1.0) * 100.0, 2)
        return default_val

    # Live FRED RoC calculations when not pre-populated in DB
    pce_roc = _live_fred_yoy("PCEC96", 12, 2.65)
    income_roc = _live_fred_yoy("W875RX1", 12, 2.10)
    # Inverted Initial Claims RoC: claims falling is positive growth momentum
    claims_raw_roc = _live_fred_yoy("ICSA", 52, -4.2)
    inv_claims_roc = round(-1.0 * claims_raw_roc, 2)
    # Industrial Production + IP Equipment Capex Counterweight (Y001RC1Q027SBEA)
    indpro_yoy = _live_fred_yoy("INDPRO", 12, 1.45)
    ip_inv_yoy = _live_fred_yoy("Y001RC1Q027SBEA", 4, 4.50) if ("Y001RC1Q027SBEA" in series_map or df_macro is None) else 4.50
    ip_roc = round(0.60 * indpro_yoy + 0.40 * ip_inv_yoy, 2)
    # Housing Payrolls + Permits
    housing_payroll_roc = _live_fred_yoy("CES2023610001", 12, 1.80)
    permits_roc = _live_fred_yoy("UNDCONTSA", 12, 0.95)
    housing_composite_roc = round(0.6 * housing_payroll_roc + 0.4 * permits_roc, 2)

    # Prometheus Weighted Composite Signal
    w_pce = 0.30
    w_income = 0.20
    w_claims = 0.20
    w_capex = 0.15
    w_housing = 0.15

    contrib_pce = w_pce * pce_roc
    contrib_income = w_income * income_roc
    contrib_claims = w_claims * (inv_claims_roc * 0.35)  # Scale claims RoC to GDP equivalent
    contrib_capex = w_capex * ip_roc
    contrib_housing = w_housing * housing_composite_roc

    composite_growth_signal = (
        contrib_pce + contrib_income + contrib_claims + contrib_capex + contrib_housing
    )

    # Convert to Real GDP Annualized Nowcast (%): baseline trend ~ 2.1%
    real_gdp_nowcast = round(1.0 + 0.65 * composite_growth_signal, 2)
    real_gdp_nowcast = max(-4.0, min(7.5, real_gdp_nowcast))

    # Nominal GDP Nowcast: Real GDP + GDP Price Index deflator (~2.4%)
    cpi_yoy_live = _live_fred_yoy("CPIAUCSL", 12, 2.6)
    gdp_deflator_proxy = cpi_yoy_live * 0.85
    nominal_gdp_nowcast = round(real_gdp_nowcast + gdp_deflator_proxy, 2)

    # ----------------------------------------------------
    # Kalecki-Levy Household Profit Impulse
    # ----------------------------------------------------
    # Tracks whether household savings rate is contracting while real income outpaces PCE outlays
    if "PSAVERT" in series_map:
        savings_rate = series_map["PSAVERT"]
        savings_rate_delta = series_map.get("PSAVERT_MOM", -0.3)
    else:
        psav_s = db_series.get("PSAVERT")
        if psav_s is None or len(psav_s) < 2:
            psav_s = fetch_fred_series_live("PSAVERT", limit=6)
        if psav_s is not None and len(psav_s) >= 2:
            savings_rate = round(float(psav_s.iloc[-1]), 2)
            savings_rate_delta = round(float(psav_s.iloc[-1]) - float(psav_s.iloc[-2]), 2)
        else:
            savings_rate = 4.4
            savings_rate_delta = -0.3
    income_outlay_spread = income_roc - pce_roc

    # Impulse formula: positive when savings drawdown supports consumption and income spreads widen
    impulse_score = round(income_outlay_spread - (1.2 * savings_rate_delta), 2)
    if impulse_score > 0.4:
        impulse_state = "EXPANSIONARY"
        impulse_desc = "Household cash balances expanding while discretionary consumption remains robust. Supports corporate margins."
    elif impulse_score < -0.4:
        impulse_state = "CONTRACTIONARY"
        impulse_desc = "Personal outlays outpacing real income while savings buffers compress. Late-cycle margin squeeze signal."
    else:
        impulse_state = "NEUTRAL"
        impulse_desc = "Balanced household income-to-outlay trajectory."

    # ----------------------------------------------------
    # 3Fourteen Housing Recession Alert
    # ----------------------------------------------------
    # Flags if Residential Construction Payrolls (CES2023610001) draws down > 5% from cycle peak
    if not history_ces:
        ces_s = db_series.get("CES2023610001")
        if ces_s is None or ces_s.empty:
            ces_s = fetch_fred_series_live("CES2023610001", limit=36)
        if ces_s is not None and not ces_s.empty:
            history_ces = [float(x) for x in ces_s.dropna().tail(36).tolist()]
    if not history_ces:
        peak_level = 948.5
        current_level = series_map.get("CES2023610001_VAL", 941.2)
    else:
        peak_level = round(float(max(history_ces)), 1)
        current_level = round(float(history_ces[-1]), 1)

    drawdown_pct = round(((current_level - peak_level) / peak_level) * 100.0, 2)
    housing_alert_active = drawdown_pct <= -5.0

    lp = _get_labor_pmi_cached_summary()
    forward_pmi_labor_lead = None
    if lp:
        forward_pmi_labor_lead = {
            "composite_pmi_equiv": lp.get("composite_pmi_equiv"),
            "services_pmi_equiv": lp.get("services_pmi_equiv"),
            "mfg_pmi_equiv": lp.get("mfg_pmi_equiv"),
            "pmi_regime": lp.get("pmi_regime"),
            "mfg_orders_minus_inventories": lp.get("mfg_orders_minus_inventories"),
            "core_capex_orders_yoy_pct": lp.get("core_capex_orders_yoy_pct"),
            "labor_leading_score": lp.get("labor_leading_score"),
            "labor_cycle_regime": lp.get("labor_cycle_regime"),
            "beveridge_vu_ratio": lp.get("beveridge_vu_ratio"),
            "ccsa_icsa_ratio": lp.get("ccsa_icsa_ratio"),
            "sahm_rule": lp.get("sahm_rule"),
            "unrate_pct": lp.get("unrate_pct"),
        }

    # Enriched Kalecki-Levy Profit Impulse & Output-vs-Household-Labor Divergence (DB-only <5ms)
    kalecki_full: Dict[str, Any] = {}
    output_labor_div: Dict[str, Any] = {}
    try:
        try:
            from app.quant_engine.prometheus_systematic_engine import (
                _load_macro_series_map,
                compute_kalecki_profit_impulse,
                compute_output_labor_divergence,
            )
        except ImportError:
            from backend.app.quant_engine.prometheus_systematic_engine import (
                _load_macro_series_map,
                compute_kalecki_profit_impulse,
                compute_output_labor_divergence,
            )
        prom_map = _load_macro_series_map(
            ["PCEC96", "W875RX1", "PSAVERT", "GDPC1", "CE16OV", "CIVPART", "CP", "Y001RC1Q027SBEA", "MTS_NET_OUTLAYS"],
            limit_per_series=60,
            force_network=False,
        )
        kalecki_full = compute_kalecki_profit_impulse(prom_map)
        output_labor_div = compute_output_labor_divergence(prom_map, real_gdp_yoy=round(real_gdp_nowcast * 0.92, 2))
    except Exception:
        kalecki_full = {}
        output_labor_div = {
            "status": "ALIGNED",
            "diverging": False,
            "output_yoy_pct": round(real_gdp_nowcast * 0.92, 2),
            "ce16ov_6m_ann_pct": 1.0,
            "civpart_level": 62.6,
            "civpart_6m_delta": 0.0,
            "description": "Output and household employment broadly aligned.",
        }

    kalecki_enriched = {
        "impulse_score": kalecki_full.get("impulse_score", impulse_score),
        "state": kalecki_full.get("state", impulse_state),
        "description": kalecki_full.get("description", impulse_desc),
        "savings_rate_level": kalecki_full.get("savings_rate_level", savings_rate),
        "savings_rate_delta": savings_rate_delta,
        "income_outlay_spread": round(income_outlay_spread, 2),
        "consumer_dissaving_impulse": kalecki_full.get("consumer_dissaving_impulse", round(-savings_rate_delta, 2)),
        "ip_investment_yoy": kalecki_full.get("ip_investment_yoy", ip_inv_yoy),
        "corporate_profits_cp_yoy": kalecki_full.get("corporate_profits_cp_yoy", 3.2),
        "fiscal_deficit_impulse_yoy": kalecki_full.get("fiscal_deficit_impulse_yoy", 0.0),
        "profit_to_labor_loop_risk": kalecki_full.get("profit_to_labor_loop_risk", False),
    }

    return {
        "real_gdp_nowcast_annualized": real_gdp_nowcast,
        "gdp_nowcast_qoq_saar": real_gdp_nowcast,
        "nominal_gdp_nowcast_annualized": nominal_gdp_nowcast,
        "real_gdp_yoy": round(real_gdp_nowcast * 0.92, 2),
        "growth_momentum_z": round((real_gdp_nowcast - 2.10) / 1.15, 2),
        "components": {
            "real_pce_retail": {
                "weight": w_pce,
                "roc": round(pce_roc, 2),
                "contribution": round(contrib_pce, 2),
            },
            "real_income_ex_transfers": {
                "weight": w_income,
                "roc": round(income_roc, 2),
                "contribution": round(contrib_income, 2),
            },
            "inverted_claims_4w": {
                "weight": w_claims,
                "roc": round(inv_claims_roc, 2),
                "contribution": round(contrib_claims, 2),
            },
            "industrial_production_capex": {
                "weight": w_capex,
                "roc": round(ip_roc, 2),
                "indpro_yoy": round(indpro_yoy, 2),
                "ip_investment_yoy": round(ip_inv_yoy, 2),
                "contribution": round(contrib_capex, 2),
            },
            "housing_payroll_permits": {
                "weight": w_housing,
                "roc": round(housing_composite_roc, 2),
                "contribution": round(contrib_housing, 2),
            },
        },
        "kalecki_levy_profit_impulse": kalecki_enriched,
        "kalecki_profit_impulse": kalecki_enriched,
        "output_labor_divergence": output_labor_div,
        "housing_recession_alert": {
            "is_active": housing_alert_active,
            "drawdown_pct": drawdown_pct,
            "peak_level": peak_level,
            "current_level": current_level,
            "threshold_pct": -5.0,
            "status": "ALERT_TRIGGERED (HOUSING RECESSION)" if housing_alert_active else "NORMAL (HOUSING RESILIENT)",
        },
        "forward_pmi_labor_lead": forward_pmi_labor_lead,
    }


# ==============================================================================
# 2. INFLATION NOWCAST ENGINE
# ==============================================================================

def compute_inflation_nowcast(
    df_macro: Union[pd.DataFrame, Dict[str, Any], None] = None,
    df_market: Optional[pd.DataFrame] = None
) -> Dict[str, Any]:
    """Computes daily Headline CPI and Core PCE nowcasts.
    
    Decomposition:
      1. 3Fourteen's 3 Vectors:
         - Vector 1: Brent Oil / Gasoline (pass-through to energy CPI)
         - Vector 2: Shelter / CoreLogic Rent decay curve
         - Vector 3: Atlanta Fed Wage Growth / Private Hourly Earnings
      2. Prometheus's Demand-Driven (Sticky Services) vs Supply-Driven (Goods/Commodities)
    """
    series_map: Dict[str, float] = {}

    if isinstance(df_macro, pd.DataFrame):
        if not df_macro.empty:
            if "series_id" in df_macro.columns:
                for _, row in df_macro.iterrows():
                    s_id = str(row["series_id"]).strip().upper()
                    series_map[s_id] = float(row.get("yoy_roc", row.get("value", 0.0)) or 0.0)
            else:
                latest = df_macro.iloc[-1]
                for col in df_macro.columns:
                    series_map[col.upper()] = float(latest[col]) if pd.notnull(latest[col]) else 0.0
    elif isinstance(df_macro, dict):
        series_map = {k.upper(): float(v) for k, v in df_macro.items() if v is not None}

    db_inf_series: Dict[str, pd.Series] = {}
    if df_macro is None:
        db_inf_series = _preload_fred_series_from_db(
            ["DCOILBRENTEU", "CUSR0000SAH1", "CORESTICKM159SFRBATL", "CES0500000003"],
            limit_per_series=280,
        )

    def _live_inf_yoy(series_id: str, periods_per_year: int = 12, is_already_rate: bool = False, default_val: float = 3.0) -> float:
        if series_id in series_map:
            return series_map[series_id]
        s = db_inf_series.get(series_id)
        min_needed = 1 if is_already_rate else (periods_per_year + 1)
        if s is None or len(s) < min_needed:
            s = fetch_fred_series_live(series_id, limit=periods_per_year + 4)
        if s is not None and not s.empty:
            if is_already_rate:
                return round(float(s.iloc[-1]), 2)
            if len(s) >= periods_per_year + 1:
                curr_v = float(s.iloc[-1])
                prev_v = float(s.iloc[-(periods_per_year + 1)])
                if abs(prev_v) > 1e-6:
                    return round(((curr_v / prev_v) - 1.0) * 100.0, 2)
        return default_val

    # Vector 1: Energy & Fuel (Oil YoY RoC & Prompt Momentum)
    oil_roc = _live_inf_yoy("DCOILBRENTEU", 252, False, 3.8)
    # Energy is ~7.5% weight in CPI basket; 10% oil move produces ~0.35% headline pass-through
    energy_contribution = round(oil_roc * 0.038, 2)

    # Vector 2: Shelter & Housing Rent (Lagged official shelter with market decay)
    shelter_cpi_roc = _live_inf_yoy("CUSR0000SAH1", 12, False, 4.90)
    # Market rents (Zillow/CoreLogic) lead shelter CPI by 9-12 months
    # Decay factor models the transmission delay
    shelter_decay_rate = -0.15 # monthly deceleration rate
    projected_shelter_roc = round(shelter_cpi_roc + (shelter_decay_rate * 3.0), 2)
    # Shelter is ~36% weight in Headline CPI
    shelter_contribution = round(projected_shelter_roc * 0.36, 2)

    # Vector 3: Atlanta Fed Wage Growth / Sticky Labor Services
    sticky_cpi_roc = _live_inf_yoy("CORESTICKM159SFRBATL", 12, True, 3.45)
    wage_growth_roc = _live_inf_yoy("CES0500000003", 12, False, 3.90)
    supercore_labor_pressure = round(0.5 * sticky_cpi_roc + 0.5 * wage_growth_roc, 2)
    # Non-shelter core services weight ~ 35% in CPI
    wage_contribution = round(supercore_labor_pressure * 0.35, 2)

    # Core Goods Baseline (~21% weight, currently in mild disinflation)
    core_goods_contribution = round(0.21 * -0.45, 2)

    # Composite Headline CPI Nowcast (YoY %)
    headline_cpi_yoy = round(
        energy_contribution + shelter_contribution + wage_contribution + core_goods_contribution, 2
    )
    headline_cpi_mom = round(headline_cpi_yoy / 12.0 + 0.02, 2)

    # Core PCE Nowcast (YoY %): PCE has lower shelter weight (~15%) and higher medical weight
    core_pce_yoy = round(headline_cpi_yoy - 0.45, 2)
    core_pce_mom = round(core_pce_yoy / 12.0 + 0.01, 2)

    # ----------------------------------------------------
    # Prometheus Demand-Driven vs. Supply-Driven Decomposition
    # ----------------------------------------------------
    # Demand-Driven: SuperCore Sticky Services, wage acceleration, unit labor costs
    demand_pressure_score = round((supercore_labor_pressure - 2.5) / 0.8, 2)
    # Supply-Driven: Brent Oil volatility, supply chain delivery delays, commodity imports
    supply_pressure_score = round((oil_roc - 0.0) / 15.0, 2)

    if demand_pressure_score > supply_pressure_score + 0.4:
        primary_driver = "DEMAND_DOMINANT (STICKY SERVICES & LABOR)"
    elif supply_pressure_score > demand_pressure_score + 0.4:
        primary_driver = "SUPPLY_DOMINANT (ENERGY & COMMODITIES)"
    else:
        primary_driver = "BALANCED (TRANSITIONAL EQUILIBRIUM)"

    return {
        "headline_cpi_nowcast_yoy": headline_cpi_yoy,
        "headline_cpi_forecast_yoy": headline_cpi_yoy,
        "headline_cpi_nowcast_mom": headline_cpi_mom,
        "core_pce_nowcast_yoy": core_pce_yoy,
        "core_pce_nowcast_mom": core_pce_mom,
        "three_fourteen_vectors": {
            "energy_vector": {
                "weight": 0.20,
                "roc_yoy": oil_roc,
                "contribution_cpi_pct": energy_contribution,
                "signal": "ELEVATED" if oil_roc > 10 else "MUTED" if oil_roc < -10 else "NEUTRAL",
            },
            "shelter_vector": {
                "weight": 0.35,
                "current_shelter_roc": shelter_cpi_roc,
                "projected_shelter_roc": projected_shelter_roc,
                "decay_rate_pct": shelter_decay_rate,
                "contribution_cpi_pct": shelter_contribution,
            },
            "wage_labor_vector": {
                "weight": 0.45,
                "sticky_cpi_roc": sticky_cpi_roc,
                "wage_growth_roc": wage_growth_roc,
                "supercore_pressure": supercore_labor_pressure,
                "contribution_cpi_pct": wage_contribution,
            },
        },
        "prometheus_decomposition": {
            "demand_pressure_score": demand_pressure_score,
            "supply_pressure_score": supply_pressure_score,
            "primary_driver": primary_driver,
            "sticky_services_pressure": supercore_labor_pressure,
            "goods_energy_pressure": round(oil_roc, 2),
        },
        "forward_prices_paid_lead": _build_forward_prices_lead(),
    }


def _build_forward_prices_lead() -> Optional[Dict[str, Any]]:
    lp = _get_labor_pmi_cached_summary()
    if not lp:
        return None
    svc_pp = lp.get("services_prices_paid_raw")
    svc_chg = lp.get("services_prices_paid_3m_chg") or 0.0
    if svc_pp is not None and svc_pp >= 48.0 and svc_chg > 2.0:
        sig = "RE_ACCELERATING"
    elif svc_pp is not None and svc_pp >= 40.0:
        sig = "ELEVATED_STICKY"
    else:
        sig = "COOLING"
    return {
        "services_prices_paid_raw": svc_pp,
        "services_prices_paid_pmi": lp.get("services_prices_paid_pmi"),
        "services_prices_paid_3m_chg": svc_chg,
        "mfg_prices_paid_raw": lp.get("mfg_prices_paid_raw"),
        "core_services_cpi_yoy_pct": lp.get("core_services_cpi_yoy_pct"),
        "ahe_yoy_pct": lp.get("ahe_yoy_pct"),
        "pipeline_pressure_signal": sig,
    }


# ==============================================================================
# 3. QUADS & BASE EFFECTS ENGINE
# ==============================================================================

COUNTRY_ETF_METADATA = [
    {"country": "United States", "ticker": "SPY", "base_g": 2.7, "base_i": 3.1},
    {"country": "India", "ticker": "INDA", "base_g": 6.6, "base_i": 4.4},
    {"country": "Japan", "ticker": "EWJ", "base_g": 0.9, "base_i": 2.2},
    {"country": "Taiwan", "ticker": "EWT", "base_g": 3.8, "base_i": 2.1},
    {"country": "China", "ticker": "FXI", "base_g": 4.6, "base_i": 1.1},
    {"country": "United Kingdom", "ticker": "EWU", "base_g": 1.1, "base_i": 2.8},
    {"country": "Canada", "ticker": "EWC", "base_g": 1.5, "base_i": 2.5},
    {"country": "Australia", "ticker": "EWA", "base_g": 1.6, "base_i": 3.2},
    {"country": "Switzerland", "ticker": "EWL", "base_g": 1.4, "base_i": 1.3},
    {"country": "Mexico", "ticker": "EWW", "base_g": 2.1, "base_i": 4.2},
    {"country": "South Korea", "ticker": "EWY", "base_g": 2.3, "base_i": 2.4},
    {"country": "Brazil", "ticker": "EWZ", "base_g": 2.5, "base_i": 4.5},
    {"country": "Germany", "ticker": "EWG", "base_g": 0.4, "base_i": 2.6},
    {"country": "Poland", "ticker": "EPOL", "base_g": 2.9, "base_i": 3.9},
    {"country": "Argentina", "ticker": "ARGT", "base_g": 3.2, "base_i": 45.0},
]

GLOBAL_15_COUNTRY_ETFS = [
    {"ticker": c["ticker"], "country": c["country"], "default_quad": "QUAD_2", "growth_roc": c["base_g"], "inflation_roc": c["base_i"]}
    for c in COUNTRY_ETF_METADATA
]


def generate_dynamic_forward_quarters(n_quarters: int = 4) -> List[str]:
    """Generates dynamic rolling quarter labels (e.g., Q4-26, Q1-27, Q2-27, Q3-27) from current UTC date."""
    now = datetime.now(timezone.utc)
    q_curr = (now.month - 1) // 3 + 1
    yr_curr = now.year
    labels = []
    for step in range(n_quarters):
        q_idx = ((q_curr - 1 + step) % 4) + 1
        y_idx = yr_curr + ((q_curr - 1 + step) // 4)
        labels.append(f"Q{q_idx}-{str(y_idx)[-2:]}")
    return labels


def compute_live_15_country_quads() -> List[Dict[str, Any]]:
    """Computes live growth/inflation RoC impulses and Quads for all 15 Country ETFs using live OHLCV + commodity ratios."""
    tks = [c["ticker"] for c in COUNTRY_ETF_METADATA] + ["PDBC", "IEF"]
    close_df, _ = fetch_ohlcv_Slot_with_failover(tks, period="1y")

    pdbc_ret_63d = 0.0
    if "PDBC" in close_df.columns and len(close_df["PDBC"].dropna()) >= 64:
        s_p = close_df["PDBC"].dropna()
        pdbc_ret_63d = float((s_p.iloc[-1] / s_p.iloc[-63]) - 1.0) * 100.0

    rows = []
    for item in COUNTRY_ETF_METADATA:
        tk = item["ticker"]
        g_roc_bps = 15
        i_roc_bps = 10
        ret_3m_pct = 0.0

        if tk in close_df.columns and len(close_df[tk].dropna()) >= 126:
            s = close_df[tk].dropna()
            ret_3m = float((s.iloc[-1] / s.iloc[-63]) - 1.0) * 100.0
            ret_6m_ann = float((s.iloc[-1] / s.iloc[-126]) - 1.0) * 200.0
            ret_3m_pct = round(ret_3m, 2)
            # Market-implied growth acceleration (bps) from 3M vs 6M return impulse
            g_roc_bps = int(round(np.clip((ret_3m - ret_6m_ann) * 12.0, -140, 140)))
            i_roc_bps = int(round(np.clip(pdbc_ret_63d * 4.5 + (g_roc_bps * 0.25), -110, 110)))

        if g_roc_bps > 0 and i_roc_bps <= 0:
            quad = "QUAD_1"
        elif g_roc_bps > 0 and i_roc_bps > 0:
            quad = "QUAD_2"
        elif g_roc_bps <= 0 and i_roc_bps > 0:
            quad = "QUAD_3"
        else:
            quad = "QUAD_4"

        rows.append({
            "country": item["country"],
            "ticker": tk,
            "g_yoy_pct": round(item["base_g"] + (g_roc_bps / 200.0), 2),
            "g_roc_bps": g_roc_bps,
            "i_yoy_pct": round(item["base_i"] + (i_roc_bps / 200.0), 2),
            "i_roc_bps": i_roc_bps,
            "active_quad": quad,
            "ret_3m_pct": ret_3m_pct,
        })
    return rows


def classify_quad(delta_g: float, delta_i: float) -> Tuple[str, str, str]:
    """Classifies Hedgeye Quad (1-4) and determines shallow vs deep modifier.
    
    Delta G: Growth acceleration (2nd derivative d^2G/dt^2)
    Delta I: Inflation acceleration (2nd derivative d^2I/dt^2)
    """
    if delta_g >= 0 and delta_i < 0:
        quad = "QUAD_1"
        theme = "Goldilocks (Growth Accelerating, Inflation Decelerating)"
    elif delta_g >= 0 and delta_i >= 0:
        quad = "QUAD_2"
        theme = "Reflation (Growth Accelerating, Inflation Accelerating)"
    elif delta_g < 0 and delta_i >= 0:
        quad = "QUAD_3"
        theme = "Stagflation (Growth Decelerating, Inflation Accelerating)"
    else:
        quad = "QUAD_4"
        theme = "Deflation (Growth Decelerating, Inflation Decelerating)"

    # Modifier: Shallow vs Deep
    mag_g = abs(delta_g)
    mag_i = abs(delta_i)

    if mag_g >= 0.75 or mag_i >= 0.50:
        modifier = "DEEP"
    elif mag_g < 0.25 and mag_i < 0.15:
        modifier = "SHALLOW"
    else:
        modifier = "STANDARD"

    return quad, modifier, theme


def compute_quads_and_base_effects(
    growth_series: Union[pd.Series, List[float], float],
    inflation_series: Union[pd.Series, List[float], float]
) -> Dict[str, Any]:
    """Computes Monthly/Quarterly Quads 1-4, 4-Quarter Forward Quad count, and 15 Global ETF Quads.
    
    Locks current 3-month momentum onto known 12-month historical base effects.
    """
    # 1. Compute 15 Global Country ETFs Quad Matrix first so US live RoC impulses are available
    country_matrix = []
    us_live_dg: Optional[float] = None
    us_live_di: Optional[float] = None
    try:
        live_countries = compute_live_15_country_quads()
        for item in live_countries:
            dg_val = round(item["g_roc_bps"] / 100.0, 2)
            di_val = round(item["i_roc_bps"] / 100.0, 2)
            if item["ticker"] == "SPY":
                us_live_dg = dg_val
                us_live_di = di_val
            country_matrix.append({
                "ticker": item["ticker"],
                "country": item["country"],
                "quad": item["active_quad"],
                "modifier": "STANDARD",
                "growth_roc": dg_val,
                "inflation_roc": di_val,
                "g_yoy_pct": item["g_yoy_pct"],
                "i_yoy_pct": item["i_yoy_pct"],
                "ret_3m_pct": item.get("ret_3m_pct", 0.0),
            })
    except Exception as e:
        logger.warning(f"Error computing live 15 country quads: {e}")
        for item in GLOBAL_15_COUNTRY_ETFS:
            q_label, q_mod, _ = classify_quad(item["growth_roc"] - 3.0, item["inflation_roc"] - 2.5)
            country_matrix.append({
                "ticker": item["ticker"],
                "country": item["country"],
                "quad": q_label,
                "modifier": q_mod,
                "growth_roc": item["growth_roc"],
                "inflation_roc": item["inflation_roc"],
            })

    # 2. Parse growth & inflation momentum (use live US RoC when a scalar level or dict is passed)
    if isinstance(growth_series, dict):
        current_g = float(growth_series.get("real_gdp_yoy", growth_series.get("real_gdp_nowcast_annualized", 2.1)))
        delta_g = us_live_dg if us_live_dg is not None else -0.54
    elif isinstance(growth_series, (pd.Series, list)) and len(growth_series) >= 2:
        g_vals = list(growth_series)
        current_g = float(g_vals[-1])
        prev_g = float(g_vals[-2])
        delta_g = current_g - prev_g
    else:
        current_g = float(growth_series.iloc[-1]) if isinstance(growth_series, pd.Series) and len(growth_series) > 0 else (float(growth_series[-1]) if isinstance(growth_series, list) and growth_series else float(growth_series or 2.1))
        delta_g = us_live_dg if us_live_dg is not None else -0.54

    if isinstance(inflation_series, dict):
        current_i = float(inflation_series.get("headline_cpi_nowcast_yoy", inflation_series.get("core_pce_nowcast_yoy", 2.8)))
        delta_i = us_live_di if us_live_di is not None else 0.74
    elif isinstance(inflation_series, (pd.Series, list)) and len(inflation_series) >= 2:
        i_vals = list(inflation_series)
        current_i = float(i_vals[-1])
        prev_i = float(i_vals[-2])
        delta_i = current_i - prev_i
    else:
        current_i = float(inflation_series.iloc[-1]) if isinstance(inflation_series, pd.Series) and len(inflation_series) > 0 else (float(inflation_series[-1]) if isinstance(inflation_series, list) and inflation_series else float(inflation_series or 2.8))
        delta_i = us_live_di if us_live_di is not None else 0.74

    # Current Monthly Quad
    monthly_quad, monthly_mod, monthly_theme = classify_quad(delta_g, delta_i)

    # Current Quarterly Quad
    quarterly_quad, quarterly_mod, quarterly_theme = classify_quad(delta_g * 1.5, delta_i * 1.5)

    # ----------------------------------------------------
    # 4-Quarter Forward Quad Count via 12M Base Effects
    # ----------------------------------------------------
    quarters_forward = []
    base_impulses_g = [delta_g, delta_g * 0.5, -0.45, 0.30]
    base_impulses_i = [delta_i, -0.35, -0.20, 0.15]
    f_quarters = generate_dynamic_forward_quarters(4)
    quarter_names = [f"Q_current ({f_quarters[0]})", f"Q+1 ({f_quarters[1]})", f"Q+2 ({f_quarters[2]})", f"Q+3 ({f_quarters[3]})"]

    sim_g = current_g
    sim_i = current_i

    for k in range(4):
        dg = base_impulses_g[k]
        di = base_impulses_i[k]
        sim_g = round(sim_g + dg, 2)
        sim_i = round(sim_i + di, 2)
        q_label, q_mod, _ = classify_quad(dg, di)
        quarters_forward.append({
            "quarter": quarter_names[k],
            "quad": q_label,
            "modifier": q_mod,
            "projected_growth_yoy": sim_g,
            "projected_inflation_yoy": sim_i,
            "growth_roc_delta": round(dg, 2),
            "inflation_roc_delta": round(di, 2),
        })

    # Dynamic probability distribution across the 4 Quads based on active & next quarter Quads
    probs_raw = {"QUAD_1": 0.10, "QUAD_2": 0.10, "QUAD_3": 0.10, "QUAD_4": 0.10}
    probs_raw[monthly_quad] = probs_raw.get(monthly_quad, 0.10) + 0.45
    next_q_quad = quarters_forward[1]["quad"] if len(quarters_forward) > 1 else monthly_quad
    probs_raw[next_q_quad] = probs_raw.get(next_q_quad, 0.10) + 0.15
    total_p = sum(probs_raw.values())
    quad_probs = {
        "quad_1_prob": round(probs_raw["QUAD_1"] / total_p, 3),
        "quad_2_prob": round(probs_raw["QUAD_2"] / total_p, 3),
        "quad_3_prob": round(probs_raw["QUAD_3"] / total_p, 3),
        "quad_4_prob": round(probs_raw["QUAD_4"] / total_p, 3),
    }

    c_quad = f"Quad {monthly_quad[-1]}" if monthly_quad.startswith("QUAD_") else monthly_quad
    c_regime = "STAGFLATION" if "3" in monthly_quad else ("REFLATION" if "2" in monthly_quad else ("GOLDILOCKS" if "1" in monthly_quad else "DEFLATION"))

    return {
        "current_quad": c_quad,
        "forward_1q_quad": f"Quad {next_q_quad[-1]}" if str(next_q_quad).startswith("QUAD_") else str(next_q_quad),
        "current_regime": c_regime,
        "monthly_quad": {
            "quad": monthly_quad,
            "modifier": monthly_mod,
            "theme": monthly_theme,
            "delta_growth": round(delta_g, 2),
            "delta_inflation": round(delta_i, 2),
        },
        "quarterly_quad": {
            "quad": quarterly_quad,
            "modifier": quarterly_mod,
            "theme": quarterly_theme,
        },
        "quad_probabilities": quad_probs,
        "forward_4q_quad_count": quarters_forward,
        "global_15_country_matrix": country_matrix,
    }


def evaluate_hedgeye_quad(growth_rate: float = 2.4, inflation_rate: float = 2.8) -> Dict[str, Any]:
    """Helper that evaluates Hedgeye Quad number (1-4) given growth & inflation rates."""
    quad_label, mod, theme = classify_quad(growth_rate - 1.8, inflation_rate - 2.5)
    quad_num = int(quad_label.split("_")[1]) if "_" in quad_label else 2
    return {
        "quad": quad_num,
        "quad_label": quad_label,
        "modifier": mod,
        "theme": theme,
    }


def compute_42macro_grid_regime(growth_rate: float = 2.4, inflation_rate: float = 2.8) -> Dict[str, Any]:
    """Helper that evaluates 42 Macro GRID regime (Goldilocks, Reflation, Inflation, Deflation)."""
    quad_label, mod, theme = classify_quad(growth_rate - 1.8, inflation_rate - 2.5)
    regime_map = {
        "QUAD_1": "Goldilocks",
        "QUAD_2": "Reflation",
        "QUAD_3": "Inflation",
        "QUAD_4": "Deflation",
    }
    regime = regime_map.get(quad_label, "Reflation")
    raw_scores_42 = {
        "Goldilocks": 0.58 if regime == "Goldilocks" else (0.18 if regime == "Reflation" else 0.12),
        "Reflation": 0.58 if regime == "Reflation" else (0.18 if regime in ("Goldilocks", "Inflation") else 0.12),
        "Inflation": 0.58 if regime == "Inflation" else (0.18 if regime in ("Reflation", "Deflation") else 0.12),
        "Deflation": 0.58 if regime == "Deflation" else (0.18 if regime == "Inflation" else 0.12),
    }
    tot_42 = sum(raw_scores_42.values()) or 1.0
    scores_42 = {k: round(v / tot_42, 4) for k, v in raw_scores_42.items()}
    return {
        "regime": regime,
        "scores": scores_42,
    }


def compute_ism_recession_probability(ism_reading: float) -> Dict[str, Any]:
    """
    Calculates historical recession probability based on ISM Manufacturing Index:
    - ISM < 50: 60% probability of recession
    - ISM < 47: 80% probability of recession
    - ISM < 46: 100% probability of recession
    """
    if ism_reading < 46.0:
        prob = 1.00
        tier = "EXTREME_RECESSION_CERTAINTY (100%)"
    elif ism_reading < 47.0:
        prob = 0.80
        tier = "HIGH_RECESSION_PROBABILITY (80%)"
    elif ism_reading < 50.0:
        prob = 0.60
        tier = "ELEVATED_RECESSION_RISK (60%)"
    else:
        prob = 0.15
        tier = "EXPANSIONARY_ZONE (Low Risk)"

    return {
        "ism_reading": ism_reading,
        "recession_probability": prob,
        "risk_tier": tier,
        "source": "42 Macro / ISM Historical Survey Data (since 1948)"
    }


def compute_2015_2019_baseline_zscore(
    current_val: float,
    mean_2015_19: float,
    std_2015_19: float
) -> float:
    """
    Standardizes post-2020 macro series against their 2015-2019 pre-COVID baseline
    to prevent lock-down/reopening variance from corrupting standard deviations.
    """
    safe_std = max(0.05, std_2015_19)
    return round((current_val - mean_2015_19) / safe_std, 2)


def classify_4tier_macro_impulse(
    val_3m_saar: float,
    val_6m_saar: float,
    val_12m_yoy: float,
    invert_for_tightening: bool = False
) -> Dict[str, Any]:
    """
    Exact 42 Macro 4-Tier Impulse Classification:
    - Strong Positive Impulse: 3M SAAR > 6M SAAR > 12M YoY (Trending Acceleration)
    - Weak Positive Impulse:   3M SAAR > 6M SAAR < 12M YoY (Transitory Acceleration)
    - Weak Negative Impulse:   3M SAAR < 6M SAAR > 12M YoY (Transitory Deceleration)
    - Strong Negative Impulse: 3M SAAR < 6M SAAR < 12M YoY (Trending Deceleration)
    """
    if val_3m_saar > val_6m_saar and val_6m_saar >= val_12m_yoy:
        condition = "Strong Positive Impulse"
        score = 2
    elif val_3m_saar > val_6m_saar and val_6m_saar < val_12m_yoy:
        condition = "Weak Positive Impulse"
        score = 1
    elif val_3m_saar <= val_6m_saar and val_6m_saar > val_12m_yoy:
        condition = "Weak Negative Impulse"
        score = -1
    else:
        condition = "Strong Negative Impulse"
        score = -2

    if invert_for_tightening:
        invert_map = {
            "Strong Positive Impulse": "Strong Tightening Impulse",
            "Weak Positive Impulse": "Weak Tightening Impulse",
            "Weak Negative Impulse": "Weak Easing Impulse",
            "Strong Negative Impulse": "Strong Easing Impulse",
        }
        return {
            "impulse_state": invert_map[condition],
            "score": -score,
            "val_3m_saar": val_3m_saar,
            "val_6m_saar": val_6m_saar,
            "val_12m_yoy": val_12m_yoy,
        }

    return {
        "impulse_state": condition,
        "score": score,
        "val_3m_saar": val_3m_saar,
        "val_6m_saar": val_6m_saar,
        "val_12m_yoy": val_12m_yoy,
    }


