"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  Activity,
  AlertTriangle,
  ArrowDownRight,
  ArrowUpRight,
  Calendar,
  CheckCircle2,
  ChevronRight,
  Compass,
  Database,
  Globe,
  Layers,
  Radar,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Target,
  TrendingUp,
} from "lucide-react";
import { MetricTip } from "@/components/FinancialTooltip";
import { ExplainPageLink } from "@/components/ExplainPageLink";
import { getApiUrl } from "@/lib/api";

function toneStyles(tone?: string) {
  switch ((tone || "").toUpperCase()) {
    case "GREEN":
    case "EMERALD":
      return {
        border: "border-emerald-500/45",
        bg: "bg-emerald-950/35",
        text: "text-emerald-300",
        pill: "bg-emerald-500/15 border-emerald-500/50 text-emerald-300",
        bar: "bg-emerald-500",
      };
    case "RED":
    case "ROSE":
      return {
        border: "border-rose-500/50",
        bg: "bg-rose-950/35",
        text: "text-rose-300",
        pill: "bg-rose-500/15 border-rose-500/50 text-rose-300",
        bar: "bg-rose-500",
      };
    case "AMBER":
      return {
        border: "border-amber-500/45",
        bg: "bg-amber-950/35",
        text: "text-amber-300",
        pill: "bg-amber-500/15 border-amber-500/50 text-amber-300",
        bar: "bg-amber-500",
      };
    default:
      return {
        border: "border-cyan-500/40",
        bg: "bg-cyan-950/25",
        text: "text-cyan-300",
        pill: "bg-cyan-500/15 border-cyan-500/45 text-cyan-300",
        bar: "bg-cyan-500",
      };
  }
}

function fmtSigned(val: any, suffix = "", digits = 2): string {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "N/A";
  const num = Number(val);
  return `${num >= 0 ? "+" : ""}${num.toFixed(digits)}${suffix}`;
}

export default function CommandCenterHomepage() {
  const [summary, setSummary] = useState<any>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const [compactView, setCompactView] = useState<boolean>(true);
  const [expandedBands, setExpandedBands] = useState<Record<string, boolean>>({
    band_3: false,
    band_4: false,
    band_5: false,
    band_6_table: false,
  });

  useEffect(() => {
    try {
      const saved = window.localStorage.getItem("macropulse_home_compact_v1");
      if (saved === "0") {
        setCompactView(false);
        setExpandedBands({ band_3: true, band_4: true, band_5: true, band_6_table: true });
      }
    } catch {
      // ignore storage errors
    }
  }, []);

  const applyViewMode = (isCompact: boolean) => {
    setCompactView(isCompact);
    setExpandedBands({
      band_3: !isCompact,
      band_4: !isCompact,
      band_5: !isCompact,
      band_6_table: !isCompact,
    });
    try {
      window.localStorage.setItem("macropulse_home_compact_v1", isCompact ? "1" : "0");
    } catch {
      // ignore storage errors
    }
  };

  const toggleBand = (key: string) => {
    setExpandedBands((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  const [showEconomyConfirm, setShowEconomyConfirm] = useState(false);
  const [economyResyncState, setEconomyResyncState] = useState<{
    status: "IDLE" | "RUNNING" | "COMPLETED" | "FAILED";
    stage?: string;
    progress_pct?: number;
    message?: string;
    summary?: any;
    error?: string;
  }>({ status: "IDLE" });

  const fetchCommandSummary = useCallback(async (force: boolean = false) => {
    setError(null);
    try {
      const res = await fetch(getApiUrl(`/api/v1/command-summary${force ? "?force=true" : ""}`), {
        cache: "no-store",
      });
      if (!res.ok) {
        const txt = await res.text().catch(() => "");
        throw new Error(`HTTP ${res.status}${txt ? `: ${txt.slice(0, 160)}` : ""}`);
      }
      const json = await res.json();
      setSummary(json);
    } catch (err: any) {
      setError(err?.message || "Failed to fetch /api/v1/command-summary");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchCommandSummary(false);
    fetch(getApiUrl("/api/v1/refresh/economy-history/status"), { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((st) => {
        if (st?.status) setEconomyResyncState(st);
      })
      .catch(() => {});

    const onGlobalRefresh = () => {
      fetchCommandSummary(false);
    };
    window.addEventListener("macro-nowcast-global-refresh", onGlobalRefresh);
    return () => window.removeEventListener("macro-nowcast-global-refresh", onGlobalRefresh);
  }, [fetchCommandSummary]);

  useEffect(() => {
    if (economyResyncState.status !== "RUNNING") return;
    const timer = setInterval(async () => {
      try {
        const res = await fetch(getApiUrl("/api/v1/refresh/economy-history/status"), { cache: "no-store" });
        if (res.ok) {
          const st = await res.json();
          setEconomyResyncState(st);
          if (st.status === "COMPLETED") {
            window.dispatchEvent(new CustomEvent("macro-nowcast-global-refresh"));
            fetchCommandSummary(false);
          }
        }
      } catch {
        // Ignore transient poll errors while resync continues on backend
      }
    }, 2500);
    return () => clearInterval(timer);
  }, [economyResyncState.status, fetchCommandSummary]);

  const handleTriggerEconomyResync = async () => {
    setShowEconomyConfirm(false);
    setEconomyResyncState({
      status: "RUNNING",
      stage: "initializing",
      progress_pct: 2,
      message: "Starting Economy Historical Data Resync...",
    });
    try {
      const res = await fetch(getApiUrl("/api/v1/refresh/economy-history"), { method: "POST" });
      if (res.ok) {
        setEconomyResyncState(await res.json());
      } else {
        setEconomyResyncState({
          status: "FAILED",
          error: `HTTP ${res.status} starting Economy Historical Resync.`,
        });
      }
    } catch (err: any) {
      setEconomyResyncState({
        status: "FAILED",
        error: err?.message || "Network error starting Economy Historical Resync.",
      });
    }
  };

  const band0 = summary?.band_0_plain_english_briefing || null;
  const band1 = summary?.band_1_macro_command || {};
  const band2 = summary?.band_2_vol_gate || {};
  const band3 = summary?.band_3_horizon_allocation || {};
  const band4 = summary?.band_4_capital_flows || {};
  const band5 = summary?.band_5_countries_12m || {};
  const band6 = summary?.band_6_top_opportunities || {};
  const warnings: string[] = Array.isArray(summary?.upstream_warnings) ? summary.upstream_warnings : [];

  const postureBorderCls =
    band0?.posture_code === "AGGRESSIVE_RISK_ON"
      ? "border-l-emerald-400"
      : band0?.posture_code === "DEFENSIVE_CAUTION"
        ? "border-l-amber-400"
        : band0?.posture_code === "CRISIS_HALT_SHORT_VOL"
          ? "border-l-rose-500"
          : "border-l-cyan-400";

  const posturePillCls =
    band0?.posture_code === "AGGRESSIVE_RISK_ON"
      ? "bg-emerald-500/15 border-emerald-500/50 text-emerald-300"
      : band0?.posture_code === "DEFENSIVE_CAUTION"
        ? "bg-amber-500/15 border-amber-500/50 text-amber-300"
        : band0?.posture_code === "CRISIS_HALT_SHORT_VOL"
          ? "bg-rose-500/15 border-rose-500/50 text-rose-300"
          : "bg-cyan-500/15 border-cyan-500/45 text-cyan-300";

  const briefingDotCls = (tone?: string) =>
    tone === "POSITIVE"
      ? "bg-emerald-400"
      : tone === "CAUTION"
        ? "bg-amber-400"
        : tone === "DANGER"
          ? "bg-rose-500"
          : "bg-cyan-400";

  const cb = band1?.clock_a_circuit_breaker || {};
  const traj = band1?.clock_b_regime_trajectory || {};
  const gci = traj?.global_credit_impulse || {};
  const barbell = band1?.ibkr_barbell || {};
  const cbStyle = toneStyles(cb?.status);

  return (
    <div className="space-y-6 pb-8">
      {/* TOP THIN STATUS BAR */}
      <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-2.5 rounded-xl bg-[#0c121e] border border-slate-800 text-xs font-mono">
        <div className="flex flex-wrap items-center gap-3">
          <span className="inline-flex items-center gap-1.5 font-bold text-slate-100">
            <Compass className="h-4 w-4 text-cyan-400" />
            <span>EXECUTIVE COMMAND CENTER</span>
          </span>
          <span className="text-slate-600">|</span>
          <span className="text-slate-400">
            As of: <strong className="text-slate-200">{summary?.as_of_utc || (loading ? "Loading..." : "Unavailable")}</strong>
          </span>
          {summary?.compute_time_ms !== undefined && (
            <span className="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-cyan-300 text-[11px]">
              {summary._cache_tier || "db"} · {summary.compute_time_ms}ms
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Link
            href="/risk-ledger"
            className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-slate-900 border border-slate-700 hover:border-cyan-500/60 text-slate-200 transition"
          >
            <Activity className="h-3.5 w-3.5 text-emerald-400" />
            <span>
              Signal Ledger Settled:{" "}
              <strong>
                {barbell?.signal_ledger_settled_count ?? 0} / {barbell?.signal_ledger_total_count ?? 0}
              </strong>
            </span>
          </Link>

          {warnings.length > 0 && (
            <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-amber-950/60 border border-amber-500/50 text-amber-200">
              <AlertTriangle className="h-3.5 w-3.5 text-amber-400" />
              <span>CACHE_EMPTY / DATA_UNAVAILABLE: {warnings.join(", ")}</span>
            </span>
          )}
        </div>
      </div>

      {/* EXPLICIT ERROR BANNER */}
      {error && (
        <div className="p-4 rounded-xl bg-rose-950/60 border border-rose-500/60 flex flex-wrap items-center justify-between gap-3 text-xs font-mono text-rose-200">
          <div className="flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 text-rose-400 shrink-0" />
            <span>Command Summary Error: {error}</span>
          </div>
          <button
            type="button"
            onClick={() => fetchCommandSummary(false)}
            className="px-3 py-1 rounded bg-rose-900/70 hover:bg-rose-800 border border-rose-400/50 text-white font-bold cursor-pointer"
          >
            Retry
          </button>
        </div>
      )}

      {/* BAND 0: PLAIN-ENGLISH MARKET BRIEFING (ABOVE-THE-FOLD 60-SECOND COCKPIT) */}
      <section className={`rounded-2xl bg-[#0c121e] border border-slate-800 border-l-4 ${postureBorderCls} p-5 space-y-4 shadow-xl`}>
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-3">
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="text-lg font-bold text-white tracking-tight">Market Briefing</h1>
            {band0?.posture_label && (
              <span className={`px-2.5 py-0.5 rounded-full border text-xs font-semibold ${posturePillCls}`}>
                {band0.posture_label}
              </span>
            )}
            {band0?.engines_total != null && (
              <span className="px-2.5 py-0.5 rounded-full bg-slate-900 border border-slate-700 text-xs font-mono text-slate-200">
                {band0.engines_agreeing}/{band0.engines_total} Engines Agree
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2 text-xs font-mono">
            {band0?.as_of_date && (
              <span className="text-slate-400">As of {band0.as_of_date}</span>
            )}
            <div className="inline-flex rounded-lg border border-slate-700 bg-slate-950 p-0.5">
              <button
                type="button"
                onClick={() => applyViewMode(true)}
                className={`px-2.5 py-1 rounded-md text-[11px] font-semibold transition cursor-pointer ${
                  compactView ? "bg-cyan-600/30 text-cyan-200" : "text-slate-400 hover:text-slate-200"
                }`}
              >
                Briefing + Key Cards
              </button>
              <button
                type="button"
                onClick={() => applyViewMode(false)}
                className={`px-2.5 py-1 rounded-md text-[11px] font-semibold transition cursor-pointer ${
                  !compactView ? "bg-cyan-600/30 text-cyan-200" : "text-slate-400 hover:text-slate-200"
                }`}
              >
                Expand All Details
              </button>
            </div>
            <ExplainPageLink slug="macro-command" />
          </div>
        </div>

        {band0?.agreement_summary && (
          <p className="text-sm text-slate-300 leading-relaxed">{band0.agreement_summary}</p>
        )}

        {!band0?.lines || band0.lines.length === 0 ? (
          <div className="text-sm text-slate-400">
            {loading ? "Loading plain-English market briefing..." : "Waiting for data sync to build today's market briefing."}
          </div>
        ) : (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {/* Left Column: Current Market Conditions */}
            <div className="rounded-xl bg-slate-950/60 border border-slate-800/90 p-4 space-y-3">
              <div className="text-[11px] font-mono font-bold uppercase tracking-wider text-slate-400">
                Current Market Conditions
              </div>
              <div className="space-y-2.5">
                {band0.lines
                  .filter((ln: any) => ln.group === "CONDITIONS")
                  .map((ln: any) => (
                    <div key={ln.id} className="flex items-start gap-2.5">
                      <span className={`mt-1.5 h-2 w-2 rounded-full shrink-0 ${briefingDotCls(ln.tone)}`} />
                      <div className="space-y-0.5">
                        <div className="text-xs font-bold text-slate-100">{ln.label}</div>
                        <p className="text-sm text-slate-200 leading-relaxed">{ln.text}</p>
                      </div>
                    </div>
                  ))}
              </div>
            </div>

            {/* Right Column: Action Plan & Top Ideas by Horizon */}
            <div className="rounded-xl bg-slate-950/60 border border-slate-800/90 p-4 space-y-3">
              <div className="text-[11px] font-mono font-bold uppercase tracking-wider text-slate-400">
                Action Plan &amp; Top Ideas by Horizon
              </div>
              <div className="space-y-2.5">
                {band0.lines
                  .filter((ln: any) => ln.group === "ACTIONS")
                  .map((ln: any) => (
                    <div key={ln.id} className="flex items-start gap-2.5">
                      <span className={`mt-1.5 h-2 w-2 rounded-full shrink-0 ${briefingDotCls(ln.tone)}`} />
                      <div className="flex-1 space-y-0.5">
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-xs font-bold text-slate-100">{ln.label}</span>
                          {ln.deep_link && (
                            <Link
                              href={ln.deep_link}
                              className="text-cyan-400 hover:text-cyan-300 text-xs font-mono shrink-0"
                            >
                              &rarr;
                            </Link>
                          )}
                        </div>
                        <p className="text-sm text-slate-200 leading-relaxed">{ln.text}</p>
                      </div>
                    </div>
                  ))}
              </div>
            </div>
          </div>
        )}
      </section>

      {/* BAND 1: TWO-CLOCK MACRO COMMAND & IBKR BARBELL */}
      <section className="rounded-2xl bg-[#0c121e] border border-slate-800 p-5 space-y-4 shadow-xl">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
          <div className="flex items-center gap-2">
            <ShieldAlert className={`h-5 w-5 ${cbStyle.text}`} />
            <h1 className="text-base font-mono font-bold text-white uppercase tracking-wide">
              Band 1 · Two-Clock Macro Command &amp; IBKR Barbell
            </h1>
          </div>
          <div className="flex items-center gap-3 text-xs font-mono">
            <Link href="/42-macro" className="text-cyan-400 hover:text-cyan-300 inline-flex items-center gap-1">
              <span>42 Macro / Liquidity</span>
              <ChevronRight className="h-3.5 w-3.5" />
            </Link>
            <Link href="/risk-ledger" className="text-emerald-400 hover:text-emerald-300 inline-flex items-center gap-1">
              <span>Risk Ledger</span>
              <ChevronRight className="h-3.5 w-3.5" />
            </Link>
            <ExplainPageLink slug="macro-command" />
          </div>
        </div>

        <p className="text-xs text-slate-300 leading-relaxed">
          {band1?.plain_english_summary ||
            "Separates fast funding-plumbing stress checks (Clock A) from slow 6–12 month global credit direction (Clock B) to size your IBKR T-Bill vs. KISS-Lite portfolio split."}
        </p>

        {band1?.status === "CACHE_EMPTY" ? (
          <div className="p-4 rounded-xl bg-amber-950/30 border border-amber-500/40 text-xs font-mono text-amber-200">
            CACHE_EMPTY: {band1.message}
          </div>
        ) : (
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
            {/* Clock A: Immediate Circuit Breaker */}
            <div className={`lg:col-span-5 rounded-xl border p-4 space-y-3 ${cbStyle.bg} ${cbStyle.border}`}>
              <div className="flex items-center justify-between gap-2">
                <div>
                  <div className="text-[10px] font-mono uppercase tracking-wider text-slate-400">
                    Clock A · Immediate Circuit Breaker (1W–1M)
                  </div>
                  <div className={`text-lg font-mono font-extrabold ${cbStyle.text}`}>
                    {cb?.label || cb?.status || "DATA_UNAVAILABLE"}
                  </div>
                </div>
                <span className={`px-2.5 py-1 rounded-full border text-xs font-mono font-bold ${cbStyle.pill}`}>
                  {cb?.status || "UNKNOWN"}
                </span>
              </div>

              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs font-mono">
                <div className="p-2 rounded-lg bg-slate-950/70 border border-slate-800">
                  <div className="text-[10px] text-slate-400">
                    <MetricTip term="SOFR-IORB">SOFR−IORB</MetricTip>
                  </div>
                  <div className="font-bold text-slate-100 mt-0.5">
                    {cb?.sofr_iorb_bps !== null && cb?.sofr_iorb_bps !== undefined ? `${fmtSigned(cb.sofr_iorb_bps, " bps", 1)}` : "N/A"}
                  </div>
                </div>
                <div className="p-2 rounded-lg bg-slate-950/70 border border-slate-800">
                  <div className="text-[10px] text-slate-400">
                    <MetricTip term="WRESBAL/GDP">WRESBAL/GDP</MetricTip>
                  </div>
                  <div className="font-bold text-slate-100 mt-0.5">
                    {cb?.reserves_to_gdp_pct !== null && cb?.reserves_to_gdp_pct !== undefined ? `${cb.reserves_to_gdp_pct}%` : "N/A"}
                  </div>
                </div>
                <div className="p-2 rounded-lg bg-slate-950/70 border border-slate-800">
                  <div className="text-[10px] text-slate-400">
                    <MetricTip term="HY OAS">HY OAS 20D Δ</MetricTip>
                  </div>
                  <div className="font-bold text-slate-100 mt-0.5">
                    {cb?.hy_oas_chg_20d_bps !== null && cb?.hy_oas_chg_20d_bps !== undefined ? `${fmtSigned(cb.hy_oas_chg_20d_bps, " bps", 1)}` : "N/A"}
                  </div>
                </div>
                <div className="p-2 rounded-lg bg-slate-950/70 border border-slate-800">
                  <div className="text-[10px] text-slate-400">
                    <MetricTip term="VIX9D/VIX">VIX9D/VIX</MetricTip>
                  </div>
                  <div className="font-bold text-slate-100 mt-0.5">
                    {cb?.vix9d_vix_ratio !== null && cb?.vix9d_vix_ratio !== undefined ? `${cb.vix9d_vix_ratio}x` : "N/A"}
                  </div>
                </div>
              </div>

              <p className="text-xs font-mono text-slate-200 leading-relaxed">
                {cb?.plain_english_trigger}
              </p>
            </div>

            {/* Clock B: Forward 6-12M Regime Trajectory */}
            <div className="lg:col-span-4 rounded-xl bg-slate-950/70 border border-slate-800 p-4 space-y-3">
              <div className="flex items-center justify-between gap-2">
                <div>
                  <div className="text-[10px] font-mono uppercase tracking-wider text-slate-400">
                    Clock B · 6–12M Regime Trajectory
                  </div>
                  <div className="text-base font-mono font-bold text-cyan-300">
                    <MetricTip term="CREDIT IMPULSE">Global Cycle</MetricTip>: {gci?.global_cycle_bias || "DATA_UNAVAILABLE"}
                  </div>
                </div>
                <span className="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-[10px] font-mono text-slate-300">
                  {traj?.active_regime_label || "N/A"} · {traj?.hedgeye_quad || "N/A"}
                </span>
              </div>

              <div className="grid grid-cols-2 gap-2 text-xs font-mono">
                <div className="p-2 rounded-lg bg-slate-900/80 border border-slate-800">
                  <div className="text-[10px] text-slate-400">US 13W Credit Impulse</div>
                  <div className="font-bold text-slate-100 mt-0.5">
                    {gci?.us_13w !== null && gci?.us_13w !== undefined ? fmtSigned(gci.us_13w, "%", 2) : "DATA_UNAVAILABLE"}
                  </div>
                </div>
                <div className="p-2 rounded-lg bg-slate-900/80 border border-slate-800">
                  <div className="text-[10px] text-slate-400">China BIS Impulse</div>
                  <div className="font-bold text-slate-100 mt-0.5">
                    {gci?.china_bis_impulse !== null && gci?.china_bis_impulse !== undefined ? fmtSigned(gci.china_bis_impulse, "%", 2) : "N/A"}
                  </div>
                </div>
                <div className="p-2 rounded-lg bg-slate-900/80 border border-slate-800">
                  <div className="text-[10px] text-slate-400">Eurozone BIS Impulse</div>
                  <div className="font-bold text-slate-100 mt-0.5">
                    {gci?.eurozone_bis_impulse !== null && gci?.eurozone_bis_impulse !== undefined ? fmtSigned(gci.eurozone_bis_impulse, "%", 2) : "N/A"}
                  </div>
                </div>
                <div className="p-2 rounded-lg bg-slate-900/80 border border-slate-800">
                  <div className="text-[10px] text-slate-400">
                    <MetricTip term="OECD CLI">OECD G10 CLI</MetricTip>
                  </div>
                  <div className="font-bold text-cyan-300 mt-0.5">
                    {traj?.oecd_g10_cli_diffusion_pct !== null && traj?.oecd_g10_cli_diffusion_pct !== undefined
                      ? `${traj.oecd_g10_cli_diffusion_pct}% rising`
                      : "N/A"}
                  </div>
                </div>
              </div>
              <div className="text-[11px] font-mono text-slate-400">
                Forward 1Q Context: <strong className="text-slate-200">{traj?.forward_1q_quad || "N/A"}</strong> · Macro Throttle:{" "}
                <strong className="text-slate-200">{traj?.macro_throttle_pct ?? "N/A"}%</strong>
                {traj?.tactical_next_regime && traj.tactical_next_regime !== "DATA_UNAVAILABLE" && (
                  <>
                    {" "}· Tactical Next: <strong className="text-amber-300">{String(traj.tactical_next_regime).replace(/_/g, " ")}</strong>
                  </>
                )}
              </div>
              {traj?.proactive_stress_override && traj.proactive_stress_override !== "NONE" && (
                <div className="mt-1.5 px-2.5 py-1.5 rounded-lg bg-amber-950/60 border border-amber-500/60 text-[11px] font-mono text-amber-200">
                  <strong><MetricTip term="PROACTIVE_STRESS_OVERRIDE">{traj.proactive_stress_override}</MetricTip>:</strong>{" "}
                  {(traj.proactive_stress_reasons || []).join(" · ")}
                </div>
              )}
            </div>

            {/* IBKR Barbell Posture */}
            <div className="lg:col-span-3 rounded-xl bg-slate-950/70 border border-slate-800 p-4 flex flex-col justify-between space-y-3">
              <div>
                <div className="text-[10px] font-mono uppercase tracking-wider text-slate-400">
                  Default IBKR Barbell Split
                </div>
                <div className="text-sm font-mono font-bold text-white mt-0.5">
                  <MetricTip term="KISS-LITE">KISS-Lite</MetricTip> {barbell?.kiss_lite_pct ?? "N/A"}% / T-Bills{" "}
                  {barbell?.tbill_collateral_pct ?? "N/A"}%
                </div>
              </div>

              <div className="space-y-2">
                <div className="w-full h-3 rounded-full overflow-hidden bg-slate-900 border border-slate-800 flex">
                  <div
                    className="bg-emerald-500 h-full"
                    style={{ width: `${Number(barbell?.kiss_lite_pct || 0)}%` }}
                    title={`KISS-Lite Core ($VT/$GLDM): ${barbell?.kiss_lite_pct || 0}%`}
                  />
                  <div
                    className="bg-cyan-500 h-full"
                    style={{ width: `${Number(barbell?.tbill_collateral_pct || 0)}%` }}
                    title={`T-Bill Margin Collateral ($SGOV/$USFR): ${barbell?.tbill_collateral_pct || 0}%`}
                  />
                </div>
                <div className="flex justify-between text-[10px] font-mono text-slate-400">
                  <span className="text-emerald-300">Core $VT/$GLDM (0% Crypto)</span>
                  <span className="text-cyan-300">$SGOV/$USFR Collateral</span>
                </div>
              </div>

              <div className="grid grid-cols-2 gap-2 text-[11px] font-mono pt-1 border-t border-slate-800">
                <div>
                  <span className="text-slate-400 block text-[10px]">Max Risk / Trade</span>
                  <strong className="text-white">{barbell?.max_risk_per_trade_pct ?? 1.0}% NAV</strong>
                </div>
                <div>
                  <span className="text-slate-400 block text-[10px]">
                    <MetricTip term="RORO">RORO Days</MetricTip>
                  </span>
                  <strong className="text-white">{barbell?.roro_days_in_state ?? "N/A"}d</strong>
                </div>
              </div>
            </div>
          </div>
        )}

        {/* SYNTHETIC LEADING INDICATORS PULSE STRIP (6 DB-Synthesized Leading Indicators) */}
        {Array.isArray(band1?.leading_pulse?.indicators) && band1.leading_pulse.indicators.length > 0 && (
          <div className="pt-3 border-t border-slate-800/80 space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-mono">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-bold text-indigo-300 uppercase">
                  <MetricTip term="LEADING COMPOSITE">Synthetic Leading Indicators Pulse</MetricTip>
                </span>
                <span className="px-2 py-0.5 rounded bg-indigo-950/70 border border-indigo-500/50 text-indigo-200 font-bold">
                  Composite: {band1.leading_pulse.master_leading_composite ?? "N/A"}/100 ({band1.leading_pulse.master_state || "N/A"})
                </span>
                <span className="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-slate-300">
                  Fwd Tilt: <strong className="text-cyan-300">{band1.leading_pulse.dominant_forward_quad || "N/A"}</strong>
                </span>
                {band1.leading_pulse.spy_divergence_warning && (
                  <span className="px-2 py-0.5 rounded bg-amber-500/20 border border-amber-400 text-amber-200 font-bold inline-flex items-center gap-1">
                    <AlertTriangle className="h-3 w-3" /> SPY INTERNAL DIVERGENCE (&gt;1.25σ)
                  </span>
                )}
              </div>
              <span className="text-[11px] text-slate-400">2–4Q Macro Lead → 5–20D Vol Fragility</span>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-6 gap-2.5 font-mono text-xs">
              {band1.leading_pulse.indicators.map((ind: any) => {
                const isStressMetric = ind.id === "VOL_TAIL_LEAD" || ind.id === "COT_UNWIND_LEAD";
                const toneKey =
                  ind.state === "STRESS"
                    ? "ROSE"
                    : ind.state === "WARNING"
                      ? "AMBER"
                      : ind.state === "EXPANSION" || ind.state === "CALM"
                        ? "EMERALD"
                        : "CYAN";
                const st = toneStyles(toneKey);
                return (
                  <div
                    key={ind.id}
                    className={`p-2.5 rounded-xl border space-y-1 ${st.bg} ${st.border}`}
                    title={`${ind.plain_english_summary} | ${ind.what_change_means}`}
                  >
                    <div className="flex items-center justify-between gap-1">
                      <span className="text-[10px] font-bold text-slate-200 truncate">
                        <MetricTip term={ind.id}>{ind.id.replace("_SCORE", "").replace("_", " ")}</MetricTip>
                      </span>
                      <span className={`px-1.5 py-0.5 rounded border text-[9px] font-bold ${st.pill}`}>
                        {ind.state}
                      </span>
                    </div>
                    <div className="flex items-baseline justify-between">
                      <span className={`text-sm font-extrabold ${st.text}`}>
                        {ind.score_0_100 !== null && ind.score_0_100 !== undefined ? `${ind.score_0_100}/100` : "N/A"}
                      </span>
                      <span className="text-[10px] text-slate-400">{ind.lead_horizon}</span>
                    </div>
                    <p className="text-[10px] font-sans text-slate-300 leading-snug line-clamp-2">
                      {isStressMetric ? ind.what_change_means : ind.plain_english_summary}
                    </p>
                  </div>
                );
              })}
            </div>
          </div>
        )}

        {/* 5 ZERO-API SYNTHETIC LEADING RISK & REGIME RADAR */}
        {band1?.synthetic_leading_radar && band1.synthetic_leading_radar.status !== "DATA_UNAVAILABLE" && (
          <div className="pt-3 border-t border-slate-800/80 space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-mono">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-bold text-cyan-300 uppercase">
                  Synthetic Leading Risk &amp; Regime Radar (5 Zero-API Gauges)
                </span>
                {band1.synthetic_leading_radar.convergence_status &&
                  band1.synthetic_leading_radar.convergence_status !== "DATA_UNAVAILABLE" && (
                    <span
                      className={`px-2 py-0.5 rounded border font-bold ${
                        band1.synthetic_leading_radar.convergence_status === "DANGEROUS_DIVERGENCE"
                          ? "bg-amber-950/70 border-amber-500 text-amber-300"
                          : band1.synthetic_leading_radar.convergence_status === "FULL_CONFIRMATION"
                            ? "bg-emerald-950/70 border-emerald-500 text-emerald-300"
                            : "bg-slate-900 border-slate-700 text-slate-300"
                      }`}
                    >
                      Flows: {String(band1.synthetic_leading_radar.convergence_status).replace(/_/g, " ")}
                    </span>
                  )}
              </div>
              <span className="text-[11px] text-slate-400">
                Structural: <strong className="text-slate-200">{String(band1.synthetic_leading_radar.structural_next_regime || "N/A").replace(/_/g, " ")}</strong>
                {" "}· Tactical: <strong className="text-amber-300">{String(band1.synthetic_leading_radar.tactical_next_regime || "N/A").replace(/_/g, " ")}</strong>
              </span>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-2.5 font-mono text-xs">
              {/* 1. SYNTH_FCI_G */}
              <div className="p-2.5 rounded-xl bg-slate-950/70 border border-slate-800 space-y-1">
                <div className="flex items-center justify-between gap-1">
                  <span className="text-[10px] font-bold text-slate-300">
                    <MetricTip term="SYNTH_FCI_G">SYNTH_FCI_G</MetricTip>
                  </span>
                  <span className={`px-1.5 py-0.5 rounded text-[9px] font-bold ${
                    band1.synthetic_leading_radar.synth_fci_g?.state === "RESTRICTIVE_DRAG"
                      ? "bg-rose-950/80 text-rose-300 border border-rose-500/50"
                      : band1.synthetic_leading_radar.synth_fci_g?.state === "EXPANSIONARY_TAILWIND"
                        ? "bg-emerald-950/80 text-emerald-300 border border-emerald-500/50"
                        : "bg-slate-900 text-slate-300 border border-slate-700"
                  }`}>
                    {String(band1.synthetic_leading_radar.synth_fci_g?.state || "N/A").replace(/_/g, " ")}
                  </span>
                </div>
                <div className="text-sm font-extrabold text-white">
                  {band1.synthetic_leading_radar.synth_fci_g?.score ?? "N/A"}/100
                  {band1.synthetic_leading_radar.synth_fci_g?.impulse_bps != null && (
                    <span className="ml-1.5 text-[10px] text-slate-400">
                      ({band1.synthetic_leading_radar.synth_fci_g.impulse_bps >= 0 ? "+" : ""}
                      {band1.synthetic_leading_radar.synth_fci_g.impulse_bps} bps)
                    </span>
                  )}
                </div>
                <div className="text-[10px] font-sans text-slate-400">2–4Q GDP/EPS impulse from rates, spreads, USD &amp; liquidity.</div>
              </div>

              {/* 2. CREDIT_VOL_DISLOC */}
              <div className="p-2.5 rounded-xl bg-slate-950/70 border border-slate-800 space-y-1">
                <div className="flex items-center justify-between gap-1">
                  <span className="text-[10px] font-bold text-slate-300">
                    <MetricTip term="CREDIT_VOL_DISLOC">Credit-Vol Z</MetricTip>
                  </span>
                  <span className={`px-1.5 py-0.5 rounded text-[9px] font-bold ${
                    band1.synthetic_leading_radar.credit_vol_disloc?.state === "CREDIT_WARNING_VOL_COMPLACENT"
                      ? "bg-amber-950/80 text-amber-300 border border-amber-500/50"
                      : band1.synthetic_leading_radar.credit_vol_disloc?.state === "VOL_PANIC_CREDIT_CALM"
                        ? "bg-emerald-950/80 text-emerald-300 border border-emerald-500/50"
                        : "bg-slate-900 text-slate-300 border border-slate-700"
                  }`}>
                    {String(band1.synthetic_leading_radar.credit_vol_disloc?.state || "N/A").replace(/_/g, " ")}
                  </span>
                </div>
                <div className="text-sm font-extrabold text-white">
                  {band1.synthetic_leading_radar.credit_vol_disloc?.z_score != null
                    ? `${Number(band1.synthetic_leading_radar.credit_vol_disloc.z_score) >= 0 ? "+" : ""}${Number(band1.synthetic_leading_radar.credit_vol_disloc.z_score).toFixed(2)}σ`
                    : "N/A"}
                </div>
                <div className="text-[10px] font-sans text-slate-400">2–8W lead: ≥+1.25σ means credit warns while VIX sleeps.</div>
              </div>

              {/* 3. DCFI */}
              <div className="p-2.5 rounded-xl bg-slate-950/70 border border-slate-800 space-y-1">
                <div className="flex items-center justify-between gap-1">
                  <span className="text-[10px] font-bold text-slate-300">
                    <MetricTip term="DCFI">DCFI Fragility</MetricTip>
                  </span>
                  <span className={`px-1.5 py-0.5 rounded text-[9px] font-bold ${
                    band1.synthetic_leading_radar.dealer_convexity_fragility?.state === "AIR_POCKET_FRAGILE"
                      ? "bg-rose-950/80 text-rose-300 border border-rose-500/50"
                      : band1.synthetic_leading_radar.dealer_convexity_fragility?.state === "ELEVATED_FRAGILITY"
                        ? "bg-amber-950/80 text-amber-300 border border-amber-500/50"
                        : "bg-emerald-950/80 text-emerald-300 border border-emerald-500/50"
                  }`}>
                    {String(band1.synthetic_leading_radar.dealer_convexity_fragility?.state || "N/A").replace(/_/g, " ")}
                  </span>
                </div>
                <div className="text-sm font-extrabold text-white">
                  {band1.synthetic_leading_radar.dealer_convexity_fragility?.score ?? "N/A"}/100
                </div>
                <div className="text-[10px] font-sans text-slate-400">1–15D air-pocket risk: GEX, flip dist, blackout &amp; VX COT.</div>
              </div>

              {/* 4. RESERVE_LCLOR */}
              <div className="p-2.5 rounded-xl bg-slate-950/70 border border-slate-800 space-y-1">
                <div className="flex items-center justify-between gap-1">
                  <span className="text-[10px] font-bold text-slate-300">
                    <MetricTip term="RESERVE_LCLOR">LCLoR Dist</MetricTip>
                  </span>
                  <span className={`px-1.5 py-0.5 rounded text-[9px] font-bold ${
                    band1.synthetic_leading_radar.reserve_lclor?.state === "SCARCITY_ALERT"
                      ? "bg-rose-950/80 text-rose-300 border border-rose-500/50"
                      : band1.synthetic_leading_radar.reserve_lclor?.state === "WATCH"
                        ? "bg-amber-950/80 text-amber-300 border border-amber-500/50"
                        : "bg-emerald-950/80 text-emerald-300 border border-emerald-500/50"
                  }`}>
                    {String(band1.synthetic_leading_radar.reserve_lclor?.state || "N/A").replace(/_/g, " ")}
                  </span>
                </div>
                <div className="text-sm font-extrabold text-white">
                  {band1.synthetic_leading_radar.reserve_lclor?.distance_pp != null
                    ? `${Number(band1.synthetic_leading_radar.reserve_lclor.distance_pp) >= 0 ? "+" : ""}${Number(band1.synthetic_leading_radar.reserve_lclor.distance_pp).toFixed(2)}pp`
                    : "N/A"}
                  {band1.synthetic_leading_radar.reserve_lclor?.runway_weeks != null && (
                    <span className="ml-1.5 text-[10px] text-amber-300">
                      ({band1.synthetic_leading_radar.reserve_lclor.runway_weeks}w)
                    </span>
                  )}
                </div>
                <div className="text-[10px] font-sans text-slate-400">Bank reserves vs 9.5% LCLoR floor (nowcasted GDP).</div>
              </div>

              {/* 5. CASSI */}
              <div className="p-2.5 rounded-xl bg-slate-950/70 border border-slate-800 space-y-1">
                <div className="flex items-center justify-between gap-1">
                  <span className="text-[10px] font-bold text-slate-300">
                    <MetricTip term="CASSI">CASSI Sync</MetricTip>
                  </span>
                  <span className={`px-1.5 py-0.5 rounded text-[9px] font-bold ${
                    band1.synthetic_leading_radar.cassi_stress_sync?.state === "SYSTEMIC_CONTAGION"
                      ? "bg-rose-950/80 text-rose-300 border border-rose-500/50"
                      : band1.synthetic_leading_radar.cassi_stress_sync?.state === "IDIOSYNCRATIC_NOISE_DIP_BUY"
                        ? "bg-emerald-950/80 text-emerald-300 border border-emerald-500/50"
                        : "bg-slate-900 text-slate-300 border border-slate-700"
                  }`}>
                    {String(band1.synthetic_leading_radar.cassi_stress_sync?.state || "N/A").replace(/_/g, " ")}
                  </span>
                </div>
                <div className="text-sm font-extrabold text-white">
                  {band1.synthetic_leading_radar.cassi_stress_sync?.score ?? "N/A"}/100
                </div>
                <div className="text-[10px] font-sans text-slate-400">≥70 = systemic contagion (hedge beta); ≤35 = dip-buy noise.</div>
              </div>
            </div>
          </div>
        )}

        {/* STEP 1 HARVEST: COMPACT VP LPPL CLIMAX & BREADTH THRUST RISK STRIP */}
        {(() => {
          const vpH = band1?.vp_climax_breadth;
          if (!vpH || vpH.status === "DATA_UNAVAILABLE") return null;
          const alerts = Array.isArray(vpH.lppl_climax_alerts) ? vpH.lppl_climax_alerts.slice(0, 3) : [];
          return (
            <div className="pt-3 border-t border-slate-800/80 flex flex-wrap items-center justify-between gap-2 text-xs font-mono">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-bold text-slate-300 uppercase">
                  <MetricTip term="BREADTH THRUST">VP Breadth &amp; Climax</MetricTip>:
                </span>
                {vpH.breadth_thrust_active ? (
                  <span className="px-2 py-0.5 rounded border border-emerald-500/60 bg-emerald-950/60 text-emerald-300 font-bold">
                    BREADTH THRUST ACTIVE
                  </span>
                ) : vpH.narrow_breadth_warning ? (
                  <span className="px-2 py-0.5 rounded border border-amber-500/60 bg-amber-950/60 text-amber-300 font-bold">
                    NARROW BREADTH WARNING
                  </span>
                ) : (
                  <span className="px-2 py-0.5 rounded border border-slate-700 bg-slate-900 text-slate-300">
                    BREADTH BALANCED
                  </span>
                )}
                <span className="text-slate-600">|</span>
                <span className="text-slate-400">
                  <MetricTip term="LPPL CLIMAX">LPPL Climax</MetricTip>:
                </span>
                {alerts.length === 0 ? (
                  <span className="text-slate-400 font-sans">No active LPPL climax alerts</span>
                ) : (
                  alerts.map((a: any) => (
                    <span
                      key={`${a.ticker}-${a.climax_type}`}
                      className={`px-2 py-0.5 rounded border font-bold ${
                        a.climax_type === "BUBBLE_CLIMAX"
                          ? "border-rose-500/60 bg-rose-950/60 text-rose-300"
                          : "border-amber-500/60 bg-amber-950/60 text-amber-300"
                      }`}
                    >
                      ${a.ticker} {a.climax_type === "BUBBLE_CLIMAX" ? "BUBBLE" : "CRASH"} {a.confidence_score}%
                      {a.days_to_tc != null ? ` (${a.days_to_tc}d)` : ""}
                    </span>
                  ))
                )}
              </div>
              <Link href="/vp-radar" className="text-cyan-400 hover:text-cyan-300 inline-flex items-center gap-0.5 font-bold shrink-0">
                <span>Deep-Dive &rarr;</span>
              </Link>
            </div>
          );
        })()}
      </section>

      {/* BAND 2: OPTIONS & VOL GATE + NEXT 10-DAY BINARY CATALYSTS */}
      <section className="rounded-2xl bg-[#0c121e] border border-slate-800 p-5 space-y-4 shadow-xl">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
          <div className="flex items-center gap-2">
            <Radar className="h-5 w-5 text-cyan-400" />
            <h2 className="text-base font-mono font-bold text-white uppercase tracking-wide">
              Band 2 · Options &amp; Vol Gate + Next 10-Day Binary Catalysts
            </h2>
          </div>
          <Link href="/options-lab" className="text-xs font-mono text-cyan-400 hover:text-cyan-300 inline-flex items-center gap-1">
            <span>Open Options Lab</span>
            <ChevronRight className="h-3.5 w-3.5" />
          </Link>
        </div>

        <p className="text-xs text-slate-300 leading-relaxed">
          {band2?.plain_english_summary ||
            "Checks whether index and bond volatility are cheap, fair, or in crisis backwardation—and warns when FOMC, CPI, NFP, QRA, or OPEX catalysts fall within 10 trading days."}
        </p>

        <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
          <div className="lg:col-span-5 grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-2 gap-2.5 font-mono text-xs">
            <div className="p-3 rounded-xl bg-slate-950/70 border border-slate-800">
              <div className="text-[10px] text-slate-400">
                <MetricTip term="VRP Z">VRP Z (252D)</MetricTip>
              </div>
              <div className="text-base font-bold text-slate-100 mt-1">
                {band2?.vrp_30d_z_252d !== null && band2?.vrp_30d_z_252d !== undefined
                  ? `${fmtSigned(band2.vrp_30d_z_252d, "σ", 2)}`
                  : "CACHE_EMPTY"}
              </div>
              <div className="text-[10px] text-slate-400">
                Spread: {band2?.vrp_30d !== null && band2?.vrp_30d !== undefined ? fmtSigned(band2.vrp_30d, " pts", 2) : "N/A"}
              </div>
            </div>

            <div className="p-3 rounded-xl bg-slate-950/70 border border-slate-800">
              <div className="text-[10px] text-slate-400">
                <MetricTip term="VIX9D/VIX">VIX9D/VIX</MetricTip>
              </div>
              <div className={`text-base font-bold mt-1 ${band2?.term_structure_state === "BACKWARDATION" ? "text-rose-300" : "text-emerald-300"}`}>
                {band2?.vix9d_vix_ratio !== null && band2?.vix9d_vix_ratio !== undefined ? `${band2.vix9d_vix_ratio}x` : "N/A"}
              </div>
              <div className="text-[10px] text-slate-400">{band2?.term_structure_state || "N/A"}</div>
            </div>

            <div className="p-3 rounded-xl bg-slate-950/70 border border-slate-800">
              <div className="text-[10px] text-slate-400">
                <MetricTip term="^MOVE">^MOVE Bond Vol</MetricTip>
              </div>
              <div className="text-base font-bold text-slate-100 mt-1">
                {band2?.move_index !== null && band2?.move_index !== undefined ? band2.move_index : "N/A"}
              </div>
              <div className="text-[10px] text-slate-400">
                1Y Pctile: {band2?.move_pctile_1y !== null && band2?.move_pctile_1y !== undefined ? `${band2.move_pctile_1y}%` : "N/A"}
              </div>
            </div>

            <div className="p-3 rounded-xl bg-slate-950/70 border border-slate-800">
              <div className="text-[10px] text-slate-400">
                <MetricTip term="SPOT-VOL CORR">20D Spot-Vol Corr</MetricTip>
              </div>
              <div className="text-base font-bold text-slate-100 mt-1">
                {band2?.spot_vol_corr_20d !== null && band2?.spot_vol_corr_20d !== undefined ? band2.spot_vol_corr_20d : "N/A"}
              </div>
              <div className="text-[10px] text-slate-400 truncate" title={band2?.spot_vol_regime_flag}>
                <MetricTip term="25D SKEW">25Δ Skew</MetricTip>: {band2?.rr_25d ?? "N/A"} ({band2?.rr_25d_status || "N/A"})
              </div>
            </div>
          </div>

          {/* Permitted Options Posture Callout */}
          <div className={`lg:col-span-4 rounded-xl border p-4 space-y-2 ${toneStyles(band2?.payoff_recommendation?.tone).bg} ${toneStyles(band2?.payoff_recommendation?.tone).border}`}>
            <div className="flex items-center justify-between gap-2">
              <div className="text-[10px] font-mono uppercase tracking-wider text-slate-400">
                Permitted IBKR Options Posture
              </div>
              {band2?.vol_tail_lead?.score_0_100 !== null && band2?.vol_tail_lead?.score_0_100 !== undefined && (
                <span className="px-1.5 py-0.5 rounded bg-slate-950/80 border border-slate-700 text-[10px] font-mono text-amber-200">
                  <MetricTip term="VOL_TAIL_LEAD">Tail Lead</MetricTip>: {band2.vol_tail_lead.score_0_100} ({band2.vol_tail_lead.state})
                </span>
              )}
            </div>
            <div className="text-sm font-mono font-extrabold text-white">
              {String(band2?.permitted_options_posture || "DATA_UNAVAILABLE").replace(/_/g, " ")}
            </div>
            <div className="text-xs font-mono text-cyan-200 font-semibold">
              {band2?.payoff_recommendation?.structure || "N/A"}
            </div>
            <p className="text-xs text-slate-300 leading-relaxed">
              {band2?.payoff_recommendation?.rationale || "Waiting on options surface telemetry."}
            </p>
          </div>

          {/* Next 10-Trading-Day Binary Catalysts */}
          <div className="lg:col-span-3 rounded-xl bg-slate-950/70 border border-slate-800 p-4 space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <span className="text-[10px] font-mono uppercase tracking-wider text-slate-400 inline-flex items-center gap-1">
                <Calendar className="h-3.5 w-3.5 text-amber-400" />
                <span>Next 10-Day Catalysts</span>
              </span>
              {band2?.event_vol_warning && (
                <span className="px-1.5 py-0.5 rounded bg-amber-500/20 border border-amber-400 text-amber-200 text-[10px] font-mono font-bold">
                  EVENT VOL &le;3D
                </span>
              )}
            </div>

            <div className="space-y-1.5 max-h-40 overflow-y-auto pr-1">
              {(band2?.upcoming_catalysts || []).length === 0 ? (
                <div className="text-xs font-mono text-slate-400">No major scheduled macro/OPEX catalysts within 10 trading days.</div>
              ) : (
                (band2.upcoming_catalysts || []).map((cat: any) => (
                  <div
                    key={`${cat.date}-${cat.category}`}
                    className={`flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg border text-[11px] font-mono ${
                      cat.trading_days_away <= 3
                        ? "bg-amber-950/40 border-amber-500/50 text-amber-100"
                        : "bg-slate-900/70 border-slate-800 text-slate-200"
                    }`}
                  >
                    <div className="truncate">
                      <span className="font-bold">{cat.event}</span>
                      <span className="text-slate-400 ml-1.5">({cat.date})</span>
                    </div>
                    <span className="px-1.5 py-0.5 rounded bg-slate-950 border border-slate-700 font-bold shrink-0">
                      {cat.t_minus_label}
                    </span>
                  </div>
                ))
              )}
            </div>
            <div className="text-[10px] font-mono text-slate-500">Source: Scheduled Calendar</div>
          </div>
        </div>
      </section>

      {/* BAND 3: 3-HORIZON UNCONSTRAINED IBKR ALLOCATION MATRIX */}
      <section className="rounded-2xl bg-[#0c121e] border border-slate-800 p-5 space-y-4 shadow-xl">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
          <div className="flex items-center gap-2">
            <Layers className="h-5 w-5 text-emerald-400" />
            <h2 className="text-base font-mono font-bold text-white uppercase tracking-wide">
              Band 3 · 3-Horizon Unconstrained IBKR Allocation Matrix
            </h2>
          </div>
          <div className="flex items-center gap-3 text-xs font-mono">
            <span className="hidden sm:inline text-slate-400">
              Includes <MetricTip term="CHANDELIER STOP">Chandelier Stop</MetricTip> &amp;{" "}
              <MetricTip term="CAPITAL CYCLE 3.0">Capital Cycle 3.0</MetricTip>
            </span>
            <button
              type="button"
              onClick={() => toggleBand("band_3")}
              className="px-2.5 py-1 rounded-lg bg-slate-900 hover:bg-slate-800 border border-slate-700 text-cyan-300 font-bold cursor-pointer"
            >
              {expandedBands.band_3 ? "Collapse" : "Inspect Detailed Tables →"}
            </button>
          </div>
        </div>

        {!expandedBands.band_3 ? (
          <div className="text-xs font-mono text-slate-300 flex flex-wrap items-center justify-between gap-2">
            <span>
              {(band3?.horizons || []).map((hz: any) => `${hz.window}: ${hz.posture_badge}`).join("  •  ") ||
                "3-Horizon IBKR Matrix ready — click to expand."}
            </span>
          </div>
        ) : (
        <>
        <p className="text-xs text-slate-300 leading-relaxed">
          {band3?.plain_english_summary}
        </p>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          {(band3?.horizons || []).map((hz: any) => {
            const st = toneStyles(hz.tone);
            return (
              <div key={hz.horizon_id} className="rounded-xl bg-slate-950/75 border border-slate-800 p-4 flex flex-col justify-between space-y-3">
                <div className="space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <div>
                      <div className="text-xs font-mono font-bold text-white">{hz.horizon_label}</div>
                      <div className="text-[11px] font-mono text-slate-400">{hz.window}</div>
                    </div>
                    <span className={`px-2 py-0.5 rounded border text-[10px] font-mono font-bold ${st.pill}`}>
                      {hz.posture_badge}
                    </span>
                  </div>

                  <p className="text-xs text-slate-300 leading-relaxed">{hz.active_posture}</p>

                  <div className="flex flex-wrap gap-1.5 pt-1">
                    {(hz.ibkr_instruments || []).map((inst: string) => (
                      <span key={inst} className="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-[10px] font-mono text-cyan-200">
                        {inst}
                      </span>
                    ))}
                  </div>
                </div>

                <div className="space-y-2 pt-2 border-t border-slate-800 text-[11px] font-mono">
                  <div>
                    <span className="text-slate-400">Structure: </span>
                    <span className="text-slate-200">{hz.preferred_structure}</span>
                  </div>
                  <div className="text-rose-300/90">
                    <span className="text-slate-400">Kill-Switch: </span>
                    <span>{hz.kill_switch}</span>
                  </div>
                  <Link href={hz.deep_link || "/trade-ideas-2"} className="inline-flex items-center gap-1 text-cyan-400 hover:text-cyan-300 font-bold">
                    <span>Inspect Horizon Engine</span>
                    <ChevronRight className="h-3.5 w-3.5" />
                  </Link>
                </div>
              </div>
            );
          })}
        </div>
        </>
        )}
      </section>

      {/* BAND 4: 6-12M CROSS-ASSET CAPITAL FLOW RADAR & "WHO IS LYING?" STRIP */}
      <section className="rounded-2xl bg-[#0c121e] border border-slate-800 p-5 space-y-4 shadow-xl">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
          <div className="flex items-center gap-2">
            <TrendingUp className="h-5 w-5 text-cyan-400" />
            <h2 className="text-base font-mono font-bold text-white uppercase tracking-wide">
              Band 4 · 6–12M Cross-Asset Capital Flow Radar &amp; &ldquo;Who Is Lying?&rdquo; Strip
            </h2>
          </div>
          <div className="flex items-center gap-3 text-xs font-mono">
            <Link href="/cross-asset-alpha" className="text-cyan-400 hover:text-cyan-300 inline-flex items-center gap-1">
              <span>Open Cross-Asset Gap Radar</span>
              <ChevronRight className="h-3.5 w-3.5" />
            </Link>
            <button
              type="button"
              onClick={() => toggleBand("band_4")}
              className="px-2.5 py-1 rounded-lg bg-slate-900 hover:bg-slate-800 border border-slate-700 text-cyan-300 font-bold cursor-pointer"
            >
              {expandedBands.band_4 ? "Collapse" : "Inspect Detailed Tables →"}
            </button>
          </div>
        </div>

        {!expandedBands.band_4 ? (
          <div className="text-xs font-mono text-slate-300">
            Rotation: <strong className="text-cyan-300">{String(band4?.institutional_rotation?.rotation_regime || "N/A").replace(/_/g, " ")}</strong>
            {"  •  "}Macro Waterfall Top:{" "}
            <strong className="text-emerald-300">
              {(band4?.macro_waterfall?.ranked_assets || [])
                .filter((a: any) => a.preference === "OVERWEIGHT")
                .map((a: any) => a.asset_class)
                .join(", ") || "N/A"}
            </strong>
            {"  •  "}Actionable PCA Gaps: <strong>{(band4?.top_fair_value_gaps || []).length}</strong>
          </div>
        ) : (
        <>
        <p className="text-xs text-slate-300 leading-relaxed">{band4?.plain_english_summary}</p>

        {/* Macro Waterfall Preference Bar */}
        <div className="space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-mono">
            <span className="text-slate-300 font-bold uppercase">
              Macro Waterfall (Credit Impulse × <MetricTip term="DFII10">DFII10</MetricTip> 60D Δ{" "}
              {band4?.macro_waterfall?.dfii10_chg_60d_bps !== null && band4?.macro_waterfall?.dfii10_chg_60d_bps !== undefined
                ? fmtSigned(band4.macro_waterfall.dfii10_chg_60d_bps, " bps", 0)
                : "N/A"}
              )
            </span>
            <span className="text-slate-400">Real 10Y TIPS: {band4?.macro_waterfall?.real_10y_yield_pct ?? "N/A"}%</span>
          </div>

          {band4?.macro_waterfall?.status === "DATA_UNAVAILABLE" ? (
            <div className="p-3 rounded-xl bg-amber-950/30 border border-amber-500/40 text-xs font-mono text-amber-200">
              DATA_UNAVAILABLE: Missing Credit Impulse and DFII10 real yield series.
            </div>
          ) : (
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-2.5">
              {(band4?.macro_waterfall?.ranked_assets || []).map((item: any) => {
                const st = toneStyles(
                  item.preference === "OVERWEIGHT" ? "EMERALD" : item.preference === "UNDERWEIGHT" ? "ROSE" : "CYAN"
                );
                return (
                  <div key={item.asset_class} className="p-3 rounded-xl bg-slate-950/70 border border-slate-800 space-y-1.5 font-mono">
                    <div className="flex items-center justify-between gap-1">
                      <span className="text-xs font-bold text-white">#{item.rank} {item.asset_class}</span>
                      <span className={`px-1.5 py-0.5 rounded border text-[9px] font-bold ${st.pill}`}>
                        {item.preference}
                      </span>
                    </div>
                    <div className="text-[11px] text-cyan-300">{item.proxy_etfs}</div>
                    <p className="text-[11px] font-sans text-slate-400 leading-snug">{item.rationale}</p>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 pt-1">
          {/* "Who Is Lying?" PCA Strip + Fair-Value Gaps */}
          <div className="lg:col-span-7 rounded-xl bg-slate-950/70 border border-slate-800 p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="text-xs font-mono font-bold text-amber-300">
                &ldquo;Who Is Lying?&rdquo; <MetricTip term="PCA GAP">PCA Gap</MetricTip> Diagnostics
              </div>
              {band4?.who_is_lying?.lying_asset_class && (
                <span className="px-2 py-0.5 rounded bg-amber-500/15 border border-amber-500/50 text-amber-200 text-[11px] font-mono font-bold">
                  Outlier: {band4.who_is_lying.lying_asset_class} ({band4.who_is_lying.max_deviation_sigma ?? "--"}σ)
                </span>
              )}
            </div>

            {band4?.who_is_lying?.diagnosis_headline && (
              <p className="text-xs text-slate-300">{band4.who_is_lying.diagnosis_headline}</p>
            )}

            {(band4?.top_fair_value_gaps || []).length === 0 ? (
              <div className="text-xs font-mono text-slate-400">
                {band4?.who_is_lying?.status === "CACHE_EMPTY"
                  ? "CACHE_EMPTY: Cross-Asset Alpha cache not built yet."
                  : "No assets currently deviate >= 1.5σ from cross-asset PCA fair value."}
              </div>
            ) : (
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 font-mono text-xs">
                {(band4.top_fair_value_gaps || []).slice(0, 6).map((g: any) => {
                  const isLong = g.gap_z_score < 0;
                  return (
                    <div key={g.ticker} className="p-2.5 rounded-lg bg-slate-900/80 border border-slate-800 flex items-center justify-between gap-2">
                      <div>
                        <div className="font-bold text-white">${g.ticker}</div>
                        <div className="text-[10px] text-slate-400">
                          Spot ${g.actual_price} vs FV ${g.fair_value_price} (<MetricTip term="R-SQUARED">R²</MetricTip> {g.r_squared})
                        </div>
                      </div>
                      <div className="text-right">
                        <div className={`font-bold ${isLong ? "text-emerald-300" : "text-rose-300"}`}>
                          {fmtSigned(g.gap_z_score, "σ", 2)}
                        </div>
                        <div className="text-[10px] text-slate-400">{fmtSigned(g.gap_pct, "%", 1)}</div>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* CTA Trend x Carry Flows */}
          <div className="lg:col-span-5 rounded-xl bg-slate-950/70 border border-slate-800 p-4 space-y-3">
            <div className="text-xs font-mono font-bold text-cyan-300">
              Top Systematic <MetricTip term="CTA CARRY">CTA Trend × Carry</MetricTip> Flows (|Trend| &ge; 0.35)
            </div>
            {(band4?.cta_flows || []).length === 0 ? (
              <div className="text-xs font-mono text-slate-400">
                {band4?.cta_status === "CACHE_EMPTY"
                  ? "CACHE_EMPTY: CTA Trend+Carry cache not populated yet."
                  : "No CTA futures trends exceed 0.35 threshold."}
              </div>
            ) : (
              <div className="space-y-2 font-mono text-xs">
                {(band4.cta_flows || []).map((f: any) => (
                  <div key={f.symbol} className="p-2.5 rounded-lg bg-slate-900/80 border border-slate-800 flex items-center justify-between gap-2">
                    <div className="min-w-0">
                      <div className="font-bold text-white truncate">
                        ${f.symbol} <span className="text-slate-400 font-normal">({f.etf_proxy})</span>
                      </div>
                      <div className="text-[10px] text-slate-400 truncate">
                        {f.name} · {String(f.cta_signal || "").replace(/_/g, " ")}
                      </div>
                    </div>
                    <div className="text-right shrink-0">
                      <div className={`font-bold ${f.is_short ? "text-rose-300" : "text-emerald-300"}`}>
                        Trend {fmtSigned(f.trend_score, "", 2)}
                      </div>
                      <div className="text-[10px] text-slate-400">
                        Carry:{" "}
                        {f.carry_ann_pct !== null && f.carry_ann_pct !== undefined
                          ? fmtSigned(f.carry_ann_pct, "% ann", 2)
                          : f.carry_status || "UNAVAILABLE"}
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>

        {/* PHASE 5B: 4-STATE INSTITUTIONAL ROTATION STRIP */}
        {(() => {
          const rot = band4?.institutional_rotation;
          if (!rot || rot.status !== "ok") {
            return (
              <div className="rounded-xl bg-slate-950/70 border border-slate-800 p-4 text-xs font-mono text-amber-200">
                DATA_UNAVAILABLE: Institutional ETF Rotation Strip has not been hydrated yet. Run Global Refresh.
              </div>
            );
          }
          const regName = String(rot.rotation_regime || "TRANSITION_MIXED");
          const regTone =
            regName === "PASSIVE_GROWTH_GRIND"
              ? "EMERALD"
              : regName === "CYCLICAL_BROADENING"
                ? "CYAN"
                : regName === "FORCED_SAFETY_STAMPEDE"
                  ? "ROSE"
                  : regName === "POST_FLUSH_SNAPBACK"
                    ? "AMBER"
                    : "CYAN";
          const st = toneStyles(regTone);
          const sz = rot.sleeve_flow_z_5d || {};
          const barPct = (z: any) => {
            if (z == null || Number.isNaN(Number(z))) return 50;
            return Math.max(4, Math.min(96, 50 + Number(z) * 16));
          };
          const top3 = rot.top_3_pfe_beneficiaries || [];
          return (
            <div className="rounded-xl bg-slate-950/80 border border-cyan-500/30 p-4 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2 font-mono text-xs">
                  <span className="text-cyan-300 font-bold uppercase">4-State Institutional Rotation</span>
                  <span className={`px-2 py-0.5 rounded border text-[10px] font-bold ${st.pill}`}>
                    {regName.replace(/_/g, " ")} {rot.mode_code ? `(${rot.mode_code})` : ""}
                  </span>
                  {rot.flow_mode === "BOOTSTRAP_PRICE_PROXY" && (
                    <span className="px-1.5 py-0.5 rounded bg-amber-950/60 border border-amber-500/40 text-amber-200 text-[10px]">
                      BOOTSTRAP PROXY
                    </span>
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-2 font-mono text-[11px]">
                  <span className="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-slate-200">
                    <MetricTip term="EOD REBALANCE">Lev EOD Rebal</MetricTip>:{" "}
                    <strong className={Number(rot.leveraged_eod_rebalance_bn || 0) >= 0 ? "text-emerald-300" : "text-rose-300"}>
                      {rot.leveraged_eod_rebalance_bn != null ? `${Number(rot.leveraged_eod_rebalance_bn) >= 0 ? "+" : ""}$${Number(rot.leveraged_eod_rebalance_bn).toFixed(2)}B` : "N/A"}
                    </strong>
                  </span>
                  <span className="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-slate-200">
                    <MetricTip term="BEAR/BULL FLOW">Bear/Bull Ratio</MetricTip>:{" "}
                    <strong className="text-cyan-300">
                      {rot.bear_bull_flow_ratio != null ? `${Number(rot.bear_bull_flow_ratio).toFixed(2)}x` : "N/A"}
                    </strong>
                  </span>
                  <Link href="/capital-flows" className="text-cyan-400 hover:text-cyan-300 inline-flex items-center gap-0.5 font-semibold">
                    <span>Open Full Capital Flows Workstation &rarr;</span>
                  </Link>
                </div>
              </div>

              {rot.plain_english_summary && (
                <p className="text-xs text-slate-300 leading-relaxed">{rot.plain_english_summary}</p>
              )}

              <div className="grid grid-cols-1 lg:grid-cols-12 gap-3 font-mono text-xs">
                <div className="lg:col-span-6 space-y-2">
                  {[
                    { label: "Growth", val: sz.growth, color: "bg-emerald-400" },
                    { label: "Cyclical", val: sz.cyclical, color: "bg-cyan-400" },
                    { label: "Safety", val: sz.safety, color: "bg-amber-400" },
                  ].map((s) => (
                    <div key={s.label} className="space-y-1">
                      <div className="flex justify-between text-[11px]">
                        <span className="text-slate-300">{s.label} 5D Flow Z</span>
                        <span className={Number(s.val || 0) >= 0 ? "text-emerald-300 font-bold" : "text-rose-300 font-bold"}>
                          {s.val != null ? `${Number(s.val) >= 0 ? "+" : ""}${Number(s.val).toFixed(2)}σ` : "N/A"}
                        </span>
                      </div>
                      <div className="h-2 rounded-full bg-slate-900 border border-slate-800 relative overflow-hidden">
                        <div className="absolute left-1/2 top-0 bottom-0 w-px bg-slate-600" />
                        <div
                          className={`h-full rounded-full ${s.color}`}
                          style={{ width: `${barPct(s.val)}%`, opacity: s.val == null ? 0.2 : 0.85 }}
                        />
                      </div>
                    </div>
                  ))}
                </div>

                <div className="lg:col-span-6 space-y-1.5">
                  <div className="text-[11px] font-bold text-slate-300 uppercase">
                    Top 3 ETF &rarr; Stock Beneficiaries (<MetricTip term="PFE">PFE</MetricTip>)
                  </div>
                  {top3.length === 0 ? (
                    <div className="text-[11px] text-slate-400">Open Capital Flows &amp; Super-Nodes tab after pairing warm-up.</div>
                  ) : (
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                      {top3.map((b: any) => (
                        <Link
                          key={b.ticker}
                          href={`/stock-xray?ticker=${b.ticker}`}
                          className="p-2 rounded-lg bg-slate-900/90 border border-slate-800 hover:border-cyan-500/60 transition space-y-0.5"
                        >
                          <div className="flex items-center justify-between">
                            <span className="font-bold text-white">${b.ticker}</span>
                            <span className="text-[10px] text-cyan-300">{b.eisman_bucket || "—"}</span>
                          </div>
                          <div className="text-[10px] text-emerald-300">
                            PFE: {b.pfe_5d_pct_adv != null ? `${Number(b.pfe_5d_pct_adv).toFixed(2)}%` : "N/A"}
                          </div>
                          <div className="text-[10px] text-slate-400">
                            Score: {b.pairing_score ?? "—"} {b.top_etf ? `• ${b.top_etf}` : ""}
                          </div>
                        </Link>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            </div>
          );
        })()}

        {/* STEP 1 HARVEST: PHYSICAL COMMODITY CARRY MINI-ROW */}
        {(() => {
          const cc = band4?.commodity_carry_highlight;
          if (!cc || cc.status !== "OK") return null;
          const back = Array.isArray(cc.top_backwardation) ? cc.top_backwardation.slice(0, 2) : [];
          const cont = Array.isArray(cc.top_contango) ? cc.top_contango.slice(0, 2) : [];
          const cg = cc.copper_gold_barometer || {};
          return (
            <div className="pt-3 border-t border-slate-800/80 flex flex-wrap items-center justify-between gap-2 text-xs font-mono">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-bold text-slate-300 uppercase">
                  <MetricTip term="PHYSICAL CARRY">Physical Carry</MetricTip>:
                </span>
                {back.length > 0 && (
                  <span className="px-2 py-0.5 rounded bg-emerald-950/60 border border-emerald-500/50 text-emerald-300">
                    BACKWARDATION: {back.map((b: any) => `${b.symbol} (${b.rate_adjusted_carry_pct != null ? `${b.rate_adjusted_carry_pct >= 0 ? "+" : ""}${b.rate_adjusted_carry_pct}%` : "N/A"})`).join(", ")}
                  </span>
                )}
                {cont.length > 0 && (
                  <span className="px-2 py-0.5 rounded bg-rose-950/60 border border-rose-500/50 text-rose-300">
                    CONTANGO: {cont.map((c: any) => `${c.symbol} (${c.roll_yield_ann_pct != null ? `${c.roll_yield_ann_pct}%` : "N/A"})`).join(", ")}
                  </span>
                )}
                {cg.ratio != null && (
                  <span className="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-slate-200">
                    Cu/Au: <strong>{cg.ratio}</strong> ({cg.signal || "—"})
                  </span>
                )}
              </div>
              <Link href="/commodities-alternatives" className="text-cyan-400 hover:text-cyan-300 font-bold shrink-0">
                Commodities &amp; Alts &rarr;
              </Link>
            </div>
          );
        })()}
        </>
        )}
      </section>

      {/* BAND 5: GLOBAL COUNTRIES 12-MONTH ALLOCATION (TOP 5 LONGS / BOTTOM 5 SHORTS ONLY) */}
      <section className="rounded-2xl bg-[#0c121e] border border-slate-800 p-5 space-y-4 shadow-xl">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
          <div className="flex items-center gap-2">
            <Globe className="h-5 w-5 text-emerald-400" />
            <h2 className="text-base font-mono font-bold text-white uppercase tracking-wide">
              Band 5 · Global Countries 12-Month Allocation (Top 5 Longs &amp; Bottom 5 Shorts)
            </h2>
          </div>
          <div className="flex items-center gap-3 text-xs font-mono">
            <Link href="/global-grid" className="text-cyan-400 hover:text-cyan-300 inline-flex items-center gap-1">
              <span>Full Global GRID ({band5?.universe_scored_count ?? 0} scored)</span>
              <ChevronRight className="h-3.5 w-3.5" />
            </Link>
            <button
              type="button"
              onClick={() => toggleBand("band_5")}
              className="px-2.5 py-1 rounded-lg bg-slate-900 hover:bg-slate-800 border border-slate-700 text-cyan-300 font-bold cursor-pointer"
            >
              {expandedBands.band_5 ? "Collapse" : "Inspect Detailed Tables →"}
            </button>
          </div>
        </div>

        {!expandedBands.band_5 ? (
          <div className="text-xs font-mono text-slate-300">
            Top Longs:{" "}
            <strong className="text-emerald-300">
              {(band5?.top_5_longs || []).slice(0, 3).map((r: any) => `$${r.ticker}`).join(", ") || "N/A"}
            </strong>
            {"  •  "}Bottom Shorts:{" "}
            <strong className="text-rose-300">
              {(band5?.bottom_5_shorts || []).slice(0, 3).map((r: any) => `$${r.ticker}`).join(", ") || "N/A"}
            </strong>
            {" "}— Click to expand full 4-factor rankings.
          </div>
        ) : (
        <>
        <p className="text-xs text-slate-300 leading-relaxed">
          {band5?.plain_english_summary}
        </p>

        {band5?.status === "CACHE_EMPTY" ? (
          <div className="p-4 rounded-xl bg-amber-950/30 border border-amber-500/40 text-xs font-mono text-amber-200">
            CACHE_EMPTY: {band5.message}
          </div>
        ) : (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {/* Top 5 Longs */}
            <div className="rounded-xl bg-emerald-950/15 border border-emerald-500/35 p-4 space-y-2.5">
              <div className="flex items-center justify-between text-xs font-mono">
                <span className="font-bold text-emerald-300 inline-flex items-center gap-1.5">
                  <ArrowUpRight className="h-4 w-4" />
                  <span>TOP 5 COUNTRY LONGS</span>
                </span>
                <span className="text-slate-400">vs {band5?.benchmark_used || "VT"}</span>
              </div>
              <div className="space-y-2 font-mono text-xs">
                {(band5?.top_5_longs || []).map((row: any) => (
                  <div key={row.ticker} className="p-2.5 rounded-lg bg-slate-950/75 border border-slate-800 flex items-center justify-between gap-2">
                    <div>
                      <div className="font-bold text-white">
                        #{row.rank} ${row.ticker} <span className="text-slate-400 font-normal">· {row.country}</span>
                      </div>
                      <div className="text-[10px] text-slate-400">
                        6M vs VT: <span className="text-emerald-300">{fmtSigned(row.excess_6m_pct, "%", 1)}</span> · 12M:{" "}
                        <span className="text-emerald-300">{fmtSigned(row.excess_12m_pct, "%", 1)}</span> · <MetricTip term="RSI">RSI</MetricTip> {row.rsi_14 ?? "--"}
                      </div>
                    </div>
                    <div className="text-right shrink-0">
                      <div className="px-2 py-0.5 rounded bg-emerald-500/15 border border-emerald-500/40 text-emerald-300 font-bold">
                        {row.composite_score}/100
                      </div>
                      <div className="text-[10px] text-slate-400 mt-0.5">{row.oecd_phase || row.quad || "LIVE"}</div>
                    </div>
                  </div>
                ))}
              </div>
            </div>

            {/* Bottom 5 Shorts with IBKR Borrow Fee Check */}
            <div className="rounded-xl bg-rose-950/15 border border-rose-500/35 p-4 space-y-2.5">
              <div className="flex items-center justify-between text-xs font-mono">
                <span className="font-bold text-rose-300 inline-flex items-center gap-1.5">
                  <ArrowDownRight className="h-4 w-4" />
                  <span>BOTTOM 5 COUNTRY SHORTS</span>
                </span>
                <span className="text-slate-400">
                  <MetricTip term="IBKR BORROW">IBKR Borrow Gate</MetricTip> (&ge;10% Block)
                </span>
              </div>
              <div className="space-y-2 font-mono text-xs">
                {(band5?.bottom_5_shorts || []).map((row: any) => (
                  <div key={row.ticker} className="p-2.5 rounded-lg bg-slate-950/75 border border-slate-800 flex items-center justify-between gap-2">
                    <div>
                      <div className="flex flex-wrap items-center gap-1.5 font-bold text-white">
                        <span>
                          #{row.rank} ${row.ticker} <span className="text-slate-400 font-normal">· {row.country}</span>
                        </span>
                        {row.short_blocked_high_borrow && (
                          <span className="px-1.5 py-0.5 rounded bg-rose-600/30 border border-rose-400 text-rose-200 text-[9px] font-bold">
                            HIGH BORROW BLOCK
                          </span>
                        )}
                      </div>
                      <div className="text-[10px] text-slate-400">
                        12M vs VT: <span className="text-rose-300">{fmtSigned(row.excess_12m_pct, "%", 1)}</span> · Borrow:{" "}
                        <span className={row.short_blocked_high_borrow ? "text-rose-300 font-bold" : "text-slate-200"}>
                          {row.fee_rate_pct !== null && row.fee_rate_pct !== undefined ? `${row.fee_rate_pct}%` : "N/A"}
                        </span>{" "}
                        · Avail: {row.available_shares !== null && row.available_shares !== undefined ? row.available_shares.toLocaleString() : "N/A"}
                      </div>
                    </div>
                    <div className="text-right shrink-0">
                      <div className="px-2 py-0.5 rounded bg-rose-500/15 border border-rose-500/40 text-rose-300 font-bold">
                        {row.composite_score}/100
                      </div>
                      <div className="text-[10px] text-slate-400 mt-0.5">{row.borrow_status}</div>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}
        </>
        )}
      </section>

      {/* BAND 6: TOP 5 ASYMMETRIC OPPORTUNITIES + ACTIONABLE VERDICT & NEXT TRADE ADVISOR */}
      <section className="rounded-2xl bg-[#0c121e] border border-slate-800 p-5 space-y-4 shadow-xl">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
          <div className="flex items-center gap-2">
            <Target className="h-5 w-5 text-cyan-400" />
            <h2 className="text-base font-mono font-bold text-white uppercase tracking-wide">
              Band 6 · Top 5 Asymmetric Opportunities Right Now &amp; Next Trade Advisor
            </h2>
          </div>
          <div className="flex items-center gap-3 text-xs font-mono">
            <Link href="/trade-ideas-2" className="text-cyan-400 hover:text-cyan-300 inline-flex items-center gap-1">
              <span>Open Full Trade Ideas 2.0</span>
              <ChevronRight className="h-3.5 w-3.5" />
            </Link>
            <button
              type="button"
              onClick={() => toggleBand("band_6_table")}
              className="px-2.5 py-1 rounded-lg bg-slate-900 hover:bg-slate-800 border border-slate-700 text-cyan-300 font-bold cursor-pointer"
            >
              {expandedBands.band_6_table ? "Hide Table" : "Inspect Detailed Tables →"}
            </button>
          </div>
        </div>

        {!expandedBands.band_6_table ? (
          <div className="text-xs font-mono text-slate-300">
            Top Picks:{" "}
            <strong className="text-cyan-300">
              {(band6?.opportunities || []).slice(0, 5).map((op: any) => `$${op.ticker} (${op.direction})`).join(" • ") || "None cached"}
            </strong>
          </div>
        ) : (
        <>
        <p className="text-xs text-slate-300 leading-relaxed">{band6?.plain_english_summary}</p>

        {band6?.status === "CACHE_EMPTY" ? (
          <div className="p-4 rounded-xl bg-amber-950/30 border border-amber-500/40 text-xs font-mono text-amber-200">
            CACHE_EMPTY: {band6.actionable_verdict}
          </div>
        ) : (
          <div className="overflow-x-auto rounded-xl border border-slate-800">
            <table className="w-full text-left font-mono text-xs">
              <thead className="bg-slate-950/90 text-slate-400 text-[10px] uppercase border-b border-slate-800">
                <tr>
                  <th className="px-3 py-2.5">Rank / Ticker</th>
                  <th className="px-3 py-2.5">Engine Sleeve</th>
                  <th className="px-3 py-2.5">Direction</th>
                  <th className="px-3 py-2.5">Conviction</th>
                  <th className="px-3 py-2.5">IBKR Execution Structure</th>
                  <th className="px-3 py-2.5">
                    <MetricTip term="IBKR BORROW">IBKR Borrow</MetricTip>
                  </th>
                  <th className="px-3 py-2.5 text-right">Inspect</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/80 bg-slate-950/40">
                {(band6?.opportunities || []).map((op: any) => (
                  <tr key={`${op.ticker}-${op.engine_source}`} className="hover:bg-slate-900/50 transition">
                    <td className="px-3 py-2.5">
                      <div className="font-bold text-white">#{op.rank} ${op.ticker}</div>
                      <div className="text-[10px] text-slate-400 truncate max-w-[180px]">{op.name}</div>
                    </td>
                    <td className="px-3 py-2.5 text-cyan-300">{op.engine_source}</td>
                    <td className="px-3 py-2.5">
                      <span
                        className={`px-2 py-0.5 rounded border text-[10px] font-bold ${
                          op.direction === "SHORT"
                            ? "bg-rose-500/15 border-rose-500/50 text-rose-300"
                            : "bg-emerald-500/15 border-emerald-500/50 text-emerald-300"
                        }`}
                      >
                        {op.direction}
                      </span>
                    </td>
                    <td className="px-3 py-2.5 font-bold text-white">{op.conviction_score}/100</td>
                    <td className="px-3 py-2.5 text-slate-200 max-w-[260px]">{op.ibkr_structure}</td>
                    <td className="px-3 py-2.5 text-slate-300">
                      {op.ibkr_borrow_fee_pct !== null && op.ibkr_borrow_fee_pct !== undefined
                        ? `${op.ibkr_borrow_fee_pct}%`
                        : "N/A"}
                    </td>
                    <td className="px-3 py-2.5 text-right">
                      <Link
                        href={op.deep_link || "/trade-ideas-2"}
                        className="inline-flex items-center gap-1 px-2 py-1 rounded bg-slate-900 border border-slate-700 hover:border-cyan-400 text-cyan-300 text-[10px] font-bold"
                      >
                        <span>Open</span>
                        <ChevronRight className="h-3 w-3" />
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        </>
        )}

        {/* Actionable Verdict + Where & What to Look Next (Always Visible) */}
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 pt-1">
          <div className="rounded-xl bg-slate-950/80 border border-cyan-500/35 p-4 space-y-2">
            <div className="flex items-center gap-2 text-xs font-mono font-bold text-cyan-300 uppercase">
              <ShieldCheck className="h-4 w-4" />
              <span>Actionable Verdict (Posture &amp; Range of Outcomes)</span>
            </div>
            <p className="text-xs text-slate-200 leading-relaxed">{band6?.actionable_verdict}</p>
          </div>

          <div className="rounded-xl bg-slate-950/80 border border-emerald-500/35 p-4 space-y-2">
            <div className="flex items-center gap-2 text-xs font-mono font-bold text-emerald-300 uppercase">
              <Sparkles className="h-4 w-4" />
              <span>Where &amp; What to Look Next (Next Trade Advisor)</span>
            </div>
            <ul className="space-y-1.5 text-xs text-slate-200 leading-relaxed list-disc pl-4">
              {(band6?.next_trade_advisor || []).map((line: string, i: number) => (
                <li key={i}>{line}</li>
              ))}
            </ul>
          </div>
        </div>
      </section>

      {/* ECONOMY HISTORICAL DATA RESYNC (BOTTOM CENTERED MAINTENANCE CONTROL) */}
      <div className="pt-2 pb-2 flex flex-col items-center justify-center text-center">
        <div className="w-full max-w-2xl p-6 rounded-2xl bg-[#0c121e] border border-amber-500/30 shadow-xl flex flex-col items-center text-center space-y-4">
          <div className="flex items-center justify-center gap-2 text-amber-300 font-mono text-xs uppercase tracking-wider font-bold">
            <Database className="h-4 w-4 text-amber-400" />
            <span>Economy Historical Database Maintenance</span>
          </div>

          {!showEconomyConfirm ? (
            <button
              type="button"
              onClick={() => setShowEconomyConfirm(true)}
              disabled={economyResyncState.status === "RUNNING"}
              className="inline-flex items-center justify-center gap-2.5 px-6 py-3 rounded-xl font-mono text-sm font-bold bg-amber-500/15 hover:bg-amber-500/25 text-amber-200 border border-amber-500/50 hover:border-amber-400 transition disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer shadow-lg shadow-amber-950/30"
            >
              {economyResyncState.status === "RUNNING" ? (
                <>
                  <RefreshCw className="h-4 w-4 animate-spin text-amber-300" />
                  <span>Resyncing Economy History ({economyResyncState.progress_pct ?? 0}%)...</span>
                </>
              ) : (
                <>
                  <Database className="h-4 w-4 text-amber-300" />
                  <span>Resync Economy Historical Data</span>
                </>
              )}
            </button>
          ) : (
            <div className="flex flex-col sm:flex-row items-center justify-center gap-3">
              <button
                type="button"
                onClick={handleTriggerEconomyResync}
                className="inline-flex items-center justify-center gap-2 px-5 py-2.5 rounded-xl font-mono text-xs font-bold bg-rose-600/80 hover:bg-rose-500 text-white border border-rose-400 transition cursor-pointer"
              >
                <AlertTriangle className="h-3.5 w-3.5" />
                <span>Confirm Full Economy Resync</span>
              </button>
              <button
                type="button"
                onClick={() => setShowEconomyConfirm(false)}
                className="inline-flex items-center justify-center px-4 py-2.5 rounded-xl font-mono text-xs font-semibold bg-slate-800 hover:bg-slate-700 text-slate-300 border border-slate-700 transition cursor-pointer"
              >
                Cancel
              </button>
            </div>
          )}

          <div className="flex items-start justify-center gap-2 text-xs font-mono text-amber-200/90 bg-amber-950/30 border border-amber-800/40 rounded-xl px-4 py-3 max-w-xl leading-relaxed">
            <AlertTriangle className="h-4 w-4 text-amber-400 shrink-0 mt-0.5" />
            <span>
              <strong>Data Usage Warning:</strong> Clicking this button forces a full resync of all Economy-related historical data (FRED, Treasury, OECD, BIS, Labor/PMI, VP Capital Cycle, Global GRID, Buybacks GDP/Benchmarks, EIA/CFTC &mdash; excluding Options Replay) and writes updated revisions to the database. This operation{" "}
              <strong className="text-amber-300">will consume a large amount of data transfer and will impact your back-end plan allowance</strong>.
            </span>
          </div>

          {economyResyncState.status === "RUNNING" && (
            <div className="w-full max-w-lg space-y-2 pt-1">
              <div className="w-full bg-slate-900 rounded-full h-2 overflow-hidden border border-slate-800">
                <div
                  className="bg-amber-400 h-full transition-all duration-300"
                  style={{ width: `${Math.min(100, Math.max(4, economyResyncState.progress_pct ?? 5))}%` }}
                />
              </div>
              <p className="text-xs font-mono text-slate-300">
                {economyResyncState.message || "Resyncing Economy historical datasets..."}
              </p>
            </div>
          )}

          {economyResyncState.status === "COMPLETED" && (
            <div className="inline-flex items-center justify-center gap-2 text-xs font-mono text-emerald-300 bg-emerald-950/40 border border-emerald-700/50 rounded-lg px-3.5 py-2">
              <CheckCircle2 className="h-4 w-4 text-emerald-400 shrink-0" />
              <span>{economyResyncState.message || "Economy historical data resync completed (Options Replay excluded)."}</span>
            </div>
          )}

          {economyResyncState.status === "FAILED" && (
            <div className="inline-flex items-center justify-center gap-2 text-xs font-mono text-rose-300 bg-rose-950/40 border border-rose-700/50 rounded-lg px-3.5 py-2">
              <AlertTriangle className="h-4 w-4 text-rose-400 shrink-0" />
              <span>{economyResyncState.error || economyResyncState.message || "Economy historical resync failed."}</span>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
