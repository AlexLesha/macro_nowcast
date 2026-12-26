"""
backend/app/quant_engine/leading_alpha_synthesizer.py
=====================================================
Centralized Synthetic Leading Indicators & Shared Quantitative Primitives.

Architecture & Policy Compliance (`historical_policy.py`):
- Purely DB-hydrated & zero external HTTP calls (<50ms warm / <300ms cold DB read).
- Synthesizes 6 core forward-looking leading indicators PLUS the 5 Zero-API
  Synthetic Leading Risk & Regime Gauges purely from ALREADY-PERSISTED databases:
    `macro_series`, `market_daily`, `benchmark_etf_26_daily_v1`,
    `ti2_ohlcv_cache_v1`, `cross_asset_leading_daily_v1`,
    `cross_asset_alpha_master_v1`, `options_vol_history`, `options_skew_history`,
    `options_dual_clock_cache`, `capital_flow_snapshots`,
    `cftc_cot_156w_master_v1`, `earnings_consensus_snapshots`.
- Strictly isolated from Options Replay (`options_daily_replay_ledger` is never touched).
- Persists compressed output to `macro_liquidity_cache` (`leading_alpha_synthesizer_v1`,
  2h DB TTL / 15m L1 RAM TTL) so every page and engine shares one canonical source of truth.
- Never fabricates mock values when inputs are missing: emits explicit `DATA_UNAVAILABLE`.
"""

import json
import logging
import math
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

try:
    from app.db import SessionLocal
    from app.db.stock_compressed_store import StockCompressedStore
    from app.models.db_models import (
        CapitalFlowSnapshot,
        EarningsConsensusSnapshot,
        MacroSeries,
        MarketDaily,
        OptionsDualClockCache,
        OptionsSkewHistory,
        OptionsVolHistory,
    )
except ImportError:
    from backend.app.db import SessionLocal
    from backend.app.db.stock_compressed_store import StockCompressedStore
    from backend.app.models.db_models import (
        CapitalFlowSnapshot,
        EarningsConsensusSnapshot,
        MacroSeries,
        MarketDaily,
        OptionsDualClockCache,
        OptionsSkewHistory,
        OptionsVolHistory,
    )

logger = logging.getLogger("macropulse.leading_alpha")

_LEADING_CACHE_KEY = "leading_alpha_synthesizer_v1"
_LEADING_DB_TTL_SEC = 2 * 3600
_LEADING_RAM_TTL_SEC = 900.0

_MEM_LOCK = threading.Lock()
_MEM_CACHE: Dict[str, Any] = {"payload": None, "ts": 0.0}

# Exact FRED IDs used by the synthetic leading indicators (DB read-only).
# Note: Replaces BLS-discontinued 2015 PPIITM/PPICRM with live WPSFD49207 & freight PPIs.
_FRED_LEADING_IDS = [
    "WALCL", "WTREGEN", "RRPONTSYD", "WRESBAL", "TOTBKCR", "DFII10",
    "BAMLH0A0HYM2", "BAMLC0A0CM", "BAMLH0A3HYC", "SOFR", "IORB",
    "DGS2", "DGS10", "T10YIE", "T5YIFR", "STLFSI4", "NFCI", "GDP",
    "CPIAUCSL", "CES0500000003", "WPSFD49207", "PPIITM", "PPICRM",
    "NEWORDER", "MNFCTRIRSA", "PCEC96", "W875RX1", "PSAVERT",
    "PCU4831114831115", "PCU484121484121",
]

# 8 orthogonal macro assets for 63D PCA Absorption Ratio in CASSI_STRESS_SYNC
_CASSI_PCA_TICKERS = ("SPY", "TLT", "HYG", "GLD", "UUP", "USO", "EEM", "IWM")


# ==============================================================================
# Shared Canonical Quantitative Primitives (Single Source of Truth)
# ==============================================================================

def safe_float(val: Any, default: Optional[float] = None, digits: int = 2) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return default
    try:
        fv = float(val)
        if math.isnan(fv) or math.isinf(fv):
            return default
        return round(fv, digits)
    except Exception:
        return default


def sanitize_json_floats(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: sanitize_json_floats(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [sanitize_json_floats(v) for v in obj]
    if isinstance(obj, float):
        return None if (math.isnan(obj) or math.isinf(obj)) else obj
    return obj


def compute_rsi_14_wilder(series: pd.Series) -> Optional[float]:
    """Canonical Wilder-smoothed 14-day RSI."""
    s = series.dropna().astype(float)
    if len(s) < 16:
        return None
    delta = s.diff().dropna()
    gain = delta.clip(lower=0.0).ewm(alpha=1.0 / 14.0, adjust=False).mean()
    loss = (-delta.clip(upper=0.0)).ewm(alpha=1.0 / 14.0, adjust=False).mean()
    g = float(gain.iloc[-1])
    l = float(loss.iloc[-1])
    if l <= 1e-9:
        return 100.0 if g > 0 else 50.0
    return round(100.0 - (100.0 / (1.0 + g / l)), 1)


def compute_4tier_impulse(
    v3m: Optional[float],
    v6m: Optional[float],
    v12m: Optional[float],
    invert: bool = False,
) -> Optional[str]:
    """Canonical 4-Tier Macro Momentum Classifier (ACCELERATING / MODERATION / BOTTOMING / DECELERATING)."""
    vals = [v3m, v6m, v12m]
    if any(v is None for v in vals):
        return None
    a, b, c = float(v3m), float(v6m), float(v12m)
    if invert:
        a, b, c = -a, -b, -c
    if a > 0 and a >= b:
        return "ACCELERATING"
    if a > 0 and a < b:
        return "MODERATION"
    if a <= 0 and a >= c:
        return "BOTTOMING"
    return "DECELERATING"


def _zscore_last(series: pd.Series, window: int = 252) -> Optional[float]:
    s = series.dropna().astype(float)
    if len(s) < max(12, min(window, 30)):
        return None
    tail = s.tail(window)
    mu = float(tail.mean())
    sd = float(tail.std())
    if sd <= 1e-9:
        return 0.0
    return round(float((tail.iloc[-1] - mu) / sd), 2)


def _score_from_z(z: Optional[float], invert: bool = False) -> Optional[float]:
    if z is None:
        return None
    val = -float(z) if invert else float(z)
    # Smoothly map z in [-2.5, +2.5] -> [5, 95] around 50
    return round(50.0 + 45.0 * math.tanh(val * 0.65), 1)


def _ann_3m_pct(series: pd.Series, obs_per_3m: int = 3) -> Optional[float]:
    s = series.dropna().astype(float)
    if len(s) <= obs_per_3m:
        return None
    prev = float(s.iloc[-1 - obs_per_3m])
    curr = float(s.iloc[-1])
    if prev <= 0:
        return None
    ratio = curr / prev
    if ratio <= 0:
        return None
    return round((math.pow(ratio, 4.0) - 1.0) * 100.0, 2)


def _state_from_score(score: Optional[float], stress_if_high: bool = False) -> str:
    if score is None:
        return "DATA_UNAVAILABLE"
    if stress_if_high:
        if score >= 70.0:
            return "STRESS"
        if score >= 58.0:
            return "WARNING"
        if score <= 35.0:
            return "CALM"
        return "NEUTRAL"
    if score >= 62.0:
        return "EXPANSION"
    if score >= 45.0:
        return "NEUTRAL"
    if score >= 32.0:
        return "WARNING"
    return "STRESS"


def _compute_buyback_blackout_status_safe(ref_date: Optional[date] = None) -> str:
    """Deterministic Rule 10b-18 earnings blackout calendar window (zero DB/network)."""
    d = ref_date or datetime.now(timezone.utc).date()
    m, day = d.month, d.day
    if (m in (3, 6, 9, 12) and day >= 15) or (m in (1, 4, 7, 10) and day <= 20):
        return "BLACKOUT_LOCKOUT"
    if m in (1, 4, 7, 10) and day >= 21:
        return "REOPENING"
    return "OPEN_BID"


def _cot_spec_pctile(item: Dict[str, Any]) -> Optional[float]:
    """Reads live CFTC key `spec_pctile_3y` with legacy `percentile_3y` fallback."""
    v = item.get("spec_pctile_3y") if item.get("spec_pctile_3y") is not None else item.get("percentile_3y")
    res = safe_float(v, digits=1)
    if res is not None and abs(res) < 0.05:
        res = 0.0
    return res


def _cot_comm_pctile(item: Dict[str, Any]) -> Optional[float]:
    """Reads live CFTC key `comm_pctile_3y` with legacy `comm_percentile_3y` fallback."""
    v = item.get("comm_pctile_3y") if item.get("comm_pctile_3y") is not None else item.get("comm_percentile_3y")
    res = safe_float(v, digits=1)
    if res is not None and abs(res) < 0.05:
        res = 0.0
    return res


def _base100_basket(series_list: List[pd.Series]) -> Optional[pd.Series]:
    """Base-100 normalizes each ETF series before equal-weight averaging (fixes XLY/XLF price skew)."""
    if not series_list:
        return None
    aligned = pd.concat(series_list, axis=1).ffill().dropna()
    if aligned.empty or len(aligned) < 5:
        return None
    first = aligned.iloc[0]
    if (first <= 0).any():
        return None
    norm = (aligned / first) * 100.0
    return norm.mean(axis=1)


def _normalize_date_series(s: pd.Series) -> pd.Series:
    idx = pd.to_datetime(s.index)
    if getattr(idx, "tz", None) is not None:
        idx = idx.tz_convert(None)
    idx = idx.normalize()
    out = pd.Series(s.values, index=idx, dtype="float64", name=s.name)
    out = out[~out.index.duplicated(keep="last")].sort_index()
    return out


class LeadingAlphaSynthesizer:
    """Computes & caches the 6 core + 5 zero-API synthetic leading indicators strictly from DB."""

    @classmethod
    def invalidate_cache(cls) -> None:
        with _MEM_LOCK:
            _MEM_CACHE["payload"] = None
            _MEM_CACHE["ts"] = 0.0
        try:
            StockCompressedStore._l1_invalidate(_LEADING_CACHE_KEY)
        except Exception:
            pass

    @classmethod
    def _load_db_inputs(cls) -> Dict[str, Any]:
        """Single DB pass loading MacroSeries, MarketDaily, compressed caches, and Options Vol History."""
        fred_series: Dict[str, pd.Series] = {}
        vol_rows: List[OptionsVolHistory] = []
        skew_rows: List[OptionsSkewHistory] = []
        spy_dc: Optional[OptionsDualClockCache] = None
        latest_cf: Optional[CapitalFlowSnapshot] = None
        market_daily_closes: Dict[str, pd.Series] = {}
        eps_breadth_5d: Optional[float] = None
        eps_sample_count = 0

        batch = StockCompressedStore.get_macro_liquidity_payloads_batch({
            "benchmark_etf_26_daily_v1": 30 * 86400,
            "ti2_ohlcv_cache_v1": 30 * 86400,
            "cross_asset_leading_daily_v1": 30 * 86400,
            "cross_asset_alpha_master_v1": 30 * 86400,
            "cftc_cot_156w_master_v1": 30 * 86400,
            "global_macro_state_master": 30 * 86400,
        }) or {}

        try:
            with SessionLocal() as db:
                cutoff_dt = datetime.now(timezone.utc).date() - timedelta(days=900)
                rows = (
                    db.query(MacroSeries.series_id, MacroSeries.date, MacroSeries.value)
                    .filter(
                        MacroSeries.series_id.in_(_FRED_LEADING_IDS),
                        MacroSeries.date >= cutoff_dt,
                        MacroSeries.value.isnot(None),
                    )
                    .order_by(MacroSeries.date.asc())
                    .all()
                )
                grouped: Dict[str, List[Tuple[Any, float]]] = {}
                for sid, dt, val in rows:
                    grouped.setdefault(str(sid).upper(), []).append((dt, float(val)))
                for sid, pairs in grouped.items():
                    fred_series[sid] = _normalize_date_series(
                        pd.Series(
                            [p[1] for p in pairs],
                            index=pd.to_datetime([p[0] for p in pairs]),
                            name=sid,
                        )
                    )

                # FIX P0: Query MOST RECENT 320 / 260 rows descending, then reverse to chronological order!
                vol_rows = (
                    db.query(OptionsVolHistory)
                    .order_by(OptionsVolHistory.trade_date.desc())
                    .limit(320)
                    .all()
                )
                vol_rows.reverse()

                skew_rows = (
                    db.query(OptionsSkewHistory)
                    .filter(OptionsSkewHistory.ticker == "SPY")
                    .order_by(OptionsSkewHistory.trade_date.desc())
                    .limit(260)
                    .all()
                )
                skew_rows.reverse()

                spy_dc = (
                    db.query(OptionsDualClockCache)
                    .filter(OptionsDualClockCache.ticker == "SPY")
                    .first()
                )

                latest_cf = (
                    db.query(CapitalFlowSnapshot)
                    .order_by(CapitalFlowSnapshot.as_of_date.desc())
                    .first()
                )

                # 8 orthogonal MarketDaily tickers for CASSI 63D PCA Absorption Ratio
                mkt_rows = (
                    db.query(MarketDaily.ticker, MarketDaily.date, MarketDaily.close)
                    .filter(
                        MarketDaily.ticker.in_(list(_CASSI_PCA_TICKERS)),
                        MarketDaily.close.isnot(None),
                    )
                    .order_by(MarketDaily.date.asc())
                    .all()
                )
                mkt_grp: Dict[str, List[Tuple[Any, float]]] = {}
                for tk, dt, cl in mkt_rows:
                    mkt_grp.setdefault(str(tk).upper(), []).append((dt, float(cl)))
                for tk, pairs in mkt_grp.items():
                    market_daily_closes[tk] = _normalize_date_series(
                        pd.Series(
                            [p[1] for p in pairs],
                            index=pd.to_datetime([p[0] for p in pairs]),
                            name=tk,
                        )
                    )

                # Latest FactorWatch FY1 EPS snapshot revision breadth (if >= 2 dates available)
                eps_dates = [
                    r[0]
                    for r in db.query(EarningsConsensusSnapshot.as_of_date)
                    .distinct()
                    .order_by(EarningsConsensusSnapshot.as_of_date.desc())
                    .limit(6)
                    .all()
                ]
                if len(eps_dates) >= 2:
                    d_new, d_old = eps_dates[0], eps_dates[-1]
                    snaps = (
                        db.query(
                            EarningsConsensusSnapshot.ticker,
                            EarningsConsensusSnapshot.as_of_date,
                            EarningsConsensusSnapshot.fy1_eps,
                        )
                        .filter(EarningsConsensusSnapshot.as_of_date.in_([d_new, d_old]))
                        .all()
                    )
                    by_tk: Dict[str, Dict[Any, float]] = {}
                    for tk, d_v, eps_v in snaps:
                        if eps_v is not None:
                            by_tk.setdefault(str(tk), {})[d_v] = float(eps_v)
                    up_cnt = 0
                    dn_cnt = 0
                    for tk, mp in by_tk.items():
                        if d_new in mp and d_old in mp and abs(mp[d_old]) > 1e-6:
                            chg = mp[d_new] - mp[d_old]
                            if chg > 1e-4:
                                up_cnt += 1
                            elif chg < -1e-4:
                                dn_cnt += 1
                            eps_sample_count += 1
                    if eps_sample_count >= 5:
                        eps_breadth_5d = round(((up_cnt - dn_cnt) / eps_sample_count) * 100.0, 1)
        except Exception as exc:
            logger.debug(f"[LeadingAlpha] DB load notice: {exc}")

        # Merge benchmark ETF closes + cross_asset_leading_daily_v1 + ti2 OHLCV + MarketDaily
        etf_closes: Dict[str, pd.Series] = {}

        def _merge_date_series_dict(dates: Any, mapping: Any) -> None:
            if not dates or not isinstance(mapping, dict):
                return
            idx = pd.to_datetime(dates)
            for tk, vals in mapping.items():
                tk_u = str(tk).upper()
                if tk_u in etf_closes:
                    continue
                try:
                    s = pd.Series(vals, index=idx, dtype="float64").dropna()
                    if not s.empty:
                        etf_closes[tk_u] = _normalize_date_series(s)
                except Exception:
                    continue

        bm = batch.get("benchmark_etf_26_daily_v1") or {}
        if isinstance(bm, dict):
            _merge_date_series_dict(bm.get("dates"), bm.get("series"))

        cald = batch.get("cross_asset_leading_daily_v1") or {}
        if isinstance(cald, dict):
            _merge_date_series_dict(cald.get("dates"), cald.get("series"))

        ti2 = batch.get("ti2_ohlcv_cache_v1") or {}
        if isinstance(ti2, dict):
            _merge_date_series_dict(ti2.get("dates"), ti2.get("closes"))

        for tk_u, s in market_daily_closes.items():
            if tk_u not in etf_closes or len(s) > len(etf_closes[tk_u]):
                etf_closes[tk_u] = s

        return {
            "fred": fred_series,
            "etf_closes": etf_closes,
            "market_daily_closes": market_daily_closes,
            "vol_rows": vol_rows,
            "skew_rows": skew_rows,
            "spy_dc": spy_dc,
            "latest_cf": latest_cf,
            "cftc": batch.get("cftc_cot_156w_master_v1") or {},
            "cross_asset_alpha": batch.get("cross_asset_alpha_master_v1") or {},
            "gms": batch.get("global_macro_state_master") or {},
            "eps_breadth_5d": eps_breadth_5d,
            "eps_sample_count": eps_sample_count,
        }

    # --------------------------------------------------------------------------
    # Indicator 1: FCI & Liquidity Velocity Lead + SYNTH_FCI_G (2–4Q Lead)
    # --------------------------------------------------------------------------
    @classmethod
    def _calc_fci_liq_lead(
        cls,
        fred: Dict[str, pd.Series],
        etf: Dict[str, pd.Series],
        vol_rows: List[OptionsVolHistory],
    ) -> Dict[str, Any]:
        z_parts: List[Tuple[float, float]] = []
        comps: Dict[str, Any] = {}
        # Goldman-style approximate 1Y GDP impulse in bps from 63D moves (positive = easing tailwind)
        gdp_impulse_bps = 0.0
        has_synth_fci_g = False

        # Net Liquidity 13W acceleration (2nd derivative)
        if all(k in fred for k in ("WALCL", "WTREGEN", "RRPONTSYD")):
            walcl = fred["WALCL"] / 1000.0  # $B
            tga = fred["WTREGEN"].reindex(walcl.index, method="ffill").fillna(0.0) / 1000.0
            rrp = fred["RRPONTSYD"].reindex(walcl.index, method="ffill").fillna(0.0)
            net_liq = (walcl - tga - rrp).dropna()
            if len(net_liq) >= 20:
                roc13 = net_liq.diff(min(13, max(4, len(net_liq) // 3)))
                accel = roc13.diff(min(4, max(1, len(roc13) // 4))).dropna()
                if len(accel) >= 12:
                    z_nl = _zscore_last(accel, window=104)
                    comps["net_liq_accel_4w_bn"] = safe_float(accel.iloc[-1], digits=1)
                    if z_nl is not None:
                        z_parts.append((z_nl, 0.22))
                        gdp_impulse_bps += z_nl * 12.0
                        has_synth_fci_g = True

        # Private Bank Credit 13W impulse (2nd derivative)
        if "TOTBKCR" in fred and len(fred["TOTBKCR"]) >= 30:
            tb = fred["TOTBKCR"]
            roc13_pct = tb.pct_change(13) * 100.0
            imp = roc13_pct.diff(13).dropna()
            z_cr = _zscore_last(imp, window=104)
            comps["totbkcr_13w_impulse_pct"] = safe_float(imp.iloc[-1], digits=2)
            if z_cr is not None:
                z_parts.append((z_cr, 0.16))
                gdp_impulse_bps += z_cr * 10.0
                has_synth_fci_g = True

        # DFII10 63D change (rising real yields tighten conditions -> invert)
        if "DFII10" in fred and len(fred["DFII10"]) >= 65:
            d63 = (fred["DFII10"].diff(63) * 100.0).dropna()
            chg_bps = safe_float(d63.iloc[-1], digits=1)
            z_rf = _zscore_last(d63, window=252)
            comps["dfii10_chg_63d_bps"] = chg_bps
            if chg_bps is not None:
                # ~ -0.55 bps GDP impulse per +1bp real 10Y jump
                gdp_impulse_bps += -0.55 * chg_bps
                has_synth_fci_g = True
            if z_rf is not None:
                z_parts.append((-z_rf, 0.18))

        # HY OAS 63D & 20D change (widening tightens conditions -> invert)
        if "BAMLH0A0HYM2" in fred and len(fred["BAMLH0A0HYM2"]) >= 30:
            d20 = (fred["BAMLH0A0HYM2"].diff(20) * 100.0).dropna()
            z_hy = _zscore_last(d20, window=252)
            comps["hy_oas_chg_20d_bps"] = safe_float(d20.iloc[-1], digits=1)
            if len(fred["BAMLH0A0HYM2"]) >= 65:
                hy_63_bps = safe_float(fred["BAMLH0A0HYM2"].diff(63).dropna().iloc[-1] * 100.0, digits=1)
                comps["hy_oas_chg_63d_bps"] = hy_63_bps
                if hy_63_bps is not None:
                    gdp_impulse_bps += -0.35 * hy_63_bps
                    has_synth_fci_g = True
            if z_hy is not None:
                z_parts.append((-z_hy, 0.14))

        # IG OAS 63D change (SYNTH_FCI_G investment-grade corporate financing impulse)
        if "BAMLC0A0CM" in fred and len(fred["BAMLC0A0CM"]) >= 65:
            ig_d63 = (fred["BAMLC0A0CM"].diff(63) * 100.0).dropna()
            ig_63_bps = safe_float(ig_d63.iloc[-1], digits=1)
            comps["ig_oas_chg_63d_bps"] = ig_63_bps
            z_ig = _zscore_last(ig_d63, window=252)
            if ig_63_bps is not None:
                gdp_impulse_bps += -0.45 * ig_63_bps
                has_synth_fci_g = True
            if z_ig is not None:
                z_parts.append((-z_ig, 0.08))

        # USD (UUP) 63D momentum (strong dollar tightens global liquidity -> invert)
        if "UUP" in etf and len(etf["UUP"]) >= 65:
            u_roc = (np.log(etf["UUP"] / etf["UUP"].shift(63)) * 100.0).dropna()
            z_uup = _zscore_last(u_roc, window=252)
            u_pct = safe_float(u_roc.iloc[-1], digits=2)
            comps["uup_63d_ret_pct"] = u_pct
            if u_pct is not None:
                gdp_impulse_bps += -3.0 * u_pct
                has_synth_fci_g = True
            if z_uup is not None:
                z_parts.append((-z_uup, 0.08))

        # Equity wealth effect: -ln(SPY) tightening -> +ln(SPY) eases conditions
        if "SPY" in etf and len(etf["SPY"]) >= 65:
            s_roc = (np.log(etf["SPY"] / etf["SPY"].shift(63)) * 100.0).dropna()
            z_spy = _zscore_last(s_roc, window=252)
            s_pct = safe_float(s_roc.iloc[-1], digits=2)
            comps["spy_63d_ret_pct"] = s_pct
            if s_pct is not None:
                gdp_impulse_bps += 3.5 * s_pct
                has_synth_fci_g = True
            if z_spy is not None:
                z_parts.append((z_spy, 0.06))

        # SOFR-IORB funding stress
        if "SOFR" in fred and "IORB" in fred:
            sp = ((fred["SOFR"] - fred["IORB"].reindex(fred["SOFR"].index, method="ffill")) * 100.0).dropna()
            if len(sp) >= 20:
                sp_5d = sp.rolling(5).mean().dropna()
                z_sofr = _zscore_last(sp_5d, window=252)
                comps["sofr_iorb_5d_bps"] = safe_float(sp_5d.iloc[-1], digits=1)
                if z_sofr is not None:
                    z_parts.append((-z_sofr, 0.08))

        # Chicago Fed NFCI cross-check (negative = looser than average)
        nfci_val = None
        if "NFCI" in fred and not fred["NFCI"].empty:
            nfci_val = safe_float(fred["NFCI"].iloc[-1], digits=3)
            comps["nfci_latest"] = nfci_val
            if len(fred["NFCI"]) >= 16:
                comps["nfci_13w_chg"] = safe_float(fred["NFCI"].iloc[-1] - fred["NFCI"].iloc[-13], digits=3)

        if not z_parts:
            return {
                "id": "FCI_LIQ_LEAD",
                "name": "Financial Conditions & Liquidity Velocity (SYNTH_FCI_G)",
                "lead_horizon": "2–4 Quarters",
                "score_0_100": None,
                "z_score": None,
                "state": "DATA_UNAVAILABLE",
                "synth_fci_g_score": None,
                "synth_fci_g_impulse_bps": None,
                "synth_fci_g_state": "DATA_UNAVAILABLE",
                "nfci_cross_check": nfci_val,
                "components": comps,
                "plain_english_summary": "Monetary/liquidity velocity series unavailable in DB.",
                "what_change_means": "Rising impulse eases financial conditions and supports GDP/EPS multiples 2–4 quarters ahead.",
            }

        w_sum = sum(w for _, w in z_parts)
        comp_z = round(sum(z * w for z, w in z_parts) / max(1e-6, w_sum), 2)
        sc = _score_from_z(comp_z)

        synth_bps = round(max(-350.0, min(350.0, gdp_impulse_bps)), 1) if has_synth_fci_g else None
        if synth_bps is not None:
            synth_score = round(max(5.0, min(95.0, 50.0 + 45.0 * math.tanh(synth_bps / 90.0))), 1)
            synth_state = (
                "EXPANSIONARY_TAILWIND"
                if synth_score >= 60.0
                else ("RESTRICTIVE_DRAG" if synth_score <= 40.0 else "NEUTRAL")
            )
        else:
            synth_score = sc
            synth_state = "NEUTRAL"

        comps["synth_fci_g_impulse_bps"] = synth_bps
        return {
            "id": "FCI_LIQ_LEAD",
            "name": "Financial Conditions & Liquidity Velocity (SYNTH_FCI_G)",
            "lead_horizon": "2–4 Quarters",
            "score_0_100": sc,
            "z_score": comp_z,
            "state": _state_from_score(sc),
            "synth_fci_g_score": synth_score,
            "synth_fci_g_impulse_bps": synth_bps,
            "synth_fci_g_state": synth_state,
            "nfci_cross_check": nfci_val,
            "components": comps,
            "plain_english_summary": (
                f"SYNTH_FCI_G stands at {synth_score}/100 ({synth_state}, est. {synth_bps:+.0f} bps 1Y GDP impulse; "
                f"NFCI {nfci_val if nfci_val is not None else 'N/A'}) from real yields, HY/IG OAS, USD, SPY, Net Liq, and Bank Credit."
                if synth_bps is not None
                else f"Liquidity & FCI velocity stands at {sc}/100 ({comp_z:+.2f}s)."
            ),
            "what_change_means": "Move above 60 signals easing liquidity tailwinds for equities/credit 2–4Q forward; below 40 warns financial tightening will drag GDP and compress multiples.",
        }

    # --------------------------------------------------------------------------
    # Indicator 2: Real-Time Corporate Profit Margin & Earnings Lead (2–4Q Lead)
    # --------------------------------------------------------------------------
    @classmethod
    def _calc_profit_margin_lead(
        cls,
        fred: Dict[str, pd.Series],
        eps_breadth_5d: Optional[float],
        eps_sample_count: int,
    ) -> Dict[str, Any]:
        z_parts: List[Tuple[float, float]] = []
        comps: Dict[str, Any] = {}

        # FIX P0: Prefer live WPSFD49207 (PPI Finished Goods) over discontinued 2015 PPIITM
        ppi_key = "WPSFD49207" if ("WPSFD49207" in fred and len(fred["WPSFD49207"]) >= 12) else "PPIITM"
        if all(k in fred for k in ("CPIAUCSL", ppi_key, "CES0500000003")):
            cpi_3m = _ann_3m_pct(fred["CPIAUCSL"], 3)
            ppi_3m = _ann_3m_pct(fred[ppi_key], 3)
            ahe_3m = _ann_3m_pct(fred["CES0500000003"], 3)
            if cpi_3m is not None and ppi_3m is not None and ahe_3m is not None:
                spread = round(cpi_3m - (0.5 * ppi_3m + 0.5 * ahe_3m), 2)
                comps["pricing_power_margin_spread_pct"] = spread
                comps["ppi_series_used"] = ppi_key
                cpi_s = fred["CPIAUCSL"].pct_change(3) * 400.0
                ppi_s = (fred[ppi_key].pct_change(3) * 400.0).reindex(cpi_s.index, method="ffill")
                ahe_s = (fred["CES0500000003"].pct_change(3) * 400.0).reindex(cpi_s.index, method="ffill")
                m_hist = (cpi_s - (0.5 * ppi_s + 0.5 * ahe_s)).dropna()
                z_m = _zscore_last(m_hist, window=36)
                if z_m is not None:
                    z_parts.append((z_m, 0.30))

        # Freight PPI cost-pressure proxy (PCU4831114831115 ocean / PCU484121484121 trucking)
        freight_series = [fred[k].pct_change(3) * 400.0 for k in ("PCU4831114831115", "PCU484121484121") if k in fred and len(fred[k]) >= 12]
        if freight_series:
            fr_df = pd.concat(freight_series, axis=1).ffill().mean(axis=1).dropna()
            if len(fr_df) >= 12:
                comps["freight_ppi_3m_ann_pct"] = safe_float(fr_df.iloc[-1], digits=2)
                z_fr = _zscore_last(fr_df, window=36)
                if z_fr is not None:
                    # Higher freight inflation squeezes goods margins -> invert
                    z_parts.append((-z_fr, 0.10))

        # Mfg New Orders acceleration minus Inventories-to-Sales velocity (Operating Leverage Lead)
        if "NEWORDER" in fred and "MNFCTRIRSA" in fred:
            no_3m = (fred["NEWORDER"].pct_change(3) * 400.0).dropna()
            ir_3m = (fred["MNFCTRIRSA"].diff(3)).reindex(no_3m.index, method="ffill").dropna()
            op_lev = (no_3m - ir_3m * 12.0).dropna()
            if len(op_lev) >= 12:
                comps["new_orders_3m_ann_pct"] = safe_float(no_3m.iloc[-1], digits=2)
                comps["inv_sales_3m_chg"] = safe_float(ir_3m.iloc[-1], digits=3)
                z_op = _zscore_last(op_lev, window=36)
                if z_op is not None:
                    z_parts.append((z_op, 0.30))

        # Kalecki Consumption vs Real Income - ΔSavings Impulse
        if all(k in fred for k in ("PCEC96", "W875RX1", "PSAVERT")):
            pce_3m = fred["PCEC96"].pct_change(3) * 400.0
            inc_3m = fred["W875RX1"].pct_change(3).reindex(pce_3m.index, method="ffill") * 400.0
            sav_chg = fred["PSAVERT"].diff(3).reindex(pce_3m.index, method="ffill")
            kal = (pce_3m - inc_3m - sav_chg).dropna()
            if len(kal) >= 12:
                comps["kalecki_demand_impulse_pct"] = safe_float(kal.iloc[-1], digits=2)
                z_kal = _zscore_last(kal, window=36)
                if z_kal is not None:
                    z_parts.append((z_kal, 0.20))

        if eps_breadth_5d is not None:
            comps["fy1_eps_breadth_5d_pct"] = eps_breadth_5d
            comps["eps_sample_count"] = eps_sample_count
            z_eps = max(-2.5, min(2.5, eps_breadth_5d / 25.0))
            z_parts.append((z_eps, 0.15))

        if not z_parts:
            return {
                "id": "PROFIT_MARGIN_LEAD",
                "name": "Corporate Profit Margin & Operating Leverage Lead",
                "lead_horizon": "2–4 Quarters",
                "score_0_100": None,
                "z_score": None,
                "state": "DATA_UNAVAILABLE",
                "components": comps,
                "plain_english_summary": "Margin spread and new-order series unavailable in DB.",
                "what_change_means": "Expanding pricing power + falling inventory/sales lifts S&P EPS margins 2–4Q ahead of BEA corporate profit reports.",
            }

        w_sum = sum(w for _, w in z_parts)
        comp_z = round(sum(z * w for z, w in z_parts) / max(1e-6, w_sum), 2)
        sc = _score_from_z(comp_z)
        return {
            "id": "PROFIT_MARGIN_LEAD",
            "name": "Corporate Profit Margin & Operating Leverage Lead",
            "lead_horizon": "2–4 Quarters",
            "score_0_100": sc,
            "z_score": comp_z,
            "state": _state_from_score(sc),
            "components": comps,
            "plain_english_summary": f"Margin Lead sits at {sc}/100 ({comp_z:+.2f}s), bridging quarterly GDP/ULC reporting lags via live CPI vs. {ppi_key}/wages/freight PPI and New Orders − Inventories.",
            "what_change_means": "Below 40 warns cost/inventory pressures are eroding earnings margins before unemployment rises; above 60 confirms operating leverage expansion.",
        }

    # --------------------------------------------------------------------------
    # Indicator 3: Copper/Gold + Breakeven + Freight Reflation Lead (60–120D Lead)
    # --------------------------------------------------------------------------
    @classmethod
    def _calc_reflation_lead(
        cls,
        fred: Dict[str, pd.Series],
        etf: Dict[str, pd.Series],
        cftc: Dict[str, Any],
    ) -> Dict[str, Any]:
        z_parts: List[Tuple[float, float]] = []
        comps: Dict[str, Any] = {}

        if "CPER" in etf and "GLD" in etf:
            cg = (etf["CPER"] / etf["GLD"].reindex(etf["CPER"].index, method="ffill")).dropna()
            if len(cg) >= 70:
                cg_63 = (np.log(cg / cg.shift(63)) * 100.0).dropna()
                z_cg = _zscore_last(cg_63, window=252)
                comps["copper_gold_63d_pct"] = safe_float(cg_63.iloc[-1], digits=2)
                if z_cg is not None:
                    z_parts.append((z_cg, 0.28))

        # FIX P0: Fall back cleanly to T5YIFR (400 live rows) when T10YIE has < 70 rows
        be_key = "T10YIE" if ("T10YIE" in fred and len(fred["T10YIE"]) >= 70) else (
            "T5YIFR" if ("T5YIFR" in fred and len(fred["T5YIFR"]) >= 70) else None
        )
        if be_key:
            be_63 = (fred[be_key].diff(63) * 100.0).dropna()
            z_be = _zscore_last(be_63, window=252)
            comps["breakeven_series_used"] = be_key
            comps["t10yie_chg_63d_bps"] = safe_float(be_63.iloc[-1], digits=1)
            if z_be is not None:
                z_parts.append((z_be, 0.24))

        if "DGS10" in fred and "DGS2" in fred:
            yc = (fred["DGS10"] - fred["DGS2"].reindex(fred["DGS10"].index, method="ffill")).dropna()
            if len(yc) >= 70:
                yc_63 = (yc.diff(63) * 100.0).dropna()
                z_yc = _zscore_last(yc_63, window=252)
                comps["curve_2s10s_chg_63d_bps"] = safe_float(yc_63.iloc[-1], digits=1)
                if z_yc is not None:
                    z_parts.append((z_yc, 0.18))

        if "TIP" in etf and "IEF" in etf:
            ti = (etf["TIP"] / etf["IEF"].reindex(etf["TIP"].index, method="ffill")).dropna()
            if len(ti) >= 70:
                ti_63 = (np.log(ti / ti.shift(63)) * 100.0).dropna()
                z_ti = _zscore_last(ti_63, window=252)
                comps["tip_ief_63d_pct"] = safe_float(ti_63.iloc[-1], digits=2)
                if z_ti is not None:
                    z_parts.append((z_ti, 0.15))

        # FIX P0: Replace discontinued 2015 PPICRM with live WPSFD49207 + freight PPIs
        pipe_key = "WPSFD49207" if ("WPSFD49207" in fred and len(fred["WPSFD49207"]) >= 12) else (
            "PCU484121484121" if ("PCU484121484121" in fred and len(fred["PCU484121484121"]) >= 12) else "PPICRM"
        )
        if pipe_key in fred and len(fred[pipe_key]) >= 12:
            ppi_c = (fred[pipe_key].pct_change(3) * 400.0).dropna()
            z_pc = _zscore_last(ppi_c, window=36)
            comps["pipeline_ppi_series_used"] = pipe_key
            comps["crude_ppi_3m_ann_pct"] = safe_float(ppi_c.iloc[-1], digits=2)
            if z_pc is not None:
                z_parts.append((z_pc, 0.15))

        # FIX P0: Read live `comm_pctile_3y` (with legacy fallback)
        comm_pctls = []
        for it in (cftc.get("items") or []):
            if str(it.get("symbol") or "").upper() in ("HG", "CL"):
                cp = _cot_comm_pctile(it)
                if cp is not None:
                    comm_pctls.append(cp)
        if comm_pctls:
            comps["cftc_hg_cl_comm_pctl"] = round(sum(comm_pctls) / len(comm_pctls), 1)

        if not z_parts:
            return {
                "id": "REFLATION_LEAD",
                "name": "Copper/Gold, Breakevens & Pipeline Reflation Lead",
                "lead_horizon": "60–120 Days",
                "score_0_100": None,
                "z_score": None,
                "state": "DATA_UNAVAILABLE",
                "components": comps,
                "plain_english_summary": "Market-clearing Copper/Gold and breakeven inputs unavailable in DB.",
                "what_change_means": "Rising reflation score precedes rising 10Y yields and sticky CPI; falling score precedes disinflation/duration rallies.",
            }

        w_sum = sum(w for _, w in z_parts)
        comp_z = round(sum(z * w for z, w in z_parts) / max(1e-6, w_sum), 2)
        sc = _score_from_z(comp_z)
        return {
            "id": "REFLATION_LEAD",
            "name": "Copper/Gold, Breakevens & Pipeline Reflation Lead",
            "lead_horizon": "60–120 Days",
            "score_0_100": sc,
            "z_score": comp_z,
            "state": _state_from_score(sc),
            "components": comps,
            "plain_english_summary": f"Market-clearing Reflation Lead sits at {sc}/100 ({comp_z:+.2f}s) from Copper/Gold, {be_key or 'breakevens'}, 2s10s slope, TIP/IEF, and {pipe_key}.",
            "what_change_means": "Tracks real-time inflation & industrial demand 60–120D ahead of lagged Shelter CPI prints; >60 favors commodities/cyclicals, <40 favors duration.",
        }

    # --------------------------------------------------------------------------
    # Indicator 4: Market-Implied Internal Tape & Credit-Equity Lead (2–6W Lead)
    # --------------------------------------------------------------------------
    @classmethod
    def _calc_tape_lead(cls, etf: Dict[str, pd.Series], fred: Dict[str, pd.Series]) -> Dict[str, Any]:
        z_parts: List[Tuple[float, float]] = []
        comps: Dict[str, Any] = {}

        # FIX P0: Base-100 normalize each ETF before averaging Cyclicals vs Defensives
        if all(k in etf for k in ("XLI", "XLF", "XLY", "XLP", "XLU", "XLV")):
            cyc = _base100_basket([etf["XLI"], etf["XLF"], etf["XLY"]])
            defn = _base100_basket([etf["XLP"], etf["XLU"], etf["XLV"]])
            if cyc is not None and defn is not None:
                ratio = (cyc / defn.reindex(cyc.index, method="ffill")).dropna()
                if len(ratio) >= 70:
                    mom = (0.5 * np.log(ratio / ratio.shift(21)) + 0.5 * np.log(ratio / ratio.shift(63))).dropna() * 100.0
                    z_r = _zscore_last(mom, window=252)
                    comps["cyclicals_defensives_mom_pct"] = safe_float(mom.iloc[-1], digits=2)
                    if z_r is not None:
                        z_parts.append((z_r, 0.25))

        # High Beta vs Low Vol (SPHB/SPLV)
        if "SPHB" in etf and "SPLV" in etf:
            hb = (etf["SPHB"] / etf["SPLV"].reindex(etf["SPHB"].index, method="ffill")).dropna()
            if len(hb) >= 70:
                mom = (0.5 * np.log(hb / hb.shift(21)) + 0.5 * np.log(hb / hb.shift(63))).dropna() * 100.0
                z_hb = _zscore_last(mom, window=252)
                comps["sphb_splv_mom_pct"] = safe_float(mom.iloc[-1], digits=2)
                if z_hb is not None:
                    z_parts.append((z_hb, 0.20))

        # Small vs Large Breadth (IWM/SPY) + Equal-Weight (RSP/SPY from cross_asset_leading_daily_v1)
        if "IWM" in etf and "SPY" in etf:
            iwm_r = (etf["IWM"] / etf["SPY"].reindex(etf["IWM"].index, method="ffill")).dropna()
            if len(iwm_r) >= 70:
                mom = (0.5 * np.log(iwm_r / iwm_r.shift(21)) + 0.5 * np.log(iwm_r / iwm_r.shift(63))).dropna() * 100.0
                z_iwm = _zscore_last(mom, window=252)
                comps["iwm_spy_mom_pct"] = safe_float(mom.iloc[-1], digits=2)
                if z_iwm is not None:
                    z_parts.append((z_iwm, 0.15))

        if "RSP" in etf and "SPY" in etf:
            rsp_r = (etf["RSP"] / etf["SPY"].reindex(etf["RSP"].index, method="ffill")).dropna()
            if len(rsp_r) >= 25:
                mom_rsp = (np.log(rsp_r / rsp_r.shift(21)) * 100.0).dropna()
                z_rsp = _zscore_last(mom_rsp, window=252)
                comps["rsp_spy_21d_pct"] = safe_float(mom_rsp.iloc[-1], digits=2)
                if z_rsp is not None:
                    z_parts.append((z_rsp, 0.08))

        # Credit vs Duration (FRED -HY OAS or HYG/LQD)
        if "BAMLH0A0HYM2" in fred and len(fred["BAMLH0A0HYM2"]) >= 30:
            hy_d = (-fred["BAMLH0A0HYM2"].diff(20) * 100.0).dropna()
            z_crd = _zscore_last(hy_d, window=252)
            comps["hy_credit_tightening_20d_bps"] = safe_float(hy_d.iloc[-1], digits=1)
            if z_crd is not None:
                z_parts.append((z_crd, 0.18))
        elif "HYG" in etf and "LQD" in etf:
            cr = (etf["HYG"] / etf["LQD"].reindex(etf["HYG"].index, method="ffill")).dropna()
            if len(cr) >= 30:
                mom = (np.log(cr / cr.shift(21)) * 100.0).dropna()
                z_crd = _zscore_last(mom, window=252)
                comps["hyg_lqd_21d_pct"] = safe_float(mom.iloc[-1], digits=2)
                if z_crd is not None:
                    z_parts.append((z_crd, 0.18))

        # Carry Proxy (AUDJPY=X from cross_asset_leading_daily_v1)
        if "AUDJPY=X" in etf and len(etf["AUDJPY=X"]) >= 30:
            aj = (np.log(etf["AUDJPY=X"] / etf["AUDJPY=X"].shift(21)) * 100.0).dropna()
            z_aj = _zscore_last(aj, window=252)
            comps["audjpy_21d_pct"] = safe_float(aj.iloc[-1], digits=2)
            if z_aj is not None:
                z_parts.append((z_aj, 0.14))

        if not z_parts:
            return {
                "id": "TAPE_LEAD_SCORE",
                "name": "Market-Implied Internal Tape & Credit Lead",
                "lead_horizon": "2–6 Weeks",
                "score_0_100": None,
                "z_score": None,
                "state": "DATA_UNAVAILABLE",
                "spy_divergence_warning": False,
                "components": comps,
                "plain_english_summary": "Cross-asset ETF tape series unavailable in DB.",
                "what_change_means": "Detects stealth cyclical/credit weakness 2–6 weeks before cap-weighted SPY breaks down.",
            }

        w_sum = sum(w for _, w in z_parts)
        comp_z = round(sum(z * w for z, w in z_parts) / max(1e-6, w_sum), 2)
        sc = _score_from_z(comp_z)

        spy_z = None
        if "SPY" in etf and len(etf["SPY"]) >= 70:
            spy_21 = (np.log(etf["SPY"] / etf["SPY"].shift(21)) * 100.0).dropna()
            spy_z = _zscore_last(spy_21, window=252)
            comps["spy_21d_z"] = spy_z

        divergence_warn = bool(spy_z is not None and (spy_z - comp_z) >= 1.25 and comp_z < -0.25)
        comps["spy_minus_tape_z"] = round(spy_z - comp_z, 2) if spy_z is not None else None

        return {
            "id": "TAPE_LEAD_SCORE",
            "name": "Market-Implied Internal Tape & Credit Lead",
            "lead_horizon": "2–6 Weeks",
            "score_0_100": sc,
            "z_score": comp_z,
            "state": "WARNING" if divergence_warn else _state_from_score(sc),
            "spy_divergence_warning": divergence_warn,
            "components": comps,
            "plain_english_summary": (
                f"Internal tape score is {sc}/100 ({comp_z:+.2f}s) across base-100 Cyclicals/Defensives, SPHB/SPLV, IWM/SPY, RSP/SPY, HY credit, and AUD/JPY carry."
                + (" DIVERGENCE WARNING: SPY rallies are hollow while internals lag!" if divergence_warn else "")
            ),
            "what_change_means": "When SPY outperforms internal risk ratios by >1.25s while Tape Z < 0, narrow mega-cap breadth often precedes a 2–6W pullback.",
        }

    # --------------------------------------------------------------------------
    # Indicator 5: Vol-Surface Tail-Stress & Dealer-Fragility Lead (5–20D Lead)
    # --------------------------------------------------------------------------
    @classmethod
    def _calc_vol_tail_lead(
        cls,
        vol_rows: List[OptionsVolHistory],
        skew_rows: List[OptionsSkewHistory],
        spy_dc: Optional[OptionsDualClockCache],
        cftc: Dict[str, Any],
    ) -> Dict[str, Any]:
        if len(vol_rows) < 25:
            return {
                "id": "VOL_TAIL_LEAD",
                "name": "Vol-Surface Tail Stress & Dealer Fragility",
                "lead_horizon": "5–20 Trading Days",
                "score_0_100": None,
                "z_score": None,
                "state": "DATA_UNAVAILABLE",
                "fragility_multiplier": 1.0,
                "components": {},
                "plain_english_summary": "OptionsVolHistory DB table has fewer than 25 daily observations.",
                "what_change_means": "Tracks front-end term kink (VIX9D/VIX), implied correlation surges (COR1M), and bond-vol MOVE stress 5–20D before VIX spikes.",
            }

        df = pd.DataFrame([
            {
                "vix": r.vix,
                "vix9d": r.vix9d,
                "vix3m": r.vix3m,
                "vix6m": r.vix6m,
                "skew": r.cboe_skew,
                "cor1m": r.cor1m,
                "move": r.move_index,
                "spy_close": r.spy_close,
            }
            for r in vol_rows
        ])
        z_parts: List[Tuple[float, float]] = []
        comps: Dict[str, Any] = {}

        if df["vix9d"].notna().sum() >= 25 and df["vix"].notna().sum() >= 25:
            ts_front = (df["vix9d"] / df["vix"].replace(0, np.nan)).dropna()
            z_f = _zscore_last(ts_front, window=252)
            comps["vix9d_vix_ratio"] = safe_float(ts_front.iloc[-1], digits=3)
            if z_f is not None:
                z_parts.append((z_f, 0.25))

        if df["vix"].notna().sum() >= 25 and df["vix3m"].notna().sum() >= 25:
            ts_mid = (df["vix"] / df["vix3m"].replace(0, np.nan)).dropna()
            z_m = _zscore_last(ts_mid, window=252)
            comps["vix_vix3m_ratio"] = safe_float(ts_mid.iloc[-1], digits=3)
            if z_m is not None:
                z_parts.append((z_m, 0.20))

        if df["cor1m"].notna().sum() >= 25:
            c_chg = df["cor1m"].diff(10).dropna()
            z_cor = _zscore_last(c_chg, window=252)
            comps["cor1m_latest"] = safe_float(df["cor1m"].dropna().iloc[-1], digits=1)
            comps["cor1m_10d_chg"] = safe_float(c_chg.iloc[-1], digits=2) if not c_chg.empty else None
            if z_cor is not None:
                z_parts.append((z_cor, 0.20))

        if df["move"].notna().sum() >= 25:
            m_chg = df["move"].diff(20).dropna()
            z_mv = _zscore_last(m_chg, window=252)
            comps["move_latest"] = safe_float(df["move"].dropna().iloc[-1], digits=1)
            if z_mv is not None:
                z_parts.append((z_mv, 0.20))

        if skew_rows and len(skew_rows) >= 20:
            sk_s = pd.Series([float(r.skew_25d_30d) for r in skew_rows if r.skew_25d_30d is not None])
            if len(sk_s) >= 20:
                z_sk = _zscore_last(sk_s, window=252)
                comps["spy_25d_skew"] = safe_float(sk_s.iloc[-1], digits=2)
                if z_sk is not None:
                    z_parts.append((z_sk, 0.15))
        elif df["skew"].notna().sum() >= 25 and df["vix"].notna().sum() >= 25:
            sk_v = (df["skew"] / df["vix"].replace(0, np.nan)).dropna()
            z_sk = _zscore_last(sk_v, window=252)
            if z_sk is not None:
                z_parts.append((z_sk, 0.15))

        w_sum = sum(w for _, w in z_parts) if z_parts else 1.0
        base_z = sum(z * w for z, w in z_parts) / max(1e-6, w_sum)

        # FIX P0: Read live `spec_pctile_3y` (with legacy `percentile_3y` fallback)
        vx_spec_pctl = None
        for it in (cftc.get("items") or []):
            if str(it.get("symbol") or "").upper() == "VX":
                vx_spec_pctl = _cot_spec_pctile(it)
                break

        near_neg_gamma = False
        if spy_dc is not None and spy_dc.clock1_json:
            try:
                c1 = json.loads(spy_dc.clock1_json)
                gf = safe_float(c1.get("gamma_flip"), digits=2)
                sp = safe_float(spy_dc.spot_price, digits=2)
                if gf is not None and sp is not None and sp <= gf * 1.015:
                    near_neg_gamma = True
                    comps["spy_vs_gamma_flip_pct"] = round(((sp / gf) - 1.0) * 100.0, 2)
            except Exception:
                pass

        mult = 1.25 if (vx_spec_pctl is not None and vx_spec_pctl <= 20.0 and near_neg_gamma) else 1.0
        comps["vx_cot_pctl"] = vx_spec_pctl
        comps["fragility_multiplier"] = mult

        final_z = round(base_z * mult, 2)
        sc = _score_from_z(final_z)  # Higher = greater tail stress
        return {
            "id": "VOL_TAIL_LEAD",
            "name": "Vol-Surface Tail Stress & Dealer Fragility",
            "lead_horizon": "5–20 Trading Days",
            "score_0_100": sc,
            "z_score": final_z,
            "state": _state_from_score(sc, stress_if_high=True),
            "fragility_multiplier": mult,
            "components": comps,
            "plain_english_summary": f"Vol Tail-Stress sits at {sc}/100 ({final_z:+.2f}s, mult {mult:.2f}x) from front-term kink, COR1M correlation compression, ^MOVE velocity, and 25D skew.",
            "what_change_means": "High score (>=65 STRESS) flags imminent volatility expansion and dealer negative-gamma acceleration within 5–20 trading days; <=35 signals calm vol carry.",
        }

    # --------------------------------------------------------------------------
    # Indicator 6: Cross-Asset Smart-Money Unwind Tension Lead (4–12W Lead)
    # --------------------------------------------------------------------------
    @classmethod
    def _calc_cot_unwind_lead(cls, cftc: Dict[str, Any]) -> Dict[str, Any]:
        items = cftc.get("items") or [] if isinstance(cftc, dict) else []
        if not items:
            return {
                "id": "COT_UNWIND_LEAD",
                "name": "Smart-Money COT Crowding & Unwind Tension",
                "lead_horizon": "4–12 Weeks",
                "score_0_100": None,
                "z_score": None,
                "state": "DATA_UNAVAILABLE",
                "components": {},
                "plain_english_summary": "156-week CFTC COT positioning matrix unavailable in DB cache.",
                "what_change_means": "Surfaces crowded leveraged positions in US Equities (ES/NQ), Yen Carry (6J), Bonds (ZN/ZB), and Commodities (HG/CL) vulnerable to air-pocket unwinds.",
            }

        by_sym = {str(it.get("symbol") or "").upper(): it for it in items}
        jpy_pctl = _cot_spec_pctile(by_sym.get("6J") or {})
        eq_pctls = [_cot_spec_pctile(by_sym.get(k) or {}) for k in ("ES", "NQ", "RTY")]
        eq_pctls = [v for v in eq_pctls if v is not None]
        eq_mean = round(sum(eq_pctls) / len(eq_pctls), 1) if eq_pctls else None

        comm_spreads = []
        for k in ("HG", "CL", "GC"):
            it = by_sym.get(k) or {}
            cp = _cot_comm_pctile(it)
            sp = _cot_spec_pctile(it)
            if cp is not None and sp is not None:
                comm_spreads.append(cp - sp)
        comm_smart_spread = round(sum(comm_spreads) / len(comm_spreads), 1) if comm_spreads else None

        extreme_list = []
        for sym, it in by_sym.items():
            sp = _cot_spec_pctile(it)
            if sp is not None and (sp >= 85.0 or sp <= 15.0):
                extreme_list.append(f"{sym} ({sp:.0f}th)")

        deviations = []
        if eq_mean is not None:
            deviations.append(abs(eq_mean - 50.0) / 25.0)
        if jpy_pctl is not None:
            deviations.append(abs(jpy_pctl - 50.0) / 25.0)
        if comm_smart_spread is not None:
            deviations.append(abs(comm_smart_spread) / 35.0)

        avg_tension_z = round(sum(deviations) / max(1, len(deviations)), 2) if deviations else 0.0
        sc = round(max(5.0, min(95.0, 25.0 + avg_tension_z * 32.0)), 1)
        comps = {
            "equity_spec_mean_pctl": eq_mean,
            "yen_6j_spec_pctl": jpy_pctl,
            "comm_smart_minus_spec_spread": comm_smart_spread,
            "extremes_156w": extreme_list[:6],
        }
        return {
            "id": "COT_UNWIND_LEAD",
            "name": "Smart-Money COT Crowding & Unwind Tension",
            "lead_horizon": "4–12 Weeks",
            "score_0_100": sc,
            "z_score": avg_tension_z,
            "state": _state_from_score(sc, stress_if_high=True),
            "components": comps,
            "plain_english_summary": f"COT crowding tension is {sc}/100 with {len(extreme_list)} 156W extremes ({', '.join(extreme_list[:3]) or 'none'}; Yen 6J at {jpy_pctl if jpy_pctl is not None else 'N/A'}th pctl).",
            "what_change_means": "Scores >65 warn of air-pocket positioning unwinds (e.g. crowded Yen carry shorts or equity spec longs); positive commercial-minus-spec spread supports hard-asset accumulation.",
        }

    # ==========================================================================
    # PILLAR 2 — 5 Zero-API Synthetic Leading Risk & Regime Gauges
    # (Strictly DB-hydrated; ZERO network calls; ZERO Options Replay dependency)
    # ==========================================================================

    @classmethod
    def _calc_credit_vol_dislocation(
        cls,
        fred: Dict[str, pd.Series],
        vol_rows: List[OptionsVolHistory],
    ) -> Dict[str, Any]:
        """
        CREDIT_VOL_DISLOC_LEAD (2–8W Equity Lead):
        - 40% rolling Z of ln(BAMLH0A0HYM2 / VIX)
        - 35% 20D OLS residual Z of ΔHY_OAS regressed on ΔVIX and ΔMOVE
        - 25% Z(BAMLH0A3HYC - BAMLH0A0HYM2) - Z(VIX / VIX3M)
        """
        if "BAMLH0A0HYM2" not in fred or len(vol_rows) < 25:
            return {
                "id": "CREDIT_VOL_DISLOC_LEAD",
                "name": "Credit-vs-Vol Dislocation Z-Spread",
                "lead_horizon": "2–8 Weeks",
                "credit_vol_disloc_z": None,
                "state": "DATA_UNAVAILABLE",
                "components": {},
                "plain_english_summary": "HY OAS or OptionsVolHistory unavailable to measure credit-vs-vol divergence.",
            }

        vdf = pd.DataFrame([
            {
                "dt": pd.Timestamp(r.trade_date).normalize(),
                "vix": r.vix,
                "vix3m": r.vix3m,
                "move": r.move_index,
            }
            for r in vol_rows
            if r.trade_date is not None
        ]).set_index("dt")
        vdf = vdf[~vdf.index.duplicated(keep="last")].sort_index()

        hy = fred["BAMLH0A0HYM2"] * 100.0 if float(fred["BAMLH0A0HYM2"].iloc[-1]) < 20.0 else fred["BAMLH0A0HYM2"]
        merged = pd.DataFrame({"hy_bps": hy}).join(vdf, how="inner").ffill().dropna(subset=["hy_bps", "vix"])
        if len(merged) < 25:
            return {
                "id": "CREDIT_VOL_DISLOC_LEAD",
                "name": "Credit-vs-Vol Dislocation Z-Spread",
                "lead_horizon": "2–8 Weeks",
                "credit_vol_disloc_z": None,
                "state": "DATA_UNAVAILABLE",
                "components": {},
                "plain_english_summary": "Insufficient overlapping HY OAS & VIX observations.",
            }

        parts: List[Tuple[float, float]] = []
        comps: Dict[str, Any] = {}

        # 1) 40%: Z(ln(HY_OAS / VIX))
        ratio = (merged["hy_bps"] / merged["vix"].replace(0, np.nan)).replace([np.inf, -np.inf], np.nan).dropna()
        ratio = ratio[ratio > 0]
        if len(ratio) >= 20:
            ln_r = np.log(ratio)
            z_ln = _zscore_last(ln_r, window=252)
            comps["hy_vix_ratio"] = safe_float(ratio.iloc[-1], digits=2)
            comps["z_ln_hy_vix"] = z_ln
            if z_ln is not None:
                parts.append((z_ln, 0.40))

        # 2) 35%: 20D OLS residual Z of ΔHY_OAS on ΔVIX & ΔMOVE
        if merged["move"].notna().sum() >= 25:
            d_hy = merged["hy_bps"].diff(20)
            d_vix = merged["vix"].diff(20)
            d_move = merged["move"].diff(20)
            reg_df = pd.DataFrame({"y": d_hy, "vix": d_vix, "move": d_move}).dropna()
            if len(reg_df) >= 25:
                try:
                    X = np.column_stack([
                        np.ones(len(reg_df)),
                        reg_df["vix"].to_numpy(dtype=float),
                        reg_df["move"].to_numpy(dtype=float),
                    ])
                    y = reg_df["y"].to_numpy(dtype=float)
                    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
                    resid = pd.Series(y - X @ beta, index=reg_df.index)
                    z_res = _zscore_last(resid, window=252)
                    comps["ols_resid_bps"] = safe_float(resid.iloc[-1], digits=1)
                    comps["z_ols_resid"] = z_res
                    if z_res is not None:
                        parts.append((z_res, 0.35))
                except Exception:
                    pass

        # 3) 25%: Z(CCC - HY) - Z(VIX / VIX3M)
        if "BAMLH0A3HYC" in fred and merged["vix3m"].notna().sum() >= 20:
            ccc = fred["BAMLH0A3HYC"] * 100.0 if float(fred["BAMLH0A3HYC"].iloc[-1]) < 40.0 else fred["BAMLH0A3HYC"]
            ccc_hy = (ccc - hy.reindex(ccc.index, method="ffill")).dropna()
            ts_mid = (merged["vix"] / merged["vix3m"].replace(0, np.nan)).dropna()
            z_ccc = _zscore_last(ccc_hy, window=252)
            z_ts = _zscore_last(ts_mid, window=252)
            if z_ccc is not None and z_ts is not None:
                diff_z = round(z_ccc - z_ts, 2)
                comps["ccc_minus_hy_bps"] = safe_float(ccc_hy.iloc[-1], digits=1)
                comps["z_ccc_minus_vix_ts"] = diff_z
                parts.append((diff_z, 0.25))

        if not parts:
            return {
                "id": "CREDIT_VOL_DISLOC_LEAD",
                "name": "Credit-vs-Vol Dislocation Z-Spread",
                "lead_horizon": "2–8 Weeks",
                "credit_vol_disloc_z": None,
                "state": "DATA_UNAVAILABLE",
                "components": comps,
                "plain_english_summary": "Insufficient overlapping inputs for Credit-vs-Vol dislocation regression.",
            }

        w_sum = sum(w for _, w in parts)
        disloc_z = round(sum(z * w for z, w in parts) / max(1e-6, w_sum), 2)
        if disloc_z >= 1.25:
            state = "CREDIT_WARNING_VOL_COMPLACENT"
            summary = f"Dislocation Z={disloc_z:+.2f}: Credit spreads are pricing MORE stress than equity VIX (smart-money caution ahead of vol repricing)."
        elif disloc_z <= -1.25:
            state = "VOL_PANIC_CREDIT_CALM"
            summary = f"Dislocation Z={disloc_z:+.2f}: Equity VIX is panicking while credit remains calm (often a tactical dip-buy / vol-crush setup)."
        else:
            state = "ALIGNED"
            summary = f"Dislocation Z={disloc_z:+.2f}: High-yield credit and equity volatility are broadly aligned."

        return {
            "id": "CREDIT_VOL_DISLOC_LEAD",
            "name": "Credit-vs-Vol Dislocation Z-Spread",
            "lead_horizon": "2–8 Weeks",
            "credit_vol_disloc_z": disloc_z,
            "state": state,
            "components": comps,
            "plain_english_summary": summary,
        }

    @classmethod
    def _calc_dealer_convexity_fragility(
        cls,
        spy_dc: Optional[OptionsDualClockCache],
        vol_rows: List[OptionsVolHistory],
        latest_cf: Optional[CapitalFlowSnapshot],
        cftc: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        DEALER_CONVEXITY_FRAGILITY (0–100 Air-Pocket Lead, 1–15D):
        ZERO dependency on `options_daily_replay_ledger` (100% isolated from Options Replay).
        Weights: 0.30*S_GEX_neg + 0.20*S_GammaDist + 0.15*S_FlowRebal
                 + 0.15*S_ShortVolHeat + 0.10*S_Blackout + 0.10*S_VXCrowd
        """
        parts: List[Tuple[float, float]] = []
        comps: Dict[str, Any] = {}

        # 1) OptionsDualClockCache (SPY): Net GEX + Gamma Flip Distance
        if spy_dc is not None and spy_dc.clock1_json:
            try:
                c1 = json.loads(spy_dc.clock1_json)
                net_gex_m = safe_float(c1.get("net_gex_m"), digits=2)
                gf = safe_float(c1.get("gamma_flip"), digits=2)
                spot = safe_float(spy_dc.spot_price, digits=2)
                d_opex = c1.get("days_to_opex")
                comps["spy_net_gex_m"] = net_gex_m
                comps["gamma_flip"] = gf
                comps["spot_price"] = spot
                comps["days_to_opex"] = d_opex
                if net_gex_m is not None:
                    # Negative GEX amplifies dealer hedging; map [-2000M, +2000M] -> [95, 5]
                    s_gex = max(5.0, min(95.0, 50.0 - 45.0 * math.tanh(net_gex_m / 1200.0)))
                    comps["s_gex_neg"] = round(s_gex, 1)
                    parts.append((s_gex, 0.30))
                if gf is not None and spot is not None and gf > 0:
                    dist_pct = ((spot / gf) - 1.0) * 100.0
                    comps["spot_vs_gamma_flip_pct"] = round(dist_pct, 2)
                    # Below or right at flip -> fragile; >+4% above flip -> pinned
                    s_gd = max(5.0, min(95.0, 65.0 - 15.0 * dist_pct))
                    comps["s_gamma_dist"] = round(s_gd, 1)
                    parts.append((s_gd, 0.20))
            except Exception:
                pass

        # 2) Systematic/Leveraged flow rebalance pressure from CapitalFlowSnapshot
        if latest_cf is not None:
            rebal_bn = abs(float(latest_cf.leveraged_eod_rebalance_bn or 0.0))
            bb_ratio = float(latest_cf.bear_bull_flow_ratio or 1.0) if latest_cf.bear_bull_flow_ratio is not None else 1.0
            comps["leveraged_eod_rebal_abs_bn"] = round(rebal_bn, 3)
            comps["bear_bull_flow_ratio"] = round(bb_ratio, 3)
            s_flow = max(10.0, min(95.0, 25.0 + min(45.0, rebal_bn * 15.0) + max(0.0, (bb_ratio - 1.0) * 25.0)))
            comps["s_flow_rebal"] = round(s_flow, 1)
            parts.append((s_flow, 0.15))

        # 3) Short-dated vol kink (VIX9D / VIX)
        if vol_rows:
            last_v = vol_rows[-1]
            if last_v.vix9d is not None and last_v.vix is not None and float(last_v.vix) > 0:
                ratio = float(last_v.vix9d) / float(last_v.vix)
                comps["vix9d_vix_ratio"] = round(ratio, 3)
                # 0.78 -> ~20 (calm), 1.00 -> ~65 (stressed), 1.15 -> ~95 (acute)
                s_sv = max(5.0, min(95.0, 20.0 + (ratio - 0.78) * 204.0))
                comps["s_short_vol_heat"] = round(s_sv, 1)
                parts.append((s_sv, 0.15))

        # 4) Corporate buyback Rule 10b-18 blackout status
        blackout = _compute_buyback_blackout_status_safe()
        comps["buyback_blackout_status"] = blackout
        s_bo = 80.0 if blackout == "BLACKOUT_LOCKOUT" else (50.0 if blackout == "REOPENING" else 20.0)
        comps["s_blackout"] = s_bo
        parts.append((s_bo, 0.10))

        # 5) CFTC VX (VIX futures) speculator crowding (short-vol extreme <= 20th pctl)
        vx_pctl = None
        for it in (cftc.get("items") or []):
            if str(it.get("symbol") or "").upper() == "VX":
                vx_pctl = _cot_spec_pctile(it)
                break
        if vx_pctl is not None:
            comps["vx_spec_pctile_3y"] = vx_pctl
            s_vx = max(5.0, min(95.0, 100.0 - vx_pctl))
            comps["s_vx_crowd"] = round(s_vx, 1)
            parts.append((s_vx, 0.10))

        if len(parts) < 2:
            return {
                "id": "DEALER_CONVEXITY_FRAGILITY",
                "name": "Dealer Convexity Fragility Index (DCFI)",
                "lead_horizon": "1–15 Trading Days",
                "dealer_convexity_fragility": None,
                "state": "DATA_UNAVAILABLE",
                "components": comps,
                "plain_english_summary": "Insufficient dealer GEX or vol-term inputs to compute DCFI.",
            }

        w_sum = sum(w for _, w in parts)
        dcfi = round(sum(s * w for s, w in parts) / max(1e-6, w_sum), 1)
        state = (
            "AIR_POCKET_FRAGILE"
            if dcfi >= 75.0
            else ("ELEVATED_FRAGILITY" if dcfi >= 55.0 else "PINNED_STABLE")
        )
        return {
            "id": "DEALER_CONVEXITY_FRAGILITY",
            "name": "Dealer Convexity Fragility Index (DCFI)",
            "lead_horizon": "1–15 Trading Days",
            "dealer_convexity_fragility": dcfi,
            "state": state,
            "components": comps,
            "plain_english_summary": f"DCFI stands at {dcfi}/100 ({state}; buybacks {blackout}, VIX9D/VIX {comps.get('vix9d_vix_ratio', 'N/A')}).",
        }

    @classmethod
    def _calc_reserve_lclor_lead(
        cls,
        fred: Dict[str, pd.Series],
        gms: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        RESERVE_LCLOR_LEAD (Bank Reserve Scarcity Distance to 9.5% LCLoR & Runway Weeks):
        Fixes the 5-month BEA GDP lag by projecting latest GDP forward using live
        real_gdp_yoy + headline_cpi_yoy nowcast from `global_macro_state_master`.
        """
        if "WRESBAL" not in fred or "GDP" not in fred or fred["WRESBAL"].empty or fred["GDP"].empty:
            return {
                "id": "RESERVE_LCLOR_LEAD",
                "name": "Bank Reserve Scarcity (LCLoR 9.5% Floor)",
                "lead_horizon": "4–26 Weeks",
                "reserve_to_gdp_pct": None,
                "reserve_lclor_distance_pp": None,
                "reserve_runway_weeks": None,
                "state": "DATA_UNAVAILABLE",
                "components": {},
                "plain_english_summary": "WRESBAL or GDP series unavailable in DB.",
            }

        wres_s = fred["WRESBAL"]
        # FRED WRESBAL is in $ Millions (typically ~3,000,000); GDP is in $ Billions (~29,000)
        wres_latest_raw = float(wres_s.iloc[-1])
        wres_bn = wres_latest_raw / 1000.0 if wres_latest_raw > 50000.0 else wres_latest_raw
        gdp_bn = float(fred["GDP"].iloc[-1])
        gdp_date = fred["GDP"].index[-1].date()
        wres_date = wres_s.index[-1].date()

        # Project BEA GDP forward to wres_date using live nominal nowcast (real + CPI)
        nowcast_real = safe_float(((gms.get("nowcast") or {}).get("real_gdp_yoy")), default=2.0)
        nowcast_cpi = safe_float(((gms.get("nowcast") or {}).get("headline_cpi_yoy")), default=2.5)
        nom_growth_pct = max(0.0, min(12.0, (nowcast_real or 2.0) + (nowcast_cpi or 2.5)))
        lag_years = max(0.0, (wres_date - gdp_date).days / 365.25)
        nowcast_gdp_bn = gdp_bn * math.pow(1.0 + nom_growth_pct / 100.0, lag_years)

        rrp_bn = float(fred["RRPONTSYD"].iloc[-1]) if ("RRPONTSYD" in fred and not fred["RRPONTSYD"].empty) else 0.0
        reserve_to_gdp = (wres_bn / max(1.0, nowcast_gdp_bn)) * 100.0
        lclor_floor = 9.5
        distance_pp = reserve_to_gdp - lclor_floor

        # 13W drain velocity ($B/wk)
        drain_per_wk_bn = None
        if len(wres_s) >= 14:
            prev_raw = float(wres_s.iloc[-14])
            prev_bn = prev_raw / 1000.0 if prev_raw > 50000.0 else prev_raw
            drain_per_wk_bn = (wres_bn - prev_bn) / 13.0
        elif len(wres_s) >= 5:
            prev_raw = float(wres_s.iloc[0])
            prev_bn = prev_raw / 1000.0 if prev_raw > 50000.0 else prev_raw
            wks = max(1.0, (wres_s.index[-1] - wres_s.index[0]).days / 7.0)
            drain_per_wk_bn = (wres_bn - prev_bn) / wks

        runway_weeks: Optional[float] = None
        excess_bn = (distance_pp / 100.0) * nowcast_gdp_bn + max(0.0, rrp_bn)
        if drain_per_wk_bn is not None and drain_per_wk_bn < -1.0 and excess_bn > 0:
            runway_weeks = round(excess_bn / abs(drain_per_wk_bn), 1)

        sofr_iorb_bps = None
        if "SOFR" in fred and "IORB" in fred and not fred["SOFR"].empty and not fred["IORB"].empty:
            sofr_iorb_bps = safe_float(
                (float(fred["SOFR"].iloc[-1]) - float(fred["IORB"].iloc[-1])) * 100.0,
                digits=1,
            )

        if distance_pp <= 0.75 or (runway_weeks is not None and runway_weeks <= 16.0):
            state = "SCARCITY_ALERT"
        elif distance_pp <= 1.5 or (runway_weeks is not None and runway_weeks <= 32.0):
            state = "WATCH"
        else:
            state = "AMPLE"

        return {
            "id": "RESERVE_LCLOR_LEAD",
            "name": "Bank Reserve Scarcity (LCLoR 9.5% Floor)",
            "lead_horizon": "4–26 Weeks",
            "reserve_to_gdp_pct": round(reserve_to_gdp, 2),
            "reserve_lclor_distance_pp": round(distance_pp, 2),
            "reserve_runway_weeks": runway_weeks,
            "state": state,
            "components": {
                "wresbal_bn": round(wres_bn, 1),
                "rrp_buffer_bn": round(rrp_bn, 1),
                "nowcast_nominal_gdp_bn": round(nowcast_gdp_bn, 1),
                "bea_gdp_lag_years": round(lag_years, 2),
                "nominal_growth_assumption_pct": round(nom_growth_pct, 2),
                "reserve_13w_vel_bn_per_wk": round(drain_per_wk_bn, 2) if drain_per_wk_bn is not None else None,
                "sofr_iorb_bps": sofr_iorb_bps,
                "lclor_floor_pct": lclor_floor,
            },
            "plain_english_summary": (
                f"Reserves/Nowcast-GDP sit at {reserve_to_gdp:.2f}% ({distance_pp:+.2f}pp vs 9.5% LCLoR floor; "
                f"runway {f'{runway_weeks:.0f}w' if runway_weeks is not None else 'EXPANDING'}, RRP ${rrp_bn:.0f}B)."
            ),
        }

    @classmethod
    def _calc_cassi_stress_sync(
        cls,
        market_daily: Dict[str, pd.Series],
        etf: Dict[str, pd.Series],
        fred: Dict[str, pd.Series],
        vol_rows: List[OptionsVolHistory],
        cross_asset_alpha: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        CASSI_STRESS_SYNC (0–100 Systemic Contagion vs Noise, 5–20D):
        - 35% 63D PCA Absorption Ratio Z across up to 8 orthogonal assets
        - 35% 8-channel Orthogonal Stress Breadth %
        - 15% Diebold-Yilmaz `systemic_connectedness_pct` from `cross_asset_alpha_master_v1`
        - 15% Z-score of 10D change in `COR1M` from `OptionsVolHistory`
        """
        weighted_scores: List[Tuple[float, float]] = []
        comps: Dict[str, Any] = {}

        # 1) 35%: 63D PCA Absorption Ratio (share of total variance explained by top 2 PCs)
        pca_inputs = []
        pca_names = []
        for tk in _CASSI_PCA_TICKERS:
            s = market_daily.get(tk) if tk in market_daily else etf.get(tk)
            if s is not None and len(s) >= 65:
                pca_inputs.append(s)
                pca_names.append(tk)
        if len(pca_inputs) >= 5:
            px_df = pd.concat(pca_inputs, axis=1).ffill().dropna()
            px_df.columns = pca_names
            ret_df = np.log(px_df / px_df.shift(1)).replace([np.inf, -np.inf], np.nan).dropna()
            if len(ret_df) >= 63:
                try:
                    ar_vals = []
                    for end_i in range(63, len(ret_df) + 1):
                        win = ret_df.iloc[end_i - 63 : end_i].to_numpy(dtype=float)
                        corr = np.corrcoef(win, rowvar=False)
                        if np.isnan(corr).any():
                            continue
                        eigvals = np.sort(np.linalg.eigvalsh(corr))[::-1]
                        tot = float(np.sum(np.maximum(eigvals, 0.0)))
                        if tot > 0:
                            ar_vals.append(float(np.sum(eigvals[:2])) / tot)
                    if len(ar_vals) >= 10:
                        ar_s = pd.Series(ar_vals)
                        ar_latest = float(ar_s.iloc[-1])
                        z_ar = _zscore_last(ar_s, window=min(126, len(ar_s)))
                        comps["pca_absorption_ratio"] = round(ar_latest, 3)
                        comps["pca_absorption_z"] = z_ar
                        comps["pca_assets_used"] = len(pca_names)
                        s_ar = _score_from_z(z_ar) if z_ar is not None else round(ar_latest * 100.0, 1)
                        weighted_scores.append((float(s_ar), 0.35))
                    elif ar_vals:
                        ar_latest = float(ar_vals[-1])
                        comps["pca_absorption_ratio"] = round(ar_latest, 3)
                        comps["pca_assets_used"] = len(pca_names)
                        s_ar = max(5.0, min(95.0, (ar_latest - 0.30) / 0.45 * 90.0))
                        weighted_scores.append((s_ar, 0.35))
                except Exception:
                    pass

        # 2) 35%: 8-channel Orthogonal Stress Breadth %
        stressed = 0
        total_ch = 0
        channels: Dict[str, bool] = {}

        if vol_rows:
            lv = vol_rows[-1]
            if lv.vix is not None:
                total_ch += 1
                hit = float(lv.vix) > 20.0
                channels["vix_gt_20"] = hit
                stressed += int(hit)
            if lv.vix9d is not None and lv.vix is not None and float(lv.vix) > 0:
                total_ch += 1
                hit = (float(lv.vix9d) / float(lv.vix)) > 1.0
                channels["vix9d_inversion"] = hit
                stressed += int(hit)
            if lv.move_index is not None:
                total_ch += 1
                hit = float(lv.move_index) > 105.0
                channels["move_gt_105"] = hit
                stressed += int(hit)

        if "BAMLH0A0HYM2" in fred and len(fred["BAMLH0A0HYM2"]) >= 21:
            hy_d20_bps = float(fred["BAMLH0A0HYM2"].iloc[-1] - fred["BAMLH0A0HYM2"].iloc[-21]) * 100.0
            total_ch += 1
            hit = hy_d20_bps > 25.0
            channels["hy_oas_20d_gt_25bps"] = hit
            stressed += int(hit)

        if "SOFR" in fred and "IORB" in fred and not fred["SOFR"].empty and not fred["IORB"].empty:
            sp_bps = (float(fred["SOFR"].iloc[-1]) - float(fred["IORB"].iloc[-1])) * 100.0
            total_ch += 1
            hit = sp_bps > 0.0
            channels["sofr_gt_iorb"] = hit
            stressed += int(hit)

        if "SPY" in etf and len(etf["SPY"]) >= 20:
            spy_s = etf["SPY"]
            total_ch += 1
            hit = float(spy_s.iloc[-1]) < float(spy_s.tail(20).mean())
            channels["spy_below_20d_ma"] = hit
            stressed += int(hit)

        if "HYG" in etf and "TLT" in etf and len(etf["HYG"]) >= 21 and len(etf["TLT"]) >= 21:
            ht = (etf["HYG"] / etf["TLT"].reindex(etf["HYG"].index, method="ffill")).dropna()
            if len(ht) >= 21:
                total_ch += 1
                hit = float(ht.iloc[-1]) < float(ht.iloc[-21])
                channels["hyg_tlt_falling_21d"] = hit
                stressed += int(hit)

        if "UUP" in etf and len(etf["UUP"]) >= 21:
            u_ret = (float(etf["UUP"].iloc[-1]) / max(1e-6, float(etf["UUP"].iloc[-21])) - 1.0) * 100.0
            total_ch += 1
            hit = u_ret >= 2.0
            channels["usd_spike_21d"] = hit
            stressed += int(hit)

        if total_ch >= 4:
            breadth_pct = round((stressed / total_ch) * 100.0, 1)
            comps["stress_breadth_pct"] = breadth_pct
            comps["stress_channels_active"] = f"{stressed}/{total_ch}"
            comps["channels"] = channels
            weighted_scores.append((breadth_pct, 0.35))

        # 3) 15%: Diebold-Yilmaz systemic connectedness %
        dy_pct = safe_float(
            ((cross_asset_alpha.get("spillover_leadership") or {}).get("systemic_connectedness_pct"))
            if isinstance(cross_asset_alpha, dict)
            else None,
            digits=1,
        )
        if dy_pct is None and isinstance(cross_asset_alpha, dict):
            dy_pct = safe_float(((cross_asset_alpha.get("summary_strip") or {}).get("systemic_connectedness_pct")), digits=1)
        if dy_pct is not None:
            comps["diebold_yilmaz_connectedness_pct"] = dy_pct
            weighted_scores.append((max(0.0, min(100.0, dy_pct)), 0.15))

        # 4) 15%: Z-score of 10D change in COR1M
        cor_vals = [float(r.cor1m) for r in vol_rows if r.cor1m is not None]
        if len(cor_vals) >= 25:
            c_chg = pd.Series(cor_vals).diff(10).dropna()
            z_cor = _zscore_last(c_chg, window=252)
            comps["cor1m_10d_chg"] = safe_float(c_chg.iloc[-1], digits=2) if not c_chg.empty else None
            comps["z_cor1m_10d_chg"] = z_cor
            if z_cor is not None:
                weighted_scores.append((float(_score_from_z(z_cor)), 0.15))

        if not weighted_scores:
            return {
                "id": "CASSI_STRESS_SYNC",
                "name": "Cross-Asset Stress Synchronization Index (CASSI)",
                "lead_horizon": "5–20 Trading Days",
                "cassi_stress_sync": None,
                "state": "DATA_UNAVAILABLE",
                "components": comps,
                "plain_english_summary": "Cross-asset stress channels unavailable in DB.",
            }

        w_sum = sum(w for _, w in weighted_scores)
        cassi = round(sum(s * w for s, w in weighted_scores) / max(1e-6, w_sum), 1)
        state = (
            "SYSTEMIC_CONTAGION"
            if cassi >= 70.0
            else ("IDIOSYNCRATIC_NOISE_DIP_BUY" if cassi <= 35.0 else "MIXED_TRANSITION")
        )
        return {
            "id": "CASSI_STRESS_SYNC",
            "name": "Cross-Asset Stress Synchronization Index (CASSI)",
            "lead_horizon": "5–20 Trading Days",
            "cassi_stress_sync": cassi,
            "state": state,
            "components": comps,
            "plain_english_summary": (
                f"CASSI stands at {cassi}/100 ({state}; {comps.get('stress_channels_active', 'N/A')} stress channels, "
                f"PCA AR {comps.get('pca_absorption_ratio', 'N/A')}, DY {dy_pct if dy_pct is not None else 'N/A'}%)."
            ),
        }

    # --------------------------------------------------------------------------
    # Public Entrypoints
    # --------------------------------------------------------------------------
    @classmethod
    def build_leading_payload(cls, force_refresh: bool = False) -> Dict[str, Any]:
        """Builds & caches the 6 core + 5 synthetic leading indicators strictly from DB tables."""
        t0 = time.perf_counter()
        now = time.time()

        if not force_refresh:
            with _MEM_LOCK:
                if _MEM_CACHE["payload"] and (now - _MEM_CACHE["ts"]) < _LEADING_RAM_TTL_SEC:
                    out = dict(_MEM_CACHE["payload"])
                    out["_cache_tier"] = "memory_hot"
                    return out
            try:
                db_hit = StockCompressedStore.get_macro_liquidity_payload(
                    _LEADING_CACHE_KEY, max_age_seconds=_LEADING_DB_TTL_SEC
                )
                if isinstance(db_hit, dict) and db_hit.get("indicators") and db_hit.get("synthetic_leading_suite"):
                    with _MEM_LOCK:
                        _MEM_CACHE["payload"] = db_hit
                        _MEM_CACHE["ts"] = now
                    out = dict(db_hit)
                    out["_cache_tier"] = "database"
                    return out
            except Exception:
                pass

        inp = cls._load_db_inputs()
        fred = inp["fred"]
        etf = inp["etf_closes"]
        market_daily = inp["market_daily_closes"]
        vol_rows = inp["vol_rows"]
        skew_rows = inp["skew_rows"]
        spy_dc = inp["spy_dc"]
        latest_cf = inp["latest_cf"]
        cftc = inp["cftc"]
        caa = inp["cross_asset_alpha"]
        gms = inp["gms"]

        ind1 = cls._calc_fci_liq_lead(fred, etf, vol_rows)
        ind2 = cls._calc_profit_margin_lead(fred, inp["eps_breadth_5d"], inp["eps_sample_count"])
        ind3 = cls._calc_reflation_lead(fred, etf, cftc)
        ind4 = cls._calc_tape_lead(etf, fred)
        ind5 = cls._calc_vol_tail_lead(vol_rows, skew_rows, spy_dc, cftc)
        ind6 = cls._calc_cot_unwind_lead(cftc)

        # 5 Zero-API Synthetic Leading Risk & Regime Gauges
        syn_cvd = cls._calc_credit_vol_dislocation(fred, vol_rows)
        syn_dcfi = cls._calc_dealer_convexity_fragility(spy_dc, vol_rows, latest_cf, cftc)
        syn_lclor = cls._calc_reserve_lclor_lead(fred, gms)
        syn_cassi = cls._calc_cassi_stress_sync(market_daily, etf, fred, vol_rows, caa)

        synthetic_suite = {
            "synth_fci_g": {
                "score": ind1.get("synth_fci_g_score"),
                "impulse_bps": ind1.get("synth_fci_g_impulse_bps"),
                "state": ind1.get("synth_fci_g_state"),
                "nfci_cross_check": ind1.get("nfci_cross_check"),
                "lead_horizon": "2–4 Quarters",
                "plain_english_summary": ind1.get("plain_english_summary"),
            },
            "credit_vol_disloc": syn_cvd,
            "dealer_convexity_fragility": syn_dcfi,
            "reserve_lclor": syn_lclor,
            "cassi_stress_sync": syn_cassi,
        }

        indicators = [ind1, ind2, ind3, ind4, ind5, ind6]

        # Master Leading Composite (0–100, bullish growth/liquidity expansion bias; stress gauges inverted)
        weighted_parts: List[Tuple[float, float]] = []
        weights = {
            "FCI_LIQ_LEAD": 0.25,
            "PROFIT_MARGIN_LEAD": 0.20,
            "REFLATION_LEAD": 0.15,
            "TAPE_LEAD_SCORE": 0.20,
            "VOL_TAIL_LEAD": 0.15,
            "COT_UNWIND_LEAD": 0.05,
        }
        for ind in indicators:
            sc = ind.get("score_0_100")
            if sc is None:
                continue
            val = (100.0 - float(sc)) if ind["id"] in ("VOL_TAIL_LEAD", "COT_UNWIND_LEAD") else float(sc)
            weighted_parts.append((val, weights[ind["id"]]))

        if weighted_parts:
            w_tot = sum(w for _, w in weighted_parts)
            master_score = round(sum(v * w for v, w in weighted_parts) / max(1e-6, w_tot), 1)
        else:
            master_score = None

        # Forward 1Q–2Q Quad Probability Vector
        z_g = 0.0
        g_cnt = 0
        for item in (ind1, ind2, ind4):
            if item.get("z_score") is not None:
                z_g += float(item["z_score"])
                g_cnt += 1
        z_g = z_g / max(1, g_cnt)
        z_i = float(ind3["z_score"]) if ind3.get("z_score") is not None else 0.0

        logits = {
            "Q1": z_g - 0.8 * z_i,
            "Q2": z_g + z_i,
            "Q3": -z_g + z_i,
            "Q4": -z_g - 0.8 * z_i,
        }
        max_l = max(logits.values())
        exps = {k: math.exp(min(4.0, v - max_l)) for k, v in logits.items()}
        exp_sum = sum(exps.values())
        fwd_probs = {k: round(v / exp_sum, 3) for k, v in exps.items()}

        dom_fwd_q = max(fwd_probs.items(), key=lambda kv: kv[1])[0].replace("Q", "QUAD_")
        master_state = _state_from_score(master_score)
        spy_div = bool(ind4.get("spy_divergence_warning"))

        # Tactical (1–6W) vs Structural (2–4Q) Next Regime Labels
        tactical_next_regime = (
            "DEFENSIVE_RISK_OFF"
            if (syn_cassi.get("state") == "SYSTEMIC_CONTAGION" or (syn_dcfi.get("dealer_convexity_fragility") or 0) >= 75.0 or (syn_cvd.get("credit_vol_disloc_z") or 0) >= 1.25)
            else ("TACTICAL_RISK_ON" if (ind4.get("score_0_100") or 50.0) >= 58.0 and not spy_div else "CHOPPY_TRANSITION")
        )
        structural_next_regime = {
            "QUAD_1": "GOLDILOCKS_EXPANSION",
            "QUAD_2": "REFLATION_BOOM",
            "QUAD_3": "STAGFLATION_PRESSURE",
            "QUAD_4": "DISINFLATION_SLOWDOWN",
        }.get(dom_fwd_q, dom_fwd_q)

        verdict = (
            f"Master Leading Composite sits at {master_score}/100 ({master_state}) pointing to structural tilt `{dom_fwd_q}` ({structural_next_regime}) "
            f"and tactical stance `{tactical_next_regime}` "
            f"(Q1 {fwd_probs['Q1']*100:.0f}% / Q2 {fwd_probs['Q2']*100:.0f}% / Q3 {fwd_probs['Q3']*100:.0f}% / Q4 {fwd_probs['Q4']*100:.0f}%)."
            + (" Warning: Narrow SPY breadth diverges negatively against internal Tape Lead." if spy_div else "")
            if master_score is not None
            else "Insufficient persisted DB history to compute Synthetic Leading Composite."
        )

        payload = sanitize_json_floats({
            "status": "ok" if master_score is not None else "DATA_UNAVAILABLE",
            "as_of_utc": datetime.now(timezone.utc).isoformat(),
            "compute_time_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            "master_leading_composite": master_score,
            "master_state": master_state,
            "forward_quad_probabilities": fwd_probs,
            "dominant_forward_quad": dom_fwd_q,
            "tactical_next_regime": tactical_next_regime,
            "structural_next_regime": structural_next_regime,
            "spy_divergence_warning": spy_div,
            "vol_tail_stress_score": ind5.get("score_0_100"),
            "vol_tail_state": ind5.get("state"),
            "indicators": indicators,
            "scorecards": indicators,
            "synthetic_leading_suite": synthetic_suite,
            "actionable_verdict": verdict,
            "next_trade_advisor": [
                "Watch SYNTH_FCI_G (real yields, HY/IG OAS, USD, Net Liq) vs REFLATION_LEAD (CPER/GLD & T5YIFR) to confirm Q2 reflation vs Q4 slowdown.",
                "Monitor CREDIT_VOL_DISLOC (+1.25s = credit warns while VIX sleeps) & DCFI (>=75 = dealer air-pocket risk during buyback blackouts).",
                "Check CASSI (>=70 = systemic contagion: hedge beta; <=35 = idiosyncratic noise: buy dips) and RESERVE_LCLOR runway vs the 9.5% floor.",
            ],
            "_cache_tier": "db_hydrated",
        })

        with _MEM_LOCK:
            _MEM_CACHE["payload"] = payload
            _MEM_CACHE["ts"] = now
        try:
            StockCompressedStore.save_macro_liquidity_payload(_LEADING_CACHE_KEY, payload)
        except Exception as save_err:
            logger.debug(f"[LeadingAlpha] DB cache save notice: {save_err}")

        return payload

    @classmethod
    def get_summary_for_global_state(cls, precomputed: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Compact summary dictionary embedded cleanly inside GlobalMacroStateManager."""
        pl = precomputed or cls.build_leading_payload(force_refresh=False)
        inds = {i["id"]: i for i in (pl.get("indicators") or []) if isinstance(i, dict) and i.get("id")}
        suite = pl.get("synthetic_leading_suite") or {}
        fci = suite.get("synth_fci_g") or {}
        cvd = suite.get("credit_vol_disloc") or {}
        dcfi = suite.get("dealer_convexity_fragility") or {}
        lclor = suite.get("reserve_lclor") or {}
        cassi = suite.get("cassi_stress_sync") or {}
        return {
            "status": pl.get("status", "DATA_UNAVAILABLE"),
            "master_leading_composite": pl.get("master_leading_composite"),
            "master_state": pl.get("master_state"),
            "dominant_forward_quad": pl.get("dominant_forward_quad"),
            "forward_quad_probabilities": pl.get("forward_quad_probabilities"),
            "tactical_next_regime": pl.get("tactical_next_regime"),
            "structural_next_regime": pl.get("structural_next_regime"),
            "spy_divergence_warning": bool(pl.get("spy_divergence_warning")),
            "vol_tail_stress_score": pl.get("vol_tail_stress_score"),
            "vol_tail_state": pl.get("vol_tail_state"),
            # 5 Zero-API Synthetic Leading Risk & Regime Summary Keys
            "synth_fci_g_score": fci.get("score"),
            "synth_fci_g_impulse_bps": fci.get("impulse_bps"),
            "synth_fci_g_state": fci.get("state"),
            "credit_vol_disloc_z": cvd.get("credit_vol_disloc_z"),
            "credit_vol_disloc_state": cvd.get("state"),
            "dealer_convexity_fragility": dcfi.get("dealer_convexity_fragility"),
            "dcfi_state": dcfi.get("state"),
            "reserve_lclor_distance_pp": lclor.get("reserve_lclor_distance_pp"),
            "reserve_runway_weeks": lclor.get("reserve_runway_weeks"),
            "reserve_lclor_state": lclor.get("state"),
            "cassi_stress_sync": cassi.get("cassi_stress_sync"),
            "cassi_state": cassi.get("state"),
            "scores": {k: v.get("score_0_100") for k, v in inds.items()},
            "states": {k: v.get("state") for k, v in inds.items()},
        }
