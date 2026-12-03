"""
backend/app/quant_engine/labor_pmi_engine.py
============================================
Granular Labor Cycle Waterfall & Service-Weighted PMI / Forward Subcomponents Engine.

Macro-Economist Design Principles:
1. Services Dominance (~86% of US nonfarm payrolls / ~78% of GDP):
   - Composite PMI-Equivalent weights Services Surveys + Hard Real Services PCE at 75%
     and Manufacturing Surveys + Hard Cycle Anchors at 25%.
   - Keeps Manufacturing (New Orders - Inventories) explicitly surfaced as the high-beta
     cyclical earnings/restocking canary and NY Fed Services Prices Paid as a 3-6M
     supercore inflation pipeline lead.
   - Avoids broken/stale DBnomics ISM endpoints by synthesizing 100% live Federal Reserve
     Regional Services & Manufacturing Diffusion Surveys + BEA/Census/BLS FRED series.
2. Headline Unemployment (UNRATE) Is a Lagging Indicator:
   - Stratifies 21+ labor series into a 3-Stage Labor Cycle Waterfall:
       * Stage 1 — Earliest Leading (6-9M Lead, 50% wt): Quits Rate, Beveridge V/U,
         Hires/Layoffs, Temp Help Services, Avg Weekly Hours, Residential Construction Payrolls.
       * Stage 2 — High-Frequency Turning Point (2-4M Lead, 35% wt): Weekly Initial &
         Continued Claims (4W MA), CCSA/ICSA Hiring-Freeze Ratio, Part-Time Economic Reasons.
       * Stage 3 — Coincident / Lagging Confirmation (15% wt, explicitly badged LAGGING):
         Sahm Rule, Headline UNRATE, U6-U3 Spread, Prime-Age 25-54 EPOP, Permanent Job Losers,
         Services vs Goods Payroll Share, Avg Hourly Earnings.
3. Smart Multi-Tier DB Persistence (Zero In-Memory Bloat):
   - labor_monthly_fred_v1  (7-day DB TTL)  : 19 monthly JOLTS/BLS payroll & wage series
   - pmi_surveys_monthly_v1 (7-day DB TTL)  : 24 monthly Fed regional surveys & Census/BEA
   - labor_weekly_claims_v1 (24-hour DB TTL): ICSA & CCSA weekly claims
   - labor_pmi_master_v1    (6-hour DB TTL) : Full synthesized payload (<50ms API reads)
"""

import asyncio
import json
import logging
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

try:
    from app.config import fetch_fred_series_live
    from app.db.historical_policy import get_revisable_cutoff_date
    from app.db.stock_compressed_store import StockCompressedStore
except ImportError:
    from backend.app.config import fetch_fred_series_live
    from backend.app.db.historical_policy import get_revisable_cutoff_date
    from backend.app.db.stock_compressed_store import StockCompressedStore

logger = logging.getLogger("macropulse.labor_pmi_engine")

_LABOR_PMI_ASYNC_LOCK: Optional[asyncio.Lock] = None
_LABOR_PMI_THREAD_LOCK = threading.Lock()
_LABOR_PMI_MEM_CACHE: Dict[str, Any] = {"payload": None, "ts": 0.0}

# Multi-Tier DB Cache Keys & Cadences
_KEY_LABOR_MONTHLY = "labor_monthly_fred_v1"    # 7 days
_KEY_PMI_MONTHLY = "pmi_surveys_monthly_v1"     # 7 days
_KEY_LABOR_WEEKLY = "labor_weekly_claims_v1"    # 24 hours
_KEY_MASTER = "labor_pmi_master_v1"             # 6 hours

_TTL_MONTHLY = 7 * 86400
_TTL_WEEKLY = 24 * 3600
_TTL_MASTER = 6 * 3600
_MEM_TTL = 600.0  # 10 min warm in-process read

LABOR_MONTHLY_SERIES: List[str] = [
    "JTSQUR",         # JOLTS Quits Rate (%)
    "JTSJOL",         # JOLTS Job Openings (k)
    "UNEMPLOY",       # Unemployed Level (k) for Beveridge V/U
    "JTSHIR",         # JOLTS Hires Rate (%)
    "JTSLDR",         # JOLTS Layoffs & Discharges Rate (%)
    "TEMPHELPS",      # Temporary Help Services Payrolls (k)
    "AWHAETP",        # Avg Weekly Hours All Private
    "AWHMAN",         # Avg Weekly Hours Manufacturing
    "CES2023610001",  # Residential Building Construction Payrolls (k)
    "LNS12032194",    # Part-Time for Economic Reasons (k)
    "SAHMREALTIME",   # Sahm Rule Real-Time Indicator (pp)
    "UNRATE",         # Headline Unemployment Rate (%) [LAGGING]
    "U6RATE",         # Broad U-6 Unemployment Rate (%)
    "LNS12300060",    # Prime-Age (25-54) Employment-Population Ratio (%)
    "LNS13026638",    # Permanent Job Losers (k)
    "PAYEMS",         # Total Nonfarm Payrolls (k)
    "SRVPRD",         # Service-Providing Payrolls (k)
    "USGOOD",         # Goods-Producing Payrolls (k)
    "CES0500000003",  # Avg Hourly Earnings Total Private ($)
]

PMI_MONTHLY_SERIES: List[str] = [
    # Services Surveys (Philly, NY Fed, Dallas Fed)
    "GABNDIF066MSFRBPHI",    # Philly Nonmfg Current Firm Activity
    "GARFBNDIF066MSFRBPHI",  # Philly Nonmfg Future 6M Activity
    "BACDINA066MNFRBNY",     # NY Fed Business Leaders Current Activity
    "BAFDINA066MNFRBNY",     # NY Fed Business Leaders Future 6M Activity
    "PPCDINA066MNFRBNY",     # NY Fed Services Prices Paid (3-6M Supercore lead)
    "EMCDINA066MNFRBNY",     # NY Fed Services Employment
    "TSSOSFBACTSAMFRBDAL",   # Dallas Fed Services Future 6M Activity
    "TSSOSEMPSAMFRBDAL",     # Dallas Fed Services Employment
    # Hard Services Anchors (BEA & BLS)
    "PCESC96",               # Real PCE Services (Chained 2017$)
    "CUSR0000SASLE",         # Core Services ex-Energy CPI
    # Manufacturing Surveys (Philly & NY Empire)
    "GACDFSA066MSFRBPHI",    # Philly Mfg Current General Activity
    "NOCDFSA066MSFRBPHI",    # Philly Mfg New Orders
    "IVCDFSA066MSFRBPHI",    # Philly Mfg Inventories
    "PPCDFSA066MSFRBPHI",    # Philly Mfg Prices Paid
    "GAFDFSA066MSFRBPHI",    # Philly Mfg Future 6M General Activity
    "GACDISA066MSFRBNY",     # NY Empire Mfg Current General Business
    "NOCDISA066MSFRBNY",     # NY Empire Mfg New Orders
    "IVCDISA066MSFRBNY",     # NY Empire Mfg Inventories
    "PPCDISA066MSFRBNY",     # NY Empire Mfg Prices Paid
    "GAFDISA066MSFRBNY",     # NY Empire Mfg Future 6M
    # Hard Mfg / Cycle Anchors (Census & Chicago Fed)
    "NEWORDER",              # Core Capex Orders: Nondefense ex-Aircraft ($M)
    "ISRATIO",               # Total Business Inventories-to-Sales Ratio
    "MNFCTRIRSA",            # Manufacturing Inventories-to-Sales Ratio
    "CFNAI",                 # Chicago Fed National Activity Index
]

LABOR_WEEKLY_SERIES: List[str] = [
    "ICSA",  # Initial Jobless Claims (Weekly)
    "CCSA",  # Continued Jobless Claims (Weekly)
]


def _get_async_lock() -> asyncio.Lock:
    global _LABOR_PMI_ASYNC_LOCK
    if _LABOR_PMI_ASYNC_LOCK is None:
        _LABOR_PMI_ASYNC_LOCK = asyncio.Lock()
    return _LABOR_PMI_ASYNC_LOCK


def is_labor_pmi_refresh_running() -> bool:
    return bool(_LABOR_PMI_ASYNC_LOCK is not None and _LABOR_PMI_ASYNC_LOCK.locked())


def _sanitize_floats(obj: Any) -> Any:
    """Recursively converts NaN/Inf floats to None for strict JSON safety."""
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            return None
        return obj
    if isinstance(obj, (np.floating,)):
        v = float(obj)
        if math.isnan(v) or math.isinf(v):
            return None
        return v
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, dict):
        return {k: _sanitize_floats(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_floats(v) for v in obj]
    return obj


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def _linear_score(val: float, low_ref: float, high_ref: float, invert: bool = False) -> float:
    """Maps val linearly onto [0, 100]; invert=True gives 100 when val <= low_ref."""
    if abs(high_ref - low_ref) < 1e-9:
        return 50.0
    frac = (val - low_ref) / (high_ref - low_ref)
    if invert:
        frac = 1.0 - frac
    return round(_clamp(frac * 100.0, 0.0, 100.0), 1)


def _diff_to_pmi(diff_val: float, slope: float = 0.35) -> float:
    """Calibrates Regional Fed zero-centered diffusion index onto 50.0=Neutral PMI scale."""
    return round(_clamp(50.0 + slope * diff_val, 25.0, 75.0), 1)


def _series_from_bundle(bundle: Dict[str, Any], sid: str) -> pd.Series:
    raw = bundle.get(sid)
    if not raw or not raw.get("dates") or not raw.get("values"):
        return pd.Series(dtype=float)
    try:
        idx = pd.to_datetime(raw["dates"])
        s = pd.Series(raw["values"], index=idx, dtype=float).dropna()
        s = s[~s.index.duplicated(keep="last")].sort_index()
        return s
    except Exception:
        return pd.Series(dtype=float)


def _latest_and_delta(s: pd.Series, lag: int = 3, default: float = 0.0) -> Tuple[float, float, Optional[str]]:
    if s.empty:
        return default, 0.0, None
    v = float(s.iloc[-1])
    d_str = s.index[-1].strftime("%Y-%m-%d")
    if len(s) > lag:
        delta = v - float(s.iloc[-(lag + 1)])
    elif len(s) >= 2:
        delta = v - float(s.iloc[0])
    else:
        delta = 0.0
    return v, delta, d_str


def _yoy_pct(s: pd.Series, periods_per_year: int = 12, default: float = 0.0) -> float:
    if len(s) <= periods_per_year:
        return default
    curr = float(s.iloc[-1])
    prev = float(s.iloc[-(periods_per_year + 1)])
    if abs(prev) < 1e-9:
        return default
    return ((curr / prev) - 1.0) * 100.0


def _ann_3m_pct(s: pd.Series, default: float = 0.0) -> float:
    if len(s) <= 3:
        return default
    curr = float(s.iloc[-1])
    prev = float(s.iloc[-4])
    if prev <= 0 or curr <= 0:
        return default
    return (((curr / prev) ** 4.0) - 1.0) * 100.0


def _avg_nonempty(vals: List[Optional[float]], default: float = 0.0) -> float:
    clean = [v for v in vals if v is not None and not math.isnan(v) and not math.isinf(v)]
    if not clean:
        return default
    return sum(clean) / len(clean)


class LaborAndPMIEngine:
    """Institutional 3-Stage Labor Waterfall + 75/25 Service-Weighted PMI Engine."""

    @staticmethod
    def _fetch_fred_bundle(
        series_ids: List[str],
        limit: int,
        force_network: bool = False,
    ) -> Dict[str, Any]:
        bundle: Dict[str, Any] = {}

        def _fetch_one(sid: str) -> Tuple[str, Optional[Dict[str, Any]]]:
            try:
                s = fetch_fred_series_live(sid, limit=limit, force_network=force_network)
                if s is not None and not s.empty:
                    s_clean = s.dropna()
                    if not s_clean.empty:
                        return sid, {
                            "dates": [dt.strftime("%Y-%m-%d") for dt in s_clean.index],
                            "values": [round(float(v), 4) for v in s_clean.values],
                        }
            except Exception as e:
                logger.debug(f"[LaborPMIEngine] FRED fetch notice for {sid}: {e}")
            return sid, None

        with ThreadPoolExecutor(max_workers=6) as pool:
            for sid, item in pool.map(_fetch_one, series_ids):
                if item:
                    bundle[sid] = item
        return bundle

    @staticmethod
    def _merge_series_within_revision_window(
        existing_bundle: Dict[str, Any],
        recent_bundle: Dict[str, Any],
        cutoff_str: str,
    ) -> Dict[str, Any]:
        """Preserves observations older than 90 days immutably while merging recent revisions & new dates."""
        merged: Dict[str, Any] = {}
        all_sids = set(existing_bundle.keys()) | set(recent_bundle.keys())
        for sid in all_sids:
            old_rec = existing_bundle.get(sid) or {}
            new_rec = recent_bundle.get(sid) or {}
            by_date: Dict[str, float] = {}
            for d_str, v in zip(old_rec.get("dates") or [], old_rec.get("values") or []):
                by_date[str(d_str)] = v
            for d_str, v in zip(new_rec.get("dates") or [], new_rec.get("values") or []):
                ds = str(d_str)
                # Only overwrite existing dates inside the 90-day revision window; always insert new dates
                if ds not in by_date or ds >= cutoff_str:
                    by_date[ds] = v
            if by_date:
                sorted_dates = sorted(by_date.keys())
                merged[sid] = {
                    "dates": sorted_dates,
                    "values": [by_date[d] for d in sorted_dates],
                }
        return merged

    @classmethod
    def _load_tiered_fred_data(
        cls,
        force_refresh: bool = False,
        force_network: Optional[bool] = None,
    ) -> Tuple[Dict[str, pd.Series], Dict[str, str]]:
        tiers: Dict[str, str] = {}
        prefetched: Dict[str, Any] = {}
        stale_bundles: Dict[str, Any] = {}

        if not force_refresh:
            try:
                prefetched = StockCompressedStore.get_macro_liquidity_payloads_batch({
                    _KEY_LABOR_MONTHLY: _TTL_MONTHLY,
                    _KEY_PMI_MONTHLY: _TTL_MONTHLY,
                    _KEY_LABOR_WEEKLY: _TTL_WEEKLY,
                })
            except Exception as e:
                logger.debug(f"[LaborPMIEngine] Batch DB read notice: {e}")

            missing_keys = [
                k for k in (_KEY_LABOR_MONTHLY, _KEY_PMI_MONTHLY, _KEY_LABOR_WEEKLY)
                if k not in prefetched
            ]
            if missing_keys:
                try:
                    stale_bundles = StockCompressedStore.get_macro_liquidity_payloads_batch(
                        {k: 365 * 86400 for k in missing_keys}
                    )
                except Exception:
                    stale_bundles = {}

        net_flag = force_refresh if force_network is None else bool(force_network)
        cutoff_str = get_revisable_cutoff_date().isoformat()

        def _resolve_tier(
            cache_key: str,
            series_list: List[str],
            full_limit: int,
            inc_limit: int,
            min_valid: int,
            ttl_label: str,
        ) -> Dict[str, Any]:
            cached = prefetched.get(cache_key)
            if isinstance(cached, dict) and cached.get("series") and len(cached["series"]) >= min_valid:
                tiers[cache_key] = f"db_hit ({ttl_label})"
                return cached["series"]

            prior = stale_bundles.get(cache_key) if not force_refresh else None
            prior_series = prior.get("series") if isinstance(prior, dict) else None
            has_prior = isinstance(prior_series, dict) and len(prior_series) >= min_valid
            fetch_limit = inc_limit if has_prior else full_limit

            fetched = cls._fetch_fred_bundle(series_list, limit=fetch_limit, force_network=net_flag)
            if has_prior and fetched:
                resolved = cls._merge_series_within_revision_window(prior_series, fetched, cutoff_str)
            elif fetched:
                resolved = fetched
            elif has_prior:
                resolved = prior_series
            else:
                tiers[cache_key] = "partial_empty"
                return {}

            tiers[cache_key] = f"{'full_resync' if force_refresh else ('incremental_90d' if has_prior else 'live_refreshed')} ({ttl_label})"
            try:
                StockCompressedStore.save_macro_liquidity_payload(
                    cache_key,
                    {
                        "updated_utc": datetime.now(timezone.utc).isoformat(),
                        "ttl_label": ttl_label,
                        "series_count": len(resolved),
                        "series": resolved,
                    },
                )
            except Exception as e:
                logger.warning(f"[LaborPMIEngine] DB save error for {cache_key}: {e}")
            return resolved

        with ThreadPoolExecutor(max_workers=3) as pool:
            f_lab_m = pool.submit(_resolve_tier, _KEY_LABOR_MONTHLY, LABOR_MONTHLY_SERIES, 60, 8, 12, "7d DB TTL")
            f_pmi_m = pool.submit(_resolve_tier, _KEY_PMI_MONTHLY, PMI_MONTHLY_SERIES, 60, 8, 14, "7d DB TTL")
            f_lab_w = pool.submit(_resolve_tier, _KEY_LABOR_WEEKLY, LABOR_WEEKLY_SERIES, 160, 18, 2, "24h DB TTL")

            lab_m_raw = f_lab_m.result()
            pmi_m_raw = f_pmi_m.result()
            lab_w_raw = f_lab_w.result()

        merged: Dict[str, pd.Series] = {}
        for sid in LABOR_MONTHLY_SERIES:
            merged[sid] = _series_from_bundle(lab_m_raw, sid)
        for sid in PMI_MONTHLY_SERIES:
            merged[sid] = _series_from_bundle(pmi_m_raw, sid)
        for sid in LABOR_WEEKLY_SERIES:
            merged[sid] = _series_from_bundle(lab_w_raw, sid)
        return merged, tiers

    # ==========================================================================
    # LABOR CYCLE WATERFALL (LEADING -> TURNING POINT -> LAGGING)
    # ==========================================================================
    @staticmethod
    def _compute_labor_waterfall(series: Dict[str, pd.Series]) -> Dict[str, Any]:
        # Stage 1: Leading (6-9M Lead)
        quits, quits_d3, dt_quits = _latest_and_delta(series["JTSQUR"], lag=3, default=2.1)
        jolts_open, _, _ = _latest_and_delta(series["JTSJOL"], lag=3, default=7500.0)
        unemp_lvl, _, _ = _latest_and_delta(series["UNEMPLOY"], lag=3, default=7000.0)
        vu_ratio = round(jolts_open / max(unemp_lvl, 1.0), 2)
        vu_s = (series["JTSJOL"] / series["UNEMPLOY"].replace(0, np.nan)).dropna()
        _, vu_d3, _ = _latest_and_delta(vu_s, lag=3, default=0.0)

        hires_r, _, _ = _latest_and_delta(series["JTSHIR"], lag=3, default=3.4)
        layoffs_r, _, _ = _latest_and_delta(series["JTSLDR"], lag=3, default=1.0)
        hires_layoffs = round(hires_r / max(layoffs_r, 0.1), 2)
        hl_s = (series["JTSHIR"] / series["JTSLDR"].replace(0, np.nan)).dropna()
        _, hl_d3, _ = _latest_and_delta(hl_s, lag=3, default=0.0)

        temp_help, _, _ = _latest_and_delta(series["TEMPHELPS"], lag=3, default=2525.0)
        temp_yoy = round(_yoy_pct(series["TEMPHELPS"], 12, 0.0), 2)
        temp_3m_ann = round(_ann_3m_pct(series["TEMPHELPS"], 0.0), 2)

        awh_priv, awh_priv_d3, _ = _latest_and_delta(series["AWHAETP"], lag=3, default=34.3)
        awh_mfg, awh_mfg_d3, _ = _latest_and_delta(series["AWHMAN"], lag=3, default=41.0)

        res_const, _, _ = _latest_and_delta(series["CES2023610001"], lag=3, default=945.0)
        res_const_yoy = round(_yoy_pct(series["CES2023610001"], 12, 0.0), 2)
        res_tail = series["CES2023610001"].tail(36)
        res_dd_pct = round(((res_const / float(res_tail.max())) - 1.0) * 100.0, 2) if not res_tail.empty and float(res_tail.max()) > 0 else 0.0

        s1_scores = [
            _linear_score(quits, 1.5, 2.7),
            _linear_score(vu_ratio, 0.65, 1.50),
            _linear_score(hires_layoffs, 2.2, 4.2),
            _linear_score(temp_yoy, -8.0, 4.0),
            _linear_score(awh_priv, 33.9, 34.7),
            _linear_score(res_const_yoy, -5.0, 4.0),
        ]
        stage1_score = round(sum(s1_scores) / len(s1_scores), 1)

        # Stage 2: High-Frequency Turning Point (2-4M Lead)
        icsa_s = series["ICSA"]
        ccsa_s = series["CCSA"]
        icsa_latest, _, dt_icsa = _latest_and_delta(icsa_s, lag=4, default=215000.0)
        # Convert raw units if stored in persons vs thousands (FRED ICSA/CCSA are persons, e.g., 189000 -> 189k)
        icsa_k = round(icsa_latest / 1000.0, 1) if icsa_latest > 5000 else round(icsa_latest, 1)
        icsa_4w_s = icsa_s.rolling(4).mean().dropna()
        icsa_4w, icsa_4w_d13, _ = _latest_and_delta(icsa_4w_s, lag=13, default=215000.0)
        icsa_4w_k = round(icsa_4w / 1000.0, 1) if icsa_4w > 5000 else round(icsa_4w, 1)
        icsa_4w_d13_k = round(icsa_4w_d13 / 1000.0, 1) if abs(icsa_latest) > 5000 else round(icsa_4w_d13, 1)
        icsa_yoy = round(_yoy_pct(icsa_s, 52, 0.0), 2)

        ccsa_latest, _, dt_ccsa = _latest_and_delta(ccsa_s, lag=4, default=1800000.0)
        ccsa_4w_s = ccsa_s.rolling(4).mean().dropna()
        ccsa_4w, ccsa_4w_d13, _ = _latest_and_delta(ccsa_4w_s, lag=13, default=1800000.0)
        ccsa_4w_k = round(ccsa_4w / 1000.0, 1) if ccsa_4w > 50000 else round(ccsa_4w, 1)
        ccsa_4w_d13_k = round(ccsa_4w_d13 / 1000.0, 1) if abs(ccsa_latest) > 50000 else round(ccsa_4w_d13, 1)
        ccsa_yoy = round(_yoy_pct(ccsa_s, 52, 0.0), 2)

        ccsa_icsa_ratio = round(ccsa_4w_k / max(icsa_4w_k, 1.0), 2)
        ratio_s = (ccsa_4w_s / icsa_4w_s.replace(0, np.nan)).dropna()
        _, ratio_d13, _ = _latest_and_delta(ratio_s, lag=13, default=0.0)

        pt_econ, _, _ = _latest_and_delta(series["LNS12032194"], lag=3, default=4500.0)
        pt_econ_yoy = round(_yoy_pct(series["LNS12032194"], 12, 0.0), 2)

        s2_scores = [
            _linear_score(icsa_4w_k, 185.0, 310.0, invert=True),
            _linear_score(ccsa_yoy, -10.0, 25.0, invert=True),
            _linear_score(ccsa_icsa_ratio, 6.5, 10.5, invert=True),
            _linear_score(pt_econ_yoy, -8.0, 18.0, invert=True),
        ]
        stage2_score = round(sum(s2_scores) / len(s2_scores), 1)

        # Stage 3: Coincident / Lagging Confirmation
        sahm, sahm_d3, dt_sahm = _latest_and_delta(series["SAHMREALTIME"], lag=3, default=0.10)
        unrate, unrate_d3, dt_unrate = _latest_and_delta(series["UNRATE"], lag=3, default=4.1)
        u6rate, u6_d3, _ = _latest_and_delta(series["U6RATE"], lag=3, default=7.8)
        u6_u3 = round(u6rate - unrate, 2)
        u6_u3_d3 = round(u6_d3 - unrate_d3, 2)

        epop_prime, epop_d3, _ = _latest_and_delta(series["LNS12300060"], lag=3, default=80.6)
        perm_losers, _, _ = _latest_and_delta(series["LNS13026638"], lag=3, default=1700.0)
        perm_losers_yoy = round(_yoy_pct(series["LNS13026638"], 12, 0.0), 2)

        payems, _, dt_payems = _latest_and_delta(series["PAYEMS"], lag=3, default=159000.0)
        payems_3m_avg_k = round((float(series["PAYEMS"].iloc[-1]) - float(series["PAYEMS"].iloc[-4])) / 3.0, 1) if len(series["PAYEMS"]) >= 4 else 140.0
        srvprd, _, _ = _latest_and_delta(series["SRVPRD"], lag=3, default=137500.0)
        usgood, _, _ = _latest_and_delta(series["USGOOD"], lag=3, default=21500.0)
        services_share_pct = round((srvprd / max(payems, 1.0)) * 100.0, 1)
        goods_share_pct = round((usgood / max(payems, 1.0)) * 100.0, 1)
        ahe_usd, _, _ = _latest_and_delta(series["CES0500000003"], lag=3, default=37.0)
        ahe_yoy = round(_yoy_pct(series["CES0500000003"], 12, 3.8), 2)

        s3_scores = [
            _linear_score(sahm, 0.05, 0.65, invert=True),
            _linear_score(unrate, 3.5, 5.5, invert=True),
            _linear_score(epop_prime, 78.5, 81.2),
            _linear_score(u6_u3, 3.1, 4.6, invert=True),
            _linear_score(perm_losers_yoy, -10.0, 28.0, invert=True),
        ]
        stage3_score = round(sum(s3_scores) / len(s3_scores), 1)

        labor_leading_score = round(0.50 * stage1_score + 0.35 * stage2_score + 0.15 * stage3_score, 1)

        if sahm >= 0.50 or labor_leading_score < 35.0:
            regime = "RECESSION_TRIGGER_ACTIVE"
        elif ccsa_icsa_ratio >= 8.8 and labor_leading_score < 62.0:
            regime = "HIRING_FREEZE_LATE_CYCLE"
        elif labor_leading_score > 72.0:
            regime = "TIGHT_EXPANSION_INFLATIONARY"
        elif labor_leading_score >= 50.0:
            regime = "SOFT_LANDING_BALANCED"
        else:
            regime = "COOLING_SLOWDOWN"

        # Structured 3-Stage Cards
        stage_1_metrics = [
            {
                "id": "JTSQUR",
                "label": "JOLTS Quits Rate",
                "glossary_term": "JOLTS QUITS",
                "value": round(quits, 2),
                "display_value": f"{quits:.2f}%",
                "delta_3m": f"{quits_d3:+.2f}pp",
                "signal": "STRONG" if quits >= 2.3 else ("STABLE" if quits >= 1.9 else "COOLING"),
                "is_lagging": False,
                "lead_lag_tag": "LEADS 6-9M",
                "plain_note": "Workers voluntarily quit only when confident they can get a better/higher-paying job.",
            },
            {
                "id": "BEVERIDGE_VU",
                "label": "Beveridge V/U (Openings / Unemp)",
                "glossary_term": "BEVERIDGE V/U",
                "value": vu_ratio,
                "display_value": f"{vu_ratio:.2f}x",
                "delta_3m": f"{vu_d3:+.2f}x",
                "signal": "TIGHT" if vu_ratio >= 1.25 else ("BALANCED" if vu_ratio >= 0.90 else "SLACK"),
                "is_lagging": False,
                "lead_lag_tag": "LEADS 6-9M",
                "plain_note": "Above 1.0x = more jobs than seekers; below 0.85x pushes hiring into rising layoffs.",
            },
            {
                "id": "HIRES_LAYOFFS",
                "label": "JOLTS Hires / Layoffs Ratio",
                "glossary_term": "LABOR WATERFALL",
                "value": hires_layoffs,
                "display_value": f"{hires_layoffs:.2f}x",
                "delta_3m": f"{hl_d3:+.2f}x",
                "signal": "HEALTHY" if hires_layoffs >= 3.2 else ("MODERATE" if hires_layoffs >= 2.5 else "WEAK"),
                "is_lagging": False,
                "lead_lag_tag": "LEADS 6M",
                "plain_note": f"Hires ({hires_r:.1f}%) vs Layoffs ({layoffs_r:.1f}%): measures gross churn before net payroll drops.",
            },
            {
                "id": "TEMPHELPS",
                "label": "Temp Help Services YoY",
                "glossary_term": "TEMP HELP",
                "value": temp_yoy,
                "display_value": f"{temp_yoy:+.1f}% YoY",
                "delta_3m": f"{temp_3m_ann:+.1f}% 3M ann",
                "signal": "GROWING" if temp_yoy > 0.5 else ("FLAT" if temp_yoy > -3.5 else "CONTRACTING"),
                "is_lagging": False,
                "lead_lag_tag": "LEADS 6-9M",
                "plain_note": f"{temp_help:,.0f}k temps; employers cut temp staff months before permanent layoffs.",
            },
            {
                "id": "AWHAETP",
                "label": "Private Avg Weekly Hours",
                "glossary_term": "LABOR WATERFALL",
                "value": round(awh_priv, 1),
                "display_value": f"{awh_priv:.1f} hrs",
                "delta_3m": f"{awh_priv_d3:+.1f}h (Mfg {awh_mfg:.1f}h)",
                "signal": "STRONG" if awh_priv >= 34.4 else ("NEUTRAL" if awh_priv >= 34.1 else "SOFT"),
                "is_lagging": False,
                "lead_lag_tag": "LEADS 4-6M",
                "plain_note": "Companies slash weekly hours (like 0.2h across 137M workers) before cutting headcount.",
            },
            {
                "id": "CES2023610001",
                "label": "Residential Construction Payrolls",
                "glossary_term": "LABOR WATERFALL",
                "value": res_const_yoy,
                "display_value": f"{res_const:,.0f}k ({res_const_yoy:+.1f}%)",
                "delta_3m": f"{res_dd_pct:+.1f}% vs peak",
                "signal": "WARNING" if res_dd_pct <= -5.0 else "RESILIENT",
                "is_lagging": False,
                "lead_lag_tag": "CYCLE CANARY",
                "plain_note": "3Fourteen rate-sensitive canary: >5% peak drawdown marks residential construction slowdown.",
            },
        ]

        stage_2_metrics = [
            {
                "id": "ICSA_4W",
                "label": "Initial Jobless Claims (4W MA)",
                "glossary_term": "CCSA/ICSA",
                "value": icsa_4w_k,
                "display_value": f"{icsa_4w_k:.0f}k (wk {icsa_k:.0f}k)",
                "delta_3m": f"{icsa_4w_d13_k:+.0f}k 13W",
                "signal": "TIGHT" if icsa_4w_k < 225 else ("WATCH" if icsa_4w_k < 260 else "STRESS"),
                "is_lagging": False,
                "lead_lag_tag": f"WEEKLY ({dt_icsa or 'live'})",
                "plain_note": f"Fresh weekly firing pulse ({icsa_yoy:+.1f}% YoY); sub-230k means corporations are hoarding workers.",
            },
            {
                "id": "CCSA_4W",
                "label": "Continued Claims (4W MA)",
                "glossary_term": "CCSA/ICSA",
                "value": ccsa_4w_k,
                "display_value": f"{ccsa_4w_k:,.0f}k",
                "delta_3m": f"{ccsa_4w_d13_k:+.0f}k 13W ({ccsa_yoy:+.1f}% YoY)",
                "signal": "LOW" if ccsa_yoy < 5 else ("ELEVATED" if ccsa_yoy < 15 else "SURGING"),
                "is_lagging": False,
                "lead_lag_tag": f"WEEKLY ({dt_ccsa or 'live'})",
                "plain_note": "Tracks how hard it is for laid-off workers to find a new job once unemployed.",
            },
            {
                "id": "CCSA_ICSA_RATIO",
                "label": "Hiring-Freeze Ratio (CCSA / ICSA)",
                "glossary_term": "CCSA/ICSA",
                "value": ccsa_icsa_ratio,
                "display_value": f"{ccsa_icsa_ratio:.2f}x",
                "delta_3m": f"{ratio_d13:+.2f}x 13W",
                "signal": "HIRING_FREEZE" if ccsa_icsa_ratio >= 8.8 else ("COOLING" if ccsa_icsa_ratio >= 8.0 else "FLUID_HIRING"),
                "is_lagging": False,
                "lead_lag_tag": "LEADS 2-4M",
                "plain_note": "Low firing + high CCSA/ICSA (>8.8x) = 'No Hire, No Fire' bottleneck where duration drags.",
            },
            {
                "id": "LNS12032194",
                "label": "Part-Time for Economic Reasons",
                "glossary_term": "U6-U3 SPREAD",
                "value": pt_econ_yoy,
                "display_value": f"{pt_econ:,.0f}k ({pt_econ_yoy:+.1f}%)",
                "delta_3m": "Involuntary PT YoY",
                "signal": "ELEVATED" if pt_econ_yoy > 10 else "CONTAINED",
                "is_lagging": False,
                "lead_lag_tag": "LEADS 2-3M",
                "plain_note": "Captures workers pushed into part-time shifts before headline U-3 registers full layoffs.",
            },
        ]

        stage_3_metrics = [
            {
                "id": "SAHMREALTIME",
                "label": "Sahm Rule Real-Time Indicator",
                "glossary_term": "SAHM RULE",
                "value": round(sahm, 2),
                "display_value": f"{sahm:+.2f}pp",
                "delta_3m": f"{sahm_d3:+.2f}pp (trigger ≥+0.50)",
                "signal": "TRIGGERED" if sahm >= 0.50 else ("WATCH" if sahm >= 0.30 else "CLEAR"),
                "is_lagging": True,
                "lead_lag_tag": "LAGGING TRIGGER",
                "plain_note": "Crossing +0.50pp historically coincides with recessions already underway.",
            },
            {
                "id": "UNRATE",
                "label": "Headline U-3 Unemployment",
                "glossary_term": "UNRATE LAGGING",
                "value": round(unrate, 2),
                "display_value": f"{unrate:.1f}%",
                "delta_3m": f"{unrate_d3:+.2f}pp ({dt_unrate or 'latest'})",
                "signal": "LOW" if unrate < 4.3 else ("RISING" if unrate < 5.0 else "STRESSED"),
                "is_lagging": True,
                "lead_lag_tag": "LAGGING",
                "plain_note": "Rear-view mirror indicator: turns upward only months AFTER Stage 1 & 2 weaken.",
            },
            {
                "id": "U6_U3_SPREAD",
                "label": "Underemployment Wedge (U-6 - U-3)",
                "glossary_term": "U6-U3 SPREAD",
                "value": u6_u3,
                "display_value": f"{u6_u3:.2f}pp (U6 {u6rate:.1f}%)",
                "delta_3m": f"{u6_u3_d3:+.2f}pp",
                "signal": "WIDENING" if u6_u3 >= 3.9 else "NORMAL",
                "is_lagging": True,
                "lead_lag_tag": "LAGGING / SLACK",
                "plain_note": "Measures hidden margin slack (discouraged + involuntary part-time) above U-3.",
            },
            {
                "id": "LNS12300060",
                "label": "Prime-Age (25-54) EPOP",
                "glossary_term": "PRIME-AGE EPOP",
                "value": round(epop_prime, 1),
                "display_value": f"{epop_prime:.1f}%",
                "delta_3m": f"{epop_d3:+.1f}pp",
                "signal": "STRONG" if epop_prime >= 80.5 else ("SOLID" if epop_prime >= 79.5 else "WEAK"),
                "is_lagging": True,
                "lead_lag_tag": "COINCIDENT",
                "plain_note": "Strips out Boomer retirements; cleanly tracks core working-age demand.",
            },
            {
                "id": "LNS13026638",
                "label": "Permanent Job Losers",
                "glossary_term": "LABOR WATERFALL",
                "value": perm_losers_yoy,
                "display_value": f"{perm_losers:,.0f}k ({perm_losers_yoy:+.1f}%)",
                "delta_3m": "Structural layoffs YoY",
                "signal": "RISING_RISK" if perm_losers_yoy > 15 else "BENIGN",
                "is_lagging": True,
                "lead_lag_tag": "LAGGING",
                "plain_note": "Distinguishes true permanent layoffs from seasonal or temporary churn.",
            },
            {
                "id": "AHE_PAYEMS",
                "label": "Avg Hourly Earnings & 3M Payrolls",
                "glossary_term": "LABOR WATERFALL",
                "value": ahe_yoy,
                "display_value": f"{ahe_yoy:+.2f}% YoY (${ahe_usd:.2f})",
                "delta_3m": f"3M NFP avg +{payems_3m_avg_k:.0f}k",
                "signal": "STICKY_WAGES" if ahe_yoy > 4.0 else "MODERATING",
                "is_lagging": True,
                "lead_lag_tag": f"LAGGING ({dt_payems or 'latest'})",
                "plain_note": f"Wage stickiness feeds Supercore CPI; {services_share_pct:.1f}% of jobs sit in Services vs {goods_share_pct:.1f}% Goods.",
            },
        ]

        # Plain-English summary
        if regime == "RECESSION_TRIGGER_ACTIVE":
            now_txt = f"Leading labor indicators have rolled over (Score {labor_leading_score}/100) and are flowing into Stage 3 confirmation (Sahm {sahm:+.2f}pp, U-3 {unrate:.1f}%)."
        elif regime == "HIRING_FREEZE_LATE_CYCLE":
            now_txt = f"We are in a classic 'No Hire, No Fire' bottleneck: Initial Claims remain low ({icsa_4w_k:.0f}k), but the CCSA/ICSA Hiring-Freeze Ratio is elevated at {ccsa_icsa_ratio:.2f}x while Beveridge V/U sits at {vu_ratio:.2f}x and Quits at {quits:.2f}%."
        elif regime == "TIGHT_EXPANSION_INFLATIONARY":
            now_txt = f"Stage 1 leading labor breadth is hot ({labor_leading_score}/100): high Quits ({quits:.2f}%), tight V/U ({vu_ratio:.2f}x), and {ahe_yoy:.1f}% YoY wage growth keep Fed rate-cut odds constrained."
        else:
            now_txt = f"Labor markets are cooling gradually toward balance (Lead Score {labor_leading_score}/100): Beveridge V/U ({vu_ratio:.2f}x) and Initial Claims ({icsa_4w_k:.0f}k) show low layoffs even as hiring velocity moderates ({quits:.2f}% quits, {ccsa_icsa_ratio:.2f}x freeze ratio)."

        plain_summary = {
            "headline": f"{regime.replace('_', ' ')} — Leading Score {labor_leading_score}/100",
            "what_it_means_now": now_txt,
            "rising_vs_falling": (
                "RISING Stage 1–2 (higher Quits, V/U, Hours, lower CCSA/ICSA) = re-accelerating hiring, cyclical earnings support, and upside wage-inflation pressure. "
                "FALLING Stage 1–2 (Quits < 1.9%, Temp Help contraction, rising CCSA/ICSA > 9.0x) warns 3–9 months ahead before headline UNRATE spikes."
            ),
            "lagging_warning": (
                f"UNRATE ({unrate:.1f}%) and Sahm Rule ({sahm:+.2f}pp) confirm recessions AFTER Stage 1–2 crack. "
                f"Wait for Stage 1–2 to deteriorate together—do not trade headline UNRATE in isolation."
            ),
        }

        return {
            "labor_leading_score": labor_leading_score,
            "stage1_leading_score": stage1_score,
            "stage2_turning_score": stage2_score,
            "stage3_lagging_score": stage3_score,
            "labor_cycle_regime": regime,
            "services_employment_share_pct": services_share_pct,
            "goods_employment_share_pct": goods_share_pct,
            "quits_rate_pct": round(quits, 2),
            "beveridge_vu_ratio": vu_ratio,
            "hires_layoffs_ratio": hires_layoffs,
            "temp_help_yoy_pct": temp_yoy,
            "avg_weekly_hours_private": round(awh_priv, 1),
            "res_construction_yoy_pct": res_const_yoy,
            "res_construction_peak_dd_pct": res_dd_pct,
            "icsa_4w_k": icsa_4w_k,
            "ccsa_4w_k": ccsa_4w_k,
            "ccsa_icsa_ratio": ccsa_icsa_ratio,
            "sahm_rule": round(sahm, 2),
            "unrate_pct": round(unrate, 1),
            "u6_rate_pct": round(u6rate, 1),
            "u6_u3_spread_pp": u6_u3,
            "prime_age_epop_pct": round(epop_prime, 1),
            "payems_3m_avg_k": payems_3m_avg_k,
            "ahe_yoy_pct": ahe_yoy,
            "stages": {
                "stage_1_leading": {
                    "title": "Stage 1 · Earliest Leading (6–9M Lead)",
                    "weight_pct": 50,
                    "score": stage1_score,
                    "metrics": stage_1_metrics,
                },
                "stage_2_turning_point": {
                    "title": "Stage 2 · High-Frequency Turning Point (2–4M Lead)",
                    "weight_pct": 35,
                    "score": stage2_score,
                    "metrics": stage_2_metrics,
                },
                "stage_3_lagging": {
                    "title": "Stage 3 · Coincident / LAGGING Confirmation",
                    "weight_pct": 15,
                    "score": stage3_score,
                    "is_lagging_stage": True,
                    "metrics": stage_3_metrics,
                },
            },
            "plain_english_summary": plain_summary,
        }

    # ==========================================================================
    # SERVICE-WEIGHTED PMI (75% SERVICES / 25% MFG) & FORWARD SUBCOMPONENTS
    # ==========================================================================
    @staticmethod
    def _compute_pmi_structure(
        series: Dict[str, pd.Series],
        services_emp_share_pct: float,
    ) -> Dict[str, Any]:
        # Services Surveys
        ph_svc_curr, ph_svc_d3, dt_ph_s = _latest_and_delta(series["GABNDIF066MSFRBPHI"], 3, 0.0)
        ny_svc_curr, ny_svc_d3, dt_ny_s = _latest_and_delta(series["BACDINA066MNFRBNY"], 3, 0.0)
        ny_svc_emp, ny_svc_emp_d3, _ = _latest_and_delta(series["EMCDINA066MNFRBNY"], 3, 0.0)
        dal_svc_emp, dal_svc_emp_d3, _ = _latest_and_delta(series["TSSOSEMPSAMFRBDAL"], 3, 0.0)

        svc_curr_avg = _avg_nonempty([ph_svc_curr, ny_svc_curr])
        svc_curr_d3 = _avg_nonempty([ph_svc_d3, ny_svc_d3])
        svc_emp_avg = _avg_nonempty([ny_svc_emp, dal_svc_emp])
        services_survey_pmi = round(0.70 * _diff_to_pmi(svc_curr_avg, 0.35) + 0.30 * _diff_to_pmi(svc_emp_avg, 0.35), 1)

        # Hard Services Anchor (Real Services PCE YoY)
        real_svc_pce_yoy = round(_yoy_pct(series["PCESC96"], 12, 2.5), 2)
        real_svc_pce_3m = round(_ann_3m_pct(series["PCESC96"], 2.5), 2)
        hard_svc_pmi = round(_clamp(50.0 + (real_svc_pce_yoy - 2.0) * 2.0, 35.0, 65.0), 1)
        services_pmi_equiv = round(0.75 * services_survey_pmi + 0.25 * hard_svc_pmi, 1)

        # Forward 6M Services & Prices Paid
        ph_svc_fut, ph_svc_fut_d3, _ = _latest_and_delta(series["GARFBNDIF066MSFRBPHI"], 3, 15.0)
        ny_svc_fut, ny_svc_fut_d3, _ = _latest_and_delta(series["BAFDINA066MNFRBNY"], 3, 10.0)
        dal_svc_fut, dal_svc_fut_d3, _ = _latest_and_delta(series["TSSOSFBACTSAMFRBDAL"], 3, 10.0)
        svc_fut_avg = _avg_nonempty([ph_svc_fut, ny_svc_fut, dal_svc_fut])
        svc_fut_d3 = _avg_nonempty([ph_svc_fut_d3, ny_svc_fut_d3, dal_svc_fut_d3])
        services_future_6m_pmi = _diff_to_pmi(svc_fut_avg, 0.30)

        svc_pp_raw, svc_pp_d3, dt_pp = _latest_and_delta(series["PPCDINA066MNFRBNY"], 3, 45.0)
        services_prices_paid_pmi = round(_clamp(50.0 + svc_pp_raw * 0.25, 35.0, 75.0), 1)
        core_svc_cpi_yoy = round(_yoy_pct(series["CUSR0000SASLE"], 12, 3.5), 2)

        # Manufacturing Surveys (Philly & NY Empire)
        ph_mfg_curr, ph_mfg_d3, dt_ph_m = _latest_and_delta(series["GACDFSA066MSFRBPHI"], 3, 2.0)
        ny_mfg_curr, ny_mfg_d3, _ = _latest_and_delta(series["GACDISA066MSFRBNY"], 3, 2.0)
        ph_mfg_no, ph_no_d3, _ = _latest_and_delta(series["NOCDFSA066MSFRBPHI"], 3, 0.0)
        ny_mfg_no, ny_no_d3, _ = _latest_and_delta(series["NOCDISA066MSFRBNY"], 3, 0.0)
        ph_mfg_inv, ph_inv_d3, _ = _latest_and_delta(series["IVCDFSA066MSFRBPHI"], 3, 0.0)
        ny_mfg_inv, ny_inv_d3, _ = _latest_and_delta(series["IVCDISA066MSFRBNY"], 3, 0.0)

        mfg_curr_avg = _avg_nonempty([ph_mfg_curr, ny_mfg_curr])
        mfg_no_avg = _avg_nonempty([ph_mfg_no, ny_mfg_no])
        mfg_survey_pmi = _diff_to_pmi(0.50 * mfg_curr_avg + 0.50 * mfg_no_avg, 0.35)

        cfnai, cfnai_d3, dt_cfnai = _latest_and_delta(series["CFNAI"], 3, 0.0)
        cfnai_pmi = round(_clamp(50.0 + cfnai * 8.0, 35.0, 65.0), 1)
        mfg_pmi_equiv = round(0.80 * mfg_survey_pmi + 0.20 * cfnai_pmi, 1)

        # Manufacturing New Orders - Inventories (Cyclical Canary)
        mfg_orders_minus_inv = round(_avg_nonempty([ph_mfg_no - ph_mfg_inv, ny_mfg_no - ny_mfg_inv]), 2)
        mfg_omi_d3 = round(_avg_nonempty([ph_no_d3 - ph_inv_d3, ny_no_d3 - ny_inv_d3]), 2)
        if mfg_orders_minus_inv > 3.0:
            restocking_state = "RESTOCKING_TAILWIND"
        elif mfg_orders_minus_inv < -3.0:
            restocking_state = "INVENTORY_GLUT_DRAG"
        else:
            restocking_state = "BALANCED"

        ph_mfg_fut, _, _ = _latest_and_delta(series["GAFDFSA066MSFRBPHI"], 3, 25.0)
        ny_mfg_fut, _, _ = _latest_and_delta(series["GAFDISA066MSFRBNY"], 3, 25.0)
        mfg_future_6m_pmi = _diff_to_pmi(_avg_nonempty([ph_mfg_fut, ny_mfg_fut]), 0.30)

        ph_mfg_pp, ph_pp_d3, _ = _latest_and_delta(series["PPCDFSA066MSFRBPHI"], 3, 40.0)
        ny_mfg_pp, ny_pp_d3, _ = _latest_and_delta(series["PPCDISA066MSFRBNY"], 3, 40.0)
        mfg_pp_raw = round(_avg_nonempty([ph_mfg_pp, ny_mfg_pp]), 1)
        mfg_pp_d3 = round(_avg_nonempty([ph_pp_d3, ny_pp_d3]), 1)
        mfg_prices_paid_pmi = _diff_to_pmi(mfg_pp_raw, 0.25)

        core_capex_yoy = round(_yoy_pct(series["NEWORDER"], 12, 2.0), 2)
        core_capex_3m = round(_ann_3m_pct(series["NEWORDER"], 2.0), 2)
        isratio, isratio_d3, _ = _latest_and_delta(series["ISRATIO"], 3, 1.35)
        mfg_isratio, mfg_isratio_d3, _ = _latest_and_delta(series["MNFCTRIRSA"], 3, 1.46)

        # Service-Weighted Composite (75% Services / 25% Manufacturing)
        composite_pmi_equiv = round(0.75 * services_pmi_equiv + 0.25 * mfg_pmi_equiv, 1)

        if services_pmi_equiv >= 50.0 and mfg_pmi_equiv >= 50.0:
            pmi_regime = "BROAD_EXPANSION"
        elif services_pmi_equiv >= 50.0 and mfg_pmi_equiv < 50.0:
            pmi_regime = "SERVICES_CARRYING_CYCLE"
        elif services_pmi_equiv < 50.0 and mfg_pmi_equiv >= 50.0:
            pmi_regime = "GOODS_LED_RECOVERY"
        else:
            pmi_regime = "SYNCHRONIZED_CONTRACTION"

        # Recent 3M PMI momentum from series
        subcomponents = [
            {
                "id": "SVC_CURRENT",
                "name": "Regional Fed Services Activity (Philly + NY)",
                "glossary_term": "SERVICES PMI",
                "lead_horizon": "COINCIDENT (75% WT)",
                "latest_display": f"{services_pmi_equiv:.1f} PMI-eq (diff {svc_curr_avg:+.1f})",
                "delta_3m_display": f"{svc_curr_d3:+.1f} diff ({dt_ny_s or dt_ph_s or 'live'})",
                "signal": "EXPANDING" if services_pmi_equiv >= 50.0 else "CONTRACTING",
                "plain_note": f"Services employ {services_emp_share_pct:.1f}% of US workers—this drives true GDP durability.",
            },
            {
                "id": "SVC_FUTURE_6M",
                "name": "Services Future 6M Outlook (Philly + NY + Dallas)",
                "glossary_term": "SERVICES PMI",
                "lead_horizon": "LEADS 3-6M",
                "latest_display": f"{services_future_6m_pmi:.1f} PMI-eq (diff {svc_fut_avg:+.1f})",
                "delta_3m_display": f"{svc_fut_d3:+.1f} diff 3M",
                "signal": "OPTIMISTIC" if services_future_6m_pmi >= 52.0 else ("CAUTIOUS" if services_future_6m_pmi >= 48.0 else "PESSIMISTIC"),
                "plain_note": "Forward expectations lead hiring plans and capex intentions by 1-2 quarters.",
            },
            {
                "id": "REAL_SVC_PCE",
                "name": "BEA Real Services Consumption (PCESC96)",
                "glossary_term": "REAL SERVICES PCE",
                "lead_horizon": "HARD SERVICES ANCHOR",
                "latest_display": f"{real_svc_pce_yoy:+.2f}% YoY",
                "delta_3m_display": f"{real_svc_pce_3m:+.2f}% 3M ann",
                "signal": "SOLID" if real_svc_pce_yoy >= 2.0 else "SOFTENING",
                "plain_note": "Hard inflation-adjusted consumer spending anchor preventing survey head-fakes.",
            },
            {
                "id": "SVC_PRICES_PAID",
                "name": "NY Fed Services Prices Paid",
                "glossary_term": "SERVICES PRICES PAID",
                "lead_horizon": "LEADS CPI 3-6M",
                "latest_display": f"{svc_pp_raw:.1f} diff ({services_prices_paid_pmi:.1f} PMI-eq)",
                "delta_3m_display": f"{svc_pp_d3:+.1f} 3M (Core Svc CPI {core_svc_cpi_yoy:.2f}%)",
                "signal": "HOT" if svc_pp_raw >= 50.0 else ("STICKY" if svc_pp_raw >= 35.0 else "COOLING"),
                "plain_note": f"Key Fed pipeline gauge ({dt_pp or 'live'}): >50 signals sticky non-housing services inflation.",
            },
            {
                "id": "MFG_ORDERS_INV",
                "name": "Mfg New Orders - Inventories (Philly + NY)",
                "glossary_term": "ORDERS-INVENTORIES",
                "lead_horizon": "LEADS 3-6M (EPS)",
                "latest_display": f"{mfg_orders_minus_inv:+.1f} spread",
                "delta_3m_display": f"{mfg_omi_d3:+.1f} 3M chg",
                "signal": restocking_state,
                "plain_note": "Best cyclical subcomponent: positive spread forces factory restocking & industrial EPS beats.",
            },
            {
                "id": "CORE_CAPEX",
                "name": "Core Capex Orders ex-Aircraft (NEWORDER)",
                "glossary_term": "CORE CAPEX ORDERS",
                "lead_horizon": "HARD CAPEX LEAD",
                "latest_display": f"{core_capex_yoy:+.2f}% YoY",
                "delta_3m_display": f"{core_capex_3m:+.2f}% 3M ann",
                "signal": "EXPANDING" if core_capex_yoy > 1.5 else ("FLAT" if core_capex_yoy > -1.0 else "CONTRACTING"),
                "plain_note": "Hard corporate equipment investment proxy; leads industrial production & productivity.",
            },
            {
                "id": "MFG_PRICES_PAID",
                "name": "Mfg Prices Paid (Philly + NY)",
                "glossary_term": "ORDERS-INVENTORIES",
                "lead_horizon": "GOODS INFLATION",
                "latest_display": f"{mfg_pp_raw:.1f} diff ({mfg_prices_paid_pmi:.1f} PMI-eq)",
                "delta_3m_display": f"{mfg_pp_d3:+.1f} 3M chg",
                "signal": "ELEVATED" if mfg_pp_raw >= 45.0 else "CONTAINED",
                "plain_note": "Goods input cost impulse from tariffs/commodities (smaller CPI weight than Services).",
            },
            {
                "id": "ISRATIO_CFNAI",
                "name": "Business Inv/Sales Ratio & CFNAI",
                "glossary_term": "CORE CAPEX ORDERS",
                "lead_horizon": "CYCLE & SLACK",
                "latest_display": f"{isratio:.2f}x I/S · CFNAI {cfnai:+.2f}",
                "delta_3m_display": f"Mfg I/S {mfg_isratio:.2f}x ({isratio_d3:+.2f} 3M)",
                "signal": "TIGHT_INV" if isratio <= 1.36 else "ELEVATED_INV",
                "plain_note": f"Chicago Fed CFNAI ({dt_cfnai or 'live'}): 0.00 = trend GDP; <-0.70 signals recession risk.",
            },
        ]

        if pmi_regime == "SERVICES_CARRYING_CYCLE":
            now_txt = f"Services PMI-Eq ({services_pmi_equiv:.1f}) and Real Services PCE ({real_svc_pce_yoy:+.1f}% YoY) are expanding while Manufacturing lags ({mfg_pmi_equiv:.1f}, Orders-Inv {mfg_orders_minus_inv:+.1f}). Because services drive {services_emp_share_pct:.1f}% of jobs, recession risk remains muted."
        elif pmi_regime == "BROAD_EXPANSION":
            now_txt = f"Both Services ({services_pmi_equiv:.1f}) and Manufacturing ({mfg_pmi_equiv:.1f}) are above 50.0 simultaneously (Composite {composite_pmi_equiv:.1f}). Watch Services Prices Paid ({svc_pp_raw:.1f} diff) for sticky inflation risk."
        elif pmi_regime == "GOODS_LED_RECOVERY":
            now_txt = f"Manufacturing ({mfg_pmi_equiv:.1f}, Orders-Inv {mfg_orders_minus_inv:+.1f}) is recovering faster than Services ({services_pmi_equiv:.1f}). Monitor whether services consumption re-accelerates."
        else:
            now_txt = f"Synchronized slowdown: BOTH Services ({services_pmi_equiv:.1f}) and Manufacturing ({mfg_pmi_equiv:.1f}) sit below 50.0. Defensive duration & quality cash flows historically outperform."

        plain_summary = {
            "headline": f"{pmi_regime.replace('_', ' ')} — 75/25 Composite {composite_pmi_equiv:.1f}",
            "what_it_means_now": now_txt,
            "rising_vs_falling": (
                "RISING Services PMI + rising Mfg Orders-Inv (> +3) signals broad cyclical earnings upside. "
                "RISING Services Prices Paid (> 50 diff) warns of hawkish Fed/yield pressure. "
                "FALLING Services PMI (< 49) removes the economy's main shock absorber."
            ),
            "services_dominance_note": (
                f"Since services account for ~{services_emp_share_pct:.1f}% of US payrolls, sub-50 Manufacturing PMI alone "
                "produces false recession alarms unless Services PMI and Stage 1-2 Labor roll over together."
            ),
        }

        return {
            "composite_pmi_equiv": composite_pmi_equiv,
            "services_pmi_equiv": services_pmi_equiv,
            "services_survey_pmi": services_survey_pmi,
            "hard_services_pce_pmi": hard_svc_pmi,
            "mfg_pmi_equiv": mfg_pmi_equiv,
            "mfg_future_6m_pmi": mfg_future_6m_pmi,
            "services_future_6m_pmi": services_future_6m_pmi,
            "mfg_orders_minus_inventories": mfg_orders_minus_inv,
            "mfg_orders_minus_inv_d3m": mfg_omi_d3,
            "restocking_state": restocking_state,
            "services_prices_paid_raw": round(svc_pp_raw, 1),
            "services_prices_paid_pmi": services_prices_paid_pmi,
            "services_prices_paid_3m_chg": round(svc_pp_d3, 1),
            "mfg_prices_paid_raw": mfg_pp_raw,
            "mfg_prices_paid_pmi": mfg_prices_paid_pmi,
            "core_services_cpi_yoy_pct": core_svc_cpi_yoy,
            "real_services_pce_yoy_pct": real_svc_pce_yoy,
            "core_capex_orders_yoy_pct": core_capex_yoy,
            "isratio": round(isratio, 2),
            "mfg_isratio": round(mfg_isratio, 2),
            "cfnai": round(cfnai, 2),
            "pmi_regime": pmi_regime,
            "weights_applied": {"services_pct": 75, "manufacturing_pct": 25},
            "subcomponents": subcomponents,
            "plain_english_summary": plain_summary,
        }

    # ==========================================================================
    # ALIGNED 24-MONTH TRAJECTORY HISTORY
    # ==========================================================================
    @staticmethod
    def _build_history_24m(series: Dict[str, pd.Series]) -> List[Dict[str, Any]]:
        def _to_month_end(s: pd.Series) -> pd.Series:
            if s.empty:
                return pd.Series(dtype=float)
            s_m = s.copy()
            s_m.index = s_m.index.to_period("M").to_timestamp("M")
            return s_m.groupby(level=0).last().sort_index()

        def _claims_to_month_end(s: pd.Series) -> pd.Series:
            if s.empty:
                return pd.Series(dtype=float)
            s_m = s.resample("ME").mean().dropna()
            s_m.index = s_m.index.to_period("M").to_timestamp("M")
            return s_m

        m = {
            "ph_sc": _to_month_end(series["GABNDIF066MSFRBPHI"]),
            "ny_sc": _to_month_end(series["BACDINA066MNFRBNY"]),
            "ny_se": _to_month_end(series["EMCDINA066MNFRBNY"]),
            "dal_se": _to_month_end(series["TSSOSEMPSAMFRBDAL"]),
            "ph_mc": _to_month_end(series["GACDFSA066MSFRBPHI"]),
            "ny_mc": _to_month_end(series["GACDISA066MSFRBNY"]),
            "ph_no": _to_month_end(series["NOCDFSA066MSFRBPHI"]),
            "ny_no": _to_month_end(series["NOCDISA066MSFRBNY"]),
            "ph_inv": _to_month_end(series["IVCDFSA066MSFRBPHI"]),
            "ny_inv": _to_month_end(series["IVCDISA066MSFRBNY"]),
            "svc_pp": _to_month_end(series["PPCDINA066MNFRBNY"]),
            "unrate": _to_month_end(series["UNRATE"]),
            "sahm": _to_month_end(series["SAHMREALTIME"]),
            "quits": _to_month_end(series["JTSQUR"]),
            "jolts": _to_month_end(series["JTSJOL"]),
            "unemp": _to_month_end(series["UNEMPLOY"]),
            "icsa": _claims_to_month_end(series["ICSA"]),
            "ccsa": _claims_to_month_end(series["CCSA"]),
        }

        all_dates = sorted(
            {dt for s in m.values() if not s.empty for dt in s.index}
        )
        if not all_dates:
            return []

        df = pd.DataFrame(index=pd.DatetimeIndex(all_dates))
        for k, s in m.items():
            if not s.empty:
                df[k] = s
        df = df.ffill(limit=2).tail(24)

        rows: List[Dict[str, Any]] = []
        for dt, row in df.iterrows():
            svc_c = _avg_nonempty([row.get("ph_sc"), row.get("ny_sc")], default=0.0)
            svc_e = _avg_nonempty([row.get("ny_se"), row.get("dal_se")], default=0.0)
            svc_pmi = round(0.70 * _diff_to_pmi(svc_c, 0.35) + 0.30 * _diff_to_pmi(svc_e, 0.35), 1)

            mfg_c = _avg_nonempty([row.get("ph_mc"), row.get("ny_mc")], default=0.0)
            mfg_no = _avg_nonempty([row.get("ph_no"), row.get("ny_no")], default=0.0)
            mfg_inv = _avg_nonempty([row.get("ph_inv"), row.get("ny_inv")], default=0.0)
            mfg_pmi = _diff_to_pmi(0.50 * mfg_c + 0.50 * mfg_no, 0.35)
            comp_pmi = round(0.75 * svc_pmi + 0.25 * mfg_pmi, 1)

            vu = None
            if pd.notnull(row.get("jolts")) and pd.notnull(row.get("unemp")) and float(row["unemp"]) > 0:
                vu = round(float(row["jolts"]) / float(row["unemp"]), 2)

            rows.append({
                "date": dt.strftime("%Y-%m"),
                "services_pmi": svc_pmi,
                "mfg_pmi": mfg_pmi,
                "composite_pmi": comp_pmi,
                "mfg_orders_minus_inv": round(mfg_no - mfg_inv, 2),
                "services_prices_paid": round(float(row["svc_pp"]), 1) if pd.notnull(row.get("svc_pp")) else None,
                "unrate": round(float(row["unrate"]), 2) if pd.notnull(row.get("unrate")) else None,
                "sahm": round(float(row["sahm"]), 2) if pd.notnull(row.get("sahm")) else None,
                "quits_rate": round(float(row["quits"]), 2) if pd.notnull(row.get("quits")) else None,
                "vu_ratio": vu,
            })
        return rows

    @staticmethod
    def _build_trader_implications(labor: Dict[str, Any], pmi: Dict[str, Any]) -> List[Dict[str, str]]:
        implications: List[Dict[str, str]] = []
        comp_pmi = pmi["composite_pmi_equiv"]
        omi = pmi["mfg_orders_minus_inventories"]
        svc_pp = pmi["services_prices_paid_raw"]
        lead_score = labor["labor_leading_score"]
        ccsa_icsa = labor["ccsa_icsa_ratio"]
        sahm = labor["sahm_rule"]

        if svc_pp >= 48.0:
            implications.append({
                "asset_class": "Rates & Duration",
                "stance": "UNDERWEIGHT_LONG_DURATION",
                "rationale": f"NY Fed Services Prices Paid ({svc_pp:.1f} diff) signals sticky non-housing services inflation in 3-6M, limiting aggressive Fed cut pricing.",
            })
        elif lead_score < 45.0 or sahm >= 0.40:
            implications.append({
                "asset_class": "Rates & Duration",
                "stance": "OVERWEIGHT_DURATION",
                "rationale": f"Leading labor score ({lead_score}/100) and Sahm ({sahm:+.2f}pp) favor curve bull-steepening and intermediate Treasuries.",
            })
        else:
            implications.append({
                "asset_class": "Rates & Duration",
                "stance": "TACTICAL_NEUTRAL_BELLYS",
                "rationale": f"Balanced labor cooling (V/U {labor['beveridge_vu_ratio']:.2f}x) + Services Prices Paid ({svc_pp:.1f}) keep belly 5-7Y yields rangebound.",
            })

        if omi < -2.0 and comp_pmi >= 50.0:
            implications.append({
                "asset_class": "Equities: Cyclicals vs Quality",
                "stance": "SERVICES_QUALITY_OVER_GOODS",
                "rationale": f"Services PMI ({pmi['services_pmi_equiv']:.1f}) anchors GDP while negative Mfg Orders-Inv ({omi:+.1f}) warns against chasing heavy goods cyclicals prematurely.",
            })
        elif omi > 3.0:
            implications.append({
                "asset_class": "Equities: Cyclicals vs Quality",
                "stance": "PRO_CYCLICAL_RESTOCKING",
                "rationale": f"Positive Mfg Orders-Inv ({omi:+.1f}) flags factory restocking tailwind favoring Industrials, Semis, and Small-Cap EPS revisions.",
            })
        else:
            implications.append({
                "asset_class": "Equities: Cyclicals vs Quality",
                "stance": "BARBELL_SERVICES_AND_CAPEX",
                "rationale": f"Composite PMI ({comp_pmi:.1f}) and Core Capex ({pmi['core_capex_orders_yoy_pct']:+.1f}% YoY) reward asset-light Services + secular Capex winners.",
            })

        implications.append({
            "asset_class": "Recession & Credit Guardrail",
            "stance": "ELEVATED_MONITOR" if ccsa_icsa >= 8.8 or sahm >= 0.35 else "LOW_DEFAULT_STRESS",
            "rationale": f"Hiring-Freeze Ratio ({ccsa_icsa:.2f}x) vs Initial Claims ({labor['icsa_4w_k']:.0f}k): watch for ICSA > 260k to turn 'no hire' into credit spread widening.",
        })
        return implications

    # ==========================================================================
    # PUBLIC ENTRYPOINTS (SYNC + NON-BLOCKING ASYNC)
    # ==========================================================================
    @classmethod
    def get_cached_payload(cls) -> Optional[Dict[str, Any]]:
        now = time.time()
        if _LABOR_PMI_MEM_CACHE["payload"] and (now - _LABOR_PMI_MEM_CACHE["ts"]) < _MEM_TTL:
            res = dict(_LABOR_PMI_MEM_CACHE["payload"])
            res["refreshing"] = is_labor_pmi_refresh_running()
            return res

        try:
            db_hit = StockCompressedStore.get_macro_liquidity_payload(_KEY_MASTER, max_age_seconds=_TTL_MASTER)
            if db_hit and isinstance(db_hit, dict) and db_hit.get("labor_waterfall") and db_hit.get("pmi_structure"):
                db_hit["refreshing"] = is_labor_pmi_refresh_running()
                _LABOR_PMI_MEM_CACHE["payload"] = db_hit
                _LABOR_PMI_MEM_CACHE["ts"] = now
                return _sanitize_floats(db_hit)
        except Exception as e:
            logger.debug(f"[LaborPMIEngine] DB master read notice: {e}")
        return None

    @classmethod
    def get_summary_for_global_state(cls) -> Dict[str, Any]:
        """<5ms DB-only compact summary for GlobalMacroStateManager, macro_nowcast, and VPEngine."""
        cached = cls.get_cached_payload()
        if not cached:
            # Allow slightly older stale read (up to 7d) before triggering network fetch
            try:
                cached = StockCompressedStore.get_macro_liquidity_payload(_KEY_MASTER, max_age_seconds=_TTL_MONTHLY)
            except Exception:
                cached = None
        if not cached:
            return {}

        lw = cached.get("labor_waterfall", {})
        ps = cached.get("pmi_structure", {})
        return _sanitize_floats({
            "as_of_date": cached.get("as_of_date"),
            "labor_leading_score": lw.get("labor_leading_score"),
            "labor_cycle_regime": lw.get("labor_cycle_regime"),
            "beveridge_vu_ratio": lw.get("beveridge_vu_ratio"),
            "quits_rate_pct": lw.get("quits_rate_pct"),
            "ccsa_icsa_ratio": lw.get("ccsa_icsa_ratio"),
            "icsa_4w_k": lw.get("icsa_4w_k"),
            "sahm_rule": lw.get("sahm_rule"),
            "unrate_pct": lw.get("unrate_pct"),
            "ahe_yoy_pct": lw.get("ahe_yoy_pct"),
            "services_employment_share_pct": lw.get("services_employment_share_pct"),
            "composite_pmi_equiv": ps.get("composite_pmi_equiv"),
            "services_pmi_equiv": ps.get("services_pmi_equiv"),
            "mfg_pmi_equiv": ps.get("mfg_pmi_equiv"),
            "pmi_regime": ps.get("pmi_regime"),
            "mfg_orders_minus_inventories": ps.get("mfg_orders_minus_inventories"),
            "core_capex_orders_yoy_pct": ps.get("core_capex_orders_yoy_pct"),
            "services_prices_paid_raw": ps.get("services_prices_paid_raw"),
            "services_prices_paid_pmi": ps.get("services_prices_paid_pmi"),
            "services_prices_paid_3m_chg": ps.get("services_prices_paid_3m_chg"),
            "mfg_prices_paid_raw": ps.get("mfg_prices_paid_raw"),
            "core_services_cpi_yoy_pct": ps.get("core_services_cpi_yoy_pct"),
            "real_services_pce_yoy_pct": ps.get("real_services_pce_yoy_pct"),
            "cfnai": ps.get("cfnai"),
        })

    @classmethod
    def build_labor_pmi_payload(
        cls,
        force_refresh: bool = False,
        force_network: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Builds full Labor Cycle Waterfall + 75/25 Service-Weighted PMI payload."""
        if not force_refresh:
            cached = cls.get_cached_payload()
            if cached:
                return cached

        t0 = time.perf_counter()
        series, fred_tiers = cls._load_tiered_fred_data(
            force_refresh=force_refresh,
            force_network=force_network,
        )
        labor = cls._compute_labor_waterfall(series)
        pmi = cls._compute_pmi_structure(series, labor["services_employment_share_pct"])
        history_24m = cls._build_history_24m(series)
        implications = cls._build_trader_implications(labor, pmi)

        elapsed = round(time.perf_counter() - t0, 2)
        db_cache_tiers = {
            "labor_monthly_fred_v1": fred_tiers.get(_KEY_LABOR_MONTHLY, "7d DB TTL"),
            "pmi_surveys_monthly_v1": fred_tiers.get(_KEY_PMI_MONTHLY, "7d DB TTL"),
            "labor_weekly_claims_v1": fred_tiers.get(_KEY_LABOR_WEEKLY, "24h DB TTL"),
            "labor_pmi_master_v1": "recomputed_6h_db_ttl" if force_refresh else "built_6h_db_ttl",
        }

        payload = _sanitize_floats({
            "status": "ok",
            "as_of_date": date.today().isoformat(),
            "as_of_utc": datetime.now(timezone.utc).isoformat(),
            "compute_time_sec": elapsed,
            "refreshing": False,
            "db_cache_tiers": db_cache_tiers,
            "labor_waterfall": labor,
            "pmi_structure": pmi,
            "trader_implications": implications,
            "history_24m": history_24m,
        })

        try:
            StockCompressedStore.save_macro_liquidity_payload(_KEY_MASTER, payload)
        except Exception as e:
            logger.warning(f"[LaborPMIEngine] DB master persist notice: {e}")

        _LABOR_PMI_MEM_CACHE["payload"] = payload
        _LABOR_PMI_MEM_CACHE["ts"] = time.time()
        return payload


async def refresh_labor_pmi_async(force: bool = True) -> Dict[str, Any]:
    """Runs Labor & PMI rebuild inside asyncio.to_thread under async + thread locks."""
    lock = _get_async_lock()
    if lock.locked():
        return {"status": "already_running", "refreshing": True}
    async with lock:
        def _sync_work():
            with _LABOR_PMI_THREAD_LOCK:
                return LaborAndPMIEngine.build_labor_pmi_payload(force_refresh=force)

        return await asyncio.to_thread(_sync_work)
