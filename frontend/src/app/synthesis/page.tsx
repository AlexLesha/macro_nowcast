"use client";

import React, { useState, useEffect } from "react";
import Link from "next/link";
import {
  Scale,
  CheckCircle2,
  AlertTriangle,
  ExternalLink,
  RefreshCw,
  TrendingUp,
  Activity,
  Layers,
  Sparkles,
  Radar,
} from "lucide-react";
import { getApiUrl } from "@/lib/api";
import { MetricTip } from "@/components/FinancialTooltip";
import { GlobalMacroRibbon } from "@/components/GlobalMacroRibbon";
import { SectionVerdictAdvisor } from "@/components/SectionVerdictAdvisor";

export default function FrameworkSynthesisPage() {
  const [data, setData] = useState<any>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [fetchError, setFetchError] = useState<string | null>(null);
  const [lastUpdated, setLastUpdated] = useState<string>("");
  const [vpData, setVpData] = useState<any>(null);

  const fetchSynthesisData = async (force: boolean = false) => {
    setIsLoading(true);
    setFetchError(null);
    try {
      const [res, vpRes] = await Promise.allSettled([
        fetch(getApiUrl(`/api/v1/synthesis/dashboard${force ? "?force=true" : ""}`), { cache: "no-store" }),
        fetch(getApiUrl("/api/v1/vp-radar/snapshot"), { cache: "no-store" }),
      ]);
      if (res.status === "fulfilled" && res.value.ok) {
        const json = await res.value.json();
        setData(json);
        setLastUpdated(new Date().toLocaleTimeString());
      } else {
        setFetchError(`Synthesis API unavailable (${res.status === "fulfilled" ? `HTTP ${res.value.status}` : "Network error"}).`);
      }
      if (vpRes.status === "fulfilled" && vpRes.value.ok) {
        const vpJson = await vpRes.value.json();
        if (vpJson?.macro_risk) setVpData(vpJson);
      }
    } catch (err: any) {
      setFetchError(err?.message || "Failed to load framework synthesis telemetry.");
    } finally {
      setIsLoading(false);
    }
  };

  useEffect(() => {
    fetchSynthesisData(false);

    // Listen to top navigation "Refresh Data" button
    const handleGlobalRefresh = () => fetchSynthesisData(false);
    window.addEventListener("macro-nowcast-global-refresh", handleGlobalRefresh);
    return () => window.removeEventListener("macro-nowcast-global-refresh", handleGlobalRefresh);
  }, []);

  const frameworks = Array.isArray(data?.frameworks) ? data.frameworks : [];
  const contradictions = Array.isArray(data?.contradictions) ? data.contradictions : [];

  return (
    <div className="space-y-8 animate-in fade-in duration-300">
      <GlobalMacroRibbon />

      {fetchError && (
        <div className="p-4 rounded-xl bg-rose-950/60 border border-rose-500/50 text-xs font-mono text-rose-200 flex items-center justify-between">
          <span>CACHE_EMPTY / ERROR: {fetchError} (No fabricated frameworks displayed.)</span>
          <button onClick={() => fetchSynthesisData(false)} className="px-3 py-1 rounded bg-rose-900 border border-rose-500/50 text-white font-bold cursor-pointer">
            Retry
          </button>
        </div>
      )}
      {/* Title Header */}
      <div className="border-b border-slate-800/80 pb-5 flex flex-col md:flex-row md:items-end justify-between gap-4">
        <div>
          <div className="flex items-center gap-2 text-cyan-400 text-xs font-mono uppercase tracking-wider font-semibold mb-1">
            <Scale className="h-4 w-4" />
            <span>FRAMEWORK SYNTHESIS MATRIX • LIVE QUANT ENGINE</span>
          </div>
          <h1 className="text-base font-bold font-mono tracking-tight text-slate-100">
            Cross-Institutional Consensus &amp; Contradiction Resolution
          </h1>
          <p className="text-xs text-slate-400 font-mono mt-1 max-w-3xl">
            Harmonizing institutional methodologies across <MetricTip term="FCTI">Prometheus Macro</MetricTip>, <MetricTip term="VAMS">Hedgeye</MetricTip>, <MetricTip term="CACRI">42 Macro</MetricTip>, and 3Fourteen Research into a unified quantitative alpha signal.
          </p>
        </div>

        <div className="flex items-center gap-2 font-mono text-xs text-slate-400 self-start md:self-auto">
          <span className="px-2.5 py-1 rounded bg-slate-900 border border-slate-800 text-slate-300">
            Status: <strong className="text-cyan-300">{data?.live_stream_label || "Live Telemetry"}</strong>
          </span>
          {lastUpdated && (
            <span className="px-2.5 py-1 rounded bg-slate-900 border border-slate-800 text-slate-400">
              Synced: {lastUpdated}
            </span>
          )}
          <button
            onClick={() => {
              fetchSynthesisData(true);
            }}
            disabled={isLoading}
            className="p-1.5 rounded bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-200 transition"
            title="Refresh synthesis telemetry"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${isLoading ? "animate-spin" : ""}`} />
          </button>
        </div>
      </div>

      {/* VP MACRO RISK CROSS-CHECK CARD */}
      {vpData?.macro_risk && (() => {
        const vpScore = Number(vpData.macro_risk.score ?? 50);
        const vpRegime = String(vpData.macro_risk.regime || "NEUTRAL");
        const activeRegimeStr = String(
          frameworks.find((f: any) => f.id === "dd")?.statedRegime ||
          frameworks[0]?.statedRegime ||
          "MACRO"
        ).toUpperCase();
        const isBullFramework = activeRegimeStr.includes("GOLDILOCKS") || activeRegimeStr.includes("REFLATION") || activeRegimeStr.includes("QUAD 1") || activeRegimeStr.includes("QUAD 2");
        const isBearFramework = activeRegimeStr.includes("DEFLATION") || activeRegimeStr.includes("INFLATION") || activeRegimeStr.includes("STAGFLATION") || activeRegimeStr.includes("QUAD 3") || activeRegimeStr.includes("QUAD 4");
        const diverged = (isBullFramework && vpScore < 60) || (isBearFramework && vpScore >= 60);
        return (
          <div className="p-4 rounded-2xl bg-[#0c121e] border border-cyan-800/50 flex flex-col md:flex-row md:items-center justify-between gap-3 font-mono text-xs shadow-lg">
            <div className="space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <Radar className="h-4 w-4 text-cyan-400" />
                <span className="text-cyan-400 font-bold uppercase">VP Macro Risk Cross-Check:</span>
                <span className="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-white font-bold">
                  {vpScore.toFixed(1)} / 100 ({vpRegime.replace("_", " ")})
                </span>
                <span className={`px-2 py-0.5 rounded border font-bold ${diverged ? "bg-amber-950/70 border-amber-700 text-amber-300" : "bg-emerald-950/70 border-emerald-700 text-emerald-300"}`}>
                  {diverged ? "DIVERGENCE DETECTED" : "CROSS-FRAMEWORK ALIGNED"}
                </span>
              </div>
              <p className="text-slate-400">
                42Macro / Hedgeye shows <strong className="text-slate-200">{activeRegimeStr}</strong> • VP Macro Risk sits at <strong className="text-cyan-300">{vpScore.toFixed(1)}</strong>{" "}
                (Growth LEI Diffusion: {vpData.lei_diffusion?.growth_diffusion_pct}% • BCFI Easing: {vpData.liquidity?.bcfi?.bcfi_easing_pct}%
                {vpData.breadth_squeeze?.narrow_breadth_warning ? " • Narrow Breadth Warning Active" : ""}).
              </p>
            </div>
            <Link
              href="/vp-radar"
              className="shrink-0 px-3 py-1.5 rounded-lg bg-cyan-950/80 border border-cyan-700 text-cyan-300 hover:border-cyan-500 transition font-semibold"
            >
              Open VP Radar &rarr;
            </Link>
          </div>
        );
      })()}

      {/* 4-COLUMN COMPARISON MATRIX */}
      {isLoading && !data ? (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
          {[1, 2, 3, 4].map((i) => (
            <div
              key={i}
              className="rounded-2xl bg-[#0c121e] border border-slate-800/80 p-5 space-y-4 shadow-xl animate-pulse"
            >
              <div className="flex items-center gap-2.5 border-b border-slate-800/80 pb-3">
                <div className="h-8 w-8 rounded-lg bg-slate-800" />
                <div className="space-y-1.5 flex-1">
                  <div className="h-3.5 bg-slate-800 rounded w-2/3" />
                  <div className="h-2.5 bg-slate-800/60 rounded w-1/3" />
                </div>
              </div>
              <div className="space-y-3">
                <div className="h-10 bg-slate-800/50 rounded-lg" />
                <div className="h-14 bg-slate-800/30 rounded-lg" />
                <div className="h-14 bg-slate-800/30 rounded-lg" />
                <div className="h-14 bg-slate-800/30 rounded-lg" />
              </div>
            </div>
          ))}
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
          {frameworks.map((fw: any) => {
          const cleanUrl = (fw.url || "")
            .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
            .replace(/[\[\]]/g, "")
            .trim();

          return (
            <div
              key={fw.id}
              className="rounded-2xl bg-[#0c121e] border border-slate-800 hover:border-slate-700 transition p-5 flex flex-col justify-between space-y-4 shadow-xl relative overflow-hidden"
            >
              <div className="space-y-3">
                {/* Strategist Profile */}
                <div className="flex items-center justify-between border-b border-slate-800/80 pb-3">
                  <div className="flex items-center gap-2.5">
                    <div
                      className={`h-8 w-8 rounded-lg bg-gradient-to-tr ${fw.avatarGradient || "from-cyan-600 to-blue-700"} flex items-center justify-center font-mono font-bold text-white text-xs border border-white/20`}
                    >
                      {fw.author.split(" ").map((n: string) => n[0]).join("")}
                    </div>
                    <div>
                      <h2 className="text-sm font-bold font-mono text-slate-100">{fw.author}</h2>
                      <p className="text-xs font-mono text-slate-400">{fw.firm}</p>
                    </div>
                  </div>
                  {cleanUrl && (
                    <a
                      href={cleanUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="text-slate-500 hover:text-cyan-400 transition"
                      title="Source website"
                    >
                      <ExternalLink className="h-3.5 w-3.5" />
                    </a>
                  )}
                </div>

                {/* Dynamic Stated Regime Strip */}
                <div className="px-2.5 py-1.5 rounded-lg bg-slate-950/70 border border-slate-800 font-mono text-xs flex justify-between items-center">
                  <span className="text-slate-400">Regime:</span>
                  <span className="font-bold text-cyan-300 truncate max-w-[170px]" title={fw.statedRegime}>
                    {fw.statedRegime}
                  </span>
                </div>

                {/* Call Rows */}
                <div className="space-y-2.5 text-xs font-mono">
                  {/* Growth */}
                  <div className="p-2 rounded bg-slate-900/60 border border-slate-800/60 space-y-0.5">
                    <span className="text-xs uppercase text-cyan-400 font-bold block">Growth Call</span>
                    <div className="font-semibold text-slate-200">{fw.growthCall}</div>
                    <p className="text-xs text-slate-400 leading-tight">{fw.growthDetail}</p>
                  </div>

                  {/* Inflation */}
                  <div className="p-2 rounded bg-slate-900/60 border border-slate-800/60 space-y-0.5">
                    <span className="text-xs uppercase text-amber-400 font-bold block">Inflation Call</span>
                    <div className="font-semibold text-slate-200">{fw.inflationCall}</div>
                    <p className="text-xs text-slate-400 leading-tight">{fw.inflationDetail}</p>
                  </div>

                  {/* Liquidity */}
                  <div className="p-2 rounded bg-slate-900/60 border border-slate-800/60 space-y-0.5">
                    <span className="text-xs uppercase text-emerald-400 font-bold block">Liquidity View</span>
                    <div className="font-semibold text-slate-200">{fw.liquidityView}</div>
                    <p className="text-xs text-slate-400 leading-tight">{fw.liquidityDetail}</p>
                  </div>

                  {/* Bond Stance */}
                  {fw.bondStance && (
                    <div className="p-2 rounded bg-slate-900/60 border border-slate-800/60 space-y-0.5">
                      <span className="text-xs uppercase text-purple-400 font-bold block">Bond Stance</span>
                      <div className="font-semibold text-slate-200">{fw.bondStance}</div>
                      {fw.bondDetail && (
                        <p className="text-xs text-slate-400 leading-tight">{fw.bondDetail}</p>
                      )}
                    </div>
                  )}

                  {/* Live Prometheus Systematic Telemetry Pill Strip */}
                  {fw.id === "am" && data?.prometheus_signals && (
                    <div className="p-2 rounded bg-amber-950/20 border border-amber-800/50 space-y-1 text-[11px]">
                      <div className="flex items-center justify-between">
                        <span className="text-amber-400 font-bold uppercase">Live FCTI &amp; Risk Budget</span>
                        <span
                          className={`font-bold ${
                            data.prometheus_signals.liquidity_state === "TIGHTENING"
                              ? "text-rose-400"
                              : data.prometheus_signals.liquidity_state === "EASING"
                                ? "text-emerald-400"
                                : "text-cyan-300"
                          }`}
                        >
                          {Number(data.prometheus_signals.fcti_z ?? 0) >= 0 ? "+" : ""}
                          {Number(data.prometheus_signals.fcti_z ?? 0).toFixed(2)}σ ({data.prometheus_signals.liquidity_state})
                        </span>
                      </div>
                      <div className="flex items-center justify-between text-slate-300">
                        <span>Net β: <strong>{Number(data.prometheus_signals.net_equity_beta ?? 0).toFixed(2)}</strong></span>
                        <span>SHY Buffer: <strong>{Number(data.prometheus_signals.cash_buffer_pct ?? 0).toFixed(1)}%</strong></span>
                        <span className={data.prometheus_signals.derisk_triggered ? "text-rose-400 font-bold" : "text-emerald-400 font-semibold"}>
                          {data.prometheus_signals.derisk_triggered ? "DE-RISK ACTIVE" : "NORMAL"}
                        </span>
                      </div>
                    </div>
                  )}

                  {/* Bullish & Bearish Ticker Clusters */}
                  <div className="p-2 rounded bg-slate-900/40 border border-slate-800/40 space-y-1 text-xs">
                    <div className="flex items-center gap-1">
                      <span className="text-emerald-400 font-bold">Bullish:</span>
                      <span className="text-slate-300 truncate">{fw.bullishTickers?.join(" ")}</span>
                    </div>
                    <div className="flex items-center gap-1">
                      <span className="text-rose-400 font-bold">Bearish:</span>
                      <span className="text-slate-300 truncate">{fw.bearishTickers?.join(" ")}</span>
                    </div>
                  </div>

                  {/* Strategist Stance Quote */}
                  <blockquote className="text-xs text-slate-400 italic bg-slate-950/40 p-2 rounded border-l-2 border-slate-700">
                    “{fw.quote}”
                  </blockquote>
                </div>
              </div>

              <div className="pt-2 border-t border-slate-800/60 flex items-center justify-between gap-2">
                <span className={`text-xs font-mono px-2 py-0.5 rounded border ${fw.badgeColor || "border-cyan-500/50 text-cyan-400 bg-cyan-950/40"}`}>
                  {fw.badgeLabel || "SYNTHESIZED IN ALPHA ENGINE"}
                </span>
                {fw.lastScraped && (
                  <span className="text-xs font-mono text-slate-500">
                    {fw.lastScraped}
                  </span>
                )}
              </div>
            </div>
          );
        })}
      </div>
      )}

      {/* CONSENSUS VS. CONTRADICTION RESOLUTION ENGINE */}
      <div className="space-y-4">
        <div className="flex items-center gap-2 border-b border-slate-800/80 pb-2">
          <AlertTriangle className="h-5 w-5 text-amber-400" />
          <h2 className="text-base font-mono font-bold text-slate-100">
            CONSENSUS VS. CONTRADICTION RESOLUTION CARDS
          </h2>
        </div>

        <div className="space-y-4">
          {contradictions.map((c: any) => (
            <div
              key={c.id}
              className="p-5 rounded-2xl bg-[#0c121e] border border-slate-800 hover:border-cyan-500/30 transition shadow-xl space-y-3"
            >
              <div className="flex flex-col sm:flex-row items-start sm:items-center justify-between gap-2 border-b border-slate-800/80 pb-3">
                <h3 className="text-sm font-bold font-mono text-cyan-300">{c.title}</h3>
                <span className={`text-xs font-mono px-2 py-0.5 rounded border font-semibold ${c.statusColor || "text-emerald-400 bg-emerald-950/60 border-emerald-800"}`}>
                  {c.status}
                </span>
              </div>

              {/* The Disagreement */}
              <div className="space-y-1">
                <span className="text-xs font-mono uppercase text-slate-400 font-semibold flex items-center gap-1">
                  <AlertTriangle className="h-3.5 w-3.5 text-amber-400" />
                  The Cross-Framework Friction:
                </span>
                <p className="text-xs text-slate-300 font-mono leading-relaxed pl-5">{c.dispute}</p>
              </div>

              {/* Unified Resolution */}
              <div className="p-3.5 rounded-xl bg-gradient-to-r from-cyan-950/40 via-slate-900/60 to-indigo-950/40 border border-cyan-500/30 space-y-1">
                <span className="text-xs font-mono uppercase text-cyan-400 font-bold flex items-center gap-1">
                  <CheckCircle2 className="h-3.5 w-3.5 text-cyan-400" />
                  Quantitative Synthesis Engine Execution:
                </span>
                <p className="text-xs text-slate-200 font-mono leading-relaxed">{c.unifiedResolution}</p>
              </div>
            </div>
          ))}
        </div>
      </div>

      <SectionVerdictAdvisor
        sectionTitle="Cross-Framework Synthesis Advisory"
        whatItMeans="Reconciles Horizon, Duration, and Liquidity disagreements across Hedgeye, 42 Macro, Prometheus, and 3Fourteen against live Variant Perception LEI/BCFI diffusion and Circuit Breaker state."
        ifItChanges="When multiple strategists align behind tightening liquidity or Risk-Off while VAMS/GEX deteriorate, reduce equity beta and raise $SGOV/$USFR T-Bill collateral immediately."
        verdict={
          data?.what_changed_summary_markdown ||
          (frameworks.length > 0
            ? `Active consensus synthesizes ${frameworks.length} live strategist models (${vpData?.macro_risk?.regime || "NEUTRAL"} VP regime). Size positions strictly under Clock A Circuit Breaker & 1.0% NAV per-trade risk caps.`
            : "Awaiting live synthesis database cache.")
        }
        lookNext={[
          "Monitor Cross-Framework Contradiction cards above whenever bond duration ($TLT) vs. short-term VAMS equity trend disagree.",
          "Check FCTI Liquidity State & VP Capital Cycle Scarcity on /liquidity-allocation and /vp-radar before deploying 6–12M equity exposure.",
          "Verify Clock A Circuit Breaker (SOFR-IORB, WRESBAL/GDP, HY OAS) in the top Global Macro Ribbon.",
        ]}
      />
    </div>
  );
}
