"""
backend/app/quant_engine/iv_greeks_solver.py
============================================
Vectorized Black-Scholes Implied Volatility Inversion (Newton-Raphson + Brentq fallback)
and Exact Dealer Microstructure Solver for Historical & Daily Option Chains.

Features:
1. Direct fast-path: trusts MarketData.app iv/delta/gamma for dte >= 1 contracts when valid.
2. Vectorized BS Newton-Raphson (max 15 iter, tol 1e-5) + scipy.optimize.brentq fallback
   for dte == 0 or null/zero IV contracts after no-arbitrage intrinsic checks.
3. Exact analytical Delta, Gamma, Vanna, and Daily Charm vectorized across strikes & DTEs.
4. Identical formulas & ADV/DTE strength badges as options_dual_clock.py, plus zlib strike archive.
"""

import json
import math
import zlib
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
from scipy.optimize import brentq
from scipy.stats import norm

try:
    from app.quant_engine.options_dual_clock import (
        _compute_breeden_litzenberger_density,
        _resolve_expirations,
        classify_greek_strength,
        safe_float,
        safe_int,
    )
except ImportError:
    from backend.app.quant_engine.options_dual_clock import (
        _compute_breeden_litzenberger_density,
        _resolve_expirations,
        classify_greek_strength,
        safe_float,
        safe_int,
    )


def bs_price_vec(
    S: float,
    K: np.ndarray,
    T: np.ndarray,
    sigma: np.ndarray,
    r: float,
    is_call: np.ndarray,
) -> np.ndarray:
    """Vectorized European Black-Scholes option price."""
    t_eff = np.maximum(T, 1.0 / 365.0)
    sig = np.clip(sigma, 1e-4, 5.0)
    sqrt_t = np.sqrt(t_eff)
    d1 = (np.log(S / np.maximum(K, 1e-4)) + (r + 0.5 * sig ** 2) * t_eff) / (sig * sqrt_t)
    d2 = d1 - sig * sqrt_t
    disc = np.exp(-r * t_eff)
    call_px = S * norm.cdf(d1) - K * disc * norm.cdf(d2)
    put_px = K * disc * norm.cdf(-d2) - S * norm.cdf(-d1)
    return np.where(is_call, call_px, put_px)


def bs_vega_vec(
    S: float,
    K: np.ndarray,
    T: np.ndarray,
    sigma: np.ndarray,
    r: float,
) -> np.ndarray:
    """Vectorized Black-Scholes Vega (dPrice/dSigma)."""
    t_eff = np.maximum(T, 1.0 / 365.0)
    sig = np.clip(sigma, 1e-4, 5.0)
    sqrt_t = np.sqrt(t_eff)
    d1 = (np.log(S / np.maximum(K, 1e-4)) + (r + 0.5 * sig ** 2) * t_eff) / (sig * sqrt_t)
    return S * norm.pdf(d1) * sqrt_t


def compute_bs_greeks_multi_t(
    S: float,
    K: np.ndarray,
    T: np.ndarray,
    sigma: np.ndarray,
    r: float,
    is_call: np.ndarray,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """
    Vectorized Delta, Gamma, Vanna, Daily Charm across heterogeneous K, T, sigma, and call/put flags.
    Uses identical analytical definitions to options_dual_clock.compute_bs_greeks_vec.
    """
    t_eff = np.maximum(np.asarray(T, dtype=float), 1.0 / 365.0)
    k_safe = np.maximum(np.asarray(K, dtype=float), 0.01)
    sig_raw = np.asarray(sigma, dtype=float)
    sig = np.clip(np.where(np.isnan(sig_raw) | (sig_raw <= 0.02), 0.25, sig_raw), 0.05, 3.0)
    is_c = np.asarray(is_call, dtype=bool)

    sqrt_t = np.sqrt(t_eff)
    d1 = (np.log(S / k_safe) + (r + 0.5 * sig ** 2) * t_eff) / (sig * sqrt_t)
    d2 = d1 - sig * sqrt_t
    pdf_d1 = norm.pdf(d1)

    cdf_d1 = norm.cdf(d1)
    delta = np.where(is_c, cdf_d1, cdf_d1 - 1.0)
    gamma = pdf_d1 / (S * sig * sqrt_t)
    vanna = -pdf_d1 * d2 / sig
    charm_annual = -pdf_d1 * (2.0 * r * t_eff - d2 * sig * sqrt_t) / (2.0 * t_eff * sig * sqrt_t)
    charm_daily = charm_annual / 365.0
    return delta, gamma, vanna, charm_daily


def invert_iv_vec(
    prices: np.ndarray,
    S: float,
    K: np.ndarray,
    T: np.ndarray,
    r: float,
    is_call: np.ndarray,
    max_iter: int = 15,
    tol: float = 1e-5,
) -> np.ndarray:
    """
    Inverts exact Black-Scholes IV via vectorized Newton-Raphson + Brentq fallback.
    Rejects quotes violating no-arbitrage intrinsic floors (returns np.nan for those).
    """
    n = len(prices)
    out = np.full(n, np.nan, dtype=float)
    if n == 0 or S <= 0:
        return out

    t_eff = np.maximum(np.asarray(T, dtype=float), 1.0 / 365.0)
    k_arr = np.asarray(K, dtype=float)
    px = np.asarray(prices, dtype=float)
    is_c = np.asarray(is_call, dtype=bool)

    disc = np.exp(-r * t_eff)
    intrinsic = np.where(is_c, np.maximum(0.0, S - k_arr * disc), np.maximum(0.0, k_arr * disc - S))
    valid_mask = np.isfinite(px) & (px > 0.0) & (k_arr > 0.0) & (px > intrinsic + 1e-4)
    if not np.any(valid_mask):
        return out

    idx_valid = np.where(valid_mask)[0]
    k_v = k_arr[idx_valid]
    t_v = t_eff[idx_valid]
    px_v = px[idx_valid]
    c_v = is_c[idx_valid]

    sig = np.full(len(idx_valid), 0.25, dtype=float)
    converged = np.zeros(len(idx_valid), dtype=bool)

    for _ in range(max_iter):
        active = ~converged
        if not np.any(active):
            break
        bs_p = bs_price_vec(S, k_v[active], t_v[active], sig[active], r, c_v[active])
        diff = bs_p - px_v[active]
        newly_done = np.abs(diff) < tol
        vega = bs_vega_vec(S, k_v[active], t_v[active], sig[active], r)
        safe_step = (~newly_done) & (vega > 1e-5)

        act_indices = np.where(active)[0]
        done_indices = act_indices[newly_done]
        converged[done_indices] = True

        step_indices = act_indices[safe_step]
        if len(step_indices) > 0:
            step = np.clip(diff[safe_step] / vega[safe_step], -0.5, 0.5)
            sig[step_indices] = np.clip(sig[step_indices] - step, 0.01, 4.0)

    # Brentq scalar fallback for any valid non-converged edge cases (deep OTM/ITM)
    non_conv = np.where(~converged)[0]
    for j in non_conv:
        kj = float(k_v[j])
        tj = float(t_v[j])
        pj = float(px_v[j])
        cj = bool(c_v[j])
        disc_j = math.exp(-r * tj)

        def _f(s_val: float) -> float:
            sq = math.sqrt(tj)
            d1 = (math.log(S / kj) + (r + 0.5 * s_val * s_val) * tj) / (s_val * sq)
            d2 = d1 - s_val * sq
            if cj:
                return S * float(norm.cdf(d1)) - kj * disc_j * float(norm.cdf(d2)) - pj
            return kj * disc_j * float(norm.cdf(-d2)) - S * float(norm.cdf(-d1)) - pj

        try:
            f_lo, f_hi = _f(0.01), _f(4.0)
            if f_lo * f_hi <= 0:
                sig[j] = float(brentq(_f, 0.01, 4.0, xtol=1e-5, maxiter=50))
                converged[j] = True
        except Exception:
            pass

    final_vals = np.where(converged, sig, np.nan)
    out[idx_valid] = final_vals
    return out


def _select_mid_price(df: pd.DataFrame) -> np.ndarray:
    """Selects best market option price: mid > (bid+ask)/2 > lastPrice."""
    n = len(df)
    mid = df["mid"].to_numpy(dtype=float) if "mid" in df.columns else np.full(n, np.nan)
    bid = df["bid"].to_numpy(dtype=float) if "bid" in df.columns else np.full(n, np.nan)
    ask = df["ask"].to_numpy(dtype=float) if "ask" in df.columns else np.full(n, np.nan)
    last = df["lastPrice"].to_numpy(dtype=float) if "lastPrice" in df.columns else np.full(n, np.nan)

    ba_valid = np.isfinite(bid) & np.isfinite(ask) & (bid > 0.0) & (ask >= bid)
    ba_mid = np.where(ba_valid, 0.5 * (bid + ask), np.nan)
    chosen = np.where(np.isfinite(mid) & (mid > 0.0), mid, ba_mid)
    chosen = np.where(np.isfinite(chosen) & (chosen > 0.0), chosen, np.where(np.isfinite(last) & (last > 0.0), last, np.nan))
    return chosen


def solve_chain_greeks(chain_df: pd.DataFrame, spot: float, r: float = 0.045) -> pd.DataFrame:
    """
    Populates `impliedVolatility`, `delta`, `gamma`, `vanna`, and `charm_daily` on a chain DataFrame.
    Fast-path: uses API-provided iv/delta/gamma for dte >= 1 where valid; inverts IV via BS otherwise.
    """
    if chain_df is None or chain_df.empty or spot <= 0:
        return pd.DataFrame()

    df = chain_df.copy()
    k = df["strike"].to_numpy(dtype=float)
    dte_raw = df["dte"].to_numpy(dtype=float) if "dte" in df.columns else np.ones(len(df))
    t_arr = np.maximum(dte_raw, 1.0) / 365.0
    is_c = (df["side"].astype(str).str.lower() == "call").to_numpy(dtype=bool)

    api_iv = df["iv"].to_numpy(dtype=float) if "iv" in df.columns else (
        df["impliedVolatility"].to_numpy(dtype=float) if "impliedVolatility" in df.columns else np.full(len(df), np.nan)
    )
    has_valid_api_iv = (dte_raw >= 1.0) & np.isfinite(api_iv) & (api_iv >= 0.01) & (api_iv <= 4.0)

    iv_out = api_iv.copy()
    need_inv = ~has_valid_api_iv
    if np.any(need_inv):
        mid_px = _select_mid_price(df)
        inv_vals = invert_iv_vec(mid_px[need_inv], spot, k[need_inv], t_arr[need_inv], r, is_c[need_inv])
        iv_out[need_inv] = inv_vals

    # Fill remaining missing IVs near strike median so Vanna/Charm stay defined on illiquid contracts
    finite_ivs = iv_out[np.isfinite(iv_out) & (iv_out >= 0.02) & (iv_out <= 3.5)]
    fallback_iv = float(np.median(finite_ivs)) if len(finite_ivs) > 0 else 0.25
    iv_calc = np.where(np.isfinite(iv_out) & (iv_out >= 0.01) & (iv_out <= 4.0), iv_out, fallback_iv)

    bs_delta, bs_gamma, vanna, charm_daily = compute_bs_greeks_multi_t(spot, k, t_arr, iv_calc, r, is_c)

    api_delta = df["delta"].to_numpy(dtype=float) if "delta" in df.columns else np.full(len(df), np.nan)
    api_gamma = df["gamma"].to_numpy(dtype=float) if "gamma" in df.columns else np.full(len(df), np.nan)

    use_api_dg = (dte_raw >= 1.0) & np.isfinite(api_delta) & np.isfinite(api_gamma) & (api_gamma > 0.0)
    df["impliedVolatility"] = iv_out
    df["solved_iv"] = iv_calc
    df["delta"] = np.where(use_api_dg, api_delta, bs_delta)
    df["gamma"] = np.where(use_api_dg, api_gamma, bs_gamma)
    df["vanna"] = vanna
    df["charm_daily"] = charm_daily
    df["mid_calc"] = _select_mid_price(df)
    return df


def _extract_25d_skew_from_solved(
    df_exp: pd.DataFrame,
    spot: float,
) -> Tuple[Optional[float], Optional[float]]:
    if df_exp is None or df_exp.empty:
        return None, None
    sub = df_exp[(df_exp["strike"] >= spot * 0.70) & (df_exp["strike"] <= spot * 1.35)].copy()
    if sub.empty:
        return None, None
    c_df = sub[(sub["side"] == "call") & sub["impliedVolatility"].notna() & (sub["impliedVolatility"] > 0.03) & (sub["impliedVolatility"] < 2.5)]
    p_df = sub[(sub["side"] == "put") & sub["impliedVolatility"].notna() & (sub["impliedVolatility"] > 0.03) & (sub["impliedVolatility"] < 2.5)]
    if c_df.empty or p_df.empty:
        return None, None

    c_d = c_df["delta"].to_numpy(dtype=float)
    p_d = p_df["delta"].to_numpy(dtype=float)
    c_iv = c_df["impliedVolatility"].to_numpy(dtype=float)
    p_iv = p_df["impliedVolatility"].to_numpy(dtype=float)

    idx_c25 = int(np.argmin(np.abs(c_d - 0.25)))
    idx_p25 = int(np.argmin(np.abs(p_d - (-0.25))))
    skew_25d = round(float((p_iv[idx_p25] - c_iv[idx_c25]) * 100.0), 2)

    idx_catm = int(np.argmin(np.abs(c_df["strike"].to_numpy(dtype=float) - spot)))
    idx_patm = int(np.argmin(np.abs(p_df["strike"].to_numpy(dtype=float) - spot)))
    atm_iv = round(float(0.5 * (c_iv[idx_catm] + p_iv[idx_patm]) * 100.0), 2)
    return skew_25d, atm_iv


def compress_strike_ladder(ladder: List[Dict[str, Any]]) -> bytes:
    """Serializes and zlib-compresses the +-10% strike ladder for compact Postgres/SQLite storage."""
    raw_json = json.dumps(ladder, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return zlib.compress(raw_json, level=6)


def decompress_strike_ladder(blob: Optional[bytes]) -> List[Dict[str, Any]]:
    """Decompresses zlib strike ladder bytes back to Python list of strike dicts."""
    if not blob:
        return []
    raw_json = zlib.decompress(bytes(blob)).decode("utf-8")
    data = json.loads(raw_json)
    return data if isinstance(data, list) else []


def compute_daily_chain_metrics(
    chain_df: pd.DataFrame,
    spot: Optional[float],
    trade_date: date,
    adv_20d_usd_m: float,
    days_to_opex: int,
    rf_rate_3m: float = 4.5,
) -> Dict[str, Any]:
    """
    Computes complete EOD Dealer Plumbing metrics + +-10% strike ladder from a historical chain.
    """
    if chain_df is None or chain_df.empty:
        return {"available": False}

    # Resolve historical spot from underlyingPrice column if not explicitly supplied
    s_val = float(spot) if (spot is not None and float(spot) > 0) else 0.0
    if s_val <= 0 and "underlyingPrice" in chain_df.columns:
        up = chain_df["underlyingPrice"].dropna()
        up = up[up > 0]
        if not up.empty:
            s_val = float(up.median())
    if s_val <= 0:
        return {"available": False}

    r_dec = max(0.002, min(0.12, float(rf_rate_3m or 4.5) / 100.0))
    solved = solve_chain_greeks(chain_df, s_val, r=r_dec)
    if solved.empty:
        return {"available": False}

    total_vol = float(solved["volume"].fillna(0.0).sum())
    zero_dte_vol = float(solved.loc[solved["dte"] == 0, "volume"].fillna(0.0).sum())
    zero_dte_vol_share = safe_float((zero_dte_vol / max(1.0, total_vol)) * 100.0, 0.0, 1) if total_vol > 0 else 0.0

    call_vol_tot = float(solved.loc[solved["side"] == "call", "volume"].fillna(0.0).sum())
    put_vol_tot = float(solved.loc[solved["side"] == "put", "volume"].fillna(0.0).sum())
    call_oi_tot = float(solved.loc[solved["side"] == "call", "openInterest"].fillna(0.0).sum())
    put_oi_tot = float(solved.loc[solved["side"] == "put", "openInterest"].fillna(0.0).sum())

    pc_vol_ratio = safe_float(put_vol_tot / max(1.0, call_vol_tot), 0.0, 2) if call_vol_tot > 0 else None
    put_call_oi_ratio = safe_float(put_oi_tot / max(1.0, call_oi_tot), 0.0, 2) if call_oi_tot > 0 else None

    sub = solved[(solved["strike"] >= s_val * 0.75) & (solved["strike"] <= s_val * 1.25)].copy()
    if sub.empty:
        return {"available": False}

    is_c = (sub["side"] == "call").to_numpy(dtype=bool)
    sign = np.where(is_c, 1.0, -1.0)
    oi = sub["openInterest"].fillna(0.0).to_numpy(dtype=float)
    vol = sub["volume"].fillna(0.0).to_numpy(dtype=float)
    gamma = sub["gamma"].fillna(0.0).to_numpy(dtype=float)
    vanna = sub["vanna"].fillna(0.0).to_numpy(dtype=float)
    charm_d = sub["charm_daily"].fillna(0.0).to_numpy(dtype=float)
    k_arr = sub["strike"].to_numpy(dtype=float)

    gex_arr = sign * gamma * oi * 100.0 * (s_val ** 2) * 0.01 / 1e6
    vgex_arr = sign * gamma * vol * 100.0 * (s_val ** 2) * 0.01 / 1e6
    vex_arr = sign * (-vanna * 0.01) * oi * 100.0 * s_val / 1e6
    cex_arr = sign * charm_d * oi * 100.0 * s_val / 1e6

    total_gex_m = float(np.nansum(gex_arr))
    total_vgex_m = float(np.nansum(vgex_arr))
    total_vex_m = float(np.nansum(vex_arr))
    total_cex_m = float(np.nansum(cex_arr))

    strike_map: Dict[float, Dict[str, float]] = {}
    for i in range(len(k_arr)):
        kf = round(float(k_arr[i]), 2)
        slot = strike_map.get(kf)
        if slot is None:
            slot = {
                "net_gex_m": 0.0, "vgex_m": 0.0, "vex_m": 0.0, "cex_m": 0.0,
                "call_gex": 0.0, "put_gex": 0.0, "call_vgex": 0.0, "put_vgex": 0.0,
                "call_oi": 0.0, "put_oi": 0.0, "call_vol": 0.0, "put_vol": 0.0,
            }
            strike_map[kf] = slot
        gv = safe_float(gex_arr[i], 0.0, 6)
        vgv = safe_float(vgex_arr[i], 0.0, 6)
        slot["net_gex_m"] += gv
        slot["vgex_m"] += vgv
        slot["vex_m"] += safe_float(vex_arr[i], 0.0, 6)
        slot["cex_m"] += safe_float(cex_arr[i], 0.0, 6)
        if is_c[i]:
            slot["call_gex"] += gv
            slot["call_vgex"] += vgv
            slot["call_oi"] += safe_float(oi[i], 0.0, 2)
            slot["call_vol"] += safe_float(vol[i], 0.0, 2)
        else:
            slot["put_gex"] += gv
            slot["put_vgex"] += vgv
            slot["put_oi"] += safe_float(oi[i], 0.0, 2)
            slot["put_vol"] += safe_float(vol[i], 0.0, 2)

    sorted_k = sorted(strike_map.keys())
    call_cands = [k for k in sorted_k if s_val * 0.995 <= k <= s_val * 1.15 and strike_map[k]["call_gex"] > 0]
    if not call_cands:
        call_cands = [k for k in sorted_k if k >= s_val] or sorted_k
    call_wall = max(call_cands, key=lambda k: strike_map[k]["call_gex"])

    put_cands = [k for k in sorted_k if s_val * 0.85 <= k <= s_val * 1.005 and strike_map[k]["put_gex"] < 0]
    if not put_cands:
        put_cands = [k for k in sorted_k if k <= s_val] or sorted_k
    put_wall = min(put_cands, key=lambda k: strike_map[k]["put_gex"])
    if put_wall > call_wall:
        below_cw = [k for k in put_cands if k <= call_wall] or [k for k in sorted_k if k <= call_wall]
        if below_cw:
            put_wall = min(below_cw, key=lambda k: strike_map[k]["put_gex"])

    gamma_flip = s_val
    best_flip_dist = 1e9
    for i in range(len(sorted_k) - 1):
        k1, k2 = sorted_k[i], sorted_k[i + 1]
        g1, g2 = strike_map[k1]["net_gex_m"], strike_map[k2]["net_gex_m"]
        if g1 <= 0 <= g2 or g2 <= 0 <= g1:
            mid_k = 0.5 * (k1 + k2)
            if s_val * 0.85 <= mid_k <= s_val * 1.15 and abs(mid_k - s_val) < best_flip_dist:
                gamma_flip = round(mid_k, 2)
                best_flip_dist = abs(mid_k - s_val)

    lower_bound, upper_bound = s_val * 0.90, s_val * 1.10
    strike_ladder: List[Dict[str, Any]] = []
    for k in sorted_k:
        if lower_bound <= k <= upper_bound:
            row = strike_map[k]
            if (row["call_oi"] + row["put_oi"] + row["call_vol"] + row["put_vol"]) <= 0:
                continue
            c_oi = safe_int(row.get("call_oi"))
            p_oi = safe_int(row.get("put_oi"))
            c_vol = safe_int(row.get("call_vol"))
            p_vol = safe_int(row.get("put_vol"))
            strike_ladder.append({
                "strike": safe_float(k, 0.0, 2),
                "dist_from_spot_pct": safe_float(((k - s_val) / max(1e-6, s_val)) * 100.0, 0.0, 2),
                "call_gex_m": safe_float(row.get("call_gex"), 0.0, 3),
                "put_gex_m": safe_float(row.get("put_gex"), 0.0, 3),
                "net_gex_m": safe_float(safe_float(row.get("call_gex"), 0.0, 6) + safe_float(row.get("put_gex"), 0.0, 6), 0.0, 3),
                "call_vgex_m": safe_float(row.get("call_vgex"), 0.0, 3),
                "put_vgex_m": safe_float(row.get("put_vgex"), 0.0, 3),
                "net_vgex_m": safe_float(safe_float(row.get("call_vgex"), 0.0, 6) + safe_float(row.get("put_vgex"), 0.0, 6), 0.0, 3),
                "net_vanna_m": safe_float(row.get("vex_m"), 0.0, 3),
                "net_charm_m": safe_float(row.get("cex_m"), 0.0, 3),
                "call_oi": c_oi,
                "put_oi": p_oi,
                "total_oi": c_oi + p_oi,
                "call_vol": c_vol,
                "put_vol": p_vol,
                "total_vol": c_vol + p_vol,
                "vol_to_oi_ratio": safe_float((c_vol + p_vol) / max(1.0, float(c_oi + p_oi)), 0.0, 2),
            })

    active_k = [item["strike"] for item in strike_ladder] or sorted_k
    vg_call_cands = [k for k in active_k if k >= s_val * 0.995 and strike_map.get(k, {}).get("call_vgex", 0.0) > 0]
    vgex_call_wall = max(vg_call_cands, key=lambda k: strike_map[k]["call_vgex"]) if vg_call_cands else call_wall
    vg_put_cands = [k for k in active_k if k <= s_val * 1.005 and strike_map.get(k, {}).get("put_vgex", 0.0) < 0]
    vgex_put_wall = min(vg_put_cands, key=lambda k: strike_map[k]["put_vgex"]) if vg_put_cands else put_wall
    if vgex_put_wall > vgex_call_wall:
        vg_below = [k for k in vg_put_cands if k <= vgex_call_wall] or [k for k in active_k if k <= vgex_call_wall]
        if vg_below:
            vgex_put_wall = min(vg_below, key=lambda k: strike_map.get(k, {}).get("put_vgex", 0.0))

    vg_c_slot = strike_map.get(vgex_call_wall, {})
    vg_p_slot = strike_map.get(vgex_put_wall, {})
    up_repricing = (vgex_call_wall > call_wall) and (vg_c_slot.get("call_vol", 0.0) > 0.35 * max(1.0, vg_c_slot.get("call_oi", 0.0)))
    dn_repricing = (vgex_put_wall < put_wall) and (vg_p_slot.get("put_vol", 0.0) > 0.35 * max(1.0, vg_p_slot.get("put_oi", 0.0)))
    if up_repricing:
        oi_vs_vgex_status = "BREAKOUT_REPRICING_UP"
    elif dn_repricing:
        oi_vs_vgex_status = "BREAKDOWN_REPRICING_DOWN"
    else:
        oi_vs_vgex_status = "WALLS_CONFIRMED"

    # Skew (30D & 90D) + Breeden-Litzenberger on Next Monthly OPEX
    exp_list = sorted({str(e) for e in solved["expiration"].dropna().unique() if str(e)})
    exp_map = _resolve_expirations(exp_list, trade_date)
    skew_30d: Optional[float] = None
    atm_iv_30d: Optional[float] = None
    skew_90d: Optional[float] = None
    bl_out = {
        "available": False,
        "implied_mode_price": round(s_val, 2),
        "implied_range_1sigma": [round(s_val * 0.96, 2), round(s_val * 1.04, 2)],
        "tail_prob_down_5pct": 0.0,
        "tail_prob_up_5pct": 0.0,
    }

    if exp_map:
        exp30_s, _, _ = exp_map["exp_30d"]
        exp90_s, _, _ = exp_map["exp_90d"]
        opex_s, _, opex_dte = exp_map["next_monthly_opex"]

        skew_30d, atm_iv_30d = _extract_25d_skew_from_solved(solved[solved["expiration"] == exp30_s], s_val)
        skew_90d, _ = _extract_25d_skew_from_solved(solved[solved["expiration"] == exp90_s], s_val)

        opex_calls = solved[(solved["expiration"] == opex_s) & (solved["side"] == "call")].copy()
        if not opex_calls.empty:
            if "mid_calc" in opex_calls.columns:
                opex_calls["lastPrice"] = opex_calls["mid_calc"].fillna(opex_calls.get("lastPrice", 0.0))
            bl_out = _compute_breeden_litzenberger_density(
                calls=opex_calls,
                spot=s_val,
                T_years=max(1, opex_dte) / 365.0,
                r=r_dec,
            )

    adv_safe = float(adv_20d_usd_m) if (adv_20d_usd_m and adv_20d_usd_m > 0) else max(50.0, s_val * 1.0)
    gex_badge = classify_greek_strength("gex", total_gex_m, adv_safe, days_to_opex)
    vanna_badge = classify_greek_strength("vanna", total_vex_m, adv_safe, days_to_opex)
    charm_badge = classify_greek_strength("charm", total_cex_m, adv_safe, days_to_opex)

    bl_range = bl_out.get("implied_range_1sigma") or [round(s_val * 0.96, 2), round(s_val * 1.04, 2)]

    return {
        "available": True,
        "spot_price": round(s_val, 2),
        "net_gex_m": round(total_gex_m, 2),
        "gex_adv_pct": gex_badge["pct_of_adv"],
        "gex_strength": gex_badge["label"],
        "oi_call_wall": round(float(call_wall), 2),
        "oi_put_wall": round(float(put_wall), 2),
        "gamma_flip": round(float(gamma_flip), 2),
        "vgex_call_wall": round(float(vgex_call_wall), 2),
        "vgex_put_wall": round(float(vgex_put_wall), 2),
        "oi_vs_vgex_status": oi_vs_vgex_status,
        "total_vgex_m": round(total_vgex_m, 2),
        "net_vanna_m": round(total_vex_m, 2),
        "vanna_adv_pct": vanna_badge["pct_of_adv"],
        "vanna_strength": vanna_badge["label"],
        "net_charm_m": round(total_cex_m, 2),
        "charm_adv_pct": charm_badge["pct_of_adv"],
        "charm_strength": charm_badge["label"],
        "zero_dte_vol_share": zero_dte_vol_share,
        "pc_vol_ratio": pc_vol_ratio,
        "put_call_oi_ratio": put_call_oi_ratio,
        "atm_iv_30d": atm_iv_30d,
        "skew_25d_30d": skew_30d,
        "skew_25d_90d": skew_90d,
        "bl_opex_mode": bl_out.get("implied_mode_price") if bl_out.get("available") else None,
        "bl_range_1s_low": bl_range[0] if bl_out.get("available") else None,
        "bl_range_1s_high": bl_range[1] if bl_out.get("available") else None,
        "bl_tail_down_5pct": bl_out.get("tail_prob_down_5pct") if bl_out.get("available") else None,
        "bl_tail_up_5pct": bl_out.get("tail_prob_up_5pct") if bl_out.get("available") else None,
        "strike_ladder": strike_ladder,
        "compressed_ladder_zlib": compress_strike_ladder(strike_ladder),
    }
