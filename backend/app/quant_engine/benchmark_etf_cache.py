"""
backend/app/quant_engine/benchmark_etf_cache.py
================================================
Production Technique 1 & 3:
1. Pre-Cache 26 Benchmark ETFs Daily (Saves ~4.5s on every stock analysis).
2. Database / In-Memory Pre-Warming on Backend Startup.
"""

import asyncio
import math
import os
import time
import logging
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional
import pandas as pd
import yfinance as yf

try:
    from app.db.stock_compressed_store import StockCompressedStore
except ImportError:
    from backend.app.db.stock_compressed_store import StockCompressedStore

logger = logging.getLogger("macropulse.benchmark_cache")

# Full 26 Benchmark ETFs used for OLS Alpha/Beta, Factor DNA, and Market Regimes
BENCHMARK_ETF_REGISTRY: Dict[str, str] = {
    # 11 GICS Sector SPDRs
    "XLK": "Technology Select Sector SPDR",
    "XLF": "Financial Select Sector SPDR",
    "XLE": "Energy Select Sector SPDR",
    "XLV": "Health Care Select Sector SPDR",
    "XLI": "Industrial Select Sector SPDR",
    "XLY": "Consumer Discretionary Select Sector SPDR",
    "XLP": "Consumer Staples Select Sector SPDR",
    "XLU": "Utilities Select Sector SPDR",
    "XLB": "Materials Select Sector SPDR",
    "XLRE": "Real Estate Select Sector SPDR",
    "XLC": "Communication Services Select Sector SPDR",
    # 8 Style Factor ETFs
    "MTUM": "iShares MSCI USA Momentum Factor ETF",
    "IWF": "iShares Russell 1000 Growth ETF",
    "IWD": "iShares Russell 1000 Value ETF",
    "QUAL": "iShares MSCI USA Quality Factor ETF",
    "SPHB": "Invesco S&P 500 High Beta ETF",
    "SPLV": "Invesco S&P 500 Low Volatility ETF",
    "IWM": "iShares Russell 2000 ETF",
    "QQQ": "Invesco QQQ Trust (Mega-Cap Tech)",
    # Macro, Treasury, Inflation, Commodities & Vol Benchmarks
    "SPY": "SPDR S&P 500 ETF Trust (Market Beta)",
    "VT": "Vanguard Total World Stock ETF (Global Equities Core)",
    "TLT": "iShares 20+ Year Treasury Bond ETF",
    "IEF": "iShares 7-10 Year Treasury Bond ETF",
    "SHY": "iShares 1-3 Year Treasury Bond ETF",
    "TIP": "iShares TIPS Bond ETF (Real Yields)",
    "UUP": "Invesco DB US Dollar Index Bullish Fund",
    "USO": "United States Oil Fund",
    "PDBC": "Invesco Optimum Yield Diversified Commodity ETF",
    "GLD": "SPDR Gold Shares (Debasement Anchor)",
    "SLV": "iShares Silver Trust",
    "VIXY": "ProShares VIX Short-Term Futures ETF",
    "VNQ": "Vanguard Real Estate ETF",
}

_BENCHMARK_DB_CACHE_KEY = "benchmark_etf_26_daily_v1"

# In-memory storage for high-speed sub-millisecond lookups
_IN_MEMORY_BENCHMARK_CLOSES: pd.DataFrame = pd.DataFrame()
_LAST_WARMED_TIMESTAMP: float = 0.0
CACHE_EXPIRY_SECONDS = 12 * 3600  # 12 Hours TTL


def _serialize_closes_df(closes: pd.DataFrame) -> Dict[str, Any]:
    dates = [
        idx.strftime("%Y-%m-%d") if hasattr(idx, "strftime") else str(idx)[:10]
        for idx in closes.index
    ]
    series: Dict[str, List[Optional[float]]] = {}
    for col in closes.columns:
        vals: List[Optional[float]] = []
        for v in closes[col].tolist():
            try:
                fv = float(v)
                vals.append(round(fv, 4) if not (math.isnan(fv) or math.isinf(fv)) else None)
            except Exception:
                vals.append(None)
        series[str(col)] = vals
    return {
        "saved_at_ts": time.time(),
        "dates": dates,
        "series": series,
    }


def _deserialize_closes_df(payload: Dict[str, Any]) -> pd.DataFrame:
    dates = payload.get("dates") or []
    series = payload.get("series") or {}
    if not dates or not series:
        return pd.DataFrame()
    df = pd.DataFrame(series, index=pd.to_datetime(dates))
    df.sort_index(inplace=True)
    return df


class BenchmarkETFCacheManager:
    """Manages pre-warmed benchmark ETF close prices backed by RAM + Neon Postgres."""

    @classmethod
    async def warm_cache(cls) -> bool:
        """Fetches all 26 benchmark ETFs at application startup or on scheduled refresh."""
        return await asyncio.to_thread(cls.warm_cache_sync)

    @classmethod
    def _try_hydrate_from_db(cls) -> bool:
        """Hydrates the 26-ETF DataFrame from Neon Postgres (<15ms) if fresh (<12h)."""
        global _IN_MEMORY_BENCHMARK_CLOSES, _LAST_WARMED_TIMESTAMP
        try:
            db_payload = StockCompressedStore.get_macro_liquidity_payload(
                _BENCHMARK_DB_CACHE_KEY, max_age_seconds=CACHE_EXPIRY_SECONDS
            )
            if isinstance(db_payload, dict) and db_payload.get("series"):
                df = _deserialize_closes_df(db_payload)
                if not df.empty:
                    _IN_MEMORY_BENCHMARK_CLOSES = df
                    _LAST_WARMED_TIMESTAMP = float(db_payload.get("saved_at_ts") or time.time())
                    logger.info(
                        f"[BenchmarkCache] Hydrated {df.shape[1]} benchmark ETFs ({len(df)} rows) from Postgres cache."
                    )
                    return True
        except Exception as e:
            logger.debug(f"[BenchmarkCache] DB hydration skipped: {e}")
        return False

    @classmethod
    def warm_cache_sync(cls, force: bool = False) -> bool:
        """
        Hydrates from Postgres when fresh (<12h); on expiry, loads stale 30d history,
        fetches only trailing `5d` incrementally for already-cached tickers (plus `2y`
        for newly added missing tickers like VT), and merges without overwriting settled history.
        """
        global _IN_MEMORY_BENCHMARK_CLOSES, _LAST_WARMED_TIMESTAMP
        if not force and cls._try_hydrate_from_db():
            return True

        t0 = time.perf_counter()
        tickers = list(BENCHMARK_ETF_REGISTRY.keys())

        # Attempt to preserve settled history from stale DB cache (up to 30 days)
        stale_df = pd.DataFrame()
        try:
            stale_payload = StockCompressedStore.get_macro_liquidity_payload(
                _BENCHMARK_DB_CACHE_KEY, max_age_seconds=30 * 86400
            )
            if isinstance(stale_payload, dict) and stale_payload.get("series"):
                stale_df = _deserialize_closes_df(stale_payload)
        except Exception:
            stale_df = pd.DataFrame()

        try:
            if not stale_df.empty and len(stale_df) >= 60:
                missing_tks = [t for t in tickers if t not in stale_df.columns or stale_df[t].dropna().empty]
                existing_tks = [t for t in tickers if t not in missing_tks]
                merged = stale_df.copy()

                if existing_tks:
                    raw_inc = yf.download(existing_tks, period="5d", interval="1d", progress=False, auto_adjust=True)
                    c_inc = raw_inc["Close"] if isinstance(raw_inc.columns, pd.MultiIndex) else (raw_inc[["Close"]].rename(columns={"Close": existing_tks[0]}) if "Close" in raw_inc else raw_inc)
                    if isinstance(c_inc, pd.DataFrame) and not c_inc.empty:
                        merged = c_inc.combine_first(merged)
                if missing_tks:
                    logger.info(f"[BenchmarkCache] Backfilling newly registered tickers {missing_tks} (2y)...")
                    raw_miss = yf.download(missing_tks, period="2y", interval="1d", progress=False, auto_adjust=True)
                    c_miss = raw_miss["Close"] if isinstance(raw_miss.columns, pd.MultiIndex) else (raw_miss[["Close"]].rename(columns={"Close": missing_tks[0]}) if "Close" in raw_miss else raw_miss)
                    if isinstance(c_miss, pd.DataFrame) and not c_miss.empty:
                        merged = c_miss.combine_first(merged)
                closes = merged.sort_index()
            else:
                logger.info("[BenchmarkCache] Cold warming 26+ Benchmark ETFs (2y) from Yahoo Finance...")
                raw_data = yf.download(tickers, period="2y", interval="1d", progress=False, auto_adjust=True)
                if isinstance(raw_data.columns, pd.MultiIndex):
                    closes = raw_data["Close"]
                elif "Close" in raw_data:
                    closes = raw_data[["Close"]]
                else:
                    closes = raw_data

            if not closes.empty:
                _IN_MEMORY_BENCHMARK_CLOSES = closes.copy()
                _LAST_WARMED_TIMESTAMP = time.time()
                try:
                    StockCompressedStore.save_macro_liquidity_payload(
                        _BENCHMARK_DB_CACHE_KEY, _serialize_closes_df(closes)
                    )
                except Exception as db_err:
                    logger.warning(f"[BenchmarkCache] Failed to persist benchmark ETFs to Postgres: {db_err}")
                elapsed = round(time.perf_counter() - t0, 2)
                logger.info(f"[BenchmarkCache] Pre-warmed & merged {closes.shape[1]} ETFs in {elapsed}s.")
                return True
        except Exception as e:
            logger.error(f"[BenchmarkCache] Error warming benchmark ETF cache: {e}")

        return False

    @classmethod
    def get_benchmark_closes(cls) -> pd.DataFrame:
        """Returns pre-warmed ETF closes from RAM (<0.1ms) -> Postgres (<15ms) -> Yahoo."""
        global _IN_MEMORY_BENCHMARK_CLOSES
        if not _IN_MEMORY_BENCHMARK_CLOSES.empty and not cls.is_stale():
            return _IN_MEMORY_BENCHMARK_CLOSES.copy()
        if cls._try_hydrate_from_db():
            return _IN_MEMORY_BENCHMARK_CLOSES.copy()
        logger.info("[BenchmarkCache] Cache miss in RAM/DB, executing on-demand warm...")
        cls.warm_cache_sync(force=True)
        if not _IN_MEMORY_BENCHMARK_CLOSES.empty:
            return _IN_MEMORY_BENCHMARK_CLOSES.copy()
        return pd.DataFrame()

    @classmethod
    def is_stale(cls) -> bool:
        """Checks if benchmark cache has exceeded 12 hours."""
        if _IN_MEMORY_BENCHMARK_CLOSES.empty:
            return True
        return (time.time() - _LAST_WARMED_TIMESTAMP) > CACHE_EXPIRY_SECONDS

    @classmethod
    def get_status(cls) -> Dict[str, Any]:
        return {
            "tickers_cached": len(BENCHMARK_ETF_REGISTRY),
            "is_warmed": not _IN_MEMORY_BENCHMARK_CLOSES.empty,
            "last_warmed_utc": (
                datetime.fromtimestamp(_LAST_WARMED_TIMESTAMP, timezone.utc).isoformat()
                if _LAST_WARMED_TIMESTAMP > 0
                else None
            ),
            "is_stale": cls.is_stale(),
        }

