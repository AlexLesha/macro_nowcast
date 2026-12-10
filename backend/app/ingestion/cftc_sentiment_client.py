"""
backend/app/ingestion/cftc_sentiment_client.py
Resolves Audit Item #17:
Queries the live CFTC Socrata Open Data API (6dca-aqww.json) for Non-Commercial Net Positioning % of Open Interest
and 52-Week Percentiles across ES (S&P 500), ZN (10Y Treasury), DX (US Dollar), GC (Gold), CL (Crude Oil), and BTC.
"""

import io
import logging
from datetime import datetime, date, timezone
from typing import List, Dict, Any, Optional
import httpx
import numpy as np
import pandas as pd
from sqlalchemy.orm import Session
from app.models.db_models import MacroSeries, IntelligenceDelta

try:
    from app.db.historical_policy import (
        should_update_existing_row,
        values_materially_equal,
    )
except ImportError:
    from backend.app.db.historical_policy import (
        should_update_existing_row,
        values_materially_equal,
    )

logger = logging.getLogger("macropulse.cftc_client")

CFTC_CONTRACT_CODES = {
    "US_EQUITIES_ES": {"code": "13874A", "name": "E-MINI S&P 500", "ticker": "SPY"},
    "US_TREASURYS_10Y": {"code": "043602", "name": "10-YEAR US TREASURY NOTES", "ticker": "TLT"},
    "US_DOLLAR_DXY": {"code": "098662", "name": "US DOLLAR INDEX", "ticker": "UUP"},
    "GOLD_GC": {"code": "088691", "name": "GOLD", "ticker": "GLD"},
    "CRUDE_OIL_WTI": {"code": "067651", "name": "WTI CRUDE OIL", "ticker": "USO"},
    "BITCOIN_CME": {"code": "133741", "name": "CME BITCOIN FUTURES", "ticker": "IBIT"},
}

SOCRATA_URL = "https://publicreporting.cftc.gov/resource/6dca-aqww.json"
DISAGG_FUTURES_ONLY_URL = "https://publicreporting.cftc.gov/resource/72hh-3qpy.json"
DISAGG_SOCRATA_URL = "https://publicreporting.cftc.gov/resource/kh3c-gbw2.json"
TFF_SOCRATA_URL = "https://publicreporting.cftc.gov/resource/gpe5-46if.json"

_CFTC_156W_CACHE_KEY = "cftc_cot_156w_master_v1"

# Canonical 20-Contract 156-Week Disaggregated (8) + TFF (12) Master Map
CFTC_20_CONTRACT_156W_MAP: Dict[str, Dict[str, str]] = {
    # Disaggregated Futures Only (72hh-3qpy.json): Commercial (Prod/Merc) vs Managed Money
    "CL":  {"code": "067651", "report": "disagg", "name": "WTI Crude Oil", "ticker": "USO", "group": "Energy"},
    "NG":  {"code": "023651", "report": "disagg", "name": "Henry Hub Natural Gas", "ticker": "UNG", "group": "Energy"},
    "GC":  {"code": "088691", "report": "disagg", "name": "COMEX Gold", "ticker": "GLD", "group": "Metals"},
    "SI":  {"code": "084691", "report": "disagg", "name": "COMEX Silver", "ticker": "SLV", "group": "Metals"},
    "HG":  {"code": "085692", "report": "disagg", "name": "COMEX Copper", "ticker": "CPER", "group": "Metals"},
    "ZC":  {"code": "002602", "report": "disagg", "name": "CBOT Corn", "ticker": "CORN", "group": "Ag"},
    "ZS":  {"code": "005602", "report": "disagg", "name": "CBOT Soybeans", "ticker": "SOYB", "group": "Ag"},
    "ZW":  {"code": "001602", "report": "disagg", "name": "CBOT SRW Wheat", "ticker": "WEAT", "group": "Ag"},
    # Traders in Financial Futures (gpe5-46if.json): Asset Manager vs Leveraged Funds
    "ES":  {"code": "13874A", "report": "tff", "name": "E-Mini S&P 500", "ticker": "SPY", "group": "Equities"},
    "NQ":  {"code": "209742", "report": "tff", "name": "E-Mini Nasdaq-100", "ticker": "QQQ", "group": "Equities"},
    "RTY": {"code": "239742", "report": "tff", "name": "E-Mini Russell 2000", "ticker": "IWM", "group": "Equities"},
    "ZN":  {"code": "043602", "report": "tff", "name": "10-Year US Treasury Note", "ticker": "IEF", "group": "Rates"},
    "ZT":  {"code": "042601", "report": "tff", "name": "2-Year US Treasury Note", "ticker": "SHY", "group": "Rates"},
    "ZB":  {"code": "020601", "report": "tff", "name": "30-Year US Treasury Bond", "ticker": "TLT", "group": "Rates"},
    "6E":  {"code": "099741", "report": "tff", "name": "CME Euro FX", "ticker": "FXE", "group": "FX"},
    "6J":  {"code": "097741", "report": "tff", "name": "CME Japanese Yen", "ticker": "FXY", "group": "FX"},
    "6B":  {"code": "096742", "report": "tff", "name": "CME British Pound", "ticker": "FXB", "group": "FX"},
    "6A":  {"code": "232741", "report": "tff", "name": "CME Australian Dollar", "ticker": "FXA", "group": "FX"},
    "DX":  {"code": "098662", "report": "tff", "name": "ICE US Dollar Index", "ticker": "UUP", "group": "FX"},
    "VX":  {"code": "1170E1", "report": "tff", "name": "CBOE VIX Futures", "ticker": "VIXY", "group": "Vol"},
}

# Full 26 Commodities & FX universe mapped to CFTC Disaggregated (kh3c-gbw2) & TFF (gpe5-46if) contract codes
COMMODITIES_FX_26_CFTC_MAP: Dict[str, Dict[str, str]] = {
    # Precious & Industrial Metals
    "GLD":  {"code": "088691", "report": "disagg", "name": "COMEX Gold", "group": "Metals"},
    "SLV":  {"code": "084691", "report": "disagg", "name": "COMEX Silver", "group": "Metals"},
    "GDX":  {"code": "088691", "report": "disagg", "name": "Gold Miners (GC Proxy)", "group": "Metals"},
    "SIL":  {"code": "084691", "report": "disagg", "name": "Silver Miners (SI Proxy)", "group": "Metals"},
    "PPLT": {"code": "076651", "report": "disagg", "name": "NYMEX Platinum", "group": "Metals"},
    "COPX": {"code": "085692", "report": "disagg", "name": "Copper Miners (HG Proxy)", "group": "Industrial Metals"},
    "CPER": {"code": "085692", "report": "disagg", "name": "COMEX Copper Grade #1", "group": "Industrial Metals"},
    "XME":  {"code": "085692", "report": "disagg", "name": "Metals & Mining (HG Proxy)", "group": "Industrial Metals"},
    "URA":  {"code": "067651", "report": "disagg", "name": "Uranium & Nuclear Energy", "group": "Energy"},
    # Energy
    "USO":  {"code": "067651", "report": "disagg", "name": "NYMEX WTI Crude Oil", "group": "Energy"},
    "UNG":  {"code": "023651", "report": "disagg", "name": "NYMEX Henry Hub Natural Gas", "group": "Energy"},
    "XOP":  {"code": "067651", "report": "disagg", "name": "E&P Energy (WTI Proxy)", "group": "Energy"},
    "OIH":  {"code": "067651", "report": "disagg", "name": "Oil Services (WTI Proxy)", "group": "Energy"},
    # Agriculture & Softs
    "DBA":  {"code": "002602", "report": "disagg", "name": "Ag Basket (Corn/Soy/Wheat/Sugar)", "group": "Ag/Softs"},
    "CORN": {"code": "002602", "report": "disagg", "name": "CBOT Corn", "group": "Ag/Softs"},
    "WEAT": {"code": "001602", "report": "disagg", "name": "CBOT SRW Wheat", "group": "Ag/Softs"},
    "SOYB": {"code": "005602", "report": "disagg", "name": "CBOT Soybeans", "group": "Ag/Softs"},
    "CANE": {"code": "080732", "report": "disagg", "name": "ICE Sugar #11", "group": "Ag/Softs"},
    "DBC":  {"code": "067651", "report": "disagg", "name": "Broad Commodities Basket", "group": "Broad Commodities"},
    "PDBC": {"code": "067651", "report": "disagg", "name": "Optimum Yield Commodities", "group": "Broad Commodities"},
    # FX (Traders in Financial Futures - gpe5-46if)
    "UUP":  {"code": "098662", "report": "tff", "name": "ICE US Dollar Index (DXY)", "group": "FX"},
    "FXE":  {"code": "099741", "report": "tff", "name": "CME Euro FX", "group": "FX"},
    "FXY":  {"code": "097741", "report": "tff", "name": "CME Japanese Yen", "group": "FX"},
    "FXB":  {"code": "096742", "report": "tff", "name": "CME British Pound", "group": "FX"},
    "FXA":  {"code": "232741", "report": "tff", "name": "CME Australian Dollar", "group": "FX"},
    "FXC":  {"code": "090741", "report": "tff", "name": "CME Canadian Dollar", "group": "FX"},
}


class CftcSentimentClient:
    """Ingests CFTC Commitment of Traders (COT) positioning data from live CFTC Socrata Open Data feeds."""

    def __init__(self):
        self.headers = {"User-Agent": "MacroPulseAlpha/2.0"}

    def fetch_cot_summary(self) -> List[Dict[str, Any]]:
        """Parses recent institutional non-commercial net positioning across key macro contracts from live Socrata API."""
        benchmarks: List[Dict[str, Any]] = []
        codes = [m["code"] for m in CFTC_CONTRACT_CODES.values()]
        code_str = ",".join(f"'{c}'" for c in codes)

        try:
            with httpx.Client(headers=self.headers, timeout=10.0) as client:
                params = {
                    "$where": f"cftc_contract_market_code in({code_str})",
                    "$order": "report_date_as_yyyy_mm_dd DESC",
                    "$limit": 200 * len(CFTC_CONTRACT_CODES),  # True 156-week (3Y) lookback across all contracts with buffer
                }
                r = client.get(SOCRATA_URL, params=params)
                if r.status_code == 200:
                    rows = r.json()
                    # Group rows by contract code
                    by_code: Dict[str, List[Dict[str, Any]]] = {}
                    for row in rows:
                        c_code = str(row.get("cftc_contract_market_code", ""))
                        by_code.setdefault(c_code, []).append(row)

                    for key, meta in CFTC_CONTRACT_CODES.items():
                        c_rows = by_code.get(meta["code"], [])
                        if c_rows:
                            net_pct_series = []
                            net_positions = []
                            for row in c_rows[:156]:
                                oi = max(1.0, float(row.get("open_interest_all", 100000) or 100000))
                                nc_long = float(row.get("noncomm_positions_long_all", 0) or 0)
                                nc_short = float(row.get("noncomm_positions_short_all", 0) or 0)
                                net_pos = nc_long - nc_short
                                net_positions.append(net_pos)
                                net_pct_series.append((net_pos / oi) * 100.0)

                            curr_net_pos = int(net_positions[0])
                            curr_net_pct = round(net_pct_series[0], 2)
                            s3_min, s3_max = min(net_pct_series), max(net_pct_series)
                            pct_3y = round(((curr_net_pct - s3_min) / max(1e-6, s3_max - s3_min)) * 100.0, 1)

                            slice_52 = net_pct_series[:52]
                            s52_min, s52_max = min(slice_52), max(slice_52)
                            pct_52w = round(((curr_net_pct - s52_min) / max(1e-6, s52_max - s52_min)) * 100.0, 1)
                            unwind_4w = round(curr_net_pct - net_pct_series[min(4, len(net_pct_series) - 1)], 2)

                            if pct_3y >= 80.0:
                                sentiment = "EXTREME_LONG_CROWDED"
                            elif pct_3y >= 60.0:
                                sentiment = "OVERWEIGHT_LONG"
                            elif pct_3y <= 20.0:
                                sentiment = "CROWDED_SHORT"
                            elif pct_3y <= 40.0:
                                sentiment = "MODERATELY_SHORT"
                            else:
                                sentiment = "NEUTRAL"

                            benchmarks.append({
                                "contract": meta["name"],
                                "contract_name": meta["name"],
                                "name": meta["name"],
                                "ticker": meta["ticker"],
                                "net_position": curr_net_pos,
                                "net_position_contracts": curr_net_pos,
                                "net_pct_of_oi": curr_net_pct,
                                "net_noncommercial_pct_oi": curr_net_pct,
                                "percentile_3y": pct_3y,
                                "percentile_52w": pct_52w,
                                "unwind_velocity_4w_pct": unwind_4w,
                                "sentiment": sentiment,
                                "report_date": c_rows[0].get("report_date_as_yyyy_mm_dd", "")[:10],
                            })
                            continue
        except Exception as e:
            logger.warning(f"Error fetching live CFTC Socrata COT: {e}")

        return benchmarks

    @classmethod
    async def fetch_cot_summary_dict(cls) -> Dict[str, Any]:
        """Returns dict keyed by contract name for API endpoints."""
        inst = cls()
        list_res = inst.fetch_cot_summary()
        return {item["contract"]: item for item in list_res}

    @staticmethod
    def _parse_report_date(raw_date: Any, fallback: date) -> date:
        if isinstance(raw_date, date) and not isinstance(raw_date, datetime):
            return raw_date
        if isinstance(raw_date, datetime):
            return raw_date.date()
        if isinstance(raw_date, str) and len(raw_date.strip()) >= 10:
            try:
                return datetime.strptime(raw_date.strip()[:10], "%Y-%m-%d").date()
            except ValueError:
                pass
        return fallback

    def ingest_cftc_sentiment(
        self,
        db: Session,
        benchmarks: Optional[List[Dict[str, Any]]] = None,
        full_historical_resync: bool = False,
    ) -> int:
        """Stores CFTC positioning indicators keyed by actual report_date into MacroSeries."""
        if benchmarks is None:
            benchmarks = self.fetch_cot_summary()
        if not benchmarks:
            return 0
        now = datetime.now(timezone.utc)
        today_d = now.date()

        item_dates = [
            self._parse_report_date(item.get("report_date"), today_d)
            for item in benchmarks
        ]
        target_ids = [f"CFTC_COT_{item['ticker']}" for item in benchmarks]
        unique_dates = list(set(item_dates))

        existing_map = {
            (r.series_id, r.date): r
            for r in db.query(MacroSeries)
            .filter(MacroSeries.series_id.in_(target_ids), MacroSeries.date.in_(unique_dates))
            .all()
        }

        written = 0
        for item, rec_date in zip(benchmarks, item_dates):
            series_id = f"CFTC_COT_{item['ticker']}"
            val = float(item["net_position"])
            z_val = round((item.get("percentile_52w", item.get("percentile_3y", 50.0)) - 50.0) / 25.0, 2)
            existing = existing_map.get((series_id, rec_date))
            if not existing:
                existing = MacroSeries(
                    series_id=series_id,
                    source="CFTC_COT",
                    date=rec_date,
                    value=val,
                    z_score_3y=z_val,
                    updated_at=now,
                )
                db.add(existing)
                existing_map[(series_id, rec_date)] = existing
                written += 1
            else:
                if not should_update_existing_row(
                    series_id,
                    rec_date,
                    today=today_d,
                    full_historical_resync=full_historical_resync,
                ):
                    continue
                if values_materially_equal(existing.value, val) and values_materially_equal(existing.z_score_3y, z_val):
                    continue
                existing.value = val
                existing.z_score_3y = z_val
                existing.updated_at = now
                written += 1

        try:
            db.commit()
            return written
        except Exception as e:
            db.rollback()
            logger.error(f"Error persisting CFTC COT records: {e}")
            return 0

    def fetch_disaggregated_and_tff_summary(
        self,
        force_refresh: bool = False,
        force_network: bool = True,
    ) -> List[Dict[str, Any]]:
        """
        Fetches 156-week (3Y) CFTC Disaggregated (`kh3c-gbw2.json`) and TFF (`gpe5-46if.json`)
        positioning across all 26 Commodities & FX proxies, computing Commercial & Speculative
        net % OI, 156w/52w percentiles, and 4-week unwind velocity. Cached via StockCompressedStore (6h).
        """
        cache_key = "cftc_cot_disagg_tff_v1"
        if (not force_refresh) or (not force_network):
            try:
                try:
                    from app.db.stock_compressed_store import StockCompressedStore
                except ImportError:
                    from backend.app.db.stock_compressed_store import StockCompressedStore
                cached = StockCompressedStore.get_macro_liquidity_payload(cache_key, max_age_seconds=12 * 3600)
                if cached and isinstance(cached.get("items"), list) and cached["items"]:
                    return cached["items"]
            except Exception:
                pass

        if not force_network:
            return []

        disagg_codes = sorted({v["code"] for v in COMMODITIES_FX_26_CFTC_MAP.values() if v["report"] == "disagg"})
        tff_codes = sorted({v["code"] for v in COMMODITIES_FX_26_CFTC_MAP.values() if v["report"] == "tff"})
        disagg_by_code: Dict[str, List[Dict[str, Any]]] = {}
        tff_by_code: Dict[str, List[Dict[str, Any]]] = {}

        try:
            with httpx.Client(headers=self.headers, timeout=12.0) as client:
                if disagg_codes:
                    d_str = ",".join(f"'{c}'" for c in disagg_codes)
                    r_d = client.get(
                        DISAGG_SOCRATA_URL,
                        params={
                            "$where": f"cftc_contract_market_code in({d_str})",
                            "$order": "report_date_as_yyyy_mm_dd DESC",
                            "$limit": max(2500, 180 * len(disagg_codes)),
                        },
                    )
                    if r_d.status_code == 200:
                        for row in r_d.json() or []:
                            disagg_by_code.setdefault(str(row.get("cftc_contract_market_code", "")), []).append(row)

                if tff_codes:
                    t_str = ",".join(f"'{c}'" for c in tff_codes)
                    r_t = client.get(
                        TFF_SOCRATA_URL,
                        params={
                            "$where": f"cftc_contract_market_code in({t_str})",
                            "$order": "report_date_as_yyyy_mm_dd DESC",
                            "$limit": max(2500, 180 * len(tff_codes)),
                        },
                    )
                    if r_t.status_code == 200:
                        for row in r_t.json() or []:
                            tff_by_code.setdefault(str(row.get("cftc_contract_market_code", "")), []).append(row)
        except Exception as e:
            logger.warning(f"[CftcSentimentClient] Disagg/TFF fetch notice: {e}")

        items: List[Dict[str, Any]] = []
        for ticker, meta in COMMODITIES_FX_26_CFTC_MAP.items():
            code = meta["code"]
            rep_type = meta["report"]
            c_rows = (disagg_by_code if rep_type == "disagg" else tff_by_code).get(code, [])
            if not c_rows:
                continue

            comm_series: List[float] = []
            spec_series: List[float] = []
            for row in c_rows[:156]:
                oi = max(1.0, float(row.get("open_interest_all") or 100000.0))
                if rep_type == "disagg":
                    c_long = float(row.get("prod_merc_positions_long") or 0.0)
                    c_short = float(row.get("prod_merc_positions_short") or 0.0)
                    m_long = float(row.get("m_money_positions_long_all") or 0.0)
                    m_short = float(row.get("m_money_positions_short_all") or 0.0)
                else:
                    # TFF: Dealer + Asset Manager vs Leveraged Money
                    c_long = float(row.get("asset_mgr_positions_long") or 0.0)
                    c_short = float(row.get("asset_mgr_positions_short") or 0.0)
                    m_long = float(row.get("lev_money_positions_long") or 0.0)
                    m_short = float(row.get("lev_money_positions_short") or 0.0)
                comm_series.append(((c_long - c_short) / oi) * 100.0)
                spec_series.append(((m_long - m_short) / oi) * 100.0)

            curr_comm = round(comm_series[0], 2)
            curr_spec = round(spec_series[0], 2)
            c3_min, c3_max = min(comm_series), max(comm_series)
            s3_min, s3_max = min(spec_series), max(spec_series)

            comm_pct_3y = round(((curr_comm - c3_min) / max(1e-6, c3_max - c3_min)) * 100.0, 1)
            spec_pct_3y = round(((curr_spec - s3_min) / max(1e-6, s3_max - s3_min)) * 100.0, 1)
            slice_52 = comm_series[:52]
            c52_min, c52_max = min(slice_52), max(slice_52)
            comm_pct_52w = round(((curr_comm - c52_min) / max(1e-6, c52_max - c52_min)) * 100.0, 1)

            idx_4w = min(4, len(comm_series) - 1)
            comm_unwind_4w = round(curr_comm - comm_series[idx_4w], 2)
            spec_unwind_4w = round(curr_spec - spec_series[idx_4w], 2)

            if comm_pct_3y >= 80.0 and spec_pct_3y <= 25.0:
                extreme_signal = "COMMERCIAL_BULLISH_CAPITULATION"
            elif comm_pct_3y <= 20.0 and spec_pct_3y >= 80.0:
                extreme_signal = "SPECULATIVE_CROWDED_TOP"
            elif abs(comm_unwind_4w) >= 3.0 and (comm_pct_3y >= 70.0 or spec_pct_3y <= 30.0):
                extreme_signal = "COMMERCIAL_UNWIND_BULLISH"
            else:
                extreme_signal = "NEUTRAL"

            items.append({
                "ticker": ticker,
                "contract": meta["name"],
                "group": meta["group"],
                "report_source": "DISAGGREGATED" if rep_type == "disagg" else "TFF",
                "cftc_code": code,
                "commercial_net_pct_oi": curr_comm,
                "managed_money_net_pct_oi": curr_spec,
                "percentile_3y": comm_pct_3y,
                "spec_percentile_3y": spec_pct_3y,
                "percentile_52w": comm_pct_52w,
                "velocity_4w_pct": comm_unwind_4w,
                "unwind_velocity_4w_pct": comm_unwind_4w,
                "spec_unwind_velocity_4w_pct": spec_unwind_4w,
                "extreme_signal": extreme_signal,
                "weeks_sampled": len(comm_series),
                "report_date": str(c_rows[0].get("report_date_as_yyyy_mm_dd") or "")[:10],
            })

        if items:
            try:
                try:
                    from app.db.stock_compressed_store import StockCompressedStore
                except ImportError:
                    from backend.app.db.stock_compressed_store import StockCompressedStore
                StockCompressedStore.save_macro_liquidity_payload(
                    cache_key,
                    {"as_of_utc": datetime.now(timezone.utc).isoformat(), "items": items},
                )
            except Exception as e:
                logger.debug(f"[CftcSentimentClient] Disagg/TFF DB save notice: {e}")

        return items

    @classmethod
    def get_cached_156w_summary(cls) -> Dict[str, Any]:
        """Fast DB read for cached 20-contract 156-week Disaggregated + TFF summary."""
        try:
            try:
                from app.db.stock_compressed_store import StockCompressedStore
            except ImportError:
                from backend.app.db.stock_compressed_store import StockCompressedStore
            cached = StockCompressedStore.get_macro_liquidity_payload(_CFTC_156W_CACHE_KEY, max_age_seconds=7 * 86400)
            if cached and isinstance(cached.get("items"), list):
                return cached
        except Exception as e:
            logger.debug(f"[CftcSentimentClient] 156w cache read notice: {e}")
        return {"status": "DATA_UNAVAILABLE", "contracts_count": 0, "extremes_count": 0, "items": []}

    def fetch_156w_master_summary(
        self,
        force_refresh: bool = False,
        force_network: bool = True,
    ) -> Dict[str, Any]:
        """
        Fetches true 156-week (3-year, limit=200/contract) CFTC Disaggregated Futures Only (`72hh-3qpy.json`)
        and Traders in Financial Futures (`gpe5-46if.json`) across 20 macro/commodity contracts.
        Computes:
          - `comm_net_pct_oi`, `spec_net_pct_oi`
          - `comm_pctile_3y`, `spec_pctile_3y` (0-100 over 156w)
          - `unwind_velocity_4w` (4-week delta in `spec_net_pct_oi`)
          - `signal` (`BULLISH_UNWIND`, `BEARISH_UNWIND`, `CROWDED_LONG`, `CROWDED_SHORT`, `NEUTRAL`)
        Persisted weekly in `macro_liquidity_cache` under `cftc_cot_156w_master_v1`.
        """
        if (not force_refresh) or (not force_network):
            cached = self.get_cached_156w_summary()
            if cached.get("status") == "ok" and cached.get("items"):
                return cached
        if not force_network:
            return {"status": "DATA_UNAVAILABLE", "contracts_count": 0, "extremes_count": 0, "items": []}

        disagg_codes = sorted({v["code"] for v in CFTC_20_CONTRACT_156W_MAP.values() if v["report"] == "disagg"})
        tff_codes = sorted({v["code"] for v in CFTC_20_CONTRACT_156W_MAP.values() if v["report"] == "tff"})
        disagg_by_code: Dict[str, List[Dict[str, Any]]] = {}
        tff_by_code: Dict[str, List[Dict[str, Any]]] = {}
        fetch_errors: List[str] = []

        try:
            with httpx.Client(headers=self.headers, timeout=15.0) as client:
                if disagg_codes:
                    d_str = ",".join(f"'{c}'" for c in disagg_codes)
                    r_d = client.get(
                        DISAGG_FUTURES_ONLY_URL,
                        params={
                            "$where": f"cftc_contract_market_code in({d_str})",
                            "$order": "report_date_as_yyyy_mm_dd DESC",
                            "$limit": 200 * len(disagg_codes),
                        },
                    )
                    if r_d.status_code == 200:
                        for row in r_d.json() or []:
                            disagg_by_code.setdefault(str(row.get("cftc_contract_market_code", "")), []).append(row)
                    else:
                        fetch_errors.append(f"Disagg HTTP {r_d.status_code}")

                if tff_codes:
                    t_str = ",".join(f"'{c}'" for c in tff_codes)
                    r_t = client.get(
                        TFF_SOCRATA_URL,
                        params={
                            "$where": f"cftc_contract_market_code in({t_str})",
                            "$order": "report_date_as_yyyy_mm_dd DESC",
                            "$limit": 200 * len(tff_codes),
                        },
                    )
                    if r_t.status_code == 200:
                        for row in r_t.json() or []:
                            tff_by_code.setdefault(str(row.get("cftc_contract_market_code", "")), []).append(row)
                    else:
                        fetch_errors.append(f"TFF HTTP {r_t.status_code}")
        except Exception as exc:
            err_msg = f"{type(exc).__name__}: {exc}"
            logger.warning(f"[CftcSentimentClient] 156w master Socrata error: {err_msg}")
            return {
                "status": "UPSTREAM_UNAVAILABLE",
                "error": err_msg,
                "contracts_count": 0,
                "extremes_count": 0,
                "items": [],
            }

        items: List[Dict[str, Any]] = []
        for sym, meta in CFTC_20_CONTRACT_156W_MAP.items():
            code = meta["code"]
            rep_type = meta["report"]
            c_rows = (disagg_by_code if rep_type == "disagg" else tff_by_code).get(code, [])
            if not c_rows:
                continue

            comm_series: List[float] = []
            spec_series: List[float] = []
            for row in c_rows[:156]:
                oi_raw = row.get("open_interest_all")
                if oi_raw is None or float(oi_raw) <= 0:
                    continue
                oi = float(oi_raw)
                if rep_type == "disagg":
                    c_long = float(row.get("prod_merc_positions_long") or 0.0)
                    c_short = float(row.get("prod_merc_positions_short") or 0.0)
                    s_long = float(row.get("m_money_positions_long_all") or 0.0)
                    s_short = float(row.get("m_money_positions_short_all") or 0.0)
                else:
                    # TFF: Asset Manager (Institutional) vs Leveraged Funds (Fast Spec Money)
                    c_long = float(row.get("asset_mgr_positions_long") or 0.0)
                    c_short = float(row.get("asset_mgr_positions_short") or 0.0)
                    s_long = float(row.get("lev_money_positions_long") or 0.0)
                    s_short = float(row.get("lev_money_positions_short") or 0.0)
                comm_series.append(((c_long - c_short) / oi) * 100.0)
                spec_series.append(((s_long - s_short) / oi) * 100.0)

            if not spec_series:
                continue

            curr_comm = round(comm_series[0], 2)
            curr_spec = round(spec_series[0], 2)
            c_min, c_max = min(comm_series), max(comm_series)
            s_min, s_max = min(spec_series), max(spec_series)

            comm_pctile_3y = round(((curr_comm - c_min) / max(1e-6, c_max - c_min)) * 100.0, 1)
            spec_pctile_3y = round(((curr_spec - s_min) / max(1e-6, s_max - s_min)) * 100.0, 1)
            idx_4w = min(4, len(spec_series) - 1)
            unwind_velocity_4w = round(curr_spec - spec_series[idx_4w], 2)

            if spec_pctile_3y <= 15.0 and unwind_velocity_4w > 0.0:
                signal = "BULLISH_UNWIND"
            elif spec_pctile_3y >= 85.0 and unwind_velocity_4w < 0.0:
                signal = "BEARISH_UNWIND"
            elif spec_pctile_3y >= 85.0:
                signal = "CROWDED_LONG"
            elif spec_pctile_3y <= 15.0:
                signal = "CROWDED_SHORT"
            else:
                signal = "NEUTRAL"

            items.append({
                "symbol": sym,
                "ticker": meta["ticker"],
                "contract": meta["name"],
                "group": meta["group"],
                "report_source": "DISAGGREGATED" if rep_type == "disagg" else "TFF",
                "cftc_code": code,
                "comm_net_pct_oi": curr_comm,
                "spec_net_pct_oi": curr_spec,
                "comm_pctile_3y": comm_pctile_3y,
                "spec_pctile_3y": spec_pctile_3y,
                "unwind_velocity_4w": unwind_velocity_4w,
                "signal": signal,
                "weeks_sampled": len(spec_series),
                "report_date": str(c_rows[0].get("report_date_as_yyyy_mm_dd") or "")[:10],
            })

        if not items:
            return {
                "status": "UPSTREAM_UNAVAILABLE",
                "error": "; ".join(fetch_errors) if fetch_errors else "Zero rows returned from CFTC Socrata 156w feeds",
                "contracts_count": 0,
                "extremes_count": 0,
                "items": [],
            }

        extremes_count = sum(1 for x in items if x["signal"] in ("BULLISH_UNWIND", "BEARISH_UNWIND"))
        payload = {
            "status": "ok",
            "as_of_utc": datetime.now(timezone.utc).isoformat(),
            "contracts_count": len(items),
            "extremes_count": extremes_count,
            "items": items,
        }
        try:
            try:
                from app.db.stock_compressed_store import StockCompressedStore
            except ImportError:
                from backend.app.db.stock_compressed_store import StockCompressedStore
            StockCompressedStore.save_macro_liquidity_payload(_CFTC_156W_CACHE_KEY, payload)
        except Exception as e:
            logger.debug(f"[CftcSentimentClient] 156w DB save notice: {e}")

        return payload
