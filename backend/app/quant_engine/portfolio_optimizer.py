"""
macro_nowcast/backend/app/quant_engine/portfolio_optimizer.py
=============================================================
Institutional Multi-Asset Portfolio Optimizer & Riskfolio-Lib Integration.
Implements:
1. Marcos Lopez de Prado's Hierarchical Risk Parity (HRP) via Riskfolio-Lib
   - Resolves Markowitz covariance inversion instability via machine-learning dendrogram clustering
2. Macro Regime-Conditioned Convex Optimization:
   - LIQUIDITY_EXPANSION / GOLDILOCKS / REFLATION: Maximize Sharpe Ratio (obj='Sharpe', rm='MV')
   - LIQUIDITY_CONTRACTION / INFLATION / DEFLATION: Minimize Tail-Risk CVaR (obj='MinRisk', rm='CVaR')
3. Multi-Asset Core Tracking Universe:
   - SPY: US Equities (S&P 500)
   - TLT: Sovereign Duration (20+ Year US Treasuries)
   - GLD: Physical Gold / Monetary Debasement Hedge
   - IBIT: Spot Bitcoin / Shadow Liquidity Sponge
   - USO: Physical Crude Oil / Upstream Commodity Inflation
   - HYG: High Yield Corporate Credit Beta
4. Benchmarking Matrix: Dynamic HRP vs Max Sharpe vs Min CVaR vs Classic 60/40 vs Static KISS
5. Persistent DB Caching in Neon PostgreSQL / SQLite for Low-Latency Delivery
"""

import logging
import time
import math
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, List, Optional, Tuple

import numpy as np
import pandas as pd
from scipy.cluster import hierarchy as sch
from scipy.spatial import distance as ssd
from scipy.optimize import minimize, linprog

try:
    import riskfolio as rp
except ImportError:
    rp = None

try:
    from app.config import fetch_ohlcv_Slot_with_failover
    from app.db.stock_compressed_store import StockCompressedStore
    from app.quant_engine.benchmark_etf_cache import BenchmarkETFCacheManager
except ImportError:
    from backend.app.config import fetch_ohlcv_Slot_with_failover
    from backend.app.db.stock_compressed_store import StockCompressedStore
    from backend.app.quant_engine.benchmark_etf_cache import BenchmarkETFCacheManager

logger = logging.getLogger("macropulse.portfolio_optimizer")

CORE_ASSET_UNIVERSE = ["SPY", "TLT", "GLD", "IBIT", "USO"]

ASSET_DESCRIPTIONS = {
    "SPY": {"name": "SPDR S&P 500 ETF", "asset_class": "Equities", "role": "Core Growth & Nominal Earnings Expansion"},
    "TLT": {"name": "iShares 20+ Year Treasury Bond ETF", "asset_class": "Fixed Income", "role": "Deflation & Recession Flight-to-Quality Hedge"},
    "GLD": {"name": "SPDR Gold Shares", "asset_class": "Commodities", "role": "Fiat Debasement & Sovereign Debt Accord Hedge"},
    "IBIT": {"name": "iShares Bitcoin Trust ETF", "asset_class": "Digital Assets", "role": "High-Beta Shadow Global Liquidity Sponge"},
    "USO": {"name": "United States Oil Fund", "asset_class": "Commodities", "role": "Upstream Commodity Inflation & Geopolitical Supply Shock Hedge"},
}


class PortfolioOptimizerEngine:
    """
    Systematic Institutional Portfolio Optimization Engine.
    Uses Riskfolio-Lib when available and exact native SciPy HRP / Rockafellar-Uryasev LP CVaR
    solvers as zero-overhead production parity fallback.
    """

    @classmethod
    def fetch_universe_returns(cls, days_back: int = 252) -> pd.DataFrame:
        """
        Fetches trailing real daily returns for the core macro asset universe (`SPY`, `TLT`, `GLD`, `IBIT`, `USO`).
        Pulls from BenchmarkETFCacheManager and batch downloads any missing symbols without synthetic noise.
        """
        benchmark_closes = BenchmarkETFCacheManager.get_benchmark_closes()
        needed = list(CORE_ASSET_UNIVERSE)

        close_df = pd.DataFrame()
        if isinstance(benchmark_closes, pd.DataFrame) and not benchmark_closes.empty:
            for tk in needed:
                if tk in benchmark_closes.columns and len(benchmark_closes[tk].dropna()) >= 60:
                    close_df[tk] = benchmark_closes[tk]

        missing = [tk for tk in needed if tk not in close_df.columns]
        if missing:
            try:
                batch_closes, _ = fetch_ohlcv_Slot_with_failover(missing, period="2y")
                if isinstance(batch_closes, pd.DataFrame) and not batch_closes.empty:
                    for col in batch_closes.columns:
                        if col in needed and not batch_closes[col].dropna().empty:
                            close_df[col] = batch_closes[col]
            except Exception as e:
                logger.warning(f"[PortfolioOptimizer] Batch fetch warning: {e}")

        if close_df.empty:
            return pd.DataFrame()

        ret_series_map: Dict[str, pd.Series] = {}
        for tk in needed:
            if tk in close_df.columns:
                s = close_df[tk].dropna().tail(days_back + 1)
                ret = s.pct_change().dropna()
                if len(ret) >= 40:
                    ret_series_map[tk] = ret

        if not ret_series_map:
            return pd.DataFrame()

        final_df = pd.DataFrame(ret_series_map).dropna()
        return final_df.tail(days_back)

    @staticmethod
    def _normalize_pct_weights(w_dict: Dict[str, float], tickers: List[str]) -> Dict[str, float]:
        raw = {t: max(0.0, float(w_dict.get(t, 0.0))) for t in tickers}
        tot = sum(raw.values())
        if tot <= 1e-9:
            eq = round(100.0 / len(tickers), 1)
            return {t: eq for t in tickers}
        scaled = {t: round((raw[t] / tot) * 100.0, 1) for t in tickers}
        diff = round(100.0 - sum(scaled.values()), 1)
        if abs(diff) > 0.0:
            max_tk = max(tickers, key=lambda k: scaled[k])
            scaled[max_tk] = round(max(0.0, scaled[max_tk] + diff), 1)
        return scaled

    @classmethod
    def _compute_hrp_scipy(cls, returns_df: pd.DataFrame) -> Dict[str, float]:
        """Exact Marcos Lopez de Prado Hierarchical Risk Parity (HRP) via SciPy clustering & recursive bisection."""
        cols = list(returns_df.columns)
        n = len(cols)
        if n == 0:
            return {}
        if n == 1:
            return {cols[0]: 100.0}

        corr = returns_df.corr().fillna(0.0)
        cov = returns_df.cov().fillna(0.0)
        dist = np.sqrt(np.clip(0.5 * (1.0 - corr.values), 0.0, 1.0))
        np.fill_diagonal(dist, 0.0)
        link = sch.linkage(ssd.squareform(dist, checks=False), method="single")

        def _quasi_diag(lk: np.ndarray) -> List[int]:
            lk_int = lk.astype(int)
            sort_ix = pd.Series([lk_int[-1, 0], lk_int[-1, 1]])
            num_items = lk_int[-1, 3]
            while sort_ix.max() >= num_items:
                sort_ix.index = range(0, sort_ix.shape[0] * 2, 2)
                df0 = sort_ix[sort_ix >= num_items]
                i = df0.index
                j = df0.values - num_items
                sort_ix[i] = lk_int[j, 0]
                df1 = pd.Series(lk_int[j, 1], index=i + 1)
                sort_ix = pd.concat([sort_ix, df1]).sort_index()
                sort_ix.index = range(sort_ix.shape[0])
            return sort_ix.tolist()

        def _cluster_var(sub_cov: pd.DataFrame, items: List[str]) -> float:
            c_sub = sub_cov.loc[items, items].values
            ivp = 1.0 / np.maximum(np.diag(c_sub), 1e-10)
            ivp /= ivp.sum()
            return float(ivp @ c_sub @ ivp)

        order = [cols[idx] for idx in _quasi_diag(link)]
        weights = pd.Series(1.0, index=order)
        clusters = [order]
        while clusters:
            clusters = [c[j:k] for c in clusters for j, k in ((0, len(c) // 2), (len(c) // 2, len(c))) if len(c) > 1]
            for i in range(0, len(clusters), 2):
                c0 = clusters[i]
                c1 = clusters[i + 1]
                v0 = _cluster_var(cov, c0)
                v1 = _cluster_var(cov, c1)
                alpha = 1.0 - v0 / max(1e-12, v0 + v1)
                weights[c0] *= alpha
                weights[c1] *= (1.0 - alpha)

        return cls._normalize_pct_weights({k: float(v) * 100.0 for k, v in weights.items()}, cols)

    @classmethod
    def _compute_max_sharpe_scipy(
        cls, returns_df: pd.DataFrame, rf_daily: float = 0.04 / 252.0, max_w: float = 0.55
    ) -> Dict[str, float]:
        """Bounded long-only Maximum Sharpe optimization via SciPy SLSQP."""
        cols = list(returns_df.columns)
        n = len(cols)
        mu_ann = returns_df.mean().values * 252.0
        cov_ann = returns_df.cov().values * 252.0
        rf_ann = rf_daily * 252.0

        def _neg_sharpe(w: np.ndarray) -> float:
            ret = float(w @ mu_ann) - rf_ann
            vol = float(np.sqrt(max(1e-10, w @ cov_ann @ w)))
            return -(ret / vol)

        w0 = np.full(n, 1.0 / n)
        bounds = [(0.0, max_w) for _ in range(n)]
        cons = ({"type": "eq", "fun": lambda w: np.sum(w) - 1.0},)
        res = minimize(_neg_sharpe, w0, method="SLSQP", bounds=bounds, constraints=cons)
        w_opt = res.x if res.success else w0
        return cls._normalize_pct_weights({cols[i]: float(w_opt[i]) * 100.0 for i in range(n)}, cols)

    @classmethod
    def _compute_min_cvar_scipy(
        cls, returns_df: pd.DataFrame, alpha: float = 0.05, max_w: float = 0.55
    ) -> Dict[str, float]:
        """Exact convex Rockafellar-Uryasev 95% Minimum CVaR via SciPy HiGHS LP."""
        cols = list(returns_df.columns)
        R = returns_df.values
        T, N = R.shape
        # Decision variables: [w_0..w_{N-1}, z (VaR), u_0..u_{T-1}]
        c = np.zeros(N + 1 + T)
        c[N] = 1.0
        c[N + 1 :] = 1.0 / (alpha * T)

        # Inequality: -R @ w - z - u <= 0
        A_ub = np.zeros((T, N + 1 + T))
        A_ub[:, :N] = -R
        A_ub[:, N] = -1.0
        A_ub[:, N + 1 :] = -np.eye(T)
        b_ub = np.zeros(T)

        # Equality: sum(w) == 1
        A_eq = np.zeros((1, N + 1 + T))
        A_eq[0, :N] = 1.0
        b_eq = np.array([1.0])

        bounds = [(0.0, max_w)] * N + [(None, None)] + [(0.0, None)] * T
        lp = linprog(c, A_ub=A_ub, b_ub=b_ub, A_eq=A_eq, b_eq=b_eq, bounds=bounds, method="highs")
        if lp.success and lp.x is not None:
            w_opt = lp.x[:N]
        else:
            w_opt = np.full(N, 1.0 / N)
        return cls._normalize_pct_weights({cols[i]: float(w_opt[i]) * 100.0 for i in range(N)}, cols)

    @staticmethod
    def _portfolio_stats(returns_df: pd.DataFrame, weights_pct: Dict[str, float], rf_annual: float) -> Dict[str, float]:
        cols = list(returns_df.columns)
        w = np.array([float(weights_pct.get(k, 0.0)) / 100.0 for k in cols], dtype=float)
        s = float(w.sum())
        if s > 0:
            w = w / s
        port_ret = returns_df.values @ w
        ann_ret = float(np.mean(port_ret) * 252.0 * 100.0)
        ann_vol = float(np.std(port_ret, ddof=1) * np.sqrt(252.0) * 100.0) if len(port_ret) > 2 else 10.0
        sharpe = round((ann_ret / 100.0 - rf_annual) / max(1e-6, ann_vol / 100.0), 2)
        q5 = np.percentile(port_ret, 5.0)
        tail = port_ret[port_ret <= q5]
        cvar_95_daily = abs(float(np.mean(tail))) * 100.0 if len(tail) > 0 else abs(float(q5)) * 100.0
        return {
            "expected_return_pct": round(ann_ret, 1),
            "annualized_volatility_pct": round(ann_vol, 1),
            "sharpe_ratio": sharpe,
            "daily_cvar_95_pct": round(cvar_95_daily, 2),
        }

    @classmethod
    def optimize_portfolio(
        cls,
        force_refresh: bool = False,
        macro_state: Optional[Dict[str, Any]] = None,
        kiss_weights_live: Optional[Dict[str, float]] = None,
    ) -> Dict[str, Any]:
        """
        Executes Multi-Asset Portfolio Optimization:
        1. Hierarchical Risk Parity (HRP)
        2. Maximum Sharpe Ratio Optimization (max single weight 55% for diversification)
        3. Minimum Tail-Risk 95% CVaR Optimization (max single weight 55%)
        4. Regime-Conditioned Selection Rule synced to GlobalMacroStateManager
        """
        cache_key = "hrp_portfolio_optimization"
        if not force_refresh and macro_state is None:
            cached = StockCompressedStore.get_macro_liquidity_payload(cache_key, max_age_seconds=3600)
            if cached and cached.get("assets"):
                return cached

        now_iso = datetime.now(timezone.utc).isoformat()
        returns_df = cls.fetch_universe_returns()
        active_universe = [t for t in CORE_ASSET_UNIVERSE if t in returns_df.columns] or list(CORE_ASSET_UNIVERSE)

        # 1. Read canonical live Macro, Liquidity & Risk-Free State from GlobalMacroStateManager
        macro_regime = "DEFLATION"
        active_quad = "QUAD 4"
        liquidity_trend = "EXPANSION"
        rf_annual = 0.039
        try:
            state = macro_state
            if state is None:
                try:
                    from app.quant_engine.global_macro_state import GlobalMacroStateManager
                except ImportError:
                    from backend.app.quant_engine.global_macro_state import GlobalMacroStateManager
                state = GlobalMacroStateManager.get_global_macro_state(force_refresh=False)
            reg = state.get("regime", {})
            liq = state.get("liquidity", {})
            plumb = state.get("volatility_and_plumbing", {})
            macro_regime = str(reg.get("active_regime_label", "DEFLATION")).upper()
            active_quad = str(reg.get("hedgeye_monthly_quad_label", reg.get("hedgeye_monthly_quad", "QUAD 4"))).upper()
            liq_reg = str(liq.get("liquidity_regime", "")).upper()
            monthly_roc = float(liq.get("monthly_roc_bn", 0.0))
            if "CONTRACTION" in liq_reg or monthly_roc < 0:
                liquidity_trend = "CONTRACTION"
            elif "EXPANSION" in liq_reg or monthly_roc > 0:
                liquidity_trend = "EXPANSION"
            else:
                liquidity_trend = "NEUTRAL"
            if plumb.get("effr_pct"):
                rf_annual = float(plumb["effr_pct"]) / 100.0
        except Exception as e:
            logger.debug(f"[PortfolioOptimizer] Central macro state fetch notice: {e}")

        rf_daily = rf_annual / 252.0

        # Also resolve live KISS exposures for benchmark comparison
        live_kiss_mapped: Dict[str, float] = {"SPY": 20.0, "TLT": 40.0, "GLD": 30.0, "IBIT": 10.0, "USO": 0.0}
        try:
            k_src = kiss_weights_live
            if k_src is None:
                ftm_snap = StockCompressedStore.get_macro_liquidity_payload("live_42macro_dashboard", max_age_seconds=86400 * 7)
                if ftm_snap:
                    k_src = (ftm_snap.get("kiss_and_drmo") or {}).get("kiss_portfolio", {}).get("actual_exposures_pct")
            if isinstance(k_src, dict) and k_src:
                live_kiss_mapped = {
                    "SPY": round(float(k_src.get("VT", k_src.get("SPY", 0.0))), 1),
                    "TLT": round(float(k_src.get("USFR", k_src.get("TLT", 0.0))), 1),
                    "GLD": round(float(k_src.get("GLDM", k_src.get("GLD", 0.0))), 1),
                    "IBIT": round(float(k_src.get("FBTC", k_src.get("IBIT", 0.0))), 1),
                    "USO": round(float(k_src.get("USO", 0.0)), 1),
                }
        except Exception:
            pass

        # 2. Compute HRP, Max Sharpe & Min CVaR (Riskfolio-Lib primary, exact SciPy fallback)
        hrp_weights: Dict[str, float] = {}
        sharpe_weights: Dict[str, float] = {}
        cvar_weights: Dict[str, float] = {}
        used_riskfolio = False

        if rp is not None and not returns_df.empty and len(returns_df.columns) >= 2:
            try:
                port_hrp = rp.HCPortfolio(returns=returns_df)
                w_hrp_df = port_hrp.optimization(model="HRP", codependence="pearson", rm="MV", rf=rf_daily)
                if isinstance(w_hrp_df, pd.DataFrame) and "weights" in w_hrp_df.columns:
                    hrp_weights = cls._normalize_pct_weights(
                        {k: float(v) * 100.0 for k, v in w_hrp_df["weights"].to_dict().items()},
                        active_universe,
                    )
                    used_riskfolio = True
            except Exception as e:
                logger.warning(f"[PortfolioOptimizer] Riskfolio HRP fallback to SciPy: {e}")

            try:
                port = rp.Portfolio(returns=returns_df)
                port.upperlng = 0.55
                port.assets_stats(method_mu="hist", method_cov="hist")

                w_sharpe_df = port.optimization(model="Classic", rm="MV", obj="Sharpe", rf=rf_daily)
                if isinstance(w_sharpe_df, pd.DataFrame) and "weights" in w_sharpe_df.columns:
                    sharpe_weights = cls._normalize_pct_weights(
                        {k: float(v) * 100.0 for k, v in w_sharpe_df["weights"].to_dict().items()},
                        active_universe,
                    )

                w_cvar_df = port.optimization(model="Classic", rm="CVaR", obj="MinRisk")
                if isinstance(w_cvar_df, pd.DataFrame) and "weights" in w_cvar_df.columns:
                    cvar_weights = cls._normalize_pct_weights(
                        {k: float(v) * 100.0 for k, v in w_cvar_df["weights"].to_dict().items()},
                        active_universe,
                    )
            except Exception as e:
                logger.warning(f"[PortfolioOptimizer] Riskfolio Classical fallback to SciPy: {e}")

        if not hrp_weights:
            hrp_weights = cls._compute_hrp_scipy(returns_df) if not returns_df.empty else {t: 20.0 for t in active_universe}
        if not sharpe_weights:
            sharpe_weights = cls._compute_max_sharpe_scipy(returns_df, rf_daily=rf_daily, max_w=0.55) if not returns_df.empty else dict(hrp_weights)
        if not cvar_weights:
            cvar_weights = cls._compute_min_cvar_scipy(returns_df, alpha=0.05, max_w=0.55) if not returns_df.empty else dict(hrp_weights)

        solver_engine = (
            "Riskfolio-Lib HRP & Convex CVaR"
            if used_riskfolio
            else "SciPy Native HRP & Rockafellar-Uryasev CVaR"
        )

        # 3. Regime-Conditioned Selection Rule (Strictly aligns with Macro Regime + Net Liquidity impulse)
        is_pro_risk_regime = "GOLDILOCKS" in macro_regime or "REFLATION" in macro_regime
        if is_pro_risk_regime and liquidity_trend == "EXPANSION":
            active_model = "MAX_SHARPE"
            active_weights = sharpe_weights
            regime_verdict = f"{macro_regime} ({active_quad}) + LIQUIDITY {liquidity_trend} — Deploying Maximum Sharpe Convex Optimization"
            regime_explanation = (
                "Pro-risk macro regime paired with expanding Net Liquidity rewards growth & real-asset carry. "
                "The optimizer maximizes excess risk-adjusted Sharpe return with a 55% single-asset diversification cap."
            )
        elif "DEFLATION" in macro_regime or "INFLATION" in macro_regime or "STAGFLATION" in macro_regime or liquidity_trend == "CONTRACTION":
            active_model = "MIN_CVAR_TAIL_HEDGE"
            active_weights = cvar_weights
            regime_verdict = f"{macro_regime} ({active_quad}) / LIQUIDITY {liquidity_trend} — Deploying 95% Minimum CVaR Downside Shield"
            regime_explanation = (
                f"With macro regime in {macro_regime} ({active_quad}) and Liquidity {liquidity_trend}, "
                "capital preservation outweighs return maximization. The optimizer minimizes Conditional Value at Risk "
                "(expected shortfall in the worst 5% tail) while contrasting side-by-side against Hierarchical Risk Parity (HRP)."
            )
        else:
            active_model = "HIERARCHICAL_RISK_PARITY"
            active_weights = hrp_weights
            regime_verdict = f"{macro_regime} ({active_quad}) — Deploying Hierarchical Risk Parity (HRP) Balanced Risk Budget"
            regime_explanation = (
                "Transitional liquidity and regime signals favor balanced correlation-cluster risk budgeting via Lopez de Prado HRP."
            )

        # 4. Benchmarks & Portfolio Analytics
        benchmark_60_40 = {"SPY": 60.0, "TLT": 40.0, "GLD": 0.0, "IBIT": 0.0, "USO": 0.0}
        static_kiss = live_kiss_mapped  # Keep key name for API compatibility while reflecting live KISS exposures

        portfolio_metrics = {}
        if not returns_df.empty:
            portfolio_metrics = {
                "lookback_trading_days": int(len(returns_df)),
                "active": cls._portfolio_stats(returns_df, active_weights, rf_annual),
                "hrp": cls._portfolio_stats(returns_df, hrp_weights, rf_annual),
                "benchmark_60_40": cls._portfolio_stats(returns_df, benchmark_60_40, rf_annual),
            }

        assets_table = []
        for tk in CORE_ASSET_UNIVERSE:
            desc = ASSET_DESCRIPTIONS.get(tk, {"name": tk, "asset_class": "Macro", "role": "Diversifier"})
            ret_series = returns_df[tk] if tk in returns_df.columns else pd.Series(dtype=float)
            ann_vol = round(float(ret_series.std() * np.sqrt(252) * 100.0), 1) if len(ret_series) > 2 else 0.0
            ann_ret = round(float(ret_series.mean() * 252.0 * 100.0), 1) if len(ret_series) > 2 else 0.0

            assets_table.append({
                "ticker": tk,
                "name": desc["name"],
                "asset_class": desc["asset_class"],
                "role": desc["role"],
                "annualized_return_pct": ann_ret,
                "annualized_volatility_pct": ann_vol,
                "active_weight_pct": active_weights.get(tk, 0.0),
                "hrp_weight_pct": hrp_weights.get(tk, 0.0),
                "max_sharpe_weight_pct": sharpe_weights.get(tk, 0.0),
                "min_cvar_weight_pct": cvar_weights.get(tk, 0.0),
                "benchmark_60_40_pct": benchmark_60_40.get(tk, 0.0),
                "static_kiss_pct": static_kiss.get(tk, 0.0),
                "live_kiss_pct": live_kiss_mapped.get(tk, 0.0),
            })

        prom_summary: Dict[str, Any] = {}
        try:
            try:
                from app.quant_engine.prometheus_systematic_engine import PrometheusSystematicEngine
            except ImportError:
                from backend.app.quant_engine.prometheus_systematic_engine import PrometheusSystematicEngine
            prom_summary = PrometheusSystematicEngine.get_summary_for_global_state()
        except Exception:
            prom_summary = {}

        payload = {
            "title": "Institutional Multi-Asset Portfolio Optimization (Riskfolio-Lib HRP & CVaR)",
            "as_of_utc": now_iso,
            "solver_engine": solver_engine,
            "macro_regime": macro_regime,
            "active_quad": active_quad,
            "liquidity_trend": liquidity_trend,
            "risk_free_rate_pct": round(rf_annual * 100.0, 2),
            "active_model": active_model,
            "regime_verdict": regime_verdict,
            "regime_explanation": regime_explanation,
            "active_weights": active_weights,
            "hrp_weights": hrp_weights,
            "max_sharpe_weights": sharpe_weights,
            "min_cvar_weights": cvar_weights,
            "benchmark_60_40": benchmark_60_40,
            "static_kiss": static_kiss,
            "live_kiss_weights": live_kiss_mapped,
            "portfolio_metrics": portfolio_metrics,
            "assets": assets_table,
            "prometheus_systematic_summary": prom_summary,
            "methodology_notes": [
                "Hierarchical Risk Parity (HRP) clusters assets into a correlation dendrogram via single linkage and allocates weights inverse to cluster variance.",
                "Regime conditioning selects between Bounded Max Sharpe (Goldilocks/Reflation + Liquidity Expansion), 95% Min-CVaR Tail Shield (Deflation/Inflation/Contraction), and balanced HRP.",
            ],
        }

        try:
            StockCompressedStore.save_macro_liquidity_payload(cache_key, payload)
        except Exception as e:
            logger.debug(f"[PortfolioOptimizer] DB cache notice: {e}")

        return payload

