"""
backend/app/ingestion/ibkr_borrow_client.py
===========================================
Free Institutional IBKR Short-Stock Availability & Borrow Fee Client.

Source:
  Anonymous FTP: ftp3.interactivebrokers.com -> /usa.txt
  Format: #SYM|CUR|NAME|CON|ISIN|REBATERATE|FEERATE|AVAILABLE

Policy Compliance (`historical_policy.py`):
- Refreshed once daily pre-market during Global Refresh (24h TTL in `macro_liquidity_cache`,
  key `ibkr_short_borrow_latest_v1`) and NEVER re-fetched on normal page loads.
- Surfaces verbatim `"UPSTREAM_UNAVAILABLE"` on FTP failure — never fabricates borrow fees.
"""

import asyncio
import ftplib
import io
import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional

logger = logging.getLogger("macropulse.ibkr_borrow")

_IBKR_FTP_HOST = "ftp2.interactivebrokers.com"
_IBKR_FTP_PATH = "/usa.txt"
_IBKR_FTP_ENDPOINTS = [
    ("ftp2.interactivebrokers.com", "shortstock", ""),
    ("ftp3.interactivebrokers.com", "shortstock", ""),
    ("ftp3.interactivebrokers.com", "anonymous", ""),
]
_IBKR_CACHE_KEY = "ibkr_short_borrow_latest_v1"
_IBKR_CACHE_TTL_SEC = 86400  # 24 hours
_FTP_RETRY_COOLDOWN_SEC = 900  # 15 minutes backoff after FTP attempt

_RAM_LOCK = threading.Lock()
_RAM_CACHE: Dict[str, Any] = {"payload": None, "ts": 0.0}
_LAST_FTP_ATTEMPT_TS: float = 0.0


def _parse_float(raw: str) -> Optional[float]:
    txt = (raw or "").strip()
    if not txt or txt.upper() in ("NA", "N/A", "NONE", "-"):
        return None
    try:
        return round(float(txt), 4)
    except ValueError:
        return None


def _parse_available_shares(raw: str) -> Optional[int]:
    txt = (raw or "").strip().lstrip(">").replace(",", "")
    if not txt or txt.upper() in ("NA", "N/A", "NONE", "-"):
        return None
    try:
        return int(float(txt))
    except ValueError:
        return None


class IBKRBorrowClient:
    """Ingests & caches IBKR US shortable shares & annualized borrow fee rates cleanly."""

    @classmethod
    def _parse_usa_txt(cls, raw_text: str) -> Dict[str, Dict[str, Any]]:
        records: Dict[str, Dict[str, Any]] = {}
        for line in raw_text.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or line.startswith("EOF"):
                continue
            parts = line.split("|")
            if len(parts) < 8:
                continue
            sym = parts[0].strip().upper()
            if not sym:
                continue
            rebate_rate = _parse_float(parts[5])
            fee_rate = _parse_float(parts[6])
            avail_shares = _parse_available_shares(parts[7])
            if fee_rate is None and avail_shares is None:
                continue

            hard_to_borrow = bool(fee_rate is not None and fee_rate >= 5.0)
            squeeze_borrow_alert = bool(
                (fee_rate is not None and fee_rate >= 15.0)
                or (avail_shares is not None and avail_shares < 50000)
            )
            records[sym] = {
                "symbol": sym,
                "currency": parts[1].strip(),
                "name": parts[2].strip(),
                "conid": parts[3].strip(),
                "isin": parts[4].strip(),
                "rebate_rate_pct": rebate_rate,
                "fee_rate_pct": fee_rate,
                "available_shares": avail_shares,
                "hard_to_borrow": hard_to_borrow,
                "squeeze_borrow_alert": squeeze_borrow_alert,
            }
        return records

    @classmethod
    def _load_cached_payload(cls, max_age_seconds: int = _IBKR_CACHE_TTL_SEC) -> Optional[Dict[str, Any]]:
        now = time.time()
        with _RAM_LOCK:
            if _RAM_CACHE["payload"] and (now - _RAM_CACHE["ts"]) < max_age_seconds:
                return _RAM_CACHE["payload"]
        try:
            try:
                from app.db.stock_compressed_store import StockCompressedStore
            except ImportError:
                from backend.app.db.stock_compressed_store import StockCompressedStore
            db_cached = StockCompressedStore.get_macro_liquidity_payload(
                _IBKR_CACHE_KEY, max_age_seconds=max_age_seconds
            )
            if db_cached and isinstance(db_cached.get("tickers"), dict) and db_cached["tickers"]:
                with _RAM_LOCK:
                    _RAM_CACHE["payload"] = db_cached
                    _RAM_CACHE["ts"] = now
                return db_cached
        except Exception as exc:
            logger.debug(f"[IBKRBorrow] DB cache read notice: {exc}")
        return None

    @classmethod
    def fetch_and_cache(cls, force_refresh: bool = False) -> Dict[str, Any]:
        """
        Downloads `/usa.txt` from `ftp3.interactivebrokers.com` (15s timeout),
        parses shortable shares & borrow fee rates, and persists into ZLIB-compressed
        `macro_liquidity_cache` (`ibkr_short_borrow_latest_v1`, 24h TTL).
        """
        if not force_refresh:
            cached = cls._load_cached_payload(max_age_seconds=_IBKR_CACHE_TTL_SEC)
            if cached:
                return {
                    "status": cached.get("status", "ok"),
                    "as_of_utc": cached.get("as_of_utc"),
                    "tickers_count": len(cached.get("tickers") or {}),
                    "_cache_hit": True,
                }

        records: Dict[str, Dict[str, Any]] = {}
        winning_host: Optional[str] = None
        last_err = "Unknown FTP error"
        for host, user, passwd in _IBKR_FTP_ENDPOINTS:
            buf = io.BytesIO()
            try:
                with ftplib.FTP(host, timeout=15) as ftp:
                    ftp.login(user, passwd)
                    ftp.retrbinary(f"RETR {_IBKR_FTP_PATH.lstrip('/')}", buf.write)
                raw_text = buf.getvalue().decode("utf-8", errors="ignore")
                parsed = cls._parse_usa_txt(raw_text)
                if not parsed:
                    raise ValueError(f"Empty or unparseable IBKR /usa.txt from {host}")
                records = parsed
                winning_host = host
                break
            except Exception as exc:
                last_err = f"{host} ({user}): {type(exc).__name__}: {exc}"
                logger.warning(f"[IBKRBorrow] FTP endpoint failed ({last_err})")

        if not records or not winning_host:
            logger.warning(f"[IBKRBorrow] All FTP endpoints failed: {last_err}")
            return {
                "status": "UPSTREAM_UNAVAILABLE",
                "error": last_err,
                "tickers_count": 0,
            }

        payload = {
            "status": "ok",
            "as_of_utc": datetime.now(timezone.utc).isoformat(),
            "source": f"ftp://{winning_host}{_IBKR_FTP_PATH}",
            "tickers_count": len(records),
            "tickers": records,
        }

        with _RAM_LOCK:
            _RAM_CACHE["payload"] = payload
            _RAM_CACHE["ts"] = time.time()

        try:
            try:
                from app.db.stock_compressed_store import StockCompressedStore
            except ImportError:
                from backend.app.db.stock_compressed_store import StockCompressedStore
            StockCompressedStore.save_macro_liquidity_payload(_IBKR_CACHE_KEY, payload)
        except Exception as exc:
            logger.warning(f"[IBKRBorrow] DB cache write error: {exc}")

        return {
            "status": "ok",
            "as_of_utc": payload["as_of_utc"],
            "tickers_count": len(records),
            "_cache_hit": False,
        }

    @classmethod
    async def fetch_and_cache_async(cls, force_refresh: bool = False) -> Dict[str, Any]:
        """Async wrapper executing anonymous FTP download off the event loop."""
        return await asyncio.to_thread(cls.fetch_and_cache, force_refresh)

    @classmethod
    def get_borrow_metrics(cls, ticker: str, allow_refresh: bool = True) -> Optional[Dict[str, Any]]:
        """
        O(1) lookup of cached IBKR shortable shares & annualized borrow fee rate for `ticker`.
        Refreshes at most once daily (or after 15m FTP retry cooldown) when `allow_refresh=True`,
        and falls back to the last persisted DB snapshot (up to 14d) if FTP is unavailable.
        """
        global _LAST_FTP_ATTEMPT_TS
        clean_tk = (ticker or "").strip().upper().lstrip("$")
        if not clean_tk:
            return None

        cached = cls._load_cached_payload(max_age_seconds=_IBKR_CACHE_TTL_SEC)
        is_stale = False

        if not cached and allow_refresh:
            should_attempt = False
            now = time.time()
            with _RAM_LOCK:
                if (now - _LAST_FTP_ATTEMPT_TS) >= _FTP_RETRY_COOLDOWN_SEC:
                    _LAST_FTP_ATTEMPT_TS = now
                    should_attempt = True
            if should_attempt:
                try:
                    cls.fetch_and_cache(force_refresh=True)
                except Exception as exc:
                    logger.debug(f"[IBKRBorrow] On-demand FTP refresh note: {exc}")
                cached = cls._load_cached_payload(max_age_seconds=_IBKR_CACHE_TTL_SEC)

        if not cached:
            cached = cls._load_cached_payload(max_age_seconds=14 * 86400)
            if cached:
                as_of_raw = cached.get("as_of_utc")
                is_stale = True
                if as_of_raw:
                    try:
                        age_sec = (
                            datetime.now(timezone.utc)
                            - datetime.fromisoformat(str(as_of_raw).replace("Z", "+00:00"))
                        ).total_seconds()
                        is_stale = age_sec > _IBKR_CACHE_TTL_SEC
                    except Exception:
                        is_stale = True

        if not cached:
            return None
        entry = (cached.get("tickers") or {}).get(clean_tk)
        if not entry:
            return None
        return {
            **entry,
            "as_of_utc": cached.get("as_of_utc"),
            "source": cached.get("source"),
            "stale": is_stale,
        }
