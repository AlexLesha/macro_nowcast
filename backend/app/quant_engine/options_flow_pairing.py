"""
backend/app/quant_engine/options_flow_pairing.py
================================================
Phase 5B: Options-to-Flow Pairing, 4-State Capital Flows Rotation Classifier,
Single-Stock IV Dispersion & IBKR Borrow-Gated Conviction Engine.

Reuses `options_dual_clock.py` directly (zero duplicated Black-Scholes math),
reads Phase 5A `CapitalFlowSnapshot` / `EtfDailyFlow` / `EtfConstituentWeight`,
and enforces zero mock fallbacks with explicit `DATA_UNAVAILABLE` reporting.
"""

from __future__ import annotations

import json
import logging
import math
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import yfinance as yf
from sqlalchemy import func
from sqlalchemy.orm import Session

try:
    from app.db import SessionLocal
    from app.db.historical_policy import compute_semantic_hash
    from app.db.stock_compressed_store import StockCompressedStore
    from app.ingestion.ibkr_borrow_client import IBKRBorrowClient
    from app.ingestion.institutional_etf_client import InstitutionalEtfClient
    from app.models.db_models import (
        CapitalFlowSnapshot,
        EtfConstituentWeight,
        EtfDailyFlow,
        EtfOptionsPairingHistory,
        GicsIndustry,
        MacroSeries,
        OptionsVolHistory,
    )
    from app.quant_engine.capital_flows_rotation_engine import (
        CapitalFlowsRotationEngine,
    )
    from app.quant_engine.options_dual_clock import (
        _extract_true_25d_skew_and_atm,
        _is_us_market_open,
        compute_spot_vol_correlation_20d,
        get_latest_vol_history_row,
        get_or_compute_dual_clock,
    )
except ImportError:
    from backend.app.db import SessionLocal
    from backend.app.db.historical_policy import compute_semantic_hash
    from backend.app.db.stock_compressed_store import StockCompressedStore
    from backend.app.ingestion.ibkr_borrow_client import IBKRBorrowClient
    from backend.app.ingestion.institutional_etf_client import InstitutionalEtfClient
    from backend.app.models.db_models import (
        CapitalFlowSnapshot,
        EtfConstituentWeight,
        EtfDailyFlow,
        EtfOptionsPairingHistory,
        GicsIndustry,
        MacroSeries,
        OptionsVolHistory,
    )
    from backend.app.quant_engine.capital_flows_rotation_engine import (
        CapitalFlowsRotationEngine,
    )
    from backend.app.quant_engine.options_dual_clock import (
        _extract_true_25d_skew_and_atm,
        _is_us_market_open,
        compute_spot_vol_correlation_20d,
        get_latest_vol_history_row,
        get_or_compute_dual_clock,
    )

logger = logging.getLogger("macropulse.options_flow_pairing")

_ETF_PAIRING_CACHE_KEY = "etf_options_pairing_v1"
_STOCK_PAIRING_CACHE_KEY = "stock_options_pairing_v1"
_REGIME_MASTER_CACHE_KEY = "capital_flows_regime_master_v1"
_SPY_RSP_CACHE_KEY = "cf_spy_rsp_50dma_v1"


def _sf(v: Any, digits: int = 2) -> Optional[float]:
    if v is None:
        return None
    try:
        fv = float(v)
        if math.isnan(fv) or math.isinf(fv):
            return None
        return round(fv, digits)
    except (TypeError, ValueError):
        return None


def _ttl_seconds(market_ttl: int, off_hours_ttl: int = 12 * 3600) -> int:
    try:
        return market_ttl if _is_us_market_open(datetime.now(timezone.utc)) else off_hours_ttl
    except Exception:
        return off_hours_ttl


def _get_live_risk_free_rate(db: Session) -> Optional[float]:
    """Reads live 3M Treasury / Fed Funds rate from DB `macro_series` (zero hardcoded fallback)."""
    for sid in ("DGS3MO", "DFF"):
        try:
            row = (
                db.query(MacroSeries.value)
                .filter(MacroSeries.series_id == sid, MacroSeries.value.isnot(None))
                .order_by(MacroSeries.date.desc())
                .first()
            )
            if row and row[0] is not None:
                val = float(row[0])
                if not math.isnan(val) and not math.isinf(val):
                    return round(val / 100.0, 6) if val > 0.5 else round(val, 6)
        except Exception:
            continue
    return None


def _get_pairing_etfs_from_db(db: Session) -> List[str]:
    """Loads core pairing ETFs (`is_pairing_etf == True`) from `etf_universe_registry`."""
    universe = InstitutionalEtfClient.get_universe(db)
    tks = [tk for tk, meta in universe.items() if meta.get("is_pairing_etf")]
    return sorted(tks) if tks else sorted(universe.keys())[:14]


def _load_sector_to_etf_map(db: Session) -> Dict[str, str]:
    """Builds lowercase sector/industry -> primary ETF mapping strictly from DB."""
    mapping: Dict[str, str] = {}
    try:
        for r in db.query(GicsIndustry.sector_name, GicsIndustry.industry_name, GicsIndustry.benchmark_etf).all():
            if not r.benchmark_etf:
                continue
            etf = str(r.benchmark_etf).upper()
            if r.sector_name:
                mapping.setdefault(r.sector_name.strip().lower(), etf)
            if r.industry_name:
                mapping.setdefault(r.industry_name.strip().lower(), etf)
    except Exception:
        pass
    try:
        universe = InstitutionalEtfClient.get_universe(db)
        for tk, meta in universe.items():
            sec = meta.get("primary_gics_sector")
            if sec:
                mapping[str(sec).strip().lower()] = tk
    except Exception:
        pass
    return mapping


def _resolve_primary_sector_etf(
    sector: Optional[str],
    industry: Optional[str],
    db: Optional[Session] = None,
    sector_etf_map: Optional[Dict[str, str]] = None,
) -> str:
    smap = sector_etf_map
    if smap is None:
        if db is not None:
            smap = _load_sector_to_etf_map(db)
        else:
            try:
                with SessionLocal() as session:
                    smap = _load_sector_to_etf_map(session)
            except Exception:
                smap = {}

    ind_l = (industry or "").strip().lower()
    if ind_l and ind_l in smap:
        return smap[ind_l]
    if "semiconductor" in ind_l and "semiconductors" in smap:
        return smap["semiconductors"]

    sec_l = (sector or "").strip().lower()
    if sec_l and sec_l in smap:
        return smap[sec_l]
    # Common yfinance sector alias resolution via DB keys
    alias_map = {
        "technology": "information technology",
        "healthcare": "health care",
        "financial services": "financials",
        "consumer defensive": "consumer staples",
        "consumer cyclical": "consumer discretionary",
        "basic materials": "materials",
    }
    aliased = alias_map.get(sec_l)
    if aliased and aliased in smap:
        return smap[aliased]
    return "SPY"


# ---------------------------------------------------------------------------
# Pure, Testable Classifiers & Scoring Functions
# ---------------------------------------------------------------------------
def classify_etf_pairing_label(
    flow_z_5d: Optional[float],
    flow_z_20d: Optional[float],
    rr_25d_skew: Optional[float],
    iv30_pctile: Optional[float],
    spot_vol_corr_20d: Optional[float],
    premium_discount_pct: Optional[float],
    bear_bull_flow_ratio: Optional[float] = None,
    has_chain: bool = True,
) -> str:
    """Deterministic 4-label ETF Options × Flow pairing classifier."""
    if not has_chain or (flow_z_5d is None and flow_z_20d is None):
        return "DATA_UNAVAILABLE"

    fz5 = flow_z_5d if flow_z_5d is not None else 0.0
    fz20 = flow_z_20d if flow_z_20d is not None else 0.0
    sk = rr_25d_skew
    ivp = iv30_pctile
    svc = spot_vol_corr_20d
    prem = premium_discount_pct
    bbr = bear_bull_flow_ratio

    if fz5 <= -1.5 and ivp is not None and ivp >= 85.0 and bbr is not None and bbr >= 1.5:
        return "HEDGED_CAPITULATION"
    if fz5 <= -1.2 and sk is not None and sk >= 5.0 and prem is not None and prem < -0.15:
        return "FORCED_DISTRIBUTION"
    if fz20 >= 2.2 and svc is not None and svc > 0.0 and ivp is not None and ivp >= 75.0:
        return "CROWDED_EXHAUSTION"
    if fz5 >= 1.0 and sk is not None and sk <= 4.0 and ivp is not None and ivp < 65.0:
        return "STEALTH_ACCUMULATION"
    return "NEUTRAL"


def score_stock_options_flow_pairing(
    pfe_5d_pct_adv: Optional[float],
    eisman_bucket: str,
    rotation_regime: str,
    iv_dispersion_pts: Optional[float],
    rr_25d_skew: Optional[float],
    call_put_oi_ratio: Optional[float],
    revision_signal: Optional[float],
    insider_net_buy: bool,
    borrow_fee_pct: Optional[float],
    cb_status: str = "GREEN",
    vrp_z: Optional[float] = None,
    is_short_candidate: bool = False,
) -> Dict[str, Any]:
    """
    Unified 0-100 Single-Stock Conviction Pairing Score:
      - 35% PFE_5d Tailwind / Headwind
      - 25% Active 4-State Rotation Regime Alignment with Eisman Bucket
      - 20% Single-Stock Options Confirmation (Skew + IV Dispersion + Call/Put OI)
      - 20% Fundamental / Positioning Guard (Revisions + Form 4 + IBKR Borrow Fee Gate)
    """
    # 1. PFE_5d component (0..35)
    pfe = float(pfe_5d_pct_adv) if pfe_5d_pct_adv is not None else 0.0
    if is_short_candidate:
        pfe_score = max(0.0, min(35.0, 17.5 + (-pfe) * 10.0))
    else:
        pfe_score = max(0.0, min(35.0, 17.5 + pfe * 12.0))

    # 2. Rotation Regime Alignment (0..25)
    bucket = (eisman_bucket or "CYCLICAL").upper()
    regime = (rotation_regime or "TRANSITION_MIXED").upper()
    alignment_matrix = {
        "PASSIVE_GROWTH_GRIND": {"GROWTH": 25.0, "CYCLICAL": 15.0, "SAFETY": 8.0},
        "CYCLICAL_BROADENING": {"CYCLICAL": 25.0, "GROWTH": 14.0, "SAFETY": 9.0},
        "FORCED_SAFETY_STAMPEDE": {"SAFETY": 25.0, "CYCLICAL": 8.0, "GROWTH": 6.0},
        "POST_FLUSH_SNAPBACK": {"GROWTH": 24.0, "CYCLICAL": 21.0, "SAFETY": 9.0},
        "TRANSITION_MIXED": {"GROWTH": 14.0, "CYCLICAL": 14.0, "SAFETY": 16.0},
    }
    base_align = alignment_matrix.get(regime, alignment_matrix["TRANSITION_MIXED"]).get(bucket, 14.0)
    align_score = (25.0 - base_align) if is_short_candidate else base_align

    # 3. Single-Stock Options Confirmation (0..20)
    opt_score = 10.0
    if iv_dispersion_pts is not None:
        if not is_short_candidate and iv_dispersion_pts < 8.0:
            opt_score += 5.0
        elif not is_short_candidate and iv_dispersion_pts > 25.0:
            opt_score -= 3.0
        elif is_short_candidate and iv_dispersion_pts > 20.0:
            opt_score += 3.0
    if rr_25d_skew is not None:
        if not is_short_candidate and rr_25d_skew <= 4.0:
            opt_score += 3.0
        elif is_short_candidate and rr_25d_skew >= 7.0:
            opt_score += 3.0
        elif not is_short_candidate and rr_25d_skew >= 10.0:
            opt_score -= 3.0
    if call_put_oi_ratio is not None:
        if not is_short_candidate and call_put_oi_ratio >= 1.2:
            opt_score += 2.0
        elif is_short_candidate and call_put_oi_ratio <= 0.7:
            opt_score += 2.0
    opt_score = max(0.0, min(20.0, opt_score))

    # 4. Fundamental / Positioning Guard (0..20)
    guard_score = 10.0
    if revision_signal is not None:
        if (not is_short_candidate and revision_signal > 0) or (is_short_candidate and revision_signal < 0):
            guard_score += 5.0
        elif (not is_short_candidate and revision_signal < 0) or (is_short_candidate and revision_signal > 0):
            guard_score -= 3.0
    if insider_net_buy and not is_short_candidate:
        guard_score += 3.0
    short_blocked = bool(is_short_candidate and borrow_fee_pct is not None and borrow_fee_pct >= 10.0)
    if borrow_fee_pct is not None:
        if is_short_candidate and borrow_fee_pct >= 10.0:
            guard_score = 0.0
        elif is_short_candidate and borrow_fee_pct < 3.0:
            guard_score += 2.0
        elif not is_short_candidate and borrow_fee_pct < 1.0:
            guard_score += 1.0
    guard_score = max(0.0, min(20.0, guard_score))

    total = round(max(0.0, min(100.0, pfe_score + align_score + opt_score + guard_score)), 1)
    if short_blocked:
        total = min(total, 39.0)

    # Deterministic IBKR Structure Rule
    cb_u = (cb_status or "UNKNOWN").upper()
    if is_short_candidate:
        if short_blocked:
            ibkr_structure = f"SHORT_BLOCKED_HTB ({borrow_fee_pct:.1f}% Borrow Fee >= 10%)"
        else:
            ibkr_structure = "Defined-Risk Put Debit Spread (30–60 DTE)"
    else:
        if iv_dispersion_pts is not None and iv_dispersion_pts < 8.0 and (pfe_5d_pct_adv is None or pfe_5d_pct_adv >= 0):
            ibkr_structure = "IBKR Bull Call Spread / 80Δ LEAPS"
        elif iv_dispersion_pts is not None and iv_dispersion_pts > 25.0:
            if vrp_z is not None and vrp_z > 1.0 and cb_u == "GREEN":
                ibkr_structure = "Defined-Risk Short Put Spread (30–45 DTE)"
            else:
                ibkr_structure = "Underlying Shares (High IV Dispersion)"
        elif cb_u == "RED":
            ibkr_structure = "Underlying Shares / Reduced Size (CB RED)"
        else:
            ibkr_structure = "Shares or 45–60 DTE Call Spread"

    return {
        "pairing_score": total,
        "score_breakdown": {
            "pfe_35": round(pfe_score, 1),
            "regime_align_25": round(align_score, 1),
            "options_20": round(opt_score, 1),
            "guard_20": round(guard_score, 1),
        },
        "short_blocked_htb": short_blocked,
        "ibkr_structure": ibkr_structure,
    }


def classify_rotation_regime(
    macro_state: Optional[Dict[str, Any]],
    dual_clock_spy: Optional[Dict[str, Any]],
    flow_snapshot: Optional[Dict[str, Any]],
    cta_state: Optional[Dict[str, Any]] = None,
    buyback_state: Optional[Dict[str, Any]] = None,
    spy_rsp_below_50dma: Optional[bool] = None,
    vix_20d_max: Optional[float] = None,
    cor1m_10d_drop_pts: Optional[float] = None,
    hy_oas_chg_20d_bps: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Explicit, auditable 4-State Capital Flows Rotation Classifier (Phase 5B Part 2).
    """
    ms = macro_state or {}
    dc = dual_clock_spy or {}
    fs = flow_snapshot or {}
    bb = buyback_state or {}

    cb_status = str(
        (ms.get("early_risk_off_circuit_breaker") or {}).get("status")
        or (ms.get("circuit_breaker") or {}).get("status")
        or "UNKNOWN"
    ).upper()
    credit_bias = str(
        ((ms.get("liquidity") or {}).get("global_credit_impulse") or {}).get("global_cycle_bias")
        or ms.get("global_cycle_bias")
        or ""
    ).upper()

    c1 = dc.get("clock1_opex") or {}
    c2_4w = ((dc.get("clock2_macro_vol") or {}).get("window_4w") or {})
    net_gex_spy = _sf(c1.get("net_gex_m"), 2)
    vex_spy = _sf(c1.get("total_vex_m"), 2)
    vix = _sf(c2_4w.get("vix"), 2)
    vix9d = _sf(c2_4w.get("vix9d"), 2)
    vix9d_vix = round(vix9d / vix, 3) if (vix9d is not None and vix is not None and vix > 0) else None
    cor1m = _sf(c2_4w.get("cor1m"), 2)

    growth_z = _sf(fs.get("growth_flow_z_5d"), 3)
    cyclical_z = _sf(fs.get("cyclical_flow_z_5d"), 3)
    safety_z = _sf(fs.get("safety_flow_z_5d"), 3)
    them_core_div = _sf(fs.get("thematic_vs_core_div_z"), 3)

    hy_chg = hy_oas_chg_20d_bps
    if hy_chg is None:
        hy_chg = _sf((ms.get("early_risk_off_circuit_breaker") or {}).get("hy_oas_chg_20d_bps"), 1)

    buyback_open = bool(
        bb.get("buyback_window_open")
        or str(bb.get("blackout_status") or "").upper() in ("OPEN", "ACTIVE")
    )

    # Rule 1: FORCED_SAFETY_STAMPEDE (Mode 2B)
    r1_stress = (
        cb_status == "RED"
        or (hy_chg is not None and hy_chg >= 40.0)
        or (vix9d_vix is not None and vix9d_vix > 1.05 and net_gex_spy is not None and net_gex_spy < 0)
    )
    r1_confirm = (
        (safety_z is not None and growth_z is not None and safety_z > growth_z)
        or (cor1m is not None and cor1m >= 38.0)
    )
    is_forced_safety = bool(r1_stress and r1_confirm)

    # Rule 2: POST_FLUSH_SNAPBACK (Mode 2A)
    r2_flush = (
        vix_20d_max is not None and vix_20d_max >= 24.0
        and vix9d_vix is not None and vix9d_vix < 0.94
        and cor1m_10d_drop_pts is not None and cor1m_10d_drop_pts >= 6.0
    )
    r2_tailwind = (
        (vex_spy is not None and vex_spy > 0)
        or credit_bias in ("EXPANSION", "EXPANDING", "IMPROVING")
        or buyback_open
    )
    is_post_flush = bool(r2_flush and r2_tailwind)

    # Rule 3: CYCLICAL_BROADENING (Mode 1B)
    is_cyclical = bool(
        cb_status != "RED"
        and vix is not None and vix < 20.0
        and spy_rsp_below_50dma is True
        and ((cyclical_z is not None and cyclical_z >= 0.8) or credit_bias in ("EXPANSION", "EXPANDING"))
    )

    # Rule 4: PASSIVE_GROWTH_GRIND (Mode 1A)
    is_passive_growth = bool(
        cb_status == "GREEN"
        and net_gex_spy is not None and net_gex_spy > 0
        and vix is not None and vix < 16.5
        and cor1m is not None and cor1m < 26.0
        and ((growth_z is not None and growth_z >= 0.0) or (them_core_div is not None and them_core_div >= -0.5))
    )

    if is_forced_safety:
        regime, mode_code = "FORCED_SAFETY_STAMPEDE", "Mode 2B"
        verdict = (
            "Forced risk-off hedging is pushing capital into defensive sleeves. Rotate into top-PFE Safety ETFs "
            "(XLP, XLV, XLU, USMV) & SGOV T-Bills; pair short highest-Crowd Growth laggards with < 5% IBKR borrow fee."
        )
        look_next = [
            "Watch VIX9D/VIX roll back below 0.94 and COR1M drop >= 6 pts to signal Mode 2A Post-Flush Snapback.",
            "Monitor HY OAS 20D change and Clock A Circuit Breaker in /command-summary Band 1.",
            "Cross-check IBKR borrow fees (< 5%) before initiating defensive short pairs.",
        ]
    elif is_post_flush:
        regime, mode_code = "POST_FLUSH_SNAPBACK", "Mode 2A"
        verdict = (
            "Post-flush volatility compression and dealer Vanna flows favor aggressive rebound deployment. "
            "Deploy SGOV cash into highest-PFE Growth & Semi Super-Nodes (SMH, SOXX, QQQ, SPHB, IWM) via "
            "60–90 DTE Bull Call Spreads or Micro MNQ/M2K futures."
        )
        look_next = [
            "Confirm SPY reclaims Gamma Flip and Net GEX returns positive in /options-lab.",
            "Track Bear/Bull leveraged ETF flow ratio rolling down from extreme capitulation readings.",
            "Watch buyback window reopening & global credit impulse turning positive.",
        ]
    elif is_cyclical:
        regime, mode_code = "CYCLICAL_BROADENING", "Mode 1B"
        verdict = (
            "Market breadth is broadening as SPY/RSP rolls below its 50DMA with benign vol. Rotate from mega-cap "
            "Growth into RSP, XLI, XLE, PAVE, GRID and thin-float industrial/grid Super-Nodes."
        )
        look_next = [
            "Monitor SPY/RSP ratio staying below its 50DMA to confirm broadening durability.",
            "Track cyclical 5D flow Z-scores and global credit impulse staying >= EXPANDING.",
            "Compare intra-sector Safety vs. Cyclical 20D spreads in Trade Ideas 2.",
        ]
    elif is_passive_growth:
        regime, mode_code = "PASSIVE_GROWTH_GRIND", "Mode 1A"
        verdict = (
            "Positive dealer gamma, low correlation (COR1M < 26), and steady Growth inflows sustain the hydraulic "
            "escalator. Ride QQQ, IWF, MTUM, CIBR, SMH and top-PFE Growth Super-Nodes; harvest defined-risk put spreads "
            "when VRP_z > +1.0."
        )
        look_next = [
            "Watch for SPY Net GEX flipping negative or COR1M rising above 26 as an early regime break.",
            "Track Thematic vs. Core flow divergence for late-stage crowding warnings.",
            "Check single-stock IV Dispersion (< +8 pts) for cheap Bull Call / 80Δ LEAPS convexity.",
        ]
    else:
        regime, mode_code = "TRANSITION_MIXED", "Mode 0"
        verdict = (
            "Flow, volatility, and macro signals are mixed without a single dominant hydraulic regime. Hold the "
            "default KISS-Lite + SGOV T-Bill barbell and await a decisive trigger flip before leaning heavily."
        )
        look_next = [
            f"Flip trigger to Mode 1A (Passive Growth): CB=GREEN, GEX>0, VIX<16.5 (now {vix}), COR1M<26 (now {cor1m}).",
            f"Flip trigger to Mode 1B (Cyclical Broadening): SPY/RSP < 50DMA (now {spy_rsp_below_50dma}) & Cyclical Z >= +0.8 (now {cyclical_z}).",
            f"Flip trigger to Mode 2B (Safety Stampede): CB=RED (now {cb_status}) or VIX9D/VIX > 1.05 with negative GEX.",
        ]

    summary = (
        f"Capital Flows Rotation Classifier reads {regime} ({mode_code}): CB={cb_status}, SPY Net GEX={net_gex_spy}M, "
        f"VIX={vix}, COR1M={cor1m}, 5D Flow Z (G/C/S) = {growth_z} / {cyclical_z} / {safety_z}."
    )

    return {
        "rotation_regime": regime,
        "mode_code": mode_code,
        "rule_diagnostics": {
            "cb_status": cb_status,
            "net_gex_spy_m": net_gex_spy,
            "vex_spy_m": vex_spy,
            "vix": vix,
            "vix9d_vix_ratio": vix9d_vix,
            "vix_20d_max": vix_20d_max,
            "cor1m": cor1m,
            "cor1m_10d_drop_pts": cor1m_10d_drop_pts,
            "hy_oas_chg_20d_bps": hy_chg,
            "spy_rsp_below_50dma": spy_rsp_below_50dma,
            "global_credit_bias": credit_bias or "UNKNOWN",
            "buyback_window_open": buyback_open,
            "growth_flow_z_5d": growth_z,
            "cyclical_flow_z_5d": cyclical_z,
            "safety_flow_z_5d": safety_z,
            "thematic_vs_core_div_z": them_core_div,
            "rules_fired": {
                "forced_safety_stampede": is_forced_safety,
                "post_flush_snapback": is_post_flush,
                "cyclical_broadening": is_cyclical,
                "passive_growth_grind": is_passive_growth,
            },
        },
        "plain_english_summary": summary,
        "actionable_verdict": verdict,
        "next_trade_advisor": look_next,
    }


def _fetch_30d_option_chain_metrics(
    ticker: str,
    spot_hint: Optional[float] = None,
    risk_free_rate: Optional[float] = None,
) -> Dict[str, Any]:
    """Lightweight 30D option chain reader reusing `_extract_true_25d_skew_and_atm` from options_dual_clock."""
    clean_t = ticker.strip().upper()
    try:
        tk = yf.Ticker(clean_t)
        exps = list(tk.options or [])
        if not exps:
            return {"status": "NO_OPTIONS_CHAIN"}
        spot = float(spot_hint or 0.0)
        if spot <= 0 and hasattr(tk, "fast_info"):
            try:
                spot = float(tk.fast_info.get("lastPrice") or 0.0)
            except Exception:
                spot = 0.0
        if spot <= 0:
            return {"status": "NO_SPOT_PRICE"}

        today = datetime.now(timezone.utc).date()
        dtes = []
        for e in exps:
            try:
                d = (datetime.strptime(e, "%Y-%m-%d").date() - today).days
                if d >= 7:
                    dtes.append((e, d))
            except ValueError:
                continue
        if not dtes:
            return {"status": "NO_30D_EXPIRY"}

        exp_str, dte = min(dtes, key=lambda x: abs(x[1] - 30))
        ch = tk.option_chain(exp_str)
        calls = ch.calls if ch and ch.calls is not None else pd.DataFrame()
        puts = ch.puts if ch and ch.puts is not None else pd.DataFrame()
        if calls.empty or puts.empty:
            return {"status": "EMPTY_CHAIN"}

        c_oi = float(pd.to_numeric(calls.get("openInterest"), errors="coerce").fillna(0.0).sum())
        p_oi = float(pd.to_numeric(puts.get("openInterest"), errors="coerce").fillna(0.0).sum())
        c_vol = float(pd.to_numeric(calls.get("volume"), errors="coerce").fillna(0.0).sum())
        p_vol = float(pd.to_numeric(puts.get("volume"), errors="coerce").fillna(0.0).sum())
        tot_vol = c_vol + p_vol
        tot_oi = c_oi + p_oi
        cp_oi_ratio = round(c_oi / p_oi, 2) if p_oi > 0 else None
        vol_oi_ratio = round(tot_vol / max(1.0, tot_oi), 2) if tot_oi > 0 else None

        if risk_free_rate is None:
            return {
                "status": "RF_UNAVAILABLE",
                "rf_status": "RF_UNAVAILABLE",
                "expiry": exp_str,
                "dte": dte,
                "spot": round(spot, 2),
                "atm_iv30": None,
                "rr_25d_skew": None,
                "call_put_oi_ratio_30d": cp_oi_ratio,
                "today_opt_vol": int(tot_vol),
                "total_oi_30d": int(tot_oi),
                "unusual_opt_vol_ratio": vol_oi_ratio,
                "unusual_opt_vol_basis": "vol_to_oi_30d",
            }

        skew_25d, atm_iv = _extract_true_25d_skew_and_atm(
            calls, puts, spot, max(dte, 1) / 365.0, float(risk_free_rate)
        )

        return {
            "status": "ok",
            "rf_status": "LIVE_DB",
            "expiry": exp_str,
            "dte": dte,
            "spot": round(spot, 2),
            "atm_iv30": _sf(atm_iv, 2),
            "rr_25d_skew": _sf(skew_25d, 2),
            "call_put_oi_ratio_30d": cp_oi_ratio,
            "today_opt_vol": int(tot_vol),
            "total_oi_30d": int(tot_oi),
            "unusual_opt_vol_ratio": vol_oi_ratio,
            "unusual_opt_vol_basis": "vol_to_oi_30d",
        }
    except Exception as exc:
        logger.debug(f"[OptionsFlowPairing] Chain fetch note for {clean_t}: {exc}")
        return {"status": "UPSTREAM_UNAVAILABLE", "error": str(exc)}


class OptionsFlowPairingEngine:
    """Unified Phase 5B engine fusing Dual-Clock Options, Phase 5A ETF Flows, PFE & IBKR Borrow."""

    @classmethod
    def _load_spy_rsp_below_50dma(cls) -> Optional[bool]:
        try:
            cached = StockCompressedStore.get_macro_liquidity_payload(_SPY_RSP_CACHE_KEY, max_age_seconds=6 * 3600)
            if isinstance(cached, dict) and cached.get("below_50dma") is not None:
                return bool(cached["below_50dma"])
        except Exception:
            pass
        try:
            px = yf.download(["SPY", "RSP"], period="4mo", interval="1d", progress=False, auto_adjust=True)
            if px is None or px.empty or not isinstance(px.columns, pd.MultiIndex):
                return None
            c = px["Close"]
            if "SPY" not in c.columns or "RSP" not in c.columns:
                return None
            ratio = (c["SPY"] / c["RSP"]).dropna()
            if len(ratio) < 50:
                return None
            below = bool(float(ratio.iloc[-1]) < float(ratio.tail(50).mean()))
            StockCompressedStore.save_macro_liquidity_payload(
                _SPY_RSP_CACHE_KEY,
                {"below_50dma": below, "ratio": round(float(ratio.iloc[-1]), 4)},
            )
            return below
        except Exception:
            return None

    @classmethod
    def _load_index_microstructure_gate(cls) -> Tuple[Dict[str, Any], Dict[str, Any], Optional[float], Optional[float]]:
        spy_dc: Dict[str, Any] = {}
        try:
            spy_dc = get_or_compute_dual_clock("SPY", force_refresh=False) or {}
        except Exception as exc:
            logger.warning(f"[OptionsFlowPairing] SPY dual-clock read note: {exc}")

        qqq_dc: Dict[str, Any] = {}
        iwm_dc: Dict[str, Any] = {}
        try:
            from app.models.db_models import OptionsDualClockCache
        except ImportError:
            from backend.app.models.db_models import OptionsDualClockCache

        vix_20d_max: Optional[float] = None
        cor1m_10d_drop: Optional[float] = None
        vol_row: Dict[str, Any] = {}
        try:
            vol_row = get_latest_vol_history_row() or {}
        except Exception:
            pass

        try:
            with SessionLocal() as db:
                for tk_name, target in (("QQQ", "qqq"), ("IWM", "iwm")):
                    rec = db.query(OptionsDualClockCache).filter_by(ticker=tk_name).first()
                    if rec and rec.clock1_json:
                        parsed = json.loads(rec.clock1_json)
                        if target == "qqq":
                            qqq_dc = parsed
                        else:
                            iwm_dc = parsed

                hist_rows = (
                    db.query(OptionsVolHistory.vix, OptionsVolHistory.cor1m)
                    .order_by(OptionsVolHistory.trade_date.desc())
                    .limit(20)
                    .all()
                )
                if hist_rows:
                    vix_vals = [float(r[0]) for r in hist_rows if r[0] is not None]
                    if vix_vals:
                        vix_20d_max = round(max(vix_vals), 2)
                    cor_vals = [float(r[1]) for r in hist_rows[:10] if r[1] is not None]
                    if len(cor_vals) >= 2:
                        cor1m_10d_drop = round(max(cor_vals) - cor_vals[0], 2)
        except Exception as exc:
            logger.debug(f"[OptionsFlowPairing] Index cache read note: {exc}")

        c1 = spy_dc.get("clock1_opex") or {}
        c2_4w = ((spy_dc.get("clock2_macro_vol") or {}).get("window_4w") or {})
        c2_13w = ((spy_dc.get("clock2_macro_vol") or {}).get("window_13w_16w") or {})
        obs = spy_dc.get("observable_surface") or {}

        vix_v = _sf(vol_row.get("vix") if vol_row.get("vix") is not None else c2_4w.get("vix"), 2)
        vix9d_v = _sf(vol_row.get("vix9d") if vol_row.get("vix9d") is not None else c2_4w.get("vix9d"), 2)
        vix3m_v = _sf(vol_row.get("vix3m") if vol_row.get("vix3m") is not None else c2_4w.get("vix3m"), 2)

        gate = {
            "status": "ok" if spy_dc else "DATA_UNAVAILABLE",
            "spy_spot": _sf(spy_dc.get("spot_price"), 2),
            "net_gex_m_per_1pct": _sf(c1.get("net_gex_m"), 2),
            "vex_vanna_exposure": _sf(c1.get("total_vex_m"), 2),
            "cex_charm_exposure": _sf(c1.get("total_cex_m"), 2),
            "opex_gamma_pin_flag": c1.get("pin_flag") or "DATA_UNAVAILABLE",
            "days_to_monthly_opex": c1.get("days_to_opex"),
            "vix": vix_v,
            "vix9d": vix9d_v,
            "vix3m": vix3m_v,
            "vix9d_vix_ratio": round(vix9d_v / vix_v, 3) if (vix9d_v and vix_v and vix_v > 0) else None,
            "vix_vix3m_ratio": round(vix_v / vix3m_v, 3) if (vix_v and vix3m_v and vix3m_v > 0) else None,
            "cor1m": _sf(vol_row.get("cor1m") if vol_row.get("cor1m") is not None else c2_4w.get("cor1m"), 2),
            "spot_vol_corr_20d": _sf(((obs.get("spot_vol") or {}).get("corr_20d")), 3),
            "vrp_30d_z_252d": _sf(c2_13w.get("vrp_z_252d") if c2_13w.get("vrp_z_252d") is not None else vol_row.get("vrp_z_252d"), 2),
            "qqq_net_gex_m": _sf(qqq_dc.get("net_gex_m"), 2),
            "iwm_net_gex_m": _sf(iwm_dc.get("net_gex_m"), 2),
        }
        return gate, spy_dc, vix_20d_max, cor1m_10d_drop

    # -----------------------------------------------------------------------
    # Append-Only Daily Pairing History Persistence
    # -----------------------------------------------------------------------
    @classmethod
    def upsert_etf_options_pairing_history(
        cls,
        db: Session,
        as_of: date,
        items: List[Dict[str, Any]],
        today: Optional[date] = None,
    ) -> int:
        """
        Strictly append-only for settled past dates (`as_of < ref_today`).
        For today/current date, updates only if `semantic_hash` changed.
        """
        if not items:
            return 0
        ref_today = today or datetime.now(timezone.utc).date()
        is_past_settled = as_of < ref_today
        existing_rows = {
            r.etf_ticker: r
            for r in db.query(EtfOptionsPairingHistory)
            .filter(EtfOptionsPairingHistory.as_of_date == as_of)
            .all()
        }
        changed = 0
        for it in items:
            tk = str(it.get("etf_ticker") or "").upper()
            if not tk:
                continue
            payload_sig = {
                "sleeve": it.get("sleeve") or "CORE_INDEX",
                "flow_z_5d": _sf(it.get("flow_z_5d"), 3),
                "flow_z_20d": _sf(it.get("flow_z_20d"), 3),
                "iv_30d": _sf(it.get("atm_iv30") if "atm_iv30" in it else it.get("iv_30d"), 2),
                "iv_pctile_252d": _sf(it.get("iv30_pctile") if "iv30_pctile" in it else it.get("iv_pctile_252d"), 1),
                "skew_25d": _sf(it.get("rr_25d_skew") if "rr_25d_skew" in it else it.get("skew_25d"), 2),
                "call_put_oi_ratio": _sf(it.get("call_put_oi_ratio_30d") if "call_put_oi_ratio_30d" in it else it.get("call_put_oi_ratio"), 2),
                "pairing_label": str(it.get("pairing_signal") or it.get("pairing_label") or "NEUTRAL"),
                "conviction_score": _sf(it.get("conviction_score"), 1),
            }
            sem_hash = compute_semantic_hash(payload_sig)
            ex = existing_rows.get(tk)
            if ex is None:
                db.add(
                    EtfOptionsPairingHistory(
                        as_of_date=as_of,
                        etf_ticker=tk,
                        semantic_hash=sem_hash,
                        **payload_sig,
                    )
                )
                changed += 1
            elif not is_past_settled and ex.semantic_hash != sem_hash:
                for k, v in payload_sig.items():
                    setattr(ex, k, v)
                ex.semantic_hash = sem_hash
                changed += 1
        if changed > 0:
            db.commit()
        return changed

    # -----------------------------------------------------------------------
    # Layer 2: 14+ ETF Options × Flow Pairing
    # -----------------------------------------------------------------------
    @classmethod
    def compute_etf_options_pairing(
        cls,
        etf_tickers: Optional[List[str]] = None,
        flow_snapshot: Optional[Dict[str, Any]] = None,
        force_refresh: bool = False,
    ) -> List[Dict[str, Any]]:
        if not force_refresh:
            try:
                cached = StockCompressedStore.get_macro_liquidity_payload(
                    _ETF_PAIRING_CACHE_KEY, max_age_seconds=_ttl_seconds(1800)
                )
                if isinstance(cached, dict) and isinstance(cached.get("items"), list) and cached["items"]:
                    return cached["items"]
            except Exception:
                pass

        # Load DB universe, pairing targets, live RF rate, and latest premium/discount
        prem_map: Dict[str, Optional[float]] = {}
        close_map: Dict[str, float] = {}
        with SessionLocal() as db:
            universe = InstitutionalEtfClient.get_universe(db)
            targets = list(etf_tickers) if etf_tickers else _get_pairing_etfs_from_db(db)
            live_rf = _get_live_risk_free_rate(db)
            latest_subq = (
                db.query(EtfDailyFlow.etf_ticker.label("tk"), func.max(EtfDailyFlow.trade_date).label("max_dt"))
                .filter(EtfDailyFlow.etf_ticker.in_(targets))
                .group_by(EtfDailyFlow.etf_ticker)
                .subquery()
            )
            for row in db.query(EtfDailyFlow).join(
                latest_subq,
                (EtfDailyFlow.etf_ticker == latest_subq.c.tk) & (EtfDailyFlow.trade_date == latest_subq.c.max_dt),
            ).all():
                prem_map[row.etf_ticker] = _sf(row.premium_discount_pct, 3)
                close_map[row.etf_ticker] = float(row.close_price or 0.0)

        # Batched 1Y OHLCV for empirical RV21 percentile & 20D spot-vol correlation
        rv_pctile_inputs: Dict[str, pd.Series] = {}
        close_series_map: Dict[str, pd.Series] = {}
        try:
            px = yf.download(targets, period="1y", interval="1d", progress=False, auto_adjust=True, threads=True)
            if px is not None and not px.empty and isinstance(px.columns, pd.MultiIndex):
                c_df = px["Close"]
                rets = np.log(c_df / c_df.shift(1))
                for tk in targets:
                    if tk in c_df.columns:
                        cs = c_df[tk].dropna()
                        if not cs.empty:
                            close_series_map[tk] = cs
                            if tk not in close_map:
                                close_map[tk] = float(cs.iloc[-1])
                    if tk in rets.columns:
                        rv21 = rets[tk].rolling(21).std() * math.sqrt(252.0) * 100.0
                        rv_pctile_inputs[tk] = rv21.dropna()
        except Exception as exc:
            logger.debug(f"[OptionsFlowPairing] 1Y ETF RV download note: {exc}")

        chain_results: Dict[str, Dict[str, Any]] = {}
        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = {
                pool.submit(_fetch_30d_option_chain_metrics, tk, close_map.get(tk), live_rf): tk
                for tk in targets
            }
            for fut in as_completed(futs):
                tk = futs[fut]
                try:
                    chain_results[tk] = fut.result()
                except Exception as exc:
                    chain_results[tk] = {"status": "UPSTREAM_UNAVAILABLE", "error": str(exc)}

        fs = flow_snapshot or {}
        sleeves_dict = fs.get("sleeves") or {}
        bear_bull_ratio = _sf(fs.get("bear_bull_flow_ratio"), 3)
        etf_5d_raw = fs.get("etf_5d_flows") or {}

        items: List[Dict[str, Any]] = []
        for tk in targets:
            meta = universe.get(tk) or {}
            sleeve = meta.get("sleeve", "CORE_INDEX")
            ch = chain_results.get(tk) or {}
            has_chain = ch.get("status") == "ok"
            atm_iv = _sf(ch.get("atm_iv30"), 2)
            rr_skew = _sf(ch.get("rr_25d_skew"), 2)

            iv_pctile: Optional[float] = None
            svc_20d: Optional[float] = None
            rv_s = rv_pctile_inputs.get(tk)
            if rv_s is not None and len(rv_s) >= 20:
                if atm_iv is not None:
                    iv_pctile = round(float((rv_s <= atm_iv).mean() * 100.0), 1)
                cs_tk = close_series_map.get(tk)
                if cs_tk is not None and len(cs_tk) >= 25:
                    try:
                        svc_res = compute_spot_vol_correlation_20d(cs_tk, rv_s)
                        if isinstance(svc_res, dict):
                            svc_20d = _sf(svc_res.get("corr_20d"), 3)
                    except Exception:
                        svc_20d = None

            sleeve_key = "THEMATIC_ACTIVE" if sleeve == "THEMATIC" else sleeve
            sl_metrics = sleeves_dict.get(sleeve_key) or {}
            fz5 = _sf(sl_metrics.get("z_5d"), 2)
            fz20 = _sf(sl_metrics.get("z_20d"), 2)
            f5_m = _sf((etf_5d_raw.get(tk) or 0.0) / 1e6, 1) if tk in etf_5d_raw else (
                _sf((sl_metrics.get("flow_5d_bn") or 0.0) * 1000.0, 1) if sl_metrics.get("flow_5d_bn") is not None else None
            )
            prem = prem_map.get(tk)

            label = classify_etf_pairing_label(
                flow_z_5d=fz5,
                flow_z_20d=fz20,
                rr_25d_skew=rr_skew,
                iv30_pctile=iv_pctile,
                spot_vol_corr_20d=svc_20d,
                premium_discount_pct=prem,
                bear_bull_flow_ratio=bear_bull_ratio,
                has_chain=has_chain,
            )

            items.append({
                "etf_ticker": tk,
                "sleeve": sleeve,
                "flow_5d_m": f5_m,
                "flow_z_5d": fz5,
                "flow_z_20d": fz20,
                "premium_discount_pct": prem,
                "atm_iv30": atm_iv,
                "iv30_pctile": iv_pctile,
                "rr_25d_skew": rr_skew,
                "spot_vol_corr_20d": svc_20d,
                "call_put_oi_ratio_30d": ch.get("call_put_oi_ratio_30d"),
                "pairing_signal": label,
                "chain_status": ch.get("status", "DATA_UNAVAILABLE"),
                "rf_status": ch.get("rf_status", "RF_UNAVAILABLE" if live_rf is None else "LIVE_DB"),
                "expiry_30d": ch.get("expiry"),
            })

        try:
            StockCompressedStore.save_macro_liquidity_payload(
                _ETF_PAIRING_CACHE_KEY,
                {"as_of_utc": datetime.now(timezone.utc).isoformat(), "items": items},
            )
        except Exception:
            pass

        # Persist append-only daily history row into `etf_options_pairing_history`
        try:
            as_of_raw = fs.get("as_of_date")
            as_of_dt = date.fromisoformat(str(as_of_raw)[:10]) if as_of_raw else datetime.now(timezone.utc).date()
            with SessionLocal() as db:
                cls.upsert_etf_options_pairing_history(db, as_of_dt, items)
        except Exception as exc:
            logger.debug(f"[OptionsFlowPairing] Pairing history persist note: {exc}")
        return items

    # -----------------------------------------------------------------------
    # Layer 3: Single-Stock Options × ETF PFE Pairing (Max 45 Unique Stocks)
    # -----------------------------------------------------------------------
    @classmethod
    def compute_stock_options_flow_pairing(
        cls,
        flow_snapshot: Dict[str, Any],
        etf_pairings: List[Dict[str, Any]],
        rotation_regime: str,
        cb_status: str = "GREEN",
        vrp_z: Optional[float] = None,
        force_refresh: bool = False,
    ) -> Dict[str, List[Dict[str, Any]]]:
        if not force_refresh:
            try:
                cached = StockCompressedStore.get_macro_liquidity_payload(
                    _STOCK_PAIRING_CACHE_KEY, max_age_seconds=_ttl_seconds(3600)
                )
                if isinstance(cached, dict) and cached.get("by_ticker"):
                    return cls._apply_scores_to_lists(
                        flow_snapshot, cached["by_ticker"], etf_pairings, rotation_regime, cb_status, vrp_z
                    )
            except Exception:
                pass

        pfe_leaders = (flow_snapshot.get("pfe_leaders") or [])[:25]
        crowded_exits = (flow_snapshot.get("crowded_exits") or [])[:15]
        super_nodes = (flow_snapshot.get("super_nodes") or [])[:15]

        unique_tks: List[str] = []
        for grp in (super_nodes, pfe_leaders, crowded_exits):
            for row in grp:
                tk = str(row.get("ticker") or "").upper()
                if tk and tk not in unique_tks:
                    unique_tks.append(tk)
                if len(unique_tks) >= 45:
                    break
            if len(unique_tks) >= 45:
                break

        by_ticker: Dict[str, Dict[str, Any]] = {}
        live_rf: Optional[float] = None
        try:
            with SessionLocal() as db:
                live_rf = _get_live_risk_free_rate(db)
        except Exception:
            live_rf = None

        if unique_tks:
            with ThreadPoolExecutor(max_workers=6) as pool:
                futs = {
                    pool.submit(_fetch_30d_option_chain_metrics, tk, None, live_rf): tk
                    for tk in unique_tks
                }
                for fut in as_completed(futs):
                    tk = futs[fut]
                    try:
                        by_ticker[tk] = fut.result()
                    except Exception as exc:
                        by_ticker[tk] = {"status": "UPSTREAM_UNAVAILABLE", "error": str(exc)}
            try:
                StockCompressedStore.save_macro_liquidity_payload(
                    _STOCK_PAIRING_CACHE_KEY,
                    {"as_of_utc": datetime.now(timezone.utc).isoformat(), "by_ticker": by_ticker},
                )
            except Exception:
                pass

        return cls._apply_scores_to_lists(
            flow_snapshot, by_ticker, etf_pairings, rotation_regime, cb_status, vrp_z
        )

    @classmethod
    def _apply_scores_to_lists(
        cls,
        flow_snapshot: Dict[str, Any],
        opt_by_tk: Dict[str, Dict[str, Any]],
        etf_pairings: List[Dict[str, Any]],
        rotation_regime: str,
        cb_status: str,
        vrp_z: Optional[float],
    ) -> Dict[str, List[Dict[str, Any]]]:
        etf_iv_map = {
            e["etf_ticker"]: e.get("atm_iv30")
            for e in (etf_pairings or [])
            if e.get("atm_iv30") is not None
        }
        rev_cache = None
        try:
            rev_cache = StockCompressedStore.get_macro_liquidity_payload("revisions_breadth_master_v1", max_age_seconds=7 * 86400)
        except Exception:
            pass
        rev_by_tk: Dict[str, Optional[float]] = {}
        if isinstance(rev_cache, dict):
            for r in (rev_cache.get("stock_revisions") or rev_cache.get("current_day_consensus") or []):
                rtk = str(r.get("ticker") or "").upper()
                if rtk:
                    rev_by_tk[rtk] = _sf(r.get("eps_5d_chg_pct"), 2)

        with SessionLocal() as db:
            sector_etf_map = _load_sector_to_etf_map(db)

        def _enrich(row: Dict[str, Any], is_short: bool) -> Dict[str, Any]:
            tk = str(row.get("ticker") or "").upper()
            ch = opt_by_tk.get(tk) or {}
            primary_etf = _resolve_primary_sector_etf(
                row.get("sector"), row.get("industry"), sector_etf_map=sector_etf_map
            )
            etf_iv = etf_iv_map.get(primary_etf) or etf_iv_map.get("SPY")
            stock_iv = _sf(ch.get("atm_iv30"), 2)
            iv_disp = round(stock_iv - float(etf_iv), 2) if (stock_iv is not None and etf_iv is not None) else None

            borrow = IBKRBorrowClient.get_borrow_metrics(tk, allow_refresh=False)
            borrow_fee = _sf((borrow or {}).get("fee_rate_pct"), 2)

            scored = score_stock_options_flow_pairing(
                pfe_5d_pct_adv=row.get("pfe_5d_pct_adv"),
                eisman_bucket=row.get("eisman_bucket") or "CYCLICAL",
                rotation_regime=rotation_regime,
                iv_dispersion_pts=iv_disp,
                rr_25d_skew=_sf(ch.get("rr_25d_skew"), 2),
                call_put_oi_ratio=ch.get("call_put_oi_ratio_30d"),
                revision_signal=rev_by_tk.get(tk),
                insider_net_buy=False,
                borrow_fee_pct=borrow_fee,
                cb_status=cb_status,
                vrp_z=vrp_z,
                is_short_candidate=is_short,
            )
            return {
                **row,
                "primary_sector_etf": primary_etf,
                "stock_atm_iv30": stock_iv,
                "sector_etf_iv30": etf_iv,
                "iv_dispersion_pts": iv_disp,
                "rr_25d_skew": _sf(ch.get("rr_25d_skew"), 2),
                "call_put_oi_ratio_30d": ch.get("call_put_oi_ratio_30d"),
                "unusual_opt_vol_ratio": ch.get("unusual_opt_vol_ratio"),
                "ibkr_borrow_fee_pct": borrow_fee,
                "ibkr_available_shares": (borrow or {}).get("available_shares"),
                "is_short_candidate": is_short,
                **scored,
            }

        pfe_out = [_enrich(r, is_short=False) for r in (flow_snapshot.get("pfe_leaders") or [])[:20]]
        exit_out = [_enrich(r, is_short=True) for r in (flow_snapshot.get("crowded_exits") or [])[:15]]
        nodes_out = [_enrich(r, is_short=False) for r in (flow_snapshot.get("super_nodes") or [])[:15]]
        return {
            "pfe_leaders": pfe_out,
            "crowded_exits": exit_out,
            "super_nodes": nodes_out,
        }

    # -----------------------------------------------------------------------
    # Public Cache-First Endpoints & Snapshot Updaters
    # -----------------------------------------------------------------------
    @classmethod
    def _load_latest_flow_snapshot(cls) -> Dict[str, Any]:
        with SessionLocal() as db:
            row = db.query(CapitalFlowSnapshot).order_by(CapitalFlowSnapshot.as_of_date.desc()).first()
            if row and row.payload_zlib:
                decoded = json.loads(zlib.decompress(bytes(row.payload_zlib)).decode("utf-8"))
                return {
                    **decoded,
                    "growth_flow_z_5d": row.growth_flow_z_5d,
                    "cyclical_flow_z_5d": row.cyclical_flow_z_5d,
                    "safety_flow_z_5d": row.safety_flow_z_5d,
                    "thematic_vs_core_div_z": row.thematic_vs_core_div_z,
                    "leveraged_eod_rebalance_bn": row.leveraged_eod_rebalance_bn,
                    "bear_bull_flow_ratio": row.bear_bull_flow_ratio,
                }
            # Compute once if DB table is empty
            return CapitalFlowsRotationEngine.compute_and_persist_snapshot(db)

    @classmethod
    def get_regime_payload(cls, force_refresh: bool = False) -> Dict[str, Any]:
        if not force_refresh:
            try:
                cached = StockCompressedStore.get_macro_liquidity_payload(
                    _REGIME_MASTER_CACHE_KEY, max_age_seconds=_ttl_seconds(1800)
                )
                if isinstance(cached, dict) and cached.get("rotation_regime"):
                    return cached
            except Exception:
                pass

        flow_snap = cls._load_latest_flow_snapshot()
        gate, spy_dc, vix_20d_max, cor1m_drop = cls._load_index_microstructure_gate()
        spy_rsp_below_50dma = cls._load_spy_rsp_below_50dma()

        gms = None
        buyback_state = None
        cta_state = None
        try:
            batch = StockCompressedStore.get_macro_liquidity_payloads_batch({
                "global_macro_state_master": 7 * 86400,
                "cta_trend_carry_master_v1": 7 * 86400,
                "buybacks_master_payload_v1": 7 * 86400,
            })
            gms = batch.get("global_macro_state_master")
            cta_state = batch.get("cta_trend_carry_master_v1")
            buyback_state = batch.get("buybacks_master_payload_v1")
        except Exception:
            pass

        cls_res = classify_rotation_regime(
            macro_state=gms,
            dual_clock_spy=spy_dc,
            flow_snapshot=flow_snap,
            cta_state=cta_state,
            buyback_state=buyback_state,
            spy_rsp_below_50dma=spy_rsp_below_50dma,
            vix_20d_max=vix_20d_max,
            cor1m_10d_drop_pts=cor1m_drop,
        )

        etf_pairings = cls.compute_etf_options_pairing(
            etf_tickers=None,
            flow_snapshot=flow_snap,
            force_refresh=force_refresh,
        )
        cb_status = cls_res["rule_diagnostics"]["cb_status"]
        stock_groups = cls.compute_stock_options_flow_pairing(
            flow_snapshot=flow_snap,
            etf_pairings=etf_pairings,
            rotation_regime=cls_res["rotation_regime"],
            cb_status=cb_status,
            vrp_z=gate.get("vrp_30d_z_252d"),
            force_refresh=force_refresh,
        )

        top_3 = [
            {
                "ticker": x["ticker"],
                "pfe_5d_pct_adv": x.get("pfe_5d_pct_adv"),
                "eisman_bucket": x.get("eisman_bucket"),
                "pairing_score": x.get("pairing_score"),
                "top_etf": (x.get("top_etfs") or [{}])[0].get("etf"),
                "ibkr_structure": x.get("ibkr_structure"),
            }
            for x in sorted(stock_groups["pfe_leaders"], key=lambda r: r.get("pairing_score", 0), reverse=True)[:3]
        ]

        payload = {
            "status": "ok",
            "as_of_date": flow_snap.get("as_of_date"),
            "as_of_utc": datetime.now(timezone.utc).isoformat(),
            "flow_mode": flow_snap.get("flow_mode"),
            "warmup_days_remaining": flow_snap.get("warmup_days_remaining"),
            "rotation_regime": cls_res["rotation_regime"],
            "mode_code": cls_res["mode_code"],
            "sleeve_flow_z_5d": {
                "growth": flow_snap.get("growth_flow_z_5d"),
                "cyclical": flow_snap.get("cyclical_flow_z_5d"),
                "safety": flow_snap.get("safety_flow_z_5d"),
            },
            "sleeves": flow_snap.get("sleeves") or {},
            "thematic_vs_core_div_z": flow_snap.get("thematic_vs_core_div_z"),
            "leveraged_eod_rebalance_bn": flow_snap.get("leveraged_eod_rebalance_bn"),
            "bear_bull_flow_ratio": flow_snap.get("bear_bull_flow_ratio"),
            "index_microstructure_gate": gate,
            "etf_options_pairings": etf_pairings,
            "pfe_leaders": stock_groups["pfe_leaders"],
            "crowded_exits": stock_groups["crowded_exits"],
            "super_nodes": stock_groups["super_nodes"],
            "top_3_pfe_beneficiaries": top_3,
            "intra_sector_spreads": flow_snap.get("intra_sector_spreads") or [],
            "rule_diagnostics": cls_res["rule_diagnostics"],
            "plain_english_summary": cls_res["plain_english_summary"],
            "actionable_verdict": cls_res["actionable_verdict"],
            "next_trade_advisor": cls_res["next_trade_advisor"],
        }

        try:
            StockCompressedStore.save_macro_liquidity_payload(_REGIME_MASTER_CACHE_KEY, payload)
        except Exception:
            pass

        # Keep CapitalFlowSnapshot.rotation_regime aligned in DB (strictly today/future only; settled past dates immutable)
        try:
            as_of_s = flow_snap.get("as_of_date")
            if as_of_s:
                as_of_dt = date.fromisoformat(str(as_of_s)[:10])
                today_utc = datetime.now(timezone.utc).date()
                with SessionLocal() as db:
                    snap_row = db.query(CapitalFlowSnapshot).filter_by(as_of_date=as_of_dt).first()
                    if snap_row and snap_row.rotation_regime != cls_res["rotation_regime"]:
                        if as_of_dt >= today_utc or not snap_row.rotation_regime:
                            snap_row.rotation_regime = cls_res["rotation_regime"]
                            db.commit()
        except Exception:
            pass

        return payload

    @classmethod
    def get_super_nodes_payload(cls, force_refresh: bool = False) -> Dict[str, Any]:
        reg = cls.get_regime_payload(force_refresh=force_refresh)
        return {
            "status": reg.get("status", "ok"),
            "as_of_date": reg.get("as_of_date"),
            "flow_mode": reg.get("flow_mode"),
            "warmup_days_remaining": reg.get("warmup_days_remaining"),
            "rotation_regime": reg.get("rotation_regime"),
            "mode_code": reg.get("mode_code"),
            "pfe_leaders": reg.get("pfe_leaders") or [],
            "crowded_exits": reg.get("crowded_exits") or [],
            "super_nodes": reg.get("super_nodes") or [],
            "intra_sector_spreads": reg.get("intra_sector_spreads") or [],
            "plain_english_summary": reg.get("plain_english_summary"),
            "actionable_verdict": reg.get("actionable_verdict"),
            "next_trade_advisor": reg.get("next_trade_advisor"),
        }

    @classmethod
    def get_stock_footprint(cls, ticker: str) -> Dict[str, Any]:
        clean_tk = (ticker or "").strip().upper().lstrip("$")
        if not clean_tk:
            return {"status": "DATA_UNAVAILABLE", "error": "No ticker supplied."}

        with SessionLocal() as db:
            latest_wt_subq = (
                db.query(
                    EtfConstituentWeight.etf_ticker.label("tk"),
                    func.max(EtfConstituentWeight.as_of_date).label("max_dt"),
                )
                .group_by(EtfConstituentWeight.etf_ticker)
                .subquery()
            )
            wt_rows = (
                db.query(EtfConstituentWeight)
                .join(
                    latest_wt_subq,
                    (EtfConstituentWeight.etf_ticker == latest_wt_subq.c.tk)
                    & (EtfConstituentWeight.as_of_date == latest_wt_subq.c.max_dt),
                )
                .filter(EtfConstituentWeight.stock_ticker == clean_tk)
                .all()
            )
            if not wt_rows:
                return {
                    "status": "DATA_UNAVAILABLE",
                    "ticker": clean_tk,
                    "holding_etfs": [],
                    "plain_english_summary": f"No tracked institutional ETF holdings found for ${clean_tk} in the latest weekly snapshot.",
                }

            etf_tks = [r.etf_ticker for r in wt_rows]
            latest_fl_subq = (
                db.query(EtfDailyFlow.etf_ticker.label("tk"), func.max(EtfDailyFlow.trade_date).label("max_dt"))
                .filter(EtfDailyFlow.etf_ticker.in_(etf_tks))
                .group_by(EtfDailyFlow.etf_ticker)
                .subquery()
            )
            aum_map = {
                r.etf_ticker: float(r.aum_usd or 0.0)
                for r in db.query(EtfDailyFlow).join(
                    latest_fl_subq,
                    (EtfDailyFlow.etf_ticker == latest_fl_subq.c.tk)
                    & (EtfDailyFlow.trade_date == latest_fl_subq.c.max_dt),
                ).all()
            }

        # Pull cached regime master for pre-computed PFE, IV dispersion & 5D flow map
        reg_cached = None
        try:
            reg_cached = StockCompressedStore.get_macro_liquidity_payload(_REGIME_MASTER_CACHE_KEY, max_age_seconds=7 * 86400)
        except Exception:
            pass

        matched_stock = None
        if isinstance(reg_cached, dict):
            for lst_key in ("super_nodes", "pfe_leaders", "crowded_exits"):
                for item in (reg_cached.get(lst_key) or []):
                    if str(item.get("ticker", "")).upper() == clean_tk:
                        matched_stock = item
                        break
                if matched_stock:
                    break

        etf_flow_5d_map: Dict[str, float] = {}
        universe: Dict[str, Dict[str, Any]] = {}
        try:
            with SessionLocal() as db:
                universe = InstitutionalEtfClient.get_universe(db)
                sleeve_members: Dict[str, List[str]] = {}
                for ut, umeta in universe.items():
                    sl = str(umeta.get("sleeve") or "CORE_INDEX")
                    sleeve_members.setdefault(sl, []).append(ut)
                snap_r = db.query(CapitalFlowSnapshot).order_by(CapitalFlowSnapshot.as_of_date.desc()).first()
                if snap_r and snap_r.payload_zlib:
                    dec = json.loads(zlib.decompress(bytes(snap_r.payload_zlib)).decode("utf-8"))
                    for sl_k, sl_v in (dec.get("sleeves") or {}).items():
                        mem = sleeve_members.get(sl_k) or []
                        if mem and sl_v.get("flow_5d_bn") is not None:
                            per_etf = (float(sl_v["flow_5d_bn"]) * 1e9) / max(1, len(mem))
                            for m_tk in mem:
                                etf_flow_5d_map.setdefault(m_tk, per_etf)
        except Exception:
            pass

        holding_etfs: List[Dict[str, Any]] = []
        total_implied_5d_usd = 0.0
        total_etf_owned_usd = 0.0
        for r in wt_rows:
            meta = universe.get(r.etf_ticker) or {}
            wt = float(r.weight_pct or 0.0)
            fl5 = float(etf_flow_5d_map.get(r.etf_ticker, 0.0))
            implied = (wt / 100.0) * fl5
            total_implied_5d_usd += implied
            total_etf_owned_usd += (wt / 100.0) * aum_map.get(r.etf_ticker, 0.0)
            holding_etfs.append({
                "etf_ticker": r.etf_ticker,
                "sleeve": meta.get("sleeve", "CORE_INDEX"),
                "weight_pct": round(wt, 2),
                "as_of_date": r.as_of_date.isoformat() if r.as_of_date else None,
                "etf_5d_flow_m": round(fl5 / 1e6, 1) if fl5 else None,
                "implied_stock_flow_m": round(implied / 1e6, 2) if fl5 else None,
            })
        holding_etfs.sort(key=lambda x: x["weight_pct"], reverse=True)

        borrow = IBKRBorrowClient.get_borrow_metrics(clean_tk, allow_refresh=False)
        borrow_fee = _sf((borrow or {}).get("fee_rate_pct"), 2)

        pfe_val = (matched_stock or {}).get("pfe_5d_pct_adv")
        crowd_val = (matched_stock or {}).get("crowd_ratio_pct")
        eisman_bucket = (matched_stock or {}).get("eisman_bucket") or "UNCLASSIFIED"
        iv_disp = (matched_stock or {}).get("iv_dispersion_pts")
        primary_etf = (matched_stock or {}).get("primary_sector_etf") or (holding_etfs[0]["etf_ticker"] if holding_etfs else "SPY")

        # Enrich with latest weight drift (4W/12W bps) & convergence_status from RotationTransitionLedger
        weight_drift_4w_bps = (matched_stock or {}).get("weight_drift_4w_bps")
        weight_drift_12w_bps = (matched_stock or {}).get("weight_drift_12w_bps")
        drift_status = (matched_stock or {}).get("drift_status")
        convergence_status = "DATA_UNAVAILABLE"
        try:
            try:
                from app.models.db_models import RotationTransitionLedger
            except ImportError:
                from backend.app.models.db_models import RotationTransitionLedger
            with SessionLocal() as db:
                led = db.query(RotationTransitionLedger).order_by(RotationTransitionLedger.as_of_date.desc()).first()
                if led and led.convergence_status:
                    convergence_status = str(led.convergence_status).upper()
        except Exception:
            pass
        if weight_drift_4w_bps is None and isinstance(reg_cached, dict):
            dr = (reg_cached.get("weight_drift_summary") or {})
            if isinstance(dr, dict):
                entry = dr.get(clean_tk)
                if isinstance(entry, dict):
                    weight_drift_4w_bps = entry.get("weight_drift_4w_bps")
                    weight_drift_12w_bps = entry.get("weight_drift_12w_bps")
                    drift_status = entry.get("drift_status")

        return {
            "status": "ok",
            "ticker": clean_tk,
            "rotation_regime": (reg_cached or {}).get("rotation_regime", "UNKNOWN"),
            "convergence_status": convergence_status,
            "eisman_bucket": eisman_bucket,
            "etf_count": len(holding_etfs),
            "overlap_count_2pct": sum(1 for h in holding_etfs if h["weight_pct"] >= 2.0),
            "pfe_5d_pct_adv": pfe_val,
            "crowd_ratio_pct": crowd_val,
            "weight_drift_4w_bps": weight_drift_4w_bps,
            "weight_drift_12w_bps": weight_drift_12w_bps,
            "drift_status": drift_status or "DATA_UNAVAILABLE",
            "implied_5d_etf_flow_m": round(total_implied_5d_usd / 1e6, 2),
            "etf_owned_usd_m": round(total_etf_owned_usd / 1e6, 1),
            "primary_sector_etf": primary_etf,
            "iv_dispersion_pts": iv_disp,
            "stock_atm_iv30": (matched_stock or {}).get("stock_atm_iv30"),
            "sector_etf_iv30": (matched_stock or {}).get("sector_etf_iv30"),
            "pairing_score": (matched_stock or {}).get("pairing_score"),
            "ibkr_structure": (matched_stock or {}).get("ibkr_structure"),
            "ibkr_borrow_fee_pct": borrow_fee,
            "holding_etfs": holding_etfs,
            "plain_english_summary": (
                f"${clean_tk} is held across {len(holding_etfs)} tracked institutional ETFs "
                f"(top weight: {holding_etfs[0]['etf_ticker']} at {holding_etfs[0]['weight_pct']}%) "
                f"with {eisman_bucket} intra-sector classification."
            ),
            "actionable_verdict": (
                (matched_stock or {}).get("ibkr_structure")
                or f"Monitor {primary_etf} flows for passive reallocation pressure into ${clean_tk}."
            ),
            "next_trade_advisor": [
                f"Cross-check {primary_etf} Pairing Signal inside /trade-ideas-2 -> Capital Flows & Super-Nodes.",
                f"Compare ${clean_tk} IV Dispersion vs. {primary_etf} before choosing shares vs. vertical spreads.",
                "Verify IBKR short borrow fee (< 10%) before entering any crowded-exit short.",
            ],
        }
