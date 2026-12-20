# Macro Nowcast - Agent Guidelines & Rules

## Project Structure
- `frontend/`: Web Application (Next.js 15, React 19, Tailwind CSS). Deploys to Cloudflare Pages (`https://macro-nowcast.pages.dev`).
- `backend/`: Quant engine and ingestion pipelines (FastAPI, Python).
- `android_app/`: **Local Mobile / APK Container**. Isolated native wrapper app for Android (Capacitor 7 + Gradle).

## Core Rules & Separation Directives
1. **Strict Mobile / Web Separation**:
   - All Android APK and mobile app development work files must be kept exclusively inside `android_app/`.
   - Never inject Capacitor packages, Android folders, Gradle configs, or APK artifacts into `frontend/`.
   - Keep `frontend/` dedicated purely to the web project.
2. **Exclusion from Git & Cloudflare**:
   - `android_app/` and all `*.apk` files are local-only and excluded in `.gitignore` and `.cfignore`.
   - Never stage, commit, or push native Android build trees or APK binaries to the repository.
   - Cloudflare Pages builds must never process or be affected by mobile work files.

## Historical Data, Refresh & DB/LLM Optimization Rules (Existing & Future Pages)
1. **Non-Revisable ("No-Change") Historical Data**:
   - Settled market prices/OHLCV, yields, credit spreads, FX rates, daily TGA balances (`TGA_DAILY`), settled options vol rows (`OptionsVolHistory`), past daily stock news (`stock_daily_news_cache`), and static archives are final past release and MUST NOT be refreshed or overwritten by Global Refresh or page-level refreshes.
   - All normal/page refreshes must treat settled past records as strictly append-only for genuinely new dates (e.g., fetch trailing `5d` / `6mo` and merge via `combine_first` rather than re-downloading full multi-year histories).
2. **Revisable Macroeconomic Data (90-Day / 3-Month Cutoff)**:
   - Revisable macro/agency series (GDP, CPI/PCE, JOLTS, payrolls, M2, MTS outlays, CFTC COT, buyback quarters, etc.) older than 3 months (90 days) MUST NOT be refreshed by Global Refresh or page-level refreshes.
   - Always enforce via `backend/app/db/historical_policy.py` (`REVISABLE_LOOKBACK_DAYS = 90`, `FRED_NON_REVISABLE_SERIES`, `should_update_existing_row`, `values_materially_equal`). Any new non-revised series must be registered in `FRED_NON_REVISABLE_SERIES`.
3. **DB & LLM Data Flow Optimization**:
   - Exclude stale/non-revised historical data from DB writes: use `StockCompressedStore` ZLIB wire compression (`macro_liquidity_cache` / `encode_compressed_json`), semantic-hash no-op suppression (`compute_semantic_hash` / `skip_if_unchanged_within_sec`), L1 RAM caching for immutable tables, and float-tolerance diff checks (`values_materially_equal`).
   - Exclude stale/non-revised historical data from LLM prompts: never re-send already-cached immutable days or unchanged media/quant snapshots to Groq LLM.
4. **No Duplicate Page-Level Full/Slow Rebuild Controls**:
   - Future pages MUST NOT add separate `"Full Rebuild"`, `"Rebuild All Tiers"`, `?force_slow=true`, or `mode=full` buttons for slow or historical Economy data. Page-level refresh controls must remain lightweight/incremental and respect DB TTL caches (default `force=False` on refresh endpoints).
5. **Centralized Economy Historical Resync & Mandatory Duplicate Check**:
   - Any future page introducing new Economy-related historical, slow-moving, or "no-change" datasets (excluding Options Replay) MUST register its reload/resync logic inside `backend/app/refresh_pipeline/economy_resync.py` (`EconomyHistoricalResyncOrchestrator`, exposed via `POST /api/v1/refresh/economy-history` and triggered from the center-aligned `"Resync Economy Historical Data"` button + data-usage warning at the bottom of the `/` Summary page). Update the Summary page warning text (`frontend/src/app/page.tsx`) if a major new source category is added.
   - **Mandatory Pre-Add Duplicate Check**: Before adding any series, external fetch, or DB write to `economy_resync.py`, audit `build_all_economy_fred_series()`, `macro_series`, `macro_liquidity_cache`, and existing stages in `economy_resync.py` to confirm it is NOT already fetched or written elsewhere. Downstream engines in `economy_resync.py` MUST hydrate from freshly committed DB rows (`force_network=False`) instead of issuing duplicate external HTTP requests or Neon writes.
   - **Options Replay Exclusion**: NEVER include Options Replay / MarketData.app options backfill tables (`options_backfill_daily_summary`, `options_strike_daily_archive`, `options_daily_replay_ledger`) in `economy_resync.py`.

## Help & Tutorial Synchronization (`frontend/src/app/help/`)
- All 5 main decision modules (`/`, `/options-lab`, `/trade-ideas-2`, `/stock-xray`, `/risk-ledger`) include an **`Explain this page`** header link opening a dedicated plain-English guide (`/help/macro-command`, `/help/options-lab`, `/help/trade-ideas`, `/help/stock-xray`, `/help/risk-ledger`) in a new browser window.
- **Mandatory Maintenance Rule**: Whenever any indicator, metric, framework, algorithm, scanner, tab, major section, or asset-allocation rule on one of the 5 main pages meaningfully changes, **update the corresponding guide in `frontend/src/lib/helpGuidesData.ts` and schematic in `frontend/src/components/HelpDiagrams.tsx`** in the same change set so tutorials, scenarios, and next-trade guidance always reflect live behavior.



