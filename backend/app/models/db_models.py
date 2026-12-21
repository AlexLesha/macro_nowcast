from datetime import datetime, date, timezone
from typing import Optional, Dict, Any
from sqlalchemy import (
    Boolean,
    Column,
    String,
    Float,
    Date,
    DateTime,
    Text,
    BigInteger,
    Integer,
    LargeBinary,
    Index,
    PrimaryKeyConstraint,
    UniqueConstraint,
)
from app.db import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class MacroSeries(Base):
    """Stores macroeconomic time series data from FRED, Treasury, and other agencies."""
    __tablename__ = "macro_series"

    series_id = Column(String(64), nullable=False, index=True)
    source = Column(String(64), nullable=False, default="FRED")
    date = Column(Date, nullable=False, index=True)
    value = Column(Float, nullable=True)
    yoy_roc = Column(Float, nullable=True, comment="Year-over-Year Rate of Change in %")
    mom_roc = Column(Float, nullable=True, comment="Month-over-Month Rate of Change in %")
    z_score_3y = Column(Float, nullable=True, comment="3-Year Rolling Z-Score")
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        PrimaryKeyConstraint("series_id", "date", name="pk_macro_series"),
        Index("idx_macro_series_lookup", "series_id", "date"),
    )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "series_id": self.series_id,
            "source": self.source,
            "date": self.date.isoformat() if self.date else None,
            "value": self.value,
            "yoy_roc": self.yoy_roc,
            "mom_roc": self.mom_roc,
            "z_score_3y": self.z_score_3y,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class MarketDaily(Base):
    """Daily OHLCV, realized/implied volatility, VAMS and risk ranges for markets and factors."""
    __tablename__ = "market_daily"

    ticker = Column(String(32), nullable=False, index=True)
    asset_class = Column(String(64), nullable=False, default="EQUITY")
    date = Column(Date, nullable=False, index=True)
    open = Column(Float, nullable=True)
    high = Column(Float, nullable=True)
    low = Column(Float, nullable=True)
    close = Column(Float, nullable=True)
    volume = Column(Float, nullable=True)
    rv_21d = Column(Float, nullable=True, comment="21-day annualized realized volatility")
    iv_30d = Column(Float, nullable=True, comment="30-day implied volatility")
    vams_score = Column(Float, nullable=True, comment="Volatility-Adjusted Momentum Score")
    vams_state = Column(String(32), nullable=True, comment="BULLISH_TREND, NEUTRAL, BEARISH_TREND")
    rr_trade_low = Column(Float, nullable=True, comment="Risk Range Trade Low")
    rr_trade_high = Column(Float, nullable=True, comment="Risk Range Trade High")
    rr_trend_pivot = Column(Float, nullable=True, comment="Risk Range Trend Pivot")
    rr_trend_state = Column(String(32), nullable=True, comment="BULLISH, BEARISH, NEUTRAL")
    rr_tail_pivot = Column(Float, nullable=True, comment="Risk Range Tail Risk Pivot")

    __table_args__ = (
        PrimaryKeyConstraint("ticker", "date", name="pk_market_daily"),
        Index("idx_market_daily_lookup", "ticker", "date"),
    )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ticker": self.ticker,
            "asset_class": self.asset_class,
            "date": self.date.isoformat() if self.date else None,
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "close": self.close,
            "volume": self.volume,
            "rv_21d": self.rv_21d,
            "iv_30d": self.iv_30d,
            "vams_score": self.vams_score,
            "vams_state": self.vams_state,
            "rr_trade_low": self.rr_trade_low,
            "rr_trade_high": self.rr_trade_high,
            "rr_trend_pivot": self.rr_trend_pivot,
            "rr_trend_state": self.rr_trend_state,
            "rr_tail_pivot": self.rr_tail_pivot,
        }


class OptionsMicrostructure(Base):
    """Options microstructure analytics including GEX, walls, skew, and zero-DTE heat."""
    __tablename__ = "options_microstructure"

    ticker = Column(String(32), nullable=False, index=True)
    date = Column(Date, nullable=False, index=True)
    total_gex = Column(Float, nullable=True, comment="Total Gamma Exposure ($M per 1% move)")
    zero_dte_heat_ratio = Column(Float, nullable=True, comment="0DTE volume/OI concentration ratio")
    gamma_flip_level = Column(Float, nullable=True, comment="Dealer gamma flip strike price")
    call_wall = Column(Float, nullable=True, comment="Strike with highest positive gamma/open interest")
    put_wall = Column(Float, nullable=True, comment="Strike with highest negative gamma/open interest")
    skew_25d = Column(Float, nullable=True, comment="25-Delta Put IV minus 25-Delta Call IV")
    put_call_vol_ratio = Column(Float, nullable=True, comment="Put / Call volume ratio")
    crowding_z = Column(Float, nullable=True, comment="Options crowding Z-Score")

    __table_args__ = (
        PrimaryKeyConstraint("ticker", "date", name="pk_options_microstructure"),
        Index("idx_options_microstructure_lookup", "ticker", "date"),
    )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ticker": self.ticker,
            "date": self.date.isoformat() if self.date else None,
            "total_gex": self.total_gex,
            "zero_dte_heat_ratio": self.zero_dte_heat_ratio,
            "gamma_flip_level": self.gamma_flip_level,
            "call_wall": self.call_wall,
            "put_wall": self.put_wall,
            "skew_25d": self.skew_25d,
            "put_call_vol_ratio": self.put_call_vol_ratio,
            "crowding_z": self.crowding_z,
        }


class RegimeSnapshot(Base):
    """Daily macro regime nowcasts, quad probabilities, liquidity metrics, and portfolio weights."""
    __tablename__ = "regime_snapshots"

    date = Column(Date, primary_key=True, nullable=False, index=True)
    us_monthly_quad = Column(String(32), nullable=True, comment="Hedgeye monthly quad e.g. QUAD_1")
    us_quarterly_quad = Column(String(32), nullable=True, comment="Hedgeye quarterly quad e.g. QUAD_2")
    quad_1_prob = Column(Float, nullable=True, comment="Probability of Quad 1 (Growth+, Inflation-)")
    quad_2_prob = Column(Float, nullable=True, comment="Probability of Quad 2 (Growth+, Inflation+)")
    quad_3_prob = Column(Float, nullable=True, comment="Probability of Quad 3 (Growth-, Inflation+)")
    quad_4_prob = Column(Float, nullable=True, comment="Probability of Quad 4 (Growth-, Inflation-)")
    grid_regime = Column(String(64), nullable=True, comment="42 Macro Grid Regime label")
    grid_scores_json = Column(Text, nullable=True, comment="JSON string of Dr. Mo 70-factor Grid scores")
    prometheus_similarity_json = Column(Text, nullable=True, comment="JSON string of Prometheus historical match")
    net_liquidity_usd_bn = Column(Float, nullable=True, comment="Fed Net Liquidity in USD Billions (WALCL - WTREGEN - RRPONTSYD)")
    global_liquidity_usd_tn = Column(Float, nullable=True, comment="Global M2 / Central Bank Liquidity in USD Trillions")
    debt_to_liquidity_pct = Column(Float, nullable=True, comment="US Debt to Net Liquidity percentage")
    kiss_weights_json = Column(Text, nullable=True, comment="JSON string of optimal KISS portfolio allocations")

    @property
    def current_quad(self) -> str:
        if self.us_monthly_quad:
            return self.us_monthly_quad.replace("QUAD_", "")
        return "2"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "date": self.date.isoformat() if self.date else None,
            "us_monthly_quad": self.us_monthly_quad,
            "us_quarterly_quad": self.us_quarterly_quad,
            "quad_1_prob": self.quad_1_prob,
            "quad_2_prob": self.quad_2_prob,
            "quad_3_prob": self.quad_3_prob,
            "quad_4_prob": self.quad_4_prob,
            "grid_regime": self.grid_regime,
            "grid_scores_json": self.grid_scores_json,
            "prometheus_similarity_json": self.prometheus_similarity_json,
            "net_liquidity_usd_bn": self.net_liquidity_usd_bn,
            "global_liquidity_usd_tn": self.global_liquidity_usd_tn,
            "debt_to_liquidity_pct": self.debt_to_liquidity_pct,
            "kiss_weights_json": self.kiss_weights_json,
        }


class IntelligenceDelta(Base):
    """Extracted synthesis from expert podcasts, research reports, and interviews."""
    __tablename__ = "intelligence_deltas"

    id = Column(String(64), primary_key=True, nullable=False)
    timestamp_utc = Column(DateTime, default=utc_now, nullable=False, index=True)
    framework_author = Column(String(128), nullable=False, index=True)  # Hedgeye, 42 Macro, Prometheus, etc.
    source_type = Column(String(64), nullable=False)                    # PODCAST, RESEARCH_NOTE, INTERVIEW
    source_title = Column(String(256), nullable=False)
    source_url = Column(String(512), nullable=True)
    published_at = Column(DateTime, nullable=True)
    summary_markdown = Column(Text, nullable=False)
    extracted_json = Column(Text, nullable=True)                         # Machine-parsed assertions and macro calls
    affected_tickers = Column(Text, nullable=True)                       # Comma-separated or JSON list of tickers

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "timestamp_utc": self.timestamp_utc.isoformat() if self.timestamp_utc else None,
            "framework_author": self.framework_author,
            "source_type": self.source_type,
            "source_title": self.source_title,
            "source_url": self.source_url,
            "published_at": self.published_at.isoformat() if self.published_at else None,
            "summary_markdown": self.summary_markdown,
            "extracted_json": self.extracted_json,
            "affected_tickers": self.affected_tickers,
        }


class GicsIndustry(Base):
    """Stores the official GICS 4-level taxonomy (11 Sectors, 25 Industry Groups, 74/77 Industries)."""
    __tablename__ = "gics_industries"

    industry_code = Column(String(16), primary_key=True, index=True) # e.g. "453010", "601010"
    sector_name = Column(String(64), nullable=False, index=True)     # e.g. "Information Technology"
    industry_group_name = Column(String(64), nullable=False)        # e.g. "Semiconductors & Semiconductor Equipment"
    industry_name = Column(String(64), nullable=False, index=True)   # e.g. "Semiconductors"
    benchmark_etf = Column(String(16), nullable=True)               # e.g. "XLK", "XLRE", "XLE"
    sic_prefixes = Column(String(128), nullable=True)               # e.g. "6798" for REITs, "3674" for Semis

    def to_dict(self) -> Dict[str, Any]:
        return {
            "industry_code": self.industry_code,
            "sector": self.sector_name,
            "industry_group": self.industry_group_name,
            "industry": self.industry_name,
            "benchmark_etf": self.benchmark_etf,
        }


class StockFundamentalsCache(Base):
    """Cached single-stock fundamental & solvency snapshot."""
    __tablename__ = "stock_fundamentals_cache"

    ticker = Column(String(32), primary_key=True, index=True)
    gics_industry = Column(String(128), nullable=False, index=True)
    company_name = Column(String(256), nullable=True)
    price = Column(Float, nullable=True)
    market_cap_bn = Column(Float, nullable=True)
    enterprise_value_bn = Column(Float, nullable=True)
    pe_ratio = Column(Float, nullable=True)
    ev_ebitda = Column(Float, nullable=True)
    fcf_yield_pct = Column(Float, nullable=True)
    cash_m = Column(Float, nullable=True)
    debt_m = Column(Float, nullable=True)
    net_cash_m = Column(Float, nullable=True)
    net_debt_to_ebitda = Column(Float, nullable=True)
    interest_coverage_x = Column(Float, nullable=True)
    rev_growth_yoy_pct = Column(Float, nullable=True)
    gross_margin_pct = Column(Float, nullable=True)
    operating_margin_pct = Column(Float, nullable=True)
    roe_pct = Column(Float, nullable=True)
    roic_pct = Column(Float, nullable=True)
    beta = Column(Float, nullable=True)
    raw_payload_json = Column(Text, nullable=True)
    updated_at = Column(BigInteger, nullable=False, index=True)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ticker": self.ticker,
            "gics_industry": self.gics_industry,
            "company_name": self.company_name,
            "price": self.price,
            "market_cap_bn": self.market_cap_bn,
            "enterprise_value_bn": self.enterprise_value_bn,
            "pe_ratio": self.pe_ratio,
            "ev_ebitda": self.ev_ebitda,
            "fcf_yield_pct": self.fcf_yield_pct,
            "cash_m": self.cash_m,
            "debt_m": self.debt_m,
            "net_cash_m": self.net_cash_m,
            "net_debt_to_ebitda": self.net_debt_to_ebitda,
            "interest_coverage_x": self.interest_coverage_x,
            "rev_growth_yoy_pct": self.rev_growth_yoy_pct,
            "gross_margin_pct": self.gross_margin_pct,
            "operating_margin_pct": self.operating_margin_pct,
            "roe_pct": self.roe_pct,
            "roic_pct": self.roic_pct,
            "beta": self.beta,
            "updated_at": self.updated_at,
        }


class IndustryPeerScorecardCache(Base):
    """Cached 77 GICS industry peer valuation scorecard."""
    __tablename__ = "industry_peer_scorecard_cache"

    gics_industry = Column(String(128), primary_key=True, index=True)
    peer_tickers_json = Column(Text, nullable=False)
    scorecard_payload_json = Column(Text, nullable=False)
    updated_at = Column(BigInteger, nullable=False, index=True)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "gics_industry": self.gics_industry,
            "peer_tickers_json": self.peer_tickers_json,
            "scorecard_payload_json": self.scorecard_payload_json,
            "updated_at": self.updated_at,
        }


class Stock12QWalkCache(Base):
    """Cached 12-quarter historical financial walk."""
    __tablename__ = "stock_12q_walk_cache"

    ticker = Column(String(32), primary_key=True, index=True)
    quarters_payload_json = Column(Text, nullable=False)
    updated_at = Column(BigInteger, nullable=False, index=True)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ticker": self.ticker,
            "quarters_payload_json": self.quarters_payload_json,
            "updated_at": self.updated_at,
        }


class StockDailyNewsCache(Base):
    """Cached daily news intelligence and price impact per ticker and date (OPT-2)."""
    __tablename__ = "stock_daily_news_cache"

    ticker = Column(String(32), nullable=False, index=True)
    date = Column(Date, nullable=False, index=True)
    day_name = Column(String(16), nullable=True)
    price_action_json = Column(Text, nullable=True)
    bullet_points_json = Column(Text, nullable=True)
    tags_json = Column(Text, nullable=True)
    catalyst_type = Column(String(32), nullable=True)
    sentiment = Column(String(16), nullable=True)
    articles_count = Column(Integer, nullable=True, default=0)
    source = Column(String(64), nullable=True)
    updated_at = Column(BigInteger, nullable=False, index=True)

    __table_args__ = (
        PrimaryKeyConstraint("ticker", "date", name="pk_stock_daily_news"),
        Index("idx_stock_daily_news_lookup", "ticker", "date"),
    )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ticker": self.ticker,
            "date": self.date.isoformat() if self.date else None,
            "day_name": self.day_name,
            "price_action_json": self.price_action_json,
            "bullet_points_json": self.bullet_points_json,
            "tags_json": self.tags_json,
            "catalyst_type": self.catalyst_type,
            "sentiment": self.sentiment,
            "articles_count": self.articles_count,
            "source": self.source,
            "updated_at": self.updated_at,
        }


class SecCompanyMetadata(Base):
    """Cached SEC EDGAR company metadata, CIK, SIC, and official entity names (OPT-3)."""
    __tablename__ = "sec_company_metadata"

    ticker = Column(String(32), primary_key=True, index=True)
    cik10 = Column(String(10), nullable=False, index=True)
    entity_name = Column(String(256), nullable=True)
    sic_code = Column(String(16), nullable=True)
    sic_description = Column(String(256), nullable=True)
    gics_sector = Column(String(128), nullable=True)
    gics_industry = Column(String(128), nullable=True)
    updated_at = Column(BigInteger, nullable=False, index=True)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ticker": self.ticker,
            "cik10": self.cik10,
            "entity_name": self.entity_name,
            "sic_code": self.sic_code,
            "sic_description": self.sic_description,
            "gics_sector": self.gics_sector,
            "gics_industry": self.gics_industry,
            "updated_at": self.updated_at,
        }


class ReversalSignal(Base):
    """Daily quantitative idiosyncratic reversal candidates and trade tickets."""
    __tablename__ = "reversal_signals"

    id = Column(Integer, primary_key=True, autoincrement=True)
    scan_date = Column(Date, nullable=False, index=True)
    ticker = Column(String(32), nullable=False, index=True)
    name = Column(String(128), nullable=True)
    sector = Column(String(64), nullable=True)
    sector_etf = Column(String(16), nullable=True)
    current_price = Column(Float, nullable=False)
    residual_shock_sigma = Column(Float, nullable=False)
    ibs = Column(Float, nullable=False)
    rvol_20d = Column(Float, nullable=False)
    shock_score = Column(Float, nullable=True)
    entry_limit = Column(Float, nullable=False)
    stop_loss = Column(Float, nullable=False)
    target_exit = Column(Float, nullable=False)
    target_exit_date = Column(String(32), nullable=True)
    macro_regime = Column(String(64), nullable=True)
    throttle_pct = Column(Float, nullable=True)
    thesis = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utc_now)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "scan_date": self.scan_date.isoformat() if self.scan_date else None,
            "ticker": self.ticker,
            "name": self.name,
            "sector": self.sector,
            "sector_etf": self.sector_etf,
            "current_price": self.current_price,
            "residual_shock_sigma": self.residual_shock_sigma,
            "ibs": self.ibs,
            "rvol_20d": self.rvol_20d,
            "shock_score": self.shock_score,
            "entry_limit": self.entry_limit,
            "stop_loss": self.stop_loss,
            "target_exit": self.target_exit,
            "target_exit_date": self.target_exit_date,
            "macro_regime": self.macro_regime,
            "throttle_pct": self.throttle_pct,
            "thesis": self.thesis,
        }


class BuybackQuarterlyAggregate(Base):
    """Stores country and GICS sector quarterly share buyback aggregates and macro ratios."""
    __tablename__ = "buyback_quarterly_aggregates"

    id = Column(String(128), primary_key=True)  # e.g. "USA:ALL:2026-Q3" or "USA:Information Technology:2026-Q3"
    country_iso3 = Column(String(8), index=True, nullable=False)  # USA, JPN, GBR, EUR, AUS, CAN
    gics_sector = Column(String(64), index=True, nullable=False)  # "ALL" or one of 11 GICS sectors
    calendar_quarter = Column(String(16), index=True, nullable=False)  # "2026-Q3"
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
    source = Column(String(64), default="EDGAR_XBRL")
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        Index("idx_buyback_agg_country_sector_q", "country_iso3", "gics_sector", "calendar_quarter"),
    )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "country_iso3": self.country_iso3,
            "gics_sector": self.gics_sector,
            "calendar_quarter": self.calendar_quarter,
            "period_end": self.period_end.isoformat() if self.period_end else None,
            "gross_buybacks_usd_bn": self.gross_buybacks_usd_bn,
            "net_buybacks_usd_bn": self.net_buybacks_usd_bn,
            "ttm_buybacks_usd_bn": self.ttm_buybacks_usd_bn,
            "yoy_roc_pct": self.yoy_roc_pct,
            "qoq_roc_pct": self.qoq_roc_pct,
            "ttm_yoy_roc_pct": self.ttm_yoy_roc_pct,
            "pct_of_spy_cap": self.pct_of_spy_cap,
            "pct_of_country_gdp": self.pct_of_country_gdp,
            "constituent_count": self.constituent_count,
            "source": self.source,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class BuybackBenchmarkQuarter(Base):
    """Stores quarterly equity index benchmarks, US 10Y yields, and SPY market cap denominators."""
    __tablename__ = "buyback_benchmark_quarters"

    calendar_quarter = Column(String(16), primary_key=True)  # "2026-Q3"
    period_end = Column(Date, index=True, nullable=False)
    spy_close = Column(Float, nullable=True)
    ndq_close = Column(Float, nullable=True)       # QQQ quarter-end close
    us10y_yield = Column(Float, nullable=True)     # ^TNX / FRED DGS10 (%)
    spy_market_cap_usd_bn = Column(Float, nullable=True)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "calendar_quarter": self.calendar_quarter,
            "period_end": self.period_end.isoformat() if self.period_end else None,
            "spy_close": self.spy_close,
            "ndq_close": self.ndq_close,
            "us10y_yield": self.us10y_yield,
            "spy_market_cap_usd_bn": self.spy_market_cap_usd_bn,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class BuybackCompanyQuarter(Base):
    """Granular company-level quarterly buybacks for incremental history caching and matched ROC."""
    __tablename__ = "buyback_company_quarters"

    country_iso3 = Column(String(8), nullable=False, index=True)
    entity_key = Column(String(32), nullable=False, index=True)
    calendar_quarter = Column(String(16), nullable=False, index=True)
    cik10 = Column(String(10), nullable=True, index=True)
    gics_sector = Column(String(64), nullable=False, default="ALL", index=True)
    period_end = Column(Date, nullable=False)
    gross_buybacks_usd_bn = Column(Float, nullable=False, default=0.0)
    issuance_usd_bn = Column(Float, nullable=True)
    net_buybacks_usd_bn = Column(Float, nullable=True)
    is_annual_allocated = Column(Integer, default=0)
    filed_date = Column(String(16), nullable=True)
    source = Column(String(64), default="EDGAR_XBRL")
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        PrimaryKeyConstraint("country_iso3", "entity_key", "calendar_quarter", name="pk_buyback_company_q"),
        Index("idx_buyback_co_lookup", "country_iso3", "gics_sector", "calendar_quarter"),
    )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "country_iso3": self.country_iso3,
            "entity_key": self.entity_key,
            "calendar_quarter": self.calendar_quarter,
            "cik10": self.cik10,
            "gics_sector": self.gics_sector,
            "period_end": self.period_end.isoformat() if self.period_end else None,
            "gross_buybacks_usd_bn": self.gross_buybacks_usd_bn,
            "issuance_usd_bn": self.issuance_usd_bn,
            "net_buybacks_usd_bn": self.net_buybacks_usd_bn,
            "is_annual_allocated": self.is_annual_allocated,
            "filed_date": self.filed_date,
            "source": self.source,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class BuybackSyncState(Base):
    """Per-company incremental sync state for SEC EDGAR XBRL & global buybacks ingestion."""
    __tablename__ = "buyback_sync_state"

    entity_key = Column(String(48), primary_key=True)  # e.g. "USA:AAPL" or "JPN:6758.T"
    country_iso3 = Column(String(8), nullable=False, index=True)
    ticker = Column(String(32), nullable=False)
    cik10 = Column(String(10), nullable=True)
    gics_sector = Column(String(64), nullable=False, default="ALL")
    latest_period_end = Column(Date, nullable=True)
    latest_filed_date = Column(String(16), nullable=True)
    quarters_found = Column(Integer, default=0)
    last_synced_at = Column(DateTime, default=utc_now, index=True)
    source = Column(String(64), default="EDGAR_XBRL")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "entity_key": self.entity_key,
            "country_iso3": self.country_iso3,
            "ticker": self.ticker,
            "cik10": self.cik10,
            "gics_sector": self.gics_sector,
            "latest_period_end": self.latest_period_end.isoformat() if self.latest_period_end else None,
            "latest_filed_date": self.latest_filed_date,
            "quarters_found": self.quarters_found,
            "last_synced_at": self.last_synced_at.isoformat() if self.last_synced_at else None,
            "source": self.source,
        }


class VPRadarSnapshot(Base):
    """Variant Perception (VP) macro regime, liquidity, LPPL bubble/crash, DTW & capital cycle snapshots."""
    __tablename__ = "vp_radar_snapshots"

    id = Column(String(32), primary_key=True)  # "LATEST" or "YYYY-MM-DD"
    as_of_date = Column(Date, index=True, nullable=False)
    macro_risk_score = Column(Float, nullable=False)       # 0-100
    macro_risk_regime = Column(String(32), nullable=False) # "RISK_ON" | "NEUTRAL" | "RISK_OFF"
    lei_growth_diffusion = Column(Float, nullable=False)   # 0-100%
    lei_inflation_diffusion = Column(Float, nullable=False)# 0-100%
    excess_liquidity_z = Column(Float, nullable=False)
    bcfi_easing_pct = Column(Float, nullable=False)        # 0-100% G20 central banks easing
    mehrling_multiplier = Column(Float, nullable=False)    # Monetary margin of safety Z-score
    breadth_divergence_z = Column(Float, nullable=False)   # RSP/SPY & A/D divergence
    vp_thrust_z = Column(Float, nullable=False)            # Notional up/down volume thrust
    vp_autocorrelation = Column(Float, nullable=False)     # 5D rolling corr(1W_ret, 1Y_ret)
    payload_json = Column(Text, nullable=False)            # Full dynamic JSON (LPPL, DTW, Sectors, Crowd)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    def to_dict(self) -> Dict[str, Any]:
        import json as _json
        payload = {}
        try:
            payload = _json.loads(self.payload_json) if self.payload_json else {}
        except Exception:
            payload = {}
        return {
            "id": self.id,
            "as_of_date": self.as_of_date.isoformat() if self.as_of_date else None,
            "macro_risk_score": self.macro_risk_score,
            "macro_risk_regime": self.macro_risk_regime,
            "lei_growth_diffusion": self.lei_growth_diffusion,
            "lei_inflation_diffusion": self.lei_inflation_diffusion,
            "excess_liquidity_z": self.excess_liquidity_z,
            "bcfi_easing_pct": self.bcfi_easing_pct,
            "mehrling_multiplier": self.mehrling_multiplier,
            "breadth_divergence_z": self.breadth_divergence_z,
            "vp_thrust_z": self.vp_thrust_z,
            "vp_autocorrelation": self.vp_autocorrelation,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "payload": payload,
        }


class OptionsVolHistory(Base):
    """Slow-moving daily macro-volatility & leveraged-ETF sentiment history (5+ years, updated 1x/day)."""
    __tablename__ = "options_vol_history"

    trade_date = Column(Date, primary_key=True)
    spy_close = Column(Float, nullable=True)
    spy_rv_21d = Column(Float, nullable=True)          # 21-day annualized realized vol (%)
    vix = Column(Float, nullable=True)                 # ^VIX (30d)
    vix9d = Column(Float, nullable=True)               # ^VIX9D (9d)
    vix3m = Column(Float, nullable=True)               # ^VIX3M (93d)
    vix6m = Column(Float, nullable=True)               # ^VIX6M (180d)
    cboe_skew = Column(Float, nullable=True)           # ^SKEW
    cor1m = Column(Float, nullable=True)               # ^COR1M (1M Implied Correlation)
    vrp_spread = Column(Float, nullable=True)          # vix - spy_rv_21d
    vrp_z_252d = Column(Float, nullable=True)          # Rolling 252d Z-score (strictly dynamic)
    term_slope_30_93 = Column(Float, nullable=True)    # vix / vix3m (>1.0 = backwardation)
    inverse_etf_vol_ratio = Column(Float, nullable=True)  # (SQQQ+SOXS+SPXS) / Total Leveraged Vol (%)
    move_index = Column(Float, nullable=True)          # ^MOVE bond-vol co-signer from yfinance
    rf_rate_3m = Column(Float, nullable=True)          # FRED DGS3MO 3-month Treasury yield (%)
    updated_at = Column(DateTime, default=utc_now)


class OptionsDailyReplayLedger(Base):
    """Historical & daily rolling ledger of OHLCV, OPEX calendar, dealer plumbing, predictive state & postmortem."""
    __tablename__ = "options_daily_replay_ledger"

    ticker = Column(String(32), nullable=False, index=True)
    trade_date = Column(Date, nullable=False, index=True)

    # Price & Real-Money Cash Volume
    open = Column(Float, nullable=True)
    high = Column(Float, nullable=True)
    low = Column(Float, nullable=True)
    close = Column(Float, nullable=True)
    daily_return_pct = Column(Float, nullable=True)
    share_volume = Column(BigInteger, nullable=True)
    cash_volume_usd_m = Column(Float, nullable=True)
    adv_20d_usd_m = Column(Float, nullable=True)
    vol_vs_adv_pct = Column(Float, nullable=True)
    vol_regime_label = Column(String(16), nullable=True)  # Weak | Usual | Strong

    # OPEX Calendar
    is_monthly_opex = Column(Boolean, default=False)
    is_quarterly_opex = Column(Boolean, default=False)
    is_post_opex_unpin = Column(Boolean, default=False)
    days_to_opex = Column(Integer, nullable=True)

    # Dealer Plumbing (MarketData.app EOD or yfinance EOD)
    chain_source = Column(String(32), default="NONE")  # MARKETDATA_HIST | YFINANCE_EOD | NONE
    net_gex_m = Column(Float, nullable=True)
    gex_adv_pct = Column(Float, nullable=True)
    gex_strength = Column(String(16), nullable=True)
    oi_call_wall = Column(Float, nullable=True)
    oi_put_wall = Column(Float, nullable=True)
    gamma_flip = Column(Float, nullable=True)
    vgex_call_wall = Column(Float, nullable=True)
    vgex_put_wall = Column(Float, nullable=True)
    oi_vs_vgex_status = Column(String(40), nullable=True)
    net_vanna_m = Column(Float, nullable=True)
    vanna_adv_pct = Column(Float, nullable=True)
    vanna_strength = Column(String(16), nullable=True)
    net_charm_m = Column(Float, nullable=True)
    charm_adv_pct = Column(Float, nullable=True)
    charm_strength = Column(String(16), nullable=True)
    zero_dte_vol_share = Column(Float, nullable=True)
    pc_vol_ratio = Column(Float, nullable=True)
    put_call_oi_ratio = Column(Float, nullable=True)
    atm_iv_30d = Column(Float, nullable=True)
    skew_25d_30d = Column(Float, nullable=True)
    skew_25d_90d = Column(Float, nullable=True)
    bl_opex_mode = Column(Float, nullable=True)
    bl_range_1s_low = Column(Float, nullable=True)
    bl_range_1s_high = Column(Float, nullable=True)
    bl_tail_down_5pct = Column(Float, nullable=True)
    bl_tail_up_5pct = Column(Float, nullable=True)

    # Synthesized Daily Predictive State
    scenario_code = Column(Integer, nullable=True)  # 1-8
    scenario_label = Column(String(64), nullable=True)
    dominant_driver = Column(String(64), nullable=True)
    predictive_bias = Column(String(32), nullable=True)  # BULLISH | BEARISH | PIN_RANGE | VOL_EXPANSION
    structure_tags_json = Column(Text, nullable=True)

    # Deterministic Hindsight Postmortem
    fwd_1d_return_pct = Column(Float, nullable=True)
    fwd_5d_return_pct = Column(Float, nullable=True)
    fwd_5d_max_dd_pct = Column(Float, nullable=True)
    fwd_5d_rv = Column(Float, nullable=True)
    is_high_impact_day = Column(Boolean, default=False)
    prev_day_verdict = Column(String(24), nullable=True)  # CONFIRMED | OVERRIDDEN | WHIPSAW | NEUTRAL
    prev_day_postmortem = Column(Text, nullable=True)
    fwd_5d_postmortem = Column(Text, nullable=True)

    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        PrimaryKeyConstraint("ticker", "trade_date", name="pk_options_daily_replay_ledger"),
        Index("idx_options_replay_ticker_date", "ticker", "trade_date"),
    )

    def to_dict(self) -> Dict[str, Any]:
        import json as _json
        tags = []
        if self.structure_tags_json:
            try:
                tags = _json.loads(self.structure_tags_json)
            except Exception:
                tags = []
        return {
            "ticker": self.ticker,
            "date": self.trade_date.isoformat() if self.trade_date else None,
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "close": self.close,
            "daily_return_pct": self.daily_return_pct,
            "share_volume": self.share_volume,
            "cash_volume_usd_m": self.cash_volume_usd_m,
            "adv_20d_usd_m": self.adv_20d_usd_m,
            "vol_vs_adv_pct": self.vol_vs_adv_pct,
            "vol_regime_label": self.vol_regime_label,
            "is_monthly_opex": bool(self.is_monthly_opex),
            "is_quarterly_opex": bool(self.is_quarterly_opex),
            "is_post_opex_unpin": bool(self.is_post_opex_unpin),
            "days_to_opex": self.days_to_opex,
            "chain_source": self.chain_source or "NONE",
            "net_gex_m": self.net_gex_m,
            "gex_adv_pct": self.gex_adv_pct,
            "gex_strength": self.gex_strength,
            "oi_call_wall": self.oi_call_wall,
            "oi_put_wall": self.oi_put_wall,
            "gamma_flip": self.gamma_flip,
            "vgex_call_wall": self.vgex_call_wall,
            "vgex_put_wall": self.vgex_put_wall,
            "oi_vs_vgex_status": self.oi_vs_vgex_status,
            "net_vanna_m": self.net_vanna_m,
            "vanna_adv_pct": self.vanna_adv_pct,
            "vanna_strength": self.vanna_strength,
            "net_charm_m": self.net_charm_m,
            "charm_adv_pct": self.charm_adv_pct,
            "charm_strength": self.charm_strength,
            "zero_dte_vol_share": self.zero_dte_vol_share,
            "pc_vol_ratio": self.pc_vol_ratio,
            "put_call_oi_ratio": self.put_call_oi_ratio,
            "atm_iv_30d": self.atm_iv_30d,
            "skew_25d_30d": self.skew_25d_30d,
            "skew_25d_90d": self.skew_25d_90d,
            "bl_opex_mode": self.bl_opex_mode,
            "bl_range_1s_low": self.bl_range_1s_low,
            "bl_range_1s_high": self.bl_range_1s_high,
            "bl_tail_down_5pct": self.bl_tail_down_5pct,
            "bl_tail_up_5pct": self.bl_tail_up_5pct,
            "scenario_code": self.scenario_code,
            "scenario_label": self.scenario_label,
            "dominant_driver": self.dominant_driver,
            "predictive_bias": self.predictive_bias,
            "structure_tags": tags,
            "fwd_1d_return_pct": self.fwd_1d_return_pct,
            "fwd_5d_return_pct": self.fwd_5d_return_pct,
            "fwd_5d_max_dd_pct": self.fwd_5d_max_dd_pct,
            "fwd_5d_rv": self.fwd_5d_rv,
            "is_high_impact_day": bool(self.is_high_impact_day),
            "prev_day_verdict": self.prev_day_verdict,
            "prev_day_postmortem": self.prev_day_postmortem,
            "fwd_5d_postmortem": self.fwd_5d_postmortem,
        }


class OptionsStrikeDailyArchive(Base):
    """Zlib-compressed +-10% strike ladder per ticker:YYYY-MM-DD for <15ms historical drilldown."""
    __tablename__ = "options_strike_daily_archive"

    id = Column(String(64), primary_key=True)  # "{TICKER}:{YYYY-MM-DD}"
    ticker = Column(String(32), index=True, nullable=False)
    trade_date = Column(Date, index=True, nullable=False)
    spot_price = Column(Float, nullable=True)
    chain_source = Column(String(32), default="MARKETDATA_HIST")
    compressed_ladder_zlib = Column(LargeBinary, nullable=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)


class OptionsSkewHistory(Base):
    """Daily end-of-day snapshot of true 25-delta IV skew & ATM IV per ticker for dynamic percentile ranks."""
    __tablename__ = "options_skew_history"

    id = Column(String(64), primary_key=True)          # "{TICKER}:{YYYY-MM-DD}"
    ticker = Column(String(32), index=True, nullable=False)
    trade_date = Column(Date, index=True, nullable=False)
    atm_iv_30d = Column(Float, nullable=True)
    atm_iv_90d = Column(Float, nullable=True)
    skew_25d_30d = Column(Float, nullable=True)        # IV(25d Put) - IV(25d Call) near 30 DTE
    skew_25d_90d = Column(Float, nullable=True)        # IV(25d Put) - IV(25d Call) near 90 DTE
    updated_at = Column(DateTime, default=utc_now)


class OptionsDualClockCache(Base):
    """Per-ticker fast-read cache for Clock 1 & Clock 2 JSON (15-min TTL in market hours, off-hours persistent)."""
    __tablename__ = "options_dual_clock_cache"

    ticker = Column(String(32), primary_key=True)
    as_of_utc = Column(DateTime, nullable=False)
    next_monthly_opex = Column(Date, nullable=True)
    spot_price = Column(Float, nullable=False)
    clock1_json = Column(Text, nullable=False)         # GEX, vGEX, Vanna, Charm, Walls, BL-Density
    clock2_json = Column(Text, nullable=False)         # 4w Stress Regime + 13w-16w Peak-VRP Bands
    source_status = Column(String(32), default="LIVE") # "LIVE" | "CACHED_STALE"


class EarningsConsensusSnapshot(Base):
    """Append-only daily point-in-time FY1/FY2 EPS & FY1 Revenue consensus snapshot (FactorWatch)."""
    __tablename__ = "earnings_consensus_snapshots"

    id = Column(String(64), primary_key=True)  # "{TICKER}:{YYYY-MM-DD}"
    as_of_date = Column(Date, nullable=False, index=True)
    ticker = Column(String(32), nullable=False, index=True)
    sector = Column(String(64), nullable=False, index=True)
    fy1_eps = Column(Float, nullable=True)
    fy2_eps = Column(Float, nullable=True)
    fy1_rev = Column(Float, nullable=True)
    analyst_count = Column(Integer, nullable=True)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        Index("idx_earnings_consensus_date_tk", "as_of_date", "ticker"),
    )


class SignalLedger(Base):
    """Append-only live Signal & Realized Outcome Ledger (Phase 4 Step B1)."""
    __tablename__ = "signal_ledger"

    id = Column(Integer, primary_key=True, autoincrement=True)
    created_at_utc = Column(DateTime(timezone=True), index=True, nullable=False, default=utc_now)
    signal_date = Column(String(10), index=True, nullable=False)  # YYYY-MM-DD
    engine_source = Column(String(64), index=True, nullable=False)  # CTA_TREND_CARRY | GAP_RADAR | COT_UNWIND | REVISIONS | VRP
    ticker = Column(String(24), index=True, nullable=False)
    direction = Column(String(16), nullable=False)  # LONG | SHORT | SHORT_VOL
    ibkr_structure = Column(String(128), nullable=True)
    entry_price = Column(Float, nullable=False)
    stop_price = Column(Float, nullable=True)
    risk_budget_pct = Column(Float, default=1.0)
    regime_at_entry = Column(String(64), nullable=True)
    circuit_breaker_at_entry = Column(String(16), nullable=True)
    # Append-only realized forward outcomes (filled once T+N trading days settle)
    fwd_5d_pct = Column(Float, nullable=True)
    fwd_20d_pct = Column(Float, nullable=True)
    fwd_60d_pct = Column(Float, nullable=True)
    outcome_status = Column(String(24), default="OPEN")  # OPEN | PARTIAL | CLOSED_60D


class EtfDailyFlow(Base):
    """Append-only daily institutional ETF flows, NAV/premium, and leveraged EOD rebalance (Phase 5A)."""
    __tablename__ = "etf_daily_flows"

    id = Column(Integer, primary_key=True, autoincrement=True)
    trade_date = Column(Date, nullable=False, index=True)
    etf_ticker = Column(String(16), nullable=False, index=True)
    sleeve = Column(String(24), nullable=False)
    leverage_factor = Column(Float, nullable=False, default=1.0)
    close_price = Column(Float, nullable=False)
    nav_price = Column(Float, nullable=True)
    premium_discount_pct = Column(Float, nullable=True)
    shares_outstanding = Column(Float, nullable=True)
    aum_usd = Column(Float, nullable=True)
    net_flow_usd = Column(Float, nullable=True)
    eod_rebalance_usd = Column(Float, nullable=False, default=0.0)
    split_anomaly_flag = Column(Boolean, nullable=False, default=False)
    source_provider = Column(String(32), nullable=False, default="YFINANCE")
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("etf_ticker", "trade_date", name="uq_etf_daily_flows_ticker_date"),
        Index("idx_etf_daily_flows_lookup", "etf_ticker", "trade_date"),
    )


class EtfConstituentWeight(Base):
    """Append-only weekly institutional ETF constituent weight snapshots (Phase 5A)."""
    __tablename__ = "etf_constituent_weights"

    id = Column(Integer, primary_key=True, autoincrement=True)
    as_of_date = Column(Date, nullable=False, index=True)
    etf_ticker = Column(String(16), nullable=False, index=True)
    stock_ticker = Column(String(16), nullable=False, index=True)
    weight_pct = Column(Float, nullable=False)
    shares_held = Column(Float, nullable=True)
    market_value_usd = Column(Float, nullable=True)
    source_provider = Column(String(32), nullable=False)

    __table_args__ = (
        UniqueConstraint("etf_ticker", "stock_ticker", "as_of_date", name="uq_etf_constituent_weights_key"),
        Index("idx_etf_constituent_weights_lookup", "etf_ticker", "as_of_date"),
    )


class CapitalFlowSnapshot(Base):
    """Daily ZLIB-compressed Capital Flows, Rotation Regime & PFE Super-Node snapshot (Phase 5A)."""
    __tablename__ = "capital_flow_snapshots"

    id = Column(Integer, primary_key=True, autoincrement=True)
    as_of_date = Column(Date, nullable=False, unique=True, index=True)
    rotation_regime = Column(String(32), nullable=False, default="TRANSITION_MIXED")
    growth_flow_z_5d = Column(Float, nullable=True)
    cyclical_flow_z_5d = Column(Float, nullable=True)
    safety_flow_z_5d = Column(Float, nullable=True)
    thematic_vs_core_div_z = Column(Float, nullable=True)
    leveraged_eod_rebalance_bn = Column(Float, nullable=False, default=0.0)
    bear_bull_flow_ratio = Column(Float, nullable=True)
    payload_zlib = Column(LargeBinary, nullable=False)
    semantic_hash = Column(String(64), nullable=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)


class EtfUniverseRegistry(Base):
    """Slow/structural DB-backed institutional ETF universe registry (Phase 5C-1)."""
    __tablename__ = "etf_universe_registry"

    etf_ticker = Column(String(16), primary_key=True)
    name = Column(String(128), nullable=False)
    issuer = Column(String(32), nullable=False)
    sleeve = Column(String(24), nullable=False, index=True)
    eisman_group = Column(String(16), nullable=True)
    leverage_factor = Column(Float, nullable=False, default=1.0)
    is_pairing_etf = Column(Boolean, nullable=False, default=False)
    pair_counterpart_ticker = Column(String(16), nullable=True)
    primary_gics_sector = Column(String(64), nullable=True, index=True)
    issuer_product_id = Column(String(32), nullable=True)
    issuer_slug = Column(String(96), nullable=True)
    has_equity_holdings = Column(Boolean, nullable=False, default=True)
    is_active = Column(Boolean, nullable=False, default=True)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)


class EtfOptionsPairingHistory(Base):
    """Append-only daily ETF Options x Flow pairing history (Phase 5C-1)."""
    __tablename__ = "etf_options_pairing_history"

    id = Column(Integer, primary_key=True, autoincrement=True)
    as_of_date = Column(Date, nullable=False, index=True)
    etf_ticker = Column(String(16), nullable=False, index=True)
    sleeve = Column(String(24), nullable=False)
    flow_z_5d = Column(Float, nullable=True)
    flow_z_20d = Column(Float, nullable=True)
    iv_30d = Column(Float, nullable=True)
    iv_pctile_252d = Column(Float, nullable=True)
    skew_25d = Column(Float, nullable=True)
    call_put_oi_ratio = Column(Float, nullable=True)
    pairing_label = Column(String(32), nullable=False)
    conviction_score = Column(Float, nullable=True)
    semantic_hash = Column(String(64), nullable=True)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("etf_ticker", "as_of_date", name="uq_etf_options_pairing_hist_key"),
        Index("idx_etf_options_pairing_hist_lookup", "etf_ticker", "as_of_date"),
    )


class RotationTransitionLedger(Base):
    """Append-only daily forward rotation prediction & tripwire ledger (Phase 5C-1)."""
    __tablename__ = "rotation_transition_ledger"

    id = Column(Integer, primary_key=True, autoincrement=True)
    as_of_date = Column(Date, nullable=False, unique=True, index=True)
    active_regime = Column(String(32), nullable=False)
    convergence_status = Column(String(24), nullable=False)
    tactical_next_regime = Column(String(32), nullable=False)
    structural_next_regime = Column(String(32), nullable=False)
    primary_tripwire = Column(String(128), nullable=False)
    tripwire_distance_pct = Column(Float, nullable=True)
    payload_zlib = Column(LargeBinary, nullable=False)
    semantic_hash = Column(String(64), nullable=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)



