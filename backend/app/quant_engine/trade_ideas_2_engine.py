"""
backend/app/quant_engine/trade_ideas_2_engine.py
================================================
Trade Ideas 2.0 Autonomous Multi-Horizon Discovery Engine (`/trade-ideas-2`).

Short-Horizon (1-3+ Months):
  - S1: Coiled Spring Stage-1 Consolidation Breakout
  - S2: CFTC COT Commercial Extreme + 4W Unwind Trigger (Disagg + TFF, 156w)
  - S3: Bubble Climax & Lopsided-Expansion Short Scanner (LPPL + Peak Margin + Put Spreads)
  - S4: "Lazy Prices" 10-Q Diffs & Multi-Tier Supply-Chain Bottleneck Miner

Long-Horizon (6-12+ Months):
  - L1: Capital Cycle 3.0 + No-Dilution + Open-Market Form 4 P Cluster Turnaround
  - L2: 35-Country ETF Mean-Reversion + Commodity Terms-of-Trade + OECD CLI (no price-derived quads)
  - L3: Spin-Off & Index-Deletion Orphan Lifecycle Watchlist (Watch -> Forced Selling -> Flashing Alarm)
  - L4: Commodity & Softs Super-Cycle Base Scanner (26 Commodities/FX)

Centralization & Historical Policy Compliance:
- Hydrates macro context from `GlobalMacroStateManager`.
- Reuses `SingleStockXRayEngine.fetch_sec_edgar_12q_financials`, `VPEngine.fit_lppl_window`,
  `VPEngine.get_oecd_g10_cli`, `iv_greeks_solver`, and `BenchmarkETFCacheManager`.
- Uses append-only incremental OHLCV caching (`ti2_ohlcv_cache_v1`) and persists
  master output under `trade_ideas_2_master_v1` via ZLIB `StockCompressedStore`.
"""

import asyncio
import logging
import math
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

import numpy as np
import pandas as pd
import yfinance as yf

try:
    from app.db import SessionLocal
    from app.db.stock_compressed_store import StockCompressedStore
    from app.ingestion.cftc_sentiment_client import CftcSentimentClient
    from app.ingestion.trade_ideas_2_feeds import (
        fetch_form4_insider_clusters,
        fetch_ism_and_gdelt_bottlenecks,
        fetch_lazy_prices_10q_diffs,
        fetch_spinoff_and_activist_filings,
        get_bea_io_supply_graph,
    )
    from app.models.db_models import MacroSeries, MarketDaily, OptionsMicrostructure
    from app.quant_engine.benchmark_etf_cache import BenchmarkETFCacheManager
    from app.quant_engine.global_macro_state import GlobalMacroStateManager
    from app.quant_engine.iv_greeks_solver import compute_bs_greeks_multi_t
    from app.quant_engine.stock_analyzer import SingleStockXRayEngine
    from app.quant_engine.universe_provider import (
        COMMODITIES_FX_26_UNIVERSE,
        COUNTRY_35_ETF_UNIVERSE,
        UniverseProvider,
    )
    from app.quant_engine.vp_engine import VPEngine
except ImportError:
    from backend.app.db import SessionLocal
    from backend.app.db.stock_compressed_store import StockCompressedStore
    from backend.app.ingestion.cftc_sentiment_client import CftcSentimentClient
    from backend.app.ingestion.trade_ideas_2_feeds import (
        fetch_form4_insider_clusters,
        fetch_ism_and_gdelt_bottlenecks,
        fetch_lazy_prices_10q_diffs,
        fetch_spinoff_and_activist_filings,
        get_bea_io_supply_graph,
    )
    from backend.app.models.db_models import MacroSeries, MarketDaily, OptionsMicrostructure
    from backend.app.quant_engine.benchmark_etf_cache import BenchmarkETFCacheManager
    from backend.app.quant_engine.global_macro_state import GlobalMacroStateManager
    from backend.app.quant_engine.iv_greeks_solver import compute_bs_greeks_multi_t
    from backend.app.quant_engine.stock_analyzer import SingleStockXRayEngine
    from backend.app.quant_engine.universe_provider import (
        COMMODITIES_FX_26_UNIVERSE,
        COUNTRY_35_ETF_UNIVERSE,
        UniverseProvider,
    )
    from backend.app.quant_engine.vp_engine import VPEngine

logger = logging.getLogger("macropulse.trade_ideas_2")

_TI2_MASTER_CACHE_KEY = "trade_ideas_2_master_v1"
_TI2_OHLCV_CACHE_KEY = "ti2_ohlcv_cache_v1"
_MEM_LOCK = threading.Lock()
_MEM_CACHE: Dict[str, Any] = {
    "payload": None,
    "timestamp": 0.0,
    "ttl_sec": 900.0,
}

BOTTLENECK_FRED_META: List[Dict[str, Any]] = [
    {"series_id": "AMTMUO", "label": "Manufacturers' Unfilled Orders (Durable Backlog)", "cluster": "SEMICAP_LITHOGRAPHY_PACKAGING", "unit": "$M", "invert_for_tightness": False},
    {"series_id": "NEWORDER", "label": "Core Capex New Orders (Ex-Aircraft)", "cluster": "POWER_GRID_ELECTRIFICATION", "unit": "$M", "invert_for_tightness": False},
    {"series_id": "PPICRM", "label": "PPI Crude Materials for Further Processing", "cluster": "CRITICAL_METALS_CRUDE_REFINING", "unit": "idx", "invert_for_tightness": False},
    {"series_id": "PPIITM", "label": "PPI Intermediate Demand Processed Goods", "cluster": "CRITICAL_METALS_CRUDE_REFINING", "unit": "idx", "invert_for_tightness": False},
    {"series_id": "TLMFGCONS", "label": "Total Private Manufacturing Construction Spending", "cluster": "INDUSTRIAL_RESHORING_FAB", "unit": "$M", "invert_for_tightness": False},
    {"series_id": "TLPWRCONS", "label": "Total Power & Electric Grid Construction Spending", "cluster": "POWER_GRID_ELECTRIFICATION", "unit": "$M", "invert_for_tightness": False},
    {"series_id": "CAPUTLG335S", "label": "Capacity Utilization: Electrical Equipment & Switchgear", "cluster": "NUCLEAR_BASELOAD_THERMAL_COOLING", "unit": "%", "invert_for_tightness": False},
    {"series_id": "MNFCTRIRSA", "label": "Manufacturers' Inventories-to-Sales Ratio (Bullwhip)", "cluster": "INDUSTRIAL_RESHORING_FAB", "unit": "ratio", "invert_for_tightness": True},
    {"series_id": "PCU4831114831115", "label": "PPI Deep Sea Container Freight Rates", "cluster": "MARITIME_FREIGHT_CHOKEPOINTS", "unit": "idx", "invert_for_tightness": False},
    {"series_id": "PCU484121484121", "label": "PPI General Freight Long-Distance Truckload", "cluster": "MARITIME_FREIGHT_CHOKEPOINTS", "unit": "idx", "invert_for_tightness": False},
    {"series_id": "ADXDNO", "label": "Defense Capital Goods New Orders", "cluster": "DEFENSE_AEROSPACE_PROPULSION", "unit": "$M", "invert_for_tightness": False},
    {"series_id": "IPG3344S", "label": "Industrial Production: Semiconductors & Components", "cluster": "OPTICAL_INTERCONNECT_EDGE_POWER", "unit": "idx", "invert_for_tightness": False},
]


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return default
        return f
    except (TypeError, ValueError):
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
    if isinstance(obj, (bool, np.bool_)):
        return bool(obj)
    if isinstance(obj, (int, np.integer)):
        return int(obj)
    return obj


def _compute_rsi(series: pd.Series, period: int = 14) -> float:
    s = series.dropna().astype(float)
    if len(s) < period + 2:
        return 50.0
    delta = s.diff()
    gain = delta.clip(lower=0.0).rolling(window=period, min_periods=period).mean()
    loss = (-delta.clip(upper=0.0)).rolling(window=period, min_periods=period).mean()
    rs = gain / loss.replace(0.0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    val = rsi.iloc[-1]
    return round(float(val), 1) if pd.notnull(val) else 50.0


def _weekly_macd_state(close_s: pd.Series) -> Tuple[float, float, bool, bool]:
    """Returns (macd_val, signal_val, bullish_turn, bearish_non_confirmation)."""
    s = close_s.dropna().astype(float)
    if len(s) < 60:
        return 0.0, 0.0, False, False
    # Weekly approximation every 5 trading sessions if datetime index isn't resample-friendly
    if isinstance(s.index, pd.DatetimeIndex):
        w = s.resample("W-FRI").last().dropna()
    else:
        w = s.iloc[::5]
    if len(w) < 18:
        w = s.iloc[::5]
    if len(w) < 12:
        return 0.0, 0.0, False, False
    ema12 = w.ewm(span=12, adjust=False).mean()
    ema26 = w.ewm(span=26, adjust=False).mean()
    macd = ema12 - ema26
    sig = macd.ewm(span=9, adjust=False).mean()
    curr_m = float(macd.iloc[-1])
    prev_m = float(macd.iloc[-2])
    curr_s = float(sig.iloc[-1])
    bullish_turn = bool((curr_m > prev_m and curr_m > curr_s - 0.15 * abs(curr_s)) or (curr_m > curr_s and prev_m <= float(sig.iloc[-2])))
    # Bearish non-confirmation: price at high over last 8 bars while weekly MACD falling
    price_high_near = float(w.iloc[-1]) >= float(w.tail(12).max()) * 0.97
    bearish_div = bool(price_high_near and curr_m < float(macd.tail(8).max()) * 0.90 and curr_m < prev_m)
    return round(curr_m, 3), round(curr_s, 3), bullish_turn, bearish_div


# ==============================================================================
# Incremental Append-Only OHLCV & DB Loaders (Historical Policy Compliant)
# ==============================================================================

def _load_bottleneck_fred_from_db(
    limit_per_series: int = 36,
    allow_hydrate_missing: bool = False,
) -> Dict[str, Dict[str, Any]]:
    """
    Hydrates all 12 FRED physical/freight/capacity/bullwhip series from `macro_series` DB.
    When `allow_hydrate_missing=True`, ONLY ingests series IDs missing from DB via FredClient
    (obeying historical policy & never re-fetching existing series).
    """
    s_ids = [str(m["series_id"]) for m in BOTTLENECK_FRED_META]
    grouped: Dict[str, List[Tuple[Any, float]]] = {}

    def _query_db() -> Dict[str, List[Tuple[Any, float]]]:
        res_map: Dict[str, List[Tuple[Any, float]]] = {}
        try:
            with SessionLocal() as db:
                rows = (
                    db.query(MacroSeries.series_id, MacroSeries.date, MacroSeries.value)
                    .filter(MacroSeries.series_id.in_(s_ids))
                    .order_by(MacroSeries.series_id.asc(), MacroSeries.date.asc())
                    .all()
                )
            for sid, dt, val in rows:
                if val is not None and dt is not None:
                    res_map.setdefault(str(sid).upper(), []).append((dt, float(val)))
        except Exception as e:
            logger.debug(f"[TradeIdeas2] FRED bottleneck DB read notice: {e}")
        return res_map

    grouped = _query_db()
    if allow_hydrate_missing:
        missing_ids = [sid for sid in s_ids if not grouped.get(sid)]
        if missing_ids:
            try:
                try:
                    from app.ingestion.fred_client import FredClient
                except ImportError:
                    from backend.app.ingestion.fred_client import FredClient
                fc = FredClient()
                with SessionLocal() as db:
                    for sid in missing_ids:
                        try:
                            fc.ingest_series(sid, db, limit_records=48, full_historical_resync=False)
                        except Exception as ie:
                            logger.debug(f"[TradeIdeas2] Missing FRED hydrate notice ({sid}): {ie}")
                grouped = _query_db()
            except Exception as e:
                logger.debug(f"[TradeIdeas2] Missing FRED batch hydrate notice: {e}")

    out: Dict[str, Dict[str, Any]] = {}
    for meta in BOTTLENECK_FRED_META:
        sid = str(meta["series_id"])
        invert = bool(meta.get("invert_for_tightness", False))
        unit = str(meta.get("unit", "idx"))
        pts = grouped.get(sid, [])[-limit_per_series:]
        yoy_pct = 0.0
        ann_3m_pct = 0.0
        latest_val = 0.0
        latest_dt = None
        if pts:
            latest_dt = str(pts[-1][0])[:10]
            latest_val = round(pts[-1][1], 2)
            if len(pts) >= 13 and abs(pts[-13][1]) > 1e-6:
                yoy_pct = round(((pts[-1][1] / pts[-13][1]) - 1.0) * 100.0, 2)
            if len(pts) >= 4 and pts[-4][1] > 0 and pts[-1][1] > 0:
                ann_3m_pct = round((((pts[-1][1] / pts[-4][1]) ** 4.0) - 1.0) * 100.0, 2)

        if invert:
            tightening = bool(yoy_pct <= -1.0 or ann_3m_pct <= -1.5)
            signal = "BULLWHIP_TIGHTENING" if tightening else ("BALANCED" if yoy_pct <= 1.5 else "DESTOCKING_SLACK")
        else:
            cap_ceiling = bool(unit == "%" and latest_val >= 80.0)
            tightening = bool(yoy_pct >= 3.0 or ann_3m_pct >= 4.0 or cap_ceiling)
            if cap_ceiling and yoy_pct < 3.0:
                signal = "CAPACITY_CEILING"
            else:
                signal = "BOTTLENECK_ACCELERATING" if tightening else ("STABLE" if yoy_pct >= 0 else "EASING")

        out[sid] = {
            "series_id": sid,
            "label": meta["label"],
            "cluster": meta["cluster"],
            "unit": unit,
            "invert_for_tightness": invert,
            "latest_date": latest_dt,
            "latest_value": latest_val,
            "yoy_pct": yoy_pct,
            "ann_3m_pct": ann_3m_pct,
            "is_tightening": tightening,
            "signal": signal,
        }
    return out


def _deserialize_ohlcv_bundle(raw_bundle: Optional[Dict[str, Any]]) -> Tuple[pd.DataFrame, pd.DataFrame]:
    if not isinstance(raw_bundle, dict) or not raw_bundle.get("dates"):
        return pd.DataFrame(), pd.DataFrame()
    idx = pd.to_datetime(raw_bundle["dates"])
    closes = pd.DataFrame(raw_bundle.get("closes") or {}, index=idx).sort_index()
    volumes = pd.DataFrame(raw_bundle.get("volumes") or {}, index=idx).sort_index()
    return closes, volumes


def _serialize_ohlcv_bundle(closes: pd.DataFrame, volumes: pd.DataFrame) -> Dict[str, Any]:
    dates = [d.strftime("%Y-%m-%d") for d in closes.index]
    c_map = {
        str(col): [None if pd.isna(v) else round(float(v), 4) for v in closes[col].tolist()]
        for col in closes.columns
    }
    v_map = {
        str(col): [None if pd.isna(v) else round(float(v), 1) for v in volumes[col].tolist()]
        for col in volumes.columns
        if col in volumes
    }
    return {"saved_at_utc": datetime.now(timezone.utc).isoformat(), "dates": dates, "closes": c_map, "volumes": v_map}


def _load_ohlcv_incremental(
    target_tickers: List[str],
    force_network: Optional[bool] = None,
    priority_tickers: Optional[List[str]] = None,
) -> Tuple[pd.DataFrame, pd.DataFrame, Dict[str, Any]]:
    """
    Loads OHLCV via BenchmarkETFCacheManager + `ti2_ohlcv_cache_v1` + MarketDaily DB.
    - When `force_network=False`: DB/RAM only (zero external network calls).
    - When `force_network=True`: downloads trailing 5d for existing cached symbols (append-only)
      and 2y for uncached symbols in 60-ticker chunks (fixing the old alphabetical `[:75]` cutoff).
    - When `force_network is None` (auto-hydrate): automatically downloads missing uncached symbols
      when `ti2_ohlcv_cache_v1` is absent or covers <75% of prioritized/target tickers.
    """
    seen_p: Set[str] = set()
    ordered_targets: List[str] = []
    for t in (priority_tickers or []) + target_tickers:
        ct = str(t or "").strip().upper()
        if ct and len(ct) <= 6 and ct not in seen_p:
            seen_p.add(ct)
            ordered_targets.append(ct)
    # Cap total universe OHLCV downloads to <= 280 prioritized symbols (covers 64 BEA suppliers + countries + commodities + equities)
    ordered_targets = ordered_targets[:280]

    bm_closes = BenchmarkETFCacheManager.get_benchmark_closes()
    bm_closes = bm_closes.copy() if isinstance(bm_closes, pd.DataFrame) else pd.DataFrame()

    raw_bundle = StockCompressedStore.get_macro_liquidity_payload(_TI2_OHLCV_CACHE_KEY, max_age_seconds=14 * 86400)
    cached_c, cached_v = _deserialize_ohlcv_bundle(raw_bundle)

    if cached_c.empty:
        closes = bm_closes
        volumes = pd.DataFrame(index=closes.index)
    elif not bm_closes.empty:
        closes = cached_c.combine_first(bm_closes)
        volumes = cached_v.reindex(closes.index)
    else:
        closes = cached_c
        volumes = cached_v

    # Fill any gaps from MarketDaily SQL table (zero network)
    still_missing = [tk for tk in ordered_targets if tk not in closes.columns or len(closes[tk].dropna()) < 60]
    if still_missing:
        try:
            with SessionLocal() as db:
                rows = (
                    db.query(MarketDaily.ticker, MarketDaily.date, MarketDaily.close, MarketDaily.volume)
                    .filter(MarketDaily.ticker.in_(still_missing[:120]))
                    .order_by(MarketDaily.ticker.asc(), MarketDaily.date.asc())
                    .all()
                )
            by_tk: Dict[str, List[Tuple[pd.Timestamp, float, float]]] = {}
            for tk, dt, cl, vol in rows:
                if dt is not None and cl is not None:
                    by_tk.setdefault(str(tk).upper(), []).append((pd.to_datetime(dt), float(cl), float(vol or 0.0)))
            for tk, pts in by_tk.items():
                if len(pts) >= 40:
                    idx_t = pd.DatetimeIndex([p[0] for p in pts])
                    s_c = pd.Series([p[1] for p in pts], index=idx_t, name=tk)
                    s_v = pd.Series([p[2] for p in pts], index=idx_t, name=tk)
                    closes = closes.combine_first(pd.DataFrame({tk: s_c}))
                    volumes = volumes.combine_first(pd.DataFrame({tk: s_v}))
        except Exception:
            pass

    have_cols = [tk for tk in ordered_targets if tk in closes.columns and len(closes[tk].dropna()) >= 60]
    new_cols = [tk for tk in ordered_targets if tk not in have_cols]

    should_dl = bool(force_network is True) or (
        force_network is None and (cached_c.empty or len(new_cols) > max(10, int(len(ordered_targets) * 0.20)))
    )

    dl_errors: List[str] = []
    if should_dl:
        def _dl_batch(tks: List[str], period: str) -> None:
            nonlocal closes, volumes
            if not tks:
                return
            for i in range(0, len(tks), 60):
                chunk = tks[i : i + 60]
                try:
                    raw = yf.download(
                        chunk,
                        period=period,
                        interval="1d",
                        progress=False,
                        auto_adjust=True,
                        threads=True,
                    )
                    if raw is None or raw.empty:
                        continue
                    c_dl = (
                        raw["Close"]
                        if isinstance(raw.columns, pd.MultiIndex)
                        else (raw[["Close"]].rename(columns={"Close": chunk[0]}) if "Close" in raw else pd.DataFrame())
                    )
                    v_dl = (
                        raw["Volume"]
                        if isinstance(raw.columns, pd.MultiIndex)
                        else (raw[["Volume"]].rename(columns={"Volume": chunk[0]}) if "Volume" in raw else pd.DataFrame())
                    )
                    if not c_dl.empty:
                        c_dl.index = pd.to_datetime(c_dl.index).tz_localize(None)
                        closes = c_dl.combine_first(closes) if closes.empty else closes.combine_first(c_dl)
                        for col in c_dl.columns:
                            if col in closes.columns:
                                tail_vals = c_dl[col].dropna().tail(5)
                                closes.loc[tail_vals.index, col] = tail_vals
                    if not v_dl.empty:
                        v_dl.index = pd.to_datetime(v_dl.index).tz_localize(None)
                        volumes = v_dl.combine_first(volumes) if volumes.empty else volumes.combine_first(v_dl)
                        for col in v_dl.columns:
                            if col in volumes.columns:
                                tail_v = v_dl[col].dropna().tail(5)
                                volumes.loc[tail_v.index, col] = tail_v
                except Exception as e:
                    dl_errors.append(f"yfinance {period}[{i}:{i+len(chunk)}]: {e}")
                    logger.debug(f"[TradeIdeas2] yfinance {period} chunk notice: {e}")

        if new_cols:
            _dl_batch(new_cols, period="2y")
        if force_network is True and have_cols:
            _dl_batch(have_cols, period="5d")

        if not closes.empty:
            closes = closes.sort_index().tail(520)
            volumes = volumes.reindex(closes.index)
            try:
                StockCompressedStore.save_macro_liquidity_payload(
                    _TI2_OHLCV_CACHE_KEY,
                    _serialize_ohlcv_bundle(closes, volumes),
                    skip_if_unchanged_within_sec=3600,
                )
            except Exception as e:
                dl_errors.append(f"ohlcv db save: {e}")

    final_have = [tk for tk in ordered_targets if tk in closes.columns and len(closes[tk].dropna()) >= 60]
    diag = {
        "targets": len(ordered_targets),
        "cached_hit": len(have_cols),
        "downloaded_attempt": len(new_cols) if should_dl else 0,
        "ready_tickers": len(final_have),
        "status": "error" if (dl_errors and len(final_have) < 10) else ("warning" if dl_errors else "ok"),
        "error": "; ".join(dl_errors[:3]) if dl_errors else None,
    }
    return closes, volumes, diag


# ==============================================================================
# Optional Options Overlay & SEC Fundamental Gates (Zero-Drop for Microcaps)
# ==============================================================================

def _get_optional_options_overlay(
    ticker: str,
    spot_price: float,
    force_network: bool = False,
) -> Dict[str, Any]:
    """
    Strictly optional options skew / GEX confirmation booster (+0 to +20 pts).
    Reads DB `options_lab_v6_{tk}` and `options_microstructure` first; optionally
    uses `yfinance` `.option_chain()` + `iv_greeks_solver.compute_bs_greeks_multi_t`.
    Non-optionable microcaps cleanly return `optionable=False, booster_pts=0`.
    """
    try:
        opt_snap = StockCompressedStore.get_macro_liquidity_payload(f"options_lab_v7_{ticker}", max_age_seconds=7 * 86400)
        if opt_snap and isinstance(opt_snap.get("module_1_gex_and_collar"), dict):
            m1 = opt_snap["module_1_gex_and_collar"]
            net_gex = _safe_float(m1.get("net_gex_bn"), 0.0)
            m2 = opt_snap.get("module_2_skew_and_vrp") or {}
            skew_25d = _safe_float(m2.get("skew_25d"), 0.0)
            return {
                "optionable": True,
                "source": "MarketData.app / OptionsLab DB",
                "net_gex_bn": round(net_gex, 3),
                "skew_25d": round(skew_25d, 2),
                "call_dominated": net_gex > 0,
            }
        micro = StockCompressedStore.get_latest_options_microstructure(ticker)
        if isinstance(micro, dict) and micro.get("total_gex") is not None:
            return {
                "optionable": True,
                "source": "OptionsMicrostructure DB",
                "net_gex_bn": round(_safe_float(micro.get("total_gex"), 0.0) / 1000.0, 3),
                "skew_25d": round(_safe_float(micro.get("skew_25d"), 0.0), 2),
                "call_dominated": _safe_float(micro.get("total_gex"), 0.0) > 0,
            }
    except Exception:
        pass

    if force_network and spot_price > 0:
        try:
            tk_obj = yf.Ticker(ticker)
            exps = tk_obj.options
            if exps:
                chain = tk_obj.option_chain(exps[0])
                calls = chain.calls if chain and chain.calls is not None else pd.DataFrame()
                puts = chain.puts if chain and chain.puts is not None else pd.DataFrame()
                if not calls.empty and not puts.empty:
                    exp_dt = pd.to_datetime(exps[0]).date()
                    t_yr = max(1.0 / 365.0, (exp_dt - datetime.now(timezone.utc).date()).days / 365.0)
                    c_oi = calls["openInterest"].fillna(0).astype(float).values
                    p_oi = puts["openInterest"].fillna(0).astype(float).values
                    _, c_gam, _, _ = compute_bs_greeks_multi_t(
                        spot_price,
                        calls["strike"].astype(float).values,
                        np.full(len(calls), t_yr),
                        calls["impliedVolatility"].fillna(0.30).astype(float).values,
                        0.04,
                        np.ones(len(calls), dtype=bool),
                    )
                    _, p_gam, _, _ = compute_bs_greeks_multi_t(
                        spot_price,
                        puts["strike"].astype(float).values,
                        np.full(len(puts), t_yr),
                        puts["impliedVolatility"].fillna(0.30).astype(float).values,
                        0.04,
                        np.zeros(len(puts), dtype=bool),
                    )
                    net_gex = float(np.sum(c_oi * c_gam) - np.sum(p_oi * p_gam)) * (spot_price ** 2) * 100.0 * 0.01 / 1e9
                    c_otm = calls.iloc[(calls["strike"] - (spot_price * 1.05)).abs().argsort()[:1]]
                    p_otm = puts.iloc[(puts["strike"] - (spot_price * 0.95)).abs().argsort()[:1]]
                    skew = (float(p_otm["impliedVolatility"].iloc[0]) - float(c_otm["impliedVolatility"].iloc[0])) * 100.0
                    return {
                        "optionable": True,
                        "source": "yfinance + Black-Scholes IV Solver",
                        "net_gex_bn": round(net_gex, 4),
                        "skew_25d": round(skew, 2),
                        "call_dominated": net_gex >= 0,
                    }
        except Exception:
            pass

    return {"optionable": False, "source": "Non-Optionable / Equity-Only", "net_gex_bn": 0.0, "skew_25d": 0.0, "call_dominated": None}


def _get_sec_fundamental_gates(ticker: str, allow_fetch: bool = False) -> Dict[str, Any]:
    """
    Reuses `SingleStockXRayEngine.fetch_sec_edgar_12q_financials(ticker)` to evaluate
    No-Dilution (YoY Diluted Shares <= 0%), Solvency (OCF > 0 or Cash > Debt),
    Anti-GarbageCo Leverage (Net Debt/EBITDA < 3.5x), and Peak-Margin Ratio (TTM vs 5Y).
    Checks 90d DB cache (`StockCompressedStore.get_12q_walk`) first to avoid rate spikes.
    """
    clean_t = ticker.strip().upper()
    quarters: List[Dict[str, Any]] = []
    try:
        cached = StockCompressedStore.get_12q_walk(clean_t, max_age_days=90)
        if cached and len(cached) >= 4:
            quarters = cached
        elif allow_fetch:
            edgar = SingleStockXRayEngine.fetch_sec_edgar_12q_financials(clean_t)
            quarters = edgar.get("quarters") or []
    except Exception:
        quarters = []

    if len(quarters) < 4:
        return {
            "has_sec_data": False,
            "yoy_diluted_shares_pct": None,
            "no_dilution_pass": True,  # neutral pass when SEC XBRL cache absent
            "solvency_pass": True,
            "net_debt_to_ebitda": 1.2,
            "ttm_net_margin_pct": None,
            "median_5y_net_margin_pct": None,
            "peak_margin_ratio": 1.0,
        }

    # Chronological check: sort oldest -> newest by period_end
    qs = sorted(quarters, key=lambda q: str(q.get("period_end", "")))
    sh_now = _safe_float(qs[-1].get("diluted_shares"), 0.0)
    sh_prev = _safe_float(qs[-5].get("diluted_shares") if len(qs) >= 5 else qs[0].get("diluted_shares"), 0.0)
    yoy_dil_pct = round(((sh_now / sh_prev) - 1.0) * 100.0, 2) if (sh_now > 0 and sh_prev > 0) else 0.0

    ttm_ocf = sum(_safe_float(q.get("ocf"), 0.0) for q in qs[-4:])
    cash = _safe_float(qs[-1].get("cash"), 0.0) + _safe_float(qs[-1].get("short_term_investments"), 0.0)
    tot_debt = _safe_float(qs[-1].get("long_term_debt"), 0.0) + _safe_float(qs[-1].get("short_term_debt"), 0.0)
    net_debt = tot_debt - cash
    ttm_ebit = sum(_safe_float(q.get("operating_income"), 0.0) for q in qs[-4:])
    nd_ebitda = round(net_debt / max(1.0, abs(ttm_ebit * 1.15)), 2) if ttm_ebit > 0 else (0.0 if net_debt <= 0 else 4.5)

    margins = []
    for q in qs:
        rev = _safe_float(q.get("revenue"), 0.0)
        ni = _safe_float(q.get("net_income"), 0.0)
        if rev > 0:
            margins.append((ni / rev) * 100.0)
    ttm_rev = sum(_safe_float(q.get("revenue"), 0.0) for q in qs[-4:])
    ttm_ni = sum(_safe_float(q.get("net_income"), 0.0) for q in qs[-4:])
    ttm_margin = round((ttm_ni / ttm_rev) * 100.0, 2) if ttm_rev > 0 else None
    med_margin = round(float(np.median(margins)), 2) if margins else ttm_margin
    peak_ratio = round(ttm_margin / max(0.5, med_margin), 2) if (ttm_margin is not None and med_margin is not None and med_margin > 0) else 1.0

    return {
        "has_sec_data": True,
        "yoy_diluted_shares_pct": yoy_dil_pct,
        "no_dilution_pass": bool(yoy_dil_pct <= 0.5),
        "solvency_pass": bool(ttm_ocf > 0 or cash > tot_debt),
        "net_debt_to_ebitda": nd_ebitda,
        "ttm_net_margin_pct": ttm_margin,
        "median_5y_net_margin_pct": med_margin,
        "peak_margin_ratio": peak_ratio,
    }


# ==============================================================================
# Unified Scorecard Builder (Exact /trade-ideas Parity + Plain-English Upgrades)
# ==============================================================================

def _build_scorecard(
    ticker: str,
    name: str,
    asset_class: str,
    algo_code: str,
    algo_label: str,
    theme: str,
    order_tier: str,
    close_s: pd.Series,
    spy_s: pd.Series,
    raw_score: float,
    macro_boost: int,
    macro_throttle: float,
    plain_english_summary: str,
    actionable_direction: str,
    invalidation_stop: str,
    vol_s: Optional[pd.Series] = None,
    options_info: Optional[Dict[str, Any]] = None,
    flashing_alarm: Optional[str] = None,
    metric_tags: Optional[List[str]] = None,
    is_short: bool = False,
    extra_fields: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    s = close_s.dropna().astype(float)
    spot = round(float(s.iloc[-1]), 2) if not s.empty else 100.0
    look_s = s.tail(min(len(s), 252))
    hi = float(look_s.max()) if not look_s.empty else spot * 1.1
    lo = float(look_s.min()) if not look_s.empty else spot * 0.9
    range_pct = round(max(0.0, min(100.0, ((spot - lo) / max(1e-6, hi - lo)) * 100.0)), 1)

    rsi_14d = _compute_rsi(s, 14)
    w_s = s.iloc[::5] if len(s) >= 70 else s
    rsi_14w = _compute_rsi(w_s, 14)

    # 14D ATR estimate from close volatility -> scale 1D ATR to 15D horizon by sqrt(15)
    rets = s.pct_change().dropna()
    vol_21 = float(rets.tail(21).std(ddof=1)) if len(rets) >= 10 else 0.018
    atr_14 = max(spot * 0.01, spot * vol_21 * 1.15)
    prob_low = round(max(0.01, spot - 1.96 * atr_14 * math.sqrt(15.0)), 2)
    prob_high = round(spot + 1.96 * atr_14 * math.sqrt(15.0), 2)

    # Relative performance vs SPY percentile (63d ratio rank)
    rel_pct = 50
    if not spy_s.empty and len(s) >= 60:
        al = pd.concat([s.rename("a"), spy_s.rename("b")], axis=1).ffill().dropna().tail(252)
        if len(al) >= 30:
            ratio = al["a"] / al["b"].replace(0.0, np.nan)
            curr_r = float(ratio.iloc[-1])
            rel_pct = int(round((ratio <= curr_r).mean() * 100.0))

    rvol_5d = 1.0
    if vol_s is not None and not vol_s.dropna().empty and len(vol_s.dropna()) >= 25:
        vs = vol_s.dropna().astype(float)
        avg_5 = float(vs.tail(5).mean())
        avg_50 = max(1.0, float(vs.tail(50).mean()))
        rvol_5d = round(avg_5 / avg_50, 2)

    if is_short:
        profit_target = round(max(0.01, spot - (1.5 * atr_14)), 2)
        stop_loss = round(spot + (1.0 * atr_14), 2)
    else:
        profit_target = round(spot + (1.5 * atr_14), 2)
        stop_loss = round(max(0.01, spot - (1.0 * atr_14)), 2)

    final_score = int(round(max(20.0, min(98.0, raw_score + macro_boost))))
    tier = "Tier 1" if final_score >= 70 else "Tier 2"
    bucket = "priority_1_unloved_pivots" if algo_code in ("S1", "S2", "L1", "L2", "L3", "L4") else "played_out_at_highs"

    card = {
        "ticker": f"${ticker}" if not ticker.startswith("$") else ticker,
        "raw_ticker": ticker.replace("$", ""),
        "name": name,
        "asset_class": asset_class,
        "algorithm": algo_code,
        "algorithm_label": algo_label,
        "theme": theme,
        "order": order_tier,
        "bucket": bucket,
        "conviction_tier": tier,
        "outlier_score": final_score,
        "macro_alignment_boost": macro_boost,
        "live_price": spot,
        "range_bar_pct": range_pct,
        "rsi": rsi_14w,
        "rsi_label": "14W RSI",
        "rsi_14d": rsi_14d,
        "rvol_5d": rvol_5d,
        "relative_vs_spy_percentile": rel_pct,
        "prob_low": prob_low,
        "prob_high": prob_high,
        "risk_levels": {"profit_target": profit_target, "stop_loss": stop_loss},
        "plain_english_summary": plain_english_summary,
        "why_this_trade": plain_english_summary,
        "actionable_direction": actionable_direction,
        "invalidation_stop": invalidation_stop,
        "flashing_alarm": flashing_alarm,
        "options_confirmation": options_info or {"optionable": False, "source": "Equity-Only"},
        "metric_tags": metric_tags or ["RVOL"],
        "is_short": is_short,
    }
    if extra_fields:
        card.update(extra_fields)
    return card


# ==============================================================================
# Main Discovery Orchestrator
# ==============================================================================

class TradeIdeas2Engine:
    """Autonomous multi-horizon Trade Ideas 2.0 discovery engine."""

    _BUILD_LOCK = threading.Lock()
    _IS_BUILDING: bool = False
    _BUILD_STARTED_AT: float = 0.0
    _LAST_BUILD_ERROR: Optional[str] = None
    _ACTIVE_TASK: Optional[Any] = None

    @classmethod
    def is_building(cls) -> bool:
        with cls._BUILD_LOCK:
            if cls._IS_BUILDING and (time.time() - cls._BUILD_STARTED_AT) > 240.0:
                # Auto-recover stale lock if a worker died unexpectedly
                cls._IS_BUILDING = False
            return cls._IS_BUILDING

    @classmethod
    def _load_fast_macro_context(cls) -> Optional[Dict[str, Any]]:
        """Reads cached GlobalMacroStateManager from RAM/Postgres only (never triggers synchronous recompute)."""
        try:
            try:
                from app.quant_engine.global_macro_state import (
                    _GLOBAL_STATE_CACHE_KEY,
                    _IN_MEMORY_STATE_CACHE,
                )
            except ImportError:
                from backend.app.quant_engine.global_macro_state import (
                    _GLOBAL_STATE_CACHE_KEY,
                    _IN_MEMORY_STATE_CACHE,
                )

            gms = _IN_MEMORY_STATE_CACHE.get("payload")
            if not (isinstance(gms, dict) and "regime" in gms and "liquidity" in gms):
                gms = StockCompressedStore.get_macro_liquidity_payload(
                    _GLOBAL_STATE_CACHE_KEY, max_age_seconds=30 * 86400
                )
            if isinstance(gms, dict) and "regime" in gms and "liquidity" in gms:
                macro_ctx, _ = cls._build_macro_context(gms)
                return macro_ctx
        except Exception:
            pass
        return None

    @staticmethod
    def _has_feed_errors(payload: Dict[str, Any]) -> bool:
        feeds = ((payload.get("scanner_diagnostics") or {}).get("feeds") or {})
        if not isinstance(feeds, dict):
            return False
        return any(isinstance(v, dict) and v.get("status") == "error" for v in feeds.values())

    @classmethod
    def get_cached_payload(cls, allow_stale: bool = False) -> Optional[Dict[str, Any]]:
        """
        Reads cached Trade Ideas 2 master payload (L1 RAM -> ZLIB Postgres).
        Rejects 0-idea empty snapshots or snapshots with failed critical feeds
        (unless `allow_stale=True`) so transient failures self-heal on next request.
        Always overlays the latest cached `GlobalMacroStateManager` context when present.
        """
        now = time.time()
        with _MEM_LOCK:
            if _MEM_CACHE["payload"] and (allow_stale or (now - _MEM_CACHE["timestamp"]) < _MEM_CACHE["ttl_sec"]):
                mem_hit = _MEM_CACHE["payload"]
                total_cnt = int(((mem_hit.get("counts") or {}).get("total")) or 0)
                if allow_stale or (total_cnt > 0 and "cta_trend_carry" in mem_hit and not cls._has_feed_errors(mem_hit)):
                    hit = dict(mem_hit)
                    live_mc = cls._load_fast_macro_context()
                    if live_mc is not None:
                        hit["macro_context"] = live_mc
                    hit["_cache_tier"] = "memory"
                    hit["refreshing"] = cls.is_building()
                    return _sanitize_floats(hit)
        try:
            max_age = (30 * 86400) if allow_stale else (6 * 3600)
            db_cached = StockCompressedStore.get_macro_liquidity_payload(
                _TI2_MASTER_CACHE_KEY, max_age_seconds=max_age
            )
            if db_cached and db_cached.get("scanners"):
                total_cnt = int(((db_cached.get("counts") or {}).get("total")) or 0)
                if allow_stale or (total_cnt > 0 and "cta_trend_carry" in db_cached and not cls._has_feed_errors(db_cached)):
                    if not allow_stale:
                        with _MEM_LOCK:
                            _MEM_CACHE["payload"] = db_cached
                            _MEM_CACHE["timestamp"] = now
                    hit = dict(db_cached)
                    live_mc = cls._load_fast_macro_context()
                    if live_mc is not None:
                        hit["macro_context"] = live_mc
                    hit["_cache_tier"] = "database" if not allow_stale else "stale_database"
                    hit["refreshing"] = cls.is_building()
                    return _sanitize_floats(hit)
        except Exception as e:
            logger.debug(f"[TradeIdeas2] DB cache lookup notice: {e}")
        return None

    @classmethod
    def build_in_progress_response(cls, stale_payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Returns immediate <50ms HTTP 200 payload from RAM/DB only (never triggers synchronous network recompute)."""
        macro_ctx = cls._load_fast_macro_context()

        if stale_payload and isinstance(stale_payload, dict):
            out = dict(stale_payload)
            out["status"] = "building"
            out["refreshing"] = True
            if macro_ctx is not None:
                out["macro_context"] = macro_ctx
            out["last_build_error"] = cls._LAST_BUILD_ERROR
            return _sanitize_floats(out)

        fred_gauges: List[Dict[str, Any]] = []

        return _sanitize_floats({
            "status": "building",
            "refreshing": True,
            "as_of_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "macro_context": macro_ctx,
            "last_build_error": cls._LAST_BUILD_ERROR,
            "scanners": {
                "short_horizon": {
                    "s1_coiled_springs": [],
                    "s2_cot_extremes": [],
                    "s3_bubble_shorts": [],
                    "s4_bottlenecks": [],
                    "s5_cross_asset_gaps": [],
                    "all": [],
                },
                "long_horizon": {
                    "l1_capital_cycle_insiders": [],
                    "l2_country_tot": [],
                    "l4_commodity_bases": [],
                    "all": [],
                },
                "spinoff_watchlist": [],
            },
            "supply_chain_bottlenecks": {
                "fred_gauges": fred_gauges,
                "ism_gdelt": {},
                "bea_clusters": [],
                "bea_edges": [],
                "lazy_prices_10q_diffs": [],
                "candidate_suppliers": [],
            },
            "cftc_26_summary": [],
            "section_advisors": {},
            "counts": {"s1": 0, "s2": 0, "s3": 0, "s4": 0, "l1": 0, "l2": 0, "l3": 0, "l4": 0, "total": 0},
            "scanner_diagnostics": {
                "state": "building",
                "started_at_ts": cls._BUILD_STARTED_AT,
                "last_build_error": cls._LAST_BUILD_ERROR,
            },
        })

    @classmethod
    def _run_background_build_sync(cls, force_refresh: bool = False) -> None:
        try:
            cls.build_payload(force_refresh=force_refresh, force_network=None)
            cls._LAST_BUILD_ERROR = None
        except Exception as e:
            cls._LAST_BUILD_ERROR = str(e)
            logger.error(f"[TradeIdeas2] Background build failed: {e}", exc_info=True)
        finally:
            with cls._BUILD_LOCK:
                cls._IS_BUILDING = False

    @classmethod
    def start_background_build(cls, force_refresh: bool = False) -> bool:
        """Single-flight non-blocking background builder using asyncio.create_task + asyncio.to_thread."""
        with cls._BUILD_LOCK:
            if cls._IS_BUILDING and (time.time() - cls._BUILD_STARTED_AT) <= 240.0:
                return False
            cls._IS_BUILDING = True
            cls._BUILD_STARTED_AT = time.time()
            cls._LAST_BUILD_ERROR = None

        try:
            loop = asyncio.get_running_loop()
            cls._ACTIVE_TASK = loop.create_task(
                asyncio.to_thread(cls._run_background_build_sync, force_refresh)
            )
        except RuntimeError:
            t = threading.Thread(
                target=cls._run_background_build_sync,
                args=(force_refresh,),
                daemon=True,
            )
            t.start()
        return True

    @classmethod
    def _build_macro_context(cls, gms: Dict[str, Any]) -> Tuple[Dict[str, Any], float]:
        reg = gms.get("regime") or {}
        liq = gms.get("liquidity") or {}
        vol = gms.get("volatility_and_plumbing") or {}
        opt = gms.get("options_and_dealer_positioning") or {}
        prom = gms.get("prometheus_signals") or {}

        active_regime = str(reg.get("active_regime_label", "REFLATION")).upper()
        throttle_pct = _safe_float(reg.get("macro_throttle_pct"), 50.0)
        fcti_liq = str(prom.get("liquidity_state", "NEUTRAL")).upper()
        derisk_status = str(prom.get("derisk_bubble_status", "NORMAL_RISK_BUDGET")).upper()

        if "GOLDILOCKS" in active_regime or "REFLATION" in active_regime:
            macro_throttle = 1.0 if fcti_liq != "TIGHTENING" else 0.5
        elif "INFLATION" in active_regime:
            macro_throttle = 0.5
        else:
            macro_throttle = 0.25 if fcti_liq == "TIGHTENING" or "WARNING" in derisk_status else 0.5

        if throttle_pct <= 25.0:
            macro_throttle = min(macro_throttle, 0.5)

        prob_risk_on = 72.0 if macro_throttle >= 1.0 else (48.0 if macro_throttle >= 0.5 else 28.0)

        ctx = {
            "active_regime": active_regime,
            "hedgeye_monthly_quad": reg.get("hedgeye_monthly_quad_label", "Quad 2"),
            "hedgeye_forward_1q": str(reg.get("hedgeye_forward_1q", "QUAD_4")).replace("_", " "),
            "probability_risk_on_pct": prob_risk_on,
            "net_liquidity_usd_bn": round(_safe_float(liq.get("net_liquidity_usd_bn"), 5850.0), 1),
            "net_liquidity_4w_roc_bn": round(_safe_float(liq.get("monthly_roc_bn"), 0.0), 1),
            "net_liquidity_status": str(liq.get("liquidity_impulse_state", liq.get("liquidity_regime", "NEUTRAL"))),
            "opex_cycle_phase": str(opt.get("opex_phase_label", "Pre-OpEx Structural Pin")),
            "dealer_gamma_regime": str(opt.get("dealer_gamma_regime", "POSITIVE_GAMMA_STABILIZING")),
            "term_structure": str(vol.get("term_structure_state", "CONTANGO")),
            "move_index": round(_safe_float(vol.get("move_index"), 95.0), 1),
            "accord_2_watch": bool(vol.get("accord_2_watch", False)),
            "prometheus_fcti_z": round(_safe_float(prom.get("fcti_z"), 0.0), 2),
            "prometheus_liquidity_state": fcti_liq,
            "prometheus_derisk_status": derisk_status,
            "macro_throttle": macro_throttle,
            "vp_climax_alerts": ((gms.get("vp_climax_breadth") or {}).get("lppl_climax_alerts") or [])[:3],
        }
        return ctx, macro_throttle

    @classmethod
    def build_payload(
        cls,
        force_refresh: bool = False,
        force_network: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """
        Builds the complete Trade Ideas 2.0 discovery payload.
        - `force_network=False`: strictly DB/RAM only (zero external network requests).
        - `force_network=True`: refreshes feeds and appends trailing 5d OHLCV.
        - `force_network=None` (default auto-hydrate): automatically enables network
          hydration ONLY for sub-caches that are missing/empty in DB!
        """
        if not force_refresh:
            cached_hit = cls.get_cached_payload(allow_stale=False)
            if cached_hit is not None:
                return cached_hit

        t0 = time.perf_counter()
        feed_diag: Dict[str, Dict[str, Any]] = {}
        scanner_diag: Dict[str, Dict[str, Any]] = {}

        def _need_net(cache_key: str, field: str, allow_recent_empty_sec: int = 0) -> bool:
            if force_network is False:
                return False
            if force_network is True:
                return True
            try:
                sub = StockCompressedStore.get_macro_liquidity_payload(cache_key, max_age_seconds=30 * 86400)
                if isinstance(sub, dict) and sub.get(field):
                    return False
                if allow_recent_empty_sec > 0:
                    recent = StockCompressedStore.get_macro_liquidity_payload(
                        cache_key, max_age_seconds=allow_recent_empty_sec
                    )
                    if isinstance(recent, dict):
                        return False
                return True
            except Exception:
                return True

        # 1. Central Global Macro State (fast DB/RAM read)
        try:
            gms = GlobalMacroStateManager.get_global_macro_state(force_refresh=False)
            feed_diag["global_macro_state"] = {"status": "ok"}
        except Exception as e:
            gms = {}
            feed_diag["global_macro_state"] = {"status": "error", "error": str(e)}
        macro_ctx, macro_throttle = cls._build_macro_context(gms)
        active_regime = macro_ctx["active_regime"]
        cb_status = str(((gms or {}).get("early_risk_off_circuit_breaker") or {}).get("status") or "UNKNOWN").upper()

        # 2. Sub-feeds with independent per-feed isolation & cold-cache auto-hydration
        universe: Dict[str, Any] = {}
        net_univ = _need_net("trade_ideas_2_universe_v1", "small_microcaps", allow_recent_empty_sec=6 * 3600)
        try:
            universe = UniverseProvider.get_trade_ideas_2_universe(force_refresh=net_univ, force_network=net_univ)
            feed_diag["universe"] = {
                "status": "ok",
                "hydrated_network": net_univ,
                "equities": len(universe.get("equities") or []),
                "small_microcaps": len(universe.get("small_microcaps") or []),
            }
        except Exception as e:
            feed_diag["universe"] = {"status": "error", "error": str(e)}
            universe = {"equities": [], "small_microcaps": [], "countries_35": COUNTRY_35_ETF_UNIVERSE, "commodities_fx_26": COMMODITIES_FX_26_UNIVERSE}

        try:
            bea_graph = get_bea_io_supply_graph(force_refresh=False, force_network=False)
            feed_diag["bea_io"] = {"status": "ok", "clusters": len(bea_graph.get("clusters") or [])}
        except Exception as e:
            bea_graph = {"clusters": [], "edges": [], "supplier_universe": []}
            feed_diag["bea_io"] = {"status": "error", "error": str(e)}

        net_ism = _need_net("ti2_ism_gdelt_v1", "themes")
        if not net_ism and force_network is None:
            try:
                _ism_cached = StockCompressedStore.get_macro_liquidity_payload("ti2_ism_gdelt_v1", max_age_seconds=24 * 3600) or {}
                if len(_ism_cached.get("themes") or {}) < max(1, len(bea_graph.get("clusters") or [])):
                    net_ism = True
            except Exception:
                pass
        try:
            ism_gdelt = fetch_ism_and_gdelt_bottlenecks(force_refresh=(force_refresh or net_ism), force_network=net_ism)
            feed_diag["ism_gdelt"] = {"status": "ok", "hydrated_network": net_ism}
        except Exception as e:
            ism_gdelt = {"ism_new_orders_minus_inventories": 0.0, "themes": {}}
            feed_diag["ism_gdelt"] = {"status": "error", "error": str(e)}

        net_f4 = _need_net("ti2_form4_clusters_v1", "clusters")
        try:
            form4_data = fetch_form4_insider_clusters(force_refresh=(force_refresh or net_f4), force_network=net_f4)
            feed_diag["form4"] = {
                "status": "ok",
                "hydrated_network": net_f4,
                "count": len(form4_data.get("clusters") or []),
            }
        except Exception as e:
            form4_data = {"clusters": []}
            feed_diag["form4"] = {"status": "error", "error": str(e)}

        net_spin = _need_net("ti2_spinoff_watchlist_v1", "spinoffs", allow_recent_empty_sec=6 * 3600)
        try:
            spinoff_data = fetch_spinoff_and_activist_filings(force_refresh=(force_refresh or net_spin), force_network=net_spin)
            feed_diag["spinoffs"] = {
                "status": "ok",
                "hydrated_network": net_spin,
                "count": len(spinoff_data.get("spinoffs") or []),
            }
        except Exception as e:
            spinoff_data = {"spinoffs": [], "activist_by_ticker": {}}
            feed_diag["spinoffs"] = {"status": "error", "error": str(e)}

        try:
            bottleneck_fred = _load_bottleneck_fred_from_db(allow_hydrate_missing=(force_network is not False))
            feed_diag["fred_bottlenecks"] = {
                "status": "ok",
                "populated": sum(1 for v in bottleneck_fred.values() if v.get("latest_date")),
            }
        except Exception as e:
            bottleneck_fred = {}
            feed_diag["fred_bottlenecks"] = {"status": "error", "error": str(e)}

        net_cftc = _need_net("cftc_cot_disagg_tff_v1", "items")
        cot_26: List[Dict[str, Any]] = []
        cot_156w: Dict[str, Any] = {}
        try:
            cftc_client = CftcSentimentClient()
            cot_26 = cftc_client.fetch_disaggregated_and_tff_summary(
                force_refresh=net_cftc, force_network=net_cftc
            )
            cot_156w = CftcSentimentClient.get_cached_156w_summary() or {}
            if not cot_156w and net_cftc:
                cot_156w = cftc_client.fetch_156w_master_summary(force_refresh=True, force_network=True) or {}
            feed_diag["cftc_26"] = {
                "status": "ok",
                "hydrated_network": net_cftc,
                "count": len(cot_26),
                "extremes_156w": cot_156w.get("extremes_count", 0),
            }
        except Exception as e:
            feed_diag["cftc_26"] = {"status": "error", "error": str(e)}
        cot_by_tk = {c["ticker"]: c for c in cot_26}

        # CTA Trend + Carry (12 IBKR Micro Futures) & Revisions Breadth (Point-in-Time FactorWatch)
        cta_payload: Dict[str, Any] = {}
        try:
            try:
                from app.quant_engine.cta_trend_carry_engine import CTATrendCarryEngine
            except ImportError:
                from backend.app.quant_engine.cta_trend_carry_engine import CTATrendCarryEngine
            cta_payload = CTATrendCarryEngine.get_cached_payload() or (
                CTATrendCarryEngine.build_dashboard(force_refresh=False) if force_network is not False else {}
            )
            feed_diag["cta_trend_carry"] = {
                "status": cta_payload.get("status", "empty"),
                "markets": len(cta_payload.get("markets") or []),
            }
        except Exception as e:
            feed_diag["cta_trend_carry"] = {"status": "error", "error": str(e)}

        rev_payload: Dict[str, Any] = {}
        try:
            try:
                from app.quant_engine.revisions_breadth_engine import RevisionsBreadthEngine
            except ImportError:
                from backend.app.quant_engine.revisions_breadth_engine import RevisionsBreadthEngine
            rev_payload = RevisionsBreadthEngine.compute_revisions_breadth(force_refresh=False) or {}
            feed_diag["revisions_breadth"] = {
                "status": rev_payload.get("status", "empty"),
                "tracked_tickers": rev_payload.get("tracked_tickers", 0),
                "history_days": rev_payload.get("history_days_available", 0),
            }
        except Exception as e:
            feed_diag["revisions_breadth"] = {"status": "error", "error": str(e)}

        # OECD G10 CLI from VPEngine (independent macro for L2 — NEVER compute_live_15_country_quads)
        oecd_by_iso: Dict[str, Any] = {}
        oecd_global_diff = 55.0
        try:
            oecd_cli_payload = VPEngine.get_oecd_g10_cli(force_refresh=False)
            oecd_by_iso = {c["iso3"]: c for c in (oecd_cli_payload.get("countries") or []) if c.get("iso3")}
            oecd_global_diff = _safe_float(oecd_cli_payload.get("global_cli_diffusion_pct"), 55.0)
            feed_diag["oecd_cli"] = {"status": "ok", "count": len(oecd_by_iso)}
        except Exception as e:
            feed_diag["oecd_cli"] = {"status": "error", "error": str(e)}

        # Capital Cycle 3.0 contraction sectors from VP DB cache (`vp_sector_capcycle_v1`)
        try:
            capcycle_cache = StockCompressedStore.get_macro_liquidity_payload("vp_sector_capcycle_v1", max_age_seconds=45 * 86400) or {}
            capcycle_sectors = capcycle_cache.get("sectors") or capcycle_cache
        except Exception:
            capcycle_sectors = {}

        # Gather all candidate tickers cleanly for prioritized batched OHLCV load
        equities_list = (universe.get("equities") or [])[:100]
        small_micro_list = (universe.get("small_microcaps") or [])[:60]
        eq_meta: Dict[str, Dict[str, str]] = {}
        for item in equities_list + small_micro_list:
            tk = str(item.get("ticker", "")).upper()
            if tk:
                eq_meta[tk] = item

        form4_clusters = form4_data.get("clusters") or []
        form4_tickers: List[str] = []
        for cl in form4_clusters[:30]:
            tk = str(cl.get("ticker", "")).upper()
            if tk:
                form4_tickers.append(tk)
                if tk not in eq_meta:
                    eq_meta[tk] = {"ticker": tk, "name": cl.get("company_name", tk), "sector": "Turnaround", "sector_etf": "IWM"}

        spinoffs = spinoff_data.get("spinoffs") or []
        spinoff_tickers = [str(s["ticker"]).upper() for s in spinoffs if s.get("ticker")]
        activists = spinoff_data.get("activist_by_ticker") or {}
        supplier_tickers = bea_graph.get("supplier_universe") or []
        supplier_sample_10q: List[str] = []
        for slot in range(3):
            for cl in (bea_graph.get("clusters") or []):
                tks = cl.get("supplier_tickers") or []
                if slot < len(tks):
                    supplier_sample_10q.append(str(tks[slot]).upper())
        supplier_sample_10q = list(dict.fromkeys(supplier_sample_10q or supplier_tickers))

        net_10q = _need_net("ti2_10q_diffs_v1", "diffs_by_ticker", allow_recent_empty_sec=6 * 3600)
        try:
            diffs_10q = fetch_lazy_prices_10q_diffs(supplier_sample_10q, force_refresh=(force_refresh or net_10q), force_network=net_10q)
            diffs_by_tk = diffs_10q.get("diffs_by_ticker") or {}
            feed_diag["diffs_10q"] = {"status": "ok", "hydrated_network": net_10q, "count": len(diffs_by_tk)}
        except Exception as e:
            diffs_by_tk = {}
            feed_diag["diffs_10q"] = {"status": "error", "error": str(e)}

        country_tickers = [c["ticker"] for c in (universe.get("countries_35") or COUNTRY_35_ETF_UNIVERSE)]
        comm_tickers = list(universe.get("commodities_fx_26") or COMMODITIES_FX_26_UNIVERSE)
        cluster_etfs: List[str] = []
        for cl in (bea_graph.get("clusters") or []):
            t1_etf = str(cl.get("tier1_benchmark_etf") or "").upper()
            if t1_etf:
                cluster_etfs.append(t1_etf)
            for ce in (cl.get("confirmation_tickers") or []):
                if ce:
                    cluster_etfs.append(str(ce).upper())

        priority_tickers = ["SPY", "UUP"] + cluster_etfs + country_tickers + comm_tickers + supplier_tickers + form4_tickers + spinoff_tickers + [
            str(m.get("etf_proxy", "")).upper() for m in (cta_payload.get("markets") or []) if m.get("etf_proxy")
        ] + [
            str(r.get("ticker", "")).upper() for r in ((rev_payload.get("top_upward_revisions") or []) + (rev_payload.get("top_downward_revisions") or [])) if r.get("ticker")
        ]
        all_scan_tickers = priority_tickers + list(eq_meta.keys())

        closes_df, volumes_df, ohlcv_diag = _load_ohlcv_incremental(
            all_scan_tickers,
            force_network=force_network,
            priority_tickers=priority_tickers,
        )
        feed_diag["ohlcv"] = ohlcv_diag

        spy_s = closes_df["SPY"].dropna() if (not closes_df.empty and "SPY" in closes_df.columns) else pd.Series(dtype=float)
        uup_s = closes_df["UUP"].dropna() if (not closes_df.empty and "UUP" in closes_df.columns) else pd.Series(dtype=float)
        uup_weak = bool(len(uup_s) >= 55 and float(uup_s.iloc[-1]) < float(uup_s.ewm(span=50, adjust=False).mean().iloc[-1]))

        def _macro_boost(is_bull_cyclical: bool = True, is_commodity: bool = False, is_short_idea: bool = False) -> int:
            if is_short_idea:
                return 16 if ("DEFLATION" in active_regime or macro_ctx["prometheus_liquidity_state"] == "TIGHTENING") else 8
            if is_commodity:
                return 18 if ("REFLATION" in active_regime or "INFLATION" in active_regime or macro_ctx["accord_2_watch"]) else 8
            if is_bull_cyclical:
                return 16 if ("GOLDILOCKS" in active_regime or "REFLATION" in active_regime) else 6
            return 10

        # ======================================================================
        # Isolated Execution Helper for S1-S4 & L1-L4
        # ======================================================================
        def _isolate_scanner(code: str, fn) -> List[Dict[str, Any]]:
            ts_0 = time.perf_counter()
            try:
                res_list = fn() or []
                scanner_diag[code] = {
                    "status": "ok",
                    "count": len(res_list),
                    "elapsed_ms": round((time.perf_counter() - ts_0) * 1000.0, 1),
                    "error": None,
                }
                return res_list
            except Exception as err:
                logger.warning(f"[TradeIdeas2] Scanner {code} isolated error: {err}")
                scanner_diag[code] = {
                    "status": "error",
                    "count": 0,
                    "elapsed_ms": round((time.perf_counter() - ts_0) * 1000.0, 1),
                    "error": str(err),
                }
                return []

        scan_eq = list(eq_meta.keys())

        # S1: Coiled Spring Stage-1 Consolidation Breakout
        def _scan_s1() -> List[Dict[str, Any]]:
            out: List[Dict[str, Any]] = []
            for tk in scan_eq:
                if tk not in closes_df.columns:
                    continue
                s = closes_df[tk].dropna().astype(float)
                if len(s) < 95:
                    continue
                v_s = volumes_df[tk].dropna() if (not volumes_df.empty and tk in volumes_df.columns) else pd.Series(dtype=float)
                spot = float(s.iloc[-1])
                hi_3y = float(s.max())
                dd_from_hi = ((spot / hi_3y) - 1.0) * 100.0 if hi_3y > 0 else 0.0
                base_90 = s.tail(90)
                base_width_pct = ((float(base_90.max()) / max(1e-6, float(base_90.min()))) - 1.0) * 100.0

                rets = s.pct_change().dropna()
                rv21 = float(rets.iloc[-26:-5].std(ddof=1)) if len(rets) >= 30 else (float(rets.tail(21).std(ddof=1)) if len(rets) >= 21 else 0.02)
                rv_roll = rets.rolling(21).std().dropna()
                rv_pct = float((rv_roll <= rv21).mean() * 100.0) if len(rv_roll) >= 30 else 35.0
                sma200 = s.rolling(min(len(s), 200)).mean()
                sma200_slope_pct = abs((float(sma200.iloc[-1]) / max(1e-6, float(sma200.iloc[max(0, len(sma200) - 21)]))) - 1.0) * 100.0 if len(sma200.dropna()) >= 25 else 0.5

                gate1 = ((-75.0 <= dd_from_hi <= -18.0) or (base_90.shape[0] >= 90 and base_width_pct <= 28.0)) and (rv_pct <= 55.0) and (sma200_slope_pct <= 5.0)
                low_20 = float(s.tail(20).min())
                low_60 = float(s.tail(60).min())
                donchian_50 = float(s.iloc[-51:-1].max()) if len(s) >= 55 else float(s.iloc[:-1].max())
                rvol_5d = (float(v_s.tail(5).mean()) / max(1.0, float(v_s.tail(50).mean()))) if len(v_s) >= 25 else 1.25

                gate2 = (low_20 >= low_60 * 0.99) and (spot >= donchian_50 * 0.95) and (rvol_5d >= 1.05)
                if not (gate1 and gate2):
                    continue

                sec_gates = _get_sec_fundamental_gates(tk, allow_fetch=False)
                if not sec_gates["solvency_pass"]:
                    continue

                opt_info = _get_optional_options_overlay(tk, spot, force_network=False)
                opt_boost = 15 if (opt_info["optionable"] and opt_info.get("call_dominated")) else (8 if opt_info["optionable"] else 0)
                dil_boost = 15 if sec_gates["no_dilution_pass"] else 0
                base_score = 48.0 + opt_boost + dil_boost + min(12.0, (rvol_5d - 1.0) * 10.0)

                meta = eq_meta.get(tk, {})
                summary = (
                    f"{tk} broke out above its 50-day Donchian base ceiling (${donchian_50:.2f}) from bottom-{int(rv_pct)}% volatility compression on {rvol_5d:.2f}x 5d RVOL, while trailing diluted shares remain flat/non-dilutive. "
                    f"If 20d higher-low support (${low_20:.2f}) holds with expanding RVOL, stage-2 trend continuation accelerates; losing ${low_20:.2f} shifts this back into dormant sideways digestion."
                )
                out.append(
                    _build_scorecard(
                        ticker=tk,
                        name=meta.get("name", tk),
                        asset_class="US Equity / Small-Mid Cap" if meta.get("source_index") else "US Equity",
                        algo_code="S1",
                        algo_label="S1 • Coiled Spring Breakout",
                        theme=meta.get("sector", "Stage-1 Breakout"),
                        order_tier="1st Order",
                        close_s=s,
                        spy_s=spy_s,
                        raw_score=base_score,
                        macro_boost=_macro_boost(is_bull_cyclical=True),
                        macro_throttle=macro_throttle,
                        plain_english_summary=summary,
                        actionable_direction=f"Accumulate breakout above ${donchian_50:.2f} (Opt Overlay: {opt_info['source']})",
                        invalidation_stop=f"Close below 20d higher low ${low_20:.2f}",
                        vol_s=v_s,
                        options_info=opt_info,
                        metric_tags=["DONCHIAN", "RVOL", "VCP", "OPEX"],
                    )
                )
            out.sort(key=lambda x: x["outlier_score"], reverse=True)
            return out[:6]

        # S2: CFTC COT Commercial Extreme + 4W Unwind Trigger (26 Commodities/FX)
        def _scan_s2() -> List[Dict[str, Any]]:
            out: List[Dict[str, Any]] = []
            for row in cot_26:
                tk = row["ticker"]
                if tk not in closes_df.columns or len(closes_df[tk].dropna()) < 40:
                    continue
                comm_pct = _safe_float(row.get("percentile_3y"), 50.0)
                unwind_4w = _safe_float(row.get("unwind_velocity_4w_pct"), 0.0)
                is_bull_extreme = (comm_pct >= 75.0 or row.get("extreme_signal") in ("COMMERCIAL_BULLISH_CAPITULATION", "COMMERCIAL_UNWIND_BULLISH"))
                is_bear_extreme = (comm_pct <= 20.0 and _safe_float(row.get("spec_percentile_3y"), 50.0) >= 78.0)
                if not (is_bull_extreme or is_bear_extreme):
                    continue

                s = closes_df[tk].dropna().astype(float)
                opt_info = _get_optional_options_overlay(tk, float(s.iloc[-1]), force_network=False)
                raw_sc = 54.0 + min(18.0, abs(unwind_4w) * 2.2) + (10.0 if comm_pct >= 85.0 or comm_pct <= 15.0 else 4.0)
                is_sh = bool(is_bear_extreme)
                summary = (
                    f"{tk} ({row['contract']}) registers a {comm_pct:.1f}th 156-week (3Y) commercial COT percentile ({row['commercial_net_pct_oi']:+.1f}% OI) with {unwind_4w:+.1f}% 4-week positioning velocity. "
                    f"Continued commercial accumulation alongside weakening DXY ($UUP) triggers mean-reversion upside; a reversal in 4W positioning flow neutralizes the COT squeeze."
                    if not is_sh else
                    f"{tk} ({row['contract']}) sits in crowded speculative excess ({row['spec_percentile_3y']:.1f}th 156-week percentile) while commercials distribute ({comm_pct:.1f}th pctl). "
                    f"If 4W unwind velocity turns sharply lower alongside flat 20d price momentum, speculative liquidation pressure accelerates."
                )
                out.append(
                    _build_scorecard(
                        ticker=tk,
                        name=row["contract"],
                        asset_class=f"{row['group']} ({row['report_source']})",
                        algo_code="S2",
                        algo_label="S2 • COT Commercial Extreme",
                        theme=f"COT {row['group']}",
                        order_tier="1st Order",
                        close_s=s,
                        spy_s=spy_s,
                        raw_score=raw_sc,
                        macro_boost=_macro_boost(is_commodity=True, is_short_idea=is_sh),
                        macro_throttle=macro_throttle,
                        plain_english_summary=summary,
                        actionable_direction=("Defined-risk Put Spread / Trim Crowded Long" if is_sh else f"Long / Call Spread on 4W COT Unwind (Skew {opt_info.get('skew_25d', 0.0):+.1f})"),
                        invalidation_stop=f"Close beyond ${round(float(s.tail(20).max() if is_sh else s.tail(20).min()), 2)} 20d pivot",
                        options_info=opt_info,
                        metric_tags=["COT", "OPEX", "VGEX"],
                        is_short=is_sh,
                    )
                )
            # Also promote 156w unwind signals from Phase 2 master COT summary if not already present
            seen_s2 = {x["raw_ticker"] for x in out}
            for row156 in (cot_156w.get("extremes") or cot_156w.get("contracts") or []):
                tk = str(row156.get("ticker") or "").upper()
                sig156 = str(row156.get("signal") or "")
                if not tk or tk in seen_s2 or sig156 not in ("BULLISH_UNWIND", "BEARISH_UNWIND"):
                    continue
                if tk not in closes_df.columns or len(closes_df[tk].dropna()) < 40:
                    continue
                s = closes_df[tk].dropna().astype(float)
                is_sh = (sig156 == "BEARISH_UNWIND")
                seen_s2.add(tk)
                out.append(
                    _build_scorecard(
                        ticker=tk,
                        name=str(row156.get("name") or row156.get("contract") or tk),
                        asset_class="Futures ETF Proxy (156w COT)",
                        algo_code="S2",
                        algo_label=f"S2 • 156w COT {sig156.replace('_', ' ').title()}",
                        theme="CFTC 156w Unwind",
                        order_tier="1st Order",
                        close_s=s,
                        spy_s=spy_s,
                        raw_score=66.0,
                        macro_boost=_macro_boost(is_commodity=True, is_short_idea=is_sh),
                        macro_throttle=macro_throttle,
                        plain_english_summary=f"{tk} flashed {sig156} on 156-week Disaggregated/TFF COT (comm pct {_safe_float(row156.get('comm_pctile_156w'), 50.0):.0f}th, 4W vel {_safe_float(row156.get('unwind_4w_pct'), 0.0):+.1f}%).",
                        actionable_direction="Short via Defined-Risk Put Spread" if is_sh else "Long / Debit Call Spread on Commercial Unwind",
                        invalidation_stop=f"Close beyond ${round(float(s.tail(20).max() if is_sh else s.tail(20).min()), 2)} 20d pivot",
                        metric_tags=["COT-156W", "UNWIND"],
                        is_short=is_sh,
                    )
                )
            out.sort(key=lambda x: x["outlier_score"], reverse=True)
            return out[:5]

        # S3: Bubble Climax & Lopsided-Expansion Short Scanner (LPPL + Peak Margin)
        def _scan_s3() -> List[Dict[str, Any]]:
            out: List[Dict[str, Any]] = []
            cands: List[Tuple[float, str, pd.Series, float, float, float]] = []
            for tk in scan_eq:
                if tk not in closes_df.columns:
                    continue
                s = closes_df[tk].dropna().astype(float)
                if len(s) < 120:
                    continue
                spot = float(s.iloc[-1])
                ret_12m = ((spot / float(s.iloc[max(0, len(s) - 252)])) - 1.0) * 100.0
                ma20w = s.rolling(min(len(s), 100)).mean()
                ma20w_std = s.rolling(min(len(s), 100)).std().replace(0.0, np.nan)
                dep_z = ((spot - float(ma20w.iloc[-1])) / max(1e-6, float(ma20w_std.iloc[-1]))) if pd.notnull(ma20w_std.iloc[-1]) else 0.0
                if not (ret_12m >= 55.0 or dep_z >= 1.85):
                    continue
                cands.append((ret_12m + dep_z * 25.0, tk, s, spot, ret_12m, dep_z))

            cands.sort(key=lambda x: x[0], reverse=True)
            for _, tk, s, spot, ret_12m, dep_z in cands[:10]:
                lppl = VPEngine.fit_lppl_window(np.log(s.tail(min(len(s), 150)).values.astype(np.float64)))
                _, _, _, bear_macd_div = _weekly_macd_state(s)
                climax_rev = bool(len(s) >= 5 and spot < float(s.tail(5).max()) * 0.96 and dep_z >= 1.75)
                if not ((lppl and lppl.get("signal_type") == "BUBBLE_CLIMAX") and (bear_macd_div or climax_rev)):
                    continue

                sec_gates = _get_sec_fundamental_gates(tk, allow_fetch=False)
                opt_info = _get_optional_options_overlay(tk, spot, force_network=False)
                peak_margin_boost = 15 if sec_gates.get("peak_margin_ratio", 1.0) >= 2.0 else 0
                neg_gex_boost = 12 if (opt_info["optionable"] and opt_info.get("net_gex_bn", 0.0) < 0) else 0
                raw_sc = 54.0 + peak_margin_boost + neg_gex_boost + (8.0 if lppl.get("is_valid") else 4.0)

                put_long = round(spot * 0.97, 1)
                put_short = round(spot * 0.88, 1)
                stop_hi = round(float(s.tail(15).max()) * 1.02, 2)
                summary = (
                    f"{tk} trades +{dep_z:.2f}σ above its 20w mean (+{ret_12m:.0f}% trailing run) with a Filimonov-Sornette LPPL climax fit (R²={lppl.get('r2', 0):.2f}) and weekly MACD bearish non-confirmation. "
                    f"If price fails to reclaim the ${stop_hi:.2f} climax high, mean reversion toward the 20w average accelerates; a high-volume breakout above ${stop_hi:.2f} invalidates the bubble-top thesis."
                )
                out.append(
                    _build_scorecard(
                        ticker=tk,
                        name=eq_meta.get(tk, {}).get("name", tk),
                        asset_class="Bubble Climax Short",
                        algo_code="S3",
                        algo_label="S3 • LPPL Bubble Short",
                        theme="Lopsided Bubble Climax",
                        order_tier="1st Order",
                        close_s=s,
                        spy_s=spy_s,
                        raw_score=raw_sc,
                        macro_boost=_macro_boost(is_short_idea=True),
                        macro_throttle=macro_throttle,
                        plain_english_summary=summary,
                        actionable_direction=f"Defined-Risk Put Spread: Buy ${put_long}P / Sell ${put_short}P (LPPL tc~{lppl.get('tc_days_ahead', 15)}d)",
                        invalidation_stop=f"LPPL Invalidation: Daily close above ${stop_hi:.2f}",
                        options_info=opt_info,
                        metric_tags=["LPPL", "VGEX", "OPEX"],
                        is_short=True,
                    )
                )
            out.sort(key=lambda x: x["outlier_score"], reverse=True)
            return out[:5]

        # S4: Dynamic Multi-Framework Supply-Chain Bottleneck Miner + BEA I-O / ASC 280 Enricher
        cluster_by_id = {c["cluster_id"]: c for c in (bea_graph.get("clusters") or [])}
        gdelt_themes = ism_gdelt.get("themes") or {}
        ism_spread = _safe_float(ism_gdelt.get("ism_new_orders_minus_inventories"), 0.0)

        enriched_clusters: List[Dict[str, Any]] = []
        enriched_by_id: Dict[str, Dict[str, Any]] = {}
        for cl in cluster_by_id.values():
            cid = cl["cluster_id"]
            fred_hits = [bottleneck_fred.get(fid, {}) for fid in cl.get("fred_drivers", [])]
            fred_yoy_vals = [_safe_float(f.get("yoy_pct"), 0.0) for f in fred_hits]
            fred_yoy_avg = round(float(np.mean(fred_yoy_vals)), 2) if fred_yoy_vals else 0.0
            signed_eff = [
                (-_safe_float(f.get("yoy_pct"), 0.0) if f.get("invert_for_tightness") else _safe_float(f.get("yoy_pct"), 0.0))
                for f in fred_hits
            ]
            fred_tight_cnt = sum(1 for f in fred_hits if f.get("is_tightening"))
            fred_score = min(35.0, max(5.0, (fred_tight_cnt * 11.0) + max(0.0, float(np.mean(signed_eff or [0.0])) * 1.4)))

            t1_etf = str(cl.get("tier1_benchmark_etf") or "SPY").upper()
            t1_ret_20d = 0.0
            if t1_etf in closes_df.columns:
                s_t1 = closes_df[t1_etf].dropna().astype(float)
                if len(s_t1) >= 22 and float(s_t1.iloc[-21]) > 0:
                    t1_ret_20d = round(((float(s_t1.iloc[-1]) / float(s_t1.iloc[-21])) - 1.0) * 100.0, 2)

            supp_rets: List[float] = []
            above_50_cnt = 0
            supp_eval_cnt = 0
            rng_vals: List[float] = []
            q10_cnt = 0
            for tk in cl.get("supplier_tickers", []):
                if tk in diffs_by_tk:
                    q10_cnt += 1
                if tk not in closes_df.columns:
                    continue
                s_sup = closes_df[tk].dropna().astype(float)
                if len(s_sup) < 30:
                    continue
                supp_eval_cnt += 1
                spot_s = float(s_sup.iloc[-1])
                if len(s_sup) >= 22 and float(s_sup.iloc[-21]) > 0:
                    supp_rets.append(((spot_s / float(s_sup.iloc[-21])) - 1.0) * 100.0)
                ema50_s = float(s_sup.ewm(span=min(50, len(s_sup)), adjust=False).mean().iloc[-1])
                if spot_s >= ema50_s:
                    above_50_cnt += 1
                hi_s = float(s_sup.tail(252).max())
                lo_s = float(s_sup.tail(252).min())
                rng_vals.append(((spot_s - lo_s) / max(1e-6, hi_s - lo_s)) * 100.0)

            sup_avg_ret = round(float(np.mean(supp_rets)), 2) if supp_rets else 0.0
            margin_alpha = round(sup_avg_ret - t1_ret_20d, 2)
            breadth_pct = round((above_50_cnt / max(1, supp_eval_cnt)) * 100.0, 1) if supp_eval_cnt else 0.0
            avg_rng_pct = round(float(np.mean(rng_vals)), 1) if rng_vals else 50.0

            gdelt_info = gdelt_themes.get(cid) or {}
            gdelt_score = _safe_float(gdelt_info.get("intensity_score"), 50.0)
            gdelt_headlines = list(gdelt_info.get("sample_headlines") or [])[:2]

            price_breadth_score = min(30.0, max(0.0, 10.0 + margin_alpha * 1.1 + breadth_pct * 0.14))
            q10_score = min(20.0, (q10_cnt * 7.0) + (5.0 if ism_spread > 0 else 1.5))
            gdelt_pts = min(15.0, gdelt_score * 0.15)
            pressure_score = round(min(100.0, max(10.0, fred_score + price_breadth_score + q10_score + gdelt_pts)), 1)

            if pressure_score >= 66.0 and avg_rng_pct >= 72.0:
                lifecycle_stage = "CROWDED_EXTENDED"
            elif pressure_score >= 62.0:
                lifecycle_stage = "ACUTE_SQUEEZE"
            elif pressure_score >= 46.0 and margin_alpha >= -1.5:
                lifecycle_stage = "EARLY_ROTATION"
            else:
                lifecycle_stage = "EASING_NORMALIZING"

            enr_cl = dict(cl)
            enr_cl.update({
                "pressure_score": pressure_score,
                "lifecycle_stage": lifecycle_stage,
                "supplier_avg_ret_20d_pct": sup_avg_ret,
                "tier1_benchmark_etf": t1_etf,
                "tier1_ret_20d_pct": t1_ret_20d,
                "margin_transfer_alpha_20d_pct": margin_alpha,
                "breadth_above_50ema_pct": breadth_pct,
                "avg_range_52w_pct": avg_rng_pct,
                "q10_confirmed_count": q10_cnt,
                "gdelt_intensity": int(round(gdelt_score)),
                "gdelt_headlines": gdelt_headlines,
                "fred_yoy_avg": fred_yoy_avg,
            })
            enriched_clusters.append(enr_cl)
            enriched_by_id[cid] = enr_cl

        enriched_clusters.sort(key=lambda x: x["pressure_score"], reverse=True)

        top4_clusters = enriched_clusters[:4]
        composite_pressure = round(float(np.mean([c["pressure_score"] for c in top4_clusters])), 1) if top4_clusters else 50.0
        if composite_pressure >= 70.0:
            bn_regime_label = "ACUTE_SCARCITY_SQUEEZE"
        elif composite_pressure >= 56.0:
            bn_regime_label = "ACTIVE_BOTTLENECKS"
        elif composite_pressure >= 42.0:
            bn_regime_label = "SELECTIVE_CHOKEPOINTS"
        else:
            bn_regime_label = "SUPPLY_NORMALIZING"

        inv_sales_3m = _safe_float((bottleneck_fred.get("MNFCTRIRSA") or {}).get("ann_3m_pct"), 0.0)
        ppicrm_yoy = _safe_float((bottleneck_fred.get("PPICRM") or {}).get("yoy_pct"), 0.0)
        ppiitm_yoy = _safe_float((bottleneck_fred.get("PPIITM") or {}).get("yoy_pct"), 0.0)
        ppi_spread = round(ppicrm_yoy - ppiitm_yoy, 2)
        if ism_spread > 0 and inv_sales_3m <= 0:
            bullwhip_quadrant = "RESTOCKING_SQUEEZE"
        elif ism_spread > 0:
            bullwhip_quadrant = "BACKLOG_EXPANSION"
        elif ppi_spread > 2.0 or ppicrm_yoy >= 4.0:
            bullwhip_quadrant = "COST_PASS_THROUGH"
        else:
            bullwhip_quadrant = "DESTOCKING_SLACK"

        tightening_fred_cnt = sum(1 for v in bottleneck_fred.values() if v.get("is_tightening"))
        total_fred_cnt = len(bottleneck_fred)
        rec_trade_stance = (
            "DEFENSIVE PAIR-TRADE: Long Pricing-Power Tier-2/3 Bottlenecks / Short Tier-1 Benchmark ETFs"
            if macro_throttle <= 0.5
            else "OUTRIGHT ACCUMULATION: Stage-1/2 Consolidation Breakouts in Highest-Pressure Clusters"
        )
        top_cluster_enr = enriched_clusters[0] if enriched_clusters else {}
        bottleneck_regime = {
            "composite_pressure_index": composite_pressure,
            "regime_label": bn_regime_label,
            "bullwhip_quadrant": bullwhip_quadrant,
            "tightening_fred_count": tightening_fred_cnt,
            "total_fred_count": total_fred_cnt,
            "q10_confirmed_total": len(diffs_by_tk),
            "ism_orders_minus_inv": ism_spread,
            "inv_to_sales_3m_ann_pct": inv_sales_3m,
            "ppi_spread_crude_vs_interm": ppi_spread,
            "top_cluster_id": top_cluster_enr.get("cluster_id", ""),
            "top_cluster_title": top_cluster_enr.get("title", ""),
            "recommended_trade_stance": rec_trade_stance,
        }

        def _scan_s4() -> List[Dict[str, Any]]:
            candidates_by_cluster: Dict[str, List[Dict[str, Any]]] = {}
            for enr in enriched_clusters:
                cid = enr["cluster_id"]
                fred_yoy_avg = float(enr["fred_yoy_avg"])
                gdelt_score = float(enr["gdelt_intensity"])
                t1_etf = str(enr["tier1_benchmark_etf"])
                t1_ret_20d = float(enr["tier1_ret_20d_pct"])
                cluster_items: List[Dict[str, Any]] = []

                for tk in enr.get("supplier_tickers", []):
                    if tk not in closes_df.columns:
                        continue
                    s = closes_df[tk].dropna().astype(float)
                    if len(s) < 65:
                        continue
                    v_s = volumes_df[tk].dropna() if (not volumes_df.empty and tk in volumes_df.columns) else pd.Series(dtype=float)
                    spot = float(s.iloc[-1])
                    hi_252 = float(s.tail(252).max())
                    lo_252 = float(s.tail(252).min())
                    rng_pos = ((spot - lo_252) / max(1e-6, hi_252 - lo_252)) * 100.0
                    low_20 = float(s.tail(20).min())
                    low_60 = float(s.tail(60).min())
                    if rng_pos > 90.0 or low_20 < low_60 * 0.94:
                        continue

                    sup_ret_20d = round(((spot / float(s.iloc[-21])) - 1.0) * 100.0, 2) if len(s) >= 22 and float(s.iloc[-21]) > 0 else 0.0
                    alpha_vs_t1 = round(sup_ret_20d - t1_ret_20d, 2)
                    base_60 = s.tail(60)
                    base_comp_60d = round(((float(base_60.max()) / max(1e-6, float(base_60.min()))) - 1.0) * 100.0, 1)
                    donch_50_hi = float(s.iloc[-51:-1].max()) if len(s) >= 55 else float(s.iloc[:-1].max())

                    q10_entry = diffs_by_tk.get(tk)
                    if q10_entry and alpha_vs_t1 > 0:
                        pricing_tag = "PRICING_POWER_LEADER"
                    elif alpha_vs_t1 < 0 and rng_pos <= 72.0 and enr["pressure_score"] >= 52.0:
                        pricing_tag = "LAGGING_CATCHUP"
                    elif spot >= donch_50_hi * 0.97:
                        pricing_tag = "BACKLOG_BREAKOUT"
                    else:
                        pricing_tag = "WATCHLIST_BASE"

                    diff_bonus = 14.0 if q10_entry else 4.0
                    alpha_bonus = min(8.0, max(0.0, alpha_vs_t1 * 0.6))
                    press_bonus = min(10.0, enr["pressure_score"] * 0.12)
                    raw_sc = 42.0 + diff_bonus + alpha_bonus + press_bonus + min(10.0, max(0.0, fred_yoy_avg * 1.1)) + (6.0 if ism_spread > 0 else 1.5) + (gdelt_score * 0.06)

                    actionable_dir = (
                        f"Pair Hedge: Long {tk} above ${round(float(s.tail(20).mean()), 2)} / Short {t1_etf} ({alpha_vs_t1:+.1f}% 20D Alpha)"
                        if macro_throttle <= 0.5
                        else f"Accumulate Tier-2 supplier above ${round(float(s.tail(20).mean()), 2)} (Confirm: {', '.join(enr['confirmation_tickers'])})"
                    )
                    summary = (
                        f"{tk} ({pricing_tag.replace('_', ' ').title()}) supplies Tier-2/3 bottlenecks in {enr['title']} (BEA {enr['bea_io_code']}, Cluster Pressure {enr['pressure_score']:.0f}/100). "
                        f"Posting {alpha_vs_t1:+.1f}% 20D Margin-Transfer Alpha vs Tier-1 benchmark ${t1_etf} in a {base_comp_60d:.0f}% 60D range ({rng_pos:.0f}% 52W) with {enr['fred_drivers'][0]} ({fred_yoy_avg:+.1f}% YoY)."
                    )
                    cluster_items.append(
                        _build_scorecard(
                            ticker=tk,
                            name=f"{tk} ({enr['title'].split('&')[0].strip()} Supplier)",
                            asset_class="Supply-Chain Bottleneck Equity",
                            algo_code="S4",
                            algo_label="S4 • Lazy Prices & BEA Bottleneck",
                            theme=enr["title"],
                            order_tier="2nd Order",
                            close_s=s,
                            spy_s=spy_s,
                            raw_score=raw_sc,
                            macro_boost=_macro_boost(is_bull_cyclical=True),
                            macro_throttle=macro_throttle,
                            plain_english_summary=summary,
                            actionable_direction=actionable_dir,
                            invalidation_stop=f"Close below 60d base support ${round(low_60, 2)}",
                            vol_s=v_s,
                            metric_tags=["BEA I-O", "ASC 280", "MARGIN TRANSFER"],
                            extra_fields={
                                "bottleneck_cluster": cid,
                                "cluster_title": enr["title"],
                                "cluster_pressure_score": enr["pressure_score"],
                                "cluster_stage": enr["lifecycle_stage"],
                                "tier1_benchmark_etf": t1_etf,
                                "margin_transfer_alpha_20d_pct": alpha_vs_t1,
                                "base_compression_60d_pct": base_comp_60d,
                                "pricing_power_tag": pricing_tag,
                                "has_10q_diff": bool(q10_entry),
                                "10q_diff_summary": (q10_entry or {}).get("summary"),
                                "10q_file_date": (q10_entry or {}).get("file_date"),
                                "10q_matched_terms": (q10_entry or {}).get("matched_terms") or [],
                            },
                        )
                    )
                cluster_items.sort(key=lambda x: x["outlier_score"], reverse=True)
                candidates_by_cluster[cid] = cluster_items[:3]

            diverse_out: List[Dict[str, Any]] = []
            for slot in range(3):
                for enr in enriched_clusters:
                    c_list = candidates_by_cluster.get(enr["cluster_id"]) or []
                    if slot < len(c_list):
                        diverse_out.append(c_list[slot])
            diverse_out.sort(key=lambda x: x["outlier_score"], reverse=True)
            return diverse_out[:18]

        s1_ideas = _isolate_scanner("S1", _scan_s1)
        s2_ideas = _isolate_scanner("S2", _scan_s2)
        s3_ideas = _isolate_scanner("S3", _scan_s3)
        s4_candidates = _isolate_scanner("S4", _scan_s4)
        s4_ideas = s4_candidates[:8]

        # S5: Cross-Asset Fair-Value Dislocation & Catch-Up Gaps (Reads cross_asset_alpha_master_v1, zero duplicate regressions)
        caa_payload: Dict[str, Any] = {}
        try:
            caa_payload = StockCompressedStore.get_macro_liquidity_payload(
                "cross_asset_alpha_master_v1", max_age_seconds=12 * 3600
            ) or {}
            if (not caa_payload or not caa_payload.get("fair_value_gap_matrix")) and force_network is not False:
                try:
                    from app.quant_engine.cross_asset_alpha_engine import CrossAssetAlphaEngine
                except ImportError:
                    from backend.app.quant_engine.cross_asset_alpha_engine import CrossAssetAlphaEngine
                caa_payload = CrossAssetAlphaEngine.build_payload(
                    force_refresh=False, force_network=force_network, precomputed_gms=gms
                )
            feed_diag["cross_asset_alpha"] = {
                "status": "ok",
                "matrix_rows": len(caa_payload.get("fair_value_gap_matrix") or []),
            }
        except Exception as e:
            feed_diag["cross_asset_alpha"] = {"status": "error", "error": str(e)}

        def _scan_s5() -> List[Dict[str, Any]]:
            out: List[Dict[str, Any]] = []
            matrix = caa_payload.get("fair_value_gap_matrix") or []
            for row in matrix:
                reg_st = str(row.get("regime_status") or "")
                gap_z = _safe_float(row.get("gap_z_score"), 0.0)
                r_sq = _safe_float(row.get("r_squared"), 0.0)
                # Strict Gate: |gap_z| >= 1.5 AND r_squared >= 0.55 (never admit REGIME_BREAK_IGNORE)
                if reg_st not in ("ACTIONABLE_GAP_LONG", "ACTIONABLE_GAP_SHORT"):
                    continue
                if abs(gap_z) < 1.5 or r_sq < 0.55:
                    continue

                tk = str(row.get("ticker") or "").upper()
                is_sh = (reg_st == "ACTIONABLE_GAP_SHORT")
                actual_px = _safe_float(row.get("actual_price"), 0.0)
                fv_px = _safe_float(row.get("fair_value_price"), actual_px)
                gap_pct = _safe_float(row.get("gap_pct"), 0.0)
                drivers = ", ".join(row.get("top_drivers") or []) or "Cross-Asset Factors"
                cftc_v = str(row.get("cftc_valve") or "NON_COT")
                opt_v = str(row.get("options_valve") or "EQUITY_ONLY")

                # 0-100 Spec Score Breakdown: Gap (0-35) + R^2 (0-25) + CFTC (0-20) + Options/OPEX (0-20)
                gap_pts = min(35.0, max(15.0, (abs(gap_z) / 3.0) * 35.0))
                r2_pts = min(25.0, max(10.0, ((r_sq - 0.45) / 0.50) * 25.0))
                cftc_pts = 20.0 if cftc_v == "FUEL_ALIGNED" else (2.0 if cftc_v == "CROWDING_WARNING" else 10.0)
                opt_pts = 18.0 if opt_v == "UNPINNED_ACCELERATOR" else (8.0 if opt_v == "PINNED_UNTIL_OPEX" else 10.0)
                total_conv = min(98.0, gap_pts + r2_pts + cftc_pts + opt_pts)

                s_px = closes_df[tk].dropna().astype(float) if (tk in closes_df.columns and len(closes_df[tk].dropna()) >= 40) else None
                if s_px is not None:
                    v_s = volumes_df[tk].dropna() if (not volumes_df.empty and tk in volumes_df.columns) else pd.Series(dtype=float)
                    est_atr = max(float(s_px.iloc[-1]) * 0.018, float(s_px.diff().abs().tail(14).mean() or 1.0))
                    stop_px = round(actual_px + 1.5 * est_atr if is_sh else max(0.01, actual_px - 1.5 * est_atr), 2)
                    summary = (
                        f"${tk} trades {gap_z:+.2f}σ ({gap_pct:+.1f}%) vs cross-asset Ridge Fair Value ${fv_px:.2f} (R²={r_sq:.2f}), driven by {drivers}. "
                        f"CFTC valve is `{cftc_v}` and OPEX valve is `{opt_v}`; mean reversion targets ${fv_px:.2f} while an R² drop < 0.45 invalidates correlation."
                    )
                    card = _build_scorecard(
                        ticker=tk,
                        name=f"{tk} Cross-Asset Dislocation",
                        asset_class="Cross-Asset Gap Setup",
                        algo_code="S5",
                        algo_label="S5 • Cross-Asset Gap",
                        theme="Fair-Value Catch-Up Dislocation",
                        order_tier="1st Order",
                        close_s=s_px,
                        spy_s=spy_s,
                        raw_score=max(35.0, total_conv - 10.0),
                        macro_boost=_macro_boost(is_bull_cyclical=(not is_sh), is_short_idea=is_sh),
                        macro_throttle=macro_throttle,
                        plain_english_summary=summary,
                        actionable_direction=(
                            f"{'Defined-Risk Put Spread / Short' if is_sh else 'Tactical Long / Call Spread'} targeting Fair Value ${fv_px:.2f} ({abs(gap_pct):.1f}% catch-up)"
                        ),
                        invalidation_stop=f"Close {'above' if is_sh else 'below'} 1.5x ATR stop ${stop_px:.2f} or Model R² < 0.45",
                        vol_s=v_s,
                        metric_tags=["FAIR_VALUE_GAP", "PCA", "R_SQUARED"],
                        is_short=is_sh,
                        extra_fields={
                            "fair_value_price": fv_px,
                            "gap_pct": gap_pct,
                            "gap_z_score": gap_z,
                            "r_squared": r_sq,
                            "cftc_valve": cftc_v,
                            "options_valve": opt_v,
                            "top_drivers": row.get("top_drivers") or [],
                        },
                    )
                    # Anchor target cleanly to Cross-Asset Fair Value & 1.5x ATR stop
                    card["risk_levels"] = {"profit_target": round(fv_px, 2), "stop_loss": stop_px}
                else:
                    est_atr = max(0.5, actual_px * 0.022)
                    stop_px = round(actual_px + 1.5 * est_atr if is_sh else max(0.01, actual_px - 1.5 * est_atr), 2)
                    card = {
                        "ticker": f"${tk}",
                        "raw_ticker": tk,
                        "name": f"{tk} Cross-Asset Dislocation",
                        "asset_class": "Cross-Asset Gap Setup",
                        "algorithm": "S5",
                        "algorithm_label": "S5 • Cross-Asset Gap",
                        "theme": "Fair-Value Catch-Up Dislocation",
                        "order_tier": "1st Order",
                        "live_price": round(actual_px, 2),
                        "outlier_score": round(total_conv, 1),
                        "conviction_tier": "TIER1" if total_conv >= 70.0 else "TIER2",
                        "is_short": is_sh,
                        "fair_value_price": fv_px,
                        "gap_pct": gap_pct,
                        "gap_z_score": gap_z,
                        "r_squared": r_sq,
                        "cftc_valve": cftc_v,
                        "options_valve": opt_v,
                        "top_drivers": row.get("top_drivers") or [],
                        "risk_levels": {"profit_target": round(fv_px, 2), "stop_loss": stop_px},
                        "metric_tags": ["FAIR_VALUE_GAP", "PCA", "R_SQUARED"],
                        "plain_english_summary": (
                            f"${tk} trades {gap_z:+.2f}σ ({gap_pct:+.1f}%) vs cross-asset Fair Value ${fv_px:.2f} (R²={r_sq:.2f}), driven by {drivers}."
                        ),
                        "actionable_direction": f"{'Short / Put Spread' if is_sh else 'Long / Call Spread'} targeting Fair Value ${fv_px:.2f}",
                        "invalidation_stop": f"Close {'above' if is_sh else 'below'} 1.5x ATR stop ${stop_px:.2f} or Model R² < 0.45",
                    }
                out.append(card)
            out.sort(key=lambda x: x["outlier_score"], reverse=True)
            return out[:8]

        s5_ideas = _isolate_scanner("S5", _scan_s5)

        # S6: CTA Trend + Carry (12 IBKR Micro Futures)
        def _scan_s6() -> List[Dict[str, Any]]:
            out: List[Dict[str, Any]] = []
            for mkt in (cta_payload.get("markets") or []):
                sig = str(mkt.get("cta_signal") or "NEUTRAL")
                if sig in ("NEUTRAL", "DATA_UNAVAILABLE"):
                    continue
                etf_tk = str(mkt.get("etf_proxy") or "").upper()
                if etf_tk not in closes_df.columns or len(closes_df[etf_tk].dropna()) < 40:
                    continue
                s = closes_df[etf_tk].dropna().astype(float)
                is_sh = bool(mkt.get("is_short"))
                t_sc = _safe_float(mkt.get("trend_score"), 0.0)
                c_ann = mkt.get("carry_ann_pct")
                c_txt = f"{float(c_ann):+.2f}% ann ({mkt.get('carry_status')})" if c_ann is not None else "Carry UNAVAILABLE (Trend-only)"
                summary = (
                    f"IBKR Micro ${mkt['micro_symbol']} (proxy ${etf_tk}) signals {sig.replace('_', ' ')}: "
                    f"Vol-normalized Trend {t_sc:+.2f}, {c_txt}. Risk-parity sizing: {mkt.get('ibkr_micro_contracts_per_100k')} contracts per $100k NAV (1% risk to 3x ATR stop ${mkt.get('chandelier_stop_3atr')})."
                )
                out.append(
                    _build_scorecard(
                        ticker=etf_tk,
                        name=f"{mkt['micro_symbol']} • {mkt['name']}",
                        asset_class=f"IBKR Micro Futures ({mkt['asset_class']})",
                        algo_code="S6",
                        algo_label=f"S6 • CTA {sig.replace('_', ' ').title()}",
                        theme=f"CTA {mkt['asset_class']} Trend+Carry",
                        order_tier="1st Order",
                        close_s=s,
                        spy_s=spy_s,
                        raw_score=float(mkt.get("conviction_score") or 62.0),
                        macro_boost=_macro_boost(is_bull_cyclical=(not is_sh), is_commodity=(mkt["asset_class"] in ("Metals", "Energy")), is_short_idea=is_sh),
                        macro_throttle=macro_throttle,
                        plain_english_summary=summary,
                        actionable_direction=f"Trade {mkt.get('ibkr_micro_contracts_per_100k')}x ${mkt['micro_symbol']} {'Short' if is_sh else 'Long'} / ${etf_tk}",
                        invalidation_stop=f"3x ATR Chandelier Stop at ${mkt.get('chandelier_stop_3atr')} ({mkt.get('futures_ticker')})",
                        metric_tags=["CTA TREND", "CARRY", mkt["micro_symbol"]],
                        is_short=is_sh,
                        extra_fields={
                            "micro_symbol": mkt["micro_symbol"],
                            "cta_trend_score": t_sc,
                            "cta_carry_ann_pct": c_ann,
                            "cta_carry_status": mkt.get("carry_status"),
                            "ibkr_micro_contracts_per_100k": mkt.get("ibkr_micro_contracts_per_100k"),
                            "chandelier_stop_3atr": mkt.get("chandelier_stop_3atr"),
                        },
                    )
                )
            out.sort(key=lambda x: x["outlier_score"], reverse=True)
            return out[:8]

        s6_ideas = _isolate_scanner("S6", _scan_s6)

        # S7: FactorWatch Point-in-Time Revisions Breadth
        def _scan_s7() -> List[Dict[str, Any]]:
            if str(rev_payload.get("status") or "").startswith("WARMING_UP"):
                return []
            out: List[Dict[str, Any]] = []
            cands = [(r, False) for r in (rev_payload.get("top_upward_revisions") or [])[:5]] + [
                (r, True) for r in (rev_payload.get("top_downward_revisions") or [])[:5]
            ]
            for r, is_sh in cands:
                tk = str(r.get("ticker") or "").upper()
                if tk not in closes_df.columns or len(closes_df[tk].dropna()) < 40:
                    continue
                s = closes_df[tk].dropna().astype(float)
                eps_5 = _safe_float(r.get("eps_5d_chg_pct"), 0.0)
                raw_sc = min(84.0, 56.0 + abs(eps_5) * 4.5)
                summary = (
                    f"${tk} ({r.get('sector')}, {r.get('analyst_count')} analysts) saw FY1 EPS estimate revise {eps_5:+.2f}% over 5 trading days "
                    f"(FY1 ${r.get('fy1_eps')}, 20D {r.get('eps_20d_chg_pct') if r.get('eps_20d_chg_pct') is not None else 'N/A'}%)."
                )
                out.append(
                    _build_scorecard(
                        ticker=tk,
                        name=f"{tk} Revisions Momentum",
                        asset_class=f"US Equity ({r.get('sector')})",
                        algo_code="S7",
                        algo_label="S7 • Revisions Breadth",
                        theme=str(r.get("sector") or "Consensus Revisions"),
                        order_tier="1st Order",
                        close_s=s,
                        spy_s=spy_s,
                        raw_score=raw_sc,
                        macro_boost=_macro_boost(is_bull_cyclical=(not is_sh), is_short_idea=is_sh),
                        macro_throttle=macro_throttle,
                        plain_english_summary=summary,
                        actionable_direction=f"{'Short / Put Spread on Estimate Cuts' if is_sh else 'Long on Upward FY1 Estimate Revisions'}",
                        invalidation_stop=f"Close {'above' if is_sh else 'below'} 20d pivot",
                        metric_tags=["EPS REV", "CONSENSUS"],
                        is_short=is_sh,
                        extra_fields={"eps_5d_chg_pct": eps_5, "analyst_count": r.get("analyst_count")},
                    )
                )
            out.sort(key=lambda x: x["outlier_score"], reverse=True)
            return out[:8]

        s7_ideas = _isolate_scanner("S7", _scan_s7)

        # S8: Phase 5B Capital Flows & PFE Super-Nodes (with SignalLedger logging for score >= 75)
        def _scan_s8() -> List[Dict[str, Any]]:
            out: List[Dict[str, Any]] = []
            cf_sn = StockCompressedStore.get_macro_liquidity_payload("capital_flows_regime_master_v1", max_age_seconds=7 * 86400)
            if not isinstance(cf_sn, dict):
                return out
            regime_lbl = cf_sn.get("rotation_regime") or "TRANSITION_MIXED"
            cands = list((cf_sn.get("pfe_leaders") or [])[:12]) + list((cf_sn.get("crowded_exits") or [])[:6])
            seen_s8: Set[str] = set()
            today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")

            for r in cands:
                tk = str(r.get("ticker") or "").upper()
                if not tk or tk in seen_s8:
                    continue
                seen_s8.add(tk)
                is_sh = bool(r.get("is_short_candidate"))
                if is_sh and r.get("short_blocked_htb"):
                    continue
                if tk not in closes_df.columns:
                    continue
                s = closes_df[tk].dropna().astype(float)
                if len(s) < 20:
                    continue
                px_val = _safe_float(s.iloc[-1])
                if px_val <= 0:
                    continue
                v_s = volumes_df[tk].dropna() if (not volumes_df.empty and tk in volumes_df.columns) else None
                sc_val = float(r.get("pairing_score") or 55.0)
                pfe_v = r.get("pfe_5d_pct_adv")
                crowd_v = r.get("crowd_ratio_pct")
                disp_v = r.get("iv_dispersion_pts")
                summary = (
                    f"{regime_lbl} • {r.get('eisman_bucket')} • PFE {pfe_v}% ADV, "
                    f"Crowd {crowd_v if crowd_v is not None else 'N/A'}% float, "
                    f"IV Disp {disp_v if disp_v is not None else 'N/A'} pts vs {r.get('primary_sector_etf')}."
                )
                out.append(
                    _build_scorecard(
                        ticker=tk,
                        name=f"{tk} ({r.get('eisman_bucket', 'EQUITY')})",
                        asset_class="US_EQUITY",
                        algo_code="S8",
                        algo_label="S8 • Capital Flows & PFE",
                        theme=f"Capital Flows ({r.get('eisman_bucket') or 'EQUITY'})",
                        order_tier="1st Order",
                        close_s=s,
                        spy_s=spy_s,
                        vol_s=v_s,
                        raw_score=sc_val,
                        macro_boost=0,
                        macro_throttle=macro_throttle,
                        plain_english_summary=summary,
                        actionable_direction=str(r.get("ibkr_structure") or ("Defined-Risk Put Debit Spread" if is_sh else "Shares / Bull Call Spread")),
                        invalidation_stop=f"Close {'above' if is_sh else 'below'} 20D pivot or ETF flow reversal",
                        metric_tags=["CAPITAL_FLOWS_PFE", str(r.get("eisman_bucket") or "")],
                        is_short=is_sh,
                        extra_fields={
                            "pfe_5d_pct_adv": pfe_v,
                            "crowd_ratio_pct": crowd_v,
                            "iv_dispersion_pts": disp_v,
                            "pairing_score": sc_val,
                            "overlap_count_2pct": r.get("overlap_count_2pct"),
                        },
                    )
                )

                if sc_val >= 75.0:
                    try:
                        from app.db import SessionLocal as _SL
                        from app.models.db_models import SignalLedger as _SigL
                        with _SL() as _sdb:
                            exists = (
                                _sdb.query(_SigL.id)
                                .filter_by(signal_date=today_str, engine_source="CAPITAL_FLOWS_PFE", ticker=tk)
                                .first()
                            )
                            if not exists:
                                _sdb.add(
                                    _SigL(
                                        signal_date=today_str,
                                        engine_source="CAPITAL_FLOWS_PFE",
                                        ticker=tk,
                                        direction="SHORT" if is_sh else "LONG",
                                        ibkr_structure=str(r.get("ibkr_structure") or ""),
                                        entry_price=round(px_val, 2),
                                        stop_price=round(px_val * (1.07 if is_sh else 0.93), 2),
                                        risk_budget_pct=1.0,
                                        regime_at_entry=str(regime_lbl)[:64],
                                        circuit_breaker_at_entry=str(cb_status)[:16],
                                        outcome_status="OPEN",
                                    )
                                )
                                _sdb.commit()
                    except Exception as log_err:
                        logger.debug(f"[TradeIdeas2] SignalLedger S8 log note for {tk}: {log_err}")

            out.sort(key=lambda x: x["outlier_score"], reverse=True)
            return out[:10]

        s8_ideas = _isolate_scanner("S8", _scan_s8)

        # L1: Capital Cycle 3.0 + No-Dilution + Open-Market Form 4 Cluster
        if isinstance(capcycle_sectors, dict):
            contraction_secs = {
                str(sec_k).lower()
                for sec_k, sec_v in capcycle_sectors.items()
                if any(tag in str(sec_v).upper() for tag in ("CONTRACT", "SCARCE", "STARVED"))
            }
        elif isinstance(capcycle_sectors, list):
            contraction_secs = {
                str(sec_row.get("sector", "")).lower()
                for sec_row in capcycle_sectors
                if any(
                    tag in str(sec_row.get("regime", sec_row.get("capcycle_state", ""))).upper()
                    for tag in ("CONTRACT", "SCARCE", "STARVED")
                )
            }
        else:
            contraction_secs = set()

        def _scan_l1() -> List[Dict[str, Any]]:
            out: List[Dict[str, Any]] = []
            seen_l1: Set[str] = set()
            for cl in form4_clusters:
                tk = str(cl.get("ticker", "")).upper()
                if not tk or tk in seen_l1 or tk not in closes_df.columns:
                    continue
                s = closes_df[tk].dropna().astype(float)
                if len(s) < 70:
                    continue
                v_s = volumes_df[tk].dropna() if (not volumes_df.empty and tk in volumes_df.columns) else pd.Series(dtype=float)
                low_20 = float(s.tail(20).min())
                low_60 = float(s.tail(60).min())
                donch_45 = float(s.iloc[-46:-1].max())
                rvol_5 = (float(v_s.tail(5).mean()) / max(1.0, float(v_s.tail(50).mean()))) if len(v_s) >= 25 else 1.4
                _, _, bull_macd, _ = _weekly_macd_state(s)
                if not (low_20 >= low_60 * 0.99 and (float(s.iloc[-1]) >= donch_45 * 0.90 or bull_macd)):
                    continue

                sec_gates = _get_sec_fundamental_gates(tk, allow_fetch=False)
                if not (sec_gates["no_dilution_pass"] and sec_gates["solvency_pass"]):
                    continue

                seen_l1.add(tk)
                sec_name = eq_meta.get(tk, {}).get("sector", "Cyclical Turnaround")
                cap_bonus = 14.0 if sec_name.lower() in contraction_secs else 6.0
                opt_info = _get_optional_options_overlay(tk, float(s.iloc[-1]), force_network=False)
                raw_sc = 50.0 + cap_bonus + min(14.0, cl.get("insiders_count", 2) * 4.0) + (8.0 if rvol_5 >= 1.5 else 3.0)
                summary = (
                    f"{tk} logged {cl.get('insiders_count', 2)} open-market Form 4 Code P insider purchases (${int(cl.get('total_usd_value', 150000)):,}, zero 10b5-1) while maintaining non-dilutive share count and positive solvency. "
                    f"Sustaining higher-low accumulation above ${low_20:.2f} with weekly MACD turn confirms Capital Cycle turnaround; breaking below ${low_60:.2f} invalidates."
                )
                out.append(
                    _build_scorecard(
                        ticker=tk,
                        name=cl.get("company_name", tk),
                        asset_class="Turnaround Equity",
                        algo_code="L1",
                        algo_label="L1 • Capital Cycle & Insiders",
                        theme=f"Insider Cluster ({sec_name})",
                        order_tier="1st Order",
                        close_s=s,
                        spy_s=spy_s,
                        raw_score=raw_sc,
                        macro_boost=_macro_boost(is_bull_cyclical=True),
                        macro_throttle=macro_throttle,
                        plain_english_summary=summary,
                        actionable_direction=f"Accumulate Form 4 cluster pivot above ${low_20:.2f} (RVOL {rvol_5:.2f}x)",
                        invalidation_stop=f"Close below 60d higher-low base ${low_60:.2f}",
                        vol_s=v_s,
                        options_info=opt_info,
                        metric_tags=["FORM 4 P", "VCP", "RVOL"],
                    )
                )
            out.sort(key=lambda x: x["outlier_score"], reverse=True)
            return out[:6]

        # L2: 35 Global Country ETF Mean-Reversion + Commodity Terms-of-Trade + OECD CLI
        # STRICTLY NO compute_live_15_country_quads() and NO 200d SMA trigger!
        def _scan_l2() -> List[Dict[str, Any]]:
            out: List[Dict[str, Any]] = []
            for c_spec in (universe.get("countries_35") or COUNTRY_35_ETF_UNIVERSE):
                tk = c_spec["ticker"]
                if tk not in closes_df.columns:
                    continue
                s = closes_df[tk].dropna().astype(float)
                if len(s) < 95:
                    continue
                v_s = volumes_df[tk].dropna() if (not volumes_df.empty and tk in volumes_df.columns) else pd.Series(dtype=float)

                spot = float(s.iloc[-1])
                hi_3y = float(s.max())
                dd_pct = ((spot / hi_3y) - 1.0) * 100.0 if hi_3y > 0 else 0.0
                base_width = ((float(s.tail(90).max()) / max(1e-6, float(s.tail(90).min()))) - 1.0) * 100.0
                gate1 = (dd_pct <= -10.0) or (base_width <= 22.0)

                low_20 = float(s.tail(20).min())
                low_60 = float(s.tail(60).min())
                ema50 = float(s.ewm(span=50, adjust=False).mean().iloc[-1])
                donch_45 = float(s.iloc[-46:-1].max()) if len(s) >= 50 else float(s.iloc[:-1].max())
                gate2 = (low_20 >= low_60 * 0.99) and (spot >= ema50 or spot >= donch_45 * 0.97)
                if not (gate1 and gate2):
                    continue

                if c_spec.get("is_commodity_exporter") and c_spec.get("commodity_export_proxies"):
                    proxy_rets = []
                    for px in c_spec["commodity_export_proxies"]:
                        if px in closes_df.columns and len(closes_df[px].dropna()) >= 65:
                            ps = closes_df[px].dropna().astype(float)
                            proxy_rets.append(((float(ps.iloc[-1]) / float(ps.iloc[-63])) - 1.0) * 100.0)
                    avg_tot = float(np.mean(proxy_rets)) if proxy_rets else 0.0
                    tot_pts = float(np.clip(12.0 + avg_tot * 1.4, 2.0, 25.0))
                else:
                    tot_pts = 12.0

                iso = c_spec.get("iso3", "")
                oecd_row = oecd_by_iso.get(iso)
                if oecd_row:
                    cli_chg = _safe_float(oecd_row.get("chg_3m"), 0.0)
                    cli_pts = 22.0 if (oecd_row.get("rising_3m") and oecd_row.get("above_100")) else (17.0 if oecd_row.get("rising_3m") else 8.0)
                    cli_label = f"OECD CLI {oecd_row.get('cli_level', 100)} ({cli_chg:+.2f} 3M)"
                else:
                    cli_pts = float(np.clip(oecd_global_diff * 0.22, 6.0, 20.0))
                    cli_label = f"Global OECD CLI Diffusion {oecd_global_diff:.0f}%"

                rvol_5 = (float(v_s.tail(5).mean()) / max(1.0, float(v_s.tail(50).mean()))) if len(v_s) >= 25 else 1.15
                opt_info = {"optionable": False, "source": "Cash/Index ETF"}
                skew_pts = 0.0
                if c_spec.get("is_liquid_options_tier"):
                    opt_info = _get_optional_options_overlay(tk, spot, force_network=False)
                    if opt_info["optionable"]:
                        skew_pts = 8.0 if opt_info.get("skew_25d", 0.0) < 4.0 else 4.0
                rvol_skew_pts = min(20.0, max(5.0, (rvol_5 * 8.0) + skew_pts))

                runway_pts = float(np.clip(abs(dd_pct) * 0.45, 4.0, 15.0))
                usd_pts = 13.0 if uup_weak else 5.0
                total_l2 = tot_pts + cli_pts + rvol_skew_pts + runway_pts + usd_pts

                summary = (
                    f"{tk} ({c_spec['country']}) reclaimed its 50d EMA (${ema50:.2f}) / Donchian base from {dd_pct:+.1f}% off highs with {cli_label} and Terms-of-Trade score {tot_pts:.0f}/25. "
                    f"Continued USD softness ($UUP {'< 50d EMA' if uup_weak else 'watch'}) sustains international mean reversion; losing ${low_20:.2f} higher-low cancels entry."
                )
                out.append(
                    _build_scorecard(
                        ticker=tk,
                        name=f"{c_spec['country']} ETF",
                        asset_class="Global Country ETF",
                        algo_code="L2",
                        algo_label="L2 • Country Mean-Reversion",
                        theme="Ex-US Mean Reversion & ToT" if c_spec["is_commodity_exporter"] else "Global Equity Re-Rating",
                        order_tier="1st Order",
                        close_s=s,
                        spy_s=spy_s,
                        raw_score=min(85.0, total_l2 * 0.85),
                        macro_boost=_macro_boost(is_commodity=bool(c_spec["is_commodity_exporter"])),
                        macro_throttle=macro_throttle,
                        plain_english_summary=summary,
                        actionable_direction=f"Accumulate above 50d EMA ${ema50:.2f} (ToT: {', '.join(c_spec['commodity_export_proxies'][:2]) or 'OECD CLI'})",
                        invalidation_stop=f"Close below 20d higher low ${low_20:.2f}",
                        vol_s=v_s,
                        options_info=opt_info,
                        metric_tags=["OECD CLI", "DONCHIAN", "RVOL"],
                    )
                )
            out.sort(key=lambda x: x["outlier_score"], reverse=True)
            return out[:6]

        # L3: Spin-Off & Index-Deletion Orphan Lifecycle Watchlist (3-Stage Alarms)
        form4_by_tk = {c["ticker"]: c for c in form4_clusters}

        def _scan_l3() -> List[Dict[str, Any]]:
            out: List[Dict[str, Any]] = []
            dedup_spinoffs: Dict[str, Dict[str, Any]] = {}
            for sp in spinoffs:
                tk = str(sp.get("ticker", "")).upper().strip()
                if not tk:
                    continue
                prev = dedup_spinoffs.get(tk)
                if prev is None or str(sp.get("file_date", "")) >= str(prev.get("file_date", "")):
                    dedup_spinoffs[tk] = sp

            for tk, sp in dedup_spinoffs.items():
                has_form4 = tk in form4_by_tk
                has_13d = tk in activists
                s = closes_df[tk].dropna().astype(float) if tk in closes_df.columns else pd.Series(dtype=float)

                if len(s) < 20:
                    # Pre-distribution SEC Form 10 registrant (not yet trading regular-way) -> Stage WATCH card
                    f_form = str(sp.get("form") or "10-12B")
                    f_date = str(sp.get("file_date") or "Recent")
                    sc_watch = 66.0 if (has_form4 or has_13d) else 58.0
                    out.append({
                        "ticker": f"${tk}",
                        "raw_ticker": tk,
                        "name": sp.get("company_name", tk),
                        "asset_class": "Spin-Off Registration (Pre-Split)",
                        "algorithm": "L3",
                        "algorithm_label": "L3 • Spin-Off (WATCH)",
                        "theme": "Spin-Off & Index Deletion",
                        "order_tier": "2nd Order",
                        "live_price": 0.0,
                        "pre_trading": True,
                        "outlier_score": sc_watch,
                        "conviction_tier": "TIER2",
                        "flashing_alarm": "WATCH",
                        "spinoff_stage": "WATCH",
                        "file_date": f_date,
                        "form": f_form,
                        "has_activist_13d": has_13d,
                        "has_insider_form4": has_form4,
                        "metric_tags": ["FORM 10", "VWAP", "13D/13G"],
                        "plain_english_summary": (
                            f"{tk} ({sp.get('company_name', tk)}) filed SEC {f_form} on {f_date} ({sp.get('source', 'SEC EDGAR')}). "
                            f"Currently in Pre-Distribution `WATCH` status awaiting Day-1 regular-way separation and index-deletion supply exhaustion."
                        ),
                        "actionable_direction": "Track when-issued / Day-1 trading; wait for forced-selling volume decay & Anchored VWAP reclaim",
                        "invalidation_stop": "Cancel watch if separation is withdrawn or Net Debt/EBITDA exceeds 3.5x",
                        "is_short": False,
                    })
                    continue

                v_s = volumes_df[tk].dropna() if (not volumes_df.empty and tk in volumes_df.columns) else pd.Series(dtype=float)

                sec_gates = _get_sec_fundamental_gates(tk, allow_fetch=False)
                if sec_gates["has_sec_data"] and (sec_gates["net_debt_to_ebitda"] >= 3.5 or not sec_gates["solvency_pass"]):
                    continue

                spot = float(s.iloc[-1])
                launch_vol_avg = float(v_s.head(10).mean()) if len(v_s) >= 10 else max(1.0, float(v_s.mean() or 1.0))
                curr_vol_avg = float(v_s.tail(5).mean()) if len(v_s) >= 5 else launch_vol_avg
                vol_decay_ratio = round(curr_vol_avg / max(1.0, launch_vol_avg), 2)
                float_turnover_pct = None

                if not v_s.empty and len(v_s) == len(s) and float(v_s.sum()) > 0:
                    avwap = float((s * v_s).sum() / v_s.sum())
                else:
                    avwap = float(s.mean())
                above_avwap = spot >= avwap

                forced_selling_done = vol_decay_ratio <= 0.70

                if has_form4 and above_avwap:
                    stage = "FLASHING_ALARM"
                    alarm = "GREEN_FLASHING"
                    raw_sc = 74.0
                elif has_form4 or has_13d:
                    stage = "FLASHING_ALARM"
                    alarm = "AMBER_PULSE"
                    raw_sc = 66.0
                elif forced_selling_done:
                    stage = "FORCED_SELLING"
                    alarm = None
                    raw_sc = 56.0
                else:
                    stage = "WATCH"
                    alarm = None
                    raw_sc = 46.0

                ft_str = f"{float(float_turnover_pct):.0f}% cumulative float turnover" if float_turnover_pct is not None else "post-split float turnover tracking"
                nd_val = sec_gates.get("net_debt_to_ebitda")
                nd_str = f"{float(nd_val):.1f}x" if nd_val is not None else "N/A"
                summary = (
                    f"{tk} ({sp.get('form', 'Form 10')}) is in Stage `{stage}` with {ft_str} and {vol_decay_ratio:.2f}x volume vs launch (Net Debt/EBITDA {nd_str}). "
                    f"Reclaiming Spin-Off Anchored VWAP (${avwap:.2f}) alongside insider Code P or 13D buying signals forced index-deletion supply exhaustion."
                )
                out.append(
                    _build_scorecard(
                        ticker=tk,
                        name=sp.get("company_name", tk),
                        asset_class="Spin-Off Orphan",
                        algo_code="L3",
                        algo_label=f"L3 • Spin-Off ({stage})",
                        theme="Spin-Off & Index Deletion",
                        order_tier="2nd Order",
                        close_s=s,
                        spy_s=spy_s,
                        raw_score=raw_sc,
                        macro_boost=_macro_boost(is_bull_cyclical=True),
                        macro_throttle=macro_throttle,
                        plain_english_summary=summary,
                        actionable_direction=f"Accumulate post-indiscriminate selling above Spin-Off VWAP ${avwap:.2f}",
                        invalidation_stop=f"Close below spin-off base low ${round(float(s.tail(25).min()), 2)}",
                        vol_s=v_s,
                        flashing_alarm=alarm,
                        metric_tags=["VWAP", "FORM 4 P", "13D/13G"],
                        extra_fields={
                            "spinoff_stage": stage,
                            "float_turnover_pct": float_turnover_pct,
                            "vol_decay_ratio": vol_decay_ratio,
                            "anchored_vwap": round(avwap, 2),
                            "has_activist_13d": has_13d,
                            "has_insider_form4": has_form4,
                            "file_date": sp.get("file_date"),
                            "net_debt_ebitda": sec_gates["net_debt_to_ebitda"],
                        },
                    )
                )
            out.sort(key=lambda x: x["outlier_score"], reverse=True)
            return out[:8]

        # L4: Commodity & Softs Super-Cycle Base Scanner (26 Commodities/FX)
        def _scan_l4() -> List[Dict[str, Any]]:
            out: List[Dict[str, Any]] = []
            for tk in comm_tickers:
                if tk not in closes_df.columns or tk == "UUP":
                    continue
                s = closes_df[tk].dropna().astype(float)
                if len(s) < 95:
                    continue
                v_s = volumes_df[tk].dropna() if (not volumes_df.empty and tk in volumes_df.columns) else pd.Series(dtype=float)

                spot = float(s.iloc[-1])
                hi_5 = float(s.max())
                lo_5 = float(s.min())
                rng_pct = ((spot - lo_5) / max(1e-6, hi_5 - lo_5)) * 100.0
                base_90 = s.tail(90)
                base_w = ((float(base_90.max()) / max(1e-6, float(base_90.min()))) - 1.0) * 100.0
                ema50 = float(s.ewm(span=50, adjust=False).mean().iloc[-1])
                _, _, bull_macd, _ = _weekly_macd_state(s)
                if not (rng_pct <= 45.0 and base_w <= 26.0 and (spot >= ema50 * 0.98 or bull_macd)):
                    continue

                cot_row = cot_by_tk.get(tk, {})
                comm_pctl = _safe_float(cot_row.get("percentile_3y"), 50.0)
                cot_pts = 16.0 if comm_pctl >= 65.0 else 8.0
                usd_pts = 12.0 if uup_weak else 4.0
                raw_sc = 46.0 + cot_pts + usd_pts + (10.0 if rng_pct <= 28.0 else 5.0)
                summary = (
                    f"{tk} sits in the bottom {rng_pct:.0f}% of its multi-year range after a {base_w:.0f}% base compression while turning up off its 50d EMA (${ema50:.2f}), supported by {comm_pctl:.0f}th pctl commercial COT. "
                    f"Persistent USD weakness ($UUP) and tighter physical inventories reinforce multi-quarter commodity super-cycle asymmetry; losing ${round(float(base_90.min()), 2)} resets the base."
                )
                out.append(
                    _build_scorecard(
                        ticker=tk,
                        name=cot_row.get("contract", tk),
                        asset_class="Commodity / Hard Asset",
                        algo_code="L4",
                        algo_label="L4 • Commodity Super-Cycle Base",
                        theme="Real Asset Supply Cycle",
                        order_tier="1st Order",
                        close_s=s,
                        spy_s=spy_s,
                        raw_score=raw_sc,
                        macro_boost=_macro_boost(is_commodity=True),
                        macro_throttle=macro_throttle,
                        plain_english_summary=summary,
                        actionable_direction=f"Core Long / Call Spread above 50d EMA ${ema50:.2f}",
                        invalidation_stop=f"Close below multi-month base floor ${round(float(base_90.min()), 2)}",
                        vol_s=v_s,
                        metric_tags=["COT", "DONCHIAN"],
                    )
                )
            out.sort(key=lambda x: x["outlier_score"], reverse=True)
            return out[:6]

        l1_ideas = _isolate_scanner("L1", _scan_l1)
        l2_ideas = _isolate_scanner("L2", _scan_l2)
        l3_ideas = _isolate_scanner("L3", _scan_l3)
        l4_ideas = _isolate_scanner("L4", _scan_l4)

        # ======================================================================
        # Dynamic Bottom-of-Section Actionable Verdicts & Next Trade Advisors
        # ======================================================================
        short_all = s1_ideas + s2_ideas + s3_ideas + s4_ideas + s5_ideas + s6_ideas + s7_ideas + s8_ideas
        long_all = l1_ideas + l2_ideas + l4_ideas

        # Phase 3 Module 3 Post-Enrichment: Attach IBKR Payoff Structure + IBKR Borrow Fee & Short-Squeeze Guard
        try:
            try:
                from app.ingestion.ibkr_borrow_client import IBKRBorrowClient
                from app.quant_engine.options_dual_clock import recommend_ibkr_payoff_structure
            except ImportError:
                from backend.app.ingestion.ibkr_borrow_client import IBKRBorrowClient
                from backend.app.quant_engine.options_dual_clock import recommend_ibkr_payoff_structure

            spy_surf_cached = StockCompressedStore.get_macro_liquidity_payload("options_lab_v7_SPY", max_age_seconds=24 * 3600) or {}
            base_obs_surface = spy_surf_cached.get("observable_surface") or {}

            for card in short_all + long_all + l3_ideas:
                raw_tk = str(card.get("raw_ticker") or "").upper()
                is_short_card = bool(card.get("is_short"))
                direction_str = "BEARISH" if is_short_card else "BULLISH"

                # 1. IBKR Borrow Fee & Short-Squeeze Block (>= 15%)
                borrow = IBKRBorrowClient.get_borrow_metrics(raw_tk) if raw_tk else None
                card["ibkr_borrow"] = borrow
                if is_short_card and isinstance(borrow, dict) and borrow.get("fee_rate_pct") is not None and float(borrow["fee_rate_pct"]) >= 15.0:
                    fee_val = float(borrow["fee_rate_pct"])
                    card["short_blocked_squeeze_risk"] = True
                    card["short_guard_flag"] = "CROWDED_SHORT_SQUEEZE_RISK"
                    card["actionable_direction"] = f"[BLOCKED: CROWDED_SHORT_SQUEEZE_RISK — IBKR Borrow Fee {fee_val:.2f}% >= 15%] Use Defined-Risk Put Spreads Only"
                    card["plain_english_summary"] = (
                        f"SHORT BLOCKED (CROWDED_SHORT_SQUEEZE_RISK): IBKR borrow fee is {fee_val:.2f}% annualized (>=15% threshold). "
                        + str(card.get("plain_english_summary") or "")
                    )
                else:
                    card["short_blocked_squeeze_risk"] = False
                    card["short_guard_flag"] = (
                        "HARD_TO_BORROW" if (isinstance(borrow, dict) and borrow.get("hard_to_borrow")) else (
                            "EASY_TO_BORROW" if isinstance(borrow, dict) else "DATA_UNAVAILABLE"
                        )
                    )

                # 2. Module 2 IBKR Payoff Structure Recommendation
                tk_surf = base_obs_surface
                if raw_tk in closes_df.columns and len(closes_df[raw_tk].dropna()) >= 60:
                    s_tk = closes_df[raw_tk].dropna().astype(float)
                    r_tk = np.log(s_tk / s_tk.shift(1)).dropna()
                    rv20_roll = (np.sqrt(252.0 * (r_tk ** 2).rolling(20).mean()) * 100.0).dropna().tail(252)
                    if not rv20_roll.empty:
                        curr_rv20 = float(rv20_roll.iloc[-1])
                        tk_surf = {
                            **base_obs_surface,
                            "rv_20d_pctile_1y": round(float((rv20_roll <= curr_rv20).mean() * 100.0), 1),
                        }
                card["ibkr_payoff_structure"] = recommend_ibkr_payoff_structure(tk_surf, direction_str, cb_status)
        except Exception as enrich_err:
            logger.debug(f"[TradeIdeas2] Phase 3 enrichment notice: {enrich_err}")

        top_short_tks = [x["ticker"] for x in sorted(short_all, key=lambda x: x["outlier_score"], reverse=True)[:3]]
        top_long_tks = [x["ticker"] for x in sorted(long_all, key=lambda x: x["outlier_score"], reverse=True)[:3]]
        top_s4_tks = [x["ticker"] for x in s4_candidates[:4]]

        section_advisors = {
            "short_horizon": {
                "plain_english_verdict": (
                    f"Under `{active_regime}` ({macro_ctx['hedgeye_monthly_quad']}, FCTI {macro_ctx['prometheus_fcti_z']:+.2f}σ {macro_ctx['prometheus_liquidity_state']}), "
                    f"the short-horizon engine flagged {len(s1_ideas)} coiled breakouts, {len(s2_ideas)} COT extremes, {len(s3_ideas)} LPPL climax shorts, {len(s4_ideas)} bottleneck setups, and {len(s5_ideas)} Cross-Asset Fair-Value Gaps."
                ),
                "next_outcomes_and_positioning": (
                    f"Deploy `1.0x` sizing on Tier-1 setups ({', '.join(top_short_tks) or 'selective leaders'}) ONLY when macro throttle ({macro_throttle:.2f}x) and FCTI remain supportive; "
                    f"if FCTI crosses above +0.75σ Tightening, pair long coiled breakouts with S3 defined-risk put spreads."
                ),
                "where_to_look_next": (
                    f"Watch `HYG` OAS spreads and `IWM` vs `QQQ` breadth to confirm {', '.join(top_short_tks) or 'S1/S2'} follow-through; "
                    f"if `MOVE` breaks above 115 or `SPY` loses gamma flip, prioritize S3 climax shorts and tighten 20d stops."
                ),
            },
            "long_horizon": {
                "plain_english_verdict": (
                    f"Secular discovery isolates {len(l1_ideas)} Capital Cycle insider clusters, {len(l2_ideas)} ex-US Country mean-reversions (driven by OECD CLI + Commodity Terms-of-Trade), "
                    f"and {len(l4_ideas)} multi-year Commodity Super-Cycle bases ({', '.join(top_long_tks) or 'awaiting trigger'})."
                ),
                "next_outcomes_and_positioning": (
                    f"Scale 6–12M allocations gradually on 50d EMA / Donchian reclaims while enforcing zero share-count dilution and positive solvency; "
                    f"hedge broad beta via $UUP strength triggers."
                ),
                "where_to_look_next": (
                    f"Watch `CPER`, `COPX`, and `FXA` to confirm `EWA`/`ECH`/`EWZ` country breakouts and `L4` hard-asset bases; "
                    f"if `$UUP` reclaims its 50d EMA with rising real 10Y yields, trim emerging-market exporter weightings."
                ),
            },
            "spinoff_watchlist": {
                "plain_english_verdict": (
                    f"SEC Form 10-12B & 13D/13G tracking shows {len(l3_ideas)} post-split orphan candidates across `WATCH`, `FORCED_SELLING`, and `FLASHING_ALARM` states "
                    f"({sum(1 for x in l3_ideas if x.get('flashing_alarm'))} active alarms)."
                ),
                "next_outcomes_and_positioning": (
                    "Avoid buying Day-1 index-deletion supply; wait for 40–60% cumulative float turnover exhaustion and <0.6x volume decay before entering on Anchored VWAP reclaim."
                ),
                "where_to_look_next": (
                    "Watch `IWM` vs parent sector ETF relative performance plus subsequent Form 4 Code P cluster filings; "
                    "an Amber Pulse upgrading to Green Flashing Alarm upon Anchored VWAP reclaim marks peak institutional accumulation."
                ),
            },
            "supply_chain_bottlenecks": {
                "plain_english_verdict": (
                    f"Composite Supply-Chain Pressure stands at {composite_pressure:.1f}/100 ({bn_regime_label}, Bullwhip: {bullwhip_quadrant}) with {tightening_fred_cnt}/{total_fred_cnt} FRED gauges tightening and ISM Orders−Inv at {ism_spread:+.1f}. "
                    f"Top active bottleneck is `{top_cluster_enr.get('title', 'Power & Grid')}` ({top_cluster_enr.get('pressure_score', 0):.0f}/100, {', '.join(top_s4_tks) or 'Tier-2 leaders'})."
                ),
                "next_outcomes_and_positioning": (
                    f"{rec_trade_stance}. Prioritize SEC 10-Q Pricing-Power Leaders and lagging catch-up suppliers in compressed 60d bases before crowded Tier-1 mega-caps."
                ),
                "where_to_look_next": (
                    f"Track `{top_cluster_enr.get('tier1_benchmark_etf', 'XLI')}` Margin-Transfer Alpha, `MNFCTRIRSA` Inventory-to-Sales velocity ({inv_sales_3m:+.1f}% 3M ann), `CAPUTLG335S` electrical capacity, and ocean freight (`PCU4831114831115`); "
                    f"if ISM Orders−Inv falls below 0 while Inventory-to-Sales rises, rotate out of cyclical bottlenecks."
                ),
            },
            "cta_and_revisions": {
                "plain_english_verdict": (
                    f"{cta_payload.get('advisor_summary', 'CTA Trend+Carry evaluated 12 IBKR Micro Futures.')} "
                    f"Revisions Breadth status: {rev_payload.get('status', 'WARMING_UP')}."
                ),
                "next_outcomes_and_positioning": (
                    "Size CTA setups strictly at 1.0% NAV risk to 3x ATR Chandelier Stops (`ibkr_micro_contracts_per_100k`) and apply Module 2 IBKR Payoff Structures; block shorts with borrow fees >= 15%."
                ),
                "where_to_look_next": (
                    "Cross-check High-Conviction Futures Trends (`MES`/`MGC`/`MCL`/`ZN`) against Module 1 Circuit Breaker (`SOFR-IORB`, `HY OAS`) before adding gross leverage."
                ),
            },
        }

        total_ideas = len(short_all) + len(long_all) + len(l3_ideas)
        elapsed = round(time.perf_counter() - t0, 2)
        payload = {
            "status": "ok",
            "refreshing": False,
            "as_of_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "compute_time_sec": elapsed,
            "macro_context": macro_ctx,
            "scanners": {
                "short_horizon": {
                    "s1_coiled_springs": s1_ideas,
                    "s2_cot_extremes": s2_ideas,
                    "s3_bubble_shorts": s3_ideas,
                    "s4_bottlenecks": s4_ideas,
                    "s5_cross_asset_gaps": s5_ideas,
                    "s6_cta_trend_carry": s6_ideas,
                    "s7_revisions_breadth": s7_ideas,
                    "s8_capital_flows_pfe": s8_ideas,
                    "all": short_all,
                },
                "long_horizon": {
                    "l1_capital_cycle_insiders": l1_ideas,
                    "l2_country_tot": l2_ideas,
                    "l4_commodity_bases": l4_ideas,
                    "all": long_all,
                },
                "spinoff_watchlist": l3_ideas,
            },
            "supply_chain_bottlenecks": {
                "bottleneck_regime": bottleneck_regime,
                "fred_gauges": list(bottleneck_fred.values()),
                "ism_gdelt": ism_gdelt,
                "bea_clusters": enriched_clusters,
                "bea_edges": bea_graph.get("edges") or [],
                "lazy_prices_10q_diffs": list(diffs_by_tk.values())[:24],
                "candidate_suppliers": s4_candidates,
            },
            "cftc_26_summary": cot_26,
            "cta_trend_carry": cta_payload,
            "revisions_breadth": rev_payload,
            "section_advisors": section_advisors,
            "counts": {
                "s1": len(s1_ideas),
                "s2": len(s2_ideas),
                "s3": len(s3_ideas),
                "s4": len(s4_ideas),
                "s5": len(s5_ideas),
                "s6": len(s6_ideas),
                "s7": len(s7_ideas),
                "s8": len(s8_ideas),
                "l1": len(l1_ideas),
                "l2": len(l2_ideas),
                "l3": len(l3_ideas),
                "l4": len(l4_ideas),
                "total": total_ideas,
            },
            "scanner_diagnostics": {
                "state": "ok" if total_ideas > 0 else "empty",
                "feeds": feed_diag,
                "scanners": scanner_diag,
                "last_build_error": cls._LAST_BUILD_ERROR,
            },
            "_cache_tier": "live_computed",
        }
        # Step 1 Archive Signal Harvest Enrichment (LPPL climax, Shareholder Yield, Physical Carry fallback)
        try:
            cls._enrich_with_archive_signals(payload)
        except Exception as harv_err:
            logger.debug(f"[TradeIdeas2] Archive harvest enrichment notice: {harv_err}")

        sanitized = _sanitize_floats(payload)

        # Protect healthy persisted DB caches from being overwritten by a transient 0-idea run
        if total_ideas > 0 or cls.get_cached_payload(allow_stale=True) is None:
            with _MEM_LOCK:
                _MEM_CACHE["payload"] = sanitized
                _MEM_CACHE["timestamp"] = time.time()

            try:
                StockCompressedStore.save_macro_liquidity_payload(_TI2_MASTER_CACHE_KEY, sanitized)
            except Exception as e:
                logger.debug(f"[TradeIdeas2] Master DB save notice: {e}")

        return sanitized

    @classmethod
    def _apply_commodities_carry_fallback(
        cls,
        cta_payload: Dict[str, Any],
        carry_feed: Dict[str, Any],
        s6_ideas: Optional[List[Dict[str, Any]]] = None,
    ) -> int:
        """
        Replaces UNAVAILABLE Yahoo F1/F2 commodity carry with verified Structure #1
        physical `rate_adjusted_carry_pct` & `curve_state` from `commodities_harvest_feed_v1`.
        """
        ranked = (carry_feed or {}).get("ranked_carry") or []
        if not ranked:
            return 0
        by_sym: Dict[str, Dict[str, Any]] = {}
        for row in ranked:
            if not isinstance(row, dict):
                continue
            for key in ("symbol", "futures_etf"):
                val = str(row.get(key) or "").upper().strip()
                if val:
                    by_sym[val] = row

        alias_map = {
            "MCL": "CL=F",
            "CL=F": "CL=F",
            "USO": "CL=F",
            "MGC": "GC=F",
            "GC=F": "GC=F",
            "GLD": "GC=F",
            "MHG": "HG=F",
            "HG=F": "HG=F",
            "CPER": "HG=F",
            "QG": "NG=F",
            "NG=F": "NG=F",
            "UNG": "NG=F",
            "SIL": "SI=F",
            "SI=F": "SI=F",
        }

        def _match_row(obj: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            for k in ("futures_ticker", "etf_proxy", "micro_symbol", "ticker", "symbol"):
                tk = str(obj.get(k) or "").upper().lstrip("$").strip()
                if not tk:
                    continue
                if tk in by_sym:
                    return by_sym[tk]
                mapped = alias_map.get(tk)
                if mapped and mapped in by_sym:
                    return by_sym[mapped]
            return None

        updated = 0
        for m in ((cta_payload or {}).get("markets") or []):
            if not isinstance(m, dict):
                continue
            if str(m.get("carry_status") or "").upper() != "UNAVAILABLE" and m.get("carry_ann_pct") is not None:
                continue
            hit = _match_row(m)
            if not hit:
                continue
            adj = hit.get("rate_adjusted_carry_pct")
            raw_r = hit.get("roll_yield_ann_pct")
            if adj is None and raw_r is None:
                continue
            m["carry_ann_pct"] = raw_r if raw_r is not None else adj
            m["rate_adjusted_carry_pct"] = adj
            m["curve_state"] = hit.get("curve_state")
            m["carry_status"] = "LIVE"
            m["carry_source"] = "PHYSICAL_STRUCTURE_1"
            m["carry_note"] = f"Physical Structure #1 ({hit.get('curve_state')}, roll {raw_r}% / rate-adj {adj}%)"
            updated += 1

        if s6_ideas:
            for idea in s6_ideas:
                if not isinstance(idea, dict):
                    continue
                hit = _match_row(idea)
                if hit and (idea.get("curve_state") is None or str(idea.get("carry_status") or "").upper() == "UNAVAILABLE"):
                    idea["curve_state"] = hit.get("curve_state")
                    idea["rate_adjusted_carry_pct"] = hit.get("rate_adjusted_carry_pct")
                    idea["carry_source"] = "PHYSICAL_STRUCTURE_1"
        return updated

    @classmethod
    def _enrich_with_archive_signals(cls, payload: Dict[str, Any]) -> None:
        """Single fast DB pass annotating TI2 rows with LPPL alerts, Shareholder Yield, and Physical Carry."""
        try:
            from app.quant_engine.archive_signal_harvester import (
                extract_physical_commodity_carry_feed,
                extract_shareholder_yield_batch,
                extract_vp_climax_and_breadth_feed,
            )
        except ImportError:
            from backend.app.quant_engine.archive_signal_harvester import (
                extract_physical_commodity_carry_feed,
                extract_shareholder_yield_batch,
                extract_vp_climax_and_breadth_feed,
            )

        with SessionLocal() as db:
            vp_feed = extract_vp_climax_and_breadth_feed(db)
            carry_feed = extract_physical_commodity_carry_feed(db)

            # Collect all unique tickers across all scanner lists
            idea_lists: List[List[Dict[str, Any]]] = []
            sc = payload.get("scanners") or {}
            for bucket in ("short_horizon", "long_horizon"):
                b_obj = sc.get(bucket) or {}
                if isinstance(b_obj, dict):
                    for k, v in b_obj.items():
                        if isinstance(v, list):
                            idea_lists.append(v)
            if isinstance(sc.get("spinoff_watchlist"), list):
                idea_lists.append(sc["spinoff_watchlist"])

            all_tickers: set = set()
            for lst in idea_lists:
                for row in lst:
                    if isinstance(row, dict) and row.get("ticker"):
                        all_tickers.add(str(row["ticker"]).strip().upper().lstrip("$"))

            sy_map = extract_shareholder_yield_batch(db, sorted(all_tickers)) if all_tickers else {}

        # Feed 1: LPPL Climax alerts
        alerts_by_tk = {
            str(a["ticker"]).upper(): {
                "climax_type": a["climax_type"],
                "confidence_score": a["confidence_score"],
                "days_to_tc": a["days_to_tc"],
            }
            for a in (vp_feed.get("lppl_climax_alerts") or [])
            if isinstance(a, dict) and a.get("ticker")
        }
        if isinstance(payload.get("macro_context"), dict):
            payload["macro_context"]["vp_climax_alerts"] = (vp_feed.get("lppl_climax_alerts") or [])[:3]

        # Annotate every idea row with Feed 1 + Feed 2
        for lst in idea_lists:
            for row in lst:
                if not isinstance(row, dict):
                    continue
                tk = str(row.get("ticker") or "").strip().upper().lstrip("$")
                if not tk:
                    continue
                if tk in alerts_by_tk:
                    row["lppl_climax_warning"] = alerts_by_tk[tk]
                sy = sy_map.get(tk)
                if sy and sy.get("status") == "OK":
                    row["net_buyback_yield_pct"] = sy.get("net_buyback_yield_pct")
                    row["shareholder_yield_pct"] = sy.get("shareholder_yield_pct")
                    row["dilution_warning"] = bool(sy.get("dilution_warning"))

        # Feed 3: Physical Commodity Carry fallback for CTA markets + S6 ideas
        s6_list = ((payload.get("scanners") or {}).get("short_horizon") or {}).get("s6_cta_trend_carry") or []
        cls._apply_commodities_carry_fallback(payload.get("cta_trend_carry") or {}, carry_feed, s6_list)
