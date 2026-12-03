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
import json
import logging
import math
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import yfinance as yf
from scipy.interpolate import UnivariateSpline
from scipy.stats import norm
from sqlalchemy import func

try:
    from app.config import fetch_fred_series_live
    from app.db import SessionLocal
    from app.db.stock_compressed_store import StockCompressedStore
    from app.models.db_models import (
        OptionsDualClockCache,
        OptionsSkewHistory,
        OptionsVolHistory,
        RegimeSnapshot,
        VPRadarSnapshot,
    )
except ImportError:
    from backend.app.config import fetch_fred_series_live
    from backend.app.db import SessionLocal
    from backend.app.db.stock_compressed_store import StockCompressedStore
    from backend.app.models.db_models import (
        OptionsDualClockCache,
        OptionsSkewHistory,
        OptionsVolHistory,
        RegimeSnapshot,
        VPRadarSnapshot,
    )

logger = logging.getLogger("macropulse.options_dual_clock")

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
        plumb = StockCompressedStore.get_macro_liquidity_payload("central_macro_plumbing_state", max_age_seconds=7 * 86400)
        if isinstance(plumb, dict):
            sofr = (plumb.get("hydraulic_liquidity_state") or {}).get("sofr_pct")
            if sofr is not None and float(sofr) > 0:
                return max(0.005, min(0.10, float(sofr) / 100.0))
    except Exception:
        pass
    return 0.045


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
    tk_obj = yf.Ticker(sym)
    hist_px = tk_obj.history(period="3mo")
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
        "wall_schema_version": 6,
        "spot_5d_return_pct": spot_5d_return_pct,
        "near_term_0dte_heat_pct": near_term_0dte_heat_pct,
        "next_weekly_exp": next_weekly_str,
        "days_to_weekly": weekly_dte,
        "next_monthly_opex": next_opex_str,
        "days_to_opex": opex_dte,
        "is_quarterly_opex": exp_map["is_quarterly_opex"],
        "net_gex_m": round(total_gex_m, 2),
        "total_vgex_m": round(total_vgex_m, 2),
        "total_vex_m": round(total_vex_m, 2),
        "total_cex_m": round(total_cex_m, 2),
        "gex_strength": classify_greek_strength("gex", total_gex_m, adv_20d_m, opex_dte),
        "vanna_strength": classify_greek_strength("vanna", total_vex_m, adv_20d_m, opex_dte),
        "charm_strength": classify_greek_strength("charm", total_cex_m, adv_20d_m, opex_dte),
        "volume_context": volume_context,
        "gex_regime": "POSITIVE_GAMMA_CUSHION" if (spot >= gamma_flip and total_gex_m >= 0) else "NEGATIVE_GAMMA_ACCELERATOR",
        "gamma_flip": round(gamma_flip, 2),
        "call_wall": round(call_wall, 2),
        "put_wall": round(put_wall, 2),
        "opex_net_gex_m": round(opex_net_gex, 2),
        "opex_gamma_share_pct": opex_gamma_share_pct,
        "opex_pin_flag": pin_flag,
        "strike_ladder": strike_ladder,
        "vgex_divergence": vgex_divergence,
        "strike_profile": strike_profile,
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

    # Persist EOD true 25-delta IV skew row + compute dynamic percentile rank
    skew_pct_30 = 50.0
    skew_pct_90 = 50.0
    skew_history_dicts: List[Dict[str, Any]] = []
    try:
        with SessionLocal() as db:
            row_id = f"{sym}:{today_dt.isoformat()}"
            srec = db.query(OptionsSkewHistory).filter_by(id=row_id).first()
            if srec is None:
                srec = OptionsSkewHistory(id=row_id, ticker=sym, trade_date=today_dt)
                db.add(srec)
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
            vals_30 = [x.skew_25d_30d for x in hist_skews if x.skew_25d_30d is not None]
            vals_90 = [x.skew_25d_90d for x in hist_skews if x.skew_25d_90d is not None]
            if len(vals_30) >= 30:
                skew_pct_30 = round(sum(1 for v in vals_30 if v <= skew_30d) / len(vals_30) * 100.0, 1)
            else:
                skew_pct_30 = round(float(norm.cdf((skew_30d - 3.5) / 2.2)) * 100.0, 1)
            if len(vals_90) >= 30:
                skew_pct_90 = round(sum(1 for v in vals_90 if v <= skew_90d) / len(vals_90) * 100.0, 1)
            else:
                skew_pct_90 = round(float(norm.cdf((skew_90d - 3.2) / 2.0)) * 100.0, 1)
    except Exception as e:
        logger.debug(f"[DualClock] Skew history notice: {e}")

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
    s_skew = round(max(-80.0, min(60.0, (50.0 - skew_pct_90) * 1.4)), 1)

    # 4. Live Macro Regime Cross-Check from DB (20%)
    grid_regime = "NEUTRAL"
    us_quad = "QUAD_2"
    vp_score = 50.0
    vp_regime = "NEUTRAL"
    try:
        with SessionLocal() as db:
            reg = db.query(RegimeSnapshot).order_by(RegimeSnapshot.date.desc()).first()
            if reg:
                grid_regime = str(reg.grid_regime or "NEUTRAL").upper()
                us_quad = str(reg.us_monthly_quad or "QUAD_2").upper()
            vp_row = (
                db.query(VPRadarSnapshot.macro_risk_score, VPRadarSnapshot.macro_risk_regime)
                .filter_by(id="LATEST")
                .first()
            )
            if vp_row:
                vp_score = float(vp_row[0] or 50.0)
                vp_regime = str(vp_row[1] or "NEUTRAL").upper()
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

    # Holistic Intelligence Synthesizer (Evaluates Clock 1 + Clock 2 + DB History in one pass)
    vol_hist_dicts: List[Dict[str, Any]] = []
    try:
        with SessionLocal() as db:
            vh_rows = (
                db.query(OptionsVolHistory)
                .filter(OptionsVolHistory.vix.isnot(None))
                .order_by(OptionsVolHistory.trade_date.desc())
                .limit(252)
                .all()
            )
            vol_hist_dicts = [
                {
                    "vix9d": r.vix9d,
                    "vix": r.vix,
                    "vix3m": r.vix3m,
                    "vix6m": r.vix6m,
                    "vrp_z_252d": r.vrp_z_252d,
                }
                for r in reversed(vh_rows)
            ]
    except Exception:
        vol_hist_dicts = []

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
        "clock1_opex": clock1,
        "clock2_macro_vol": clock2,
        "intelligence": intelligence,
    })

    # Persist to OptionsDualClockCache & in-memory cache (embed _intelligence inside clock1_json for v4 schema)
    try:
        c1_to_store = dict(result["clock1_opex"])
        c1_to_store["_intelligence"] = result["intelligence"]
        with SessionLocal() as db:
            rec = db.query(OptionsDualClockCache).filter_by(ticker=sym).first()
            if rec is None:
                rec = OptionsDualClockCache(ticker=sym)
                db.add(rec)
            rec.as_of_utc = now_utc
            rec.next_monthly_opex = next_opex_dt
            rec.spot_price = float(result["spot_price"])
            rec.clock1_json = json.dumps(c1_to_store)
            rec.clock2_json = json.dumps(result["clock2_macro_vol"])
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
                "strike_ladder" in mem_c1
                and "vgex_divergence" in mem_c1
                and mem_c1.get("wall_schema_version") == 6
                and "intelligence" in (mem[1] or {})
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
                        "strike_ladder" in c1_loaded
                        and "vgex_divergence" in c1_loaded
                        and c1_loaded.get("wall_schema_version") == 6
                        and "_intelligence" in c1_loaded
                    ):
                        intel_loaded = c1_loaded.pop("_intelligence", None)
                        payload = {
                            "ticker": sym,
                            "spot_price": rec.spot_price,
                            "as_of_utc": _ensure_utc(rec.as_of_utc).isoformat(),
                            "next_monthly_opex": rec.next_monthly_opex.isoformat() if rec.next_monthly_opex else None,
                            "source_status": "CACHED",
                            "clock1_opex": c1_loaded,
                            "clock2_macro_vol": json.loads(rec.clock2_json),
                            "intelligence": intel_loaded,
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
                return {
                    "ticker": sym,
                    "spot_price": rec.spot_price,
                    "as_of_utc": _ensure_utc(rec.as_of_utc).isoformat(),
                    "next_monthly_opex": rec.next_monthly_opex.isoformat() if rec.next_monthly_opex else None,
                    "source_status": "CACHED_STALE",
                    "clock1_opex": c1_stale,
                    "clock2_macro_vol": json.loads(rec.clock2_json),
                    "intelligence": intel_stale,
                }
        raise RuntimeError(f"LIVE_CHAIN_UNAVAILABLE: No live option chain or cached snapshot for {sym}: {live_err}")
