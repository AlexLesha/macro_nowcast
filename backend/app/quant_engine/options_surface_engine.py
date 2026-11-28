"""
backend/app/quant_engine/options_surface_engine.py
==================================================
Institutional Dynamic Options & Volatility Surface Engine (5 Core Modules + Predictive Horizon Suite):
1. Dealer Gamma Exposure (GEX), 0DTE/Weekly Heat, Expiry Concentration, Vanna/Charm & KSPY Collar Router
2. Implied/Realized Correlation (^COR1M), 11-Sector Sharpe Dispersion & Pod-Shop De-Grossing Monitor
3. Cross-Asset Volatility Co-Signer (^MOVE Bond Vol vs ^VIX Equity Vol & VVIX/VIX)
4. Volatility Term-Structure (^VIX9D / ^VIX / ^VIX3M), CBOE SKEW/VIX Tail Risk & VRP Carry Harvest
5. Cross-Asset Options Flow & 3Fourteen Leveraged Inverse-ETF Capitulation Scanner
6. 2W / 4W / 13W Multi-Horizon Predictive Summary, Next-Expiry Event Weight & Vol-Control / Confluence Frameworks

4-Tier Postgres DB Persistence (Zero In-Memory Bloat):
- Tier 0 (Permanent, 10Y TTL): options_vol_archive_2010_2025_v1 (Immutable 2010-2025 SPY/^VIX/^VIX3M/^SKEW/^MOVE/^VVIX)
- Tier 1 (Monthly, 30D TTL):   options_structural_priors_monthly_v1 (15Y 2W/4W/13W conditional base rates & quantiles)
- Tier 2 (Daily, 6H TTL):      options_vol_daily_bundle_v1 (Vol & leveraged ETF closes merged with BenchmarkETFCacheManager)
- Tier 3 (Session, 2H TTL):    options_lab_{TICKER} (+ 5-min in-process hot cache)
"""

import calendar
import math
import time
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import yfinance as yf
from scipy.stats import norm

try:
    from backend.app.config import fetch_ohlcv_Slot_with_failover
    from backend.app.db.stock_compressed_store import StockCompressedStore
    from backend.app.quant_engine.benchmark_etf_cache import BenchmarkETFCacheManager
except ImportError:
    from app.config import fetch_ohlcv_Slot_with_failover
    from app.db.stock_compressed_store import StockCompressedStore
    from app.quant_engine.benchmark_etf_cache import BenchmarkETFCacheManager

logger = logging.getLogger("macropulse.options_surface_engine")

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

# 4-Tier Postgres Cache Keys & Cadences
_KEY_VOL_ARCHIVE = "options_vol_archive_2010_2025_v1"          # Tier 0: Permanent (10Y)
_KEY_STRUCTURAL_PRIORS = "options_structural_priors_monthly_v1"  # Tier 1: Monthly (30d)
_KEY_VOL_DAILY = "options_vol_daily_bundle_v1"                   # Tier 2: Daily (6h)

_TTL_ARCHIVE = 10 * 365 * 86400
_TTL_PRIORS = 30 * 86400
_TTL_DAILY = 6 * 3600
_TTL_DASHBOARD_DB = 2 * 3600  # 2h DB cache for Tier 3 per-ticker snapshot

_IN_MEMORY_OPTIONS_CACHE: Dict[str, Dict[str, Any]] = {}
MEMORY_CACHE_TTL: float = 300.0  # 5 minutes in-memory TTL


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
    """Computes all Options & Volatility Surface modules + 2W/4W/13W predictions with 4-tier DB caching."""

    # =========================================================================
    # BLACK-SCHOLES-MERTON EXACT GREEKS (DELTA, GAMMA, VANNA, CHARM)
    # =========================================================================
    @staticmethod
    def _bsm_greeks(
        S: float,
        K: np.ndarray,
        T: float,
        r: float,
        sigma: np.ndarray,
        is_call: bool = True
    ) -> Dict[str, np.ndarray]:
        """Vectorized Black-Scholes-Merton Delta, Gamma, Vanna, and Charm."""
        T_safe = max(T, 1.0 / 365.0)
        sig_safe = np.clip(sigma, 0.05, 3.0)
        K_safe = np.maximum(K, 0.01)

        sqrt_T = np.sqrt(T_safe)
        d1 = (np.log(S / K_safe) + (r + 0.5 * sig_safe ** 2) * T_safe) / (sig_safe * sqrt_T)
        d2 = d1 - sig_safe * sqrt_T
        pdf_d1 = norm.pdf(d1)

        gamma = pdf_d1 / (S * sig_safe * sqrt_T)
        vanna = -pdf_d1 * (d2 / sig_safe)
        charm = -pdf_d1 * ((2.0 * r * T_safe - d2 * sig_safe * sqrt_T) / (2.0 * T_safe * sig_safe * sqrt_T))

        if is_call:
            delta = norm.cdf(d1)
        else:
            delta = norm.cdf(d1) - 1.0

        return {"delta": delta, "gamma": gamma, "vanna": vanna, "charm": charm}

    # =========================================================================
    # TIER 0 / TIER 1 / TIER 2 POSTGRES DB ARCHIVE & PRIORS HELPERS
    # =========================================================================
    @classmethod
    def _load_or_seed_archive(cls, prefetched_db: Dict[str, Any]) -> Tuple[pd.DataFrame, str]:
        """Tier 0: Immutable 2010-2025 daily archive for SPY, ^VIX, ^VIX3M, ^SKEW, ^MOVE, ^VVIX."""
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
                    vals = [
                        round(float(v), 4) if (pd.notna(v) and not math.isnan(float(v)) and not math.isinf(float(v))) else None
                        for v in df_arch[col].values
                    ]
                    series_dict[str(col)] = vals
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
        """
        Tier 2: Merges BenchmarkETFCacheManager (26 ETFs) with 6h DB-cached Vol & Leveraged ETF strip.
        Eliminates redundant Yahoo calls across page loads and cross-asset volatility requests.
        """
        bench_df = BenchmarkETFCacheManager.get_benchmark_closes()
        bench_df = _strip_tz(bench_df) if isinstance(bench_df, pd.DataFrame) else pd.DataFrame()

        cached = None if force_refresh else prefetched_db.get(_KEY_VOL_DAILY)
        vol_close = pd.DataFrame()
        vol_volume = pd.DataFrame()
        tier_status = "db_6h"

        if isinstance(cached, dict) and cached.get("dates") and cached.get("close"):
            try:
                idx = pd.to_datetime(cached["dates"])
                vol_close = pd.DataFrame(cached["close"], index=idx).sort_index()
                vol_volume = pd.DataFrame(cached.get("volume") or {}, index=idx).sort_index()
            except Exception:
                vol_close = pd.DataFrame()

        need_custom_tk = (
            clean_tk not in bench_df.columns
            and clean_tk not in vol_close.columns
            and clean_tk not in {x["ticker"] for x in FLOW_SCAN_ETFS}
        )

        if vol_close.empty or need_custom_tk:
            req_list = list(set(VOL_AND_LEVERED_TICKERS + ([clean_tk] if need_custom_tk else [])))
            c_new, v_new = fetch_ohlcv_Slot_with_failover(req_list, period="1y")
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

        # Merge benchmark closes (sectors + SPY/QQQ/IWM/TLT/GLD/USO) + vol/levered strip
        if not bench_df.empty and not vol_close.empty:
            merged_close = bench_df.combine_first(vol_close)
        elif not vol_close.empty:
            merged_close = vol_close
        else:
            merged_close = bench_df

        # Fetch volume for Benchmark ETFs if needed for 5D RVOL in Module 5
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
        """
        Tier 1 (30-Day DB Cache): Empirical 15-Year 2W (10D), 4W (21D), and 13W (63D)
        conditional forward SPY return tables & long-run vol quantiles.
        """
        if not force_slow:
            cached = prefetched_db.get(_KEY_STRUCTURAL_PRIORS)
            if isinstance(cached, dict) and cached.get("conditional_returns") and cached.get("quantiles"):
                return cached, "db_30d"

        # Stitch Tier 0 archive with recent closes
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

        # Historical Pre-OpEx Pin vs Post-OpEx Window of Weakness (10D forward SPY)
        is_wow = []
        is_pre_pin = []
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

        wow_s = pd.Series(is_wow, index=df.index)
        pin_s = pd.Series(is_pre_pin, index=df.index)
        opex_stats = {
            "pre_opex_10d": _bucket_stats(pin_s).get("2W", {}),
            "post_opex_wow_10d": _bucket_stats(wow_s).get("2W", {}),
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
        except Exception as e:
            logger.debug(f"[OptionsEngine] Tier 1 priors DB save notice: {e}")

        return priors, "recomputed_30d_db"

    # =========================================================================
    # MODULE 1: DEALER GEX, EXPIRY CONCENTRATION, VANNA/CHARM & KSPY COLLAR
    # =========================================================================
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
        tk_obj = yf.Ticker(clean_tk)

        expirations: List[str] = []
        try:
            expirations = list(tk_obj.options or [])
        except Exception:
            expirations = []

        now_dt = datetime.now(timezone.utc).date()
        strike_gex: Dict[float, float] = {}
        total_call_gex_bn = 0.0
        total_put_gex_bn = 0.0
        total_vanna_notional_mn = 0.0
        total_charm_notional_mn = 0.0

        near_term_vol = 0.0
        total_chain_vol = 0.0
        atm_iv_9d_pct: Optional[float] = None
        atm_iv_30d_pct = round(rv_21d_pct * 1.12, 2)
        atm_iv_60d_pct: Optional[float] = None
        best_9_dist = 999
        best_30_dist = 999
        best_60_dist = 999
        skew_25d_pct = 4.2

        exp_rows: List[Dict[str, Any]] = []

        # Include nearest weekly chains + next monthly 3rd-Friday OpEx + ~45-60D anchor
        next_opex_dt = _third_friday(now_dt.year, now_dt.month)
        if next_opex_dt < now_dt:
            nm = 1 if now_dt.month == 12 else now_dt.month + 1
            ny = now_dt.year + 1 if now_dt.month == 12 else now_dt.year
            next_opex_dt = _third_friday(ny, nm)
        next_opex_str = next_opex_dt.isoformat()

        selected_exps: List[str] = list(expirations[:5])
        if next_opex_str in expirations and next_opex_str not in selected_exps:
            selected_exps.append(next_opex_str)
        # Ensure we also grab a ~45-60D expiry if available for 13W cone calibration
        for exp_s in expirations:
            try:
                ed = datetime.strptime(exp_s, "%Y-%m-%d").date()
                dte = (ed - now_dt).days
                if 42 <= dte <= 70 and exp_s not in selected_exps:
                    selected_exps.append(exp_s)
                    break
            except Exception:
                continue

        for exp_str in selected_exps:
            try:
                exp_date = datetime.strptime(exp_str, "%Y-%m-%d").date()
                days_to_exp = max(1, (exp_date - now_dt).days)
                if days_to_exp > 75:
                    continue
                T_yr = days_to_exp / 365.0

                chain = tk_obj.option_chain(exp_str)
                calls = chain.calls.dropna(subset=["strike"]) if chain.calls is not None else pd.DataFrame()
                puts = chain.puts.dropna(subset=["strike"]) if chain.puts is not None else pd.DataFrame()

                calls = calls[(calls["strike"] >= spot_price * 0.80) & (calls["strike"] <= spot_price * 1.20)]
                puts = puts[(puts["strike"] >= spot_price * 0.80) & (puts["strike"] <= spot_price * 1.20)]

                exp_c_gex = 0.0
                exp_p_gex = 0.0
                exp_oi = 0.0
                exp_vol = 0.0

                if not calls.empty:
                    c_k = calls["strike"].to_numpy(dtype=float)
                    c_oi = calls["openInterest"].fillna(0).to_numpy(dtype=float)
                    c_vol = calls["volume"].fillna(0).to_numpy(dtype=float)
                    c_iv = np.where(calls["impliedVolatility"].fillna(0).to_numpy(dtype=float) > 0.01,
                                    calls["impliedVolatility"].fillna(rv_21d_pct / 100.0).to_numpy(dtype=float),
                                    rv_21d_pct / 100.0)
                    c_greeks = cls._bsm_greeks(spot_price, c_k, T_yr, sofr_rate, c_iv, is_call=True)

                    c_gex_arr = (c_oi * c_greeks["gamma"] * 100.0 * (spot_price ** 2) * 0.01) / 1e9
                    exp_c_gex = float(np.nansum(c_gex_arr))
                    total_call_gex_bn += exp_c_gex
                    total_vanna_notional_mn += float(np.nansum(c_oi * c_greeks["vanna"] * 100.0 * spot_price)) / 1e6
                    total_charm_notional_mn += float(np.nansum(c_oi * c_greeks["charm"] * 100.0 * spot_price)) / 1e6

                    for k_val, g_val in zip(c_k, c_gex_arr):
                        strike_gex[float(k_val)] = strike_gex.get(float(k_val), 0.0) + float(g_val)

                    vol_sum = float(np.nansum(c_vol))
                    exp_vol += vol_sum
                    exp_oi += float(np.nansum(c_oi))
                    total_chain_vol += vol_sum
                    if days_to_exp <= 7:
                        near_term_vol += vol_sum

                if not puts.empty:
                    p_k = puts["strike"].to_numpy(dtype=float)
                    p_oi = puts["openInterest"].fillna(0).to_numpy(dtype=float)
                    p_vol = puts["volume"].fillna(0).to_numpy(dtype=float)
                    p_iv = np.where(puts["impliedVolatility"].fillna(0).to_numpy(dtype=float) > 0.01,
                                    puts["impliedVolatility"].fillna(rv_21d_pct / 100.0).to_numpy(dtype=float),
                                    rv_21d_pct / 100.0)
                    p_greeks = cls._bsm_greeks(spot_price, p_k, T_yr, sofr_rate, p_iv, is_call=False)

                    p_gex_arr = (p_oi * p_greeks["gamma"] * 100.0 * (spot_price ** 2) * 0.01) / 1e9
                    exp_p_gex = float(np.nansum(p_gex_arr))
                    total_put_gex_bn += exp_p_gex
                    total_vanna_notional_mn -= float(np.nansum(p_oi * p_greeks["vanna"] * 100.0 * spot_price)) / 1e6
                    total_charm_notional_mn -= float(np.nansum(p_oi * p_greeks["charm"] * 100.0 * spot_price)) / 1e6

                    for k_val, g_val in zip(p_k, p_gex_arr):
                        strike_gex[float(k_val)] = strike_gex.get(float(k_val), 0.0) - float(g_val)

                    vol_sum_p = float(np.nansum(p_vol))
                    exp_vol += vol_sum_p
                    exp_oi += float(np.nansum(p_oi))
                    total_chain_vol += vol_sum_p
                    if days_to_exp <= 7:
                        near_term_vol += vol_sum_p

                is_m_opex = (exp_date == _third_friday(exp_date.year, exp_date.month))
                exp_rows.append({
                    "expiration": exp_str,
                    "days_to_expiry": days_to_exp,
                    "is_monthly_opex": is_m_opex,
                    "is_quarterly_opex": is_m_opex and exp_date.month in (3, 6, 9, 12),
                    "net_gex_bn": round(exp_c_gex - exp_p_gex, 4),
                    "abs_gex_bn": round(exp_c_gex + exp_p_gex, 4),
                    "total_oi": int(exp_oi),
                    "total_vol": int(exp_vol),
                })

                # Multi-horizon ATM IV & 25-Delta Skew calibration
                if not calls.empty and not puts.empty:
                    atm_c_idx = (calls["strike"] - spot_price).abs().idxmin()
                    atm_p_idx = (puts["strike"] - spot_price).abs().idxmin()
                    c_atm = float(calls.loc[atm_c_idx, "impliedVolatility"] or 0.0) * 100.0
                    p_atm = float(puts.loc[atm_p_idx, "impliedVolatility"] or 0.0) * 100.0
                    valid_ivs = [v for v in (c_atm, p_atm) if 5.0 < v < 220.0]
                    if valid_ivs:
                        mid_iv = round(sum(valid_ivs) / len(valid_ivs), 2)
                        if abs(days_to_exp - 9) < best_9_dist and days_to_exp <= 16:
                            atm_iv_9d_pct = mid_iv
                            best_9_dist = abs(days_to_exp - 9)
                        d30 = abs(days_to_exp - 30) + (0 if 14 <= days_to_exp <= 45 else 100)
                        if d30 < best_30_dist:
                            atm_iv_30d_pct = mid_iv
                            best_30_dist = d30
                        if abs(days_to_exp - 60) < best_60_dist and days_to_exp >= 40:
                            atm_iv_60d_pct = mid_iv
                            best_60_dist = abs(days_to_exp - 60)

                    if 14 <= days_to_exp <= 45:
                        otm_put_idx = (puts["strike"] - spot_price * 0.95).abs().idxmin()
                        otm_call_idx = (calls["strike"] - spot_price * 1.05).abs().idxmin()
                        iv_p25 = float(puts.loc[otm_put_idx, "impliedVolatility"] or 0.0) * 100.0
                        iv_c25 = float(calls.loc[otm_call_idx, "impliedVolatility"] or 0.0) * 100.0
                        if iv_p25 > 1.0 and iv_c25 > 1.0:
                            skew_25d_pct = round(iv_p25 - iv_c25, 2)
            except Exception:
                continue

        # Share of Expiring GEX / OI across scanned chains
        tot_abs_gex = max(1e-6, sum(r["abs_gex_bn"] for r in exp_rows))
        tot_exp_oi = max(1, sum(r["total_oi"] for r in exp_rows))
        for r in exp_rows:
            r["share_of_total_abs_gex_pct"] = round((r["abs_gex_bn"] / tot_abs_gex) * 100.0, 1)
            r["share_of_total_oi_pct"] = round((r["total_oi"] / tot_exp_oi) * 100.0, 1)
        exp_rows.sort(key=lambda x: x["days_to_expiry"])

        nearest_exp = exp_rows[0] if exp_rows else {}
        monthly_opex_row = next((r for r in exp_rows if r["is_monthly_opex"]), None) or (
            exp_rows[-1] if exp_rows else {}
        )

        # Database Fallback Check if live option chain was closed/unavailable
        if not strike_gex:
            try:
                db_snap = StockCompressedStore.get_latest_options_microstructure(clean_tk)
            except Exception:
                db_snap = None

            if db_snap:
                net_gex_bn = round(float(db_snap.get("total_gex", 450.0)) / 1000.0, 3)
                gamma_flip = float(db_snap.get("gamma_flip_level", round(spot_price * 0.985, 2)))
                call_wall = float(db_snap.get("call_wall", round(prob_high, 0)))
                put_wall = float(db_snap.get("put_wall", round(prob_low, 0)))
                skew_25d_pct = float(db_snap.get("skew_25d", 4.1))
                heat_0dte_pct = round(float(db_snap.get("zero_dte_heat_ratio", 0.44)) * 100.0, 1)
            else:
                call_wall = round(prob_high, 0)
                put_wall = round(prob_low, 0)
                gamma_flip = round(spot_price * 0.985, 2)
                net_gex_bn = round(0.45 if spot_price >= gamma_flip else -0.35, 2)
                heat_0dte_pct = 44.5

            top_strikes = [
                {"strike": put_wall, "net_gex_bn": -0.62, "role": "PUT WALL (Structural Support / Trap)"},
                {"strike": gamma_flip, "net_gex_bn": 0.0, "role": "GAMMA FLIP PIVOT"},
                {"strike": round(spot_price, 0), "net_gex_bn": 0.28, "role": "SPOT PIN (Mean-Reverting)"},
                {"strike": call_wall, "net_gex_bn": 0.84, "role": "CALL WALL (Magnetic Resistance)"},
            ]
        else:
            net_gex_bn = round(total_call_gex_bn - total_put_gex_bn, 3)
            pos_strikes = {k: v for k, v in strike_gex.items() if v > 0}
            neg_strikes = {k: v for k, v in strike_gex.items() if v < 0}
            call_wall = max(pos_strikes, key=pos_strikes.get) if pos_strikes else round(prob_high, 2)
            put_wall = min(neg_strikes, key=neg_strikes.get) if neg_strikes else round(prob_low, 2)

            sorted_k = sorted(strike_gex.keys())
            gamma_flip = round(0.5 * (call_wall + put_wall), 2)
            for idx in range(len(sorted_k) - 1):
                k1, k2 = sorted_k[idx], sorted_k[idx + 1]
                g1, g2 = strike_gex[k1], strike_gex[k2]
                if (g1 <= 0 <= g2 or g2 <= 0 <= g1) and (spot_price * 0.90 <= k1 <= spot_price * 1.10):
                    gamma_flip = round(0.5 * (k1 + k2), 2)
                    break

            heat_0dte_pct = round((near_term_vol / max(1.0, total_chain_vol)) * 100.0, 1)
            sorted_by_abs = sorted(strike_gex.items(), key=lambda x: abs(x[1]), reverse=True)[:6]
            sorted_by_abs.sort(key=lambda x: x[0])
            top_strikes = [
                {
                    "strike": round(k, 2),
                    "net_gex_bn": round(v, 3),
                    "role": (
                        "CALL WALL (Magnetic Resistance)" if k == call_wall else
                        ("PUT WALL (Structural Support / Trap)" if k == put_wall else
                         ("POSITIVE GEX PIN" if v > 0 else "NEGATIVE GEX ZONE"))
                    ),
                }
                for k, v in sorted_by_abs
            ]

        wall_span = max(0.01, call_wall - put_wall)
        wall_pos_pct = round(max(0.0, min(100.0, ((spot_price - put_wall) / wall_span) * 100.0)), 1)
        is_positive_gamma = spot_price >= gamma_flip and net_gex_bn >= 0

        try:
            today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            StockCompressedStore.save_options_microstructure(
                ticker=clean_tk,
                date_str=today_str,
                data={
                    "total_gex": net_gex_bn * 1000.0,
                    "zero_dte_heat_ratio": heat_0dte_pct / 100.0,
                    "gamma_flip_level": gamma_flip,
                    "call_wall": call_wall,
                    "put_wall": put_wall,
                    "skew_25d": skew_25d_pct,
                    "put_call_vol_ratio": round(total_put_gex_bn / max(0.01, total_call_gex_bn), 2),
                    "crowding_z": 0.0,
                },
            )
        except Exception as e:
            logger.debug(f"[OptionsEngine] options_microstructure save note: {e}")

        if not is_positive_gamma:
            signal_status = "ACTIONABLE_BEARISH"
            kspy_regime = "NEGATIVE GAMMA ACCELERATOR -> UNCAPPED LONG PUT PROTECTION"
            verdict = (
                f"ACTIONABLE BEARISH / VOLATILITY EXPANSION WARNING: ${clean_tk} (${spot_price:,.2f}) is trading BELOW its Gamma Flip "
                f"(${gamma_flip:,.2f}) with Net Dealer GEX at {net_gex_bn:+.2f}B and Near-Term 0DTE/Weekly Heat at {heat_0dte_pct}%. "
                f"Dealers are short gamma and must reflexively sell futures as price falls toward the Put Wall (${put_wall:,.2f}). "
                f"Action: Do NOT sell naked puts; switch equity overlay to uncapped 30-45D Long Put protection (or raise $USFR cash) until ${clean_tk} reclaims ${gamma_flip:,.2f}."
            )
            complement = (
                "Cross-check Module 3 (`MOVE` vs `VIX` Co-Signer) below and `/42-macro` + `/vp-radar` to confirm whether negative gamma is backed by macro bond stress."
            )
        elif wall_pos_pct >= 80.0:
            signal_status = "ACTIONABLE_BEARISH"
            kspy_regime = "TOP OF GAMMA CORRIDOR -> DEPLOY KSPY PUT-SPREAD COLLAR (CAP UPSIDE)"
            verdict = (
                f"ACTIONABLE MEAN-REVERSION CAP: ${clean_tk} (${spot_price:,.2f}) sits at {wall_pos_pct}% of its Put-to-Call Wall corridor, "
                f"pressing directly into the ${call_wall:,.2f} Call Wall (Probable Range High: ${prob_high:,.2f}). "
                f"Action: Do NOT chase breakout calls here. Harvest call skew by writing 30D OTM Calls at ${call_wall:,.2f} to fund a protective Put Spread (${round(spot_price*0.98, 0)} / ${put_wall:,.0f})."
            )
            complement = (
                "Aligns with stretched crowding setups—check `/trade-ideas` & `/vp-radar` to rotate profits from extended winners into uncrowded pivots."
            )
        elif wall_pos_pct <= 22.0:
            signal_status = "ACTIONABLE_BULLISH"
            kspy_regime = "BOTTOM OF GAMMA CORRIDOR -> UNCAP UPSIDE / SELL PUT SPREAD BELOW PUT WALL"
            verdict = (
                f"ACTIONABLE DEALER SUPPORT BOUNCE: ${clean_tk} (${spot_price:,.2f}) is testing the lower Put Wall (${put_wall:,.2f}, {wall_pos_pct}% of corridor) "
                f"while remaining in positive gamma with Vanna/Charm dealer buy-back flows (+${round(abs(total_vanna_notional_mn), 1)}M notional). "
                f"Action: Remove short call caps to capture full upside bounce toward ${round(0.5*(call_wall+put_wall), 2)}, or sell bull put spreads below ${put_wall:,.2f}."
            )
            complement = (
                "Confirm the bounce candidate on `/trade-ideas`, `/vp-radar`, and `/stock-analysis`."
            )
        else:
            signal_status = "NO_STANDALONE_ACTION"
            kspy_regime = "MID-CORRIDOR POSITIVE GAMMA PIN -> NO DIRECTIONAL INDEX EDGE"
            verdict = (
                f"NO STANDALONE DIRECTIONAL OPTIONS TRADE: ${clean_tk} (${spot_price:,.2f}) is pinned in the middle ({wall_pos_pct}%) of its "
                f"Put Wall (${put_wall:,.2f}) to Call Wall (${call_wall:,.2f}) corridor under Positive Dealer Gamma ({net_gex_bn:+.2f}B). "
                f"Dealers are mechanically selling rips and buying dips, which crushes directional index option buyers via theta decay."
            )
            complement = (
                "WHERE TO LOOK NEXT: When the broad index is pinned by positive dealer gamma, alpha shifts to single-stock & sector rotation. "
                "Look at Module 2 (Sector Dispersion) below, `/trade-ideas`, and `/vp-radar` Capital Cycle leaders."
            )

        return {
            "ticker": clean_tk,
            "spot_price": round(spot_price, 2),
            "net_gex_bn": net_gex_bn,
            "call_gex_bn": round(total_call_gex_bn, 3),
            "put_gex_bn": round(total_put_gex_bn, 3),
            "gamma_flip_price": gamma_flip,
            "call_wall_strike": call_wall,
            "put_wall_strike": put_wall,
            "wall_corridor_pos_pct": wall_pos_pct,
            "near_term_0dte_heat_pct": heat_0dte_pct,
            "vanna_notional_mn": round(total_vanna_notional_mn, 1),
            "charm_notional_mn": round(total_charm_notional_mn, 1),
            "atm_iv_9d_pct": atm_iv_9d_pct or round(atm_iv_30d_pct * 0.95, 2),
            "atm_iv_30d_pct": atm_iv_30d_pct,
            "atm_iv_60d_pct": atm_iv_60d_pct or round(atm_iv_30d_pct * 1.04, 2),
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

    # =========================================================================
    # MODULE 2: IMPLIED/REALIZED CORRELATION & 11-SECTOR SHARPE DISPERSION
    # =========================================================================
    @classmethod
    def compute_module_2_correlation_and_dispersion(cls, close_df: pd.DataFrame) -> Dict[str, Any]:
        avail_sectors = [s for s in SECTOR_ETFS if s in close_df.columns]
        rets = np.log(close_df / close_df.shift(1)).dropna(how="all")

        corr_series_list = []
        if len(avail_sectors) >= 6 and len(rets) >= 120:
            sec_rets = rets[avail_sectors].tail(252)
            for idx in range(21, len(sec_rets) + 1):
                win = sec_rets.iloc[idx - 21 : idx]
                c_mat = win.corr().to_numpy()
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
                sharpe_21d = round(ann_ret / ann_vol, 2)
                sector_sharpes.append({
                    "sector": sec,
                    "sharpe_21d": sharpe_21d,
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
            verdict = (
                f"ACTIONABLE POD-SHOP DE-GROSSING WARNING: Implied/Realized Sector Correlation is at {curr_corr}% "
                f"({corr_1y_pct}th 1Y percentile) while Sector Sharpe Dispersion is {sharpe_dispersion}. "
                f"Market-neutral multi-manager hedge funds are maximally levered in long/short dispersion; any macro catalyst will force a violent correlation spike and momentum unwind. "
                f"Action: Buy cheap 30-60D Index Put protection ($SPY / $QQQ) and trim crowded momentum ($MTUM / ${top_leader['sector']})."
            )
            complement = (
                "Cross-check `/42-macro` and `/vp-radar` (Middle Way vs. Crowded Fragile Sectors) to spot >80 crowding extremes."
            )
        elif corr_1y_pct >= 82.0 or curr_corr >= 68.0:
            signal_status = "ACTIONABLE_BULLISH"
            verdict = (
                f"ACTIONABLE CORRELATION PANIC WASHOUT: Cross-sector correlation has spiked to {curr_corr}% ({corr_1y_pct}th 1Y percentile), "
                f"meaning macro liquidation is throwing out high-quality compounders alongside junk. "
                f"Action: Stop trading narrow sector pairs; buy broad index beta ($SPY, $QQQ) to capture the correlation mean-reversion rally."
            )
            complement = (
                "Pair with Module 5 (Inverse ETF Capitulation) below and `/trade-ideas` to buy the broad washout."
            )
        elif sharpe_dispersion >= 1.15 and 22.0 < curr_corr < 58.0:
            signal_status = "ACTIONABLE_VOL_ARB"
            verdict = (
                f"ACTIONABLE SECTOR ROTATION / DISPERSION WINDOW: Correlation is moderate ({curr_corr}%) while 11-Sector Sharpe Dispersion is wide ({sharpe_dispersion}). "
                f"Top 21D Leader is ${top_leader['sector']} (Sharpe {top_leader['sharpe_21d']:+.2f}, {top_leader['ret_21d_pct']:+.1f}% 21D) vs. Laggard ${bottom_laggard['sector']} (Sharpe {bottom_laggard['sharpe_21d']:+.2f}). "
                f"Action: Favor single-sector & single-stock selection over passive index beta."
            )
            complement = (
                f"Inspect ${bottom_laggard['sector']} on `/vp-radar` Capital Cycle 3.0 and `/trade-ideas` for regime alignment."
            )
        else:
            signal_status = "NO_STANDALONE_ACTION"
            verdict = (
                f"NO STANDALONE CORRELATION OR DISPERSION TRADE: Sector correlation ({curr_corr}%, {corr_1y_pct}th pct) and 11-Sector Sharpe Dispersion ({sharpe_dispersion}) "
                f"are both sitting in neutral mid-ranges. Neither pod-shop crowding nor liquidation panic is present."
            )
            complement = (
                "WHERE TO LOOK NEXT: With no index correlation distortion, rely on `/stock-analysis`, `/vp-radar`, and `/trade-ideas` for fundamental selection."
            )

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
        }

    # =========================================================================
    # MODULE 3: CROSS-ASSET VOLATILITY CO-SIGNER (^MOVE vs ^VIX & VVIX/VIX)
    # =========================================================================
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
            verdict = (
                f"ACTIONABLE 3FOURTEEN CO-SIGNER BUY SIGNAL: Treasury Bond Volatility (^MOVE = {move_val}, {move_pct}th 1Y pct) is subdued in its lowest tier "
                f"while Equity Volatility (^VIX = {vix_val}, {vix_pct}th 1Y pct) is elevated. Historically, equity scares that are NOT confirmed by bond market volatility have high 12M win rates. "
                f"Action: Buy the equity dip ($SPY, $QQQ, $IWM) and sell inflated equity put spreads."
            )
            complement = (
                "Deploy capital into top-ranked setups on `/trade-ideas` and `/vp-radar`."
            )
        elif move_pct >= 72.0 and vix_pct <= 45.0:
            signal_status = "ACTIONABLE_BEARISH"
            cosigner_state = "BEARISH RATE-VOL DIVERGENCE (Bond Vol Surging While Equities Complacent)"
            verdict = (
                f"ACTIONABLE BOND-VOL WARNING: Treasury Volatility (^MOVE = {move_val}, {move_pct}th 1Y pct) is breaking higher while Equity Volatility "
                f"(^VIX = {vix_val}, {vix_pct}th 1Y pct) remains complacent (MOVE - VIX Z-Spread: {move_minus_vix_z:+.2f}σ). "
                f"Action: Bond plumbing stress leads equity drawdowns. Trim rate-sensitive equities, buy $IVOL (curve vol hedge), or buy cheap $SPY puts before VIX catches up to MOVE."
            )
            complement = (
                "Immediately check `/commodities-alternatives` (Cayman Basis Trade & `SOFR - IORB`) and `/liquidity-allocation` (Accord 2.0 Gauge)."
            )
        elif move_pct >= 75.0 and vix_pct >= 75.0:
            signal_status = "ACTIONABLE_BEARISH"
            cosigner_state = "SYNCHRONIZED CROSS-ASSET LIQUIDATION STRESS (Both MOVE & VIX > 75th Pct)"
            verdict = (
                f"ACTIONABLE RISK-OFF PRESERVATION: Both ^MOVE ({move_val}, {move_pct}th pct) and ^VIX ({vix_val}, {vix_pct}th pct) are in their upper stress quartiles. "
                f"Action: Respect 42 Macro KISS / liquidity throttle rules—hold elevated $USFR floating-rate cash until ^MOVE rolls over below its 21D EMA."
            )
            complement = (
                "Monitor `/liquidity-allocation` (Fed-Treasury Accord 2.0 triggers) for the policy pivot that breaks the volatility spike."
            )
        else:
            signal_status = "NO_STANDALONE_ACTION"
            cosigner_state = "NEUTRAL / CO-MOVING VOLATILITY REGIME (No Cross-Asset Mispricing)"
            verdict = (
                f"NO STANDALONE CROSS-ASSET VOLATILITY ARBITRAGE: Bond Volatility (^MOVE = {move_val}, {move_pct}th pct) and Equity Volatility "
                f"(^VIX = {vix_val}, {vix_pct}th pct | VVIX/VIX = {vvix_vix_ratio}x) are aligned (Z-Spread: {move_minus_vix_z:+.2f}σ). "
                f"Neither bond plumbing stress nor an un-co-signed equity panic is firing right now."
            )
            complement = (
                "WHERE TO LOOK NEXT: With macro rate-vs-equity volatility calm and aligned, check `/commodities-alternatives` and `/liquidity-allocation` for dynamic HRP trend weights."
            )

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

    # =========================================================================
    # MODULE 4: VOLATILITY TERM-STRUCTURE, SKEW/VIX TAIL RISK & VRP HARVEST
    # =========================================================================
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
            verdict = (
                f"ACTIONABLE VOLATILITY BACKWARDATION WASHOUT: Front-month ^VIX ({vix_spot}) has inverted above 3-Month ^VIX3M ({vix3m}, Ratio = {vix_to_vix3m}x) "
                f"with 9-Day ^VIX9D at {vix9d}. Term-structure backwardation >1.03x signals acute near-term panic hedging. "
                f"Action: Monetize (take profit on) existing long put hedges and accumulate washed-out Priority 1 pivots."
            )
            complement = (
                "Go directly to `/trade-ideas` and `/vp-radar` (Thrust / Autocorrelation capitulation) to deploy cash."
            )
        elif skew_to_vix_ratio >= 8.5 and vix_spot <= 16.5:
            signal_status = "ACTIONABLE_BEARISH"
            term_state = f"BLACK SWAN ASYMMETRY HIGH (SKEW/VIX {skew_to_vix_ratio}x -> Elevated Tail Put Demand)"
            verdict = (
                f"ACTIONABLE BLACK SWAN CRASH RISK ALERT: CBOE SKEW is elevated at {cboe_skew} while front-month VIX is dormant at {vix_spot} "
                f"(SKEW/VIX Ratio = {skew_to_vix_ratio}x, {skew_to_vix_percentile}th 15Y percentile). Institutional desks are aggressively accumulating far-OTM tail crash puts "
                f"while surface ATM volatility appears calm. "
                f"Action: Buy asymmetric 60D 10-Delta SPY Put wings or fund collars before headline volatility reprices higher."
            )
            complement = (
                "Check `/42-macro` and `/vp-radar` (LPPL Bubble Scanner) to identify fragile crowded assets."
            )
        elif (spy_skew_25d_pct <= 1.8 or cboe_skew <= 125.0) and vix_to_vix3m <= 0.89:
            signal_status = "ACTIONABLE_BEARISH"
            term_state = "COMPLACENT CONTANGO + FLAT SKEW (Cheap Downside Protection Available)"
            verdict = (
                f"ACTIONABLE CHEAP TAIL-HEDGE WINDOW: ^VIX / ^VIX3M is in deep contango ({vix_to_vix3m}x) and 25-Delta Put-Call Skew is flat ({spy_skew_25d_pct:+.2f}%). "
                f"Traders are chasing upside calls and neglecting downside protection. "
                f"Action: Buy 45-60D Put Spreads or Collars on $SPY / $QQQ while downside implied volatility is on sale."
            )
            complement = (
                "Pair with `/vp-radar` Crowded Fragile stocks to hedge extended portfolio winners."
            )
        elif vrp_spread_pts >= 5.5 and vix_to_vix3m < 1.0:
            signal_status = "ACTIONABLE_VOL_ARB"
            term_state = f"RICH VOLATILITY RISK PREMIUM (VRP +{vrp_spread_pts} pts -> Sell Overpriced Vol)"
            verdict = (
                f"ACTIONABLE VRP CARRY HARVEST: 30D Implied Volatility ({vix_spot}%) is trading +{vrp_spread_pts} vol points above 21D Realized Volatility ({spy_rv_21d_pct}%) "
                f"while the VIX curve is in contango ({vix_to_vix3m}x). "
                f"Action: Harvest rich option premium by selling cash-secured puts below structural Put Walls or writing covered calls."
            )
            complement = (
                "Check Module 6 below for live cross-ticker VRP credit spreads ranked by BSM Probability of Profit."
            )
        else:
            signal_status = "NO_STANDALONE_ACTION"
            term_state = f"NORMAL CONTANGO ({vix_to_vix3m}x) & FAIR VRP ({vrp_spread_pts:+.2f} pts)"
            verdict = (
                f"NO STANDALONE VIX TERM-STRUCTURE OR SKEW TRADE: The VIX curve is in normal contango (^VIX9D {vix9d} -> ^VIX {vix_spot} -> ^VIX3M {vix3m}, Ratio {vix_to_vix3m}x), "
                f"25Δ Put-Call Skew is {spy_skew_25d_pct:+.2f}% (CBOE SKEW {cboe_skew}, SKEW/VIX {skew_to_vix_ratio}x), and VRP is {vrp_spread_pts:+.2f} vol pts. "
                f"Options insurance is neither panic-expensive nor complacency-cheap."
            )
            complement = (
                "WHERE TO LOOK NEXT: Do not force an index volatility trade when VRP and term structure are mid-range. Express macro views via `/liquidity-allocation` and `/trade-ideas`."
            )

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

    # =========================================================================
    # MODULE 5: CROSS-ASSET OPTIONS FLOW & INVERSE-ETF CAPITULATION SCANNER
    # =========================================================================
    @classmethod
    def compute_module_5_flow_and_capitulation(cls, vol_df: pd.DataFrame, close_df: pd.DataFrame) -> Dict[str, Any]:
        inv_tks = ["SQQQ", "SOXS", "SPXS"]
        bull_tks = ["TQQQ", "SOXL", "SPXL"]
        inv_vol = 0.0
        bull_vol = 0.0

        if isinstance(vol_df, pd.DataFrame) and not vol_df.empty:
            for t in inv_tks:
                if t in vol_df.columns and not vol_df[t].dropna().empty:
                    inv_vol += float(vol_df[t].dropna().tail(5).mean())
            for t in bull_tks:
                if t in vol_df.columns and not vol_df[t].dropna().empty:
                    bull_vol += float(vol_df[t].dropna().tail(5).mean())

        inv_share_pct = round((inv_vol / max(1.0, inv_vol + bull_vol)) * 100.0, 1) if (inv_vol + bull_vol) > 0 else 31.5

        flow_rows = []
        call_anomalies = []
        put_anomalies = []

        def _fetch_single_etf_flow(item: Dict[str, str]) -> Dict[str, Any]:
            tk = item["ticker"]
            rvol_5d = 1.0
            if isinstance(vol_df, pd.DataFrame) and tk in vol_df.columns and len(vol_df[tk].dropna()) >= 21:
                v_s = vol_df[tk].dropna()
                rvol_5d = round(float(v_s.tail(5).mean()) / max(1.0, float(v_s.tail(21).mean())), 2)

            pc_vol_ratio = 0.85
            pc_oi_ratio = 0.95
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

            if pc_vol_ratio <= 0.55 and rvol_5d >= 1.15:
                flow_tag = "HEAVY CALL ACCUMULATION (Bullish Sweep)"
            elif pc_vol_ratio >= 1.35:
                flow_tag = "HEAVY PUT HEDGING (Downside Protection Bid)"
            else:
                flow_tag = "BALANCED TWO-WAY FLOW"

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
                        call_anomalies.append(f"${res['ticker']} (P/C Vol {res['put_call_vol_ratio']}x, RVOL {res['rvol_5d_vs_21d']}x)")
                    elif "HEAVY PUT" in res["flow_regime"]:
                        put_anomalies.append(f"${res['ticker']} (P/C Vol {res['put_call_vol_ratio']}x)")
                except Exception:
                    continue

        order_list = [item["ticker"] for item in FLOW_SCAN_ETFS]
        flow_rows.sort(key=lambda x: order_list.index(x["ticker"]) if x["ticker"] in order_list else 99)

        if inv_share_pct >= 48.0:
            signal_status = "ACTIONABLE_BULLISH"
            verdict = (
                f"ACTIONABLE 3FOURTEEN CAPITULATION WASHOUT: Speculative Inverse ETF Volume Share (`SQQQ+SOXS+SPXS`) has spiked to {inv_share_pct}% "
                f"(above the 48% washout threshold). Retail traders are aggressively buying leveraged short ETFs at the hole. "
                f"Action: High-conviction contrarian BUY on $QQQ, $SMH, and `/trade-ideas` pivots."
            )
            complement = (
                "Cross-check `/trade-ideas` & `/vp-radar` to buy washed-out Capital Scarce leaders."
            )
        elif inv_share_pct <= 19.0:
            signal_status = "ACTIONABLE_BEARISH"
            verdict = (
                f"ACTIONABLE LEVERAGED LONG EUPHORIA ALERT: Only {inv_share_pct}% of leveraged ETF volume is in inverse funds (>80% chasing 3x Bull ETFs `TQQQ/SOXL/SPXL`). "
                f"Action: Tighten trailing stops on high-beta momentum winners and avoid initiating new leveraged long exposure."
            )
            complement = (
                "Rotate marginal capital into uncrowded Middle Way sectors on `/vp-radar` and `/commodities-alternatives`."
            )
        elif call_anomalies:
            signal_status = "ACTIONABLE_BULLISH"
            verdict = (
                f"ACTIONABLE CROSS-ASSET CALL ACCUMULATION: While broad Inverse ETF sentiment is neutral ({inv_share_pct}%), "
                f"institutional options sweeps are aggressively bidding Calls in {', '.join(call_anomalies)}. "
                f"Action: Focus tactical long exposure on {', '.join(call_anomalies)}."
            )
            complement = (
                "Run any equity ticker from this flow anomaly list through `/stock-analysis` and `/vp-radar` Capital Cycle overlay."
            )
        else:
            signal_status = "NO_STANDALONE_ACTION"
            verdict = (
                f"NO STANDALONE SENTIMENT OR FLOW EXTREME: 3Fourteen Inverse Leveraged ETF Volume Share is {inv_share_pct}% (neutral 20%–48% band) "
                f"and cross-asset Put/Call volume ratios are balanced ({', '.join(put_anomalies) if put_anomalies else 'no extreme sweeps'}). "
                f"There is no retail capitulation washout or call-chasing bubble to fade today."
            )
            complement = (
                "WHERE TO LOOK NEXT: When options and leveraged ETF flows are balanced, price action follows macro fundamentals. "
                "Look at `/trade-ideas` (Meta-Labeled Signals), `/vp-radar`, and `/liquidity-allocation`."
            )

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

    # =========================================================================
    # MULTI-HORIZON PREDICTIVE ENGINE (2W / 4W / 13W) + NEXT EXPIRY WEIGHT
    # =========================================================================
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

        opex_gex_share = float(mod1.get("next_monthly_opex_gex_share_pct", 0.0))
        opex_oi_share = float(mod1.get("next_monthly_opex_oi_share_pct", 0.0))
        nearest_gex_share = float(mod1.get("nearest_expiry_gex_share_pct", 0.0))
        net_gex_bn = float(mod1.get("net_gex_bn", 0.0))
        gamma_flip = float(mod1.get("gamma_flip_price", spot_price))
        call_wall = float(mod1.get("call_wall_strike", spot_price * 1.03))
        put_wall = float(mod1.get("put_wall_strike", spot_price * 0.97))
        heat_0dte = float(mod1.get("near_term_0dte_heat_pct", 30.0))

        # 1. Next Expiry Predictive Weight (0-100)
        weight_score = 10.0
        reasons: List[str] = []
        if d_to_opex <= 7:
            weight_score += 30.0
            reasons.append(f"Next Monthly OpEx is only {d_to_opex}d away ({next_opex_date}) -> peak Vanna/Charm pin & unwind cliff.")
        elif is_wow:
            weight_score += 25.0
            reasons.append(f"Currently in Post-OpEx Window of Weakness (OpEx+{d_since_opex}d) -> recently expired hedges leave tape unanchored.")
        elif d_to_opex <= 14:
            weight_score += 15.0
            reasons.append(f"Monthly OpEx in {d_to_opex}d ({next_opex_date}) entering structural dealer pin ramp.")

        if opex_gex_share >= 25.0:
            weight_score += 25.0
            reasons.append(f"{opex_gex_share:.1f}% of scanned |GEX| ({opex_oi_share:.1f}% OI) rolls off on {next_opex_date}.")
        elif opex_gex_share >= 12.0 or nearest_gex_share >= 25.0:
            weight_score += 15.0
            reasons.append(f"Concentrated front-end gamma ({opex_gex_share:.1f}% Monthly OpEx / {nearest_gex_share:.1f}% front expiry {nearest_exp_date}).")

        if is_quarterly and d_to_opex <= 14:
            weight_score += 15.0
            reasons.append("Quarterly Quad-Witching amplifies institutional roll & rebalancing flows.")

        min_wall_dist = min(
            abs(spot_price - gamma_flip) / max(spot_price, 1e-6),
            abs(call_wall - spot_price) / max(spot_price, 1e-6),
            abs(spot_price - put_wall) / max(spot_price, 1e-6),
        ) * 100.0
        if min_wall_dist <= 1.5:
            weight_score += 15.0
            reasons.append(f"Spot (${spot_price:,.2f}) sits within {min_wall_dist:.1f}% of key Gamma Flip/Wall strike.")

        if heat_0dte >= 40.0 or net_gex_bn < 0:
            weight_score += 10.0
            reasons.append(f"Elevated short-dated flow ({heat_0dte:.1f}% 0DTE/7D) or negative GEX ({net_gex_bn:+.2f}B).")

        weight_score = round(min(100.0, weight_score), 1)
        weight_tier = "HIGH" if weight_score >= 65.0 else ("MODERATE" if weight_score >= 35.0 else "LOW")

        opex_stats = (priors or {}).get("opex_window_stats", {})
        pre_stat = opex_stats.get("pre_opex_10d", {})
        wow_stat = opex_stats.get("post_opex_wow_10d", {})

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
            "verdict_headline": (
                f"{weight_tier} PREDICTIVE WEIGHT ({weight_score:.0f}/100): {next_opex_date} OpEx ({d_to_opex}d)"
            ),
            "why_weight_is_this_level": " ".join(reasons) if reasons else f"Next Monthly OpEx ({next_opex_date}) sits {d_to_opex}d out with distributed gamma across strikes.",
            "pre_expiry_behavior": (
                f"Positive GEX ({net_gex_bn:+.2f}B) favors range-pinning toward ${0.5*(call_wall+put_wall):,.2f} & dip-buying into OpEx."
                if net_gex_bn >= 0 else
                f"Negative GEX ({net_gex_bn:+.2f}B) accelerates trend extension away from ${gamma_flip:,.2f} Gamma Flip into expiry."
            ),
            "post_expiry_behavior": (
                f"Once {opex_gex_share:.1f}% of monthly GEX expires on {next_opex_date}, dealer Vanna/Charm dampeners reset—exposing the tape to Net Liquidity & macro flows."
            ),
            "empirical_15y_opex_stats": {
                "pre_opex_10d_median_pct": pre_stat.get("median_ret_pct", 0.55),
                "pre_opex_10d_win_rate_pct": pre_stat.get("win_rate_pct", 60.0),
                "post_opex_wow_10d_median_pct": wow_stat.get("median_ret_pct", 0.20),
                "post_opex_wow_10d_win_rate_pct": wow_stat.get("win_rate_pct", 54.0),
            },
        }

        # 2. Supporting Frameworks (Vol-Control/CTA + Macro-Options Confluence)
        if spy_rv_21d_pct < 12.0:
            vc_state = "SYSTEMATIC_RELEVERAGE_BID"
            vc_note = f"SPY 21D RV ({spy_rv_21d_pct:.1f}%) is sub-12%, triggering mechanical daily buying from 10–15% target-vol funds & CTAs."
            vc_score = 72.0
        elif spy_rv_21d_pct < 19.0:
            vc_state = "STABLE_ALLOCATION_NEUTRAL"
            vc_note = f"SPY 21D RV ({spy_rv_21d_pct:.1f}%) sits inside neutral Vol-Control bands; systematic leverage flows are calm."
            vc_score = 54.0
        else:
            vc_state = "MECHANICAL_DELEVERAGING_SUPPLY"
            vc_note = f"SPY 21D RV ({spy_rv_21d_pct:.1f}%) > 19% threshold—Vol-Control & risk-parity mandates mechanically cut equity exposure."
            vc_score = 28.0

        gms_regime = global_state.get("regime", {})
        gms_liq = global_state.get("liquidity", {})
        gms_vp = global_state.get("variant_perception") or {}
        gms_lp = global_state.get("labor_and_pmi") or {}

        active_grid = str(gms_regime.get("active_regime_label", "REFLATION")).upper()
        fwd_quad = str(gms_regime.get("hedgeye_forward_1q", "QUAD_2")).upper()
        nl_4w = float(gms_liq.get("monthly_roc_bn", 0.0) or 0.0)
        nl_1w = float(gms_liq.get("weekly_roc_bn", 0.0) or 0.0)
        vp_risk_score = float(gms_vp.get("macro_risk_score", 50.0) or 50.0)
        comp_pmi = float(gms_lp.get("composite_pmi_equiv", 50.5) or 50.5)
        svc_pp = float(gms_lp.get("services_prices_paid_raw", 45.0) or 45.0)
        labor_lead = float(gms_lp.get("labor_leading_score", 60.0) or 60.0)
        orders_inv = float(gms_lp.get("mfg_orders_minus_inventories", 0.0) or 0.0)

        # Conditional 15Y Buckets from Tier 1 Priors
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

        # DTW 2W / 1M / 3M Analogs from VPEngine DB cache
        dtw_br = ((vp_snapshot or {}).get("dtw_analogs") or {}).get("base_rate_summary") or {}

        # 3. Options-Weighted Component Scores (0-100, 50 = neutral)
        opt_score = 50.0
        opt_score += 10.0 if net_gex_bn >= 0 else -14.0
        if mod3.get("signal_status") == "ACTIONABLE_BULLISH":
            opt_score += 14.0
        elif mod3.get("signal_status") == "ACTIONABLE_BEARISH":
            opt_score -= 14.0
        opt_score += 8.0 if vix_ts < 1.0 else -12.0
        if mod5.get("signal_status") == "ACTIONABLE_BULLISH":
            opt_score += 10.0
        elif mod5.get("signal_status") == "ACTIONABLE_BEARISH":
            opt_score -= 10.0
        if float(mod4.get("skew_to_vix_ratio", 7.0)) >= 8.5:
            opt_score -= 8.0
        opt_score = round(max(10.0, min(92.0, opt_score)), 1)

        liq_score = 50.0 + max(-22.0, min(22.0, (nl_4w / 150.0) * 15.0)) + (-8.0 if is_wow else 6.0)
        liq_score = round(max(10.0, min(92.0, 0.55 * liq_score + 0.45 * vc_score)), 1)

        macro_score = 50.0
        if active_grid in ("GOLDILOCKS", "REFLATION"):
            macro_score += 12.0
        elif active_grid in ("DEFLATION", "STAGFLATION", "INFLATION"):
            macro_score -= 10.0
        if "QUAD_1" in fwd_quad or "QUAD_2" in fwd_quad:
            macro_score += 8.0
        else:
            macro_score -= 8.0
        macro_score += (comp_pmi - 50.0) * 2.5
        macro_score += (labor_lead - 55.0) * 0.35
        macro_score += max(-8.0, min(8.0, orders_inv * 0.6))
        if svc_pp >= 60.0:
            macro_score -= 6.0  # Hawkish Fed constraint
        macro_score = round(max(10.0, min(92.0, 0.70 * macro_score + 0.30 * vp_risk_score)), 1)

        def _score_to_label(sc: float) -> str:
            if sc >= 62.0:
                return "BULLISH_DRIFT"
            if sc >= 52.0:
                return "CONSTRUCTIVE_PIN"
            if sc >= 45.0:
                return "RANGEBOUND_CHOP"
            if sc >= 35.0:
                return "DEFENSIVE_CAUTION"
            return "BEARISH_TAIL_RISK"

        # Skewed 1-Sigma Options Expected Cones for 2W (10D), 4W (21D), 13W (63D)
        iv_map = {
            "2W": (10, float(mod1.get("atm_iv_9d_pct", mod1["atm_iv_30d_pct"] * 0.96)), dtw_br.get("median_2w_pct")),
            "4W": (21, float(mod1["atm_iv_30d_pct"]), dtw_br.get("median_1m_pct")),
            "13W": (63, float(mod1.get("atm_iv_60d_pct", mod1["atm_iv_30d_pct"] * 1.04)), dtw_br.get("median_3m_pct")),
        }
        skew_tilt = max(-0.20, min(0.20, float(mod1.get("skew_25d_pct", 4.0)) * 0.02))

        horizons: List[Dict[str, Any]] = []
        specs = [
            ("2W", "2 Weeks (10 Trading Days)", "Options Microstructure & OpEx Flow Dominant",
             round(0.65 * opt_score + 0.25 * liq_score + 0.10 * macro_score, 1)),
            ("4W", "4 Weeks (21 Trading Days)", "Vol-Control, Net Liquidity & OpEx Transition",
             round(0.35 * opt_score + 0.40 * liq_score + 0.25 * macro_score, 1)),
            ("13W", "13 Weeks (Quarterly Macro)", "GRID Regime, 75/25 PMI & Labor Cycle Dominant",
             round(0.15 * opt_score + 0.30 * liq_score + 0.55 * macro_score, 1)),
        ]

        for h_key, h_title, primary_driver, h_score in specs:
            tdays, h_iv, dtw_med = iv_map[h_key]
            base_rate = _blend_priors(h_key)
            em_pct = round((h_iv / 100.0) * math.sqrt(tdays / 252.0) * 100.0, 2)
            # Negative skew widens downside tail slightly & caps upside slightly
            dn_pct = round(em_pct * (1.0 + skew_tilt), 2)
            up_pct = round(em_pct * (1.0 - 0.5 * skew_tilt), 2)
            dn_px = round(spot_price * (1.0 - dn_pct / 100.0), 2)
            up_px = round(spot_price * (1.0 + up_pct / 100.0), 2)
            bias_label = _score_to_label(h_score)

            if h_key == "2W":
                asset_txt = (
                    f"${clean_tk} carries a {bias_label.replace('_', ' ')} profile into {next_opex_date} ({d_to_opex}d). "
                    f"1σ skewed cone spans ${dn_px:,.2f} (−{dn_pct}%) to ${up_px:,.2f} (+{up_pct}%), bounded by Put Wall ${put_wall:,.2f} / Call Wall ${call_wall:,.2f}."
                )
                macro_txt = (
                    f"Dealer GEX ({net_gex_bn:+.2f}B), VIX/VIX3M ({vix_ts:.2f}x), and ^MOVE ({mod3['move_index']}) "
                    f"dictate near-term realized vol; 15Y conditional 2W median is {base_rate['median_ret_pct']:+.2f}% ({base_rate['win_rate_pct']}% win rate)."
                )
                catalyst = f"Next OpEx {next_opex_date} ({opex_gex_share:.1f}% GEX rolloff) & Spot vs Flip (${gamma_flip:,.2f})."
            elif h_key == "4W":
                asset_txt = (
                    f"4W path balances ${clean_tk} dealer walls (${put_wall:,.2f}–${call_wall:,.2f}) against systematic Vol-Control flows ({vc_state.replace('_', ' ')}) "
                    f"and Post-OpEx liquidity digestion (1σ cone ${dn_px:,.2f}–${up_px:,.2f})."
                )
                macro_txt = (
                    f"Net Liquidity 4W impulse is ${nl_4w:+.1f}B while 15Y conditional 4W median is {base_rate['median_ret_pct']:+.2f}% ({base_rate['win_rate_pct']}% win rate"
                    f"{f', VP DTW 1M {float(dtw_med):+.2f}%' if dtw_med is not None else ''})."
                )
                catalyst = f"Post-OpEx Window of Weakness liquidity test + CBOE SKEW/VIX ({mod4['skew_to_vix_ratio']}x)."
            else:
                asset_txt = (
                    f"Over 13W, ${clean_tk} transitions out of strike-pin gravity toward earnings, 42 Macro {active_grid}, and Forward {fwd_quad} leadership "
                    f"(1σ cone ${dn_px:,.2f} to ${up_px:,.2f})."
                )
                macro_txt = (
                    f"Composite 75/25 PMI ({comp_pmi:.1f}), Labor Lead ({labor_lead:.0f}/100), and Net Liquidity (${nl_4w:+.1f}B 4W) steer trend; "
                    f"15Y 13W conditional median is {base_rate['median_ret_pct']:+.2f}% ({base_rate['win_rate_pct']}% win rate"
                    f"{f', VP DTW 3M {float(dtw_med):+.2f}%' if dtw_med is not None else ''})."
                )
                catalyst = f"Services Prices Paid ({svc_pp:.1f} diff) Fed ceiling & Mfg Orders−Inv ({orders_inv:+.1f}) earnings revision cycle."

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
                "dtw_analog_median_pct": round(float(dtw_med), 2) if dtw_med is not None else None,
                "asset_outlook_summary": asset_txt,
                "macro_regime_summary": macro_txt,
                "key_catalyst_and_risk": catalyst,
            })

        # Cross-Project Macro-Options Confluence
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
                    "summary": (
                        f"Options Surface ({opt_score:.0f}/100), Liquidity/Vol-Control ({liq_score:.0f}/100), and "
                        f"Global Macro/VP/Labor ({macro_score:.0f}/100) show {conf_state.replace('_', ' ')} ({confluence_score:.0f}% alignment)."
                    ),
                },
                "sector_dispersion_leader": mod2.get("top_sector_leader"),
                "sector_dispersion_laggard": mod2.get("bottom_sector_laggard"),
            },
            "priors_range": (priors or {}).get("range", "2010-present"),
            "priors_years": (priors or {}).get("years_covered", 15.0),
        }

    # =========================================================================
    # REUSABLE CROSS-ASSET VOLATILITY SUMMARY (READS 6H TIER 2 DB CACHE)
    # =========================================================================
    @classmethod
    def get_volatility_cross_asset_summary(cls) -> Dict[str, Any]:
        """Provides a unified volatility snapshot from DB-cached market closes (<20ms on warm cache)."""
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
            spy_rv = float(np.log(s_spy / s_spy.shift(1)).rolling(21).std().iloc[-1] * np.sqrt(252) * 100.0)

        m4 = cls.compute_module_4_term_structure_and_vrp(
            close_df,
            spy_rv_21d_pct=spy_rv,
            spy_atm_iv_30d_pct=m3["vix_index"],
            spy_skew_25d_pct=4.1,
            priors=priors,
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

    # =========================================================================
    # MASTER ORCHESTRATOR FOR /api/v1/options-lab/dashboard
    # =========================================================================
    @classmethod
    def build_options_lab_dashboard(
        cls,
        target_ticker: str = "SPY",
        force_refresh: bool = False,
        force_slow: bool = False,
    ) -> Dict[str, Any]:
        clean_tk = (target_ticker or "SPY").strip().upper()
        cache_key = f"options_lab_{clean_tk}"
        now = time.time()

        # Tier 3A: In-Memory Hot Cache (5 min)
        if not force_refresh and not force_slow:
            mem_cached = _IN_MEMORY_OPTIONS_CACHE.get(clean_tk)
            if mem_cached and (now - mem_cached.get("ts", 0)) < MEMORY_CACHE_TTL:
                return mem_cached["payload"]

        # Tier 3B: Persistent Postgres Dashboard Cache (2h TTL)
        if not force_refresh and not force_slow:
            try:
                db_payload = StockCompressedStore.get_macro_liquidity_payload(cache_key, max_age_seconds=_TTL_DASHBOARD_DB)
                if db_payload and db_payload.get("predictive_outlook"):
                    _IN_MEMORY_OPTIONS_CACHE[clean_tk] = {"ts": now, "payload": db_payload}
                    return db_payload
            except Exception as e:
                logger.debug(f"[OptionsEngine] DB cache lookup note: {e}")

        t0 = time.perf_counter()

        # Single-query DB batch prefetch across Tier 0, Tier 1, Tier 2, plus shared liquidity/GMS caches
        prefetched_db: Dict[str, Any] = {}
        try:
            keys_req = {
                _KEY_VOL_ARCHIVE: _TTL_ARCHIVE,
                "raw_liquidity_engine": 24 * 3600,
            }
            if not force_slow:
                keys_req[_KEY_STRUCTURAL_PRIORS] = _TTL_PRIORS
            if not force_refresh:
                keys_req[_KEY_VOL_DAILY] = _TTL_DAILY
            prefetched_db = StockCompressedStore.get_macro_liquidity_payloads_batch(keys_req)
        except Exception as e:
            logger.debug(f"[OptionsEngine] Batch DB prefetch note: {e}")

        # 1. Project-Global Macro Regime Integration (Canonical GlobalMacroStateManager + VPEngine)
        global_state: Dict[str, Any] = {}
        try:
            try:
                from backend.app.quant_engine.global_macro_state import GlobalMacroStateManager
            except ImportError:
                from app.quant_engine.global_macro_state import GlobalMacroStateManager
            global_state = GlobalMacroStateManager.get_global_macro_state(force_refresh=False) or {}
        except Exception as e:
            logger.warning(f"[OptionsEngine] GlobalMacroStateManager read notice: {e}")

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

        # Dynamic Accord 2.0 probability from raw_liquidity_engine DB snapshot or live real-rate driver
        raw_liq = prefetched_db.get("raw_liquidity_engine") or {}
        bond_stress_cached = raw_liq.get("bond_stress_and_accord") or {}
        accord_prob_raw = (
            bond_stress_cached.get("accord_2_0_probability_pct")
            or bond_stress_cached.get("accord_probability_pct")
            or bond_stress_cached.get("probability_pct")
        )
        if accord_prob_raw is not None:
            accord_prob = round(float(accord_prob_raw), 1)
        else:
            real_share = float(gms_vol.get("real_rate_share_of_yield_change_pct") or 50.0)
            move_tmp = float(gms_vol.get("move_index") or 85.0)
            accord_prob = round(min(95.0, max(15.0, (0.55 * real_share) + max(0.0, (move_tmp - 75.0) * 0.6) + (15.0 if gms_vol.get("accord_2_watch") else 0.0))), 1)

        # Central Macro Plumbing (reusing cached us_liq & bond_stress cleanly to avoid duplicate FRED calls)
        macro_plumbing: Dict[str, Any] = {}
        try:
            try:
                from app.quant_engine.macro_plumbing_state import MacroPlumbingAndOptionsStateEngine
            except ImportError:
                from backend.app.quant_engine.macro_plumbing_state import MacroPlumbingAndOptionsStateEngine
            macro_plumbing = MacroPlumbingAndOptionsStateEngine.build_complete_plumbing_and_options_state(
                force_refresh=force_refresh,
                us_liq=raw_liq.get("us_net_liquidity"),
                bond_stress=bond_stress_cached or None,
            )
        except Exception as p_err:
            logger.debug(f"[OptionsEngine] MacroPlumbing state note: {p_err}")

        live_sofr_pct = float((macro_plumbing.get("hydraulic_liquidity_state") or {}).get("sofr_pct") or 4.30)
        sofr_rate = max(0.005, min(0.10, live_sofr_pct / 100.0))

        # 2. Load 4-Tier Historical Archive + Daily Cross-Asset Vol Bundle + 30D Empirical Priors
        arch_df, arch_tier = cls._load_or_seed_archive(prefetched_db)
        close_df, vol_df, daily_tier = cls._load_or_refresh_daily_vol_bundle(clean_tk, force_refresh=force_refresh, prefetched_db=prefetched_db)
        priors, priors_tier = cls._load_or_compute_structural_priors(arch_df, close_df, force_slow=force_slow, prefetched_db=prefetched_db)

        if clean_tk in close_df.columns and not close_df[clean_tk].dropna().empty:
            s_tk = close_df[clean_tk].dropna()
            spot_p = float(s_tk.iloc[-1])
            rv_21d = max(8.0, float(np.log(s_tk / s_tk.shift(1)).rolling(21).std().iloc[-1] * np.sqrt(252) * 100.0))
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
            spy_rv_21d = max(7.0, float(np.log(s_spy / s_spy.shift(1)).rolling(21).std().iloc[-1] * np.sqrt(252) * 100.0))
        else:
            spy_rv_21d = rv_21d

        # 3. Compute Modules 1–5 (run chain-heavy Module 1 & Module 5 concurrently)
        with ThreadPoolExecutor(max_workers=2) as m_pool:
            f_mod1 = m_pool.submit(
                cls.compute_module_1_gex_and_collar,
                clean_tk, spot_p, rv_21d, prob_low, prob_high, sofr_rate,
            )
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

        # 4. 42 Macro Volatility Confirmation Gate + Dynamic Risk-On Prob
        is_move_calm = mod3["move_1y_pct"] <= 40.0
        is_vrp_positive = mod4["vrp_spread_pts"] >= 1.0
        is_contango = mod4["vix_to_vix3m_ratio"] < 1.0

        if is_move_calm and is_vrp_positive and is_contango:
            vol_gate_status = "VOLATILITY REGIME CONFIRMS RISK-ON (MOVE Subdued, VIX Contango, Positive Carry)"
            vol_gate_color = "EMERALD"
        elif not is_contango or mod3["move_1y_pct"] >= 72.0:
            vol_gate_status = "VOLATILITY REGIME DEFENSIVE / RISK-OFF (Curve Backwardation or Bond Vol Spike)"
            vol_gate_color = "ROSE"
        else:
            vol_gate_status = "VOLATILITY REGIME NEUTRAL (Normal Contango, Moderate Dispersion)"
            vol_gate_color = "CYAN"

        q_risk_on = (float(quad_probs.get("Q1", 0.25)) + float(quad_probs.get("Q2", 0.25))) * 100.0
        vp_score_val = float(gms_vp.get("macro_risk_score") or 50.0)
        vol_adj = 10.0 if vol_gate_color == "EMERALD" else (-12.0 if vol_gate_color == "ROSE" else 0.0)
        risk_on_pct = round(max(5.0, min(95.0, 0.55 * q_risk_on + 0.45 * vp_score_val + vol_adj)), 1)

        # 5. Predictive Multi-Horizon (2W/4W/13W) + Next Expiry Event Weight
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

        # 6. Synthesize Executive Summary & 5 Barometers
        all_mods = [
            ("Module 1 (Dealer GEX & Walls)", mod1),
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
                "status_tag": "VOLATILITY CUSHION (+GEX)" if mod1["net_gex_bn"] >= 0 else "VOLATILITY ACCELERATOR (-GEX)",
                "summary": (
                    f"Dealers are long gamma (+{mod1['net_gex_bn']}B/1%) and mechanically buy dips/sell rallies, dampening macro drawdowns."
                    if mod1["net_gex_bn"] >= 0 else
                    f"Dealers are short gamma ({mod1['net_gex_bn']}B/1%) below flip ${mod1['gamma_flip_price']}, accelerating selloffs via reflexive delta hedging."
                ),
            },
            "barometer_2_pod_shop_dispersion": {
                "name": "Pod-Shop De-Grossing Gauge",
                "implied_corr_pct": mod2["implied_sector_corr_pct"],
                "corr_percentile": mod2["corr_1y_percentile"],
                "sharpe_dispersion": mod2["sector_sharpe_dispersion"],
                "status_tag": (
                    "ACUTE DE-GROSSING RISK" if mod2["corr_1y_percentile"] <= 18.0 else
                    ("WASHOUT RALLY SIGNAL" if mod2["corr_1y_percentile"] >= 82.0 else "BALANCED DISPERSION")
                ),
                "summary": f"Sector correlation is at {mod2['implied_sector_corr_pct']}% ({mod2['corr_1y_percentile']}th pct) with Sharpe dispersion {mod2['sector_sharpe_dispersion']}.",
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
                "status_tag": (
                    "TAIL CRASH ASYMMETRY HIGH" if mod4["skew_to_vix_ratio"] >= 8.5 else
                    ("COMPLACENT UNHEDGED SURFACE" if mod4["cboe_skew_index"] <= 125.0 else "NORMAL TAIL SKEW")
                ),
                "summary": f"SKEW/VIX is {mod4['skew_to_vix_ratio']}x ({mod4['skew_to_vix_percentile']}th pct) with CBOE SKEW at {mod4['cboe_skew_index']} vs VIX {mod4['vix_spot']}.",
            },
            "barometer_5_inverse_etf_capitulation": {
                "name": "3Fourteen Inverse ETF Scanner",
                "inverse_share_pct": mod5["inverse_etf_vol_share_pct"],
                "bull_share_pct": mod5["bull_leveraged_etf_vol_share_pct"],
                "status_tag": (
                    "CAPITULATION BOTTOM WASHOUT" if mod5["inverse_etf_vol_share_pct"] >= 48.0 else
                    ("LEVERAGED LONG EUPHORIA" if mod5["inverse_etf_vol_share_pct"] <= 19.0 else "NEUTRAL SPECULATIVE BAND")
                ),
                "summary": f"Speculative Inverse ETF share is {mod5['inverse_etf_vol_share_pct']}% (Washout >48%, Euphoria <19%).",
            },
        }

        elapsed = round(time.perf_counter() - t0, 2)
        db_cache_tiers = {
            "tier_0_vol_archive_2010_2025": f"{arch_tier} (permanent)",
            "tier_1_structural_priors": f"{priors_tier} (30d monthly)",
            "tier_2_vol_daily_bundle": f"{daily_tier} (6h daily)",
            "tier_3_options_chain_cache": "rebuilt (2h DB / 5m mem)",
        }

        payload = {
            "status": "ok",
            "as_of_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "elapsed_seconds": elapsed,
            "selected_ticker": clean_tk,
            "supported_tickers": ["SPY", "QQQ", "IWM", "NVDA", "IBIT", "GLD", "TLT", "USO", "XLK", "XLF", "XLE"],
            "db_cache_tiers": db_cache_tiers,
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
                "gamma_regime_impact": (
                    "POSITIVE GAMMA CUSHION: Positive dealer GEX dampens macro quad volatility, forcing mean-reversion around strike pins."
                    if mod1["net_gex_bn"] >= 0 else
                    "NEGATIVE GAMMA ACCELERATOR: Negative dealer GEX supercharges macro selloffs, triggering reflexive deleveraging and air pockets."
                ),
                "vrp_regime_state": (
                    "POSITIVE VOL CARRY: Implied Volatility exceeds Realized Volatility; options selling / collar financing is favorable."
                    if mod4["vrp_spread_pts"] > 0 else
                    "VOLATILITY DEFICIT: Realized volatility exceeds Implied; delta hedging is cheap and long gamma is rewarded."
                ),
                "forty_two_macro_volatility_gate": vol_gate_status,
                "vol_gate_color": vol_gate_color,
                "accord_2_0_prob": accord_prob,
            },
            "predictive_outlook": predictive_outlook,
            "executive_synthesis": {
                "active_signals_count": len(actionable_mods),
                "actionable_modules_list": actionable_mods,
                "neutral_modules_list": neutral_mods,
                "headline_summary": (
                    f"{len(actionable_mods)} of 5 Options Modules currently flash a standalone actionable signal "
                    f"({', '.join(actionable_mods) if actionable_mods else 'None — All 5 modules are in neutral/pinned regimes; defer to /trade-ideas & /vp-radar'})."
                ),
            },
            "module_1_gex_and_collar": mod1,
            "module_2_correlation_and_dispersion": mod2,
            "module_3_move_vix_cosigner": mod3,
            "module_4_term_structure_and_vrp": mod4,
            "module_5_flow_and_capitulation": mod5,
            "macro_plumbing_state": macro_plumbing,
        }

        sanitized = cls._sanitize_floats(payload)
        _IN_MEMORY_OPTIONS_CACHE[clean_tk] = {"ts": now, "payload": sanitized}
        try:
            StockCompressedStore.save_macro_liquidity_payload(cache_key, sanitized)
        except Exception as e:
            logger.warning(f"[OptionsEngine] Failed to save {cache_key} to DB cache: {e}")

        return sanitized

    @classmethod
    def _sanitize_floats(cls, obj: Any) -> Any:
        """Recursively converts NaN and Infinity floats into 0.0 / None for clean JSON output."""
        if isinstance(obj, float):
            if math.isnan(obj) or math.isinf(obj):
                return 0.0
            return obj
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
