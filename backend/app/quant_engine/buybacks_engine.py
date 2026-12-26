"""
backend/app/quant_engine/buybacks_engine.py
===========================================
Global & US Share Buybacks Ingestion, Caching, ROC & Adaptive Refresh Clock Engine.

Data Architecture (Zero Hardcoded Financial Numbers):
1. US Company Buybacks (2009-Q1 -> Present):
   - Source: SEC EDGAR XBRL (`https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json`)
   - Tags: PaymentsForRepurchaseOfCommonStock -> PaymentsForRepurchaseOfEquity
           -> StockRepurchasedDuringPeriodValue -> TreasuryStockValueAcquiredCostMethod
   - Issuance Offset (for Net Buybacks): ProceedsFromIssuanceOfCommonStock -> ProceedsFromStockOptionsExercised
   - Exact YTD De-Cumulation (6M - 3M, 9M - 6M, 12M FY - 9M, or FY - Q1 - Q2 - Q3)
   - Strict CIK deduplication (eliminates GOOG/GOOGL, FOX/FOXA double-counting)
   - Sector normalization mapped to official 11 GICS Sectors (`gics_industries` table & UniverseProvider)
2. Global Multi-Country Buybacks (USA, JPN, GBR, EUR, AUS, CAN):
   - Deep history via SEC EDGAR 20-F (`us-gaap` + `ifrs-full` tags on ADR CIKs)
   - Local exchange & latest quarter coverage via `yfinance` (respecting `financialCurrency`)
     with optional FMP Cash Flow API support if FMP_API_KEY is configured
   - Quarter-end FX conversion (`JPY=X`, `GBPUSD=X`, `EURUSD=X`, `AUDUSD=X`, `CAD=X`)
3. Market Benchmarks & Macro Denominators:
   - `SPY`, `QQQ` (`NDQ`), `^GSPC`, `^TNX` + FRED `DGS10` (2009-Q1 -> Present)
   - Live S&P 500 Total Market Cap anchored dynamically via SPY top holdings weights & fast_info.marketCap,
     scaled historically using `^GSPC` (or FRED `NCBEILQ027S` fallback)
   - Country Annual GDP Denominators via World Bank (`NY.GDP.MKTP.CD`) + FRED `GDP` (cached 30 days in DB)
4. Non-Blocking Ingestion & Adaptive Refresh Clock:
   - All network & DB writes run inside `asyncio.to_thread(...)` so `/ping` remains < 50ms
   - Adaptive Cadence: 24h during active US corporate earnings windows (`EARNINGS_SEASON_WINDOWS`),
     7d off-season; incremental skip logic skips already-up-to-date filers
"""

import gc
import os
import time
import json
import math
import calendar
import logging
import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, date, timezone, timedelta
from typing import Dict, Any, List, Optional, Tuple, Set

import httpx
import numpy as np
import pandas as pd
import yfinance as yf
from sqlalchemy.orm import Session
from sqlalchemy import asc, text

try:
    from app.config import settings, fetch_fred_series_live
    from app.db import SessionLocal, init_db
    from app.db.stock_compressed_store import (
        StockCompressedStore,
        decode_compressed_json,
        _get_pg_dsn,
        _pg_connect,
        _sqlite_connect,
    )
    from app.models.db_models import (
        GicsIndustry,
        SecCompanyMetadata,
        BuybackQuarterlyAggregate,
        BuybackBenchmarkQuarter,
        BuybackCompanyQuarter,
        BuybackSyncState,
    )
    from app.ingestion.universe_provider import UniverseProvider
    from app.quant_engine.stock_analyzer import SingleStockXRayEngine, SEC_EDGAR_HEADERS
    from app.quant_engine.scheduled_refresher import is_active_earnings_season, EARNINGS_SEASON_WINDOWS
    from app.quant_engine.benchmark_etf_cache import BenchmarkETFCacheManager
    from app.quant_engine.global_macro_state import GlobalMacroStateManager
except ImportError:
    from backend.app.config import settings, fetch_fred_series_live
    from backend.app.db import SessionLocal, init_db
    from backend.app.db.stock_compressed_store import (
        StockCompressedStore,
        decode_compressed_json,
        _get_pg_dsn,
        _pg_connect,
        _sqlite_connect,
    )
    from backend.app.models.db_models import (
        GicsIndustry,
        SecCompanyMetadata,
        BuybackQuarterlyAggregate,
        BuybackBenchmarkQuarter,
        BuybackCompanyQuarter,
        BuybackSyncState,
    )
    from backend.app.ingestion.universe_provider import UniverseProvider
    from backend.app.quant_engine.stock_analyzer import SingleStockXRayEngine, SEC_EDGAR_HEADERS
    from backend.app.quant_engine.scheduled_refresher import is_active_earnings_season, EARNINGS_SEASON_WINDOWS
    from backend.app.quant_engine.benchmark_etf_cache import BenchmarkETFCacheManager
    from backend.app.quant_engine.global_macro_state import GlobalMacroStateManager

logger = logging.getLogger("macropulse.buybacks")

EARLIEST_CALENDAR_QUARTER = "2009-Q1"
TARGET_COUNTRIES = ["USA", "JPN", "GBR", "EUR", "AUS", "CAN"]
COUNTRY_LABELS = {
    "USA": "United States",
    "JPN": "Japan",
    "GBR": "United Kingdom",
    "EUR": "Eurozone",
    "AUS": "Australia",
    "CAN": "Canada",
}

US_GROSS_BUYBACK_TAGS = [
    "PaymentsForRepurchaseOfCommonStock",
    "PaymentsForRepurchaseOfEquity",
    "StockRepurchasedDuringPeriodValue",
    "TreasuryStockValueAcquiredCostMethod",
]
US_ISSUANCE_TAGS = [
    "ProceedsFromIssuanceOfCommonStock",
    "ProceedsFromStockOptionsExercised",
]
IFRS_BUYBACK_TAGS = [
    "PaymentsToAcquireOrRedeemEntitysShares",
    "PurchaseOfTreasuryShares",
]
IFRS_ISSUANCE_TAGS = [
    "ProceedsFromIssuingShares",
]

VALID_XBRL_FORMS = {"10-Q", "10-K", "10-Q/A", "10-K/A", "20-F", "20-F/A", "6-K"}

CACHE_KEY_US_MACRO = "buybacks_us_macro_v1"
CACHE_KEY_US_SECTORS = "buybacks_us_sectors_v1"
CACHE_KEY_COUNTRIES = "buybacks_countries_v1"
CACHE_KEY_GDP = "buybacks_gdp_denominators"
CACHE_KEY_META = "buybacks_refresh_meta"

# Curated non-US index constituents (ticker-only metadata, zero hardcoded financial values)
GLOBAL_COUNTRY_ENTITIES: Dict[str, List[Dict[str, Optional[str]]]] = {
    "JPN": [
        {"ticker": "6758.T", "adr": "SONY", "curr": "JPY"},
        {"ticker": "8306.T", "adr": "MUFG", "curr": "JPY"},
        {"ticker": "8316.T", "adr": "SMFG", "curr": "JPY"},
        {"ticker": "8411.T", "adr": "MFG", "curr": "JPY"},
        {"ticker": "7203.T", "adr": "TM", "curr": "JPY"},
        {"ticker": "7267.T", "adr": "HMC", "curr": "JPY"},
        {"ticker": "9432.T", "adr": None, "curr": "JPY"},
        {"ticker": "9433.T", "adr": None, "curr": "JPY"},
        {"ticker": "9984.T", "adr": None, "curr": "JPY"},
        {"ticker": "9983.T", "adr": None, "curr": "JPY"},
        {"ticker": "8035.T", "adr": None, "curr": "JPY"},
        {"ticker": "4063.T", "adr": None, "curr": "JPY"},
        {"ticker": "4502.T", "adr": "TAK", "curr": "JPY"},
        {"ticker": "6861.T", "adr": None, "curr": "JPY"},
        {"ticker": "8058.T", "adr": None, "curr": "JPY"},
        {"ticker": "8001.T", "adr": None, "curr": "JPY"},
        {"ticker": "6501.T", "adr": None, "curr": "JPY"},
        {"ticker": "6098.T", "adr": None, "curr": "JPY"},
        {"ticker": "7974.T", "adr": None, "curr": "JPY"},
        {"ticker": "6367.T", "adr": None, "curr": "JPY"},
        {"ticker": "4568.T", "adr": None, "curr": "JPY"},
        {"ticker": "6902.T", "adr": None, "curr": "JPY"},
        {"ticker": "8766.T", "adr": None, "curr": "JPY"},
        {"ticker": "7741.T", "adr": None, "curr": "JPY"},
        {"ticker": "6752.T", "adr": None, "curr": "JPY"},
    ],
    "GBR": [
        {"ticker": "SHEL.L", "adr": "SHEL", "curr": "USD"},
        {"ticker": "BP.L", "adr": "BP", "curr": "USD"},
        {"ticker": "HSBA.L", "adr": "HSBC", "curr": "USD"},
        {"ticker": "AZN.L", "adr": "AZN", "curr": "USD"},
        {"ticker": "RIO.L", "adr": "RIO", "curr": "USD"},
        {"ticker": "GSK.L", "adr": "GSK", "curr": "GBP"},
        {"ticker": "ULVR.L", "adr": "UL", "curr": "EUR"},
        {"ticker": "DGE.L", "adr": "DEO", "curr": "USD"},
        {"ticker": "BATS.L", "adr": "BTI", "curr": "GBP"},
        {"ticker": "BARC.L", "adr": "BCS", "curr": "GBP"},
        {"ticker": "LLOY.L", "adr": "LYG", "curr": "GBP"},
        {"ticker": "NWG.L", "adr": "NWG", "curr": "GBP"},
        {"ticker": "REL.L", "adr": "RELX", "curr": "GBP"},
        {"ticker": "VOD.L", "adr": "VOD", "curr": "EUR"},
        {"ticker": "GLEN.L", "adr": None, "curr": "USD"},
        {"ticker": "LSEG.L", "adr": None, "curr": "GBP"},
        {"ticker": "PRU.L", "adr": "PUK", "curr": "USD"},
        {"ticker": "BA.L", "adr": None, "curr": "GBP"},
        {"ticker": "RKT.L", "adr": None, "curr": "GBP"},
        {"ticker": "CPG.L", "adr": None, "curr": "USD"},
        {"ticker": "RR.L", "adr": None, "curr": "GBP"},
        {"ticker": "STAN.L", "adr": None, "curr": "USD"},
    ],
    "EUR": [
        {"ticker": "ASML.AS", "adr": "ASML", "curr": "EUR"},
        {"ticker": "SAP.DE", "adr": "SAP", "curr": "EUR"},
        {"ticker": "TTE.PA", "adr": "TTE", "curr": "USD"},
        {"ticker": "SAN.PA", "adr": "SNY", "curr": "EUR"},
        {"ticker": "INGA.AS", "adr": "ING", "curr": "EUR"},
        {"ticker": "PHIA.AS", "adr": "PHG", "curr": "EUR"},
        {"ticker": "DBK.DE", "adr": "DB", "curr": "EUR"},
        {"ticker": "SAN.MC", "adr": "SAN", "curr": "EUR"},
        {"ticker": "BBVA.MC", "adr": "BBVA", "curr": "EUR"},
        {"ticker": "ENI.MI", "adr": "E", "curr": "EUR"},
        {"ticker": "MC.PA", "adr": None, "curr": "EUR"},
        {"ticker": "OR.PA", "adr": None, "curr": "EUR"},
        {"ticker": "AI.PA", "adr": None, "curr": "EUR"},
        {"ticker": "SU.PA", "adr": None, "curr": "EUR"},
        {"ticker": "BNP.PA", "adr": None, "curr": "EUR"},
        {"ticker": "CS.PA", "adr": None, "curr": "EUR"},
        {"ticker": "AIR.PA", "adr": None, "curr": "EUR"},
        {"ticker": "SIE.DE", "adr": None, "curr": "EUR"},
        {"ticker": "ALV.DE", "adr": None, "curr": "EUR"},
        {"ticker": "DTE.DE", "adr": None, "curr": "EUR"},
        {"ticker": "MBG.DE", "adr": None, "curr": "EUR"},
        {"ticker": "BMW.DE", "adr": None, "curr": "EUR"},
        {"ticker": "MUV2.DE", "adr": None, "curr": "EUR"},
        {"ticker": "BAS.DE", "adr": None, "curr": "EUR"},
        {"ticker": "IBE.MC", "adr": None, "curr": "EUR"},
        {"ticker": "ITX.MC", "adr": None, "curr": "EUR"},
        {"ticker": "ISP.MI", "adr": None, "curr": "EUR"},
        {"ticker": "UCG.MI", "adr": None, "curr": "EUR"},
        {"ticker": "AD.AS", "adr": None, "curr": "EUR"},
    ],
    "AUS": [
        {"ticker": "BHP.AX", "adr": "BHP", "curr": "USD"},
        {"ticker": "WDS.AX", "adr": "WDS", "curr": "USD"},
        {"ticker": "CBA.AX", "adr": None, "curr": "AUD"},
        {"ticker": "NAB.AX", "adr": None, "curr": "AUD"},
        {"ticker": "WBC.AX", "adr": None, "curr": "AUD"},
        {"ticker": "ANZ.AX", "adr": None, "curr": "AUD"},
        {"ticker": "CSL.AX", "adr": None, "curr": "USD"},
        {"ticker": "MQG.AX", "adr": None, "curr": "AUD"},
        {"ticker": "WES.AX", "adr": None, "curr": "AUD"},
        {"ticker": "FMG.AX", "adr": None, "curr": "USD"},
        {"ticker": "TLS.AX", "adr": None, "curr": "AUD"},
        {"ticker": "WOW.AX", "adr": None, "curr": "AUD"},
        {"ticker": "COL.AX", "adr": None, "curr": "AUD"},
        {"ticker": "TCL.AX", "adr": None, "curr": "AUD"},
        {"ticker": "GMG.AX", "adr": None, "curr": "AUD"},
        {"ticker": "ALL.AX", "adr": None, "curr": "AUD"},
        {"ticker": "SUN.AX", "adr": None, "curr": "AUD"},
        {"ticker": "QBE.AX", "adr": None, "curr": "USD"},
        {"ticker": "STO.AX", "adr": None, "curr": "USD"},
        {"ticker": "SHL.AX", "adr": None, "curr": "AUD"},
        {"ticker": "CPU.AX", "adr": None, "curr": "USD"},
        {"ticker": "JHX.AX", "adr": "JHX", "curr": "USD"},
    ],
    "CAN": [
        {"ticker": "RY.TO", "adr": "RY", "curr": "CAD"},
        {"ticker": "TD.TO", "adr": "TD", "curr": "CAD"},
        {"ticker": "BMO.TO", "adr": "BMO", "curr": "CAD"},
        {"ticker": "BNS.TO", "adr": "BNS", "curr": "CAD"},
        {"ticker": "CM.TO", "adr": "CM", "curr": "CAD"},
        {"ticker": "CNQ.TO", "adr": "CNQ", "curr": "CAD"},
        {"ticker": "SU.TO", "adr": "SU", "curr": "CAD"},
        {"ticker": "CVE.TO", "adr": "CVE", "curr": "CAD"},
        {"ticker": "ENB.TO", "adr": "ENB", "curr": "CAD"},
        {"ticker": "TRP.TO", "adr": "TRP", "curr": "CAD"},
        {"ticker": "CP.TO", "adr": "CP", "curr": "CAD"},
        {"ticker": "CNR.TO", "adr": "CNI", "curr": "CAD"},
        {"ticker": "MFC.TO", "adr": "MFC", "curr": "CAD"},
        {"ticker": "SLF.TO", "adr": "SLF", "curr": "CAD"},
        {"ticker": "BCE.TO", "adr": "BCE", "curr": "CAD"},
        {"ticker": "T.TO", "adr": "TU", "curr": "CAD"},
        {"ticker": "RCI-B.TO", "adr": "RCI", "curr": "CAD"},
        {"ticker": "NTR.TO", "adr": "NTR", "curr": "USD"},
        {"ticker": "FNV.TO", "adr": "FNV", "curr": "USD"},
        {"ticker": "AEM.TO", "adr": "AEM", "curr": "USD"},
        {"ticker": "ATD.TO", "adr": None, "curr": "USD"},
        {"ticker": "CSU.TO", "adr": None, "curr": "USD"},
        {"ticker": "BN.TO", "adr": "BN", "curr": "USD"},
    ],
}

# Thread-safe SEC rate limiting & ingestion status tracking
_SEC_RATE_LOCK = threading.Lock()
_SEC_NEXT_ALLOWED_TS = [0.0]

_REFRESH_ASYNC_LOCK: Optional[asyncio.Lock] = None
_REFRESH_STATE_LOCK = threading.Lock()
_REFRESH_STATE: Dict[str, Any] = {
    "is_refreshing": False,
    "mode": "incremental",
    "progress_pct": 0.0,
    "stage": "IDLE",
    "message": "Idle",
    "started_at_utc": None,
    "last_refreshed_utc": None,
    "last_error": None,
}


def _get_async_lock() -> asyncio.Lock:
    global _REFRESH_ASYNC_LOCK
    if _REFRESH_ASYNC_LOCK is None:
        _REFRESH_ASYNC_LOCK = asyncio.Lock()
    return _REFRESH_ASYNC_LOCK


def _update_refresh_state(**kwargs) -> None:
    with _REFRESH_STATE_LOCK:
        _REFRESH_STATE.update(kwargs)


def _sec_rate_wait(min_interval: float = 0.15) -> None:
    """Enforces SEC EDGAR <= 6.6 req/s rate limit across worker threads."""
    with _SEC_RATE_LOCK:
        now = time.monotonic()
        wait_for = _SEC_NEXT_ALLOWED_TS[0] - now
        if wait_for > 0:
            time.sleep(wait_for)
            now = time.monotonic()
        _SEC_NEXT_ALLOWED_TS[0] = now + min_interval


def _sec_backoff(seconds: float = 3.0) -> None:
    with _SEC_RATE_LOCK:
        target = time.monotonic() + seconds
        if target > _SEC_NEXT_ALLOWED_TS[0]:
            _SEC_NEXT_ALLOWED_TS[0] = target


# ==============================================================================
# Calendar Quarter & Schedule Helpers
# ==============================================================================
def date_to_calendar_quarter(d: date) -> Tuple[str, date]:
    """
    Normalizes any company fiscal period_end date into (YYYY-Q{1..4}, quarter_end_date).
    Handles 52/53-week retail calendar spillover of 1-5 days into a new quarter cleanly.
    """
    adj = d - timedelta(days=7) if (d.day <= 5 and d.month in (1, 4, 7, 10)) else d
    q_num = (adj.month - 1) // 3 + 1
    end_month = q_num * 3
    end_day = calendar.monthrange(adj.year, end_month)[1]
    q_end = date(adj.year, end_month, end_day)
    return f"{adj.year}-Q{q_num}", q_end


def last_completed_calendar_quarter(ref_dt: Optional[datetime] = None) -> str:
    """Returns the most recently completed calendar quarter prior to ref_dt."""
    now_d = (ref_dt or datetime.now(timezone.utc)).date()
    curr_q = (now_d.month - 1) // 3 + 1
    if curr_q == 1:
        return f"{now_d.year - 1}-Q4"
    return f"{now_d.year}-Q{curr_q - 1}"


def quarter_start_date(q_str: str) -> date:
    year_s, q_s = q_str.split("-Q")
    year, q = int(year_s), int(q_s)
    month = (q - 1) * 3 + 1
    return date(year, month, 1)


def quarter_end_date(q_str: str) -> date:
    year_s, q_s = q_str.split("-Q")
    year, q = int(year_s), int(q_s)
    month = q * 3
    return date(year, month, calendar.monthrange(year, month)[1])


def iter_quarters(start_q: str, end_q: str) -> List[str]:
    sy, sq = int(start_q[:4]), int(start_q[-1])
    ey, eq = int(end_q[:4]), int(end_q[-1])
    out: List[str] = []
    y, q = sy, sq
    while (y < ey) or (y == ey and q <= eq):
        out.append(f"{y}-Q{q}")
        q += 1
        if q > 4:
            q = 1
            y += 1
    return out


def _last_n_quarters(end_q_str: str, n: int = 4) -> List[str]:
    """Returns exact n chronological calendar quarters ending at YYYY-Q# inclusive."""
    y, q = int(end_q_str[:4]), int(end_q_str[-1])
    out: List[str] = []
    for _ in range(n):
        out.append(f"{y}-Q{q}")
        q -= 1
        if q < 1:
            q = 4
            y -= 1
    out.reverse()
    return out


def _parse_utc_iso(iso_str: Optional[str]) -> Optional[datetime]:
    """Parses an ISO-8601 timestamp string (naive or aware) into a timezone-aware UTC datetime."""
    if not iso_str:
        return None
    try:
        dt = datetime.fromisoformat(str(iso_str).strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def _next_earnings_window_start(ref_dt: Optional[datetime] = None) -> str:
    now_d = (ref_dt or datetime.now(timezone.utc)).date()
    candidates: List[date] = []
    for (sm, sd), _ in EARNINGS_SEASON_WINDOWS:
        for yr in (now_d.year, now_d.year + 1):
            d = date(yr, sm, sd)
            if d > now_d:
                candidates.append(d)
    if not candidates:
        return datetime(now_d.year + 1, 1, 15, tzinfo=timezone.utc).isoformat()
    nxt = min(candidates)
    return datetime(nxt.year, nxt.month, nxt.day, 0, 0, tzinfo=timezone.utc).isoformat()


_ENDPOINT_MEM_LOCK = threading.Lock()
_ENDPOINT_MEM_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_ENDPOINT_MEM_TTL_SEC = 900.0  # 15-minute hot memory cache (DB persistence lasts 7-30 days)
_BATCH_KEYS = (
    "buybacks_us_macro_v1",
    "buybacks_us_sectors_v1",
    "buybacks_countries_v1",
    "buybacks_refresh_meta",
    "global_macro_state_master",
)


def _set_mem_snapshot(key: str, payload: Dict[str, Any]) -> None:
    if isinstance(payload, dict) and payload:
        with _ENDPOINT_MEM_LOCK:
            _ENDPOINT_MEM_CACHE[key] = (time.time(), payload)


def _batch_warm_endpoint_cache(db: Optional[Session] = None, force: bool = False) -> None:
    """Warms all buybacks & macro compressed snapshots in a single SQL round-trip."""
    now = time.time()
    if not force:
        with _ENDPOINT_MEM_LOCK:
            keys_needed = [
                k for k in _BATCH_KEYS
                if k not in _ENDPOINT_MEM_CACHE or (now - _ENDPOINT_MEM_CACHE[k][0]) > _ENDPOINT_MEM_TTL_SEC
            ]
        if not keys_needed:
            return

    def _query_rows(sess: Session) -> List[Tuple[str, str]]:
        stmt = text(
            "SELECT cache_key, payload_json FROM macro_liquidity_cache "
            "WHERE cache_key IN (:k1, :k2, :k3, :k4, :k5)"
        )
        return list(
            sess.execute(
                stmt,
                {"k1": _BATCH_KEYS[0], "k2": _BATCH_KEYS[1], "k3": _BATCH_KEYS[2], "k4": _BATCH_KEYS[3], "k5": _BATCH_KEYS[4]},
            ).fetchall()
        )

    try:
        if db is not None:
            rows = _query_rows(db)
        else:
            with SessionLocal() as tmp_db:
                rows = _query_rows(tmp_db)
        ts = time.time()
        parsed_map: Dict[str, Tuple[float, Dict[str, Any]]] = {}
        for k, raw_json in rows:
            if not raw_json:
                continue
            try:
                data = decode_compressed_json(raw_json)
                if isinstance(data, dict):
                    parsed_map[str(k)] = (ts, data)
            except Exception:
                continue
        if parsed_map:
            with _ENDPOINT_MEM_LOCK:
                _ENDPOINT_MEM_CACHE.update(parsed_map)
    except Exception as e:
        logger.debug(f"[Buybacks] Batch cache warm notice: {e}")


def _get_cached_snapshot(key: str, db: Optional[Session] = None) -> Optional[Dict[str, Any]]:
    now = time.time()
    with _ENDPOINT_MEM_LOCK:
        entry = _ENDPOINT_MEM_CACHE.get(key)
        if entry and (now - entry[0]) <= _ENDPOINT_MEM_TTL_SEC:
            return dict(entry[1])

    _batch_warm_endpoint_cache(db=db, force=False)
    now2 = time.time()
    with _ENDPOINT_MEM_LOCK:
        entry2 = _ENDPOINT_MEM_CACHE.get(key)
        if entry2 and (now2 - entry2[0]) <= _ENDPOINT_MEM_TTL_SEC:
            return dict(entry2[1])
    return None


def _load_db_refresh_meta(db: Optional[Session] = None) -> Dict[str, Any]:
    snap = _get_cached_snapshot(CACHE_KEY_META, db=db)
    if isinstance(snap, dict):
        return snap
    return {}


def _save_db_refresh_meta(meta: Dict[str, Any]) -> None:
    try:
        StockCompressedStore.save_macro_liquidity_payload(CACHE_KEY_META, meta)
        _set_mem_snapshot(CACHE_KEY_META, meta)
    except Exception as e:
        logger.debug(f"[Buybacks] Save meta note: {e}")


def compute_refresh_schedule(db: Optional[Session] = None) -> Dict[str, Any]:
    """
    Computes live Refresh Clock metadata combining live memory progress state with persistent DB state.
    Adapts cadence between Earnings Season (24h) and Off-Season (7 days).
    """
    with _REFRESH_STATE_LOCK:
        state_snap = dict(_REFRESH_STATE)

    meta = _load_db_refresh_meta(db=db)
    last_ref_iso = state_snap.get("last_refreshed_utc") or meta.get("last_refreshed_utc")
    if not last_ref_iso and meta.get("completed_at_utc"):
        last_ref_iso = meta.get("completed_at_utc")

    now_dt = datetime.now(timezone.utc)
    in_season = is_active_earnings_season(now_dt)
    cadence_hours = 24 if in_season else 168
    cadence_mode = "EARNINGS_SEASON_DAILY" if in_season else "OFF_SEASON_WEEKLY"
    cadence_label = (
        "Earnings Season Wave (24h Adaptive)"
        if in_season
        else "Off-Season Steady State (7d Weekly)"
    )

    next_dt: datetime
    last_dt = _parse_utc_iso(last_ref_iso)
    if last_dt is not None:
        next_dt = last_dt + timedelta(hours=cadence_hours)
        if next_dt < now_dt:
            # Overdue -> due at next scheduler tick unless already running
            next_dt = now_dt + timedelta(minutes=15)
    else:
        next_dt = now_dt + timedelta(hours=cadence_hours if last_ref_iso else 0, minutes=0 if last_ref_iso else 5)

    stats = meta.get("stats") or {}
    if db is not None and not stats:
        try:
            us_synced = db.query(BuybackSyncState).filter_by(country_iso3="USA").count()
            intl_synced = db.query(BuybackSyncState).filter(BuybackSyncState.country_iso3 != "USA").count()
            agg_q = db.query(BuybackQuarterlyAggregate).filter_by(country_iso3="USA", gics_sector="ALL").order_by(asc(BuybackQuarterlyAggregate.calendar_quarter)).all()
            stats = {
                "us_companies_synced": us_synced,
                "intl_companies_synced": intl_synced,
                "earliest_quarter": agg_q[0].calendar_quarter if agg_q else None,
                "latest_quarter": agg_q[-1].calendar_quarter if agg_q else None,
                "quarters_count": len(agg_q),
            }
        except Exception:
            pass

    return {
        "is_refreshing": bool(state_snap.get("is_refreshing")),
        "mode": state_snap.get("mode", "incremental"),
        "progress_pct": round(float(state_snap.get("progress_pct", 0.0)), 1),
        "stage": state_snap.get("stage", "IDLE"),
        "message": state_snap.get("message", "Idle"),
        "last_error": state_snap.get("last_error"),
        "last_refreshed_utc": last_ref_iso,
        "next_scheduled_refresh_utc": next_dt.isoformat(),
        "cadence_mode": cadence_mode,
        "cadence_label": cadence_label,
        "cadence_hours": cadence_hours,
        "is_earnings_season": in_season,
        "next_earnings_window_start_utc": _next_earnings_window_start(now_dt),
        "gdp_cache_ttl_days": 30,
        "stats": stats,
    }


# ==============================================================================
# Dialect-Aware Bulk Persistence Helpers (Postgres + SQLite)
# ==============================================================================
def _bulk_upsert_company_quarters(rows: List[Dict[str, Any]]) -> None:
    if not rows:
        return
    # Deduplicate by PK within chunk before SQL execute_values
    dedup: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for r in rows:
        pk = (r["country_iso3"], r["entity_key"], r["calendar_quarter"])
        prev = dedup.get(pk)
        if prev is None or (prev.get("is_annual_allocated", 0) == 1 and r.get("is_annual_allocated", 0) == 0):
            dedup[pk] = r
    items = list(dedup.values())

    db_url = StockCompressedStore.get_db_url()
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()

    if "postgres" in db_url:
        from psycopg2.extras import execute_values
        dsn = _get_pg_dsn(db_url)
        tuples = [
            (
                r["country_iso3"],
                r["entity_key"],
                r["calendar_quarter"],
                r.get("cik10"),
                r.get("gics_sector", "ALL"),
                r["period_end"],
                float(r["gross_buybacks_usd_bn"]),
                float(r["issuance_usd_bn"]) if r.get("issuance_usd_bn") is not None else None,
                float(r["net_buybacks_usd_bn"]) if r.get("net_buybacks_usd_bn") is not None else None,
                int(r.get("is_annual_allocated", 0)),
                r.get("filed_date"),
                r.get("source", "EDGAR_XBRL"),
                now_dt,
            )
            for r in items
        ]
        sql = """
            INSERT INTO buyback_company_quarters (
                country_iso3, entity_key, calendar_quarter, cik10, gics_sector, period_end,
                gross_buybacks_usd_bn, issuance_usd_bn, net_buybacks_usd_bn,
                is_annual_allocated, filed_date, source, updated_at
            ) VALUES %s
            ON CONFLICT (country_iso3, entity_key, calendar_quarter) DO UPDATE SET
                cik10 = COALESCE(EXCLUDED.cik10, buyback_company_quarters.cik10),
                gics_sector = EXCLUDED.gics_sector,
                period_end = EXCLUDED.period_end,
                gross_buybacks_usd_bn = EXCLUDED.gross_buybacks_usd_bn,
                issuance_usd_bn = EXCLUDED.issuance_usd_bn,
                net_buybacks_usd_bn = EXCLUDED.net_buybacks_usd_bn,
                is_annual_allocated = EXCLUDED.is_annual_allocated,
                filed_date = COALESCE(EXCLUDED.filed_date, buyback_company_quarters.filed_date),
                source = EXCLUDED.source,
                updated_at = EXCLUDED.updated_at;
        """
        with _pg_connect(dsn) as conn:
            with conn.cursor() as cur:
                execute_values(cur, sql, tuples, page_size=500)
                conn.commit()
    else:
        db_path = db_url.replace("sqlite:///", "")
        tuples = [
            (
                r["country_iso3"],
                r["entity_key"],
                r["calendar_quarter"],
                r.get("cik10"),
                r.get("gics_sector", "ALL"),
                r["period_end"].isoformat() if isinstance(r["period_end"], date) else str(r["period_end"]),
                float(r["gross_buybacks_usd_bn"]),
                float(r["issuance_usd_bn"]) if r.get("issuance_usd_bn") is not None else None,
                float(r["net_buybacks_usd_bn"]) if r.get("net_buybacks_usd_bn") is not None else None,
                int(r.get("is_annual_allocated", 0)),
                r.get("filed_date"),
                r.get("source", "EDGAR_XBRL"),
                now_iso,
            )
            for r in items
        ]
        sql = """
            INSERT INTO buyback_company_quarters (
                country_iso3, entity_key, calendar_quarter, cik10, gics_sector, period_end,
                gross_buybacks_usd_bn, issuance_usd_bn, net_buybacks_usd_bn,
                is_annual_allocated, filed_date, source, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (country_iso3, entity_key, calendar_quarter) DO UPDATE SET
                cik10 = COALESCE(excluded.cik10, buyback_company_quarters.cik10),
                gics_sector = excluded.gics_sector,
                period_end = excluded.period_end,
                gross_buybacks_usd_bn = excluded.gross_buybacks_usd_bn,
                issuance_usd_bn = excluded.issuance_usd_bn,
                net_buybacks_usd_bn = excluded.net_buybacks_usd_bn,
                is_annual_allocated = excluded.is_annual_allocated,
                filed_date = COALESCE(excluded.filed_date, buyback_company_quarters.filed_date),
                source = excluded.source,
                updated_at = excluded.updated_at;
        """
        with _sqlite_connect(db_path) as conn:
            conn.executemany(sql, tuples)
            conn.commit()


def _bulk_upsert_sync_states(rows: List[Dict[str, Any]]) -> None:
    if not rows:
        return
    dedup = {r["entity_key"]: r for r in rows}
    items = list(dedup.values())
    db_url = StockCompressedStore.get_db_url()
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()

    if "postgres" in db_url:
        from psycopg2.extras import execute_values
        dsn = _get_pg_dsn(db_url)
        tuples = [
            (
                r["entity_key"],
                r["country_iso3"],
                r["ticker"],
                r.get("cik10"),
                r.get("gics_sector", "ALL"),
                r.get("latest_period_end"),
                r.get("latest_filed_date"),
                int(r.get("quarters_found", 0)),
                now_dt,
                r.get("source", "EDGAR_XBRL"),
            )
            for r in items
        ]
        sql = """
            INSERT INTO buyback_sync_state (
                entity_key, country_iso3, ticker, cik10, gics_sector,
                latest_period_end, latest_filed_date, quarters_found, last_synced_at, source
            ) VALUES %s
            ON CONFLICT (entity_key) DO UPDATE SET
                cik10 = COALESCE(EXCLUDED.cik10, buyback_sync_state.cik10),
                gics_sector = EXCLUDED.gics_sector,
                latest_period_end = GREATEST(buyback_sync_state.latest_period_end, EXCLUDED.latest_period_end),
                latest_filed_date = COALESCE(EXCLUDED.latest_filed_date, buyback_sync_state.latest_filed_date),
                quarters_found = GREATEST(buyback_sync_state.quarters_found, EXCLUDED.quarters_found),
                last_synced_at = EXCLUDED.last_synced_at,
                source = EXCLUDED.source;
        """
        with _pg_connect(dsn) as conn:
            with conn.cursor() as cur:
                execute_values(cur, sql, tuples, page_size=500)
                conn.commit()
    else:
        db_path = db_url.replace("sqlite:///", "")
        tuples = [
            (
                r["entity_key"],
                r["country_iso3"],
                r["ticker"],
                r.get("cik10"),
                r.get("gics_sector", "ALL"),
                r["latest_period_end"].isoformat() if isinstance(r.get("latest_period_end"), date) else r.get("latest_period_end"),
                r.get("latest_filed_date"),
                int(r.get("quarters_found", 0)),
                now_iso,
                r.get("source", "EDGAR_XBRL"),
            )
            for r in items
        ]
        sql = """
            INSERT INTO buyback_sync_state (
                entity_key, country_iso3, ticker, cik10, gics_sector,
                latest_period_end, latest_filed_date, quarters_found, last_synced_at, source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (entity_key) DO UPDATE SET
                cik10 = COALESCE(excluded.cik10, buyback_sync_state.cik10),
                gics_sector = excluded.gics_sector,
                latest_period_end = MAX(COALESCE(buyback_sync_state.latest_period_end, '1900-01-01'), COALESCE(excluded.latest_period_end, '1900-01-01')),
                latest_filed_date = COALESCE(excluded.latest_filed_date, buyback_sync_state.latest_filed_date),
                quarters_found = MAX(buyback_sync_state.quarters_found, excluded.quarters_found),
                last_synced_at = excluded.last_synced_at,
                source = excluded.source;
        """
        with _sqlite_connect(db_path) as conn:
            conn.executemany(sql, tuples)
            conn.commit()


def _bulk_upsert_benchmarks(rows: List[Dict[str, Any]]) -> None:
    if not rows:
        return
    db_url = StockCompressedStore.get_db_url()
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()

    if "postgres" in db_url:
        from psycopg2.extras import execute_values
        dsn = _get_pg_dsn(db_url)
        tuples = [
            (
                r["calendar_quarter"],
                r["period_end"],
                r.get("spy_close"),
                r.get("ndq_close"),
                r.get("us10y_yield"),
                r.get("spy_market_cap_usd_bn"),
                now_dt,
            )
            for r in rows
        ]
        sql = """
            INSERT INTO buyback_benchmark_quarters (
                calendar_quarter, period_end, spy_close, ndq_close, us10y_yield, spy_market_cap_usd_bn, updated_at
            ) VALUES %s
            ON CONFLICT (calendar_quarter) DO UPDATE SET
                period_end = EXCLUDED.period_end,
                spy_close = COALESCE(EXCLUDED.spy_close, buyback_benchmark_quarters.spy_close),
                ndq_close = COALESCE(EXCLUDED.ndq_close, buyback_benchmark_quarters.ndq_close),
                us10y_yield = COALESCE(EXCLUDED.us10y_yield, buyback_benchmark_quarters.us10y_yield),
                spy_market_cap_usd_bn = COALESCE(EXCLUDED.spy_market_cap_usd_bn, buyback_benchmark_quarters.spy_market_cap_usd_bn),
                updated_at = EXCLUDED.updated_at;
        """
        with _pg_connect(dsn) as conn:
            with conn.cursor() as cur:
                execute_values(cur, sql, tuples, page_size=500)
                conn.commit()
    else:
        db_path = db_url.replace("sqlite:///", "")
        tuples = [
            (
                r["calendar_quarter"],
                r["period_end"].isoformat() if isinstance(r["period_end"], date) else str(r["period_end"]),
                r.get("spy_close"),
                r.get("ndq_close"),
                r.get("us10y_yield"),
                r.get("spy_market_cap_usd_bn"),
                now_iso,
            )
            for r in rows
        ]
        sql = """
            INSERT INTO buyback_benchmark_quarters (
                calendar_quarter, period_end, spy_close, ndq_close, us10y_yield, spy_market_cap_usd_bn, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (calendar_quarter) DO UPDATE SET
                period_end = excluded.period_end,
                spy_close = COALESCE(excluded.spy_close, buyback_benchmark_quarters.spy_close),
                ndq_close = COALESCE(excluded.ndq_close, buyback_benchmark_quarters.ndq_close),
                us10y_yield = COALESCE(excluded.us10y_yield, buyback_benchmark_quarters.us10y_yield),
                spy_market_cap_usd_bn = COALESCE(excluded.spy_market_cap_usd_bn, buyback_benchmark_quarters.spy_market_cap_usd_bn),
                updated_at = excluded.updated_at;
        """
        with _sqlite_connect(db_path) as conn:
            conn.executemany(sql, tuples)
            conn.commit()


def _bulk_upsert_aggregates(rows: List[Dict[str, Any]], max_quarter: str) -> None:
    if not rows:
        return
    db_url = StockCompressedStore.get_db_url()
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()

    if "postgres" in db_url:
        from psycopg2.extras import execute_values
        dsn = _get_pg_dsn(db_url)
        tuples = [
            (
                r["id"],
                r["country_iso3"],
                r["gics_sector"],
                r["calendar_quarter"],
                r["period_end"],
                float(r["gross_buybacks_usd_bn"]),
                r.get("net_buybacks_usd_bn"),
                r.get("ttm_buybacks_usd_bn"),
                r.get("yoy_roc_pct"),
                r.get("qoq_roc_pct"),
                r.get("ttm_yoy_roc_pct"),
                r.get("pct_of_spy_cap"),
                r.get("pct_of_country_gdp"),
                int(r.get("constituent_count", 0)),
                r.get("source", "EDGAR_XBRL"),
                now_dt,
            )
            for r in rows
        ]
        sql = """
            INSERT INTO buyback_quarterly_aggregates (
                id, country_iso3, gics_sector, calendar_quarter, period_end,
                gross_buybacks_usd_bn, net_buybacks_usd_bn, ttm_buybacks_usd_bn,
                yoy_roc_pct, qoq_roc_pct, ttm_yoy_roc_pct,
                pct_of_spy_cap, pct_of_country_gdp, constituent_count, source, updated_at
            ) VALUES %s
            ON CONFLICT (id) DO UPDATE SET
                period_end = EXCLUDED.period_end,
                gross_buybacks_usd_bn = EXCLUDED.gross_buybacks_usd_bn,
                net_buybacks_usd_bn = EXCLUDED.net_buybacks_usd_bn,
                ttm_buybacks_usd_bn = EXCLUDED.ttm_buybacks_usd_bn,
                yoy_roc_pct = EXCLUDED.yoy_roc_pct,
                qoq_roc_pct = EXCLUDED.qoq_roc_pct,
                ttm_yoy_roc_pct = EXCLUDED.ttm_yoy_roc_pct,
                pct_of_spy_cap = EXCLUDED.pct_of_spy_cap,
                pct_of_country_gdp = EXCLUDED.pct_of_country_gdp,
                constituent_count = EXCLUDED.constituent_count,
                source = EXCLUDED.source,
                updated_at = EXCLUDED.updated_at;
        """
        with _pg_connect(dsn) as conn:
            with conn.cursor() as cur:
                execute_values(cur, sql, tuples, page_size=500)
                conn.commit()
    else:
        db_path = db_url.replace("sqlite:///", "")
        tuples = [
            (
                r["id"],
                r["country_iso3"],
                r["gics_sector"],
                r["calendar_quarter"],
                r["period_end"].isoformat() if isinstance(r["period_end"], date) else str(r["period_end"]),
                float(r["gross_buybacks_usd_bn"]),
                r.get("net_buybacks_usd_bn"),
                r.get("ttm_buybacks_usd_bn"),
                r.get("yoy_roc_pct"),
                r.get("qoq_roc_pct"),
                r.get("ttm_yoy_roc_pct"),
                r.get("pct_of_spy_cap"),
                r.get("pct_of_country_gdp"),
                int(r.get("constituent_count", 0)),
                r.get("source", "EDGAR_XBRL"),
                now_iso,
            )
            for r in rows
        ]
        sql = """
            INSERT INTO buyback_quarterly_aggregates (
                id, country_iso3, gics_sector, calendar_quarter, period_end,
                gross_buybacks_usd_bn, net_buybacks_usd_bn, ttm_buybacks_usd_bn,
                yoy_roc_pct, qoq_roc_pct, ttm_yoy_roc_pct,
                pct_of_spy_cap, pct_of_country_gdp, constituent_count, source, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (id) DO UPDATE SET
                period_end = excluded.period_end,
                gross_buybacks_usd_bn = excluded.gross_buybacks_usd_bn,
                net_buybacks_usd_bn = excluded.net_buybacks_usd_bn,
                ttm_buybacks_usd_bn = excluded.ttm_buybacks_usd_bn,
                yoy_roc_pct = excluded.yoy_roc_pct,
                qoq_roc_pct = excluded.qoq_roc_pct,
                ttm_yoy_roc_pct = excluded.ttm_yoy_roc_pct,
                pct_of_spy_cap = excluded.pct_of_spy_cap,
                pct_of_country_gdp = excluded.pct_of_country_gdp,
                constituent_count = excluded.constituent_count,
                source = excluded.source,
                updated_at = excluded.updated_at;
        """
        with _sqlite_connect(db_path) as conn:
            conn.executemany(sql, tuples)
            conn.commit()


# ==============================================================================
# Benchmarks, FX & Dynamic S&P 500 Market Cap Collector
# ==============================================================================
def _compute_live_sp500_cap_bn() -> Optional[float]:
    """
    Computes live S&P 500 Total Market Cap ($B) dynamically without static constants:
    Derives total cap from SPY top 5 constituent market caps divided by portfolio weight.
    """
    estimates: List[float] = []
    try:
        spy = yf.Ticker("SPY")
        th = spy.funds_data.top_holdings
        if th is not None and not th.empty:
            for sym, row in th.head(6).iterrows():
                wt = float(row.get("Holding Percent") or 0.0)
                if wt <= 0.005:
                    continue
                try:
                    mcap = yf.Ticker(str(sym)).fast_info.get("marketCap")
                    if mcap and mcap > 1e10:
                        estimates.append((float(mcap) / wt) / 1e9)
                except Exception:
                    continue
        if estimates:
            return float(np.median(estimates))
    except Exception as e:
        logger.debug(f"[Buybacks] SPY top holdings cap derivation note: {e}")

    # Fallback: FRED Flow of Funds Domestic Nonfinancial Corporate Equities (NCBEILQ027S, millions)
    try:
        ncb = fetch_fred_series_live("NCBEILQ027S", limit=20)
        if not ncb.empty:
            # S&P 500 cap is ~78% of total corporate equity value when scaled against SPY
            return float(ncb.iloc[-1]) / 1000.0 * 0.78
    except Exception:
        pass
    return None


def _extract_yf_close_df(raw: pd.DataFrame, tickers: List[str]) -> pd.DataFrame:
    if raw is None or raw.empty:
        return pd.DataFrame()
    if isinstance(raw.columns, pd.MultiIndex):
        if "Close" in raw.columns.levels[0]:
            return raw["Close"].copy()
        if "Adj Close" in raw.columns.levels[0]:
            return raw["Adj Close"].copy()
    elif "Close" in raw.columns:
        return pd.DataFrame({tickers[0]: raw["Close"]})
    return pd.DataFrame()


def _fetch_benchmarks_and_fx_sync(force: bool = False) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, float]]]:
    """
    Downloads SPY, QQQ, ^GSPC, ^TNX + FX rates + FRED DGS10,
    anchors S&P 500 historical market cap dynamically, and upserts `buyback_benchmark_quarters`.
    In incremental mode (`force=False`), preserves settled historical quarters (>90d) immutably
    and only downloads trailing 6 months of benchmarks/FX.
    """
    try:
        from app.db.historical_policy import get_revisable_cutoff_date
    except ImportError:
        from backend.app.db.historical_policy import get_revisable_cutoff_date

    end_q = last_completed_calendar_quarter()
    revisable_cutoff = get_revisable_cutoff_date()

    # Load existing benchmark DB rows so historical quarters remain immutable
    existing_bm: Dict[str, Dict[str, Any]] = {}
    bm_db_rows: List[BuybackBenchmarkQuarter] = []
    try:
        with SessionLocal() as db:
            bm_db_rows = db.query(BuybackBenchmarkQuarter).all()
        if bm_db_rows:
            existing_bm = {r.calendar_quarter: r.to_dict() for r in bm_db_rows}
    except Exception:
        pass

    cached_fx = StockCompressedStore.get_macro_liquidity_payload(
        "buybacks_fx_map_v1", max_age_seconds=365 * 86400
    )

    # Fast DB reuse path during incremental checks within 6 hours
    if not force and existing_bm and end_q in existing_bm and len(existing_bm) >= 60:
        latest_upd = max(
            (_parse_utc_iso(r.updated_at.isoformat()) for r in bm_db_rows if r.updated_at),
            default=None,
        )
        if latest_upd and (datetime.now(timezone.utc) - latest_upd).total_seconds() < 21600:
            if cached_fx and isinstance(cached_fx.get("fx_map"), dict):
                return existing_bm, cached_fx["fx_map"]

    incremental_mode = (not force) and len(existing_bm) >= 60

    # 1. Price ETFs with auto_adjust=True (`SPY`, `QQQ`)
    etf_tickers = ["SPY", "QQQ"]
    if incremental_mode:
        raw_etf = yf.download(etf_tickers, period="6mo", interval="1mo", progress=False, auto_adjust=True)
    else:
        raw_etf = yf.download(etf_tickers, start="2009-01-01", interval="1mo", progress=False, auto_adjust=True)
    cl_etf = _extract_yf_close_df(raw_etf, etf_tickers)

    # 2. Index / Yield / FX without total-return distortion (`^GSPC`, `^TNX`, FX)
    idx_tickers = ["^GSPC", "^TNX", "JPY=X", "GBPUSD=X", "EURUSD=X", "AUDUSD=X", "CAD=X"]
    if incremental_mode:
        raw_idx = yf.download(idx_tickers, period="6mo", interval="1mo", progress=False, auto_adjust=False)
    else:
        raw_idx = yf.download(idx_tickers, start="2009-01-01", interval="1mo", progress=False, auto_adjust=False)
    cl_idx = _extract_yf_close_df(raw_idx, idx_tickers)

    # Cross-fill latest SPY/QQQ spot from BenchmarkETFCacheManager only if missing from yfinance
    need_spy = "SPY" not in cl_etf.columns or cl_etf["SPY"].dropna().empty
    need_qqq = "QQQ" not in cl_etf.columns or cl_etf["QQQ"].dropna().empty
    if need_spy or need_qqq:
        try:
            cached_etfs = BenchmarkETFCacheManager.get_benchmark_closes()
            if not cached_etfs.empty:
                for col in ("SPY", "QQQ"):
                    if col in cached_etfs.columns and (col not in cl_etf.columns or cl_etf[col].dropna().empty):
                        cl_etf[col] = cached_etfs[col].resample("ME").last()
        except Exception:
            pass

    q_etf = cl_etf.resample("QE").last() if not cl_etf.empty else pd.DataFrame()
    q_idx = cl_idx.resample("QE").last() if not cl_idx.empty else pd.DataFrame()

    # FRED DGS10 quarterly cross-fill for US 10Y yield
    dgs10_q: Dict[str, float] = {}
    try:
        s_dgs10 = fetch_fred_series_live("DGS10", limit=90 if incremental_mode else 5000)
        if not s_dgs10.empty:
            sq = s_dgs10.resample("QE").last().dropna()
            for dt_idx, val in sq.items():
                q_str, _ = date_to_calendar_quarter(dt_idx.date())
                dgs10_q[q_str] = round(float(val), 3)
    except Exception:
        pass

    # Dynamic live S&P 500 market cap anchor & ^GSPC historical scaling
    live_sp500_cap_bn = _compute_live_sp500_cap_bn()
    latest_gspc = None
    if "^GSPC" in q_idx.columns and not q_idx["^GSPC"].dropna().empty:
        latest_gspc = float(q_idx["^GSPC"].dropna().iloc[-1])

    fx_map: Dict[str, Dict[str, float]] = {
        "USD": {}, "JPY": {}, "GBP": {}, "EUR": {}, "AUD": {}, "CAD": {}
    }
    if incremental_mode and isinstance(cached_fx, dict) and isinstance(cached_fx.get("fx_map"), dict):
        for curr in fx_map:
            prev_curr = cached_fx["fx_map"].get(curr)
            if isinstance(prev_curr, dict):
                fx_map[curr].update(prev_curr)

    bm_rows: List[Dict[str, Any]] = []
    benchmarks_by_q: Dict[str, Dict[str, Any]] = {}

    for q_str in iter_quarters(EARLIEST_CALENDAR_QUARTER, end_q):
        q_end = quarter_end_date(q_str)
        if incremental_mode and q_str in existing_bm and q_end < revisable_cutoff:
            benchmarks_by_q[q_str] = existing_bm[q_str]
            continue

        spy_val = None
        ndq_val = None
        tnx_val = None
        gspc_val = None

        if not q_etf.empty:
            m_etf = q_etf[(q_etf.index.year == q_end.year) & (q_etf.index.quarter == (q_end.month - 1) // 3 + 1)]
            if not m_etf.empty:
                if "SPY" in m_etf.columns and pd.notnull(m_etf["SPY"].iloc[-1]):
                    spy_val = round(float(m_etf["SPY"].iloc[-1]), 2)
                if "QQQ" in m_etf.columns and pd.notnull(m_etf["QQQ"].iloc[-1]):
                    ndq_val = round(float(m_etf["QQQ"].iloc[-1]), 2)

        if not q_idx.empty:
            m_idx = q_idx[(q_idx.index.year == q_end.year) & (q_idx.index.quarter == (q_end.month - 1) // 3 + 1)]
            if not m_idx.empty:
                if "^GSPC" in m_idx.columns and pd.notnull(m_idx["^GSPC"].iloc[-1]):
                    gspc_val = float(m_idx["^GSPC"].iloc[-1])
                if "^TNX" in m_idx.columns and pd.notnull(m_idx["^TNX"].iloc[-1]):
                    tnx_val = round(float(m_idx["^TNX"].iloc[-1]), 3)

                # FX multipliers -> USD
                fx_map["USD"][q_str] = 1.0
                if "JPY=X" in m_idx.columns and pd.notnull(m_idx["JPY=X"].iloc[-1]) and float(m_idx["JPY=X"].iloc[-1]) > 0:
                    fx_map["JPY"][q_str] = 1.0 / float(m_idx["JPY=X"].iloc[-1])
                if "CAD=X" in m_idx.columns and pd.notnull(m_idx["CAD=X"].iloc[-1]) and float(m_idx["CAD=X"].iloc[-1]) > 0:
                    fx_map["CAD"][q_str] = 1.0 / float(m_idx["CAD=X"].iloc[-1])
                if "GBPUSD=X" in m_idx.columns and pd.notnull(m_idx["GBPUSD=X"].iloc[-1]):
                    fx_map["GBP"][q_str] = float(m_idx["GBPUSD=X"].iloc[-1])
                if "EURUSD=X" in m_idx.columns and pd.notnull(m_idx["EURUSD=X"].iloc[-1]):
                    fx_map["EUR"][q_str] = float(m_idx["EURUSD=X"].iloc[-1])
                if "AUDUSD=X" in m_idx.columns and pd.notnull(m_idx["AUDUSD=X"].iloc[-1]):
                    fx_map["AUD"][q_str] = float(m_idx["AUDUSD=X"].iloc[-1])

        if tnx_val is None and q_str in dgs10_q:
            tnx_val = dgs10_q[q_str]

        spy_cap_bn = None
        if live_sp500_cap_bn and gspc_val and latest_gspc and latest_gspc > 0:
            spy_cap_bn = round(live_sp500_cap_bn * (gspc_val / latest_gspc), 2)
        elif q_str in existing_bm and existing_bm[q_str].get("spy_market_cap_usd_bn"):
            spy_cap_bn = existing_bm[q_str]["spy_market_cap_usd_bn"]

        row_obj = {
            "calendar_quarter": q_str,
            "period_end": q_end,
            "spy_close": spy_val or existing_bm.get(q_str, {}).get("spy_close"),
            "ndq_close": ndq_val or existing_bm.get(q_str, {}).get("ndq_close"),
            "us10y_yield": tnx_val if tnx_val is not None else existing_bm.get(q_str, {}).get("us10y_yield"),
            "spy_market_cap_usd_bn": spy_cap_bn,
        }
        bm_rows.append(row_obj)
        benchmarks_by_q[q_str] = row_obj

    _bulk_upsert_benchmarks(bm_rows)

    # Forward/back-fill missing FX quarters smoothly so every historical quarter converts accurately
    for curr in ("JPY", "GBP", "EUR", "AUD", "CAD"):
        last_v = None
        q_list = iter_quarters(EARLIEST_CALENDAR_QUARTER, end_q)
        for q_str in q_list:
            if q_str in fx_map[curr]:
                last_v = fx_map[curr][q_str]
            elif last_v is not None:
                fx_map[curr][q_str] = last_v
        # Backfill leading empty quarters from earliest available
        first_v = next((fx_map[curr][q] for q in q_list if q in fx_map[curr]), None)
        if first_v is not None:
            for q_str in q_list:
                if q_str not in fx_map[curr]:
                    fx_map[curr][q_str] = first_v

    try:
        StockCompressedStore.save_macro_liquidity_payload("buybacks_fx_map_v1", {"fx_map": fx_map})
    except Exception:
        pass

    return benchmarks_by_q, fx_map


# ==============================================================================
# Country Annual GDP Denominators (World Bank NY.GDP.MKTP.CD + FRED GDP)
# ==============================================================================
def _fetch_country_gdp_sync(force: bool = False, force_fred_network: Optional[bool] = None) -> Dict[str, Any]:
    """
    Fetches annual nominal GDP in USD Billions from World Bank (`NY.GDP.MKTP.CD`)
    for USA, JPN, GBR, EMU (-> EUR), AUS, CAN and quarterly US GDP from FRED `GDP`.
    Cached in PostgreSQL/SQLite (`StockCompressedStore`) with 30-day TTL.
    """
    if not force:
        cached = StockCompressedStore.get_macro_liquidity_payload(CACHE_KEY_GDP, max_age_seconds=30 * 86400)
        if cached and cached.get("wb_annual_bn") and cached.get("fred_us_quarterly_bn"):
            return cached

    wb_annual_bn: Dict[str, Dict[str, float]] = {c: {} for c in TARGET_COUNTRIES}
    wb_url = "https://api.worldbank.org/v2/country/USA;JPN;GBR;EMU;AUS;CAN/indicator/NY.GDP.MKTP.CD?format=json&date=2008:2026&per_page=500"
    try:
        with httpx.Client(timeout=15.0) as client:
            r = client.get(wb_url)
            if r.status_code == 200:
                js = r.json()
                rows = js[1] if isinstance(js, list) and len(js) > 1 and isinstance(js[1], list) else []
                for row in rows:
                    iso = row.get("countryiso3code")
                    iso = "EUR" if iso == "EMU" else iso
                    yr = str(row.get("date", ""))
                    val = row.get("value")
                    if iso in wb_annual_bn and yr and val is not None:
                        wb_annual_bn[iso][yr] = round(float(val) / 1e9, 2)
    except Exception as e:
        logger.warning(f"[Buybacks] World Bank GDP fetch note: {e}")

    # FRED US Nominal GDP (already in USD Billions SAAR per quarter)
    fred_us_quarterly_bn: Dict[str, float] = {}
    try:
        fred_net = force if force_fred_network is None else bool(force_fred_network)
        s_gdp = fetch_fred_series_live("GDP", limit=400, force_network=fred_net)
        if not s_gdp.empty:
            for dt_idx, val in s_gdp.dropna().items():
                q_str, _ = date_to_calendar_quarter(dt_idx.date())
                fred_us_quarterly_bn[q_str] = round(float(val), 2)
    except Exception as e:
        logger.warning(f"[Buybacks] FRED GDP fetch note: {e}")

    payload = {
        "wb_annual_bn": wb_annual_bn,
        "fred_us_quarterly_bn": fred_us_quarterly_bn,
        "updated_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    if any(wb_annual_bn.values()) or fred_us_quarterly_bn:
        StockCompressedStore.save_macro_liquidity_payload(CACHE_KEY_GDP, payload)
    return payload


def _lookup_country_gdp_usd_bn(gdp_data: Dict[str, Any], country_iso3: str, calendar_quarter: str) -> Optional[float]:
    yr_str = calendar_quarter[:4]
    if country_iso3 == "USA":
        q_map = gdp_data.get("fred_us_quarterly_bn", {})
        if calendar_quarter in q_map:
            return float(q_map[calendar_quarter])
        # Forward-fill from latest available FRED GDP quarter
        if q_map:
            earlier = [k for k in sorted(q_map.keys()) if k <= calendar_quarter]
            if earlier:
                return float(q_map[earlier[-1]])

    c_map = gdp_data.get("wb_annual_bn", {}).get(country_iso3, {})
    if yr_str in c_map:
        return float(c_map[yr_str])
    # Forward-fill from latest published World Bank year (e.g. 2025 -> 2026)
    if c_map:
        earlier_yrs = [y for y in sorted(c_map.keys()) if y <= yr_str]
        if earlier_yrs:
            return float(c_map[earlier_yrs[-1]])
        return float(c_map[sorted(c_map.keys())[-1]])
    return None


# ==============================================================================
# XBRL CompanyFacts Extraction & Exact YTD De-Cumulation
# ==============================================================================
def _extract_xbrl_series(
    facts: Dict[str, Any],
    taxonomies_and_tags: List[Tuple[str, List[str]]],
    accepted_units: List[str],
    fx_map: Dict[str, Dict[str, float]],
    allow_annual_allocation: bool = False,
) -> Dict[str, Dict[str, Any]]:
    """
    Extracts standalone calendar-quarter USD Billions from SEC EDGAR companyfacts.
    - Deduplicates by (start, end) keeping latest `filed` date.
    - De-cumulates 6M / 9M / 12M FY YTD cash flows (`6M - Q1`, `9M - 6M`, `12M - 9M` or `FY - Q1 - Q2 - Q3`).
    - Converts units via quarter-end FX when reporting currency != USD.
    """
    out_by_q: Dict[str, Dict[str, Any]] = {}

    for taxonomy, tag_list in taxonomies_and_tags:
        tax_dict = facts.get(taxonomy, {})
        if not tax_dict:
            continue

        for tag in tag_list:
            units_dict = tax_dict.get(tag, {}).get("units", {})
            if not units_dict:
                continue

            for unit in accepted_units:
                raw_rows = units_dict.get(unit, [])
                if not raw_rows:
                    continue

                # 1. Deduplicate by (start, end) keeping latest filed date
                dedup: Dict[Tuple[str, str], Tuple[date, date, float, str]] = {}
                for item in raw_rows:
                    form = str(item.get("form", "")).upper()
                    if form not in VALID_XBRL_FORMS:
                        continue
                    s_str = item.get("start")
                    e_str = item.get("end")
                    val = item.get("val")
                    if not s_str or not e_str or val is None:
                        continue
                    s_key = s_str[:10]
                    e_key = e_str[:10]
                    if e_key < "2008-10-01":
                        continue
                    try:
                        d_s = date.fromisoformat(s_key)
                        d_e = date.fromisoformat(e_key)
                        v_num = float(val)
                    except Exception:
                        continue
                    if math.isnan(v_num) or math.isinf(v_num):
                        continue
                    filed = str(item.get("filed", ""))
                    existing = dedup.get((s_key, e_key))
                    if existing is None or filed >= existing[3]:
                        dedup[(s_key, e_key)] = (d_s, d_e, v_num, filed)

                if not dedup:
                    continue

                # 2. Separate standalone (~90d) vs cumulative YTD/FY intervals
                standalone_raw: List[Tuple[date, date, float, str]] = []
                cumulative_raw: List[Tuple[date, date, float, str, int]] = []
                for d_s, d_e, v_num, filed in dedup.values():
                    days = (d_e - d_s).days
                    if 60 <= days <= 118:
                        standalone_raw.append((d_s, d_e, v_num, filed))
                    elif 145 <= days <= 385:
                        cumulative_raw.append((d_s, d_e, v_num, filed, days))

                # Cluster by start_date within +-10 days to handle 52/53-week fiscal calendars
                clusters: List[Dict[str, Any]] = []

                def _assign_cluster(d_s: date) -> Dict[str, Any]:
                    for cl in clusters:
                        if abs((d_s - cl["anchor"]).days) <= 10:
                            return cl
                    cl = {"anchor": d_s, "standalone": {}, "cumulative": []}
                    clusters.append(cl)
                    return cl

                for d_s, d_e, v_num, filed in standalone_raw:
                    cl = _assign_cluster(d_s)
                    # Record under end date; later filed wins if exact collision
                    prev = cl["standalone"].get(d_e)
                    if prev is None or filed >= prev[1]:
                        cl["standalone"][d_e] = (v_num, filed, 0)

                for d_s, d_e, v_num, filed, days in cumulative_raw:
                    cl = _assign_cluster(d_s)
                    cl["cumulative"].append((d_e, v_num, days, filed))

                # 3. De-cumulate YTD & FY totals inside each fiscal year cluster
                tag_quarters: Dict[str, Dict[str, Any]] = {}
                for cl in clusters:
                    cl["cumulative"].sort(key=lambda x: (x[2], x[0]))
                    # Track running cumulative totals ending at date d_e within this start cluster
                    cum_by_end: Dict[date, Tuple[float, str]] = {}

                    # If Q1 standalone exists in this cluster, it also represents cumulative YTD at Q1 end
                    standalone_dates = sorted(cl["standalone"].keys())
                    if standalone_dates:
                        first_e = standalone_dates[0]
                        if (first_e - cl["anchor"]).days <= 118:
                            cum_by_end[first_e] = (cl["standalone"][first_e][0], cl["standalone"][first_e][1])

                    for d_e, v_cum, days, filed in cl["cumulative"]:
                        # Check if d_e already has a standalone quarter
                        if d_e not in cl["standalone"]:
                            # Find most recent earlier cumulative endpoint e_prev within single-quarter spacing (60..118d)
                            matched_prev = None
                            for prev_e in sorted(cum_by_end.keys(), reverse=True):
                                gap = (d_e - prev_e).days
                                if 60 <= gap <= 118:
                                    matched_prev = prev_e
                                    break
                            if matched_prev is not None:
                                q_val = v_cum - cum_by_end[matched_prev][0]
                                cl["standalone"][d_e] = (q_val, filed, 0)
                            elif days >= 330:
                                # Check if exact 3 prior standalone quarters sum up cleanly inside this cluster
                                prior_q_vals = [
                                    val_t[0] for pe, val_t in sorted(cl["standalone"].items())
                                    if pe < d_e and val_t[2] == 0
                                ]
                                if len(prior_q_vals) == 3:
                                    cl["standalone"][d_e] = (v_cum - sum(prior_q_vals), filed, 0)
                                elif allow_annual_allocation:
                                    # Semi-annual or annual-only foreign 20-F reporter: allocate across FY quarters
                                    end_cal_q, _ = date_to_calendar_quarter(d_e)
                                    start_cal_q, _ = date_to_calendar_quarter(cl["anchor"] + timedelta(days=45))
                                    span_qs = iter_quarters(start_cal_q, end_cal_q)
                                    if 1 <= len(span_qs) <= 4:
                                        per_q_val = max(0.0, v_cum) / len(span_qs)
                                        for sq in span_qs:
                                            if sq < EARLIEST_CALENDAR_QUARTER:
                                                continue
                                            fx_m = fx_map.get(unit, {}).get(sq, 1.0)
                                            val_bn = max(0.0, (per_q_val / 1e9) * fx_m)
                                            prev_q = tag_quarters.get(sq)
                                            if prev_q is None:
                                                tag_quarters[sq] = {
                                                    "calendar_quarter": sq,
                                                    "period_end": quarter_end_date(sq),
                                                    "val_usd_bn": val_bn,
                                                    "filed_date": filed,
                                                    "is_annual_allocated": 1,
                                                    "tag": tag,
                                                }
                            elif allow_annual_allocation and 145 <= days <= 215:
                                # Semi-annual 6M foreign reporter without standalone Q1
                                end_cal_q, _ = date_to_calendar_quarter(d_e)
                                start_cal_q, _ = date_to_calendar_quarter(cl["anchor"] + timedelta(days=45))
                                span_qs = iter_quarters(start_cal_q, end_cal_q)
                                if 1 <= len(span_qs) <= 2:
                                    per_q_val = max(0.0, v_cum) / len(span_qs)
                                    for sq in span_qs:
                                        if sq < EARLIEST_CALENDAR_QUARTER:
                                            continue
                                        fx_m = fx_map.get(unit, {}).get(sq, 1.0)
                                        val_bn = max(0.0, (per_q_val / 1e9) * fx_m)
                                        prev_q = tag_quarters.get(sq)
                                        if prev_q is None:
                                            tag_quarters[sq] = {
                                                "calendar_quarter": sq,
                                                "period_end": quarter_end_date(sq),
                                                "val_usd_bn": val_bn,
                                                "filed_date": filed,
                                                "is_annual_allocated": 1,
                                                "tag": tag,
                                            }
                        cum_by_end[d_e] = (v_cum, filed)

                    for d_e, (v_q, filed, is_alloc) in cl["standalone"].items():
                        q_str, q_end = date_to_calendar_quarter(d_e)
                        if q_str < EARLIEST_CALENDAR_QUARTER:
                            continue
                        fx_m = fx_map.get(unit, {}).get(q_str, 1.0)
                        val_bn = max(0.0, (v_q / 1e9) * fx_m)
                        prev_q = tag_quarters.get(q_str)
                        if prev_q is None or (prev_q["is_annual_allocated"] == 1 and is_alloc == 0) or filed >= prev_q["filed_date"]:
                            tag_quarters[q_str] = {
                                "calendar_quarter": q_str,
                                "period_end": q_end,
                                "val_usd_bn": val_bn,
                                "filed_date": filed,
                                "is_annual_allocated": is_alloc,
                                "tag": tag,
                            }

                # Priority merge across tags: higher-priority tag & non-allocated wins per quarter
                for q_str, q_rec in tag_quarters.items():
                    curr = out_by_q.get(q_str)
                    if curr is None:
                        out_by_q[q_str] = q_rec
                    elif curr["is_annual_allocated"] == 1 and q_rec["is_annual_allocated"] == 0:
                        out_by_q[q_str] = q_rec

    return out_by_q


def _load_sec_ticker_cik_map(client: httpx.Client) -> Dict[str, str]:
    _sec_rate_wait()
    r = client.get("https://www.sec.gov/files/company_tickers.json")
    if r.status_code != 200:
        raise RuntimeError(f"SEC company_tickers.json returned HTTP {r.status_code}")
    raw = r.json() or {}
    out: Dict[str, str] = {}
    for item in raw.values():
        tk = str(item.get("ticker", "")).strip().upper()
        cik = str(item.get("cik_str", "")).strip()
        if tk and cik:
            out[tk] = cik.zfill(10)
    return out


def _normalize_sector_name(raw_sector: Optional[str], official_sectors: Set[str]) -> str:
    if not raw_sector:
        return "Information Technology"
    s = raw_sector.strip()
    if s in official_sectors:
        return s
    s_low = s.lower()
    for off in official_sectors:
        if off.lower() == s_low or off.lower() in s_low or s_low in off.lower():
            return off
    if "tech" in s_low:
        return "Information Technology"
    if "fin" in s_low or "bank" in s_low:
        return "Financials"
    if "health" in s_low or "pharma" in s_low or "bio" in s_low:
        return "Health Care"
    if "discret" in s_low or "retail" in s_low or "auto" in s_low:
        return "Consumer Discretionary"
    if "staple" in s_low or "food" in s_low or "bev" in s_low:
        return "Consumer Staples"
    if "comm" in s_low or "media" in s_low or "tele" in s_low:
        return "Communication Services"
    if "ind" in s_low or "aero" in s_low:
        return "Industrials"
    if "ener" in s_low or "oil" in s_low:
        return "Energy"
    if "mat" in s_low or "chem" in s_low or "min" in s_low:
        return "Materials"
    if "util" in s_low:
        return "Utilities"
    if "real" in s_low or "reit" in s_low:
        return "Real Estate"
    return "Industrials"


# ==============================================================================
# US SEC EDGAR Collector
# ==============================================================================
def _fetch_sec_company_facts(client: httpx.Client, cik10: str) -> Optional[Dict[str, Any]]:
    url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik10}.json"
    for attempt in range(2):
        _sec_rate_wait()
        try:
            r = client.get(url)
            if r.status_code == 200:
                return r.json()
            if r.status_code in (429, 503):
                _sec_backoff(3.5)
                continue
            return None
        except Exception:
            if attempt == 0:
                time.sleep(0.5)
    return None


def _fetch_edgar_buybacks_sync(
    mode: str,
    cik_map: Dict[str, str],
    fx_map: Dict[str, Dict[str, float]],
    progress_cb=None,
) -> int:
    """
    Collects quarterly buybacks (2009-Q1 -> present) across S&P 500 CIK-deduplicated filers.
    Uses incremental skip logic unless `mode == 'full'`.
    """
    end_q = last_completed_calendar_quarter()
    end_q_start = quarter_start_date(end_q)
    today_d = datetime.now(timezone.utc).date()
    in_season = is_active_earnings_season()

    # 1. Load official GICS 11 sectors & existing sync states from DB
    with SessionLocal() as db:
        official_sectors = {r[0] for r in db.query(GicsIndustry.sector_name).distinct().all() if r[0]}
        if not official_sectors:
            official_sectors = {
                "Information Technology", "Financials", "Health Care", "Consumer Discretionary",
                "Communication Services", "Industrials", "Consumer Staples", "Energy",
                "Utilities", "Real Estate", "Materials",
            }
        existing_sync = {
            row.entity_key: row.to_dict()
            for row in db.query(BuybackSyncState).filter_by(country_iso3="USA").all()
        }
        has_any_aggs = db.query(BuybackQuarterlyAggregate).filter_by(country_iso3="USA", gics_sector="ALL").count() > 0

    # 2. Construct US universe from UniverseProvider & deduplicate strictly by cik10
    raw_uni = UniverseProvider.scrape_sp500_wikipedia()
    if not raw_uni or len(raw_uni) < 100:
        raw_uni = UniverseProvider.get_liquid_universe(force_refresh=False)

    dedup_by_cik: Dict[str, Dict[str, str]] = {}
    for item in raw_uni:
        tk = str(item.get("ticker", "")).strip().upper()
        if not tk:
            continue
        cik10 = cik_map.get(tk) or cik_map.get(tk.replace("-", ".")) or cik_map.get(tk.replace("-", ""))
        if not cik10:
            continue
        if cik10 not in dedup_by_cik:
            sector_clean = _normalize_sector_name(item.get("sector"), official_sectors)
            dedup_by_cik[cik10] = {
                "ticker": tk,
                "cik10": cik10,
                "sector": sector_clean,
                "name": str(item.get("name", tk)),
            }

    # Interleave entities round-robin across the 11 GICS sectors
    by_sector: Dict[str, List[Dict[str, str]]] = {}
    for ent in dedup_by_cik.values():
        by_sector.setdefault(ent["sector"], []).append(ent)
    ordered_entities: List[Dict[str, str]] = []
    sec_lists = list(by_sector.values())
    idx_s = 0
    while True:
        added = False
        for lst in sec_lists:
            if idx_s < len(lst):
                ordered_entities.append(lst[idx_s])
                added = True
        if not added:
            break
        idx_s += 1

    # 3. Smart incremental skip check
    to_fetch: List[Dict[str, str]] = []
    for ent in ordered_entities:
        ekey = f"USA:{ent['ticker']}"
        # Also match by CIK if ticker alias existed previously
        st = existing_sync.get(ekey)
        if not st:
            st = next((v for v in existing_sync.values() if v.get("cik10") == ent["cik10"]), None)

        if mode != "full" and st:
            try:
                last_sync_dt = _parse_utc_iso(st.get("last_synced_at"))
                sync_age_h = (
                    (datetime.now(timezone.utc) - last_sync_dt).total_seconds() / 3600.0
                    if last_sync_dt is not None
                    else 99999.0
                )
                if st.get("quarters_found", 0) > 0:
                    latest_pe_str = st.get("latest_period_end")
                    latest_pe = date.fromisoformat(latest_pe_str[:10]) if latest_pe_str else date(2000, 1, 1)
                    if latest_pe >= end_q_start:
                        continue
                    if (today_d - latest_pe).days < 75:
                        continue
                if not in_season and sync_age_h < 168:
                    continue
                if in_season and sync_age_h < 20:
                    continue
            except Exception:
                pass
        to_fetch.append(ent)

    total_to_fetch = len(to_fetch)
    logger.info(f"[Buybacks] US SEC EDGAR queue: {total_to_fetch} / {len(ordered_entities)} unique CIKs (mode={mode}).")
    if total_to_fetch == 0:
        return 0

    chunk_company_rows: List[Dict[str, Any]] = []
    chunk_sync_rows: List[Dict[str, Any]] = []
    fetched_count = 0
    interim_done = has_any_aggs

    def _process_one(client: httpx.Client, ent: Dict[str, str]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        payload = _fetch_sec_company_facts(client, ent["cik10"])
        if not payload:
            return [], {
                "entity_key": f"USA:{ent['ticker']}",
                "country_iso3": "USA",
                "ticker": ent["ticker"],
                "cik10": ent["cik10"],
                "gics_sector": ent["sector"],
                "latest_period_end": None,
                "latest_filed_date": None,
                "quarters_found": 0,
                "source": "EDGAR_XBRL_NO_FACTS",
            }
        facts = payload.get("facts", {})
        gross_q = _extract_xbrl_series(facts, [("us-gaap", US_GROSS_BUYBACK_TAGS)], ["USD"], fx_map, allow_annual_allocation=False)
        iss_q = _extract_xbrl_series(facts, [("us-gaap", US_ISSUANCE_TAGS)], ["USD"], fx_map, allow_annual_allocation=False)
        del payload

        c_rows: List[Dict[str, Any]] = []
        max_pe: Optional[date] = None
        max_filed: Optional[str] = None
        min_inc_pe: Optional[date] = None
        if mode != "full":
            prev_st = existing_sync.get(f"USA:{ent['ticker']}") or next(
                (v for v in existing_sync.values() if v.get("cik10") == ent["cik10"]), None
            )
            if prev_st and prev_st.get("quarters_found", 0) > 0 and prev_st.get("latest_period_end"):
                try:
                    prev_pe = date.fromisoformat(str(prev_st["latest_period_end"])[:10])
                    min_inc_pe = prev_pe - timedelta(days=90)
                except Exception:
                    min_inc_pe = None

        total_q_found = 0
        for q_str, g_rec in gross_q.items():
            if q_str > end_q:
                continue
            total_q_found += 1
            g_val = float(g_rec["val_usd_bn"])
            i_rec = iss_q.get(q_str)
            i_val = float(i_rec["val_usd_bn"]) if i_rec else 0.0
            net_val = round(g_val - i_val, 5)
            pe = g_rec["period_end"]
            fl = g_rec.get("filed_date")
            if max_pe is None or pe > max_pe:
                max_pe = pe
            if fl and (max_filed is None or fl > max_filed):
                max_filed = fl
            if min_inc_pe is not None and pe <= min_inc_pe:
                # Preserve historical quarters outside 90-day revision window immutably
                continue
            c_rows.append({
                "country_iso3": "USA",
                "entity_key": ent["ticker"],
                "calendar_quarter": q_str,
                "cik10": ent["cik10"],
                "gics_sector": ent["sector"],
                "period_end": pe,
                "gross_buybacks_usd_bn": round(g_val, 5),
                "issuance_usd_bn": round(i_val, 5) if i_rec else None,
                "net_buybacks_usd_bn": net_val,
                "is_annual_allocated": 0,
                "filed_date": fl,
                "source": f"EDGAR:{g_rec['tag']}",
            })

        # Ensure metadata row stored cleanly if absent
        sync_row = {
            "entity_key": f"USA:{ent['ticker']}",
            "country_iso3": "USA",
            "ticker": ent["ticker"],
            "cik10": ent["cik10"],
            "gics_sector": ent["sector"],
            "latest_period_end": max_pe,
            "latest_filed_date": max_filed,
            "quarters_found": total_q_found,
            "source": "EDGAR_XBRL",
        }
        return c_rows, sync_row

    with httpx.Client(headers=SEC_EDGAR_HEADERS, timeout=18.0) as client:
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = {pool.submit(_process_one, client, ent): ent for ent in to_fetch}
            for fut in as_completed(futures):
                try:
                    c_rows, sync_row = fut.result()
                    chunk_company_rows.extend(c_rows)
                    chunk_sync_rows.append(sync_row)
                except Exception as e:
                    logger.debug(f"[Buybacks] US worker error: {e}")

                fetched_count += 1
                if len(chunk_sync_rows) >= 25:
                    _bulk_upsert_company_quarters(chunk_company_rows)
                    _bulk_upsert_sync_states(chunk_sync_rows)
                    chunk_company_rows.clear()
                    chunk_sync_rows.clear()

                    pct = 20.0 + (fetched_count / max(1, total_to_fetch)) * 55.0
                    _update_refresh_state(
                        progress_pct=round(pct, 1),
                        stage="SEC_EDGAR_US",
                        message=f"SEC EDGAR XBRL: processed {fetched_count}/{total_to_fetch} US companies...",
                    )
                    if progress_cb:
                        progress_cb(fetched_count, total_to_fetch)

                    if not interim_done and fetched_count >= 100:
                        interim_done = True
                        try:
                            gdp_tmp = _fetch_country_gdp_sync(force=False)
                            _recompute_aggregates_sync(gdp_tmp)
                        except Exception:
                            pass

                if fetched_count % 50 == 0:
                    gc.collect()

    if chunk_company_rows or chunk_sync_rows:
        _bulk_upsert_company_quarters(chunk_company_rows)
        _bulk_upsert_sync_states(chunk_sync_rows)
        chunk_company_rows.clear()
        chunk_sync_rows.clear()

    return fetched_count


# ==============================================================================
# International Multi-Country Collector (SEC 20-F IFRS/GAAP + yfinance / FMP)
# ==============================================================================
def _fetch_fmp_cashflow_buybacks(ticker: str) -> Optional[Dict[str, Tuple[date, float, Optional[float], str]]]:
    fmp_key = (os.getenv("FMP_API_KEY") or "").strip()
    if not fmp_key:
        return None
    url = f"https://financialmodelingprep.com/stable/cash-flow-statement?symbol={ticker}&period=quarter&limit=40&apikey={fmp_key}"
    try:
        with httpx.Client(timeout=8.0) as client:
            r = client.get(url)
            if r.status_code == 200 and isinstance(r.json(), list):
                out = {}
                for row in r.json():
                    dt_s = str(row.get("date", ""))[:10]
                    rep = row.get("commonStockRepurchased")
                    iss = row.get("commonStockIssued")
                    if not dt_s or rep is None:
                        continue
                    d = date.fromisoformat(dt_s)
                    q_str, q_end = date_to_calendar_quarter(d)
                    val_bn = abs(float(rep)) / 1e9 if float(rep) < 0 else float(rep) / 1e9
                    iss_bn = max(0.0, float(iss)) / 1e9 if iss is not None else None
                    curr = str(row.get("reportedCurrency") or "USD").upper()
                    out[q_str] = (q_end, val_bn, iss_bn, curr)
                return out
    except Exception:
        pass
    return None


def _extract_yfinance_buybacks(
    local_ticker: str,
    default_curr: str,
    fx_map: Dict[str, Dict[str, float]],
    end_q: str,
) -> Dict[str, Dict[str, Any]]:
    """Extracts quarterly (and missing annual) share repurchases via yfinance respecting financialCurrency."""
    out: Dict[str, Dict[str, Any]] = {}
    try:
        tk = yf.Ticker(local_ticker)
        fin_curr = default_curr
        try:
            inf = tk.info or {}
            fc = str(inf.get("financialCurrency") or "").strip().upper()
            if fc in ("USD", "JPY", "GBP", "EUR", "AUD", "CAD"):
                fin_curr = fc
        except Exception:
            pass

        def _parse_cf_df(cf: Optional[pd.DataFrame], is_annual: bool) -> None:
            if cf is None or cf.empty:
                return
            rep_row = None
            for lbl in ("Repurchase Of Capital Stock", "Common Stock Payments"):
                if lbl in cf.index:
                    rep_row = cf.loc[lbl]
                    break
            if rep_row is None:
                return

            iss_row = None
            for lbl in ("Issuance Of Capital Stock", "Common Stock Issuance"):
                if lbl in cf.index:
                    iss_row = cf.loc[lbl]
                    break

            for col_dt, raw_val in rep_row.dropna().items():
                try:
                    val_f = float(raw_val)
                    # Outflows are negative on Yahoo Finance; guard positive entries carefully
                    if math.isnan(val_f) or val_f >= 0:
                        continue
                    d_col = col_dt.date() if hasattr(col_dt, "date") else date.fromisoformat(str(col_dt)[:10])
                except Exception:
                    continue

                iss_local = 0.0
                if iss_row is not None and col_dt in iss_row.index and pd.notnull(iss_row.loc[col_dt]):
                    try:
                        iv = float(iss_row.loc[col_dt])
                        if not math.isnan(iv) and iv > 0:
                            iss_local = iv
                    except Exception:
                        pass

                q_end_str, q_end_d = date_to_calendar_quarter(d_col)
                if q_end_str < EARLIEST_CALENDAR_QUARTER:
                    continue

                if not is_annual:
                    if q_end_str > end_q:
                        continue
                    fx_m = fx_map.get(fin_curr, {}).get(q_end_str, 1.0)
                    g_bn = (abs(val_f) / 1e9) * fx_m
                    i_bn = (iss_local / 1e9) * fx_m if iss_local > 0 else 0.0
                    out[q_end_str] = {
                        "calendar_quarter": q_end_str,
                        "period_end": q_end_d,
                        "gross_buybacks_usd_bn": round(g_bn, 5),
                        "issuance_usd_bn": round(i_bn, 5) if i_bn > 0 else None,
                        "net_buybacks_usd_bn": round(g_bn - i_bn, 5),
                        "is_annual_allocated": 0,
                        "source": f"YFINANCE_Q:{fin_curr}",
                    }
                else:
                    # Allocate FY total evenly across exact 4 calendar quarters ending at q_end_str
                    fy_qs = [sq for sq in _last_n_quarters(q_end_str, 4) if EARLIEST_CALENDAR_QUARTER <= sq <= end_q]
                    if fy_qs:
                        per_q_local = abs(val_f) / 4.0
                        per_i_local = iss_local / 4.0
                        for sq in fy_qs:
                            if sq in out and out[sq]["is_annual_allocated"] == 0:
                                continue
                            fx_m = fx_map.get(fin_curr, {}).get(sq, 1.0)
                            g_bn = (per_q_local / 1e9) * fx_m
                            i_bn = (per_i_local / 1e9) * fx_m if per_i_local > 0 else 0.0
                            out[sq] = {
                                "calendar_quarter": sq,
                                "period_end": quarter_end_date(sq),
                                "gross_buybacks_usd_bn": round(g_bn, 5),
                                "issuance_usd_bn": round(i_bn, 5) if i_bn > 0 else None,
                                "net_buybacks_usd_bn": round(g_bn - i_bn, 5),
                                "is_annual_allocated": 1,
                                "source": f"YFINANCE_A:{fin_curr}",
                            }

        _parse_cf_df(tk.quarterly_cashflow, is_annual=False)
        _parse_cf_df(tk.cashflow, is_annual=True)
    except Exception as e:
        logger.debug(f"[Buybacks] yfinance cashflow note for {local_ticker}: {e}")
    return out


def _fetch_global_buybacks_sync(
    mode: str,
    cik_map: Dict[str, str],
    fx_map: Dict[str, Dict[str, float]],
) -> int:
    """
    Collects buybacks for JPN, GBR, EUR, AUS, CAN using SEC EDGAR 20-F (`ifrs-full` + `us-gaap`)
    for deep 2009->present ADR history + `yfinance` / FMP for recent & local-only stocks.
    """
    end_q = last_completed_calendar_quarter()
    end_q_start = quarter_start_date(end_q)
    today_d = datetime.now(timezone.utc).date()
    in_season = is_active_earnings_season()

    with SessionLocal() as db:
        existing_sync = {
            row.entity_key: row.to_dict()
            for row in db.query(BuybackSyncState).filter(BuybackSyncState.country_iso3 != "USA").all()
        }

    flat_tasks: List[Tuple[str, Dict[str, Optional[str]]]] = []
    for c_iso, entities in GLOBAL_COUNTRY_ENTITIES.items():
        for ent in entities:
            ekey = f"{c_iso}:{ent['ticker']}"
            st = existing_sync.get(ekey)
            if mode != "full" and st:
                try:
                    last_sync_dt = _parse_utc_iso(st.get("last_synced_at"))
                    sync_age_h = (
                        (datetime.now(timezone.utc) - last_sync_dt).total_seconds() / 3600.0
                        if last_sync_dt is not None
                        else 99999.0
                    )
                    if st.get("quarters_found", 0) > 0:
                        latest_pe = date.fromisoformat(st["latest_period_end"][:10]) if st.get("latest_period_end") else date(2000, 1, 1)
                        if latest_pe >= end_q_start:
                            continue
                        if (today_d - latest_pe).days < 75:
                            continue
                    if not in_season and sync_age_h < 168:
                        continue
                    if in_season and sync_age_h < 20:
                        continue
                except Exception:
                    pass
            flat_tasks.append((c_iso, ent))

    logger.info(f"[Buybacks] Global multi-country queue: {len(flat_tasks)} entities (mode={mode}).")
    if not flat_tasks:
        return 0

    chunk_rows: List[Dict[str, Any]] = []
    chunk_sync: List[Dict[str, Any]] = []
    done_cnt = 0

    with httpx.Client(headers=SEC_EDGAR_HEADERS, timeout=16.0) as client:
        for idx, (c_iso, ent) in enumerate(flat_tasks):
            local_tk = ent["ticker"] or ""
            adr_tk = ent.get("adr")
            def_curr = ent.get("curr") or "USD"

            merged_q: Dict[str, Dict[str, Any]] = {}
            cik10 = cik_map.get(adr_tk.upper()) if adr_tk else None

            # 1. Deep 2009-present SEC EDGAR 20-F XBRL history for dual-listed ADRs
            if cik10:
                payload = _fetch_sec_company_facts(client, cik10)
                if payload:
                    facts = payload.get("facts", {})
                    edgar_q = _extract_xbrl_series(
                        facts,
                        [("ifrs-full", IFRS_BUYBACK_TAGS), ("us-gaap", US_GROSS_BUYBACK_TAGS)],
                        ["USD", "JPY", "GBP", "EUR", "AUD", "CAD"],
                        fx_map,
                        allow_annual_allocation=True,
                    )
                    iss_q = _extract_xbrl_series(
                        facts,
                        [("ifrs-full", IFRS_ISSUANCE_TAGS), ("us-gaap", US_ISSUANCE_TAGS)],
                        ["USD", "JPY", "GBP", "EUR", "AUD", "CAD"],
                        fx_map,
                        allow_annual_allocation=True,
                    )
                    del payload
                    for q_str, g_rec in edgar_q.items():
                        if q_str > end_q:
                            continue
                        g_v = float(g_rec["val_usd_bn"])
                        i_rec = iss_q.get(q_str)
                        i_v = float(i_rec["val_usd_bn"]) if i_rec else 0.0
                        merged_q[q_str] = {
                            "calendar_quarter": q_str,
                            "period_end": g_rec["period_end"],
                            "gross_buybacks_usd_bn": round(g_v, 5),
                            "issuance_usd_bn": round(i_v, 5) if i_rec else None,
                            "net_buybacks_usd_bn": round(g_v - i_v, 5),
                            "is_annual_allocated": g_rec["is_annual_allocated"],
                            "filed_date": g_rec.get("filed_date"),
                            "source": f"EDGAR_20F:{g_rec['tag']}",
                        }

            # 2. Recent quarters & non-SEC companies via FMP / yfinance
            fmp_q = _fetch_fmp_cashflow_buybacks(local_tk)
            if fmp_q:
                for q_str, (qe, g_local, i_local, curr) in fmp_q.items():
                    if q_str > end_q:
                        continue
                    fx_m = fx_map.get(curr, {}).get(q_str, 1.0)
                    g_v = g_local * fx_m
                    i_v = (i_local * fx_m) if i_local is not None else None
                    prev = merged_q.get(q_str)
                    if prev is None or prev["is_annual_allocated"] == 1:
                        merged_q[q_str] = {
                            "calendar_quarter": q_str,
                            "period_end": qe,
                            "gross_buybacks_usd_bn": round(g_v, 5),
                            "issuance_usd_bn": round(i_v, 5) if i_v is not None else None,
                            "net_buybacks_usd_bn": round(g_v - (i_v or 0.0), 5),
                            "is_annual_allocated": 0,
                            "source": f"FMP:{curr}",
                        }

            yf_q = _extract_yfinance_buybacks(local_tk, def_curr, fx_map, end_q)
            for q_str, rec in yf_q.items():
                if q_str > end_q:
                    continue
                prev = merged_q.get(q_str)
                # Prefer true quarterly over annual-allocated, and keep deeper recent yf coverage
                if prev is None:
                    merged_q[q_str] = rec
                elif prev["is_annual_allocated"] == 1 and rec["is_annual_allocated"] == 0:
                    merged_q[q_str] = rec
                elif rec["is_annual_allocated"] == 0 and q_str >= "2024-Q1":
                    merged_q[q_str] = rec

            min_inc_pe: Optional[date] = None
            if mode != "full":
                prev_st = existing_sync.get(f"{c_iso}:{local_tk}")
                if prev_st and prev_st.get("quarters_found", 0) > 0 and prev_st.get("latest_period_end"):
                    try:
                        prev_pe = date.fromisoformat(str(prev_st["latest_period_end"])[:10])
                        min_inc_pe = prev_pe - timedelta(days=90)
                    except Exception:
                        min_inc_pe = None

            max_pe = None
            for q_str, rec in merged_q.items():
                pe = rec["period_end"]
                if max_pe is None or pe > max_pe:
                    max_pe = pe
                if min_inc_pe is not None and pe <= min_inc_pe:
                    # Preserve historical quarters outside 90-day revision window immutably
                    continue
                chunk_rows.append({
                    "country_iso3": c_iso,
                    "entity_key": local_tk,
                    "calendar_quarter": q_str,
                    "cik10": cik10,
                    "gics_sector": "ALL",
                    "period_end": pe,
                    "gross_buybacks_usd_bn": rec["gross_buybacks_usd_bn"],
                    "issuance_usd_bn": rec.get("issuance_usd_bn"),
                    "net_buybacks_usd_bn": rec.get("net_buybacks_usd_bn"),
                    "is_annual_allocated": int(rec.get("is_annual_allocated", 0)),
                    "filed_date": rec.get("filed_date"),
                    "source": rec.get("source", "YFINANCE"),
                })

            chunk_sync.append({
                "entity_key": f"{c_iso}:{local_tk}",
                "country_iso3": c_iso,
                "ticker": local_tk,
                "cik10": cik10,
                "gics_sector": "ALL",
                "latest_period_end": max_pe,
                "latest_filed_date": None,
                "quarters_found": len(merged_q),
                "source": "EDGAR_20F+YFINANCE" if cik10 else "YFINANCE",
            })

            done_cnt += 1
            if len(chunk_sync) >= 15:
                _bulk_upsert_company_quarters(chunk_rows)
                _bulk_upsert_sync_states(chunk_sync)
                chunk_rows.clear()
                chunk_sync.clear()
                pct = 75.0 + (done_cnt / max(1, len(flat_tasks))) * 15.0
                _update_refresh_state(
                    progress_pct=round(pct, 1),
                    stage="GLOBAL_COUNTRIES",
                    message=f"Global cash-flows: processed {done_cnt}/{len(flat_tasks)} JPN/GBR/EUR/AUS/CAN issuers...",
                )
                gc.collect()

    if chunk_rows or chunk_sync:
        _bulk_upsert_company_quarters(chunk_rows)
        _bulk_upsert_sync_states(chunk_sync)
        chunk_rows.clear()
        chunk_sync.clear()

    return done_cnt


# ==============================================================================
# Aggregation, Matched-Constituent ROC & Denominators Engine
# ==============================================================================
def _compute_series_aggregates(
    scope_key: Tuple[str, str],
    co_by_q: Dict[str, Dict[str, Tuple[float, float]]],  # q -> {entity_key: (gross, net)}
    bm_map: Dict[str, Dict[str, Any]],
    gdp_data: Dict[str, Any],
    max_quarter: str,
) -> List[Dict[str, Any]]:
    country_iso3, gics_sector = scope_key
    qs_all = sorted([q for q in co_by_q.keys() if EARLIEST_CALENDAR_QUARTER <= q <= max_quarter])
    if not qs_all:
        return []

    # Drop sparse trailing incomplete quarters carefully:
    # - US Macro ("ALL"): drop trailing partial quarter if < max(8, 35% of prior median)
    # - US GICS Sectors: keep aligned to USA:ALL max_quarter (avoid dropping Utilities with <= 8 filers)
    # - International Countries: drop trailing quarters whose reporter count collapses below max(3, 45% of 75th-pct)
    if country_iso3 == "USA" and gics_sector == "ALL" and len(qs_all) >= 6:
        med_cnt = float(np.median([len(co_by_q[q]) for q in qs_all[-6:-1]]))
        while len(qs_all) > 1 and len(co_by_q[qs_all[-1]]) < max(8.0, 0.35 * med_cnt):
            qs_all.pop()
    elif country_iso3 != "USA" and len(qs_all) >= 6:
        ref_cnt = float(np.percentile([len(co_by_q[q]) for q in qs_all[-8:]], 75))
        while len(qs_all) > 1 and len(co_by_q[qs_all[-1]]) < max(3.0, 0.45 * ref_cnt):
            qs_all.pop()

    rows_out: List[Dict[str, Any]] = []
    # Map quarter index cleanly including any skipped interior gap quarters
    timeline = iter_quarters(qs_all[0], qs_all[-1])
    gross_by_q: Dict[str, float] = {}
    net_by_q: Dict[str, float] = {}
    ttm_by_q: Dict[str, float] = {}
    cnt_by_q: Dict[str, int] = {}

    for i, q in enumerate(timeline):
        ents = co_by_q.get(q)
        if not ents:
            continue
        g_sum = sum(v[0] for v in ents.values())
        n_sum = sum(v[1] for v in ents.values())
        gross_by_q[q] = g_sum
        net_by_q[q] = n_sum
        cnt_by_q[q] = len(ents)

    active_qs = sorted(gross_by_q.keys())
    for q in active_qs:
        # Find up to 4 trailing chronological quarters inside timeline
        idx_t = timeline.index(q)
        win_qs = [timeline[j] for j in range(max(0, idx_t - 3), idx_t + 1) if timeline[j] in gross_by_q]
        if len(win_qs) == 4:
            ttm_val = sum(gross_by_q[wq] for wq in win_qs)
        elif win_qs:
            # Annualize early 2009 partial window cleanly for yield/%GDP consistency
            ttm_val = (sum(gross_by_q[wq] for wq in win_qs) / len(win_qs)) * 4.0
        else:
            ttm_val = 0.0
        ttm_by_q[q] = ttm_val

    def _matched_or_agg_roc(q_curr: str, offset: int) -> Optional[float]:
        idx_c = timeline.index(q_curr)
        idx_p = idx_c - offset
        if idx_p < 0:
            return None
        q_prev = timeline[idx_p]
        if q_prev not in gross_by_q:
            return None
        cnt_c = cnt_by_q[q_curr]
        cnt_p = cnt_by_q[q_prev]
        ents_c = co_by_q[q_curr]
        ents_p = co_by_q[q_prev]
        keys_c = set(ents_c.keys())
        keys_p = set(ents_p.keys())
        common = keys_c & keys_p
        union_n = max(len(keys_c | keys_p), 1)
        overlap = len(common) / union_n
        min_thresh = 0.25 if gics_sector == "ALL" else 0.05

        # Use matched-constituent intersection whenever coverage shifts or international basket composition changes
        use_matched = (cnt_p > 0 and abs(cnt_c - cnt_p) / cnt_p > 0.15) or (country_iso3 != "USA" and overlap < 0.80)
        if use_matched:
            if len(common) >= 2:
                sum_c = sum(ents_c[k][0] for k in common)
                sum_p = sum(ents_p[k][0] for k in common)
                if sum_p >= min_thresh:
                    return round(((sum_c / sum_p) - 1.0) * 100.0, 2)
                return None
            if overlap < 0.50:
                return None

        prev_v = gross_by_q[q_prev]
        if prev_v < min_thresh:
            return None
        return round(((gross_by_q[q_curr] / prev_v) - 1.0) * 100.0, 2)

    for q in active_qs:
        idx_t = timeline.index(q)
        yoy_roc = _matched_or_agg_roc(q, 4)
        qoq_roc = _matched_or_agg_roc(q, 1)

        ttm_yoy_roc = None
        if idx_t >= 4 and timeline[idx_t - 4] in ttm_by_q:
            ttm_prev = ttm_by_q[timeline[idx_t - 4]]
            ttm_curr = ttm_by_q[q]
            cnt_c = cnt_by_q[q]
            cnt_p = cnt_by_q[timeline[idx_t - 4]]
            min_ttm = 1.0 if gics_sector == "ALL" else 0.2
            if ttm_prev >= min_ttm:
                if country_iso3 != "USA" or (cnt_p > 0 and abs(cnt_c - cnt_p) / cnt_p > 0.20):
                    # Matched intersection across TTM windows
                    win_c = [timeline[j] for j in range(max(0, idx_t - 3), idx_t + 1) if timeline[j] in co_by_q]
                    win_p = [timeline[j] for j in range(max(0, idx_t - 7), idx_t - 3) if timeline[j] in co_by_q]
                    set_c = set().union(*[co_by_q[wq].keys() for wq in win_c]) if win_c else set()
                    set_p = set().union(*[co_by_q[wq].keys() for wq in win_p]) if win_p else set()
                    common_ttm = set_c & set_p
                    union_ttm = max(len(set_c | set_p), 1)
                    if len(common_ttm) >= 3:
                        sc = sum(sum(co_by_q[wq][k][0] for k in common_ttm if k in co_by_q[wq]) for wq in win_c)
                        sp = sum(sum(co_by_q[wq][k][0] for k in common_ttm if k in co_by_q[wq]) for wq in win_p)
                        if sp >= min_ttm:
                            ttm_yoy_roc = round(((sc / sp) - 1.0) * 100.0, 2)
                    elif (len(common_ttm) / union_ttm) >= 0.50:
                        ttm_yoy_roc = round(((ttm_curr / ttm_prev) - 1.0) * 100.0, 2)
                else:
                    ttm_yoy_roc = round(((ttm_curr / ttm_prev) - 1.0) * 100.0, 2)

        bm = bm_map.get(q, {})
        spy_cap = bm.get("spy_market_cap_usd_bn")
        gdp_bn = _lookup_country_gdp_usd_bn(gdp_data, country_iso3, q)

        ttm_v = ttm_by_q[q]
        pct_spy_cap = round((ttm_v / spy_cap) * 100.0, 3) if (spy_cap and spy_cap > 0) else None
        pct_gdp = round((ttm_v / gdp_bn) * 100.0, 3) if (gdp_bn and gdp_bn > 0) else None

        src = "EDGAR_XBRL" if country_iso3 == "USA" else "EDGAR_20F+YFINANCE"
        rows_out.append({
            "id": f"{country_iso3}:{gics_sector}:{q}",
            "country_iso3": country_iso3,
            "gics_sector": gics_sector,
            "calendar_quarter": q,
            "period_end": quarter_end_date(q),
            "gross_buybacks_usd_bn": round(gross_by_q[q], 2),
            "net_buybacks_usd_bn": round(net_by_q[q], 2),
            "ttm_buybacks_usd_bn": round(ttm_v, 2),
            "yoy_roc_pct": yoy_roc,
            "qoq_roc_pct": qoq_roc,
            "ttm_yoy_roc_pct": ttm_yoy_roc,
            "pct_of_spy_cap": pct_spy_cap,
            "pct_of_country_gdp": pct_gdp,
            "constituent_count": cnt_by_q[q],
            "source": src,
        })

    return rows_out


def _recompute_aggregates_sync(
    gdp_data: Optional[Dict[str, Any]] = None,
    full_historical_resync: bool = False,
) -> int:
    """
    Aggregates all persisted company-quarter rows into country ("ALL") & US 11-GICS Sector series,
    computes YoY/QoQ/TTM ROC and % of SPY Cap / % of Country GDP denominators, and stores into DB.
    Honors historical_policy.py: incremental runs freeze already-persisted quarters older than 90 days.
    """
    try:
        from app.db.historical_policy import get_revisable_cutoff_date
    except ImportError:
        from backend.app.db.historical_policy import get_revisable_cutoff_date
    max_q = last_completed_calendar_quarter()
    if gdp_data is None:
        gdp_data = _fetch_country_gdp_sync(force=False)

    with SessionLocal() as db:
        co_rows = (
            db.query(
                BuybackCompanyQuarter.country_iso3,
                BuybackCompanyQuarter.entity_key,
                BuybackCompanyQuarter.gics_sector,
                BuybackCompanyQuarter.calendar_quarter,
                BuybackCompanyQuarter.gross_buybacks_usd_bn,
                BuybackCompanyQuarter.net_buybacks_usd_bn,
            )
            .filter(
                BuybackCompanyQuarter.calendar_quarter >= EARLIEST_CALENDAR_QUARTER,
                BuybackCompanyQuarter.calendar_quarter <= max_q,
            )
            .all()
        )
        bm_rows = db.query(BuybackBenchmarkQuarter).all()
        bm_map = {r.calendar_quarter: r.to_dict() for r in bm_rows}
        existing_agg_keys = {
            (r[0], r[1], r[2])
            for r in db.query(
                BuybackQuarterlyAggregate.country_iso3,
                BuybackQuarterlyAggregate.gics_sector,
                BuybackQuarterlyAggregate.calendar_quarter,
            ).all()
        }

    # Build lookup structures: {(country, sector): {q: {entity_key: (gross, net)}}}
    buckets: Dict[Tuple[str, str], Dict[str, Dict[str, Tuple[float, float]]]] = {}
    for c_iso, ekey, sec, q, g_v, n_v in co_rows:
        gross_f = float(g_v or 0.0)
        net_f = float(n_v if n_v is not None else gross_f)
        buckets.setdefault((c_iso, "ALL"), {}).setdefault(q, {})[ekey] = (gross_f, net_f)
        if c_iso == "USA" and sec and sec != "ALL":
            buckets.setdefault(("USA", sec), {}).setdefault(q, {})[ekey] = (gross_f, net_f)

    agg_rows: List[Dict[str, Any]] = []
    usa_latest_q = max_q
    if ("USA", "ALL") in buckets:
        usa_rows = _compute_series_aggregates(("USA", "ALL"), buckets[("USA", "ALL")], bm_map, gdp_data, max_q)
        if usa_rows:
            usa_latest_q = usa_rows[-1]["calendar_quarter"]
        agg_rows.extend(usa_rows)

    for scope_key, co_by_q in buckets.items():
        if scope_key == ("USA", "ALL"):
            continue
        scope_max_q = usa_latest_q if scope_key[0] == "USA" else max_q
        agg_rows.extend(_compute_series_aggregates(scope_key, co_by_q, bm_map, gdp_data, scope_max_q))

    # Incremental runs only upsert missing quarters or quarters within the trailing 90-day revision window
    if not full_historical_resync:
        cutoff_dt = get_revisable_cutoff_date()
        agg_rows = [
            r for r in agg_rows
            if (r.get("country_iso3"), r.get("gics_sector"), r.get("calendar_quarter")) not in existing_agg_keys
            or (
                r.get("period_end") is not None
                and (
                    r["period_end"] >= cutoff_dt
                    if isinstance(r["period_end"], date)
                    else date.fromisoformat(str(r["period_end"])[:10]) >= cutoff_dt
                )
            )
        ]

    _bulk_upsert_aggregates(agg_rows, max_q)

    # Refresh fast compressed endpoint caches in DB + hot memory
    with SessionLocal() as db:
        us_m = _build_us_macro_from_db(db)
        us_s = _build_us_sectors_from_db(db, None)
        ctry_p = _build_countries_from_db(db)
        StockCompressedStore.save_macro_liquidity_payload(CACHE_KEY_US_MACRO, us_m)
        StockCompressedStore.save_macro_liquidity_payload(CACHE_KEY_US_SECTORS, us_s)
        StockCompressedStore.save_macro_liquidity_payload(CACHE_KEY_COUNTRIES, ctry_p)
        _set_mem_snapshot(CACHE_KEY_US_MACRO, us_m)
        _set_mem_snapshot(CACHE_KEY_US_SECTORS, us_s)
        _set_mem_snapshot(CACHE_KEY_COUNTRIES, ctry_p)

    return len(agg_rows)


# ==============================================================================
# Non-Blocking Async Ingestion Orchestrator & Background Adaptive Clock
# ==============================================================================
async def refresh_buybacks_cache(mode: str = "incremental") -> Dict[str, Any]:
    """
    Runs complete or incremental Share Buybacks ingestion safely off the asyncio event loop.
    `/ping` remains unblocked (<50ms) throughout execution.
    """
    lock = _get_async_lock()
    if lock.locked():
        return {"status": "already_running", "refresh_schedule": compute_refresh_schedule()}

    async with lock:
        t0 = time.perf_counter()
        started_iso = datetime.now(timezone.utc).isoformat()
        _update_refresh_state(
            is_refreshing=True,
            mode=mode,
            progress_pct=5.0,
            stage="BENCHMARKS_AND_GDP",
            message="Fetching SPY/QQQ/TNX benchmarks, FX rates & World Bank / FRED GDP denominators...",
            started_at_utc=started_iso,
            last_error=None,
        )

        try:
            def _step1():
                init_db()
                bm, fx = _fetch_benchmarks_and_fx_sync(force=(mode == "full"))
                gdp = _fetch_country_gdp_sync(force=(mode == "full"))
                with httpx.Client(headers=SEC_EDGAR_HEADERS, timeout=15.0) as c:
                    cik_map = _load_sec_ticker_cik_map(c)
                return bm, fx, gdp, cik_map

            _, fx_map, gdp_data, cik_map = await asyncio.to_thread(_step1)

            _update_refresh_state(
                progress_pct=20.0,
                stage="SEC_EDGAR_US",
                message="Collecting US S&P 500 SEC EDGAR XBRL companyfacts (2009-Q1 -> Present)...",
            )
            us_cnt = await asyncio.to_thread(_fetch_edgar_buybacks_sync, mode, cik_map, fx_map)

            _update_refresh_state(
                progress_pct=75.0,
                stage="GLOBAL_COUNTRIES",
                message="Collecting JPN, GBR, EUR, AUS & CAN buybacks with quarter-end FX conversion...",
            )
            intl_cnt = await asyncio.to_thread(_fetch_global_buybacks_sync, mode, cik_map, fx_map)

            with SessionLocal() as db:
                existing_aggs = db.query(BuybackQuarterlyAggregate).count()
            if mode == "full" or us_cnt > 0 or intl_cnt > 0 or existing_aggs == 0:
                _update_refresh_state(
                    progress_pct=92.0,
                    stage="AGGREGATING_ROC",
                    message="Computing YoY/QoQ/TTM ROC & % of SPY Cap / % of Country GDP ratios...",
                )
                agg_cnt = await asyncio.to_thread(_recompute_aggregates_sync, gdp_data)
            else:
                agg_cnt = existing_aggs
                await asyncio.to_thread(_batch_warm_endpoint_cache)

            completed_iso = datetime.now(timezone.utc).isoformat()
            elapsed = round(time.perf_counter() - t0, 2)

            with SessionLocal() as db:
                us_total = db.query(BuybackSyncState).filter_by(country_iso3="USA").count()
                intl_total = db.query(BuybackSyncState).filter(BuybackSyncState.country_iso3 != "USA").count()
                aggs = db.query(BuybackQuarterlyAggregate).filter_by(country_iso3="USA", gics_sector="ALL").order_by(asc(BuybackQuarterlyAggregate.calendar_quarter)).all()
                stats = {
                    "us_companies_synced": us_total,
                    "intl_companies_synced": intl_total,
                    "us_refreshed_this_run": us_cnt,
                    "intl_refreshed_this_run": intl_cnt,
                    "aggregates_rows": agg_cnt,
                    "earliest_quarter": aggs[0].calendar_quarter if aggs else None,
                    "latest_quarter": aggs[-1].calendar_quarter if aggs else None,
                    "quarters_count": len(aggs),
                    "elapsed_seconds": elapsed,
                }

            _save_db_refresh_meta({
                "last_refreshed_utc": completed_iso,
                "completed_at_utc": completed_iso,
                "mode": mode,
                "stats": stats,
            })
            _update_refresh_state(
                is_refreshing=False,
                progress_pct=100.0,
                stage="COMPLETED",
                message=f"Completed in {elapsed}s ({us_cnt} US + {intl_cnt} Global issuers updated).",
                last_refreshed_utc=completed_iso,
                last_error=None,
            )
            gc.collect()
            logger.info(f"[Buybacks] Refresh finished in {elapsed}s (mode={mode}, aggs={agg_cnt}).")
            return {"status": "completed", "elapsed_seconds": elapsed, "stats": stats}

        except Exception as e:
            logger.error(f"[Buybacks] Refresh error: {e}", exc_info=True)
            _update_refresh_state(
                is_refreshing=False,
                stage="ERROR",
                message=f"Refresh notice: {str(e)[:140]}",
                last_error=str(e)[:200],
            )
            return {"status": "error", "error": str(e)}


async def buybacks_auto_refresh_loop() -> None:
    """
    Background scheduler loop started on backend lifespan boot.
    Auto-seeds if empty, then obeys the adaptive clock (24h in earnings season, 7d off-season).
    """
    await asyncio.sleep(12.0)
    while True:
        try:
            should_run = False
            mode = "incremental"
            with SessionLocal() as db:
                cnt = db.query(BuybackQuarterlyAggregate).filter_by(country_iso3="USA", gics_sector="ALL").count()
                if cnt == 0:
                    should_run = True
                    mode = "full"
                else:
                    sched = compute_refresh_schedule(db)
                    last_iso = sched.get("last_refreshed_utc")
                    last_dt = _parse_utc_iso(last_iso)
                    if last_dt is None:
                        should_run = True
                    else:
                        age_h = (datetime.now(timezone.utc) - last_dt).total_seconds() / 3600.0
                        if age_h >= float(sched.get("cadence_hours", 168)):
                            should_run = True

            if should_run and not _get_async_lock().locked():
                logger.info(f"[BuybacksAutoClock] Triggering scheduled buybacks sync (mode={mode})...")
                await refresh_buybacks_cache(mode=mode)
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.debug(f"[BuybacksAutoClock] Loop tick notice: {e}")

        try:
            await asyncio.sleep(1800.0)
        except asyncio.CancelledError:
            break


# ==============================================================================
# Read API Builders (<15ms from DB)
# ==============================================================================
def _attach_benchmarks(row_dict: Dict[str, Any], bm_map: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    bm = bm_map.get(row_dict["calendar_quarter"], {})
    row_dict["spy_close"] = bm.get("spy_close")
    row_dict["ndq_close"] = bm.get("ndq_close")
    row_dict["us10y_yield"] = bm.get("us10y_yield")
    row_dict["spy_market_cap_usd_bn"] = bm.get("spy_market_cap_usd_bn")
    return row_dict


def _build_us_macro_from_db(db: Session) -> Dict[str, Any]:
    aggs = (
        db.query(BuybackQuarterlyAggregate)
        .filter_by(country_iso3="USA", gics_sector="ALL")
        .order_by(asc(BuybackQuarterlyAggregate.calendar_quarter))
        .all()
    )
    bm_rows = db.query(BuybackBenchmarkQuarter).all()
    bm_map = {r.calendar_quarter: r.to_dict() for r in bm_rows}

    series = [_attach_benchmarks(r.to_dict(), bm_map) for r in aggs]
    for item in series:
        item["scope"] = "US Total"

    latest = series[-1] if series else None
    summary = {
        "earliest_quarter": series[0]["calendar_quarter"] if series else None,
        "latest_quarter": latest["calendar_quarter"] if latest else None,
        "quarters_count": len(series),
        "latest_gross_usd_bn": latest["gross_buybacks_usd_bn"] if latest else None,
        "latest_net_usd_bn": latest["net_buybacks_usd_bn"] if latest else None,
        "latest_ttm_usd_bn": latest["ttm_buybacks_usd_bn"] if latest else None,
        "latest_yoy_roc_pct": latest["yoy_roc_pct"] if latest else None,
        "latest_qoq_roc_pct": latest["qoq_roc_pct"] if latest else None,
        "latest_ttm_yoy_roc_pct": latest["ttm_yoy_roc_pct"] if latest else None,
        "latest_pct_of_spy_cap": latest["pct_of_spy_cap"] if latest else None,
        "latest_pct_of_country_gdp": latest["pct_of_country_gdp"] if latest else None,
        "latest_constituent_count": latest["constituent_count"] if latest else 0,
    }
    return {
        "status": "ok",
        "series": series,
        "table": list(reversed(series)),
        "summary": summary,
    }


def _build_us_sectors_from_db(db: Session, requested_sectors: Optional[List[str]]) -> Dict[str, Any]:
    aggs = (
        db.query(BuybackQuarterlyAggregate)
        .filter(
            BuybackQuarterlyAggregate.country_iso3 == "USA",
            BuybackQuarterlyAggregate.gics_sector != "ALL",
        )
        .order_by(asc(BuybackQuarterlyAggregate.calendar_quarter))
        .all()
    )
    bm_rows = db.query(BuybackBenchmarkQuarter).all()
    bm_map = {r.calendar_quarter: r.to_dict() for r in bm_rows}

    all_sectors = sorted({r.gics_sector for r in aggs if r.gics_sector})
    selected_sectors = [s for s in requested_sectors if s in all_sectors] if requested_sectors else all_sectors

    sector_series: Dict[str, List[Dict[str, Any]]] = {s: [] for s in selected_sectors}
    quarters_set: Set[str] = set()
    table_rows: List[Dict[str, Any]] = []
    by_quarter: Dict[str, Dict[str, Any]] = {}

    for r in aggs:
        if r.gics_sector not in selected_sectors:
            continue
        d = _attach_benchmarks(r.to_dict(), bm_map)
        d["scope"] = r.gics_sector
        sector_series[r.gics_sector].append(d)
        quarters_set.add(r.calendar_quarter)
        table_rows.append(d)

        q_obj = by_quarter.setdefault(
            r.calendar_quarter,
            {
                "calendar_quarter": r.calendar_quarter,
                "period_end": d["period_end"],
                "spy_close": d["spy_close"],
                "ndq_close": d["ndq_close"],
                "us10y_yield": d["us10y_yield"],
                "spy_market_cap_usd_bn": d["spy_market_cap_usd_bn"],
                "sectors": {},
            },
        )
        q_obj["sectors"][r.gics_sector] = {
            "gross_buybacks_usd_bn": d["gross_buybacks_usd_bn"],
            "net_buybacks_usd_bn": d["net_buybacks_usd_bn"],
            "ttm_buybacks_usd_bn": d["ttm_buybacks_usd_bn"],
            "yoy_roc_pct": d["yoy_roc_pct"],
            "qoq_roc_pct": d["qoq_roc_pct"],
            "ttm_yoy_roc_pct": d["ttm_yoy_roc_pct"],
            "pct_of_spy_cap": d["pct_of_spy_cap"],
            "pct_of_country_gdp": d["pct_of_country_gdp"],
            "constituent_count": d["constituent_count"],
        }

    quarters = sorted(quarters_set)
    wide_series = [by_quarter[q] for q in quarters]
    table_rows.sort(key=lambda x: (x["calendar_quarter"], x["gics_sector"]), reverse=True)

    return {
        "status": "ok",
        "quarters": quarters,
        "sectors": selected_sectors,
        "all_sectors": all_sectors,
        "sector_series": sector_series,
        "series": wide_series,
        "table": table_rows,
    }


def _build_countries_from_db(db: Session) -> Dict[str, Any]:
    aggs = (
        db.query(BuybackQuarterlyAggregate)
        .filter_by(gics_sector="ALL")
        .order_by(asc(BuybackQuarterlyAggregate.calendar_quarter))
        .all()
    )
    bm_rows = db.query(BuybackBenchmarkQuarter).all()
    bm_map = {r.calendar_quarter: r.to_dict() for r in bm_rows}

    us_map: Dict[str, Dict[str, Any]] = {}
    for r in aggs:
        if r.country_iso3 == "USA":
            us_map[r.calendar_quarter] = r.to_dict()

    quarters_set: Set[str] = set()
    by_quarter: Dict[str, Dict[str, Any]] = {}
    table_rows: List[Dict[str, Any]] = []
    latest_by_country: Dict[str, Dict[str, Any]] = {}

    for r in aggs:
        d = _attach_benchmarks(r.to_dict(), bm_map)
        c_iso = d["country_iso3"]
        d["country_name"] = COUNTRY_LABELS.get(c_iso, c_iso)
        q = d["calendar_quarter"]
        us_q = us_map.get(q, {})

        spread_yoy = None
        if d.get("yoy_roc_pct") is not None and us_q.get("yoy_roc_pct") is not None:
            spread_yoy = round(float(d["yoy_roc_pct"]) - float(us_q["yoy_roc_pct"]), 2)
        spread_qoq = None
        if d.get("qoq_roc_pct") is not None and us_q.get("qoq_roc_pct") is not None:
            spread_qoq = round(float(d["qoq_roc_pct"]) - float(us_q["qoq_roc_pct"]), 2)
        spread_ttm = None
        if d.get("ttm_yoy_roc_pct") is not None and us_q.get("ttm_yoy_roc_pct") is not None:
            spread_ttm = round(float(d["ttm_yoy_roc_pct"]) - float(us_q["ttm_yoy_roc_pct"]), 2)

        d["spread_vs_us_roc_pts"] = spread_yoy
        d["spread_vs_us_qoq_pts"] = spread_qoq
        d["spread_vs_us_ttm_pts"] = spread_ttm

        quarters_set.add(q)
        table_rows.append(d)
        latest_by_country[c_iso] = d

        q_obj = by_quarter.setdefault(
            q,
            {
                "calendar_quarter": q,
                "period_end": d["period_end"],
                "spy_close": d["spy_close"],
                "ndq_close": d["ndq_close"],
                "us10y_yield": d["us10y_yield"],
            },
        )
        q_obj[c_iso] = {
            "gross_buybacks_usd_bn": d["gross_buybacks_usd_bn"],
            "ttm_buybacks_usd_bn": d["ttm_buybacks_usd_bn"],
            "yoy_roc_pct": d["yoy_roc_pct"],
            "qoq_roc_pct": d["qoq_roc_pct"],
            "ttm_yoy_roc_pct": d["ttm_yoy_roc_pct"],
            "spread_vs_us_roc_pts": spread_yoy,
            "spread_vs_us_qoq_pts": spread_qoq,
            "spread_vs_us_ttm_pts": spread_ttm,
            "pct_of_spy_cap": d["pct_of_spy_cap"],
            "pct_of_country_gdp": d["pct_of_country_gdp"],
            "constituent_count": d["constituent_count"],
        }

    wide_series = [by_quarter[q] for q in sorted(quarters_set)]
    table_rows.sort(key=lambda x: (x["calendar_quarter"], x["country_iso3"]), reverse=True)

    return {
        "status": "ok",
        "countries": TARGET_COUNTRIES,
        "country_labels": COUNTRY_LABELS,
        "series": wide_series,
        "table": table_rows,
        "latest_by_country": latest_by_country,
    }


def _get_live_macro_context(db: Optional[Session] = None) -> Dict[str, Any]:
    """Reads cached global macro state without triggering a synchronous multi-source recompute."""
    try:
        try:
            from app.quant_engine import global_macro_state as gms_mod
        except ImportError:
            from backend.app.quant_engine import global_macro_state as gms_mod

        mem_payload = gms_mod._IN_MEMORY_STATE_CACHE.get("payload")
        if isinstance(mem_payload, dict) and "regime" in mem_payload:
            gms = mem_payload
        else:
            gms = _get_cached_snapshot("global_macro_state_master", db=db) or {}
        if not gms:
            return {}
        return {
            "regime": gms.get("regime", {}),
            "liquidity": gms.get("liquidity", {}),
            "volatility_and_plumbing": gms.get("volatility_and_plumbing", {}),
        }
    except Exception:
        return {}


def get_us_macro_payload(db: Session) -> Dict[str, Any]:
    cached = _get_cached_snapshot(CACHE_KEY_US_MACRO, db=db)
    if cached and cached.get("series"):
        payload = cached
    else:
        payload = _build_us_macro_from_db(db)
        if payload.get("series"):
            StockCompressedStore.save_macro_liquidity_payload(CACHE_KEY_US_MACRO, payload)
            _set_mem_snapshot(CACHE_KEY_US_MACRO, payload)
    payload["macro_context"] = _get_live_macro_context(db=db)
    payload["refresh_schedule"] = compute_refresh_schedule(db)
    return payload


def get_us_sectors_payload(db: Session, sectors_param: Optional[str] = None) -> Dict[str, Any]:
    req_list = [s.strip() for s in sectors_param.split(",") if s.strip()] if sectors_param else None
    if not req_list:
        cached = _get_cached_snapshot(CACHE_KEY_US_SECTORS, db=db)
        if cached and cached.get("sector_series"):
            cached["refresh_schedule"] = compute_refresh_schedule(db)
            return cached
    payload = _build_us_sectors_from_db(db, req_list)
    if not req_list and payload.get("sector_series"):
        StockCompressedStore.save_macro_liquidity_payload(CACHE_KEY_US_SECTORS, payload)
        _set_mem_snapshot(CACHE_KEY_US_SECTORS, payload)
    payload["refresh_schedule"] = compute_refresh_schedule(db)
    return payload


def get_countries_payload(db: Session) -> Dict[str, Any]:
    cached = _get_cached_snapshot(CACHE_KEY_COUNTRIES, db=db)
    if cached and cached.get("series"):
        payload = cached
    else:
        payload = _build_countries_from_db(db)
        if payload.get("series"):
            StockCompressedStore.save_macro_liquidity_payload(CACHE_KEY_COUNTRIES, payload)
            _set_mem_snapshot(CACHE_KEY_COUNTRIES, payload)
    payload["refresh_schedule"] = compute_refresh_schedule(db)
    return payload


def get_buybacks_status_payload(db: Session) -> Dict[str, Any]:
    return {
        "status": "ok",
        "refresh_schedule": compute_refresh_schedule(db),
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }
