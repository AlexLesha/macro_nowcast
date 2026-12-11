"use client";

import React, { useState, useEffect } from "react";
import Link from "next/link";
import {
  Activity,
  Compass,
  TrendingUp,
  TrendingDown,
  DollarSign,
  Globe,
  PieChart,
  ShieldAlert,
  ArrowRight,
  Zap,
  Layers,
  Sparkles,
  Target,
  ExternalLink,
  ChevronRight,
  BarChart3,
  Scale,
  Radar,
  Database,
  AlertTriangle,
  RefreshCw,
  CheckCircle2,
} from "lucide-react";
import { IntelligenceFeed } from "@/components/IntelligenceFeed";
import { MacroNowcastCard } from "@/components/MacroNowcastCard";
import { LaborPmiScorecard } from "@/components/LaborPmiScorecard";
import { FcteHoldingsTable } from "@/components/FcteHoldingsTable";
import { MetricTip } from "@/components/FinancialTooltip";
import { getApiUrl } from "@/lib/api";

export default function UnifiedNowcastDashboard() {
  const [regime, setRegime] = useState<any>(null);
  const [quantSignals, setQuantSignals] = useState<any>(null);
  const [liquidity, setLiquidity] = useState<any>(null);
  const [deltas, setDeltas] = useState<any[]>([]);
  const [execData, setExecData] = useState<any>(null);
  const [vpRadar, setVpRadar] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [isSyncingHoldings, setIsSyncingHoldings] = useState(false);
  const [summaryKissMode, setSummaryKissMode] = useState<"lite" | "standard">("lite");

  const handleCftcSync = async () => {
    setIsSyncingHoldings(true);
    try {
      await fetch(getApiUrl("/api/v1/liquidity-allocation?force=true"), { cache: "no-store" });
      await fetchDashboardData(true);
    } catch (err) {
      console.error("Error syncing CFTC COT:", err);
    } finally {
      setIsSyncingHoldings(false);
    }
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

  const handleHoldingsSync = async () => {
    setIsSyncingHoldings(true);
    try {
      await fetch(getApiUrl("/api/intelligence/ingest-holdings"), { method: "POST" });
      const res = await fetch(getApiUrl("/api/intelligence/deltas"));
      if (res.ok) {
        setDeltas(await res.json());
      }
    } catch (err) {
      console.error("Error triggering holdings sync:", err);
    } finally {
      setIsSyncingHoldings(false);
    }
  };


  const fetchDashboardData = async (force: boolean = false) => {
    try {
      const [regimeRes, quantRes, liqRes, deltasRes, execRes, vpRes] = await Promise.allSettled([
        fetch(getApiUrl("/api/regime/current")),
        fetch(getApiUrl("/api/quant/signals?ticker=SPY")),
        fetch(getApiUrl("/api/liquidity/us-net")),
        fetch(getApiUrl("/api/intelligence/deltas")),
        fetch(getApiUrl(`/api/v1/executive-summary${force ? "?force=true" : ""}`)),
        fetch(getApiUrl("/api/v1/vp-radar/snapshot")),
      ]);

      if (regimeRes.status === "fulfilled" && regimeRes.value.ok) {
        setRegime(await regimeRes.value.json());
      }
      if (quantRes.status === "fulfilled" && quantRes.value.ok) {
        setQuantSignals(await quantRes.value.json());
      }
      if (liqRes.status === "fulfilled" && liqRes.value.ok) {
        setLiquidity(await liqRes.value.json());
      }
      if (deltasRes.status === "fulfilled" && deltasRes.value.ok) {
        setDeltas(await deltasRes.value.json());
      }
      if (execRes.status === "fulfilled" && execRes.value.ok) {
        setExecData(await execRes.value.json());
      }
      if (vpRes.status === "fulfilled" && vpRes.value.ok) {
        const vpJson = await vpRes.value.json();
        if (vpJson?.macro_risk) setVpRadar(vpJson);
      }
    } catch (err) {
      console.error("Dashboard fetch error:", err);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchDashboardData(false);
    fetch(getApiUrl("/api/v1/refresh/economy-history/status"), { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((st) => {
        if (st?.status) setEconomyResyncState(st);
      })
      .catch(() => {});

    const handleGlobalRefresh = () => {
      fetchDashboardData(false);
    };
    window.addEventListener("macro-nowcast-global-refresh", handleGlobalRefresh);
    return () => window.removeEventListener("macro-nowcast-global-refresh", handleGlobalRefresh);
  }, []);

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
            fetchDashboardData(false);
          }
        }
      } catch {
        // Ignore transient poll errors while resync continues on backend
      }
    }, 2500);
    return () => clearInterval(timer);
  }, [economyResyncState.status]);

  const handleTriggerEconomyResync = async () => {
    setShowEconomyConfirm(false);
    setEconomyResyncState({
      status: "RUNNING",
      stage: "initializing",
      progress_pct: 2,
      message: "Starting Economy Historical Data Resync...",
    });
    try {
      const res = await fetch(getApiUrl("/api/v1/refresh/economy-history"), {
        method: "POST",
      });
      if (res.ok) {
        const st = await res.json();
        setEconomyResyncState(st);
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

  // Baseline values synchronized across Executive Summary, Regime Snapshot, and 42 Macro Live Engine
  const rawMonthlyQuad = String(
    execData?.kpi_1_us_quad?.active_quad || regime?.us_monthly_quad || "SYNCING"
  )
    .toUpperCase()
    .replace("QUAD ", "QUAD_");
  const monthlyQuad = rawMonthlyQuad;
  const quarterlyQuad = String(
    regime?.us_quarterly_quad || execData?.kpi_1_us_quad?.active_quad || "SYNCING"
  )
    .toUpperCase()
    .replace("QUAD ", "QUAD_");

  const quadDeltaLabel =
    monthlyQuad === "QUAD_1"
      ? "ΔG+ ΔI-"
      : monthlyQuad === "QUAD_2"
        ? "ΔG+ ΔI+"
        : monthlyQuad === "QUAD_3"
          ? "ΔG- ΔI+"
          : "ΔG- ΔI-";

  const quadDeltaColor =
    monthlyQuad === "QUAD_1" || monthlyQuad === "QUAD_2"
      ? "text-emerald-400"
      : monthlyQuad === "QUAD_3"
        ? "text-amber-400"
        : "text-rose-400";

  const gridRegime =
    execData?.kpi_2_grid_regime?.primary_regime ||
    quantSignals?.market_grid?.prevailing_regime ||
    regime?.grid_regime ||
    "DEFLATION";

  const execConfirmingShares = execData?.kpi_2_grid_regime?.confirming_shares_pct;
  const quantShares = quantSignals?.market_grid?.regime_shares;
  const gridShares = execConfirmingShares
    ? {
      goldilocks_pct: Number(execConfirmingShares.GOLDILOCKS ?? 14.6),
      reflation_pct: Number(execConfirmingShares.REFLATION ?? 16.7),
      inflation_pct: Number(execConfirmingShares.INFLATION ?? 31.2),
      deflation_pct: Number(execConfirmingShares.DEFLATION ?? 37.5),
    }
    : quantShares
      ? {
        goldilocks_pct: Number(((quantShares.GOLDILOCKS ?? 0.146) * 100).toFixed(1)),
        reflation_pct: Number(((quantShares.REFLATION ?? 0.167) * 100).toFixed(1)),
        inflation_pct: Number(((quantShares.INFLATION ?? 0.312) * 100).toFixed(1)),
        deflation_pct: Number(((quantShares.DEFLATION ?? 0.375) * 100).toFixed(1)),
      }
      : {
        goldilocks_pct: 14.6,
        reflation_pct: 16.7,
        inflation_pct: 31.2,
        deflation_pct: 37.5,
      };

  const netLiquidityBn =
    execData?.kpi_4_us_net_liquidity?.net_liquidity_usd_bn ??
    liquidity?.net_liquidity_usd_bn ??
    regime?.net_liquidity_usd_bn ??
    6150.4;
  const netLiq4wImpulse =
    execData?.kpi_4_us_net_liquidity?.rates_of_change?.roc_4w_pct ??
    liquidity?.rates_of_change?.roc_4w_pct ??
    1.8;
  const globalTap =
    execData?.kpi_4_us_net_liquidity?.global_liquidity_tap ??
    liquidity?.global_liquidity_tap ??
    null;

  // KISS weights synchronized with live 42 Macro KISS-Lite (0% Crypto) or Standard KISS Portfolio
  const liveKissExp =
    summaryKissMode === "lite"
      ? (execData?.card_a_kiss_lite_portfolio?.actual_exposures_pct || execData?.card_a_kiss_portfolio?.actual_exposures_pct)
      : execData?.card_a_kiss_portfolio?.actual_exposures_pct;
  const kissAlloc = liveKissExp
    ? {
        spy_equities_pct: Number(liveKissExp.VT ?? liveKissExp.SPY ?? 0),
        gld_gold_pct: Number(liveKissExp.GLDM ?? liveKissExp.GLD ?? 0),
        ibit_bitcoin_pct: Number(liveKissExp.FBTC ?? liveKissExp.IBIT ?? 0),
        usfr_tbil_cash_pct: Number(liveKissExp.USFR ?? 100),
      }
    : quantSignals?.portfolios?.kiss_model || {
        spy_equities_pct: 0.0,
        gld_gold_pct: 0.0,
        ibit_bitcoin_pct: 0.0,
        usfr_tbil_cash_pct: 100.0,
      };

  // Option Overlay
  const kspyOverlay = quantSignals?.risk_ranges?.kspy_overlay_regime || "PUT_SPREAD_COLLAR";
  const kspyDesc =
    quantSignals?.risk_ranges?.kspy_overlay_description ||
    "Near top of Risk Range in Bullish Trend: Sell OTM Call to finance 1x2 OTM Put Spread (zero-cost downside protection).";

  return (
    <div className="space-y-8 animate-in fade-in duration-300">
      {/* 1. TOP KPI BANNER */}
      <div className="bg-[#0e1626]/90 border border-slate-800 rounded-2xl p-6 shadow-2xl relative overflow-hidden backdrop-blur-md">
        <div className="absolute top-0 right-0 -mr-24 -mt-24 w-96 h-96 rounded-full bg-cyan-600/10 blur-3xl pointer-events-none" />
        <div className="absolute bottom-0 left-0 -ml-24 -mb-24 w-96 h-96 rounded-full bg-indigo-600/10 blur-3xl pointer-events-none" />

        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-6 relative z-10">
          {/* KPI 1: Current US & Global Quad */}
          <div className="border-b md:border-b-0 md:border-r border-slate-800/80 pr-4 pb-4 md:pb-0 space-y-1">
            <div className="flex items-center gap-1.5 text-xs font-mono text-cyan-400 font-semibold uppercase tracking-wider">
              <Compass className="h-4 w-4" />
              <span>US &amp; GLOBAL QUADS</span>
            </div>
            <div className="flex items-baseline gap-2 pt-1">
              <span className="text-base font-black font-mono text-slate-100">{monthlyQuad.replace("_", " ")}</span>
              <span className="text-xs font-mono px-2 py-0.5 rounded bg-emerald-950/80 text-emerald-400 border border-emerald-800 font-bold">
                MONTHLY
              </span>
            </div>
            <div className="text-xs font-mono text-slate-400 flex items-center justify-between pt-1">
              <span>Quarterly: <strong>{quarterlyQuad.replace("_", " ")}</strong></span>
              <span className={`${quadDeltaColor} font-semibold`}>{quadDeltaLabel}</span>
            </div>
          </div>

          {/* KPI 2: 42 Macro GRID Score Bar */}
          <div className="border-b md:border-b-0 md:border-r border-slate-800/80 pr-4 pb-4 md:pb-0 space-y-2">
            <div className="flex items-center justify-between text-xs font-mono">
              <span className="text-cyan-400 font-semibold uppercase tracking-wider flex items-center gap-1">
                <BarChart3 className="h-4 w-4" />
                <span>42 MACRO GRID</span>
              </span>
              <span
                className={`text-xs font-bold font-mono ${gridRegime.includes("DEFLATION") || gridRegime.includes("INFLATION")
                    ? "text-amber-400"
                    : "text-emerald-400"
                  }`}
              >
                {gridRegime}
              </span>
            </div>
            <div className="w-full bg-slate-900 rounded-full h-2.5 flex overflow-hidden border border-slate-800">
              <div
                style={{ width: `${gridShares.goldilocks_pct}%` }}
                className="bg-cyan-400 h-full"
                title={`Goldilocks: ${gridShares.goldilocks_pct}%`}
              />
              <div
                style={{ width: `${gridShares.reflation_pct}%` }}
                className="bg-emerald-500 h-full"
                title={`Reflation: ${gridShares.reflation_pct}%`}
              />
              <div
                style={{ width: `${gridShares.inflation_pct}%` }}
                className="bg-amber-500 h-full"
                title={`Inflation: ${gridShares.inflation_pct}%`}
              />
              <div
                style={{ width: `${gridShares.deflation_pct}%` }}
                className="bg-rose-500 h-full"
                title={`Deflation: ${gridShares.deflation_pct}%`}
              />
            </div>
            <div className="flex items-center justify-between text-xs font-mono text-slate-400">
              <span>Gold: {gridShares.goldilocks_pct}%</span>
              <span>Refl: {gridShares.reflation_pct}%</span>
              <span>Infl: {gridShares.inflation_pct}%</span>
              <span>Defl: {gridShares.deflation_pct}%</span>
            </div>
          </div>

          {/* KPI 4: US Net Liquidity ($Bn & 4W Impulse) */}
          <div className="border-b md:border-b-0 md:border-r border-slate-800/80 pr-4 pb-4 md:pb-0 space-y-1">
            <div className="flex items-center gap-1.5 text-xs font-mono text-cyan-400 font-semibold uppercase tracking-wider">
              <DollarSign className="h-4 w-4" />
              <span>US NET LIQUIDITY</span>
            </div>
            <div className="flex items-baseline gap-2 pt-1">
              <span className="text-base font-black font-mono text-emerald-400">
                ${netLiquidityBn.toLocaleString()}B
              </span>
            </div>
            <div className="text-xs font-mono text-slate-400 flex items-center gap-1 pt-0.5">
              <TrendingUp className="h-3 w-3 text-emerald-400" />
              <span>4W Impulse: </span>
              <span className={Number(netLiq4wImpulse) >= 0 ? "text-emerald-400 font-bold" : "text-rose-400 font-bold"}>
                {Number(netLiq4wImpulse) >= 0 ? "+" : ""}{netLiq4wImpulse}%
              </span>
            </div>
          </div>

          {/* KPI 5: 3Fourteen MOVE vs. VIX Co-Signer Status */}
          <div className="space-y-1">
            <div className="flex items-center gap-1.5 text-xs font-mono text-cyan-400 font-semibold uppercase tracking-wider">
              <Activity className="h-4 w-4" />
              <span>MOVE / VIX CO-SIGNER</span>
            </div>
            <div className="flex items-baseline gap-2 pt-1">
              <span className="text-sm font-bold font-mono text-emerald-300 px-2 py-0.5 rounded bg-emerald-950/80 border border-emerald-800/80">
                {execData?.kpi_5_move_vix_cosigner?.cosigner_state || "BULLISH CO-SIGN"}
              </span>
            </div>
            <div className="text-xs font-mono text-slate-400 pt-1">
              MOVE: <strong className="text-slate-200">{execData?.kpi_5_move_vix_cosigner?.move_index ?? 94.2}</strong> ({execData?.kpi_5_move_vix_cosigner?.move_1y_pct ?? 25}th pct) &bull; VIX:{" "}
              <strong className="text-slate-200">{execData?.kpi_5_move_vix_cosigner?.vix_index ?? 15.8}</strong>
            </div>
          </div>
        </div>

        {/* 4-PILL ZULAUF GLOBAL LIQUIDITY TAP BAR */}
        {globalTap && (
          <div className="relative z-10 mt-4 pt-3 border-t border-slate-800/80 space-y-1.5">
            <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] font-mono">
              <span className="text-cyan-400 font-bold uppercase tracking-wider">
                <MetricTip term="GLOBAL LIQUIDITY TAP">Global Liquidity Tap (Zulauf 4-Pillar Flow)</MetricTip>
              </span>
              <span
                className={`font-bold ${
                  globalTap.tap_tone === "rose"
                    ? "text-rose-400"
                    : globalTap.tap_tone === "amber"
                      ? "text-amber-300"
                      : "text-emerald-400"
                }`}
              >
                {String(globalTap.tap_status || "").replace(/_/g, " ")}
              </span>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2 text-xs font-mono">
              <div className="p-2 rounded-lg bg-slate-950/80 border border-slate-800 min-w-0">
                <div className="text-[10px] text-slate-400">
                  <MetricTip term="NET LIQUIDITY">1. US Net Liq</MetricTip>
                </div>
                <div className="text-xs font-bold text-white whitespace-normal break-words">
                  ${Number(globalTap.us_net_liq?.net_liquidity_bn ?? netLiquidityBn).toLocaleString()}B{" "}
                  <span className={Number(globalTap.us_net_liq?.roc_4w_pct ?? 0) >= 0 ? "text-emerald-400" : "text-rose-400"}>
                    ({Number(globalTap.us_net_liq?.roc_4w_pct ?? 0) >= 0 ? "+" : ""}
                    {globalTap.us_net_liq?.roc_4w_pct ?? netLiq4wImpulse}% 4W)
                  </span>
                </div>
              </div>
              <div className="p-2 rounded-lg bg-slate-950/80 border border-slate-800 min-w-0">
                <div className="text-[10px] text-slate-400">
                  <MetricTip term="2Y VS FED FUNDS">2. 2Y vs. Fed Funds</MetricTip>
                </div>
                <div
                  className={`text-xs font-bold whitespace-normal break-words ${
                    globalTap.two_year_vs_fed_funds?.tone === "rose"
                      ? "text-rose-400"
                      : globalTap.two_year_vs_fed_funds?.tone === "amber"
                        ? "text-amber-300"
                        : "text-slate-200"
                  }`}
                >
                  {globalTap.two_year_vs_fed_funds?.label || "—"}
                </div>
              </div>
              <div className="p-2 rounded-lg bg-slate-950/80 border border-slate-800 min-w-0">
                <div className="text-[10px] text-slate-400">
                  <MetricTip term="YEN CARRY TAP">3. Yen Carry Tap</MetricTip>
                </div>
                <div
                  className={`text-xs font-bold whitespace-normal break-words ${
                    globalTap.yen_carry_tap?.tone === "rose"
                      ? "text-rose-400"
                      : globalTap.yen_carry_tap?.tone === "amber"
                        ? "text-amber-300"
                        : "text-emerald-400"
                  }`}
                >
                  USD/JPY {Number(globalTap.yen_carry_tap?.chg_20d_pct ?? 0) >= 0 ? "+" : ""}
                  {globalTap.yen_carry_tap?.chg_20d_pct ?? 0}% (20d) &bull; {globalTap.yen_carry_tap?.label || "Carry Open"}
                </div>
              </div>
              <div className="p-2 rounded-lg bg-slate-950/80 border border-slate-800 min-w-0">
                <div className="text-[10px] text-slate-400">
                  <MetricTip term="HY CREDIT STRESS">4. HY Credit Stress</MetricTip>
                </div>
                <div
                  className={`text-xs font-bold whitespace-normal break-words ${
                    globalTap.hy_credit_stress?.tone === "rose"
                      ? "text-rose-400"
                      : globalTap.hy_credit_stress?.tone === "amber"
                        ? "text-amber-300"
                        : "text-emerald-400"
                  }`}
                >
                  OAS {globalTap.hy_credit_stress?.hy_oas_pct ?? "—"}% ({Number(globalTap.hy_credit_stress?.chg_20d_bps ?? 0) >= 0 ? "+" : ""}
                  {globalTap.hy_credit_stress?.chg_20d_bps ?? 0} bps) &bull; {globalTap.hy_credit_stress?.label || "Calm"}
                </div>
              </div>
            </div>
          </div>
        )}

        {/* MODULE 1 • FUNDING PLUMBING & RISK-OFF CIRCUIT BREAKER */}
        {execData && (() => {
          const fp = execData.funding_plumbing;
          const cb = execData.early_risk_off_circuit_breaker || fp?.early_risk_off_circuit_breaker;
          const cbStatus = String(cb?.status || "DATA_UNAVAILABLE").toUpperCase();
          const cbTone =
            cbStatus === "RED"
              ? "bg-rose-950/80 border-rose-600 text-rose-300"
              : cbStatus === "AMBER"
                ? "bg-amber-950/80 border-amber-600 text-amber-300"
                : cbStatus === "GREEN"
                  ? "bg-emerald-950/80 border-emerald-600 text-emerald-300"
                  : "bg-slate-900 border-slate-700 text-slate-400";

          const sofrIorb = fp?.repo_stress?.sofr_iorb_bps;
          const sofrMa5 = fp?.repo_stress?.sofr_iorb_5d_ma_bps;
          const resGdp = fp?.bank_reserves_lclor?.reserves_to_gdp_pct;
          const lclorThresh = fp?.bank_reserves_lclor?.lclor_threshold_pct;
          const hyChg20 = fp?.credit_spread_velocity?.hy_oas_chg_20d_bps;
          const hyOas = fp?.credit_spread_velocity?.hy_oas_bps;
          const igOas = fp?.credit_spread_velocity?.ig_oas_bps;
          const imp13 = fp?.private_credit_impulse?.credit_impulse_13w;
          const imp26 = fp?.private_credit_impulse?.credit_impulse_26w;
          const totYoy = fp?.private_credit_impulse?.totbkcr_yoy_pct;
          const gci = fp?.global_credit_impulse;
          const chinaBisImp = gci?.china_bis_impulse;
          const euroBisImp = gci?.eurozone_bis_impulse;
          const globalCycleBias = String(gci?.global_cycle_bias || "DATA_UNAVAILABLE").toUpperCase();
          const vixRatio = fp?.vol_term_structure?.vix9d_vix_ratio;
          const cftcExtremes = execData.cftc_extremes_count;

          return (
            <div className="relative z-10 mt-4 pt-3 border-t border-slate-800/80 space-y-3 font-mono">
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                <div className="flex flex-wrap items-center gap-2 text-slate-300">
                  <ShieldAlert className="h-3.5 w-3.5 text-cyan-400" />
                  <span className="font-bold text-cyan-300 tracking-wide">
                    MODULE 1 &bull; FUNDING PLUMBING &amp; RISK-OFF CIRCUIT BREAKER
                  </span>
                  <MetricTip term="CIRCUIT BREAKER">
                    <span className={`px-2 py-0.5 rounded border font-bold ${cbTone}`}>
                      {cb?.label || cbStatus}
                    </span>
                  </MetricTip>
                  <span className="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-slate-300">
                    CFTC 156w Extremes:{" "}
                    <strong className="text-cyan-300">
                      {cftcExtremes !== null && cftcExtremes !== undefined ? cftcExtremes : "DATA_UNAVAILABLE"}
                    </strong>
                  </span>
                  {vixRatio !== null && vixRatio !== undefined && (
                    <span className="text-slate-400">
                      VIX9D/VIX: <strong className={Number(vixRatio) >= 1.0 ? "text-amber-300" : "text-slate-200"}>{Number(vixRatio).toFixed(3)}x</strong>
                    </span>
                  )}
                </div>
                <Link href="/liquidity-allocation" className="text-cyan-400 hover:text-cyan-300 font-semibold flex items-center gap-1">
                  <span>Inspect Plumbing</span>
                  <ChevronRight className="h-3.5 w-3.5" />
                </Link>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
                <div className="p-2.5 rounded-lg bg-slate-950/80 border border-slate-800 min-w-0">
                  <div className="text-[10px] text-slate-400">
                    <MetricTip term="SOFR-IORB">1. SOFR &minus; IORB Spread</MetricTip>
                  </div>
                  <div
                    className={`text-sm font-bold ${
                      sofrIorb === null || sofrIorb === undefined
                        ? "text-slate-400"
                        : Number(sofrIorb) >= 15
                          ? "text-rose-400"
                          : Number(sofrIorb) >= 5
                            ? "text-amber-300"
                            : "text-emerald-400"
                    }`}
                  >
                    {sofrIorb !== null && sofrIorb !== undefined
                      ? `${Number(sofrIorb) > 0 ? "+" : ""}${Number(sofrIorb).toFixed(1)} bps`
                      : "DATA_UNAVAILABLE"}
                  </div>
                  <div className="text-[10px] text-slate-400 mt-0.5">
                    5D MA: {sofrMa5 !== null && sofrMa5 !== undefined ? `${Number(sofrMa5) > 0 ? "+" : ""}${Number(sofrMa5).toFixed(1)} bps` : "DATA_UNAVAILABLE"} &bull; {fp?.repo_stress?.status || "DATA_UNAVAILABLE"}
                  </div>
                </div>

                <div className="p-2.5 rounded-lg bg-slate-950/80 border border-slate-800 min-w-0">
                  <div className="text-[10px] text-slate-400">
                    <MetricTip term="RESERVES / GDP">2. Bank Reserves / GDP</MetricTip>
                  </div>
                  <div
                    className={`text-sm font-bold ${
                      resGdp === null || resGdp === undefined
                        ? "text-slate-400"
                        : Number(resGdp) < 9.0
                          ? "text-rose-400"
                          : Number(resGdp) < 10.5
                            ? "text-amber-300"
                            : "text-emerald-400"
                    }`}
                  >
                    {resGdp !== null && resGdp !== undefined ? `${Number(resGdp).toFixed(2)}%` : "DATA_UNAVAILABLE"}
                  </div>
                  <div className="text-[10px] text-slate-400 mt-0.5">
                    <MetricTip term="LCLOR">LCLoR</MetricTip>: {lclorThresh !== null && lclorThresh !== undefined ? `${Number(lclorThresh).toFixed(1)}%` : "DATA_UNAVAILABLE"} &bull; {fp?.bank_reserves_lclor?.status || "DATA_UNAVAILABLE"}
                  </div>
                </div>

                <div className="p-2.5 rounded-lg bg-slate-950/80 border border-slate-800 min-w-0">
                  <div className="text-[10px] text-slate-400">
                    <MetricTip term="HY OAS 20D">3. HY OAS 20D &Delta;</MetricTip>
                  </div>
                  <div
                    className={`text-sm font-bold ${
                      hyChg20 === null || hyChg20 === undefined
                        ? "text-slate-400"
                        : Number(hyChg20) >= 50
                          ? "text-rose-400"
                          : Number(hyChg20) >= 20
                            ? "text-amber-300"
                            : "text-emerald-400"
                    }`}
                  >
                    {hyChg20 !== null && hyChg20 !== undefined
                      ? `${Number(hyChg20) > 0 ? "+" : ""}${Number(hyChg20).toFixed(1)} bps`
                      : "DATA_UNAVAILABLE"}
                  </div>
                  <div className="text-[10px] text-slate-400 mt-0.5">
                    HY {hyOas !== null && hyOas !== undefined ? `${Number(hyOas).toFixed(0)}` : "DATA_UNAVAILABLE"} / IG {igOas !== null && igOas !== undefined ? `${Number(igOas).toFixed(0)} bps` : "DATA_UNAVAILABLE"} &bull; {fp?.credit_spread_velocity?.status || "DATA_UNAVAILABLE"}
                  </div>
                </div>

                <div className="p-2.5 rounded-lg bg-slate-950/80 border border-slate-800 min-w-0">
                  <div className="text-[10px] text-slate-400">
                    <MetricTip term="CREDIT IMPULSE">4. Private Credit Impulse (13W)</MetricTip>
                  </div>
                  <div
                    className={`text-sm font-bold ${
                      imp13 === null || imp13 === undefined
                        ? "text-slate-400"
                        : Number(imp13) < -0.5
                          ? "text-rose-400"
                          : Number(imp13) < 0
                            ? "text-amber-300"
                            : "text-emerald-400"
                    }`}
                  >
                    {imp13 !== null && imp13 !== undefined
                      ? `${Number(imp13) > 0 ? "+" : ""}${Number(imp13).toFixed(2)}%`
                      : "DATA_UNAVAILABLE"}
                  </div>
                  <div className="text-[10px] text-slate-400 mt-0.5">
                    26W {imp26 !== null && imp26 !== undefined ? `${Number(imp26) > 0 ? "+" : ""}${Number(imp26).toFixed(2)}%` : "DATA_UNAVAILABLE"} &bull; YoY {totYoy !== null && totYoy !== undefined ? `${Number(totYoy).toFixed(2)}%` : "DATA_UNAVAILABLE"}
                  </div>
                  <div className="mt-1.5 pt-1 border-t border-slate-800/80 flex flex-wrap items-center gap-1.5 text-[10px]">
                    <span className="px-1.5 py-0.5 rounded bg-slate-900 border border-slate-800 text-slate-300">
                      <MetricTip term="CHINA CREDIT IMPULSE">CN BIS</MetricTip>:{" "}
                      <strong
                        className={
                          chinaBisImp === null || chinaBisImp === undefined
                            ? "text-slate-400"
                            : Number(chinaBisImp) > 0.25
                              ? "text-emerald-400"
                              : Number(chinaBisImp) < -0.25
                                ? "text-rose-400"
                                : "text-amber-300"
                        }
                      >
                        {chinaBisImp !== null && chinaBisImp !== undefined
                          ? `${Number(chinaBisImp) > 0 ? "+" : ""}${Number(chinaBisImp).toFixed(2)}pp`
                          : "DATA_UNAVAILABLE"}
                      </strong>
                    </span>
                    <span className="px-1.5 py-0.5 rounded bg-slate-900 border border-slate-800 text-slate-300">
                      <MetricTip term="EUROZONE CREDIT IMPULSE">EZ BIS</MetricTip>:{" "}
                      <strong
                        className={
                          euroBisImp === null || euroBisImp === undefined
                            ? "text-slate-400"
                            : Number(euroBisImp) > 0.25
                              ? "text-emerald-400"
                              : Number(euroBisImp) < -0.25
                                ? "text-rose-400"
                                : "text-amber-300"
                        }
                      >
                        {euroBisImp !== null && euroBisImp !== undefined
                          ? `${Number(euroBisImp) > 0 ? "+" : ""}${Number(euroBisImp).toFixed(2)}pp`
                          : "DATA_UNAVAILABLE"}
                      </strong>
                    </span>
                    <span
                      className={`px-1.5 py-0.5 rounded border font-semibold ${
                        globalCycleBias === "EXPANSION"
                          ? "bg-emerald-950/60 border-emerald-700/60 text-emerald-300"
                          : globalCycleBias === "CONTRACTION"
                            ? "bg-rose-950/60 border-rose-700/60 text-rose-300"
                            : globalCycleBias === "MIXED"
                              ? "bg-amber-950/60 border-amber-700/60 text-amber-300"
                              : "bg-slate-900 border-slate-700 text-slate-400"
                      }`}
                    >
                      {globalCycleBias}
                    </span>
                  </div>
                </div>
              </div>

              <div className="p-2.5 rounded-lg bg-slate-950/70 border border-slate-800/90 text-xs space-y-1">
                {cb?.triggers_fired && cb.triggers_fired.length > 0 && (
                  <div className="text-amber-300 font-semibold">
                    Active Triggers: {cb.triggers_fired.join(" | ")}
                  </div>
                )}
                <div className="text-slate-300">
                  {cb?.summary || "DATA_UNAVAILABLE"}
                </div>
                <div className="text-cyan-300">
                  <strong>Actionable Verdict:</strong>{" "}
                  <span className="text-slate-200 font-normal">{cb?.actionable_verdict || "DATA_UNAVAILABLE"}</span>
                </div>
                <div className="text-emerald-300">
                  <strong>Next Trade Advisor:</strong>{" "}
                  <span className="text-slate-200 font-normal">{cb?.next_trade_advisor || "DATA_UNAVAILABLE"}</span>
                </div>
              </div>
            </div>
          );
        })()}

        {/* PROMETHEUS DAILY FCTI & SYSTEMATIC SIGNALS STRIP */}
        {execData?.prometheus_signals && (() => {
          const ps = execData.prometheus_signals;
          const liqState = String(ps.liquidity_state || "NEUTRAL").toUpperCase();
          const fctiZ = Number(ps.fcti_z ?? 0);
          return (
            <div className="relative z-10 mt-4 pt-3 border-t border-slate-800/80 flex flex-wrap items-center justify-between gap-2 text-xs font-mono">
              <div className="flex flex-wrap items-center gap-2 text-slate-300">
                <span className="flex items-center gap-1.5 text-amber-400 font-bold">
                  <Activity className="h-3.5 w-3.5" />
                  PROMETHEUS DAILY FCTI:
                </span>
                <span
                  className={`px-2 py-0.5 rounded border font-bold ${
                    liqState === "TIGHTENING"
                      ? "bg-rose-950/70 border-rose-700 text-rose-300"
                      : liqState === "EASING"
                        ? "bg-emerald-950/70 border-emerald-700 text-emerald-300"
                        : "bg-slate-900 border-slate-700 text-cyan-300"
                  }`}
                >
                  {fctiZ >= 0 ? "+" : ""}{fctiZ.toFixed(2)}σ &bull; {liqState}
                </span>
                <span className="text-slate-400">
                  8-Regime: <strong className="text-slate-200">{ps.compressed_5_regime || ps.dominant_8_regime}</strong>
                </span>
                {ps.derisk_triggered && (
                  <span className="px-2 py-0.5 rounded bg-rose-950/80 border border-rose-700 text-rose-300 font-bold">
                    SYSTEMATIC DE-RISK WARNING (Net β {Number(ps.net_equity_beta ?? 0).toFixed(2)})
                  </span>
                )}
              </div>
              <Link href="/liquidity-allocation" className="text-amber-300 hover:text-amber-200 font-semibold flex items-center gap-1">
                <span>Systematic Portfolio</span>
                <ChevronRight className="h-3.5 w-3.5" />
              </Link>
            </div>
          );
        })()}

        {/* VP MACRO RISK CROSS-CHECK PILL STRIP */}
        {vpRadar?.macro_risk && (
          <div className="relative z-10 mt-4 pt-3 border-t border-slate-800/80 flex flex-wrap items-center justify-between gap-2 text-xs font-mono">
            <div className="flex flex-wrap items-center gap-2.5 text-slate-300">
              <span className="flex items-center gap-1.5 text-cyan-400 font-bold">
                <Radar className="h-3.5 w-3.5" />
                VP REGIME CROSS-CHECK:
              </span>
              <span className="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 font-bold text-white">
                Macro Risk {Number(vpRadar.macro_risk.score).toFixed(1)}/100 ({String(vpRadar.macro_risk.regime).replace("_", " ")})
              </span>
              <span>
                Mehrling: <strong className="text-cyan-300">{vpRadar.liquidity?.mehrling_multiplier}σ</strong>
              </span>
              <span>&bull;</span>
              <span>
                BIS BCFI: <strong className="text-emerald-300">{vpRadar.liquidity?.bcfi?.bcfi_easing_pct}% Easing</strong>
              </span>
              {vpRadar.breadth_squeeze?.narrow_breadth_warning && (
                <span className="px-2 py-0.5 rounded bg-amber-950/70 border border-amber-700 text-amber-300 font-bold">
                  NARROW BREADTH ALERT
                </span>
              )}
            </div>
            <Link href="/vp-radar" className="text-cyan-400 hover:text-cyan-300 font-semibold flex items-center gap-1">
              <span>Inspect VP Radar</span>
              <ChevronRight className="h-3.5 w-3.5" />
            </Link>
          </div>
        )}
      </div>

      {/* 2. LIVE ALLOCATION SHOWDOWN (KISS vs. 3FOURTEEN RAA vs. KSPY OPTION OVERLAY) */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* Card A: 42 Macro KISS 60/30/10 Model */}
        <div className="p-6 rounded-2xl bg-[#0c121e] border border-slate-800 hover:border-cyan-500/30 transition shadow-xl space-y-4">
          <div className="flex items-center justify-between border-b border-slate-800/80 pb-3">
            <div className="flex items-center gap-2">
              <div className="p-2 rounded-lg bg-cyan-950/80 border border-cyan-800/40 text-cyan-400">
                <PieChart className="h-4 w-4" />
              </div>
              <div>
                <h3 className="text-base font-mono font-bold text-slate-100">
                  {summaryKissMode === "lite" ? "KISS-LITE 65/35 MODEL" : "KISS 60/30/10 MODEL"}
                </h3>
                <p className="text-xs font-mono text-slate-400">
                  {summaryKissMode === "lite" ? "Crypto-Free IBKR Sleeve (0% BTC)" : "Standard Vol-Targeted & VAMS-Scaled"}
                </p>
              </div>
            </div>
            <div className="flex items-center gap-1 text-[10px] font-mono">
              <button
                type="button"
                onClick={() => setSummaryKissMode("lite")}
                className={`px-2 py-0.5 rounded border transition ${summaryKissMode === "lite" ? "bg-cyan-600 text-white border-cyan-500" : "bg-slate-900 text-slate-400 border-slate-700"}`}
              >
                Lite
              </button>
              <button
                type="button"
                onClick={() => setSummaryKissMode("standard")}
                className={`px-2 py-0.5 rounded border transition ${summaryKissMode === "standard" ? "bg-blue-600 text-white border-blue-500" : "bg-slate-900 text-slate-400 border-slate-700"}`}
              >
                Std
              </button>
            </div>
          </div>

          {/* Allocation Weights */}
          <div className="space-y-3 font-mono text-sm">
            <div>
              <div className="flex justify-between text-slate-300 mb-1">
                <span className="font-semibold text-cyan-400">$VT (Global Equities)</span>
                <span>{kissAlloc.spy_equities_pct}% (Max: {summaryKissMode === "lite" ? "65%" : "60%"})</span>
              </div>
              <div className="w-full bg-slate-900 rounded-full h-2 overflow-hidden border border-slate-800">
                <div className="bg-cyan-500 h-full rounded-full" style={{ width: `${kissAlloc.spy_equities_pct}%` }} />
              </div>
            </div>

            <div>
              <div className="flex justify-between text-slate-300 mb-1">
                <span className="font-semibold text-amber-400">$GLDM (Physical Gold)</span>
                <span>{kissAlloc.gld_gold_pct}% (Max: {summaryKissMode === "lite" ? "35%" : "30%"})</span>
              </div>
              <div className="w-full bg-slate-900 rounded-full h-2 overflow-hidden border border-slate-800">
                <div className="bg-amber-500 h-full rounded-full" style={{ width: `${kissAlloc.gld_gold_pct}%` }} />
              </div>
            </div>

            <div>
              <div className="flex justify-between text-slate-300 mb-1">
                <span className="font-semibold text-indigo-400">$FBTC (Bitcoin Digital Gold)</span>
                <span>{kissAlloc.ibit_bitcoin_pct}% (Max: {summaryKissMode === "lite" ? "0%" : "10%"})</span>
              </div>
              <div className="w-full bg-slate-900 rounded-full h-2 overflow-hidden border border-slate-800">
                <div className="bg-indigo-500 h-full rounded-full" style={{ width: `${kissAlloc.ibit_bitcoin_pct}%` }} />
              </div>
            </div>

            <div>
              <div className="flex justify-between text-slate-300 mb-1">
                <span className="font-semibold text-emerald-400">$USFR / $TBIL (Cash Reserve)</span>
                <span>{kissAlloc.usfr_tbil_cash_pct}% (Tactical Buffer)</span>
              </div>
              <div className="w-full bg-slate-900 rounded-full h-2 overflow-hidden border border-slate-800">
                <div className="bg-emerald-500 h-full rounded-full" style={{ width: `${kissAlloc.usfr_tbil_cash_pct}%` }} />
              </div>
            </div>
          </div>

          <div className="pt-2 text-xs font-mono text-slate-400 border-t border-slate-800/80">
            Systematic rule: VAMS momentum scaling scales risk assets; unallocated capital parks in ultra-short Treasuries.
          </div>
        </div>

        {/* Card B: 3Fourteen RAA Portfolio */}
        <div className="p-6 rounded-2xl bg-[#0c121e] border border-slate-800 hover:border-indigo-500/30 transition shadow-xl space-y-4">
          <div className="flex items-center justify-between border-b border-slate-800/80 pb-3">
            <div className="flex items-center gap-2">
              <div className="p-2 rounded-lg bg-indigo-950/80 border border-indigo-800/40 text-indigo-400">
                <Scale className="h-4 w-4" />
              </div>
              <div>
                <h3 className="text-base font-mono font-bold text-slate-100">3FOURTEEN RAA MODEL</h3>
                <p className="text-xs font-mono text-slate-400">Regime Adaptive Asset Allocation</p>
              </div>
            </div>
            <span className="text-xs font-mono px-2 py-0.5 rounded bg-indigo-950 text-indigo-400 border border-indigo-800">
              WARREN PIES
            </span>
          </div>

          <div className="space-y-3 font-mono text-sm">
            <div>
              <div className="flex justify-between text-slate-300 mb-1">
                <span className="font-semibold text-indigo-400">Equities Bucket</span>
                <span>{execData?.card_b_3fourteen_raa?.equities_pct ?? 41.0}%</span>
              </div>
              <div className="w-full bg-slate-900 rounded-full h-2 overflow-hidden border border-slate-800">
                <div className="bg-indigo-500 h-full rounded-full" style={{ width: `${execData?.card_b_3fourteen_raa?.equities_pct ?? 41.0}%` }} />
              </div>
              <p className="text-xs text-slate-400 mt-0.5">Tilt: High FCTE Quality &bull; Top: {(execData?.card_b_3fourteen_raa?.top_holdings || ["SPY", "PDBC", "GLDM"]).slice(0, 4).join(", ")}</p>
            </div>

            <div>
              <div className="flex justify-between text-slate-300 mb-1">
                <span className="font-semibold text-blue-400">Fixed Income Bucket</span>
                <span>{execData?.card_b_3fourteen_raa?.fixed_income_pct ?? 29.3}%</span>
              </div>
              <div className="w-full bg-slate-900 rounded-full h-2 overflow-hidden border border-slate-800">
                <div className="bg-blue-500 h-full rounded-full" style={{ width: `${execData?.card_b_3fourteen_raa?.fixed_income_pct ?? 29.3}%` }} />
              </div>
              <p className="text-xs text-slate-400 mt-0.5">Focus: Short-to-Intermediate durations ($SHY / $IEF / $SCHQ)</p>
            </div>

            <div>
              <div className="flex justify-between text-slate-300 mb-1">
                <span className="font-semibold text-amber-400">Alternatives &amp; Commodities</span>
                <span>{execData?.card_b_3fourteen_raa?.alternatives_pct ?? 29.7}%</span>
              </div>
              <div className="w-full bg-slate-900 rounded-full h-2 overflow-hidden border border-slate-800">
                <div className="bg-amber-500 h-full rounded-full" style={{ width: `${execData?.card_b_3fourteen_raa?.alternatives_pct ?? 29.7}%` }} />
              </div>
              <p className="text-xs text-slate-400 mt-0.5">Focus: Bullion ($GLDM), Commodities ($PDBC), Crypto ($IBIT)</p>
            </div>
          </div>

          <div className="pt-2 text-xs font-mono text-slate-400 border-t border-slate-800/80">
            RAA dynamically weights factors based on 2Y/10Y Fair Value modeling and speculative capitulation triggers.
          </div>
        </div>

        {/* Card C: Hedgeye KSPY Option Overlay */}
        <div className="p-6 rounded-2xl bg-[#0c121e] border border-slate-800 hover:border-cyan-500/30 transition shadow-xl space-y-4">
          <div className="flex items-center justify-between border-b border-slate-800/80 pb-3">
            <div className="flex items-center gap-2">
              <div className="p-2 rounded-lg bg-emerald-950/80 border border-emerald-800/40 text-emerald-400">
                <ShieldAlert className="h-4 w-4" />
              </div>
              <div>
                <h3 className="text-base font-mono font-bold text-slate-100">KSPY OPTION OVERLAY</h3>
                <p className="text-xs font-mono text-slate-400">Hedgeye Dynamic Collar Engine</p>
              </div>
            </div>
            <span className="text-xs font-mono px-2 py-0.5 rounded bg-emerald-950 text-emerald-400 border border-emerald-800 font-bold">
              ACTIVE
            </span>
          </div>

          <div className="p-3.5 rounded-xl bg-slate-900/80 border border-slate-800 space-y-2">
            <div className="text-xs font-mono text-slate-400 uppercase">Regime Designation:</div>
            <div className="text-base font-bold font-mono text-cyan-400 tracking-wide">
              {(execData?.card_c_kspy_option_overlay?.kspy_overlay_regime || kspyOverlay).replace(/_/g, " ")}
            </div>
            <p className="text-sm text-slate-300 font-mono leading-relaxed">
              {execData?.card_c_kspy_option_overlay?.plain_english_verdict || kspyDesc}
            </p>
          </div>

          <div className="grid grid-cols-3 gap-2 text-sm font-mono">
            <div className="p-2.5 rounded-lg bg-slate-900/60 border border-slate-800">
              <span className="text-slate-400 text-xs block">Put Wall</span>
              <strong className="text-slate-100">
                ${execData?.card_c_kspy_option_overlay?.put_wall_strike ? Number(execData.card_c_kspy_option_overlay.put_wall_strike).toFixed(1) : "540.0"}
              </strong>
            </div>
            <div className="p-2.5 rounded-lg bg-slate-900/60 border border-slate-800">
              <span className="text-slate-400 text-xs block">Gamma Flip</span>
              <strong className="text-slate-100">
                ${execData?.card_c_kspy_option_overlay?.gamma_flip_price ? Number(execData.card_c_kspy_option_overlay.gamma_flip_price).toFixed(1) : "581.0"}
              </strong>
            </div>
            <div className="p-2.5 rounded-lg bg-slate-900/60 border border-slate-800">
              <span className="text-slate-400 text-xs block">Call Wall</span>
              <strong className="text-slate-100">
                ${execData?.card_c_kspy_option_overlay?.call_wall_strike ? Number(execData.card_c_kspy_option_overlay.call_wall_strike).toFixed(1) : "595.0"}
              </strong>
            </div>
          </div>

          <div className="pt-2 text-xs font-mono text-slate-400 border-t border-slate-800/80">
            Net GEX: <strong className="text-cyan-400">{execData?.card_c_kspy_option_overlay?.net_gex_bn ? `${execData.card_c_kspy_option_overlay.net_gex_bn > 0 ? "+" : ""}${execData.card_c_kspy_option_overlay.net_gex_bn}B` : "+4.2B"}</strong> &bull; Systematic overlay finances zero-cost tail protection when S&amp;P 500 pushes into top of risk range.
          </div>
        </div>
      </div>

      {/* 3. CORE NOWCASTING & MODEL INTELLIGENCE */}
      <MacroNowcastCard />

      {/* 3B. GRANULAR LABOR WATERFALL & SERVICE-WEIGHTED PMI */}
      <LaborPmiScorecard />

      {/* 4. LATEST VERIFIED INTELLIGENCE FEED */}
      <div className="space-y-4">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Sparkles className="h-5 w-5 text-cyan-400" />
            <h2 className="text-base font-mono font-bold text-slate-100">
              LATEST VERIFIED INTELLIGENCE DELTAS
            </h2>
          </div>
          <Link
            href="/synthesis"
            className="text-sm font-mono text-cyan-400 hover:text-cyan-300 flex items-center gap-1 transition"
          >
            <span>Explore 4-Framework Synthesis Matrix</span>
            <ChevronRight className="h-3.5 w-3.5" />
          </Link>
        </div>
        <IntelligenceFeed
          deltas={deltas}
          onTriggerHoldingsSync={handleHoldingsSync}
          onTriggerCftcSync={handleCftcSync}
          isSyncing={isSyncingHoldings}
        />
      </div>

      {/* 5. 3FOURTEEN FCTE CORE 20 HOLDINGS */}
      <div className="space-y-4 pt-2">
        <FcteHoldingsTable />
      </div>

      {/* 6. ECONOMY HISTORICAL DATA RESYNC (BOTTOM CENTERED MAINTENANCE CONTROL) */}
      <div className="pt-4 pb-2 flex flex-col items-center justify-center text-center">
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
                  <span>
                    Resyncing Economy History ({economyResyncState.progress_pct ?? 0}%)...
                  </span>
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
              <span>
                {economyResyncState.message || "Economy historical data resync completed (Options Replay excluded)."}
              </span>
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
