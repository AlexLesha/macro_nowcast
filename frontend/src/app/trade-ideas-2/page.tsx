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
import { ExplainPageLink } from "@/components/ExplainPageLink";
import { GlobalMacroRibbon } from "@/components/GlobalMacroRibbon";

type SectionTab =
  | "short_horizon"
  | "long_horizon"
  | "spinoff_watchlist"
  | "supply_chain_bottlenecks"
  | "cta_revisions"
  | "capital_flows_pairing";

const TAB_LABELS: Record<SectionTab, string> = {
  short_horizon: "Short Horizon (1–3M)",
  long_horizon: "Long Horizon (6–12M)",
  spinoff_watchlist: "Spin-Off Watchlist (Alarms)",
  supply_chain_bottlenecks: "Supply-Chain Bottlenecks",
  cta_revisions: "CTA Trend+Carry & Revisions",
  capital_flows_pairing: "Capital Flows & Super-Nodes",
};

function extractFirstTicker(displayTicker: string): string {
  if (!displayTicker) return "SPY";
  const first = displayTicker.split(/[\s\/\+,]+/)[0].trim().replace("$", "");
  return first || "SPY";
}

function buildFinvizUrl(tickers: string[]): string {
  const clean = Array.from(
    new Set(
      (tickers || [])
        .map((t) => String(t || "").replace(/^\$+/, "").trim().toUpperCase())
        .filter((t) => Boolean(t))
    )
  );
  return `https://finviz.com/stock?t=${clean.join(",")}`;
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
  const [clusterFilter, setClusterFilter] = useState<string>("ALL");
  const [playFilter, setPlayFilter] = useState<string>("ALL");
  const [loggedMap, setLoggedMap] = useState<Record<string, string>>({});
  const [cfRegime, setCfRegime] = useState<any>(null);
  const [cfSuperNodes, setCfSuperNodes] = useState<any>(null);
  const [cfLoading, setCfLoading] = useState<boolean>(false);
  const [cfBucketFilter, setCfBucketFilter] = useState<string>("ALL");

  const handleLogIdea = async (idea: any) => {
    const key = `${idea.algorithm}-${idea.ticker}`;
    const livePx = Number(idea.live_price);
    if (!Number.isFinite(livePx) || livePx <= 0) {
      setLoggedMap((prev) => ({ ...prev, [key]: "No Live Px" }));
      return;
    }
    setLoggedMap((prev) => ({ ...prev, [key]: "..." }));
    try {
      const tk = String(idea.raw_ticker || extractFirstTicker(idea.ticker)).replace("$", "");
      const dir = idea.is_short ? "SHORT" : "LONG";
      const alg = String(idea.algorithm || "").toUpperCase();
      const engMap: Record<string, string> = {
        S2: "COT_UNWIND",
        S5: "GAP_RADAR",
        S6: "CTA_TREND_CARRY",
        S7: "REVISIONS",
      };
      const res = await fetch(getApiUrl("/api/v1/risk-ledger/log-signal"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ticker: tk,
          engine_source: engMap[alg] || alg || "TRADE_IDEAS_2",
          direction: dir,
          entry_price: livePx,
          stop_price: idea.risk_levels?.stop_loss != null ? Number(idea.risk_levels.stop_loss) : null,
          risk_budget_pct: 1.0,
          ibkr_structure: idea.ibkr_payoff_structure?.structure || idea.actionable_direction || "Shares",
          regime_at_entry: macroContext?.active_regime || "UNKNOWN",
        }),
      });
      setLoggedMap((prev) => ({ ...prev, [key]: res.ok ? "Logged" : `Err ${res.status}` }));
    } catch {
      setLoggedMap((prev) => ({ ...prev, [key]: "Err" }));
    }
  };

  useEffect(() => {
    const t = searchParams.get("tab") as SectionTab | null;
    if (
      t === "short_horizon" ||
      t === "long_horizon" ||
      t === "spinoff_watchlist" ||
      t === "supply_chain_bottlenecks" ||
      t === "cta_revisions" ||
      t === "capital_flows_pairing"
    ) {
      setActiveTab(t);
    }
  }, [searchParams]);

  const fetchCapitalFlows = async (force = false) => {
    setCfLoading(true);
    try {
      const [r1, r2] = await Promise.all([
        fetch(getApiUrl(`/api/v1/capital-flows/regime${force ? "?force=true" : ""}`), { cache: "no-store" }),
        fetch(getApiUrl(`/api/v1/capital-flows/super-nodes${force ? "?force=true" : ""}`), { cache: "no-store" }),
      ]);
      if (r1.ok) setCfRegime(await r1.json());
      if (r2.ok) setCfSuperNodes(await r2.json());
    } catch { }
    finally {
      setCfLoading(false);
    }
  };

  useEffect(() => {
    if (activeTab === "capital_flows_pairing" && !cfRegime && !cfLoading) {
      fetchCapitalFlows(false);
    }
  }, [activeTab]);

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
    if (activeTab === "cta_revisions") {
      return [
        ...(data.scanners.short_horizon?.s6_cta_trend_carry || []),
        ...(data.scanners.short_horizon?.s7_revisions_breadth || []),
      ];
    }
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
      if (activeTab === "supply_chain_bottlenecks") {
        if (clusterFilter !== "ALL" && idea.bottleneck_cluster !== clusterFilter) return false;
        if (playFilter === "Q10_CONFIRMED" && !idea.has_10q_diff) return false;
        if (playFilter !== "ALL" && playFilter !== "Q10_CONFIRMED" && idea.pricing_power_tag !== playFilter)
          return false;
      }
      return true;
    });
  }, [activeRawList, activeTab, tierFilter, assetFilter, algoFilter, clusterFilter, playFilter]);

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

    const tags: string[] = idea.metric_tags || ["RVOL"];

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
                {idea.lppl_climax_warning && (
                  <span
                    title={`LPPL ${idea.lppl_climax_warning.climax_type} (${idea.lppl_climax_warning.confidence_score}% conf${idea.lppl_climax_warning.days_to_tc != null ? `, tc ~${idea.lppl_climax_warning.days_to_tc}d` : ""})`}
                    className={`text-[10px] px-1.5 py-0.5 rounded font-mono font-bold border ${
                      idea.lppl_climax_warning.climax_type === "BUBBLE_CLIMAX"
                        ? "bg-rose-950/70 border-rose-500/60 text-rose-300"
                        : "bg-amber-950/70 border-amber-500/60 text-amber-300"
                    }`}
                  >
                    LPPL CLIMAX
                  </span>
                )}
                {idea.dilution_warning ? (
                  <span className="text-[10px] px-1.5 py-0.5 rounded font-mono font-bold border bg-rose-950/70 border-rose-500/60 text-rose-300">
                    NET DILUTER
                  </span>
                ) : idea.shareholder_yield_pct != null ? (
                  <span
                    className={`text-[10px] px-1.5 py-0.5 rounded font-mono font-bold border ${
                      Number(idea.shareholder_yield_pct) >= 0
                        ? "bg-emerald-950/60 border-emerald-500/50 text-emerald-300"
                        : "bg-amber-950/60 border-amber-500/50 text-amber-300"
                    }`}
                  >
                    SH YIELD {Number(idea.shareholder_yield_pct) >= 0 ? "+" : ""}{Number(idea.shareholder_yield_pct).toFixed(1)}%
                  </span>
                ) : null}
                {(idea.curve_state === "BACKWARDATION" || idea.curve_state === "CONTANGO") && (
                  <span
                    title={idea.carry_source ? `Source: ${idea.carry_source}` : undefined}
                    className={`text-[10px] px-1.5 py-0.5 rounded font-mono font-bold border ${
                      idea.curve_state === "BACKWARDATION"
                        ? "bg-emerald-950/60 border-emerald-500/50 text-emerald-300"
                        : "bg-rose-950/60 border-rose-500/50 text-rose-300"
                    }`}
                  >
                    {idea.curve_state}
                  </span>
                )}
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

          {/* ATR Risk Levels */}
          {idea.risk_levels && (
            <div className="flex flex-wrap items-center justify-between gap-1 p-2 rounded bg-black/50 border border-slate-800 text-[11px] font-mono">
              <span className="text-slate-300 font-semibold text-[10px]">ATR Risk Levels</span>
              <span className="text-[10px] text-slate-400">
                Tgt: ${idea.risk_levels.profit_target} | Stop: ${idea.risk_levels.stop_loss}
              </span>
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

            {/* Supply-Chain Bottleneck Enriched Pricing & 10-Q Row */}
            {(idea.pricing_power_tag || idea.margin_transfer_alpha_20d_pct !== undefined || idea.has_10q_diff) && (
              <div className="flex flex-wrap items-center gap-1.5 text-[10px] font-mono pt-0.5">
                {idea.pricing_power_tag && (
                  <span
                    className={`px-1.5 py-0.5 rounded border font-semibold ${
                      idea.pricing_power_tag === "PRICING_POWER_LEADER"
                        ? "bg-emerald-950/70 border-emerald-700/70 text-emerald-300"
                        : idea.pricing_power_tag === "LAGGING_CATCHUP"
                          ? "bg-amber-950/70 border-amber-700/70 text-amber-300"
                          : "bg-indigo-950/70 border-indigo-700/70 text-indigo-300"
                    }`}
                  >
                    {String(idea.pricing_power_tag).replace(/_/g, " ")}
                  </span>
                )}
                {idea.margin_transfer_alpha_20d_pct !== undefined && idea.tier1_benchmark_etf && (
                  <span
                    className={`px-1.5 py-0.5 rounded border ${
                      Number(idea.margin_transfer_alpha_20d_pct) >= 0
                        ? "bg-emerald-950/40 border-emerald-800/60 text-emerald-300"
                        : "bg-rose-950/40 border-rose-800/60 text-rose-300"
                    }`}
                  >
                    vs {idea.tier1_benchmark_etf}: {Number(idea.margin_transfer_alpha_20d_pct) >= 0 ? "+" : ""}
                    {idea.margin_transfer_alpha_20d_pct}%
                  </span>
                )}
                {idea.has_10q_diff && (
                  <span className="px-1.5 py-0.5 rounded bg-cyan-950/70 border border-cyan-700/60 text-cyan-300">
                    SEC 10-Q {idea["10q_file_date"] ? `(${idea["10q_file_date"]})` : "Confirmed"}
                  </span>
                )}
              </div>
            )}

          {/* Phase 3 Module 3: IBKR Payoff Structure & IBKR Borrow / Short-Squeeze Guard */}
          {(idea.ibkr_payoff_structure || idea.ibkr_borrow || idea.short_blocked_squeeze_risk) && (
            <div className="space-y-1.5 pt-0.5 font-mono text-[10px]">
              {idea.short_blocked_squeeze_risk && (
                <div className="p-2 rounded bg-rose-950/90 border border-rose-500 text-rose-200 font-bold flex items-center gap-1.5">
                  <ShieldAlert className="w-3.5 h-3.5 text-rose-400 shrink-0" />
                  <span>
                    CROWDED_SHORT_SQUEEZE_RISK &bull; Borrow Fee {idea.ibkr_borrow?.fee_rate_pct}% (&ge;15% Short Blocked)
                  </span>
                </div>
              )}
              {idea.ibkr_payoff_structure && (
                <div className="p-1.5 rounded bg-emerald-950/30 border border-emerald-700/50 text-emerald-200">
                  <MetricTip term="IBKR PAYOFF">Payoff</MetricTip>:{" "}
                  <strong className="text-white">{idea.ibkr_payoff_structure.structure}</strong>
                  <span className="text-slate-400"> (CB: {idea.ibkr_payoff_structure.circuit_breaker_status})</span>
                </div>
              )}
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="px-1.5 py-0.5 rounded bg-slate-950 border border-slate-800 text-slate-300">
                  <MetricTip term="IBKR BORROW FEE">IBKR Borrow</MetricTip>:{" "}
                  {idea.ibkr_borrow?.fee_rate_pct != null ? (
                    <strong className={Number(idea.ibkr_borrow.fee_rate_pct) >= 15 ? "text-rose-400" : "text-cyan-300"}>
                      {idea.ibkr_borrow.fee_rate_pct}% ({Number(idea.ibkr_borrow.available_shares || 0).toLocaleString()} sh)
                    </strong>
                  ) : (
                    <span className="text-slate-400">DATA_UNAVAILABLE</span>
                  )}
                </span>
              </div>
            </div>
          )}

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
          <div className="flex items-center justify-between gap-2 text-xs font-mono text-rose-300/90">
            <div className="flex items-start gap-1">
              <span>■ </span>
              <span className="text-slate-300">{idea.invalidation_stop}</span>
            </div>
            <button
              type="button"
              onClick={() => handleLogIdea(idea)}
              className="shrink-0 px-2 py-0.5 rounded bg-emerald-950/70 hover:bg-emerald-900/80 border border-emerald-600/60 text-emerald-300 text-[10px] font-bold transition cursor-pointer"
            >
              {loggedMap[`${idea.algorithm}-${idea.ticker}`] || "+ Log"}
            </button>
          </div>
        </div>
      </div>
    );
  };

  const renderSectionAdvisor = (tabKey: SectionTab) => {
    const advKey = tabKey === "cta_revisions" ? "cta_and_revisions" : tabKey;
    const adv = data?.section_advisors?.[advKey];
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
        <GlobalMacroRibbon compact />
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
                  "cta_revisions",
                  "capital_flows_pairing",
                ] as SectionTab[]
              ).map((tKey) => (
                <button
                  key={tKey}
                  onClick={() => {
                    setActiveTab(tKey);
                    setAlgoFilter("ALL");
                    setAssetFilter("ALL");
                    setClusterFilter("ALL");
                    setPlayFilter("ALL");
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
              <ExplainPageLink slug="trade-ideas" />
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

            {activeTab === "supply_chain_bottlenecks" && (
              <>
                <select
                  value={clusterFilter}
                  onChange={(e) => setClusterFilter(e.target.value)}
                  className="bg-slate-900 border border-indigo-700/70 text-xs font-mono text-indigo-200 rounded px-2.5 py-1.5"
                >
                  <option value="ALL">All 8 Bottleneck Clusters</option>
                  {(data?.supply_chain_bottlenecks?.bea_clusters || []).map((cl: any) => (
                    <option key={cl.cluster_id} value={cl.cluster_id}>
                      {cl.title?.split(",")[0]} ({cl.pressure_score ?? "--"}/100)
                    </option>
                  ))}
                </select>

                <select
                  value={playFilter}
                  onChange={(e) => setPlayFilter(e.target.value)}
                  className="bg-slate-900 border border-emerald-700/70 text-xs font-mono text-emerald-200 rounded px-2.5 py-1.5"
                >
                  <option value="ALL">All Bottleneck Plays</option>
                  <option value="PRICING_POWER_LEADER">Pricing Power Leaders</option>
                  <option value="LAGGING_CATCHUP">Lagging Catch-Up Plays</option>
                  <option value="BACKLOG_BREAKOUT">Backlog Breakouts</option>
                  <option value="Q10_CONFIRMED">SEC 10-Q Confirmed Only</option>
                </select>
              </>
            )}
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
                  S4 &bull; 12 FRED Physical/Freight Gauges + Bullwhip + GDELT + 8 BEA I-O / ASC 280 Clusters
                </span>
                <h2 className="text-base font-bold text-white mt-1.5">
                  Multi-Tier Supply-Chain Bottleneck Framework &amp; Margin-Transfer Alpha
                </h2>
              </div>
              <div className="flex flex-wrap items-center gap-2 text-xs font-mono">
                <span className="px-2.5 py-1 rounded bg-slate-900 border border-slate-700 text-cyan-300">
                  <MetricTip term="BULLWHIP">ISM Orders&minus;Inv</MetricTip>:{" "}
                  <strong>{data.supply_chain_bottlenecks.ism_gdelt?.ism_new_orders_minus_inventories ?? 0}</strong>
                </span>
                {data.supply_chain_bottlenecks.bottleneck_regime && (
                  <span className="px-2.5 py-1 rounded bg-indigo-950/70 border border-indigo-700/60 text-indigo-200">
                    Pressure:{" "}
                    <strong>{data.supply_chain_bottlenecks.bottleneck_regime.composite_pressure_index}/100</strong>
                  </span>
                )}
              </div>
            </div>

            {/* Dynamic Supply-Chain Regime & Bullwhip Command Strip */}
            {data.supply_chain_bottlenecks.bottleneck_regime && (
              <div className="space-y-2.5">
                <div className="grid grid-cols-2 md:grid-cols-5 gap-2.5 font-mono text-xs">
                  <div className="p-3 rounded-lg bg-slate-950/80 border border-slate-800 space-y-1">
                    <div className="text-[10px] uppercase text-slate-400">Composite Pressure</div>
                    <div className="text-sm font-bold text-indigo-300">
                      {data.supply_chain_bottlenecks.bottleneck_regime.composite_pressure_index} / 100
                    </div>
                    <div className="text-[10px] text-amber-300 truncate">
                      {String(data.supply_chain_bottlenecks.bottleneck_regime.regime_label || "").replace(/_/g, " ")}
                    </div>
                  </div>
                  <div className="p-3 rounded-lg bg-slate-950/80 border border-slate-800 space-y-1">
                    <div className="text-[10px] uppercase text-slate-400">
                      <MetricTip term="BULLWHIP">Bullwhip Quadrant</MetricTip>
                    </div>
                    <div className="text-xs font-bold text-cyan-300 truncate">
                      {String(data.supply_chain_bottlenecks.bottleneck_regime.bullwhip_quadrant || "").replace(/_/g, " ")}
                    </div>
                    <div className="text-[10px] text-slate-400">
                      Inv/Sales 3M: {data.supply_chain_bottlenecks.bottleneck_regime.inv_to_sales_3m_ann_pct ?? 0}%
                    </div>
                  </div>
                  <div className="p-3 rounded-lg bg-slate-950/80 border border-slate-800 space-y-1">
                    <div className="text-[10px] uppercase text-slate-400">
                      <MetricTip term="CAPACITY UTIL">Tightening Gauges</MetricTip>
                    </div>
                    <div className="text-sm font-bold text-emerald-300">
                      {data.supply_chain_bottlenecks.bottleneck_regime.tightening_fred_count} /{" "}
                      {data.supply_chain_bottlenecks.bottleneck_regime.total_fred_count}
                    </div>
                    <div className="text-[10px] text-slate-400">FRED Scarcity Impulse</div>
                  </div>
                  <div className="p-3 rounded-lg bg-slate-950/80 border border-slate-800 space-y-1">
                    <div className="text-[10px] uppercase text-slate-400">
                      <MetricTip term="LAZY PRICES">SEC 10-Q Signals</MetricTip>
                    </div>
                    <div className="text-sm font-bold text-amber-300">
                      {data.supply_chain_bottlenecks.bottleneck_regime.q10_confirmed_total ?? 0} Filings
                    </div>
                    <div className="text-[10px] text-slate-400">
                      PPI Spread: {data.supply_chain_bottlenecks.bottleneck_regime.ppi_spread_crude_vs_interm ?? 0}%
                    </div>
                  </div>
                  <div className="p-3 rounded-lg bg-slate-950/80 border border-slate-800 space-y-1 col-span-2 md:col-span-1">
                    <div className="text-[10px] uppercase text-slate-400">Hottest Bottleneck</div>
                    <div className="text-xs font-bold text-white truncate">
                      {data.supply_chain_bottlenecks.bottleneck_regime.top_cluster_title || "Monitoring"}
                    </div>
                    <div className="text-[10px] text-indigo-300">Auto-Ranked Live</div>
                  </div>
                </div>
                {data.supply_chain_bottlenecks.bottleneck_regime.recommended_trade_stance && (
                  <div className="px-3.5 py-2 rounded-lg bg-indigo-950/40 border border-indigo-700/50 text-xs font-mono text-indigo-200 flex flex-wrap items-center justify-between gap-2">
                    <span>
                      <strong className="text-cyan-300 uppercase">Regime Trade Stance:</strong>{" "}
                      {data.supply_chain_bottlenecks.bottleneck_regime.recommended_trade_stance}
                    </span>
                    {clusterFilter !== "ALL" && (
                      <button
                        onClick={() => setClusterFilter("ALL")}
                        className="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-[11px] text-amber-300 hover:border-amber-400"
                      >
                        Clear Cluster Filter ({clusterFilter.split("_")[0]})
                      </button>
                    )}
                  </div>
                )}
              </div>
            )}

            {/* 12 FRED Physical Bottleneck, Capacity & Freight Gauges */}
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 font-mono text-xs">
              {(data.supply_chain_bottlenecks.fred_gauges || []).map((fg: any) => {
                const valDisplay =
                  fg.unit === "%"
                    ? `${fg.latest_value}%`
                    : fg.unit === "ratio"
                      ? `${fg.latest_value}x`
                      : fg.unit === "$M" && Number(fg.latest_value) >= 1000
                        ? `$${(Number(fg.latest_value) / 1000).toFixed(1)}B`
                        : String(fg.latest_value ?? "--");
                return (
                  <div key={fg.series_id} className="p-3 rounded-lg bg-slate-950/75 border border-slate-800 space-y-1">
                    <div className="flex items-center justify-between gap-1">
                      <span className="font-bold text-cyan-300 truncate">{fg.series_id}</span>
                      <span
                        className={`px-1.5 py-0.2 rounded text-[10px] font-bold shrink-0 ${
                          fg.is_tightening
                            ? "bg-amber-950 text-amber-300 border border-amber-700"
                            : "bg-slate-800 text-slate-300"
                        }`}
                      >
                        {fg.signal}
                      </span>
                    </div>
                    <div className="text-[11px] text-slate-300 truncate" title={fg.label}>
                      {fg.label}
                    </div>
                    <div className="flex items-center justify-between text-[11px] text-slate-400 pt-1">
                      <span>
                        Val: <strong className="text-slate-100">{valDisplay}</strong>
                      </span>
                      <span>
                        YoY: <strong className="text-white">{fg.yoy_pct >= 0 ? "+" : ""}{fg.yoy_pct}%</strong>
                      </span>
                      <span>
                        3M: <strong className="text-emerald-300">{fg.ann_3m_pct >= 0 ? "+" : ""}{fg.ann_3m_pct}%</strong>
                      </span>
                    </div>
                  </div>
                );
              })}
            </div>

            {/* 8 Dynamic BEA I-O + ASC 280 Dependency Clusters (Sorted by Live Pressure Score) */}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3 font-mono text-xs">
              {(data.supply_chain_bottlenecks.bea_clusters || []).map((cl: any) => {
                const isSelectedCluster = clusterFilter === cl.cluster_id;
                const supTickers: string[] = cl.supplier_tickers || [];
                const finvizHref = buildFinvizUrl(supTickers);
                const stageLabel = String(cl.lifecycle_stage || "EARLY_ROTATION").replace(/_/g, " ");
                const marginAlpha = cl.margin_transfer_alpha_20d_pct;
                return (
                  <div
                    key={cl.cluster_id}
                    className={`p-3.5 rounded-lg bg-slate-950/70 border space-y-2 transition ${
                      isSelectedCluster ? "border-cyan-400 ring-1 ring-cyan-400/40" : "border-slate-800"
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="space-y-0.5 min-w-0">
                        <div className="font-bold text-slate-100">{cl.title}</div>
                        <div className="text-[10px] text-indigo-300">
                          <MetricTip term="BEA I-O">BEA</MetricTip> {cl.bea_io_code}
                        </div>
                      </div>
                      <div className="flex flex-col items-end gap-1 shrink-0">
                        {cl.pressure_score !== undefined && (
                          <span className="px-2 py-0.5 rounded bg-indigo-950/80 border border-indigo-600/60 text-indigo-200 font-bold text-[10px]">
                            Pressure: {cl.pressure_score}/100
                          </span>
                        )}
                        {cl.lifecycle_stage && (
                          <span
                            className={`px-1.5 py-0.5 rounded text-[9px] font-bold border ${
                              cl.lifecycle_stage === "ACUTE_SQUEEZE"
                                ? "bg-amber-950/80 border-amber-600/60 text-amber-300"
                                : cl.lifecycle_stage === "EARLY_ROTATION"
                                  ? "bg-emerald-950/80 border-emerald-600/60 text-emerald-300"
                                  : cl.lifecycle_stage === "CROWDED_EXTENDED"
                                    ? "bg-rose-950/80 border-rose-600/60 text-rose-300"
                                    : "bg-slate-900 border-slate-700 text-slate-300"
                            }`}
                          >
                            {stageLabel}
                          </span>
                        )}
                      </div>
                    </div>

                    <div className="text-[11px] text-slate-400 font-sans">
                      Tier-1: <span className="text-slate-200">{cl.tier1_end_demand}</span> &rarr;{" "}
                      Bottlenecks: <span className="text-amber-300">{(cl.tier2_3_bottlenecks || []).join(", ")}</span>
                    </div>

                    {/* Dynamic Cluster Telemetry Bar */}
                    <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] px-2.5 py-1.5 rounded bg-slate-900/80 border border-slate-800/80">
                      <span className={Number(marginAlpha ?? 0) >= 0 ? "text-emerald-300" : "text-rose-300"}>
                        <MetricTip term="MARGIN TRANSFER">Alpha vs {cl.tier1_benchmark_etf || "SPY"}</MetricTip>:{" "}
                        <strong>
                          {marginAlpha !== undefined ? `${Number(marginAlpha) >= 0 ? "+" : ""}${marginAlpha}%` : "--"}
                        </strong>
                      </span>
                      <span className="text-cyan-300">
                        Breadth &gt;50EMA: <strong>{cl.breadth_above_50ema_pct ?? "--"}%</strong>
                      </span>
                      <span className="text-slate-300">
                        10-Q: <strong>{cl.q10_confirmed_count ?? 0}</strong> | GDELT: <strong>{cl.gdelt_intensity ?? "--"}</strong>
                      </span>
                      <button
                        onClick={() => setClusterFilter(isSelectedCluster ? "ALL" : cl.cluster_id)}
                        className={`px-1.5 py-0.5 rounded border text-[10px] font-bold transition ${
                          isSelectedCluster
                            ? "bg-cyan-600 border-cyan-400 text-white"
                            : "bg-slate-950 border-slate-700 text-slate-300 hover:border-cyan-400"
                        }`}
                      >
                        {isSelectedCluster ? "Showing Cluster" : "Filter Cards"}
                      </button>
                    </div>

                    {/* Suppliers Row + Direct Comma-Separated Finviz Link */}
                    <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                      <div className="flex flex-wrap items-center gap-1">
                        <span className="text-[10px] text-slate-500 mr-1">
                          <MetricTip term="ASC 280">Suppliers</MetricTip>:
                        </span>
                        {supTickers.map((tk: string) => (
                          <Link
                            key={tk}
                            href={`/stock-analysis?ticker=${tk}`}
                            className="px-1.5 py-0.5 rounded bg-slate-900 border border-slate-700 text-cyan-300 hover:border-cyan-400 text-[10px]"
                          >
                            ${tk}
                          </Link>
                        ))}
                      </div>
                      {supTickers.length > 0 && (
                        <a
                          href={finvizHref}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-cyan-950/70 border border-cyan-600/60 text-cyan-200 hover:bg-cyan-900/70 hover:text-white text-[10px] font-bold shrink-0 transition"
                          title={`Open ${supTickers.join(",")} in Finviz`}
                        >
                          <span>Finviz ({supTickers.length})</span>
                          <ExternalLink className="w-3 h-3" />
                        </a>
                      )}
                    </div>

                    {Array.isArray(cl.gdelt_headlines) && cl.gdelt_headlines.length > 0 && (
                      <div className="text-[10px] text-slate-400 font-sans truncate border-t border-slate-800/70 pt-1">
                        <span className="text-indigo-300 font-mono font-semibold">GDELT:</span> {cl.gdelt_headlines[0]}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>

            {/* SEC EDGAR "Lazy Prices" 10-Q Text Diffs Strip */}
            {Array.isArray(data.supply_chain_bottlenecks.lazy_prices_10q_diffs) &&
              data.supply_chain_bottlenecks.lazy_prices_10q_diffs.length > 0 && (
                <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-4 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/80 pb-2">
                    <div className="flex items-center gap-2 text-xs font-mono">
                      <Sparkles className="w-4 h-4 text-amber-400" />
                      <span className="font-bold text-white uppercase">
                        <MetricTip term="LAZY PRICES">SEC EDGAR 10-Q &ldquo;Lazy Prices&rdquo; Backlog &amp; Pricing-Power Filings</MetricTip>
                      </span>
                      <span className="text-slate-400">
                        ({data.supply_chain_bottlenecks.lazy_prices_10q_diffs.length} confirmed)
                      </span>
                    </div>
                    <a
                      href={buildFinvizUrl(
                        data.supply_chain_bottlenecks.lazy_prices_10q_diffs.map((d: any) => d.ticker)
                      )}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-cyan-950/70 border border-cyan-600/60 text-cyan-200 hover:bg-cyan-900/70 text-[10px] font-mono font-bold transition"
                    >
                      <span>Finviz 10-Q List</span>
                      <ExternalLink className="w-3 h-3" />
                    </a>
                  </div>
                  <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-2.5 text-xs">
                    {data.supply_chain_bottlenecks.lazy_prices_10q_diffs.slice(0, 9).map((d: any) => (
                      <div key={d.rec_key || d.ticker} className="p-2.5 rounded bg-slate-900/75 border border-slate-800 space-y-1">
                        <div className="flex items-center justify-between font-mono text-[11px]">
                          <Link href={`/stock-analysis?ticker=${d.ticker}`} className="font-bold text-cyan-300 hover:underline">
                            ${d.ticker}
                          </Link>
                          <span className="text-slate-400">{d.file_date}</span>
                          <span className="px-1.5 py-0.2 rounded bg-emerald-950 border border-emerald-700/60 text-emerald-300 text-[10px] font-bold">
                            Diff {d.diff_score}
                          </span>
                        </div>
                        <p className="text-[11px] text-slate-300 leading-snug font-sans line-clamp-2">{d.summary}</p>
                        {Array.isArray(d.matched_terms) && d.matched_terms.length > 0 && (
                          <div className="flex flex-wrap gap-1 pt-0.5 font-mono text-[9px]">
                            {d.matched_terms.map((t: string) => (
                              <span key={t} className="px-1 py-0.2 rounded bg-slate-950 border border-slate-700 text-amber-300">
                                {t}
                              </span>
                            ))}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              )}
          </section>
        )}

        {/* TAB 5 EXTRA: CTA TREND+CARRY (12 IBKR MICRO FUTURES) & FACTORWATCH REVISIONS BREADTH */}
        {activeTab === "cta_revisions" && (
          <div className="space-y-5">
            {data?.cta_trend_carry?.markets && (
              <section className="rounded-xl border border-emerald-500/40 bg-[#111827] p-5 space-y-4 shadow-lg">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
                  <div>
                    <span className="text-xs font-mono uppercase px-2.5 py-0.5 rounded bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 font-bold">
                      S6 &bull; 12 IBKR CME Micro Futures &bull; Trend + Roll Carry Engine
                    </span>
                    <h2 className="text-base font-bold text-white mt-1.5">
                      <MetricTip term="CTA TREND">Vol-Normalized Trend</MetricTip>,{" "}
                      <MetricTip term="ROLL CARRY">Annualized Roll Carry</MetricTip> &amp;{" "}
                      <MetricTip term="CHANDELIER STOP">1% Risk Chandelier Sizing ($100k NAV)</MetricTip>
                    </h2>
                  </div>
                </div>
                <div className="overflow-x-auto rounded-lg border border-slate-800">
                  <table className="w-full text-left text-xs font-mono">
                    <thead className="bg-slate-900/90 text-slate-400 border-b border-slate-800">
                      <tr>
                        <th className="py-2 px-3">Micro</th>
                        <th className="py-2 px-3">Proxy</th>
                        <th className="py-2 px-3">Asset Class</th>
                        <th className="py-2 px-3">Trend [-1,+1]</th>
                        <th className="py-2 px-3">Carry Ann %</th>
                        <th className="py-2 px-3">CTA Signal</th>
                        <th className="py-2 px-3">3x ATR Stop</th>
                        <th className="py-2 px-3">Contracts / $100k</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/70">
                      {data.cta_trend_carry.markets.map((m: any) => (
                        <tr key={m.micro_symbol} className="hover:bg-slate-900/50">
                          <td className="py-2 px-3 font-bold text-white">${m.micro_symbol}</td>
                          <td className="py-2 px-3 text-cyan-300">${m.etf_proxy}</td>
                          <td className="py-2 px-3 text-slate-300">{m.asset_class}</td>
                          <td className={`py-2 px-3 font-bold ${Number(m.trend_score ?? 0) >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                            {m.trend_score != null ? `${Number(m.trend_score) >= 0 ? "+" : ""}${m.trend_score}` : "DATA_UNAVAILABLE"}
                          </td>
                          <td className="py-2 px-3">
                            {m.carry_status === "UNAVAILABLE" || m.carry_ann_pct == null ? (
                              <span className="px-1.5 py-0.5 rounded bg-amber-950/60 border border-amber-700/60 text-amber-300 text-[10px]">
                                UNAVAILABLE
                              </span>
                            ) : (
                              <span className="inline-flex items-center gap-1">
                                <span className={Number(m.carry_ann_pct) >= 0 ? "text-emerald-300" : "text-rose-300"}>
                                  {Number(m.carry_ann_pct) >= 0 ? "+" : ""}{m.carry_ann_pct}%
                                </span>
                                {(m.curve_state === "BACKWARDATION" || m.curve_state === "CONTANGO") && (
                                  <span
                                    title={m.carry_source || "Physical Structure #1"}
                                    className={`px-1 py-0.5 rounded text-[9px] font-bold border ${
                                      m.curve_state === "BACKWARDATION"
                                        ? "bg-emerald-950/60 border-emerald-500/50 text-emerald-300"
                                        : "bg-rose-950/60 border-rose-500/50 text-rose-300"
                                    }`}
                                  >
                                    {m.curve_state === "BACKWARDATION" ? "BACK" : "CONT"}
                                  </span>
                                )}
                              </span>
                            )}
                          </td>
                          <td className="py-2 px-3">
                            <span
                              className={`px-2 py-0.5 rounded border text-[10px] font-bold ${
                                String(m.cta_signal).includes("LONG")
                                  ? "bg-emerald-950/70 border-emerald-600/60 text-emerald-300"
                                  : String(m.cta_signal).includes("SHORT")
                                    ? "bg-rose-950/70 border-rose-600/60 text-rose-300"
                                    : "bg-slate-900 border-slate-700 text-slate-400"
                              }`}
                            >
                              {m.cta_signal}
                            </span>
                          </td>
                          <td className="py-2 px-3 text-slate-200">${m.chandelier_stop_3atr ?? "—"}</td>
                          <td className="py-2 px-3 font-bold text-cyan-300">{m.ibkr_micro_contracts_per_100k ?? "—"}x</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            )}

            {data?.revisions_breadth && (
              <section className="rounded-xl border border-cyan-500/35 bg-[#111827] p-5 space-y-4 shadow-lg">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
                  <div>
                    <span className="text-xs font-mono uppercase px-2.5 py-0.5 rounded bg-cyan-500/20 text-cyan-300 border border-cyan-500/40 font-bold">
                      S7 &bull; FactorWatch Point-in-Time Consensus Snapshots (Append-Only DB)
                    </span>
                    <h2 className="text-base font-bold text-white mt-1.5">
                      <MetricTip term="REVISIONS BREADTH">FY1 EPS &amp; Revenue Revisions Breadth</MetricTip>
                    </h2>
                  </div>
                  <span
                    className={`px-3 py-1 rounded-full border text-xs font-mono font-bold ${
                      String(data.revisions_breadth.status || "").startsWith("WARMING_UP")
                        ? "bg-amber-950/80 border-amber-500/60 text-amber-300"
                        : "bg-emerald-950/80 border-emerald-500/60 text-emerald-300"
                    }`}
                  >
                    {data.revisions_breadth.status} ({data.revisions_breadth.tracked_tickers || 0} leaders)
                  </span>
                </div>

                {String(data.revisions_breadth.status || "").startsWith("WARMING_UP") ? (
                  <div className="space-y-3 text-xs font-mono">
                    <div className="p-3 rounded-lg bg-amber-950/25 border border-amber-600/40 text-amber-200">
                      {data.revisions_breadth.note} &mdash; Point-in-time consensus history accumulates automatically via daily Global Refresh (no synthetic backfill).
                    </div>
                    {(data.revisions_breadth.current_day_consensus || []).length > 0 && (
                      <div className="overflow-x-auto rounded-lg border border-slate-800">
                        <table className="w-full text-left text-xs font-mono">
                          <thead className="bg-slate-900/90 text-slate-400 border-b border-slate-800">
                            <tr>
                              <th className="py-2 px-3">Ticker</th>
                              <th className="py-2 px-3">Sector</th>
                              <th className="py-2 px-3">FY1 EPS</th>
                              <th className="py-2 px-3">FY2 EPS</th>
                              <th className="py-2 px-3">FY1 Rev ($B)</th>
                              <th className="py-2 px-3">Analysts</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-slate-800/70">
                            {data.revisions_breadth.current_day_consensus.slice(0, 12).map((c: any) => (
                              <tr key={c.ticker} className="hover:bg-slate-900/50">
                                <td className="py-2 px-3 font-bold text-white">${c.ticker}</td>
                                <td className="py-2 px-3 text-slate-300">{c.sector}</td>
                                <td className="py-2 px-3 text-cyan-300">${c.fy1_eps ?? "—"}</td>
                                <td className="py-2 px-3 text-emerald-300">${c.fy2_eps ?? "—"}</td>
                                <td className="py-2 px-3 text-slate-300">{c.fy1_rev_bn != null ? `$${c.fy1_rev_bn}B` : "—"}</td>
                                <td className="py-2 px-3 text-slate-400">{c.analyst_count}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>
                ) : (
                  <div className="overflow-x-auto rounded-lg border border-slate-800">
                    <table className="w-full text-left text-xs font-mono">
                      <thead className="bg-slate-900/90 text-slate-400 border-b border-slate-800">
                        <tr>
                          <th className="py-2 px-3">GICS Sector</th>
                          <th className="py-2 px-3">Tickers</th>
                          <th className="py-2 px-3">5D Net EPS Breadth</th>
                          <th className="py-2 px-3">5D Net Rev Breadth</th>
                          <th className="py-2 px-3">20D Net EPS Breadth</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/70">
                        {(data.revisions_breadth.sector_breadth || []).map((sb: any) => (
                          <tr key={sb.sector} className="hover:bg-slate-900/50">
                            <td className="py-2 px-3 font-bold text-white">{sb.sector}</td>
                            <td className="py-2 px-3 text-slate-300">{sb.tickers_count}</td>
                            <td className={`py-2 px-3 font-bold ${Number(sb.net_eps_breadth_5d_pct ?? 0) >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                              {sb.net_eps_breadth_5d_pct != null ? `${Number(sb.net_eps_breadth_5d_pct) >= 0 ? "+" : ""}${sb.net_eps_breadth_5d_pct}%` : "—"}
                            </td>
                            <td className="py-2 px-3 text-cyan-300">
                              {sb.net_rev_breadth_5d_pct != null ? `${Number(sb.net_rev_breadth_5d_pct) >= 0 ? "+" : ""}${sb.net_rev_breadth_5d_pct}%` : "—"}
                            </td>
                            <td className="py-2 px-3 text-slate-300">
                              {sb.net_eps_breadth_20d_pct != null ? `${Number(sb.net_eps_breadth_20d_pct) >= 0 ? "+" : ""}${sb.net_eps_breadth_20d_pct}%` : "WARMING_UP"}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
            )}
          </div>
        )}

        {/* TAB 6 EXTRA: PHASE 5B CAPITAL FLOWS, OPTIONS PAIRING & HYDRAULIC SUPER-NODES */}
        {activeTab === "capital_flows_pairing" && (
          <div className="space-y-5">
            <section className="rounded-xl border border-cyan-500/35 bg-[#111827] p-5 space-y-4 shadow-lg">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
                <div>
                  <h2 className="text-base font-bold text-white">
                    4-State Capital Flows Rotation &amp; Index Microstructure Gate
                  </h2>
                  <p className="text-xs text-slate-300 mt-0.5">
                    Fuses Phase 5A 78-ETF flow Z-scores with SPY Dual-Clock Black-Scholes dealer Greeks and Cboe implied correlation to classify the active liquidity regime.
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <Link
                    href="/capital-flows"
                    className="px-3 py-1.5 rounded-lg border border-emerald-500/50 bg-emerald-950/40 text-emerald-200 text-xs font-mono font-bold hover:bg-emerald-900/50 transition"
                  >
                    Inspect 60D Flow Velocity, Eisman Intra-Sector Matrix &amp; Forward Predictions &rarr;
                  </Link>
                  <button
                    type="button"
                    onClick={() => fetchCapitalFlows(true)}
                    disabled={cfLoading}
                    className="px-3 py-1.5 rounded-lg border border-cyan-500/50 bg-cyan-950/50 text-cyan-200 text-xs font-mono font-bold hover:bg-cyan-900/60 transition disabled:opacity-50"
                  >
                    {cfLoading ? "Refreshing..." : "Refresh Pairing"}
                  </button>
                </div>
              </div>

              {!cfRegime ? (
                <div className="text-xs font-mono text-slate-400 p-4 rounded-lg bg-slate-900/60 border border-slate-800">
                  {cfLoading ? "Loading live 14-ETF Options x Flow Pairing & Super-Nodes..." : "DATA_UNAVAILABLE: Click Refresh Pairing to compute snapshot."}
                </div>
              ) : (
                <div className="space-y-4">
                  <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2.5 font-mono text-xs">
                    <div className="p-3 rounded-lg bg-slate-950/80 border border-cyan-500/40">
                      <div className="text-[10px] text-slate-400 uppercase">Rotation Regime</div>
                      <div className="font-bold text-cyan-300 mt-0.5">{String(cfRegime.rotation_regime || "DATA_UNAVAILABLE").replace(/_/g, " ")}</div>
                      <div className="text-[10px] text-slate-500">{cfRegime.mode_code} &bull; {cfRegime.flow_mode}</div>
                    </div>
                    <div className="p-3 rounded-lg bg-slate-950/80 border border-slate-800">
                      <div className="text-[10px] text-slate-400 uppercase"><MetricTip term="NET GEX">SPY Net GEX</MetricTip></div>
                      <div className="font-bold text-white mt-0.5">{cfRegime.index_microstructure_gate?.net_gex_m_per_1pct != null ? `$${cfRegime.index_microstructure_gate.net_gex_m_per_1pct}M` : "N/A"}</div>
                      <div className="text-[10px] text-slate-500">OPEX: {cfRegime.index_microstructure_gate?.days_to_monthly_opex ?? "—"}D</div>
                    </div>
                    <div className="p-3 rounded-lg bg-slate-950/80 border border-slate-800">
                      <div className="text-[10px] text-slate-400 uppercase"><MetricTip term="VEX/CEX">VEX / CEX</MetricTip></div>
                      <div className="font-bold text-white mt-0.5">
                        {cfRegime.index_microstructure_gate?.vex_vanna_exposure ?? "—"} / {cfRegime.index_microstructure_gate?.cex_charm_exposure ?? "—"}
                      </div>
                      <div className="text-[10px] text-slate-500">$M Dealer Hedge</div>
                    </div>
                    <div className="p-3 rounded-lg bg-slate-950/80 border border-slate-800">
                      <div className="text-[10px] text-slate-400 uppercase"><MetricTip term="^COR1M">^COR1M</MetricTip></div>
                      <div className="font-bold text-amber-300 mt-0.5">{cfRegime.index_microstructure_gate?.cor1m ?? "N/A"}</div>
                      <div className="text-[10px] text-slate-500">VIX9D/VIX: {cfRegime.index_microstructure_gate?.vix9d_vix_ratio ?? "—"}</div>
                    </div>
                    <div className="p-3 rounded-lg bg-slate-950/80 border border-slate-800">
                      <div className="text-[10px] text-slate-400 uppercase"><MetricTip term="EOD REBALANCE">Lev EOD Rebal</MetricTip></div>
                      <div className="font-bold text-emerald-300 mt-0.5">{cfRegime.leveraged_eod_rebalance_bn != null ? `$${Number(cfRegime.leveraged_eod_rebalance_bn).toFixed(2)}B` : "N/A"}</div>
                      <div className="text-[10px] text-slate-500">15 Lev/Inv ETFs</div>
                    </div>
                    <div className="p-3 rounded-lg bg-slate-950/80 border border-slate-800">
                      <div className="text-[10px] text-slate-400 uppercase"><MetricTip term="BEAR/BULL FLOW">Bear/Bull Ratio</MetricTip></div>
                      <div className="font-bold text-cyan-300 mt-0.5">{cfRegime.bear_bull_flow_ratio != null ? `${Number(cfRegime.bear_bull_flow_ratio).toFixed(2)}x` : "N/A"}</div>
                      <div className="text-[10px] text-slate-500">SQQQ+SOXS / Bull</div>
                    </div>
                  </div>
                  <p className="text-xs text-slate-300">{cfRegime.plain_english_summary}</p>
                </div>
              )}
            </section>

            {/* 14-ETF OPTIONS x FLOW PAIRING MATRIX */}
            <section className="rounded-xl border border-slate-800 bg-[#111827] p-5 space-y-3">
              <div>
                <h3 className="text-sm font-bold text-white uppercase font-mono">14-ETF Options &times; Flow Pairing Matrix</h3>
                <p className="text-xs text-slate-400 mt-0.5">
                  Pairs each sleeve ETF&apos;s 5D/20D institutional flow Z-score with its 30D implied volatility percentile and 25-delta risk-reversal skew to separate stealth accumulation from crowded exhaustion.
                </p>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs font-mono">
                  <thead className="border-b border-slate-800 text-slate-400 bg-slate-950/50">
                    <tr>
                      <th className="py-2 px-3">ETF</th>
                      <th className="py-2 px-3">Sleeve</th>
                      <th className="py-2 px-3">5D Flow ($M / Z)</th>
                      <th className="py-2 px-3">Prem/Disc %</th>
                      <th className="py-2 px-3">30D IV Pctile</th>
                      <th className="py-2 px-3"><MetricTip term="25D RR">25d Skew</MetricTip></th>
                      <th className="py-2 px-3">Pairing Signal</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60">
                    {(cfRegime?.etf_options_pairings || []).map((e: any) => (
                      <tr key={e.etf_ticker} className="hover:bg-slate-900/60">
                        <td className="py-2 px-3 font-bold text-white">${e.etf_ticker}</td>
                        <td className="py-2 px-3 text-slate-300">{e.sleeve}</td>
                        <td className="py-2 px-3 text-cyan-300">
                          {e.flow_5d_m != null ? `$${Number(e.flow_5d_m).toFixed(1)}M` : "—"} / {e.flow_z_5d != null ? `${Number(e.flow_z_5d) >= 0 ? "+" : ""}${Number(e.flow_z_5d).toFixed(2)}σ` : "—"}
                        </td>
                        <td className="py-2 px-3 text-slate-300">{e.premium_discount_pct != null ? `${Number(e.premium_discount_pct).toFixed(2)}%` : "—"}</td>
                        <td className="py-2 px-3 text-slate-300">{e.iv30_pctile != null ? `${Number(e.iv30_pctile).toFixed(0)}%` : "—"}</td>
                        <td className="py-2 px-3 text-amber-300">{e.rr_25d_skew != null ? `${Number(e.rr_25d_skew) >= 0 ? "+" : ""}${Number(e.rr_25d_skew).toFixed(2)}` : "—"}</td>
                        <td className="py-2 px-3">
                          <span className={`px-2 py-0.5 rounded border text-[10px] font-bold ${
                            e.pairing_signal === "STEALTH_ACCUMULATION"
                              ? "bg-emerald-950/60 border-emerald-500/50 text-emerald-300"
                              : e.pairing_signal === "FORCED_DISTRIBUTION" || e.pairing_signal === "CROWDED_EXHAUSTION"
                                ? "bg-rose-950/60 border-rose-500/50 text-rose-300"
                                : e.pairing_signal === "HEDGED_CAPITULATION"
                                  ? "bg-amber-950/60 border-amber-500/50 text-amber-300"
                                  : "bg-slate-900 border-slate-700 text-slate-300"
                          }`}>
                            {e.pairing_signal}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>

            {/* HYDRAULIC SUPER-NODES & PFE LEADERBOARD */}
            <section className="rounded-xl border border-slate-800 bg-[#111827] p-5 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-sm font-bold text-white uppercase font-mono">Hydraulic Super-Nodes &amp; PFE Leaderboard</h3>
                  <p className="text-xs text-slate-400 mt-0.5">
                    Ranks multi-ETF overlapping stocks by Passive Flow Elasticity (% ADV), free-float crowding, stock-vs-ETF IV dispersion, and IBKR borrow-gated conviction score.
                  </p>
                </div>
                <div className="flex items-center gap-1.5 font-mono text-xs">
                  {["ALL", "GROWTH", "CYCLICAL", "SAFETY"].map((bk) => (
                    <button
                      key={bk}
                      type="button"
                      onClick={() => setCfBucketFilter(bk)}
                      className={`px-2.5 py-1 rounded border font-bold ${
                        cfBucketFilter === bk ? "bg-cyan-600 border-cyan-400 text-white" : "bg-slate-900 border-slate-700 text-slate-300"
                      }`}
                    >
                      {bk}
                    </button>
                  ))}
                </div>
              </div>

              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs font-mono">
                  <thead className="border-b border-slate-800 text-slate-400 bg-slate-950/50">
                    <tr>
                      <th className="py-2 px-3">Ticker</th>
                      <th className="py-2 px-3">Bucket</th>
                      <th className="py-2 px-3">Overlap (&ge;2%)</th>
                      <th className="py-2 px-3"><MetricTip term="PFE">PFE 5D (% ADV)</MetricTip></th>
                      <th className="py-2 px-3"><MetricTip term="CROWD RATIO">Crowd % Float</MetricTip></th>
                      <th className="py-2 px-3"><MetricTip term="IV DISPERSION">IV Disp vs ETF</MetricTip></th>
                      <th className="py-2 px-3">IBKR Borrow %</th>
                      <th className="py-2 px-3">Score</th>
                      <th className="py-2 px-3">IBKR Structure</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60">
                    {[
                      ...(cfSuperNodes?.super_nodes || []),
                      ...(cfSuperNodes?.pfe_leaders || []).filter(
                        (p: any) => !(cfSuperNodes?.super_nodes || []).some((s: any) => s.ticker === p.ticker)
                      ),
                    ]
                      .filter((r: any) => cfBucketFilter === "ALL" || String(r.eisman_bucket || "").toUpperCase() === cfBucketFilter)
                      .map((r: any) => (
                        <tr key={r.ticker} className="hover:bg-slate-900/60">
                          <td className="py-2 px-3">
                            <Link href={`/stock-xray?ticker=${r.ticker}`} className="font-bold text-cyan-300 hover:underline">
                              ${r.ticker}
                            </Link>
                          </td>
                          <td className="py-2 px-3 text-slate-300">{r.eisman_bucket}</td>
                          <td className="py-2 px-3 text-slate-200">{r.overlap_count_2pct} ({r.holding_etf_count} tot)</td>
                          <td className="py-2 px-3 text-emerald-300 font-bold">{r.pfe_5d_pct_adv != null ? `${Number(r.pfe_5d_pct_adv).toFixed(2)}%` : "—"}</td>
                          <td className="py-2 px-3 text-amber-300">{r.crowd_ratio_pct != null ? `${Number(r.crowd_ratio_pct).toFixed(1)}%` : "—"}</td>
                          <td className="py-2 px-3 text-slate-200">{r.iv_dispersion_pts != null ? `${Number(r.iv_dispersion_pts) >= 0 ? "+" : ""}${Number(r.iv_dispersion_pts).toFixed(1)} pts` : "—"}</td>
                          <td className="py-2 px-3 text-slate-300">{r.ibkr_borrow_fee_pct != null ? `${Number(r.ibkr_borrow_fee_pct).toFixed(2)}%` : "—"}</td>
                          <td className="py-2 px-3 font-bold text-white">{r.pairing_score ?? "—"}</td>
                          <td className="py-2 px-3 text-cyan-200 font-sans">{r.ibkr_structure || "—"}</td>
                        </tr>
                      ))}
                  </tbody>
                </table>
              </div>

              {cfRegime && (
                <div className="rounded-lg border border-slate-800 bg-slate-950/75 p-3 text-xs space-y-1">
                  <div className="text-cyan-300 font-mono">
                    <strong>Actionable Verdict:</strong>{" "}
                    <span className="text-slate-200 font-sans">{cfRegime.actionable_verdict}</span>
                  </div>
                  <div className="text-emerald-300 font-mono">
                    <strong>Where &amp; What to Look Next (Next Trade Advisor):</strong>
                    <ul className="list-disc list-inside text-slate-300 font-sans mt-1 space-y-0.5">
                      {(cfRegime.next_trade_advisor || []).map((ln: string, i: number) => (
                        <li key={i}>{ln}</li>
                      ))}
                    </ul>
                  </div>
                </div>
              )}
            </section>
          </div>
        )}

        {/* DISCOVERED SCORECARDS GRID (EXACT /trade-ideas CARD LAYOUT) */}
        {activeTab !== "capital_flows_pairing" && (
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
            {filteredList.length > 0 && (
              <a
                href={buildFinvizUrl(filteredList.map((i) => i.raw_ticker || extractFirstTicker(i.ticker)))}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-cyan-950/60 border border-cyan-600/60 text-cyan-200 hover:bg-cyan-900/70 hover:text-white text-xs font-mono font-bold transition"
                title="Open current filtered tickers in Finviz"
              >
                <span>Open Filtered in Finviz ({filteredList.length})</span>
                <ExternalLink className="w-3.5 h-3.5" />
              </a>
            )}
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
        )}

        {/* BOTTOM-OF-SECTION PLAIN-ENGLISH VERDICT & NEXT TRADE ADVISOR */}
        {activeTab !== "capital_flows_pairing" && renderSectionAdvisor(activeTab)}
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
