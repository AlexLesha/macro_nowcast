"""
backend/app/quant_engine/vp_engine.py
=====================================
Variant Perception (VP) Analytic Framework Engine (Unified + 5-Tier DB Persistence):
1. PLUS Leading Economic Indicators (LEIs), Live OECD G10 CLI Diffusion & Macro Risk Indicator (0-100)
2. Hierarchy of Money: Global Excess Liquidity Z-Score, Shared BIS BCFI & 6-Layer Mehrling Multiplier (live ^MOVE)
3. Real-Time LPPL Bubble & Crash Climax Scanner (Filimonov-Sornette variable separation)
4. Market Structure: Narrowing Breadth (RSP/SPY + % > 50d/200d SMA), VP Thrust, VP Autocorrelation & Equity Supply Surge
5. VP Analog: Banded NumPy DTW stitched from permanent 2000-2025 DB archive + live SPY closes
6. Capital Cycle 3.0 (SEC EDGAR XBRL + yfinance fallback) & Crowding Score (0-100) across 11 GICS Sectors & Single Stocks
7. Full GlobalMacroStateManager cross-check + plain-English scorecard summaries

Zero hardcoded or static scores. All SciPy/NumPy/HTTP/DB work is synchronous inside class methods
and offloaded cleanly via `asyncio.to_thread(...)` so `/ping` remains < 50ms.
"""

import asyncio
import csv
import io
import json
import logging
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx
import numpy as np
import pandas as pd
import yfinance as yf
from scipy.optimize import minimize

try:
    from app.config import fetch_fred_series_live
    from app.db import SessionLocal
    from app.db.historical_policy import compute_semantic_hash
    from app.db.stock_compressed_store import (
        StockCompressedStore,
        encode_compressed_json,
        decode_compressed_json,
    )
    from app.models.db_models import VPRadarSnapshot
    from app.quant_engine.benchmark_etf_cache import BenchmarkETFCacheManager
    from app.quant_engine.scheduled_refresher import is_active_earnings_season
    from app.quant_engine.stock_analyzer import SingleStockXRayEngine, SEC_EDGAR_HEADERS
except ImportError:
    from backend.app.config import fetch_fred_series_live
    from backend.app.db import SessionLocal
    from backend.app.db.historical_policy import compute_semantic_hash
    from backend.app.db.stock_compressed_store import (
        StockCompressedStore,
        encode_compressed_json,
        decode_compressed_json,
    )
    from backend.app.models.db_models import VPRadarSnapshot
    from backend.app.quant_engine.benchmark_etf_cache import BenchmarkETFCacheManager
    from backend.app.quant_engine.scheduled_refresher import is_active_earnings_season
    from backend.app.quant_engine.stock_analyzer import SingleStockXRayEngine, SEC_EDGAR_HEADERS

logger = logging.getLogger("macropulse.vp_engine")

_VP_ASYNC_LOCK: Optional[asyncio.Lock] = None
_VP_THREAD_LOCK = threading.Lock()
_VP_MEM_CACHE: Dict[str, Any] = {"payload": None, "ts": 0.0}
_LAST_VP_PERSIST_HASH: Optional[str] = None
_LAST_VP_PERSIST_DATE: Optional[date] = None

# Cache Keys & Cadences (5-Tier DB Persistence)
_KEY_SPY_ARCHIVE = "vp_spy_immutable_archive_2000_2025"  # Tier 0: Permanent (10-year TTL)
_KEY_CAPCYCLE = "vp_sector_capcycle_v1"                  # Tier 1: 30d off-season / 14d earnings season
_KEY_FRED_MONTHLY = "vp_fred_monthly_bundle_v1"          # Tier 2: 7 days
_KEY_OECD_CLI = "global_oecd_cli_g10_v1"                 # Tier 2: 14 days
_KEY_BIS_BCFI = "global_cb_policy_rates_bcfi_v1"         # Tier 2: 7 days (shared with /scenarios)
_KEY_FRED_WEEKLY = "vp_fred_weekly_bundle_v1"            # Tier 3: 24 hours
_KEY_EQUITY_SUPPLY = "vp_sec_equity_supply_v1"           # Tier 3: 24 hours
_KEY_FRED_DAILY = "vp_fred_daily_bundle_v1"              # Tier 4: 6 hours
_KEY_OHLCV_BATCH = "vp_market_ohlcv_15m_v1"              # Tier 4: 4 hours

LPPL_UNIVERSE: List[str] = [
    "SPY", "QQQ", "SMH", "IWM", "GLD", "TLT", "BTC-USD",
    "XLK", "XLF", "XLE", "XLV", "XLI", "XLU",
]

SECTOR_CONFIG: Dict[str, Dict[str, Any]] = {
    "Information Technology": {"etf": "XLK", "leaders": ["AAPL", "MSFT", "NVDA"]},
    "Financials": {"etf": "XLF", "leaders": ["JPM", "BAC", "GS"]},
    "Health Care": {"etf": "XLV", "leaders": ["LLY", "UNH", "JNJ"]},
    "Consumer Discretionary": {"etf": "XLY", "leaders": ["AMZN", "TSLA", "HD"]},
    "Communication Services": {"etf": "XLC", "leaders": ["META", "GOOGL", "NFLX"]},
    "Industrials": {"etf": "XLI", "leaders": ["CAT", "GE", "UNP"]},
    "Consumer Staples": {"etf": "XLP", "leaders": ["WMT", "PG", "COST"]},
    "Energy": {"etf": "XLE", "leaders": ["XOM", "CVX", "SLB"]},
    "Materials": {"etf": "XLB", "leaders": ["LIN", "FCX", "NEM"]},
    "Utilities": {"etf": "XLU", "leaders": ["NEE", "SO", "DUK"]},
    "Real Estate": {"etf": "XLRE", "leaders": ["PLD", "AMT", "EQIX"]},
}

BREADTH_CONSTITUENTS: List[str] = [
    "AAPL", "MSFT", "NVDA", "AVGO", "ORCL", "CRM", "AMD", "ADBE", "CSCO", "QCOM",
    "AMZN", "TSLA", "HD", "MCD", "LOW", "NKE", "SBUX", "BKNG",
    "META", "GOOGL", "NFLX", "DIS", "TMUS", "VZ",
    "JPM", "BRK-B", "V", "MA", "BAC", "WFC", "GS", "MS", "BLK", "AXP",
    "LLY", "UNH", "JNJ", "ABBV", "MRK", "TMO", "ABT", "AMGN",
    "CAT", "GE", "HON", "UNP", "RTX", "DE", "LMT",
    "WMT", "PG", "COST", "KO", "PEP",
    "XOM", "CVX", "COP", "SLB",
    "LIN", "FCX", "NEM",
    "NEE", "SO", "DUK",
    "PLD", "AMT",
]

BIS_CB_NAMES: Dict[str, str] = {
    "US": "United States (Fed)",
    "XM": "Eurozone (ECB)",
    "GB": "United Kingdom (BoE)",
    "JP": "Japan (BoJ)",
    "CA": "Canada (BoC)",
    "AU": "Australia (RBA)",
    "CN": "China (PBoC)",
    "BR": "Brazil (BCB)",
    "IN": "India (RBI)",
}

OECD_G10_CLI_SERIES: List[Tuple[str, str, str]] = [
    ("USA", "United States", "USALOLITOAASTSAM"),
    ("DEU", "Germany", "DEULOLITOAASTSAM"),
    ("FRA", "France", "FRALOLITOAASTSAM"),
    ("GBR", "United Kingdom", "GBRLOLITOAASTSAM"),
    ("JPN", "Japan", "JPNLOLITOAASTSAM"),
    ("CAN", "Canada", "CANLOLITOAASTSAM"),
    ("AUS", "Australia", "AUSLOLITOAASTSAM"),
    ("CHN", "China", "CHNLOLITOAASTSAM"),
    ("BRA", "Brazil", "BRALOLITOAASTSAM"),
    ("IND", "India", "INDLOLITOAASTSAM"),
]


def _get_vp_async_lock() -> asyncio.Lock:
    global _VP_ASYNC_LOCK
    if _VP_ASYNC_LOCK is None:
        _VP_ASYNC_LOCK = asyncio.Lock()
    return _VP_ASYNC_LOCK


def is_vp_refresh_running() -> bool:
    if _VP_ASYNC_LOCK is not None and _VP_ASYNC_LOCK.locked():
        return True
    return _VP_THREAD_LOCK.locked()


def _sanitize_floats(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _sanitize_floats(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_floats(x) for x in obj]
    if isinstance(obj, (np.floating, np.integer)):
        val = float(obj)
        return 0.0 if (math.isnan(val) or math.isinf(val)) else val
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            return 0.0
        return obj
    return obj


def _to_monthly_end(s: pd.Series) -> pd.Series:
    if s is None or s.empty:
        return pd.Series(dtype=float)
    s_clean = pd.to_numeric(s, errors="coerce").dropna().sort_index()
    if s_clean.empty:
        return pd.Series(dtype=float)
    return s_clean.resample("ME").last().ffill().dropna()


def _rolling_z(s: pd.Series, window: int = 60, min_periods: int = 12) -> pd.Series:
    if s is None or len(s) < 3:
        return pd.Series(dtype=float)
    mean = s.rolling(window, min_periods=min_periods).mean()
    std = s.rolling(window, min_periods=min_periods).std().replace(0.0, np.nan)
    z = (s - mean) / std
    return z.replace([np.inf, -np.inf], np.nan).dropna()


def _latest_z(s: pd.Series, window: int = 60) -> float:
    z = _rolling_z(s, window=window, min_periods=min(12, max(3, len(s) // 2)))
    if z.empty:
        return 0.0
    val = float(np.clip(z.iloc[-1], -3.5, 3.5))
    return 0.0 if math.isnan(val) else round(val, 3)


def _dtw_distance_banded(a: np.ndarray, b: np.ndarray, band: int = 6) -> float:
    """Pure-NumPy Sakoe-Chiba banded DTW distance over normalized 1D paths."""
    n, m = len(a), len(b)
    cost = np.full((n + 1, m + 1), np.inf, dtype=np.float64)
    cost[0, 0] = 0.0
    for i in range(1, n + 1):
        j_start = max(1, i - band)
        j_end = min(m, i + band)
        ai = a[i - 1]
        for j in range(j_start, j_end + 1):
            d = (ai - b[j - 1]) ** 2
            cost[i, j] = d + min(cost[i - 1, j], cost[i, j - 1], cost[i - 1, j - 1])
    return float(np.sqrt(max(0.0, cost[n, m])))


class VPEngine:
    """Variant Perception 6-Pillar Quantitative Engine with 5-Tier DB Persistence."""

    # ==========================================================================
    # 1. TIERED FRED & MARKET DATA PERSISTENCE HELPERS
    # ==========================================================================
    @staticmethod
    def _cached_fred_bundle(
        cache_key: str,
        specs: List[Tuple[str, int]],
        max_age_seconds: int,
        force_refresh: bool = False,
        prefetched_db: Optional[Dict[str, Dict[str, Any]]] = None,
        force_network: bool = False,
    ) -> Tuple[Dict[str, pd.Series], str]:
        """Loads/persists a frequency-grouped bundle of FRED series in Postgres/SQLite."""
        if not force_refresh:
            try:
                cached = (
                    prefetched_db.get(cache_key)
                    if prefetched_db is not None
                    else StockCompressedStore.get_macro_liquidity_payload(cache_key, max_age_seconds=max_age_seconds)
                )
                if cached and isinstance(cached.get("series"), dict) and cached["series"]:
                    out: Dict[str, pd.Series] = {}
                    for sid, rec in cached["series"].items():
                        dates = rec.get("dates") or []
                        vals = rec.get("values") or []
                        if dates and vals:
                            out[sid] = pd.Series(vals, index=pd.to_datetime(dates), name=sid)
                        else:
                            out[sid] = pd.Series(dtype=float, name=sid)
                    if out:
                        return out, "db_hit"
            except Exception as e:
                logger.debug(f"[VPEngine] FRED bundle cache read notice ({cache_key}): {e}")

        out_live: Dict[str, pd.Series] = {}

        def _one(item: Tuple[str, int]) -> Tuple[str, pd.Series]:
            sid, lim = item
            try:
                return sid, fetch_fred_series_live(sid, limit=lim, force_network=force_network)
            except Exception:
                return sid, pd.Series(dtype=float, name=sid)

        with ThreadPoolExecutor(max_workers=6) as pool:
            for sid, ser in pool.map(_one, specs):
                out_live[sid] = ser

        try:
            serialized = {
                "as_of_utc": datetime.now(timezone.utc).isoformat(),
                "series": {
                    sid: {
                        "dates": [idx.strftime("%Y-%m-%d") for idx in s.dropna().index],
                        "values": [round(float(v), 6) for v in s.dropna().values],
                    }
                    for sid, s in out_live.items()
                },
            }
            StockCompressedStore.save_macro_liquidity_payload(cache_key, serialized)
        except Exception as e:
            logger.debug(f"[VPEngine] FRED bundle cache write notice ({cache_key}): {e}")

        return out_live, "live_fetched"

    @classmethod
    def _fetch_fred_tiered(
        cls,
        force_slow_refresh: bool = False,
        prefetched_db: Optional[Dict[str, Dict[str, Any]]] = None,
        force_network: Optional[bool] = None,
    ) -> Tuple[Dict[str, pd.Series], Dict[str, str]]:
        """Fetches FRED inputs grouped across Monthly (7d), Weekly (24h), and Daily (6h) DB tiers."""
        monthly_specs = [
            ("PERMIT", 120), ("TEMPHELPS", 120), ("AWHMAN", 120),
            ("WPSFD49207", 120), ("M1SL", 120), ("M2SL", 120),
            ("CPIAUCSL", 120), ("INDPRO", 120),
        ]
        weekly_specs = [
            ("ICSA", 520), ("WRESBAL", 400), ("TOTBKCR", 400),
            ("DPSACBW027SBOG", 400), ("TOTLL", 400), ("WALCL", 400),
            ("WTREGEN", 400), ("NFCI", 400),
        ]
        daily_specs = [
            ("BAMLH0A0HYM2", 1500), ("T5YIFR", 1500), ("DCOILWTICO", 1500),
            ("RRPONTSYD", 1200), ("T10Y2Y", 1500),
        ]

        net_flag = force_slow_refresh if force_network is None else bool(force_network)
        with ThreadPoolExecutor(max_workers=3) as pool:
            m_fut = pool.submit(cls._cached_fred_bundle, _KEY_FRED_MONTHLY, monthly_specs, 7 * 86400, force_slow_refresh, prefetched_db, net_flag)
            w_fut = pool.submit(cls._cached_fred_bundle, _KEY_FRED_WEEKLY, weekly_specs, 86400, force_slow_refresh, prefetched_db, net_flag)
            d_fut = pool.submit(cls._cached_fred_bundle, _KEY_FRED_DAILY, daily_specs, 6 * 3600, force_slow_refresh, prefetched_db, net_flag)

            m_data, m_stat = m_fut.result()
            w_data, w_stat = w_fut.result()
            d_data, d_stat = d_fut.result()

        combined: Dict[str, pd.Series] = {}
        combined.update(m_data)
        combined.update(w_data)
        combined.update(d_data)
        tiers = {
            "fred_monthly_7d": m_stat,
            "fred_weekly_24h": w_stat,
            "fred_daily_6h": d_stat,
        }
        return combined, tiers

    @classmethod
    def _fetch_ohlcv_tiered(
        cls,
        all_tickers: List[str],
        force_refresh: bool = False,
        prefetched_db: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> Tuple[pd.DataFrame, pd.DataFrame, str]:
        """
        Loads/persists 15M equity/ETF OHLCV closes + dollar-volumes for 4h in DB (`vp_market_ohlcv_15m_v1`).
        Preserves settled past daily closes immutably and only downloads trailing 5d when extending.
        """
        cached_within_ttl = (
            prefetched_db.get(_KEY_OHLCV_BATCH)
            if prefetched_db is not None
            else StockCompressedStore.get_macro_liquidity_payload(_KEY_OHLCV_BATCH, max_age_seconds=4 * 3600)
        )
        if not force_refresh and cached_within_ttl and cached_within_ttl.get("dates") and cached_within_ttl.get("closes"):
            try:
                idx = pd.to_datetime(cached_within_ttl["dates"])
                closes_df = pd.DataFrame(cached_within_ttl["closes"], index=idx)
                vol_df = pd.DataFrame(cached_within_ttl.get("volumes") or {}, index=idx)
                if not closes_df.empty and "SPY" in closes_df.columns:
                    return closes_df, vol_df, "db_hit"
            except Exception as e:
                logger.debug(f"[VPEngine] OHLCV cache read notice: {e}")

        # Recover stale historical OHLCV bundle (up to 30d) so we never re-download 15mo of settled history
        prev_closes = pd.DataFrame()
        prev_vols = pd.DataFrame()
        stale_blob = cached_within_ttl or StockCompressedStore.get_macro_liquidity_payload(
            _KEY_OHLCV_BATCH, max_age_seconds=30 * 86400
        )
        if stale_blob and stale_blob.get("dates") and stale_blob.get("closes"):
            try:
                idx = pd.to_datetime(stale_blob["dates"])
                prev_closes = pd.DataFrame(stale_blob["closes"], index=idx).sort_index()
                prev_vols = pd.DataFrame(stale_blob.get("volumes") or {}, index=idx).sort_index()
            except Exception:
                prev_closes, prev_vols = pd.DataFrame(), pd.DataFrame()

        has_valid_hist = (
            not prev_closes.empty
            and len(prev_closes) >= 180
            and "SPY" in prev_closes.columns
        )
        fetch_period = "5d" if has_valid_hist else "15mo"

        raw = yf.download(all_tickers, period=fetch_period, interval="1d", progress=False, auto_adjust=True, threads=True)
        if isinstance(raw.columns, pd.MultiIndex):
            new_closes = raw["Close"].copy()
            new_vols = raw["Volume"].copy()
        else:
            new_closes, new_vols = pd.DataFrame(), pd.DataFrame()

        if has_valid_hist and not new_closes.empty:
            closes_df = prev_closes.combine_first(new_closes).sort_index().tail(330)
            vol_df = prev_vols.combine_first(new_vols).sort_index().tail(330)
        elif has_valid_hist:
            closes_df, vol_df = prev_closes, prev_vols
        else:
            closes_df, vol_df = new_closes, new_vols

        # Patch any missing Benchmark ETF columns from BenchmarkETFCacheManager if already warm
        try:
            bm = BenchmarkETFCacheManager.get_benchmark_closes()
            if not bm.empty:
                for col in bm.columns:
                    if col not in closes_df.columns or closes_df[col].dropna().empty:
                        closes_df[col] = bm[col].reindex(closes_df.index)
        except Exception:
            pass

        if not closes_df.empty:
            try:
                c_clean = closes_df.dropna(how="all")
                v_clean = vol_df.reindex(c_clean.index).fillna(0.0)
                dates_str = [d.strftime("%Y-%m-%d") for d in c_clean.index]
                closes_map = {
                    str(col): [None if (pd.isna(v) or math.isnan(float(v))) else round(float(v), 4) for v in c_clean[col].values]
                    for col in c_clean.columns
                }
                vols_map = {
                    str(col): [0.0 if (pd.isna(v) or math.isnan(float(v))) else round(float(v), 0) for v in v_clean[col].values]
                    for col in v_clean.columns
                }
                StockCompressedStore.save_macro_liquidity_payload(
                    _KEY_OHLCV_BATCH,
                    {
                        "as_of_utc": datetime.now(timezone.utc).isoformat(),
                        "dates": dates_str,
                        "closes": closes_map,
                        "volumes": vols_map,
                    },
                )
            except Exception as e:
                logger.debug(f"[VPEngine] OHLCV cache write notice: {e}")

        return closes_df, vol_df, "live_fetched"

    # ==========================================================================
    # 2. SHARED CENTRAL BANK BCFI & OECD G10 CLI DIFFUSION (DB TIER 2)
    # ==========================================================================
    @classmethod
    def get_global_cb_bcfi(
        cls,
        force_refresh: bool = False,
        prefetched_db: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """
        Shared 7-day DB-cached official BIS Central Bank Policy Rates (`WS_CBPOL`)
        + Business Cycle Financing Index (BCFI = % of 9 major central banks easing over 6M).
        Used by both /vp-radar and /scenarios.
        """
        if not force_refresh:
            try:
                cached = (
                    prefetched_db.get(_KEY_BIS_BCFI)
                    if prefetched_db is not None
                    else StockCompressedStore.get_macro_liquidity_payload(_KEY_BIS_BCFI, max_age_seconds=7 * 86400)
                )
                if cached and cached.get("banks"):
                    out = dict(cached)
                    out["_cache_tier"] = "db_7d"
                    return out
            except Exception:
                pass

        rates_by_area: Dict[str, List[Tuple[str, float]]] = {}
        source_used = "BIS WS_CBPOL SDMX"
        bis_url = (
            "https://stats.bis.org/api/v2/data/dataflow/BIS/WS_CBPOL/1.0/"
            "M.US+XM+GB+JP+CA+AU+CN+BR+IN?startPeriod=2023-01&format=csv"
        )
        try:
            with httpx.Client(timeout=10.0) as client:
                r = client.get(bis_url)
                if r.status_code == 200 and r.text:
                    reader = csv.DictReader(io.StringIO(r.text))
                    for row in reader:
                        area = (row.get("REF_AREA") or "").strip().upper()
                        period = (row.get("TIME_PERIOD") or "").strip()
                        val_str = (row.get("OBS_VALUE") or "").strip()
                        if area in BIS_CB_NAMES and period and val_str:
                            try:
                                rates_by_area.setdefault(area, []).append((period, float(val_str)))
                            except ValueError:
                                continue
        except Exception as e:
            logger.debug(f"[VPEngine] BIS WS_CBPOL fetch notice: {e}")

        fred_cb_map = {
            "US": "FEDFUNDS",
            "XM": "ECBDFR",
            "GB": "IRSTCB01GBM156N",
            "JP": "IRSTCI01JPM156N",
            "CA": "IRSTCB01CAM156N",
            "AU": "IRSTCB01AUM156N",
        }
        missing = [k for k in BIS_CB_NAMES if len(rates_by_area.get(k, [])) < 7]
        if missing:
            for area in missing:
                sid = fred_cb_map.get(area)
                if sid:
                    try:
                        s = fetch_fred_series_live(sid, limit=24)
                        if not s.empty:
                            rates_by_area[area] = [(idx.strftime("%Y-%m"), float(v)) for idx, v in s.items()]
                    except Exception:
                        pass
            if not rates_by_area:
                source_used = "FRED Fallback Policy Rates"

        banks: List[Dict[str, Any]] = []
        easing_count = 0
        hiking_count = 0
        for code, label in BIS_CB_NAMES.items():
            pts = sorted(rates_by_area.get(code, []), key=lambda x: x[0])
            if not pts:
                continue
            curr_p, curr_r = pts[-1]
            _, prev_6m_r = pts[-7] if len(pts) >= 7 else pts[0]
            chg_6m_bps = round((curr_r - prev_6m_r) * 100.0, 0)
            if chg_6m_bps < -5:
                stance = "EASING"
                easing_count += 1
            elif chg_6m_bps > 5:
                stance = "TIGHTENING"
                hiking_count += 1
            else:
                stance = "HOLD"
            banks.append({
                "code": code,
                "central_bank": label,
                "latest_period": curr_p,
                "policy_rate_pct": round(curr_r, 2),
                "change_6m_bps": int(chg_6m_bps),
                "stance": stance,
            })

        total = len(banks)
        bcfi_pct = round((easing_count / total) * 100.0, 1) if total > 0 else 50.0
        bcfi_z = round((bcfi_pct - 50.0) / 25.0, 3)

        payload = _sanitize_floats({
            "as_of_utc": datetime.now(timezone.utc).isoformat(),
            "bcfi_easing_pct": bcfi_pct,
            "bcfi_z": bcfi_z,
            "easing_count": easing_count,
            "hiking_count": hiking_count,
            "hold_count": max(0, total - easing_count - hiking_count),
            "total_banks": total,
            "banks": banks,
            "source": source_used,
            "_cache_tier": "live_fetched",
        })
        if banks:
            try:
                StockCompressedStore.save_macro_liquidity_payload(_KEY_BIS_BCFI, payload)
            except Exception:
                pass
        return payload

    @classmethod
    def get_oecd_g10_cli(
        cls,
        force_refresh: bool = False,
        prefetched_db: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """
        Fetches 10 live OECD Amplitude-Adjusted Composite Leading Indicators (CLI) via FRED
        and caches in Postgres/SQLite for 14 days (`global_oecd_cli_g10_v1`).
        """
        if not force_refresh:
            try:
                cached = (
                    prefetched_db.get(_KEY_OECD_CLI)
                    if prefetched_db is not None
                    else StockCompressedStore.get_macro_liquidity_payload(_KEY_OECD_CLI, max_age_seconds=14 * 86400)
                )
                if cached and cached.get("countries"):
                    out = dict(cached)
                    out["_cache_tier"] = "db_14d"
                    return out
            except Exception:
                pass

        def _fetch_one(spec: Tuple[str, str, str]) -> Optional[Dict[str, Any]]:
            iso, country, sid = spec
            try:
                s = fetch_fred_series_live(sid, limit=18)
                s = pd.to_numeric(s, errors="coerce").dropna().sort_index()
                if len(s) < 4:
                    return None
                curr = float(s.iloc[-1])
                p3m = float(s.iloc[-4])
                chg_3m = curr - p3m
                if curr >= 100.0 and chg_3m > 0:
                    phase = "EXPANSION"
                elif curr < 100.0 and chg_3m > 0:
                    phase = "RECOVERY"
                elif curr >= 100.0 and chg_3m <= 0:
                    phase = "SLOWDOWN"
                else:
                    phase = "CONTRACTION"
                return {
                    "iso3": iso,
                    "country": country,
                    "series_id": sid,
                    "latest_date": s.index[-1].strftime("%Y-%m"),
                    "cli_level": round(curr, 2),
                    "chg_3m": round(chg_3m, 2),
                    "rising_3m": bool(chg_3m > 0),
                    "above_100": bool(curr >= 100.0),
                    "phase": phase,
                }
            except Exception:
                return None

        rows: List[Dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=5) as pool:
            for item in pool.map(_fetch_one, OECD_G10_CLI_SERIES):
                if item is not None:
                    rows.append(item)

        tot = len(rows)
        rising_cnt = sum(1 for r in rows if r["rising_3m"])
        above_cnt = sum(1 for r in rows if r["above_100"])
        diff_pct = round((rising_cnt / tot) * 100.0, 1) if tot > 0 else 50.0
        above_pct = round((above_cnt / tot) * 100.0, 1) if tot > 0 else 50.0

        res = _sanitize_floats({
            "as_of_utc": datetime.now(timezone.utc).isoformat(),
            "global_cli_diffusion_pct": diff_pct,
            "pct_expanding_above_100": above_pct,
            "rising_count": rising_cnt,
            "total_economies": tot,
            "countries": rows,
            "source": "OECD Main Economic Indicators via FRED (10 Economies)",
            "_cache_tier": "live_fetched",
        })
        if rows:
            try:
                StockCompressedStore.save_macro_liquidity_payload(_KEY_OECD_CLI, res)
            except Exception:
                pass
        return res

    # ==========================================================================
    # 3. PLUS LEIs, HIERARCHY OF MONEY & MACRO RISK INDICATOR
    # ==========================================================================
    @classmethod
    def _compute_macro_and_liquidity(
        cls,
        fred: Dict[str, pd.Series],
        spy_close: pd.Series,
        move_close: pd.Series,
        bcfi: Dict[str, Any],
        oecd_cli: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Computes PLUS Growth/Inflation LEIs, Excess Liquidity, 6-Layer Mehrling Multiplier & Macro Risk (0-100)."""

        def _plus_momentum(s_raw: pd.Series, invert: bool = False, is_level_spread: bool = False) -> Tuple[pd.Series, float, float]:
            m = _to_monthly_end(s_raw)
            if len(m) < 8:
                return pd.Series(dtype=float), 0.0, 0.0
            if is_level_spread:
                mom = (m - m.shift(3)).ewm(span=3, adjust=False).mean().dropna()
            else:
                safe_base = m.shift(3).replace(0.0, np.nan)
                ratio = (m / safe_base).clip(lower=0.25, upper=4.0)
                ann = ((ratio ** 4) - 1.0) * 100.0
                mom = ann.ewm(span=3, adjust=False).mean().dropna()
            if invert:
                mom = -mom
            if mom.empty:
                return pd.Series(dtype=float), 0.0, 0.0
            return mom, round(float(mom.iloc[-1]), 2), _latest_z(mom, window=60)

        growth_specs = [
            ("PERMIT", "US Building Permits", False, False),
            ("TEMPHELPS", "Temporary Help Services Payrolls", False, False),
            ("AWHMAN", "Mfg Avg Weekly Hours (Production)", False, False),
            ("ICSA", "Initial Jobless Claims (Inverted)", True, False),
            ("BAMLH0A0HYM2", "HY Credit OAS Spread (Inverted)", True, True),
        ]
        inflation_specs = [
            ("WPSFD49207", "PPI Finished Goods Momentum", False, False),
            ("T5YIFR", "5Y5Y Forward Inflation Breakeven", False, True),
            ("DCOILWTICO", "WTI Crude Oil 3M Annualized Impulse", False, False),
        ]

        growth_items: List[Dict[str, Any]] = []
        growth_moms: List[pd.Series] = []
        for sid, label, inv, spr in growth_specs:
            mom, latest_m, z_val = _plus_momentum(fred.get(sid, pd.Series(dtype=float)), invert=inv, is_level_spread=spr)
            growth_items.append({
                "series_id": sid,
                "label": label,
                "smoothed_3m_ann": latest_m,
                "z_score": z_val,
                "positive_momentum": bool(latest_m > 0),
                "latest_raw": round(float(fred[sid].dropna().iloc[-1]), 2) if sid in fred and not fred[sid].dropna().empty else None,
            })
            if not mom.empty:
                growth_moms.append(_rolling_z(mom, window=60, min_periods=12))

        inflation_items: List[Dict[str, Any]] = []
        inflation_moms: List[pd.Series] = []
        for sid, label, inv, spr in inflation_specs:
            mom, latest_m, z_val = _plus_momentum(fred.get(sid, pd.Series(dtype=float)), invert=inv, is_level_spread=spr)
            inflation_items.append({
                "series_id": sid,
                "label": label,
                "smoothed_3m_ann": latest_m,
                "z_score": z_val,
                "positive_momentum": bool(latest_m > 0),
                "latest_raw": round(float(fred[sid].dropna().iloc[-1]), 2) if sid in fred and not fred[sid].dropna().empty else None,
            })
            if not mom.empty:
                inflation_moms.append(_rolling_z(mom, window=60, min_periods=12))

        g_pos = sum(1 for x in growth_items if x["positive_momentum"])
        i_pos = sum(1 for x in inflation_items if x["positive_momentum"])
        lei_growth_diff = round((g_pos / max(1, len(growth_items))) * 100.0, 1)
        lei_infl_diff = round((i_pos / max(1, len(inflation_items))) * 100.0, 1)
        growth_lei_z = round(float(np.mean([x["z_score"] for x in growth_items])), 3)
        infl_lei_z = round(float(np.mean([x["z_score"] for x in inflation_items])), 3)

        lei_history: List[Dict[str, Any]] = []
        try:
            g_df = pd.concat(growth_moms, axis=1).tail(36) if growth_moms else pd.DataFrame()
            i_df = pd.concat(inflation_moms, axis=1).tail(36) if inflation_moms else pd.DataFrame()
            common_idx = g_df.index.intersection(i_df.index) if (not g_df.empty and not i_df.empty) else g_df.index
            for dt in common_idx[-24:]:
                g_row = g_df.loc[dt].dropna()
                g_score_z = float(g_row.mean()) if not g_row.empty else 0.0
                i_score_z = float(i_df.loc[dt].dropna().mean()) if (not i_df.empty and dt in i_df.index) else 0.0
                lei_history.append({
                    "date": dt.strftime("%Y-%m"),
                    "growth_lei_z": round(g_score_z, 2),
                    "inflation_lei_z": round(i_score_z, 2),
                })
        except Exception:
            pass

        # Global Excess Liquidity: YoY(Real M2) - YoY(INDPRO) - 0.5*YoY(CPI) (M2 avoids May-2020 M1 definition jump)
        m2_m = _to_monthly_end(fred.get("M2SL", pd.Series(dtype=float)))
        m1_m = _to_monthly_end(fred.get("M1SL", pd.Series(dtype=float)))
        cpi_m = _to_monthly_end(fred.get("CPIAUCSL", pd.Series(dtype=float)))
        ind_m = _to_monthly_end(fred.get("INDPRO", pd.Series(dtype=float)))

        excess_liq_z = 0.0
        excess_liq_yoy_pct = 0.0
        if len(m2_m) >= 24 and len(cpi_m) >= 24 and len(ind_m) >= 24:
            aligned = pd.DataFrame({"m2": m2_m, "cpi": cpi_m, "ind": ind_m}).ffill().dropna()
            real_m2 = aligned["m2"] / aligned["cpi"]
            real_m2_yoy = (real_m2.pct_change(12) * 100.0).dropna()
            ind_yoy = (aligned["ind"].pct_change(12) * 100.0).dropna()
            cpi_yoy = (aligned["cpi"].pct_change(12) * 100.0).dropna()
            ex_liq = (real_m2_yoy - ind_yoy - 0.5 * cpi_yoy).dropna()
            if not ex_liq.empty:
                excess_liq_yoy_pct = round(float(ex_liq.iloc[-1]), 2)
                excess_liq_z = _latest_z(ex_liq, window=60)

        # VP Mehrling Multiplier (6-Layer Monetary Margin of Safety) — zero static fillna values
        wresbal_m = _to_monthly_end(fred.get("WRESBAL", pd.Series(dtype=float)))
        if not wresbal_m.empty and float(wresbal_m.iloc[-1]) > 50000:
            wresbal_m = wresbal_m / 1000.0
        totbkcr_m = _to_monthly_end(fred.get("TOTBKCR", pd.Series(dtype=float)))
        walcl_m = _to_monthly_end(fred.get("WALCL", pd.Series(dtype=float)))
        if not walcl_m.empty and float(walcl_m.iloc[-1]) > 50000:
            walcl_m = walcl_m / 1000.0
        tga_m = _to_monthly_end(fred.get("WTREGEN", pd.Series(dtype=float)))
        if not tga_m.empty and float(tga_m.iloc[-1]) > 5000:
            tga_m = tga_m / 1000.0
        rrp_m = _to_monthly_end(fred.get("RRPONTSYD", pd.Series(dtype=float)))
        if not rrp_m.empty and float(rrp_m.iloc[-1]) > 5000:
            rrp_m = rrp_m / 1000.0
        dep_m = _to_monthly_end(fred.get("DPSACBW027SBOG", pd.Series(dtype=float)))
        loans_m = _to_monthly_end(fred.get("TOTLL", pd.Series(dtype=float)))
        hy_m = _to_monthly_end(fred.get("BAMLH0A0HYM2", pd.Series(dtype=float)))
        t10y2y_m = _to_monthly_end(fred.get("T10Y2Y", pd.Series(dtype=float)))
        nfci_m = _to_monthly_end(fred.get("NFCI", pd.Series(dtype=float)))
        spy_m = _to_monthly_end(spy_close)
        move_m = _to_monthly_end(move_close)

        l1_series = (wresbal_m / totbkcr_m.replace(0, np.nan)).dropna() * 100.0
        tga_aligned = tga_m.reindex(walcl_m.index).ffill().bfill()
        rrp_aligned = rrp_m.reindex(walcl_m.index).ffill().bfill()
        net_liq_m = (walcl_m - tga_aligned - rrp_aligned).dropna()
        l2_series = (net_liq_m / spy_m.reindex(net_liq_m.index).ffill().replace(0, np.nan)).dropna()
        if not m1_m.empty and not m2_m.empty:
            l3_raw = (m1_m / m2_m.replace(0, np.nan)).dropna()
            l3_series = l3_raw[l3_raw.index >= "2020-06-30"]
        else:
            l3_series = pd.Series(dtype=float)
        l4_series = (dep_m / loans_m.replace(0, np.nan)).dropna() * 100.0
        l5_series = (-hy_m).dropna()

        # Layer 6: Live inverted ^MOVE Index (dealer bond-vol capacity), falling back to T10Y2Y only if ^MOVE missing
        if not move_m.empty and len(move_m) >= 6:
            l6_series = (-move_m).dropna()
            l6_label = "6. Inverted ^MOVE Index (Dealer Balance-Sheet Capacity)"
            l6_latest = f"{round(float(move_m.iloc[-1]), 1)}"
            l6_z = _latest_z(l6_series, window=15)
        else:
            l6_series = t10y2y_m.dropna()
            l6_label = "6. 10Y-2Y Curve (Dealer Carry Proxy)"
            l6_latest = f"{round(float(t10y2y_m.iloc[-1]), 2)}%" if not t10y2y_m.empty else "N/A"
            l6_z = _latest_z(l6_series, window=60)

        mehrling_layers = [
            {
                "layer": "1. Fed Reserves / Commercial Bank Credit",
                "latest_value": f"{round(float(l1_series.iloc[-1]), 2)}%" if not l1_series.empty else "N/A",
                "z_score": _latest_z(l1_series, window=60),
            },
            {
                "layer": "2. Fed Net Liquidity / S&P 500 Proxy",
                "latest_value": f"{round(float(l2_series.iloc[-1]), 2)}x" if not l2_series.empty else "N/A",
                "z_score": _latest_z(l2_series, window=60),
            },
            {
                "layer": "3. M1 / M2 Liquidity Preference (Post-2020)",
                "latest_value": f"{round(float(l3_series.iloc[-1]) * 100.0, 1)}%" if not l3_series.empty else "N/A",
                "z_score": _latest_z(l3_series, window=60),
            },
            {
                "layer": "4. Commercial Bank Deposits / Loans",
                "latest_value": f"{round(float(l4_series.iloc[-1]), 1)}%" if not l4_series.empty else "N/A",
                "z_score": _latest_z(l4_series, window=60),
            },
            {
                "layer": "5. Inverted HY Credit OAS (Collateral Quality)",
                "latest_value": f"{round(float(hy_m.iloc[-1]), 2)}%" if not hy_m.empty else "N/A",
                "z_score": _latest_z(l5_series, window=60),
            },
            {
                "layer": l6_label,
                "latest_value": l6_latest,
                "z_score": l6_z,
            },
        ]
        mehrling_multiplier = round(float(np.mean([lyr["z_score"] for lyr in mehrling_layers])), 3)

        nfci_inv_z = _latest_z(-nfci_m, window=60) if not nfci_m.empty else 0.0
        hy_inv_z = _latest_z(l5_series, window=60)
        credit_calm_z = round(0.5 * nfci_inv_z + 0.5 * hy_inv_z, 3)

        # Incorporate OECD G10 CLI gently into blended global LEI context while preserving core weights
        oecd_diff = float(oecd_cli.get("global_cli_diffusion_pct", 50.0))
        oecd_cli_z = round((oecd_diff - 50.0) / 25.0, 3)
        blended_growth_z = round(0.80 * growth_lei_z + 0.20 * oecd_cli_z, 3)

        composite_z = (
            0.35 * blended_growth_z
            + 0.25 * excess_liq_z
            + 0.20 * float(bcfi.get("bcfi_z", 0.0))
            + 0.20 * credit_calm_z
        )
        macro_risk_score = round(100.0 / (1.0 + math.exp(-0.85 * composite_z)), 1)
        if macro_risk_score >= 60.0:
            macro_risk_regime = "RISK_ON"
        elif macro_risk_score >= 45.0:
            macro_risk_regime = "NEUTRAL"
        else:
            macro_risk_regime = "RISK_OFF"

        return {
            "macro_risk": {
                "score": macro_risk_score,
                "regime": macro_risk_regime,
                "composite_z": round(composite_z, 3),
                "component_weights": {
                    "growth_lei_z": {"weight_pct": 35, "z": blended_growth_z},
                    "excess_liquidity_z": {"weight_pct": 25, "z": excess_liq_z},
                    "bcfi_policy_z": {"weight_pct": 20, "z": bcfi.get("bcfi_z", 0.0)},
                    "credit_nfci_calm_z": {"weight_pct": 20, "z": credit_calm_z},
                },
            },
            "lei_diffusion": {
                "growth_diffusion_pct": lei_growth_diff,
                "inflation_diffusion_pct": lei_infl_diff,
                "growth_lei_z": growth_lei_z,
                "inflation_lei_z": infl_lei_z,
                "growth_inputs": growth_items,
                "inflation_inputs": inflation_items,
                "history_24m": lei_history,
                "oecd_cli_g10": oecd_cli,
            },
            "liquidity": {
                "excess_liquidity_z": excess_liq_z,
                "excess_liquidity_yoy_pct": excess_liq_yoy_pct,
                "bcfi": bcfi,
                "mehrling_multiplier": mehrling_multiplier,
                "mehrling_layers": mehrling_layers,
                "nfci_latest": round(float(nfci_m.iloc[-1]), 3) if not nfci_m.empty else 0.0,
                "t10y2y_latest": round(float(t10y2y_m.iloc[-1]), 2) if not t10y2y_m.empty else 0.0,
                "move_latest": round(float(move_m.iloc[-1]), 1) if not move_m.empty else None,
            },
        }

    # ==========================================================================
    # 4. REAL-TIME LPPL BUBBLE & CRASH CLIMAX SCANNER (FILIMONOV-SORNETTE)
    # ==========================================================================
    @classmethod
    def fit_lppl_window(cls, log_prices: np.ndarray) -> Optional[Dict[str, Any]]:
        """Public shared wrapper for Filimonov-Sornette LPPL bubble climax detection."""
        res = cls._fit_lppl_window(log_prices)
        if not res:
            return None
        clean = {k: v for k, v in res.items() if k != "fitted_prices"}
        return clean

    @staticmethod
    def _fit_lppl_window(log_prices: np.ndarray) -> Optional[Dict[str, Any]]:
        n = len(log_prices)
        if n < 60:
            return None
        t = np.arange(n, dtype=np.float64)
        ss_tot = float(np.sum((log_prices - np.mean(log_prices)) ** 2))
        if ss_tot <= 1e-12:
            return None

        def _solve_linear(tc: float, m: float, omega: float) -> Tuple[float, np.ndarray, np.ndarray]:
            dt = np.maximum(tc - t, 1e-3)
            log_dt = np.log(dt)
            f = dt ** m
            g = f * np.cos(omega * log_dt)
            h = f * np.sin(omega * log_dt)
            X = np.column_stack([np.ones(n), f, g, h])
            try:
                beta, _, _, _ = np.linalg.lstsq(X, log_prices, rcond=None)
                fitted = X @ beta
                ssr = float(np.sum((log_prices - fitted) ** 2))
                return ssr, beta, fitted
            except Exception:
                return 1e12, np.zeros(4), np.zeros(n)

        def _obj(params: np.ndarray) -> float:
            ssr, _, _ = _solve_linear(float(params[0]), float(params[1]), float(params[2]))
            return ssr

        bounds = [(float(n + 1), float(n + 45)), (0.1, 0.9), (6.0, 13.0)]
        starts = [
            np.array([n + 12.0, 0.38, 7.8]),
            np.array([n + 32.0, 0.68, 11.0]),
        ]
        best_res = None
        for x0 in starts:
            try:
                res = minimize(_obj, x0, method="L-BFGS-B", bounds=bounds, options={"maxiter": 35})
                if best_res is None or res.fun < best_res.fun:
                    best_res = res
            except Exception:
                continue

        if best_res is None:
            return None

        tc_opt, m_opt, w_opt = float(best_res.x[0]), float(best_res.x[1]), float(best_res.x[2])
        ssr, beta, fitted = _solve_linear(tc_opt, m_opt, w_opt)
        r2 = max(0.0, min(1.0, 1.0 - (ssr / ss_tot)))
        _, B, C1, C2 = float(beta[0]), float(beta[1]), float(beta[2]), float(beta[3])
        c_amp = math.hypot(C1, C2)
        damping = (m_opt * abs(B)) / max(1e-6, w_opt * c_amp)
        is_valid = bool(
            (0.1 <= m_opt <= 0.9)
            and (6.0 <= w_opt <= 13.0)
            and (n + 1.0 <= tc_opt <= n + 45.0)
            and (r2 >= 0.76)
            and (abs(B) > 1e-5)
            and (damping >= 0.30)
        )
        return {
            "window": n,
            "tc_days_ahead": max(1, int(round(tc_opt - (n - 1)))),
            "m": round(m_opt, 3),
            "omega": round(w_opt, 2),
            "B": round(B, 5),
            "r2": round(r2, 3),
            "damping": round(damping, 2),
            "is_valid": is_valid,
            "signal_type": "BUBBLE_CLIMAX" if B < 0 else "CRASH_CLIMAX",
            "fitted_prices": np.exp(fitted),
        }

    @classmethod
    def _run_lppl_scanner(cls, lppl_closes: pd.DataFrame, macro_risk_score: float) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        windows = [90, 120, 150, 180]

        def _scan_one(tk: str) -> Optional[Dict[str, Any]]:
            if tk not in lppl_closes.columns:
                return None
            s = lppl_closes[tk].dropna()
            if len(s) < 95:
                return None
            spot = float(s.iloc[-1])
            ret_20d = round(((spot / float(s.iloc[-21])) - 1.0) * 100.0, 2) if len(s) >= 21 else 0.0
            ret_60d = round(((spot / float(s.iloc[-61])) - 1.0) * 100.0, 2) if len(s) >= 61 else 0.0

            fits: List[Dict[str, Any]] = []
            for w in windows:
                if len(s) >= w:
                    sub = s.iloc[-w:]
                    fit = cls._fit_lppl_window(np.log(sub.values.astype(np.float64)))
                    if fit is not None:
                        fit["dates"] = [idx.strftime("%Y-%m-%d") for idx in sub.index]
                        fit["actual"] = sub.values.tolist()
                        fits.append(fit)

            valid_fits = [f for f in fits if f["is_valid"]]
            bubble_fits = [f for f in valid_fits if f["signal_type"] == "BUBBLE_CLIMAX"]
            crash_fits = [f for f in valid_fits if f["signal_type"] == "CRASH_CLIMAX"]

            confidence = round((len(valid_fits) / len(windows)) * 100.0, 1)
            if len(bubble_fits) >= len(crash_fits) and len(bubble_fits) >= 1 and ret_60d > 2.0:
                signal = "BUBBLE_CLIMAX"
                chosen_pool = bubble_fits
            elif len(crash_fits) > len(bubble_fits) and len(crash_fits) >= 1 and ret_60d < -2.0:
                signal = "CRASH_CLIMAX"
                chosen_pool = crash_fits
            else:
                signal = "NONE"
                chosen_pool = valid_fits or fits

            best_fit = max(chosen_pool, key=lambda x: x["r2"]) if chosen_pool else None

            if signal != "NONE" and valid_fits:
                tc_vals = [f["tc_days_ahead"] for f in valid_fits]
                tc_min: Optional[int] = int(min(tc_vals))
                tc_max: Optional[int] = int(max(tc_vals))
                now_d = date.today()
                tc_date_min = (now_d + timedelta(days=int(round(tc_min * 1.4)))).isoformat()
                tc_date_max = (now_d + timedelta(days=int(round(tc_max * 1.4)))).isoformat()
                tc_window_dates = f"{tc_date_min} to {tc_date_max}"
            else:
                tc_min = None
                tc_max = None
                tc_window_dates = "No Active Singularity"

            conviction = "LOW"
            if signal == "BUBBLE_CLIMAX":
                conviction = "HIGH_RISK_OFF_FILTER" if (confidence >= 50 and macro_risk_score < 60.0) else ("MEDIUM" if confidence >= 50 else "WATCH")
            elif signal == "CRASH_CLIMAX":
                conviction = "HIGH_CAPITULATION_BUY" if confidence >= 50 else "WATCH"

            chart_series: List[Dict[str, Any]] = []
            if best_fit is not None:
                for dt_s, act_v, fit_v in zip(best_fit["dates"], best_fit["actual"], best_fit["fitted_prices"]):
                    chart_series.append({
                        "date": dt_s,
                        "actual": round(float(act_v), 2),
                        "fitted": round(float(fit_v), 2),
                    })

            return {
                "ticker": tk,
                "spot_price": round(spot, 2),
                "ret_20d_pct": ret_20d,
                "ret_60d_pct": ret_60d,
                "signal": signal,
                "confidence_pct": confidence,
                "valid_windows": len(valid_fits),
                "total_windows": len(fits),
                "tc_min_days": tc_min,
                "tc_max_days": tc_max,
                "tc_window_dates": tc_window_dates,
                "best_r2": best_fit["r2"] if best_fit else 0.0,
                "m_exponent": best_fit["m"] if best_fit else 0.0,
                "omega": best_fit["omega"] if best_fit else 0.0,
                "conviction": conviction,
                "chart_series": chart_series[-120:],
            }

        with ThreadPoolExecutor(max_workers=4) as pool:
            for res in pool.map(_scan_one, LPPL_UNIVERSE):
                if res is not None:
                    results.append(res)

        results.sort(key=lambda r: (0 if r["signal"] != "NONE" else 1, -r["confidence_pct"], -r["best_r2"]))
        return results

    # ==========================================================================
    # 5. MARKET STRUCTURE: BREADTH, VP THRUST, AUTOCORR & 24H DB EQUITY SUPPLY
    # ==========================================================================
    @staticmethod
    def _fetch_sec_equity_supply_surge(
        force_refresh: bool = False,
        prefetched_db: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Queries SEC EDGAR EFTS rolling 30D S-1 / 424B4 filings (cached 24h in Postgres/SQLite)."""
        if not force_refresh:
            try:
                cached = (
                    prefetched_db.get(_KEY_EQUITY_SUPPLY)
                    if prefetched_db is not None
                    else StockCompressedStore.get_macro_liquidity_payload(_KEY_EQUITY_SUPPLY, max_age_seconds=86400)
                )
                if cached and cached.get("status") not in (None, "UNAVAILABLE"):
                    out = dict(cached)
                    out["_cache_tier"] = "db_24h"
                    return out
            except Exception:
                pass

        now_d = date.today()
        cur_start = (now_d - timedelta(days=30)).isoformat()
        cur_end = now_d.isoformat()
        prev_start = (now_d - timedelta(days=60)).isoformat()
        prev_end = (now_d - timedelta(days=31)).isoformat()

        def _count_filings(startdt: str, enddt: str) -> Optional[int]:
            url = (
                "https://efts.sec.gov/LATEST/search-index"
                f"?forms=S-1,424B4&dateRange=custom&startdt={startdt}&enddt={enddt}"
            )
            try:
                with httpx.Client(headers=SEC_EDGAR_HEADERS, timeout=8.0) as client:
                    r = client.get(url)
                    if r.status_code == 200:
                        return int((r.json().get("hits") or {}).get("total", {}).get("value", 0))
            except Exception:
                pass
            return None

        curr_cnt = _count_filings(cur_start, cur_end)
        prev_cnt = _count_filings(prev_start, prev_end)
        if curr_cnt is None:
            return {
                "filings_30d": 0,
                "filings_prior_30d": 0,
                "change_pct": 0.0,
                "surge_alert": False,
                "status": "UNAVAILABLE",
                "source": "SEC EDGAR EFTS (S-1, 424B4)",
                "_cache_tier": "unavailable",
            }
        prev_safe = prev_cnt if (prev_cnt and prev_cnt > 0) else max(1, curr_cnt)
        chg_pct = round(((curr_cnt - prev_safe) / prev_safe) * 100.0, 1)
        surge_alert = bool(chg_pct >= 30.0 and curr_cnt >= 140)
        res = {
            "as_of_utc": datetime.now(timezone.utc).isoformat(),
            "filings_30d": curr_cnt,
            "filings_prior_30d": prev_cnt or curr_cnt,
            "change_pct": chg_pct,
            "surge_alert": surge_alert,
            "status": "EQUITY_SUPPLY_SURGE" if surge_alert else ("ELEVATED" if chg_pct > 15.0 else "NORMAL_ABSORPTION"),
            "source": "SEC EDGAR EFTS (S-1, 424B4)",
            "_cache_tier": "live_fetched",
        }
        try:
            StockCompressedStore.save_macro_liquidity_payload(_KEY_EQUITY_SUPPLY, res)
        except Exception:
            pass
        return res

    @classmethod
    def _compute_market_structure(
        cls,
        closes: pd.DataFrame,
        volumes: pd.DataFrame,
        force_slow_refresh: bool = False,
        prefetched_db: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        cols = [c for c in BREADTH_CONSTITUENTS if c in closes.columns]
        equity_supply = cls._fetch_sec_equity_supply_surge(force_refresh=force_slow_refresh, prefetched_db=prefetched_db)

        if len(cols) < 10 or "SPY" not in closes.columns or "RSP" not in closes.columns:
            return {
                "breadth_divergence_z": 0.0,
                "vp_thrust_z": 0.0,
                "vp_autocorrelation": 0.0,
                "pct_above_50d_sma": 50.0,
                "pct_above_200d_sma": 50.0,
                "rsp_spy_60d_roc_pct": 0.0,
                "spy_dist_52w_high_pct": 0.0,
                "narrow_breadth_warning": False,
                "vp_thrust_alert": "NEUTRAL",
                "vp_autocorr_alert": "NEUTRAL",
                "equity_supply": equity_supply,
                "history_120d": [],
            }

        c_b = closes[cols].ffill()
        v_b = volumes[cols].fillna(0.0) if not volumes.empty else pd.DataFrame(1.0, index=c_b.index, columns=cols)

        spy = closes["SPY"].dropna()
        rsp = closes["RSP"].dropna()
        common_idx = c_b.index.intersection(spy.index).intersection(rsp.index)
        c_b = c_b.loc[common_idx]
        v_b = v_b.reindex(common_idx).fillna(0.0)
        spy = spy.loc[common_idx]
        rsp = rsp.loc[common_idx]

        sma50 = c_b.rolling(50, min_periods=30).mean()
        sma200 = c_b.rolling(200, min_periods=100).mean()
        pct_50_s = ((c_b > sma50).sum(axis=1) / c_b.notna().sum(axis=1).replace(0, np.nan)) * 100.0
        pct_200_s = ((c_b > sma200).sum(axis=1) / c_b.notna().sum(axis=1).replace(0, np.nan)) * 100.0

        rsp_spy_ratio = rsp / spy.replace(0, np.nan)
        rsp_spy_60d_roc = ((rsp_spy_ratio / rsp_spy_ratio.shift(60)) - 1.0) * 100.0
        cap_vs_eq_spread = (((spy / spy.shift(60)) - 1.0) - ((rsp / rsp.shift(60)) - 1.0)) * 100.0
        breadth_div_z_s = _rolling_z(cap_vs_eq_spread.dropna(), window=252, min_periods=40)

        d_ret = c_b.pct_change()
        dollar_vol = c_b * v_b
        up_dv = dollar_vol.where(d_ret > 0, 0.0).sum(axis=1)
        dn_dv = dollar_vol.where(d_ret < 0, 0.0).sum(axis=1)
        tot_dv = dollar_vol.sum(axis=1).replace(0.0, np.nan)
        daily_thrust = ((up_dv - dn_dv) / tot_dv).fillna(0.0)
        thrust_5d = daily_thrust.rolling(5, min_periods=3).sum()
        thrust_z_s = _rolling_z(thrust_5d.dropna(), window=252, min_periods=40)

        r_1w = c_b.pct_change(5)
        r_1y = c_b.pct_change(252)
        daily_corr = r_1w.corrwith(r_1y, axis=1).dropna()
        autocorr_5d = daily_corr.rolling(5, min_periods=3).mean().dropna()
        median_1y_ret_pct = round(float(r_1y.iloc[-1].dropna().median() * 100.0), 2) if len(r_1y) > 0 and not r_1y.iloc[-1].dropna().empty else 0.0

        latest_50 = round(float(pct_50_s.iloc[-1]), 1) if not pct_50_s.empty else 50.0
        latest_200 = round(float(pct_200_s.iloc[-1]), 1) if not pct_200_s.empty else 50.0
        latest_rsp_roc = round(float(rsp_spy_60d_roc.dropna().iloc[-1]), 2) if not rsp_spy_60d_roc.dropna().empty else 0.0
        spy_52h = float(spy.tail(252).max())
        spy_dist_high = round(((float(spy.iloc[-1]) / max(1e-6, spy_52h)) - 1.0) * 100.0, 2)
        narrow_warn = bool(spy_dist_high >= -3.0 and latest_50 < 50.0)

        latest_bdiv_z = round(float(breadth_div_z_s.iloc[-1]), 2) if not breadth_div_z_s.empty else 0.0
        latest_thrust_z = round(float(thrust_z_s.iloc[-1]), 2) if not thrust_z_s.empty else 0.0
        latest_autocorr = round(float(autocorr_5d.iloc[-1]), 3) if not autocorr_5d.empty else 0.0

        thrust_alert = (
            "FORCED_LIQUIDATION_SQUEEZE_BUY"
            if latest_thrust_z < -2.0
            else ("EXHAUSTION_THRUST_HIGH" if latest_thrust_z > 2.0 else "NEUTRAL")
        )
        autocorr_alert = (
            "CAPITULATION_AUTOCORR_BUY"
            if (latest_autocorr > 0.45 and median_1y_ret_pct < -10.0)
            else ("ELEVATED_DISPERSION_RISK" if latest_autocorr > 0.45 else "NEUTRAL")
        )

        hist_120: List[Dict[str, Any]] = []
        base_idx = spy.tail(120).index
        for dt in base_idx:
            p50_raw = float(pct_50_s.loc[dt]) if dt in pct_50_s.index else 50.0
            hist_120.append({
                "date": dt.strftime("%Y-%m-%d"),
                "spy": round(float(spy.loc[dt]), 2),
                "rsp_spy_ratio": round(float(rsp_spy_ratio.loc[dt]), 4),
                "pct_above_50d": round(p50_raw, 1) if not math.isnan(p50_raw) else 50.0,
                "vp_thrust_z": round(float(thrust_z_s.loc[dt]), 2) if dt in thrust_z_s.index else 0.0,
                "vp_autocorrelation": round(float(autocorr_5d.loc[dt]), 3) if dt in autocorr_5d.index else 0.0,
            })

        return {
            "universe_size": len(cols),
            "breadth_divergence_z": latest_bdiv_z,
            "vp_thrust_z": latest_thrust_z,
            "vp_autocorrelation": latest_autocorr,
            "pct_above_50d_sma": latest_50,
            "pct_above_200d_sma": latest_200,
            "rsp_spy_60d_roc_pct": latest_rsp_roc,
            "spy_dist_52w_high_pct": spy_dist_high,
            "median_1y_return_pct": median_1y_ret_pct,
            "narrow_breadth_warning": narrow_warn,
            "vp_thrust_alert": thrust_alert,
            "vp_autocorr_alert": autocorr_alert,
            "equity_supply": equity_supply,
            "history_120d": hist_120,
        }

    # ==========================================================================
    # 6. VP ANALOG: PERMANENT 2000-2025 ARCHIVE + LIVE SPY STITCHED DTW
    # ==========================================================================
    @staticmethod
    def _compute_dtw_analogs(
        recent_spy: Optional[pd.Series] = None,
        prefetched_db: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> Tuple[Dict[str, Any], str]:
        archive_s: Optional[pd.Series] = None
        tier_stat = "live_fetched"
        try:
            # Tier 0: Immutable 2000-2025 archive never changes — keep permanently in Postgres/SQLite
            cached = (
                prefetched_db.get(_KEY_SPY_ARCHIVE)
                if prefetched_db is not None
                else StockCompressedStore.get_macro_liquidity_payload(_KEY_SPY_ARCHIVE, max_age_seconds=10 * 365 * 86400)
            )
            if cached and cached.get("dates") and cached.get("closes"):
                archive_s = pd.Series(cached["closes"], index=pd.to_datetime(cached["dates"]), name="SPY")
                tier_stat = "db_permanent"
        except Exception:
            pass

        if archive_s is None or len(archive_s) < 5000:
            df = yf.download("SPY", start="2000-01-01", end="2026-01-01", interval="1d", progress=False, auto_adjust=True)
            if isinstance(df.columns, pd.MultiIndex):
                s = df["Close"].iloc[:, 0].dropna()
            elif "Close" in df:
                s = df["Close"].dropna()
            else:
                s = pd.Series(dtype=float)
            if len(s) >= 2000:
                archive_s = s
                tier_stat = "seeded_permanent"
                try:
                    StockCompressedStore.save_macro_liquidity_payload(
                        _KEY_SPY_ARCHIVE,
                        {
                            "immutable": True,
                            "range": "2000-01-01 to 2025-12-31",
                            "dates": [idx.strftime("%Y-%m-%d") for idx in archive_s.index],
                            "closes": [round(float(v), 4) for v in archive_s.values],
                        },
                    )
                except Exception:
                    pass

        if recent_spy is None or recent_spy.empty:
            df_rec = yf.download("SPY", start="2025-10-01", interval="1d", progress=False, auto_adjust=True)
            if isinstance(df_rec.columns, pd.MultiIndex):
                recent_spy = df_rec["Close"].iloc[:, 0].dropna()
            elif "Close" in df_rec:
                recent_spy = df_rec["Close"].dropna()
            else:
                recent_spy = pd.Series(dtype=float)

        parts = [p for p in (archive_s, recent_spy) if p is not None and not p.empty]
        if not parts:
            return {"today_path": [], "analogs": [], "base_rate_summary": {}}, tier_stat

        spy_series = pd.concat(parts).sort_index()
        spy_series = spy_series[~spy_series.index.duplicated(keep="last")].dropna()
        if len(spy_series) < 250:
            return {"today_path": [], "analogs": [], "base_rate_summary": {}}, tier_stat

        closes = spy_series.values.astype(np.float64)
        dates = spy_series.index
        w = 30
        n = len(closes)

        def _norm_cum(seg: np.ndarray) -> np.ndarray:
            rel = (seg / seg[0] - 1.0) * 100.0
            std = float(np.std(rel)) or 1.0
            return (rel - np.mean(rel)) / std

        today_seg = closes[-w:]
        today_norm = _norm_cum(today_seg)
        today_rel = ((today_seg / today_seg[0]) - 1.0) * 100.0

        max_start = n - w - 65
        if max_start <= 10:
            return {"today_path": [], "analogs": [], "base_rate_summary": {}}, tier_stat

        idx_grid = np.arange(max_start)[:, None] + np.arange(w)[None, :]
        segs = closes[idx_grid]
        rels = (segs / segs[:, :1] - 1.0) * 100.0
        stds = np.std(rels, axis=1, keepdims=True)
        stds[stds < 1e-6] = 1.0
        norms = (rels - np.mean(rels, axis=1, keepdims=True)) / stds
        euclid = np.sqrt(np.sum((norms - today_norm[None, :]) ** 2, axis=1))

        order = np.argsort(euclid)
        candidates: List[int] = []
        for idx_s in order:
            idx_i = int(idx_s)
            if all(abs(idx_i - picked) >= 60 for picked in candidates):
                candidates.append(idx_i)
                if len(candidates) >= 45:
                    break

        scored: List[Tuple[float, int]] = []
        for idx_i in candidates:
            d_val = _dtw_distance_banded(today_norm, norms[idx_i], band=5)
            scored.append((d_val, idx_i))
        scored.sort(key=lambda x: x[0])

        top3: List[Dict[str, Any]] = []
        for rank_i, (d_val, start_i) in enumerate(scored[:3], start=1):
            end_i = start_i + w - 1
            base_px = closes[end_i]
            f_2w = round(((closes[end_i + 10] / base_px) - 1.0) * 100.0, 2)
            f_1m = round(((closes[end_i + 21] / base_px) - 1.0) * 100.0, 2)
            f_3m = round(((closes[end_i + 63] / base_px) - 1.0) * 100.0, 2)
            sim_pct = round(max(10.0, min(99.5, 100.0 * math.exp(-d_val / 10.0))), 1)
            seg_rel = ((closes[start_i : start_i + w] / closes[start_i]) - 1.0) * 100.0
            top3.append({
                "rank": rank_i,
                "label": f"{dates[start_i].strftime('%Y-%m-%d')} to {dates[end_i].strftime('%Y-%m-%d')}",
                "start_date": dates[start_i].strftime("%Y-%m-%d"),
                "end_date": dates[end_i].strftime("%Y-%m-%d"),
                "dtw_distance": round(d_val, 3),
                "similarity_pct": sim_pct,
                "fwd_2w_pct": f_2w,
                "fwd_1m_pct": f_1m,
                "fwd_3m_pct": f_3m,
                "path_rel_pct": [round(float(x), 2) for x in seg_rel],
            })

        base_2w = round(float(np.median([a["fwd_2w_pct"] for a in top3])), 2) if top3 else 0.0
        base_1m = round(float(np.median([a["fwd_1m_pct"] for a in top3])), 2) if top3 else 0.0
        base_3m = round(float(np.median([a["fwd_3m_pct"] for a in top3])), 2) if top3 else 0.0

        overlay_chart = []
        for day_i in range(w):
            row: Dict[str, Any] = {
                "day": f"D-{w - 1 - day_i}" if day_i < w - 1 else "Today",
                "today_pct": round(float(today_rel[day_i]), 2),
            }
            for a in top3:
                row[f"analog_{a['rank']}_pct"] = a["path_rel_pct"][day_i]
            overlay_chart.append(row)

        return {
            "window_days": w,
            "today_start_date": dates[-w].strftime("%Y-%m-%d"),
            "today_end_date": dates[-1].strftime("%Y-%m-%d"),
            "overlay_chart": overlay_chart,
            "analogs": top3,
            "base_rate_summary": {
                "median_fwd_2w_pct": base_2w,
                "median_fwd_1m_pct": base_1m,
                "median_fwd_3m_pct": base_3m,
                "bias": "BULLISH_DRIFT" if base_1m > 0.5 else ("BEARISH_RISK" if base_1m < -0.5 else "RANGE_BOUND"),
            },
        }, tier_stat

    # ==========================================================================
    # 7. CAPITAL CYCLE 3.0 (SEC EDGAR XBRL + YFINANCE FALLBACK) & CROWDING SCORE
    # ==========================================================================
    @staticmethod
    def _extract_xbrl_capcycle_for_ticker(ticker: str) -> Optional[Dict[str, float]]:
        try:
            cik10 = SingleStockXRayEngine.resolve_cik(ticker)
            if not cik10:
                return None
            url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik10}.json"
            with httpx.Client(headers=SEC_EDGAR_HEADERS, timeout=12.0) as client:
                r = client.get(url)
                if r.status_code != 200:
                    return None
                facts = r.json().get("facts", {}).get("us-gaap", {})

            def _latest_annual(tag_names: List[str], is_flow: bool = True) -> List[Tuple[str, float]]:
                pts: Dict[str, Tuple[int, float]] = {}
                for tag in tag_names:
                    node = facts.get(tag)
                    if not node:
                        continue
                    for u in node.get("units", {}).get("USD", []):
                        form = str(u.get("form", ""))
                        if form not in ("10-K", "10-Q"):
                            continue
                        end_d = u.get("end")
                        start_d = u.get("start")
                        val = u.get("val")
                        if not end_d or val is None:
                            continue
                        days = 0
                        if start_d and is_flow:
                            try:
                                days = (datetime.strptime(end_d, "%Y-%m-%d") - datetime.strptime(start_d, "%Y-%m-%d")).days
                            except Exception:
                                days = 0
                            if not (340 <= days <= 385):
                                continue
                        elif not is_flow and form != "10-K":
                            continue
                        if end_d not in pts:
                            pts[end_d] = (days, float(val))
                return [(d, v[1]) for d, v in sorted(pts.items())]

            capex_s = _latest_annual(
                ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsForCapitalExpenditures", "CapitalExpendituresIncurredButNotYetPaid"],
                is_flow=True,
            )
            rd_s = _latest_annual(
                ["ResearchAndDevelopmentExpense", "ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost"],
                is_flow=True,
            )
            da_s = _latest_annual(
                ["DepreciationDepletionAndAmortization", "DepreciationAndAmortization", "Depreciation"],
                is_flow=True,
            )
            ebit_s = _latest_annual(["OperatingIncomeLoss"], is_flow=True)
            assets_s = _latest_annual(["Assets"], is_flow=False)
            debt_s = _latest_annual(["LongTermDebtNoncurrent", "LongTermDebt", "LongTermDebtAndCapitalLeaseObligations"], is_flow=False)
            eq_s = _latest_annual(["StockholdersEquity"], is_flow=False)

            if not assets_s or assets_s[-1][1] <= 0:
                return None

            curr_assets = assets_s[-1][1]
            curr_capex = abs(capex_s[-1][1]) if capex_s else 0.0
            curr_rd = max(0.0, rd_s[-1][1]) if rd_s else 0.0
            curr_da = abs(da_s[-1][1]) if da_s else 0.0

            capex_rd_pct = round(((curr_capex + curr_rd) / curr_assets) * 100.0, 2)
            da_pct = round((curr_da / curr_assets) * 100.0, 2)
            capex_to_da = round((curr_capex + curr_rd) / max(1e-6, curr_da), 2) if curr_da > 0 else 1.0

            marginal_roic_pct = 0.0
            roic_pct = 0.0
            if ebit_s:
                ebit_t = ebit_s[-1][1]
                debt_t = debt_s[-1][1] if debt_s else 0.0
                eq_t = eq_s[-1][1] if eq_s else (curr_assets * 0.4)
                ic_t = max(1e6, debt_t + eq_t)
                roic_pct = round(((ebit_t * 0.79) / ic_t) * 100.0, 2)
                if len(ebit_s) >= 2 and (len(eq_s) >= 2 or len(assets_s) >= 2):
                    ebit_prev = ebit_s[-2][1]
                    debt_p = debt_s[-2][1] if len(debt_s) >= 2 else debt_t
                    eq_p = eq_s[-2][1] if len(eq_s) >= 2 else (assets_s[-2][1] * 0.4)
                    ic_p = max(1e6, debt_p + eq_p)
                    d_ic = ic_t - ic_p
                    if abs(d_ic) > max(1e6, ic_t * 0.01):
                        raw_mroic = (((ebit_t - ebit_prev) * 0.79) / d_ic) * 100.0
                        marginal_roic_pct = round(float(np.clip(raw_mroic, -60.0, 80.0)), 2)
                    else:
                        marginal_roic_pct = roic_pct

            return {
                "capex_rd_to_assets_pct": capex_rd_pct,
                "da_to_assets_pct": da_pct,
                "capex_to_da_ratio": capex_to_da,
                "marginal_roic_pct": marginal_roic_pct,
                "roic_pct": roic_pct,
            }
        except Exception:
            return None

    @staticmethod
    def _extract_yf_capcycle_for_ticker(ticker: str) -> Optional[Dict[str, float]]:
        """Secondary real financial fallback via yfinance statements if XBRL tags are absent."""
        try:
            t_obj = yf.Ticker(ticker)
            bs = t_obj.balance_sheet
            cf = t_obj.cashflow
            inc = t_obj.income_stmt
            if bs is None or bs.empty:
                return None

            def _pick(df: pd.DataFrame, keys: List[str], idx_col: int = 0) -> float:
                if df is None or df.empty or idx_col >= len(df.columns):
                    return 0.0
                for k in keys:
                    if k in df.index:
                        v = df.loc[k].iloc[idx_col]
                        if pd.notna(v):
                            return float(v)
                return 0.0

            assets = _pick(bs, ["Total Assets"])
            if assets <= 0:
                return None
            capex = abs(_pick(cf, ["Capital Expenditure", "Purchase Of PPE"]))
            rd = max(0.0, _pick(inc, ["Research And Development"]))
            da = abs(_pick(cf, ["Depreciation And Amortization", "Depreciation"]))
            ebit_t = _pick(inc, ["Operating Income", "EBIT"])
            ebit_p = _pick(inc, ["Operating Income", "EBIT"], idx_col=1)
            debt_t = _pick(bs, ["Long Term Debt", "Total Debt"])
            eq_t = _pick(bs, ["Stockholders Equity", "Common Stock Equity"]) or (assets * 0.4)
            debt_p = _pick(bs, ["Long Term Debt", "Total Debt"], idx_col=1)
            eq_p = _pick(bs, ["Stockholders Equity", "Common Stock Equity"], idx_col=1) or (_pick(bs, ["Total Assets"], idx_col=1) * 0.4)

            ic_t = max(1e6, debt_t + eq_t)
            ic_p = max(1e6, debt_p + eq_p)
            roic = round(((ebit_t * 0.79) / ic_t) * 100.0, 2)
            d_ic = ic_t - ic_p
            if abs(d_ic) > max(1e6, ic_t * 0.01) and ebit_p != 0.0:
                mroic = round(float(np.clip((((ebit_t - ebit_p) * 0.79) / d_ic) * 100.0, -60.0, 80.0)), 2)
            else:
                mroic = roic

            return {
                "capex_rd_to_assets_pct": round(((capex + rd) / assets) * 100.0, 2),
                "da_to_assets_pct": round((da / assets) * 100.0, 2),
                "capex_to_da_ratio": round((capex + rd) / max(1e-6, da), 2) if da > 0 else 1.0,
                "marginal_roic_pct": mroic,
                "roic_pct": roic,
            }
        except Exception:
            return None

    @staticmethod
    def _compute_crowding_from_series(
        close_s: pd.Series,
        vol_s: Optional[pd.Series] = None,
        short_float_pct: Optional[float] = None,
    ) -> Dict[str, Any]:
        s = close_s.dropna()
        if len(s) < 60:
            return {
                "crowding_score": 50.0,
                "crowding_label": "MIDDLE_WAY_OPTIMAL",
                "mom_6m_pct": 0.0,
                "mom_12m_pct": 0.0,
                "dist_200d_pct": 0.0,
                "vol_flow_z": 0.0,
                "short_float_pct": short_float_pct,
            }

        curr = float(s.iloc[-1])
        mom_6m = ((curr / float(s.iloc[-min(len(s), 126)])) - 1.0) * 100.0
        mom_12m = ((curr / float(s.iloc[-min(len(s), 252)])) - 1.0) * 100.0
        sma200 = float(s.tail(200).mean())
        dist_200d = ((curr / max(1e-6, sma200)) - 1.0) * 100.0

        vol_flow_z = 0.0
        if vol_s is not None and len(vol_s.dropna()) >= 60:
            dv = (s * vol_s.reindex(s.index).ffill().fillna(0.0)).dropna()
            if len(dv) >= 60:
                m20 = float(dv.tail(20).mean())
                m120 = float(dv.tail(120).mean())
                s120 = float(dv.tail(120).std()) or max(1.0, m120 * 0.25)
                vol_flow_z = float(np.clip((m20 - m120) / s120, -2.5, 2.5))

        mom_score = float(np.clip(50.0 + (0.6 * mom_6m + 0.4 * mom_12m) * 1.1, 0.0, 100.0))
        sma_score = float(np.clip(50.0 + dist_200d * 2.2, 0.0, 100.0))
        flow_score = float(np.clip(50.0 + vol_flow_z * 20.0, 0.0, 100.0))
        if short_float_pct is not None and not math.isnan(short_float_pct):
            short_inv_score = float(np.clip(95.0 - short_float_pct * 4.5, 5.0, 95.0))
            crowding = 0.35 * mom_score + 0.25 * sma_score + 0.20 * flow_score + 0.20 * short_inv_score
        else:
            crowding = 0.45 * mom_score + 0.30 * sma_score + 0.25 * flow_score

        crowding_r = round(float(np.clip(crowding, 1.0, 99.0)), 1)
        if crowding_r > 80.0:
            label = "CROWDED_FRAGILE"
        elif crowding_r >= 30.0:
            label = "MIDDLE_WAY_OPTIMAL"
        elif crowding_r >= 20.0:
            label = "UNLOVED_TRANSITION"
        else:
            label = "DISTRESSED_UNLOVED"

        return {
            "crowding_score": crowding_r,
            "crowding_label": label,
            "mom_6m_pct": round(mom_6m, 1),
            "mom_12m_pct": round(mom_12m, 1),
            "dist_200d_pct": round(dist_200d, 1),
            "vol_flow_z": round(vol_flow_z, 2),
            "short_float_pct": round(float(short_float_pct), 2) if short_float_pct is not None else None,
        }

    @classmethod
    def refresh_sector_capcycle_cache(cls) -> Dict[str, Dict[str, float]]:
        """Refreshes and persists 11-GICS Sector Capital Cycle 3.0 metrics from SEC EDGAR."""
        sector_edgar: Dict[str, Dict[str, float]] = {}

        def _fetch_sec_one(item: Tuple[str, Dict[str, Any]]) -> Tuple[str, Dict[str, float]]:
            sec_name, cfg = item
            rows = []
            for tk in cfg["leaders"]:
                r = cls._extract_xbrl_capcycle_for_ticker(tk) or cls._extract_yf_capcycle_for_ticker(tk)
                if r:
                    rows.append(r)
            if not rows:
                return sec_name, {
                    "capex_rd_to_assets_pct": 0.0,
                    "da_to_assets_pct": 0.0,
                    "capex_to_da_ratio": 1.0,
                    "marginal_roic_pct": 0.0,
                    "roic_pct": 0.0,
                }
            return sec_name, {
                "capex_rd_to_assets_pct": round(float(np.median([x["capex_rd_to_assets_pct"] for x in rows])), 2),
                "da_to_assets_pct": round(float(np.median([x["da_to_assets_pct"] for x in rows])), 2),
                "capex_to_da_ratio": round(float(np.median([x["capex_to_da_ratio"] for x in rows])), 2),
                "marginal_roic_pct": round(float(np.median([x["marginal_roic_pct"] for x in rows])), 2),
                "roic_pct": round(float(np.median([x["roic_pct"] for x in rows])), 2),
            }

        with ThreadPoolExecutor(max_workers=4) as pool:
            for sec_n, agg in pool.map(_fetch_sec_one, list(SECTOR_CONFIG.items())):
                sector_edgar[sec_n] = agg
        try:
            StockCompressedStore.save_macro_liquidity_payload(
                _KEY_CAPCYCLE, {"as_of_utc": datetime.now(timezone.utc).isoformat(), "sectors": sector_edgar}
            )
        except Exception:
            pass
        return sector_edgar

    @classmethod
    def _compute_sector_capcycle_and_crowding(
        cls,
        closes: pd.DataFrame,
        volumes: pd.DataFrame,
        force_slow_refresh: bool = False,
        prefetched_db: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> Tuple[List[Dict[str, Any]], str]:
        """Computes 11 GICS sector Capital Cycle 3.0 (adaptive 14d/30d DB TTL) + live Crowding Scores."""
        ttl_sec = (14 * 86400) if is_active_earnings_season() else (30 * 86400)
        sector_edgar: Dict[str, Dict[str, float]] = {}
        tier_stat = "live_fetched"

        if not force_slow_refresh:
            try:
                cached = (
                    prefetched_db.get(_KEY_CAPCYCLE)
                    if prefetched_db is not None
                    else StockCompressedStore.get_macro_liquidity_payload(_KEY_CAPCYCLE, max_age_seconds=ttl_sec)
                )
                if cached and isinstance(cached.get("sectors"), dict) and len(cached["sectors"]) >= 8:
                    sector_edgar = cached["sectors"]
                    tier_stat = f"db_{ttl_sec // 86400}d"
            except Exception:
                pass

        if not sector_edgar:
            sector_edgar = cls.refresh_sector_capcycle_cache()

        raw_rows: List[Dict[str, Any]] = []
        for sec_name, cfg in SECTOR_CONFIG.items():
            etf = cfg["etf"]
            ed = sector_edgar.get(sec_name, {})
            c_s = closes[etf] if etf in closes.columns else pd.Series(dtype=float)
            v_s = volumes[etf] if (not volumes.empty and etf in volumes.columns) else None
            crowd = cls._compute_crowding_from_series(c_s, v_s)
            capex_rd = float(ed.get("capex_rd_to_assets_pct", 0.0))
            da_pct = float(ed.get("da_to_assets_pct", 0.0))
            m_roic = float(ed.get("marginal_roic_pct", 0.0))
            raw_rows.append({
                "sector": sec_name,
                "etf": etf,
                "leaders": cfg["leaders"],
                "capex_rd_to_assets_pct": capex_rd,
                "da_to_assets_pct": da_pct,
                "capex_to_da_ratio": float(ed.get("capex_to_da_ratio", 1.0)),
                "marginal_roic_pct": m_roic,
                "roic_pct": float(ed.get("roic_pct", 0.0)),
                **crowd,
            })

        cap_vals = [r["capex_rd_to_assets_pct"] for r in raw_rows]
        max_c, min_c = max(cap_vals), min(cap_vals)
        span_c = max(0.5, max_c - min_c)

        for r in raw_rows:
            discipline_pct = 100.0 * (1.0 - (r["capex_rd_to_assets_pct"] - min_c) / span_c)
            mroic_bonus = float(np.clip(50.0 + r["marginal_roic_pct"] * 1.2, 0.0, 100.0))
            scarcity = round(float(np.clip(0.60 * discipline_pct + 0.40 * mroic_bonus, 5.0, 98.0)), 1)
            r["capital_scarcity_score"] = scarcity
            if scarcity >= 60.0 and r["marginal_roic_pct"] >= 0:
                r["capital_cycle_regime"] = "CAPITAL_SCARCE"
            elif scarcity <= 40.0 or r["capex_to_da_ratio"] > 1.8:
                r["capital_cycle_regime"] = "CAPITAL_ABUNDANT"
            else:
                r["capital_cycle_regime"] = "BALANCED_CYCLE"
            r["sweet_spot"] = bool(r["capital_scarcity_score"] >= 55.0 and 30.0 <= r["crowding_score"] <= 70.0)

        raw_rows.sort(key=lambda x: x["capital_scarcity_score"], reverse=True)
        return raw_rows, tier_stat

    @classmethod
    def compute_stock_overlay(cls, ticker: str) -> Dict[str, Any]:
        clean_t = ticker.strip().upper()
        cache_key = f"vp_stock_overlay_{clean_t}"
        try:
            cached = StockCompressedStore.get_macro_liquidity_payload(cache_key, max_age_seconds=21600)
            if cached and cached.get("ticker") == clean_t:
                return cached
        except Exception:
            pass

        capcycle = cls._extract_xbrl_capcycle_for_ticker(clean_t) or cls._extract_yf_capcycle_for_ticker(clean_t)
        close_s = pd.Series(dtype=float)
        vol_s = pd.Series(dtype=float)
        short_float_pct: Optional[float] = None

        try:
            t_obj = yf.Ticker(clean_t)
            hist = t_obj.history(period="1y", interval="1d", auto_adjust=True)
            if not hist.empty:
                close_s = hist["Close"].dropna()
                vol_s = hist["Volume"].dropna()
            try:
                info = t_obj.info or {}
                sp = info.get("shortPercentOfFloat")
                if sp is not None:
                    short_float_pct = float(sp) * 100.0 if float(sp) <= 1.0 else float(sp)
            except Exception:
                pass
        except Exception:
            pass

        if capcycle is None:
            capcycle = {
                "capex_rd_to_assets_pct": 0.0,
                "da_to_assets_pct": 0.0,
                "capex_to_da_ratio": 0.0,
                "marginal_roic_pct": 0.0,
                "roic_pct": 0.0,
            }

        crowd = cls._compute_crowding_from_series(close_s, vol_s, short_float_pct=short_float_pct)

        lppl_signal = "NONE"
        lppl_conf = 0.0
        lppl_tc = None
        if len(close_s) >= 95:
            lp_res = cls._fit_lppl_window(np.log(close_s.tail(min(len(close_s), 150)).values.astype(np.float64)))
            if lp_res and lp_res["is_valid"]:
                lppl_signal = lp_res["signal_type"]
                lppl_conf = round(lp_res["r2"] * 100.0, 1)
                lppl_tc = lp_res["tc_days_ahead"]

        if capcycle["capex_rd_to_assets_pct"] <= 5.5 and capcycle["marginal_roic_pct"] > 5.0:
            cycle_regime = "CAPITAL_SCARCE"
        elif capcycle["capex_rd_to_assets_pct"] > 12.0 and capcycle["marginal_roic_pct"] < 5.0:
            cycle_regime = "CAPITAL_ABUNDANT"
        else:
            cycle_regime = "BALANCED_CYCLE"

        res = _sanitize_floats({
            "ticker": clean_t,
            "as_of_utc": datetime.now(timezone.utc).isoformat(),
            "capital_cycle_regime": cycle_regime,
            **capcycle,
            **crowd,
            "lppl_signal": lppl_signal,
            "lppl_confidence_pct": lppl_conf,
            "lppl_tc_days": lppl_tc,
            "source": "SEC EDGAR XBRL + Live Market OHLCV",
        })
        try:
            StockCompressedStore.save_macro_liquidity_payload(cache_key, res)
        except Exception:
            pass
        return res

    # ==========================================================================
    # 8. PROJECT-GLOBAL ALIGNMENT & PLAIN-ENGLISH GUIDES
    # ==========================================================================
    @staticmethod
    def _build_global_context_and_guides(
        macro_and_liq: Dict[str, Any],
        lppl_alerts: List[Dict[str, Any]],
        breadth_squeeze: Dict[str, Any],
        dtw_analogs: Dict[str, Any],
        sector_matrix: List[Dict[str, Any]],
        precomputed_gms: Optional[Dict[str, Any]] = None,
    ) -> Tuple[Dict[str, Any], Dict[str, str]]:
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

        reg = gms.get("regime", {})
        g_liq = gms.get("liquidity", {})
        plumb = gms.get("volatility_and_plumbing", {})

        active_regime = str(reg.get("active_regime_label", "DEFLATION")).upper()
        active_quad = str(reg.get("hedgeye_monthly_quad_label", "Quad 4"))
        fwd_quad = str(reg.get("hedgeye_forward_1q", "QUAD_4")).replace("_", " ").title()
        throttle_pct = float(reg.get("macro_throttle_pct", 25.0))
        net_liq_bn = float(g_liq.get("net_liquidity_usd_bn", 0.0))
        accord_prob = float(plumb.get("accord_2_0_probability_pct", 0.0))

        mr = macro_and_liq.get("macro_risk", {})
        vp_score = float(mr.get("score", 50.0))
        vp_reg = str(mr.get("regime", "NEUTRAL"))
        lei = macro_and_liq.get("lei_diffusion", {})
        oecd = lei.get("oecd_cli_g10", {})
        liq = macro_and_liq.get("liquidity", {})
        bcfi = liq.get("bcfi", {})

        is_bull_global = active_regime in ("GOLDILOCKS", "REFLATION") or ("1" in active_quad or "2" in active_quad)
        is_bear_global = active_regime in ("DEFLATION", "INFLATION", "STAGFLATION") or ("3" in active_quad or "4" in active_quad)
        aligned = (is_bull_global and vp_score >= 60.0) or (is_bear_global and vp_score < 60.0)
        alignment_status = "ALIGNED" if aligned else "DIVERGENT"

        if aligned and vp_score < 45.0:
            reconciliation_summary = (
                f"Both systems agree on defensive posture: Global Macro ({active_regime} / {active_quad}, "
                f"Throttle {throttle_pct:.0f}%) aligns with VP Macro Risk at {vp_score:.1f}/100 (RISK_OFF)."
            )
        elif aligned:
            reconciliation_summary = (
                f"Global Macro ({active_regime} / {active_quad}) and VP Macro Risk ({vp_score:.1f}/100, {vp_reg}) "
                "agree on the prevailing cyclical bias."
            )
        else:
            reconciliation_summary = (
                f"Cross-model divergence: Global Macro sits in {active_regime} ({active_quad}), while VP's forward-looking "
                f"LEI + Hierarchy of Money score reads {vp_score:.1f}/100 ({vp_reg}). Size positions cautiously."
            )

        global_context = {
            "active_regime_label": active_regime,
            "hedgeye_monthly_quad_label": active_quad,
            "forward_1q_quad": fwd_quad,
            "macro_throttle_pct": throttle_pct,
            "us_net_liquidity_usd_bn": round(net_liq_bn, 1),
            "accord_2_0_probability_pct": round(accord_prob, 1),
            "alignment_status": alignment_status,
            "reconciliation_summary": reconciliation_summary,
        }

        # Dynamic Plain-English Guides for every scorecard
        active_lppl = [a for a in lppl_alerts if a.get("signal") != "NONE"]
        lppl_summary = (
            f"{len(active_lppl)} asset(s) showing super-exponential climax ({', '.join(a['ticker'] + ':' + a['signal'] for a in active_lppl[:3])})."
            if active_lppl
            else "No index or sector is currently in an extreme parabolic bubble or crash selloff."
        )
        sweet_sectors = [s["sector"] for s in sector_matrix if s.get("sweet_spot")]
        dtw_b = dtw_analogs.get("base_rate_summary") or {}

        guides = {
            "macro_risk": (
                f"Score {vp_score:.1f}/100 ({vp_reg.replace('_', ' ')}): Combines US & Global growth momentum, excess money, "
                f"central bank rate cuts, and credit calm. Rising above 60 means tailwinds for stocks; below 45 warns to raise cash and hedges."
            ),
            "mehrling_multiplier": (
                f"Safety buffer is {liq.get('mehrling_multiplier', 0.0):+.2f}σ: Tracks bank reserves, repo collateral, and bond volatility (^MOVE). "
                "Rising numbers mean plumbing is flush; falling deeply negative warns of sudden liquidity squeezes."
            ),
            "bcfi": (
                f"{bcfi.get('bcfi_easing_pct', 0)}% ({bcfi.get('easing_count', 0)}/{bcfi.get('total_banks', 9)}) central banks cut rates over 6M: "
                "Rising toward 100% signals synchronized global rate cuts supporting assets; falling near 0% means tight global borrowing costs."
            ),
            "excess_liquidity": (
                f"Spread Z-score is {liq.get('excess_liquidity_z', 0.0):+.2f}σ ({liq.get('excess_liquidity_yoy_pct', 0.0):+.1f}% YoY): "
                "Measures money growth left over after real economic activity. Rising = extra cash chasing stocks/gold; falling = liquidity starvation."
            ),
            "lei_diffusion": (
                f"US Growth LEI {lei.get('growth_diffusion_pct', 0):.0f}% vs Inflation {lei.get('inflation_diffusion_pct', 0):.0f}% positive: "
                "Shows how many forward-looking US indicators are speeding up vs slowing down over a smoothed 3-month pace."
            ),
            "oecd_cli": (
                f"{oecd.get('global_cli_diffusion_pct', 50):.0f}% ({oecd.get('rising_count', 0)}/{oecd.get('total_economies', 10)}) G10+ economies accelerating: "
                "Rising diffusion confirms synchronized world factory/trade growth; falling warns of global slowdown."
            ),
            "lppl": lppl_summary + " High confidence with near t_c window warns a crowded trend is running out of buyers or sellers.",
            "breadth_squeeze": (
                f"{breadth_squeeze.get('pct_above_50d_sma', 50):.1f}% of leaders above 50D average; VP Thrust {breadth_squeeze.get('vp_thrust_z', 0):+.2f}σ. "
                "Thrust dropping below -2.0σ or Autocorrelation above 0.45 during selloffs spots panic forced-liquidation buying bottoms."
            ),
            "dtw_analogs": (
                f"Past 30-day market shape matches historical regimes with median {dtw_b.get('median_fwd_1m_pct', 0):+.1f}% (+1M) return. "
                "High similarity gives statistical odds for the next 2–12 weeks based on how comparable tape resolved."
            ),
            "capital_cycle": (
                f"{len(sweet_sectors)} sector(s) currently sit in the Capital Scarce + Middle Way zone"
                f"{' (' + ', '.join(sweet_sectors[:3]) + ')' if sweet_sectors else ''}. "
                "Industries investing less in capex while earning rising marginal returns typically outperform over 2–3 years."
            ),
        }
        return global_context, guides

    @classmethod
    def get_vp_summary_for_global_state(cls) -> Dict[str, Any]:
        """Ultra-fast RAM-first VP summary attached to GlobalMacroStateManager (zero circular fetches)."""
        try:
            snap = cls.get_cached_snapshot()
            if snap:
                mr = snap.get("macro_risk") or {}
                lei = snap.get("lei_diffusion") or {}
                oecd = lei.get("oecd_cli_g10") or {}
                liq = snap.get("liquidity") or {}
                bcfi = liq.get("bcfi") or {}
                ms = snap.get("breadth_squeeze") or {}
                return {
                    "as_of_date": snap.get("as_of_date"),
                    "macro_risk_score": mr.get("score"),
                    "macro_risk_regime": mr.get("regime"),
                    "lei_growth_diffusion_pct": lei.get("growth_diffusion_pct"),
                    "lei_inflation_diffusion_pct": lei.get("inflation_diffusion_pct"),
                    "oecd_g10_cli_diffusion_pct": oecd.get("global_cli_diffusion_pct", 50.0),
                    "excess_liquidity_z": liq.get("excess_liquidity_z"),
                    "bcfi_easing_pct": bcfi.get("bcfi_easing_pct"),
                    "mehrling_multiplier": liq.get("mehrling_multiplier"),
                    "breadth_divergence_z": ms.get("breadth_divergence_z"),
                    "vp_thrust_z": ms.get("vp_thrust_z"),
                    "vp_autocorrelation": ms.get("vp_autocorrelation"),
                    "narrow_breadth_warning": bool(ms.get("narrow_breadth_warning", False)),
                }
            return {}
        except Exception:
            return {}

    # ==========================================================================
    # 9. ORCHESTRATOR & PERSISTENCE
    # ==========================================================================
    @classmethod
    def compute_full_vp_payload(
        cls,
        force_slow_refresh: bool = False,
        precomputed_gms: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Computes all 6 Variant Perception engines cleanly using 5-Tier DB persistence."""
        t0 = time.perf_counter()
        all_tickers = sorted(set(
            LPPL_UNIVERSE
            + [c["etf"] for c in SECTOR_CONFIG.values()]
            + BREADTH_CONSTITUENTS
            + ["SPY", "RSP", "^MOVE"]
        ))

        cap_ttl = (14 * 86400) if is_active_earnings_season() else (30 * 86400)
        prefetched_db: Dict[str, Dict[str, Any]] = {}
        if not force_slow_refresh:
            prefetched_db = StockCompressedStore.get_macro_liquidity_payloads_batch({
                _KEY_SPY_ARCHIVE: 10 * 365 * 86400,
                _KEY_CAPCYCLE: cap_ttl,
                _KEY_FRED_MONTHLY: 7 * 86400,
                _KEY_OECD_CLI: 14 * 86400,
                _KEY_BIS_BCFI: 7 * 86400,
                _KEY_FRED_WEEKLY: 86400,
                _KEY_EQUITY_SUPPLY: 86400,
                _KEY_FRED_DAILY: 6 * 3600,
                _KEY_OHLCV_BATCH: 4 * 3600,
            })
        else:
            # Even during force_slow_refresh, keep immutable 2000-2025 SPY archive from DB
            prefetched_db = StockCompressedStore.get_macro_liquidity_payloads_batch({
                _KEY_SPY_ARCHIVE: 10 * 365 * 86400,
            })

        with ThreadPoolExecutor(max_workers=4) as pool:
            fred_fut = pool.submit(cls._fetch_fred_tiered, force_slow_refresh, prefetched_db)
            bcfi_fut = pool.submit(cls.get_global_cb_bcfi, force_slow_refresh, prefetched_db)
            oecd_fut = pool.submit(cls.get_oecd_g10_cli, force_slow_refresh, prefetched_db)
            yf_fut = pool.submit(cls._fetch_ohlcv_tiered, all_tickers, force_slow_refresh, prefetched_db)

            fred, fred_tiers = fred_fut.result()
            bcfi = bcfi_fut.result()
            oecd_cli = oecd_fut.result()
            closes, volumes, ohlcv_tier = yf_fut.result()

        spy_s = closes["SPY"].dropna() if "SPY" in closes.columns else pd.Series(dtype=float)
        move_s = closes["^MOVE"].dropna() if "^MOVE" in closes.columns else pd.Series(dtype=float)

        macro_and_liq = cls._compute_macro_and_liquidity(
            fred=fred,
            spy_close=spy_s,
            move_close=move_s,
            bcfi=bcfi,
            oecd_cli=oecd_cli,
        )
        macro_risk_score = float(macro_and_liq["macro_risk"]["score"])

        with ThreadPoolExecutor(max_workers=4) as pool:
            lppl_fut = pool.submit(cls._run_lppl_scanner, closes, macro_risk_score)
            struct_fut = pool.submit(cls._compute_market_structure, closes, volumes, force_slow_refresh, prefetched_db)
            dtw_fut = pool.submit(cls._compute_dtw_analogs, spy_s, prefetched_db)
            sec_fut = pool.submit(cls._compute_sector_capcycle_and_crowding, closes, volumes, force_slow_refresh, prefetched_db)

            lppl_alerts = lppl_fut.result()
            breadth_squeeze = struct_fut.result()
            dtw_analogs, spy_archive_tier = dtw_fut.result()
            sector_matrix, capcycle_tier = sec_fut.result()

        global_context, plain_guides = cls._build_global_context_and_guides(
            macro_and_liq=macro_and_liq,
            lppl_alerts=lppl_alerts,
            breadth_squeeze=breadth_squeeze,
            dtw_analogs=dtw_analogs,
            sector_matrix=sector_matrix,
            precomputed_gms=precomputed_gms,
        )

        db_cache_tiers = {
            "tier_0_spy_2000_archive": f"{spy_archive_tier} (permanent)",
            "tier_1_edgar_capcycle": f"{capcycle_tier} ({14 if is_active_earnings_season() else 30}d seasonal)",
            "tier_2_oecd_g10_cli": oecd_cli.get("_cache_tier", "db_14d"),
            "tier_2_bis_cb_bcfi": bcfi.get("_cache_tier", "db_7d"),
            "tier_2_fred_monthly": fred_tiers.get("fred_monthly_7d", "db_7d"),
            "tier_3_fred_weekly": fred_tiers.get("fred_weekly_24h", "db_24h"),
            "tier_3_sec_equity_supply": breadth_squeeze.get("equity_supply", {}).get("_cache_tier", "db_24h"),
            "tier_4_fred_daily": fred_tiers.get("fred_daily_6h", "db_6h"),
            "tier_4_market_ohlcv_15m": ohlcv_tier,
        }

        try:
            try:
                from app.quant_engine.labor_pmi_engine import LaborAndPMIEngine
            except ImportError:
                from backend.app.quant_engine.labor_pmi_engine import LaborAndPMIEngine
            labor_pmi_summary = LaborAndPMIEngine.get_summary_for_global_state()
        except Exception:
            labor_pmi_summary = {}

        zulauf_strip: Dict[str, Any] = {}
        try:
            try:
                from app.quant_engine.signals import compute_zulauf_cycle_strip
            except ImportError:
                from backend.app.quant_engine.signals import compute_zulauf_cycle_strip
            zulauf_strip = compute_zulauf_cycle_strip(["SPY", "QQQ", "SMH", "TLT", "GLD"])
        except Exception:
            zulauf_strip = {}

        elapsed_sec = round(time.perf_counter() - t0, 2)
        payload = _sanitize_floats({
            "status": "ok",
            "as_of_date": date.today().isoformat(),
            "as_of_utc": datetime.now(timezone.utc).isoformat(),
            "compute_time_sec": elapsed_sec,
            "global_macro_context": global_context,
            "labor_and_pmi": labor_pmi_summary,
            "plain_english_guides": plain_guides,
            "db_cache_tiers": db_cache_tiers,
            "macro_risk": macro_and_liq["macro_risk"],
            "lei_diffusion": macro_and_liq["lei_diffusion"],
            "liquidity": macro_and_liq["liquidity"],
            "lppl_alerts": lppl_alerts,
            "breadth_squeeze": breadth_squeeze,
            "dtw_analogs": dtw_analogs,
            "capital_cycle_vs_crowding": sector_matrix,
            "zulauf_cycle_momentum": zulauf_strip,
        })

        cls._persist_snapshot(payload)
        _VP_MEM_CACHE["payload"] = payload
        _VP_MEM_CACHE["ts"] = time.time()
        return payload

    @staticmethod
    def _persist_snapshot(payload: Dict[str, Any]) -> None:
        global _LAST_VP_PERSIST_HASH, _LAST_VP_PERSIST_DATE
        today = date.today()
        today_str = today.isoformat()
        sem_hash = compute_semantic_hash(payload)
        if _LAST_VP_PERSIST_HASH == sem_hash and _LAST_VP_PERSIST_DATE == today:
            logger.debug("[VPEngine] Skipped identical VPRadarSnapshot DB write (semantic hash unchanged today).")
            return

        payload_str = encode_compressed_json(payload)
        compact_daily_str = json.dumps({
            "as_of_date": today_str,
            "macro_risk": payload.get("macro_risk", {}),
            "global_macro_context": payload.get("global_macro_context", {}),
            "lppl_active": [
                {"ticker": a.get("ticker"), "signal": a.get("signal"), "confidence_pct": a.get("confidence_pct")}
                for a in (payload.get("lppl_alerts") or []) if a.get("signal") != "NONE"
            ],
        })
        mr = payload.get("macro_risk", {})
        lei = payload.get("lei_diffusion", {})
        liq = payload.get("liquidity", {})
        ms = payload.get("breadth_squeeze", {})
        bcfi = liq.get("bcfi", {})

        from sqlalchemy.orm import load_only
        with SessionLocal() as db:
            try:
                existing = {
                    r.id: r
                    for r in db.query(VPRadarSnapshot)
                    .options(load_only(VPRadarSnapshot.id))
                    .filter(VPRadarSnapshot.id.in_(["LATEST", today_str]))
                    .all()
                }
                for row_id in ("LATEST", today_str):
                    rec = existing.get(row_id)
                    if not rec:
                        rec = VPRadarSnapshot(id=row_id, as_of_date=today)
                        db.add(rec)
                    rec.as_of_date = today
                    rec.macro_risk_score = float(mr.get("score", 50.0))
                    rec.macro_risk_regime = str(mr.get("regime", "NEUTRAL"))
                    rec.lei_growth_diffusion = float(lei.get("growth_diffusion_pct", 50.0))
                    rec.lei_inflation_diffusion = float(lei.get("inflation_diffusion_pct", 50.0))
                    rec.excess_liquidity_z = float(liq.get("excess_liquidity_z", 0.0))
                    rec.bcfi_easing_pct = float(bcfi.get("bcfi_easing_pct", 50.0))
                    rec.mehrling_multiplier = float(liq.get("mehrling_multiplier", 0.0))
                    rec.breadth_divergence_z = float(ms.get("breadth_divergence_z", 0.0))
                    rec.vp_thrust_z = float(ms.get("vp_thrust_z", 0.0))
                    rec.vp_autocorrelation = float(ms.get("vp_autocorrelation", 0.0))
                    rec.payload_json = payload_str if row_id == "LATEST" else compact_daily_str
                    rec.updated_at = datetime.now(timezone.utc)
                db.commit()
                _LAST_VP_PERSIST_HASH = sem_hash
                _LAST_VP_PERSIST_DATE = today
                logger.info(f"[VPEngine] Persisted ZLIB VPRadarSnapshot (LATEST {len(payload_str)/1024:.1f}KB & {today_str}) to DB.")
            except Exception as e:
                db.rollback()
                logger.warning(f"[VPEngine] DB persist error: {e}")

    @classmethod
    def _ensure_zulauf_cycle(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        if not payload.get("zulauf_cycle_momentum"):
            try:
                try:
                    from app.quant_engine.signals import compute_zulauf_cycle_strip
                except ImportError:
                    from backend.app.quant_engine.signals import compute_zulauf_cycle_strip
                payload["zulauf_cycle_momentum"] = compute_zulauf_cycle_strip(["SPY", "QQQ", "SMH", "TLT", "GLD"])
            except Exception:
                payload["zulauf_cycle_momentum"] = {"tickers": []}
        return payload

    @classmethod
    def get_cached_snapshot(cls) -> Optional[Dict[str, Any]]:
        now = time.time()
        if _VP_MEM_CACHE["payload"] and (now - _VP_MEM_CACHE["ts"]) < 900.0:
            res = cls._ensure_zulauf_cycle(dict(_VP_MEM_CACHE["payload"]))
            res["refreshing"] = is_vp_refresh_running()
            return res

        with SessionLocal() as db:
            try:
                rec = db.query(VPRadarSnapshot).filter_by(id="LATEST").first()
                if rec and rec.payload_json:
                    payload = cls._ensure_zulauf_cycle(decode_compressed_json(rec.payload_json))
                    payload["refreshing"] = is_vp_refresh_running()
                    _VP_MEM_CACHE["payload"] = payload
                    _VP_MEM_CACHE["ts"] = now
                    return _sanitize_floats(payload)
            except Exception as e:
                logger.debug(f"[VPEngine] DB snapshot read notice: {e}")
        return None


async def refresh_vp_radar_async(force_slow: bool = False) -> Dict[str, Any]:
    """Runs complete Variant Perception engine inside asyncio.to_thread under an async lock."""
    lock = _get_vp_async_lock()
    if lock.locked():
        return {"status": "already_running"}
    async with lock:
        def _sync_work():
            with _VP_THREAD_LOCK:
                return VPEngine.compute_full_vp_payload(force_slow_refresh=force_slow)

        return await asyncio.to_thread(_sync_work)
