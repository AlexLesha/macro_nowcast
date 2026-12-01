"""
backend/app/quant_engine/options_lab_synthesizer.py
===================================================
Unified Holistic Intelligence Synthesizer for `/options-lab`.
Evaluates Clock 1 (Dealer Microstructure & Cash Volume), Clock 2 (4w Stress & 13w-16w Peak-VRP),
DB volatility history (OptionsVolHistory, OptionsSkewHistory), and Macro Regime together in one pass.

Outputs:
1. master_verdict  - Strict Dominance Hierarchy + 8-Scenario Archetype + Clock Alignment + Ideas
2. card_badges     - 13 relational dynamic KPI badges with cross-metric override notes
3. chart_insights  - Live Graph Readers & actionable takeaways for Charts 1A, 1B, 2A, 2B
"""

import math
from typing import Any, Dict, List, Optional


def _sfloat(val: Any, default: Optional[float] = 0.0, digits: int = 2) -> Optional[float]:
    if val is None:
        return default
    try:
        fv = float(val)
        if math.isnan(fv) or math.isinf(fv):
            return default
        return round(fv, digits)
    except Exception:
        return default


def _extract_attr(row: Any, attr: str, default: Any = None) -> Any:
    if isinstance(row, dict):
        return row.get(attr, default)
    return getattr(row, attr, default)


def _compute_percentile(vals: List[float], current: Optional[float]) -> Optional[float]:
    if current is None or not vals:
        return None
    clean = [float(v) for v in vals if v is not None and math.isfinite(float(v))]
    if len(clean) < 10:
        return None
    below_or_eq = sum(1 for v in clean if v <= current)
    return round((below_or_eq / len(clean)) * 100.0, 1)


def _classify_8_scenario(
    net_gex_m: float,
    net_vanna_m: float,
    net_charm_m: float,
    vol_ratio_pct: float,
    gex_strength: str,
) -> Dict[str, Any]:
    """Maps live dealer Greeks polarity & volume flow into the 8-Scenario Archetype."""
    pos_gex = net_gex_m >= 0.0
    pos_vanna = net_vanna_m >= 0.0
    pos_charm = net_charm_m >= 0.0

    if vol_ratio_pct > 125.0 and gex_strength != "Strong":
        return {
            "scenario_id": 7,
            "scenario_label": "7. Cash-Volume Dealer Override",
            "probability_band": "70–80%",
            "summary": "Real-money institutional cash volume (>125% ADV) is overpowering resting GEX strike pins.",
        }

    if pos_gex and pos_vanna and pos_charm:
        return {
            "scenario_id": 1,
            "scenario_label": "1. OPEX Melt-Up (+G / +V / +C)",
            "probability_band": "65–75%",
            "summary": "Positive GEX absorbs dips while decaying puts (Vanna + Charm) create a mechanical upward drift.",
        }
    if pos_gex and (not pos_vanna) and pos_charm:
        return {
            "scenario_id": 2,
            "scenario_label": "2. Dip-Buy Cushion Pin (+G / −V / +C)",
            "probability_band": "60–70%",
            "summary": "Dealers buy dips and fade rips; Charm supports into close unless IV spikes sharply.",
        }
    if pos_gex and pos_vanna and (not pos_charm):
        return {
            "scenario_id": 3,
            "scenario_label": "3. Call-Wall Ceiling Grind (+G / +V / −C)",
            "probability_band": "58–68%",
            "summary": "Positive GEX and vol-crush support rallies, while negative Charm caps passive drift.",
        }
    if pos_gex and (not pos_vanna) and (not pos_charm):
        return {
            "scenario_id": 4,
            "scenario_label": "4. Dampened Two-Way Chop (+G / −V / −C)",
            "probability_band": "55–65%",
            "summary": "Dealer gamma buffers extremes into a rangebound tape even as Vanna/Charm lean defensive.",
        }
    if (not pos_gex) and pos_vanna and pos_charm:
        return {
            "scenario_id": 5,
            "scenario_label": "5. Vanna Short Squeeze (−G / +V / +C)",
            "probability_band": "65–75%",
            "summary": "Spot is in negative GEX; any post-event IV crush forces dealers to cover shorts aggressively.",
        }
    if (not pos_gex) and (not pos_vanna) and pos_charm:
        return {
            "scenario_id": 6,
            "scenario_label": "6. Split-Flow Air Pocket (−G / −V / +C)",
            "probability_band": "60–72%",
            "summary": "Short gamma expands intraday ranges; passive Charm only cushions quiet afternoon sessions.",
        }
    if (not pos_gex) and pos_vanna and (not pos_charm):
        return {
            "scenario_id": 7,
            "scenario_label": "7. Violent Two-Way Reversal (−G / +V / −C)",
            "probability_band": "65–75%",
            "summary": "Negative gamma accelerates breaks, while IV compression can flip flows rapidly into violent squeezes.",
        }
    return {
        "scenario_id": 8,
        "scenario_label": "8. Full Gamma Cascade (−G / −V / −C)",
        "probability_band": "75–85%",
        "summary": "All three dealer flows (GEX, Vanna, Charm) align defensively, amplifying downside tail risk and swings.",
    }


def compute_disposal_and_hedge_playbook(
    ticker: str,
    spot: float,
    c1: Dict[str, Any],
    c2: Dict[str, Any],
    zulauf_momentum: Optional[Dict[str, Any]] = None,
    global_liquidity_tap: Optional[Dict[str, Any]] = None,
    defensive_rotation: Optional[Dict[str, Any]] = None,
    master_verdict: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Zulauf Upgrade 5: Core-vs-Tactical Hedge Overlay & "Sleeping Point" Sizing Rule.
    Separates recommendations into:
      1. Secular Core Sleeve (hold unhedged, apply hedge overlay on climax, lift hedges & accumulate on washout)
      2. Cyclical / Tactical Equity Sleeve (trim to Sleeping Point, deploy dry powder on extreme washout, balanced)
    """
    sym = (ticker or "SPY").strip().upper()
    zm = zulauf_momentum or {}
    gl = global_liquidity_tap or {}
    dr = defensive_rotation or {}
    mv = master_verdict or {}

    cycle_tag = str(zm.get("cycle_tag") or "NEUTRAL_CONSOLIDATION")
    dep_z = float(zm.get("departure_z_3y") or 0.0)
    w_state = str((zm.get("weekly_macd") or {}).get("state") or "NEUTRAL")
    m_pct = float((zm.get("monthly_macd") or {}).get("pct_rank") or 50.0)
    rev_2atr = bool(zm.get("single_day_reversal_2atr"))

    w4 = c2.get("window_4w") or {}
    w13 = c2.get("window_13w_16w") or {}
    vix_v = float(w4.get("vix") or 18.0)
    term_slope = float(w4.get("term_slope_30_93") or 0.95)
    vrp_z = float(w13.get("vrp_z_252d") or 0.0)
    net_gex_m = float(c1.get("net_gex_m") or 0.0)
    call_wall = _sfloat(c1.get("call_wall"), spot, 2) or spot
    put_wall = _sfloat(c1.get("put_wall"), spot, 2) or spot

    tap_status = str(gl.get("tap_status") or "GLOBAL_LIQUIDITY_OPEN")
    yen_status = str((gl.get("yen_carry_tap") or {}).get("status") or "CARRY_OPEN")
    y2_status = str((gl.get("two_year_vs_fed_funds") or {}).get("status") or "ALIGNED_WITH_FED")
    rot_status = str(dr.get("rotation_status") or "RISK_ON_LEADERSHIP")
    air_pocket = bool(dr.get("air_pocket_risk"))

    # 1. Secular Core Sleeve Rule (Gold / Long-Term Compounders / Core Index)
    if cycle_tag == "CLIMAX_TOP_WARNING" or (m_pct >= 88.0 and (rev_2atr or cycle_tag == "BEARISH_NON_CONFIRMATION")):
        sec_code = "APPLY_HEDGE_OVERLAY"
        sec_badge = "⚠️ Climax Reversal — Hedge Core via Puts/Futures"
        sec_tone = "rose"
        sec_headline = f"Apply Hedge Overlay above ${put_wall:.0f}–${call_wall:.0f} (Keep Core Intact)"
        sec_rationale = (
            f"Monthly MACD is extended ({m_pct:.0f}th pctile) with {cycle_tag.replace('_', ' ').title()}; "
            f"hedge secular core dynamically with put spreads or short futures rather than liquidating long-term winners."
        )
    elif (cycle_tag == "RUBBER_BAND_LIQUIDATION" or dep_z <= -2.0) and (vix_v >= 28.0 or vrp_z <= -1.0):
        sec_code = "LIFT_HEDGES_AND_ACCUMULATE"
        sec_badge = "🛡️ Washout — Lift Hedges & Accumulate Core"
        sec_tone = "emerald"
        sec_headline = "Lift Core Hedges & Stage Accumulation Tranches"
        sec_rationale = (
            f"{sym} is stretched to {dep_z:+.2f}σ below 20w EMA with VIX at {vix_v:.1f}; "
            f"monetize downside hedges into forced liquidation and add to long-horizon secular core."
        )
    elif cycle_tag == "BEARISH_NON_CONFIRMATION" and (air_pocket or tap_status == "TIGHTENING_DRAIN"):
        sec_code = "PARTIAL_COLLAR_PROTECTION"
        sec_badge = "🔒 Non-Confirmation — Collar Core Downside"
        sec_tone = "amber"
        sec_headline = f"Finance Put Protection near ${call_wall:.0f} Call Wall"
        sec_rationale = (
            f"Weekly MACD failed to confirm new highs while liquidity taps lean tight ({tap_status.replace('_', ' ').title()}); "
            f"sell upside OTM calls against ${call_wall:.0f} to finance defensive core puts below ${put_wall:.0f}."
        )
    else:
        sec_code = "HOLD_UNHEDGED"
        sec_badge = "🛡️ Hold Core — Unhedged Secular Compounding"
        sec_tone = "emerald"
        sec_headline = "Hold Secular Core Unhedged"
        sec_rationale = (
            f"No secular climax top or extreme rubber-band washout detected (Monthly MACD {m_pct:.0f}th pctile, "
            f"20w Z {dep_z:+.2f}σ); let core compounding run without unnecessary hedge bleed."
        )

    # 2. Cyclical / Tactical Equity Sleeve Rule ("Sleeping Point" Sizing Rule)
    non_confirmed = cycle_tag in ("BEARISH_NON_CONFIRMATION", "CLIMAX_TOP_WARNING")
    def_rotating = rot_status in ("WHISPERING_SLOWDOWN", "DEFENSIVE_BID") or air_pocket
    tight_liq = tap_status == "TIGHTENING_DRAIN" or yen_status == "CARRY_UNWIND_ACTIVE" or y2_status == "MARKET_ALREADY_TIGHTENED"

    if vix_v >= 35.0 and (dep_z <= -1.8 or cycle_tag == "RUBBER_BAND_LIQUIDATION") and w_state in ("TURNING_UP", "BULLISH"):
        tac_code = "DEPLOY_DRY_POWDER"
        tac_badge = "🚀 Tactical Re-Entry Window — Deploy Dry Powder"
        tac_tone = "emerald"
        tac_headline = "Deploy Dry Powder into Cyclical Washout"
        tac_rationale = (
            f"Capitulation vol (VIX {vix_v:.1f}) meets {dep_z:+.2f}σ 20w liquidation stretch and {w_state} Weekly MACD; "
            f"deploy 2Y Treasury/cash reserves systematically."
        )
    elif (non_confirmed and (def_rotating or tight_liq)) or (air_pocket and term_slope > 1.00) or (
        net_gex_m < 0 and tap_status == "TIGHTENING_DRAIN"
    ):
        tac_code = "TRIM_TO_SLEEPING_POINT"
        tac_badge = "✂️ Use Strength to Trim to Sleeping Point"
        tac_tone = "rose" if (tight_liq and def_rotating) else "amber"
        tac_headline = f"Trim Cyclical Beta near ${call_wall:.0f} → Park in 2Y Treasuries"
        tac_rationale = (
            f"Combination of {cycle_tag.replace('_', ' ').title()}, {rot_status.replace('_', ' ').title()}, and {tap_status.replace('_', ' ').title()} "
            f"warns of air-pocket drawdowns; size equities strictly to what you can sleep through in a 30–50% drawdown and hold proceeds in 2Y UST/T-Bills."
        )
    elif non_confirmed or def_rotating or net_gex_m < 0:
        tac_code = "TACTICAL_SELECTIVITY"
        tac_badge = "⚖️ Trim Stretched Beta — Tighten Stops at Flip"
        tac_tone = "amber"
        tac_headline = "Selective Cyclical Sizing / Trade Inside Walls"
        tac_rationale = (
            f"Respect mixed signals ({mv.get('clock_alignment') or 'Transitional Surface'}): keep tactical sizing light below your Sleeping Point, "
            f"sell VRP carry only in defined-risk spreads, and honor dealer Flip support."
        )
    else:
        tac_code = "CONSTRUCTIVE_TACTICAL"
        tac_badge = "📈 Constructive Tactical Window — Ride +GEX / Open Tap"
        tac_tone = "blue"
        tac_headline = "Carry Constructive Tactical Exposure Above Flip"
        tac_rationale = (
            f"Confirmed weekly momentum ({w_state}) pairs with supportive liquidity ({tap_status.replace('_', ' ').title()}) "
            f"and positive/stable vol structure ({term_slope:.2f}x); trail stops below Put Wall / Gamma Flip."
        )

    return {
        "ticker": sym,
        "secular_core": {
            "action_code": sec_code,
            "badge_label": sec_badge,
            "tone": sec_tone,
            "headline": sec_headline,
            "rationale": sec_rationale,
        },
        "cyclical_tactical": {
            "action_code": tac_code,
            "badge_label": tac_badge,
            "tone": tac_tone,
            "headline": tac_headline,
            "rationale": tac_rationale,
        },
    }


def synthesize_options_lab_intelligence(
    ticker: str,
    spot: float,
    c1: Dict[str, Any],
    c2: Dict[str, Any],
    term_curve: List[Dict[str, Any]],
    vol_history_rows: List[Any],
    skew_history_rows: List[Any],
    macro_regime: Dict[str, Any],
    zulauf_momentum: Optional[Dict[str, Any]] = None,
    global_liquidity_tap: Optional[Dict[str, Any]] = None,
    defensive_rotation: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Single-pass Holistic Intelligence Synthesizer producing:
    - master_verdict (Dominance Override + 8-Scenario Archetype + Clock 1/2 Alignment + Actionable Ideas)
    - card_badges (13 relational dynamic pills)
    - chart_insights (Live Graph Readers for Charts 1A, 1B, 2A, 2B)
    """
    sym = (ticker or "SPY").strip().upper()
    s_px = float(spot or 0.0)

    # ------------------------------------------------------------------
    # 1. Extract Live Inputs Across Clock 1, Clock 2 & History
    # ------------------------------------------------------------------
    net_gex_m = float(c1.get("net_gex_m") or 0.0)
    total_vex_m = float(c1.get("total_vex_m") or 0.0)
    total_cex_m = float(c1.get("total_cex_m") or 0.0)
    days_to_opex = int(c1.get("days_to_opex") or 15)
    opex_share = float(c1.get("opex_gamma_share_pct") or 0.0)
    call_wall = _sfloat(c1.get("call_wall"), s_px, 2) or s_px
    put_wall = _sfloat(c1.get("put_wall"), s_px, 2) or s_px
    gamma_flip = _sfloat(c1.get("gamma_flip"), s_px, 2) or s_px
    spot_5d_ret = _sfloat(c1.get("spot_5d_return_pct"), None, 2)

    gex_str_obj = c1.get("gex_strength") or {}
    vex_str_obj = c1.get("vanna_strength") or {}
    cex_str_obj = c1.get("charm_strength") or {}
    gex_strength = str(gex_str_obj.get("label") or "Weak")
    vanna_strength = str(vex_str_obj.get("label") or "Weak")
    charm_strength = str(cex_str_obj.get("label") or "Weak")

    vol_ctx = c1.get("volume_context") or {}
    vol_regime_label = str(vol_ctx.get("volume_regime_label") or "Usual")
    vol_yest_pct = float(vol_ctx.get("yesterday_vs_adv_pct") or 100.0)
    vol_week_pct = float(vol_ctx.get("last_week_vs_adv_pct") or 100.0)
    vol_ratio_pct = vol_yest_pct if vol_regime_label == "Strong" or vol_yest_pct > 125.0 else (
        0.6 * vol_yest_pct + 0.4 * vol_week_pct
    )

    vg_div = c1.get("vgex_divergence") or {}
    vgex_status = str(vg_div.get("oi_vs_vgex_status") or "WALLS_CONFIRMED")
    vgex_call_wall = _sfloat(vg_div.get("vgex_call_wall"), call_wall, 2) or call_wall
    vgex_put_wall = _sfloat(vg_div.get("vgex_put_wall"), put_wall, 2) or put_wall

    w4 = c2.get("window_4w") or {}
    w13 = c2.get("window_13w_16w") or {}
    vix_v = float(w4.get("vix") or 18.0)
    vix9d_v = float(w4.get("vix9d") or vix_v)
    vix3m_v = float(w4.get("vix3m") or vix_v)
    vix6m_v = float(w4.get("vix6m") or vix3m_v)
    term_slope = float(w4.get("term_slope_30_93") or (vix_v / max(1.0, vix3m_v)))
    cor1m_v = w4.get("cor1m")
    inv_etf_pct = float(w4.get("inverse_etf_vol_ratio") or 30.0)
    skew_30d = _sfloat(w4.get("skew_25d_30d"), 0.0, 2) or 0.0
    skew_pct_90 = float(w13.get("skew_percentile_90d") or 50.0)
    vrp_z = float(w13.get("vrp_z_252d") or 0.0)
    vrp_spread = float(w13.get("vrp_spread") or 0.0)
    grid_regime = str(
        (w13.get("macro_alignment") or {}).get("grid_regime")
        or macro_regime.get("grid_regime")
        or "NEUTRAL"
    ).upper()

    front_kink = bool(vix9d_v > vix_v + 0.15)
    cash_override = bool(vol_ratio_pct > 125.0 or vol_regime_label == "Strong")
    strong_neg_gex = bool(net_gex_m < 0.0 and gex_strength == "Strong")

    # ------------------------------------------------------------------
    # 2. Strict Priority Dominance Hierarchy & Master Verdict
    # ------------------------------------------------------------------
    if cash_override:
        dom_driver = "CASH_VOLUME_OVERRIDE"
        dom_label = "Real-Money Cash Flow Override (>125% ADV)"
        dom_desc = (
            f"Real-money cash flow ({vol_yest_pct:.0f}% last session vs 20d ADV) is overriding dealer walls."
        )
        dom_tone = "rose"
    elif strong_neg_gex:
        dom_driver = "STRONG_NEGATIVE_GAMMA"
        dom_label = "Dealer Short-Gamma Accelerator"
        dom_desc = (
            f"Dealer short-gamma hedging ({net_gex_m:+.1f}M/1%, Strong) dominates intraday speed; passive Charm is drowned out."
        )
        dom_tone = "rose"
    elif net_gex_m >= 0.0 and gex_strength == "Strong":
        dom_driver = "STRONG_POSITIVE_GAMMA"
        dom_label = "Dealer Long-Gamma Pinning"
        dom_desc = (
            f"Dealer long-gamma pinning (+{net_gex_m:.1f}M/1%, Strong) acts as a shock absorber dampening intraday swings."
        )
        dom_tone = "emerald"
    elif vanna_strength == "Strong":
        dom_driver = "STRONG_VANNA"
        dom_label = "Mechanical Vanna Delta Hedging"
        dom_desc = (
            f"Strong Vanna ({total_vex_m:+.1f}M per -1% IV drop) means IV shifts drive dealer delta rebalancing."
        )
        dom_tone = "amber"
    elif charm_strength == "Strong" and days_to_opex <= 7:
        dom_driver = "STRONG_CHARM_OPEX"
        dom_label = "OPEX Charm Time-Decay Pull"
        dom_desc = (
            f"Strong Charm ({total_cex_m:+.1f}M/day) with {days_to_opex} DTE pulls ${sym} toward the OPEX magnet."
        )
        dom_tone = "blue"
    else:
        dom_driver = "OPTIONS_NEUTRAL"
        dom_label = "Weak Dealer Plumbing — Macro-Vol Leads"
        dom_desc = (
            "Weak option dealer flows relative to 20d ADV; rely primarily on Clock 2 Macro-Vol and cash price action."
        )
        dom_tone = "slate"

    scen = _classify_8_scenario(net_gex_m, total_vex_m, total_cex_m, vol_ratio_pct, gex_strength)

    # Clock 1 vs Clock 2 Alignment Verdict
    pos_gex_mode = net_gex_m >= 0.0
    healthy_macro_vol = (term_slope <= 1.00) and (vrp_z >= -0.5)
    stressed_macro_vol = (term_slope > 1.02) or (vrp_z <= -1.2) or (grid_regime in ("DEFLATION", "STAGFLATION") and skew_pct_90 >= 70.0)

    if pos_gex_mode and healthy_macro_vol and term_slope <= 0.98:
        clock_alignment = "✅ Aligned Bullish Grind"
        align_tone = "emerald"
        align_note = "Clock 1 +GEX dealer cushion aligns with Clock 2 VIX contango and constructive VRP carry."
    elif (not pos_gex_mode) and term_slope <= 1.00 and vrp_z > -1.0:
        clock_alignment = "⚡ Fast Dip Inside Bull Regime"
        align_tone = "amber"
        align_note = "Clock 1 short-gamma amplifies near-term swings while Clock 2 curve stays in contango — buyable dips once flip/floor stabilizes."
    elif pos_gex_mode and stressed_macro_vol:
        clock_alignment = "⚠️ Artificial Pin Before Post-OPEX Drop"
        align_tone = "amber"
        align_note = f"Near-term +GEX pin masks macro fragility ({'Backwardation' if term_slope > 1.02 else grid_regime}); expect range expansion after {c1.get('next_monthly_opex')}."
    elif (not pos_gex_mode) and (term_slope > 1.02 or vrp_z <= -1.2):
        clock_alignment = "🚨 Active Deleveraging / Crash Risk"
        align_tone = "rose"
        align_note = "Clock 1 −GEX mechanical selling combines with Clock 2 backwardation/VRP dislocation — acute left-tail fragility."
    else:
        clock_alignment = "⚖️ Mixed / Transitional Vol Surface"
        align_tone = "slate"
        align_note = f"Mixed signals across Clock 1 ({net_gex_m:+.1f}M GEX) and Clock 2 (VIX/VIX3M {term_slope:.2f}x, VRP Z {vrp_z:+.2f}σ)."

    # 2-3 Dynamic Level-Based Actionable Ideas
    ideas: List[str] = []
    if cash_override:
        ideas.append(
            f"Respect cash flow momentum ({vol_yest_pct:.0f}% ADV): avoid fading breakouts blindly at the ${call_wall:.2f} Call Wall or ${put_wall:.2f} Put Wall until volume normalizes."
        )
    elif pos_gex_mode:
        ideas.append(
            f"Fade rallies near the ${call_wall:.2f} OI Call Wall and buy controlled dips toward the ${gamma_flip:.2f} Gamma Flip while Net GEX stays positive."
        )
    else:
        ideas.append(
            f"Cut position sizing and widen stops below ${gamma_flip:.2f} Flip; watch ${put_wall:.2f} Put Wall for downside acceleration vs. sudden Vanna short-covering bounces."
        )

    if term_slope > 1.02:
        ideas.append(
            f"Wait for VIX/VIX3M ({term_slope:.2f}x Backwardation) to roll back below 1.00 before selling puts or pressing full equity beta."
        )
    elif front_kink and total_vex_m > 0:
        ideas.append(
            f"Front-end VIX9D kink ({vix9d_v:.1f} > VIX {vix_v:.1f}) primes a post-event IV crush that unlocks +${total_vex_m:.1f}M in Vanna dealer buying."
        )
    elif 0.5 <= vrp_z <= 1.8:
        ideas.append(
            f"Harvest 13w–16w carry in the Peak-VRP sweet spot ({vrp_z:+.2f}σ) via defined-risk spreads anchored outside ${put_wall:.0f}–${call_wall:.0f}."
        )
    else:
        ideas.append(
            f"Monitor the ${c1.get('next_monthly_opex')} OPEX window ({days_to_opex} DTE, {opex_share:.1f}% GEX share) for post-expiration unpin volatility."
        )

    if vgex_status == "BREAKOUT_REPRICING_UP":
        ideas.append(
            f"Fresh intraday calls are lifting resistance to ${vgex_call_wall:.2f} vGEX Wall ahead of ${call_wall:.2f} OI Wall."
        )
    elif vgex_status == "BREAKDOWN_REPRICING_DOWN":
        ideas.append(
            f"Fresh intraday puts are migrating support lower to ${vgex_put_wall:.2f} vGEX Wall below ${put_wall:.2f} OI Wall."
        )

    master_verdict = {
        "ticker": sym,
        "dominant_driver": dom_driver,
        "dominant_driver_label": dom_label,
        "dominant_driver_summary": dom_desc,
        "dominant_driver_tone": dom_tone,
        "scenario_id": scen["scenario_id"],
        "scenario_label": scen["scenario_label"],
        "probability_band": scen["probability_band"],
        "scenario_summary": scen["summary"],
        "clock_alignment": clock_alignment,
        "alignment_tone": align_tone,
        "alignment_note": align_note,
        "actionable_ideas": ideas[:3],
    }

    # ------------------------------------------------------------------
    # 3. Relational Per-Card Badges (13 Keys)
    # ------------------------------------------------------------------
    if days_to_opex <= 5:
        b_opex = {"icon": "🔒", "label": f"Pin Window ({days_to_opex} DTE)", "tone": "rose" if opex_share > 35 else "amber", "relation_note": "OPEX pinning forces peak near expiry."}
    elif days_to_opex <= 15:
        b_opex = {"icon": "📅", "label": f"Mid-Cycle ({days_to_opex} DTE)", "tone": "blue", "relation_note": "Monthly hedges actively shaping corridor."}
    else:
        b_opex = {"icon": "🔓", "label": f"Post-OPEX Reset ({days_to_opex} DTE)", "tone": "slate", "relation_note": "Low near-term time decay; macro leads."}

    if net_gex_m >= 0:
        b_gex = {
            "icon": "🛡️",
            "label": "Shock Absorber (+GEX)",
            "tone": "amber" if cash_override else "emerald",
            "relation_note": "🌊 Cash Flow Override active (>125% ADV)" if cash_override else "Dealers fade extremes & dampen realized vol.",
        }
    else:
        b_gex = {
            "icon": "🔥",
            "label": "Vol Accelerator (−GEX)",
            "tone": "rose",
            "relation_note": "🌊 Cash Flow Override amplifies breaks" if cash_override else "Dealers chase direction & widen swings.",
        }

    if total_vex_m >= 0:
        b_vanna = {
            "icon": "🚀",
            "label": "Vol-Crush Fuel (+Vanna)",
            "tone": "emerald",
            "relation_note": f"🎯 Event Catalyst Active (VIX9D {vix9d_v:.1f} > VIX {vix_v:.1f})" if front_kink else "Falling IV prompts mechanical dealer buying.",
        }
    else:
        b_vanna = {
            "icon": "⚡",
            "label": "Vol-Spike Drag (−Vanna)",
            "tone": "rose",
            "relation_note": f"🎯 Event Catalyst Active (VIX9D {vix9d_v:.1f} > VIX {vix_v:.1f})" if front_kink else "Rising IV triggers dealer selling pressure.",
        }

    charm_faded = strong_neg_gex or cash_override
    if total_cex_m >= 0:
        b_charm = {
            "icon": "🧲",
            "label": "OPEX Drift Up (+Charm)",
            "tone": "slate" if charm_faded else "emerald",
            "relation_note": "🔇 Faded by −GEX / High Vol" if charm_faded else f"Time decay creates +${abs(total_cex_m):.1f}M/day bid.",
        }
    else:
        b_charm = {
            "icon": "⬇️",
            "label": "Afternoon Fade (−Charm)",
            "tone": "slate" if charm_faded else "amber",
            "relation_note": "🔇 Faded by −GEX / High Vol" if charm_faded else "Calls decay & lift dealer supply into close.",
        }

    if opex_share > 35.0 and days_to_opex <= 5:
        b_unpin = {"icon": "🔒", "label": "Heavy Pinning (>35% & ≤5 DTE)", "tone": "rose", "relation_note": "Large gamma cliff opens after Friday settlement."}
    elif days_to_opex >= 20 or opex_share < 12.0:
        b_unpin = {"icon": "🔓", "label": "Post-OPEX Breakout Window", "tone": "amber", "relation_note": "Low OPEX concentration leaves tape unconstrained."}
    else:
        b_unpin = {"icon": "⚖️", "label": "Distributed Gamma", "tone": "blue", "relation_note": f"{opex_share:.1f}% of total |GEX| sits at monthly OPEX."}

    if vol_regime_label == "Weak":
        b_vol = {"icon": "🔵", "label": "Weak (<80% — Dealers Dominate)", "tone": "blue", "relation_note": "Light cash tape allows OI walls to hold cleanly."}
    elif vol_regime_label == "Strong":
        b_vol = {"icon": "🔴", "label": "Strong (>125% — Cash Overrides Dealers)", "tone": "rose", "relation_note": "Institutional flows punch straight through walls."}
    else:
        b_vol = {"icon": "⚪", "label": "Usual (80–125% — Balanced)", "tone": "slate", "relation_note": "Neither cash nor option plumbing dominates alone."}

    if vgex_status == "BREAKOUT_REPRICING_UP":
        b_vgex = {"icon": "📈", "label": "Repricing Higher", "tone": "emerald", "relation_note": f"vGEX Call Wall (${vgex_call_wall:.0f}) leads OI (${call_wall:.0f})."}
    elif vgex_status == "BREAKDOWN_REPRICING_DOWN":
        b_vgex = {"icon": "📉", "label": "Repricing Lower", "tone": "rose", "relation_note": f"vGEX Put Wall (${vgex_put_wall:.0f}) undercuts OI (${put_wall:.0f})."}
    else:
        b_vgex = {"icon": "✅", "label": "Walls Confirmed", "tone": "blue", "relation_note": "Intraday volume confirms overnight OI levels."}

    if term_slope < 0.90:
        b_vix_term = {"icon": "☀️", "label": "Steep Contango (<0.90)", "tone": "emerald", "relation_note": "Calm near-term pricing supports steady risk carry."}
    elif term_slope > 1.02:
        b_vix_term = {"icon": "⛈️", "label": "Backwardation (>1.02)", "tone": "rose", "relation_note": "Acute front-month panic; pause dip-buying."}
    else:
        b_vix_term = {"icon": "🌥️", "label": "Flattening (0.90–1.02)", "tone": "amber", "relation_note": "Event hedging lifting front-end relative to 3M."}

    # Recent 5-session skew shift vs 5d spot move from DB OptionsSkewHistory
    skew_vals = [float(_extract_attr(r, "skew_25d_30d")) for r in skew_history_rows if _extract_attr(r, "skew_25d_30d") is not None]
    skew_delta_5d = None
    if len(skew_vals) >= 2:
        skew_delta_5d = skew_vals[0] - skew_vals[min(4, len(skew_vals) - 1)]

    if spot_5d_ret is not None and spot_5d_ret > 0.35 and (
        (skew_delta_5d is not None and skew_delta_5d > 0.4) or skew_pct_90 >= 68.0
    ):
        b_skew = {"icon": "🕵️", "label": "Smart-Money Hedging", "tone": "amber", "relation_note": f"Spot +{spot_5d_ret:.1f}% (5d) while crash put skew holds firm."}
    elif spot_5d_ret is not None and spot_5d_ret > 0.5 and (
        (skew_delta_5d is not None and skew_delta_5d < -0.5) or skew_pct_90 <= 25.0
    ):
        b_skew = {"icon": "🎢", "label": "Fragile FOMO Melt-Up", "tone": "rose", "relation_note": f"Spot +{spot_5d_ret:.1f}% (5d) while put protection is abandoned."}
    else:
        b_skew = {"icon": "🛡️", "label": "Normal Put Skew", "tone": "blue", "relation_note": f"30d 25Δ skew at {skew_30d:+.1f} pts ({skew_pct_90:.0f}th 90d pct)."}

    if cor1m_v is None:
        b_cor1m = {"icon": "⚖️", "label": "Implied Corr N/A", "tone": "slate", "relation_note": "^COR1M feed unavailable for session."}
    elif float(cor1m_v) < 30.0:
        b_cor1m = {"icon": "🎯", "label": "Stock-Picker's Market (<30)", "tone": "emerald", "relation_note": "Low correlation favors single-stock dispersion."}
    elif float(cor1m_v) > 50.0:
        b_cor1m = {"icon": "🌊", "label": "Macro Panic Wave (>50)", "tone": "rose", "relation_note": "All stocks moving together in macro de-grossing."}
    else:
        b_cor1m = {"icon": "⚖️", "label": "Moderate Rotation (30–50)", "tone": "blue", "relation_note": "Balanced macro vs idiosyncratic stock drivers."}

    if inv_etf_pct > 48.0:
        b_inv = {"icon": "🔥", "label": "Retail Capitulation Buy (>48%)", "tone": "emerald", "relation_note": "Crowded inverse-ETF hedging marks washout lows."}
    elif inv_etf_pct < 19.0:
        b_inv = {"icon": "🎈", "label": "Bullish Complacency (<19%)", "tone": "rose", "relation_note": "Heavy 3x long crowding warns of air-pocket risk."}
    else:
        b_inv = {"icon": "⚖️", "label": "Equilibrium", "tone": "slate", "relation_note": "Balanced leveraged bull/bear ETF volume share."}

    vrp_hist_vals = [float(_extract_attr(r, "vrp_z_252d")) for r in vol_history_rows if _extract_attr(r, "vrp_z_252d") is not None]
    vrp_pct_252d = _compute_percentile(vrp_hist_vals, vrp_z)
    pct_str = f"{vrp_pct_252d:.0f}th 252d pct" if vrp_pct_252d is not None else "252d rolling"

    if 0.5 <= vrp_z <= 1.8:
        b_vrp = {"icon": "🎯", "label": "Sweet Spot (+0.5σ to +1.8σ)", "tone": "emerald", "relation_note": f"{pct_str} • Optimal short-vol carry window."}
    elif vrp_z > 2.0:
        b_vrp = {"icon": "🎈", "label": "Overcrowded (> +2.0σ)", "tone": "amber", "relation_note": f"{pct_str} • Stretched short-vol positioning."}
    elif vrp_z < -1.5:
        b_vrp = {"icon": "💥", "label": "Dislocation (< −1.5σ)", "tone": "rose", "relation_note": f"{pct_str} • Realized vol exceeds implied."}
    else:
        b_vrp = {"icon": "⚖️", "label": "Balanced", "tone": "blue", "relation_note": f"{pct_str} • Neutral IV-RV spread ({vrp_spread:+.1f} pts)."}

    comp_bias = float(w13.get("composite_bias_score") or 0.0)
    if comp_bias >= 20.0 and term_slope <= 1.00:
        b_peak = {"icon": "📈", "label": "Constructive 13w–16w", "tone": "emerald", "relation_note": f"VRP ({vrp_z:+.2f}σ), {term_slope:.2f}x slope & {grid_regime} support upside."}
    elif comp_bias <= -20.0 or term_slope > 1.02:
        b_peak = {"icon": "🛡️", "label": "Defensive / Asymmetric Downside", "tone": "rose", "relation_note": f"{grid_regime} macro & {skew_pct_90:.0f}th skew favor downside protection."}
    else:
        b_peak = {"icon": "⚖️", "label": "Two-Way Range", "tone": "amber", "relation_note": f"{grid_regime} alignment produces balanced 90d–112d cones."}

    card_badges = {
        "opex_calendar": b_opex,
        "net_gex": b_gex,
        "vanna": b_vanna,
        "charm": b_charm,
        "opex_unpin": b_unpin,
        "volume_regime": b_vol,
        "vgex_walls": b_vgex,
        "vix_term": b_vix_term,
        "skew_25d": b_skew,
        "cor1m": b_cor1m,
        "inverse_etf": b_inv,
        "vrp_zscore": b_vrp,
        "peak_vrp_13w": b_peak,
    }

    # ------------------------------------------------------------------
    # 4. Live Graph Readers (4 Charts)
    # ------------------------------------------------------------------
    # Chart 1A: Strikes + Walls + vGEX
    cw_dist_pct = ((call_wall - s_px) / max(1e-6, s_px)) * 100.0
    pw_dist_pct = ((put_wall - s_px) / max(1e-6, s_px)) * 100.0
    flip_dist_pct = ((s_px - gamma_flip) / max(1e-6, s_px)) * 100.0
    corridor_span = max(0.01, call_wall - put_wall)
    corridor_pos = max(0.0, min(100.0, ((s_px - put_wall) / corridor_span) * 100.0))

    if vgex_status == "BREAKOUT_REPRICING_UP":
        c1a_tag = "📈 Call-Side Repricing"
        c1a_tone = "emerald"
        c1a_msg = (
            f"Spot (${s_px:.2f}) trades {corridor_pos:.0f}% through the ${put_wall:.0f}–${call_wall:.0f} OI corridor "
            f"({flip_dist_pct:+.2f}% vs ${gamma_flip:.2f} Flip). Fresh intraday calls are lifting resistance to ${vgex_call_wall:.0f}."
        )
        c1a_idea = f"Trail stops higher toward ${gamma_flip:.2f} and watch for breakouts above ${call_wall:.0f} targeting ${vgex_call_wall:.0f}."
    elif vgex_status == "BREAKDOWN_REPRICING_DOWN":
        c1a_tag = "📉 Put-Side Repricing"
        c1a_tone = "rose"
        c1a_msg = (
            f"Spot (${s_px:.2f}) trades {flip_dist_pct:+.2f}% vs ${gamma_flip:.2f} Flip ({pw_dist_pct:.2f}% above ${put_wall:.0f} Put Wall). "
            f"Intraday put volume is migrating support lower toward ${vgex_put_wall:.0f}."
        )
        c1a_idea = f"Avoid catching dips until ${vgex_put_wall:.0f} holds; bounces toward ${gamma_flip:.2f} face dealer supply."
    elif net_gex_m >= 0:
        c1a_tag = "🛡️ Cushion Wall Corridor"
        c1a_tone = "emerald"
        c1a_msg = (
            f"Spot (${s_px:.2f}) sits {corridor_pos:.0f}% across the ${put_wall:.0f} (${pw_dist_pct:.1f}%) to ${call_wall:.0f} ({cw_dist_pct:+.1f}%) OI corridor, "
            f"with intraday vGEX confirming walls."
        )
        c1a_idea = f"Respect mean-reversion inside ${put_wall:.0f}–${call_wall:.0f}; trim longs near ${call_wall:.0f} and buy pullbacks near ${gamma_flip:.2f}."
    else:
        c1a_tag = "🔥 Short-Gamma Open Pocket"
        c1a_tone = "rose"
        c1a_msg = (
            f"Spot (${s_px:.2f}) trades {flip_dist_pct:+.2f}% vs ${gamma_flip:.2f} Flip under net negative GEX ({net_gex_m:+.1f}M), "
            f"keeping intraday realized ranges wide between ${put_wall:.0f} and ${call_wall:.0f}."
        )
        c1a_idea = f"Use smaller sizing; expect fast directional air-pockets until price reclaims ${gamma_flip:.2f} Flip."

    # Chart 1B: Breeden-Litzenberger Density
    bl = c1.get("breeden_litzenberger") or {}
    bl_mode = _sfloat(bl.get("implied_mode_price"), s_px, 2) or s_px
    bl_rng = bl.get("implied_range_1sigma") or [s_px * 0.96, s_px * 1.04]
    bl_lo, bl_hi = float(bl_rng[0]), float(bl_rng[1])
    cone_width_pct = ((bl_hi - bl_lo) / max(1e-6, s_px)) * 100.0
    dn5 = float(bl.get("tail_prob_down_5pct") or 0.0)
    up5 = float(bl.get("tail_prob_up_5pct") or 0.0)
    curve_pts = bl.get("density_curve") or []

    # Local peak count check for bimodal distribution
    local_peaks = 0
    if len(curve_pts) >= 5:
        dens = [float(p.get("probability_density") or 0.0) for p in curve_pts]
        max_d = max(dens) if dens else 0.0
        for idx in range(1, len(dens) - 1):
            if dens[idx] > dens[idx - 1] and dens[idx] > dens[idx + 1] and dens[idx] >= 0.35 * max_d:
                local_peaks += 1

    mode_gap_pct = ((bl_mode - s_px) / max(1e-6, s_px)) * 100.0
    if not bl.get("available"):
        c1b_tag = "⚪ Sparse OPEX Chain"
        c1b_tone = "slate"
        c1b_msg = "Insufficient bid/ask call strikes on Next Monthly OPEX to fit a continuous risk-neutral probability curve."
        c1b_idea = "Rely on Clock 1 OI Call/Put Walls and Clock 2 4w implied 1σ range."
    elif dn5 > max(1.0, up5) * 1.45:
        c1b_tag = "Fat Left Tail (Crash Hedging)"
        c1b_tone = "rose"
        c1b_msg = (
            f"Monthly OPEX options price a {dn5:.1f}% chance of a −5% drop vs {up5:.1f}% for +5% upside (1σ width {cone_width_pct:.1f}%, Magnet ${bl_mode:.2f})."
        )
        c1b_idea = f"Downside crash insurance is bid up; use put spreads rather than outright long puts and watch ${bl_mode:.2f} as gravity."
    elif cone_width_pct > 8.0 or local_peaks >= 2:
        c1b_tag = "Wide / Bimodal (Event Uncertainty)"
        c1b_tone = "amber"
        c1b_msg = (
            f"Risk-neutral PDF spans a wide {cone_width_pct:.1f}% 1σ cone (${bl_lo:.2f}–${bl_hi:.2f}) with Magnet at ${bl_mode:.2f} ({mode_gap_pct:+.1f}% vs Spot)."
        )
        c1b_idea = f"Market prices two-sided event risk; size smaller around ${bl_mode:.2f} or harvest elevated wings via iron condors."
    elif cone_width_pct < 4.5:
        c1b_tag = "Tall Narrow Bell (Pinning)"
        c1b_tone = "emerald"
        c1b_msg = (
            f"Tight {cone_width_pct:.1f}% 1σ OPEX bell (${bl_lo:.2f}–${bl_hi:.2f}) peaks sharply at ${bl_mode:.2f} ({mode_gap_pct:+.1f}% from Spot)."
        )
        c1b_idea = f"Strong expiration pinning priced around ${bl_mode:.2f}; favor iron flies or butterflies centered near the magnet."
    else:
        c1b_tag = "Balanced Bell (Normal Dispersion)"
        c1b_tone = "blue"
        c1b_msg = (
            f"Balanced {cone_width_pct:.1f}% 1σ bell (${bl_lo:.2f}–${bl_hi:.2f}) with Magnet at ${bl_mode:.2f} and −5% / +5% tails at {dn5:.1f}% / {up5:.1f}%."
        )
        c1b_idea = f"Use ${bl_mode:.2f} as the base-case {c1.get('next_monthly_opex')} settlement target."

    # Chart 2A: Live VIX Term Structure vs 1Y Median
    c9 = next((x.get("current") for x in term_curve if "9D" in str(x.get("tenor"))), vix9d_v)
    c30 = next((x.get("current") for x in term_curve if "30D" in str(x.get("tenor"))), vix_v)
    c93 = next((x.get("current") for x in term_curve if "93D" in str(x.get("tenor"))), vix3m_v)
    c180 = next((x.get("current") for x in term_curve if "180D" in str(x.get("tenor"))), vix6m_v)
    m30 = next((x.get("median_1y") for x in term_curve if "30D" in str(x.get("tenor"))), None)
    med_note = f" vs 1Y median {m30:.1f}" if m30 is not None else ""

    if c9 is not None and c30 is not None and c93 is not None and (c9 > c30 > c93 or term_slope > 1.02):
        c2a_tag = "Full Downward Slope (Backwardation)"
        c2a_tone = "rose"
        c2a_msg = (
            f"Systemic stress and active deleveraging: near-term panic (VIX9D {c9:.1f} → VIX {c30:.1f}{med_note}) exceeds 3-month vol (VIX3M {c93:.1f})."
        )
        c2a_idea = "Avoid selling puts or catching early dips until the front end drops back below VIX3M."
    elif c9 is not None and c30 is not None and c93 is not None and c9 > c30 and c30 < c93:
        c2a_tag = "Front-End Kink (Event Risk)"
        c2a_tone = "amber"
        c2a_msg = (
            f"Localized event risk priced into the next 9 days (VIX9D {c9:.1f} > VIX {c30:.1f}{med_note}) while 3-month VIX3M ({c93:.1f}) stays calmer."
        )
        c2a_idea = "Watch for a mechanical Vanna rally once the near-term macro/earnings catalyst passes and VIX9D crushes."
    elif 0.95 <= term_slope <= 1.02:
        c2a_tag = "Flat / Flattening"
        c2a_tone = "amber"
        c2a_msg = (
            f"Transition zone (VIX/VIX3M {term_slope:.2f}x, VIX {vix_v:.1f}{med_note}); hedgers are quietly bidding up 30-day protection relative to 3M."
        )
        c2a_idea = "Tighten trailing equity stops; wait for slope < 0.95x before adding short-vol carry."
    else:
        c2a_tag = "Upward Sloping (Normal Contango)"
        c2a_tone = "emerald"
        c2a_msg = (
            f"Calm carry environment (VIX9D {vix9d_v:.1f} < VIX {vix_v:.1f}{med_note} < VIX3M {vix3m_v:.1f} < VIX6M {c180 or vix6m_v:.1f}); near-term fear is cheaper than long-term risk."
        )
        c2a_idea = "Constructive curve slope supporting steady VRP harvesting and buy-the-dip beta."

    # Chart 2B: 252d Rolling VRP Z-Score
    vrp_5d_delta = None
    if len(vrp_hist_vals) >= 6:
        vrp_5d_delta = round(vrp_hist_vals[-1] - vrp_hist_vals[-6], 2)
    trend_word = (
        f"expanding ({vrp_5d_delta:+.2f}σ over 5d)" if (vrp_5d_delta is not None and vrp_5d_delta > 0.15)
        else (f"compressing ({vrp_5d_delta:+.2f}σ over 5d)" if (vrp_5d_delta is not None and vrp_5d_delta < -0.15)
              else "holding steady over 5d")
    )
    pct_clause = f" ({vrp_pct_252d:.0f}th 1Y percentile)" if vrp_pct_252d is not None else ""

    if 0.5 <= vrp_z <= 1.8:
        c2b_tag = "Sweet Spot (+0.5σ to +1.8σ)"
        c2b_tone = "emerald"
        c2b_msg = f"VRP Z sits at {vrp_z:+.2f}σ{pct_clause}, {trend_word} — implied vol pays an attractive carry premium without crowded extremes."
        c2b_idea = "Deploy 13w–16w equity exposure or harvest credit spreads in the sweet-spot carry zone."
    elif vrp_z > 2.0:
        c2b_tag = "Overcrowded (> +2.0σ)"
        c2b_tone = "amber"
        c2b_msg = f"VRP Z is stretched at {vrp_z:+.2f}σ{pct_clause}, {trend_word} — short-vol crowding leaves markets vulnerable to sudden vol spikes."
        c2b_idea = "Take profits on short-vol books and add cheap upside-convex hedges or OTM puts."
    elif vrp_z < -1.5:
        c2b_tag = "Dislocation (< −1.5σ)"
        c2b_tone = "rose"
        c2b_msg = f"VRP Z dropped to {vrp_z:+.2f}σ{pct_clause}, {trend_word} — realized volatility is outrunning implied option pricing."
        c2b_idea = "Avoid naked option selling; let realized volatility mean-revert toward neutral 0σ before scaling risk back up."
    else:
        c2b_tag = "Balanced Carry Zone"
        c2b_tone = "blue"
        c2b_msg = f"VRP Z stands at {vrp_z:+.2f}σ{pct_clause}, {trend_word} — balanced pricing between implied 30d vol and 21d realized moves."
        c2b_idea = "Follow Clock 1 GEX levels and Clock 2 VIX curve slope for primary directional cues."

    chart_insights = {
        "chart_1a_strikes": {
            "shape_tag": c1a_tag,
            "tone": c1a_tone,
            "plain_english": c1a_msg,
            "actionable_idea": c1a_idea,
        },
        "chart_1b_bl_density": {
            "shape_tag": c1b_tag,
            "tone": c1b_tone,
            "plain_english": c1b_msg,
            "actionable_idea": c1b_idea,
        },
        "chart_2a_term_structure": {
            "shape_tag": c2a_tag,
            "tone": c2a_tone,
            "plain_english": c2a_msg,
            "actionable_idea": c2a_idea,
        },
        "chart_2b_vrp_history": {
            "shape_tag": c2b_tag,
            "tone": c2b_tone,
            "plain_english": c2b_msg,
            "actionable_idea": c2b_idea,
        },
    }

    master_verdict["sleeve_playbook"] = compute_disposal_and_hedge_playbook(
        ticker=sym,
        spot=s_px,
        c1=c1,
        c2=c2,
        zulauf_momentum=zulauf_momentum,
        global_liquidity_tap=global_liquidity_tap,
        defensive_rotation=defensive_rotation,
        master_verdict=master_verdict,
    )

    return {
        "master_verdict": master_verdict,
        "card_badges": card_badges,
        "chart_insights": chart_insights,
        "zulauf_context": {
            "zulauf_momentum": zulauf_momentum,
            "global_liquidity_tap": global_liquidity_tap,
            "defensive_rotation": defensive_rotation,
        },
    }
