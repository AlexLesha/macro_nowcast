"use client";

import React, { useEffect, useMemo, useState, Suspense } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import {
  Activity,
  AlertTriangle,
  Compass,
  ExternalLink,
  Filter,
  GitBranch,
  Layers,
  Link2,
  Radar,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  TrendingUp,
} from "lucide-react";
import { getApiUrl } from "@/lib/api";
import { MetricTip } from "@/components/FinancialTooltip";

type SectionTab =
  | "short_horizon"
  | "long_horizon"
  | "spinoff_watchlist"
  | "supply_chain_bottlenecks";

const TAB_LABELS: Record<SectionTab, string> = {
  short_horizon: "Short Horizon (1–3M)",
  long_horizon: "Long Horizon (6–12M)",
  spinoff_watchlist: "Spin-Off Watchlist (Alarms)",
  supply_chain_bottlenecks: "Supply-Chain Bottlenecks",
};

function extractFirstTicker(displayTicker: string): string {
  if (!displayTicker) return "SPY";
  const first = displayTicker.split(/[\s\/\+,]+/)[0].trim().replace("$", "");
  return first || "SPY";
}

function TradeIdeas2Content() {
  const searchParams = useSearchParams();
  const [activeTab, setActiveTab] = useState<SectionTab>("short_horizon");
  const [data, setData] = useState<any>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [tierFilter, setTierFilter] = useState<string>("ALL");
  const [assetFilter, setAssetFilter] = useState<string>("ALL");
  const [algoFilter, setAlgoFilter] = useState<string>("ALL");

  useEffect(() => {
    const t = searchParams.get("tab") as SectionTab | null;
    if (
      t === "short_horizon" ||
      t === "long_horizon" ||
      t === "spinoff_watchlist" ||
      t === "supply_chain_bottlenecks"
    ) {
      setActiveTab(t);
    }
  }, [searchParams]);

  const fetchDiscovery = async (force = false, silent = false) => {
    if (!silent) {
      setLoading(true);
    }
    try {
      const res = await fetch(getApiUrl(`/api/v1/trade-ideas-2?force=${force}`), {
        cache: "no-store",
      });
      if (!res.ok) {
        let detail = "";
        try {
          const errText = await res.text();
          if (errText) {
            try {
              const parsed = JSON.parse(errText);
              detail = parsed?.detail || parsed?.message || errText;
            } catch {
              detail = errText;
            }
          }
        } catch {
          // Ignore body parse errors
        }
        throw new Error(
          `HTTP ${res.status}${res.statusText ? ` ${res.statusText}` : ""}${detail ? ` — ${detail}` : ""}`
        );
      }
      const json = await res.json();
      setData(json);
      if (json?.status === "error" || (json?.last_build_error && json?.status !== "ok")) {
        setError(String(json?.last_build_error || json?.message || "Trade Ideas 2 engine reported an error."));
      } else {
        setError(null);
      }
    } catch (err: any) {
      const msg = err?.message ? String(err.message) : "Network error fetching Trade Ideas 2 API.";
      setError(msg);
    } finally {
      if (!silent) {
        setLoading(false);
      }
    }
  };

  useEffect(() => {
    fetchDiscovery(false);
    const handleGlobalRefresh = () => {
      // Global Refresh updated DB caches; reload cached master payload cleanly
      fetchDiscovery(false);
    };
    window.addEventListener("macro-nowcast-global-refresh", handleGlobalRefresh);
    return () => window.removeEventListener("macro-nowcast-global-refresh", handleGlobalRefresh);
  }, []);

  const isBuilding = Boolean(data?.status === "building" || data?.refreshing);

  useEffect(() => {
    if (!isBuilding) return;
    const timer = setInterval(() => {
      fetchDiscovery(false, true);
    }, 5000);
    return () => clearInterval(timer);
  }, [isBuilding]);

  const macroContext = data?.macro_context || null;

  const diagnosticFailures = useMemo(() => {
    const entries: Array<{ name: string; error: string }> = [];
    const diag = data?.scanner_diagnostics;
    if (!diag || typeof diag !== "object") return entries;
    for (const groupKey of ["feeds", "scanners"] as const) {
      const group = diag[groupKey];
      if (!group || typeof group !== "object") continue;
      for (const [k, v] of Object.entries<any>(group)) {
        if (v && typeof v === "object" && (v.status === "error" || v.error)) {
          entries.push({ name: k, error: String(v.error || "Unknown feed error") });
        }
      }
    }
    return entries;
  }, [data?.scanner_diagnostics]);

  const activeRawList: any[] = useMemo(() => {
    if (!data?.scanners) return [];
    if (activeTab === "short_horizon") return data.scanners.short_horizon?.all || [];
    if (activeTab === "long_horizon") return data.scanners.long_horizon?.all || [];
    if (activeTab === "spinoff_watchlist") return data.scanners.spinoff_watchlist || [];
    return data.supply_chain_bottlenecks?.candidate_suppliers || [];
  }, [data, activeTab]);

  const distinctAssets = useMemo(() => {
    const s = new Set<string>();
    activeRawList.forEach((x) => {
      if (x.asset_class) s.add(x.asset_class);
    });
    return Array.from(s);
  }, [activeRawList]);

  const distinctAlgos = useMemo(() => {
    const s = new Set<string>();
    activeRawList.forEach((x) => {
      if (x.algorithm) s.add(x.algorithm);
    });
    return Array.from(s);
  }, [activeRawList]);

  const filteredList = useMemo(() => {
    return activeRawList.filter((idea) => {
      if (tierFilter === "TIER1" && Number(idea.outlier_score ?? 0) < 70) return false;
      if (tierFilter === "TIER2" && (Number(idea.outlier_score ?? 0) < 50 || Number(idea.outlier_score ?? 0) >= 70))
        return false;
      if (assetFilter !== "ALL" && idea.asset_class !== assetFilter) return false;
      if (algoFilter !== "ALL" && idea.algorithm !== algoFilter) return false;
      return true;
    });
  }, [activeRawList, tierFilter, assetFilter, algoFilter]);

  const renderAlarmBadge = (alarm?: string | null) => {
    if (!alarm) return null;
    if (alarm === "GREEN_FLASHING") {
      return (
        <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-emerald-500/20 border border-emerald-400 text-emerald-300 text-[10px] font-mono font-bold animate-pulse">
          <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
          GREEN FLASHING ALARM
        </span>
      );
    }
    if (alarm === "WATCH") {
      return (
        <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-slate-800 border border-slate-600 text-slate-300 text-[10px] font-mono font-semibold">
          <span className="h-1.5 w-1.5 rounded-full bg-cyan-400" />
          PRE-SPLIT WATCH
        </span>
      );
    }
    return (
      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-amber-500/20 border border-amber-400 text-amber-300 text-[10px] font-mono font-bold animate-pulse">
        <span className="h-1.5 w-1.5 rounded-full bg-amber-400" />
        AMBER PULSE ALARM
      </span>
    );
  };

  const renderScorecard = (idea: any) => {
    const firstTk = extractFirstTicker(idea.ticker);
    const isShort = Boolean(idea.is_short);
    const isTier1 = Number(idea.outlier_score ?? 0) >= 70;
    const borderClass = isShort
      ? "border-rose-500/35 hover:border-rose-400/70"
      : isTier1
        ? "border-emerald-500/35 hover:border-emerald-400/70"
        : "border-blue-500/30 hover:border-blue-400/60";

    const tags: string[] = idea.metric_tags || ["RVOL", "ML4T"];

    return (
      <div
        key={`${idea.algorithm}-${idea.ticker}`}
        className={`rounded-xl border ${borderClass} bg-slate-900/75 p-4 space-y-3 flex flex-col justify-between transition shadow-md`}
      >
        <div className="space-y-2.5">
          {/* Header: Ticker, Name, Asset/Algo Tag, Confluence Score & Alarm */}
          <div className="flex items-start justify-between gap-2">
            <div>
              <div className="flex flex-wrap items-center gap-1.5">
                <Link
                  href={`/stock-analysis?ticker=${firstTk}`}
                  className="text-base font-bold text-white hover:text-cyan-400 transition font-mono flex items-center gap-1"
                >
                  <span>{idea.ticker}</span>
                  <ExternalLink className="w-3.5 h-3.5 text-slate-500 hover:text-cyan-400" />
                </Link>
                <span
                  className={`text-xs px-2 py-0.5 rounded font-mono font-bold border ${isShort
                    ? "bg-rose-500/20 text-rose-300 border-rose-500/40"
                    : isTier1
                      ? "bg-emerald-500/20 text-emerald-300 border-emerald-500/40"
                      : "bg-cyan-500/20 text-cyan-300 border-cyan-500/40"
                    }`}
                >
                  {idea.outlier_score} &bull; {idea.conviction_tier || (isTier1 ? "T1" : "T2")}
                </span>
                {renderAlarmBadge(idea.flashing_alarm)}
              </div>
            </div>
            <div className="text-right shrink-0 space-y-1">
              <span className="block px-2 py-0.5 rounded bg-slate-800 text-[10px] font-mono text-cyan-300 border border-slate-700">
                {idea.algorithm_label || idea.algorithm}
              </span>
              <span className="block text-[10px] font-mono text-slate-400">{idea.asset_class}</span>
              <div className="text-xs text-slate-400 font-medium mt-0.5">{idea.name}</div>
            </div>
          </div>

          {/* Telemetry Strip */}
          {idea.pre_trading || Number(idea.live_price ?? 0) <= 0 ? (
            <div className="flex flex-wrap items-center gap-2 text-xs font-mono p-2 rounded bg-black/40 border border-amber-500/30 text-amber-200">
              <span className="px-1.5 py-0.5 rounded bg-amber-950/80 border border-amber-700/60 text-amber-300 font-bold text-[10px]">
                Pre-Distribution Filing
              </span>
              <span className="text-slate-300">{idea.form || "Form 10-12B"}</span>
              <span className="text-slate-500">|</span>
              <span className="text-cyan-300">Filed: {idea.file_date || "Recent"}</span>
              <span className="text-slate-500">|</span>
              <span className="text-slate-400">Awaiting Regular-Way Trading</span>
            </div>
          ) : (
            <div className="flex flex-wrap items-center gap-2 text-xs font-mono p-2 rounded bg-black/40 border border-slate-800/80">
              <span className="text-white font-bold">
                ${Number(idea.live_price ?? 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
              </span>
              <span className="text-slate-500">|</span>
              <span className={isShort ? "text-rose-400 font-semibold" : "text-emerald-400 font-semibold"}>
                Range: {idea.range_bar_pct}%
              </span>
              <span className="text-slate-500">|</span>
              <span className="text-amber-300">
                {idea.rsi_label || "14W RSI"}: {idea.rsi}
              </span>
              <span className="text-slate-500">|</span>
              <span className="text-cyan-300">vs SPY: {idea.relative_vs_spy_percentile}th %ile</span>
              <span className="text-slate-500">|</span>
              <span className="text-slate-300">
                <MetricTip term="RVOL">5d RVOL</MetricTip>: {idea.rvol_5d ?? 1.0}x
              </span>
            </div>
          )}

          {/* Probable Range */}
          {idea.prob_low && idea.prob_high && (
            <div className="text-[11px] font-mono text-slate-400 flex items-center justify-between px-1">
              <span>Low: ${idea.prob_low}</span>
              <span className="text-slate-500">15D Probable Range</span>
              <span>High: ${idea.prob_high}</span>
            </div>
          )}

          {/* ML4T Triple-Barrier Badge */}
          {idea.meta_labeling && (
            <div className="flex flex-wrap items-center justify-between gap-1 p-2 rounded bg-black/50 border border-slate-800 text-[11px] font-mono">
              <div className="flex items-center gap-1.5">
                <span className={`px-1.5 py-0.2 rounded border font-bold text-[10px] ${idea.meta_badge || "text-emerald-300 bg-emerald-950 border-emerald-700"}`}>
                  <MetricTip term="ML4T">ML4T</MetricTip>: {idea.probability_pct} PoP
                </span>
                <span className="text-slate-300 font-semibold text-[10px]">{idea.meta_verdict}</span>
              </div>
              {idea.triple_barrier && (
                <span className="text-[10px] text-slate-400">
                  Tgt: ${idea.triple_barrier.upper_profit_target} | Stop: ${idea.triple_barrier.lower_stop_loss}
                </span>
              )}
            </div>
          )}

          {/* Portal MetricTip Tags Row */}
          <div className="flex flex-wrap items-center gap-1.5 text-[10px] font-mono">
            {tags.map((tag) => (
              <span key={tag} className="px-1.5 py-0.5 rounded bg-slate-950 border border-slate-800 text-cyan-300">
                <MetricTip term={tag.toUpperCase()}>{tag}</MetricTip>
              </span>
            ))}
            {idea.options_confirmation?.optionable ? (
              <span className="px-1.5 py-0.5 rounded bg-indigo-950/60 border border-indigo-800/60 text-indigo-300">
                Opt: {idea.options_confirmation.source}
              </span>
            ) : (
              <span className="px-1.5 py-0.5 rounded bg-slate-950 border border-slate-800 text-slate-400">
                Equity-Only (No Opt Req)
              </span>
            )}
          </div>

          {/* Short Plain-English Summary */}
          <p className="text-xs text-slate-300 leading-relaxed font-sans">
            {idea.plain_english_summary || idea.why_this_trade}
          </p>
        </div>

        {/* Footer Actionable & Stop */}
        <div className="pt-2 border-t border-slate-800/80 space-y-1.5">
          <div className={`text-xs font-semibold flex items-start gap-1 ${isShort ? "text-rose-300" : "text-emerald-400"}`}>
            <span>► </span>
            <span className="text-slate-200">{idea.actionable_direction}</span>
          </div>
          <div className="text-xs font-mono text-rose-300/90 flex items-start gap-1">
            <span>■ </span>
            <span className="text-slate-300">{idea.invalidation_stop}</span>
          </div>
        </div>
      </div>
    );
  };

  const renderSectionAdvisor = (tabKey: SectionTab) => {
    const adv = data?.section_advisors?.[tabKey];
    if (!adv) return null;
    return (
      <section className="rounded-xl border border-cyan-500/35 bg-gradient-to-br from-[#0e172a] via-[#111827] to-[#0b1322] p-5 shadow-lg space-y-3 font-mono text-xs">
        <div className="flex items-center justify-between border-b border-slate-800 pb-2.5">
          <div className="flex items-center gap-2 text-cyan-300 font-bold uppercase tracking-wider">
            <Radar className="h-4 w-4 text-cyan-400" />
            <span>Actionable Verdict &amp; Next Trade Advisor &mdash; {TAB_LABELS[tabKey]}</span>
          </div>
          <span className="px-2 py-0.5 rounded bg-cyan-950/70 border border-cyan-800 text-[10px] text-cyan-300">
            LIVE MACRO-SYNCED
          </span>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-3 gap-3">
          <div className="p-3 rounded-lg bg-slate-950/75 border border-slate-800 space-y-1">
            <div className="text-emerald-400 font-bold uppercase text-[11px]">► Plain-English Verdict</div>
            <p className="text-slate-200 font-sans text-xs leading-relaxed">{adv.plain_english_verdict}</p>
          </div>
          <div className="p-3 rounded-lg bg-slate-950/75 border border-slate-800 space-y-1">
            <div className="text-amber-300 font-bold uppercase text-[11px]">► Next Range of Outcomes &amp; Positioning</div>
            <p className="text-slate-200 font-sans text-xs leading-relaxed">{adv.next_outcomes_and_positioning}</p>
          </div>
          <div className="p-3 rounded-lg bg-slate-950/75 border border-cyan-900/50 space-y-1">
            <div className="text-cyan-300 font-bold uppercase text-[11px] flex items-center gap-1">
              <Link2 className="h-3.5 w-3.5" />
              <span>Where &amp; What to Look Next</span>
            </div>
            <p className="text-slate-200 font-sans text-xs leading-relaxed">{adv.where_to_look_next}</p>
          </div>
        </div>
      </section>
    );
  };

  return (
    <div className="min-h-screen bg-[#090D16] text-slate-100">
      <div className="max-w-7xl mx-auto px-4 md:px-6 py-6 space-y-6">
        {/* HEADER & CENTRAL MACRO REGIME CONTEXT RIBBON */}
        <section className="rounded-xl border border-slate-800 bg-[#111827] p-5 shadow-lg space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-4">
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs font-mono uppercase tracking-wider text-cyan-400 font-bold flex items-center gap-1.5">
                  <Sparkles className="h-4 w-4 text-cyan-400" />
                  <span>Trade Ideas 2.0 &bull; Autonomous Multi-Horizon Discovery Engine</span>
                </span>
                {data?.as_of_utc && (
                  <span className="px-2.5 py-0.5 rounded-full bg-emerald-500/20 border border-emerald-500/40 text-emerald-300 text-xs font-mono">
                    ● Synced: {data.as_of_utc}
                  </span>
                )}
                {data?.counts && (
                  <span className="px-2.5 py-0.5 rounded-full bg-slate-800 border border-slate-700 text-slate-300 text-xs font-mono">
                    Active Setups: {data.counts.total}
                  </span>
                )}
              </div>
            </div>

            {/* SUB-MENU TABS & LIGHTWEIGHT REFRESH (NO FULL REBUILD BUTTON) */}
            <div className="flex flex-wrap items-center gap-2 font-mono text-xs">
              {(
                [
                  "short_horizon",
                  "long_horizon",
                  "spinoff_watchlist",
                  "supply_chain_bottlenecks",
                ] as SectionTab[]
              ).map((tKey) => (
                <button
                  key={tKey}
                  onClick={() => {
                    setActiveTab(tKey);
                    setAlgoFilter("ALL");
                    setAssetFilter("ALL");
                  }}
                  className={`px-3 py-2 rounded-lg border font-semibold transition flex items-center gap-1.5 ${activeTab === tKey
                    ? tKey === "spinoff_watchlist"
                      ? "bg-amber-600/90 border-amber-400 text-white"
                      : tKey === "supply_chain_bottlenecks"
                        ? "bg-indigo-600 border-indigo-400 text-white"
                        : "bg-blue-600 border-blue-400 text-white"
                    : "bg-slate-900 border-slate-700 text-slate-300 hover:bg-slate-800"
                    }`}
                >
                  <span>{TAB_LABELS[tKey]}</span>
                </button>
              ))}

              <button
                onClick={() => fetchDiscovery(true)}
                disabled={loading || isBuilding}
                className="px-3 py-2 rounded-lg border border-cyan-500/50 bg-cyan-950/40 text-cyan-300 hover:bg-cyan-900/50 transition disabled:opacity-50 flex items-center gap-1.5 font-bold"
                title="Trigger non-blocking incremental discovery refresh"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${loading || isBuilding ? "animate-spin" : ""}`} />
                <span>{isBuilding ? "Building..." : loading ? "Scanning..." : "Refresh"}</span>
              </button>
            </div>
          </div>

          {/* PROJECT-GLOBAL MACRO REGIME RIBBON (+ PROMETHEUS FCTI) */}
          {macroContext ? (
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-7 gap-2.5 pt-1">
              <div className="p-2.5 rounded-lg bg-slate-900/80 border border-slate-800 space-y-1">
                <div className="text-[10px] uppercase font-mono text-slate-400">
                  <MetricTip term="QUAD REGIME">Macro Regime</MetricTip>
                </div>
                <div className="text-xs font-bold font-mono text-cyan-300 truncate">{macroContext.active_regime}</div>
                <div className="text-[10px] text-slate-500">{macroContext.hedgeye_monthly_quad} &bull; {macroContext.probability_risk_on_pct}%</div>
              </div>

              <div className="p-2.5 rounded-lg bg-slate-900/80 border border-slate-800 space-y-1">
                <div className="text-[10px] uppercase font-mono text-slate-400">
                  <MetricTip term="US NET LIQUIDITY">US Net Liquidity</MetricTip>
                </div>
                <div className="text-xs font-bold font-mono text-emerald-400 truncate">${macroContext.net_liquidity_usd_bn}B</div>
                <div className={`text-[10px] font-mono ${Number(macroContext.net_liquidity_4w_roc_bn) >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                  4W: {Number(macroContext.net_liquidity_4w_roc_bn) >= 0 ? "+" : ""}{macroContext.net_liquidity_4w_roc_bn}B
                </div>
              </div>

              <div className="p-2.5 rounded-lg bg-slate-900/80 border border-slate-800 space-y-1">
                <div className="text-[10px] uppercase font-mono text-slate-400">
                  <MetricTip term="FCTI">Prometheus FCTI</MetricTip>
                </div>
                <div className={`text-xs font-bold font-mono truncate ${macroContext.prometheus_liquidity_state === "TIGHTENING" ? "text-rose-400" : macroContext.prometheus_liquidity_state === "EASING" ? "text-emerald-400" : "text-amber-300"}`}>
                  {Number(macroContext.prometheus_fcti_z ?? 0) >= 0 ? "+" : ""}{Number(macroContext.prometheus_fcti_z ?? 0).toFixed(2)}σ
                </div>
                <div className="text-[10px] text-slate-500 truncate">{macroContext.prometheus_liquidity_state}</div>
              </div>

              <div className="p-2.5 rounded-lg bg-slate-900/80 border border-slate-800 space-y-1">
                <div className="text-[10px] uppercase font-mono text-slate-400">
                  <MetricTip term="OPEX">OpEx Phase</MetricTip>
                </div>
                <div className="text-xs font-bold font-mono text-amber-300 truncate">{macroContext.opex_cycle_phase}</div>
                <div className="text-[10px] text-slate-500 truncate">{macroContext.term_structure}</div>
              </div>

              <div className="p-2.5 rounded-lg bg-slate-900/80 border border-slate-800 space-y-1">
                <div className="text-[10px] uppercase font-mono text-slate-400">
                  <MetricTip term="VGEX">Dealer GEX</MetricTip>
                </div>
                <div className="text-xs font-bold font-mono text-purple-300 truncate">{String(macroContext.dealer_gamma_regime).split("_")[0]} GEX</div>
                <div className="text-[10px] text-slate-500">Microstructure</div>
              </div>

              <div className="p-2.5 rounded-lg bg-slate-900/80 border border-slate-800 space-y-1">
                <div className="text-[10px] uppercase font-mono text-slate-400">
                  <MetricTip term="MOVE INDEX">MOVE Index</MetricTip>
                </div>
                <div className="text-xs font-bold font-mono text-blue-300">{macroContext.move_index}</div>
                <div className="text-[10px] text-slate-500">Rates Vol</div>
              </div>

              <div className="p-2.5 rounded-lg bg-slate-900/80 border border-slate-800 space-y-1">
                <div className="text-[10px] uppercase font-mono text-slate-400">
                  <MetricTip term="ACCORD 2.0">Accord 2.0</MetricTip>
                </div>
                <div className={`text-xs font-bold font-mono ${macroContext.accord_2_watch ? "text-amber-400" : "text-emerald-400"}`}>
                  {macroContext.accord_2_watch ? "ACTIVE ALERT" : "MONITORING"}
                </div>
                <div className="text-[10px] text-slate-500">Fiscal Dominance</div>
              </div>
            </div>
          ) : loading && !error ? (
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-7 gap-2.5 pt-1">
              {Array.from({ length: 7 }).map((_, idx) => (
                <div key={idx} className="p-2.5 rounded-lg bg-slate-900/60 border border-slate-800/80 animate-pulse space-y-2">
                  <div className="h-2.5 w-20 bg-slate-800 rounded" />
                  <div className="h-3.5 w-24 bg-slate-700/80 rounded" />
                  <div className="h-2.5 w-16 bg-slate-800 rounded" />
                </div>
              ))}
            </div>
          ) : null}
        </section>

        {/* REAL API ERROR BANNER */}
        {error && (
          <section className="rounded-xl border border-rose-500/60 bg-rose-950/70 px-4 py-3 flex flex-wrap items-center justify-between gap-3 text-xs font-mono text-rose-100">
            <div className="flex items-start gap-2.5 min-w-0 flex-1">
              <AlertTriangle className="w-4 h-4 text-rose-400 shrink-0 mt-0.5" />
              <div className="space-y-0.5 min-w-0">
                <div className="font-bold text-rose-300 uppercase tracking-wider">Trade Ideas 2 API Error</div>
                <div className="text-rose-100/90 break-words">{error}</div>
              </div>
            </div>
            <button
              onClick={() => fetchDiscovery(false)}
              disabled={loading}
              className="px-3 py-1.5 rounded-lg bg-rose-600 hover:bg-rose-500 text-white font-bold transition disabled:opacity-50 shrink-0"
            >
              Retry
            </button>
          </section>
        )}

        {/* BACKGROUND BUILD / POLLING BANNER */}
        {isBuilding && (
          <section className="rounded-xl border border-cyan-500/50 bg-cyan-950/40 px-4 py-3 flex flex-wrap items-center justify-between gap-3 text-xs font-mono text-cyan-100">
            <div className="flex items-center gap-2.5">
              <RefreshCw className="w-4 h-4 text-cyan-400 animate-spin shrink-0" />
              <span>
                {data?.message || "Hydrating 8 autonomous discovery scanners in background (auto-polling every 5s)..."}
              </span>
            </div>
            <span className="text-[11px] text-cyan-300/80 uppercase">Background Build Active</span>
          </section>
        )}

        {/* PER-FEED / SCANNER ISOLATED DIAGNOSTICS */}
        {diagnosticFailures.length > 0 && (
          <section className="rounded-xl border border-amber-500/40 bg-amber-950/30 px-4 py-2.5 text-[11px] font-mono text-amber-200 space-y-1">
            <div className="font-bold text-amber-300 uppercase flex items-center gap-1.5">
              <AlertTriangle className="w-3.5 h-3.5 text-amber-400" />
              <span>Partial Feed Warnings ({diagnosticFailures.length}) &mdash; Healthy scanners remain active</span>
            </div>
            <div className="flex flex-wrap gap-x-4 gap-y-1 text-amber-200/85">
              {diagnosticFailures.map((d) => (
                <span key={d.name}>
                  <strong className="text-amber-300">{d.name}:</strong> {d.error}
                </span>
              ))}
            </div>
          </section>
        )}

        {/* INTERACTIVE FILTERS BAR */}
        <section className="flex flex-wrap items-center justify-between gap-3 p-3.5 rounded-xl border border-slate-800 bg-[#111827]">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-mono uppercase text-slate-400 flex items-center gap-1">
              <Filter className="w-3.5 h-3.5 text-cyan-400" /> Filters:
            </span>
            <select
              value={tierFilter}
              onChange={(e) => setTierFilter(e.target.value)}
              className="bg-slate-900 border border-slate-700 text-xs font-mono text-slate-200 rounded px-2.5 py-1.5"
            >
              <option value="ALL">All Conviction Tiers</option>
              <option value="TIER1">Tier 1 High-Conviction (&ge;70)</option>
              <option value="TIER2">Tier 2 Early Watch (50&ndash;69)</option>
            </select>

            <select
              value={assetFilter}
              onChange={(e) => setAssetFilter(e.target.value)}
              className="bg-slate-900 border border-slate-700 text-xs font-mono text-slate-200 rounded px-2.5 py-1.5"
            >
              <option value="ALL">All Asset Classes</option>
              {distinctAssets.map((a) => (
                <option key={a} value={a}>{a}</option>
              ))}
            </select>

            <select
              value={algoFilter}
              onChange={(e) => setAlgoFilter(e.target.value)}
              className="bg-slate-900 border border-slate-700 text-xs font-mono text-slate-200 rounded px-2.5 py-1.5"
            >
              <option value="ALL">All Algorithms</option>
              {distinctAlgos.map((a) => (
                <option key={a} value={a}>{a}</option>
              ))}
            </select>
          </div>
          <div className="text-xs font-mono text-slate-400">
            Showing <strong className="text-cyan-300">{filteredList.length}</strong> setups in {TAB_LABELS[activeTab]}
          </div>
        </section>

        {/* TAB 3 EXTRA: SPIN-OFF LIFECYCLE STAGE TABLE */}
        {activeTab === "spinoff_watchlist" && (
          <section className="rounded-xl border border-amber-500/40 bg-[#111827] p-5 space-y-4 shadow-lg">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
              <div>
                <span className="text-xs font-mono uppercase px-2.5 py-0.5 rounded bg-amber-500/20 text-amber-300 border border-amber-500/40 font-bold">
                  L3 &bull; Spin-Off &amp; Index-Deletion 3-Stage Alarm Monitor
                </span>
                <h2 className="text-base font-bold text-white mt-1.5">
                  WATCH &rarr; FORCED SELLING (Float Turnover) &rarr; FLASHING ALARM
                </h2>
              </div>
              <span className="text-xs font-mono text-slate-400">
                Anti-GarbageCo Gate: Net Debt/EBITDA &lt; 3.5x &amp; Positive OCF
              </span>
            </div>

            {filteredList.length > 0 && (
              <div className="overflow-x-auto rounded-lg border border-slate-800">
                <table className="w-full text-left text-xs font-mono">
                  <thead className="bg-slate-900/90 text-slate-400 border-b border-slate-800">
                    <tr>
                      <th className="py-2 px-3">Ticker</th>
                      <th className="py-2 px-3">Stage</th>
                      <th className="py-2 px-3">Float Turnover</th>
                      <th className="py-2 px-3">Vol Decay</th>
                      <th className="py-2 px-3"><MetricTip term="VWAP">Anchored VWAP</MetricTip></th>
                      <th className="py-2 px-3">Insiders / <MetricTip term="13D/13G">13D</MetricTip></th>
                      <th className="py-2 px-3">Alarm</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70">
                    {filteredList.map((item: any) => (
                      <tr key={item.ticker} className="hover:bg-slate-900/50">
                        <td className="py-2 px-3 font-bold text-white">{item.ticker}</td>
                        <td className="py-2 px-3 text-cyan-300">{item.spinoff_stage}</td>
                        <td className="py-2 px-3">
                          <div className="flex items-center gap-2">
                            <div className="w-20 h-1.5 rounded-full bg-slate-800 overflow-hidden">
                              <div className="h-full bg-amber-400" style={{ width: `${Math.min(100, item.float_turnover_pct || 0)}%` }} />
                            </div>
                            <span>{item.float_turnover_pct}%</span>
                          </div>
                        </td>
                        <td className="py-2 px-3">{item.vol_decay_ratio}x</td>
                        <td className="py-2 px-3">${item.anchored_vwap}</td>
                        <td className="py-2 px-3">
                          {item.has_insider_form4 ? "Form 4 P " : ""}
                          {item.has_activist_13d ? "13D Active" : (!item.has_insider_form4 ? "Monitoring" : "")}
                        </td>
                        <td className="py-2 px-3">{renderAlarmBadge(item.flashing_alarm) || <span className="text-slate-500">Quiet</span>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        )}

        {/* TAB 4 EXTRA: SUPPLY-CHAIN BOTTLENECK GAUGES & BEA I-O / ASC 280 MAP */}
        {activeTab === "supply_chain_bottlenecks" && data?.supply_chain_bottlenecks && (
          <section className="rounded-xl border border-indigo-500/40 bg-[#111827] p-5 space-y-5 shadow-lg">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
              <div>
                <span className="text-xs font-mono uppercase px-2.5 py-0.5 rounded bg-indigo-500/20 text-indigo-300 border border-indigo-500/40 font-bold">
                  S4 &bull; FRED Physical Bottlenecks + ISM + GDELT + BEA I-O / ASC 280
                </span>
                <h2 className="text-base font-bold text-white mt-1.5">
                  Multi-Tier Supply-Chain Bottleneck Gauges &amp; Customer-Supplier Propagation
                </h2>
              </div>
              <div className="flex items-center gap-2 text-xs font-mono">
                <span className="px-2.5 py-1 rounded bg-slate-900 border border-slate-700 text-cyan-300">
                  ISM Orders&minus;Inv: <strong>{data.supply_chain_bottlenecks.ism_gdelt?.ism_new_orders_minus_inventories ?? 0}</strong>
                </span>
              </div>
            </div>

            {/* 6 FRED Bottleneck Gauges */}
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3 font-mono text-xs">
              {(data.supply_chain_bottlenecks.fred_gauges || []).map((fg: any) => (
                <div key={fg.series_id} className="p-3 rounded-lg bg-slate-950/75 border border-slate-800 space-y-1">
                  <div className="flex items-center justify-between">
                    <span className="font-bold text-cyan-300">{fg.series_id}</span>
                    <span
                      className={`px-1.5 py-0.2 rounded text-[10px] font-bold ${fg.is_tightening ? "bg-amber-950 text-amber-300 border border-amber-700" : "bg-slate-800 text-slate-300"
                        }`}
                    >
                      {fg.signal}
                    </span>
                  </div>
                  <div className="text-[11px] text-slate-300 truncate">{fg.label}</div>
                  <div className="flex items-center justify-between text-[11px] text-slate-400 pt-1">
                    <span>YoY: <strong className="text-white">{fg.yoy_pct >= 0 ? "+" : ""}{fg.yoy_pct}%</strong></span>
                    <span>3M Ann: <strong className="text-emerald-300">{fg.ann_3m_pct >= 0 ? "+" : ""}{fg.ann_3m_pct}%</strong></span>
                  </div>
                </div>
              ))}
            </div>

            {/* BEA I-O + ASC 280 Dependency Clusters */}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3 font-mono text-xs">
              {(data.supply_chain_bottlenecks.bea_clusters || []).map((cl: any) => (
                <div key={cl.cluster_id} className="p-3.5 rounded-lg bg-slate-950/70 border border-slate-800 space-y-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-bold text-slate-100">{cl.title}</span>
                    <span className="text-[10px] text-indigo-300 shrink-0"><MetricTip term="BEA I-O">BEA</MetricTip> {cl.bea_io_code?.split(" ")[0]}</span>
                  </div>
                  <div className="text-[11px] text-slate-400 font-sans">
                    Tier-1: <span className="text-slate-200">{cl.tier1_end_demand}</span> &rarr;{" "}
                    Bottlenecks: <span className="text-amber-300">{(cl.tier2_3_bottlenecks || []).join(", ")}</span>
                  </div>
                  <div className="flex flex-wrap items-center gap-1 pt-1">
                    <span className="text-[10px] text-slate-500 mr-1"><MetricTip term="ASC 280">Suppliers</MetricTip>:</span>
                    {(cl.supplier_tickers || []).map((tk: string) => (
                      <Link key={tk} href={`/stock-analysis?ticker=${tk}`} className="px-1.5 py-0.5 rounded bg-slate-900 border border-slate-700 text-cyan-300 hover:border-cyan-400 text-[10px]">
                        ${tk}
                      </Link>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          </section>
        )}

        {/* DISCOVERED SCORECARDS GRID (EXACT /trade-ideas CARD LAYOUT) */}
        <section className="rounded-xl border border-slate-800 bg-[#111827] p-5 space-y-4 shadow-lg">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
            <div>
              <h2 className="text-base font-bold text-white flex items-center gap-2">
                <TrendingUp className="h-4 w-4 text-emerald-400" />
                <span>{TAB_LABELS[activeTab]} &mdash; High-Conviction Scorecards</span>
              </h2>
              <p className="text-xs text-slate-400 font-mono mt-0.5">
                2 Hard Gates + Confluence Score (0&ndash;100) + Triple-Barrier Meta-Labeling + Dynamic Macro Alignment
              </p>
            </div>
          </div>

          {filteredList.length === 0 ? (
            <div className="rounded-lg border border-slate-800 bg-slate-900/60 p-6 text-xs font-mono text-slate-400 text-center">
              {error
                ? "Discovery payload failed to load. See the red error banner above and click Retry."
                : loading || isBuilding
                  ? "Building 8 autonomous discovery scanners in background (auto-polling every 5s)..."
                  : "No setups currently clear all 2 Hard Gates under your active filters."}
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
              {filteredList.map((idea) => renderScorecard(idea))}
            </div>
          )}
        </section>

        {/* BOTTOM-OF-SECTION PLAIN-ENGLISH VERDICT & NEXT TRADE ADVISOR */}
        {renderSectionAdvisor(activeTab)}
      </div>
    </div>
  );
}

export default function TradeIdeas2Page() {
  return (
    <Suspense
      fallback={
        <div className="min-h-screen bg-[#090D16] text-slate-100 flex items-center justify-center font-mono text-sm">
          <div className="flex items-center gap-2">
            <RefreshCw className="w-4 h-4 text-cyan-400 animate-spin" />
            <span>Loading Trade Ideas 2.0 Autonomous Discovery Engine...</span>
          </div>
        </div>
      }
    >
      <TradeIdeas2Content />
    </Suspense>
  );
}
