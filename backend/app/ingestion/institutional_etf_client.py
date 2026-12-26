"""
backend/app/ingestion/institutional_etf_client.py
=================================================
Phase 5A: Curated 78-ETF Institutional Universe, Free Multi-Provider Holdings
Pipeline & Append-Only Daily Flow / Leveraged EOD Rebalance Ingestion Client.

Policy Compliance (`historical_policy.py`):
- Zero paid APIs: SSGA XLSX, Global X CSV, VanEck XLSX, First Trust HTML, ARK CSV,
  iShares CSV, Invesco CSV, SEC EDGAR Form N-PORT XML backstop, and yfinance.
- Zero hardcoded fallback weights or fabricated flows.
- Strictly append-only persistence into `etf_daily_flows` and `etf_constituent_weights`
  (never overwrites past settled historical dates).
- Zero-dependency stdlib XLSX parser (`zipfile` + `xml.etree.ElementTree`, using
  `openpyxl` if installed) so Render deployments require no extra packages.
"""

from __future__ import annotations

import csv
import io
import logging
import re
import time
import xml.etree.ElementTree as ET
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

import httpx
import pandas as pd
import yfinance as yf
from bs4 import BeautifulSoup
from sqlalchemy import func
from sqlalchemy.orm import Session

try:
    from app.db import SessionLocal
    from app.models.db_models import EtfConstituentWeight, EtfDailyFlow, EtfUniverseRegistry
    from app.ingestion.sec_form4_client import SEC_HEADERS, _sec_get
except ImportError:
    from backend.app.db import SessionLocal
    from backend.app.models.db_models import EtfConstituentWeight, EtfDailyFlow, EtfUniverseRegistry
    from backend.app.ingestion.sec_form4_client import SEC_HEADERS, _sec_get

logger = logging.getLogger("macropulse.institutional_etf")

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,text/csv,*/*;q=0.8",
}

_REQUEST_TIMEOUT_SEC = 15.0
_WEIGHT_REFRESH_DAYS = 5

# ---------------------------------------------------------------------------
# Curated 78-ETF Institutional Universe (Crypto-Free per KISS-Lite Default)
# ---------------------------------------------------------------------------
INSTITUTIONAL_ETF_UNIVERSE: Dict[str, Dict[str, Any]] = {
    # Core Benchmarks & Breadth (7)
    "SPY": {"sleeve": "CORE_INDEX", "leverage_factor": 1.0, "provider": "SSGA", "has_equity_holdings": True},
    "IVV": {"sleeve": "CORE_INDEX", "leverage_factor": 1.0, "provider": "ISHARES", "has_equity_holdings": True},
    "VOO": {"sleeve": "CORE_INDEX", "leverage_factor": 1.0, "provider": "VANGUARD", "has_equity_holdings": True},
    "VTI": {"sleeve": "CORE_INDEX", "leverage_factor": 1.0, "provider": "VANGUARD", "has_equity_holdings": True},
    "QQQ": {"sleeve": "CORE_INDEX", "leverage_factor": 1.0, "provider": "INVESCO", "has_equity_holdings": True},
    "IWM": {"sleeve": "CORE_INDEX", "leverage_factor": 1.0, "provider": "ISHARES", "has_equity_holdings": True},
    "RSP": {"sleeve": "CORE_INDEX", "leverage_factor": 1.0, "provider": "INVESCO", "has_equity_holdings": True},
    # 11 Select Sector SPDRs (11)
    "XLK": {"sleeve": "GROWTH", "leverage_factor": 1.0, "provider": "SSGA", "has_equity_holdings": True},
    "XLC": {"sleeve": "GROWTH", "leverage_factor": 1.0, "provider": "SSGA", "has_equity_holdings": True},
    "XLY": {"sleeve": "GROWTH", "leverage_factor": 1.0, "provider": "SSGA", "has_equity_holdings": True},
    "XLF": {"sleeve": "CYCLICAL", "leverage_factor": 1.0, "provider": "SSGA", "has_equity_holdings": True},
    "XLE": {"sleeve": "CYCLICAL", "leverage_factor": 1.0, "provider": "SSGA", "has_equity_holdings": True},
    "XLI": {"sleeve": "CYCLICAL", "leverage_factor": 1.0, "provider": "SSGA", "has_equity_holdings": True},
    "XLB": {"sleeve": "CYCLICAL", "leverage_factor": 1.0, "provider": "SSGA", "has_equity_holdings": True},
    "XLRE": {"sleeve": "CYCLICAL", "leverage_factor": 1.0, "provider": "SSGA", "has_equity_holdings": True},
    "XLV": {"sleeve": "SAFETY", "leverage_factor": 1.0, "provider": "SSGA", "has_equity_holdings": True},
    "XLP": {"sleeve": "SAFETY", "leverage_factor": 1.0, "provider": "SSGA", "has_equity_holdings": True},
    "XLU": {"sleeve": "SAFETY", "leverage_factor": 1.0, "provider": "SSGA", "has_equity_holdings": True},
    # Core Style & Factor Institutional Vehicles (12)
    "IWF": {"sleeve": "GROWTH", "leverage_factor": 1.0, "provider": "ISHARES", "has_equity_holdings": True},
    "VUG": {"sleeve": "GROWTH", "leverage_factor": 1.0, "provider": "VANGUARD", "has_equity_holdings": True},
    "MTUM": {"sleeve": "GROWTH", "leverage_factor": 1.0, "provider": "ISHARES", "has_equity_holdings": True},
    "IWD": {"sleeve": "CYCLICAL", "leverage_factor": 1.0, "provider": "ISHARES", "has_equity_holdings": True},
    "VTV": {"sleeve": "CYCLICAL", "leverage_factor": 1.0, "provider": "VANGUARD", "has_equity_holdings": True},
    "VLUE": {"sleeve": "CYCLICAL", "leverage_factor": 1.0, "provider": "ISHARES", "has_equity_holdings": True},
    "SPHB": {"sleeve": "CYCLICAL", "leverage_factor": 1.0, "provider": "INVESCO", "has_equity_holdings": True},
    "MDY": {"sleeve": "CYCLICAL", "leverage_factor": 1.0, "provider": "SSGA", "has_equity_holdings": True},
    "QUAL": {"sleeve": "SAFETY", "leverage_factor": 1.0, "provider": "ISHARES", "has_equity_holdings": True},
    "USMV": {"sleeve": "SAFETY", "leverage_factor": 1.0, "provider": "ISHARES", "has_equity_holdings": True},
    "SPLV": {"sleeve": "SAFETY", "leverage_factor": 1.0, "provider": "INVESCO", "has_equity_holdings": True},
    "VIG": {"sleeve": "SAFETY", "leverage_factor": 1.0, "provider": "VANGUARD", "has_equity_holdings": True},
    # Fixed Income / Cash / Credit Plumbing Proxies (8)
    "SGOV": {"sleeve": "SAFETY", "leverage_factor": 1.0, "provider": "ISHARES", "has_equity_holdings": False},
    "SHY": {"sleeve": "SAFETY", "leverage_factor": 1.0, "provider": "ISHARES", "has_equity_holdings": False},
    "IEF": {"sleeve": "SAFETY", "leverage_factor": 1.0, "provider": "ISHARES", "has_equity_holdings": False},
    "TLT": {"sleeve": "SAFETY", "leverage_factor": 1.0, "provider": "ISHARES", "has_equity_holdings": False},
    "HYG": {"sleeve": "SAFETY", "leverage_factor": 1.0, "provider": "ISHARES", "has_equity_holdings": False},
    "LQD": {"sleeve": "SAFETY", "leverage_factor": 1.0, "provider": "ISHARES", "has_equity_holdings": False},
    "EMB": {"sleeve": "SAFETY", "leverage_factor": 1.0, "provider": "ISHARES", "has_equity_holdings": False},
    "TIP": {"sleeve": "SAFETY", "leverage_factor": 1.0, "provider": "ISHARES", "has_equity_holdings": False},
    # High-Impact Industry & Sub-Sector ETFs (10)
    "SMH": {"sleeve": "GROWTH", "leverage_factor": 1.0, "provider": "VANECK", "has_equity_holdings": True},
    "SOXX": {"sleeve": "GROWTH", "leverage_factor": 1.0, "provider": "ISHARES", "has_equity_holdings": True},
    "IGV": {"sleeve": "GROWTH", "leverage_factor": 1.0, "provider": "ISHARES", "has_equity_holdings": True},
    "XBI": {"sleeve": "GROWTH", "leverage_factor": 1.0, "provider": "SSGA", "has_equity_holdings": True},
    "ITA": {"sleeve": "CYCLICAL", "leverage_factor": 1.0, "provider": "ISHARES", "has_equity_holdings": True},
    "XHB": {"sleeve": "CYCLICAL", "leverage_factor": 1.0, "provider": "SSGA", "has_equity_holdings": True},
    "ITB": {"sleeve": "CYCLICAL", "leverage_factor": 1.0, "provider": "ISHARES", "has_equity_holdings": True},
    "KRE": {"sleeve": "CYCLICAL", "leverage_factor": 1.0, "provider": "SSGA", "has_equity_holdings": True},
    "KBE": {"sleeve": "CYCLICAL", "leverage_factor": 1.0, "provider": "SSGA", "has_equity_holdings": True},
    "XME": {"sleeve": "CYCLICAL", "leverage_factor": 1.0, "provider": "SSGA", "has_equity_holdings": True},
    # Top High-AUM Thematic ETFs (15)
    "CIBR": {"sleeve": "THEMATIC", "leverage_factor": 1.0, "provider": "FIRSTTRUST", "has_equity_holdings": True},
    "HACK": {"sleeve": "THEMATIC", "leverage_factor": 1.0, "provider": "ISSUER_DIRECT", "has_equity_holdings": True},
    "BAI": {"sleeve": "THEMATIC", "leverage_factor": 1.0, "provider": "ISHARES", "has_equity_holdings": True},
    "AIQ": {"sleeve": "THEMATIC", "leverage_factor": 1.0, "provider": "GLOBALX", "has_equity_holdings": True},
    "IGM": {"sleeve": "THEMATIC", "leverage_factor": 1.0, "provider": "ISHARES", "has_equity_holdings": True},
    "THRO": {"sleeve": "THEMATIC", "leverage_factor": 1.0, "provider": "ISHARES", "has_equity_holdings": True},
    "ARKK": {"sleeve": "THEMATIC", "leverage_factor": 1.0, "provider": "ARK", "has_equity_holdings": True},
    "PAVE": {"sleeve": "THEMATIC", "leverage_factor": 1.0, "provider": "GLOBALX", "has_equity_holdings": True},
    "GRID": {"sleeve": "THEMATIC", "leverage_factor": 1.0, "provider": "FIRSTTRUST", "has_equity_holdings": True},
    "IGF": {"sleeve": "THEMATIC", "leverage_factor": 1.0, "provider": "ISHARES", "has_equity_holdings": True},
    "GUNR": {"sleeve": "THEMATIC", "leverage_factor": 1.0, "provider": "ISSUER_DIRECT", "has_equity_holdings": True},
    "GNR": {"sleeve": "THEMATIC", "leverage_factor": 1.0, "provider": "SSGA", "has_equity_holdings": True},
    "URA": {"sleeve": "THEMATIC", "leverage_factor": 1.0, "provider": "GLOBALX", "has_equity_holdings": True},
    "NLR": {"sleeve": "THEMATIC", "leverage_factor": 1.0, "provider": "VANECK", "has_equity_holdings": True},
    "GDX": {"sleeve": "THEMATIC", "leverage_factor": 1.0, "provider": "VANECK", "has_equity_holdings": True},
    # Leveraged Bull 3x (7)
    "TQQQ": {"sleeve": "LEVERAGED_BULL", "leverage_factor": 3.0, "provider": "YFINANCE", "has_equity_holdings": False},
    "SOXL": {"sleeve": "LEVERAGED_BULL", "leverage_factor": 3.0, "provider": "YFINANCE", "has_equity_holdings": False},
    "UPRO": {"sleeve": "LEVERAGED_BULL", "leverage_factor": 3.0, "provider": "YFINANCE", "has_equity_holdings": False},
    "SPXL": {"sleeve": "LEVERAGED_BULL", "leverage_factor": 3.0, "provider": "YFINANCE", "has_equity_holdings": False},
    "TECL": {"sleeve": "LEVERAGED_BULL", "leverage_factor": 3.0, "provider": "YFINANCE", "has_equity_holdings": False},
    "TNA": {"sleeve": "LEVERAGED_BULL", "leverage_factor": 3.0, "provider": "YFINANCE", "has_equity_holdings": False},
    "TMF": {"sleeve": "LEVERAGED_BULL", "leverage_factor": 3.0, "provider": "YFINANCE", "has_equity_holdings": False},
    # Leveraged / Inverse Bear (5)
    "SQQQ": {"sleeve": "LEVERAGED_BEAR", "leverage_factor": -3.0, "provider": "YFINANCE", "has_equity_holdings": False},
    "SOXS": {"sleeve": "LEVERAGED_BEAR", "leverage_factor": -3.0, "provider": "YFINANCE", "has_equity_holdings": False},
    "SPXU": {"sleeve": "LEVERAGED_BEAR", "leverage_factor": -3.0, "provider": "YFINANCE", "has_equity_holdings": False},
    "TZA": {"sleeve": "LEVERAGED_BEAR", "leverage_factor": -3.0, "provider": "YFINANCE", "has_equity_holdings": False},
    "SH": {"sleeve": "LEVERAGED_BEAR", "leverage_factor": -1.0, "provider": "YFINANCE", "has_equity_holdings": False},
    # Single-Stock 2x Non-Crypto (3)
    "NVDL": {"sleeve": "SINGLE_STOCK_2X", "leverage_factor": 2.0, "provider": "YFINANCE", "has_equity_holdings": False},
    "TSLL": {"sleeve": "SINGLE_STOCK_2X", "leverage_factor": 2.0, "provider": "YFINANCE", "has_equity_holdings": False},
    "AMDL": {"sleeve": "SINGLE_STOCK_2X", "leverage_factor": 2.0, "provider": "YFINANCE", "has_equity_holdings": False},
}

# Seed-only metadata stored into `etf_universe_registry` when DB table is empty.
# All runtime lookups read exclusively from the DB table via `get_universe(db)`.
_SEED_ETF_EXTRA_META: Dict[str, Tuple[str, str, Optional[str], Optional[str], Optional[str], Optional[str]]] = {
    # ticker: (name, issuer, primary_gics_sector, pair_counterpart_ticker, issuer_product_id, issuer_slug)
    "SPY": ("SPDR S&P 500 ETF Trust", "SPDR", None, None, None, None),
    "IVV": ("iShares Core S&P 500 ETF", "ISHARES", None, None, "239726", "ishares-core-sp-500-etf"),
    "VOO": ("Vanguard S&P 500 ETF", "VANGUARD", None, None, None, None),
    "VTI": ("Vanguard Total Stock Market ETF", "VANGUARD", None, None, None, None),
    "QQQ": ("Invesco QQQ Trust", "INVESCO", None, None, None, None),
    "IWM": ("iShares Russell 2000 ETF", "ISHARES", None, None, "239710", "ishares-russell-2000-etf"),
    "RSP": ("Invesco S&P 500 Equal Weight ETF", "INVESCO", None, None, None, None),
    "XLK": ("Technology Select Sector SPDR Fund", "SPDR", "Information Technology", None, None, None),
    "XLC": ("Communication Services Select Sector SPDR", "SPDR", "Communication Services", None, None, None),
    "XLY": ("Consumer Discretionary Select Sector SPDR", "SPDR", "Consumer Discretionary", None, None, None),
    "XLF": ("Financial Select Sector SPDR Fund", "SPDR", "Financials", None, None, None),
    "XLE": ("Energy Select Sector SPDR Fund", "SPDR", "Energy", None, None, None),
    "XLI": ("Industrial Select Sector SPDR Fund", "SPDR", "Industrials", None, None, None),
    "XLB": ("Materials Select Sector SPDR Fund", "SPDR", "Materials", None, None, None),
    "XLRE": ("Real Estate Select Sector SPDR Fund", "SPDR", "Real Estate", None, None, None),
    "XLV": ("Health Care Select Sector SPDR Fund", "SPDR", "Health Care", None, None, None),
    "XLP": ("Consumer Staples Select Sector SPDR Fund", "SPDR", "Consumer Staples", None, None, None),
    "XLU": ("Utilities Select Sector SPDR Fund", "SPDR", "Utilities", None, None, None),
    "IWF": ("iShares Russell 1000 Growth ETF", "ISHARES", None, None, "239706", "ishares-russell-1000-growth-etf"),
    "VUG": ("Vanguard Growth ETF", "VANGUARD", None, None, None, None),
    "MTUM": ("iShares MSCI USA Momentum Factor ETF", "ISHARES", None, None, "251614", "ishares-msci-usa-momentum-factor-etf"),
    "IWD": ("iShares Russell 1000 Value ETF", "ISHARES", None, None, "239708", "ishares-russell-1000-value-etf"),
    "VTV": ("Vanguard Value ETF", "VANGUARD", None, None, None, None),
    "VLUE": ("iShares MSCI USA Value Factor ETF", "ISHARES", None, None, "251616", "ishares-msci-usa-value-factor-etf"),
    "SPHB": ("Invesco S&P 500 High Beta ETF", "INVESCO", None, None, None, None),
    "MDY": ("SPDR S&P MidCap 400 ETF Trust", "SPDR", None, None, None, None),
    "QUAL": ("iShares MSCI USA Quality Factor ETF", "ISHARES", None, None, "256101", "ishares-msci-usa-quality-factor-etf"),
    "USMV": ("iShares MSCI USA Min Vol Factor ETF", "ISHARES", None, None, "239695", "ishares-msci-usa-min-vol-factor-etf"),
    "SPLV": ("Invesco S&P 500 Low Volatility ETF", "INVESCO", None, None, None, None),
    "VIG": ("Vanguard Dividend Appreciation ETF", "VANGUARD", None, None, None, None),
    "SGOV": ("iShares 0-3 Month Treasury Bond ETF", "ISHARES", None, None, "314116", "ishares-0-3-month-treasury-bond-etf"),
    "SHY": ("iShares 1-3 Year Treasury Bond ETF", "ISHARES", None, None, None, None),
    "IEF": ("iShares 7-10 Year Treasury Bond ETF", "ISHARES", None, None, None, None),
    "TLT": ("iShares 20+ Year Treasury Bond ETF", "ISHARES", None, None, "239454", "ishares-20-year-treasury-bond-etf"),
    "HYG": ("iShares iBoxx High Yield Corporate Bond ETF", "ISHARES", None, None, "239565", "ishares-iboxx-high-yield-corporate-bond-etf"),
    "LQD": ("iShares iBoxx Investment Grade Corporate Bond ETF", "ISHARES", None, None, "239566", "ishares-iboxx-investment-grade-corporate-bond-etf"),
    "EMB": ("iShares J.P. Morgan USD EM Bond ETF", "ISHARES", None, None, None, None),
    "TIP": ("iShares TIPS Bond ETF", "ISHARES", None, None, None, None),
    "SMH": ("VanEck Semiconductor ETF", "VANECK", "Semiconductors", None, None, "semiconductor-etf-smh"),
    "SOXX": ("iShares Semiconductor ETF", "ISHARES", None, None, "239705", "ishares-semiconductor-etf"),
    "IGV": ("iShares Expanded Tech-Software Sector ETF", "ISHARES", None, None, "239771", "ishares-expanded-tech-software-sector-etf"),
    "XBI": ("SPDR S&P Biotech ETF", "SPDR", None, None, None, None),
    "ITA": ("iShares U.S. Aerospace & Defense ETF", "ISHARES", None, None, "239502", "ishares-u-s-aerospace-defense-etf"),
    "XHB": ("SPDR S&P Homebuilders ETF", "SPDR", None, None, None, None),
    "ITB": ("iShares U.S. Home Construction ETF", "ISHARES", None, None, "239512", "ishares-u-s-home-construction-etf"),
    "KRE": ("SPDR S&P Regional Banking ETF", "SPDR", None, None, None, None),
    "KBE": ("SPDR S&P Bank ETF", "SPDR", None, None, None, None),
    "XME": ("SPDR S&P Metals & Mining ETF", "SPDR", None, None, None, None),
    "CIBR": ("First Trust NASDAQ Cybersecurity ETF", "FIRSTTRUST", None, None, None, None),
    "HACK": ("Amplify Cybersecurity ETF", "OTHER", None, None, None, None),
    "BAI": ("iShares A.I. Innovation and Tech Active ETF", "ISHARES", None, None, "339697", "ishares-a-i-innovation-and-tech-active-etf"),
    "AIQ": ("Global X Artificial Intelligence & Tech ETF", "GLOBALX", None, None, None, None),
    "IGM": ("iShares Expanded Tech Sector ETF", "ISHARES", None, None, "239769", "ishares-expanded-tech-sector-etf"),
    "THRO": ("iShares U.S. Thematic Rotation Active ETF", "ISHARES", None, None, "339081", "ishares-u-s-thematic-rotation-active-etf"),
    "ARKK": ("ARK Innovation ETF", "ARK", None, None, None, None),
    "PAVE": ("Global X U.S. Infrastructure Development ETF", "GLOBALX", None, None, None, None),
    "GRID": ("First Trust Nasdaq Clean Edge Smart Grid ETF", "FIRSTTRUST", None, None, None, None),
    "IGF": ("iShares Global Infrastructure ETF", "ISHARES", None, None, "239746", "ishares-global-infrastructure-etf"),
    "GUNR": ("FlexShares Global Upstream Natural Resources", "OTHER", None, None, None, None),
    "GNR": ("SPDR S&P Global Natural Resources ETF", "SPDR", None, None, None, None),
    "URA": ("Global X Uranium ETF", "GLOBALX", None, None, None, None),
    "NLR": ("VanEck Uranium and Nuclear ETF", "VANECK", None, None, None, "uranium-nuclear-etf-nlr"),
    "GDX": ("VanEck Gold Miners ETF", "VANECK", None, None, None, "gold-miners-etf-gdx"),
    "TQQQ": ("ProShares UltraPro QQQ (3x)", "PROSHARES", None, "SQQQ", None, None),
    "SOXL": ("Direxion Daily Semiconductor Bull 3X", "DIREXION", None, "SOXS", None, None),
    "UPRO": ("ProShares UltraPro S&P500 (3x)", "PROSHARES", None, "SPXU", None, None),
    "SPXL": ("Direxion Daily S&P 500 Bull 3X", "DIREXION", None, None, None, None),
    "TECL": ("Direxion Daily Technology Bull 3X", "DIREXION", None, None, None, None),
    "TNA": ("Direxion Daily Small Cap Bull 3X", "DIREXION", None, "TZA", None, None),
    "TMF": ("Direxion Daily 20+ Yr Treasury Bull 3X", "DIREXION", None, None, None, None),
    "SQQQ": ("ProShares UltraPro Short QQQ (-3x)", "PROSHARES", None, "TQQQ", None, None),
    "SOXS": ("Direxion Daily Semiconductor Bear 3X", "DIREXION", None, "SOXL", None, None),
    "SPXU": ("ProShares UltraPro Short S&P500 (-3x)", "PROSHARES", None, "UPRO", None, None),
    "TZA": ("Direxion Daily Small Cap Bear 3X", "DIREXION", None, "TNA", None, None),
    "SH": ("ProShares Short S&P500 (-1x)", "PROSHARES", None, None, None, None),
    "NVDL": ("GraniteShares 2x Long NVDA Daily ETF", "GRANITESHARES", None, None, None, None),
    "TSLL": ("Direxion Daily TSLA Bull 2X Shares", "DIREXION", None, None, None, None),
    "AMDL": ("GraniteShares 2x Long AMD Daily ETF", "GRANITESHARES", None, None, None, None),
}

_SEED_PAIRING_ETFS: Set[str] = {
    "SPY", "QQQ", "IWM",
    "XLK", "XLC", "XLY", "XLF", "XLE", "XLI", "XLB", "XLRE", "XLV", "XLP", "XLU",
    "SMH", "CIBR", "PAVE", "GRID",
}

_SLEEVE_DB_NORMALIZE: Dict[str, str] = {
    "THEMATIC": "THEMATIC_ACTIVE",
    "LEVERAGED_BEAR": "INVERSE_BEAR",
    "SINGLE_STOCK_2X": "SINGLE_STOCK_LEV",
}

_ISSUER_TO_PROVIDER: Dict[str, str] = {
    "SPDR": "SSGA",
    "ISHARES": "ISHARES",
    "INVESCO": "INVESCO",
    "VANECK": "VANECK",
    "VANGUARD": "VANGUARD",
    "GLOBALX": "GLOBALX",
    "FIRSTTRUST": "FIRSTTRUST",
    "ARK": "ARK",
    "PROSHARES": "YFINANCE",
    "DIREXION": "YFINANCE",
    "GRANITESHARES": "YFINANCE",
    "OTHER": "ISSUER_DIRECT",
}


def seed_etf_universe_registry_if_empty(db: Session) -> int:
    """Idempotently seeds `etf_universe_registry` with all 78 institutional ETFs when missing."""
    existing: Set[str] = {r[0] for r in db.query(EtfUniverseRegistry.etf_ticker).all()}
    if len(existing) >= len(INSTITUTIONAL_ETF_UNIVERSE):
        return 0

    inserted = 0
    for tk, meta in INSTITUTIONAL_ETF_UNIVERSE.items():
        if tk in existing:
            continue
        raw_sleeve = str(meta.get("sleeve") or "CORE_INDEX")
        db_sleeve = _SLEEVE_DB_NORMALIZE.get(raw_sleeve, raw_sleeve)
        eisman_grp = (
            db_sleeve if db_sleeve in ("GROWTH", "CYCLICAL", "SAFETY")
            else ("CORE" if db_sleeve == "CORE_INDEX" else "NONE")
        )
        name, issuer, gics_sec, counterpart, pid, slug = _SEED_ETF_EXTRA_META.get(
            tk, (f"{tk} ETF", "OTHER", None, None, None, None)
        )
        db.add(
            EtfUniverseRegistry(
                etf_ticker=tk,
                name=name,
                issuer=issuer,
                sleeve=db_sleeve,
                eisman_group=eisman_grp,
                leverage_factor=float(meta.get("leverage_factor", 1.0)),
                is_pairing_etf=(tk in _SEED_PAIRING_ETFS),
                pair_counterpart_ticker=counterpart,
                primary_gics_sector=gics_sec,
                issuer_product_id=pid,
                issuer_slug=slug,
                has_equity_holdings=bool(meta.get("has_equity_holdings", True)),
                is_active=True,
            )
        )
        inserted += 1

    if inserted > 0:
        db.commit()
    return inserted

_PRIORITY_WEIGHT_ETFS: List[str] = [
    "SPY", "XLK", "XLF", "XLV", "XLI", "XLP", "XLE", "XLY", "XLC", "SMH",
    "PAVE", "CIBR", "ARKK", "QQQ", "IVV", "IWM", "RSP", "XLU", "XLB", "XLRE",
    "SOXX", "IGV", "XHB", "KRE", "XBI", "XME", "URA", "GDX", "GRID", "AIQ",
]

_EXCLUDED_HOLDING_TOKENS: Set[str] = {
    "", "-", "--", "CASH", "USD", "USDOLLAR", "N/A", "NA", "NONE", "SSI",
    "UNKNOWN", "OTHER", "FUT", "FUTURE", "SWAP", "REPO", "COLLATERAL", "MARGIN",
}

_TICKER_RE = re.compile(r"^[A-Z]{1,6}(?:\.[A-Z])?$")


# ---------------------------------------------------------------------------
# Pure Math & Parsing Helpers
# ---------------------------------------------------------------------------
def compute_leveraged_eod_rebalance(
    aum_usd: Optional[float],
    leverage_factor: float,
    daily_return: Optional[float],
) -> float:
    """EOD forced rebalance flow ($) = AUM * L * (L - 1) * r for L != 1."""
    if aum_usd is None or daily_return is None:
        return 0.0
    if leverage_factor == 1.0 or leverage_factor == 0.0:
        return 0.0
    try:
        return round(float(aum_usd) * float(leverage_factor) * (float(leverage_factor) - 1.0) * float(daily_return), 2)
    except (TypeError, ValueError):
        return 0.0


def compute_net_flow_with_split_guard(
    shares_t: Optional[float],
    shares_prev: Optional[float],
    nav_t: Optional[float],
    daily_volume: Optional[float],
) -> Tuple[Optional[float], bool]:
    """
    Computes daily creation/redemption net dollar flow with split-anomaly protection.
    Returns (net_flow_usd, split_anomaly_flag).
    """
    if shares_t is None or shares_prev is None or nav_t is None:
        return None, False
    if shares_t <= 0 or shares_prev <= 0 or nav_t <= 0:
        return None, False

    delta_shares = float(shares_t) - float(shares_prev)
    rel_change = abs(delta_shares) / float(shares_prev)
    vol = float(daily_volume or 0.0)
    if rel_change > 0.25 and vol > 0 and abs(delta_shares) > 2.0 * vol:
        return None, True
    if rel_change > 0.25 and vol <= 0:
        return None, True
    return round(delta_shares * float(nav_t), 2), False


def _clean_equity_ticker(raw: Any) -> Optional[str]:
    if raw is None:
        return None
    s = str(raw).strip().upper()
    if not s or s in _EXCLUDED_HOLDING_TOKENS:
        return None
    # Remove common exchange suffixes from international/issuer CSVs
    s = s.split()[0].replace("/", ".")
    if s in _EXCLUDED_HOLDING_TOKENS:
        return None
    if len(s) > 10 or s.isdigit():
        return None
    if any(tok in s for tok in ("CASH", "CUR:", "USD_", "ESZ", "NQZ", "ESM", "NQM")):
        return None
    if not _TICKER_RE.match(s):
        return None
    return s


def _parse_num(raw: Any) -> Optional[float]:
    if raw is None:
        return None
    s = str(raw).strip().replace(",", "").replace("$", "").replace("%", "")
    if not s or s.upper() in ("-", "--", "N/A", "NA", "NONE", "NULL"):
        return None
    try:
        val = float(s)
        return val if pd.notna(val) else None
    except ValueError:
        return None


def _read_xlsx_rows(raw_bytes: bytes, max_rows: int = 1200) -> List[List[str]]:
    """Reads first worksheet rows via openpyxl if available, else zero-dependency stdlib XML."""
    try:
        import openpyxl  # type: ignore

        wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
        ws = wb.active
        rows: List[List[str]] = []
        for idx, row in enumerate(ws.iter_rows(values_only=True)):
            if idx >= max_rows:
                break
            rows.append(["" if v is None else str(v) for v in row])
        wb.close()
        return rows
    except ImportError:
        pass

    rows = []
    with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
        names = set(zf.namelist())
        shared: List[str] = []
        ns = {"a": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        if "xl/sharedStrings.xml" in names:
            ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in ss_root.findall("a:si", ns):
                shared.append("".join((t.text or "") for t in si.findall(".//a:t", ns)))

        sheet_candidates = sorted(
            n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
        )
        if not sheet_candidates:
            return []

        ws_root = ET.fromstring(zf.read(sheet_candidates[0]))
        for r_el in ws_root.findall(".//a:sheetData/a:row", ns)[:max_rows]:
            vals: List[str] = []
            for c_el in r_el.findall("a:c", ns):
                c_type = c_el.attrib.get("t")
                if c_type == "inlineStr":
                    vals.append("".join((t.text or "") for t in c_el.findall(".//a:t", ns)))
                    continue
                v_el = c_el.find("a:v", ns)
                if v_el is None or v_el.text is None:
                    vals.append("")
                elif c_type == "s":
                    idx = int(v_el.text)
                    vals.append(shared[idx] if 0 <= idx < len(shared) else "")
                else:
                    vals.append(v_el.text)
            rows.append(vals)
    return rows


def _normalize_holdings_weights(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Deduplicates constituent tickers, strips zero/negative weights, and ensures 0-100 scale."""
    agg: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        tk = _clean_equity_ticker(r.get("stock_ticker"))
        wt = _parse_num(r.get("weight_pct"))
        if not tk or wt is None or wt <= 0:
            continue
        sh = _parse_num(r.get("shares_held"))
        mv = _parse_num(r.get("market_value_usd"))
        if tk in agg:
            agg[tk]["weight_pct"] += wt
            if sh is not None:
                agg[tk]["shares_held"] = (agg[tk]["shares_held"] or 0.0) + sh
            if mv is not None:
                agg[tk]["market_value_usd"] = (agg[tk]["market_value_usd"] or 0.0) + mv
        else:
            agg[tk] = {
                "stock_ticker": tk,
                "weight_pct": wt,
                "shares_held": sh,
                "market_value_usd": mv,
            }

    out = list(agg.values())
    if not out:
        return []
    total_w = sum(x["weight_pct"] for x in out)
    # Detect decimal weights (e.g. yfinance returns 0.077 instead of 7.7)
    if 0.0 < total_w <= 1.5:
        for x in out:
            x["weight_pct"] = round(x["weight_pct"] * 100.0, 4)
    else:
        for x in out:
            x["weight_pct"] = round(min(100.0, x["weight_pct"]), 4)
    out.sort(key=lambda x: x["weight_pct"], reverse=True)
    return out


class InstitutionalEtfClient:
    """Multi-provider free ETF holdings & daily flow ingestion client."""

    @classmethod
    def seed_etf_universe_registry_if_empty(cls, db: Session) -> int:
        return seed_etf_universe_registry_if_empty(db)

    @classmethod
    def get_universe(cls, db: Optional[Session] = None) -> Dict[str, Dict[str, Any]]:
        """Loads active ETF universe exclusively from DB table `etf_universe_registry`."""
        def _query_db(session: Session) -> Dict[str, Dict[str, Any]]:
            rows = (
                session.query(EtfUniverseRegistry)
                .filter(EtfUniverseRegistry.is_active.is_(True))
                .all()
            )
            if not rows:
                seed_etf_universe_registry_if_empty(session)
                rows = (
                    session.query(EtfUniverseRegistry)
                    .filter(EtfUniverseRegistry.is_active.is_(True))
                    .all()
                )
            out: Dict[str, Dict[str, Any]] = {}
            for r in rows:
                issuer = (r.issuer or "OTHER").upper()
                out[r.etf_ticker] = {
                    "etf_ticker": r.etf_ticker,
                    "name": r.name,
                    "issuer": issuer,
                    "provider": _ISSUER_TO_PROVIDER.get(issuer, "ISSUER_DIRECT"),
                    "sleeve": r.sleeve,
                    "eisman_group": r.eisman_group,
                    "leverage_factor": float(r.leverage_factor or 1.0),
                    "is_pairing_etf": bool(r.is_pairing_etf),
                    "pair_counterpart_ticker": r.pair_counterpart_ticker,
                    "primary_gics_sector": r.primary_gics_sector,
                    "issuer_product_id": r.issuer_product_id,
                    "issuer_slug": r.issuer_slug,
                    "has_equity_holdings": bool(r.has_equity_holdings),
                }
            return out

        if db is not None:
            return _query_db(db)
        with SessionLocal() as session:
            return _query_db(session)

    # -----------------------------------------------------------------------
    # Individual Free Issuer Holdings Parsers
    # -----------------------------------------------------------------------
    @classmethod
    def fetch_spdr_holdings(cls, ticker: str) -> Tuple[List[Dict[str, Any]], Optional[date], str]:
        clean_t = ticker.strip().upper()
        url = f"https://www.ssga.com/library-content/products/fund-data/etfs/us/holdings-daily-us-en-{clean_t.lower()}.xlsx"
        try:
            with httpx.Client(headers=BROWSER_HEADERS, follow_redirects=True, timeout=_REQUEST_TIMEOUT_SEC) as client:
                r = client.get(url)
                if r.status_code != 200 or len(r.content) < 500:
                    return [], None, "SSGA"
                rows = _read_xlsx_rows(r.content)
        except Exception as exc:
            logger.warning(f"[InstitutionalETF] SSGA fetch failed for {clean_t}: {exc}")
            return [], None, "SSGA"

        as_of: Optional[date] = None
        header_idx = None
        col_ticker = col_weight = col_shares = col_mv = None
        for idx, row in enumerate(rows[:20]):
            joined = " ".join(row)
            if "as of" in joined.lower() and as_of is None:
                m = re.search(r"(\d{1,2}-[A-Za-z]{3}-\d{4})", joined)
                if m:
                    try:
                        as_of = datetime.strptime(m.group(1), "%d-%b-%Y").date()
                    except ValueError:
                        pass
            lowered = [c.strip().lower() for c in row]
            if "ticker" in lowered and "weight" in lowered:
                header_idx = idx
                col_ticker = lowered.index("ticker")
                col_weight = lowered.index("weight")
                col_shares = next((i for i, h in enumerate(lowered) if "share" in h), None)
                col_mv = next((i for i, h in enumerate(lowered) if "market value" in h or "notional" in h), None)
                break

        if header_idx is None or col_ticker is None or col_weight is None:
            return [], as_of, "SSGA"

        parsed: List[Dict[str, Any]] = []
        for row in rows[header_idx + 1:]:
            if len(row) <= max(col_ticker, col_weight):
                continue
            parsed.append({
                "stock_ticker": row[col_ticker],
                "weight_pct": row[col_weight],
                "shares_held": row[col_shares] if col_shares is not None and col_shares < len(row) else None,
                "market_value_usd": row[col_mv] if col_mv is not None and col_mv < len(row) else None,
            })
        return _normalize_holdings_weights(parsed), as_of, "SSGA"

    @classmethod
    def fetch_ishares_holdings(
        cls,
        ticker: str,
        product_id: Optional[str] = None,
        issuer_slug: Optional[str] = None,
    ) -> Tuple[List[Dict[str, Any]], Optional[date], str]:
        clean_t = ticker.strip().upper()
        pid = product_id
        slug = issuer_slug or ""
        if not pid:
            try:
                meta = cls.get_universe().get(clean_t) or {}
                pid = meta.get("issuer_product_id")
                slug = slug or (meta.get("issuer_slug") or "")
            except Exception:
                pass
        if not pid:
            return [], None, "ISHARES"
        url = (
            f"https://www.ishares.com/us/products/{pid}/{slug}/1467271812596.ajax"
            f"?fileType=csv&fileName={clean_t}_holdings&dataType=fund"
        )
        try:
            with httpx.Client(headers=BROWSER_HEADERS, follow_redirects=True, timeout=_REQUEST_TIMEOUT_SEC) as client:
                r = client.get(url)
                if r.status_code != 200 or "<html" in r.text[:500].lower():
                    return [], None, "ISHARES"
                text = r.text
        except Exception as exc:
            logger.debug(f"[InstitutionalETF] iShares CSV unavailable for {clean_t}: {exc}")
            return [], None, "ISHARES"

        lines = text.splitlines()
        as_of: Optional[date] = None
        header_idx = None
        for i, line in enumerate(lines[:25]):
            if "fund holdings as of" in line.lower():
                m = re.search(r"([A-Za-z]{3}\s+\d{1,2},\s+\d{4})", line)
                if m:
                    try:
                        as_of = datetime.strptime(m.group(1), "%b %d, %Y").date()
                    except ValueError:
                        pass
            if line.lower().startswith("ticker,") or ('"ticker"' in line.lower() and '"weight' in line.lower()):
                header_idx = i
                break
        if header_idx is None:
            return [], as_of, "ISHARES"

        reader = csv.DictReader(lines[header_idx:])
        parsed: List[Dict[str, Any]] = []
        for row in reader:
            tk_key = next((k for k in row if k and "ticker" in k.lower()), None)
            wt_key = next((k for k in row if k and "weight" in k.lower()), None)
            sh_key = next((k for k in row if k and "shares" in k.lower()), None)
            mv_key = next((k for k in row if k and "market value" in k.lower()), None)
            if not tk_key or not wt_key:
                continue
            parsed.append({
                "stock_ticker": row.get(tk_key),
                "weight_pct": row.get(wt_key),
                "shares_held": row.get(sh_key) if sh_key else None,
                "market_value_usd": row.get(mv_key) if mv_key else None,
            })
        return _normalize_holdings_weights(parsed), as_of, "ISHARES"

    @classmethod
    def fetch_globalx_holdings(cls, ticker: str) -> Tuple[List[Dict[str, Any]], Optional[date], str]:
        clean_t = ticker.strip().upper()
        today = datetime.now(timezone.utc).date()
        try:
            with httpx.Client(headers=BROWSER_HEADERS, follow_redirects=True, timeout=_REQUEST_TIMEOUT_SEC) as client:
                for offset in range(0, 7):
                    d = today - timedelta(days=offset)
                    if d.weekday() >= 5:
                        continue
                    url = f"https://assets.globalxetfs.com/funds/holdings/{clean_t.lower()}_full-holdings_{d.strftime('%Y%m%d')}.csv"
                    r = client.get(url)
                    if r.status_code != 200 or "<html" in r.text[:400].lower():
                        continue
                    lines = r.text.splitlines()
                    header_idx = next(
                        (i for i, ln in enumerate(lines[:10]) if "ticker" in ln.lower() and "net assets" in ln.lower()),
                        None,
                    )
                    if header_idx is None:
                        continue
                    reader = csv.DictReader(lines[header_idx:])
                    parsed: List[Dict[str, Any]] = []
                    for row in reader:
                        tk_k = next((k for k in row if k and "ticker" in k.lower()), None)
                        wt_k = next((k for k in row if k and "net assets" in k.lower()), None)
                        sh_k = next((k for k in row if k and "shares" in k.lower()), None)
                        mv_k = next((k for k in row if k and "market value" in k.lower()), None)
                        if tk_k and wt_k:
                            parsed.append({
                                "stock_ticker": row.get(tk_k),
                                "weight_pct": row.get(wt_k),
                                "shares_held": row.get(sh_k) if sh_k else None,
                                "market_value_usd": row.get(mv_k) if mv_k else None,
                            })
                    out = _normalize_holdings_weights(parsed)
                    if out:
                        return out, d, "ISSUER_DIRECT"
        except Exception as exc:
            logger.debug(f"[InstitutionalETF] Global X fetch failed for {clean_t}: {exc}")
        return [], None, "ISSUER_DIRECT"

    @classmethod
    def fetch_vaneck_holdings(
        cls,
        ticker: str,
        issuer_slug: Optional[str] = None,
    ) -> Tuple[List[Dict[str, Any]], Optional[date], str]:
        clean_t = ticker.strip().upper()
        slug = issuer_slug
        if not slug:
            try:
                meta = cls.get_universe().get(clean_t) or {}
                slug = meta.get("issuer_slug")
            except Exception:
                slug = None
        if not slug:
            return [], None, "ISSUER_DIRECT"
        url = f"https://www.vaneck.com/us/en/investments/{slug}/holdings/{clean_t.lower()}-holdings.xlsx"
        try:
            with httpx.Client(headers=BROWSER_HEADERS, follow_redirects=True, timeout=_REQUEST_TIMEOUT_SEC) as client:
                r = client.get(url)
                if r.status_code != 200 or len(r.content) < 500:
                    return [], None, "ISSUER_DIRECT"
                rows = _read_xlsx_rows(r.content)
        except Exception as exc:
            logger.debug(f"[InstitutionalETF] VanEck fetch failed for {clean_t}: {exc}")
            return [], None, "ISSUER_DIRECT"

        header_idx = col_tk = col_wt = col_sh = col_mv = None
        for idx, row in enumerate(rows[:20]):
            low = [c.strip().lower() for c in row]
            if any("ticker" in c for c in low) and any("net assets" in c or "weight" in c for c in low):
                header_idx = idx
                col_tk = next(i for i, c in enumerate(low) if "ticker" in c)
                col_wt = next(i for i, c in enumerate(low) if "net assets" in c or "weight" in c)
                col_sh = next((i for i, c in enumerate(low) if "share" in c), None)
                col_mv = next((i for i, c in enumerate(low) if "market value" in c), None)
                break
        if header_idx is None or col_tk is None or col_wt is None:
            return [], None, "ISSUER_DIRECT"

        parsed: List[Dict[str, Any]] = []
        for row in rows[header_idx + 1:]:
            if len(row) <= max(col_tk, col_wt):
                continue
            parsed.append({
                "stock_ticker": row[col_tk],
                "weight_pct": row[col_wt],
                "shares_held": row[col_sh] if col_sh is not None and col_sh < len(row) else None,
                "market_value_usd": row[col_mv] if col_mv is not None and col_mv < len(row) else None,
            })
        return _normalize_holdings_weights(parsed), None, "ISSUER_DIRECT"

    @classmethod
    def fetch_firsttrust_holdings(cls, ticker: str) -> Tuple[List[Dict[str, Any]], Optional[date], str]:
        clean_t = ticker.strip().upper()
        url = f"https://www.ftportfolios.com/Retail/Etf/EtfHoldings.aspx?Ticker={clean_t}"
        try:
            with httpx.Client(headers=BROWSER_HEADERS, follow_redirects=True, timeout=_REQUEST_TIMEOUT_SEC) as client:
                r = client.get(url)
                if r.status_code != 200:
                    return [], None, "ISSUER_DIRECT"
                soup = BeautifulSoup(r.text, "lxml")
        except Exception as exc:
            logger.debug(f"[InstitutionalETF] First Trust fetch failed for {clean_t}: {exc}")
            return [], None, "ISSUER_DIRECT"

        parsed: List[Dict[str, Any]] = []
        for table in soup.find_all("table"):
            trs = table.find_all("tr")
            if len(trs) < 5:
                continue
            hdrs = [th.get_text(strip=True).lower() for th in trs[0].find_all(["th", "td"])]
            if not any("identifier" in h or "ticker" in h for h in hdrs):
                continue
            col_tk = next(i for i, h in enumerate(hdrs) if "identifier" in h or "ticker" in h)
            col_wt = next((i for i, h in enumerate(hdrs) if "weight" in h), None)
            col_sh = next((i for i, h in enumerate(hdrs) if "share" in h), None)
            col_mv = next((i for i, h in enumerate(hdrs) if "market value" in h), None)
            if col_wt is None:
                continue
            for tr in trs[1:]:
                tds = [td.get_text(strip=True) for td in tr.find_all("td")]
                if len(tds) <= max(col_tk, col_wt):
                    continue
                parsed.append({
                    "stock_ticker": tds[col_tk],
                    "weight_pct": tds[col_wt],
                    "shares_held": tds[col_sh] if col_sh is not None and col_sh < len(tds) else None,
                    "market_value_usd": tds[col_mv] if col_mv is not None and col_mv < len(tds) else None,
                })
            if parsed:
                break
        return _normalize_holdings_weights(parsed), None, "ISSUER_DIRECT"

    @classmethod
    def fetch_ark_holdings(cls, ticker: str) -> Tuple[List[Dict[str, Any]], Optional[date], str]:
        clean_t = ticker.strip().upper()
        if clean_t != "ARKK":
            return [], None, "ISSUER_DIRECT"
        url = "https://assets.ark-funds.com/fund-documents/funds-etf-csv/ARK_INNOVATION_ETF_ARKK_HOLDINGS.csv"
        try:
            with httpx.Client(headers=BROWSER_HEADERS, follow_redirects=True, timeout=_REQUEST_TIMEOUT_SEC) as client:
                r = client.get(url)
                if r.status_code != 200 or "<html" in r.text[:400].lower():
                    return [], None, "ISSUER_DIRECT"
                reader = csv.DictReader(r.text.splitlines())
                parsed: List[Dict[str, Any]] = []
                as_of: Optional[date] = None
                for row in reader:
                    if not row.get("ticker"):
                        continue
                    if as_of is None and row.get("date"):
                        try:
                            as_of = datetime.strptime(row["date"].strip(), "%m/%d/%Y").date()
                        except ValueError:
                            pass
                    parsed.append({
                        "stock_ticker": row.get("ticker"),
                        "weight_pct": row.get("weight (%)"),
                        "shares_held": row.get("shares"),
                        "market_value_usd": row.get("market value ($)"),
                    })
                return _normalize_holdings_weights(parsed), as_of, "ISSUER_DIRECT"
        except Exception as exc:
            logger.debug(f"[InstitutionalETF] ARK fetch failed for {clean_t}: {exc}")
            return [], None, "ISSUER_DIRECT"

    @classmethod
    def fetch_invesco_holdings(cls, ticker: str) -> Tuple[List[Dict[str, Any]], Optional[date], str]:
        clean_t = ticker.strip().upper()
        url = f"https://www.invesco.com/us/financial-products/etfs/holdings/main/holdings/0?audienceType=Investor&action=download&ticker={clean_t}"
        try:
            with httpx.Client(headers=BROWSER_HEADERS, follow_redirects=True, timeout=_REQUEST_TIMEOUT_SEC) as client:
                r = client.get(url)
                if r.status_code != 200 or "<html" in r.text[:400].lower():
                    return [], None, "INVESCO"
                reader = csv.DictReader(r.text.splitlines())
                parsed: List[Dict[str, Any]] = []
                for row in reader:
                    tk_k = next((k for k in row if k and "ticker" in k.lower()), None)
                    wt_k = next((k for k in row if k and "weight" in k.lower()), None)
                    sh_k = next((k for k in row if k and "share" in k.lower()), None)
                    mv_k = next((k for k in row if k and "marketvalue" in k.lower().replace(" ", "")), None)
                    if tk_k and wt_k:
                        parsed.append({
                            "stock_ticker": row.get(tk_k),
                            "weight_pct": row.get(wt_k),
                            "shares_held": row.get(sh_k) if sh_k else None,
                            "market_value_usd": row.get(mv_k) if mv_k else None,
                        })
                return _normalize_holdings_weights(parsed), None, "INVESCO"
        except Exception as exc:
            logger.debug(f"[InstitutionalETF] Invesco CSV unavailable for {clean_t}: {exc}")
            return [], None, "INVESCO"

    @classmethod
    def fetch_sec_nport_holdings(cls, ticker: str) -> Tuple[List[Dict[str, Any]], Optional[date], str]:
        """SEC EDGAR Form N-PORT XML backstop using shared SEC rate limiter."""
        clean_t = ticker.strip().upper()
        try:
            with httpx.Client(headers=SEC_HEADERS, timeout=_REQUEST_TIMEOUT_SEC) as client:
                srch = _sec_get(
                    client,
                    f"https://efts.sec.gov/LATEST/search-index?q=%22{clean_t}%22&forms=NPORT-P&dateRange=custom&startdt={(datetime.now(timezone.utc).date() - timedelta(days=150)).isoformat()}",
                )
                if srch.status_code != 200:
                    return [], None, "ISSUER_DIRECT"
                hits = (srch.json().get("hits") or {}).get("hits") or []
                if not hits:
                    return [], None, "ISSUER_DIRECT"
                adsh = str(hits[0].get("_id") or "").split(":")[0].replace("-", "")
                cik_raw = ((hits[0].get("_source") or {}).get("ciks") or [None])[0]
                if not adsh or not cik_raw:
                    return [], None, "ISSUER_DIRECT"
                cik_int = str(int(str(cik_raw)))
                idx_r = _sec_get(client, f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{adsh}/index.json")
                if idx_r.status_code != 200:
                    return [], None, "ISSUER_DIRECT"
                items = (idx_r.json().get("directory") or {}).get("item") or []
                xml_name = next((it["name"] for it in items if str(it.get("name", "")).lower().endswith(".xml") and "primary_doc" in str(it.get("name", "")).lower()), None)
                if not xml_name:
                    return [], None, "ISSUER_DIRECT"
                xml_r = _sec_get(client, f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{adsh}/{xml_name}")
                if xml_r.status_code != 200:
                    return [], None, "ISSUER_DIRECT"
                root = ET.fromstring(xml_r.content)
                parsed: List[Dict[str, Any]] = []
                for inv in root.iter():
                    if not inv.tag.endswith("invstOrSec"):
                        continue
                    wt = mv = sh = tk_val = None
                    for child in inv.iter():
                        tag = child.tag.split("}")[-1]
                        if tag == "pctVal" and child.text:
                            wt = child.text
                        elif tag == "valUSD" and child.text:
                            mv = child.text
                        elif tag == "balance" and child.text:
                            sh = child.text
                        elif tag == "ticker" and child.text and not tk_val:
                            tk_val = child.text
                    if tk_val and wt:
                        parsed.append({
                            "stock_ticker": tk_val,
                            "weight_pct": wt,
                            "shares_held": sh,
                            "market_value_usd": mv,
                        })
                return _normalize_holdings_weights(parsed), None, "ISSUER_DIRECT"
        except Exception as exc:
            logger.debug(f"[InstitutionalETF] SEC N-PORT backstop note for {clean_t}: {exc}")
            return [], None, "ISSUER_DIRECT"

    @classmethod
    def fetch_yfinance_top_holdings(cls, ticker: str) -> Tuple[List[Dict[str, Any]], Optional[date], str]:
        """Free observable fallback via yfinance `funds_data.top_holdings`."""
        clean_t = ticker.strip().upper()
        try:
            fd = yf.Ticker(clean_t).funds_data
            th = fd.top_holdings if fd is not None else None
            if th is None or th.empty:
                return [], None, "YFINANCE"
            wt_col = next((c for c in th.columns if "percent" in str(c).lower() or "weight" in str(c).lower()), th.columns[-1])
            parsed: List[Dict[str, Any]] = []
            for sym, row in th.iterrows():
                parsed.append({
                    "stock_ticker": sym,
                    "weight_pct": row[wt_col],
                    "shares_held": None,
                    "market_value_usd": None,
                })
            return _normalize_holdings_weights(parsed), None, "YFINANCE"
        except Exception as exc:
            logger.debug(f"[InstitutionalETF] yfinance top_holdings note for {clean_t}: {exc}")
            return [], None, "YFINANCE"

    @classmethod
    def fetch_issuer_holdings(
        cls,
        ticker: str,
        meta: Optional[Dict[str, Any]] = None,
        db: Optional[Session] = None,
    ) -> Tuple[List[Dict[str, Any]], Optional[date], str]:
        """Dispatches primary free issuer parser -> SEC N-PORT XML -> yfinance top_holdings."""
        clean_t = ticker.strip().upper()
        row_meta = meta if meta is not None else (cls.get_universe(db).get(clean_t) or {})
        provider = row_meta.get("provider", "ISSUER_DIRECT")
        pid = row_meta.get("issuer_product_id")
        slug = row_meta.get("issuer_slug")

        holdings: List[Dict[str, Any]] = []
        as_of: Optional[date] = None
        source = provider

        if provider == "SSGA":
            holdings, as_of, source = cls.fetch_spdr_holdings(clean_t)
        elif provider == "ISHARES":
            holdings, as_of, source = cls.fetch_ishares_holdings(clean_t, product_id=pid, issuer_slug=slug)
        elif provider == "GLOBALX":
            holdings, as_of, source = cls.fetch_globalx_holdings(clean_t)
        elif provider == "VANECK":
            holdings, as_of, source = cls.fetch_vaneck_holdings(clean_t, issuer_slug=slug)
        elif provider == "FIRSTTRUST":
            holdings, as_of, source = cls.fetch_firsttrust_holdings(clean_t)
        elif provider == "ARK":
            holdings, as_of, source = cls.fetch_ark_holdings(clean_t)
        elif provider == "INVESCO":
            holdings, as_of, source = cls.fetch_invesco_holdings(clean_t)

        if not holdings and provider != "YFINANCE":
            holdings, as_of, source = cls.fetch_sec_nport_holdings(clean_t)
        if not holdings:
            holdings, as_of, source = cls.fetch_yfinance_top_holdings(clean_t)

        return holdings, as_of, source

    # -----------------------------------------------------------------------
    # Append-Only Weekly Constituent Weight Sync
    # -----------------------------------------------------------------------
    @classmethod
    def sync_constituent_weights_if_due(
        cls,
        db: Session,
        force_weights: bool = False,
        limit_etfs: Optional[int] = None,
    ) -> Dict[str, Any]:
        today = datetime.now(timezone.utc).date()
        universe = cls.get_universe(db)
        equity_etfs = [tk for tk, m in universe.items() if m.get("has_equity_holdings")]
        ordered = [tk for tk in _PRIORITY_WEIGHT_ETFS if tk in equity_etfs] + [
            tk for tk in equity_etfs if tk not in _PRIORITY_WEIGHT_ETFS
        ]

        latest_dates_rows = (
            db.query(EtfConstituentWeight.etf_ticker, func.max(EtfConstituentWeight.as_of_date))
            .group_by(EtfConstituentWeight.etf_ticker)
            .all()
        )
        latest_dates: Dict[str, date] = {tk: dt for tk, dt in latest_dates_rows if dt is not None}

        due_etfs: List[str] = []
        skipped_fresh = 0
        for tk in ordered:
            last_dt = latest_dates.get(tk)
            if not force_weights and last_dt is not None and (today - last_dt).days < _WEIGHT_REFRESH_DAYS:
                skipped_fresh += 1
                continue
            due_etfs.append(tk)

        if limit_etfs is not None and limit_etfs > 0:
            due_etfs = due_etfs[:limit_etfs]

        if not due_etfs:
            return {
                "etfs_updated": 0,
                "etfs_skipped_fresh": skipped_fresh,
                "rows_inserted": 0,
                "errors": [],
                "source_status": "OK_FRESH_CACHE",
            }

        fetched: List[Tuple[str, List[Dict[str, Any]], date, str]] = []
        errors: List[str] = []
        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = {
                pool.submit(cls.fetch_issuer_holdings, tk, universe.get(tk)): tk
                for tk in due_etfs
            }
            for fut in as_completed(futs):
                tk = futs[fut]
                try:
                    rows, as_of_dt, src = fut.result()
                    if rows:
                        fetched.append((tk, rows, as_of_dt or today, src))
                    else:
                        errors.append(f"{tk}: empty holdings from all free sources")
                except Exception as exc:
                    errors.append(f"{tk}: {type(exc).__name__}: {exc}")

        # Append-only insert check against existing (etf_ticker, stock_ticker, as_of_date)
        rows_inserted = 0
        etfs_updated = 0
        for tk, rows, as_of_dt, src in fetched:
            existing_stocks = {
                s[0]
                for s in db.query(EtfConstituentWeight.stock_ticker)
                .filter(
                    EtfConstituentWeight.etf_ticker == tk,
                    EtfConstituentWeight.as_of_date == as_of_dt,
                )
                .all()
            }
            new_objs = []
            for r in rows:
                st = r["stock_ticker"]
                if st in existing_stocks:
                    continue
                new_objs.append(
                    EtfConstituentWeight(
                        as_of_date=as_of_dt,
                        etf_ticker=tk,
                        stock_ticker=st,
                        weight_pct=float(r["weight_pct"]),
                        shares_held=r.get("shares_held"),
                        market_value_usd=r.get("market_value_usd"),
                        source_provider=src[:32],
                    )
                )
            if new_objs:
                db.add_all(new_objs)
                rows_inserted += len(new_objs)
                etfs_updated += 1
            elif existing_stocks:
                skipped_fresh += 1

        if rows_inserted > 0:
            db.commit()

        return {
            "etfs_updated": etfs_updated,
            "etfs_skipped_fresh": skipped_fresh,
            "rows_inserted": rows_inserted,
            "errors": errors,
            "source_status": "LIVE" if etfs_updated > 0 or not errors else "DATA_UNAVAILABLE",
        }

    # -----------------------------------------------------------------------
    # Daily 78-ETF Flow, AUM, NAV & Leveraged EOD Rebalance Sync
    # -----------------------------------------------------------------------
    @classmethod
    def _fetch_etf_info_one(cls, ticker: str) -> Dict[str, Any]:
        try:
            info = yf.Ticker(ticker).info or {}
            return {
                "ticker": ticker,
                "nav_price": _parse_num(info.get("navPrice")),
                "total_assets": _parse_num(info.get("totalAssets")),
                "shares_outstanding": _parse_num(info.get("sharesOutstanding")),
            }
        except Exception as exc:
            logger.debug(f"[InstitutionalETF] yf.info note for {ticker}: {exc}")
            return {"ticker": ticker, "nav_price": None, "total_assets": None, "shares_outstanding": None}

    @classmethod
    def sync_daily_etf_flows(cls, db: Session, force: bool = False) -> Dict[str, Any]:
        universe = cls.get_universe(db)
        tickers = list(universe.keys())
        errors: List[str] = []
        t0 = time.monotonic()

        # historical_policy.py: Skip 78-ETF Yahoo download if >= 70 tickers already exist
        # for the latest completed US trading session (4-day weekend/holiday freshness window).
        if not force:
            latest_dt = db.query(func.max(EtfDailyFlow.trade_date)).scalar()
            if latest_dt is not None:
                utc_today = datetime.now(timezone.utc).date()
                age_days = (utc_today - latest_dt).days
                if age_days <= 4:
                    existing_cnt = (
                        db.query(func.count(EtfDailyFlow.etf_ticker))
                        .filter(EtfDailyFlow.trade_date == latest_dt)
                        .scalar()
                        or 0
                    )
                    if existing_cnt >= 70:
                        return {
                            "synced_count": 0,
                            "skipped_existing": int(existing_cnt),
                            "error_count": 0,
                            "errors": [],
                            "trade_date": latest_dt.isoformat(),
                            "source_status": "cached_fresh",
                            "elapsed_sec": round(time.monotonic() - t0, 3),
                        }

        # 1. Batched OHLCV download (5d for latest close, prev_close, daily_return, volume)
        try:
            px_df = yf.download(
                tickers,
                period="5d",
                interval="1d",
                progress=False,
                auto_adjust=False,
                threads=True,
            )
        except Exception as exc:
            logger.warning(f"[InstitutionalETF] Batched yf.download failed: {exc}")
            return {
                "synced_count": 0,
                "skipped_existing": 0,
                "error_count": len(tickers),
                "errors": [str(exc)],
                "trade_date": None,
                "source_status": "DATA_UNAVAILABLE",
            }

        if px_df is None or px_df.empty:
            return {
                "synced_count": 0,
                "skipped_existing": 0,
                "error_count": len(tickers),
                "errors": ["Empty OHLCV response from yfinance"],
                "trade_date": None,
                "source_status": "DATA_UNAVAILABLE",
            }

        close_df = px_df["Close"] if isinstance(px_df.columns, pd.MultiIndex) else px_df
        vol_df = px_df["Volume"] if (isinstance(px_df.columns, pd.MultiIndex) and "Volume" in px_df.columns.levels[0]) else pd.DataFrame()

        # 2. Extract latest trade_date and check append-only existing rows
        latest_idx = close_df.index[-1]
        default_trade_date: date = latest_idx.date() if hasattr(latest_idx, "date") else datetime.now(timezone.utc).date()

        # Query existing rows for latest window + prior settled row per ETF in 2 lean queries
        recent_cutoff = default_trade_date - timedelta(days=10)
        existing_same_day: Set[Tuple[str, date]] = {
            (r[0], r[1])
            for r in db.query(EtfDailyFlow.etf_ticker, EtfDailyFlow.trade_date)
            .filter(EtfDailyFlow.trade_date >= recent_cutoff)
            .all()
        }

        prior_subq = (
            db.query(
                EtfDailyFlow.etf_ticker.label("tk"),
                func.max(EtfDailyFlow.trade_date).label("max_dt"),
            )
            .filter(EtfDailyFlow.trade_date < default_trade_date)
            .group_by(EtfDailyFlow.etf_ticker)
            .subquery()
        )
        prior_rows = (
            db.query(EtfDailyFlow.etf_ticker, EtfDailyFlow.shares_outstanding)
            .join(
                prior_subq,
                (EtfDailyFlow.etf_ticker == prior_subq.c.tk)
                & (EtfDailyFlow.trade_date == prior_subq.c.max_dt),
            )
            .all()
        )
        prior_shares_map: Dict[str, Optional[float]] = {tk: sh for tk, sh in prior_rows}

        # Filter tickers needing info fetch (skip already settled dates — strictly append-only)
        need_fetch: List[Tuple[str, date, float, Optional[float], float]] = []
        skipped_existing = 0
        for tk in tickers:
            if tk not in close_df.columns:
                errors.append(f"{tk}: missing Close series")
                continue
            s_close = close_df[tk].dropna()
            if s_close.empty:
                errors.append(f"{tk}: empty Close series")
                continue
            td = s_close.index[-1].date() if hasattr(s_close.index[-1], "date") else default_trade_date
            if (tk, td) in existing_same_day:
                skipped_existing += 1
                continue
            close_px = float(s_close.iloc[-1])
            prev_px = float(s_close.iloc[-2]) if len(s_close) >= 2 else None
            daily_ret = ((close_px / prev_px) - 1.0) if (prev_px and prev_px > 0) else None
            daily_vol = 0.0
            if not vol_df.empty and tk in vol_df.columns:
                s_vol = vol_df[tk].dropna()
                if not s_vol.empty:
                    daily_vol = float(s_vol.iloc[-1])
            need_fetch.append((tk, td, close_px, daily_ret, daily_vol))

        # 3. Concurrent Ticker.info fetch for navPrice, totalAssets, sharesOutstanding
        info_map: Dict[str, Dict[str, Any]] = {}
        if need_fetch:
            with ThreadPoolExecutor(max_workers=8) as pool:
                futs = {pool.submit(cls._fetch_etf_info_one, item[0]): item[0] for item in need_fetch}
                for fut in as_completed(futs):
                    tk = futs[fut]
                    try:
                        info_map[tk] = fut.result()
                    except Exception as exc:
                        logger.debug(f"[InstitutionalETF] info worker error for {tk}: {exc}")
                        info_map[tk] = {}

        new_rows: List[EtfDailyFlow] = []
        for tk, td, close_px, daily_ret, daily_vol in need_fetch:
            meta = universe[tk]
            lev = float(meta["leverage_factor"])
            info = info_map.get(tk) or {}
            nav_px = info.get("nav_price")
            total_assets = info.get("total_assets")
            shares_out = info.get("shares_outstanding")

            # Fallback derivation strictly from observable totalAssets / navPrice (or closePrice)
            ref_px = nav_px if (nav_px and nav_px > 0) else close_px
            if (shares_out is None or shares_out <= 0) and total_assets and total_assets > 0 and ref_px > 0:
                shares_out = round(float(total_assets) / float(ref_px), 2)

            aum_usd = round(float(shares_out) * float(ref_px), 2) if (shares_out and ref_px > 0) else (
                round(float(total_assets), 2) if (total_assets and total_assets > 0) else None
            )
            prem_disc = (
                round(((close_px / nav_px) - 1.0) * 100.0, 4)
                if (nav_px and nav_px > 0)
                else None
            )

            net_flow_usd, split_flag = compute_net_flow_with_split_guard(
                shares_t=shares_out,
                shares_prev=prior_shares_map.get(tk),
                nav_t=ref_px,
                daily_volume=daily_vol,
            )
            eod_rebal = compute_leveraged_eod_rebalance(
                aum_usd=aum_usd,
                leverage_factor=lev,
                daily_return=daily_ret,
            )

            new_rows.append(
                EtfDailyFlow(
                    trade_date=td,
                    etf_ticker=tk,
                    sleeve=meta["sleeve"],
                    leverage_factor=lev,
                    close_price=round(close_px, 4),
                    nav_price=round(float(nav_px), 4) if nav_px is not None else None,
                    premium_discount_pct=prem_disc,
                    shares_outstanding=shares_out,
                    aum_usd=aum_usd,
                    net_flow_usd=net_flow_usd,
                    eod_rebalance_usd=eod_rebal,
                    split_anomaly_flag=split_flag,
                    source_provider="YFINANCE",
                )
            )

        if new_rows:
            db.add_all(new_rows)
            db.commit()

        elapsed = round(time.monotonic() - t0, 2)
        synced_total = len(new_rows) + skipped_existing
        logger.info(
            f"[InstitutionalETF] sync_daily_etf_flows done in {elapsed}s: "
            f"inserted={len(new_rows)}, skipped_existing={skipped_existing}, errors={len(errors)}"
        )
        return {
            "synced_count": synced_total,
            "inserted_count": len(new_rows),
            "skipped_existing": skipped_existing,
            "error_count": len(errors),
            "errors": errors,
            "trade_date": default_trade_date.isoformat(),
            "elapsed_sec": elapsed,
            "source_status": "LIVE" if synced_total >= 70 else ("PARTIAL" if synced_total > 0 else "DATA_UNAVAILABLE"),
        }
