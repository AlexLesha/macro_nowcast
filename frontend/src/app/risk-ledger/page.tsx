"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { getApiUrl } from "@/lib/api";
import { MetricTip } from "@/components/FinancialTooltip";
import { ExplainPageLink } from "@/components/ExplainPageLink";
import { GlobalMacroRibbon } from "@/components/GlobalMacroRibbon";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  PlusCircle,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react";

export default function RiskLedgerPage() {
  const [navInput, setNavInput] = useState<string>("100000");
  const [data, setData] = useState<any>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [settling, setSettling] = useState<boolean>(false);

  // Quick signal entry form state
  const [sigTicker, setSigTicker] = useState<string>("");
  const [sigEngine, setSigEngine] = useState<string>("CTA_TREND_CARRY");
  const [sigDirection, setSigDirection] = useState<string>("LONG");
  const [sigEntry, setSigEntry] = useState<string>("");
  const [sigStop, setSigStop] = useState<string>("");
  const [sigStructure, setSigStructure] = useState<string>("");
  const [logNotice, setLogNotice] = useState<string | null>(null);

  const navNumeric = Math.max(1000, Number(navInput) || 100000);

  const fetchRiskLedger = useCallback(async (settle = false, customNav?: number) => {
    if (settle) setSettling(true);
    else setLoading(true);
    setError(null);
    const navVal = customNav ?? navNumeric;
    try {
      const res = await fetch(getApiUrl(`/api/v1/risk-ledger?nav_usd=${navVal}&settle=${settle}`), {
        cache: "no-store",
      });
      if (!res.ok) {
        const txt = await res.text();
        throw new Error(`HTTP ${res.status}: ${txt}`);
      }
      const json = await res.json();
      setData(json);
    } catch (err: any) {
      setError(err?.message || "Failed to load Risk Budget & Signal Ledger.");
    } finally {
      setLoading(false);
      setSettling(false);
    }
  }, [navNumeric]);

  useEffect(() => {
    fetchRiskLedger(false, navNumeric);
    const onGlobalRefresh = () => fetchRiskLedger(false, navNumeric);
    window.addEventListener("macro-nowcast-global-refresh", onGlobalRefresh);
    return () => window.removeEventListener("macro-nowcast-global-refresh", onGlobalRefresh);
  }, [fetchRiskLedger, navNumeric]);

  const handleLogSignal = async (e: React.FormEvent) => {
    e.preventDefault();
    setLogNotice(null);
    try {
      const res = await fetch(getApiUrl("/api/v1/risk-ledger/log-signal"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ticker: sigTicker.trim().toUpperCase(),
          engine_source: sigEngine,
          direction: sigDirection,
          entry_price: Number(sigEntry),
          stop_price: sigStop ? Number(sigStop) : null,
          risk_budget_pct: 1.0,
          ibkr_structure: sigStructure.trim() || "Direct Shares / IBKR Micro",
        }),
      });
      if (!res.ok) {
        const txt = await res.text();
        throw new Error(`HTTP ${res.status}: ${txt}`);
      }
      setLogNotice(`Logged ${sigTicker.toUpperCase()} cleanly to append-only SignalLedger.`);
      setSigTicker("");
      setSigEntry("");
      setSigStop("");
      setSigStructure("");
      fetchRiskLedger(false, navNumeric);
    } catch (err: any) {
      setLogNotice(`Error: ${err?.message || "Failed to log signal"}`);
    }
  };

  const barbell = data?.barbell_allocation;
  const riskCaps = data?.risk_caps;
  const marginGuard = data?.ibkr_margin_guardrail;
  const calibration = data?.calibration;

  return (
    <div className="min-h-screen bg-[#090D16] text-slate-100">
      <div className="max-w-7xl mx-auto px-4 md:px-6 py-6 space-y-6">
        <GlobalMacroRibbon compact />
        {/* HEADER */}
        <section className="rounded-xl border border-slate-800 bg-[#111827] p-5 shadow-lg space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-4">
            <div>
              <span className="text-xs font-mono uppercase tracking-wider text-cyan-400 font-bold">
                Module 5 &bull; Risk Budget &amp; Append-Only Signal Outcome Ledger
              </span>
              <h1 className="text-lg font-bold text-white mt-0.5">
                IBKR T-Bill Collateral Barbell, 1.0% Risk Caps &amp; Live Empirical Expectancy
              </h1>
            </div>

            <div className="flex flex-wrap items-center gap-2 font-mono text-xs">
              <div className="flex items-center gap-1.5 bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5">
                <span className="text-slate-400">Sizing NAV ($):</span>
                <input
                  type="number"
                  min={1000}
                  step={5000}
                  value={navInput}
                  onChange={(e) => setNavInput(e.target.value)}
                  className="w-24 bg-transparent text-white font-bold focus:outline-none"
                />
                <button
                  type="button"
                  onClick={() => fetchRiskLedger(false, navNumeric)}
                  className="px-2 py-0.5 rounded bg-cyan-600 hover:bg-cyan-500 text-white font-semibold cursor-pointer"
                >
                  Scale
                </button>
              </div>
              <button
                type="button"
                onClick={() => fetchRiskLedger(true, navNumeric)}
                disabled={settling}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-600 text-slate-200 font-semibold cursor-pointer"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${settling ? "animate-spin text-cyan-400" : ""}`} />
                <span>{settling ? "Settling..." : "Settle Open Outcomes"}</span>
              </button>
              <ExplainPageLink slug="risk-ledger" />
            </div>
          </div>

          {error && (
            <div className="p-3 rounded-lg bg-rose-950/70 border border-rose-500 text-rose-200 text-xs font-mono">
              {error}
            </div>
          )}

          {barbell?.proactive_override_active && (
            <div className="p-3 rounded-lg bg-amber-950/60 border border-amber-500/70 text-amber-200 text-xs font-mono flex items-start gap-2.5">
              <AlertTriangle className="h-4 w-4 text-amber-400 shrink-0 mt-0.5" />
              <div>
                <div className="font-bold uppercase">
                  <MetricTip term="PROACTIVE_STRESS_OVERRIDE">Proactive Stress Override Active</MetricTip> — Stepped Down to AMBER Barbell (35% KISS-Lite / 65% T-Bill Collateral · Short-Vol Halted)
                </div>
                <div className="text-[11px] text-amber-100/90 mt-0.5">
                  Triggered by: {(barbell.proactive_override_reasons || []).join(" · ")}
                </div>
              </div>
            </div>
          )}

          {/* BARBELL + MARGIN GUARDRAIL + CALIBRATION STATUS */}
          {data && (
            <div className="grid grid-cols-1 lg:grid-cols-3 gap-4 font-mono text-xs">
              {/* Card 1: T-Bill Collateral + KISS-Lite Barbell */}
              <div className="p-4 rounded-xl bg-[#090e18] border border-slate-800 space-y-2.5">
                <div className="flex items-center justify-between">
                  <span className="text-slate-400">
                    <MetricTip term="T-BILL BARBELL">T-Bill + KISS-Lite Barbell</MetricTip>
                  </span>
                  <span
                    className={`px-2 py-0.5 rounded border text-[10px] font-bold ${
                      barbell?.circuit_breaker_status === "RED"
                        ? "bg-rose-950/80 border-rose-500 text-rose-300"
                        : barbell?.circuit_breaker_status === "AMBER"
                          ? "bg-amber-950/80 border-amber-500 text-amber-300"
                          : "bg-emerald-950/80 border-emerald-500 text-emerald-300"
                    }`}
                  >
                    CB: {barbell?.circuit_breaker_status || "UNKNOWN"}
                  </span>
                </div>
                <div className="grid grid-cols-2 gap-2 pt-1">
                  <div className="p-2.5 rounded bg-slate-900/80 border border-slate-800">
                    <div className="text-[10px] text-slate-400">KISS-Lite Core (0% BTC)</div>
                    <div className="text-base font-black text-cyan-300">{barbell?.kiss_lite_pct}%</div>
                    <div className="text-[11px] text-slate-300">${Number(barbell?.kiss_lite_usd || 0).toLocaleString()}</div>
                  </div>
                  <div className="p-2.5 rounded bg-slate-900/80 border border-slate-800">
                    <div className="text-[10px] text-slate-400">T-Bill Collateral ($SGOV/$USFR)</div>
                    <div className="text-base font-black text-emerald-400">{barbell?.tbill_collateral_pct}%</div>
                    <div className="text-[11px] text-slate-300">${Number(barbell?.tbill_collateral_usd || 0).toLocaleString()}</div>
                  </div>
                </div>
                <p className="text-[11px] font-sans text-slate-300">{barbell?.stance}</p>
              </div>

              {/* Card 2: 1% Trade Risk & IBKR Margin Guardrail */}
              <div className="p-4 rounded-xl bg-[#090e18] border border-slate-800 space-y-2.5">
                <div className="flex items-center justify-between">
                  <span className="text-slate-400">
                    <MetricTip term="IBKR MARGIN GUARD">IBKR Margin &amp; Risk Budget Guard</MetricTip>
                  </span>
                  {marginGuard?.warning_active ? (
                    <span className="px-2 py-0.5 rounded bg-rose-950/80 border border-rose-500 text-rose-300 text-[10px] font-bold flex items-center gap-1">
                      <ShieldAlert className="h-3 w-3" /> MARGIN WARNING
                    </span>
                  ) : (
                    <span className="px-2 py-0.5 rounded bg-emerald-950/80 border border-emerald-500 text-emerald-300 text-[10px] font-bold flex items-center gap-1">
                      <ShieldCheck className="h-3 w-3" /> GUARD SAFE
                    </span>
                  )}
                </div>
                <div className="text-sm font-black text-white">
                  1.0% Max Stop Risk: <span className="text-amber-300">${Number(riskCaps?.max_risk_per_trade_usd || 0).toLocaleString()}</span> / trade
                </div>
                <div className="text-[11px] text-slate-300">
                  Est. Margin vs T-Bills: <strong>{marginGuard?.margin_pct_of_tbill}%</strong> (Cap &le; {marginGuard?.threshold_pct}%)
                </div>
                <div className="text-[11px] text-slate-400">
                  {barbell?.sizing_unit_label} &bull; Short-Vol Permitted: <strong className={barbell?.short_vol_allowed ? "text-emerald-400" : "text-rose-400"}>{barbell?.short_vol_allowed ? "YES" : "NO (BLOCKED)"}</strong>
                </div>
              </div>

              {/* Card 3: Empirical Calibration Banner */}
              <div className="p-4 rounded-xl bg-[#090e18] border border-slate-800 space-y-2.5">
                <div className="flex items-center justify-between">
                  <span className="text-slate-400">
                    <MetricTip term="SIGNAL EXPECTANCY">Empirical ML Calibration Gate</MetricTip>
                  </span>
                  <span className={`px-2 py-0.5 rounded border text-[10px] font-bold ${calibration?.ml_calibration_enabled ? "bg-emerald-950/80 border-emerald-500 text-emerald-300" : "bg-amber-950/80 border-amber-500 text-amber-300"}`}>
                    {calibration?.ml_calibration_enabled ? "ML READY" : "GATHERING DATA"}
                  </span>
                </div>
                <div className="text-sm font-black text-amber-300 leading-snug">
                  {calibration?.status_label}
                </div>
                <div className="w-full bg-slate-900 rounded-full h-2 overflow-hidden border border-slate-800">
                  <div
                    className="bg-cyan-400 h-full transition-all"
                    style={{ width: `${Math.min(100, ((calibration?.settled_signals_count || 0) / 300) * 100)}%` }}
                  />
                </div>
                <p className="text-[11px] font-sans text-slate-400">
                  Walk-forward probability calibration stays strictly disabled until 300 real trades settle in `signal_ledger`.
                </p>
              </div>
            </div>
          )}
        </section>

        {/* CORRELATED CLUSTER CAPS (STRICT 25% LIMIT) */}
        {riskCaps?.clusters && (
          <section className="rounded-xl border border-slate-800 bg-[#111827] p-5 space-y-3 shadow-lg font-mono text-xs">
            <div className="flex items-center justify-between border-b border-slate-800 pb-2.5">
              <span className="font-bold text-slate-200 uppercase">
                <MetricTip term="CLUSTER RISK CAP">Correlated Cluster Risk Allocation (Strict 25% Cap per Cluster)</MetricTip>
              </span>
              <span className="text-slate-400">Active Open Positions</span>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
              {riskCaps.clusters.map((cl: any) => (
                <div
                  key={cl.cluster}
                  className={`p-3 rounded-lg border space-y-1.5 ${
                    cl.breached ? "bg-rose-950/30 border-rose-500" : "bg-[#090e18] border-slate-800"
                  }`}
                >
                  <div className="flex items-center justify-between">
                    <span className="font-bold text-white">{cl.cluster}</span>
                    <span className="text-[10px] text-slate-400">{cl.open_count} open</span>
                  </div>
                  <div className="w-full bg-slate-900 rounded-full h-1.5 overflow-hidden border border-slate-800">
                    <div
                      className={cl.breached ? "bg-rose-500 h-full" : "bg-emerald-400 h-full"}
                      style={{ width: `${Math.min(100, (cl.risk_pct / cl.cap_pct) * 100)}%` }}
                    />
                  </div>
                  <div className={`text-[11px] font-bold ${cl.breached ? "text-rose-400" : "text-cyan-300"}`}>
                    {cl.risk_pct}% / {cl.cap_pct}% Cap {cl.breached ? "BREACHED" : ""}
                  </div>
                </div>
              ))}
            </div>
          </section>
        )}

        {/* REAL ENGINE HIT-RATE & EXPECTANCY + QUICK LOG SIGNAL */}
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          <section className="lg:col-span-2 rounded-xl border border-slate-800 bg-[#111827] p-5 space-y-3 shadow-lg font-mono text-xs">
            <div className="flex items-center justify-between border-b border-slate-800 pb-2.5">
              <span className="font-bold text-cyan-300 uppercase flex items-center gap-1.5">
                <Activity className="h-4 w-4" />
                <span>Real Engine Hit-Rate &amp; Empirical Expectancy</span>
              </span>
              <span className="text-slate-400">Zero Synthetic Probabilities</span>
            </div>

            {(data?.engine_expectancy || []).length === 0 ? (
              <div className="p-6 text-center text-slate-400 bg-[#090e18] rounded-lg border border-slate-800">
                No settled signals yet ({calibration?.status_label || "CALIBRATING: 0 / 300"}). Log live trades from /trade-ideas-2 or /stock-xray to accumulate real T+5/T+20/T+60 track record.
              </div>
            ) : (
              <div className="overflow-x-auto rounded-lg border border-slate-800">
                <table className="w-full text-left">
                  <thead className="bg-slate-900 text-slate-400 border-b border-slate-800">
                    <tr>
                      <th className="py-2 px-3">Engine</th>
                      <th className="py-2 px-3">Regime</th>
                      <th className="py-2 px-3">N</th>
                      <th className="py-2 px-3">Win Rate</th>
                      <th className="py-2 px-3">
                        <MetricTip term="PAYOFF RATIO">Payoff Ratio</MetricTip>
                      </th>
                      <th className="py-2 px-3">
                        <MetricTip term="EXPECTANCY">Expectancy</MetricTip>
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70">
                    {data.engine_expectancy.map((row: any, i: number) => (
                      <tr key={i} className="hover:bg-slate-900/50">
                        <td className="py-2 px-3 font-bold text-white">{row.engine_source}</td>
                        <td className="py-2 px-3 text-slate-300">{row.regime_at_entry}</td>
                        <td className="py-2 px-3 text-cyan-300">{row.sample_count}</td>
                        <td className="py-2 px-3 text-emerald-400">{row.win_rate_pct}%</td>
                        <td className="py-2 px-3 text-slate-200">{row.payoff_ratio ?? "—"}x</td>
                        <td className={`py-2 px-3 font-bold ${Number(row.expectancy_pct) >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                          {Number(row.expectancy_pct) >= 0 ? "+" : ""}{row.expectancy_pct}%
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {/* Quick Log Form */}
          <section className="rounded-xl border border-slate-800 bg-[#111827] p-5 space-y-3 shadow-lg font-mono text-xs">
            <div className="flex items-center gap-1.5 font-bold text-emerald-400 uppercase border-b border-slate-800 pb-2.5">
              <PlusCircle className="h-4 w-4" />
              <span>Log Trade to SignalLedger</span>
            </div>
            <form onSubmit={handleLogSignal} className="space-y-2.5">
              <div className="grid grid-cols-2 gap-2">
                <input
                  type="text"
                  required
                  placeholder="Ticker (e.g. SPY)"
                  value={sigTicker}
                  onChange={(e) => setSigTicker(e.target.value)}
                  className="px-2.5 py-1.5 rounded bg-slate-950 border border-slate-700 text-white uppercase"
                />
                <select
                  value={sigDirection}
                  onChange={(e) => setSigDirection(e.target.value)}
                  className="px-2.5 py-1.5 rounded bg-slate-950 border border-slate-700 text-slate-200"
                >
                  <option value="LONG">LONG</option>
                  <option value="SHORT">SHORT</option>
                  <option value="SHORT_VOL">SHORT_VOL</option>
                </select>
              </div>
              <select
                value={sigEngine}
                onChange={(e) => setSigEngine(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded bg-slate-950 border border-slate-700 text-slate-200"
              >
                <option value="CTA_TREND_CARRY">CTA_TREND_CARRY</option>
                <option value="GAP_RADAR">GAP_RADAR</option>
                <option value="COT_UNWIND">COT_UNWIND</option>
                <option value="REVISIONS">REVISIONS</option>
                <option value="VRP">VRP</option>
                <option value="CAPITAL_FLOWS_M6">CAPITAL_FLOWS_M6</option>
                <option value="CAPITAL_FLOWS_PFE">CAPITAL_FLOWS_PFE</option>
                <option value="STOCK_DESK">STOCK_DESK</option>
              </select>
              <div className="grid grid-cols-2 gap-2">
                <input
                  type="number"
                  step="any"
                  required
                  placeholder="Entry Price"
                  value={sigEntry}
                  onChange={(e) => setSigEntry(e.target.value)}
                  className="px-2.5 py-1.5 rounded bg-slate-950 border border-slate-700 text-white"
                />
                <input
                  type="number"
                  step="any"
                  placeholder="Stop Price"
                  value={sigStop}
                  onChange={(e) => setSigStop(e.target.value)}
                  className="px-2.5 py-1.5 rounded bg-slate-950 border border-slate-700 text-white"
                />
              </div>
              <input
                type="text"
                placeholder="IBKR Structure (optional)"
                value={sigStructure}
                onChange={(e) => setSigStructure(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded bg-slate-950 border border-slate-700 text-white"
              />
              <button
                type="submit"
                className="w-full py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-bold transition cursor-pointer"
              >
                Record Signal (1.0% Risk Cap)
              </button>
              {logNotice && (
                <div className="text-[11px] text-cyan-300 flex items-center gap-1 pt-1">
                  {logNotice.startsWith("Error") ? <AlertTriangle className="h-3.5 w-3.5 text-rose-400" /> : <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" />}
                  <span>{logNotice}</span>
                </div>
              )}
            </form>
          </section>
        </div>

        {/* SIGNAL LEDGER TABLE */}
        <section className="rounded-xl border border-slate-800 bg-[#111827] p-5 space-y-3 shadow-lg font-mono text-xs">
          <div className="flex items-center justify-between border-b border-slate-800 pb-2.5">
            <span className="font-bold text-slate-200 uppercase">
              Append-Only Signal Outcome Ledger (T+5 / T+20 / T+60)
            </span>
            <span className="text-slate-400">{(data?.recent_signals || []).length} recent signals</span>
          </div>
          {(data?.recent_signals || []).length === 0 ? (
            <div className="p-6 text-center text-slate-400 bg-[#090e18] rounded-lg border border-slate-800">
              {loading ? "Loading SignalLedger..." : "SignalLedger is empty. Log any setup above or from /trade-ideas-2 & /stock-xray."}
            </div>
          ) : (
            <div className="overflow-x-auto rounded-lg border border-slate-800">
              <table className="w-full text-left">
                <thead className="bg-slate-900 text-slate-400 border-b border-slate-800">
                  <tr>
                    <th className="py-2 px-3">Date</th>
                    <th className="py-2 px-3">Ticker</th>
                    <th className="py-2 px-3">Engine</th>
                    <th className="py-2 px-3">Dir</th>
                    <th className="py-2 px-3">Structure</th>
                    <th className="py-2 px-3">Entry / Stop</th>
                    <th className="py-2 px-3">T+5</th>
                    <th className="py-2 px-3">T+20</th>
                    <th className="py-2 px-3">T+60</th>
                    <th className="py-2 px-3">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70">
                  {data.recent_signals.map((r: any) => (
                    <tr key={r.id} className="hover:bg-slate-900/50">
                      <td className="py-2 px-3 text-slate-400">{r.signal_date}</td>
                      <td className="py-2 px-3 font-bold text-white">${r.ticker}</td>
                      <td className="py-2 px-3 text-cyan-300">{r.engine_source}</td>
                      <td className={`py-2 px-3 font-bold ${r.direction === "SHORT" ? "text-rose-400" : "text-emerald-400"}`}>{r.direction}</td>
                      <td className="py-2 px-3 text-slate-300 max-w-[200px] truncate">{r.ibkr_structure || "—"}</td>
                      <td className="py-2 px-3 text-slate-200">${r.entry_price} / {r.stop_price ? `$${r.stop_price}` : "—"}</td>
                      <td className="py-2 px-3">{r.fwd_5d_pct != null ? `${r.fwd_5d_pct >= 0 ? "+" : ""}${r.fwd_5d_pct}%` : "—"}</td>
                      <td className="py-2 px-3">{r.fwd_20d_pct != null ? `${r.fwd_20d_pct >= 0 ? "+" : ""}${r.fwd_20d_pct}%` : "—"}</td>
                      <td className="py-2 px-3">{r.fwd_60d_pct != null ? `${r.fwd_60d_pct >= 0 ? "+" : ""}${r.fwd_60d_pct}%` : "—"}</td>
                      <td className="py-2 px-3">
                        <span className="px-1.5 py-0.5 rounded bg-slate-800 border border-slate-700 text-[10px]">
                          {r.outcome_status}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        {/* BOTTOM VERDICT & NEXT TRADE ADVISOR */}
        {data?.advisor && (
          <section className="rounded-xl border border-cyan-500/35 bg-[#0e172a] p-4 font-mono text-xs space-y-1.5">
            <div className="text-cyan-300">
              <strong>Actionable Verdict:</strong>{" "}
              <span className="text-slate-200 font-sans">{data.advisor.plain_english_verdict}</span>
            </div>
            <div className="text-emerald-300">
              <strong>Next Trade Advisor:</strong>{" "}
              <span className="text-slate-300 font-sans">
                {data.advisor.where_to_look_next} (<Link href="/trade-ideas-2" className="text-cyan-300 underline">Return to Opportunities</Link>)
              </span>
            </div>
          </section>
        )}
      </div>
    </div>
  );
}
