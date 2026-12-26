"""
backend/app/quant_engine/risk_budget_engine.py
================================================
Phase 4 Module 5: Unconstrained IBKR Capital Architecture, Position Risk Caps & Append-Only Signal Ledger.

Replaces synthetic ML probabilities (`meta_labeling.py`) and toy optimizers (`portfolio_optimizer.py`):
1. T-Bill Collateral + KISS-Lite Barbell split driven dynamically by Module 1 Circuit Breaker:
   - GREEN -> 55% KISS-Lite Idle Core (`VT`/`GLDM`, 0% crypto) + 45% T-Bill Margin Collateral (`SGOV`/`USFR`)
   - AMBER -> 35% KISS-Lite + 65% T-Bill Margin Collateral
   - RED   -> 10% KISS-Lite (short-vol halted) + 90% T-Bill Margin Collateral
2. Strict 1.0% NAV Per-Trade Risk Cap (`stop_price` / spread width) & 25% Correlated Cluster Risk Caps.
3. IBKR Margin Guardrail flagging if estimated initial margin exceeds 35% of T-Bill collateral.
4. Append-only Signal Outcome Ledger (`signal_ledger`):
   - `settle_open_outcomes()` fills `fwd_5d_pct`, `fwd_20d_pct`, `fwd_60d_pct` once settled (never overwrites).
   - Real empirical win rate, avg win/loss, payoff ratio, and Expectancy grouped by `engine_source` & `regime_at_entry`.
   - Displays `"CALIBRATING: N / 300 real settled signals logged"` until 300 real outcomes accumulate.
"""

import logging
import math
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import yfinance as yf

try:
    from app.db import SessionLocal
    from app.db.stock_compressed_store import StockCompressedStore
    from app.models.db_models import (
        EtfUniverseRegistry,
        MarketDaily,
        SecCompanyMetadata,
        SignalLedger,
    )
except ImportError:
    from backend.app.db import SessionLocal
    from backend.app.db.stock_compressed_store import StockCompressedStore
    from backend.app.models.db_models import (
        EtfUniverseRegistry,
        MarketDaily,
        SecCompanyMetadata,
        SignalLedger,
    )

logger = logging.getLogger("macropulse.risk_budget")

CORRELATED_CLUSTERS = [
    ("US Equities", {"SPY", "QQQ", "IWM", "DIA", "MES", "MNQ", "M2K", "NVDA", "AAPL", "MSFT", "XLK", "XLF", "XLI", "XLY", "XLV", "XLC"}),
    ("Precious Metals", {"GLD", "GLDM", "SLV", "CPER", "MGC", "SIL", "MHG", "COPX", "NEM", "FCX"}),
    ("Energy", {"USO", "UNG", "XLE", "XOP", "MCL", "QG", "XOM", "CVX", "OXY"}),
    ("Duration/Rates", {"TLT", "IEF", "SHY", "SGOV", "USFR", "ZN", "ZT", "AGG"}),
    ("FX", {"FXE", "FXY", "FXA", "UUP", "M6E", "M6J", "EWZ", "EWA", "EWJ", "FXI"}),
]

_CLUSTER_DB_CACHE: Dict[str, str] = {}


def _map_sector_or_category_to_cluster(label: str) -> Optional[str]:
    low = (label or "").strip().lower()
    if not low:
        return None
    if any(k in low for k in ("energy", "oil", "gas", "petroleum", "uranium")):
        return "Energy"
    if any(k in low for k in ("gold", "silver", "precious", "metal", "mining", "copper", "materials", "commodit")):
        return "Precious Metals"
    if any(k in low for k in ("bond", "treasury", "duration", "rates", "fixed income", "credit", "cash", "t-bill")):
        return "Duration/Rates"
    if any(k in low for k in ("fx", "currency", "dollar", "yen", "euro", "emerging", "international", "global ex")):
        return "FX"
    if any(k in low for k in ("equit", "tech", "semiconductor", "health", "financial", "industrial", "consumer", "utility", "growth", "value", "sector", "thematic")):
        return "US Equities"
    return None


def _classify_cluster(ticker: str, db_session: Optional[Any] = None) -> str:
    clean = (ticker or "").strip().upper().lstrip("$")
    if not clean:
        return "US Equities"
    if clean in _CLUSTER_DB_CACHE:
        return _CLUSTER_DB_CACHE[clean]

    # 1. Dynamic DB lookup via EtfUniverseRegistry & SecCompanyMetadata
    def _lookup_with_session(sess: Any) -> Optional[str]:
        try:
            etf_row = sess.query(EtfUniverseRegistry).filter(EtfUniverseRegistry.etf_ticker == clean).first()
            if etf_row is not None:
                mapped = _map_sector_or_category_to_cluster(
                    f"{getattr(etf_row, 'sleeve', '')} {getattr(etf_row, 'category', '')} {getattr(etf_row, 'asset_class', '')}"
                )
                if mapped:
                    return mapped
            meta_row = sess.query(SecCompanyMetadata).filter(SecCompanyMetadata.ticker == clean).first()
            if meta_row is not None:
                mapped = _map_sector_or_category_to_cluster(
                    f"{getattr(meta_row, 'sector', '')} {getattr(meta_row, 'industry', '')}"
                )
                if mapped:
                    return mapped
        except Exception:
            return None
        return None

    mapped = _lookup_with_session(db_session) if db_session is not None else None
    if mapped is None and db_session is None:
        try:
            with SessionLocal() as _db:
                mapped = _lookup_with_session(_db)
        except Exception:
            mapped = None

    if mapped:
        _CLUSTER_DB_CACHE[clean] = mapped
        return mapped

    # 2. Static fallback dictionary for futures/unregistered tickers
    for cluster_name, members in CORRELATED_CLUSTERS:
        if clean in members:
            return cluster_name
    return "US Equities"


def _signed_return_pct(direction: str, entry_px: float, exit_px: float) -> float:
    raw_pct = ((exit_px / max(1e-6, entry_px)) - 1.0) * 100.0
    if (direction or "LONG").upper() == "SHORT":
        return round(-raw_pct, 2)
    return round(raw_pct, 2)


class RiskBudgetEngine:
    """Manages IBKR T-Bill Barbell splits, risk caps, and append-only SignalLedger outcomes."""

    @classmethod
    def _get_macro_plumbing_context(cls) -> Dict[str, Any]:
        cb_status = "UNKNOWN"
        active_regime = "UNKNOWN"
        cb_label = "UNKNOWN"
        convergence_status = "UNKNOWN"
        cassi_stress_sync = None
        dcfi = None
        credit_vol_disloc_z = None
        try:
            try:
                from app.quant_engine.global_macro_state import GlobalMacroStateManager
            except ImportError:
                from backend.app.quant_engine.global_macro_state import GlobalMacroStateManager
            gms = GlobalMacroStateManager.get_global_macro_state(force_refresh=False)
            if isinstance(gms, dict):
                cb = gms.get("early_risk_off_circuit_breaker") or {}
                if cb.get("status"):
                    cb_status = str(cb["status"]).upper()
                    cb_label = str(cb.get("label") or cb_status)
                reg = gms.get("regime") or {}
                active_regime = str(reg.get("active_regime_label") or reg.get("forty_two_macro_grid") or "UNKNOWN")
                cf = gms.get("capital_flows_state") or {}
                if cf.get("convergence_status"):
                    convergence_status = str(cf["convergence_status"]).upper()
                la = gms.get("leading_indicators") or {}
                cassi_stress_sync = la.get("cassi_stress_sync")
                dcfi = la.get("dealer_convexity_fragility")
                credit_vol_disloc_z = la.get("credit_vol_disloc_z")
        except Exception:
            pass
        return {
            "circuit_breaker_status": cb_status,
            "circuit_breaker_label": cb_label,
            "active_regime": active_regime,
            "convergence_status": convergence_status,
            "cassi_stress_sync": cassi_stress_sync,
            "dealer_convexity_fragility": dcfi,
            "credit_vol_disloc_z": credit_vol_disloc_z,
        }

    @classmethod
    def compute_barbell_allocation(
        cls,
        nav_usd: float,
        cb_status: str,
        stress_context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        nav = max(1000.0, float(nav_usd or 100000.0))
        cb = (cb_status or "UNKNOWN").upper()
        proactive_reasons: List[str] = []
        if isinstance(stress_context, dict) and cb in ("GREEN", "UNKNOWN"):
            if str(stress_context.get("convergence_status") or "").upper() == "DANGEROUS_DIVERGENCE":
                proactive_reasons.append("Capital Flows DANGEROUS_DIVERGENCE")
            cassi = stress_context.get("cassi_stress_sync")
            if cassi is not None and float(cassi) >= 70.0:
                proactive_reasons.append(f"CASSI Systemic Contagion ({float(cassi):.1f}/100)")
            dcfi = stress_context.get("dealer_convexity_fragility")
            cvd = stress_context.get("credit_vol_disloc_z")
            if dcfi is not None and cvd is not None and float(dcfi) >= 75.0 and float(cvd) >= 1.25:
                proactive_reasons.append(
                    f"DCFI Air-Pocket ({float(dcfi):.1f}) + Credit-Vol Dislocation ({float(cvd):+.2f}s)"
                )
        proactive_override_active = bool(cb != "RED" and cb != "AMBER" and proactive_reasons)

        if cb == "RED":
            kiss_pct, tbill_pct = 10.0, 90.0
            short_vol_allowed = False
            stance = "DEFENSIVE CRISIS BARBELL (90% T-Bill Collateral / Short-Vol Halted)"
        elif cb == "AMBER" or proactive_override_active:
            kiss_pct, tbill_pct = 35.0, 65.0
            short_vol_allowed = False
            stance = (
                f"PROACTIVE STRESS OVERRIDE BARBELL (35% KISS-Lite / 65% T-Bill — {'; '.join(proactive_reasons)})"
                if proactive_override_active
                else "CAUTIOUS AMBER BARBELL (35% KISS-Lite / 65% T-Bill Collateral)"
            )
        else:
            kiss_pct, tbill_pct = 55.0, 45.0
            short_vol_allowed = True
            stance = "NORMAL GREEN BARBELL (55% KISS-Lite Idle Core / 45% T-Bill Margin Collateral)"

        tbill_usd = round(nav * (tbill_pct / 100.0), 2)
        kiss_usd = round(nav * (kiss_pct / 100.0), 2)
        return {
            "nav_reference_usd": round(nav, 2),
            "sizing_unit_label": f"Per ${int(round(nav / 1000.0)):,}k NAV" if nav == 100000.0 else f"Custom ${nav:,.0f} NAV",
            "circuit_breaker_status": cb,
            "proactive_override_active": proactive_override_active,
            "proactive_override_reasons": proactive_reasons,
            "kiss_lite_pct": kiss_pct,
            "kiss_lite_usd": kiss_usd,
            "tbill_collateral_pct": tbill_pct,
            "tbill_collateral_usd": tbill_usd,
            "short_vol_allowed": short_vol_allowed,
            "stance": stance,
            "kiss_lite_sleeves": [
                {"ticker": "VT", "role": "Global Equities Idle Core (Zero Crypto)", "weight_of_kiss_pct": 65.0},
                {"ticker": "GLDM", "role": "Physical Gold Tail Anchor", "weight_of_kiss_pct": 35.0},
            ],
            "collateral_sleeves": [
                {"ticker": "SGOV", "role": "0-3M T-Bill Margin Collateral (99% IBKR Marginable)", "weight_of_tbill_pct": 60.0},
                {"ticker": "USFR", "role": "Floating-Rate Treasury Collateral Buffer", "weight_of_tbill_pct": 40.0},
            ],
        }

    @classmethod
    def log_signal(cls, req: Dict[str, Any]) -> Dict[str, Any]:
        ticker = str(req.get("ticker") or "").strip().upper().lstrip("$")
        engine_source = str(req.get("engine_source") or "MANUAL").strip().upper()
        direction = str(req.get("direction") or "LONG").strip().upper()
        entry_px = req.get("entry_price")
        if not ticker or entry_px is None or float(entry_px) <= 0:
            raise ValueError("Valid ticker and positive entry_price are required to log a signal.")

        stop_px = req.get("stop_price")
        if stop_px is not None:
            stop_px = float(stop_px)
        risk_pct = float(req.get("risk_budget_pct") if req.get("risk_budget_pct") is not None else 1.0)
        risk_pct = max(0.1, min(1.0, risk_pct))  # Strictly capped at 1.0% NAV

        ctx = cls._get_macro_plumbing_context()
        now_utc = datetime.now(timezone.utc)
        sig_date = str(req.get("signal_date") or now_utc.strftime("%Y-%m-%d"))[:10]
        regime_entry = str(req.get("regime_at_entry") or ctx["active_regime"])[:64]
        cb_entry = str(req.get("circuit_breaker_at_entry") or ctx["circuit_breaker_status"])[:16]
        ibkr_struct = str(req.get("ibkr_structure") or "")[:128] or None

        with SessionLocal() as db:
            row = SignalLedger(
                created_at_utc=now_utc,
                signal_date=sig_date,
                engine_source=engine_source[:64],
                ticker=ticker[:24],
                direction=direction[:16],
                ibkr_structure=ibkr_struct,
                entry_price=round(float(entry_px), 4),
                stop_price=round(stop_px, 4) if stop_px is not None else None,
                risk_budget_pct=round(risk_pct, 2),
                regime_at_entry=regime_entry,
                circuit_breaker_at_entry=cb_entry,
                outcome_status="OPEN",
            )
            db.add(row)
            db.commit()
            db.refresh(row)
            return cls._row_to_dict(row)

    @classmethod
    def settle_open_outcomes(cls) -> Dict[str, Any]:
        """
        Append-only daily settlement: fills fwd_5d_pct, fwd_20d_pct, fwd_60d_pct
        from MarketDaily / yfinance once T+5 / T+20 / T+60 trading days have elapsed.
        Never overwrites already-settled non-null values.
        """
        updated_count = 0
        with SessionLocal() as db:
            open_rows = (
                db.query(SignalLedger)
                .filter(SignalLedger.outcome_status.in_(["OPEN", "PARTIAL"]))
                .order_by(SignalLedger.created_at_utc.asc())
                .all()
            )
            if not open_rows:
                return {"status": "ok", "checked": 0, "updated": 0}

            tickers = sorted({r.ticker for r in open_rows})
            series_cache: Dict[str, List[tuple]] = {}

            # Prefer MarketDaily DB series first, then yfinance history
            for tk in tickers:
                db_bars = (
                    db.query(MarketDaily.date, MarketDaily.close)
                    .filter(MarketDaily.ticker == tk, MarketDaily.close.isnot(None))
                    .order_by(MarketDaily.date.asc())
                    .all()
                )
                if len(db_bars) >= 10:
                    series_cache[tk] = [(b[0].isoformat(), float(b[1])) for b in db_bars]
                else:
                    try:
                        hist = yf.Ticker(tk).history(period="6mo")
                        if hist is not None and not hist.empty and "Close" in hist.columns:
                            cl = hist["Close"].dropna()
                            series_cache[tk] = [
                                (idx.date().isoformat() if hasattr(idx, "date") else str(idx)[:10], float(val))
                                for idx, val in cl.items()
                            ]
                    except Exception:
                        series_cache[tk] = []

            for row in open_rows:
                bars = series_cache.get(row.ticker) or []
                if not bars or not row.entry_price:
                    continue
                after = [(d, px) for d, px in bars if d > row.signal_date]
                changed = False
                if row.fwd_5d_pct is None and len(after) >= 5:
                    row.fwd_5d_pct = _signed_return_pct(row.direction, row.entry_price, after[4][1])
                    changed = True
                if row.fwd_20d_pct is None and len(after) >= 20:
                    row.fwd_20d_pct = _signed_return_pct(row.direction, row.entry_price, after[19][1])
                    changed = True
                if row.fwd_60d_pct is None and len(after) >= 60:
                    row.fwd_60d_pct = _signed_return_pct(row.direction, row.entry_price, after[59][1])
                    changed = True

                if row.fwd_60d_pct is not None:
                    if row.outcome_status != "CLOSED_60D":
                        row.outcome_status = "CLOSED_60D"
                        changed = True
                elif row.fwd_5d_pct is not None or row.fwd_20d_pct is not None:
                    if row.outcome_status != "PARTIAL":
                        row.outcome_status = "PARTIAL"
                        changed = True

                if changed:
                    updated_count += 1

            if updated_count > 0:
                db.commit()
            return {"status": "ok", "checked": len(open_rows), "updated": updated_count}

    @staticmethod
    def _row_to_dict(r: SignalLedger) -> Dict[str, Any]:
        return {
            "id": r.id,
            "created_at_utc": r.created_at_utc.isoformat() if r.created_at_utc else None,
            "signal_date": r.signal_date,
            "engine_source": r.engine_source,
            "ticker": r.ticker,
            "cluster": _classify_cluster(r.ticker),
            "direction": r.direction,
            "ibkr_structure": r.ibkr_structure,
            "entry_price": r.entry_price,
            "stop_price": r.stop_price,
            "risk_budget_pct": r.risk_budget_pct,
            "regime_at_entry": r.regime_at_entry,
            "circuit_breaker_at_entry": r.circuit_breaker_at_entry,
            "fwd_5d_pct": r.fwd_5d_pct,
            "fwd_20d_pct": r.fwd_20d_pct,
            "fwd_60d_pct": r.fwd_60d_pct,
            "outcome_status": r.outcome_status,
        }

    @classmethod
    def build_risk_ledger_payload(
        cls,
        nav_usd: float = 100000.0,
        settle_open: bool = False,
    ) -> Dict[str, Any]:
        if settle_open:
            try:
                cls.settle_open_outcomes()
            except Exception as exc:
                logger.debug(f"[RiskBudget] Outcome settlement notice: {exc}")

        ctx = cls._get_macro_plumbing_context()
        barbell = cls.compute_barbell_allocation(nav_usd, ctx["circuit_breaker_status"], stress_context=ctx)
        max_per_trade_risk_usd = round(barbell["nav_reference_usd"] * 0.01, 2)

        with SessionLocal() as db:
            all_rows = (
                db.query(SignalLedger)
                .order_by(SignalLedger.created_at_utc.desc())
                .limit(500)
                .all()
            )

        rows_dict = [cls._row_to_dict(r) for r in all_rows]
        open_positions = [r for r in rows_dict if r["outcome_status"] in ("OPEN", "PARTIAL")]

        # Cluster Risk Budget Utilization (cap = 25% of NAV risk budget; assume 4% max total portfolio risk budget -> 1.0% per trade / 25% per cluster)
        cluster_usage: Dict[str, Dict[str, Any]] = {
            cname: {"cluster": cname, "open_count": 0, "risk_pct": 0.0, "cap_pct": 25.0, "breached": False}
            for cname, _ in CORRELATED_CLUSTERS
        }
        est_margin_usd = 0.0
        for pos in open_positions:
            cname = pos["cluster"]
            if cname not in cluster_usage:
                cluster_usage[cname] = {"cluster": cname, "open_count": 0, "risk_pct": 0.0, "cap_pct": 25.0, "breached": False}
            rk = float(pos.get("risk_budget_pct") or 1.0)
            cluster_usage[cname]["open_count"] += 1
            # Scale as share of a 4-slot concurrent risk budget (4.0% max portfolio stop-out = 100%, 1 trade = 25%)
            cluster_usage[cname]["risk_pct"] = round(cluster_usage[cname]["risk_pct"] + (rk / 4.0) * 100.0, 1)
            # Compute position notional from actual stop distance when entry & stop are supplied (cap at 50% NAV)
            entry_p = pos.get("entry_price")
            stop_p = pos.get("stop_price")
            risk_usd = barbell["nav_reference_usd"] * (rk / 100.0)
            if entry_p and stop_p and float(entry_p) > 0 and abs(float(entry_p) - float(stop_p)) > 1e-6:
                stop_dist_pct = abs(float(entry_p) - float(stop_p)) / float(entry_p)
                pos_notional = min(barbell["nav_reference_usd"] * 0.50, risk_usd / stop_dist_pct)
                est_margin_usd += pos_notional * 0.25
            else:
                est_margin_usd += risk_usd * 1.5

        for c in cluster_usage.values():
            c["breached"] = c["risk_pct"] > c["cap_pct"]

        tbill_usd = max(1.0, barbell["tbill_collateral_usd"])
        margin_to_tbill_pct = round((est_margin_usd / tbill_usd) * 100.0, 1)
        margin_guard_warning = margin_to_tbill_pct > 35.0

        # Real Empirical Hit-Rate & Expectancy grouped by engine_source & regime_at_entry
        settled_rows = [
            r for r in rows_dict
            if r["fwd_20d_pct"] is not None or r["fwd_60d_pct"] is not None or r["fwd_5d_pct"] is not None
        ]
        settled_count = len(settled_rows)

        groups: Dict[tuple, List[float]] = {}
        for r in settled_rows:
            realized = r["fwd_60d_pct"] if r["fwd_60d_pct"] is not None else (
                r["fwd_20d_pct"] if r["fwd_20d_pct"] is not None else r["fwd_5d_pct"]
            )
            if realized is None:
                continue
            key = (r["engine_source"], r["regime_at_entry"] or "UNKNOWN")
            groups.setdefault(key, []).append(float(realized))

        engine_stats: List[Dict[str, Any]] = []
        for (eng, reg), vals in groups.items():
            wins = [v for v in vals if v > 0]
            losses = [abs(v) for v in vals if v <= 0]
            wr = len(wins) / len(vals)
            avg_win = sum(wins) / len(wins) if wins else 0.0
            avg_loss = sum(losses) / len(losses) if losses else 0.0
            payoff_ratio = round(avg_win / avg_loss, 2) if avg_loss > 0 else (None if not wins else 99.0)
            expectancy = round((wr * avg_win) - ((1.0 - wr) * avg_loss), 2)
            engine_stats.append({
                "engine_source": eng,
                "regime_at_entry": reg,
                "sample_count": len(vals),
                "win_rate_pct": round(wr * 100.0, 1),
                "avg_win_pct": round(avg_win, 2),
                "avg_loss_pct": round(avg_loss, 2),
                "payoff_ratio": payoff_ratio,
                "expectancy_pct": expectancy,
            })
        engine_stats.sort(key=lambda x: x["sample_count"], reverse=True)

        calibration_status = f"CALIBRATING: {settled_count} / 300 real settled signals logged"
        ml_ready = settled_count >= 300

        return {
            "status": "ok",
            "as_of_utc": datetime.now(timezone.utc).isoformat(),
            "macro_context": ctx,
            "barbell_allocation": barbell,
            "risk_caps": {
                "max_risk_per_trade_pct": 1.0,
                "max_risk_per_trade_usd": max_per_trade_risk_usd,
                "correlated_cluster_cap_pct": 25.0,
                "clusters": list(cluster_usage.values()),
            },
            "ibkr_margin_guardrail": {
                "estimated_initial_margin_usd": round(est_margin_usd, 2),
                "tbill_collateral_usd": barbell["tbill_collateral_usd"],
                "margin_pct_of_tbill": margin_to_tbill_pct,
                "threshold_pct": 35.0,
                "warning_active": margin_guard_warning,
                "status_label": (
                    f"HARD WARNING: Est. Margin {margin_to_tbill_pct}% > 35% T-Bill Collateral"
                    if margin_guard_warning
                    else f"SAFE: Est. Margin {margin_to_tbill_pct}% <= 35% T-Bill Buffer"
                ),
            },
            "calibration": {
                "settled_signals_count": settled_count,
                "total_signals_logged": len(rows_dict),
                "target_threshold": 300,
                "ml_calibration_enabled": ml_ready,
                "status_label": (
                    f"ML CALIBRATED ({settled_count}/300 settled)"
                    if ml_ready
                    else calibration_status
                ),
            },
            "engine_expectancy": engine_stats,
            "recent_signals": rows_dict[:50],
            "advisor": {
                "plain_english_verdict": (
                    f"{barbell['stance']}. Per-trade stop loss capped strictly at 1.0% NAV (${max_per_trade_risk_usd:,.0f}). "
                    f"Margin utilization sits at {margin_to_tbill_pct}% of T-Bill collateral ({'BREACHED' if margin_guard_warning else 'Within <35% Guard'})."
                ),
                "where_to_look_next": (
                    f"Log live setups from `/trade-ideas-2` or `/stock-xray` with explicit stop prices; {calibration_status} before any walk-forward probability weighting turns active."
                ),
            },
        }
