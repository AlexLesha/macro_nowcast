"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { getApiUrl } from "@/lib/api";
import { MetricTip, ChartGuideTip } from "@/components/FinancialTooltip";
import { GlobalMacroRibbon } from "@/components/GlobalMacroRibbon";
import { ExplainPageLink } from "@/components/ExplainPageLink";
import { SectionVerdictAdvisor } from "@/components/SectionVerdictAdvisor";
import {
  ResponsiveContainer,
  ComposedChart,
  Bar,
  AreaChart,
  Area,
  LineChart,
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
  ReferenceLine,
  Cell,
} from "recharts";
import {
  ShieldCheck,
  Zap,
  CheckCircle2,
  ArrowRight,
  Eye,
  Activity,
  RefreshCw,
} from "lucide-react";

const SUPPORTED_TICKERS = ["SPY", "QQQ", "IWM", "NVDA", "AAPL", "GLD", "TLT", "IBIT"];

const GREEK_BADGE_STYLES: Record<string, string> = {
  GRAY: "bg-slate-800/90 text-slate-300 border-slate-600/60",
  YELLOW: "bg-amber-950/70 text-amber-300 border-amber-500/50",
  RED: "bg-rose-950/80 text-rose-300 border-rose-500/60 font-semibold",
};

const VOLUME_BADGE_STYLES: Record<string, string> = {
  BLUE: "bg-blue-950/70 text-blue-300 border-blue-500/50",
  GRAY: "bg-slate-800/90 text-slate-300 border-slate-600/60",
  RED: "bg-rose-950/80 text-rose-300 border-rose-500/60 font-semibold",
};

const INTEL_TONE_STYLES: Record<string, string> = {
  emerald: "bg-emerald-950/75 text-emerald-200 border-emerald-500/50",
  blue: "bg-blue-950/75 text-blue-200 border-blue-500/50",
  amber: "bg-amber-950/75 text-amber-200 border-amber-500/50",
  rose: "bg-rose-950/80 text-rose-200 border-rose-500/55",
  slate: "bg-slate-800/90 text-slate-300 border-slate-600/60",
};

const INTEL_TEXT_STYLES: Record<string, string> = {
  emerald: "text-emerald-300",
  blue: "text-cyan-300",
  amber: "text-amber-300",
  rose: "text-rose-300",
  slate: "text-slate-300",
};

const SHORT_TAG_TEXT_STYLES: Record<string, string> = {
  GREEN: "text-emerald-400",
  EMERALD: "text-emerald-400",
  CYAN: "text-cyan-400",
  BLUE: "text-cyan-400",
  AMBER: "text-amber-400",
  RED: "text-rose-400",
  ROSE: "text-rose-400",
  GRAY: "text-slate-400",
};

function IntelBadgePill({
  badge,
  showNote = true,
  compact = false,
}: {
  badge?: { icon?: string; label?: string; tone?: string; relation_note?: string };
  showNote?: boolean;
  compact?: boolean;
}) {
  if (!badge?.label) return null;
  const textCls = INTEL_TEXT_STYLES[badge.tone || "slate"] || INTEL_TEXT_STYLES.slate;
  return (
    <div className={compact ? "mt-1 space-y-0.5 min-w-0" : "mt-1.5 space-y-0.5 min-w-0"}>
      <div
        className={`font-mono font-semibold whitespace-normal break-words leading-snug ${compact ? "text-[10px]" : "text-[11px]"
          } ${textCls}`}
      >
        {badge.icon ? `${badge.icon} ` : ""}
        {badge.label}
      </div>
      {showNote && badge.relation_note && (
        <div className="text-[10px] text-slate-400 font-sans leading-tight whitespace-normal break-words">
          {badge.relation_note}
        </div>
      )}
    </div>
  );
}

function ChartReadoutStrip({
  insight,
}: {
  insight?: { shape_tag?: string; tone?: string; plain_english?: string; actionable_idea?: string };
}) {
  if (!insight?.plain_english) return null;
  const cls = INTEL_TONE_STYLES[insight.tone || "slate"] || INTEL_TONE_STYLES.slate;
  return (
    <div className="rounded-lg border border-slate-800 bg-slate-900/85 px-3 py-2.5 space-y-1.5 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        {insight.shape_tag && (
          <span className={`px-2 py-0.5 rounded border font-mono text-[10px] font-bold ${cls}`}>
            {insight.shape_tag}
          </span>
        )}
        <span className="text-slate-200 font-sans leading-snug">{insight.plain_english}</span>
      </div>
      {insight.actionable_idea && (
        <div className="text-[11px] font-mono text-cyan-300 border-t border-slate-800/80 pt-1">
          <strong className="text-emerald-300">Action:</strong> {insight.actionable_idea}
        </div>
      )}
    </div>
  );
}

function formatAdvUsdM(usdM: number | null | undefined): string {
  if (usdM == null || !Number.isFinite(Number(usdM))) return "—";
  const v = Number(usdM);
  if (v >= 1000) return `$${(v / 1000).toFixed(1)}B`;
  return `$${v.toFixed(0)}M`;
}

function statusBadgeStyle(status: string) {
  switch (status) {
    case "ACTIONABLE_BULLISH":
      return "bg-emerald-950/80 border-emerald-500/50 text-emerald-300";
    case "ACTIONABLE_BEARISH":
      return "bg-rose-950/80 border-rose-500/50 text-rose-300";
    case "ACTIONABLE_VOL_HARVEST":
      return "bg-amber-950/80 border-amber-500/50 text-amber-300";
    default:
      return "bg-slate-900 border-slate-700 text-slate-300";
  }
}

function statusLabelText(status: string) {
  switch (status) {
    case "ACTIONABLE_BULLISH":
      return "ACTIONABLE BUY";
    case "ACTIONABLE_BEARISH":
      return "ACTIONABLE HEDGE / SHORT";
    case "ACTIONABLE_VOL_HARVEST":
      return "VOL CARRY HARVEST";
    default:
      return "NEUTRAL / NO EDGE";
  }
}

function nearestStrike(ladder: any[], target: number | null | undefined): number | null {
  if (target == null || !ladder || ladder.length === 0) return null;
  const minK = Number(ladder[0].strike);
  const maxK = Number(ladder[ladder.length - 1].strike);
  if (target < minK || target > maxK) return null;
  let best = Number(ladder[0].strike);
  let bestDist = Math.abs(best - target);
  for (let i = 1; i < ladder.length; i++) {
    const sk = Number(ladder[i].strike);
    const d = Math.abs(sk - target);
    if (d < bestDist) {
      bestDist = d;
      best = sk;
    }
  }
  return best;
}

function StrikeLadderTooltip({ active, payload }: any) {
  if (!active || !payload || !payload.length) return null;
  const d = payload[0]?.payload;
  if (!d) return null;
  const isHotFlow = Number(d.vol_to_oi_ratio || 0) > 0.5;
  return (
    <div className="rounded-lg border border-slate-700 bg-[#0b1220]/95 p-3 shadow-2xl text-[11px] font-mono space-y-1.5 min-w-[230px]">
      <div className="flex items-center justify-between border-b border-slate-800 pb-1">
        <span className="font-black text-white">Strike ${Number(d.strike).toFixed(2)}</span>
        <span className={Number(d.dist_from_spot_pct) >= 0 ? "text-emerald-400" : "text-rose-400"}>
          {Number(d.dist_from_spot_pct) >= 0 ? "+" : ""}{d.dist_from_spot_pct}% vs Spot
        </span>
      </div>
      <div className="grid grid-cols-2 gap-x-3 gap-y-0.5">
        <span className="text-slate-400">Call GEX:</span>
        <span className="text-right text-emerald-400 font-semibold">{d.call_gex_m >= 0 ? "+" : ""}{d.call_gex_m}M</span>
        <span className="text-slate-400">Put GEX:</span>
        <span className="text-right text-rose-400 font-semibold">{d.put_gex_m}M</span>
        <span className="text-slate-300 font-bold">Net OI GEX:</span>
        <span className="text-right text-white font-bold">{d.net_gex_m >= 0 ? "+" : ""}{d.net_gex_m}M</span>
        <span className="text-amber-300">Intraday vGEX:</span>
        <span className="text-right text-amber-300 font-bold">{d.net_vgex_m >= 0 ? "+" : ""}{d.net_vgex_m}M</span>
        <span className="text-slate-400">Vanna (VEX):</span>
        <span className="text-right text-cyan-300">{d.net_vanna_m >= 0 ? "+" : ""}{d.net_vanna_m}M</span>
        <span className="text-slate-400">Charm (CEX):</span>
        <span className="text-right text-purple-300">{d.net_charm_m >= 0 ? "+" : ""}{d.net_charm_m}M</span>
      </div>
      <div className="pt-1 border-t border-slate-800 flex items-center justify-between text-[10px]">
        <span className="text-slate-400">
          OI: {Number(d.call_oi || 0) + Number(d.put_oi || 0)} &bull; Vol: {Number(d.call_vol || 0) + Number(d.put_vol || 0)}
        </span>
        <span className={`px-1.5 py-0.5 rounded border font-bold ${isHotFlow ? "bg-amber-950/80 border-amber-500/60 text-amber-300" : "bg-slate-900 border-slate-700 text-slate-300"}`}>
          Vol/OI {d.vol_to_oi_ratio}x
        </span>
      </div>
    </div>
  );
}

export default function OptionsLabPage() {
  const [selectedTicker, setSelectedTicker] = useState<string>("SPY");
  const [customTickerInput, setCustomTickerInput] = useState<string>("");
  const [dualClock, setDualClock] = useState<any>(null);
  const [volTerm, setVolTerm] = useState<any>(null);
  const [data, setData] = useState<any>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [refreshingHist, setRefreshingHist] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [chart1AMode, setChart1AMode] = useState<"split_gex" | "oi_vs_vgex" | "oi_vs_vol" | "vanna" | "charm">("split_gex");
  const [zoomPct, setZoomPct] = useState<3 | 6 | 10>(6);

  const fetchDashboard = (tk: string, force = false) => {
    setLoading(true);
    setErrorMsg(null);
    const encTk = encodeURIComponent(tk);
    Promise.all([
      fetch(getApiUrl(`/api/v1/options-lab/dual-clock/${encTk}?force=${force}`), { cache: "no-store" })
        .then((r) => (r.ok ? r.json() : null))
        .catch(() => null),
      fetch(getApiUrl(`/api/v1/options-lab/vol-term-structure`), { cache: "no-store" })
        .then((r) => (r.ok ? r.json() : null))
        .catch(() => null),
      fetch(getApiUrl(`/api/v1/options-lab/dashboard?ticker=${encTk}&force=${force}`), { cache: "no-store" })
        .then((r) => {
          if (!r.ok) {
            return fetch(getApiUrl(`/api/options-lab/dashboard?ticker=${encTk}&force=${force}`), { cache: "no-store" })
              .then((r2) => (r2.ok ? r2.json() : null));
          }
          return r.json();
        })
        .catch(() => null),
    ])
      .then(([dcJson, vtJson, dashJson]) => {
        if (dcJson && dcJson.ticker) setDualClock(dcJson);
        if (vtJson && vtJson.status === "ok") setVolTerm(vtJson);
        if (dashJson && dashJson.status === "ok") setData(dashJson);
        if (!dcJson && !dashJson && !data) {
          setErrorMsg(`Live option chains unavailable for $${tk}. Click Sync Live Data to retry.`);
        }
      })
      .finally(() => {
        setLoading(false);
      });
  };

  const handleRefreshVolHistory = async () => {
    setRefreshingHist(true);
    try {
      await fetch(getApiUrl("/api/v1/options-lab/refresh-history"), { method: "POST" });
      await new Promise((r) => setTimeout(r, 1500));
      const res = await fetch(getApiUrl("/api/v1/options-lab/vol-term-structure"), { cache: "no-store" });
      if (res.ok) setVolTerm(await res.json());
    } finally {
      setRefreshingHist(false);
    }
  };

  useEffect(() => {
    fetchDashboard(selectedTicker, false);

    const handleGlobalRefresh = () => {
      fetchDashboard(selectedTicker, false);
    };
    window.addEventListener("macro-nowcast-global-refresh", handleGlobalRefresh);
    return () => window.removeEventListener("macro-nowcast-global-refresh", handleGlobalRefresh);
  }, [selectedTicker]);

  const regime = data?.macro_regime;
  const c1 = dualClock?.clock1_opex;
  const c2 = dualClock?.clock2_macro_vol;
  const bl = c1?.breeden_litzenberger;
  const w4 = c2?.window_4w;
  const w13 = c2?.window_13w_16w;
  const intel = dualClock?.intelligence;
  const mv = intel?.master_verdict;
  const badges = intel?.card_badges || {};
  const chartInsights = intel?.chart_insights || {};
  const obsSurf = dualClock?.observable_surface || data?.observable_surface || null;
  const payoffRec = dualClock?.ibkr_payoff_recommendation || data?.ibkr_payoff_recommendation || null;
  const liveSpot = dualClock?.spot_price ?? data?.module_1_gex_and_collar?.spot_price;

  const m1 = data?.module_1_gex_and_collar;
  const m2 = data?.module_2_correlation_and_dispersion;
  const m3 = data?.module_3_move_vix_cosigner;
  const m4 = data?.module_4_term_structure_and_vrp;
  const m5 = data?.module_5_flow_and_capitulation;
  const isGexDisabled = (c1?.gex_mode || dualClock?.gex_mode || obsSurf?.gex_mode || m1?.gex_mode) === "DISABLED_OBSERVABLE_SURFACE_ONLY";

  const macroPlumbing = data?.macro_plumbing_state || {};
  const opexCal = macroPlumbing.opex_calendar || {};
  const signalMatrix = macroPlumbing.signal_matrix || {};
  const volProxies = macroPlumbing.volatility_proxies || {};

  const activeRegimeId = signalMatrix.active_regime_id || 1;
  const regimeBadgeColor =
    activeRegimeId === 3
      ? "bg-rose-950/80 text-rose-300 border-rose-700"
      : activeRegimeId === 2
        ? "bg-amber-950/80 text-amber-300 border-amber-700"
        : "bg-emerald-950/80 text-emerald-300 border-emerald-700";

  if (!data && !dualClock) {
    return (
      <div className="min-h-screen bg-[#090D16] text-slate-100">
        <div className="max-w-7xl mx-auto px-4 md:px-6 py-8 space-y-5">
          <div className="rounded-xl border border-slate-800 bg-[#111827] p-6 space-y-4">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-3">
                <div className="animate-spin rounded-full h-5 w-5 border-b-2 border-cyan-400" />
                <div>
                  <div className="text-xs font-mono text-cyan-400 uppercase font-bold">Options Lab &bull; Dual-Clock Option C Engine</div>
                  <div className="text-sm font-semibold text-white">
                    {errorMsg || `Loading Clock 1 (OPEX Microstructure & Breeden-Litzenberger Density) + Clock 2 (4w & 13w–16w Peak-VRP) for $${selectedTicker}...`}
                  </div>
                </div>
              </div>
              <button
                onClick={() => fetchDashboard(selectedTicker, true)}
                className="px-3 py-1.5 rounded border border-cyan-500/50 bg-cyan-950/40 text-cyan-300 text-xs font-mono font-semibold"
              >
                ↻ Sync Live Data
              </button>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4 animate-pulse">
              <div className="h-32 rounded-lg bg-slate-900/80 border border-slate-800" />
              <div className="h-32 rounded-lg bg-slate-900/80 border border-slate-800" />
              <div className="h-32 rounded-lg bg-slate-900/80 border border-slate-800" />
            </div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-[#090D16] text-slate-100">
      <div className="max-w-7xl mx-auto px-4 md:px-6 py-6 space-y-6">
        <GlobalMacroRibbon />

        {/* TOP HEADER & LIVE UNDERLYING TICKER SELECTOR (DUAL-CLOCK ARCHITECTURE) */}
        <section className="rounded-xl border border-slate-800 bg-[#111827] p-4 md:p-5 shadow-lg space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-4">
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs font-mono uppercase tracking-wider text-cyan-400 font-bold">
                  Options Lab Dual-Clock Architecture (Option C) &bull; Dealer GEX + Breeden-Litzenberger + Peak-VRP
                </span>
                {liveSpot != null && (
                  <span className="px-2.5 py-0.5 rounded-full bg-slate-800 border border-slate-600 text-white text-xs font-mono font-bold">
                    ${selectedTicker} ${Number(liveSpot).toFixed(2)}
                  </span>
                )}
                {c1?.zulauf_momentum?.available && (
                  <span
                    className={`px-2 py-0.5 rounded-full border text-[11px] font-mono font-bold ${INTEL_TONE_STYLES[c1.zulauf_momentum.tone || "slate"] || INTEL_TONE_STYLES.slate
                      }`}
                    title={c1.zulauf_momentum.plain_english}
                  >
                    <MetricTip term="ZULAUF WEEKLY MACD">
                      {c1.zulauf_momentum.badge_label} ({Number(c1.zulauf_momentum.departure_z_3y ?? 0) >= 0 ? "+" : ""}
                      {c1.zulauf_momentum.departure_z_3y}σ)
                    </MetricTip>
                  </span>
                )}
                {dualClock?.source_status && (
                  <span
                    className={`px-2 py-0.5 rounded-full border text-[11px] font-mono font-bold ${dualClock.source_status === "LIVE"
                      ? "bg-emerald-500/20 border-emerald-500/40 text-emerald-300"
                      : dualClock.source_status === "CACHED"
                        ? "bg-cyan-500/20 border-cyan-500/40 text-cyan-300"
                        : "bg-amber-500/20 border-amber-500/40 text-amber-300"
                      }`}
                  >
                    ● {dualClock.source_status}
                  </span>
                )}
                {(dualClock?.as_of_utc || data?.as_of_utc) && (
                  <span className="text-xs font-mono text-slate-400">
                    Synced: {dualClock?.as_of_utc || data?.as_of_utc}
                  </span>
                )}
              </div>
              <h1 className="text-base font-bold text-white mt-1">
                Institutional Options Dual-Clock &amp; Volatility Surface Lab
              </h1>
            </div>

            <div className="flex flex-wrap items-center gap-1.5 font-mono text-xs">
              {SUPPORTED_TICKERS.map((tk) => (
                <button
                  key={tk}
                  onClick={() => setSelectedTicker(tk)}
                  className={`px-2.5 py-1 rounded border font-semibold transition text-xs ${selectedTicker === tk
                    ? "bg-blue-600 border-blue-400 text-white"
                    : "bg-slate-900 border-slate-800 text-slate-300 hover:bg-slate-800"
                    }`}
                >
                  ${tk}
                </button>
              ))}
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  const clean = customTickerInput.trim().toUpperCase();
                  if (clean) setSelectedTicker(clean);
                }}
                className="flex items-center gap-1"
              >
                <input
                  type="text"
                  value={customTickerInput}
                  onChange={(e) => setCustomTickerInput(e.target.value)}
                  placeholder="Custom..."
                  className="w-20 px-2 py-1 rounded bg-slate-950 border border-slate-700 text-slate-100 text-xs uppercase focus:outline-none focus:border-cyan-500"
                />
                <button
                  type="submit"
                  className="px-2 py-1 rounded bg-slate-800 border border-slate-700 text-slate-200 hover:bg-slate-700 text-xs font-semibold"
                >
                  Go
                </button>
              </form>
              <button
                onClick={handleRefreshVolHistory}
                disabled={refreshingHist}
                className="px-2.5 py-1 rounded border border-slate-700 bg-slate-900 text-slate-300 hover:text-white text-xs font-semibold inline-flex items-center gap-1"
              >
                <RefreshCw className={`h-3 w-3 ${refreshingHist ? "animate-spin" : ""}`} />
                <span>Vol DB</span>
              </button>
              <button
                onClick={() => fetchDashboard(selectedTicker, true)}
                className="px-3 py-1 rounded border border-cyan-500/50 bg-cyan-950/40 text-cyan-300 hover:bg-cyan-900/50 text-xs font-semibold"
              >
                {loading ? "Scanning..." : "↻ Sync Live Data"}
              </button>
              <Link
                href="/options-replay"
                className="px-2.5 py-1 rounded border border-slate-700 bg-slate-900 text-slate-300 hover:border-cyan-500/60 hover:text-cyan-200 text-xs font-mono font-semibold inline-flex items-center gap-1 transition"
              >
                <span>Historical Options Replay &rarr;</span>
              </Link>
              <ExplainPageLink slug="options-lab" />
            </div>
          </div>

          {/* PROJECT-GLOBAL MACRO REGIME ALIGNMENT STRIP */}
          <div className="rounded-lg border border-slate-800 bg-slate-900/80 p-3.5 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/80 pb-2">
              <div className="flex flex-wrap items-center gap-2">
                <span className="px-2 py-0.5 rounded bg-blue-500/20 border border-blue-500/40 text-blue-300 text-xs font-mono font-semibold">
                  GRID: {regime?.active_regime_label || w13?.macro_alignment?.grid_regime || "—"} &amp; {regime?.hedgeye_quad || w13?.macro_alignment?.us_monthly_quad || "—"}
                  {regime?.hedgeye_forward_1q ? ` → Fwd ${regime.hedgeye_forward_1q}` : ""}
                </span>
                {(regime?.vp_macro_risk_score ?? w13?.macro_alignment?.vp_macro_risk_score) != null && (
                  <span className="px-2 py-0.5 rounded bg-purple-950/60 border border-purple-700/50 text-purple-200 text-xs font-mono">
                    VP Risk: {regime?.vp_macro_risk_score ?? w13?.macro_alignment?.vp_macro_risk_score}/100 ({regime?.vp_macro_risk_regime || w13?.macro_alignment?.vp_macro_risk_regime || "—"})
                  </span>
                )}
                {regime?.composite_pmi_equiv != null && (
                  <span className="px-2 py-0.5 rounded bg-emerald-950/50 border border-emerald-700/40 text-emerald-200 text-xs font-mono">
                    75/25 PMI: {regime.composite_pmi_equiv} &amp; Labor: {regime.labor_leading_score}/100
                  </span>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-3 text-xs font-mono">
                <span className="text-slate-400">
                  <MetricTip term="NET LIQUIDITY">Fed Net Liq</MetricTip>:{" "}
                  <strong className="text-emerald-400">
                    {regime?.net_liquidity_usd_bn != null ? `$${regime.net_liquidity_usd_bn}B` : "—"}
                  </strong>{" "}
                  ({regime?.net_liquidity_4w_roc_bn != null ? `${regime.net_liquidity_4w_roc_bn >= 0 ? "+" : ""}${regime.net_liquidity_4w_roc_bn}B 4W` : "—"})
                </span>
                <span className="text-slate-400">
                  <MetricTip term="ACCORD 2.0">Accord Prob</MetricTip>:{" "}
                  <strong className="text-amber-400">{regime?.accord_2_0_prob != null ? `${regime.accord_2_0_prob}%` : "—"}</strong>
                </span>
              </div>
            </div>

            {(() => {
              const glTap = regime?.global_liquidity_tap ?? intel?.zulauf_context?.global_liquidity_tap;
              if (!glTap) return null;
              return (
                <div className="grid grid-cols-2 lg:grid-cols-4 gap-2 pt-2 border-t border-slate-800/80 text-[11px] font-mono">
                  <div className="px-2.5 py-1.5 rounded bg-slate-900/70 border border-slate-800 min-w-0">
                    <div className="text-[10px] text-slate-400">
                      <MetricTip term="NET LIQUIDITY">1. US Net Liq</MetricTip>
                    </div>
                    <div className="font-bold text-white whitespace-normal break-words">
                      ${Number(glTap.us_net_liq?.net_liquidity_bn ?? regime?.net_liquidity_usd_bn ?? 0).toLocaleString()}B{" "}
                      <span className={Number(glTap.us_net_liq?.roc_4w_pct ?? 0) >= 0 ? "text-emerald-400" : "text-rose-400"}>
                        ({Number(glTap.us_net_liq?.roc_4w_pct ?? 0) >= 0 ? "+" : ""}{glTap.us_net_liq?.roc_4w_pct ?? 0}% 4W)
                      </span>
                    </div>
                  </div>
                  <div className="px-2.5 py-1.5 rounded bg-slate-900/70 border border-slate-800 min-w-0">
                    <div className="text-[10px] text-slate-400">
                      <MetricTip term="2Y VS FED FUNDS">2. 2Y vs. Fed Funds</MetricTip>
                    </div>
                    <div
                      className={`font-bold whitespace-normal break-words ${glTap.two_year_vs_fed_funds?.tone === "rose"
                        ? "text-rose-400"
                        : glTap.two_year_vs_fed_funds?.tone === "amber"
                          ? "text-amber-300"
                          : "text-slate-200"
                        }`}
                    >
                      {glTap.two_year_vs_fed_funds?.label || "—"}
                    </div>
                  </div>
                  <div className="px-2.5 py-1.5 rounded bg-slate-900/70 border border-slate-800 min-w-0">
                    <div className="text-[10px] text-slate-400">
                      <MetricTip term="YEN CARRY TAP">3. Yen Carry Tap</MetricTip>
                    </div>
                    <div
                      className={`font-bold whitespace-normal break-words ${glTap.yen_carry_tap?.tone === "rose"
                        ? "text-rose-400"
                        : glTap.yen_carry_tap?.tone === "amber"
                          ? "text-amber-300"
                          : "text-emerald-400"
                        }`}
                    >
                      USD/JPY {Number(glTap.yen_carry_tap?.chg_20d_pct ?? 0) >= 0 ? "+" : ""}{glTap.yen_carry_tap?.chg_20d_pct ?? 0}% &bull; {glTap.yen_carry_tap?.label || "Carry Open"}
                    </div>
                  </div>
                  <div className="px-2.5 py-1.5 rounded bg-slate-900/70 border border-slate-800 min-w-0">
                    <div className="text-[10px] text-slate-400">
                      <MetricTip term="HY CREDIT STRESS">4. HY Credit Stress</MetricTip>
                    </div>
                    <div
                      className={`font-bold whitespace-normal break-words ${glTap.hy_credit_stress?.tone === "rose"
                        ? "text-rose-400"
                        : glTap.hy_credit_stress?.tone === "amber"
                          ? "text-amber-300"
                          : "text-emerald-400"
                        }`}
                    >
                      OAS {glTap.hy_credit_stress?.hy_oas_pct ?? "—"}% ({Number(glTap.hy_credit_stress?.chg_20d_bps ?? 0) >= 0 ? "+" : ""}{glTap.hy_credit_stress?.chg_20d_bps ?? 0} bps) &bull; {glTap.hy_credit_stress?.label || "Calm"}
                    </div>
                  </div>
                </div>
              );
            })()}

            <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-mono">
              <div className="flex flex-wrap gap-3">
                <Link href="/42-macro" className="text-cyan-400 hover:text-cyan-300 transition">
                  &rarr; 42 Macro GRID
                </Link>
                <Link href="/vp-radar" className="text-cyan-400 hover:text-cyan-300 transition">
                  &rarr; VP Radar &amp; Capital Cycle
                </Link>
                <Link href="/liquidity-allocation" className="text-cyan-400 hover:text-cyan-300 transition">
                  &rarr; Liquidity Allocation
                </Link>
                <Link href="/trade-ideas-2" className="text-cyan-400 hover:text-cyan-300 transition">
                  &rarr; Trade Ideas
                </Link>
                <Link href="/scenarios" className="text-cyan-400 hover:text-cyan-300 transition">
                  &rarr; Forward Scenarios
                </Link>
                <Link href="/options-replay" className="text-cyan-400 hover:text-cyan-300 transition">
                  &rarr; Historical Options Replay
                </Link>
                <Link href={`/stock-analysis?ticker=${selectedTicker}`} className="text-amber-400 hover:text-amber-300 transition font-semibold">
                  &rarr; Analyze ${selectedTicker} in Stock Analysis
                </Link>
              </div>
            </div>
          </div>

          {/* TOP DUAL-CLOCK MASTER VERDICT BANNER */}
          {mv && (
            <div className="rounded-xl border border-cyan-500/40 bg-gradient-to-r from-[#091224] via-[#0d1930] to-[#091224] p-4 space-y-2.5 shadow-lg">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/90 pb-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-[11px] font-mono uppercase tracking-wider text-cyan-400 font-bold">
                    Verdict (${mv.ticker})
                  </span>
                  <span className="px-2.5 py-0.5 rounded-full border border-cyan-500/40 bg-cyan-950/70 text-cyan-200 text-xs font-mono font-bold">
                    {mv.scenario_label} &bull; {mv.probability_band} Base Rate
                  </span>
                  <span
                    className={`px-2.5 py-0.5 rounded-full border text-xs font-mono font-bold ${INTEL_TONE_STYLES[mv.alignment_tone || "slate"] || INTEL_TONE_STYLES.slate
                      }`}
                  >
                    {mv.clock_alignment}
                  </span>
                </div>
                <span
                  className={`px-2.5 py-0.5 rounded border text-xs font-mono font-bold ${INTEL_TONE_STYLES[mv.dominant_driver_tone || "slate"] || INTEL_TONE_STYLES.slate
                    }`}
                >
                  Driver: {mv.dominant_driver_label}
                </span>
              </div>

              <div className="grid grid-cols-1 lg:grid-cols-1 gap-1 text-xs">
                <div className="space-y-1">
                  <p className="text-slate-200 font-sans leading-relaxed">
                    <strong className="font-mono text-amber-300">Dominance Override:</strong>{" "}
                    {mv.dominant_driver_summary}
                  </p>
                  <p className="text-slate-300 font-sans leading-relaxed">
                    <strong className="font-mono text-cyan-300">Cross-Clock Sync:</strong>{" "}
                    {mv.alignment_note || mv.scenario_summary}
                  </p>
                </div>
                <div className="rounded-lg border border-slate-800 bg-[#080d17] p-2.5 space-y-2">
                  {mv.sleeve_playbook && (
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 pb-2 border-b border-slate-800/80">
                      <div className="rounded bg-slate-900/70 border border-slate-800 p-2 min-w-0 space-y-0.5">
                        <div className="text-[10px] font-mono uppercase tracking-wider text-slate-400 font-bold">
                          <MetricTip term="CORE HEDGE OVERLAY">Secular Core Action</MetricTip>
                        </div>
                        <div
                          className={`text-[11px] font-mono font-bold whitespace-normal break-words ${INTEL_TEXT_STYLES[mv.sleeve_playbook.secular_core?.tone || "emerald"] || INTEL_TEXT_STYLES.emerald
                            }`}
                        >
                          {mv.sleeve_playbook.secular_core?.badge_label}
                        </div>
                        <p className="text-[11px] text-slate-300 font-sans leading-snug">
                          {mv.sleeve_playbook.secular_core?.rationale}
                        </p>
                      </div>
                      <div className="rounded bg-slate-900/70 border border-slate-800 p-2 min-w-0 space-y-0.5">
                        <div className="text-[10px] font-mono uppercase tracking-wider text-slate-400 font-bold">
                          <MetricTip term="SLEEPING POINT">Cyclical Sleeve Action</MetricTip>
                        </div>
                        <div
                          className={`text-[11px] font-mono font-bold whitespace-normal break-words ${INTEL_TEXT_STYLES[mv.sleeve_playbook.cyclical_tactical?.tone || "amber"] || INTEL_TEXT_STYLES.amber
                            }`}
                        >
                          {mv.sleeve_playbook.cyclical_tactical?.badge_label}
                        </div>
                        <p className="text-[11px] text-slate-300 font-sans leading-snug">
                          {mv.sleeve_playbook.cyclical_tactical?.rationale}
                        </p>
                      </div>
                    </div>
                  )}
                  <div className="text-[10px] font-mono uppercase tracking-wider text-emerald-400 font-bold">
                    Live Actionable Takeaways
                  </div>
                  <ul className="space-y-1 text-xs text-slate-200 font-sans">
                    {(mv.actionable_ideas || []).map((idea: string, idx: number) => (
                      <li key={idx} className="flex items-start gap-1.5 leading-snug">
                        <ArrowRight className="h-3 w-3 text-emerald-400 shrink-0 mt-0.5" />
                        <span>{idea}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              </div>
            </div>
          )}
        </section>

        {/* =====================================================================
            MODULE 1 — CLOCK 1: EVENT-ANCHORED DEALER MICROSTRUCTURE (NEXT MONTHLY OPEX)
           ===================================================================== */}
        {(c1 || m1) && (
          <section className="rounded-xl border border-cyan-500/40 bg-[#111827] p-5 space-y-4 shadow-xl">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
              <div>
                <span className="text-xs font-mono uppercase tracking-wider text-cyan-400 font-bold">
                  Module 1 &bull; Event-Anchored Dealer Microstructure (Next Weekly &amp; Monthly OPEX)
                </span>
                <h2 className="text-base font-bold text-white mt-0.5">
                  ${selectedTicker} Dealer <MetricTip term="DEALER GEX">GEX</MetricTip>, <MetricTip term="VGEX">vGEX</MetricTip>,{" "}
                  <MetricTip term="VEX">Vanna (VEX)</MetricTip>, <MetricTip term="CEX">Charm (CEX)</MetricTip> &amp;{" "}
                  <MetricTip term="BREEDEN-LITZENBERGER">Breeden-Litzenberger OPEX Density</MetricTip>
                </h2>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {c1 && (
                  <span
                    className={`px-3 py-1 rounded-full border text-xs font-mono font-bold ${c1.opex_pin_flag === "HIGH_PINNING_AND_POST_OPEX_UNPIN_RISK"
                      ? "bg-rose-950/80 border-rose-500/60 text-rose-300"
                      : c1.opex_pin_flag === "ELEVATED_OPEX_GRAVITY"
                        ? "bg-amber-950/80 border-amber-500/60 text-amber-300"
                        : "bg-slate-900 border-slate-700 text-cyan-300"
                      }`}
                  >
                    {c1.opex_pin_flag?.replace(/_/g, " ")}
                  </span>
                )}
                {m1?.gamma_regime_classification && (
                  <span className="px-2.5 py-1 rounded-full bg-slate-800 border border-slate-700 text-xs font-mono text-slate-300">
                    {m1.gamma_regime_classification}
                  </span>
                )}
                {m1 && (
                  <span
                    className={`px-3 py-1 rounded-full border text-xs font-mono font-semibold ${statusBadgeStyle(
                      m1.signal_status
                    )}`}
                  >
                    {statusLabelText(m1.signal_status)}
                  </span>
                )}
              </div>
            </div>

            {c1 && (
              <>

                {/* 6 Clock 1 KPI Cards (3 Cards x 2 Rows) */}
                <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5 font-mono text-xs">
                  {/* Row 1, Card 1: Next Monthly OPEX */}
                  <div className="p-3 rounded-lg bg-[#090e18] border border-slate-800 h-full flex flex-col justify-between min-w-0">
                    <div>
                      <div className="text-slate-400 text-[10px] leading-tight">
                        <MetricTip term="OPEX CALENDAR">Next Monthly OPEX</MetricTip>
                      </div>
                      <div className="text-xs font-black text-cyan-300 mt-0.5 leading-tight">
                        {c1.next_monthly_opex} ({c1.days_to_opex}d)
                      </div>
                      <IntelBadgePill badge={badges.opex_calendar} showNote={false} compact />
                    </div>
                    <div className="text-[10px] text-slate-500 mt-0.5 leading-tight">
                      {c1.is_quarterly_opex ? "Quarterly" : "Monthly"} &bull; Wk: {c1.next_weekly_exp} ({c1.days_to_weekly}d)
                    </div>
                  </div>

                  {/* Row 1, Card 2: OPEX Unpin Risk */}
                  <div className="p-3 rounded-lg bg-[#090e18] border border-slate-800 h-full flex flex-col justify-between min-w-0">
                    <div>
                      <div className="text-slate-400 text-[10px] leading-tight whitespace-normal">
                        <MetricTip term="OPEX UNPIN RISK">OPEX Unpin Risk</MetricTip>
                      </div>
                      <div className="text-xs font-black text-amber-300 mt-0.5 leading-tight">
                        {c1.opex_gamma_share_pct}% <span className="text-[10px] text-slate-400">|GEX|</span>
                      </div>
                      <IntelBadgePill badge={badges.opex_unpin} showNote={false} compact />
                    </div>
                    <div className="text-[10px] text-slate-500 mt-0.5 leading-tight">
                      OPEX Net: {c1.opex_net_gex_m >= 0 ? "+" : ""}{c1.opex_net_gex_m}M
                    </div>
                  </div>

                  {/* Row 1, Card 3: Volume Regime vs. Historical ADV */}
                  <div className="p-3 rounded-lg bg-[#090e18] border border-slate-800 h-full flex flex-col justify-between min-w-0">
                    <div>
                      <div className="flex flex-wrap items-baseline justify-between gap-x-1.5 gap-y-0.5">
                        <span className="text-slate-400 text-[10px] leading-tight whitespace-normal">
                          <MetricTip term="VOLUME REGIME">Volume Regime</MetricTip>
                        </span>
                        {c1.volume_context?.available && (
                          <div
                            className={`text-[10px] font-bold leading-tight whitespace-normal break-words ${SHORT_TAG_TEXT_STYLES[c1.volume_context.volume_regime_color] || SHORT_TAG_TEXT_STYLES.GRAY
                              }`}
                          >
                            {c1.volume_context.volume_regime_label}
                          </div>
                        )}
                      </div>
                      {c1.volume_context?.available ? (
                        <>
                          <div className="text-xs font-black text-white mt-0.5 leading-tight">
                            20d ADV: {formatAdvUsdM(c1.volume_context.adv_20d_usd_m)}{" "}
                            <span className="text-[10px] font-normal text-slate-500">
                              (60d: {formatAdvUsdM(c1.volume_context.adv_60d_usd_m)})
                            </span>
                          </div>
                          <IntelBadgePill badge={badges.volume_regime} showNote={false} compact />
                          <div className="text-[10px] text-slate-300 mt-0.5 leading-tight">
                            <div>
                              Last ({c1.volume_context.last_session_date?.slice(5)}):{" "}
                              <strong className="text-cyan-300">{c1.volume_context.yesterday_vs_adv_pct}%</strong>
                              {" "}• 5d:{" "}
                              <strong className="text-cyan-300">{c1.volume_context.last_week_vs_adv_pct}%</strong>
                            </div>
                          </div>
                        </>
                      ) : (
                        <div className="text-[10px] text-slate-500 mt-1">OHLCV ADV unavailable</div>
                      )}
                    </div>
                    {c1.volume_context?.available && (
                      <div className="text-[9px] text-slate-400 mt-1 pt-0.5 border-t border-slate-800/80 leading-tight">
                        {c1.volume_context.dealer_dominance_note}
                      </div>
                    )}
                  </div>

                  {/* Row 2, Card 1: Net GEX Regime (SPX/SPY/QQQ/IWM Guardrail) */}
                  <div className="p-3 rounded-lg bg-[#090e18] border border-slate-800 h-full flex flex-col justify-between min-w-0">
                    <div>
                      <div className="flex flex-wrap items-baseline justify-between gap-x-1.5 gap-y-0.5">
                        <span className="text-slate-400 text-[10px] leading-tight whitespace-normal">
                          <MetricTip term={isGexDisabled ? "SINGLE-STOCK GEX GUARDRAIL" : "NET GEX REGIME"}>
                            Net GEX Regime
                          </MetricTip>
                        </span>
                        {!isGexDisabled && c1.gex_strength && (
                          <div
                            className={`text-[10px] font-bold leading-tight whitespace-normal break-words ${SHORT_TAG_TEXT_STYLES[c1.gex_strength.color] || SHORT_TAG_TEXT_STYLES.GRAY
                              }`}
                          >
                            {c1.gex_strength.label}
                          </div>
                        )}
                      </div>
                      {isGexDisabled ? (
                        <div className="text-[11px] font-bold text-amber-300 mt-1 leading-snug">
                          DISABLED (OBSERVABLE SURFACE ONLY)
                        </div>
                      ) : (
                        <>
                          <div className={`text-xs font-black mt-0.5 leading-tight ${(c1.net_gex_m ?? 0) >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                            {(c1.net_gex_m ?? 0) >= 0 ? "+" : ""}{c1.net_gex_m}M <span className="text-[10px] text-slate-400">/ 1%</span>
                          </div>
                          <IntelBadgePill badge={badges.net_gex} showNote={Boolean(badges.net_gex?.relation_note?.includes("Override"))} compact />
                        </>
                      )}
                    </div>
                    <div className="text-[10px] text-slate-400 mt-0.5 leading-tight">
                      {isGexDisabled ? (
                        <span>Single-stock OI GEX signs invert during call squeezes; see RV Cone &amp; Spot-Vol below.</span>
                      ) : (
                        <>
                          <div>
                            <MetricTip term="GAMMA FLIP">Flip</MetricTip> ${c1.gamma_flip} &bull; ${c1.put_wall}–${c1.call_wall}
                          </div>
                          {c1.gex_strength && (
                            <div className="text-slate-500">
                              {c1.gex_strength.pct_of_adv}% ADV &bull; {c1.gex_strength.dte_used} DTE
                            </div>
                          )}
                        </>
                      )}
                    </div>
                  </div>

                  {/* Row 2, Card 2: Vanna (VEX) */}
                  <div className="p-3 rounded-lg bg-[#090e18] border border-slate-800 h-full flex flex-col justify-between min-w-0">
                    <div>
                      <div className="flex flex-wrap items-baseline justify-between gap-x-1.5 gap-y-0.5">
                        <span className="text-slate-400 text-[10px] leading-tight whitespace-normal">
                          <MetricTip term="VEX">Vanna (VEX)</MetricTip>
                        </span>
                        {c1.vanna_strength && (
                          <div
                            className={`text-[10px] font-bold leading-tight whitespace-normal break-words ${SHORT_TAG_TEXT_STYLES[c1.vanna_strength.color] || SHORT_TAG_TEXT_STYLES.GRAY
                              }`}
                          >
                            {c1.vanna_strength.label}
                          </div>
                        )}
                      </div>
                      <div className={`text-xs font-black mt-0.5 leading-tight ${c1.total_vex_m >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                        {c1.total_vex_m >= 0 ? "+" : ""}{c1.total_vex_m}M
                      </div>
                      <IntelBadgePill badge={badges.vanna} showNote={Boolean(badges.vanna?.relation_note?.includes("Catalyst"))} compact />
                    </div>
                    <div className="text-[10px] text-slate-500 mt-0.5 leading-tight">
                      <div>Delta / −1% IV crush</div>
                      {c1.vanna_strength && (
                        <div>
                          {c1.vanna_strength.pct_of_adv}% ADV &bull; {c1.vanna_strength.dte_used} DTE
                        </div>
                      )}
                    </div>
                  </div>

                  {/* Row 2, Card 3: Charm (CEX) */}
                  <div className="p-3 rounded-lg bg-[#090e18] border border-slate-800 h-full flex flex-col justify-between min-w-0">
                    <div>
                      <div className="flex flex-wrap items-baseline justify-between gap-x-1.5 gap-y-0.5">
                        <span className="text-slate-400 text-[10px] leading-tight whitespace-normal">
                          <MetricTip term="CEX">Charm (CEX)</MetricTip>
                        </span>
                        {c1.charm_strength && (
                          <div
                            className={`text-[10px] font-bold leading-tight whitespace-normal break-words ${SHORT_TAG_TEXT_STYLES[c1.charm_strength.color] || SHORT_TAG_TEXT_STYLES.GRAY
                              }`}
                          >
                            {c1.charm_strength.label}
                          </div>
                        )}
                      </div>
                      <div className={`text-xs font-black mt-0.5 leading-tight ${c1.total_cex_m >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                        {c1.total_cex_m >= 0 ? "+" : ""}{c1.total_cex_m}M
                      </div>
                      <IntelBadgePill badge={badges.charm} showNote={Boolean(badges.charm?.relation_note?.includes("Faded"))} compact />
                    </div>
                    <div className="text-[10px] text-slate-500 mt-0.5 leading-tight">
                      <div>Mechanical flow / day</div>
                      {c1.charm_strength && (
                        <div>
                          {c1.charm_strength.pct_of_adv}% ADV &bull; {c1.charm_strength.dte_used} DTE
                        </div>
                      )}
                    </div>
                  </div>
                </div>

                {/* Shared Clock 1 Strike Zoom Bar & Intraday vGEX Divergence Strip */}
                {(() => {
                  const rawLadder: any[] = c1.strike_ladder || (c1.strike_profile || []).map((r: any) => ({
                    ...r,
                    dist_from_spot_pct: liveSpot ? Number((((r.strike - liveSpot) / liveSpot) * 100).toFixed(2)) : 0,
                    call_gex_m: Number(r.net_gex_m) >= 0 ? r.net_gex_m : 0,
                    put_gex_m: Number(r.net_gex_m) < 0 ? r.net_gex_m : 0,
                    net_vgex_m: r.vgex_m ?? 0,
                    net_vanna_m: r.vex_m ?? 0,
                    net_charm_m: r.cex_m ?? 0,
                    call_oi: r.call_oi ?? 0,
                    put_oi: r.put_oi ?? 0,
                    total_oi: Number(r.call_oi ?? 0) + Number(r.put_oi ?? 0),
                    call_vol: 0,
                    put_vol: 0,
                    total_vol: 0,
                    vol_to_oi_ratio: 0,
                  }));
                  const safeNum = (v: any): number => {
                    const n = Number(v);
                    return Number.isFinite(n) ? n : 0;
                  };
                  const normalizedLadder = rawLadder.map((r: any) => ({
                    ...r,
                    strike: safeNum(r.strike),
                    dist_from_spot_pct: safeNum(r.dist_from_spot_pct),
                    call_gex_m: safeNum(r.call_gex_m),
                    put_gex_m: safeNum(r.put_gex_m),
                    net_gex_m: safeNum(r.net_gex_m),
                    call_vgex_m: safeNum(r.call_vgex_m),
                    put_vgex_m: safeNum(r.put_vgex_m),
                    net_vgex_m: safeNum(r.net_vgex_m),
                    net_vanna_m: safeNum(r.net_vanna_m),
                    net_charm_m: safeNum(r.net_charm_m),
                    call_oi: safeNum(r.call_oi),
                    put_oi: safeNum(r.put_oi),
                    total_oi: safeNum(r.total_oi ?? (safeNum(r.call_oi) + safeNum(r.put_oi))),
                    call_vol: safeNum(r.call_vol),
                    put_vol: safeNum(r.put_vol),
                    total_vol: safeNum(r.total_vol ?? (safeNum(r.call_vol) + safeNum(r.put_vol))),
                    vol_to_oi_ratio: safeNum(r.vol_to_oi_ratio),
                  }));
                  const zoomedLadder = normalizedLadder.filter((item) => {
                    const dist = item.dist_from_spot_pct ?? (liveSpot ? ((item.strike - liveSpot) / liveSpot) * 100 : 0);
                    return Math.abs(dist) <= zoomPct;
                  });
                  const activeLadder = zoomedLadder.length >= 3 ? zoomedLadder : normalizedLadder;
                  const dynamicBarSize = Math.max(4, Math.min(14, Math.floor(320 / Math.max(1, activeLadder.length))));
                  const formatLeftAxis = (v: any): string => {
                    const num = Number(v);
                    if (!Number.isFinite(num)) return "0";
                    if (chart1AMode === "oi_vs_vol") {
                      return Math.abs(num) >= 1000 ? `${(num / 1000).toFixed(num % 1000 === 0 ? 0 : 1)}k` : `${Math.round(num)}`;
                    }
                    const absN = Math.abs(num);
                    const sgn = num < 0 ? "-" : "";
                    return `${sgn}$${absN >= 10 ? absN.toFixed(0) : absN.toFixed(1)}M`;
                  };
                  const formatRightAxis = (v: any): string => {
                    const num = Number(v);
                    if (!Number.isFinite(num)) return "0";
                    const absN = Math.abs(num);
                    const sgn = num < 0 ? "-" : "";
                    return `${sgn}$${absN >= 10 ? absN.toFixed(0) : absN.toFixed(1)}M`;
                  };
                  const minK = activeLadder.length ? activeLadder[0].strike : (liveSpot ? liveSpot * (1 - zoomPct / 100) : 0);
                  const maxK = activeLadder.length ? activeLadder[activeLadder.length - 1].strike : (liveSpot ? liveSpot * (1 + zoomPct / 100) : 1000);

                  const spotRef = nearestStrike(activeLadder, liveSpot);
                  const flipRef = nearestStrike(activeLadder, c1.gamma_flip);
                  const callWallRef = nearestStrike(activeLadder, c1.call_wall);
                  const putWallRef = nearestStrike(activeLadder, c1.put_wall);

                  const rawDensity: any[] = bl?.density_curve || [];
                  const zoomedDensity = rawDensity.filter((pt) => {
                    const dist = pt.dist_from_spot_pct ?? (liveSpot ? ((pt.strike - liveSpot) / liveSpot) * 100 : 0);
                    return Math.abs(dist) <= zoomPct;
                  });
                  const activeDensity = zoomedDensity.length >= 5 ? zoomedDensity : rawDensity;
                  const dMinK = activeDensity.length ? activeDensity[0].strike : minK;
                  const dMaxK = activeDensity.length ? activeDensity[activeDensity.length - 1].strike : maxK;

                  const vgDiv = c1.vgex_divergence;
                  const vgStatus = vgDiv?.oi_vs_vgex_status || "WALLS_CONFIRMED";

                  return (
                    <>
                      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg bg-[#090e18] border border-slate-800 px-3.5 py-2.5 text-xs font-mono">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-slate-400 uppercase font-bold">Strike Zoom:</span>
                          {[
                            { pct: 3 as const, label: "±3% (Tight)" },
                            { pct: 6 as const, label: "±6% (Default)" },
                            { pct: 10 as const, label: "±10% (Full)" },
                          ].map((zp) => (
                            <button
                              key={zp.pct}
                              onClick={() => setZoomPct(zp.pct)}
                              className={`px-2.5 py-1 rounded border transition ${zoomPct === zp.pct
                                ? "bg-cyan-950 border-cyan-500 text-cyan-200 font-bold"
                                : "bg-slate-900 border-slate-800 text-slate-400 hover:text-slate-200"
                                }`}
                            >
                              {zp.label}
                            </button>
                          ))}
                          <span className="text-slate-500 ml-1">({activeLadder.length} active strikes)</span>
                        </div>

                        {vgDiv && (
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="text-slate-400">
                              <MetricTip term="VGEX">Intraday vGEX Walls</MetricTip>:{" "}
                              <strong className="text-rose-300">${vgDiv.vgex_put_wall}</strong> /{" "}
                              <strong className="text-emerald-300">${vgDiv.vgex_call_wall}</strong>
                            </span>
                            {badges.vgex_walls ? (
                              <span
                                className={`px-2 py-0.5 rounded border font-bold text-[11px] ${INTEL_TONE_STYLES[badges.vgex_walls.tone || "slate"] || INTEL_TONE_STYLES.slate
                                  }`}
                              >
                                {badges.vgex_walls.icon} {badges.vgex_walls.label}
                              </span>
                            ) : (
                              <span
                                className={`px-2 py-0.5 rounded border font-bold text-[11px] ${vgStatus === "BREAKOUT_REPRICING_UP"
                                  ? "bg-emerald-950/70 border-emerald-500/50 text-emerald-300"
                                  : vgStatus === "BREAKDOWN_REPRICING_DOWN"
                                    ? "bg-rose-950/70 border-rose-500/50 text-rose-300"
                                    : "bg-slate-900 border-slate-700 text-cyan-300"
                                  }`}
                              >
                                {vgStatus.replace(/_/g, " ")}
                              </span>
                            )}
                          </div>
                        )}
                      </div>

                      {/* Row 1 (Clock 1): Charts 1A & 1B Full Page Width */}
                      <div className="space-y-4">
                        {/* Chart 1A: Granular Strike Exposure Profile (Hidden for Single Stocks via GEX Guardrail) */}
                        {isGexDisabled ? (
                          <div className="p-4 rounded-xl bg-amber-950/20 border border-amber-500/40 text-xs font-mono space-y-1.5">
                            <div className="flex items-center gap-2 font-bold text-amber-300">
                              <MetricTip term="SINGLE-STOCK GEX GUARDRAIL">
                                OI-Assumed GEX Walls Hidden for ${selectedTicker} (DISABLED_OBSERVABLE_SURFACE_ONLY)
                              </MetricTip>
                            </div>
                            <p className="text-slate-300 font-sans text-xs leading-relaxed">
                              OI-assumed dealer GEX (&ldquo;Call Walls&rdquo; / &ldquo;Put Walls&rdquo;) is restricted strictly to benchmark index ETFs (SPY, SPX, QQQ, IWM).
                              Single stocks drive flow via retail call buying (dealers short upside gamma), so signals below use Observable Zero-Mean RV Cones, 20D Spot-Vol Correlation, and 25-Delta Risk Reversals instead.
                            </p>
                          </div>
                        ) : (
                        <div className="p-4 rounded-xl bg-[#090e18] border border-slate-800 space-y-3">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="text-xs font-mono font-bold text-slate-200 uppercase">
                                Chart 1A &bull; Granular Strike Exposure Profile (${selectedTicker})
                              </span>
                              <ChartGuideTip term="CHART 1A" />
                            </div>
                            <div className="flex flex-wrap items-center gap-1 font-mono text-[10px]">
                              {[
                                { k: "split_gex", lbl: "Split GEX (Calls vs Puts)" },
                                { k: "oi_vs_vgex", lbl: "OI GEX vs. Intraday vGEX" },
                                { k: "oi_vs_vol", lbl: "OI vs. Intraday Vol" },
                                { k: "vanna", lbl: "Vanna (VEX)" },
                                { k: "charm", lbl: "Charm (CEX)" },
                              ].map((tab) => (
                                <button
                                  key={tab.k}
                                  onClick={() => setChart1AMode(tab.k as any)}
                                  className={`px-2 py-1 rounded border transition ${chart1AMode === tab.k
                                    ? "bg-cyan-950 border-cyan-600 text-cyan-200 font-bold"
                                    : "bg-slate-900 border-slate-800 text-slate-400 hover:text-slate-200"
                                    }`}
                                >
                                  {tab.lbl}
                                </button>
                              ))}
                            </div>
                          </div>

                          <div className="w-full h-[380px]">
                            <ResponsiveContainer width="100%" height={380}>
                              <ComposedChart
                                key={`${selectedTicker}-${chart1AMode}-${zoomPct}-${activeLadder.length}`}
                                data={activeLadder}
                                stackOffset={chart1AMode === "split_gex" ? "sign" : "none"}
                                barCategoryGap="10%"
                                margin={{ top: 28, right: 16, left: 4, bottom: 0 }}
                              >
                                <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                                <XAxis
                                  dataKey="strike"
                                  type="category"
                                  interval="preserveStartEnd"
                                  minTickGap={22}
                                  tickFormatter={(v) => `$${Math.round(Number(v))}`}
                                  tick={{ fill: "#94a3b8", fontSize: 10 }}
                                />
                                <YAxis
                                  yAxisId="left"
                                  width={58}
                                  domain={["auto", "auto"]}
                                  tick={{ fill: "#94a3b8", fontSize: 10 }}
                                  tickFormatter={formatLeftAxis}
                                />
                                {chart1AMode === "oi_vs_vgex" && (
                                  <YAxis
                                    yAxisId="right"
                                    orientation="right"
                                    width={58}
                                    domain={["auto", "auto"]}
                                    tick={{ fill: "#fbbf24", fontSize: 10 }}
                                    tickFormatter={formatRightAxis}
                                  />
                                )}
                                <Tooltip content={<StrikeLadderTooltip />} />
                                <Legend wrapperStyle={{ fontSize: "10px" }} />
                                <ReferenceLine yAxisId="left" y={0} stroke="#475569" />
                                {spotRef != null && (
                                  <ReferenceLine yAxisId="left" x={spotRef} stroke="#ffffff" strokeDasharray="4 4" label={{ value: "Spot", position: "insideTop", dy: 10, fill: "#ffffff", fontSize: 10 }} />
                                )}
                                {flipRef != null && (
                                  <ReferenceLine yAxisId="left" x={flipRef} stroke="#f59e0b" strokeDasharray="4 4" label={{ value: "Flip", position: "insideTop", dy: 24, fill: "#fbbf24", fontSize: 10 }} />
                                )}
                                {callWallRef != null && (
                                  <ReferenceLine yAxisId="left" x={callWallRef} stroke="#10b981" strokeDasharray="2 3" label={{ value: "Call Wall", position: "insideTop", dy: 10, fill: "#34d399", fontSize: 10 }} />
                                )}
                                {putWallRef != null && (
                                  <ReferenceLine yAxisId="left" x={putWallRef} stroke="#f43f5e" strokeDasharray="2 3" label={{ value: "Put Wall", position: "insideTop", dy: 10, fill: "#fb7185", fontSize: 10 }} />
                                )}

                                {chart1AMode === "split_gex" && (
                                  <Bar yAxisId="left" dataKey="call_gex_m" stackId="gex" name="Call GEX (+)" fill="#10b981" barSize={dynamicBarSize} isAnimationActive={false} />
                                )}
                                {chart1AMode === "split_gex" && (
                                  <Bar yAxisId="left" dataKey="put_gex_m" stackId="gex" name="Put GEX (−)" fill="#f43f5e" barSize={dynamicBarSize} isAnimationActive={false} />
                                )}
                                {chart1AMode === "split_gex" && (
                                  <Line yAxisId="left" type="monotone" dataKey="net_gex_m" name="Net GEX" stroke="#e2e8f0" strokeWidth={1.8} dot={false} isAnimationActive={false} />
                                )}

                                {chart1AMode === "oi_vs_vgex" && (
                                  <Bar yAxisId="left" dataKey="net_gex_m" name="Installed OI GEX (Left $M)" fill="#38bdf8" fillOpacity={0.75} barSize={dynamicBarSize} isAnimationActive={false} />
                                )}
                                {chart1AMode === "oi_vs_vgex" && (
                                  <Bar yAxisId="right" dataKey="net_vgex_m" name="Intraday vGEX Flow (Right $M)" fill="#f59e0b" barSize={dynamicBarSize} isAnimationActive={false} />
                                )}
                                {chart1AMode === "oi_vs_vgex" && (
                                  <Line yAxisId="right" type="monotone" dataKey="net_vgex_m" name="vGEX Flow Line (Right)" stroke="#fbbf24" strokeWidth={1.6} dot={false} isAnimationActive={false} />
                                )}

                                {chart1AMode === "oi_vs_vol" && (
                                  <Bar yAxisId="left" dataKey="total_oi" name="Total Open Interest" fill="#38bdf8" barSize={dynamicBarSize} isAnimationActive={false} />
                                )}
                                {chart1AMode === "oi_vs_vol" && (
                                  <Bar yAxisId="left" dataKey="total_vol" name="Intraday Volume" fill="#f59e0b" barSize={dynamicBarSize} isAnimationActive={false} />
                                )}

                                {chart1AMode === "vanna" && (
                                  <Bar yAxisId="left" dataKey="net_vanna_m" name="Net Vanna (VEX $M)" barSize={dynamicBarSize} isAnimationActive={false}>
                                    {activeLadder.map((entry: any, idx: number) => (
                                      <Cell key={`vanna-${idx}`} fill={Number(entry.net_vanna_m || 0) >= 0 ? "#22d3ee" : "#fb7185"} />
                                    ))}
                                  </Bar>
                                )}
                                {chart1AMode === "charm" && (
                                  <Bar yAxisId="left" dataKey="net_charm_m" name="Net Charm (CEX $M)" barSize={dynamicBarSize} isAnimationActive={false}>
                                    {activeLadder.map((entry: any, idx: number) => (
                                      <Cell key={`charm-${idx}`} fill={Number(entry.net_charm_m || 0) >= 0 ? "#a855f7" : "#fb7185"} />
                                    ))}
                                  </Bar>
                                )}
                              </ComposedChart>
                            </ResponsiveContainer>
                          </div>

                          <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] font-mono text-slate-400 pt-1 border-t border-slate-800/80">
                            <span>OI Put Wall: <strong className="text-rose-300">${c1.put_wall}</strong></span>
                            <span>Gamma Flip: <strong className="text-amber-300">${c1.gamma_flip}</strong></span>
                            <span>Spot: <strong className="text-white">${liveSpot}</strong></span>
                            <span>OI Call Wall: <strong className="text-emerald-300">${c1.call_wall}</strong></span>
                          </div>
                          <ChartReadoutStrip insight={chartInsights.chart_1a_strikes} />
                        </div>
                        )}

                        {/* Chart 1B: Breeden-Litzenberger OPEX Density (Always Full Width) */}
                        <div className="p-4 rounded-xl bg-[#090e18] border border-slate-800 space-y-3">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="text-xs font-mono font-bold text-slate-200 uppercase">
                                Chart 1B &bull; <MetricTip term="BREEDEN-LITZENBERGER">Breeden-Litzenberger OPEX Density</MetricTip> ({c1.next_monthly_opex})
                              </span>
                              <ChartGuideTip term="CHART 1B" />
                            </div>
                            <span className="text-[10px] font-mono text-cyan-300">
                              Magnet (Mode): <strong>${bl?.implied_mode_price ?? "—"}</strong>
                            </span>
                          </div>

                          {bl?.available && activeDensity.length > 0 ? (
                            <div className="w-full h-[300px]">
                              <ResponsiveContainer width="100%" height={300}>
                                <AreaChart data={activeDensity} margin={{ top: 20, right: 16, left: -8, bottom: 0 }}>
                                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                                  <XAxis
                                    dataKey="strike"
                                    type="number"
                                    domain={["dataMin", "dataMax"]}
                                    tickCount={11}
                                    tickFormatter={(v) => `$${Math.round(Number(v))}`}
                                    tick={{ fill: "#94a3b8", fontSize: 10 }}
                                  />
                                  <YAxis tick={{ fill: "#94a3b8", fontSize: 10 }} />
                                  <Tooltip
                                    contentStyle={{ backgroundColor: "#0f172a", borderColor: "#334155", borderRadius: "8px", fontSize: "11px" }}
                                    formatter={(val: any) => [Number(val).toFixed(5), "Risk-Neutral PDF"]}
                                    labelFormatter={(lbl) => `Strike: $${Number(lbl).toFixed(2)}`}
                                  />
                                  {liveSpot != null && liveSpot >= dMinK && liveSpot <= dMaxK && (
                                    <ReferenceLine x={liveSpot} stroke="#ffffff" strokeDasharray="4 4" label={{ value: "Spot", position: "top", fill: "#ffffff", fontSize: 10 }} />
                                  )}
                                  {bl?.implied_mode_price != null && bl.implied_mode_price >= dMinK && bl.implied_mode_price <= dMaxK && (
                                    <ReferenceLine x={bl.implied_mode_price} stroke="#22d3ee" strokeDasharray="2 3" label={{ value: "Mode", position: "top", fill: "#22d3ee", fontSize: 10 }} />
                                  )}
                                  <Area
                                    type="monotone"
                                    dataKey="probability_density"
                                    name="Risk-Neutral PDF"
                                    stroke="#22d3ee"
                                    fill="#0891b2"
                                    fillOpacity={0.35}
                                    isAnimationActive={false}
                                  />
                                </AreaChart>
                              </ResponsiveContainer>
                            </div>
                          ) : (
                            <div className="h-[300px] flex items-center justify-center text-xs font-mono text-slate-500 border border-dashed border-slate-800 rounded-lg">
                              Insufficient bid/ask call strikes on {c1.next_monthly_opex} to fit Breeden-Litzenberger spline.
                            </div>
                          )}

                          <div className="grid grid-cols-3 gap-2 text-[11px] font-mono pt-1 border-t border-slate-800/80">
                            <div>
                              <span className="text-slate-400 text-[10px] block">1σ Implied Cone (16th–84th)</span>
                              <strong className="text-cyan-300">
                                ${bl?.implied_range_1sigma?.[0] ?? "—"} – ${bl?.implied_range_1sigma?.[1] ?? "—"}
                              </strong>
                            </div>
                            <div>
                              <span className="text-slate-400 text-[10px] block">Downside −5% Tail Prob</span>
                              <strong className="text-rose-400">{bl?.tail_prob_down_5pct ?? 0}%</strong>
                            </div>
                            <div>
                              <span className="text-slate-400 text-[10px] block">Upside +5% Tail Prob</span>
                              <strong className="text-emerald-400">{bl?.tail_prob_up_5pct ?? 0}%</strong>
                            </div>
                          </div>
                          <ChartReadoutStrip insight={chartInsights.chart_1b_bl_density} />
                        </div>
                      </div>
                    </>
                  );
                })()}
              </>
            )}

            {/* MERGED FROM LIVE OPTION CHAIN GREEKS: Non-Duplicate Telemetry, Strike Roles & Verdict */}
            {m1 && (
              <div className="space-y-3 pt-2 border-t border-slate-800/80">
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 font-mono text-xs">
                  <div className="rounded-lg border border-slate-800 bg-[#090e18] p-2.5 flex items-center justify-between">
                    <span className="text-slate-400">
                      <MetricTip term="WALL CORRIDOR">Wall Corridor Position</MetricTip>
                    </span>
                    <span className="text-sm font-bold text-white">{m1.wall_corridor_pos_pct}%</span>
                  </div>
                  <div className="rounded-lg border border-slate-800 bg-[#090e18] p-2.5 flex items-center justify-between">
                    <span className="text-slate-400">
                      <MetricTip term="0DTE HEAT">Near-Term 0DTE Heat</MetricTip>
                    </span>
                    <span className="text-sm font-bold text-amber-300">{m1.near_term_0dte_heat_pct}% of Vol</span>
                  </div>
                  <div className="rounded-lg border border-slate-800 bg-[#090e18] p-2.5 flex items-center justify-between gap-2">
                    <span className="text-slate-400 shrink-0">KSPY Overlay Regime</span>
                    <span className="text-xs font-bold text-cyan-300 truncate">{m1.kspy_overlay_regime}</span>
                  </div>
                </div>

                {(m1.top_strike_Ladder || []).length > 0 && (
                  <div className="overflow-x-auto border border-slate-800 rounded-lg bg-[#090e18]">
                    <table className="w-full text-left text-xs font-mono">
                      <thead className="bg-slate-900 text-slate-400 border-b border-slate-800">
                        <tr>
                          <th className="py-2 px-3">Option Strike</th>
                          <th className="py-2 px-3">Net Dealer GEX ($Bn / 1%)</th>
                          <th className="py-2 px-3">Microstructure Role</th>
                          <th className="py-2 px-3">Dynamic Overlay Regime</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/60">
                        {(m1.top_strike_Ladder || []).map((row: any, i: number) => (
                          <tr key={i} className="hover:bg-slate-800/40">
                            <td className="py-2 px-3 font-bold text-white">${row.strike}</td>
                            <td
                              className={`py-2 px-3 font-semibold ${row.net_gex_bn >= 0 ? "text-emerald-400" : "text-rose-400"
                                }`}
                            >
                              {row.net_gex_bn >= 0 ? "+" : ""}
                              {row.net_gex_bn}B
                            </td>
                            <td className="py-2 px-3 text-cyan-300">{row.role}</td>
                            <td className="py-2 px-3 text-slate-300">{m1.kspy_overlay_regime}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}

                <div className="rounded-lg border border-slate-700 bg-slate-900/90 p-3.5 space-y-2">
                  <div className="text-xs font-bold text-white">
                    ► Plain-English Verdict ({m1.kspy_overlay_regime}):
                  </div>
                  <p className="text-xs text-slate-200 leading-relaxed font-sans">
                    {m1.plain_english_verdict}
                  </p>
                  <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-slate-800 text-xs font-mono">
                    <span className="text-cyan-300">
                      🔗 Model Complement: {m1.model_complement_and_next_step}
                    </span>
                    <Link
                      href={`/stock-analysis?ticker=${m1.ticker}`}
                      className="text-amber-400 hover:text-amber-300 font-semibold"
                    >
                      &rarr; Open ${m1.ticker} Forensic Dossier
                    </Link>
                  </div>
                </div>
              </div>
            )}

          </section>
        )}

        {/* =====================================================================
            PHASE 3 OBSERVABLE VOL SURFACE (RV CONES, SPOT-VOL CORR, 25D RR & IBKR PAYOFF)
           ===================================================================== */}
        {(obsSurf || payoffRec) && (
          <section className="rounded-xl border border-emerald-500/35 bg-[#111827] p-5 space-y-4 shadow-xl">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
              <div>
                <span className="text-xs font-mono uppercase tracking-wider text-emerald-400 font-bold">
                  Observable Vol Surface &amp; IBKR Payoff Structurer &bull; Zero-Fallback Telemetry
                </span>
                <h2 className="text-base font-bold text-white mt-0.5">
                  ${selectedTicker}{" "}
                  <MetricTip term="RV CONE">Zero-Mean RV Cone</MetricTip>,{" "}
                  <MetricTip term="SPOT-VOL CORR">20D Spot-Vol Correlation</MetricTip>,{" "}
                  <MetricTip term="25D RISK REVERSAL">25-Delta Risk Reversal</MetricTip> &amp;{" "}
                  <MetricTip term="IBKR PAYOFF">IBKR Payoff Router</MetricTip>
                </h2>
              </div>
              <div className="flex flex-wrap items-center gap-2 text-xs font-mono">
                <span
                  className={`px-2.5 py-1 rounded-full border font-bold ${
                    obsSurf?.gex_mode === "DISABLED_OBSERVABLE_SURFACE_ONLY"
                      ? "bg-amber-950/70 border-amber-500/50 text-amber-300"
                      : "bg-cyan-950/70 border-cyan-500/50 text-cyan-300"
                  }`}
                >
                  <MetricTip term="SINGLE-STOCK GEX GUARDRAIL">
                    {obsSurf?.gex_mode || "INDEX_REFERENCE_ENABLED"}
                  </MetricTip>
                </span>
                <span
                  className={`px-2.5 py-1 rounded-full border font-bold ${
                    obsSurf?.circuit_breaker_status === "RED"
                      ? "bg-rose-950/80 border-rose-500 text-rose-300"
                      : obsSurf?.circuit_breaker_status === "AMBER"
                        ? "bg-amber-950/80 border-amber-500 text-amber-300"
                        : "bg-emerald-950/80 border-emerald-500 text-emerald-300"
                  }`}
                >
                  CB: {obsSurf?.circuit_breaker_status || "UNKNOWN"}
                </span>
              </div>
            </div>

            <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
              {/* Left 2 cols: Zero-Mean Realized Volatility Cone Chart */}
              <div className="lg:col-span-2 p-4 rounded-xl bg-[#090e18] border border-slate-800 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-mono">
                  <span className="font-bold text-slate-200 uppercase">
                    <MetricTip term="RV CONE">Zero-Mean Annualized RV Cone (5D &ndash; 252D)</MetricTip>
                  </span>
                  <div className="flex flex-wrap items-center gap-3 text-[11px]">
                    <span className="text-slate-400">
                      <MetricTip term="EWMA">EWMA</MetricTip> (&lambda;=0.94): <strong className="text-cyan-300">{obsSurf?.ewma_rv_pct != null ? `${obsSurf.ewma_rv_pct}%` : "DATA_UNAVAILABLE"}</strong>
                    </span>
                    <span className="text-slate-400">
                      RV5&minus;RV60: <strong className={Number(obsSurf?.rv_curve_5d_60d ?? 0) > 0 ? "text-amber-300" : "text-emerald-300"}>
                        {obsSurf?.rv_curve_5d_60d != null ? `${Number(obsSurf.rv_curve_5d_60d) >= 0 ? "+" : ""}${obsSurf.rv_curve_5d_60d}%` : "DATA_UNAVAILABLE"}
                      </strong>
                    </span>
                    <span className="text-slate-400">
                      <MetricTip term="ZERO-MEAN VRP">VRP (30D)</MetricTip>:{" "}
                      <strong className={Number(obsSurf?.vrp_30d ?? 0) >= 0 ? "text-emerald-300" : "text-rose-400"}>
                        {obsSurf?.vrp_30d != null ? `${Number(obsSurf.vrp_30d) >= 0 ? "+" : ""}${obsSurf.vrp_30d} pts` : "DATA_UNAVAILABLE"}
                      </strong>
                      {obsSurf?.vrp_z_252d != null && ` (${Number(obsSurf.vrp_z_252d) >= 0 ? "+" : ""}${obsSurf.vrp_z_252d}σ)`}
                    </span>
                  </div>
                </div>

                {(obsSurf?.rv_cones || []).length > 0 ? (
                  <div className="w-full h-[240px]">
                    <ResponsiveContainer width="100%" height={240}>
                      <ComposedChart data={obsSurf.rv_cones}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                        <XAxis dataKey="label" stroke="#94a3b8" fontSize={11} />
                        <YAxis stroke="#94a3b8" fontSize={11} unit="%" />
                        <Tooltip
                          contentStyle={{ backgroundColor: "#0b1220", borderColor: "#334155", fontSize: "11px" }}
                        />
                        <Legend wrapperStyle={{ fontSize: "11px" }} />
                        <Line type="monotone" dataKey="p95" name="95th Pct" stroke="#fb7185" strokeDasharray="3 3" dot={false} />
                        <Line type="monotone" dataKey="p75" name="75th Pct" stroke="#f59e0b" strokeDasharray="2 2" dot={false} />
                        <Line type="monotone" dataKey="p50" name="Median (p50)" stroke="#64748b" dot={false} />
                        <Line type="monotone" dataKey="p25" name="25th Pct" stroke="#38bdf8" strokeDasharray="2 2" dot={false} />
                        <Line type="monotone" dataKey="p5" name="5th Pct" stroke="#10b981" strokeDasharray="3 3" dot={false} />
                        <Line type="monotone" dataKey="current" name="Current RV" stroke="#22d3ee" strokeWidth={3} dot={{ r: 4 }} />
                      </ComposedChart>
                    </ResponsiveContainer>
                  </div>
                ) : (
                  <div className="p-6 text-center text-xs font-mono text-slate-400">DATA_UNAVAILABLE</div>
                )}
              </div>

              {/* Right Col: Spot-Vol Correlation + 25D Risk Reversal + IBKR Payoff Recommendation */}
              <div className="space-y-3 font-mono text-xs">
                <div className="p-3.5 rounded-xl bg-[#090e18] border border-slate-800 space-y-1.5">
                  <div className="flex items-center justify-between">
                    <span className="text-slate-400 text-[11px]">
                      <MetricTip term="SPOT-VOL CORR">20D Spot-Vol Correlation</MetricTip>
                    </span>
                    <span
                      className={`px-2 py-0.5 rounded border text-[10px] font-bold ${
                        obsSurf?.spot_vol?.regime_flag === "UPSIDE_CALL_SQUEEZE"
                          ? "bg-amber-950/80 border-amber-500 text-amber-300"
                          : obsSurf?.spot_vol?.regime_flag === "NORMAL_PUT_SKEW_REGIME"
                            ? "bg-cyan-950/80 border-cyan-500 text-cyan-300"
                            : "bg-slate-900 border-slate-700 text-slate-300"
                      }`}
                    >
                      {obsSurf?.spot_vol?.regime_flag || "WARMING_UP"}
                    </span>
                  </div>
                  <div className="text-base font-black text-white">
                    {obsSurf?.spot_vol?.spot_vol_corr_20d != null
                      ? `${Number(obsSurf.spot_vol.spot_vol_corr_20d) >= 0 ? "+" : ""}${obsSurf.spot_vol.spot_vol_corr_20d}`
                      : obsSurf?.spot_vol?.status || "WARMING_UP"}
                  </div>
                  <p className="text-[11px] font-sans text-slate-300 leading-snug">
                    {obsSurf?.spot_vol?.interpretation || "Collecting daily IV & spot pairs."}
                  </p>
                </div>

                <div className="p-3.5 rounded-xl bg-[#090e18] border border-slate-800 space-y-1.5">
                  <div className="flex items-center justify-between">
                    <span className="text-slate-400 text-[11px]">
                      <MetricTip term="25D RISK REVERSAL">25-Delta Risk Reversal (Put−Call IV)</MetricTip>
                    </span>
                    {obsSurf?.call_skew_inverted && (
                      <span className="px-2 py-0.5 rounded bg-amber-950/80 border border-amber-500 text-amber-300 text-[10px] font-bold">
                        CALL_SKEW_INVERTED
                      </span>
                    )}
                  </div>
                  <div className="flex items-baseline justify-between">
                    <span className="text-base font-black text-cyan-300">
                      {obsSurf?.rr_25d != null ? `${Number(obsSurf.rr_25d) >= 0 ? "+" : ""}${obsSurf.rr_25d}%` : "DATA_UNAVAILABLE"}
                    </span>
                    <span className="text-[11px] text-slate-400">
                      1Y Pctile:{" "}
                      <strong className="text-slate-200">
                        {obsSurf?.rr_25d_pctile_1y != null ? `${obsSurf.rr_25d_pctile_1y}th` : obsSurf?.rr_25d_status || "WARMING_UP"}
                      </strong>
                    </span>
                  </div>
                </div>

                {payoffRec && (
                  <div
                    className={`p-3.5 rounded-xl border space-y-1.5 ${
                      payoffRec.short_vol_banned
                        ? "bg-rose-950/25 border-rose-500/50"
                        : "bg-emerald-950/20 border-emerald-500/40"
                    }`}
                  >
                    <div className="flex items-center justify-between">
                      <span className="text-[11px] font-bold text-emerald-300 uppercase">
                        <MetricTip term="IBKR PAYOFF">Recommended IBKR Payoff Structure</MetricTip>
                      </span>
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-900 border border-slate-700 text-slate-300">
                        {payoffRec.direction}
                      </span>
                    </div>
                    <div className="text-sm font-black text-white leading-snug">
                      {payoffRec.structure}
                    </div>
                    <div className="text-[10px] text-slate-400">
                      DTE: {payoffRec.dte_window} &bull; Strikes: {payoffRec.delta_target}
                    </div>
                    <p className="text-[11px] font-sans text-slate-300 leading-snug">
                      {payoffRec.rationale}
                    </p>
                  </div>
                )}
              </div>
            </div>

            <SectionVerdictAdvisor
              sectionTitle="Observable Volatility Surface Verdict"
              whatItMeans="Measures realized volatility cones (5D–252D), zero-mean VRP Z-score, 20D Spot-Vol correlation, and 25D skew without relying on unverified single-stock dealer OI assumptions."
              ifItChanges="If 20D Spot-Vol Corr flips > +0.30 during a rally, dealers are chasing upside calls—never fade Call Walls; if Circuit Breaker turns RED, short-vol is hard-halted."
              verdict={
                payoffRec?.rationale ||
                `VRP 30D sits at ${obsSurf?.vrp_30d ?? "N/A"} pts (${obsSurf?.vrp_z_252d ?? "N/A"}σ) with posture ${payoffRec?.structure || "Defined-Risk Verticals"}.`
              }
              tone={payoffRec?.short_vol_banned ? "rose" : "cyan"}
              lookNext={[
                "Check ^MOVE bond volatility and VIX9D/VIX term slope below in Module 2 before sizing credit spreads.",
                "Verify Module 1 Circuit Breaker status (SOFR-IORB, WRESBAL/GDP, HY OAS) in the Global Macro Ribbon.",
                "Monitor 25D Risk Reversal percentile and COR1M correlation for tail-hedging repricing.",
              ]}
            />
          </section>
        )}

        {/* =====================================================================
            MODULE 2 — CLOCK 2: MACRO-VOL SURFACE (4w STRESS & 13w-16w PEAK-VRP)
           ===================================================================== */}
        {(c2 || m3 || m4) && (
          <section className="rounded-xl border border-purple-500/30 bg-[#111827] p-5 space-y-4 shadow-xl">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
              <div>
                <span className="text-xs font-mono uppercase tracking-wider text-purple-300 font-bold">
                  Module 2 &bull; Clock 2: Macro-Vol Surface &amp; Empirical Peak-VRP Window
                </span>
                <h2 className="text-base font-bold text-white mt-0.5">
                  4w Volatility Stress Regime, Cross-Asset Co-Signers &amp;{" "}
                  <MetricTip term="PEAK-VRP 13W-16W">13w–16w Peak-VRP Return Cones</MetricTip>
                </h2>
              </div>
              {c2 && (
                <span className="px-3 py-1 rounded-full border border-purple-500/40 bg-purple-950/60 text-purple-200 text-xs font-mono font-bold">
                  4w Regime: {w4?.regime_4w?.replace(/_/g, " ")}
                </span>
              )}
            </div>

            {c2 && (
              <>

                <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                  {/* 4w Stress Card */}
                  <div className="p-4 rounded-xl bg-[#090e18] border border-slate-800 space-y-3">
                    <div className="flex items-center justify-between border-b border-slate-800 pb-2">
                      <span className="text-xs font-mono font-bold text-cyan-300 uppercase">4w (30-Day) Volatility &amp; Stress Surface</span>
                      <span className="text-xs font-mono text-slate-300">ATM 30D IV: <strong>{w4?.atm_iv_30d}%</strong></span>
                    </div>
                    <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5 font-mono text-xs">
                      <div className="p-2.5 rounded bg-slate-900/70 border border-slate-800">
                        <div className="text-[10px] text-slate-400">
                          <MetricTip term="VIX TERM">VIX / VIX3M Ratio</MetricTip>
                        </div>
                        <div className={`text-sm font-bold mt-0.5 ${(w4?.term_slope_30_93 || 0) > 1.0 ? "text-rose-400" : "text-emerald-400"}`}>
                          {w4?.term_slope_30_93}x
                        </div>
                        <IntelBadgePill badge={badges.vix_term} />
                      </div>
                      <div className="p-2.5 rounded bg-slate-900/70 border border-slate-800">
                        <div className="text-[10px] text-slate-400">
                          <MetricTip term="TRUE 25D SKEW">True 25Δ Skew (30d)</MetricTip>
                        </div>
                        <div className="text-sm font-bold text-amber-300 mt-0.5">
                          {w4?.skew_25d_30d >= 0 ? "+" : ""}{w4?.skew_25d_30d} pts <span className="text-[10px] text-slate-400">({w4?.skew_percentile_30d}th)</span>
                        </div>
                        <IntelBadgePill badge={badges.skew_25d} />
                      </div>
                      <div className="p-2.5 rounded bg-slate-900/70 border border-slate-800">
                        <div className="text-[10px] text-slate-400">
                          <MetricTip term="COR1M">^COR1M Implied Corr</MetricTip>
                        </div>
                        <div className="text-sm font-bold text-cyan-300 mt-0.5">{w4?.cor1m ?? "N/A"}</div>
                        <IntelBadgePill badge={badges.cor1m} />
                      </div>
                      <div className="p-2.5 rounded bg-slate-900/70 border border-slate-800">
                        <div className="text-[10px] text-slate-400">
                          <MetricTip term="INVERSE ETF">3Fourteen Inverse ETF Share</MetricTip>
                        </div>
                        <div className="text-sm font-bold text-slate-100 mt-0.5">{w4?.inverse_etf_vol_ratio}%</div>
                        <IntelBadgePill badge={badges.inverse_etf} />
                      </div>
                      <div className="p-2.5 rounded bg-slate-900/70 border border-slate-800 col-span-2">
                        <div className="text-[10px] text-slate-400">
                          <MetricTip term="IMPLIED 4W RANGE">4w Implied 1σ Range (±{w4?.implied_move_4w_pct}%)</MetricTip>
                        </div>
                        <div className="text-sm font-bold text-white mt-0.5">
                          ${w4?.implied_range_4w?.[0]} &harr; ${w4?.implied_range_4w?.[1]}
                        </div>
                        <div className="text-[10px] text-slate-400 font-sans mt-1">
                          Options-implied 68% confidence corridor over the next 30 calendar days around Spot (${liveSpot ?? "—"}).
                        </div>
                      </div>
                    </div>
                  </div>

                  {/* 13w-16w Peak-VRP Forecast Card */}
                  <div className="p-4 rounded-xl bg-[#090e18] border border-slate-800 space-y-3">
                    <div className="flex items-center justify-between border-b border-slate-800 pb-2">
                      <span className="text-xs font-mono font-bold text-purple-300 uppercase">
                        <MetricTip term="PEAK-VRP 13W-16W">13w–16w Peak-VRP Return Forecast</MetricTip>
                      </span>
                      <div className="flex items-center gap-2">
                        {badges.peak_vrp_13w && (
                          <span
                            className={`px-2 py-0.5 rounded border text-[10px] font-mono font-bold ${INTEL_TONE_STYLES[badges.peak_vrp_13w.tone || "slate"] || INTEL_TONE_STYLES.slate
                              }`}
                          >
                            {badges.peak_vrp_13w.icon} {badges.peak_vrp_13w.label}
                          </span>
                        )}
                        <span
                          className={`px-2 py-0.5 rounded border text-xs font-mono font-bold ${(w13?.composite_bias_score || 0) >= 20
                            ? "bg-emerald-950 border-emerald-600 text-emerald-300"
                            : (w13?.composite_bias_score || 0) <= -20
                              ? "bg-rose-950 border-rose-600 text-rose-300"
                              : "bg-slate-800 border-slate-700 text-amber-300"
                            }`}
                        >
                          Bias Score: {w13?.composite_bias_score >= 0 ? "+" : ""}{w13?.composite_bias_score} / 100
                        </span>
                      </div>
                    </div>

                    <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5 font-mono text-xs">
                      <div className="p-2.5 rounded bg-slate-900/70 border border-slate-800">
                        <div className="text-[10px] text-slate-400">
                          <MetricTip term="VRP ZSCORE">Dynamic VRP 252d Z</MetricTip>
                        </div>
                        <div className="text-sm font-bold text-cyan-300 mt-0.5">
                          {w13?.vrp_z_252d >= 0 ? "+" : ""}{w13?.vrp_z_252d}σ <span className="text-[10px] text-slate-400">({w13?.vrp_spread} pts)</span>
                        </div>
                        <IntelBadgePill badge={badges.vrp_zscore} />
                      </div>
                      <div className="p-2.5 rounded bg-slate-900/70 border border-slate-800">
                        <div className="text-[10px] text-slate-400">
                          <MetricTip term="TRUE 25D SKEW">True 25Δ Skew (90d)</MetricTip>
                        </div>
                        <div className="text-sm font-bold text-amber-300 mt-0.5">
                          {w13?.skew_25d_90d >= 0 ? "+" : ""}{w13?.skew_25d_90d} pts <span className="text-[10px] text-slate-400">({w13?.skew_percentile_90d}th)</span>
                        </div>
                        <div className="text-[10px] text-slate-400 font-sans mt-1">
                          90d tail-hedge skew percentile vs ticker history.
                        </div>
                      </div>
                      <div className="p-2.5 rounded bg-slate-900/70 border border-slate-800">
                        <div className="text-[10px] text-slate-400">
                          <MetricTip term="PEAK-VRP 13W-16W">DB Macro Alignment</MetricTip>
                        </div>
                        <div className="text-xs font-bold text-white mt-0.5">
                          {w13?.macro_alignment?.grid_regime} &bull; VP {w13?.macro_alignment?.vp_macro_risk_score}
                        </div>
                        {badges.peak_vrp_13w?.relation_note && (
                          <div className="text-[10px] text-slate-400 font-sans mt-1 leading-tight">
                            {badges.peak_vrp_13w.relation_note}
                          </div>
                        )}
                      </div>
                    </div>

                    <div className="grid grid-cols-2 gap-2.5 font-mono text-xs">
                      <div className="p-2.5 rounded-lg bg-slate-900/80 border border-slate-800">
                        <div className="text-[10px] text-slate-400">13w (90D) Asymmetric Return Cone</div>
                        <div className="text-xs font-bold text-emerald-300 mt-0.5">
                          ${w13?.band_13w_90d?.low_price} &harr; ${w13?.band_13w_90d?.high_price}
                        </div>
                        <div className="text-[10px] text-slate-400">
                          Mid {w13?.band_13w_90d?.expected_return_mid_pct >= 0 ? "+" : ""}{w13?.band_13w_90d?.expected_return_mid_pct}% ({w13?.band_13w_90d?.low_ret_pct}% to +{w13?.band_13w_90d?.high_ret_pct}%)
                        </div>
                      </div>
                      <div className="p-2.5 rounded-lg bg-slate-900/80 border border-slate-800">
                        <div className="text-[10px] text-slate-400">16w (112D) Peak-VRP Cone</div>
                        <div className="text-xs font-bold text-cyan-300 mt-0.5">
                          ${w13?.band_16w_112d?.low_price} &harr; ${w13?.band_16w_112d?.high_price}
                        </div>
                        <div className="text-[10px] text-slate-400">
                          Mid {w13?.band_16w_112d?.expected_return_mid_pct >= 0 ? "+" : ""}{w13?.band_16w_112d?.expected_return_mid_pct}% ({w13?.band_16w_112d?.low_ret_pct}% to +{w13?.band_16w_112d?.high_ret_pct}%)
                        </div>
                      </div>
                    </div>
                  </div>
                </div>

                {/* Row 2 (Clock 2): Chart 2A & Chart 2B Side-by-Side */}
                {volTerm && (
                  <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
                    {/* Chart 2A: Live VIX Term Structure vs 1Y Median */}
                    <div className="p-4 rounded-xl bg-[#090e18] border border-slate-800 space-y-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-xs font-mono font-bold text-slate-200 uppercase">
                            Chart 2A &bull; Live VIX Term Structure (VIX9D &rarr; VIX6M) vs 1Y Median
                          </span>
                          <ChartGuideTip term="CHART 2A" />
                        </div>
                        <span className="text-[10px] font-mono text-cyan-300">
                          {volTerm.count} DB Days
                        </span>
                      </div>
                      <div className="w-full h-[280px]">
                        <ResponsiveContainer width="100%" height={280}>
                          <LineChart data={volTerm.term_curve || []} margin={{ top: 8, right: 16, left: -12, bottom: 0 }}>
                            <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                            <XAxis dataKey="tenor" tick={{ fill: "#94a3b8", fontSize: 11 }} />
                            <YAxis domain={["auto", "auto"]} tick={{ fill: "#94a3b8", fontSize: 11 }} />
                            <Tooltip contentStyle={{ backgroundColor: "#0f172a", borderColor: "#334155", borderRadius: "8px", fontSize: "11px" }} />
                            <Legend wrapperStyle={{ fontSize: "11px" }} />
                            <Line type="monotone" dataKey="current" name="Current VIX Term Curve" stroke="#22d3ee" strokeWidth={2.5} />
                            <Line type="monotone" dataKey="median_1y" name="1-Year DB Median" stroke="#94a3b8" strokeDasharray="4 4" strokeWidth={1.8} />
                          </LineChart>
                        </ResponsiveContainer>
                      </div>
                      <ChartReadoutStrip insight={chartInsights.chart_2a_term_structure} />
                    </div>

                    {/* Chart 2B: 252-Day Rolling VRP Z-Score & Stress Thresholds */}
                    <div className="p-4 rounded-xl bg-[#090e18] border border-slate-800 space-y-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-xs font-mono font-bold text-slate-200 uppercase">
                            Chart 2B &bull; 252-Day Rolling VRP Z-Score &amp; Stress Thresholds
                          </span>
                          <ChartGuideTip term="CHART 2B" />
                        </div>
                        <span className="text-[10px] font-mono text-purple-300">
                          Triggers: +2.0σ Crowding / −1.5σ Stress
                        </span>
                      </div>
                      <div className="w-full h-[280px]">
                        <ResponsiveContainer width="100%" height={280}>
                          <LineChart data={volTerm.history || []} margin={{ top: 8, right: 16, left: -12, bottom: 0 }}>
                            <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                            <XAxis dataKey="date" tick={{ fill: "#94a3b8", fontSize: 10 }} minTickGap={28} />
                            <YAxis domain={[-3, 3.5]} tick={{ fill: "#94a3b8", fontSize: 10 }} />
                            <Tooltip contentStyle={{ backgroundColor: "#0f172a", borderColor: "#334155", borderRadius: "8px", fontSize: "11px" }} />
                            <Legend wrapperStyle={{ fontSize: "11px" }} />
                            <ReferenceLine y={2.0} stroke="#f43f5e" strokeDasharray="4 4" label={{ value: "+2σ", position: "insideTopRight", fill: "#fb7185", fontSize: 10 }} />
                            <ReferenceLine y={0} stroke="#475569" />
                            <ReferenceLine y={-1.5} stroke="#fbbf24" strokeDasharray="4 4" label={{ value: "-1.5σ", position: "insideBottomRight", fill: "#fbbf24", fontSize: 10 }} />
                            <Line type="monotone" dataKey="vrp_z_252d" name="Rolling 252d VRP Z-Score" stroke="#a855f7" strokeWidth={2} dot={false} />
                          </LineChart>
                        </ResponsiveContainer>
                      </div>
                      <ChartReadoutStrip insight={chartInsights.chart_2b_vrp_history} />
                    </div>
                  </div>
                )}
              </>
            )}

            {/* MERGED FROM MODULES 3 & 4: Cross-Asset Volatility Co-Signer & Tail Crash Asymmetry */}
            {(m3 || m4) && (
              <div className="grid grid-cols-1 xl:grid-cols-2 gap-4 pt-2 border-t border-slate-800/80">
                {/* Merged 3Fourteen Cross-Asset Volatility Co-Signer (^MOVE vs ^VIX & ^VVIX) */}
                {m3 && (
                  <div className="p-4 rounded-xl bg-[#090e18] border border-slate-800 space-y-3 flex flex-col justify-between">
                    <div className="space-y-3">
                      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-2">
                        <div>
                          <span className="text-[11px] font-mono text-cyan-400 uppercase block">
                            3Fourteen Cross-Asset Volatility Co-Signer
                          </span>
                          <h3 className="text-xs font-bold text-white mt-0.5">
                            Treasury Bond Vol (<MetricTip term="MOVE INDEX">^MOVE</MetricTip>) vs. Equity Vol (^VIX &amp; ^VVIX)
                          </h3>
                        </div>
                        <span
                          className={`px-2.5 py-0.5 rounded-full border text-xs font-mono font-semibold ${statusBadgeStyle(
                            m3.signal_status
                          )}`}
                        >
                          {statusLabelText(m3.signal_status)}
                        </span>
                      </div>

                      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 font-mono text-xs">
                        <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-2.5">
                          <div className="text-[10px] text-slate-400">
                            <MetricTip term="MOVE INDEX">^MOVE (Bond Vol)</MetricTip>
                          </div>
                          <div className="text-sm font-bold text-amber-300 mt-0.5">
                            {m3.move_index}{" "}
                            <span className="text-[10px] text-slate-400">({m3.move_1y_pct}th pct)</span>
                          </div>
                        </div>
                        <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-2.5">
                          <div className="text-[10px] text-slate-400">^VIX (Equity Vol)</div>
                          <div className="text-sm font-bold text-cyan-300 mt-0.5">
                            {m3.vix_index}{" "}
                            <span className="text-[10px] text-slate-400">({m3.vix_1y_pct}th pct)</span>
                          </div>
                        </div>
                        <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-2.5">
                          <div className="text-[10px] text-slate-400">MOVE - VIX Z-Diff</div>
                          <div className="text-sm font-bold text-white mt-0.5">
                            {m3.move_minus_vix_z_spread >= 0 ? "+" : ""}
                            {m3.move_minus_vix_z_spread}σ
                          </div>
                        </div>
                        <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-2.5">
                          <div className="text-[10px] text-slate-400">VVIX / VIX Ratio</div>
                          <div className="text-sm font-bold text-emerald-300 mt-0.5">
                            {m3.vvix_to_vix_ratio}x
                          </div>
                        </div>
                      </div>

                      <div className="rounded-lg border border-slate-800 bg-slate-900/60 p-3 text-xs font-mono space-y-1">
                        <div className="text-[11px] text-slate-400">Active Co-Signer Regime State:</div>
                        <div className="text-amber-300 font-bold">{m3.cosigner_state}</div>
                        <div className="text-slate-400 text-[11px] font-sans leading-relaxed">
                          Rule: Equity scares (^VIX &gt; 55th pct) while Bond Vol stays calm (^MOVE &lt; 32nd pct) trigger a high-conviction equity buy. Rising ^MOVE (&gt;72nd pct) while ^VIX is low warns of an impending rate-led equity air-pocket.
                        </div>
                      </div>
                    </div>

                    <div className="rounded-lg border border-slate-700 bg-slate-900/90 p-3 space-y-1">
                      <div className="text-xs font-bold text-white">► Plain-English Verdict:</div>
                      <p className="text-xs text-slate-200 leading-relaxed font-sans">
                        {m3.plain_english_verdict}
                      </p>
                      <div className="text-xs font-mono text-cyan-300 pt-1 border-t border-slate-800">
                        🔗 Where to Look Next: {m3.model_complement_and_next_step}
                      </div>
                    </div>
                  </div>
                )}

                {/* Merged Tail Crash Asymmetry (SKEW / VIX) & Term-Structure Carry State */}
                {m4 && (
                  <div className="p-4 rounded-xl bg-[#090e18] border border-slate-800 space-y-3 flex flex-col justify-between">
                    <div className="space-y-3">
                      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-2">
                        <div>
                          <span className="text-[11px] font-mono text-purple-300 uppercase block">
                            Tail Crash Asymmetry &amp; Term-Structure Carry
                          </span>
                          <h3 className="text-xs font-bold text-white mt-0.5">
                            <MetricTip term="25D SKEW">CBOE SKEW / VIX Ratio</MetricTip>, 25Δ Put Skew &amp; VIX Curve Anchors
                          </h3>
                        </div>
                        <span
                          className={`px-2.5 py-0.5 rounded-full border text-xs font-mono font-semibold ${statusBadgeStyle(
                            m4.signal_status
                          )}`}
                        >
                          {statusLabelText(m4.signal_status)}
                        </span>
                      </div>

                      <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 font-mono text-xs">
                        <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-2.5">
                          <div className="text-[10px] text-slate-400">9D / 30D / 3M VIX</div>
                          <div className="text-xs font-bold text-white mt-0.5">
                            {m4.vix9d} / {m4.vix_spot} / {m4.vix3m}
                          </div>
                        </div>
                        <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-2.5">
                          <div className="text-[10px] text-slate-400">
                            <MetricTip term="25D SKEW">SKEW / VIX Ratio</MetricTip>
                          </div>
                          <div className="text-sm font-bold text-amber-300 mt-0.5">
                            {m4.skew_to_vix_ratio != null ? `${m4.skew_to_vix_ratio}x` : "—"}{" "}
                            <span className="text-[10px] text-slate-400">
                              ({m4.skew_to_vix_percentile != null ? `${m4.skew_to_vix_percentile}th` : "—"})
                            </span>
                          </div>
                        </div>
                        <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-2.5">
                          <div className="text-[10px] text-slate-400">
                            <MetricTip term="25D SKEW">CBOE SKEW &amp; 25Δ Put</MetricTip>
                          </div>
                          <div className="text-xs font-bold text-rose-300 mt-0.5">
                            {m4.cboe_skew_index ?? "—"} &bull; {(w4?.skew_25d_30d ?? m4.skew_25d_pct) != null ? `${Number(w4?.skew_25d_30d ?? m4.skew_25d_pct) >= 0 ? "+" : ""}${w4?.skew_25d_30d ?? m4.skew_25d_pct}%` : "—"}
                          </div>
                        </div>
                      </div>

                      <div className="rounded-lg border border-slate-800 bg-slate-900/60 p-3 text-xs font-mono space-y-1">
                        <div className="text-[11px] text-slate-400">Term-Structure &amp; Carry State:</div>
                        <div className="text-cyan-300 font-bold">{m4.term_structure_state}</div>
                        <div className="text-slate-400 text-[11px] font-sans leading-relaxed">
                          High SKEW/VIX (&gt;8.5x) while front VIX stays compressed signals quiet institutional tail-crash hedging under a calm surface.
                        </div>
                      </div>
                    </div>

                    <div className="rounded-lg border border-slate-700 bg-slate-900/90 p-3 space-y-1">
                      <div className="text-xs font-bold text-white">► Plain-English Verdict:</div>
                      <p className="text-xs text-slate-200 leading-relaxed font-sans">
                        {m4.plain_english_verdict}
                      </p>
                      <div className="text-xs font-mono text-cyan-300 pt-1 border-t border-slate-800">
                        🔗 Where to Look Next: {m4.model_complement_and_next_step}
                      </div>
                    </div>
                  </div>
                )}
              </div>
            )}
          </section>
        )}

        {/* ========================================================================= */}
        {/* MODULE 3: CEM KARSAN / NOEL SMITH OPEX CYCLE TRACKER & 3-REGIME MATRIX    */}
        {/* ========================================================================= */}
        <section className="rounded-xl border border-cyan-800/60 bg-gradient-to-r from-[#0a1224] via-[#0f1b33] to-[#0c1527] p-5 shadow-2xl space-y-4">
          <div className="flex flex-col md:flex-row items-start md:items-center justify-between border-b border-slate-700/60 pb-3 gap-2">
            <div className="flex items-center gap-2.5">
              <ShieldCheck className="h-5 w-5 text-cyan-400 shrink-0" />
              <div>
                <span className="text-xs font-mono uppercase tracking-wider text-cyan-400 font-bold block">
                  Module 3 &bull; Options Hydraulic Valve System (Cem Karsan &amp; Noel Smith Engine)
                </span>
                <h2 className="text-base font-black text-white font-mono">
                  OpEx Cycle Phase: {opexCal.phase_label || "—"}
                </h2>
              </div>
            </div>
            <div className="flex items-center gap-2">
              <span className={`text-xs font-mono px-3 py-1 rounded border font-black uppercase tracking-wider ${regimeBadgeColor}`}>
                {signalMatrix.badge_label || mv?.regime_title || "LIVE ENGINE"}
              </span>
              <span className="text-xs font-mono px-2.5 py-1 rounded bg-slate-900 border border-slate-700 text-slate-300">
                Valve: <strong className={opexCal.valve_status === "VALVES_OPEN" ? "text-rose-400" : "text-emerald-400"}>{opexCal.valve_status || "—"}</strong>
              </span>
            </div>
          </div>

          {/* OpEx Temporal Details Bar */}
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 font-mono text-xs">
            <div className="bg-[#080e1b] p-3 rounded-lg border border-slate-800">
              <span className="text-slate-400 block mb-0.5">Days to Next OpEx</span>
              <div className="text-base font-black text-cyan-300">
                {opexCal.days_until_next_opex ?? "—"} Days
              </div>
              <span className="text-[11px] text-slate-500">
                Next: {opexCal.next_opex || "—"} {opexCal.is_quarterly_opex ? "(Quarterly)" : "(Monthly)"}
              </span>
            </div>

            <div className="bg-[#080e1b] p-3 rounded-lg border border-slate-800">
              <span className="text-slate-400 block mb-0.5">
                <MetricTip term="VANNA">Vanna Decay Flow</MetricTip>
              </span>
              {(() => {
                const vannaVal = c1?.total_vex_m ?? m1?.vanna_notional_mn;
                const pos = vannaVal == null || vannaVal >= 0;
                return (
                  <div className={`text-base font-bold ${pos ? "text-emerald-400" : "text-rose-400"}`}>
                    {vannaVal != null ? `${vannaVal >= 0 ? "+" : ""}$${vannaVal}M` : "—"}
                  </div>
                );
              })()}
              <span className="text-[11px] text-slate-500">dDelta / dSigma dealer flow</span>
            </div>

            <div className="bg-[#080e1b] p-3 rounded-lg border border-slate-800">
              <span className="text-slate-400 block mb-0.5">
                <MetricTip term="CHARM">Charm Time Decay Flow</MetricTip>
              </span>
              {(() => {
                const charmVal = c1?.total_cex_m ?? m1?.charm_notional_mn;
                const pos = charmVal == null || charmVal >= 0;
                return (
                  <div className={`text-base font-bold ${pos ? "text-emerald-400" : "text-rose-400"}`}>
                    {charmVal != null ? `${charmVal >= 0 ? "+" : ""}$${charmVal}M` : "—"}
                  </div>
                );
              })()}
              <span className="text-[11px] text-slate-500">Daily passage dealer delta flow</span>
            </div>

            <div className="bg-[#080e1b] p-3 rounded-lg border border-slate-800">
              <span className="text-slate-400 block mb-0.5">
                <MetricTip term="TERM STRUCTURE CONTANGO">Term Structure Slope</MetricTip>
              </span>
              {(() => {
                const slopeVal = volProxies.term_structure_slope ?? c2?.term_slope;
                const pos = slopeVal == null || slopeVal >= 0;
                return (
                  <>
                    <div className={`text-base font-bold ${pos ? "text-amber-300" : "text-rose-400"}`}>
                      {slopeVal != null ? `${slopeVal > 0 ? "+" : ""}${slopeVal}` : "—"} pts
                    </div>
                    <span className="text-[11px] text-slate-500">
                      {volProxies.term_structure_state || (pos ? "CONTANGO (VIX < VIX3M)" : "BACKWARDATION (VIX > VIX3M)")}
                    </span>
                  </>
                );
              })()}
            </div>
          </div>

          {/* 3-Regime Signal Matrix Breakdown */}
          <div>
            <span className="text-xs font-mono uppercase tracking-wider text-slate-400 font-bold block mb-2">
              The 3-Regime Signal Matrix (Quantitative State Machine)
            </span>
            <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
              {(signalMatrix.regimes_breakdown || []).map((reg: any) => {
                const isActive = reg.is_active;
                const borderClass = isActive
                  ? reg.id === 3
                    ? "border-rose-500 bg-rose-950/30 shadow-lg shadow-rose-950/40"
                    : reg.id === 2
                      ? "border-amber-500 bg-amber-950/30 shadow-lg shadow-amber-950/40"
                      : "border-emerald-500 bg-emerald-950/30 shadow-lg shadow-emerald-950/40"
                  : "border-slate-800 bg-[#091120] opacity-75";

                return (
                  <div key={reg.id} className={`p-3.5 rounded-xl border ${borderClass} font-mono text-xs flex flex-col justify-between space-y-2`}>
                    <div>
                      <div className="flex flex-wrap items-center justify-between gap-1 border-b border-slate-800 pb-1.5 mb-1.5">
                        <span className="font-bold text-white text-xs">{reg.name}</span>
                        <span className={`text-[10px] font-black uppercase ${isActive
                          ? reg.id === 3
                            ? "text-rose-300 animate-pulse"
                            : reg.id === 2
                              ? "text-amber-300 animate-pulse"
                              : "text-emerald-300"
                          : "text-slate-500"
                          }`}>
                          {isActive ? "ACTIVE REGIME" : "INACTIVE"}
                        </span>
                      </div>
                      <div className="text-[11px] text-cyan-400 font-semibold mb-1">{reg.subtitle}</div>
                      <p className="text-[11px] text-slate-300 font-sans mb-1.5 leading-snug">
                        <strong className="font-mono text-slate-400 text-[10px] block uppercase">Logic:</strong> {reg.condition_logic}
                      </p>
                      <p className="text-[11px] text-slate-300 font-sans leading-snug">
                        <strong className="font-mono text-slate-400 text-[10px] block uppercase">Plumbing:</strong> {reg.mechanism}
                      </p>
                    </div>

                    <div className="pt-2 border-t border-slate-800 text-[11px] font-sans text-cyan-200">
                      <strong className="font-mono text-cyan-400 block uppercase text-[10px]">Action:</strong> {reg.action}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          {/* Tradable Verdict & Checklist */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-3 pt-2 border-t border-slate-800/80">
            <div className="bg-[#080e1b] p-3 rounded-lg border border-slate-800">
              <span className="text-xs font-mono uppercase tracking-wider text-emerald-400 font-bold flex items-center gap-1.5 mb-1.5">
                <CheckCircle2 className="h-3.5 w-3.5" />
                SYSTEMATIC OPTIONS ACTIONABLE PLAYBOOK
              </span>
              <ul className="space-y-1 text-xs text-slate-300">
                {(signalMatrix.trading_playbook || mv?.actionable_ideas || []).map((step: string, idx: number) => (
                  <li key={idx} className="flex items-start gap-1.5 leading-snug">
                    <ArrowRight className="h-3 w-3 text-cyan-400 shrink-0 mt-0.5" />
                    <span>{step}</span>
                  </li>
                ))}
                {!(signalMatrix.trading_playbook?.length || mv?.actionable_ideas?.length) && (
                  <li className="text-slate-500 font-mono">Awaiting live macro-plumbing playbook...</li>
                )}
              </ul>
            </div>

            <div className="bg-[#080e1b] p-3 rounded-lg border border-slate-800">
              <span className="text-xs font-mono uppercase tracking-wider text-amber-400 font-bold flex items-center gap-1.5 mb-1.5">
                <Eye className="h-3.5 w-3.5" />
                WHERE TO LOOK NEXT &bull; WHAT TO MONITOR
              </span>
              <ul className="space-y-1 text-xs text-slate-300">
                {(signalMatrix.where_to_look_next || []).map((item: string, idx: number) => (
                  <li key={idx} className="flex items-start gap-1.5 leading-snug">
                    <span className="text-amber-400 font-mono font-bold shrink-0">#{idx + 1}</span>
                    <span>{item}</span>
                  </li>
                ))}
                {!signalMatrix.where_to_look_next?.length && (
                  <li className="text-slate-500 font-mono">Awaiting live monitoring triggers...</li>
                )}
              </ul>
            </div>
          </div>

          <SectionVerdictAdvisor
            sectionTitle="Module 6 Institutional Vol Scanner & VRP Advisory"
            whatItMeans="Isolates extreme 0DTE dealer gamma imbalances and high-VRP equity/ETF chains while gating short-vol harvesting dynamically behind Clock A Circuit Breaker."
            ifItChanges="If Circuit Breaker is RED or VIX9D/VIX > 1.05x, halt credit spreads immediately and rotate into $SGOV T-Bills or defined-risk debit convexity."
            verdict={
              payoffRec?.short_vol_banned
                ? `HALT SHORT-VOL: Circuit Breaker (${obsSurf?.circuit_breaker_status || "RED"}) overrides raw VRP spreads. Hold $SGOV collateral or buy defined-risk debit spreads.`
                : `Circuit Breaker permits defined-risk VRP credit spreads around Put/Call Walls (${(data?.vrp_and_gamma_suite?.vrp_harvesting_trades || []).length} candidates active) capped at 1.0% NAV risk.`
            }
            tone={payoffRec?.short_vol_banned ? "rose" : "emerald"}
            lookNext={[
              "Confirm SPY Spot remains above Gamma Flip before selling short-dated defined-risk put spreads.",
              "Track 0DTE Heat (<35% ADV allows walls to hold; >45% triggers intraday pin/unpin acceleration).",
              "Cross-check Global Macro Ribbon Lead Pulse & ^MOVE percentile before holding short gamma through FOMC/CPI.",
            ]}
          />
        </section>

        {/* =====================================================================
            MODULE 4 & MODULE 5 SIDE BY SIDE
           ===================================================================== */}
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          {/* MODULE 4: IMPLIED CORRELATION & 11-SECTOR SHARPE DISPERSION */}
          <section className="rounded-xl border border-slate-800 bg-[#111827] p-4 md:p-5 space-y-4 flex flex-col justify-between">
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
                <div>
                  <span className="text-xs font-mono text-cyan-400 uppercase">
                    Module 4 &bull; 42 Macro Dispersion &amp; Pod-Shop Monitor
                  </span>
                  <h2 className="text-base font-bold text-white mt-0.5">
                    Implied/Realized Sector Correlation &amp;{" "}
                    <MetricTip term="DISPERSION">11-Sector Sharpe Dispersion</MetricTip>
                  </h2>
                </div>
                {m2 && (
                  <span
                    className={`px-2.5 py-0.5 rounded-full border text-xs font-mono font-semibold ${statusBadgeStyle(
                      m2.signal_status
                    )}`}
                  >
                    {statusLabelText(m2.signal_status)}
                  </span>
                )}
              </div>

              {m2 && (
                <>
                  <div className="grid grid-cols-3 gap-3 font-mono text-xs">
                    <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-3">
                      <div className="text-slate-400">21D Sector Corr</div>
                      <div className="text-sm font-bold text-white mt-1">
                        {m2.implied_sector_corr_pct}%{" "}
                        <span className="text-xs text-slate-400">
                          ({m2.corr_1y_percentile}th pct)
                        </span>
                      </div>
                    </div>
                    <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-3">
                      <div className="text-slate-400">
                        <MetricTip term="DISPERSION">Sharpe Dispersion</MetricTip>
                      </div>
                      <div className="text-sm font-bold text-cyan-300 mt-1">
                        {m2.sector_sharpe_dispersion}
                      </div>
                    </div>
                    <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-3">
                      <div className="text-slate-400">Top / Bottom 21D</div>
                      <div className="text-xs font-bold text-emerald-400 mt-1">
                        ${m2.top_sector_leader?.sector} ({m2.top_sector_leader?.sharpe_21d}) /{" "}
                        <span className="text-rose-400">
                          ${m2.bottom_sector_laggard?.sector} ({m2.bottom_sector_laggard?.sharpe_21d})
                        </span>
                      </div>
                    </div>
                  </div>

                  {/* ZULAUF DEFENSIVE ROTATION & CRASH-VELOCITY CONCENTRATION BAR */}
                  {m2.defensive_rotation_and_concentration?.available && (
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5 font-mono text-xs">
                      <div className="rounded-lg border border-slate-800 bg-[#090e18] p-3 space-y-1.5 min-w-0">
                        <div className="flex flex-wrap items-center justify-between gap-1">
                          <span className="text-[10px] text-slate-400 uppercase">
                            <MetricTip term="DEFENSIVE ROTATION">Defensives (XLP/XLV/XLU) vs. Tech/Semis (XLK/SMH)</MetricTip>
                          </span>
                          <span
                            className={`text-[10px] font-bold whitespace-normal break-words ${INTEL_TEXT_STYLES[m2.defensive_rotation_and_concentration.rotation_tone || "slate"] || INTEL_TEXT_STYLES.slate
                              }`}
                          >
                            {m2.defensive_rotation_and_concentration.rotation_label}
                          </span>
                        </div>
                        <div className="flex flex-wrap items-baseline gap-2">
                          <span className={`text-sm font-black ${Number(m2.defensive_rotation_and_concentration.def_ratio_60d_pct ?? 0) >= 0 ? "text-amber-300" : "text-emerald-400"
                            }`}>
                            60d: {Number(m2.defensive_rotation_and_concentration.def_ratio_60d_pct ?? 0) >= 0 ? "+" : ""}
                            {m2.defensive_rotation_and_concentration.def_ratio_60d_pct}%
                          </span>
                          <span className="text-[11px] text-slate-400">
                            (20d: {Number(m2.defensive_rotation_and_concentration.def_ratio_20d_pct ?? 0) >= 0 ? "+" : ""}
                            {m2.defensive_rotation_and_concentration.def_ratio_20d_pct}% &bull; {m2.defensive_rotation_and_concentration.def_above_50d_sma ? "Above" : "Below"} 50d SMA)
                          </span>
                        </div>
                        <div className="text-[10px] text-slate-500">
                          SPY {m2.defensive_rotation_and_concentration.spy_dist_52w_high_pct}% off 52w High
                        </div>
                      </div>

                      <div className="rounded-lg border border-slate-800 bg-[#090e18] p-3 space-y-1.5 min-w-0">
                        <div className="flex flex-wrap items-center justify-between gap-1">
                          <span className="text-[10px] text-slate-400 uppercase">
                            <MetricTip term="SPY/RSP CONCENTRATION">Index Concentration (SPY/RSP Z-Score)</MetricTip>
                          </span>
                          <span
                            className={`text-[10px] font-bold whitespace-normal break-words ${INTEL_TEXT_STYLES[m2.defensive_rotation_and_concentration.concentration_tone || "slate"] || INTEL_TEXT_STYLES.slate
                              }`}
                          >
                            {m2.defensive_rotation_and_concentration.concentration_label}
                          </span>
                        </div>
                        {(() => {
                          const zVal = Number(m2.defensive_rotation_and_concentration.spy_rsp_z_252d ?? 0);
                          const fillPct = Math.max(4, Math.min(100, ((Math.max(0, zVal)) / 2.5) * 100));
                          return (
                            <div className="space-y-1">
                              <div className="flex items-center justify-between text-[11px]">
                                <span className={`font-black ${zVal > 1.5 ? "text-rose-400" : zVal > 0.8 ? "text-amber-300" : "text-cyan-300"}`}>
                                  {zVal >= 0 ? "+" : ""}{zVal}σ
                                </span>
                                <span className="text-[10px] text-slate-400">
                                  XLK/SPY 60d: {Number(m2.defensive_rotation_and_concentration.xlk_spy_60d_pct ?? 0) >= 0 ? "+" : ""}
                                  {m2.defensive_rotation_and_concentration.xlk_spy_60d_pct}%
                                </span>
                              </div>
                              <div className="h-2 w-full rounded-full bg-slate-900 border border-slate-800 overflow-hidden">
                                <div
                                  className={`h-full transition-all ${zVal > 1.5 ? "bg-rose-500" : zVal > 0.8 ? "bg-amber-400" : "bg-cyan-400"}`}
                                  style={{ width: `${fillPct}%` }}
                                />
                              </div>
                              <div className="flex justify-between text-[9px] text-slate-500">
                                <span>0σ Broad</span>
                                <span>+1.5σ Air-Pocket</span>
                                <span>+2.5σ Buyers Disappear</span>
                              </div>
                            </div>
                          );
                        })()}
                      </div>
                    </div>
                  )}

                  <div className="max-h-48 overflow-y-auto border border-slate-800 rounded-lg">
                    <table className="w-full text-left text-xs font-mono">
                      <thead className="bg-slate-900 text-slate-400 border-b border-slate-800">
                        <tr>
                          <th className="py-1.5 px-3">Sector ETF</th>
                          <th className="py-1.5 px-3">21D Annualized Sharpe</th>
                          <th className="py-1.5 px-3">21D Return %</th>
                          <th className="py-1.5 px-3">Action</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/60">
                        {(m2.sector_rankings || []).map((s: any, idx: number) => (
                          <tr key={idx} className="hover:bg-slate-800/30">
                            <td className="py-1.5 px-3 font-bold text-white">${s.sector}</td>
                            <td
                              className={`py-1.5 px-3 ${s.sharpe_21d >= 0 ? "text-emerald-400" : "text-rose-400"
                                }`}
                            >
                              {s.sharpe_21d >= 0 ? "+" : ""}
                              {s.sharpe_21d}
                            </td>
                            <td className="py-1.5 px-3 text-slate-300">
                              {s.ret_21d_pct >= 0 ? "+" : ""}
                              {s.ret_21d_pct}%
                            </td>
                            <td className="py-1.5 px-3">
                              <Link
                                href={s.analysis_link || `/stock-analysis?ticker=${s.sector}`}
                                className="text-cyan-400 hover:text-cyan-300 text-xs"
                              >
                                Dossier &rarr;
                              </Link>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </>
              )}
            </div>

            {m2 && (
              <div className="rounded-lg border border-slate-700 bg-slate-900/90 p-3.5 space-y-1.5">
                <div className="text-xs font-bold text-white">► Plain-English Verdict:</div>
                <p className="text-xs text-slate-200 leading-relaxed font-sans">
                  {m2.plain_english_verdict}
                </p>
                <div className="text-xs font-mono text-cyan-300 pt-1 border-t border-slate-800">
                  🔗 Where to Look Next: {m2.model_complement_and_next_step}
                </div>
              </div>
            )}
          </section>

          {/* MODULE 5: CROSS-ASSET OPTIONS FLOW & INVERSE-ETF CAPITULATION */}
          <section className="rounded-xl border border-slate-800 bg-[#111827] p-4 md:p-5 space-y-4 flex flex-col justify-between">
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
                <div>
                  <span className="text-xs font-mono text-cyan-400 uppercase">
                    Module 5 &bull; Cross-Asset Options Sweeps &amp; 3Fourteen Capitulation
                  </span>
                  <h2 className="text-base font-bold text-white mt-0.5">
                    Speculative Inverse-ETF Volume Share &amp; Cross-Asset Put/Call Ratios
                  </h2>
                </div>
                {m5 && (
                  <span
                    className={`px-2.5 py-0.5 rounded-full border text-xs font-mono font-semibold ${statusBadgeStyle(
                      m5.signal_status
                    )}`}
                  >
                    {statusLabelText(m5.signal_status)}
                  </span>
                )}
              </div>

              {m5 && (
                <>
                  <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-3 font-mono text-xs space-y-1.5">
                    <div className="flex justify-between">
                      <span className="text-slate-400">
                        3Fourteen Inverse Leveraged ETF Share (SQQQ+SOXS+SPXS):
                      </span>
                      <span className="font-bold text-amber-300">
                        {m5.inverse_etf_vol_share_pct}% (Washout &gt; 48% | Euphoria &lt; 19%)
                      </span>
                    </div>
                    <div className="w-full h-2 bg-slate-800 rounded-full overflow-hidden">
                      <div
                        className="h-full bg-amber-500"
                        style={{ width: `${Math.min(100, m5.inverse_etf_vol_share_pct)}%` }}
                      />
                    </div>
                  </div>

                  <div className="max-h-48 overflow-y-auto border border-slate-800 rounded-lg">
                    <table className="w-full text-left text-xs font-mono">
                      <thead className="bg-slate-900 text-slate-400 border-b border-slate-800">
                        <tr>
                          <th className="py-1.5 px-2.5">Ticker</th>
                          <th className="py-1.5 px-2.5">5D RVOL</th>
                          <th className="py-1.5 px-2.5">P/C Vol</th>
                          <th className="py-1.5 px-2.5">P/C OI</th>
                          <th className="py-1.5 px-2.5">Flow Regime</th>
                          <th className="py-1.5 px-2.5">Action</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/60">
                        {(m5.cross_asset_flow_table || []).map((r: any, idx: number) => (
                          <tr key={idx} className="hover:bg-slate-800/30">
                            <td className="py-1.5 px-2.5 font-bold text-white">${r.ticker}</td>
                            <td className="py-1.5 px-2.5 text-slate-300">{r.rvol_5d_vs_21d}x</td>
                            <td className="py-1.5 px-2.5 text-cyan-300">{r.put_call_vol_ratio}x</td>
                            <td className="py-1.5 px-2.5 text-slate-300">{r.put_call_oi_ratio}x</td>
                            <td className="py-1.5 px-2.5 text-xs text-slate-200">
                              {r.flow_regime}
                            </td>
                            <td className="py-1.5 px-2.5">
                              <Link
                                href={r.analysis_link || `/stock-analysis?ticker=${r.ticker}`}
                                className="text-cyan-400 hover:text-cyan-300 text-xs"
                              >
                                Dossier &rarr;
                              </Link>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </>
              )}
            </div>

            {m5 && (
              <div className="rounded-lg border border-slate-700 bg-slate-900/90 p-3.5 space-y-1.5">
                <div className="text-xs font-bold text-white">► Plain-English Verdict:</div>
                <p className="text-xs text-slate-200 leading-relaxed font-sans">
                  {m5.plain_english_verdict}
                </p>
                <div className="text-xs font-mono text-cyan-300 pt-1 border-t border-slate-800">
                  🔗 Where to Look Next: {m5.model_complement_and_next_step}
                </div>
              </div>
            )}
          </section>
        </div>

        {/* ============================================================================== */}
        {/* MODULE 6: QUANTCONNECT-STYLE VRP HARVESTING & MICROSTRUCTURE GAMMA SQUEEZES  */}
        {/* ============================================================================== */}
        <section className="rounded-xl border border-cyan-500/40 bg-[#111827] p-5 space-y-5 shadow-xl">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-3">
            <div>
              <span className="text-xs font-mono uppercase tracking-wider text-cyan-400 font-bold">
                Module 6 &bull; Systematic Alpha: QuantConnect VRP Harvesting &amp; Hummingbot Gamma Squeezes
              </span>
              <h2 className="text-base font-bold text-white mt-0.5">
                Volatility Risk Premium (IV30 &minus; RV21) &amp; Dealer Short-Gamma Acceleration
              </h2>
              <p className="text-xs text-slate-400 mt-0.5 max-w-3xl font-sans">
                Harvests structural volatility overpricing where <MetricTip term="VRP" explanation="Volatility Risk Premium (IV30 - RV21): The structural spread between implied volatility and realized volatility. When VRP > 8.0%, options are overpriced and systematically favor options sellers.">VRP &gt; 8.0%</MetricTip> cross-referenced with 42 Macro VAMS trends, and flags high-velocity <MetricTip term="GAMMA FLIP" explanation="The inflection price where dealer aggregate positioning flips from positive gamma (stabilizing mean-reverting hedging) to negative gamma (forced pro-cyclical trend chasing).">Gamma Squeeze inflections</MetricTip>.
              </p>
            </div>

            <div className="flex items-center gap-2 font-mono text-xs">
              <span className="px-2.5 py-1 rounded bg-cyan-950/80 border border-cyan-700 text-cyan-300 font-semibold">
                Overpriced Vol: {data?.vrp_and_gamma_suite?.overpriced_vol_count || 0}
              </span>
              <span className="px-2.5 py-1 rounded bg-amber-950/80 border border-amber-700 text-amber-300 font-semibold">
                Gamma Alerts: {data?.vrp_and_gamma_suite?.gamma_squeeze_alerts_count || 0}
              </span>
            </div>
          </div>

          {/* PART A: DEALER GAMMA SQUEEZE DETECTOR */}
          {(data?.vrp_and_gamma_suite?.gamma_squeeze_alerts || []).length > 0 && (
            <div className="space-y-3">
              <div className="flex items-center gap-2 text-xs font-mono font-bold text-amber-400">
                <Zap className="w-4 h-4 text-amber-400 animate-pulse" />
                <span>DEALER SHORT-GAMMA SQUEEZE RADAR (0DTE ACCELERATION)</span>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
                {(data?.vrp_and_gamma_suite?.gamma_squeeze_alerts || []).map((alert: any) => {
                  const isActive = alert.status === "GAMMA_SQUEEZE_ACTIVE";
                  return (
                    <div
                      key={alert.ticker}
                      className={`rounded-xl border p-4 space-y-2.5 font-mono text-xs transition ${isActive
                        ? "border-amber-500/60 bg-amber-950/20 shadow-lg shadow-amber-950/40"
                        : "border-slate-800 bg-slate-900/60"
                        }`}
                    >
                      <div className="flex items-start justify-between gap-2 border-b border-slate-800 pb-2">
                        <div>
                          <div className="flex items-center gap-1.5">
                            <span className="text-base font-bold text-white">${alert.ticker}</span>
                            <span className="text-slate-400 font-bold">${alert.spot_price}</span>
                          </div>
                          <span className="text-[10px] text-amber-300 font-semibold">
                            {alert.status.replace("_", " ")}
                          </span>
                        </div>
                        <span className="px-2 py-0.5 rounded text-[10px] bg-slate-800 border border-slate-700 text-slate-300 font-bold">
                          Window: {alert.catalyst_window}
                        </span>
                      </div>

                      <div className="grid grid-cols-2 gap-2 text-[11px] p-2 rounded bg-black/40 border border-slate-800/80">
                        <div>
                          <span className="text-slate-500 text-[10px] block">Gamma Flip:</span>
                          <span className="font-bold text-cyan-300">${alert.gamma_flip_level}</span>
                          <span className="text-[10px] text-slate-400 block">({alert.distance_to_flip_pct >= 0 ? "+" : ""}{alert.distance_to_flip_pct}%)</span>
                        </div>
                        <div>
                          <span className="text-slate-500 text-[10px] block">Call Wall Target:</span>
                          <span className="font-bold text-emerald-400">${alert.call_wall_target}</span>
                          <span className="text-[10px] text-slate-400 block">(+{alert.distance_to_call_wall_pct}%)</span>
                        </div>
                      </div>

                      <div className="text-[11px] text-slate-300 space-y-1">
                        <div className="text-amber-300 font-semibold">
                          ► <MetricTip term="0DTE">0DTE</MetricTip> Heat: {(alert.zero_dte_heat_ratio * 100).toFixed(0)}% Volume Share
                        </div>
                        <p className="text-slate-200 text-xs font-sans leading-relaxed">
                          {alert.actionable_setup}
                        </p>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {/* PART B: QUANTCONNECT VOLATILITY RISK PREMIUM (VRP) HARVESTING */}
          <div className="space-y-3 pt-2">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-mono font-bold text-cyan-400">
              <div className="flex items-center gap-2">
                <Activity className="w-4 h-4 text-cyan-400" />
                <span>SYSTEMATIC <MetricTip term="ZERO-MEAN VRP">VRP</MetricTip> HARVESTING CANDIDATES (<MetricTip term="ATM_IV">IV30</MetricTip> &minus; <MetricTip term="RV21">RV21</MetricTip> &gt; 8.0%)</span>
              </div>
              <div className="flex items-center gap-2">
                {payoffRec?.short_vol_banned && (
                  <span className="px-2 py-0.5 rounded bg-rose-950 border border-rose-500 text-rose-200 font-bold">
                    SHORT-VOL HALTED — CIRCUIT BREAKER {obsSurf?.circuit_breaker_status || "RED"}
                  </span>
                )}
                <span className="text-slate-400 text-[11px]">
                  Optimal: High <MetricTip term="POP">PoP</MetricTip> Credit Spreads
                </span>
              </div>
            </div>

            {payoffRec?.short_vol_banned && (
              <div className="p-3 rounded-lg bg-rose-950/50 border border-rose-500/60 text-xs font-mono text-rose-200">
                CIRCUIT BREAKER GATE ACTIVE ({obsSurf?.circuit_breaker_status || "RED"}): All short-vol credit spread executions are HALTED until funding plumbing &amp; VIX9D/VIX normalize. Cards below are Observation-Only.
              </div>
            )}

            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
              {(data?.vrp_and_gamma_suite?.vrp_harvesting_trades || []).slice(0, 9).map((vrp: any) => {
                const isHighVrp = vrp.is_overpriced_vol;
                return (
                  <div
                    key={vrp.ticker}
                    className={`rounded-xl border p-4 space-y-2.5 font-mono text-xs transition ${isHighVrp
                      ? "border-emerald-500/50 bg-[#0C161D] shadow-md hover:border-emerald-400"
                      : "border-slate-800 bg-slate-900/60 hover:border-slate-700"
                      }`}
                  >
                    <div className="flex items-start justify-between gap-2 border-b border-slate-800 pb-2">
                      <div>
                        <div className="flex items-center gap-1.5">
                          <span className="text-base font-bold text-white">${vrp.ticker}</span>
                          <span className="text-slate-400">${vrp.spot_price}</span>
                        </div>
                        <span className={`text-[10px] font-bold ${vrp.vams_state >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                          VAMS: {vrp.vams_state >= 0 ? "BULLISH TREND" : "BEARISH TREND"} ({vrp.vams_score > 0 ? "+" : ""}{vrp.vams_score})
                        </span>
                      </div>

                      <span
                        className={`px-2 py-0.5 rounded text-[10px] font-bold border ${isHighVrp
                          ? "bg-emerald-950 border-emerald-600 text-emerald-300"
                          : "bg-slate-800 border-slate-700 text-slate-400"
                          }`}
                      >
                        VRP: {vrp.vrp_spread_pts > 0 ? "+" : ""}{vrp.vrp_spread_pts} pts
                      </span>
                    </div>

                    <div className="grid grid-cols-2 gap-2 text-[11px] p-2 rounded bg-black/40 border border-slate-800/80">
                      <div>
                        <span className="text-slate-500 text-[10px] block">IV 30D:</span>
                        <span className="font-bold text-cyan-300">{vrp.iv_30d_pct}%</span>
                      </div>
                      <div>
                        <span className="text-slate-500 text-[10px] block">RV 21D:</span>
                        <span className="font-bold text-amber-300">{vrp.rv_21d_pct}%</span>
                      </div>
                      <div>
                        <span className="text-slate-500 text-[10px] block">Put Wall Floor:</span>
                        <span className="font-semibold text-emerald-300">${vrp.put_wall}</span>
                      </div>
                      <div>
                        <span className="text-slate-500 text-[10px] block">Call Wall Cap:</span>
                        <span className="font-semibold text-rose-300">${vrp.call_wall}</span>
                      </div>
                    </div>

                    <div className="space-y-1.5 pt-1">
                      <div className="text-xs font-semibold text-emerald-400">
                        {payoffRec?.short_vol_banned ? `[BLOCKED ON CB] ${vrp.strategy_title}` : vrp.strategy_title}
                      </div>
                      <p className="text-slate-300 text-xs font-sans leading-relaxed">
                        {vrp.actionable_direction}
                      </p>
                      <div className="text-[10px] text-cyan-300 font-mono">
                        <MetricTip term="POP">PoP</MetricTip>: {vrp.expected_win_rate}
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          <SectionVerdictAdvisor
            sectionTitle="Module 6 Institutional Vol Scanner & VRP Advisory"
            whatItMeans="Isolates extreme 0DTE dealer gamma imbalances and high-VRP equity/ETF chains while gating short-vol harvesting dynamically behind Clock A Circuit Breaker."
            ifItChanges="If Circuit Breaker is RED or VIX9D/VIX > 1.05x, halt credit spreads immediately and rotate into $SGOV T-Bills or defined-risk debit convexity."
            verdict={
              payoffRec?.short_vol_banned
                ? `HALT SHORT-VOL: Circuit Breaker (${obsSurf?.circuit_breaker_status || "RED"}) overrides raw VRP spreads. Hold $SGOV collateral or buy defined-risk debit spreads.`
                : `Circuit Breaker permits defined-risk VRP credit spreads around Put/Call Walls (${(data?.vrp_and_gamma_suite?.vrp_harvesting_trades || []).length} candidates active) capped at 1.0% NAV risk.`
            }
            tone={payoffRec?.short_vol_banned ? "rose" : "emerald"}
            lookNext={[
              "Confirm SPY Spot remains above Gamma Flip before selling short-dated defined-risk put spreads.",
              "Track 0DTE Heat (<35% ADV allows walls to hold; >45% triggers intraday pin/unpin acceleration).",
              "Cross-check Global Macro Ribbon Lead Pulse & ^MOVE percentile before holding short gamma through FOMC/CPI.",
            ]}
          />
        </section>
      </div>
    </div>
  );
}
