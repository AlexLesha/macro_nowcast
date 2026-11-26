# Antigravity IDE Specification: Variant Perception (VP) Analytic Framework, Bubble/Crash Radar & Macro Integration (`/vp-radar`)

> **Copy-Paste Prompt for Antigravity IDE:**
> *"Read `antigravity_variant_perception_spec.md` and implement the Variant Perception Analytic Framework across the backend (`backend/app/quant_engine/vp_engine.py`, `backend/app/models/db_models.py`, `backend/app/api/routes.py`) and frontend (`frontend/src/app/vp-radar/page.tsx`, plus lightweight badges in `/synthesis`, `/stock-analysis`, and `Header.tsx`). All models must compute dynamically from live FRED, SEC EDGAR XBRL, OECD/BIS, and yfinance data—zero static or hardcoded scores. Wrap all SciPy/NumPy/DB work in `asyncio.to_thread` so Render's event loop never blocks `/ping`."*

---

## 1. Framework Architecture & Integration Map

Variant Perception (VP) operates on three time horizons (**Structural Map**, **Business Cycle Radar**, **Tactical Bubble/Crash Radar**). Rather than overloading existing pages, we **weave** key regime/stock scores into existing pages and house the heavy real-time quantitative engines on a dedicated **`/vp-radar`** page:

| VP Pillar | Horizon | Core Quantitative Function | Integration Target in `macro-nowcast` |
| :--- | :--- | :--- | :--- |
| **1. Macro Risk Indicator (0–100)** | 6–12M | ML/decision-tree composite trained on 60/40 downside volatility (`0–45` Risk-Off, `45–60` Neutral, `60–100` Risk-On) | **`/vp-radar`** (full breakdown) + **`/synthesis`** & **`/`** (Regime Cross-Check Pill) |
| **2. PLUS Leading Economic Indicators (LEIs)** | 6M Lead | Prompt, Long-history, Unrevised, Smoothed inputs + QoQ Diffusion Index | **`/vp-radar`** (US & Global LEI Diffusion) |
| **3. Liquidity ("Hierarchy of Money")** | 6–12M | Global Excess Liquidity, BCFI (G20 easing breadth), & VP **Mehrling Multiplier** | **`/vp-radar`** (Liquidity & Monetary Margin of Safety) |
| **4. LPPL Bubble & Crash Climax** | Days–Weeks | Didier Sornette Log-Periodic Power Law ($t_c$ critical reversal window + confidence score) | **`/vp-radar`** (Live Bubble/Crash Scanner) + **`/outliers`** (signal badge) |
| **5. Market Structure & Breadth Squeeze** | Days–Weeks | Cumulative A/D Divergence, **VP Thrust** (notional A/D), **VP Autocorrelation** (1W vs 1Y cross-sectional capitulation), & Equity Supply Surge | **`/vp-radar`** (Crash/Squeeze & Narrow Breadth Panel) |
| **6. VP Analog (Dynamic Time Warping)** | 2W–3M | DTW sequence alignment of current 30-day price/macro wave vs. historical regimes | **`/vp-radar`** (Top-3 Historical Analogs + Base-Rate Forward Return) |
| **7. Capital Cycle 3.0** | 2–3+ Yrs | `(Capex + R&D)/Assets`, `D&A/Assets`, and `Marginal ROIC` ($\Delta \text{NOPAT}/\Delta \text{IC}$) | **`/stock-analysis`** (Stock/Sector Dossier) + **`/vp-radar`** (11-Sector Scarcity Matrix) |
| **8. Crowding Score (0–100)** | 1–6M | Asymmetric payoff filter: Crowded (>80) = muted upside, outsized crash risk; Middle Way (30–70) = optimal | **`/stock-analysis`** (Ticker Crowding Gauge) + **`/vp-radar`** (Sector Crowding vs. Capital Cycle Scatter) |

---

## 2. Free Data Sources & Proxy Mapping (Zero Paid Subscriptions Required)

Every module below uses **free, unauthenticated or free-key APIs** already compatible with `macro_nowcast`:

1. **FRED API (Already configured)** — US LEI & Liquidity inputs:
   - **Growth LEI**: Building Permits (`PERMIT`), Temporary Help Services (`TEMPHELPS`), ISM New Orders / Mfg Hours (`AWHMAN`), Initial Claims inverted (`ICSA`), HY Credit Spread inverted (`BAMLH0A0HYM2`).
   - **Inflation LEI**: PPI Finished Goods (`WPSFD49207`), 5Y5Y Breakeven (`T5YIFR`), Oil/Commodity YoY (`DCOILWTICO`).
   - **Liquidity & Mehrling Multiplier**: Real M1 (`M1SL / CPIAUCSL`), Fed Reserves (`TOTRESNS`), Commercial Bank Credit (`TOTBKCR`), ON RRP (`RRPONTSYD`), Treasury General Account (`WTREGEN`), Yield Curve (`T10Y2Y`), Chicago Fed NFCI (`NFCI`).
2. **yfinance / Polygon (Already configured)** — Market Structure, LPPL, DTW & Crowding:
   - Daily OHLCV + Volume for **SPY, QQQ, IWM, RSP (equal-weight S&P), TLT, GLD, BTC-USD**, the **11 GICS Sector ETFs**, and a liquid **S&P 100 / Nasdaq 100 constituent basket** (cached in PostgreSQL/SQLite so it never re-fetches on page load).
3. **SEC EDGAR XBRL (`stock_compressed_store.py`)** — Capital Cycle 3.0 & Equity Supply:
   - `PaymentsForCapitalExpenditures`, `ResearchAndDevelopmentExpense`, `DepreciationAndAmortization`, `Assets`, `OperatingIncomeLoss`, `LongTermDebt`, `StockholdersEquity`.
   - **Equity Supply Surge proxy**: SEC EDGAR full-text search API (`efts.sec.gov/LATEST/search-index?forms=S-1,424B4`) rolling 30-day IPO/secondary filing count.
4. **OECD / BIS Public SDMX APIs (Free, No Key)** — International LEIs & BCFI:
   - OECD Composite Leading Indicators (CLI) for G20 economies + BIS Central Bank Policy Rates (`WS_CBPOL`) to compute the **Business Cycle Financing Index (BCFI)**.

> **Optional Paid Upgrades (Not Required to Launch):**
> - *Institutional Crowding*: EPFR Global Fund Flows or Bloomberg/FactSet consensus dispersion (we use free `yfinance` short interest % of float + ETF volume-flow Z-score + 52-week price/RSI crowding proxy).
> - *30-Country Daily Macro*: Macrobond (replaced by free FRED + OECD CLI).

---

## 3. Backend Step 1: Database Persistence (`backend/app/models/db_models.py`)

Add a single compressed JSON/row snapshot table plus a historical signal log so `/vp-radar` loads in `< 50ms` and tracks signal history dynamically:

```python
class VPRadarSnapshot(Base):
    __tablename__ = "vp_radar_snapshots"

    id = Column(String, primary_key=True)  # e.g. "LATEST" or "YYYY-MM-DD"
    as_of_date = Column(Date, index=True, nullable=False)
    macro_risk_score = Column(Float, nullable=False)       # 0-100
    macro_risk_regime = Column(String, nullable=False)     # "RISK_ON" | "NEUTRAL" | "RISK_OFF"
    lei_growth_diffusion = Column(Float, nullable=False)   # 0-100%
    lei_inflation_diffusion = Column(Float, nullable=False)# 0-100%
    excess_liquidity_z = Column(Float, nullable=False)
    bcfi_easing_pct = Column(Float, nullable=False)        # 0-100% G20 central banks easing
    mehrling_multiplier = Column(Float, nullable=False)    # Monetary margin of safety Z-score
    breadth_divergence_z = Column(Float, nullable=False)   # RSP/SPY & A/D divergence
    vp_thrust_z = Column(Float, nullable=False)            # Notional up/down volume thrust
    vp_autocorrelation = Column(Float, nullable=False)     # 5D rolling corr(1W_ret, 1Y_ret)
    payload_json = Column(Text, nullable=False)            # Full dynamic JSON (LPPL, DTW, Sectors, Crowd)
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
```

---

## 4. Backend Step 2: VP Quantitative Engine (`backend/app/quant_engine/vp_engine.py`)

Implement all 6 concrete mathematical engines dynamically (using `numpy`, `scipy`, `pandas`—all pre-installed):

### 4.1 PLUS Leading Economic Indicator & Macro Risk Indicator (`0–100`)
- Fetch FRED series (`PERMIT`, `TEMPHELPS`, `AWHMAN`, `ICSA`, `BAMLH0A0HYM2`, `M1SL`, `CPIAUCSL`, `T10Y2Y`, `NFCI`).
- Apply **PLUS rules**:
  - **S**moothed: 3-month / 6-month annualized rate of change (`(x_t / x_{t-3})^4 - 1`) smoothed with a 3-period EMA to suppress noisy monthly prints.
  - Compute **Growth Diffusion (%)** and **Inflation Diffusion (%)** = `% of inputs with positive 3m/3m momentum`.
- **Macro Risk Indicator (`0–100`)**:
  - Combine Growth LEI Z-score (35%), Excess Liquidity Z-score (25%), BCFI Policy Breadth (20%), and inverted NFCI/Credit Stress Z-score (20%) via a logistic sigmoid mapped to `0–100`.
  - Classify strictly: `>= 60` -> `"RISK_ON"`, `45–60` -> `"NEUTRAL"`, `< 45` -> `"RISK_OFF"`.

### 4.2 Hierarchy of Money: Excess Liquidity, BCFI & Mehrling Multiplier
- **Global Excess Liquidity**: `YoY(M1_Real) - YoY(Industrial_Production_or_Nominal_Proxy) - YoY(CPI)`, standardized as a 5-year Z-score.
- **BCFI**: Query BIS/FRED policy rates across major economies (US, Eurozone, UK, Japan, Canada, Australia, China, Brazil, India); compute `% of central banks whose latest 6-month rate change < 0` (`0%` = synchronized tightening, `100%` = synchronized easing).
- **VP Mehrling Multiplier**: Compute the 6-layer monetary safety composite Z-score:
  1. `Fed_Reserves / Commercial_Bank_Credit`
  2. `(Fed_Total_Assets - TGA - RRP) / S&P500_Market_Cap_Proxy`
  3. `M1 / M2` (narrow-to-broad liquidity preference)
  4. `Commercial_Bank_Deposits / Bank_Loans`
  5. `Inverted HY_OAS_Spread` (collateral quality)
  6. `Inverted MOVE_Index_or_T10Y2Y_Stress` (dealer balance-sheet capacity)

### 4.3 Real-Time LPPL Bubble & Crash Climax Detector
Fit the **Log-Periodic Power Law Singularity (LPPLS)** equation on rolling 90-day, 120-day, and 180-day windows for `SPY`, `QQQ`, `SMH`, `IWM`, `GLD`, `TLT`, `BTC-USD`, and top sector ETFs:
$$\ln p(t) = A + B(t_c - t)^m + C(t_c - t)^m \cos\big(\omega \ln(t_c - t) - \phi\big)$$
- **Implementation**: Use Filimonov-Sornette linear-nonlinear variable separation (linear least squares for $A, B, C_1, C_2$ given nonlinear $(t_c, m, \omega)$ optimized via `scipy.optimize.minimize` with Nelder-Mead/L-BFGS-B).
- **Qualifying Filter Constraints**:
  - Power-law exponent $0.1 \le m \le 0.9$
  - Log-periodic angular frequency $6.0 \le \omega \le 13.0$
  - Critical time horizon $t_c \in [t_{\text{now}} + 1, t_{\text{now}} + 45\text{ trading days}]$
  - **Bubble Climax (`SELL` risk)**: $B < 0$ (super-exponential rally). Weight conviction higher when `Macro Risk Indicator < 60`.
  - **Crash Climax (`BUY` capitulation)**: $B > 0$ (super-exponential selloff).
- **LPPL Confidence Score (`0–100%`)**: Fraction of rolling windows `[90d, 120d, 150d, 180d]` that converge to valid $(m, \omega, t_c)$ parameters, plus the median projected reversal window `[t_c_min, t_c_max]`.

### 4.4 Market Structure: Narrowing Breadth, VP Thrust & VP Autocorrelation
Using daily data for S&P 100 / liquid sector universe:
- **Breadth Divergence**: Compare `RSP / SPY` (equal-weight vs. cap-weight) 60-day ROC and `% of constituents > 50d & 200d SMA` against `SPY` proximity to 52-week highs. Flag `"NARROW_BREADTH_WARNING"` when `SPY` is within 3% of 52W high while `< 50%` of constituents are above 50d SMA.
- **VP Thrust Signal**: Compute daily notional flow differential:
  $$\text{Thrust}_t = \frac{\sum_{i \in \text{Up}} (\text{Close}_i \times \text{Vol}_i) - \sum_{i \in \text{Down}} (\text{Close}_i \times \text{Vol}_i)}{\sum_{\text{All}} (\text{Close}_i \times \text{Vol}_i)}$$
  Smooth with a 5-day sum and take a 252-day Z-score. `Z < -2.0` triggers a **Forced-Liquidation / Short-Squeeze Buy** alert.
- **VP Autocorrelation Signal**: Over all constituents $i$, compute the cross-sectional Pearson correlation $\rho_t = \text{corr}(R_{i, \text{1W}}, R_{i, \text{1Y}})$ and take a 5-day rolling average. When $\rho_t > 0.45$ **and** median constituent 1-year return $< -10\%$, trigger `"CAPITULATION_AUTOCORR_BUY"`.

### 4.5 VP Analog (Dynamic Time Warping — DTW)
- Take the last `30` trading days of normalized returns for `SPY`, `QQQ`, `TLT`, `GLD`, and `DXY` (or single-asset price series).
- Slide a `30`-day window across `2000–Present` daily history (skipping the last 60 days) and compute **DTW distance** (pure NumPy dynamic programming `O(30^2)` per candidate window—fast and zero extra dependencies).
- Return the **Top 3 Historical Analog Dates**, their **DTW Similarity Score (0–100%)**, and the **Empirical Forward Return Distribution** (`+2W`, `+1M`, `+3M`).

### 4.6 Capital Cycle 3.0 & Crowding Score (`0–100`)
- **Capital Cycle 3.0 (from `stock_compressed_store.py` EDGAR XBRL)**:
  - `Capex_RD_Intensity = (Capex + R&D) / Total_Assets`
  - `Depreciation_Ratio = D&A / Total_Assets`
  - `Marginal_ROIC = (Operating_Income_TTM - Operating_Income_Prior_TTM) / (Invested_Capital_t - Invested_Capital_{t-4})`
  - Classify sectors/stocks: **Capital Scarce** (low Capex/Assets percentile + rising Marginal ROIC) vs. **Capital Abundant** (high Capex/Assets percentile + falling Marginal ROIC).
- **Crowding Score (`0–100`)**:
  - Combine percentile ranks of: (1) 6M & 12M Price Momentum Z-score, (2) ETF/Stock Dollar-Volume Flow Surge, (3) Inverse Short Interest % of Float (low short interest = crowded long), and (4) Distance above 200d SMA.
  - Label: `> 80 = CROWDED_FRAGILE`, `30–70 = MIDDLE_WAY_OPTIMAL`, `< 20 = DISTRESSED_UNLOVED`.

---

## 5. Backend Step 3: API Endpoints (`backend/app/api/routes.py`)

Add 3 endpoints under `api_router`:
1. **`GET /v1/vp-radar/snapshot`**: Returns the cached `VPRadarSnapshot` (`macro_risk`, `lei_diffusion`, `liquidity`, `lppl_alerts`, `breadth_squeeze`, `dtw_analogs`, `capital_cycle_vs_crowding`). If DB is empty, triggers background compute and returns `status: "warming"`.
2. **`GET /v1/vp-radar/stock-overlay/{ticker}`**: Returns live VP **Capital Cycle 3.0** ratios, **Crowding Score (0–100)**, and **LPPL Status** for `/stock-analysis`.
3. **`POST /v1/vp-radar/refresh`**: Starts `asyncio.create_task(refresh_vp_radar_async())` (offloading all heavy math to `asyncio.to_thread`) and returns `{"status": "started"}` immediately.

---

## 6. Frontend Step 4: Dedicated Page (`frontend/src/app/vp-radar/page.tsx`) & Light Weaving

### 6.1 New Page: `/vp-radar` (`9. VP Bubble & Cycle Radar`)
Add `{ label: "9. VP Bubble & Cycle Radar", href: "/vp-radar" }` to `Header.tsx` and build `frontend/src/app/vp-radar/page.tsx` with 5 live, data-driven panels:
1. **Top Regime Strip**:
   - **Macro Risk Indicator Gauge (0–100)** with `Risk-Off (<45)` / `Neutral (45–60)` / `Risk-On (>60)` zones + **Mehrling Multiplier** + **BCFI Easing %** + **Global Excess Liquidity Z-Score**.
2. **Real-Time LPPL Bubble & Crash Scanner**:
   - Live table & interactive price + LPPL fitted curve chart for `SPY`, `QQQ`, `SMH`, `IWM`, `GLD`, `TLT`, `BTC-USD`, and sector ETFs showing **Signal (`BUBBLE_CLIMAX` / `CRASH_CLIMAX` / `NONE`)**, **Confidence (%)**, and **Projected $t_c$ Reversal Window**.
3. **Market Structure & Breadth Squeeze Panel**:
   - Dual chart: `SPY vs. RSP/SPY Breadth Divergence` + `VP Thrust Z-Score` & `VP Autocorrelation` with threshold bands (`Thrust < -2.0` and `Autocorr > 0.45` highlighted as capitulation buy zones).
4. **VP Analog (Dynamic Time Warping) Viewer**:
   - Overlaid normalized 30-day chart comparing **Today** vs. the **Top 3 Historical DTW Analogs**, plus a base-rate forward return table (`+2W`, `+1M`, `+3M`).
5. **Capital Cycle 3.0 vs. Crowding Score Matrix**:
   - Recharts `ScatterChart` plotting the **11 GICS Sectors** (X-axis = `Crowding Score 0–100`, Y-axis = `Capital Scarcity Score`) with the **Capital Scarce + Middle Way** sweet spot highlighted.

### 6.2 Weaving into Existing Pages
- **`/synthesis`**: Add a compact **VP Macro Risk Cross-Check** card comparing Hedgeye Quad + 42 Macro GRID against VP's `Macro Risk Indicator (0–100)` and flagging divergences (e.g., *"GRID = Reflation, but VP Macro Risk slipped to Neutral (51) on narrowing breadth"*).
- **`/stock-analysis`**: Fetch `/api/v1/vp-radar/stock-overlay/{ticker}` to display the ticker's **Capital Cycle 3.0** (`Capex+R&D/Assets`, `D&A/Assets`, `Marginal ROIC`) and **Crowding Score (0–100)** badge.

---

## 7. Verification Checklist

1. Run `POST /api/v1/vp-radar/refresh` and verify `/ping` stays `< 50ms` while LPPL optimization and DTW matching run in `asyncio.to_thread`.
2. Confirm `/api/v1/vp-radar/snapshot` returns live computed values (zero hardcoded placeholders) and persists to `vp_radar_snapshots`.
3. Open `https://macro-nowcast.pages.dev/vp-radar` and verify all 5 panels render dynamically, and check `/synthesis` and `/stock-analysis` for the VP regime cross-check and Capital Cycle/Crowding badges.
