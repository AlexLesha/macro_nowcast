# Antigravity IDE Specification: Cross-Asset Prediction, "Who Is Lying?" PCA Strip & Fair-Value Gap Radar (`/cross-asset-alpha` → `/trade-ideas-2`)

> **Copy-Paste Prompt for Antigravity IDE:**
> *"Read `antigravity_cross_asset_gap_radar_spec.md` and upgrade `backend/app/quant_engine/cross_asset_alpha_engine.py`, `backend/app/ingestion/cftc_sentiment_client.py`, `backend/app/db/historical_policy.py`, `backend/app/refresh_pipeline/economy_resync.py`, `backend/app/quant_engine/global_macro_state.py`, `backend/app/quant_engine/trade_ideas_2_engine.py`, and `frontend/src/app/cross-asset-alpha/page.tsx` to implement Option A + Option C's 'Who Is Lying?' Latent-Factor Strip, the 6-Stage Causal Waterfall, Diebold-Yilmaz Spillover Leadership, the Ridge/PCA Cross-Asset Fair-Value Gap Matrix (with strict $R^2 \ge 0.55$ Regime-Break Gate), and the CFTC COT + Options/OPEX Release Valve—feeding top qualifying `|Gap| >= 1.5σ` setups directly into `/trade-ideas-2`. Strictly enforce `AGENTS.md` and `historical_policy.py`: append-only settled data, 90-day cutoff for revisable FRED series, ZLIB `StockCompressedStore` caching with semantic-hash suppression, non-clipping `MetricTip` glossaries, plain-English scorecard summaries, bottom-of-section Verdicts + 'Next Trade Advisor' blocks, zero hardcoded fallbacks, zero page-level 'Full Rebuild' buttons, and never touch `android_app/` or Options Replay tables."*

---

## 1. Architecture Overview & Global Centralization

* **One Authoritative Cross-Asset Hub (`/cross-asset-alpha`):** Retain and enrich the existing 5 scorecards in `cross_asset_alpha_engine.py` rather than creating a competing route. Add 4 tightly integrated prediction & gap-detection modules to the same master payload (`cross_asset_alpha_master_v1`, cached via `StockCompressedStore` ZLIB + semantic-hash skip + L1 RAM).
* **Global State Export (`GlobalMacroStateManager`):** Update `CrossAssetAlphaEngine.get_summary_for_global_state()` to expose `top_dislocations` (count & top 3 `|Gap| >= 1.5σ` assets), `net_shock_transmitter`, `systemic_connectedness_pct`, and `lying_asset_class` inside `global_macro_state_master`.
* **Direct Pipeline Into `/trade-ideas-2` (`S5` Scanner):** `trade_ideas_2_engine.py` reads qualifying dislocations (`|gap_z| >= 1.5` AND `r_squared >= 0.55`) directly from the cached `cross_asset_alpha_master_v1` payload (zero duplicate OHLCV or regression compute) and surfaces them as **`S5 — Cross-Asset Dislocation & Catch-Up Gap`** scorecards under Short Horizon (`1–3M`) with ML4T Triple-Barrier targets.

---

## 2. Smart DB Persistence, `historical_policy.py` & `economy_resync.py`

1. **Pre-Add Duplicate Check & 3 New Free FRED Series:**
   * Confirmed `WEI`, `STLFSI4`, and `DGS30` are **not** yet in `settings.FRED_SERIES` or `VP_AND_MACRO_EXTRA_FRED_SERIES`.
   * **`backend/app/db/historical_policy.py`:** Add `"DGS30"` to `FRED_NON_REVISABLE_SERIES` (market-settled yield—never overwritten past release). Leave `"WEI"` and `"STLFSI4"` revisable so they automatically inherit `REVISABLE_LOOKBACK_DAYS = 90`.
   * **`backend/app/refresh_pipeline/economy_resync.py`:** Add `"WEI"`, `"STLFSI4"`, `"DGS30"` to `VP_AND_MACRO_EXTRA_FRED_SERIES` (Stage 1 single-pass ingest into `macro_series`). In Stage 8, hydrate `CrossAssetAlphaEngine` from freshly committed DB rows (`force_network=False`). **Never include Options Replay tables.**
2. **Append-Only Cross-Asset Daily Closes (`cross_asset_leading_daily_v1`):**
   * Expand `LEADING_ONLY_TICKERS` in `cross_asset_alpha_engine.py` to include: `HYG`, `LQD`, `AUDJPY=X`, `USDJPY=X`, `EURUSD=X`, `AUDUSD=X`, `USDCNH=X`, `CPER`, `RSP`, `EEM`, `DBA`, `UNG`, `SLV`, `PPLT`, `EWZ`, `EWA`, `EWJ`, `FXI`, `^MOVE`, `^VIX` (merged append-only via `combine_first` with `BenchmarkETFCacheManager`, fetching only trailing `5d` on normal refresh).
3. **Centralized `CftcSentimentClient` Upgrade (`backend/app/ingestion/cftc_sentiment_client.py`):**
   * Add **Disaggregated Futures & Options** (`https://publicreporting.cftc.gov/resource/kh3c-gbw2.json` — Commercials vs. Managed Money for Commodities/Softs/Metals/Energy) and **TFF** (`https://publicreporting.cftc.gov/resource/gpe5-46if.json` — Leveraged Funds vs. Asset Managers for FX) covering all 26 Commodities & FX proxies.
   * Fix the 52-week `$limit` bug so `percentile_3y` computes a true **156-week (3-year)** percentile, and add **`velocity_4w_pct`** (4-week net positioning change % of OI) to detect active unwinds. Cache once in `StockCompressedStore` (`cftc_cot_disagg_tff_v1`, 12h TTL) and share across `/cross-asset-alpha` and `/trade-ideas-2`.

---

## 3. Backend Quant Modules (`backend/app/quant_engine/cross_asset_alpha_engine.py`)

All SciPy/NumPy math runs synchronously inside `CrossAssetAlphaEngine.build_payload(...)` offloaded via `asyncio.to_thread` so `/ping` stays `< 50ms`.

### 3.1 Module A: "Who Is Lying?" Sign-Restricted Latent-Factor Strip (Option C)
* **Method (`_build_who_is_lying_pca()`):**
  * Compute rolling 252-day standardized 20-day returns across 5 asset groups: **Rates** (`DGS2`, `DGS10`, `DFII10`, `5s30s`), **FX** (`UUP`, `USDJPY=X`, `AUDJPY=X`, `EURUSD=X`), **Credit** (`HYG/LQD`, `HY OAS`), **Commodities** (`CPER`, `USO`, `GLD`, `DBA`), and **Equities** (`SPY`, `IWM`, `RSP`, `EEM`).
  * Extract 3 sign-restricted macro pricing composites (**Market-Implied Growth**, **Market-Implied Inflation**, **Market-Implied Liquidity**) for **each** of the 5 asset groups independently (scaled `-3σ` to `+3σ`).
  * **Disagreement Detector:** Compute the cross-asset dispersion (std dev across the 5 groups) and flag the **Outlier ("Lying") Asset Class** whenever one group deviates by `>= 1.25σ` from the median of the other four (e.g., *"Rates & Credit price Slowdown (-1.4σ), while Equities still price Goldilocks (+0.9σ) → Equities are the outlier"*).

### 3.2 Module B: 6-Stage Causal Transmission Waterfall & Diebold–Yilmaz Spillover
* **Upgrade `scorecard_5_transmission_cascade` into a 6-Stage Waterfall:**
  * **Stage 0 (Real Economy & Policy — Weekly/Daily Bridge):** `WEI`, `ICSA` inverted, `T5YIFR`, `STLFSI4` (explicitly kept out of daily regression to avoid step-function artifacts).
  * **Stage 1 (Rates & Bond Vol, T+0–5d):** `DGS2`, `DFII10`, `5s30s` (`DGS30 - DGS5`), `^MOVE`.
  * **Stage 2 (FX & Carry, T+1–10d):** `UUP`, `USDJPY=X`, `AUDJPY=X`, `USDCNH=X`.
  * **Stage 3 (Credit & Equity Vol, T+5–15d):** `HYG/LQD`, `HY OAS`, `VIX/VIX3M`.
  * **Stage 4 (Commodities, T+10–30d):** `CPER`, `USO`, `GLD`, `DBA`.
  * **Stage 5 (Equities & Countries, T+15–45d):** `SPY`, `IWM`, `RSP`, `EEM`, `IBIT`.
  * **Stalled Waterfall Detector:** Flag when Stages 1–3 move `>= 1.2σ` in one direction while Stage 4 or Stage 5 lags by `>= 1.0σ` → outputs explicit **Predicted Follow-Through Direction & Historical Lag Window**.
* **Diebold–Yilmaz Rolling VAR Spillover (`_compute_spillover_leadership()`):**
  * Fit a lightweight 6-variable rolling VAR(2) (126-day window, generalized 10-day forecast error variance decomposition via NumPy/Statsmodels) across representative proxies (`^MOVE`, `UUP`, `HYG`, `CPER`, `USO`, `SPY`).
  * Compute **Systemic Connectedness Index (0–100%)** and per-asset **Net Spillover (`To Others − From Others`)** to label the active **Net Shock Transmitter** vs. **Net Receivers**.

### 3.3 Module C: Cross-Asset Fair-Value & Dislocation Matrix (With Strict $R^2$ Gate)
* **Method (`_build_fair_value_gap_matrix()`):**
  * Universe (~30 assets): `SPY`, `QQQ`, `IWM`, `RSP`, `TLT`, `IEF`, `HYG`, `LQD`, `GLD`, `SLV`, `PPLT`, `CPER`, `COPX`, `USO`, `UNG`, `DBA`, `UUP`, `FXE`, `FXY`, `EEM`, `EWZ`, `EWA`, `EWJ`, `FXI`, `IBIT`, plus cyclical/defensive sector ETFs (`XLE`, `XLF`, `XLK`, `XLI`, `XLU`).
  * For each target asset $i$, run a **rolling 126-day Ridge Regression** (`alpha = 5.0` to eliminate multicollinearity) predicting target returns from orthogonalized cross-asset factors (excluding target $i$ itself) to compute:
    * `fair_value_price`, `actual_price`, `gap_pct`, `gap_z_score` (residual / rolling residual std),
    * **`r_squared`** (rolling model confidence, `0.0–1.0`),
    * **`regime_status`**:
      * `ACTIONABLE_GAP_LONG` (`gap_z <= -1.5` AND `r_squared >= 0.55`),
      * `ACTIONABLE_GAP_SHORT` (`gap_z >= +1.5` AND `r_squared >= 0.55`),
      * `REGIME_BREAK_IGNORE` (`|gap_z| >= 1.5` AND `r_squared < 0.45` — explicitly warns user **NOT** to fade a structural regime shift like Gold vs. Real Yields!),
      * `WATCH_TRANSITION` (`0.45 <= r_squared < 0.55`), or `FAIRLY_PRICED`.
    * `top_drivers`: Top 2 cross-asset moves creating the gap (e.g., `["CPER +6.2%", "AUDJPY +2.8%"]`).

### 3.4 Module D: Positioning & Plumbing Release Valve (CFTC COT + Options/OPEX)
* Join each asset in the Fair-Value Gap Matrix against:
  1. **`CftcSentimentClient` (156-week percentile + `velocity_4w_pct`):** Flags `FUEL_ALIGNED` when crowded positioning is unwinding in the direction of the fair-value gap, or `CROWDING_WARNING` if speculators are still pushing *against* fair value.
  2. **`options_dual_clock.py` / `iv_greeks_solver.py` (Liquid ETFs only):** Attaches `dealer_gex_regime`, `opex_unpin_days`, and `skew_25d_shift` to show whether dealer pinning is temporarily holding the gap open until OPEX Friday.

### 3.5 Direct Feed Into `/trade-ideas-2` (`backend/app/quant_engine/trade_ideas_2_engine.py`)
* Add **`S5_cross_asset_gaps`** inside `TradeIdeas2Engine.build_payload()`:
  * Pulls all rows from `cross_asset_alpha_master_v1["fair_value_gap_matrix"]` where `regime_status in ("ACTIONABLE_GAP_LONG", "ACTIONABLE_GAP_SHORT")` (`|gap_z| >= 1.5` and `r_squared >= 0.55`).
  * Scores `0–100` Conviction: Base Gap Magnitude (`0–35 pts`), Model `$R^2$` Confidence (`0–25 pts`), CFTC Unwind Alignment (`0–20 pts`, neutral `+10` if non-COT), Options/OPEX Release Catalyst (`0–20 pts`, optional booster).
  * Runs existing `meta_labeling.py` (ML4T Triple-Barrier PoP, Target = Fair Value, Stop = `1.5× ATR`) and displays them on `/trade-ideas-2` under **Short Horizon (1–3M)** with algorithm badge `S5 • Cross-Asset Gap`.

---

## 4. Frontend UI Specification (`frontend/src/app/cross-asset-alpha/page.tsx`)

Keep `/cross-asset-alpha` as the single authoritative Cross-Asset hub (no new nav route needed) and organize it top-to-bottom:

1. **Top Strip — "Who Is Lying?" Latent-Factor Matrix (Option C):**
   * 5-column visual bar grid (**Rates | FX | Credit | Commodities | Equities**) showing each group's live **Implied Growth**, **Implied Inflation**, and **Implied Liquidity** Z-scores (`-3σ` to `+3σ`), highlighting any `>= 1.25σ` outlier class with an amber/rose **"OUTLIER / LYING"** badge.
   * Short plain-English summary + portal `MetricTip` on `PCA`, `Implied Growth`, `Dispersion`.
2. **Section 2 — 6-Stage Causal Waterfall & Diebold–Yilmaz Spillover Bar:**
   * Horizontal 6-stage flow (`Stage 0 Real Economy → Stage 1 Rates → Stage 2 FX → Stage 3 Credit/Vol → Stage 4 Commodities → Stage 5 Equities`) displaying live 20d impulse, lag window, and a glowing **"STALLED GAP → FOLLOW-THROUGH PENDING"** connector wherever upstream stages moved without downstream confirmation.
   * Compact **Spillover Leadership Strip:** Shows **Systemic Connectedness %** (`< 50% Segmented` vs. `> 75% Systemic Risk`), active **Net Shock Transmitter**, and **Top Net Receivers**.
3. **Section 3 — Cross-Asset Fair-Value Dislocation & Catch-Up Matrix (Option A Core):**
   * Filterable dark table (`All | Actionable Gaps (|Z|≥1.5 & R²≥0.55) | Regime Breaks (R²<0.45)`):
     * Columns: `Asset`, `Spot vs Fair Value`, `Gap (σ)`, `Model R² (Confidence)`, `Top Cross-Asset Drivers`, `CFTC COT (156W + 4W Vel)`, `OPEX / Options Valve`, `Status Badge`, and a direct link **`View Setup → /trade-ideas-2`**.
   * Clearly distinguishes **Actionable Catch-Up Gaps** (emerald/rose) from **Regime Breaks (`R² < 0.45`)** (muted slate/amber with warning tooltip: *"Correlation broken — do not blindly fade"*).
4. **Existing Scorecards 1–4 (Retained & Enriched Below):** Stock-Bond Hedge Matrix, Leading Canaries, Synthetic FCI, and Options Hedging Efficiency—all verified 100% dynamic with non-clipping `MetricTip` tooltips.
5. **Mandatory Plain-English Verdicts & "Next Trade Advisor" at the Bottom of Every Major Section:**
   * Every major section above ends with a dynamic 3-part block:
     * **► Plain-English Verdict:** What the active cross-asset divergence or waterfall stall means right now.
     * **► Next Range of Outcomes & Positioning:** Base catch-up path vs. regime-break invalidation and concrete sizing guidance.
     * **🔗 Where & What to Look Next (Transmission & Confirmation Advisor):** Names the exact confirmation asset and catalyst window (e.g., *"Watch `HYG/LQD` and `USD/JPY` over the next 5 sessions; if `USD/JPY` breaks lower post-OPEX, `SPY` and `EEM` are next in line to close their +1.7σ gap"*).

---

## 5. Verification Checklist

1. Run `POST /api/v1/refresh/economy-history` and confirm `WEI`, `STLFSI4`, and `DGS30` populate `macro_series` (`DGS30` registered in `FRED_NON_REVISABLE_SERIES`, zero Options Replay writes).
2. Call `GET /api/v1/cross-asset-alpha` and confirm:
   * Response serves in `< 50ms` on DB/RAM cache hit.
   * `who_is_lying_pca`, `waterfall_6_stage`, `spillover_leadership`, and `fair_value_gap_matrix` all populate dynamically with real `$R^2$` values and zero hardcoded fallbacks.
   * Any asset with `r_squared < 0.45` is explicitly tagged `REGIME_BREAK_IGNORE` and **excluded** from `/trade-ideas-2`.
3. Call `GET /api/v1/trade-ideas-2` and verify qualifying `|gap_z| >= 1.5` (`r_squared >= 0.55`) assets appear automatically under Short Horizon (`1–3M`) as **`S5 • Cross-Asset Gap`** scorecards with ML4T Triple-Barrier targets.
4. Inspect `/cross-asset-alpha` in the browser: verify non-clipping `MetricTip` tooltips on all abbreviations, plain-English summaries on every scorecard, bottom-of-section Verdicts + "Next Trade Advisor" blocks, and confirm `android_app/` is untouched.
