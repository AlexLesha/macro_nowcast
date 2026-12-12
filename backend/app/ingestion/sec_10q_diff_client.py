"""
backend/app/ingestion/sec_10q_diff_client.py
============================================
Free SEC EDGAR 10-Q / 10-K Bottleneck & Pricing-Power Diff Client (Phase 4 Step A2).

- Fetches the two most recent 10-Q / 10-K filings for a ticker via SEC EDGAR Submissions API.
- Extracts snippets matching supply-chain & pricing-power keywords:
  ["backlog", "lead time", "allocation", "capacity constraint",
   "bottleneck", "pricing power", "capex", "supply shortage"].
- Computes deterministic QoQ keyword-frequency deltas & SHA-256 semantic hash (zero LLM cost
  on unchanged filings; immutable filings cached 7 days per historical_policy.py).
"""

import hashlib
import html
import logging
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx

try:
    from app.db.stock_compressed_store import StockCompressedStore
    from app.ingestion.sec_form4_client import SEC_HEADERS, _sec_get, resolve_cik10
except ImportError:
    from backend.app.db.stock_compressed_store import StockCompressedStore
    from backend.app.ingestion.sec_form4_client import SEC_HEADERS, _sec_get, resolve_cik10

logger = logging.getLogger("macropulse.sec_10q_diff")

BOTTLENECK_KEYWORDS = [
    "backlog",
    "lead time",
    "allocation",
    "capacity constraint",
    "bottleneck",
    "pricing power",
    "capex",
    "supply shortage",
]

_CACHE_TTL_SEC = 7 * 86400  # Settled 10-Q/10-K diffs are immutable


def _strip_html(raw_html: str) -> str:
    txt = re.sub(r"(?is)<script.*?>.*?</script>", " ", raw_html)
    txt = re.sub(r"(?is)<style.*?>.*?</style>", " ", txt)
    txt = re.sub(r"(?is)<[^>]+>", " ", txt)
    txt = html.unescape(txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt


def _extract_keyword_profile(clean_text: str) -> Tuple[Dict[str, int], List[str], str]:
    lower = clean_text.lower()
    counts: Dict[str, int] = {}
    snippets: List[str] = []
    seen_snip: set = set()

    # Split into sentence-like chunks for crisp verbatim quotes
    sentences = re.split(r"(?<=[.!?])\s+", clean_text)
    for kw in BOTTLENECK_KEYWORDS:
        matches = len(re.findall(r"\b" + re.escape(kw) + r"s?\b", lower))
        counts[kw] = matches

    for sent in sentences:
        sl = sent.lower()
        if any(kw in sl for kw in BOTTLENECK_KEYWORDS):
            clean_s = sent.strip()
            if 45 <= len(clean_s) <= 320:
                norm_key = clean_s[:80].lower()
                if norm_key not in seen_snip:
                    seen_snip.add(norm_key)
                    snippets.append(clean_s)
                    if len(snippets) >= 6:
                        break

    sem_hash = hashlib.sha256("||".join(snippets).encode("utf-8", errors="ignore")).hexdigest()[:16]
    return counts, snippets, sem_hash


class Sec10QDiffClient:
    """Deterministically diffs the latest two 10-Q/10-K filings for supply-chain bottleneck shifts."""

    @classmethod
    def fetch_bottleneck_diff(
        cls,
        ticker: str,
        cik10: Optional[str] = None,
        use_llm: bool = False,
        force_refresh: bool = False,
    ) -> Dict[str, Any]:
        clean_tk = (ticker or "").strip().upper()
        if not clean_tk:
            return {"status": "DATA_UNAVAILABLE", "error": "Empty ticker"}

        cache_key = f"sec_10q_diff_v1_{clean_tk}"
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

        sub_url = f"https://data.sec.gov/submissions/CIK{resolved_cik}.json"
        try:
            with httpx.Client(headers=SEC_HEADERS, timeout=15.0) as client:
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
                accs = recent.get("accessionNumber") or []
                docs = recent.get("primaryDocument") or []

                filings: List[Dict[str, str]] = []
                for i, form in enumerate(forms):
                    ft = str(form).strip().upper()
                    if ft not in ("10-Q", "10-K"):
                        continue
                    acc = str(accs[i]) if i < len(accs) else ""
                    doc = str(docs[i]) if i < len(docs) else ""
                    fdt = str(fdates[i]) if i < len(fdates) else ""
                    if acc and doc:
                        filings.append({
                            "form": ft,
                            "filing_date": fdt,
                            "acc_no_dash": acc.replace("-", ""),
                            "doc": doc,
                        })
                    if len(filings) >= 2:
                        break

                if not filings:
                    return {
                        "status": "DATA_UNAVAILABLE",
                        "ticker": clean_tk,
                        "cik10": resolved_cik,
                        "error": f"No recent 10-Q/10-K filings found for {clean_tk}",
                    }

                cik_int = str(int(resolved_cik))
                parsed_filings: List[Dict[str, Any]] = []
                for f in filings:
                    url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{f['acc_no_dash']}/{f['doc']}"
                    r_doc = _sec_get(client, url)
                    if r_doc.status_code != 200:
                        continue
                    # Cap body size at 3.5MB for fast regex extraction
                    raw_txt = r_doc.text[:3_500_000]
                    clean_txt = _strip_html(raw_txt)
                    counts, snippets, sem_hash = _extract_keyword_profile(clean_txt)
                    parsed_filings.append({
                        **f,
                        "url": url,
                        "keyword_counts": counts,
                        "total_mentions": sum(counts.values()),
                        "snippets": snippets,
                        "semantic_hash": sem_hash,
                    })

            if not parsed_filings:
                return {
                    "status": "UPSTREAM_UNAVAILABLE",
                    "ticker": clean_tk,
                    "cik10": resolved_cik,
                    "error": "Failed to download 10-Q/10-K primary documents from SEC EDGAR",
                }

            latest = parsed_filings[0]
            prior = parsed_filings[1] if len(parsed_filings) > 1 else None

            kw_deltas: Dict[str, int] = {}
            for kw in BOTTLENECK_KEYWORDS:
                cur_c = latest["keyword_counts"].get(kw, 0)
                prev_c = prior["keyword_counts"].get(kw, 0) if prior else cur_c
                kw_deltas[kw] = cur_c - prev_c

            total_now = latest["total_mentions"]
            total_prev = prior["total_mentions"] if prior else total_now
            net_delta = total_now - total_prev
            unchanged = bool(prior and latest["semantic_hash"] == prior["semantic_hash"])

            if net_delta >= 3 or (kw_deltas.get("backlog", 0) + kw_deltas.get("capacity constraint", 0) + kw_deltas.get("supply shortage", 0)) >= 2:
                intensity_delta = "ACCELERATING"
            elif net_delta <= -3:
                intensity_delta = "EASING"
            else:
                intensity_delta = "STABLE"

            c_now = latest["keyword_counts"]
            if (c_now.get("backlog", 0) + c_now.get("capacity constraint", 0) + c_now.get("allocation", 0)) >= 4 and c_now.get("pricing power", 0) >= 1:
                role = "BOTTLENECK_BENEFICIARY"
            elif (c_now.get("supply shortage", 0) + c_now.get("lead time", 0)) >= 3 and c_now.get("pricing power", 0) == 0:
                role = "MARGIN_SQUEEZED_DOWNSTREAM"
            elif total_now >= 4:
                role = "UPSTREAM_BOTTLENECK"
            else:
                role = "NEUTRAL"

            quotes = latest["snippets"][:2]
            llm_used = False

            # Only invoke Groq LLM when explicitly requested and filings differ semantically
            if use_llm and quotes and not unchanged:
                try:
                    try:
                        from app.llm_gateway import llm_gateway
                    except ImportError:
                        from backend.app.llm_gateway import llm_gateway
                    prompt = (
                        f"Classify {clean_tk} ({latest['form']} {latest['filing_date']}) supply-chain role into "
                        "UPSTREAM_BOTTLENECK, BOTTLENECK_BENEFICIARY, MARGIN_SQUEEZED_DOWNSTREAM, or NEUTRAL "
                        "and summarize the bottleneck delta in one sentence from these excerpts:\n"
                        + "\n".join(f"- {q}" for q in quotes)
                    )
                    llm_res = llm_gateway.complete_sync(
                        prompt=prompt,
                        system_instruction="Return strict JSON with keys supply_chain_role and summary.",
                        temperature=0.1,
                        max_tokens=180,
                    )
                    if isinstance(llm_res, dict) and llm_res.get("supply_chain_role"):
                        role = str(llm_res["supply_chain_role"]).upper()
                        llm_used = True
                except Exception:
                    pass

            payload = {
                "status": "ok",
                "as_of_utc": datetime.now(timezone.utc).isoformat(),
                "ticker": clean_tk,
                "cik10": resolved_cik,
                "latest_filing": {"form": latest["form"], "filing_date": latest["filing_date"], "url": latest["url"], "total_mentions": total_now},
                "prior_filing": (
                    {"form": prior["form"], "filing_date": prior["filing_date"], "total_mentions": total_prev}
                    if prior else None
                ),
                "supply_chain_role": role,
                "bottleneck_intensity_delta": intensity_delta,
                "net_keyword_delta": net_delta,
                "keyword_counts": c_now,
                "keyword_deltas": kw_deltas,
                "verbatim_evidence_quotes": quotes,
                "semantic_hash": latest["semantic_hash"],
                "llm_enriched": llm_used,
            }

            try:
                StockCompressedStore.save_macro_liquidity_payload(cache_key, payload)
            except Exception as exc:
                logger.debug(f"[Sec10QDiff] DB save notice: {exc}")
            return payload

        except Exception as exc:
            logger.warning(f"[Sec10QDiff] Error diffing {clean_tk}: {exc}")
            return {
                "status": "UPSTREAM_UNAVAILABLE",
                "ticker": clean_tk,
                "cik10": resolved_cik,
                "error": f"{type(exc).__name__}: {exc}",
            }
