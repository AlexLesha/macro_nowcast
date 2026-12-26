"""
backend/app/quant_engine/archive_signal_harvester.py
====================================================
Centralized DB-only, read-only harvester extracting 3 high-edge signals from
Context & Archive engines into the 6 promoted Decision Modules:

1. VP LPPL Bubble/Crash Climax & Narrow Breadth Thrust (`VPRadarSnapshot`)
2. Corporate Buyback & Shareholder Yield (`BuybackCompanyQuarter` +
   `BuybackQuarterlyAggregate` + `SecCompanyMetadata` + `StockFundamentalsCache`)
3. Physical Commodity Term-Structure Carry & Howell Shadow Liquidity
   (`commodities_harvest_feed_v1` in `MacroLiquidityCache`)

Strict Guarantees:
- Zero blocking live scrapes on read (<50ms DB/cache reads).
- Zero fabricated values: returns explicit `"DATA_UNAVAILABLE"` when missing.
- Strictly isolated from Options Replay and `android_app/`.
"""

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

try:
    from app.db.historical_policy import compute_semantic_hash
    from app.db.stock_compressed_store import StockCompressedStore
    from app.models.db_models import (
        BuybackCompanyQuarter,
        BuybackQuarterlyAggregate,
        SecCompanyMetadata,
        StockFundamentalsCache,
        VPRadarSnapshot,
    )
except ImportError:
    from backend.app.db.historical_policy import compute_semantic_hash
    from backend.app.db.stock_compressed_store import StockCompressedStore
    from backend.app.models.db_models import (
        BuybackCompanyQuarter,
        BuybackQuarterlyAggregate,
        SecCompanyMetadata,
        StockFundamentalsCache,
        VPRadarSnapshot,
    )

logger = logging.getLogger("macropulse.archive_harvester")

COMMODITIES_HARVEST_CACHE_KEY = "commodities_harvest_feed_v1"
THEMATIC_LPPL_CHECK_ETFS = ("SMH", "BAI", "PAVE", "GRID", "URA", "CIBR")


def _sf(val: Any, digits: int = 2) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    try:
        fv = float(val)
        if fv != fv:  # NaN
            return None
        return round(fv, digits)
    except (TypeError, ValueError):
        return None


def _decode_vp_payload(raw: Optional[str]) -> Dict[str, Any]:
    if not raw:
        return {}
    try:
        try:
            from app.quant_engine.vp_engine import decode_compressed_json
        except ImportError:
            from backend.app.quant_engine.vp_engine import decode_compressed_json
        decoded = decode_compressed_json(raw)
        if isinstance(decoded, dict):
            return decoded
    except Exception:
        pass
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


# ==============================================================================
# Feed 1: VP LPPL Bubble/Crash Climax & Narrow Breadth Thrust
# ==============================================================================

def extract_vp_climax_and_breadth_feed(db: Session) -> Dict[str, Any]:
    """Reads persisted VPRadarSnapshot (`id == 'LATEST'`, else most recent) strictly from DB."""
    empty = {
        "status": "DATA_UNAVAILABLE",
        "as_of_date": None,
        "macro_risk_score": None,
        "macro_risk_regime": "DATA_UNAVAILABLE",
        "breadth_thrust_active": False,
        "narrow_breadth_warning": False,
        "breadth_summary": "VP Radar snapshot has not been synced yet.",
        "lppl_climax_alerts": [],
    }
    try:
        rec = db.query(VPRadarSnapshot).filter_by(id="LATEST").first()
        if rec is None:
            rec = db.query(VPRadarSnapshot).order_by(VPRadarSnapshot.as_of_date.desc()).first()
        if rec is None:
            return empty

        payload = _decode_vp_payload(rec.payload_json)
        mr = payload.get("macro_risk") if isinstance(payload.get("macro_risk"), dict) else {}
        bs = payload.get("breadth_squeeze") if isinstance(payload.get("breadth_squeeze"), dict) else {}

        score = _sf(rec.macro_risk_score if rec.macro_risk_score is not None else mr.get("score"), 1)
        regime = str(rec.macro_risk_regime or mr.get("regime") or "DATA_UNAVAILABLE").upper()

        thrust_z = _sf(bs.get("vp_thrust_z") if bs.get("vp_thrust_z") is not None else rec.vp_thrust_z, 2)
        div_z = _sf(
            bs.get("breadth_divergence_z")
            if bs.get("breadth_divergence_z") is not None
            else rec.breadth_divergence_z,
            2,
        )
        pct_50d = _sf(bs.get("pct_above_50d_sma"), 1)
        thrust_label = str(bs.get("vp_thrust_alert") or "").upper()

        if isinstance(bs.get("breadth_thrust_active"), bool):
            breadth_thrust_active = bool(bs["breadth_thrust_active"])
        else:
            breadth_thrust_active = bool((thrust_z is not None and thrust_z >= 2.0) or ("THRUST" in thrust_label))

        if isinstance(bs.get("narrow_breadth_warning"), bool):
            narrow_breadth_warning = bool(bs["narrow_breadth_warning"])
        else:
            narrow_breadth_warning = bool(div_z is not None and div_z <= -1.5)

        if breadth_thrust_active and narrow_breadth_warning:
            breadth_summary = (
                f"Mixed breadth: thrust active (Z {thrust_z:+.2f}) alongside narrow-breadth warning "
                f"(div Z {div_z:+.2f}, {pct_50d if pct_50d is not None else 'N/A'}% > 50DMA)."
                if thrust_z is not None and div_z is not None
                else "Mixed breadth: thrust active alongside narrow-breadth divergence."
            )
        elif breadth_thrust_active:
            breadth_summary = (
                f"Breadth thrust active (VP Thrust Z {thrust_z:+.2f}; "
                f"{pct_50d if pct_50d is not None else 'N/A'}% > 50DMA)."
                if thrust_z is not None
                else "Breadth thrust active across tracked equity constituents."
            )
        elif narrow_breadth_warning:
            breadth_summary = (
                f"Narrow breadth warning active (divergence Z {div_z:+.2f}; "
                f"{pct_50d if pct_50d is not None else 'N/A'}% > 50DMA)."
                if div_z is not None
                else "Narrow breadth warning active — mega-caps masking weak participation."
            )
        else:
            breadth_summary = (
                f"Balanced market breadth ({pct_50d:.1f}% > 50DMA; Thrust Z {thrust_z:+.2f})."
                if pct_50d is not None and thrust_z is not None
                else "Market breadth neutral with no extreme thrust or narrowing signal."
            )

        raw_alerts = payload.get("lppl_alerts") or payload.get("lppl_active") or []
        alerts: List[Dict[str, Any]] = []
        for item in raw_alerts:
            if not isinstance(item, dict):
                continue
            ctype = str(item.get("climax_type") or item.get("signal") or "").upper()
            if ctype not in ("BUBBLE_CLIMAX", "CRASH_CLIMAX"):
                continue
            tk = str(item.get("ticker") or "").strip().upper()
            if not tk:
                continue
            conf = _sf(
                item.get("confidence_score")
                if item.get("confidence_score") is not None
                else item.get("confidence_pct"),
                1,
            ) or 0.0
            days_tc = item.get("days_to_tc")
            if days_tc is None:
                days_tc = item.get("tc_min_days")
            alerts.append({
                "ticker": tk,
                "asset_name": str(item.get("asset_name") or item.get("name") or tk),
                "climax_type": ctype,
                "confidence_score": conf,
                "days_to_tc": int(days_tc) if days_tc is not None else None,
                "status": str(item.get("status") or item.get("conviction") or ctype),
            })

        alerts.sort(key=lambda x: x["confidence_score"], reverse=True)
        return {
            "status": "OK",
            "as_of_date": rec.as_of_date.isoformat() if rec.as_of_date else None,
            "macro_risk_score": score,
            "macro_risk_regime": regime,
            "breadth_thrust_active": breadth_thrust_active,
            "narrow_breadth_warning": narrow_breadth_warning,
            "breadth_summary": breadth_summary,
            "lppl_climax_alerts": alerts[:3],
            "all_active_climax_tickers": sorted({a["ticker"] for a in alerts}),
        }
    except Exception as exc:
        logger.debug(f"[ArchiveHarvester] VP climax extract notice: {exc}")
        return empty


# ==============================================================================
# Feed 2: Corporate Buyback & Shareholder Yield
# ==============================================================================

def _extract_market_cap_and_div(fund_row: Optional[StockFundamentalsCache]) -> Tuple[Optional[float], Optional[float]]:
    if fund_row is None:
        return None, None
    market_cap_usd: Optional[float] = None
    if fund_row.market_cap_bn is not None and float(fund_row.market_cap_bn) > 0:
        market_cap_usd = float(fund_row.market_cap_bn) * 1e9

    div_yield_pct: Optional[float] = None
    if fund_row.raw_payload_json:
        try:
            raw = json.loads(fund_row.raw_payload_json)
            if isinstance(raw, dict):
                if market_cap_usd is None:
                    mc = raw.get("market_cap_usd") or raw.get("marketCap") or raw.get("market_cap")
                    if mc is not None and float(mc) > 0:
                        market_cap_usd = float(mc)
                dv = raw.get("dividend_yield_pct")
                if dv is not None:
                    div_yield_pct = _sf(dv, 2)
                elif raw.get("dividendYield") is not None:
                    dv_f = float(raw["dividendYield"])
                    div_yield_pct = round(dv_f * 100.0 if 0 < dv_f < 0.25 else dv_f, 2)
        except Exception:
            pass
    return market_cap_usd, div_yield_pct


def _build_single_stock_sy(
    tk: str,
    q_rows: List[BuybackCompanyQuarter],
    fund_row: Optional[StockFundamentalsCache],
) -> Dict[str, Any]:
    if not q_rows:
        return {
            "status": "DATA_UNAVAILABLE",
            "ticker": tk,
            "quarters_count": 0,
            "ttm_gross_buybacks_usd_bn": None,
            "ttm_issuance_usd_bn": None,
            "ttm_net_buybacks_usd_bn": None,
            "net_buyback_yield_pct": None,
            "dividend_yield_pct": None,
            "shareholder_yield_pct": None,
            "dilution_warning": False,
            "plain_english_verdict": f"No SEC buyback filings cached for ${tk}.",
        }

    recent = sorted(q_rows, key=lambda r: r.calendar_quarter or "", reverse=True)[:4]
    gross_vals = [float(r.gross_buybacks_usd_bn) for r in recent if r.gross_buybacks_usd_bn is not None]
    iss_vals = [float(r.issuance_usd_bn) for r in recent if r.issuance_usd_bn is not None]
    net_vals = [
        float(r.net_buybacks_usd_bn)
        if r.net_buybacks_usd_bn is not None
        else float((r.gross_buybacks_usd_bn or 0.0) - (r.issuance_usd_bn or 0.0))
        for r in recent
    ]

    ttm_gross = round(sum(gross_vals), 4) if gross_vals else None
    ttm_iss = round(sum(iss_vals), 4) if iss_vals else None
    ttm_net = round(sum(net_vals), 4) if net_vals else None

    mcap_usd, div_yield_pct = _extract_market_cap_and_div(fund_row)
    net_bb_yield: Optional[float] = None
    if ttm_net is not None and mcap_usd is not None and mcap_usd > 0:
        net_bb_yield = round((ttm_net * 1e9 / mcap_usd) * 100.0, 2)
    sh_yield: Optional[float] = (
        round(net_bb_yield + (div_yield_pct or 0.0), 2) if net_bb_yield is not None else None
    )
    dilution_warning = bool(ttm_iss is not None and ttm_gross is not None and ttm_iss > ttm_gross)

    if dilution_warning:
        verdict = (
            f"Net diluter: share issuance (${ttm_iss:.2f}B) exceeds gross repurchases (${ttm_gross:.2f}B)"
            + (f" ({sh_yield:+.2f}% total shareholder yield)." if sh_yield is not None else ".")
        )
    elif sh_yield is not None and sh_yield >= 3.0:
        verdict = f"Strong net share cannibal ({sh_yield:+.2f}% total shareholder yield; {net_bb_yield:+.2f}% net buyback)."
    elif sh_yield is not None and sh_yield >= 0.0:
        verdict = f"Net capital returner ({sh_yield:+.2f}% shareholder yield; {net_bb_yield:+.2f}% net buyback)."
    elif sh_yield is not None:
        verdict = f"Mild net share dilution ({sh_yield:+.2f}% total shareholder yield)."
    else:
        verdict = f"TTM gross buybacks ${ttm_gross or 0.0:.2f}B across {len(recent)} cached quarter(s); market cap unavailable for yield."

    return {
        "status": "OK",
        "ticker": tk,
        "quarters_count": len(recent),
        "latest_quarter": recent[0].calendar_quarter,
        "ttm_gross_buybacks_usd_bn": ttm_gross,
        "ttm_issuance_usd_bn": ttm_iss,
        "ttm_net_buybacks_usd_bn": ttm_net,
        "net_buyback_yield_pct": net_bb_yield,
        "dividend_yield_pct": div_yield_pct,
        "shareholder_yield_pct": sh_yield,
        "dilution_warning": dilution_warning,
        "plain_english_verdict": verdict,
    }


def extract_shareholder_yield_feed(db: Session, ticker: Optional[str] = None) -> Dict[str, Any]:
    """Extracts USA/sector aggregate buybacks (`ticker=None`) or single-stock shareholder yield."""
    if ticker is None or not str(ticker).strip():
        empty_agg = {
            "status": "DATA_UNAVAILABLE",
            "latest_quarter": None,
            "us_ttm_gross_buybacks_bn": None,
            "us_ttm_net_buybacks_bn": None,
            "us_buyback_yoy_pct": None,
            "top_3_sectors_by_net_buybacks": [],
            "bottom_3_sectors_by_net_buybacks": [],
        }
        try:
            rows = (
                db.query(BuybackQuarterlyAggregate)
                .filter(BuybackQuarterlyAggregate.country_iso3 == "USA")
                .order_by(BuybackQuarterlyAggregate.calendar_quarter.desc())
                .all()
            )
            if not rows:
                return empty_agg

            by_sector: Dict[str, List[BuybackQuarterlyAggregate]] = {}
            for r in rows:
                by_sector.setdefault(str(r.gics_sector or "ALL"), []).append(r)

            all_rows = by_sector.get("ALL") or []
            if not all_rows:
                return empty_agg
            latest = all_rows[0]
            trail_4 = all_rows[:4]
            us_ttm_gross = _sf(
                latest.ttm_buybacks_usd_bn
                if latest.ttm_buybacks_usd_bn is not None
                else sum(float(x.gross_buybacks_usd_bn or 0.0) for x in trail_4),
                2,
            )
            us_ttm_net = _sf(
                sum(
                    float(x.net_buybacks_usd_bn if x.net_buybacks_usd_bn is not None else (x.gross_buybacks_usd_bn or 0.0))
                    for x in trail_4
                ),
                2,
            )
            us_yoy = _sf(
                latest.ttm_yoy_roc_pct if latest.ttm_yoy_roc_pct is not None else latest.yoy_roc_pct,
                2,
            )

            sector_items: List[Dict[str, Any]] = []
            for sec, s_rows in by_sector.items():
                if sec.upper() == "ALL":
                    continue
                t4 = s_rows[:4]
                ttm_net = round(
                    sum(
                        float(x.net_buybacks_usd_bn if x.net_buybacks_usd_bn is not None else (x.gross_buybacks_usd_bn or 0.0))
                        for x in t4
                    ),
                    2,
                )
                s_yoy = _sf(
                    t4[0].ttm_yoy_roc_pct if t4[0].ttm_yoy_roc_pct is not None else t4[0].yoy_roc_pct,
                    2,
                )
                sector_items.append({
                    "gics_sector": sec,
                    "ttm_net_buybacks_bn": ttm_net,
                    "yoy_pct": s_yoy,
                })

            sector_items.sort(key=lambda x: x["ttm_net_buybacks_bn"], reverse=True)
            return {
                "status": "OK",
                "latest_quarter": latest.calendar_quarter,
                "us_ttm_gross_buybacks_bn": us_ttm_gross,
                "us_ttm_net_buybacks_bn": us_ttm_net,
                "us_buyback_yoy_pct": us_yoy,
                "top_3_sectors_by_net_buybacks": sector_items[:3],
                "bottom_3_sectors_by_net_buybacks": list(reversed(sector_items[-3:])) if sector_items else [],
            }
        except Exception as exc:
            logger.debug(f"[ArchiveHarvester] Buyback aggregate extract notice: {exc}")
            return empty_agg

    clean_tk = str(ticker).strip().upper().lstrip("$")
    try:
        meta = db.query(SecCompanyMetadata).filter(SecCompanyMetadata.ticker == clean_tk).first()
        cik10 = meta.cik10 if (meta and meta.cik10) else None
        q = db.query(BuybackCompanyQuarter)
        if cik10:
            q_rows = (
                q.filter(
                    (BuybackCompanyQuarter.entity_key == clean_tk)
                    | (BuybackCompanyQuarter.cik10 == cik10)
                )
                .order_by(BuybackCompanyQuarter.calendar_quarter.desc())
                .limit(4)
                .all()
            )
        else:
            q_rows = (
                q.filter(BuybackCompanyQuarter.entity_key == clean_tk)
                .order_by(BuybackCompanyQuarter.calendar_quarter.desc())
                .limit(4)
                .all()
            )
        fund_row = db.query(StockFundamentalsCache).filter(StockFundamentalsCache.ticker == clean_tk).first()
        return _build_single_stock_sy(clean_tk, q_rows, fund_row)
    except Exception as exc:
        logger.debug(f"[ArchiveHarvester] Single-stock buyback extract notice for {clean_tk}: {exc}")
        return _build_single_stock_sy(clean_tk, [], None)


def extract_shareholder_yield_batch(db: Session, tickers: List[str]) -> Dict[str, Dict[str, Any]]:
    """Single batched DB pass (zero N+1 queries) returning Shareholder Yield for many tickers."""
    clean_tks = sorted({str(t).strip().upper().lstrip("$") for t in tickers if t and str(t).strip()})
    if not clean_tks:
        return {}
    try:
        metas = db.query(SecCompanyMetadata).filter(SecCompanyMetadata.ticker.in_(clean_tks)).all()
        cik_by_tk = {m.ticker: m.cik10 for m in metas if m.cik10}
        all_ciks = sorted(set(cik_by_tk.values()))

        q_filter = BuybackCompanyQuarter.entity_key.in_(clean_tks)
        if all_ciks:
            q_filter = q_filter | BuybackCompanyQuarter.cik10.in_(all_ciks)
        bcq_rows = db.query(BuybackCompanyQuarter).filter(q_filter).all()

        rows_by_ekey: Dict[str, List[BuybackCompanyQuarter]] = {}
        rows_by_cik: Dict[str, List[BuybackCompanyQuarter]] = {}
        for r in bcq_rows:
            if r.entity_key:
                rows_by_ekey.setdefault(r.entity_key.upper(), []).append(r)
            if r.cik10:
                rows_by_cik.setdefault(str(r.cik10), []).append(r)

        fund_rows = db.query(StockFundamentalsCache).filter(StockFundamentalsCache.ticker.in_(clean_tks)).all()
        fund_map = {f.ticker.upper(): f for f in fund_rows if f.ticker}

        out: Dict[str, Dict[str, Any]] = {}
        for tk in clean_tks:
            matched = list(rows_by_ekey.get(tk) or [])
            if not matched and tk in cik_by_tk:
                matched = list(rows_by_cik.get(cik_by_tk[tk]) or [])
            out[tk] = _build_single_stock_sy(tk, matched, fund_map.get(tk))
        return out
    except Exception as exc:
        logger.debug(f"[ArchiveHarvester] Batch buyback extract notice: {exc}")
        return {}


# ==============================================================================
# Feed 3: Physical Commodity Term-Structure Carry & Howell Shadow Liquidity
# ==============================================================================

def build_commodities_harvest_payload(dashboard_payload: Dict[str, Any]) -> Dict[str, Any]:
    """Pure transformer extracting Structures #1, #2, and #3 highlights into a compact cache blob."""
    s1 = (dashboard_payload or {}).get("structure_1_term_structure") or {}
    s2 = (dashboard_payload or {}).get("structure_2_shadow_plumbing") or {}
    s3 = (dashboard_payload or {}).get("structure_3_feedback_loops") or {}

    matrix = s1.get("term_structure_matrix") or []
    ranked_carry: List[Dict[str, Any]] = []
    for row in matrix:
        if not isinstance(row, dict):
            continue
        roll_y = _sf(row.get("annualized_roll_yield_pct"), 2)
        adj_c = _sf(row.get("rate_adjusted_net_convenience_yield_pct"), 2)
        c_state = str(row.get("curve_state") or "DATA_UNAVAILABLE").upper()
        if c_state == "DATA_UNAVAILABLE" and roll_y is not None:
            c_state = "BACKWARDATION" if roll_y > 0.0 else ("CONTANGO" if roll_y < 0.0 else "FLAT")
        ranked_carry.append({
            "symbol": str(row.get("spot_ticker") or row.get("futures_etf") or "").upper(),
            "futures_etf": str(row.get("futures_etf") or "").upper() or None,
            "name": str(row.get("commodity") or row.get("spot_ticker") or ""),
            "curve_state": c_state,
            "roll_yield_ann_pct": roll_y,
            "rate_adjusted_carry_pct": adj_c,
            "eia_inventory_z": _sf(row.get("inventory_z"), 2),
            "cftc_net_z": _sf(row.get("cot_spec_pct_oi"), 2),
        })

    ranked_carry.sort(
        key=lambda x: (x["rate_adjusted_carry_pct"] is not None, x["rate_adjusted_carry_pct"] if x["rate_adjusted_carry_pct"] is not None else -9999.0),
        reverse=True,
    )

    top_back = [
        r for r in ranked_carry
        if r["curve_state"] == "BACKWARDATION" or (r["rate_adjusted_carry_pct"] is not None and r["rate_adjusted_carry_pct"] > 0 and r["roll_yield_ann_pct"] is not None and r["roll_yield_ann_pct"] >= 0)
    ][:3]
    top_cont = sorted(
        [r for r in ranked_carry if r["curve_state"] == "CONTANGO" or (r["roll_yield_ann_pct"] is not None and r["roll_yield_ann_pct"] < 0)],
        key=lambda x: x["roll_yield_ann_pct"] if x["roll_yield_ann_pct"] is not None else 9999.0,
    )[:3]

    cu_au = s3.get("copper_gold_barometer") or {}
    au_oil = s3.get("gold_to_oil_ratio_comps") or {}
    cayman = s2.get("module_2c_cayman_basis_trade") or {}
    liq_betas = s3.get("global_liquidity_betas") or {}

    sofr_iorb = _sf(cayman.get("sofr_minus_iorb_bps"), 1)
    cayman_stress = (
        str(cayman.get("stress_status") or "").upper()
        or ("ELEVATED" if (sofr_iorb is not None and sofr_iorb > 5.0) else ("CALM" if sofr_iorb is not None else "DATA_UNAVAILABLE"))
    )

    return {
        "status": "OK" if ranked_carry else "DATA_UNAVAILABLE",
        "as_of_utc": (dashboard_payload or {}).get("as_of_utc") or datetime.now(timezone.utc).isoformat(),
        "ranked_carry": ranked_carry,
        "top_backwardation": top_back,
        "top_contango": top_cont,
        "copper_gold_barometer": {
            "ratio": _sf(cu_au.get("copper_gold_ratio"), 5),
            "ratio_200d_sma": _sf(cu_au.get("ratio_200d_sma"), 5),
            "z_60d": _sf(cu_au.get("z_score_60d") if cu_au.get("z_score_60d") is not None else cu_au.get("z_60d"), 2),
            "signal": str(cu_au.get("trend_state") or cu_au.get("signal") or "DATA_UNAVAILABLE"),
        },
        "gold_oil_ratio": _sf(au_oil.get("gold_oil_ratio"), 2),
        "howell_shadow_liquidity": {
            "status": "OK" if cayman else "DATA_UNAVAILABLE",
            "cayman_basis_stress": cayman_stress,
            "sofr_minus_iorb_bps": sofr_iorb,
            "summary": str(liq_betas.get("howell_summary") or cayman.get("summary") or "Shadow liquidity & Cayman basis telemetry synced."),
        },
    }


def extract_physical_commodity_carry_feed(db: Optional[Session] = None) -> Dict[str, Any]:
    """Reads `commodities_harvest_feed_v1` strictly from `StockCompressedStore` (`macro_liquidity_cache`)."""
    empty = {
        "status": "DATA_UNAVAILABLE",
        "as_of_utc": None,
        "ranked_carry": [],
        "top_backwardation": [],
        "top_contango": [],
        "copper_gold_barometer": {},
        "gold_oil_ratio": None,
        "howell_shadow_liquidity": {"status": "DATA_UNAVAILABLE"},
    }
    try:
        decoded = StockCompressedStore.get_macro_liquidity_payload(
            COMMODITIES_HARVEST_CACHE_KEY,
            max_age_seconds=14 * 86400,
        )
        if not isinstance(decoded, dict) or not decoded.get("status"):
            return empty
        return decoded
    except Exception as exc:
        logger.debug(f"[ArchiveHarvester] Commodities carry extract notice: {exc}")
        return empty


def _save_commodities_harvest_row(db: Optional[Session], harvest_payload: Dict[str, Any]) -> bool:
    """Persists `commodities_harvest_feed_v1` via `StockCompressedStore` only if semantic hash changed."""
    new_hash = compute_semantic_hash(harvest_payload)
    try:
        prev = StockCompressedStore.get_macro_liquidity_payload(
            COMMODITIES_HARVEST_CACHE_KEY,
            max_age_seconds=30 * 86400,
        )
        if isinstance(prev, dict) and prev.get("_semantic_hash") == new_hash:
            return False
    except Exception:
        pass

    to_store = dict(harvest_payload)
    to_store["_semantic_hash"] = new_hash
    StockCompressedStore.save_macro_liquidity_payload(COMMODITIES_HARVEST_CACHE_KEY, to_store)
    return True


async def persist_commodities_harvest_feed_async(
    db: Session,
    dashboard_payload: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Async helper for `economy_resync.py` to persist `commodities_harvest_feed_v1`."""
    if dashboard_payload is None:
        try:
            from app.quant_engine.commodities_engine import CommoditiesAndAlternativesEngine
        except ImportError:
            from backend.app.quant_engine.commodities_engine import CommoditiesAndAlternativesEngine
        dashboard_payload = await CommoditiesAndAlternativesEngine.build_dashboard_payload(force=False, force_slow=False)

    harvest = build_commodities_harvest_payload(dashboard_payload or {})
    written = _save_commodities_harvest_row(db, harvest)
    return {"status": harvest.get("status"), "written": written, "count": len(harvest.get("ranked_carry") or [])}


def persist_commodities_harvest_feed(
    db: Session,
    dashboard_payload: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Sync helper for `orchestrator.py` and scripts to persist `commodities_harvest_feed_v1`."""
    if dashboard_payload is None:
        try:
            from app.quant_engine.commodities_engine import CommoditiesAndAlternativesEngine
        except ImportError:
            from backend.app.quant_engine.commodities_engine import CommoditiesAndAlternativesEngine
        coro = CommoditiesAndAlternativesEngine.build_dashboard_payload(force=False, force_slow=False)
        try:
            asyncio.get_running_loop()
            # Fallback if called inside an active event loop: run in fresh loop inside worker
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                dashboard_payload = pool.submit(asyncio.run, coro).result(timeout=45.0)
        except RuntimeError:
            dashboard_payload = asyncio.run(coro)

    harvest = build_commodities_harvest_payload(dashboard_payload or {})
    written = _save_commodities_harvest_row(db, harvest)
    return {"status": harvest.get("status"), "written": written, "count": len(harvest.get("ranked_carry") or [])}
