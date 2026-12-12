"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { RefreshCw, AlertTriangle, ShieldCheck, Compass, ArrowRight } from "lucide-react";
import { getApiUrl } from "@/lib/api";
import { MetricTip } from "@/components/FinancialTooltip";
import { GlobalMacroRibbon } from "@/components/GlobalMacroRibbon";
import { SectionVerdictAdvisor } from "@/components/SectionVerdictAdvisor";

// ============================================================================
// NULL-SAFE STRING & ARRAY HELPERS (PREVENTS undefined.split() CRASHES)
// ============================================================================
function safeSplit(val: unknown, delimiter: string): string[] {
  if (typeof val !== "string" || !val) return [""];
  return val.split(delimiter);
}

function safeArray<T>(val: unknown, fallback: T[] = []): T[] {
  return Array.isArray(val) ? val : fallback;
}

export default function FortyTwoMacroSubPage() {
  const [data, setData] = useState<any>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [kissMode, setKissMode] = useState<"lite" | "standard">("lite");
  const [selectedBucket, setSelectedBucket] = useState<string>("ALL");
  const [selectedStance, setSelectedStance] = useState<string>("ALL");
  const [gridRegionFilter, setGridRegionFilter] = useState<"ALL" | "G7" | "EM">("ALL");
  const [apiStatus, setApiStatus] = useState<"loading" | "synced" | "cached" | "error">("loading");
  const [isRefreshing, setIsRefreshing] = useState<boolean>(true);

  const fetch42Macro = (force: boolean = false) => {
    setIsRefreshing(true);
    setErrorMsg(null);
    fetch(getApiUrl(`/api/v1/42macro/dashboard${force ? "?force=true" : ""}`), { cache: "no-store" })
      .then(async (r) => {
        const text = await r.text();
        let parsed: any = null;
        try {
          parsed = text ? JSON.parse(text) : null;
        } catch {
          parsed = null;
        }
        if (!r.ok) {
          const detail = parsed?.detail || parsed?.error || text || `HTTP ${r.status}`;
          throw new Error(`HTTP ${r.status}: ${detail}`);
        }
        if (parsed?.status === "error") {
          throw new Error(parsed.detail || parsed.error || "Upstream 42 Macro engine error");
        }
        return parsed;
      })
      .then((json) => {
        if (json && typeof json === "object") {
          setData(json);
          setErrorMsg(null);
          setApiStatus(json._cache_hit ? "cached" : "synced");
        } else {
          throw new Error("Empty JSON payload returned from /api/v1/42macro/dashboard");
        }
      })
      .catch((err: any) => {
        setErrorMsg(err?.message || "Failed to fetch live 42 Macro dashboard");
        setApiStatus("error");
      })
      .finally(() => {
        setIsRefreshing(false);
      });
  };

  useEffect(() => {
    fetch42Macro(false);

    const handleGlobalRefresh = () => {
      fetch42Macro(false);
    };
    window.addEventListener("macro-nowcast-global-refresh", handleGlobalRefresh);
    return () => window.removeEventListener("macro-nowcast-global-refresh", handleGlobalRefresh);
  }, []);

  if (!data) {
    return (
      <div className="min-h-screen bg-[#090D16] text-slate-100 p-4 md:p-6 space-y-6">
        {errorMsg ? (
          <div className="rounded-xl border border-rose-500/60 bg-rose-950/50 p-5 flex flex-wrap items-center justify-between gap-4">
            <div className="space-y-1">
              <div className="flex items-center gap-2 text-rose-300 font-mono text-sm font-bold">
                <AlertTriangle className="h-4 w-4 shrink-0" />
                <span>42 Macro Engine API Error</span>
              </div>
              <p className="text-xs font-mono text-rose-200 break-all">{errorMsg}</p>
            </div>
            <button
              onClick={() => fetch42Macro(true)}
              className="px-4 py-2 rounded-lg border border-rose-400/60 bg-rose-900/60 hover:bg-rose-800/70 text-white font-mono text-xs font-bold transition"
            >
              Retry Live Sync
            </button>
          </div>
        ) : (
          <div className="space-y-4 animate-pulse">
            <div className="h-16 rounded-xl bg-slate-900 border border-slate-800" />
            <div className="h-48 rounded-xl bg-slate-900 border border-slate-800" />
            <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
              <div className="h-80 rounded-xl bg-slate-900 border border-slate-800" />
              <div className="lg:col-span-2 h-80 rounded-xl bg-slate-900 border border-slate-800" />
            </div>
          </div>
        )}
      </div>
    );
  }

  const themes = safeArray<any>(data.active_themes);
  const bullets = safeArray<any>(data.executive_summary?.plain_english_bullets);
  const drmoList = safeArray<any>(data.kiss_and_drmo?.dr_mo_matrix || data.dr_mo_matrix);

  const filteredDrmo = drmoList.filter((item) => {
    const bucketMatch = selectedBucket === "ALL" || item?.category === selectedBucket;
    if (!bucketMatch) return false;
    if (selectedStance === "ALL") return true;
    const tradeStr = String(
      item?.proper_trade || (item as Record<string, unknown>)?.recommendation || ""
    );
    if (selectedStance === "LONG") return tradeStr.startsWith("LONG");
    if (selectedStance === "SHORT") return tradeStr.startsWith("SHORT");
    if (selectedStance === "FLAT") {
      return tradeStr.includes("No Position") || tradeStr === "DATA_UNAVAILABLE";
    }
    return true;
  });

  const buckets = [
    "ALL",
    "US Equity Sectors",
    "US Equity Factors",
    "Global Equities",
    "Fixed Income Sectors",
    "Macro Exposures",
  ];

  const gridEconomies = safeArray<any>(data.grid_economies || data.grids_35_country);
  const filteredGrids = gridEconomies.filter((row) => {
    if (gridRegionFilter === "ALL") return true;
    const c = String(row.country || "").toLowerCase();
    const g7List = ["united states", "japan", "germany", "united kingdom", "france", "canada", "eurozone", "switzerland"];
    if (gridRegionFilter === "G7") return g7List.some((g) => c.includes(g));
    if (gridRegionFilter === "EM") return !g7List.some((g) => c.includes(g));
    return true;
  });

  const kissStandard = data.kiss_and_drmo?.kiss_portfolio || data.kiss_portfolio || {};
  const kissLite = data.kiss_and_drmo?.kiss_lite_portfolio || data.kiss_lite_portfolio || kissStandard;
  const kiss = kissMode === "lite" ? kissLite : kissStandard;

  const matrix = data.global_macro_risk_matrix || {};
  const scouting = data.scouting_monitors || {};
  const fourHorsemen = safeArray<any>(data.four_horsemen);
  const alignment = data.project_alignment || {};
  const comps = scouting.historical_comps || {};

  const roroDays = Number(kiss?.roro_days_in_state ?? matrix?.roro_days_in_state ?? 1);
  const roroConfirmed = Boolean(kiss?.roro_3wk_confirmed ?? matrix?.roro_3wk_confirmed);
  const roroLabel = kiss?.is_risk_on ? "Risk-On" : "Risk-Off";
  const betasLive = kiss?.betas_6m_live || {};
  const assetVamsDetails = kiss?.asset_vams_details || {};
  const overrideMetrics = kiss?.early_override_metrics || {};
  const kissTickers = kissMode === "lite" ? (["VT", "GLDM", "USFR"] as const) : (["VT", "GLDM", "FBTC", "USFR"] as const);
  const activeExp = kiss?.actual_exposures_pct || kiss?.executed_weights_pct || {};

  return (
    <div className="min-h-screen bg-[#090D16] text-slate-100 p-4 md:p-6 space-y-6">
      <GlobalMacroRibbon compact />
      {errorMsg && (
        <div className="rounded-xl border border-rose-500/60 bg-rose-950/50 p-4 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2 text-xs font-mono text-rose-200">
            <AlertTriangle className="h-4 w-4 text-rose-400 shrink-0" />
            <span>Refresh failed (showing last synced snapshot): {errorMsg}</span>
          </div>
          <button
            onClick={() => fetch42Macro(true)}
            className="px-3 py-1 rounded border border-rose-400/60 bg-rose-900/60 text-white text-xs font-mono"
          >
            Retry
          </button>
        </div>
      )}
      {/* 0. PROJECT-GLOBAL MACRO ALIGNMENT & LIQUIDITY RIBBON */}
      <section className="rounded-xl border border-blue-900/40 bg-gradient-to-r from-blue-950/40 via-slate-900 to-indigo-950/40 p-4 shadow-xl">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-3 text-xs font-mono">
            <span className="text-cyan-400 font-bold uppercase tracking-wider">
              Project-Global Alignment:
            </span>
            <span className="px-2.5 py-1 rounded-md bg-blue-500/20 border border-blue-500/40 text-blue-300">
              42 Macro: <strong>{matrix.active_regime_label || "SYNCING..."}</strong>
            </span>
            <span className="px-2.5 py-1 rounded-md bg-emerald-500/20 border border-emerald-500/40 text-emerald-300">
              Hedgeye Quad: <strong>{alignment.hedgeye_us_quad || "SYNCING"}</strong>
            </span>
            <span className="px-2.5 py-1 rounded-md bg-purple-500/20 border border-purple-500/40 text-purple-300">
              Net Liquidity: <strong>{alignment.net_liquidity_usd_bn ? `$${Number(alignment.net_liquidity_usd_bn).toLocaleString()}B` : "Syncing..."}</strong>
            </span>
            <span className="px-2.5 py-1 rounded-md bg-amber-500/20 border border-amber-500/40 text-amber-300">
              Consensus: <strong>{alignment.synthesis_consensus || "Syncing..."}</strong>
            </span>
          </div>

          <div className="flex items-center gap-2 text-xs font-mono">
            <Link
              href="/liquidity-allocation"
              className="px-3 py-1 rounded border border-slate-700 bg-slate-800/80 hover:bg-slate-700 text-slate-200 transition"
            >
              Liquidity Cockpit →
            </Link>
            <Link
              href="/synthesis"
              className="px-3 py-1 rounded border border-slate-700 bg-slate-800/80 hover:bg-slate-700 text-slate-200 transition"
            >
              4-Author Synthesis →
            </Link>
          </div>
        </div>
      </section>

      {/* 1. PLAIN-ENGLISH EXECUTIVE SUMMARY BANNER */}
      <section className="rounded-xl border border-slate-800 bg-[#111827] p-5 shadow-lg">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3 mb-4">
          <div>
            <span className="text-xs font-mono uppercase tracking-wider text-cyan-400">
              42 Macro Institutional Suite • Bayesian Nowcast & Risk Overlays
            </span>
            <h1 className="text-base font-bold text-white mt-0.5">
              Plain-English Executive Summary ({data.as_of_date || new Date().toISOString().split("T")[0]})
            </h1>
          </div>
          <div className="flex items-center gap-2 text-xs font-mono">
            <span
              className={`px-2.5 py-1 rounded-full border ${
                apiStatus === "synced"
                  ? "border-emerald-500/40 bg-emerald-950/40 text-emerald-300"
                  : apiStatus === "cached"
                  ? "border-cyan-500/40 bg-cyan-950/40 text-cyan-300"
                  : "border-amber-500/40 bg-amber-950/40 text-amber-300"
              }`}
            >
              {apiStatus === "loading"
                ? "⟳ Syncing Live..."
                : apiStatus === "synced"
                ? "● Live Sync"
                : apiStatus === "cached"
                ? "⚡ DB Cached (<15ms)"
                : "✗ API Error"}
            </span>
            <span className="px-3 py-1 rounded-full bg-blue-500/20 border border-blue-500/40 text-blue-300 font-semibold">
              REGIME: {matrix.active_regime_label || "DATA_UNAVAILABLE"}
            </span>
            <button
              onClick={() => {
                fetch42Macro(true);
              }}
              disabled={isRefreshing}
              className="flex items-center gap-1.5 px-3 py-1 bg-cyan-950/80 border border-cyan-800 hover:border-cyan-600 text-cyan-300 rounded text-xs font-mono font-medium transition shadow-sm hover:shadow-cyan-950/50 disabled:opacity-50"
              title="Force recalculate 42 Macro Bayesian dashboard live"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${isRefreshing ? "animate-spin text-cyan-400" : ""}`} />
              <span>{isRefreshing ? "Recalculating..." : "Force Refresh"}</span>
            </button>
          </div>
        </div>

        <div className="rounded-lg bg-slate-900/90 border border-slate-800 p-4 mb-4">
          <p className="text-sm font-semibold text-amber-300">
            Key Macro Question: {data.executive_summary?.question}
          </p>
          <p className="text-sm text-slate-200 mt-1 leading-relaxed">
            {data.executive_summary?.short_answer}
          </p>
          <ul className="mt-3 space-y-1.5 text-xs md:text-sm text-slate-300 list-disc list-inside">
            {bullets.map((b, i) => (
              <li key={i}>{String(b ?? "")}</li>
            ))}
          </ul>
        </div>

        {/* Active Themes Strip */}
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs font-mono uppercase text-slate-400 mr-1">Active Themes:</span>
          {themes.map((t, idx) => {
            const isBull = String(t?.bias || "").toLowerCase() === "bullish";
            return (
              <span
                key={idx}
                className={`text-xs font-mono px-2.5 py-1 rounded-md border ${
                  isBull
                    ? "border-emerald-500/30 bg-emerald-950/30 text-emerald-300"
                    : "border-rose-500/30 bg-rose-950/30 text-rose-300"
                }`}
              >
                {t?.name || "Theme"} ({t?.introduced || "2025"})
              </span>
            );
          })}
        </div>
      </section>

      {/* 2. FOUR HORSEMEN OF MARKET RISK (SIGNATURE 42 MACRO SURVEILLANCE SCORECARD) */}
      <section className="rounded-xl border border-slate-800 bg-[#111827] p-5 shadow-lg">
        <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
          <div>
            <h2 className="text-base font-bold text-white">
              The Four Horsemen of Market Risk (Real-Time Structural Surveillance)
            </h2>
            <p className="text-xs text-slate-400">
              42 Macro early-warning signals tracking vol-of-vol, cyclical beta leadership, equity market breadth, and mega-cap concentration.
            </p>
          </div>
          <span className="text-xs font-mono px-2 py-0.5 rounded bg-blue-500/20 text-blue-300 border border-blue-500/30">
            Live Surveillance
          </span>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          {fourHorsemen.map((fh, idx) => {
            const statusUpper = String(fh.status || "CONTAINED").toUpperCase();
            const badgeColor =
              statusUpper === "CONTAINED" || statusUpper === "BULLISH"
                ? "border-emerald-500/30 bg-emerald-950/40 text-emerald-300"
                : statusUpper === "ELEVATED" || statusUpper === "NARROW"
                ? "border-amber-500/30 bg-amber-950/40 text-amber-300"
                : "border-rose-500/30 bg-rose-950/40 text-rose-300";

            return (
              <div
                key={idx}
                className="rounded-lg border border-slate-800 bg-slate-900/70 p-3.5 space-y-2 font-mono text-xs"
              >
                <div className="flex justify-between items-center">
                  <span className="font-semibold text-white">{fh.indicator}</span>
                  <span className={`px-2 py-0.5 rounded border text-xs ${badgeColor}`}>
                    {fh.status}
                  </span>
                </div>
                <div className="flex justify-between items-baseline">
                  <span className="text-base font-bold text-white">{fh.current}</span>
                  <span className="text-xs text-slate-400">Trigger: {fh.threshold}</span>
                </div>
                <div className="text-xs text-slate-300 border-t border-slate-800/80 pt-2 font-sans">
                  {fh.signal}
                </div>
              </div>
            );
          })}
        </div>
      </section>

      {/* 3. TOP-DOWN GLOBAL MACRO RISK MATRIX vs BOTTOM-UP 15-COUNTRY UNIFIED GRIDS */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Left: Global Macro Risk Matrix */}
        <div className="rounded-xl border border-slate-800 bg-[#111827] p-5">
          <div className="flex items-center justify-between mb-3">
            <h2 className="text-base font-bold text-white">
              Top-Down: Global Macro Risk Matrix (42 Markets)
            </h2>
            <span className="text-xs font-mono text-emerald-400">
              Signal Strength: {matrix.strength_of_signal_pct ?? "—"}%
            </span>
          </div>
          <p className="text-xs text-slate-400 mb-4">
            Aggregates daily <MetricTip term="VAMS">VAMS</MetricTip> across 42 global markets.{" "}
            <MetricTip term="RORO">RORO</MetricTip> 3-week false-alarm filter:{" "}
            <strong className={matrix.roro_3wk_confirmed ? "text-emerald-300" : "text-amber-300"}>
              {matrix.roro_state === "RISK_OFF" ? "Risk-Off" : "Risk-On"} &middot; Day {matrix.roro_days_in_state ?? 1} / 15 ({matrix.roro_3wk_confirmed ? "Confirmed" : "Pending 3W Confirm"})
            </strong>{" "}
            &bull; Risk-On Probability:{" "}
            <strong className="text-emerald-400">{matrix.probability_risk_on_pct ?? "—"}%</strong>{" "}
            &bull; <MetricTip term="CACRI">CACRI</MetricTip>:{" "}
            <strong className="text-slate-200">{matrix.cacri_pct ?? "—"}%</strong>
          </p>

          <div className="space-y-3">
            {(["REFLATION", "INFLATION", "GOLDILOCKS", "DEFLATION"] as const).map((reg) => {
              const count = matrix.confirming_sums?.[reg] ?? 0;
              const peak = matrix.t10yr_peaks?.[reg] ?? 37;
              const share = matrix.confirming_shares_pct?.[reg] ?? 0;
              const colorBar =
                reg === "REFLATION"
                  ? "bg-blue-500"
                  : reg === "GOLDILOCKS"
                  ? "bg-emerald-500"
                  : reg === "INFLATION"
                  ? "bg-amber-500"
                  : "bg-rose-500";
              return (
                <div key={reg} className="space-y-1">
                  <div className="flex justify-between text-xs font-mono">
                    <span className="font-semibold text-slate-200">{reg}</span>
                    <span className="text-slate-300">
                      Sum: {count} (10Y Peak: {peak}) • Share: {share}%
                    </span>
                  </div>
                  <div className="w-full h-2.5 bg-slate-800 rounded-full overflow-hidden">
                    <div
                      className={`h-full ${colorBar}`}
                      style={{ width: `${Math.min(100, Math.max(2, share))}%` }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
        </div>

        {/* Right: Bottom-Up 15-Country Unified Global GRID Model */}
        <div className="rounded-xl border border-slate-800 bg-[#111827] p-5 overflow-x-auto">
          <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
            <div>
              <div className="flex items-center gap-2">
                <h2 className="text-base font-bold text-white">
                  Bottom-Up: 15-Country Global GRID Model (Unified Engine)
                </h2>
                <Link
                  href="/global-grid"
                  className="px-2.5 py-0.5 rounded bg-cyan-950/80 border border-cyan-500/40 text-cyan-300 hover:bg-cyan-900/90 text-xs font-semibold flex items-center gap-1 transition"
                  title="Open dedicated Global GRID Historical Matrix & Backtest Cockpit"
                >
                  <span>Historical GRID Matrix & Backtest</span>
                  <span className="text-cyan-400">&rarr;</span>
                </Link>
              </div>
              <p className="text-xs text-slate-400">
                Live Growth & Inflation Rate of Change (RoC) standardizing national economies into 42 Macro GRID quadrants.
              </p>
            </div>
            <div className="flex gap-1 font-mono text-xs">
              {(["ALL", "G7", "EM"] as const).map((r) => (
                <button
                  key={r}
                  onClick={() => setGridRegionFilter(r)}
                  className={`px-2 py-0.5 rounded transition ${
                    gridRegionFilter === r
                      ? "bg-blue-600 text-white font-bold"
                      : "bg-slate-800 text-slate-300 hover:bg-slate-700"
                  }`}
                >
                  {r === "ALL" ? "All (15)" : r === "G7" ? "G7 / DM" : "EM / APAC"}
                </button>
              ))}
            </div>
          </div>

          <table className="w-full text-left text-xs font-mono border-collapse">
            <thead>
              <tr className="border-b border-slate-800 text-slate-400">
                <th className="py-2 pr-2">Economy</th>
                <th className="py-2 px-2">Ticker</th>
                <th className="py-2 px-2">Current Regime</th>
                <th className="py-2 px-2">GDP YoY (RoC)</th>
                <th className="py-2 px-2">Inflation (RoC)</th>
                <th className="py-2 pl-2">3M Return</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60">
              {filteredGrids.map((row, idx) => {
                const isZero = row.grid_zero;
                return (
                  <tr key={idx} className="hover:bg-slate-800/40">
                    <td className="py-2 pr-2 font-semibold text-white">
                      {row.country}{" "}
                      {isZero && (
                        <span className="text-xs px-1 rounded bg-amber-950/60 border border-amber-500/40 text-amber-300">
                          Zero
                        </span>
                      )}
                    </td>
                    <td className="py-2 px-2 text-slate-400">${row.ticker}</td>
                    <td className="py-2 px-2 text-cyan-300">{row.current_regime}</td>
                    <td className="py-2 px-2">
                      {row.gdp_yoy}{" "}
                      <span className="text-slate-400">({row.gdp_roc_bps || "0 bps"})</span>
                    </td>
                    <td className="py-2 px-2">
                      {row.cpi_or_pce_yoy}{" "}
                      <span className="text-slate-400">({row.inf_roc_bps || "0 bps"})</span>
                    </td>
                    <td className="py-2 pl-2 text-emerald-400">{row.ret_3m_pct || "0.0%"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      {/* 4. KISS MODEL PORTFOLIO (KISS-LITE 65/35 vs STANDARD 60/30/10) & DR. MO MATRIX */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* KISS Portfolio Card */}
        <div className="rounded-xl border border-slate-800 bg-[#111827] p-5 flex flex-col justify-between space-y-4">
          <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-base font-bold text-white flex items-center gap-1.5">
                <MetricTip term={kissMode === "lite" ? "KISS-LITE" : "KISS"}>
                  {kissMode === "lite" ? "KISS-Lite Portfolio (0% Crypto)" : "KISS Standard (60/30/10)"}
                </MetricTip>
              </h2>
              <span className="text-xs font-mono px-2 py-0.5 rounded bg-emerald-500/20 text-emerald-300 border border-emerald-500/30">
                SPX Beta &Delta;:{" "}
                {kiss?.portfolio_beta_adjusted_spx_delta_pct !== null &&
                kiss?.portfolio_beta_adjusted_spx_delta_pct !== undefined
                  ? `${kiss.portfolio_beta_adjusted_spx_delta_pct}%`
                  : "INCOMPLETE_HISTORY"}
              </span>
            </div>

            {/* Mode Toggle */}
            <div className="grid grid-cols-2 gap-1.5 p-1 rounded-lg bg-slate-900 border border-slate-800 font-mono text-[11px]">
              <button
                type="button"
                onClick={() => setKissMode("lite")}
                className={`px-2 py-1.5 rounded-md font-semibold transition ${
                  kissMode === "lite"
                    ? "bg-cyan-600 text-white shadow"
                    : "text-slate-400 hover:text-slate-200 hover:bg-slate-800/70"
                }`}
              >
                KISS-Lite (0% Crypto &middot; 65/35)
              </button>
              <button
                type="button"
                onClick={() => setKissMode("standard")}
                className={`px-2 py-1.5 rounded-md font-semibold transition ${
                  kissMode === "standard"
                    ? "bg-blue-600 text-white shadow"
                    : "text-slate-400 hover:text-slate-200 hover:bg-slate-800/70"
                }`}
              >
                42 Macro Standard (60/30/10)
              </button>
            </div>

            {/* Plain-English Guide + Status Badges */}
            <p className="text-xs text-slate-300 leading-relaxed">
              Combines Top-Down macro regime targets (<strong>{kissMode === "lite" ? "65% $VT / 35% $GLDM / 0% $FBTC" : "60% $VT / 30% $GLDM / 10% $FBTC"}</strong>) with Bottom-Up 3-close{" "}
              <MetricTip term="VAMS">VAMS</MetricTip> hysteresis and live{" "}
              <MetricTip term="6M BETA">6M OLS Betas</MetricTip>; a flip moves capital between risk assets and floating T-Bill collateral ($USFR/$SGOV).
            </p>

            {/* RORO Confirmation + Early Credit/Vol Override + Live 6M Betas Pills */}
            <div className="flex flex-wrap gap-1.5 font-mono text-[10px]">
              <span
                className={`px-2 py-1 rounded border font-semibold ${
                  roroConfirmed
                    ? "border-emerald-500/40 bg-emerald-950/40 text-emerald-300"
                    : "border-amber-500/40 bg-amber-950/40 text-amber-300"
                }`}
              >
                <MetricTip term="RORO">RORO</MetricTip>: {roroLabel} &middot; Day {roroDays} / 15 ({roroConfirmed ? "Confirmed" : "Pending 3W Confirm"})
              </span>

              {kiss?.early_risk_off_override && (
                <span className="px-2 py-1 rounded border border-rose-500/60 bg-rose-950/60 text-rose-200 font-bold flex items-center gap-1">
                  <AlertTriangle className="h-3 w-3 text-rose-400" />
                  <MetricTip term="HY OAS OVERRIDE">EARLY_CREDIT_VOL_OVERRIDE</MetricTip>
                </span>
              )}

              <span className="px-2 py-1 rounded border border-slate-700 bg-slate-900/90 text-cyan-300">
                <MetricTip term="6M BETA">6M Betas</MetricTip>:{" "}
                {kiss?.beta_status === "INCOMPLETE_HISTORY"
                  ? "INCOMPLETE_HISTORY"
                  : `VT β=${betasLive.VT ?? "—"} | GLDM β=${betasLive.GLDM ?? "—"}${
                      kissMode === "standard" ? ` | FBTC β=${betasLive.FBTC ?? "—"}` : ""
                    }`}
              </span>
            </div>

            {kiss?.early_risk_off_override && kiss?.early_override_reason && (
              <div className="rounded-lg border border-rose-500/40 bg-rose-950/30 p-2 text-[11px] font-mono text-rose-200">
                Override Active: {kiss.early_override_reason}
              </div>
            )}

            <div className="space-y-2.5 font-mono text-xs">
              {kissTickers.map((tk) => {
                const actual = activeExp?.[tk] ?? 0;
                const pctMax = kiss?.pct_of_max_exposure?.[tk] ?? 0;
                const targetAlloc = kiss?.target_weights_pct?.[tk] ?? kiss?.targets_pct?.[tk];
                const vDetail = assetVamsDetails?.[tk] || {};
                const hStatus = String(vDetail?.hysteresis_status || (tk === "USFR" ? "COLLATERAL_CASH" : "DATA_UNAVAILABLE"));
                const hBadgeColor =
                  hStatus === "CONFIRMED" || hStatus === "COLLATERAL_CASH"
                    ? "text-emerald-300 border-emerald-500/30 bg-emerald-950/30"
                    : hStatus === "PENDING_FLIP"
                    ? "text-amber-300 border-amber-500/30 bg-amber-950/30"
                    : "text-slate-400 border-slate-700 bg-slate-800/60";
                const labelMap: Record<string, string> = {
                  VT: "Global Stocks ($VT)",
                  GLDM: "Physical Gold ($GLDM)",
                  FBTC: "Bitcoin ($FBTC)",
                  USFR: "T-Bill Collateral ($USFR)",
                };
                return (
                  <div key={tk} className="rounded-lg border border-slate-800 bg-slate-900/70 p-3 space-y-1">
                    <div className="flex justify-between items-center gap-2">
                      <span className="font-bold text-white">{labelMap[tk]}</span>
                      <div className="flex items-center gap-1.5">
                        <span className={`px-1.5 py-0.5 rounded border text-[10px] ${hBadgeColor}`}>
                          {hStatus === "CONFIRMED"
                            ? "Confirmed"
                            : hStatus === "PENDING_FLIP"
                            ? "Pending Flip"
                            : hStatus === "COLLATERAL_CASH"
                            ? "Collateral"
                            : "DATA_UNAVAILABLE"}
                        </span>
                        <span className="text-sm font-bold text-cyan-300">{actual}%</span>
                      </div>
                    </div>
                    <div className="flex justify-between text-[11px] text-slate-400">
                      <span>
                        {tk === "USFR"
                          ? "Residual Cash Allocation"
                          : `Target: ${targetAlloc ?? "—"}% (${pctMax}% filled)`}
                      </span>
                      <span>
                        {vDetail?.vams_confirmed_3d !== null && vDetail?.vams_confirmed_3d !== undefined && tk !== "USFR"
                          ? `3D VAMS: ${vDetail.vams_confirmed_3d > 0 ? "+1 BULL" : vDetail.vams_confirmed_3d < 0 ? "-1 BEAR" : "0 NEUT"}`
                          : tk === "USFR"
                          ? "Yield Carry"
                          : "3D VAMS: N/A"}
                      </span>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>

        {/* Dr. Mo 56-ETF Proper Trade Matrix */}
        <div className="lg:col-span-2 rounded-xl border border-slate-800 bg-[#111827] p-5 flex flex-col justify-between space-y-4">
          <div>
            <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
              <div>
                <h2 className="text-base font-bold text-white">
                  <MetricTip term="DR. MO">Dr. Mo Discretionary Risk Management Overlay</MetricTip> ({filteredDrmo.length} Assets)
                </h2>
                <p className="text-xs text-slate-300 mt-1">
                  Pairs Top-Down regime expected direction with Bottom-Up <MetricTip term="VAMS">VAMS</MetricTip> to assign Max (+100%), Half (+50%), Flat, or Short sizes; strictly prohibits Equity &amp; Crypto Half-Shorts on neutral VAMS.
                </p>
              </div>
              <div className="flex flex-wrap gap-1 font-mono text-xs">
                <span className="text-slate-400 self-center mr-1">Stance:</span>
                {(["ALL", "LONG", "SHORT", "FLAT"] as const).map((s) => (
                  <button
                    key={s}
                    onClick={() => setSelectedStance(s)}
                    className={`px-2 py-0.5 rounded transition ${
                      selectedStance === s
                        ? "bg-indigo-600 text-white font-bold"
                        : "bg-slate-800 text-slate-300 hover:bg-slate-700"
                    }`}
                  >
                    {s}
                  </button>
                ))}
              </div>
            </div>

            <div className="flex flex-wrap gap-1 mb-3">
              {buckets.map((b) => (
                <button
                  key={b}
                  onClick={() => setSelectedBucket(b)}
                  className={`px-2.5 py-1 rounded text-xs font-mono transition ${
                    selectedBucket === b
                      ? "bg-blue-600 text-white"
                      : "bg-slate-800 text-slate-300 hover:bg-slate-700"
                  }`}
                >
                  {b === "ALL" ? "All Buckets" : b}
                </button>
              ))}
            </div>

            <div className="max-h-96 overflow-y-auto border border-slate-800 rounded-lg">
              <table className="w-full text-left text-xs font-mono">
                <thead className="sticky top-0 bg-slate-900 text-slate-400 border-b border-slate-800">
                  <tr>
                    <th className="py-2 px-3">Ticker</th>
                    <th className="py-2 px-3">Exposure</th>
                    <th className="py-2 px-3">Bucket</th>
                    <th className="py-2 px-3">14D RSI</th>
                    <th className="py-2 px-3">Regime Dir</th>
                    <th className="py-2 px-3">VAMS State</th>
                    <th className="py-2 px-3">PROPER TRADE</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {filteredDrmo.map((item, idx) => {
                    const tradeStr = String(
                      item?.proper_trade || (item as Record<string, unknown>)?.recommendation || "No Position"
                    );
                    const isMissing =
                      tradeStr === "DATA_UNAVAILABLE" ||
                      item?.vams_state === null ||
                      item?.vams_state === undefined;
                    const [tradeSide] = safeSplit(tradeStr, ":");
                    const vams = item?.vams_state;
                    const vamsBadge = isMissing
                      ? "— N/A"
                      : vams === 1
                      ? "✓ BULL (+1)"
                      : vams === -1
                      ? "✗ BEAR (-1)"
                      : "! NEUT (0)";
                    const vamsColor = isMissing
                      ? "text-slate-500"
                      : vams === 1
                      ? "text-emerald-400"
                      : vams === -1
                      ? "text-rose-400"
                      : "text-amber-400";
                    const regDir = String(item?.expected_regime_dir || "BULLISH");
                    const regDirColor =
                      regDir === "BULLISH"
                        ? "text-emerald-300 bg-emerald-950/30 border-emerald-700/40"
                        : "text-rose-300 bg-rose-950/30 border-rose-700/40";
                    const tradeColor = isMissing
                      ? "text-slate-400 bg-slate-900/70 border-slate-700"
                      : tradeSide === "LONG"
                      ? "text-emerald-300 bg-emerald-950/40 border-emerald-500/30"
                      : tradeSide === "SHORT"
                      ? "text-rose-300 bg-rose-950/40 border-rose-500/30"
                      : "text-slate-300 bg-slate-800/50 border-slate-700";

                    return (
                      <tr
                        key={`${item?.ticker || idx}-${idx}`}
                        className={isMissing ? "bg-slate-900/40 text-slate-500" : "hover:bg-slate-800/40"}
                      >
                        <td className={`py-2 px-3 font-bold ${isMissing ? "text-slate-400" : "text-white"}`}>
                          {item?.ticker || "N/A"}
                        </td>
                        <td className={`py-2 px-3 ${isMissing ? "text-slate-500" : "text-slate-200"}`}>
                          {item?.name || item?.ticker}
                        </td>
                        <td className="py-2 px-3 text-slate-400">{item?.category || "Macro"}</td>
                        <td className="py-2 px-3">
                          {item?.rsi_14d !== null && item?.rsi_14d !== undefined ? item.rsi_14d : "—"}
                        </td>
                        <td className="py-2 px-3">
                          <span className={`px-1.5 py-0.5 rounded border text-[10px] ${regDirColor}`}>
                            {regDir}
                          </span>
                        </td>
                        <td className={`py-2 px-3 font-semibold ${vamsColor}`}>{vamsBadge}</td>
                        <td className="py-2 px-3">
                          <span className={`px-2 py-0.5 rounded border text-xs ${tradeColor}`}>
                            {tradeStr}
                          </span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>

          {/* Actionable Verdict & Next Trade Advisor */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3 pt-2 border-t border-slate-800 text-xs">
            <div className="rounded-lg border border-cyan-800/50 bg-slate-900/80 p-3 space-y-1">
              <div className="flex items-center gap-1.5 font-mono font-bold text-cyan-300 uppercase">
                <ShieldCheck className="h-3.5 w-3.5 text-cyan-400" />
                <span>Actionable Verdict ({kissMode === "lite" ? "KISS-Lite 65/35" : "Standard 60/30/10"})</span>
              </div>
              <p className="text-slate-300 leading-relaxed">
                Regime sits in <strong>{matrix.active_regime_label || "NEUTRAL"}</strong> ({roroLabel} Day {roroDays}/15
                {kiss?.early_risk_off_override ? ", Early Credit/Vol Override ACTIVE" : ""}). Deploy{" "}
                <strong className="text-cyan-300">{activeExp?.VT ?? 0}% $VT</strong> and{" "}
                <strong className="text-amber-300">{activeExp?.GLDM ?? 0}% $GLDM</strong>
                {kissMode === "standard" ? ` + ${activeExp?.FBTC ?? 0}% $FBTC` : ""}, parking the remaining{" "}
                <strong className="text-emerald-300">{activeExp?.USFR ?? 0}%</strong> in $USFR/$SGOV T-Bill collateral.
              </p>
            </div>

            <div className="rounded-lg border border-indigo-800/50 bg-slate-900/80 p-3 space-y-1">
              <div className="flex items-center gap-1.5 font-mono font-bold text-indigo-300 uppercase">
                <Compass className="h-3.5 w-3.5 text-indigo-400" />
                <span>Where &amp; What to Look Next (Next Trade Advisor)</span>
              </div>
              <p className="text-slate-300 leading-relaxed flex flex-col gap-1">
                <span>
                  Watch <strong>HY OAS 20D</strong> ({overrideMetrics?.hy_oas_20d_chg_bps !== null && overrideMetrics?.hy_oas_20d_chg_bps !== undefined ? `${overrideMetrics.hy_oas_20d_chg_bps > 0 ? "+" : ""}${overrideMetrics.hy_oas_20d_chg_bps} bps` : "N/A"}, trigger &gt;+50 bps),{" "}
                  <strong>VIX9D/VIX</strong> ({overrideMetrics?.vix9d_vix_ratio ?? "N/A"}x), and <strong>SOFR-IORB</strong> ({overrideMetrics?.sofr_iorb_bps ?? "N/A"} bps). On IBKR, execute core via $VT/$GLDM and hold residual margin in $SGOV/$USFR while monitoring $GLDM/$SPY ratio trend.
                </span>
                <Link href="/cross-asset-alpha" className="text-cyan-400 hover:text-cyan-300 font-mono text-[11px] inline-flex items-center gap-1 w-fit">
                  <span>Inspect Cross-Asset Gap &amp; Funding Stress</span>
                  <ArrowRight className="h-3 w-3" />
                </Link>
              </p>
            </div>
          </div>
        </div>
      </div>

      {/* 5. MACRO WEATHER MODEL (6 CYCLES & 1-3M ASSET COMPOSITES) */}
      <section className="rounded-xl border border-slate-800 bg-[#111827] p-5">
        <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
          <div>
            <h2 className="text-base font-bold text-white">
              Macro Weather Model (6 Principal Component Cycles • 1–3M Horizon)
            </h2>
            <p className="text-xs text-slate-400">
              3M SAAR vs. 6M SAAR vs. 12M YoY impulse rules • RORO Persistence:{" "}
              <strong className="text-emerald-400">
                {data.macro_weather?.roro_persistence_prob || "HIGH"}
              </strong>
            </p>
          </div>
          <div className="flex flex-wrap gap-2 font-mono text-xs">
            {safeArray<any>(data.macro_weather?.asset_outlooks_1_to_3m).map((ao, i) => (
              <span
                key={i}
                className={`px-2.5 py-1 rounded border ${
                  ao.outlook === "BULLISH"
                    ? "border-emerald-500/40 bg-emerald-950/30 text-emerald-300"
                    : "border-rose-500/40 bg-rose-950/30 text-rose-300"
                }`}
              >
                {ao.asset}: {ao.outlook}
              </span>
            ))}
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {safeArray<any>(data.macro_weather?.cycles).map(
            (c, idx) => (
              <div
                key={idx}
                className="rounded-lg border border-slate-800 bg-slate-900/70 p-3.5 space-y-1.5"
              >
                <div className="flex justify-between items-center font-mono text-xs">
                  <span className="font-bold text-white uppercase">{c.cycle}</span>
                  <span className="text-cyan-300">{c.assessment}</span>
                </div>
                <p className="text-xs text-slate-300 leading-relaxed">{c.detail}</p>
              </div>
            )
          )}
        </div>
      </section>

      {/* 6. PROBABLE RANGE & CROWDING / POSITIONING */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Probable Range Table */}
        <div className="rounded-xl border border-slate-800 bg-[#111827] p-5 overflow-x-auto">
          <h2 className="text-base font-bold text-white mb-1">
            VAMS & Probable Range (5D Return + 21D Max Drawdown by VAMS)
          </h2>
          <p className="text-xs text-slate-400 mb-3">
            Asymmetric fractal bounds + historical 21-day max drawdown conditioned on Bullish vs. Bearish VAMS.
          </p>
          <table className="w-full text-left text-xs font-mono">
            <thead>
              <tr className="border-b border-slate-800 text-slate-400">
                <th className="py-2 pr-2">Asset</th>
                <th className="py-2 px-2">Price / VAMS</th>
                <th className="py-2 px-2">Lower / Upper Bound</th>
                <th className="py-2 pl-2">21D Max DD (Bull / Bear)</th>
              </tr>
            </thead>
            <tbody className="divide-y border-slate-800/60">
              {safeArray<any>(data.probable_ranges).map((pr, idx) => (
                <tr key={idx} className="hover:bg-slate-800/40">
                  <td className="py-2 pr-2 font-semibold text-white">{pr.asset}</td>
                  <td className="py-2 px-2">
                    {pr.price}{" "}
                    <span
                      className={
                        pr.vams === "BULLISH"
                          ? "text-emerald-400"
                          : pr.vams === "BEARISH"
                          ? "text-rose-400"
                          : "text-amber-400"
                      }
                    >
                      ({pr.vams})
                    </span>
                  </td>
                  <td className="py-2 px-2 text-slate-300">
                    {pr.low} → {pr.high}
                  </td>
                  <td className="py-2 pl-2">
                    <span className="text-emerald-400">{pr.dd_21d_bull}</span> /{" "}
                    <span className="text-rose-400">{pr.dd_21d_bear}</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {/* Crowding & 16-Indicator Positioning Model */}
        <div className="rounded-xl border border-slate-800 bg-[#111827] p-5">
          <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
            <h2 className="text-base font-bold text-white">
              Tactical Crowding & 16-Indicator Positioning
            </h2>
            <span className="text-xs font-mono text-amber-300">
              Crowded Bullish Median:{" "}
              {data.positioning_and_crowding?.median_crowded_bullish_pct ?? "—"}%
            </span>
          </div>
          <div className="grid grid-cols-2 gap-3 mb-4 font-mono text-xs">
            <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-3">
              <div className="text-slate-400">1–3M Correction Risk (↓10%)</div>
              <div className="text-sm font-bold text-amber-400 mt-0.5">
                {data.positioning_and_crowding?.correction_10pct_risk_1_to_3m ||
                  "REASONABLE (50-75%)"}
              </div>
            </div>
            <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-3">
              <div className="text-slate-400">3–12M Crash Risk (↓20%)</div>
              <div className="text-sm font-bold text-cyan-300 mt-0.5">
                {data.positioning_and_crowding?.crash_20pct_risk_3_to_12m || "MODERATE (25-50%)"}
              </div>
            </div>
          </div>

          <div className="space-y-2 text-xs font-mono">
            {safeArray<any>(data.positioning_and_crowding?.crowding_scatter).map((c, idx) => {
              const qStr = String(c?.quadrant || "NEUTRAL");
              const [qType] = safeSplit(qStr, ":");
              const isSignal = qType.includes("SIGNAL");
              return (
                <div
                  key={idx}
                  className={`flex flex-wrap items-center justify-between rounded border px-3 py-2 ${
                    isSignal
                      ? "border-rose-500/50 bg-rose-950/30 text-rose-200"
                      : "border-slate-800 bg-slate-900/60 text-slate-300"
                  }`}
                >
                  <div>
                    <strong className="text-white">${c?.ticker}</strong> ({c?.name}) • RSI:{" "}
                    {c?.rsi_14d} • 3M Flow Z: {c?.flow_z_3m}σ
                  </div>
                  <span className="text-xs font-semibold">{qStr}</span>
                </div>
              );
            })}
          </div>
        </div>
      </div>

      {/* 7. SECULAR & SCOUTING MONITORS + HISTORICAL COMPS */}
      <section className="rounded-xl border border-slate-800 bg-[#111827] p-5">
        <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
          <div>
            <h2 className="text-base font-bold text-white">
              Specialized Macro Scouting Monitors & Historical Comps
            </h2>
            <p className="text-xs text-slate-400">
              Quantitative indicators benchmarked against 10-year historical averages, pre-COVID baselines, and recession trigger levels.
            </p>
          </div>
          <span className="text-xs font-mono px-2 py-0.5 rounded bg-emerald-500/20 text-emerald-300 border border-emerald-500/30">
            Historical Baseline Integrated
          </span>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4 font-mono text-xs">
          {/* JOLTS Fake Demand Spread */}
          <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-4 space-y-2">
            <div className="text-slate-400">
              <MetricTip term="JOLTS">JOLTS Fake Job Demand Spread</MetricTip>
            </div>
            <div className="text-base font-bold text-amber-400">
              {scouting.jolts_fake_job_demand_spread_bps != null
                ? `${Number(scouting.jolts_fake_job_demand_spread_bps) >= 0 ? "+" : ""}${scouting.jolts_fake_job_demand_spread_bps} bps`
                : "DATA_UNAVAILABLE"}
            </div>
            <div className="rounded bg-slate-950/50 border border-slate-800 p-2 text-xs font-sans text-slate-300">
              <div className="font-semibold text-slate-200">Historical Comps:</div>
              <div>• Pre-COVID Baseline: +30 bps</div>
              <div>• 2022 Post-COVID Peak: +310 bps</div>
              <div>• Status: {scouting.jolts_fake_job_demand_spread_bps != null ? "Live Hiring Openings Divergence" : "Awaiting JOLTS Print"}</div>
            </div>
            <p className="text-xs text-slate-400 font-sans">
              {scouting.jolts_interpretation}
            </p>
          </div>

          {/* Corporate Profitability Model */}
          <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-4 space-y-2">
            <div className="text-slate-400">
              Corporate Profitability (<MetricTip term="ULC">ULC</MetricTip>)
            </div>
            <div className="text-base font-bold text-emerald-400">
              {scouting.corporate_profitability_model_bps != null
                ? `${Number(scouting.corporate_profitability_model_bps) >= 0 ? "+" : ""}${scouting.corporate_profitability_model_bps} bps`
                : "DATA_UNAVAILABLE"}
            </div>
            <div className="rounded bg-slate-950/50 border border-slate-800 p-2 text-xs font-sans text-slate-300">
              <div className="font-semibold text-slate-200">Historical Comps:</div>
              <div>• 10Y Mean: +584 bps</div>
              <div>• Z-Score: {comps.corporate_profitability?.z_score != null ? `${Number(comps.corporate_profitability.z_score) >= 0 ? "+" : ""}${comps.corporate_profitability.z_score}σ` : "—"}</div>
              <div>• Recession Warning Level: &lt;+300 bps</div>
            </div>
            <p className="text-xs text-slate-400 font-sans">
              N-GDP YoY minus ULC YoY (FRED ULCNFB already nets productivity). Compares corporate margin impulse vs 10Y mean.
            </p>
          </div>

          {/* OIS-Derived Fed Neutral Spread */}
          <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-4 space-y-2">
            <div className="text-slate-400">
              <MetricTip term="OIS">OIS-Derived Fed Neutral Spread</MetricTip>
            </div>
            <div className="text-base font-bold text-rose-400">
              {scouting.ois_neutral_rate_model?.cutting_cycle_spread_bps != null
                ? `${Number(scouting.ois_neutral_rate_model.cutting_cycle_spread_bps) >= 0 ? "+" : ""}${scouting.ois_neutral_rate_model.cutting_cycle_spread_bps}`
                : "—"}{" "}
              to{" "}
              {scouting.ois_neutral_rate_model?.hiking_cycle_spread_bps != null
                ? `${Number(scouting.ois_neutral_rate_model.hiking_cycle_spread_bps) >= 0 ? "+" : ""}${scouting.ois_neutral_rate_model.hiking_cycle_spread_bps}`
                : "—"}{" "}
              bps
            </div>
            <div className="rounded bg-slate-950/50 border border-slate-800 p-2 text-xs font-sans text-slate-300">
              <div className="font-semibold text-slate-200">Policy Benchmark:</div>
              <div>• EFFR: {scouting.ois_neutral_rate_model?.effr_pct ?? "—"}%</div>
              <div>• Neutral Proxy Floor: {scouting.ois_neutral_rate_model?.ois_floor_neutral_pct ?? "—"}%</div>
              <div>• Policy Bias: {scouting.ois_neutral_rate_model?.policy_bias || "—"}</div>
            </div>
            <p className="text-xs text-slate-400 font-sans">
              Market-implied neutral proxy compares EFFR against 2Y/5Y Treasury benchmarks.
            </p>
          </div>

          {/* NTM Treasury Supply */}
          <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-4 space-y-2">
            <div className="text-slate-400">Approx. NTM Treasury Supply</div>
            <div className="text-base font-bold text-cyan-300">
              {scouting.ntm_marketable_treasury_supply_bn != null
                ? `$${Number(scouting.ntm_marketable_treasury_supply_bn).toLocaleString()}B`
                : "DATA_UNAVAILABLE"}
            </div>
            <div className="rounded bg-slate-950/50 border border-slate-800 p-2 text-xs font-sans text-slate-300">
              <div className="font-semibold text-slate-200">Historical Comps:</div>
              <div>• 10Y Average: ~$7,500B</div>
              <div>• Expansion vs Avg: {comps.treasury_supply?.expansion_pct != null ? `+${comps.treasury_supply.expansion_pct}%` : "—"}</div>
              <div>• Supply Pressure: Dilutive Wave</div>
            </div>
            <p className="text-xs text-slate-400 font-sans">
              Maturing 12M ({scouting.ntm_supply_components_bn?.maturing_next_12m_bn != null ? `$${scouting.ntm_supply_components_bn.maturing_next_12m_bn}B` : "—"}) + FYTD Deficit ({scouting.ntm_supply_components_bn?.annualized_fytd_deficit_bn != null ? `$${scouting.ntm_supply_components_bn.annualized_fytd_deficit_bn}B` : "—"}).
            </p>
          </div>
        </div>

        {(data.fab_5_recession_indicators || data.fiscal_true_interest_expense) && (
          <div className="mt-4 pt-4 border-t border-slate-800 grid grid-cols-1 lg:grid-cols-2 gap-4 text-xs font-mono">
            {data.fab_5_recession_indicators && (
              <div className="rounded-lg border border-slate-800 bg-slate-900/60 p-3 space-y-2">
                <div className="flex items-center justify-between">
                  <span className="font-bold text-slate-200 uppercase">42M Fab-5 Recession Indicators (FRED Live)</span>
                  <span
                    className={`px-2 py-0.5 rounded border text-[10px] font-bold ${
                      data.fab_5_recession_indicators.status === "RECESSION_WARNING"
                        ? "border-rose-500/60 bg-rose-950/50 text-rose-300"
                        : data.fab_5_recession_indicators.status === "WATCH"
                          ? "border-amber-500/60 bg-amber-950/50 text-amber-300"
                          : "border-emerald-500/40 bg-emerald-950/40 text-emerald-300"
                    }`}
                  >
                    {data.fab_5_recession_indicators.status} ({data.fab_5_recession_indicators.triggered_count ?? 0}/
                    {data.fab_5_recession_indicators.total_evaluated ?? 0})
                  </span>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {safeArray<any>(data.fab_5_recession_indicators.indicators).map((ind, i) => (
                    <span
                      key={i}
                      className={`px-2 py-1 rounded border text-[11px] ${
                        ind.recession_trigger
                          ? "border-rose-600/50 bg-rose-950/40 text-rose-200"
                          : "border-slate-700 bg-slate-950/60 text-slate-300"
                      }`}
                    >
                      {ind.name}: <strong>{ind.value}</strong>
                    </span>
                  ))}
                </div>
              </div>
            )}

            {data.fiscal_true_interest_expense && (
              <div className="rounded-lg border border-slate-800 bg-slate-900/60 p-3 space-y-1.5">
                <div className="flex items-center justify-between">
                  <span className="font-bold text-slate-200 uppercase">Federal Debt Service Burden (FRED BEA)</span>
                  <span className="px-2 py-0.5 rounded border border-cyan-500/40 bg-cyan-950/40 text-cyan-300 text-[10px] font-bold">
                    {data.fiscal_true_interest_expense.interest_pct_of_tax_receipts != null
                      ? `${data.fiscal_true_interest_expense.interest_pct_of_tax_receipts}% of Tax Receipts`
                      : "DATA_UNAVAILABLE"}
                  </span>
                </div>
                <p className="text-slate-400 font-sans text-xs">
                  Annualized federal interest payments ($
                  {data.fiscal_true_interest_expense.fed_interest_payments_bn ?? "—"}B) vs current federal tax receipts ($
                  {data.fiscal_true_interest_expense.fed_current_tax_receipts_bn ?? "—"}B).
                </p>
              </div>
            )}
          </div>
        )}
      </section>

      <SectionVerdictAdvisor
        sectionTitle="42 Macro • Bayesian Regime, KISS &amp; Fab-5 Verdict"
        whatItMeans="Combines the Bayesian 15-feature GRID dispersion matrix, 3-week RORO persistence filter, ULC corporate profitability impulse, and Fab-5 coincident recession triggers."
        ifItChanges="A KISS-Lite shift between Risk-On (VT) and Risk-Off (GLDM/USFR) or an increase in triggered Fab-5 recession series dictates systematic de-grossing before equities finish pricing the slowdown."
        verdict={
          matrix?.active_regime_label
            ? `Active 42 Macro Regime: ${matrix.active_regime_label} (${roroLabel}, ${roroConfirmed ? "3-Wk Confirmed" : `${roroDays}D unconfirmed`}). Fab-5 Recession Status: ${data.fab_5_recession_indicators?.status || "MONITORING"} (${data.fab_5_recession_indicators?.triggered_count ?? 0}/${data.fab_5_recession_indicators?.total_evaluated ?? 5}).`
            : "Awaiting live 42 Macro Bayesian engine snapshot."
        }
        lookNext={[
          "/command-summary Synthetic Leading Pulse (PROFIT_MARGIN_LEAD & FCI_LIQ_LEAD)",
          "/global-grid International sovereign GRID divergence (EM Asia vs US)",
          "/liquidity-allocation Dynamic multi-horizon sector & Dr. Mo tactical sizing",
        ]}
        tone={data.fab_5_recession_indicators?.status === "RECESSION_WARNING" ? "rose" : "cyan"}
      />
    </div>
  );
}
