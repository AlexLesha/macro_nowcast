"use client";

import React, { useState, useEffect, useCallback, useMemo } from "react";
import Link from "next/link";
import {
  ResponsiveContainer,
  ComposedChart,
  LineChart,
  Line,
  Bar,
  ScatterChart,
  Scatter,
  ZAxis,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
  ReferenceLine,
  ReferenceArea,
  Cell,
} from "recharts";
import {
  Radar,
  RefreshCw,
  AlertTriangle,
  Activity,
  Layers,
  GitCompare,
  Compass,
  ShieldAlert,
  Database,
  ChevronDown,
  ChevronUp,
  Info,
  Globe,
} from "lucide-react";
import { getApiUrl } from "@/lib/api";
import { MetricTip } from "@/components/FinancialTooltip";
import { LaborPmiScorecard } from "@/components/LaborPmiScorecard";

const REGIME_COLORS: Record<string, string> = {
  RISK_ON: "text-emerald-400 bg-emerald-950/70 border-emerald-700",
  NEUTRAL: "text-amber-300 bg-amber-950/70 border-amber-700",
  RISK_OFF: "text-rose-400 bg-rose-950/70 border-rose-700",
};

const SIGNAL_BADGES: Record<string, string> = {
  BUBBLE_CLIMAX: "text-rose-300 bg-rose-950/80 border-rose-600",
  CRASH_CLIMAX: "text-emerald-300 bg-emerald-950/80 border-emerald-600",
  NONE: "text-slate-400 bg-slate-900 border-slate-700",
};

function fmtSigned(v: any, decimals = 1, suffix = "%"): string {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
  const n = Number(v);
  return `${n >= 0 ? "+" : ""}${n.toFixed(decimals)}${suffix}`;
}

export default function VPRadarPage() {
  const [data, setData] = useState<any>(null);
  const [status, setStatus] = useState<"loading" | "warming" | "ready" | "error">("loading");
  const [refreshing, setRefreshing] = useState<boolean>(false);
  const [selectedLpplTicker, setSelectedLpplTicker] = useState<string>("SPY");
  const [showMacroDetails, setShowMacroDetails] = useState<boolean>(false);
  const [showDbTiers, setShowDbTiers] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const fetchSnapshot = useCallback(async () => {
    try {
      const res = await fetch(getApiUrl("/api/v1/vp-radar/snapshot"), { cache: "no-store" });
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }
      const json = await res.json();
      if (json?.status === "warming") {
        setStatus("warming");
        setRefreshing(true);
      } else if (json && json.macro_risk) {
        setData(json);
        setStatus("ready");
        setRefreshing(Boolean(json.refreshing));
        if (json.lppl_alerts?.length > 0) {
          setSelectedLpplTicker((prev) =>
            json.lppl_alerts.some((a: any) => a.ticker === prev) ? prev : json.lppl_alerts[0].ticker
          );
        }
      }
      setErrorMsg(null);
    } catch (e: any) {
      setErrorMsg(e?.message || "Failed to load VP Radar snapshot");
      setStatus((prev) => (prev === "ready" ? "ready" : "error"));
    }
  }, []);

  const triggerRefresh = useCallback(
    async (forceSlow: boolean = false) => {
      setRefreshing(true);
      try {
        await fetch(getApiUrl(`/api/v1/vp-radar/refresh${forceSlow ? "?force_slow=true" : ""}`), {
          method: "POST",
        });
        setTimeout(() => fetchSnapshot(), 1200);
      } catch {
        setRefreshing(false);
      }
    },
    [fetchSnapshot]
  );

  useEffect(() => {
    fetchSnapshot();
    // Global Refresh Data already runs VPEngine in Stage 2 — just re-read DB snapshot instead of spawning a duplicate run
    const handleGlobalRefresh = () => {
      setTimeout(() => fetchSnapshot(), 1500);
    };
    window.addEventListener("macro-nowcast-global-refresh", handleGlobalRefresh);
    return () => window.removeEventListener("macro-nowcast-global-refresh", handleGlobalRefresh);
  }, [fetchSnapshot]);

  // Poll cleanly while backend thread computes initial snapshot or manual refresh
  useEffect(() => {
    if (!refreshing && status !== "warming") return;
    const id = setInterval(() => {
      fetchSnapshot();
    }, 3000);
    return () => clearInterval(id);
  }, [refreshing, status, fetchSnapshot]);

  const macroRisk = data?.macro_risk || {};
  const lei = data?.lei_diffusion || {};
  const oecd = lei?.oecd_cli_g10 || {};
  const liq = data?.liquidity || {};
  const bcfi = liq?.bcfi || {};
  const lpplAlerts: any[] = data?.lppl_alerts || [];
  const ms = data?.breadth_squeeze || {};
  const dtw = data?.dtw_analogs || {};
  const sectors: any[] = data?.capital_cycle_vs_crowding || [];
  const globalCtx = data?.global_macro_context || {};
  const zulaufCycleStrip: any[] = data?.zulauf_cycle_momentum?.tickers || [];
  const guides = data?.plain_english_guides || {};
  const dbTiers = data?.db_cache_tiers || {};

  const selectedLppl = useMemo(() => {
    return lpplAlerts.find((a) => a.ticker === selectedLpplTicker) || lpplAlerts[0] || null;
  }, [lpplAlerts, selectedLpplTicker]);

  const riskScore = Number(macroRisk.score ?? 50);
  const riskRegime = String(macroRisk.regime || "NEUTRAL");

  return (
    <div className="space-y-6 animate-in fade-in duration-300">
      {/* HEADER BAR */}
      <div className="border-b border-slate-800/80 pb-4 flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-2 text-cyan-400 text-xs font-mono uppercase tracking-wider font-semibold">
            <Radar className="h-4 w-4" />
            <span>VARIANT PERCEPTION (VP) ANALYTIC FRAMEWORK &bull; CYCLE &amp; BUBBLE RADAR</span>
          </div>
          <h1 className="text-xl font-bold font-mono text-slate-100 mt-0.5">
            Macro Risk Indicator, Hierarchy of Money, LPPL Climax, Market Structure, DTW &amp; Capital Cycle 3.0
          </h1>
          <p className="text-xs text-slate-400 font-mono mt-0.5">
            Synchronized with Project-Global Macro State using 5-Tier DB persistence across FRED, OECD, BIS Policy Rates, SEC EDGAR &amp; Market OHLCV. Hover underlined terms for definitions.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 font-mono text-xs">
          {data?.as_of_utc && (
            <span className="px-2.5 py-1 rounded bg-slate-900 border border-slate-800 text-slate-400">
              Synced: <strong className="text-slate-200">{new Date(data.as_of_utc).toLocaleTimeString()}</strong>
              {data.compute_time_sec ? ` (${data.compute_time_sec}s)` : ""}
            </span>
          )}
          <button
            type="button"
            onClick={() => triggerRefresh(false)}
            disabled={refreshing}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-gradient-to-r from-cyan-600 to-blue-600 hover:from-cyan-500 hover:to-blue-500 disabled:opacity-60 text-white font-semibold shadow transition"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
            <span>{refreshing ? "Computing VP Engines..." : "Refresh VP Radar"}</span>
          </button>
          <button
            type="button"
            onClick={() => triggerRefresh(true)}
            disabled={refreshing}
            title="Re-fetch slow monthly/quarterly DB tiers (SEC EDGAR Capital Cycle, OECD G10 CLI, BIS BCFI)"
            className="flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-slate-900 hover:bg-slate-800 border border-slate-700 text-slate-300 transition disabled:opacity-50"
          >
            <Database className="h-3.5 w-3.5 text-amber-400" />
            <span>Rebuild All Tiers</span>
          </button>
        </div>
      </div>

      {errorMsg && (
        <div className="p-3 rounded-xl bg-rose-950/60 border border-rose-700 text-rose-200 text-xs font-mono flex items-center gap-2">
          <AlertTriangle className="h-4 w-4 text-rose-400 shrink-0" />
          <span>{errorMsg}</span>
        </div>
      )}

      {status === "warming" && !data && (
        <div className="p-8 rounded-2xl bg-[#0c121e] border border-cyan-800/50 text-center space-y-2 font-mono">
          <RefreshCw className="h-6 w-6 text-cyan-400 animate-spin mx-auto" />
          <div className="text-sm text-cyan-300 font-bold">Warming Live Variant Perception Quantitative Engines...</div>
          <p className="text-xs text-slate-400">
            Running PLUS LEIs, OECD G10 CLI, BIS BCFI, Filimonov-Sornette LPPL, DTW &amp; SEC EDGAR Capital Cycle 3.0 in background thread.
          </p>
        </div>
      )}

      {/* 0. PROJECT-GLOBAL MACRO REGIME RECONCILIATION STRIP */}
      {data && globalCtx?.active_regime_label && (
        <section className="p-4 rounded-2xl bg-[#0b1322] border border-cyan-800/50 shadow-lg space-y-2 font-mono text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <Compass className="h-4 w-4 text-cyan-400" />
              <span className="text-cyan-400 font-bold uppercase">Project-Global Macro Alignment:</span>
              <span className="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-white font-bold">
                {globalCtx.active_regime_label} ({globalCtx.hedgeye_monthly_quad_label})
              </span>
              <span className="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-slate-300">
                Fwd 1Q: <strong className="text-cyan-300">{globalCtx.forward_1q_quad}</strong>
              </span>
              <span className="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-slate-300">
                <MetricTip term="MACRO THROTTLE">Throttle</MetricTip>: <strong className="text-amber-300">{globalCtx.macro_throttle_pct}%</strong>
              </span>
              <span className="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-slate-300">
                US Net Liq: <strong className="text-emerald-300">${Number(globalCtx.us_net_liquidity_usd_bn || 0).toLocaleString()}B</strong>
              </span>
              <span className="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-slate-300">
                <MetricTip term="VP ACCORD 2.0">Accord 2.0</MetricTip>: <strong className="text-rose-300">{globalCtx.accord_2_0_probability_pct}%</strong>
              </span>
              <span
                className={`px-2 py-0.5 rounded border font-bold ${
                  globalCtx.alignment_status === "ALIGNED"
                    ? "bg-emerald-950/70 border-emerald-700 text-emerald-300"
                    : "bg-amber-950/70 border-amber-700 text-amber-300"
                }`}
              >
                {globalCtx.alignment_status} WITH VP RADAR
              </span>
            </div>
            <Link href="/liquidity-allocation" className="text-cyan-400 hover:text-cyan-300 font-semibold">
              Open Liquidity &amp; Allocation &rarr;
            </Link>
          </div>
          <p className="text-slate-300 font-sans text-xs leading-relaxed">{globalCtx.reconciliation_summary}</p>
        </section>
      )}

      {/* 1. TOP REGIME STRIP & SCORECARDS WITH PLAIN-ENGLISH SUMMARIES */}
      {data && (
        <section className="p-5 rounded-2xl bg-[#0c121e] border border-slate-800 shadow-xl space-y-4">
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-stretch">
            {/* Macro Risk Gauge (0-100) */}
            <div className="lg:col-span-4 p-4 rounded-xl bg-slate-950/80 border border-slate-800 flex flex-col justify-between space-y-3">
              <div className="flex items-center justify-between">
                <span className="text-xs font-mono text-cyan-400 font-bold uppercase">
                  <MetricTip term="VP MACRO RISK">1. VP MACRO RISK (0–100)</MetricTip>
                </span>
                <span className={`px-2 py-0.5 rounded border text-xs font-mono font-bold ${REGIME_COLORS[riskRegime] || REGIME_COLORS.NEUTRAL}`}>
                  {riskRegime.replace("_", " ")}
                </span>
              </div>

              <div className="flex items-baseline gap-3">
                <span className="text-3xl font-black font-mono text-white">{riskScore.toFixed(1)}</span>
                <span className="text-xs font-mono text-slate-400">Composite Z: {fmtSigned(macroRisk.composite_z, 2, "σ")}</span>
              </div>

              {/* Gauge Bar */}
              <div className="space-y-1">
                <div className="relative h-3 w-full rounded-full overflow-hidden flex border border-slate-800">
                  <div className="w-[45%] bg-rose-600/70" title="0-45 Risk-Off" />
                  <div className="w-[15%] bg-amber-500/70" title="45-60 Neutral" />
                  <div className="w-[40%] bg-emerald-500/70" title="60-100 Risk-On" />
                  <div
                    className="absolute top-0 bottom-0 w-1.5 bg-white shadow-[0_0_8px_#fff]"
                    style={{ left: `calc(${Math.min(99, Math.max(1, riskScore))}% - 3px)` }}
                  />
                </div>
                <div className="flex justify-between text-[10px] font-mono text-slate-500">
                  <span>0 Risk-Off</span>
                  <span>45 Neutral</span>
                  <span>60 Risk-On</span>
                  <span>100</span>
                </div>
              </div>

              <p className="text-[11px] font-sans text-slate-300 leading-snug pt-1 border-t border-slate-800/70">
                {guides.macro_risk}
              </p>
            </div>

            {/* Hierarchy of Money + US/Global LEI Cards */}
            <div className="lg:col-span-8 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3 font-mono">
              {/* Card A: Mehrling Multiplier */}
              <div className="p-3.5 rounded-xl bg-slate-950/70 border border-slate-800 flex flex-col justify-between space-y-2">
                <div>
                  <div className="text-[11px] text-slate-400 uppercase">
                    <MetricTip term="MEHRLING MULTIPLIER">Mehrling Multiplier</MetricTip>
                  </div>
                  <div className={`text-xl font-black mt-0.5 ${Number(liq.mehrling_multiplier) >= 0 ? "text-emerald-400" : "text-amber-400"}`}>
                    {fmtSigned(liq.mehrling_multiplier, 2, "σ")}
                  </div>
                  <div className="text-[11px] text-slate-500">
                    6-Layer Safety &bull; ^MOVE: <strong className="text-slate-300">{liq.move_latest ?? "—"}</strong>
                  </div>
                </div>
                <p className="text-[11px] font-sans text-slate-300 leading-snug">{guides.mehrling_multiplier}</p>
              </div>

              {/* Card B: BCFI */}
              <div className="p-3.5 rounded-xl bg-slate-950/70 border border-slate-800 flex flex-col justify-between space-y-2">
                <div>
                  <div className="text-[11px] text-slate-400 uppercase">
                    <MetricTip term="BCFI">BCFI Policy Easing</MetricTip>
                  </div>
                  <div className="text-xl font-black text-cyan-300 mt-0.5">
                    {Number(bcfi.bcfi_easing_pct ?? 50).toFixed(0)}%
                  </div>
                  <div className="text-[11px] text-slate-500">
                    {bcfi.easing_count ?? 0}/{bcfi.total_banks ?? 9} CBs Easing (BIS 6M)
                  </div>
                </div>
                <p className="text-[11px] font-sans text-slate-300 leading-snug">{guides.bcfi}</p>
              </div>

              {/* Card C: Global Excess Liquidity */}
              <div className="p-3.5 rounded-xl bg-slate-950/70 border border-slate-800 flex flex-col justify-between space-y-2">
                <div>
                  <div className="text-[11px] text-slate-400 uppercase">
                    <MetricTip term="EXCESS LIQUIDITY">Excess Liquidity Z</MetricTip>
                  </div>
                  <div className={`text-xl font-black mt-0.5 ${Number(liq.excess_liquidity_z) >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                    {fmtSigned(liq.excess_liquidity_z, 2, "σ")}
                  </div>
                  <div className="text-[11px] text-slate-500">
                    Real M2 vs Output: {fmtSigned(liq.excess_liquidity_yoy_pct, 1, "%")}
                  </div>
                </div>
                <p className="text-[11px] font-sans text-slate-300 leading-snug">{guides.excess_liquidity}</p>
              </div>

              {/* Card D: US PLUS LEI */}
              <div className="p-3.5 rounded-xl bg-slate-950/70 border border-slate-800 flex flex-col justify-between space-y-2">
                <div>
                  <div className="text-[11px] text-slate-400 uppercase">
                    <MetricTip term="LEI DIFFUSION">US PLUS LEI Diffusion</MetricTip>
                  </div>
                  <div className="flex items-baseline gap-2 mt-0.5">
                    <span className="text-lg font-black text-emerald-400">{Number(lei.growth_diffusion_pct ?? 0).toFixed(0)}%G</span>
                    <span className="text-xs text-slate-500">/</span>
                    <span className="text-lg font-black text-amber-400">{Number(lei.inflation_diffusion_pct ?? 0).toFixed(0)}%I</span>
                  </div>
                  <div className="text-[11px] text-slate-500">
                    Z: {fmtSigned(lei.growth_lei_z, 2, "σ")} / {fmtSigned(lei.inflation_lei_z, 2, "σ")}
                  </div>
                </div>
                <p className="text-[11px] font-sans text-slate-300 leading-snug">{guides.lei_diffusion}</p>
              </div>

              {/* Card E: OECD G10 CLI */}
              <div className="p-3.5 rounded-xl bg-slate-950/70 border border-slate-800 flex flex-col justify-between space-y-2 sm:col-span-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="text-[11px] text-slate-400 uppercase flex items-center gap-1.5">
                      <Globe className="h-3.5 w-3.5 text-cyan-400" />
                      <MetricTip term="OECD CLI">Global G10+ OECD CLI Diffusion</MetricTip>
                    </div>
                    <div className="flex items-baseline gap-3 mt-0.5">
                      <span className={`text-xl font-black ${Number(oecd.global_cli_diffusion_pct) >= 50 ? "text-emerald-400" : "text-amber-300"}`}>
                        {Number(oecd.global_cli_diffusion_pct ?? 50).toFixed(0)}% Rising (3M)
                      </span>
                      <span className="text-xs text-slate-400">
                        {oecd.rising_count ?? 0}/{oecd.total_economies ?? 10} accelerating &bull; {Number(oecd.pct_expanding_above_100 ?? 50).toFixed(0)}% above 100
                      </span>
                    </div>
                  </div>
                </div>
                <p className="text-[11px] font-sans text-slate-300 leading-snug">{guides.oecd_cli}</p>
              </div>
            </div>
          </div>

          {/* Toggle Detailed LEI, BIS, OECD & Mehrling Breakdown */}
          <div className="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-slate-800/70">
            <div className="flex flex-wrap gap-2 text-xs font-mono text-slate-400">
              <span><MetricTip term="NFCI">NFCI</MetricTip>: <strong className="text-slate-200">{liq.nfci_latest}</strong></span>
              <span>&bull;</span>
              <span><MetricTip term="10Y-2Y">10Y-2Y</MetricTip>: <strong className="text-slate-200">{fmtSigned(liq.t10y2y_latest, 2, "%")}</strong></span>
              <span>&bull;</span>
              <span>BCFI: <strong className="text-cyan-300">{bcfi.source}</strong></span>
              <span>&bull;</span>
              <span>CLI: <strong className="text-cyan-300">{oecd.source}</strong></span>
            </div>
            <button
              type="button"
              onClick={() => setShowMacroDetails((v) => !v)}
              className="flex items-center gap-1 text-xs font-mono text-cyan-400 hover:text-cyan-300"
            >
              <span>{showMacroDetails ? "Hide" : "Inspect"} LEIs, Mehrling Layers, BIS Banks &amp; OECD G10</span>
              {showMacroDetails ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
            </button>
          </div>

          {showMacroDetails && (
            <div className="grid grid-cols-1 lg:grid-cols-4 gap-4 pt-2 border-t border-slate-800/80 text-xs font-mono">
              <div className="space-y-2">
                <div className="text-cyan-300 font-bold uppercase"><MetricTip term="PLUS LEI">PLUS US LEI Inputs</MetricTip></div>
                <div className="space-y-1">
                  {[...(lei.growth_inputs || []), ...(lei.inflation_inputs || [])].map((item: any) => (
                    <div key={item.series_id} className="flex items-center justify-between px-2 py-1 rounded bg-slate-900/60 border border-slate-800/70">
                      <span className="text-slate-300 truncate max-w-[160px]">{item.label}</span>
                      <span className={item.positive_momentum ? "text-emerald-400" : "text-rose-400"}>
                        {fmtSigned(item.z_score, 2, "σ")}
                      </span>
                    </div>
                  ))}
                </div>
              </div>

              <div className="space-y-2">
                <div className="text-cyan-300 font-bold uppercase"><MetricTip term="MEHRLING MULTIPLIER">Mehrling 6-Layer Safety</MetricTip></div>
                <div className="space-y-1">
                  {(liq.mehrling_layers || []).map((lyr: any) => (
                    <div key={lyr.layer} className="flex items-center justify-between px-2 py-1 rounded bg-slate-900/60 border border-slate-800/70">
                      <span className="text-slate-300 truncate max-w-[150px]">{lyr.layer}</span>
                      <span className="text-slate-200">
                        {lyr.latest_value}{" "}
                        <strong className={lyr.z_score >= 0 ? "text-emerald-400" : "text-rose-400"}>
                          ({fmtSigned(lyr.z_score, 2, "σ")})
                        </strong>
                      </span>
                    </div>
                  ))}
                </div>
              </div>

              <div className="space-y-2">
                <div className="text-cyan-300 font-bold uppercase"><MetricTip term="BCFI">BIS G20 Policy Breadth</MetricTip></div>
                <div className="space-y-1">
                  {(bcfi.banks || []).map((b: any) => (
                    <div key={b.code} className="flex items-center justify-between px-2 py-1 rounded bg-slate-900/60 border border-slate-800/70">
                      <span className="text-slate-300 truncate max-w-[115px]">{b.central_bank}</span>
                      <span className="flex items-center gap-1.5">
                        <span className="text-slate-200">{b.policy_rate_pct}%</span>
                        <span
                          className={`px-1 py-0.5 rounded text-[10px] font-bold ${
                            b.stance === "EASING"
                              ? "bg-emerald-950 text-emerald-300"
                              : b.stance === "TIGHTENING"
                                ? "bg-rose-950 text-rose-300"
                                : "bg-slate-800 text-slate-400"
                          }`}
                        >
                          {b.change_6m_bps > 0 ? "+" : ""}{b.change_6m_bps}bp
                        </span>
                      </span>
                    </div>
                  ))}
                </div>
              </div>

              <div className="space-y-2">
                <div className="text-cyan-300 font-bold uppercase"><MetricTip term="OECD CLI">OECD G10+ CLI Levels</MetricTip></div>
                <div className="space-y-1">
                  {(oecd.countries || []).map((c: any) => (
                    <div key={c.iso3} className="flex items-center justify-between px-2 py-1 rounded bg-slate-900/60 border border-slate-800/70">
                      <span className="text-slate-300">{c.country}</span>
                      <span className="flex items-center gap-1.5">
                        <span className="text-slate-200">{c.cli_level}</span>
                        <span className={`text-[10px] font-bold ${c.rising_3m ? "text-emerald-400" : "text-rose-400"}`}>
                          ({fmtSigned(c.chg_3m, 2, "")})
                        </span>
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}
        </section>
      )}

      {/* 1B. GRANULAR LABOR CYCLE WATERFALL & 75/25 SERVICE-WEIGHTED PMI */}
      <LaborPmiScorecard titlePrefix="1B." />

      {/* 1C. ZULAUF MULTI-TIMEFRAME CYCLE MOMENTUM & NON-CONFIRMATION STRIP */}
      {zulaufCycleStrip.length > 0 && (
        <section className="p-5 rounded-2xl bg-[#0c121e] border border-slate-800 shadow-xl space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/80 pb-2.5">
            <div>
              <div className="text-xs font-mono text-cyan-400 font-bold uppercase tracking-wider">
                1C. ZULAUF CYCLE TIMING &bull; WEEKLY DIVERGENCE &amp; RUBBER-BAND ENGINE
              </div>
              <p className="text-xs text-slate-400 font-sans mt-0.5">
                Detects <MetricTip term="BEARISH NON-CONFIRMATION">Bearish Non-Confirmations</MetricTip>,{" "}
                <MetricTip term="RUBBER-BAND LIQUIDATION">Rubber-Band Liquidation Bottoms</MetricTip>, and{" "}
                <MetricTip term="MONTHLY COPPOCK">Monthly Coppock Secular Turns</MetricTip> across macro bellwethers.
              </p>
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-2.5 font-mono text-xs">
            {zulaufCycleStrip.map((z: any) => {
              const toneColor =
                z.tone === "rose"
                  ? "text-rose-300"
                  : z.tone === "amber"
                    ? "text-amber-300"
                    : z.tone === "emerald"
                      ? "text-emerald-300"
                      : z.tone === "blue"
                        ? "text-cyan-300"
                        : "text-slate-300";
              return (
                <div key={z.ticker} className="p-3 rounded-xl bg-slate-950/80 border border-slate-800 flex flex-col justify-between space-y-2 min-w-0">
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-baseline justify-between gap-1">
                      <span className="text-sm font-black text-white">${z.ticker}</span>
                      <span className={`text-[10px] font-bold whitespace-normal break-words ${toneColor}`}>
                        {z.badge_label}
                      </span>
                    </div>
                    <div className="grid grid-cols-3 gap-1 pt-1 border-t border-slate-800/80 text-[10px]">
                      <div className="min-w-0">
                        <div className="text-slate-500">
                          <MetricTip term="ZULAUF WEEKLY MACD">Wk MACD</MetricTip>
                        </div>
                        <div className={`font-bold whitespace-normal break-words ${
                          z.weekly_macd?.state === "TURNING_UP" || z.weekly_macd?.state === "BULLISH"
                            ? "text-emerald-400"
                            : "text-rose-400"
                        }`}>
                          {z.weekly_macd?.state?.replace("_", " ")}
                        </div>
                      </div>
                      <div className="min-w-0">
                        <div className="text-slate-500">
                          <MetricTip term="MONTHLY COPPOCK">Coppock</MetricTip>
                        </div>
                        <div className={`font-bold ${
                          z.monthly_coppock?.slope === "RISING"
                            ? "text-emerald-400"
                            : z.monthly_coppock?.slope === "FALLING"
                              ? "text-rose-400"
                              : "text-slate-300"
                        }`}>
                          {z.monthly_coppock?.slope || "FLAT"}
                        </div>
                      </div>
                      <div className="min-w-0">
                        <div className="text-slate-500">
                          <MetricTip term="20W DEPARTURE Z">20w Z</MetricTip>
                        </div>
                        <div className={`font-bold ${
                          Number(z.departure_z_3y ?? 0) <= -2.0
                            ? "text-emerald-400"
                            : Number(z.departure_z_3y ?? 0) >= 2.0
                              ? "text-rose-400"
                              : "text-cyan-300"
                        }`}>
                          {Number(z.departure_z_3y ?? 0) >= 0 ? "+" : ""}{z.departure_z_3y}σ
                        </div>
                      </div>
                    </div>
                  </div>
                  <p className="text-[10px] font-sans text-slate-400 leading-snug">{z.plain_english}</p>
                </div>
              );
            })}
          </div>
        </section>
      )}

      {/* 2. REAL-TIME LPPL BUBBLE & CRASH CLIMAX SCANNER */}
      {data && (
        <section className="p-5 rounded-2xl bg-[#0c121e] border border-slate-800 shadow-xl space-y-4">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-b border-slate-800/80 pb-3">
            <div>
              <h2 className="text-base font-mono font-bold text-slate-100 flex items-center gap-2">
                <ShieldAlert className="h-4 w-4 text-rose-400" />
                <span>2. REAL-TIME <MetricTip term="LPPL">LPPL</MetricTip> BUBBLE &amp; CRASH CLIMAX SCANNER</span>
              </h2>
              <p className="text-xs text-slate-300 font-sans mt-1 flex items-center gap-1.5">
                <Info className="h-3.5 w-3.5 text-cyan-400 shrink-0" />
                <span>{guides.lppl}</span>
              </p>
            </div>
            <span className="text-xs font-mono text-slate-400 shrink-0">Click any row to inspect fit</span>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
            <div className="lg:col-span-7 overflow-x-auto rounded-xl border border-slate-800">
              <table className="w-full text-left font-mono text-xs">
                <thead className="bg-slate-900/90 text-slate-400 border-b border-slate-800">
                  <tr>
                    <th className="py-2 px-3">Asset</th>
                    <th className="py-2 px-3">Spot</th>
                    <th className="py-2 px-3">60D</th>
                    <th className="py-2 px-3"><MetricTip term="BUBBLE CLIMAX">Signal</MetricTip></th>
                    <th className="py-2 px-3">Conf %</th>
                    <th className="py-2 px-3"><MetricTip term="T_C WINDOW">t_c Window</MetricTip></th>
                    <th className="py-2 px-3"><MetricTip term="R2 FIT">R&sup2;</MetricTip> / <MetricTip term="M EXPONENT">m</MetricTip></th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70 bg-slate-950/60">
                  {lpplAlerts.map((row: any) => {
                    const isSel = row.ticker === selectedLppl?.ticker;
                    const hasActiveTc = row.signal !== "NONE" && row.tc_min_days != null;
                    return (
                      <tr
                        key={row.ticker}
                        onClick={() => setSelectedLpplTicker(row.ticker)}
                        className={`cursor-pointer transition ${
                          isSel ? "bg-cyan-950/40 border-l-2 border-cyan-400" : "hover:bg-slate-900/50"
                        }`}
                      >
                        <td className="py-2 px-3 font-bold text-white">${row.ticker}</td>
                        <td className="py-2 px-3 text-slate-200">${Number(row.spot_price).toLocaleString()}</td>
                        <td className={`py-2 px-3 ${row.ret_60d_pct >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                          {fmtSigned(row.ret_60d_pct, 1, "%")}
                        </td>
                        <td className="py-2 px-3">
                          <span className={`px-1.5 py-0.5 rounded border text-[10px] font-bold ${SIGNAL_BADGES[row.signal] || SIGNAL_BADGES.NONE}`}>
                            {row.signal}
                          </span>
                        </td>
                        <td className="py-2 px-3 font-bold text-cyan-300">
                          {row.confidence_pct}% ({row.valid_windows}/{row.total_windows})
                        </td>
                        <td className="py-2 px-3 text-slate-300">
                          {hasActiveTc ? `${row.tc_min_days}–${row.tc_max_days}d` : "—"}
                        </td>
                        <td className="py-2 px-3 text-slate-400">
                          {row.best_r2} / {row.m_exponent}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            <div className="lg:col-span-5 p-4 rounded-xl bg-slate-950/70 border border-slate-800 flex flex-col justify-between space-y-2">
              {selectedLppl ? (
                <>
                  <div className="flex items-center justify-between font-mono text-xs">
                    <div>
                      <span className="font-bold text-white text-sm">${selectedLppl.ticker} LPPL Trajectory</span>
                      <div className="text-slate-400 text-[11px]">
                        Horizon: {selectedLppl.tc_window_dates} ({selectedLppl.conviction})
                      </div>
                    </div>
                    <span className="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-cyan-300">
                      <MetricTip term="OMEGA">&omega;={selectedLppl.omega}</MetricTip> &bull; <MetricTip term="M EXPONENT">m={selectedLppl.m_exponent}</MetricTip>
                    </span>
                  </div>
                  <div className="h-[260px] w-full">
                    <ResponsiveContainer width="100%" height="100%">
                      <ComposedChart data={selectedLppl.chart_series || []} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                        <XAxis dataKey="date" stroke="#64748b" tick={{ fontSize: 10 }} minTickGap={24} />
                        <YAxis domain={["auto", "auto"]} stroke="#64748b" tick={{ fontSize: 10 }} width={52} />
                        <Tooltip contentStyle={{ backgroundColor: "#0f172a", borderColor: "#334155", fontSize: 11 }} />
                        <Legend wrapperStyle={{ fontSize: 11 }} />
                        <Line type="monotone" dataKey="actual" name="Actual Price" stroke="#22d3ee" dot={false} strokeWidth={2} />
                        <Line type="monotone" dataKey="fitted" name="LPPL Fit" stroke="#f43f5e" dot={false} strokeDasharray="4 4" strokeWidth={2} />
                      </ComposedChart>
                    </ResponsiveContainer>
                  </div>
                </>
              ) : (
                <div className="text-xs font-mono text-slate-500 p-8 text-center">No LPPL series selected.</div>
              )}
            </div>
          </div>
        </section>
      )}

      {/* 3. MARKET STRUCTURE & BREADTH SQUEEZE PANEL */}
      {data && (
        <section className="p-5 rounded-2xl bg-[#0c121e] border border-slate-800 shadow-xl space-y-4">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-b border-slate-800/80 pb-3">
            <div>
              <h2 className="text-base font-mono font-bold text-slate-100 flex items-center gap-2">
                <Activity className="h-4 w-4 text-emerald-400" />
                3. MARKET STRUCTURE, NARROW BREADTH, VP THRUST &amp; AUTOCORRELATION
              </h2>
              <p className="text-xs text-slate-300 font-sans mt-1 flex items-center gap-1.5">
                <Info className="h-3.5 w-3.5 text-cyan-400 shrink-0" />
                <span>{guides.breadth_squeeze}</span>
              </p>
            </div>
            <div className="flex flex-wrap gap-2 font-mono text-xs shrink-0">
              {ms.narrow_breadth_warning && (
                <span className="px-2 py-0.5 rounded bg-amber-950/80 border border-amber-600 text-amber-300 font-bold">
                  NARROW BREADTH WARNING
                </span>
              )}
              <span className="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-slate-300">
                <MetricTip term="EQUITY SUPPLY SURGE">SEC 30D S-1/424B4</MetricTip>: <strong>{ms.equity_supply?.filings_30d ?? 0}</strong> ({fmtSigned(ms.equity_supply?.change_pct, 1, "%")} &bull; {ms.equity_supply?.status})
              </span>
            </div>
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-5 gap-3 font-mono text-xs">
            <div className="p-3 rounded-xl bg-slate-950/70 border border-slate-800">
              <div className="text-slate-400"><MetricTip term="50D / 200D SMA">% &gt; 50D / 200D SMA</MetricTip></div>
              <div className="text-base font-bold text-white mt-0.5">
                {ms.pct_above_50d_sma}% / {ms.pct_above_200d_sma}%
              </div>
              <div className="text-[10px] text-slate-500">Higher = broad bull rally</div>
            </div>
            <div className="p-3 rounded-xl bg-slate-950/70 border border-slate-800">
              <div className="text-slate-400"><MetricTip term="RSP/SPY">RSP / SPY 60D RoC</MetricTip></div>
              <div className={`text-base font-bold mt-0.5 ${ms.rsp_spy_60d_roc_pct >= 0 ? "text-emerald-400" : "text-amber-300"}`}>
                {fmtSigned(ms.rsp_spy_60d_roc_pct, 2, "%")}
              </div>
              <div className="text-[10px] text-slate-500">Falling = mega-cap narrow tape</div>
            </div>
            <div className="p-3 rounded-xl bg-slate-950/70 border border-slate-800">
              <div className="text-slate-400"><MetricTip term="BREADTH DIVERGENCE">Breadth Divergence Z</MetricTip></div>
              <div className="text-base font-bold text-cyan-300 mt-0.5">{fmtSigned(ms.breadth_divergence_z, 2, "σ")}</div>
              <div className="text-[10px] text-slate-500">Cap vs equal-weight gap</div>
            </div>
            <div className="p-3 rounded-xl bg-slate-950/70 border border-slate-800">
              <div className="text-slate-400"><MetricTip term="VP THRUST">VP Thrust Z (&lt;-2.0)</MetricTip></div>
              <div className={`text-base font-bold mt-0.5 ${ms.vp_thrust_z < -2.0 ? "text-emerald-400" : "text-white"}`}>
                {fmtSigned(ms.vp_thrust_z, 2, "σ")}
              </div>
              <div className="text-[10px] text-slate-500">{ms.vp_thrust_alert}</div>
            </div>
            <div className="p-3 rounded-xl bg-slate-950/70 border border-slate-800">
              <div className="text-slate-400"><MetricTip term="VP AUTOCORRELATION">VP Autocorr (&gt;0.45)</MetricTip></div>
              <div className={`text-base font-bold mt-0.5 ${ms.vp_autocorrelation > 0.45 ? "text-amber-300" : "text-white"}`}>
                {Number(ms.vp_autocorrelation ?? 0).toFixed(3)}
              </div>
              <div className="text-[10px] text-slate-500">{ms.vp_autocorr_alert}</div>
            </div>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div className="p-3 rounded-xl bg-slate-950/70 border border-slate-800">
              <div className="text-xs font-mono font-bold text-slate-300 mb-2">SPY vs. Equal-Weight Breadth (% &gt; 50D SMA)</div>
              <div className="h-[240px]">
                <ResponsiveContainer width="100%" height="100%">
                  <ComposedChart data={ms.history_120d || []}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                    <XAxis dataKey="date" stroke="#64748b" tick={{ fontSize: 10 }} minTickGap={25} />
                    <YAxis yAxisId="left" domain={["auto", "auto"]} stroke="#22d3ee" tick={{ fontSize: 10 }} width={46} />
                    <YAxis yAxisId="right" orientation="right" domain={[0, 100]} stroke="#10b981" tick={{ fontSize: 10 }} width={40} />
                    <Tooltip contentStyle={{ backgroundColor: "#0f172a", borderColor: "#334155", fontSize: 11 }} />
                    <Legend wrapperStyle={{ fontSize: 11 }} />
                    <Line yAxisId="left" type="monotone" dataKey="spy" name="SPY Price" stroke="#22d3ee" dot={false} strokeWidth={2} />
                    <Line yAxisId="right" type="monotone" dataKey="pct_above_50d" name="% > 50D SMA" stroke="#10b981" dot={false} strokeWidth={1.8} />
                    <ReferenceLine yAxisId="right" y={50} stroke="#f59e0b" strokeDasharray="3 3" />
                  </ComposedChart>
                </ResponsiveContainer>
              </div>
            </div>

            <div className="p-3 rounded-xl bg-slate-950/70 border border-slate-800">
              <div className="text-xs font-mono font-bold text-slate-300 mb-2">VP Thrust Z-Score (&lt;-2.0 Squeeze) &amp; Autocorrelation (&gt;0.45)</div>
              <div className="h-[240px]">
                <ResponsiveContainer width="100%" height="100%">
                  <ComposedChart data={ms.history_120d || []}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                    <XAxis dataKey="date" stroke="#64748b" tick={{ fontSize: 10 }} minTickGap={25} />
                    <YAxis yAxisId="z" domain={[-3.5, 3.5]} stroke="#a855f7" tick={{ fontSize: 10 }} width={40} />
                    <YAxis yAxisId="corr" orientation="right" domain={[-1, 1]} stroke="#f59e0b" tick={{ fontSize: 10 }} width={40} />
                    <Tooltip contentStyle={{ backgroundColor: "#0f172a", borderColor: "#334155", fontSize: 11 }} />
                    <Legend wrapperStyle={{ fontSize: 11 }} />
                    <Bar yAxisId="z" dataKey="vp_thrust_z" name="VP Thrust Z" fill="#a855f7" opacity={0.7} />
                    <Line yAxisId="corr" type="monotone" dataKey="vp_autocorrelation" name="VP Autocorr" stroke="#f59e0b" dot={false} strokeWidth={2} />
                    <ReferenceLine yAxisId="z" y={-2.0} stroke="#10b981" strokeDasharray="3 3" />
                    <ReferenceLine yAxisId="corr" y={0.45} stroke="#f43f5e" strokeDasharray="3 3" />
                  </ComposedChart>
                </ResponsiveContainer>
              </div>
            </div>
          </div>
        </section>
      )}

      {/* 4. VP ANALOG (DYNAMIC TIME WARPING) */}
      {data && (
        <section className="p-5 rounded-2xl bg-[#0c121e] border border-slate-800 shadow-xl space-y-4">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-b border-slate-800/80 pb-3">
            <div>
              <h2 className="text-base font-mono font-bold text-slate-100 flex items-center gap-2">
                <GitCompare className="h-4 w-4 text-indigo-400" />
                <span>4. VP ANALOG: <MetricTip term="DTW">DYNAMIC TIME WARPING (DTW)</MetricTip> (2000–PRESENT)</span>
              </h2>
              <p className="text-xs text-slate-300 font-sans mt-1 flex items-center gap-1.5">
                <Info className="h-3.5 w-3.5 text-cyan-400 shrink-0" />
                <span>{guides.dtw_analogs}</span>
              </p>
            </div>
            <span className="text-xs font-mono px-2.5 py-1 rounded bg-indigo-950/70 border border-indigo-700 text-indigo-300 shrink-0">
              <MetricTip term="BASE RATE RETURN">Median +1M Return</MetricTip>: <strong>{fmtSigned(dtw.base_rate_summary?.median_fwd_1m_pct, 2, "%")}</strong> ({dtw.base_rate_summary?.bias})
            </span>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
            <div className="lg:col-span-7 p-3 rounded-xl bg-slate-950/70 border border-slate-800 h-[270px]">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={dtw.overlay_chart || []}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="day" stroke="#64748b" tick={{ fontSize: 10 }} />
                  <YAxis stroke="#64748b" tick={{ fontSize: 10 }} tickFormatter={(v) => `${v}%`} width={44} />
                  <Tooltip contentStyle={{ backgroundColor: "#0f172a", borderColor: "#334155", fontSize: 11 }} />
                  <Legend wrapperStyle={{ fontSize: 11 }} />
                  <ReferenceLine y={0} stroke="#334155" />
                  <Line type="monotone" dataKey="today_pct" name={`Today (${dtw.today_start_date}..)`} stroke="#22d3ee" dot={false} strokeWidth={3} />
                  <Line type="monotone" dataKey="analog_1_pct" name="Analog #1" stroke="#10b981" dot={false} strokeDasharray="4 4" strokeWidth={1.8} />
                  <Line type="monotone" dataKey="analog_2_pct" name="Analog #2" stroke="#f59e0b" dot={false} strokeDasharray="4 4" strokeWidth={1.8} />
                  <Line type="monotone" dataKey="analog_3_pct" name="Analog #3" stroke="#a855f7" dot={false} strokeDasharray="4 4" strokeWidth={1.8} />
                </LineChart>
              </ResponsiveContainer>
            </div>

            <div className="lg:col-span-5 overflow-x-auto rounded-xl border border-slate-800">
              <table className="w-full text-left font-mono text-xs">
                <thead className="bg-slate-900/90 text-slate-400 border-b border-slate-800">
                  <tr>
                    <th className="py-2 px-3">Rank / Window</th>
                    <th className="py-2 px-3">Sim %</th>
                    <th className="py-2 px-3">+2W</th>
                    <th className="py-2 px-3">+1M</th>
                    <th className="py-2 px-3">+3M</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70 bg-slate-950/60">
                  {(dtw.analogs || []).map((a: any) => (
                    <tr key={a.rank} className="hover:bg-slate-900/50">
                      <td className="py-2.5 px-3">
                        <div className="font-bold text-white">#{a.rank} Analog</div>
                        <div className="text-[11px] text-slate-400">{a.label}</div>
                      </td>
                      <td className="py-2.5 px-3 font-bold text-cyan-300">{a.similarity_pct}%</td>
                      <td className={`py-2.5 px-3 ${a.fwd_2w_pct >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                        {fmtSigned(a.fwd_2w_pct, 1, "%")}
                      </td>
                      <td className={`py-2.5 px-3 ${a.fwd_1m_pct >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                        {fmtSigned(a.fwd_1m_pct, 1, "%")}
                      </td>
                      <td className={`py-2.5 px-3 ${a.fwd_3m_pct >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                        {fmtSigned(a.fwd_3m_pct, 1, "%")}
                      </td>
                    </tr>
                  ))}
                  {dtw.base_rate_summary && (
                    <tr className="bg-slate-900/80 font-bold">
                      <td className="py-2.5 px-3 text-indigo-300" colSpan={2}>Base-Rate Median</td>
                      <td className="py-2.5 px-3 text-slate-200">{fmtSigned(dtw.base_rate_summary.median_fwd_2w_pct, 1, "%")}</td>
                      <td className="py-2.5 px-3 text-slate-200">{fmtSigned(dtw.base_rate_summary.median_fwd_1m_pct, 1, "%")}</td>
                      <td className="py-2.5 px-3 text-slate-200">{fmtSigned(dtw.base_rate_summary.median_fwd_3m_pct, 1, "%")}</td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </section>
      )}

      {/* 5. CAPITAL CYCLE 3.0 vs. CROWDING SCORE MATRIX */}
      {data && (
        <section className="p-5 rounded-2xl bg-[#0c121e] border border-slate-800 shadow-xl space-y-4">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-b border-slate-800/80 pb-3">
            <div>
              <h2 className="text-base font-mono font-bold text-slate-100 flex items-center gap-2">
                <Layers className="h-4 w-4 text-amber-400" />
                <span>5. <MetricTip term="CAPITAL CYCLE 3.0">CAPITAL CYCLE 3.0</MetricTip> VS. <MetricTip term="CROWDING SCORE">CROWDING SCORE</MetricTip> (11 GICS SECTORS)</span>
              </h2>
              <p className="text-xs text-slate-300 font-sans mt-1 flex items-center gap-1.5">
                <Info className="h-3.5 w-3.5 text-cyan-400 shrink-0" />
                <span>{guides.capital_cycle}</span>
              </p>
            </div>
            <span className="px-2.5 py-1 rounded bg-emerald-950/70 border border-emerald-700 text-emerald-300 font-mono text-xs shrink-0">
              <MetricTip term="MIDDLE WAY">Sweet Spot: Scarcity &ge;55 &amp; Crowding 30–70</MetricTip>
            </span>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
            <div className="lg:col-span-5 p-3 rounded-xl bg-slate-950/70 border border-slate-800 h-[340px]">
              <ResponsiveContainer width="100%" height="100%">
                <ScatterChart margin={{ top: 16, right: 16, bottom: 16, left: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis
                    type="number"
                    dataKey="crowding_score"
                    name="Crowding Score"
                    domain={[0, 100]}
                    stroke="#64748b"
                    tick={{ fontSize: 10 }}
                    label={{ value: "Crowding Score (0-100)", position: "insideBottom", offset: -8, fill: "#94a3b8", fontSize: 10 }}
                  />
                  <YAxis
                    type="number"
                    dataKey="capital_scarcity_score"
                    name="Capital Scarcity"
                    domain={[0, 100]}
                    stroke="#64748b"
                    tick={{ fontSize: 10 }}
                    width={42}
                    label={{ value: "Capital Scarcity", angle: -90, position: "insideLeft", fill: "#94a3b8", fontSize: 10 }}
                  />
                  <ZAxis type="number" dataKey="marginal_roic_pct" range={[80, 220]} />
                  <ReferenceArea x1={30} x2={70} y1={55} y2={100} fill="#10b981" fillOpacity={0.12} stroke="#10b981" strokeDasharray="3 3" />
                  <ReferenceLine x={80} stroke="#f43f5e" strokeDasharray="3 3" />
                  <Tooltip
                    cursor={{ strokeDasharray: "3 3" }}
                    content={({ active, payload }) => {
                      if (!active || !payload?.length) return null;
                      const d = payload[0].payload;
                      return (
                        <div className="p-2.5 rounded-lg bg-slate-900 border border-slate-700 font-mono text-xs text-slate-200 space-y-0.5 shadow-xl">
                          <div className="font-bold text-cyan-300">{d.sector} (${d.etf})</div>
                          <div>Scarcity: <strong>{d.capital_scarcity_score}</strong> ({d.capital_cycle_regime})</div>
                          <div>Crowding: <strong>{d.crowding_score}</strong> ({d.crowding_label})</div>
                          <div>(Capex+R&amp;D)/Assets: {d.capex_rd_to_assets_pct}% | Marginal ROIC: {fmtSigned(d.marginal_roic_pct, 1, "%")}</div>
                        </div>
                      );
                    }}
                  />
                  <Scatter name="GICS Sectors" data={sectors}>
                    {sectors.map((entry: any, i: number) => (
                      <Cell
                        key={`sec-${i}`}
                        fill={
                          entry.sweet_spot
                            ? "#10b981"
                            : entry.crowding_score > 80
                              ? "#f43f5e"
                              : "#22d3ee"
                        }
                      />
                    ))}
                  </Scatter>
                </ScatterChart>
              </ResponsiveContainer>
            </div>

            <div className="lg:col-span-7 overflow-x-auto rounded-xl border border-slate-800">
              <table className="w-full text-left font-mono text-xs">
                <thead className="bg-slate-900/90 text-slate-400 border-b border-slate-800">
                  <tr>
                    <th className="py-2 px-3">Sector (ETF)</th>
                    <th className="py-2 px-3"><MetricTip term="CAPEX+R&D/ASSETS">(Capex+R&amp;D)/Ast</MetricTip></th>
                    <th className="py-2 px-3"><MetricTip term="D&A/ASSETS">D&amp;A/Ast</MetricTip></th>
                    <th className="py-2 px-3"><MetricTip term="MARGINAL ROIC">Marg. ROIC</MetricTip></th>
                    <th className="py-2 px-3"><MetricTip term="CAPITAL SCARCITY">Scarcity</MetricTip></th>
                    <th className="py-2 px-3"><MetricTip term="CROWDING SCORE">Crowding</MetricTip></th>
                    <th className="py-2 px-3">VP Setup</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70 bg-slate-950/60">
                  {sectors.map((r: any) => (
                    <tr key={r.etf} className={r.sweet_spot ? "bg-emerald-950/20" : "hover:bg-slate-900/50"}>
                      <td className="py-2 px-3">
                        <span className="font-bold text-white">{r.sector}</span>{" "}
                        <span className="text-cyan-400">(${r.etf})</span>
                      </td>
                      <td className="py-2 px-3 text-slate-300">{r.capex_rd_to_assets_pct}%</td>
                      <td className="py-2 px-3 text-slate-400">{r.da_to_assets_pct}%</td>
                      <td className={`py-2 px-3 ${r.marginal_roic_pct >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                        {fmtSigned(r.marginal_roic_pct, 1, "%")}
                      </td>
                      <td className="py-2 px-3 font-bold text-cyan-300">{r.capital_scarcity_score}</td>
                      <td className="py-2 px-3">
                        <span
                          className={`px-1.5 py-0.5 rounded text-[10px] font-bold ${
                            r.crowding_score > 80
                              ? "bg-rose-950 text-rose-300 border border-rose-700"
                              : r.crowding_score >= 30
                                ? "bg-emerald-950 text-emerald-300 border border-emerald-700"
                                : "bg-amber-950 text-amber-300 border border-amber-700"
                          }`}
                        >
                          {r.crowding_score}
                        </span>
                      </td>
                      <td className="py-2 px-3 text-[11px]">
                        {r.sweet_spot ? (
                          <span className="text-emerald-400 font-bold">SWEET SPOT</span>
                        ) : (
                          <span className="text-slate-400">{r.capital_cycle_regime.replace("_", " ")}</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </section>
      )}

      {/* 6. 5-TIER DB PERSISTENCE TELEMETRY FOOTER */}
      {data && (
        <section className="p-3.5 rounded-xl bg-slate-950/70 border border-slate-800/80 font-mono text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-slate-400">
              <Database className="h-3.5 w-3.5 text-cyan-400" />
              <span>5-Tier Postgres Cache Architecture (Immutable 2000–2025 SPY Archive, Seasonal SEC EDGAR 14–30d, BIS/OECD 7–14d, FRED Tiered)</span>
            </div>
            <button
              type="button"
              onClick={() => setShowDbTiers((v) => !v)}
              className="text-cyan-400 hover:text-cyan-300 flex items-center gap-1"
            >
              <span>{showDbTiers ? "Hide" : "Show"} Tier Telemetry</span>
              {showDbTiers ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
            </button>
          </div>
          {showDbTiers && (
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-2 pt-3 mt-2 border-t border-slate-800/70">
              {Object.entries(dbTiers).map(([k, v]) => (
                <div key={k} className="p-2 rounded bg-slate-900/70 border border-slate-800">
                  <div className="text-[10px] text-slate-500 uppercase">{k}</div>
                  <div className="text-cyan-300 font-semibold mt-0.5">{String(v)}</div>
                </div>
              ))}
            </div>
          )}
        </section>
      )}
    </div>
  );
}
