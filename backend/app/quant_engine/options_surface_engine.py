"""
backend/app/quant_engine/options_surface_engine.py
==================================================
Thin compatibility shim (Phase 3 Step A1 Consolidation).
All BSM Greeks, Observable Vol Surface metrics (Zero-Mean RV Cones, 20D Spot-Vol Correlation,
25D Risk Reversal, SPX/SPY-only GEX guardrail), IBKR Payoff Structure routing, and cross-asset
options analytics now live in `backend/app/quant_engine/options_dual_clock.py`.
"""

try:
    from backend.app.quant_engine.options_dual_clock import (
        GEX_ALLOWED_TICKERS,
        OptionsAndVolatilitySurfaceEngine,
        compute_spot_vol_correlation_20d,
        compute_zero_mean_rv_cones,
        get_or_compute_dual_clock,
        recommend_ibkr_payoff_structure,
    )
except ImportError:
    from app.quant_engine.options_dual_clock import (
        GEX_ALLOWED_TICKERS,
        OptionsAndVolatilitySurfaceEngine,
        compute_spot_vol_correlation_20d,
        compute_zero_mean_rv_cones,
        get_or_compute_dual_clock,
        recommend_ibkr_payoff_structure,
    )

__all__ = [
    "GEX_ALLOWED_TICKERS",
    "OptionsAndVolatilitySurfaceEngine",
    "compute_spot_vol_correlation_20d",
    "compute_zero_mean_rv_cones",
    "get_or_compute_dual_clock",
    "recommend_ibkr_payoff_structure",
]
