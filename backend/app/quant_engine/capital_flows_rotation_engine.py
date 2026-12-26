"""
backend/app/quant_engine/capital_flows_rotation_engine.py
=========================================================
Phase 5A: Sleeve Flow Z-Scores, Leveraged EOD Rebalance, Stock-Level Passive Flow
Elasticity (PFE_5d), Structural Crowding (Crowd_i), Hydraulic Super-Node Detection,
and Deterministic Eisman Intra-Sector Taxonomy.

Hard Guardrails:
- Zero hardcoded ticker classification lists or mock fallbacks.
- When < 15 trading days of settled `net_flow_usd` exist, computes rolling 60D
  Z-scores over dollar-volume-weighted price/NAV flow proxies explicitly tagged
  `flow_mode: "BOOTSTRAP_PRICE_PROXY"` with `warmup_days_remaining`.
- Compresses snapshot payload with ZLIB and suppresses redundant DB writes via
  `historical_policy.compute_semantic_hash`.
"""

from __future__ import annotations

import json
import logging
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

import numpy as np
import pandas as pd
import yfinance as yf
from sqlalchemy import func
from sqlalchemy.orm import Session

try:
    from app.db.historical_policy import compute_semantic_hash
    from app.db.stock_compressed_store import StockCompressedStore
    from app.ingestion.institutional_etf_client import InstitutionalEtfClient
    from app.models.db_models import (
        CapitalFlowSnapshot,
        EtfConstituentWeight,
        EtfDailyFlow,
        GicsIndustry,
        StockFundamentalsCache,
    )
except ImportError:
    from backend.app.db.historical_policy import compute_semantic_hash
    from backend.app.db.stock_compressed_store import StockCompressedStore
    from backend.app.ingestion.institutional_etf_client import InstitutionalEtfClient
    from backend.app.models.db_models import (
        CapitalFlowSnapshot,
        EtfConstituentWeight,
        EtfDailyFlow,
        GicsIndustry,
        StockFundamentalsCache,
    )

logger = logging.getLogger("macropulse.capital_flows")

_DEFENSIVE_SECTOR_NAMES = frozenset({"consumer staples", "utilities", "health care"})

_BOOTSTRAP_CACHE_KEY = "etf_bootstrap_ohlcv_v1"
_BOOTSTRAP_TTL_SEC = 6 * 3600
_FUND_CACHE_KEY = "pfe_constituent_fundamentals_v1"
_FUND_TTL_SEC = 7 * 86400
_MIN_FLOW_HISTORY_DAYS = 15


def _safe_float(v: Any, digits: Optional[int] = None) -> Optional[float]:
    if v is None:
        return None
    try:
        fv = float(v)
        if np.isnan(fv) or np.isinf(fv):
            return None
        return round(fv, digits) if digits is not None else fv
    except (TypeError, ValueError):
        return None


def _rolling_z_last(series: pd.Series, window: int = 60, min_periods: int = 10) -> Optional[float]:
    s = pd.to_numeric(series, errors="coerce").dropna()
    if len(s) < min_periods:
        return None
    tail = s.tail(window)
    std = float(tail.std(ddof=0))
    if std <= 1e-12:
        return None
    return round((float(tail.iloc[-1]) - float(tail.mean())) / std, 3)


def _load_registry_groups(db: Session) -> Dict[str, Any]:
    """Builds sleeve groups and Bear/Bull counterpart pairs dynamically from `etf_universe_registry`."""
    universe = InstitutionalEtfClient.get_universe(db)
    sleeve_groups: Dict[str, List[str]] = {
        "GROWTH": [],
        "CYCLICAL": [],
        "SAFETY": [],
        "THEMATIC_ACTIVE": [],
        "CORE_INDEX": [],
    }
    bear_bull_pairs: List[Tuple[str, str]] = []
    seen_pairs: Set[Tuple[str, str]] = set()
    for tk, meta in universe.items():
        sl = str(meta.get("sleeve") or "").upper()
        if sl in sleeve_groups:
            sleeve_groups[sl].append(tk)
        counterpart = meta.get("pair_counterpart_ticker")
        lev = float(meta.get("leverage_factor") or 1.0)
        if counterpart and lev < 0:
            pair = (tk, str(counterpart).upper())
            if pair not in seen_pairs:
                seen_pairs.add(pair)
                bear_bull_pairs.append(pair)
    return {
        "universe": universe,
        "sleeve_groups": sleeve_groups,
        "bear_bull_pairs": bear_bull_pairs,
    }


def _load_defensive_gics_lookup(db: Optional[Session]) -> Tuple[Set[str], Set[str]]:
    """Queries `gics_industries` DB table for defensive sector/industry classifications."""
    def_sectors: Set[str] = set(_DEFENSIVE_SECTOR_NAMES)
    def_industries: Set[str] = set()
    if db is None:
        return def_sectors, def_industries
    try:
        rows = db.query(
            GicsIndustry.sector_name,
            GicsIndustry.industry_group_name,
            GicsIndustry.industry_name,
        ).all()
        for sec, grp, ind in rows:
            sec_l = (sec or "").strip().lower()
            grp_l = (grp or "").strip().lower()
            ind_l = (ind or "").strip().lower()
            if sec_l in _DEFENSIVE_SECTOR_NAMES:
                def_sectors.add(sec_l)
                if ind_l:
                    def_industries.add(ind_l)
            elif "insurance" in grp_l or "insurance" in ind_l or "telecommunication" in grp_l:
                if ind_l:
                    def_industries.add(ind_l)
    except Exception:
        pass
    return def_sectors, def_industries


def classify_eisman_bucket(
    beta_1y: Optional[float],
    rev_growth_yoy_pct: Optional[float],
    gross_margin_pct: Optional[float],
    forward_pe: Optional[float],
    sector_pe_p67: Optional[float],
    gics_sector: Optional[str],
    gics_industry: Optional[str],
    rev_vol_low: bool = False,
    defensive_sectors: Optional[Set[str]] = None,
    defensive_industries: Optional[Set[str]] = None,
) -> str:
    """
    Deterministic Eisman intra-sector Growth / Cyclical / Safety classifier
    driven strictly by database fundamentals, `gics_industries` & empirical beta.
    """
    sec_l = (gics_sector or "").strip().lower()
    ind_l = (gics_industry or "").strip().lower()
    def_secs = defensive_sectors if defensive_sectors is not None else _DEFENSIVE_SECTOR_NAMES
    def_inds = defensive_industries or set()
    is_defensive_gics = (
        sec_l in def_secs
        or ind_l in def_inds
        or "insurance" in ind_l
        or "exchange" in ind_l
    )

    if beta_1y is not None and beta_1y <= 0.80 and (rev_vol_low or is_defensive_gics):
        return "SAFETY"
    if (
        rev_growth_yoy_pct is not None
        and rev_growth_yoy_pct >= 12.0
        and (
            (gross_margin_pct is not None and gross_margin_pct >= 40.0)
            or (forward_pe is not None and sector_pe_p67 is not None and forward_pe >= sector_pe_p67)
        )
    ):
        return "GROWTH"
    return "CYCLICAL"


def _infer_rotation_regime(
    growth_z: Optional[float],
    cyclical_z: Optional[float],
    safety_z: Optional[float],
    bear_bull_ratio: Optional[float],
) -> str:
    """Initial deterministic regime tag (refined further in Phase 5B)."""
    gz = growth_z if growth_z is not None else 0.0
    cz = cyclical_z if cyclical_z is not None else 0.0
    sz = safety_z if safety_z is not None else 0.0
    if sz >= 1.25 and gz <= -0.5 and cz <= -0.5:
        return "FORCED_SAFETY_STAMPEDE"
    if bear_bull_ratio is not None and bear_bull_ratio >= 2.0 and (gz >= 0.3 or cz >= 0.3):
        return "POST_FLUSH_SNAPBACK"
    if cz >= 0.75 and cz > gz:
        return "CYCLICAL_BROADENING"
    if gz >= 0.5 and gz >= cz and sz <= 0.5:
        return "PASSIVE_GROWTH_GRIND"
    return "TRANSITION_MIXED"


class CapitalFlowsRotationEngine:
    """Computes sleeve flow Z-scores, leveraged EOD rebalance, PFE_5d, crowding, super-nodes & Eisman spreads."""

    @classmethod
    def _load_bootstrap_proxy_panel(cls, tickers: Optional[List[str]] = None) -> Tuple[pd.DataFrame, Optional[date]]:
        """
        Loads or fetches 90-day daily dollar-volume-weighted flow proxy matrix
        (`daily_return * close * volume`) for all active registry ETFs, cached 6h.
        """
        try:
            cached = StockCompressedStore.get_macro_liquidity_payload(
                _BOOTSTRAP_CACHE_KEY, max_age_seconds=_BOOTSTRAP_TTL_SEC
            )
            if cached and isinstance(cached.get("dates"), list) and isinstance(cached.get("proxy"), dict):
                df = pd.DataFrame(cached["proxy"], index=pd.to_datetime(cached["dates"]))
                as_of = df.index[-1].date() if not df.empty else None
                return df, as_of
        except Exception:
            pass

        dl_tickers = list(tickers) if tickers else list(InstitutionalEtfClient.get_universe().keys())
        try:
            px = yf.download(dl_tickers, period="6mo", interval="1d", progress=False, auto_adjust=True, threads=True)
        except Exception as exc:
            logger.warning(f"[CapitalFlows] Bootstrap OHLCV download error: {exc}")
            return pd.DataFrame(), None

        if px is None or px.empty or not isinstance(px.columns, pd.MultiIndex):
            return pd.DataFrame(), None

        close_df = px["Close"].dropna(how="all")
        vol_df = px["Volume"].reindex(close_df.index).fillna(0.0) if "Volume" in px.columns.levels[0] else pd.DataFrame(0.0, index=close_df.index, columns=close_df.columns)
        rets = close_df.pct_change()
        proxy_df = (rets * close_df * vol_df).replace([np.inf, -np.inf], np.nan).tail(90)

        try:
            payload = {
                "dates": [d.strftime("%Y-%m-%d") for d in proxy_df.index],
                "proxy": {
                    col: [round(float(x), 0) if pd.notna(x) else None for x in proxy_df[col].tolist()]
                    for col in proxy_df.columns
                },
            }
            StockCompressedStore.save_macro_liquidity_payload(_BOOTSTRAP_CACHE_KEY, payload)
        except Exception:
            pass

        as_of = proxy_df.index[-1].date() if not proxy_df.empty else None
        return proxy_df, as_of

    # -----------------------------------------------------------------------
    # 1. Sleeve Flow Aggregation & Z-Scores
    # -----------------------------------------------------------------------
    @classmethod
    def compute_sleeve_flow_scores(cls, db: Session) -> Dict[str, Any]:
        reg = _load_registry_groups(db)
        sleeve_groups: Dict[str, List[str]] = reg["sleeve_groups"]
        bear_bull_pairs: List[Tuple[str, str]] = reg["bear_bull_pairs"]
        bear_etfs = [p[0] for p in bear_bull_pairs]
        bull_etfs = [p[1] for p in bear_bull_pairs]

        # Count distinct trading dates with non-null net_flow_usd
        flow_dates_count = int(
            db.query(func.count(func.distinct(EtfDailyFlow.trade_date)))
            .filter(EtfDailyFlow.net_flow_usd.isnot(None))
            .scalar()
            or 0
        )

        # Latest row per ETF for AUM, EOD rebalance & trade_date
        latest_subq = (
            db.query(
                EtfDailyFlow.etf_ticker.label("tk"),
                func.max(EtfDailyFlow.trade_date).label("max_dt"),
            )
            .group_by(EtfDailyFlow.etf_ticker)
            .subquery()
        )
        latest_rows = (
            db.query(EtfDailyFlow)
            .join(
                latest_subq,
                (EtfDailyFlow.etf_ticker == latest_subq.c.tk)
                & (EtfDailyFlow.trade_date == latest_subq.c.max_dt),
            )
            .all()
        )

        etf_aums: Dict[str, float] = {}
        latest_trade_date: Optional[date] = None
        leveraged_eod_usd = 0.0
        for row in latest_rows:
            if row.aum_usd and row.aum_usd > 0:
                etf_aums[row.etf_ticker] = float(row.aum_usd)
            if float(row.leverage_factor or 1.0) != 1.0:
                leveraged_eod_usd += float(row.eod_rebalance_usd or 0.0)
            if latest_trade_date is None or (row.trade_date and row.trade_date > latest_trade_date):
                latest_trade_date = row.trade_date

        etf_5d_flows: Dict[str, float] = {}
        sleeve_metrics: Dict[str, Dict[str, Optional[float]]] = {}
        flow_mode = "TRUE_CREATION_REDEMPTION"
        warmup_days_remaining = 0
        bear_bull_ratio: Optional[float] = None

        if flow_dates_count >= _MIN_FLOW_HISTORY_DAYS:
            all_rows = (
                db.query(EtfDailyFlow.trade_date, EtfDailyFlow.etf_ticker, EtfDailyFlow.net_flow_usd)
                .filter(EtfDailyFlow.net_flow_usd.isnot(None))
                .order_by(EtfDailyFlow.trade_date.asc())
                .all()
            )
            flow_df = pd.DataFrame(all_rows, columns=["trade_date", "etf_ticker", "net_flow_usd"]).pivot_table(
                index="trade_date", columns="etf_ticker", values="net_flow_usd", aggfunc="last"
            ).sort_index()
            etf_5d_flows = {
                col: round(float(flow_df[col].dropna().tail(5).sum()), 2)
                for col in flow_df.columns
            }
        else:
            flow_mode = "BOOTSTRAP_PRICE_PROXY"
            warmup_days_remaining = max(0, _MIN_FLOW_HISTORY_DAYS - flow_dates_count)
            flow_df, proxy_date = cls._load_bootstrap_proxy_panel(tickers=list(reg["universe"].keys()))
            if latest_trade_date is None:
                latest_trade_date = proxy_date
            if not flow_df.empty:
                etf_5d_flows = {
                    col: round(float(flow_df[col].dropna().tail(5).sum()), 2)
                    for col in flow_df.columns
                }

        if not flow_df.empty:
            for sleeve_name, members in sleeve_groups.items():
                cols = [c for c in members if c in flow_df.columns]
                if not cols:
                    sleeve_metrics[sleeve_name] = {
                        "flow_5d_bn": None,
                        "flow_20d_bn": None,
                        "z_5d": None,
                        "z_20d": None,
                    }
                    continue
                daily_sum = flow_df[cols].fillna(0.0).sum(axis=1)
                roll_5 = daily_sum.rolling(5, min_periods=1).sum()
                roll_20 = daily_sum.rolling(20, min_periods=5).sum()
                sleeve_metrics[sleeve_name] = {
                    "flow_5d_bn": _safe_float(float(roll_5.iloc[-1]) / 1e9, 3),
                    "flow_20d_bn": _safe_float(float(roll_20.iloc[-1]) / 1e9, 3) if pd.notna(roll_20.iloc[-1]) else None,
                    "z_5d": _rolling_z_last(roll_5, window=60, min_periods=10),
                    "z_20d": _rolling_z_last(roll_20, window=60, min_periods=15),
                }

            # Bear/Bull Capitulation Ratio derived dynamically from DB pair_counterpart_ticker
            bear_5d_sum = sum(max(0.0, float(etf_5d_flows.get(t, 0.0))) for t in bear_etfs)
            bull_5d_sum = sum(max(0.0, float(etf_5d_flows.get(t, 0.0))) for t in bull_etfs)
            if bull_5d_sum > 0 and bear_5d_sum > 0:
                bear_bull_ratio = round(bear_5d_sum / bull_5d_sum, 3)
            else:
                bear_aum = sum(float(etf_aums.get(t, 0.0)) for t in bear_etfs)
                bull_aum = sum(float(etf_aums.get(t, 0.0)) for t in bull_etfs)
                if bull_aum > 0:
                    bear_bull_ratio = round(bear_aum / bull_aum, 3)

        them_z = (sleeve_metrics.get("THEMATIC_ACTIVE") or {}).get("z_5d")
        core_z = (sleeve_metrics.get("CORE_INDEX") or {}).get("z_5d")
        thematic_vs_core_div_z = (
            round(float(them_z) - float(core_z), 3)
            if (them_z is not None and core_z is not None)
            else None
        )

        return {
            "as_of_date": latest_trade_date or datetime.now(timezone.utc).date(),
            "flow_mode": flow_mode,
            "flow_history_days": flow_dates_count,
            "warmup_days_remaining": warmup_days_remaining,
            "sleeves": sleeve_metrics,
            "growth_flow_z_5d": (sleeve_metrics.get("GROWTH") or {}).get("z_5d"),
            "cyclical_flow_z_5d": (sleeve_metrics.get("CYCLICAL") or {}).get("z_5d"),
            "safety_flow_z_5d": (sleeve_metrics.get("SAFETY") or {}).get("z_5d"),
            "thematic_vs_core_div_z": thematic_vs_core_div_z,
            "leveraged_eod_rebalance_bn": round(leveraged_eod_usd / 1e9, 4),
            "bear_bull_flow_ratio": bear_bull_ratio,
            "etf_5d_flows": etf_5d_flows,
            "etf_aums": etf_aums,
        }

    # -----------------------------------------------------------------------
    # 2. Stock-Level PFE_5d, Structural Crowding & Super-Nodes
    # -----------------------------------------------------------------------
    @classmethod
    def _load_constituent_fundamentals(cls, tickers: List[str], db: Session) -> Dict[str, Dict[str, Any]]:
        out: Dict[str, Dict[str, Any]] = {}
        # 1. Seed from DB StockFundamentalsCache
        if tickers:
            db_rows = (
                db.query(StockFundamentalsCache)
                .filter(StockFundamentalsCache.ticker.in_(tickers))
                .all()
            )
            gics_sector_map = {
                r.industry_name.lower(): r.sector_name
                for r in db.query(GicsIndustry.industry_name, GicsIndustry.sector_name).all()
                if r.industry_name
            }
            for r in db_rows:
                ind = r.gics_industry or ""
                out[r.ticker.upper()] = {
                    "sector": gics_sector_map.get(ind.lower()),
                    "industry": ind,
                    "market_cap_usd": float(r.market_cap_bn) * 1e9 if r.market_cap_bn else None,
                    "free_float_cap_usd": float(r.market_cap_bn) * 1e9 if r.market_cap_bn else None,
                    "beta_1y": _safe_float(r.beta, 2),
                    "rev_growth_yoy_pct": _safe_float(r.rev_growth_yoy_pct, 2),
                    "gross_margin_pct": _safe_float(r.gross_margin_pct, 2),
                    "forward_pe": _safe_float(r.pe_ratio, 2),
                }

        # 2. Seed from compressed 7-day fundamentals cache
        cached_map: Dict[str, Any] = {}
        try:
            loaded = StockCompressedStore.get_macro_liquidity_payload(_FUND_CACHE_KEY, max_age_seconds=_FUND_TTL_SEC)
            if isinstance(loaded, dict):
                cached_map = loaded
                for tk, vals in loaded.items():
                    if tk in tickers and isinstance(vals, dict):
                        out[tk] = {**out.get(tk, {}), **{k: v for k, v in vals.items() if v is not None}}
        except Exception:
            pass

        missing = [tk for tk in tickers if not out.get(tk, {}).get("free_float_cap_usd")][:60]
        if missing:
            def _fetch_one(tk: str) -> Tuple[str, Dict[str, Any]]:
                try:
                    info = yf.Ticker(tk).info or {}
                    mcap = _safe_float(info.get("marketCap"))
                    float_sh = _safe_float(info.get("floatShares"))
                    px = _safe_float(info.get("currentPrice") or info.get("regularMarketPrice") or info.get("previousClose"))
                    ff_cap = (float_sh * px) if (float_sh and px) else mcap
                    rev_g = _safe_float(info.get("revenueGrowth"))
                    gm = _safe_float(info.get("grossMargins"))
                    return tk, {
                        "sector": info.get("sector"),
                        "industry": info.get("industry"),
                        "market_cap_usd": mcap,
                        "free_float_cap_usd": ff_cap,
                        "beta_1y": _safe_float(info.get("beta"), 2),
                        "rev_growth_yoy_pct": round(rev_g * 100.0, 2) if rev_g is not None else None,
                        "gross_margin_pct": round(gm * 100.0, 2) if gm is not None else None,
                        "forward_pe": _safe_float(info.get("forwardPE"), 2),
                    }
                except Exception:
                    return tk, {}

            updated = False
            with ThreadPoolExecutor(max_workers=8) as pool:
                futs = {pool.submit(_fetch_one, tk): tk for tk in missing}
                for fut in as_completed(futs):
                    tk, rec = fut.result()
                    if rec:
                        out[tk] = {**out.get(tk, {}), **{k: v for k, v in rec.items() if v is not None}}
                        cached_map[tk] = rec
                        updated = True
            if updated:
                try:
                    StockCompressedStore.save_macro_liquidity_payload(_FUND_CACHE_KEY, cached_map)
                except Exception:
                    pass

        return out

    @classmethod
    def compute_weight_drift(
        cls,
        db: Session,
        stock_tickers: List[str],
        etf_aums: Optional[Dict[str, float]] = None,
        as_of_date: Optional[date] = None,
    ) -> Dict[str, Dict[str, Any]]:
        """
        Computes 4-week (>=28d) and 12-week (>=84d) AUM-weighted constituent index weight drift
        in basis points from historical weekly snapshots in `etf_constituent_weights`.
        Returns `None` with `drift_status: "WARMING_UP"` when <28 days of history exist.
        """
        if not stock_tickers:
            return {}
        clean_tks = sorted({str(t).strip().upper() for t in stock_tickers if t})
        q = db.query(
            EtfConstituentWeight.stock_ticker,
            EtfConstituentWeight.etf_ticker,
            EtfConstituentWeight.as_of_date,
            EtfConstituentWeight.weight_pct,
        ).filter(EtfConstituentWeight.stock_ticker.in_(clean_tks))
        if as_of_date is not None:
            q = q.filter(EtfConstituentWeight.as_of_date <= as_of_date)
        rows = q.order_by(EtfConstituentWeight.as_of_date.desc()).all()

        # Group: stock -> etf -> list[(date, weight_pct)] sorted descending
        hist: Dict[str, Dict[str, List[Tuple[date, float]]]] = {}
        for st, etf, dt, wt in rows:
            if dt is None or wt is None:
                continue
            hist.setdefault(st, {}).setdefault(etf, []).append((dt, float(wt)))

        aum_map = etf_aums or {}
        out: Dict[str, Dict[str, Any]] = {}
        for tk in clean_tks:
            etf_hist = hist.get(tk) or {}
            deltas_4w: List[Tuple[str, float]] = []
            deltas_12w: List[Tuple[str, float]] = []
            for etf, pts in etf_hist.items():
                if len(pts) < 2:
                    continue
                t_now, w_now = pts[0]
                cutoff_4w = t_now - timedelta(days=28)
                cutoff_12w = t_now - timedelta(days=84)
                pt_4w = next((p for p in pts[1:] if p[0] <= cutoff_4w), None)
                pt_12w = next((p for p in pts[1:] if p[0] <= cutoff_12w), None)
                if pt_4w is not None:
                    deltas_4w.append((etf, w_now - pt_4w[1]))
                if pt_12w is not None:
                    deltas_12w.append((etf, w_now - pt_12w[1]))

            def _agg_bps(deltas: List[Tuple[str, float]]) -> Optional[float]:
                if not deltas:
                    return None
                aum_total = sum(float(aum_map.get(e) or 0.0) for e, _ in deltas if float(aum_map.get(e) or 0.0) > 0)
                if aum_total > 0 and all(float(aum_map.get(e) or 0.0) > 0 for e, _ in deltas):
                    weighted_delta_pct = sum((float(aum_map[e]) / aum_total) * d for e, d in deltas)
                else:
                    weighted_delta_pct = sum(d for _, d in deltas)
                return round(weighted_delta_pct * 100.0, 2)

            d4 = _agg_bps(deltas_4w)
            d12 = _agg_bps(deltas_12w)
            if d4 is None and d12 is None:
                status = "WARMING_UP"
            elif d12 is not None:
                status = "ACTIVE_12W"
            else:
                status = "ACTIVE_4W"

            out[tk] = {
                "weight_drift_4w_bps": d4,
                "weight_drift_12w_bps": d12,
                "drift_status": status,
            }
        return out

    @classmethod
    def compute_stock_pfe_and_crowding(
        cls,
        db: Session,
        etf_5d_flows: Dict[str, float],
        etf_aums: Dict[str, float],
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
        universe = InstitutionalEtfClient.get_universe(db)
        # Load latest snapshot date per equity ETF
        latest_wt_subq = (
            db.query(
                EtfConstituentWeight.etf_ticker.label("tk"),
                func.max(EtfConstituentWeight.as_of_date).label("max_dt"),
            )
            .group_by(EtfConstituentWeight.etf_ticker)
            .subquery()
        )
        wt_rows = (
            db.query(EtfConstituentWeight)
            .join(
                latest_wt_subq,
                (EtfConstituentWeight.etf_ticker == latest_wt_subq.c.tk)
                & (EtfConstituentWeight.as_of_date == latest_wt_subq.c.max_dt),
            )
            .all()
        )
        if not wt_rows:
            return [], [], [], []

        # Aggregate holdings per stock (excluding leveraged/inverse swap funds & bond/cash ETFs)
        by_stock: Dict[str, List[Dict[str, Any]]] = {}
        for r in wt_rows:
            emeta = universe.get(r.etf_ticker)
            if not emeta or not emeta.get("has_equity_holdings"):
                continue
            by_stock.setdefault(r.stock_ticker, []).append({
                "etf_ticker": r.etf_ticker,
                "sleeve": emeta["sleeve"],
                "weight_pct": float(r.weight_pct or 0.0),
                "etf_flow_5d": float(etf_5d_flows.get(r.etf_ticker, 0.0)),
                "etf_aum": float(etf_aums.get(r.etf_ticker, 0.0)),
            })

        # Keep stocks held by >= 2 tracked ETFs
        candidates = {tk: hs for tk, hs in by_stock.items() if len(hs) >= 2}
        if not candidates:
            return [], [], [], []

        # Rank top ~120 candidates by overlap & total ETF dollar footprint
        ranked_tickers = sorted(
            candidates.keys(),
            key=lambda tk: (
                sum(1 for h in candidates[tk] if h["weight_pct"] >= 2.0),
                len(candidates[tk]),
                sum((h["weight_pct"] / 100.0) * h["etf_aum"] for h in candidates[tk]),
            ),
            reverse=True,
        )[:120]

        # Single batched OHLCV download for ADV_20d, 20D return & empirical 60D beta vs SPY
        dl_tickers = list(dict.fromkeys(ranked_tickers + ["SPY"]))
        adv_20d_map: Dict[str, float] = {}
        ret_20d_map: Dict[str, float] = {}
        beta_60d_map: Dict[str, float] = {}
        try:
            px = yf.download(dl_tickers, period="4mo", interval="1d", progress=False, auto_adjust=True, threads=True)
            if px is not None and not px.empty and isinstance(px.columns, pd.MultiIndex):
                c_df = px["Close"]
                v_df = px["Volume"] if "Volume" in px.columns.levels[0] else pd.DataFrame()
                rets = c_df.pct_change()
                spy_r = rets["SPY"].dropna().tail(60) if "SPY" in rets.columns else pd.Series(dtype=float)
                spy_var = float(spy_r.var(ddof=0)) if len(spy_r) >= 20 else 0.0
                for tk in ranked_tickers:
                    if tk in c_df.columns:
                        cs = c_df[tk].dropna()
                        if len(cs) >= 21 and float(cs.iloc[-21]) > 0:
                            ret_20d_map[tk] = round(((float(cs.iloc[-1]) / float(cs.iloc[-21])) - 1.0) * 100.0, 2)
                        if not v_df.empty and tk in v_df.columns:
                            dv = (cs * v_df[tk].reindex(cs.index)).dropna().tail(20)
                            if not dv.empty and float(dv.mean()) > 0:
                                adv_20d_map[tk] = float(dv.mean())
                    if spy_var > 1e-10 and tk in rets.columns:
                        aligned = pd.concat([rets[tk], spy_r], axis=1).dropna().tail(60)
                        if len(aligned) >= 20:
                            cov = float(aligned.iloc[:, 0].cov(aligned.iloc[:, 1]))
                            beta_60d_map[tk] = round(cov / spy_var, 2)
        except Exception as exc:
            logger.warning(f"[CapitalFlows] Constituent ADV download note: {exc}")

        fund_map = cls._load_constituent_fundamentals(ranked_tickers, db)
        drift_map = cls.compute_weight_drift(db, ranked_tickers, etf_aums=etf_aums)

        records: List[Dict[str, Any]] = []
        for tk in ranked_tickers:
            holdings = candidates[tk]
            implied_5d_flow = sum((h["weight_pct"] / 100.0) * h["etf_flow_5d"] for h in holdings)
            etf_owned_usd = sum((h["weight_pct"] / 100.0) * h["etf_aum"] for h in holdings)
            overlap_2pct = sum(1 for h in holdings if h["weight_pct"] >= 2.0)
            sleeves_held = sorted({h["sleeve"] for h in holdings})

            adv_20d = adv_20d_map.get(tk)
            pfe_5d_pct_adv = (
                round((implied_5d_flow / (5.0 * adv_20d)) * 100.0, 3)
                if (adv_20d and adv_20d > 0)
                else None
            )

            finfo = fund_map.get(tk) or {}
            dinfo = drift_map.get(tk) or {"weight_drift_4w_bps": None, "weight_drift_12w_bps": None, "drift_status": "WARMING_UP"}
            ff_cap = finfo.get("free_float_cap_usd")
            crowd_ratio_pct = (
                round((etf_owned_usd / ff_cap) * 100.0, 2)
                if (ff_cap and ff_cap > 0)
                else None
            )

            is_super_node = bool(
                overlap_2pct >= 3
                or (crowd_ratio_pct is not None and crowd_ratio_pct >= 20.0 and len(sleeves_held) >= 2)
            )
            beta_use = finfo.get("beta_1y") if finfo.get("beta_1y") is not None else beta_60d_map.get(tk)

            records.append({
                "ticker": tk,
                "holding_etf_count": len(holdings),
                "overlap_count_2pct": overlap_2pct,
                "sleeves_held": sleeves_held,
                "top_etfs": [
                    {"etf": h["etf_ticker"], "weight_pct": round(h["weight_pct"], 2), "sleeve": h["sleeve"]}
                    for h in sorted(holdings, key=lambda x: x["weight_pct"], reverse=True)[:5]
                ],
                "implied_5d_etf_flow_usd": round(implied_5d_flow, 2),
                "adv_20d_usd": round(adv_20d, 2) if adv_20d else None,
                "pfe_5d_pct_adv": pfe_5d_pct_adv,
                "etf_owned_usd": round(etf_owned_usd, 2),
                "crowd_ratio_pct": crowd_ratio_pct,
                "weight_drift_4w_bps": dinfo["weight_drift_4w_bps"],
                "weight_drift_12w_bps": dinfo["weight_drift_12w_bps"],
                "drift_status": dinfo["drift_status"],
                "is_super_node": is_super_node,
                "ret_20d_pct": ret_20d_map.get(tk),
                "beta_1y": beta_use,
                "sector": finfo.get("sector"),
                "industry": finfo.get("industry"),
                "rev_growth_yoy_pct": finfo.get("rev_growth_yoy_pct"),
                "gross_margin_pct": finfo.get("gross_margin_pct"),
                "forward_pe": finfo.get("forward_pe"),
            })

        # Populate Eisman taxonomy cleanly before slicing
        cls.classify_eisman_taxonomy_and_spreads(db, records)

        pfe_valid = [r for r in records if r["pfe_5d_pct_adv"] is not None]
        pfe_leaders = sorted(pfe_valid, key=lambda r: float(r["pfe_5d_pct_adv"]), reverse=True)[:30]
        crowded_exits = sorted(
            pfe_valid,
            key=lambda r: (float(r["pfe_5d_pct_adv"]), -(float(r["crowd_ratio_pct"] or 0.0))),
        )[:30]
        super_nodes = sorted(
            [r for r in records if r["is_super_node"]],
            key=lambda r: (r["overlap_count_2pct"], float(r["crowd_ratio_pct"] or 0.0)),
            reverse=True,
        )[:30]

        return records, pfe_leaders, crowded_exits, super_nodes

    # -----------------------------------------------------------------------
    # 3. Deterministic Eisman Intra-Sector Taxonomy & Spreads
    # -----------------------------------------------------------------------
    @classmethod
    def classify_eisman_taxonomy_and_spreads(
        cls,
        db: Session,
        stock_records: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        if not stock_records:
            return []

        # Compute 67th percentile forward P/E within each GICS sector
        pe_by_sector: Dict[str, List[float]] = {}
        for r in stock_records:
            sec = r.get("sector") or "Unclassified"
            if r.get("forward_pe") and r["forward_pe"] > 0:
                pe_by_sector.setdefault(sec, []).append(float(r["forward_pe"]))
        pe_p67_map = {
            sec: float(np.percentile(vals, 67))
            for sec, vals in pe_by_sector.items()
            if len(vals) >= 3
        }

        def_sectors, def_industries = _load_defensive_gics_lookup(db)
        bucket_rets: Dict[str, Dict[str, List[float]]] = {}
        for r in stock_records:
            sec = r.get("sector") or "Unclassified"
            bucket = classify_eisman_bucket(
                beta_1y=r.get("beta_1y"),
                rev_growth_yoy_pct=r.get("rev_growth_yoy_pct"),
                gross_margin_pct=r.get("gross_margin_pct"),
                forward_pe=r.get("forward_pe"),
                sector_pe_p67=pe_p67_map.get(sec),
                gics_sector=sec,
                gics_industry=r.get("industry"),
                defensive_sectors=def_sectors,
                defensive_industries=def_industries,
            )
            r["eisman_bucket"] = bucket
            if r.get("ret_20d_pct") is not None:
                bucket_rets.setdefault(sec, {}).setdefault(bucket, []).append(float(r["ret_20d_pct"]))

        spreads: List[Dict[str, Any]] = []
        for sec, bmap in sorted(bucket_rets.items()):
            saf_r = float(np.mean(bmap["SAFETY"])) if bmap.get("SAFETY") else None
            gro_r = float(np.mean(bmap["GROWTH"])) if bmap.get("GROWTH") else None
            cyc_r = float(np.mean(bmap["CYCLICAL"])) if bmap.get("CYCLICAL") else None
            if saf_r is None and gro_r is None and cyc_r is None:
                continue
            spreads.append({
                "sector": sec,
                "safety_20d_pct": _safe_float(saf_r, 2),
                "growth_20d_pct": _safe_float(gro_r, 2),
                "cyclical_20d_pct": _safe_float(cyc_r, 2),
                "safety_vs_cyclical_20d_pct": round(saf_r - cyc_r, 2) if (saf_r is not None and cyc_r is not None) else None,
                "safety_vs_growth_20d_pct": round(saf_r - gro_r, 2) if (saf_r is not None and gro_r is not None) else None,
                "counts": {k: len(v) for k, v in bmap.items()},
            })
        return spreads

    # -----------------------------------------------------------------------
    # 4. Snapshot Builder & ZLIB + Semantic Hash Persistence
    # -----------------------------------------------------------------------
    @classmethod
    def compute_and_persist_snapshot(cls, db: Session) -> Dict[str, Any]:
        sleeve_res = cls.compute_sleeve_flow_scores(db)
        as_of: date = sleeve_res["as_of_date"]

        records, pfe_leaders, crowded_exits, super_nodes = cls.compute_stock_pfe_and_crowding(
            db,
            etf_5d_flows=sleeve_res["etf_5d_flows"],
            etf_aums=sleeve_res["etf_aums"],
        )
        intra_sector_spreads = cls.classify_eisman_taxonomy_and_spreads(db, records)

        rotation_regime = _infer_rotation_regime(
            growth_z=sleeve_res["growth_flow_z_5d"],
            cyclical_z=sleeve_res["cyclical_flow_z_5d"],
            safety_z=sleeve_res["safety_flow_z_5d"],
            bear_bull_ratio=sleeve_res["bear_bull_flow_ratio"],
        )

        blob_payload = {
            "as_of_date": as_of.isoformat(),
            "flow_mode": sleeve_res["flow_mode"],
            "flow_history_days": sleeve_res["flow_history_days"],
            "warmup_days_remaining": sleeve_res["warmup_days_remaining"],
            "rotation_regime": rotation_regime,
            "sleeves": sleeve_res["sleeves"],
            "pfe_leaders": pfe_leaders,
            "crowded_exits": crowded_exits,
            "super_nodes": super_nodes,
            "intra_sector_spreads": intra_sector_spreads,
            "constituents_evaluated": len(records),
        }
        sem_hash = compute_semantic_hash(blob_payload)
        compressed = zlib.compress(json.dumps(blob_payload, separators=(",", ":"), default=str).encode("utf-8"), level=6)

        existing = db.query(CapitalFlowSnapshot).filter(CapitalFlowSnapshot.as_of_date == as_of).first()
        today_utc = datetime.now(timezone.utc).date()
        persisted = False
        if existing is None:
            db.add(
                CapitalFlowSnapshot(
                    as_of_date=as_of,
                    rotation_regime=rotation_regime,
                    growth_flow_z_5d=sleeve_res["growth_flow_z_5d"],
                    cyclical_flow_z_5d=sleeve_res["cyclical_flow_z_5d"],
                    safety_flow_z_5d=sleeve_res["safety_flow_z_5d"],
                    thematic_vs_core_div_z=sleeve_res["thematic_vs_core_div_z"],
                    leveraged_eod_rebalance_bn=sleeve_res["leveraged_eod_rebalance_bn"],
                    bear_bull_flow_ratio=sleeve_res["bear_bull_flow_ratio"],
                    payload_zlib=compressed,
                    semantic_hash=sem_hash,
                )
            )
            db.commit()
            persisted = True
        elif as_of >= today_utc and existing.semantic_hash != sem_hash:
            # historical_policy.py: settled past dates (< today_utc) are immutable
            existing.rotation_regime = rotation_regime
            existing.growth_flow_z_5d = sleeve_res["growth_flow_z_5d"]
            existing.cyclical_flow_z_5d = sleeve_res["cyclical_flow_z_5d"]
            existing.safety_flow_z_5d = sleeve_res["safety_flow_z_5d"]
            existing.thematic_vs_core_div_z = sleeve_res["thematic_vs_core_div_z"]
            existing.leveraged_eod_rebalance_bn = sleeve_res["leveraged_eod_rebalance_bn"]
            existing.bear_bull_flow_ratio = sleeve_res["bear_bull_flow_ratio"]
            existing.payload_zlib = compressed
            existing.semantic_hash = sem_hash
            db.commit()
            persisted = True

        return {
            **blob_payload,
            "growth_flow_z_5d": sleeve_res["growth_flow_z_5d"],
            "cyclical_flow_z_5d": sleeve_res["cyclical_flow_z_5d"],
            "safety_flow_z_5d": sleeve_res["safety_flow_z_5d"],
            "thematic_vs_core_div_z": sleeve_res["thematic_vs_core_div_z"],
            "leveraged_eod_rebalance_bn": sleeve_res["leveraged_eod_rebalance_bn"],
            "bear_bull_flow_ratio": sleeve_res["bear_bull_flow_ratio"],
            "semantic_hash": sem_hash,
            "persisted": persisted,
        }
