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

const DEFAULT_FRAMEWORKS = [
  {
    id: "km",
    author: "Keith McCullough",
    firm: "Hedgeye Risk Management",
    badgeColor: "border-cyan-500/50 text-cyan-400 bg-cyan-950/40",
    avatarGradient: "from-cyan-600 to-blue-700",
    statedRegime: "Synchronizing Hedgeye Quads...",
    growthCall: "Tracking Real GDP and Growth Momentum (RoC)...",
    growthDetail: "Sequential second derivative and multi-quarter base effects...",
    inflationCall: "Tracking Headline CPI and Core PCE Nowcasts...",
    inflationDetail: "Persistent services momentum vs disinflation comps...",
    liquidityView: "Monitoring Fed Net Liquidity...",
    liquidityDetail: "TGA balance, RRP drainage, and TBAC debt issuance skew...",
    bondStance: "Trend Duration Assessment",
    bondDetail: "Evaluating 10Y Treasury yield against risk range pivot...",
    bullishTickers: ["$GLD", "$USFR", "$SPLV"],
    bearishTickers: ["$TLT", "$HYG", "$IWM"],
    quote: "Signal to Quad: Respect the machine's 0DTE flows. Systematic risk management through quantitative factor tilts.",
    badgeLabel: "LIVE QUANT TELEMETRY",
    url: "https://app.hedgeye.com",
  },
  {
    id: "dd",
    author: "Darius Dale",
    firm: "42 Macro",
    badgeColor: "border-emerald-500/50 text-emerald-400 bg-emerald-950/40",
    avatarGradient: "from-emerald-600 to-teal-700",
    statedRegime: "Synchronizing 42 Macro GRID...",
    growthCall: "42-Market Grid evaluating cross-asset confirming sums...",
    growthDetail: "CACRI risk composite and market-implied risk regime probabilities...",
    inflationCall: "Real Yield Dominance (94% Rule)",
    inflationDetail: "10Y TIPS real yields and breakeven inflation pricing asset multiples...",
    liquidityView: "US Debt-to-Liquidity Monitoring",
    liquidityDetail: "Fiscal dominance, domestic liquidity, and global central bank M2...",
    bondStance: "Systematic Duration Positioning",
    bondDetail: "Accord 2.0 Gauge and Treasury volatility cosigner...",
    bullishTickers: ["$USFR", "$GLDM", "$SPLV"],
    bearishTickers: ["$TLT", "$HYG", "$SPY"],
    quote: "Paradigm C means fiscal dominance: US public debt is 114% of domestic liquidity. Systematic capital allocation.",
    badgeLabel: "LIVE QUANT TELEMETRY",
    url: "https://www.42macro.com",
  },
  {
    id: "am",
    author: "Aahan Menon",
    firm: "Prometheus Macro",
    badgeColor: "border-amber-500/50 text-amber-400 bg-amber-950/40",
    avatarGradient: "from-amber-600 to-orange-700",
    statedRegime: "Synchronizing Prometheus Nowcasts...",
    growthCall: "Kalecki-Levy Corporate Profit Impulse Assessment...",
    growthDetail: "Household dissaving buffers private consumption and corporate cash generation...",
    inflationCall: "Demand vs Supply Inflation Decomposition...",
    inflationDetail: "Core Sticky Services persistent demand pressure...",
    liquidityView: "Global Central Bank Balance Sheets",
    liquidityDetail: "Global liquidity transmission and policy rate expectations...",
    bondStance: "Neutral / Selective TIPS ($TIP)",
    bondDetail: "Mahalanobis distance scoring on positive real yield spread...",
    bullishTickers: ["$SPY", "$PDBC", "$TIP", "$GLD"],
    bearishTickers: ["$IEF", "$TLT"],
    quote: "Narrative follows data: Household wealth effect is generating profit flows that offset higher policy rates.",
    badgeLabel: "SYNTHESIZED IN ALPHA ENGINE",
    url: "https://www.prometheus-macro.com",
  },
  {
    id: "wp",
    author: "Warren Pies",
    firm: "3Fourteen Research",
    badgeColor: "border-indigo-500/50 text-indigo-400 bg-indigo-950/40",
    avatarGradient: "from-indigo-600 to-purple-700",
    statedRegime: "Synchronizing Debasement & FCTE...",
    growthCall: "Housing Recession Alert (Residential Construction Payrolls)...",
    growthDetail: "Construction payrolls drawdown evaluated against -5.0% recession alert threshold...",
    inflationCall: "3-Vector Inflation Model (Crude, Rent, Wages)...",
    inflationDetail: "Shelter rent decay curve and supercore wage stabilization...",
    liquidityView: "MOVE Index vs VIX Volatility Co-Signer",
    liquidityDetail: "Bond volatility settling before small-cap equity breadth accelerates...",
    bondStance: "10Y Fair Value Model Assessment",
    bondDetail: "Actual 10Y yield evaluated against structural fair value model...",
    bullishTickers: ["$NVDA", "$TPL", "$CBOE", "$LMT"],
    bearishTickers: ["$TLT", "$XLRE"],
    quote: "Manage risk with technicals, build conviction with fundamentals. Debasement mindset favors hard assets.",
    badgeLabel: "LIVE FCTE TELEMETRY",
    url: "https://3fourteensmi.com",
  },
];

const DEFAULT_CONTRADICTIONS = [
  {
    id: "contradiction-1",
    title: "Contradiction 1: Secular Bond Bear vs. Cyclical Duration Hedge",
    dispute:
      "Cross-model tension: Structural debt supply and fiscal dominance favor duration underweight ($TLT), while fair value models and cyclical deceleration signal potential duration relief.",
    unifiedResolution:
      "Unified Barbell: Underweight long-duration nominal Treasuries ($TLT) to avoid auction supply indigestion and Accord watch, while overweighting floating-rate cash ($USFR) and real TIPS ($TIP) to collect positive real yield without duration volatility.",
    status: "RESOLVED & SYSTEMATIZED",
    statusColor: "text-emerald-400 bg-emerald-950/60 border-emerald-800",
  },
  {
    id: "contradiction-2",
    title: "Contradiction 2: Base-Effect Forward Quads vs. High-Frequency VAMS Momentum",
    dispute:
      "Leading indicator tension: Multi-quarter base effects project forward macro shifts, while daily trend signals and dealer gamma track prevailing momentum.",
    unifiedResolution:
      "Horizon Separation: Use forward Base-Effect projections to cap multi-quarter equity leverage, while allowing daily VAMS and 0DTE dealer GEX to trade bullish momentum until a confirmed trend breakdown occurs.",
    status: "RESOLVED & SYSTEMATIZED",
    statusColor: "text-emerald-400 bg-emerald-950/60 border-emerald-800",
  },
  {
    id: "contradiction-3",
    title: "Contradiction 3: Sticky Services Inflation vs. Supply Disinflation Vectors",
    dispute:
      "Inflation vector tension: Persistent demand-driven sticky services inflation contrasts with shelter rent decay and commodity normalization.",
    unifiedResolution:
      "Cash Flow Quality Barbell: Allocate to high-pricing-power compounders with >15% FCF margins paired with physical commodity debasement hedges ($GLD, $CPER).",
    status: "RESOLVED & SYSTEMATIZED",
    statusColor: "text-emerald-400 bg-emerald-950/60 border-emerald-800",
  },
];

export default function FrameworkSynthesisPage() {
  const [data, setData] = useState<any>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [lastUpdated, setLastUpdated] = useState<string>("");
  const [vpData, setVpData] = useState<any>(null);

  const fetchSynthesisData = async (force: boolean = false) => {
    setIsLoading(true);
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
        console.warn("Synthesis endpoint returned non-200. Retaining current view.");
      }
      if (vpRes.status === "fulfilled" && vpRes.value.ok) {
        const vpJson = await vpRes.value.json();
        if (vpJson?.macro_risk) setVpData(vpJson);
      }
    } catch (err) {
      console.warn("Synthesis live fetch error:", err);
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

  const frameworks = data?.frameworks && data.frameworks.length > 0 ? data.frameworks : DEFAULT_FRAMEWORKS;
  const contradictions = data?.contradictions && data.contradictions.length > 0 ? data.contradictions : DEFAULT_CONTRADICTIONS;

  return (
    <div className="space-y-8 animate-in fade-in duration-300">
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
            Harmonizing institutional methodologies across Prometheus Macro, Hedgeye, 42 Macro, and 3Fourteen Research into a unified quantitative alpha signal.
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
    </div>
  );
}
