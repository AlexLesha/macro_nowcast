"""
backend/app/ingestion/sec_form4_client.py
=========================================
Free Institutional SEC EDGAR Form 4 Open-Market Insider Cluster Client (Phase 4 Step A1).

Source:
  SEC EDGAR Submissions API: https://data.sec.gov/submissions/CIK{cik10}.json
  Resolves ticker -> cik10 via `SecCompanyMetadata` table first, falling back to
  cached SEC `company_tickers.json`. Strictly respects SEC User-Agent and <= 8 req/sec.

Rules:
- Filters trailing 90 days of Form 4 XML filings strictly to open-market purchases (`P`)
  and open-market sales (`S`), ignoring option grants/exercises (`A`, `M`) and tax (`F`).
- Zero synthetic fallbacks: returns verbatim errors / `"DATA_UNAVAILABLE"` on failure.
"""

import logging
import re
import threading
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import httpx

try:
    from app.db.stock_compressed_store import StockCompressedStore
except ImportError:
    from backend.app.db.stock_compressed_store import StockCompressedStore

logger = logging.getLogger("macropulse.sec_form4")

SEC_HEADERS = {
    "User-Agent": "MacroPulseAlpha/1.0 (institutional-research@macropulse.alpha)",
    "Accept-Encoding": "gzip, deflate",
}

_RATE_LOCK = threading.Lock()
_LAST_SEC_REQ_TS = 0.0
_MIN_SEC_INTERVAL = 0.14  # <= ~7.1 req/sec (strictly below 8 req/sec)
_CACHE_TTL_SEC = 86400    # 24h (Form 4 filings are immutable once settled)


def _sec_get(client: httpx.Client, url: str) -> httpx.Response:
    global _LAST_SEC_REQ_TS
    with _RATE_LOCK:
        now = time.monotonic()
        wait = _MIN_SEC_INTERVAL - (now - _LAST_SEC_REQ_TS)
        if wait > 0:
            time.sleep(wait)
        resp = client.get(url)
        _LAST_SEC_REQ_TS = time.monotonic()
        return resp


def resolve_cik10(ticker: str, cik10_hint: Optional[str] = None) -> Optional[str]:
    clean_tk = (ticker or "").strip().upper()
    if cik10_hint and str(cik10_hint).strip().isdigit():
        return str(cik10_hint).strip().zfill(10)

    try:
        db_meta = StockCompressedStore.get_sec_metadata(clean_tk)
        if db_meta and db_meta.get("cik10"):
            return str(db_meta["cik10"]).strip().zfill(10)
    except Exception:
        pass

    # Cached global SEC company_tickers map (30d TTL)
    try:
        tk_map = StockCompressedStore.get_macro_liquidity_payload(
            "sec_company_tickers_map_v1", max_age_seconds=30 * 86400
        )
        if isinstance(tk_map, dict) and tk_map.get(clean_tk):
            return str(tk_map[clean_tk]).zfill(10)
    except Exception:
        tk_map = None

    try:
        with httpx.Client(headers=SEC_HEADERS, timeout=12.0) as client:
            resp = _sec_get(client, "https://www.sec.gov/files/company_tickers.json")
            if resp.status_code == 200:
                raw = resp.json()
                mapping: Dict[str, str] = {}
                if isinstance(raw, dict):
                    for row in raw.values():
                        t = str(row.get("ticker", "")).strip().upper()
                        c = str(row.get("cik_str", "")).strip()
                        if t and c.isdigit():
                            mapping[t] = c.zfill(10)
                if mapping:
                    StockCompressedStore.save_macro_liquidity_payload(
                        "sec_company_tickers_map_v1", mapping
                    )
                    return mapping.get(clean_tk)
    except Exception as exc:
        logger.debug(f"[SecForm4] company_tickers fallback notice: {exc}")

    return None


def _xml_text(node: Optional[ET.Element], path: str) -> str:
    if node is None:
        return ""
    el = node.find(path)
    if el is not None and el.text:
        return el.text.strip()
    return ""


def _parse_num(raw: str) -> float:
    try:
        return float(raw.replace(",", "").strip())
    except Exception:
        return 0.0


class SecForm4Client:
    """Retrieves and aggregates open-market Form 4 Code-P/Code-S insider clusters."""

    @classmethod
    def fetch_insider_clusters(
        cls,
        ticker: str,
        cik10: Optional[str] = None,
        lookback_days: int = 90,
        force_refresh: bool = False,
    ) -> Dict[str, Any]:
        clean_tk = (ticker or "").strip().upper()
        if not clean_tk:
            return {"status": "DATA_UNAVAILABLE", "error": "Empty ticker"}

        cache_key = f"sec_form4_{lookback_days}d_{clean_tk}"
        if not force_refresh:
            try:
                cached = StockCompressedStore.get_macro_liquidity_payload(
                    cache_key, max_age_seconds=_CACHE_TTL_SEC
                )
                if isinstance(cached, dict) and cached.get("status") == "ok":
                    return {**cached, "_cache_hit": True}
            except Exception:
                pass

        resolved_cik = resolve_cik10(clean_tk, cik10_hint=cik10)
        if not resolved_cik:
            return {
                "status": "DATA_UNAVAILABLE",
                "ticker": clean_tk,
                "error": f"SEC CIK unavailable for {clean_tk}",
            }

        cutoff_dt = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).date()
        sub_url = f"https://data.sec.gov/submissions/CIK{resolved_cik}.json"

        try:
            with httpx.Client(headers=SEC_HEADERS, timeout=12.0) as client:
                resp = _sec_get(client, sub_url)
                if resp.status_code != 200:
                    return {
                        "status": "UPSTREAM_UNAVAILABLE",
                        "ticker": clean_tk,
                        "cik10": resolved_cik,
                        "error": f"SEC Submissions HTTP {resp.status_code}",
                    }
                sub_json = resp.json()

                recent = (sub_json.get("filings") or {}).get("recent") or {}
                forms = recent.get("form") or []
                fdates = recent.get("filingDate") or []
                acc_nums = recent.get("accessionNumber") or []
                prim_docs = recent.get("primaryDocument") or []

                candidates: List[Dict[str, str]] = []
                for idx, form_type in enumerate(forms):
                    if str(form_type).strip().upper() not in ("4", "4/A"):
                        continue
                    fdate_str = str(fdates[idx]) if idx < len(fdates) else ""
                    try:
                        f_dt = datetime.strptime(fdate_str, "%Y-%m-%d").date()
                    except ValueError:
                        continue
                    if f_dt < cutoff_dt:
                        break
                    acc = str(acc_nums[idx]) if idx < len(acc_nums) else ""
                    doc = str(prim_docs[idx]) if idx < len(prim_docs) else ""
                    if acc and doc:
                        # Strip XSLT wrapper prefix (e.g., xslF345X05/form4.xml -> form4.xml)
                        clean_doc = re.sub(r"^xsl[^/]*/", "", doc)
                        candidates.append({
                            "filing_date": fdate_str,
                            "acc_no_dash": acc.replace("-", ""),
                            "doc": clean_doc,
                        })
                    if len(candidates) >= 20:
                        break

                cik_int = str(int(resolved_cik))
                buyers: set = set()
                sellers: set = set()
                total_buy_usd = 0.0
                total_sell_usd = 0.0
                buy_txs = 0
                sell_txs = 0
                tx_log: List[Dict[str, Any]] = []

                for item in candidates:
                    xml_url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{item['acc_no_dash']}/{item['doc']}"
                    try:
                        xresp = _sec_get(client, xml_url)
                        if xresp.status_code != 200:
                            continue
                        root = ET.fromstring(xresp.text)
                    except Exception:
                        continue

                    owner_name = _xml_text(root, ".//reportingOwner/reportingOwnerId/rptOwnerName") or "INSIDER"
                    owner_title = (
                        _xml_text(root, ".//reportingOwner/reportingOwnerRelationship/officerTitle")
                        or (
                            "Director"
                            if _xml_text(root, ".//reportingOwner/reportingOwnerRelationship/isDirector") in ("1", "true", "True")
                            else "Officer/10%Owner"
                        )
                    )

                    for tx in root.findall(".//nonDerivativeTransaction"):
                        code = _xml_text(tx, ".//transactionCoding/transactionCode").upper()
                        # Strictly P (open-market buy) or S (open-market sell); ignore A, M, F, G
                        if code not in ("P", "S"):
                            continue
                        shares = _parse_num(_xml_text(tx, ".//transactionAmounts/transactionShares/value"))
                        px = _parse_num(_xml_text(tx, ".//transactionAmounts/transactionPricePerShare/value"))
                        if shares <= 0 or px <= 0:
                            continue
                        val_usd = shares * px
                        tx_date = _xml_text(tx, ".//transactionDate/value") or item["filing_date"]

                        if code == "P":
                            buyers.add(owner_name.upper())
                            total_buy_usd += val_usd
                            buy_txs += 1
                        else:
                            sellers.add(owner_name.upper())
                            total_sell_usd += val_usd
                            sell_txs += 1

                        tx_log.append({
                            "date": tx_date,
                            "insider": owner_name,
                            "title": owner_title,
                            "code": code,
                            "shares": round(shares, 2),
                            "price": round(px, 2),
                            "usd_value": round(val_usd, 2),
                        })

            unique_buyers_90d = len(buyers)
            unique_sellers_90d = len(sellers)
            total_buy_usd_90d = round(total_buy_usd, 2)
            total_sell_usd_90d = round(total_sell_usd, 2)

            cluster_buy_signal = bool(unique_buyers_90d >= 3 and total_buy_usd_90d >= 250000.0)
            heavy_insider_selling_flag = bool(
                unique_sellers_90d >= 4 and total_sell_usd_90d >= 5000000.0 and unique_buyers_90d == 0
            )

            tx_log.sort(key=lambda x: x["date"], reverse=True)
            payload = {
                "status": "ok",
                "as_of_utc": datetime.now(timezone.utc).isoformat(),
                "ticker": clean_tk,
                "cik10": resolved_cik,
                "lookback_days": lookback_days,
                "filings_scanned": len(candidates),
                "unique_buyers_90d": unique_buyers_90d,
                "total_buy_usd_90d": total_buy_usd_90d,
                "buy_tx_count_90d": buy_txs,
                "unique_sellers_90d": unique_sellers_90d,
                "total_sell_usd_90d": total_sell_usd_90d,
                "sell_tx_count_90d": sell_txs,
                "cluster_buy_signal": cluster_buy_signal,
                "heavy_insider_selling_flag": heavy_insider_selling_flag,
                "net_signal": (
                    "CLUSTER_BUY_SIGNAL"
                    if cluster_buy_signal
                    else ("HEAVY_INSIDER_SELLING" if heavy_insider_selling_flag else "NEUTRAL")
                ),
                "recent_transactions": tx_log[:10],
            }

            try:
                StockCompressedStore.save_macro_liquidity_payload(cache_key, payload)
            except Exception as exc:
                logger.debug(f"[SecForm4] DB save notice: {exc}")
            return payload

        except Exception as exc:
            logger.warning(f"[SecForm4] Error fetching {clean_tk}: {exc}")
            return {
                "status": "UPSTREAM_UNAVAILABLE",
                "ticker": clean_tk,
                "cik10": resolved_cik,
                "error": f"{type(exc).__name__}: {exc}",
            }
