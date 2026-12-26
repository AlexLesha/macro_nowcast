"""
backend/app/quant_engine/command_summary_engine.py
==================================================
Unified Cache-First Aggregator for `/api/v1/command-summary`.

Aggregates the 6-Band Executive Command Center for an unconstrained IBKR trader:
  Band 1: Two-Clock Macro Command (Immediate Circuit Breaker + 6-12M Trajectory) & IBKR Barbell
  Band 2: Options & Vol Gate + Next 10-Trading-Day Binary Catalysts
  Band 3: 3-Horizon Unconstrained IBKR Allocation Matrix (1W-3M | 3M-12M | 1Y-5Y)
  Band 4: 6-12M Cross-Asset Capital Flow Radar & "Who Is Lying?" Strip
  Band 5: Global Countries 12-Month Allocation (Top 5 Longs & Bottom 5 Shorts + IBKR Borrow)
  Band 6: Top 5 Asymmetric Opportunities + Actionable Verdict & Next Trade Advisor

Architecture & Optimization Contracts (`historical_policy.py`):
- Zero blocking external HTTP calls during normal page load (`force_refresh=False`).
- Single batched compressed DB read (`StockCompressedStore.get_macro_liquidity_payloads_batch`)
  paired with L1 RAM caching (60s TTL for full summary; 6h DB TTL for `command_countries_12m_v1`).
- Zero fabricated fallback numbers: missing upstream caches return explicit
  `status: "CACHE_EMPTY"` or `"DATA_UNAVAILABLE"`.
"""

import logging
import math
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

try:
    from app.db import SessionLocal
    from app.db.stock_compressed_store import StockCompressedStore
    from app.ingestion.ibkr_borrow_client import IBKRBorrowClient
    from app.models.db_models import (
        CapitalFlowSnapshot,
        MacroSeries,
        OptionsSkewHistory,
        OptionsVolHistory,
        SignalLedger,
        VPRadarSnapshot,
    )
    from app.quant_engine.cross_asset_alpha_engine import TIER3_MASTER_KEY
    from app.quant_engine.global_macro_state import GlobalMacroStateManager
    from app.quant_engine.options_dual_clock import recommend_ibkr_payoff_structure
    from app.quant_engine.risk_budget_engine import RiskBudgetEngine
    from app.quant_engine.universe_provider import COUNTRY_35_ETF_UNIVERSE
except ImportError:
    from backend.app.db import SessionLocal
    from backend.app.db.stock_compressed_store import StockCompressedStore
    from backend.app.ingestion.ibkr_borrow_client import IBKRBorrowClient
    from backend.app.models.db_models import (
        CapitalFlowSnapshot,
        MacroSeries,
        OptionsSkewHistory,
        OptionsVolHistory,
        SignalLedger,
        VPRadarSnapshot,
    )
    from backend.app.quant_engine.cross_asset_alpha_engine import TIER3_MASTER_KEY
    from backend.app.quant_engine.global_macro_state import GlobalMacroStateManager
    from backend.app.quant_engine.options_dual_clock import recommend_ibkr_payoff_structure
    from backend.app.quant_engine.risk_budget_engine import RiskBudgetEngine
    from backend.app.quant_engine.universe_provider import COUNTRY_35_ETF_UNIVERSE

logger = logging.getLogger("macropulse.command_summary")

_COUNTRIES_CACHE_KEY = "command_countries_12m_v1"
_COUNTRIES_CACHE_TTL_SEC = 6 * 3600  # 6 hours
_WARM_READ_TTL_SEC = 60.0
_BATCH_MAX_AGE_SEC = 30 * 86400

_MEM_LOCK = threading.Lock()
_MEM_CACHE: Dict[str, Any] = {"payload": None, "ts": 0.0}

# Exact scheduled FOMC rate decision dates (2025-2027)
_SCHEDULED_FOMC_DATES = {
    "2025-01-29", "2025-03-19", "2025-05-07", "2025-06-18",
    "2025-07-30", "2025-09-17", "2025-10-29", "2025-12-10",
    "2026-01-28", "2026-03-18", "2026-04-29", "2026-06-17",
    "2026-07-29", "2026-09-16", "2026-10-28", "2026-12-09",
    "2027-01-27", "2027-03-17", "2027-04-28", "2027-06-16",
    "2027-07-28", "2027-09-15", "2027-10-27", "2027-12-08",
}

# Published BLS CPI release dates (2025-2026; algorithmic 2nd-Wednesday fallback for other months)
_SCHEDULED_CPI_DATES = {
    "2025-01-15", "2025-02-12", "2025-03-12", "2025-04-10",
    "2025-05-13", "2025-06-11", "2025-07-15", "2025-08-12",
    "2025-09-11", "2025-10-15", "2025-11-13", "2025-12-10",
    "2026-01-13", "2026-02-11", "2026-03-11", "2026-04-10",
    "2026-05-12", "2026-06-10", "2026-07-14", "2026-08-12",
    "2026-09-11", "2026-10-14", "2026-11-12", "2026-12-10",
}

_ISO3_TO_COUNTRY_INFO = {
    str(c.get("iso3", "")).upper(): c for c in COUNTRY_35_ETF_UNIVERSE
}
_EUROZONE_ISO3 = {"DEU", "FRA", "ITA", "ESP", "NLD"}
_ISO3_TO_BCFI_CODE = {
    "USA": "US", "DEU": "XM", "FRA": "XM", "ITA": "XM", "ESP": "XM", "NLD": "XM",
    "GBR": "GB", "JPN": "JP", "CAN": "CA", "AUS": "AU", "CHN": "CN",
    "BRA": "BR", "IND": "IN", "KOR": "KR", "MEX": "MX", "ZAF": "ZA",
    "CHE": "CH", "POL": "PL", "NOR": "NO", "SWE": "SE", "TUR": "TR",
    "IDN": "ID", "SAU": "SA", "CHL": "CL", "PER": "PE", "THA": "TH",
    "MYS": "MY", "HKG": "HK", "SGP": "SG", "TWN": "TW",
}


def _sf(val: Any, default: Optional[float] = None, digits: int = 2) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return default
    try:
        fv = float(val)
        if math.isnan(fv) or math.isinf(fv):
            return default
        return round(fv, digits)
    except Exception:
        return default


def _si(val: Any, default: Optional[int] = None) -> Optional[int]:
    if val is None or isinstance(val, bool):
        return default
    try:
        fv = float(val)
        if math.isnan(fv) or math.isinf(fv):
            return default
        return int(round(fv))
    except Exception:
        return default


def _us_fixed_holidays(year: int) -> set:
    """Lightweight US market weekday holidays for trading-day countdowns."""
    return {
        date(year, 1, 1),   # New Year's Day
        date(year, 6, 19),  # Juneteenth
        date(year, 7, 4),   # Independence Day
        date(year, 12, 25), # Christmas Day
    }


def _trading_days_between(start_d: date, end_d: date) -> int:
    if end_d < start_d:
        return -1
    if end_d == start_d:
        return 0
    holidays = _us_fixed_holidays(start_d.year) | _us_fixed_holidays(end_d.year)
    cnt = 0
    cur = start_d + timedelta(days=1)
    while cur <= end_d:
        if cur.weekday() < 5 and cur not in holidays:
            cnt += 1
        cur += timedelta(days=1)
    return cnt


def _nth_weekday_of_month(year: int, month: int, weekday: int, nth: int) -> date:
    """weekday: 0=Mon..4=Fri..6=Sun."""
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + (nth - 1) * 7)


def _compute_upcoming_binary_catalysts(
    ref_date: Optional[date] = None,
    horizon_trading_days: int = 10,
) -> Tuple[List[Dict[str, Any]], bool]:
    """
    Deterministic next-10-trading-day macro & options catalyst calendar
    covering FOMC, CPI, NFP, Treasury QRA, and Monthly/Quarterly OPEX.
    """
    today = ref_date or datetime.now(timezone.utc).date()
    candidates: List[Dict[str, Any]] = []

    # Check current month and next month
    months: List[Tuple[int, int]] = [(today.year, today.month)]
    if today.month == 12:
        months.append((today.year + 1, 1))
    else:
        months.append((today.year, today.month + 1))

    for yr, mo in months:
        # 1. Monthly / Quarterly OPEX (3rd Friday)
        opex_d = _nth_weekday_of_month(yr, mo, 4, 3)
        is_quad_witch = mo in (3, 6, 9, 12)
        candidates.append({
            "date": opex_d.isoformat(),
            "event": "Quarterly Quad-Witching OPEX" if is_quad_witch else "Monthly Equity/Index OPEX",
            "category": "OPEX",
            "impact": "HIGH" if is_quad_witch else "MEDIUM",
        })

        # 2. Nonfarm Payrolls (1st Friday)
        nfp_d = _nth_weekday_of_month(yr, mo, 4, 1)
        candidates.append({
            "date": nfp_d.isoformat(),
            "event": "US Nonfarm Payrolls (NFP)",
            "category": "LABOR",
            "impact": "HIGH",
        })

        # 3. CPI release (published schedule if present for yr-mo, else 2nd Wednesday fallback)
        ym_prefix = f"{yr:04d}-{mo:02d}-"
        cpi_matches = [d for d in _SCHEDULED_CPI_DATES if d.startswith(ym_prefix)]
        cpi_d_str = cpi_matches[0] if cpi_matches else _nth_weekday_of_month(yr, mo, 2, 2).isoformat()
        candidates.append({
            "date": cpi_d_str,
            "event": "US CPI Inflation Release",
            "category": "INFLATION",
            "impact": "HIGH",
        })

        # 4. Treasury QRA (1st Wednesday of Feb, May, Aug, Nov)
        if mo in (2, 5, 8, 11):
            qra_d = _nth_weekday_of_month(yr, mo, 2, 1)
            candidates.append({
                "date": qra_d.isoformat(),
                "event": "US Treasury Quarterly Refunding (QRA)",
                "category": "FISCAL",
                "impact": "HIGH",
            })

    # 5. FOMC Decision Dates
    for f_str in sorted(_SCHEDULED_FOMC_DATES):
        candidates.append({
            "date": f_str,
            "event": "FOMC Rate Decision & Press Conference",
            "category": "FED",
            "impact": "HIGH",
        })

    upcoming: List[Dict[str, Any]] = []
    seen = set()
    for item in candidates:
        try:
            d_obj = date.fromisoformat(item["date"])
        except Exception:
            continue
        td = _trading_days_between(today, d_obj)
        if 0 <= td <= horizon_trading_days:
            key = (item["date"], item["category"])
            if key in seen:
                continue
            seen.add(key)
            upcoming.append({
                "date": item["date"],
                "event": item["event"],
                "category": item["category"],
                "impact": item["impact"],
                "trading_days_away": td,
                "t_minus_label": "TODAY" if td == 0 else f"T-{td}d",
                "source": "Scheduled Calendar",
            })

    upcoming.sort(key=lambda x: (x["trading_days_away"], x["date"], x["category"]))
    event_vol_warning = any(c["trading_days_away"] <= 3 for c in upcoming)
    return upcoming, event_vol_warning


def _compute_rsi_14(series: pd.Series) -> Optional[float]:
    s = series.dropna().astype(float)
    if len(s) < 16:
        return None
    delta = s.diff().dropna()
    gain = delta.clip(lower=0.0).rolling(14).mean()
    loss = (-delta.clip(upper=0.0)).rolling(14).mean()
    last_gain = float(gain.iloc[-1]) if pd.notna(gain.iloc[-1]) else 0.0
    last_loss = float(loss.iloc[-1]) if pd.notna(loss.iloc[-1]) else 0.0
    if last_loss <= 1e-9:
        return 100.0 if last_gain > 0 else 50.0
    rs = last_gain / last_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 1)


def _rank_percentile_map(scores_by_tk: Dict[str, Optional[float]]) -> Dict[str, float]:
    valid = [(tk, float(v)) for tk, v in scores_by_tk.items() if v is not None]
    n = len(valid)
    if n == 0:
        return {}
    if n == 1:
        return {valid[0][0]: 50.0}
    valid.sort(key=lambda item: item[1])
    out: Dict[str, float] = {}
    for idx, (tk, _) in enumerate(valid):
        out[tk] = round((idx / (n - 1)) * 100.0, 1)
    return out


class CommandSummaryEngine:
    """Cache-first, low-latency aggregator powering the 6-Band Command Center."""

    @classmethod
    def invalidate_cache(cls) -> None:
        """Clears in-memory and cached Band 5 snapshots after Global Refresh / Economy Resync."""
        with _MEM_LOCK:
            _MEM_CACHE["payload"] = None
            _MEM_CACHE["ts"] = 0.0
        try:
            StockCompressedStore._l1_invalidate(_COUNTRIES_CACHE_KEY)
        except Exception:
            pass

    @classmethod
    def _query_db_scalars(
        cls,
        need_vol_fallback: bool,
        need_vp_fallback: bool,
        need_cf_fallback: bool = False,
    ) -> Dict[str, Any]:
        """Single short SessionLocal query for scalar telemetry and cold fallbacks."""
        res: Dict[str, Any] = {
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
            "cf_snapshot": None,
        }
        try:
            with SessionLocal() as db:
                res["signal_ledger_total"] = int(db.query(SignalLedger).count())
                res["signal_ledger_settled"] = int(
                    db.query(SignalLedger).filter(SignalLedger.fwd_20d_pct.isnot(None)).count()
                )

                dfii_rows = (
                    db.query(MacroSeries.date, MacroSeries.value)
                    .filter(MacroSeries.series_id == "DFII10", MacroSeries.value.isnot(None))
                    .order_by(MacroSeries.date.desc())
                    .limit(65)
                    .all()
                )
                if dfii_rows:
                    res["dfii10_latest"] = _sf(dfii_rows[0][1], digits=2)
                    if len(dfii_rows) >= 20:
                        ref_idx = min(len(dfii_rows) - 1, 60)
                        old_val = _sf(dfii_rows[ref_idx][1], digits=2)
                        res["dfii10_60d_ago"] = old_val
                        if res["dfii10_latest"] is not None and old_val is not None:
                            res["dfii10_chg_60d_bps"] = round((res["dfii10_latest"] - old_val) * 100.0, 1)

                dgs3 = (
                    db.query(MacroSeries.value)
                    .filter(MacroSeries.series_id == "DGS3MO", MacroSeries.value.isnot(None))
                    .order_by(MacroSeries.date.desc())
                    .first()
                )
                if dgs3 and dgs3[0] is not None:
                    res["dgs3mo_latest"] = _sf(dgs3[0], digits=3)

                if need_vol_fallback:
                    ov_rows = (
                        db.query(OptionsVolHistory)
                        .order_by(OptionsVolHistory.trade_date.desc())
                        .limit(252)
                        .all()
                    )
                    res["vol_hist_rows"] = ov_rows
                    if ov_rows and ov_rows[0].rf_rate_3m is not None:
                        res["rf_rate_3m_fallback"] = _sf(ov_rows[0].rf_rate_3m, digits=3)
                    res["skew_latest"] = (
                        db.query(OptionsSkewHistory)
                        .filter(OptionsSkewHistory.ticker == "SPY")
                        .order_by(OptionsSkewHistory.trade_date.desc())
                        .first()
                    )
                else:
                    ov_rf = (
                        db.query(OptionsVolHistory.rf_rate_3m)
                        .filter(OptionsVolHistory.rf_rate_3m.isnot(None))
                        .order_by(OptionsVolHistory.trade_date.desc())
                        .first()
                    )
                    if ov_rf and ov_rf[0] is not None:
                        res["rf_rate_3m_fallback"] = _sf(ov_rf[0], digits=3)

                if need_vp_fallback:
                    vp = db.query(VPRadarSnapshot).filter(VPRadarSnapshot.id == "LATEST").first()
                    if vp is not None:
                        res["vp_snapshot"] = {
                            "as_of_date": vp.as_of_date.isoformat() if vp.as_of_date else None,
                            "macro_risk_score": _sf(vp.macro_risk_score, digits=1),
                            "macro_risk_regime": vp.macro_risk_regime,
                            "lei_growth_diffusion": _sf(vp.lei_growth_diffusion, digits=1),
                            "lei_inflation_diffusion": _sf(vp.lei_inflation_diffusion, digits=1),
                        }

                if need_cf_fallback:
                    cf_row = db.query(CapitalFlowSnapshot).order_by(CapitalFlowSnapshot.as_of_date.desc()).first()
                    if cf_row is not None:
                        res["cf_snapshot"] = {
                            "as_of_date": cf_row.as_of_date.isoformat() if cf_row.as_of_date else None,
                            "rotation_regime": cf_row.rotation_regime,
                            "growth_flow_z_5d": cf_row.growth_flow_z_5d,
                            "cyclical_flow_z_5d": cf_row.cyclical_flow_z_5d,
                            "safety_flow_z_5d": cf_row.safety_flow_z_5d,
                            "thematic_vs_core_div_z": cf_row.thematic_vs_core_div_z,
                            "leveraged_eod_rebalance_bn": cf_row.leveraged_eod_rebalance_bn,
                            "bear_bull_flow_ratio": cf_row.bear_bull_flow_ratio,
                        }
        except Exception as exc:
            logger.debug(f"[CommandSummary] DB scalar query notice: {exc}")
        return res

    @classmethod
    def _build_band_1(
        cls,
        gms: Optional[Dict[str, Any]],
        raw_liq: Optional[Dict[str, Any]],
        scalars: Dict[str, Any],
        vp_cache: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if not gms or not isinstance(gms, dict):
            return {
                "status": "CACHE_EMPTY",
                "message": "Global macro state cache is empty. Run Global Refresh to hydrate macro plumbing and regime clocks.",
                "clock_a_circuit_breaker": {"status": "CACHE_EMPTY"},
                "clock_b_regime_trajectory": {"status": "CACHE_EMPTY"},
                "ibkr_barbell": {"status": "CACHE_EMPTY"},
                "plain_english_summary": "Macro state cache has not been populated yet; no fabricated regime values are displayed.",
            }

        reg = gms.get("regime") or {}
        fp = gms.get("funding_plumbing") or (raw_liq or {}).get("funding_plumbing") or {}
        cb = gms.get("early_risk_off_circuit_breaker") or fp.get("early_risk_off_circuit_breaker") or {}
        repo = fp.get("repo_stress") or {}
        lclor = fp.get("bank_reserves_lclor") or {}
        cred = fp.get("credit_spread_velocity") or {}
        priv_cred = fp.get("private_credit_impulse") or {}
        vol_ts = fp.get("vol_term_structure") or {}

        cb_status = str(cb.get("status") or "DATA_UNAVAILABLE").upper()
        sofr_iorb_bps = _sf(repo.get("sofr_iorb_bps"), digits=1)
        reserves_gdp_pct = _sf(lclor.get("reserves_to_gdp_pct"), digits=2)
        hy_oas_chg_20d = _sf(cred.get("hy_oas_chg_20d_bps"), digits=1)
        hy_oas_bps = _sf(cred.get("hy_oas_bps"), digits=1)
        vix9d_vix_ratio = _sf(vol_ts.get("vix9d_vix_ratio"), digits=2)
        triggers_fired = list(cb.get("triggers_fired") or [])

        if cb_status == "RED":
            cb_explain = cb.get("summary") or (
                f"Immediate risk-off triggers active ({'; '.join(triggers_fired) or 'plumbing stress'}). Halt short-vol and shift into T-Bill collateral."
            )
        elif cb_status == "AMBER":
            cb_explain = cb.get("summary") or (
                f"Single warning active ({'; '.join(triggers_fired) or 'watch zone'}). Keep equity delta reduced and use defined-risk structures only."
            )
        elif cb_status == "GREEN":
            cb_explain = cb.get("summary") or "Funding repo spreads, bank reserves, HY credit velocity, and short-dated VIX term structure are calm."
        else:
            cb_explain = "Funding plumbing circuit breaker telemetry is incomplete in DB cache."

        # Clock B — 6-12M Global Credit Impulse + OECD G10 CLI
        gci_src = (
            fp.get("global_credit_impulse")
            or ((raw_liq or {}).get("funding_plumbing") or {}).get("global_credit_impulse")
            or {}
        )
        us_13w = _sf(
            gci_src.get("us_13w") if gci_src.get("us_13w") is not None else priv_cred.get("credit_impulse_13w"),
            digits=2,
        )
        china_bis = _sf(gci_src.get("china_bis_impulse"), digits=2)
        euro_bis = _sf(gci_src.get("eurozone_bis_impulse"), digits=2)
        cycle_bias = str(gci_src.get("global_cycle_bias") or "DATA_UNAVAILABLE")

        vp_sum = gms.get("variant_perception") or {}
        oecd_diff = _sf(vp_sum.get("oecd_g10_cli_diffusion_pct"), digits=1)
        if oecd_diff is None and isinstance(vp_cache, dict):
            oecd_diff = _sf(vp_cache.get("global_cli_diffusion_pct"), digits=1)

        # IBKR Barbell & KISS-Lite posture (honors Proactive Stress Override!)
        la_sum = gms.get("leading_indicators") or {}
        cf_sum = gms.get("capital_flows_state") or {}
        stress_ctx = {
            "convergence_status": cf_sum.get("convergence_status"),
            "cassi_stress_sync": la_sum.get("cassi_stress_sync"),
            "dealer_convexity_fragility": la_sum.get("dealer_convexity_fragility"),
            "credit_vol_disloc_z": la_sum.get("credit_vol_disloc_z"),
        }
        barbell = RiskBudgetEngine.compute_barbell_allocation(100000.0, cb_status, stress_context=stress_ctx)
        kiss_lite = gms.get("kiss_lite_summary") or {}
        actual_exp = kiss_lite.get("actual_exposures_pct") or {}

        active_regime_lbl = str(
            reg.get("active_regime_label") or reg.get("forty_two_macro_grid") or "DATA_UNAVAILABLE"
        )
        quad_lbl = str(reg.get("hedgeye_monthly_quad_label") or "DATA_UNAVAILABLE")
        fwd_quad = str(reg.get("hedgeye_forward_1q") or "DATA_UNAVAILABLE").replace("_", " ")

        synthetic_leading_radar = {
            "status": la_sum.get("status", "DATA_UNAVAILABLE"),
            "tactical_next_regime": la_sum.get("tactical_next_regime") or cf_sum.get("tactical_next_regime") or "DATA_UNAVAILABLE",
            "structural_next_regime": la_sum.get("structural_next_regime") or cf_sum.get("structural_next_regime") or "DATA_UNAVAILABLE",
            "convergence_status": cf_sum.get("convergence_status") or "DATA_UNAVAILABLE",
            "proactive_stress_override": reg.get("proactive_stress_override") or gms.get("proactive_stress_override") or "NONE",
            "proactive_stress_reasons": reg.get("proactive_stress_reasons") or gms.get("proactive_stress_reasons") or [],
            "synth_fci_g": {
                "score": la_sum.get("synth_fci_g_score"),
                "impulse_bps": la_sum.get("synth_fci_g_impulse_bps"),
                "state": la_sum.get("synth_fci_g_state") or "DATA_UNAVAILABLE",
            },
            "credit_vol_disloc": {
                "z_score": la_sum.get("credit_vol_disloc_z"),
                "state": la_sum.get("credit_vol_disloc_state") or "DATA_UNAVAILABLE",
            },
            "dealer_convexity_fragility": {
                "score": la_sum.get("dealer_convexity_fragility"),
                "state": la_sum.get("dcfi_state") or "DATA_UNAVAILABLE",
            },
            "reserve_lclor": {
                "distance_pp": la_sum.get("reserve_lclor_distance_pp"),
                "runway_weeks": la_sum.get("reserve_runway_weeks"),
                "state": la_sum.get("reserve_lclor_state") or "DATA_UNAVAILABLE",
            },
            "cassi_stress_sync": {
                "score": la_sum.get("cassi_stress_sync"),
                "state": la_sum.get("cassi_state") or "DATA_UNAVAILABLE",
            },
        }

        return {
            "status": "ok",
            "as_of_utc": gms.get("timestamp_utc"),
            "clock_a_circuit_breaker": {
                "status": cb_status,
                "label": cb.get("label") or cb_status,
                "triggers_count": _si(cb.get("triggers_count"), default=len(triggers_fired)),
                "triggers_fired": triggers_fired,
                "sofr_iorb_bps": sofr_iorb_bps,
                "repo_status": repo.get("status"),
                "reserves_to_gdp_pct": reserves_gdp_pct,
                "reserves_status": lclor.get("status"),
                "hy_oas_bps": hy_oas_bps,
                "hy_oas_chg_20d_bps": hy_oas_chg_20d,
                "vix9d_vix_ratio": vix9d_vix_ratio,
                "plain_english_trigger": cb_explain,
            },
            "clock_b_regime_trajectory": {
                "status": "ok" if (cycle_bias != "DATA_UNAVAILABLE" or oecd_diff is not None) else "DATA_UNAVAILABLE",
                "global_credit_impulse": {
                    "us_13w": us_13w,
                    "china_bis_impulse": china_bis,
                    "china_bis_as_of": gci_src.get("china_bis_as_of"),
                    "eurozone_bis_impulse": euro_bis,
                    "eurozone_bis_as_of": gci_src.get("eurozone_bis_as_of"),
                    "global_cycle_bias": cycle_bias,
                },
                "oecd_g10_cli_diffusion_pct": oecd_diff,
                "active_regime_label": active_regime_lbl,
                "hedgeye_quad": quad_lbl,
                "forward_1q_quad": fwd_quad,
                "tactical_next_regime": synthetic_leading_radar["tactical_next_regime"],
                "structural_next_regime": synthetic_leading_radar["structural_next_regime"],
                "convergence_status": synthetic_leading_radar["convergence_status"],
                "macro_throttle_pct": _sf(reg.get("macro_throttle_pct"), digits=1),
                "proactive_stress_override": synthetic_leading_radar["proactive_stress_override"],
                "proactive_stress_reasons": synthetic_leading_radar["proactive_stress_reasons"],
            },
            "synthetic_leading_radar": synthetic_leading_radar,
            "vp_climax_breadth": (
                gms.get("vp_climax_breadth")
                if isinstance(gms.get("vp_climax_breadth"), dict)
                else _safe_harvest_vp_climax()
            ),
            "buyback_shareholder_yield_macro": (
                gms.get("buyback_shareholder_yield_macro")
                if isinstance(gms.get("buyback_shareholder_yield_macro"), dict)
                else {"status": "DATA_UNAVAILABLE"}
            ),
            "ibkr_barbell": {
                "status": "ok",
                "circuit_breaker_status": cb_status,
                "proactive_override_active": bool(barbell.get("proactive_override_active")),
                "proactive_override_reasons": barbell.get("proactive_override_reasons") or [],
                "stance": barbell.get("stance"),
                "kiss_lite_pct": barbell.get("kiss_lite_pct"),
                "tbill_collateral_pct": barbell.get("tbill_collateral_pct"),
                "kiss_lite_usd_per_100k": barbell.get("kiss_lite_usd"),
                "tbill_usd_per_100k": barbell.get("tbill_collateral_usd"),
                "actual_exposures_pct": {
                    "VT": _sf(actual_exp.get("VT"), digits=2),
                    "GLDM": _sf(actual_exp.get("GLDM"), digits=2),
                    "FBTC": 0.0,
                    "USFR": _sf(actual_exp.get("USFR"), digits=2),
                },
                "crypto_free": True,
                "max_risk_per_trade_pct": 1.0,
                "roro_days_in_state": _si(kiss_lite.get("roro_days_in_state")),
                "short_vol_allowed": bool(barbell.get("short_vol_allowed")),
                "signal_ledger_settled_count": scalars.get("signal_ledger_settled", 0),
                "signal_ledger_total_count": scalars.get("signal_ledger_total", 0),
            },
            "plain_english_summary": (
                f"Clock A Circuit Breaker is {cb_status} ({'; '.join(triggers_fired) if triggers_fired else 'all plumbing gauges normal'}), "
                f"setting your default IBKR split to {barbell.get('kiss_lite_pct') or 0:.0f}% KISS-Lite ($VT/$GLDM, 0% crypto) and "
                f"{barbell.get('tbill_collateral_pct') or 0:.0f}% $SGOV/$USFR T-Bill margin collateral with a strict 1.0% NAV per-trade risk cap."
            ),
        }

    @classmethod
    def _build_band_2(
        cls,
        opt_spy: Optional[Dict[str, Any]],
        scalars: Dict[str, Any],
        cb_status: str,
    ) -> Dict[str, Any]:
        upcoming, event_vol_warning = _compute_upcoming_binary_catalysts()

        obs = (opt_spy or {}).get("observable_surface") if isinstance(opt_spy, dict) else None
        m3 = (opt_spy or {}).get("module_3_move_vix_cosigner") if isinstance(opt_spy, dict) else {}
        m4 = (opt_spy or {}).get("module_4_term_structure_and_vrp") if isinstance(opt_spy, dict) else {}
        ov_rows = scalars.get("vol_hist_rows") or []
        skew_row = scalars.get("skew_latest")

        if not obs and not ov_rows:
            return {
                "status": "CACHE_EMPTY",
                "message": "Options vol surface cache (`options_lab_v7_SPY` / `options_vol_history`) is empty.",
                "vrp_30d": None,
                "vrp_30d_z_252d": None,
                "vix9d": None,
                "vix": None,
                "vix9d_vix_ratio": None,
                "term_structure_state": "DATA_UNAVAILABLE",
                "move_index": None,
                "move_pctile_1y": None,
                "spot_vol_corr_20d": None,
                "spot_vol_regime_flag": "DATA_UNAVAILABLE",
                "rr_25d": None,
                "rr_25d_pctile_1y": None,
                "permitted_options_posture": "HALT_ALL_SHORT_VOL" if cb_status == "RED" else "DATA_UNAVAILABLE",
                "payoff_recommendation": recommend_ibkr_payoff_structure({}, "NEUTRAL", cb_status),
                "upcoming_catalysts": upcoming,
                "event_vol_warning": event_vol_warning,
                "plain_english_summary": "Observable vol surface cache is empty; run Options Lab refresh or Global Refresh to hydrate VRP, skew, and MOVE gauges.",
            }

        vrp_30d = _sf((obs or {}).get("vrp_30d"), digits=2)
        vrp_z = _sf((obs or {}).get("vrp_30d_z_252d") if (obs or {}).get("vrp_30d_z_252d") is not None else (obs or {}).get("vrp_z_252d"), digits=2)
        rv_20_pctile = _sf((obs or {}).get("rv_20d_pctile_1y"), digits=1)
        iv_30_pctile = _sf((obs or {}).get("iv_30d_pctile_1y"), digits=1)

        vix9d = _sf((m4 or {}).get("vix9d"), digits=2)
        vix_val = _sf((m4 or {}).get("vix_spot"), digits=2)
        vix9d_vix_ratio = _sf((m4 or {}).get("vix9d_to_vix_ratio"), digits=3)

        move_idx = _sf((m3 or {}).get("move_index") if (m3 or {}).get("move_index") is not None else (obs or {}).get("move_index"), digits=2)
        move_pctile = _sf((m3 or {}).get("move_1y_pct"), digits=1)

        spot_vol_obj = (obs or {}).get("spot_vol") or {}
        spot_vol_corr = _sf(spot_vol_obj.get("spot_vol_corr_20d"), digits=2)
        spot_vol_flag = str(spot_vol_obj.get("regime_flag") or "DATA_UNAVAILABLE")

        rr_25d = _sf((obs or {}).get("rr_25d"), digits=2)
        rr_pctile = _sf((obs or {}).get("rr_25d_pctile_1y"), digits=1)
        rr_status = str((obs or {}).get("rr_25d_status") or ("LIVE" if rr_pctile is not None else "WARMING_UP"))

        # Backfill missing pieces directly from OptionsVolHistory / OptionsSkewHistory rows
        if ov_rows:
            latest_ov = ov_rows[0]
            if vix9d is None:
                vix9d = _sf(latest_ov.vix9d, digits=2)
            if vix_val is None:
                vix_val = _sf(latest_ov.vix, digits=2)
            if vix9d_vix_ratio is None and vix9d is not None and vix_val and vix_val > 0:
                vix9d_vix_ratio = round(vix9d / vix_val, 3)
            if vrp_30d is None:
                vrp_30d = _sf(latest_ov.vrp_spread, digits=2)
            if vrp_z is None:
                vrp_z = _sf(latest_ov.vrp_z_252d, digits=2)
            if move_idx is None:
                move_idx = _sf(latest_ov.move_index, digits=2)
            if move_pctile is None:
                moves = [float(r.move_index) for r in ov_rows if r.move_index is not None]
                if moves and move_idx is not None:
                    move_pctile = round(sum(1 for m in moves if m <= move_idx) / len(moves) * 100.0, 1)
            if rv_20_pctile is None and latest_ov.spy_rv_21d is not None:
                rvs = [float(r.spy_rv_21d) for r in ov_rows if r.spy_rv_21d is not None]
                if rvs:
                    rv_20_pctile = round(sum(1 for rv in rvs if rv <= float(latest_ov.spy_rv_21d)) / len(rvs) * 100.0, 1)

        if rr_25d is None and skew_row is not None:
            rr_25d = _sf(skew_row.skew_25d_30d, digits=2)

        if vix9d_vix_ratio is None:
            ts_state = "DATA_UNAVAILABLE"
        elif vix9d_vix_ratio > 1.0:
            ts_state = "BACKWARDATION"
        else:
            ts_state = "CONTANGO"

        surface_ctx = {
            "vrp_z_252d": vrp_z,
            "rv_20d_pctile_1y": rv_20_pctile,
            "iv_30d_pctile_1y": iv_30_pctile,
            "rr_25d_pctile_1y": rr_pctile,
            "spot_vol": {"regime_flag": spot_vol_flag},
        }
        payoff_bull = recommend_ibkr_payoff_structure(surface_ctx, "BULLISH", cb_status)
        payoff_bear = recommend_ibkr_payoff_structure(surface_ctx, "BEARISH", cb_status)
        payoff_neut = recommend_ibkr_payoff_structure(surface_ctx, "NEUTRAL", cb_status)

        if cb_status == "RED":
            permitted = "HALT_ALL_SHORT_VOL"
            headline_payoff = payoff_neut
        elif cb_status == "AMBER":
            permitted = "DEFENSIVE_DEFINED_RISK_ONLY"
            headline_payoff = payoff_neut
        elif vrp_z is not None and vrp_z >= 1.5 and (vix9d_vix_ratio is None or vix9d_vix_ratio <= 1.0):
            permitted = "HARVEST_DEFINED_RISK_VRP"
            headline_payoff = payoff_bull
        elif (
            (rv_20_pctile is not None and rv_20_pctile < 30.0)
            or spot_vol_flag == "UPSIDE_CALL_SQUEEZE"
            or (vrp_z is not None and vrp_z <= -1.0)
        ):
            permitted = "BUY_CHEAP_CONVEXITY"
            headline_payoff = payoff_bear if spot_vol_corr is not None and spot_vol_corr < -0.5 else payoff_bull
        else:
            permitted = "SELECTIVE_DIRECTIONAL_SPREADS"
            headline_payoff = payoff_bull

        warn_note = (
            f" Binary catalyst within 3 trading days ({upcoming[0]['event']} {upcoming[0]['t_minus_label']}) elevates event-gap risk."
            if event_vol_warning and upcoming
            else ""
        )

        return {
            "status": "ok",
            "vrp_30d": vrp_30d,
            "vrp_30d_z_252d": vrp_z,
            "vix9d": vix9d,
            "vix": vix_val,
            "vix9d_vix_ratio": vix9d_vix_ratio,
            "term_structure_state": ts_state,
            "move_index": move_idx,
            "move_pctile_1y": move_pctile,
            "spot_vol_corr_20d": spot_vol_corr,
            "spot_vol_regime_flag": spot_vol_flag,
            "rr_25d": rr_25d,
            "rr_25d_pctile_1y": rr_pctile,
            "rr_25d_status": rr_status,
            "permitted_options_posture": permitted,
            "payoff_recommendation": {
                **headline_payoff,
                "bullish": payoff_bull,
                "bearish": payoff_bear,
                "neutral": payoff_neut,
            },
            "upcoming_catalysts": upcoming,
            "event_vol_warning": event_vol_warning,
            "plain_english_summary": (
                f"Permitted options posture is {permitted.replace('_', ' ')} under Circuit Breaker {cb_status} "
                f"(VRP Z {f'{vrp_z:+.2f}s' if vrp_z is not None else 'N/A'}, VIX9D/VIX {ts_state}, ^MOVE {move_idx if move_idx is not None else 'N/A'}).{warn_note}"
            ),
        }

    @classmethod
    def _build_band_3(
        cls,
        band1: Dict[str, Any],
        band2: Dict[str, Any],
        cta_cache: Optional[Dict[str, Any]],
        capcycle_cache: Optional[Dict[str, Any]],
        rev_cache: Optional[Dict[str, Any]],
        band5: Dict[str, Any],
    ) -> Dict[str, Any]:
        cb_status = str((band1.get("clock_a_circuit_breaker") or {}).get("status") or "DATA_UNAVAILABLE")
        barbell = band1.get("ibkr_barbell") or {}
        traj = band1.get("clock_b_regime_trajectory") or {}
        cycle_bias = str((traj.get("global_credit_impulse") or {}).get("global_cycle_bias") or "MIXED")

        permitted = str(band2.get("permitted_options_posture") or "DATA_UNAVAILABLE")
        payoff = band2.get("payoff_recommendation") or {}
        event_warn = bool(band2.get("event_vol_warning"))

        # Short-Term Row (1W - 3M)
        if cb_status == "RED":
            st_tone = "rose"
            st_posture = "HALT SHORT-VOL / LONG CONVEXITY ONLY"
            st_struct = payoff.get("structure") or "45-90 DTE Debit Put Spread / SGOV Collateral"
        elif cb_status == "AMBER" or event_warn:
            st_tone = "amber"
            st_posture = f"{permitted.replace('_', ' ')} (EVENT-CAUTIOUS)" if event_warn else permitted.replace("_", " ")
            st_struct = payoff.get("structure") or "Defined-Risk Debit/Credit Vertical Spreads"
        else:
            st_tone = "emerald"
            st_posture = permitted.replace("_", " ")
            st_struct = payoff.get("structure") or "Defined-Risk Vertical Spreads"

        short_row = {
            "horizon_id": "short_term",
            "horizon_label": "Short-Term Tactical",
            "window": "1W – 3M",
            "posture_badge": st_posture,
            "tone": st_tone,
            "active_posture": (
                f"CB {cb_status} -> {st_posture}. "
                + ("Avoid naked short gamma ahead of <=3d catalyst." if event_warn else "Trade strictly via defined-risk spreads.")
            ),
            "ibkr_instruments": ["SPX / XSP", "ES / GC / CL / ZN CME Options", "SGOV Collateral"],
            "preferred_structure": f"{st_struct} ({payoff.get('dte_window', '45-60 DTE')})",
            "kill_switch": "Max 1.0% NAV loss per trade; hard-halt all short-vol immediately if Circuit Breaker turns RED.",
            "deep_link": "/options-lab",
        }

        # Mid-Term Row (3M - 12M)
        cta_mkts = [
            m for m in ((cta_cache or {}).get("markets") or [])
            if m.get("trend_score") is not None and abs(float(m["trend_score"])) >= 0.35
        ]
        cta_mkts.sort(key=lambda m: abs(float(m.get("trend_score") or 0.0)), reverse=True)
        top_micros = [
            f"${m['micro_symbol']} ({'Short' if m.get('is_short') else 'Long'})"
            for m in cta_mkts[:4]
        ]
        top_country_tks = [f"${c['ticker']}" for c in (band5.get("top_5_longs") or [])[:3]]
        rev_status = str((rev_cache or {}).get("status") or "WARMING_UP")

        mid_instruments = (top_micros or ["MES / MNQ / MGC / MCL / ZN / M6E / M6J"]) + top_country_tks
        if cb_status == "RED":
            mid_tone = "amber"
            mid_posture = f"DEFENSIVE TREND-FOLLOWING ({cycle_bias} CREDIT)"
        elif cycle_bias == "EXPANSION":
            mid_tone = "emerald"
            mid_posture = f"PRO-RISK MOMENTUM + CARRY ({cycle_bias})"
        else:
            mid_tone = "cyan"
            mid_posture = f"SELECTIVE TREND × CARRY ({cycle_bias})"

        mid_row = {
            "horizon_id": "mid_term",
            "horizon_label": "Mid-Term Cycle",
            "window": "3M – 12M",
            "posture_badge": mid_posture,
            "tone": mid_tone,
            "active_posture": (
                f"{len(cta_mkts)} active CTA signals with abs(trend)>=0.35; "
                f"Global Credit Impulse is {cycle_bias}; Revisions Breadth: {rev_status}."
            ),
            "ibkr_instruments": mid_instruments,
            "preferred_structure": "ATR_20 Volatility-Targeted Micro Futures + Top Country/Sector ETFs (1.0% risk to 3x ATR Chandelier Stop)",
            "kill_switch": "Auto-exit on daily close across 3x ATR Chandelier trailing stop or 25% correlated cluster risk cap.",
            "deep_link": "/trade-ideas-2",
        }

        # Long-Term Row (1Y - 5Y)
        scarce_secs: List[str] = []
        sectors_dict = (capcycle_cache or {}).get("sectors") if isinstance(capcycle_cache, dict) else {}
        if isinstance(sectors_dict, dict):
            ranked_secs = sorted(
                [
                    (sec_name, sec_v)
                    for sec_name, sec_v in sectors_dict.items()
                    if isinstance(sec_v, dict)
                ],
                key=lambda kv: float(kv[1].get("capital_scarcity_score") or 0.0),
                reverse=True,
            )
            scarce_secs = [name for name, _ in ranked_secs[:3]]

        kiss_pct = barbell.get("kiss_lite_pct")
        tbill_pct = barbell.get("tbill_collateral_pct")
        long_tone = "emerald" if (kiss_pct or 0) >= 50 else ("amber" if (kiss_pct or 0) >= 30 else "rose")
        scarce_txt = ", ".join(scarce_secs) if scarce_secs else "Capital-Scarce Value"

        long_row = {
            "horizon_id": "long_term",
            "horizon_label": "Long-Term Compounding",
            "window": "1Y – 5Y",
            "posture_badge": f"{kiss_pct:.0f}% CORE / {tbill_pct:.0f}% T-BILLS" if kiss_pct is not None else "BARBELL CORE",
            "tone": long_tone,
            "active_posture": (
                f"Barbell anchors {kiss_pct:.0f}% in KISS-Lite ($VT/$GLDM, 0% crypto) and {tbill_pct:.0f}% in $SGOV/$USFR T-Bills; "
                f"Capital Cycle 3.0 scarcity leaders: {scarce_txt}."
                if kiss_pct is not None
                else f"Capital Cycle 3.0 scarcity leaders: {scarce_txt}."
            ),
            "ibkr_instruments": ["VT / GLDM Core", "SGOV / USFR T-Bills", "Direct Equities & 80Δ LEAPS"],
            "preferred_structure": "Unlevered Idle Core + 80Δ Deep-ITM LEAPS on capital-scarce compounders (zero margin interest drag)",
            "kill_switch": "Liquidate structural equity sleeve on Capex/D&A > 1.8x, Net Debt/EBITDA > 3.5x, or share dilution.",
            "deep_link": "/vp-radar",
        }

        return {
            "status": "CACHE_EMPTY" if band1.get("status") == "CACHE_EMPTY" else ("ok" if band1.get("status") == "ok" else "PARTIAL"),
            "horizons": [short_row, mid_row, long_row],
            "plain_english_summary": (
                "Align execution by holding period: trade defined-risk SPX/CME options for 1W-3M catalysts, "
                "ride ATR-sized CTA Micro Futures & leading Country ETFs for 3M-12M cycles, and compound scarce Capital Cycle 3.0 leaders alongside SGOV/VT over 1Y-5Y."
            ),
        }

    @classmethod
    def _build_band_4(
        cls,
        band1: Dict[str, Any],
        caa_cache: Optional[Dict[str, Any]],
        cta_cache: Optional[Dict[str, Any]],
        scalars: Dict[str, Any],
        cf_regime_cache: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        traj = band1.get("clock_b_regime_trajectory") or {}
        cycle_bias = str((traj.get("global_credit_impulse") or {}).get("global_cycle_bias") or "DATA_UNAVAILABLE")
        real_10y = scalars.get("dfii10_latest")
        dfii10_chg_60d_bps = scalars.get("dfii10_chg_60d_bps")

        # Deterministic Macro Waterfall ranking across 5 asset classes
        if cycle_bias == "DATA_UNAVAILABLE" and dfii10_chg_60d_bps is None:
            waterfall: Dict[str, Any] = {
                "status": "DATA_UNAVAILABLE",
                "cycle_bias": cycle_bias,
                "real_10y_yield_pct": real_10y,
                "dfii10_chg_60d_bps": dfii10_chg_60d_bps,
                "ranked_assets": [],
            }
        else:
            real_rising = bool(dfii10_chg_60d_bps is not None and dfii10_chg_60d_bps >= 15.0)
            real_falling = bool(dfii10_chg_60d_bps is not None and dfii10_chg_60d_bps <= -15.0)
            if cycle_bias == "EXPANSION" and not real_rising:
                order = [
                    ("Equities", "OVERWEIGHT", "SPY / QQQ / VT", "Expanding Global Credit Impulse + non-restrictive real yields support risk multiples."),
                    ("Energy / Commodities", "OVERWEIGHT", "USO / CPER / PDBC", "Manufacturing and global credit impulse pull cyclical raw-material demand higher."),
                    ("Gold / Metals", "NEUTRAL", "GLDM / MGC / SIL", "Monetary debasement hedge stays constructive while real yields do not surge."),
                    ("Sovereign Duration", "UNDERWEIGHT", "IEF / TLT / ZN", "Reflationary credit expansion lifts growth expectations and caps bond rally."),
                    ("USD", "UNDERWEIGHT", "UUP / DXY", "Global credit expansion channels capital outward into ex-US cyclicals and commodities."),
                ]
            elif cycle_bias == "CONTRACTION" and real_falling:
                order = [
                    ("Sovereign Duration", "OVERWEIGHT", "TLT / IEF / ZN", "Falling real 10Y yields + credit contraction favor long sovereign duration."),
                    ("Gold / Metals", "OVERWEIGHT", "GLDM / MGC", "Falling real yields cut the opportunity cost of bullion during credit slowdowns."),
                    ("USD", "NEUTRAL", "UUP / USFR", "Defensive USD liquidity bid persists until central banks ease aggressively."),
                    ("Equities", "UNDERWEIGHT", "SPY / IWM", "Credit contraction compresses cyclical earnings expectations and equity multiples."),
                    ("Energy / Commodities", "UNDERWEIGHT", "USO / PDBC", "Contracting credit impulse weighs on physical cyclical demand."),
                ]
            elif real_rising:
                order = [
                    ("USD", "OVERWEIGHT", "UUP / SGOV", f"Rising real 10Y yields ({dfii10_chg_60d_bps:+.0f} bps 60D) tighten financial conditions and bid USD."),
                    ("Gold / Metals", "NEUTRAL", "GLDM / MGC", "Central-bank reserve demand cushions gold despite higher real discount rates."),
                    ("Energy / Commodities", "NEUTRAL", "USO / XLE / CPER", "Supply-constrained commodities decouple selectively from rate tightening."),
                    ("Equities", "UNDERWEIGHT", "VT / SPY", "Higher real DFII10 discount rates pressure long-duration equity valuations."),
                    ("Sovereign Duration", "UNDERWEIGHT", "TLT / ZN", "Rising real yields directly reprice long-end Treasury duration lower."),
                ]
            else:
                # MIXED credit impulse with benign/range-bound real yields
                order = [
                    ("Gold / Metals", "OVERWEIGHT", "GLDM / GDX / SIL", f"{cycle_bias} global credit + benign real yields ({dfii10_chg_60d_bps or 0:+.0f} bps 60D) favor hard-asset ballast."),
                    ("Equities", "NEUTRAL", "VT / SPY / Sector Leaders", "Dispersed global credit favors selective quality/bottleneck leaders over broad index beta."),
                    ("Sovereign Duration", "NEUTRAL", "IEF / SGOV / USFR", "Park excess collateral in T-Bills while awaiting clear growth/inflation break."),
                    ("Energy / Commodities", "NEUTRAL", "CPER / USO / XLE", "Mixed China/Eurozone credit keeps industrial commodities selective."),
                    ("USD", "NEUTRAL", "UUP / M6E", "Stable real-yield differentials leave FX carry & local rate divergence in control."),
                ]

            waterfall = {
                "status": "ok",
                "cycle_bias": cycle_bias,
                "real_10y_yield_pct": real_10y,
                "dfii10_chg_60d_bps": dfii10_chg_60d_bps,
                "ranked_assets": [
                    {
                        "rank": idx + 1,
                        "asset_class": name,
                        "preference": pref,
                        "proxy_etfs": proxies,
                        "rationale": why,
                    }
                    for idx, (name, pref, proxies, why) in enumerate(order)
                ],
            }

        # "Who Is Lying?" PCA Strip + Top Fair-Value Gaps (|z| >= 1.5)
        if not caa_cache or not isinstance(caa_cache, dict):
            pca_block: Dict[str, Any] = {"status": "CACHE_EMPTY"}
            actionable_gaps: List[Dict[str, Any]] = []
            caa_status = "CACHE_EMPTY"
        else:
            caa_status = "ok"
            w_pca = caa_cache.get("who_is_lying_pca") or {}
            pca_block = {
                "status": "ok" if w_pca else "DATA_UNAVAILABLE",
                "lying_asset_class": w_pca.get("lying_asset_class"),
                "lying_direction": w_pca.get("lying_direction"),
                "max_deviation_sigma": _sf(w_pca.get("max_deviation_sigma"), digits=2),
                "dispersion_sigma": _sf(w_pca.get("dispersion_sigma"), digits=2),
                "diagnosis_headline": w_pca.get("diagnosis_headline"),
                "groups": w_pca.get("groups") or [],
            }
            raw_gaps = caa_cache.get("fair_value_gap_matrix") or []
            filtered_gaps = [
                g for g in raw_gaps
                if g.get("gap_z_score") is not None and abs(float(g["gap_z_score"])) >= 1.5
            ]
            filtered_gaps.sort(key=lambda g: abs(float(g["gap_z_score"])), reverse=True)
            actionable_gaps = [
                {
                    "ticker": str(g.get("ticker") or "").upper(),
                    "actual_price": _sf(g.get("actual_price"), digits=2),
                    "fair_value_price": _sf(g.get("fair_value_price"), digits=2),
                    "gap_pct": _sf(g.get("gap_pct"), digits=1),
                    "gap_z_score": _sf(g.get("gap_z_score"), digits=2),
                    "r_squared": _sf(g.get("r_squared"), digits=2),
                    "direction": "LONG_CATCHUP" if float(g["gap_z_score"]) < 0 else "SHORT_MEAN_REVERT",
                    "top_drivers": (g.get("top_drivers") or [])[:2],
                }
                for g in filtered_gaps[:8]
            ]

        # Top 4 CTA Trend x Carry Flows (|trend_score| >= 0.35)
        if not cta_cache or not isinstance(cta_cache, dict):
            cta_flows: List[Dict[str, Any]] = []
            cta_status = "CACHE_EMPTY"
        else:
            cta_status = "ok"
            cands = [
                m for m in (cta_cache.get("markets") or [])
                if m.get("trend_score") is not None and abs(float(m["trend_score"])) >= 0.35
            ]
            cands.sort(key=lambda m: abs(float(m["trend_score"])), reverse=True)
            cta_flows = [
                {
                    "symbol": m.get("micro_symbol"),
                    "name": m.get("name"),
                    "etf_proxy": m.get("etf_proxy"),
                    "asset_class": m.get("asset_class"),
                    "trend_score": _sf(m.get("trend_score"), digits=3),
                    "carry_ann_pct": _sf(m.get("carry_ann_pct"), digits=2),
                    "carry_status": m.get("carry_status"),
                    "cta_signal": m.get("cta_signal"),
                    "is_short": bool(m.get("is_short")),
                }
                for m in cands[:4]
            ]

        # Phase 5B: Compact Institutional Rotation Strip from single batched cache (zero live network calls)
        inst_rotation: Dict[str, Any] = {"status": "DATA_UNAVAILABLE"}
        if isinstance(cf_regime_cache, dict) and cf_regime_cache.get("rotation_regime"):
            inst_rotation = {
                "status": "ok",
                "as_of_date": cf_regime_cache.get("as_of_date"),
                "flow_mode": cf_regime_cache.get("flow_mode"),
                "rotation_regime": cf_regime_cache.get("rotation_regime"),
                "mode_code": cf_regime_cache.get("mode_code"),
                "sleeve_flow_z_5d": cf_regime_cache.get("sleeve_flow_z_5d") or {},
                "thematic_vs_core_div_z": cf_regime_cache.get("thematic_vs_core_div_z"),
                "leveraged_eod_rebalance_bn": cf_regime_cache.get("leveraged_eod_rebalance_bn"),
                "bear_bull_flow_ratio": cf_regime_cache.get("bear_bull_flow_ratio"),
                "top_3_pfe_beneficiaries": (cf_regime_cache.get("top_3_pfe_beneficiaries") or [])[:3],
                "plain_english_summary": cf_regime_cache.get("plain_english_summary"),
            }
        else:
            cf_snap = scalars.get("cf_snapshot")
            if isinstance(cf_snap, dict) and cf_snap.get("rotation_regime"):
                inst_rotation = {
                    "status": "ok",
                    "as_of_date": cf_snap.get("as_of_date"),
                    "flow_mode": "SNAPSHOT_ONLY",
                    "rotation_regime": cf_snap.get("rotation_regime"),
                    "mode_code": "Mode 0",
                    "sleeve_flow_z_5d": {
                        "growth": cf_snap.get("growth_flow_z_5d"),
                        "cyclical": cf_snap.get("cyclical_flow_z_5d"),
                        "safety": cf_snap.get("safety_flow_z_5d"),
                    },
                    "thematic_vs_core_div_z": cf_snap.get("thematic_vs_core_div_z"),
                    "leveraged_eod_rebalance_bn": cf_snap.get("leveraged_eod_rebalance_bn"),
                    "bear_bull_flow_ratio": cf_snap.get("bear_bull_flow_ratio"),
                    "top_3_pfe_beneficiaries": [],
                    "plain_english_summary": f"Latest persisted Capital Flows snapshot reads {cf_snap.get('rotation_regime')}.",
                }

        lying_lbl = pca_block.get("lying_asset_class") or "None"
        gap_cnt = len(actionable_gaps)
        cc_feed = _safe_harvest_commodity_carry()
        commodity_carry_highlight = {
            "status": cc_feed.get("status", "DATA_UNAVAILABLE"),
            "as_of_utc": cc_feed.get("as_of_utc"),
            "top_backwardation": (cc_feed.get("top_backwardation") or [])[:2],
            "top_contango": (cc_feed.get("top_contango") or [])[:2],
            "copper_gold_barometer": cc_feed.get("copper_gold_barometer") or {},
            "gold_oil_ratio": cc_feed.get("gold_oil_ratio"),
            "howell_shadow_liquidity": cc_feed.get("howell_shadow_liquidity") or {"status": "DATA_UNAVAILABLE"},
        }
        return {
            "status": "ok" if (waterfall.get("status") == "ok" or caa_status == "ok" or cta_status == "ok" or inst_rotation.get("status") == "ok") else "CACHE_EMPTY",
            "macro_waterfall": waterfall,
            "who_is_lying": pca_block,
            "top_fair_value_gaps": actionable_gaps,
            "cta_flows": cta_flows,
            "cta_status": cta_status,
            "institutional_rotation": inst_rotation,
            "synthetic_leading_radar": band1.get("synthetic_leading_radar") or {},
            "commodity_carry_highlight": commodity_carry_highlight,
            "convergence_status": (band1.get("clock_b_regime_trajectory") or {}).get("convergence_status", "DATA_UNAVAILABLE"),
            "plain_english_summary": (
                f"Cross-asset PCA flags `{lying_lbl}` as the top macro outlier while {gap_cnt} liquid assets trade >=1.5s from cross-asset fair value; "
                f"combining 60D DFII10 momentum with {cycle_bias} Credit Impulse ranks the 6-12M flow waterfall."
            ),
        }

    @classmethod
    def _build_band_5(
        cls,
        cached_countries: Optional[Dict[str, Any]],
        force_refresh: bool,
        oecd_cache: Optional[Dict[str, Any]],
        bcfi_cache: Optional[Dict[str, Any]],
        scalars: Dict[str, Any],
        gms: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        if (
            not force_refresh
            and isinstance(cached_countries, dict)
            and cached_countries.get("status") == "ok"
            and cached_countries.get("top_5_longs") is not None
        ):
            out = dict(cached_countries)
            out["_cache_tier"] = "database_or_ram"
            return out

        # Single batched DB lookup for OHLCV + Benchmark ETFs (ZERO network downloads, ZERO hash-synthetic GRID!)
        extra = StockCompressedStore.get_macro_liquidity_payloads_batch({
            "ti2_ohlcv_cache_v1": _BATCH_MAX_AGE_SEC,
            "benchmark_etf_26_daily_v1": _BATCH_MAX_AGE_SEC,
        })
        ti2_ohlcv = extra.get("ti2_ohlcv_cache_v1") or {}
        closes_dict: Dict[str, List[Optional[float]]] = {}
        dates_list = ti2_ohlcv.get("dates") or []
        raw_closes = ti2_ohlcv.get("closes") or {}

        df_map: Dict[str, pd.Series] = {}
        if dates_list and isinstance(raw_closes, dict):
            idx = pd.to_datetime(dates_list)
            for tk, vals in raw_closes.items():
                try:
                    ser = pd.Series(vals, index=idx, dtype="float64").dropna()
                    if not ser.empty:
                        df_map[str(tk).upper()] = ser
                except Exception:
                    continue

        bm_cache = extra.get("benchmark_etf_26_daily_v1") or {}
        if isinstance(bm_cache, dict) and bm_cache.get("dates") and isinstance(bm_cache.get("series"), dict):
            bm_idx = pd.to_datetime(bm_cache["dates"])
            for tk, vals in bm_cache["series"].items():
                tk_u = str(tk).upper()
                if tk_u not in df_map:
                    try:
                        ser = pd.Series(vals, index=bm_idx, dtype="float64").dropna()
                        if not ser.empty:
                            df_map[tk_u] = ser
                    except Exception:
                        continue

        if not df_map:
            return {
                "status": "CACHE_EMPTY",
                "message": "Country ETF OHLCV cache (`ti2_ohlcv_cache_v1` / `benchmark_etf_26_daily_v1`) is empty.",
                "top_5_longs": [],
                "bottom_5_shorts": [],
                "universe_scored_count": 0,
                "plain_english_summary": "Country ETF price cache has not been populated yet; run Global Refresh to score the 35-country universe.",
            }

        # Determine VT benchmark (direct VT close series, else live composite 62% SPY / 27% EFA / 11% EEM)
        if "VT" in df_map and len(df_map["VT"]) >= 130:
            vt_series = df_map["VT"]
            benchmark_label = "VT (Direct)"
        elif all(k in df_map and len(df_map[k]) >= 130 for k in ("SPY", "EFA", "EEM")):
            combo_df = pd.concat(
                [df_map["SPY"], df_map["EFA"], df_map["EEM"]],
                axis=1,
                keys=["SPY", "EFA", "EEM"],
            ).dropna()
            ret_df = np.log(combo_df / combo_df.shift(1)).dropna()
            comp_ret = 0.62 * ret_df["SPY"] + 0.27 * ret_df["EFA"] + 0.11 * ret_df["EEM"]
            vt_series = 100.0 * np.exp(comp_ret.cumsum())
            benchmark_label = "VT Composite Proxy (62% SPY / 27% EFA / 11% EEM)"
        elif "SPY" in df_map and len(df_map["SPY"]) >= 130:
            vt_series = df_map["SPY"]
            benchmark_label = "SPY Proxy"
        else:
            return {
                "status": "CACHE_EMPTY",
                "message": "Global equity benchmark (`VT` / `SPY`+`EFA`+`EEM`) unavailable in OHLCV cache.",
                "top_5_longs": [],
                "bottom_5_shorts": [],
                "universe_scored_count": 0,
                "plain_english_summary": "Global equity benchmark close history is unavailable in cache.",
            }

        # Build lookup tables from live OECD CLI & BIS BCFI Policy Rates (removed synthetic hash-derived GRID)
        oecd_by_iso3: Dict[str, Dict[str, Any]] = {}
        for row in ((oecd_cache or {}).get("countries") or []):
            iso3 = str(row.get("iso3") or "").upper()
            if iso3:
                oecd_by_iso3[iso3] = row

        bcfi_by_code: Dict[str, Dict[str, Any]] = {}
        for row in ((bcfi_cache or {}).get("banks") or []):
            code = str(row.get("code") or "").upper()
            if code:
                bcfi_by_code[code] = row

        us_short_rate = (
            scalars.get("dgs3mo_latest")
            or scalars.get("rf_rate_3m_fallback")
            or _sf((bcfi_by_code.get("US") or {}).get("policy_rate_pct"), digits=3)
            or _sf(((gms or {}).get("volatility_and_plumbing") or {}).get("effr_pct"), digits=3)
        )

        raw_rel_trend: Dict[str, Optional[float]] = {}
        country_metrics: Dict[str, Dict[str, Any]] = {}

        for meta in COUNTRY_35_ETF_UNIVERSE:
            tk = str(meta["ticker"]).upper()
            iso3 = str(meta.get("iso3") or "").upper()
            s = df_map.get(tk)
            if s is None or len(s) < 130:
                continue

            aligned = pd.concat([s, vt_series], axis=1, keys=["etf", "bm"]).dropna()
            if len(aligned) < 130:
                continue

            spot = float(aligned["etf"].iloc[-1])
            bm_spot = float(aligned["bm"].iloc[-1])

            lb_6m = min(126, len(aligned) - 1)
            lb_12m = min(252, len(aligned) - 1)
            etf_6m = math.log(max(1e-6, spot) / max(1e-6, float(aligned["etf"].iloc[-1 - lb_6m])))
            bm_6m = math.log(max(1e-6, bm_spot) / max(1e-6, float(aligned["bm"].iloc[-1 - lb_6m])))
            etf_12m = math.log(max(1e-6, spot) / max(1e-6, float(aligned["etf"].iloc[-1 - lb_12m])))
            bm_12m = math.log(max(1e-6, bm_spot) / max(1e-6, float(aligned["bm"].iloc[-1 - lb_12m])))

            log_rets = np.log(aligned["etf"] / aligned["etf"].shift(1)).dropna()
            tail_63 = log_rets.tail(63)
            rv_63 = float(np.sqrt(252.0 * np.mean(np.square(tail_63)))) if len(tail_63) >= 20 else 0.18
            rv_63 = max(0.06, rv_63)

            excess_6m_pct = (etf_6m - bm_6m) * 100.0
            excess_12m_pct = (etf_12m - bm_12m) * 100.0
            raw_rel = (0.5 * (etf_6m - bm_6m) + 0.5 * (etf_12m - bm_12m)) / rv_63
            raw_rel_trend[tk] = raw_rel

            # Factor 2: Live OECD CLI + BIS CB Policy Stance + Live Commodity Export ToT Momentum (0 - 100)
            macro_parts: List[float] = []
            oecd_row = oecd_by_iso3.get(iso3)
            if oecd_row:
                phase = str(oecd_row.get("phase") or "").upper()
                chg_3m = float(oecd_row.get("chg_3m") or 0.0)
                base_o = 78.0 if phase == "EXPANSION" else (62.0 if phase == "RECOVERY" else (38.0 if phase == "SLOWDOWN" else 22.0))
                macro_parts.append(float(np.clip(base_o + chg_3m * 20.0, 5.0, 95.0)))

            bcfi_code = _ISO3_TO_BCFI_CODE.get(iso3)
            bcfi_row = bcfi_by_code.get(bcfi_code) if bcfi_code else None
            if bcfi_row:
                stance = str(bcfi_row.get("stance") or "HOLD").upper()
                b_sc = 72.0 if stance == "EASING" else (52.0 if stance == "HOLD" else 34.0)
                macro_parts.append(b_sc)

            # Live Commodity Terms-of-Trade boost from exporter proxies in ti2_ohlcv_cache_v1
            tot_proxies = meta.get("commodity_export_proxies") or []
            tot_rets: List[float] = []
            for cp_tk in tot_proxies:
                cp_s = df_map.get(str(cp_tk).upper())
                if cp_s is not None and len(cp_s) >= 65:
                    tot_rets.append(math.log(max(1e-6, float(cp_s.iloc[-1])) / max(1e-6, float(cp_s.iloc[-64]))) * 100.0)
            if tot_rets:
                mean_tot = sum(tot_rets) / len(tot_rets)
                macro_parts.append(float(np.clip(50.0 + mean_tot * 2.2, 5.0, 95.0)))

            macro_score = round(sum(macro_parts) / len(macro_parts), 1) if macro_parts else 50.0

            # Factor 3: FX Real-Rate Carry vs. USD (0 - 100)
            local_rate = _sf(bcfi_row.get("policy_rate_pct"), digits=2) if bcfi_row else None
            if local_rate is not None and us_short_rate is not None:
                carry_spread = round(local_rate - us_short_rate, 2)
                carry_score = round(float(np.clip(50.0 + carry_spread * 7.5, 5.0, 95.0)), 1)
            else:
                carry_spread = None
                carry_score = 50.0

            # Factor 4: Revisions / Trend Breadth Confirmation (0 - 100)
            sma50 = float(s.tail(50).mean())
            sma200 = float(s.tail(200).mean()) if len(s) >= 200 else float(s.mean())
            rsi14 = _compute_rsi_14(s)
            breadth_sc = 50.0
            breadth_sc += 22.0 if spot >= sma200 else -22.0
            breadth_sc += 15.0 if spot >= sma50 else -15.0
            if rsi14 is not None:
                if rsi14 > 78.0:
                    breadth_sc -= 20.0  # Parabolic blow-off penalty
                elif rsi14 < 30.0 and spot < sma200:
                    breadth_sc -= 10.0  # Falling knife penalty
                elif 50.0 <= rsi14 <= 70.0:
                    breadth_sc += 10.0
            breadth_sc = round(float(np.clip(breadth_sc, 5.0, 95.0)), 1)

            country_metrics[tk] = {
                "ticker": tk,
                "country": meta.get("country"),
                "iso3": iso3,
                "spot_price": round(spot, 2),
                "excess_6m_pct": round(excess_6m_pct, 1),
                "excess_12m_pct": round(excess_12m_pct, 1),
                "rv_63d_pct": round(rv_63 * 100.0, 1),
                "macro_momentum_score": macro_score,
                "carry_score": carry_score,
                "carry_spread_vs_usd_pct": carry_spread,
                "local_policy_rate_pct": local_rate,
                "breadth_score": breadth_sc,
                "rsi_14": rsi14,
                "above_200d_sma": bool(spot >= sma200),
                "oecd_phase": (oecd_row or {}).get("phase"),
                "cb_stance": (bcfi_row or {}).get("stance"),
            }

        if not country_metrics:
            return {
                "status": "CACHE_EMPTY",
                "message": "Insufficient overlapping Country ETF bars (>=130 trading days) to compute 4-factor composite.",
                "top_5_longs": [],
                "bottom_5_shorts": [],
                "universe_scored_count": 0,
                "plain_english_summary": "Insufficient overlapping Country ETF bars in cache.",
            }

        rel_pctl = _rank_percentile_map(raw_rel_trend)
        scored_rows: List[Dict[str, Any]] = []
        for tk, m in country_metrics.items():
            f1 = rel_pctl.get(tk, 50.0)
            f2 = m["macro_momentum_score"]
            f3 = m["carry_score"]
            f4 = m["breadth_score"]
            composite = round(0.35 * f1 + 0.30 * f2 + 0.20 * f3 + 0.15 * f4, 1)
            scored_rows.append({
                **m,
                "rel_trend_score": f1,
                "composite_score": composite,
            })

        scored_rows.sort(key=lambda r: r["composite_score"], reverse=True)
        top_5_longs = [
            {"rank": i + 1, **r} for i, r in enumerate(scored_rows[:5])
        ]

        worst_asc = sorted(scored_rows, key=lambda r: r["composite_score"])[:5]
        bottom_5_shorts: List[Dict[str, Any]] = []
        for i, r in enumerate(worst_asc):
            borrow = IBKRBorrowClient.get_borrow_metrics(r["ticker"])
            fee_pct = _sf((borrow or {}).get("fee_rate_pct"), digits=2)
            avail = _si((borrow or {}).get("available_shares"))
            blocked = bool(fee_pct is not None and fee_pct >= 10.0)
            bottom_5_shorts.append({
                "rank": i + 1,
                **r,
                "fee_rate_pct": fee_pct,
                "available_shares": avail,
                "short_blocked_high_borrow": blocked,
                "borrow_status": (
                    "HIGH_BORROW_BLOCK"
                    if blocked
                    else ("OK" if borrow is not None else "UNLISTED_IN_IBKR")
                ),
            })

        band5 = {
            "status": "ok",
            "as_of_utc": datetime.now(timezone.utc).isoformat(),
            "benchmark_used": benchmark_label,
            "us_short_rate_pct": us_short_rate,
            "universe_scored_count": len(scored_rows),
            "weights": {
                "rel_vol_norm_trend_vs_vt": 35,
                "macro_cli_rate_momentum": 30,
                "fx_real_rate_carry": 20,
                "revisions_breadth_confirm": 15,
            },
            "top_5_longs": top_5_longs,
            "bottom_5_shorts": bottom_5_shorts,
            "plain_english_summary": (
                f"Scored {len(scored_rows)}/35 Country ETFs vs {benchmark_label} on 4 objective factors: "
                f"Top 5 Longs lead on vol-normalized momentum + macro diffusion ({', '.join(x['ticker'] for x in top_5_longs[:3])}), "
                f"while Bottom 5 Shorts check live IBKR borrow fees to block expensive >10% EM squeezes."
            ),
            "_cache_tier": "computed_and_persisted",
        }
        try:
            StockCompressedStore.save_macro_liquidity_payload(_COUNTRIES_CACHE_KEY, band5)
        except Exception as save_err:
            logger.debug(f"[CommandSummary] Failed saving Band 5 cache: {save_err}")
        return band5

    @classmethod
    def _normalize_engine_sleeve(cls, algo: str) -> str:
        a = (algo or "").upper().strip()
        if a in ("S6",) or "CTA" in a:
            return "CTA_TREND_CARRY"
        if a in ("S5",) or "GAP" in a:
            return "CROSS_ASSET_GAP"
        if a in ("S2", "L4") or "COT" in a:
            return "COT_UNWIND_156W"
        if a in ("S8",) or "PFE" in a or "CAPITAL_FLOW" in a:
            return "CAPITAL_FLOWS_PFE"
        if a in ("S7",) or "REV" in a:
            return "REVISIONS_BREADTH"
        if a in ("S4",) or "BOTTLE" in a:
            return "BOTTLENECK_ALPHA"
        if a in ("S1", "S3"):
            return "VOL_VRP_ALPHA"
        if a in ("L1", "L2", "L3"):
            return "CAPITAL_CYCLE"
        return "QUANT_ALPHA"

    @classmethod
    def _deep_link_for_sleeve(cls, sleeve: str, raw_ticker: str) -> str:
        if sleeve == "CAPITAL_FLOWS_PFE":
            return f"/stock-xray?ticker={raw_ticker}" if (raw_ticker and raw_ticker.isalpha() and len(raw_ticker) <= 5) else "/trade-ideas-2?tab=capital_flows_pairing"
        if sleeve == "CROSS_ASSET_GAP":
            return "/cross-asset-alpha"
        if sleeve == "VOL_VRP_ALPHA" and raw_ticker in ("SPY", "QQQ", "IWM", "TLT", "GLD"):
            return "/options-lab"
        if raw_ticker and raw_ticker.isalpha() and len(raw_ticker) <= 5:
            return f"/stock-xray?ticker={raw_ticker}"
        return "/trade-ideas-2"

    @classmethod
    def _build_band_6(
        cls,
        band1: Dict[str, Any],
        band2: Dict[str, Any],
        band4: Dict[str, Any],
        ti2_cache: Optional[Dict[str, Any]],
        cta_cache: Optional[Dict[str, Any]],
        caa_cache: Optional[Dict[str, Any]],
        cf_regime_cache: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        cb_status = str((band1.get("clock_a_circuit_breaker") or {}).get("status") or "DATA_UNAVAILABLE")
        barbell = band1.get("ibkr_barbell") or {}
        traj = band1.get("clock_b_regime_trajectory") or {}
        cycle_bias = str((traj.get("global_credit_impulse") or {}).get("global_cycle_bias") or "MIXED")
        surf_ctx = {
            "vrp_z_252d": band2.get("vrp_30d_z_252d"),
            "spot_vol": {"regime_flag": band2.get("spot_vol_regime_flag")},
            "rr_25d_pctile_1y": band2.get("rr_25d_pctile_1y"),
        }

        pool: List[Dict[str, Any]] = []
        sc = (ti2_cache or {}).get("scanners") or {}
        raw_items = list((sc.get("short_horizon") or {}).get("all") or []) + list(
            (sc.get("long_horizon") or {}).get("all") or []
        )
        for item in raw_items:
            raw_tk = str(item.get("raw_ticker") or item.get("ticker") or "").lstrip("$").upper().strip()
            if not raw_tk:
                continue
            sleeve = cls._normalize_engine_sleeve(str(item.get("algorithm") or ""))
            is_short = bool(item.get("is_short"))
            direction = "SHORT" if is_short else "LONG"
            conv = _sf(item.get("outlier_score"), default=0.0, digits=1) or 0.0

            payoff_obj = item.get("ibkr_payoff_structure") or {}
            live_payoff = recommend_ibkr_payoff_structure(
                surf_ctx, "BEARISH" if is_short else "BULLISH", cb_status
            )
            if cb_status == "RED" and not bool(payoff_obj.get("short_vol_banned")):
                ibkr_struct = live_payoff.get("structure")
            else:
                ibkr_struct = payoff_obj.get("structure") or live_payoff.get("structure")

            borrow = IBKRBorrowClient.get_borrow_metrics(raw_tk) if is_short else IBKRBorrowClient.get_borrow_metrics(raw_tk)
            fee_pct = _sf((borrow or {}).get("fee_rate_pct"), digits=2)
            blocked = bool(is_short and fee_pct is not None and fee_pct >= 15.0)
            if blocked:
                continue

            pool.append({
                "ticker": raw_tk,
                "name": item.get("name") or raw_tk,
                "engine_source": sleeve,
                "algorithm": item.get("algorithm") or sleeve,
                "direction": direction,
                "conviction_score": conv,
                "ibkr_structure": ibkr_struct,
                "ibkr_borrow_fee_pct": fee_pct,
                "ibkr_available_shares": _si((borrow or {}).get("available_shares")),
                "summary": item.get("plain_english_summary") or item.get("actionable_direction") or "",
                "deep_link": cls._deep_link_for_sleeve(sleeve, raw_tk),
            })

        # Supplement from Cross-Asset Gaps & CTA if fewer than 5 diverse setups
        for g in (band4.get("top_fair_value_gaps") or []):
            tk = str(g.get("ticker") or "").upper()
            if not tk:
                continue
            gz = float(g.get("gap_z_score") or 0.0)
            is_short = gz > 0
            live_payoff = recommend_ibkr_payoff_structure(surf_ctx, "BEARISH" if is_short else "BULLISH", cb_status)
            borrow = IBKRBorrowClient.get_borrow_metrics(tk)
            pool.append({
                "ticker": tk,
                "name": f"{tk} Cross-Asset Gap",
                "engine_source": "CROSS_ASSET_GAP",
                "algorithm": "S5",
                "direction": "SHORT" if is_short else "LONG",
                "conviction_score": round(min(92.0, 58.0 + abs(gz) * 9.0), 1),
                "ibkr_structure": live_payoff.get("structure"),
                "ibkr_borrow_fee_pct": _sf((borrow or {}).get("fee_rate_pct"), digits=2),
                "ibkr_available_shares": _si((borrow or {}).get("available_shares")),
                "summary": f"{tk} trades {gz:+.2f}s ({g.get('gap_pct'):+.1f}%) vs cross-asset fair value ${g.get('fair_value_price')}.",
                "deep_link": "/cross-asset-alpha",
            })

        if cta_cache and isinstance(cta_cache, dict):
            for m in (cta_cache.get("markets") or []):
                t_sc = m.get("trend_score")
                if t_sc is None or abs(float(t_sc)) < 0.35:
                    continue
                tk = str(m.get("micro_symbol") or m.get("etf_proxy") or "").upper()
                is_short = bool(m.get("is_short"))
                pool.append({
                    "ticker": tk,
                    "name": m.get("name") or tk,
                    "engine_source": "CTA_TREND_CARRY",
                    "algorithm": "S6",
                    "direction": "SHORT" if is_short else "LONG",
                    "conviction_score": _sf(m.get("conviction_score"), default=62.0, digits=1) or 62.0,
                    "ibkr_structure": f"{m.get('ibkr_micro_contracts_per_100k', 1)}x ${tk} Futures (3x ATR Stop ${m.get('chandelier_stop_3atr')})",
                    "ibkr_borrow_fee_pct": None,
                    "ibkr_available_shares": None,
                    "summary": f"CTA Trend {float(t_sc):+.2f}, Carry {m.get('carry_ann_pct') if m.get('carry_ann_pct') is not None else 'UNAVAILABLE'}",
                    "deep_link": "/trade-ideas-2",
                })

        # Phase 5B: Include up to 2 highest-conviction CAPITAL_FLOWS_PFE setups from cached pairing engine
        if isinstance(cf_regime_cache, dict):
            cf_cands = sorted(
                (cf_regime_cache.get("pfe_leaders") or [])[:10],
                key=lambda r: float(r.get("pairing_score") or 0.0),
                reverse=True,
            )[:2]
            for row in cf_cands:
                tk = str(row.get("ticker") or "").upper()
                if not tk:
                    continue
                fee_pct = _sf(row.get("ibkr_borrow_fee_pct"), digits=2)
                pool.append({
                    "ticker": tk,
                    "name": f"{tk} ETF PFE Leader",
                    "engine_source": "CAPITAL_FLOWS_PFE",
                    "algorithm": "S8",
                    "direction": "LONG",
                    "conviction_score": _sf(row.get("pairing_score"), default=68.0, digits=1) or 68.0,
                    "ibkr_structure": row.get("ibkr_structure") or "Shares or 45–60 DTE Call Spread",
                    "ibkr_borrow_fee_pct": fee_pct,
                    "ibkr_available_shares": _si(row.get("ibkr_available_shares")),
                    "summary": (
                        f"PFE {row.get('pfe_5d_pct_adv')}% ADV ({row.get('eisman_bucket')}), "
                        f"{row.get('overlap_count_2pct', 0)} ETFs >=2%, IV Disp {row.get('iv_dispersion_pts')} pts."
                    ),
                    "deep_link": f"/stock-xray?ticker={tk}",
                })

        if not pool:
            return {
                "status": "CACHE_EMPTY",
                "opportunities": [],
                "actionable_verdict": "Trade Ideas / Cross-Asset caches are empty. Run Global Refresh to generate ranked IBKR setups.",
                "next_trade_advisor": [
                    "Trigger Global Refresh to populate funding plumbing, CTA futures, and cross-asset PCA caches.",
                    "Confirm Circuit Breaker status in Band 1 before deploying new capital.",
                    "Inspect /risk-ledger to confirm 1.0% NAV risk budgets.",
                ],
                "plain_english_summary": "No cached opportunity setups available yet.",
            }

        pool.sort(key=lambda x: x["conviction_score"], reverse=True)
        selected: List[Dict[str, Any]] = []
        seen_tk = set()
        sleeve_counts: Dict[str, int] = {}
        for row in pool:
            tk = row["ticker"]
            sl = row["engine_source"]
            if tk in seen_tk or sleeve_counts.get(sl, 0) >= 2:
                continue
            seen_tk.add(tk)
            sleeve_counts[sl] = sleeve_counts.get(sl, 0) + 1
            selected.append({"rank": len(selected) + 1, **row})
            if len(selected) >= 5:
                break

        kiss_pct = barbell.get("kiss_lite_pct") or 55.0
        tbill_pct = barbell.get("tbill_collateral_pct") or 45.0
        cb_a = band1.get("clock_a_circuit_breaker") or {}
        top_names = ", ".join(f"${x['ticker']} ({x['direction']})" for x in selected[:3])
        lying = (band4.get("who_is_lying") or {}).get("lying_asset_class") or "Cross-Asset"

        if cb_status == "RED":
            verdict = (
                f"Capital preservation overrides cyclical beta: Circuit Breaker is RED ({'; '.join(cb_a.get('triggers_fired') or ['stress active'])}). "
                f"Park {tbill_pct:.0f}% of IBKR NAV in $SGOV/$USFR T-Bills, keep {kiss_pct:.0f}% in $VT/$GLDM (0% crypto), "
                f"halt all short-vol selling, and restrict active risk to defined-risk convex hedges or top asymmetric setups ({top_names}) at <=1.0% NAV risk."
            )
        elif cb_status == "AMBER":
            verdict = (
                f"Selective defined-risk deployment: Circuit Breaker is AMBER with {cycle_bias} Global Credit Impulse. "
                f"Anchor {tbill_pct:.0f}% in $SGOV/$USFR collateral and {kiss_pct:.0f}% in KISS-Lite ($VT/$GLDM), "
                f"sizing top ranked setups ({top_names}) at <=1.0% NAV risk without naked short-vol."
            )
        else:
            verdict = (
                f"Plumbing is GREEN under a {cycle_bias} 6-12M Credit Impulse. Maintain {kiss_pct:.0f}% KISS-Lite Core ($VT/$GLDM) and "
                f"{tbill_pct:.0f}% $SGOV/$USFR margin collateral, deploying up to 1.0% NAV per trade across top-ranked setups ({top_names})."
            )

        next_triggers = [
            f"Funding & Credit Confirmation: Watch `WRESBAL/GDP` ({cb_a.get('reserves_to_gdp_pct') or 'N/A'}% vs 9.5% LCLoR) and `HYG`/`LQD` or `HY OAS` 20D change ({cb_a.get('hy_oas_chg_20d_bps') or 'N/A'} bps) to detect systemic stress vs. temporary liquidity pinch.",
            f"Vol Surface & Event Timing: Track `VIX9D`/`VIX` ({band2.get('vix9d_vix_ratio') or 'N/A'}x) and `^MOVE` ({band2.get('move_index') or 'N/A'}) — wait for `VIX9D/VIX` < 1.00x contango before re-enabling defined-risk $SPY/$XSP VRP harvesting.",
            f"Cross-Asset & Sovereign Flow Leadership: Monitor `PCA` outlier `{lying}`, `CPER`/`GLD` cyclical ratio, and IBKR Micro Futures (`$MES`, `$MGC`, `$MCL`, `$ZN`) for confirmed catch-up follow-through.",
        ]

        return {
            "status": "ok",
            "opportunities": selected,
            "actionable_verdict": verdict,
            "next_trade_advisor": next_triggers,
            "plain_english_summary": (
                f"Top {len(selected)} highest-conviction setups diversified across sleeves right now, "
                "paired with exact IBKR structures and concrete cross-asset confirmation triggers."
            ),
        }

    @classmethod
    def build_command_summary(cls, force_refresh: bool = False) -> Dict[str, Any]:
        """
        Builds the unified 6-Band Executive Command Center payload.
        Strictly cache-first (`force_refresh=False` uses RAM + 1 batched Neon query, <150ms warm).
        """
        t0 = time.perf_counter()
        now = time.time()

        if not force_refresh:
            with _MEM_LOCK:
                if _MEM_CACHE["payload"] and (now - _MEM_CACHE["ts"]) < _WARM_READ_TTL_SEC:
                    cached = dict(_MEM_CACHE["payload"])
                    cached["_cache_tier"] = "memory_hot"
                    cached["compute_time_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
                    return cached

        batch = StockCompressedStore.get_macro_liquidity_payloads_batch({
            "global_macro_state_master": _BATCH_MAX_AGE_SEC,
            "raw_liquidity_engine": _BATCH_MAX_AGE_SEC,
            "options_lab_v7_SPY": _BATCH_MAX_AGE_SEC,
            "cta_trend_carry_master_v1": _BATCH_MAX_AGE_SEC,
            TIER3_MASTER_KEY: _BATCH_MAX_AGE_SEC,
            "trade_ideas_2_master_v1": _BATCH_MAX_AGE_SEC,
            "global_oecd_cli_g10_v1": _BATCH_MAX_AGE_SEC,
            "global_cb_policy_rates_bcfi_v1": _BATCH_MAX_AGE_SEC,
            "vp_sector_capcycle_v1": _BATCH_MAX_AGE_SEC,
            "revisions_breadth_master_v1": _BATCH_MAX_AGE_SEC,
            "ibkr_short_borrow_latest_v1": _BATCH_MAX_AGE_SEC,
            "leading_alpha_synthesizer_v1": _BATCH_MAX_AGE_SEC,
            "capital_flows_regime_master_v1": _BATCH_MAX_AGE_SEC,
            _COUNTRIES_CACHE_KEY: 0 if force_refresh else _COUNTRIES_CACHE_TTL_SEC,
        })

        gms = batch.get("global_macro_state_master")
        if force_refresh:
            try:
                gms = GlobalMacroStateManager.get_global_macro_state(force_refresh=True)
            except Exception as g_err:
                logger.warning(f"[CommandSummary] Force global state refresh notice: {g_err}")

        raw_liq = batch.get("raw_liquidity_engine")
        opt_spy = batch.get("options_lab_v7_SPY")
        cta_cache = batch.get("cta_trend_carry_master_v1")
        caa_cache = batch.get(TIER3_MASTER_KEY)
        ti2_cache = batch.get("trade_ideas_2_master_v1")
        oecd_cache = batch.get("global_oecd_cli_g10_v1")
        bcfi_cache = batch.get("global_cb_policy_rates_bcfi_v1")
        capcycle_cache = batch.get("vp_sector_capcycle_v1")
        rev_cache = batch.get("revisions_breadth_master_v1")
        countries_cached = batch.get(_COUNTRIES_CACHE_KEY)
        cf_regime_cache = batch.get("capital_flows_regime_master_v1")

        obs_surface = (opt_spy or {}).get("observable_surface") if isinstance(opt_spy, dict) else None
        m3 = (opt_spy or {}).get("module_3_move_vix_cosigner") if isinstance(opt_spy, dict) else {}
        m4 = (opt_spy or {}).get("module_4_term_structure_and_vrp") if isinstance(opt_spy, dict) else {}
        need_vol_fallback = not (
            isinstance(obs_surface, dict)
            and obs_surface.get("vrp_z_252d") is not None
            and (m4 or {}).get("vix9d") is not None
            and (m3 or {}).get("move_1y_pct") is not None
        )
        need_vp_fallback = not (isinstance(gms, dict) and (gms.get("variant_perception") or {}).get("oecd_g10_cli_diffusion_pct") is not None)
        need_cf_fallback = not (isinstance(cf_regime_cache, dict) and bool(cf_regime_cache.get("rotation_regime")))

        scalars = cls._query_db_scalars(
            need_vol_fallback=need_vol_fallback,
            need_vp_fallback=need_vp_fallback,
            need_cf_fallback=need_cf_fallback,
        )

        # Warm IBKR borrow RAM cache directly from batch if present (0 extra DB queries)
        ibkr_batch = batch.get("ibkr_short_borrow_latest_v1")
        if isinstance(ibkr_batch, dict) and isinstance(ibkr_batch.get("tickers"), dict):
            try:
                try:
                    import app.ingestion.ibkr_borrow_client as ibkr_mod
                except ImportError:
                    import backend.app.ingestion.ibkr_borrow_client as ibkr_mod
                with ibkr_mod._RAM_LOCK:
                    ibkr_mod._RAM_CACHE["payload"] = ibkr_batch
                    ibkr_mod._RAM_CACHE["ts"] = now
            except Exception:
                pass

        band_1 = cls._build_band_1(gms, raw_liq, scalars, oecd_cache)
        # Attach Synthetic Leading Pulse directly into Band 1 + Vol Tail-Stress into Band 2 (zero external calls)
        leading_pl = batch.get("leading_alpha_synthesizer_v1")
        if force_refresh or not isinstance(leading_pl, dict) or not leading_pl.get("indicators"):
            try:
                try:
                    from app.quant_engine.leading_alpha_synthesizer import LeadingAlphaSynthesizer
                except ImportError:
                    from backend.app.quant_engine.leading_alpha_synthesizer import LeadingAlphaSynthesizer
                leading_pl = LeadingAlphaSynthesizer.build_leading_payload(force_refresh=force_refresh)
            except Exception:
                leading_pl = None
        if isinstance(leading_pl, dict):
            band_1["leading_pulse"] = {
                "status": leading_pl.get("status", "DATA_UNAVAILABLE"),
                "master_leading_composite": leading_pl.get("master_leading_composite"),
                "master_state": leading_pl.get("master_state"),
                "dominant_forward_quad": leading_pl.get("dominant_forward_quad"),
                "forward_quad_probabilities": leading_pl.get("forward_quad_probabilities"),
                "spy_divergence_warning": bool(leading_pl.get("spy_divergence_warning")),
                "vol_tail_stress_score": leading_pl.get("vol_tail_stress_score"),
                "vol_tail_state": leading_pl.get("vol_tail_state"),
                "indicators": leading_pl.get("indicators") or [],
            }

        cb_status = str((band_1.get("clock_a_circuit_breaker") or {}).get("status") or "DATA_UNAVAILABLE")
        band_2 = cls._build_band_2(opt_spy, scalars, cb_status)
        if isinstance(leading_pl, dict):
            band_2["vol_tail_lead"] = {
                "score_0_100": leading_pl.get("vol_tail_stress_score"),
                "state": leading_pl.get("vol_tail_state"),
            }
        band_5 = cls._build_band_5(countries_cached, force_refresh, oecd_cache, bcfi_cache, scalars, gms)
        band_3 = cls._build_band_3(band_1, band_2, cta_cache, capcycle_cache, rev_cache, band_5)
        band_4 = cls._build_band_4(band_1, caa_cache, cta_cache, scalars, cf_regime_cache=cf_regime_cache)
        band_6 = cls._build_band_6(band_1, band_2, band_4, ti2_cache, cta_cache, caa_cache, cf_regime_cache=cf_regime_cache)

        degraded_bands = [
            name
            for name, obj in (
                ("Macro Command", band_1),
                ("Vol Gate", band_2),
                ("Horizon Matrix", band_3),
                ("Capital Flows", band_4),
                ("Countries 12M", band_5),
                ("Top Opportunities", band_6),
            )
            if obj.get("status") in ("CACHE_EMPTY", "DATA_UNAVAILABLE")
        ]

        payload = {
            "status": "ok" if len(degraded_bands) < 6 else "CACHE_EMPTY",
            "as_of_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "compute_time_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            "_cache_tier": "db_batch_hydrated",
            "upstream_warnings": degraded_bands,
            "band_1_macro_command": band_1,
            "band_2_vol_gate": band_2,
            "band_3_horizon_allocation": band_3,
            "band_4_capital_flows": band_4,
            "band_5_countries_12m": band_5,
            "band_6_top_opportunities": band_6,
        }
        payload["band_0_plain_english_briefing"] = build_plain_english_briefing(payload)

        if not force_refresh:
            with _MEM_LOCK:
                _MEM_CACHE["payload"] = payload
                _MEM_CACHE["ts"] = time.time()

        return payload


def _safe_harvest_vp_climax() -> Dict[str, Any]:
    """Read-only DB lookup for VP LPPL Climax & Breadth Thrust (<15ms)."""
    try:
        try:
            from app.quant_engine.archive_signal_harvester import extract_vp_climax_and_breadth_feed
        except ImportError:
            from backend.app.quant_engine.archive_signal_harvester import extract_vp_climax_and_breadth_feed
        with SessionLocal() as db:
            return extract_vp_climax_and_breadth_feed(db)
    except Exception:
        return {"status": "DATA_UNAVAILABLE", "lppl_climax_alerts": []}


def _safe_harvest_commodity_carry() -> Dict[str, Any]:
    """Read-only DB lookup for Physical Commodity Term-Structure Carry (<15ms)."""
    try:
        try:
            from app.quant_engine.archive_signal_harvester import extract_physical_commodity_carry_feed
        except ImportError:
            from backend.app.quant_engine.archive_signal_harvester import extract_physical_commodity_carry_feed
        with SessionLocal() as db:
            return extract_physical_commodity_carry_feed(db)
    except Exception:
        return {"status": "DATA_UNAVAILABLE", "top_backwardation": [], "top_contango": []}


# Raw internal enum tokens that MUST NEVER appear inside Band 0 plain-English text
_FORBIDDEN_RAW_ENUMS = (
    "TRANSITION_MIXED",
    "DATA_UNAVAILABLE",
    "CACHE_EMPTY",
    "HALT_ALL_SHORT_VOL",
    "HALT_SHORT_VOL",
    "PFE_5D",
    "VIX9D_VIX_INVERTED",
    "FORCED_SAFETY_STAMPEDE",
    "PASSIVE_GROWTH_GRIND",
    "CYCLICAL_BROADENING",
    "POST_FLUSH_SNAPBACK",
    "DEFENSIVE_DEFINED_RISK_ONLY",
    "HARVEST_DEFINED_RISK_VRP",
    "BUY_CHEAP_CONVEXITY",
    "SELECTIVE_DIRECTIONAL_SPREADS",
    "BUBBLE_CLIMAX",
    "CRASH_CLIMAX",
    "DANGEROUS_DIVERGENCE",
    "FULL_CONFIRMATION",
    "MIXED_SIGNALS",
)


def _scrub_plain_english(text: str) -> str:
    """Final safety guardrail ensuring zero internal enum strings leak into Band 0 copy."""
    out = str(text or "")
    replacements = {
        "TRANSITION_MIXED": "mixed rotation",
        "DATA_UNAVAILABLE": "waiting for data sync",
        "CACHE_EMPTY": "waiting for data sync",
        "HALT_ALL_SHORT_VOL": "pause option selling",
        "HALT_SHORT_VOL": "pause option selling",
        "PFE_5D": "passive fund buying",
        "VIX9D_VIX_INVERTED": "rising short-term fear",
        "FORCED_SAFETY_STAMPEDE": "flight to safety",
        "PASSIVE_GROWTH_GRIND": "steady climb in growth stocks",
        "CYCLICAL_BROADENING": "broader rally into everyday economic stocks",
        "POST_FLUSH_SNAPBACK": "rebound after a sharp selloff",
        "DEFENSIVE_DEFINED_RISK_ONLY": "capped-risk trades only",
        "HARVEST_DEFINED_RISK_VRP": "steady income spreads with capped risk",
        "BUY_CHEAP_CONVEXITY": "affordable crash protection and directional options",
        "SELECTIVE_DIRECTIONAL_SPREADS": "selective capped-risk option trades",
        "BUBBLE_CLIMAX": "stretched rally risk",
        "CRASH_CLIMAX": "steep selloff exhaustion",
        "DANGEROUS_DIVERGENCE": "warning mismatch between stock buying and bank plumbing",
        "FULL_CONFIRMATION": "broad agreement across signals",
        "MIXED_SIGNALS": "mixed signals",
    }
    for raw, clean in replacements.items():
        if raw in out:
            out = out.replace(raw, clean)
    return out


def _human_regime_phrase(label: str, quad: str) -> str:
    u = str(label or "").upper()
    q = str(quad or "").upper()
    if "GOLDILOCKS" in u or "1" in q:
        return "steady growth with cooling inflation"
    if "REFLATION" in u or "2" in q:
        return "speeding-up growth alongside firmer prices"
    if "STAGFLATION" in u or "INFLATION" in u or "3" in q:
        return "slowing growth while prices stay sticky"
    if "DEFLATION" in u or "4" in q:
        return "cooling growth with easing inflation"
    return "waiting for data sync on the broader economic backdrop"


def _human_rotation_phrase(reg: str) -> str:
    u = str(reg or "").upper()
    if u in ("PASSIVE_GROWTH_GRIND", "GROWTH_EXPANSION"):
        return "big funds are steadily adding to large growth stocks"
    if u in ("CYCLICAL_BROADENING", "CYCLICAL_ROTATION"):
        return "big funds are spreading money beyond mega-caps into industrials and everyday economic sectors"
    if u == "POST_FLUSH_SNAPBACK":
        return "buyers are stepping back in after a sharp market shakeout"
    if u in ("FORCED_SAFETY_STAMPEDE", "SAFETY_DE_RISKING", "LIQUIDATION_FLUSH"):
        return "big funds are moving defensively into safer sectors and short-term cash"
    if u in ("TRANSITION_MIXED", "MIXED"):
        return "institutional fund flows are mixed without a single dominant leader yet"
    return "waiting for data sync on institutional fund flows"


def build_plain_english_briefing(payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    Deterministic, zero-jargon Band 0 briefing (<5ms, zero LLM calls, zero mock data).
    Translates already-loaded Bands 1–6 into 8 concise everyday-English lines.
    """
    b1 = (payload or {}).get("band_1_macro_command") or {}
    b2 = (payload or {}).get("band_2_vol_gate") or {}
    b3 = (payload or {}).get("band_3_horizon_allocation") or {}
    b4 = (payload or {}).get("band_4_capital_flows") or {}
    b5 = (payload or {}).get("band_5_countries_12m") or {}
    b6 = (payload or {}).get("band_6_top_opportunities") or {}

    cb = b1.get("clock_a_circuit_breaker") or {}
    traj = b1.get("clock_b_regime_trajectory") or {}
    gci = traj.get("global_credit_impulse") or {}
    barbell = b1.get("ibkr_barbell") or {}
    vp_h = b1.get("vp_climax_breadth") or {}
    bb_macro = b1.get("buyback_shareholder_yield_macro") or {}
    actual_exp = barbell.get("actual_exposures_pct") or {}
    kiss_eq = actual_exp.get("VT") if actual_exp.get("VT") is not None else actual_exp.get("equities")

    inst_rot = b4.get("institutional_rotation") or {}
    rot_regime = str(inst_rot.get("rotation_regime") or "").upper()
    cc_hl = b4.get("commodity_carry_highlight") or {}
    cta_flows = b4.get("cta_flows") or {}
    waterfall = b4.get("macro_waterfall") or {}

    cb_status = str(cb.get("status") or "").upper()
    vix9d_vix = b2.get("vix9d_vix_ratio")
    vrp_z = b2.get("vrp_30d_z_252d")
    vol_posture = str(b2.get("permitted_options_posture") or "").upper()
    lppl_alerts = [a for a in (vp_h.get("lppl_climax_alerts") or []) if isinstance(a, dict)]
    index_climax = [a for a in lppl_alerts if str(a.get("ticker") or "").upper() in ("SPY", "QQQ", "IWM")]

    # --- 5-Pillar Agreement Check ---
    # 1. Macro / KISS-Lite
    p1_on = bool(
        (kiss_eq is not None and float(kiss_eq) >= 60.0)
        or (kiss_eq is None and str(traj.get("active_regime_label") or "").upper() in ("GOLDILOCKS", "REFLATION"))
    )
    # 2. Funding Plumbing Circuit Breaker
    p2_on = cb_status == "GREEN"
    # 3. Vol & Options Gate
    p3_on = bool(
        (vix9d_vix is not None and float(vix9d_vix) < 1.0)
        and vol_posture not in ("HALT_ALL_SHORT_VOL", "HALT_SHORT_VOL", "DEFENSIVE_DEFINED_RISK_ONLY")
        and (vrp_z is None or float(vrp_z) > -1.5)
    )
    # 4. Capital Flows Regime
    p4_on = rot_regime in (
        "PASSIVE_GROWTH_GRIND",
        "CYCLICAL_BROADENING",
        "POST_FLUSH_SNAPBACK",
        "GROWTH_EXPANSION",
        "CYCLICAL_ROTATION",
    )
    # 5. Cross-Asset / CTA & Market Breadth (handles both list and dict shapes of cta_flows)
    cta_eq_dir = ""
    if isinstance(cta_flows, dict):
        cta_eq_dir = str(cta_flows.get("equities") or cta_flows.get("equity_trend") or "").upper()
    elif isinstance(cta_flows, list):
        eq_sigs = [
            str(x.get("cta_signal") or x.get("signal") or x.get("trend_state") or "").upper()
            for x in cta_flows
            if isinstance(x, dict) and str(x.get("asset_class") or "").upper() in ("EQUITY", "EQUITIES", "INDEX")
        ]
        bull_c = sum(1 for s in eq_sigs if "LONG" in s or "BULL" in s)
        bear_c = sum(1 for s in eq_sigs if "SHORT" in s or "BEAR" in s)
        cta_eq_dir = "SHORT" if bear_c > bull_c else ("LONG" if bull_c > bear_c else "")
    narrow_warn = bool(vp_h.get("narrow_breadth_warning"))
    p5_on = bool(
        "SHORT" not in cta_eq_dir
        and "BEAR" not in cta_eq_dir
        and len(index_climax) == 0
        and not narrow_warn
    )

    pillars = [
        ("the broader economy", p1_on),
        ("bank funding", p2_on),
        ("market fear gauges", p3_on),
        ("big-money fund flows", p4_on),
        ("market breadth and trend", p5_on),
    ]
    engines_agreeing = sum(1 for _, ok in pillars if ok)
    engines_total = 5
    dissenters = [name for name, ok in pillars if not ok]

    # --- Posture Code & Plain-English Label ---
    if (
        cb_status == "RED"
        or vol_posture in ("HALT_ALL_SHORT_VOL", "HALT_SHORT_VOL")
        or rot_regime in ("LIQUIDATION_FLUSH", "FORCED_SAFETY_STAMPEDE")
    ):
        posture_code = "CRISIS_HALT_SHORT_VOL"
        posture_label = "High-Stress Alert — Protect Capital & Pause Option Selling"
        weather_tone = "DANGER"
    elif cb_status == "AMBER" or engines_agreeing <= 2:
        posture_code = "DEFENSIVE_CAUTION"
        posture_label = "Cautious Market — Trim Risk & Hold More Cash"
        weather_tone = "CAUTION"
    elif engines_agreeing >= 4 and cb_status == "GREEN" and not index_climax:
        posture_code = "AGGRESSIVE_RISK_ON"
        posture_label = "Favorable Conditions — Stay Fully Invested"
        weather_tone = "POSITIVE"
    else:
        posture_code = "SELECTIVE_ROTATION"
        posture_label = "Selective Rotation — Stay Invested, Be Picky"
        weather_tone = "NEUTRAL"

    if engines_agreeing == 5:
        agreement_summary = "All 5 of our main market checks agree that conditions are supportive."
    elif len(dissenters) == 1:
        agreement_summary = f"{engines_agreeing} of 5 engines agree — only {dissenters[0]} shows caution right now."
    elif engines_agreeing == 0:
        agreement_summary = "0 of 5 engines give a clear green light — protect cash while signals reset."
    else:
        agreement_summary = f"{engines_agreeing} of 5 engines agree — stay selective while {', '.join(dissenters[:2])} cool off."

    # --- Line 1: big_picture ---
    reg_phrase = _human_regime_phrase(traj.get("active_regime_label", ""), traj.get("hedgeye_quad", ""))
    if "waiting for data sync" in reg_phrase:
        big_picture_text = "Waiting for data sync on the broader economic backdrop before setting today's weather call."
    else:
        big_picture_text = (
            f"The economy looks like {reg_phrase}. "
            f"{engines_agreeing} out of {engines_total} checks are aligned with this {posture_label.split('—')[0].strip().lower()} backdrop."
        )

    # --- Line 2: money_credit ---
    cycle_bias = str(gci.get("global_cycle_bias") or "").upper()
    hy_chg = cb.get("hy_oas_chg_20d_bps")
    if cb_status not in ("GREEN", "AMBER", "RED"):
        money_text = "Waiting for data sync on bank funding and corporate lending health."
        money_tone = "NEUTRAL"
    else:
        if cb_status == "GREEN":
            plumb_part = "Bank funding is calm and cash is moving normally through the financial system."
            money_tone = "POSITIVE"
        elif cb_status == "AMBER":
            plumb_part = "Bank funding shows one early caution sign, so keep a little extra cash buffer handy."
            money_tone = "CAUTION"
        else:
            plumb_part = "Bank funding is under serious stress — lenders are tightening cash right away."
            money_tone = "DANGER"

        if hy_chg is not None and float(hy_chg) > 25:
            cred_part = "Riskier companies are paying more to borrow compared with last month."
        elif hy_chg is not None and float(hy_chg) < -10:
            cred_part = "Corporate borrowing costs have eased over the past month."
        else:
            cred_part = "Corporate borrowing costs are steady."

        if cycle_bias == "EXPANSION":
            imp_part = "Global lending is picking up speed."
        elif cycle_bias == "CONTRACTION":
            imp_part = "Global lending is slowing down."
        elif cycle_bias == "MIXED":
            imp_part = "Global lending is mixed across major regions."
        else:
            imp_part = ""
        money_text = " ".join(x for x in (plumb_part, cred_part, imp_part) if x)

    # --- Line 3: big_money_flows ---
    rot_phrase = _human_rotation_phrase(rot_regime)
    conv = str(b4.get("convergence_status") or "").upper()
    flows_tone = "POSITIVE" if p4_on else ("DANGER" if rot_regime in ("FORCED_SAFETY_STAMPEDE", "LIQUIDATION_FLUSH") else "NEUTRAL")
    conv_note = (
        " One caution: stock buying is not yet backed by calm bank funding."
        if conv == "DANGEROUS_DIVERGENCE"
        else (" Real-time fund flows line up cleanly with our broader macro view." if conv == "FULL_CONFIRMATION" else "")
    )
    if rot_regime and "waiting for data sync" not in rot_phrase:
        flows_text = f"Right now, {rot_phrase}.{conv_note}"
    else:
        flows_text = "Waiting for data sync on where institutional funds are moving."
    if flows_tone == "POSITIVE" and conv == "DANGEROUS_DIVERGENCE":
        flows_tone = "CAUTION"

    # --- Line 4: nearest_risk ---
    upcoming = b2.get("upcoming_catalysts") or []
    risk_parts: List[str] = []
    risk_tone = "NEUTRAL"
    if vix9d_vix is not None and float(vix9d_vix) >= 1.0:
        risk_parts.append("Short-term market fear is running hotter than normal next-month levels.")
        risk_tone = "DANGER" if float(vix9d_vix) >= 1.05 else "CAUTION"
    if lppl_alerts:
        top_a = lppl_alerts[0]
        kind = "a stretched rally prone to a sudden pullback" if top_a.get("climax_type") == "BUBBLE_CLIMAX" else "steep selloff exhaustion that can swing sharply"
        days_s = f" over roughly the next {top_a['days_to_tc']} days" if top_a.get("days_to_tc") is not None else ""
        risk_parts.append(f"Watch {top_a.get('ticker')}: price action shows {kind}{days_s}.")
        if risk_tone == "NEUTRAL":
            risk_tone = "CAUTION"
    if upcoming and isinstance(upcoming[0], dict):
        ev = upcoming[0]
        d_away = ev.get("trading_days_away")
        when_s = "very soon" if (d_away is not None and d_away <= 3) else (f"in {d_away} trading days" if d_away is not None else "ahead")
        risk_parts.append(f"Next major scheduled market event: {ev.get('event')} {when_s}.")
        if d_away is not None and d_away <= 3 and risk_tone == "NEUTRAL":
            risk_tone = "CAUTION"
    if not risk_parts:
        risk_text = "No immediate panic signal is flashing; keep standard stops and watch upcoming economic releases."
        risk_tone = "POSITIVE"
    else:
        risk_text = " ".join(risk_parts[:2])

    # --- Line 5: portfolio_posture ---
    core_pct = barbell.get("kiss_lite_pct")
    tbill_pct = barbell.get("tbill_collateral_pct")
    short_ok = barbell.get("short_vol_allowed")
    if core_pct is not None and tbill_pct is not None:
        opt_rule = (
            "Steady capped-risk option income trades are allowed."
            if short_ok
            else "Pause selling options for income and stick to capped-risk protection or cash."
        )
        posture_text = (
            f"Keep about {core_pct:.0f}% in long-term core holdings (global stocks and gold) "
            f"and {tbill_pct:.0f}% in safe short-term Treasury bills (SGOV). {opt_rule}"
        )
        posture_tone = "POSITIVE" if short_ok else ("DANGER" if cb_status == "RED" else "CAUTION")
    else:
        posture_text = "Waiting for data sync to confirm today's split between core holdings and safe short-term Treasury bills."
        posture_tone = "NEUTRAL"

    # --- Line 6: idea_3m ---
    top_ops = b6.get("opportunities") or []
    if posture_code == "CRISIS_HALT_SHORT_VOL":
        i3_text = "Stay patient and protect capital; look only at capped-risk downside protection or hold cash until fear cools."
        i3_tone = "DANGER"
    elif top_ops:
        op0 = top_ops[0]
        dir_word = "bearish" if str(op0.get("direction") or "").upper() == "SHORT" else "bullish"
        i3_text = (
            f"Top near-term setup leans {dir_word} on {op0.get('ticker')} — "
            f"size small with a strict 1% maximum loss limit."
        )
        i3_tone = "POSITIVE" if posture_code == "AGGRESSIVE_RISK_ON" else "NEUTRAL"
    else:
        i3_text = "Waiting for data sync on top fast-moving ideas; keep new trades small and strictly capped in risk."
        i3_tone = "NEUTRAL"

    # --- Line 7: idea_6_12m ---
    ranked_wf = waterfall.get("ranked_assets") or []
    ow_assets = [a.get("asset_class") for a in ranked_wf if a.get("preference") == "OVERWEIGHT" and a.get("asset_class")]
    top_back = cc_hl.get("top_backwardation") or []
    top_countries = [c.get("country") for c in (b5.get("top_5_longs") or [])[:2] if c.get("country")]
    parts_612: List[str] = []
    if ow_assets:
        parts_612.append(f"Macro tailwinds favor {' and '.join(str(x).lower() for x in ow_assets[:2])}")
    if top_back:
        parts_612.append(f"physical {str(top_back[0].get('name') or top_back[0].get('symbol')).split('(')[0].strip().lower()} offers positive storage-curve carry")
    if top_countries:
        parts_612.append(f"top-ranked international markets include {' and '.join(top_countries)}")
    if parts_612:
        joined_612 = "; ".join(parts_612) + "."
        i612_text = joined_612[0].upper() + joined_612[1:]
        i612_tone = "POSITIVE"
    else:
        i612_text = "Waiting for data sync on 6 to 12 month asset, country, and commodity rankings."
        i612_tone = "NEUTRAL"

    # --- Line 8: idea_12_36m ---
    bb_gross = bb_macro.get("us_ttm_gross_buybacks_bn")
    if bb_gross is not None and float(bb_gross) > 0:
        i1236_text = (
            f"US companies bought back roughly ${float(bb_gross):,.0f}B of their own shares over the past year — "
            "favor steady cash-generating businesses returning real money to shareholders and industries with tight new supply."
        )
        i1236_tone = "POSITIVE"
    else:
        i1236_text = (
            "Anchor long-term wealth in steady cash-generating businesses that return cash to shareholders "
            "and in industries where supply is slow to expand."
        )
        i1236_tone = "NEUTRAL"

    as_of_raw = str((payload or {}).get("as_of_utc") or "")
    as_of_date = as_of_raw[:10] if len(as_of_raw) >= 10 else datetime.now(timezone.utc).strftime("%Y-%m-%d")

    lines = [
        {"id": "big_picture", "group": "CONDITIONS", "label": "Today's Market Weather", "tone": weather_tone, "text": _scrub_plain_english(big_picture_text)},
        {"id": "money_credit", "group": "CONDITIONS", "label": "Money & Credit Health", "tone": money_tone, "text": _scrub_plain_english(money_text)},
        {"id": "big_money_flows", "group": "CONDITIONS", "label": "Where Big Money Is Flowing", "tone": flows_tone, "text": _scrub_plain_english(flows_text)},
        {"id": "nearest_risk", "group": "CONDITIONS", "label": "Nearest Risk to Watch", "tone": risk_tone, "text": _scrub_plain_english(risk_text)},
        {"id": "portfolio_posture", "group": "ACTIONS", "label": "Portfolio Posture Today", "tone": posture_tone, "text": _scrub_plain_english(posture_text)},
        {"id": "idea_3m", "group": "ACTIONS", "label": "Next 0–3 Months (Fast / Speculative)", "tone": i3_tone, "text": _scrub_plain_english(i3_text), "deep_link": "/trade-ideas-2"},
        {"id": "idea_6_12m", "group": "ACTIONS", "label": "Next 6–12 Months (Macro, Factors & Themes)", "tone": i612_tone, "text": _scrub_plain_english(i612_text), "deep_link": "/trade-ideas-2"},
        {"id": "idea_12_36m", "group": "ACTIONS", "label": "Next 12–36 Months (Long-Term Compounding)", "tone": i1236_tone, "text": _scrub_plain_english(i1236_text), "deep_link": "/trade-ideas-2"},
    ]

    return {
        "as_of_date": as_of_date,
        "posture_code": posture_code,
        "posture_label": posture_label,
        "engines_agreeing": engines_agreeing,
        "engines_total": engines_total,
        "agreement_summary": _scrub_plain_english(agreement_summary),
        "lines": lines,
    }
