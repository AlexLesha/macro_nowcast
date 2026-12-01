# Implementation Blueprint: Integrating Felix Zulauf’s 5 Net-New Upgrades Into `macro_nowcast`

This blueprint maps each of the **5 net-new Zulauf upgrades** directly onto your existing `macro_nowcast` backend engines, database cache layer, and Next.js frontend pages—using only your existing free data feeds (**Yahoo Finance**, **FRED**, **SEC EDGAR XBRL**, and **MarketData.app**).

---

## Upgrade 1: Multi-Timeframe Divergence & "Rubber-Band" Engine

### Backend Implementation (`backend/app/quant_engine/signals.py`)
* **Data Inputs:** Weekly & monthly OHLCV resampled from existing `yfinance` 5Y daily series for core bellwethers (`SPY`, `QQQ`, `SMH`, `IWM`, `TLT`, `GLD`, `UUP`, `JPY=X`) plus any active ticker passed to `/options-lab` or `/stock-analysis`.
* **Formulas to Add (`compute_zulauf_cycle_momentum(df_daily)`):**
  1. **Fast Weekly MACD (Zulauf-style faster trigger):** Resample to weekly Friday closes; compute `EMA(8) - EMA(17)` with `Signal = EMA(9)` (faster than standard 12/26/9) + `Histogram`.
  2. **Monthly MACD & Coppock Curve (Secular/Cyclical Turn):** Resample to monthly closes; compute `Coppock = WMA(10, ROC(14) + ROC(11))` and Monthly `MACD(12, 26, 9)`.
  3. **Moving-Average Departure Analysis:** `departure_20w = (close - EMA_20w) / EMA_20w * 100` and its 3-year rolling Z-score (`departure_z_3y`).
  4. **Automated State Classifier:**
     * `BEARISH_NON_CONFIRMATION`: Price makes a new 26-week high (or within 1.5% of peak) while Weekly MACD peak is `>= 15%` lower than the prior 26-week MACD peak.
     * `RUBBER_BAND_LIQUIDATION`: `departure_z_3y <= -2.0` AND Weekly MACD histogram turns up (less negative for 2 consecutive weeks) — flags forced-liquidation bottoming.
     * `CLIMAX_TOP_WARNING`: Monthly MACD at multi-year extreme AND `departure_z_3y >= +2.2` + single-day reversal > 2× ATR.
* **JSON Output Block (`zulauf_momentum`):**
  ```json
  {
    "weekly_macd": { "line": -4.2, "signal": -5.1, "hist": 0.9, "state": "TURNING_UP" },
    "monthly_coppock": { "value": 14.2, "slope": "FALLING" },
    "departure_20w_pct": -7.8,
    "departure_z_3y": -2.15,
    "cycle_tag": "RUBBER_BAND_LIQUIDATION",
    "plain_english": "Weekly momentum stretched to a -2.15σ liquidation extreme and is decelerating—classic medium-term bounce setup."
  }
  ```

### Frontend UI Representation
* **On `/vp-radar` (Cycle Timing Panel):** Add a compact **Cycle Momentum & Non-Confirmation Strip** across `SPY`, `QQQ`, `SMH`, `TLT`, `GLD` showing a 3-column mini-grid per ticker: **Weekly MACD state**, **Monthly Coppock slope**, and **20w Departure Z-score**, topped with a color-coded status badge (`⚠️ Bearish Non-Confirmation` in amber, `🧲 Rubber-Band Stretch` in emerald, `🔥 Climax Risk` in rose).
* **On `/options-replay` & `/options-lab`:** Add a **Weekly Divergence Pill** right beside the ticker selector and render a toggleable **Weekly MACD / Departure sub-pane** beneath the 1Y daily price chart on `/options-replay` so you can see when daily GEX squeezes align with weekly liquidation lows.

---

## Upgrade 2: Global Liquidity Tap & Market-Led Tightening

### Backend Implementation (`backend/app/quant_engine/liquidity_engine.py`)
* **Data Inputs (All Free):**
  * Existing US Net Liquidity (`WALCL - WTREGEN - RRPONTSYD` from FRED).
  * **Market-Led Tightening Spread:** FRED `DGS2` (2-Year Treasury Yield) minus `DFF` (Effective Fed Funds Rate).
  * **Yen Carry Unwind Tap:** `yfinance` `JPY=X` (USD/JPY 20-day & 60-day % change + 50d/200d MA cross).
  * **Real-Economy Credit Crowding-Out:** FRED `BAMLH0A0HYM2` (ICE BofA US High Yield OAS) 20-day change in bps + 1Y percentile.
* **Logic & Signals (`compute_global_liquidity_tap()`):**
  * **2Y vs. Fed Funds Rule:**
    * `2Y - Fed Funds <= -0.50%` → `MARKET_FORCING_CUTS` (bond market pricing slowdown ahead of Fed).
    * `2Y - Fed Funds >= +0.50%` → `MARKET_ALREADY_TIGHTENED` (any upcoming Fed hike is lagging, not leading).
  * **Yen Carry Tap Rule:** If `USD/JPY` drops `> 4%` in 20 trading days (Yen strengthening sharply) → `CARRY_UNWIND_ACTIVE` (global liquidity drain).
  * **Credit Crowding-Out Rule:** If `HY OAS` widens `> +50 bps` in 20 days while US Net Liquidity is flat/falling → `REAL_ECONOMY_DRAIN`.

### Frontend UI Representation
* **On Main Dashboard (`/` Macro Header Strip) & `/options-lab` Top Bar:** Extend your existing Net Liquidity card into a **4-Pill Global Liquidity Tap Bar**:
  1. `US Net Liq` (existing Fed − TGA − RRP delta)
  2. `2Y vs. Fed Funds` (e.g., `+68 bps • Market Tightened`)
  3. `Yen Carry Tap` (e.g., `USD/JPY −4.6% (20d) • 🔴 Unwind Drain` or `🟢 Carry Open`)
  4. `HY Credit Stress` (e.g., `OAS 3.45% (+18 bps) • Calm`)
* Each pill uses your upgraded portal `MetricTip` explaining Zulauf’s rule (e.g., why a surging Yen drains global risk assets and why a Fed hike after 2Y has already jumped is lagging).

---

## Upgrade 3: Defensive Rotation & Crash-Velocity Meter

### Backend Implementation (`backend/app/quant_engine/forty_two_macro_engine.py`)
* **Data Inputs:** Existing sector ETFs (`XLP`, `XLV`, `XLU`, `XLK`, `SMH`, `SPY`, `RSP` Equal-Weight S&P 500) from `yfinance`.
* **Formulas to Add (`compute_defensive_rotation_and_concentration()`):**
  1. **Defensive-vs-Growth Relative Ratio:**
     `def_ratio = mean_norm(XLP, XLV, XLU) / mean_norm(XLK, SMH)`
     Compute its 20-day and 60-day return plus whether it broke above its 50-day SMA while `SPY` is within 5% of its 52-week high.
  2. **Concentration / Crash-Velocity Proxy:**
     Track `SPY / RSP` (Cap-Weight vs. Equal-Weight S&P 500) 252-day Z-score + `XLK / SPY` relative weight trend. When `SPY/RSP` Z-score `> +1.5σ` (extreme mega-cap crowding) AND `def_ratio` breaks out upward → trigger `LIQUIDITY_AIR_POCKET_RISK`.

### Frontend UI Representation
* **On `/options-lab` (Inside Module 4: 42 Macro Dispersion & Pod-Shop Monitor):** Add a dedicated **Defensive Rotation & Concentration Bar** right above the 11-sector table:
  * **Left gauge:** `Defensives (XLP/XLV/XLU) vs. Tech/Semis (XLK/SMH)` — shows 60d relative trend (`+6.4%`) and status pill (`⚠️ Market Whispering Slowdown` vs. `✅ Risk-On Leadership`).
  * **Right gauge:** `Index Concentration (SPY/RSP Z-Score)` — horizontal meter from `0σ` (Broad) to `+2.5σ` (Extreme Crowding — *"Buyers Disappear Risk"*).

---

## Upgrade 4: Earnings-Bubble Margin-Peak Flag

### Backend Implementation (`backend/app/quant_engine/stock_analyzer.py`)
* **Data Inputs:** Existing SEC EDGAR XBRL trailing 12-month (TTM) net income & revenue + 5-year historical quarterly filings already pulled by `stock_analyzer.py`.
* **Formulas to Add (`compute_margin_cycle_risk(xbrl_history)`):**
  1. `ttm_net_margin` vs. `5y_median_net_margin` and `5y_min_net_margin`.
  2. `margin_expansion_ratio = ttm_net_margin / max(5y_median_net_margin, 0.02)`.
  3. **Earnings-Bubble Trigger:** Flag `EARNINGS_BUBBLE_RISK` when:
     * `margin_expansion_ratio >= 2.0` (or company swung from negative margin within the past 4 years to `> 30%` net margin), **AND**
     * Forward P/E looks deceptively "reasonable" (`< 35x`) purely because peak cyclical earnings are inflating the denominator.

### Frontend UI Representation
* **On `/stock-analysis` (Single Stock X-Ray Header & Fundamentals Section):**
  * Add a compact **Cycle Margin Gauge** beside the Valuation (P/E) card: shows `TTM Net Margin` vs. `5Y Median` (e.g., `58% vs. 19% median • 3.05×`) with a pill badge:
    * `🫧 Peak-Margin Earnings Trap` (rose) if `>= 2.0×` median or negative-to-high cyclical swing
    * `⚖️ Mid-Cycle Margins` (slate)
    * `🌱 Trough-Margin Recovery` (emerald) if `< 0.7×` median while revenue is stabilizing
  * Hovering the `MetricTip` explains Zulauf’s rule: *cyclical booms are often earnings bubbles, not valuation bubbles—cheap P/Es at peak margins are traps.*

---

## Upgrade 5: Core-vs-Tactical Hedge Overlay & "Sleeping Point" Sizing Rule

### Backend Implementation (`backend/app/quant_engine/options_lab_synthesizer.py` & `synthesizer.py`)
* **Inputs:** Combines Upgrade 1 (`cycle_tag`), Upgrade 2 (`global_liquidity_tap`), Upgrade 3 (`defensive_rotation`), and existing Dual-Clock `master_verdict` (`+GEX/-GEX`, `VIX/VIX3M`, `VRP Z-Score`).
* **Rule Engine (`compute_disposal_and_hedge_playbook()`):**
  * Separates recommendations into two explicit sleeves instead of one generic buy/sell verdict:
    1. **Secular Core Sleeve (e.g., Gold, Long-Term Compounders):**
       * *Normal:* `HOLD UNHEDGED`.
       * *Climax Top (`Monthly MACD extreme` + `1-day reversal` or `Bearish Non-Confirmation`):* `APPLY HEDGE OVERLAY` (hedge via short futures / put spreads—do not liquidate core).
       * *Rubber-Band Liquidation (`departure_z <= -2.0` + `VIX > 30` / target zone hit):* `LIFT HEDGES & ACCUMULATE`.
    2. **Cyclical / Tactical Equity Sleeve:**
       * *Non-Confirmed Rally + Defensive Rotation + Tight Liquidity:* `TRIM TO SLEEPING POINT` (reduce equity exposure on strength to the level you can comfortably hold through a 30–50% drawdown; park proceeds in 2Y Treasuries/cash).
       * *Cycle Washout (`VIX >= 40–50` + `Put/Call multi-year high` + `Weekly MACD deceleration`):* `DEPLOY DRY POWDER`.

### Frontend UI Representation
* **On `/options-lab` (Inside the Top Dual-Clock Master Verdict Strip) & Morning Email Alerts:**
  * Split the Actionable Ideas box into two clean side-by-side columns:
    * **Secular Core Action:** e.g., `🛡️ Hold Core — Lift Hedges` or `⚠️ Climax Reversal — Hedge Core via Puts/Futures`
    * **Cyclical Sleeve Action:** e.g., `✂️ Use Q1 Bounce to Trim to Sleeping Point` or `🚀 Tactical Re-Entry Window`
  * Zero hardcoded narratives—every badge and sentence updates dynamically from the live backend scores.

---

## Summary Rollout & Performance Guardrails

| Upgrade | Backend File | Frontend Page | New Paid APIs? | Render DB Caching |
| --- | --- | --- | --- | --- |
| **1. Weekly/Monthly Divergence** | `signals.py` | `/vp-radar`, `/options-replay`, `/options-lab` | None (`yfinance`) | Cache daily in `VPRadarSnapshot` / `OptionsDualClockCache` |
| **2. Global Liquidity Tap** | `liquidity_engine.py` | `/` Header, `/options-lab` | None (FRED + `yfinance`) | Cache daily alongside `RegimeSnapshot` |
| **3. Defensive Rotation & Conc.** | `forty_two_macro_engine.py` | `/options-lab` (Module 4) | None (`yfinance`) | Stored in existing 42 Macro daily snapshot |
| **4. Earnings-Bubble Margin Flag** | `stock_analyzer.py` | `/stock-analysis` | None (SEC EDGAR XBRL) | Cached per ticker in `StockCompressedStore` |
| **5. Core Hedge & Sleeping Point** | `options_lab_synthesizer.py` | `/options-lab` Master Strip, Email | None (synthesized) | Computed in `asyncio.to_thread`, cached in `OptionsDualClockCache` (v4) |
