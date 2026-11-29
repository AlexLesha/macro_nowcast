"""
backend/app/data_clients/marketdata_client.py
=============================================
Async & Sync Client for MarketData.app Historical & EOD Option Chains.

Verified Section 1.1 API Contract:
1. Accepts HTTP 200 AND HTTP 203 (Non-Authoritative delayed/historical info) when payload["s"] == "ok".
2. Parses columnar JSON arrays and converts Unix epoch expiration timestamps to UTC dates.
3. Preserves API-returned iv/delta/gamma for dte >= 1 (fast-path) and leaves null/0 values for
   local Black-Scholes IV inversion (iv_greeks_solver.py).
4. Throttles concurrency via asyncio.Semaphore(8) and never hardcodes MARKETDATA_API_TOKEN.
"""

import asyncio
import logging
import os
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Tuple, Union

import httpx
import numpy as np
import pandas as pd

try:
    from app.config import settings
except ImportError:
    from backend.app.config import settings

logger = logging.getLogger("macropulse.marketdata_client")

BASE_CHAIN_URL = "https://api.marketdata.app/v1/options/chain/{ticker}/"


def _to_date_str(d: Union[date, datetime, str]) -> str:
    if isinstance(d, datetime):
        return d.date().isoformat()
    if isinstance(d, date):
        return d.isoformat()
    return str(d).strip()[:10]


def _extract_array(payload: Dict[str, Any], key: str, n: int, fill_val: Any = None) -> List[Any]:
    arr = payload.get(key)
    if not isinstance(arr, list):
        return [fill_val] * n
    if len(arr) >= n:
        return arr[:n]
    return arr + [fill_val] * (n - len(arr))


def parse_columnar_chain_payload(
    payload: Dict[str, Any],
    trade_date: Optional[Union[date, str]] = None,
) -> pd.DataFrame:
    """
    Pure parser converting MarketData.app columnar option chain JSON into a normalized DataFrame.
    Handles null arrays, Unix epoch timestamps on `expiration`, and `dte == 0` missing Greeks.
    """
    if not isinstance(payload, dict) or payload.get("s") != "ok":
        return pd.DataFrame()

    strikes_raw = payload.get("strike")
    sides_raw = payload.get("side")
    exps_raw = payload.get("expiration")
    if not isinstance(strikes_raw, list) or not isinstance(sides_raw, list) or not isinstance(exps_raw, list):
        return pd.DataFrame()

    n = min(len(strikes_raw), len(sides_raw), len(exps_raw))
    if n == 0:
        return pd.DataFrame()

    td_date: Optional[date] = None
    if trade_date is not None:
        td_date = (
            datetime.strptime(_to_date_str(trade_date), "%Y-%m-%d").date()
            if isinstance(trade_date, str)
            else (trade_date.date() if isinstance(trade_date, datetime) else trade_date)
        )

    exp_dates: List[Optional[date]] = []
    for ts in exps_raw[:n]:
        try:
            exp_dates.append(datetime.fromtimestamp(int(ts), tz=timezone.utc).date())
        except Exception:
            exp_dates.append(None)

    dte_raw = _extract_array(payload, "dte", n, None)
    dte_vals: List[int] = []
    for i in range(n):
        dv = dte_raw[i]
        if dv is not None:
            try:
                dte_vals.append(max(0, int(dv)))
                continue
            except Exception:
                pass
        if exp_dates[i] is not None and td_date is not None:
            dte_vals.append(max(0, (exp_dates[i] - td_date).days))
        else:
            dte_vals.append(0)

    def _num_col(key: str) -> np.ndarray:
        raw = _extract_array(payload, key, n, None)
        out = np.full(n, np.nan, dtype=float)
        for i, v in enumerate(raw):
            if v is not None:
                try:
                    fv = float(v)
                    if np.isfinite(fv):
                        out[i] = fv
                except Exception:
                    pass
        return out

    symbols = _extract_array(payload, "optionSymbol", n, "")
    sides_norm = [str(s).strip().lower() if s is not None else "" for s in sides_raw[:n]]

    df = pd.DataFrame({
        "optionSymbol": symbols,
        "expiration_date": exp_dates,
        "expiration": [d.isoformat() if d is not None else "" for d in exp_dates],
        "side": sides_norm,
        "strike": _num_col("strike"),
        "dte": np.array(dte_vals, dtype=int),
        "bid": _num_col("bid"),
        "mid": _num_col("mid"),
        "ask": _num_col("ask"),
        "lastPrice": _num_col("last"),
        "openInterest": _num_col("openInterest"),
        "volume": _num_col("volume"),
        "underlyingPrice": _num_col("underlyingPrice"),
        "iv": _num_col("iv"),
        "delta": _num_col("delta"),
        "gamma": _num_col("gamma"),
        "theta": _num_col("theta"),
        "vega": _num_col("vega"),
    })

    df = df[df["side"].isin(["call", "put"]) & df["strike"].notna() & df["expiration_date"].notna()].copy()
    return df.reset_index(drop=True)


class MarketDataClient:
    """Async HTTP client for MarketData.app historical option chains with strict credit safety."""

    def __init__(self, token: Optional[str] = None, max_concurrency: int = 8):
        self._token = (token or getattr(settings, "MARKETDATA_API_TOKEN", "") or os.getenv("MARKETDATA_API_TOKEN") or "").strip()
        self._max_concurrency = max(1, min(50, int(max_concurrency)))
        self._sem: Optional[asyncio.Semaphore] = None
        self._client: Optional[httpx.AsyncClient] = None
        self.last_rate_limit: Dict[str, Optional[int]] = {
            "remaining": None,
            "limit": None,
            "consumed": None,
            "reset": None,
        }

    @classmethod
    def is_configured(cls) -> bool:
        tok = (getattr(settings, "MARKETDATA_API_TOKEN", "") or os.getenv("MARKETDATA_API_TOKEN") or "").strip()
        return bool(tok)

    def has_token(self) -> bool:
        return bool(self._token)

    async def __aenter__(self) -> "MarketDataClient":
        self._sem = asyncio.Semaphore(self._max_concurrency)
        headers = {"Accept": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(25.0, connect=10.0), headers=headers)
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _capture_headers(self, resp: httpx.Response) -> None:
        def _h_int(name: str) -> Optional[int]:
            v = resp.headers.get(name)
            if v is None:
                return None
            try:
                return int(v)
            except Exception:
                return None

        rem = _h_int("X-Api-Ratelimit-Remaining")
        lim = _h_int("X-Api-Ratelimit-Limit")
        con = _h_int("X-Api-Ratelimit-Consumed")
        rst = _h_int("X-Api-Ratelimit-Reset")
        if rem is not None:
            self.last_rate_limit["remaining"] = rem
        if lim is not None:
            self.last_rate_limit["limit"] = lim
        if con is not None:
            self.last_rate_limit["consumed"] = con
        if rst is not None:
            self.last_rate_limit["reset"] = rst

    async def fetch_historical_chain(
        self,
        ticker: str,
        trade_date: Union[date, str],
        dte: str = "0-95",
        strike_limit: int = 60,
    ) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        """
        Fetches a single historical trading day's option chain for `ticker` on `trade_date`.
        Returns (DataFrame, meta_dict). Never raises on empty/no_data days.
        """
        sym = ticker.strip().upper()
        date_str = _to_date_str(trade_date)
        meta: Dict[str, Any] = {
            "ticker": sym,
            "trade_date": date_str,
            "status_code": None,
            "status": "NO_TOKEN",
            "contracts": 0,
            "credits_remaining": self.last_rate_limit.get("remaining"),
        }

        if not self._token:
            return pd.DataFrame(), meta

        own_client = False
        client = self._client
        if client is None:
            own_client = True
            client = httpx.AsyncClient(
                timeout=httpx.Timeout(25.0, connect=10.0),
                headers={"Accept": "application/json", "Authorization": f"Bearer {self._token}"},
            )

        sem = self._sem or asyncio.Semaphore(self._max_concurrency)
        url = BASE_CHAIN_URL.format(ticker=sym)
        params = {
            "date": date_str,
            "dte": dte,
            "strikeLimit": int(strike_limit),
        }

        try:
            async with sem:
                for attempt in range(3):
                    try:
                        resp = await client.get(url, params=params)
                        meta["status_code"] = resp.status_code
                        self._capture_headers(resp)
                        meta["credits_remaining"] = self.last_rate_limit.get("remaining")

                        if resp.status_code in (200, 203):
                            payload = resp.json()
                            s_val = payload.get("s")
                            if s_val == "ok":
                                df = parse_columnar_chain_payload(payload, trade_date=date_str)
                                meta["status"] = "OK"
                                meta["contracts"] = int(len(df))
                                return df, meta
                            if s_val == "no_data":
                                meta["status"] = "NO_DATA"
                                return pd.DataFrame(), meta
                            meta["status"] = f"UNEXPECTED_{s_val}"
                            return pd.DataFrame(), meta

                        if resp.status_code == 404:
                            meta["status"] = "NO_DATA"
                            return pd.DataFrame(), meta

                        if resp.status_code in (401, 402, 403):
                            meta["status"] = f"AUTH_OR_PLAN_ERROR_{resp.status_code}"
                            logger.warning(f"[MarketData] HTTP {resp.status_code} for {sym} {date_str}")
                            return pd.DataFrame(), meta

                        if resp.status_code == 429 or resp.status_code >= 500:
                            await asyncio.sleep(0.8 * (attempt + 1))
                            continue

                        meta["status"] = f"HTTP_{resp.status_code}"
                        return pd.DataFrame(), meta

                    except httpx.RequestError as req_err:
                        if attempt < 2:
                            await asyncio.sleep(0.6 * (attempt + 1))
                            continue
                        meta["status"] = f"NETWORK_ERROR: {req_err}"
                        return pd.DataFrame(), meta

            meta["status"] = "RETRY_EXHAUSTED"
            return pd.DataFrame(), meta
        finally:
            if own_client:
                await client.aclose()


def fetch_historical_chain_sync(
    ticker: str,
    trade_date: Union[date, str],
    dte: str = "0-95",
    strike_limit: int = 60,
    token: Optional[str] = None,
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """Synchronous convenience wrapper around MarketDataClient.fetch_historical_chain."""
    async def _run():
        async with MarketDataClient(token=token) as md:
            return await md.fetch_historical_chain(ticker, trade_date, dte=dte, strike_limit=strike_limit)

    return asyncio.run(_run())
