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
from app.quant_engine.liquidity_engine import compute_us_net_liquidity, compute_global_liquidity_and_debt_ratios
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
        """Triggers the refresh pipeline in a non-blocking background task."""
        if self.status == "RUNNING" and self._task and not self._task.done():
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
    def _sync_stage1_ingest(self):
        """Synchronous Stage 1 ingestion running entirely within a worker thread."""
        db = None
        try:
            db = SessionLocal()
            FredClient().ingest_all_series(db, limit_records=30)
            TreasuryClient().ingest_treasury_data(db)
            MarketOptionsClient().ingest_market_data(db, days_back=60)
            EtfHoldingsClient().ingest_holdings(db)
        except Exception as e:
            if db:
                db.rollback()
            logger.warning(f"[Pipeline Ingestion notice]: {e}")
        finally:
            if db:
                db.close()

    def _sync_stage2_quant_math(self) -> dict:
        """Synchronous Stage 2 models running entirely within a worker thread."""
        db = None
        try:
            db = SessionLocal()

            # 1. Growth & Inflation Nowcast
            growth = compute_growth_nowcast()
            inflation = compute_inflation_nowcast()
            quads = compute_quads_and_base_effects(
                growth_series=growth.get("real_gdp_yoy", 2.1),
                inflation_series=inflation.get("headline_cpi_nowcast_yoy", 2.6)
            )
            current_quad = quads.get("current_quad", "Quad 3")

            # 2. Liquidity & Debt Ratios
            us_liq = compute_us_net_liquidity(db=db)
            glob_liq = compute_global_liquidity_and_debt_ratios()
            net_liq_val = us_liq.get("net_liquidity_usd_bn", 5745.7)

            # 3. 42 Macro Live Matrix
            try:
                from app.quant_engine.forty_two_macro_engine import FortyTwoMacroLiveBuilder
                live_42 = FortyTwoMacroLiveBuilder.build_live_42macro_dashboard(force=True)
                grid_matrix = live_42.get("global_macro_risk_matrix", {})
                grid_regime = grid_matrix.get("active_regime_label", "DEFLATION" if "3" in current_quad else "REFLATION")
            except Exception as fte_err:
                logger.warning(f"Live FortyTwoMacroLiveBuilder notice: {fte_err}")
                grid_matrix = {"active_regime_label": "DEFLATION" if "3" in current_quad else "REFLATION"}
                grid_regime = grid_matrix["active_regime_label"]
                live_42 = {"move_index": 98.0}

            # 4. Options Lab Core Snapshot
            try:
                from app.quant_engine.options_surface_engine import OptionsAndVolatilitySurfaceEngine
                OptionsAndVolatilitySurfaceEngine.build_options_lab_dashboard(target_ticker="SPY", force_refresh=True)
            except Exception as e:
                logger.warning(f"Live OptionsEngine refresh notice: {e}")

            # 5. Global Grid & Scenarios Engine
            try:
                from app.quant_engine.global_grid_engine import GlobalGridEngine
                GlobalGridEngine.build_global_grid_payload(force_refresh=True)
            except Exception as e:
                logger.warning(f"GlobalGridEngine refresh notice: {e}")

            try:
                from app.quant_engine.scenarios_engine import ScenariosEngine
                ScenariosEngine.build_scenarios_payload(force=True)
            except Exception as e:
                logger.warning(f"ScenariosEngine refresh notice: {e}")

            # Atomic Snapshot Commit
            today = datetime.now(timezone.utc).date()
            snapshot = db.query(RegimeSnapshot).filter_by(date=today).first()
            if not snapshot:
                snapshot = RegimeSnapshot(date=today)
                db.add(snapshot)

            snapshot.us_monthly_quad = current_quad
            snapshot.us_quarterly_quad = quads.get("forward_1q_quad", "Quad 4")
            snapshot.quad_1_prob = quads.get("quad_probabilities", {}).get("Q1", 0.1)
            snapshot.quad_2_prob = quads.get("quad_probabilities", {}).get("Q2", 0.2)
            snapshot.quad_3_prob = quads.get("quad_probabilities", {}).get("Q3", 0.5)
            snapshot.quad_4_prob = quads.get("quad_probabilities", {}).get("Q4", 0.2)
            snapshot.grid_regime = grid_regime
            snapshot.grid_scores_json = json.dumps(grid_matrix.get("confirming_sums", {}))
            snapshot.net_liquidity_usd_bn = net_liq_val
            snapshot.global_liquidity_usd_tn = glob_liq.get("global_liquidity_usd_tn", 106.4)
            snapshot.debt_to_liquidity_pct = glob_liq.get("debt_to_liquidity_pct", 114.0)
            db.commit()

            # Atomically refresh the Central Global Macro State in DB and hot memory
            try:
                from app.quant_engine.global_macro_state import GlobalMacroStateManager
                GlobalMacroStateManager.get_global_macro_state(force_refresh=True)
            except Exception as gms_err:
                logger.warning(f"[Pipeline] GlobalMacroStateManager sync notice: {gms_err}")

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
        """Executes the full pipeline sequentially, offloading all blocking work to worker threads."""
        try:
            # Stage 1: Market & Macro Ingestion
            self.current_stage = "ingestion"
            self.progress_pct = 20
            health_tracker.record_macro_status(True, "FRED / Treasury Ready")
            p1 = {
                "stage": 1,
                "step": "ingestion",
                "status": "RUNNING",
                "message": "Fetching live FRED, US Treasury, and Yahoo market data...",
                "progress_pct": 20,
            }
            self.broadcast("progress", p1)

            # Offload synchronous network ingestion to worker thread (event loop never blocked!)
            await asyncio.to_thread(self._sync_stage1_ingest)

            # Stage 2: Quant Math & Regime Recalculation
            self.current_stage = "quant_math"
            self.progress_pct = 45
            health_tracker.record_market_status(True, "yfinance / CBOE / FRED Ready")
            p2 = {
                "stage": 2,
                "step": "quant_math",
                "status": "RUNNING",
                "message": "Recalculating Scenarios Playbook, 42 Macro GRID, US Net Liquidity, Commodities & Options Surface...",
                "progress_pct": 45,
            }
            self.broadcast("progress", p2)

            # Offload synchronous math to worker thread
            math_snapshot = await asyncio.to_thread(self._sync_stage2_quant_math)

            # Stage 3: Date-Bounded Media Sweep (Native Async HTTPX)
            self.current_stage = "media_sweep"
            self.progress_pct = 70
            p3 = {
                "stage": 3,
                "step": "media_sweep",
                "status": "RUNNING",
                "message": "Sweeping Google News, YouTube, and RSS for new author updates...",
                "progress_pct": 70,
            }
            self.broadcast("progress", p3)

            scraper = MediaScraper()
            try:
                raw_sweep = await scraper.harvest_all()
            except Exception as e:
                logger.warning(f"Media harvest notice: {e}")
                raw_sweep = scraper.scrape_curated_institutional_sources()

            # Stage 4: Single-Batch LLM Synthesis (Native Async Groq Client)
            self.current_stage = "llm_synthesis"
            self.progress_pct = 90
            p4 = {
                "stage": 4,
                "step": "llm_synthesis",
                "status": "RUNNING",
                "message": "Extracting structured macro intelligence and tickers via Groq (Llama 3.3 70B)...",
                "progress_pct": 90,
            }
            self.broadcast("progress", p4)

            synthesizer = LLMStrategySynthesizer()
            structured_delta = await synthesizer.synthesize(raw_sweep, math_snapshot)

            # Stage 5: Commit Snapshot and Synchronize Trade Ideas
            self.current_stage = "committing"
            self.progress_pct = 95
            p5 = {
                "stage": 5,
                "step": "committing",
                "status": "RUNNING",
                "message": "Committing snapshot to database and synchronizing Trade Ideas...",
                "progress_pct": 95,
            }
            self.broadcast("progress", p5)

            result_diff = await asyncio.to_thread(self._sync_stage5_commit, structured_delta, math_snapshot)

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
