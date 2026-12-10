"""
backend/app/quant_engine/revisions_breadth_engine.py
====================================================
Phase 3 Module 3 (Step B2): Point-in-Time FactorWatch Earnings & Revenue Revisions Breadth.

Policy Compliance (`historical_policy.py`):
- Daily FY1/FY2 EPS & FY1 Revenue snapshots in `earnings_consensus_snapshots` are strictly
  **append-only**: past settled dates are NEVER overwritten or back-edited.
- While DB history contains `< 5` trading days, returns `"status": "WARMING_UP (N/5 days)"`
  alongside current-day consensus summary — NEVER synthesizes fake historical revisions.
"""

import asyncio
import logging
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import yfinance as yf

try:
    from app.db import SessionLocal
    from app.db.stock_compressed_store import StockCompressedStore
    from app.models.db_models import EarningsConsensusSnapshot
except ImportError:
    from backend.app.db import SessionLocal
    from backend.app.db.stock_compressed_store import StockCompressedStore
    from backend.app.models.db_models import EarningsConsensusSnapshot

logger = logging.getLogger("macropulse.revisions_breadth")

_REV_CACHE_KEY = "revisions_breadth_master_v1"
_REV_CACHE_TTL_SEC = 4 * 3600
_MEM_LOCK = threading.Lock()
_MEM_CACHE: Dict[str, Any] = {"payload": None, "ts": 0.0}

# Top liquid institutional leaders across all 11 SPDR Sector ETFs (~132 tickers)
SPDR_SECTOR_LEADERS: Dict[str, Tuple[str, List[str]]] = {
    "XLK": ("Information Technology", ["AAPL", "MSFT", "NVDA", "AVGO", "ORCL", "CRM", "AMD", "ADBE", "CSCO", "ACN", "INTU", "QCOM"]),
    "XLF": ("Financials", ["BRK-B", "JPM", "V", "MA", "BAC", "WFC", "GS", "MS", "SPGI", "BLK", "AXP", "C"]),
    "XLV": ("Health Care", ["LLY", "UNH", "JNJ", "ABBV", "MRK", "TMO", "ABT", "ISRG", "DHR", "AMGN", "PFE", "SYK"]),
    "XLY": ("Consumer Discretionary", ["AMZN", "TSLA", "HD", "MCD", "LOW", "BKNG", "TJX", "NKE", "SBUX", "CMG", "MAR", "ORLY"]),
    "XLP": ("Consumer Staples", ["WMT", "COST", "PG", "KO", "PEP", "PM", "MDLZ", "MO", "CL", "TGT", "KMB", "KR"]),
    "XLE": ("Energy", ["XOM", "CVX", "COP", "EOG", "SLB", "MPC", "PSX", "VLO", "WMB", "OKE", "HAL", "BKR"]),
    "XLI": ("Industrials", ["GE", "CAT", "UNP", "RTX", "HON", "ETN", "UPS", "BA", "LMT", "DE", "ADP", "PH"]),
    "XLB": ("Materials", ["LIN", "APD", "SHW", "FCX", "ECL", "NEM", "NUE", "DOW", "VMC", "MLM", "CTVA", "PPG"]),
    "XLU": ("Utilities", ["NEE", "SO", "DUK", "CEG", "SRE", "AEP", "D", "EXC", "VST", "XEL", "PCG", "ED"]),
    "XLRE": ("Real Estate", ["PLD", "AMT", "EQIX", "WELL", "SPG", "DLR", "O", "PSA", "CCI", "VICI", "CBRE", "EXR"]),
    "XLC": ("Communication Services", ["META", "GOOGL", "NFLX", "TMUS", "DIS", "VZ", "T", "CMCSA", "EA", "TTWO", "OMC", "IPG"]),
}


def _safe_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        fv = float(val)
        if math.isnan(fv) or math.isinf(fv):
            return None
        return fv
    except Exception:
        return None


def _safe_int(val: Any) -> Optional[int]:
    if val is None:
        return None
    try:
        fv = float(val)
        if math.isnan(fv) or math.isinf(fv):
            return None
        return int(round(fv))
    except Exception:
        return None


def _fetch_single_consensus(ticker: str, sector: str) -> Optional[Dict[str, Any]]:
    try:
        tk = yf.Ticker(ticker)
        ee = tk.earnings_estimate
        if ee is None or ee.empty:
            return None

        fy1_eps = None
        fy2_eps = None
        analyst_count = None
        if "0y" in ee.index:
            fy1_eps = _safe_float(ee.loc["0y"].get("avg"))
            analyst_count = _safe_int(ee.loc["0y"].get("numberOfAnalysts"))
        if "+1y" in ee.index:
            fy2_eps = _safe_float(ee.loc["+1y"].get("avg"))
            if analyst_count is None:
                analyst_count = _safe_int(ee.loc["+1y"].get("numberOfAnalysts"))

        if analyst_count is None or analyst_count < 3 or fy1_eps is None:
            return None

        fy1_rev = None
        try:
            re = tk.revenue_estimate
            if re is not None and not re.empty and "0y" in re.index:
                fy1_rev = _safe_float(re.loc["0y"].get("avg"))
        except Exception:
            fy1_rev = None

        return {
            "ticker": ticker,
            "sector": sector,
            "fy1_eps": round(fy1_eps, 4),
            "fy2_eps": round(fy2_eps, 4) if fy2_eps is not None else None,
            "fy1_rev": round(fy1_rev, 2) if fy1_rev is not None else None,
            "analyst_count": analyst_count,
        }
    except Exception:
        return None


class RevisionsBreadthEngine:
    """Ingests point-in-time consensus snapshots and computes 5D/20D/60D Revisions Breadth."""

    @classmethod
    def sync_daily_consensus_snapshots(
        cls,
        force_today: bool = False,
        max_tickers: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Append-only daily consensus sync across the 11 SPDR Sector ETF leader baskets.
        Strictly enforces `analyst_count >= 3` and NEVER overwrites settled past dates.
        """
        t0 = time.perf_counter()
        today_dt = datetime.now(timezone.utc).date()

        if not force_today:
            try:
                with SessionLocal() as db:
                    existing_cnt = (
                        db.query(EarningsConsensusSnapshot)
                        .filter(EarningsConsensusSnapshot.as_of_date == today_dt)
                        .count()
                    )
                if existing_cnt >= 20:
                    return {
                        "status": "already_synced_today",
                        "as_of_date": today_dt.isoformat(),
                        "rows_today": existing_cnt,
                    }
            except Exception as exc:
                logger.debug(f"[RevisionsBreadth] Pre-check notice: {exc}")

        work_items: List[Tuple[str, str]] = []
        seen: set = set()
        for _, (sec_name, tks) in SPDR_SECTOR_LEADERS.items():
            for tk in tks:
                if tk not in seen:
                    seen.add(tk)
                    work_items.append((tk, sec_name))
        if max_tickers is not None and max_tickers > 0:
            work_items = work_items[:max_tickers]

        fetched: List[Dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=8) as pool:
            futs = [pool.submit(_fetch_single_consensus, tk, sec) for tk, sec in work_items]
            for fut in as_completed(futs):
                try:
                    row = fut.result()
                    if row:
                        fetched.append(row)
                except Exception:
                    continue

        if not fetched:
            return {
                "status": "UPSTREAM_UNAVAILABLE",
                "as_of_date": today_dt.isoformat(),
                "saved_rows": 0,
                "elapsed_seconds": round(time.perf_counter() - t0, 2),
            }

        saved = 0
        try:
            with SessionLocal() as db:
                for item in fetched:
                    row_id = f"{item['ticker']}:{today_dt.isoformat()}"
                    rec = db.query(EarningsConsensusSnapshot).filter_by(id=row_id).first()
                    if rec is None:
                        rec = EarningsConsensusSnapshot(
                            id=row_id,
                            as_of_date=today_dt,
                            ticker=item["ticker"],
                        )
                        db.add(rec)
                    # Only update today_dt (append-only policy; past dates are never touched)
                    rec.sector = item["sector"]
                    rec.fy1_eps = item["fy1_eps"]
                    rec.fy2_eps = item["fy2_eps"]
                    rec.fy1_rev = item["fy1_rev"]
                    rec.analyst_count = item["analyst_count"]
                    rec.updated_at = datetime.now(timezone.utc)
                    saved += 1
                db.commit()
        except Exception as exc:
            logger.warning(f"[RevisionsBreadth] DB persist error: {exc}")
            return {"status": f"DB_ERROR: {exc}", "saved_rows": 0}

        return {
            "status": "ok",
            "as_of_date": today_dt.isoformat(),
            "attempted": len(work_items),
            "saved_rows": saved,
            "elapsed_seconds": round(time.perf_counter() - t0, 2),
        }

    @classmethod
    async def sync_daily_consensus_snapshots_async(cls, force_today: bool = False) -> Dict[str, Any]:
        return await asyncio.to_thread(cls.sync_daily_consensus_snapshots, force_today)

    @classmethod
    def get_cached_payload(cls) -> Optional[Dict[str, Any]]:
        now = time.time()
        with _MEM_LOCK:
            if _MEM_CACHE["payload"] and (now - _MEM_CACHE["ts"]) < _REV_CACHE_TTL_SEC:
                return _MEM_CACHE["payload"]
        try:
            db_cached = StockCompressedStore.get_macro_liquidity_payload(
                _REV_CACHE_KEY, max_age_seconds=_REV_CACHE_TTL_SEC
            )
            if db_cached and "status" in db_cached:
                with _MEM_LOCK:
                    _MEM_CACHE["payload"] = db_cached
                    _MEM_CACHE["ts"] = now
                return db_cached
        except Exception:
            pass
        return None

    @classmethod
    def compute_revisions_breadth(cls, force_refresh: bool = False) -> Dict[str, Any]:
        """
        Compares latest snapshot against t-5, t-20, and t-60 trading dates (>=0.1% threshold).
        Returns `"WARMING_UP (N/5 days)"` whenever `< 5` distinct dates are persisted.
        """
        if not force_refresh:
            cached = cls.get_cached_payload()
            if cached:
                return cached

        with SessionLocal() as db:
            distinct_dates = [
                r[0]
                for r in db.query(EarningsConsensusSnapshot.as_of_date)
                .distinct()
                .order_by(EarningsConsensusSnapshot.as_of_date.desc())
                .limit(70)
                .all()
            ]
            if not distinct_dates:
                return {
                    "status": "WARMING_UP (0/5 days)",
                    "history_days_available": 0,
                    "as_of_date": None,
                    "tracked_tickers": 0,
                    "sector_breadth": [],
                    "top_upward_revisions": [],
                    "top_downward_revisions": [],
                    "current_day_consensus": [],
                    "note": "No daily consensus snapshots recorded yet; run Global Refresh to seed Day 1.",
                }

            latest_dt = distinct_dates[0]
            latest_rows = (
                db.query(EarningsConsensusSnapshot)
                .filter(EarningsConsensusSnapshot.as_of_date == latest_dt)
                .all()
            )
            current_consensus = [
                {
                    "ticker": r.ticker,
                    "sector": r.sector,
                    "fy1_eps": r.fy1_eps,
                    "fy2_eps": r.fy2_eps,
                    "fy1_rev_bn": round(r.fy1_rev / 1e9, 2) if r.fy1_rev else None,
                    "analyst_count": r.analyst_count,
                }
                for r in latest_rows
            ]

            n_days = len(distinct_dates)
            if n_days < 5:
                payload = {
                    "status": f"WARMING_UP ({n_days}/5 days)",
                    "history_days_available": n_days,
                    "as_of_date": latest_dt.isoformat(),
                    "tracked_tickers": len(current_consensus),
                    "sector_breadth": [],
                    "top_upward_revisions": [],
                    "top_downward_revisions": [],
                    "current_day_consensus": sorted(
                        current_consensus, key=lambda x: (x["analyst_count"] or 0), reverse=True
                    )[:25],
                    "note": f"Collecting point-in-time daily consensus snapshots ({n_days}/5 trading days needed for 5D Revisions Breadth).",
                }
                StockCompressedStore.save_macro_liquidity_payload(_REV_CACHE_KEY, payload)
                return payload

            dt_5 = distinct_dates[min(4, n_days - 1)]
            dt_20 = distinct_dates[min(19, n_days - 1)] if n_days >= 15 else None
            dt_60 = distinct_dates[min(59, n_days - 1)] if n_days >= 45 else None

            def _load_map(target_dt: Optional[date]) -> Dict[str, EarningsConsensusSnapshot]:
                if target_dt is None:
                    return {}
                rows = (
                    db.query(EarningsConsensusSnapshot)
                    .filter(EarningsConsensusSnapshot.as_of_date == target_dt)
                    .all()
                )
                return {r.ticker: r for r in rows}

            map_5 = _load_map(dt_5)
            map_20 = _load_map(dt_20)
            map_60 = _load_map(dt_60)

        def _pct_delta(now_v: Optional[float], prev_v: Optional[float]) -> Optional[float]:
            if now_v is None or prev_v is None or abs(prev_v) < 1e-6:
                return None
            return round(((now_v - prev_v) / abs(prev_v)) * 100.0, 2)

        def _dir_flag(chg_pct: Optional[float]) -> Optional[int]:
            if chg_pct is None:
                return None
            if chg_pct >= 0.1:
                return 1
            if chg_pct <= -0.1:
                return -1
            return 0

        stock_revisions: List[Dict[str, Any]] = []
        sector_buckets: Dict[str, List[Dict[str, Any]]] = {}

        for r in latest_rows:
            p5 = map_5.get(r.ticker)
            p20 = map_20.get(r.ticker) if map_20 else None
            p60 = map_60.get(r.ticker) if map_60 else None

            eps_5d = _pct_delta(r.fy1_eps, p5.fy1_eps if p5 else None)
            rev_5d = _pct_delta(r.fy1_rev, p5.fy1_rev if p5 else None)
            eps_20d = _pct_delta(r.fy1_eps, p20.fy1_eps if p20 else None)
            eps_60d = _pct_delta(r.fy1_eps, p60.fy1_eps if p60 else None)

            item = {
                "ticker": r.ticker,
                "sector": r.sector,
                "fy1_eps": r.fy1_eps,
                "fy2_eps": r.fy2_eps,
                "analyst_count": r.analyst_count,
                "eps_5d_chg_pct": eps_5d,
                "rev_5d_chg_pct": rev_5d,
                "eps_20d_chg_pct": eps_20d,
                "eps_60d_chg_pct": eps_60d,
                "eps_5d_dir": _dir_flag(eps_5d),
                "rev_5d_dir": _dir_flag(rev_5d),
                "eps_20d_dir": _dir_flag(eps_20d),
            }
            stock_revisions.append(item)
            sector_buckets.setdefault(r.sector, []).append(item)

        def _breadth_pct(items: List[Dict[str, Any]], key: str) -> Optional[float]:
            vals = [x[key] for x in items if x.get(key) is not None]
            if not vals:
                return None
            raised = sum(1 for v in vals if v > 0) / len(vals) * 100.0
            lowered = sum(1 for v in vals if v < 0) / len(vals) * 100.0
            return round(raised - lowered, 1)

        sector_summary: List[Dict[str, Any]] = []
        for sec, items in sector_buckets.items():
            sector_summary.append({
                "sector": sec,
                "tickers_count": len(items),
                "net_eps_breadth_5d_pct": _breadth_pct(items, "eps_5d_dir"),
                "net_rev_breadth_5d_pct": _breadth_pct(items, "rev_5d_dir"),
                "net_eps_breadth_20d_pct": _breadth_pct(items, "eps_20d_dir"),
            })
        sector_summary.sort(key=lambda x: (x["net_eps_breadth_5d_pct"] if x["net_eps_breadth_5d_pct"] is not None else -999.0), reverse=True)

        valid_5d = [x for x in stock_revisions if x.get("eps_5d_chg_pct") is not None]
        top_up = sorted([x for x in valid_5d if x["eps_5d_chg_pct"] >= 0.1], key=lambda x: x["eps_5d_chg_pct"], reverse=True)[:15]
        top_dn = sorted([x for x in valid_5d if x["eps_5d_chg_pct"] <= -0.1], key=lambda x: x["eps_5d_chg_pct"])[:15]

        payload = {
            "status": "ok",
            "history_days_available": n_days,
            "as_of_date": latest_dt.isoformat(),
            "compare_5d_date": dt_5.isoformat(),
            "compare_20d_date": dt_20.isoformat() if dt_20 else None,
            "compare_60d_date": dt_60.isoformat() if dt_60 else None,
            "tracked_tickers": len(stock_revisions),
            "overall_net_eps_breadth_5d_pct": _breadth_pct(stock_revisions, "eps_5d_dir"),
            "overall_net_rev_breadth_5d_pct": _breadth_pct(stock_revisions, "rev_5d_dir"),
            "sector_breadth": sector_summary,
            "top_upward_revisions": top_up,
            "top_downward_revisions": top_dn,
            "stock_revisions": stock_revisions,
        }

        with _MEM_LOCK:
            _MEM_CACHE["payload"] = payload
            _MEM_CACHE["ts"] = time.time()
        try:
            StockCompressedStore.save_macro_liquidity_payload(_REV_CACHE_KEY, payload)
        except Exception:
            pass
        return payload
