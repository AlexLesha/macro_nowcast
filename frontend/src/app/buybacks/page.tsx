"use client";

import React, { useState, useEffect, useMemo, useCallback } from "react";
import {
  ResponsiveContainer,
  ComposedChart,
  LineChart,
  Line,
  Bar,
  Area,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
  ReferenceLine,
  Cell,
  Brush,
} from "recharts";
import {
  RefreshCw,
  Clock,
  Download,
  BarChart3,
  Globe,
  TrendingUp,
  Layers,
  Activity,
  Database,
  ArrowUpDown,
  Filter,
  CheckCircle2,
  AlertCircle,
} from "lucide-react";
import { getApiUrl } from "@/lib/api";
import { MetricTip } from "@/components/FinancialTooltip";
import { GlobalMacroRibbon } from "@/components/GlobalMacroRibbon";
import { SectionVerdictAdvisor } from "@/components/SectionVerdictAdvisor";

type RocMetricKey = "yoy_roc_pct" | "qoq_roc_pct" | "ttm_yoy_roc_pct";

const ROC_LABELS: Record<RocMetricKey, string> = {
  yoy_roc_pct: "YoY ROC %",
  qoq_roc_pct: "QoQ ROC %",
  ttm_yoy_roc_pct: "TTM YoY ROC %",
};

const DEFAULT_TOP4_SECTORS = [
  "Information Technology",
  "Financials",
  "Health Care",
  "Consumer Discretionary",
];

const SECTOR_COLORS: Record<string, string> = {
  "Information Technology": "#22d3ee",
  "Financials": "#10b981",
  "Health Care": "#f43f5e",
  "Consumer Discretionary": "#f59e0b",
  "Communication Services": "#a855f7",
  "Industrials": "#3b82f6",
  "Energy": "#fb923c",
  "Consumer Staples": "#84cc16",
  "Materials": "#14b8a6",
  "Utilities": "#eab308",
  "Real Estate": "#ec4899",
};

const COUNTRY_COLORS: Record<string, string> = {
  USA: "#22d3ee",
  JPN: "#f59e0b",
  GBR: "#10b981",
  EUR: "#a855f7",
  AUS: "#fb923c",
  CAN: "#f43f5e",
};

const COUNTRY_NAMES: Record<string, string> = {
  USA: "United States",
  JPN: "Japan",
  GBR: "United Kingdom",
  EUR: "Eurozone",
  AUS: "Australia",
  CAN: "Canada",
};

const PEER_COUNTRIES = ["JPN", "GBR", "EUR", "AUS", "CAN"];

function formatCountdown(targetIso?: string | null, nowMs?: number): string {
  if (!targetIso || !nowMs) return "—";
  const targetMs = new Date(targetIso).getTime();
  if (Number.isNaN(targetMs)) return "—";
  const diffSec = Math.max(0, Math.floor((targetMs - nowMs) / 1000));
  if (diffSec === 0) return "Due Now";
  const d = Math.floor(diffSec / 86400);
  const h = Math.floor((diffSec % 86400) / 3600);
  const m = Math.floor((diffSec % 3600) / 60);
  const s = diffSec % 60;
  if (d > 0) return `${d}d ${String(h).padStart(2, "0")}h ${String(m).padStart(2, "0")}m ${String(s).padStart(2, "0")}s`;
  return `${String(h).padStart(2, "0")}h ${String(m).padStart(2, "0")}m ${String(s).padStart(2, "0")}s`;
}

function fmtNum(v: any, decimals = 1, suffix = ""): string {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
  return `${Number(v).toFixed(decimals)}${suffix}`;
}

function fmtSigned(v: any, decimals = 1, suffix = "%"): string {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
  const n = Number(v);
  return `${n >= 0 ? "+" : ""}${n.toFixed(decimals)}${suffix}`;
}

function fmtUsdBn(v: any): string {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
  return `$${Number(v).toLocaleString(undefined, { minimumFractionDigits: 1, maximumFractionDigits: 1 })}B`;
}

function downloadCsv(filename: string, headers: string[], rows: Array<Array<string | number | null | undefined>>) {
  const escape = (val: string | number | null | undefined) => {
    if (val === null || val === undefined) return "";
    const s = String(val);
    if (s.includes(",") || s.includes('"') || s.includes("\n")) {
      return `"${s.replace(/"/g, '""')}"`;
    }
    return s;
  };
  const csvLines = [headers.join(","), ...rows.map((r) => r.map(escape).join(","))];
  const blob = new Blob([csvLines.join("\n")], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

const BuybackTooltip = ({ active, payload, label }: any) => {
  if (!active || !payload || !payload.length) return null;
  const row = payload[0]?.payload;
  return (
    <div className="bg-[#090d16]/95 border border-slate-700 rounded-lg p-3 shadow-2xl text-xs font-mono space-y-1.5 backdrop-blur-md max-w-xs">
      <div className="font-bold text-cyan-300 border-b border-slate-800 pb-1 flex items-center justify-between gap-4">
        <span>{label}</span>
        {row?.period_end && <span className="text-slate-400 font-normal">{row.period_end}</span>}
      </div>
      {row?.gross_buybacks_usd_bn !== undefined && (
        <div className="flex justify-between gap-4 text-slate-300">
          <span>Gross Buybacks:</span>
          <span className="font-bold text-white">{fmtUsdBn(row.gross_buybacks_usd_bn)}</span>
        </div>
      )}
      {row?.pct_of_spy_cap !== undefined && row?.pct_of_spy_cap !== null && (
        <div className="flex justify-between gap-4 text-slate-400">
          <span>TTM % of SPY Cap / GDP:</span>
          <span className="text-slate-200">{fmtNum(row.pct_of_spy_cap, 2, "%")} / {fmtNum(row.pct_of_country_gdp, 2, "%")}</span>
        </div>
      )}
      <div className="pt-1 border-t border-slate-800/80 space-y-1">
        {payload.map((entry: any, i: number) => {
          const val = entry.value;
          const name = String(entry.name || entry.dataKey || "");
          const isRate = name.includes("ROC") || name.includes("Yield") || name.includes("10Y") || SECTOR_COLORS[name] || COUNTRY_COLORS[name];
          const formatted =
            val === null || val === undefined
              ? "—"
              : name.includes("Indexed")
                ? `${Number(val).toFixed(1)}`
                : name.includes("10Y")
                  ? `${Number(val).toFixed(2)}%`
                  : isRate
                    ? fmtSigned(val, 1, "%")
                    : `$${Number(val).toFixed(2)}`;
          return (
            <div key={i} className="flex items-center justify-between gap-3">
              <span className="flex items-center gap-1.5 truncate" style={{ color: entry.color || "#cbd5e1" }}>
                <span className="h-2 w-2 rounded-full shrink-0" style={{ backgroundColor: entry.color || "#cbd5e1" }} />
                {name}
              </span>
              <span className="font-semibold text-slate-100">{formatted}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
};

export default function ShareBuybacksPage() {
  const [usMacroData, setUsMacroData] = useState<any>(null);
  const [usSectorsData, setUsSectorsData] = useState<any>(null);
  const [countriesData, setCountriesData] = useState<any>(null);
  const [refreshSchedule, setRefreshSchedule] = useState<any>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [triggeringRefresh, setTriggeringRefresh] = useState<boolean>(false);
  const [nowMs, setNowMs] = useState<number>(Date.now());

  // Interactive Page Controls
  const [activeTab, setActiveTab] = useState<"us" | "global">("us");
  const [rocMetric, setRocMetric] = useState<RocMetricKey>("yoy_roc_pct");
  const [startIdx, setStartIdx] = useState<number>(0);
  const [endIdx, setEndIdx] = useState<number>(999);
  const [priceIndexed, setPriceIndexed] = useState<boolean>(true);
  const [chartType1A, setChartType1A] = useState<"bar" | "area">("bar");
  const [showSpy, setShowSpy] = useState<boolean>(true);
  const [showNdq, setShowNdq] = useState<boolean>(true);
  const [showUs10y, setShowUs10y] = useState<boolean>(true);

  const [selectedSectors, setSelectedSectors] = useState<string[]>(DEFAULT_TOP4_SECTORS);
  const [selectedCountries, setSelectedCountries] = useState<string[]>(PEER_COUNTRIES);

  // Tables filter & sorting
  const [usTableFilter, setUsTableFilter] = useState<string>("ALL_SCOPES");
  const [usSortCol, setUsSortCol] = useState<string>("calendar_quarter");
  const [usSortAsc, setUsSortAsc] = useState<boolean>(false);

  const [globalTableFilter, setGlobalTableFilter] = useState<string>("ALL");
  const [globalSortCol, setGlobalSortCol] = useState<string>("calendar_quarter");
  const [globalSortAsc, setGlobalSortAsc] = useState<boolean>(false);

  const loadAllBuybacksData = useCallback(async (showSpinner = true) => {
    if (showSpinner) setLoading(true);
    try {
      const [rMacro, rSec, rCountries] = await Promise.all([
        fetch(getApiUrl("/api/v1/buybacks/us-macro"), { cache: "no-store" }),
        fetch(getApiUrl("/api/v1/buybacks/us-sectors"), { cache: "no-store" }),
        fetch(getApiUrl("/api/v1/buybacks/countries"), { cache: "no-store" }),
      ]);
      const [jMacro, jSec, jCountries] = await Promise.all([
        rMacro.ok ? rMacro.json() : null,
        rSec.ok ? rSec.json() : null,
        rCountries.ok ? rCountries.json() : null,
      ]);
      if (jMacro) {
        setUsMacroData(jMacro);
        if (jMacro.refresh_schedule) setRefreshSchedule(jMacro.refresh_schedule);
      }
      if (jSec) setUsSectorsData(jSec);
      if (jCountries) setCountriesData(jCountries);
    } catch (err) {
      console.error("Error loading buybacks telemetry:", err);
    } finally {
      setLoading(false);
    }
  }, []);

  // Initial load
  useEffect(() => {
    loadAllBuybacksData(true);
  }, [loadAllBuybacksData]);

  useEffect(() => {
    const handleGlobalRefresh = () => {
      loadAllBuybacksData(false);
    };
    window.addEventListener("macro-nowcast-global-refresh", handleGlobalRefresh);
    return () => window.removeEventListener("macro-nowcast-global-refresh", handleGlobalRefresh);
  }, [loadAllBuybacksData]);

  // Live 1-second countdown clock tick
  useEffect(() => {
    const timer = setInterval(() => setNowMs(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);

  // Poll ONLY /api/v1/buybacks/status while buybacks ingestion is running
  const isRefreshingNow = Boolean(refreshSchedule?.is_refreshing || triggeringRefresh);
  useEffect(() => {
    if (!refreshSchedule?.is_refreshing) return;
    let cancelled = false;
    const poller = setInterval(async () => {
      try {
        const res = await fetch(getApiUrl("/api/v1/buybacks/status"), { cache: "no-store" });
        if (!res.ok || cancelled) return;
        const json = await res.json();
        const nextSched = json?.refresh_schedule;
        if (nextSched) {
          setRefreshSchedule(nextSched);
          if (!nextSched.is_refreshing) {
            setTriggeringRefresh(false);
            await loadAllBuybacksData(false);
          }
        }
      } catch {
        // ignore transient poll failures
      }
    }, 2000);
    return () => {
      cancelled = true;
      clearInterval(poller);
    };
  }, [refreshSchedule?.is_refreshing, loadAllBuybacksData]);

  // Isolated Page-Only Buybacks Refresh Trigger
  const handleBuybacksRefresh = async (mode: "incremental" | "full" = "incremental") => {
    setTriggeringRefresh(true);
    try {
      const res = await fetch(getApiUrl(`/api/v1/buybacks/refresh?mode=${mode}`), {
        method: "POST",
        cache: "no-store",
      });
      if (res.ok) {
        const json = await res.json();
        if (json?.refresh_schedule) {
          setRefreshSchedule({
            ...json.refresh_schedule,
            is_refreshing: true,
          });
        }
      } else {
        setTriggeringRefresh(false);
      }
    } catch {
      setTriggeringRefresh(false);
    }
  };

  // Canonical quarter list for unified Date Range Slider
  const allQuarters: string[] = useMemo(() => {
    const macroQs = (usMacroData?.series || []).map((x: any) => x.calendar_quarter);
    if (macroQs.length > 0) return macroQs;
    return usSectorsData?.quarters || [];
  }, [usMacroData, usSectorsData]);

  // Clamp start/end indices safely whenever quarters update
  const safeStartIdx = Math.max(0, Math.min(startIdx, Math.max(0, allQuarters.length - 1)));
  const safeEndIdx = Math.max(safeStartIdx, Math.min(endIdx, Math.max(0, allQuarters.length - 1)));
  const startQuarter = allQuarters[safeStartIdx] || "";
  const endQuarter = allQuarters[safeEndIdx] || "";

  const applyPresetRange = (quartersBack: number | null) => {
    if (!allQuarters.length) return;
    if (quartersBack === null) {
      setStartIdx(0);
      setEndIdx(allQuarters.length - 1);
    } else {
      setStartIdx(Math.max(0, allQuarters.length - quartersBack));
      setEndIdx(allQuarters.length - 1);
    }
  };

  // Filtered US Macro chart series (Graph 1A) with optional Indexed=100 normalization
  const chart1ASeries = useMemo(() => {
    const raw = (usMacroData?.series || []).filter(
      (x: any) => (!startQuarter || x.calendar_quarter >= startQuarter) && (!endQuarter || x.calendar_quarter <= endQuarter)
    );
    const baseSpy = raw.find((x: any) => x.spy_close && x.spy_close > 0)?.spy_close || null;
    const baseNdq = raw.find((x: any) => x.ndq_close && x.ndq_close > 0)?.ndq_close || null;

    return raw.map((x: any) => ({
      ...x,
      roc_value: x[rocMetric] ?? null,
      spy_plot:
        priceIndexed && baseSpy && x.spy_close
          ? Number(((x.spy_close / baseSpy) * 100).toFixed(2))
          : x.spy_close,
      ndq_plot:
        priceIndexed && baseNdq && x.ndq_close
          ? Number(((x.ndq_close / baseNdq) * 100).toFixed(2))
          : x.ndq_close,
    }));
  }, [usMacroData, startQuarter, endQuarter, rocMetric, priceIndexed]);

  // Filtered US Sectors chart series (Graph 1B)
  const allGicsSectors: string[] = useMemo(() => {
    return usSectorsData?.all_sectors || Object.keys(SECTOR_COLORS);
  }, [usSectorsData]);

  const chart1BSeries = useMemo(() => {
    const raw = (usSectorsData?.series || []).filter(
      (x: any) => (!startQuarter || x.calendar_quarter >= startQuarter) && (!endQuarter || x.calendar_quarter <= endQuarter)
    );
    const baseSpy = raw.find((x: any) => x.spy_close && x.spy_close > 0)?.spy_close || null;
    const baseNdq = raw.find((x: any) => x.ndq_close && x.ndq_close > 0)?.ndq_close || null;

    return raw.map((qObj: any) => {
      const point: Record<string, any> = {
        calendar_quarter: qObj.calendar_quarter,
        period_end: qObj.period_end,
        us10y_yield: qObj.us10y_yield,
        spy_plot:
          priceIndexed && baseSpy && qObj.spy_close
            ? Number(((qObj.spy_close / baseSpy) * 100).toFixed(2))
            : qObj.spy_close,
        ndq_plot:
          priceIndexed && baseNdq && qObj.ndq_close
            ? Number(((qObj.ndq_close / baseNdq) * 100).toFixed(2))
            : qObj.ndq_close,
      };
      const secMap = qObj.sectors || {};
      for (const sec of allGicsSectors) {
        point[sec] = secMap[sec]?.[rocMetric] ?? null;
      }
      return point;
    });
  }, [usSectorsData, allGicsSectors, startQuarter, endQuarter, rocMetric, priceIndexed]);

  // Table 1 (US Macro + All 11 Sectors) sorted & filtered
  const usTableRows = useMemo(() => {
    const macroRows = (usMacroData?.table || []).map((r: any) => ({ ...r, scope: "US Total" }));
    const secRows = usSectorsData?.table || [];
    const combined = [...macroRows, ...secRows].filter((r: any) => {
      if (startQuarter && r.calendar_quarter < startQuarter) return false;
      if (endQuarter && r.calendar_quarter > endQuarter) return false;
      if (usTableFilter === "US_TOTAL") return r.scope === "US Total";
      if (usTableFilter !== "ALL_SCOPES") return r.scope === usTableFilter;
      return true;
    });
    combined.sort((a: any, b: any) => {
      const va = a[usSortCol];
      const vb = b[usSortCol];
      if (va === vb) return 0;
      if (va === null || va === undefined) return 1;
      if (vb === null || vb === undefined) return -1;
      if (typeof va === "number" && typeof vb === "number") {
        return usSortAsc ? va - vb : vb - va;
      }
      return usSortAsc
        ? String(va).localeCompare(String(vb))
        : String(vb).localeCompare(String(va));
    });
    return combined;
  }, [usMacroData, usSectorsData, startQuarter, endQuarter, usTableFilter, usSortCol, usSortAsc]);

  // Chart 2A (Global Countries vs USA ROC)
  const chart2ASeries = useMemo(() => {
    const raw = (countriesData?.series || []).filter(
      (x: any) => (!startQuarter || x.calendar_quarter >= startQuarter) && (!endQuarter || x.calendar_quarter <= endQuarter)
    );
    return raw.map((qObj: any) => {
      const point: Record<string, any> = {
        calendar_quarter: qObj.calendar_quarter,
        period_end: qObj.period_end,
        USA: qObj.USA?.[rocMetric] ?? null,
      };
      for (const c of PEER_COUNTRIES) {
        point[c] = qObj[c]?.[rocMetric] ?? null;
      }
      return point;
    });
  }, [countriesData, startQuarter, endQuarter, rocMetric]);

  // Table 2 (Global Country Comparison) sorted & filtered
  const globalTableRows = useMemo(() => {
    const rows = (countriesData?.table || []).filter((r: any) => {
      if (startQuarter && r.calendar_quarter < startQuarter) return false;
      if (endQuarter && r.calendar_quarter > endQuarter) return false;
      if (globalTableFilter !== "ALL" && r.country_iso3 !== globalTableFilter) return false;
      return true;
    });
    rows.sort((a: any, b: any) => {
      const va = a[globalSortCol];
      const vb = b[globalSortCol];
      if (va === vb) return 0;
      if (va === null || va === undefined) return 1;
      if (vb === null || vb === undefined) return -1;
      if (typeof va === "number" && typeof vb === "number") {
        return globalSortAsc ? va - vb : vb - va;
      }
      return globalSortAsc
        ? String(va).localeCompare(String(vb))
        : String(vb).localeCompare(String(va));
    });
    return rows;
  }, [countriesData, startQuarter, endQuarter, globalTableFilter, globalSortCol, globalSortAsc]);

  const toggleSector = (sec: string) => {
    setSelectedSectors((prev) =>
      prev.includes(sec) ? prev.filter((s) => s !== sec) : [...prev, sec]
    );
  };

  const toggleCountry = (iso: string) => {
    setSelectedCountries((prev) =>
      prev.includes(iso) ? prev.filter((c) => c !== iso) : [...prev, iso]
    );
  };

  const handleSortUs = (col: string) => {
    if (usSortCol === col) setUsSortAsc((p) => !p);
    else {
      setUsSortCol(col);
      setUsSortAsc(false);
    }
  };

  const handleSortGlobal = (col: string) => {
    if (globalSortCol === col) setGlobalSortAsc((p) => !p);
    else {
      setGlobalSortCol(col);
      setGlobalSortAsc(false);
    }
  };

  const macroCtx = usMacroData?.macro_context || {};
  const regimeCtx = macroCtx.regime || {};
  const liqCtx = macroCtx.liquidity || {};
  const plumbCtx = macroCtx.volatility_and_plumbing || {};
  const summary = usMacroData?.summary || {};
  const latestUsPoint = chart1ASeries.length ? chart1ASeries[chart1ASeries.length - 1] : null;
  const hasData = (usMacroData?.series || []).length > 0;

  return (
    <div className="space-y-6 animate-in fade-in duration-300">
      <GlobalMacroRibbon compact />
      {/* ================================================================= */}
      {/* TOP HEADER & ISOLATED BUYBACKS REFRESH CLOCK BAR                  */}
      {/* ================================================================= */}
      <div className="rounded-2xl bg-[#0c121e] border border-slate-800 p-5 shadow-xl space-y-4">
        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4 border-b border-slate-800/80 pb-4">
          <div>
            <div className="flex items-center gap-2 text-cyan-400 text-xs font-mono uppercase tracking-wider font-semibold mb-1">
              <BarChart3 className="h-4 w-4" />
              <span>GLOBAL &amp; US SHARE BUYBACKS ANALYTICS • SEC EDGAR <MetricTip term="XBRL">XBRL</MetricTip> + WORLD BANK GDP</span>
            </div>
            <h1 className="text-lg sm:text-xl font-bold font-mono tracking-tight text-slate-100">
              Corporate Repurchase Liquidity Cycle &amp; Global Capital Return Matrix
            </h1>
            <p className="text-xs text-slate-400 font-mono mt-1 max-w-3xl">
              2009-Q1 to Present S&amp;P 500 CIK-deduplicated XBRL repurchases across 11 GICS sectors paired with multi-country ADRs/local cash-flow statements, SPY/NDQ overlays, and World Bank / FRED GDP denominators.
            </p>
          </div>

          {/* Live Global Macro Regime Context Pills */}
          <div className="flex flex-wrap items-center gap-2 font-mono text-xs shrink-0">
            {regimeCtx.hedgeye_monthly_quad_label && (
              <span className="px-2.5 py-1 rounded bg-slate-900 border border-slate-700 text-cyan-300">
                US {regimeCtx.hedgeye_monthly_quad_label}
              </span>
            )}
            {regimeCtx.forty_two_macro_grid && (
              <span className="px-2.5 py-1 rounded bg-slate-900 border border-slate-700 text-emerald-300">
                42M: {regimeCtx.forty_two_macro_grid}
              </span>
            )}
            {liqCtx.net_liquidity_usd_bn !== undefined && (
              <span className="px-2.5 py-1 rounded bg-slate-900 border border-slate-700 text-slate-300">
                Net Liq: ${Number(liqCtx.net_liquidity_usd_bn).toLocaleString()}B
              </span>
            )}
            {plumbCtx.nominal_10y_yield_pct !== undefined && (
              <span className="px-2.5 py-1 rounded bg-slate-900 border border-slate-700 text-amber-300">
                US 10Y: {Number(plumbCtx.nominal_10y_yield_pct).toFixed(2)}%
              </span>
            )}
          </div>
        </div>

        {/* Dedicated Page-Only Refresh Clock & Manual Trigger Bar */}
        <div className="flex flex-col xl:flex-row xl:items-center justify-between gap-3 bg-[#080d17] border border-slate-800/90 rounded-xl px-4 py-3 font-mono text-xs">
          <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
            <div className="flex items-center gap-2">
              <Clock className={`h-4 w-4 ${isRefreshingNow ? "text-cyan-400 animate-spin" : "text-emerald-400"}`} />
              <span className="text-slate-400">Next Auto-Refresh:</span>
              <span className="text-sm font-bold text-cyan-300 tabular-nums">
                {isRefreshingNow ? "Ingesting Live..." : formatCountdown(refreshSchedule?.next_scheduled_refresh_utc, nowMs)}
              </span>
            </div>

            <span
              className={`px-2 py-0.5 rounded border font-semibold ${
                refreshSchedule?.is_earnings_season
                  ? "bg-amber-950/50 border-amber-500/40 text-amber-300"
                  : "bg-slate-900 border-slate-700 text-slate-300"
              }`}
            >
              {refreshSchedule?.cadence_label || "Adaptive Refresh Schedule"}
            </span>

            <span className="text-slate-400">
              Last Synced:{" "}
              <strong className="text-slate-200">
                {refreshSchedule?.last_refreshed_utc
                  ? new Date(refreshSchedule.last_refreshed_utc).toISOString().replace("T", " ").slice(0, 16) + " UTC"
                  : "Pending Initial Seed"}
              </strong>
            </span>

            {refreshSchedule?.next_earnings_window_start_utc && (
              <span className="text-slate-500">
                Next Filing Wave: {refreshSchedule.next_earnings_window_start_utc.slice(0, 10)}
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={() => handleBuybacksRefresh("incremental")}
              disabled={isRefreshingNow}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-gradient-to-r from-cyan-600 to-blue-600 hover:from-cyan-500 hover:to-blue-500 disabled:opacity-60 text-white font-semibold transition shadow-sm"
              title="Incrementally sync overdue quarterly filers while keeping settled history immutable (full historical GDP/benchmark resync is on Summary)"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${isRefreshingNow ? "animate-spin" : ""}`} />
              <span>{isRefreshingNow ? "Syncing Buybacks..." : "Refresh Buybacks"}</span>
            </button>
          </div>
        </div>

        {/* Non-blocking live progress bar during background buybacks ingestion */}
        {isRefreshingNow && (
          <div className="bg-slate-950/70 border border-cyan-900/60 rounded-lg p-3 space-y-1.5 font-mono text-xs">
            <div className="flex items-center justify-between text-cyan-300">
              <span>[{Math.round(refreshSchedule?.progress_pct ?? 5)}%] {refreshSchedule?.stage || "INITIALIZING"}</span>
              <span className="text-slate-400">{refreshSchedule?.message || "Syncing buybacks pipeline in background thread..."}</span>
            </div>
            <div className="w-full h-1.5 bg-slate-800 rounded-full overflow-hidden">
              <div
                className="h-full bg-gradient-to-r from-cyan-500 to-emerald-400 transition-all duration-500"
                style={{ width: `${Math.max(5, Math.min(100, refreshSchedule?.progress_pct ?? 8))}%` }}
              />
            </div>
          </div>
        )}
      </div>

      {/* ================================================================= */}
      {/* MODE TABS + GLOBAL ROC & DATE RANGE CONTROLS                      */}
      {/* ================================================================= */}
      <div className="rounded-xl bg-[#0c121e] border border-slate-800 p-4 space-y-3">
        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3">
          {/* Mode Tabs */}
          <div className="flex flex-wrap items-center gap-2 font-mono text-xs">
            <button
              type="button"
              onClick={() => setActiveTab("us")}
              className={`inline-flex items-center gap-2 px-3.5 py-2 rounded-lg border font-bold transition ${
                activeTab === "us"
                  ? "bg-cyan-950/60 border-cyan-500 text-cyan-300"
                  : "bg-slate-900/70 border-slate-800 text-slate-400 hover:text-slate-200"
              }`}
            >
              <Layers className="h-3.5 w-3.5" />
              <span>Tab 1: US Single-Country &amp; 11 GICS Sectors</span>
            </button>

            <button
              type="button"
              onClick={() => setActiveTab("global")}
              className={`inline-flex items-center gap-2 px-3.5 py-2 rounded-lg border font-bold transition ${
                activeTab === "global"
                  ? "bg-cyan-950/60 border-cyan-500 text-cyan-300"
                  : "bg-slate-900/70 border-slate-800 text-slate-400 hover:text-slate-200"
              }`}
            >
              <Globe className="h-3.5 w-3.5" />
              <span>Tab 2: Global Country Comparison vs. US</span>
            </button>
          </div>

          {/* Right: ROC Metric Toggle & Quick Horizon Presets */}
          <div className="flex flex-wrap items-center gap-2 font-mono text-xs">
            <div className="inline-flex rounded-lg bg-slate-950 border border-slate-800 p-0.5">
              {(["yoy_roc_pct", "qoq_roc_pct", "ttm_yoy_roc_pct"] as RocMetricKey[]).map((key) => (
                <button
                  key={key}
                  type="button"
                  onClick={() => setRocMetric(key)}
                  className={`px-2.5 py-1 rounded-md font-semibold transition ${
                    rocMetric === key
                      ? "bg-cyan-600 text-white"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  {ROC_LABELS[key]}
                </button>
              ))}
            </div>

            <div className="inline-flex rounded-lg bg-slate-950 border border-slate-800 p-0.5">
              <button
                type="button"
                onClick={() => applyPresetRange(null)}
                className="px-2 py-1 rounded text-slate-300 hover:bg-slate-800 transition"
              >
                All (2009+)
              </button>
              <button
                type="button"
                onClick={() => applyPresetRange(40)}
                className="px-2 py-1 rounded text-slate-300 hover:bg-slate-800 transition"
              >
                10Y
              </button>
              <button
                type="button"
                onClick={() => applyPresetRange(20)}
                className="px-2 py-1 rounded text-slate-300 hover:bg-slate-800 transition"
              >
                5Y
              </button>
              <button
                type="button"
                onClick={() => applyPresetRange(12)}
                className="px-2 py-1 rounded text-slate-300 hover:bg-slate-800 transition"
              >
                3Y
              </button>
            </div>
          </div>
        </div>

        {/* Date Range Dropdowns & Interactive Slider */}
        {allQuarters.length > 1 && (
          <div className="flex flex-col md:flex-row md:items-center gap-4 pt-2 border-t border-slate-800/70 font-mono text-xs text-slate-400">
            <div className="flex items-center gap-2 shrink-0">
              <span>Range:</span>
              <select
                value={safeStartIdx}
                onChange={(e) => {
                  const v = Number(e.target.value);
                  setStartIdx(Math.min(v, safeEndIdx));
                }}
                className="bg-slate-900 border border-slate-700 rounded px-2 py-1 text-slate-200"
              >
                {allQuarters.map((q, idx) => (
                  <option key={q} value={idx} disabled={idx > safeEndIdx}>
                    {q}
                  </option>
                ))}
              </select>
              <span>→</span>
              <select
                value={safeEndIdx}
                onChange={(e) => {
                  const v = Number(e.target.value);
                  setEndIdx(Math.max(v, safeStartIdx));
                }}
                className="bg-slate-900 border border-slate-700 rounded px-2 py-1 text-slate-200"
              >
                {allQuarters.map((q, idx) => (
                  <option key={q} value={idx} disabled={idx < safeStartIdx}>
                    {q}
                  </option>
                ))}
              </select>
            </div>

            <div className="flex-1 flex items-center gap-3">
              <span className="text-[11px] text-slate-500">Start</span>
              <input
                type="range"
                min={0}
                max={Math.max(0, allQuarters.length - 1)}
                value={safeStartIdx}
                onChange={(e) => setStartIdx(Math.min(Number(e.target.value), safeEndIdx))}
                className="w-full accent-cyan-400 cursor-pointer"
              />
              <span className="text-[11px] text-slate-500">End</span>
              <input
                type="range"
                min={0}
                max={Math.max(0, allQuarters.length - 1)}
                value={safeEndIdx}
                onChange={(e) => setEndIdx(Math.max(Number(e.target.value), safeStartIdx))}
                className="w-full accent-emerald-400 cursor-pointer"
              />
            </div>

            <div className="text-slate-500 shrink-0">
              Showing <strong className="text-slate-200">{safeEndIdx - safeStartIdx + 1}</strong> quarters ({startQuarter} → {endQuarter})
            </div>
          </div>
        )}
      </div>

      {/* Empty DB Seed Notice if cold-booting */}
      {!loading && !hasData && (
        <div className="rounded-xl bg-[#0c121e] border border-amber-500/40 p-6 text-center space-y-3 font-mono">
          <AlertCircle className="h-8 w-8 text-amber-400 mx-auto" />
          <h2 className="text-sm font-bold text-slate-100">
            Buybacks Database Seed Pending Initial Sync
          </h2>
          <p className="text-xs text-slate-400 max-w-xl mx-auto">
            {isRefreshingNow
              ? "Initial historical ingestion from SEC EDGAR XBRL, yfinance & World Bank is currently streaming into PostgreSQL in the background. Charts will auto-populate once the first 100 S&P 500 companies finish committing."
              : "Click 'Refresh Buybacks' above to initialize the 2009-present SEC EDGAR XBRL, World Bank GDP & Global Country buybacks store."}
          </p>
        </div>
      )}

      {/* ================================================================= */}
      {/* DYNAMIC KPI SUMMARY STRIP                                         */}
      {/* ================================================================= */}
      {hasData && (
        <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-3 font-mono">
          <div className="rounded-xl bg-[#0c121e] border border-slate-800 p-3.5">
            <div className="text-[11px] text-slate-400 uppercase">
              Latest Gross ({latestUsPoint?.calendar_quarter || summary.latest_quarter || "—"})
            </div>
            <div className="text-lg font-bold text-white mt-1">
              {fmtUsdBn(latestUsPoint?.gross_buybacks_usd_bn ?? summary.latest_gross_usd_bn)}
            </div>
            <div className="text-[11px] text-slate-500 mt-0.5">
              Filers: {latestUsPoint?.constituent_count ?? summary.latest_constituent_count ?? 0} CIKs
            </div>
          </div>

          <div className="rounded-xl bg-[#0c121e] border border-slate-800 p-3.5">
            <div className="text-[11px] text-slate-400 uppercase">
              <MetricTip term="BUYBACK ROC">{ROC_LABELS[rocMetric]}</MetricTip>
            </div>
            <div
              className={`text-lg font-bold mt-1 ${
                (latestUsPoint?.roc_value ?? 0) >= 0 ? "text-emerald-400" : "text-rose-400"
              }`}
            >
              {fmtSigned(latestUsPoint?.roc_value, 1, "%")}
            </div>
            <div className="text-[11px] text-slate-500 mt-0.5">
              QoQ: {fmtSigned(latestUsPoint?.qoq_roc_pct, 1, "%")}
            </div>
          </div>

          <div className="rounded-xl bg-[#0c121e] border border-slate-800 p-3.5">
            <div className="text-[11px] text-slate-400 uppercase">TTM Gross Run-Rate</div>
            <div className="text-lg font-bold text-cyan-300 mt-1">
              {fmtUsdBn(latestUsPoint?.ttm_buybacks_usd_bn ?? summary.latest_ttm_usd_bn)}
            </div>
            <div className="text-[11px] text-slate-500 mt-0.5">
              TTM YoY: {fmtSigned(latestUsPoint?.ttm_yoy_roc_pct ?? summary.latest_ttm_yoy_roc_pct, 1, "%")}
            </div>
          </div>

          <div className="rounded-xl bg-[#0c121e] border border-slate-800 p-3.5">
            <div className="text-[11px] text-slate-400 uppercase">
              <MetricTip term="NET BUYBACKS">Net Buybacks</MetricTip>
            </div>
            <div className="text-lg font-bold text-slate-100 mt-1">
              {fmtUsdBn(latestUsPoint?.net_buybacks_usd_bn ?? summary.latest_net_usd_bn)}
            </div>
            <div className="text-[11px] text-slate-500 mt-0.5">Gross minus Issuance</div>
          </div>

          <div className="rounded-xl bg-[#0c121e] border border-slate-800 p-3.5">
            <div className="text-[11px] text-slate-400 uppercase">
              <MetricTip term="% OF SPY CAP">% of SPY Cap</MetricTip>
            </div>
            <div className="text-lg font-bold text-emerald-300 mt-1">
              {fmtNum(latestUsPoint?.pct_of_spy_cap ?? summary.latest_pct_of_spy_cap, 2, "%")}
            </div>
            <div className="text-[11px] text-slate-500 mt-0.5">
              SPY Cap: {latestUsPoint?.spy_market_cap_usd_bn ? `$${Math.round(latestUsPoint.spy_market_cap_usd_bn).toLocaleString()}B` : "—"}
            </div>
          </div>

          <div className="rounded-xl bg-[#0c121e] border border-slate-800 p-3.5">
            <div className="text-[11px] text-slate-400 uppercase">
              <MetricTip term="% OF COUNTRY GDP">% of US GDP</MetricTip>
            </div>
            <div className="text-lg font-bold text-amber-300 mt-1">
              {fmtNum(latestUsPoint?.pct_of_country_gdp ?? summary.latest_pct_of_country_gdp, 2, "%")}
            </div>
            <div className="text-[11px] text-slate-500 mt-0.5">
              History: {summary.earliest_quarter || "2009-Q1"} → {summary.latest_quarter || "—"}
            </div>
          </div>
        </div>
      )}

      {/* ================================================================= */}
      {/* TAB 1: US SINGLE-COUNTRY & 11 GICS SECTORS                        */}
      {/* ================================================================= */}
      {activeTab === "us" && hasData && (
        <div className="space-y-6">
          {/* GRAPH 1A: US Macro Buyback ROC vs SPY, NDQ & US 10Y */}
          <div className="rounded-2xl bg-[#0c121e] border border-slate-800 p-5 shadow-xl space-y-4">
            <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3 border-b border-slate-800/80 pb-3">
              <div>
                <h2 className="text-sm font-bold font-mono text-slate-100 flex items-center gap-2">
                  <TrendingUp className="h-4 w-4 text-cyan-400" />
                  <span>Graph 1A: US Total Buyback {ROC_LABELS[rocMetric]} vs. SPY, NDQ (QQQ) &amp; US 10Y Yield</span>
                </h2>
                <p className="text-xs font-mono text-slate-400 mt-0.5">
                  Left Axis: S&amp;P 500 Gross Buyback {ROC_LABELS[rocMetric]} • Right Axes: Equity Benchmarks &amp; 10Y Treasury Yield (%)
                </p>
              </div>

              <div className="flex flex-wrap items-center gap-2 font-mono text-xs">
                <button
                  type="button"
                  onClick={() => setChartType1A((p) => (p === "bar" ? "area" : "bar"))}
                  className="px-2.5 py-1 rounded bg-slate-900 border border-slate-700 text-slate-200 hover:border-cyan-500/50 transition"
                >
                  ROC Style: {chartType1A === "bar" ? "Bars" : "Area"}
                </button>

                <button
                  type="button"
                  onClick={() => setPriceIndexed((p) => !p)}
                  className={`px-2.5 py-1 rounded border transition ${
                    priceIndexed
                      ? "bg-cyan-950/60 border-cyan-500/60 text-cyan-300"
                      : "bg-slate-900 border-slate-700 text-slate-300"
                  }`}
                >
                  {priceIndexed ? "Benchmarks: Indexed = 100" : "Benchmarks: Raw Price ($)"}
                </button>

                <button
                  type="button"
                  onClick={() => setShowSpy((p) => !p)}
                  className={`px-2 py-1 rounded border transition ${
                    showSpy ? "border-cyan-500/60 bg-cyan-950/40 text-cyan-300" : "border-slate-800 bg-slate-950 text-slate-500"
                  }`}
                >
                  SPY
                </button>
                <button
                  type="button"
                  onClick={() => setShowNdq((p) => !p)}
                  className={`px-2 py-1 rounded border transition ${
                    showNdq ? "border-purple-500/60 bg-purple-950/40 text-purple-300" : "border-slate-800 bg-slate-950 text-slate-500"
                  }`}
                >
                  NDQ
                </button>
                <button
                  type="button"
                  onClick={() => setShowUs10y((p) => !p)}
                  className={`px-2 py-1 rounded border transition ${
                    showUs10y ? "border-amber-500/60 bg-amber-950/40 text-amber-300" : "border-slate-800 bg-slate-950 text-slate-500"
                  }`}
                >
                  US 10Y %
                </button>
              </div>
            </div>

            <div className="h-[400px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <ComposedChart data={chart1ASeries} margin={{ top: 10, right: 18, left: 0, bottom: 5 }}>
                  <CartesianGrid stroke="#1e293b" strokeDasharray="3 3" vertical={false} />
                  <XAxis dataKey="calendar_quarter" stroke="#64748b" tick={{ fontSize: 11 }} minTickGap={18} />
                  <YAxis
                    yAxisId="roc"
                    stroke="#94a3b8"
                    tick={{ fontSize: 11 }}
                    tickFormatter={(v) => `${v}%`}
                  />
                  {(showSpy || showNdq) && (
                    <YAxis
                      yAxisId="price"
                      orientation="right"
                      stroke="#22d3ee"
                      tick={{ fontSize: 11 }}
                      tickFormatter={(v) => (priceIndexed ? `${Math.round(v)}` : `$${Math.round(v)}`)}
                    />
                  )}
                  {showUs10y && (
                    <YAxis
                      yAxisId="yield"
                      orientation="right"
                      hide={showSpy || showNdq}
                      stroke="#f59e0b"
                      tick={{ fontSize: 11 }}
                      domain={[0, "auto"]}
                      tickFormatter={(v) => `${v}%`}
                    />
                  )}
                  <Tooltip content={<BuybackTooltip />} />
                  <Legend wrapperStyle={{ fontSize: "12px", fontFamily: "monospace" }} />
                  <ReferenceLine yAxisId="roc" y={0} stroke="#475569" strokeDasharray="4 4" />

                  {chartType1A === "bar" ? (
                    <Bar yAxisId="roc" dataKey="roc_value" name={`US ${ROC_LABELS[rocMetric]}`} radius={[3, 3, 0, 0]}>
                      {chart1ASeries.map((entry: any, idx: number) => (
                        <Cell
                          key={`cell-${idx}`}
                          fill={(entry.roc_value ?? 0) >= 0 ? "#10b981" : "#f43f5e"}
                          fillOpacity={0.78}
                        />
                      ))}
                    </Bar>
                  ) : (
                    <Area
                      yAxisId="roc"
                      type="monotone"
                      dataKey="roc_value"
                      name={`US ${ROC_LABELS[rocMetric]}`}
                      stroke="#10b981"
                      fill="#10b981"
                      fillOpacity={0.22}
                      strokeWidth={2}
                      connectNulls
                    />
                  )}

                  {showSpy && (
                    <Line
                      yAxisId="price"
                      type="monotone"
                      dataKey="spy_plot"
                      name={priceIndexed ? "SPY (Indexed=100)" : "SPY ($)"}
                      stroke="#22d3ee"
                      strokeWidth={2.5}
                      dot={false}
                      connectNulls
                    />
                  )}
                  {showNdq && (
                    <Line
                      yAxisId="price"
                      type="monotone"
                      dataKey="ndq_plot"
                      name={priceIndexed ? "NDQ/QQQ (Indexed=100)" : "NDQ/QQQ ($)"}
                      stroke="#a855f7"
                      strokeWidth={2}
                      dot={false}
                      connectNulls
                    />
                  )}
                  {showUs10y && (
                    <Line
                      yAxisId="yield"
                      type="monotone"
                      dataKey="us10y_yield"
                      name="US 10Y Yield (%)"
                      stroke="#f59e0b"
                      strokeDasharray="5 4"
                      strokeWidth={2}
                      dot={false}
                      connectNulls
                    />
                  )}
                  <Brush dataKey="calendar_quarter" height={24} stroke="#0891b2" fill="#090d16" />
                </ComposedChart>
              </ResponsiveContainer>
            </div>
          </div>

          {/* GRAPH 1B: US GICS Sectors Buyback ROC vs SPY, NDQ & US 10Y */}
          <div className="rounded-2xl bg-[#0c121e] border border-slate-800 p-5 shadow-xl space-y-4">
            <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3 border-b border-slate-800/80 pb-3">
              <div>
                <h2 className="text-sm font-bold font-mono text-slate-100 flex items-center gap-2">
                  <Activity className="h-4 w-4 text-emerald-400" />
                  <span>Graph 1B: 11 GICS Sectors Buyback {ROC_LABELS[rocMetric]} vs. SPY, NDQ &amp; US 10Y Yield</span>
                </h2>
                <p className="text-xs font-mono text-slate-400 mt-0.5">
                  Toggle individual GICS sectors to isolate cyclical leadership across repurchase regimes.
                </p>
              </div>

              <div className="flex flex-wrap items-center gap-1.5 font-mono text-xs">
                <button
                  type="button"
                  onClick={() => setSelectedSectors(DEFAULT_TOP4_SECTORS)}
                  className="px-2.5 py-1 rounded bg-slate-900 border border-slate-700 text-slate-300 hover:text-white transition"
                >
                  Top 4
                </button>
                <button
                  type="button"
                  onClick={() => setSelectedSectors(allGicsSectors)}
                  className="px-2.5 py-1 rounded bg-slate-900 border border-slate-700 text-slate-300 hover:text-white transition"
                >
                  Select All (11)
                </button>
                <button
                  type="button"
                  onClick={() => setSelectedSectors([])}
                  className="px-2.5 py-1 rounded bg-slate-900 border border-slate-700 text-slate-400 hover:text-white transition"
                >
                  Clear
                </button>
              </div>
            </div>

            {/* 11 GICS Sector Toggle Pills */}
            <div className="flex flex-wrap gap-1.5 font-mono text-xs">
              {allGicsSectors.map((sec) => {
                const active = selectedSectors.includes(sec);
                const color = SECTOR_COLORS[sec] || "#94a3b8";
                return (
                  <button
                    key={sec}
                    type="button"
                    onClick={() => toggleSector(sec)}
                    className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border transition ${
                      active
                        ? "bg-slate-900 text-slate-100 border-slate-600 shadow-sm"
                        : "bg-slate-950/60 text-slate-500 border-slate-800/80 hover:text-slate-300"
                    }`}
                  >
                    <span
                      className="h-2 w-2 rounded-full"
                      style={{ backgroundColor: active ? color : "#475569" }}
                    />
                    <span>{sec}</span>
                  </button>
                );
              })}
            </div>

            <div className="h-[420px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <ComposedChart data={chart1BSeries} margin={{ top: 10, right: 18, left: 0, bottom: 5 }}>
                  <CartesianGrid stroke="#1e293b" strokeDasharray="3 3" vertical={false} />
                  <XAxis dataKey="calendar_quarter" stroke="#64748b" tick={{ fontSize: 11 }} minTickGap={18} />
                  <YAxis
                    yAxisId="roc"
                    stroke="#94a3b8"
                    tick={{ fontSize: 11 }}
                    tickFormatter={(v) => `${v}%`}
                  />
                  {(showSpy || showNdq) && (
                    <YAxis
                      yAxisId="price"
                      orientation="right"
                      stroke="#22d3ee"
                      tick={{ fontSize: 11 }}
                      tickFormatter={(v) => (priceIndexed ? `${Math.round(v)}` : `$${Math.round(v)}`)}
                    />
                  )}
                  {showUs10y && (
                    <YAxis
                      yAxisId="yield"
                      orientation="right"
                      hide={showSpy || showNdq}
                      stroke="#f59e0b"
                      tick={{ fontSize: 11 }}
                      domain={[0, "auto"]}
                    />
                  )}
                  <Tooltip content={<BuybackTooltip />} />
                  <Legend wrapperStyle={{ fontSize: "11px", fontFamily: "monospace" }} />
                  <ReferenceLine yAxisId="roc" y={0} stroke="#475569" strokeDasharray="4 4" />

                  {selectedSectors.map((sec) => (
                    <Line
                      key={sec}
                      yAxisId="roc"
                      type="monotone"
                      dataKey={sec}
                      name={sec}
                      stroke={SECTOR_COLORS[sec] || "#38bdf8"}
                      strokeWidth={2}
                      dot={false}
                      connectNulls
                    />
                  ))}

                  {showSpy && (
                    <Line
                      yAxisId="price"
                      type="monotone"
                      dataKey="spy_plot"
                      name={priceIndexed ? "SPY (Idx=100)" : "SPY ($)"}
                      stroke="#cbd5e1"
                      strokeDasharray="6 3"
                      strokeWidth={1.75}
                      dot={false}
                      connectNulls
                    />
                  )}
                  {showNdq && (
                    <Line
                      yAxisId="price"
                      type="monotone"
                      dataKey="ndq_plot"
                      name={priceIndexed ? "NDQ (Idx=100)" : "NDQ ($)"}
                      stroke="#a855f7"
                      strokeDasharray="3 3"
                      strokeWidth={1.5}
                      dot={false}
                      connectNulls
                    />
                  )}
                  {showUs10y && (
                    <Line
                      yAxisId="yield"
                      type="monotone"
                      dataKey="us10y_yield"
                      name="US 10Y (%)"
                      stroke="#f59e0b"
                      strokeDasharray="2 3"
                      strokeWidth={1.75}
                      dot={false}
                      connectNulls
                    />
                  )}
                </ComposedChart>
              </ResponsiveContainer>
            </div>
          </div>

          {/* TABLE 1: US Buyback & Macro Supporting Table */}
          <div className="rounded-2xl bg-[#0c121e] border border-slate-800 p-5 shadow-xl space-y-4">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-slate-800/80 pb-3">
              <div>
                <h2 className="text-sm font-bold font-mono text-slate-100">
                  Table 1: US Macro &amp; Sector Share Buybacks Dataset ({usTableRows.length} rows)
                </h2>
                <p className="text-xs font-mono text-slate-400">
                  Complete audited quarterly breakdown with TTM ratios against S&amp;P 500 Market Cap and FRED US Nominal GDP.
                </p>
              </div>

              <div className="flex flex-wrap items-center gap-2 font-mono text-xs">
                <div className="inline-flex items-center gap-1.5 bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1">
                  <Filter className="h-3.5 w-3.5 text-slate-400" />
                  <select
                    value={usTableFilter}
                    onChange={(e) => setUsTableFilter(e.target.value)}
                    className="bg-transparent text-slate-200 focus:outline-none"
                  >
                    <option value="ALL_SCOPES" className="bg-slate-900">All Scopes (US + Sectors)</option>
                    <option value="US_TOTAL" className="bg-slate-900">US Total Only</option>
                    {allGicsSectors.map((s) => (
                      <option key={s} value={s} className="bg-slate-900">
                        {s}
                      </option>
                    ))}
                  </select>
                </div>

                <button
                  type="button"
                  onClick={() =>
                    downloadCsv(
                      `us_buybacks_${startQuarter}_${endQuarter}.csv`,
                      [
                        "Quarter",
                        "Period End",
                        "Scope",
                        "Gross Buybacks ($B)",
                        "Net Buybacks ($B)",
                        "TTM Buybacks ($B)",
                        "YoY ROC (%)",
                        "QoQ ROC (%)",
                        "TTM YoY ROC (%)",
                        "% of SPY Cap",
                        "% of US Annual GDP",
                        "SPY Close",
                        "NDQ Close",
                        "US 10Y Yield (%)",
                        "Constituents",
                      ],
                      usTableRows.map((r: any) => [
                        r.calendar_quarter,
                        r.period_end,
                        r.scope,
                        r.gross_buybacks_usd_bn,
                        r.net_buybacks_usd_bn,
                        r.ttm_buybacks_usd_bn,
                        r.yoy_roc_pct,
                        r.qoq_roc_pct,
                        r.ttm_yoy_roc_pct,
                        r.pct_of_spy_cap,
                        r.pct_of_country_gdp,
                        r.spy_close,
                        r.ndq_close,
                        r.us10y_yield,
                        r.constituent_count,
                      ])
                    )
                  }
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-200 transition"
                >
                  <Download className="h-3.5 w-3.5" />
                  <span>Export CSV</span>
                </button>
              </div>
            </div>

            <div className="overflow-x-auto max-h-[480px] rounded-xl border border-slate-800/80">
              <table className="w-full text-left border-collapse font-mono text-xs">
                <thead className="bg-slate-900/95 sticky top-0 z-10 border-b border-slate-800 text-slate-400">
                  <tr>
                    {[
                      ["calendar_quarter", "Quarter"],
                      ["scope", "Scope (US / Sector)"],
                      ["gross_buybacks_usd_bn", "Buybacks ($B)"],
                      ["net_buybacks_usd_bn", "Net ($B)"],
                      ["ttm_buybacks_usd_bn", "TTM ($B)"],
                      ["yoy_roc_pct", "YoY ROC"],
                      ["qoq_roc_pct", "QoQ ROC"],
                      ["ttm_yoy_roc_pct", "TTM YoY"],
                      ["pct_of_spy_cap", "% SPY Cap"],
                      ["pct_of_country_gdp", "% US GDP"],
                      ["spy_close", "SPY"],
                      ["ndq_close", "NDQ"],
                      ["us10y_yield", "US 10Y"],
                    ].map(([col, lbl]) => (
                      <th
                        key={col}
                        onClick={() => handleSortUs(col)}
                        className="px-3 py-2.5 cursor-pointer hover:text-cyan-300 select-none whitespace-nowrap"
                      >
                        <span className="inline-flex items-center gap-1">
                          {lbl}
                          <ArrowUpDown className="h-3 w-3 opacity-50" />
                        </span>
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60 text-slate-300">
                  {usTableRows.slice(0, 250).map((r: any) => (
                    <tr key={`${r.calendar_quarter}-${r.scope}`} className="hover:bg-slate-900/50 transition">
                      <td className="px-3 py-2 whitespace-nowrap font-semibold text-cyan-300">
                        {r.calendar_quarter}
                        <span className="text-[10px] text-slate-500 ml-1.5">{r.period_end}</span>
                      </td>
                      <td className="px-3 py-2 whitespace-nowrap font-semibold text-slate-100">
                        {r.scope}
                      </td>
                      <td className="px-3 py-2 whitespace-nowrap font-bold text-white">
                        {fmtUsdBn(r.gross_buybacks_usd_bn)}
                      </td>
                      <td className="px-3 py-2 whitespace-nowrap text-slate-300">
                        {fmtUsdBn(r.net_buybacks_usd_bn)}
                      </td>
                      <td className="px-3 py-2 whitespace-nowrap text-slate-300">
                        {fmtUsdBn(r.ttm_buybacks_usd_bn)}
                      </td>
                      <td
                        className={`px-3 py-2 whitespace-nowrap font-semibold ${
                          (r.yoy_roc_pct ?? 0) >= 0 ? "text-emerald-400" : "text-rose-400"
                        }`}
                      >
                        {fmtSigned(r.yoy_roc_pct, 1, "%")}
                      </td>
                      <td
                        className={`px-3 py-2 whitespace-nowrap ${
                          (r.qoq_roc_pct ?? 0) >= 0 ? "text-emerald-300" : "text-rose-300"
                        }`}
                      >
                        {fmtSigned(r.qoq_roc_pct, 1, "%")}
                      </td>
                      <td
                        className={`px-3 py-2 whitespace-nowrap ${
                          (r.ttm_yoy_roc_pct ?? 0) >= 0 ? "text-emerald-400" : "text-rose-400"
                        }`}
                      >
                        {fmtSigned(r.ttm_yoy_roc_pct, 1, "%")}
                      </td>
                      <td className="px-3 py-2 whitespace-nowrap text-emerald-300">
                        {fmtNum(r.pct_of_spy_cap, 2, "%")}
                      </td>
                      <td className="px-3 py-2 whitespace-nowrap text-amber-300">
                        {fmtNum(r.pct_of_country_gdp, 2, "%")}
                      </td>
                      <td className="px-3 py-2 whitespace-nowrap">${fmtNum(r.spy_close, 2)}</td>
                      <td className="px-3 py-2 whitespace-nowrap">${fmtNum(r.ndq_close, 2)}</td>
                      <td className="px-3 py-2 whitespace-nowrap">{fmtNum(r.us10y_yield, 2, "%")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* ================================================================= */}
      {/* TAB 2: GLOBAL COUNTRY COMPARISON VS. US                           */}
      {/* ================================================================= */}
      {activeTab === "global" && hasData && (
        <div className="space-y-6">
          {/* Latest Country Cards */}
          <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-3 font-mono">
            {(countriesData?.countries || ["USA", ...PEER_COUNTRIES]).map((cIso: string) => {
              const latest = countriesData?.latest_by_country?.[cIso];
              const rocVal = latest?.[rocMetric];
              const spreadCol =
                rocMetric === "qoq_roc_pct"
                  ? "spread_vs_us_qoq_pts"
                  : rocMetric === "ttm_yoy_roc_pct"
                    ? "spread_vs_us_ttm_pts"
                    : "spread_vs_us_roc_pts";
              const spreadVal = latest?.[spreadCol];
              return (
                <div
                  key={cIso}
                  className="rounded-xl bg-[#0c121e] border border-slate-800 p-3.5 space-y-1"
                >
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-bold" style={{ color: COUNTRY_COLORS[cIso] || "#fff" }}>
                      {cIso} • {COUNTRY_NAMES[cIso] || cIso}
                    </span>
                    <span className="text-[10px] text-slate-500">{latest?.calendar_quarter || "—"}</span>
                  </div>
                  <div className="text-base font-bold text-white">
                    {fmtUsdBn(latest?.gross_buybacks_usd_bn)}
                  </div>
                  <div className="flex items-center justify-between text-[11px]">
                    <span className={(rocVal ?? 0) >= 0 ? "text-emerald-400" : "text-rose-400"}>
                      {fmtSigned(rocVal, 1, "%")}
                    </span>
                    <span className="text-amber-300">GDP: {fmtNum(latest?.pct_of_country_gdp, 2, "%")}</span>
                  </div>
                  {cIso !== "USA" && (
                    <div className="text-[10px] text-slate-400">
                      vs US: <strong className="text-slate-200">{fmtSigned(spreadVal, 1, " pts")}</strong> • {latest?.constituent_count || 0} cos
                    </div>
                  )}
                </div>
              );
            })}
          </div>

          {/* GRAPH 2A: Quarterly Country Buyback ROC vs. US ROC */}
          <div className="rounded-2xl bg-[#0c121e] border border-slate-800 p-5 shadow-xl space-y-4">
            <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3 border-b border-slate-800/80 pb-3">
              <div>
                <h2 className="text-sm font-bold font-mono text-slate-100 flex items-center gap-2">
                  <Globe className="h-4 w-4 text-cyan-400" />
                  <span>Graph 2A: Global Country Buyback {ROC_LABELS[rocMetric]} vs. US Baseline</span>
                </h2>
                <p className="text-xs font-mono text-slate-400 mt-0.5">
                  USA Baseline (thick cyan curve) compared against matched-constituent USD-converted foreign repurchase ROCs.
                </p>
              </div>

              <div className="flex flex-wrap items-center gap-2 font-mono text-xs">
                <button
                  type="button"
                  onClick={() => setSelectedCountries(PEER_COUNTRIES)}
                  className="px-2.5 py-1 rounded bg-slate-900 border border-slate-700 text-slate-300 hover:text-white transition"
                >
                  Select All Peers
                </button>
                <button
                  type="button"
                  onClick={() => setSelectedCountries([])}
                  className="px-2.5 py-1 rounded bg-slate-900 border border-slate-700 text-slate-400 hover:text-white transition"
                >
                  US Only
                </button>
              </div>
            </div>

            {/* Country Toggle Pills */}
            <div className="flex flex-wrap gap-2 font-mono text-xs">
              <span className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full border border-cyan-500/60 bg-cyan-950/50 text-cyan-300 font-bold">
                <span className="h-2.5 w-2.5 rounded-full bg-cyan-400" />
                USA (Baseline)
              </span>
              {PEER_COUNTRIES.map((iso) => {
                const active = selectedCountries.includes(iso);
                const col = COUNTRY_COLORS[iso] || "#94a3b8";
                return (
                  <button
                    key={iso}
                    type="button"
                    onClick={() => toggleCountry(iso)}
                    className={`inline-flex items-center gap-1.5 px-3 py-1 rounded-full border transition ${
                      active
                        ? "bg-slate-900 text-slate-100 border-slate-600"
                        : "bg-slate-950/60 text-slate-500 border-slate-800/80 hover:text-slate-300"
                    }`}
                  >
                    <span className="h-2 w-2 rounded-full" style={{ backgroundColor: active ? col : "#475569" }} />
                    <span>{iso} ({COUNTRY_NAMES[iso]})</span>
                  </button>
                );
              })}
            </div>

            <div className="h-[420px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={chart2ASeries} margin={{ top: 10, right: 20, left: 0, bottom: 5 }}>
                  <CartesianGrid stroke="#1e293b" strokeDasharray="3 3" vertical={false} />
                  <XAxis dataKey="calendar_quarter" stroke="#64748b" tick={{ fontSize: 11 }} minTickGap={18} />
                  <YAxis stroke="#94a3b8" tick={{ fontSize: 11 }} tickFormatter={(v) => `${v}%`} />
                  <Tooltip content={<BuybackTooltip />} />
                  <Legend wrapperStyle={{ fontSize: "12px", fontFamily: "monospace" }} />
                  <ReferenceLine y={0} stroke="#475569" strokeDasharray="4 4" />

                  <Line
                    type="monotone"
                    dataKey="USA"
                    name="USA (Baseline)"
                    stroke={COUNTRY_COLORS.USA}
                    strokeWidth={3}
                    dot={false}
                    connectNulls
                  />

                  {selectedCountries.map((iso) => (
                    <Line
                      key={iso}
                      type="monotone"
                      dataKey={iso}
                      name={`${iso} (${COUNTRY_NAMES[iso]})`}
                      stroke={COUNTRY_COLORS[iso] || "#94a3b8"}
                      strokeWidth={2}
                      dot={false}
                      connectNulls
                    />
                  ))}
                  <Brush dataKey="calendar_quarter" height={24} stroke="#0891b2" fill="#090d16" />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </div>

          {/* TABLE 2: Global Country Buyback Comparison Table */}
          <div className="rounded-2xl bg-[#0c121e] border border-slate-800 p-5 shadow-xl space-y-4">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-slate-800/80 pb-3">
              <div>
                <h2 className="text-sm font-bold font-mono text-slate-100">
                  Table 2: Global Country Buyback Comparison ({globalTableRows.length} rows)
                </h2>
                <p className="text-xs font-mono text-slate-400">
                  USD-converted corporate repurchases paired with spread vs. US ROC (pts), % of SPY Cap, and World Bank / FRED Country Annual GDP %.
                </p>
              </div>

              <div className="flex flex-wrap items-center gap-2 font-mono text-xs">
                <div className="inline-flex items-center gap-1.5 bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1">
                  <Filter className="h-3.5 w-3.5 text-slate-400" />
                  <select
                    value={globalTableFilter}
                    onChange={(e) => setGlobalTableFilter(e.target.value)}
                    className="bg-transparent text-slate-200 focus:outline-none"
                  >
                    <option value="ALL" className="bg-slate-900">All Countries (6)</option>
                    {(countriesData?.countries || ["USA", ...PEER_COUNTRIES]).map((c: string) => (
                      <option key={c} value={c} className="bg-slate-900">
                        {c} • {COUNTRY_NAMES[c] || c}
                      </option>
                    ))}
                  </select>
                </div>

                <button
                  type="button"
                  onClick={() =>
                    downloadCsv(
                      `global_buybacks_${startQuarter}_${endQuarter}.csv`,
                      [
                        "Quarter",
                        "Period End",
                        "Country",
                        "Buybacks ($B USD)",
                        "TTM ($B USD)",
                        "YoY ROC (%)",
                        "QoQ ROC (%)",
                        "TTM YoY ROC (%)",
                        "vs US ROC (pts)",
                        "% of SPY Cap",
                        "% of Country Annual GDP",
                        "Constituents",
                      ],
                      globalTableRows.map((r: any) => [
                        r.calendar_quarter,
                        r.period_end,
                        r.country_iso3,
                        r.gross_buybacks_usd_bn,
                        r.ttm_buybacks_usd_bn,
                        r.yoy_roc_pct,
                        r.qoq_roc_pct,
                        r.ttm_yoy_roc_pct,
                        r.spread_vs_us_roc_pts,
                        r.pct_of_spy_cap,
                        r.pct_of_country_gdp,
                        r.constituent_count,
                      ])
                    )
                  }
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-200 transition"
                >
                  <Download className="h-3.5 w-3.5" />
                  <span>Export CSV</span>
                </button>
              </div>
            </div>

            <div className="overflow-x-auto max-h-[480px] rounded-xl border border-slate-800/80">
              <table className="w-full text-left border-collapse font-mono text-xs">
                <thead className="bg-slate-900/95 sticky top-0 z-10 border-b border-slate-800 text-slate-400">
                  <tr>
                    {[
                      ["calendar_quarter", "Quarter / Date"],
                      ["country_iso3", "Country"],
                      ["gross_buybacks_usd_bn", "Buybacks ($B USD)"],
                      ["ttm_buybacks_usd_bn", "TTM ($B USD)"],
                      ["yoy_roc_pct", "YoY ROC (%)"],
                      ["qoq_roc_pct", "QoQ ROC (%)"],
                      ["ttm_yoy_roc_pct", "TTM YoY (%)"],
                      ["spread_vs_us_roc_pts", "vs. US ROC (pts)"],
                      ["pct_of_spy_cap", "% of SPY Cap"],
                      ["pct_of_country_gdp", "% of Country Annual GDP"],
                    ].map(([col, lbl]) => (
                      <th
                        key={col}
                        onClick={() => handleSortGlobal(col)}
                        className="px-3 py-2.5 cursor-pointer hover:text-cyan-300 select-none whitespace-nowrap"
                      >
                        <span className="inline-flex items-center gap-1">
                          {lbl}
                          <ArrowUpDown className="h-3 w-3 opacity-50" />
                        </span>
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60 text-slate-300">
                  {globalTableRows.slice(0, 250).map((r: any) => (
                    <tr key={`${r.calendar_quarter}-${r.country_iso3}`} className="hover:bg-slate-900/50 transition">
                      <td className="px-3 py-2 whitespace-nowrap font-semibold text-cyan-300">
                        {r.calendar_quarter}
                        <span className="text-[10px] text-slate-500 ml-1.5">{r.period_end}</span>
                      </td>
                      <td className="px-3 py-2 whitespace-nowrap font-bold" style={{ color: COUNTRY_COLORS[r.country_iso3] || "#f8fafc" }}>
                        {r.country_iso3}
                        <span className="text-[10px] text-slate-500 ml-1.5 font-normal">({r.constituent_count})</span>
                      </td>
                      <td className="px-3 py-2 whitespace-nowrap font-bold text-white">
                        {fmtUsdBn(r.gross_buybacks_usd_bn)}
                      </td>
                      <td className="px-3 py-2 whitespace-nowrap text-slate-300">
                        {fmtUsdBn(r.ttm_buybacks_usd_bn)}
                      </td>
                      <td
                        className={`px-3 py-2 whitespace-nowrap font-semibold ${
                          (r.yoy_roc_pct ?? 0) >= 0 ? "text-emerald-400" : "text-rose-400"
                        }`}
                      >
                        {fmtSigned(r.yoy_roc_pct, 1, "%")}
                      </td>
                      <td
                        className={`px-3 py-2 whitespace-nowrap ${
                          (r.qoq_roc_pct ?? 0) >= 0 ? "text-emerald-300" : "text-rose-300"
                        }`}
                      >
                        {fmtSigned(r.qoq_roc_pct, 1, "%")}
                      </td>
                      <td
                        className={`px-3 py-2 whitespace-nowrap ${
                          (r.ttm_yoy_roc_pct ?? 0) >= 0 ? "text-emerald-400" : "text-rose-400"
                        }`}
                      >
                        {fmtSigned(r.ttm_yoy_roc_pct, 1, "%")}
                      </td>
                      <td
                        className={`px-3 py-2 whitespace-nowrap font-semibold ${
                          r.country_iso3 === "USA"
                            ? "text-slate-500"
                            : (r.spread_vs_us_roc_pts ?? 0) >= 0
                              ? "text-emerald-400"
                              : "text-rose-400"
                        }`}
                      >
                        {r.country_iso3 === "USA" ? "0.0 pts (Base)" : fmtSigned(r.spread_vs_us_roc_pts, 1, " pts")}
                      </td>
                      <td className="px-3 py-2 whitespace-nowrap text-emerald-300">
                        {fmtNum(r.pct_of_spy_cap, 2, "%")}
                      </td>
                      <td className="px-3 py-2 whitespace-nowrap text-amber-300">
                        {fmtNum(r.pct_of_country_gdp, 2, "%")}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      <SectionVerdictAdvisor
        sectionTitle="Corporate Share Buybacks • Liquidity Impulse &amp; Breadth Verdict"
        whatItMeans="Measures mechanical corporate demand (repurchase USD &amp; % of SPY market cap / GDP) across 11 US GICS sectors and global equity hubs from audited SEC EDGAR cash-flow filings."
        ifItChanges="When YoY buyback RoC decelerates alongside falling US Net Liquidity, the marginal equity bid weakens and high-multiple indexes lose structural downside support."
        verdict={
          usMacroData?.summary
            ? `Latest US Corporate Buyback Impulse: ${usMacroData.summary.latest_yoy_roc_pct != null ? `${Number(usMacroData.summary.latest_yoy_roc_pct) >= 0 ? "+" : ""}${Number(usMacroData.summary.latest_yoy_roc_pct).toFixed(1)}% YoY` : "Active"} (${usMacroData.summary.latest_quarter || "Latest Quarter"}) under ${regimeCtx.hedgeye_monthly_quad_label || "Global"} regime.`
            : "Awaiting live SEC EDGAR XBRL buyback aggregation."
        }
        lookNext={[
          "/command-summary Synthetic PROFIT_MARGIN_LEAD & T-Bill issuance mix",
          "/options-lab Blackout periods & SPY VRP around quarterly earnings waves",
          "/stock-analysis Net buyback + dividend yield in single-stock X-Ray",
        ]}
        tone="cyan"
      />
    </div>
  );
}
