# Antigravity IDE Specification: `Trade Ideas 2` (`/trade-ideas-2`) — Autonomous Multi-Horizon Discovery Engine

> **Copy-Paste Prompt for Antigravity IDE:**
> *"Read `antigravity_trade_ideas_2_spec.md` and build the new `/trade-ideas-2` page ('Trade Ideas 2') with a nav link placed immediately next to `Trade Ideas` in `frontend/src/lib/navigation.ts` (synchronizing both Top Header and Bottom Footer). Implement the backend discovery orchestrator (`backend/app/quant_engine/trade_ideas_2_engine.py`), wire all 8 Short-Horizon (`S1–S4`) and Long-Horizon (`L1–L4`) dynamic scanners into `GlobalMacroStateManager`, `stock_analyzer.py`, `vp_engine.py`, `meta_labeling.py`, `options_dual_clock.py` + `iv_greeks_solver.py`, and `economy_resync.py` (registering the 6 new FRED bottleneck series and slow-moving DB tables under `historical_policy.py`). Render pitched ideas using the exact scorecard layout from `/trade-ideas`, upgraded with 100% dynamic data, non-clipping `MetricTip` glossaries on all jargon, short plain-English scorecard summaries, and bottom-of-section Actionable Verdicts + 'Where & What to Look Next' Trade Advisors. Strictly enforce `AGENTS.md`: zero hardcoded fallbacks, zero duplicate page-level Full Rebuild buttons, never touch `android_app/` or Options Replay tables."*

## 1. Fundamental Architecture, Global Integration & Centralization Audit

### 1.1 Alignment With Project-Global Macro Regime & Shared Engines

* **Global Macro Regime (`GlobalMacroStateManager`):** `Trade Ideas 2` **must** read the canonical `global_macro_state_master` (Hedgeye Monthly Quad, Forward 1Q Quad, 42 Macro GRID, US Net Liquidity, Cem Karsan OpEx Cycle, Dealer GEX, MOVE Index, Accord 2.0, plus Prometheus `fcti_z` / `derisk_bubble_status` when present). It uses this central state both in the top **Macro Context Header Strip** (matching `/trade-ideas`) and to apply a **Macro Alignment Boost (+0–20 pts)** or **Deflation/Stress Risk Throttle** to every candidate.

* **Centralized Functions Reused (Zero Duplication):**

  1. `SingleStockXRayEngine.fetch_sec_edgar_12q_financials(ticker)` (`stock_analyzer.py`) → Reused directly for **YoY Diluted Share Count** (`L1` No-Dilution Gate) and **5Y Net Margin vs. TTM Margin** (`S3` Peak-Margin Earnings Bubble).

  2. `VPEngine._fit_lppl_window(log_prices)` & `Capital Cycle 3.0` & `OECD G10 CLI` (`vp_engine.py`) → Export/wrap `_fit_lppl_window` as a shared utility so `S3` can run LPPL climax detection on *any* extended ticker dynamically, and use `OECD CLI` (independent macro data) for `L2`.

  3. `options_dual_clock.py` + `iv_greeks_solver.py` → Shared live options/skew confirmation (uses `MarketData.app` when cached/available, falling back seamlessly to free `yfinance` `.option_chain()` + `iv_greeks_solver.py`).

  4. `meta_labeling.py` → Shared **ML4T Triple-Barrier Meta-Labeling** (Probability of Profit `PoP %`, Upper Profit Target, Lower Stop-Loss) applied to every pitched scorecard on `/trade-ideas-2` just like `/trade-ideas`.

  5. `BenchmarkETFCacheManager` & `UniverseProvider` → Centralized OHLCV & expanded universe provider (upgraded once so all pages benefit).

* **Static / Buggy Components Fixed (Zero Hardcoding):**

  * Unlike `/trade-ideas` (which relies on a static `TRADE_IDEAS_UNIVERSE`), `/trade-ideas-2` is **100% dynamic discovery** across equities, microcaps, 35 country ETFs, 26 commodities/FX, and live SEC filings.

  * **Do NOT** call `compute_live_15_country_quads()` inside `L2` (audit showed lines 455–462 of `macro_nowcast.py` derive country Quads from 3M/6M ETF price returns—using it alongside a price breakout would double-count momentum).

  * **Do NOT** use `buybacks_engine.py` for small/microcap dilution in `L1` (line 1565 is S&P 500 only). Use `stock_analyzer.py` YoY Diluted Shares instead; keep `buybacks_engine.py` for S&P 500 sector context only.

  * **Leading / Coincidental Indicators Only:** Eliminated lagging 200-day SMA triggers in `L2` (replaced with fast 40–60d Donchian Base + Higher Low + 50d EMA), replaced fixed calendar spin-off waits with live **Float Turnover Exhaustion**, and prioritized leading physical/order-book data (`AMTMUO`, `NEWORDER`, `PPICRM`, `ISM New Orders − Customer Inventories`, `TLMFGCONS`).

## 2. Smart DB Storage, `historical_policy.py` & `economy_resync.py` Rules

All new data follows `backend/app/db/historical_policy.py` (`REVISABLE_LOOKBACK_DAYS = 90`, `FRED_NON_REVISABLE_SERIES`, `should_update_existing_row`, `values_materially_equal`) and `StockCompressedStore` ZLIB compression with `compute_semantic_hash` no-op suppression:

| Dataset | Volatility / Revision Class | DB Table / Cache Key | Refresh Cadence & Policy | 
| ----- | ----- | ----- | ----- | 
| **BEA Input-Output Total Requirements (402 industries) & SEC ASC 280 10% Customer Graph** | Static / Annual | `StockCompressedStore` key `bea_io_supply_graph_v1` (DB only—never held permanently in RAM) | **Annual / On-Demand only.** Never refreshed by Global Refresh. | 
| **35-Country ETF Metadata & Terms-of-Trade Commodity Map + Russell 2000/Microcap Universe (`IWM`/`IWC` CSV)** | Slow-Moving | `StockCompressedStore` key `trade_ideas_2_universe_v1` | **Monthly (30d DB TTL).** Stored in DB, loaded only during scanner run. | 
| **6 New FRED Bottleneck Series** (`AMTMUO`, `NEWORDER`, `PPICRM`, `PPIITM`, `TLMFGCONS`, `TLPWRCONS`) | Revisable Macro | `macro_series` (via `economy_resync.py` Stage 1) | **Global Refresh:** trailing 90-day revision window ONLY (`REVISABLE_LOOKBACK_DAYS = 90`). **Full history:** ONLY via `POST /api/v1/refresh/economy-history`. | 
| **SEC Form 4 Insider Clusters, Form 10 Spin-Offs, 13D/13G Stakes, 10-Q Text Diffs** | Non-Revisable Past Filings | `StockCompressedStore` keys `ti2_form4_clusters_v1`, `ti2_spinoff_watchlist_v1`, `ti2_10q_diffs_v1` (or lightweight SQLAlchemy tables indexed by `cik + accession_no`) | **Strictly Append-Only.** Already-processed `accession_no` filings are **never** re-fetched or re-sent to Groq LLM! | 
| **Settled Daily OHLCV & Computed `trade_ideas_2` Master Payload** | Non-Revisable Past Closes | `BenchmarkETFCacheManager` + `StockCompressedStore` key `trade_ideas_2_master_v1` | Append-only trailing `5d` OHLCV merge; master payload cached in DB (6h TTL) + L1 RAM (15m TTL) with semantic-hash no-op write skip. | 

### Required Amendments to `backend/app/refresh_pipeline/economy_resync.py`

1. **Pre-Add Duplicate Check:** Confirmed `AMTMUO`, `NEWORDER`, `PPICRM`, `PPIITM`, `TLMFGCONS`, and `TLPWRCONS` are **not** yet in `settings.FRED_SERIES` or `VP_AND_MACRO_EXTRA_FRED_SERIES`.

2. Add these 6 series to `VP_AND_MACRO_EXTRA_FRED_SERIES` in `economy_resync.py` so Stage 1 ingests them in a single pass into `macro_series`.

3. In Stage 8 of `economy_resync.py`, hydrate the bottleneck macro lead summary from freshly committed `macro_series` rows (`force_network=False`) and rebuild `trade_ideas_2_master_v1`. **Explicitly keep all Options Replay tables excluded.**

4. Update the `"Resync Economy Historical Data"` warning note in `frontend/src/app/page.tsx` only if adding BEA/SEC supply-chain archives to resync (or keep BEA annual refresh separate).

## 3. Backend Discovery Engine (`backend/app/quant_engine/trade_ideas_2_engine.py`)

Expose `GET /api/v1/trade-ideas-2?force=false` (default `force=false`, offloaded via `asyncio.to_thread` so `/ping` stays `< 50ms`). All algorithms follow the **2 Hard Gates + Weighted Conviction Score (0–100)** design (`Tier 1 High-Conviction >= 70`, `Tier 2 Early Watch 50–69`):

### Short-Horizon Scanners (1–3+ Months)

1. **`S1` — "Coiled Spring" Stage-1 Consolidation Breakout (Daily):**

   * *Hard Gates:* `(1)` Anti-Bubble/Base (`25–75%` below 3Y high OR `>= 90d` flat base + bottom-25% volatility contraction + flattening 200d SMA); `(2)` Fast Breakout (`Low_20d > Low_60d` + 40–60d Donchian High close on 5d avg RVOL `> 1.25x`).

   * *Boosters:* **Options Confirmation (+20 pts, strictly optional—never drops non-optionable stocks/microcaps)**, Macro Alignment (+20), No-Dilution & Solvency (+15).

2. **`S2` — CFTC COT Commercial Extreme + Unwind Trigger (Weekly):**

   * *Note:* Read from `CftcSentimentClient` (upgrade `cftc_sentiment_client.py` to add Disaggregated `kh3c-gbw2.json` + TFF `gpe5-46if.json`, fix the 52-week `percentile_3y` bug to 156 weeks, and add 4-week unwind velocity + OPEX/25Δ Skew overlay across the 26 Commodities/FX tickers).

3. **`S3` — Bubble Climax & Lopsided-Expansion Short Scanner (Daily):**

   * *Hard Gates:* `(1)` Parabolic extension (`> 60%` 12M gain or 20w MA Departure Z `> +2.0σ` + positive LPPL fit via `vp_engine._fit_lppl_window`); `(2)` Exhaustion (Weekly MACD Bearish Non-Confirmation or climax reversal).

   * *Boosters:* Peak-Margin Earnings Bubble (`TTM Net Margin > 2.0× 5Y median` via `stock_analyzer.py`), negative GEX / steepening put skew (via `MarketData.app` with free `yfinance` + `iv_greeks_solver.py` backup). Outputs defined-risk **Put Spread / Bear Call Spread** targets.

4. **`S4` — "Lazy Prices" 10-Q Diffs & Multi-Tier Supply-Chain Bottleneck Miner (Weekly):**

   * Combines `(a)` 6 new FRED bottleneck series (`AMTMUO`, `NEWORDER`, `PPICRM`, `PPIITM`, `TLMFGCONS`, `TLPWRCONS`) + ISM `New Orders − Customer Inventories`, `(b)` static DB **BEA Input-Output Total Requirements** + **SEC ASC 280 10% Customer Graph** (2nd–4th tier propagation), and `(c)` append-only SEC EFTS 10-Q text diffs (sending *only* newly changed paragraphs to Groq Llama 3.3 70B). Surfaces only linked suppliers still in Stage-1 base or early breakout.

### Long-Horizon Scanners (6–12+ Months)

5. **`L1` — Capital Cycle 3.0 + No-Dilution + Insider Cluster Turnaround (Weekly):**

   * *Stage 1 Watchlist Qualifier:* Sector in `vp_engine.py` Capital Cycle 3.0 contraction + `stock_analyzer.py` `YoY Diluted Share Count <= 0%` + Solvency (`OCF > 0` or `Cash > Debt`) + SEC Form 4 open-market code `P` cluster (`>= 2–3` insiders, `> $100k`, excl. 10b5-1).

   * *Stage 2 Entry Trigger:* Higher low + VCP/base breakout (`RVOL > 1.8x`) + Weekly MACD turn.

6. **`L2` — Global Country ETF Mean-Reversion + Commodity Terms-of-Trade (Weekly):**

   * *Hard Gates:* `(1)` Down `>= 15%` from 3Y high OR `>= 90d` flat base; `(2)` Higher low + 40–60d Donchian High / 50d EMA reclaim (no lagging 200d SMA).

   * *Weighted Score (0–100):* Commodity Terms-of-Trade (`0–25`, neutral `+12` for non-commodity economies), `vp_engine.py` OECD CLI (`0–25`, independent macro), 5d avg RVOL + liquid-tier Options Skew (`0–20`, applied only to `EEM`, `FXI`, `KWEB`, `EWZ`, `EWJ`, `EFA`, `INDA`, `EWY`, `EWW`), Mean-Reversion Runway (`0–15`), USD `UUP` Tailwind (`0–15`).

7. **`L3` — Spin-Off & Index-Deletion Orphan Lifecycle Watchlist (Weekly):**

   * *Pre-Filters:* SEC Form 10 / 10-12B where `SpinCo Mkt Cap < 15% of Parent` + Anti-GarbageCo (`Net Debt / EBITDA < 3.5x`, positive OCF).

   * *3-Stage State Machine:* `WATCH` → `FORCED SELLING` (tracks **Cumulative Float Turnover** `40–60%` + volume decay `< 0.6x` launch avg) → `FLASHING ALARM` (**Amber Pulse** on first C-suite Form 4 buy or 13D/13G `>5%` stake; **Green Flashing Alarm** on accelerating/cluster insider buys + Spin-Off Anchored VWAP reclaim).

8. **`L4` — Commodity & Softs Super-Cycle Base Scanner (Weekly):**

   * *Hard Gates:* Bottom 25th percentile of 5Y range + 60–120d base & Weekly MACD / 50d EMA turn across the 26 Commodities/FX universe, scored by Commercial COT + roll-yield carry + weak `UUP`.

## 4. Frontend UI Specification (`frontend/src/app/trade-ideas-2/page.tsx`)

1. **Navigation Link (`frontend/src/lib/navigation.ts`):**

   * Add `{ label: "Trade Ideas 2", href: "/trade-ideas-2" }` directly next to `Trade Ideas` in `MAIN_NAV_ITEMS` so both the Top Header (`Navigation.tsx`) and Bottom Footer (`Footer.tsx`) stay synchronized automatically.

2. **Header & Sub-Tabs (Matching `/trade-ideas`):**

   * Global Macro Context Strip (Quad, Net Liquidity, OpEx, Dealer GEX, MOVE, Accord 2.0, Prometheus FCTI) with portal `MetricTip` pop-ups.

   * Clean sub-menu tabs:

     * `Short Horizon (1–3M)` (`S1 Coiled Springs`, `S2 COT Extremes`, `S3 Bubble Shorts`, `S4 Supply-Chain Bottlenecks`)

     * `Long Horizon (6–12M)` (`L1 Capital Cycle & Insiders`, `L2 Global Countries + Commodities`, `L4 Commodity Bases`)

     * `Spin-Off Watchlist (Alarms)` (`L3` dedicated 3-stage table/cards with animated Amber Pulse & Green Flashing Alarm badges)

     * `Supply-Chain Bottlenecks` (`S4` BEA/ASC-280 multi-tier dependency map + FRED/ISM bottleneck gauges)

   * Filters: `Tier (All / Tier 1 ≥70 / Tier 2 50–69)`, `Asset Class`, `Algorithm`, and lightweight incremental `Refresh` (respects DB TTL, no "Full Rebuild" button).

3. **Exact Scorecard Parity With `/trade-ideas` + Plain-English Enhancements:**

   * Every pitched idea renders in the exact `/trade-ideas` dark card format:

     * Header: `$TICKER`, Name, Asset/Algorithm tag, **Confluence Score (`82/100 • Tier 1`)** pill, and **Flashing Alarm** pill where applicable.

     * Telemetry Strip: `Live Price | Range % | Weekly/Monthly RSI | vs SPY %ile | 5d RVOL`.

     * Probable Range (`Low $` ↔ `High $`) + **ML4T Triple-Barrier Badge** (`PoP %`, `Tgt $`, `Stop $`).

     * **Short Plain-English Summary:** 2-sentence explanation of *what the data/signals show* and *what a shift in those metrics would mean*.

     * **Portal `MetricTip` Pop-Ups:** Every abbreviation and technical term (`VCP`, `LPPL`, `COT`, `ASC 280`, `BEA I-O`, `vGEX`, `OPEX`, `ML4T`, `VWAP`, `RVOL`, `OECD CLI`, `Form 4 P`, `13D/13G`) wrapped in non-clipping `<MetricTip>` tooltips.

     * Footer: `► Actionable:` (exact entry/structure) and `■ Stop / Invalidation:` (tight level below base higher-low or LPPL invalidation).

4. **Bottom of Every Major Section — Plain-English Verdict & "Next Trade Advisor":**

   * At the bottom of each section (`Short Horizon`, `Long Horizon`, `Spin-Off Watchlist`, `Supply-Chain Bottlenecks`), render a structured, dynamically generated advisor panel:

     * **► Plain-English Verdict:** What the active cluster of signals means for markets, sectors, or the economy right now.

     * **► Next Range of Outcomes & Positioning:** Bull/base/invalidation paths and concrete sizing/hedging guidance aligned with `GlobalMacroStateManager`.

     * **🔗 Where & What to Look Next (Transmission & Confirmation Advisor):** Explicitly names which correlated or causally downstream asset should move next as confirmation (e.g., *"Watch `COPX` & `FXA` to confirm `EWA`/`ECH` breakouts; if `UUP` reclaims its 50d EMA, trim emerging-market exporter sizing"*).

## 5. Verification Checklist

1. Confirm `Trade Ideas 2` appears directly next to `Trade Ideas` in both Top Header and Bottom Footer (`@/lib/navigation`).

2. Run `POST /api/v1/refresh/economy-history` and verify the 6 new FRED bottleneck series (`AMTMUO`, `NEWORDER`, `PPICRM`, `PPIITM`, `TLMFGCONS`, `TLPWRCONS`) persist to `macro_series` with zero duplicate fetches and zero Options Replay writes.

3. Call `GET /api/v1/trade-ideas-2` and verify:

   * Response returns in `< 50ms` on DB/RAM cache hit.

   * Non-optionable stocks/microcaps still appear in `S1`/`L1` (options only boost score).

   * `L2` uses `OECD CLI` + Commodity Terms-of-Trade (not `compute_live_15_country_quads()`).

   * Every pitched scorecard includes ML4T Triple-Barrier targets, plain-English summary, and `MetricTip` coverage, and every major section renders a dynamic Verdict + "Next Trade Advisor".

4. Confirm `android_app/` is untouched and no page-level "Full Rebuild" button exists.

---

## 6. Explicit Backend Module Upgrades, Route Registration & Zero-Key Free Feeds Checklist

To ensure nothing is missed during implementation, Antigravity must explicitly apply these backend upgrades (all **100% free, zero new API keys or external sign-ups required**):

1. **Upgrade `backend/app/ingestion/cftc_sentiment_client.py`:**
   * Add **Disaggregated Futures & Options** (`https://publicreporting.cftc.gov/resource/kh3c-gbw2.json` — Producer/Merchant Commercials vs. Managed Money for Commodities/Softs/Metals/Energy) and **Traders in Financial Futures (TFF)** (`https://publicreporting.cftc.gov/resource/gpe5-46if.json` — Leveraged Funds vs. Asset Managers for FX).
   * Expand coverage from 6 contracts to the full 26-ticker Commodities & FX proxy map.
   * Fix the 52-week `$limit` bug so `percentile_3y` computes a true **156-week (3-year)** percentile and add **4-week net positioning unwind velocity**.
2. **Upgrade `backend/app/quant_engine/universe_provider.py`:**
   * Add a monthly DB-cached loader for **Russell 2000 / Microcap constituents** (free public iShares `IWM` / `IWC` holdings CSV) and the **35-Country ETF + Terms-of-Trade Commodity Map** (`trade_ideas_2_universe_v1`).
3. **Upgrade `backend/app/refresh_pipeline/economy_resync.py` & `scheduled_refresher.py`:**
   * Register the 6 new free FRED bottleneck series (`AMTMUO`, `NEWORDER`, `PPICRM`, `PPIITM`, `TLMFGCONS`, `TLPWRCONS`) in `VP_AND_MACRO_EXTRA_FRED_SERIES` (respecting `REVISABLE_LOOKBACK_DAYS = 90` in `historical_policy.py` and excluding Options Replay).
   * Hydrate `trade_ideas_2_master_v1` in Stage 8 (`force_network=False`) and include lightweight incremental refresh in `scheduled_refresher.py`.
4. **Add 4 Net-New Keyless Free Feed Collectors (inside `backend/app/ingestion/` or `trade_ideas_2_engine.py`):**
   * **SEC EDGAR Form 4 XML / OpenInsider** (filter strictly to code `P` open-market buys, `>= 2–3` insiders, `> $100k`, excluding 10b5-1 plans; reuse existing SEC `User-Agent` header).
   * **SEC EDGAR EFTS (`https://efts.sec.gov/LATEST/search-index`)** for Form 10 / 10-12B spin-offs, 13D/13G `>5%` stakes, and append-only 10-Q text diffs (never re-send already-processed `accession_no` filings to Groq LLM).
   * **Annual BEA Input-Output Total Requirements CSV** (`bea.gov`) + **SEC ASC 280 10% Customer Graph** stored once in DB (`bea_io_supply_graph_v1`).
   * **ISM Monthly Release ("Commodities in Short Supply") + GDELT 2.0 (`api.gdeltproject.org`)** for real-time global supply-chain disruption & bottleneck detection.
5. **FastAPI Route Registration (`backend/app/api/routes.py` / `main.py`):**
   * Register `GET /api/v1/trade-ideas-2?force=false` (offloaded via `asyncio.to_thread`). No new environment variables or Render secrets are required.