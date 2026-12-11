"""
backend/app/quant_engine/cta_trend_carry_engine.py
===================================================
Phase 3 Module 3 (Step B1): Multi-Asset IBKR Micro Futures CTA Trend + Carry Engine.

Tracks 12 liquid macro markets tradeable via IBKR CME/NYMEX/COMEX/CBOT Micro Futures:
  - Equities: MES (SPY), MNQ (QQQ), M2K (IWM)
  - Metals:   MGC (GLD), SIL (SLV), MHG (CPER)
  - Energy:   MCL (USO), QG (UNG)
  - Rates/FX: ZN (IEF), ZT (SHY), M6E (FXE), M6J (FXY)

Signals:
  1. Vol-Normalized Trend Score in [-1.0, +1.0]:
     Weighted 21D (25%), 63D (35%), 252D (40%) log returns / 63D zero-mean RV, via tanh().
  2. Roll/Yield Carry (carry_ann_pct, carry_score in [-1.0, +1.0]):
     - Commodities: annualized F1 vs F2 roll yield from Yahoo futures contract chain.
       If F2 quote is unavailable upstream -> carry_ann_pct=None, carry_status="UNAVAILABLE".
     - FX: 3M policy/interbank differential vs US DGS3MO.
     - Rates: Yield curve roll-down (DGS10-DGS3MO / DGS2-DGS3MO).
     - Equities: ETF earnings/dividend yield minus DGS3MO.
  3. 20D ATR, 3x ATR Chandelier Stop, and IBKR Micro Contract sizing risking 1.0% of $100k NAV.
  4. Persisted daily in StockCompressedStore under key `cta_trend_carry_master_v1`.
"""

import logging
import math
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx
import numpy as np
import pandas as pd
import yfinance as yf

try:
    from app.config import fetch_fred_series_live
    from app.db import SessionLocal
    from app.db.stock_compressed_store import StockCompressedStore
    from app.models.db_models import MacroSeries
except ImportError:
    from backend.app.config import fetch_fred_series_live
    from backend.app.db import SessionLocal
    from backend.app.db.stock_compressed_store import StockCompressedStore
    from backend.app.models.db_models import MacroSeries

logger = logging.getLogger("macropulse.cta_trend_carry")

_CTA_CACHE_KEY = "cta_trend_carry_master_v1"
_CTA_CACHE_TTL_SEC = 4 * 3600
_MEM_LOCK = threading.Lock()
_MEM_CACHE: Dict[str, Any] = {"payload": None, "ts": 0.0}

_MONTH_CODES = "FGHJKMNQUVXZ"

CTA_12_UNIVERSE: List[Dict[str, Any]] = [
    {"micro": "MES", "name": "Micro E-mini S&P 500", "asset_class": "Equities", "etf_proxy": "SPY", "fut_ticker": "ES=F", "root": "ES", "exch_suffix": ".CME", "multiplier": 5.0, "carry_type": "equity"},
    {"micro": "MNQ", "name": "Micro E-mini Nasdaq-100", "asset_class": "Equities", "etf_proxy": "QQQ", "fut_ticker": "NQ=F", "root": "NQ", "exch_suffix": ".CME", "multiplier": 2.0, "carry_type": "equity"},
    {"micro": "M2K", "name": "Micro E-mini Russell 2000", "asset_class": "Equities", "etf_proxy": "IWM", "fut_ticker": "RTY=F", "root": "RTY", "exch_suffix": ".CME", "multiplier": 5.0, "carry_type": "equity"},
    {"micro": "MGC", "name": "Micro Gold", "asset_class": "Metals", "etf_proxy": "GLD", "fut_ticker": "GC=F", "root": "GC", "exch_suffix": ".CMX", "multiplier": 10.0, "carry_type": "commodity"},
    {"micro": "SIL", "name": "Micro Silver", "asset_class": "Metals", "etf_proxy": "SLV", "fut_ticker": "SI=F", "root": "SI", "exch_suffix": ".CMX", "multiplier": 1000.0, "carry_type": "commodity"},
    {"micro": "MHG", "name": "Micro Copper", "asset_class": "Metals", "etf_proxy": "CPER", "fut_ticker": "HG=F", "root": "HG", "exch_suffix": ".CMX", "multiplier": 2500.0, "carry_type": "commodity"},
    {"micro": "MCL", "name": "Micro WTI Crude Oil", "asset_class": "Energy", "etf_proxy": "USO", "fut_ticker": "CL=F", "root": "CL", "exch_suffix": ".NYM", "multiplier": 100.0, "carry_type": "commodity"},
    {"micro": "QG", "name": "E-mini Natural Gas", "asset_class": "Energy", "etf_proxy": "UNG", "fut_ticker": "NG=F", "root": "NG", "exch_suffix": ".NYM", "multiplier": 2500.0, "carry_type": "commodity"},
    {"micro": "ZN", "name": "10Y US Treasury Note", "asset_class": "Rates", "etf_proxy": "IEF", "fut_ticker": "ZN=F", "root": "ZN", "exch_suffix": ".CBT", "multiplier": 1000.0, "carry_type": "rates_10y"},
    {"micro": "ZT", "name": "2Y US Treasury Note", "asset_class": "Rates", "etf_proxy": "SHY", "fut_ticker": "ZT=F", "root": "ZT", "exch_suffix": ".CBT", "multiplier": 2000.0, "carry_type": "rates_2y"},
    {"micro": "M6E", "name": "Micro Euro FX", "asset_class": "FX", "etf_proxy": "FXE", "fut_ticker": "6E=F", "root": "6E", "exch_suffix": ".CME", "multiplier": 12500.0, "carry_type": "fx_eur"},
    {"micro": "M6J", "name": "Micro Japanese Yen FX", "asset_class": "FX", "etf_proxy": "FXY", "fut_ticker": "6J=F", "root": "6J", "exch_suffix": ".CME", "multiplier": 1250000.0, "carry_type": "fx_jpy"},
]


def _safe_float(val: Any, default: Optional[float] = None, digits: int = 3) -> Optional[float]:
    if val is None:
        return default
    try:
        fv = float(val)
        if math.isnan(fv) or math.isinf(fv):
            return default
        return round(fv, digits)
    except Exception:
        return default


def _get_latest_fred_values(series_ids: List[str]) -> Dict[str, Optional[float]]:
    out: Dict[str, Optional[float]] = {sid: None for sid in series_ids}
    try:
        with SessionLocal() as db:
            for sid in series_ids:
                row = (
                    db.query(MacroSeries)
                    .filter(MacroSeries.series_id == sid, MacroSeries.value.isnot(None))
                    .order_by(MacroSeries.date.desc())
                    .first()
                )
                if row and row.value is not None:
                    out[sid] = float(row.value)
    except Exception:
        pass

    for sid in series_ids:
        if out.get(sid) is None:
            try:
                ser = fetch_fred_series_live(sid, limit=15)
                if ser is not None and not ser.dropna().empty:
                    out[sid] = float(ser.dropna().iloc[-1])
            except Exception:
                pass
    return out


def _fetch_ibkr_gateway_f1_f2_carry(root: str) -> Optional[Tuple[Optional[float], str, Optional[str]]]:
    """
    Optional IBKR Client Portal / TWS Gateway hook (IBKR_GATEWAY_URL).
    Attempts F1/F2 futures contract lookup + market data snapshot with a strict 3s timeout;
    returns None so callers fall back cleanly to Yahoo Finance when unset or unreachable.
    """
    gw = (os.getenv("IBKR_GATEWAY_URL") or "").strip().rstrip("/")
    if not gw:
        return None
    try:
        today_str = datetime.now(timezone.utc).strftime("%Y%m%d")
        with httpx.Client(timeout=3.0, verify=False) as client:
            tr_res = client.get(f"{gw}/v1/api/trsrv/futures", params={"symbols": root})
            if tr_res.status_code != 200:
                return None
            tr_json = tr_res.json() or {}
            raw_list = tr_json.get(root) or []
            active: List[Tuple[str, int, date, str]] = []
            for c in raw_list:
                exp_s = str(c.get("expirationDate") or "")[:8]
                conid = c.get("conid")
                if len(exp_s) == 8 and exp_s >= today_str and conid is not None:
                    try:
                        exp_dt = date(int(exp_s[:4]), int(exp_s[4:6]), int(exp_s[6:8]))
                        sym = str(c.get("symbol") or f"{root}_{exp_s}")
                        active.append((exp_s, int(conid), exp_dt, sym))
                    except Exception:
                        continue
            active.sort(key=lambda item: item[0])
            if len(active) < 2:
                return None
            f1_exp_s, f1_conid, f1_dt, f1_sym = active[0]
            f2_exp_s, f2_conid, f2_dt, f2_sym = active[1]

            snap_res = client.get(
                f"{gw}/v1/api/iserver/marketdata/snapshot",
                params={"conids": f"{f1_conid},{f2_conid}", "fields": "31,84,86"},
            )
            if snap_res.status_code != 200:
                return None
            snap_rows = snap_res.json() or []
            px_by_conid: Dict[int, float] = {}
            for row in snap_rows:
                cid = row.get("conid")
                if cid is None:
                    continue
                px_val: Optional[float] = None
                raw_last = str(row.get("31") or "").lstrip("CH")
                try:
                    if raw_last:
                        px_val = float(raw_last)
                except Exception:
                    px_val = None
                if px_val is None or px_val <= 0:
                    try:
                        bid = float(str(row.get("84") or "").lstrip("CH"))
                        ask = float(str(row.get("86") or "").lstrip("CH"))
                        if bid > 0 and ask > 0:
                            px_val = (bid + ask) / 2.0
                    except Exception:
                        px_val = None
                if px_val is not None and px_val > 0:
                    px_by_conid[int(cid)] = px_val

            f1_px = px_by_conid.get(f1_conid)
            f2_px = px_by_conid.get(f2_conid)
            if not f1_px or not f2_px:
                return None
            dte_spread = max(15, (f2_dt - f1_dt).days)
            roll_ann = ((f1_px - f2_px) / max(1e-6, f2_px)) * (365.0 / dte_spread) * 100.0
            if math.isnan(roll_ann) or math.isinf(roll_ann) or abs(roll_ann) > 250.0:
                return None
            return (
                round(roll_ann, 2),
                "LIVE",
                f"IBKR {f1_sym}({f1_exp_s})={f1_px:.2f} vs {f2_sym}({f2_exp_s})={f2_px:.2f} ({dte_spread}d)",
            )
    except Exception:
        return None


def _fetch_commodity_f1_f2_carry(root: str, exch_suffix: str) -> Tuple[Optional[float], str, Optional[str]]:
    """
    Pulls front-month (F1) and second-month (F2) closes.
    Tries optional IBKR Client Portal / TWS Gateway first when `IBKR_GATEWAY_URL` is configured,
    falling back seamlessly to Yahoo Finance futures chain, or returning UNAVAILABLE if neither resolves F2.
    """
    ibkr_res = _fetch_ibkr_gateway_f1_f2_carry(root)
    if ibkr_res is not None and ibkr_res[1] == "LIVE":
        return ibkr_res

    today = datetime.now(timezone.utc).date()
    candidates: List[Tuple[str, date]] = []
    # Check next 5 calendar months to locate two valid active futures contracts
    for offset in range(1, 7):
        tot_m = (today.month - 1) + offset
        yr = today.year + tot_m // 12
        mo = (tot_m % 12) + 1
        code = _MONTH_CODES[mo - 1]
        yr2 = str(yr)[-2:]
        sym = f"{root}{code}{yr2}{exch_suffix}"
        candidates.append((sym, date(yr, mo, 15)))

    valid_contracts: List[Tuple[str, float, date]] = []
    for sym, approx_exp in candidates:
        if len(valid_contracts) >= 2:
            break
        try:
            hist = yf.Ticker(sym).history(period="5d")
            if hist is not None and not hist.empty and "Close" in hist.columns:
                cl = hist["Close"].dropna()
                if not cl.empty and float(cl.iloc[-1]) > 0:
                    valid_contracts.append((sym, float(cl.iloc[-1]), approx_exp))
        except Exception:
            continue

    if len(valid_contracts) < 2:
        return None, "UNAVAILABLE", None

    f1_sym, f1_px, f1_dt = valid_contracts[0]
    f2_sym, f2_px, f2_dt = valid_contracts[1]
    dte_spread = max(15, (f2_dt - f1_dt).days)
    roll_ann = ((f1_px - f2_px) / max(1e-6, f2_px)) * (365.0 / dte_spread) * 100.0
    if math.isnan(roll_ann) or math.isinf(roll_ann) or abs(roll_ann) > 250.0:
        return None, "UNAVAILABLE", None
    return round(roll_ann, 2), "LIVE", f"{f1_sym}={f1_px:.2f} vs {f2_sym}={f2_px:.2f} ({dte_spread}d)"


def _compute_trend_and_atr(df: pd.DataFrame) -> Optional[Dict[str, Any]]:
    if df is None or df.empty or "Close" not in df.columns:
        return None
    cl = df["Close"].dropna().astype(float)
    if len(cl) < 65:
        return None

    hi = df["High"].dropna().astype(float) if "High" in df.columns else cl
    lo = df["Low"].dropna().astype(float) if "Low" in df.columns else cl
    aligned = pd.concat([hi.rename("h"), lo.rename("l"), cl.rename("c")], axis=1).dropna()
    prev_c = aligned["c"].shift(1)
    tr = pd.concat(
        [
            (aligned["h"] - aligned["l"]).abs(),
            (aligned["h"] - prev_c).abs(),
            (aligned["l"] - prev_c).abs(),
        ],
        axis=1,
    ).max(axis=1)
    atr_20 = float(tr.tail(20).mean())
    spot = float(cl.iloc[-1])
    if atr_20 <= 0 or spot <= 0:
        atr_20 = max(spot * 0.012, 1e-4)

    log_ret = np.log(cl / cl.shift(1)).dropna()
    rv_63_daily = max(1e-4, math.sqrt(float((log_ret.tail(63) ** 2).mean())))

    def _norm_ret(days: int) -> float:
        d_eff = min(days, len(cl) - 1)
        if d_eff < 5:
            return 0.0
        lr = math.log(float(cl.iloc[-1]) / float(cl.iloc[-1 - d_eff]))
        return lr / (rv_63_daily * math.sqrt(d_eff))

    r21 = _norm_ret(21)
    r63 = _norm_ret(63)
    r252 = _norm_ret(252)
    composite_z = 0.25 * r21 + 0.35 * r63 + 0.40 * r252
    trend_score = round(math.tanh(composite_z / 1.5), 3)

    ret_21d_pct = round(((float(cl.iloc[-1]) / float(cl.iloc[-22])) - 1.0) * 100.0, 2) if len(cl) >= 22 else None
    ret_63d_pct = round(((float(cl.iloc[-1]) / float(cl.iloc[-64])) - 1.0) * 100.0, 2) if len(cl) >= 64 else None
    rv_63d_ann = round(rv_63_daily * math.sqrt(252.0) * 100.0, 2)

    return {
        "spot": spot,
        "atr_20d": round(atr_20, 4),
        "atr_pct": round((atr_20 / spot) * 100.0, 2),
        "trend_score": trend_score,
        "ret_21d_pct": ret_21d_pct,
        "ret_63d_pct": ret_63d_pct,
        "rv_63d_pct": rv_63d_ann,
    }


class CTATrendCarryEngine:
    """Computes Multi-Asset Trend + Carry across 12 IBKR Micro Futures & ETF proxies."""

    @classmethod
    def get_cached_payload(cls) -> Optional[Dict[str, Any]]:
        now = time.time()
        with _MEM_LOCK:
            if _MEM_CACHE["payload"] and (now - _MEM_CACHE["ts"]) < _CTA_CACHE_TTL_SEC:
                return _MEM_CACHE["payload"]
        try:
            db_cached = StockCompressedStore.get_macro_liquidity_payload(
                _CTA_CACHE_KEY, max_age_seconds=_CTA_CACHE_TTL_SEC
            )
            if db_cached and isinstance(db_cached.get("markets"), list) and db_cached["markets"]:
                with _MEM_LOCK:
                    _MEM_CACHE["payload"] = db_cached
                    _MEM_CACHE["ts"] = now
                return db_cached
        except Exception:
            pass
        return None

    @classmethod
    def build_dashboard(cls, force_refresh: bool = False) -> Dict[str, Any]:
        if not force_refresh:
            cached = cls.get_cached_payload()
            if cached:
                return cached

        t0 = time.perf_counter()
        fred_vals = _get_latest_fred_values(
            ["DGS3MO", "DGS2", "DGS10", "IR3TIB01EZM156N", "IR3TIB01JPM156N"]
        )
        dgs3mo = fred_vals.get("DGS3MO")
        dgs2 = fred_vals.get("DGS2")
        dgs10 = fred_vals.get("DGS10")
        eur_3m = fred_vals.get("IR3TIB01EZM156N")
        jpy_3m = fred_vals.get("IR3TIB01JPM156N")

        # Download continuous futures + ETF proxies in one batch
        tickers_needed = list({m["fut_ticker"] for m in CTA_12_UNIVERSE} | {m["etf_proxy"] for m in CTA_12_UNIVERSE})
        ohlcv_map: Dict[str, pd.DataFrame] = {}
        try:
            raw = yf.download(tickers_needed, period="18mo", interval="1d", group_by="ticker", progress=False, auto_adjust=True)
            if isinstance(raw, pd.DataFrame) and not raw.empty:
                for tk in tickers_needed:
                    if isinstance(raw.columns, pd.MultiIndex) and tk in raw.columns.levels[0]:
                        sub = raw[tk].dropna(how="all")
                        if not sub.empty:
                            ohlcv_map[tk] = sub
        except Exception as e:
            logger.warning(f"[CTATrendCarry] Batch OHLCV download notice: {e}")

        def _process_market(spec: Dict[str, Any]) -> Dict[str, Any]:
            fut_tk = spec["fut_ticker"]
            etf_tk = spec["etf_proxy"]
            fut_df = ohlcv_map.get(fut_tk)
            etf_df = ohlcv_map.get(etf_tk)

            metrics = _compute_trend_and_atr(fut_df)
            px_source = fut_tk
            if metrics is None:
                metrics = _compute_trend_and_atr(etf_df)
                px_source = etf_tk

            if metrics is None:
                return {
                    "micro_symbol": spec["micro"],
                    "futures_ticker": fut_tk,
                    "etf_proxy": etf_tk,
                    "name": spec["name"],
                    "asset_class": spec["asset_class"],
                    "status": "DATA_UNAVAILABLE",
                    "trend_score": None,
                    "carry_ann_pct": None,
                    "carry_score": None,
                    "carry_status": "UNAVAILABLE",
                    "cta_signal": "DATA_UNAVAILABLE",
                    "conviction_score": 0,
                }

            spot = float(metrics["spot"])
            atr_20 = float(metrics["atr_20d"])
            trend_score = float(metrics["trend_score"])

            # Carry calculation by asset class
            carry_ann_pct: Optional[float] = None
            carry_score: Optional[float] = None
            carry_status = "UNAVAILABLE"
            carry_note: Optional[str] = None
            ctype = spec["carry_type"]

            if ctype == "commodity":
                carry_ann_pct, carry_status, carry_note = _fetch_commodity_f1_f2_carry(spec["root"], spec["exch_suffix"])
                if carry_ann_pct is not None:
                    carry_score = round(math.tanh(carry_ann_pct / 12.0), 3)
            elif ctype == "fx_eur" and eur_3m is not None and dgs3mo is not None:
                carry_ann_pct = round(eur_3m - dgs3mo, 2)
                carry_score = round(math.tanh(carry_ann_pct / 4.0), 3)
                carry_status = "LIVE"
                carry_note = f"EUR 3M ({eur_3m:.2f}%) - US 3M ({dgs3mo:.2f}%)"
            elif ctype == "fx_jpy" and jpy_3m is not None and dgs3mo is not None:
                carry_ann_pct = round(jpy_3m - dgs3mo, 2)
                carry_score = round(math.tanh(carry_ann_pct / 4.0), 3)
                carry_status = "LIVE"
                carry_note = f"JPY 3M ({jpy_3m:.2f}%) - US 3M ({dgs3mo:.2f}%)"
            elif ctype == "rates_10y" and dgs10 is not None and dgs3mo is not None:
                carry_ann_pct = round(dgs10 - dgs3mo, 2)
                carry_score = round(math.tanh(carry_ann_pct / 2.5), 3)
                carry_status = "LIVE"
                carry_note = f"DGS10 ({dgs10:.2f}%) - DGS3MO ({dgs3mo:.2f}%)"
            elif ctype == "rates_2y" and dgs2 is not None and dgs3mo is not None:
                carry_ann_pct = round(dgs2 - dgs3mo, 2)
                carry_score = round(math.tanh(carry_ann_pct / 2.0), 3)
                carry_status = "LIVE"
                carry_note = f"DGS2 ({dgs2:.2f}%) - DGS3MO ({dgs3mo:.2f}%)"
            elif ctype == "equity" and dgs3mo is not None:
                try:
                    info = yf.Ticker(etf_tk).info
                    div_y = (info.get("dividendYield") or info.get("trailingAnnualDividendYield")) if isinstance(info, dict) else None
                    eq_y = (float(div_y) * 100.0 if float(div_y) < 0.25 else float(div_y)) if div_y else None
                    if eq_y is not None:
                        carry_ann_pct = round(eq_y - dgs3mo, 2)
                        carry_score = round(math.tanh(carry_ann_pct / 4.0), 3)
                        carry_status = "LIVE"
                        carry_note = f"Div Yield ({eq_y:.2f}%) - DGS3MO ({dgs3mo:.2f}%)"
                except Exception:
                    pass

            # Combined CTA Conviction
            if carry_score is not None:
                if trend_score >= 0.35 and carry_score >= 0.15:
                    cta_signal = "HIGH_CONVICTION_LONG"
                elif trend_score <= -0.35 and carry_score <= -0.15:
                    cta_signal = "HIGH_CONVICTION_SHORT"
                elif trend_score >= 0.25:
                    cta_signal = "TREND_LONG"
                elif trend_score <= -0.25:
                    cta_signal = "TREND_SHORT"
                else:
                    cta_signal = "NEUTRAL"
                conv_score = int(round(max(10.0, min(98.0, 50.0 + abs(0.65 * trend_score + 0.35 * carry_score) * 48.0))))
            else:
                if trend_score >= 0.35:
                    cta_signal = "TREND_ONLY_LONG"
                elif trend_score <= -0.35:
                    cta_signal = "TREND_ONLY_SHORT"
                else:
                    cta_signal = "NEUTRAL"
                conv_score = int(round(max(10.0, min(92.0, 45.0 + abs(trend_score) * 45.0))))

            is_short = "SHORT" in cta_signal
            chandelier = round(spot + 3.0 * atr_20, 4) if is_short else round(max(1e-4, spot - 3.0 * atr_20), 4)

            # Dollar risk per contract/unit for $100k NAV risking 1.0% ($1,000) at 3x ATR stop
            # Only apply the futures contract multiplier when pricing uses futures (not ETF proxy share price)
            eff_mult = float(spec["multiplier"]) if px_source == fut_tk else 1.0
            risk_per_contract = 3.0 * atr_20 * eff_mult
            raw_contracts = min(25.0, 1000.0 / max(1.0, risk_per_contract))
            micro_contracts = int(round(raw_contracts)) if px_source == fut_tk else round(max(1.0, raw_contracts), 1)

            return {
                "micro_symbol": spec["micro"],
                "futures_ticker": fut_tk,
                "etf_proxy": etf_tk,
                "price_source": px_source,
                "name": spec["name"],
                "asset_class": spec["asset_class"],
                "status": "ok",
                "spot_price": round(spot, 4 if spot < 5 else 2),
                "trend_score": trend_score,
                "carry_ann_pct": carry_ann_pct,
                "carry_score": carry_score,
                "carry_status": carry_status,
                "carry_note": carry_note,
                "cta_signal": cta_signal,
                "is_short": is_short,
                "conviction_score": conv_score,
                "ret_21d_pct": metrics["ret_21d_pct"],
                "ret_63d_pct": metrics["ret_63d_pct"],
                "rv_63d_pct": metrics["rv_63d_pct"],
                "atr_20d": round(atr_20, 4 if atr_20 < 1 else 2),
                "chandelier_stop_3atr": round(chandelier, 4 if chandelier < 5 else 2),
                "ibkr_micro_contracts_per_100k": micro_contracts,
                "risk_budget_usd_1pct": 1000.0,
            }

        results: List[Dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = [pool.submit(_process_market, spec) for spec in CTA_12_UNIVERSE]
            for fut in as_completed(futs):
                try:
                    results.append(fut.result())
                except Exception:
                    continue

        order_idx = {m["micro"]: i for i, m in enumerate(CTA_12_UNIVERSE)}
        results.sort(key=lambda r: order_idx.get(r["micro_symbol"], 99))

        hc_longs = [r["micro_symbol"] for r in results if r["cta_signal"] == "HIGH_CONVICTION_LONG"]
        hc_shorts = [r["micro_symbol"] for r in results if r["cta_signal"] == "HIGH_CONVICTION_SHORT"]
        unavail_carry = [r["micro_symbol"] for r in results if r.get("carry_status") == "UNAVAILABLE"]

        payload = {
            "status": "ok",
            "as_of_utc": datetime.now(timezone.utc).isoformat(),
            "elapsed_seconds": round(time.perf_counter() - t0, 2),
            "markets_count": len(results),
            "high_conviction_longs": hc_longs,
            "high_conviction_shorts": hc_shorts,
            "unavailable_carry_markets": unavail_carry,
            "markets": results,
            "advisor_summary": (
                f"CTA Trend+Carry across 12 IBKR Micro Futures flagged {len(hc_longs)} High-Conviction Longs ({', '.join(hc_longs) or 'None'}) "
                f"and {len(hc_shorts)} High-Conviction Shorts ({', '.join(hc_shorts) or 'None'})."
            ),
        }

        with _MEM_LOCK:
            _MEM_CACHE["payload"] = payload
            _MEM_CACHE["ts"] = time.time()
        try:
            StockCompressedStore.save_macro_liquidity_payload(_CTA_CACHE_KEY, payload)
        except Exception as e:
            logger.debug(f"[CTATrendCarry] DB cache save notice: {e}")

        return payload
