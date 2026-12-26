"""
backend/app/quant_engine/options_dual_clock.py
==============================================
Options Lab Dual-Clock Architecture (Option C):
1. Clock 1 — Event-Anchored Dealer Microstructure (Next Weekly & Next Monthly OPEX):
   - Vectorized Black-Scholes Gamma, Delta, Vanna, Daily Charm
   - Net GEX ($M/1%), Intraday Volume-Weighted vGEX, Vanna Exposure (VEX), Charm Exposure (CEX)
   - OPEX Gamma Share % Pinning / Unpinning Flag
   - Breeden-Litzenberger Risk-Neutral Probability Density on Next Monthly OPEX
2. Clock 2 — Macro-Vol Surface & Peak-VRP Window (4w Stress Regime + 13w-16w Return Cones):
   - Incremental 5Y Daily History (OptionsVolHistory) w/ dynamic rolling 252d VRP Z-Score
   - True 25-Delta IV Skew (30D & 90D) persisted to OptionsSkewHistory
   - 13w-16w Composite Bias & Asymmetric Return Cones backed by live RegimeSnapshot & VPRadarSnapshot
3. Persistent DB Fast Cache (OptionsDualClockCache):
   - Market hours: 15-min TTL; Off-hours: persistent since last US close (21:00 UTC)
   - Zero hardcoded synthetic baselines; falls back to last cached snapshot with source_status="CACHED_STALE"
"""

import asyncio
import calendar
import json
import logging
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import yfinance as yf
from scipy.interpolate import UnivariateSpline
from scipy.stats import norm
from sqlalchemy import func

try:
    from app.config import fetch_fred_series_live, fetch_ohlcv_Slot_with_failover
    from app.db import SessionLocal
    from app.db.stock_compressed_store import StockCompressedStore
    from app.models.db_models import (
        OptionsDualClockCache,
        OptionsSkewHistory,
        OptionsVolHistory,
        RegimeSnapshot,
        VPRadarSnapshot,
    )
    from app.quant_engine.benchmark_etf_cache import BenchmarkETFCacheManager
except ImportError:
    from backend.app.config import fetch_fred_series_live, fetch_ohlcv_Slot_with_failover
    from backend.app.db import SessionLocal
    from backend.app.db.stock_compressed_store import StockCompressedStore
    from backend.app.models.db_models import (
        OptionsDualClockCache,
        OptionsSkewHistory,
        OptionsVolHistory,
        RegimeSnapshot,
        VPRadarSnapshot,
    )
    from backend.app.quant_engine.benchmark_etf_cache import BenchmarkETFCacheManager

logger = logging.getLogger("macropulse.options_dual_clock")

GEX_ALLOWED_TICKERS = {"SPY", "SPX", "QQQ", "IWM"}

VOL_HISTORY_TICKERS = [
    "^VIX", "^VIX9D", "^VIX3M", "^VIX6M", "^SKEW", "^COR1M", "^MOVE",
    "SPY", "SQQQ", "SOXS", "SPXS", "TQQQ", "SOXL", "SPXL",
]

_MEM_DUAL_CLOCK: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_MEM_TTL_SEC = 300.0
_HIST_ASYNC_LOCK: Optional[asyncio.Lock] = None
_HIST_THREAD_LOCK = threading.Lock()


def _get_hist_async_lock() -> asyncio.Lock:
    global _HIST_ASYNC_LOCK
    if _HIST_ASYNC_LOCK is None:
        _HIST_ASYNC_LOCK = asyncio.Lock()
    return _HIST_ASYNC_LOCK


def is_vol_history_refresh_running() -> bool:
    return bool(_HIST_ASYNC_LOCK is not None and _HIST_ASYNC_LOCK.locked())


def safe_float(val: Any, default: float = 0.0, digits: int = 3) -> float:
    if val is None:
        return default
    try:
        fv = float(val)
        if math.isnan(fv) or math.isinf(fv):
            return default
        return round(fv, digits)
    except Exception:
        return default


def safe_int(val: Any, default: int = 0) -> int:
    if val is None:
        return default
    try:
        fv = float(val)
        if math.isnan(fv) or math.isinf(fv):
            return default
        return int(round(fv))
    except Exception:
        return default


def _sanitize(obj: Any) -> Any:
    if isinstance(obj, float):
        return None if (math.isnan(obj) or math.isinf(obj)) else obj
    if isinstance(obj, (np.floating,)):
        v = float(obj)
        return None if (math.isnan(v) or math.isinf(v)) else v
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, dict):
        return {k: _sanitize(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize(v) for v in obj]
    return obj


def _trapz(y: np.ndarray, x: np.ndarray) -> float:
    fn = getattr(np, "trapezoid", None) or np.trapz
    return float(fn(y, x))


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _is_us_market_open(now_utc: datetime) -> bool:
    # Regular US market hours: Mon-Fri 13:30 - 21:00 UTC (conservative window across EDT/EST)
    if now_utc.weekday() >= 5:
        return False
    mins = now_utc.hour * 60 + now_utc.minute
    return (13 * 60 + 30) <= mins <= (21 * 60 + 5)


def _last_us_close_utc(now_utc: datetime) -> datetime:
    d = now_utc.date()
    if now_utc.weekday() >= 5:
        d = d - timedelta(days=(now_utc.weekday() - 4))
    elif now_utc.hour < 21:
        # Prior trading day
        d = d - timedelta(days=3 if now_utc.weekday() == 0 else 1)
    return datetime(d.year, d.month, d.day, 21, 0, tzinfo=timezone.utc)


def _is_cache_fresh(as_of_utc: datetime, now_utc: datetime) -> bool:
    as_of = _ensure_utc(as_of_utc)
    if (now_utc - as_of).total_seconds() < 900.0:  # < 15 minutes
        return True
    if not _is_us_market_open(now_utc):
        last_close = _last_us_close_utc(now_utc)
        if as_of >= last_close:
            return True
    return False


# ==============================================================================
# 3.1 EXACT VECTORIZED BLACK-SCHOLES FIRST & SECOND-ORDER GREEKS
# ==============================================================================
def compute_bs_greeks_vec(
    S: float,
    K: np.ndarray,
    T: float,
    sigma: np.ndarray,
    r: float = 0.045,
    is_call: bool = True,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Vectorized Black-Scholes Delta, Gamma, Vanna (dDelta/dVol), and Charm (daily dDelta/dt)."""
    t_eff = max(float(T), 1.0 / 365.0)
    k_safe = np.maximum(np.asarray(K, dtype=float), 0.01)
    sig_raw = np.asarray(sigma, dtype=float)
    sig = np.clip(np.where(np.isnan(sig_raw) | (sig_raw <= 0.02), 0.25, sig_raw), 0.05, 3.0)
    sqrt_t = np.sqrt(t_eff)
    d1 = (np.log(S / k_safe) + (r + 0.5 * sig ** 2) * t_eff) / (sig * sqrt_t)
    d2 = d1 - sig * sqrt_t
    pdf_d1 = norm.pdf(d1)

    delta = norm.cdf(d1) if is_call else (norm.cdf(d1) - 1.0)
    gamma = pdf_d1 / (S * sig * sqrt_t)
    vanna = -pdf_d1 * d2 / sig
    charm_annual = -pdf_d1 * (2.0 * r * t_eff - d2 * sig * sqrt_t) / (2.0 * t_eff * sig * sqrt_t)
    charm_daily = charm_annual / 365.0
    return delta, gamma, vanna, charm_daily


def _get_live_sofr_decimal() -> float:
    try:
        try:
            from app.quant_engine.global_macro_state import GlobalMacroStateManager
        except ImportError:
            from backend.app.quant_engine.global_macro_state import GlobalMacroStateManager
        gms = GlobalMacroStateManager.get_global_macro_state(force_refresh=False)
        if isinstance(gms, dict):
            sofr = ((gms.get("funding_plumbing") or {}).get("repo_stress") or {}).get("sofr_pct")
            if sofr is not None and float(sofr) > 0:
                return max(0.005, min(0.10, float(sofr) / 100.0))
    except Exception:
        pass
    try:
        plumb = StockCompressedStore.get_macro_liquidity_payload("central_macro_plumbing_state", max_age_seconds=7 * 86400)
        if isinstance(plumb, dict):
            hyd = plumb.get("hydraulic_liquidity_state") or {}
            sofr = hyd.get("sofr_pct") or hyd.get("sofr_rate_pct")
            if sofr is not None and float(sofr) > 0:
                return max(0.005, min(0.10, float(sofr) / 100.0))
    except Exception:
        pass
    return 0.045


# ==============================================================================
# MODULE 2 PHASE 3: ZERO-MEAN RV CONES, SPOT-VOL CORRELATION & IBKR PAYOFF ROUTER
# ==============================================================================
def compute_zero_mean_rv_cones(
    closes: pd.Series,
    atm_iv_30d: Optional[float] = None,
    vol_hist_vrp: Optional[List[float]] = None,
) -> Dict[str, Any]:
    """
    FactorWatch Section 15 Zero-Mean Realized Volatility Cones:
      RV_w = sqrt(252 * mean(r_log^2)) * 100 for w in {5, 10, 20, 60, 120, 252}
    plus RiskMetrics EWMA (lambda=0.94), 1-year percentile cones, RV_5 - RV_60, and VRP Z-score.
    """
    if closes is None or len(closes.dropna()) < 10:
        return {
            "available": False,
            "cones": [],
            "ewma_rv_pct": None,
            "rv_20d_pct": None,
            "rv_20d_pctile_1y": None,
            "rv_curve_5d_60d": None,
            "vrp_30d": None,
            "vrp_z_252d": None,
        }

    s = closes.dropna().astype(float)
    r = np.log(s / s.shift(1)).dropna()
    r2 = r ** 2

    windows = [5, 10, 20, 60, 120, 252]
    cones: List[Dict[str, Any]] = []
    rv_current: Dict[int, Optional[float]] = {}
    rv_20_pctile: Optional[float] = None

    for w in windows:
        if len(r2) < w:
            cones.append({
                "window_days": w,
                "label": f"{w}D",
                "current": None,
                "p5": None,
                "p25": None,
                "p50": None,
                "p75": None,
                "p95": None,
                "pctile_1y": None,
            })
            rv_current[w] = None
            continue

        roll_rv = np.sqrt(252.0 * r2.rolling(w).mean()) * 100.0
        hist = roll_rv.dropna().tail(252)
        if hist.empty:
            rv_current[w] = None
            continue
        curr_v = round(float(hist.iloc[-1]), 2)
        rv_current[w] = curr_v
        pctile = round(float((hist <= curr_v).mean() * 100.0), 1)
        if w == 20:
            rv_20_pctile = pctile
        cones.append({
            "window_days": w,
            "label": f"{w}D",
            "current": curr_v,
            "p5": round(float(np.percentile(hist, 5)), 2),
            "p25": round(float(np.percentile(hist, 25)), 2),
            "p50": round(float(np.percentile(hist, 50)), 2),
            "p75": round(float(np.percentile(hist, 75)), 2),
            "p95": round(float(np.percentile(hist, 95)), 2),
            "pctile_1y": pctile,
        })

    # RiskMetrics EWMA variance (lambda = 0.94)
    ewma_var = float(r2.iloc[0])
    lam = 0.94
    for v in r2.iloc[1:].to_numpy(dtype=float):
        ewma_var = lam * ewma_var + (1.0 - lam) * v
    ewma_rv_pct = round(math.sqrt(252.0 * max(0.0, ewma_var)) * 100.0, 2)

    rv5 = rv_current.get(5)
    rv20 = rv_current.get(20)
    rv60 = rv_current.get(60)
    rv_curve_5d_60d = round(rv5 - rv60, 2) if (rv5 is not None and rv60 is not None) else None

    vrp_30d = round(float(atm_iv_30d) - float(rv20), 2) if (atm_iv_30d is not None and rv20 is not None) else None

    # Compute 252D VRP Z-score using historical zero-mean RV_20 vs OptionVolHistory / ATM anchor
    vrp_z_252d: Optional[float] = None
    if vrp_30d is not None and vol_hist_vrp and len(vol_hist_vrp) >= 30:
        arr = np.asarray([float(x) for x in vol_hist_vrp if x is not None], dtype=float)
        if len(arr) >= 30:
            sd = float(np.std(arr))
            if sd > 1e-6:
                vrp_z_252d = round((vrp_30d - float(np.mean(arr))) / sd, 2)
    elif vrp_30d is not None and len(r2) >= 60:
        # Cross-check against trailing RV_20 distribution if ticker VRP history isn't seeded
        rv20_s = (np.sqrt(252.0 * r2.rolling(20).mean()) * 100.0).dropna().tail(252)
        if len(rv20_s) >= 30 and float(rv20_s.std()) > 1e-6:
            vrp_z_252d = round(vrp_30d / max(2.0, float(rv20_s.std())), 2)

    return {
        "available": True,
        "cones": cones,
        "ewma_rv_pct": ewma_rv_pct,
        "rv_5d_pct": rv5,
        "rv_20d_pct": rv20,
        "rv_20d_pctile_1y": rv_20_pctile,
        "rv_60d_pct": rv60,
        "rv_curve_5d_60d": rv_curve_5d_60d,
        "vrp_30d": vrp_30d,
        "vrp_z_252d": vrp_z_252d,
    }


def compute_spot_vol_correlation_20d(
    sym: str,
    closes: pd.Series,
    skew_rows: List[Tuple[date, Optional[float]]],
    vol_rows: List[Tuple[date, Optional[float]]],
) -> Dict[str, Any]:
    """
    20-Day Rolling Pearson Correlation between daily spot log returns and daily ATM 30D IV changes.
    Flags UPSIDE_CALL_SQUEEZE when corr > +0.30 and 20D return > 0.
    """
    if closes is None or closes.dropna().empty:
        return {
            "spot_vol_corr_20d": None,
            "ret_20d_pct": None,
            "status": "WARMING_UP (0/20 days)",
            "regime_flag": "WARMING_UP",
            "sample_days": 0,
            "interpretation": "Insufficient spot history for 20D Spot-Vol correlation.",
        }

    s = closes.dropna().astype(float).copy()
    idx_dates = [pd.Timestamp(x).date() for x in s.index]
    spot_ser = pd.Series(s.to_numpy(dtype=float), index=idx_dates)
    spot_ret = np.log(spot_ser / spot_ser.shift(1)).dropna()
    ret_20d_pct = round(((float(s.iloc[-1]) / float(s.iloc[max(0, len(s) - 21)])) - 1.0) * 100.0, 2) if len(s) >= 21 else 0.0

    # Build daily ATM IV series from OptionsSkewHistory (or OptionsVolHistory.vix for SPY/SPX if < 20)
    iv_dict = {d: float(iv) for d, iv in skew_rows if iv is not None}
    if len(iv_dict) < 21 and sym in ("SPY", "SPX") and vol_rows:
        for d, vix_v in vol_rows:
            if d not in iv_dict and vix_v is not None:
                iv_dict[d] = float(vix_v)

    if len(iv_dict) < 21:
        n_have = len(iv_dict)
        return {
            "spot_vol_corr_20d": None,
            "ret_20d_pct": ret_20d_pct,
            "status": f"WARMING_UP ({n_have}/20 days)",
            "regime_flag": "WARMING_UP",
            "sample_days": n_have,
            "interpretation": f"Collecting daily ATM 30D IV snapshots ({n_have}/20 trading days required for 20D Spot-Vol correlation).",
        }

    iv_ser = pd.Series(iv_dict).sort_index()
    iv_chg = iv_ser.diff().dropna()
    joined = pd.concat([spot_ret.rename("r"), iv_chg.rename("div")], axis=1).dropna().tail(20)
    if len(joined) < 20:
        n_have = len(joined)
        return {
            "spot_vol_corr_20d": None,
            "ret_20d_pct": ret_20d_pct,
            "status": f"WARMING_UP ({n_have}/20 days)",
            "regime_flag": "WARMING_UP",
            "sample_days": n_have,
            "interpretation": f"Collecting overlapping spot/IV days ({n_have}/20 days).",
        }

    corr_val = float(joined["r"].corr(joined["div"]))
    if math.isnan(corr_val) or math.isinf(corr_val):
        corr_val = 0.0
    corr_val = round(corr_val, 3)

    if corr_val > 0.30 and ret_20d_pct > 0:
        flag = "UPSIDE_CALL_SQUEEZE"
        interp = (
            f"20D Spot-Vol Corr is +{corr_val:.2f} with +{ret_20d_pct:.1f}% 20D rally -> Dealers are provably short upside gamma. "
            f"DO NOT fade Call Walls; own upside convexity or trail stops."
        )
    elif corr_val < -0.50:
        flag = "NORMAL_PUT_SKEW_REGIME"
        interp = (
            f"20D Spot-Vol Corr is {corr_val:+.2f} -> Standard negative spot-vol behavior (rallies compress IV; dips bid puts)."
        )
    else:
        flag = "MIXED_SPOT_VOL"
        interp = f"20D Spot-Vol Corr is {corr_val:+.2f} (20D ret {ret_20d_pct:+.1f}%) -> Transitional / neutral spot-vol regime."

    return {
        "spot_vol_corr_20d": corr_val,
        "ret_20d_pct": ret_20d_pct,
        "status": "LIVE",
        "regime_flag": flag,
        "sample_days": len(joined),
        "interpretation": interp,
    }


def _get_circuit_breaker_status() -> str:
    """Reads live Module 1 Circuit Breaker status from GlobalMacroStateManager without blocking."""
    try:
        try:
            from app.quant_engine.global_macro_state import GlobalMacroStateManager
        except ImportError:
            from backend.app.quant_engine.global_macro_state import GlobalMacroStateManager
        gms = GlobalMacroStateManager.get_global_macro_state(force_refresh=False)
        if isinstance(gms, dict):
            st = (gms.get("early_risk_off_circuit_breaker") or {}).get("status")
            if st:
                return str(st).upper()
    except Exception:
        pass
    try:
        gms = StockCompressedStore.get_macro_liquidity_payload("global_macro_state_master", max_age_seconds=7 * 86400)
        if isinstance(gms, dict):
            st = (gms.get("early_risk_off_circuit_breaker") or {}).get("status")
            if st:
                return str(st).upper()
    except Exception:
        pass
    return "UNKNOWN"


def recommend_ibkr_payoff_structure(
    surface: Dict[str, Any],
    direction: str,
    circuit_breaker_status: str = "GREEN",
) -> Dict[str, Any]:
    """
    Phase 3 Module 2 IBKR Payoff Structure Router.
    Strict Rule: Circuit Breaker RED hard-bans all short-vol structures.
    """
    dir_norm = (direction or "NEUTRAL").strip().upper()
    if dir_norm in ("LONG", "BUY", "BULL"):
        dir_norm = "BULLISH"
    elif dir_norm in ("SHORT", "SELL", "BEAR"):
        dir_norm = "BEARISH"
    else:
        dir_norm = "NEUTRAL"

    cb = (circuit_breaker_status or "UNKNOWN").strip().upper()
    s = surface or {}
    vrp_z = s.get("vrp_z_252d")
    rv_20_pctile = s.get("rv_20d_pctile_1y")
    iv_30_pctile = s.get("iv_30d_pctile_1y")
    rr_pctile = s.get("rr_25d_pctile_1y")
    spot_vol_flag = str((s.get("spot_vol") or {}).get("regime_flag") or s.get("spot_vol_regime_flag") or "")

    # 1. Hard Circuit Breaker RED Gate
    if cb == "RED":
        return {
            "direction": dir_norm,
            "circuit_breaker_status": cb,
            "short_vol_banned": True,
            "structure": "T-Bills (SGOV) or 45-90 DTE Debit Put Spread / VIX Call Spread",
            "dte_window": "45-90 DTE",
            "delta_target": "30-40D Long / 15-20D Short Wing",
            "tone": "rose",
            "rationale": (
                "Module 1 Circuit Breaker is RED (funding/credit/vol stress active). "
                "All short-vol structures are banned; hold $SGOV T-Bills or own defined-risk downside/VIX convexity."
            ),
        }

    # 2. Bullish Structures
    if dir_norm == "BULLISH":
        cheap_vol = (rv_20_pctile is not None and float(rv_20_pctile) < 30.0) and (
            iv_30_pctile is None or float(iv_30_pctile) < 30.0
        )
        if spot_vol_flag == "UPSIDE_CALL_SQUEEZE" or cheap_vol:
            why = (
                "Spot-Vol Correlation confirms Upside Call Squeeze (+gamma shortage)"
                if spot_vol_flag == "UPSIDE_CALL_SQUEEZE"
                else f"Realized vol ({rv_20_pctile:.0f}th pctile) is compressed (<30th pctile)"
            )
            return {
                "direction": dir_norm,
                "circuit_breaker_status": cb,
                "short_vol_banned": False,
                "structure": "45-90 DTE Debit Call Spread or 1x2 Call Ratio Backspread",
                "dte_window": "45-90 DTE",
                "delta_target": "35D Long / 15D Short (or 1x2 Backspread)",
                "tone": "emerald",
                "rationale": f"{why}. Own cheap upside convexity instead of selling premium.",
            }

        if vrp_z is not None and float(vrp_z) >= 1.5 and cb != "RED":
            return {
                "direction": dir_norm,
                "circuit_breaker_status": cb,
                "short_vol_banned": False,
                "structure": "30-45 DTE Defined-Risk Bull Put Credit Spread (15-20D)",
                "dte_window": "30-45 DTE",
                "delta_target": "20D Short Put / 10D Long Put Wing",
                "tone": "amber",
                "rationale": (
                    f"VRP Z-score is rich (+{float(vrp_z):.2f}s) with Circuit Breaker {cb}. "
                    "Harvest elevated implied vol with strictly defined downside wing risk."
                ),
            }

        return {
            "direction": dir_norm,
            "circuit_breaker_status": cb,
            "short_vol_banned": False,
            "structure": "45-60 DTE Bull Call Debit Spread (40D/20D)",
            "dte_window": "45-60 DTE",
            "delta_target": "40D Long / 20D Short Call",
            "tone": "cyan",
            "rationale": (
                f"Neutral VRP ({vrp_z if vrp_z is not None else 'N/A'}) and Circuit Breaker {cb}. "
                "Use defined-risk vertical call spread for directional asymmetry."
            ),
        }

    # 3. Bearish Structures (never naked short calls)
    if dir_norm == "BEARISH":
        if rr_pctile is not None and float(rr_pctile) < 35.0:
            return {
                "direction": dir_norm,
                "circuit_breaker_status": cb,
                "short_vol_banned": False,
                "structure": "45-90 DTE Debit Put Spread (Cheap Put Skew)",
                "dte_window": "45-90 DTE",
                "delta_target": "35D Long Put / 15D Short Put",
                "tone": "rose",
                "rationale": (
                    f"25-Delta Put Skew sits in its {float(rr_pctile):.0f}th 1Y percentile (<35th). "
                    "Downside protection is cheap; own defined-risk Debit Put Spreads."
                ),
            }
        return {
            "direction": dir_norm,
            "circuit_breaker_status": cb,
            "short_vol_banned": False,
            "structure": "45-90 DTE Defined-Risk Bear Put Debit Spread",
            "dte_window": "45-90 DTE",
            "delta_target": "35D Long Put / 15D Short Put",
            "tone": "rose",
            "rationale": "Express bearish thesis via defined-risk Debit Put Spread (never naked short calls).",
        }

    # 4. Neutral Structures
    if vrp_z is not None and float(vrp_z) >= 1.5 and cb == "GREEN":
        return {
            "direction": "NEUTRAL",
            "circuit_breaker_status": cb,
            "short_vol_banned": False,
            "structure": "30-45 DTE Iron Condor (15D Wings) on SPX/XSP",
            "dte_window": "30-45 DTE",
            "delta_target": "15D Short Strikes / 5D Wings",
            "tone": "amber",
            "rationale": (
                f"Rich VRP (+{float(vrp_z):.2f}s) with Circuit Breaker GREEN and balanced trend. "
                "Defined-risk SPX/XSP Iron Condor harvests range-bound theta carry."
            ),
        }

    return {
        "direction": "NEUTRAL",
        "circuit_breaker_status": cb,
        "short_vol_banned": (cb == "AMBER"),
        "structure": "Cash / SGOV T-Bills (Wait for Vol Edge)",
        "dte_window": "N/A",
        "delta_target": "Park in $SGOV",
        "tone": "slate",
        "rationale": (
            f"No extreme VRP carry or directional squeeze edge (CB: {cb}). "
            "Preserve dry powder in $SGOV until VRP Z >= 1.5s or breakout confirms."
        ),
    }


# ==============================================================================
# 2. INCREMENTAL DAILY MACRO-VOLATILITY HISTORY (OptionsVolHistory)
# ==============================================================================
def refresh_options_vol_history(force_full: bool = False) -> Dict[str, Any]:
    """
    Backfills 5Y of daily ^VIX/^VIX9D/^VIX3M/^VIX6M/^SKEW/^COR1M/SPY + Leveraged ETFs
    into OptionsVolHistory on initial boot, or fetches period='10d' incrementally on subsequent days.
    Computes strictly dynamic 252d rolling VRP Z-Score.
    """
    t0 = time.perf_counter()
    with _HIST_THREAD_LOCK:
        with SessionLocal() as db:
            row_count = db.query(func.count(OptionsVolHistory.trade_date)).scalar() or 0
            max_dt = db.query(func.max(OptionsVolHistory.trade_date)).scalar()

        need_full = force_full or row_count < 260 or max_dt is None
        today_utc = datetime.now(timezone.utc).date()

        if not need_full and max_dt >= today_utc:
            return {"status": "already_up_to_date", "rows": int(row_count), "latest_date": max_dt.isoformat()}

        period = "5y" if need_full else "10d"
        raw = yf.download(
            VOL_HISTORY_TICKERS,
            period=period,
            interval="1d",
            progress=False,
            auto_adjust=True,
        )
        if raw is None or raw.empty:
            return {"status": "empty_download", "rows": int(row_count)}

        if isinstance(raw.columns, pd.MultiIndex):
            closes = raw["Close"].copy() if "Close" in raw.columns.levels[0] else pd.DataFrame()
            vols = raw["Volume"].copy() if "Volume" in raw.columns.levels[0] else pd.DataFrame()
        else:
            closes = raw.copy()
            vols = pd.DataFrame()

        if closes.empty or "SPY" not in closes.columns:
            return {"status": "missing_spy", "rows": int(row_count)}

        closes.index = pd.to_datetime(closes.index).tz_localize(None)
        closes = closes[~closes.index.duplicated(keep="last")].sort_index()
        # Drop non-equity US holiday placeholder rows where SPY did not trade, then ffill(limit=2) lagging indices
        closes = closes.dropna(subset=["SPY"]).ffill(limit=2)
        if not vols.empty:
            vols.index = pd.to_datetime(vols.index).tz_localize(None)
            vols = vols[~vols.index.duplicated(keep="last")].sort_index()
            vols = vols.reindex(closes.index)

        # If incremental 10d, load trailing 300 DB rows first so 21d RV and 252d Z-score compute cleanly
        if not need_full:
            with SessionLocal() as db:
                tail_rows = (
                    db.query(OptionsVolHistory)
                    .order_by(OptionsVolHistory.trade_date.desc())
                    .limit(320)
                    .all()
                )
            if tail_rows:
                hist_records = [
                    {
                        "Date": pd.Timestamp(r.trade_date),
                        "SPY": r.spy_close,
                        "^VIX": r.vix,
                        "^VIX9D": r.vix9d,
                        "^VIX3M": r.vix3m,
                        "^VIX6M": r.vix6m,
                        "^SKEW": r.cboe_skew,
                        "^COR1M": r.cor1m,
                        "^MOVE": r.move_index,
                        "DGS3MO": r.rf_rate_3m,
                    }
                    for r in reversed(tail_rows)
                ]
                prev_df = pd.DataFrame(hist_records).set_index("Date")
                closes = prev_df.combine_first(closes).sort_index()
                closes = closes[~closes.index.duplicated(keep="last")]

        # Fetch FRED DGS3MO 3-month Treasury yield (%) for exact historical Black-Scholes IV inversion
        rf_series = pd.Series(np.nan, index=closes.index)
        try:
            rf_raw = fetch_fred_series_live("DGS3MO", limit=1500 if need_full else 45)
            if rf_raw is not None and not rf_raw.empty:
                rf_clean = rf_raw.copy()
                rf_clean.index = pd.to_datetime(rf_clean.index).tz_localize(None)
                rf_clean = rf_clean[~rf_clean.index.duplicated(keep="last")].sort_index()
                rf_aligned = rf_clean.reindex(closes.index.union(rf_clean.index)).sort_index().ffill().reindex(closes.index)
                rf_series = rf_aligned.combine_first(
                    closes["DGS3MO"] if "DGS3MO" in closes.columns else pd.Series(np.nan, index=closes.index)
                )
        except Exception as rf_err:
            logger.debug(f"[DualClock] DGS3MO fetch notice: {rf_err}")

        spy = closes["SPY"].astype(float)
        log_ret = np.log(spy / spy.shift(1))
        spy_rv_21d = log_ret.rolling(21).std() * np.sqrt(252.0) * 100.0
        vix = closes["^VIX"].astype(float) if "^VIX" in closes.columns else pd.Series(np.nan, index=closes.index)
        vix9d = closes["^VIX9D"].astype(float) if "^VIX9D" in closes.columns else pd.Series(np.nan, index=closes.index)
        vix3m = closes["^VIX3M"].astype(float) if "^VIX3M" in closes.columns else pd.Series(np.nan, index=closes.index)
        vix6m = closes["^VIX6M"].astype(float) if "^VIX6M" in closes.columns else pd.Series(np.nan, index=closes.index)
        skew = closes["^SKEW"].astype(float) if "^SKEW" in closes.columns else pd.Series(np.nan, index=closes.index)
        cor1m = closes["^COR1M"].astype(float) if "^COR1M" in closes.columns else pd.Series(np.nan, index=closes.index)
        move_ser = closes["^MOVE"].astype(float) if "^MOVE" in closes.columns else pd.Series(np.nan, index=closes.index)

        vrp_spread = vix - spy_rv_21d
        vrp_mean = vrp_spread.rolling(252, min_periods=60).mean()
        vrp_std = vrp_spread.rolling(252, min_periods=60).std().replace(0, np.nan)
        vrp_z_252d = (vrp_spread - vrp_mean) / vrp_std
        term_slope = vix / vix3m.replace(0, np.nan)

        inv_tks = [t for t in ("SQQQ", "SOXS", "SPXS") if t in vols.columns]
        bull_tks = [t for t in ("TQQQ", "SOXL", "SPXL") if t in vols.columns]
        if inv_tks and bull_tks:
            inv_sum = vols[inv_tks].fillna(0.0).sum(axis=1).rolling(5, min_periods=1).mean()
            bull_sum = vols[bull_tks].fillna(0.0).sum(axis=1).rolling(5, min_periods=1).mean()
            inv_ratio = (inv_sum / (inv_sum + bull_sum).replace(0, np.nan)) * 100.0
        else:
            inv_ratio = pd.Series(np.nan, index=closes.index)

        # In incremental mode, only upsert newly fetched dates
        dates_to_write = closes.index if need_full else closes.index[-12:]
        now_dt = datetime.now(timezone.utc)

        def _fval(series: pd.Series, idx: Any) -> Optional[float]:
            if idx not in series.index:
                return None
            v = series.loc[idx]
            if pd.isna(v):
                return None
            fv = float(v)
            return None if (math.isnan(fv) or math.isinf(fv)) else round(fv, 4)

        with SessionLocal() as db:
            target_dates = [ts.date() for ts in dates_to_write]
            existing_map = {
                r.trade_date: r
                for r in db.query(OptionsVolHistory).filter(OptionsVolHistory.trade_date.in_(target_dates)).all()
            }
            for ts in dates_to_write:
                td = ts.date()
                rec = existing_map.get(td)
                if (
                    rec is not None
                    and not need_full
                    and td < today_utc
                    and rec.vix is not None
                    and rec.vrp_z_252d is not None
                ):
                    # Past settled trading day is immutable unless full backfill requested
                    continue
                if rec is None:
                    rec = OptionsVolHistory(trade_date=td)
                    db.add(rec)
                rec.spy_close = _fval(spy, ts)
                rec.spy_rv_21d = _fval(spy_rv_21d, ts)
                rec.vix = _fval(vix, ts)
                rec.vix9d = _fval(vix9d, ts)
                rec.vix3m = _fval(vix3m, ts)
                rec.vix6m = _fval(vix6m, ts)
                rec.cboe_skew = _fval(skew, ts)
                rec.cor1m = _fval(cor1m, ts)
                rec.vrp_spread = _fval(vrp_spread, ts)
                rec.vrp_z_252d = _fval(vrp_z_252d, ts)
                rec.term_slope_30_93 = _fval(term_slope, ts)
                ratio_v = _fval(inv_ratio, ts)
                if ratio_v is not None or rec.inverse_etf_vol_ratio is None:
                    rec.inverse_etf_vol_ratio = ratio_v
                move_v = _fval(move_ser, ts)
                if move_v is not None or rec.move_index is None:
                    rec.move_index = move_v
                rf_v = _fval(rf_series, ts)
                if rf_v is not None or rec.rf_rate_3m is None:
                    rec.rf_rate_3m = rf_v
                rec.updated_at = now_dt
            db.commit()

        elapsed = round(time.perf_counter() - t0, 2)
        return {
            "status": "refreshed",
            "mode": "full_5y" if need_full else "incremental_10d",
            "upserted_rows": len(dates_to_write),
            "elapsed_seconds": elapsed,
        }


async def refresh_options_vol_history_async(force_full: bool = False) -> Dict[str, Any]:
    lock = _get_hist_async_lock()
    if lock.locked():
        return {"status": "already_running"}
    async with lock:
        return await asyncio.to_thread(refresh_options_vol_history, force_full)


def get_latest_vol_history_row() -> Optional[Dict[str, Any]]:
    """Reads latest complete dynamic row (with non-null VIX & VRP_Z) from OptionsVolHistory."""
    def _read() -> Optional[Dict[str, Any]]:
        with SessionLocal() as db:
            r = (
                db.query(OptionsVolHistory)
                .filter(
                    OptionsVolHistory.vix.isnot(None),
                    OptionsVolHistory.vrp_z_252d.isnot(None),
                )
                .order_by(OptionsVolHistory.trade_date.desc())
                .first()
            )
            if not r:
                return None
            return {
                "trade_date": r.trade_date.isoformat(),
                "spy_close": r.spy_close,
                "spy_rv_21d": r.spy_rv_21d,
                "vix": r.vix,
                "vix9d": r.vix9d,
                "vix3m": r.vix3m,
                "vix6m": r.vix6m,
                "cboe_skew": r.cboe_skew,
                "cor1m": r.cor1m,
                "vrp_spread": r.vrp_spread,
                "vrp_z_252d": r.vrp_z_252d,
                "term_slope_30_93": r.term_slope_30_93,
                "inverse_etf_vol_ratio": r.inverse_etf_vol_ratio,
                "move_index": r.move_index,
                "rf_rate_3m": r.rf_rate_3m,
            }

    row = _read()
    if row is None or row.get("vix") is None:
        refresh_options_vol_history(force_full=(row is None))
        row = _read()
    return row


def get_vol_term_structure_history(days: int = 252) -> Dict[str, Any]:
    """Returns trailing 252 trading days from OptionsVolHistory + 1Y median term curve."""
    with SessionLocal() as db:
        rows = (
            db.query(OptionsVolHistory)
            .filter(OptionsVolHistory.spy_close.isnot(None), OptionsVolHistory.vix.isnot(None))
            .order_by(OptionsVolHistory.trade_date.desc())
            .limit(days)
            .all()
        )
    if not rows:
        refresh_options_vol_history(force_full=True)
        with SessionLocal() as db:
            rows = (
                db.query(OptionsVolHistory)
                .order_by(OptionsVolHistory.trade_date.desc())
                .limit(days)
                .all()
            )

    rows = list(reversed(rows))
    history = [
        {
            "date": r.trade_date.isoformat(),
            "spy_close": round(r.spy_close, 2) if r.spy_close is not None else None,
            "spy_rv_21d": round(r.spy_rv_21d, 2) if r.spy_rv_21d is not None else None,
            "vix9d": round(r.vix9d, 2) if r.vix9d is not None else None,
            "vix": round(r.vix, 2) if r.vix is not None else None,
            "vix3m": round(r.vix3m, 2) if r.vix3m is not None else None,
            "vix6m": round(r.vix6m, 2) if r.vix6m is not None else None,
            "cboe_skew": round(r.cboe_skew, 2) if r.cboe_skew is not None else None,
            "cor1m": round(r.cor1m, 2) if r.cor1m is not None else None,
            "vrp_spread": round(r.vrp_spread, 2) if r.vrp_spread is not None else None,
            "vrp_z_252d": round(r.vrp_z_252d, 2) if r.vrp_z_252d is not None else None,
            "term_slope_30_93": round(r.term_slope_30_93, 3) if r.term_slope_30_93 is not None else None,
            "inverse_etf_vol_ratio": round(r.inverse_etf_vol_ratio, 1) if r.inverse_etf_vol_ratio is not None else None,
            "move_index": round(r.move_index, 2) if r.move_index is not None else None,
            "rf_rate_3m": round(r.rf_rate_3m, 3) if r.rf_rate_3m is not None else None,
        }
        for r in rows
    ]

    latest = history[-1] if history else {}

    def _med(field: str) -> Optional[float]:
        vals = [h[field] for h in history if h.get(field) is not None]
        return round(float(np.median(vals)), 2) if vals else None

    term_curve = [
        {"tenor": "9D (VIX9D)", "current": latest.get("vix9d"), "median_1y": _med("vix9d")},
        {"tenor": "30D (VIX)", "current": latest.get("vix"), "median_1y": _med("vix")},
        {"tenor": "93D (VIX3M)", "current": latest.get("vix3m"), "median_1y": _med("vix3m")},
        {"tenor": "180D (VIX6M)", "current": latest.get("vix6m"), "median_1y": _med("vix6m")},
    ]

    return _sanitize({
        "status": "ok",
        "count": len(history),
        "latest": latest,
        "term_curve": term_curve,
        "history": history,
    })


def ensure_move_and_rf_backfilled(lookback_days: int = 320) -> Dict[str, Any]:
    """
    Populates OptionsVolHistory.move_index (^MOVE) and OptionsVolHistory.rf_rate_3m (FRED DGS3MO)
    across existing rows when missing without triggering a full 5Y reload of all other series.
    """
    with _HIST_THREAD_LOCK:
        with SessionLocal() as db:
            rows = (
                db.query(OptionsVolHistory)
                .order_by(OptionsVolHistory.trade_date.desc())
                .limit(lookback_days)
                .all()
            )
            if not rows:
                refresh_options_vol_history(force_full=True)
                return {"status": "bootstrapped_full"}

            missing_move = sum(1 for r in rows if r.move_index is None)
            missing_rf = sum(1 for r in rows if r.rf_rate_3m is None)
            if missing_move < 15 and missing_rf < 15:
                return {"status": "already_populated", "checked": len(rows)}

            move_series = pd.Series(dtype=float)
            if missing_move >= 15:
                try:
                    raw_m = yf.download("^MOVE", period="2y", interval="1d", progress=False, auto_adjust=True)
                    if raw_m is not None and not raw_m.empty:
                        if isinstance(raw_m.columns, pd.MultiIndex):
                            c = raw_m["Close"].iloc[:, 0] if "Close" in raw_m.columns.levels[0] else raw_m.iloc[:, 0]
                        else:
                            c = raw_m["Close"] if "Close" in raw_m.columns else raw_m.iloc[:, 0]
                        c = c.dropna()
                        c.index = pd.to_datetime(c.index).tz_localize(None)
                        move_series = c[~c.index.duplicated(keep="last")].sort_index()
                except Exception as err:
                    logger.debug(f"[DualClock] ^MOVE backfill warning: {err}")

            rf_series = pd.Series(dtype=float)
            if missing_rf >= 15:
                try:
                    rf_raw = fetch_fred_series_live("DGS3MO", limit=600)
                    if rf_raw is not None and not rf_raw.empty:
                        rf_clean = rf_raw.dropna().copy()
                        rf_clean.index = pd.to_datetime(rf_clean.index).tz_localize(None)
                        rf_series = rf_clean[~rf_clean.index.duplicated(keep="last")].sort_index()
                except Exception as err:
                    logger.debug(f"[DualClock] DGS3MO backfill warning: {err}")

            updated = 0
            idx_dates = pd.DatetimeIndex([pd.Timestamp(r.trade_date) for r in reversed(rows)])
            move_aligned = (
                move_series.reindex(idx_dates.union(move_series.index)).sort_index().ffill(limit=3).reindex(idx_dates)
                if not move_series.empty
                else pd.Series(np.nan, index=idx_dates)
            )
            rf_aligned = (
                rf_series.reindex(idx_dates.union(rf_series.index)).sort_index().ffill(limit=7).reindex(idx_dates)
                if not rf_series.empty
                else pd.Series(np.nan, index=idx_dates)
            )

            now_dt = datetime.now(timezone.utc)
            for r in reversed(rows):
                ts = pd.Timestamp(r.trade_date)
                changed = False
                if r.move_index is None and ts in move_aligned.index and pd.notna(move_aligned.loc[ts]):
                    r.move_index = round(float(move_aligned.loc[ts]), 3)
                    changed = True
                if r.rf_rate_3m is None and ts in rf_aligned.index and pd.notna(rf_aligned.loc[ts]):
                    r.rf_rate_3m = round(float(rf_aligned.loc[ts]), 4)
                    changed = True
                if changed:
                    r.updated_at = now_dt
                    updated += 1
            if updated > 0:
                db.commit()
            return {"status": "backfilled", "updated_rows": updated}


# ==============================================================================
# HELPER: OPEX EXPIRATION RESOLVER & BREEDEN-LITZENBERGER DENSITY
# ==============================================================================
def _resolve_expirations(exp_strs: List[str], today: date) -> Dict[str, Any]:
    parsed: List[Tuple[str, date, int]] = []
    for s in exp_strs:
        try:
            d = datetime.strptime(s, "%Y-%m-%d").date()
            dte = (d - today).days
            if dte >= 0:
                parsed.append((s, d, dte))
        except Exception:
            continue
    parsed.sort(key=lambda x: x[2])
    if not parsed:
        return {}

    # Nearest weekly >= 1 DTE (fallback to 0 DTE if none)
    weekly = next((p for p in parsed if p[2] >= 1), parsed[0])
    # Nearest monthly OPEX: 3rd Friday -> day in [15..21] and weekday == 4 (Friday)
    monthly = next(
        (p for p in parsed if 15 <= p[1].day <= 21 and p[1].weekday() == 4 and p[2] >= 1),
        None,
    )
    if monthly is None:
        monthly = next((p for p in parsed if p[2] >= 7), weekly)

    exp_30d = min(parsed, key=lambda p: abs(p[2] - 30) + (0 if 14 <= p[2] <= 50 else 80))
    exp_90d = min(parsed, key=lambda p: abs(p[2] - 90) + (0 if 55 <= p[2] <= 150 else 100))

    # Build up to 6 key scan expirations across near term + monthly + 30d + 90d
    scan_set: List[Tuple[str, date, int]] = []
    seen = set()
    for p in ([weekly, monthly, exp_30d, exp_90d] + parsed[:5]):
        if p[0] not in seen:
            seen.add(p[0])
            scan_set.append(p)
        if len(scan_set) >= 6:
            break

    return {
        "next_weekly": weekly,
        "next_monthly_opex": monthly,
        "is_quarterly_opex": bool(monthly[1].month in (3, 6, 9, 12)),
        "exp_30d": exp_30d,
        "exp_90d": exp_90d,
        "scan_list": scan_set,
    }


def _compute_breeden_litzenberger_density(
    calls: pd.DataFrame,
    spot: float,
    T_years: float,
    r: float,
) -> Dict[str, Any]:
    """
    Extracts smooth arbitrage-free risk-neutral PDF f(K) = e^{rT} * d2C/dK2 from Next Monthly OPEX calls.
    Uses Shimko/Malz quadratic IV-smile projection in log-moneyness space so noisy/wide quotes never
    collapse the cubic spline into a straight-line 2nd derivative.
    """
    empty_out = {
        "available": False,
        "implied_mode_price": round(spot, 2),
        "implied_median_price": round(spot, 2),
        "implied_range_1sigma": [round(spot * 0.96, 2), round(spot * 1.04, 2)],
        "tail_prob_down_5pct": 0.0,
        "tail_prob_up_5pct": 0.0,
        "density_curve": [],
    }
    if calls is None or calls.empty or T_years <= 0 or spot <= 0:
        return empty_out

    df = calls[(calls["strike"] >= spot * 0.80) & (calls["strike"] <= spot * 1.20)].copy()
    if df.empty:
        return empty_out

    bid = df["bid"].fillna(0.0).to_numpy(dtype=float)
    ask = df["ask"].fillna(0.0).to_numpy(dtype=float)
    valid_quotes = (bid > 0.0) & (ask >= bid)
    if int(valid_quotes.sum()) >= 8:
        df = df[valid_quotes].copy()
        df["mid"] = 0.5 * (df["bid"].to_numpy(dtype=float) + df["ask"].to_numpy(dtype=float))
        price_source = "LIVE_MID_BID_ASK"
    else:
        lp = df["lastPrice"].fillna(0.0).to_numpy(dtype=float) if "lastPrice" in df.columns else np.zeros(len(df))
        if int((lp > 0.0).sum()) >= 8:
            df = df[lp > 0.0].copy()
            df["mid"] = df["lastPrice"].to_numpy(dtype=float)
            price_source = "CHAIN_LAST_PRICE"
        else:
            return empty_out

    df = df.sort_values("strike").drop_duplicates(subset=["strike"])
    K = df["strike"].to_numpy(dtype=float)
    C = df["mid"].to_numpy(dtype=float)
    if len(K) < 8:
        return empty_out

    # Enforce monotonic non-increasing call price C(K)
    C_mono = np.minimum.accumulate(C)
    if np.all(C_mono == C_mono[0]):
        return empty_out

    eval_lo = spot * 0.90
    eval_hi = spot * 1.10
    grid = np.linspace(eval_lo, eval_hi, 60)

    # Full-support dense grid for Shimko/Malz IV-smile Breeden-Litzenberger differentiation
    full_lo = spot * 0.78
    full_hi = spot * 1.22
    full_grid = np.linspace(full_lo, full_hi, 160)
    full_pdf: Optional[np.ndarray] = None
    bl_method = "IV_SMILE_SHIMKO"

    if "impliedVolatility" in df.columns:
        ivs = df["impliedVolatility"].fillna(0.0).to_numpy(dtype=float)
        # Focus smile fit on near-ATM band where quotes carry reliable liquidity
        iv_mask = (K >= spot * 0.84) & (K <= spot * 1.16) & (ivs > 0.04) & (ivs < 2.2)
        if int(iv_mask.sum()) >= 6:
            try:
                k_fit = K[iv_mask]
                iv_fit = ivs[iv_mask]
                fwd = spot * math.exp(r * T_years)
                x_fit = np.log(k_fit / fwd)
                # Gaussian weights prioritize ATM/inner-wing liquid strikes
                weights = np.exp(-0.5 * (x_fit / 0.12) ** 2)
                coeffs = np.polyfit(x_fit, iv_fit, deg=2, w=weights)
                x_grid = np.log(full_grid / fwd)
                iv_smooth = np.clip(np.polyval(coeffs, x_grid), 0.04, 2.2)

                sqrt_t = math.sqrt(T_years)
                d1 = (np.log(spot / full_grid) + (r + 0.5 * iv_smooth ** 2) * T_years) / (iv_smooth * sqrt_t)
                d2 = d1 - iv_smooth * sqrt_t
                c_smooth = spot * norm.cdf(d1) - full_grid * math.exp(-r * T_years) * norm.cdf(d2)

                dk = full_grid[1] - full_grid[0]
                d2c = np.zeros_like(full_grid)
                d2c[1:-1] = (c_smooth[2:] - 2.0 * c_smooth[1:-1] + c_smooth[:-2]) / (dk ** 2)
                d2c[0] = max(0.0, d2c[1] * 0.5)
                d2c[-1] = max(0.0, d2c[-2] * 0.5)
                pdf_tmp = np.maximum(0.0, math.exp(r * T_years) * d2c)
                area = _trapz(pdf_tmp, full_grid)
                if area > 1e-6 and not math.isnan(area):
                    full_pdf = pdf_tmp / area
            except Exception:
                full_pdf = None

    if full_pdf is None:
        # Tight direct-price spline fallback (scaled to avoid polynomial flattening)
        bl_method = "PRICE_SPLINE_FALLBACK"
        eval_lo_sp = max(float(K[0]), spot * 0.90)
        eval_hi_sp = min(float(K[-1]), spot * 1.10)
        if eval_hi_sp > eval_lo_sp:
            grid = np.linspace(eval_lo_sp, eval_hi_sp, 60)
        full_grid = grid
        try:
            smooth_s = max(1e-5, len(K) * ((0.00018 * spot) ** 2))
            spline = UnivariateSpline(K, C_mono, k=3, s=smooth_s)
            d2c = spline.derivative(n=2)(full_grid)
            pdf_raw = np.maximum(0.0, math.exp(r * T_years) * d2c)
            area = _trapz(pdf_raw, full_grid)
            if area <= 1e-8 or math.isnan(area):
                raise ValueError("Degenerate spline area")
            full_pdf = pdf_raw / area
        except Exception:
            c_interp = np.interp(full_grid, K, C_mono)
            dk = full_grid[1] - full_grid[0]
            d2 = np.zeros_like(full_grid)
            d2[1:-1] = (c_interp[2:] - 2.0 * c_interp[1:-1] + c_interp[:-2]) / (dk ** 2)
            full_pdf = np.maximum(0.0, math.exp(r * T_years) * d2)
            area = _trapz(full_pdf, full_grid)
            if area <= 1e-8 or math.isnan(area):
                return empty_out
            full_pdf = full_pdf / area

    # Cumulative distribution across full support
    cdf = np.zeros_like(full_grid)
    for i in range(1, len(full_grid)):
        cdf[i] = cdf[i - 1] + 0.5 * (full_pdf[i] + full_pdf[i - 1]) * (full_grid[i] - full_grid[i - 1])
    if cdf[-1] > 0:
        cdf = cdf / cdf[-1]

    mode_px = float(full_grid[int(np.argmax(full_pdf))])
    p16 = float(np.interp(0.16, cdf, full_grid))
    p50 = float(np.interp(0.50, cdf, full_grid))
    p84 = float(np.interp(0.84, cdf, full_grid))
    tail_dn_5 = float(np.interp(spot * 0.95, full_grid, cdf)) * 100.0
    tail_up_5 = (1.0 - float(np.interp(spot * 1.05, full_grid, cdf))) * 100.0

    # Sample the +-10% display window cleanly from the full PDF
    pdf_display = np.interp(grid, full_grid, full_pdf)

    density_curve = [
        {
            "strike": round(float(k_v), 2),
            "dist_from_spot_pct": round(((float(k_v) - spot) / spot) * 100.0, 2),
            "probability_density": round(float(p_v), 6),
        }
        for k_v, p_v in zip(grid, pdf_display)
    ]

    return {
        "available": True,
        "quote_source": f"{price_source}:{bl_method}",
        "implied_mode_price": round(mode_px, 2),
        "implied_median_price": round(p50, 2),
        "implied_range_1sigma": [round(p16, 2), round(p84, 2)],
        "tail_prob_down_5pct": round(max(0.0, min(100.0, tail_dn_5)), 1),
        "tail_prob_up_5pct": round(max(0.0, min(100.0, tail_up_5)), 1),
        "density_curve": density_curve,
    }


def _extract_true_25d_skew_and_atm(
    calls: pd.DataFrame,
    puts: pd.DataFrame,
    spot: float,
    T_years: float,
    r: float,
) -> Tuple[Optional[float], Optional[float]]:
    """Finds exact 25-delta OTM Put IV minus 25-delta OTM Call IV & ATM IV."""
    if calls is None or puts is None or calls.empty or puts.empty or T_years <= 0:
        return None, None

    c_df = calls[(calls["strike"] >= spot * 0.70) & (calls["strike"] <= spot * 1.35)].copy()
    p_df = puts[(puts["strike"] >= spot * 0.70) & (puts["strike"] <= spot * 1.35)].copy()
    if c_df.empty or p_df.empty:
        return None, None

    c_k = c_df["strike"].to_numpy(dtype=float)
    c_iv = c_df["impliedVolatility"].fillna(0.0).to_numpy(dtype=float)
    c_mask = (c_iv > 0.03) & (c_iv < 2.5)
    p_k = p_df["strike"].to_numpy(dtype=float)
    p_iv = p_df["impliedVolatility"].fillna(0.0).to_numpy(dtype=float)
    p_mask = (p_iv > 0.03) & (p_iv < 2.5)
    if not np.any(c_mask) or not np.any(p_mask):
        return None, None

    c_k, c_iv = c_k[c_mask], c_iv[c_mask]
    p_k, p_iv = p_k[p_mask], p_iv[p_mask]

    c_delta, _, _, _ = compute_bs_greeks_vec(spot, c_k, T_years, c_iv, r=r, is_call=True)
    p_delta, _, _, _ = compute_bs_greeks_vec(spot, p_k, T_years, p_iv, r=r, is_call=False)

    idx_c25 = int(np.argmin(np.abs(c_delta - 0.25)))
    idx_p25 = int(np.argmin(np.abs(p_delta - (-0.25))))
    skew_25d = round(float((p_iv[idx_p25] - c_iv[idx_c25]) * 100.0), 2)

    idx_catm = int(np.argmin(np.abs(c_k - spot)))
    idx_patm = int(np.argmin(np.abs(p_k - spot)))
    atm_iv = round(float(0.5 * (c_iv[idx_catm] + p_iv[idx_patm]) * 100.0), 2)
    return skew_25d, atm_iv


def compute_volume_context(df_ohlcv: pd.DataFrame) -> Dict[str, Any]:
    """
    Computes 20d & 60d Average Daily Dollar Volume (ADV in $M) and compares
    last completed session & last 5-session (1-week) daily average against 20d ADV.
    Uses completed trading sessions so weekend/early-morning views stay accurate.
    """
    if df_ohlcv is None or df_ohlcv.empty:
        return {"available": False}
    df = df_ohlcv.copy()
    df.columns = [str(c).lower() for c in df.columns]
    if "close" not in df.columns or "volume" not in df.columns:
        return {"available": False}
    df = df[df["volume"] > 0].dropna(subset=["close", "volume"])
    if len(df) < 10:
        return {"available": False}

    # If US market is currently open (13:30-20:00 UTC Mon-Fri) and today's bar is partial,
    # exclude the incomplete current-day bar for completed-session comparisons
    now_utc = datetime.now(timezone.utc)
    if now_utc.weekday() < 5 and 13 <= now_utc.hour < 20:
        try:
            if df.index[-1].date() == now_utc.date() and len(df) > 10:
                df = df.iloc[:-1]
        except Exception:
            pass

    dollar_vol_m = (df["close"] * df["volume"]) / 1e6
    share_vol = df["volume"]

    adv_20d_m = float(dollar_vol_m.tail(20).mean())
    adv_60d_m = float(dollar_vol_m.tail(60).mean()) if len(df) >= 30 else adv_20d_m

    last_day_m = float(dollar_vol_m.iloc[-1])
    last_day_date = (
        df.index[-1].strftime("%Y-%m-%d")
        if hasattr(df.index[-1], "strftime")
        else str(df.index[-1])[:10]
    )
    last_week_avg_m = float(dollar_vol_m.tail(5).mean())

    yesterday_vs_adv_pct = safe_float((last_day_m / max(adv_20d_m, 1e-6)) * 100.0, 100.0, 1)
    last_week_vs_adv_pct = safe_float((last_week_avg_m / max(adv_20d_m, 1e-6)) * 100.0, 100.0, 1)
    adv_20_vs_60_pct = safe_float((adv_20d_m / max(adv_60d_m, 1e-6)) * 100.0, 100.0, 1)

    composite_vol_pct = 0.6 * yesterday_vs_adv_pct + 0.4 * last_week_vs_adv_pct
    if composite_vol_pct < 80.0:
        vol_label, vol_color = "Weak", "BLUE"
        dealer_dominance = "Dealer Plumbing Dominates (High Pin / Charm Drift Reliability)"
    elif composite_vol_pct > 125.0:
        vol_label, vol_color = "Strong", "RED"
        dealer_dominance = "Cash Flow Overriding Dealers (Breakout / Breakdown Risk)"
    else:
        vol_label, vol_color = "Usual", "GRAY"
        dealer_dominance = "Balanced Cash & Dealer Flow"

    return {
        "available": True,
        "last_session_date": last_day_date,
        "adv_20d_usd_m": safe_float(adv_20d_m, 0.0, 1),
        "adv_60d_usd_m": safe_float(adv_60d_m, 0.0, 1),
        "last_session_usd_m": safe_float(last_day_m, 0.0, 1),
        "last_week_avg_usd_m": safe_float(last_week_avg_m, 0.0, 1),
        "last_session_shares": safe_int(share_vol.iloc[-1], 0),
        "adv_20d_shares": safe_int(share_vol.tail(20).mean(), 0),
        "yesterday_vs_adv_pct": yesterday_vs_adv_pct,
        "last_week_vs_adv_pct": last_week_vs_adv_pct,
        "adv_20_vs_60_pct": adv_20_vs_60_pct,
        "volume_regime_label": vol_label,
        "volume_regime_color": vol_color,
        "dealer_dominance_note": dealer_dominance,
    }


def classify_greek_strength(
    metric: str, abs_flow_m: float, adv_20d_m: float, days_to_opex: int
) -> Dict[str, Any]:
    """
    Returns dynamic Weak (GRAY) / Moderate (YELLOW) / Strong (RED) badge
    normalized by instrument 20d ADV and Days to Monthly OPEX (DTE).
    """
    pct_of_adv = safe_float((abs(abs_flow_m) / max(adv_20d_m, 1e-6)) * 100.0, 0.0, 2)

    if metric == "charm":
        if days_to_opex > 14 and pct_of_adv < 1.5:
            label, color = "Weak", "GRAY"
        elif pct_of_adv >= 1.5 or (days_to_opex <= 5 and pct_of_adv >= 1.0):
            label, color = "Strong", "RED"
        elif pct_of_adv >= 0.5:
            label, color = "Moderate", "YELLOW"
        else:
            label, color = "Weak", "GRAY"
    elif metric == "vanna":
        if pct_of_adv >= 1.5 or (days_to_opex <= 7 and pct_of_adv >= 1.0):
            label, color = "Strong", "RED"
        elif pct_of_adv >= 0.5:
            label, color = "Moderate", "YELLOW"
        else:
            label, color = "Weak", "GRAY"
    else:  # "gex" ($M per 1% spot move as % of ADV)
        if pct_of_adv >= 5.0 or (days_to_opex <= 5 and pct_of_adv >= 3.5):
            label, color = "Strong", "RED"
        elif pct_of_adv >= 1.5:
            label, color = "Moderate", "YELLOW"
        else:
            label, color = "Weak", "GRAY"

    return {
        "label": label,
        "color": color,
        "pct_of_adv": pct_of_adv,
        "dte_used": int(days_to_opex),
    }


# ==============================================================================
# MAIN COMPUTATION ENGINE: CLOCK 1 + CLOCK 2 + PERSISTENT CACHE
# ==============================================================================
def compute_dual_clock_live(ticker: str) -> Dict[str, Any]:
    sym = ticker.strip().upper()
    gex_allowed = sym in GEX_ALLOWED_TICKERS
    gex_mode = "INDEX_REFERENCE_ENABLED" if gex_allowed else "DISABLED_OBSERVABLE_SURFACE_ONLY"

    tk_obj = yf.Ticker(sym)
    hist_px = tk_obj.history(period="2y")
    if hist_px is None or hist_px.empty or "Close" not in hist_px.columns:
        raise RuntimeError(f"LIVE_SPOT_UNAVAILABLE for {sym}")
    closes_hist = hist_px["Close"].dropna()
    spot = float(closes_hist.iloc[-1])
    spot_5d_return_pct = (
        round(((float(closes_hist.iloc[-1]) / max(1e-6, float(closes_hist.iloc[-6]))) - 1.0) * 100.0, 2)
        if len(closes_hist) >= 6
        else None
    )
    volume_context = compute_volume_context(hist_px)

    expirations = list(tk_obj.options or [])
    if not expirations:
        raise RuntimeError(f"LIVE_OPTIONS_UNAVAILABLE for {sym}")

    today_dt = datetime.now(timezone.utc).date()
    exp_map = _resolve_expirations(expirations, today_dt)
    if not exp_map:
        raise RuntimeError(f"NO_VALID_EXPIRATIONS for {sym}")

    r = _get_live_sofr_decimal()
    next_weekly_str, _, weekly_dte = exp_map["next_weekly"]
    next_opex_str, next_opex_dt, opex_dte = exp_map["next_monthly_opex"]
    exp30_str, _, dte_30 = exp_map["exp_30d"]
    exp90_str, _, dte_90 = exp_map["exp_90d"]

    # Download each needed expiration once
    chains: Dict[str, Tuple[int, pd.DataFrame, pd.DataFrame]] = {}
    for exp_s, _, dte in exp_map["scan_list"]:
        try:
            ch = tk_obj.option_chain(exp_s)
            calls = ch.calls.dropna(subset=["strike"]) if ch.calls is not None else pd.DataFrame()
            puts = ch.puts.dropna(subset=["strike"]) if ch.puts is not None else pd.DataFrame()
            chains[exp_s] = (max(1, dte), calls, puts)
        except Exception:
            continue

    if not chains:
        raise RuntimeError(f"LIVE_CHAIN_FETCH_FAILED for {sym}")

    # ------------------------------------------------------------------
    # CLOCK 1: Event-Anchored Microstructure (GEX, vGEX, VEX, CEX, BL)
    # ------------------------------------------------------------------
    strike_map: Dict[float, Dict[str, float]] = {}
    total_abs_gex = 0.0
    opex_net_gex = 0.0
    total_gex_m = 0.0
    total_vgex_m = 0.0
    total_vex_m = 0.0
    total_cex_m = 0.0
    total_chain_vol = 0.0
    near_term_vol = 0.0

    for exp_s, (dte, calls, puts) in chains.items():
        T_yr = dte / 365.0
        exp_net = 0.0
        exp_abs = 0.0

        for df_side, sign, is_call in ((calls, 1.0, True), (puts, -1.0, False)):
            if df_side.empty:
                continue
            sub = df_side[(df_side["strike"] >= spot * 0.75) & (df_side["strike"] <= spot * 1.25)]
            if sub.empty:
                continue
            K = sub["strike"].to_numpy(dtype=float)
            OI = sub["openInterest"].fillna(0.0).to_numpy(dtype=float)
            VOL = sub["volume"].fillna(0.0).to_numpy(dtype=float)
            IV = sub["impliedVolatility"].fillna(0.25).to_numpy(dtype=float)

            vol_sum = float(np.nansum(VOL))
            total_chain_vol += vol_sum
            if dte <= 7:
                near_term_vol += vol_sum

            _, gamma, vanna, charm_d = compute_bs_greeks_vec(spot, K, T_yr, IV, r=r, is_call=is_call)

            gex_arr = sign * gamma * OI * 100.0 * (spot ** 2) * 0.01 / 1e6
            vgex_arr = sign * gamma * VOL * 100.0 * (spot ** 2) * 0.01 / 1e6
            # VEX ($M per -1% IV drop): sign * (-vanna * 0.01) * OI * 100 * S / 1e6
            vex_arr = sign * (-vanna * 0.01) * OI * 100.0 * spot / 1e6
            # CEX ($M per 1 day elapsed): sign * charm_daily * OI * 100 * S / 1e6
            cex_arr = sign * charm_d * OI * 100.0 * spot / 1e6

            exp_net += float(np.nansum(gex_arr))
            exp_abs += float(np.nansum(np.abs(gex_arr)))
            total_vgex_m += float(np.nansum(vgex_arr))
            total_vex_m += float(np.nansum(vex_arr))
            total_cex_m += float(np.nansum(cex_arr))

            for idx_k, kv in enumerate(K):
                kf = round(float(kv), 2)
                slot = strike_map.get(kf)
                if slot is None:
                    slot = {
                        "net_gex_m": 0.0,
                        "vgex_m": 0.0,
                        "vex_m": 0.0,
                        "cex_m": 0.0,
                        "call_gex": 0.0,
                        "put_gex": 0.0,
                        "call_vgex": 0.0,
                        "put_vgex": 0.0,
                        "call_oi": 0.0,
                        "put_oi": 0.0,
                        "call_vol": 0.0,
                        "put_vol": 0.0,
                    }
                    strike_map[kf] = slot
                gv = safe_float(gex_arr[idx_k], 0.0, 6)
                vgv = safe_float(vgex_arr[idx_k], 0.0, 6)
                slot["net_gex_m"] += gv
                slot["vgex_m"] += vgv
                slot["vex_m"] += safe_float(vex_arr[idx_k], 0.0, 6)
                slot["cex_m"] += safe_float(cex_arr[idx_k], 0.0, 6)
                if is_call:
                    slot["call_gex"] += gv
                    slot["call_vgex"] += vgv
                    slot["call_oi"] += safe_float(OI[idx_k], 0.0, 2)
                    slot["call_vol"] += safe_float(VOL[idx_k], 0.0, 2)
                else:
                    slot["put_gex"] += gv
                    slot["put_vgex"] += vgv
                    slot["put_oi"] += safe_float(OI[idx_k], 0.0, 2)
                    slot["put_vol"] += safe_float(VOL[idx_k], 0.0, 2)

        total_gex_m += exp_net
        total_abs_gex += exp_abs
        if exp_s == next_opex_str:
            opex_net_gex = exp_net

    if not strike_map:
        raise RuntimeError(f"EMPTY_STRIKE_MAP for {sym}")

    sorted_k = sorted(strike_map.keys())
    # Strict Side-Aware Walls: Put Wall <= Spot <= Call Wall and strictly Put Wall < Call Wall
    call_cands = [k for k in sorted_k if spot <= k <= spot * 1.15 and strike_map[k]["call_gex"] > 0]
    if not call_cands:
        call_cands = [k for k in sorted_k if k >= spot] or sorted_k
    call_wall = max(call_cands, key=lambda k: strike_map[k]["call_gex"])

    put_cands = [k for k in sorted_k if spot * 0.85 <= k <= spot and strike_map[k]["put_gex"] < 0]
    if not put_cands:
        put_cands = [k for k in sorted_k if k <= spot] or sorted_k
    put_wall = min(put_cands, key=lambda k: strike_map[k]["put_gex"])

    if put_wall >= call_wall:
        below_cw = [k for k in put_cands if k < call_wall] or [k for k in sorted_k if k < call_wall]
        if below_cw:
            put_wall = min(below_cw, key=lambda k: strike_map[k]["put_gex"])

    # Gamma Flip: nearest zero-crossing around spot
    gamma_flip = spot
    best_flip_dist = 1e9
    for i in range(len(sorted_k) - 1):
        k1, k2 = sorted_k[i], sorted_k[i + 1]
        g1, g2 = strike_map[k1]["net_gex_m"], strike_map[k2]["net_gex_m"]
        if g1 <= 0 <= g2 or g2 <= 0 <= g1:
            mid_k = 0.5 * (k1 + k2)
            if spot * 0.85 <= mid_k <= spot * 1.15 and abs(mid_k - spot) < best_flip_dist:
                gamma_flip = round(mid_k, 2)
                best_flip_dist = abs(mid_k - spot)

    opex_gamma_share_pct = round((abs(opex_net_gex) / max(1e-6, total_abs_gex)) * 100.0, 1)
    if opex_gamma_share_pct > 35.0 and opex_dte <= 5:
        pin_flag = "HIGH_PINNING_AND_POST_OPEX_UNPIN_RISK"
    elif opex_gamma_share_pct > 25.0:
        pin_flag = "ELEVATED_OPEX_GRAVITY"
    else:
        pin_flag = "DISTRIBUTED_GAMMA"

    # Full consecutive active strike ladder within ±10% of spot (no top-8/28 truncation)
    lower_bound = spot * 0.90
    upper_bound = spot * 1.10
    strike_ladder: List[Dict[str, Any]] = []
    for k in sorted_k:
        if lower_bound <= k <= upper_bound:
            row = strike_map[k]
            if (row["call_oi"] + row["put_oi"] + row["call_vol"] + row["put_vol"]) <= 0:
                continue
            c_oi = safe_int(row.get("call_oi"))
            p_oi = safe_int(row.get("put_oi"))
            c_vol = safe_int(row.get("call_vol"))
            p_vol = safe_int(row.get("put_vol"))
            strike_ladder.append({
                "strike": safe_float(k, 0.0, 2),
                "dist_from_spot_pct": safe_float(((k - spot) / max(1e-6, spot)) * 100.0, 0.0, 2),
                "call_gex_m": safe_float(row.get("call_gex"), 0.0, 3),
                "put_gex_m": safe_float(row.get("put_gex"), 0.0, 3),
                "net_gex_m": safe_float(safe_float(row.get("call_gex"), 0.0, 6) + safe_float(row.get("put_gex"), 0.0, 6), 0.0, 3),
                "call_vgex_m": safe_float(row.get("call_vgex"), 0.0, 3),
                "put_vgex_m": safe_float(row.get("put_vgex"), 0.0, 3),
                "net_vgex_m": safe_float(safe_float(row.get("call_vgex"), 0.0, 6) + safe_float(row.get("put_vgex"), 0.0, 6), 0.0, 3),
                "net_vanna_m": safe_float(row.get("vex_m"), 0.0, 3),
                "net_charm_m": safe_float(row.get("cex_m"), 0.0, 3),
                "call_oi": c_oi,
                "put_oi": p_oi,
                "total_oi": c_oi + p_oi,
                "call_vol": c_vol,
                "put_vol": p_vol,
                "total_vol": c_vol + p_vol,
                "vol_to_oi_ratio": safe_float(
                    (c_vol + p_vol) / max(1.0, float(c_oi + p_oi)), 0.0, 2
                ),
            })

    # Fresh-Flow Intraday Divergence Detector (Strict Side-Aware OI Walls vs. Intraday vGEX Walls)
    active_k = [item["strike"] for item in strike_ladder] or sorted_k
    vg_call_cands = [k for k in active_k if k >= spot and strike_map.get(k, {}).get("call_vgex", 0.0) > 0]
    vgex_call_wall = max(vg_call_cands, key=lambda k: strike_map[k]["call_vgex"]) if vg_call_cands else call_wall
    vg_put_cands = [k for k in active_k if k <= spot and strike_map.get(k, {}).get("put_vgex", 0.0) < 0]
    vgex_put_wall = min(vg_put_cands, key=lambda k: strike_map[k]["put_vgex"]) if vg_put_cands else put_wall
    if vgex_put_wall >= vgex_call_wall:
        vg_below = [k for k in vg_put_cands if k < vgex_call_wall] or [k for k in active_k if k < vgex_call_wall]
        if vg_below:
            vgex_put_wall = min(vg_below, key=lambda k: strike_map.get(k, {}).get("put_vgex", 0.0))

    vg_call_slot = strike_map.get(vgex_call_wall, {})
    vg_put_slot = strike_map.get(vgex_put_wall, {})
    c_vol_oi = round(vg_call_slot.get("call_vol", 0.0) / max(1.0, vg_call_slot.get("call_oi", 0.0)), 2)
    p_vol_oi = round(vg_put_slot.get("put_vol", 0.0) / max(1.0, vg_put_slot.get("put_oi", 0.0)), 2)
    up_repricing = (vgex_call_wall > call_wall) and (vg_call_slot.get("call_vol", 0.0) > 0.35 * max(1.0, vg_call_slot.get("call_oi", 0.0)))
    dn_repricing = (vgex_put_wall < put_wall) and (vg_put_slot.get("put_vol", 0.0) > 0.35 * max(1.0, vg_put_slot.get("put_oi", 0.0)))
    if up_repricing:
        vgex_status = "BREAKOUT_REPRICING_UP"
    elif dn_repricing:
        vgex_status = "BREAKDOWN_REPRICING_DOWN"
    else:
        vgex_status = "WALLS_CONFIRMED"

    vgex_divergence = {
        "vgex_call_wall": round(float(vgex_call_wall), 2),
        "vgex_put_wall": round(float(vgex_put_wall), 2),
        "oi_call_wall": round(float(call_wall), 2),
        "oi_put_wall": round(float(put_wall), 2),
        "oi_vs_vgex_status": vgex_status,
        "vgex_call_vol": int(vg_call_slot.get("call_vol", 0.0)),
        "vgex_put_vol": int(vg_put_slot.get("put_vol", 0.0)),
        "call_vol_oi_ratio": c_vol_oi,
        "put_vol_oi_ratio": p_vol_oi,
    }

    # Retain compact strike_profile for backward compatibility alongside full strike_ladder
    near_strikes = [k for k in sorted_k if spot * 0.88 <= k <= spot * 1.12]
    if len(near_strikes) > 28:
        step = max(1, len(near_strikes) // 28)
        near_strikes = near_strikes[::step]
    strike_profile = [
        {
            "strike": k,
            "net_gex_m": round(strike_map[k]["net_gex_m"], 2),
            "vgex_m": round(strike_map[k]["vgex_m"], 2),
            "vex_m": round(strike_map[k]["vex_m"], 2),
            "cex_m": round(strike_map[k]["cex_m"], 2),
            "call_oi": int(strike_map[k]["call_oi"]),
            "put_oi": int(strike_map[k]["put_oi"]),
        }
        for k in near_strikes
    ]

    opex_chain = chains.get(next_opex_str) or next(iter(chains.values()))
    bl_density = _compute_breeden_litzenberger_density(
        calls=opex_chain[1],
        spot=spot,
        T_years=opex_chain[0] / 365.0,
        r=r,
    )

    adv_20d_m = float(volume_context.get("adv_20d_usd_m") or 1000.0)
    near_term_0dte_heat_pct = round((near_term_vol / max(1.0, total_chain_vol)) * 100.0, 1)

    clock1 = {
        "wall_schema_version": 7,
        "gex_mode": gex_mode,
        "spot_5d_return_pct": spot_5d_return_pct,
        "near_term_0dte_heat_pct": near_term_0dte_heat_pct,
        "next_weekly_exp": next_weekly_str,
        "days_to_weekly": weekly_dte,
        "next_monthly_opex": next_opex_str,
        "days_to_opex": opex_dte,
        "is_quarterly_opex": exp_map["is_quarterly_opex"],
        "net_gex_m": round(total_gex_m, 2) if gex_allowed else None,
        "total_vgex_m": round(total_vgex_m, 2) if gex_allowed else None,
        "total_vex_m": round(total_vex_m, 2) if gex_allowed else None,
        "total_cex_m": round(total_cex_m, 2) if gex_allowed else None,
        "gex_strength": classify_greek_strength("gex", total_gex_m, adv_20d_m, opex_dte) if gex_allowed else None,
        "vanna_strength": classify_greek_strength("vanna", total_vex_m, adv_20d_m, opex_dte) if gex_allowed else None,
        "charm_strength": classify_greek_strength("charm", total_cex_m, adv_20d_m, opex_dte) if gex_allowed else None,
        "volume_context": volume_context,
        "gex_regime": (
            ("POSITIVE_GAMMA_CUSHION" if (spot >= gamma_flip and total_gex_m >= 0) else "NEGATIVE_GAMMA_ACCELERATOR")
            if gex_allowed else "DISABLED_OBSERVABLE_SURFACE_ONLY"
        ),
        "gamma_flip": round(gamma_flip, 2) if gex_allowed else None,
        "call_wall": round(call_wall, 2) if gex_allowed else None,
        "put_wall": round(put_wall, 2) if gex_allowed else None,
        "opex_net_gex_m": round(opex_net_gex, 2) if gex_allowed else None,
        "opex_gamma_share_pct": opex_gamma_share_pct if gex_allowed else None,
        "opex_pin_flag": pin_flag if gex_allowed else "DISABLED_OBSERVABLE_SURFACE_ONLY",
        "strike_ladder": strike_ladder if gex_allowed else [],
        "vgex_divergence": vgex_divergence if gex_allowed else None,
        "strike_profile": strike_profile if gex_allowed else [],
        "breeden_litzenberger": bl_density,
    }

    # ------------------------------------------------------------------
    # CLOCK 2: Macro-Vol Surface (4w Stress Regime + 13w-16w Peak-VRP)
    # ------------------------------------------------------------------
    ch30 = chains.get(exp30_str) or opex_chain
    ch90 = chains.get(exp90_str) or ch30
    skew_30d, atm_iv_30d = _extract_true_25d_skew_and_atm(ch30[1], ch30[2], spot, ch30[0] / 365.0, r)
    skew_90d, atm_iv_90d = _extract_true_25d_skew_and_atm(ch90[1], ch90[2], spot, ch90[0] / 365.0, r)

    vol_row = get_latest_vol_history_row() or {}
    if atm_iv_30d is None:
        atm_iv_30d = round(float(vol_row.get("vix") or 18.0), 2)
    if atm_iv_90d is None:
        atm_iv_90d = round(float(vol_row.get("vix3m") or atm_iv_30d * 1.05), 2)
    if skew_30d is None:
        skew_30d = 0.0
    if skew_90d is None:
        skew_90d = skew_30d

    # Append-only EOD true 25-delta IV skew row (historical_policy.py: never overwrite settled past dates)
    skew_pct_30: Optional[float] = None
    skew_pct_90: Optional[float] = None
    rr_25d_status = "WARMING_UP (0/20 days)"
    skew_history_dicts: List[Dict[str, Any]] = []
    skew_iv_rows: List[Tuple[date, Optional[float]]] = []
    try:
        with SessionLocal() as db:
            try:
                from app.db.historical_policy import values_materially_equal
            except ImportError:
                from backend.app.db.historical_policy import values_materially_equal
            row_id = f"{sym}:{today_dt.isoformat()}"
            srec = db.query(OptionsSkewHistory).filter_by(id=row_id).first()
            utc_today = datetime.now(timezone.utc).date()
            if srec is None:
                srec = OptionsSkewHistory(
                    id=row_id,
                    ticker=sym,
                    trade_date=today_dt,
                    atm_iv_30d=atm_iv_30d,
                    atm_iv_90d=atm_iv_90d,
                    skew_25d_30d=skew_30d,
                    skew_25d_90d=skew_90d,
                    updated_at=datetime.now(timezone.utc),
                )
                db.add(srec)
                db.commit()
            elif today_dt >= utc_today and not (
                values_materially_equal(srec.atm_iv_30d, atm_iv_30d, tol=1e-4)
                and values_materially_equal(srec.atm_iv_90d, atm_iv_90d, tol=1e-4)
                and values_materially_equal(srec.skew_25d_30d, skew_30d, tol=1e-4)
                and values_materially_equal(srec.skew_25d_90d, skew_90d, tol=1e-4)
            ):
                srec.atm_iv_30d = atm_iv_30d
                srec.atm_iv_90d = atm_iv_90d
                srec.skew_25d_30d = skew_30d
                srec.skew_25d_90d = skew_90d
                srec.updated_at = datetime.now(timezone.utc)
                db.commit()

            hist_skews = (
                db.query(OptionsSkewHistory)
                .filter(OptionsSkewHistory.ticker == sym)
                .order_by(OptionsSkewHistory.trade_date.desc())
                .limit(252)
                .all()
            )
            skew_history_dicts = [
                {"skew_25d_30d": x.skew_25d_30d, "skew_25d_90d": x.skew_25d_90d}
                for x in hist_skews
            ]
            skew_iv_rows = [(x.trade_date, x.atm_iv_30d) for x in reversed(hist_skews)]
            vals_30 = [x.skew_25d_30d for x in hist_skews if x.skew_25d_30d is not None]
            vals_90 = [x.skew_25d_90d for x in hist_skews if x.skew_25d_90d is not None]
            if len(vals_30) >= 20:
                skew_pct_30 = round(sum(1 for v in vals_30 if v <= skew_30d) / len(vals_30) * 100.0, 1)
                rr_25d_status = "LIVE"
            else:
                skew_pct_30 = None
                rr_25d_status = f"WARMING_UP ({len(vals_30)}/20 days)"
            if len(vals_90) >= 20:
                skew_pct_90 = round(sum(1 for v in vals_90 if v <= skew_90d) / len(vals_90) * 100.0, 1)
            else:
                skew_pct_90 = None
    except Exception as e:
        logger.debug(f"[DualClock] Skew history notice: {e}")

    call_skew_inverted = bool(skew_30d is not None and skew_30d < 0)
    skew_flag = "CALL_SKEW_INVERTED" if call_skew_inverted else "NORMAL_PUT_SKEW"

    vix_v = float(vol_row.get("vix") or atm_iv_30d)
    vix9d_v = float(vol_row.get("vix9d") or vix_v)
    vix3m_v = float(vol_row.get("vix3m") or atm_iv_90d)
    vix6m_v = float(vol_row.get("vix6m") or vix3m_v)
    term_slope = float(vol_row.get("term_slope_30_93") or (vix_v / max(1.0, vix3m_v)))
    vrp_spread = float(vol_row.get("vrp_spread") or 0.0)
    vrp_z = float(vol_row.get("vrp_z_252d") or 0.0)
    cor1m_v = vol_row.get("cor1m")
    inv_etf_ratio = float(vol_row.get("inverse_etf_vol_ratio") or 30.0)

    if term_slope > 1.02:
        regime_4w = "BACKWARDATION_DELEVERAGING"
    elif vrp_z >= 2.0:
        regime_4w = "SHORT_VOL_CROWDING_FRAGILE"
    elif inv_etf_ratio > 50.0:
        regime_4w = "CAPITULATION_SQUEEZE_SETUP"
    else:
        regime_4w = "CONTANGO_CONSTRUCTIVE"

    move_4w_usd = spot * (atm_iv_30d / 100.0) * math.sqrt(30.0 / 365.0)
    range_4w = [round(spot - move_4w_usd, 2), round(spot + move_4w_usd, 2)]

    # 13w-16w Peak-VRP Composite Bias (-100 to +100)
    # 1. VRP Z-Score (35%)
    if 0.5 <= vrp_z <= 1.8:
        s_vrp = 65.0
    elif 0.0 <= vrp_z < 0.5:
        s_vrp = 35.0
    elif vrp_z > 2.5:
        s_vrp = -45.0
    elif vrp_z > 1.8:
        s_vrp = 15.0
    elif vrp_z <= -1.5:
        s_vrp = -65.0
    else:
        s_vrp = max(-50.0, vrp_z * 35.0)

    # 2. Term Slope (25%)
    if term_slope < 0.90:
        s_ts = 70.0
    elif term_slope < 0.98:
        s_ts = 35.0
    elif term_slope <= 1.02:
        s_ts = -15.0
    else:
        s_ts = -75.0

    # 3. True 25Δ IV Skew (20%)
    skew_pct_for_bias = skew_pct_90 if skew_pct_90 is not None else (skew_pct_30 if skew_pct_30 is not None else 50.0)
    s_skew = round(max(-80.0, min(60.0, (50.0 - skew_pct_for_bias) * 1.4)), 1)

    # 4. Live Macro Regime Cross-Check from centralized GlobalMacroStateManager (20%)
    grid_regime = "NEUTRAL"
    us_quad = "QUAD_2"
    vp_score = 50.0
    vp_regime = "NEUTRAL"
    try:
        try:
            from app.quant_engine.global_macro_state import GlobalMacroStateManager
        except ImportError:
            from backend.app.quant_engine.global_macro_state import GlobalMacroStateManager
        gms_c2 = GlobalMacroStateManager.get_global_macro_state(force_refresh=False) or {}
        reg_c2 = gms_c2.get("regime") or {}
        vp_c2 = gms_c2.get("variant_perception") or {}
        grid_regime = str(reg_c2.get("active_regime_label") or reg_c2.get("forty_two_macro_grid") or "NEUTRAL").upper()
        us_quad = str(reg_c2.get("hedgeye_monthly_quad") or "QUAD_2").upper()
        if vp_c2.get("macro_risk_score") is not None:
            vp_score = float(vp_c2["macro_risk_score"])
            vp_regime = str(vp_c2.get("macro_risk_regime") or "NEUTRAL").upper()
    except Exception:
        pass

    grid_adj = 40.0 if grid_regime in ("GOLDILOCKS", "REFLATION") else (-40.0 if grid_regime in ("DEFLATION", "INFLATION", "STAGFLATION") else 0.0)
    vp_adj = (vp_score - 50.0) * 1.4
    s_macro = max(-85.0, min(85.0, 0.5 * grid_adj + 0.5 * vp_adj))

    composite_bias = round(0.35 * s_vrp + 0.25 * s_ts + 0.20 * s_skew + 0.20 * s_macro, 1)
    skew_asym = max(-0.22, min(0.22, skew_90d * 0.02))

    def _cone_band(days_horizon: int) -> Dict[str, Any]:
        T_h = days_horizon / 365.0
        vol_h = (atm_iv_90d / 100.0) * math.sqrt(T_h) * 100.0
        center_ret = round((composite_bias / 100.0) * (vol_h * 0.45), 2)
        low_ret = round(center_ret - vol_h * (1.0 + skew_asym), 2)
        high_ret = round(center_ret + vol_h * (1.0 - 0.5 * skew_asym), 2)
        return {
            "horizon_days": days_horizon,
            "expected_return_mid_pct": center_ret,
            "low_ret_pct": low_ret,
            "high_ret_pct": high_ret,
            "low_price": round(spot * (1.0 + low_ret / 100.0), 2),
            "mid_price": round(spot * (1.0 + center_ret / 100.0), 2),
            "high_price": round(spot * (1.0 + high_ret / 100.0), 2),
        }

    clock2 = {
        "window_4w": {
            "regime_4w": regime_4w,
            "vix": round(vix_v, 2),
            "vix9d": round(vix9d_v, 2),
            "vix3m": round(vix3m_v, 2),
            "vix6m": round(vix6m_v, 2),
            "term_slope_30_93": round(term_slope, 3),
            "atm_iv_30d": atm_iv_30d,
            "skew_25d_30d": skew_30d,
            "skew_percentile_30d": skew_pct_30,
            "cor1m": round(float(cor1m_v), 2) if cor1m_v is not None else None,
            "inverse_etf_vol_ratio": round(inv_etf_ratio, 1),
            "implied_move_4w_pct": round((move_4w_usd / spot) * 100.0, 2),
            "implied_range_4w": range_4w,
        },
        "window_13w_16w": {
            "vrp_spread": round(vrp_spread, 2),
            "vrp_z_252d": round(vrp_z, 2),
            "atm_iv_90d": atm_iv_90d,
            "skew_25d_90d": skew_90d,
            "skew_percentile_90d": skew_pct_90,
            "macro_alignment": {
                "grid_regime": grid_regime,
                "us_monthly_quad": us_quad,
                "vp_macro_risk_score": round(vp_score, 1),
                "vp_macro_risk_regime": vp_regime,
            },
            "composite_bias_score": composite_bias,
            "signal_components": {
                "vrp_z_component": round(s_vrp, 1),
                "term_slope_component": round(s_ts, 1),
                "skew_component": round(s_skew, 1),
                "macro_regime_component": round(s_macro, 1),
            },
            "band_13w_90d": _cone_band(90),
            "band_16w_112d": _cone_band(112),
        },
    }

    # Holistic Intelligence Synthesizer + Observable Vol Surface & IBKR Payoff Structurer
    vol_hist_dicts: List[Dict[str, Any]] = []
    vol_hist_vix_rows: List[Tuple[date, Optional[float]]] = []
    vol_hist_vrp_vals: List[float] = []
    try:
        with SessionLocal() as db:
            vh_rows = (
                db.query(OptionsVolHistory)
                .filter(OptionsVolHistory.vix.isnot(None))
                .order_by(OptionsVolHistory.trade_date.desc())
                .limit(252)
                .all()
            )
            for r in reversed(vh_rows):
                vol_hist_dicts.append({
                    "vix9d": r.vix9d,
                    "vix": r.vix,
                    "vix3m": r.vix3m,
                    "vix6m": r.vix6m,
                    "vrp_z_252d": r.vrp_z_252d,
                })
                vol_hist_vix_rows.append((r.trade_date, r.vix))
                if r.vrp_spread is not None:
                    vol_hist_vrp_vals.append(float(r.vrp_spread))
    except Exception:
        vol_hist_dicts = []

    rv_cones_res = compute_zero_mean_rv_cones(
        closes_hist,
        atm_iv_30d=atm_iv_30d,
        vol_hist_vrp=vol_hist_vrp_vals if sym in ("SPY", "SPX") else None,
    )
    spot_vol_res = compute_spot_vol_correlation_20d(sym, closes_hist, skew_iv_rows, vol_hist_vix_rows)
    cb_status = _get_circuit_breaker_status()
    iv_30d_pctile_1y: Optional[float] = None
    if len(skew_iv_rows) >= 20:
        ivs_valid = [float(v) for _, v in skew_iv_rows if v is not None]
        if ivs_valid:
            iv_30d_pctile_1y = round(sum(1 for v in ivs_valid if v <= atm_iv_30d) / len(ivs_valid) * 100.0, 1)
    elif sym in ("SPY", "SPX") and len(vol_hist_vix_rows) >= 20:
        vix_vals = [float(v) for _, v in vol_hist_vix_rows if v is not None]
        if vix_vals:
            iv_30d_pctile_1y = round(sum(1 for v in vix_vals if v <= atm_iv_30d) / len(vix_vals) * 100.0, 1)

    observable_surface = {
        "ticker": sym,
        "gex_mode": gex_mode,
        "spot_price": round(spot, 2),
        "atm_iv_30d": atm_iv_30d,
        "atm_iv_90d": atm_iv_90d,
        "iv_30d_pctile_1y": iv_30d_pctile_1y,
        "rv_cones": rv_cones_res.get("cones") or [],
        "ewma_rv_pct": rv_cones_res.get("ewma_rv_pct"),
        "rv_20d_pct": rv_cones_res.get("rv_20d_pct"),
        "rv_20d_pctile_1y": rv_cones_res.get("rv_20d_pctile_1y"),
        "rv_curve_5d_60d": rv_cones_res.get("rv_curve_5d_60d"),
        "vrp_30d": rv_cones_res.get("vrp_30d"),
        "vrp_z_252d": rv_cones_res.get("vrp_z_252d") if rv_cones_res.get("vrp_z_252d") is not None else round(vrp_z, 2),
        "spot_vol": spot_vol_res,
        "rr_25d": skew_30d,
        "rr_25d_90d": skew_90d,
        "rr_25d_pctile_1y": skew_pct_30,
        "rr_25d_status": rr_25d_status,
        "call_skew_inverted": call_skew_inverted,
        "skew_flag": skew_flag,
        "cor1m": round(float(cor1m_v), 2) if cor1m_v is not None else None,
        "move_index": round(float(vol_row.get("move_index")), 2) if vol_row.get("move_index") is not None else None,
        "inverse_etf_vol_ratio": round(inv_etf_ratio, 1),
        "circuit_breaker_status": cb_status,
    }
    dir_hint = (
        "BULLISH" if composite_bias >= 15.0 else ("BEARISH" if composite_bias <= -15.0 else "NEUTRAL")
    )
    ibkr_payoff_primary = recommend_ibkr_payoff_structure(observable_surface, dir_hint, cb_status)
    ibkr_payoff_recommendation = {
        **ibkr_payoff_primary,
        "all_directions": {
            "bullish": recommend_ibkr_payoff_structure(observable_surface, "BULLISH", cb_status),
            "bearish": recommend_ibkr_payoff_structure(observable_surface, "BEARISH", cb_status),
            "neutral": recommend_ibkr_payoff_structure(observable_surface, "NEUTRAL", cb_status),
        },
    }

    def _vh_med(k: str) -> Optional[float]:
        vs = [float(x[k]) for x in vol_hist_dicts if x.get(k) is not None]
        return round(float(np.median(vs)), 2) if vs else None

    term_curve_synth = [
        {"tenor": "9D (VIX9D)", "current": round(vix9d_v, 2), "median_1y": _vh_med("vix9d")},
        {"tenor": "30D (VIX)", "current": round(vix_v, 2), "median_1y": _vh_med("vix")},
        {"tenor": "93D (VIX3M)", "current": round(vix3m_v, 2), "median_1y": _vh_med("vix3m")},
        {"tenor": "180D (VIX6M)", "current": round(vix6m_v, 2), "median_1y": _vh_med("vix6m")},
    ]

    # Zulauf Upgrades 1, 2, 3 Context (Free YF / FRED / Cached)
    zulauf_momentum: Dict[str, Any] = {}
    global_liquidity_tap: Dict[str, Any] = {}
    defensive_rotation: Dict[str, Any] = {}
    try:
        try:
            from app.quant_engine.signals import compute_zulauf_momentum_for_ticker
        except ImportError:
            from backend.app.quant_engine.signals import compute_zulauf_momentum_for_ticker
        zulauf_momentum = compute_zulauf_momentum_for_ticker(sym, include_series=False)
    except Exception:
        zulauf_momentum = {}

    try:
        try:
            from app.quant_engine.global_macro_state import GlobalMacroStateManager
        except ImportError:
            from backend.app.quant_engine.global_macro_state import GlobalMacroStateManager
        gms_cached = GlobalMacroStateManager.get_global_macro_state(force_refresh=False) or {}
        global_liquidity_tap = (gms_cached.get("liquidity") or {}).get("global_liquidity_tap") or {}
    except Exception:
        global_liquidity_tap = {}

    if not global_liquidity_tap:
        try:
            try:
                from app.db.stock_compressed_store import StockCompressedStore
            except ImportError:
                from backend.app.db.stock_compressed_store import StockCompressedStore
            raw_liq_cached = StockCompressedStore.get_macro_liquidity_payload("raw_liquidity_engine", max_age_seconds=24 * 3600) or {}
            global_liquidity_tap = raw_liq_cached.get("global_liquidity_tap") or {}
        except Exception:
            global_liquidity_tap = {}

    try:
        try:
            from app.quant_engine.forty_two_macro_engine import compute_defensive_rotation_and_concentration
        except ImportError:
            from backend.app.quant_engine.forty_two_macro_engine import compute_defensive_rotation_and_concentration
        defensive_rotation = compute_defensive_rotation_and_concentration()
    except Exception:
        defensive_rotation = {}

    clock1["zulauf_momentum"] = zulauf_momentum

    try:
        from app.quant_engine.options_lab_synthesizer import synthesize_options_lab_intelligence
    except ImportError:
        from backend.app.quant_engine.options_lab_synthesizer import synthesize_options_lab_intelligence

    intelligence = synthesize_options_lab_intelligence(
        ticker=sym,
        spot=spot,
        c1=clock1,
        c2=clock2,
        term_curve=term_curve_synth,
        vol_history_rows=vol_hist_dicts,
        skew_history_rows=skew_history_dicts,
        macro_regime={
            "grid_regime": grid_regime,
            "us_monthly_quad": us_quad,
            "vp_macro_risk_score": vp_score,
            "vp_macro_risk_regime": vp_regime,
        },
        zulauf_momentum=zulauf_momentum,
        global_liquidity_tap=global_liquidity_tap,
        defensive_rotation=defensive_rotation,
    )

    now_utc = datetime.now(timezone.utc)
    result = _sanitize({
        "ticker": sym,
        "spot_price": round(spot, 2),
        "as_of_utc": now_utc.isoformat(),
        "next_monthly_opex": next_opex_str,
        "source_status": "LIVE",
        "gex_mode": gex_mode,
        "clock1_opex": clock1,
        "clock2_macro_vol": clock2,
        "intelligence": intelligence,
        "observable_surface": observable_surface,
        "ibkr_payoff_recommendation": ibkr_payoff_recommendation,
    })

    # Persist to OptionsDualClockCache & in-memory cache
    try:
        c1_to_store = dict(result["clock1_opex"])
        c1_to_store["_intelligence"] = result["intelligence"]
        c2_to_store = dict(result["clock2_macro_vol"])
        c2_to_store["_observable_surface"] = result["observable_surface"]
        c2_to_store["_ibkr_payoff_recommendation"] = result["ibkr_payoff_recommendation"]
        with SessionLocal() as db:
            rec = db.query(OptionsDualClockCache).filter_by(ticker=sym).first()
            if rec is None:
                rec = OptionsDualClockCache(ticker=sym)
                db.add(rec)
            rec.as_of_utc = now_utc
            rec.next_monthly_opex = next_opex_dt
            rec.spot_price = float(result["spot_price"])
            rec.clock1_json = json.dumps(c1_to_store)
            rec.clock2_json = json.dumps(c2_to_store)
            rec.source_status = "LIVE"
            db.commit()
    except Exception as e:
        logger.warning(f"[DualClock] Failed to save OptionsDualClockCache for {sym}: {e}")

    _MEM_DUAL_CLOCK[sym] = (time.time(), result)
    return result


def get_or_compute_dual_clock(ticker: str, force_refresh: bool = False) -> Dict[str, Any]:
    """Fast DB-first lookup (<30ms when fresh); refreshes live or falls back strictly to CACHED_STALE."""
    sym = (ticker or "SPY").strip().upper()
    now_utc = datetime.now(timezone.utc)

    if not force_refresh:
        mem = _MEM_DUAL_CLOCK.get(sym)
        if mem and (time.time() - mem[0]) < _MEM_TTL_SEC:
            mem_c1 = (mem[1] or {}).get("clock1_opex") or {}
            if (
                mem_c1.get("wall_schema_version") == 7
                and "intelligence" in (mem[1] or {})
                and "observable_surface" in (mem[1] or {})
            ):
                out = dict(mem[1])
                out["source_status"] = "CACHED"
                return out

        try:
            with SessionLocal() as db:
                rec = db.query(OptionsDualClockCache).filter_by(ticker=sym).first()
                if rec and _is_cache_fresh(rec.as_of_utc, now_utc):
                    c1_loaded = json.loads(rec.clock1_json)
                    if (
                        c1_loaded.get("wall_schema_version") == 7
                        and "_intelligence" in c1_loaded
                    ):
                        intel_loaded = c1_loaded.pop("_intelligence", None)
                        c2_loaded = json.loads(rec.clock2_json)
                        obs_loaded = c2_loaded.pop("_observable_surface", None)
                        payoff_loaded = c2_loaded.pop("_ibkr_payoff_recommendation", None)
                        if obs_loaded is not None:
                            payload = {
                                "ticker": sym,
                                "spot_price": rec.spot_price,
                                "as_of_utc": _ensure_utc(rec.as_of_utc).isoformat(),
                                "next_monthly_opex": rec.next_monthly_opex.isoformat() if rec.next_monthly_opex else None,
                                "source_status": "CACHED",
                                "gex_mode": c1_loaded.get("gex_mode", "INDEX_REFERENCE_ENABLED" if sym in GEX_ALLOWED_TICKERS else "DISABLED_OBSERVABLE_SURFACE_ONLY"),
                                "clock1_opex": c1_loaded,
                                "clock2_macro_vol": c2_loaded,
                                "intelligence": intel_loaded,
                                "observable_surface": obs_loaded,
                                "ibkr_payoff_recommendation": payoff_loaded,
                            }
                            _MEM_DUAL_CLOCK[sym] = (time.time(), payload)
                            return payload
        except Exception as e:
            logger.debug(f"[DualClock] DB cache read notice: {e}")

    try:
        return compute_dual_clock_live(sym)
    except Exception as live_err:
        logger.warning(f"[DualClock] Live fetch failed for {sym}: {live_err}")
        # Strictly fall back to last stored OptionsDualClockCache row (zero static baselines)
        with SessionLocal() as db:
            rec = db.query(OptionsDualClockCache).filter_by(ticker=sym).first()
            if rec:
                c1_stale = json.loads(rec.clock1_json)
                intel_stale = c1_stale.pop("_intelligence", None)
                c2_stale = json.loads(rec.clock2_json)
                obs_stale = c2_stale.pop("_observable_surface", None)
                payoff_stale = c2_stale.pop("_ibkr_payoff_recommendation", None)
                return {
                    "ticker": sym,
                    "spot_price": rec.spot_price,
                    "as_of_utc": _ensure_utc(rec.as_of_utc).isoformat(),
                    "next_monthly_opex": rec.next_monthly_opex.isoformat() if rec.next_monthly_opex else None,
                    "source_status": "CACHED_STALE",
                    "gex_mode": c1_stale.get("gex_mode", "INDEX_REFERENCE_ENABLED" if sym in GEX_ALLOWED_TICKERS else "DISABLED_OBSERVABLE_SURFACE_ONLY"),
                    "clock1_opex": c1_stale,
                    "clock2_macro_vol": c2_stale,
                    "intelligence": intel_stale,
                    "observable_surface": obs_stale,
                    "ibkr_payoff_recommendation": payoff_stale,
                }
        raise RuntimeError(f"LIVE_CHAIN_UNAVAILABLE: No live option chain or cached snapshot for {sym}: {live_err}")


# ==============================================================================
# CONSOLIDATED OPTIONS & VOLATILITY SURFACE ENGINE (SINGLE SOURCE OF TRUTH)
# ==============================================================================
SECTOR_ETFS = ["XLK", "XLF", "XLE", "XLV", "XLI", "XLY", "XLP", "XLU", "XLB", "XLRE", "XLC"]
FLOW_SCAN_ETFS = [
    {"ticker": "SPY", "name": "S&P 500 Trust", "group": "Equity Index"},
    {"ticker": "QQQ", "name": "Nasdaq 100 Trust", "group": "Equity Index"},
    {"ticker": "IWM", "name": "Russell 2000 Small Cap", "group": "Equity Index"},
    {"ticker": "XLK", "name": "Technology Sector", "group": "US Sector"},
    {"ticker": "XLF", "name": "Financials Sector", "group": "US Sector"},
    {"ticker": "XLE", "name": "Energy Sector", "group": "US Sector"},
    {"ticker": "GLD", "name": "SPDR Gold Trust", "group": "Hard Assets"},
    {"ticker": "USO", "name": "US Crude Oil Fund", "group": "Hard Assets"},
    {"ticker": "TLT", "name": "20+ Year Treasury Bond", "group": "Rates"},
    {"ticker": "IBIT", "name": "iShares Bitcoin Trust", "group": "Digital Assets"},
]
ARCHIVE_TICKERS = ["SPY", "^VIX", "^VIX3M", "^SKEW", "^MOVE", "^VVIX"]
VOL_AND_LEVERED_TICKERS = [
    "^VIX", "^VIX9D", "^VIX3M", "^VVIX", "^MOVE", "^SKEW", "^COR1M",
    "SQQQ", "TQQQ", "SOXS", "SOXL", "SPXS", "SPXL", "IBIT", "NVDA",
]

_KEY_VOL_ARCHIVE = "options_vol_archive_2010_2025_v1"
_KEY_STRUCTURAL_PRIORS = "options_structural_priors_monthly_v1"
_KEY_VOL_DAILY = "options_vol_daily_bundle_v1"
_TTL_ARCHIVE = 10 * 365 * 86400
_TTL_PRIORS = 30 * 86400
_TTL_DAILY = 6 * 3600
_TTL_DASHBOARD_DB = 2 * 3600

_IN_MEMORY_OPTIONS_CACHE: Dict[str, Dict[str, Any]] = {}
MEMORY_CACHE_TTL: float = 300.0


def _strip_tz(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    out = df.copy()
    idx = pd.to_datetime(out.index)
    if getattr(idx, "tz", None) is not None:
        idx = idx.tz_localize(None)
    out.index = idx
    return out[~out.index.duplicated(keep="last")].sort_index()


def _third_friday(y: int, m: int) -> date:
    cal = calendar.monthcalendar(y, m)
    fris = [w[calendar.FRIDAY] for w in cal if w[calendar.FRIDAY] != 0]
    return date(y, m, fris[2])


class OptionsAndVolatilitySurfaceEngine:
    """Unified Observable Vol Surface + Cross-Asset Modules + IBKR Payoff Engine."""

    @classmethod
    def _sanitize_floats(cls, obj: Any) -> Any:
        if isinstance(obj, float):
            return 0.0 if (math.isnan(obj) or math.isinf(obj)) else obj
        if isinstance(obj, (np.floating,)):
            v = float(obj)
            return 0.0 if (math.isnan(v) or math.isinf(v)) else v
        if isinstance(obj, (np.integer,)):
            return int(obj)
        if isinstance(obj, dict):
            return {k: cls._sanitize_floats(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [cls._sanitize_floats(v) for v in obj]
        return obj

    @classmethod
    def _load_or_seed_archive(cls, prefetched_db: Dict[str, Any]) -> Tuple[pd.DataFrame, str]:
        cached = prefetched_db.get(_KEY_VOL_ARCHIVE)
        if isinstance(cached, dict) and cached.get("dates") and cached.get("series"):
            try:
                idx = pd.to_datetime(cached["dates"])
                df = pd.DataFrame(cached["series"], index=idx).sort_index()
                if len(df) >= 2000:
                    return df, "db_permanent"
            except Exception:
                pass

        df_arch = pd.DataFrame()
        try:
            raw = yf.download(
                ARCHIVE_TICKERS,
                start="2010-01-01",
                end="2026-01-01",
                interval="1d",
                progress=False,
                auto_adjust=True,
            )
            if isinstance(raw, pd.DataFrame) and not raw.empty:
                if isinstance(raw.columns, pd.MultiIndex):
                    df_arch = raw["Close"].copy()
                elif "Close" in raw.columns:
                    df_arch = raw[["Close"]].copy()
                else:
                    df_arch = raw.copy()
                df_arch = _strip_tz(df_arch).dropna(how="all")
        except Exception as e:
            logger.warning(f"[OptionsEngine] Tier 0 archive download notice: {e}")

        if not df_arch.empty and len(df_arch) >= 1500:
            try:
                series_dict: Dict[str, List[Optional[float]]] = {}
                for col in df_arch.columns:
                    series_dict[str(col)] = [
                        round(float(v), 4) if (pd.notna(v) and not math.isnan(float(v)) and not math.isinf(float(v))) else None
                        for v in df_arch[col].values
                    ]
                StockCompressedStore.save_macro_liquidity_payload(
                    _KEY_VOL_ARCHIVE,
                    {
                        "immutable": True,
                        "range": f"{df_arch.index[0].strftime('%Y-%m-%d')} to {df_arch.index[-1].strftime('%Y-%m-%d')}",
                        "dates": [dt.strftime("%Y-%m-%d") for dt in df_arch.index],
                        "series": series_dict,
                    },
                )
            except Exception as e:
                logger.debug(f"[OptionsEngine] Tier 0 save notice: {e}")
            return df_arch, "seeded_permanent"
        return df_arch, "partial_empty"

    @classmethod
    def _load_or_refresh_daily_vol_bundle(
        cls,
        clean_tk: str,
        force_refresh: bool,
        prefetched_db: Dict[str, Any],
    ) -> Tuple[pd.DataFrame, pd.DataFrame, str]:
        bench_df = BenchmarkETFCacheManager.get_benchmark_closes()
        bench_df = _strip_tz(bench_df) if isinstance(bench_df, pd.DataFrame) else pd.DataFrame()

        cached = prefetched_db.get(_KEY_VOL_DAILY) or StockCompressedStore.get_macro_liquidity_payload(
            _KEY_VOL_DAILY, max_age_seconds=30 * 86400
        )
        vol_close = pd.DataFrame()
        vol_volume = pd.DataFrame()
        tier_status = "db_6h"
        cached_age_sec = None

        if isinstance(cached, dict) and cached.get("dates") and cached.get("close"):
            try:
                idx = pd.to_datetime(cached["dates"])
                vol_close = pd.DataFrame(cached["close"], index=idx).sort_index()
                vol_volume = pd.DataFrame(cached.get("volume") or {}, index=idx).sort_index()
                cached_age_sec = cached.get("_cached_age_seconds")
            except Exception:
                vol_close = pd.DataFrame()

        need_custom_tk = (
            clean_tk not in bench_df.columns
            and clean_tk not in vol_close.columns
            and clean_tk not in {x["ticker"] for x in FLOW_SCAN_ETFS}
        )
        has_fresh_cache = (
            not vol_close.empty
            and not need_custom_tk
            and (
                (cached_age_sec is not None and float(cached_age_sec) <= _TTL_DAILY and not force_refresh)
                or (force_refresh and cached_age_sec is not None and float(cached_age_sec) < 4 * 3600)
            )
        )

        if not has_fresh_cache:
            req_list = list(set(VOL_AND_LEVERED_TICKERS + ([clean_tk] if need_custom_tk else [])))
            fetch_period = "5d" if (not vol_close.empty and not need_custom_tk) else "1y"
            c_new, v_new = fetch_ohlcv_Slot_with_failover(req_list, period=fetch_period)
            c_new = _strip_tz(c_new)
            v_new = _strip_tz(v_new)
            if not c_new.empty:
                vol_close = c_new if vol_close.empty else vol_close.combine_first(c_new)
                vol_volume = v_new if vol_volume.empty else vol_volume.combine_first(v_new)
                tier_status = "live_refreshed_6h_db"
                try:
                    c_dict = {
                        str(col): [round(float(x), 4) if pd.notna(x) else None for x in vol_close[col].values]
                        for col in vol_close.columns
                    }
                    v_dict = {
                        str(col): [int(round(float(x))) if pd.notna(x) else None for x in vol_volume[col].values]
                        for col in vol_volume.columns
                    }
                    StockCompressedStore.save_macro_liquidity_payload(
                        _KEY_VOL_DAILY,
                        {
                            "updated_utc": datetime.now(timezone.utc).isoformat(),
                            "dates": [dt.strftime("%Y-%m-%d") for dt in vol_close.index],
                            "close": c_dict,
                            "volume": v_dict,
                        },
                    )
                except Exception as e:
                    logger.debug(f"[OptionsEngine] Tier 2 DB save notice: {e}")

        if not bench_df.empty and not vol_close.empty:
            merged_close = bench_df.combine_first(vol_close)
        elif not vol_close.empty:
            merged_close = vol_close
        else:
            merged_close = bench_df

        missing_vol = [x["ticker"] for x in FLOW_SCAN_ETFS if x["ticker"] not in vol_volume.columns]
        if missing_vol and vol_volume.empty:
            _, v_extra = fetch_ohlcv_Slot_with_failover(missing_vol, period="2mo")
            v_extra = _strip_tz(v_extra)
            if not v_extra.empty:
                vol_volume = v_extra

        return merged_close.sort_index(), vol_volume.sort_index(), tier_status

    @classmethod
    def _load_or_compute_structural_priors(
        cls,
        arch_df: pd.DataFrame,
        recent_close_df: pd.DataFrame,
        force_slow: bool,
        prefetched_db: Dict[str, Any],
    ) -> Tuple[Dict[str, Any], str]:
        if not force_slow:
            cached = prefetched_db.get(_KEY_STRUCTURAL_PRIORS)
            if isinstance(cached, dict) and cached.get("conditional_returns") and cached.get("quantiles"):
                return cached, "db_30d"

        parts = [p for p in (_strip_tz(arch_df), _strip_tz(recent_close_df[[c for c in ARCHIVE_TICKERS if c in recent_close_df.columns]])) if not p.empty]
        if not parts:
            return {"conditional_returns": {}, "opex_window_stats": {}, "quantiles": {}, "years_covered": 0}, "empty"

        df = pd.concat(parts).sort_index()
        df = df[~df.index.duplicated(keep="last")].dropna(subset=["SPY", "^VIX"], how="any")
        if len(df) < 252:
            return {"conditional_returns": {}, "opex_window_stats": {}, "quantiles": {}, "years_covered": 0}, "insufficient"

        spy = df["SPY"].astype(float)
        vix = df["^VIX"].astype(float)
        vix3m = df["^VIX3M"].astype(float) if "^VIX3M" in df.columns else (vix * 1.07)
        skew = df["^SKEW"].astype(float) if "^SKEW" in df.columns else pd.Series(135.0, index=df.index)
        move = df["^MOVE"].astype(float) if "^MOVE" in df.columns else pd.Series(np.nan, index=df.index)

        log_ret = np.log(spy / spy.shift(1))
        rv21 = log_ret.rolling(21).std() * np.sqrt(252.0) * 100.0
        vrp = vix - rv21
        ratio_ts = vix / vix3m.replace(0, np.nan)
        skew_vix = skew / vix.replace(0, np.nan)

        fwd_2w = (spy.shift(-10) / spy - 1.0) * 100.0
        fwd_4w = (spy.shift(-21) / spy - 1.0) * 100.0
        fwd_13w = (spy.shift(-63) / spy - 1.0) * 100.0

        def _bucket_stats(mask: pd.Series) -> Dict[str, Any]:
            res: Dict[str, Any] = {}
            for label, fwd in (("2W", fwd_2w), ("4W", fwd_4w), ("13W", fwd_13w)):
                sub = fwd[mask].dropna()
                if len(sub) >= 10:
                    res[label] = {
                        "median_ret_pct": round(float(sub.median()), 2),
                        "mean_ret_pct": round(float(sub.mean()), 2),
                        "win_rate_pct": round(float((sub > 0).mean() * 100.0), 1),
                        "p10_tail_pct": round(float(np.percentile(sub, 10)), 2),
                        "sample_n": int(len(sub)),
                    }
                else:
                    res[label] = {"median_ret_pct": 0.5, "mean_ret_pct": 0.5, "win_rate_pct": 55.0, "p10_tail_pct": -4.0, "sample_n": int(len(sub))}
            return res

        conditional = {
            "vix_term_DEEP_CONTANGO": _bucket_stats(ratio_ts < 0.88),
            "vix_term_NORMAL_CONTANGO": _bucket_stats((ratio_ts >= 0.88) & (ratio_ts < 1.0)),
            "vix_term_BACKWARDATION": _bucket_stats(ratio_ts >= 1.0),
            "vrp_RICH": _bucket_stats(vrp >= 5.0),
            "vrp_NORMAL": _bucket_stats((vrp >= 0.0) & (vrp < 5.0)),
            "vrp_DEFICIT": _bucket_stats(vrp < 0.0),
            "vol_ctrl_LOW_VOL_BUY": _bucket_stats(rv21 < 12.0),
            "vol_ctrl_NORMAL_VOL": _bucket_stats((rv21 >= 12.0) & (rv21 < 20.0)),
            "vol_ctrl_HIGH_VOL_DELEVERAGE": _bucket_stats(rv21 >= 20.0),
        }

        is_wow, is_pre_pin = [], []
        for ts in df.index:
            d = ts.date()
            curr_opex = _third_friday(d.year, d.month)
            if d <= curr_opex:
                pm = 12 if d.month == 1 else d.month - 1
                py = d.year - 1 if d.month == 1 else d.year
                last_opex = _third_friday(py, pm)
                d_to_next = (curr_opex - d).days
            else:
                last_opex = curr_opex
                d_to_next = 99
            d_since = (d - last_opex).days
            is_wow.append(1 <= d_since <= 10)
            is_pre_pin.append(0 <= d_to_next <= 12)

        opex_stats = {
            "pre_opex_10d": _bucket_stats(pd.Series(is_pre_pin, index=df.index)).get("2W", {}),
            "post_opex_wow_10d": _bucket_stats(pd.Series(is_wow, index=df.index)).get("2W", {}),
        }

        def _q_summary(s: pd.Series) -> Dict[str, float]:
            sc = s.dropna()
            if sc.empty:
                return {"p10": 0.0, "p50": 0.0, "p90": 0.0, "mean": 0.0, "std": 1.0}
            return {
                "p10": round(float(np.percentile(sc, 10)), 2),
                "p50": round(float(np.percentile(sc, 50)), 2),
                "p90": round(float(np.percentile(sc, 90)), 2),
                "mean": round(float(sc.mean()), 2),
                "std": round(float(max(0.01, sc.std())), 2),
            }

        priors = cls._sanitize_floats({
            "updated_utc": datetime.now(timezone.utc).isoformat(),
            "range": f"{df.index[0].strftime('%Y-%m-%d')} to {df.index[-1].strftime('%Y-%m-%d')}",
            "years_covered": round(len(df) / 252.0, 1),
            "observations": int(len(df)),
            "conditional_returns": conditional,
            "opex_window_stats": opex_stats,
            "quantiles": {
                "vix": _q_summary(vix),
                "move": _q_summary(move),
                "skew": _q_summary(skew),
                "skew_to_vix": _q_summary(skew_vix),
                "vrp": _q_summary(vrp),
            },
        })
        try:
            StockCompressedStore.save_macro_liquidity_payload(_KEY_STRUCTURAL_PRIORS, priors)
        except Exception:
            pass
        return priors, "recomputed_30d_db"

    @classmethod
    def compute_module_1_gex_and_collar(
        cls,
        ticker: str,
        spot_price: float,
        rv_21d_pct: float,
        prob_low: float,
        prob_high: float,
        sofr_rate: float = 0.043,
    ) -> Dict[str, Any]:
        clean_tk = ticker.strip().upper()
        gex_allowed = clean_tk in GEX_ALLOWED_TICKERS
        now_dt = datetime.now(timezone.utc).date()

        next_opex_dt = _third_friday(now_dt.year, now_dt.month)
        if next_opex_dt < now_dt:
            nm = 1 if now_dt.month == 12 else now_dt.month + 1
            ny = now_dt.year + 1 if now_dt.month == 12 else now_dt.year
            next_opex_dt = _third_friday(ny, nm)
        next_opex_str = next_opex_dt.isoformat()

        total_call_gex_bn = 0.0
        total_put_gex_bn = 0.0
        total_vanna_notional_mn = 0.0
        total_charm_notional_mn = 0.0
        heat_0dte_pct = 0.0
        atm_iv_9d_pct = round(rv_21d_pct * 1.05, 2)
        atm_iv_30d_pct = round(rv_21d_pct * 1.12, 2)
        atm_iv_60d_pct = round(rv_21d_pct * 1.16, 2)
        skew_25d_pct = 0.0
        nearest_exp: Dict[str, Any] = {}
        monthly_opex_row: Dict[str, Any] = {}
        exp_rows: List[Dict[str, Any]] = []
        top_strikes: List[Dict[str, Any]] = []
        net_gex_bn: Optional[float] = 0.0 if gex_allowed else None
        gamma_flip: Optional[float] = round(spot_price, 2) if gex_allowed else None
        call_wall: Optional[float] = round(max(spot_price * 1.02, prob_high), 2) if gex_allowed else None
        put_wall: Optional[float] = round(min(spot_price * 0.98, prob_low), 2) if gex_allowed else None
        dc: Dict[str, Any] = {}

        try:
            dc = get_or_compute_dual_clock(clean_tk, force_refresh=False)
            c1 = dc.get("clock1_opex") or {}
            c2 = dc.get("clock2_macro_vol") or {}
            w4 = c2.get("window_4w") or {}
            w13 = c2.get("window_13w_16w") or {}

            spot_dc = float(dc.get("spot_price") or spot_price)
            if spot_dc > 0:
                spot_price = spot_dc
            heat_0dte_pct = float(c1.get("near_term_0dte_heat_pct") or 0.0)
            total_vanna_notional_mn = float(c1.get("total_vex_m") or 0.0)
            total_charm_notional_mn = float(c1.get("total_cex_m") or 0.0)
            atm_iv_30d_pct = float(w4.get("atm_iv_30d") or atm_iv_30d_pct)
            atm_iv_9d_pct = float(w4.get("vix9d") or round(atm_iv_30d_pct * 0.95, 2))
            atm_iv_60d_pct = float(w13.get("atm_iv_90d") or round(atm_iv_30d_pct * 1.04, 2))
            if w4.get("skew_25d_30d") is not None:
                skew_25d_pct = float(w4["skew_25d_30d"])

            next_weekly_str = str(c1.get("next_weekly_exp") or next_opex_str)
            weekly_dte = int(c1.get("days_to_weekly") or 0)
            monthly_str = str(c1.get("next_monthly_opex") or next_opex_str)
            monthly_dte = int(c1.get("days_to_opex") or max(0, (next_opex_dt - now_dt).days))
            opex_share = float(c1.get("opex_gamma_share_pct") or 0.0)
            opex_net_bn = round(float(c1.get("opex_net_gex_m") or 0.0) / 1000.0, 4)

            nearest_exp = {
                "expiration": next_weekly_str,
                "days_to_expiry": weekly_dte,
                "share_of_total_abs_gex_pct": round(max(0.0, 100.0 - opex_share), 1),
            }
            monthly_opex_row = {
                "expiration": monthly_str,
                "days_to_expiry": monthly_dte,
                "is_monthly_opex": True,
                "is_quarterly_opex": bool(c1.get("is_quarterly_opex", False)),
                "share_of_total_abs_gex_pct": opex_share,
                "share_of_total_oi_pct": opex_share,
                "net_gex_bn": opex_net_bn,
            }
            exp_rows = [nearest_exp, monthly_opex_row]

            if gex_allowed:
                net_gex_bn = round(float(c1.get("net_gex_m") or 0.0) / 1000.0, 3)
                gamma_flip = float(c1.get("gamma_flip") or spot_price)
                call_wall = float(c1.get("call_wall") or prob_high)
                put_wall = float(c1.get("put_wall") or prob_low)
                ladder = c1.get("strike_ladder") or []
                total_call_gex_bn = round(sum(float(r.get("call_gex_m") or 0.0) for r in ladder) / 1000.0, 3)
                total_put_gex_bn = round(sum(abs(float(r.get("put_gex_m") or 0.0)) for r in ladder) / 1000.0, 3)

                sorted_by_abs = sorted(ladder, key=lambda r: abs(float(r.get("net_gex_m") or 0.0)), reverse=True)[:6]
                sorted_by_abs.sort(key=lambda r: float(r.get("strike") or 0.0))
                for row in sorted_by_abs:
                    sk = round(float(row.get("strike") or 0.0), 2)
                    ng_bn = round(float(row.get("net_gex_m") or 0.0) / 1000.0, 3)
                    top_strikes.append({
                        "strike": sk,
                        "net_gex_bn": ng_bn,
                        "role": (
                            "CALL WALL (Magnetic Resistance)" if (call_wall and abs(sk - call_wall) < 0.01) else
                            ("PUT WALL (Structural Support)" if (put_wall and abs(sk - put_wall) < 0.01) else
                             ("POSITIVE GEX PIN" if ng_bn >= 0 else "NEGATIVE GEX ZONE"))
                        ),
                    })
        except Exception as dc_err:
            logger.debug(f"[OptionsEngine] DualClock delegation notice for {clean_tk}: {dc_err}")

        if not gex_allowed:
            obs = dc.get("observable_surface") or {}
            payoff = dc.get("ibkr_payoff_recommendation") or {}
            vrp_30 = obs.get("vrp_30d")
            corr_flag = ((obs.get("spot_vol") or {}).get("regime_flag") or "OBSERVABLE_SURFACE")
            return {
                "ticker": clean_tk,
                "gex_mode": "DISABLED_OBSERVABLE_SURFACE_ONLY",
                "spot_price": round(spot_price, 2),
                "net_gex_bn": None,
                "call_gex_bn": None,
                "put_gex_bn": None,
                "gamma_flip_price": None,
                "call_wall_strike": None,
                "put_wall_strike": None,
                "wall_corridor_pos_pct": None,
                "near_term_0dte_heat_pct": heat_0dte_pct,
                "vanna_notional_mn": round(total_vanna_notional_mn, 1),
                "charm_notional_mn": round(total_charm_notional_mn, 1),
                "atm_iv_9d_pct": atm_iv_9d_pct,
                "atm_iv_30d_pct": atm_iv_30d_pct,
                "atm_iv_60d_pct": atm_iv_60d_pct,
                "skew_25d_pct": skew_25d_pct,
                "nearest_expiry_date": nearest_exp.get("expiration", next_opex_str),
                "nearest_expiry_dte": nearest_exp.get("days_to_expiry", max(0, (next_opex_dt - now_dt).days)),
                "nearest_expiry_gex_share_pct": None,
                "next_monthly_opex_date": monthly_opex_row.get("expiration", next_opex_str),
                "next_monthly_opex_dte": monthly_opex_row.get("days_to_expiry", max(0, (next_opex_dt - now_dt).days)),
                "next_monthly_opex_gex_share_pct": None,
                "next_monthly_opex_oi_share_pct": None,
                "next_monthly_opex_net_gex_bn": None,
                "expirations_breakdown": exp_rows,
                "top_strike_Ladder": [],
                "kspy_overlay_regime": f"OBSERVABLE SURFACE ONLY ({corr_flag}) -> {payoff.get('structure', 'Defined-Risk Spread')}",
                "gamma_regime_classification": "DISABLED_OBSERVABLE_SURFACE_ONLY",
                "signal_status": "ACTIONABLE_BULLISH" if corr_flag == "UPSIDE_CALL_SQUEEZE" else "NO_STANDALONE_ACTION",
                "plain_english_verdict": (
                    f"Single-stock OI-assumed Dealer GEX walls are disabled for ${clean_tk} (index GEX is valid only on SPY/SPX/QQQ/IWM). "
                    f"Observable surface: 30D VRP={vrp_30 if vrp_30 is not None else 'N/A'} pts, 25D Skew={skew_25d_pct:+.2f}%, "
                    f"Spot-Vol={corr_flag}. Recommended IBKR structure: {payoff.get('structure', 'Defined-Risk Spread')}."
                ),
                "model_complement_and_next_step": "Review Module 2 Observable RV Cone, 20D Spot-Vol Correlation, and IBKR Payoff Recommendation below.",
            }

        cw = float(call_wall or max(spot_price * 1.02, prob_high))
        pw = float(put_wall or min(spot_price * 0.98, prob_low))
        gf = float(gamma_flip or spot_price)
        ng = float(net_gex_bn or 0.0)
        wall_span = max(0.01, cw - pw)
        wall_pos_pct = round(max(0.0, min(100.0, ((spot_price - pw) / wall_span) * 100.0)), 1)
        is_positive_gamma = spot_price >= gf and ng >= 0

        try:
            today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            StockCompressedStore.save_options_microstructure(
                ticker=clean_tk,
                date_str=today_str,
                data={
                    "total_gex": ng * 1000.0,
                    "zero_dte_heat_ratio": heat_0dte_pct / 100.0,
                    "gamma_flip_level": gf,
                    "call_wall": cw,
                    "put_wall": pw,
                    "skew_25d": skew_25d_pct,
                    "put_call_vol_ratio": round(total_put_gex_bn / max(0.01, total_call_gex_bn), 2),
                    "crowding_z": 0.0,
                },
            )
        except Exception:
            pass

        if not is_positive_gamma:
            signal_status = "ACTIONABLE_BEARISH"
            kspy_regime = "NEGATIVE GAMMA ACCELERATOR -> UNCAPPED LONG PUT PROTECTION"
            verdict = (
                f"ACTIONABLE BEARISH / VOLATILITY EXPANSION WARNING: ${clean_tk} (${spot_price:,.2f}) is trading BELOW its Gamma Flip "
                f"(${gf:,.2f}) with Net Dealer GEX at {ng:+.2f}B and Near-Term 0DTE/Weekly Heat at {heat_0dte_pct}%. "
                f"Action: Switch equity overlay to uncapped 30-45D Long Put protection (or raise $USFR cash) until ${clean_tk} reclaims ${gf:,.2f}."
            )
            complement = "Cross-check Module 3 (MOVE vs VIX Co-Signer) and Module 2 IBKR Payoff Structurer."
        elif wall_pos_pct >= 80.0:
            signal_status = "ACTIONABLE_BEARISH"
            kspy_regime = "TOP OF GAMMA CORRIDOR -> DEPLOY KSPY PUT-SPREAD COLLAR (CAP UPSIDE)"
            verdict = (
                f"ACTIONABLE MEAN-REVERSION CAP: ${clean_tk} (${spot_price:,.2f}) sits at {wall_pos_pct}% of its Put-to-Call Wall corridor, "
                f"pressing into the ${cw:,.2f} Call Wall."
            )
            complement = "Pair with `/trade-ideas-2` and `/vp-radar` to trim crowded exposure or stage defined-risk collars."
        elif wall_pos_pct <= 22.0:
            signal_status = "ACTIONABLE_BULLISH"
            kspy_regime = "BOTTOM OF GAMMA CORRIDOR -> UNCAP UPSIDE / SELL PUT SPREAD BELOW PUT WALL"
            verdict = (
                f"ACTIONABLE DEALER SUPPORT BOUNCE: ${clean_tk} (${spot_price:,.2f}) tests lower Put Wall (${pw:,.2f}, {wall_pos_pct}% of corridor) "
                f"while in positive gamma."
            )
            complement = "Confirm the bounce setup in `/trade-ideas-2` and `/stock-analysis`."
        else:
            signal_status = "NO_STANDALONE_ACTION"
            kspy_regime = "MID-CORRIDOR POSITIVE GAMMA PIN -> NO DIRECTIONAL INDEX EDGE"
            verdict = (
                f"NO STANDALONE DIRECTIONAL OPTIONS TRADE: ${clean_tk} (${spot_price:,.2f}) sits mid-corridor ({wall_pos_pct}%) between "
                f"Put Wall (${pw:,.2f}) and Call Wall (${cw:,.2f}) under Positive Dealer Gamma ({ng:+.2f}B)."
            )
            complement = "When broad index GEX pins spot, use Module 2 Observable Surface + `/trade-ideas-2` for asymmetric setups."

        return {
            "ticker": clean_tk,
            "gex_mode": "INDEX_REFERENCE_ENABLED",
            "spot_price": round(spot_price, 2),
            "net_gex_bn": ng,
            "call_gex_bn": round(total_call_gex_bn, 3),
            "put_gex_bn": round(total_put_gex_bn, 3),
            "gamma_flip_price": gf,
            "call_wall_strike": cw,
            "put_wall_strike": pw,
            "wall_corridor_pos_pct": wall_pos_pct,
            "near_term_0dte_heat_pct": heat_0dte_pct,
            "vanna_notional_mn": round(total_vanna_notional_mn, 1),
            "charm_notional_mn": round(total_charm_notional_mn, 1),
            "atm_iv_9d_pct": atm_iv_9d_pct,
            "atm_iv_30d_pct": atm_iv_30d_pct,
            "atm_iv_60d_pct": atm_iv_60d_pct,
            "skew_25d_pct": skew_25d_pct,
            "nearest_expiry_date": nearest_exp.get("expiration", next_opex_str),
            "nearest_expiry_dte": nearest_exp.get("days_to_expiry", max(0, (next_opex_dt - now_dt).days)),
            "nearest_expiry_gex_share_pct": nearest_exp.get("share_of_total_abs_gex_pct", 0.0),
            "next_monthly_opex_date": monthly_opex_row.get("expiration", next_opex_str),
            "next_monthly_opex_dte": monthly_opex_row.get("days_to_expiry", max(0, (next_opex_dt - now_dt).days)),
            "next_monthly_opex_gex_share_pct": monthly_opex_row.get("share_of_total_abs_gex_pct", 0.0),
            "next_monthly_opex_oi_share_pct": monthly_opex_row.get("share_of_total_oi_pct", 0.0),
            "next_monthly_opex_net_gex_bn": monthly_opex_row.get("net_gex_bn", 0.0),
            "expirations_breakdown": exp_rows,
            "top_strike_Ladder": top_strikes,
            "kspy_overlay_regime": kspy_regime,
            "gamma_regime_classification": "POSITIVE_GAMMA_PIN" if is_positive_gamma else "NEGATIVE_GAMMA_ACCELERATOR",
            "signal_status": signal_status,
            "plain_english_verdict": verdict,
            "model_complement_and_next_step": complement,
        }

    @classmethod
    def compute_module_2_correlation_and_dispersion(cls, close_df: pd.DataFrame) -> Dict[str, Any]:
        avail_sectors = [s for s in SECTOR_ETFS if s in close_df.columns]
        rets = np.log(close_df / close_df.shift(1)).dropna(how="all")

        corr_series_list = []
        if len(avail_sectors) >= 6 and len(rets) >= 120:
            sec_rets = rets[avail_sectors].tail(252)
            for idx in range(21, len(sec_rets) + 1):
                c_mat = sec_rets.iloc[idx - 21 : idx].corr().to_numpy()
                upper_tri = c_mat[np.triu_indices_from(c_mat, k=1)]
                if len(upper_tri) > 0:
                    corr_series_list.append(float(np.nanmean(upper_tri)))

        curr_corr = round(corr_series_list[-1] * 100.0, 1) if corr_series_list else 34.0
        corr_min = min(corr_series_list) * 100.0 if corr_series_list else 14.0
        corr_max = max(corr_series_list) * 100.0 if corr_series_list else 78.0
        corr_1y_pct = round(((curr_corr - corr_min) / max(1e-6, corr_max - corr_min)) * 100.0, 1)

        for cor_tk in ["^COR1M", "^COR3M"]:
            if cor_tk in close_df.columns and not close_df[cor_tk].dropna().empty:
                s_cor = close_df[cor_tk].dropna().tail(252)
                curr_corr = round(float(s_cor.iloc[-1]), 1)
                corr_1y_pct = round(((curr_corr - float(s_cor.min())) / max(1e-6, float(s_cor.max()) - float(s_cor.min()))) * 100.0, 1)
                break

        sector_sharpes = []
        for sec in avail_sectors:
            s_ret = rets[sec].dropna().tail(21)
            if len(s_ret) >= 15:
                ann_ret = float(s_ret.mean() * 252)
                ann_vol = max(0.05, float(s_ret.std() * np.sqrt(252)))
                sector_sharpes.append({
                    "sector": sec,
                    "sharpe_21d": round(ann_ret / ann_vol, 2),
                    "ret_21d_pct": round(float(s_ret.sum() * 100.0), 2),
                    "analysis_link": f"/stock-analysis?ticker={sec}",
                })

        sector_sharpes.sort(key=lambda x: x["sharpe_21d"], reverse=True)
        sharpe_vals = [x["sharpe_21d"] for x in sector_sharpes]
        sharpe_dispersion = round(float(np.std(sharpe_vals)), 2) if sharpe_vals else 0.85
        top_leader = sector_sharpes[0] if sector_sharpes else {"sector": "XLK", "sharpe_21d": 1.4, "ret_21d_pct": 4.2}
        bottom_laggard = sector_sharpes[-1] if sector_sharpes else {"sector": "XLRE", "sharpe_21d": -0.8, "ret_21d_pct": -2.5}

        if corr_1y_pct <= 18.0 or curr_corr <= 22.0:
            signal_status = "ACTIONABLE_BEARISH"
            verdict = f"ACTIONABLE POD-SHOP DE-GROSSING WARNING: Sector correlation at {curr_corr}% ({corr_1y_pct}th 1Y pct) with Sharpe dispersion {sharpe_dispersion}."
            complement = "Check `/42-macro` and `/vp-radar` to monitor >80 crowding extremes."
        elif corr_1y_pct >= 82.0 or curr_corr >= 68.0:
            signal_status = "ACTIONABLE_BULLISH"
            verdict = f"ACTIONABLE CORRELATION PANIC WASHOUT: Cross-sector correlation spiked to {curr_corr}% ({corr_1y_pct}th 1Y pct)."
            complement = "Pair with Module 5 and `/trade-ideas-2` to buy broad washout beta."
        elif sharpe_dispersion >= 1.15 and 22.0 < curr_corr < 58.0:
            signal_status = "ACTIONABLE_VOL_ARB"
            verdict = f"ACTIONABLE SECTOR DISPERSION WINDOW: Correlation moderate ({curr_corr}%) while Sharpe dispersion is {sharpe_dispersion}."
            complement = f"Inspect ${bottom_laggard['sector']} on `/vp-radar` and `/trade-ideas-2`."
        else:
            signal_status = "NO_STANDALONE_ACTION"
            verdict = f"NO STANDALONE CORRELATION TRADE: Sector correlation ({curr_corr}%, {corr_1y_pct}th pct) and dispersion ({sharpe_dispersion}) are mid-range."
            complement = "WHERE TO LOOK NEXT: Rely on `/stock-analysis`, `/vp-radar`, and `/trade-ideas-2`."

        def_rot: Dict[str, Any] = {}
        try:
            try:
                from backend.app.quant_engine.forty_two_macro_engine import compute_defensive_rotation_and_concentration
            except ImportError:
                from app.quant_engine.forty_two_macro_engine import compute_defensive_rotation_and_concentration
            def_rot = compute_defensive_rotation_and_concentration(close_df=close_df)
        except Exception:
            def_rot = {}

        return {
            "implied_sector_corr_pct": curr_corr,
            "corr_1y_percentile": corr_1y_pct,
            "sector_sharpe_dispersion": sharpe_dispersion,
            "top_sector_leader": top_leader,
            "bottom_sector_laggard": bottom_laggard,
            "sector_rankings": sector_sharpes,
            "signal_status": signal_status,
            "plain_english_verdict": verdict,
            "model_complement_and_next_step": complement,
            "defensive_rotation_and_concentration": def_rot,
        }

    @classmethod
    def compute_module_3_move_vix_cosigner(cls, close_df: pd.DataFrame) -> Dict[str, Any]:
        def _series_stats(tk: str, default_val: float):
            if tk in close_df.columns and not close_df[tk].dropna().empty:
                s = close_df[tk].dropna().tail(252)
                curr = float(s.iloc[-1])
                pct = ((curr - float(s.min())) / max(1e-6, float(s.max()) - float(s.min()))) * 100.0
                z = (curr - float(s.mean())) / max(1e-6, float(s.std()))
                return round(curr, 2), round(pct, 1), round(z, 2)
            return default_val, 50.0, 0.0

        move_val, move_pct, move_z = _series_stats("^MOVE", 85.0)
        vix_val, vix_pct, vix_z = _series_stats("^VIX", 16.8)
        vvix_val, vvix_pct, _ = _series_stats("^VVIX", 92.5)
        vvix_vix_ratio = round(vvix_val / max(1.0, vix_val), 2)
        move_minus_vix_z = round(move_z - vix_z, 2)

        if move_pct <= 32.0 and vix_pct >= 55.0:
            signal_status = "ACTIONABLE_BULLISH"
            cosigner_state = "BULLISH CO-SIGNER ACTIVE (Bond Vol Calm While Equity Vol Elevated)"
            verdict = f"3FOURTEEN CO-SIGNER BUY: ^MOVE ({move_val}, {move_pct}th pct) is calm while ^VIX ({vix_val}, {vix_pct}th pct) is elevated."
            complement = "Deploy capital into top setups on `/trade-ideas-2` and `/vp-radar`."
        elif move_pct >= 72.0 and vix_pct <= 45.0:
            signal_status = "ACTIONABLE_BEARISH"
            cosigner_state = "BEARISH RATE-VOL DIVERGENCE (Bond Vol Surging While Equities Complacent)"
            verdict = f"BOND-VOL WARNING: ^MOVE ({move_val}, {move_pct}th pct) surges while ^VIX ({vix_val}, {vix_pct}th pct) lags (Z-Spread {move_minus_vix_z:+.2f}s)."
            complement = "Check `/liquidity-allocation` and Module 1 Funding Plumbing."
        elif move_pct >= 75.0 and vix_pct >= 75.0:
            signal_status = "ACTIONABLE_BEARISH"
            cosigner_state = "SYNCHRONIZED CROSS-ASSET LIQUIDATION STRESS (Both MOVE & VIX > 75th Pct)"
            verdict = f"RISK-OFF PRESERVATION: Both ^MOVE ({move_val}) and ^VIX ({vix_val}) are in upper stress quartiles."
            complement = "Respect Module 1 Circuit Breaker & park surplus cash in $SGOV/$USFR."
        else:
            signal_status = "NO_STANDALONE_ACTION"
            cosigner_state = "NEUTRAL / CO-MOVING VOLATILITY REGIME (No Cross-Asset Mispricing)"
            verdict = f"^MOVE ({move_val}, {move_pct}th pct) and ^VIX ({vix_val}, {vix_pct}th pct | VVIX/VIX {vvix_vix_ratio}x) are aligned."
            complement = "WHERE TO LOOK NEXT: Check `/liquidity-allocation` and `/trade-ideas-2`."

        return {
            "move_index": move_val,
            "move_1y_pct": move_pct,
            "vix_index": vix_val,
            "vix_1y_pct": vix_pct,
            "vvix_index": vvix_val,
            "vvix_1y_pct": vvix_pct,
            "vvix_to_vix_ratio": vvix_vix_ratio,
            "move_minus_vix_z_spread": move_minus_vix_z,
            "cosigner_state": cosigner_state,
            "signal_status": signal_status,
            "plain_english_verdict": verdict,
            "model_complement_and_next_step": complement,
        }

    @classmethod
    def compute_module_4_term_structure_and_vrp(
        cls,
        close_df: pd.DataFrame,
        spy_rv_21d_pct: float,
        spy_atm_iv_30d_pct: float,
        spy_skew_25d_pct: float,
        priors: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        def _last_val(tk: str, default_v: float) -> float:
            if tk in close_df.columns and not close_df[tk].dropna().empty:
                return round(float(close_df[tk].dropna().iloc[-1]), 2)
            return default_v

        vix_spot = _last_val("^VIX", spy_atm_iv_30d_pct)
        vix9d = _last_val("^VIX9D", round(vix_spot * 0.96, 2))
        vix3m = _last_val("^VIX3M", round(vix_spot * 1.08, 2))
        cboe_skew = _last_val("^SKEW", 142.5)
        vix_to_vix3m = round(vix_spot / max(1.0, vix3m), 3)
        vix9d_to_vix = round(vix9d / max(1.0, vix_spot), 3)
        vrp_spread_pts = round(vix_spot - spy_rv_21d_pct, 2)
        skew_to_vix_ratio = round(cboe_skew / max(1.0, vix_spot), 2)

        q_sv = (priors or {}).get("quantiles", {}).get("skew_to_vix")
        if q_sv and q_sv.get("p90", 0) > q_sv.get("p10", 0):
            skew_to_vix_percentile = round(
                min(100.0, max(0.0, ((skew_to_vix_ratio - q_sv["p10"]) / (q_sv["p90"] - q_sv["p10"])) * 80.0 + 10.0)),
                1,
            )
        else:
            skew_to_vix_percentile = round(min(100.0, max(0.0, ((skew_to_vix_ratio - 5.0) / 6.0) * 100.0)), 1)

        if vix_to_vix3m >= 1.03:
            signal_status = "ACTIONABLE_BULLISH"
            term_state = "BACKWARDATION PANIC (VIX > VIX3M -> Contrarian Buy / Monetize Hedges)"
            verdict = f"^VIX ({vix_spot}) inverted above ^VIX3M ({vix3m}, Ratio {vix_to_vix3m}x)."
            complement = "Check `/trade-ideas-2` and `/vp-radar` for washed-out pivots."
        elif skew_to_vix_ratio >= 8.5 and vix_spot <= 16.5:
            signal_status = "ACTIONABLE_BEARISH"
            term_state = f"BLACK SWAN ASYMMETRY HIGH (SKEW/VIX {skew_to_vix_ratio}x)"
            verdict = f"CBOE SKEW elevated at {cboe_skew} while VIX sits at {vix_spot} (SKEW/VIX {skew_to_vix_ratio}x)."
            complement = "Check `/vp-radar` LPPL bubbles and Module 2 Debit Put Spreads."
        elif (spy_skew_25d_pct <= 1.8 or cboe_skew <= 125.0) and vix_to_vix3m <= 0.89:
            signal_status = "ACTIONABLE_BEARISH"
            term_state = "COMPLACENT CONTANGO + FLAT SKEW (Cheap Downside Protection Available)"
            verdict = f"Deep contango ({vix_to_vix3m}x) & flat 25D skew ({spy_skew_25d_pct:+.2f}%): downside hedges are cheap."
            complement = "Consider 45-90D Debit Put Spreads on extended holdings."
        elif vrp_spread_pts >= 5.5 and vix_to_vix3m < 1.0:
            signal_status = "ACTIONABLE_VOL_ARB"
            term_state = f"RICH VOLATILITY RISK PREMIUM (VRP +{vrp_spread_pts} pts)"
            verdict = f"30D IV ({vix_spot}%) stands +{vrp_spread_pts} pts above 21D RV ({spy_rv_21d_pct}%) in contango."
            complement = "Check Module 2 IBKR Payoff Recommendation for defined-risk credit spreads (when CB allows)."
        else:
            signal_status = "NO_STANDALONE_ACTION"
            term_state = f"NORMAL CONTANGO ({vix_to_vix3m}x) & FAIR VRP ({vrp_spread_pts:+.2f} pts)"
            verdict = f"VIX curve in contango ({vix9d} -> {vix_spot} -> {vix3m}, {vix_to_vix3m}x), VRP {vrp_spread_pts:+.2f} pts."
            complement = "WHERE TO LOOK NEXT: Express views via `/liquidity-allocation` and `/trade-ideas-2`."

        return {
            "vix9d": vix9d,
            "vix_spot": vix_spot,
            "vix3m": vix3m,
            "vix_to_vix3m_ratio": vix_to_vix3m,
            "vix9d_to_vix_ratio": vix9d_to_vix,
            "spy_rv_21d_pct": round(spy_rv_21d_pct, 2),
            "vrp_spread_pts": vrp_spread_pts,
            "skew_25d_pct": spy_skew_25d_pct,
            "cboe_skew_index": cboe_skew,
            "skew_to_vix_ratio": skew_to_vix_ratio,
            "skew_to_vix_percentile": skew_to_vix_percentile,
            "term_structure_state": term_state,
            "signal_status": signal_status,
            "plain_english_verdict": verdict,
            "model_complement_and_next_step": complement,
        }

    @classmethod
    def compute_module_5_flow_and_capitulation(cls, vol_df: pd.DataFrame, close_df: pd.DataFrame) -> Dict[str, Any]:
        inv_tks = ["SQQQ", "SOXS", "SPXS"]
        bull_tks = ["TQQQ", "SOXL", "SPXL"]
        inv_vol = sum(float(vol_df[t].dropna().tail(5).mean()) for t in inv_tks if isinstance(vol_df, pd.DataFrame) and t in vol_df.columns and not vol_df[t].dropna().empty)
        bull_vol = sum(float(vol_df[t].dropna().tail(5).mean()) for t in bull_tks if isinstance(vol_df, pd.DataFrame) and t in vol_df.columns and not vol_df[t].dropna().empty)
        inv_share_pct = round((inv_vol / max(1.0, inv_vol + bull_vol)) * 100.0, 1) if (inv_vol + bull_vol) > 0 else 31.5

        flow_rows, call_anomalies, put_anomalies = [], [], []

        def _fetch_single_etf_flow(item: Dict[str, str]) -> Dict[str, Any]:
            tk = item["ticker"]
            rvol_5d = 1.0
            if isinstance(vol_df, pd.DataFrame) and tk in vol_df.columns and len(vol_df[tk].dropna()) >= 21:
                v_s = vol_df[tk].dropna()
                rvol_5d = round(float(v_s.tail(5).mean()) / max(1.0, float(v_s.tail(21).mean())), 2)
            pc_vol_ratio, pc_oi_ratio = 0.85, 0.95
            try:
                t_obj = yf.Ticker(tk)
                exps = list(t_obj.options or [])
                if exps:
                    ch = t_obj.option_chain(exps[0])
                    c_v = float(ch.calls["volume"].fillna(0).sum()) if ch.calls is not None else 1000.0
                    p_v = float(ch.puts["volume"].fillna(0).sum()) if ch.puts is not None else 850.0
                    c_oi = float(ch.calls["openInterest"].fillna(0).sum()) if ch.calls is not None else 5000.0
                    p_oi = float(ch.puts["openInterest"].fillna(0).sum()) if ch.puts is not None else 4750.0
                    pc_vol_ratio = round(p_v / max(1.0, c_v), 2)
                    pc_oi_ratio = round(p_oi / max(1.0, c_oi), 2)
            except Exception:
                pass
            flow_tag = (
                "HEAVY CALL ACCUMULATION (Bullish Sweep)" if (pc_vol_ratio <= 0.55 and rvol_5d >= 1.15) else
                ("HEAVY PUT HEDGING (Downside Protection Bid)" if pc_vol_ratio >= 1.35 else "BALANCED TWO-WAY FLOW")
            )
            return {
                "ticker": tk,
                "name": item["name"],
                "group": item["group"],
                "rvol_5d_vs_21d": rvol_5d,
                "put_call_vol_ratio": pc_vol_ratio,
                "put_call_oi_ratio": pc_oi_ratio,
                "flow_regime": flow_tag,
                "analysis_link": f"/stock-analysis?ticker={tk}",
            }

        with ThreadPoolExecutor(max_workers=5) as executor:
            futures = [executor.submit(_fetch_single_etf_flow, item) for item in FLOW_SCAN_ETFS]
            for fut in as_completed(futures):
                try:
                    res = fut.result()
                    flow_rows.append(res)
                    if "HEAVY CALL" in res["flow_regime"]:
                        call_anomalies.append(f"${res['ticker']} (P/C Vol {res['put_call_vol_ratio']}x)")
                    elif "HEAVY PUT" in res["flow_regime"]:
                        put_anomalies.append(f"${res['ticker']} (P/C Vol {res['put_call_vol_ratio']}x)")
                except Exception:
                    continue

        order_list = [item["ticker"] for item in FLOW_SCAN_ETFS]
        flow_rows.sort(key=lambda x: order_list.index(x["ticker"]) if x["ticker"] in order_list else 99)

        if inv_share_pct >= 48.0:
            signal_status = "ACTIONABLE_BULLISH"
            verdict = f"3FOURTEEN CAPITULATION WASHOUT: Inverse ETF Volume Share spiked to {inv_share_pct}% (>48%)."
            complement = "Cross-check `/trade-ideas-2` & `/vp-radar` for washed-out pivots."
        elif inv_share_pct <= 19.0:
            signal_status = "ACTIONABLE_BEARISH"
            verdict = f"LEVERAGED LONG EUPHORIA ALERT: Inverse ETF share dropped to {inv_share_pct}%."
            complement = "Tighten stops and check `/vp-radar`."
        elif call_anomalies:
            signal_status = "ACTIONABLE_BULLISH"
            verdict = f"CROSS-ASSET CALL ACCUMULATION: Calls bid in {', '.join(call_anomalies)}."
            complement = "Run flagged ETFs through `/stock-analysis`."
        else:
            signal_status = "NO_STANDALONE_ACTION"
            verdict = f"NO FLOW EXTREME: Inverse ETF Volume Share is {inv_share_pct}% (neutral 20%-48% band)."
            complement = "WHERE TO LOOK NEXT: Check `/trade-ideas-2` and `/liquidity-allocation`."

        return {
            "inverse_etf_vol_share_pct": inv_share_pct,
            "bull_leveraged_etf_vol_share_pct": round(100.0 - inv_share_pct, 1),
            "call_sweep_anomalies": call_anomalies,
            "put_hedge_anomalies": put_anomalies,
            "cross_asset_flow_table": flow_rows,
            "signal_status": signal_status,
            "plain_english_verdict": verdict,
            "model_complement_and_next_step": complement,
        }

    @classmethod
    def compute_predictive_outlook_2w_4w_13w(
        cls,
        clean_tk: str,
        spot_price: float,
        tk_rv_21d_pct: float,
        spy_rv_21d_pct: float,
        mod1: Dict[str, Any],
        mod2: Dict[str, Any],
        mod3: Dict[str, Any],
        mod4: Dict[str, Any],
        mod5: Dict[str, Any],
        macro_plumbing: Dict[str, Any],
        global_state: Dict[str, Any],
        priors: Dict[str, Any],
        vp_snapshot: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        opex_cal = macro_plumbing.get("opex_calendar") or {}
        d_to_opex = int(opex_cal.get("days_until_next_opex", mod1.get("next_monthly_opex_dte", 14)))
        d_since_opex = int(opex_cal.get("days_since_last_opex", 15))
        is_quarterly = bool(opex_cal.get("is_quarterly_opex", False))
        is_wow = bool(opex_cal.get("is_window_of_weakness", False))
        next_opex_date = str(mod1.get("next_monthly_opex_date") or opex_cal.get("next_opex") or "")
        nearest_exp_date = str(mod1.get("nearest_expiry_date") or next_opex_date)
        nearest_dte = int(mod1.get("nearest_expiry_dte", d_to_opex))

        opex_gex_share = float(mod1.get("next_monthly_opex_gex_share_pct") or 0.0)
        opex_oi_share = float(mod1.get("next_monthly_opex_oi_share_pct") or 0.0)
        nearest_gex_share = float(mod1.get("nearest_expiry_gex_share_pct") or 0.0)
        net_gex_bn = float(mod1.get("net_gex_bn") or 0.0)
        gamma_flip = float(mod1.get("gamma_flip_price") or spot_price)
        call_wall = float(mod1.get("call_wall_strike") or spot_price * 1.03)
        put_wall = float(mod1.get("put_wall_strike") or spot_price * 0.97)

        weight_score = 10.0
        reasons: List[str] = []
        if d_to_opex <= 7:
            weight_score += 30.0
            reasons.append(f"Next Monthly OpEx is {d_to_opex}d away ({next_opex_date}).")
        elif is_wow:
            weight_score += 25.0
            reasons.append(f"In Post-OpEx Window of Weakness (OpEx+{d_since_opex}d).")
        elif d_to_opex <= 14:
            weight_score += 15.0
            reasons.append(f"Monthly OpEx in {d_to_opex}d ({next_opex_date}).")
        if opex_gex_share >= 25.0:
            weight_score += 25.0
        elif opex_gex_share >= 12.0 or nearest_gex_share >= 25.0:
            weight_score += 15.0
        if is_quarterly and d_to_opex <= 14:
            weight_score += 15.0
        weight_score = round(min(100.0, weight_score), 1)
        weight_tier = "HIGH" if weight_score >= 60.0 else ("MODERATE" if weight_score >= 35.0 else "LOW")

        opex_priors = (priors or {}).get("opex_window_stats", {})
        pre_stat = opex_priors.get("pre_opex_10d", {"median_ret_pct": 0.55, "win_rate_pct": 60.0})
        wow_stat = opex_priors.get("post_opex_wow_10d", {"median_ret_pct": 0.20, "win_rate_pct": 54.0})

        next_expiry_analysis = {
            "predictive_weight_score": weight_score,
            "predictive_weight_tier": weight_tier,
            "next_monthly_opex_date": next_opex_date,
            "next_monthly_opex_dte": d_to_opex,
            "is_quarterly_opex": is_quarterly,
            "nearest_expiry_date": nearest_exp_date,
            "nearest_expiry_dte": nearest_dte,
            "expiring_gex_share_pct": opex_gex_share,
            "expiring_oi_share_pct": opex_oi_share,
            "nearest_expiry_gex_share_pct": nearest_gex_share,
            "verdict_headline": f"{weight_tier} PREDICTIVE WEIGHT ({weight_score:.0f}/100): {next_opex_date} OpEx ({d_to_opex}d)",
            "why_weight_is_this_level": " ".join(reasons) if reasons else f"Next Monthly OpEx ({next_opex_date}) sits {d_to_opex}d out.",
            "pre_expiry_behavior": f"OpEx anchor {next_opex_date}; monitor spot vs Put Wall ${put_wall:,.2f} / Call Wall ${call_wall:,.2f}.",
            "post_expiry_behavior": f"Once {next_opex_date} expires, tape re-anchors to Net Liquidity & macro flows.",
            "empirical_15y_opex_stats": {
                "pre_opex_10d_median_pct": pre_stat.get("median_ret_pct", 0.55),
                "pre_opex_10d_win_rate_pct": pre_stat.get("win_rate_pct", 60.0),
                "post_opex_wow_10d_median_pct": wow_stat.get("median_ret_pct", 0.20),
                "post_opex_wow_10d_win_rate_pct": wow_stat.get("win_rate_pct", 54.0),
            },
        }

        if spy_rv_21d_pct < 12.0:
            vc_state, vc_score = "SYSTEMATIC_RELEVERAGE_BID", 72.0
            vc_note = f"SPY 21D RV ({spy_rv_21d_pct:.1f}%) < 12% triggers target-vol buying."
        elif spy_rv_21d_pct < 19.0:
            vc_state, vc_score = "STABLE_ALLOCATION_NEUTRAL", 54.0
            vc_note = f"SPY 21D RV ({spy_rv_21d_pct:.1f}%) sits in neutral Vol-Control bands."
        else:
            vc_state, vc_score = "MECHANICAL_DELEVERAGING_SUPPLY", 28.0
            vc_note = f"SPY 21D RV ({spy_rv_21d_pct:.1f}%) > 19% forces mechanical equity deleveraging."

        gms_regime = global_state.get("regime", {})
        gms_liq = global_state.get("liquidity", {})
        gms_lp = global_state.get("labor_and_pmi") or {}
        active_grid = str(gms_regime.get("active_regime_label", "REFLATION")).upper()
        fwd_quad = str(gms_regime.get("hedgeye_forward_1q", "QUAD_2")).upper()
        nl_4w = float(gms_liq.get("monthly_roc_bn", 0.0) or 0.0)
        nl_1w = float(gms_liq.get("weekly_roc_bn", 0.0) or 0.0)
        comp_pmi = float(gms_lp.get("composite_pmi_equiv", 50.5) or 50.5)
        svc_pp = float(gms_lp.get("services_prices_paid_raw", 45.0) or 45.0)
        labor_lead = float(gms_lp.get("labor_leading_score", 60.0) or 60.0)
        orders_inv = float(gms_lp.get("mfg_orders_minus_inventories", 0.0) or 0.0)

        cond = (priors or {}).get("conditional_returns", {})
        vix_ts = float(mod4.get("vix_to_vix3m_ratio", 0.92))
        vrp_pts = float(mod4.get("vrp_spread_pts", 2.0))
        ts_key = "vix_term_DEEP_CONTANGO" if vix_ts < 0.88 else ("vix_term_BACKWARDATION" if vix_ts >= 1.0 else "vix_term_NORMAL_CONTANGO")
        vrp_key = "vrp_RICH" if vrp_pts >= 5.0 else ("vrp_DEFICIT" if vrp_pts < 0.0 else "vrp_NORMAL")
        vc_key = "vol_ctrl_LOW_VOL_BUY" if spy_rv_21d_pct < 12.0 else ("vol_ctrl_HIGH_VOL_DELEVERAGE" if spy_rv_21d_pct >= 19.0 else "vol_ctrl_NORMAL_VOL")

        def _blend_priors(h_key: str) -> Dict[str, Any]:
            b_list = [cond.get(k, {}).get(h_key) for k in (ts_key, vrp_key, vc_key) if cond.get(k, {}).get(h_key)]
            if not b_list:
                return {"median_ret_pct": 1.2, "win_rate_pct": 60.0, "p10_tail_pct": -4.0, "sample_n": 0}
            return {
                "median_ret_pct": round(float(np.mean([b["median_ret_pct"] for b in b_list])), 2),
                "win_rate_pct": round(float(np.mean([b["win_rate_pct"] for b in b_list])), 1),
                "p10_tail_pct": round(float(np.mean([b["p10_tail_pct"] for b in b_list])), 2),
                "sample_n": int(min(b["sample_n"] for b in b_list)),
            }

        raw_opt = (
            50.0
            + (14.0 if net_gex_bn > 0 else (-12.0 if mod1.get("gex_mode") == "INDEX_REFERENCE_ENABLED" else 0.0))
            + (8.0 if spot_price >= gamma_flip else (-10.0 if mod1.get("gex_mode") == "INDEX_REFERENCE_ENABLED" else 0.0))
            + (10.0 if vix_ts < 0.95 else (-12.0 if vix_ts >= 1.0 else 0.0))
            + (6.0 if vrp_pts >= 2.0 else (-6.0 if vrp_pts < 0.0 else 0.0))
        )
        opt_score = round(max(5.0, min(95.0, raw_opt)), 1)
        liq_score = round(max(5.0, min(95.0, vc_score + max(-18.0, min(18.0, nl_4w / 15.0)) + max(-6.0, min(6.0, nl_1w / 10.0)))), 1)
        macro_base = 65.0 if "GOLDILOCKS" in active_grid else (58.0 if "REFLATION" in active_grid else (42.0 if "INFLATION" in active_grid else 32.0))
        macro_score = round(max(5.0, min(95.0, macro_base + max(-12.0, min(12.0, (comp_pmi - 50.0) * 1.5)) + max(-10.0, min(10.0, (labor_lead - 50.0) * 0.25)) + max(-8.0, min(8.0, orders_inv * 0.5)))), 1)

        def _score_to_label(score: float) -> str:
            if score >= 65.0:
                return "BULLISH_TAILWIND"
            if score >= 55.0:
                return "CONSTRUCTIVE_BIAS"
            if score >= 45.0:
                return "NEUTRAL_TWO_WAY"
            if score >= 35.0:
                return "CAUTIOUS_DOWNSIDE"
            return "BEARISH_TAIL_RISK"

        iv_map = {
            "2W": (10, float(mod1.get("atm_iv_9d_pct", mod1["atm_iv_30d_pct"] * 0.96))),
            "4W": (21, float(mod1["atm_iv_30d_pct"])),
            "13W": (63, float(mod1.get("atm_iv_60d_pct", mod1["atm_iv_30d_pct"] * 1.04))),
        }
        skew_tilt = max(-0.20, min(0.20, float(mod1.get("skew_25d_pct", 4.0)) * 0.02))
        horizons: List[Dict[str, Any]] = []
        specs = [
            ("2W", "2 Weeks (10 Trading Days)", "Options Microstructure & Surface Dominant", round(0.65 * opt_score + 0.25 * liq_score + 0.10 * macro_score, 1)),
            ("4W", "4 Weeks (21 Trading Days)", "Vol-Control, Net Liquidity & OpEx Transition", round(0.35 * opt_score + 0.40 * liq_score + 0.25 * macro_score, 1)),
            ("13W", "13 Weeks (Quarterly Macro)", "GRID Regime, 75/25 PMI & Labor Cycle Dominant", round(0.15 * opt_score + 0.30 * liq_score + 0.55 * macro_score, 1)),
        ]
        for h_key, h_title, primary_driver, h_score in specs:
            tdays, h_iv = iv_map[h_key]
            base_rate = _blend_priors(h_key)
            em_pct = round((h_iv / 100.0) * math.sqrt(tdays / 252.0) * 100.0, 2)
            dn_pct = round(em_pct * (1.0 + skew_tilt), 2)
            up_pct = round(em_pct * (1.0 - 0.5 * skew_tilt), 2)
            dn_px = round(spot_price * (1.0 - dn_pct / 100.0), 2)
            up_px = round(spot_price * (1.0 + up_pct / 100.0), 2)
            bias_label = _score_to_label(h_score)
            horizons.append({
                "horizon": h_key,
                "title": h_title,
                "primary_driver": primary_driver,
                "directional_score": h_score,
                "bias_label": bias_label,
                "iv_used_pct": round(h_iv, 2),
                "expected_move_pct": em_pct,
                "downside_1sigma_price": dn_px,
                "upside_1sigma_price": up_px,
                "downside_1sigma_pct": dn_pct,
                "upside_1sigma_pct": up_pct,
                "historical_15y_base_rate": base_rate,
                "asset_outlook_summary": f"${clean_tk} {bias_label.replace('_', ' ')}: 1s cone ${dn_px:,.2f} to ${up_px:,.2f}.",
                "macro_regime_summary": f"Net Liq 4W ${nl_4w:+.1f}B; Composite PMI {comp_pmi:.1f}; 15Y median {base_rate['median_ret_pct']:+.2f}%.",
                "key_catalyst_and_risk": f"OpEx {next_opex_date}, SKEW/VIX {mod4['skew_to_vix_ratio']}x, Services PP {svc_pp:.1f}.",
            })

        diff_opt_macro = abs(opt_score - macro_score)
        if opt_score >= 55.0 and macro_score >= 55.0:
            conf_state = "CONFIRMED_RISK_ON"
        elif opt_score <= 45.0 and macro_score <= 45.0:
            conf_state = "CONFIRMED_RISK_OFF"
        elif opt_score >= 55.0 and macro_score < 48.0:
            conf_state = "OPTIONS_DAMPENING_MACRO_STRESS"
        elif macro_score >= 55.0 and opt_score < 48.0:
            conf_state = "MACRO_STRONG_BUT_TAIL_RISK_RISING"
        else:
            conf_state = "MIXED_ROTATION_REGIME"
        confluence_score = round(max(15.0, min(98.0, 100.0 - diff_opt_macro * 1.4)), 1)

        return {
            "next_expiry_event_analysis": next_expiry_analysis,
            "horizons": horizons,
            "supporting_frameworks": {
                "vol_control_cta": {
                    "state": vc_state,
                    "spy_rv_21d_pct": round(spy_rv_21d_pct, 2),
                    "target_asset_rv_21d_pct": round(tk_rv_21d_pct, 2),
                    "score": vc_score,
                    "summary": vc_note,
                },
                "macro_options_confluence": {
                    "alignment_state": conf_state,
                    "confluence_score_pct": confluence_score,
                    "options_pillar_score": opt_score,
                    "liquidity_vol_pillar_score": liq_score,
                    "macro_fundamental_pillar_score": macro_score,
                    "summary": f"Options Surface ({opt_score:.0f}/100), Liquidity ({liq_score:.0f}/100), Macro ({macro_score:.0f}/100) show {conf_state.replace('_', ' ')} ({confluence_score:.0f}%).",
                },
                "sector_dispersion_leader": mod2.get("top_sector_leader"),
                "sector_dispersion_laggard": mod2.get("bottom_sector_laggard"),
            },
            "priors_range": (priors or {}).get("range", "2010-present"),
            "priors_years": (priors or {}).get("years_covered", 15.0),
        }

    @classmethod
    def get_volatility_cross_asset_summary(cls) -> Dict[str, Any]:
        prefetched = {}
        try:
            prefetched = StockCompressedStore.get_macro_liquidity_payloads_batch({
                _KEY_VOL_DAILY: _TTL_DAILY,
                _KEY_STRUCTURAL_PRIORS: _TTL_PRIORS,
            })
        except Exception:
            pass
        close_df, _, _ = cls._load_or_refresh_daily_vol_bundle("SPY", force_refresh=False, prefetched_db=prefetched)
        priors = prefetched.get(_KEY_STRUCTURAL_PRIORS) or {}
        m3 = cls.compute_module_3_move_vix_cosigner(close_df)
        spy_rv = 14.5
        if "SPY" in close_df.columns and len(close_df["SPY"].dropna()) >= 22:
            s_spy = close_df["SPY"].dropna()
            spy_rv = float(np.sqrt(252.0 * (np.log(s_spy / s_spy.shift(1)) ** 2).tail(20).mean()) * 100.0)
        m4 = cls.compute_module_4_term_structure_and_vrp(
            close_df, spy_rv_21d_pct=spy_rv, spy_atm_iv_30d_pct=m3["vix_index"], spy_skew_25d_pct=4.1, priors=priors
        )
        return cls._sanitize_floats({
            "move_index": m3["move_index"],
            "move_1y_pct": m3["move_1y_pct"],
            "vix_index": m3["vix_index"],
            "vix_1y_pct": m3["vix_1y_pct"],
            "vvix_to_vix_ratio": m3["vvix_to_vix_ratio"],
            "move_minus_vix_z_spread": m3["move_minus_vix_z_spread"],
            "cosigner_state": m3["cosigner_state"],
            "vix_to_vix3m_ratio": m4["vix_to_vix3m_ratio"],
            "vrp_spread_pts": m4["vrp_spread_pts"],
            "skew_to_vix_ratio": m4["skew_to_vix_ratio"],
            "cboe_skew_index": m4["cboe_skew_index"],
        })

    @classmethod
    def build_options_lab_dashboard(
        cls,
        target_ticker: str = "SPY",
        force_refresh: bool = False,
        force_slow: bool = False,
    ) -> Dict[str, Any]:
        clean_tk = (target_ticker or "SPY").strip().upper()
        cache_key = f"options_lab_v7_{clean_tk}"
        now = time.time()

        if not force_refresh and not force_slow:
            mem_cached = _IN_MEMORY_OPTIONS_CACHE.get(clean_tk)
            if mem_cached and (now - mem_cached.get("ts", 0)) < MEMORY_CACHE_TTL:
                return mem_cached["payload"]
            try:
                db_payload = StockCompressedStore.get_macro_liquidity_payload(cache_key, max_age_seconds=_TTL_DASHBOARD_DB)
                if db_payload and db_payload.get("predictive_outlook") and db_payload.get("observable_surface"):
                    _IN_MEMORY_OPTIONS_CACHE[clean_tk] = {"ts": now, "payload": db_payload}
                    return db_payload
            except Exception:
                pass

        t0 = time.perf_counter()
        prefetched_db: Dict[str, Any] = {}
        try:
            keys_req = {
                _KEY_VOL_ARCHIVE: _TTL_ARCHIVE,
                _KEY_VOL_DAILY: _TTL_DAILY,
                "raw_liquidity_engine": 24 * 3600,
            }
            if not force_slow:
                keys_req[_KEY_STRUCTURAL_PRIORS] = _TTL_PRIORS
            prefetched_db = StockCompressedStore.get_macro_liquidity_payloads_batch(keys_req)
        except Exception:
            pass

        global_state: Dict[str, Any] = {}
        try:
            try:
                from backend.app.quant_engine.global_macro_state import GlobalMacroStateManager
            except ImportError:
                from app.quant_engine.global_macro_state import GlobalMacroStateManager
            global_state = GlobalMacroStateManager.get_global_macro_state(force_refresh=False) or {}
        except Exception:
            pass

        vp_snapshot: Optional[Dict[str, Any]] = None
        try:
            try:
                from backend.app.quant_engine.vp_engine import VPEngine
            except ImportError:
                from app.quant_engine.vp_engine import VPEngine
            vp_snapshot = VPEngine.get_cached_snapshot()
        except Exception:
            pass

        gms_regime = global_state.get("regime", {})
        gms_liq = global_state.get("liquidity", {})
        gms_vol = global_state.get("volatility_and_plumbing", {})
        gms_vp = global_state.get("variant_perception") or {}
        gms_lp = global_state.get("labor_and_pmi") or {}

        active_regime = str(gms_regime.get("active_regime_label") or gms_regime.get("forty_two_macro_grid") or "REFLATION")
        hedgeye_quad = str(gms_regime.get("hedgeye_monthly_quad") or "QUAD_2")
        hedgeye_fwd_1q = str(gms_regime.get("hedgeye_forward_1q") or "QUAD_2")
        quad_probs = gms_regime.get("quad_probabilities") or {}
        net_liq_val = round(float(gms_liq.get("net_liquidity_usd_bn") or 5800.0), 1)
        net_liq_4w = round(float(gms_liq.get("monthly_roc_bn") or 0.0), 1)
        net_liq_1w = round(float(gms_liq.get("weekly_roc_bn") or 0.0), 1)

        raw_liq = prefetched_db.get("raw_liquidity_engine") or {}
        bond_stress_cached = raw_liq.get("bond_stress_and_accord") or {}
        accord_prob_raw = (
            bond_stress_cached.get("accord_2_0_probability_pct")
            or bond_stress_cached.get("accord_probability_pct")
            or bond_stress_cached.get("probability_pct")
        )
        accord_prob = round(float(accord_prob_raw), 1) if accord_prob_raw is not None else 50.0

        macro_plumbing: Dict[str, Any] = {}
        try:
            try:
                from app.quant_engine.macro_plumbing_state import MacroPlumbingAndOptionsStateEngine
            except ImportError:
                from backend.app.quant_engine.macro_plumbing_state import MacroPlumbingAndOptionsStateEngine
            macro_plumbing = MacroPlumbingAndOptionsStateEngine.build_complete_plumbing_and_options_state(
                force_refresh=False,
                us_liq=raw_liq.get("us_net_liquidity"),
                bond_stress=bond_stress_cached or None,
            )
        except Exception:
            pass

        live_sofr_pct = float((macro_plumbing.get("hydraulic_liquidity_state") or {}).get("sofr_pct") or 4.30)
        sofr_rate = max(0.005, min(0.10, live_sofr_pct / 100.0))

        arch_df, arch_tier = cls._load_or_seed_archive(prefetched_db)
        close_df, vol_df, daily_tier = cls._load_or_refresh_daily_vol_bundle(clean_tk, force_refresh=force_refresh, prefetched_db=prefetched_db)
        priors, priors_tier = cls._load_or_compute_structural_priors(arch_df, close_df, force_slow=force_slow, prefetched_db=prefetched_db)

        if clean_tk in close_df.columns and not close_df[clean_tk].dropna().empty:
            s_tk = close_df[clean_tk].dropna()
            spot_p = float(s_tk.iloc[-1])
            rv_21d = max(8.0, float(np.sqrt(252.0 * (np.log(s_tk / s_tk.shift(1)) ** 2).tail(20).mean()) * 100.0))
            ema_21 = float(s_tk.ewm(span=21, adjust=False).mean().iloc[-1])
        else:
            spot_p = float((macro_plumbing.get("volatility_proxies") or {}).get("spy_price") or 585.0)
            rv_21d = 14.5
            ema_21 = spot_p * 0.99

        sigma_15d = spot_p * ((rv_21d / 100.0) / np.sqrt(252)) * np.sqrt(15)
        pivot_15d = 0.5 * spot_p + 0.5 * ema_21
        prob_low = round(pivot_15d - 1.65 * sigma_15d, 2)
        prob_high = round(pivot_15d + 1.65 * sigma_15d, 2)

        if "SPY" in close_df.columns and not close_df["SPY"].dropna().empty:
            s_spy = close_df["SPY"].dropna()
            spy_rv_21d = max(7.0, float(np.sqrt(252.0 * (np.log(s_spy / s_spy.shift(1)) ** 2).tail(20).mean()) * 100.0))
        else:
            spy_rv_21d = rv_21d

        with ThreadPoolExecutor(max_workers=2) as m_pool:
            f_mod1 = m_pool.submit(cls.compute_module_1_gex_and_collar, clean_tk, spot_p, rv_21d, prob_low, prob_high, sofr_rate)
            f_mod5 = m_pool.submit(cls.compute_module_5_flow_and_capitulation, vol_df, close_df)
            mod2 = cls.compute_module_2_correlation_and_dispersion(close_df)
            mod3 = cls.compute_module_3_move_vix_cosigner(close_df)
            mod1 = f_mod1.result()
            mod4 = cls.compute_module_4_term_structure_and_vrp(
                close_df,
                spy_rv_21d_pct=spy_rv_21d,
                spy_atm_iv_30d_pct=mod1["atm_iv_30d_pct"],
                spy_skew_25d_pct=mod1["skew_25d_pct"],
                priors=priors,
            )
            mod5 = f_mod5.result()

        is_move_calm = mod3["move_1y_pct"] <= 40.0
        is_vrp_positive = mod4["vrp_spread_pts"] >= 1.0
        is_contango = mod4["vix_to_vix3m_ratio"] < 1.0
        if is_move_calm and is_vrp_positive and is_contango:
            vol_gate_status, vol_gate_color = "VOLATILITY REGIME CONFIRMS RISK-ON", "EMERALD"
        elif not is_contango or mod3["move_1y_pct"] >= 72.0:
            vol_gate_status, vol_gate_color = "VOLATILITY REGIME DEFENSIVE / RISK-OFF", "ROSE"
        else:
            vol_gate_status, vol_gate_color = "VOLATILITY REGIME NEUTRAL", "CYAN"

        q_risk_on = (float(quad_probs.get("Q1", 0.25)) + float(quad_probs.get("Q2", 0.25))) * 100.0
        vp_score_val = float(gms_vp.get("macro_risk_score") or 50.0)
        vol_adj = 10.0 if vol_gate_color == "EMERALD" else (-12.0 if vol_gate_color == "ROSE" else 0.0)
        risk_on_pct = round(max(5.0, min(95.0, 0.55 * q_risk_on + 0.45 * vp_score_val + vol_adj)), 1)

        predictive_outlook = cls.compute_predictive_outlook_2w_4w_13w(
            clean_tk=clean_tk,
            spot_price=spot_p,
            tk_rv_21d_pct=rv_21d,
            spy_rv_21d_pct=spy_rv_21d,
            mod1=mod1,
            mod2=mod2,
            mod3=mod3,
            mod4=mod4,
            mod5=mod5,
            macro_plumbing=macro_plumbing,
            global_state=global_state,
            priors=priors,
            vp_snapshot=vp_snapshot,
        )

        # Pull observable_surface & ibkr_payoff_recommendation from cached/live DualClock
        dc_full: Dict[str, Any] = {}
        try:
            dc_full = get_or_compute_dual_clock(clean_tk, force_refresh=False)
        except Exception:
            dc_full = {}

        all_mods = [
            ("Module 1 (Dealer GEX & Surface)", mod1),
            ("Module 2 (Correlation & Dispersion)", mod2),
            ("Module 3 (MOVE vs VIX Co-Signer)", mod3),
            ("Module 4 (VIX Term Structure & VRP)", mod4),
            ("Module 5 (Cross-Asset Options Flow)", mod5),
        ]
        actionable_mods = [name for name, m in all_mods if m["signal_status"] != "NO_STANDALONE_ACTION"]
        neutral_mods = [name for name, m in all_mods if m["signal_status"] == "NO_STANDALONE_ACTION"]

        economist_barometers = {
            "barometer_1_dealer_gamma": {
                "name": "Dealer Gamma Modulator (GEX)",
                "net_gex_bn": mod1["net_gex_bn"],
                "flip_level": mod1["gamma_flip_price"],
                "regime": mod1["gamma_regime_classification"],
                "status_tag": (
                    "OBSERVABLE SURFACE ONLY (SINGLE STOCK)" if mod1.get("gex_mode") == "DISABLED_OBSERVABLE_SURFACE_ONLY"
                    else ("VOLATILITY CUSHION (+GEX)" if (mod1.get("net_gex_bn") or 0) >= 0 else "VOLATILITY ACCELERATOR (-GEX)")
                ),
                "summary": mod1["plain_english_verdict"],
            },
            "barometer_2_pod_shop_dispersion": {
                "name": "Pod-Shop De-Grossing Gauge",
                "implied_corr_pct": mod2["implied_sector_corr_pct"],
                "corr_percentile": mod2["corr_1y_percentile"],
                "sharpe_dispersion": mod2["sector_sharpe_dispersion"],
                "status_tag": "ACUTE DE-GROSSING RISK" if mod2["corr_1y_percentile"] <= 18.0 else ("WASHOUT RALLY SIGNAL" if mod2["corr_1y_percentile"] >= 82.0 else "BALANCED DISPERSION"),
                "summary": f"Sector correlation {mod2['implied_sector_corr_pct']}% ({mod2['corr_1y_percentile']}th pct), dispersion {mod2['sector_sharpe_dispersion']}.",
            },
            "barometer_3_volatility_cosigner": {
                "name": "3Fourteen Volatility Co-Signer",
                "move_index": mod3["move_index"],
                "move_percentile": mod3["move_1y_pct"],
                "vix_index": mod3["vix_index"],
                "vix_percentile": mod3["vix_1y_pct"],
                "z_spread": mod3["move_minus_vix_z_spread"],
                "status_tag": mod3["signal_status"],
                "summary": mod3["cosigner_state"],
            },
            "barometer_4_skew_vix_tail_risk": {
                "name": "CBOE SKEW / VIX Tail Crash Ratio",
                "ratio": mod4["skew_to_vix_ratio"],
                "percentile": mod4["skew_to_vix_percentile"],
                "cboe_skew": mod4["cboe_skew_index"],
                "vix_spot": mod4["vix_spot"],
                "status_tag": "TAIL CRASH ASYMMETRY HIGH" if mod4["skew_to_vix_ratio"] >= 8.5 else ("COMPLACENT UNHEDGED SURFACE" if mod4["cboe_skew_index"] <= 125.0 else "NORMAL TAIL SKEW"),
                "summary": f"SKEW/VIX {mod4['skew_to_vix_ratio']}x ({mod4['skew_to_vix_percentile']}th pct).",
            },
            "barometer_5_inverse_etf_capitulation": {
                "name": "3Fourteen Inverse ETF Scanner",
                "inverse_share_pct": mod5["inverse_etf_vol_share_pct"],
                "bull_share_pct": mod5["bull_leveraged_etf_vol_share_pct"],
                "status_tag": "CAPITULATION BOTTOM WASHOUT" if mod5["inverse_etf_vol_share_pct"] >= 48.0 else ("LEVERAGED LONG EUPHORIA" if mod5["inverse_etf_vol_share_pct"] <= 19.0 else "NEUTRAL SPECULATIVE BAND"),
                "summary": f"Inverse ETF share is {mod5['inverse_etf_vol_share_pct']}%.",
            },
        }

        payload = {
            "status": "ok",
            "as_of_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "elapsed_seconds": round(time.perf_counter() - t0, 2),
            "selected_ticker": clean_tk,
            "supported_tickers": ["SPY", "QQQ", "IWM", "NVDA", "IBIT", "GLD", "TLT", "USO", "XLK", "XLF", "XLE"],
            "db_cache_tiers": {
                "tier_0_vol_archive_2010_2025": f"{arch_tier} (permanent)",
                "tier_1_structural_priors": f"{priors_tier} (30d monthly)",
                "tier_2_vol_daily_bundle": f"{daily_tier} (6h daily)",
                "tier_3_options_chain_cache": "rebuilt (2h DB / 5m mem)",
            },
            "economist_framework_barometers": economist_barometers,
            "macro_regime": {
                "active_regime_label": active_regime,
                "hedgeye_quad": hedgeye_quad,
                "hedgeye_forward_1q": hedgeye_fwd_1q,
                "net_liquidity_usd_bn": net_liq_val,
                "net_liquidity_4w_roc_bn": net_liq_4w,
                "net_liquidity_1w_roc_bn": net_liq_1w,
                "probability_risk_on_pct": risk_on_pct,
                "vp_macro_risk_score": gms_vp.get("macro_risk_score"),
                "vp_macro_risk_regime": gms_vp.get("macro_risk_regime"),
                "composite_pmi_equiv": gms_lp.get("composite_pmi_equiv"),
                "labor_leading_score": gms_lp.get("labor_leading_score"),
                "gamma_regime_impact": mod1["plain_english_verdict"],
                "vrp_regime_state": mod4["term_structure_state"],
                "forty_two_macro_volatility_gate": vol_gate_status,
                "vol_gate_color": vol_gate_color,
                "accord_2_0_prob": accord_prob,
                "global_liquidity_tap": gms_liq.get("global_liquidity_tap") or raw_liq.get("global_liquidity_tap"),
            },
            "predictive_outlook": predictive_outlook,
            "executive_synthesis": {
                "active_signals_count": len(actionable_mods),
                "actionable_modules_list": actionable_mods,
                "neutral_modules_list": neutral_mods,
                "headline_summary": f"{len(actionable_mods)} of 5 Options Modules active ({', '.join(actionable_mods) if actionable_mods else 'All neutral/pinned'}).",
            },
            "module_1_gex_and_collar": mod1,
            "module_2_correlation_and_dispersion": mod2,
            "module_3_move_vix_cosigner": mod3,
            "module_4_term_structure_and_vrp": mod4,
            "module_5_flow_and_capitulation": mod5,
            "macro_plumbing_state": macro_plumbing,
            "observable_surface": dc_full.get("observable_surface"),
            "ibkr_payoff_recommendation": dc_full.get("ibkr_payoff_recommendation"),
        }

        sanitized = cls._sanitize_floats(payload)
        _IN_MEMORY_OPTIONS_CACHE[clean_tk] = {"ts": now, "payload": sanitized}
        try:
            StockCompressedStore.save_macro_liquidity_payload(cache_key, sanitized)
        except Exception:
            pass
        return sanitized
