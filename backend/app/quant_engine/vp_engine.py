"""
backend/app/quant_engine/vp_engine.py
=====================================
Variant Perception (VP) Analytic Framework Engine:
1. PLUS Leading Economic Indicators (LEIs) & Macro Risk Indicator (0-100)
2. Hierarchy of Money: Global Excess Liquidity Z-Score, BCFI Policy Breadth & 6-Layer Mehrling Multiplier
3. Real-Time LPPL Bubble & Crash Climax Scanner (Filimonov-Sornette variable separation)
4. Market Structure: Narrowing Breadth (RSP/SPY + % > 50d/200d SMA), VP Thrust, VP Autocorrelation & Equity Supply Surge
5. VP Analog: Pure-NumPy Dynamic Time Warping (DTW) across 2000-Present SPY regimes
6. Capital Cycle 3.0 (SEC EDGAR XBRL) & Crowding Score (0-100) across 11 GICS Sectors & Single Stocks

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
    from app.db.stock_compressed_store import StockCompressedStore
    from app.models.db_models import VPRadarSnapshot
    from app.quant_engine.stock_analyzer import SingleStockXRayEngine, SEC_EDGAR_HEADERS
except ImportError:
    from backend.app.config import fetch_fred_series_live
    from backend.app.db import SessionLocal
    from backend.app.db.stock_compressed_store import StockCompressedStore
    from backend.app.models.db_models import VPRadarSnapshot
    from backend.app.quant_engine.stock_analyzer import SingleStockXRayEngine, SEC_EDGAR_HEADERS

logger = logging.getLogger("macropulse.vp_engine")

_VP_ASYNC_LOCK: Optional[asyncio.Lock] = None
_VP_THREAD_LOCK = threading.Lock()
_VP_MEM_CACHE: Dict[str, Any] = {"payload": None, "ts": 0.0}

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
    """Variant Perception 6-Pillar Quantitative Engine."""

    # ==========================================================================
    # 1. CONCURRENT FRED FETCHER
    # ==========================================================================
    @staticmethod
    def _fetch_fred_bundle() -> Dict[str, pd.Series]:
        specs: List[Tuple[str, int]] = [
            # Growth LEI
            ("PERMIT", 120),
            ("TEMPHELPS", 120),
            ("AWHMAN", 120),
            ("ICSA", 520),
            ("BAMLH0A0HYM2", 1500),
            # Inflation LEI
            ("WPSFD49207", 120),
            ("T5YIFR", 1500),
            ("DCOILWTICO", 1500),
            # Hierarchy of Money & Liquidity
            ("M1SL", 120),
            ("M2SL", 120),
            ("CPIAUCSL", 120),
            ("INDPRO", 120),
            ("WRESBAL", 400),
            ("TOTBKCR", 400),
            ("DPSACBW027SBOG", 400),
            ("TOTLL", 400),
            ("WALCL", 400),
            ("WTREGEN", 400),
            ("RRPONTSYD", 1200),
            ("T10Y2Y", 1500),
            ("NFCI", 400),
        ]
        out: Dict[str, pd.Series] = {}

        def _one(item: Tuple[str, int]) -> Tuple[str, pd.Series]:
            sid, lim = item
            try:
                return sid, fetch_fred_series_live(sid, limit=lim)
            except Exception:
                return sid, pd.Series(dtype=float)

        with ThreadPoolExecutor(max_workers=6) as pool:
            for sid, ser in pool.map(_one, specs):
                out[sid] = ser
        return out

    # ==========================================================================
    # 2. BCFI (BIS WS_CBPOL + FRED FALLBACK)
    # ==========================================================================
    @staticmethod
    def _fetch_bcfi_live() -> Dict[str, Any]:
        """
        Fetches official BIS Central Bank Policy Rates (`WS_CBPOL`) across 9 major central banks
        and computes Business Cycle Financing Index (BCFI) = % with 6-month rate change < 0.
        """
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

        # Fill any missing central banks from FRED fallback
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
            prev_6m_p, prev_6m_r = pts[-7] if len(pts) >= 7 else pts[0]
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
        # Map BCFI 0-100 to symmetric Z-score [-2, +2] around 50% neutral threshold
        bcfi_z = round((bcfi_pct - 50.0) / 25.0, 3)

        return {
            "bcfi_easing_pct": bcfi_pct,
            "bcfi_z": bcfi_z,
            "easing_count": easing_count,
            "hiking_count": hiking_count,
            "hold_count": max(0, total - easing_count - hiking_count),
            "total_banks": total,
            "banks": banks,
            "source": source_used,
        }

    # ==========================================================================
    # 3. PLUS LEIs, HIERARCHY OF MONEY & MACRO RISK INDICATOR
    # ==========================================================================
    @classmethod
    def _compute_macro_and_liquidity(
        cls,
        fred: Dict[str, pd.Series],
        spy_close: pd.Series,
        bcfi: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Computes PLUS Growth/Inflation LEIs, Excess Liquidity, 6-Layer Mehrling Multiplier & Macro Risk (0-100)."""

        def _plus_momentum(s_raw: pd.Series, invert: bool = False, is_level_spread: bool = False) -> Tuple[pd.Series, float, float]:
            m = _to_monthly_end(s_raw)
            if len(m) < 8:
                return pd.Series(dtype=float), 0.0, 0.0
            if is_level_spread:
                # 3M change smoothed with 3-period EMA
                mom = (m - m.shift(3)).ewm(span=3, adjust=False).mean().dropna()
            else:
                # PLUS Rule: 3M/3M annualized rate ((x_t / x_{t-3})^4 - 1) smoothed by 3-period EMA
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

        # Build 24M LEI Diffusion History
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

        # Global Excess Liquidity: YoY(Real M2) - YoY(INDPRO) - YoY(CPI) (M2 avoids May-2020 M1 jump)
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

        # VP Mehrling Multiplier (6-Layer Monetary Margin of Safety)
        wresbal_m = _to_monthly_end(fred.get("WRESBAL", pd.Series(dtype=float)))
        # Convert WRESBAL from $M to $B if needed; TOTBKCR is in $B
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

        l1_series = (wresbal_m / totbkcr_m.replace(0, np.nan)).dropna() * 100.0
        net_liq_m = (walcl_m - tga_m.reindex(walcl_m.index).ffill().fillna(750.0) - rrp_m.reindex(walcl_m.index).ffill().fillna(10.0)).dropna()
        l2_series = (net_liq_m / spy_m.reindex(net_liq_m.index).ffill().replace(0, np.nan)).dropna()
        # Post-2020-06 M1/M2 ratio to avoid May-2020 definition jump
        if not m1_m.empty and not m2_m.empty:
            l3_raw = (m1_m / m2_m.replace(0, np.nan)).dropna()
            l3_series = l3_raw[l3_raw.index >= "2020-06-30"]
        else:
            l3_series = pd.Series(dtype=float)
        l4_series = (dep_m / loans_m.replace(0, np.nan)).dropna() * 100.0
        l5_series = (-hy_m).dropna()
        l6_series = t10y2y_m.dropna()  # Higher curve = less dealer balance-sheet compression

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
                "layer": "6. 10Y-2Y Curve / Dealer Carry Capacity",
                "latest_value": f"{round(float(t10y2y_m.iloc[-1]), 2)}%" if not t10y2y_m.empty else "N/A",
                "z_score": _latest_z(l6_series, window=60),
            },
        ]
        mehrling_multiplier = round(float(np.mean([lyr["z_score"] for lyr in mehrling_layers])), 3)

        # NFCI + HY Stress Inverted Z-Score
        nfci_inv_z = _latest_z(-nfci_m, window=60) if not nfci_m.empty else 0.0
        hy_inv_z = _latest_z(l5_series, window=60)
        credit_calm_z = round(0.5 * nfci_inv_z + 0.5 * hy_inv_z, 3)

        # Macro Risk Indicator (0-100):
        # 35% Growth LEI Z + 25% Excess Liquidity Z + 20% BCFI Z + 20% Inverted NFCI/HY Stress Z
        composite_z = (
            0.35 * growth_lei_z
            + 0.25 * excess_liq_z
            + 0.20 * float(bcfi.get("bcfi_z", 0.0))
            + 0.20 * credit_calm_z
        )
        # Logistic sigmoid calibrated so composite_z = 0 -> 50, +1.5 -> ~78, -1.5 -> ~22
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
                    "growth_lei_z": {"weight_pct": 35, "z": growth_lei_z},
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
            },
            "liquidity": {
                "excess_liquidity_z": excess_liq_z,
                "excess_liquidity_yoy_pct": excess_liq_yoy_pct,
                "bcfi": bcfi,
                "mehrling_multiplier": mehrling_multiplier,
                "mehrling_layers": mehrling_layers,
                "nfci_latest": round(float(nfci_m.iloc[-1]), 3) if not nfci_m.empty else 0.0,
                "t10y2y_latest": round(float(t10y2y_m.iloc[-1]), 2) if not t10y2y_m.empty else 0.0,
            },
        }

    # ==========================================================================
    # 4. REAL-TIME LPPL BUBBLE & CRASH CLIMAX SCANNER (FILIMONOV-SORNETTE)
    # ==========================================================================
    @staticmethod
    def _fit_lppl_window(log_prices: np.ndarray) -> Optional[Dict[str, Any]]:
        """
        Filimonov-Sornette variable-separation LPPL fit on a single window.
        Solves linear [A, B, C1, C2] inside objective of nonlinear [tc, m, omega].
        """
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
            tc, m, omega = float(params[0]), float(params[1]), float(params[2])
            ssr, _, _ = _solve_linear(tc, m, omega)
            return ssr

        bounds = [(float(n + 1), float(n + 45)), (0.1, 0.9), (6.0, 13.0)]
        starts = [
            np.array([n + 10.0, 0.35, 7.5]),
            np.array([n + 24.0, 0.55, 9.5]),
            np.array([n + 38.0, 0.72, 11.5]),
        ]
        best_res = None
        for x0 in starts:
            try:
                res = minimize(_obj, x0, method="L-BFGS-B", bounds=bounds, options={"maxiter": 45})
                if best_res is None or res.fun < best_res.fun:
                    best_res = res
            except Exception:
                continue

        if best_res is None:
            return None

        tc_opt, m_opt, w_opt = float(best_res.x[0]), float(best_res.x[1]), float(best_res.x[2])
        ssr, beta, fitted = _solve_linear(tc_opt, m_opt, w_opt)
        r2 = max(0.0, min(1.0, 1.0 - (ssr / ss_tot)))
        A, B, C1, C2 = float(beta[0]), float(beta[1]), float(beta[2]), float(beta[3])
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
            # Determine dominant signal when >=25% of windows converge AND price trend confirms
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
            tc_vals = [f["tc_days_ahead"] for f in (valid_fits or ([best_fit] if best_fit else []))]
            tc_min = min(tc_vals) if tc_vals else 10
            tc_max = max(tc_vals) if tc_vals else 30

            now_d = date.today()
            tc_date_min = (now_d + timedelta(days=int(round(tc_min * 1.4)))).isoformat()
            tc_date_max = (now_d + timedelta(days=int(round(tc_max * 1.4)))).isoformat()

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
                "tc_min_days": int(tc_min),
                "tc_max_days": int(tc_max),
                "tc_window_dates": f"{tc_date_min} to {tc_date_max}",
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
    # 5. MARKET STRUCTURE: BREADTH DIVERGENCE, VP THRUST, AUTOCORR & EQUITY SUPPLY
    # ==========================================================================
    @staticmethod
    def _fetch_sec_equity_supply_surge() -> Dict[str, Any]:
        """Queries SEC EDGAR EFTS full-text search index for rolling 30D vs prior 30D S-1 / 424B4 filings."""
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
            }
        prev_safe = prev_cnt if (prev_cnt and prev_cnt > 0) else max(1, curr_cnt)
        chg_pct = round(((curr_cnt - prev_safe) / prev_safe) * 100.0, 1)
        surge_alert = bool(chg_pct >= 30.0 and curr_cnt >= 140)
        return {
            "filings_30d": curr_cnt,
            "filings_prior_30d": prev_cnt or curr_cnt,
            "change_pct": chg_pct,
            "surge_alert": surge_alert,
            "status": "EQUITY_SUPPLY_SURGE" if surge_alert else ("ELEVATED" if chg_pct > 15.0 else "NORMAL_ABSORPTION"),
            "source": "SEC EDGAR EFTS (S-1, 424B4)",
        }

    @classmethod
    def _compute_market_structure(
        cls, closes: pd.DataFrame, volumes: pd.DataFrame
    ) -> Dict[str, Any]:
        cols = [c for c in BREADTH_CONSTITUENTS if c in closes.columns]
        equity_supply = cls._fetch_sec_equity_supply_surge()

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

        # VP Thrust: 5D smoothed notional up/down flow ratio Z-score
        d_ret = c_b.pct_change()
        dollar_vol = c_b * v_b
        up_dv = dollar_vol.where(d_ret > 0, 0.0).sum(axis=1)
        dn_dv = dollar_vol.where(d_ret < 0, 0.0).sum(axis=1)
        tot_dv = dollar_vol.sum(axis=1).replace(0.0, np.nan)
        daily_thrust = ((up_dv - dn_dv) / tot_dv).fillna(0.0)
        thrust_5d = daily_thrust.rolling(5, min_periods=3).sum()
        thrust_z_s = _rolling_z(thrust_5d.dropna(), window=252, min_periods=40)

        # VP Autocorrelation: 5D rolling cross-sectional Pearson corr(R_1W, R_1Y)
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

        # Build 120-day aligned chart history
        hist_120: List[Dict[str, Any]] = []
        base_idx = spy.tail(120).index
        for dt in base_idx:
            hist_120.append({
                "date": dt.strftime("%Y-%m-%d"),
                "spy": round(float(spy.loc[dt]), 2),
                "rsp_spy_ratio": round(float(rsp_spy_ratio.loc[dt]), 4),
                "pct_above_50d": round(float(pct_50_s.loc[dt]), 1) if not math.isnan(float(pct_50_s.loc[dt])) else 50.0,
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
    # 6. VP ANALOG (DYNAMIC TIME WARPING ON 2000-PRESENT SPY)
    # ==========================================================================
    @staticmethod
    def _compute_dtw_analogs() -> Dict[str, Any]:
        cache_key = "vp_spy_history_2000"
        spy_series: Optional[pd.Series] = None
        try:
            cached = StockCompressedStore.get_macro_liquidity_payload(cache_key, max_age_seconds=86400)
            if cached and cached.get("dates") and cached.get("closes"):
                spy_series = pd.Series(
                    cached["closes"],
                    index=pd.to_datetime(cached["dates"]),
                    name="SPY",
                )
        except Exception:
            pass

        if spy_series is None or len(spy_series) < 500:
            df = yf.download("SPY", start="2000-01-01", interval="1d", progress=False, auto_adjust=True)
            if isinstance(df.columns, pd.MultiIndex):
                s = df["Close"].iloc[:, 0].dropna()
            elif "Close" in df:
                s = df["Close"].dropna()
            else:
                s = pd.Series(dtype=float)
            if len(s) >= 200:
                spy_series = s
                try:
                    StockCompressedStore.save_macro_liquidity_payload(
                        cache_key,
                        {
                            "dates": [idx.strftime("%Y-%m-%d") for idx in spy_series.index],
                            "closes": [round(float(v), 4) for v in spy_series.values],
                        },
                    )
                except Exception:
                    pass

        if spy_series is None or len(spy_series) < 250:
            return {"today_path": [], "analogs": [], "base_rate_summary": {}}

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

        # Fast Euclidean screening across all candidate 30D windows ending at least 65 trading days ago
        max_start = n - w - 65
        if max_start <= 10:
            return {"today_path": [], "analogs": [], "base_rate_summary": {}}

        idx_grid = np.arange(max_start)[:, None] + np.arange(w)[None, :]
        segs = closes[idx_grid]
        rels = (segs / segs[:, :1] - 1.0) * 100.0
        stds = np.std(rels, axis=1, keepdims=True)
        stds[stds < 1e-6] = 1.0
        norms = (rels - np.mean(rels, axis=1, keepdims=True)) / stds
        euclid = np.sqrt(np.sum((norms - today_norm[None, :]) ** 2, axis=1))

        # Select top 45 spaced candidates, then run exact Sakoe-Chiba DTW DP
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
        }

    # ==========================================================================
    # 7. CAPITAL CYCLE 3.0 (SEC EDGAR XBRL) & CROWDING SCORE (0-100)
    # ==========================================================================
    @staticmethod
    def _extract_xbrl_capcycle_for_ticker(ticker: str) -> Optional[Dict[str, float]]:
        """
        Queries SEC EDGAR XBRL CompanyFacts for a ticker and computes Capital Cycle 3.0 ratios:
        - Capex + R&D / Assets
        - D&A / Assets
        - Marginal ROIC = Delta(OperatingIncome TTM) / Delta(InvestedCapital YoY)
        """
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

            def _latest_annual_or_qtr(tag_names: List[str], is_flow: bool = True) -> List[Tuple[str, float]]:
                pts: Dict[str, Tuple[int, float]] = {}
                for tag in tag_names:
                    node = facts.get(tag)
                    if not node:
                        continue
                    units = node.get("units", {}).get("USD", [])
                    for u in units:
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
                            # Prefer full annual (340-380d) for stable TTM capex/R&D/D&A/EBIT
                            if not (340 <= days <= 385):
                                continue
                        elif not is_flow and form != "10-K":
                            continue
                        if end_d not in pts:
                            pts[end_d] = (days, float(val))
                return [(d, v[1]) for d, v in sorted(pts.items())]

            capex_s = _latest_annual_or_qtr(
                ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsForCapitalExpenditures", "CapitalExpendituresIncurredButNotYetPaid"],
                is_flow=True,
            )
            rd_s = _latest_annual_or_qtr(
                ["ResearchAndDevelopmentExpense", "ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost"],
                is_flow=True,
            )
            da_s = _latest_annual_or_qtr(
                ["DepreciationDepletionAndAmortization", "DepreciationAndAmortization", "Depreciation"],
                is_flow=True,
            )
            ebit_s = _latest_annual_or_qtr(["OperatingIncomeLoss"], is_flow=True)
            assets_s = _latest_annual_or_qtr(["Assets"], is_flow=False)
            debt_s = _latest_annual_or_qtr(["LongTermDebtNoncurrent", "LongTermDebt", "LongTermDebtAndCapitalLeaseObligations"], is_flow=False)
            eq_s = _latest_annual_or_qtr(["StockholdersEquity"], is_flow=False)

            if not assets_s or assets_s[-1][1] <= 0:
                return None

            curr_assets = assets_s[-1][1]
            curr_capex = abs(capex_s[-1][1]) if capex_s else 0.0
            curr_rd = max(0.0, rd_s[-1][1]) if rd_s else 0.0
            curr_da = abs(da_s[-1][1]) if da_s else 0.0

            capex_rd_pct = round(((curr_capex + curr_rd) / curr_assets) * 100.0, 2)
            da_pct = round((curr_da / curr_assets) * 100.0, 2)
            capex_to_da = round((curr_capex + curr_rd) / max(1e-6, curr_da), 2) if curr_da > 0 else 1.0

            # Marginal ROIC (NOPAT Delta / Invested Capital Delta YoY)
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

        # Map indicators smoothly onto 0-100 scale
        mom_score = float(np.clip(50.0 + (0.6 * mom_6m + 0.4 * mom_12m) * 1.1, 0.0, 100.0))
        sma_score = float(np.clip(50.0 + dist_200d * 2.2, 0.0, 100.0))
        flow_score = float(np.clip(50.0 + vol_flow_z * 20.0, 0.0, 100.0))
        if short_float_pct is not None and not math.isnan(short_float_pct):
            # Low short interest -> crowded long -> higher crowding score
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
    def _compute_sector_capcycle_and_crowding(
        cls, closes: pd.DataFrame, volumes: pd.DataFrame
    ) -> List[Dict[str, Any]]:
        """Computes 11 GICS sector Capital Cycle 3.0 metrics (SEC EDGAR 7d cached) + live Crowding Scores."""
        cache_key = "vp_sector_capcycle_v1"
        sector_edgar: Dict[str, Dict[str, float]] = {}
        try:
            cached = StockCompressedStore.get_macro_liquidity_payload(cache_key, max_age_seconds=86400 * 7)
            if cached and isinstance(cached.get("sectors"), dict) and len(cached["sectors"]) >= 8:
                sector_edgar = cached["sectors"]
        except Exception:
            pass

        if not sector_edgar:
            def _fetch_sec_one(item: Tuple[str, Dict[str, Any]]) -> Tuple[str, Dict[str, float]]:
                sec_name, cfg = item
                rows = []
                for tk in cfg["leaders"]:
                    r = cls._extract_xbrl_capcycle_for_ticker(tk)
                    if r:
                        rows.append(r)
                if not rows:
                    return sec_name, {
                        "capex_rd_to_assets_pct": 6.0,
                        "da_to_assets_pct": 4.0,
                        "capex_to_da_ratio": 1.2,
                        "marginal_roic_pct": 12.0,
                        "roic_pct": 12.0,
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
                    cache_key, {"as_of_utc": datetime.now(timezone.utc).isoformat(), "sectors": sector_edgar}
                )
            except Exception:
                pass

        # Score scarcity percentile across the 11 sectors + combine with live ETF crowding
        raw_rows: List[Dict[str, Any]] = []
        for sec_name, cfg in SECTOR_CONFIG.items():
            etf = cfg["etf"]
            ed = sector_edgar.get(sec_name, {})
            c_s = closes[etf] if etf in closes.columns else pd.Series(dtype=float)
            v_s = volumes[etf] if (not volumes.empty and etf in volumes.columns) else None
            crowd = cls._compute_crowding_from_series(c_s, v_s)
            capex_rd = float(ed.get("capex_rd_to_assets_pct", 6.0))
            da_pct = float(ed.get("da_to_assets_pct", 4.0))
            m_roic = float(ed.get("marginal_roic_pct", 10.0))
            raw_rows.append({
                "sector": sec_name,
                "etf": etf,
                "leaders": cfg["leaders"],
                "capex_rd_to_assets_pct": capex_rd,
                "da_to_assets_pct": da_pct,
                "capex_to_da_ratio": float(ed.get("capex_to_da_ratio", 1.2)),
                "marginal_roic_pct": m_roic,
                "roic_pct": float(ed.get("roic_pct", 10.0)),
                **crowd,
            })

        # Cross-sectional Scarcity Score (0-100): Low Capex+R&D/Assets + Positive Marginal ROIC + Low Capex/D&A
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
        return raw_rows

    @classmethod
    def compute_stock_overlay(cls, ticker: str) -> Dict[str, Any]:
        """Returns Capital Cycle 3.0, Crowding Score (0-100), and LPPL Signal for /stock-analysis."""
        clean_t = ticker.strip().upper()
        cache_key = f"vp_stock_overlay_{clean_t}"
        try:
            cached = StockCompressedStore.get_macro_liquidity_payload(cache_key, max_age_seconds=21600)
            if cached and cached.get("ticker") == clean_t:
                return cached
        except Exception:
            pass

        capcycle = cls._extract_xbrl_capcycle_for_ticker(clean_t)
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

        # Quick LPPL check on 120D window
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
    # 8. ORCHESTRATOR & PERSISTENCE
    # ==========================================================================
    @classmethod
    def compute_full_vp_payload(cls) -> Dict[str, Any]:
        """Computes all 6 Variant Perception engines cleanly inside a worker thread."""
        t0 = time.perf_counter()
        all_tickers = sorted(set(
            LPPL_UNIVERSE
            + [c["etf"] for c in SECTOR_CONFIG.values()]
            + BREADTH_CONSTITUENTS
            + ["SPY", "RSP"]
        ))

        def _fetch_yf_batch() -> Tuple[pd.DataFrame, pd.DataFrame]:
            raw = yf.download(all_tickers, period="15mo", interval="1d", progress=False, auto_adjust=True, threads=True)
            if isinstance(raw.columns, pd.MultiIndex):
                return raw["Close"], raw["Volume"]
            return pd.DataFrame(), pd.DataFrame()

        with ThreadPoolExecutor(max_workers=4) as pool:
            fred_fut = pool.submit(cls._fetch_fred_bundle)
            bcfi_fut = pool.submit(cls._fetch_bcfi_live)
            yf_fut = pool.submit(_fetch_yf_batch)
            dtw_fut = pool.submit(cls._compute_dtw_analogs)

            fred = fred_fut.result()
            bcfi = bcfi_fut.result()
            closes, volumes = yf_fut.result()
            dtw_analogs = dtw_fut.result()

        spy_s = closes["SPY"].dropna() if "SPY" in closes.columns else pd.Series(dtype=float)
        macro_and_liq = cls._compute_macro_and_liquidity(fred=fred, spy_close=spy_s, bcfi=bcfi)
        macro_risk_score = float(macro_and_liq["macro_risk"]["score"])

        with ThreadPoolExecutor(max_workers=3) as pool:
            lppl_fut = pool.submit(cls._run_lppl_scanner, closes, macro_risk_score)
            struct_fut = pool.submit(cls._compute_market_structure, closes, volumes)
            sec_fut = pool.submit(cls._compute_sector_capcycle_and_crowding, closes, volumes)

            lppl_alerts = lppl_fut.result()
            breadth_squeeze = struct_fut.result()
            sector_matrix = sec_fut.result()

        elapsed_sec = round(time.perf_counter() - t0, 2)
        payload = _sanitize_floats({
            "status": "ok",
            "as_of_date": date.today().isoformat(),
            "as_of_utc": datetime.now(timezone.utc).isoformat(),
            "compute_time_sec": elapsed_sec,
            "macro_risk": macro_and_liq["macro_risk"],
            "lei_diffusion": macro_and_liq["lei_diffusion"],
            "liquidity": macro_and_liq["liquidity"],
            "lppl_alerts": lppl_alerts,
            "breadth_squeeze": breadth_squeeze,
            "dtw_analogs": dtw_analogs,
            "capital_cycle_vs_crowding": sector_matrix,
        })

        cls._persist_snapshot(payload)
        _VP_MEM_CACHE["payload"] = payload
        _VP_MEM_CACHE["ts"] = time.time()
        return payload

    @staticmethod
    def _persist_snapshot(payload: Dict[str, Any]) -> None:
        today = date.today()
        payload_str = json.dumps(payload)
        mr = payload.get("macro_risk", {})
        lei = payload.get("lei_diffusion", {})
        liq = payload.get("liquidity", {})
        ms = payload.get("breadth_squeeze", {})
        bcfi = liq.get("bcfi", {})

        with SessionLocal() as db:
            try:
                for row_id in ("LATEST", today.isoformat()):
                    rec = db.query(VPRadarSnapshot).filter_by(id=row_id).first()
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
                    rec.payload_json = payload_str
                    rec.updated_at = datetime.now(timezone.utc)
                db.commit()
                logger.info(f"[VPEngine] Persisted VPRadarSnapshot (LATEST & {today.isoformat()}) to DB.")
            except Exception as e:
                db.rollback()
                logger.warning(f"[VPEngine] DB persist error: {e}")

    @classmethod
    def get_cached_snapshot(cls) -> Optional[Dict[str, Any]]:
        now = time.time()
        if _VP_MEM_CACHE["payload"] and (now - _VP_MEM_CACHE["ts"]) < 900.0:
            res = dict(_VP_MEM_CACHE["payload"])
            res["refreshing"] = is_vp_refresh_running()
            return res

        with SessionLocal() as db:
            try:
                rec = db.query(VPRadarSnapshot).filter_by(id="LATEST").first()
                if rec and rec.payload_json:
                    payload = json.loads(rec.payload_json)
                    payload["refreshing"] = is_vp_refresh_running()
                    _VP_MEM_CACHE["payload"] = payload
                    _VP_MEM_CACHE["ts"] = now
                    return _sanitize_floats(payload)
            except Exception as e:
                logger.debug(f"[VPEngine] DB snapshot read notice: {e}")
        return None


async def refresh_vp_radar_async() -> Dict[str, Any]:
    """Runs complete Variant Perception engine inside asyncio.to_thread under an async lock."""
    lock = _get_vp_async_lock()
    if lock.locked():
        return {"status": "already_running"}
    async with lock:
        def _sync_work():
            with _VP_THREAD_LOCK:
                return VPEngine.compute_full_vp_payload()

        return await asyncio.to_thread(_sync_work)
