# Antigravity IDE Specification: Global & US Share Buybacks Analytics Page (`/buybacks`)

> **Copy-Paste Prompt for Antigravity IDE:**
> *"Read `antigravity_buybacks_page_spec.md` and implement the new Share Buybacks Analytics backend (`db_models.py`, `buybacks_engine.py`, `routes.py`) and frontend page (`frontend/src/app/buybacks/page.tsx` + `Header.tsx` nav link). Ensure all external API fetches and DB writes run off the asyncio event loop via `asyncio.to_thread` so `/ping` remains non-blocking."*

---

## 1. Architecture & Data Sources

| Component | Source / Endpoint | Granularity & Earliest History | Purpose |
| :--- | :--- | :--- | :--- |
| **US Company Buybacks** | [SEC EDGAR XBRL API](https://www.sec.gov/search-filings/edgar-application-programming-interfaces) (`data.sec.gov/api/xbrl/companyfacts/`) | Quarterly (`10-Q`/`10-K`), **2009-Q1 → Present** | `PaymentsForRepurchaseOfCommonStock` aggregated to US Total & 11 GICS Sectors |
| **Global Country Buybacks** | [FMP Cash Flow API](https://site.financialmodelingprep.com/developer/docs/stable/cashflow-statement) / [EODHD Fundamentals](https://eodhd.medium.com/fundamentals-glossary-common-stock-bbdd45a01e58) / `yfinance` | Quarterly/Annual (`Repurchase Of Capital Stock`), **2009–Present** (varies by exchange) | Multi-country buybacks (`USA`, `JPN`, `GBR`, `EUR`, `AUS`, `CAN`) converted to USD |
| **Market Benchmarks** | `yfinance` / FRED (`SPY`, `QQQ`/`^NDX`, `^TNX` / `DGS10`) | Daily/Quarter-End, **1993–Present** | Price & yield overlays + SPY total market cap denominator |
| **Country Annual GDP** | [World Bank API](https://api.worldbank.org/v2/country/US/indicator/NY.GDP.MKTP.CD?format=json) (`NY.GDP.MKTP.CD`) + FRED `GDP` | Quarterly (US) / Annual (Global), **1960–Present** | `% of Country Annual GDP` denominator (no API key needed for World Bank) |

---

## 2. Backend Step 1: Database Models (`backend/app/models/db_models.py`)

Add two persistent tables so `/buybacks` loads instantaneously from PostgreSQL/SQLite without live-scraping on page load:

```python
class BuybackQuarterlyAggregate(Base):
    __tablename__ = "buyback_quarterly_aggregates"

    id = Column(String, primary_key=True)  # e.g. "USA:ALL:2026-Q3" or "USA:Information Technology:2026-Q3"
    country_iso3 = Column(String, index=True, nullable=False)  # USA, JPN, GBR, EUR, AUS, CAN
    gics_sector = Column(String, index=True, nullable=False)   # "ALL" or one of 11 GICS sectors
    calendar_quarter = Column(String, index=True, nullable=False)  # "2026-Q3"
    period_end = Column(Date, index=True, nullable=False)
    gross_buybacks_usd_bn = Column(Float, nullable=False, default=0.0)
    net_buybacks_usd_bn = Column(Float, nullable=True)
    ttm_buybacks_usd_bn = Column(Float, nullable=True)
    yoy_roc_pct = Column(Float, nullable=True)
    qoq_roc_pct = Column(Float, nullable=True)
    ttm_yoy_roc_pct = Column(Float, nullable=True)
    pct_of_spy_cap = Column(Float, nullable=True)
    pct_of_country_gdp = Column(Float, nullable=True)
    constituent_count = Column(Integer, default=0)
    source = Column(String, default="EDGAR_XBRL")
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class BuybackBenchmarkQuarter(Base):
    __tablename__ = "buyback_benchmark_quarters"

    calendar_quarter = Column(String, primary_key=True)  # "2026-Q3"
    period_end = Column(Date, index=True, nullable=False)
    spy_close = Column(Float, nullable=True)
    ndq_close = Column(Float, nullable=True)       # QQQ or ^NDX quarter-end close
    us10y_yield = Column(Float, nullable=True)     # ^TNX / FRED DGS10 (%)
    spy_market_cap_usd_bn = Column(Float, nullable=True)
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
```

---

## 3. Backend Step 2: Buybacks Ingestion & ROC Engine (`backend/app/quant_engine/buybacks_engine.py`)

Create `backend/app/quant_engine/buybacks_engine.py` with:

1. **Calendar-Quarter Normalization**:
   - Map every company's `period_end` date to `YYYY-Q{1..4}` (`(month - 1) // 3 + 1`) so companies with off-calendar fiscal years (e.g., Japan March 31, US Retail Jan 31) align cleanly.
   - For `10-K` annual XBRL facts without standalone Q4 tags, compute `Q4 = FY - (Q1 + Q2 + Q3)` when all 3 prior quarters exist.
2. **US SEC EDGAR XBRL Collector (`_fetch_edgar_buybacks_sync`)**:
   - Query `https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json` (with required `User-Agent` header and `0.15s` rate-limit sleep to stay under SEC's 10 req/sec rule).
   - Extract `us-gaap:PaymentsForRepurchaseOfCommonStock` (fallback: `PaymentsForRepurchaseOfEquity` and `StockRepurchasedDuringPeriodValue`) from **2009-Q1** to present.
   - Join each ticker to its `gics_sector` from your existing 77-GICS-industry database table.
3. **International Collector (`_fetch_global_buybacks_sync`)**:
   - Use `yfinance` (or FMP/EODHD if key present) for major index constituents across `JPN` (`.T`), `GBR` (`.L`), `EUR` (`.DE`, `.PA`, `.AS`), `AUS` (`.AX`), and `CAN` (`.TO`).
   - Extract `Repurchase Of Capital Stock` from quarterly/annual cash-flow statements, convert local currency to USD using quarter-end FX (`JPY=X`, `GBPUSD=X`, `EURUSD=X`, `AUDUSD=X`, `CAD=X`), and aggregate by `(country_iso3, "ALL", calendar_quarter)`.
4. **Benchmarks & Denominators**:
   - Fetch quarterly closes for `SPY`, `QQQ` (or `^NDX`), and `^TNX` via `yfinance` from `2009-01-01` to present.
   - **SPY Capitalization Denominator**: Compute `pct_of_spy_cap = (ttm_or_quarterly_buybacks_usd_bn / spy_total_index_cap_usd_bn) * 100` (using summed constituent market caps or S&P 500 historical market cap proxy).
   - **Country Annual GDP Denominator**: Fetch `https://api.worldbank.org/v2/country/USA;JPN;GBR;EMU;AUS;CAN/indicator/NY.GDP.MKTP.CD?format=json&date=2008:2026&per_page=500` (plus FRED `GDP` for latest US quarters) and compute `pct_of_country_gdp = (ttm_buybacks_usd_bn / country_annual_gdp_usd_bn) * 100`. Forward-fill the latest available World Bank annual GDP for the current year if not yet published.
5. **ROC Calculation**:
   - Sort chronologically by `calendar_quarter`:
     - `yoy_roc_pct = ((val_t / val_{t-4}) - 1) * 100` (guarded against `<= 0` denominators)
     - `qoq_roc_pct = ((val_t / val_{t-1}) - 1) * 100`
     - `ttm_yoy_roc_pct = ((ttm_t / ttm_{t-4}) - 1) * 100`
6. **Non-Blocking Async Wrapper**:
   - Expose `async def refresh_buybacks_cache()` which runs all network/DB steps inside `await asyncio.to_thread(...)` and frees memory with `gc.collect()` afterward.

---

## 4. Backend Step 3: API Endpoints (`backend/app/api/routes.py`)

Add 4 endpoints under `api_router` (`/api/v1/buybacks/...`):

1. **`GET /v1/buybacks/us-macro`**:
   - Returns `{ series: [...], table: [...] }` sorted chronologically from earliest quarter (`2009-Q1`) to latest.
   - Each item includes: `calendar_quarter`, `period_end`, `gross_buybacks_usd_bn`, `net_buybacks_usd_bn`, `yoy_roc_pct`, `qoq_roc_pct`, `ttm_yoy_roc_pct`, `pct_of_spy_cap`, `pct_of_country_gdp`, `spy_close`, `ndq_close`, `us10y_yield`.
2. **`GET /v1/buybacks/us-sectors`**:
   - Accepts optional `?sectors=Information+Technology,Financials` query param.
   - Returns `{ quarters: [...], sectors: [...], sector_series: { sectorName: [...] }, table: [...] }` combining each GICS sector's ROC with `spy_close`, `ndq_close`, and `us10y_yield`.
3. **`GET /v1/buybacks/countries`**:
   - Returns `{ countries: ["USA", "JPN", "GBR", "EUR", "AUS", "CAN"], series: [...], table: [...] }`.
   - Each table row includes `calendar_quarter`, `period_end`, `country_iso3`, `gross_buybacks_usd_bn`, `yoy_roc_pct`, `qoq_roc_pct`, `spread_vs_us_roc_pts`, `pct_of_spy_cap`, `pct_of_country_gdp`.
4. **`POST /v1/buybacks/refresh`**:
   - Triggers `asyncio.create_task(refresh_buybacks_cache())` and immediately returns `{"status": "started"}` so the HTTP request never blocks.

---

## 5. Frontend Step 4: New Page (`frontend/src/app/buybacks/page.tsx`) & Nav Link

1. **Navigation (`frontend/src/components/Header.tsx`)**:
   - Add `{ label: "9. Share Buybacks", href: "/buybacks" }` to `NAV_ITEMS_ROW_2` (or the header utility bar).
2. **Page Layout (`frontend/src/app/buybacks/page.tsx`)**:
   - Top control bar with **Mode Tabs**:
     - **Tab 1: US Single-Country & Sectors**
     - **Tab 2: Global Country Comparison vs. US**
   - Top right **ROC Metric Toggle** (`YoY ROC %` | `QoQ ROC %` | `TTM YoY ROC %`) and **Date Range Brush / Slider** (default: Earliest Available → Latest).
3. **Tab 1 Visualizations & Supporting Table**:
   - **Graph 1A — US Macro Buyback ROC vs. SPY, NDQ & US 10Y Yield**:
     - Recharts `ComposedChart` with `ResponsiveContainer`.
     - **Left Y-Axis**: US Buyback ROC (`%`) as a `Bar` or `Area` series + `0%` `ReferenceLine`.
     - **Right Y-Axis 1**: `SPY` & `NDQ (QQQ)` prices (toggleable to **Indexed = 100** at start date so both curves align cleanly).
     - **Right Y-Axis 2 (or normalized overlay)**: `US 10Y Yield (%)` dashed amber line.
   - **Graph 1B — US GICS Sectors Buyback ROC vs. SPY, NDQ & US 10Y Yield**:
     - Interactive **11 GICS Sector toggle pills** (defaulting to Top 4 sectors: `Information Technology`, `Financials`, `Health Care`, `Consumer Discretionary`, with "Select All / Clear").
     - Recharts `ComposedChart`: Left Y-Axis = selected sector **Buyback ROC (%)** lines; Right Y-Axis = `SPY`, `NDQ`, and `US 10Y Yield` dashed overlays.
   - **Table 1 — US Buyback & Macro Data Table**:
     - Columns: `Quarter / Date` | `Scope (US / Sector)` | `Buybacks ($B)` | `YoY ROC (%)` | `QoQ ROC (%)` | `% of SPY Cap` | `% of US Annual GDP` | `SPY` | `NDQ` | `US 10Y (%)`.
     - Include a `Sector` filter dropdown and `Export CSV` button.
4. **Tab 2 Visualizations & Supporting Table**:
   - **Graph 2A — Quarterly Country Buyback ROC vs. US ROC**:
     - Recharts `LineChart`:
       - **US Buyback ROC (%)** rendered as a thick, high-contrast cyan baseline (`strokeWidth={3}`).
       - **Japan (`JPN`), UK (`GBR`), Eurozone (`EUR`), Australia (`AUS`), Canada (`CAN`)** rendered as toggleable colored lines.
       - `ReferenceLine y={0}` for contraction/expansion threshold.
   - **Table 2 — Global Country Buyback Comparison Table**:
     - Columns: `Quarter / Date` | `Country` | `Buybacks ($B USD)` | `YoY ROC (%)` | `QoQ ROC (%)` | `vs. US ROC (pts)` | `% of SPY Cap` | `% of Country Annual GDP`.
     - Include a `Country` filter dropdown and `Export CSV` button.

---

## 6. Verification Checklist

1. Run `POST /api/v1/buybacks/refresh` and confirm `/ping` responds in `< 50ms` during ingestion.
2. Verify `/api/v1/buybacks/us-macro`, `/api/v1/buybacks/us-sectors`, and `/api/v1/buybacks/countries` return non-empty series starting from `2009-Q1` (or earliest available constituent quarter).
3. Open `https://macro-nowcast.pages.dev/buybacks` and verify:
   - Graph 1A & 1B render US & Sector ROC alongside SPY, NDQ, and US 10Y Yield.
   - Graph 2A renders quarterly country ROCs against the US ROC baseline.
   - Both supporting tables display `Date/Quarter`, `Absolute Buybacks ($B)`, `ROC (%)`, `% of SPY Cap`, and `% of Country Annual GDP`.
