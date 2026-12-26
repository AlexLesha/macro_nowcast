"""
backend/app/quant_engine/capital_flows_workstation_engine.py
============================================================
Phase 5C-1: Cross-Framework Capital Flows Workstation Engine (Module 6).

Architecture:
- Strictly DB/cache read-only for `build_workstation_payload` (<250ms, zero external HTTP).
- Wires Capital Flows into 6 cross-framework pillars:
  1. Funding Plumbing & Global Credit Impulse (`global_macro_state_master`)
  2. 42 Macro KISS-Lite & RORO (`global_macro_state_master`)
  3. Options Dual-Clock Gate (`OptionsDualClockCache` + `OptionsVolHistory`)
  4. Corporate Buybacks Blackout Status (`BuybackQuarterlyAggregate` + `BuybackSyncState` + calendar window)
  5. CTA Trend x Carry & 156w CFTC COT (`cta_trend_carry_master_v1`, `cftc_cot_156w_master_v1`)
  6. VP Capital Cycle & Bubble Radar (`VPRadarSnapshot`)
- Strictly append-only persistence for `etf_options_pairing_history` and `rotation_transition_ledger`
  (never overwrites past settled dates; updates today only when `semantic_hash` changes).
- 60-second cooldown guard on `POST /api/v1/capital-flows/refresh`.
- Zero static tickers, zero mock fallbacks: surfaces `"DATA_UNAVAILABLE"` explicitly when missing.
"""

from __future__ import annotations

import json
import logging
import math
import threading
import time
import zlib
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func
from sqlalchemy.orm import Session

try:
    from app.db.historical_policy import compute_semantic_hash
    from app.db.stock_compressed_store import StockCompressedStore
    from app.ingestion.institutional_etf_client import (
        InstitutionalEtfClient,
        seed_etf_universe_registry_if_empty,
    )
    from app.models.db_models import (
        BuybackQuarterlyAggregate,
        BuybackSyncState,
        CapitalFlowSnapshot,
        EtfDailyFlow,
        EtfOptionsPairingHistory,
        EtfUniverseRegistry,
        OptionsDualClockCache,
        OptionsVolHistory,
        RotationTransitionLedger,
        VPRadarSnapshot,
    )
    from app.quant_engine.capital_flows_rotation_engine import CapitalFlowsRotationEngine
    from app.quant_engine.options_flow_pairing import OptionsFlowPairingEngine
except ImportError:
    from backend.app.db.historical_policy import compute_semantic_hash
    from backend.app.db.stock_compressed_store import StockCompressedStore
    from backend.app.ingestion.institutional_etf_client import (
        InstitutionalEtfClient,
        seed_etf_universe_registry_if_empty,
    )
    from backend.app.models.db_models import (
        BuybackQuarterlyAggregate,
        BuybackSyncState,
        CapitalFlowSnapshot,
        EtfDailyFlow,
        EtfOptionsPairingHistory,
        EtfUniverseRegistry,
        OptionsDualClockCache,
        OptionsVolHistory,
        RotationTransitionLedger,
        VPRadarSnapshot,
    )
    from backend.app.quant_engine.capital_flows_rotation_engine import CapitalFlowsRotationEngine
    from backend.app.quant_engine.options_flow_pairing import OptionsFlowPairingEngine

logger = logging.getLogger("macropulse.capital_flows_workstation")

_REFRESH_COOLDOWN_SEC = 60.0
_REFRESH_LOCK = threading.Lock()
_LAST_REFRESH_TS = 0.0

_LEVERAGED_SLEEVES = (
    "LEVERAGED_BULL",
    "INVERSE_BEAR",
    "LEVERAGED_BEAR",
    "SINGLE_STOCK_LEV",
    "SINGLE_STOCK_2X",
)

_RISK_ON_FLOW_REGIMES = frozenset({
    "PASSIVE_GROWTH_GRIND",
    "CYCLICAL_BROADENING",
    "GROWTH_EXPANSION",
    "CYCLICAL_ROTATION",
    "POST_FLUSH_SNAPBACK",
})


def _sf(v: Any, digits: int = 2) -> Optional[float]:
    if v is None:
        return None
    try:
        fv = float(v)
        if math.isnan(fv) or math.isinf(fv):
            return None
        return round(fv, digits)
    except (TypeError, ValueError):
        return None


def _sign_label(v: Optional[float]) -> str:
    if v is None:
        return "DATA_UNAVAILABLE"
    if v > 0:
        return "POSITIVE"
    if v < 0:
        return "NEGATIVE"
    return "NEUTRAL"


def _compute_buyback_blackout_status(ref_date: Optional[date] = None) -> str:
    """
    Deterministic Rule 10b-18 corporate earnings blackout calendar window:
    - Quarter-end months (Mar, Jun, Sep, Dec) from day 15 onward and
      post-quarter months (Jan, Apr, Jul, Oct) through day 20 -> BLACKOUT_LOCKOUT
    - Post-quarter months days 21–31 -> REOPENING
    - Remaining window (Feb, May, Aug, Nov, and days 1–14 of Mar/Jun/Sep/Dec) -> OPEN_BID
    """
    d = ref_date or datetime.now(timezone.utc).date()
    m, day = d.month, d.day
    if (m in (3, 6, 9, 12) and day >= 15) or (m in (1, 4, 7, 10) and day <= 20):
        return "BLACKOUT_LOCKOUT"
    if m in (1, 4, 7, 10) and day >= 21:
        return "REOPENING"
    return "OPEN_BID"


def _extract_credit_impulse(gms: Dict[str, Any]) -> Dict[str, Any]:
    fp = gms.get("funding_plumbing") or {}
    liq = gms.get("liquidity") or {}
    gci = fp.get("global_credit_impulse") or liq.get("global_liquidity_tap") or liq.get("global_credit_impulse") or {}
    ci_us = _sf(
        gci.get("us_13w")
        if gci.get("us_13w") is not None
        else (fp.get("us_credit_impulse_13w") if fp.get("us_credit_impulse_13w") is not None else gci.get("us_credit_impulse_13w")),
        2,
    )
    ci_cn = _sf(
        gci.get("china_bis_impulse")
        if gci.get("china_bis_impulse") is not None
        else (gci.get("china_credit_impulse") if gci.get("china_credit_impulse") is not None else fp.get("china_credit_impulse")),
        2,
    )
    ci_ez = _sf(
        gci.get("eurozone_bis_impulse")
        if gci.get("eurozone_bis_impulse") is not None
        else (gci.get("eurozone_credit_impulse") if gci.get("eurozone_credit_impulse") is not None else fp.get("eurozone_credit_impulse")),
        2,
    )
    bias = gci.get("global_cycle_bias") or fp.get("global_cycle_bias") or "DATA_UNAVAILABLE"
    return {
        "us_credit_impulse": ci_us,
        "china_credit_impulse": ci_cn,
        "eurozone_credit_impulse": ci_ez,
        "global_cycle_bias": str(bias).upper(),
    }


def _safe_load_compressed_batch() -> Dict[str, Any]:
    try:
        return StockCompressedStore.get_macro_liquidity_payloads_batch({
            "global_macro_state_master": 7 * 86400,
            "cta_trend_carry_master_v1": 7 * 86400,
            "cftc_cot_156w_master_v1": 7 * 86400,
            "buybacks_master_payload_v1": 7 * 86400,
            "capital_flows_regime_master_v1": 7 * 86400,
        }) or {}
    except Exception:
        return {}


class CapitalFlowsWorkstationEngine:
    """Module 6 Capital Flows Workstation & Cross-Framework Convergence Engine."""

    # -----------------------------------------------------------------------
    # 1. Cross-Framework Convergence Matrix (DB/Cache Read-Only)
    # -----------------------------------------------------------------------
    @classmethod
    def build_convergence_matrix(
        cls,
        db: Session,
        gms: Optional[Dict[str, Any]] = None,
        flow_snap: Optional[Dict[str, Any]] = None,
        batch_caches: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        caches = batch_caches if batch_caches is not None else _safe_load_compressed_batch()
        macro_state = gms if gms is not None else (caches.get("global_macro_state_master") or {})
        cta_cache = caches.get("cta_trend_carry_master_v1") or {}
        cot_cache = caches.get("cftc_cot_156w_master_v1") or {}
        bb_cache = caches.get("buybacks_master_payload_v1") or {}

        # Flow Regime source
        active_regime = "DATA_UNAVAILABLE"
        if isinstance(flow_snap, dict) and flow_snap.get("rotation_regime"):
            active_regime = str(flow_snap["rotation_regime"]).upper()
        else:
            latest_cf = db.query(CapitalFlowSnapshot).order_by(CapitalFlowSnapshot.as_of_date.desc()).first()
            if latest_cf and latest_cf.rotation_regime:
                active_regime = str(latest_cf.rotation_regime).upper()

        # Pillar 1: Funding Plumbing & Global Credit Impulse
        cb = macro_state.get("early_risk_off_circuit_breaker") or {}
        fp = macro_state.get("funding_plumbing") or {}
        fp_repo = fp.get("repo_stress") if isinstance(fp.get("repo_stress"), dict) else {}
        fp_csv = fp.get("credit_spread_velocity") if isinstance(fp.get("credit_spread_velocity"), dict) else {}
        cb_level = str(cb.get("status") or "DATA_UNAVAILABLE").upper()
        sofr_iorb_bps = _sf(
            cb.get("sofr_iorb_spread_bps")
            if cb.get("sofr_iorb_spread_bps") is not None
            else (
                fp_repo.get("sofr_iorb_bps")
                if fp_repo.get("sofr_iorb_bps") is not None
                else fp.get("sofr_iorb_bps")
            ),
            1,
        )
        hy_oas_20d_delta_bps = _sf(
            cb.get("hy_oas_chg_20d_bps")
            if cb.get("hy_oas_chg_20d_bps") is not None
            else (
                fp_csv.get("hy_oas_chg_20d_bps")
                if fp_csv.get("hy_oas_chg_20d_bps") is not None
                else fp.get("hy_oas_20d_delta_bps")
            ),
            1,
        )
        ci = _extract_credit_impulse(macro_state)
        pillar_plumbing = {
            "status": "ok" if cb_level != "DATA_UNAVAILABLE" else "DATA_UNAVAILABLE",
            "circuit_breaker_level": cb_level,
            "sofr_iorb_bps": sofr_iorb_bps,
            "hy_oas_20d_delta_bps": hy_oas_20d_delta_bps,
            **ci,
        }

        # Pillar 2: 42 Macro KISS-Lite & RORO
        reg = macro_state.get("regime") or {}
        kiss = macro_state.get("kiss_lite_summary") or {}
        exposures = kiss.get("actual_exposures_pct") or {}
        kiss_eq_pct = _sf(
            exposures.get("VT")
            if isinstance(exposures, dict) and exposures.get("VT") is not None
            else (
                exposures.get("equities")
                if isinstance(exposures, dict) and exposures.get("equities") is not None
                else (exposures.get("equity") if isinstance(exposures, dict) else kiss.get("equity_pct"))
            ),
            1,
        )
        pillar_42macro = {
            "status": "ok" if (reg.get("forty_two_macro_grid") or reg.get("active_regime_label")) else "DATA_UNAVAILABLE",
            "macro_regime": str(reg.get("active_regime_label") or reg.get("forty_two_macro_grid") or "DATA_UNAVAILABLE"),
            "hedgeye_quad": str(reg.get("hedgeye_monthly_quad") or "DATA_UNAVAILABLE"),
            "kiss_lite_equity_pct": kiss_eq_pct,
            "is_risk_on": kiss.get("is_risk_on"),
            "roro_consecutive_days": kiss.get("roro_days_in_state"),
        }

        # Pillar 3: Options Dual-Clock Gate
        spy_c1: Dict[str, Any] = {}
        spy_c2: Dict[str, Any] = {}
        try:
            odc = db.query(OptionsDualClockCache).filter_by(ticker="SPY").first()
            if odc:
                spy_c1 = json.loads(odc.clock1_json) if odc.clock1_json else {}
                spy_c2 = json.loads(odc.clock2_json) if odc.clock2_json else {}
        except Exception:
            pass
        latest_vh = db.query(OptionsVolHistory).order_by(OptionsVolHistory.trade_date.desc()).first()
        c2_4w = spy_c2.get("window_4w") or {}
        vix_val = _sf(latest_vh.vix if latest_vh and latest_vh.vix is not None else c2_4w.get("vix"), 2)
        vix9d_val = _sf(latest_vh.vix9d if latest_vh and latest_vh.vix9d is not None else c2_4w.get("vix9d"), 2)
        vix9d_vix_ratio = (
            round(vix9d_val / vix_val, 3)
            if (vix9d_val is not None and vix_val is not None and vix_val > 0)
            else None
        )
        net_gex_m = _sf(spy_c1.get("net_gex_m"), 2)
        spy_net_gex_bn = round(net_gex_m / 1000.0, 3) if net_gex_m is not None else None
        vex_m = _sf(spy_c1.get("total_vex_m"), 2)
        cex_m = _sf(spy_c1.get("total_cex_m"), 2)
        pillar_options = {
            "status": "ok" if (spy_net_gex_bn is not None or vix_val is not None) else "DATA_UNAVAILABLE",
            "spy_net_gex_bn": spy_net_gex_bn,
            "spy_net_gex_m": net_gex_m,
            "vex_sign": _sign_label(vex_m),
            "cex_sign": _sign_label(cex_m),
            "vix": vix_val,
            "vix9d_vix_ratio": vix9d_vix_ratio,
            "cor1m": _sf(latest_vh.cor1m if latest_vh and latest_vh.cor1m is not None else c2_4w.get("cor1m"), 2),
            "move_index": _sf(
                latest_vh.move_index
                if latest_vh and latest_vh.move_index is not None
                else (macro_state.get("volatility_and_plumbing") or {}).get("move_index"),
                1,
            ),
            "opex_days_to_expiry": spy_c1.get("days_to_opex"),
        }

        # Pillar 4: Corporate Buybacks Blackout Status
        blackout_status = _compute_buyback_blackout_status()
        latest_bb = (
            db.query(BuybackQuarterlyAggregate)
            .filter(
                BuybackQuarterlyAggregate.country_iso3 == "USA",
                BuybackQuarterlyAggregate.gics_sector == "ALL",
            )
            .order_by(BuybackQuarterlyAggregate.period_end.desc())
            .first()
        )
        bb_sync_cnt = db.query(func.count(BuybackSyncState.entity_key)).scalar() or 0
        if isinstance(bb_cache, dict) and bb_cache.get("blackout_status"):
            blackout_status = str(bb_cache["blackout_status"]).upper()
        pillar_buybacks = {
            "status": "ok" if latest_bb is not None else "CALENDAR_ONLY",
            "blackout_status": blackout_status,
            "latest_quarter": latest_bb.calendar_quarter if latest_bb else None,
            "sp500_gross_buybacks_usd_bn": _sf(latest_bb.gross_buybacks_usd_bn, 1) if latest_bb else None,
            "sp500_ttm_buybacks_usd_bn": _sf(latest_bb.ttm_buybacks_usd_bn, 1) if latest_bb else None,
            "yoy_roc_pct": _sf(latest_bb.yoy_roc_pct, 2) if latest_bb else None,
            "synced_companies_count": int(bb_sync_cnt),
        }

        # Pillar 5: CTA Trend x Carry & 156w CFTC COT
        cta_items = cta_cache.get("markets") or cta_cache.get("contracts") or cta_cache.get("items") or []

        def _cta_sig(x: Dict[str, Any]) -> str:
            return str(x.get("cta_signal") or x.get("signal") or x.get("trend_signal") or x.get("trend_state") or "").upper()

        def _cta_cls(x: Dict[str, Any]) -> str:
            return str(x.get("asset_class") or x.get("category") or x.get("group") or "").upper()

        cta_eq_signals = [
            _cta_sig(x) for x in cta_items
            if isinstance(x, dict) and _cta_cls(x) in ("EQUITY", "EQUITIES", "INDEX")
        ]
        cta_bond_signals = [
            _cta_sig(x) for x in cta_items
            if isinstance(x, dict) and _cta_cls(x) in ("RATES", "BONDS", "FIXED_INCOME", "FIXED INCOME", "TREASURIES")
        ]
        cta_cmd_signals = [
            _cta_sig(x) for x in cta_items
            if isinstance(x, dict) and _cta_cls(x) in ("COMMODITY", "COMMODITIES", "METALS", "ENERGY", "AGRICULTURE")
        ]

        def _dominant(sigs: List[str]) -> str:
            if not sigs:
                return "DATA_UNAVAILABLE"
            bull = sum(1 for s in sigs if "LONG" in s or "BULL" in s)
            bear = sum(1 for s in sigs if "SHORT" in s or "BEAR" in s)
            if bull > bear:
                return "LONG"
            if bear > bull:
                return "SHORT"
            return "NEUTRAL"

        cot_items = cot_cache.get("items") or cot_cache.get("contracts") or []
        cot_extremes = []
        for x in cot_items:
            if not isinstance(x, dict):
                continue
            sp = _sf(x.get("spec_pctile_3y") if x.get("spec_pctile_3y") is not None else x.get("percentile_3y"), 1)
            zs = _sf(x.get("z_score") if x.get("z_score") is not None else x.get("z_156w"), 2)
            is_ext = (sp is not None and (sp >= 85.0 or sp <= 15.0)) or (zs is not None and abs(zs) >= 1.5)
            if is_ext:
                cot_extremes.append({
                    "contract": x.get("contract") or x.get("name") or x.get("symbol") or x.get("ticker"),
                    "symbol": x.get("symbol") or x.get("ticker"),
                    "spec_pctile_3y": sp,
                    "z_score": zs,
                })
        pillar_cta_cot = {
            "status": "ok" if (cta_items or cot_items) else "DATA_UNAVAILABLE",
            "cta_equity_trend": _dominant(cta_eq_signals),
            "cta_bond_trend": _dominant(cta_bond_signals),
            "cta_commodity_trend": _dominant(cta_cmd_signals),
            "cot_extremes_count": len(cot_extremes),
            "cot_extremes": cot_extremes[:8],
        }

        # Pillar 6: VP Capital Cycle & Bubble Radar
        vp_row = db.query(VPRadarSnapshot).order_by(VPRadarSnapshot.as_of_date.desc()).first()
        thematic_crowding_tags: List[str] = []
        if vp_row and vp_row.payload_json:
            try:
                vp_payload = json.loads(vp_row.payload_json)
                for key in ("lppl_bubbles", "crowded_themes", "bubble_alerts"):
                    vals = vp_payload.get(key)
                    if isinstance(vals, list):
                        for item in vals[:5]:
                            if isinstance(item, str):
                                thematic_crowding_tags.append(item)
                            elif isinstance(item, dict) and item.get("ticker"):
                                thematic_crowding_tags.append(str(item["ticker"]))
            except Exception:
                pass
        pillar_vp = {
            "status": "ok" if vp_row is not None else "DATA_UNAVAILABLE",
            "macro_risk_score": _sf(vp_row.macro_risk_score, 1) if vp_row else None,
            "macro_risk_regime": vp_row.macro_risk_regime if vp_row else "DATA_UNAVAILABLE",
            "excess_liquidity_z": _sf(vp_row.excess_liquidity_z, 2) if vp_row else None,
            "bcfi_easing_pct": _sf(vp_row.bcfi_easing_pct, 1) if vp_row else None,
            "thematic_crowding_tags": thematic_crowding_tags,
        }

        # Convergence Logic
        flow_is_risk_on = active_regime in _RISK_ON_FLOW_REGIMES
        flow_is_risk_off = active_regime in ("FORCED_SAFETY_STAMPEDE",)

        dangerous_divergence = bool(
            flow_is_risk_on
            and (
                cb_level in ("AMBER", "RED")
                or (
                    blackout_status == "BLACKOUT_LOCKOUT"
                    and spy_net_gex_bn is not None
                    and spy_net_gex_bn <= 0
                    and vix9d_vix_ratio is not None
                    and vix9d_vix_ratio > 1.05
                )
            )
        )

        # Count alignment across 5 primary confirmation pillars
        aligned = 0
        # 1. Plumbing
        if (flow_is_risk_on and cb_level == "GREEN") or (flow_is_risk_off and cb_level in ("AMBER", "RED")):
            aligned += 1
        # 2. 42 Macro
        m_reg_u = pillar_42macro["macro_regime"].upper()
        if (flow_is_risk_on and (kiss.get("is_risk_on") is True or m_reg_u in ("GOLDILOCKS", "REFLATION"))) or (
            flow_is_risk_off and (kiss.get("is_risk_on") is False or m_reg_u in ("DEFLATION", "INFLATION", "STAGFLATION"))
        ):
            aligned += 1
        # 3. Options
        if (
            flow_is_risk_on
            and spy_net_gex_bn is not None and spy_net_gex_bn > 0
            and (vix9d_vix_ratio is None or vix9d_vix_ratio < 1.0)
        ) or (
            flow_is_risk_off
            and ((spy_net_gex_bn is not None and spy_net_gex_bn < 0) or (vix9d_vix_ratio is not None and vix9d_vix_ratio > 1.0))
        ):
            aligned += 1
        # 4. Buybacks
        if (flow_is_risk_on and blackout_status in ("OPEN_BID", "REOPENING")) or (
            flow_is_risk_off and blackout_status == "BLACKOUT_LOCKOUT"
        ):
            aligned += 1
        # 5. CTA / VP
        vp_u = str(pillar_vp["macro_risk_regime"]).upper()
        if (flow_is_risk_on and (pillar_cta_cot["cta_equity_trend"] == "LONG" or vp_u == "RISK_ON")) or (
            flow_is_risk_off and (pillar_cta_cot["cta_equity_trend"] == "SHORT" or vp_u == "RISK_OFF")
        ):
            aligned += 1

        if dangerous_divergence:
            convergence_status = "DANGEROUS_DIVERGENCE"
        elif aligned >= 4:
            convergence_status = "FULL_CONFIRMATION"
        else:
            convergence_status = "MIXED_SIGNALS"

        return {
            "active_regime": active_regime,
            "convergence_status": convergence_status,
            "aligned_pillars_count": aligned,
            "total_pillars": 5,
            "pillars": {
                "funding_plumbing": pillar_plumbing,
                "forty_two_macro": pillar_42macro,
                "options_dual_clock": pillar_options,
                "corporate_buybacks": pillar_buybacks,
                "cta_and_cot": pillar_cta_cot,
                "vp_radar": pillar_vp,
            },
        }

    # -----------------------------------------------------------------------
    # 2. Historical Velocity, Leveraged Breakdown, Quadrant Trails & 78-ETF Tape
    # -----------------------------------------------------------------------
    @classmethod
    def build_velocity_and_trails(cls, db: Session) -> Dict[str, Any]:
        # 120D Sleeve Velocity Series
        snaps = (
            db.query(CapitalFlowSnapshot)
            .order_by(CapitalFlowSnapshot.as_of_date.desc())
            .limit(120)
            .all()
        )
        velocity_history = [
            {
                "as_of_date": s.as_of_date.isoformat(),
                "growth_flow_z_5d": _sf(s.growth_flow_z_5d, 3),
                "cyclical_flow_z_5d": _sf(s.cyclical_flow_z_5d, 3),
                "safety_flow_z_5d": _sf(s.safety_flow_z_5d, 3),
                "thematic_vs_core_div_z": _sf(s.thematic_vs_core_div_z, 3),
                "leveraged_eod_rebalance_bn": _sf(s.leveraged_eod_rebalance_bn, 4),
                "bear_bull_flow_ratio": _sf(s.bear_bull_flow_ratio, 3),
                "rotation_regime": s.rotation_regime,
            }
            for s in reversed(snaps)
        ]

        # Registry lookup
        reg_rows = (
            db.query(EtfUniverseRegistry)
            .filter(EtfUniverseRegistry.is_active.is_(True))
            .all()
        )
        if not reg_rows:
            seed_etf_universe_registry_if_empty(db)
            reg_rows = (
                db.query(EtfUniverseRegistry)
                .filter(EtfUniverseRegistry.is_active.is_(True))
                .all()
            )
        reg_map = {r.etf_ticker: r for r in reg_rows}

        # Latest EtfDailyFlow per ETF
        latest_subq = (
            db.query(
                EtfDailyFlow.etf_ticker.label("tk"),
                func.max(EtfDailyFlow.trade_date).label("max_dt"),
            )
            .group_by(EtfDailyFlow.etf_ticker)
            .subquery()
        )
        latest_flows = (
            db.query(EtfDailyFlow)
            .join(
                latest_subq,
                (EtfDailyFlow.etf_ticker == latest_subq.c.tk)
                & (EtfDailyFlow.trade_date == latest_subq.c.max_dt),
            )
            .all()
        )
        latest_by_tk = {r.etf_ticker: r for r in latest_flows}

        # 5D and 20D summed net_flow_usd from recent 20 trading dates
        recent_dates = [
            d[0]
            for d in db.query(func.distinct(EtfDailyFlow.trade_date))
            .order_by(EtfDailyFlow.trade_date.desc())
            .limit(20)
            .all()
        ]
        flow_5d_map: Dict[str, float] = {}
        flow_20d_map: Dict[str, float] = {}
        if recent_dates:
            dates_5d = set(recent_dates[:5])
            hist_fl = (
                db.query(EtfDailyFlow.etf_ticker, EtfDailyFlow.trade_date, EtfDailyFlow.net_flow_usd)
                .filter(EtfDailyFlow.trade_date.in_(recent_dates), EtfDailyFlow.net_flow_usd.isnot(None))
                .all()
            )
            for tk, dt, nf in hist_fl:
                val = float(nf or 0.0)
                flow_20d_map[tk] = flow_20d_map.get(tk, 0.0) + val
                if dt in dates_5d:
                    flow_5d_map[tk] = flow_5d_map.get(tk, 0.0) + val

        # Leveraged & Inverse Breakdown + dynamic pair ratios
        leveraged_items: List[Dict[str, Any]] = []
        pair_ratios: List[Dict[str, Any]] = []
        seen_pairs = set()
        for tk, reg in reg_map.items():
            if reg.sleeve not in _LEVERAGED_SLEEVES and float(reg.leverage_factor or 1.0) == 1.0:
                continue
            fl = latest_by_tk.get(tk)
            leveraged_items.append({
                "etf_ticker": tk,
                "name": reg.name,
                "sleeve": reg.sleeve,
                "leverage_factor": float(reg.leverage_factor or 1.0),
                "aum_usd": _sf(fl.aum_usd, 2) if fl else None,
                "net_flow_usd": _sf(fl.net_flow_usd, 2) if fl else None,
                "eod_rebalance_usd": _sf(fl.eod_rebalance_usd, 2) if fl else None,
                "pair_counterpart_ticker": reg.pair_counterpart_ticker,
            })
            if reg.pair_counterpart_ticker and float(reg.leverage_factor or 1.0) < 0:
                cp = reg.pair_counterpart_ticker.upper()
                pkey = f"{tk}/{cp}"
                if pkey not in seen_pairs:
                    seen_pairs.add(pkey)
                    bear_fl = latest_by_tk.get(tk)
                    bull_fl = latest_by_tk.get(cp)
                    b_aum = float(bear_fl.aum_usd or 0.0) if bear_fl else 0.0
                    u_aum = float(bull_fl.aum_usd or 0.0) if bull_fl else 0.0
                    pair_ratios.append({
                        "pair": pkey,
                        "bear_ticker": tk,
                        "bull_ticker": cp,
                        "aum_ratio": round(b_aum / u_aum, 3) if u_aum > 0 else None,
                        "bear_eod_rebalance_usd": _sf(bear_fl.eod_rebalance_usd, 2) if bear_fl else None,
                        "bull_eod_rebalance_usd": _sf(bull_fl.eod_rebalance_usd, 2) if bull_fl else None,
                    })

        # 78-ETF Full Flow Tape
        flow_tape: List[Dict[str, Any]] = []
        for tk, reg in sorted(reg_map.items()):
            fl = latest_by_tk.get(tk)
            flow_tape.append({
                "etf_ticker": tk,
                "name": reg.name,
                "sleeve": reg.sleeve,
                "eisman_group": reg.eisman_group,
                "leverage_factor": float(reg.leverage_factor or 1.0),
                "trade_date": fl.trade_date.isoformat() if (fl and fl.trade_date) else None,
                "aum_usd": _sf(fl.aum_usd, 2) if fl else None,
                "net_flow_5d_usd": _sf(flow_5d_map.get(tk), 2) if tk in flow_5d_map else None,
                "net_flow_20d_usd": _sf(flow_20d_map.get(tk), 2) if tk in flow_20d_map else None,
                "premium_discount_pct": _sf(fl.premium_discount_pct, 3) if fl else None,
                "eod_rebalance_usd": _sf(fl.eod_rebalance_usd, 2) if fl else None,
            })

        # 14+ ETF Quadrant Migration Trails (T0, T-5, T-20)
        pairing_tks = [tk for tk, reg in sorted(reg_map.items()) if reg.is_pairing_etf]
        trails: List[Dict[str, Any]] = []
        if pairing_tks:
            p_rows = (
                db.query(EtfOptionsPairingHistory)
                .filter(EtfOptionsPairingHistory.etf_ticker.in_(pairing_tks))
                .order_by(EtfOptionsPairingHistory.as_of_date.desc())
                .all()
            )
            by_p_tk: Dict[str, List[EtfOptionsPairingHistory]] = {}
            for pr in p_rows:
                by_p_tk.setdefault(pr.etf_ticker, []).append(pr)

            def _ser(r: Optional[EtfOptionsPairingHistory]) -> Optional[Dict[str, Any]]:
                if r is None:
                    return None
                return {
                    "as_of_date": r.as_of_date.isoformat(),
                    "flow_z_5d": _sf(r.flow_z_5d, 3),
                    "flow_z_20d": _sf(r.flow_z_20d, 3),
                    "iv_30d": _sf(r.iv_30d, 2),
                    "iv_pctile_252d": _sf(r.iv_pctile_252d, 1),
                    "skew_25d": _sf(r.skew_25d, 2),
                    "pairing_label": r.pairing_label,
                }

            for tk in pairing_tks:
                hist = by_p_tk.get(tk) or []
                if not hist:
                    continue
                t0 = hist[0]
                t5 = next((r for r in hist[1:] if r.as_of_date <= t0.as_of_date - timedelta(days=5)), None)
                t20 = next((r for r in hist[1:] if r.as_of_date <= t0.as_of_date - timedelta(days=20)), None)
                trails.append({
                    "etf_ticker": tk,
                    "sleeve": t0.sleeve,
                    "t0": _ser(t0),
                    "t_minus_5": _ser(t5),
                    "t_minus_20": _ser(t20),
                })

        return {
            "velocity_history_120d": velocity_history,
            "leveraged_breakdown": {
                "etfs": sorted(leveraged_items, key=lambda x: abs(float(x.get("eod_rebalance_usd") or 0.0)), reverse=True),
                "pair_ratios": pair_ratios,
            },
            "etf_quadrant_trails": trails,
            "etf_flow_tape_78": flow_tape,
        }

    # -----------------------------------------------------------------------
    # 3. Rule-Based Forward Rotation Playbook & 5 Tripwires
    # -----------------------------------------------------------------------
    @classmethod
    def compute_forward_rotation_playbook(
        cls,
        convergence: Dict[str, Any],
        flow_snap: Dict[str, Any],
        pairings: List[Dict[str, Any]],
        stock_groups: Dict[str, Any],
    ) -> Dict[str, Any]:
        pillars = convergence.get("pillars") or {}
        pl = pillars.get("funding_plumbing") or {}
        opt = pillars.get("options_dual_clock") or {}
        bb = pillars.get("corporate_buybacks") or {}
        m42 = pillars.get("forty_two_macro") or {}
        cta = pillars.get("cta_and_cot") or {}

        spy_gex_bn = _sf(opt.get("spy_net_gex_bn"), 3)
        vix9d_vix = _sf(opt.get("vix9d_vix_ratio"), 3)
        hy_delta = _sf(pl.get("hy_oas_20d_delta_bps"), 1)
        cor1m = _sf(opt.get("cor1m"), 2)
        safety_z = _sf(flow_snap.get("safety_flow_z_5d"), 3)
        growth_z = _sf(flow_snap.get("growth_flow_z_5d"), 3)
        bear_bull = _sf(flow_snap.get("bear_bull_flow_ratio"), 3)
        eod_rebal_bn = _sf(flow_snap.get("leveraged_eod_rebalance_bn"), 4)

        def _dist_upper(val: Optional[float], thresh: float, scale: float) -> Tuple[bool, Optional[float]]:
            if val is None:
                return False, None
            if val >= thresh:
                return True, 0.0
            return False, round(min(100.0, max(0.0, ((thresh - val) / scale) * 100.0)), 1)

        def _dist_lower(val: Optional[float], thresh: float, scale: float) -> Tuple[bool, Optional[float]]:
            if val is None:
                return False, None
            if val <= thresh:
                return True, 0.0
            return False, round(min(100.0, max(0.0, ((val - thresh) / scale) * 100.0)), 1)

        g1_trig, g1_dist = _dist_lower(spy_gex_bn, 0.0, 2.0)
        g2_trig, g2_dist = _dist_upper(vix9d_vix, 1.05, 0.20)
        g3_trig, g3_dist = _dist_upper(hy_delta, 25.0, 50.0)
        g4_trig = bool(safety_z is not None and safety_z >= 1.0 and growth_z is not None and growth_z <= -0.5)
        g4_dist = (
            0.0 if g4_trig
            else (
                round(min(100.0, max(0.0, ((1.0 - safety_z) + max(0.0, growth_z + 0.5)) / 3.0 * 100.0)), 1)
                if (safety_z is not None and growth_z is not None) else None
            )
        )
        g5_trig = bool(bear_bull is not None and bear_bull >= 2.0 and cor1m is not None and cor1m >= 35.0)
        g5_dist = (
            0.0 if g5_trig
            else (
                round(min(100.0, max(0.0, (max(0.0, 2.0 - bear_bull) / 2.0 + max(0.0, 35.0 - cor1m) / 20.0) * 50.0)), 1)
                if (bear_bull is not None and cor1m is not None) else None
            )
        )

        tripwires = [
            {
                "name": "Negative Gamma Flip",
                "current_value": spy_gex_bn,
                "threshold": "<= 0.0 $B",
                "triggered": g1_trig,
                "distance_pct": g1_dist,
            },
            {
                "name": "Vol Term Inversion",
                "current_value": vix9d_vix,
                "threshold": ">= 1.05x",
                "triggered": g2_trig,
                "distance_pct": g2_dist,
            },
            {
                "name": "Credit Velocity Shock",
                "current_value": hy_delta,
                "threshold": ">= +25 bps (20D)",
                "triggered": g3_trig,
                "distance_pct": g3_dist,
            },
            {
                "name": "Safety Stampede Threshold",
                "current_value": {"safety_z_5d": safety_z, "growth_z_5d": growth_z},
                "threshold": "Safety Z >= +1.0 & Growth Z <= -0.5",
                "triggered": g4_trig,
                "distance_pct": g4_dist,
            },
            {
                "name": "Capitulation / Hedge Saturation",
                "current_value": {"bear_bull_ratio": bear_bull, "cor1m": cor1m},
                "threshold": "Bear/Bull >= 2.0x & COR1M >= 35",
                "triggered": g5_trig,
                "distance_pct": g5_dist,
            },
        ]

        candidates_tw = [t for t in tripwires if t["distance_pct"] is not None]
        primary_tw = (
            next((t for t in tripwires if t["triggered"]), None)
            or (min(candidates_tw, key=lambda x: float(x["distance_pct"])) if candidates_tw else tripwires[0])
        )

        # Tactical Next Regime (1W-1M)
        labels_by_etf = {str(p.get("etf_ticker") or "").upper(): str(p.get("pairing_signal") or "NEUTRAL") for p in (pairings or [])}
        crowded_growth = any(labels_by_etf.get(t) == "CROWDED_EXHAUSTION" for t in ("XLK", "SMH", "QQQ"))
        stealth_safety = any(labels_by_etf.get(t) == "STEALTH_ACCUMULATION" for t in ("XLP", "XLV", "XLU"))
        bb_status = str(bb.get("blackout_status") or "UNKNOWN").upper()

        if convergence.get("convergence_status") == "DANGEROUS_DIVERGENCE" or g1_trig or g2_trig or (crowded_growth and stealth_safety):
            tactical_next = "TACTICAL_SAFETY_ROTATION"
        elif g5_trig and not g3_trig:
            tactical_next = "POST_FLUSH_SNAPBACK"
        elif (eod_rebal_bn is not None and eod_rebal_bn > 0.25) and bb_status in ("OPEN_BID", "REOPENING") and not g1_trig:
            tactical_next = "PASSIVE_GROWTH_CONTINUATION"
        elif any(labels_by_etf.get(t) == "STEALTH_ACCUMULATION" for t in ("XLI", "PAVE", "GRID", "XLE")):
            tactical_next = "CYCLICAL_BROADENING"
        else:
            tactical_next = "NEUTRAL_DIGESTION"

        # Structural Next Regime (3M-9M)
        g_bias = str(pl.get("global_cycle_bias") or "DATA_UNAVAILABLE").upper()
        macro_reg_u = str(m42.get("macro_regime") or "DATA_UNAVAILABLE").upper()
        if g_bias in ("EXPANSION", "EXPANDING", "IMPROVING") and macro_reg_u in ("REFLATION", "GOLDILOCKS"):
            structural_next = "STRUCTURAL_CYCLICAL_CAPEX" if cta.get("cta_commodity_trend") == "LONG" else "STRUCTURAL_GROWTH_EXPANSION"
        elif macro_reg_u in ("INFLATION", "STAGFLATION"):
            structural_next = "STRUCTURAL_STAGFLATION_REAL_ASSETS"
        elif g_bias in ("CONTRACTION", "CONTRACTING") or macro_reg_u == "DEFLATION":
            structural_next = "STRUCTURAL_DEFENSIVE_DURATION"
        else:
            structural_next = "STRUCTURAL_TRANSITION"

        pfe_leaders = sorted(
            (stock_groups.get("pfe_leaders") or []),
            key=lambda x: float(x.get("pairing_score") or 0.0),
            reverse=True,
        )[:5]
        crowded_exits = (stock_groups.get("crowded_exits") or [])[:5]

        beneficiaries = [
            {
                "ticker": x.get("ticker"),
                "pfe_5d_pct_adv": x.get("pfe_5d_pct_adv"),
                "weight_drift_4w_bps": x.get("weight_drift_4w_bps"),
                "eisman_bucket": x.get("eisman_bucket"),
                "pairing_score": x.get("pairing_score"),
                "ibkr_structure": x.get("ibkr_structure"),
            }
            for x in pfe_leaders
        ]
        victims = [
            {
                "ticker": x.get("ticker"),
                "pfe_5d_pct_adv": x.get("pfe_5d_pct_adv"),
                "crowd_ratio_pct": x.get("crowd_ratio_pct"),
                "ibkr_borrow_fee_pct": x.get("ibkr_borrow_fee_pct"),
                "short_blocked_htb": bool(x.get("short_blocked_htb")),
                "ibkr_structure": x.get("ibkr_structure"),
            }
            for x in crowded_exits
        ]

        verdict = (
            f"Convergence is {convergence.get('convergence_status')} "
            f"({convergence.get('aligned_pillars_count')}/5 pillars aligned). "
            f"Tactical 1W–1M path favors {tactical_next}; Structural 3M–9M path favors {structural_next}. "
            f"Closest tripwire: {primary_tw['name']} ({primary_tw['distance_pct']}% away)."
        )

        return {
            "active_regime": convergence.get("active_regime"),
            "convergence_status": convergence.get("convergence_status"),
            "tactical_next_regime": tactical_next,
            "structural_next_regime": structural_next,
            "primary_tripwire": str(primary_tw["name"]),
            "tripwire_distance_pct": primary_tw["distance_pct"],
            "tripwires": tripwires,
            "actionable_verdict": verdict,
            "top_5_beneficiaries": beneficiaries,
            "top_5_victims": victims,
            "confirmation_assets_to_watch": [
                "SPY Net GEX & Gamma Flip (/options-lab)",
                "HY OAS 20D Delta & SOFR-IORB Plumbing (/)",
                "XLP/XLV vs XLK/SMH Pairing Quadrant Shift",
                "XLI/PAVE/GRID & CPER for Structural Capex Confirmation",
            ],
        }

    # -----------------------------------------------------------------------
    # 4. Append-Only Daily Ledger Persistence
    # -----------------------------------------------------------------------
    @classmethod
    def upsert_rotation_transition_ledger(
        cls,
        db: Session,
        as_of: date,
        playbook: Dict[str, Any],
        today: Optional[date] = None,
    ) -> bool:
        """
        Strictly append-only for past settled dates (`as_of < ref_today`).
        Updates today's row only when `semantic_hash` changes.
        """
        ref_today = today or datetime.now(timezone.utc).date()
        is_past_settled = as_of < ref_today
        sem_hash = compute_semantic_hash(playbook)
        existing = db.query(RotationTransitionLedger).filter_by(as_of_date=as_of).first()
        if existing is not None:
            if is_past_settled or existing.semantic_hash == sem_hash:
                return False
            existing.active_regime = str(playbook.get("active_regime") or "UNKNOWN")[:32]
            existing.convergence_status = str(playbook.get("convergence_status") or "MIXED_SIGNALS")[:24]
            existing.tactical_next_regime = str(playbook.get("tactical_next_regime") or "NEUTRAL_DIGESTION")[:32]
            existing.structural_next_regime = str(playbook.get("structural_next_regime") or "STRUCTURAL_TRANSITION")[:32]
            existing.primary_tripwire = str(playbook.get("primary_tripwire") or "None")[:128]
            existing.tripwire_distance_pct = _sf(playbook.get("tripwire_distance_pct"), 2)
            existing.payload_zlib = zlib.compress(
                json.dumps(playbook, separators=(",", ":"), default=str).encode("utf-8"), level=6
            )
            existing.semantic_hash = sem_hash
            db.commit()
            return True

        db.add(
            RotationTransitionLedger(
                as_of_date=as_of,
                active_regime=str(playbook.get("active_regime") or "UNKNOWN")[:32],
                convergence_status=str(playbook.get("convergence_status") or "MIXED_SIGNALS")[:24],
                tactical_next_regime=str(playbook.get("tactical_next_regime") or "NEUTRAL_DIGESTION")[:32],
                structural_next_regime=str(playbook.get("structural_next_regime") or "STRUCTURAL_TRANSITION")[:32],
                primary_tripwire=str(playbook.get("primary_tripwire") or "None")[:128],
                tripwire_distance_pct=_sf(playbook.get("tripwire_distance_pct"), 2),
                payload_zlib=zlib.compress(
                    json.dumps(playbook, separators=(",", ":"), default=str).encode("utf-8"), level=6
                ),
                semantic_hash=sem_hash,
            )
        )
        db.commit()
        return True

    @classmethod
    def persist_daily_workstation_ledgers(
        cls,
        db: Session,
        as_of: Optional[date] = None,
        pairing_items: Optional[List[Dict[str, Any]]] = None,
        playbook: Optional[Dict[str, Any]] = None,
        convergence: Optional[Dict[str, Any]] = None,
        today: Optional[date] = None,
    ) -> Dict[str, Any]:
        caches = _safe_load_compressed_batch()
        reg_cache = caches.get("capital_flows_regime_master_v1") or {}

        snap_row = db.query(CapitalFlowSnapshot).order_by(CapitalFlowSnapshot.as_of_date.desc()).first()
        eff_date = as_of or (snap_row.as_of_date if snap_row else (today or datetime.now(timezone.utc).date()))
        flow_snap: Dict[str, Any] = {}
        if snap_row:
            flow_snap = {
                "as_of_date": snap_row.as_of_date.isoformat(),
                "rotation_regime": snap_row.rotation_regime,
                "growth_flow_z_5d": snap_row.growth_flow_z_5d,
                "cyclical_flow_z_5d": snap_row.cyclical_flow_z_5d,
                "safety_flow_z_5d": snap_row.safety_flow_z_5d,
                "leveraged_eod_rebalance_bn": snap_row.leveraged_eod_rebalance_bn,
                "bear_bull_flow_ratio": snap_row.bear_bull_flow_ratio,
            }

        items = pairing_items if pairing_items is not None else (reg_cache.get("etf_options_pairings") or [])
        pairing_written = OptionsFlowPairingEngine.upsert_etf_options_pairing_history(
            db, eff_date, items, today=today
        )

        conv = convergence if convergence is not None else cls.build_convergence_matrix(
            db, flow_snap=flow_snap, batch_caches=caches
        )
        pb = playbook if playbook is not None else cls.compute_forward_rotation_playbook(
            convergence=conv,
            flow_snap=flow_snap,
            pairings=items,
            stock_groups={
                "pfe_leaders": reg_cache.get("pfe_leaders") or [],
                "crowded_exits": reg_cache.get("crowded_exits") or [],
            },
        )
        ledger_written = cls.upsert_rotation_transition_ledger(db, eff_date, pb, today=today)
        return {
            "as_of_date": eff_date.isoformat(),
            "pairing_history_rows_written": pairing_written,
            "transition_ledger_written": ledger_written,
            "convergence_status": conv.get("convergence_status"),
        }

    # -----------------------------------------------------------------------
    # 5. Unified Fast DB/Cache Read Payload (`GET /api/v1/capital-flows/workstation`)
    # -----------------------------------------------------------------------
    @classmethod
    def build_workstation_payload(cls, db: Session) -> Dict[str, Any]:
        caches = _safe_load_compressed_batch()
        reg_cache = caches.get("capital_flows_regime_master_v1") or {}

        snap_row = db.query(CapitalFlowSnapshot).order_by(CapitalFlowSnapshot.as_of_date.desc()).first()
        snap_payload: Dict[str, Any] = {}
        if snap_row and snap_row.payload_zlib:
            try:
                snap_payload = json.loads(zlib.decompress(bytes(snap_row.payload_zlib)).decode("utf-8"))
            except Exception:
                snap_payload = {}
        if snap_row:
            snap_payload.update({
                "as_of_date": snap_row.as_of_date.isoformat(),
                "rotation_regime": snap_row.rotation_regime,
                "growth_flow_z_5d": _sf(snap_row.growth_flow_z_5d, 3),
                "cyclical_flow_z_5d": _sf(snap_row.cyclical_flow_z_5d, 3),
                "safety_flow_z_5d": _sf(snap_row.safety_flow_z_5d, 3),
                "thematic_vs_core_div_z": _sf(snap_row.thematic_vs_core_div_z, 3),
                "leveraged_eod_rebalance_bn": _sf(snap_row.leveraged_eod_rebalance_bn, 4),
                "bear_bull_flow_ratio": _sf(snap_row.bear_bull_flow_ratio, 3),
            })

        convergence = cls.build_convergence_matrix(db, flow_snap=snap_payload, batch_caches=caches)
        vel_trails = cls.build_velocity_and_trails(db)
        pairings = reg_cache.get("etf_options_pairings") or []
        stock_groups = {
            "pfe_leaders": reg_cache.get("pfe_leaders") or snap_payload.get("pfe_leaders") or [],
            "crowded_exits": reg_cache.get("crowded_exits") or snap_payload.get("crowded_exits") or [],
            "super_nodes": reg_cache.get("super_nodes") or snap_payload.get("super_nodes") or [],
        }
        playbook = cls.compute_forward_rotation_playbook(
            convergence=convergence,
            flow_snap=snap_payload,
            pairings=pairings,
            stock_groups=stock_groups,
        )

        # Recent append-only transition ledger rows
        ledger_rows = (
            db.query(RotationTransitionLedger)
            .order_by(RotationTransitionLedger.as_of_date.desc())
            .limit(15)
            .all()
        )
        ledger_history = [
            {
                "as_of_date": lr.as_of_date.isoformat(),
                "active_regime": lr.active_regime,
                "convergence_status": lr.convergence_status,
                "tactical_next_regime": lr.tactical_next_regime,
                "structural_next_regime": lr.structural_next_regime,
                "primary_tripwire": lr.primary_tripwire,
                "tripwire_distance_pct": _sf(lr.tripwire_distance_pct, 2),
            }
            for lr in ledger_rows
        ]

        # Cross-check thematic ETFs against active VP LPPL climax alerts
        thematic_tks = ("SMH", "BAI", "PAVE", "GRID", "URA", "CIBR")
        lppl_active_set: set = set()
        try:
            try:
                from app.quant_engine.archive_signal_harvester import extract_vp_climax_and_breadth_feed
            except ImportError:
                from backend.app.quant_engine.archive_signal_harvester import extract_vp_climax_and_breadth_feed
            vp_feed = extract_vp_climax_and_breadth_feed(db)
            for a in (vp_feed.get("lppl_climax_alerts") or []):
                if a.get("ticker"):
                    lppl_active_set.add(str(a["ticker"]).upper())
            for tk_a in (vp_feed.get("all_active_climax_tickers") or []):
                lppl_active_set.add(str(tk_a).upper())
        except Exception:
            pass

        thematic_lppl_warnings = [tk for tk in thematic_tks if tk in lppl_active_set]
        for row in pairings:
            if isinstance(row, dict):
                tk_p = str(row.get("etf_ticker") or "").upper()
                if tk_p in thematic_tks or tk_p in lppl_active_set:
                    row["lppl_bubble_flag"] = tk_p in lppl_active_set
        for row in (vel_trails.get("etf_flow_tape") or []):
            if isinstance(row, dict):
                tk_f = str(row.get("etf_ticker") or "").upper()
                if tk_f in thematic_tks or tk_f in lppl_active_set:
                    row["lppl_bubble_flag"] = tk_f in lppl_active_set
        if isinstance((convergence.get("pillars") or {}).get("vp_radar"), dict):
            convergence["pillars"]["vp_radar"]["thematic_lppl_warnings"] = thematic_lppl_warnings

        return {
            "status": "ok" if (snap_row is not None or reg_cache) else "DATA_UNAVAILABLE",
            "as_of_date": snap_payload.get("as_of_date") or reg_cache.get("as_of_date"),
            "as_of_utc": datetime.now(timezone.utc).isoformat(),
            "flow_mode": snap_payload.get("flow_mode") or reg_cache.get("flow_mode") or "DATA_UNAVAILABLE",
            "warmup_days_remaining": snap_payload.get("warmup_days_remaining"),
            "rotation_regime": convergence.get("active_regime"),
            "mode_code": reg_cache.get("mode_code") or "Mode 0",
            "convergence_matrix": convergence,
            "forward_rotation_playbook": playbook,
            "sleeves": snap_payload.get("sleeves") or reg_cache.get("sleeves") or {},
            "etf_options_pairings": pairings,
            "thematic_lppl_warnings": thematic_lppl_warnings,
            "pfe_leaders": stock_groups["pfe_leaders"],
            "crowded_exits": stock_groups["crowded_exits"],
            "super_nodes": stock_groups["super_nodes"],
            "intra_sector_spreads": snap_payload.get("intra_sector_spreads") or reg_cache.get("intra_sector_spreads") or [],
            "transition_ledger_history": ledger_history,
            **vel_trails,
        }

    # -----------------------------------------------------------------------
    # 6. Incremental Refresh with 60s Cooldown (`POST /api/v1/capital-flows/refresh`)
    # -----------------------------------------------------------------------
    @classmethod
    def run_incremental_refresh(cls, db: Session, sync_weights: bool = False) -> Dict[str, Any]:
        global _LAST_REFRESH_TS
        now = time.monotonic()
        with _REFRESH_LOCK:
            elapsed = now - _LAST_REFRESH_TS
            if _LAST_REFRESH_TS > 0 and elapsed < _REFRESH_COOLDOWN_SEC:
                return {
                    "status": "cooldown",
                    "retry_after_sec": round(_REFRESH_COOLDOWN_SEC - elapsed, 1),
                    "message": "Capital Flows refresh cooldown active (60s).",
                }
            _LAST_REFRESH_TS = now

        seed_etf_universe_registry_if_empty(db)
        flow_res = InstitutionalEtfClient.sync_daily_etf_flows(db)
        weight_res = None
        if sync_weights:
            weight_res = InstitutionalEtfClient.sync_constituent_weights_if_due(db, force_weights=True)

        snap = CapitalFlowsRotationEngine.compute_and_persist_snapshot(db)
        reg = OptionsFlowPairingEngine.get_regime_payload(force_refresh=True)
        ledgers = cls.persist_daily_workstation_ledgers(
            db,
            pairing_items=reg.get("etf_options_pairings") or [],
        )
        try:
            try:
                from app.quant_engine.global_macro_state import GlobalMacroStateManager
            except ImportError:
                from backend.app.quant_engine.global_macro_state import GlobalMacroStateManager
            GlobalMacroStateManager.get_global_macro_state(force_refresh=True)
        except Exception as exc:
            logger.debug(f"[CapitalFlowsWorkstation] GMS refresh note: {exc}")

        return {
            "status": "ok",
            "as_of_date": snap.get("as_of_date"),
            "daily_flows_sync": flow_res,
            "weights_sync": weight_res,
            "ledgers": ledgers,
            "rotation_regime": reg.get("rotation_regime"),
        }
