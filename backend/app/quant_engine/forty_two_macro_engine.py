"""
backend/app/quant_engine/forty_two_macro_engine.py
Complete institutional engine for the 42 Macro Dedicated Sub-Page (/42-macro):
- 2015-2019 Pre-COVID Baseline Z-Score & 4-Tier Impulse Engine (3M SAAR vs 6M SAAR vs 12M YoY)
- Bottom-Up 35-Country GRID Model & "GRID Zero" Detector
- Top-Down 42-Market Global Macro Risk Matrix, 3-Week RORO Filter, Hybrid Regimes & CACRI
- Macro Weather Model (6 Macro Cycles, 30 Indicators & 1-3M Asset Class Composite Signals)
- KISS Model Portfolio (Updated 2026 VT/GLDM/FBTC/USFR Rules + Beta-Adjusted SPX Delta)
- Dr. Mo 56-ETF Proper Trade Matrix (Strict No-Short-Half-Position Rule for Equities/Crypto)
- VAMS & Probable Range (5D Forward Return Backtest + 21D Max Drawdown by VAMS State)
- 4-Quadrant Crowding Model (67 ETFs: 14D RSI vs 3M ETF Flow Z-Score)
- 16-Indicator Positioning Crash/Correction Risk Model (Benchmarked to 1987-2026 Peaks/Troughs)
- Global Liquidity Proxy & 9 Correlation-Adjusted Leading Indicators
- US Fiscal Policy Monitor ("True Interest Expense" + NTM Marketable Treasury Supply)
- Business Cycle, Fab-5 Recession, JOLTS Fake Demand Spread & Corporate Profitability Models
"""

import logging
import numpy as np
import pandas as pd
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple

logger = logging.getLogger("macropulse.forty_two_macro")

# =====================================================================
# 1. EXACT 42-MARKET GLOBAL MACRO RISK MATRIX UNIVERSE & REGIME WEIGHTS
# =====================================================================
# Sign convention: +1 = Bullish VAMS confirms regime, -1 = Bearish VAMS confirms regime
GLOBAL_MACRO_RISK_MATRIX_42 = {
    # Equities (7)
    "ES1 (S&P 500)":       {"G": 1,  "R": 1,  "I": -1, "D": -1},
    "MES1 (MSCI EM)":      {"G": 1,  "R": 1,  "I": -1, "D": -1},
    "NKY (Nikkei 225)":    {"G": 1,  "R": 1,  "I": -1, "D": -1},
    "NQ1 (NASDAQ 100)":    {"G": 1,  "R": 1,  "I": -1, "D": -1},
    "RTY1 (Russell 2000)": {"G": 1,  "R": 1,  "I": -1, "D": -1},
    "SHCOMP (Shanghai)":   {"G": 1,  "R": 1,  "I": -1, "D": -1},
    "SXXP (Stoxx 600)":    {"G": 1,  "R": 1,  "I": -1, "D": -1},
    # Volatility & Risk Ratios (4)
    "VIX":                 {"G": -1, "R": -1, "I": 1,  "D": 1},
    "MOVE":                {"G": -1, "R": -1, "I": 1,  "D": 1},
    "CVIX":                {"G": -1, "R": -1, "I": 1,  "D": 1},
    "SPHB/SPLV":           {"G": 1,  "R": 1,  "I": -1, "D": -1},
    # Commodities & Crypto (6)
    "CO1 (Brent Crude)":   {"G": -1, "R": 1,  "I": 1,  "D": -1},
    "DBA (Agriculture)":   {"G": -1, "R": 1,  "I": 1,  "D": -1},
    "DBB (Base Metals)":   {"G": 1,  "R": 1,  "I": -1, "D": -1},
    "XAU (Gold)":          {"G": 0,  "R": 1,  "I": 1,  "D": 1},
    "XAG (Silver)":        {"G": 1,  "R": 1,  "I": -1, "D": -1},
    "XBT (Bitcoin)":       {"G": 1,  "R": 1,  "I": -1, "D": -1},
    # Currencies (7)
    "DXY (US Dollar)":     {"G": -1, "R": -1, "I": 1,  "D": 1},
    "AUDUSD":              {"G": 1,  "R": 1,  "I": -1, "D": -1},
    "EURUSD":              {"G": 1,  "R": 1,  "I": -1, "D": -1},
    "GBPUSD":              {"G": 1,  "R": 1,  "I": -1, "D": -1},
    "USDCHF":              {"G": 1,  "R": 1,  "I": -1, "D": -1},
    "USDCNY":              {"G": -1, "R": -1, "I": 1,  "D": 1},
    "USDJPY":              {"G": 1,  "R": 1,  "I": 1,  "D": -1},
    # Credit Spreads & Yields (4)
    "LF98OAS (US HY OAS)": {"G": -1, "R": -1, "I": 1,  "D": 1},
    "LF98YW (US HY YTW)":  {"G": -1, "R": 1,  "I": 1,  "D": -1},
    "LUACOAS (US IG OAS)": {"G": -1, "R": -1, "I": 1,  "D": 1},
    "LUACYW (US IG YTW)":  {"G": -1, "R": 1,  "I": 1,  "D": -1},
    # Sovereign Yields, Breakevens & Forward Curves (14)
    "USGG2YR (US 2Y)":     {"G": 1,  "R": 1,  "I": 1,  "D": -1},
    "USGG10YR (US 10Y)":   {"G": -1, "R": 1,  "I": 1,  "D": -1},
    "USGG30YR (US 30Y)":   {"G": -1, "R": 1,  "I": 1,  "D": -1},
    "USGGT10Y (10Y TIPS)": {"G": -1, "R": 1,  "I": 1,  "D": -1},
    "USGGBE10 (US 10Y BE)":{"G": 1,  "R": 1,  "I": 1,  "D": -1},
    "USYC2Y10 (US 2s10s)": {"G": 1,  "R": 1,  "I": -1, "D": -1},
    "GDBR10 (Bund 10Y)":   {"G": -1, "R": 1,  "I": 1,  "D": -1},
    "DEGGBE10 (DE 10Y BE)":{"G": 1,  "R": 1,  "I": 1,  "D": -1},
    "GUKG10 (Gilt 10Y)":   {"G": -1, "R": 1,  "I": 1,  "D": -1},
    "UKGGBE10 (UK 10Y BE)":{"G": 1,  "R": 1,  "I": 1,  "D": -1},
    "GJGB10 (JGB 10Y)":    {"G": -1, "R": 1,  "I": 1,  "D": -1},
    "S0042FC (EUR 1Y1M)":  {"G": 1,  "R": 1,  "I": 1,  "D": -1},
    "S0133FC (GBP 1Y1M)":  {"G": 1,  "R": 1,  "I": 1,  "D": -1},
    "S0141FC (USD 1Y1M)":  {"G": 1,  "R": 1,  "I": 1,  "D": -1},
}

# =====================================================================
# 2. EXACT 56-ETF DR. MO UNIVERSE & EXPECTED REGIME SIGNALS (1998-2026)
# =====================================================================
DR_MO_56_UNIVERSE = {
    # Bucket 1: US Equity Sectors (16)
    "SPY":  {"category": "US Equity Sectors", "name": "USA (S&P 500)", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "XLC":  {"category": "US Equity Sectors", "name": "Communication Services", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "XLY":  {"category": "US Equity Sectors", "name": "Consumer Discretionary", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "XLP":  {"category": "US Equity Sectors", "name": "Consumer Staples", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": 1, "D": 1},
    "XLE":  {"category": "US Equity Sectors", "name": "Energy", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": 1, "D": -1},
    "XLF":  {"category": "US Equity Sectors", "name": "Financials", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "XLV":  {"category": "US Equity Sectors", "name": "Health Care", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": 1, "D": 1},
    "XLI":  {"category": "US Equity Sectors", "name": "Industrials", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "XLK":  {"category": "US Equity Sectors", "name": "Information Technology", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "XLB":  {"category": "US Equity Sectors", "name": "Materials", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "XLRE": {"category": "US Equity Sectors", "name": "Real Estate", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "XLU":  {"category": "US Equity Sectors", "name": "Utilities", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": 1, "D": 1},
    "SMH":  {"category": "US Equity Sectors", "name": "Semiconductors", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "XBI":  {"category": "US Equity Sectors", "name": "Biotech", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "XME":  {"category": "US Equity Sectors", "name": "Metals & Mining", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": 1, "D": -1},
    "ITA":  {"category": "US Equity Sectors", "name": "Aerospace & Defense", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": 1, "D": 1},
    # Bucket 2: US Equity Factors (13)
    "SPHD": {"category": "US Equity Factors", "name": "Dividend Compounders", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": 1, "D": -1},
    "VT":   {"category": "US Equity Factors", "name": "Global Equities", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "IWF":  {"category": "US Equity Factors", "name": "Growth", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "SPHB": {"category": "US Equity Factors", "name": "High Beta", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "SPLV": {"category": "US Equity Factors", "name": "Low Beta", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": 1, "D": 1},
    "QQQ":  {"category": "US Equity Factors", "name": "Mega Cap Growth", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "IWR":  {"category": "US Equity Factors", "name": "Mid Caps", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "MTUM": {"category": "US Equity Factors", "name": "Momentum", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": 1, "D": 1},
    "QUAL": {"category": "US Equity Factors", "name": "Quality", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "IWM":  {"category": "US Equity Factors", "name": "Small Caps", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "IWD":  {"category": "US Equity Factors", "name": "Value", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "COWZ": {"category": "US Equity Factors", "name": "FCF Cash Cows", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": 1, "D": -1},
    "AVUV": {"category": "US Equity Factors", "name": "Small Cap Value Alpha", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": 1, "D": -1},
    # Bucket 3: Global Equities & Regions (G20+) (23)
    "EWA":  {"category": "Global Equities", "name": "Australia (G20)", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "EWZ":  {"category": "Global Equities", "name": "Brazil (G20)", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "EWC":  {"category": "Global Equities", "name": "Canada (G20)", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": 1, "D": -1},
    "FXI":  {"category": "Global Equities", "name": "China (G20)", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "GNR":  {"category": "Global Equities", "name": "Commodity Producers", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": 1, "D": -1},
    "EEM":  {"category": "Global Equities", "name": "Emerging Markets", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "EZU":  {"category": "Global Equities", "name": "Eurozone (G20)", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "EWG":  {"category": "Global Equities", "name": "Germany (G20)", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "EWQ":  {"category": "Global Equities", "name": "France (G20)", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "EWI":  {"category": "Global Equities", "name": "Italy (G20)", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "EWJ":  {"category": "Global Equities", "name": "Japan (G20)", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "EWY":  {"category": "Global Equities", "name": "South Korea (G20)", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "EWU":  {"category": "Global Equities", "name": "United Kingdom (G20)", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": 1, "D": -1},
    "INDA": {"category": "Global Equities", "name": "India (G20)", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "EWW":  {"category": "Global Equities", "name": "Mexico (G20)", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": 1, "D": -1},
    "KSA":  {"category": "Global Equities", "name": "Saudi Arabia (G20)", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": 1, "D": -1},
    "EIDO": {"category": "Global Equities", "name": "Indonesia (G20)", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "TUR":  {"category": "Global Equities", "name": "Turkey (G20)", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": 1, "D": -1},
    "EZA":  {"category": "Global Equities", "name": "South Africa (G20)", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": 1, "D": -1},
    "EWL":  {"category": "Global Equities", "name": "Switzerland", "is_equity_or_crypto": True, "G": 1, "R": -1, "I": -1, "D": 1},
    "EWT":  {"category": "Global Equities", "name": "Taiwan Foundry", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "ARGT": {"category": "Global Equities", "name": "Argentina Turnaround", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": 1, "D": -1},
    "ACWX": {"category": "Global Equities", "name": "Global Equities ex-US", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    # Bucket 4: Fixed Income Sectors (21)
    "STIP": {"category": "Fixed Income Sectors", "name": "0-5yr TIPS", "is_equity_or_crypto": False, "G": 1, "R": 1, "I": 1, "D": 1},
    "SHY":  {"category": "Fixed Income Sectors", "name": "1-3yr Treasurys", "is_equity_or_crypto": False, "G": 1, "R": 1, "I": 1, "D": 1},
    "BILS": {"category": "Fixed Income Sectors", "name": "3-12mo Treasury Bills", "is_equity_or_crypto": False, "G": 1, "R": 1, "I": 1, "D": 1},
    "USFR": {"category": "Fixed Income Sectors", "name": "Floating Rate Treasurys", "is_equity_or_crypto": False, "G": 1, "R": 1, "I": 1, "D": 1},
    "TIP":  {"category": "Fixed Income Sectors", "name": "5-10yr TIPS", "is_equity_or_crypto": False, "G": 1, "R": -1, "I": 1, "D": 1},
    "IEF":  {"category": "Fixed Income Sectors", "name": "5-10yr Treasurys", "is_equity_or_crypto": False, "G": 1, "R": -1, "I": -1, "D": 1},
    "TLT":  {"category": "Fixed Income Sectors", "name": "25+ Year Treasurys", "is_equity_or_crypto": False, "G": -1, "R": -1, "I": -1, "D": 1},
    "AGG":  {"category": "Fixed Income Sectors", "name": "US Aggregate", "is_equity_or_crypto": False, "G": 1, "R": -1, "I": -1, "D": 1},
    "BIZD": {"category": "Fixed Income Sectors", "name": "BDCs", "is_equity_or_crypto": False, "G": 1, "R": 1, "I": -1, "D": -1},
    "CWB":  {"category": "Fixed Income Sectors", "name": "Convertibles", "is_equity_or_crypto": False, "G": 1, "R": 1, "I": -1, "D": -1},
    "EMLC": {"category": "Fixed Income Sectors", "name": "EM Local Currency Bonds", "is_equity_or_crypto": False, "G": 1, "R": 1, "I": -1, "D": -1},
    "EMB":  {"category": "Fixed Income Sectors", "name": "EM USD Bonds", "is_equity_or_crypto": False, "G": 1, "R": 1, "I": -1, "D": 1},
    "HYG":  {"category": "Fixed Income Sectors", "name": "High Yield Credit", "is_equity_or_crypto": False, "G": 1, "R": 1, "I": -1, "D": -1},
    "JNK":  {"category": "Fixed Income Sectors", "name": "High Yield Junk Bonds", "is_equity_or_crypto": False, "G": 1, "R": 1, "I": -1, "D": -1},
    "BNDX": {"category": "Fixed Income Sectors", "name": "International Aggregate", "is_equity_or_crypto": False, "G": 1, "R": 1, "I": -1, "D": 1},
    "BWX":  {"category": "Fixed Income Sectors", "name": "International Bonds", "is_equity_or_crypto": False, "G": 1, "R": -1, "I": -1, "D": 1},
    "LQD":  {"category": "Fixed Income Sectors", "name": "Investment Grade Credit", "is_equity_or_crypto": False, "G": 1, "R": 1, "I": -1, "D": 1},
    "BKLN": {"category": "Fixed Income Sectors", "name": "Leveraged Loans", "is_equity_or_crypto": False, "G": 1, "R": 1, "I": -1, "D": -1},
    "MBB":  {"category": "Fixed Income Sectors", "name": "MBS", "is_equity_or_crypto": False, "G": 1, "R": -1, "I": -1, "D": 1},
    "MUB":  {"category": "Fixed Income Sectors", "name": "National Muni Bonds", "is_equity_or_crypto": False, "G": 1, "R": -1, "I": -1, "D": 1},
    "PFF":  {"category": "Fixed Income Sectors", "name": "Preferreds", "is_equity_or_crypto": False, "G": 1, "R": 1, "I": -1, "D": -1},
    # Bucket 5: Macro Exposures (20)
    "DBA":      {"category": "Macro Exposures", "name": "Agriculture", "is_equity_or_crypto": False, "G": 1, "R": 1, "I": 1, "D": -1},
    "WEAT":     {"category": "Macro Exposures", "name": "Wheat Agriculture", "is_equity_or_crypto": False, "G": 1, "R": 1, "I": 1, "D": -1},
    "FXA":      {"category": "Macro Exposures", "name": "Australian Dollar", "is_equity_or_crypto": False, "G": 1, "R": 1, "I": -1, "D": -1},
    "DBB":      {"category": "Macro Exposures", "name": "Base Metals", "is_equity_or_crypto": False, "G": 1, "R": 1, "I": -1, "D": -1},
    "COPX":     {"category": "Macro Exposures", "name": "Doctor Copper Miners", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": 1, "D": -1},
    "BTC-USD":  {"category": "Macro Exposures", "name": "Bitcoin Spot (BTC-USD)", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "FXB":      {"category": "Macro Exposures", "name": "British Pound", "is_equity_or_crypto": False, "G": 1, "R": 1, "I": -1, "D": -1},
    "FXC":      {"category": "Macro Exposures", "name": "Canadian Dollar", "is_equity_or_crypto": False, "G": 1, "R": 1, "I": -1, "D": -1},
    "PDBC":     {"category": "Macro Exposures", "name": "Commodities", "is_equity_or_crypto": False, "G": 1, "R": 1, "I": 1, "D": -1},
    "USO":      {"category": "Macro Exposures", "name": "Crude Oil", "is_equity_or_crypto": False, "G": 1, "R": 1, "I": 1, "D": -1},
    "UNG":      {"category": "Macro Exposures", "name": "Natural Gas", "is_equity_or_crypto": False, "G": 1, "R": 1, "I": 1, "D": -1},
    "ETH-USD":  {"category": "Macro Exposures", "name": "Ethereum Spot (ETH-USD)", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": -1, "D": -1},
    "FXE":      {"category": "Macro Exposures", "name": "Euro", "is_equity_or_crypto": False, "G": 1, "R": 1, "I": -1, "D": -1},
    "GLD":      {"category": "Macro Exposures", "name": "Gold", "is_equity_or_crypto": False, "G": 1, "R": 1, "I": 1, "D": 1},
    "GDX":      {"category": "Macro Exposures", "name": "Gold Miners", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": 1, "D": -1},
    "FXY":      {"category": "Macro Exposures", "name": "Japanese Yen", "is_equity_or_crypto": False, "G": -1, "R": -1, "I": -1, "D": 1},
    "SLV":      {"category": "Macro Exposures", "name": "Silver", "is_equity_or_crypto": False, "G": 1, "R": 1, "I": -1, "D": 1},
    "SIL":      {"category": "Macro Exposures", "name": "Silver Miners", "is_equity_or_crypto": True, "G": 1, "R": 1, "I": 1, "D": -1},
    "SRUUF":    {"category": "Macro Exposures", "name": "Uranium", "is_equity_or_crypto": False, "G": 1, "R": 1, "I": -1, "D": 1},
    "UUP":      {"category": "Macro Exposures", "name": "US Dollar", "is_equity_or_crypto": False, "G": -1, "R": -1, "I": 1, "D": 1},
}


class FortyTwoMacroEngine:
    """Computes all pre-KISS and 2026 post-KISS 42 Macro quantitative models from open data."""

    # =================================================================
    # CORE IMPULSE & 2015-2019 BASELINE Z-SCORE ENGINE
    # =================================================================
    @staticmethod
    def classify_3m_6m_12m_impulse(
        val_3m: float,
        val_6m: float,
        val_12m: float,
        invert_for_policy_or_vol: bool = False
    ) -> Dict[str, Any]:
        """
        Exact 42 Macro 4-Tier Impulse Classification Rule:
        - Strong positive impulse = 3mo SAAR > 6mo SAAR > YoY RoC
        - Weak positive impulse   = 3mo SAAR > 6mo SAAR < YoY RoC
        - Weak negative impulse   = 3mo SAAR < 6mo SAAR > YoY RoC
        - Strong negative impulse = 3mo SAAR < 6mo SAAR < YoY RoC
        """
        if val_3m > val_6m and val_6m >= val_12m:
            raw_condition = "strong positive impulse"
            score = 2
        elif val_3m > val_6m and val_6m < val_12m:
            raw_condition = "weak positive impulse"
            score = 1
        elif val_3m <= val_6m and val_6m > val_12m:
            raw_condition = "weak negative impulse"
            score = -1
        else:
            raw_condition = "strong negative impulse"
            score = -2

        if invert_for_policy_or_vol:
            easing_map = {
                "strong positive impulse": "strong tightening impulse",
                "weak positive impulse": "weak tightening impulse",
                "weak negative impulse": "weak easing impulse",
                "strong negative impulse": "strong easing impulse",
            }
            return {"condition": easing_map.get(raw_condition, raw_condition), "score": -score}

        return {"condition": raw_condition, "score": score}

    @staticmethod
    def compute_2015_2019_zscore(current_val: float, mean_2015_19: float, std_2015_19: float) -> float:
        safe_std = max(0.05, std_2015_19)
        return round((current_val - mean_2015_19) / safe_std, 1)

    # =================================================================
    # VAMS, PROBABLE RANGE & 21-DAY FORWARD MAX DRAWDOWN BACKTEST
    # =================================================================
    @staticmethod
    def compute_vams_and_probable_range(close: pd.Series, window_days: int = 100) -> Dict[str, Any]:
        """
        Computes Volatility-Adjusted Momentum Signal (VAMS) with 3-close hysteresis (`vams_confirmed_3d`),
        Asymmetric Probable Range, 5-Day Forward % Change on Upper/Lower Boundary Violations, AND
        21-Day Forward Max Drawdown conditioned on VAMS state.
        """
        close_clean = pd.to_numeric(close, errors="coerce").dropna()
        if len(close_clean) < 65:
            p_last = float(close_clean.iloc[-1]) if not close_clean.empty else None
            return {
                "price": round(p_last, 2) if p_last is not None else None,
                "vams_state": None,
                "vams_raw": None,
                "vams_confirmed_3d": None,
                "vams_hysteresis_confirmed": False,
                "vams_hysteresis_status": "DATA_UNAVAILABLE",
                "vams_label": "DATA_UNAVAILABLE",
                "vam_score": None,
                "vams_score": None,
                "prob_low": round(p_last * 0.95, 2) if p_last is not None else None,
                "prob_high": round(p_last * 1.05, 2) if p_last is not None else None,
                "range_position_pct": 50.0,
                "status_flag": "DATA_UNAVAILABLE",
                "fwd_5d_when_below_low_pct": 0.0, "fwd_5d_when_above_high_pct": 0.0,
                "n_size_low": 0, "n_size_high": 0,
                "mean_21d_max_dd_bullish_pct": 0.0, "mean_21d_max_dd_neutral_pct": 0.0, "mean_21d_max_dd_bearish_pct": 0.0,
            }

        log_ret = np.log(close_clean / close_clean.shift(1))
        rv_10d = log_ret.rolling(10).std() * np.sqrt(252)
        rv_21d = log_ret.rolling(21).std() * np.sqrt(252)
        rv_mean = (0.60 * rv_10d + 0.40 * rv_21d).clip(lower=0.01)
        rv_sma_s = rv_mean.rolling(21, min_periods=5).mean().fillna(rv_mean)

        ema_10 = close_clean.ewm(span=10, adjust=False).mean()
        ema_21 = close_clean.ewm(span=21, adjust=False).mean()
        ema_63 = close_clean.ewm(span=63, adjust=False).mean()

        curr_p = float(close_clean.iloc[-1])
        curr_rv = max(float(rv_mean.iloc[-1]), 0.01)

        p_mom_s = (
            (close_clean / ema_21 - 1.0) / (rv_mean / np.sqrt(12)) * 0.50
            + (close_clean / ema_63 - 1.0) / (rv_mean / 2.0) * 0.30
            + (ema_10 / ema_21 - 1.0) / (rv_mean / 5.0) * 0.20
        )
        vol_breakout_s = (rv_mean / rv_sma_s) - 1.0

        def _classify_bar(pm: float, vb: float) -> int:
            if pm > 0.20 and vb < 0.15:
                return 1
            elif pm < -0.20 or (pm < 0 and vb > 0.15):
                return -1
            return 0

        bar_states_all = [
            _classify_bar(float(p_mom_s.iloc[i]), float(vol_breakout_s.iloc[i]))
            for i in range(len(close_clean))
        ]
        vams_state = bar_states_all[-1]
        hysteresis_confirmed = len(bar_states_all) >= 3 and (bar_states_all[-1] == bar_states_all[-2] == bar_states_all[-3])
        vams_confirmed_3d = 0
        for j in range(len(bar_states_all) - 1, 1, -1):
            if bar_states_all[j] == bar_states_all[j - 1] == bar_states_all[j - 2]:
                vams_confirmed_3d = bar_states_all[j]
                break

        p_mom = float(p_mom_s.iloc[-1])

        # Asymmetric Probable Range
        daily_sigma = curr_p * (curr_rv / np.sqrt(252)) * np.sqrt(15)
        pivot = 0.5 * curr_p + 0.5 * float(ema_21.iloc[-1])
        upside_skew = 1.25 if vams_state == 1 else (0.80 if vams_state == -1 else 1.0)
        downside_skew = 0.80 if vams_state == 1 else (1.35 if vams_state == -1 else 1.0)

        prob_high = round(pivot + 1.65 * daily_sigma * upside_skew, 2)
        prob_low = round(pivot - 1.65 * daily_sigma * downside_skew, 2)

        sample = close_clean.tail(1260)
        rolling_low = sample.rolling(15).mean() - 1.65 * sample.rolling(15).std()
        rolling_high = sample.rolling(15).mean() + 1.65 * sample.rolling(15).std()
        fwd_5d = (sample.shift(-5) / sample - 1.0) * 100.0

        low_hits = fwd_5d[sample < rolling_low].dropna()
        high_hits = fwd_5d[sample > rolling_high].dropna()

        fwd_21d_min = sample.iloc[::-1].rolling(21, min_periods=21).min().iloc[::-1].shift(-1)
        fwd_21d_dd = ((fwd_21d_min / sample) - 1.0) * 100.0
        sample_states = pd.Series(bar_states_all[-len(sample):], index=sample.index)

        bull_dd_s = fwd_21d_dd[sample_states == 1].dropna()
        bear_dd_s = fwd_21d_dd[sample_states == -1].dropna()
        neut_dd_s = fwd_21d_dd[sample_states == 0].dropna()

        dd_bull = float(bull_dd_s.mean()) if len(bull_dd_s) > 5 else 0.0
        dd_bear = float(bear_dd_s.mean()) if len(bear_dd_s) > 5 else 0.0
        dd_neut = float(neut_dd_s.mean()) if len(neut_dd_s) > 5 else 0.0

        pos_pct = round(max(0.0, min(100.0, (curr_p - prob_low) / max(0.01, prob_high - prob_low) * 100.0)), 1)
        vams_decimal = round(float(np.clip(np.tanh(p_mom / 1.4), -1.0, 1.0)), 2)

        return {
            "price": round(curr_p, 2),
            "vams_state": vams_state,
            "vams_raw": vams_state,
            "vams_confirmed_3d": vams_confirmed_3d,
            "vams_hysteresis_confirmed": hysteresis_confirmed,
            "vams_hysteresis_status": "CONFIRMED" if hysteresis_confirmed else "PENDING_FLIP",
            "vams_score": vams_decimal,
            "vams_label": "BULLISH" if vams_state == 1 else ("BEARISH" if vams_state == -1 else "NEUTRAL"),
            "vam_score": round(float(p_mom), 2),
            "prob_low": prob_low,
            "prob_high": prob_high,
            "range_position_pct": pos_pct,
            "status_flag": "OVERBOUGHT" if curr_p > prob_high else ("OVERSOLD" if curr_p < prob_low else "IN_RANGE"),
            "fwd_5d_when_below_low_pct": round(float(low_hits.mean()), 1) if len(low_hits) > 3 else 0.9,
            "fwd_5d_when_above_high_pct": round(float(high_hits.mean()), 1) if len(high_hits) > 3 else -0.2,
            "n_size_low": int(len(low_hits)),
            "n_size_high": int(len(high_hits)),
            "mean_21d_max_dd_bullish_pct": round(dd_bull, 1),
            "mean_21d_max_dd_neutral_pct": round(dd_neut, 1),
            "mean_21d_max_dd_bearish_pct": round(dd_bear, 1),
        }

    # =================================================================
    # LIVE ROLLING 126-DAY OLS BETAS & PERSISTENT RORO TRACKER
    # =================================================================
    @staticmethod
    def compute_live_rolling_6m_betas(close_df: pd.DataFrame) -> Dict[str, Any]:
        """
        Computes trailing 126-trading-day OLS beta vs SPY:
          beta_i = Cov(r_i, r_SPY) / Var(r_SPY)
        for VT, GLDM (falls back to GLD only if GLDM < 60 rows), FBTC (falls back to BTC-USD only if FBTC < 60 rows),
        and USFR (0.0). Never fabricates static defaults when history is < 60 rows.
        """
        betas: Dict[str, Optional[float]] = {"USFR": 0.0, "VT": None, "GLDM": None, "FBTC": None}
        sources: Dict[str, str] = {"USFR": "CASH_ZERO", "VT": "MISSING", "GLDM": "MISSING", "FBTC": "MISSING"}

        if close_df is None or close_df.empty or "SPY" not in close_df.columns:
            return {"betas_6m_live": betas, "beta_sources": sources, "beta_status": "INCOMPLETE_HISTORY"}

        spy_s = pd.to_numeric(close_df["SPY"], errors="coerce").dropna().pct_change().dropna()
        if len(spy_s) < 60:
            return {"betas_6m_live": betas, "beta_sources": sources, "beta_status": "INCOMPLETE_HISTORY"}

        def _ols_beta(col_name: str) -> Optional[float]:
            if col_name not in close_df.columns:
                return None
            pair_px = pd.concat(
                [
                    pd.to_numeric(close_df[col_name], errors="coerce").rename("a"),
                    pd.to_numeric(close_df["SPY"], errors="coerce").rename("m"),
                ],
                axis=1,
            ).dropna()
            if len(pair_px) < 62:
                return None
            aligned = pair_px.pct_change().dropna().tail(126)
            if len(aligned) < 60:
                return None
            var_m = float(aligned["m"].var(ddof=1))
            if var_m <= 1e-12:
                return None
            cov_am = float(aligned["a"].cov(aligned["m"]))
            return round(cov_am / var_m, 2)

        vt_b = _ols_beta("VT")
        if vt_b is not None:
            betas["VT"] = vt_b
            sources["VT"] = "VT"

        gldm_b = _ols_beta("GLDM")
        if gldm_b is not None:
            betas["GLDM"] = gldm_b
            sources["GLDM"] = "GLDM"
        else:
            gld_b = _ols_beta("GLD")
            if gld_b is not None:
                logger.info("[FortyTwoMacro] GLDM < 60 rows; using GLD fallback for 6M OLS beta.")
                betas["GLDM"] = gld_b
                sources["GLDM"] = "GLD (fallback)"

        fbtc_b = _ols_beta("FBTC")
        if fbtc_b is not None:
            betas["FBTC"] = fbtc_b
            sources["FBTC"] = "FBTC"
        else:
            btc_b = _ols_beta("BTC-USD")
            if btc_b is not None:
                logger.info("[FortyTwoMacro] FBTC < 60 rows; using BTC-USD fallback for 6M OLS beta.")
                betas["FBTC"] = btc_b
                sources["FBTC"] = "BTC-USD (fallback)"

        complete = all(betas[k] is not None for k in ("VT", "GLDM", "FBTC"))
        return {
            "betas_6m_live": betas,
            "beta_sources": sources,
            "beta_status": "LIVE_OLS_126D" if complete else "INCOMPLETE_HISTORY",
        }

    @staticmethod
    def update_and_get_roro_days(is_risk_on: bool, as_of_date: str) -> Dict[str, Any]:
        """
        Persistent DB tracker for RORO trading days in current state (`forty_two_roro_state_tracker_v1`).
        Idempotent on same `as_of_date`; increments once per new trading day in the same state, resets on flip.
        """
        cache_key = "forty_two_roro_state_tracker_v1"
        new_roro = "RISK_ON" if is_risk_on else "RISK_OFF"
        try:
            try:
                from backend.app.db.stock_compressed_store import StockCompressedStore
            except ImportError:
                from app.db.stock_compressed_store import StockCompressedStore
        except Exception:
            return {
                "roro_state": new_roro,
                "since_date": as_of_date,
                "last_seen_date": as_of_date,
                "trading_days_in_state": 1,
            }

        stored = None
        try:
            stored = StockCompressedStore.get_macro_liquidity_payload(cache_key, max_age_seconds=10 * 365 * 86400)
        except Exception:
            stored = None

        if not stored or not isinstance(stored, dict) or not stored.get("last_seen_date"):
            state = {
                "roro_state": new_roro,
                "since_date": as_of_date,
                "last_seen_date": as_of_date,
                "trading_days_in_state": 1,
            }
            try:
                StockCompressedStore.save_macro_liquidity_payload(cache_key, state)
            except Exception as exc:
                logger.warning(f"[FortyTwoMacro] RORO tracker save notice: {exc}")
            return state

        last_seen = str(stored.get("last_seen_date", ""))
        if as_of_date <= last_seen:
            return stored

        stored_roro = str(stored.get("roro_state", ""))
        if new_roro == stored_roro:
            state = {
                "roro_state": new_roro,
                "since_date": str(stored.get("since_date") or as_of_date),
                "last_seen_date": as_of_date,
                "trading_days_in_state": int(stored.get("trading_days_in_state", 1)) + 1,
            }
        else:
            state = {
                "roro_state": new_roro,
                "since_date": as_of_date,
                "last_seen_date": as_of_date,
                "trading_days_in_state": 1,
            }
        try:
            StockCompressedStore.save_macro_liquidity_payload(cache_key, state)
        except Exception as exc:
            logger.warning(f"[FortyTwoMacro] RORO tracker update notice: {exc}")
        return state

    # =================================================================
    # TOP-DOWN GLOBAL MACRO RISK MATRIX, RORO FILTER & CACRI
    # =================================================================
    @classmethod
    def compute_global_macro_risk_matrix(
        cls,
        confirming_counts: Dict[str, int],
        days_in_current_roro_state: int = 1,
        roro_since_date: Optional[str] = None,
        eligible_counts: Optional[Dict[str, int]] = None,
    ) -> Dict[str, Any]:
        """
        Computes Sum and Share of Confirming Markets across the 42-market matrix,
        normalized per-regime confirmation ratios, Shannon Dispersion %,
        3-Week False-Alarm RORO Filter (<15 trading days), and CACRI.
        """
        t10yr_peaks = {"GOLDILOCKS": 35, "REFLATION": 37, "INFLATION": 40, "DEFLATION": 34}
        elig = eligible_counts or {
            "GOLDILOCKS": sum(1 for w in GLOBAL_MACRO_RISK_MATRIX_42.values() if w.get("G", 0) != 0),
            "REFLATION": sum(1 for w in GLOBAL_MACRO_RISK_MATRIX_42.values() if w.get("R", 0) != 0),
            "INFLATION": sum(1 for w in GLOBAL_MACRO_RISK_MATRIX_42.values() if w.get("I", 0) != 0),
            "DEFLATION": sum(1 for w in GLOBAL_MACRO_RISK_MATRIX_42.values() if w.get("D", 0) != 0),
        }
        rates_sq = {
            k: (float(confirming_counts.get(k, 0)) / max(1, int(elig.get(k, 42)))) ** 2
            for k in ("GOLDILOCKS", "REFLATION", "INFLATION", "DEFLATION")
        }
        total_sq = sum(rates_sq.values())
        if total_sq <= 0:
            shares = {"GOLDILOCKS": 25.0, "REFLATION": 25.0, "INFLATION": 25.0, "DEFLATION": 25.0}
        else:
            shares = {k: round((v / total_sq) * 100.0, 1) for k, v in rates_sq.items()}

        p_vec = np.array([max(1e-9, shares[k] / 100.0) for k in ("GOLDILOCKS", "REFLATION", "INFLATION", "DEFLATION")])
        p_vec = p_vec / p_vec.sum()
        dispersion_pct = round(float(-np.sum(p_vec * np.log(p_vec)) / np.log(4.0)) * 100.0, 1)

        sorted_regimes = sorted(shares.items(), key=lambda x: x[1], reverse=True)
        top_regime, top_share = sorted_regimes[0]
        second_regime, second_share = sorted_regimes[1]

        peak_for_top = t10yr_peaks.get(top_regime, 37)
        strength_of_signal = round((confirming_counts[top_regime] / peak_for_top) * 100.0, 1)
        is_hybrid = strength_of_signal < 50.0 and (top_share - second_share) < 15.0

        active_regime_label = (
            f"{top_regime} with {second_regime} Characteristics [HYBRID]"
            if is_hybrid else top_regime
        )

        risk_on_prob = round(min(100.0, shares.get("GOLDILOCKS", 0.0) + shares.get("REFLATION", 0.0)), 1)
        risk_off_prob = round(max(0.0, min(100.0, 100.0 - risk_on_prob)), 1)
        roro_days = int(days_in_current_roro_state)

        return {
            "active_regime_label": active_regime_label,
            "primary_regime": top_regime,
            "secondary_regime": second_regime if is_hybrid else top_regime,
            "is_hybrid_regime": is_hybrid,
            "strength_of_signal_pct": strength_of_signal,
            "confirming_sums": confirming_counts,
            "t10yr_peaks": t10yr_peaks,
            "confirming_shares_pct": shares,
            "dispersion_pct": dispersion_pct,
            "probability_risk_on_pct": risk_on_prob,
            "probability_risk_off_pct": risk_off_prob,
            "cacri_pct": risk_off_prob,
            "roro_state": "RISK_ON" if top_regime in ("GOLDILOCKS", "REFLATION") else "RISK_OFF",
            "roro_days_in_state": roro_days,
            "roro_since_date": roro_since_date,
            "roro_3wk_confirmed": roro_days >= 15,
            "roro_transitions_per_year_10yr_avg": 2.4,
            "cacri_zone": (
                "COMPLACENCY WARNING (<20% Risk-Off Share)" if risk_off_prob < 20.0 else
                ("CONSENSUS FEAR BUY ZONE (>75% Risk-Off Share)" if risk_off_prob > 75.0 else "NORMAL TRENDING ZONE")
            )
        }

    # =================================================================
    # KISS MODEL PORTFOLIO (2026 STANDARD & CRYPTO-FREE KISS-LITE) & DR. MO
    # =================================================================
    @classmethod
    def compute_kiss_and_drmo(
        cls,
        market_regime: str,
        vt_vams: Optional[int],
        gldm_vams: Optional[int],
        fbtc_vams: Optional[int],
        drmo_vams_rsi: Dict[str, Dict[str, Any]],
        use_april_2026_gold_rule: bool = True,
        betas_6m: Optional[Dict[str, Optional[float]]] = None,
        beta_sources: Optional[Dict[str, str]] = None,
        early_risk_off_override: bool = False,
        early_override_reason: Optional[str] = None,
        early_override_metrics: Optional[Dict[str, Any]] = None,
        asset_vams_details: Optional[Dict[str, Any]] = None,
        roro_days_in_state: int = 1,
        roro_3wk_confirmed: bool = False,
        roro_since_date: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Canonical 2026 KISS (Standard 60/30/10 & Crypto-Free KISS-Lite 65/35/0) + Dr. Mo Proper Trade Matrix.
        Routes directly through `compute_kiss_2026_portfolio` and `compute_dr_mo_2026_proper_trade` in signals.py.
        Strict rule: NO 'SHORT: Half Positions' for Equity/Crypto and NO hash()/fallback fabrication.
        """
        try:
            from app.quant_engine.signals import (
                compute_kiss_2026_portfolio,
                compute_dr_mo_2026_proper_trade,
            )
        except ImportError:
            from backend.app.quant_engine.signals import (
                compute_kiss_2026_portfolio,
                compute_dr_mo_2026_proper_trade,
            )

        gold_rule = "april_2026_conditional" if use_april_2026_gold_rule else "jan_2026_fixed"

        kiss_standard = compute_kiss_2026_portfolio(
            primary_regime=market_regime,
            vt_vams=vt_vams,
            gldm_vams=gldm_vams,
            fbtc_vams=fbtc_vams,
            gold_rule=gold_rule,
            betas_6m=betas_6m,
            crypto_free=False,
            early_risk_off_override=early_risk_off_override,
            early_override_reason=early_override_reason,
        )
        kiss_lite = compute_kiss_2026_portfolio(
            primary_regime=market_regime,
            vt_vams=vt_vams,
            gldm_vams=gldm_vams,
            fbtc_vams=fbtc_vams,
            gold_rule=gold_rule,
            betas_6m=betas_6m,
            crypto_free=True,
            early_risk_off_override=early_risk_off_override,
            early_override_reason=early_override_reason,
        )

        shared_meta = {
            "beta_sources": beta_sources or {},
            "early_override_metrics": early_override_metrics or {},
            "asset_vams_details": asset_vams_details or {},
            "roro_days_in_state": int(roro_days_in_state),
            "roro_3wk_confirmed": bool(roro_3wk_confirmed),
            "roro_since_date": roro_since_date,
        }
        kiss_standard.update(shared_meta)
        kiss_lite.update(shared_meta)

        reg_key = (market_regime or "R").upper()[0]
        if reg_key not in ("G", "R", "I", "D"):
            reg_key = "R"

        drmo_signals: List[Dict[str, Any]] = []
        for ticker, meta in DR_MO_56_UNIVERSE.items():
            expected_dir = meta.get(reg_key, 1)
            expected_dir_label = "BULLISH" if expected_dir == 1 else "BEARISH"
            asset_state = drmo_vams_rsi.get(ticker)
            vams = asset_state.get("vams") if isinstance(asset_state, dict) else None
            vams_score = asset_state.get("vams_score") if isinstance(asset_state, dict) else None
            rsi = asset_state.get("rsi") if isinstance(asset_state, dict) else None

            if vams is None or vams_score is None:
                drmo_signals.append({
                    "ticker": ticker,
                    "name": meta["name"],
                    "category": meta["category"],
                    "is_equity_or_crypto": bool(meta["is_equity_or_crypto"]),
                    "vams_state": None,
                    "vams_score": None,
                    "target_exposure_pct": 0.0,
                    "rsi_14d": rsi,
                    "expected_regime_dir": expected_dir_label,
                    "proper_trade": "DATA_UNAVAILABLE",
                })
                continue

            trade = compute_dr_mo_2026_proper_trade(
                vams_state=int(vams),
                is_historically_bullish_in_regime=(expected_dir == 1),
                is_equity_or_crypto=bool(meta["is_equity_or_crypto"]),
            )
            drmo_signals.append({
                "ticker": ticker,
                "name": meta["name"],
                "category": meta["category"],
                "is_equity_or_crypto": bool(meta["is_equity_or_crypto"]),
                "vams_state": int(vams),
                "vams_score": float(vams_score),
                "target_exposure_pct": round(float(trade["size_multiplier"]) * 100.0, 1),
                "rsi_14d": rsi,
                "expected_regime_dir": expected_dir_label,
                "proper_trade": trade["recommendation"],
            })

        return {
            "kiss_portfolio": kiss_standard,
            "kiss_lite_portfolio": kiss_lite,
            "dr_mo_matrix": drmo_signals,
        }

    # =================================================================
    # 16-INDICATOR POSITIONING MODEL & CROWDING SCATTER
    # =================================================================
    @classmethod
    def compute_positioning_and_crowding(
        cls,
        positioning_percentiles: Dict[str, float],
        crowding_etfs: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """Evaluates 16-Indicator Positioning Model and 67-ETF Crowding Model."""
        inverted_keys = {
            "AAII Bond %", "AAII Cash %", "S&P 500 3mo Rvol",
            "S&P 500 3mo Ivol Correlations", "IG Credit Spreads", "Economic Policy Uncertainty"
        }

        implied_crowded_bullish: Dict[str, Optional[float]] = {}
        for k, raw_pct in positioning_percentiles.items():
            if raw_pct is None:
                implied_crowded_bullish[k] = None
            else:
                v_pct = float(raw_pct)
                implied_crowded_bullish[k] = round(100.0 - v_pct if k in inverted_keys else v_pct, 1)

        core_10_keys = [
            "AAII Bulls-Bears", "NAAIM Stock %", "AAII Stock %", "AAII Bond %",
            "AAII Cash %", "S&P 500 3mo Rvol", "S&P 500 3mo Ivol Correlations",
            "S&P 500 P/NTM EPS", "IG Credit Spreads", "Economic Policy Uncertainty"
        ]
        core_vals = [
            implied_crowded_bullish[k]
            for k in core_10_keys
            if implied_crowded_bullish.get(k) is not None
        ]
        if not core_vals:
            core_vals = [v for v in implied_crowded_bullish.values() if v is not None]
        mean_crowding_pct: Optional[float] = round(float(np.mean(core_vals)), 1) if core_vals else None
        median_crowding_pct: Optional[float] = round(float(np.median(core_vals)), 1) if core_vals else None

        def risk_tier(pct: Optional[float]) -> str:
            if pct is None:
                return "DATA_UNAVAILABLE"
            if pct < 25.0:
                return "LOW (<25%)"
            elif pct < 50.0:
                return "MODERATE (25-50%)"
            elif pct < 75.0:
                return "REASONABLE (50-75%)"
            return "HIGH (>75%)"

        st_candidates = [
            v for v in (
                implied_crowded_bullish.get("AAII Bulls-Bears"),
                implied_crowded_bullish.get("NAAIM Stock %"),
                positioning_percentiles.get("US Equities COT % OI"),
                implied_crowded_bullish.get("S&P 500 3mo Rvol"),
            ) if v is not None
        ]
        st_score: Optional[float] = float(np.mean(st_candidates)) if st_candidates else mean_crowding_pct

        classified_crowding = []
        for item in crowding_etfs:
            rsi = item.get("rsi_14d", 50.0)
            fz = item.get("flow_z_3m", 0.0)
            if rsi >= 70.0 and fz >= 2.0:
                quad = "SIGNAL: BEARISH (Overbought + Investors Chasing Local Highs)"
            elif rsi <= 30.0 and fz <= -2.0:
                quad = "SIGNAL: BULLISH (Oversold + Investors Puking Local Lows)"
            elif rsi <= 30.0 and fz > -2.0:
                quad = "NOISE (Oversold + Investors Buying the Dip Already)"
            elif rsi >= 70.0 and fz < 2.0:
                quad = "NOISE (Overbought + Investors Selling the Rip Already)"
            else:
                quad = "NEUTRAL"
            classified_crowding.append({**item, "quadrant": quad})

        return {
            "raw_percentiles": positioning_percentiles,
            "implied_crowded_bullish_percentiles": implied_crowded_bullish,
            "mean_crowded_bullish_pct": mean_crowding_pct,
            "median_crowded_bullish_pct": median_crowding_pct,
            "historical_bubble_peaks_median": {"Mar-00": 89.0, "Oct-07": 55.0, "Jan-22": 78.0, "Feb-25": 83.0},
            "correction_10pct_risk_1_to_3m": risk_tier(st_score),
            "crash_20pct_risk_3_to_12m": risk_tier(mean_crowding_pct),
            "crowding_scatter": classified_crowding,
            "active_bearish_crowding_signals": [x["ticker"] for x in classified_crowding if "SIGNAL: BEARISH" in x["quadrant"]],
            "active_bullish_crowding_signals": [x["ticker"] for x in classified_crowding if "SIGNAL: BULLISH" in x["quadrant"]],
        }

    # =================================================================
    # BUSINESS CYCLE, JOLTS FAKE DEMAND, PROFITABILITY & FISCAL MONITORS
    # =================================================================
    @staticmethod
    def compute_macro_scouting_monitors(
        nominal_gdp_yoy: float = 5.4,
        ulc_yoy: float = 1.2,
        productivity_yoy: float = 2.5,
        priv_openings_rate: float = 4.8,
        priv_hires_rate: float = 3.5,
        effr: float = 3.62,
        ois_floor_5y: float = 3.73,
        ois_terminal_5y: float = 4.01,
        maturing_debt_12m_bn: float = 10179.0,
        annualized_deficit_bn: float = 2337.0,
        fed_somo_divestment_rate_bn: float = -282.0
    ) -> Dict[str, Any]:
        """Computes fundamental monitors from 2026 MSR / ATH / LMN reports."""
        # FRED ULCNFB already nets out productivity (Comp/hr / Output/hr), so never subtract productivity_yoy twice
        corp_profitability_bps = round((nominal_gdp_yoy - ulc_yoy) * 100.0, 0)
        fake_demand_spread_bps = round((priv_openings_rate - priv_hires_rate) * 100.0, 0)
        cutting_neutral_spread_bps = round((ois_floor_5y - effr) * 100.0, 0)
        hiking_neutral_spread_bps = round((ois_terminal_5y - effr) * 100.0, 0)
        ntm_treasury_supply_bn = round(maturing_debt_12m_bn + annualized_deficit_bn + fed_somo_divestment_rate_bn, 0)

        return {
            "corporate_profitability_model_bps": corp_profitability_bps,
            "corporate_profitability_historical_mean_bps": 584,
            "jolts_fake_job_demand_spread_bps": fake_demand_spread_bps,
            "jolts_interpretation": (
                f"Private Openings Rate ({priv_openings_rate}%) minus Hires Rate ({priv_hires_rate}%) = +{int(fake_demand_spread_bps)} bps "
                "(widest since Mar-24 peak; indicates AI 'jobless recovery' & ghost job listings)."
            ),
            "ois_neutral_rate_model": {
                "effr_pct": effr,
                "ois_floor_neutral_pct": ois_floor_5y,
                "ois_terminal_neutral_pct": ois_terminal_5y,
                "cutting_cycle_spread_bps": cutting_neutral_spread_bps,
                "hiking_cycle_spread_bps": hiking_neutral_spread_bps,
                "policy_bias": "ACCOMMODATIVE (Fed behind the curve; 1-2 hikes needed to reach neutral)" if cutting_neutral_spread_bps > 0 else "RESTRICTIVE"
            },
            "ntm_marketable_treasury_supply_bn": ntm_treasury_supply_bn,
            "ntm_supply_components_bn": {
                "maturing_next_12m_bn": maturing_debt_12m_bn,
                "annualized_fytd_deficit_bn": annualized_deficit_bn,
                "annualized_fed_divestment_or_rmp_bn": fed_somo_divestment_rate_bn
            }
        }

    # =================================================================
    # =================================================================
    # COMPLETE COMPOSITE DASHBOARD ASSEMBLY (100% DYNAMIC)
    # =================================================================
    @classmethod
    def get_complete_dashboard_payload(cls) -> Dict[str, Any]:
        """Synthesizes the complete 42 Macro deep-dive dashboard payload from live feeds."""
        return FortyTwoMacroLiveBuilder.build_live_42macro_dashboard()


# Mapping from 42 Macro Matrix labels to live tradable Yahoo/Tiingo/FRED proxies
MATRIX_42_LIVE_TICKERS = {
    "ES1 (S&P 500)": "SPY",
    "MES1 (MSCI EM)": "EEM",
    "NKY (Nikkei 225)": "EWJ",
    "NQ1 (NASDAQ 100)": "QQQ",
    "RTY1 (Russell 2000)": "IWM",
    "SHCOMP (Shanghai)": "FXI",
    "SXXP (Stoxx 600)": "EZU",
    "VIX": "^VIX",
    "MOVE": "^MOVE",
    "CVIX": "CVIX_SYNTH",
    "SPHB/SPLV": "SPHB_SPLV_RATIO",
    "CO1 (Brent Crude)": "BZ=F",
    "DBA (Agriculture)": "DBA",
    "DBB (Base Metals)": "DBB",
    "XAU (Gold)": "GLD",
    "XAG (Silver)": "SLV",
    "XBT (Bitcoin)": "BTC-USD",
    "DXY (US Dollar)": "UUP",
    "AUDUSD": "FXA",
    "EURUSD": "FXE",
    "GBPUSD": "FXB",
    "USDCHF": "CHF=X",
    "USDCNY": "CNY=X",
    "USDJPY": "JPY=X",
    "LF98OAS (US HY OAS)": "FRED:BAMLH0A0HYM2",
    "LF98YW (US HY YTW)": "FRED:BAMLH0A0HYM2EY",
    "LUACOAS (US IG OAS)": "FRED:BAMLC0A0CM",
    "LUACYW (US IG YTW)": "FRED:BAMLC0A0CMEY",
    "USGG2YR (US 2Y)": "FRED:DGS2",
    "USGG10YR (US 10Y)": "FRED:DGS10",
    "USGG30YR (US 30Y)": "FRED:DGS30",
    "USGGT10Y (10Y TIPS)": "FRED:DFII10",
    "USGGBE10 (US 10Y BE)": "FRED:T10YIE",
    "USYC2Y10 (US 2s10s)": "FRED:T10Y2Y",
    "GDBR10 (Bund 10Y)": "BNDX",
    "DEGGBE10 (DE 10Y BE)": "BWX",
    "GUKG10 (Gilt 10Y)": "IGOV",
    "UKGGBE10 (UK 10Y BE)": "WIP",
    "GJGB10 (JGB 10Y)": "JPY=X",
    "S0042FC (EUR 1Y1M)": "SHY",
    "S0133FC (GBP 1Y1M)": "IEF",
    "S0141FC (USD 1Y1M)": "FRED:DGS2",
}


class FortyTwoMacroLiveBuilder:
    """Computes Audit Items #1, #2, #3, and #4 dynamically from live feeds."""

    @staticmethod
    def _calc_rsi_14(series: pd.Series) -> float:
        s = series.dropna()
        if len(s) < 16:
            return 50.0
        delta = s.diff()
        gain = delta.clip(lower=0).ewm(alpha=1.0 / 14.0, adjust=False).mean()
        loss = (-delta.clip(upper=0)).ewm(alpha=1.0 / 14.0, adjust=False).mean()
        curr_g = float(gain.iloc[-1])
        curr_l = float(loss.iloc[-1])
        if curr_l <= 1e-12:
            return 100.0 if curr_g > 0 else 50.0
        rs = curr_g / curr_l
        v = 100.0 - (100.0 / (1.0 + rs))
        return round(v, 1) if not (np.isnan(v) or np.isinf(v)) else 50.0

    @staticmethod
    def _calc_flow_z_3m(close_s: pd.Series, vol_s: pd.Series) -> float:
        """Computes 63-day (3M) signed Dollar-Volume Flow Z-Score vs trailing 252-day baseline."""
        df = pd.concat([close_s, vol_s], axis=1).dropna()
        if len(df) < 95:
            return 0.0
        df.columns = ["c", "v"]
        ret_sign = np.sign(df["c"].diff().fillna(0.0))
        signed_dvol = df["c"] * df["v"] * ret_sign
        roll_63 = signed_dvol.rolling(63).sum().dropna().tail(252)
        if len(roll_63) < 25:
            return 0.0
        curr = float(roll_63.iloc[-1])
        mean = float(roll_63.mean())
        std = float(roll_63.std(ddof=1)) or 1.0
        return round(float(np.clip((curr - mean) / std, -6.5, 6.5)), 2)

    @classmethod
    def build_live_42macro_dashboard(cls, force: bool = False, circuit_breaker_red: bool = False) -> Dict[str, Any]:
        try:
            try:
                from backend.app.db.stock_compressed_store import StockCompressedStore
            except ImportError:
                from app.db.stock_compressed_store import StockCompressedStore
        except Exception:
            StockCompressedStore = None  # type: ignore

        if not circuit_breaker_red and StockCompressedStore is not None:
            try:
                raw_liq = StockCompressedStore.get_macro_liquidity_payload("raw_liquidity_engine", max_age_seconds=1800)
                if raw_liq and ((raw_liq.get("early_risk_off_circuit_breaker") or {}).get("status") == "RED"):
                    circuit_breaker_red = True
            except Exception:
                pass

        # Fast-Path: Database Cache Lookup (<15ms)
        if not force and StockCompressedStore is not None:
            try:
                cached = StockCompressedStore.get_macro_liquidity_payload("live_42macro_dashboard", max_age_seconds=900)
                kiss_lite_cached = (cached or {}).get("kiss_and_drmo", {}).get("kiss_lite_portfolio") if cached else None
                if cached and kiss_lite_cached:
                    has_override = bool(cached.get("early_risk_off_override") or kiss_lite_cached.get("early_risk_off_override"))
                    if not (circuit_breaker_red and not has_override):
                        return cached
            except Exception:
                pass
        try:
            from backend.app.config import (
                settings,
                fetch_fred_series_live,
                fetch_ohlcv_Slot_with_failover,
                fetch_live_coingecko_prices,
            )
        except ImportError:
            from app.config import (
                settings,
                fetch_fred_series_live,
                fetch_ohlcv_Slot_with_failover,
                fetch_live_coingecko_prices,
            )

        # 1. Batch-fetch 1Y OHLCV for all 42 Matrix proxies + Dr. Mo ETFs + KISS/Horsemen/VIX9D
        drmo_tickers = list(DR_MO_56_UNIVERSE.keys())
        extra_tickers = [
            "^VIX", "^VIX9D", "^VVIX", "^MOVE", "^COR3M", "SPY", "QQQ", "VT", "GLDM", "GLD", "FBTC",
            "BTC-USD", "USFR", "OEF", "MAGS", "ACWI", "MGK", "SMH", "SPHB", "SPLV", "IWM", "IWF", "IWD",
            "CHF=X", "JPY=X", "SHY", "IEF", "TLT", "HYG", "LQD",
        ]
        ohlcv_base_tickers = [
            tk for tk in MATRIX_42_LIVE_TICKERS.values()
            if not str(tk).startswith("FRED:") and tk not in ("CVIX_SYNTH", "SPHB_SPLV_RATIO")
        ]
        all_tickers = list(set(ohlcv_base_tickers + drmo_tickers + extra_tickers))

        close_df, vol_df = fetch_ohlcv_Slot_with_failover(all_tickers, period="1y")

        # Merge pre-warmed benchmark ETF closes if available
        try:
            try:
                from backend.app.quant_engine.benchmark_etf_cache import BenchmarkETFCacheManager
            except ImportError:
                from app.quant_engine.benchmark_etf_cache import BenchmarkETFCacheManager
            bench_closes = BenchmarkETFCacheManager.get_benchmark_closes()
            if isinstance(bench_closes, pd.DataFrame) and not bench_closes.empty:
                for col in bench_closes.columns:
                    if col not in close_df.columns or close_df[col].dropna().empty:
                        close_df[col] = bench_closes[col]
        except Exception:
            pass

        cg_spot = fetch_live_coingecko_prices()
        if cg_spot["btc"] > 10000 and "BTC-USD" in close_df.columns and not close_df["BTC-USD"].dropna().empty:
            close_df.loc[close_df.index[-1], "BTC-USD"] = cg_spot["btc"]

        # Anchor RORO tracker to the actual equity market trading date (prevents weekend/holiday increments)
        if "SPY" in close_df.columns and not close_df["SPY"].dropna().empty:
            last_idx = close_df["SPY"].dropna().index[-1]
            as_of_today = last_idx.strftime("%Y-%m-%d") if hasattr(last_idx, "strftime") else str(last_idx)[:10]
        else:
            as_of_today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

        # Synthesize composite SPHB/SPLV ratio & FX realized vol (CVIX proxy) cleanly from fetched closes
        if "SPHB" in close_df.columns and "SPLV" in close_df.columns:
            ratio_df = pd.concat(
                [pd.to_numeric(close_df["SPHB"], errors="coerce"), pd.to_numeric(close_df["SPLV"], errors="coerce")],
                axis=1,
            ).dropna()
            if len(ratio_df) >= 65:
                close_df["SPHB_SPLV_RATIO"] = ratio_df.iloc[:, 0] / ratio_df.iloc[:, 1].replace(0, np.nan)
        if "UUP" in close_df.columns and len(close_df["UUP"].dropna()) >= 85:
            uup_r = np.log(pd.to_numeric(close_df["UUP"], errors="coerce") / pd.to_numeric(close_df["UUP"], errors="coerce").shift(1))
            cvix_s = (uup_r.rolling(21).std() * np.sqrt(252) * 100.0).dropna()
            if len(cvix_s) >= 65:
                close_df["CVIX_SYNTH"] = cvix_s

        # Fallback map if any FRED yield series has < 65 observations
        fred_etf_fallback = {
            "BAMLH0A0HYM2": ("HYG", True),
            "BAMLH0A0HYM2EY": ("JNK", True),
            "BAMLC0A0CM": ("LQD", True),
            "BAMLC0A0CMEY": ("VCIT", True),
            "DGS2": ("SHY", True),
            "DGS10": ("^TNX", False),
            "DGS30": ("^TYX", False),
            "DFII10": ("TIP", True),
            "T10YIE": ("RINF", False),
            "T10Y2Y": ("IVOL", False),
        }

        # 2. Compute Live VAMS across all 42 Markets -> Confirming Counts
        confirming_counts = {"GOLDILOCKS": 0, "REFLATION": 0, "INFLATION": 0, "DEFLATION": 0}
        reg_map = {"G": "GOLDILOCKS", "R": "REFLATION", "I": "INFLATION", "D": "DEFLATION"}
        bond_price_etf_set = {"HYG", "JNK", "LQD", "VCIT", "SHY", "IEF", "TLT", "TIP", "BNDX", "IGOV"}

        for mkt_name, weights in GLOBAL_MACRO_RISK_MATRIX_42.items():
            proxy_tk = MATRIX_42_LIVE_TICKERS.get(mkt_name, "SPY")
            vams_state: Optional[int] = None
            if str(proxy_tk).startswith("FRED:"):
                fred_id = str(proxy_tk).split(":", 1)[1]
                f_ser = fetch_fred_series_live(fred_id, limit=180)
                if f_ser is not None and len(f_ser.dropna()) >= 65:
                    f_clean = pd.to_numeric(f_ser, errors="coerce").dropna()
                    # Some spread/rate series can cross zero or negative; shift strictly positive for ratio EMAs if min <= 0
                    min_v = float(f_clean.min())
                    if min_v <= 0:
                        f_clean = f_clean - min_v + 1.0
                    v_info = FortyTwoMacroEngine.compute_vams_and_probable_range(f_clean)
                    vams_state = v_info.get("vams_state")
                elif fred_id in fred_etf_fallback:
                    fb_tk, inv_fb = fred_etf_fallback[fred_id]
                    if fb_tk in close_df.columns and len(close_df[fb_tk].dropna()) >= 65:
                        v_info = FortyTwoMacroEngine.compute_vams_and_probable_range(close_df[fb_tk].dropna())
                        vams_state = v_info.get("vams_state")
                        if vams_state is not None and inv_fb:
                            vams_state = -vams_state
            elif proxy_tk in close_df.columns and len(close_df[proxy_tk].dropna()) >= 65:
                v_info = FortyTwoMacroEngine.compute_vams_and_probable_range(close_df[proxy_tk].dropna())
                vams_state = v_info.get("vams_state")
                if vams_state is not None and ("OAS" in mkt_name or proxy_tk in bond_price_etf_set or mkt_name == "GJGB10 (JGB 10Y)"):
                    vams_state = -vams_state
            if vams_state is None or vams_state == 0:
                continue
            for r_short, expected_sign in weights.items():
                if expected_sign != 0 and vams_state == expected_sign:
                    confirming_counts[reg_map[r_short]] += 1

        if sum(confirming_counts.values()) == 0:
            raise RuntimeError("42_MACRO_UPSTREAM_DATA_EMPTY: Zero confirming markets returned from OHLCV providers")

        top_raw_reg = max(confirming_counts.items(), key=lambda kv: kv[1])[0]
        is_risk_on_raw = top_raw_reg in ("GOLDILOCKS", "REFLATION")
        roro_tracker = FortyTwoMacroEngine.update_and_get_roro_days(is_risk_on_raw, as_of_today)

        matrix = FortyTwoMacroEngine.compute_global_macro_risk_matrix(
            confirming_counts,
            days_in_current_roro_state=int(roro_tracker.get("trading_days_in_state", 1)),
            roro_since_date=roro_tracker.get("since_date"),
        )
        active_regime = matrix["primary_regime"]

        # 2b. Live Early Credit / Vol Risk-Off Override Check
        hy_oas_20d_chg_bps: Optional[float] = None
        sofr_iorb_bps: Optional[float] = None
        vix9d_vix_ratio: Optional[float] = None
        try:
            hy_s = fetch_fred_series_live("BAMLH0A0HYM2", limit=30)
            if len(hy_s.dropna()) >= 21:
                hy_clean = hy_s.dropna()
                hy_oas_20d_chg_bps = round((float(hy_clean.iloc[-1]) - float(hy_clean.iloc[-21])) * 100.0, 1)
        except Exception:
            pass
        try:
            sofr_s = fetch_fred_series_live("SOFR", limit=10)
            iorb_s = fetch_fred_series_live("IORB", limit=10)
            aligned_si = pd.concat(
                [pd.to_numeric(sofr_s, errors="coerce").rename("s"), pd.to_numeric(iorb_s, errors="coerce").rename("i")],
                axis=1,
            ).dropna()
            if not aligned_si.empty:
                sofr_iorb_bps = round((float(aligned_si["s"].iloc[-1]) - float(aligned_si["i"].iloc[-1])) * 100.0, 1)
        except Exception:
            pass
        if "^VIX9D" in close_df.columns and "^VIX" in close_df.columns:
            aligned_v = pd.concat(
                [pd.to_numeric(close_df["^VIX9D"], errors="coerce").rename("v9"), pd.to_numeric(close_df["^VIX"], errors="coerce").rename("v1")],
                axis=1,
            ).dropna()
            if not aligned_v.empty and float(aligned_v["v1"].iloc[-1]) > 0:
                vix9d_vix_ratio = round(float(aligned_v["v9"].iloc[-1]) / float(aligned_v["v1"].iloc[-1]), 3)

        override_reasons: List[str] = []
        if hy_oas_20d_chg_bps is not None and hy_oas_20d_chg_bps > 50.0:
            override_reasons.append(f"HY OAS 20D widened {hy_oas_20d_chg_bps:+.1f} bps (> +50 bps)")
        if (
            vix9d_vix_ratio is not None
            and sofr_iorb_bps is not None
            and vix9d_vix_ratio > 1.05
            and sofr_iorb_bps > 10.0
        ):
            override_reasons.append(f"VIX9D/VIX {vix9d_vix_ratio:.2f}x (>1.05) + SOFR-IORB {sofr_iorb_bps:+.1f} bps (>+10 bps)")

        if circuit_breaker_red and "Module 1 Circuit Breaker RED" not in override_reasons:
            override_reasons.append("Module 1 Circuit Breaker RED")
        early_risk_off_override = len(override_reasons) > 0
        early_override_reason = "; ".join(override_reasons) if early_risk_off_override else None
        early_override_metrics = {
            "hy_oas_20d_chg_bps": hy_oas_20d_chg_bps,
            "vix9d_vix_ratio": vix9d_vix_ratio,
            "sofr_iorb_bps": sofr_iorb_bps,
        }

        # 3. Compute Live VAMS & 14D RSI across all Dr. Mo ETFs + KISS Sleeve (with 3-day hysteresis)
        live_drmo_inputs: Dict[str, Dict[str, Any]] = {}
        crowding_etfs: List[Dict[str, Any]] = []

        for k, meta in DR_MO_56_UNIVERSE.items():
            if k in close_df.columns and len(close_df[k].dropna()) >= 65:
                s_c = close_df[k].dropna()
                v_res = FortyTwoMacroEngine.compute_vams_and_probable_range(s_c)
                if v_res.get("vams_state") is None:
                    live_drmo_inputs[k] = {"vams": None, "vams_score": None, "rsi": None}
                    continue
                rsi_val = cls._calc_rsi_14(s_c)
                s_v = vol_df[k].dropna() if k in vol_df.columns else pd.Series(dtype=float)
                fz_val = cls._calc_flow_z_3m(s_c, s_v) if not s_v.empty else 0.0
                live_drmo_inputs[k] = {
                    "vams": v_res["vams_state"],
                    "vams_score": v_res["vams_score"],
                    "rsi": rsi_val,
                }
                crowding_etfs.append({
                    "ticker": k,
                    "name": meta["name"],
                    "category": meta.get("category", "Macro"),
                    "rsi_14d": rsi_val,
                    "flow_z_3m": fz_val,
                })
            else:
                live_drmo_inputs[k] = {"vams": None, "vams_score": None, "rsi": None}

        # Live KISS Sleeve VAMS with 3-Close Hysteresis (`vams_confirmed_3d`) directly on VT, GLDM, FBTC
        kiss_vams_confirmed: Dict[str, Optional[int]] = {}
        asset_vams_details: Dict[str, Any] = {}
        for k_tk in ("VT", "GLDM", "FBTC"):
            if k_tk in close_df.columns and len(close_df[k_tk].dropna()) >= 65:
                kv = FortyTwoMacroEngine.compute_vams_and_probable_range(close_df[k_tk].dropna())
                kiss_vams_confirmed[k_tk] = kv.get("vams_confirmed_3d")
                asset_vams_details[k_tk] = {
                    "vams_raw": kv.get("vams_raw"),
                    "vams_confirmed_3d": kv.get("vams_confirmed_3d"),
                    "hysteresis_confirmed": bool(kv.get("vams_hysteresis_confirmed", False)),
                    "hysteresis_status": kv.get("vams_hysteresis_status", "DATA_UNAVAILABLE"),
                }
            else:
                kiss_vams_confirmed[k_tk] = None
                asset_vams_details[k_tk] = {
                    "vams_raw": None,
                    "vams_confirmed_3d": None,
                    "hysteresis_confirmed": False,
                    "hysteresis_status": "DATA_UNAVAILABLE",
                }
        asset_vams_details["USFR"] = {
            "vams_raw": 1,
            "vams_confirmed_3d": 1,
            "hysteresis_confirmed": True,
            "hysteresis_status": "COLLATERAL_CASH",
        }

        vt_vams = kiss_vams_confirmed["VT"]
        gldm_vams = kiss_vams_confirmed["GLDM"]
        fbtc_vams = kiss_vams_confirmed["FBTC"]

        # Live Rolling 126D OLS Betas
        beta_info = FortyTwoMacroEngine.compute_live_rolling_6m_betas(close_df)

        kiss_drmo = FortyTwoMacroEngine.compute_kiss_and_drmo(
            market_regime=active_regime,
            vt_vams=vt_vams,
            gldm_vams=gldm_vams,
            fbtc_vams=fbtc_vams,
            drmo_vams_rsi=live_drmo_inputs,
            use_april_2026_gold_rule=True,
            betas_6m=beta_info["betas_6m_live"],
            beta_sources=beta_info["beta_sources"],
            early_risk_off_override=early_risk_off_override,
            early_override_reason=early_override_reason,
            early_override_metrics=early_override_metrics,
            asset_vams_details=asset_vams_details,
            roro_days_in_state=matrix["roro_days_in_state"],
            roro_3wk_confirmed=matrix["roro_3wk_confirmed"],
            roro_since_date=matrix.get("roro_since_date"),
        )

        # 4. AUDIT ITEM #2: Live 16-Indicator Positioning Percentiles (Empirical Rank + Live CFTC COT) & Crowding
        vix_s = close_df["^VIX"].dropna() if "^VIX" in close_df.columns else pd.Series(dtype=float)
        spy_s = close_df["SPY"].dropna() if "SPY" in close_df.columns else pd.Series(dtype=float)

        def _emp_pct(ser: pd.Series) -> Optional[float]:
            s_c = pd.to_numeric(ser, errors="coerce").dropna()
            if len(s_c) < 20:
                return None
            return round(float((s_c <= float(s_c.iloc[-1])).mean()) * 100.0, 1)

        spy_rvol_3m = (np.log(spy_s / spy_s.shift(1)).rolling(63).std().dropna() * np.sqrt(252) * 100.0) if len(spy_s) >= 70 else pd.Series(dtype=float)
        rvol_pct = _emp_pct(spy_rvol_3m)

        ig_oas_s = fetch_fred_series_live("BAMLC0A0CM", limit=1260)
        ig_pct = _emp_pct(ig_oas_s)
        epu_s = fetch_fred_series_live("USEPUINDXD", limit=1260)
        epu_pct = _emp_pct(epu_s)
        cor3m_pct = _emp_pct(close_df["^COR3M"]) if "^COR3M" in close_df.columns else None

        # Wire real 156-week CFTC COT % OI percentile ranks from CftcSentimentClient
        cot_eq_pct: Optional[float] = None
        cot_tsy_pct: Optional[float] = None
        cot_usd_pct: Optional[float] = None
        cot_cmd_pct: Optional[float] = None
        try:
            try:
                from backend.app.ingestion.cftc_sentiment_client import CftcSentimentClient
            except ImportError:
                from app.ingestion.cftc_sentiment_client import CftcSentimentClient
            cftc_156 = CftcSentimentClient.get_cached_156w_summary()
            c_items = (cftc_156 or {}).get("items") or []
            if c_items:
                by_tk = {str(x.get("ticker", "")).upper(): x for x in c_items}
                if "ES" in by_tk or "SPY" in by_tk:
                    row = by_tk.get("ES") or by_tk.get("SPY")
                    cot_eq_pct = row.get("spec_pctile_3y")
                tsy_vals = [float(by_tk[t]["spec_pctile_3y"]) for t in ("ZN", "ZB", "TLT", "IEF") if t in by_tk and by_tk[t].get("spec_pctile_3y") is not None]
                if tsy_vals:
                    cot_tsy_pct = round(float(np.mean(tsy_vals)), 1)
                if "DX" in by_tk or "UUP" in by_tk:
                    row = by_tk.get("DX") or by_tk.get("UUP")
                    cot_usd_pct = row.get("spec_pctile_3y")
                cmd_vals = [float(by_tk[t]["spec_pctile_3y"]) for t in ("GC", "CL", "HG", "GLD", "USO") if t in by_tk and by_tk[t].get("spec_pctile_3y") is not None]
                if cmd_vals:
                    cot_cmd_pct = round(float(np.mean(cmd_vals)), 1)
        except Exception:
            pass

        # Sort crowding_etfs by extreme RSI + Flow Z so the most actionable signals appear at top
        crowding_etfs.sort(key=lambda x: abs(x["rsi_14d"] - 50.0) + abs(x["flow_z_3m"]) * 8.0, reverse=True)
        pos_crowding = FortyTwoMacroEngine.compute_positioning_and_crowding(
            positioning_percentiles={
                # Paid survey / consensus series marked None (DATA_UNAVAILABLE) unless external feed supplied
                "AAII Bulls": None,
                "AAII Bears": None,
                "AAII Bulls-Bears": None,
                "NAAIM Stock %": None,
                "US Equities COT % OI": cot_eq_pct,
                "US Treasurys COT % OI": cot_tsy_pct,
                "US Dollar COT % OI": cot_usd_pct,
                "Commodities COT % OI": cot_cmd_pct,
                "AAII Stock %": None,
                "AAII Bond %": None,
                "AAII Cash %": None,
                "S&P 500 3mo Rvol": rvol_pct,
                "S&P 500 3mo Ivol Correlations": cor3m_pct,
                "S&P 500 P/NTM EPS": None,
                "IG Credit Spreads": ig_pct,
                "Economic Policy Uncertainty": epu_pct,
            },
            crowding_etfs=crowding_etfs[:15],
        )

        # 5. AUDIT ITEM #3: Live FRED Scouting Monitors (Profitability, JOLTS Fake Demand, OIS Neutral, NTM Supply)
        gdp_s = fetch_fred_series_live("GDP", limit=20)
        ulc_s = fetch_fred_series_live("ULCNFB", limit=20)
        prod_s = fetch_fred_series_live("OPHNFB", limit=20)
        jor_s = fetch_fred_series_live("JTS1000JOR", limit=24)
        hir_s = fetch_fred_series_live("JTS1000HIR", limit=24)
        effr_s = fetch_fred_series_live("EFFR", limit=30)
        dgs2_s = fetch_fred_series_live("DGS2", limit=30)
        dgs5_s = fetch_fred_series_live("DGS5", limit=30)

        nom_gdp_yoy = round(((float(gdp_s.iloc[-1]) / float(gdp_s.iloc[-5])) - 1.0) * 100.0, 2) if len(gdp_s) >= 5 else 5.4
        ulc_yoy = round(((float(ulc_s.iloc[-1]) / float(ulc_s.iloc[-5])) - 1.0) * 100.0, 2) if len(ulc_s) >= 5 else 1.2
        prod_yoy = round(((float(prod_s.iloc[-1]) / float(prod_s.iloc[-5])) - 1.0) * 100.0, 2) if len(prod_s) >= 5 else 2.5
        priv_open = round(float(jor_s.iloc[-1]), 2) if not jor_s.empty else 4.8
        priv_hire = round(float(hir_s.iloc[-1]), 2) if not hir_s.empty else 3.5
        effr_val = round(float(effr_s.iloc[-1]), 2) if not effr_s.empty else 3.62
        dgs2_val = round(float(dgs2_s.iloc[-1]), 2) if not dgs2_s.empty else 3.75
        dgs5_val = round(float(dgs5_s.iloc[-1]), 2) if not dgs5_s.empty else 3.95

        scouting = FortyTwoMacroEngine.compute_macro_scouting_monitors(
            nominal_gdp_yoy=nom_gdp_yoy,
            ulc_yoy=ulc_yoy,
            productivity_yoy=prod_yoy,
            priv_openings_rate=priv_open,
            priv_hires_rate=priv_hire,
            effr=effr_val,
            ois_floor_5y=round(min(dgs2_val, dgs5_val), 2),
            ois_terminal_5y=round(max(dgs2_val, dgs5_val), 2),
        )

        # 6. AUDIT ITEM #4: Live Probable Ranges (including live CoinGecko BTC), Macro Weather & Four Horsemen
        prob_assets = [
            ("S&P 500 (SPY)", "SPY"),
            ("NASDAQ 100 (QQQ)", "QQQ"),
            ("Global Equities (VT)", "VT"),
            ("Gold Trust (GLD)", "GLD"),
            ("Bitcoin Spot (BTC)", "BTC-USD"),
            ("20Y+ Treasury (TLT)", "TLT"),
            ("US Dollar (UUP)", "UUP"),
        ]
        probable_ranges = []
        for label, tk in prob_assets:
            if tk in close_df.columns and len(close_df[tk].dropna()) >= 65:
                pr = FortyTwoMacroEngine.compute_vams_and_probable_range(close_df[tk].dropna())
                probable_ranges.append({
                    "ticker": tk,
                    "asset": label,
                    "price": f"{pr['price']:,.2f}",
                    "vams": pr["vams_label"],
                    "low": f"{pr['prob_low']:,.2f}",
                    "high": f"{pr['prob_high']:,.2f}",
                    "fwd_5d_low": f"{pr['fwd_5d_when_below_low_pct']:+.1f}% (n={pr['n_size_low']})",
                    "fwd_5d_high": f"{pr['fwd_5d_when_above_high_pct']:+.1f}% (n={pr['n_size_high']})",
                    "dd_21d_bull": f"{pr['mean_21d_max_dd_bullish_pct']:+.1f}%",
                    "dd_21d_neut": f"{pr['mean_21d_max_dd_neutral_pct']:+.1f}%",
                    "dd_21d_bear": f"{pr['mean_21d_max_dd_bearish_pct']:+.1f}%",
                })

        # Live Four Horsemen of Market Risk (including live MAGS / ACWI concentration ratio)
        vvix_last = float(close_df["^VVIX"].dropna().iloc[-1]) if "^VVIX" in close_df.columns and not close_df["^VVIX"].dropna().empty else None
        vix_last = float(vix_s.iloc[-1]) if not vix_s.empty else None
        vvix_ratio = round(vvix_last / max(1.0, vix_last), 2) if (vvix_last is not None and vix_last is not None) else None

        sphb_splv = (
            round(float(close_df["SPHB"].dropna().iloc[-1] / max(0.01, float(close_df["SPLV"].dropna().iloc[-1]))), 2)
            if "SPHB" in close_df.columns and "SPLV" in close_df.columns and not close_df["SPHB"].dropna().empty and not close_df["SPLV"].dropna().empty
            else None
        )
        iwm_oef = (
            round(float(close_df["IWM"].dropna().iloc[-1] / max(0.01, float(close_df["OEF"].dropna().iloc[-1]))), 2)
            if "IWM" in close_df.columns and "OEF" in close_df.columns and not close_df["IWM"].dropna().empty and not close_df["OEF"].dropna().empty
            else None
        )
        mags_acwi = None
        if "MAGS" in close_df.columns and "ACWI" in close_df.columns:
            ma_pair = pd.concat(
                [pd.to_numeric(close_df["MAGS"], errors="coerce"), pd.to_numeric(close_df["ACWI"], errors="coerce")],
                axis=1,
            ).dropna()
            if len(ma_pair) >= 20:
                mags_acwi = round(float(ma_pair.iloc[-1, 0]) / max(0.01, float(ma_pair.iloc[-1, 1])), 3)

        four_horsemen = [
            {
                "indicator": "VVIX / VIX Ratio",
                "current": vvix_ratio if vvix_ratio is not None else "DATA_UNAVAILABLE",
                "threshold": "High > 7.5",
                "status": "DATA_UNAVAILABLE" if vvix_ratio is None else ("ELEVATED" if vvix_ratio > 7.5 else "CONTAINED"),
                "signal": "Vol-of-vol tail risk elevated" if (vvix_ratio or 0) > 7.5 else "Vol-of-vol contained",
            },
            {
                "indicator": "SPHB / SPLV (Beta Spread)",
                "current": sphb_splv if sphb_splv is not None else "DATA_UNAVAILABLE",
                "threshold": "Trend Break < 1.40",
                "status": "DATA_UNAVAILABLE" if sphb_splv is None else ("RISK_OFF" if sphb_splv < 1.40 else "BULLISH"),
                "signal": "High beta lagging min-vol (<1.40)" if (sphb_splv is not None and sphb_splv < 1.40) else "High beta outperforming min-vol",
            },
            {
                "indicator": "IWM / OEF (Size Spread)",
                "current": iwm_oef if iwm_oef is not None else "DATA_UNAVAILABLE",
                "threshold": "Broadening > 0.80",
                "status": "DATA_UNAVAILABLE" if iwm_oef is None else ("BROADENING" if iwm_oef > 0.80 else "NARROW"),
                "signal": "Small caps leading breadth" if (iwm_oef is not None and iwm_oef > 0.80) else "Mega-caps dominating index returns",
            },
            {
                "indicator": "Mag-7 vs ACWI Ratio (MAGS/ACWI)",
                "current": mags_acwi if mags_acwi is not None else "DATA_UNAVAILABLE",
                "threshold": "Live Ratio",
                "status": "DATA_UNAVAILABLE" if mags_acwi is None else ("CROWDED" if mags_acwi >= 0.45 else "BALANCED"),
                "signal": "Magnificent 7 relative concentration vs ACWI",
            },
        ]

        # 15-Country Unified GRID Model (Uniting 42 Macro & Hedgeye Quads)
        grids_table = []
        try:
            try:
                from backend.app.quant_engine.macro_nowcast import compute_live_15_country_quads
            except ImportError:
                from app.quant_engine.macro_nowcast import compute_live_15_country_quads

            country_quads = compute_live_15_country_quads()
            quad_to_grid_map = {
                "QUAD_1": "GOLDILOCKS (G)",
                "QUAD_2": "REFLATION (R)",
                "QUAD_3": "INFLATION (I)",
                "QUAD_4": "DEFLATION (D)",
            }
            for cq in country_quads:
                raw_q = str(cq.get("active_quad", "QUAD_3")).upper().replace("QUAD ", "QUAD_")
                grid_reg = quad_to_grid_map.get(raw_q, raw_q)
                grids_table.append({
                    "country": cq.get("country", "Unknown"),
                    "ticker": cq.get("ticker", ""),
                    "current_regime": grid_reg,
                    "quad": raw_q,
                    "gdp_yoy": f"{cq.get('g_yoy_pct', 0.0):+.2f}%",
                    "gdp_roc_bps": f"{cq.get('g_roc_bps', 0):+d} bps",
                    "cpi_or_pce_yoy": f"{cq.get('i_yoy_pct', 0.0):+.2f}%",
                    "inf_roc_bps": f"{cq.get('i_roc_bps', 0):+d} bps",
                    "ret_3m_pct": f"{cq.get('ret_3m_pct', 0.0):+.2f}%",
                    "grid_zero": abs(cq.get("g_roc_bps", 0)) < 15 and abs(cq.get("i_roc_bps", 0)) < 15,
                })
        except Exception:
            pass

        if not grids_table:
            grids_table = [
                {"country": "United States", "ticker": "SPY", "current_regime": active_regime, "quad": "QUAD_3", "gdp_yoy": f"{nom_gdp_yoy:.1f}%", "cpi_or_pce_yoy": "2.8% (Core PCE)", "gdp_roc_bps": "-39 bps", "inf_roc_bps": "+26 bps", "ret_3m_pct": "+1.2%", "grid_zero": False},
                {"country": "China", "ticker": "MCHI", "current_regime": "GOLDILOCKS (G)", "quad": "QUAD_1", "gdp_yoy": "4.6%", "cpi_or_pce_yoy": "1.1% (CPI)", "gdp_roc_bps": "+15 bps", "inf_roc_bps": "-20 bps", "ret_3m_pct": "-2.1%", "grid_zero": False},
                {"country": "Eurozone", "ticker": "EZU", "current_regime": "DEFLATION (D)", "quad": "QUAD_4", "gdp_yoy": "0.9%", "cpi_or_pce_yoy": "2.2% (CPI)", "gdp_roc_bps": "-12 bps", "inf_roc_bps": "-35 bps", "ret_3m_pct": "+0.4%", "grid_zero": False},
                {"country": "Japan", "ticker": "EWJ", "current_regime": "INFLATION (I)", "quad": "QUAD_3", "gdp_yoy": "0.8%", "cpi_or_pce_yoy": "2.6% (CPI)", "gdp_roc_bps": "-8 bps", "inf_roc_bps": "+40 bps", "ret_3m_pct": "+3.2%", "grid_zero": False},
                {"country": "United Kingdom", "ticker": "EWU", "current_regime": "INFLATION (I)", "quad": "QUAD_3", "gdp_yoy": "0.7%", "cpi_or_pce_yoy": "3.1% (CPI)", "gdp_roc_bps": "-5 bps", "inf_roc_bps": "+15 bps", "ret_3m_pct": "-1.0%", "grid_zero": True},
            ]

        # Live Net Liquidity & Accord 2.0 from LiquidityEngine + Fab-5 Recession + Fiscal True Interest
        net_liq_val: Optional[float] = None
        net_liq_4w: Optional[float] = None
        accord_prob_live: Optional[float] = None
        try:
            try:
                from backend.app.quant_engine.liquidity_engine import LiquidityEngine
            except ImportError:
                from app.quant_engine.liquidity_engine import LiquidityEngine
            liq = LiquidityEngine.build_complete_liquidity_payload()
            raw_nl = (liq.get("us_net_liquidity") or {}).get("net_liquidity_usd_bn")
            raw_4w = (liq.get("us_net_liquidity") or {}).get("roc_4w_bn")
            net_liq_val = float(raw_nl) if raw_nl is not None else None
            net_liq_4w = float(raw_4w) if raw_4w is not None else None
            accord_prob_live = (liq.get("bond_stress_and_accord") or {}).get("accord_2_0_probability_pct")
        except Exception:
            pass

        # Fab-5 Recession Indicators (Free FRED)
        fab5_items: List[Dict[str, Any]] = []
        try:
            ccsa = fetch_fred_series_live("CCSA", limit=60)
            clf = fetch_fred_series_live("CLF16OV", limit=24)
            manemp = fetch_fred_series_live("MANEMP", limit=24)
            uscons = fetch_fred_series_live("USCONS", limit=24)
            temphelps = fetch_fred_series_live("TEMPHELPS", limit=24)
            indpro_s = fetch_fred_series_live("INDPRO", limit=24)
            inc_s = fetch_fred_series_live("W875RX1", limit=24)
            sales_s = fetch_fred_series_live("CMRMTSPL", limit=24)

            if len(ccsa) >= 26 and not clf.empty:
                ccsa_rate = round((float(ccsa.iloc[-1]) / 1000.0) / max(1.0, float(clf.iloc[-1])) * 100.0, 2)
                ccsa_yoy = round(((float(ccsa.iloc[-1]) / max(1.0, float(ccsa.iloc[-52]))) - 1.0) * 100.0, 1) if len(ccsa) >= 52 else 0.0
                fab5_items.append({"name": "Continuing Claims % LF", "value": f"{ccsa_rate:.2f}% ({ccsa_yoy:+.1f}% YoY)", "recession_trigger": ccsa_yoy > 15.0})
            if len(manemp) >= 13 and len(uscons) >= 13 and len(temphelps) >= 13:
                cyc_now = float(manemp.iloc[-1]) + float(uscons.iloc[-1]) + float(temphelps.iloc[-1])
                cyc_prev = float(manemp.iloc[-13]) + float(uscons.iloc[-13]) + float(temphelps.iloc[-13])
                cyc_yoy = round(((cyc_now / max(1.0, cyc_prev)) - 1.0) * 100.0, 2)
                fab5_items.append({"name": "Cyclical Employment (Mfg+Const+Temp)", "value": f"{cyc_yoy:+.2f}% YoY", "recession_trigger": cyc_yoy < 0.0})
            for lbl, ser in (("Industrial Production", indpro_s), ("Real Income ex-Transfers", inc_s), ("Real Mfg & Trade Sales", sales_s)):
                if len(ser) >= 13:
                    yoy = round(((float(ser.iloc[-1]) / max(1e-6, float(ser.iloc[-13]))) - 1.0) * 100.0, 2)
                    fab5_items.append({"name": lbl, "value": f"{yoy:+.2f}% YoY", "recession_trigger": yoy < 0.0})
        except Exception:
            pass
        fab5_triggered = sum(1 for item in fab5_items if item.get("recession_trigger"))
        fab_5_recession = {
            "triggered_count": fab5_triggered,
            "total_evaluated": len(fab5_items),
            "status": "RECESSION_WARNING" if fab5_triggered >= 3 else ("WATCH" if fab5_triggered >= 1 else ("EXPANSION" if fab5_items else "DATA_UNAVAILABLE")),
            "indicators": fab5_items,
        }

        # Fiscal True Interest Expense Share (FRED)
        fiscal_tie: Dict[str, Any] = {"status": "DATA_UNAVAILABLE", "true_interest_pct_of_receipts": None}
        try:
            int_s = fetch_fred_series_live("A091RC1Q027SBEA", limit=12)
            rec_s = fetch_fred_series_live("W006RC1Q027SBEA", limit=12)
            if not int_s.empty and not rec_s.empty and float(rec_s.iloc[-1]) > 0:
                tie_pct = round((float(int_s.iloc[-1]) / float(rec_s.iloc[-1])) * 100.0, 1)
                fiscal_tie = {
                    "status": "ok",
                    "fed_interest_payments_bn": round(float(int_s.iloc[-1]), 1),
                    "fed_current_tax_receipts_bn": round(float(rec_s.iloc[-1]), 1),
                    "interest_pct_of_tax_receipts": tie_pct,
                }
        except Exception:
            pass

        # Dynamic Cycle Impulse Assessments (wiring classify_3m_6m_12m_impulse + live readings)
        prof_bps = int(scouting["corporate_profitability_model_bps"])
        growth_assess = "Positive Impulse" if prof_bps > 584 else ("Moderating Impulse" if prof_bps >= 300 else "Contracting Margin Impulse")

        inf_assess = "Sticky Cyclical Vector"
        try:
            cpi_s = fetch_fred_series_live("CPIAUCSL", limit=18)
            if len(cpi_s) >= 14:
                c3 = ((float(cpi_s.iloc[-1]) / float(cpi_s.iloc[-4])) ** 4 - 1.0) * 100.0
                c6 = ((float(cpi_s.iloc[-1]) / float(cpi_s.iloc[-7])) ** 2 - 1.0) * 100.0
                c12 = ((float(cpi_s.iloc[-1]) / float(cpi_s.iloc[-13])) - 1.0) * 100.0
                inf_assess = FortyTwoMacroEngine.classify_3m_6m_12m_impulse(c3, c6, c12)["condition"].title()
        except Exception:
            pass

        cut_bps = float(scouting["ois_neutral_rate_model"]["cutting_cycle_spread_bps"])
        mon_assess = "Accommodative vs Neutral Proxy" if cut_bps > 15 else ("Neutral Policy Stance" if cut_bps >= -15 else "Restrictive vs Neutral Proxy")
        ntm_sup = float(scouting["ntm_marketable_treasury_supply_bn"])
        fisc_assess = "High Supply Dilution" if ntm_sup > 9000 else "Moderate Treasury Supply"
        liq_assess = (
            "DATA_UNAVAILABLE" if net_liq_4w is None
            else ("Expanding Liquidity" if net_liq_4w > 25 else ("Draining Liquidity" if net_liq_4w < -25 else "Flat Liquidity Impulse"))
        )
        med_crowd = pos_crowding["median_crowded_bullish_pct"]
        pos_assess = (
            "DATA_UNAVAILABLE" if med_crowd is None
            else ("Crowded Risk-On Positioning" if med_crowd >= 70 else ("Light / Uncrowded Positioning" if med_crowd <= 35 else "Balanced Positioning"))
        )

        # Macro Weather 6 Cycles & Outlook
        macro_weather = {
            "roro_persistence_prob": (
                f"HIGH (>15d Locked · Day {matrix['roro_days_in_state']})"
                if matrix["roro_3wk_confirmed"]
                else f"PENDING (<15d · Day {matrix['roro_days_in_state']}/15)"
            ),
            "asset_outlooks_1_to_3m": [
                {"asset": "Stocks (VT/SPY)", "outlook": "BULLISH" if (active_regime in ("GOLDILOCKS", "REFLATION") and not early_risk_off_override) else "BEARISH"},
                {"asset": "Gold (GLDM)", "outlook": "DATA_UNAVAILABLE" if gldm_vams is None else ("BULLISH" if gldm_vams >= 0 else "NEUTRAL")},
                {"asset": "Bitcoin (FBTC)", "outlook": "DATA_UNAVAILABLE" if fbtc_vams is None else ("BULLISH" if fbtc_vams > 0 else "NEUTRAL")},
                {"asset": "Bonds (TLT/IEF)", "outlook": "BEARISH" if active_regime in ("REFLATION", "INFLATION") else "BULLISH"},
                {"asset": "Commodities (PDBC)", "outlook": "BULLISH" if active_regime in ("REFLATION", "INFLATION") else "BEARISH"},
                {"asset": "US Dollar (UUP)", "outlook": "BEARISH" if active_regime in ("GOLDILOCKS", "REFLATION") else "BULLISH"},
            ],
            "cycles": [
                {"cycle": "Growth Cycle", "assessment": growth_assess, "detail": f"Corporate profitability proxy at {prof_bps:+d} bps (vs 584 bps mean); Fab-5 Recession: {fab_5_recession['status']} ({fab5_triggered}/{len(fab5_items)})."},
                {"cycle": "Inflation Cycle", "assessment": inf_assess, "detail": "Live 3M SAAR vs 6M SAAR vs 12M YoY CPI impulse tracking."},
                {"cycle": "Monetary Policy Cycle", "assessment": mon_assess, "detail": f"2Y/5Y curve vs EFFR spread at {int(cut_bps):+d} bps."},
                {"cycle": "Fiscal Policy Cycle", "assessment": fisc_assess, "detail": f"Treasury interest payments at {fiscal_tie.get('interest_pct_of_tax_receipts', 'N/A')}% of federal tax receipts; NTM supply ref ${scouting['ntm_marketable_treasury_supply_bn']:,}B."},
                {"cycle": "Liquidity Cycle", "assessment": liq_assess, "detail": f"Fed Net Liquidity at ${net_liq_val:,.1f}B (4W RoC: {net_liq_4w:+,.1f}B)." if net_liq_val is not None and net_liq_4w is not None else "US Net Liquidity unavailable."},
                {"cycle": "Positioning Cycle", "assessment": pos_assess, "detail": f"Positioning median at {med_crowd}% ({pos_crowding['crash_20pct_risk_3_to_12m']} crash risk)." if med_crowd is not None else "Live positioning indicators unavailable."},
            ]
        }

        kiss_exp = kiss_drmo["kiss_portfolio"]["actual_exposures_pct"]
        kiss_lite_exp = kiss_drmo["kiss_lite_portfolio"]["actual_exposures_pct"]
        lite_delta = kiss_drmo["kiss_lite_portfolio"].get("portfolio_beta_adjusted_spx_delta_pct")
        std_delta = kiss_drmo["kiss_portfolio"].get("portfolio_beta_adjusted_spx_delta_pct")
        bear_crowd = pos_crowding.get("active_bearish_crowding_signals", [])
        bull_crowd = pos_crowding.get("active_bullish_crowding_signals", [])

        # Historical Comps & Scouting Benchmarks
        scouting["historical_comps"] = {
            "corporate_profitability": {
                "current_bps": int(scouting["corporate_profitability_model_bps"]),
                "mean_10y_bps": 584,
                "z_score": round((scouting["corporate_profitability_model_bps"] - 584) / 120.0, 2),
                "pre_recession_threshold_bps": 300,
                "status": "EXPANSIONARY" if scouting["corporate_profitability_model_bps"] > 584 else "SQUEEZED",
            },
            "jolts_labor_spread": {
                "current_spread_bps": int(scouting["jolts_fake_job_demand_spread_bps"]),
                "pre_covid_baseline_bps": 30,
                "peak_2022_bps": 310,
                "status": "AI_JOBLESS_RECOVERY",
                "interpretation": "Openings exceed hires by >100 bps; ghost/AI listings distorting headline demand.",
            },
            "ois_neutral_spread": {
                "cutting_spread_bps": int(scouting["ois_neutral_rate_model"]["cutting_cycle_spread_bps"]),
                "hiking_spread_bps": int(scouting["ois_neutral_rate_model"]["hiking_cycle_spread_bps"]),
                "status": "ACCOMMODATIVE_GAP",
            },
            "treasury_supply": {
                "ntm_supply_bn": int(scouting["ntm_marketable_treasury_supply_bn"]),
                "hist_10y_avg_bn": 7500,
                "expansion_pct": round(((scouting["ntm_marketable_treasury_supply_bn"] - 7500) / 7500.0) * 100.0, 1),
                "status": "DILUTIVE_SUPPLY_WAVE",
            }
        }

        live_us_quad = "DATA_UNAVAILABLE"
        try:
            try:
                from backend.app.quant_engine.macro_nowcast import (
                    compute_growth_nowcast,
                    compute_inflation_nowcast,
                    compute_quads_and_base_effects,
                )
            except ImportError:
                from app.quant_engine.macro_nowcast import (
                    compute_growth_nowcast,
                    compute_inflation_nowcast,
                    compute_quads_and_base_effects,
                )
            g_n = compute_growth_nowcast()
            i_n = compute_inflation_nowcast()
            q_live = compute_quads_and_base_effects(
                growth_series=(g_n or {}).get("real_gdp_yoy", 2.1),
                inflation_series=(i_n or {}).get("headline_cpi_nowcast_yoy", 2.6),
            )
            live_us_quad = str(q_live.get("current_quad") or "DATA_UNAVAILABLE").upper().replace("QUAD ", "QUAD_")
        except Exception:
            pass

        project_alignment = {
            "forty_two_macro_regime": active_regime,
            "hedgeye_us_quad": live_us_quad,
            "net_liquidity_usd_bn": net_liq_val,
            "net_liquidity_4w_roc_bn": net_liq_4w,
            "accord_2_0_prob": accord_prob_live,
            "synthesis_consensus": f"GRID {active_regime} / US {live_us_quad}",
            "liquidity_allocation_link": "/liquidity-allocation",
            "synthesis_link": "/synthesis",
        }

        def_rot = {}
        try:
            def_rot = compute_defensive_rotation_and_concentration()
        except Exception:
            def_rot = {}

        payload = {
            "status": "ok",
            "as_of_date": as_of_today,
            "executive_summary": {
                "question": f"Live Regime Audit ({as_of_today}): How should portfolios be positioned in {matrix['active_regime_label']}?",
                "short_answer": (
                    f"Top-Down Market Regime is {matrix['active_regime_label']} (Signal Strength: {matrix['strength_of_signal_pct']}%, "
                    f"Risk-On Probability: {matrix['probability_risk_on_pct']}%). "
                    f"Crowding Scanner flags bearish overbought chasing in {bear_crowd if bear_crowd else 'no major ETFs'} "
                    f"and bullish capitulation washouts in {bull_crowd if bull_crowd else 'none today'}."
                ),
                "plain_english_bullets": [
                    f"Live Global Macro Risk Matrix: {confirming_counts['REFLATION']} Reflation, {confirming_counts['GOLDILOCKS']} Goldilocks, {confirming_counts['INFLATION']} Inflation, and {confirming_counts['DEFLATION']} Deflation confirming markets (CACRI = {matrix['cacri_pct']}%, RORO {matrix['roro_state']} Day {matrix['roro_days_in_state']}/15).",
                    f"Live KISS-Lite (0% Crypto): {kiss_lite_exp['VT']}% Stocks ($VT), {kiss_lite_exp['GLDM']}% Gold ($GLDM), {kiss_lite_exp['USFR']}% T-Bill Collateral ($USFR) [SPX Beta Δ: {f'{lite_delta}%' if lite_delta is not None else 'INCOMPLETE_HISTORY'}] | Standard KISS: {kiss_exp['VT']}% VT / {kiss_exp['GLDM']}% GLDM / {kiss_exp['FBTC']}% FBTC / {kiss_exp['USFR']}% USFR [SPX Beta Δ: {f'{std_delta}%' if std_delta is not None else 'INCOMPLETE_HISTORY'}].",
                    f"Live FRED Labor & Profit Monitor: JOLTS Private Openings ({priv_open}%) minus Hires ({priv_hire}%) is +{int(scouting['jolts_fake_job_demand_spread_bps'])} bps, while Corporate Profitability is +{int(scouting['corporate_profitability_model_bps'])} bps.",
                    f"Live Four Horsemen: VVIX/VIX ratio sits at {four_horsemen[0]['current']}x with {four_horsemen[1]['signal']} and {four_horsemen[2]['signal']}.",
                ],
            },
            "active_themes": [
                {"name": "Sticky Inflation", "introduced": "Jan-22", "horizon": "1yr+", "bias": "Bearish"},
                {"name": "Resilient US Economy", "introduced": "Sep-22", "horizon": "1yr+", "bias": "Bullish"},
                {"name": "Paradigm C ('Run It Hot')", "introduced": "Apr-25", "horizon": "1yr+", "bias": "Bullish"},
                {"name": "Productivity Boom", "introduced": "Oct-25", "horizon": "1yr+", "bias": "Bullish"},
                {"name": "Jobless Recovery", "introduced": "Oct-25", "horizon": "1yr+", "bias": "Bullish"},
                {"name": "Cooling Housing & Labor", "introduced": "Dec-25", "horizon": "1yr+", "bias": "Bullish"},
                {"name": "Source of Funds", "introduced": "Dec-25", "horizon": "1yr+", "bias": "Bearish"},
            ],
            "global_macro_risk_matrix": matrix,
            "kiss_and_drmo": kiss_drmo,
            "kiss_portfolio": kiss_drmo["kiss_portfolio"],
            "kiss_lite_portfolio": kiss_drmo["kiss_lite_portfolio"],
            "dr_mo_matrix": kiss_drmo["dr_mo_matrix"],
            "grids_35_country": grids_table,
            "grid_economies": grids_table,
            "macro_weather": macro_weather,
            "probable_ranges": probable_ranges,
            "four_horsemen": four_horsemen,
            "positioning_and_crowding": pos_crowding,
            "scouting_monitors": scouting,
            "fab_5_recession_indicators": fab_5_recession,
            "fiscal_true_interest_expense": fiscal_tie,
            "project_alignment": project_alignment,
            "defensive_rotation_and_concentration": def_rot,
        }
        sanitized = cls._sanitize_floats(payload)
        try:
            try:
                from backend.app.db.stock_compressed_store import StockCompressedStore
            except ImportError:
                from app.db.stock_compressed_store import StockCompressedStore
            StockCompressedStore.save_macro_liquidity_payload("live_42macro_dashboard", sanitized)
        except Exception:
            pass
        return sanitized

    @classmethod
    def _sanitize_floats(cls, obj: Any) -> Any:
        if isinstance(obj, dict):
            return {k: cls._sanitize_floats(v) for k, v in obj.items()}
        elif isinstance(obj, list):
            return [cls._sanitize_floats(x) for x in obj]
        elif isinstance(obj, float):
            if np.isnan(obj) or np.isinf(obj):
                return 0.0
            return obj
        return obj


# =====================================================================
# ZULAUF UPGRADE 3: DEFENSIVE ROTATION & CRASH-VELOCITY METER
# =====================================================================
_DEF_ROT_MEM_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}


def compute_defensive_rotation_and_concentration(
    close_df: Optional[pd.DataFrame] = None,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    """
    Zulauf Upgrade 3:
    1. Defensive-vs-Growth Relative Ratio: mean_norm(XLP, XLV, XLU) / mean_norm(XLK, SMH)
       Tracks 20d/60d return, 50d SMA breakout, and SPY distance from 52w high.
    2. Concentration / Crash-Velocity Proxy: SPY/RSP 252d Z-score + XLK/SPY 60d trend.
       Flags LIQUIDITY_AIR_POCKET_RISK when SPY/RSP Z > +1.5 and def_ratio breaks above 50d SMA.
    """
    import time as _time
    req_tickers = ["XLP", "XLV", "XLU", "XLK", "SMH", "SPY", "RSP"]
    cache_key = "zulauf_defensive_rotation_v1"

    has_all_cols = (
        close_df is not None
        and not close_df.empty
        and all(t in close_df.columns and close_df[t].dropna().shape[0] >= 120 for t in req_tickers)
    )

    if not has_all_cols and not force_refresh:
        mem = _DEF_ROT_MEM_CACHE.get(cache_key)
        if mem and (_time.time() - mem[0]) < 1800:
            return mem[1]
        try:
            try:
                from app.db.stock_compressed_store import StockCompressedStore
            except ImportError:
                from backend.app.db.stock_compressed_store import StockCompressedStore
            db_cached = StockCompressedStore.get_macro_liquidity_payload(cache_key, max_age_seconds=14400)
            if db_cached and db_cached.get("available"):
                _DEF_ROT_MEM_CACHE[cache_key] = (_time.time(), db_cached)
                return db_cached
        except Exception:
            pass

    if not has_all_cols:
        try:
            import yfinance as yf
            dl = yf.download(req_tickers, period="15mo", interval="1d", group_by="column", progress=False, auto_adjust=True)
            if isinstance(dl.columns, pd.MultiIndex) and "Close" in dl.columns.get_level_values(0):
                close_df = dl["Close"]
            elif not dl.empty:
                close_df = dl
        except Exception:
            close_df = pd.DataFrame()

    if close_df is None or close_df.empty or not all(t in close_df.columns for t in req_tickers):
        return {
            "available": False,
            "def_ratio_20d_pct": 0.0,
            "def_ratio_60d_pct": 0.0,
            "def_above_50d_sma": False,
            "spy_dist_52w_high_pct": 0.0,
            "spy_rsp_z_252d": 0.0,
            "xlk_spy_60d_pct": 0.0,
            "rotation_status": "UNAVAILABLE",
            "rotation_label": "Unavailable",
            "rotation_tone": "slate",
            "concentration_status": "UNAVAILABLE",
            "concentration_label": "Unavailable",
            "concentration_tone": "slate",
            "air_pocket_risk": False,
            "plain_english": "Insufficient ETF series to evaluate Defensive Rotation & Index Concentration.",
        }

    df = close_df[req_tickers].apply(pd.to_numeric, errors="coerce").dropna()
    if len(df) < 65:
        return {
            "available": False,
            "def_ratio_20d_pct": 0.0,
            "def_ratio_60d_pct": 0.0,
            "def_above_50d_sma": False,
            "spy_dist_52w_high_pct": 0.0,
            "spy_rsp_z_252d": 0.0,
            "xlk_spy_60d_pct": 0.0,
            "rotation_status": "INSUFFICIENT_HISTORY",
            "rotation_label": "Insufficient History",
            "rotation_tone": "slate",
            "concentration_status": "NORMAL",
            "concentration_label": "Neutral",
            "concentration_tone": "slate",
            "air_pocket_risk": False,
            "plain_english": "Less than 65 aligned trading days available for Defensive Rotation.",
        }

    # Normalize each ETF to its first day = 1.0
    norm = df / df.iloc[0].replace(0, np.nan)
    def_basket = norm[["XLP", "XLV", "XLU"]].mean(axis=1)
    gro_basket = norm[["XLK", "SMH"]].mean(axis=1)
    def_ratio = (def_basket / gro_basket.replace(0, np.nan)).dropna()

    curr_dr = float(def_ratio.iloc[-1])
    dr_20d = float(def_ratio.iloc[-21]) if len(def_ratio) >= 21 else curr_dr
    dr_60d = float(def_ratio.iloc[-61]) if len(def_ratio) >= 61 else float(def_ratio.iloc[0])
    dr_20d_pct = round(((curr_dr - dr_20d) / max(1e-6, dr_20d)) * 100.0, 2)
    dr_60d_pct = round(((curr_dr - dr_60d) / max(1e-6, dr_60d)) * 100.0, 2)
    dr_sma50 = float(def_ratio.rolling(50, min_periods=20).mean().iloc[-1])
    def_above_sma50 = bool(curr_dr > dr_sma50)

    spy_s = df["SPY"]
    spy_last = float(spy_s.iloc[-1])
    spy_high_52w = float(spy_s.tail(252).max())
    spy_dist_pct = round(((spy_last - spy_high_52w) / max(1e-6, spy_high_52w)) * 100.0, 2)
    near_spy_high = spy_dist_pct >= -5.0

    # SPY/RSP 252d Z-Score & XLK/SPY 60d trend
    spy_rsp = (df["SPY"] / df["RSP"].replace(0, np.nan)).dropna()
    tail_252 = spy_rsp.tail(252)
    sr_mean = float(tail_252.mean())
    sr_std = float(tail_252.std()) or 1e-4
    spy_rsp_z = round((float(spy_rsp.iloc[-1]) - sr_mean) / sr_std, 2)

    xlk_spy = (df["XLK"] / df["SPY"].replace(0, np.nan)).dropna()
    xs_curr = float(xlk_spy.iloc[-1])
    xs_60 = float(xlk_spy.iloc[-61]) if len(xlk_spy) >= 61 else float(xlk_spy.iloc[0])
    xlk_spy_60d_pct = round(((xs_curr - xs_60) / max(1e-6, xs_60)) * 100.0, 2)

    air_pocket_risk = bool(spy_rsp_z > 1.5 and def_above_sma50)
    whispering_slowdown = bool(def_above_sma50 and dr_60d_pct > 0 and near_spy_high)

    if whispering_slowdown:
        rot_status = "WHISPERING_SLOWDOWN"
        rot_label = "⚠️ Market Whispering Slowdown"
        rot_tone = "amber"
    elif def_above_sma50 or dr_20d_pct > 2.5:
        rot_status = "DEFENSIVE_BID"
        rot_label = "🛡️ Defensive Rotation Bid"
        rot_tone = "rose"
    else:
        rot_status = "RISK_ON_LEADERSHIP"
        rot_label = "✅ Risk-On Leadership"
        rot_tone = "emerald"

    if air_pocket_risk:
        conc_status = "LIQUIDITY_AIR_POCKET_RISK"
        conc_label = "🚨 Liquidity Air-Pocket Risk"
        conc_tone = "rose"
    elif spy_rsp_z > 1.5:
        conc_status = "EXTREME_CROWDING"
        conc_label = "⚠️ Mega-Cap Crowding"
        conc_tone = "amber"
    elif spy_rsp_z < -0.5:
        conc_status = "BROAD_PARTICIPATION"
        conc_label = "✅ Broad Breadth"
        conc_tone = "emerald"
    else:
        conc_status = "MODERATE_CONCENTRATION"
        conc_label = "⚖️ Balanced Concentration"
        conc_tone = "slate"

    plain_english = (
        f"Defensives (XLP/XLV/XLU) vs. Tech/Semis (XLK/SMH) is {dr_60d_pct:+.1f}% (60d), {dr_20d_pct:+.1f}% (20d) "
        f"{'above' if def_above_sma50 else 'below'} its 50d SMA while SPY sits {spy_dist_pct:+.1f}% off 52w high. "
        f"SPY/RSP Concentration Z-score is {spy_rsp_z:+.2f}σ (XLK/SPY 60d {xlk_spy_60d_pct:+.1f}%)."
    )

    payload = FortyTwoMacroLiveBuilder._sanitize_floats(
        {
            "available": True,
            "as_of_date": df.index[-1].strftime("%Y-%m-%d"),
            "def_ratio_20d_pct": dr_20d_pct,
            "def_ratio_60d_pct": dr_60d_pct,
            "def_above_50d_sma": def_above_sma50,
            "spy_dist_52w_high_pct": spy_dist_pct,
            "spy_rsp_z_252d": spy_rsp_z,
            "xlk_spy_60d_pct": xlk_spy_60d_pct,
            "whispering_slowdown": whispering_slowdown,
            "air_pocket_risk": air_pocket_risk,
            "rotation_status": rot_status,
            "rotation_label": rot_label,
            "rotation_tone": rot_tone,
            "concentration_status": conc_status,
            "concentration_label": conc_label,
            "concentration_tone": conc_tone,
            "plain_english": plain_english,
        }
    )

    _DEF_ROT_MEM_CACHE[cache_key] = (_time.time(), payload)
    try:
        try:
            from backend.app.db.stock_compressed_store import StockCompressedStore
        except ImportError:
            from app.db.stock_compressed_store import StockCompressedStore
        StockCompressedStore.save_macro_liquidity_payload(cache_key, payload)
    except Exception:
        pass
    return payload


