import logging
import math
from datetime import datetime, date, timedelta
from typing import Dict, Any, List, Optional, Tuple, Union
import numpy as np
import pandas as pd

try:
    from app.quant_engine.hedgeye_quad_matrix import (
        HEDGEYE_EMPIRICAL_BACKTEST,
        HEDGEYE_PORTFOLIO_MODELS,
    )
except ImportError:
    from backend.app.quant_engine.hedgeye_quad_matrix import (
        HEDGEYE_EMPIRICAL_BACKTEST,
        HEDGEYE_PORTFOLIO_MODELS,
    )

logger = logging.getLogger(__name__)


def _sanitize_floats(obj: Any) -> Any:
    if isinstance(obj, float):
        if np.isnan(obj) or np.isinf(obj):
            return 0.0
        return obj
    elif isinstance(obj, dict):
        return {k: _sanitize_floats(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [_sanitize_floats(v) for v in obj]
    return obj


# ==============================================================================
# 1. 42 MACRO VOLATILITY-ADJUSTED MOMENTUM SIGNAL (VAMS)
# ==============================================================================

def compute_vams(
    df_ohlcv: Union[pd.DataFrame, Dict[str, Any], List[float]]
) -> Dict[str, Any]:
    """Computes 42 Macro's Volatility-Adjusted Momentum Signal (VAMS_t).
    
    Formula:
      - Exponential Moving Averages: 10D, 21D, and 63D EMAs.
      - Composite raw momentum: (EMA_10 - EMA_21) + 1.5 * (EMA_21 - EMA_63)
      - Volatility normalization: 21D annualized realized volatility (RV_21d)
      - Volatility-of-Volatility penalty: penalizes score when vol is expanding aggressively.
      - Output discrete state: +1 (Bullish Trend), 0 (Neutral), or -1 (Bearish Trend).
    """
    if isinstance(df_ohlcv, pd.DataFrame):
        if "close" in df_ohlcv.columns:
            close = df_ohlcv["close"].astype(float)
        elif "Close" in df_ohlcv.columns:
            close = df_ohlcv["Close"].astype(float)
        else:
            close = df_ohlcv.iloc[:, 0].astype(float)
    elif isinstance(df_ohlcv, list):
        close = pd.Series(df_ohlcv, dtype=float)
    elif isinstance(df_ohlcv, dict):
        # Dictionary of prices or ticker metrics: insufficient history for multi-EMA composite
        c_val = df_ohlcv.get("close", df_ohlcv.get("Close", 100.0))
        rv_val = df_ohlcv.get("rv_21d", 14.5)
        return {
            "vams_score": 0.0,
            "vams_state": 0,
            "vams_label": "INSUFFICIENT_HISTORY",
            "rv_21d": rv_val,
            "vol_of_vol_penalty": 1.0,
            "ema_10": round(c_val, 2),
            "ema_21": round(c_val, 2),
            "ema_63": round(c_val, 2),
            "last_price": round(c_val, 2),
        }
    else:
        raise ValueError("Invalid format for df_ohlcv")

    if len(close) < 63:
        # Return explicit neutral/insufficient history instead of synthetic upward drift
        p_last = float(close.iloc[-1]) if not close.empty else 0.0
        return {
            "vams_score": 0.0,
            "vams_state": 0,
            "vams_label": "INSUFFICIENT_HISTORY",
            "rv_21d": 0.0,
            "vol_of_vol_penalty": 1.0,
            "ema_10": round(p_last, 2),
            "ema_21": round(p_last, 2),
            "ema_63": round(p_last, 2),
            "last_price": round(p_last, 2),
        }

    # 1. EMAs: 10D, 21D, 63D
    ema_10 = close.ewm(span=10, adjust=False).mean()
    ema_21 = close.ewm(span=21, adjust=False).mean()
    ema_63 = close.ewm(span=63, adjust=False).mean()

    # 2. 21D Realized Volatility (Annualized in %)
    log_ret = np.log(close / close.shift(1))
    rolling_rv = log_ret.rolling(21, min_periods=10).std() * np.sqrt(252) * 100.0
    current_rv = float(rolling_rv.iloc[-1]) if pd.notnull(rolling_rv.iloc[-1]) else 15.0
    current_rv = max(current_rv, 4.0) # Floor at 4% RV

    # 3. Volatility-of-Volatility penalty (VoV breakout)
    rolling_vov = rolling_rv.rolling(21, min_periods=10).std() / (rolling_rv.rolling(21, min_periods=10).mean() + 1e-5)
    current_vov = float(rolling_vov.iloc[-1]) if pd.notnull(rolling_vov.iloc[-1]) else 0.25
    # When vol-of-vol breaks out above 0.35, momentum is penalized for instability
    vov_penalty = 1.0 + max(0.0, (current_vov - 0.30) * 2.5)

    # 4. Multi-horizon momentum numerator in percentage terms
    p_last = float(close.iloc[-1])
    e10_last = float(ema_10.iloc[-1])
    e21_last = float(ema_21.iloc[-1])
    e63_last = float(ema_63.iloc[-1])

    mom_fast = ((p_last - e10_last) / e10_last) * 100.0
    mom_med = ((e10_last - e21_last) / e21_last) * 100.0
    mom_slow = ((e21_last - e63_last) / e63_last) * 100.0

    raw_momentum_composite = (1.0 * mom_fast) + (1.5 * mom_med) + (2.0 * mom_slow)

    # 5. Volatility-Adjusted Momentum Score (VAMS)
    # Scaled by 21D RV and dampened by VoV penalty
    vams_raw = (raw_momentum_composite / (current_rv / np.sqrt(252))) / vov_penalty
    vams_score = round(float(vams_raw), 2)

    # 6. Discrete State: +1 (Bullish), 0 (Neutral), -1 (Bearish)
    if vams_score >= 1.0 and p_last >= e63_last:
        vams_state = 1
        vams_label = "BULLISH_TREND"
    elif vams_score <= -1.0 and p_last < e63_last:
        vams_state = -1
        vams_label = "BEARISH_TREND"
    else:
        vams_state = 0
        vams_label = "NEUTRAL"

    return {
        "vams_score": vams_score,
        "vams_state": vams_state,
        "vams_label": vams_label,
        "rv_21d": round(current_rv, 2),
        "vol_of_vol_penalty": round(vov_penalty, 2),
        "ema_10": round(e10_last, 2),
        "ema_21": round(e21_last, 2),
        "ema_63": round(e63_last, 2),
        "last_price": round(p_last, 2),
    }


# ==============================================================================
# 2. HEDGEYE RISK RANGES, HURST EXPONENT & KSPY OPTION OVERLAY
# ==============================================================================

def compute_hurst_exponent(series: pd.Series, max_lag: int = 20) -> float:
    """Computes an unbiased persistence indicator in [0.25, 0.75] via log-price Lo-MacKinlay Variance-Ratio VR(q).

    H > 0.55: Persistent / Trending (VR > 1)
    H < 0.45: Anti-persistent / Mean-reverting (VR < 1)
    0.45 <= H <= 0.55: Random Walk / Brownian Motion (VR ~ 1)
    """
    vals = series.dropna().values.astype(float)
    vals = vals[np.isfinite(vals) & (vals > 0)]
    if len(vals) < 30:
        return 0.50

    log_p = np.log(vals)
    r1 = np.diff(log_p)
    n = len(r1)
    mu = float(np.mean(r1))
    var1 = float(np.var(r1, ddof=1))
    if var1 <= 1e-12:
        return 0.50

    qs = [q for q in (2, 4, 8, 16) if q <= min(max_lag, n // 3)]
    if not qs:
        qs = [2]

    h_vals: List[float] = []
    for q in qs:
        rq = log_p[q:] - log_p[:-q]
        m = q * (n - q + 1) * (1.0 - q / float(n))
        var_q = float(np.sum((rq - q * mu) ** 2)) / m if m > 0 else var1 * q
        vr_q = max(var_q / var1, 1e-6)
        h_q = 0.5 + math.log(vr_q) / (2.0 * math.log(q))
        h_vals.append(h_q)

    return round(float(np.clip(np.mean(h_vals), 0.25, 0.75)), 2)


def compute_hedgeye_risk_ranges(
    df_ohlcv: pd.DataFrame,
    ticker: str = "SPY"
) -> Dict[str, Any]:
    """Computes Hedgeye Volume-Weighted Fractal Pivots (TRADE 15D, TREND 63D, TAIL 504D),
    Hurst Exponent H_t, Vol-of-Vol multiplier kappa_t, asymmetric Daily Risk Range [Low, High],
    range position bucket, and KSPY Dynamic Option Overlay Regime.
    """
    if df_ohlcv.empty:
        raise ValueError("Empty OHLCV data passed to compute_hedgeye_risk_ranges")

    df = df_ohlcv.copy()
    df.columns = [c.lower() for c in df.columns]

    close = df["close"].astype(float)
    volume = df["volume"].astype(float) if "volume" in df.columns else pd.Series(1e6, index=df.index)
    high = df["high"].astype(float) if "high" in df.columns else close * 1.01
    low = df["low"].astype(float) if "low" in df.columns else close * 0.99

    p_last = float(close.iloc[-1])

    # 1. Volume-Weighted Fractal Pivots (VWAP equivalents over trade, trend, tail windows)
    # Trade Pivot (15D)
    trade_w = min(15, len(df))
    pv_trade = (close.tail(trade_w) * volume.tail(trade_w)).sum() / volume.tail(trade_w).sum()

    # Trend Pivot (63D)
    trend_w = min(63, len(df))
    pv_trend = (close.tail(trend_w) * volume.tail(trend_w)).sum() / volume.tail(trend_w).sum()

    # Tail Pivot (504D or maximum history)
    tail_w = min(504, len(df))
    pv_tail = (close.tail(tail_w) * volume.tail(tail_w)).sum() / volume.tail(tail_w).sum()

    # 2. Hurst Exponent H_t
    hurst_h = compute_hurst_exponent(close.tail(126))
    if hurst_h > 0.55:
        hurst_regime = "TRENDING_PERSISTENT"
    elif hurst_h < 0.45:
        hurst_regime = "MEAN_REVERTING"
    else:
        hurst_regime = "RANDOM_WALK"

    # 3. Realized Volatility & Vol-of-Vol Multiplier kappa_t
    log_ret = np.log(close / close.shift(1))
    rv_21 = log_ret.rolling(21, min_periods=10).std() * np.sqrt(252) * 100.0
    current_rv = float(rv_21.iloc[-1]) if pd.notnull(rv_21.iloc[-1]) else 16.0
    vov_21 = rv_21.rolling(21, min_periods=10).std() / (rv_21.rolling(21, min_periods=10).mean() + 1e-5)
    current_vov = float(vov_21.iloc[-1]) if pd.notnull(vov_21.iloc[-1]) else 0.25

    # Vol-of-Vol multiplier kappa expands the risk band during high uncertainty
    kappa_t = 1.0 + max(0.0, (current_vov - 0.25) * 1.8)

    # 4. Asymmetric Daily Risk Range [Low, High]
    # Trade dispersion over short-term holding window (~10 trading days)
    # Asymmetric: downside volatility weighted higher if negative skewness
    recent_skew = float(log_ret.tail(21).skew()) if len(log_ret) >= 21 and pd.notnull(log_ret.tail(21).skew()) else -0.4
    downside_mult = 1.0 + max(0.0, -0.15 * recent_skew)
    upside_mult = 1.0 + max(0.0, 0.10 * recent_skew)

    daily_vol_pct = (current_rv / np.sqrt(252)) / 100.0
    half_width_pct = daily_vol_pct * np.sqrt(10) * kappa_t

    range_low = round(p_last * (1.0 - half_width_pct * downside_mult), 2)
    range_high = round(p_last * (1.0 + half_width_pct * upside_mult), 2)
    range_width = range_high - range_low

    # 5. Position Bucket within the Risk Range
    if range_width > 0:
        pos_ratio = (p_last - range_low) / range_width
    else:
        pos_ratio = 0.5

    if pos_ratio < 0.0:
        range_bucket = "BELOW_RANGE (EXTREME OVERSOLD)"
    elif pos_ratio <= 0.20:
        range_bucket = "BOTTOM_20_PCT (BUYING ZONE)"
    elif pos_ratio <= 0.80:
        range_bucket = "MID_RANGE (NEUTRAL TRADING)"
    elif pos_ratio <= 1.0:
        range_bucket = "TOP_20_PCT (TAKE PROFITS / TRIM)"
    else:
        range_bucket = "ABOVE_RANGE (EXTREME OVERBOUGHT)"

    # 6. KSPY Dynamic Option Overlay Regime
    # For index hedging / dynamic overlay
    trend_state = "BULLISH" if p_last >= pv_trend else "BEARISH"

    if pos_ratio >= 0.80 and trend_state == "BULLISH":
        overlay_regime = "PUT_SPREAD_COLLAR"
        overlay_description = "Near top of Risk Range in Bullish Trend: Sell OTM Call to finance 1x2 OTM Put Spread (zero-cost downside protection while taking profits)."
    elif pos_ratio > 1.0 and trend_state == "BULLISH":
        overlay_regime = "UNCAPPED_UPSIDE_LONG_PUT"
        overlay_description = "Breakout above top of Risk Range in strong momentum: Leave upside uncapped; purchase standalone OTM protective put on volatility dip."
    elif trend_state == "BEARISH" or pos_ratio < 0.20:
        overlay_regime = "UNCAPPED_SHORT_CALL_LONG_PUT"
        overlay_description = "Trend breakdown or bottom of range vulnerability: Execute systematic delta-negative hedge (short call / long put) to defend portfolio capital."
    else:
        overlay_regime = "BALANCED_COLLAR"
        overlay_description = "Mid-range dynamic overlay: standard systematic risk management."

    return {
        "ticker": ticker,
        "last_price": p_last,
        "trade_pivot_15d": round(float(pv_trade), 2),
        "trend_pivot_63d": round(float(pv_trend), 2),
        "tail_pivot_504d": round(float(pv_tail), 2),
        "trend_state": trend_state,
        "risk_range_low": range_low,
        "risk_range_high": range_high,
        "range_spread_pct": round((range_width / p_last) * 100.0, 2),
        "range_position_ratio": round(float(pos_ratio), 2),
        "range_bucket": range_bucket,
        "hurst_exponent": hurst_h,
        "hurst_regime": hurst_regime,
        "kappa_vol_of_vol_mult": round(kappa_t, 2),
        "kspy_overlay_regime": overlay_regime,
        "kspy_overlay_description": overlay_description,
    }


# ==============================================================================
# 3. 42-MARKET GRID REGIME ENGINE
# ==============================================================================

# 42 Global Markets factor loading weights against 4 macro regimes:
# Columns: [Goldilocks, Reflation, Inflation, Deflation]
FACTOR_LOADING_42_MARKETS: Dict[str, List[float]] = {
    # US Equities
    "SPY": [0.45, 0.40, -0.30, -0.55],
    "QQQ": [0.70, 0.25, -0.45, -0.50],
    "IWM": [0.30, 0.65, -0.20, -0.75],
    "DIA": [0.35, 0.45, -0.15, -0.65],
    # Fixed Income
    "TLT": [-0.20, -0.55, -0.75, 0.90],
    "IEF": [-0.10, -0.40, -0.60, 0.80],
    "SHY": [0.05, -0.10, -0.25, 0.35],
    "HYG": [0.40, 0.50, -0.35, -0.70],
    "LQD": [0.25, 0.20, -0.50, 0.25],
    "BND": [0.05, -0.25, -0.55, 0.65],
    # Commodities & Energy
    "GLD": [0.15, 0.35, 0.65, 0.20],
    "SLV": [0.20, 0.55, 0.60, -0.35],
    "USO": [-0.30, 0.80, 0.85, -0.85],
    "UNG": [-0.25, 0.60, 0.70, -0.70],
    "CPER": [0.35, 0.75, 0.50, -0.75],
    "DBA": [-0.15, 0.50, 0.75, -0.60],
    # Currencies & Volatility
    "UUP": [-0.10, -0.35, 0.45, 0.30],
    "FXE": [0.15, 0.30, -0.35, -0.20],
    "FXY": [-0.30, -0.40, -0.45, 0.50],
    "VIXY": [-0.60, -0.50, 0.40, 0.75],
    # Sectors
    "XLK": [0.75, 0.25, -0.40, -0.60],
    "XLE": [-0.30, 0.85, 0.85, -0.80],
    "XLF": [0.30, 0.65, 0.10, -0.70],
    "XLV": [0.40, -0.10, -0.15, 0.15],
    "XLI": [0.40, 0.60, -0.10, -0.70],
    "XLP": [0.20, -0.20, 0.10, 0.40],
    "XLU": [0.15, -0.35, -0.25, 0.70],
    "XLY": [0.65, 0.30, -0.40, -0.55],
    "XLC": [0.65, 0.25, -0.35, -0.50],
    "XLB": [0.30, 0.75, 0.40, -0.75],
    "VNQ": [0.35, 0.15, -0.55, 0.10],
    # Country ETFs
    "EEM": [0.35, 0.65, 0.15, -0.70],
    "EFA": [0.35, 0.45, -0.15, -0.55],
    "FXI": [0.40, 0.50, 0.10, -0.60],
    "EWJ": [0.45, 0.35, -0.20, -0.50],
    "EWG": [0.30, 0.45, -0.15, -0.60],
    "EWU": [0.25, 0.45, 0.10, -0.55],
    "EWZ": [0.20, 0.75, 0.45, -0.75],
    "INDA": [0.55, 0.45, -0.10, -0.60],
    "EWY": [0.50, 0.55, -0.20, -0.65],
    "EWT": [0.65, 0.40, -0.25, -0.60],
}


def compute_42_market_grid_regime(
    vams_dict: Dict[str, int]
) -> Dict[str, Any]:
    """Scores 42 global markets against factor loading matrix W_{42x4} to compute
    raw scores, percentage shares for Goldilocks, Reflation, Inflation, and Deflation,
    and identifies the top-down regime & RORO transition risk.
    """
    regimes = ["GOLDILOCKS", "REFLATION", "INFLATION", "DEFLATION"]
    raw_scores = [0.0, 0.0, 0.0, 0.0]

    matched_tickers = 0
    for ticker, loadings in FACTOR_LOADING_42_MARKETS.items():
        # Get VAMS state (+1, 0, -1), default to +1 for risk-on baseline
        v_state = vams_dict.get(ticker, 1 if ticker in ["SPY", "QQQ", "GLD"] else 0)
        for r_idx in range(4):
            raw_scores[r_idx] += v_state * loadings[r_idx]
        matched_tickers += 1

    # Shift scores positive via soft-max to produce clean probability shares
    exp_scores = np.exp(np.array(raw_scores) / 5.0)
    prob_shares = exp_scores / exp_scores.sum()

    shares_dict = {
        "goldilocks_pct": round(float(prob_shares[0]) * 100.0, 1),
        "reflation_pct": round(float(prob_shares[1]) * 100.0, 1),
        "inflation_pct": round(float(prob_shares[2]) * 100.0, 1),
        "deflation_pct": round(float(prob_shares[3]) * 100.0, 1),
    }

    # Prevailing Regime: highest score
    top_idx = int(np.argmax(raw_scores))
    prevailing_regime = regimes[top_idx]

    # RORO (Risk-On / Risk-Off) Transition Risk: Shannon entropy of the 4 shares
    # High entropy = high confusion / imminent regime flip
    entropy = -np.sum(prob_shares * np.log(prob_shares + 1e-6))
    max_entropy = np.log(4.0)
    roro_dispersion_pct = round(float(entropy / max_entropy) * 100.0, 1)

    if roro_dispersion_pct > 85.0:
        roro_status = "ELEVATED_TRANSITION_RISK"
        roro_desc = "Factor loadings dispersed across conflicting regimes. High risk of violent RORO regime transition."
    elif roro_dispersion_pct < 60.0:
        roro_status = "HIGH_CONVICTION_REGIME"
        roro_desc = f"Strong consensus loading in {prevailing_regime}. Clear macro trend alignment."
    else:
        roro_status = "NORMAL_REGIME_CLUSTERING"
        roro_desc = "Standard factor clustering with moderate transition buffer."

    return {
        "prevailing_regime": prevailing_regime,
        "raw_scores": {
            "goldilocks": round(raw_scores[0], 2),
            "reflation": round(raw_scores[1], 2),
            "inflation": round(raw_scores[2], 2),
            "deflation": round(raw_scores[3], 2),
        },
        "regime_percentage_shares": shares_dict,
        "roro_transition_risk_pct": roro_dispersion_pct,
        "roro_status": roro_status,
        "roro_description": roro_desc,
        "markets_analyzed_count": matched_tickers,
    }


# ==============================================================================
# 4. KISS & DR. MO 70-FACTOR PORTFOLIO ENGINE
# ==============================================================================

def compute_kiss_and_dr_mo_portfolios(
    grid_regime: str,
    vams_dict: Dict[str, int],
    spy_rv_21d: float = 14.2
) -> Dict[str, Any]:
    """KISS Model:
      Max weights: 60% SPY / 30% GLD / 10% IBIT.
      Scaled top-down by 10% volatility targeting and bottom-up by VAMS (100%, 50%, 0%).
      Remainder allocated to USFR / TBIL cash.
      
    Dr. Mo 70-Factor Model:
      Outputs MAX LONG (+100%), HALF LONG (+50%), FLAT (0%), HALF SHORT (-50%),
      or MAX SHORT (-100%) across institutional sectors, styles, and country ETFs.
    """
    # ----------------------------------------------------
    # A. KISS PORTFOLIO
    # ----------------------------------------------------
    # Top-Down Vol Target Scale Factor: Target = 10.0% annualized vol
    vol_target = 10.0
    top_down_vol_scale = min(1.0, vol_target / max(spy_rv_21d, 5.0))

    # Bottom-Up VAMS Multipliers
    # +1 -> 1.0, 0 -> 0.5, -1 -> 0.0
    def vams_mult(ticker: str) -> float:
        st = vams_dict.get(ticker, 1)
        if st > 0:
            return 1.0
        elif st == 0:
            return 0.5
        else:
            return 0.0

    mult_spy = vams_mult("SPY")
    mult_gld = vams_mult("GLD")
    mult_ibit = vams_mult("IBIT")

    alloc_spy = round(60.0 * top_down_vol_scale * mult_spy, 1)
    alloc_gld = round(30.0 * top_down_vol_scale * mult_gld, 1)
    alloc_ibit = round(10.0 * top_down_vol_scale * mult_ibit, 1)

    alloc_cash = round(100.0 - (alloc_spy + alloc_gld + alloc_ibit), 1)

    kiss_portfolio = {
        "spy_equities_pct": alloc_spy,
        "gld_gold_pct": alloc_gld,
        "ibit_bitcoin_pct": alloc_ibit,
        "usfr_tbil_cash_pct": alloc_cash,
        "top_down_vol_scale_factor": round(top_down_vol_scale, 2),
        "target_vol_pct": vol_target,
        "realized_spy_vol_pct": spy_rv_21d,
    }

    # ----------------------------------------------------
    # B. DR. MO 70-FACTOR MODEL
    # ----------------------------------------------------
    # Evaluates 70 Factors across: US Sectors, Industry Subsectors, Styles/Factors, Countries, Fixed Income, Commodities & FX
    sectors = ["XLK", "XLE", "XLF", "XLV", "XLI", "XLP", "XLU", "XLY", "XLC", "XLB", "VNQ"]  # 11 SPDR Sectors
    subsectors = ["XBI", "XHB", "XRT", "SMH", "KRE", "KBE", "ITB", "IYT"]                      # 8 Industry Subsectors
    styles = ["IWD", "IWF", "MTUM", "QUAL", "USMV", "VLUE", "SIZE", "RSP", "COWZ", "MOAT", "VUG", "VTV", "IWM", "IWN", "IWO"] # 15 Style/Factor ETFs
    countries = ["EWJ", "EWG", "EWU", "EWC", "EWA", "EPOL", "ARGT", "EWZ", "INDA", "FXI", "EWT", "EWY", "EWW", "EWL", "EEM", "EFA", "VGK"] # 17 Country/Regional ETFs
    fixed_income = ["TLT", "IEF", "SHY", "HYG", "LQD", "BND", "AGG", "TIP", "MBB", "EMB"]   # 10 Rates & Credit
    commodities_fx = ["GLD", "SLV", "USO", "UNG", "CPER", "DBA", "UUP", "FXE", "FXY"]         # 9 Commodities & FX

    all_70 = sectors + subsectors + styles + countries + fixed_income + commodities_fx  # Exactly 70 institutional factors

    dr_mo_signals: List[Dict[str, Any]] = []

    for sym in all_70:
        v_st = vams_dict.get(sym, 1 if sym in ["XLK", "GLD", "SPY"] else 0)
        trade = compute_dr_mo_proper_trade(v_st, sym, grid_regime)

        dr_mo_signals.append({
            "ticker": sym,
            "vams_state": v_st,
            "signal": trade["recommendation"],
            "target_exposure_pct": trade["size_multiplier"] * 100.0,
            "empirical_expected_value": trade["empirical_expected_value"],
            "empirical_win_rate": trade["empirical_win_rate"],
        })

    return {
        "kiss_model": kiss_portfolio,
        "dr_mo_factors_count": len(dr_mo_signals),
        "dr_mo_model_signals": dr_mo_signals,
    }


# ==============================================================================
# 5. POD 1-2-3 & FCTE QUALITY SCREEN ENGINE
# ==============================================================================

# Representative S&P 500 institutional universe for Pod 1-2-3 and FCTE screening
SP500_UNIVERSE_BASELINE = [
    {"ticker": "NVDA", "name": "NVIDIA", "sector": "Technology", "benchmark_weight": 6.8, "rev_accel": 12.5, "op_margin_accel": 8.2, "fcf_sales": 44.5, "roic": 62.0, "sh_yield": 0.8, "pe_fwd": 32.0},
    {"ticker": "AAPL", "name": "Apple", "sector": "Technology", "benchmark_weight": 6.9, "rev_accel": 3.8, "op_margin_accel": 2.1, "fcf_sales": 28.0, "roic": 54.0, "sh_yield": 3.8, "pe_fwd": 28.5},
    {"ticker": "MSFT", "name": "Microsoft", "sector": "Technology", "benchmark_weight": 6.4, "rev_accel": 4.5, "op_margin_accel": 3.4, "fcf_sales": 32.5, "roic": 31.0, "sh_yield": 1.9, "pe_fwd": 30.2},
    {"ticker": "AMZN", "name": "Amazon", "sector": "Consumer Discretionary", "benchmark_weight": 3.8, "rev_accel": 5.2, "op_margin_accel": 6.8, "fcf_sales": 12.0, "roic": 19.5, "sh_yield": 0.2, "pe_fwd": 34.0},
    {"ticker": "META", "name": "Meta Platforms", "sector": "Communication", "benchmark_weight": 2.6, "rev_accel": 8.4, "op_margin_accel": 7.5, "fcf_sales": 36.0, "roic": 34.0, "sh_yield": 2.8, "pe_fwd": 24.5},
    {"ticker": "GOOGL", "name": "Alphabet", "sector": "Communication", "benchmark_weight": 3.9, "rev_accel": 4.1, "op_margin_accel": 3.2, "fcf_sales": 27.5, "roic": 28.0, "sh_yield": 3.2, "pe_fwd": 20.8},
    {"ticker": "LLY", "name": "Eli Lilly", "sector": "Healthcare", "benchmark_weight": 1.6, "rev_accel": 14.2, "op_margin_accel": 9.5, "fcf_sales": 22.0, "roic": 26.5, "sh_yield": 1.1, "pe_fwd": 36.0},
    {"ticker": "JPM", "name": "JPMorgan Chase", "sector": "Financials", "benchmark_weight": 1.4, "rev_accel": 2.8, "op_margin_accel": 1.8, "fcf_sales": 18.0, "roic": 17.5, "sh_yield": 4.2, "pe_fwd": 12.8},
    {"ticker": "AVGO", "name": "Broadcom", "sector": "Technology", "benchmark_weight": 1.8, "rev_accel": 11.2, "op_margin_accel": 6.4, "fcf_sales": 38.0, "roic": 24.0, "sh_yield": 2.5, "pe_fwd": 26.0},
    {"ticker": "XOM", "name": "Exxon Mobil", "sector": "Energy", "benchmark_weight": 1.1, "rev_accel": -1.5, "op_margin_accel": -2.2, "fcf_sales": 14.5, "roic": 16.0, "sh_yield": 6.5, "pe_fwd": 13.5},
    {"ticker": "COST", "name": "Costco", "sector": "Consumer Staples", "benchmark_weight": 0.9, "rev_accel": 3.2, "op_margin_accel": 1.2, "fcf_sales": 4.5, "roic": 22.0, "sh_yield": 1.4, "pe_fwd": 46.0},
    {"ticker": "TSLA", "name": "Tesla", "sector": "Consumer Discretionary", "benchmark_weight": 1.5, "rev_accel": -2.8, "op_margin_accel": -4.5, "fcf_sales": 6.0, "roic": 11.0, "sh_yield": 0.0, "pe_fwd": 75.0},
    {"ticker": "UNH", "name": "UnitedHealth", "sector": "Healthcare", "benchmark_weight": 1.2, "rev_accel": 2.1, "op_margin_accel": -0.8, "fcf_sales": 8.5, "roic": 15.0, "sh_yield": 2.1, "pe_fwd": 18.5},
    {"ticker": "HD", "name": "Home Depot", "sector": "Consumer Discretionary", "benchmark_weight": 0.8, "rev_accel": 1.1, "op_margin_accel": 0.5, "fcf_sales": 11.0, "roic": 38.0, "sh_yield": 3.1, "pe_fwd": 24.0},
    {"ticker": "PG", "name": "Procter & Gamble", "sector": "Consumer Staples", "benchmark_weight": 0.8, "rev_accel": 1.4, "op_margin_accel": 1.1, "fcf_sales": 16.0, "roic": 20.0, "sh_yield": 3.9, "pe_fwd": 24.5},
]


def compute_pod_123_and_fcte_quality_screen(
    fundamentals_df: Optional[pd.DataFrame] = None,
    ohlcv_df: Optional[pd.DataFrame] = None
) -> Dict[str, Any]:
    """Scores equities against:
      - Pod 1: YoY Revenue Growth Acceleration (d^2Rev/dt^2 > 0)
      - Pod 2: Operating Margin & FCF Margin Acceleration (FCF/Sales > 15%)
      - Pod 3: ROIC > 15% & Shareholder Yield (Buyback + Dividend)
      - 3Fourteen FCTE Quality + Momentum Score
      - Sam Rahman's +/-300 bps active benchmark weight guardrails
    """
    if isinstance(fundamentals_df, pd.DataFrame) and not fundamentals_df.empty:
        candidates = []
        for _, row in fundamentals_df.iterrows():
            candidates.append({
                "ticker": str(row.get("ticker", row.get("symbol", "N/A"))),
                "name": str(row.get("name", row.get("company_name", row.get("ticker", "N/A")))),
                "sector": str(row.get("sector", "General")),
                "benchmark_weight": float(row.get("benchmark_weight", 1.0)),
                "rev_accel": float(row.get("rev_accel", row.get("revenue_growth_yoy", 2.0))),
                "op_margin_accel": float(row.get("op_margin_accel", row.get("operating_margin", 1.5))),
                "fcf_sales": float(row.get("fcf_sales", row.get("fcf_margin", 12.0))),
                "roic": float(row.get("roic", 15.0)),
                "sh_yield": float(row.get("sh_yield", row.get("shareholder_yield", 2.0))),
                "pe_fwd": float(row.get("pe_fwd", 20.0)),
            })
    elif isinstance(fundamentals_df, list) and len(fundamentals_df) > 0:
        candidates = fundamentals_df
    else:
        candidates = SP500_UNIVERSE_BASELINE

    # Extract 63D momentum if ohlcv_df supplied or fetch live
    mom_63d_map: Dict[str, float] = {}
    if isinstance(ohlcv_df, pd.DataFrame) and not ohlcv_df.empty:
        try:
            if "ticker" in ohlcv_df.columns and ("close" in ohlcv_df.columns or "Close" in ohlcv_df.columns):
                c_col = "close" if "close" in ohlcv_df.columns else "Close"
                for sym, grp in ohlcv_df.groupby("ticker"):
                    if len(grp) >= 20:
                        m_ret = (grp[c_col].iloc[-1] / grp[c_col].iloc[0] - 1.0) * 100.0
                        mom_63d_map[str(sym)] = m_ret
        except Exception:
            pass
    elif ohlcv_df is None:
        try:
            try:
                from backend.app.config import fetch_ohlcv_Slot_with_failover
            except ImportError:
                from app.config import fetch_ohlcv_Slot_with_failover
            tks = [s.get("ticker") for s in candidates if s.get("ticker")]
            if tks and fetch_ohlcv_Slot_with_failover is not None:
                c_df, _ = fetch_ohlcv_Slot_with_failover(tks, period="3mo")
                for tk in tks:
                    if tk in c_df.columns:
                        s_c = c_df[tk].dropna()
                        if len(s_c) >= 20:
                            mom_63d_map[tk] = float((s_c.iloc[-1] / s_c.iloc[0] - 1.0) * 100.0)
        except Exception as e:
            logger.debug(f"Failed to fetch live momentum in signals.py: {e}")

    results = []

    for stock in candidates:
        sym = stock.get("ticker", "")
        # Pod 1: Revenue Acceleration (0 to 10 points)
        pod_1_score = min(10.0, max(0.0, 5.0 + stock.get("rev_accel", 0.0) * 0.5))

        # Pod 2: Operating Margin & FCF conversion (0 to 10 points)
        fcf_bonus = 2.0 if stock.get("fcf_sales", 0.0) > 15.0 else 0.0
        pod_2_score = min(10.0, max(0.0, 4.0 + stock.get("op_margin_accel", 0.0) * 0.6 + fcf_bonus))

        # Pod 3: ROIC & Shareholder Yield (0 to 10 points)
        roic_pts = min(6.0, stock.get("roic", 0.0) * 0.15)
        sh_pts = min(4.0, stock.get("sh_yield", 0.0) * 0.8)
        pod_3_score = min(10.0, roic_pts + sh_pts)

        # Momentum score (0 to 10 points)
        if sym in mom_63d_map:
            mom_score = min(10.0, max(0.0, 5.0 + mom_63d_map[sym] * 0.25))
            fcte_score = round((pod_1_score * 2.5) + (pod_2_score * 2.5) + (pod_3_score * 2.5) + (mom_score * 2.5), 1)
        else:
            # 3Fourteen FCTE Quality composite when standalone
            fcte_score = round((pod_1_score * 3.5) + (pod_2_score * 3.5) + (pod_3_score * 3.0), 1)

        # Sam Rahman +/- 300 bps Active Weight Guardrail
        # Optimal active tilt: between -3.00% and +3.00%
        active_tilt_bps = round((fcte_score - 50.0) * 6.0, 0)
        # Cap at +/- 300 bps guardrail
        active_tilt_bps = max(-300.0, min(300.0, active_tilt_bps))
        target_portfolio_weight = round(max(0.0, stock["benchmark_weight"] + (active_tilt_bps / 100.0)), 2)

        # Classification
        if fcte_score >= 75.0:
            tier = "POD_123_CONVICTION_LONG"
        elif fcte_score <= 45.0:
            tier = "POD_123_UNDERWEIGHT_CANDIDATE"
        else:
            tier = "CORE_NEUTRAL"

        results.append({
            "ticker": stock["ticker"],
            "name": stock["name"],
            "sector": stock["sector"],
            "fcte_composite_score": fcte_score,
            "pod_1_rev_accel_score": round(pod_1_score, 1),
            "pod_2_margin_fcf_score": round(pod_2_score, 1),
            "pod_3_roic_sh_yield_score": round(pod_3_score, 1),
            "benchmark_weight_pct": stock["benchmark_weight"],
            "active_tilt_bps": active_tilt_bps,
            "target_portfolio_weight_pct": target_portfolio_weight,
            "conviction_tier": tier,
        })

    # Sort descending by FCTE Composite Score
    results.sort(key=lambda s: s["fcte_composite_score"], reverse=True)

    top_longs = [s for s in results if s["conviction_tier"] == "POD_123_CONVICTION_LONG"]
    top_shorts = [s for s in results if s["conviction_tier"] == "POD_123_UNDERWEIGHT_CANDIDATE"]

    return _sanitize_floats({
        "ranked_universe_count": len(results),
        "top_conviction_longs": top_longs,
        "top_underweight_candidates": top_shorts,
        "qualified_candidates": top_longs,
        "full_screen_results": results,
    })


def compute_dr_mo_factor_scores(
    grid_regime: str = "REFLATION",
    vams_dict: Optional[Dict[str, int]] = None
) -> Dict[str, Any]:
    """Helper returning Dr. Mo 70-factor rankings and scores."""
    vams = vams_dict or {"SPY": 1, "GLD": 1, "XLK": 1, "IBIT": 1, "TLT": -1}
    res = compute_kiss_and_dr_mo_portfolios(grid_regime, vams)
    return {
        "factors_count": res["dr_mo_factors_count"],
        "factors": res["dr_mo_model_signals"],
        "kiss_model": res["kiss_model"],
    }


# ==============================================================================
# 6. DR. MO PROPER TRADE & EMPIRICAL QUAD ALIGNMENT
# ==============================================================================

def compute_dr_mo_proper_trade(vams_state: int, ticker: str, top_down_regime: str) -> Dict[str, Any]:
    """
    Implements 42 Macro's exact Discretionary Risk Management Overlay ("Dr. Mo") logic:
    - Target regime: 'Goldilocks' (Q1), 'Reflation' (Q2), 'Inflation' (Q3), 'Deflation' (Q4)
    - Returns: recommendation (str), position_size_pct (float), rationale (str)
    """
    # Map top down regime to Quad key
    regime_map = {
        "Goldilocks": "Q1", "Reflation": "Q2", "Inflation": "Q3", "Deflation": "Q4",
        "Quad 1": "Q1", "Quad 2": "Q2", "Quad 3": "Q3", "Quad 4": "Q4"
    }
    q_key = regime_map.get(top_down_regime, "Q2")
    
    # Check if ticker has empirical history
    stats = HEDGEYE_EMPIRICAL_BACKTEST.get(ticker, {}).get(q_key, {"ev": 0.0, "wr": 0.50})
    is_historically_bullish = stats["ev"] > 0.2 and stats["wr"] >= 0.60
    is_historically_bearish = stats["ev"] < -0.2 or stats["wr"] < 0.45

    recommendation = "No Position"
    size_pct = 0.0

    # 42 Macro 2026 rule: No SHORT: Half Positions for Equity and Crypto exposures
    equity_or_crypto_tickers = {
        "SPY", "QQQ", "IWM", "IWF", "IWD", "XLK", "XLE", "XLF", "XLV", "XLI", "XLP", "XLU", "XLY", "XLC", "XLB",
        "VNQ", "XLRE", "SMH", "XBI", "XHB", "XRT", "KRE", "KBE", "ITB", "IYT", "MTUM", "QUAL", "USMV", "VLUE",
        "SIZE", "RSP", "COWZ", "MOAT", "VUG", "VTV", "IWN", "IWO", "SPHD", "SPHB", "SPLV", "IWR", "VT",
        "EWJ", "EWG", "EWU", "EWC", "EWA", "EPOL", "ARGT", "EWZ", "INDA", "FXI", "EWT", "EWY", "EWW", "EWL",
        "EEM", "EFA", "VGK", "ACWX", "EZU", "GNR", "IBIT", "FBTC", "BTC", "ETH", "BITCOIN", "ETHEREUM", "GDX", "SIL"
    }
    is_eq_crypto = ticker.upper() in equity_or_crypto_tickers

    if is_historically_bullish:
        if vams_state == 1:
            recommendation = "LONG: Max Position"
            size_pct = 1.0
        elif vams_state == 0:
            recommendation = "LONG: Half Position"
            size_pct = 0.5
        else:
            recommendation = "No Position (Counter-Trend VAMS)"
            size_pct = 0.0
    elif is_historically_bearish:
        if vams_state == -1:
            recommendation = "SHORT: Max Position"
            size_pct = -1.0
        elif vams_state == 0:
            if is_eq_crypto:
                recommendation = "No Position (No Equity/Crypto Half-Shorts)"
                size_pct = 0.0
            else:
                recommendation = "SHORT: Half Position"
                size_pct = -0.5
        else:
            recommendation = "No Position (Counter-Trend VAMS)"
            size_pct = 0.0
    else:
        # Neutral asset in this regime
        if vams_state == 1:
            recommendation = "LONG: Half Position (Tactical Momentum)"
            size_pct = 0.5
        elif vams_state == -1:
            recommendation = "SHORT: Half Position (Tactical Weakness)"
            size_pct = -0.5
        else:
            recommendation = "No Position"
            size_pct = 0.0

    return {
        "ticker": ticker,
        "regime": top_down_regime,
        "vams_state": vams_state,
        "recommendation": recommendation,
        "size_multiplier": size_pct,
        "empirical_expected_value": stats["ev"],
        "empirical_win_rate": stats["wr"]
    }


def compute_dr_mo_2026_proper_trade(
    vams_state: int,
    is_historically_bullish_in_regime: bool,
    is_equity_or_crypto: bool
) -> Dict[str, Any]:
    """
    Exact 42 Macro Dr. Mo Proper Trade Rule (LMN Slide 52 / ATH Slide 25):
    - If asset should be Bullish in current Market Regime:
      * Bullish VAMS (+1) -> LONG: Max Position (100%)
      * Neutral VAMS (0)  -> LONG: Half Position (50%)
      * Bearish VAMS (-1) -> No Position (0%)
    - If asset should be Bearish in current Market Regime:
      * Bearish VAMS (-1) -> SHORT: Max Position (-100%)
      * Neutral VAMS (0)  -> No Position (0%) if Equity/Crypto; else SHORT: Half Position (-50%)
      * Bullish VAMS (+1) -> No Position (0%)
    """
    if is_historically_bullish_in_regime:
        if vams_state == 1:
            return {"recommendation": "LONG: Max Position", "size_multiplier": 1.0}
        elif vams_state == 0:
            return {"recommendation": "LONG: Half Position", "size_multiplier": 0.5}
        return {"recommendation": "No Position", "size_multiplier": 0.0}
    else:
        if vams_state == -1:
            return {"recommendation": "SHORT: Max Position", "size_multiplier": -1.0}
        elif vams_state == 0:
            if is_equity_or_crypto:
                return {"recommendation": "No Position (No Equity/Crypto Half-Shorts)", "size_multiplier": 0.0}
            return {"recommendation": "SHORT: Half Position", "size_multiplier": -0.5}
        return {"recommendation": "No Position", "size_multiplier": 0.0}


def compute_kiss_2026_portfolio(
    primary_regime: str,
    vt_vams: int,
    gldm_vams: int,
    fbtc_vams: int,
    gold_rule: str = "april_2026_conditional"
) -> Dict[str, Any]:
    """
    KISS 2026 Exact Sizing Rules (from 42 Macro April 11 & June 3, 2026 Reports):
    - Default Tickers: 60% Stocks ($VT), 30% Gold ($GLDM), 10% Bitcoin ($FBTC), Cash ($USFR).
    - Top-Down Risk Management Overlay:
      * Stocks ($VT): 60% in GOLDILOCKS or REFLATION; cut in half to 30% in INFLATION or DEFLATION.
      * Gold ($GLDM):
        - If 'april_2026_conditional' (default): 30% in GOLDILOCKS, REFLATION, or DEFLATION; cut in half to 15% in INFLATION.
        - If 'jan_2026_fixed': 30% fixed across all 4 regimes.
      * Bitcoin ($FBTC): 10% in GOLDILOCKS or REFLATION; cut in half to 5% in INFLATION or DEFLATION.
    - Bottom-Up VAMS Overlay:
      * Bullish (+1) = 100% of Target
      * Neutral (0)  = 50% of Target
      * Bearish (-1) = 0% of Target
    - Residual allocated to $USFR (WisdomTree Floating Rate Treasury Fund).
    """
    reg = primary_regime.upper()
    is_risk_on = reg in ["GOLDILOCKS", "REFLATION"]

    vt_target = 0.60 if is_risk_on else 0.30
    if gold_rule == "april_2026_conditional":
        gldm_target = 0.15 if reg == "INFLATION" else 0.30
    else:
        gldm_target = 0.30
    fbtc_target = 0.10 if is_risk_on else 0.05

    targets = {"VT": vt_target, "GLDM": gldm_target, "FBTC": fbtc_target}
    vams_states = {"VT": vt_vams, "GLDM": gldm_vams, "FBTC": fbtc_vams}
    betas_6m = {"USFR": 0.0, "VT": 1.0, "GLDM": 0.5, "FBTC": 2.0}

    executed_weights = {}
    for ticker, target in targets.items():
        v = vams_states[ticker]
        scalar = 1.0 if v == 1 else (0.5 if v == 0 else 0.0)
        executed_weights[ticker] = round(target * scalar * 100.0, 2)

    executed_weights["USFR"] = round(max(0.0, 100.0 - sum(executed_weights.values())), 2)
    portfolio_spx_beta_delta = round(
        sum((executed_weights[k] / 100.0) * betas_6m[k] for k in ["VT", "GLDM", "FBTC"]) * 100.0, 1
    )

    return {
        "is_risk_on": is_risk_on,
        "target_weights_pct": {k: round(v * 100.0, 1) for k, v in targets.items()},
        "executed_weights_pct": executed_weights,
        "portfolio_beta_adjusted_spx_delta_pct": portfolio_spx_beta_delta
    }


def compute_empirical_quad_alignment_score(ticker: str, current_quad: str) -> float:
    """
    Computes a 0 to 100 alignment score based on Hedgeye's 20-year empirical table:
    - 100: Top historical performer with high win rate (>70% positive ratio)
    - 50: Neutral or mixed historical performance
    - 0: Systematically negative expected return / poor win rate
    """
    q_map = {"Quad 1": "Q1", "Quad 2": "Q2", "Quad 3": "Q3", "Quad 4": "Q4"}
    qk = q_map.get(current_quad, "Q2")
    
    if ticker in HEDGEYE_EMPIRICAL_BACKTEST:
        metrics = HEDGEYE_EMPIRICAL_BACKTEST[ticker].get(qk, {"ev": 0.0, "wr": 0.50})
        # Score = scaled combination of win rate and expected return
        ev_score = min(50.0, max(0.0, (metrics["ev"] + 1.0) * 25.0))  # -1.0% to +1.0% -> 0 to 50
        wr_score = min(50.0, max(0.0, (metrics["wr"] - 0.3) * 100.0)) # 30% to 80% -> 0 to 50
        return round(ev_score + wr_score, 1)
        
    return 50.0  # Default neutral for non-indexed tickers


# ==============================================================================
# 4. ZULAUF MULTI-TIMEFRAME DIVERGENCE & "RUBBER-BAND" CYCLE ENGINE (UPGRADE 1)
# ==============================================================================

_ZULAUF_TICKER_MEM_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_ZULAUF_STRIP_MEM_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
ZULAUF_BELLWETHER_TICKERS: List[str] = ["SPY", "QQQ", "SMH", "TLT", "GLD"]


def _zulauf_extract_ohlc(df_daily: pd.DataFrame) -> Tuple[pd.Series, Optional[pd.Series], Optional[pd.Series]]:
    cols_lower = {str(c).lower(): c for c in df_daily.columns}
    close_col = cols_lower.get("close") or cols_lower.get("adj close") or df_daily.columns[0]
    close = pd.to_numeric(df_daily[close_col], errors="coerce").dropna()
    high = pd.to_numeric(df_daily[cols_lower["high"]], errors="coerce").dropna() if "high" in cols_lower else None
    low = pd.to_numeric(df_daily[cols_lower["low"]], errors="coerce").dropna() if "low" in cols_lower else None
    if not isinstance(close.index, pd.DatetimeIndex):
        close.index = pd.to_datetime(close.index)
    close = close.sort_index()
    if high is not None:
        if not isinstance(high.index, pd.DatetimeIndex):
            high.index = pd.to_datetime(high.index)
        high = high.sort_index()
    if low is not None:
        if not isinstance(low.index, pd.DatetimeIndex):
            low.index = pd.to_datetime(low.index)
        low = low.sort_index()
    return close, high, low


def _zulauf_wma(series: pd.Series, window: int) -> pd.Series:
    weights = np.arange(1, window + 1, dtype=float)
    w_sum = weights.sum()
    return series.rolling(window, min_periods=window).apply(
        lambda x: float(np.dot(x, weights) / w_sum),
        raw=True,
    )


def _zulauf_resample_monthly(close: pd.Series) -> pd.Series:
    try:
        return close.resample("ME").last().dropna()
    except (ValueError, KeyError):
        return close.resample("M").last().dropna()


def compute_zulauf_cycle_momentum(
    df_daily: pd.DataFrame,
    ticker: str = "SPY",
    include_series: bool = False,
) -> Dict[str, Any]:
    """
    Zulauf Upgrade 1: Multi-Timeframe Divergence & "Rubber-Band" Engine.
    - Weekly Friday fast MACD(8, 17, 9)
    - Monthly Coppock Curve = WMA(10, ROC(14) + ROC(11)) & Monthly MACD(12, 26, 9)
    - 20-week EMA departure % + 3-year (156w) Z-score
    - Automated state classifier:
        BEARISH_NON_CONFIRMATION | RUBBER_BAND_LIQUIDATION | CLIMAX_TOP_WARNING
    """
    sym = (ticker or "SPY").strip().upper()
    empty_res: Dict[str, Any] = {
        "ticker": sym,
        "available": False,
        "weekly_macd": {"line": 0.0, "signal": 0.0, "hist": 0.0, "state": "NEUTRAL"},
        "monthly_macd": {"line": 0.0, "signal": 0.0, "hist": 0.0, "pct_rank": 50.0},
        "monthly_coppock": {"value": 0.0, "slope": "FLAT"},
        "departure_20w_pct": 0.0,
        "departure_z_3y": 0.0,
        "single_day_reversal_2atr": False,
        "cycle_tag": "INSUFFICIENT_DATA",
        "badge_label": "Insufficient Cycle Data",
        "tone": "slate",
        "plain_english": f"Not enough weekly/monthly price history to evaluate {sym} cycle momentum.",
    }
    if include_series:
        empty_res["weekly_series"] = []

    if df_daily is None or df_daily.empty:
        return empty_res

    close, high, low = _zulauf_extract_ohlc(df_daily)
    if len(close) < 120:
        return empty_res

    weekly_close = close.resample("W-FRI").last().dropna()
    if len(weekly_close) < 35:
        return empty_res

    # 1. Fast Weekly MACD (Zulauf 8 / 17 / 9)
    w_ema8 = weekly_close.ewm(span=8, adjust=False).mean()
    w_ema17 = weekly_close.ewm(span=17, adjust=False).mean()
    w_macd_line = w_ema8 - w_ema17
    w_macd_sig = w_macd_line.ewm(span=9, adjust=False).mean()
    w_macd_hist = w_macd_line - w_macd_sig

    curr_w_line = float(w_macd_line.iloc[-1])
    curr_w_sig = float(w_macd_sig.iloc[-1])
    curr_w_hist = float(w_macd_hist.iloc[-1])
    prev_w_hist = float(w_macd_hist.iloc[-2]) if len(w_macd_hist) >= 2 else curr_w_hist
    prev2_w_hist = float(w_macd_hist.iloc[-3]) if len(w_macd_hist) >= 3 else prev_w_hist

    if curr_w_hist > prev_w_hist and curr_w_line < 0:
        w_state = "TURNING_UP"
    elif curr_w_line > curr_w_sig and curr_w_line >= 0:
        w_state = "BULLISH"
    elif curr_w_hist < prev_w_hist and curr_w_line > 0:
        w_state = "TURNING_DOWN"
    else:
        w_state = "BEARISH" if curr_w_line < 0 else "NEUTRAL"

    # 2. Monthly Coppock & Monthly MACD(12, 26, 9)
    monthly_close = _zulauf_resample_monthly(close)
    copp_val = 0.0
    copp_slope = "FLAT"
    m_macd_curr, m_sig_curr, m_hist_curr, m_pct_rank = 0.0, 0.0, 0.0, 50.0

    if len(monthly_close) >= 26:
        roc14 = monthly_close.pct_change(14) * 100.0
        roc11 = monthly_close.pct_change(11) * 100.0
        coppock_ser = _zulauf_wma((roc14 + roc11).dropna(), 10).dropna()
        if len(coppock_ser) >= 2:
            copp_val = float(coppock_ser.iloc[-1])
            copp_prev = float(coppock_ser.iloc[-2])
            if copp_val > copp_prev + 0.15:
                copp_slope = "RISING"
            elif copp_val < copp_prev - 0.15:
                copp_slope = "FALLING"
            else:
                copp_slope = "FLAT"

        m_ema12 = monthly_close.ewm(span=12, adjust=False).mean()
        m_ema26 = monthly_close.ewm(span=26, adjust=False).mean()
        m_line = m_ema12 - m_ema26
        m_sig = m_line.ewm(span=9, adjust=False).mean()
        m_hist = m_line - m_sig
        m_macd_curr = float(m_line.iloc[-1])
        m_sig_curr = float(m_sig.iloc[-1])
        m_hist_curr = float(m_hist.iloc[-1])
        m_clean = m_line.dropna()
        if len(m_clean) >= 6:
            m_pct_rank = round(float((m_clean <= m_macd_curr).mean() * 100.0), 1)

    # 3. 20-Week EMA Departure & 3-Year (156w) Rolling Z-Score
    ema_20w = weekly_close.ewm(span=20, adjust=False).mean()
    dep_20w = ((weekly_close - ema_20w) / ema_20w.replace(0, np.nan)) * 100.0
    dep_mean_3y = dep_20w.rolling(156, min_periods=26).mean()
    dep_std_3y = dep_20w.rolling(156, min_periods=26).std().replace(0, np.nan)
    dep_z_3y = ((dep_20w - dep_mean_3y) / dep_std_3y).fillna(0.0)

    curr_dep_pct = float(dep_20w.iloc[-1])
    curr_dep_z = float(dep_z_3y.iloc[-1])

    # 4. Single-day Climax Reversal (> 2x 14D ATR) near 52w High
    reversal_2atr = False
    if len(close) >= 20 and high is not None and low is not None:
        df_hlc = pd.concat([high.rename("h"), low.rename("l"), close.rename("c")], axis=1).dropna()
        if len(df_hlc) >= 20:
            prev_c = df_hlc["c"].shift(1)
            tr = pd.concat(
                [
                    (df_hlc["h"] - df_hlc["l"]).abs(),
                    (df_hlc["h"] - prev_c).abs(),
                    (df_hlc["l"] - prev_c).abs(),
                ],
                axis=1,
            ).max(axis=1)
            atr14 = float(tr.rolling(14, min_periods=10).mean().iloc[-1])
            last_h = float(df_hlc["h"].iloc[-1])
            last_c = float(df_hlc["c"].iloc[-1])
            prev_close = float(df_hlc["c"].iloc[-2])
            peak_52w = float(df_hlc["c"].tail(252).max())
            if atr14 > 0 and last_c >= peak_52w * 0.94:
                drop_intraday = last_h - last_c
                drop_close = prev_close - last_c
                if max(drop_intraday, drop_close) >= 2.0 * atr14:
                    reversal_2atr = True

    # 5. Automated Zulauf State Classifier
    w_last = float(weekly_close.iloc[-1])
    high_26w = float(weekly_close.tail(26).max())
    near_26w_high = w_last >= high_26w * 0.985

    recent_6w_macd = w_macd_line.tail(6)
    prior_20w_macd = w_macd_line.iloc[-26:-6] if len(w_macd_line) >= 26 else w_macd_line.iloc[:-6]
    recent_macd_peak = float(recent_6w_macd.max()) if not recent_6w_macd.empty else curr_w_line
    prior_macd_peak = float(prior_20w_macd.max()) if not prior_20w_macd.empty else recent_macd_peak

    bearish_non_conf = bool(
        near_26w_high and prior_macd_peak > 0 and recent_macd_peak <= prior_macd_peak * 0.85
    )
    rubber_band_liq = bool(curr_dep_z <= -2.0 and curr_w_hist > prev_w_hist > prev2_w_hist)
    climax_top = bool(m_macd_curr > 0 and m_pct_rank >= 90.0 and curr_dep_z >= 2.2 and reversal_2atr)

    if climax_top:
        cycle_tag = "CLIMAX_TOP_WARNING"
        badge_label = "🔥 Climax Risk"
        tone = "rose"
        plain_english = (
            f"{sym} Monthly MACD is at the {m_pct_rank:.0f}th pctile with +{curr_dep_z:.2f}σ 20w extension "
            f"and a >2× ATR reversal—classic Zulauf climax top warning."
        )
    elif rubber_band_liq:
        cycle_tag = "RUBBER_BAND_LIQUIDATION"
        badge_label = "🧲 Rubber-Band Stretch"
        tone = "emerald"
        plain_english = (
            f"Weekly momentum stretched to a {curr_dep_z:.2f}σ liquidation extreme ({curr_dep_pct:+.1f}% vs 20w EMA) "
            f"and histogram is decelerating for 2 consecutive weeks—classic medium-term bounce setup."
        )
    elif bearish_non_conf:
        cycle_tag = "BEARISH_NON_CONFIRMATION"
        badge_label = "⚠️ Bearish Non-Confirmation"
        tone = "amber"
        pct_drop = round((1.0 - (recent_macd_peak / max(1e-6, prior_macd_peak))) * 100.0, 0)
        plain_english = (
            f"{sym} is within 1.5% of its 26-week high while Weekly MACD peaked {pct_drop:.0f}% below its prior high—"
            f"deteriorating internal momentum warrants tightening stops or hedging."
        )
    elif curr_w_line > curr_w_sig and curr_dep_z > -1.0:
        cycle_tag = "CONFIRMED_UPTREND"
        badge_label = "📈 Confirmed Momentum"
        tone = "emerald"
        plain_english = (
            f"{sym} Weekly MACD ({curr_w_line:+.2f}) is above signal with healthy 20w extension ({curr_dep_z:+.2f}σ); "
            f"Monthly Coppock slope is {copp_slope}."
        )
    elif curr_dep_z <= -1.25:
        cycle_tag = "OVERSOLD_PULLBACK"
        badge_label = "🧭 Oversold Extension"
        tone = "blue"
        plain_english = (
            f"{sym} sits {curr_dep_z:.2f}σ below its 20w EMA ({curr_dep_pct:+.1f}%); watch for 2 consecutive "
            f"rising weekly MACD histogram bars to trigger a Rubber-Band bounce."
        )
    else:
        cycle_tag = "NEUTRAL_CONSOLIDATION"
        badge_label = "⚖️ Neutral Cycle"
        tone = "slate"
        plain_english = (
            f"{sym} sits {curr_dep_pct:+.1f}% from its 20w EMA ({curr_dep_z:+.2f}σ) with Weekly MACD {w_state} "
            f"and Monthly Coppock {copp_slope}."
        )

    out: Dict[str, Any] = {
        "ticker": sym,
        "available": True,
        "as_of_date": weekly_close.index[-1].strftime("%Y-%m-%d"),
        "weekly_macd": {
            "line": round(curr_w_line, 2),
            "signal": round(curr_w_sig, 2),
            "hist": round(curr_w_hist, 2),
            "state": w_state,
        },
        "monthly_macd": {
            "line": round(m_macd_curr, 2),
            "signal": round(m_sig_curr, 2),
            "hist": round(m_hist_curr, 2),
            "pct_rank": m_pct_rank,
        },
        "monthly_coppock": {
            "value": round(copp_val, 2),
            "slope": copp_slope,
        },
        "departure_20w_pct": round(curr_dep_pct, 2),
        "departure_z_3y": round(curr_dep_z, 2),
        "single_day_reversal_2atr": reversal_2atr,
        "cycle_tag": cycle_tag,
        "badge_label": badge_label,
        "tone": tone,
        "plain_english": plain_english,
    }

    if include_series:
        w_df = pd.DataFrame(
            {
                "date": [d.strftime("%Y-%m-%d") for d in weekly_close.index],
                "close": weekly_close.values,
                "macd_line": w_macd_line.values,
                "macd_signal": w_macd_sig.values,
                "macd_hist": w_macd_hist.values,
                "departure_20w_pct": dep_20w.values,
                "departure_z_3y": dep_z_3y.values,
            }
        ).tail(104)
        out["weekly_series"] = [
            {
                "date": r["date"],
                "close": round(float(r["close"]), 2),
                "macd_line": round(float(r["macd_line"]), 3),
                "macd_signal": round(float(r["macd_signal"]), 3),
                "macd_hist": round(float(r["macd_hist"]), 3),
                "departure_20w_pct": round(float(r["departure_20w_pct"]), 2),
                "departure_z_3y": round(float(r["departure_z_3y"]), 2),
            }
            for _, r in w_df.iterrows()
        ]

    return _sanitize_floats(out)


def _download_5y_ohlcv_single(ticker: str) -> pd.DataFrame:
    import yfinance as yf
    sym = (ticker or "SPY").strip().upper()
    df = yf.download(sym, period="5y", interval="1d", progress=False, auto_adjust=True)
    if df is None or df.empty:
        return pd.DataFrame()
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [c[0] for c in df.columns]
    return df


def compute_zulauf_cycle_strip(
    tickers: Optional[List[str]] = None,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    """
    Computes and caches (4h DB + 15m memory) the Zulauf Cycle Momentum Strip
    for core bellwethers (SPY, QQQ, SMH, TLT, GLD).
    """
    import time as _time
    import yfinance as yf

    syms = [s.strip().upper() for s in (tickers or ZULAUF_BELLWETHER_TICKERS) if s.strip()]
    cache_key = "zulauf_cycle_strip_v1"
    is_default = syms == ZULAUF_BELLWETHER_TICKERS

    if is_default and not force_refresh:
        mem = _ZULAUF_STRIP_MEM_CACHE.get(cache_key)
        if mem and (_time.time() - mem[0]) < 900:
            return mem[1]
        try:
            try:
                from app.db.stock_compressed_store import StockCompressedStore
            except ImportError:
                from backend.app.db.stock_compressed_store import StockCompressedStore
            db_cached = StockCompressedStore.get_macro_liquidity_payload(cache_key, max_age_seconds=14400)
            if db_cached and db_cached.get("tickers"):
                _ZULAUF_STRIP_MEM_CACHE[cache_key] = (_time.time(), db_cached)
                return db_cached
        except Exception:
            pass

    items: List[Dict[str, Any]] = []
    by_ticker: Dict[str, Dict[str, Any]] = {}
    try:
        raw = yf.download(syms, period="5y", interval="1d", group_by="ticker", progress=False, auto_adjust=True)
        for sym in syms:
            df_t = pd.DataFrame()
            if isinstance(raw.columns, pd.MultiIndex) and sym in raw.columns.get_level_values(0):
                df_t = raw[sym].dropna(how="all")
            elif not isinstance(raw.columns, pd.MultiIndex) and len(syms) == 1:
                df_t = raw.dropna(how="all")
            if df_t.empty:
                df_t = _download_5y_ohlcv_single(sym)
            res_t = compute_zulauf_cycle_momentum(df_t, ticker=sym, include_series=False)
            items.append(res_t)
            by_ticker[sym] = res_t
    except Exception as exc:
        logger.warning(f"compute_zulauf_cycle_strip batch fallback: {exc}")
        for sym in syms:
            try:
                df_t = _download_5y_ohlcv_single(sym)
                res_t = compute_zulauf_cycle_momentum(df_t, ticker=sym, include_series=False)
            except Exception:
                res_t = compute_zulauf_cycle_momentum(pd.DataFrame(), ticker=sym, include_series=False)
            items.append(res_t)
            by_ticker[sym] = res_t

    payload = _sanitize_floats(
        {
            "as_of_utc": datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC"),
            "tickers": items,
            "by_ticker": by_ticker,
        }
    )

    if is_default and items:
        _ZULAUF_STRIP_MEM_CACHE[cache_key] = (_time.time(), payload)
        try:
            try:
                from app.db.stock_compressed_store import StockCompressedStore
            except ImportError:
                from backend.app.db.stock_compressed_store import StockCompressedStore
            StockCompressedStore.save_macro_liquidity_payload(cache_key, payload)
        except Exception:
            pass

    return payload


def compute_zulauf_momentum_for_ticker(
    ticker: str = "SPY",
    include_series: bool = False,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    """
    Fast helper for /options-lab and /options-replay to get Zulauf Weekly/Monthly Divergence.
    Reuses cached bellwether strip when include_series=False.
    """
    import time as _time

    sym = (ticker or "SPY").strip().upper()
    if not include_series and sym in ZULAUF_BELLWETHER_TICKERS and not force_refresh:
        try:
            strip = compute_zulauf_cycle_strip(ZULAUF_BELLWETHER_TICKERS, force_refresh=False)
            hit = (strip.get("by_ticker") or {}).get(sym)
            if hit and hit.get("available"):
                return hit
        except Exception:
            pass

    mkey = f"{sym}:{int(include_series)}"
    if not force_refresh:
        mem = _ZULAUF_TICKER_MEM_CACHE.get(mkey)
        if mem and (_time.time() - mem[0]) < 1800:
            return mem[1]

    try:
        df_t = _download_5y_ohlcv_single(sym)
        res = compute_zulauf_cycle_momentum(df_t, ticker=sym, include_series=include_series)
    except Exception as exc:
        logger.warning(f"compute_zulauf_momentum_for_ticker({sym}) error: {exc}")
        res = compute_zulauf_cycle_momentum(pd.DataFrame(), ticker=sym, include_series=include_series)

    if res.get("available"):
        _ZULAUF_TICKER_MEM_CACHE[mkey] = (_time.time(), res)
    return res



