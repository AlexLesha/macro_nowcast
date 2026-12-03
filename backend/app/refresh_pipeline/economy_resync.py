"""
backend/app/refresh_pipeline/economy_resync.py
==============================================
Dedicated heavy background orchestrator for full Economy Historical Data Resync.

Scope (Economy-related historical data written to Neon DB):
1. All Economy FRED Series (full history + revisions -> `macro_series`)
2. US Treasury Fiscal History (DTS TGA + MTS Outlays -> `macro_series`)
3. Global Slow Macro Denominators (ECB M2, World Bank GDP/M2/FX Reserves, IMF Debt/GDP, ABS NIIP)
4. Labor Waterfall & Service-Weighted PMI (`labor_monthly_fred_v1`, `pmi_surveys_monthly_v1`, `labor_weekly_claims_v1`)
5. VP Economic Tiers (OECD G10 CLI, BIS CB BCFI, VP FRED bundles + `vp_radar_snapshots`)
6. Global GRID Historical Records & Forecasts (`global_grid_historical_records`, `global_grid_forward_forecasts`, `global_grid_matrix_complete`)
7. CFTC Weekly COT Positioning (`cftc_cot_summary_v1` & `macro_series`)
8. Derived Macro State realignment (`raw_liquidity_engine`, `global_macro_state_master`, `scenarios_playbook_master`)

Explicitly EXCLUDED:
- Options Replay & Options Historical Backfill (`options_backfill_daily_summary`,
  `options_strike_daily_archive`, `options_daily_replay_ledger`, MarketData.app historical chains)
- Immutable SPY 2000-2025 archive (`vp_spy_immutable_archive_2000_2025`)
"""

import asyncio
import logging
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

try:
    from app.config import settings, clear_fred_series_cache
    from app.db import SessionLocal
    from app.ingestion.fred_client import FredClient
    from app.ingestion.treasury_client import TreasuryClient
    from app.ingestion.cftc_sentiment_client import CftcSentimentClient
except ImportError:
    from backend.app.config import settings, clear_fred_series_cache
    from backend.app.db import SessionLocal
    from backend.app.ingestion.fred_client import FredClient
    from backend.app.ingestion.treasury_client import TreasuryClient
    from backend.app.ingestion.cftc_sentiment_client import CftcSentimentClient

logger = logging.getLogger("macropulse.economy_resync")

EXCLUDED_OPTIONS_REPLAY_TABLES: List[str] = [
    "options_replay",
    "options_backfill_daily_summary",
    "options_strike_daily_archive",
    "options_daily_replay_ledger",
]

VP_AND_MACRO_EXTRA_FRED_SERIES: List[str] = [
    "PERMIT", "TEMPHELPS", "AWHMAN", "WPSFD49207", "M1SL", "M2SL",
    "CPIAUCSL", "INDPRO", "ICSA", "WRESBAL", "TOTBKCR", "DPSACBW027SBOG",
    "TOTLL", "WALCL", "WTREGEN", "NFCI", "BAMLH0A0HYM2", "T5YIFR",
    "DCOILWTICO", "RRPONTSYD", "T10Y2Y", "DGS3MO", "DFF", "FEDFUNDS",
    "ECBDFR", "ECBASSETSW", "JPNASSETS", "DEXUSEU", "DEXJPUS", "DTWEXBGS",
]


def build_all_economy_fred_series() -> List[str]:
    """Deduplicated master list of Economy-related FRED series (no Options Replay data)."""
    try:
        from app.quant_engine.labor_pmi_engine import (
            LABOR_MONTHLY_SERIES,
            PMI_MONTHLY_SERIES,
            LABOR_WEEKLY_SERIES,
        )
    except ImportError:
        from backend.app.quant_engine.labor_pmi_engine import (
            LABOR_MONTHLY_SERIES,
            PMI_MONTHLY_SERIES,
            LABOR_WEEKLY_SERIES,
        )

    combined = (
        list(settings.FRED_SERIES)
        + list(LABOR_MONTHLY_SERIES)
        + list(PMI_MONTHLY_SERIES)
        + list(LABOR_WEEKLY_SERIES)
        + list(VP_AND_MACRO_EXTRA_FRED_SERIES)
    )
    return list(dict.fromkeys(s.strip().upper() for s in combined if s))


class EconomyHistoricalResyncOrchestrator:
    """Singleton orchestrator running full Economy historical resync off-loop."""

    def __init__(self):
        self.status: str = "IDLE"  # IDLE, RUNNING, COMPLETED, FAILED
        self.stage: str = "Ready"
        self.progress_pct: int = 0
        self.message: str = "Idle"
        self.started_at: Optional[datetime] = None
        self.completed_at: Optional[datetime] = None
        self.error: Optional[str] = None
        self.summary: Optional[Dict[str, Any]] = None
        self.logs: List[str] = []
        self._task: Optional[asyncio.Task] = None

    def _log(self, stage: str, pct: int, msg: str) -> None:
        self.stage = stage
        self.progress_pct = pct
        self.message = msg
        stamp = datetime.now(timezone.utc).strftime("%H:%M:%S")
        self.logs.append(f"[{stamp}][{pct}%] {msg}")
        if len(self.logs) > 40:
            self.logs = self.logs[-40:]

    def get_status(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "stage": self.stage,
            "progress_pct": self.progress_pct,
            "message": self.message,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
            "error": self.error,
            "summary": self.summary,
            "logs": self.logs[-15:],
        }

    def trigger(self) -> Dict[str, Any]:
        """Launches non-blocking full Economy historical resync (single-flight)."""
        if self.status == "RUNNING" and self._task and not self._task.done():
            elapsed = (
                (datetime.now(timezone.utc) - self.started_at).total_seconds()
                if self.started_at
                else 0.0
            )
            if elapsed > 600.0:
                logger.warning(f"[EconomyResync] Stale task ({elapsed:.1f}s) detected; cancelling.")
                try:
                    self._task.cancel()
                except Exception:
                    pass
            else:
                return {
                    **self.get_status(),
                    "trigger_result": "already_running",
                }

        self.status = "RUNNING"
        self.started_at = datetime.now(timezone.utc)
        self.completed_at = None
        self.error = None
        self.summary = None
        self.logs = []
        self._log("initializing", 2, "Starting Economy Historical Data Resync (Options Replay excluded)...")
        self._task = asyncio.create_task(self._run_async())

        return {
            **self.get_status(),
            "trigger_result": "started",
        }

    def _step_fred_full(self) -> Dict[str, Any]:
        clear_fred_series_cache()
        series_list = build_all_economy_fred_series()
        with SessionLocal() as db:
            res = FredClient().ingest_all_series(
                db,
                series_list=series_list,
                limit_records=None,
                force=True,
                full_historical_resync=True,
            )
        updated_series = sum(1 for v in res.values() if v and v > 0)
        total_rows_written = sum(int(v or 0) for v in res.values())
        return {
            "series_checked": len(series_list),
            "series_updated": updated_series,
            "rows_upserted": total_rows_written,
        }

    def _step_treasury_full(self) -> Dict[str, int]:
        with SessionLocal() as db:
            return TreasuryClient().ingest_treasury_data(
                db,
                force=True,
                full_historical_resync=True,
            )

    def _step_slow_macro_denominators(self) -> Dict[str, Any]:
        try:
            from app.quant_engine.liquidity_engine import LiquidityEngine
        except ImportError:
            from backend.app.quant_engine.liquidity_engine import LiquidityEngine
        slow = LiquidityEngine._fetch_slow_global_macro_denominators(force_refresh=True)
        return {
            "imf_countries": len((slow or {}).get("imf_debt_pct_gdp", {})),
            "wb_countries": len((slow or {}).get("wb_broad_money", {})),
            "has_ecb_m2": bool((slow or {}).get("ecb_m2")),
            "has_abs_niip": bool((slow or {}).get("abs_aus_niip")),
        }

    def _step_labor_pmi(self) -> Dict[str, Any]:
        try:
            from app.quant_engine.labor_pmi_engine import LaborAndPMIEngine
        except ImportError:
            from backend.app.quant_engine.labor_pmi_engine import LaborAndPMIEngine
        payload = LaborAndPMIEngine.build_labor_pmi_payload(force_refresh=True)
        return {
            "status": (payload or {}).get("status", "ok"),
            "composite_pmi": ((payload or {}).get("pmi_scorecard") or {}).get("composite_pmi_equiv"),
        }

    def _step_vp_economic_tiers(self) -> Dict[str, Any]:
        try:
            from app.quant_engine.vp_engine import VPEngine
        except ImportError:
            from backend.app.quant_engine.vp_engine import VPEngine
        _, fred_tiers = VPEngine._fetch_fred_tiered(force_slow_refresh=True)
        cli = VPEngine.get_oecd_g10_cli(force_refresh=True)
        bcfi = VPEngine.get_global_cb_bcfi(force_refresh=True)
        vp_payload = VPEngine.compute_full_vp_payload(force_slow_refresh=False)
        return {
            "fred_tiers": fred_tiers,
            "oecd_countries": len((cli or {}).get("countries", [])),
            "bis_banks": len((bcfi or {}).get("banks", [])),
            "macro_risk_score": ((vp_payload or {}).get("macro_risk") or {}).get("score"),
        }

    def _step_global_grid(self) -> Dict[str, Any]:
        try:
            from app.quant_engine.global_grid_engine import GlobalGridEngine
        except ImportError:
            from backend.app.quant_engine.global_grid_engine import GlobalGridEngine
        grid = GlobalGridEngine.build_global_grid_payload(force_refresh=True, resync_history=True)
        return {
            "historical_records": ((grid or {}).get("backtest_analytics") or {}).get("total_historical_evaluations"),
            "forecasts_countries": len((grid or {}).get("country_trajectories", {})),
        }

    def _step_cftc_and_state(self) -> Dict[str, Any]:
        try:
            from app.quant_engine.liquidity_allocation_service import LiquidityAllocationService
            from app.quant_engine.liquidity_engine import LiquidityEngine
            from app.quant_engine.global_macro_state import GlobalMacroStateManager
            from app.quant_engine.scenarios_engine import ScenariosEngine
        except ImportError:
            from backend.app.quant_engine.liquidity_allocation_service import LiquidityAllocationService
            from backend.app.quant_engine.liquidity_engine import LiquidityEngine
            from backend.app.quant_engine.global_macro_state import GlobalMacroStateManager
            from backend.app.quant_engine.scenarios_engine import ScenariosEngine

        cftc_items = LiquidityAllocationService.get_cftc_cached(force_refresh=True)
        cftc_written = 0
        if cftc_items:
            with SessionLocal() as db:
                cftc_written = CftcSentimentClient().ingest_cftc_sentiment(
                    db,
                    benchmarks=cftc_items,
                    full_historical_resync=True,
                )

        clear_fred_series_cache()
        liq_suite = LiquidityEngine.build_complete_liquidity_payload(force_refresh=True)
        gms = GlobalMacroStateManager.get_global_macro_state(force_refresh=True, liq_suite=liq_suite)
        ScenariosEngine.build_scenarios_payload(force=True)
        return {
            "cftc_contracts_written": cftc_written,
            "net_liquidity_usd_bn": ((gms or {}).get("liquidity") or {}).get("net_liquidity_usd_bn"),
        }

    async def _run_async(self) -> None:
        t0 = time.perf_counter()
        step_results: Dict[str, Any] = {}
        try:
            self._log("fred_history", 10, "Step 1/7: Resyncing full Economy FRED series & historical revisions...")
            step_results["fred"] = await asyncio.wait_for(asyncio.to_thread(self._step_fred_full), timeout=180.0)

            self._log("treasury_history", 28, "Step 2/7: Resyncing US Treasury DTS TGA & MTS fiscal history...")
            step_results["treasury"] = await asyncio.wait_for(asyncio.to_thread(self._step_treasury_full), timeout=60.0)

            self._log("slow_denominators", 42, "Step 3/7: Resyncing ECB M2, World Bank GDP/FX Reserves, IMF Debt/GDP & ABS NIIP...")
            step_results["slow_denominators"] = await asyncio.wait_for(asyncio.to_thread(self._step_slow_macro_denominators), timeout=60.0)

            self._log("labor_pmi", 56, "Step 4/7: Resyncing Labor Waterfall & Service-Weighted PMI surveys...")
            step_results["labor_pmi"] = await asyncio.wait_for(asyncio.to_thread(self._step_labor_pmi), timeout=60.0)

            self._log("vp_economic", 70, "Step 5/7: Resyncing OECD G10 CLI, BIS CB Policy Rates & VP Economic Tiers...")
            step_results["vp_economic"] = await asyncio.wait_for(asyncio.to_thread(self._step_vp_economic_tiers), timeout=90.0)

            self._log("global_grid", 84, "Step 6/7: Resyncing Global GRID 18-country historical matrix & forecasts...")
            step_results["global_grid"] = await asyncio.wait_for(asyncio.to_thread(self._step_global_grid), timeout=60.0)

            self._log("macro_state", 94, "Step 7/7: Resyncing CFTC COT & aligning Global Macro State / Scenarios...")
            step_results["cftc_and_state"] = await asyncio.wait_for(asyncio.to_thread(self._step_cftc_and_state), timeout=90.0)

            elapsed = round(time.perf_counter() - t0, 2)
            self.summary = {
                "elapsed_seconds": elapsed,
                "steps": step_results,
                "excluded": EXCLUDED_OPTIONS_REPLAY_TABLES,
            }
            self.status = "COMPLETED"
            self.completed_at = datetime.now(timezone.utc)
            self._log(
                "completed",
                100,
                f"Economy Historical Resync completed in {elapsed}s (Options Replay excluded).",
            )
        except asyncio.CancelledError:
            self.status = "FAILED"
            self.error = "Resync cancelled."
            self._log("cancelled", self.progress_pct, "Economy Historical Resync cancelled.")
        except Exception as e:
            logger.error(f"[EconomyResync] Error during Economy historical resync: {e}", exc_info=True)
            self.status = "FAILED"
            self.error = str(e)
            self._log("error", self.progress_pct, f"Economy Historical Resync failed: {e}")


economy_resync_orchestrator = EconomyHistoricalResyncOrchestrator()
