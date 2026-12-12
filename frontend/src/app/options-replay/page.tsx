"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { getApiUrl } from "@/lib/api";
import { MetricTip } from "@/components/FinancialTooltip";
import { GlobalMacroRibbon } from "@/components/GlobalMacroRibbon";
import { SectionVerdictAdvisor } from "@/components/SectionVerdictAdvisor";
import {
  CandlestickSeries,
  ColorType,
  HistogramSeries,
  LineSeries,
  LineStyle,
  LineType,
  createChart,
  createSeriesMarkers,
  type IChartApi,
  type SeriesMarker,
  type Time,
} from "lightweight-charts";
import {
  ResponsiveContainer,
  ComposedChart,
  Bar,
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
  Activity,
  BookOpen,
  Calendar,
  ChevronDown,
  ChevronUp,
  Database,
  Layers,
  RefreshCw,
  Search,
  Sparkles,
  TrendingUp,
  X,
  Zap,
} from "lucide-react";

const DEFAULT_BASE_TICKERS = [
  "SPY",
  "QQQ",
  "IWM",
  "TLT",
  "HYG",
  "GLD",
  "XLE",
  "NVDA",
  "AAPL",
  "EEM",
];

type SubPaneMode = "cash_vol" | "net_gex" | "vrp_z" | "vix_slope" | "weekly_macd" | "departure_z";
type StrikeTab = "split_gex" | "oi_vs_vgex" | "oi_vs_vol" | "vanna" | "charm";

const STRENGTH_BADGE: Record<string, string> = {
  Strong: "bg-rose-950/80 text-rose-300 border-rose-500/60 font-bold",
  Moderate: "bg-amber-950/70 text-amber-300 border-amber-500/50 font-semibold",
  Weak: "bg-slate-800/90 text-slate-300 border-slate-600/60",
};

const VOL_BADGE: Record<string, string> = {
  Weak: "bg-blue-950/80 text-blue-300 border-blue-500/50",
  Usual: "bg-slate-800/90 text-slate-300 border-slate-600/60",
  Strong: "bg-rose-950/80 text-rose-300 border-rose-500/60 font-bold",
};

const VERDICT_BADGE: Record<string, string> = {
  CONFIRMED: "bg-emerald-950/85 text-emerald-300 border-emerald-500/60",
  OVERRIDDEN: "bg-amber-950/85 text-amber-300 border-amber-500/60",
  WHIPSAW: "bg-rose-950/85 text-rose-300 border-rose-500/60",
  NEUTRAL: "bg-slate-800/90 text-slate-300 border-slate-600/60",
};

const TAG_SEVERITY_CLS: Record<string, string> = {
  POSITIVE: "bg-emerald-950/70 text-emerald-200 border-emerald-500/40",
  AMBER: "bg-amber-950/70 text-amber-200 border-amber-500/40",
  NEGATIVE: "bg-rose-950/70 text-rose-200 border-rose-500/40",
};

function fmtNum(v: number | null | undefined, digits = 2, suffix = ""): string {
  if (v == null || !Number.isFinite(Number(v))) return "—";
  return `${Number(v).toFixed(digits)}${suffix}`;
}

function fmtSigned(v: number | null | undefined, digits = 2, suffix = ""): string {
  if (v == null || !Number.isFinite(Number(v))) return "—";
  const n = Number(v);
  return `${n >= 0 ? "+" : ""}${n.toFixed(digits)}${suffix}`;
}

function fmtAdvUsdM(usdM: number | null | undefined): string {
  if (usdM == null || !Number.isFinite(Number(usdM))) return "—";
  const v = Number(usdM);
  if (v >= 1000) return `$${(v / 1000).toFixed(2)}B`;
  return `$${v.toFixed(0)}M`;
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

function StrikeTooltip({ active, payload }: any) {
  if (!active || !payload || !payload.length) return null;
  const d = payload[0]?.payload;
  if (!d) return null;
  return (
    <div className="rounded-lg border border-slate-700 bg-[#0b1220]/95 p-3 shadow-2xl text-[11px] font-mono space-y-1 min-w-[220px]">
      <div className="flex items-center justify-between border-b border-slate-800 pb-1">
        <span className="font-bold text-white">Strike ${Number(d.strike).toFixed(2)}</span>
        <span className={Number(d.dist_from_spot_pct) >= 0 ? "text-emerald-400" : "text-rose-400"}>
          {Number(d.dist_from_spot_pct) >= 0 ? "+" : ""}
          {d.dist_from_spot_pct}% vs Spot
        </span>
      </div>
      <div className="grid grid-cols-2 gap-x-3 gap-y-0.5">
        <span className="text-slate-400">Call GEX:</span>
        <span className="text-right text-emerald-400">{fmtSigned(d.call_gex_m, 2, "M")}</span>
        <span className="text-slate-400">Put GEX:</span>
        <span className="text-right text-rose-400">{fmtNum(d.put_gex_m, 2, "M")}</span>
        <span className="text-slate-200 font-bold">Net OI GEX:</span>
        <span className="text-right text-white font-bold">{fmtSigned(d.net_gex_m, 2, "M")}</span>
        <span className="text-amber-300">Daily vGEX:</span>
        <span className="text-right text-amber-300 font-bold">{fmtSigned(d.net_vgex_m, 2, "M")}</span>
        <span className="text-cyan-300">Vanna (VEX):</span>
        <span className="text-right text-cyan-300">{fmtSigned(d.net_vanna_m, 2, "M")}</span>
        <span className="text-purple-300">Charm (CEX):</span>
        <span className="text-right text-purple-300">{fmtSigned(d.net_charm_m, 2, "M")}</span>
      </div>
      <div className="pt-1 border-t border-slate-800 flex items-center justify-between text-[10px] text-slate-400">
        <span>OI: {Number(d.total_oi || 0).toLocaleString()}</span>
        <span>Vol: {Number(d.total_vol || 0).toLocaleString()}</span>
        <span className="text-amber-300">{d.vol_to_oi_ratio}x</span>
      </div>
    </div>
  );
}

export default function OptionsReplayPage() {
  const [selectedTicker, setSelectedTicker] = useState<string>("SPY");
  const [customInput, setCustomInput] = useState<string>("");
  const [payload, setPayload] = useState<any>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Overlay & sub-pane toggles
  const [showOpexFlags, setShowOpexFlags] = useState<boolean>(true);
  const [showHighImpactPins, setShowHighImpactPins] = useState<boolean>(true);
  const [showWallsOverlay, setShowWallsOverlay] = useState<boolean>(true);
  const [subPane, setSubPane] = useState<SubPaneMode>("cash_vol");

  // 60fps crosshair day lookup without re-rendering chart
  const [hoveredDate, setHoveredDate] = useState<string | null>(null);
  const [pinnedDate, setPinnedDate] = useState<string | null>(null);

  // Click-to-inspect Historical Strike Ladder drawer
  const [drawerOpen, setDrawerOpen] = useState<boolean>(false);
  const [drawerDate, setDrawerDate] = useState<string | null>(null);
  const [strikeData, setStrikeData] = useState<any>(null);
  const [strikeLoading, setStrikeLoading] = useState<boolean>(false);
  const [strikeTab, setStrikeTab] = useState<StrikeTab>("split_gex");
  const [guideOpen, setGuideOpen] = useState<boolean>(false);

  // Backfill job state
  const [backfillStatus, setBackfillStatus] = useState<any>(null);

  const chartContainerRef = useRef<HTMLDivElement | null>(null);
  const chartInstanceRef = useRef<IChartApi | null>(null);
  const dayMapRef = useRef<Map<string, any>>(new Map());

  const loadReplay = async (tk: string) => {
    setLoading(true);
    setErrorMsg(null);
    setDrawerOpen(false);
    setStrikeData(null);
    try {
      const res = await fetch(getApiUrl(`/api/v1/options-replay/${encodeURIComponent(tk)}?days=252`), {
        cache: "no-store",
      });
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }
      const js = await res.json();
      setPayload(js);
      setBackfillStatus(js.backfill_status || null);
      const tl: any[] = js.timeline || [];
      const m = new Map<string, any>();
      tl.forEach((d) => {
        if (d?.date) m.set(d.date, d);
      });
      dayMapRef.current = m;
      const latestDate = tl.length > 0 ? tl[tl.length - 1].date : null;
      setHoveredDate(latestDate);
      setPinnedDate(latestDate);
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to load historical options replay.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadReplay(selectedTicker);
    const onGlobalRefresh = () => loadReplay(selectedTicker);
    window.addEventListener("macro-nowcast-global-refresh", onGlobalRefresh);
    return () => window.removeEventListener("macro-nowcast-global-refresh", onGlobalRefresh);
  }, [selectedTicker]);

  // Poll backfill status while a background backfill task is active
  useEffect(() => {
    if (!backfillStatus?.running) return;
    const timer = setInterval(async () => {
      try {
        const res = await fetch(
          getApiUrl(`/api/v1/options-replay/backfill-status/${encodeURIComponent(selectedTicker)}`),
          { cache: "no-store" }
        );
        if (!res.ok) return;
        const st = await res.json();
        setBackfillStatus(st);
        if (!st.running) {
          clearInterval(timer);
          loadReplay(selectedTicker);
        }
      } catch {
        // Ignore transient poll errors
      }
    }, 2500);
    return () => clearInterval(timer);
  }, [backfillStatus?.running, selectedTicker]);

  const triggerBackfill = async () => {
    try {
      const res = await fetch(
        getApiUrl(`/api/v1/options-replay/backfill/${encodeURIComponent(selectedTicker)}?days=252`),
        { method: "POST" }
      );
      if (res.ok) {
        const js = await res.json();
        setBackfillStatus({
          ticker: selectedTicker,
          running: js.status === "started" || js.status === "already_running",
          status: js.status === "started" ? "SEEDING_MACRO_VOL" : js.status,
          completed_days: js.completed_days || 0,
          total_days: js.total_days || 252,
          fetched_days: js.fetched_days || 0,
        });
      }
    } catch {
      // Ignore request error
    }
  };

  const inspectDateStrikes = async (dateStr: string) => {
    if (!dateStr) return;
    setDrawerOpen(true);
    setDrawerDate(dateStr);
    setPinnedDate(dateStr);
    setStrikeLoading(true);
    try {
      const res = await fetch(
        getApiUrl(`/api/v1/options-replay/${encodeURIComponent(selectedTicker)}/strikes/${dateStr}`),
        { cache: "no-store" }
      );
      if (res.ok) {
        const js = await res.json();
        setStrikeData(js);
      } else {
        setStrikeData({ available: false, trade_date: dateStr, reason: "FETCH_ERROR" });
      }
    } catch {
      setStrikeData({ available: false, trade_date: dateStr, reason: "NETWORK_ERROR" });
    } finally {
      setStrikeLoading(false);
    }
  };

  const timeline: any[] = useMemo(() => payload?.timeline || [], [payload]);

  // Build / Update TradingView lightweight-charts canvas
  useEffect(() => {
    const container = chartContainerRef.current;
    if (!container || timeline.length === 0) return;

    if (chartInstanceRef.current) {
      chartInstanceRef.current.remove();
      chartInstanceRef.current = null;
    }

    const chart = createChart(container, {
      width: container.clientWidth,
      height: 460,
      layout: {
        background: { type: ColorType.Solid, color: "#090e18" },
        textColor: "#94a3b8",
        fontFamily: "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace",
        fontSize: 11,
      },
      grid: {
        vertLines: { color: "#111a2c" },
        horzLines: { color: "#111a2c" },
      },
      crosshair: {
        vertLine: { color: "#38bdf8", width: 1, style: LineStyle.Dashed },
        horzLine: { color: "#38bdf8", width: 1, style: LineStyle.Dashed },
      },
      rightPriceScale: {
        borderColor: "#1e293b",
        scaleMargins: { top: 0.08, bottom: 0.27 },
      },
      timeScale: {
        borderColor: "#1e293b",
        timeVisible: false,
        rightOffset: 4,
      },
    });
    chartInstanceRef.current = chart;

    const candleSeries = chart.addSeries(CandlestickSeries, {
      upColor: "#10b981",
      downColor: "#f43f5e",
      borderUpColor: "#10b981",
      borderDownColor: "#f43f5e",
      wickUpColor: "#10b981",
      wickDownColor: "#f43f5e",
    });

    candleSeries.setData(
      timeline.map((d) => ({
        time: d.date as Time,
        open: Number(d.open ?? d.close ?? 0),
        high: Number(d.high ?? d.close ?? 0),
        low: Number(d.low ?? d.close ?? 0),
        close: Number(d.close ?? 0),
      }))
    );

    // Step-line overlays for OI Walls & Gamma Flip
    if (showWallsOverlay) {
      const cwData = timeline
        .filter((d) => d.oi_call_wall != null)
        .map((d) => ({ time: d.date as Time, value: Number(d.oi_call_wall) }));
      const pwData = timeline
        .filter((d) => d.oi_put_wall != null)
        .map((d) => ({ time: d.date as Time, value: Number(d.oi_put_wall) }));
      const flipData = timeline
        .filter((d) => d.gamma_flip != null)
        .map((d) => ({ time: d.date as Time, value: Number(d.gamma_flip) }));

      if (cwData.length > 0) {
        const cwSeries = chart.addSeries(LineSeries, {
          color: "#10b981",
          lineWidth: 2,
          lineType: LineType.WithSteps,
          lineStyle: LineStyle.Dotted,
          priceLineVisible: false,
          lastValueVisible: true,
          title: "Call Wall",
        });
        cwSeries.setData(cwData);
      }
      if (pwData.length > 0) {
        const pwSeries = chart.addSeries(LineSeries, {
          color: "#f43f5e",
          lineWidth: 2,
          lineType: LineType.WithSteps,
          lineStyle: LineStyle.Dotted,
          priceLineVisible: false,
          lastValueVisible: true,
          title: "Put Wall",
        });
        pwSeries.setData(pwData);
      }
      if (flipData.length > 0) {
        const flipSeries = chart.addSeries(LineSeries, {
          color: "#f59e0b",
          lineWidth: 2,
          lineType: LineType.WithSteps,
          lineStyle: LineStyle.Dashed,
          priceLineVisible: false,
          lastValueVisible: true,
          title: "Gamma Flip",
        });
        flipSeries.setData(flipData);
      }
    }

    // Native Markers: OPEX Flags & High-Impact Pins
    const markers: SeriesMarker<Time>[] = [];
    for (const d of timeline) {
      if (showOpexFlags && d.is_monthly_opex) {
        markers.push({
          time: d.date as Time,
          position: "aboveBar",
          color: d.is_quarterly_opex ? "#f59e0b" : "#38bdf8",
          shape: "circle",
          text: d.is_quarterly_opex ? "Q-OPEX" : "M-OPEX",
          size: 1,
        });
      } else if (showOpexFlags && d.is_post_opex_unpin) {
        markers.push({
          time: d.date as Time,
          position: "belowBar",
          color: "#a855f7",
          shape: "arrowUp",
          text: "UNPIN",
          size: 1,
        });
      }
      if (showHighImpactPins && d.is_high_impact_day && !d.is_monthly_opex) {
        markers.push({
          time: d.date as Time,
          position: "belowBar",
          color: "#f43f5e",
          shape: "square",
          text: "⚡",
          size: 1,
        });
      }
    }
    if (markers.length > 0) {
      createSeriesMarkers(candleSeries, markers);
    }

    // Synchronized Lower Histogram Sub-Pane
    const subSeries = chart.addSeries(HistogramSeries, {
      priceScaleId: "sub",
      priceFormat: subPane === "cash_vol" ? { type: "volume" } : { type: "price", precision: 2, minMove: 0.01 },
      priceLineVisible: false,
      lastValueVisible: false,
    });
    chart.priceScale("sub").applyOptions({
      scaleMargins: { top: 0.77, bottom: 0.0 },
    });

    const subData = timeline.map((d) => {
      if (subPane === "cash_vol") {
        const val = Number(d.cash_volume_usd_m ?? 0);
        const reg = String(d.vol_regime_label || "Usual");
        const color = reg === "Weak" ? "rgba(59,130,246,0.75)" : reg === "Strong" ? "rgba(244,63,94,0.85)" : "rgba(100,116,139,0.65)";
        return { time: d.date as Time, value: val, color };
      }
      if (subPane === "net_gex") {
        const val = Number(d.net_gex_m ?? 0);
        return {
          time: d.date as Time,
          value: val,
          color: val >= 0 ? "rgba(16,185,129,0.8)" : "rgba(244,63,94,0.85)",
        };
      }
      if (subPane === "vrp_z") {
        const val = Number(d.macro_vol?.vrp_z_252d ?? 0);
        const color = val >= 2.0 || val <= -1.5 ? "rgba(244,63,94,0.85)" : val >= 0.5 ? "rgba(16,185,129,0.8)" : "rgba(56,189,248,0.65)";
        return { time: d.date as Time, value: val, color };
      }
      if (subPane === "weekly_macd") {
        const val = Number(d.weekly_macd_hist ?? 0);
        return {
          time: d.date as Time,
          value: val,
          color: val >= 0 ? "rgba(16,185,129,0.8)" : "rgba(244,63,94,0.85)",
        };
      }
      if (subPane === "departure_z") {
        const z = Number(d.departure_z_3y ?? 0);
        const color = z <= -2.0 ? "rgba(16,185,129,0.9)" : z >= 2.0 ? "rgba(244,63,94,0.9)" : "rgba(56,189,248,0.7)";
        return { time: d.date as Time, value: z, color };
      }
      // vix_slope
      const slope = Number(d.macro_vol?.term_slope_30_93 ?? 0.95);
      return {
        time: d.date as Time,
        value: slope,
        color: slope > 1.02 ? "rgba(244,63,94,0.9)" : slope < 0.9 ? "rgba(16,185,129,0.8)" : "rgba(245,158,11,0.7)",
      };
    });
    subSeries.setData(subData);

    if (subPane === "weekly_macd") {
      const macdLine = chart.addSeries(LineSeries, {
        priceScaleId: "sub",
        color: "#38bdf8",
        lineWidth: 1,
        priceLineVisible: false,
        lastValueVisible: false,
      });
      const macdSig = chart.addSeries(LineSeries, {
        priceScaleId: "sub",
        color: "#f59e0b",
        lineWidth: 1,
        priceLineVisible: false,
        lastValueVisible: false,
      });
      macdLine.setData(timeline.map((d) => ({ time: d.date as Time, value: Number(d.weekly_macd_line ?? 0) })));
      macdSig.setData(timeline.map((d) => ({ time: d.date as Time, value: Number(d.weekly_macd_signal ?? 0) })));
    }

    chart.timeScale().fitContent();

    chart.subscribeCrosshairMove((param) => {
      if (param?.time && typeof param.time === "string") {
        if (dayMapRef.current.has(param.time)) {
          setHoveredDate(param.time);
        }
      }
    });

    chart.subscribeClick((param) => {
      if (param?.time && typeof param.time === "string" && dayMapRef.current.has(param.time)) {
        inspectDateStrikes(param.time);
      }
    });

    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        const w = Math.floor(entry.contentRect.width);
        if (w > 100 && chartInstanceRef.current) {
          chartInstanceRef.current.applyOptions({ width: w });
        }
      }
    });
    ro.observe(container);

    return () => {
      ro.disconnect();
      if (chartInstanceRef.current) {
        chartInstanceRef.current.remove();
        chartInstanceRef.current = null;
      }
    };
  }, [timeline, showOpexFlags, showHighImpactPins, showWallsOverlay, subPane]);

  const activeDay = useMemo(() => {
    const key = hoveredDate || pinnedDate;
    if (key && dayMapRef.current.has(key)) return dayMapRef.current.get(key);
    return timeline.length > 0 ? timeline[timeline.length - 1] : null;
  }, [hoveredDate, pinnedDate, timeline]);

  const ladder = useMemo(() => strikeData?.strike_ladder || [], [strikeData]);
  const dynamicBarSize = Math.max(4, Math.min(14, Math.floor(340 / Math.max(1, ladder.length))));
  const spotRef = nearestStrike(ladder, strikeData?.spot_price);
  const flipRef = nearestStrike(ladder, strikeData?.gamma_flip);
  const cwRef = nearestStrike(ladder, strikeData?.oi_call_wall);
  const pwRef = nearestStrike(ladder, strikeData?.oi_put_wall);

  const hitStats = payload?.hit_rate_stats || {};
  const baseTickers: string[] = payload?.base_layer_tickers || DEFAULT_BASE_TICKERS;

  const handleCustomSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const clean = customInput.trim().toUpperCase();
    if (!clean) return;
    setSelectedTicker(clean);
    setCustomInput("");
  };

  return (
    <div className="w-[min(calc(100vw-2rem),1720px)] relative left-1/2 -translate-x-1/2 space-y-3 pb-10">
      <GlobalMacroRibbon compact />
      {/* Header + 1Y Postmortem Hit-Rate Strip */}
      <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-xl sm:text-2xl font-black tracking-tight text-white">
                Historical Options Replay &amp; Postmortem Academy
              </h1>
              <span className="px-2 py-0.5 rounded-full text-[11px] font-mono font-bold bg-cyan-950/80 border border-cyan-500/40 text-cyan-300">
                252-DAY DAILY LEDGER
              </span>
            </div>
            <p className="text-xs text-slate-400 mt-0.5">
              Hover any candle for 60fps dealer GEX, vGEX, Vanna, Charm, Cash Volume &amp; deterministic T-1 postmortem verdicts. Click a candle to inspect that historical day&apos;s strike ladder.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <Link
              href="/options-lab"
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-900 hover:bg-slate-800 border border-slate-700 text-xs font-mono text-cyan-300 transition"
            >
              <Activity className="w-3.5 h-3.5" /> Live Dual-Clock Lab
            </Link>
            <button
              onClick={triggerBackfill}
              disabled={Boolean(backfillStatus?.running)}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-cyan-950/90 hover:bg-cyan-900 border border-cyan-500/50 text-xs font-mono font-bold text-cyan-200 disabled:opacity-50 transition"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${backfillStatus?.running ? "animate-spin" : ""}`} />
              {backfillStatus?.running
                ? `Backfilling ${backfillStatus.completed_days || 0}/${backfillStatus.total_days || 252}...`
                : `Backfill 1Y (${selectedTicker})`}
            </button>
          </div>
        </div>

        {/* Row 1: Ticker Pills + Custom Input */}
        <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-slate-800/80">
          <div className="flex flex-wrap items-center gap-1.5">
            {baseTickers.map((tk) => (
              <button
                key={tk}
                onClick={() => setSelectedTicker(tk)}
                className={`px-2.5 py-1 rounded-md text-xs font-mono transition border ${
                  selectedTicker === tk
                    ? "bg-cyan-500/20 border-cyan-400 text-cyan-200 font-bold"
                    : "bg-slate-900/90 border-slate-800 text-slate-400 hover:text-slate-200 hover:border-slate-700"
                }`}
              >
                {tk}
              </button>
            ))}
            {!baseTickers.includes(selectedTicker) && (
              <span className="px-2.5 py-1 rounded-md text-xs font-mono bg-cyan-500/20 border border-cyan-400 text-cyan-200 font-bold">
                {selectedTicker}
              </span>
            )}
            <form onSubmit={handleCustomSubmit} className="inline-flex items-center ml-1">
              <div className="relative flex items-center">
                <Search className="w-3.5 h-3.5 text-slate-500 absolute left-2 pointer-events-none" />
                <input
                  type="text"
                  value={customInput}
                  onChange={(e) => setCustomInput(e.target.value.toUpperCase())}
                  placeholder="Custom ticker..."
                  maxLength={10}
                  className="pl-7 pr-2 py-1 w-32 rounded-l-md bg-slate-950 border border-slate-700 text-xs font-mono text-white placeholder:text-slate-600 focus:outline-none focus:border-cyan-500"
                />
                <button
                  type="submit"
                  className="px-2.5 py-1 rounded-r-md bg-slate-800 hover:bg-slate-700 border border-l-0 border-slate-700 text-xs font-mono text-slate-200"
                >
                  Load
                </button>
              </div>
            </form>
            {payload?.zulauf_momentum?.available && (
              <span
                className={`px-2 py-0.5 rounded border text-[11px] font-mono font-bold ${
                  payload.zulauf_momentum.tone === "rose"
                    ? "bg-rose-950/70 border-rose-500/50 text-rose-300"
                    : payload.zulauf_momentum.tone === "amber"
                      ? "bg-amber-950/70 border-amber-500/50 text-amber-300"
                      : payload.zulauf_momentum.tone === "emerald"
                        ? "bg-emerald-950/70 border-emerald-500/50 text-emerald-300"
                        : "bg-slate-900 border-slate-700 text-slate-300"
                }`}
                title={payload.zulauf_momentum.plain_english}
              >
                <MetricTip term="ZULAUF WEEKLY MACD">
                  {payload.zulauf_momentum.badge_label} ({Number(payload.zulauf_momentum.departure_z_3y ?? 0) >= 0 ? "+" : ""}
                  {payload.zulauf_momentum.departure_z_3y}σ)
                </MetricTip>
              </span>
            )}
          </div>

          {/* 1Y Hit-Rate Strip */}
          <div className="flex flex-wrap items-center gap-2 text-[11px] font-mono">
            <span className="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-slate-300">
              <Database className="w-3 h-3 inline mr-1 text-cyan-400" />
              Chains: <strong className="text-white">{hitStats.marketdata_days ?? 0}</strong>/{hitStats.total_days ?? 0}d
            </span>
            <span className="px-2 py-0.5 rounded border bg-emerald-950/60 border-emerald-500/40 text-emerald-300">
              <MetricTip term="POSTMORTEM VERDICT">Confirmed:</MetricTip>{" "}
              <strong>{hitStats.confirmed_pct ?? 0}%</strong>
            </span>
            <span className="px-2 py-0.5 rounded border bg-amber-950/60 border-amber-500/40 text-amber-300">
              Overridden Cash Vol: <strong>{hitStats.overridden_pct ?? 0}%</strong>
            </span>
            <span className="px-2 py-0.5 rounded border bg-rose-950/60 border-rose-500/40 text-rose-300">
              Whipsaw: <strong>{hitStats.whipsaw_pct ?? 0}%</strong>
            </span>
          </div>
        </div>

        {/* Row 2: Overlay Toggles & Sub-Pane Selector */}
        <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-slate-800/80 text-xs font-mono">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-slate-500 uppercase text-[10px]">Overlays:</span>
            <button
              onClick={() => setShowOpexFlags((v) => !v)}
              className={`px-2 py-1 rounded border transition ${
                showOpexFlags
                  ? "bg-cyan-950/80 border-cyan-500/60 text-cyan-200"
                  : "bg-slate-900 border-slate-800 text-slate-500"
              }`}
            >
              <Calendar className="w-3 h-3 inline mr-1" /> OPEX Flags
            </button>
            <button
              onClick={() => setShowHighImpactPins((v) => !v)}
              className={`px-2 py-1 rounded border transition ${
                showHighImpactPins
                  ? "bg-rose-950/70 border-rose-500/50 text-rose-200"
                  : "bg-slate-900 border-slate-800 text-slate-500"
              }`}
            >
              <Zap className="w-3 h-3 inline mr-1" /> High-Impact Pins ({hitStats.high_impact_days ?? 0})
            </button>
            <button
              onClick={() => setShowWallsOverlay((v) => !v)}
              className={`px-2 py-1 rounded border transition ${
                showWallsOverlay
                  ? "bg-emerald-950/70 border-emerald-500/50 text-emerald-200"
                  : "bg-slate-900 border-slate-800 text-slate-500"
              }`}
            >
              <Layers className="w-3 h-3 inline mr-1" /> OI Walls &amp; Flip
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-1">
            <span className="text-slate-500 uppercase text-[10px] mr-1">Sub-Pane:</span>
            {[
              { id: "cash_vol", label: "Cash Vol ($M)" },
              { id: "net_gex", label: "Net GEX ($M)" },
              { id: "vrp_z", label: "VRP 252d Z" },
              { id: "vix_slope", label: "VIX:VIX3M" },
              { id: "weekly_macd", label: "Wk MACD (8/17)" },
              { id: "departure_z", label: "20w Dep Z" },
            ].map((item) => (
              <button
                key={item.id}
                onClick={() => setSubPane(item.id as SubPaneMode)}
                className={`px-2 py-1 rounded border transition ${
                  subPane === item.id
                    ? "bg-cyan-950 border-cyan-500 text-cyan-200 font-bold"
                    : "bg-slate-900 border-slate-800 text-slate-400 hover:text-slate-200"
                }`}
              >
                {item.label}
              </button>
            ))}
          </div>
        </div>

        {payload && !payload.token_configured && (
          <div className="px-3 py-2 rounded-lg bg-amber-950/40 border border-amber-500/40 text-[11px] font-mono text-amber-200 flex flex-wrap items-center justify-between gap-2">
            <span>
              <strong>Notice:</strong> <code>MARKETDATA_API_TOKEN</code> is not set in backend <code>.env</code>. Showing full 252-day OHLCV, Real-Money Cash Volume ADV, OPEX Calendar &amp; Macro-Vol history. Add your token and click <strong>Backfill 1Y</strong> to hydrate historical option chains &amp; GEX walls.
            </span>
          </div>
        )}
      </div>

      {/* Main Interactive Candlestick + Synchronized Lower Histogram Chart */}
      <div className="rounded-xl bg-[#090e18] border border-slate-800 p-3 relative">
        {loading && (
          <div className="h-[460px] flex items-center justify-center text-xs font-mono text-slate-400">
            Loading 252-day historical replay ledger for {selectedTicker}...
          </div>
        )}
        {!loading && errorMsg && (
          <div className="h-[460px] flex items-center justify-center text-xs font-mono text-rose-400">
            Error loading replay data: {errorMsg}
          </div>
        )}
        {!loading && !errorMsg && timeline.length === 0 && (
          <div className="h-[460px] flex items-center justify-center text-xs font-mono text-slate-400">
            No replay rows found for {selectedTicker}. Click Backfill 1Y to populate.
          </div>
        )}
        <div
          ref={chartContainerRef}
          className={`w-full ${loading || errorMsg || timeline.length === 0 ? "hidden" : "block"}`}
          style={{ height: 460 }}
        />
        {!loading && timeline.length > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-2 pt-2 px-1 text-[10px] font-mono text-slate-400 border-t border-slate-800/80 mt-2">
            <div className="flex flex-wrap items-center gap-3">
              <span className="text-emerald-400">● OI Call Wall</span>
              <span className="text-rose-400">● OI Put Wall</span>
              <span className="text-amber-400">● Gamma Flip</span>
              <span className="text-cyan-400">● M-OPEX / Q-OPEX</span>
              <span className="text-purple-400">▲ Post-OPEX Unpin</span>
              <span className="text-rose-400">■ ⚡ High-Impact Day</span>
            </div>
            <div>
              Sub-Pane Legend:{" "}
              {subPane === "cash_vol" && (
                <span>
                  <span className="text-blue-400">Blue Weak &lt;80%</span> &bull;{" "}
                  <span className="text-slate-400">Gray Usual</span> &bull;{" "}
                  <span className="text-rose-400">Red Strong &gt;125% ADV</span>
                </span>
              )}
              {subPane === "net_gex" && <span>Green +GEX Cushion / Red −GEX Accelerator</span>}
              {subPane === "vrp_z" && <span>Green Healthy (+0.5σ..+1.8σ) / Red Stress</span>}
              {subPane === "vix_slope" && <span>Red Backwardation (&gt;1.02) / Green Steep Contango</span>}
              {subPane === "weekly_macd" && <span>Hist + Cyan Wk MACD(8,17) / Amber Signal(9)</span>}
              {subPane === "departure_z" && <span>Green Oversold (&le;−2σ) / Red Overbought (&ge;+2σ)</span>}
            </div>
          </div>
        )}
      </div>

      {/* Docked 4-Column Crosshair Bottom Status Bar */}
      {activeDay && (
        <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-3 grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-2.5 text-xs font-mono">
          {/* Col 1: Price, Volume & Event */}
          <div className="p-2.5 rounded-lg bg-[#090e18] border border-slate-800/90 space-y-1.5">
            <div className="flex items-center justify-between border-b border-slate-800 pb-1">
              <span className="text-[10px] uppercase tracking-wider text-slate-400 font-bold">
                1 &bull; Price, Volume &amp; Event
              </span>
              <span className="text-cyan-300 font-bold">{activeDay.date}</span>
            </div>
            <div className="grid grid-cols-2 gap-x-2 gap-y-0.5 text-[11px]">
              <span className="text-slate-400">Close / %:</span>
              <span className="text-right font-bold text-white">
                ${fmtNum(activeDay.close)}{" "}
                <span className={Number(activeDay.daily_return_pct || 0) >= 0 ? "text-emerald-400" : "text-rose-400"}>
                  ({fmtSigned(activeDay.daily_return_pct, 2, "%")})
                </span>
              </span>
              <span className="text-slate-400">OHLC Range:</span>
              <span className="text-right text-slate-300">
                ${fmtNum(activeDay.low)}–${fmtNum(activeDay.high)}
              </span>
              <span className="text-slate-400">
                <MetricTip term="CASH VOLUME ADV">Cash Vol:</MetricTip>
              </span>
              <span className="text-right text-white">
                {fmtAdvUsdM(activeDay.cash_volume_usd_m)}{" "}
                <span className="text-slate-400">({fmtNum(activeDay.vol_vs_adv_pct, 0, "%")})</span>
              </span>
              <span className="text-slate-400">20d ADV:</span>
              <span className="text-right text-slate-300">{fmtAdvUsdM(activeDay.adv_20d_usd_m)}</span>
              <span className="text-slate-400">Next OPEX:</span>
              <span className="text-right text-cyan-300">{activeDay.days_to_opex ?? "—"}d</span>
            </div>
            <div className="flex flex-wrap items-center gap-1 pt-1 border-t border-slate-800/80">
              <span className={`px-1.5 py-0.5 rounded border text-[10px] ${VOL_BADGE[activeDay.vol_regime_label || "Usual"] || VOL_BADGE.Usual}`}>
                Vol: {activeDay.vol_regime_label || "Usual"}
              </span>
              {activeDay.is_quarterly_opex && (
                <span className="px-1.5 py-0.5 rounded border text-[10px] bg-amber-950/70 border-amber-500/50 text-amber-300">
                  Q-OPEX
                </span>
              )}
              {activeDay.is_monthly_opex && !activeDay.is_quarterly_opex && (
                <span className="px-1.5 py-0.5 rounded border text-[10px] bg-cyan-950/70 border-cyan-500/50 text-cyan-300">
                  M-OPEX
                </span>
              )}
              {activeDay.is_post_opex_unpin && (
                <span className="px-1.5 py-0.5 rounded border text-[10px] bg-purple-950/70 border-purple-500/50 text-purple-300">
                  UNPIN
                </span>
              )}
            </div>
          </div>

          {/* Col 2: Dealer Plumbing (Prev-Day OI vs Daily Vol) */}
          <div className="p-2.5 rounded-lg bg-[#090e18] border border-slate-800/90 space-y-1.5">
            <div className="flex items-center justify-between border-b border-slate-800 pb-1">
              <span className="text-[10px] uppercase tracking-wider text-slate-400 font-bold">
                2 &bull; Dealer Plumbing
              </span>
              <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-900 border border-slate-700 text-slate-300">
                {activeDay.chain_source || "NONE"}
              </span>
            </div>
            {activeDay.chain_source && activeDay.chain_source !== "NONE" ? (
              <>
                <div className="grid grid-cols-2 gap-x-2 gap-y-0.5 text-[11px]">
                  <span className="text-slate-400"><MetricTip term="GEX">Net GEX:</MetricTip></span>
                  <span className="text-right">
                    <strong className={Number(activeDay.net_gex_m || 0) >= 0 ? "text-emerald-300" : "text-rose-300"}>
                      {fmtSigned(activeDay.net_gex_m, 1, "M")}
                    </strong>{" "}
                    <span className={`px-1 rounded border text-[9px] ${STRENGTH_BADGE[activeDay.gex_strength || "Weak"]}`}>
                      {activeDay.gex_strength}
                    </span>
                  </span>
                  <span className="text-slate-400">OI Put / Call Wall:</span>
                  <span className="text-right">
                    <span className="text-rose-300">${fmtNum(activeDay.oi_put_wall, 0)}</span> /{" "}
                    <span className="text-emerald-300">${fmtNum(activeDay.oi_call_wall, 0)}</span>
                  </span>
                  <span className="text-slate-400"><MetricTip term="VGEX REPRICING">vGEX Walls:</MetricTip></span>
                  <span className="text-right text-amber-300">
                    ${fmtNum(activeDay.vgex_put_wall, 0)} / ${fmtNum(activeDay.vgex_call_wall, 0)}
                  </span>
                  <span className="text-slate-400">Gamma Flip:</span>
                  <span className="text-right text-amber-300">${fmtNum(activeDay.gamma_flip, 2)}</span>
                  <span className="text-slate-400">Vanna / Charm:</span>
                  <span className="text-right text-cyan-300">
                    {fmtSigned(activeDay.net_vanna_m, 1, "M")} / {fmtSigned(activeDay.net_charm_m, 1, "M")}
                  </span>
                  <span className="text-slate-400"><MetricTip term="BL OPEX MAGNET">BL Magnet / -5%:</MetricTip></span>
                  <span className="text-right text-slate-200">
                    ${fmtNum(activeDay.bl_opex_mode, 1)} ({fmtNum(activeDay.bl_tail_down_5pct, 1, "%")})
                  </span>
                </div>
                <button
                  onClick={() => inspectDateStrikes(activeDay.date)}
                  className="w-full mt-1 py-1 px-2 rounded bg-cyan-950/80 hover:bg-cyan-900 border border-cyan-500/40 text-[10px] font-bold text-cyan-200 transition flex items-center justify-center gap-1"
                >
                  <TrendingUp className="w-3 h-3" /> Inspect {activeDay.date} Strike Ladder
                </button>
              </>
            ) : (
              <div className="text-[11px] text-slate-400 py-3 leading-relaxed">
                No historical option chain archived for <strong>{activeDay.date}</strong>. Run <strong>Backfill 1Y</strong> once <code>MARKETDATA_API_TOKEN</code> is configured in <code>.env</code> to unlock GEX, vGEX, Vanna, Charm &amp; Strike Ladder drilldown.
              </div>
            )}
          </div>

          {/* Col 3: Macro-Vol & Predictive Tags */}
          <div className="p-2.5 rounded-lg bg-[#090e18] border border-slate-800/90 space-y-1.5">
            <div className="flex items-center justify-between border-b border-slate-800 pb-1">
              <span className="text-[10px] uppercase tracking-wider text-slate-400 font-bold">
                3 &bull; Macro-Vol &amp; Predictive Tags
              </span>
              <span className="text-[10px] text-cyan-300 font-bold">S{activeDay.scenario_code ?? "—"}</span>
            </div>
            <div className="grid grid-cols-3 gap-1 text-[10px] bg-slate-900/70 p-1.5 rounded border border-slate-800">
              <div>
                <span className="text-slate-500 block">VIX/VIX3M</span>
                <strong className={Number(activeDay.macro_vol?.term_slope_30_93 || 0) > 1.02 ? "text-rose-300" : "text-slate-200"}>
                  {fmtNum(activeDay.macro_vol?.term_slope_30_93, 3)}
                </strong>
              </div>
              <div>
                <span className="text-slate-500 block">VRP Z (252d)</span>
                <strong className="text-cyan-300">{fmtSigned(activeDay.macro_vol?.vrp_z_252d, 2)}σ</strong>
              </div>
              <div>
                <span className="text-slate-500 block"><MetricTip term="MOVE INDEX">MOVE</MetricTip></span>
                <strong className={Number(activeDay.macro_vol?.move_index || 0) > 110 ? "text-rose-300" : "text-slate-200"}>
                  {fmtNum(activeDay.macro_vol?.move_index, 1)}
                </strong>
              </div>
              <div>
                <span className="text-slate-500 block">SKEW/VIX</span>
                <strong className="text-slate-200">{fmtNum(activeDay.macro_vol?.skew_vix_ratio, 2)}</strong>
              </div>
              <div>
                <span className="text-slate-500 block">COR1M</span>
                <strong className="text-slate-200">{fmtNum(activeDay.macro_vol?.cor1m, 1)}</strong>
              </div>
              <div>
                <span className="text-slate-500 block">Inv ETF %</span>
                <strong className={Number(activeDay.macro_vol?.inverse_etf_vol_ratio || 0) > 50 ? "text-emerald-300" : "text-slate-200"}>
                  {fmtNum(activeDay.macro_vol?.inverse_etf_vol_ratio, 1, "%")}
                </strong>
              </div>
            </div>
            <div className="text-[11px] text-slate-300">
              <span className="text-slate-500">Archetype:</span>{" "}
              <strong className="text-white">{activeDay.scenario_label || "—"}</strong>
            </div>
            <div className="flex flex-wrap gap-1 pt-0.5">
              {(activeDay.structure_tags || []).length > 0 ? (
                (activeDay.structure_tags || []).map((t: any, idx: number) => (
                  <span
                    key={`${t.label}-${idx}`}
                    title={t.meaning}
                    className={`px-1.5 py-0.5 rounded border text-[10px] cursor-help ${TAG_SEVERITY_CLS[t.severity] || "bg-slate-900 border-slate-700 text-slate-300"}`}
                  >
                    {t.icon} {t.label}
                  </span>
                ))
              ) : (
                <span className="text-[10px] text-slate-500 italic">Quiet carry / balanced flow regime</span>
              )}
            </div>
          </div>

          {/* Col 4: Hindsight Postmortem (Prev Day -> Today & +5d) */}
          <div className="p-2.5 rounded-lg bg-[#090e18] border border-slate-800/90 space-y-1.5">
            <div className="flex items-center justify-between border-b border-slate-800 pb-1">
              <span className="text-[10px] uppercase tracking-wider text-slate-400 font-bold">
                4 &bull; Hindsight Postmortem
              </span>
              <span className={`px-1.5 py-0.5 rounded border text-[10px] font-bold ${VERDICT_BADGE[activeDay.prev_day_verdict || "NEUTRAL"]}`}>
                {activeDay.prev_day_verdict || "NEUTRAL"}
              </span>
            </div>
            <p className="text-[11px] leading-snug text-slate-200 font-sans">
              {activeDay.prev_day_postmortem || "No prior signal logged."}
            </p>
            <div className="grid grid-cols-4 gap-1 text-[10px] pt-1 border-t border-slate-800/80">
              <div>
                <span className="text-slate-500 block">+1d Ret</span>
                <strong className={Number(activeDay.fwd_1d_return_pct || 0) >= 0 ? "text-emerald-300" : "text-rose-300"}>
                  {fmtSigned(activeDay.fwd_1d_return_pct, 2, "%")}
                </strong>
              </div>
              <div>
                <span className="text-slate-500 block">+5d Ret</span>
                <strong className={Number(activeDay.fwd_5d_return_pct || 0) >= 0 ? "text-emerald-300" : "text-rose-300"}>
                  {fmtSigned(activeDay.fwd_5d_return_pct, 2, "%")}
                </strong>
              </div>
              <div>
                <span className="text-slate-500 block">5d MaxDD</span>
                <strong className="text-rose-300">{fmtNum(activeDay.fwd_5d_max_dd_pct, 2, "%")}</strong>
              </div>
              <div>
                <span className="text-slate-500 block">5d RV</span>
                <strong className="text-amber-300">{fmtNum(activeDay.fwd_5d_rv, 1, "%")}</strong>
              </div>
            </div>
            <div className="text-[10px] text-slate-400 pt-0.5">{activeDay.fwd_5d_postmortem}</div>
          </div>
        </div>
      )}

      {/* Click-to-Inspect Historical Strike Ladder Drawer */}
      {drawerOpen && (
        <div className="rounded-xl bg-[#0b1220] border border-cyan-500/40 p-4 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-2">
            <div className="flex items-center gap-2">
              <Sparkles className="w-4 h-4 text-cyan-400" />
              <span className="text-sm font-mono font-bold text-white">
                Historical Strike Ladder Drilldown &bull; {selectedTicker} ({drawerDate})
              </span>
              {strikeData?.spot_price != null && (
                <span className="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-xs font-mono text-cyan-300">
                  Close Spot: ${fmtNum(strikeData.spot_price)}
                </span>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-1 font-mono text-[10px]">
              {[
                { k: "split_gex", lbl: "Split GEX" },
                { k: "oi_vs_vgex", lbl: "OI GEX vs. vGEX" },
                { k: "oi_vs_vol", lbl: "OI vs. Daily Vol" },
                { k: "vanna", lbl: "Vanna (VEX)" },
                { k: "charm", lbl: "Charm (CEX)" },
              ].map((t) => (
                <button
                  key={t.k}
                  onClick={() => setStrikeTab(t.k as StrikeTab)}
                  className={`px-2 py-1 rounded border transition ${
                    strikeTab === t.k
                      ? "bg-cyan-950 border-cyan-500 text-cyan-200 font-bold"
                      : "bg-slate-900 border-slate-800 text-slate-400 hover:text-slate-200"
                  }`}
                >
                  {t.lbl}
                </button>
              ))}
              <button
                onClick={() => setDrawerOpen(false)}
                className="ml-2 p-1 rounded bg-slate-900 hover:bg-slate-800 border border-slate-700 text-slate-300"
                title="Close Strike Drawer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
          </div>

          {strikeLoading ? (
            <div className="h-[320px] flex items-center justify-center text-xs font-mono text-slate-400">
              Decompressing archived strike ladder for {drawerDate}...
            </div>
          ) : !strikeData?.available || ladder.length === 0 ? (
            <div className="h-[220px] flex flex-col items-center justify-center gap-2 text-xs font-mono text-slate-400 border border-dashed border-slate-800 rounded-lg">
              <span>No compressed MarketData.app option chain archived for {selectedTicker} on {drawerDate}.</span>
              <span className="text-[11px] text-slate-500">
                Add MARKETDATA_API_TOKEN to backend .env and click &quot;Backfill 1Y&quot; to store compressed daily strike ladders.
              </span>
            </div>
          ) : (
            <div className="w-full h-[360px]">
              <ResponsiveContainer width="100%" height={360}>
                <ComposedChart
                  key={`${selectedTicker}-${drawerDate}-${strikeTab}-${ladder.length}`}
                  data={ladder}
                  stackOffset={strikeTab === "split_gex" ? "sign" : "none"}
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
                    tickFormatter={(v) =>
                      strikeTab === "oi_vs_vol"
                        ? `${(Number(v) / 1000).toFixed(0)}k`
                        : `$${Number(v).toFixed(1)}M`
                    }
                  />
                  {strikeTab === "oi_vs_vgex" && (
                    <YAxis
                      yAxisId="right"
                      orientation="right"
                      width={58}
                      domain={["auto", "auto"]}
                      tick={{ fill: "#fbbf24", fontSize: 10 }}
                      tickFormatter={(v) => `$${Number(v).toFixed(1)}M`}
                    />
                  )}
                  <Tooltip content={<StrikeTooltip />} />
                  <Legend wrapperStyle={{ fontSize: "10px" }} />
                  <ReferenceLine yAxisId="left" y={0} stroke="#475569" />
                  {spotRef != null && (
                    <ReferenceLine
                      yAxisId="left"
                      x={spotRef}
                      stroke="#ffffff"
                      strokeDasharray="4 4"
                      label={{ value: "Spot", position: "insideTop", dy: 10, fill: "#ffffff", fontSize: 10 }}
                    />
                  )}
                  {flipRef != null && (
                    <ReferenceLine
                      yAxisId="left"
                      x={flipRef}
                      stroke="#f59e0b"
                      strokeDasharray="4 4"
                      label={{ value: "Flip", position: "insideTop", dy: 24, fill: "#fbbf24", fontSize: 10 }}
                    />
                  )}
                  {cwRef != null && (
                    <ReferenceLine
                      yAxisId="left"
                      x={cwRef}
                      stroke="#10b981"
                      strokeDasharray="2 3"
                      label={{ value: "Call Wall", position: "insideTop", dy: 10, fill: "#34d399", fontSize: 10 }}
                    />
                  )}
                  {pwRef != null && (
                    <ReferenceLine
                      yAxisId="left"
                      x={pwRef}
                      stroke="#f43f5e"
                      strokeDasharray="2 3"
                      label={{ value: "Put Wall", position: "insideTop", dy: 10, fill: "#fb7185", fontSize: 10 }}
                    />
                  )}

                  {strikeTab === "split_gex" && (
                    <Bar yAxisId="left" dataKey="call_gex_m" stackId="gex" name="Call GEX (+)" fill="#10b981" barSize={dynamicBarSize} isAnimationActive={false} />
                  )}
                  {strikeTab === "split_gex" && (
                    <Bar yAxisId="left" dataKey="put_gex_m" stackId="gex" name="Put GEX (−)" fill="#f43f5e" barSize={dynamicBarSize} isAnimationActive={false} />
                  )}
                  {strikeTab === "split_gex" && (
                    <Line yAxisId="left" type="monotone" dataKey="net_gex_m" name="Net GEX" stroke="#e2e8f0" strokeWidth={1.8} dot={false} isAnimationActive={false} />
                  )}

                  {strikeTab === "oi_vs_vgex" && (
                    <Bar yAxisId="left" dataKey="net_gex_m" name="OI GEX (Left $M)" fill="#38bdf8" fillOpacity={0.75} barSize={dynamicBarSize} isAnimationActive={false} />
                  )}
                  {strikeTab === "oi_vs_vgex" && (
                    <Bar yAxisId="right" dataKey="net_vgex_m" name="Daily vGEX (Right $M)" fill="#f59e0b" barSize={dynamicBarSize} isAnimationActive={false} />
                  )}

                  {strikeTab === "oi_vs_vol" && (
                    <Bar yAxisId="left" dataKey="total_oi" name="Total OI" fill="#38bdf8" barSize={dynamicBarSize} isAnimationActive={false} />
                  )}
                  {strikeTab === "oi_vs_vol" && (
                    <Bar yAxisId="left" dataKey="total_vol" name="Daily Volume" fill="#f59e0b" barSize={dynamicBarSize} isAnimationActive={false} />
                  )}

                  {strikeTab === "vanna" && (
                    <Bar yAxisId="left" dataKey="net_vanna_m" name="Net Vanna (VEX $M)" barSize={dynamicBarSize} isAnimationActive={false}>
                      {ladder.map((entry: any, idx: number) => (
                        <Cell key={`v-${idx}`} fill={Number(entry.net_vanna_m || 0) >= 0 ? "#22d3ee" : "#fb7185"} />
                      ))}
                    </Bar>
                  )}

                  {strikeTab === "charm" && (
                    <Bar yAxisId="left" dataKey="net_charm_m" name="Net Charm (CEX $M)" barSize={dynamicBarSize} isAnimationActive={false}>
                      {ladder.map((entry: any, idx: number) => (
                        <Cell key={`c-${idx}`} fill={Number(entry.net_charm_m || 0) >= 0 ? "#a855f7" : "#fb7185"} />
                      ))}
                    </Bar>
                  )}
                </ComposedChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>
      )}

      {/* Collapsible Options Flow Field Guide */}
      <div className="rounded-xl bg-[#0b1220] border border-slate-800 overflow-hidden">
        <button
          onClick={() => setGuideOpen((v) => !v)}
          className="w-full px-4 py-3 flex items-center justify-between text-left hover:bg-slate-900/60 transition"
        >
          <span className="flex items-center gap-2 text-xs font-mono font-bold text-slate-200 uppercase">
            <BookOpen className="w-4 h-4 text-cyan-400" />
            Options Flow Field Guide &amp; Postmortem Methodology
          </span>
          {guideOpen ? (
            <ChevronUp className="w-4 h-4 text-slate-400" />
          ) : (
            <ChevronDown className="w-4 h-4 text-slate-400" />
          )}
        </button>

        {guideOpen && (
          <div className="px-4 pb-4 pt-2 border-t border-slate-800 grid grid-cols-1 md:grid-cols-3 gap-4 text-xs text-slate-300 leading-relaxed">
            <div className="space-y-1.5">
              <h3 className="font-mono font-bold text-cyan-300">1. Dealer Plumbing &amp; D-1 OI vs. Volume</h3>
              <p>
                On any historical day <code className="text-amber-300">D</code>, MarketData.app returns official OCC Open Interest settled after <code className="text-amber-300">D-1</code> alongside Day <code className="text-amber-300">D</code> traded volume. Comparing installed OI Walls against fresh intraday <code className="text-amber-300">vGEX</code> reveals live breakout or breakdown repricing before tomorrow&apos;s OI ledger updates.
              </p>
              <p className="text-[11px] text-slate-400">
                Badges normalize flows against 20-day Cash <MetricTip term="ADV">ADV ($M)</MetricTip> and DTE to Monthly OPEX so small ETFs and mega-caps share comparable strength scales.
              </p>
            </div>
            <div className="space-y-1.5">
              <h3 className="font-mono font-bold text-cyan-300">2. Cash Volume Overrides &amp; Macro-Vol Co-Signers</h3>
              <p>
                Options dealers only pin markets when real-money Cash Volume is <strong className="text-blue-300">Weak (&lt;80% ADV)</strong> or Usual. When institutional Cash Volume exceeds <strong className="text-rose-300">125% ADV (🌊)</strong>, cash flow overrides GEX walls cleanly.
              </p>
              <p className="text-[11px] text-slate-400">
                Co-signers join daily macro volatility: <code className="text-white">VIX/VIX3M &gt; 1.02</code> flags Backwardation, <code className="text-white">^MOVE &gt; 110</code> flags Bond Stress, and <code className="text-white">Inverse ETF &gt; 50%</code> flags Retail Capitulation snapback zones.
              </p>
            </div>
            <div className="space-y-1.5">
              <h3 className="font-mono font-bold text-cyan-300">3. Deterministic Postmortem Grading</h3>
              <p>
                Every candle evaluates how yesterday&apos;s (<code className="text-amber-300">T-1</code>) predicted structure performed today (<code className="text-amber-300">T</code>): <strong className="text-emerald-300">CONFIRMED</strong> when +GEX pins held or −GEX swings expanded; <strong className="text-amber-300">OVERRIDDEN</strong> when strong cash flow broke walls; <strong className="text-rose-300">WHIPSAW</strong> on violent two-way reversals.
              </p>
              <p className="text-[11px] text-slate-400">
                Missing <code className="text-white">dte=0</code> IVs are solved locally via vectorized Black-Scholes Newton-Raphson + Brentq fallback using historical FRED <code className="text-white">DGS3MO</code> yields.
              </p>
            </div>
          </div>
        )}
      </div>

      <SectionVerdictAdvisor
        sectionTitle={`Options Replay (${selectedTicker}) • Dealer Pin vs. Cash Flow Override Verdict`}
        whatItMeans="Audits 252 trading days of settled D-1 OI walls against intraday Cash Volume (% ADV), VIX/VIX3M backwardation, and Zulauf 3Y Weekly MACD departure Z-score."
        ifItChanges="When Cash Volume exceeds 125% ADV alongside VIX/VIX3M > 1.02 or ^MOVE > 110, dealer GEX walls break (OVERRIDDEN) and trend momentum overrides pinning."
        verdict={
          hitStats?.total_days
            ? `${selectedTicker} 252D Postmortem: ${hitStats.confirmed_pct ?? 0}% Pin/Expansion Confirmed | ${hitStats.overridden_pct ?? 0}% Overridden by Institutional Cash Volume. Compare live Clock A Circuit Breaker before extrapolating static pin levels.`
            : `Select or backfill ${selectedTicker} to audit historical GEX pin hit rates vs live macro-vol co-signers.`
        }
        lookNext={[
          "/options-lab Live Dual-Clock Lab & Next OPEX Dealer Microstructure",
          "/command-summary Synthetic VOL_TAIL_LEAD & TAPE_LEAD_SCORE",
          "/cross-asset-alpha Hedging Convexity Ratio (^MOVE vs VIX slope)",
        ]}
        tone="cyan"
      />
    </div>
  );
}
