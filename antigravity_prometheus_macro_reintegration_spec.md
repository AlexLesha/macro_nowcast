# Antigravity IDE Specification: Prometheus Macro Re-Integration & Systematic Monetization Engine

> **Copy-Paste Prompt for Antigravity IDE:**
> *"Read `antigravity_prometheus_macro_reintegration_spec.md` and implement the Prometheus Macro upgrades across `backend/app/quant_engine/prometheus_systematic_engine.py`, `backend/app/quant_engine/macro_nowcast.py`, `backend/app/quant_engine/global_macro_state.py`, `backend/app/quant_engine/liquidity_allocation_service.py`, `backend/app/quant_engine/portfolio_optimizer.py`, `backend/app/refresh_pipeline/economy_resync.py`, and the corresponding Next.js pages (`/liquidity-allocation`, `/`, `/synthesis`). Strictly follow `AGENTS.md`: zero duplicate FRED/OHLCV fetches, hydrate from `macro_series` / `BenchmarkETFCacheManager`, persist derived payloads via `StockCompressedStore` ZLIB cache with semantic-hash suppression, never add page-level Full Rebuild buttons, and never touch `android_app/` or Options Replay tables."*

---

## 1. Codebase Audit: What Already Exists vs. What Is Net-New

An audit of `alexlesha/macro_nowcast` (commit `ad600e5`) confirms Prometheus Research (Aahan Menon) is already partially wired in **three** places. **Do not duplicate these—enrich them in place:**

| Existing Location in Repo | Already Implemented (Keep & Enrich) | Missing Prometheus Edge (Build New) |
| --- | --- | --- |
| `backend/app/quant_engine/macro_nowcast.py` | `compute_growth_nowcast` (Income + Consumption), `compute_inflation_nowcast` (Demand vs. Supply split), `compute_prometheus_1965_similarity` (6D Mahalanobis analog) | **Kalecki-Levy Profit Impulse** (household dissaving + investment + fiscal balance), **Output vs. Household Employment Divergence**, **Modern IP/Services Business Cycle weight**, and **Daily Market-Implied Regime Probabilities (8-Regime Matrix w/ Tightening Liquidity Override)** |
| `backend/app/quant_engine/portfolio_optimizer.py` & `liquidity_allocation_service.py` | HRP & CVaR optimization across `SPY`, `TLT`, `GLD`, `IBIT`, `USO` + multi-horizon allocation table | **Carry / Trend / Mean-Reversion 3-Factor Engine**, **Expected Sharpe Ratio & Vol-Targeted Position Sizing**, **15% Max-Drawdown Scalable Risk Budget**, **Treasury Policy-Cycle Overlay** (*"Bonds are for trading"*), and **Countercyclical Crisis Protection Sleeve** (`GLD + TIP + VIXY`) |
| `backend/app/quant_engine/global_macro_state.py` | Canonical `global_macro_state_master` (Hedgeye Quad, 42 Macro GRID, US Net Liquidity, OpEx) | **Daily Financial Conditions Trend Index (FCTI)** (daily SOFR/Credit/MOVE/Curve composite—solving Prometheus's critique of slow weekly Fed reserve balances) + **Macro-vs-Market De-Risking / Bubble Signal** |
| `frontend/src/app/api/export-html/route.ts` | HTML export template | **Bugfix (line 419):** Change `"Aravind Menon"` → `"Aahan Menon"` |

---

## 2. `AGENTS.md` Compliance & Zero-Duplicate Data Policy

1. **Mandatory Pre-Add Duplicate Check (Already in `settings.FRED_SERIES` / `build_all_economy_fred_series()`):**
   * **Reuse from DB (`force_network=False`) — DO NOT re-fetch:** `GDPC1`, `PCEC96`, `W875RX1`, `PSAVERT`, `ICSA`, `INDPRO`, `CPIAUCSL`, `CPILFESL`, `CORESTICKM159SFRBATL`, `SOFR`, `IORB`, `EFFR`, `DFF`, `DGS2`, `DGS5`, `DGS10`, `DGS3MO`, `DFII5`, `DFII10`, `T10YIE`, `T10Y2Y`, `BAMLC0A0CM`, `BAMLH0A0HYM2`, `BAMLH0A3HYC`, `NFCI`, `WALCL`, `WTREGEN`, `RRPONTSYD`, `WRESBAL`, `DCOILWTICO`.
   * **Only 4 genuinely net-new FRED series to add** (register in `VP_AND_MACRO_EXTRA_FRED_SERIES` inside `backend/app/refresh_pipeline/economy_resync.py` so Stage 1 fetches them once, respecting the 90-day revision cutoff in `historical_policy.py`):
     1. `CE16OV` — Household Survey Total Employment (unrevised monthly rate; detects Output-vs-Labor divergence)
     2. `CIVPART` — Labor Force Participation Rate (unrevised; flags demographic/immigration unwind)
     3. `CP` — Corporate Profits After Tax (quarterly NIPA anchor for Kalecki-Levy profit impulse)
     4. `Y001RC1Q027SBEA` — Real Private Fixed Investment: Intellectual Property Products (modern tech/services cycle counterweight to manufacturing LEI)
   * All 4 are revisable macro series → **do not** add to `FRED_NON_REVISABLE_SERIES`; they automatically inherit `REVISABLE_LOOKBACK_DAYS = 90`.
2. **OHLCV Reuse:** Pull all ETF prices (`SPY`, `QQQ`, `IWM`, `TLT`, `IEF`, `SHY`, `TIP`, `GLD`, `SLV`, `USO`, `PDBC`, `VIXY`, `UUP`, 11 sectors) exclusively via `BenchmarkETFCacheManager.get_benchmark_closes()` (already cached in DB/RAM).
3. **Caching & Render Latency:**
   * Persist the new Prometheus Systematic Allocation payload in `macro_liquidity_cache` via `StockCompressedStore` under key `"prometheus_systematic_engine_v1"` (ZLIB compressed + `compute_semantic_hash` no-op skip + 15-min L1 RAM cache).
   * Hydrate inside `economy_resync.py` Stage 8 (`force_network=False`) and `scheduled_refresher.py`. **Never** add a page-level `"Full Rebuild"` button, and **never** touch Options Replay tables.

---

## 3. New Backend Engine (`backend/app/quant_engine/prometheus_systematic_engine.py`)

Create a cohesive, off-loop (`asyncio.to_thread`-safe) module implementing Prometheus Macro's monetizable systematic stack:

### 3.1 Daily Financial Conditions Trend Index (FCTI) & 8-Regime Matrix
* **Why:** Prometheus emphasizes that weekly Fed reserve balances change too slowly to trade; instead, measure liquidity *effects* daily across funding and credit markets.
* **Formula (`compute_daily_fcti()`):** Equal-volatility weighted Z-score (252-day rolling) of daily DB series:
  * Funding spread (`SOFR - IORB`), Corporate IG OAS (`BAMLC0A0CM`), High Yield OAS (`BAMLH0A0HYM2`), Equity/Bond Vol (`^VIX`, `^MOVE` from existing cache), and Curve Slope (`DGS10 - DGS2`).
  * Output: `fcti_z`, `fcti_20d_trend`, and `liquidity_state` (`EASING` / `NEUTRAL` / `TIGHTENING`).
* **8-Regime Probability Matrix (`compute_8_regime_probabilities()`):**
  * Combines `(Growth ↑/↓) × (Inflation ↑/↓) × (Liquidity Easing/Tightening)` into normalized probabilities summing to 100%, plus Prometheus's **Compressed 5-State View** (compressing all tightening-liquidity states into a single **`TIGHTENING_LIQUIDITY_OVERRIDE`** regime where Cash/T-Bills dominate).
  * Computes **Macro-Implied vs. Market-Implied Regime Gap** (comparing fundamental nowcast probabilities against cross-asset 21d/63d price action across `SPY`, `TLT`, `PDBC`, `GLD`).

### 3.2 Three-Factor Return Engine (Carry + Trend + Mean Reversion) & Expected Sharpe Sizing
* **Core Universe:**
  * **4-ETF Core Macro Portfolio:** `SPY` (Equities), `TLT`/`IEF` (Duration), `PDBC`/`GLD` (Commodities), `SHY` (Cash/T-Bills).
  * **11-Sector Alpha Sleeve (Long-Only Sectors + Shortable `SPY` Beta Hedge):** `XLK`, `XLF`, `XLE`, `XLV`, `XLI`, `XLY`, `XLP`, `XLU`, `XLB`, `XLC`, `VNQ`.
* **Per-Asset 3-Factor Scoring (`score_asset_carry_trend_reversion()`):**
  1. **Carry (`carry_score`):**
     * Bonds (`TLT`/`IEF`): Observable yield curve carry (`DGS10 - EFFR` / `DGS2 - EFFR` — explicitly avoiding academic ACM/KW term premium models).
     * Equities (`SPY`/sectors): Earnings yield spread over Cash (`E/P - DGS3MO`) or dividend/buyback yield proxy.
     * Commodities (`GLD`/`USO`/`PDBC`): Roll-yield / 63d real-yield spread proxy.
  2. **Trend (`trend_score`):** Multi-horizon short/medium time-series momentum (21d, 63d, 126d volatility-normalized returns) blended with fundamental earnings/macro momentum.
  3. **Mean Reversion (`reversion_score`):** Short-term overextension Z-score (5d–21d return relative to 63d realized volatility + price velocity vs. macro-implied fair value).
* **Dynamic Regime Tilting & Expected Sharpe Sizing:**
  * Tilt factor weights dynamically by regime & signal strength (e.g., when growth/inflation mandate dispersion is high, tilt bonds toward **Mean Reversion**; during clean disinflationary/reflationary trends, tilt toward **Trend**).
  * Convert composite signal into **Expected Sharpe Ratio (`E[SR]`)**, then size each position by inverse 21d realized volatility scaled to `E[SR]`:
    $$w_i = \text{clip}\left(\frac{E[SR]_i}{\sigma_i} \cdot k_{\text{budget}},\; w_{\min},\; w_{\max}\right)$$
  * **Hard 15% Max-Drawdown Risk Budget (`scale_to_drawdown_budget()`):** Compute portfolio ex-ante annualized volatility (`sqrt(w^T Σ w)`). Cap portfolio volatility at `10.0%` annualized (targeting `<= 15%` max drawdown) and expose a **`risk_multiplier`** preview (`0.5x Conservative [7.5% DD]`, `1.0x Base [15% DD]`, `2.0x Aggressive [30% DD]`). Excess capital automatically parks in `SHY` (Cash/T-Bills).

### 3.3 Treasury Policy-Cycle Overlay (*"Bonds Are For Trading, Not Investing"*)
* **Logic (`compute_treasury_policy_overlay()`):**
  * Compute **Macro Policy Pressure Score** from Demand-Driven Sticky Services Inflation + Unemployment/Employment Trend (`CE16OV`, `ICSA`).
  * Compare against **Market-Implied Rate Cuts** (`EFFR - DGS2`, i.e., how many 25 bps cuts the 2Y Treasury already prices).
  * **Trading Rule:** Only allocate aggressively to `TLT`/`IEF` when `Macro Policy Pressure` signals a cutting cycle **more aggressive than what `EFFR - DGS2` already prices in**; otherwise hold `SHY` (T-Bills) as residual cash.

### 3.4 Countercyclical Crisis Protection Sleeve (*"Sugar in the Medicine"*)
* **Logic (`compute_crisis_protection_sleeve()`):**
  * Pairs `GLD` + `TIP` (evaluated via **Carry + Mean Reversion** to offset carry bleed) with tactical long-volatility (`VIXY`, evaluated via **Carry + Trend + Mean Reversion**).
  * Outputs a dedicated 5–15% portfolio overlay weight and expected drawdown reduction when `VIX` term structure flattens or `FCTI` tightens.

### 3.5 Macro-vs-Market De-Risking & Bubble / Recession Signals
* **1. Kalecki-Levy Profit Impulse (`compute_kalecki_profit_impulse()`):**
  * Monthly proxy: `Consumer Dissaving Impulse` (change in `-PSAVERT` × `PCEC96` vs. `W875RX1` income) + `IP/Business Investment` (`Y001RC1Q027SBEA`) + `Fiscal Deficit Impulse` (from existing MTS outlays in `macro_series`) anchored to quarterly `CP`.
  * Flags **`PROFIT_TO_LABOR_LOOP_RISK`** when both Profit Impulse and `CE16OV` employment decelerate together.
* **2. Output vs. Labor Divergence Alert:**
  * Compares `Real GDP / PCEC96` YoY growth against `CE16OV` (Household Employment) & `CIVPART` (Participation Rate) 6M annualized trend. Flags **`OUTPUT_LABOR_DIVERGENCE`** when output holds > +2% while household employment approaches 0% or contracts.
* **3. Lopsided Expansion / Bubble De-Risking Signal (`compute_derisking_bubble_signal()`):**
  * Triggers **`SYSTEMATIC_DERISK_WARNING`** (automatically lowering net equity beta toward neutral or slightly negative via short `SPY` hedge while keeping top-momentum sectors long) when:
    * Equity 21d/63d price velocity > `+2.0σ` above macro-implied earnings reality, **AND**
    * Sector/breadth leadership narrows (`XLK`/`QQQ` outperforming equal-weight / cyclicals while `>= 60%` of sectors show degrading 3-factor Expected Sharpe), **OR**
    * `FCTI` enters `TIGHTENING` while `SPY` is within 3% of highs.

---

## 4. Wiring Into Global Macro State & Existing Services

1. **`backend/app/quant_engine/global_macro_state.py` (`GlobalMacroStateManager`):**
   * Add a compact `"prometheus_signals"` block into `global_macro_state_master` containing: `fcti_z`, `liquidity_state`, `dominant_8_regime`, `kalecki_profit_impulse`, `output_labor_divergence`, `treasury_overlay_signal`, and `derisk_bubble_status`.
   * All downstream pages (`/`, `/liquidity-allocation`, `/synthesis`, `/options-lab`, `/trade-ideas`) read this directly from `GlobalMacroStateManager.get_global_macro_state()` with **zero redundant computation**.
2. **`backend/app/quant_engine/macro_nowcast.py`:**
   * Enrich `compute_growth_nowcast` to include `Y001RC1Q027SBEA` (IP Investment counterweight) and return `kalecki_profit_impulse` + `output_labor_divergence` alongside existing GDP nowcast.
3. **`backend/app/quant_engine/liquidity_allocation_service.py` & `portfolio_optimizer.py`:**
   * Expose `prometheus_systematic` (4-ETF Portfolio weights, 11-Sector + `SPY` Beta-Timed Hedge weights, Carry/Trend/Reversion factor breakdown, Treasury Overlay status, Crisis Protection Sleeve, and `0.5x / 1.0x / 2.0x` Drawdown Scaler) inside `/api/v1/liquidity-allocation`.

---

## 5. Frontend UI Integration (Next.js)

1. **`frontend/src/app/liquidity-allocation/page.tsx` (Primary Monetization Hub):**
   * **Prometheus Systematic Portfolio Panel:** Side-by-side cards for (A) **4-ETF Macro Portfolio (`SPY / IEF-TLT / PDBC-GLD / SHY`)** with Carry / Trend / Mean-Reversion attribution bars and Expected Sharpe score, and (B) **Crisis Protection Sleeve (`GLD + TIP + VIXY`)** + **Treasury Policy-Cycle Overlay** badge (*"Hold T-Bills — Cuts Already Priced"* vs. *"Add Duration — Cutting Cycle Underpriced"*).
   * **Scalable Risk Budget Toggle (Client-side display multiplier, zero API refetch):** Toggle between `0.5× (7.5% Max DD)`, `1.0× (15% Max DD)`, and `2.0× (30% Max DD)` to scale target weights and expected vol live.
   * **De-Risking & Lopsided Expansion Alert Strip:** Highlights active `SYSTEMATIC_DERISK_WARNING` or `TIGHTENING_LIQUIDITY_OVERRIDE` with exact net equity beta (e.g., Long Sectors + Short `SPY` hedge) and Cash/T-Bill buffer %.
2. **`frontend/src/app/page.tsx` (`/` Summary Page & `MacroNowcastCard.tsx`):**
   * Enrich `MacroNowcastCard.tsx` with two compact badges under Prometheus Growth: **Kalecki Profit Impulse** (`Expanding / Contracting`) and **Output vs. Household Labor Divergence** (`Aligned / Diverging`), plus the **Daily FCTI** pill in the Macro Regime header.
   * Update the bottom `"Resync Economy Historical Data"` warning note only if needed (all 4 new series are standard FRED series, already covered by FRED Economy Resync).
3. **`frontend/src/app/synthesis/page.tsx` & `frontend/src/app/api/export-html/route.ts`:**
   * Feed live `prometheus_signals` from `global_macro_state_master` into the Prometheus card on `/synthesis` (replacing static fallback text).
   * Fix `"Aravind Menon"` → `"Aahan Menon"` in `export-html/route.ts:419`.

---

## 6. Verification Checklist

1. Run `POST /api/v1/refresh/economy-history` (or unit-test Stage 1 + Stage 8) and confirm `CE16OV`, `CIVPART`, `CP`, and `Y001RC1Q027SBEA` populate `macro_series` with **zero duplicate FRED requests** for existing series.
2. Call `GET /api/v1/liquidity-allocation` and verify `prometheus_systematic` returns normalized 100% weights, Carry/Trend/Reversion scores, `expected_drawdown_pct <= 15.0`, Treasury Overlay verdict, and Crisis Protection sleeve in `< 50ms` on cache hit.
3. Verify `GET /api/v1/global-macro-state` includes `prometheus_signals` (`fcti_z`, `dominant_8_regime`, `kalecki_profit_impulse`, `output_labor_divergence`, `derisk_bubble_status`).
4. Verify `/liquidity-allocation` renders the 4-ETF Portfolio, Risk Budget Scaler (`0.5× / 1× / 2×`), Crisis Protection Sleeve, and De-Risking banner cleanly with zero console errors, and confirm `android_app/` and Options Replay tables are completely untouched.
