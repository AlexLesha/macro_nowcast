"""
backend/app/quant_engine/cross_asset_alpha_engine.py
====================================================
Cross-Asset Leading Alpha, Macro Transmission & Hedging Efficiency Engine

Synthesizes 5 institutional leading & hedging frameworks (avoiding lagging indicators)
with a 4-Tier Neon PostgreSQL persistence hierarchy via `StockCompressedStore`:
- Tier 0 (Permanent / 10Y TTL, `cross_asset_corr_archive_2010_2025_v1`):
    2010-2025 daily closes for SPY, TLT, GLD, UUP, HYG, IEF, EEM (fetched once, immutable).
- Tier 1 (Monthly / 30D TTL, `cross_asset_monthly_priors_v1`):
    15Y empirical percentiles & conditional 63D forward returns by Stock-Bond correlation regime.
- Tier 2 (Daily / 6H TTL, `cross_asset_leading_daily_v1`):
    7 non-benchmark leading tickers (HYG, LQD, AUDJPY=X, USDJPY=X, CPER, RSP, EEM), merged
    with BenchmarkETFCacheManager (26 ETFs already cached in Postgres).
- Tier 3 (Master / 2H DB TTL + 5m RAM, `cross_asset_alpha_master_v1`):
    Full unified 5-scorecard payload wired to GlobalMacroStateManager & OptionsVolHistory/DualClock.
"""

import asyncio
import json
import logging
import math
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import yfinance as yf

try:
    from app.db import SessionLocal
    from app.db.stock_compressed_store import StockCompressedStore
    from app.models.db_models import MacroSeries, OptionsDualClockCache, OptionsVolHistory
    from app.quant_engine.benchmark_etf_cache import BenchmarkETFCacheManager
except ImportError:
    from backend.app.db import SessionLocal
    from backend.app.db.stock_compressed_store import StockCompressedStore
    from backend.app.models.db_models import MacroSeries, OptionsDualClockCache, OptionsVolHistory
    from backend.app.quant_engine.benchmark_etf_cache import BenchmarkETFCacheManager

logger = logging.getLogger("macropulse.cross_asset_alpha")

TIER0_ARCHIVE_KEY = "cross_asset_corr_archive_2010_2025_v1"
TIER1_PRIORS_KEY = "cross_asset_monthly_priors_v1"
TIER2_DAILY_KEY = "cross_asset_leading_daily_v1"
TIER3_MASTER_KEY = "cross_asset_alpha_master_v1"

TIER0_TTL_SEC = 315_360_000  # 10 years (immutable 2010-2025 archive)
TIER1_TTL_SEC = 2_592_000    # 30 days (monthly priors)
TIER2_TTL_SEC = 21_600       # 6 hours (cross-asset daily strip)
TIER3_TTL_SEC = 7_200        # 2 hours (synthesized master)
MEM_TTL_SEC = 300.0          # 5 minutes hot RAM cache

ARCHIVE_TICKERS = ["SPY", "TLT", "GLD", "UUP", "HYG", "IEF", "EEM"]
LEADING_ONLY_TICKERS = [
    "HYG", "LQD", "AUDJPY=X", "USDJPY=X", "EURUSD=X", "AUDUSD=X", "USDCNH=X",
    "CPER", "RSP", "EEM", "DBA", "UNG", "SLV", "PPLT",
    "EWZ", "EWA", "EWJ", "FXI", "COPX", "FXE", "FXY", "IBIT",
    "^MOVE", "^VIX",
]
FAIR_VALUE_UNIVERSE = [
    "SPY", "QQQ", "IWM", "RSP", "TLT", "IEF", "HYG", "LQD",
    "GLD", "SLV", "PPLT", "CPER", "COPX", "USO", "UNG", "DBA",
    "UUP", "FXE", "FXY", "EEM", "EWZ", "EWA", "EWJ", "FXI",
    "IBIT", "XLE", "XLF", "XLK", "XLI", "XLU",
]
SPILLOVER_PROXIES = ["^MOVE", "UUP", "HYG", "CPER", "USO", "SPY"]
STAGE0_FRED_SERIES = ["WEI", "ICSA", "T5YIFR", "STLFSI4", "DGS2", "DGS5", "DGS10", "DGS30", "DFII10", "BAMLH0A0HYM2"]

_MEM_CACHE: Dict[str, Any] = {"payload": None, "ts": 0.0}
_ASYNC_LOCK: Optional[asyncio.Lock] = None
_THREAD_LOCK = threading.Lock()


def _get_async_lock() -> asyncio.Lock:
    global _ASYNC_LOCK
    if _ASYNC_LOCK is None:
        _ASYNC_LOCK = asyncio.Lock()
    return _ASYNC_LOCK


def is_cross_asset_alpha_refresh_running() -> bool:
    return bool(_ASYNC_LOCK is not None and _ASYNC_LOCK.locked())


def _safe_float(val: Any, default: Optional[float] = 0.0, digits: int = 2) -> Optional[float]:
    if val is None:
        return default
    try:
        fv = float(val)
        if math.isnan(fv) or math.isinf(fv):
            return default
        return round(fv, digits)
    except Exception:
        return default


def _sanitize_obj(obj: Any) -> Any:
    if isinstance(obj, (bool, np.bool_)):
        return bool(obj)
    if isinstance(obj, float):
        return 0.0 if (math.isnan(obj) or math.isinf(obj)) else obj
    if isinstance(obj, (np.floating,)):
        v = float(obj)
        return 0.0 if (math.isnan(v) or math.isinf(v)) else v
    if isinstance(obj, (int, np.integer)):
        return int(obj)
    if isinstance(obj, dict):
        return {k: _sanitize_obj(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_obj(x) for x in obj]
    return obj


def _load_stage0_fred_from_db(allow_hydrate_missing: bool = False) -> Dict[str, pd.Series]:
    """
    Loads Stage 0 & Rates FRED history from `macro_series` DB.
    When `allow_hydrate_missing=True`, ONLY ingests missing WEI/STLFSI4/DGS30 series
    obeying `historical_policy.py` (never overwrites non-revisable DGS30 past dates).
    """
    grouped: Dict[str, List[Tuple[pd.Timestamp, float]]] = {}

    def _query_db() -> Dict[str, List[Tuple[pd.Timestamp, float]]]:
        m: Dict[str, List[Tuple[pd.Timestamp, float]]] = {}
        try:
            with SessionLocal() as db:
                rows = (
                    db.query(MacroSeries.series_id, MacroSeries.date, MacroSeries.value)
                    .filter(MacroSeries.series_id.in_(STAGE0_FRED_SERIES))
                    .order_by(MacroSeries.series_id.asc(), MacroSeries.date.asc())
                    .all()
                )
            for sid, dt, val in rows:
                if val is not None and dt is not None:
                    m.setdefault(str(sid).upper(), []).append((pd.to_datetime(dt), float(val)))
        except Exception as e:
            logger.debug(f"[CrossAssetAlpha] FRED DB read notice: {e}")
        return m

    grouped = _query_db()
    if allow_hydrate_missing:
        missing_new = [sid for sid in ("WEI", "STLFSI4", "DGS30") if not grouped.get(sid)]
        if missing_new:
            try:
                try:
                    from app.ingestion.fred_client import FredClient
                except ImportError:
                    from backend.app.ingestion.fred_client import FredClient
                fc = FredClient()
                with SessionLocal() as db:
                    for sid in missing_new:
                        try:
                            fc.ingest_series(sid, db, limit_records=260, full_historical_resync=False)
                        except Exception as ie:
                            logger.debug(f"[CrossAssetAlpha] FRED hydrate notice ({sid}): {ie}")
                grouped = _query_db()
            except Exception as e:
                logger.debug(f"[CrossAssetAlpha] FRED hydrate batch notice: {e}")

    out: Dict[str, pd.Series] = {}
    for sid in STAGE0_FRED_SERIES:
        pts = grouped.get(sid, [])
        if pts:
            idx = pd.DatetimeIndex([p[0] for p in pts])
            s = pd.Series([p[1] for p in pts], index=idx).sort_index()
            out[sid] = s[~s.index.duplicated(keep="last")]
    return out


def _extract_close_frame(raw: pd.DataFrame, tickers: List[str]) -> pd.DataFrame:
    if raw is None or raw.empty:
        return pd.DataFrame()
    if isinstance(raw.columns, pd.MultiIndex):
        closes = raw["Close"].copy() if "Close" in raw.columns.get_level_values(0) else pd.DataFrame()
    elif "Close" in raw.columns:
        tk0 = tickers[0] if len(tickers) == 1 else "SPY"
        closes = pd.DataFrame({tk0: raw["Close"]})
    else:
        closes = raw.copy()
    if closes.empty:
        return closes
    closes.index = pd.to_datetime(closes.index).tz_localize(None)
    closes = closes.sort_index()
    # Deduplicate same-date rows if any
    closes = closes[~closes.index.duplicated(keep="last")]
    return closes


def _serialize_df(df: pd.DataFrame, digits: int = 3) -> Dict[str, Any]:
    dates = [
        idx.strftime("%Y-%m-%d") if hasattr(idx, "strftime") else str(idx)[:10]
        for idx in df.index
    ]
    series: Dict[str, List[Optional[float]]] = {}
    for col in df.columns:
        vals: List[Optional[float]] = []
        for x in df[col].tolist():
            vals.append(_safe_float(x, default=None, digits=digits))
        series[str(col)] = vals
    return {"saved_at": datetime.now(timezone.utc).isoformat(), "dates": dates, "series": series}


def _deserialize_df(payload: Optional[Dict[str, Any]]) -> pd.DataFrame:
    if not isinstance(payload, dict) or not payload.get("dates") or not payload.get("series"):
        return pd.DataFrame()
    df = pd.DataFrame(payload["series"], index=pd.to_datetime(payload["dates"]))
    df.sort_index(inplace=True)
    return df


def _zscore(series: pd.Series, window: int = 252) -> float:
    s = series.dropna()
    if len(s) < 30:
        return 0.0
    tail = s.tail(window)
    mu = float(tail.mean())
    sd = float(tail.std())
    if sd <= 1e-8 or math.isnan(sd):
        return 0.0
    return round(float(np.clip((float(tail.iloc[-1]) - mu) / sd, -4.5, 4.5)), 2)


def _roc_pct(series: pd.Series, lookback: int) -> float:
    s = series.dropna()
    if len(s) <= lookback:
        return 0.0
    curr = float(s.iloc[-1])
    prev = float(s.iloc[-(lookback + 1)])
    if prev <= 1e-8:
        return 0.0
    return round(((curr / prev) - 1.0) * 100.0, 2)


def _empirical_percentile(history: pd.Series, current_val: float) -> float:
    h = history.dropna().values
    if len(h) < 20:
        return 50.0
    pct = float(np.mean(h <= current_val) * 100.0)
    return round(pct, 1)


def _load_options_db_context() -> Dict[str, Any]:
    """Reads latest OptionsVolHistory & OptionsDualClockCache strictly from Postgres (<10ms)."""
    ctx: Dict[str, Any] = {
        "has_vol_history": False,
        "vix": 18.0,
        "vix3m": 20.0,
        "term_slope": 0.90,
        "rv_21d": 15.0,
        "vrp_spread": 3.0,
        "vrp_z_252d": 0.0,
        "cboe_skew": 135.0,
        "dual_clock": {},
        "vrp_suite_signals": [],
    }
    try:
        with SessionLocal() as db:
            vol_rec = (
                db.query(OptionsVolHistory)
                .filter(OptionsVolHistory.vrp_z_252d.isnot(None))
                .order_by(OptionsVolHistory.trade_date.desc())
                .first()
            )
            if vol_rec is None:
                vol_rec = db.query(OptionsVolHistory).order_by(OptionsVolHistory.trade_date.desc()).first()
            if vol_rec:
                ctx["has_vol_history"] = True
                ctx["trade_date"] = vol_rec.trade_date.isoformat() if vol_rec.trade_date else None
                ctx["vix"] = _safe_float(vol_rec.vix, 18.0)
                ctx["vix3m"] = _safe_float(vol_rec.vix3m, 20.0)
                ctx["term_slope"] = _safe_float(vol_rec.term_slope_30_93, round(ctx["vix"] / max(1.0, ctx["vix3m"]), 3), 3)
                ctx["rv_21d"] = _safe_float(vol_rec.spy_rv_21d, 15.0)
                ctx["vrp_spread"] = _safe_float(vol_rec.vrp_spread, 3.0)
                ctx["vrp_z_252d"] = _safe_float(vol_rec.vrp_z_252d, 0.0)
                ctx["cboe_skew"] = _safe_float(vol_rec.cboe_skew, 135.0)

            for tk in ("SPY", "QQQ", "IWM"):
                drec = db.query(OptionsDualClockCache).filter_by(ticker=tk).first()
                if drec:
                    try:
                        c1 = json.loads(drec.clock1_json) if drec.clock1_json else {}
                        c2 = json.loads(drec.clock2_json) if drec.clock2_json else {}
                        ctx["dual_clock"][tk] = {
                            "spot": drec.spot_price,
                            "as_of_utc": drec.as_of_utc.isoformat() if drec.as_of_utc else None,
                            "gex_regime": c1.get("gex_regime"),
                            "gamma_flip": c1.get("gamma_flip"),
                            "net_gex_m": c1.get("net_gex_m"),
                            "opex_pin_flag": c1.get("opex_pin_flag"),
                            "days_to_opex": c1.get("days_to_opex"),
                            "regime_4w": (c2.get("window_4w") or {}).get("regime_4w"),
                            "skew_pct_30d": (c2.get("window_4w") or {}).get("skew_percentile_30d"),
                            "composite_bias_13w": (c2.get("window_13w_16w") or {}).get("composite_bias_score"),
                        }
                    except Exception:
                        pass
    except Exception as e:
        logger.debug(f"[CrossAssetAlpha] Options DB load notice: {e}")

    try:
        suite = StockCompressedStore.get_macro_liquidity_payload(
            "vrp_and_gamma_harvesting_suite", max_age_seconds=86400 * 3
        )
        if isinstance(suite, dict):
            ctx["vrp_suite_signals"] = (suite.get("vrp_harvesting_trades") or suite.get("trade_radar") or suite.get("vrp_harvest_candidates") or [])[:5]
    except Exception:
        pass
    return ctx


class CrossAssetAlphaEngine:
    """Unified 4-Tier Postgres Engine for Cross-Asset Leading Alpha, Transmission & Hedging."""

    @classmethod
    def get_cached_payload(cls) -> Optional[Dict[str, Any]]:
        now = time.time()
        if _MEM_CACHE["payload"] and (now - _MEM_CACHE["ts"]) < MEM_TTL_SEC:
            out = dict(_MEM_CACHE["payload"])
            out["_cache_tier"] = "memory"
            return out
        try:
            db_payload = StockCompressedStore.get_macro_liquidity_payload(
                TIER3_MASTER_KEY, max_age_seconds=TIER3_TTL_SEC
            )
            if (
                isinstance(db_payload, dict)
                and db_payload.get("scorecard_1_stock_bond_hedge_matrix")
                and db_payload.get("who_is_lying_pca")
                and db_payload.get("fair_value_gap_matrix") is not None
            ):
                _MEM_CACHE["payload"] = db_payload
                _MEM_CACHE["ts"] = now
                out = dict(db_payload)
                out["_cache_tier"] = "database"
                return out
        except Exception as e:
            logger.debug(f"[CrossAssetAlpha] Master DB read notice: {e}")
        return None

    @classmethod
    def get_summary_for_global_state(cls) -> Dict[str, Any]:
        """Reads compact summary from DB (<5ms, zero network calls) for GlobalMacroStateManager."""
        try:
            payload = cls.get_cached_payload()
            if not payload:
                payload = StockCompressedStore.get_macro_liquidity_payload(
                    TIER3_MASTER_KEY, max_age_seconds=86400 * 3
                )
            if isinstance(payload, dict) and payload.get("summary_strip"):
                return dict(payload["summary_strip"])
        except Exception:
            pass
        return {}

    @classmethod
    def _ensure_tier0_and_tier1(
        cls,
        cached_batch: Dict[str, Any],
        force_archive: bool = False,
    ) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        archive_payload = None if force_archive else cached_batch.get(TIER0_ARCHIVE_KEY)
        archive_df = _deserialize_df(archive_payload)

        if archive_df.empty or len(archive_df) < 1500:
            logger.info("[CrossAssetAlpha] Building Tier 0 2010-2025 permanent cross-asset archive...")
            try:
                raw = yf.download(
                    ARCHIVE_TICKERS,
                    start="2010-01-01",
                    end="2025-12-31",
                    interval="1d",
                    progress=False,
                    auto_adjust=True,
                )
                archive_df = _extract_close_frame(raw, ARCHIVE_TICKERS)
                if "SPY" in archive_df.columns:
                    archive_df = archive_df.dropna(subset=["SPY"]).ffill(limit=2)
                if not archive_df.empty and len(archive_df) > 250:
                    StockCompressedStore.save_macro_liquidity_payload(
                        TIER0_ARCHIVE_KEY, _serialize_df(archive_df, digits=2)
                    )
            except Exception as e:
                logger.warning(f"[CrossAssetAlpha] Tier 0 archive download warning: {e}")

        priors_payload = None if force_archive else cached_batch.get(TIER1_PRIORS_KEY)
        if not isinstance(priors_payload, dict) or not priors_payload.get("corr_spy_tlt_quantiles"):
            priors_payload = cls._compute_monthly_priors(archive_df)
            if priors_payload:
                try:
                    StockCompressedStore.save_macro_liquidity_payload(TIER1_PRIORS_KEY, priors_payload)
                except Exception as e:
                    logger.debug(f"[CrossAssetAlpha] Tier 1 save notice: {e}")

        return archive_df, priors_payload

    @staticmethod
    def _compute_monthly_priors(archive_df: pd.DataFrame) -> Dict[str, Any]:
        """Computes 15Y correlation percentiles & conditional 63D forward returns from Tier 0 archive."""
        defaults = {
            "sample_days": 0,
            "corr_spy_tlt_quantiles": {"p10": -0.58, "p25": -0.42, "p50": -0.24, "p75": 0.12, "p90": 0.34},
            "corr_spy_gld_quantiles": {"p25": -0.08, "p50": 0.09, "p75": 0.28},
            "corr_spy_uup_quantiles": {"p25": -0.45, "p50": -0.22, "p75": -0.02},
            "conditional_forward_63d": {
                "positive_corr_gt_020": {"regime": "Inflation / Fiscal Stress (Corr > +0.20)", "obs_days": 0, "spy_fwd_63d_pct": 1.8, "tlt_fwd_63d_pct": -1.4, "gld_fwd_63d_pct": 3.4},
                "negative_corr_lt_neg020": {"regime": "Deflationary Hedge Working (Corr < -0.20)", "obs_days": 0, "spy_fwd_63d_pct": 3.2, "tlt_fwd_63d_pct": 2.1, "gld_fwd_63d_pct": 1.9},
            },
            "computed_at_utc": datetime.now(timezone.utc).isoformat(),
        }
        if archive_df.empty or not all(c in archive_df.columns for c in ("SPY", "TLT", "GLD", "UUP")):
            return defaults

        rets = np.log(archive_df[["SPY", "TLT", "GLD", "UUP"]] / archive_df[["SPY", "TLT", "GLD", "UUP"]].shift(1)).dropna()
        if len(rets) < 252:
            return defaults

        corr_st = rets["SPY"].rolling(63).corr(rets["TLT"]).dropna()
        corr_sg = rets["SPY"].rolling(63).corr(rets["GLD"]).dropna()
        corr_su = rets["SPY"].rolling(63).corr(rets["UUP"]).dropna()

        fwd_63 = ((archive_df[["SPY", "TLT", "GLD"]].shift(-63) / archive_df[["SPY", "TLT", "GLD"]]) - 1.0) * 100.0
        aligned = pd.concat([corr_st.rename("corr_st"), fwd_63], axis=1).dropna()

        pos_mask = aligned["corr_st"] > 0.20
        neg_mask = aligned["corr_st"] < -0.20

        def _cond_stats(mask: pd.Series, label: str, fallback: Dict[str, Any]) -> Dict[str, Any]:
            sub = aligned[mask]
            if len(sub) < 20:
                return fallback
            return {
                "regime": label,
                "obs_days": int(len(sub)),
                "spy_fwd_63d_pct": _safe_float(sub["SPY"].median(), 2.0),
                "tlt_fwd_63d_pct": _safe_float(sub["TLT"].median(), 0.0),
                "gld_fwd_63d_pct": _safe_float(sub["GLD"].median(), 2.0),
            }

        return {
            "sample_days": int(len(corr_st)),
            "corr_spy_tlt_quantiles": {
                "p10": _safe_float(corr_st.quantile(0.10), -0.58),
                "p25": _safe_float(corr_st.quantile(0.25), -0.42),
                "p50": _safe_float(corr_st.quantile(0.50), -0.24),
                "p75": _safe_float(corr_st.quantile(0.75), 0.12),
                "p90": _safe_float(corr_st.quantile(0.90), 0.34),
            },
            "corr_spy_gld_quantiles": {
                "p25": _safe_float(corr_sg.quantile(0.25), -0.08),
                "p50": _safe_float(corr_sg.quantile(0.50), 0.09),
                "p75": _safe_float(corr_sg.quantile(0.75), 0.28),
            },
            "corr_spy_uup_quantiles": {
                "p25": _safe_float(corr_su.quantile(0.25), -0.45),
                "p50": _safe_float(corr_su.quantile(0.50), -0.22),
                "p75": _safe_float(corr_su.quantile(0.75), -0.02),
            },
            "conditional_forward_63d": {
                "positive_corr_gt_020": _cond_stats(
                    pos_mask, "Inflation / Fiscal Stress (Corr > +0.20)", defaults["conditional_forward_63d"]["positive_corr_gt_020"]
                ),
                "negative_corr_lt_neg020": _cond_stats(
                    neg_mask, "Deflationary Hedge Working (Corr < -0.20)", defaults["conditional_forward_63d"]["negative_corr_lt_neg020"]
                ),
            },
            "computed_at_utc": datetime.now(timezone.utc).isoformat(),
        }

    @classmethod
    def _ensure_tier2_daily(
        cls,
        cached_batch: Dict[str, Any],
        force_refresh: bool = False,
        force_network: Optional[bool] = None,
    ) -> pd.DataFrame:
        bench_df = BenchmarkETFCacheManager.get_benchmark_closes()
        lead_payload = cached_batch.get(TIER2_DAILY_KEY)
        if not isinstance(lead_payload, dict) or not lead_payload.get("series"):
            # Recover stale DB snapshot (up to 30d) so settled historical closes remain immutable
            try:
                lead_payload = StockCompressedStore.get_macro_liquidity_payload(
                    TIER2_DAILY_KEY, max_age_seconds=30 * 86400
                )
            except Exception:
                lead_payload = None
        lead_df = _deserialize_df(lead_payload)
        existing_cols = [
            t for t in LEADING_ONLY_TICKERS
            if (not lead_df.empty and t in lead_df.columns and len(lead_df[t].dropna()) >= 60)
        ]
        missing_cols = [t for t in LEADING_ONLY_TICKERS if t not in existing_cols]
        has_valid_hist = (not lead_df.empty) and len(lead_df) >= 120

        if force_network is not False:
            need_full_missing = bool(missing_cols) and (force_network is True or force_network is None)
            need_trailing = bool(force_refresh or (TIER2_DAILY_KEY not in cached_batch) or (not has_valid_hist))
            if need_full_missing or need_trailing:
                try:
                    changed = False
                    if missing_cols:
                        logger.info(f"[CrossAssetAlpha] Downloading 2y history for {len(missing_cols)} new Tier 2 tickers...")
                        raw_m = yf.download(
                            missing_cols,
                            period="2y",
                            interval="1d",
                            progress=False,
                            auto_adjust=True,
                        )
                        new_m = _extract_close_frame(raw_m, missing_cols)
                        if not new_m.empty:
                            lead_df = new_m if lead_df.empty else lead_df.combine_first(new_m).sort_index().tail(520)
                            changed = True
                    if existing_cols and (force_refresh or TIER2_DAILY_KEY not in cached_batch):
                        logger.info(f"[CrossAssetAlpha] Appending 5d closes for {len(existing_cols)} Tier 2 tickers...")
                        raw_t = yf.download(
                            existing_cols,
                            period="5d",
                            interval="1d",
                            progress=False,
                            auto_adjust=True,
                        )
                        new_t = _extract_close_frame(raw_t, existing_cols)
                        if not new_t.empty:
                            lead_df = new_t if lead_df.empty else lead_df.combine_first(new_t).sort_index().tail(520)
                            changed = True
                    if changed and not lead_df.empty:
                        StockCompressedStore.save_macro_liquidity_payload(
                            TIER2_DAILY_KEY, _serialize_df(lead_df, digits=3)
                        )
                except Exception as e:
                    logger.warning(f"[CrossAssetAlpha] Tier 2 download warning: {e}")

        if bench_df is not None and not bench_df.empty:
            bench_df = bench_df.copy()
            bench_df.index = pd.to_datetime(bench_df.index).tz_localize(None)
            bench_df = bench_df[~bench_df.index.duplicated(keep="last")]
            if not lead_df.empty:
                merged = bench_df.join(lead_df, how="outer", rsuffix="_dup")
                dup_cols = [c for c in merged.columns if c.endswith("_dup")]
                if dup_cols:
                    merged.drop(columns=dup_cols, inplace=True)
            else:
                merged = bench_df
        else:
            merged = lead_df

        if not merged.empty and "SPY" in merged.columns:
            # Anchor strictly to valid SPY US Equity trading sessions so 24/5 FX rows do not distort rolling correlations
            merged = merged.dropna(subset=["SPY"]).ffill(limit=2)
        return merged

    @classmethod
    def build_payload(
        cls,
        force_refresh: bool = False,
        force_network: Optional[bool] = None,
        precomputed_gms: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Builds full Cross-Asset Gap Radar, PCA Strip, Spillover & 5-Scorecard payload."""
        t0 = time.perf_counter()
        if not force_refresh:
            cached = cls.get_cached_payload()
            if cached:
                return cached

        with _THREAD_LOCK:
            if not force_refresh:
                cached = cls.get_cached_payload()
                if cached:
                    return cached

            # 1. Batch-load Tier 0, Tier 1, Tier 2 & CFTC COT cache from Postgres
            cached_batch: Dict[str, Any] = {}
            try:
                cached_batch = StockCompressedStore.get_macro_liquidity_payloads_batch({
                    TIER0_ARCHIVE_KEY: TIER0_TTL_SEC,
                    TIER1_PRIORS_KEY: TIER1_TTL_SEC,
                    TIER2_DAILY_KEY: TIER2_TTL_SEC,
                })
            except Exception as e:
                logger.debug(f"[CrossAssetAlpha] Batch DB read notice: {e}")

            archive_df, priors = cls._ensure_tier0_and_tier1(cached_batch, force_archive=False)
            daily_df = cls._ensure_tier2_daily(
                cached_batch, force_refresh=force_refresh, force_network=force_network
            )
            fred_map = _load_stage0_fred_from_db(allow_hydrate_missing=(force_network is not False))

            # CFTC 156-week Disagg + TFF cache (shared with /trade-ideas-2)
            cot_items: List[Dict[str, Any]] = []
            try:
                try:
                    from app.ingestion.cftc_sentiment_client import CftcSentimentClient
                except ImportError:
                    from backend.app.ingestion.cftc_sentiment_client import CftcSentimentClient
                cot_items = CftcSentimentClient().fetch_disaggregated_and_tff_summary(
                    force_refresh=False, force_network=(force_network is not False)
                )
            except Exception as e:
                logger.debug(f"[CrossAssetAlpha] CFTC load notice: {e}")

            # 2. Load Unified Global Macro State & Options DB tables (no chain scraping)
            gms = precomputed_gms
            if gms is None:
                try:
                    try:
                        from app.quant_engine.global_macro_state import GlobalMacroStateManager
                    except ImportError:
                        from backend.app.quant_engine.global_macro_state import GlobalMacroStateManager
                    gms = GlobalMacroStateManager.get_global_macro_state(force_refresh=False)
                except Exception:
                    gms = {}
            gms = gms or {}
            opt_ctx = _load_options_db_context()

            # 3. Compute Options A + C + B + 5 Institutional Scorecards
            who_is_lying_pca = cls._build_who_is_lying_pca(daily_df, fred_map)
            spillover_leadership = cls._compute_spillover_leadership(daily_df)
            fair_value_gap_matrix, gap_summary = cls._build_fair_value_gap_matrix(
                daily_df, cot_items, opt_ctx, gms
            )

            sc1 = cls._build_scorecard_1_stock_bond_matrix(daily_df, archive_df, priors, gms)
            sc2 = cls._build_scorecard_2_leading_canaries(daily_df, gms)
            sc3 = cls._build_scorecard_3_synthetic_fci(daily_df, sc2, gms)
            sc4 = cls._build_scorecard_4_options_hedging_efficiency(sc1, sc3, opt_ctx, gms)
            sc5 = cls._build_scorecard_5_transmission_cascade(
                sc1, sc2, sc3, sc4, opt_ctx, gms,
                daily_df=daily_df,
                fred_map=fred_map,
                spillover_leadership=spillover_leadership,
            )

            reg = gms.get("regime") or {}
            liq = gms.get("liquidity") or {}
            elapsed = round(time.perf_counter() - t0, 2)

            actionable_gaps = [
                r for r in fair_value_gap_matrix
                if r.get("regime_status") in ("ACTIONABLE_GAP_LONG", "ACTIONABLE_GAP_SHORT")
            ]
            top_dislocations = [
                {
                    "ticker": r["ticker"],
                    "gap_z_score": r["gap_z_score"],
                    "gap_pct": r["gap_pct"],
                    "r_squared": r["r_squared"],
                    "regime_status": r["regime_status"],
                    "fair_value_price": r["fair_value_price"],
                }
                for r in actionable_gaps[:3]
            ]

            summary_strip = {
                "as_of_utc": datetime.now(timezone.utc).isoformat(),
                "active_regime_label": reg.get("active_regime_label", "REFLATION"),
                "hedgeye_monthly_quad": reg.get("hedgeye_monthly_quad", "QUAD_2"),
                "net_liquidity_4w_roc_bn": _safe_float(liq.get("monthly_roc_bn"), 0.0, 1),
                "corr_spy_tlt_63d": sc1.get("corr_spy_tlt_63d"),
                "stock_bond_hedge_regime": sc1.get("hedge_regime"),
                "canary_composite_score": sc2.get("canary_composite_score"),
                "tape_divergence_alert": sc2.get("tape_divergence_alert"),
                "synthetic_fci_score": sc3.get("fci_score_0_100"),
                "synthetic_fci_regime": sc3.get("fci_regime"),
                "top_hedge_vehicle": sc4.get("top_recommended_hedge"),
                "cascade_score_0_100": sc5.get("cascade_composite_score"),
                "headline_verdict": sc5["advisor_block"]["actionable_verdict"],
                # Cross-Asset Gap Radar exports for GlobalMacroStateManager & /trade-ideas-2
                "lying_asset_class": who_is_lying_pca.get("lying_asset_class"),
                "systemic_connectedness_pct": spillover_leadership.get("systemic_connectedness_pct"),
                "net_shock_transmitter": spillover_leadership.get("net_shock_transmitter"),
                "top_dislocations_count": len(actionable_gaps),
                "top_dislocations": top_dislocations,
            }

            payload = _sanitize_obj({
                "status": "ok",
                "as_of_utc": datetime.now(timezone.utc).isoformat(),
                "elapsed_seconds": elapsed,
                "_cache_tier": "live_computed",
                "db_tiers": {
                    "tier0_archive_rows": int(len(archive_df)),
                    "tier0_ttl_note": "10Y Immutable (2010-2025)",
                    "tier1_priors_ttl_note": "30D Monthly Structural Priors",
                    "tier2_daily_rows": int(len(daily_df)),
                    "tier2_ttl_note": "6H 24-Ticker Strip + 12H Benchmark ETFs",
                    "tier3_master_ttl_note": "2H Master DB + 5m RAM",
                },
                "global_macro_context": {
                    "active_regime_label": reg.get("active_regime_label", "REFLATION"),
                    "hedgeye_monthly_quad": reg.get("hedgeye_monthly_quad", "QUAD_2"),
                    "hedgeye_forward_1q": reg.get("hedgeye_forward_1q", "QUAD_4"),
                    "net_liquidity_usd_bn": _safe_float(liq.get("net_liquidity_usd_bn"), 6000.0, 1),
                    "net_liquidity_4w_roc_bn": _safe_float(liq.get("monthly_roc_bn"), 0.0, 1),
                    "move_index": _safe_float((gms.get("volatility_and_plumbing") or {}).get("move_index"), 95.0, 1),
                    "real_10y_yield_pct": _safe_float((gms.get("volatility_and_plumbing") or {}).get("real_10y_yield_pct"), 2.0, 2),
                },
                "summary_strip": summary_strip,
                "who_is_lying_pca": who_is_lying_pca,
                "waterfall_6_stage": sc5.get("waterfall_6_stage", {}),
                "spillover_leadership": spillover_leadership,
                "fair_value_gap_matrix": fair_value_gap_matrix,
                "fair_value_gap_summary": gap_summary,
                "scorecard_1_stock_bond_hedge_matrix": sc1,
                "scorecard_2_leading_canaries": sc2,
                "scorecard_3_synthetic_fci": sc3,
                "scorecard_4_options_hedging_efficiency": sc4,
                "scorecard_5_transmission_cascade": sc5,
            })

            _MEM_CACHE["payload"] = payload
            _MEM_CACHE["ts"] = time.time()
            try:
                StockCompressedStore.save_macro_liquidity_payload(TIER3_MASTER_KEY, payload)
            except Exception as e:
                logger.warning(f"[CrossAssetAlpha] Master DB save warning: {e}")

            return payload

    @classmethod
    def _build_scorecard_1_stock_bond_matrix(
        cls,
        daily_df: pd.DataFrame,
        archive_df: pd.DataFrame,
        priors: Dict[str, Any],
        gms: Dict[str, Any],
    ) -> Dict[str, Any]:
        c_st_63, c_st_126, c_sg_63, c_su_63 = 0.15, 0.10, 0.25, -0.35
        c_st_pct = 65.0
        series_points: List[Dict[str, Any]] = []

        if not daily_df.empty and all(c in daily_df.columns for c in ("SPY", "TLT", "GLD", "UUP")):
            sub = daily_df[["SPY", "TLT", "GLD", "UUP"]].dropna()
            rets = np.log(sub / sub.shift(1)).dropna()
            if len(rets) >= 70:
                roll_st_63 = rets["SPY"].rolling(63).corr(rets["TLT"])
                roll_st_126 = rets["SPY"].rolling(126).corr(rets["TLT"])
                roll_sg_63 = rets["SPY"].rolling(63).corr(rets["GLD"])
                roll_su_63 = rets["SPY"].rolling(63).corr(rets["UUP"])

                c_st_63 = _safe_float(roll_st_63.dropna().iloc[-1], 0.15, 3)
                c_st_126 = _safe_float(roll_st_126.dropna().iloc[-1], c_st_63, 3) if not roll_st_126.dropna().empty else c_st_63
                c_sg_63 = _safe_float(roll_sg_63.dropna().iloc[-1], 0.20, 3)
                c_su_63 = _safe_float(roll_su_63.dropna().iloc[-1], -0.30, 3)

                # Compare against 15Y archive percentile
                if not archive_df.empty and all(c in archive_df.columns for c in ("SPY", "TLT")):
                    arch_rets = np.log(archive_df[["SPY", "TLT"]] / archive_df[["SPY", "TLT"]].shift(1)).dropna()
                    arch_roll = arch_rets["SPY"].rolling(63).corr(arch_rets["TLT"]).dropna()
                    c_st_pct = _empirical_percentile(arch_roll, c_st_63)

                # Trailing 252 trading days sampled every 3 days (~84 pts) for smooth charts
                comb = pd.concat([
                    roll_st_63.rename("corr_spy_tlt"),
                    roll_sg_63.rename("corr_spy_gld"),
                    roll_su_63.rename("corr_spy_uup"),
                ], axis=1).dropna().tail(252)
                sampled = comb.iloc[::3]
                if len(comb) > 0 and sampled.index[-1] != comb.index[-1]:
                    sampled = pd.concat([sampled, comb.iloc[[-1]]])
                for dt, row in sampled.iterrows():
                    series_points.append({
                        "date": dt.strftime("%Y-%m-%d"),
                        "corr_spy_tlt": _safe_float(row["corr_spy_tlt"], 0.0, 3),
                        "corr_spy_gld": _safe_float(row["corr_spy_gld"], 0.0, 3),
                        "corr_spy_uup": _safe_float(row["corr_spy_uup"], 0.0, 3),
                    })

        if c_st_63 > 0.20:
            hedge_regime = "FISCAL_INFLATION_CORR_BREAK"
            hedge_label = "60/40 Broken (Bonds Moving WITH Stocks)"
        elif c_st_63 < -0.20:
            hedge_regime = "BONDS_HEDGE_EQUITIES"
            hedge_label = "Classic Negative Correlation (Treasuries Hedge Equities)"
        else:
            hedge_regime = "UNRELIABLE_TRANSITION"
            hedge_label = "Neutral / Unreliable Bond Hedge"

        safe_haven_winner = "Gold ($GLD) / Put Spreads" if c_st_63 > 0.0 else "Long Treasuries ($TLT / $IEF)"
        if abs(c_sg_63) < 0.20 and c_st_63 > 0.20:
            safe_haven_winner = "Gold ($GLD) & Short T-Bills ($USFR) + Index Put Spreads"

        advisor = {
            "plain_english_summary": (
                "Measures whether US Treasuries ($TLT) actually go UP when stocks ($SPY) drop, or if inflation and bond-supply worries cause stocks and bonds to sell off together."
            ),
            "what_changes_mean": (
                "If Corr(SPY, TLT) rises above +0.20 -> Traditional 60/40 fails: bonds amplify drawdowns instead of cushioning them. "
                "If Corr(SPY, TLT) drops below -0.20 -> Treasuries regain classic safe-haven ballast."
            ),
            "actionable_verdict": (
                f"63D Stock-Bond correlation sits at {c_st_63:+.2f} ({c_st_pct:.0f}th percentile vs 2010–2025 history) -> {hedge_label}. "
                + (
                    "Do NOT rely on unhedged long duration ($TLT) to protect equity beta; pivot defensive allocation into Gold ($GLD), $USFR T-bills, and explicit SPY put spreads."
                    if c_st_63 > 0.10
                    else "Treasury duration currently provides active portfolio ballast; barbell equity risk with $IEF/$TLT or balanced collars."
                )
            ),
            "next_trade_advisor": {
                "look_next": "Watch 63D Corr(SPY, TLT) crossing +0.20 or -0.20 alongside 10Y Real TIPS Yield (DFII10).",
                "correlated_confirmation": "Check Gold vs Treasuries ($GLD / $TLT) ratio and ^MOVE bond volatility index.",
                "causation_channel": "Higher inflation volatility or Treasury supply shocks raise term premia, forcing simultaneous equity multiple compression and bond selloffs.",
                "actionable_setup": f"Primary Hedge Ballast: {safe_haven_winner}.",
            },
        }

        return {
            "corr_spy_tlt_63d": c_st_63,
            "corr_spy_tlt_126d": c_st_126,
            "corr_spy_gld_63d": c_sg_63,
            "corr_spy_uup_63d": c_su_63,
            "corr_spy_tlt_15y_percentile": c_st_pct,
            "hedge_regime": hedge_regime,
            "hedge_label": hedge_label,
            "recommended_ballast": safe_haven_winner,
            "priors_quantiles": priors.get("corr_spy_tlt_quantiles", {}),
            "conditional_priors": priors.get("conditional_forward_63d", {}),
            "rolling_series_252d": series_points,
            "advisor_block": advisor,
        }

    @classmethod
    def _build_scorecard_2_leading_canaries(
        cls,
        daily_df: pd.DataFrame,
        gms: Dict[str, Any],
    ) -> Dict[str, Any]:
        specs = [
            ("AUD/JPY Carry Canary", "AUDJPY=X", None, "Global Risk-On & Yen Carry Liquidation Detector"),
            ("USD/JPY Funding Stress", "USDJPY=X", None, "BoJ / Offshore Leverage Unwind Pressure"),
            ("HYG / IEF Credit Lead", "HYG", "IEF", "High-Yield Spreads vs Duration (Leads Equity Tops 2-6W)"),
            ("CPER / GLD Growth Ratio", "CPER", "GLD", "Industrial Reflation vs Monetary Debasement Lead"),
            ("RSP / SPY Market Breadth", "RSP", "SPY", "Equal-Weight Participation vs Mega-Cap Narrowing"),
            ("EEM / SPY Global Dollar Lead", "EEM", "SPY", "Non-US Liquidity Impulse & Dollar Tightening"),
        ]

        canaries: List[Dict[str, Any]] = []
        z_scores: List[float] = []
        weak_21d_count = 0

        for name, num_tk, den_tk, role in specs:
            series = pd.Series(dtype=float)
            if not daily_df.empty and num_tk in daily_df.columns:
                if den_tk is None:
                    series = daily_df[num_tk].dropna()
                elif den_tk in daily_df.columns:
                    sub = daily_df[[num_tk, den_tk]].dropna()
                    if not sub.empty:
                        series = (sub[num_tk] / sub[den_tk].replace(0, np.nan)).dropna()

            r21 = _roc_pct(series, 21) if not series.empty else 0.0
            r63 = _roc_pct(series, 63) if not series.empty else 0.0
            z252 = _zscore(series, 252) if not series.empty else 0.0
            level = _safe_float(series.iloc[-1], 0.0, 3) if not series.empty else 0.0

            if z252 <= -0.75 or r21 <= -2.0:
                status = "WARNING_WEAK"
                weak_21d_count += 1
            elif z252 >= 0.50 and r21 > 0:
                status = "LEADING_BULLISH"
            else:
                status = "NEUTRAL_CHOP"
                if r21 < -0.5:
                    weak_21d_count += 1

            z_scores.append(z252)
            canaries.append({
                "name": name,
                "pair": f"{num_tk}/{den_tk}" if den_tk else num_tk,
                "role": role,
                "level": level,
                "roc_21d_pct": r21,
                "roc_63d_pct": r63,
                "z_score_252d": z252,
                "status": status,
            })

        # Cyclical vs Defensive sector ratio (equal-weighted index base-100 normalized so high-price ETFs don't dominate)
        if not daily_df.empty and all(c in daily_df.columns for c in ("XLI", "XLF", "XLK", "XLU", "XLP", "XLV")):
            norm_df = daily_df[["XLI", "XLF", "XLK", "XLU", "XLP", "XLV"]].dropna()
            if not norm_df.empty:
                norm_df = norm_df / norm_df.iloc[0].replace(0, np.nan)
                cyc = (norm_df["XLI"] + norm_df["XLF"] + norm_df["XLK"]) / 3.0
                defn = (norm_df["XLU"] + norm_df["XLP"] + norm_df["XLV"]) / 3.0
                cd_ratio = (cyc / defn.replace(0, np.nan)).dropna()
            else:
                cd_ratio = pd.Series(dtype=float)
            cd_21 = _roc_pct(cd_ratio, 21)
            cd_63 = _roc_pct(cd_ratio, 63)
            cd_z = _zscore(cd_ratio, 252)
            cd_status = "WARNING_WEAK" if (cd_z <= -0.75 or cd_21 <= -2.0) else ("LEADING_BULLISH" if cd_z >= 0.50 and cd_21 > 0 else "NEUTRAL_CHOP")
            if cd_21 < -0.5:
                weak_21d_count += 1
            z_scores.append(cd_z)
            canaries.append({
                "name": "Cyclical / Defensive Leadership",
                "pair": "(XLI+XLF+XLK)/(XLU+XLP+XLV)",
                "role": "Internal Equity Risk Appetite & Earnings Cycle Lead",
                "level": _safe_float(cd_ratio.iloc[-1], 1.0, 3),
                "roc_21d_pct": cd_21,
                "roc_63d_pct": cd_63,
                "z_score_252d": cd_z,
                "status": cd_status,
            })

        spy_21d = _roc_pct(daily_df["SPY"], 21) if (not daily_df.empty and "SPY" in daily_df.columns) else 0.0
        avg_z = float(np.mean(z_scores)) if z_scores else 0.0
        composite_score = round(float(np.clip(50.0 + avg_z * 20.0, 5.0, 95.0)), 1)

        tape_divergence_alert = (spy_21d > 0.5 and weak_21d_count >= 3)
        divergence_msg = (
            f"BEARISH DIVERGENCE: SPY gained {spy_21d:+.1f}% (21D) while {weak_21d_count} leading canaries weakened — classic narrow-tape distribution warning."
            if tape_divergence_alert
            else (
                f"CONFIRMED THRUST: Only {weak_21d_count} of {len(canaries)} canaries show 21D drag alongside SPY ({spy_21d:+.1f}% 21D)."
            )
        )

        weak_names = [c["name"] for c in canaries if c["status"] == "WARNING_WEAK"]
        strong_names = [c["name"] for c in canaries if c["status"] == "LEADING_BULLISH"]

        advisor = {
            "plain_english_summary": (
                "Tracks the fastest-moving cross-asset 'canaries in the coal mine' — Yen carry trade (AUD/JPY), high-yield credit vs Treasuries (HYG/IEF), industrial Copper/Gold, and Equal-Weight breadth (RSP/SPY) — which normally roll over 2–6 weeks BEFORE the S&P 500."
            ),
            "what_changes_mean": (
                "If canaries rise together (Score > 60) -> Broad liquidity and credit validate an equity rally. "
                "If SPY makes highs while HYG/IEF, AUD/JPY, or RSP/SPY fall -> Internal liquidity is draining under the surface."
            ),
            "actionable_verdict": (
                f"Leading Canary Composite sits at {composite_score:.0f}/100 ({divergence_msg}) "
                + (
                    f"Weakest channels: {', '.join(weak_names[:3])}. Tighten stops on narrow mega-cap longs and add convex put spreads."
                    if weak_names
                    else f"Strongest leadership: {', '.join(strong_names[:3]) if strong_names else 'Balanced cross-asset impulse'}. Favor pro-cyclical upside expressions."
                )
            ),
            "next_trade_advisor": {
                "look_next": "AUD/JPY carry level & HYG/IEF 21D momentum for early de-risking or reflation confirmation.",
                "correlated_confirmation": "Watch IWM (Small Caps) & RSP/SPY breadth confirming any HYG/IEF rebound.",
                "causation_channel": "Yen carry tightening and credit-spread widening drain global wholesale risk budgets before S&P 500 market-cap indices notice.",
                "actionable_setup": (
                    "Avoid chasing narrow index breakouts; pair long $GLD or $SPY put spreads against weak breadth."
                    if tape_divergence_alert or composite_score < 42.0
                    else "Stay overweight cyclical sectors ($XLI / $COPX) or broad equal-weight $RSP while HYG/IEF holds firm."
                ),
            },
        }

        return {
            "canary_composite_score": composite_score,
            "spy_21d_roc_pct": spy_21d,
            "weak_canaries_count": weak_21d_count,
            "tape_divergence_alert": tape_divergence_alert,
            "divergence_summary": divergence_msg,
            "canaries": canaries,
            "advisor_block": advisor,
        }

    @classmethod
    def _build_scorecard_3_synthetic_fci(
        cls,
        daily_df: pd.DataFrame,
        sc2: Dict[str, Any],
        gms: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Synthesizes a Leading Financial Conditions Impulse (0-100) from DB/cached series (leads GDP 2-3Q)."""
        vol = gms.get("volatility_and_plumbing") or {}
        liq = gms.get("liquidity") or {}

        real_10y = float(vol.get("real_10y_yield_pct", 2.0) or 2.0)
        move_idx = float(vol.get("move_index", 95.0) or 95.0)
        net_liq_4w = float(liq.get("monthly_roc_bn", 0.0) or 0.0)

        uup_63 = _roc_pct(daily_df["UUP"], 63) if (not daily_df.empty and "UUP" in daily_df.columns) else 0.0
        spy_63 = _roc_pct(daily_df["SPY"], 63) if (not daily_df.empty and "SPY" in daily_df.columns) else 0.0
        hyg_ief_63 = next((c["roc_63d_pct"] for c in sc2.get("canaries", []) if "HYG" in c["name"]), 0.0)

        # Higher score = EASIER financial conditions (pro-growth tailwind 2-3Q ahead)
        c_real = float(np.clip((1.85 - real_10y) * 18.0, -25.0, 25.0))
        c_move = float(np.clip((98.0 - move_idx) * 0.55, -20.0, 20.0))
        c_liq = float(np.clip(net_liq_4w / 10.0, -20.0, 20.0))
        c_usd = float(np.clip(-uup_63 * 2.5, -18.0, 18.0))
        c_credit = float(np.clip(hyg_ief_63 * 3.0, -18.0, 18.0))
        c_eq = float(np.clip(spy_63 * 1.1, -15.0, 15.0))

        raw_score = 50.0 + 0.22 * c_real + 0.16 * c_move + 0.22 * c_liq + 0.16 * c_usd + 0.14 * c_credit + 0.10 * c_eq
        # Rescale weighted impulse onto clear 0-100 index
        weighted_impulse = (c_real * 0.22 + c_move * 0.16 + c_liq * 0.22 + c_usd * 0.16 + c_credit * 0.14 + c_eq * 0.10)
        fci_score = round(float(np.clip(50.0 + weighted_impulse * 2.2, 5.0, 95.0)), 1)

        if fci_score >= 60.0:
            fci_regime = "EASING_TAILWIND"
            fci_label = "Accommodative Impulse (Forward GDP & EPS Tailwind)"
        elif fci_score <= 40.0:
            fci_regime = "TIGHTENING_DRAG"
            fci_label = "Restrictive Impulse (2-3Q Growth & Margin Headwind)"
        else:
            fci_regime = "NEUTRAL_BALANCED"
            fci_label = "Balanced Conditions (Selective Dispersion)"

        components = [
            {"name": "10Y Real TIPS Yield (DFII10)", "value_label": f"{real_10y:.2f}%", "z_contribution": round(c_real, 1), "impulse_direction": "EASING" if c_real >= 0 else "TIGHTENING"},
            {"name": "US Dollar 63D Impulse ($UUP)", "value_label": f"{uup_63:+.2f}%", "z_contribution": round(c_usd, 1), "impulse_direction": "EASING" if c_usd >= 0 else "TIGHTENING"},
            {"name": "Fed Net Liquidity 4W RoC", "value_label": f"{net_liq_4w:+.1f}B", "z_contribution": round(c_liq, 1), "impulse_direction": "EASING" if c_liq >= 0 else "TIGHTENING"},
            {"name": "Bond Volatility (^MOVE)", "value_label": f"{move_idx:.1f}", "z_contribution": round(c_move, 1), "impulse_direction": "EASING" if c_move >= 0 else "TIGHTENING"},
            {"name": "HYG / IEF Credit 63D RoC", "value_label": f"{hyg_ief_63:+.2f}%", "z_contribution": round(c_credit, 1), "impulse_direction": "EASING" if c_credit >= 0 else "TIGHTENING"},
            {"name": "Equities Wealth Effect ($SPY 63D)", "value_label": f"{spy_63:+.2f}%", "z_contribution": round(c_eq, 1), "impulse_direction": "EASING" if c_eq >= 0 else "TIGHTENING"},
        ]

        advisor = {
            "plain_english_summary": (
                "Combines real borrowing costs, the US Dollar, Treasury bond volatility, credit spreads, and Fed Net Liquidity into one leading pulse. Because money conditions hit the real economy with a lag, FCI leads GDP and S&P 500 earnings by 2–3 quarters."
            ),
            "what_changes_mean": (
                "If Synthetic FCI rises above 60 -> Cheaper capital, weaker dollar, and expanding liquidity create an earnings tailwind over the next 6–9 months. "
                "If FCI falls below 40 -> Tighter real rates and stronger USD choke corporate capex and margins ahead."
            ),
            "actionable_verdict": (
                f"Synthetic Leading FCI is {fci_score:.1f}/100 ({fci_label}). "
                + (
                    "Forward liquidity impulse supports cyclical equities, industrials ($XLI), and small caps ($IWM) on dips."
                    if fci_score >= 58.0
                    else (
                        "Tightening impulse argues for Quality/High-FCF compounders ($QUAL) and avoiding highly levered balance sheets."
                        if fci_score <= 42.0
                        else "Mixed cross-currents keep index returns rangebound; lean into idiosyncratic dispersion and cash-flow quality."
                    )
                )
            ),
            "next_trade_advisor": {
                "look_next": "10Y Real TIPS (DFII10 vs 2.10%) and Dollar ($UUP 63D RoC) as primary FCI swing levers.",
                "correlated_confirmation": "Watch Regional Banks ($KRE) & Small Caps ($IWM) vs Utilities ($XLU) to verify whether easing feeds real-economy credit.",
                "causation_channel": "Real yields + USD govern global offshore dollar funding costs, transmitting into ISM/Services PMI new orders 1–3 quarters later.",
                "actionable_setup": (
                    "Overweight $IWM / $XLI vs $XLP on easing breakouts (>60 FCI)."
                    if fci_score >= 58.0
                    else "Tilt toward Net-Cash Quality ($QUAL) + floating-rate $USFR while FCI < 45."
                ),
            },
        }

        return {
            "fci_score_0_100": fci_score,
            "fci_regime": fci_regime,
            "fci_label": fci_label,
            "lead_horizon_note": "Synthesized strictly from leading market & plumbing inputs; leads US Real GDP & S&P 500 EPS growth by 2–3 quarters.",
            "components": components,
            "advisor_block": advisor,
        }

    @classmethod
    def _build_scorecard_4_options_hedging_efficiency(
        cls,
        sc1: Dict[str, Any],
        sc3: Dict[str, Any],
        opt_ctx: Dict[str, Any],
        gms: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Ranks cross-asset hedges by convexity cost & efficacy from DB-persisted options tables."""
        vix = float(opt_ctx.get("vix", 18.0))
        vix3m = float(opt_ctx.get("vix3m", 20.0))
        term_slope = float(opt_ctx.get("term_slope", 0.90))
        vrp_z = float(opt_ctx.get("vrp_z_252d", 0.0))
        vrp_spread = float(opt_ctx.get("vrp_spread", 3.0))
        spy_dc = (opt_ctx.get("dual_clock") or {}).get("SPY") or {}
        gex_regime = str(spy_dc.get("gex_regime") or (gms.get("options_and_dealer_positioning") or {}).get("dealer_gamma_regime") or "POSITIVE_GAMMA_CUSHION")
        skew_pct = float(spy_dc.get("skew_pct_30d") or 50.0)
        corr_st = float(sc1.get("corr_spy_tlt_63d", 0.0))

        # Score 5 concrete hedge vehicles
        put_spread_eff = round(float(np.clip(72.0 - vrp_z * 10.0 + (12.0 if skew_pct > 60.0 else 0.0) + (8.0 if corr_st > 0.15 else 0.0), 35.0, 95.0)), 1)
        collar_eff = round(float(np.clip(64.0 + vrp_z * 12.0 + (10.0 if "POSITIVE" in gex_regime else -5.0), 30.0, 94.0)), 1)
        gld_eff = round(float(np.clip(66.0 + (18.0 if corr_st > 0.15 else 0.0) + (6.0 if float(sc3.get("fci_score_0_100", 50.0)) < 48.0 else 0.0), 35.0, 95.0)), 1)
        tlt_eff = round(float(np.clip(58.0 - corr_st * 45.0, 20.0, 92.0)), 1)
        vix_call_eff = round(float(np.clip(52.0 - vrp_z * 12.0 + (16.0 if term_slope < 0.88 else -14.0), 20.0, 90.0)), 1)

        def _richness(vrp_val: float, invert: bool = False) -> str:
            if not invert:
                return "CHEAP_BUY" if vrp_val < -0.5 else ("RICH_OVERPRICED" if vrp_val > 1.0 else "FAIR_VALUE")
            return "RICH_FINANCE_VIA_CALLS" if vrp_val > 0.5 else "FAIR_VALUE"

        structures = [
            {
                "structure": "SPY 30-60D Put Spread (Buy 5% OTM / Sell 12% OTM)",
                "asset_class": "Equity Index Convexity",
                "cost_richness": _richness(vrp_z),
                "efficacy_score": put_spread_eff,
                "best_use_case": "Cuts skew cost in half while hedging a -5% to -15% drawdown.",
                "recommended_action": "PRIMARY CRASH HEDGE" if put_spread_eff >= max(collar_eff, tlt_eff) else "CORE TACTICAL HEDGE",
            },
            {
                "structure": "QQQ / SPY Zero-Cost Put-Spread Collar",
                "asset_class": "Self-Funded Equity Hedge",
                "cost_richness": _richness(vrp_z, invert=True),
                "efficacy_score": collar_eff,
                "best_use_case": "Best when VRP Z > +0.5 & Positive GEX pins upside rallies.",
                "recommended_action": "TOP INCOME + HEDGE STRUCTURE" if collar_eff >= put_spread_eff else "SECONDARY HEDGE",
            },
            {
                "structure": "Physical Gold Overlay ($GLD / $GLDM + Calls)",
                "asset_class": "Monetary / Inflation Ballast",
                "cost_richness": "FAIR_VALUE" if corr_st <= 0.2 else "STRUCTURALLY ATTRACTIVE",
                "efficacy_score": gld_eff,
                "best_use_case": "Hedges stagflation & positive Stock-Bond correlation regimes.",
                "recommended_action": "OVERWEIGHT BALLAST" if corr_st > 0.15 else "DIVERSIFIER",
            },
            {
                "structure": "Long Duration Treasuries ($TLT / $IEF)",
                "asset_class": "Rates Duration Ballast",
                "cost_richness": "INEFFICIENT_IF_INFLATION" if corr_st > 0.20 else "CONVEX_TAILWIND",
                "efficacy_score": tlt_eff,
                "best_use_case": "Works best when Corr(SPY, TLT) < -0.20 (growth shock).",
                "recommended_action": "DOWNGRADE / AVOID AS HEDGE" if corr_st > 0.15 else "ACTIVE DURATION HEDGE",
            },
            {
                "structure": "VIX 60-90D Upside Call Spread",
                "asset_class": "Left-Tail Volatility Convexity",
                "cost_richness": "CHEAP_BUY" if (vix < 16.5 and term_slope < 0.90) else ("EXPENSIVE_BACKWARDATION" if term_slope > 1.0 else "FAIR_VALUE"),
                "efficacy_score": vix_call_eff,
                "best_use_case": "Outright left-tail protection only when VIX contango is steep (<0.88).",
                "recommended_action": "ADD CHEAP TAIL INSURANCE" if vix_call_eff >= 70.0 else "WAIT FOR CALMER TERM SLOPE",
            },
        ]
        structures.sort(key=lambda r: r["efficacy_score"], reverse=True)
        top_hedge = structures[0]["structure"]

        advisor = {
            "plain_english_summary": (
                "Uses our Postgres options history (VIX, Realized Vol, VRP Z-Score, Dealer GEX, and Stock-Bond correlation) to rank which portfolio hedges are cheap to buy vs. expensive (so you should sell calls or use spreads to finance protection)."
            ),
            "what_changes_mean": (
                "If VRP Z-Score drops below -0.5 -> Options are cheap relative to actual stock swings (buy outright protection/spreads). "
                "If VRP Z > +1.0 -> Protection is expensive (sell upside calls via collars or harvest VRP)."
            ),
            "actionable_verdict": (
                f"Live VIX={vix:.1f} vs 21D RV={opt_ctx.get('rv_21d', 15.0):.1f}% (VRP Z={vrp_z:+.2f}σ | Term Slope={term_slope:.3f} | Dealer={gex_regime}). "
                f"Most cost-efficient hedge right now: {top_hedge} (Score {structures[0]['efficacy_score']}/100)."
            ),
            "next_trade_advisor": {
                "look_next": f"SPY Gamma Flip ({spy_dc.get('gamma_flip', 'see /options-lab')}) & VIX/VIX3M ratio ({term_slope:.3f} vs 1.00 inversion).",
                "correlated_confirmation": "Check HYG/IEF credit spreads alongside Cboe ^SKEW before scaling tail hedges.",
                "causation_channel": "When spot breaks below dealer Gamma Flip in an elevated VRP regime, dealers must sell futures into weakness, turning put spreads from theta-drag into exponential convexity.",
                "actionable_setup": f"Deploy {top_hedge}; review single-stock VRP harvest candidates inside /options-lab.",
            },
        }

        return {
            "vol_snapshot": {
                "vix": vix,
                "vix3m": vix3m,
                "term_slope_30_93": term_slope,
                "rv_21d": opt_ctx.get("rv_21d", 15.0),
                "vrp_spread": vrp_spread,
                "vrp_z_252d": vrp_z,
                "gex_regime": gex_regime,
                "gamma_flip": spy_dc.get("gamma_flip"),
                "days_to_opex": spy_dc.get("days_to_opex"),
                "regime_4w": spy_dc.get("regime_4w"),
            },
            "top_recommended_hedge": top_hedge,
            "hedge_structures": structures,
            "vrp_suite_top_candidates": opt_ctx.get("vrp_suite_signals", []),
            "advisor_block": advisor,
        }

    @classmethod
    def _rolling_change_z(cls, series: Optional[pd.Series], is_rate: bool = False, lookback: int = 20, window: int = 252) -> Tuple[float, float]:
        """Returns (latest_20d_change_or_pct, rolling_252d_zscore)."""
        if series is None or not isinstance(series, pd.Series):
            return 0.0, 0.0
        s = series.dropna().astype(float)
        if len(s) <= lookback + 10:
            return 0.0, 0.0
        chg = s.diff(lookback).dropna() if is_rate else (np.log(s / s.shift(lookback)) * 100.0).dropna()
        if len(chg) < 20:
            return 0.0, 0.0
        tail = chg.tail(window)
        latest = float(tail.iloc[-1])
        mu = float(tail.mean())
        sd = float(tail.std(ddof=1))
        z = float(np.clip((latest - mu) / max(1e-6, sd), -3.0, 3.0)) if sd > 1e-6 else 0.0
        return round(latest, 2), round(z, 2)

    @classmethod
    def _build_who_is_lying_pca(
        cls,
        daily_df: pd.DataFrame,
        fred_map: Dict[str, pd.Series],
    ) -> Dict[str, Any]:
        """
        Option C: 'Who Is Lying?' Sign-Restricted Latent-Factor Matrix across 5 asset groups.
        Extracts Market-Implied Growth, Inflation, and Liquidity (-3σ..+3σ) per asset class
        independently and flags >= 1.25σ outliers vs peer median.
        """
        dgs2 = fred_map.get("DGS2")
        dgs5 = fred_map.get("DGS5")
        dgs10 = fred_map.get("DGS10")
        dgs30 = fred_map.get("DGS30")
        dfii10 = fred_map.get("DFII10")
        hy_oas = fred_map.get("BAMLH0A0HYM2")

        s5_30 = None
        if isinstance(dgs30, pd.Series) and isinstance(dgs5, pd.Series):
            comb = pd.concat([dgs30.rename("l"), dgs5.rename("s")], axis=1).dropna()
            if not comb.empty:
                s5_30 = comb["l"] - comb["s"]

        def _d(tk: str) -> Optional[pd.Series]:
            return daily_df[tk].dropna() if (not daily_df.empty and tk in daily_df.columns) else None

        hyg_lqd = None
        if _d("HYG") is not None and _d("LQD") is not None:
            hl = pd.concat([_d("HYG").rename("h"), _d("LQD").rename("l")], axis=1).dropna()
            if not hl.empty:
                hyg_lqd = hl["h"] / hl["l"].replace(0, np.nan)

        def _sign_blend(specs: List[Tuple[Optional[pd.Series], bool, float, float, float]]) -> Dict[str, float]:
            g_vals, i_vals, l_vals = [], [], []
            for ser, is_rate, sg, si, sl in specs:
                if ser is None or len(ser.dropna()) < 35:
                    continue
                _, z = cls._rolling_change_z(ser, is_rate=is_rate)
                if sg != 0:
                    g_vals.append(sg * z)
                if si != 0:
                    i_vals.append(si * z)
                if sl != 0:
                    l_vals.append(sl * z)
            ig = round(float(np.clip(np.mean(g_vals), -3.0, 3.0)), 2) if g_vals else 0.0
            ii = round(float(np.clip(np.mean(i_vals), -3.0, 3.0)), 2) if i_vals else 0.0
            il = round(float(np.clip(np.mean(l_vals), -3.0, 3.0)), 2) if l_vals else 0.0
            comp = round(float(np.clip(0.50 * ig + 0.35 * il + 0.15 * ii, -3.0, 3.0)), 2)
            return {
                "implied_growth_z": ig,
                "implied_inflation_z": ii,
                "implied_liquidity_z": il,
                "composite_risk_z": comp,
            }

        rates_specs = [
            (dgs2, True, +1.0, +0.7, -0.8),
            (dgs10, True, +0.9, +0.9, -0.7),
            (dfii10, True, +0.4, +0.3, -1.0),
            (s5_30, True, +1.0, +0.8, 0.0),
        ]
        if all(sp[0] is None for sp in rates_specs):
            rates_specs = [(_d("IEF"), False, -0.9, -0.7, +0.7), (_d("TLT"), False, -0.8, -0.9, +0.6)]

        group_defs = [
            ("Rates", "DGS2, DGS10, DFII10, 5s30s", rates_specs),
            ("FX", "UUP (inv), USDJPY, AUDJPY, EURUSD", [
                (_d("UUP"), False, -0.8, -0.4, -1.0),
                (_d("USDJPY=X"), False, +0.6, +0.4, +0.5),
                (_d("AUDJPY=X"), False, +1.0, +0.7, +0.9),
                (_d("EURUSD=X"), False, +0.8, +0.5, +0.8),
            ]),
            ("Credit", "HYG/LQD Ratio, HY OAS (inv)", [
                (hyg_lqd, False, +1.0, 0.0, +1.0),
                (hy_oas, True, -1.0, 0.0, -1.0),
                (_d("HYG"), False, +0.8, 0.0, +0.9),
            ]),
            ("Commodities", "CPER, USO, GLD, DBA", [
                (_d("CPER"), False, +1.0, +0.8, +0.6),
                (_d("USO"), False, +0.7, +1.0, 0.0),
                (_d("GLD"), False, -0.3, +0.9, +0.8),
                (_d("DBA"), False, +0.3, +1.0, 0.0),
            ]),
            ("Equities", "SPY, IWM, RSP, EEM", [
                (_d("SPY"), False, +1.0, +0.2, +0.9),
                (_d("IWM"), False, +1.0, +0.3, +0.9),
                (_d("RSP"), False, +1.0, +0.3, +0.8),
                (_d("EEM"), False, +0.9, +0.5, +1.0),
            ]),
        ]

        groups: List[Dict[str, Any]] = []
        for g_name, g_proxies, specs in group_defs:
            scores = _sign_blend(specs)
            groups.append({"group": g_name, "proxies": g_proxies, **scores})

        comp_vals = [g["composite_risk_z"] for g in groups]
        dispersion_sigma = round(float(np.std(comp_vals)), 2) if comp_vals else 0.0
        max_dev = 0.0
        lying_group: Optional[str] = None
        lying_direction = "ALIGNED"

        for idx, g in enumerate(groups):
            peers = [comp_vals[j] for j in range(len(groups)) if j != idx]
            peer_med = float(np.median(peers)) if peers else 0.0
            dev = round(float(g["composite_risk_z"] - peer_med), 2)
            g["peer_median_z"] = round(peer_med, 2)
            g["deviation_from_peers_z"] = dev
            g["is_outlier"] = bool(abs(dev) >= 1.25)
            g["outlier_label"] = (
                "OUTLIER / LYING (TOO OPTIMISTIC)" if dev >= 1.25
                else ("OUTLIER / LYING (TOO PESSIMISTIC)" if dev <= -1.25 else "CONSISTENT")
            )
            if abs(dev) >= 1.25 and abs(dev) > abs(max_dev):
                max_dev = dev
                lying_group = g["group"]
                lying_direction = "PRICING_TOO_MUCH_GROWTH" if dev > 0 else "PRICING_TOO_MUCH_STRESS"

        # Build concise cross-asset divergence headline
        growth_leader = max(groups, key=lambda x: x["implied_growth_z"])
        growth_laggard = min(groups, key=lambda x: x["implied_growth_z"])
        if lying_group:
            diag_headline = (
                f"{lying_group} is the {abs(max_dev):.2f}σ outlier ({lying_direction.replace('_', ' ').lower()}) — "
                f"{growth_laggard['group']} prices caution ({growth_laggard['implied_growth_z']:+.2f}σ growth) while {growth_leader['group']} prices expansion ({growth_leader['implied_growth_z']:+.2f}σ)."
            )
        else:
            diag_headline = (
                f"Cross-asset pricing dispersion is {dispersion_sigma:.2f}σ (<1.25σ threshold) — "
                f"Rates, FX, Credit, Commodities & Equities are broadly aligned on macro pricing."
            )

        advisor = {
            "plain_english_summary": (
                "Translates 20-day standardized moves across 5 distinct markets (Rates, FX, Credit, Commodities, Equities) into a common macro language: Growth, Inflation, and Liquidity Z-scores. When one market disagrees sharply with the other four, it is usually mispriced ('lying') and snaps back."
            ),
            "what_changes_mean": (
                "If Cross-Asset Dispersion exceeds 1.25σ -> One asset class is ignoring shifts already priced by the other four (e.g., Equities still pricing Goldilocks while Credit & Rates price slowdown). "
                "When Dispersion is below 1.0σ -> Macro consensus is synchronized across asset classes."
            ),
            "actionable_verdict": diag_headline,
            "next_trade_advisor": {
                "look_next": f"Compare {growth_leader['group']} ({growth_leader['composite_risk_z']:+.2f}σ) vs {growth_laggard['group']} ({growth_laggard['composite_risk_z']:+.2f}σ) over the next 5–10 sessions.",
                "correlated_confirmation": "Watch Credit (HYG/LQD) and Yen Carry (AUDJPY) — historically the truth-tellers that pull lagging Equities or Commodities into line.",
                "causation_channel": "Cross-asset funding & credit spreads tighten financial conditions first before equity multiples or physical spot prices catch up.",
                "actionable_setup": (
                    f"Fade outlier pricing in {lying_group} via defined-risk spreads toward Fair Value Gaps."
                    if lying_group
                    else "Follow synchronized trend toward top high-R² Fair-Value Gap catch-up setups below."
                ),
            },
        }

        return {
            "groups": groups,
            "dispersion_sigma": dispersion_sigma,
            "lying_asset_class": lying_group,
            "lying_direction": lying_direction,
            "max_deviation_sigma": round(abs(max_dev), 2),
            "diagnosis_headline": diag_headline,
            "advisor_block": advisor,
        }

    @classmethod
    def _compute_spillover_leadership(cls, daily_df: pd.DataFrame) -> Dict[str, Any]:
        """
        Pure NumPy Diebold-Yilmaz (2012) Generalized FEVD from rolling 126D VAR(2)
        across representative shock proxies (^MOVE, UUP, HYG, CPER, USO, SPY).
        """
        avail = [tk for tk in SPILLOVER_PROXIES if (not daily_df.empty and tk in daily_df.columns and len(daily_df[tk].dropna()) >= 90)]
        default_res = {
            "systemic_connectedness_pct": 52.0,
            "connectedness_regime": "ELEVATED",
            "net_shock_transmitter": "UUP",
            "top_net_receivers": ["SPY", "HYG"],
            "proxy_nodes": [],
            "window_days": 0,
        }
        if len(avail) < 4:
            return default_res

        sub = daily_df[avail].dropna().tail(130)
        rets = np.log(sub / sub.shift(1)).dropna()
        if len(rets) < 60:
            return default_res

        # Standardize returns cleanly so covariance scale doesn't skew VAR coefficients
        Y = ((rets - rets.mean()) / rets.std(ddof=1).replace(0, 1.0)).dropna().values
        T, N = Y.shape
        p = 2
        if T <= p + 15:
            return default_res

        try:
            Y_target = Y[p:, :]  # (T-2, N)
            X_lags = np.hstack([Y[p - 1 : T - 1, :], Y[p - 2 : T - 2, :], np.ones((T - p, 1))])  # (T-2, 2N+1)
            reg_mat = np.eye(X_lags.shape[1]) * 1e-3
            reg_mat[-1, -1] = 0.0
            B = np.linalg.solve(X_lags.T @ X_lags + reg_mat, X_lags.T @ Y_target)  # (2N+1, N)
            resid = Y_target - X_lags @ B
            Sigma = (resid.T @ resid) / max(1, (T - p - 2 * N - 1))
            Sigma = Sigma + np.eye(N) * 1e-5

            B1 = B[:N, :].T
            B2 = B[N : 2 * N, :].T

            # 10-step Moving Average representation Phi_h
            H = 10
            Phis = [np.eye(N)]
            for h in range(1, H):
                if h == 1:
                    Phis.append(B1)
                else:
                    Phis.append(B1 @ Phis[h - 1] + B2 @ Phis[h - 2])

            diag_sig = np.maximum(np.diag(Sigma), 1e-6)
            theta = np.zeros((N, N))
            for i in range(N):
                denom = 0.0
                for h in range(H):
                    row_i = Phis[h][i : i + 1, :]
                    denom += float((row_i @ Sigma @ row_i.T)[0, 0])
                denom = max(denom, 1e-8)
                for j in range(N):
                    num = 0.0
                    sig_j = Sigma[:, j : j + 1]
                    for h in range(H):
                        val = float((Phis[h][i : i + 1, :] @ sig_j)[0, 0])
                        num += val * val
                    theta[i, j] = (num / diag_sig[j]) / denom

            # Row-normalize Generalized FEVD so rows sum to 1.0
            row_sums = np.maximum(theta.sum(axis=1, keepdims=True), 1e-8)
            theta_norm = (theta / row_sums) * 100.0

            off_diag_sum = float(theta_norm.sum() - np.trace(theta_norm))
            systemic_conn = round(off_diag_sum / N, 1)

            nodes: List[Dict[str, Any]] = []
            for idx, tk in enumerate(avail):
                to_others = round(float(theta_norm[:, idx].sum() - theta_norm[idx, idx]) / N, 1)
                from_others = round(float(theta_norm[idx, :].sum() - theta_norm[idx, idx]) / N, 1)
                net_sp = round(to_others - from_others, 1)
                nodes.append({
                    "ticker": tk,
                    "to_others_pct": to_others,
                    "from_others_pct": from_others,
                    "net_spillover_pct": net_sp,
                    "role": "TRANSMITTER" if net_sp >= 0 else "RECEIVER",
                })
            nodes.sort(key=lambda r: r["net_spillover_pct"], reverse=True)

            regime = (
                "SYSTEMIC_RISK" if systemic_conn >= 75.0
                else ("SEGMENTED" if systemic_conn < 50.0 else "ELEVATED")
            )
            top_tx = nodes[0]["ticker"] if nodes else "UUP"
            receivers = [n["ticker"] for n in reversed(nodes) if n["net_spillover_pct"] < 0][:3]
            if not receivers and len(nodes) >= 2:
                receivers = [n["ticker"] for n in nodes[-2:]]

            return {
                "systemic_connectedness_pct": systemic_conn,
                "connectedness_regime": regime,
                "net_shock_transmitter": top_tx,
                "top_net_receivers": receivers,
                "proxy_nodes": nodes,
                "window_days": int(len(rets)),
            }
        except Exception as e:
            logger.debug(f"[CrossAssetAlpha] Diebold-Yilmaz spillover fallback notice: {e}")
            return default_res

    @classmethod
    def _build_fair_value_gap_matrix(
        cls,
        daily_df: pd.DataFrame,
        cot_items: List[Dict[str, Any]],
        opt_ctx: Dict[str, Any],
        gms: Dict[str, Any],
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        """
        Option A + Module D: Rolling 126D Ridge Regression (alpha=5.0) Fair-Value Gap Matrix
        with strict R^2 >= 0.55 Regime-Break Gate and CFTC COT + Options/OPEX Release Valve.
        """
        cot_by_tk = {str(c.get("ticker", "")).upper(): c for c in (cot_items or []) if c.get("ticker")}
        opt_spy = (opt_ctx.get("dual_clock") or {}).get("SPY") or {}
        global_gex = str(
            opt_spy.get("gex_regime")
            or (gms.get("options_and_dealer_positioning") or {}).get("dealer_gamma_regime")
            or "POSITIVE_GAMMA_STABILIZING"
        )
        global_opex_days = opt_spy.get("days_to_opex")
        if global_opex_days is None:
            global_opex_days = (gms.get("options_and_dealer_positioning") or {}).get("days_until_opex", 10)
        global_skew_shift = round(float(opt_ctx.get("cboe_skew", 135.0)) - 130.0, 1)

        # Orthogonal cross-asset factor pools covering the 5 macro pillars
        factor_pools = [
            ("Rates", ["TLT", "IEF"]),
            ("Dollar", ["UUP", "FXE"]),
            ("Credit", ["HYG", "LQD"]),
            ("Metals", ["CPER", "GLD"]),
            ("Energy", ["USO", "XLE"]),
            ("Equities", ["SPY", "EEM"]),
            ("RatesVol", ["^MOVE", "AUDJPY=X"]),
        ]
        # Ticker alias swaps so predictor pools never collide with the target itself
        peer_swaps = {
            "TLT": "IEF", "IEF": "TLT",
            "UUP": "FXE", "FXE": "UUP", "FXY": "USDJPY=X",
            "HYG": "LQD", "LQD": "HYG",
            "CPER": "COPX", "COPX": "CPER",
            "GLD": "SLV", "SLV": "GLD", "PPLT": "SLV",
            "USO": "XLE", "XLE": "USO", "UNG": "USO",
            "SPY": "RSP", "QQQ": "XLK", "XLK": "QQQ", "IWM": "RSP", "RSP": "IWM",
            "EEM": "FXI", "EWZ": "EEM", "EWA": "AUDUSD=X", "EWJ": "FXY", "FXI": "EEM",
            "XLI": "IWM", "XLF": "HYG", "XLU": "TLT",
        }

        rows_out: List[Dict[str, Any]] = []
        if daily_df.empty:
            return rows_out, {"actionable_count": 0, "regime_break_count": 0}

        rets20 = np.log(daily_df / daily_df.shift(20)).dropna(how="all") * 100.0
        for tk in FAIR_VALUE_UNIVERSE:
            if tk not in daily_df.columns or tk not in rets20.columns:
                continue
            s_px = daily_df[tk].dropna().astype(float)
            if len(s_px) < 110:
                continue

            # Select orthogonal factors strictly excluding target tk
            chosen_factors: List[str] = []
            for _, pool in factor_pools:
                cand = None
                for f_tk in pool:
                    if f_tk != tk and f_tk != peer_swaps.get(tk) and f_tk in rets20.columns and len(rets20[f_tk].dropna()) >= 90:
                        cand = f_tk
                        break
                if cand is None:
                    for f_tk in pool:
                        if f_tk != tk and f_tk in rets20.columns and len(rets20[f_tk].dropna()) >= 90:
                            cand = f_tk
                            break
                if cand and cand not in chosen_factors:
                    chosen_factors.append(cand)

            if len(chosen_factors) < 4:
                continue

            sub = rets20[[tk] + chosen_factors].dropna().tail(126)
            if len(sub) < 70:
                continue

            y = sub[tk].values.astype(float)
            X_raw = sub[chosen_factors].values.astype(float)
            x_mu = X_raw.mean(axis=0)
            x_sd = np.where(X_raw.std(axis=0, ddof=1) > 1e-6, X_raw.std(axis=0, ddof=1), 1.0)
            X_std = (X_raw - x_mu) / x_sd

            # Add unpenalized intercept + Ridge penalty (alpha = 5.0)
            X_des = np.hstack([np.ones((len(sub), 1)), X_std])
            reg = np.eye(X_des.shape[1]) * 5.0
            reg[0, 0] = 0.0
            beta = np.linalg.solve(X_des.T @ X_des + reg, X_des.T @ y)
            y_hat = X_des @ beta
            resid = y - y_hat

            ss_res = float(np.sum(resid ** 2))
            ss_tot = float(np.sum((y - y.mean()) ** 2))
            r_sq = round(float(np.clip(1.0 - (ss_res / max(1e-8, ss_tot)), 0.0, 0.99)), 2)

            res_sd = max(0.35, float(np.std(resid, ddof=1)))
            actual_ret_20 = float(y[-1])
            pred_ret_20 = float(y_hat[-1])
            gap_z = round(float(np.clip((actual_ret_20 - pred_ret_20) / res_sd, -4.5, 4.5)), 2)

            actual_price = round(float(s_px.iloc[-1]), 2)
            base_price_20d = float(s_px.loc[:sub.index[-1]].iloc[-21]) if len(s_px.loc[:sub.index[-1]]) >= 21 else float(s_px.iloc[-21])
            fair_value_price = round(base_price_20d * math.exp(pred_ret_20 / 100.0), 2)
            gap_pct = round(((actual_price / max(1e-6, fair_value_price)) - 1.0) * 100.0, 2)

            # Top 2 cross-asset drivers moving fair value
            contrib = beta[1:] * X_std[-1, :]
            top_idx = np.argsort(np.abs(contrib))[::-1][:2]
            top_drivers = [f"{chosen_factors[i]} {X_raw[-1, i]:+.1f}%" for i in top_idx]

            # Strict R^2 Regime-Break Gate
            if abs(gap_z) >= 1.5 and r_sq < 0.45:
                reg_status = "REGIME_BREAK_IGNORE"
            elif gap_z <= -1.5 and r_sq >= 0.55:
                reg_status = "ACTIONABLE_GAP_LONG"
            elif gap_z >= 1.5 and r_sq >= 0.55:
                reg_status = "ACTIONABLE_GAP_SHORT"
            elif abs(gap_z) >= 1.5 and 0.45 <= r_sq < 0.55:
                reg_status = "WATCH_TRANSITION"
            else:
                reg_status = "FAIRLY_PRICED"

            # Module D1: CFTC COT Positioning Release Valve
            cot_row = cot_by_tk.get(tk)
            if cot_row:
                cftc_pct = _safe_float(cot_row.get("percentile_3y"), 50.0, 1)
                cftc_vel = _safe_float(cot_row.get("velocity_4w_pct", cot_row.get("unwind_velocity_4w_pct")), 0.0, 1)
                if reg_status == "ACTIONABLE_GAP_LONG" and ((cftc_pct or 50.0) >= 65.0 or (cftc_vel or 0.0) > 1.0):
                    cftc_valve = "FUEL_ALIGNED"
                elif reg_status == "ACTIONABLE_GAP_SHORT" and ((cftc_pct or 50.0) <= 30.0 or (cftc_vel or 0.0) < -1.0):
                    cftc_valve = "FUEL_ALIGNED"
                elif (reg_status == "ACTIONABLE_GAP_LONG" and (cftc_vel or 0.0) < -2.0) or (reg_status == "ACTIONABLE_GAP_SHORT" and (cftc_vel or 0.0) > 2.0):
                    cftc_valve = "CROWDING_WARNING"
                else:
                    cftc_valve = "NEUTRAL"
            else:
                cftc_pct = None
                cftc_vel = None
                cftc_valve = "NON_COT"

            # Module D2: Options/OPEX Release Valve (liquid ETFs from DB caches, zero network)
            opt_dc = (opt_ctx.get("dual_clock") or {}).get(tk)
            tk_gex = str((opt_dc or {}).get("gex_regime") or "")
            tk_opex = (opt_dc or {}).get("days_to_opex")
            tk_skew = global_skew_shift
            if not opt_dc and tk in ("SPY", "QQQ", "IWM", "TLT", "GLD", "SLV", "HYG", "EEM", "XLE", "XLF", "XLK", "XLI", "XLU", "USO", "COPX"):
                try:
                    om = StockCompressedStore.get_latest_options_microstructure(tk)
                    if isinstance(om, dict) and om.get("spot"):
                        tk_gex = str(om.get("dealer_gamma_regime") or global_gex)
                        tk_skew = _safe_float(om.get("skew_25d"), global_skew_shift, 1)
                except Exception:
                    pass
            if tk_gex:
                days_op = int(tk_opex if tk_opex is not None else global_opex_days or 10)
                if "POSITIVE" in tk_gex.upper() and days_op <= 7:
                    opt_valve = "PINNED_UNTIL_OPEX"
                elif "NEGATIVE" in tk_gex.upper() or days_op <= 3:
                    opt_valve = "UNPINNED_ACCELERATOR"
                else:
                    opt_valve = "NEUTRAL_SURFACE"
            else:
                tk_gex = global_gex if tk in ("RSP", "EWZ", "EWA", "EWJ", "FXI", "IBIT", "DIA") else "NON_OPTIONABLE_MACRO"
                days_op = int(global_opex_days or 10)
                opt_valve = "EQUITY_ONLY"

            rows_out.append({
                "ticker": tk,
                "actual_price": actual_price,
                "fair_value_price": fair_value_price,
                "gap_pct": gap_pct,
                "gap_z_score": gap_z,
                "r_squared": r_sq,
                "regime_status": reg_status,
                "top_drivers": top_drivers,
                "cftc_percentile_3y": cftc_pct,
                "cftc_velocity_4w_pct": cftc_vel,
                "cftc_valve": cftc_valve,
                "dealer_gex_regime": tk_gex,
                "opex_unpin_days": days_op,
                "skew_25d_shift": tk_skew,
                "options_valve": opt_valve,
            })

        # Sort actionable dislocations first, then by |gap_z_score|
        prio = {
            "ACTIONABLE_GAP_LONG": 0,
            "ACTIONABLE_GAP_SHORT": 0,
            "WATCH_TRANSITION": 1,
            "REGIME_BREAK_IGNORE": 2,
            "FAIRLY_PRICED": 3,
        }
        rows_out.sort(key=lambda r: (prio.get(r["regime_status"], 9), -abs(float(r["gap_z_score"]))))

        actionable = [r for r in rows_out if r["regime_status"] in ("ACTIONABLE_GAP_LONG", "ACTIONABLE_GAP_SHORT")]
        reg_breaks = [r for r in rows_out if r["regime_status"] == "REGIME_BREAK_IGNORE"]
        top_a = actionable[0] if actionable else (rows_out[0] if rows_out else None)

        summary = {
            "total_evaluated": len(rows_out),
            "actionable_count": len(actionable),
            "regime_break_count": len(reg_breaks),
            "advisor_block": {
                "plain_english_summary": (
                    "Fits a 126-day Ridge Regression model across orthogonal cross-asset drivers (Rates, Dollar, Credit, Copper/Oil/Gold, Equities) to estimate where each ETF/asset should trade today ('Fair Value') vs. spot price — strictly blocking signals whenever model R² drops below 0.45 (Correlation/Regime Break)."
                ),
                "what_changes_mean": (
                    "If |Gap| >= 1.5σ AND R² >= 0.55 -> High-confidence catch-up trade promoted directly into /trade-ideas-2 (S5). "
                    "If R² < 0.45 -> Historical relationship broke (Regime Break); DO NOT blindly fade."
                ),
                "actionable_verdict": (
                    f"{len(actionable)} actionable cross-asset catch-up setups clear |Gap| >= 1.5σ & R² >= 0.55 ({len(reg_breaks)} Regime Breaks quarantined). "
                    + (
                        f"Top dislocation: ${top_a['ticker']} at {top_a['gap_z_score']:+.2f}σ ({top_a['gap_pct']:+.1f}% vs fair value ${top_a['fair_value_price']}, R²={top_a['r_squared']:.2f})."
                        if top_a else "No assets evaluated."
                    )
                ),
                "next_trade_advisor": {
                    "look_next": (
                        f"Watch ${top_a['ticker']} ({top_a['regime_status']}) and its drivers ({', '.join(top_a['top_drivers'])})"
                        if top_a else "Watch top cross-asset movers crossing |1.5σ| with R² >= 0.55."
                    ),
                    "correlated_confirmation": "Verify CFTC 4W Unwind Velocity (`FUEL_ALIGNED`) & Post-OPEX Unpinning before sizing full Tier-1 risk.",
                    "causation_channel": "Cross-asset factor repricing creates temporary relative-value dislocations held open by dealer gamma pins until OPEX or COT capitulation.",
                    "actionable_setup": (
                        f"Open /trade-ideas-2 (`S5 • Cross-Asset Gap`) for ATR risk-level entry/stop on ${top_a['ticker']}."
                        if actionable else "Respect market equilibrium; monitor `WATCH_TRANSITION` names approaching R² >= 0.55."
                    ),
                },
            },
        }
        return rows_out, summary

    @classmethod
    def _build_scorecard_5_transmission_cascade(
        cls,
        sc1: Dict[str, Any],
        sc2: Dict[str, Any],
        sc3: Dict[str, Any],
        sc4: Dict[str, Any],
        opt_ctx: Dict[str, Any],
        gms: Dict[str, Any],
        daily_df: Optional[pd.DataFrame] = None,
        fred_map: Optional[Dict[str, pd.Series]] = None,
        spillover_leadership: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """6-Stage Causal Macro Transmission Waterfall + Stalled Waterfall Detector."""
        liq = gms.get("liquidity") or {}
        vol = gms.get("volatility_and_plumbing") or {}
        reg = gms.get("regime") or {}
        labor_pmi = gms.get("labor_and_pmi") or {}
        vp = gms.get("variant_perception") or {}
        fred_map = fred_map or {}
        daily_df = daily_df if isinstance(daily_df, pd.DataFrame) else pd.DataFrame()
        sp = spillover_leadership or {}

        def _imp_z(tk: str, is_rate: bool = False, inv: bool = False) -> float:
            ser = daily_df[tk].dropna() if (not daily_df.empty and tk in daily_df.columns) else fred_map.get(tk)
            if ser is None or len(ser.dropna()) < 25:
                return 0.0
            _, z = cls._rolling_change_z(ser, is_rate=is_rate, lookback=20 if not is_rate else 10, window=252)
            return round(-z if inv else z, 2)

        def _stage_status(sc: float) -> str:
            if sc >= 62.0:
                return "BULLISH_LEADING"
            if sc <= 40.0:
                return "STRESS_WARNING"
            if sc < 50.0:
                return "CAUTIOUS_LEADING"
            return "NEUTRAL_MIXED"

        # Stage 0 (Real Economy Weekly/Daily Bridge — kept out of daily regression)
        wei_s = fred_map.get("WEI")
        icsa_s = fred_map.get("ICSA")
        t5y_s = fred_map.get("T5YIFR")
        stl_s = fred_map.get("STLFSI4")
        wei_val = _safe_float(wei_s.dropna().iloc[-1], 2.0, 2) if (wei_s is not None and not wei_s.dropna().empty) else 2.0
        icsa_val = _safe_float(icsa_s.dropna().iloc[-1], 220.0, 0) if (icsa_s is not None and not icsa_s.dropna().empty) else 220.0
        t5y_val = _safe_float(t5y_s.dropna().iloc[-1], 2.3, 2) if (t5y_s is not None and not t5y_s.dropna().empty) else 2.3
        stl_val = _safe_float(stl_s.dropna().iloc[-1], 0.0, 2) if (stl_s is not None and not stl_s.dropna().empty) else 0.0
        z0 = round(float(np.clip(((wei_val - 1.5) * 0.6) - (stl_val * 0.8), -3.0, 3.0)), 2)
        s0_score = round(float(np.clip(50.0 + z0 * 14.0, 10.0, 95.0)), 1)

        # Stage 1 (Rates & Bond Vol, T+0-5d)
        net_liq_4w = float(liq.get("monthly_roc_bn", 0.0) or 0.0)
        reserves = float(liq.get("bank_reserves_bn", 3200.0) or 3200.0)
        move_idx = float(vol.get("move_index", 95.0) or 95.0)
        dgs2_z = _imp_z("DGS2", is_rate=True)
        dfii10_z = _imp_z("DFII10", is_rate=True)
        z1 = round(float(np.clip((98.0 - move_idx) * 0.04 + (net_liq_4w / 45.0) - 0.35 * dfii10_z, -3.0, 3.0)), 2)
        s1_score = round(float(np.clip(50.0 + z1 * 14.0, 10.0, 95.0)), 1)

        # Stage 2 (FX & Carry, T+1-10d)
        aud_jpy_21 = next((c["roc_21d_pct"] for c in sc2.get("canaries", []) if "AUD/JPY" in c["name"]), 0.0)
        uup_z = _imp_z("UUP", inv=True)
        audjpy_z = _imp_z("AUDJPY=X")
        z2 = round(float(np.clip(0.55 * audjpy_z + 0.45 * uup_z, -3.0, 3.0)), 2)
        s2_score = round(float(np.clip(50.0 + z2 * 14.0 + aud_jpy_21 * 1.5, 10.0, 95.0)), 1)

        # Stage 3 (Credit & Equity Vol, T+5-15d)
        hyg_ief_z = next((c["z_score_252d"] for c in sc2.get("canaries", []) if "HYG" in c["name"]), 0.0)
        term_slope = float((sc4.get("vol_snapshot") or {}).get("term_slope_30_93", 0.90))
        gex_regime = str((sc4.get("vol_snapshot") or {}).get("gex_regime", "POSITIVE_GAMMA_CUSHION"))
        z3 = round(float(np.clip(0.65 * hyg_ief_z + (0.95 - term_slope) * 4.0, -3.0, 3.0)), 2)
        s3_score = round(float(np.clip(55.0 + hyg_ief_z * 14.0 + (0.95 - term_slope) * 90.0 + (8.0 if "POSITIVE" in gex_regime else -10.0), 10.0, 95.0)), 1)

        # Stage 4 (Commodities, T+10-30d)
        cper_z = _imp_z("CPER")
        uso_z = _imp_z("USO")
        gld_z = _imp_z("GLD")
        dba_z = _imp_z("DBA")
        z4 = round(float(np.clip(float(np.mean([cper_z, uso_z, dba_z])), -3.0, 3.0)), 2)
        s4_score = round(float(np.clip(50.0 + z4 * 14.0, 10.0, 95.0)), 1)

        # Stage 5 (Equities & Countries, T+15-45d)
        rsp_spy_21 = next((c["roc_21d_pct"] for c in sc2.get("canaries", []) if "RSP" in c["name"]), 0.0)
        throttle = float(reg.get("macro_throttle_pct", 50.0) or 50.0)
        spy_z = _imp_z("SPY")
        iwm_z = _imp_z("IWM")
        eem_z = _imp_z("EEM")
        z5 = round(float(np.clip(float(np.mean([spy_z, iwm_z, eem_z])), -3.0, 3.0)), 2)
        s5_score = round(float(np.clip(0.55 * throttle + 0.45 * (50.0 + rsp_spy_21 * 6.0), 10.0, 95.0)), 1)

        pmi_comp = float(labor_pmi.get("composite_pmi_equiv", labor_pmi.get("composite_pmi_75_25", 51.0)) or 51.0)
        vp_score = float(vp.get("macro_risk_score", 50.0) or 50.0)
        fci_val = float(sc3.get("fci_score_0_100", 50.0))

        # 6-Stage Causal Waterfall Nodes
        stages_6 = [
            {
                "stage_num": 0,
                "title": "Stage 0: Real Economy & Stress",
                "lag_window": "Weekly/DB Bridge",
                "status": _stage_status(s0_score),
                "score_0_100": s0_score,
                "impulse_20d_z": z0,
                "key_metrics": [f"WEI: {wei_val:.2f}%", f"STLFSI4: {stl_val:+.2f}", f"ICSA: {icsa_val:,.0f}K", f"T5YIFR: {t5y_val:.2f}%"],
                "transmission_note": "Weekly activity & stress baseline (kept outside daily regressions to avoid step artifacts).",
            },
            {
                "stage_num": 1,
                "title": "Stage 1: Rates & Bond Vol",
                "lag_window": "T+0–5d",
                "status": _stage_status(s1_score),
                "score_0_100": s1_score,
                "impulse_20d_z": z1,
                "key_metrics": [f"MOVE: {move_idx:.1f}", f"Net Liq 4W: {net_liq_4w:+.1f}B", f"DGS2 Z: {dgs2_z:+.2f}σ", f"DFII10 Z: {dfii10_z:+.2f}σ"],
                "transmission_note": "Treasury rates, real yields, and MOVE bond volatility reprice risk-free discounting immediately.",
            },
            {
                "stage_num": 2,
                "title": "Stage 2: FX & Global Carry",
                "lag_window": "T+1–10d",
                "status": _stage_status(s2_score),
                "score_0_100": s2_score,
                "impulse_20d_z": z2,
                "key_metrics": [f"AUDJPY 21D: {aud_jpy_21:+.2f}%", f"UUP (inv) Z: {uup_z:+.2f}σ", f"AUDJPY Z: {audjpy_z:+.2f}σ"],
                "transmission_note": "Broad Dollar and Yen carry transmit wholesale funding liquidity across non-US markets.",
            },
            {
                "stage_num": 3,
                "title": "Stage 3: Credit & Equity Vol",
                "lag_window": "T+5–15d",
                "status": _stage_status(s3_score),
                "score_0_100": s3_score,
                "impulse_20d_z": z3,
                "key_metrics": [f"HYG/IEF Z: {hyg_ief_z:+.2f}σ", f"VIX/VIX3M: {term_slope:.3f}", f"75/25 PMI: {pmi_comp:.1f}", f"GEX: {'Pos' if 'POSITIVE' in gex_regime else 'Neg'}"],
                "transmission_note": "Corporate HY spreads & options term slope lock in financing availability.",
            },
            {
                "stage_num": 4,
                "title": "Stage 4: Physical Commodities",
                "lag_window": "T+10–30d",
                "status": _stage_status(s4_score),
                "score_0_100": s4_score,
                "impulse_20d_z": z4,
                "key_metrics": [f"CPER Z: {cper_z:+.2f}σ", f"USO Z: {uso_z:+.2f}σ", f"GLD Z: {gld_z:+.2f}σ", f"DBA Z: {dba_z:+.2f}σ"],
                "transmission_note": "Industrial metals, crude, and softs absorb dollar liquidity & real-economy demand lags.",
            },
            {
                "stage_num": 5,
                "title": "Stage 5: Equities & Countries",
                "lag_window": "T+15–45d",
                "status": _stage_status(s5_score),
                "score_0_100": s5_score,
                "impulse_20d_z": z5,
                "key_metrics": [f"SPY Z: {spy_z:+.2f}σ", f"IWM Z: {iwm_z:+.2f}σ", f"EEM Z: {eem_z:+.2f}σ", f"RSP/SPY 21D: {rsp_spy_21:+.2f}%"],
                "transmission_note": "Large/small equities and international beta close cross-asset catch-up gaps last.",
            },
        ]

        # Stalled Waterfall Detector (Stages 1-3 moved >= 1.2σ while Stage 4 or 5 lags >= 1.0σ)
        upstream_z = float(np.mean([z1, z2, z3]))
        lag_4 = upstream_z - z4
        lag_5 = upstream_z - z5
        stalled_gap_alert = False
        stalled_stage = None
        follow_dir = "SYNCHRONIZED"
        hist_lag = "Aligned across Stages 1–5"
        if abs(upstream_z) >= 1.2 and (abs(lag_4) >= 1.0 or abs(lag_5) >= 1.0):
            stalled_gap_alert = True
            if abs(lag_5) >= abs(lag_4):
                stalled_stage = "Stage 4 → Stage 5 (Equities Lagging)"
                hist_lag = "T+15–45d Equity Catch-Up Window"
            else:
                stalled_stage = "Stage 3 → Stage 4 (Commodities Lagging)"
                hist_lag = "T+10–30d Commodity Catch-Up Window"
            follow_dir = (
                f"BULLISH CATCH-UP PENDING ({stalled_stage})"
                if upstream_z > 0
                else f"DOWNSIDE / RISK-OFF CATCH-UP PENDING ({stalled_stage})"
            )

        waterfall_6_stage = {
            "stages": stages_6,
            "upstream_1_to_3_z": round(upstream_z, 2),
            "stage4_lag_z": round(lag_4, 2),
            "stage5_lag_z": round(lag_5, 2),
            "stalled_gap_alert": stalled_gap_alert,
            "stalled_connector_stage": stalled_stage,
            "predicted_follow_through_direction": follow_dir,
            "historical_lag_window": hist_lag,
        }

        cascade_composite = round(0.25 * s1_score + 0.20 * s2_score + 0.25 * s3_score + 0.15 * s4_score + 0.15 * s5_score, 1)
        leading_minus_tape = round(((s1_score + s2_score + s3_score) / 3.0) - s5_score, 1)

        if stalled_gap_alert:
            causal_signal = f"STALLED WATERFALL ({stalled_stage}): Upstream Stages 1–3 impulse {upstream_z:+.2f}σ vs downstream lag — {follow_dir} ({hist_lag})."
        elif leading_minus_tape >= 8.0:
            causal_signal = f"POSITIVE LEAD (+{leading_minus_tape:.1f} pts): Plumbing, FX & credit lead equities higher — accumulate cyclical dips."
        elif leading_minus_tape <= -8.0:
            causal_signal = f"NEGATIVE LEAD ({leading_minus_tape:.1f} pts): Plumbing/credit deteriorating faster than equity tape — hedge upside rallies."
        else:
            causal_signal = "SYNCHRONIZED TRANSMISSION: Leading plumbing, FX, credit, commodities, and equities are aligned."

        trade_queue = [
            {
                "role": "PRIMARY DIRECTIONAL EXPRESSION",
                "trade_title": (
                    f"{reg.get('active_regime_label', 'REFLATION')} Barbell: Cyclicals/Hard Assets ($XLI / $GLD / $COPX)"
                    if cascade_composite >= 55.0
                    else "Capital Preservation Barbell: High-FCF Quality ($QUAL) + Gold ($GLD) + $USFR"
                ),
                "direction": "BULLISH RISK-ON" if cascade_composite >= 55.0 else "DEFENSIVE / SELECTIVE",
                "causal_driver": f"Composite {cascade_composite:.1f}/100 | Connectedness {sp.get('systemic_connectedness_pct', 52.0)}% (Tx: {sp.get('net_shock_transmitter', 'UUP')}).",
                "confirming_asset": "HYG/IEF Z-Score & RSP/SPY Equal-Weight Breadth.",
                "invalidation": f"VIX/VIX3M > 1.00 inversion OR SPY breaking Gamma Flip ({(sc4.get('vol_snapshot') or {}).get('gamma_flip', 'below spot')}).",
                "horizon": "4–13 Weeks",
            },
            {
                "role": "OPTIMAL CONVEX HEDGE",
                "trade_title": sc4.get("top_recommended_hedge", "SPY Put Spread"),
                "direction": "TAIL / CORRELATION HEDGE",
                "causal_driver": f"Stock-Bond Corr {sc1.get('corr_spy_tlt_63d', 0.0):+.2f} | VRP Z {(sc4.get('vol_snapshot') or {}).get('vrp_z_252d', 0.0):+.2f}σ.",
                "confirming_asset": "Gold vs Treasuries ($GLD/$TLT) & ^MOVE Index.",
                "invalidation": "63D Corr(SPY, TLT) dropping cleanly below -0.25 restores traditional TLT ballast.",
                "horizon": "Through Next Monthly OPEX",
            },
            {
                "role": "DIEBOLD-YILMAZ SHOCK WATCH",
                "trade_title": f"Monitor Shock Transmitter {sp.get('net_shock_transmitter', 'UUP')} → Receivers {', '.join(sp.get('top_net_receivers') or ['SPY'])}",
                "direction": follow_dir,
                "causal_driver": f"Stages 1–3 {upstream_z:+.2f}σ vs Stage 4 ({z4:+.2f}σ) / Stage 5 ({z5:+.2f}σ).",
                "confirming_asset": f"{sp.get('net_shock_transmitter', 'UUP')} & AUD/JPY 20D trend.",
                "invalidation": "Downstream gap closing within 0.5σ restores cross-stage equilibrium.",
                "horizon": hist_lag,
            },
        ]

        advisor = {
            "plain_english_summary": (
                "Connects the entire 6-stage causal chain left-to-right: Weekly Real Economy & Stress (Stage 0) -> Treasury Rates & MOVE (Stage 1) -> FX & Yen Carry (Stage 2) -> Credit & Vol (Stage 3) -> Commodities (Stage 4) -> Equities (Stage 5). Diebold–Yilmaz Spillover measures which market is currently exporting shocks to the rest."
            ),
            "what_changes_mean": (
                "When Systemic Connectedness > 75% -> Contagion regime; one shock propagates everywhere quickly. "
                "When Stages 1–3 move > 1.2σ while Stages 4–5 lag -> A Stalled Waterfall signals an imminent multi-week catch-up trade."
            ),
            "actionable_verdict": (
                f"6-Stage Waterfall Composite: {cascade_composite:.1f}/100 | Systemic Connectedness: {sp.get('systemic_connectedness_pct', 52.0)}% (Transmitter: {sp.get('net_shock_transmitter', 'UUP')}). {causal_signal}"
            ),
            "next_trade_advisor": {
                "look_next": f"Watch {sp.get('net_shock_transmitter', 'UUP')} (Net Shock Transmitter) and Stage 2/3 HYG/IEF + AUD/JPY over the next 5–10 sessions.",
                "correlated_confirmation": "RSP/SPY breadth, 75/25 PMI New Orders, & CFTC 4W Positioning Unwinds.",
                "causation_channel": "Macro Rates/Dollar Shocks -> Carry & Credit Tightening -> Commodity & Equity Catch-Up (T+10–45d lag).",
                "actionable_setup": f"{trade_queue[0]['trade_title']} | Follow-through focus: {', '.join(sp.get('top_net_receivers') or ['SPY', 'EEM'])}.",
            },
        }

        return {
            "cascade_composite_score": cascade_composite,
            "leading_minus_tape_spread": leading_minus_tape,
            "causal_signal": causal_signal,
            "stages": stages_6,
            "waterfall_6_stage": waterfall_6_stage,
            "master_trade_advisor_queue": trade_queue,
            "advisor_block": advisor,
        }


async def refresh_cross_asset_alpha_async(force: bool = True) -> Dict[str, Any]:
    lock = _get_async_lock()
    async with lock:
        return await asyncio.to_thread(CrossAssetAlphaEngine.build_payload, force, force)
