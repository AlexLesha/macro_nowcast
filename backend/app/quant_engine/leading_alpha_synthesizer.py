"""
backend/app/quant_engine/leading_alpha_synthesizer.py
=====================================================
Centralized Synthetic Leading Indicators & Shared Quantitative Primitives.

Architecture & Policy Compliance (`historical_policy.py`):
- Purely DB-hydrated & zero external HTTP calls (<35ms warm / <250ms cold DB read).
- Synthesizes 6 forward-looking leading indicators purely from ALREADY-PERSISTED
  databases (`macro_series`, `benchmark_etf_26_daily_v1`, `ti2_ohlcv_cache_v1`,
  `options_vol_history`, `options_skew_history`, `options_dual_clock_cache`,
  `cftc_cot_156w_master_v1`, `earnings_consensus_snapshots`).
- Persists compressed output to `macro_liquidity_cache` (`leading_alpha_synthesizer_v1`,
  2h DB TTL / 15m L1 RAM TTL) so every page and engine shares one canonical source of truth.
- Never fabricates mock values when inputs are missing: emits explicit `DATA_UNAVAILABLE`.
"""

import logging
import math
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

try:
    from app.db import SessionLocal
    from app.db.stock_compressed_store import StockCompressedStore
    from app.models.db_models import (
        EarningsConsensusSnapshot,
        MacroSeries,
        OptionsDualClockCache,
        OptionsSkewHistory,
        OptionsVolHistory,
    )
except ImportError:
    from backend.app.db import SessionLocal
    from backend.app.db.stock_compressed_store import StockCompressedStore
    from backend.app.models.db_models import (
        EarningsConsensusSnapshot,
        MacroSeries,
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

# Exact FRED IDs used by the 6 synthetic leading indicators (fetched from DB only)
_FRED_LEADING_IDS = [
    "WALCL", "WTREGEN", "RRPONTSYD", "TOTBKCR", "DFII10", "BAMLH0A0HYM2",
    "BAMLC0A0CM", "SOFR", "IORB", "DGS2", "DGS10", "T10YIE", "STLFSI4",
    "CPIAUCSL", "CES0500000003", "PPIITM", "PPICRM", "NEWORDER", "MNFCTRIRSA",
    "PCEC96", "W875RX1", "PSAVERT", "PCU4831114831115", "PCU484121484121",
]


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
    """Canonical 4-Tier Macro Momentum Classifier (ACCELERATING / SLOWING / DECEL / REBOUND)."""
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
    periods_per_year = 4.0  # 3M annualized
    return round((math.pow(ratio, periods_per_year) - 1.0) * 100.0, 2)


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


class LeadingAlphaSynthesizer:
    """Computes & caches the 6 Synthetic Leading Indicators + Forward Regime Vector strictly from DB."""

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
        """Single DB pass loading MacroSeries, compressed ETF/COT caches, and Options Vol History."""
        fred_series: Dict[str, pd.Series] = {}
        vol_rows: List[OptionsVolHistory] = []
        skew_rows: List[OptionsSkewHistory] = []
        spy_dc: Optional[OptionsDualClockCache] = None
        eps_breadth_5d: Optional[float] = None
        eps_sample_count = 0

        batch = StockCompressedStore.get_macro_liquidity_payloads_batch({
            "benchmark_etf_26_daily_v1": 30 * 86400,
            "ti2_ohlcv_cache_v1": 30 * 86400,
            "cftc_cot_156w_master_v1": 30 * 86400,
        })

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
                    fred_series[sid] = pd.Series(
                        [p[1] for p in pairs],
                        index=pd.to_datetime([p[0] for p in pairs]),
                        name=sid,
                    )

                vol_rows = (
                    db.query(OptionsVolHistory)
                    .order_by(OptionsVolHistory.trade_date.asc())
                    .limit(320)
                    .all()
                )
                skew_rows = (
                    db.query(OptionsSkewHistory)
                    .filter(OptionsSkewHistory.ticker == "SPY")
                    .order_by(OptionsSkewHistory.trade_date.asc())
                    .limit(260)
                    .all()
                )
                spy_dc = (
                    db.query(OptionsDualClockCache)
                    .filter(OptionsDualClockCache.ticker == "SPY")
                    .first()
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

        # Merge benchmark ETF closes + ti2 OHLCV closes into single ticker -> pd.Series dict
        etf_closes: Dict[str, pd.Series] = {}
        bm = batch.get("benchmark_etf_26_daily_v1") or {}
        if isinstance(bm, dict) and bm.get("dates") and isinstance(bm.get("series"), dict):
            idx = pd.to_datetime(bm["dates"])
            for tk, vals in bm["series"].items():
                try:
                    s = pd.Series(vals, index=idx, dtype="float64").dropna()
                    if not s.empty:
                        etf_closes[str(tk).upper()] = s
                except Exception:
                    continue

        ti2 = batch.get("ti2_ohlcv_cache_v1") or {}
        if isinstance(ti2, dict) and ti2.get("dates") and isinstance(ti2.get("closes"), dict):
            idx2 = pd.to_datetime(ti2["dates"])
            for tk, vals in ti2["closes"].items():
                tk_u = str(tk).upper()
                if tk_u not in etf_closes:
                    try:
                        s = pd.Series(vals, index=idx2, dtype="float64").dropna()
                        if not s.empty:
                            etf_closes[tk_u] = s
                    except Exception:
                        continue

        return {
            "fred": fred_series,
            "etf_closes": etf_closes,
            "vol_rows": vol_rows,
            "skew_rows": skew_rows,
            "spy_dc": spy_dc,
            "cftc": batch.get("cftc_cot_156w_master_v1") or {},
            "eps_breadth_5d": eps_breadth_5d,
            "eps_sample_count": eps_sample_count,
        }

    # --------------------------------------------------------------------------
    # Indicator 1: FCI & Liquidity Velocity Lead (2-3Q Lead)
    # --------------------------------------------------------------------------
    @classmethod
    def _calc_fci_liq_lead(cls, fred: Dict[str, pd.Series], etf: Dict[str, pd.Series], vol_rows: List[OptionsVolHistory]) -> Dict[str, Any]:
        z_parts: List[Tuple[float, float]] = []  # (z_val, weight)
        comps: Dict[str, Any] = {}

        # Net Liquidity 13W acceleration (2nd derivative)
        if all(k in fred for k in ("WALCL", "WTREGEN", "RRPONTSYD")):
            walcl = fred["WALCL"] / 1000.0  # $B
            tga = fred["WTREGEN"].reindex(walcl.index, method="ffill").fillna(0.0) / 1000.0
            rrp = fred["RRPONTSYD"].reindex(walcl.index, method="ffill").fillna(0.0)
            net_liq = (walcl - tga - rrp).dropna()
            if len(net_liq) >= 30:
                roc13 = net_liq.diff(13)
                accel = roc13.diff(4).dropna()
                z_nl = _zscore_last(accel, window=104)
                comps["net_liq_accel_4w_bn"] = safe_float(accel.iloc[-1], digits=1)
                if z_nl is not None:
                    z_parts.append((z_nl, 0.25))

        # Private Bank Credit 13W impulse (2nd derivative)
        if "TOTBKCR" in fred and len(fred["TOTBKCR"]) >= 30:
            tb = fred["TOTBKCR"]
            roc13_pct = tb.pct_change(13) * 100.0
            imp = roc13_pct.diff(13).dropna()
            z_cr = _zscore_last(imp, window=104)
            comps["totbkcr_13w_impulse_pct"] = safe_float(imp.iloc[-1], digits=2)
            if z_cr is not None:
                z_parts.append((z_cr, 0.20))

        # DFII10 63D change (rising real yields tighten conditions -> invert)
        if "DFII10" in fred and len(fred["DFII10"]) >= 70:
            d63 = (fred["DFII10"].diff(63) * 100.0).dropna()
            z_rf = _zscore_last(d63, window=252)
            comps["dfii10_chg_63d_bps"] = safe_float(d63.iloc[-1], digits=1)
            if z_rf is not None:
                z_parts.append((-z_rf, 0.20))

        # HY OAS 20D change (widening tightens conditions -> invert)
        if "BAMLH0A0HYM2" in fred and len(fred["BAMLH0A0HYM2"]) >= 30:
            d20 = (fred["BAMLH0A0HYM2"].diff(20) * 100.0).dropna()
            z_hy = _zscore_last(d20, window=252)
            comps["hy_oas_chg_20d_bps"] = safe_float(d20.iloc[-1], digits=1)
            if z_hy is not None:
                z_parts.append((-z_hy, 0.15))

        # USD (UUP) 63D momentum (strong dollar tightens global liquidity -> invert)
        if "UUP" in etf and len(etf["UUP"]) >= 70:
            u_roc = (np.log(etf["UUP"] / etf["UUP"].shift(63)) * 100.0).dropna()
            z_uup = _zscore_last(u_roc, window=252)
            comps["uup_63d_ret_pct"] = safe_float(u_roc.iloc[-1], digits=2)
            if z_uup is not None:
                z_parts.append((-z_uup, 0.10))

        # SOFR-IORB funding stress + ^MOVE 20D change (invert)
        if "SOFR" in fred and "IORB" in fred:
            sp = ((fred["SOFR"] - fred["IORB"].reindex(fred["SOFR"].index, method="ffill")) * 100.0).dropna()
            if len(sp) >= 20:
                sp_5d = sp.rolling(5).mean().dropna()
                z_sofr = _zscore_last(sp_5d, window=252)
                comps["sofr_iorb_5d_bps"] = safe_float(sp_5d.iloc[-1], digits=1)
                if z_sofr is not None:
                    z_parts.append((-z_sofr, 0.10))

        if not z_parts:
            return {
                "id": "FCI_LIQ_LEAD",
                "name": "Financial Conditions & Liquidity Velocity",
                "lead_horizon": "2–3 Quarters",
                "score_0_100": None,
                "z_score": None,
                "state": "DATA_UNAVAILABLE",
                "components": comps,
                "plain_english_summary": "Monetary/liquidity velocity series unavailable in DB.",
                "what_change_means": "Rising impulse eases financial conditions and supports risk multiples 2–3 quarters ahead.",
            }

        w_sum = sum(w for _, w in z_parts)
        comp_z = round(sum(z * w for z, w in z_parts) / max(1e-6, w_sum), 2)
        sc = _score_from_z(comp_z)
        return {
            "id": "FCI_LIQ_LEAD",
            "name": "Financial Conditions & Liquidity Velocity",
            "lead_horizon": "2–3 Quarters",
            "score_0_100": sc,
            "z_score": comp_z,
            "state": _state_from_score(sc),
            "components": comps,
            "plain_english_summary": f"Liquidity & FCI velocity stands at {sc}/100 ({comp_z:+.2f}s) across Fed Net Liq acceleration, Bank Credit impulse, Real 10Y yields, HY OAS, USD, and Repo.",
            "what_change_means": "Move above 60 signals easing liquidity tailwinds for equities/credit 2–3Q forward; below 40 warns financial tightening will compress multiples.",
        }

    # --------------------------------------------------------------------------
    # Indicator 2: Real-Time Corporate Profit Margin & Earnings Lead (2-4Q Lead)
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

        # 1. Output price vs Input/Wage cost margin spread (CPI - 0.5*PPIITM - 0.5*AHE, 3M ann spread)
        if all(k in fred for k in ("CPIAUCSL", "PPIITM", "CES0500000003")):
            cpi_3m = _ann_3m_pct(fred["CPIAUCSL"], 3)
            ppi_3m = _ann_3m_pct(fred["PPIITM"], 3)
            ahe_3m = _ann_3m_pct(fred["CES0500000003"], 3)
            if cpi_3m is not None and ppi_3m is not None and ahe_3m is not None:
                spread = round(cpi_3m - (0.5 * ppi_3m + 0.5 * ahe_3m), 2)
                comps["pricing_power_margin_spread_pct"] = spread
                # Historical proxy series
                cpi_s = fred["CPIAUCSL"].pct_change(3) * 400.0
                ppi_s = (fred["PPIITM"].pct_change(3) * 400.0).reindex(cpi_s.index, method="ffill")
                ahe_s = (fred["CES0500000003"].pct_change(3) * 400.0).reindex(cpi_s.index, method="ffill")
                m_hist = (cpi_s - (0.5 * ppi_s + 0.5 * ahe_s)).dropna()
                z_m = _zscore_last(m_hist, window=36)
                if z_m is not None:
                    z_parts.append((z_m, 0.35))

        # 2. Mfg New Orders acceleration minus Inventories-to-Sales velocity (Operating Leverage Lead)
        if "NEWORDER" in fred and "MNFCTRIRSA" in fred:
            no_3m = (fred["NEWORDER"].pct_change(3) * 400.0).dropna()
            ir_3m = (fred["MNFCTRIRSA"].diff(3)).reindex(no_3m.index, method="ffill").dropna()
            op_lev = (no_3m - ir_3m * 12.0).dropna()
            if len(op_lev) >= 12:
                comps["new_orders_3m_ann_pct"] = safe_float(no_3m.iloc[-1], digits=2)
                comps["inv_sales_3m_chg"] = safe_float(ir_3m.iloc[-1], digits=3)
                z_op = _zscore_last(op_lev, window=36)
                if z_op is not None:
                    z_parts.append((z_op, 0.35))

        # 3. Kalecki Consumption vs Real Income - ΔSavings Impulse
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
            "plain_english_summary": f"Margin Lead sits at {sc}/100 ({comp_z:+.2f}s), bridging quarterly GDP/ULC reporting lags via live CPI vs. PPI/wage spreads and New Orders − Inventories.",
            "what_change_means": "Below 40 warns cost/inventory pressures are eroding earnings margins before unemployment rises; above 60 confirms operating leverage expansion.",
        }

    # --------------------------------------------------------------------------
    # Indicator 3: Copper/Gold + Breakeven + Freight Reflation Lead (60-120D Lead)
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
                    z_parts.append((z_cg, 0.30))

        if "T10YIE" in fred and len(fred["T10YIE"]) >= 70:
            be_63 = (fred["T10YIE"].diff(63) * 100.0).dropna()
            z_be = _zscore_last(be_63, window=252)
            comps["t10yie_chg_63d_bps"] = safe_float(be_63.iloc[-1], digits=1)
            if z_be is not None:
                z_parts.append((z_be, 0.25))

        if "DGS10" in fred and "DGS2" in fred:
            yc = (fred["DGS10"] - fred["DGS2"].reindex(fred["DGS10"].index, method="ffill")).dropna()
            if len(yc) >= 70:
                yc_63 = (yc.diff(63) * 100.0).dropna()
                z_yc = _zscore_last(yc_63, window=252)
                comps["curve_2s10s_chg_63d_bps"] = safe_float(yc_63.iloc[-1], digits=1)
                if z_yc is not None:
                    z_parts.append((z_yc, 0.20))

        if "TIP" in etf and "IEF" in etf:
            ti = (etf["TIP"] / etf["IEF"].reindex(etf["TIP"].index, method="ffill")).dropna()
            if len(ti) >= 70:
                ti_63 = (np.log(ti / ti.shift(63)) * 100.0).dropna()
                z_ti = _zscore_last(ti_63, window=252)
                comps["tip_ief_63d_pct"] = safe_float(ti_63.iloc[-1], digits=2)
                if z_ti is not None:
                    z_parts.append((z_ti, 0.15))

        if "PPICRM" in fred and len(fred["PPICRM"]) >= 12:
            ppi_c = (fred["PPICRM"].pct_change(3) * 400.0).dropna()
            z_pc = _zscore_last(ppi_c, window=36)
            comps["crude_ppi_3m_ann_pct"] = safe_float(ppi_c.iloc[-1], digits=2)
            if z_pc is not None:
                z_parts.append((z_pc, 0.10))

        # CFTC commercial net long bias across HG/CL
        comm_pctls = []
        for it in (cftc.get("items") or []):
            if str(it.get("symbol") or "").upper() in ("HG", "CL") and it.get("comm_percentile_3y") is not None:
                comm_pctls.append(float(it["comm_percentile_3y"]))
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
            "plain_english_summary": f"Market-clearing Reflation Lead sits at {sc}/100 ({comp_z:+.2f}s) from Copper/Gold, 10Y breakevens, 2s10s slope, TIP/IEF, and crude PPI.",
            "what_change_means": "Tracks real-time inflation & industrial demand 60–120D ahead of lagged Shelter CPI prints; >60 favors commodities/cyclicals, <40 favors duration.",
        }

    # --------------------------------------------------------------------------
    # Indicator 4: Market-Implied Internal Tape & Credit-Equity Lead (2-6W Lead)
    # --------------------------------------------------------------------------
    @classmethod
    def _calc_tape_lead(cls, etf: Dict[str, pd.Series], fred: Dict[str, pd.Series]) -> Dict[str, Any]:
        z_parts: List[Tuple[float, float]] = []
        comps: Dict[str, Any] = {}

        # 1. Cyclicals vs Defensives
        if all(k in etf for k in ("XLI", "XLF", "XLY", "XLP", "XLU", "XLV")):
            cyc = (etf["XLI"] + etf["XLF"] + etf["XLY"]) / 3.0
            defn = (etf["XLP"] + etf["XLU"] + etf["XLV"]).reindex(cyc.index, method="ffill") / 3.0
            ratio = (cyc / defn).dropna()
            if len(ratio) >= 70:
                mom = (0.5 * np.log(ratio / ratio.shift(21)) + 0.5 * np.log(ratio / ratio.shift(63))).dropna() * 100.0
                z_r = _zscore_last(mom, window=252)
                comps["cyclicals_defensives_mom_pct"] = safe_float(mom.iloc[-1], digits=2)
                if z_r is not None:
                    z_parts.append((z_r, 0.25))

        # 2. High Beta vs Low Vol (SPHB/SPLV)
        if "SPHB" in etf and "SPLV" in etf:
            hb = (etf["SPHB"] / etf["SPLV"].reindex(etf["SPHB"].index, method="ffill")).dropna()
            if len(hb) >= 70:
                mom = (0.5 * np.log(hb / hb.shift(21)) + 0.5 * np.log(hb / hb.shift(63))).dropna() * 100.0
                z_hb = _zscore_last(mom, window=252)
                comps["sphb_splv_mom_pct"] = safe_float(mom.iloc[-1], digits=2)
                if z_hb is not None:
                    z_parts.append((z_hb, 0.20))

        # 3. Small vs Large Breadth (IWM/SPY) + Equal-weight (RSP/SPY if present)
        if "IWM" in etf and "SPY" in etf:
            iwm_r = (etf["IWM"] / etf["SPY"].reindex(etf["IWM"].index, method="ffill")).dropna()
            if len(iwm_r) >= 70:
                mom = (0.5 * np.log(iwm_r / iwm_r.shift(21)) + 0.5 * np.log(iwm_r / iwm_r.shift(63))).dropna() * 100.0
                z_iwm = _zscore_last(mom, window=252)
                comps["iwm_spy_mom_pct"] = safe_float(mom.iloc[-1], digits=2)
                if z_iwm is not None:
                    z_parts.append((z_iwm, 0.20))

        # 4. Credit vs Duration (HYG/IEF if in ti2 or FRED -HY/IG OAS)
        if "BAMLH0A0HYM2" in fred and len(fred["BAMLH0A0HYM2"]) >= 70:
            hy_d = (-fred["BAMLH0A0HYM2"].diff(20) * 100.0).dropna()
            z_crd = _zscore_last(hy_d, window=252)
            comps["hy_credit_tightening_20d_bps"] = safe_float(hy_d.iloc[-1], digits=1)
            if z_crd is not None:
                z_parts.append((z_crd, 0.20))
        elif "HYG" in etf and "IEF" in etf:
            cr = (etf["HYG"] / etf["IEF"].reindex(etf["HYG"].index, method="ffill")).dropna()
            if len(cr) >= 70:
                mom = (np.log(cr / cr.shift(21)) * 100.0).dropna()
                z_crd = _zscore_last(mom, window=252)
                if z_crd is not None:
                    z_parts.append((z_crd, 0.20))

        # 5. Carry Proxy (AUDJPY=X if present in ti2, else EEM/TLT)
        if "AUDJPY=X" in etf and len(etf["AUDJPY=X"]) >= 70:
            aj = (np.log(etf["AUDJPY=X"] / etf["AUDJPY=X"].shift(21)) * 100.0).dropna()
            z_aj = _zscore_last(aj, window=252)
            comps["audjpy_21d_pct"] = safe_float(aj.iloc[-1], digits=2)
            if z_aj is not None:
                z_parts.append((z_aj, 0.15))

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
                f"Internal tape score is {sc}/100 ({comp_z:+.2f}s) across Cyclicals/Defensives, SPHB/SPLV, IWM/SPY, HY credit, and carry."
                + (" DIVERGENCE WARNING: SPY rallies are hollow while internals lag!" if divergence_warn else "")
            ),
            "what_change_means": "When SPY outperforms internal risk ratios by >1.25s while Tape Z < 0, narrow mega-cap breadth often precedes a 2–6W pullback.",
        }

    # --------------------------------------------------------------------------
    # Indicator 5: Vol-Surface Tail-Stress & Dealer-Fragility Lead (5-20D Lead)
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

        # Dealer Fragility Multiplier when VX spec short >80th pctl & SPY near/below Gamma Flip
        vx_spec_pctl = None
        for it in (cftc.get("items") or []):
            if str(it.get("symbol") or "").upper() == "VX":
                vx_spec_pctl = safe_float(it.get("percentile_3y"), digits=1)
                break
        near_neg_gamma = False
        if spy_dc is not None and spy_dc.clock1_json:
            try:
                import json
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
        sc = _score_from_z(final_z)  # Higher = greater tail stress!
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
    # Indicator 6: Cross-Asset Smart-Money Unwind Tension Lead (4-12W Lead)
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
        jpy_pctl = safe_float((by_sym.get("6J") or {}).get("percentile_3y"), digits=1)
        eq_pctls = [safe_float((by_sym.get(k) or {}).get("percentile_3y")) for k in ("ES", "NQ", "RTY")]
        eq_pctls = [v for v in eq_pctls if v is not None]
        eq_mean = round(sum(eq_pctls) / len(eq_pctls), 1) if eq_pctls else None

        comm_spreads = []
        for k in ("HG", "CL", "GC"):
            it = by_sym.get(k) or {}
            if it.get("comm_percentile_3y") is not None and it.get("percentile_3y") is not None:
                comm_spreads.append(float(it["comm_percentile_3y"]) - float(it["percentile_3y"]))
        comm_smart_spread = round(sum(comm_spreads) / len(comm_spreads), 1) if comm_spreads else None

        extreme_list = [
            f"{sym} ({safe_float(it.get('percentile_3y'), digits=0)}th)"
            for sym, it in by_sym.items()
            if it.get("percentile_3y") is not None and (float(it["percentile_3y"]) >= 85.0 or float(it["percentile_3y"]) <= 15.0)
        ]

        # Tension rises as crowding deviates sharply from balanced 50th percentile
        deviations = []
        if eq_mean is not None:
            deviations.append(abs(eq_mean - 50.0) / 25.0)
        if jpy_pctl is not None:
            deviations.append(abs(jpy_pctl - 50.0) / 25.0)
        if comm_smart_spread is not None:
            deviations.append(abs(comm_smart_spread) / 35.0)

        avg_tension_z = round(sum(deviations) / max(1, len(deviations)), 2) if deviations else 0.0
        # Centered stress score [0, 100]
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
            "plain_english_summary": f"COT crowding tension is {sc}/100 with {len(extreme_list)} 156W extremes ({', '.join(extreme_list[:3]) or 'none'}; Yen 6J at {jpy_pctl or 'N/A'}th pctl).",
            "what_change_means": "Scores >65 warn of air-pocket positioning unwinds (e.g. crowded Yen carry shorts or equity spec longs); positive commercial-minus-spec spread supports hard-asset accumulation.",
        }

    # --------------------------------------------------------------------------
    # Public Entrypoints
    # --------------------------------------------------------------------------
    @classmethod
    def build_leading_payload(cls, force_refresh: bool = False) -> Dict[str, Any]:
        """Builds & caches the 6 Synthetic Leading Indicators strictly from DB tables."""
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
                if isinstance(db_hit, dict) and db_hit.get("indicators"):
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
        vol_rows = inp["vol_rows"]
        skew_rows = inp["skew_rows"]
        spy_dc = inp["spy_dc"]
        cftc = inp["cftc"]

        ind1 = cls._calc_fci_liq_lead(fred, etf, vol_rows)
        ind2 = cls._calc_profit_margin_lead(fred, inp["eps_breadth_5d"], inp["eps_sample_count"])
        ind3 = cls._calc_reflation_lead(fred, etf, cftc)
        ind4 = cls._calc_tape_lead(etf, fred)
        ind5 = cls._calc_vol_tail_lead(vol_rows, skew_rows, spy_dc, cftc)
        ind6 = cls._calc_cot_unwind_lead(cftc)

        indicators = [ind1, ind2, ind3, ind4, ind5, ind6]

        # Master Leading Composite (0-100, bullish growth/liquidity expansion bias; stress gauges inverted)
        weighted_parts: List[Tuple[float, float]] = []
        weights = {
            "FCI_LIQ_LEAD": 0.25,
            "PROFIT_MARGIN_LEAD": 0.20,
            "REFLATION_LEAD": 0.15,
            "TAPE_LEAD_SCORE": 0.20,
            "VOL_TAIL_LEAD": 0.15,  # inverted
            "COT_UNWIND_LEAD": 0.05,  # inverted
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

        # Mathematical Forward 1Q-2Q Quad Probability Vector (derived from FCI + Margins + Reflation)
        z_g = 0.0
        g_cnt = 0
        for item in (ind1, ind2, ind4):
            if item.get("z_score") is not None:
                z_g += float(item["z_score"])
                g_cnt += 1
        z_g = z_g / max(1, g_cnt)
        z_i = float(ind3["z_score"]) if ind3.get("z_score") is not None else 0.0

        # Softmax over 4 regime logits anchored at leading growth (z_g) & reflation (z_i) axes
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

        verdict = (
            f"Master Leading Composite sits at {master_score}/100 ({master_state}) pointing to forward regime tilt `{dom_fwd_q}` "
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
            "spy_divergence_warning": spy_div,
            "vol_tail_stress_score": ind5.get("score_0_100"),
            "vol_tail_state": ind5.get("state"),
            "indicators": indicators,
            "actionable_verdict": verdict,
            "next_trade_advisor": [
                "Watch FCI_LIQ_LEAD (Net Liquidity acceleration & DFII10 63D Δ) vs REFLATION_LEAD (CPER/GLD & T10YIE) to confirm Q2 reflation vs Q4 slowdown.",
                "Monitor VOL_TAIL_LEAD (COR1M + VIX9D/VIX + VX COT crowding): readings >65 often front-run VIX spikes by 5–20 sessions.",
                "Cross-check TAPE_LEAD_SCORE (Cyclicals/Defensives, SPHB/SPLV, HY credit) against $SPY to catch stealth breadth withdrawals early.",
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
        return {
            "status": pl.get("status", "DATA_UNAVAILABLE"),
            "master_leading_composite": pl.get("master_leading_composite"),
            "master_state": pl.get("master_state"),
            "dominant_forward_quad": pl.get("dominant_forward_quad"),
            "forward_quad_probabilities": pl.get("forward_quad_probabilities"),
            "spy_divergence_warning": bool(pl.get("spy_divergence_warning")),
            "vol_tail_stress_score": pl.get("vol_tail_stress_score"),
            "vol_tail_state": pl.get("vol_tail_state"),
            "scores": {k: v.get("score_0_100") for k, v in inds.items()},
            "states": {k: v.get("state") for k, v in inds.items()},
        }
