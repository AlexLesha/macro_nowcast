# Antigravity IDE Specification: `/options-lab` Holistic Intelligence Synthesizer, Dynamic Badges, Graph Readers & Plain-English Glossary

> **Copy-Paste Prompt for Antigravity IDE:**
> *"Read `antigravity_options_lab_glossary_and_synthesizer_spec.md` and implement the unified Options Lab Intelligence Synthesizer (`backend/app/quant_engine/options_lab_synthesizer.py`), wire it into `backend/app/quant_engine/options_dual_clock.py` (bumping `wall_schema_version` from `3` to `4` so `OptionsDualClockCache` refreshes), upgrade `frontend/src/components/FinancialTooltip.tsx` + `frontend/src/lib/optionsLabGlossary.ts` so `MetricTip` and `ChartGuideTip` render non-clipping portal popups, and update `frontend/src/app/options-lab/page.tsx` with (1) the top Dual-Clock Master Verdict banner, (2) relational dynamic badges on all Clock 1 & Clock 2 KPI cards, (3) live plain-English Graph Readers + Actionable Ideas beneath Charts 1A, 1B, 2A, and 2B, and (4) complete plain-English glossaries on every card and chart. Zero static/hardcoded market readings—all insights must compute dynamically from live data and DB history (`OptionsVolHistory`, `OptionsSkewHistory`, `RegimeSnapshot`, `VPRadarSnapshot`)."*

---

## 1. Exact Codebase Integration Map

Based on the live files (`page.tsx`, `options_dual_clock.py`, `options_surface_engine.py`, `options_outliers.py`):

* **`page.tsx` fetches three endpoints in parallel**:
  1. `GET /api/v1/options-lab/dual-clock/{ticker}` -> `dualClock` (`clock1_opex` = `c1`, `clock2_macro_vol` = `c2`)
  2. `GET /api/v1/options-lab/vol-term-structure` -> `volTerm` (`term_curve`, `history`)
  3. `GET /api/v1/options-lab/dashboard?ticker={ticker}` -> `data` (`m1`..`m5`, `vrp_and_gamma_suite`)
* **Cache Invalidation in `options_dual_clock.py` (`get_or_compute_dual_clock`)**:
  * Currently checks `cached_json.get("wall_schema_version") == 3` in `OptionsDualClockCache`.
  * **Required change:** Bump `wall_schema_version` to `4` (and check `cached_json.get("wall_schema_version") == 4 and "intelligence" in cached_json`) so existing v3 DB cache rows automatically recompute once and populate `dualClock.intelligence`.
* **Existing Tooltip Component (`MetricTip`)**:
  * `page.tsx` already imports `MetricTip` from `@/components/FinancialTooltip` and uses it on a subset of labels (`DEALER GEX`, `VGEX`, `VEX`, `CEX`, `BREEDEN-LITZENBERGER`, `0DTE HEAT`, `DISPERSION`, `MOVE INDEX`, `25D SKEW`, `PEAK-VRP 13W-16W`, `TRUE 25D SKEW`, `VANNA`, `CHARM`, `TERM STRUCTURE CONTANGO`, `VRP`, `GAMMA FLIP`).
  * **Required change:** Upgrade `FinancialTooltip.tsx` to use a React Portal (`createPortal` to `document.body`) with viewport edge collision detection so popups **never clip** inside `overflow-hidden` cards, and have it pull rich multi-part entries (`whatItMeasures`, `statesAndShifts`, `howToUse`) from a centralized `frontend/src/lib/optionsLabGlossary.ts` whenever a matching key exists. Add a sibling `ChartGuideTip` export in `FinancialTooltip.tsx` for chart headers.

---

## 2. Backend: Holistic Intelligence & Graph-Reading Engine (`backend/app/quant_engine/options_lab_synthesizer.py`)

Create `backend/app/quant_engine/options_lab_synthesizer.py` with one entry point called inside `options_dual_clock.py` (`build_dual_clock_payload` / `get_or_compute_dual_clock`):

```python
def synthesize_options_lab_intelligence(
    ticker: str,
    spot: float,
    c1: Dict[str, Any],                   # clock1_opex dict
    c2: Dict[str, Any],                   # clock2_macro_vol dict
    term_curve: List[Dict[str, Any]],     # VIX9D -> VIX -> VIX3M -> VIX6M (current vs median_1y)
    vol_history_rows: List[Any],          # Last 252 rows from OptionsVolHistory (DB)
    skew_history_rows: List[Any],         # Recent rows from OptionsSkewHistory (DB)
    macro_regime: Dict[str, Any],         # Latest RegimeSnapshot + VPRadarSnapshot (DB)
) -> Dict[str, Any]:
```

Because dealer Greeks and macro-vol metrics interact (for example, Strong Negative Gamma or Strong Cash Volume overrides Charm; a Front-End VIX9D kink amplifies Positive Vanna), **evaluate all metrics together in one pass** and return `"intelligence"` at the top level of the `/api/v1/options-lab/dual-clock/{ticker}` payload with three blocks: `master_verdict`, `card_badges`, and `chart_insights`.

### 2.1 Dominance Hierarchy & 8-Scenario Classifier (`master_verdict`)

1. **Read Polarity (`+` / `−`) & Strength (`Weak` / `Moderate` / `Strong`)** directly from `c1["gex_strength"]`, `c1["vanna_strength"]`, `c1["charm_strength"]`, and `c1["volume_context"]["volume_regime_label"]` (`Weak <80%` / `Usual 80–125%` / `Strong >125%`).
2. **Apply Dominance Override Rules (in strict priority order):**
   * If `vol_ratio_pct > 125` (`Strong`): `dominant_driver = "CASH_VOLUME_OVERRIDE"` (*"Real-money cash flow (>125% ADV) is overriding dealer walls."*).
   * Else if `net_gex_m < 0` and `gex_strength == "Strong"`: `dominant_driver = "STRONG_NEGATIVE_GAMMA"` (*"Dealer short-gamma hedging dominates speed; Charm is drowned out."*).
   * Else if `net_gex_m >= 0` and `gex_strength == "Strong"`: `dominant_driver = "STRONG_POSITIVE_GAMMA"` (*"Dealer long-gamma pinning dampens intraday swings."*).
   * Else if `vanna_strength == "Strong"`: `dominant_driver = "STRONG_VANNA"` (*"IV shifts are driving mechanical dealer delta hedging."*).
   * Else if `charm_strength == "Strong"` and `days_to_opex <= 7`: `dominant_driver = "STRONG_CHARM_OPEX"` (*"OPEX time-decay flows are pulling spot toward the magnet."*).
   * Else: `dominant_driver = "OPTIONS_NEUTRAL"` (*"Weak dealer plumbing—rely on Clock 2 Macro-Vol."*).
3. **Map to the 8-Scenario Archetype** (`1. OPEX Melt-Up` through `8. Full Gamma Cascade`) with its conditional base-rate probability (`65–75%`, `75–85%`, etc.) and **Clock 1 vs. Clock 2 Alignment Verdict**:
   * `+GEX` + `Contango & Healthy VRP` → `✅ Aligned Bullish Grind`
   * `−GEX` + `Contango & Healthy VRP` → `⚡ Fast Dip Inside Bull Regime`
   * `+GEX` + `Backwardation / Steep Skew / Deflation` → `⚠️ Artificial Pin Before Post-OPEX Drop`
   * `−GEX` + `Backwardation + Negative VRP` → `🚨 Active Deleveraging / Crash Risk`
4. **Generate 2–3 Dynamic Actionable Ideas** (`actionable_ideas: List[str]`) using the live `oi_call_wall`, `oi_put_wall`, `gamma_flip`, `vrp_z_252d`, and `term_slope_30_93` values (e.g., *"Fade rallies near the $730 Call Wall and hold dips toward the $729.50 Gamma Flip"* vs. *"Cut equity sizing, widen stops, and wait for VIX/VIX3M to roll back under 1.00 before buying dips"*).

### 2.2 Relational Per-Card Badges (`card_badges`)

Assign every KPI card in `page.tsx` a structured `{ icon, label, tone, relation_note }` where `tone` maps to Tailwind pill colors (`emerald`, `blue`, `amber`, `rose`, `slate`):

| Card Key (in `page.tsx`) | Dynamic Icons, Labels & Cross-Metric Overrides |
| --- | --- |
| `opex_calendar` (`Next Monthly OPEX`) | `🔒 Pin Window (≤5 DTE)` / `📅 Mid-Cycle (6–15 DTE)` / `🔓 Post-OPEX Reset (>15 DTE)` |
| `net_gex` (`Net GEX Regime`) | `🛡️ Shock Absorber (+GEX)` / `🔥 Vol Accelerator (−GEX)` + `🌊 Cash Flow Override` if Volume > 125% ADV |
| `vanna` (`Vanna (VEX)`) | `🚀 Vol-Crush Fuel (+Vanna)` / `⚡ Vol-Spike Drag (−Vanna)` + `🎯 Event Catalyst Active` if `VIX9D > VIX` (Front-End Kink) |
| `charm` (`Charm (CEX)`) | `🧲 OPEX Drift Up (+Charm)` / `⬇️ Afternoon Fade (−Charm)` + `🔇 Faded by −GEX / High Vol` whenever Strong `−GEX` or Volume > 125% ADV overrides Charm |
| `opex_unpin` (`OPEX Unpin Risk`) | `🔒 Heavy Pinning (>35% & ≤5 DTE)` / `🔓 Post-OPEX Breakout Window` / `⚖️ Distributed Gamma` |
| `volume_regime` (`Volume Regime`) | `🔵 Weak (<80% — Dealers Dominate)` / `⚪ Usual (80–125% — Balanced)` / `🔴 Strong (>125% — Cash Overrides Dealers)` |
| `vgex_walls` (Chart 1A `Intraday vGEX`) | `✅ Walls Confirmed` / `📈 Repricing Higher` (`vgex_call_wall > oi_call_wall`) / `📉 Repricing Lower` (`vgex_put_wall < oi_put_wall`) |
| `vix_term` (`VIX / VIX3M Ratio`) | `☀️ Steep Contango (<0.90)` / `🌥️ Flattening (0.90–1.00)` / `⛈️ Backwardation (>1.02)` |
| `skew_25d` (`True 25Δ Skew 30d/90d`) | `🕵️ Smart-Money Hedging` (skew rising while 5d spot return > 0) / `🎢 Fragile FOMO Melt-Up` (skew falling while spot rising) / `🛡️ Normal Put Skew` |
| `cor1m` (`^COR1M Implied Corr`) | `🎯 Stock-Picker's Market (<30)` / `⚖️ Moderate Rotation (30–50)` / `🌊 Macro Panic Wave (>50)` |
| `inverse_etf` (`3Fourteen Inverse ETF`) | `🔥 Retail Capitulation Buy (>48%)` / `🎈 Bullish Complacency (<19%)` / `⚖️ Equilibrium` |
| `vrp_zscore` (`Dynamic VRP 252d Z`) | `🎯 Sweet Spot (+0.5σ to +1.8σ)` / `🎈 Overcrowded (> +2.0σ)` / `💥 Dislocation (< −1.5σ)` / `⚖️ Balanced` + live 252d DB percentile |
| `peak_vrp_13w` (`13w–16w Forecast`) | `📈 Constructive 13w–16w` / `⚖️ Two-Way Range` / `🛡️ Defensive / Asymmetric Downside` (combines `vrp_z_252d`, `term_slope_30_93`, `skew_percentile_90d`, and DB `macro_alignment.grid_regime`) |

### 2.3 Live Graph Readers (`chart_insights`)

Inspect the actual live arrays & DB history behind all 4 charts in `page.tsx` and return `{ shape_tag, tone, plain_english, actionable_idea }` for each:

1. **`chart_1a_strikes` (Chart 1A `strike_ladder` + `vgex_divergence` Reader):**
   * Computes exact % distance from `spot` to `oi_call_wall`, `oi_put_wall`, and `gamma_flip`, and reads `vgex_divergence` (`BREAKOUT_REPRICING_UP`, `BREAKDOWN_REPRICING_DOWN`, `WALLS_CONFIRMED`).
   * Outputs plain-English reading of where spot sits inside the wall corridor and whether intraday `vGEX` is confirming or migrating the walls + 1 actionable level-based idea.
2. **`chart_1b_bl_density` (Chart 1B `breeden_litzenberger` Reader):**
   * Measures the 1σ cone width (`(high - low) / spot`) and tail asymmetry (`tail_prob_down_5pct` vs `tail_prob_up_5pct`).
   * Dynamically classifies curve shape:
     * `Tall Narrow Bell (Pinning)` when 1σ width `< 4.5%`
     * `Fat Left Tail (Crash Hedging)` when `tail_prob_down_5pct > tail_prob_up_5pct * 1.45`
     * `Wide / Bimodal (Event Uncertainty)` when 1σ width `> 8.0%` or multiple local density peaks exist
   * Compares `implied_mode_price` (OPEX Magnet) vs. `spot` + 1 actionable hedging/target idea.
3. **`chart_2a_term_structure` (Chart 2A `VIX9D → VIX → VIX3M → VIX6M` vs 1Y DB Median Reader):**
   * Classifies live curve geometry directly from `term_curve`:
     * **`Upward Sloping (Normal Contango)`**: `VIX9D < VIX < VIX3M < VIX6M` → *"Calm carry environment; near-term fear is cheaper than long-term risk, supporting steady VRP harvesting."*
     * **`Front-End Kink (Event Risk)`**: `VIX9D > VIX` while `VIX < VIX3M` → *"Localized event risk priced into the next 9 days (CPI/FOMC/earnings). Watch for a mechanical Vanna rally once the event passes."*
     * **`Full Downward Slope (Backwardation)`**: `VIX9D > VIX > VIX3M` → *"Systemic stress and active deleveraging. Near-term panic exceeds 3-month vol; avoid selling puts or catching early dips until the front end drops below VIX3M."*
     * **`Flat / Flattening`**: `0.95 <= VIX/VIX3M <= 1.02` → *"Transition zone; hedgers are quietly bidding up 30-day protection."*
   * Also compares the current curve against the 1-year DB median (`median_1y`) and outputs 1 actionable idea.
4. **`chart_2b_vrp_history` (Chart 2B `252d Rolling VRP Z-Score` Reader):**
   * Reads current `vrp_z_252d`, its 5-day delta (`vrp_z_today - vrp_z_5d_ago`), and 1-year percentile from `OptionsVolHistory` DB.
   * Explains whether VRP is in **Sweet Spot (`+0.5σ` to `+1.8σ`)**, **Overcrowded (`> +2.0σ`)**, or **Dislocation (`< −1.5σ`)**, whether it is **expanding or compressing** over the past 5 sessions, and gives a concrete 13w–16w positioning idea.

---

## 3. Frontend: Non-Clipping Pop-Up Glossary & Enhanced `/options-lab` UI

### 3.1 Centralized Plain-English Glossary (`frontend/src/lib/optionsLabGlossary.ts`)

Export a typed dictionary `OPTIONS_LAB_GLOSSARY: Record<string, GlossaryEntry>`:

```typescript
export interface GlossaryEntry {
  title: string;
  whatItMeasures: string;     // 1-2 simple sentences, zero jargon
  statesAndShifts: string[];  // Bullet list of what each state/shape/change means
  howToUse: string;           // 1 concrete actionable rule
}
```

Include complete entries for **every KPI card and chart** in `page.tsx`:
* **Clock 1 Cards:** `OPEX CALENDAR` (`Next Monthly OPEX`), `DEALER GEX` / `NET GEX REGIME`, `VANNA` / `VEX`, `CHARM` / `CEX`, `OPEX UNPIN RISK`, `VOLUME REGIME`, `VGEX`, `0DTE HEAT`, `WALL CORRIDOR`.
* **Cross-Asset Synthesis & Clock 2 Cards:** `DISPERSION` (`Pod-Shop Dispersion`), `MOVE INDEX` (`Volatility Co-Signer`), `25D SKEW` (`SKEW / VIX` & `True 25Δ Skew`), `VIX TERM` (`VIX / VIX3M Ratio`), `COR1M` (`^COR1M Implied Corr`), `INVERSE ETF` (`3Fourteen Inverse ETF Capitulation`), `VRP ZSCORE` (`Dynamic VRP 252d Z`), `PEAK-VRP 13W-16W`, `GAMMA FLIP`, `VRP`.
* **All 4 Charts:**
  * `CHART 1A` (how to read Split GEX, OI vs vGEX, OI vs Vol, Vanna, and Charm bars + call/put walls)
  * `CHART 1B` (how to read Breeden-Litzenberger Tall Narrow Bell vs. Fat Left Tail vs. Wide/Bimodal density)
  * `CHART 2A` (how to read **Upward Sloping Contango**, **Front-End Kink**, **Flat/Flattening**, and **Full Downward Slope / Backwardation** vs. 1Y Median)
  * `CHART 2B` (how to read **Sweet Spot `+0.5σ` to `+1.8σ`**, **Overcrowded `> +2.0σ`**, and **Dislocation `< −1.5σ`**)

### 3.2 Upgrade `frontend/src/components/FinancialTooltip.tsx`

* Refactor `MetricTip` to use `createPortal(..., document.body)` with `getBoundingClientRect()` viewport collision detection so tooltips **never clip** behind `overflow-hidden` card containers or screen edges.
* When `term` matches an entry in `OPTIONS_LAB_GLOSSARY`, render the structured 3-part card (**What it measures**, **What changes & states mean**, **Actionable rule**); otherwise fall back gracefully to the existing `explanation` prop so all other pages using `MetricTip` keep working.
* Export `ChartGuideTip` from `FinancialTooltip.tsx` (renders a compact `How to Read ⓘ` pill button for chart headers).

### 3.3 UI Enhancements in `frontend/src/app/options-lab/page.tsx`

1. **Top Dual-Clock Master Verdict Strip** (right below the ticker selector bar):
   * Displays `dualClock.intelligence.master_verdict`: **8-Scenario Archetype** badge, **Clock 1 vs. Clock 2 Alignment** pill, **Dominant Override Driver**, and **2–3 bulleted Actionable Ideas**.
2. **All KPI Cards (Clock 1 6-card row, 4 Cross-Asset Barometers, Clock 2 4w & 13w–16w cards):**
   * Ensure every single card title/metric has a `MetricTip` trigger (adding the missing ones on `Next Monthly OPEX`, `Net GEX Regime`, `OPEX Unpin Risk`, `Volume Regime`, `VIX / VIX3M Ratio`, `^COR1M Implied Corr`, `3Fourteen Inverse ETF Share`, `4w Implied 1σ Range`, and `Dynamic VRP 252d Z`).
   * Render the dynamic relational pill from `dualClock.intelligence.card_badges[key]` (icon + label + `relation_note` subtitle when an override like `🔇 Faded by −GEX` or `🌊 Cash Override` is active).
3. **All 4 Charts (Chart 1A, Chart 1B, Chart 2A, Chart 2B):**
   * Add `<ChartGuideTip term="CHART 1A" />` .. `<ChartGuideTip term="CHART 2B" />` to each chart header.
   * Directly beneath each chart, render a compact **Live Graph Readout Strip** displaying `dualClock.intelligence.chart_insights[chartKey]` (`shape_tag` badge + dynamic plain-English interpretation + `Action:` takeaway).

---

## 4. Verification Checklist

1. Call `GET /api/v1/options-lab/dual-clock/SPY?force=true` and confirm `wall_schema_version === 4` and `intelligence.master_verdict`, `intelligence.card_badges`, and `intelligence.chart_insights` (for all 4 charts) populate dynamically from live chain + DB history.
2. Switch tickers (`SPY` → `NVDA` → `TLT` → `GLD`) and verify card badges, dominance overrides, and graph readouts change dynamically for each ticker.
3. Hover every `MetricTip` and `ChartGuideTip` across all cards and all 4 charts—verify portal popups never clip at screen edges and explain every metric and chart shape in plain English.
4. Confirm zero regression to `/ping` latency (`< 50ms`) and `OptionsDualClockCache` fast reads.