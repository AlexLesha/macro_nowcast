"use client";

import React, { useState, useEffect, useCallback } from "react";
import Link from "next/link";
import {
  ResponsiveContainer,
  LineChart,
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
  ReferenceLine,
} from "recharts";
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  Compass,
  Database,
  Eye,
  GitBranch,
  Info,
  Layers,
  RefreshCw,
  ShieldCheck,
  TrendingUp,
  Zap,
} from "lucide-react";
import { getApiUrl } from "@/lib/api";
import { MetricTip } from "@/components/FinancialTooltip";
import { GlobalMacroRibbon } from "@/components/GlobalMacroRibbon";

interface AdvisorBlock {
  plain_english_summary: string;
  what_changes_mean: string;
  actionable_verdict: string;
  next_trade_advisor: {
    look_next: string;
    correlated_confirmation: string;
    causation_channel: string;
    actionable_setup: string;
  };
}

function ScorecardAdvisorPanel({ advisor }: { advisor?: AdvisorBlock | null }) {
  if (!advisor) return null;
  const nta = advisor.next_trade_advisor || ({} as AdvisorBlock["next_trade_advisor"]);

  return (
    <div className="mt-4 pt-3 border-t border-slate-800/90 space-y-2.5 text-xs">
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-2.5">
        <div className="rounded-lg bg-slate-900/70 border border-slate-800 p-3 space-y-1">
          <div className="flex items-center gap-1.5 font-mono font-bold uppercase text-cyan-400">
            <Info className="h-3.5 w-3.5 shrink-0" />
            <span>In Plain English &amp; What Changes Mean</span>
          </div>
          <p className="text-slate-300 leading-relaxed">{advisor.plain_english_summary}</p>
          <p className="text-slate-400 leading-relaxed pt-0.5">{advisor.what_changes_mean}</p>
        </div>

        <div className="rounded-lg bg-gradient-to-br from-emerald-950/30 via-slate-900/80 to-cyan-950/30 border border-emerald-700/40 p-3 space-y-1">
          <div className="flex items-center gap-1.5 font-mono font-bold uppercase text-emerald-300">
            <ShieldCheck className="h-3.5 w-3.5 shrink-0" />
            <span>Plain-English Actionable Verdict</span>
          </div>
          <p className="text-slate-200 leading-relaxed font-medium">{advisor.actionable_verdict}</p>
        </div>
      </div>

      <div className="rounded-lg bg-[#080d18] border border-amber-500/30 p-3">
        <div className="flex items-center gap-1.5 font-mono font-bold uppercase text-amber-300 mb-1.5">
          <Eye className="h-3.5 w-3.5 shrink-0" />
          <span>Next Trade Advisor &bull; Where to Look &amp; Causation Channel</span>
        </div>
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-2.5 text-xs">
          <div>
            <span className="text-slate-500 font-mono uppercase block">Look Next</span>
            <span className="text-slate-200">{nta.look_next}</span>
          </div>
          <div>
            <span className="text-slate-500 font-mono uppercase block">Correlated Confirmation</span>
            <span className="text-cyan-300">{nta.correlated_confirmation}</span>
          </div>
          <div>
            <span className="text-slate-500 font-mono uppercase block">Causation Channel</span>
            <span className="text-slate-300">{nta.causation_channel}</span>
          </div>
          <div>
            <span className="text-slate-500 font-mono uppercase block">Actionable Setup</span>
            <span className="text-emerald-300 font-semibold">{nta.actionable_setup}</span>
          </div>
        </div>
      </div>
    </div>
  );
}

const STAGE_STYLE: Record<string, string> = {
  BULLISH_LEADING: "border-emerald-600/50 bg-emerald-950/20 text-emerald-300",
  NEUTRAL_MIXED: "border-cyan-700/40 bg-slate-900/70 text-cyan-300",
  CAUTIOUS_LEADING: "border-amber-600/50 bg-amber-950/20 text-amber-300",
  STRESS_WARNING: "border-rose-600/60 bg-rose-950/25 text-rose-300",
};

export default function CrossAssetAlphaPage() {
  const [data, setData] = useState<any>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [refreshing, setRefreshing] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [gapFilter, setGapFilter] = useState<"ALL" | "ACTIONABLE" | "REGIME_BREAK">("ALL");

  const loadData = useCallback(async (force: boolean = false) => {
    if (force) setRefreshing(true);
    setErrorMsg(null);
    try {
      const url = getApiUrl(`/api/v1/cross-asset-alpha${force ? "?force=true" : ""}`);
      const res = await fetch(url, { cache: "no-store" });
      if (!res.ok) {
        let detail = "";
        try {
          const txt = await res.text();
          if (txt) {
            try {
              const p = JSON.parse(txt);
              detail = p?.detail || p?.message || txt;
            } catch {
              detail = txt;
            }
          }
        } catch {
          // ignore
        }
        throw new Error(`HTTP ${res.status}${detail ? ` — ${detail}` : ""}`);
      }
      const json = await res.json();
      setData(json);
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to load Cross-Asset Alpha telemetry");
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    loadData(false);
    const onGlobalRefresh = () => loadData(false);
    window.addEventListener("macro-nowcast-global-refresh", onGlobalRefresh);
    return () => window.removeEventListener("macro-nowcast-global-refresh", onGlobalRefresh);
  }, [loadData]);

  const gms = data?.global_macro_context || {};
  const pca = data?.who_is_lying_pca || {};
  const waterfall6 = data?.waterfall_6_stage || {};
  const spillover = data?.spillover_leadership || {};
  const gapMatrix: any[] = data?.fair_value_gap_matrix || [];
  const gapSummary = data?.fair_value_gap_summary || {};
  const sc1 = data?.scorecard_1_stock_bond_hedge_matrix || {};
  const sc2 = data?.scorecard_2_leading_canaries || {};
  const sc3 = data?.scorecard_3_synthetic_fci || {};
  const sc4 = data?.scorecard_4_options_hedging_efficiency || {};
  const sc5 = data?.scorecard_5_transmission_cascade || {};
  const dbTiers = data?.db_tiers || {};

  const actionableRows = gapMatrix.filter(
    (r) => r.regime_status === "ACTIONABLE_GAP_LONG" || r.regime_status === "ACTIONABLE_GAP_SHORT"
  );
  const regimeBreakRows = gapMatrix.filter((r) => r.regime_status === "REGIME_BREAK_IGNORE");
  const filteredGapRows =
    gapFilter === "ACTIONABLE"
      ? actionableRows
      : gapFilter === "REGIME_BREAK"
        ? regimeBreakRows
        : gapMatrix;

  const renderDivergenceBar = (val: number) => {
    const pct = Math.min(50, (Math.abs(val) / 3.0) * 50);
    const isPos = val >= 0;
    return (
      <div className="relative h-2 rounded-full bg-slate-800 overflow-hidden w-full">
        <div className="absolute left-1/2 top-0 bottom-0 w-px bg-slate-500/70" />
        <div
          className={`absolute top-0 bottom-0 rounded-full ${isPos ? "bg-emerald-400" : "bg-rose-400"}`}
          style={{
            left: isPos ? "50%" : `${50 - pct}%`,
            width: `${pct}%`,
          }}
        />
      </div>
    );
  };

  return (
    <div className="min-h-screen bg-[#090D16] text-slate-100">
      <div className="max-w-7xl mx-auto px-4 md:px-6 py-5 space-y-6">
        <GlobalMacroRibbon compact />
        {/* TOP PROJECT-GLOBAL MACRO ALIGNMENT HEADER */}
        <section className="rounded-xl border border-slate-800 bg-[#111827] p-5 shadow-xl space-y-4">
          <div className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-800/80 pb-4">
            <div>
              <div className="flex items-center gap-2 text-cyan-400 text-xs font-mono uppercase tracking-wider font-semibold">
                <Compass className="h-4 w-4" />
                <span>Cross-Asset Leading Alpha, Transmission &amp; Hedging Command Center</span>
              </div>
              <h1 className="text-xl sm:text-2xl font-black text-white mt-1">
                Leading Macro Transmission, Carry Canaries &amp; Optimal Convexity Hedges
              </h1>
              <p className="text-xs text-slate-400 mt-1 max-w-3xl">
                Synthesizes strictly leading &amp; coincident market plumbing (zero lagging GDP/CPI reliance) using 4-Tier Neon PostgreSQL caching: 2010–2025 permanent correlation archive, 30D empirical priors, 6H leading strip, and live Global Macro + Options DB tables.
              </p>
            </div>

            <div className="flex flex-col items-end gap-2">
              <div className="flex items-center gap-2">
                <span className="px-2.5 py-1 rounded bg-slate-900 border border-slate-800 text-xs font-mono text-slate-300 flex items-center gap-1.5">
                  <Database className="h-3.5 w-3.5 text-cyan-400" />
                  <span>{data?._cache_tier || "postgres"} &bull; {dbTiers.tier0_archive_rows || 0}d Archive</span>
                </span>
                <button
                  onClick={() => loadData(true)}
                  disabled={refreshing}
                  className="flex items-center gap-1.5 px-3 py-1.5 rounded bg-cyan-600/30 hover:bg-cyan-600/50 border border-cyan-400/50 text-cyan-200 text-xs font-mono font-semibold transition disabled:opacity-50"
                >
                  <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
                  <span>{refreshing ? "Refreshing..." : "Refresh Live Strip"}</span>
                </button>
              </div>
              {data?.as_of_utc && (
                <span className="text-xs font-mono text-slate-500">
                  As of: {new Date(data.as_of_utc).toLocaleString()} ({data.elapsed_seconds}s)
                </span>
              )}
            </div>
          </div>

          {/* Unified Alignment Strip */}
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3 text-xs font-mono">
            <div className="p-2.5 rounded-lg bg-slate-900/70 border border-slate-800">
              <span className="text-slate-400 block">Global Regime</span>
              <span className="text-cyan-300 font-bold text-sm">
                {gms.active_regime_label || "..."} &bull; {gms.hedgeye_monthly_quad || "..."}
              </span>
            </div>
            <div className="p-2.5 rounded-lg bg-slate-900/70 border border-slate-800">
              <span className="text-slate-400 block">
                <MetricTip term="NET LIQUIDITY">Net Liq 4W RoC</MetricTip>
              </span>
              <span className={`font-bold text-sm ${(gms.net_liquidity_4w_roc_bn || 0) >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                {gms.net_liquidity_4w_roc_bn !== undefined ? `${gms.net_liquidity_4w_roc_bn > 0 ? "+" : ""}${gms.net_liquidity_4w_roc_bn}B` : "..."}
              </span>
            </div>
            <div className="p-2.5 rounded-lg bg-slate-900/70 border border-slate-800">
              <span className="text-slate-400 block">
                <MetricTip term="STOCK_BOND_CORR">63D Corr(SPY,TLT)</MetricTip>
              </span>
              <span className={`font-bold text-sm ${(sc1.corr_spy_tlt_63d || 0) > 0.2 ? "text-rose-400" : "text-emerald-400"}`}>
                {sc1.corr_spy_tlt_63d !== undefined ? `${sc1.corr_spy_tlt_63d > 0 ? "+" : ""}${sc1.corr_spy_tlt_63d}` : "..."}
              </span>
            </div>
            <div className="p-2.5 rounded-lg bg-slate-900/70 border border-slate-800">
              <span className="text-slate-400 block">
                <MetricTip term="SYNTHETIC_FCI">Leading FCI</MetricTip>
              </span>
              <span className={`font-bold text-sm ${(sc3.fci_score_0_100 || 50) >= 55 ? "text-emerald-400" : (sc3.fci_score_0_100 || 50) <= 45 ? "text-rose-400" : "text-amber-300"}`}>
                {sc3.fci_score_0_100 ?? "..."}/100
              </span>
            </div>
            <div className="p-2.5 rounded-lg bg-slate-900/70 border border-slate-800">
              <span className="text-slate-400 block">Canary Score</span>
              <span className={`font-bold text-sm ${(sc2.canary_composite_score || 50) >= 55 ? "text-emerald-400" : "text-amber-300"}`}>
                {sc2.canary_composite_score ?? "..."}/100
              </span>
            </div>
            <div className="p-2.5 rounded-lg bg-slate-900/70 border border-slate-800">
              <span className="text-slate-400 block">
                <MetricTip term="TRANSMISSION_CASCADE">Cascade Score</MetricTip>
              </span>
              <span className="text-cyan-300 font-bold text-sm">
                {sc5.cascade_composite_score ?? "..."}/100
              </span>
            </div>
          </div>

          {sc2.tape_divergence_alert && (
            <div className="flex items-center gap-2.5 px-3.5 py-2.5 rounded-lg bg-rose-950/40 border border-rose-500/40 text-xs text-rose-200 font-mono">
              <AlertTriangle className="h-4 w-4 text-rose-400 shrink-0" />
              <span>{sc2.divergence_summary}</span>
            </div>
          )}

          {errorMsg && (
            <div className="px-3.5 py-2 rounded-lg bg-rose-950/40 border border-rose-700/50 text-xs text-rose-300 font-mono">
              Error loading data: {errorMsg}
            </div>
          )}
        </section>

        {loading && !data ? (
          <div className="rounded-xl border border-slate-800 bg-[#111827] p-8 text-center text-sm font-mono text-slate-400">
            Hydrating Cross-Asset 4-Tier Postgres Cache &amp; Running Leading Frameworks...
          </div>
        ) : (
          <>
            {/* TOP STRIP (OPTION C): "WHO IS LYING?" LATENT-FACTOR MATRIX */}
            {Array.isArray(pca.groups) && pca.groups.length > 0 && (
              <section className="rounded-xl border border-indigo-500/40 bg-[#111827] p-5 space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
                  <div>
                    <div className="flex items-center gap-2">
                      <Activity className="h-4 w-4 text-amber-400" />
                      <h2 className="text-base font-bold text-white">
                        1. &ldquo;Who Is Lying?&rdquo; <MetricTip term="PCA">Latent-Factor Matrix</MetricTip> (
                        <MetricTip term="IMPLIED_GROWTH">Implied Growth / Inflation / Liquidity</MetricTip>)
                      </h2>
                    </div>
                    <p className="text-xs text-slate-400 mt-1 font-mono">{pca.diagnosis_headline}</p>
                  </div>
                  <div className="flex flex-wrap items-center gap-2 text-xs font-mono">
                    <span className="px-2.5 py-1 rounded bg-slate-900 border border-slate-700 text-cyan-300">
                      <MetricTip term="DISPERSION">Dispersion</MetricTip>: <strong>{pca.dispersion_sigma}σ</strong>
                    </span>
                    {pca.lying_asset_class ? (
                      <span className="px-2.5 py-1 rounded bg-amber-950/70 border border-amber-500/60 text-amber-300 font-bold">
                        OUTLIER / LYING: {pca.lying_asset_class} ({pca.max_deviation_sigma}σ)
                      </span>
                    ) : (
                      <span className="px-2.5 py-1 rounded bg-emerald-950/60 border border-emerald-700/50 text-emerald-300 font-bold">
                        CROSS-ASSET ALIGNED
                      </span>
                    )}
                  </div>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3 text-xs font-mono">
                  {pca.groups.map((grp: any) => (
                    <div
                      key={grp.group}
                      className={`rounded-lg border p-3.5 space-y-2.5 ${
                        grp.is_outlier
                          ? "border-amber-500/70 bg-amber-950/20 shadow-md shadow-amber-950/30"
                          : "border-slate-800 bg-slate-900/75"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-1">
                        <span className="font-bold text-white text-sm">{grp.group}</span>
                        {grp.is_outlier ? (
                          <span className="px-1.5 py-0.5 rounded bg-rose-950/80 border border-rose-500/60 text-rose-300 text-[10px] font-bold">
                            OUTLIER / LYING
                          </span>
                        ) : (
                          <span className="px-1.5 py-0.5 rounded bg-slate-950 border border-slate-700 text-slate-400 text-[10px]">
                            {grp.deviation_from_peers_z > 0 ? "+" : ""}
                            {grp.deviation_from_peers_z}σ
                          </span>
                        )}
                      </div>
                      <div className="text-[10px] text-slate-400 truncate" title={grp.proxies}>
                        {grp.proxies}
                      </div>

                      <div className="space-y-2">
                        <div>
                          <div className="flex justify-between text-[11px] mb-0.5">
                            <span className="text-slate-400">Growth</span>
                            <span className={grp.implied_growth_z >= 0 ? "text-emerald-300 font-bold" : "text-rose-300 font-bold"}>
                              {grp.implied_growth_z > 0 ? "+" : ""}{grp.implied_growth_z}σ
                            </span>
                          </div>
                          {renderDivergenceBar(Number(grp.implied_growth_z || 0))}
                        </div>
                        <div>
                          <div className="flex justify-between text-[11px] mb-0.5">
                            <span className="text-slate-400">Inflation</span>
                            <span className={grp.implied_inflation_z >= 0 ? "text-amber-300 font-bold" : "text-cyan-300 font-bold"}>
                              {grp.implied_inflation_z > 0 ? "+" : ""}{grp.implied_inflation_z}σ
                            </span>
                          </div>
                          {renderDivergenceBar(Number(grp.implied_inflation_z || 0))}
                        </div>
                        <div>
                          <div className="flex justify-between text-[11px] mb-0.5">
                            <span className="text-slate-400">Liquidity</span>
                            <span className={grp.implied_liquidity_z >= 0 ? "text-emerald-300 font-bold" : "text-rose-300 font-bold"}>
                              {grp.implied_liquidity_z > 0 ? "+" : ""}{grp.implied_liquidity_z}σ
                            </span>
                          </div>
                          {renderDivergenceBar(Number(grp.implied_liquidity_z || 0))}
                        </div>
                      </div>
                    </div>
                  ))}
                </div>

                <ScorecardAdvisorPanel advisor={pca.advisor_block} />
              </section>
            )}

            {/* SECTION 2: 6-STAGE CAUSAL WATERFALL & DIEBOLD-YILMAZ SPILLOVER LEADERSHIP */}
            <section className="rounded-xl border border-slate-800 bg-[#111827] p-5 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
                <div className="flex items-center gap-2">
                  <GitBranch className="h-4 w-4 text-cyan-400" />
                  <h2 className="text-base font-bold text-white">
                    2. <MetricTip term="TRANSMISSION_CASCADE">6-Stage Causal Waterfall</MetricTip> &amp;{" "}
                    <MetricTip term="DIEBOLD_YILMAZ">Diebold&ndash;Yilmaz Spillover</MetricTip>
                  </h2>
                </div>
                <div className="flex flex-wrap items-center gap-2 text-xs font-mono">
                  <span className="px-2.5 py-1 rounded bg-slate-900 border border-slate-700 text-cyan-300">
                    Composite: <strong>{sc5.cascade_composite_score}/100</strong>
                  </span>
                  <span className="px-2.5 py-1 rounded bg-slate-900 border border-slate-700 text-slate-300">
                    Lead &minus; Tape: <strong>{sc5.leading_minus_tape_spread > 0 ? `+${sc5.leading_minus_tape_spread}` : sc5.leading_minus_tape_spread} pts</strong>
                  </span>
                </div>
              </div>

              {/* Stalled Waterfall Alert Connector */}
              {waterfall6.stalled_gap_alert && (
                <div className="rounded-lg border border-amber-500/60 bg-amber-950/30 px-4 py-2.5 flex flex-wrap items-center justify-between gap-2 text-xs font-mono text-amber-200 shadow-sm shadow-amber-500/20">
                  <div className="flex items-center gap-2">
                    <Zap className="h-4 w-4 text-amber-400 animate-pulse shrink-0" />
                    <span>
                      <strong className="text-amber-300">STALLED GAP &rarr; FOLLOW-THROUGH PENDING:</strong>{" "}
                      {waterfall6.predicted_follow_through_direction} ({waterfall6.stalled_connector_stage})
                    </span>
                  </div>
                  <span className="px-2 py-0.5 rounded bg-slate-950 border border-amber-700/60 text-amber-300">
                    Lag Window: {waterfall6.historical_lag_window}
                  </span>
                </div>
              )}

              {/* 6-Stage Horizontal Causal Grid */}
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6 gap-2.5">
                {(waterfall6.stages || sc5.stages || []).map((st: any) => (
                  <div
                    key={st.stage_num}
                    className={`rounded-lg border p-3 space-y-2 ${STAGE_STYLE[st.status] || STAGE_STYLE.NEUTRAL_MIXED}`}
                  >
                    <div className="flex items-center justify-between gap-1">
                      <span className="text-[11px] font-mono font-bold uppercase leading-tight">{st.title}</span>
                      <span className="text-[11px] font-mono font-black px-1.5 py-0.5 rounded bg-slate-950/80 border border-slate-700 shrink-0">
                        {st.score_0_100}
                      </span>
                    </div>
                    <div className="flex items-center justify-between text-[10px] font-mono text-slate-400">
                      <span>{st.lag_window || "Live"}</span>
                      {st.impulse_20d_z !== undefined && (
                        <span className={Number(st.impulse_20d_z) >= 0 ? "text-emerald-300 font-bold" : "text-rose-300 font-bold"}>
                          20D: {st.impulse_20d_z > 0 ? "+" : ""}{st.impulse_20d_z}σ
                        </span>
                      )}
                    </div>
                    <div className="space-y-1 text-[11px] font-mono text-slate-200">
                      {(st.key_metrics || []).map((km: string, idx: number) => (
                        <div key={idx} className="flex items-center gap-1 truncate">
                          <ArrowRight className="h-3 w-3 text-cyan-400 shrink-0" />
                          <span className="truncate">{km}</span>
                        </div>
                      ))}
                    </div>
                  </div>
                ))}
              </div>

              {/* Compact Diebold-Yilmaz Spillover Leadership Strip */}
              <div className="rounded-lg border border-slate-800 bg-slate-950/75 p-3.5 space-y-2.5 text-xs font-mono">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-3">
                    <span className="text-cyan-300 font-bold">
                      <MetricTip term="SPILLOVER">Systemic Connectedness</MetricTip>:{" "}
                      <span className="text-white">{spillover.systemic_connectedness_pct ?? "--"}%</span>{" "}
                      <span
                        className={`ml-1 px-1.5 py-0.2 rounded text-[10px] border ${
                          spillover.connectedness_regime === "SYSTEMIC_RISK"
                            ? "bg-rose-950 border-rose-600 text-rose-300"
                            : spillover.connectedness_regime === "SEGMENTED"
                              ? "bg-emerald-950 border-emerald-700 text-emerald-300"
                              : "bg-amber-950 border-amber-700 text-amber-300"
                        }`}
                      >
                        {spillover.connectedness_regime === "SEGMENTED"
                          ? "SEGMENTED (<50%)"
                          : spillover.connectedness_regime === "SYSTEMIC_RISK"
                            ? "SYSTEMIC RISK (>75%)"
                            : "ELEVATED (50-75%)"}
                      </span>
                    </span>
                    <span className="text-slate-300">
                      Net Shock Transmitter: <strong className="text-amber-300">{spillover.net_shock_transmitter || "--"}</strong>
                    </span>
                    <span className="text-slate-300">
                      Top Receivers:{" "}
                      <strong className="text-cyan-300">{(spillover.top_net_receivers || []).join(", ") || "--"}</strong>
                    </span>
                  </div>
                  <span className="text-[11px] text-slate-500">Rolling {spillover.window_days || 126}D VAR(2) FEVD</span>
                </div>
                {Array.isArray(spillover.proxy_nodes) && spillover.proxy_nodes.length > 0 && (
                  <div className="flex flex-wrap items-center gap-2 pt-1">
                    {spillover.proxy_nodes.map((nd: any) => (
                      <span
                        key={nd.ticker}
                        className={`px-2 py-0.5 rounded border text-[11px] ${
                          nd.net_spillover_pct >= 0
                            ? "bg-amber-950/50 border-amber-700/60 text-amber-200"
                            : "bg-slate-900 border-slate-700 text-slate-300"
                        }`}
                      >
                        {nd.ticker}: {nd.net_spillover_pct > 0 ? "+" : ""}{nd.net_spillover_pct}% ({nd.role})
                      </span>
                    ))}
                  </div>
                )}
              </div>

              {/* Master 3-Card Trade Advisor Queue */}
              <div className="grid grid-cols-1 lg:grid-cols-3 gap-3">
                {(sc5.master_trade_advisor_queue || []).map((item: any, idx: number) => (
                  <div key={idx} className="rounded-lg bg-slate-900/75 border border-slate-800 p-3.5 space-y-1.5 text-xs">
                    <div className="flex items-center justify-between">
                      <span className="font-mono text-cyan-400 font-bold uppercase">{item.role}</span>
                      <span className="font-mono text-slate-400">{item.horizon}</span>
                    </div>
                    <div className="text-sm font-bold text-white">{item.trade_title}</div>
                    <p className="text-slate-300"><strong className="text-slate-400">Driver:</strong> {item.causal_driver}</p>
                    <p className="text-emerald-300"><strong className="text-slate-400">Confirm With:</strong> {item.confirming_asset}</p>
                    <p className="text-rose-300"><strong className="text-slate-400">Invalidation:</strong> {item.invalidation}</p>
                  </div>
                ))}
              </div>

              <ScorecardAdvisorPanel advisor={sc5.advisor_block} />
            </section>

            {/* SECTION 3 (OPTION A CORE): CROSS-ASSET FAIR-VALUE DISLOCATION & CATCH-UP MATRIX */}
            <section className="rounded-xl border border-cyan-500/40 bg-[#111827] p-5 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-3">
                <div>
                  <div className="flex items-center gap-2">
                    <TrendingUp className="h-4 w-4 text-emerald-400" />
                    <h2 className="text-base font-bold text-white">
                      3. Cross-Asset <MetricTip term="FAIR_VALUE_GAP">Fair-Value Dislocation</MetricTip> &amp; Catch-Up Matrix (Strict{" "}
                      <MetricTip term="R_SQUARED">R&sup2; &ge; 0.55</MetricTip> Gate)
                    </h2>
                  </div>
                  <p className="text-xs text-slate-400 mt-1 font-mono">
                    Rolling 126D Ridge Regression vs orthogonal macro factors + CFTC 156W Velocity &amp; OPEX Release Valve. Qualifying setups auto-feed{" "}
                    <Link href="/trade-ideas-2" className="text-cyan-300 hover:underline">/trade-ideas-2 (S5)</Link>.
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-1.5 text-xs font-mono">
                  <button
                    onClick={() => setGapFilter("ALL")}
                    className={`px-2.5 py-1 rounded border transition ${
                      gapFilter === "ALL"
                        ? "bg-blue-600 border-blue-400 text-white font-bold"
                        : "bg-slate-900 border-slate-700 text-slate-300 hover:bg-slate-800"
                    }`}
                  >
                    All ({gapMatrix.length})
                  </button>
                  <button
                    onClick={() => setGapFilter("ACTIONABLE")}
                    className={`px-2.5 py-1 rounded border transition ${
                      gapFilter === "ACTIONABLE"
                        ? "bg-emerald-600 border-emerald-400 text-white font-bold"
                        : "bg-slate-900 border-slate-700 text-emerald-300 hover:bg-slate-800"
                    }`}
                  >
                    Actionable Gaps (|Z|&ge;1.5 &amp; R&sup2;&ge;0.55) ({actionableRows.length})
                  </button>
                  <button
                    onClick={() => setGapFilter("REGIME_BREAK")}
                    className={`px-2.5 py-1 rounded border transition ${
                      gapFilter === "REGIME_BREAK"
                        ? "bg-amber-600 border-amber-400 text-white font-bold"
                        : "bg-slate-900 border-slate-700 text-amber-300 hover:bg-slate-800"
                    }`}
                  >
                    Regime Breaks (R&sup2;&lt;0.45) ({regimeBreakRows.length})
                  </button>
                </div>
              </div>

              <div className="overflow-x-auto border border-slate-800 rounded-lg">
                <table className="w-full text-left text-xs font-mono">
                  <thead className="bg-slate-900 text-slate-400 border-b border-slate-800">
                    <tr>
                      <th className="py-2.5 px-3">Asset</th>
                      <th className="py-2.5 px-3">Spot vs Fair Value</th>
                      <th className="py-2.5 px-3">Gap (σ)</th>
                      <th className="py-2.5 px-3">Model R&sup2;</th>
                      <th className="py-2.5 px-3">Top Cross-Asset Drivers</th>
                      <th className="py-2.5 px-3"><MetricTip term="CFTC_VEL">CFTC COT (156W + 4W Vel)</MetricTip></th>
                      <th className="py-2.5 px-3">OPEX / Options Valve</th>
                      <th className="py-2.5 px-3">Status Badge</th>
                      <th className="py-2.5 px-3">Action</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60">
                    {filteredGapRows.map((row: any) => {
                      const isActionable =
                        row.regime_status === "ACTIONABLE_GAP_LONG" || row.regime_status === "ACTIONABLE_GAP_SHORT";
                      const isRegimeBreak = row.regime_status === "REGIME_BREAK_IGNORE";
                      return (
                        <tr
                          key={row.ticker}
                          className={`hover:bg-slate-800/40 ${isRegimeBreak ? "bg-slate-950/60 opacity-85" : ""}`}
                        >
                          <td className="py-2.5 px-3 font-bold text-white">
                            <Link href={`/stock-analysis?ticker=${row.ticker}`} className="hover:text-cyan-300">
                              ${row.ticker}
                            </Link>
                          </td>
                          <td className="py-2.5 px-3 text-slate-200">
                            ${row.actual_price} &rarr; <strong className="text-cyan-300">${row.fair_value_price}</strong>{" "}
                            <span className="text-slate-400">({row.gap_pct > 0 ? "+" : ""}{row.gap_pct}%)</span>
                          </td>
                          <td
                            className={`py-2.5 px-3 font-bold ${
                              Number(row.gap_z_score) <= -1.5
                                ? "text-emerald-400"
                                : Number(row.gap_z_score) >= 1.5
                                  ? "text-rose-400"
                                  : "text-slate-300"
                            }`}
                          >
                            {row.gap_z_score > 0 ? "+" : ""}{row.gap_z_score}σ
                          </td>
                          <td className="py-2.5 px-3">
                            <span
                              className={`font-bold ${
                                Number(row.r_squared) >= 0.55
                                  ? "text-emerald-300"
                                  : Number(row.r_squared) < 0.45
                                    ? "text-amber-300"
                                    : "text-slate-300"
                              }`}
                            >
                              {Number(row.r_squared).toFixed(2)}
                            </span>
                          </td>
                          <td className="py-2.5 px-3 text-slate-300 font-sans">
                            {(row.top_drivers || []).join(" • ")}
                          </td>
                          <td className="py-2.5 px-3">
                            {row.cftc_percentile_3y !== null && row.cftc_percentile_3y !== undefined ? (
                              <span className="text-slate-200">
                                {row.cftc_percentile_3y}%ile ({row.cftc_velocity_4w_pct > 0 ? "+" : ""}{row.cftc_velocity_4w_pct}%){" "}
                                <span
                                  className={`ml-1 text-[10px] font-bold ${
                                    row.cftc_valve === "FUEL_ALIGNED"
                                      ? "text-emerald-400"
                                      : row.cftc_valve === "CROWDING_WARNING"
                                        ? "text-rose-400"
                                        : "text-slate-400"
                                  }`}
                                >
                                  {row.cftc_valve}
                                </span>
                              </span>
                            ) : (
                              <span className="text-slate-500">Non-COT</span>
                            )}
                          </td>
                          <td className="py-2.5 px-3 text-slate-300">
                            <span>{row.options_valve}</span>
                            {row.opex_unpin_days !== undefined && (
                              <span className="text-slate-500 ml-1">({row.opex_unpin_days}d OPEX)</span>
                            )}
                          </td>
                          <td className="py-2.5 px-3">
                            <span
                              title={isRegimeBreak ? "Correlation broken (R² < 0.45) — do not blindly fade" : undefined}
                              className={`px-2 py-0.5 rounded border text-[10px] font-bold inline-block ${
                                row.regime_status === "ACTIONABLE_GAP_LONG"
                                  ? "bg-emerald-950 text-emerald-300 border-emerald-600"
                                  : row.regime_status === "ACTIONABLE_GAP_SHORT"
                                    ? "bg-rose-950 text-rose-300 border-rose-600"
                                    : isRegimeBreak
                                      ? "bg-amber-950/60 text-amber-300 border-amber-700/70"
                                      : row.regime_status === "WATCH_TRANSITION"
                                        ? "bg-indigo-950 text-indigo-300 border-indigo-700"
                                        : "bg-slate-800 text-slate-400 border-slate-700"
                              }`}
                            >
                              {isRegimeBreak ? "REGIME BREAK (IGNORE)" : String(row.regime_status).replace(/_/g, " ")}
                            </span>
                          </td>
                          <td className="py-2.5 px-3">
                            {isActionable ? (
                              <Link
                                href="/trade-ideas-2?tab=short_horizon"
                                className="inline-flex items-center gap-1 px-2 py-1 rounded bg-cyan-950/70 border border-cyan-600/60 text-cyan-200 hover:bg-cyan-900 font-bold"
                              >
                                <span>View Setup</span>
                                <ArrowRight className="w-3 h-3" />
                              </Link>
                            ) : (
                              <span className="text-slate-500">—</span>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              <ScorecardAdvisorPanel advisor={gapSummary.advisor_block} />
            </section>

            {/* RETAINED SCORECARD 1: 60/40 STOCK-BOND CORRELATION & SAFE-HAVEN BALLAST MATRIX */}
            <section className="rounded-xl border border-slate-800 bg-[#111827] p-5 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
                <div className="flex items-center gap-2">
                  <Layers className="h-4 w-4 text-amber-400" />
                  <h2 className="text-base font-bold text-white">
                    4. <MetricTip term="STOCK_BOND_CORR">60/40 Stock-Bond Correlation</MetricTip> &amp; Safe-Haven Hedge Efficacy Matrix
                  </h2>
                </div>
                <span className="text-xs font-mono px-2.5 py-1 rounded bg-amber-950/60 border border-amber-700/50 text-amber-300 font-bold">
                  {sc1.hedge_label || sc1.hedge_regime}
                </span>
              </div>

              <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
                {/* Recharts Rolling Correlation Chart */}
                <div className="lg:col-span-2 rounded-lg bg-slate-900/60 border border-slate-800 p-3">
                  <div className="text-xs font-mono text-slate-400 mb-2">
                    Trailing 252D Rolling 63-Day Log-Return Correlation vs. SPY (&gt;+0.20 Breaks 60/40 Bond Hedging)
                  </div>
                  <div className="h-64 w-full">
                    <ResponsiveContainer width="100%" height="100%">
                      <LineChart data={sc1.rolling_series_252d || []}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                        <XAxis dataKey="date" stroke="#64748b" tick={{ fontSize: 10 }} minTickGap={25} />
                        <YAxis domain={[-0.9, 0.9]} stroke="#64748b" tick={{ fontSize: 10 }} />
                        <Tooltip
                          contentStyle={{ backgroundColor: "#0f172a", borderColor: "#334155", fontSize: "12px" }}
                        />
                        <Legend wrapperStyle={{ fontSize: "11px" }} />
                        <ReferenceLine y={0.2} stroke="#f43f5e" strokeDasharray="4 4" label={{ value: "+0.20 Break", fill: "#fb7185", fontSize: 10 }} />
                        <ReferenceLine y={-0.2} stroke="#10b981" strokeDasharray="4 4" label={{ value: "-0.20 Ballast", fill: "#34d399", fontSize: 10 }} />
                        <ReferenceLine y={0} stroke="#475569" />
                        <Line type="monotone" dataKey="corr_spy_tlt" name="Corr(SPY, TLT)" stroke="#f59e0b" strokeWidth={2.2} dot={false} />
                        <Line type="monotone" dataKey="corr_spy_gld" name="Corr(SPY, GLD)" stroke="#22d3ee" strokeWidth={1.8} dot={false} />
                        <Line type="monotone" dataKey="corr_spy_uup" name="Corr(SPY, UUP)" stroke="#a78bfa" strokeWidth={1.5} dot={false} />
                      </LineChart>
                    </ResponsiveContainer>
                  </div>
                </div>

                {/* Live Stats + 15Y Conditional Base Rate */}
                <div className="space-y-3">
                  <div className="rounded-lg bg-slate-900/70 border border-slate-800 p-3 space-y-2 text-xs font-mono">
                    <div className="flex justify-between">
                      <span className="text-slate-400">63D Corr(SPY, TLT):</span>
                      <span className="text-amber-300 font-bold">{sc1.corr_spy_tlt_63d} ({sc1.corr_spy_tlt_15y_percentile}th pct)</span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-slate-400">126D Corr(SPY, TLT):</span>
                      <span className="text-slate-200">{sc1.corr_spy_tlt_126d}</span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-slate-400">63D Corr(SPY, GLD):</span>
                      <span className="text-cyan-300 font-bold">{sc1.corr_spy_gld_63d}</span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-slate-400">63D Corr(SPY, UUP):</span>
                      <span className="text-indigo-300 font-bold">{sc1.corr_spy_uup_63d}</span>
                    </div>
                    <div className="pt-2 border-t border-slate-800">
                      <span className="text-slate-400 block">Optimal Safe-Haven Ballast:</span>
                      <span className="text-emerald-300 font-bold">{sc1.recommended_ballast}</span>
                    </div>
                  </div>

                  {/* Tier 1 2010-2025 Conditional Priors */}
                  <div className="rounded-lg bg-slate-900/70 border border-slate-800 p-3 space-y-2 text-xs font-mono">
                    <div className="text-cyan-400 font-bold uppercase">15Y Archive (2010–2025) 63D Fwd Return</div>
                    {Object.values(sc1.conditional_priors || {}).map((row: any, idx: number) => (
                      <div key={idx} className="border-t border-slate-800/70 pt-1.5">
                        <div className="text-slate-300 font-semibold">{row.regime}</div>
                        <div className="flex justify-between text-slate-400 mt-0.5">
                          <span>SPY: <strong className="text-white">{row.spy_fwd_63d_pct > 0 ? "+" : ""}{row.spy_fwd_63d_pct}%</strong></span>
                          <span>TLT: <strong className={row.tlt_fwd_63d_pct >= 0 ? "text-emerald-400" : "text-rose-400"}>{row.tlt_fwd_63d_pct > 0 ? "+" : ""}{row.tlt_fwd_63d_pct}%</strong></span>
                          <span>GLD: <strong className="text-amber-300">{row.gld_fwd_63d_pct > 0 ? "+" : ""}{row.gld_fwd_63d_pct}%</strong></span>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              </div>

              <ScorecardAdvisorPanel advisor={sc1.advisor_block} />
            </section>

            {/* SCORECARD 2: FX CARRY, CREDIT-VS-DURATION & BREADTH LEADING CANARIES */}
            <section className="rounded-xl border border-slate-800 bg-[#111827] p-5 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
                <div className="flex items-center gap-2">
                  <Activity className="h-4 w-4 text-emerald-400" />
                  <h2 className="text-base font-bold text-white">
                    5. <MetricTip term="AUD_JPY_CARRY">FX Carry</MetricTip>, <MetricTip term="HYG_IEF_CREDIT">Credit-vs-Duration</MetricTip>, <MetricTip term="COPPER_GOLD">Copper/Gold</MetricTip> &amp; <MetricTip term="RSP_SPY_BREADTH">Breadth</MetricTip> Canaries
                  </h2>
                </div>
                <span className="text-xs font-mono px-2.5 py-1 rounded bg-slate-900 border border-slate-700 text-emerald-300 font-bold">
                  Composite: {sc2.canary_composite_score}/100
                </span>
              </div>

              <div className="overflow-x-auto border border-slate-800 rounded-lg">
                <table className="w-full text-left text-xs font-mono">
                  <thead className="bg-slate-900 text-slate-400 border-b border-slate-800">
                    <tr>
                      <th className="py-2.5 px-3">Leading Canary</th>
                      <th className="py-2.5 px-3">Pair</th>
                      <th className="py-2.5 px-3">Live Level</th>
                      <th className="py-2.5 px-3">21D RoC</th>
                      <th className="py-2.5 px-3">63D RoC</th>
                      <th className="py-2.5 px-3">252D Z-Score</th>
                      <th className="py-2.5 px-3">Signal Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60">
                    {(sc2.canaries || []).map((c: any) => (
                      <tr key={c.name} className="hover:bg-slate-800/40">
                        <td className="py-2.5 px-3">
                          <div className="font-bold text-white">{c.name}</div>
                          <div className="text-slate-400 font-sans text-xs">{c.role}</div>
                        </td>
                        <td className="py-2.5 px-3 text-cyan-300">{c.pair}</td>
                        <td className="py-2.5 px-3 text-slate-200">{c.level}</td>
                        <td className={`py-2.5 px-3 font-bold ${c.roc_21d_pct >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                          {c.roc_21d_pct > 0 ? "+" : ""}{c.roc_21d_pct}%
                        </td>
                        <td className={`py-2.5 px-3 ${c.roc_63d_pct >= 0 ? "text-emerald-300" : "text-rose-300"}`}>
                          {c.roc_63d_pct > 0 ? "+" : ""}{c.roc_63d_pct}%
                        </td>
                        <td className={`py-2.5 px-3 font-bold ${c.z_score_252d >= 0.5 ? "text-emerald-400" : c.z_score_252d <= -0.5 ? "text-rose-400" : "text-slate-300"}`}>
                          {c.z_score_252d > 0 ? "+" : ""}{c.z_score_252d}σ
                        </td>
                        <td className="py-2.5 px-3">
                          <span
                            className={`px-2 py-0.5 rounded border text-xs font-bold ${
                              c.status === "LEADING_BULLISH"
                                ? "bg-emerald-950 text-emerald-300 border-emerald-700"
                                : c.status === "WARNING_WEAK"
                                  ? "bg-rose-950 text-rose-300 border-rose-700"
                                  : "bg-slate-800 text-slate-300 border-slate-700"
                            }`}
                          >
                            {c.status}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <ScorecardAdvisorPanel advisor={sc2.advisor_block} />
            </section>

            {/* SCORECARDS 3 & 4 SIDE-BY-SIDE OR STACKED FULL-WIDTH FOR CLARITY */}
            <section className="rounded-xl border border-slate-800 bg-[#111827] p-5 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
                <div className="flex items-center gap-2">
                  <TrendingUp className="h-4 w-4 text-cyan-400" />
                  <h2 className="text-base font-bold text-white">
                    6. <MetricTip term="SYNTHETIC_FCI">Synthetic Leading Financial Conditions Impulse (FCI)</MetricTip>
                  </h2>
                </div>
                <span
                  className={`text-xs font-mono px-2.5 py-1 rounded border font-bold ${
                    sc3.fci_regime === "EASING_TAILWIND"
                      ? "bg-emerald-950 border-emerald-700 text-emerald-300"
                      : sc3.fci_regime === "TIGHTENING_DRAG"
                        ? "bg-rose-950 border-rose-700 text-rose-300"
                        : "bg-amber-950 border-amber-700 text-amber-300"
                  }`}
                >
                  {sc3.fci_score_0_100}/100 &bull; {sc3.fci_label}
                </span>
              </div>

              <p className="text-xs text-slate-400 font-mono">{sc3.lead_horizon_note}</p>

              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3 text-xs font-mono">
                {(sc3.components || []).map((comp: any) => (
                  <div key={comp.name} className="rounded-lg bg-slate-900/70 border border-slate-800 p-3 flex items-center justify-between">
                    <div>
                      <div className="text-slate-300 font-semibold">{comp.name}</div>
                      <div className="text-cyan-300 font-bold text-sm mt-0.5">{comp.value_label}</div>
                    </div>
                    <div className="text-right">
                      <span
                        className={`px-2 py-0.5 rounded border text-xs font-bold ${
                          comp.impulse_direction === "EASING"
                            ? "bg-emerald-950 text-emerald-300 border-emerald-700"
                            : "bg-rose-950 text-rose-300 border-rose-700"
                        }`}
                      >
                        {comp.impulse_direction} ({comp.z_contribution > 0 ? `+${comp.z_contribution}` : comp.z_contribution})
                      </span>
                    </div>
                  </div>
                ))}
              </div>

              <ScorecardAdvisorPanel advisor={sc3.advisor_block} />
            </section>

            {/* SCORECARD 4: CROSS-ASSET OPTIONS HEDGING EFFICIENCY MATRIX */}
            <section className="rounded-xl border border-slate-800 bg-[#111827] p-5 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
                <div className="flex items-center gap-2">
                  <Zap className="h-4 w-4 text-indigo-400" />
                  <h2 className="text-base font-bold text-white">
                    7. Cross-Asset <MetricTip term="CONVEXITY_HEDGE">Options Hedging Efficiency &amp; Convexity Matrix</MetricTip>
                  </h2>
                </div>
                <div className="flex flex-wrap items-center gap-2 text-xs font-mono">
                  <span className="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-slate-300">
                    VIX: {sc4.vol_snapshot?.vix} | <MetricTip term="VRP">VRP Z</MetricTip>: {sc4.vol_snapshot?.vrp_z_252d}σ
                  </span>
                  <span className="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-cyan-300">
                    <MetricTip term="GEX">Dealer</MetricTip>: {sc4.vol_snapshot?.gex_regime}
                  </span>
                  <Link href="/options-lab" className="px-2 py-0.5 rounded bg-indigo-950/60 border border-indigo-700/50 text-indigo-300 hover:text-white">
                    Open Options Lab &rarr;
                  </Link>
                </div>
              </div>

              <div className="overflow-x-auto border border-slate-800 rounded-lg">
                <table className="w-full text-left text-xs font-mono">
                  <thead className="bg-slate-900 text-slate-400 border-b border-slate-800">
                    <tr>
                      <th className="py-2.5 px-3">Hedge / Overlay Structure</th>
                      <th className="py-2.5 px-3">Asset Class</th>
                      <th className="py-2.5 px-3">Vol Cost Richness</th>
                      <th className="py-2.5 px-3">Efficacy Score</th>
                      <th className="py-2.5 px-3">Best Regime Fit</th>
                      <th className="py-2.5 px-3">Recommended Action</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60">
                    {(sc4.hedge_structures || []).map((row: any) => (
                      <tr key={row.structure} className="hover:bg-slate-800/40">
                        <td className="py-2.5 px-3 font-bold text-white">{row.structure}</td>
                        <td className="py-2.5 px-3 text-slate-300">{row.asset_class}</td>
                        <td className="py-2.5 px-3">
                          <span
                            className={`px-2 py-0.5 rounded border text-xs ${
                              row.cost_richness.includes("CHEAP") || row.cost_richness.includes("CONVEX") || row.cost_richness.includes("ATTRACTIVE")
                                ? "bg-emerald-950 text-emerald-300 border-emerald-700"
                                : row.cost_richness.includes("INEFFICIENT") || row.cost_richness.includes("EXPENSIVE")
                                  ? "bg-rose-950 text-rose-300 border-rose-700"
                                  : "bg-slate-800 text-cyan-300 border-slate-700"
                            }`}
                          >
                            {row.cost_richness}
                          </span>
                        </td>
                        <td className="py-2.5 px-3 font-black text-cyan-300">{row.efficacy_score}/100</td>
                        <td className="py-2.5 px-3 font-sans text-slate-300">{row.best_use_case}</td>
                        <td className="py-2.5 px-3 font-bold text-emerald-300">{row.recommended_action}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <ScorecardAdvisorPanel advisor={sc4.advisor_block} />
            </section>
          </>
        )}
      </div>
    </div>
  );
}
