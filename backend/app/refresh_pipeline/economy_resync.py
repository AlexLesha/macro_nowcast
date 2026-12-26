"""
backend/app/refresh_pipeline/economy_resync.py
==============================================
Dedicated heavy background orchestrator for full Economy Historical Data Resync.

Consolidated Zero-Duplicate Execution (8 Stages):
1. All Economy FRED Series (full history + revisions -> `macro_series`, single pass incl. Labor/PMI/VP/NCBEILQ027S)
2. US Treasury Fiscal History (DTS TGA + MTS Outlays -> `macro_series`)
3. Global Slow Macro Denominators (ECB M2, World Bank GDP/M2/FX Reserves, IMF Debt/GDP, ABS NIIP)
4. Labor Waterfall & Service-Weighted PMI (rebuilt from freshly committed `macro_series` DB rows; 0 duplicate FRED downloads)
5. VP Economic Tiers (VP FRED bundles from DB, OECD G10 CLI, BIS CB BCFI, SEC EDGAR Capital Cycle 3.0 + `vp_radar_snapshots`)
6. Global GRID Historical Records & Forecasts (`global_grid_historical_records`, `global_grid_forward_forecasts`, `global_grid_matrix_complete`)
7. Buybacks Macro GDP Denominators, Quarterly Benchmarks & Aggregates (`buyback_benchmark_quarters`, `buyback_quarterly_aggregates`)
8. CFTC COT + Commodities Weekly EIA/CFTC + Derived Macro State (`raw_liquidity_engine`, `global_macro_state_master`, `scenarios_playbook_master`)

Explicitly EXCLUDED:
- Options Replay & Options Historical Backfill (`options_backfill_daily_summary`,
  `options_strike_daily_archive`, `options_daily_replay_ledger`, MarketData.app historical chains)
- Immutable SPY 2000-2025 / Cross-Asset 2010-2025 archives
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
    "NCBEILQ027S", "CE16OV", "CIVPART", "CP", "Y001RC1Q027SBEA",
    "AMTMUO", "NEWORDER", "PPICRM", "PPIITM", "TLMFGCONS", "TLPWRCONS",
    "CAPUTLG335S", "MNFCTRIRSA", "PCU4831114831115", "PCU484121484121", "ADXDNO", "IPG3344S",
    "WEI", "STLFSI4", "DGS30",
    "SOFR", "IORB", "GDP", "BAMLC0A0CM",
    "QCNPAM770A", "QXMPAM770A",
    # Market-settled FX, credit effective yields, CB/interbank rates, productivity & JOLTS (single-pass DB hydration)
    "DEXCHUS", "DEXUSAL", "BAMLH0A0HYM2EY", "BAMLC0A0CMEY", "USEPUINDXD",
    "ULCNFB", "OPHNFB", "JTS1000JOR", "JTS1000HIR", "CLF16OV", "MANEMP",
    "USCONS", "CMRMTSPL", "A091RC1Q027SBEA", "W006RC1Q027SBEA",
    "USALOLITOAASTSAM", "DEULOLITOAASTSAM", "FRALOLITOAASTSAM", "GBRLOLITOAASTSAM",
    "JPNLOLITOAASTSAM", "CANLOLITOAASTSAM", "AUSLOLITOAASTSAM", "CHNLOLITOAASTSAM",
    "BRALOLITOAASTSAM", "INDLOLITOAASTSAM",
    "IRSTCB01GBM156N", "IRSTCI01JPM156N", "IRSTCB01CAM156N", "IRSTCB01AUM156N",
    "IR3TIB01EZM156N", "IR3TIB01JPM156N",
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
        clear_fred_series_cache()
        updated_series = sum(1 for v in res.values() if v and v > 0)
        total_rows_written = sum(int(v or 0) for v in res.values())
        return {
            "series_checked": len(series_list),
            "series_updated": updated_series,
            "rows_upserted": total_rows_written,
        }

    def _step_treasury_full(self) -> Dict[str, Any]:
        with SessionLocal() as db:
            tr_res = TreasuryClient().ingest_treasury_data(
                db,
                force=True,
                full_historical_resync=True,
            )
        tbill_len = 0
        try:
            try:
                from app.quant_engine.liquidity_engine import LiquidityEngine
            except ImportError:
                from backend.app.quant_engine.liquidity_engine import LiquidityEngine
            tbill_series = LiquidityEngine._fetch_live_tbill_share_history(force_refresh=True)
            tbill_len = len(tbill_series or [])
        except Exception:
            pass
        if isinstance(tr_res, dict):
            return {**tr_res, "mspd_tbill_share_months": tbill_len}
        return {"rows_written": tr_res, "mspd_tbill_share_months": tbill_len}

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
        # Hydrate directly from freshly updated `macro_series` DB rows (0 duplicate FRED downloads)
        payload = LaborAndPMIEngine.build_labor_pmi_payload(force_refresh=True, force_network=False)
        return {
            "status": (payload or {}).get("status", "ok"),
            "composite_pmi": ((payload or {}).get("pmi_structure") or {}).get("composite_pmi_equiv"),
        }

    def _step_vp_economic_tiers(self) -> Dict[str, Any]:
        try:
            from app.quant_engine.vp_engine import VPEngine
        except ImportError:
            from backend.app.quant_engine.vp_engine import VPEngine
        # Hydrate VP FRED bundles from Step 1 DB rows (0 duplicate FRED HTTP calls),
        # refresh slow OECD CLI, BIS CB BCFI, and SEC EDGAR Capital Cycle, then compute VP once.
        _, fred_tiers = VPEngine._fetch_fred_tiered(force_slow_refresh=True, force_network=False)
        cli = VPEngine.get_oecd_g10_cli(force_refresh=True)
        bcfi = VPEngine.get_global_cb_bcfi(force_refresh=True)
        capcycle = VPEngine.refresh_sector_capcycle_cache()
        vp_payload = VPEngine.compute_full_vp_payload(force_slow_refresh=False)
        return {
            "fred_tiers": fred_tiers,
            "oecd_countries": len((cli or {}).get("countries", [])),
            "bis_banks": len((bcfi or {}).get("banks", [])),
            "capcycle_sectors": len(capcycle or {}),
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

    def _step_buybacks_economy_denominators(self) -> Dict[str, Any]:
        try:
            from app.quant_engine.buybacks_engine import (
                _fetch_country_gdp_sync,
                _fetch_benchmarks_and_fx_sync,
                _recompute_aggregates_sync,
            )
        except ImportError:
            from backend.app.quant_engine.buybacks_engine import (
                _fetch_country_gdp_sync,
                _fetch_benchmarks_and_fx_sync,
                _recompute_aggregates_sync,
            )
        gdp_data = _fetch_country_gdp_sync(force=True, force_fred_network=False)
        bm_map, _ = _fetch_benchmarks_and_fx_sync(force=True)
        agg_cnt = _recompute_aggregates_sync(gdp_data)
        return {
            "benchmark_quarters": len(bm_map or {}),
            "aggregates_recomputed": agg_cnt,
        }

    def _step_cftc_and_state(self) -> Dict[str, Any]:
        try:
            from app.quant_engine.liquidity_allocation_service import LiquidityAllocationService
            from app.quant_engine.liquidity_engine import LiquidityEngine
            from app.quant_engine.global_macro_state import GlobalMacroStateManager
            from app.quant_engine.scenarios_engine import ScenariosEngine
            from app.quant_engine.prometheus_systematic_engine import PrometheusSystematicEngine
        except ImportError:
            from backend.app.quant_engine.liquidity_allocation_service import LiquidityAllocationService
            from backend.app.quant_engine.liquidity_engine import LiquidityEngine
            from backend.app.quant_engine.global_macro_state import GlobalMacroStateManager
            from backend.app.quant_engine.scenarios_engine import ScenariosEngine
            from backend.app.quant_engine.prometheus_systematic_engine import PrometheusSystematicEngine

        cftc_client = CftcSentimentClient()
        # Fetch 156W master ONCE and reuse; avoid duplicate overlapping Socrata pulls
        cftc_156w_cnt = 0
        try:
            cftc_156w_res = cftc_client.fetch_156w_master_summary(force_refresh=True, force_network=True)
            cftc_156w_cnt = len((cftc_156w_res or {}).get("items") or [])
        except Exception as cftc_156_err:
            logger.debug(f"[EconomyResync] CFTC 156w master sync notice: {cftc_156_err}")
        cftc_items = LiquidityAllocationService.get_cftc_cached(force_refresh=False)
        cftc_written = 0
        if cftc_items:
            with SessionLocal() as db:
                cftc_written = cftc_client.ingest_cftc_sentiment(
                    db,
                    benchmarks=cftc_items,
                    full_historical_resync=True,
                )
        try:
            cftc_client.fetch_disaggregated_and_tff_summary(force_refresh=False, force_network=False)
        except Exception as cftc_ext_err:
            logger.debug(f"[EconomyResync] CFTC Disagg/TFF sync notice: {cftc_ext_err}")

        clear_fred_series_cache()
        liq_suite = LiquidityEngine.build_complete_liquidity_payload(force_refresh=True)
        prom_payload = PrometheusSystematicEngine.build_full_payload(force_refresh=True, force_network=False)
        gms = GlobalMacroStateManager.get_global_macro_state(force_refresh=True, liq_suite=liq_suite)
        # Hydrate CrossAssetAlphaEngine strictly from freshly committed DB rows BEFORE updating summary export / Trade Ideas 2
        caa_dislocations = 0
        try:
            try:
                from app.quant_engine.cross_asset_alpha_engine import CrossAssetAlphaEngine
            except ImportError:
                from backend.app.quant_engine.cross_asset_alpha_engine import CrossAssetAlphaEngine
            caa_res = CrossAssetAlphaEngine.build_payload(
                force_refresh=True, force_network=False, precomputed_gms=gms
            )
            caa_dislocations = int(((caa_res or {}).get("summary_strip") or {}).get("top_dislocations_count", 0))
            if isinstance(caa_res, dict) and caa_res.get("summary_strip"):
                gms["cross_asset_alpha"] = dict(caa_res["summary_strip"])
        except Exception as caa_err:
            logger.debug(f"[EconomyResync] CrossAssetAlpha hydrate notice: {caa_err}")

        leading_score = None
        try:
            try:
                from app.quant_engine.leading_alpha_synthesizer import LeadingAlphaSynthesizer
            except ImportError:
                from backend.app.quant_engine.leading_alpha_synthesizer import LeadingAlphaSynthesizer
            lead_res = LeadingAlphaSynthesizer.build_leading_payload(force_refresh=True)
            if isinstance(lead_res, dict):
                leading_score = lead_res.get("master_leading_composite")
                gms["leading_indicators"] = LeadingAlphaSynthesizer.get_summary_for_global_state(precomputed=lead_res)
        except Exception as lead_err:
            logger.debug(f"[EconomyResync] LeadingAlphaSynthesizer hydrate notice: {lead_err}")

        try:
            GlobalMacroStateManager.set_atomic_state(gms)
        except Exception:
            pass
        ScenariosEngine.build_scenarios_payload(force=True)
        ti2_total = 0
        try:
            try:
                from app.quant_engine.trade_ideas_2_engine import TradeIdeas2Engine
            except ImportError:
                from backend.app.quant_engine.trade_ideas_2_engine import TradeIdeas2Engine
            ti2_res = TradeIdeas2Engine.build_payload(force_refresh=True, force_network=False)
            ti2_total = ((ti2_res or {}).get("counts") or {}).get("total", 0)
        except Exception as ti2_err:
            logger.debug(f"[EconomyResync] TradeIdeas2 hydrate notice: {ti2_err}")
        try:
            try:
                from app.quant_engine.command_summary_engine import CommandSummaryEngine
            except ImportError:
                from backend.app.quant_engine.command_summary_engine import CommandSummaryEngine
            CommandSummaryEngine.invalidate_cache()
        except Exception:
            pass
        return {
            "cftc_contracts_written": cftc_written,
            "cftc_156w_contracts": cftc_156w_cnt,
            "net_liquidity_usd_bn": ((gms or {}).get("liquidity") or {}).get("net_liquidity_usd_bn"),
            "prometheus_regime": ((prom_payload or {}).get("prometheus_signals") or {}).get("dominant_8_regime"),
            "cross_asset_dislocations": caa_dislocations,
            "trade_ideas_2_count": ti2_total,
        }

    async def _step_commodities_slow_cache(self) -> Dict[str, Any]:
        try:
            from app.quant_engine.commodities_engine import CommoditiesAndAlternativesEngine
        except ImportError:
            from backend.app.quant_engine.commodities_engine import CommoditiesAndAlternativesEngine
        res = await CommoditiesAndAlternativesEngine.refresh_slow_eia_cftc_cache()
        harvest_info: Dict[str, Any] = {}
        try:
            try:
                from app.quant_engine.archive_signal_harvester import persist_commodities_harvest_feed_async
            except ImportError:
                from backend.app.quant_engine.archive_signal_harvester import persist_commodities_harvest_feed_async
            with SessionLocal() as db:
                harvest_info = await persist_commodities_harvest_feed_async(db)
        except Exception as ch_err:
            logger.debug(f"[EconomyResync] Commodities harvest persist notice: {ch_err}")
        return {
            "eia_keys": len((res or {}).get("eia_live", {})),
            "cftc_keys": len((res or {}).get("cftc_map", {})),
            "harvest_feed": harvest_info,
        }

    def _step_capital_flows_sync(self) -> Dict[str, Any]:
        """
        Stage 10: Seed/verify `etf_universe_registry`, run weekly staleness check on
        constituent weights, compute Capital Flow snapshot, and persist daily
        workstation ledgers. Explicitly excludes Options Replay tables.
        """
        try:
            from app.ingestion.institutional_etf_client import (
                InstitutionalEtfClient,
                seed_etf_universe_registry_if_empty,
            )
            from app.quant_engine.capital_flows_rotation_engine import CapitalFlowsRotationEngine
            from app.quant_engine.capital_flows_workstation_engine import CapitalFlowsWorkstationEngine
        except ImportError:
            from backend.app.ingestion.institutional_etf_client import (
                InstitutionalEtfClient,
                seed_etf_universe_registry_if_empty,
            )
            from backend.app.quant_engine.capital_flows_rotation_engine import CapitalFlowsRotationEngine
            from backend.app.quant_engine.capital_flows_workstation_engine import CapitalFlowsWorkstationEngine

        with SessionLocal() as db:
            seeded = seed_etf_universe_registry_if_empty(db)
            gics_seeded = False
            try:
                try:
                    from app.db.gics_seed import seed_gics_industries
                except ImportError:
                    from backend.app.db.gics_seed import seed_gics_industries
                seed_gics_industries(db)
                gics_seeded = True
            except Exception as g_err:
                logger.debug(f"[EconomyResync] GICS seed check notice: {g_err}")
            weight_res = InstitutionalEtfClient.sync_constituent_weights_if_due(db)
            snap = CapitalFlowsRotationEngine.compute_and_persist_snapshot(db)
            ledgers = CapitalFlowsWorkstationEngine.persist_daily_workstation_ledgers(db)
        return {
            "registry_seeded": seeded,
            "gics_seeded": gics_seeded,
            "weights_updated": (weight_res or {}).get("etfs_updated", 0),
            "rotation_regime": (snap or {}).get("rotation_regime"),
            "ledgers": ledgers,
        }

    async def _run_async(self) -> None:
        t0 = time.perf_counter()
        step_results: Dict[str, Any] = {}
        try:
            self._log("fred_history", 10, "Step 1/9: Resyncing full Economy FRED series & historical revisions...")
            step_results["fred"] = await asyncio.wait_for(asyncio.to_thread(self._step_fred_full), timeout=180.0)

            self._log("treasury_history", 20, "Step 2/9: Resyncing US Treasury DTS TGA & MTS fiscal history...")
            step_results["treasury"] = await asyncio.wait_for(asyncio.to_thread(self._step_treasury_full), timeout=60.0)

            self._log("slow_denominators", 30, "Step 3/9: Resyncing ECB M2, World Bank GDP/FX Reserves, IMF Debt/GDP & ABS NIIP...")
            step_results["slow_denominators"] = await asyncio.wait_for(asyncio.to_thread(self._step_slow_macro_denominators), timeout=60.0)

            self._log("labor_pmi", 40, "Step 4/9: Rebuilding Labor Waterfall & Service-Weighted PMI from DB...")
            step_results["labor_pmi"] = await asyncio.wait_for(asyncio.to_thread(self._step_labor_pmi), timeout=60.0)

            self._log("vp_economic", 52, "Step 5/9: Resyncing OECD G10 CLI, BIS CB Policy Rates, SEC Capital Cycle & VP Tiers...")
            step_results["vp_economic"] = await asyncio.wait_for(asyncio.to_thread(self._step_vp_economic_tiers), timeout=120.0)

            self._log("global_grid", 64, "Step 6/9: Resyncing Global GRID 18-country historical matrix & forecasts...")
            step_results["global_grid"] = await asyncio.wait_for(asyncio.to_thread(self._step_global_grid), timeout=60.0)

            self._log("buybacks_economy", 74, "Step 7/9: Resyncing Buybacks World Bank/FRED GDP & quarterly benchmarks...")
            step_results["buybacks_economy"] = await asyncio.wait_for(asyncio.to_thread(self._step_buybacks_economy_denominators), timeout=90.0)

            self._log("capital_flows", 84, "Step 8/9: Verifying ETF Registry, weekly weights & Capital Flows workstation ledgers...")
            try:
                step_results["capital_flows"] = await asyncio.wait_for(asyncio.to_thread(self._step_capital_flows_sync), timeout=90.0)
            except Exception as cf_err:
                logger.warning(f"[EconomyResync] Capital Flows stage notice: {cf_err}")
                step_results["capital_flows"] = {"status": "PARTIAL", "error": str(cf_err)}

            self._log("cftc_commodities_state", 93, "Step 9/9: Resyncing CFTC COT, EIA inventories & aligning Global Macro State...")
            step_results["commodities_slow"] = await asyncio.wait_for(self._step_commodities_slow_cache(), timeout=45.0)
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
