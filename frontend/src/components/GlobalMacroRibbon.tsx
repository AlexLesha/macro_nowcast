"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { Activity, AlertTriangle, ChevronRight, Compass, ShieldAlert, ShieldCheck } from "lucide-react";
import { MetricTip } from "@/components/FinancialTooltip";
import { getApiUrl } from "@/lib/api";

// Shared client-side singleton cache so mounting across pages triggers ZERO duplicate backend calls
let _cachedSummary: any = null;
let _cachedAtMs = 0;
let _inflightPromise: Promise<any> | null = null;
const _CLIENT_TTL_MS = 60_000;

async function getSharedCommandSummary(forceNetwork = false): Promise<any> {
  const now = Date.now();
  if (!forceNetwork && _cachedSummary && now - _cachedAtMs < _CLIENT_TTL_MS) {
    return _cachedSummary;
  }
  if (!forceNetwork && _inflightPromise) {
    return _inflightPromise;
  }
  const p = fetch(getApiUrl(`/api/v1/command-summary${forceNetwork ? "?force=true" : ""}`), {
    cache: "no-store",
  })
    .then(async (r) => {
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const j = await r.json();
      _cachedSummary = j;
      _cachedAtMs = Date.now();
      return j;
    })
    .finally(() => {
      _inflightPromise = null;
    });
  _inflightPromise = p;
  return p;
}

export const GlobalMacroRibbon: React.FC<{ compact?: boolean }> = ({ compact = false }) => {
  const [data, setData] = useState<any>(_cachedSummary);

  useEffect(() => {
    let alive = true;
    getSharedCommandSummary(false)
      .then((d) => {
        if (alive) setData(d);
      })
      .catch(() => {});

    const onGlobalRefresh = () => {
      _cachedSummary = null;
      _cachedAtMs = 0;
      getSharedCommandSummary(false)
        .then((d) => {
          if (alive) setData(d);
        })
        .catch(() => {});
    };
    window.addEventListener("macro-nowcast-global-refresh", onGlobalRefresh);
    return () => {
      alive = false;
      window.removeEventListener("macro-nowcast-global-refresh", onGlobalRefresh);
    };
  }, []);

  const b1 = data?.band_1_macro_command || {};
  const cb = b1?.clock_a_circuit_breaker || {};
  const traj = b1?.clock_b_regime_trajectory || {};
  const gci = traj?.global_credit_impulse || {};
  const barbell = b1?.ibkr_barbell || {};
  const lead = b1?.leading_pulse || {};
  const radar = b1?.synthetic_leading_radar || {};
  const convStatus = String(radar?.convergence_status || traj?.convergence_status || "").toUpperCase();
  const cassiScore = radar?.cassi_stress_sync?.score;
  const dcfiScore = radar?.dealer_convexity_fragility?.score;

  const cbStatus = String(cb?.status || (data ? "DATA_UNAVAILABLE" : "SYNCING")).toUpperCase();
  const badgeCls =
    cbStatus === "RED"
      ? "bg-rose-500/20 border-rose-500/60 text-rose-300"
      : cbStatus === "AMBER"
        ? "bg-amber-500/20 border-amber-500/60 text-amber-300"
        : cbStatus === "GREEN"
          ? "bg-emerald-500/20 border-emerald-500/60 text-emerald-300"
          : "bg-slate-800 border-slate-700 text-slate-300";

  return (
    <div className="rounded-xl bg-[#0c121e]/95 border border-slate-800 px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-3 text-xs font-mono shadow-lg">
      <div className="flex flex-wrap items-center gap-2.5">
        <Link href="/" className="inline-flex items-center gap-1.5 text-cyan-300 hover:text-cyan-200 font-bold">
          <Compass className="h-3.5 w-3.5" />
          <span>GLOBAL MACRO STATE</span>
        </Link>

        <span className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full border font-bold ${badgeCls}`}>
          {cbStatus === "RED" || cbStatus === "AMBER" ? (
            <ShieldAlert className="h-3 w-3" />
          ) : (
            <ShieldCheck className="h-3 w-3" />
          )}
          <span>CB: {cbStatus}</span>
        </span>

        {!compact && (
          <>
            <span className="px-2 py-0.5 rounded bg-slate-900 border border-slate-800 text-slate-300">
              <MetricTip term="SOFR-IORB">SOFR−IORB</MetricTip>:{" "}
              <strong className="text-white">
                {cb?.sofr_iorb_bps !== null && cb?.sofr_iorb_bps !== undefined
                  ? `${cb.sofr_iorb_bps >= 0 ? "+" : ""}${cb.sofr_iorb_bps}bps`
                  : "N/A"}
              </strong>
            </span>
            <span className="px-2 py-0.5 rounded bg-slate-900 border border-slate-800 text-slate-300">
              <MetricTip term="WRESBAL/GDP">Reserves/GDP</MetricTip>:{" "}
              <strong className="text-white">
                {cb?.reserves_to_gdp_pct !== null && cb?.reserves_to_gdp_pct !== undefined
                  ? `${cb.reserves_to_gdp_pct}%`
                  : "N/A"}
              </strong>
            </span>
            <span className="px-2 py-0.5 rounded bg-slate-900 border border-slate-800 text-slate-300">
              <MetricTip term="VIX9D/VIX">VIX9D/VIX</MetricTip>:{" "}
              <strong className="text-white">
                {cb?.vix9d_vix_ratio !== null && cb?.vix9d_vix_ratio !== undefined ? `${cb.vix9d_vix_ratio}x` : "N/A"}
              </strong>
            </span>
          </>
        )}

        <span className="px-2 py-0.5 rounded bg-slate-900 border border-slate-800 text-slate-200">
          Regime: <strong className="text-cyan-300">{traj?.active_regime_label || "N/A"}</strong> (
          {traj?.hedgeye_quad || "N/A"}) · Credit: <strong>{gci?.global_cycle_bias || "N/A"}</strong>
        </span>

        {lead?.master_leading_composite !== null && lead?.master_leading_composite !== undefined && (
          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-indigo-950/60 border border-indigo-500/40 text-indigo-200">
            <Activity className="h-3 w-3 text-indigo-400" />
            <MetricTip term="LEADING COMPOSITE">Lead Pulse</MetricTip>:{" "}
            <strong>{lead.master_leading_composite}/100</strong>
            {lead?.spy_divergence_warning && (
              <span className="ml-1 inline-flex items-center gap-0.5 text-amber-300 font-bold">
                <AlertTriangle className="h-3 w-3" /> SPY DIV
              </span>
            )}
          </span>
        )}

        {convStatus && convStatus !== "DATA_UNAVAILABLE" && (
          <Link
            href="/capital-flows"
            className={`px-2 py-0.5 rounded border font-bold ${
              convStatus === "DANGEROUS_DIVERGENCE"
                ? "bg-amber-500/20 border-amber-500/60 text-amber-300"
                : convStatus === "FULL_CONFIRMATION"
                  ? "bg-emerald-500/15 border-emerald-500/40 text-emerald-300"
                  : "bg-slate-900 border-slate-700 text-slate-300"
            }`}
          >
            <MetricTip term="PROACTIVE_STRESS_OVERRIDE">Flows</MetricTip>: {convStatus.replace(/_/g, " ")}
          </Link>
        )}

        {!compact && cassiScore !== null && cassiScore !== undefined && (
          <span
            className={`px-2 py-0.5 rounded border ${
              Number(cassiScore) >= 70
                ? "bg-rose-500/20 border-rose-500/60 text-rose-300 font-bold"
                : "bg-slate-900 border-slate-800 text-slate-300"
            }`}
          >
            <MetricTip term="CASSI">CASSI</MetricTip>: <strong className="text-white">{cassiScore}</strong>
          </span>
        )}

        {!compact && dcfiScore !== null && dcfiScore !== undefined && (
          <span
            className={`px-2 py-0.5 rounded border ${
              Number(dcfiScore) >= 75
                ? "bg-amber-500/20 border-amber-500/60 text-amber-300 font-bold"
                : "bg-slate-900 border-slate-800 text-slate-300"
            }`}
          >
            <MetricTip term="DCFI">DCFI</MetricTip>: <strong className="text-white">{dcfiScore}</strong>
          </span>
        )}
      </div>

      <div className="flex items-center gap-2.5">
        <span className="text-[11px] text-slate-300">
          <MetricTip term="KISS-LITE">Barbell</MetricTip>:{" "}
          <strong className="text-emerald-300">{barbell?.kiss_lite_pct ?? "--"}% Core</strong> /{" "}
          <strong className="text-cyan-300">{barbell?.tbill_collateral_pct ?? "--"}% T-Bills</strong> ·{" "}
          <span className={barbell?.short_vol_allowed ? "text-emerald-300" : "text-rose-300 font-bold"}>
            {barbell?.short_vol_allowed ? "Short-Vol OK" : "Short-Vol Halted"}
          </span>
        </span>
        <Link href="/" className="text-cyan-400 hover:text-cyan-300 inline-flex items-center gap-0.5 font-bold">
          <span>Command</span>
          <ChevronRight className="h-3 w-3" />
        </Link>
      </div>
    </div>
  );
};
