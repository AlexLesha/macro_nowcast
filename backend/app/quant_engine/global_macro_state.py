"""
backend/app/quant_engine/global_macro_state.py
=============================================
Central Global Macro State Coordinator & Shared Variables Store.

Institutional Architecture:
- Single Source of Truth: Centralizes macro conditions used across all 10 pages/modules:
  1. Active Macro Regime (Hedgeye Monthly Quad, Forward 1Q Quad, 42 Macro GRID, Throttle %).
  2. US Net Liquidity (WALCL, WTREGEN, RRPONTSYD, Bank Reserves, 4-week ROC).
  3. Market Volatility & Plumbing (VIX, VIX3M, MOVE Index, Term Structure, Real 10Y Yield, Accord 2.0 Watch).
  4. Options Microstructure & Dealer Gamma (SPY Spot, Gamma Flip, Call Wall, Put Wall, OpEx Calendar Phase).
- Multi-Tier Caching:
  - In-memory hot cache (<0.1ms retrieval, 15-minute TTL).
  - Database persistence via StockCompressedStore (table `macro_liquidity_cache`, key `global_macro_state_master`, <10ms retrieval).
- Global Atomic Updates:
  - When the 'Refresh Data' pipeline or scheduled cron runs, it atomically updates this central state in the DB.
  - All consumer pages (/trade-ideas, /liquidity-allocation, /options-lab, /scenarios, /commodities, /42-macro, /)
    read from this state without redundant network calls or duplicate calculations.
"""

import time
import logging
from datetime import datetime, timezone
from typing import Dict, Any, Optional

try:
    from app.db.stock_compressed_store import StockCompressedStore
    from app.quant_engine.macro_nowcast import (
        compute_growth_nowcast,
        compute_inflation_nowcast,
        compute_quads_and_base_effects,
    )
    from app.quant_engine.liquidity_engine import (
        LiquidityEngine,
        compute_us_net_liquidity,
        compute_global_liquidity_and_debt_ratios,
    )
    from app.quant_engine.macro_plumbing_state import (
        calculate_opex_calendar,
        MacroPlumbingAndOptionsStateEngine,
    )
    from app.db import SessionLocal
    from app.models.db_models import RegimeSnapshot
except ImportError:
    from backend.app.db.stock_compressed_store import StockCompressedStore
    from backend.app.quant_engine.macro_nowcast import (
        compute_growth_nowcast,
        compute_inflation_nowcast,
        compute_quads_and_base_effects,
    )
    from backend.app.quant_engine.liquidity_engine import (
        LiquidityEngine,
        compute_us_net_liquidity,
        compute_global_liquidity_and_debt_ratios,
    )
    from backend.app.quant_engine.macro_plumbing_state import (
        calculate_opex_calendar,
        MacroPlumbingAndOptionsStateEngine,
    )
    from backend.app.db import SessionLocal
    from backend.app.models.db_models import RegimeSnapshot

logger = logging.getLogger("macropulse.global_macro_state")

_GLOBAL_STATE_CACHE_KEY = "global_macro_state_master"
_IN_MEMORY_STATE_CACHE: Dict[str, Any] = {
    "payload": None,
    "timestamp": 0.0,
    "ttl_sec": 900.0,  # 15 minutes hot cache
}


class GlobalMacroStateManager:
    """Canonical manager for global macro regime, net liquidity, and options market state."""

    @classmethod
    def get_global_macro_state(
        cls,
        force_refresh: bool = False,
        liq_suite: Optional[Dict[str, Any]] = None,
        live_42: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Retrieves the unified global macro state.
        Tier 1: Hot In-Memory Cache (<0.1ms)
        Tier 2: Compressed Database Cache (<10ms)
        Tier 3: Live Ingestion & Model Evaluation (only on cache miss or force_refresh=True)
        """
        now = time.time()

        # 1. Hot In-Memory Cache Check
        if not force_refresh and _IN_MEMORY_STATE_CACHE["payload"]:
            age = now - _IN_MEMORY_STATE_CACHE["timestamp"]
            if age < _IN_MEMORY_STATE_CACHE["ttl_sec"]:
                cached = dict(_IN_MEMORY_STATE_CACHE["payload"])
                cached["_cache_tier"] = "memory"
                cached["_cache_age_sec"] = round(age, 1)
                return cached

        # 2. Database Cache Check (Valid for up to 24 hours if not explicitly forced)
        if not force_refresh:
            try:
                db_payload = StockCompressedStore.get_macro_liquidity_payload(
                    _GLOBAL_STATE_CACHE_KEY, max_age_seconds=86400
                )
                if (
                    db_payload
                    and "regime" in db_payload
                    and "liquidity" in db_payload
                    and "funding_plumbing" in db_payload
                    and "early_risk_off_circuit_breaker" in db_payload
                    and "capital_flows_state" in db_payload
                    and "leading_indicators" in db_payload
                ):
                    if (
                        "vp_climax_breadth" not in db_payload
                        or "buyback_shareholder_yield_macro" not in db_payload
                        or "commodity_carry_feed" not in db_payload
                    ):
                        db_payload = dict(db_payload)
                        db_payload.update(_harvest_archive_feeds_safe())
                    _IN_MEMORY_STATE_CACHE["payload"] = db_payload
                    _IN_MEMORY_STATE_CACHE["timestamp"] = now
                    res = dict(db_payload)
                    res["_cache_tier"] = "database"
                    return res
            except Exception as e:
                logger.debug(f"[GlobalMacroStateManager] DB cache read notice: {e}")

        # 3. Live Synthesis across Core Models
        logger.info("[GlobalMacroStateManager] Recomputing central global macro state...")
        payload = cls._recompute_live_state(
            liq_suite=liq_suite,
            live_42=live_42,
            force_refresh=force_refresh,
        )

        # Update in-memory cache
        _IN_MEMORY_STATE_CACHE["payload"] = payload
        _IN_MEMORY_STATE_CACHE["timestamp"] = now

        # Persist to Database (<15ms)
        try:
            StockCompressedStore.save_macro_liquidity_payload(_GLOBAL_STATE_CACHE_KEY, payload)
            logger.info("[GlobalMacroStateManager] Successfully saved global macro state to database cache.")
        except Exception as e:
            logger.warning(f"[GlobalMacroStateManager] DB cache write error: {e}")

        return payload

    @classmethod
    def _recompute_live_state(
        cls,
        liq_suite: Optional[Dict[str, Any]] = None,
        live_42: Optional[Dict[str, Any]] = None,
        force_refresh: bool = False,
    ) -> Dict[str, Any]:
        """Synthesizes live indicators into a single unified global state dictionary."""
        try:
            # 1. Growth & Inflation Nowcast
            growth = compute_growth_nowcast()
            inflation = compute_inflation_nowcast()
            real_gdp_yoy = growth.get("real_gdp_yoy", 2.1)
            headline_cpi_yoy = inflation.get("headline_cpi_nowcast_yoy", 2.6)

            quads = compute_quads_and_base_effects(
                growth_series=real_gdp_yoy,
                inflation_series=headline_cpi_yoy
            )
            current_quad = quads.get("current_quad", "Quad 3")
            fwd_quad = quads.get("forward_1q_quad") or quads.get("next_quarter_quad") or current_quad
            quad_probs = quads.get("quad_probabilities", {"Q1": 0.10, "Q2": 0.20, "Q3": 0.50, "Q4": 0.20})

            # 2. Unified US Net Liquidity, Global Liquidity & Bond Stress Suite (single evaluation)
            if liq_suite is None:
                liq_suite = LiquidityEngine.build_complete_liquidity_payload(force_refresh=force_refresh)
            us_liq = liq_suite.get("us_net_liquidity", {})
            glob_liq = liq_suite.get("global_liquidity", {})
            bond_stress = liq_suite.get("bond_stress_and_accord", {})
            funding_plumbing = (liq_suite or {}).get("funding_plumbing") or LiquidityEngine.compute_funding_plumbing_and_credit_impulse()
            circuit_breaker = (liq_suite or {}).get("early_risk_off_circuit_breaker") or (funding_plumbing or {}).get("early_risk_off_circuit_breaker") or {
                "status": "DATA_UNAVAILABLE",
                "trigger_reasons": [],
            }
            cb_red = circuit_breaker.get("status") == "RED"

            raw_nl = us_liq.get("net_liquidity_usd_bn")
            net_liq_val = float(raw_nl) if raw_nl is not None else None
            monthly_roc = float(us_liq.get("roc_4w_bn") or 0.0)
            roc_13w_bn = float(us_liq.get("roc_13w_bn") or 0.0)
            roc_4w_pct = float((us_liq.get("rates_of_change") or {}).get("roc_4w_pct") or 0.0)
            hist_26w = us_liq.get("history_26w") or []
            if len(hist_26w) >= 2:
                base_nl = net_liq_val if net_liq_val is not None else 0.0
                weekly_roc = round(
                    float(hist_26w[-1].get("net_liquidity_bn", base_nl) or base_nl)
                    - float(hist_26w[-2].get("net_liquidity_bn", base_nl) or base_nl),
                    1,
                )
            else:
                weekly_roc = round(monthly_roc / 4.0, 1)

            tga_val = float(us_liq.get("tga_wtregen_bn") or 0.0)
            on_rrp_val = float(us_liq.get("on_rrp_bn") or 0.0)
            reserves_val = float(us_liq.get("bank_reserves_bn") or 0.0)
            fed_assets_val = float(us_liq.get("fed_assets_walcl_bn") or 0.0)
            debt_to_liq = float(glob_liq.get("us_debt_to_liquidity_pct", 114.0))
            liquidity_regime = str(us_liq.get("liquidity_regime", "LIQUIDITY_NEUTRAL"))
            liquidity_impulse_state = str(us_liq.get("liquidity_impulse_state", ""))

            # 3. 42 Macro GRID & Risk Matrix
            grid_regime = "DEFLATION" if "3" in current_quad or "4" in current_quad else ("REFLATION" if "2" in current_quad else "GOLDILOCKS")
            move_val = float(bond_stress.get("move_index", 96.0))
            try:
                if live_42 is None:
                    from app.quant_engine.forty_two_macro_engine import FortyTwoMacroLiveBuilder
                    live_42 = FortyTwoMacroLiveBuilder.build_live_42macro_dashboard(
                        force=force_refresh,
                        circuit_breaker_red=cb_red,
                    )
                elif cb_red and not (
                    (live_42 or {}).get("early_risk_off_override")
                    or (((live_42 or {}).get("kiss_and_drmo") or {}).get("kiss_lite_portfolio") or {}).get("early_risk_off_override")
                ):
                    from app.quant_engine.forty_two_macro_engine import FortyTwoMacroLiveBuilder
                    live_42 = FortyTwoMacroLiveBuilder.build_live_42macro_dashboard(
                        force=True,
                        circuit_breaker_red=True,
                    )
                grid_matrix = (live_42 or {}).get("global_macro_risk_matrix", {})
                grid_regime = grid_matrix.get("primary_regime") or grid_regime
                grid_regime_label = grid_matrix.get("active_regime_label", grid_regime)
                kiss_lite_raw = ((live_42 or {}).get("kiss_and_drmo") or {}).get("kiss_lite_portfolio") or {}
                kiss_lite_summary = (
                    {
                        "mode": kiss_lite_raw.get("mode", "KISS_LITE"),
                        "crypto_free": True,
                        "is_risk_on": kiss_lite_raw.get("is_risk_on"),
                        "actual_exposures_pct": kiss_lite_raw.get("actual_exposures_pct"),
                        "portfolio_beta_adjusted_spx_delta_pct": kiss_lite_raw.get("portfolio_beta_adjusted_spx_delta_pct"),
                        "beta_status": kiss_lite_raw.get("beta_status"),
                        "risk_off_trigger_source": kiss_lite_raw.get("risk_off_trigger_source"),
                        "early_risk_off_override": kiss_lite_raw.get("early_risk_off_override"),
                        "early_override_reason": kiss_lite_raw.get("early_override_reason"),
                        "roro_days_in_state": kiss_lite_raw.get("roro_days_in_state"),
                        "roro_3wk_confirmed": kiss_lite_raw.get("roro_3wk_confirmed"),
                    }
                    if kiss_lite_raw
                    else {}
                )
                if (live_42 or {}).get("move_index") is not None:
                    move_val = float(live_42["move_index"])
            except Exception as e:
                kiss_lite_summary = {}
                logger.debug(f"[GlobalMacroStateManager] 42 Macro live check notice: {e}")

            # Macro Throttle calculation
            if grid_regime in ("GOLDILOCKS", "REFLATION") or "2" in current_quad:
                throttle_pct = 100.0
                macro_verdict = "AGGRESSIVE RISK ACCELERATION (100% Sizing)"
            elif grid_regime == "INFLATION" or "1" in current_quad:
                throttle_pct = 50.0
                macro_verdict = "CYCLICAL CAPITAL CONSERVATION (50% Sizing)"
            else:
                throttle_pct = 25.0
                macro_verdict = "DEFENSIVE CAPITAL PRESERVATION (25% Sizing)"

            # 4. Volatility & Plumbing State (accurate keys mapped from live engines)
            vol_proxies = MacroPlumbingAndOptionsStateEngine.get_market_volatility_proxies(bond_stress=bond_stress)
            vix_val = float(vol_proxies.get("vix", bond_stress.get("vix_index", 16.5)))
            vix_3m_val = float(vol_proxies.get("vix3m", 18.0))
            term_structure = str(vol_proxies.get("term_structure_state", "CONTANGO"))
            move_val = float(vol_proxies.get("move", bond_stress.get("move_index", move_val)))
            real_10y = float(bond_stress.get("real_10y_tips_yield_pct", 2.0))
            nom_10y = float(bond_stress.get("nominal_10y_yield_pct", 4.5))
            real_rate_share = float(bond_stress.get("real_rate_share_of_yield_change_pct", 75.0))
            accord_prob = float(bond_stress.get("accord_2_0_probability_pct", 35.0))
            tbill_share = float(bond_stress.get("tbill_issuance_share_pct", 22.0))
            effr_pct = float(bond_stress.get("effr_pct", 3.9))

            accord_2_watch = (real_rate_share > 70.0 and move_val > 105.0) or (accord_prob >= 55.0) or (net_liq_val is not None and net_liq_val < 5700.0)

            # 5. Options Microstructure & OpEx Calendar
            # Prefer live OptionsDualClockCache (SPY) first; fall back to legacy options_lab_v7_SPY
            opex_cal = calculate_opex_calendar()
            spy_spot = float(vol_proxies.get("spy_price", 590.0))
            gamma_flip: Optional[float] = None
            call_wall: Optional[float] = None
            put_wall: Optional[float] = None
            net_gex_m: Optional[float] = None
            days_to_opex_dc: Optional[int] = None
            dealer_regime = "DATA_UNAVAILABLE"
            try:
                import json as _json
                try:
                    from app.models.db_models import OptionsDualClockCache
                except ImportError:
                    from backend.app.models.db_models import OptionsDualClockCache
                with SessionLocal() as _db:
                    odc = _db.query(OptionsDualClockCache).filter_by(ticker="SPY").first()
                    if odc and odc.clock1_json:
                        c1 = _json.loads(odc.clock1_json)
                        if odc.spot_price is not None:
                            spy_spot = round(float(odc.spot_price), 2)
                        if c1.get("gamma_flip") is not None:
                            gamma_flip = round(float(c1["gamma_flip"]), 2)
                        if c1.get("call_wall") is not None:
                            call_wall = round(float(c1["call_wall"]), 2)
                        if c1.get("put_wall") is not None:
                            put_wall = round(float(c1["put_wall"]), 2)
                        if c1.get("net_gex_m") is not None:
                            net_gex_m = round(float(c1["net_gex_m"]), 2)
                        if c1.get("days_to_opex") is not None:
                            days_to_opex_dc = int(c1["days_to_opex"])
                        if gamma_flip is not None:
                            dealer_regime = "POSITIVE_GAMMA_STABILIZING" if spy_spot >= gamma_flip else "NEGATIVE_GAMMA_ACCELERATING"
            except Exception:
                pass
            if gamma_flip is None:
                try:
                    opt_v7 = StockCompressedStore.get_macro_liquidity_payload("options_lab_v7_SPY", max_age_seconds=7 * 86400)
                    if opt_v7 and isinstance(opt_v7.get("module_1_gex_and_collar"), dict):
                        m1 = opt_v7["module_1_gex_and_collar"]
                        if m1.get("gamma_flip") is not None:
                            gamma_flip = round(float(m1["gamma_flip"]), 2)
                        if m1.get("call_wall") is not None:
                            call_wall = round(float(m1["call_wall"]), 2)
                        if m1.get("put_wall") is not None:
                            put_wall = round(float(m1["put_wall"]), 2)
                        if gamma_flip is not None:
                            dealer_regime = "POSITIVE_GAMMA_STABILIZING" if spy_spot >= gamma_flip else "NEGATIVE_GAMMA_ACCELERATING"
                except Exception:
                    pass

            # 6. Hydrate Leading Alpha & Capital Flows State, then apply Proactive Stress Override
            leading_summary = _leading_indicators_summary_safe()
            cf_state = _capital_flows_state_safe()
            cb_status_u = str((circuit_breaker or {}).get("status") or "UNKNOWN").upper()
            conv_status_u = str((cf_state or {}).get("convergence_status") or "").upper()
            cassi_val = leading_summary.get("cassi_stress_sync")
            dcfi_val = leading_summary.get("dealer_convexity_fragility")
            cvd_z = leading_summary.get("credit_vol_disloc_z")

            proactive_stress_reasons: list = []
            proactive_stress_override = "NONE"
            if cb_status_u == "RED":
                proactive_stress_override = "RED_CIRCUIT_BREAKER"
                proactive_stress_reasons.append("Funding Plumbing Circuit Breaker RED")
                if throttle_pct > 25.0:
                    throttle_pct = 25.0
                macro_verdict = "CRISIS OVERRIDE: Circuit Breaker RED (≤25% Sizing)"
            else:
                if cb_status_u == "AMBER":
                    proactive_stress_reasons.append("Circuit Breaker AMBER")
                if conv_status_u == "DANGEROUS_DIVERGENCE":
                    proactive_stress_reasons.append("Capital Flows DANGEROUS_DIVERGENCE")
                if cassi_val is not None and float(cassi_val) >= 70.0:
                    proactive_stress_reasons.append(f"CASSI Systemic Contagion ({float(cassi_val):.1f}/100)")
                if dcfi_val is not None and cvd_z is not None and float(dcfi_val) >= 75.0 and float(cvd_z) >= 1.25:
                    proactive_stress_reasons.append(
                        f"DCFI Air-Pocket ({float(dcfi_val):.1f}) + Credit-Vol Dislocation ({float(cvd_z):+.2f}s)"
                    )
                if proactive_stress_reasons:
                    proactive_stress_override = "AMBER_PROACTIVE_STRESS"
                    if throttle_pct > 50.0:
                        throttle_pct = 50.0
                    macro_verdict = f"PROACTIVE STRESS CAP (≤50% Sizing): {'; '.join(proactive_stress_reasons)}"

            payload = {
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "proactive_stress_override": proactive_stress_override,
                "proactive_stress_reasons": proactive_stress_reasons,
                "regime": {
                    "hedgeye_monthly_quad": f"QUAD_{current_quad.replace('Quad ', '')}",
                    "hedgeye_monthly_quad_label": current_quad,
                    "hedgeye_forward_1q": f"QUAD_{fwd_quad.replace('Quad ', '')}",
                    "forty_two_macro_grid": grid_regime,
                    "active_regime_label": locals().get("grid_regime_label", grid_regime),
                    "quad_probabilities": quad_probs,
                    "real_gdp_nowcast_yoy": round(real_gdp_yoy, 2),
                    "headline_cpi_nowcast_yoy": round(headline_cpi_yoy, 2),
                    "macro_throttle_pct": throttle_pct,
                    "macro_verdict": macro_verdict,
                    "proactive_stress_override": proactive_stress_override,
                    "proactive_stress_reasons": proactive_stress_reasons,
                },
                "liquidity": {
                    "net_liquidity_usd_bn": round(net_liq_val, 1) if net_liq_val is not None else None,
                    "weekly_roc_bn": round(weekly_roc, 1),
                    "monthly_roc_bn": round(monthly_roc, 1),
                    "roc_13w_bn": round(roc_13w_bn, 1),
                    "roc_4w_pct": round(roc_4w_pct, 2),
                    "liquidity_regime": liquidity_regime,
                    "liquidity_impulse_state": liquidity_impulse_state,
                    "tga_balance_bn": round(tga_val, 1),
                    "on_rrp_balance_bn": round(on_rrp_val, 1),
                    "bank_reserves_bn": round(reserves_val, 1),
                    "fed_total_assets_bn": round(fed_assets_val, 1),
                    "global_liquidity_usd_tn": glob_liq.get("global_liquidity_usd_tn", 106.4),
                    "debt_to_liquidity_pct": round(debt_to_liq, 1),
                    "global_liquidity_tap": liq_suite.get("global_liquidity_tap") or us_liq.get("global_liquidity_tap"),
                },
                "volatility_and_plumbing": {
                    "vix": round(vix_val, 2),
                    "vix_3m": round(vix_3m_val, 2),
                    "move_index": round(move_val, 1),
                    "term_structure_state": term_structure,
                    "real_10y_yield_pct": round(real_10y, 2),
                    "nominal_10y_yield_pct": round(nom_10y, 2),
                    "real_rate_share_of_yield_change_pct": round(real_rate_share, 1),
                    "accord_2_0_probability_pct": round(accord_prob, 1),
                    "tbill_issuance_share_pct": round(tbill_share, 1),
                    "effr_pct": round(effr_pct, 2),
                    "accord_2_watch": accord_2_watch,
                },
                "options_and_dealer_positioning": {
                    "spy_spot": round(spy_spot, 2),
                    "spy_gamma_flip": gamma_flip,
                    "spy_call_wall": call_wall,
                    "spy_put_wall": put_wall,
                    "net_gex_m": net_gex_m,
                    "dealer_gamma_regime": dealer_regime,
                    "opex_phase": opex_cal.get("phase", "PRE_OPEX_STRUCTURAL_PIN"),
                    "opex_phase_label": opex_cal.get("phase_label", "Pre-OpEx Structural Pin"),
                    "valve_status": opex_cal.get("valve_status", "VALVES_CLOSED"),
                    "days_until_opex": days_to_opex_dc if days_to_opex_dc is not None else opex_cal.get("days_until_next_opex", 5),
                    "days_since_last_opex": opex_cal.get("days_since_last_opex", 15),
                    "is_window_of_weakness": opex_cal.get("is_window_of_weakness", False),
                    "is_structural_pin": opex_cal.get("is_structural_pin", True),
                },
                "variant_perception": _vp_summary_safe(),
                "labor_and_pmi": _labor_pmi_summary_safe(),
                "cross_asset_alpha": _cross_asset_alpha_summary_safe(),
                "prometheus_signals": _prometheus_signals_summary_safe(),
                "leading_indicators": leading_summary,
                "capital_flows_state": cf_state,
                **_harvest_archive_feeds_safe(),
                "kiss_lite_summary": kiss_lite_summary,
                "funding_plumbing": funding_plumbing,
                "early_risk_off_circuit_breaker": circuit_breaker,
                "cftc_extremes_count": _cftc_extremes_count_safe(),
                "_cache_tier": "live_computed",
                "_cache_age_sec": 0.0,
            }

            return payload

        except Exception as e:
            logger.error(f"[GlobalMacroStateManager] Error computing live state: {e}", exc_info=True)
            # Zero fabricated mock values on failure — surface explicit DATA_UNAVAILABLE
            return {
                "status": "DATA_UNAVAILABLE",
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "error": str(e),
                "regime": {
                    "hedgeye_monthly_quad": "DATA_UNAVAILABLE",
                    "hedgeye_monthly_quad_label": "DATA_UNAVAILABLE",
                    "hedgeye_forward_1q": "DATA_UNAVAILABLE",
                    "forty_two_macro_grid": "DATA_UNAVAILABLE",
                    "active_regime_label": "DATA_UNAVAILABLE",
                    "quad_probabilities": {},
                    "real_gdp_nowcast_yoy": None,
                    "headline_cpi_nowcast_yoy": None,
                    "macro_throttle_pct": None,
                    "macro_verdict": "DATA_UNAVAILABLE: Upstream macro state computation failed.",
                },
                "liquidity": {},
                "volatility_and_plumbing": {},
                "options_and_dealer_positioning": {"opex_phase": "DATA_UNAVAILABLE"},
                "prometheus_signals": _prometheus_signals_summary_safe(),
                "leading_indicators": _leading_indicators_summary_safe(),
                "capital_flows_state": _capital_flows_state_safe(),
                "early_risk_off_circuit_breaker": {"status": "DATA_UNAVAILABLE", "triggers_fired": []},
                "_cache_tier": "data_unavailable",
                "_cache_age_sec": 0.0,
            }

    @classmethod
    def set_atomic_state(cls, payload: Dict[str, Any]) -> None:
        """Called by the Refresh Pipeline to atomically publish updated state across memory and DB."""
        now = time.time()
        _IN_MEMORY_STATE_CACHE["payload"] = payload
        _IN_MEMORY_STATE_CACHE["timestamp"] = now
        try:
            StockCompressedStore.save_macro_liquidity_payload(_GLOBAL_STATE_CACHE_KEY, payload)
            logger.info("[GlobalMacroStateManager] Published fresh atomic macro state to DB.")
        except Exception as e:
            logger.warning(f"[GlobalMacroStateManager] Error writing atomic state: {e}")


def _vp_summary_safe() -> Dict[str, Any]:
    """Reads latest persisted Variant Perception snapshot from DB (<5ms, zero network calls)."""
    try:
        try:
            from app.quant_engine.vp_engine import VPEngine
        except ImportError:
            from backend.app.quant_engine.vp_engine import VPEngine
        return VPEngine.get_vp_summary_for_global_state()
    except Exception:
        return {}


def _labor_pmi_summary_safe() -> Dict[str, Any]:
    """Reads latest persisted Labor Cycle Waterfall & 75/25 PMI snapshot from DB (<5ms)."""
    try:
        try:
            from app.quant_engine.labor_pmi_engine import LaborAndPMIEngine
        except ImportError:
            from backend.app.quant_engine.labor_pmi_engine import LaborAndPMIEngine
        return LaborAndPMIEngine.get_summary_for_global_state()
    except Exception:
        return {}


def _cross_asset_alpha_summary_safe() -> Dict[str, Any]:
    """Reads latest persisted Cross-Asset Leading Alpha & Hedging snapshot from DB (<5ms)."""
    try:
        try:
            from app.quant_engine.cross_asset_alpha_engine import CrossAssetAlphaEngine
        except ImportError:
            from backend.app.quant_engine.cross_asset_alpha_engine import CrossAssetAlphaEngine
        return CrossAssetAlphaEngine.get_summary_for_global_state()
    except Exception:
        return {}


def _cftc_extremes_count_safe() -> Optional[int]:
    try:
        from app.ingestion.cftc_sentiment_client import CftcSentimentClient
        cached = CftcSentimentClient.get_cached_156w_summary()
        if isinstance(cached, dict) and "extremes_count" in cached:
            val = cached.get("extremes_count")
            return int(val) if val is not None else None
    except Exception:
        pass
    return None


def _prometheus_signals_summary_safe() -> Dict[str, Any]:
    """Reads latest persisted Prometheus Systematic Engine signals from RAM/DB (<5ms, zero network calls)."""
    try:
        try:
            from app.quant_engine.prometheus_systematic_engine import PrometheusSystematicEngine
        except ImportError:
            from backend.app.quant_engine.prometheus_systematic_engine import PrometheusSystematicEngine
        return PrometheusSystematicEngine.get_summary_for_global_state()
    except Exception:
        return {}


def _leading_indicators_summary_safe() -> Dict[str, Any]:
    """Reads synthesized 6-indicator leading pulse strictly from DB/RAM (<5ms, zero network calls)."""
    try:
        try:
            from app.quant_engine.leading_alpha_synthesizer import LeadingAlphaSynthesizer
        except ImportError:
            from backend.app.quant_engine.leading_alpha_synthesizer import LeadingAlphaSynthesizer
        return LeadingAlphaSynthesizer.get_summary_for_global_state()
    except Exception:
        return {}


def _capital_flows_state_safe() -> Dict[str, Any]:
    """Reads compact Capital Flows & Transition Ledger summary strictly from DB (<5ms, zero network calls)."""
    try:
        try:
            from app.models.db_models import CapitalFlowSnapshot, RotationTransitionLedger
        except ImportError:
            from backend.app.models.db_models import CapitalFlowSnapshot, RotationTransitionLedger
        with SessionLocal() as db:
            snap = db.query(CapitalFlowSnapshot).order_by(CapitalFlowSnapshot.as_of_date.desc()).first()
            ledger = db.query(RotationTransitionLedger).order_by(RotationTransitionLedger.as_of_date.desc()).first()
            if snap is None and ledger is None:
                return {"status": "DATA_UNAVAILABLE"}
            return {
                "as_of_date": snap.as_of_date.isoformat() if snap else (ledger.as_of_date.isoformat() if ledger else None),
                "rotation_regime": snap.rotation_regime if snap else (ledger.active_regime if ledger else "DATA_UNAVAILABLE"),
                "convergence_status": ledger.convergence_status if ledger else "DATA_UNAVAILABLE",
                "growth_flow_z_5d": snap.growth_flow_z_5d if snap else None,
                "cyclical_flow_z_5d": snap.cyclical_flow_z_5d if snap else None,
                "safety_flow_z_5d": snap.safety_flow_z_5d if snap else None,
                "leveraged_eod_rebalance_bn": snap.leveraged_eod_rebalance_bn if snap else None,
                "tactical_next_regime": ledger.tactical_next_regime if ledger else "DATA_UNAVAILABLE",
                "structural_next_regime": ledger.structural_next_regime if ledger else "DATA_UNAVAILABLE",
            }
    except Exception:
        return {"status": "DATA_UNAVAILABLE"}


def _harvest_archive_feeds_safe() -> Dict[str, Any]:
    """Reads all 3 harvested Archive signals in a single fast DB session (<30ms, zero scrapes)."""
    try:
        try:
            from app.quant_engine.archive_signal_harvester import (
                extract_physical_commodity_carry_feed,
                extract_shareholder_yield_feed,
                extract_vp_climax_and_breadth_feed,
            )
        except ImportError:
            from backend.app.quant_engine.archive_signal_harvester import (
                extract_physical_commodity_carry_feed,
                extract_shareholder_yield_feed,
                extract_vp_climax_and_breadth_feed,
            )
        with SessionLocal() as db:
            return {
                "vp_climax_breadth": extract_vp_climax_and_breadth_feed(db),
                "buyback_shareholder_yield_macro": extract_shareholder_yield_feed(db, ticker=None),
                "commodity_carry_feed": extract_physical_commodity_carry_feed(db),
            }
    except Exception as exc:
        logger.debug(f"[GlobalMacroStateManager] Archive harvest notice: {exc}")
        return {
            "vp_climax_breadth": {"status": "DATA_UNAVAILABLE", "lppl_climax_alerts": []},
            "buyback_shareholder_yield_macro": {"status": "DATA_UNAVAILABLE"},
            "commodity_carry_feed": {"status": "DATA_UNAVAILABLE", "ranked_carry": []},
        }
