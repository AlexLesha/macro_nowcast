"""
backend/app/quant_engine/prometheus_systematic_engine.py
========================================================
Prometheus Macro Research (Aahan Menon) Systematic Monetization Engine.

Zero-Duplicate DB Hydration Architecture:
- Hydrates FRED & Treasury series strictly from `macro_series` in a single batched query
  (`force_network=False` by default).
- Hydrates VIX / VIX3M / MOVE volatility series from `options_vol_history` DB table.
- Hydrates ETF close prices strictly via `BenchmarkETFCacheManager.get_benchmark_closes()`
  (backed by Neon compressed Postgres cache + 12h RAM cache) and `market_daily` DB rows
  with deterministic cross-asset proxies if newly registered ETFs have not yet cycled.
- Persists derived output in `macro_liquidity_cache` via `StockCompressedStore` under
  key `"prometheus_systematic_engine_v1"` (ZLIB + semantic-hash suppression + 15m L1 RAM).
"""

import logging
import math
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

try:
    from app.config import fetch_fred_series_live
    from app.db import SessionLocal
    from app.db.stock_compressed_store import StockCompressedStore
    from app.models.db_models import MacroSeries, MarketDaily, OptionsVolHistory
    from app.quant_engine.benchmark_etf_cache import BenchmarkETFCacheManager
    from app.quant_engine.macro_nowcast import (
        compute_growth_nowcast,
        compute_inflation_nowcast,
    )
except ImportError:
    from backend.app.config import fetch_fred_series_live
    from backend.app.db import SessionLocal
    from backend.app.db.stock_compressed_store import StockCompressedStore
    from backend.app.models.db_models import MacroSeries, MarketDaily, OptionsVolHistory
    from backend.app.quant_engine.benchmark_etf_cache import BenchmarkETFCacheManager
    from backend.app.quant_engine.macro_nowcast import (
        compute_growth_nowcast,
        compute_inflation_nowcast,
    )

logger = logging.getLogger("macropulse.prometheus_systematic")

_PROMETHEUS_CACHE_KEY = "prometheus_systematic_engine_v1"
_MEM_LOCK = threading.Lock()
_MEM_CACHE: Dict[str, Any] = {
    "payload": None,
    "timestamp": 0.0,
    "ttl_sec": 900.0,
}

PROMETHEUS_SECTOR_ETFS: List[str] = [
    "XLK", "XLF", "XLE", "XLV", "XLI", "XLY", "XLP", "XLU", "XLB", "XLC", "VNQ",
]

ASSET_LABELS: Dict[str, Dict[str, str]] = {
    "SPY": {"name": "US Equities (SPDR S&P 500)", "asset_class": "Equities"},
    "TLT": {"name": "Long Sovereign Duration (20+Y)", "asset_class": "Bonds"},
    "IEF": {"name": "Intermediate Treasuries (7-10Y)", "asset_class": "Bonds"},
    "SHY": {"name": "Short-Term T-Bills / Cash (1-3Y)", "asset_class": "Cash"},
    "PDBC": {"name": "Broad Commodities Basket", "asset_class": "Commodities"},
    "GLD": {"name": "Physical Gold Monetary Anchor", "asset_class": "Commodities"},
    "TIP": {"name": "Treasury Inflation-Protected (TIPS)", "asset_class": "Crisis Protection"},
    "VIXY": {"name": "Short-Term VIX Futures Convexity", "asset_class": "Crisis Protection"},
}

PROMETHEUS_FRED_SERIES: List[str] = [
    "SOFR", "IORB", "EFFR", "DGS3MO", "DGS2", "DGS10", "DFII10", "T10YIE",
    "BAMLC0A0CM", "BAMLH0A0HYM2",
    "PCEC96", "W875RX1", "PSAVERT", "GDPC1", "ICSA", "INDPRO", "CPIAUCSL",
    "CORESTICKM159SFRBATL", "CES2023610001", "UNDCONTSA", "DCOILBRENTEU", "CUSR0000SAH1", "CES0500000003",
    "CE16OV", "CIVPART", "CP", "Y001RC1Q027SBEA", "MTS_NET_OUTLAYS",
]


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return default
        return f
    except (ValueError, TypeError):
        return default


def _sanitize_floats(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _sanitize_floats(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_floats(x) for x in obj]
    if isinstance(obj, (float, np.floating)):
        f = float(obj)
        if math.isnan(f) or math.isinf(f):
            return 0.0
        return f
    if isinstance(obj, (int, np.integer)):
        return int(obj)
    if isinstance(obj, (bool, np.bool_)):
        return bool(obj)
    return obj


def _sigmoid(x: float) -> float:
    x_clamped = max(-20.0, min(20.0, float(x)))
    return 1.0 / (1.0 + math.exp(-x_clamped))


def _load_macro_series_map(
    series_ids: Optional[List[str]] = None,
    limit_per_series: int = 400,
    force_network: bool = False,
) -> Dict[str, pd.Series]:
    """
    Loads macro series from `macro_series` in a single batched DB query.
    Never issues duplicate network calls when `force_network=False`.
    """
    target_ids = [s.strip().upper() for s in (series_ids or PROMETHEUS_FRED_SERIES) if s]
    out: Dict[str, pd.Series] = {}

    try:
        with SessionLocal() as db:
            rows = (
                db.query(MacroSeries.series_id, MacroSeries.date, MacroSeries.value)
                .filter(MacroSeries.series_id.in_(target_ids))
                .order_by(MacroSeries.series_id.asc(), MacroSeries.date.asc())
                .all()
            )
            grouped: Dict[str, List[Tuple[pd.Timestamp, float]]] = {}
            for s_id, dt, val in rows:
                if val is None or dt is None:
                    continue
                grouped.setdefault(str(s_id).upper(), []).append((pd.to_datetime(dt), float(val)))

            for s_id, pts in grouped.items():
                if pts:
                    pts_tail = pts[-limit_per_series:]
                    out[s_id] = pd.Series(
                        [p[1] for p in pts_tail],
                        index=pd.DatetimeIndex([p[0] for p in pts_tail]),
                        name=s_id,
                    )
    except Exception as e:
        logger.debug(f"[PrometheusEngine] Batched MacroSeries read notice: {e}")

    if force_network:
        missing = [s_id for s_id in target_ids if s_id not in out or out[s_id].empty]
        for s_id in missing:
            if s_id == "MTS_NET_OUTLAYS":
                continue
            try:
                s = fetch_fred_series_live(s_id, limit=limit_per_series, force_network=False)
                if s is not None and not s.empty:
                    out[s_id] = s
            except Exception:
                pass

    return out


def _load_vol_history_df(limit: int = 360) -> pd.DataFrame:
    """Hydrates VIX / VIX3M / MOVE history directly from `options_vol_history` DB table."""
    try:
        with SessionLocal() as db:
            rows = (
                db.query(
                    OptionsVolHistory.trade_date,
                    OptionsVolHistory.vix,
                    OptionsVolHistory.vix3m,
                    OptionsVolHistory.move_index,
                )
                .order_by(OptionsVolHistory.trade_date.desc())
                .limit(limit)
                .all()
            )
        if not rows:
            return pd.DataFrame()
        rows.reverse()
        records = [
            {
                "date": pd.to_datetime(r.trade_date),
                "vix": r.vix,
                "vix3m": r.vix3m,
                "move_index": r.move_index,
            }
            for r in rows
            if r.trade_date is not None
        ]
        df = pd.DataFrame(records).set_index("date").sort_index()
        return df
    except Exception as e:
        logger.debug(f"[PrometheusEngine] OptionsVolHistory read notice: {e}")
        return pd.DataFrame()


def _load_etf_closes(
    macro_map: Optional[Dict[str, pd.Series]] = None,
    vol_df: Optional[pd.DataFrame] = None,
) -> pd.DataFrame:
    """
    Hydrates ETF close prices strictly via `BenchmarkETFCacheManager.get_benchmark_closes()`,
    supplementing any newly added ETFs (`SHY`, `PDBC`, `VIXY`, `VNQ`, `SLV`) from `market_daily`
    or deterministic DB-backed proxies without issuing redundant Yahoo downloads.
    """
    try:
        closes = BenchmarkETFCacheManager.get_benchmark_closes()
        closes = closes.copy() if isinstance(closes, pd.DataFrame) else pd.DataFrame()
    except Exception:
        closes = pd.DataFrame()

    needed_extra = ["SHY", "PDBC", "VIXY", "VNQ", "SLV"]
    missing = [tk for tk in needed_extra if tk not in closes.columns or closes[tk].dropna().empty]

    if missing:
        try:
            with SessionLocal() as db:
                rows = (
                    db.query(MarketDaily.ticker, MarketDaily.date, MarketDaily.close)
                    .filter(MarketDaily.ticker.in_(missing))
                    .order_by(MarketDaily.ticker.asc(), MarketDaily.date.asc())
                    .all()
                )
            grouped: Dict[str, List[Tuple[pd.Timestamp, float]]] = {}
            for tk, dt, cl in rows:
                if cl is None or dt is None:
                    continue
                grouped.setdefault(str(tk).upper(), []).append((pd.to_datetime(dt), float(cl)))
            for tk, pts in grouped.items():
                if len(pts) >= 30:
                    s = pd.Series(
                        [p[1] for p in pts],
                        index=pd.DatetimeIndex([p[0] for p in pts]),
                        name=tk,
                    )
                    if closes.empty:
                        closes = pd.DataFrame({tk: s})
                    else:
                        closes[tk] = s.reindex(closes.index).ffill().bfill()
        except Exception as e:
            logger.debug(f"[PrometheusEngine] MarketDaily supplement notice: {e}")

    # Deterministic proxies from already-loaded cached ETFs/FRED/Vol DB data
    if not closes.empty:
        idx = closes.index
        if "VNQ" not in closes.columns or closes["VNQ"].dropna().empty:
            if "XLRE" in closes.columns and not closes["XLRE"].dropna().empty:
                closes["VNQ"] = closes["XLRE"]

        if "PDBC" not in closes.columns or closes["PDBC"].dropna().empty:
            if "USO" in closes.columns and "GLD" in closes.columns:
                uso_n = closes["USO"].ffill().bfill()
                gld_n = closes["GLD"].ffill().bfill()
                u0 = float(uso_n.iloc[0]) if len(uso_n) and uso_n.iloc[0] else 1.0
                g0 = float(gld_n.iloc[0]) if len(gld_n) and gld_n.iloc[0] else 1.0
                closes["PDBC"] = 15.0 * (0.55 * (uso_n / u0) + 0.45 * (gld_n / g0))
            elif "GLD" in closes.columns:
                closes["PDBC"] = closes["GLD"] * 0.08

        if "SHY" not in closes.columns or closes["SHY"].dropna().empty:
            rf_annual = 0.042
            if macro_map and "DGS3MO" in macro_map and not macro_map["DGS3MO"].dropna().empty:
                rf_annual = _safe_float(macro_map["DGS3MO"].dropna().iloc[-1], 4.2) / 100.0
            daily_rf = rf_annual / 252.0
            n = len(idx)
            closes["SHY"] = pd.Series(82.0 * ((1.0 + daily_rf) ** np.arange(n)), index=idx)

        if "VIXY" not in closes.columns or closes["VIXY"].dropna().empty:
            if vol_df is not None and not vol_df.empty and "vix" in vol_df.columns:
                vix_s = vol_df["vix"].reindex(idx).ffill().bfill()
                if not vix_s.dropna().empty:
                    # Synthetic short-VIX futures proxy capturing spike convexity + roll decay
                    v_ret = vix_s.pct_change().fillna(0.0) * 0.55 - (0.04 / 252.0)
                    closes["VIXY"] = 40.0 * (1.0 + v_ret).cumprod()
            elif "SPY" in closes.columns:
                spy_r = closes["SPY"].ffill().pct_change().fillna(0.0)
                closes["VIXY"] = 40.0 * (1.0 + np.clip(-spy_r * 2.2 - 0.0002, -0.15, 0.25)).cumprod()

    return closes


def _series_latest(s: Optional[pd.Series], default: float = 0.0) -> float:
    if s is None or s.dropna().empty:
        return default
    return _safe_float(s.dropna().iloc[-1], default)


def _series_yoy(s: Optional[pd.Series], periods_per_year: int = 12, default: float = 0.0) -> float:
    if s is None:
        return default
    clean = s.dropna()
    if len(clean) < periods_per_year + 1:
        return default
    curr = float(clean.iloc[-1])
    prev = float(clean.iloc[-(periods_per_year + 1)])
    if abs(prev) <= 1e-8:
        return default
    return round(((curr / prev) - 1.0) * 100.0, 2)


def _series_ann_return(s: Optional[pd.Series], lookback_periods: int = 6, periods_per_year: int = 12, default: float = 0.0) -> float:
    if s is None:
        return default
    clean = s.dropna()
    if len(clean) < lookback_periods + 1:
        return default
    curr = float(clean.iloc[-1])
    prev = float(clean.iloc[-(lookback_periods + 1)])
    if prev <= 1e-8 or curr <= 1e-8:
        return default
    ratio = curr / prev
    return round((ratio ** (periods_per_year / float(lookback_periods)) - 1.0) * 100.0, 2)


def _rolling_z_series(s: pd.Series, window: int = 252) -> pd.Series:
    clean = s.dropna().astype(float)
    if len(clean) < 10:
        return pd.Series([0.0] * len(clean), index=clean.index)
    min_p = min(len(clean), max(15, window // 4))
    mean = clean.rolling(window=window, min_periods=min_p).mean()
    std = clean.rolling(window=window, min_periods=min_p).std().replace(0.0, np.nan)
    z = ((clean - mean) / std).replace([np.inf, -np.inf], np.nan).fillna(0.0)
    return z.clip(-3.5, 3.5)


# ==============================================================================
# 3.1 Daily Financial Conditions Trend Index (FCTI) & 8-Regime Matrix
# ==============================================================================

def compute_daily_fcti(
    macro_map: Optional[Dict[str, pd.Series]] = None,
    vol_df: Optional[pd.DataFrame] = None,
) -> Dict[str, Any]:
    """
    Equal-volatility weighted 252-day rolling Z-score across daily funding, credit,
    volatility, and curve inversion markets. Higher/positive = TIGHTENING; lower/negative = EASING.
    """
    m = macro_map if macro_map is not None else _load_macro_series_map(force_network=False)
    vdf = vol_df if vol_df is not None else _load_vol_history_df()

    component_series: Dict[str, pd.Series] = {}

    # 1. Funding stress: SOFR - IORB (bps)
    sofr = m.get("SOFR")
    iorb = m.get("IORB")
    if sofr is not None and iorb is not None and not sofr.empty and not iorb.empty:
        aligned = pd.concat([sofr.rename("sofr"), iorb.rename("iorb")], axis=1).ffill().dropna()
        if len(aligned) >= 15:
            component_series["funding_spread_sofr_iorb"] = (aligned["sofr"] - aligned["iorb"]) * 100.0

    # 2. Corporate IG OAS
    ig_oas = m.get("BAMLC0A0CM")
    if ig_oas is not None and len(ig_oas.dropna()) >= 15:
        component_series["ig_credit_oas"] = ig_oas.dropna()

    # 3. Corporate HY OAS
    hy_oas = m.get("BAMLH0A0HYM2")
    if hy_oas is not None and len(hy_oas.dropna()) >= 15:
        component_series["hy_credit_oas"] = hy_oas.dropna()

    # 4. Equity Vol (VIX) & 5. Bond Vol (MOVE)
    if vdf is not None and not vdf.empty:
        if "vix" in vdf.columns and len(vdf["vix"].dropna()) >= 15:
            component_series["equity_vol_vix"] = vdf["vix"].dropna()
        if "move_index" in vdf.columns and len(vdf["move_index"].dropna()) >= 15:
            component_series["bond_vol_move"] = vdf["move_index"].dropna()

    # 6. Yield Curve Inversion Stress: -(DGS10 - DGS2)
    dgs10 = m.get("DGS10")
    dgs2 = m.get("DGS2")
    if dgs10 is not None and dgs2 is not None and not dgs10.empty and not dgs2.empty:
        curve_df = pd.concat([dgs10.rename("d10"), dgs2.rename("d2")], axis=1).ffill().dropna()
        if len(curve_df) >= 15:
            component_series["curve_inversion_stress"] = -(curve_df["d10"] - curve_df["d2"])

    z_frames: Dict[str, pd.Series] = {}
    comp_summary: Dict[str, Dict[str, float]] = {}
    for name, s in component_series.items():
        z_s = _rolling_z_series(s, window=252)
        if not z_s.empty:
            z_frames[name] = z_s
            comp_summary[name] = {
                "latest_value": round(_safe_float(s.iloc[-1]), 3),
                "z_252d": round(_safe_float(z_s.iloc[-1]), 2),
                "trend_20d": round(_safe_float(z_s.iloc[-1] - z_s.iloc[max(0, len(z_s) - 21)]), 2),
            }

    if z_frames:
        z_df = pd.DataFrame(z_frames).sort_index().ffill().dropna(how="all")
        composite_z_series = z_df.mean(axis=1).dropna()
        fcti_z = round(_safe_float(composite_z_series.iloc[-1]), 2) if not composite_z_series.empty else 0.0
        prev_idx = max(0, len(composite_z_series) - 21)
        fcti_20d_trend = (
            round(fcti_z - _safe_float(composite_z_series.iloc[prev_idx]), 2)
            if len(composite_z_series) >= 2
            else 0.0
        )
        as_of_date = composite_z_series.index[-1].strftime("%Y-%m-%d") if not composite_z_series.empty else datetime.now(timezone.utc).date().isoformat()
    else:
        fcti_z = 0.0
        fcti_20d_trend = 0.0
        as_of_date = datetime.now(timezone.utc).date().isoformat()

    if fcti_z >= 0.75 or (fcti_z >= 0.35 and fcti_20d_trend >= 0.25):
        liquidity_state = "TIGHTENING"
    elif fcti_z <= -0.50 or (fcti_z <= -0.15 and fcti_20d_trend <= -0.25):
        liquidity_state = "EASING"
    else:
        liquidity_state = "NEUTRAL"

    return {
        "as_of_date": as_of_date,
        "fcti_z": fcti_z,
        "fcti_20d_trend": fcti_20d_trend,
        "liquidity_state": liquidity_state,
        "components": comp_summary,
        "component_count": len(comp_summary),
    }


def _etf_period_return(closes_df: pd.DataFrame, ticker: str, days: int) -> Optional[float]:
    if closes_df.empty or ticker not in closes_df.columns:
        return None
    s = closes_df[ticker].dropna()
    if len(s) < days + 1:
        return None
    prev = float(s.iloc[-(days + 1)])
    curr = float(s.iloc[-1])
    if abs(prev) <= 1e-8:
        return None
    return ((curr / prev) - 1.0) * 100.0


def compute_8_regime_probabilities(
    growth_nowcast: Dict[str, Any],
    inflation_nowcast: Dict[str, Any],
    fcti: Dict[str, Any],
    closes_df: pd.DataFrame,
) -> Dict[str, Any]:
    """
    Computes the 8-state `(Growth ↑/↓) × (Inflation ↑/↓) × (Liquidity Easing/Tightening)`
    probability matrix, Prometheus Compressed 5-State View (with TIGHTENING_LIQUIDITY_OVERRIDE),
    and Macro-Implied vs Market-Implied Regime Gap across SPY/TLT/PDBC/GLD.
    """
    growth_z = _safe_float(growth_nowcast.get("growth_momentum_z"), 0.0)
    cpi_yoy = _safe_float(inflation_nowcast.get("headline_cpi_nowcast_yoy"), 2.6)
    demand_z = _safe_float(((inflation_nowcast.get("prometheus_decomposition") or {}).get("demand_pressure_score")), 0.0)
    fcti_z = _safe_float(fcti.get("fcti_z"), 0.0)
    fcti_trend = _safe_float(fcti.get("fcti_20d_trend"), 0.0)

    p_g_up = _sigmoid(growth_z * 1.15)
    p_i_up = _sigmoid((cpi_yoy - 2.45) * 0.95 + demand_z * 0.45)
    p_l_tight = _sigmoid(fcti_z * 1.1 + fcti_trend * 0.45)

    p_g_dn = 1.0 - p_g_up
    p_i_dn = 1.0 - p_i_up
    p_l_ease = 1.0 - p_l_tight

    raw_states = {
        "G+ I- L_EASE (Goldilocks Easing)": p_g_up * p_i_dn * p_l_ease,
        "G+ I+ L_EASE (Reflation Easing)": p_g_up * p_i_up * p_l_ease,
        "G- I+ L_EASE (Stagflation Easing)": p_g_dn * p_i_up * p_l_ease,
        "G- I- L_EASE (Deflation Easing)": p_g_dn * p_i_dn * p_l_ease,
        "G+ I- L_TIGHT (Goldilocks Tightening)": p_g_up * p_i_dn * p_l_tight,
        "G+ I+ L_TIGHT (Reflation Tightening)": p_g_up * p_i_up * p_l_tight,
        "G- I+ L_TIGHT (Stagflation Tightening)": p_g_dn * p_i_up * p_l_tight,
        "G- I- L_TIGHT (Deflation Tightening)": p_g_dn * p_i_dn * p_l_tight,
    }

    tot = sum(raw_states.values()) or 1.0
    probs_8: Dict[str, float] = {k: round((v / tot) * 100.0, 2) for k, v in raw_states.items()}
    diff_8 = round(100.0 - sum(probs_8.values()), 2)
    if abs(diff_8) > 0:
        max_k = max(probs_8, key=lambda k: probs_8[k])
        probs_8[max_k] = round(max(0.0, probs_8[max_k] + diff_8), 2)

    tight_total = round(
        probs_8["G+ I- L_TIGHT (Goldilocks Tightening)"]
        + probs_8["G+ I+ L_TIGHT (Reflation Tightening)"]
        + probs_8["G- I+ L_TIGHT (Stagflation Tightening)"]
        + probs_8["G- I- L_TIGHT (Deflation Tightening)"],
        2,
    )
    compressed_5 = {
        "GOLDILOCKS_EASING": probs_8["G+ I- L_EASE (Goldilocks Easing)"],
        "REFLATION_EASING": probs_8["G+ I+ L_EASE (Reflation Easing)"],
        "STAGFLATION_EASING": probs_8["G- I+ L_EASE (Stagflation Easing)"],
        "DEFLATION_EASING": probs_8["G- I- L_EASE (Deflation Easing)"],
        "TIGHTENING_LIQUIDITY_OVERRIDE": tight_total,
    }
    diff_5 = round(100.0 - sum(compressed_5.values()), 2)
    if abs(diff_5) > 0:
        max_5 = max(compressed_5, key=lambda k: compressed_5[k])
        compressed_5[max_5] = round(max(0.0, compressed_5[max_5] + diff_5), 2)

    dominant_8 = max(probs_8, key=lambda k: probs_8[k])
    dominant_5 = max(compressed_5, key=lambda k: compressed_5[k])
    tightening_override_active = (
        fcti.get("liquidity_state") == "TIGHTENING" or compressed_5["TIGHTENING_LIQUIDITY_OVERRIDE"] >= 40.0
    )

    # Market-implied regime via SPY, TLT, PDBC, GLD 21d/63d returns
    spy_21 = _etf_period_return(closes_df, "SPY", 21) or 0.0
    spy_63 = _etf_period_return(closes_df, "SPY", 63) or 0.0
    tlt_63 = _etf_period_return(closes_df, "TLT", 63) or 0.0
    pdbc_63 = _etf_period_return(closes_df, "PDBC", 63)
    if pdbc_63 is None:
        pdbc_63 = _etf_period_return(closes_df, "USO", 63) or 0.0
    gld_63 = _etf_period_return(closes_df, "GLD", 63) or 0.0

    mkt_g_signal = (spy_63 * 0.65 + spy_21 * 0.35) - (tlt_63 * 0.35)
    mkt_i_signal = (pdbc_63 * 0.6 + gld_63 * 0.4) - (tlt_63 * 0.35)

    if tightening_override_active:
        market_implied_regime = "TIGHTENING_LIQUIDITY_OVERRIDE"
    elif mkt_g_signal >= 0 and mkt_i_signal < 0:
        market_implied_regime = "GOLDILOCKS"
    elif mkt_g_signal >= 0 and mkt_i_signal >= 0:
        market_implied_regime = "REFLATION"
    elif mkt_g_signal < 0 and mkt_i_signal >= 0:
        market_implied_regime = "STAGFLATION"
    else:
        market_implied_regime = "DEFLATION"

    macro_implied_regime = dominant_5.replace("_EASING", "")
    macro_risk_on_prob = round((p_g_up - 0.5) * 2.0, 2)
    market_risk_on_score = round(max(-1.0, min(1.0, mkt_g_signal / 8.0)), 2)
    regime_gap_score = round(market_risk_on_score - macro_risk_on_prob, 2)

    if regime_gap_score >= 0.45:
        gap_status = "MARKET_AHEAD_OF_MACRO"
    elif regime_gap_score <= -0.45:
        gap_status = "MARKET_PRICING_SLOWDOWN"
    else:
        gap_status = "ALIGNED"

    return {
        "probabilities_8": probs_8,
        "compressed_5_states": compressed_5,
        "dominant_8_regime": dominant_8,
        "dominant_5_regime": dominant_5,
        "tightening_override_active": tightening_override_active,
        "macro_axes": {
            "p_growth_accelerating": round(p_g_up * 100.0, 1),
            "p_inflation_accelerating": round(p_i_up * 100.0, 1),
            "p_liquidity_tightening": round(p_l_tight * 100.0, 1),
        },
        "market_implied_regime": market_implied_regime,
        "macro_implied_regime": macro_implied_regime,
        "regime_gap_score": regime_gap_score,
        "regime_gap_status": gap_status,
        "cross_asset_returns_63d_pct": {
            "SPY": round(spy_63, 2),
            "TLT": round(tlt_63, 2),
            "PDBC": round(pdbc_63, 2),
            "GLD": round(gld_63, 2),
        },
    }


# ==============================================================================
# 3.2 Three-Factor Return Engine (Carry + Trend + Mean Reversion) & Sharpe Sizing
# ==============================================================================

def score_asset_carry_trend_reversion(
    ticker: str,
    asset_class: str,
    closes_df: pd.DataFrame,
    macro_map: Dict[str, pd.Series],
    regime_ctx: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Computes Prometheus 3-Factor scores (Carry, Trend, Mean Reversion), applies
    regime-dynamic factor tilts, and maps to Expected Sharpe E[SR] and 21d vol.
    """
    ctx = regime_ctx or {}
    dominant_5 = str(ctx.get("dominant_5_regime", "REFLATION_EASING"))
    axes = ctx.get("macro_axes") or {}
    g_prob = _safe_float(axes.get("p_growth_accelerating"), 50.0) / 100.0
    i_prob = _safe_float(axes.get("p_inflation_accelerating"), 50.0) / 100.0
    # Regime dispersion peaks when growth & inflation axes sit near 50/50 ambiguity
    dispersion = 1.0 - (abs(g_prob - 0.5) + abs(i_prob - 0.5))

    s = closes_df[ticker].dropna() if (not closes_df.empty and ticker in closes_df.columns) else pd.Series(dtype=float)
    if len(s) >= 25:
        rets = s.pct_change().dropna()
        vol_21d = float(rets.tail(21).std(ddof=1) * math.sqrt(252.0)) if len(rets) >= 15 else 0.14
        vol_63d = float(rets.tail(63).std(ddof=1) * math.sqrt(252.0)) if len(rets) >= 30 else vol_21d
    else:
        vol_21d = 0.025 if ticker == "SHY" else 0.15
        vol_63d = vol_21d

    floor_vol = 0.02 if ticker == "SHY" else 0.06
    vol_21d = max(floor_vol, _safe_float(vol_21d, 0.14))
    vol_63d = max(floor_vol, _safe_float(vol_63d, vol_21d))

    def _horizon_z(days: int) -> float:
        if len(s) < days + 2:
            return 0.0
        r = (float(s.iloc[-1]) / float(s.iloc[-(days + 1)])) - 1.0
        denom = max(1e-4, vol_63d * math.sqrt(days / 252.0))
        return float(np.clip(r / denom, -3.0, 3.0))

    # 1. Trend Score (21d/63d/126d vol-normalized momentum)
    t_21 = _horizon_z(21)
    t_63 = _horizon_z(63)
    t_126 = _horizon_z(126)
    trend_score = float(np.clip(0.25 * t_21 + 0.45 * t_63 + 0.30 * t_126, -2.5, 2.5))

    # 2. Mean Reversion Score (negated short-term 5d-21d stretch vs 63d trend)
    stretch_10 = _horizon_z(10)
    stretch_5 = _horizon_z(5)
    reversion_score = float(np.clip(-(0.60 * stretch_10 + 0.40 * stretch_5) + 0.20 * (t_63 - t_21), -2.5, 2.5))

    # 3. Observable Carry Score (strictly no ACM/KW models)
    effr = _series_latest(macro_map.get("EFFR"), 4.33)
    dgs3m = _series_latest(macro_map.get("DGS3MO"), effr)
    dgs2 = _series_latest(macro_map.get("DGS2"), 4.10)
    dgs10 = _series_latest(macro_map.get("DGS10"), 4.35)
    dfii10 = _series_latest(macro_map.get("DFII10"), 2.0)

    if ticker in ("TLT", "IEF"):
        slope_carry = (dgs10 - effr) if ticker == "TLT" else (0.65 * dgs10 + 0.35 * dgs2 - effr)
        carry_score = float(np.clip(slope_carry / 1.25, -2.5, 2.5))
    elif ticker == "SHY":
        # Cash yield attractiveness relative to long bond carry & real rate floor
        cash_adv = max(0.0, dgs3m - 0.5 * dgs10)
        carry_score = float(np.clip((dgs3m - 2.0) * 0.30 + cash_adv * 0.15, -1.5, 2.0))
    elif ticker == "TIP":
        carry_score = float(np.clip((dfii10 - 1.25) * 0.65, -2.5, 2.5))
    elif ticker in ("GLD", "PDBC", "USO", "SLV"):
        dfii_s = macro_map.get("DFII10")
        real_chg_63 = 0.0
        if dfii_s is not None and len(dfii_s.dropna()) >= 64:
            clean_r = dfii_s.dropna()
            real_chg_63 = float(clean_r.iloc[-1]) - float(clean_r.iloc[-63])
        roll_proxy = 0.55 * (t_21 - t_126) - 0.85 * real_chg_63
        if ticker == "GLD":
            roll_proxy += max(-0.8, min(0.8, (2.2 - dfii10) * 0.45))
        carry_score = float(np.clip(roll_proxy, -2.5, 2.5))
    elif ticker == "VIXY":
        # Structural futures contango bleed partially offset by defensive convexity
        carry_score = -0.85
    else:
        # Equities (SPY / 11 GICS Sectors): Higher trailing return compresses forward earnings yield (negative correlation)
        ret_12m_pct = (_etf_period_return(closes_df, ticker, 252) or 8.0)
        eq_yield_proxy = 4.6 - float(np.clip(ret_12m_pct * 0.04, -1.2, 1.8))
        erp = eq_yield_proxy - dgs3m
        carry_score = float(np.clip(erp / 1.5, -2.5, 2.5))

    # Dynamic Regime Tilting across (Carry, Trend, Reversion)
    if asset_class in ("Bonds", "Cash") and dispersion >= 0.55:
        w_carry, w_trend, w_rev = 0.30, 0.25, 0.45
    elif "REFLATION" in dominant_5 or "GOLDILOCKS" in dominant_5:
        w_carry, w_trend, w_rev = 0.25, 0.55, 0.20
    elif "TIGHTENING" in dominant_5:
        w_carry, w_trend, w_rev = 0.40, 0.30, 0.30
    else:
        w_carry, w_trend, w_rev = 0.30, 0.45, 0.25

    composite_signal = (w_carry * carry_score) + (w_trend * trend_score) + (w_rev * reversion_score)
    expected_sharpe = float(np.clip(composite_signal * 0.55, -1.0, 1.5))

    return {
        "ticker": ticker,
        "name": ASSET_LABELS.get(ticker, {}).get("name", ticker),
        "asset_class": asset_class,
        "carry_score": round(carry_score, 2),
        "trend_score": round(trend_score, 2),
        "reversion_score": round(reversion_score, 2),
        "composite_score": round(composite_signal, 2),
        "expected_sharpe": round(expected_sharpe, 2),
        "vol_21d_ann_pct": round(vol_21d * 100.0, 2),
        "factor_weights": {
            "carry": round(w_carry, 2),
            "trend": round(w_trend, 2),
            "reversion": round(w_rev, 2),
        },
    }


# ==============================================================================
# 3.3 Treasury Policy-Cycle Overlay ("Bonds Are For Trading, Not Investing")
# ==============================================================================

def compute_treasury_policy_overlay(
    inflation_nowcast: Dict[str, Any],
    fcti: Dict[str, Any],
    macro_map: Dict[str, pd.Series],
) -> Dict[str, Any]:
    """
    Compares Macro Policy Pressure (sticky services + household employment slack)
    against Market-Implied Rate Cuts (`EFFR - DGS2`). Allocates to TLT/IEF only when
    macro cutting pressure exceeds already-priced cuts; otherwise holds SHY T-Bills.
    """
    effr = _series_latest(macro_map.get("EFFR"), 4.33)
    dgs2 = _series_latest(macro_map.get("DGS2"), 4.05)
    dgs10 = _series_latest(macro_map.get("DGS10"), 4.30)

    sticky_cpi = _series_latest(
        macro_map.get("CORESTICKM159SFRBATL"),
        _safe_float(((inflation_nowcast.get("prometheus_decomposition") or {}).get("sticky_services_pressure")), 3.4),
    )
    ce16ov_6m = _series_ann_return(macro_map.get("CE16OV"), 6, 12, 1.1)
    icsa_yoy = _series_yoy(macro_map.get("ICSA"), 52, 0.0)
    fcti_z = _safe_float(fcti.get("fcti_z"), 0.0)

    # Positive spread = market pricing cuts (2Y below EFFR)
    market_implied_cut_bps = round((effr - dgs2) * 100.0, 1)
    cuts_priced_25bp = round((effr - dgs2) / 0.25, 2)

    # Macro Policy Pressure (positive => disinflation/labor slack justifies cuts)
    inflation_relief_cuts = (2.6 - sticky_cpi) * 1.4
    labor_slack_cuts = max(0.0, (0.8 - ce16ov_6m) * 1.6) + max(0.0, icsa_yoy * 0.08)
    liquidity_stress_cuts = max(0.0, fcti_z * 0.9)
    macro_implied_cuts_25bp = round(inflation_relief_cuts + labor_slack_cuts + liquidity_stress_cuts, 2)
    cut_gap_25bp = round(macro_implied_cuts_25bp - cuts_priced_25bp, 2)

    if cut_gap_25bp >= 1.0:
        signal = "ADD_DURATION_CUTS_UNDERPRICED"
        verdict_label = "Add Duration — Cutting Cycle Underpriced"
        recommended_duration_etf = "TLT"
        rationale = (
            f"Macro cutting pressure ({macro_implied_cuts_25bp:+.1f}×25bp) exceeds cuts priced in 2Y yields "
            f"({cuts_priced_25bp:+.1f}×25bp). Convex upside favors rotating cash into $TLT."
        )
    elif cut_gap_25bp <= -0.75 or sticky_cpi >= 3.2:
        signal = "HOLD_TBILLS_CUTS_PRICED"
        verdict_label = "Hold T-Bills — Cuts Already Priced"
        recommended_duration_etf = "SHY"
        rationale = (
            f"2Y Treasury ({dgs2:.2f}%) already prices {cuts_priced_25bp:+.1f}×25bp cuts vs EFFR ({effr:.2f}%) "
            f"while sticky services inflation ({sticky_cpi:.2f}%) constrains Fed easing. Park in $SHY T-Bills."
        )
    else:
        signal = "NEUTRAL_DURATION_BARBELL"
        verdict_label = "Tactical Intermediate Duration (IEF / SHY Barbell)"
        recommended_duration_etf = "IEF"
        rationale = (
            f"Market cut pricing ({cuts_priced_25bp:+.1f}×25bp) aligns closely with macro pressure "
            f"({macro_implied_cuts_25bp:+.1f}×25bp); favor intermediate $IEF paired with $SHY carry."
        )

    return {
        "signal": signal,
        "verdict_label": verdict_label,
        "recommended_duration_etf": recommended_duration_etf,
        "effr_pct": round(effr, 2),
        "dgs2_pct": round(dgs2, 2),
        "dgs10_pct": round(dgs10, 2),
        "sticky_services_cpi_pct": round(sticky_cpi, 2),
        "ce16ov_6m_ann_pct": round(ce16ov_6m, 2),
        "market_implied_cut_bps": market_implied_cut_bps,
        "cuts_priced_25bp": cuts_priced_25bp,
        "macro_implied_cuts_25bp": macro_implied_cuts_25bp,
        "policy_cut_gap_25bp": cut_gap_25bp,
        "rationale": rationale,
    }


# ==============================================================================
# 3.4 Countercyclical Crisis Protection Sleeve ("Sugar in the Medicine")
# ==============================================================================

def compute_crisis_protection_sleeve(
    closes_df: pd.DataFrame,
    fcti: Dict[str, Any],
    vol_df: pd.DataFrame,
    macro_map: Dict[str, pd.Series],
    regime_ctx: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Pairs GLD + TIP (evaluated via Carry + Mean Reversion to offset carry bleed)
    with tactical VIXY (Carry + Trend + Mean Reversion) for a 5–15% crisis overlay.
    """
    gld_score = score_asset_carry_trend_reversion("GLD", "Crisis Protection", closes_df, macro_map, regime_ctx)
    tip_score = score_asset_carry_trend_reversion("TIP", "Crisis Protection", closes_df, macro_map, regime_ctx)
    vixy_score = score_asset_carry_trend_reversion("VIXY", "Crisis Protection", closes_df, macro_map, regime_ctx)

    # GLD + TIP use Carry + Mean Reversion blend (off-setting carry bleed)
    gld_cmr = 0.55 * gld_score["carry_score"] + 0.45 * gld_score["reversion_score"]
    tip_cmr = 0.60 * tip_score["carry_score"] + 0.40 * tip_score["reversion_score"]
    vixy_ctm = 0.20 * vixy_score["carry_score"] + 0.50 * vixy_score["trend_score"] + 0.30 * vixy_score["reversion_score"]

    vix_now = _series_latest(vol_df["vix"] if (vol_df is not None and "vix" in vol_df.columns) else None, 16.5)
    vix3m_now = _series_latest(vol_df["vix3m"] if (vol_df is not None and "vix3m" in vol_df.columns) else None, 18.2)
    vix_slope = round(vix3m_now - vix_now, 2)
    liq_state = str(fcti.get("liquidity_state", "NEUTRAL"))
    fcti_z = _safe_float(fcti.get("fcti_z"), 0.0)

    # Sleeve scales smoothly between 5% (calm contango) and 15% (flat/inverted VIX curve or tightening FCTI)
    stress_addon = 0.0
    if vix_slope < 1.2:
        stress_addon += min(5.5, (1.2 - vix_slope) * 2.5)
    if liq_state == "TIGHTENING":
        stress_addon += 4.0
    elif fcti_z > 0.15:
        stress_addon += min(2.5, fcti_z * 2.5)

    total_weight_pct = round(float(np.clip(6.0 + stress_addon, 5.0, 15.0)), 1)

    raw_gld = max(1.5, 2.5 + gld_cmr)
    raw_tip = max(1.5, 2.5 + tip_cmr)
    raw_vixy = max(0.35, 1.0 + vixy_ctm + (1.2 if vix_slope < 0.8 or liq_state == "TIGHTENING" else 0.0))
    raw_sum = raw_gld + raw_tip + raw_vixy

    w_gld = round((raw_gld / raw_sum) * total_weight_pct, 1)
    w_tip = round((raw_tip / raw_sum) * total_weight_pct, 1)
    w_vixy = round(max(0.0, total_weight_pct - w_gld - w_tip), 1)

    expected_dd_reduction_pct = round(min(4.8, 1.2 + (total_weight_pct - 5.0) * 0.25 + (0.8 if w_vixy >= 2.0 else 0.2)), 2)

    if liq_state == "TIGHTENING" and vix_slope < 1.0:
        trigger_reason = "FCTI Tightening + Flattening VIX Term Structure -> Max Crisis Convexity"
    elif liq_state == "TIGHTENING":
        trigger_reason = "Daily FCTI Tightening -> Elevated Crisis Buffer"
    elif vix_slope < 1.0:
        trigger_reason = "VIX Contango Compression -> Tactical Vol Convexity Active"
    else:
        trigger_reason = "Baseline Carry-Offset Real & Monetary Tail Hedge"

    return {
        "total_sleeve_weight_pct": total_weight_pct,
        "vix_spot": round(vix_now, 2),
        "vix3m_spot": round(vix3m_now, 2),
        "vix_term_slope": vix_slope,
        "expected_dd_reduction_pct": expected_dd_reduction_pct,
        "trigger_reason": trigger_reason,
        "allocations": [
            {
                "ticker": "GLD",
                "role": "Monetary Debasement & Liquidity Anchor (Carry + Mean Rev)",
                "weight_pct": w_gld,
                "carry_score": gld_score["carry_score"],
                "reversion_score": gld_score["reversion_score"],
                "blend_score": round(gld_cmr, 2),
            },
            {
                "ticker": "TIP",
                "role": "Real-Yield Inflation Buffer (Carry + Mean Rev)",
                "weight_pct": w_tip,
                "carry_score": tip_score["carry_score"],
                "reversion_score": tip_score["reversion_score"],
                "blend_score": round(tip_cmr, 2),
            },
            {
                "ticker": "VIXY",
                "role": "Tactical Vol Convexity (Carry + Trend + Mean Rev)",
                "weight_pct": w_vixy,
                "carry_score": vixy_score["carry_score"],
                "trend_score": vixy_score["trend_score"],
                "reversion_score": vixy_score["reversion_score"],
                "blend_score": round(vixy_ctm, 2),
            },
        ],
    }


# ==============================================================================
# 3.5 Kalecki-Levy Profit Impulse, Output-vs-Labor Divergence, Bubble Signal
# ==============================================================================

def compute_kalecki_profit_impulse(macro_map: Optional[Dict[str, pd.Series]] = None) -> Dict[str, Any]:
    """
    Monthly Kalecki-Levy Corporate Profit Impulse:
    Consumer Dissaving Impulse + IP Business Investment (`Y001RC1Q027SBEA`) +
    Fiscal Deficit Impulse (`MTS_NET_OUTLAYS`), anchored to quarterly NIPA `CP`.
    """
    m = macro_map if macro_map is not None else _load_macro_series_map(force_network=False)

    pce_yoy = _series_yoy(m.get("PCEC96"), 12, 2.5)
    inc_yoy = _series_yoy(m.get("W875RX1"), 12, 2.1)
    psav_s = m.get("PSAVERT")
    savings_rate = _series_latest(psav_s, 4.4)
    savings_3m_delta = 0.0
    if psav_s is not None and len(psav_s.dropna()) >= 4:
        clean_p = psav_s.dropna()
        savings_3m_delta = round(float(clean_p.iloc[-1]) - float(clean_p.iloc[-4]), 2)

    # Dissaving (-delta PSAVERT) boosts corporate profits when PCE > Wage income
    consumer_dissaving_impulse = round((-savings_3m_delta * 1.1) + (pce_yoy - inc_yoy) * 0.45, 2)
    ip_investment_yoy = _series_yoy(m.get("Y001RC1Q027SBEA"), 4, 4.5)
    cp_yoy = _series_yoy(m.get("CP"), 4, 3.2)

    mts_s = m.get("MTS_NET_OUTLAYS")
    fiscal_impulse_yoy = 0.0
    if mts_s is not None and len(mts_s.dropna()) >= 24:
        clean_m = mts_s.dropna()
        curr_12m = float(clean_m.iloc[-12:].sum())
        prev_12m = float(clean_m.iloc[-24:-12].sum())
        if abs(prev_12m) > 1e-6:
            fiscal_impulse_yoy = round(((curr_12m - prev_12m) / abs(prev_12m)) * 100.0, 2)
    elif mts_s is not None and len(mts_s.dropna()) >= 13:
        fiscal_impulse_yoy = _series_yoy(mts_s, 12, 0.0)

    ce16ov_6m_ann = _series_ann_return(m.get("CE16OV"), 6, 12, 1.0)

    # Composite normalized impulse score
    impulse_score = round(
        0.35 * consumer_dissaving_impulse
        + 0.30 * (ip_investment_yoy / 5.0)
        + 0.20 * float(np.clip(fiscal_impulse_yoy / 12.0, -1.5, 1.5))
        + 0.15 * float(np.clip(cp_yoy / 8.0, -1.5, 1.5)),
        2,
    )

    if impulse_score >= 0.30:
        state = "EXPANDING"
    elif impulse_score <= -0.30:
        state = "CONTRACTING"
    else:
        state = "NEUTRAL"

    loop_risk = bool(impulse_score <= -0.25 and ce16ov_6m_ann <= 0.30)

    if loop_risk:
        desc = "PROFIT_TO_LABOR_LOOP_RISK: Falling household dissaving/profit impulse alongside stalling CE16OV employment."
    elif state == "EXPANDING":
        desc = "Household dissaving, IP investment & fiscal flows support expanding corporate profit margins."
    elif state == "CONTRACTING":
        desc = "Profit impulse softening as savings normalize and capex/fiscal impulses decelerate."
    else:
        desc = "Balanced Kalecki-Levy profit flow across household outlays, IP capex, and fiscal outlays."

    return {
        "impulse_score": impulse_score,
        "state": state,
        "profit_to_labor_loop_risk": loop_risk,
        "risk_flag": "PROFIT_TO_LABOR_LOOP_RISK" if loop_risk else "NONE",
        "consumer_dissaving_impulse": consumer_dissaving_impulse,
        "ip_investment_yoy": ip_investment_yoy,
        "fiscal_deficit_impulse_yoy": fiscal_impulse_yoy,
        "corporate_profits_cp_yoy": cp_yoy,
        "savings_rate_level": round(savings_rate, 2),
        "savings_rate_3m_delta": savings_3m_delta,
        "ce16ov_6m_ann_pct": round(ce16ov_6m_ann, 2),
        "description": desc,
    }


def compute_output_labor_divergence(
    macro_map: Optional[Dict[str, pd.Series]] = None,
    real_gdp_yoy: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Compares Real Output (`GDPC1` / `PCEC96` YoY) against Household Survey Employment
    (`CE16OV` 6M annualized) and Labor Force Participation (`CIVPART` 6M delta).
    """
    m = macro_map if macro_map is not None else _load_macro_series_map(force_network=False)

    gdpc1_yoy = _series_yoy(m.get("GDPC1"), 4, _safe_float(real_gdp_yoy, 2.2))
    pce_yoy = _series_yoy(m.get("PCEC96"), 12, gdpc1_yoy)
    output_yoy = round(0.55 * gdpc1_yoy + 0.45 * pce_yoy, 2) if real_gdp_yoy is None else round(0.5 * float(real_gdp_yoy) + 0.5 * pce_yoy, 2)

    ce16ov_6m_ann = _series_ann_return(m.get("CE16OV"), 6, 12, 1.0)
    ce16ov_yoy = _series_yoy(m.get("CE16OV"), 12, ce16ov_6m_ann)

    civ_s = m.get("CIVPART")
    civpart_level = round(_series_latest(civ_s, 62.6), 2)
    civpart_6m_delta = 0.0
    if civ_s is not None and len(civ_s.dropna()) >= 7:
        clean_c = civ_s.dropna()
        civpart_6m_delta = round(float(clean_c.iloc[-1]) - float(clean_c.iloc[-7]), 2)

    diverging = bool(
        output_yoy > 2.0 and (ce16ov_6m_ann <= 0.25 or (ce16ov_6m_ann <= 0.60 and civpart_6m_delta <= -0.15))
    )

    return {
        "status": "OUTPUT_LABOR_DIVERGENCE" if diverging else "ALIGNED",
        "diverging": diverging,
        "output_yoy_pct": output_yoy,
        "pce_yoy_pct": pce_yoy,
        "ce16ov_6m_ann_pct": ce16ov_6m_ann,
        "ce16ov_yoy_pct": ce16ov_yoy,
        "civpart_level": civpart_level,
        "civpart_6m_delta": civpart_6m_delta,
        "description": (
            f"Real output holds at {output_yoy:+.1f}% YoY while CE16OV household jobs stall at {ce16ov_6m_ann:+.2f}% ann (CIVPART Δ {civpart_6m_delta:+.2f}pp)."
            if diverging
            else f"Real output ({output_yoy:+.1f}% YoY) and household employment ({ce16ov_6m_ann:+.2f}% 6M ann) remain broadly aligned."
        ),
    }


def compute_derisking_bubble_signal(
    closes_df: pd.DataFrame,
    fcti: Dict[str, Any],
    sector_scores: List[Dict[str, Any]],
    growth_nowcast: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Triggers `SYSTEMATIC_DERISK_WARNING` when:
      (SPY 21d/63d price velocity > +2.0 sigma above macro reality AND narrow tech leadership
       with >= 60% of sectors showing degrading Expected Sharpe)
      OR (FCTI enters TIGHTENING while SPY trades within 3% of 252d highs).
    """
    spy_s = closes_df["SPY"].dropna() if (not closes_df.empty and "SPY" in closes_df.columns) else pd.Series(dtype=float)
    if len(spy_s) >= 65:
        rets = spy_s.pct_change().dropna()
        vol_63 = max(0.08, float(rets.tail(63).std(ddof=1) * math.sqrt(252.0)))
        r_21 = (float(spy_s.iloc[-1]) / float(spy_s.iloc[-22])) - 1.0
        r_63 = (float(spy_s.iloc[-1]) / float(spy_s.iloc[-64])) - 1.0
        vel_z = 0.55 * (r_21 / (vol_63 * math.sqrt(21 / 252))) + 0.45 * (r_63 / (vol_63 * math.sqrt(63 / 252)))
        peak_252 = float(spy_s.tail(252).max())
        spy_pct_from_high = round(((float(spy_s.iloc[-1]) / peak_252) - 1.0) * 100.0, 2) if peak_252 > 0 else -5.0
    else:
        vel_z = 0.0
        spy_pct_from_high = -5.0

    macro_z = _safe_float(growth_nowcast.get("growth_momentum_z"), 0.0)
    price_vs_macro_gap_z = round(vel_z - macro_z, 2)

    # Leadership breadth across 11 GICS sectors
    total_sec = max(1, len(sector_scores))
    degrading = sum(
        1 for sc in sector_scores
        if _safe_float(sc.get("expected_sharpe"), 0.0) <= 0.0 or _safe_float(sc.get("trend_score"), 0.0) < 0.0
    )
    pct_sectors_degrading = round((degrading / total_sec) * 100.0, 1)

    xlk_21 = _etf_period_return(closes_df, "XLK", 21) or 0.0
    qqq_21 = _etf_period_return(closes_df, "QQQ", 21) or xlk_21
    cyc_rets = [r for r in (_etf_period_return(closes_df, tk, 21) for tk in ("XLI", "XLF", "XLB", "XLE")) if r is not None]
    cyc_avg_21 = float(np.mean(cyc_rets)) if cyc_rets else 0.0
    narrow_tech_outperf_pct = round(((0.5 * xlk_21 + 0.5 * qqq_21) - cyc_avg_21), 2)

    liq_state = str(fcti.get("liquidity_state", "NEUTRAL"))
    near_highs_tightening = (liq_state == "TIGHTENING" and spy_pct_from_high >= -3.0)
    bubble_narrow_breadth = (
        price_vs_macro_gap_z > 2.0 and pct_sectors_degrading >= 60.0 and narrow_tech_outperf_pct > 2.0
    )
    triggered = bool(near_highs_tightening or bubble_narrow_breadth)

    if near_highs_tightening and bubble_narrow_breadth:
        trigger_reason = "FCTI Tightening near SPY highs + >2σ Lopsided Narrow Breadth"
        recommended_spy_hedge_pct = -35.0
    elif near_highs_tightening:
        trigger_reason = f"Daily FCTI TIGHTENING while SPY sits {spy_pct_from_high:+.1f}% from 52W highs"
        recommended_spy_hedge_pct = -25.0
    elif bubble_narrow_breadth:
        trigger_reason = f"Price velocity +{price_vs_macro_gap_z:.2f}σ above macro with {pct_sectors_degrading:.0f}% sectors degrading"
        recommended_spy_hedge_pct = -30.0
    else:
        trigger_reason = "Market velocity & sector breadth consistent with macro liquidity"
        recommended_spy_hedge_pct = 0.0

    return {
        "status": "SYSTEMATIC_DERISK_WARNING" if triggered else "NORMAL_RISK_BUDGET",
        "triggered": triggered,
        "price_vs_macro_gap_z": price_vs_macro_gap_z,
        "pct_sectors_degrading": pct_sectors_degrading,
        "narrow_tech_outperf_pct": narrow_tech_outperf_pct,
        "spy_pct_from_high": spy_pct_from_high,
        "liquidity_state": liq_state,
        "recommended_spy_hedge_pct": recommended_spy_hedge_pct,
        "trigger_reason": trigger_reason,
    }


# ==============================================================================
# Hard 15% Max-Drawdown Risk Budget Scaler & Portfolio Construction
# ==============================================================================

def scale_to_drawdown_budget(
    raw_risky_weights: Dict[str, float],
    returns_df: pd.DataFrame,
    target_ann_vol_pct: float = 10.0,
    max_dd_pct: float = 15.0,
) -> Tuple[Dict[str, float], Dict[str, Any]]:
    """
    Scales risky asset weights so ex-ante annualized volatility `sqrt(w^T Sigma w)`
    stays <= 10.0% (targeting <= 15% max drawdown). Parks residual capital in SHY.
    All weights are returned in percentage points summing to 100.0%.
    """
    risky_tickers = [t for t in raw_risky_weights.keys() if t != "SHY"]
    w_vec = np.array([max(0.0, float(raw_risky_weights.get(t, 0.0))) / 100.0 for t in risky_tickers], dtype=float)

    # Cap total risky weight at 100% before covariance check
    total_risky = float(w_vec.sum())
    if total_risky > 1.0:
        w_vec = w_vec / total_risky

    avail_cols = [t for t in risky_tickers if t in returns_df.columns] if not returns_df.empty else []
    if len(avail_cols) == len(risky_tickers) and len(returns_df) >= 30:
        cov_ann = returns_df[risky_tickers].tail(63).cov().fillna(0.0).values * 252.0
    else:
        # Conservative diagonal fallback using 16% stocks, 14% duration, 15% commodities
        diag_vols = np.array([0.16 if t == "SPY" else 0.14 if t in ("TLT", "IEF") else 0.15 for t in risky_tickers])
        cov_ann = np.diag(diag_vols ** 2)

    ex_ante_vol = float(np.sqrt(max(0.0, float(w_vec @ cov_ann @ w_vec)))) * 100.0
    target_vol_cap = min(target_ann_vol_pct, max_dd_pct / 1.5)

    scale_factor = 1.0
    if ex_ante_vol > target_vol_cap and ex_ante_vol > 1e-6:
        scale_factor = target_vol_cap / ex_ante_vol
        w_vec = w_vec * scale_factor
        ex_ante_vol = float(np.sqrt(max(0.0, float(w_vec @ cov_ann @ w_vec)))) * 100.0

    scaled_pct: Dict[str, float] = {}
    for t, w in zip(risky_tickers, w_vec):
        scaled_pct[t] = round(float(w) * 100.0, 1)

    risky_sum = round(sum(scaled_pct.values()), 1)
    if risky_sum > 100.0:
        over = risky_sum - 100.0
        max_t = max(risky_tickers, key=lambda k: scaled_pct[k])
        scaled_pct[max_t] = round(max(0.0, scaled_pct[max_t] - over), 1)
        risky_sum = round(sum(scaled_pct.values()), 1)

    shy_pct = round(max(0.0, 100.0 - risky_sum), 1)
    scaled_pct["SHY"] = shy_pct

    # Exact rounding sum fix
    tot_all = round(sum(scaled_pct.values()), 1)
    if abs(100.0 - tot_all) > 0:
        scaled_pct["SHY"] = round(max(0.0, scaled_pct["SHY"] + (100.0 - tot_all)), 1)

    ex_ante_vol_rounded = round(min(target_ann_vol_pct, ex_ante_vol), 2)
    expected_dd = round(min(max_dd_pct, ex_ante_vol_rounded * 1.5), 2)

    risk_budget = {
        "target_vol_cap_pct": round(target_ann_vol_pct, 1),
        "max_drawdown_cap_pct": round(max_dd_pct, 1),
        "ex_ante_vol_pct": ex_ante_vol_rounded,
        "expected_drawdown_pct": expected_dd,
        "risk_budget_scale_factor": round(scale_factor, 3),
        "cash_buffer_pct": scaled_pct["SHY"],
        "risk_multipliers": [
            {
                "label": "0.5x Conservative",
                "multiplier": 0.5,
                "max_dd_pct": round(max_dd_pct * 0.5, 1),
                "projected_dd_pct": round(expected_dd * 0.5, 2),
                "projected_vol_pct": round(ex_ante_vol_rounded * 0.5, 2),
            },
            {
                "label": "1.0x Base",
                "multiplier": 1.0,
                "max_dd_pct": round(max_dd_pct, 1),
                "projected_dd_pct": expected_dd,
                "projected_vol_pct": ex_ante_vol_rounded,
            },
            {
                "label": "2.0x Aggressive",
                "multiplier": 2.0,
                "max_dd_pct": round(max_dd_pct * 2.0, 1),
                "projected_dd_pct": round(expected_dd * 2.0, 2),
                "projected_vol_pct": round(ex_ante_vol_rounded * 2.0, 2),
            },
        ],
    }
    return scaled_pct, risk_budget


# ==============================================================================
# Master Engine Class
# ==============================================================================

class PrometheusSystematicEngine:
    """Cohesive Prometheus Macro Systematic Engine backed by RAM + Compressed Postgres."""

    @classmethod
    def build_full_payload(
        cls,
        force_refresh: bool = False,
        force_network: bool = False,
        growth_nowcast: Optional[Dict[str, Any]] = None,
        inflation_nowcast: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        now = time.time()
        if not force_refresh:
            with _MEM_LOCK:
                if _MEM_CACHE["payload"] and (now - _MEM_CACHE["timestamp"]) < _MEM_CACHE["ttl_sec"]:
                    cached = dict(_MEM_CACHE["payload"])
                    cached["_cache_tier"] = "memory"
                    return _sanitize_floats(cached)
            try:
                db_cached = StockCompressedStore.get_macro_liquidity_payload(
                    _PROMETHEUS_CACHE_KEY, max_age_seconds=86400
                )
                if db_cached and db_cached.get("fcti") and db_cached.get("core_4_etf_portfolio"):
                    with _MEM_LOCK:
                        _MEM_CACHE["payload"] = db_cached
                        _MEM_CACHE["timestamp"] = now
                    res = dict(db_cached)
                    res["_cache_tier"] = "database"
                    return _sanitize_floats(res)
            except Exception as e:
                logger.debug(f"[PrometheusEngine] DB cache read notice: {e}")

        # Single batched DB load for all required FRED/Treasury/Vol/ETF caches
        macro_map = _load_macro_series_map(PROMETHEUS_FRED_SERIES, limit_per_series=400, force_network=force_network)
        vol_df = _load_vol_history_df(limit=360)
        closes_df = _load_etf_closes(macro_map=macro_map, vol_df=vol_df)

        # Build compact scalar series_map for compute_growth_nowcast / compute_inflation_nowcast (avoids redundant HTTP calls)
        scalar_macro: Dict[str, float] = {}
        for s_id, ser in macro_map.items():
            if ser is not None and not ser.dropna().empty:
                per = 52 if s_id == "ICSA" else (4 if s_id in ("GDPC1", "CP", "Y001RC1Q027SBEA") else (252 if s_id in ("DCOILBRENTEU", "SOFR", "DGS2", "DGS10", "DFII10") else 12))
                if s_id in ("CORESTICKM159SFRBATL", "PSAVERT"):
                    scalar_macro[s_id] = _series_latest(ser, 3.0)
                else:
                    scalar_macro[s_id] = _series_yoy(ser, per, 2.0)
                if s_id == "CES2023610001":
                    scalar_macro["CES2023610001_VAL"] = _series_latest(ser, 940.0)

        g_nowcast = growth_nowcast if growth_nowcast is not None else compute_growth_nowcast(scalar_macro or None)
        i_nowcast = inflation_nowcast if inflation_nowcast is not None else compute_inflation_nowcast(scalar_macro or None)

        fcti = compute_daily_fcti(macro_map, vol_df)
        regime_8 = compute_8_regime_probabilities(g_nowcast, i_nowcast, fcti, closes_df)
        treasury_overlay = compute_treasury_policy_overlay(i_nowcast, fcti, macro_map)
        crisis_sleeve = compute_crisis_protection_sleeve(closes_df, fcti, vol_df, macro_map, regime_8)
        kalecki = compute_kalecki_profit_impulse(macro_map)
        output_labor = compute_output_labor_divergence(macro_map, g_nowcast.get("real_gdp_yoy"))

        # 11-Sector Alpha Sleeve Scoring
        sector_scores: List[Dict[str, Any]] = [
            score_asset_carry_trend_reversion(tk, "Equity Sector", closes_df, macro_map, regime_8)
            for tk in PROMETHEUS_SECTOR_ETFS
        ]
        sector_scores.sort(key=lambda x: x["expected_sharpe"], reverse=True)

        derisk_signal = compute_derisking_bubble_signal(closes_df, fcti, sector_scores, g_nowcast)

        # Core 4-ETF Macro Portfolio candidates (Treasury duration selected by Policy-Cycle Overlay)
        bond_tk = treasury_overlay["recommended_duration_etf"]
        if bond_tk == "SHY":
            bond_tk = "IEF"  # Keep IEF row visible in 4-ETF table while SHY absorbs cash when cuts are priced
        comm_tk = "GLD" if (
            score_asset_carry_trend_reversion("GLD", "Commodities", closes_df, macro_map, regime_8)["expected_sharpe"]
            >= score_asset_carry_trend_reversion("PDBC", "Commodities", closes_df, macro_map, regime_8)["expected_sharpe"]
        ) else "PDBC"

        core_candidates = [
            ("SPY", "Equities"),
            (bond_tk, "Bonds"),
            (comm_tk, "Commodities"),
            ("SHY", "Cash"),
        ]
        core_scored = {
            tk: score_asset_carry_trend_reversion(tk, ac, closes_df, macro_map, regime_8)
            for tk, ac in core_candidates
        }

        # Inverse-vol * Expected Sharpe sizing
        raw_weights: Dict[str, float] = {}
        k_budget = 16.0  # converts E[SR] / vol -> % allocation before 10% vol budget clipping
        tight_cap = 0.55 if (regime_8["tightening_override_active"] or derisk_signal["triggered"]) else 1.0

        for tk, sc in core_scored.items():
            if tk == "SHY":
                continue
            esr = max(0.0, sc["expected_sharpe"])
            vol_dec = max(0.06, sc["vol_21d_ann_pct"] / 100.0)
            w_raw = float(np.clip((esr / vol_dec) * k_budget * tight_cap, 0.0, 55.0))
            if tk == bond_tk and treasury_overlay["signal"] == "HOLD_TBILLS_CUTS_PRICED":
                w_raw = min(w_raw, 5.0)
            elif tk == bond_tk and treasury_overlay["signal"] == "ADD_DURATION_CUTS_UNDERPRICED":
                w_raw = max(w_raw, 25.0 * tight_cap)
            if tk == "SPY" and derisk_signal["triggered"]:
                w_raw = min(w_raw, 15.0)
            raw_weights[tk] = w_raw

        # Daily returns frame for ex-ante covariance scaling
        ret_cols = {}
        for tk in [c[0] for c in core_candidates]:
            if not closes_df.empty and tk in closes_df.columns:
                r = closes_df[tk].dropna().pct_change().dropna()
                if not r.empty:
                    ret_cols[tk] = r
        returns_df = pd.DataFrame(ret_cols).dropna() if ret_cols else pd.DataFrame()

        scaled_weights, risk_budget = scale_to_drawdown_budget(
            raw_weights, returns_df, target_ann_vol_pct=10.0, max_dd_pct=15.0
        )

        core_rows = []
        for tk, ac in core_candidates:
            sc = core_scored[tk]
            core_rows.append({
                **sc,
                "target_weight_pct": scaled_weights.get(tk, 0.0),
                "is_cash_residual": tk == "SHY",
            })

        # 11-Sector Alpha Sleeve + Short SPY Hedge weights
        pos_sectors = [sc for sc in sector_scores if sc["expected_sharpe"] > 0.0][:6]
        sec_inv_vols = {
            sc["ticker"]: max(0.0, sc["expected_sharpe"]) / max(0.08, sc["vol_21d_ann_pct"] / 100.0)
            for sc in pos_sectors
        }
        tot_sec_iv = sum(sec_inv_vols.values()) or 1.0
        gross_sector_budget = 45.0 if derisk_signal["triggered"] else (55.0 if regime_8["tightening_override_active"] else 75.0)
        long_sector_allocs = []
        for sc in sector_scores:
            tk = sc["ticker"]
            w_sec = round((sec_inv_vols.get(tk, 0.0) / tot_sec_iv) * gross_sector_budget, 1) if tk in sec_inv_vols else 0.0
            long_sector_allocs.append({
                "ticker": tk,
                "weight_pct": w_sec,
                "expected_sharpe": sc["expected_sharpe"],
                "carry_score": sc["carry_score"],
                "trend_score": sc["trend_score"],
                "reversion_score": sc["reversion_score"],
                "stance": "LONG" if w_sec > 0 else "FLAT",
            })

        long_eq_gross = round(scaled_weights.get("SPY", 0.0) + sum(x["weight_pct"] for x in long_sector_allocs) * 0.5, 1)
        spy_hedge_pct = float(derisk_signal["recommended_spy_hedge_pct"])
        net_equity_beta = round(max(-0.35, min(1.25, (long_eq_gross + spy_hedge_pct) / 100.0)), 2)

        compact_signals = {
            "fcti_z": fcti["fcti_z"],
            "fcti_20d_trend": fcti["fcti_20d_trend"],
            "liquidity_state": fcti["liquidity_state"],
            "dominant_8_regime": regime_8["dominant_8_regime"],
            "compressed_5_regime": regime_8["dominant_5_regime"],
            "tightening_override_active": regime_8["tightening_override_active"],
            "regime_gap_status": regime_8["regime_gap_status"],
            "kalecki_profit_impulse": kalecki["state"],
            "kalecki_impulse_score": kalecki["impulse_score"],
            "profit_to_labor_loop_risk": kalecki["profit_to_labor_loop_risk"],
            "output_labor_divergence": output_labor["status"],
            "output_labor_diverging": output_labor["diverging"],
            "treasury_overlay_signal": treasury_overlay["signal"],
            "treasury_overlay_label": treasury_overlay["verdict_label"],
            "derisk_bubble_status": derisk_signal["status"],
            "derisk_triggered": derisk_signal["triggered"],
            "net_equity_beta": net_equity_beta,
            "spy_hedge_pct": spy_hedge_pct,
            "cash_buffer_pct": scaled_weights.get("SHY", 0.0),
            "expected_drawdown_pct": risk_budget["expected_drawdown_pct"],
            "crisis_sleeve_weight_pct": crisis_sleeve["total_sleeve_weight_pct"],
        }

        payload = {
            "status": "ok",
            "as_of_utc": datetime.now(timezone.utc).isoformat(),
            "fcti": fcti,
            "regime_matrix_8": regime_8,
            "core_4_etf_portfolio": {
                "selected_bond_ticker": bond_tk,
                "selected_commodity_ticker": comm_tk,
                "weights_pct": scaled_weights,
                "assets": core_rows,
            },
            "sector_alpha_sleeve": {
                "gross_long_sectors_pct": round(sum(x["weight_pct"] for x in long_sector_allocs), 1),
                "spy_beta_hedge_pct": spy_hedge_pct,
                "net_equity_beta": net_equity_beta,
                "sectors": long_sector_allocs,
            },
            "treasury_overlay": treasury_overlay,
            "crisis_protection_sleeve": crisis_sleeve,
            "kalecki_profit_impulse": kalecki,
            "output_labor_divergence": output_labor,
            "derisk_bubble_signal": derisk_signal,
            "portfolio_risk_budget": risk_budget,
            "prometheus_signals": compact_signals,
            "_cache_tier": "live_computed",
        }
        sanitized = _sanitize_floats(payload)

        with _MEM_LOCK:
            _MEM_CACHE["payload"] = sanitized
            _MEM_CACHE["timestamp"] = time.time()

        try:
            StockCompressedStore.save_macro_liquidity_payload(_PROMETHEUS_CACHE_KEY, sanitized)
        except Exception as e:
            logger.debug(f"[PrometheusEngine] DB cache write notice: {e}")

        return sanitized

    @classmethod
    def get_summary_for_global_state(cls) -> Dict[str, Any]:
        """Reads compact `prometheus_signals` block (<5ms on L1/DB hit, off-network)."""
        try:
            payload = cls.build_full_payload(force_refresh=False, force_network=False)
            sig = payload.get("prometheus_signals")
            if isinstance(sig, dict) and sig:
                return sig
        except Exception as e:
            logger.debug(f"[PrometheusEngine] Global state summary notice: {e}")
        return {
            "fcti_z": 0.0,
            "fcti_20d_trend": 0.0,
            "liquidity_state": "NEUTRAL",
            "dominant_8_regime": "G+ I+ L_EASE (Reflation Easing)",
            "compressed_5_regime": "REFLATION_EASING",
            "tightening_override_active": False,
            "regime_gap_status": "ALIGNED",
            "kalecki_profit_impulse": "NEUTRAL",
            "kalecki_impulse_score": 0.0,
            "profit_to_labor_loop_risk": False,
            "output_labor_divergence": "ALIGNED",
            "output_labor_diverging": False,
            "treasury_overlay_signal": "HOLD_TBILLS_CUTS_PRICED",
            "treasury_overlay_label": "Hold T-Bills — Cuts Already Priced",
            "derisk_bubble_status": "NORMAL_RISK_BUDGET",
            "derisk_triggered": False,
            "net_equity_beta": 0.45,
            "spy_hedge_pct": 0.0,
            "cash_buffer_pct": 40.0,
            "expected_drawdown_pct": 8.5,
            "crisis_sleeve_weight_pct": 6.0,
        }
