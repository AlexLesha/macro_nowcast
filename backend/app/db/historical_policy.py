"""
backend/app/db/historical_policy.py
===================================
Centralized Single Source of Truth for historical data immutability and
revision windows across all Global Refresh DB writes and LLM synthesis flows.

Policy:
1. Non-revisable series (settled market closes, yields, FX, commodity spot,
   daily TGA balances, settled options vol history, past daily news):
   Accepted as final past release and NEVER updated during Global Refresh;
   only genuinely new/missing dates are inserted.
2. Revisable macroeconomic series (GDP, CPI/PCE, JOLTS, payrolls, industrial
   production, M2, MTS fiscal outlays, CFTC COT):
   Observations older than 90 days (3 months) are frozen during Global Refresh;
   only observations within the trailing 90-day revision window (plus new
   dates) are checked and updated if values materially changed.
3. Full Historical Economy Resync:
   Explicitly opted-in via `full_historical_resync=True` from the dedicated
   Economy Historical Resync endpoint, still skipping identical values.
4. Append-Only Non-Revisable Market Tables (Phase 5A / 5C-1):
   `etf_daily_flows`, `etf_constituent_weights`, `etf_options_pairing_history`,
   and `rotation_transition_ledger` are strictly append-only settled tables
   (never overwrite past settled dates during routine updates; excluded from
   Options Replay).
5. Slow Structural DB Tables (Phase 5C-1):
   `etf_universe_registry` and `gics_industries` are structural reference
   tables stored in the DB (never refreshed in routine daily loops unless empty
   or explicitly requested).
"""

import hashlib
import json
import math
from datetime import date, datetime, timedelta, timezone
from typing import Any, FrozenSet, Optional

REVISABLE_LOOKBACK_DAYS = 90  # 3-month revision window for Global Refresh

# Settled tables that are strictly append-only (never overwritten past release).
APPEND_ONLY_SETTLED_TABLES: FrozenSet[str] = frozenset({
    "etf_daily_flows",
    "etf_constituent_weights",
    "etf_options_pairing_history",
    "rotation_transition_ledger",
    "market_daily",
    "options_vol_history",
    "options_skew_history",
    "options_microstructure",
    "stock_daily_news_cache",
    "earnings_consensus_snapshots",
    "signal_ledger",
    "capital_flow_snapshots",
    "global_grid_historical_records",
})

# Backward-compatible alias used by Phase 5A tests & callers.
APPEND_ONLY_MARKET_TABLES: FrozenSet[str] = APPEND_ONLY_SETTLED_TABLES

# Slow/structural reference tables (never refreshed in routine daily loops).
SLOW_STRUCTURAL_DB_TABLES: FrozenSet[str] = frozenset({
    "etf_universe_registry",
    "gics_industries",
    "sec_company_metadata",
    "stock_12q_walk_cache",
    "sector_llm_cache",
    "central_bank_speeches",
    "buyback_sync_state",
})

# Market-settled / final-on-release series that NEVER revise past release
FRED_NON_REVISABLE_SERIES: FrozenSet[str] = frozenset({
    "DGS2",
    "DGS5",
    "DGS10",
    "DGS30",
    "DGS3MO",
    "DFII5",
    "DFII10",
    "T10YIE",
    "T5YIFR",
    "T10Y2Y",
    "BAMLC0A0CM",
    "BAMLH0A0HYM2",
    "BAMLH0A3HYC",
    "SOFR",
    "IORB",
    "EFFR",
    "DFF",
    "RRPONTSYD",
    "DEXUSEU",
    "DEXJPUS",
    "DCOILBRENTEU",
    "DCOILWTICO",
    "DTWEXBGS",
    "TGA_DAILY",
    "DEXCHUS",
    "DEXUSAL",
    "BAMLH0A0HYM2EY",
    "BAMLC0A0CMEY",
    "FEDFUNDS",
    "ECBDFR",
    "IRSTCB01GBM156N",
    "IRSTCI01JPM156N",
    "IRSTCB01CAM156N",
    "IRSTCB01AUM156N",
    "IR3TIB01EZM156N",
    "IR3TIB01JPM156N",
    "USEPUINDXD",
    "STLFSI4",
})

_VOLATILE_TIMESTAMP_KEYS: FrozenSet[str] = frozenset({
    "as_of_utc",
    "updated_utc",
    "last_recalculated_at",
    "compute_time_sec",
    "saved_at_ts",
    "saved_at",
    "_cache_hit",
    "_cached_age_seconds",
    "refresh_timestamp_utc",
    "timestamp_utc",
    "refreshing",
})


def is_revisable_series(series_id: str) -> bool:
    """Returns True if series can experience official agency revisions after release."""
    return (series_id or "").strip().upper() not in FRED_NON_REVISABLE_SERIES


def get_revisable_cutoff_date(today: Optional[date] = None) -> date:
    """Returns the earliest date eligible for revision updates during Global Refresh."""
    ref = today or datetime.now(timezone.utc).date()
    return ref - timedelta(days=REVISABLE_LOOKBACK_DAYS)


def should_update_existing_row(
    series_id: str,
    record_date: date,
    today: Optional[date] = None,
    full_historical_resync: bool = False,
) -> bool:
    """
    Determines whether an already-persisted observation row may be updated.
    New/missing rows are always inserted; this gates updates to existing rows.
    """
    if full_historical_resync:
        return True
    if not is_revisable_series(series_id):
        return False
    return record_date >= get_revisable_cutoff_date(today)


def values_materially_equal(
    a: Optional[float],
    b: Optional[float],
    tol: float = 1e-6,
) -> bool:
    """Float comparison with None and NaN handling to suppress phantom DB updates."""
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    try:
        fa = float(a)
        fb = float(b)
    except (TypeError, ValueError):
        return a == b
    if math.isnan(fa) and math.isnan(fb):
        return True
    if math.isnan(fa) or math.isnan(fb):
        return False
    return abs(fa - fb) <= tol


def _strip_volatile_fields(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {
            k: _strip_volatile_fields(v)
            for k, v in obj.items()
            if k not in _VOLATILE_TIMESTAMP_KEYS
        }
    if isinstance(obj, list):
        return [_strip_volatile_fields(x) for x in obj]
    return obj


def compute_semantic_hash(payload: Any) -> str:
    """
    Computes a stable SHA-256 hash over payload content after stripping volatile
    runtime/timestamp keys so unchanged cached blobs skip redundant DB writes.
    """
    normalized = _strip_volatile_fields(payload)
    encoded = json.dumps(
        normalized,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
