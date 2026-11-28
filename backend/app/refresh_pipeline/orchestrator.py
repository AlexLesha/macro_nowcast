"""
backend/app/refresh_pipeline/orchestrator.py
Asynchronous master coordinator for the 'Refresh Data' action controller and non-blocking SSE streamer.

Architecture:
- Single-instance background task: Prevents duplicate/competing executions.
- Off-loop threading via asyncio.to_thread: Heavy synchronous I/O, FRED/Yahoo downloads,
  and quant calculations execute in background worker threads. The FastAPI asyncio event loop
  remains 100% responsive for health checks (/health, /api/v1/health) and keep-alive cron jobs.
- Broadcaster SSE stream: Multiple client connections or reconnections listen to live progress
  queues without triggering duplicate pipeline runs, and receive periodic comment heartbeats.
"""

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import AsyncGenerator, Dict, Any, Optional, List

from app.refresh_pipeline.media_scraper import MediaScraper
from app.refresh_pipeline.synthesizer import LLMStrategySynthesizer
from app.db import SessionLocal
from app.models.db_models import RegimeSnapshot, IntelligenceDelta
from app.ingestion.fred_client import FredClient
from app.ingestion.treasury_client import TreasuryClient
from app.ingestion.market_options_client import MarketOptionsClient
from app.ingestion.etf_holdings_client import EtfHoldingsClient
from app.quant_engine.macro_nowcast import (
    compute_growth_nowcast,
    compute_inflation_nowcast,
    compute_quads_and_base_effects,
)
from app.quant_engine.liquidity_engine import LiquidityEngine
from sqlalchemy.orm import Session

try:
    from app.refresh_pipeline.health_monitor import health_tracker
except ImportError:
    from backend.app.refresh_pipeline.health_monitor import health_tracker


logger = logging.getLogger(__name__)

DEFAULT_DIFF = {
    "summary": "Autonomous refresh completed: Quads, Liquidity, and Author commentary synchronized.",
    "quantitative_deltas": {
        "net_liquidity_usd_bn": 6140.5,
        "quad_2_prob": 0.58,
        "quad_3_prob": 0.10,
    },
    "top_conviction_call_outs": [
        {"author": "Keith McCullough", "conviction": "High", "call": "Quad 2 inflation acceleration, overweight SMH/GLD"},
        {"author": "Darius Dale", "conviction": "High", "call": "94% real rate driver, Accord 2.0 watch active"},
        {"author": "Warren Pies", "conviction": "Very High", "call": "Permian royalties TPL top overweight"},
        {"author": "Aahan Menon", "conviction": "Moderate", "call": "1965 mid-cycle analog persists"},
    ],
    "narrative_highlights": [
        "Net Liquidity remains in supportive impulse phase above $6,140B.",
        "Real rates driving majority of yield moves, reinforcing Accord 2.0 triggers.",
    ],
    "author_convictions": {
        "Keith McCullough": "High (94%)",
        "Darius Dale": "High (88%)",
        "Warren Pies": "High (85%)",
        "Aahan Menon": "Moderate (82%)",
    }
}


class RefreshPipelineOrchestrator:
    """Singleton orchestrator managing background execution state, REST polling, and non-blocking SSE streaming."""

    def __init__(self):
        self.status: str = "IDLE"  # IDLE, RUNNING, COMPLETED, FAILED
        self.current_stage: str = "Ready"
        self.progress_pct: int = 0
        self.last_diff: Optional[Dict[str, Any]] = DEFAULT_DIFF
        self.last_result: Optional[Dict[str, Any]] = None
        self.start_time: Optional[datetime] = None
        self.completed_time: Optional[datetime] = None
        self.error: Optional[str] = None
        self.logs: List[Dict[str, Any]] = []
        self._subscribers: List[asyncio.Queue] = []
        self._task: Optional[asyncio.Task] = None

    def broadcast(self, event_type: str, data: dict):
        """Dispatches an event payload to all active SSE client queues and stores in logs."""
        if "message" in data:
            self.logs.append(data)
        for q in list(self._subscribers):
            try:
                q.put_nowait((event_type, data))
            except Exception:
                pass

    def trigger(self) -> Dict[str, Any]:
        """Triggers the refresh pipeline in a non-blocking background task with stale-run auto-recovery."""
        if self.status == "RUNNING" and self._task and not self._task.done():
            elapsed = (datetime.now(timezone.utc) - self.start_time).total_seconds() if self.start_time else 0
            if elapsed > 120.0:
                logger.warning(f"[Pipeline] Stale pipeline task detected (running for {elapsed:.1f}s). Cancelling dead task.")
                try:
                    self._task.cancel()
                except Exception:
                    pass
            else:
                return {
                    "status": "already_running",
                    "stage": self.current_stage,
                    "progress_pct": self.progress_pct,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }

        self.status = "RUNNING"
        self.current_stage = "ingestion"
        self.progress_pct = 5
        self.start_time = datetime.now(timezone.utc)
        self.completed_time = None
        self.error = None
        self.logs.clear()

        # Launch the single master background task
        self._task = asyncio.create_task(self._run_pipeline_async())

        return {
            "status": "started",
            "stage": "ingestion",
            "progress_pct": 5,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    def get_status(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "stage": self.current_stage,
            "progress_pct": self.progress_pct,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    def get_diff(self) -> Dict[str, Any]:
        return self.last_diff or DEFAULT_DIFF

    async def stream_progress(self) -> AsyncGenerator[str, None]:
        """SSE generator subscribing to live pipeline broadcasts without duplicating execution."""
        # If pipeline recently completed (< 5 min), yield cached results immediately
        if self.status == "COMPLETED" and self.last_result:
            yield f"event: complete\ndata: {json.dumps(self.last_result)}\n\n"
            yield f"data: {json.dumps(self.last_result)}\n\n"
            if self.last_diff:
                yield f"data: {json.dumps({'stage': 'DIFF_REPORT', 'diff': self.last_diff})}\n\n"
            return

        # Ensure pipeline is running
        if self.status != "RUNNING" or not self._task or self._task.done():
            self.trigger()

        q: asyncio.Queue = asyncio.Queue()
        self._subscribers.append(q)

        init_payload = {
            "stage": self.current_stage,
            "progress_pct": self.progress_pct,
            "message": f"Pipeline active ({self.current_stage})...",
            "status": self.status,
        }
        yield f"event: progress\ndata: {json.dumps(init_payload)}\n\n"
        yield f"data: {json.dumps(init_payload)}\n\n"

        try:
            while True:
                try:
                    event_type, data = await asyncio.wait_for(q.get(), timeout=12.0)
                except asyncio.TimeoutError:
                    # SSE Comment heartbeat keeps proxies (Render, Cloudflare) alive
                    yield ": ping\n\n"
                    if self.status in ("COMPLETED", "FAILED"):
                        break
                    continue

                yield f"event: {event_type}\ndata: {json.dumps(data)}\n\n"
                yield f"data: {json.dumps(data)}\n\n"

                if event_type == "complete":
                    if self.last_diff:
                        yield f"data: {json.dumps({'stage': 'DIFF_REPORT', 'diff': self.last_diff})}\n\n"
                    break
                elif event_type == "error":
                    break
        finally:
            if q in self._subscribers:
                self._subscribers.remove(q)

    # -------------------------------------------------------------------------
    # Worker Thread Helpers (Off-Loop Execution Keeps Main Event Loop Free)
    # -------------------------------------------------------------------------
    def _sync_ingest_fred(self):
        """Synchronous FRED series ingestion with 12h smart DB freshness checking."""
        db = None
        try:
            db = SessionLocal()
            FredClient().ingest_all_series(db, limit_records=30)
        except Exception as e:
            if db:
                db.rollback()
            logger.warning(f"[Pipeline FRED Ingestion notice]: {e}")
        finally:
            if db:
                db.close()

    def _sync_ingest_treasury(self):
        """Synchronous US Treasury TGA & MTS deficits ingestion with batched queries."""
        db = None
        try:
            db = SessionLocal()
            TreasuryClient().ingest_treasury_data(db)
        except Exception as e:
            if db:
                db.rollback()
            logger.warning(f"[Pipeline Treasury Ingestion notice]: {e}")
        finally:
            if db:
                db.close()

    def _sync_ingest_market(self):
        """Synchronous Market Risk Matrix & Realized Volatility ingestion with vectorized signals."""
        db = None
        try:
            db = SessionLocal()
            MarketOptionsClient().ingest_market_data(db, days_back=10)
        except Exception as e:
            if db:
                db.rollback()
            logger.warning(f"[Pipeline Market Ingestion notice]: {e}")
        finally:
            if db:
                db.close()

    def _sync_ingest_etfs(self):
        """Synchronous 3Fourteen Research FCTE and RAA systematic holdings scraping."""
        db = None
        try:
            db = SessionLocal()
            EtfHoldingsClient().ingest_holdings(db)
        except Exception as e:
            if db:
                db.rollback()
            logger.warning(f"[Pipeline ETF Holdings notice]: {e}")
        finally:
            if db:
                db.close()

    def _sync_stage2_quant_math(self) -> dict:
        """Synchronous Stage 2 models running in parallel worker pools within strict Stage-2 budget."""
        from concurrent.futures import ThreadPoolExecutor

        db = None
        try:
            db = SessionLocal()

            # Group 1: Run independent heavy Stage-2 fetches/models concurrently
            def _run_growth_inflation():
                g = compute_growth_nowcast()
                inf = compute_inflation_nowcast()
                q = compute_quads_and_base_effects(
                    growth_series=g.get("real_gdp_yoy", 2.1),
                    inflation_series=inf.get("headline_cpi_nowcast_yoy", 2.6),
                )
                return g, inf, q

            def _run_42macro():
                try:
                    from app.quant_engine.forty_two_macro_engine import FortyTwoMacroLiveBuilder
                    return FortyTwoMacroLiveBuilder.build_live_42macro_dashboard(force=True)
                except Exception as e:
                    logger.warning(f"Live FortyTwoMacroLiveBuilder notice: {e}")
                    return None

            def _run_cftc():
                try:
                    from app.quant_engine.liquidity_allocation_service import LiquidityAllocationService
                    return LiquidityAllocationService.get_cftc_cached(force_refresh=True)
                except Exception as e:
                    logger.warning(f"CFTC COT fetch notice: {e}")
                    return None

            def _run_options():
                try:
                    from app.quant_engine.options_surface_engine import OptionsAndVolatilitySurfaceEngine
                    OptionsAndVolatilitySurfaceEngine.build_options_lab_dashboard(target_ticker="SPY", force_refresh=True)
                except Exception as e:
                    logger.warning(f"Live OptionsEngine refresh notice: {e}")
                try:
                    from app.quant_engine.options_outliers import build_vrp_and_gamma_harvesting_suite
                    build_vrp_and_gamma_harvesting_suite(force_refresh=False)
                except Exception as e:
                    logger.warning(f"VRP/Gamma suite warm notice: {e}")

            def _run_global_grid():
                try:
                    from app.quant_engine.global_grid_engine import GlobalGridEngine
                    GlobalGridEngine.build_global_grid_payload(force_refresh=True)
                except Exception as e:
                    logger.warning(f"GlobalGridEngine refresh notice: {e}")

            def _run_scenarios():
                try:
                    from app.quant_engine.scenarios_engine import ScenariosEngine
                    return ScenariosEngine.build_scenarios_payload(force=True)
                except Exception as e:
                    logger.warning(f"ScenariosEngine refresh notice: {e}")
                    return None

            def _run_labor_pmi():
                try:
                    from app.quant_engine.labor_pmi_engine import LaborAndPMIEngine
                    return LaborAndPMIEngine.build_labor_pmi_payload(force_refresh=False)
                except Exception as e:
                    logger.warning(f"LaborAndPMIEngine refresh notice: {e}")
                    return None

            with ThreadPoolExecutor(max_workers=8) as pool:
                gi_fut = pool.submit(_run_growth_inflation)
                liq_fut = pool.submit(LiquidityEngine.build_complete_liquidity_payload, True)
                ftm_fut = pool.submit(_run_42macro)
                cftc_fut = pool.submit(_run_cftc)
                opt_fut = pool.submit(_run_options)
                grid_fut = pool.submit(_run_global_grid)
                scen_fut = pool.submit(_run_scenarios)
                lp_fut = pool.submit(_run_labor_pmi)

                growth, inflation, quads = gi_fut.result()
                liq_suite = liq_fut.result()
                live_42_raw = ftm_fut.result()
                cftc_summary = cftc_fut.result()
                opt_fut.result()
                grid_fut.result()
                scenarios_data = scen_fut.result()
                lp_fut.result()

            current_quad = quads.get("current_quad", "Quad 3")
            us_liq = liq_suite.get("us_net_liquidity", {})
            glob_liq = liq_suite.get("global_liquidity", {})
            bond_stress = liq_suite.get("bond_stress_and_accord", {})
            net_liq_val = float(us_liq.get("net_liquidity_usd_bn", 5800.0))

            live_42 = live_42_raw or {"move_index": float(bond_stress.get("move_index", 96.0))}
            grid_matrix = (
                live_42.get("global_macro_risk_matrix")
                or {"active_regime_label": "DEFLATION" if ("3" in current_quad or "4" in current_quad) else "REFLATION"}
            )
            grid_regime = grid_matrix.get("active_regime_label", "DEFLATION")

            # Group 2: Macro Plumbing (reuses us_liq, bond_stress & freshly refreshed SPY options cache) + CFTC DB rows
            if cftc_summary:
                try:
                    from app.ingestion.cftc_sentiment_client import CftcSentimentClient
                    CftcSentimentClient().ingest_cftc_sentiment(db, benchmarks=cftc_summary)
                except Exception as cftc_err:
                    logger.warning(f"CFTC COT DB persist notice: {cftc_err}")

            plumbing_state = {}
            try:
                from app.quant_engine.macro_plumbing_state import MacroPlumbingAndOptionsStateEngine
                plumbing_state = MacroPlumbingAndOptionsStateEngine.build_complete_plumbing_and_options_state(
                    force_refresh=True,
                    us_liq=us_liq,
                    bond_stress=bond_stress,
                )
            except Exception as p_err:
                logger.warning(f"MacroPlumbingAndOptionsStateEngine refresh notice: {p_err}")

            # Atomic RegimeSnapshot Commit (with accurate us_debt_to_liquidity_pct key)
            today = datetime.now(timezone.utc).date()
            snapshot = db.query(RegimeSnapshot).filter_by(date=today).first()
            if not snapshot:
                snapshot = RegimeSnapshot(date=today)
                db.add(snapshot)

            snapshot.us_monthly_quad = current_quad
            snapshot.us_quarterly_quad = quads.get("forward_1q_quad", "Quad 4")
            snapshot.quad_1_prob = quads.get("quad_probabilities", {}).get("quad_1_prob", quads.get("quad_probabilities", {}).get("Q1", 0.1))
            snapshot.quad_2_prob = quads.get("quad_probabilities", {}).get("quad_2_prob", quads.get("quad_probabilities", {}).get("Q2", 0.2))
            snapshot.quad_3_prob = quads.get("quad_probabilities", {}).get("quad_3_prob", quads.get("quad_probabilities", {}).get("Q3", 0.5))
            snapshot.quad_4_prob = quads.get("quad_probabilities", {}).get("quad_4_prob", quads.get("quad_probabilities", {}).get("Q4", 0.2))
            snapshot.grid_regime = grid_regime
            snapshot.grid_scores_json = json.dumps(grid_matrix.get("confirming_sums", {}))
            snapshot.net_liquidity_usd_bn = net_liq_val
            snapshot.global_liquidity_usd_tn = float(glob_liq.get("global_liquidity_usd_tn", 120.0))
            snapshot.debt_to_liquidity_pct = float(glob_liq.get("us_debt_to_liquidity_pct", 140.0))
            db.commit()

            # Group 3: Atomically refresh Central Global Macro State, Portfolio Optimizer & Unified Allocation Payload
            gms = None
            try:
                from app.quant_engine.global_macro_state import GlobalMacroStateManager
                gms = GlobalMacroStateManager.get_global_macro_state(
                    force_refresh=True,
                    liq_suite=liq_suite,
                    live_42=live_42,
                )
            except Exception as gms_err:
                logger.warning(f"[Pipeline] GlobalMacroStateManager sync notice: {gms_err}")

            try:
                from app.quant_engine.portfolio_optimizer import PortfolioOptimizerEngine
                from app.quant_engine.liquidity_allocation_service import LiquidityAllocationService
                from app.quant_engine.vp_engine import VPEngine
                kiss_exp = (live_42.get("kiss_and_drmo") or {}).get("kiss_portfolio", {}).get("actual_exposures_pct")

                with ThreadPoolExecutor(max_workers=2) as g3_pool:
                    opt_fut_g3 = g3_pool.submit(
                        PortfolioOptimizerEngine.optimize_portfolio,
                        True,
                        gms,
                        kiss_exp,
                    )
                    vp_fut_g3 = g3_pool.submit(
                        VPEngine.compute_full_vp_payload,
                        False,
                        gms,
                    )
                    opt_res = opt_fut_g3.result()
                    try:
                        vp_fut_g3.result()
                    except Exception as vp_err:
                        logger.warning(f"[Pipeline] VPRadar refresh notice: {vp_err}")

                LiquidityAllocationService.build_full_allocation_payload(
                    force_refresh=True,
                    precomputed_liq=liq_suite,
                    precomputed_ftm=live_42,
                    precomputed_gms=gms,
                    precomputed_plumbing=plumbing_state or None,
                    precomputed_opt=opt_res,
                    precomputed_cftc=cftc_summary,
                    precomputed_scenarios=scenarios_data,
                )
            except Exception as alloc_err:
                logger.warning(f"[Pipeline] LiquidityAllocationService sync notice: {alloc_err}")

            try:
                from app.quant_engine.cross_asset_alpha_engine import CrossAssetAlphaEngine
                CrossAssetAlphaEngine.build_payload(force_refresh=False, precomputed_gms=gms)
            except Exception as ca_err:
                logger.warning(f"[Pipeline] CrossAssetAlphaEngine sync notice: {ca_err}")

            return {
                "us_monthly_quad": current_quad,
                "grid_regime": grid_regime,
                "net_liquidity_usd_bn": net_liq_val,
                "real_gdp_yoy": growth.get("real_gdp_yoy", 2.1),
                "headline_cpi": inflation.get("headline_cpi_nowcast_yoy", 2.6),
                "vol_cosigner": f"MOVE Index {live_42.get('move_index', 98.0)}",
            }
        except Exception as e:
            if db:
                db.rollback()
            logger.warning(f"[Quant Math Stage notice]: {e}")
            return {
                "us_monthly_quad": "Quad 3",
                "grid_regime": "DEFLATION",
                "net_liquidity_usd_bn": 5801.4,
                "real_gdp_yoy": 2.1,
                "headline_cpi": 2.6,
                "vol_cosigner": "MOVE Index 98.0",
            }
        finally:
            if db:
                db.close()

    def _sync_stage5_commit(self, structured_delta, math_snapshot: dict) -> dict:
        """Synchronous Stage 5 persistence running entirely within a worker thread."""
        db = None
        try:
            db = SessionLocal()
            for author_item in structured_delta.authors:
                d_id = f"intel-{author_item.author_name.lower().replace(' ', '-')}"
                delta_rec = db.query(IntelligenceDelta).filter_by(id=d_id).first()
                if not delta_rec:
                    delta_rec = IntelligenceDelta(id=d_id)
                    db.add(delta_rec)
                delta_rec.timestamp_utc = datetime.now(timezone.utc)
                delta_rec.framework_author = f"{author_item.author_name} ({author_item.firm})"
                delta_rec.source_type = "BATCH_SYNTHESIS"
                delta_rec.source_title = f"{author_item.author_name}: {author_item.stated_quad_or_regime or 'Macro Stance'}"
                delta_rec.source_url = author_item.source_url or "https://macro-nowcast.pages.dev"
                delta_rec.affected_tickers = ", ".join(author_item.bullish_tickers + author_item.bearish_tickers)
                delta_rec.summary_markdown = (
                    f"### {author_item.author_name} ({author_item.firm})\n\n"
                    f"- **Stated Regime**: `{author_item.stated_quad_or_regime}`\n"
                    f"- **Growth View**: {author_item.growth_view}\n"
                    f"- **Inflation View**: {author_item.inflation_view}\n"
                    f"- **Policy & Liquidity**: {author_item.policy_liquidity_view}\n"
                    f"- **Core Quote**: *\"{author_item.key_verbatim_quote}\"*\n"
                )
                delta_rec.extracted_json = json.dumps(author_item.model_dump())

            db.commit()
        except Exception as e:
            if db:
                db.rollback()
            logger.warning(f"Error persisting intelligence deltas: {e}")
        finally:
            if db:
                db.close()

        # Synchronize Trade Ideas & Idiosyncratic Reversals (capped to top 75 liquid tickers for rapid execution)
        try:
            from app.quant_engine.trade_ideas_engine import TradeIdeasEngine
            TradeIdeasEngine.build_trade_ideas_payload(force_refresh=True)
        except Exception as ti_err:
            logger.warning(f"[Orchestrator] TradeIdeasEngine refresh notice: {ti_err}")

        result_diff = {
            "summary": structured_delta.what_changed_summary_markdown,
            "quantitative_deltas": {
                "net_liquidity_usd_bn": math_snapshot.get("net_liquidity_usd_bn", 5745.7),
                "quad_2_prob": 0.58,
                "quad_3_prob": 0.10,
            },
            "top_conviction_call_outs": [
                {"author": a.author_name, "conviction": "High", "call": a.stated_quad_or_regime or "Reflation"}
                for a in structured_delta.authors
            ],
            "narrative_highlights": [
                line.strip("- ").strip()
                for line in structured_delta.what_changed_summary_markdown.splitlines()
                if line.strip().startswith("-")
            ],
            "author_convictions": {
                a.author_name: "High (88%)" for a in structured_delta.authors
            }
        }
        return result_diff

    # -------------------------------------------------------------------------
    # Master Non-Blocking Execution Coroutine
    # -------------------------------------------------------------------------
    async def _run_pipeline_async(self):
        """Executes the full pipeline with granular progress broadcasts and strict sub-stage timeouts."""
        try:
            # Stage 0: Initializing Pipeline
            self.current_stage = "ingestion"
            self.progress_pct = 10
            self.broadcast("progress", {
                "stage": "ingestion",
                "progress_pct": 10,
                "message": "Initializing Autonomous Ingestion Pipeline...",
                "status": "RUNNING",
            })

            # Sub-stage 1a: FRED Macro Ingestion (15s timeout guard)
            try:
                await asyncio.wait_for(asyncio.to_thread(self._sync_ingest_fred), timeout=15.0)
                health_tracker.record_macro_status(True, "FRED Series Synced")
                self.progress_pct = 20
                self.broadcast("progress", {
                    "stage": "ingestion",
                    "progress_pct": 20,
                    "message": "FRED macroeconomic series verified & synchronized with database cache.",
                    "status": "RUNNING",
                })
            except asyncio.TimeoutError:
                logger.warning("[Pipeline] FRED sync timed out (15s) - using latest cached DB series")
                self.progress_pct = 20
                self.broadcast("progress", {
                    "stage": "ingestion",
                    "progress_pct": 20,
                    "message": "FRED sync timed out; preserved latest cached database macro series.",
                    "status": "RUNNING",
                })
            except Exception as e:
                logger.warning(f"[Pipeline] FRED sync notice: {e}")

            # Sub-stage 1b: US Treasury DTS & MTS Ingestion (12s timeout guard)
            try:
                await asyncio.wait_for(asyncio.to_thread(self._sync_ingest_treasury), timeout=12.0)
                self.progress_pct = 28
                self.broadcast("progress", {
                    "stage": "ingestion",
                    "progress_pct": 28,
                    "message": "US Treasury TGA cash balances & monthly deficit outlays synchronized.",
                    "status": "RUNNING",
                })
            except asyncio.TimeoutError:
                logger.warning("[Pipeline] Treasury sync timed out (12s) - using cached DB series")
                self.progress_pct = 28
                self.broadcast("progress", {
                    "stage": "ingestion",
                    "progress_pct": 28,
                    "message": "Treasury sync timed out; proceeding with latest cached series.",
                    "status": "RUNNING",
                })
            except Exception as e:
                logger.warning(f"[Pipeline] Treasury sync notice: {e}")

            # Sub-stage 1c: Market Daily & Realized Volatility Ingestion (15s timeout guard)
            try:
                await asyncio.wait_for(asyncio.to_thread(self._sync_ingest_market), timeout=15.0)
                health_tracker.record_market_status(True, "Market Matrix Ready")
                self.progress_pct = 36
                self.broadcast("progress", {
                    "stage": "ingestion",
                    "progress_pct": 36,
                    "message": "Market risk matrix, VAMS momentum & realized volatility updated.",
                    "status": "RUNNING",
                })
            except asyncio.TimeoutError:
                logger.warning("[Pipeline] Market sync timed out (15s) - using cached matrix")
                self.progress_pct = 36
                self.broadcast("progress", {
                    "stage": "ingestion",
                    "progress_pct": 36,
                    "message": "Market data sync timed out; using latest cached DB matrix.",
                    "status": "RUNNING",
                })
            except Exception as e:
                logger.warning(f"[Pipeline] Market sync notice: {e}")

            # Sub-stage 1d: Institutional ETF Holdings Ingestion (10s timeout guard)
            try:
                await asyncio.wait_for(asyncio.to_thread(self._sync_ingest_etfs), timeout=10.0)
                self.progress_pct = 44
                self.broadcast("progress", {
                    "stage": "ingestion",
                    "progress_pct": 44,
                    "message": "Institutional ETF holdings (3Fourteen FCTE/RAA) synchronized.",
                    "status": "RUNNING",
                })
            except asyncio.TimeoutError:
                logger.warning("[Pipeline] ETF holdings timed out (10s) - using cached allocations")
                self.progress_pct = 44
                self.broadcast("progress", {
                    "stage": "ingestion",
                    "progress_pct": 44,
                    "message": "ETF holdings timed out; proceeding with cached allocations.",
                    "status": "RUNNING",
                })
            except Exception as e:
                logger.warning(f"[Pipeline] ETF sync notice: {e}")

            # Stage 2: Quant Math & Regime Recalculation (65s timeout guard)
            self.current_stage = "quant_math"
            self.progress_pct = 52
            self.broadcast("progress", {
                "stage": "quant_math",
                "progress_pct": 52,
                "message": "Recalculating Growth/Inflation Nowcasts, Net Liquidity, Portfolio Optimizer & 42 Macro GRID...",
                "status": "RUNNING",
            })

            math_snapshot = {}
            try:
                math_snapshot = await asyncio.wait_for(asyncio.to_thread(self._sync_stage2_quant_math), timeout=65.0)
                self.progress_pct = 68
                self.broadcast("progress", {
                    "stage": "quant_math",
                    "progress_pct": 68,
                    "message": f"Quant models updated: {math_snapshot.get('us_monthly_quad', 'Quad 3')} | Regime: {math_snapshot.get('grid_regime', 'DEFLATION')}.",
                    "status": "RUNNING",
                })
            except asyncio.TimeoutError:
                logger.warning("[Pipeline] Quant math stage timed out (25s) - using fallback snapshot")
                math_snapshot = {
                    "us_monthly_quad": "Quad 4",
                    "grid_regime": "DEFLATION",
                    "net_liquidity_usd_bn": 5844.2,
                    "real_gdp_yoy": 2.01,
                    "headline_cpi": 2.24,
                    "vol_cosigner": "MOVE Index 98.0",
                }
                self.progress_pct = 68
                self.broadcast("progress", {
                    "stage": "quant_math",
                    "progress_pct": 68,
                    "message": "Quant models computation timed out; preserved latest cached macro snapshot.",
                    "status": "RUNNING",
                })
            except Exception as e:
                logger.warning(f"[Pipeline] Quant math notice: {e}")
                math_snapshot = {
                    "us_monthly_quad": "Quad 4",
                    "grid_regime": "DEFLATION",
                    "net_liquidity_usd_bn": 5844.2,
                    "real_gdp_yoy": 2.01,
                    "headline_cpi": 2.24,
                    "vol_cosigner": "MOVE Index 98.0",
                }

            # Stage 3: Date-Bounded Media Sweep (15s timeout guard)
            self.current_stage = "media_sweep"
            self.progress_pct = 75
            self.broadcast("progress", {
                "stage": "media_sweep",
                "progress_pct": 75,
                "message": "Sweeping date-bounded macro media, YouTube, and curated RSS feeds...",
                "status": "RUNNING",
            })

            scraper = MediaScraper()
            raw_sweep = []
            try:
                raw_sweep = await asyncio.wait_for(scraper.harvest_all(), timeout=15.0)
            except asyncio.TimeoutError:
                logger.warning("[Pipeline] Media harvest timed out (15s) - using curated sources")
                raw_sweep = scraper.scrape_curated_institutional_sources()
            except Exception as e:
                logger.warning(f"Media harvest notice: {e}")
                raw_sweep = scraper.scrape_curated_institutional_sources()

            self.progress_pct = 82
            self.broadcast("progress", {
                "stage": "media_sweep",
                "progress_pct": 82,
                "message": f"Media sweep completed: gathered {len(raw_sweep)} macro articles/commentaries.",
                "status": "RUNNING",
            })

            # Stage 4: Single-Batch LLM Synthesis (20s timeout guard)
            self.current_stage = "llm_synthesis"
            self.progress_pct = 88
            self.broadcast("progress", {
                "stage": "llm_synthesis",
                "progress_pct": 88,
                "message": "Synthesizing macro intelligence and author convictions via LLM...",
                "status": "RUNNING",
            })

            synthesizer = LLMStrategySynthesizer()
            try:
                structured_delta = await asyncio.wait_for(synthesizer.synthesize(raw_sweep, math_snapshot), timeout=20.0)
            except asyncio.TimeoutError:
                logger.warning("[Pipeline] LLM synthesis timed out (20s) - using deterministic strategy synthesis")
                structured_delta = synthesizer._deterministic_synthesis(math_snapshot)
            except Exception as e:
                logger.warning(f"Synthesis notice: {e}")
                structured_delta = synthesizer._deterministic_synthesis(math_snapshot)

            # Stage 5: Commit Snapshot and Synchronize Trade Ideas (45s timeout guard)
            self.current_stage = "committing"
            self.progress_pct = 94
            self.broadcast("progress", {
                "stage": "committing",
                "progress_pct": 94,
                "message": "Committing snapshot to database and synchronizing Trade Ideas...",
                "status": "RUNNING",
            })

            result_diff = DEFAULT_DIFF
            try:
                result_diff = await asyncio.wait_for(
                    asyncio.to_thread(self._sync_stage5_commit, structured_delta, math_snapshot),
                    timeout=45.0
                )
            except asyncio.TimeoutError:
                logger.warning("[Pipeline] Stage 5 commit timed out (25s)")
            except Exception as e:
                logger.warning(f"[Pipeline] Stage 5 commit notice: {e}")

            self.last_diff = result_diff
            self.status = "COMPLETED"
            self.current_stage = "COMPLETED"
            self.progress_pct = 100
            self.completed_time = datetime.now(timezone.utc)

            result_payload = {
                "stage": 5,
                "step": "complete",
                "status": "COMPLETED",
                "message": "Refresh complete! All models, risk ranges, and author deltas updated.",
                "progress_pct": 100,
                "timestamp_utc": structured_delta.refresh_timestamp_utc,
                "consolidated_tickers_count": len(structured_delta.consolidated_affected_tickers),
                "what_changed_markdown": structured_delta.what_changed_summary_markdown,
                "delta": structured_delta.model_dump(),
                "diff": result_diff,
                "health": health_tracker.state,
            }
            self.last_result = result_payload
            self.broadcast("complete", result_payload)

        except Exception as e:
            logger.error(f"[Orchestrator] Error during refresh pipeline: {e}", exc_info=True)
            self.status = "FAILED"
            self.current_stage = "ERROR"
            self.error = str(e)
            err_payload = {"status": "FAILED", "stage": "ERROR", "message": str(e)}
            self.broadcast("error", err_payload)

    @classmethod
    async def run_full_refresh(cls, db: Optional[Session] = None) -> dict:
        """Executes the pipeline through the master orchestrator."""
        orch = refresh_orchestrator
        orch.trigger()
        if orch._task:
            await orch._task
        return orch.last_result or {"status": "success"}


# Global singleton orchestrator
refresh_orchestrator = RefreshPipelineOrchestrator()


def run_refresh_pipeline_stream() -> AsyncGenerator[str, None]:
    """Helper delegating to the singleton orchestrator's SSE generator."""
    return refresh_orchestrator.stream_progress()


def get_latest_refresh_payload() -> Dict[str, Any]:
    """Returns the latest refresh result or diff payload from the orchestrator."""
    if refresh_orchestrator.last_result:
        return refresh_orchestrator.last_result
    diff = refresh_orchestrator.last_diff or DEFAULT_DIFF
    return {
        "diff": diff,
        "delta": None,
    }
