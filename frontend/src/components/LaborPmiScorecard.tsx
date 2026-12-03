"use client";

import React, { useState, useEffect, useCallback } from "react";
import {
  ResponsiveContainer,
  ComposedChart,
  Line,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
  ReferenceLine,
} from "recharts";
import {
  Users,
  Factory,
  RefreshCw,
  Database,
  AlertTriangle,
  Info,
  Clock,
  TrendingUp,
} from "lucide-react";
import { getApiUrl } from "@/lib/api";
import { MetricTip } from "@/components/FinancialTooltip";

interface LaborPmiScorecardProps {
  compact?: boolean;
  titlePrefix?: string;
}

const SIGNAL_BADGE: Record<string, string> = {
  STRONG: "bg-emerald-950 text-emerald-300 border-emerald-700",
  HEALTHY: "bg-emerald-950 text-emerald-300 border-emerald-700",
  GROWING: "bg-emerald-950 text-emerald-300 border-emerald-700",
  EXPANDING: "bg-emerald-950 text-emerald-300 border-emerald-700",
  OPTIMISTIC: "bg-emerald-950 text-emerald-300 border-emerald-700",
  SOLID: "bg-emerald-950 text-emerald-300 border-emerald-700",
  RESILIENT: "bg-emerald-950 text-emerald-300 border-emerald-700",
  TIGHT: "bg-cyan-950 text-cyan-300 border-cyan-700",
  LOW: "bg-cyan-950 text-cyan-300 border-cyan-700",
  CLEAR: "bg-emerald-950 text-emerald-300 border-emerald-700",
  BENIGN: "bg-emerald-950 text-emerald-300 border-emerald-700",
  CONTAINED: "bg-emerald-950 text-emerald-300 border-emerald-700",
  FLUID_HIRING: "bg-emerald-950 text-emerald-300 border-emerald-700",
  RESTOCKING_TAILWIND: "bg-emerald-950 text-emerald-300 border-emerald-700",
  TIGHT_INV: "bg-cyan-950 text-cyan-300 border-cyan-700",
  BALANCED: "bg-slate-800 text-slate-300 border-slate-700",
  STABLE: "bg-slate-800 text-slate-300 border-slate-700",
  MODERATE: "bg-slate-800 text-slate-300 border-slate-700",
  MODERATING: "bg-slate-800 text-slate-300 border-slate-700",
  NEUTRAL: "bg-slate-800 text-slate-300 border-slate-700",
  FLAT: "bg-slate-800 text-slate-300 border-slate-700",
  NORMAL: "bg-slate-800 text-slate-300 border-slate-700",
  COOLING: "bg-amber-950 text-amber-300 border-amber-700",
  SOFTENING: "bg-amber-950 text-amber-300 border-amber-700",
  CAUTIOUS: "bg-amber-950 text-amber-300 border-amber-700",
  WATCH: "bg-amber-950 text-amber-300 border-amber-700",
  STICKY: "bg-amber-950 text-amber-300 border-amber-700",
  STICKY_WAGES: "bg-amber-950 text-amber-300 border-amber-700",
  ELEVATED: "bg-amber-950 text-amber-300 border-amber-700",
  ELEVATED_INV: "bg-amber-950 text-amber-300 border-amber-700",
  WIDENING: "bg-amber-950 text-amber-300 border-amber-700",
  HIRING_FREEZE: "bg-amber-950 text-amber-300 border-amber-700",
  RISING: "bg-amber-950 text-amber-300 border-amber-700",
  SOFT: "bg-amber-950 text-amber-300 border-amber-700",
  CONTRACTING: "bg-rose-950 text-rose-300 border-rose-700",
  INVENTORY_GLUT_DRAG: "bg-rose-950 text-rose-300 border-rose-700",
  HOT: "bg-rose-950 text-rose-300 border-rose-700",
  TRIGGERED: "bg-rose-950 text-rose-300 border-rose-700",
  STRESS: "bg-rose-950 text-rose-300 border-rose-700",
  STRESSED: "bg-rose-950 text-rose-300 border-rose-700",
  SURGING: "bg-rose-950 text-rose-300 border-rose-700",
  WARNING: "bg-rose-950 text-rose-300 border-rose-700",
  WEAK: "bg-rose-950 text-rose-300 border-rose-700",
  RISING_RISK: "bg-rose-950 text-rose-300 border-rose-700",
  PESSIMISTIC: "bg-rose-950 text-rose-300 border-rose-700",
};

export function LaborPmiScorecard({ compact = false, titlePrefix = "" }: LaborPmiScorecardProps) {
  const [data, setData] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [chartTab, setChartTab] = useState<"pmi" | "labor">("pmi");

  const fetchPayload = useCallback(async () => {
    try {
      const res = await fetch(getApiUrl("/api/v1/macro/labor-pmi"), { cache: "no-store" });
      if (res.ok) {
        const json = await res.json();
        setData(json);
      }
    } catch (e) {
      console.error("Failed to fetch labor-pmi:", e);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchPayload();
  }, [fetchPayload]);

  const handleRefresh = async () => {
    setRefreshing(true);
    try {
      await fetch(getApiUrl("/api/v1/macro/labor-pmi/refresh?force=false"), { method: "POST" });
      // Poll briefly until rebuild completes
      for (let i = 0; i < 12; i++) {
        await new Promise((r) => setTimeout(r, 1200));
        const res = await fetch(getApiUrl("/api/v1/macro/labor-pmi"), { cache: "no-store" });
        if (res.ok) {
          const json = await res.json();
          setData(json);
          if (!json.refreshing) break;
        }
      }
    } catch (e) {
      console.error("Failed to refresh labor-pmi:", e);
    } finally {
      setRefreshing(false);
    }
  };

  if (loading && !data) {
    return (
      <div className="p-6 rounded-2xl bg-[#0c121e] border border-slate-800 text-slate-400 font-mono text-xs flex items-center justify-center gap-3">
        <div className="animate-spin rounded-full h-4 w-4 border-b-2 border-cyan-400" />
        <span>Loading 3-Stage Labor Waterfall &amp; 75/25 Service-Weighted PMI (DB Cache)...</span>
      </div>
    );
  }

  if (!data || !data.labor_waterfall || !data.pmi_structure) return null;

  const labor = data.labor_waterfall;
  const pmi = data.pmi_structure;
  const history = data.history_24m || [];
  const implications = data.trader_implications || [];
  const tiers = data.db_cache_tiers || {};

  const renderStage = (stage: any, accentClass: string, badgeLabel?: string) => {
    if (!stage) return null;
    return (
      <div className={`p-3 rounded-xl bg-[#090e18] border ${accentClass} space-y-2`}>
        <div className="flex flex-wrap items-center justify-between gap-2 pb-1.5 border-b border-slate-800/80">
          <div className="flex items-center gap-2">
            <span className="text-xs font-mono font-bold text-slate-100">{stage.title}</span>
            {stage.is_lagging_stage && (
              <span className="px-1.5 py-0.5 rounded bg-rose-950/90 border border-rose-700 text-[10px] font-mono font-bold text-rose-300">
                {badgeLabel || "LAGGING INDICATOR"}
              </span>
            )}
          </div>
          <span className="text-[11px] font-mono text-slate-400">
            Wt {stage.weight_pct}% &bull; Score <strong className="text-cyan-300">{stage.score}/100</strong>
          </span>
        </div>

        <div className="space-y-1.5">
          {(stage.metrics || []).map((m: any) => (
            <div
              key={m.id}
              className="flex flex-col sm:flex-row sm:items-center justify-between gap-1 px-2.5 py-1.5 rounded-lg bg-slate-900/50 border border-slate-800/70"
            >
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-1.5 text-xs font-mono text-slate-200 font-semibold">
                  <MetricTip term={m.glossary_term || "LABOR WATERFALL"}>{m.label}</MetricTip>
                  <span
                    className={`px-1 py-0.2 rounded text-[9px] font-mono ${
                      m.is_lagging
                        ? "bg-rose-950/80 text-rose-300 border border-rose-800/70"
                        : "bg-slate-800 text-slate-400"
                    }`}
                  >
                    {m.lead_lag_tag}
                  </span>
                </div>
                {!compact && <p className="text-[11px] text-slate-400 leading-snug mt-0.5">{m.plain_note}</p>}
              </div>
              <div className="flex sm:flex-col items-center sm:items-end justify-between gap-1 shrink-0 font-mono">
                <div className="flex items-center gap-1.5">
                  <span className="text-xs font-bold text-slate-100">{m.display_value}</span>
                  <span
                    className={`px-1.5 py-0.5 rounded border text-[9px] font-bold ${
                      SIGNAL_BADGE[m.signal] || "bg-slate-800 text-slate-300 border-slate-700"
                    }`}
                  >
                    {m.signal}
                  </span>
                </div>
                <span className="text-[10px] text-slate-400">{m.delta_3m}</span>
              </div>
            </div>
          ))}
        </div>
      </div>
    );
  };

  return (
    <section className="p-5 rounded-2xl bg-[#0c121e] border border-slate-800 shadow-xl space-y-5">
      {/* Header Bar */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3 border-b border-slate-800/80 pb-3">
        <div>
          <h2 className="text-base font-mono font-bold text-slate-100 flex items-center gap-2">
            <Users className="h-4 w-4 text-cyan-400" />
            <span>
              {titlePrefix ? `${titlePrefix} ` : ""}
              GRANULAR <MetricTip term="LABOR WATERFALL">LABOR CYCLE WATERFALL</MetricTip> &amp;{" "}
              <MetricTip term="SERVICES PMI">75/25 SERVICE-WEIGHTED PMI</MetricTip>
            </span>
          </h2>
          <p className="text-xs text-slate-400 mt-1">
            Separates 6–9M leading labor flows from lagging U-3 unemployment, and weights Services at 75% (mirroring{" "}
            <strong className="text-slate-200">{labor.services_employment_share_pct}%</strong> of US payrolls) with Mfg New Orders−Inventories as the cyclical canary.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="px-2.5 py-1 rounded-lg bg-slate-900/90 border border-slate-800 text-[11px] font-mono text-slate-400 flex items-center gap-1.5">
            <Database className="h-3.5 w-3.5 text-emerald-400" />
            <span>Monthly 7d DB &bull; Claims 24h DB</span>
          </div>
          <button
            onClick={handleRefresh}
            disabled={refreshing}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-cyan-950/60 hover:bg-cyan-900/60 border border-cyan-700/70 text-xs font-mono font-semibold text-cyan-200 transition disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
            <span>{refreshing ? "Refreshing FRED..." : "Refresh Labor & PMI"}</span>
          </button>
        </div>
      </div>

      {/* Two Institutional Side-by-Side Scorecards */}
      <div className="grid grid-cols-1 xl:grid-cols-2 gap-5">
        {/* LEFT SCORECARD: 3-STAGE LABOR CYCLE WATERFALL */}
        <div className="p-4 rounded-xl bg-[#0e1626] border border-slate-800/90 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-slate-800">
            <div className="flex items-center gap-2">
              <Clock className="h-4 w-4 text-emerald-400" />
              <h3 className="text-sm font-mono font-bold text-slate-100 uppercase">
                Labor Cycle Waterfall (Lead &rarr; Lag)
              </h3>
            </div>
            <div className="flex items-center gap-2">
              <span className="px-2 py-0.5 rounded bg-cyan-950 border border-cyan-800 text-xs font-mono font-bold text-cyan-300">
                Lead Score {labor.labor_leading_score}/100
              </span>
              <span className="px-2 py-0.5 rounded bg-slate-800 border border-slate-700 text-[11px] font-mono text-slate-200">
                {labor.labor_cycle_regime?.replace(/_/g, " ")}
              </span>
            </div>
          </div>

          <div className="space-y-3">
            {renderStage(labor.stages?.stage_1_leading, "border-emerald-800/60")}
            {renderStage(labor.stages?.stage_2_turning_point, "border-amber-800/60")}
            {renderStage(labor.stages?.stage_3_lagging, "border-rose-900/60", "LAGGING CONFIRMATION")}
          </div>

          {/* Plain-English Labor Box */}
          <div className="p-3 rounded-lg bg-slate-900/70 border border-slate-800 text-xs space-y-1.5">
            <div className="font-mono font-bold text-cyan-300 flex items-center gap-1.5">
              <Info className="h-3.5 w-3.5" />
              <span>What This Labor Waterfall Means: {labor.plain_english_summary?.headline}</span>
            </div>
            <p className="text-slate-300 leading-relaxed">{labor.plain_english_summary?.what_it_means_now}</p>
            <p className="text-slate-400 leading-relaxed">{labor.plain_english_summary?.rising_vs_falling}</p>
            <div className="flex items-start gap-1.5 text-rose-300/90 pt-1 border-t border-slate-800/80">
              <AlertTriangle className="h-3.5 w-3.5 shrink-0 mt-0.5" />
              <span>{labor.plain_english_summary?.lagging_warning}</span>
            </div>
          </div>
        </div>

        {/* RIGHT SCORECARD: SERVICE-WEIGHTED PMI & FORWARD SUBCOMPONENTS */}
        <div className="p-4 rounded-xl bg-[#0e1626] border border-slate-800/90 space-y-3 flex flex-col justify-between">
          <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-slate-800">
              <div className="flex items-center gap-2">
                <Factory className="h-4 w-4 text-cyan-400" />
                <h3 className="text-sm font-mono font-bold text-slate-100 uppercase">
                  Service-Weighted PMI &amp; Forward Subcomponents
                </h3>
              </div>
              <span className="px-2 py-0.5 rounded bg-slate-800 border border-slate-700 text-[11px] font-mono text-cyan-300 font-bold">
                {pmi.pmi_regime?.replace(/_/g, " ")}
              </span>
            </div>

            {/* Top 5 KPI Strip */}
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-2 font-mono">
              <div className="p-2.5 rounded-lg bg-[#090e18] border border-cyan-800/60">
                <div className="text-[10px] text-slate-400">75/25 COMPOSITE</div>
                <div className={`text-base font-black ${pmi.composite_pmi_equiv >= 50 ? "text-emerald-400" : "text-rose-400"}`}>
                  {pmi.composite_pmi_equiv?.toFixed(1)}
                </div>
                <div className="text-[10px] text-slate-500">50.0 = Neutral</div>
              </div>
              <div className="p-2.5 rounded-lg bg-[#090e18] border border-slate-800">
                <div className="text-[10px] text-slate-400">
                  <MetricTip term="SERVICES PMI">SERVICES (75%)</MetricTip>
                </div>
                <div className={`text-base font-black ${pmi.services_pmi_equiv >= 50 ? "text-emerald-400" : "text-rose-400"}`}>
                  {pmi.services_pmi_equiv?.toFixed(1)}
                </div>
                <div className="text-[10px] text-slate-500">6M: {pmi.services_future_6m_pmi?.toFixed(1)}</div>
              </div>
              <div className="p-2.5 rounded-lg bg-[#090e18] border border-slate-800">
                <div className="text-[10px] text-slate-400">MFG (25% WT)</div>
                <div className={`text-base font-black ${pmi.mfg_pmi_equiv >= 50 ? "text-emerald-400" : "text-amber-300"}`}>
                  {pmi.mfg_pmi_equiv?.toFixed(1)}
                </div>
                <div className="text-[10px] text-slate-500">6M: {pmi.mfg_future_6m_pmi?.toFixed(1)}</div>
              </div>
              <div className="p-2.5 rounded-lg bg-[#090e18] border border-slate-800">
                <div className="text-[10px] text-slate-400">
                  <MetricTip term="ORDERS-INVENTORIES">ORDERS−INV</MetricTip>
                </div>
                <div
                  className={`text-base font-black ${
                    pmi.mfg_orders_minus_inventories > 3
                      ? "text-emerald-400"
                      : pmi.mfg_orders_minus_inventories < -3
                        ? "text-rose-400"
                        : "text-amber-300"
                  }`}
                >
                  {pmi.mfg_orders_minus_inventories > 0 ? "+" : ""}
                  {pmi.mfg_orders_minus_inventories?.toFixed(1)}
                </div>
                <div className="text-[10px] text-slate-500">{pmi.restocking_state?.replace(/_/g, " ")}</div>
              </div>
              <div className="p-2.5 rounded-lg bg-[#090e18] border border-slate-800 col-span-2 sm:col-span-1">
                <div className="text-[10px] text-slate-400">
                  <MetricTip term="SERVICES PRICES PAID">SVC PRICES PAID</MetricTip>
                </div>
                <div className={`text-base font-black ${pmi.services_prices_paid_raw >= 50 ? "text-rose-400" : "text-amber-300"}`}>
                  {pmi.services_prices_paid_raw?.toFixed(1)}
                </div>
                <div className="text-[10px] text-slate-500">
                  3M: {pmi.services_prices_paid_3m_chg > 0 ? "+" : ""}
                  {pmi.services_prices_paid_3m_chg}
                </div>
              </div>
            </div>

            {/* Granular Forward Subcomponents Table */}
            <div className="space-y-1.5">
              {(pmi.subcomponents || []).map((sub: any) => (
                <div
                  key={sub.id}
                  className="flex flex-col sm:flex-row sm:items-center justify-between gap-1 px-2.5 py-2 rounded-lg bg-[#090e18] border border-slate-800/80"
                >
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-1.5 text-xs font-mono font-semibold text-slate-200">
                      <MetricTip term={sub.glossary_term || "SERVICES PMI"}>{sub.name}</MetricTip>
                      <span className="px-1 py-0.2 rounded bg-slate-800 text-slate-400 text-[9px] font-mono">
                        {sub.lead_horizon}
                      </span>
                    </div>
                    {!compact && <p className="text-[11px] text-slate-400 leading-snug mt-0.5">{sub.plain_note}</p>}
                  </div>
                  <div className="flex sm:flex-col items-center sm:items-end justify-between gap-1 shrink-0 font-mono">
                    <div className="flex items-center gap-1.5">
                      <span className="text-xs font-bold text-slate-100">{sub.latest_display}</span>
                      <span
                        className={`px-1.5 py-0.5 rounded border text-[9px] font-bold ${
                          SIGNAL_BADGE[sub.signal] || "bg-slate-800 text-slate-300 border-slate-700"
                        }`}
                      >
                        {sub.signal}
                      </span>
                    </div>
                    <span className="text-[10px] text-slate-400">{sub.delta_3m_display}</span>
                  </div>
                </div>
              ))}
            </div>
          </div>

          {/* Plain-English PMI Box */}
          <div className="p-3 rounded-lg bg-slate-900/70 border border-slate-800 text-xs space-y-1.5">
            <div className="font-mono font-bold text-emerald-300 flex items-center gap-1.5">
              <Info className="h-3.5 w-3.5" />
              <span>What This PMI Structure Means: {pmi.plain_english_summary?.headline}</span>
            </div>
            <p className="text-slate-300 leading-relaxed">{pmi.plain_english_summary?.what_it_means_now}</p>
            <p className="text-slate-400 leading-relaxed">{pmi.plain_english_summary?.rising_vs_falling}</p>
            <p className="text-cyan-300/90 text-[11px] pt-1 border-t border-slate-800/80">
              {pmi.plain_english_summary?.services_dominance_note}
            </p>
          </div>
        </div>
      </div>

      {/* Interactive 24-Month Trajectory Chart */}
      {history.length > 0 && (
        <div className="p-4 rounded-xl bg-[#090e18] border border-slate-800/90 space-y-3">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-xs font-mono font-bold text-slate-200 uppercase">
              <TrendingUp className="h-4 w-4 text-cyan-400" />
              <span>24-Month Historical Divergence &amp; Inflection Trajectory</span>
            </div>
            <div className="flex items-center gap-1.5 font-mono text-xs">
              <button
                onClick={() => setChartTab("pmi")}
                className={`px-2.5 py-1 rounded-lg border transition ${
                  chartTab === "pmi"
                    ? "bg-cyan-950 border-cyan-600 text-cyan-200 font-bold"
                    : "bg-slate-900 border-slate-800 text-slate-400 hover:text-slate-200"
                }`}
              >
                Services vs Mfg PMI &amp; Orders−Inv
              </button>
              <button
                onClick={() => setChartTab("labor")}
                className={`px-2.5 py-1 rounded-lg border transition ${
                  chartTab === "labor"
                    ? "bg-cyan-950 border-cyan-600 text-cyan-200 font-bold"
                    : "bg-slate-900 border-slate-800 text-slate-400 hover:text-slate-200"
                }`}
              >
                Labor Lead (Quits &amp; V/U) vs Lag (UNRATE / Sahm)
              </button>
            </div>
          </div>

          <div className="w-full" style={{ height: 240 }}>
            <ResponsiveContainer width="100%" height={240}>
              {chartTab === "pmi" ? (
                <ComposedChart data={history} margin={{ top: 8, right: 16, left: -12, bottom: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="date" tick={{ fill: "#94a3b8", fontSize: 10 }} />
                  <YAxis yAxisId="left" domain={[35, 65]} tick={{ fill: "#94a3b8", fontSize: 10 }} />
                  <YAxis yAxisId="right" orientation="right" tick={{ fill: "#94a3b8", fontSize: 10 }} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: "#0f172a",
                      borderColor: "#334155",
                      borderRadius: "8px",
                      fontSize: "11px",
                    }}
                  />
                  <Legend wrapperStyle={{ fontSize: "11px" }} />
                  <ReferenceLine yAxisId="left" y={50} stroke="#64748b" strokeDasharray="4 4" />
                  <Bar
                    yAxisId="right"
                    dataKey="mfg_orders_minus_inv"
                    name="Mfg Orders−Inv Spread"
                    fill="#334155"
                    opacity={0.75}
                  />
                  <Line
                    yAxisId="left"
                    type="monotone"
                    dataKey="services_pmi"
                    name="Services PMI-Eq (75%)"
                    stroke="#34d399"
                    strokeWidth={2.2}
                    dot={false}
                  />
                  <Line
                    yAxisId="left"
                    type="monotone"
                    dataKey="composite_pmi"
                    name="Composite PMI-Eq"
                    stroke="#22d3ee"
                    strokeWidth={2}
                    dot={false}
                  />
                  <Line
                    yAxisId="left"
                    type="monotone"
                    dataKey="mfg_pmi"
                    name="Mfg PMI-Eq (25%)"
                    stroke="#fbbf24"
                    strokeWidth={1.8}
                    dot={false}
                  />
                </ComposedChart>
              ) : (
                <ComposedChart data={history} margin={{ top: 8, right: 16, left: -12, bottom: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="date" tick={{ fill: "#94a3b8", fontSize: 10 }} />
                  <YAxis yAxisId="left" domain={[0, "auto"]} tick={{ fill: "#94a3b8", fontSize: 10 }} />
                  <YAxis yAxisId="right" orientation="right" domain={[0, "auto"]} tick={{ fill: "#94a3b8", fontSize: 10 }} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: "#0f172a",
                      borderColor: "#334155",
                      borderRadius: "8px",
                      fontSize: "11px",
                    }}
                  />
                  <Legend wrapperStyle={{ fontSize: "11px" }} />
                  <ReferenceLine yAxisId="right" y={0.5} stroke="#f43f5e" strokeDasharray="4 4" />
                  <Line
                    yAxisId="left"
                    type="monotone"
                    dataKey="quits_rate"
                    name="Quits Rate % (Lead)"
                    stroke="#34d399"
                    strokeWidth={2.2}
                    dot={false}
                  />
                  <Line
                    yAxisId="left"
                    type="monotone"
                    dataKey="vu_ratio"
                    name="Beveridge V/U (Lead)"
                    stroke="#22d3ee"
                    strokeWidth={2}
                    dot={false}
                  />
                  <Line
                    yAxisId="left"
                    type="monotone"
                    dataKey="unrate"
                    name="UNRATE % (Lagging)"
                    stroke="#fbbf24"
                    strokeWidth={1.8}
                    dot={false}
                  />
                  <Line
                    yAxisId="right"
                    type="monotone"
                    dataKey="sahm"
                    name="Sahm Rule pp (Lagging)"
                    stroke="#f43f5e"
                    strokeWidth={1.8}
                    dot={false}
                  />
                </ComposedChart>
              )}
            </ResponsiveContainer>
          </div>
        </div>
      )}

      {/* Macro-Trader Playbook Strip */}
      {implications.length > 0 && (
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          {implications.map((imp: any) => (
            <div key={imp.asset_class} className="p-3 rounded-xl bg-[#0e1626] border border-slate-800 space-y-1">
              <div className="flex items-center justify-between gap-2 font-mono">
                <span className="text-[11px] font-bold text-slate-300 uppercase">{imp.asset_class}</span>
                <span className="px-1.5 py-0.5 rounded bg-cyan-950/80 border border-cyan-800 text-[10px] font-bold text-cyan-300">
                  {imp.stance?.replace(/_/g, " ")}
                </span>
              </div>
              <p className="text-xs text-slate-400 leading-relaxed">{imp.rationale}</p>
            </div>
          ))}
        </div>
      )}

      {/* Footer DB Cache Metadata */}
      <div className="flex flex-wrap items-center justify-between gap-2 pt-1 text-[11px] font-mono text-slate-500">
        <span>
          As of {data.as_of_date} &bull; Compute {data.compute_time_sec}s &bull; Master Tier:{" "}
          {tiers.labor_pmi_master_v1 || "6h DB"}
        </span>
        <span>Zero static PMI substitutes &bull; Live Fed Regional Surveys + BLS JOLTS/Claims + Census/BEA</span>
      </div>
    </section>
  );
}
