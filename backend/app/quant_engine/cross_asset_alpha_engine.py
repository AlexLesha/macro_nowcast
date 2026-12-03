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
    from app.models.db_models import OptionsDualClockCache, OptionsVolHistory
    from app.quant_engine.benchmark_etf_cache import BenchmarkETFCacheManager
except ImportError:
    from backend.app.db import SessionLocal
    from backend.app.db.stock_compressed_store import StockCompressedStore
    from backend.app.models.db_models import OptionsDualClockCache, OptionsVolHistory
    from backend.app.quant_engine.benchmark_etf_cache import BenchmarkETFCacheManager

logger = logging.getLogger("macropulse.cross_asset_alpha")

TIER0_ARCHIVE_KEY = "cross_asset_corr_archive_2010_2025_v1"
TIER1_PRIORS_KEY = "cross_asset_monthly_priors_v1"
TIER2_DAILY_KEY = "cross_asset_leading_daily_v1"
TIER3_MASTER_KEY = "cross_asset_alpha_master_v1"

TIER0_TTL_SEC = 315_360_000  # 10 years (immutable 2010-2025 archive)
TIER1_TTL_SEC = 2_592_000    # 30 days (monthly priors)
TIER2_TTL_SEC = 21_600       # 6 hours (7-ticker daily strip)
TIER3_TTL_SEC = 7_200        # 2 hours (synthesized master)
MEM_TTL_SEC = 300.0          # 5 minutes hot RAM cache

ARCHIVE_TICKERS = ["SPY", "TLT", "GLD", "UUP", "HYG", "IEF", "EEM"]
LEADING_ONLY_TICKERS = ["HYG", "LQD", "AUDJPY=X", "USDJPY=X", "CPER", "RSP", "EEM"]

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
    if isinstance(obj, float):
        return 0.0 if (math.isnan(obj) or math.isinf(obj)) else obj
    if isinstance(obj, (np.floating,)):
        v = float(obj)
        return 0.0 if (math.isnan(v) or math.isinf(v)) else v
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, dict):
        return {k: _sanitize_obj(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_obj(x) for x in obj]
    return obj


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
            ctx["vrp_suite_signals"] = (suite.get("trade_radar") or suite.get("vrp_harvest_candidates") or [])[:5]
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
            if isinstance(db_payload, dict) and db_payload.get("scorecard_1_stock_bond_hedge_matrix"):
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
        has_valid_hist = (not lead_df.empty) and len(lead_df) >= 120

        need_download = (not has_valid_hist) or force_refresh or (TIER2_DAILY_KEY not in cached_batch)
        if need_download:
            fetch_period = "5d" if has_valid_hist else "2y"
            logger.info(f"[CrossAssetAlpha] Downloading Tier 2 leading strip (period={fetch_period})...")
            try:
                raw = yf.download(
                    LEADING_ONLY_TICKERS,
                    period=fetch_period,
                    interval="1d",
                    progress=False,
                    auto_adjust=True,
                )
                new_df = _extract_close_frame(raw, LEADING_ONLY_TICKERS)
                if not new_df.empty:
                    if has_valid_hist:
                        # Keep settled past closes immutable in lead_df; append new sessions cleanly
                        lead_df = lead_df.combine_first(new_df).sort_index().tail(520)
                    else:
                        lead_df = new_df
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
        precomputed_gms: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Builds full 5-scorecard Cross-Asset Leading Alpha & Hedging Efficiency payload."""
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

            # 1. Batch-load Tier 0, Tier 1, Tier 2 from Postgres in a single query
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
            daily_df = cls._ensure_tier2_daily(cached_batch, force_refresh=force_refresh)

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

            # 3. Compute the 5 Institutional Scorecards
            sc1 = cls._build_scorecard_1_stock_bond_matrix(daily_df, archive_df, priors, gms)
            sc2 = cls._build_scorecard_2_leading_canaries(daily_df, gms)
            sc3 = cls._build_scorecard_3_synthetic_fci(daily_df, sc2, gms)
            sc4 = cls._build_scorecard_4_options_hedging_efficiency(sc1, sc3, opt_ctx, gms)
            sc5 = cls._build_scorecard_5_transmission_cascade(sc1, sc2, sc3, sc4, opt_ctx, gms)

            reg = gms.get("regime") or {}
            liq = gms.get("liquidity") or {}
            elapsed = round(time.perf_counter() - t0, 2)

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
                    "tier2_ttl_note": "6H Leading Strip + 12H Benchmark ETFs",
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

        # Cyclical vs Defensive sector ratio
        if not daily_df.empty and all(c in daily_df.columns for c in ("XLI", "XLF", "XLK", "XLU", "XLP", "XLV")):
            cyc = (daily_df["XLI"] + daily_df["XLF"] + daily_df["XLK"]) / 3.0
            defn = (daily_df["XLU"] + daily_df["XLP"] + daily_df["XLV"]) / 3.0
            cd_ratio = (cyc / defn.replace(0, np.nan)).dropna()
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
    def _build_scorecard_5_transmission_cascade(
        cls,
        sc1: Dict[str, Any],
        sc2: Dict[str, Any],
        sc3: Dict[str, Any],
        sc4: Dict[str, Any],
        opt_ctx: Dict[str, Any],
        gms: Dict[str, Any],
    ) -> Dict[str, Any]:
        """4-Stage Macro Transmission Cascade wiring Plumbing -> Credit/Vol -> Leading Econ -> Equity Tape."""
        liq = gms.get("liquidity") or {}
        vol = gms.get("volatility_and_plumbing") or {}
        reg = gms.get("regime") or {}
        labor_pmi = gms.get("labor_and_pmi") or {}
        vp = gms.get("variant_perception") or {}

        net_liq_4w = float(liq.get("monthly_roc_bn", 0.0) or 0.0)
        reserves = float(liq.get("bank_reserves_bn", 3200.0) or 3200.0)
        move_idx = float(vol.get("move_index", 95.0) or 95.0)
        aud_jpy_21 = next((c["roc_21d_pct"] for c in sc2.get("canaries", []) if "AUD/JPY" in c["name"]), 0.0)
        s1_score = round(float(np.clip(50.0 + net_liq_4w / 10.0 + (reserves - 3050.0) * 0.04 + (98.0 - move_idx) * 0.5 + aud_jpy_21 * 2.5, 10.0, 95.0)), 1)

        hyg_ief_z = next((c["z_score_252d"] for c in sc2.get("canaries", []) if "HYG" in c["name"]), 0.0)
        term_slope = float((sc4.get("vol_snapshot") or {}).get("term_slope_30_93", 0.90))
        gex_regime = str((sc4.get("vol_snapshot") or {}).get("gex_regime", "POSITIVE_GAMMA_CUSHION"))
        s2_score = round(float(np.clip(55.0 + hyg_ief_z * 14.0 + (0.95 - term_slope) * 90.0 + (8.0 if "POSITIVE" in gex_regime else -10.0), 10.0, 95.0)), 1)

        pmi_comp = float(labor_pmi.get("composite_pmi_75_25", 51.0) or 51.0)
        vp_score = float(vp.get("macro_risk_score", 50.0) or 50.0)
        fci_val = float(sc3.get("fci_score_0_100", 50.0))
        s3_score = round(float(np.clip(0.35 * ((pmi_comp - 45.0) * 8.0) + 0.35 * vp_score + 0.30 * fci_val, 10.0, 95.0)), 1)

        rsp_spy_21 = next((c["roc_21d_pct"] for c in sc2.get("canaries", []) if "RSP" in c["name"]), 0.0)
        throttle = float(reg.get("macro_throttle_pct", 50.0) or 50.0)
        s4_score = round(float(np.clip(0.55 * throttle + 0.45 * (50.0 + rsp_spy_21 * 6.0), 10.0, 95.0)), 1)

        def _stage_status(sc: float) -> str:
            if sc >= 62.0:
                return "BULLISH_LEADING"
            if sc <= 40.0:
                return "STRESS_WARNING"
            if sc < 50.0:
                return "CAUTIOUS_LEADING"
            return "NEUTRAL_MIXED"

        stages = [
            {
                "stage_num": 1,
                "title": "Stage 1: Liquidity Plumbing & FX Carry",
                "status": _stage_status(s1_score),
                "score_0_100": s1_score,
                "key_metrics": [
                    f"Net Liq 4W: {net_liq_4w:+.1f}B",
                    f"Reserves: ${reserves:,.0f}B",
                    f"MOVE: {move_idx:.1f}",
                    f"AUD/JPY 21D: {aud_jpy_21:+.2f}%",
                ],
                "transmission_note": "Wholesale dollar & yen funding sets global risk capacity before credit or equities react.",
            },
            {
                "stage_num": 2,
                "title": "Stage 2: Credit & Volatility Surface",
                "status": _stage_status(s2_score),
                "score_0_100": s2_score,
                "key_metrics": [
                    f"HYG/IEF Z: {hyg_ief_z:+.2f}σ",
                    f"VIX/VIX3M: {term_slope:.3f}",
                    f"VRP Z: {(sc4.get('vol_snapshot') or {}).get('vrp_z_252d', 0.0):+.2f}σ",
                    f"Dealer: {'Pos GEX' if 'POSITIVE' in gex_regime else 'Neg GEX'}",
                ],
                "transmission_note": "Dealer gamma & credit spreads translate plumbing shifts into realized market volatility.",
            },
            {
                "stage_num": 3,
                "title": "Stage 3: Leading Real Economy & FCI",
                "status": _stage_status(s3_score),
                "score_0_100": s3_score,
                "key_metrics": [
                    f"75/25 PMI: {pmi_comp:.1f}",
                    f"VP Risk: {vp_score:.0f}/100",
                    f"Leading FCI: {fci_val:.1f}/100",
                    f"Quad: {reg.get('hedgeye_monthly_quad', 'QUAD_2')}",
                ],
                "transmission_note": "75/25 Services PMI, Labor Quits/V/U, and FCI capture forward corporate pricing & earnings momentum.",
            },
            {
                "stage_num": 4,
                "title": "Stage 4: Equity Tape & Asset Allocation",
                "status": _stage_status(s4_score),
                "score_0_100": s4_score,
                "key_metrics": [
                    f"GRID: {reg.get('active_regime_label', 'REFLATION')}",
                    f"Throttle: {throttle:.0f}%",
                    f"RSP/SPY 21D: {rsp_spy_21:+.2f}%",
                    f"SPY 21D: {sc2.get('spy_21d_roc_pct', 0.0):+.2f}%",
                ],
                "transmission_note": "Final price confirmation; narrow SPY gains without Stage 1–3 support indicate distribution.",
            },
        ]

        cascade_composite = round(0.30 * s1_score + 0.25 * s2_score + 0.25 * s3_score + 0.20 * s4_score, 1)
        leading_minus_tape = round(((s1_score + s2_score) / 2.0) - s4_score, 1)

        if leading_minus_tape >= 8.0:
            causal_signal = f"POSITIVE LEAD (+{leading_minus_tape:.1f} pts): Plumbing & credit lead equities higher — accumulate cyclical dips."
        elif leading_minus_tape <= -8.0:
            causal_signal = f"NEGATIVE LEAD ({leading_minus_tape:.1f} pts): Plumbing/credit deteriorating faster than SPY tape — hedge upside rallies."
        else:
            causal_signal = "SYNCHRONIZED TRANSMISSION: Leading plumbing/credit and equity tape are aligned."

        trade_queue = [
            {
                "role": "PRIMARY DIRECTIONAL EXPRESSION",
                "trade_title": (
                    f"{reg.get('active_regime_label', 'REFLATION')} Barbell: Cyclicals/Hard Assets ($XLI / $GLD / $COPX)"
                    if cascade_composite >= 55.0
                    else "Capital Preservation Barbell: High-FCF Quality ($QUAL) + Gold ($GLD) + $USFR"
                ),
                "direction": "BULLISH RISK-ON" if cascade_composite >= 55.0 else "DEFENSIVE / SELECTIVE",
                "causal_driver": f"Composite Transmission {cascade_composite:.1f}/100 | Leading FCI {fci_val:.1f}/100 | Net Liq 4W {net_liq_4w:+.1f}B.",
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
                "role": "CONFIRMATION TRIGGER TO WATCH NEXT",
                "trade_title": "Stage 1 -> Stage 2 Breakout / Breakdown Watch",
                "direction": "CAUSATION CATALYST",
                "causal_driver": f"Stage 1 Plumbing ({s1_score:.0f}) + Stage 2 Credit/Vol ({s2_score:.0f}) vs Stage 4 Tape ({s4_score:.0f}).",
                "confirming_asset": "AUD/JPY Carry & Regional Banks ($KRE) vs Consumer Staples ($XLP).",
                "invalidation": "Reserves dropping < $3.0T LCLoR or SOFR-IORB spiking > +5 bps.",
                "horizon": "1–4 Weeks",
            },
        ]

        advisor = {
            "plain_english_summary": (
                "Connects the entire causal chain left-to-right: Fed plumbing and FX carry move first -> credit spreads and dealer options react second -> Services PMI and FCI move third -> S&P 500 equity prices confirm last."
            ),
            "what_changes_mean": (
                "When Stages 1–2 rise ahead of Stage 4 -> Pullbacks are buying opportunities because liquidity is expanding upstream. "
                "When Stages 1–2 drop while Stage 4 is high -> Equities are running on fumes and vulnerable to air-pockets."
            ),
            "actionable_verdict": (
                f"Transmission Cascade Composite: {cascade_composite:.1f}/100. {causal_signal}"
            ),
            "next_trade_advisor": {
                "look_next": "Stage 1 AUD/JPY & MOVE + Stage 2 HYG/IEF for early inflection before Stage 4 SPY reacts.",
                "correlated_confirmation": "RSP/SPY breadth & 75/25 Services PMI New Orders.",
                "causation_channel": "Liquidity Reserves -> Dealer Vol/Credit -> FCI & PMI -> Broad Equity Multiple Expansion/Compression.",
                "actionable_setup": f"{trade_queue[0]['trade_title']} hedged with {sc4.get('top_recommended_hedge', 'Put Spread')}.",
            },
        }

        return {
            "cascade_composite_score": cascade_composite,
            "leading_minus_tape_spread": leading_minus_tape,
            "causal_signal": causal_signal,
            "stages": stages,
            "master_trade_advisor_queue": trade_queue,
            "advisor_block": advisor,
        }


async def refresh_cross_asset_alpha_async(force: bool = True) -> Dict[str, Any]:
    lock = _get_async_lock()
    async with lock:
        return await asyncio.to_thread(CrossAssetAlphaEngine.build_payload, force)
