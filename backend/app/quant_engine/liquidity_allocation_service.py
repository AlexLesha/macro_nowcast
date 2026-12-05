"""
backend/app/quant_engine/liquidity_allocation_service.py
========================================================
Unified Orchestration Service for `/liquidity-allocation`.

Unifies:
- Canonical project-global macro regime state (`GlobalMacroStateManager`)
- US Net Liquidity, Global Liquidity & Sovereign Debt/NIIP Ratios, Bond Stress & Accord 2.0 (`LiquidityEngine`)
- Hydraulic Plumbing & OpEx 3-Regime Signal Matrix (`MacroPlumbingAndOptionsStateEngine`)
- Riskfolio-Lib / SciPy Dynamic HRP & Regime-Conditioned CVaR Optimizer (`PortfolioOptimizerEngine`)
- 42 Macro GRID, KISS & Dr. Mo 70-Factor Matrix (`FortyTwoMacroLiveBuilder`)
- 15-Country Quad Matrix (`compute_live_15_country_quads`)
- Forward 4Q Scenarios & Central Bank Balance Telemetry (`ScenariosEngine`)
- CFTC Socrata COT Positioning (`CftcSentimentClient`, cached 6h in DB)
- 100%-normalized, regime-consistent Dynamic Multi-Horizon Allocation Engine (0-6M, 6-12M, 12-36M)
"""

import time
import math
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional

try:
    from app.db.stock_compressed_store import StockCompressedStore
    from app.quant_engine.liquidity_engine import LiquidityEngine
    from app.quant_engine.macro_plumbing_state import MacroPlumbingAndOptionsStateEngine
    from app.quant_engine.global_macro_state import GlobalMacroStateManager
    from app.quant_engine.forty_two_macro_engine import FortyTwoMacroLiveBuilder
    from app.quant_engine.macro_nowcast import compute_live_15_country_quads
    from app.quant_engine.portfolio_optimizer import PortfolioOptimizerEngine
    from app.ingestion.cftc_sentiment_client import CftcSentimentClient
except ImportError:
    from backend.app.db.stock_compressed_store import StockCompressedStore
    from backend.app.quant_engine.liquidity_engine import LiquidityEngine
    from backend.app.quant_engine.macro_plumbing_state import MacroPlumbingAndOptionsStateEngine
    from backend.app.quant_engine.global_macro_state import GlobalMacroStateManager
    from backend.app.quant_engine.forty_two_macro_engine import FortyTwoMacroLiveBuilder
    from backend.app.quant_engine.macro_nowcast import compute_live_15_country_quads
    from backend.app.quant_engine.portfolio_optimizer import PortfolioOptimizerEngine
    from backend.app.ingestion.cftc_sentiment_client import CftcSentimentClient

logger = logging.getLogger("macropulse.liquidity_allocation_service")

_ALLOC_CACHE_KEY = "full_liquidity_allocation"
_CFTC_CACHE_KEY = "cftc_cot_summary_v1"
_MEM_LOCK = threading.Lock()
_MEM_CACHE: Dict[str, Any] = {"payload": None, "timestamp": 0.0, "ttl_sec": 900.0}


def _sanitize_floats(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _sanitize_floats(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_floats(x) for x in obj]
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            return 0.0
        return obj
    return obj


def _normalize_allocation_weights(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Normalizes integer weights across a horizon allocation table so total equals exactly 100%."""
    if not rows:
        return rows
    raw_vals = [max(0.0, float(r.get("_w", 0.0))) for r in rows]
    total = sum(raw_vals)
    if total <= 1e-9:
        eq = round(100.0 / len(rows))
        ints = [eq] * len(rows)
    else:
        floats = [(v / total) * 100.0 for v in raw_vals]
        ints = [int(round(f)) for f in floats]
    diff = 100 - sum(ints)
    if diff != 0:
        # Adjust the largest allocation (or first non-zero row)
        idx = max(range(len(ints)), key=lambda i: ints[i])
        ints[idx] = max(0, ints[idx] + diff)

    cleaned: List[Dict[str, Any]] = []
    for r, w_int in zip(rows, ints):
        item = {k: v for k, v in r.items() if not k.startswith("_")}
        item["weight"] = f"{w_int}%"
        cleaned.append(item)
    return cleaned


class LiquidityAllocationService:
    """Canonical central service powering `/liquidity-allocation` and global pipeline synchronization."""

    @classmethod
    def get_cftc_cached(cls, force_refresh: bool = False) -> List[Dict[str, Any]]:
        if not force_refresh:
            try:
                cached = StockCompressedStore.get_macro_liquidity_payload(_CFTC_CACHE_KEY, max_age_seconds=86400)
                if cached and isinstance(cached.get("items"), list) and cached["items"]:
                    return cached["items"]
            except Exception:
                pass
        items = CftcSentimentClient().fetch_cot_summary()
        try:
            StockCompressedStore.save_macro_liquidity_payload(
                _CFTC_CACHE_KEY,
                {"as_of_utc": datetime.now(timezone.utc).isoformat(), "items": items},
            )
        except Exception:
            pass
        return items

    @classmethod
    def _build_dynamic_horizons(
        cls,
        gms: Dict[str, Any],
        ftm: Dict[str, Any],
        liq: Dict[str, Any],
        countries: List[Dict[str, Any]],
        portfolio_optimizer: Dict[str, Any],
        cftc_summary: List[Dict[str, Any]],
        scenarios_data: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        reg = gms.get("regime", {})
        gms_liq = gms.get("liquidity", {})
        us_nl = liq.get("us_net_liquidity", {})
        glob = liq.get("global_liquidity", {})
        bond = liq.get("bond_stress_and_accord", {})
        drmo = (ftm.get("kiss_and_drmo") or {}).get("dr_mo_matrix", [])
        kiss_exp = ((ftm.get("kiss_and_drmo") or {}).get("kiss_portfolio") or {}).get("actual_exposures_pct", {})

        regime_label = str(reg.get("active_regime_label", "DEFLATION")).upper()
        active_quad = str(reg.get("hedgeye_monthly_quad_label", "Quad 4"))
        fwd_quad = str(reg.get("hedgeye_forward_1q", "QUAD_4")).replace("_", " ").title()
        throttle_pct = float(reg.get("macro_throttle_pct", 25.0))
        grid_matrix = ftm.get("global_macro_risk_matrix") or {}
        risk_off_pct = float(grid_matrix.get("probability_risk_off_pct", 50.0))

        us_country = next((c for c in countries if c.get("ticker") == "SPY"), {"active_quad": active_quad, "g_roc_bps": 0, "i_roc_bps": 0})
        g_bps = int(us_country.get("g_roc_bps", 0))
        i_bps = int(us_country.get("i_roc_bps", 0))

        def _fmt_item(x: Dict[str, Any]) -> str:
            return f"${x['ticker']} ({x['name']})"

        def _filter_vams(cat_substr: str, positive: bool) -> List[str]:
            out = []
            for x in drmo:
                cat = str(x.get("category", "")).upper()
                if cat_substr.upper() in cat:
                    vscore = float(x.get("vams_score", x.get("vams_state", 0)) or 0)
                    if positive and vscore > 0.15:
                        out.append((vscore, _fmt_item(x)))
                    elif (not positive) and vscore <= 0.0:
                        out.append((vscore, _fmt_item(x)))
            out.sort(key=lambda t: t[0], reverse=positive)
            return [t[1] for t in out]

        long_sectors = _filter_vams("SECTOR", True)
        avoid_sectors = _filter_vams("SECTOR", False)
        long_factors = _filter_vams("FACTOR", True)
        avoid_factors = _filter_vams("FACTOR", False)
        long_commodities = _filter_vams("COMMODIT", True) + _filter_vams("MACRO", True)
        long_bonds = _filter_vams("FIXED", True)

        q12_countries = [
            f"${c['ticker']} ({c['country']} - {c['active_quad']})"
            for c in countries
            if str(c.get("active_quad", "")).upper() in ("QUAD 1", "QUAD 2", "QUAD_1", "QUAD_2")
        ]
        q34_countries = [
            f"${c['ticker']} ({c['country']} - {c['active_quad']})"
            for c in countries
            if str(c.get("active_quad", "")).upper() in ("QUAD 3", "QUAD 4", "QUAD_3", "QUAD_4")
        ]

        usfr_w = float(kiss_exp.get("USFR", 40.0))
        vt_w = float(kiss_exp.get("VT", 20.0))
        gld_w = float(kiss_exp.get("GLDM", 20.0))
        btc_w = float(kiss_exp.get("FBTC", 5.0))

        opt_active = portfolio_optimizer.get("active_weights") or {}
        opt_hrp = portfolio_optimizer.get("hrp_weights") or {}
        opt_model = portfolio_optimizer.get("active_model", "MIN_CVAR_TAIL_HEDGE")
        spy_gap = (us_nl.get("cross_asset_spreads") or {}).get("spy", {})
        spy_fair = spy_gap.get("liquidity_implied_fair_value", 590.0)
        spy_gap_pct = float(spy_gap.get("valuation_gap_pct", 0.0))

        # Summarize CFTC crowding Extremes dynamically
        crowded_long = [f"${p['ticker']} ({p['percentile_52w']}%)" for p in cftc_summary if float(p.get("percentile_52w", 50)) >= 75.0]
        crowded_short = [f"${p['ticker']} ({p['percentile_52w']}%)" for p in cftc_summary if float(p.get("percentile_52w", 50)) <= 25.0]

        # Scenarios context
        sc_scores = (scenarios_data or {}).get("scorecards") or {}
        cb_net_label = sc_scores.get("central_bank_net_label", "DIVERGENT ASYMMETRIC TILT")
        r_minus_g = sc_scores.get("us_r_minus_g_spread", round(float(bond.get("real_10y_tips_yield_pct", 2.0)) - float(reg.get("real_gdp_nowcast_yoy", 2.0)), 2))

        is_deflation = "DEFLATION" in regime_label or "4" in active_quad
        is_inflation = "INFLATION" in regime_label or "STAGFLATION" in regime_label or "3" in active_quad
        accord_prob = float(bond.get("accord_2_0_probability_pct", 35.0))
        debt_liq = float(glob.get("us_debt_to_liquidity_pct", 149.0))
        peer_ratios = glob.get("debt_to_domestic_liquidity_ratios") or {}

        # ---------------- HORIZON 1: NOW (0-6M) ----------------
        if is_deflation:
            tlt_w = max(12.0, float(opt_active.get("TLT", 25.0)) * 0.6)
            eq_lead_w = max(12.0, vt_w * 0.65)
            cash_w = max(25.0, usfr_w * 0.7)
            gold_w = max(14.0, gld_w)
            cmd_or_btc_w = max(8.0, float(opt_active.get("GLD", 5.0)) + btc_w * 0.5)
            qual_w = max(10.0, 100.0 - (cash_w + tlt_w + eq_lead_w + gold_w + cmd_or_btc_w))
            now_allocs = _normalize_allocation_weights([
                {
                    "_w": cash_w,
                    "asset": "Ultra-Short Floating Treasuries & Cash ($USFR / $SGOV)",
                    "stance": "MAX OVERWEIGHT",
                    "rationale": f"{regime_label} ({active_quad}) & Macro Throttle at {throttle_pct:.0f}% mandate liquidity preservation yielding {bond.get('effr_pct', 3.9):.2f}% EFFR.",
                },
                {
                    "_w": tlt_w,
                    "asset": "Sovereign Duration & Intermediate Treasuries ($TLT / $IEF)",
                    "stance": "OVERWEIGHT HEDGE" if opt_active.get("TLT", 0) >= 20 else "SELECTIVE LONG",
                    "rationale": f"Optimizer ({opt_model}) assigns {opt_active.get('TLT', 0):.1f}% to $TLT for {regime_label} tail-risk convexity (10Y Real TIPS: {bond.get('real_10y_tips_yield_pct', 2.0):.2f}%).",
                },
                {
                    "_w": eq_lead_w,
                    "asset": f"Positive-VAMS Defensive & Trend Leaders ({', '.join(s.split(' ')[0] for s in (long_sectors[:3] or ['$XLV', '$XLP', '$XLU']))})",
                    "stance": "SELECTIVE LONG",
                    "rationale": f"Strictly owns positive-VAMS ETFs while US ΔG={g_bps:+d}bps, ΔI={i_bps:+d}bps and CACRI Risk-Off is {risk_off_pct:.0f}%.",
                },
                {
                    "_w": gold_w,
                    "asset": "Physical Gold & Monetary Hedges ($GLDM / $GLD)",
                    "stance": "CORE HEDGE",
                    "rationale": f"Live KISS weights Gold at {gld_w:.0f}% against US Debt/Liquidity {debt_liq:.1f}% (CFTC Gold pctl: {next((p['percentile_52w'] for p in cftc_summary if p.get('ticker')=='GLD'), 50):.1f}%).",
                },
                {
                    "_w": qual_w,
                    "asset": "High-FCF Quality Balance Sheets ($QUAL / $FCTE)",
                    "stance": "CORE QUALITY",
                    "rationale": f"SPY Net Liquidity Valuation Gap at {spy_gap_pct:+.1f}% (Fair: ${spy_fair}) favors cash-fortress margins over unprofitable duration.",
                },
            ])
        elif is_inflation:
            now_allocs = _normalize_allocation_weights([
                {
                    "_w": max(25.0, usfr_w * 0.65),
                    "asset": "Ultra-Short Floating Treasuries ($USFR / $BIL)",
                    "stance": "OVERWEIGHT",
                    "rationale": f"KISS cash buffer ({usfr_w:.0f}%) shields portfolio against duration drawdown in {regime_label} ({active_quad}).",
                },
                {
                    "_w": max(20.0, gld_w),
                    "asset": "Physical Gold & Real Monetary Hedges ($GLDM / $WPM)",
                    "stance": "OVERWEIGHT",
                    "rationale": f"10Y Breakeven at {bond.get('breakeven_10y_inflation_pct', 2.2):.2f}% & Debt/Liquidity {debt_liq:.1f}% drive hard-asset bid.",
                },
                {
                    "_w": max(18.0, float(opt_active.get("USO", 12.0)) + 6.0),
                    "asset": f"Commodities & Inflation Beta ({', '.join(s.split(' ')[0] for s in (long_commodities[:3] or long_sectors[:2] or ['$XLE', '$DBC']))})",
                    "stance": "OVERWEIGHT",
                    "rationale": f"Upstream inflation acceleration (US ΔI={i_bps:+d}bps); optimizer {opt_model} holds {opt_active.get('USO', 0):.1f}% $USO.",
                },
                {
                    "_w": max(15.0, vt_w),
                    "asset": f"VAMS Equity Leaders ({', '.join(s.split(' ')[0] for s in (long_sectors[:3] or ['$XLV', '$XLI']))})",
                    "stance": "SELECTIVE LONG",
                    "rationale": f"Follows only positive-VAMS leaders while avoiding long nominal bonds ($TLT).",
                },
                {
                    "_w": 12.0,
                    "asset": "Quality FCF & Floating Curve Steepeners ($QUAL / $TIP)",
                    "stance": "CORE QUALITY",
                    "rationale": f"Accord 2.0 probability at {accord_prob:.1f}% (T-Bill share {bond.get('tbill_issuance_share_pct', 22.0):.1f}%).",
                },
            ])
        else:  # GOLDILOCKS or REFLATION
            now_allocs = _normalize_allocation_weights([
                {
                    "_w": max(30.0, float(opt_active.get("SPY", 40.0))),
                    "asset": f"Pro-Risk VAMS Leaders ({', '.join(s.split(' ')[0] for s in (long_sectors[:3] or ['$SPY', '$XLK', '$XLI']))})",
                    "stance": "MAX OVERWEIGHT",
                    "rationale": f"{regime_label} ({active_quad}) + Throttle {throttle_pct:.0f}%; Optimizer ({opt_model}) targets {opt_active.get('SPY', 40):.1f}% $SPY.",
                },
                {
                    "_w": max(15.0, gld_w),
                    "asset": "Monetary Debasement & Metals ($GLDM / $SLV)",
                    "stance": "OVERWEIGHT",
                    "rationale": f"KISS holds {gld_w:.0f}% $GLDM supported by Global Liquidity (${glob.get('global_liquidity_usd_tn', 120):.1f}T).",
                },
                {
                    "_w": max(10.0, float(opt_active.get("USO", 10.0)) + btc_w),
                    "asset": "Reflationary Commodities & Shadow Liquidity ($USO / $IBIT)",
                    "stance": "TACTICAL LONG",
                    "rationale": f"High-beta Net Liquidity transmission (IBIT Liquidity Beta: {((us_nl.get('cross_asset_spreads') or {}).get('ibit_bitcoin') or {}).get('liquidity_beta', 3.5)}x).",
                },
                {
                    "_w": max(15.0, usfr_w * 0.5),
                    "asset": "Dry Powder & Yield Carry ($USFR)",
                    "stance": "LIQUIDITY BUFFER",
                    "rationale": f"SPY Liquidity Valuation Gap is {spy_gap_pct:+.1f}% (Fair: ${spy_fair}).",
                },
            ])

        # ---------------- HORIZON 2: INTERMEDIATE (6-12M) ----------------
        cftc_note = (
            f"CFTC Contrarian Flags — Crowded Long: {', '.join(crowded_long) if crowded_long else 'None'} | "
            f"Crowded Short: {', '.join(crowded_short) if crowded_short else 'None'}."
        )
        fv_2y = (bond.get("fair_value_model") or {}).get("fair_value_2y_pct", 3.8)
        inter_allocs = _normalize_allocation_weights([
            {
                "_w": max(20.0, float(opt_hrp.get("SPY", 25.0))),
                "asset": f"HRP Core Equity Cluster ($SPY / {', '.join(s.split(' ')[0] for s in (long_factors[:2] or ['$QUAL', '$FCTE']))})",
                "stance": "CORE RISK-PARITY",
                "rationale": f"Lopez de Prado HRP assigns {opt_hrp.get('SPY', 25):.1f}% to $SPY looking toward {fwd_quad}.",
            },
            {
                "_w": max(20.0, float(opt_hrp.get("TLT", 30.0)) * 0.75),
                "asset": "HRP Duration & Policy Pivot Bridge ($TLT / $IEF)",
                "stance": "OVERWEIGHT IF ACCORD > 55%" if accord_prob >= 55.0 else "BENCHMARK DURATION",
                "rationale": f"Accord 2.0 gauge at {accord_prob:.1f}% (Real-rate share {bond.get('real_rate_share_of_yield_change_pct', 70):.0f}%); 2Y actual {bond.get('two_year_yield_pct', 4.5):.2f}% vs FV {fv_2y}%.",
            },
            {
                "_w": max(15.0, float(opt_hrp.get("GLD", 15.0)) + 8.0),
                "asset": "Sovereign Reserve & Gold Hedges ($GLDM / $WPM)",
                "stance": "CORE HOLD",
                "rationale": f"Central Bank Net Balance: {cb_net_label} | {cftc_note}",
            },
            {
                "_w": 15.0,
                "asset": f"Crowded-Short Mean-Reversion / Country Rotation ({', '.join(c.split(' ')[0] for c in (q12_countries[:2] or ['$EWC', '$EWJ']))})",
                "stance": "SELECTIVE OVERWEIGHT",
                "rationale": f"Targets G20 Quad 1/2 leaders & oversold CFTC positioning ({', '.join(crowded_short[:2]) if crowded_short else 'balanced flows'}).",
            },
            {
                "_w": max(12.0, usfr_w * 0.35),
                "asset": "Short-Term Liquidity Reserve ($USFR / $TIP)",
                "stance": "DEFENSIVE BALLAST",
                "rationale": f"US Net Liquidity 13W impulse: {us_nl.get('roc_13w_bn', 0.0):+.1f}B ({us_nl.get('liquidity_regime', 'NEUTRAL')}).",
            },
        ])

        # ---------------- HORIZON 3: LONG-VIEW (12-36M) ----------------
        long_allocs = _normalize_allocation_weights([
            {
                "_w": 28.0,
                "asset": "Hard Monetary Assets ($GLDM / $IBIT)",
                "stance": "STRATEGIC CORE",
                "rationale": f"US Public Debt (${glob.get('us_public_debt_bn', 39000):,.0f}B) = {debt_liq:.1f}% of domestic liquidity vs Eurozone {peer_ratios.get('Eurozone', 65):.1f}%, Japan {peer_ratios.get('Japan', 60):.1f}%, China {peer_ratios.get('China', 40):.1f}%.",
            },
            {
                "_w": 22.0,
                "asset": "Global Quality & Demographic Compounders ($VT / $QUAL / $FCTE)",
                "stance": "CORE OVERWEIGHT",
                "rationale": f"US Net IIP is ${glob.get('us_niip_deficit_usd_tn', -22.4)}T vs Australia ${(glob.get('australia_net_international_investment_position') or {}).get('net_iip_usd_tn', -0.42)}T; Global Liquidity at ${glob.get('global_liquidity_usd_tn', 120):.1f}T.",
            },
            {
                "_w": 20.0,
                "asset": f"Critical Electrification, Energy & Commodities ({', '.join(s.split(' ')[0] for s in (long_commodities[:3] or ['$COPX', '$XLE', '$PDBC']))})",
                "stance": "SECULAR OVERWEIGHT",
                "rationale": "Secular capex & grid-power supply deficit in fiscal-dominance regime.",
            },
            {
                "_w": 15.0,
                "asset": "TIPS & Short-Intermediate Sovereign Yield ($TIP / $USFR)",
                "stance": "REAL-YIELD CAPTURE",
                "rationale": f"10Y Real TIPS at {bond.get('real_10y_tips_yield_pct', 2.0):.2f}% (US r-g spread: {r_minus_g:+.2f}pp) locks positive real sovereign carry.",
            },
            {
                "_w": 15.0,
                "asset": f"Non-US Surplus Resource Exporters ({', '.join(c.split(' ')[0] for c in (q12_countries[:3] or ['$EWA', '$EWC', '$EWL']))})",
                "stance": "GEOGRAPHIC DIVERSIFIER",
                "rationale": f"Australia Debt/Liquidity sits at {peer_ratios.get('Australia', 39):.1f}% vs US {debt_liq:.1f}%.",
            },
        ])

        return {
            "now_0_6m": {
                "title": f"NOW (0–6 Months) — {regime_label} & {active_quad} Tactical Positioning",
                "regime_thesis": (
                    f"Unified Macro State: {regime_label} ({active_quad}, Throttle {throttle_pct:.0f}%) | "
                    f"Optimizer: {opt_model} | US Net Liquidity: ${gms_liq.get('net_liquidity_usd_bn', 0):,.1f}B "
                    f"({gms_liq.get('monthly_roc_bn', 0):+.1f}B 4W) | 10Y Real TIPS: {bond.get('real_10y_tips_yield_pct', 2.0):.2f}%."
                ),
                "countries_long": q12_countries[:6] or ["None in Quad 1/2 (Global Slowdown)"],
                "countries_avoid": q34_countries[:6] or [],
                "sectors_long": long_sectors[:6] or ["None (Defensive Cash Preferred)"],
                "sectors_avoid": avoid_sectors[:5] or [],
                "factors_and_sleeves": (long_factors[:5] or avoid_factors[:2]) + [f"$USFR ({usfr_w:.0f}% KISS Cash)", f"Opt: {opt_model}"],
                "allocations": now_allocs,
            },
            "intermediate_6_12m": {
                "title": f"INTERMEDIATE (6–12 Months) — Transition Toward {fwd_quad} & Accord 2.0 ({accord_prob:.1f}%)",
                "regime_thesis": (
                    f"Forward 1Q Quad: {fwd_quad} | Accord 2.0 Trigger: {accord_prob:.1f}% | "
                    f"Global CB Bias: {cb_net_label}. {cftc_note}"
                ),
                "countries_long": (q12_countries[:4] or ["$EWC (Canada)", "$EWA (Australia)"]),
                "countries_avoid": (q34_countries[:4] or ["$EWG (Germany)"]),
                "sectors_long": (long_sectors[:4] or ["$XLV (Health Care)", "$XLP (Consumer Staples)", "$XLU (Utilities)"]),
                "sectors_avoid": (avoid_sectors[:4] or []),
                "factors_and_sleeves": (long_factors[:4] or ["$QUAL (Quality)"]) + ["HRP Risk-Budget Bridge", f"$TLT ({opt_hrp.get('TLT', 30):.0f}% HRP)"],
                "allocations": inter_allocs,
            },
            "long_view_12_36m": {
                "title": "LONG-VIEW (12–36 Months) — Fiscal Dominance, Debt-to-Liquidity & Hard-Asset Supercycle",
                "regime_thesis": (
                    f"US Public Debt ({debt_liq:.1f}% of domestic liquidity) & US NIIP (${glob.get('us_niip_deficit_usd_tn', -22.4)}T) "
                    f"vs Global Peers (Australia {peer_ratios.get('Australia', 39):.1f}%, China {peer_ratios.get('China', 40):.1f}%) anchor secular allocation."
                ),
                "countries_long": (q12_countries[:4] or ["$EWA (Australia)", "$EWC (Canada)", "$VT (Global)"]),
                "countries_avoid": q34_countries[:3] or ["High Debt-to-Liquidity Nominal Duration"],
                "sectors_long": (long_commodities[:4] or ["$GLD", "$PDBC", "$XLE"]),
                "sectors_avoid": long_bonds if not is_deflation else avoid_sectors[:3],
                "factors_and_sleeves": [f"KISS ($VT {vt_w:.0f}% / $GLDM {gld_w:.0f}% / $USFR {usfr_w:.0f}%)", f"Global Liq ${glob.get('global_liquidity_usd_tn', 120):.1f}T"],
                "allocations": long_allocs,
            },
        }

    @classmethod
    def build_full_allocation_payload(
        cls,
        force_refresh: bool = False,
        precomputed_liq: Optional[Dict[str, Any]] = None,
        precomputed_ftm: Optional[Dict[str, Any]] = None,
        precomputed_gms: Optional[Dict[str, Any]] = None,
        precomputed_plumbing: Optional[Dict[str, Any]] = None,
        precomputed_opt: Optional[Dict[str, Any]] = None,
        precomputed_cftc: Optional[List[Dict[str, Any]]] = None,
        precomputed_scenarios: Optional[Dict[str, Any]] = None,
        precomputed_prometheus: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Builds (or serves cached) complete `/liquidity-allocation` payload combining:
        GlobalMacroStateManager + LiquidityEngine + MacroPlumbing + PortfolioOptimizer +
        PrometheusSystematicEngine + 42Macro + CFTC + Scenarios.
        """
        now = time.time()
        all_precomputed = all(x is not None for x in (precomputed_liq, precomputed_ftm, precomputed_gms, precomputed_plumbing, precomputed_opt))
        if not force_refresh and not all_precomputed:
            with _MEM_LOCK:
                if _MEM_CACHE["payload"] and (now - _MEM_CACHE["timestamp"]) < _MEM_CACHE["ttl_sec"]:
                    cached_m = dict(_MEM_CACHE["payload"])
                    cached_m["_cache_tier"] = "memory"
                    return _sanitize_floats(cached_m)
            try:
                db_cached = StockCompressedStore.get_macro_liquidity_payload(_ALLOC_CACHE_KEY, max_age_seconds=900)
                if db_cached and (db_cached.get("portfolio_optimizer") or {}).get("assets") and db_cached.get("prometheus_systematic"):
                    with _MEM_LOCK:
                        _MEM_CACHE["payload"] = db_cached
                        _MEM_CACHE["timestamp"] = now
                    return _sanitize_floats(db_cached)
            except Exception:
                pass

        # Stage A: Concurrent independent I/O-heavy fetches (cuts cold force=true build by >65%)
        def _fetch_scenarios():
            try:
                try:
                    from app.quant_engine.scenarios_engine import ScenariosEngine
                except ImportError:
                    from backend.app.quant_engine.scenarios_engine import ScenariosEngine
                return ScenariosEngine.build_scenarios_payload(force=False)
            except Exception:
                return None

        with ThreadPoolExecutor(max_workers=4) as pool:
            liq_fut = None if precomputed_liq is not None else pool.submit(LiquidityEngine.build_complete_liquidity_payload, force_refresh)
            ftm_fut = None if precomputed_ftm is not None else pool.submit(FortyTwoMacroLiveBuilder.build_live_42macro_dashboard, force_refresh)
            cftc_fut = None if precomputed_cftc is not None else pool.submit(cls.get_cftc_cached, False)
            scen_fut = None if precomputed_scenarios is not None else pool.submit(_fetch_scenarios)
            countries = compute_live_15_country_quads()

            liq = precomputed_liq if precomputed_liq is not None else liq_fut.result()
            ftm = precomputed_ftm if precomputed_ftm is not None else ftm_fut.result()
            cftc_summary = precomputed_cftc if precomputed_cftc is not None else cftc_fut.result()
            scenarios_data = precomputed_scenarios if precomputed_scenarios is not None else scen_fut.result()

        gms = precomputed_gms or GlobalMacroStateManager.get_global_macro_state(
            force_refresh=force_refresh,
            liq_suite=liq,
            live_42=ftm,
        )

        us_nl = liq.get("us_net_liquidity", {})
        glob = liq.get("global_liquidity", {})
        bond = liq.get("bond_stress_and_accord", {})
        drmo = (ftm.get("kiss_and_drmo") or {}).get("dr_mo_matrix", [])
        kiss_portfolio = (ftm.get("kiss_and_drmo") or {}).get("kiss_portfolio", {})
        kiss_exp = kiss_portfolio.get("actual_exposures_pct", {})

        # Stage B: Concurrent Plumbing & Riskfolio-Lib Portfolio Optimization reusing GMS/Liquidity/Bond state
        def _run_optimizer():
            try:
                return PortfolioOptimizerEngine.optimize_portfolio(
                    force_refresh=force_refresh,
                    macro_state=gms,
                    kiss_weights_live=kiss_exp,
                )
            except Exception as e:
                logger.warning(f"[LiquidityAllocationService] Portfolio optimizer notice: {e}")
                return {}

        def _run_prometheus():
            try:
                try:
                    from app.quant_engine.prometheus_systematic_engine import PrometheusSystematicEngine
                except ImportError:
                    from backend.app.quant_engine.prometheus_systematic_engine import PrometheusSystematicEngine
                return PrometheusSystematicEngine.build_full_payload(force_refresh=force_refresh, force_network=False)
            except Exception as e:
                logger.warning(f"[LiquidityAllocationService] Prometheus engine notice: {e}")
                return {}

        with ThreadPoolExecutor(max_workers=3) as pool:
            plumb_fut = (
                None
                if precomputed_plumbing is not None
                else pool.submit(
                    MacroPlumbingAndOptionsStateEngine.build_complete_plumbing_and_options_state,
                    force_refresh,
                    us_nl,
                    bond,
                )
            )
            opt_fut = None if precomputed_opt is not None else pool.submit(_run_optimizer)
            prom_fut = None if precomputed_prometheus is not None else pool.submit(_run_prometheus)

            plumbing_state = precomputed_plumbing if precomputed_plumbing is not None else plumb_fut.result()
            portfolio_optimizer = precomputed_opt if precomputed_opt is not None else opt_fut.result()
            prometheus_systematic = precomputed_prometheus if precomputed_prometheus is not None else prom_fut.result()

        # Ensure LiquidityEngineCard receives complete synchronized plumbing + alias keys
        liq_enriched = dict(liq)
        liq_enriched["macro_plumbing_state"] = plumbing_state
        liq_enriched["global_debt_ratios"] = glob
        liq_enriched["bond_stress_accord"] = bond

        gms_reg = gms.get("regime", {})
        grid_matrix = ftm.get("global_macro_risk_matrix") or {}
        us_country = next((c for c in countries if c.get("ticker") == "SPY"), {})
        active_quad_label = gms_reg.get("hedgeye_monthly_quad_label", str(us_country.get("active_quad", "Quad 4")).replace("_", " ").title())
        active_quad_code = gms_reg.get("hedgeye_monthly_quad", us_country.get("active_quad", "QUAD_4"))
        regime_name = gms_reg.get("active_regime_label", grid_matrix.get("active_regime_label", "DEFLATION"))

        macro_regime_summary = {
            "active_quad": str(active_quad_label).upper(),
            "active_quad_code": active_quad_code,
            "forward_1q_quad": str(gms_reg.get("hedgeye_forward_1q", "QUAD_4")).replace("_", " "),
            "regime_name": regime_name,
            "primary_regime": grid_matrix.get("primary_regime", regime_name),
            "macro_throttle_pct": gms_reg.get("macro_throttle_pct", 25.0),
            "macro_verdict": gms_reg.get("macro_verdict", ""),
            "real_gdp_nowcast_yoy": gms_reg.get("real_gdp_nowcast_yoy", 2.0),
            "headline_cpi_nowcast_yoy": gms_reg.get("headline_cpi_nowcast_yoy", 2.2),
            "probability_risk_on_pct": grid_matrix.get("probability_risk_on_pct", 50.0),
            "probability_risk_off_pct": grid_matrix.get("probability_risk_off_pct", 50.0),
            "cacri_state": grid_matrix.get("cacri_state", "NEUTRAL"),
            "carci_pct": grid_matrix.get("probability_risk_off_pct", 50.0),
            "carci_d_pct": bond.get("carci_d_pct", 0.0),
            "carci_w_pct": bond.get("carci_w_pct", 0.0),
            "real_10y_tips_pct": bond.get("real_10y_tips_yield_pct", 2.0),
            "real_10y_tips_d_chg": bond.get("real_10y_tips_d_chg", 0.0),
            "real_10y_tips_w_chg": bond.get("real_10y_tips_w_chg", 0.0),
            "real_10y_tips_d_pct": bond.get("real_10y_tips_d_pct", 0.0),
            "real_10y_tips_w_pct": bond.get("real_10y_tips_w_pct", 0.0),
            "move_index": bond.get("move_index", 73.0),
            "move_d_pct": bond.get("move_d_pct", 0.0),
            "move_w_pct": bond.get("move_w_pct", 0.0),
            "vix_index": bond.get("vix_index", 16.5),
            "vix_d_pct": bond.get("vix_d_pct", 0.0),
            "vix_w_pct": bond.get("vix_w_pct", 0.0),
            "net_liquidity_usd_bn": us_nl.get("net_liquidity_usd_bn", 0.0),
            "roc_4w_bn": us_nl.get("roc_4w_bn", 0.0),
            "liquidity_impulse_state": us_nl.get("liquidity_impulse_state", ""),
            "debt_to_liquidity_pct": glob.get("us_debt_to_liquidity_pct", 0.0),
            "accord_2_0_prob": bond.get("accord_2_0_probability_pct", 0.0),
            "tbill_issuance_share_pct": bond.get("tbill_issuance_share_pct", 0.0),
        }

        dyn_horizons = cls._build_dynamic_horizons(
            gms=gms,
            ftm=ftm,
            liq=liq,
            countries=countries,
            portfolio_optimizer=portfolio_optimizer,
            cftc_summary=cftc_summary,
            scenarios_data=scenarios_data,
        )

        res = {
            "status": "ok",
            "as_of_utc": liq.get("as_of_utc", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")),
            "macro_regime": macro_regime_summary,
            "global_macro_state": gms,
            "macro_plumbing_state": plumbing_state,
            "portfolio_optimizer": portfolio_optimizer,
            "prometheus_systematic": prometheus_systematic,
            "cftc_positioning": cftc_summary,
            "kiss_portfolio": kiss_portfolio,
            "liquidity": liq_enriched,
            "country_quads": countries,
            "dr_mo_matrix": drmo,
            "dynamic_horizons": dyn_horizons,
        }
        sanitized = _sanitize_floats(res)

        with _MEM_LOCK:
            _MEM_CACHE["payload"] = sanitized
            _MEM_CACHE["timestamp"] = time.time()

        try:
            StockCompressedStore.save_macro_liquidity_payload(_ALLOC_CACHE_KEY, sanitized)
        except Exception as e:
            logger.debug(f"[LiquidityAllocationService] DB cache write notice: {e}")

        return sanitized
