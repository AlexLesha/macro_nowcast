import os
import logging
from contextlib import asynccontextmanager
from typing import Optional
from pydantic import BaseModel
from fastapi import FastAPI, BackgroundTasks, Request, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from app.config import settings
from app.db import init_db
from app.api.routes import api_router

try:
    from app.refresh_pipeline.health_monitor import health_tracker
except ImportError:
    from backend.app.refresh_pipeline.health_monitor import health_tracker

try:
    from app.quant_engine.benchmark_etf_cache import BenchmarkETFCacheManager
    from app.db.stock_compressed_store import StockCompressedStore
except ImportError:
    from backend.app.quant_engine.benchmark_etf_cache import BenchmarkETFCacheManager
    from backend.app.db.stock_compressed_store import StockCompressedStore



logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("macropulse.main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initializes database schema and starts background clients on app boot."""
    logger.info("Initializing MacroPulse Alpha Database Schema...")
    init_db()
    logger.info("Database initialized successfully.")

    # 1. Initialize compressed stock payload and sector LLM cache tables
    try:
        StockCompressedStore.init_tables()
        logger.info("StockCompressedStore tables initialized successfully.")
    except Exception as e:
        logger.warning(f"StockCompressedStore table initialization warning: {e}")

    # 2. Pre-warm the 26 Benchmark ETFs & schedule Buybacks Adaptive Clock + Options Replay loop
    buybacks_task = None
    options_replay_task = None
    try:
        import asyncio
        asyncio.create_task(BenchmarkETFCacheManager.warm_cache())
        logger.info("BenchmarkETFCacheManager warmup scheduled in background.")
        try:
            from app.quant_engine.buybacks_engine import buybacks_auto_refresh_loop
            from app.quant_engine.scheduled_refresher import options_replay_daily_loop
        except ImportError:
            from backend.app.quant_engine.buybacks_engine import buybacks_auto_refresh_loop
            from backend.app.quant_engine.scheduled_refresher import options_replay_daily_loop
        buybacks_task = asyncio.create_task(buybacks_auto_refresh_loop())
        options_replay_task = asyncio.create_task(options_replay_daily_loop())
        logger.info("Buybacks Adaptive Refresh Clock & Options Replay 21:30 UTC loops scheduled.")
    except Exception as e:
        logger.warning(f"Background startup scheduler warning: {e}")

    yield
    if buybacks_task is not None and not buybacks_task.done():
        buybacks_task.cancel()
    if options_replay_task is not None and not options_replay_task.done():
        options_replay_task.cancel()
    logger.info("MacroPulse Alpha Engine shutting down.")


app = FastAPI(
    title=settings.APP_NAME,
    version="1.0.0",
    description="Quantitative Macro Nowcasting & Intelligence Engine",
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)

# Parse any additional environment origins
allowed_origins_env = os.getenv("ALLOWED_ORIGINS", "")
env_origins = [o.strip() for o in allowed_origins_env.split(",") if o.strip()]
cors_origins = list(set(settings.CORS_ORIGINS + env_origins + [
    "https://macro-nowcast.pages.dev",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
]))

# Setup CORS for Next.js frontend on Cloudflare Pages and localhost
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_origin_regex=r"https://.*\.pages\.dev",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def root():
    return {
        "engine": "MacroPulse Alpha",
        "version": "1.0.0",
        "status": "active",
        "docs": "/docs",
        "endpoints": {
            "health": "/api/v1/health",
            "macro_series": "/api/macro/series/latest",
            "market_matrix": "/api/market/matrix",
            "options_microstructure": "/api/options/microstructure",
            "regime_current": "/api/regime/current",
            "intelligence_deltas": "/api/intelligence/deltas",
        }
    }


@app.get("/api/v1/health")
@app.get("/api/health")
@app.get("/health")
async def health_check(probe: bool = False):
    """Fast health check endpoint (<1ms) for Render spin-up monitor and external cron pingers."""
    if probe:
        health_data = await health_tracker.probe_statuses()
    else:
        health_data = health_tracker.state
    return {
        "status": "ok",
        "service": "MacroPulse Alpha Quant Engine",
        "environment": os.getenv("ENVIRONMENT", settings.ENVIRONMENT),
        "health": health_data,
    }

@app.get("/api/v1/ping")
@app.get("/api/ping")
@app.get("/ping")
def ping():
    return {"status": "ok", "pong": True, "timestamp_utc": datetime.now(timezone.utc).isoformat()}

@app.get("/api/v1/macro/global-state")
@app.get("/api/macro/global-state")
def get_global_macro_state_endpoint(force: bool = False):
    """Canonical single-source-of-truth macro regime, net liquidity, and options market state (<2ms)."""
    try:
        from app.quant_engine.global_macro_state import GlobalMacroStateManager
    except ImportError:
        from backend.app.quant_engine.global_macro_state import GlobalMacroStateManager
    return GlobalMacroStateManager.get_global_macro_state(force_refresh=force)

@app.get("/api/v1/etf/fcte-holdings")
@app.get("/v1/etf/fcte-holdings")
def get_fcte_holdings_direct():
    from app.ingestion.etf_holdings_client import fetch_fcte_holdings
    return fetch_fcte_holdings().to_dict()


@app.get("/api/v1/42macro/dashboard")
@app.get("/api/42macro/dashboard")
async def get_42_macro_dashboard(force: bool = False):
    """Returns the complete, schema-validated 42 Macro institutional suite for /42-macro (100% dynamic live builder with DB cache)."""
    import asyncio

    def _compute():
        try:
            from backend.app.quant_engine.forty_two_macro_engine import FortyTwoMacroLiveBuilder
        except ImportError:
            from app.quant_engine.forty_two_macro_engine import FortyTwoMacroLiveBuilder

        return FortyTwoMacroLiveBuilder.build_live_42macro_dashboard(force=force)

    try:
        return await asyncio.to_thread(_compute)
    except Exception as exc:
        logger.error("[42Macro] Dashboard endpoint error: %s", exc, exc_info=True)
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": f"{type(exc).__name__}: {exc}"},
        )


@app.get("/api/v1/grid/matrix")
@app.get("/api/grid/matrix")
async def get_global_grid_matrix_endpoint(force: bool = False):
    """Returns the comprehensive 18-country historical Global GRID matrix, predictive metrics, and hindsight anomalies."""
    import asyncio
    try:
        from app.quant_engine.global_grid_engine import GlobalGridEngine
    except ImportError:
        from backend.app.quant_engine.global_grid_engine import GlobalGridEngine
    return await asyncio.to_thread(GlobalGridEngine.build_global_grid_payload, force)


@app.get("/api/v1/grid/history")
@app.get("/api/grid/history")
async def get_global_grid_history_endpoint(
    country: Optional[str] = None,
    frequency: Optional[str] = None,
    is_anomaly: Optional[bool] = None,
):
    """Queries individual historical records from PostgreSQL/SQLite with optional filters."""
    import asyncio
    try:
        from app.db.stock_compressed_store import StockCompressedStore
    except ImportError:
        from backend.app.db.stock_compressed_store import StockCompressedStore
    return await asyncio.to_thread(
        StockCompressedStore.get_global_grid_records,
        country=country,
        frequency=frequency,
        is_anomaly=is_anomaly,
    )


@app.get("/api/v1/grid/forecast")
@app.get("/api/grid/forecast")
async def get_global_grid_forecast_endpoint(country: Optional[str] = None):
    """Queries 4-quarter forward regime forecasts from PostgreSQL/SQLite."""
    import asyncio
    try:
        from app.db.stock_compressed_store import StockCompressedStore
    except ImportError:
        from backend.app.db.stock_compressed_store import StockCompressedStore
    return await asyncio.to_thread(StockCompressedStore.get_global_grid_forecasts, country=country)



class StockAnalyzeRequest(BaseModel):
    ticker: str
    regime: Optional[str] = None
    quad: Optional[str] = None


@app.get("/api/v1/stock/groq-status")
@app.get("/api/stock/groq-status")
@app.get("/api/v1/stock/llm-status")
@app.get("/api/v1/stock/gemini-status")
@app.get("/api/stock/gemini-status")
async def get_groq_api_status():
    """Probes Unified Groq (Llama 3.3 70B) API health with zero token overhead."""
    try:
        from backend.app.quant_engine.stock_llm_analyzer import check_groq_api_health
    except ImportError:
        from app.quant_engine.stock_llm_analyzer import check_groq_api_health
    return await check_groq_api_health()

get_gemini_api_status = get_groq_api_status


@app.post("/api/v1/stock/analyze")
@app.post("/api/stock/analyze")
async def analyze_stock_endpoint(req: StockAnalyzeRequest):
    """Runs the unified quantitative + Groq Llama 3.3 70B forensic analysis for any ticker."""
    if not req.regime or not req.quad or req.quad == "Quad 2":
        try:
            from app.quant_engine.global_macro_state import GlobalMacroStateManager
        except ImportError:
            from backend.app.quant_engine.global_macro_state import GlobalMacroStateManager
        try:
            gms = GlobalMacroStateManager.get_global_macro_state(force_refresh=False) or {}
            reg_obj = gms.get("regime") or {}
            active_quad = req.quad if (req.quad and req.quad != "Quad 2") else str(reg_obj.get("hedgeye_monthly_quad_label") or "UNKNOWN")
            active_regime = req.regime if (req.regime and req.regime != "REFLATION") else str(reg_obj.get("active_regime_label") or "UNKNOWN")
        except Exception:
            active_quad = req.quad or "UNKNOWN"
            active_regime = req.regime or "UNKNOWN"
    else:
        active_quad = req.quad
        active_regime = req.regime

    try:
        from app.quant_engine.stock_analyzer import SingleStockXRayEngine
    except ImportError:
        from backend.app.quant_engine.stock_analyzer import SingleStockXRayEngine

    import asyncio
    return await asyncio.to_thread(
        SingleStockXRayEngine.analyze_ticker,
        req.ticker,
        active_regime,
        active_quad,
    )


@app.get("/api/v1/stock/analyze")
@app.get("/api/stock/analyze")
async def analyze_stock_get_endpoint(
    ticker: str = "ENPH",
    regime: Optional[str] = None,
    quad: Optional[str] = None,
):
    """GET endpoint for unified quantitative + SEC EDGAR XBRL + Groq Llama 3.3 70B forensic analysis."""
    if not regime or not quad or quad == "Quad 2":
        try:
            from app.quant_engine.global_macro_state import GlobalMacroStateManager
        except ImportError:
            from backend.app.quant_engine.global_macro_state import GlobalMacroStateManager
        try:
            gms = GlobalMacroStateManager.get_global_macro_state(force_refresh=False) or {}
            reg_obj = gms.get("regime") or {}
            active_quad = quad if (quad and quad != "Quad 2") else str(reg_obj.get("hedgeye_monthly_quad_label") or "UNKNOWN")
            active_regime = regime if (regime and regime != "REFLATION") else str(reg_obj.get("active_regime_label") or "UNKNOWN")
        except Exception:
            active_quad = quad or "UNKNOWN"
            active_regime = regime or "UNKNOWN"
    else:
        active_quad = quad
        active_regime = regime

    try:
        from app.quant_engine.stock_analyzer import SingleStockXRayEngine
    except ImportError:
        from backend.app.quant_engine.stock_analyzer import SingleStockXRayEngine

    import asyncio
    return await asyncio.to_thread(
        SingleStockXRayEngine.analyze_ticker,
        ticker,
        active_regime,
        active_quad,
    )


@app.get("/api/v1/commodities-alternatives/dashboard")
@app.get("/api/commodities-alternatives/dashboard")
async def get_commodities_alternatives_dashboard(force: bool = False):
    """Returns live-priced Structures #1, #2, and #3 for the /commodities-alternatives sub-page with <15ms DB caching."""
    try:
        from backend.app.quant_engine.commodities_engine import CommoditiesAndAlternativesEngine
    except ImportError:
        from app.quant_engine.commodities_engine import CommoditiesAndAlternativesEngine

    return await CommoditiesAndAlternativesEngine.build_dashboard_payload(force=force)



@app.get("/api/v1/trade-ideas")
@app.get("/api/trade-ideas")
def get_trade_ideas(force: bool = False):
    """Legacy Trade Ideas alias routed cleanly to canonical TradeIdeas2Engine."""
    try:
        from backend.app.quant_engine.trade_ideas_2_engine import TradeIdeas2Engine
    except ImportError:
        from app.quant_engine.trade_ideas_2_engine import TradeIdeas2Engine

    if not force:
        cached = TradeIdeas2Engine.get_cached_payload(False)
        if cached is not None:
            return cached
    return TradeIdeas2Engine.build_payload(force_refresh=force, force_network=False)


@app.get("/api/v1/trade-ideas-2")
@app.get("/api/trade-ideas-2")
async def get_trade_ideas_2(force: bool = False):
    """Trade Ideas 2.0 Autonomous Multi-Horizon Discovery Engine (non-blocking cache + background build)."""
    import asyncio
    from fastapi.responses import JSONResponse

    try:
        try:
            from app.quant_engine.trade_ideas_2_engine import TradeIdeas2Engine
        except ImportError:
            from backend.app.quant_engine.trade_ideas_2_engine import TradeIdeas2Engine

        if not force:
            cached = await asyncio.to_thread(TradeIdeas2Engine.get_cached_payload, False)
            if cached is not None:
                return cached

        # Cold/empty cache miss or explicit force refresh: launch single-flight background build & return immediately
        TradeIdeas2Engine.start_background_build(force_refresh=force)
        stale = await asyncio.to_thread(TradeIdeas2Engine.get_cached_payload, True)
        return await asyncio.to_thread(TradeIdeas2Engine.build_in_progress_response, stale)
    except Exception as exc:
        logger.error("[TradeIdeas2] Endpoint error: %s", exc, exc_info=True)
        return JSONResponse(
            status_code=500,
            content={"status": "error", "detail": f"{type(exc).__name__}: {exc}"},
        )


@app.api_route("/api/v1/cron/daily-scan", methods=["GET", "POST"])
@app.api_route("/api/cron/daily-scan", methods=["GET", "POST"])
async def run_daily_cron_scan(
    request: Request,
    secret: Optional[str] = None,
    x_cron_secret: Optional[str] = Header(None, alias="X-Cron-Secret"),
):
    """
    Automated Daily Post-Close Scanner & Render Keep-Alive Endpoint.
    Triggered by GitHub Actions or cron-job.org at 21:15 UTC (08:15 AEDT).
    Secured via CRON_SECRET header or query parameter.
    """
    expected_secret = os.getenv("CRON_SECRET", "macropulse-cron-key-2026").strip()
    provided_secret = x_cron_secret or secret or request.headers.get("Authorization", "").replace("Bearer ", "").strip()
    
    if expected_secret and provided_secret != expected_secret:
        raise HTTPException(status_code=401, detail="Unauthorized: invalid or missing cron secret")

    logger.info("[Cron] Executing scheduled daily warmup & post-close ingestion...")
    t0 = time.perf_counter()
    results = {}

    # 1. Warm Benchmark ETFs & Ingest Active Windows
    try:
        try:
            from backend.app.quant_engine.scheduled_refresher import AdaptiveDataRefresher
        except ImportError:
            from app.quant_engine.scheduled_refresher import AdaptiveDataRefresher
        refresher_res = await AdaptiveDataRefresher.run_daily_warmup_and_refresh()
        results["warmup"] = refresher_res
    except Exception as e:
        logger.warning(f"[Cron] AdaptiveDataRefresher notice: {e}")
        results["warmup"] = {"error": str(e)}

    # 2. Trigger Global Refresh Pipeline (already recomputes TradeIdeas2Engine in Stage 5)
    try:
        try:
            from backend.app.refresh_pipeline.orchestrator import refresh_orchestrator
        except ImportError:
            from app.refresh_pipeline.orchestrator import refresh_orchestrator
        results["orchestrator"] = refresh_orchestrator.trigger()
    except Exception as e:
        logger.warning(f"[Cron] Orchestrator trigger notice: {e}")
        results["orchestrator"] = {"error": str(e)}

    # 4. Trigger Quantitative Reversal Scanner & DB Persistence
    reversal_payload = None
    try:
        try:
            from backend.app.quant_engine.reversal_scanner import ReversalScanner
        except ImportError:
            from app.quant_engine.reversal_scanner import ReversalScanner
        reversal_payload = ReversalScanner.run_daily_scan()
        results["reversal_scan"] = {
            "status": reversal_payload.get("status"),
            "candidates": len(reversal_payload.get("candidates", [])),
            "macro_throttle": reversal_payload.get("macro_throttle", {}).get("status_code"),
        }
    except Exception as e:
        logger.warning(f"[Cron] ReversalScanner trigger notice: {e}")
        results["reversal_scan"] = {"error": str(e)}

    # 5. Dispatch Morning Briefing Alert Email
    try:
        try:
            from backend.app.notifications.email_alerter import EmailAlerter
        except ImportError:
            try:
                from backend.app.quant_engine.email_alerter import EmailAlerter
            except ImportError:
                from app.notifications.email_alerter import EmailAlerter
        email_res = EmailAlerter.send_daily_brief(payload=reversal_payload)
        results["morning_alert"] = email_res
    except Exception as e:
        logger.warning(f"[Cron] EmailAlerter trigger notice: {e}")
        results["morning_alert"] = {"error": str(e)}

    elapsed = round(time.perf_counter() - t0, 2)
    return {
        "status": "SUCCESS",
        "action": "DAILY_SCAN_AND_WARMUP",
        "elapsed_seconds": elapsed,
        "executed_at_utc": datetime.now(timezone.utc).isoformat(),
        "details": results,
    }


@app.get("/api/v1/reversals/scan")
@app.get("/api/reversals/scan")
def get_reversals_scan(
    force: bool = False,
    limit: int = 500,
    equity: float = 100000.0,
    risk_pct: float = 1.0,
):
    """
    Executes or retrieves the Idiosyncratic Residual & Microstructure Liquidity Shock Scanner.
    Regresses universe returns against SPY and sector SPDRs to flag extreme idiosyncratic dislocations (epsilon < -2.25 sigma, IBS < 0.15, RVOL > 1.8x).
    """
    try:
        from backend.app.quant_engine.reversal_scanner import ReversalScanner
    except ImportError:
        from app.quant_engine.reversal_scanner import ReversalScanner

    return ReversalScanner.run_reversal_scan(
        force=force,
        universe_limit=limit,
        account_equity=equity,
        risk_pct=risk_pct,
    )


@app.api_route("/api/v1/reversals/send-alert", methods=["GET", "POST"])
@app.api_route("/api/reversals/send-alert", methods=["GET", "POST"])
def send_reversals_alert(force: bool = False):
    """Manually triggers or tests the Morning Reversals Briefing HTML email dispatcher."""
    try:
        from backend.app.quant_engine.email_alerter import EmailAlerter
    except ImportError:
        from app.quant_engine.email_alerter import EmailAlerter

    return EmailAlerter.dispatch_morning_briefing()


@app.get("/api/v1/options-lab/dashboard")
@app.get("/api/options-lab/dashboard")
async def get_options_lab_dashboard(ticker: str = "SPY", force: bool = False, force_slow: bool = False):
    """Computes all 6 Options & Volatility Surface modules non-blockingly via asyncio.to_thread."""
    import asyncio
    try:
        from backend.app.quant_engine.options_surface_engine import OptionsAndVolatilitySurfaceEngine
        from backend.app.quant_engine.options_outliers import build_vrp_and_gamma_harvesting_suite
    except ImportError:
        from app.quant_engine.options_surface_engine import OptionsAndVolatilitySurfaceEngine
        from app.quant_engine.options_outliers import build_vrp_and_gamma_harvesting_suite

    payload, vrp_suite = await asyncio.gather(
        asyncio.to_thread(
            OptionsAndVolatilitySurfaceEngine.build_options_lab_dashboard,
            ticker,
            force,
            force_slow,
        ),
        asyncio.to_thread(
            build_vrp_and_gamma_harvesting_suite,
            force,
        ),
        return_exceptions=True,
    )
    if isinstance(payload, Exception):
        raise HTTPException(status_code=500, detail=f"Options Lab computation error: {payload}")
    if isinstance(vrp_suite, dict):
        payload["vrp_and_gamma_suite"] = vrp_suite
    elif isinstance(vrp_suite, Exception):
        logger.debug(f"[OptionsLab] VRP suite integration note: {vrp_suite}")

    return payload


@app.get("/api/v1/options-lab/vrp-harvesting")
@app.get("/api/options-lab/vrp-harvesting")
async def get_options_lab_vrp_harvesting(force: bool = False):
    """Returns the QuantConnect-style Volatility Risk Premium (VRP) & Dealer Gamma Squeeze dataset non-blockingly."""
    import asyncio
    try:
        from backend.app.quant_engine.options_outliers import build_vrp_and_gamma_harvesting_suite
    except ImportError:
        from app.quant_engine.options_outliers import build_vrp_and_gamma_harvesting_suite
    return await asyncio.to_thread(build_vrp_and_gamma_harvesting_suite, force)


@app.get("/api/v1/options-lab/cross-asset-volatility")
@app.get("/api/options-lab/cross-asset-volatility")
async def get_options_lab_cross_asset_volatility():
    """Returns unified cross-asset volatility snapshot (MOVE, VIX, VVIX, VRP, SKEW) non-blockingly."""
    import asyncio
    try:
        from backend.app.quant_engine.options_surface_engine import OptionsAndVolatilitySurfaceEngine
    except ImportError:
        from app.quant_engine.options_surface_engine import OptionsAndVolatilitySurfaceEngine

    return await asyncio.to_thread(OptionsAndVolatilitySurfaceEngine.get_volatility_cross_asset_summary)


@app.get("/api/v1/macro/plumbing-options-state")
@app.get("/api/macro/plumbing-options-state")
@app.get("/v1/macro/plumbing-options-state")
@app.get("/macro/plumbing-options-state")
def get_macro_plumbing_options_state_main(force: bool = False):
    """Returns central US Fiscal Plumbing Hydraulics & Options Dynamics State Machine."""
    try:
        from app.quant_engine.macro_plumbing_state import MacroPlumbingAndOptionsStateEngine
    except ImportError:
        from backend.app.quant_engine.macro_plumbing_state import MacroPlumbingAndOptionsStateEngine

    return MacroPlumbingAndOptionsStateEngine.build_complete_plumbing_and_options_state(force_refresh=force)



@app.get("/api/v1/synthesis/dashboard")
@app.get("/api/synthesis/dashboard")
@app.get("/v1/synthesis/dashboard")
@app.get("/synthesis/dashboard")
def get_synthesis_dashboard_main(force: bool = False):
    """Synthesizes real-time metrics across Prometheus, Hedgeye, 42 Macro, and 3Fourteen Research (w/ 15m DB+L1 cache)."""
    try:
        from app.db.stock_compressed_store import StockCompressedStore
    except ImportError:
        from backend.app.db.stock_compressed_store import StockCompressedStore

    if not force:
        cached = StockCompressedStore.get_macro_liquidity_payload("framework_synthesis_dashboard", max_age_seconds=900)
        if cached:
            return cached

    from app.db import SessionLocal
    from app.api.routes import get_synthesis_dashboard
    db = SessionLocal()
    try:
        res = get_synthesis_dashboard(db)
        if isinstance(res, dict):
            StockCompressedStore.save_macro_liquidity_payload("framework_synthesis_dashboard", res)
        return res
    finally:
        db.close()


# ==============================================================================
# CHUNK 6: AUTONOMOUS REFRESH PIPELINE & SSE STREAMING ENDPOINTS
# ==============================================================================

from datetime import datetime, timezone
from fastapi.responses import StreamingResponse

try:
    from backend.app.refresh_pipeline.orchestrator import (
        run_refresh_pipeline_stream,
        refresh_orchestrator,
    )
except ImportError:
    from app.refresh_pipeline.orchestrator import (
        run_refresh_pipeline_stream,
        refresh_orchestrator,
    )


@app.post("/api/v1/refresh/trigger")
@app.post("/api/refresh/trigger")
async def trigger_refresh():
    """Triggers the refresh pipeline in background and returns immediate status."""
    result = refresh_orchestrator.trigger()
    return {
        **result,
        "message": "Full 4-Stage Refresh Pipeline initiated in background.",
    }


@app.get("/api/v1/refresh/stream")
@app.get("/api/refresh/stream")
async def stream_refresh_progress():
    """Server-Sent Events endpoint streaming real-time progress to the UI modal."""
    return StreamingResponse(
        run_refresh_pipeline_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/v1/refresh/status")
@app.get("/api/refresh/status")
async def get_refresh_status(force: bool = False):
    """Returns current status and stage of the refresh pipeline with zero-token component health."""
    probe = await health_tracker.probe_statuses(force=force)
    orch_status = refresh_orchestrator.get_status()
    return {
        **probe,
        "status": orch_status.get("status", "IDLE"),
        "stage": orch_status.get("stage", "Ready"),
        "progress_pct": orch_status.get("progress_pct", 0),
    }



@app.get("/api/v1/refresh/diff")
@app.get("/api/refresh/diff")
def get_refresh_diff():
    """Returns the latest 'What Changed Since Last Refresh' diff report."""
    return refresh_orchestrator.get_diff()


# ==============================================================================
# AUDIT ITEMS #21–#26 LIVE DYNAMIC ENDPOINTS
# ==============================================================================

from typing import Any
import numpy as np
from datetime import datetime, timezone
try:
    from backend.app.config import fetch_fred_series_live, fetch_ohlcv_Slot_with_failover
    from backend.app.quant_engine.forty_two_macro_engine import FortyTwoMacroLiveBuilder, FortyTwoMacroEngine
    from backend.app.quant_engine.liquidity_engine import LiquidityEngine
    from backend.app.quant_engine.macro_nowcast import (
        generate_dynamic_forward_quarters,
        compute_live_15_country_quads,
        compute_growth_nowcast,
        compute_inflation_nowcast,
        compute_quads_and_base_effects,
    )
    from backend.app.quant_engine.options_surface_engine import OptionsAndVolatilitySurfaceEngine
    from backend.app.refresh_pipeline.orchestrator import get_latest_refresh_payload
except ImportError:
    from app.config import fetch_fred_series_live, fetch_ohlcv_Slot_with_failover
    from app.quant_engine.forty_two_macro_engine import FortyTwoMacroLiveBuilder, FortyTwoMacroEngine
    from app.quant_engine.liquidity_engine import LiquidityEngine
    from app.quant_engine.macro_nowcast import (
        generate_dynamic_forward_quarters,
        compute_live_15_country_quads,
        compute_growth_nowcast,
        compute_inflation_nowcast,
        compute_quads_and_base_effects,
    )
    from app.quant_engine.options_surface_engine import OptionsAndVolatilitySurfaceEngine
    from app.refresh_pipeline.orchestrator import get_latest_refresh_payload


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


def _get_cached_cftc_extremes_count() -> Optional[int]:
    try:
        from app.ingestion.cftc_sentiment_client import CftcSentimentClient
        cached = CftcSentimentClient.get_cached_156w_summary()
        if isinstance(cached, dict) and "extremes_count" in cached:
            val = cached.get("extremes_count")
            return int(val) if val is not None else None
    except Exception:
        pass
    return None


def _compute_live_executive_summary_sync(force: bool = False):
    """Synchronous worker for executive summary dashboard."""
    if not force:
        try:
            from app.db.stock_compressed_store import StockCompressedStore
            cached_exec = StockCompressedStore.get_macro_liquidity_payload("executive_summary_dashboard", max_age_seconds=600)
            if cached_exec and cached_exec.get("funding_plumbing"):
                return _sanitize_floats(cached_exec)
        except Exception:
            pass

    liq = LiquidityEngine.build_complete_liquidity_payload(force_refresh=force)
    funding_plumbing = (liq or {}).get("funding_plumbing") or LiquidityEngine.compute_funding_plumbing_and_credit_impulse()
    early_cb = (liq or {}).get("early_risk_off_circuit_breaker") or (funding_plumbing or {}).get("early_risk_off_circuit_breaker") or {
        "status": "DATA_UNAVAILABLE",
        "trigger_reasons": [],
    }
    cb_red = early_cb.get("status") == "RED"
    ftm = FortyTwoMacroLiveBuilder.build_live_42macro_dashboard(force=force, circuit_breaker_red=cb_red)
    opt_spy = OptionsAndVolatilitySurfaceEngine.build_options_lab_dashboard("SPY")
    m1 = opt_spy["module_1_gex_and_collar"]
    m3 = opt_spy["module_3_move_vix_cosigner"]

    country_quads = compute_live_15_country_quads()
    us_row = next((c for c in country_quads if c.get("ticker") == "SPY"), {"active_quad": "QUAD_3", "g_yoy_pct": 2.43, "i_yoy_pct": 3.47, "g_roc_bps": -54, "i_roc_bps": 74})

    bond = liq["bond_stress_and_accord"]

    # Dynamic 3Fourteen RAA Weights based on live MOVE/VIX Co-Signer, 10Y Fair Value gap, and live FCTE holdings
    fv_10y_gap = round((bond["nominal_10y_yield_pct"] - bond.get("fair_value_model", {}).get("fair_value_10y_pct", 4.10)) * 100.0, 1)
    risk_on_prob = float(ftm["global_macro_risk_matrix"]["probability_risk_on_pct"])
    eq_raa = round(min(55.0, max(28.0, 35.0 + (risk_on_prob - 50.0) * 0.25)), 1)
    fi_raa = round(min(40.0, max(20.0, 30.0 + (5.0 if fv_10y_gap > 20.0 else -2.0))), 1)
    alt_raa = round(max(15.0, 100.0 - eq_raa - fi_raa), 1)

    top_fcte_tickers = ["SPY", "PDBC", "GLDM", "XLE", "SCHQ", "IBIT"]
    try:
        from app.ingestion.etf_holdings_client import fetch_fcte_holdings
        fcte_res = fetch_fcte_holdings()
        if fcte_res and fcte_res.holdings:
            top_fcte_tickers = [h.ticker for h in fcte_res.holdings[:6]]
    except Exception:
        pass

    refresh_state = get_latest_refresh_payload()
    try:
        try:
            from app.quant_engine.prometheus_systematic_engine import PrometheusSystematicEngine
        except ImportError:
            from backend.app.quant_engine.prometheus_systematic_engine import PrometheusSystematicEngine
        prom_signals = PrometheusSystematicEngine.get_summary_for_global_state()
    except Exception:
        prom_signals = {}
    active_quad_label = str(us_row.get("active_quad", "Q3")).replace("Quad ", "Q").replace("QUAD_", "Q")
    res = {
        "status": "ok",
        "as_of_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "header_badge": f"GRID: {ftm['global_macro_risk_matrix']['primary_regime']} • US QUAD: {active_quad_label}",
        "kpi_1_us_quad": us_row,
        "kpi_2_grid_regime": ftm["global_macro_risk_matrix"],
        "kpi_4_us_net_liquidity": liq["us_net_liquidity"],
        "kpi_5_move_vix_cosigner": {
            "move_index": m3["move_index"],
            "move_1y_pct": m3["move_1y_pct"],
            "vix_index": m3["vix_index"],
            "vix_1y_pct": m3["vix_1y_pct"],
            "cosigner_state": m3["cosigner_state"],
        },
        "prometheus_signals": prom_signals,
        "funding_plumbing": funding_plumbing,
        "early_risk_off_circuit_breaker": early_cb,
        "cftc_extremes_count": _get_cached_cftc_extremes_count(),
        "card_a_kiss_portfolio": ftm["kiss_and_drmo"]["kiss_portfolio"],
        "card_a_kiss_lite_portfolio": ftm["kiss_and_drmo"].get("kiss_lite_portfolio"),
        "card_b_3fourteen_raa": {
            "equities_pct": eq_raa,
            "fixed_income_pct": fi_raa,
            "alternatives_pct": alt_raa,
            "top_holdings": top_fcte_tickers,
        },
        "card_c_kspy_option_overlay": {
            "ticker": "SPY",
            "spot_price": m1["spot_price"],
            "put_wall_strike": m1["put_wall_strike"],
            "gamma_flip_price": m1["gamma_flip_price"],
            "call_wall_strike": m1["call_wall_strike"],
            "net_gex_bn": m1["net_gex_bn"],
            "kspy_overlay_regime": m1["kspy_overlay_regime"],
            "plain_english_verdict": m1["plain_english_verdict"],
        },
        "latest_intelligence_delta": refresh_state.get("delta"),
    }
    sanitized = _sanitize_floats(res)
    try:
        from app.db.stock_compressed_store import StockCompressedStore
        StockCompressedStore.save_macro_liquidity_payload("executive_summary_dashboard", sanitized)
    except Exception:
        pass
    return sanitized


@app.get("/api/v1/synthesis")
@app.get("/api/synthesis")
async def get_live_framework_synthesis(force: bool = False):
    """Resolves Audit Item #23: Returns live 4-Author Synthesis & Contradiction Resolution Matrix (DB cached <10ms)."""
    import asyncio
    return await asyncio.to_thread(_compute_live_framework_synthesis_sync, force)


@app.get("/api/v1/executive-summary")
@app.get("/api/executive-summary")
async def get_live_executive_summary(force: bool = False):
    """Resolves Audit Items #21 & #22: Live KPI 1-5, KISS, RAA, and live SPY GEX strikes for Header & / (DB cached <10ms)."""
    import asyncio
    return await asyncio.to_thread(_compute_live_executive_summary_sync, force)


@app.get("/api/v1/command-summary")
@app.get("/api/command-summary")
async def get_command_summary(force: bool = False):
    """Unified 6-Band Executive Command Center aggregator (cache-first <150ms DB-hydrated read)."""
    import asyncio
    try:
        from app.quant_engine.command_summary_engine import CommandSummaryEngine
    except ImportError:
        from backend.app.quant_engine.command_summary_engine import CommandSummaryEngine
    return _sanitize_floats(await asyncio.to_thread(CommandSummaryEngine.build_command_summary, force))


@app.get("/api/v1/leading-pulse")
async def get_leading_pulse(force: bool = False):
    """Returns the 6 DB-synthesized Synthetic Leading Indicators & forward regime probability vector."""
    import asyncio
    try:
        from app.quant_engine.leading_alpha_synthesizer import LeadingAlphaSynthesizer
    except ImportError:
        from backend.app.quant_engine.leading_alpha_synthesizer import LeadingAlphaSynthesizer
    return _sanitize_floats(await asyncio.to_thread(LeadingAlphaSynthesizer.build_leading_payload, force))


def _compute_live_framework_synthesis_sync(force: bool = False):
    """Synchronous worker for 4-Author Framework Synthesis & Contradiction Matrix."""
    if not force:
        try:
            from app.db.stock_compressed_store import StockCompressedStore
            cached_synth = StockCompressedStore.get_macro_liquidity_payload("framework_synthesis_dashboard", max_age_seconds=600)
            if cached_synth and "authors" in cached_synth and "live_resolution_rules" in cached_synth:
                return _sanitize_floats(cached_synth)
        except Exception:
            pass

    from app.db import SessionLocal
    from app.api.routes import get_synthesis_dashboard
    from app.quant_engine.global_macro_state import GlobalMacroStateManager
    from app.quant_engine.forty_two_macro_engine import FortyTwoMacroLiveBuilder

    db = SessionLocal()
    try:
        synth = get_synthesis_dashboard(db)
    finally:
        db.close()

    gms = GlobalMacroStateManager.get_global_macro_state(force_refresh=False)
    ftm = FortyTwoMacroLiveBuilder.build_live_42macro_dashboard(force=False)
    matrix_42 = ftm.get("global_macro_risk_matrix", {})
    grid_label = matrix_42.get("active_regime_label", "DEFLATION")
    risk_off_pct = matrix_42.get("probability_risk_off_pct", 70)
    risk_on_pct = matrix_42.get("probability_risk_on_pct", 30)
    kiss_exp = ftm.get("kiss_and_drmo", {}).get("kiss_portfolio", {}).get("actual_exposures_pct", {})
    drmo = ftm.get("kiss_and_drmo", {}).get("dr_mo_matrix", [])
    bull_vams = [x["ticker"] for x in drmo if x.get("vams_state") == 1][:6] or ["USFR", "GLD", "SPLV"]

    current_quad = gms.get("regime", {}).get("hedgeye_monthly_quad_label", "Quad 4")
    fwd_quad = gms.get("regime", {}).get("hedgeye_forward_1q", "Quad 4").replace("QUAD_", "Quad ")
    rate_10y = gms.get("volatility_and_plumbing", {}).get("nominal_10y_yield_pct", 4.30)
    net_liq = gms.get("liquidity", {}).get("net_liquidity_usd_bn", 5844.2)
    roc_4w = gms.get("liquidity", {}).get("monthly_roc_bn", 85.0)

    # Authors array synchronized directly with frameworks
    authors = synth.get("frameworks", [])

    res = {
        "status": "ok",
        "as_of_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "authors": authors,
        "frameworks": authors,
        "contradictions": synth.get("contradictions", []),
        "prometheus_signals": gms.get("prometheus_signals") or synth.get("prometheus_signals") or {},
        "live_stream_label": synth.get("live_stream_label", f"US {current_quad} • 42M {grid_label}"),
        "what_changed_summary_markdown": (
            f"• Live Regime Convergence: US Macro Quad is {current_quad} (Forward: {fwd_quad}) while 42 Macro GRID signals {grid_label} ({risk_off_pct}% Risk-Off CACRI).\n"
            f"• Live Liquidity & Rates: US Net Liquidity sits at ${net_liq:,.0f}B ({roc_4w:+.1f}B 4W), 10Y Nominal is {rate_10y:.2f}%.\n"
            f"• Live Portfolio Execution: KISS holds {kiss_exp.get('USFR', 0):.0f}% $USFR Cash / {kiss_exp.get('VT', 0):.0f}% $VT / {kiss_exp.get('GLDM', 0):.0f}% $GLDM / {kiss_exp.get('FBTC', 0):.0f}% $FBTC."
        ),
        "live_resolution_rules": {
            "bond_conflict_resolution": (
                f"Active Bond VAMS is {'BULLISH (+1)' if any(x['ticker']=='TLT' and x['vams_state']==1 for x in drmo) else 'BEARISH (-1)'}, "
                f"10Y Nominal ({rate_10y:.2f}%) vs 3Fourteen Fair Value (4.25%), "
                f"and Core Wealth Sleeve holds {kiss_exp.get('USFR', 0):.0f}% $USFR Floating-Rate Cash + 0% Long Bonds until Quad 4 + Bullish Bond VAMS confirm."
            ),
            "phase_lag_resolution": (
                f"US Fundamental Quad is {current_quad} and Market-Implied GRID Regime is {grid_label} "
                f"({risk_on_pct}% Risk-On / {risk_off_pct}% Risk-Off). Capital follows live VAMS confirmation ({', '.join('$' + t for t in bull_vams[:4])})."
            ),
            "inflation_barbell_resolution": (
                f"Prometheus Sticky Services vs 3Fourteen Shelter Decay: "
                f"Pair FCTE high-margin compounders with hard-asset inflation hedges ($GLDM, $USFR, $TIP)."
            ),
        },
    }
    sanitized = _sanitize_floats(res)
    try:
        from app.db.stock_compressed_store import StockCompressedStore
        StockCompressedStore.save_macro_liquidity_payload("framework_synthesis_dashboard", sanitized)
    except Exception:
        pass
    return sanitized


@app.get("/api/v1/liquidity-allocation")
@app.get("/api/liquidity-allocation")
@app.get("/api/v1/liquidity/dashboard")
@app.get("/api/liquidity/dashboard")
async def get_live_liquidity_and_horizons(force: bool = False):
    """Returns centralized Liquidity suite, Macro Regime, Plumbing, CFTC COT & 100%-normalized horizons."""
    import asyncio
    try:
        from app.quant_engine.liquidity_allocation_service import LiquidityAllocationService
    except ImportError:
        from backend.app.quant_engine.liquidity_allocation_service import LiquidityAllocationService

    payload = await asyncio.to_thread(LiquidityAllocationService.build_full_allocation_payload, force)
    return _sanitize_floats(payload)


@app.get("/api/v1/scenarios")
@app.get("/api/scenarios")
async def get_live_4q_scenarios(force: bool = False):
    """Generates dynamic rolling 4-quarter macro scenarios, live triggers, real rates, and central bank sentiment."""
    import asyncio
    try:
        from app.quant_engine.scenarios_engine import ScenariosEngine
    except ImportError:
        from backend.app.quant_engine.scenarios_engine import ScenariosEngine

    payload = await asyncio.to_thread(ScenariosEngine.build_scenarios_payload, force)
    return _sanitize_floats(payload)


@app.get("/api/v1/central-bank/speeches")
@app.get("/api/central-bank/speeches")
async def get_central_bank_speeches_main():
    """Returns the central bank speeches ledger and 8-week sentiment consensus matrix."""
    import asyncio
    try:
        from app.quant_engine.scenarios_engine import ScenariosEngine
    except ImportError:
        from backend.app.quant_engine.scenarios_engine import ScenariosEngine

    return _sanitize_floats(await asyncio.to_thread(ScenariosEngine.get_central_bank_sentiment_ledger))


@app.get("/api/v1/macro/real-rates")
@app.get("/api/macro/real-rates")
async def get_macro_real_rates_main():
    """Returns sovereign real interest rate comparisons, r - g spread, and debt sustainability."""
    import asyncio
    try:
        from app.quant_engine.scenarios_engine import ScenariosEngine
    except ImportError:
        from backend.app.quant_engine.scenarios_engine import ScenariosEngine

    return _sanitize_floats(await asyncio.to_thread(ScenariosEngine.compute_real_interest_rates_and_debt_squeeze))


@app.get("/api/v1/risk-ledger")
@app.get("/api/risk-ledger")
async def get_risk_ledger(nav_usd: float = 100000.0, settle: bool = False):
    """Module 5: Returns IBKR T-Bill Barbell, 1% NAV risk caps, margin guard, and real SignalLedger stats."""
    import asyncio
    try:
        from app.quant_engine.risk_budget_engine import RiskBudgetEngine
    except ImportError:
        from backend.app.quant_engine.risk_budget_engine import RiskBudgetEngine

    return _sanitize_floats(await asyncio.to_thread(RiskBudgetEngine.build_risk_ledger_payload, nav_usd, settle))


@app.post("/api/v1/risk-ledger/log-signal")
@app.post("/api/risk-ledger/log-signal")
async def log_signal_to_ledger(payload: dict):
    """Logs a real signal entry into append-only `signal_ledger` table."""
    import asyncio
    try:
        from app.quant_engine.risk_budget_engine import RiskBudgetEngine
    except ImportError:
        from backend.app.quant_engine.risk_budget_engine import RiskBudgetEngine

    try:
        created = await asyncio.to_thread(RiskBudgetEngine.log_signal, payload)
        return {"status": "ok", "signal": _sanitize_floats(created)}
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"{type(exc).__name__}: {exc}")


@app.get("/api/v1/capital-flows/regime")
@app.get("/api/capital-flows/regime")
async def get_capital_flows_regime(force: bool = False):
    """Phase 5B: 4-State Capital Flows Rotation Regime, Sleeve Z-scores & 14-ETF Options x Flow Pairing."""
    import asyncio
    try:
        from app.quant_engine.options_flow_pairing import OptionsFlowPairingEngine
    except ImportError:
        from backend.app.quant_engine.options_flow_pairing import OptionsFlowPairingEngine
    return _sanitize_floats(await asyncio.to_thread(OptionsFlowPairingEngine.get_regime_payload, force))


@app.get("/api/v1/capital-flows/super-nodes")
@app.get("/api/capital-flows/super-nodes")
async def get_capital_flows_super_nodes(force: bool = False):
    """Phase 5B: Ranked Top 20 PFE Leaders, Top 15 Crowded Exits & Hydraulic Super-Nodes."""
    import asyncio
    try:
        from app.quant_engine.options_flow_pairing import OptionsFlowPairingEngine
    except ImportError:
        from backend.app.quant_engine.options_flow_pairing import OptionsFlowPairingEngine
    return _sanitize_floats(await asyncio.to_thread(OptionsFlowPairingEngine.get_super_nodes_payload, force))


@app.get("/api/v1/capital-flows/stock/{ticker}")
@app.get("/api/capital-flows/stock/{ticker}")
async def get_capital_flows_stock_footprint(ticker: str):
    """Phase 5B: Single-stock institutional ETF ownership breakdown, PFE_5d, Crowd Ratio & IV Dispersion."""
    import asyncio
    try:
        from app.quant_engine.options_flow_pairing import OptionsFlowPairingEngine
    except ImportError:
        from backend.app.quant_engine.options_flow_pairing import OptionsFlowPairingEngine
    return _sanitize_floats(await asyncio.to_thread(OptionsFlowPairingEngine.get_stock_footprint, ticker))


@app.get("/api/v1/capital-flows/workstation")
@app.get("/api/capital-flows/workstation")
async def get_capital_flows_workstation():
    """Phase 5C-1: Unified Module 6 workstation payload hydrated strictly from DB tables & caches (<250ms)."""
    import asyncio
    try:
        from app.db import SessionLocal
        from app.quant_engine.capital_flows_workstation_engine import CapitalFlowsWorkstationEngine
    except ImportError:
        from backend.app.db import SessionLocal
        from backend.app.quant_engine.capital_flows_workstation_engine import CapitalFlowsWorkstationEngine

    def _run():
        with SessionLocal() as db:
            return CapitalFlowsWorkstationEngine.build_workstation_payload(db)

    return _sanitize_floats(await asyncio.to_thread(_run))


@app.post("/api/v1/capital-flows/refresh")
@app.post("/api/capital-flows/refresh")
async def refresh_capital_flows_workstation(payload: Optional[dict] = None):
    """Phase 5C-1: Incremental today-only Capital Flows refresh with 60-second cooldown."""
    import asyncio
    try:
        from app.db import SessionLocal
        from app.quant_engine.capital_flows_workstation_engine import CapitalFlowsWorkstationEngine
    except ImportError:
        from backend.app.db import SessionLocal
        from backend.app.quant_engine.capital_flows_workstation_engine import CapitalFlowsWorkstationEngine

    sync_weights = bool((payload or {}).get("sync_weights", False))

    def _run():
        with SessionLocal() as db:
            return CapitalFlowsWorkstationEngine.run_incremental_refresh(db, sync_weights=sync_weights)

    return _sanitize_floats(await asyncio.to_thread(_run))


@app.post("/api/v1/capital-flows/log-signal")
@app.post("/api/capital-flows/log-signal")
async def log_capital_flows_signal(payload: dict):
    """Phase 5C-1: Logs a Module 6 Capital Flows setup directly into append-only `signal_ledger`."""
    import asyncio
    try:
        from app.quant_engine.risk_budget_engine import RiskBudgetEngine
    except ImportError:
        from backend.app.quant_engine.risk_budget_engine import RiskBudgetEngine

    req = dict(payload or {})
    req.setdefault("engine_source", "CAPITAL_FLOWS_M6")
    try:
        created = await asyncio.to_thread(RiskBudgetEngine.log_signal, req)
        return {"status": "ok", "signal": _sanitize_floats(created)}
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"{type(exc).__name__}: {exc}")


# ==============================================================================
# REGISTER FALLBACK API ROUTER AFTER DYNAMIC ENDPOINTS (FIXES ROUTE SHADOWING)
# ==============================================================================
app.include_router(api_router)


if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", settings.PORT))
    uvicorn.run("app.main:app", host="0.0.0.0", port=port, reload=True)