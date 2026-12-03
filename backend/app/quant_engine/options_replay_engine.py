"""
backend/app/quant_engine/options_replay_engine.py
================================================
Historical Options Analysis & Postmortem Academy Engine (`/options-replay`):
1. OPEX & Post-OPEX Calendar (Good Friday-aware 3rd Friday + days_to_opex)
2. OHLCV + Unadjusted Real-Money Cash Volume Ledger Seeding (`Weak`/`Usual`/`Strong`)
3. Predictive Structure Synthesizer (8 Scenarios + 10 Plain-English Icon Tags)
4. Deterministic Hindsight Postmortem Engine (`CONFIRMED` / `OVERRIDDEN` / `WHIPSAW` / `NEUTRAL`)
5. Resumable 1Y MarketData.app Backfill & Ongoing D-1 Accumulation (< 60ms DB reads)
"""

import asyncio
import json
import logging
import math
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import yfinance as yf
from sqlalchemy import desc

try:
    from app.data_clients.marketdata_client import MarketDataClient
    from app.db import SessionLocal
    from app.models.db_models import (
        OptionsDailyReplayLedger,
        OptionsStrikeDailyArchive,
        OptionsVolHistory,
    )
    from app.quant_engine.iv_greeks_solver import (
        compute_daily_chain_metrics,
        decompress_strike_ladder,
    )
    from app.quant_engine.options_dual_clock import (
        _is_us_market_open,
        ensure_move_and_rf_backfilled,
        refresh_options_vol_history,
        safe_float,
        safe_int,
    )
except ImportError:
    from backend.app.data_clients.marketdata_client import MarketDataClient
    from backend.app.db import SessionLocal
    from backend.app.models.db_models import (
        OptionsDailyReplayLedger,
        OptionsStrikeDailyArchive,
        OptionsVolHistory,
    )
    from backend.app.quant_engine.iv_greeks_solver import (
        compute_daily_chain_metrics,
        decompress_strike_ladder,
    )
    from backend.app.quant_engine.options_dual_clock import (
        _is_us_market_open,
        ensure_move_and_rf_backfilled,
        refresh_options_vol_history,
        safe_float,
        safe_int,
    )

logger = logging.getLogger("macropulse.options_replay")

BASE_LAYER_TICKERS: List[str] = [
    "SPY", "QQQ", "IWM", "TLT", "HYG", "GLD", "XLE", "NVDA", "AAPL", "EEM"
]

_BACKFILL_STATUS: Dict[str, Dict[str, Any]] = {}
_BACKFILL_TASKS: Dict[str, asyncio.Task] = {}


def get_backfill_status(ticker: Optional[str] = None) -> Dict[str, Any]:
    if ticker:
        sym = ticker.strip().upper()
        return dict(_BACKFILL_STATUS.get(sym, {
            "ticker": sym,
            "running": False,
            "status": "IDLE",
            "completed_days": 0,
            "total_days": 0,
            "fetched_days": 0,
            "skipped_days": 0,
            "credits_remaining": None,
            "last_error": None,
        }))
    return {k: dict(v) for k, v in _BACKFILL_STATUS.items()}


def is_backfill_running(ticker: str) -> bool:
    sym = ticker.strip().upper()
    t = _BACKFILL_TASKS.get(sym)
    return bool(t is not None and not t.done())


# ==============================================================================
# 1. EXACT OPEX CALENDAR (3RD FRIDAY, GOOD FRIDAY-SAFE)
# ==============================================================================
def _easter_sunday(year: int) -> date:
    """Anonymous Gregorian Easter algorithm."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def get_monthly_opex_date(year: int, month: int) -> date:
    """Standard 3rd Friday of the month; shifts to Thursday if 3rd Friday is Good Friday."""
    first = date(year, month, 1)
    # Friday = 4
    offset = (4 - first.weekday()) % 7
    third_friday = first + timedelta(days=offset + 14)
    good_friday = _easter_sunday(year) - timedelta(days=2)
    if third_friday == good_friday:
        return third_friday - timedelta(days=1)
    return third_friday


def compute_opex_calendar_map(trade_dates: List[date]) -> Dict[date, Dict[str, Any]]:
    """Computes Monthly OPEX, Quarterly OPEX, Post-OPEX Unpin, and Days-to-OPEX for ordered trading days."""
    if not trade_dates:
        return {}
    sorted_dates = sorted(set(trade_dates))
    opex_months: List[date] = []
    min_y, max_y = sorted_dates[0].year, sorted_dates[-1].year + 1
    for y in range(min_y, max_y + 1):
        for m in range(1, 13):
            opex_months.append(get_monthly_opex_date(y, m))
    opex_months.sort()

    # Map each theoretical OPEX date to the actual trading day on or immediately prior in sorted_dates
    actual_opex_dates: Dict[date, int] = {}
    for od in opex_months:
        candidates = [d for d in sorted_dates if (od - timedelta(days=4)) <= d <= od]
        if candidates:
            actual_opex_dates[candidates[-1]] = od.month

    out: Dict[date, Dict[str, Any]] = {}
    prev_was_opex = False
    for td in sorted_dates:
        is_m_opex = td in actual_opex_dates
        is_q_opex = bool(is_m_opex and actual_opex_dates[td] in (3, 6, 9, 12))
        next_opex = next((od for od in opex_months if od >= td), opex_months[-1])
        dte = max(0, (next_opex - td).days)
        is_unpin = bool(prev_was_opex and not is_m_opex)
        out[td] = {
            "is_monthly_opex": is_m_opex,
            "is_quarterly_opex": is_q_opex,
            "is_post_opex_unpin": is_unpin,
            "days_to_opex": dte,
        }
        prev_was_opex = is_m_opex
    return out


# ==============================================================================
# 2. PREDICTIVE TAGS & 8-SCENARIO SYNTHESIZER
# ==============================================================================
def synthesize_daily_predictive_state(
    ledger_row: Dict[str, Any],
    macro_vol: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Synthesizes live GEX/Vanna/Charm, Cash Volume, and Macro-Vol metrics into
    Scenario Archetype (1-8) and Section 5 Plain-English Tags & Icons.
    """
    mv = macro_vol or {}
    has_chain = str(ledger_row.get("chain_source") or "NONE") != "NONE"
    net_gex = float(ledger_row.get("net_gex_m") or 0.0)
    net_vanna = float(ledger_row.get("net_vanna_m") or 0.0)
    net_charm = float(ledger_row.get("net_charm_m") or 0.0)
    gex_str = str(ledger_row.get("gex_strength") or "Weak")
    vanna_str = str(ledger_row.get("vanna_strength") or "Weak")
    charm_str = str(ledger_row.get("charm_strength") or "Weak")

    spot = float(ledger_row.get("close") or 0.0)
    flip = ledger_row.get("gamma_flip")
    call_wall = ledger_row.get("oi_call_wall")
    put_wall = ledger_row.get("oi_put_wall")
    vg_call = ledger_row.get("vgex_call_wall")
    vg_put = ledger_row.get("vgex_put_wall")
    oi_vg_status = str(ledger_row.get("oi_vs_vgex_status") or "WALLS_CONFIRMED")

    vol_pct = float(ledger_row.get("vol_vs_adv_pct") or 100.0)
    is_post_unpin = bool(ledger_row.get("is_post_opex_unpin"))
    is_m_opex = bool(ledger_row.get("is_monthly_opex"))
    dte = int(ledger_row.get("days_to_opex") or 15)

    slope = float(mv.get("term_slope_30_93") or 0.95)
    vrp_z = float(mv.get("vrp_z_252d") or 0.0)
    inv_ratio = float(mv.get("inverse_etf_vol_ratio") or 30.0)
    move_val = float(mv.get("move_index") or 95.0)

    tags: List[Dict[str, str]] = []

    if has_chain:
        pos_gex = net_gex > 0 or (flip is not None and spot >= float(flip))
        pos_vanna = net_vanna >= 0
        pos_charm = net_charm >= 0

        if pos_gex and pos_vanna and pos_charm and (gex_str in ("Moderate", "Strong") or charm_str in ("Moderate", "Strong")):
            tags.append({
                "icon": "🧲",
                "label": "OPEX Melt-Up",
                "severity": "POSITIVE",
                "meaning": "Shock-absorber dealers + put decay; 65-75% slow grind/pin toward Call Wall",
            })
        elif (not pos_gex) and pos_vanna and pos_charm and (gex_str == "Strong" or pos_vanna):
            tags.append({
                "icon": "🚀",
                "label": "Vanna Squeeze",
                "severity": "AMBER",
                "meaning": "Below Flip; any IV crush unleashes rapid mechanical dealer short-covering",
            })
        elif (not pos_gex) and (not pos_vanna) and (not pos_charm) and gex_str in ("Moderate", "Strong"):
            tags.append({
                "icon": "💥",
                "label": "Gamma Cascade",
                "severity": "NEGATIVE",
                "meaning": "All dealer flows sell together; 75-85% downside tail risk & wide swings",
            })

        if oi_vg_status == "BREAKOUT_REPRICING_UP" or (vg_call is not None and call_wall is not None and float(vg_call) > float(call_wall)):
            tags.append({
                "icon": "📈",
                "label": "Dealers Repricing Up",
                "severity": "POSITIVE",
                "meaning": "Fresh intraday call volume lifting resistance before tomorrow's OI updates",
            })
        if oi_vg_status == "BREAKDOWN_REPRICING_DOWN" or (vg_put is not None and put_wall is not None and float(vg_put) < float(put_wall)):
            tags.append({
                "icon": "📉",
                "label": "Dealers Repricing Down",
                "severity": "NEGATIVE",
                "meaning": "Fresh intraday put volume pushing support lower",
            })

    if vol_pct > 125.0:
        tags.append({
            "icon": "🌊",
            "label": "Cash Overriding Dealers",
            "severity": "AMBER",
            "meaning": "Institutional cash flow swamping GEX walls; expect clean trend follow-through",
        })

    if slope > 1.02:
        tags.append({
            "icon": "⚠️",
            "label": "Vol Backwardation",
            "severity": "NEGATIVE",
            "meaning": "Acute near-term stress (VIX > VIX3M); avoid selling puts or catching first dip",
        })

    if inv_ratio > 50.0:
        tags.append({
            "icon": "🔥",
            "label": "Retail Capitulation",
            "severity": "POSITIVE",
            "meaning": "Inverse leveraged ETF volume >50%; high probability of 5-day snapback",
        })

    if move_val > 110.0:
        tags.append({
            "icon": "🏦",
            "label": "MOVE Bond Stress",
            "severity": "NEGATIVE",
            "meaning": "Rates volatility co-signing equity fragility (MOVE > 110)",
        })

    if is_post_unpin:
        tags.append({
            "icon": "🔓",
            "label": "Post-OPEX Unpin",
            "severity": "AMBER",
            "meaning": "Yesterday's OPEX gamma vanished; range-expansion breakout window open",
        })

    # Assign 1-8 Scenario Archetype & Bias
    if has_chain:
        pos_gex = net_gex >= 0
        pos_vanna = net_vanna >= 0
        pos_charm = net_charm >= 0

        if pos_gex and pos_vanna and pos_charm:
            s_code, s_label, bias = 1, "+G / +V / +C Cushion Melt-Up", "BULLISH"
        elif pos_gex and not pos_vanna and pos_charm:
            s_code, s_label, bias = 2, "+G / -V / +C Dip-Buy Pin", "PIN_RANGE"
        elif pos_gex and not pos_charm:
            s_code, s_label, bias = 3, "+G / -C Ceiling Grind", "PIN_RANGE"
        elif not pos_gex and pos_vanna and pos_charm:
            s_code, s_label, bias = 4, "-G / +V / +C Vanna Squeeze", "VOL_EXPANSION"
        elif not pos_gex and not pos_vanna and pos_charm:
            s_code, s_label, bias = 5, "-G / -V / +C Split Floor", "VOL_EXPANSION"
        elif not pos_gex and not pos_vanna and not pos_charm:
            s_code, s_label, bias = 6, "-G / -V / -C Gamma Cascade", "BEARISH"
        elif vol_pct > 125.0:
            s_code, s_label, bias = 7, "Cash-Volume Dealer Override", "VOL_EXPANSION"
        else:
            s_code, s_label, bias = 8, "Balanced Macro-Vol Regime", "PIN_RANGE"

        if vol_pct > 125.0 and gex_str != "Strong":
            driver = f"Real-Money Cash Flow ({vol_pct:.0f}% ADV)"
        elif slope > 1.02 or move_val > 110.0:
            driver = "Macro-Vol Stress Co-Signer"
        elif gex_str in ("Strong", "Moderate"):
            driver = f"Dealer GEX ({'+' if net_gex >= 0 else ''}{net_gex:.1f}M, {gex_str})"
        elif vanna_str == "Strong":
            driver = f"Dealer Vanna ({net_vanna:+.1f}M, Strong)"
        elif is_m_opex or is_post_unpin or dte <= 3:
            driver = "OPEX Pin / Post-OPEX Unpin"
        else:
            driver = "Carry & Vol Term Structure"
    else:
        # OHLCV + Macro-Vol only (before MarketData backfill finishes)
        if slope > 1.02:
            s_code, s_label, bias = 6, "Macro Backwardation Stress", "BEARISH"
            driver = f"VIX/VIX3M Backwardation ({slope:.2f})"
        elif inv_ratio > 50.0:
            s_code, s_label, bias = 4, "Inverse ETF Capitulation Setup", "BULLISH"
            driver = f"Inverse ETF Panic ({inv_ratio:.1f}%)"
        elif vol_pct > 125.0:
            s_code, s_label, bias = 7, "High Cash Volume Flow Day", "VOL_EXPANSION"
            driver = f"Strong Cash Volume ({vol_pct:.0f}% ADV)"
        elif is_post_unpin:
            s_code, s_label, bias = 8, "Post-OPEX Unpin Window", "VOL_EXPANSION"
            driver = "OPEX Gamma Expiration"
        elif vrp_z >= 0.5 and slope < 0.95:
            s_code, s_label, bias = 1, "Contango Carry Regime", "BULLISH"
            driver = f"VRP Z {vrp_z:+.2f}s & Steep Contango"
        else:
            s_code, s_label, bias = 8, "OHLCV + Macro-Vol Baseline", "PIN_RANGE"
            driver = "Macro-Vol (Run 1Y Backfill for GEX)"

    return {
        "scenario_code": s_code,
        "scenario_label": s_label,
        "dominant_driver": driver,
        "predictive_bias": bias,
        "structure_tags": tags,
        "structure_tags_json": json.dumps(tags),
    }


# ==============================================================================
# 3. DETERMINISTIC HINDSIGHT POSTMORTEM ENGINE (NO LLM COST)
# ==============================================================================
def run_postmortem_pass(
    ticker: str,
    prefetched_vol_map: Optional[Dict[date, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Computes forward 1d/5d returns, 5d Max DD, 5d RV, High-Impact flags, and deterministic
    Day T-1 -> Day T verdicts (`CONFIRMED` / `OVERRIDDEN` / `WHIPSAW` / `NEUTRAL`).
    """
    sym = ticker.strip().upper()
    with SessionLocal() as db:
        rows: List[OptionsDailyReplayLedger] = (
            db.query(OptionsDailyReplayLedger)
            .filter(OptionsDailyReplayLedger.ticker == sym)
            .order_by(OptionsDailyReplayLedger.trade_date.asc())
            .all()
        )
        if not rows:
            return {"ticker": sym, "rows_updated": 0}

        if prefetched_vol_map is not None:
            vol_map = prefetched_vol_map
        else:
            vol_rows = (
                db.query(
                    OptionsVolHistory.trade_date,
                    OptionsVolHistory.vix,
                    OptionsVolHistory.term_slope_30_93,
                    OptionsVolHistory.vrp_z_252d,
                    OptionsVolHistory.inverse_etf_vol_ratio,
                    OptionsVolHistory.move_index,
                )
                .filter(OptionsVolHistory.trade_date >= rows[0].trade_date)
                .all()
            )
            vol_map = {
                vr[0]: {
                    "vix": vr[1],
                    "term_slope_30_93": vr[2],
                    "vrp_z_252d": vr[3],
                    "inverse_etf_vol_ratio": vr[4],
                    "move_index": vr[5],
                }
                for vr in vol_rows
            }

        n = len(rows)
        closes = [float(r.close or 0.0) for r in rows]
        lows = [float(r.low or closes[i]) for i, r in enumerate(rows)]
        rets = [float(r.daily_return_pct or 0.0) for r in rows]

        for i, rec in enumerate(rows):
            mv = vol_map.get(rec.trade_date) or {}
            # Refresh synthesized tags/scenario alongside macro_vol
            pred = synthesize_daily_predictive_state(rec.to_dict(), mv)
            rec.scenario_code = pred["scenario_code"]
            rec.scenario_label = pred["scenario_label"]
            rec.dominant_driver = pred["dominant_driver"]
            rec.predictive_bias = pred["predictive_bias"]
            rec.structure_tags_json = pred["structure_tags_json"]

            # Forward 1d & 5d outcomes
            c0 = closes[i]
            if i + 1 < n and c0 > 0:
                rec.fwd_1d_return_pct = safe_float(((closes[i + 1] - c0) / c0) * 100.0, 0.0, 2)
            else:
                rec.fwd_1d_return_pct = None

            if i + 5 < n and c0 > 0:
                c5 = closes[i + 5]
                fwd_ret5 = ((c5 - c0) / c0) * 100.0
                min_low5 = min(lows[i + 1: i + 6])
                max_dd5 = ((min_low5 - c0) / c0) * 100.0
                ret_slice = np.array(rets[i + 1: i + 6], dtype=float) / 100.0
                rv5 = float(np.std(ret_slice, ddof=1) * math.sqrt(252.0) * 100.0) if len(ret_slice) > 1 else 0.0
                rec.fwd_5d_return_pct = safe_float(fwd_ret5, 0.0, 2)
                rec.fwd_5d_max_dd_pct = safe_float(max_dd5, 0.0, 2)
                rec.fwd_5d_rv = safe_float(rv5, 0.0, 2)
            else:
                rec.fwd_5d_return_pct = None
                rec.fwd_5d_max_dd_pct = None
                rec.fwd_5d_rv = None

            # Section 6 High-Impact Day trigger
            abs_ret = abs(float(rec.daily_return_pct or 0.0))
            vol_pct = float(rec.vol_vs_adv_pct or 100.0)
            slope = float(mv.get("term_slope_30_93") or 0.95)
            inv_r = float(mv.get("inverse_etf_vol_ratio") or 30.0)
            move_v = float(mv.get("move_index") or 95.0)
            strong_neg_gex = (rec.net_gex_m is not None and rec.net_gex_m < 0 and rec.gex_strength == "Strong")
            rec.is_high_impact_day = bool(
                abs_ret >= 1.5
                or vol_pct >= 135.0
                or slope > 1.02
                or inv_r > 50.0
                or move_v > 110.0
                or strong_neg_gex
                or bool(rec.is_monthly_opex)
                or bool(rec.is_post_opex_unpin)
            )

            # Previous-Day Postmortem (compare T-1 prediction to T actual candle)
            if i == 0:
                rec.prev_day_verdict = "NEUTRAL"
                rec.prev_day_postmortem = "Initial day in replay window (no prior T-1 signal to grade)."
            else:
                prev = rows[i - 1]
                prev_mv = vol_map.get(prev.trade_date) or {}
                has_prev_chain = (prev.chain_source or "NONE") != "NONE"
                o_t = float(rec.open or closes[i])
                h_t = float(rec.high or closes[i])
                l_t = float(rec.low or closes[i])
                range_pct = ((h_t - l_t) / max(1e-4, o_t)) * 100.0
                ret_t = float(rec.daily_return_pct or 0.0)
                vol_t = float(rec.vol_vs_adv_pct or 100.0)

                prev_gex = float(prev.net_gex_m or 0.0)
                prev_gex_str = str(prev.gex_strength or "Weak")
                cw = prev.oi_call_wall
                pw = prev.oi_put_wall
                prev_slope = float(prev_mv.get("term_slope_30_93") or 0.95)
                prev_inv = float(prev_mv.get("inverse_etf_vol_ratio") or 30.0)

                if has_prev_chain:
                    if prev_gex >= 0:
                        broke_cw = cw is not None and closes[i] > float(cw)
                        broke_pw = pw is not None and closes[i] < float(pw)
                        if (broke_cw or broke_pw) and vol_t > 125.0:
                            wall_hit = f"Call Wall (${cw:.0f})" if broke_cw else f"Put Wall (${pw:.0f})"
                            rec.prev_day_verdict = "OVERRIDDEN"
                            rec.prev_day_postmortem = (
                                f"Yesterday's +GEX pin was overridden by Strong Cash Volume ({vol_t:.0f}% ADV), "
                                f"breaking cleanly past {wall_hit} ({ret_t:+.2f}%)."
                            )
                        elif range_pct >= 1.75 and vol_t <= 125.0 and abs(ret_t) < 0.6:
                            rec.prev_day_verdict = "WHIPSAW"
                            rec.prev_day_postmortem = (
                                f"Yesterday's +GEX cushion saw an unexpected {range_pct:.2f}% intraday whip "
                                f"before closing {ret_t:+.2f}% inside range."
                            )
                        elif broke_cw or broke_pw:
                            wall_hit = f"Call Wall (${cw:.0f})" if broke_cw else f"Put Wall (${pw:.0f})"
                            rec.prev_day_verdict = "OVERRIDDEN"
                            rec.prev_day_postmortem = (
                                f"Yesterday's +GEX {prev_gex_str} {wall_hit} gave way on a {ret_t:+.2f}% trend push "
                                f"(range {range_pct:.2f}%, Cash Vol {vol_t:.0f}% ADV)."
                            )
                        else:
                            if cw is not None and h_t >= float(cw) * 0.992:
                                note = f"Call Wall (${cw:.0f}) capped today's high (${h_t:.2f})"
                            elif pw is not None and l_t <= float(pw) * 1.008:
                                note = f"Put Wall (${pw:.0f}) defended today's low (${l_t:.2f})"
                            else:
                                note = f"price remained pinned inside Put/Call Walls"
                            rec.prev_day_verdict = "CONFIRMED"
                            rec.prev_day_postmortem = (
                                f"Yesterday's {prev_gex_str} +GEX cushion held: {note} with {range_pct:.2f}% range ({ret_t:+.2f}%)."
                            )
                    else:
                        # Negative GEX setup yesterday
                        if range_pct >= 1.4 and abs(ret_t) < 0.45:
                            rec.prev_day_verdict = "WHIPSAW"
                            rec.prev_day_postmortem = (
                                f"Yesterday's {prev_gex_str} -GEX{' + Backwardation' if prev_slope > 1.02 else ''} "
                                f"produced a violent {range_pct:.2f}% two-way reversal (close {ret_t:+.2f}%)."
                            )
                        elif range_pct >= 1.1 or abs(ret_t) >= 0.75:
                            rec.prev_day_verdict = "CONFIRMED"
                            rec.prev_day_postmortem = (
                                f"Yesterday's -GEX accelerator expanded volatility as expected: {range_pct:.2f}% range "
                                f"and {ret_t:+.2f}% directional follow-through."
                            )
                        elif prev.predictive_bias == "VOL_EXPANSION" and prev.net_vanna_m and prev.net_vanna_m > 0 and ret_t > 0.35:
                            rec.prev_day_verdict = "CONFIRMED"
                            rec.prev_day_postmortem = (
                                f"Yesterday's Vanna Squeeze (+VEX) delivered a +{ret_t:.2f}% short-covering rally."
                            )
                        else:
                            rec.prev_day_verdict = "OVERRIDDEN"
                            rec.prev_day_postmortem = (
                                f"Yesterday's -GEX expansion signal faded into a quiet {range_pct:.2f}% session ({ret_t:+.2f}%)."
                            )
                else:
                    # OHLCV + Macro-Vol grading before MarketData historical GEX is populated
                    if prev_slope > 1.02:
                        if range_pct >= 1.5 and abs(ret_t) < 0.5:
                            rec.prev_day_verdict = "WHIPSAW"
                            rec.prev_day_postmortem = (
                                f"T-1 Vol Backwardation ({prev_slope:.2f}) sparked a {range_pct:.2f}% two-way swing ({ret_t:+.2f}%)."
                            )
                        elif ret_t <= -0.4 or range_pct >= 1.2:
                            rec.prev_day_verdict = "CONFIRMED"
                            rec.prev_day_postmortem = (
                                f"T-1 Vol Backwardation ({prev_slope:.2f}) delivered elevated fragility ({ret_t:+.2f}%, {range_pct:.2f}% range)."
                            )
                        else:
                            rec.prev_day_verdict = "OVERRIDDEN"
                            rec.prev_day_postmortem = (
                                f"T-1 Backwardation stress cooled cleanly today ({ret_t:+.2f}%, {range_pct:.2f}% range)."
                            )
                    elif prev_inv > 50.0:
                        if ret_t > 0.2:
                            rec.prev_day_verdict = "CONFIRMED"
                            rec.prev_day_postmortem = f"T-1 Retail Capitulation ({prev_inv:.1f}% Inv ETF) sparked a {ret_t:+.2f}% bounce."
                        else:
                            rec.prev_day_verdict = "WHIPSAW" if range_pct > 1.5 else "OVERRIDDEN"
                            rec.prev_day_postmortem = f"T-1 Capitulation saw continued selling ({ret_t:+.2f}%)."
                    elif float(prev.vol_vs_adv_pct or 100.0) > 125.0:
                        same_dir = (float(prev.daily_return_pct or 0.0) * ret_t) > 0
                        if same_dir:
                            rec.prev_day_verdict = "CONFIRMED"
                            rec.prev_day_postmortem = f"T-1 Strong Cash Flow ({prev.vol_vs_adv_pct:.0f}% ADV) followed through ({ret_t:+.2f}%)."
                        elif range_pct >= 1.4:
                            rec.prev_day_verdict = "WHIPSAW"
                            rec.prev_day_postmortem = f"T-1 Strong Cash Flow reversed intraday across a {range_pct:.2f}% range ({ret_t:+.2f}%)."
                        else:
                            rec.prev_day_verdict = "NEUTRAL"
                            rec.prev_day_postmortem = f"Consolidated after T-1 Strong Cash Volume ({ret_t:+.2f}%)."
                    else:
                        if range_pct >= 1.6 and abs(ret_t) < 0.4:
                            rec.prev_day_verdict = "WHIPSAW"
                            rec.prev_day_postmortem = f"Unusually wide {range_pct:.2f}% two-way reversal vs calm T-1 baseline."
                        elif vol_t > 125.0 and abs(ret_t) > 0.9:
                            rec.prev_day_verdict = "OVERRIDDEN"
                            rec.prev_day_postmortem = f"Fresh Cash Volume ({vol_t:.0f}% ADV) drove a {ret_t:+.2f}% breakout day."
                        else:
                            rec.prev_day_verdict = "CONFIRMED" if abs(ret_t) < 1.1 else "NEUTRAL"
                            rec.prev_day_postmortem = f"Orderly follow-on session ({ret_t:+.2f}%, range {range_pct:.2f}%)."

            # 5-Day / OPEX Horizon summary
            if rec.fwd_5d_return_pct is not None:
                vix_at_t = mv.get("vix")
                rv_cmp = (
                    f"5d RV {rec.fwd_5d_rv:.1f}% vs VIX {vix_at_t:.1f}"
                    if (rec.fwd_5d_rv is not None and vix_at_t is not None)
                    else f"5d RV {rec.fwd_5d_rv or 0.0:.1f}%"
                )
                rec.fwd_5d_postmortem = (
                    f"+5d Return: {rec.fwd_5d_return_pct:+.2f}% | Max DD: {rec.fwd_5d_max_dd_pct:+.2f}% | {rv_cmp}"
                )
            else:
                rec.fwd_5d_postmortem = "Pending full 5-session forward window."

        db.commit()
        return {"ticker": sym, "rows_updated": n}


# ==============================================================================
# 4. OHLCV + CASH VOLUME LEDGER SEEDING (UNADJUSTED STRIKE-MATCHED PRICES)
# ==============================================================================
def seed_ohlcv_ledger_sync(ticker: str, days: int = 252) -> Dict[str, Any]:
    """
    Fetches trailing daily OHLCV with auto_adjust=False (critical so historical close aligns
    with unadjusted historical option strikes!) and seeds/updates OptionsDailyReplayLedger.
    Never overwrites existing MARKETDATA_HIST dealer columns.
    """
    sym = ticker.strip().upper()
    period = "2y" if days > 260 else "15mo"
    raw = yf.download(sym, period=period, interval="1d", progress=False, auto_adjust=False)
    if raw is None or raw.empty:
        return {"ticker": sym, "status": "EMPTY_OHLCV", "rows": 0}

    df = raw.copy()
    if isinstance(df.columns, pd.MultiIndex):
        # Flatten single-ticker MultiIndex (Price, Ticker)
        lvl0 = df.columns.get_level_values(0)
        df.columns = lvl0
    df.index = pd.to_datetime(df.index).tz_localize(None)
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df = df.dropna(subset=["Close"]).copy()
    if df.empty:
        return {"ticker": sym, "status": "EMPTY_CLOSE", "rows": 0}

    vol_ser = df["Volume"].fillna(0.0).astype(float) if "Volume" in df.columns else pd.Series(0.0, index=df.index)
    close_ser = df["Close"].astype(float)
    open_ser = df["Open"].fillna(close_ser).astype(float) if "Open" in df.columns else close_ser
    high_ser = df["High"].fillna(close_ser).astype(float) if "High" in df.columns else close_ser
    low_ser = df["Low"].fillna(close_ser).astype(float) if "Low" in df.columns else close_ser

    daily_ret = close_ser.pct_change() * 100.0
    cash_vol_m = (close_ser * vol_ser) / 1e6
    adv_20d_m = cash_vol_m.rolling(20, min_periods=5).mean()
    vol_vs_adv = (cash_vol_m / adv_20d_m.replace(0, np.nan)) * 100.0
    vol_5d_avg = vol_vs_adv.rolling(5, min_periods=1).mean()
    comp_vol_pct = 0.6 * vol_vs_adv.fillna(100.0) + 0.4 * vol_5d_avg.fillna(100.0)

    tail_df = df.tail(max(days, 30))
    trade_dates = [ts.date() for ts in tail_df.index]
    opex_map = compute_opex_calendar_map(trade_dates)

    now_dt = datetime.now(timezone.utc)
    with SessionLocal() as db:
        existing = {
            r.trade_date: r
            for r in db.query(OptionsDailyReplayLedger)
            .filter(
                OptionsDailyReplayLedger.ticker == sym,
                OptionsDailyReplayLedger.trade_date.in_(trade_dates),
            )
            .all()
        }

        for ts in tail_df.index:
            td = ts.date()
            rec = existing.get(td)
            if rec is None:
                rec = OptionsDailyReplayLedger(ticker=sym, trade_date=td, chain_source="NONE")
                db.add(rec)

            rec.open = safe_float(open_ser.loc[ts], 0.0, 2)
            rec.high = safe_float(high_ser.loc[ts], 0.0, 2)
            rec.low = safe_float(low_ser.loc[ts], 0.0, 2)
            rec.close = safe_float(close_ser.loc[ts], 0.0, 2)
            rec.daily_return_pct = safe_float(daily_ret.loc[ts], 0.0, 2)
            rec.share_volume = safe_int(vol_ser.loc[ts], 0)
            rec.cash_volume_usd_m = safe_float(cash_vol_m.loc[ts], 0.0, 2)
            rec.adv_20d_usd_m = safe_float(adv_20d_m.loc[ts], 0.0, 2)
            vv = safe_float(vol_vs_adv.loc[ts], 100.0, 1)
            cv = safe_float(comp_vol_pct.loc[ts], vv, 1)
            rec.vol_vs_adv_pct = vv
            rec.vol_regime_label = "Weak" if cv < 80.0 else ("Strong" if cv > 125.0 else "Usual")

            cal = opex_map.get(td, {})
            rec.is_monthly_opex = bool(cal.get("is_monthly_opex", False))
            rec.is_quarterly_opex = bool(cal.get("is_quarterly_opex", False))
            rec.is_post_opex_unpin = bool(cal.get("is_post_opex_unpin", False))
            rec.days_to_opex = int(cal.get("days_to_opex", 15))
            rec.updated_at = now_dt

        db.commit()

    return {"ticker": sym, "status": "SEEDED", "rows": len(trade_dates)}


# ==============================================================================
# 5. RESUMABLE 1Y MARKETDATA.APP BACKFILL & DAILY ACCUMULATION
# ==============================================================================
def _persist_day_chain_result(
    sym: str,
    trade_date: date,
    metrics: Dict[str, Any],
    chain_source: str = "MARKETDATA_HIST",
) -> None:
    """Writes solved dealer metrics to OptionsDailyReplayLedger & compressed strikes to OptionsStrikeDailyArchive."""
    now_dt = datetime.now(timezone.utc)
    with SessionLocal() as db:
        rec = (
            db.query(OptionsDailyReplayLedger)
            .filter_by(ticker=sym, trade_date=trade_date)
            .first()
        )
        if rec is None:
            rec = OptionsDailyReplayLedger(ticker=sym, trade_date=trade_date)
            db.add(rec)

        rec.chain_source = chain_source
        rec.net_gex_m = metrics.get("net_gex_m")
        rec.gex_adv_pct = metrics.get("gex_adv_pct")
        rec.gex_strength = metrics.get("gex_strength")
        rec.oi_call_wall = metrics.get("oi_call_wall")
        rec.oi_put_wall = metrics.get("oi_put_wall")
        rec.gamma_flip = metrics.get("gamma_flip")
        rec.vgex_call_wall = metrics.get("vgex_call_wall")
        rec.vgex_put_wall = metrics.get("vgex_put_wall")
        rec.oi_vs_vgex_status = metrics.get("oi_vs_vgex_status")
        rec.net_vanna_m = metrics.get("net_vanna_m")
        rec.vanna_adv_pct = metrics.get("vanna_adv_pct")
        rec.vanna_strength = metrics.get("vanna_strength")
        rec.net_charm_m = metrics.get("net_charm_m")
        rec.charm_adv_pct = metrics.get("charm_adv_pct")
        rec.charm_strength = metrics.get("charm_strength")
        rec.zero_dte_vol_share = metrics.get("zero_dte_vol_share")
        rec.pc_vol_ratio = metrics.get("pc_vol_ratio")
        rec.put_call_oi_ratio = metrics.get("put_call_oi_ratio")
        rec.atm_iv_30d = metrics.get("atm_iv_30d")
        rec.skew_25d_30d = metrics.get("skew_25d_30d")
        rec.skew_25d_90d = metrics.get("skew_25d_90d")
        rec.bl_opex_mode = metrics.get("bl_opex_mode")
        rec.bl_range_1s_low = metrics.get("bl_range_1s_low")
        rec.bl_range_1s_high = metrics.get("bl_range_1s_high")
        rec.bl_tail_down_5pct = metrics.get("bl_tail_down_5pct")
        rec.bl_tail_up_5pct = metrics.get("bl_tail_up_5pct")
        rec.updated_at = now_dt

        blob = metrics.get("compressed_ladder_zlib")
        if blob:
            from sqlalchemy.orm import load_only
            arch_id = f"{sym}:{trade_date.isoformat()}"
            arch = (
                db.query(OptionsStrikeDailyArchive)
                .options(load_only(OptionsStrikeDailyArchive.id))
                .filter_by(id=arch_id)
                .first()
            )
            if arch is None:
                arch = OptionsStrikeDailyArchive(
                    id=arch_id,
                    ticker=sym,
                    trade_date=trade_date,
                    compressed_ladder_zlib=blob,
                )
                db.add(arch)
            else:
                arch.compressed_ladder_zlib = blob
            arch.spot_price = metrics.get("spot_price")
            arch.chain_source = chain_source
            arch.updated_at = now_dt

        db.commit()


async def backfill_ticker_async(
    ticker: str,
    days: int = 252,
    skip_existing: bool = True,
    ohlcv_only: bool = False,
    ensure_macro_vol: bool = True,
    prefetched_vol_map: Optional[Dict[date, Dict[str, Any]]] = None,
    prefetched_rf_map: Optional[Dict[date, float]] = None,
) -> Dict[str, Any]:
    """
    Full resumable backfill pipeline for a single ticker:
    1. Ensures OptionsVolHistory has ^MOVE and FRED DGS3MO (skipped when batched by sync_daily_base_layer_async).
    2. Seeds unadjusted OHLCV + Cash Volume + OPEX calendar in OptionsDailyReplayLedger.
    3. Concurrently (Semaphore 8) fetches missing historical option chains from MarketData.app,
       solves IV/GEX/vGEX/Vanna/Charm/Skew/BL in asyncio.to_thread, persists ledger + strike archive.
    4. Runs deterministic hindsight postmortem pass.
    """
    sym = ticker.strip().upper()
    _BACKFILL_STATUS[sym] = {
        "ticker": sym,
        "running": True,
        "status": "SEEDING_MACRO_VOL",
        "completed_days": 0,
        "total_days": 0,
        "fetched_days": 0,
        "skipped_days": 0,
        "credits_remaining": None,
        "last_error": None,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "finished_at": None,
    }

    try:
        if ensure_macro_vol:
            await asyncio.to_thread(ensure_move_and_rf_backfilled, max(days + 40, 320))
        _BACKFILL_STATUS[sym]["status"] = "SEEDING_OHLCV"
        await asyncio.to_thread(seed_ohlcv_ledger_sync, sym, days)

        def _plan_work() -> Tuple[List[Dict[str, Any]], int]:
            with SessionLocal() as db:
                rows = (
                    db.query(OptionsDailyReplayLedger)
                    .filter(OptionsDailyReplayLedger.ticker == sym)
                    .order_by(OptionsDailyReplayLedger.trade_date.desc())
                    .limit(days)
                    .all()
                )
                if prefetched_rf_map is not None:
                    rf_map = prefetched_rf_map
                else:
                    min_td = rows[-1].trade_date if rows else (datetime.now(timezone.utc).date() - timedelta(days=400))
                    rf_map = {
                        td: float(rf or 4.5)
                        for td, rf in db.query(OptionsVolHistory.trade_date, OptionsVolHistory.rf_rate_3m)
                        .filter(OptionsVolHistory.trade_date >= min_td)
                        .all()
                    }
                to_fetch: List[Dict[str, Any]] = []
                skipped = 0
                today_utc = datetime.now(timezone.utc).date()
                for r in reversed(rows):
                    # Trader trial / free forever has 24h delay on historical endpoint:
                    # skip today during active/unsettled UTC date unless already settled
                    if skip_existing and r.chain_source == "MARKETDATA_HIST":
                        skipped += 1
                        continue
                    if r.trade_date >= today_utc:
                        # Skip same-day live date on MarketData historical endpoint
                        continue
                    to_fetch.append({
                        "trade_date": r.trade_date,
                        "spot": float(r.close or 0.0),
                        "adv_20d_usd_m": float(r.adv_20d_usd_m or 1000.0),
                        "days_to_opex": int(r.days_to_opex or 15),
                        "rf_rate_3m": rf_map.get(r.trade_date, 4.5),
                    })
                return to_fetch, skipped

        work_items, skipped_cnt = await asyncio.to_thread(_plan_work)
        _BACKFILL_STATUS[sym]["skipped_days"] = skipped_cnt
        _BACKFILL_STATUS[sym]["total_days"] = len(work_items)

        if not ohlcv_only and MarketDataClient.is_configured() and work_items:
            _BACKFILL_STATUS[sym]["status"] = "FETCHING_MARKETDATA_CHAINS"
            async with MarketDataClient(max_concurrency=8) as md:
                batch_size = 10
                for start_idx in range(0, len(work_items), batch_size):
                    batch = work_items[start_idx: start_idx + batch_size]
                    tasks = [
                        md.fetch_historical_chain(
                            sym,
                            item["trade_date"],
                            dte="0-95",
                            strike_limit=60,
                        )
                        for item in batch
                    ]
                    results = await asyncio.gather(*tasks, return_exceptions=True)

                    async def _process_one(item: Dict[str, Any], res: Any) -> bool:
                        if isinstance(res, Exception):
                            _BACKFILL_STATUS[sym]["last_error"] = str(res)
                            return False
                        df_chain, meta = res
                        if meta.get("credits_remaining") is not None:
                            _BACKFILL_STATUS[sym]["credits_remaining"] = meta["credits_remaining"]
                        if df_chain is None or df_chain.empty:
                            if str(meta.get("status", "")).startswith("AUTH_OR_PLAN_ERROR"):
                                _BACKFILL_STATUS[sym]["last_error"] = meta["status"]
                            return False

                        metrics = await asyncio.to_thread(
                            compute_daily_chain_metrics,
                            df_chain,
                            item["spot"],
                            item["trade_date"],
                            item["adv_20d_usd_m"],
                            item["days_to_opex"],
                            item["rf_rate_3m"],
                        )
                        if not metrics.get("available"):
                            return False
                        await asyncio.to_thread(
                            _persist_day_chain_result,
                            sym,
                            item["trade_date"],
                            metrics,
                            "MARKETDATA_HIST",
                        )
                        return True

                    saved_flags = await asyncio.gather(*[
                        _process_one(item, res) for item, res in zip(batch, results)
                    ])
                    _BACKFILL_STATUS[sym]["fetched_days"] += sum(1 for f in saved_flags if f)
                    _BACKFILL_STATUS[sym]["completed_days"] += len(batch)
        elif not MarketDataClient.is_configured() and not ohlcv_only:
            _BACKFILL_STATUS[sym]["last_error"] = "MARKETDATA_API_TOKEN not set in .env; seeded OHLCV + Macro-Vol only."

        _BACKFILL_STATUS[sym]["status"] = "RUNNING_POSTMORTEM"
        await asyncio.to_thread(run_postmortem_pass, sym)
        _BACKFILL_STATUS[sym]["status"] = "COMPLETED"
        _BACKFILL_STATUS[sym]["running"] = False
        _BACKFILL_STATUS[sym]["finished_at"] = datetime.now(timezone.utc).isoformat()
        return get_backfill_status(sym)
    except Exception as exc:
        logger.exception(f"[Replay] Backfill error for {sym}: {exc}")
        _BACKFILL_STATUS[sym]["status"] = "FAILED"
        _BACKFILL_STATUS[sym]["running"] = False
        _BACKFILL_STATUS[sym]["last_error"] = str(exc)
        _BACKFILL_STATUS[sym]["finished_at"] = datetime.now(timezone.utc).isoformat()
        return get_backfill_status(sym)


def start_backfill_task(ticker: str, days: int = 252, force: bool = False) -> Dict[str, Any]:
    """Starts a non-blocking asyncio.create_task backfill for custom or base-layer tickers."""
    sym = ticker.strip().upper()
    if is_backfill_running(sym):
        return {"status": "already_running", **get_backfill_status(sym)}

    task = asyncio.create_task(
        backfill_ticker_async(sym, days=days, skip_existing=(not force), ohlcv_only=False)
    )
    _BACKFILL_TASKS[sym] = task
    return {
        "status": "started",
        "ticker": sym,
        "days": days,
        "force": force,
        "token_configured": MarketDataClient.is_configured(),
    }


async def sync_daily_base_layer_async() -> Dict[str, Any]:
    """
    Post-close incremental daily accumulation (~10-20 MarketData.app credits/day):
    1. Updates OptionsVolHistory & ^MOVE/DGS3MO once cleanly.
    2. Pre-fetches shared OptionsVolHistory once instead of scanning 20x across 10 tickers.
    3. For each of the 10 BASE_LAYER_TICKERS, seeds recent OHLCV and fetches only missing trailing
       completed session(s) (last 10 days lookback, skipping already-stored MARKETDATA_HIST days).
    """
    await asyncio.to_thread(refresh_options_vol_history, False)
    await asyncio.to_thread(ensure_move_and_rf_backfilled, 60)

    def _load_shared_vol_maps() -> Tuple[Dict[date, Dict[str, Any]], Dict[date, float]]:
        cutoff = datetime.now(timezone.utc).date() - timedelta(days=450)
        with SessionLocal() as db:
            vol_rows = (
                db.query(
                    OptionsVolHistory.trade_date,
                    OptionsVolHistory.vix,
                    OptionsVolHistory.term_slope_30_93,
                    OptionsVolHistory.vrp_z_252d,
                    OptionsVolHistory.inverse_etf_vol_ratio,
                    OptionsVolHistory.move_index,
                    OptionsVolHistory.rf_rate_3m,
                )
                .filter(OptionsVolHistory.trade_date >= cutoff)
                .all()
            )
            vmap = {
                vr[0]: {
                    "vix": vr[1],
                    "term_slope_30_93": vr[2],
                    "vrp_z_252d": vr[3],
                    "inverse_etf_vol_ratio": vr[4],
                    "move_index": vr[5],
                }
                for vr in vol_rows
            }
            rmap = {vr[0]: float(vr[6] or 4.5) for vr in vol_rows}
            return vmap, rmap

    shared_vol_map, shared_rf_map = await asyncio.to_thread(_load_shared_vol_maps)
    results: Dict[str, Any] = {}
    for sym in BASE_LAYER_TICKERS:
        res = await backfill_ticker_async(
            sym,
            days=10,
            skip_existing=True,
            ohlcv_only=False,
            ensure_macro_vol=False,
            prefetched_vol_map=shared_vol_map,
            prefetched_rf_map=shared_rf_map,
        )
        results[sym] = {
            "status": res.get("status"),
            "fetched_days": res.get("fetched_days"),
            "credits_remaining": res.get("credits_remaining"),
        }
    return {
        "status": "COMPLETED",
        "tickers": len(BASE_LAYER_TICKERS),
        "token_configured": MarketDataClient.is_configured(),
        "details": results,
        "executed_at_utc": datetime.now(timezone.utc).isoformat(),
    }


# ==============================================================================
# 6. FAST DB READ ENDPOINTS (< 60ms)
# ==============================================================================
def get_replay_payload(ticker: str = "SPY", days: int = 252) -> Dict[str, Any]:
    """
    Reads trailing `days` from OptionsDailyReplayLedger joined with OptionsVolHistory (< 60ms).
    Auto-seeds OHLCV + Macro-Vol on first visit for any new ticker so the chart is never blank.
    """
    sym = (ticker or "SPY").strip().upper()

    def _query_rows() -> Tuple[List[OptionsDailyReplayLedger], Dict[date, OptionsVolHistory]]:
        with SessionLocal() as db:
            rows = (
                db.query(OptionsDailyReplayLedger)
                .filter(OptionsDailyReplayLedger.ticker == sym)
                .order_by(OptionsDailyReplayLedger.trade_date.desc())
                .limit(days)
                .all()
            )
            if not rows:
                return [], {}
            min_dt = rows[-1].trade_date
            vols = (
                db.query(OptionsVolHistory)
                .filter(OptionsVolHistory.trade_date >= min_dt)
                .all()
            )
            return list(reversed(rows)), {v.trade_date: v for v in vols}

    rows, vol_map = _query_rows()
    if not rows:
        # First-time bootstrap for this ticker (OHLCV + Cash Vol + Macro-Vol + Postmortem)
        ensure_move_and_rf_backfilled(lookback_days=max(days + 40, 320))
        seed_ohlcv_ledger_sync(sym, days=days)
        run_postmortem_pass(sym)
        rows, vol_map = _query_rows()

    timeline: List[Dict[str, Any]] = []
    confirmed_cnt = 0
    overridden_cnt = 0
    whipsaw_cnt = 0
    neutral_cnt = 0
    marketdata_days = 0
    high_impact_days = 0

    zulauf_mom: Dict[str, Any] = {}
    weekly_pts: List[Dict[str, Any]] = []
    try:
        try:
            from app.quant_engine.signals import compute_zulauf_momentum_for_ticker
        except ImportError:
            from backend.app.quant_engine.signals import compute_zulauf_momentum_for_ticker
        zulauf_mom = compute_zulauf_momentum_for_ticker(sym, include_series=True)
        weekly_pts = zulauf_mom.get("weekly_series") or []
    except Exception:
        zulauf_mom = {}
        weekly_pts = []

    w_idx = 0
    for idx, r in enumerate(rows):
        d = r.to_dict()
        d_date = str(d.get("date") or "")
        while (w_idx + 1) < len(weekly_pts) and str(weekly_pts[w_idx + 1].get("date") or "") <= d_date:
            w_idx += 1
        if weekly_pts and (str(weekly_pts[w_idx].get("date") or "") <= d_date or w_idx == 0):
            wp = weekly_pts[w_idx]
            d["weekly_macd_line"] = wp.get("macd_line")
            d["weekly_macd_signal"] = wp.get("macd_signal")
            d["weekly_macd_hist"] = wp.get("macd_hist")
            d["departure_20w_pct"] = wp.get("departure_20w_pct")
            d["departure_z_3y"] = wp.get("departure_z_3y")

        vr = vol_map.get(r.trade_date)
        vix = round(float(vr.vix), 2) if (vr and vr.vix is not None) else None
        vix3m = round(float(vr.vix3m), 2) if (vr and vr.vix3m is not None) else None
        skew_idx = round(float(vr.cboe_skew), 2) if (vr and vr.cboe_skew is not None) else None
        skew_vix_ratio = round(skew_idx / vix, 2) if (skew_idx is not None and vix is not None and vix > 0) else None
        d["macro_vol"] = {
            "vix": vix,
            "vix3m": vix3m,
            "term_slope_30_93": round(float(vr.term_slope_30_93), 3) if (vr and vr.term_slope_30_93 is not None) else None,
            "vrp_z_252d": round(float(vr.vrp_z_252d), 2) if (vr and vr.vrp_z_252d is not None) else None,
            "cboe_skew": skew_idx,
            "skew_vix_ratio": skew_vix_ratio,
            "cor1m": round(float(vr.cor1m), 2) if (vr and vr.cor1m is not None) else None,
            "move_index": round(float(vr.move_index), 2) if (vr and vr.move_index is not None) else None,
            "rf_rate_3m": round(float(vr.rf_rate_3m), 3) if (vr and vr.rf_rate_3m is not None) else None,
            "inverse_etf_vol_ratio": round(float(vr.inverse_etf_vol_ratio), 1) if (vr and vr.inverse_etf_vol_ratio is not None) else None,
        }
        timeline.append(d)

        if d.get("chain_source") == "MARKETDATA_HIST":
            marketdata_days += 1
        if d.get("is_high_impact_day"):
            high_impact_days += 1

        if idx > 0:
            v = str(d.get("prev_day_verdict") or "NEUTRAL").upper()
            if v == "CONFIRMED":
                confirmed_cnt += 1
            elif v == "OVERRIDDEN":
                overridden_cnt += 1
            elif v == "WHIPSAW":
                whipsaw_cnt += 1
            else:
                neutral_cnt += 1

    evaluated = max(1, confirmed_cnt + overridden_cnt + whipsaw_cnt + neutral_cnt)
    hit_rate_stats = {
        "evaluated_days": confirmed_cnt + overridden_cnt + whipsaw_cnt + neutral_cnt,
        "confirmed_count": confirmed_cnt,
        "overridden_count": overridden_cnt,
        "whipsaw_count": whipsaw_cnt,
        "neutral_count": neutral_cnt,
        "confirmed_pct": round((confirmed_cnt / evaluated) * 100.0, 1),
        "overridden_pct": round((overridden_cnt / evaluated) * 100.0, 1),
        "whipsaw_pct": round((whipsaw_cnt / evaluated) * 100.0, 1),
        "marketdata_days": marketdata_days,
        "total_days": len(timeline),
        "high_impact_days": high_impact_days,
    }

    zulauf_summary = dict(zulauf_mom) if isinstance(zulauf_mom, dict) else {}
    zulauf_summary.pop("weekly_series", None)

    return {
        "status": "ok",
        "ticker": sym,
        "is_base_layer": sym in BASE_LAYER_TICKERS,
        "base_layer_tickers": BASE_LAYER_TICKERS,
        "token_configured": MarketDataClient.is_configured(),
        "backfill_status": get_backfill_status(sym),
        "hit_rate_stats": hit_rate_stats,
        "zulauf_momentum": zulauf_summary,
        "timeline": timeline,
    }


def get_strike_ladder_for_date(ticker: str, trade_date_str: str) -> Dict[str, Any]:
    """
    Decompresses OptionsStrikeDailyArchive row in <15ms and merges ledger key levels for Chart 1A drilldown.
    """
    sym = (ticker or "SPY").strip().upper()
    try:
        td = datetime.strptime(trade_date_str.strip()[:10], "%Y-%m-%d").date()
    except Exception:
        return {"available": False, "ticker": sym, "trade_date": trade_date_str, "reason": "INVALID_DATE"}

    arch_id = f"{sym}:{td.isoformat()}"
    with SessionLocal() as db:
        arch = db.query(OptionsStrikeDailyArchive).filter_by(id=arch_id).first()
        ledger = db.query(OptionsDailyReplayLedger).filter_by(ticker=sym, trade_date=td).first()

    if arch is None or not arch.compressed_ladder_zlib:
        return {
            "available": False,
            "ticker": sym,
            "trade_date": td.isoformat(),
            "spot_price": ledger.close if ledger else None,
            "reason": "NO_ARCHIVED_OPTION_CHAIN",
            "token_configured": MarketDataClient.is_configured(),
        }

    ladder = decompress_strike_ladder(arch.compressed_ladder_zlib)
    return {
        "available": True,
        "ticker": sym,
        "trade_date": td.isoformat(),
        "chain_source": arch.chain_source or (ledger.chain_source if ledger else "MARKETDATA_HIST"),
        "spot_price": round(float(arch.spot_price or (ledger.close if ledger else 0.0)), 2),
        "oi_call_wall": ledger.oi_call_wall if ledger else None,
        "oi_put_wall": ledger.oi_put_wall if ledger else None,
        "gamma_flip": ledger.gamma_flip if ledger else None,
        "vgex_call_wall": ledger.vgex_call_wall if ledger else None,
        "vgex_put_wall": ledger.vgex_put_wall if ledger else None,
        "net_gex_m": ledger.net_gex_m if ledger else None,
        "net_vanna_m": ledger.net_vanna_m if ledger else None,
        "net_charm_m": ledger.net_charm_m if ledger else None,
        "strike_ladder": ladder,
    }
