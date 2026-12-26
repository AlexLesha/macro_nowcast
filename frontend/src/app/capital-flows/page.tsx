"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  Activity,
  AlertTriangle,
  ArrowDownRight,
  ArrowUpDown,
  ArrowUpRight,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Compass,
  Gauge,
  RefreshCw,
  Search,
  ShieldAlert,
  Target,
} from "lucide-react";
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { getApiUrl } from "@/lib/api";
import { MetricTip } from "@/components/FinancialTooltip";
import { ExplainPageLink } from "@/components/ExplainPageLink";

/* -------------------------------------------------------------------------- */
/* Types matching GET /api/v1/capital-flows/workstation                       */
/* -------------------------------------------------------------------------- */
interface VelocityPoint {
  as_of_date: string;
  growth_flow_z_5d: number | null;
  cyclical_flow_z_5d: number | null;
  safety_flow_z_5d: number | null;
  thematic_vs_core_div_z: number | null;
  leveraged_eod_rebalance_bn: number | null;
  bear_bull_flow_ratio: number | null;
  rotation_regime: string;
}

interface LeveragedEtfRow {
  etf_ticker: string;
  name: string;
  sleeve: string;
  leverage_factor: number;
  aum_usd: number | null;
  net_flow_usd: number | null;
  eod_rebalance_usd: number | null;
  pair_counterpart_ticker: string | null;
}

interface PairRatioRow {
  pair: string;
  bear_ticker: string;
  bull_ticker: string;
  aum_ratio: number | null;
  bear_eod_rebalance_usd: number | null;
  bull_eod_rebalance_usd: number | null;
}

interface PairingItem {
  etf_ticker: string;
  sleeve: string;
  flow_5d_m: number | null;
  flow_z_5d: number | null;
  flow_z_20d: number | null;
  premium_discount_pct: number | null;
  atm_iv30: number | null;
  iv30_pctile: number | null;
  rr_25d_skew: number | null;
  spot_vol_corr_20d: number | null;
  call_put_oi_ratio_30d: number | null;
  pairing_signal: string;
}

interface TrailPoint {
  as_of_date: string;
  flow_z_5d: number | null;
  flow_z_20d: number | null;
  iv_30d: number | null;
  iv_pctile_252d: number | null;
  skew_25d: number | null;
  pairing_label: string;
}

interface QuadrantTrail {
  etf_ticker: string;
  sleeve: string;
  t0: TrailPoint | null;
  t_minus_5: TrailPoint | null;
  t_minus_20: TrailPoint | null;
}

interface FlowTapeRow {
  etf_ticker: string;
  name: string;
  sleeve: string;
  eisman_group: string | null;
  leverage_factor: number;
  trade_date: string | null;
  aum_usd: number | null;
  net_flow_5d_usd: number | null;
  net_flow_20d_usd: number | null;
  premium_discount_pct: number | null;
  eod_rebalance_usd: number | null;
}

interface IntraSectorSpread {
  sector: string;
  safety_20d_pct: number | null;
  growth_20d_pct: number | null;
  cyclical_20d_pct: number | null;
  safety_vs_cyclical_20d_pct: number | null;
  safety_vs_growth_20d_pct: number | null;
  counts?: Record<string, number>;
}

interface StockPairingRow {
  ticker: string;
  eisman_bucket?: string;
  holding_etf_count?: number;
  overlap_count_2pct?: number;
  top_etfs?: Array<{ etf: string; weight_pct: number; sleeve: string }>;
  pfe_5d_pct_adv: number | null;
  crowd_ratio_pct: number | null;
  weight_drift_4w_bps?: number | null;
  weight_drift_12w_bps?: number | null;
  drift_status?: string;
  iv_dispersion_pts?: number | null;
  primary_sector_etf?: string;
  pairing_score?: number;
  ibkr_structure?: string;
  ibkr_borrow_fee_pct?: number | null;
  short_blocked_htb?: boolean;
  is_super_node?: boolean;
  spot?: number | null;
  spot_price?: number | null;
  close_price?: number | null;
}

interface TripwireRow {
  name: string;
  current_value: number | Record<string, number | null> | null;
  threshold: string;
  triggered: boolean;
  distance_pct: number | null;
}

interface WorkstationPayload {
  status: string;
  as_of_date: string | null;
  as_of_utc: string | null;
  flow_mode: string;
  warmup_days_remaining: number | null;
  rotation_regime: string;
  mode_code: string;
  convergence_matrix: {
    active_regime: string;
    convergence_status: string;
    aligned_pillars_count: number;
    total_pillars: number;
    pillars: {
      funding_plumbing?: Record<string, unknown>;
      forty_two_macro?: Record<string, unknown>;
      options_dual_clock?: Record<string, unknown>;
      corporate_buybacks?: Record<string, unknown>;
      cta_and_cot?: Record<string, unknown>;
      vp_radar?: Record<string, unknown>;
    };
  };
  forward_rotation_playbook: {
    active_regime: string;
    convergence_status: string;
    tactical_next_regime: string;
    structural_next_regime: string;
    primary_tripwire: string;
    tripwire_distance_pct: number | null;
    tripwires: TripwireRow[];
    actionable_verdict: string;
    top_5_beneficiaries: Array<{
      ticker: string;
      pfe_5d_pct_adv: number | null;
      weight_drift_4w_bps: number | null;
      eisman_bucket: string;
      pairing_score: number | null;
      ibkr_structure: string;
    }>;
    top_5_victims: Array<{
      ticker: string;
      pfe_5d_pct_adv: number | null;
      crowd_ratio_pct: number | null;
      ibkr_borrow_fee_pct: number | null;
      short_blocked_htb: boolean;
      ibkr_structure: string;
    }>;
    confirmation_assets_to_watch: string[];
  };
  sleeves: Record<string, { flow_5d_bn: number | null; flow_20d_bn: number | null; z_5d: number | null; z_20d: number | null }>;
  etf_options_pairings: PairingItem[];
  pfe_leaders: StockPairingRow[];
  crowded_exits: StockPairingRow[];
  super_nodes: StockPairingRow[];
  intra_sector_spreads: IntraSectorSpread[];
  velocity_history_120d: VelocityPoint[];
  leveraged_breakdown: {
    etfs: LeveragedEtfRow[];
    pair_ratios: PairRatioRow[];
  };
  etf_quadrant_trails: QuadrantTrail[];
  etf_flow_tape_78: FlowTapeRow[];
}

/* -------------------------------------------------------------------------- */
/* Formatting Helpers                                                         */
/* -------------------------------------------------------------------------- */
function fmtNum(val: unknown, digits = 2, suffix = ""): string {
  if (val === null || val === undefined || val === "") return "DATA_UNAVAILABLE";
  const n = Number(val);
  if (Number.isNaN(n) || !Number.isFinite(n)) return "DATA_UNAVAILABLE";
  return `${n.toFixed(digits)}${suffix}`;
}

function fmtSigned(val: unknown, digits = 2, suffix = ""): string {
  if (val === null || val === undefined || val === "") return "—";
  const n = Number(val);
  if (Number.isNaN(n) || !Number.isFinite(n)) return "—";
  return `${n >= 0 ? "+" : ""}${n.toFixed(digits)}${suffix}`;
}

function fmtUsdM(val: number | null | undefined, digits = 1): string {
  if (val === null || val === undefined || Number.isNaN(val)) return "—";
  const m = val / 1e6;
  return `${m >= 0 ? "+" : ""}$${m.toFixed(digits)}M`;
}

function fmtAumB(val: number | null | undefined): string {
  if (val === null || val === undefined || Number.isNaN(val)) return "—";
  return `$${(val / 1e9).toFixed(2)}B`;
}

function humanizeLabel(s: string | null | undefined): string {
  if (!s) return "DATA_UNAVAILABLE";
  return String(s).replace(/_/g, " ");
}

function regimeBadgeClass(regime: string): string {
  const r = regime.toUpperCase();
  if (r.includes("STAMPEDE") || r.includes("FLUSH") || r.includes("SAFETY_DE_RISKING")) {
    return "bg-rose-950/70 border-rose-500/60 text-rose-200";
  }
  if (r.includes("SNAPBACK") || r.includes("BROADENING") || r.includes("CYCLICAL")) {
    return "bg-cyan-950/70 border-cyan-500/60 text-cyan-200";
  }
  if (r.includes("GROWTH")) {
    return "bg-emerald-950/70 border-emerald-500/60 text-emerald-200";
  }
  return "bg-amber-950/60 border-amber-500/50 text-amber-200";
}

function convergenceClass(status: string): string {
  if (status === "FULL_CONFIRMATION") return "bg-emerald-950/60 border-emerald-500/60 text-emerald-200";
  if (status === "DANGEROUS_DIVERGENCE") return "bg-rose-950/70 border-rose-500/70 text-rose-200";
  return "bg-amber-950/50 border-amber-500/50 text-amber-200";
}

function pairingDotColor(label: string): string {
  switch (label) {
    case "STEALTH_ACCUMULATION":
      return "#34d399";
    case "CROWDED_EXHAUSTION":
      return "#fbbf24";
    case "FORCED_DISTRIBUTION":
      return "#fb7185";
    case "HEDGED_CAPITULATION":
      return "#38bdf8";
    default:
      return "#94a3b8";
  }
}

/* -------------------------------------------------------------------------- */
/* 2x2 Quadrant SVG Scatter Plot with Migration Trails                        */
/* -------------------------------------------------------------------------- */
const PairingQuadrantPlot: React.FC<{
  pairings: PairingItem[];
  trails: QuadrantTrail[];
}> = ({ pairings, trails }) => {
  const W = 720;
  const H = 360;
  const padL = 52;
  const padR = 24;
  const padT = 26;
  const padB = 38;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  const toX = (z: number) => {
    const clamped = Math.max(-2.5, Math.min(2.5, z));
    return padL + ((clamped + 2.5) / 5.0) * plotW;
  };
  const toY = (pctile: number) => {
    const clamped = Math.max(0, Math.min(100, pctile));
    return padT + plotH - (clamped / 100.0) * plotH;
  };

  const trailMap = useMemo(() => {
    const m: Record<string, QuadrantTrail> = {};
    for (const tr of trails || []) m[tr.etf_ticker] = tr;
    return m;
  }, [trails]);

  const plottable = pairings.filter((p) => p.flow_z_5d !== null || p.iv30_pctile !== null);
  const midX = toX(0);
  const midY = toY(50);

  if (plottable.length === 0) {
    return (
      <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-6 text-center text-xs font-mono text-slate-400">
        DATA_UNAVAILABLE: Pairing ETF option chains and flow Z-scores have not been synced yet. Click &ldquo;Update Flows &amp; Pairing&rdquo; to populate.
      </div>
    );
  }

  return (
    <div className="w-full overflow-x-auto">
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full min-w-[580px] h-auto rounded-xl border border-slate-800 bg-[#070d18]" role="img" aria-label="14-ETF Options x Flow Pairing Quadrant">
        {/* Quadrant Shading */}
        <rect x={padL} y={padT} width={midX - padL} height={midY - padT} fill="#0c1b2a" opacity={0.55} />
        <rect x={midX} y={padT} width={padL + plotW - midX} height={midY - padT} fill="#1f1a0c" opacity={0.55} />
        <rect x={padL} y={midY} width={midX - padL} height={padT + plotH - midY} fill="#1f1215" opacity={0.55} />
        <rect x={midX} y={midY} width={padL + plotW - midX} height={padT + plotH - midY} fill="#0c2019" opacity={0.55} />

        {/* Quadrant Titles */}
        <text x={padL + 10} y={padT + 18} fill="#7dd3fc" fontSize="11" fontWeight="700" fontFamily="ui-monospace, monospace">
          HEDGED CAPITULATION
        </text>
        <text x={padL + plotW - 10} y={padT + 18} textAnchor="end" fill="#fcd34d" fontSize="11" fontWeight="700" fontFamily="ui-monospace, monospace">
          CROWDED EXHAUSTION
        </text>
        <text x={padL + 10} y={padT + plotH - 10} fill="#fda4af" fontSize="11" fontWeight="700" fontFamily="ui-monospace, monospace">
          FORCED DISTRIBUTION
        </text>
        <text x={padL + plotW - 10} y={padT + plotH - 10} textAnchor="end" fill="#6ee7b7" fontSize="11" fontWeight="700" fontFamily="ui-monospace, monospace">
          STEALTH ACCUMULATION
        </text>

        {/* Axes */}
        <line x1={midX} y1={padT} x2={midX} y2={padT + plotH} stroke="#475569" strokeDasharray="4 4" strokeWidth={1} />
        <line x1={padL} y1={midY} x2={padL + plotW} y2={midY} stroke="#475569" strokeDasharray="4 4" strokeWidth={1} />
        <rect x={padL} y={padT} width={plotW} height={plotH} fill="none" stroke="#334155" strokeWidth={1} />

        {/* Axis Labels */}
        <text x={padL + plotW / 2} y={H - 10} textAnchor="middle" fill="#cbd5e1" fontSize="11" fontFamily="ui-monospace, monospace">
          5D Flow Z-Score (−2.5σ Outflow &larr; 0 &rarr; +2.5σ Inflow)
        </text>
        <text x={15} y={padT + plotH / 2} textAnchor="middle" fill="#cbd5e1" fontSize="11" fontFamily="ui-monospace, monospace" transform={`rotate(-90 15 ${padT + plotH / 2})`}>
          30D IV Percentile (0–100)
        </text>

        {/* Migration trails T-20 -> T-5 -> T0 */}
        {plottable.map((p) => {
          const tr = trailMap[p.etf_ticker];
          const pts: Array<{ x: number; y: number }> = [];
          if (tr?.t_minus_20 && tr.t_minus_20.flow_z_5d != null && tr.t_minus_20.iv_pctile_252d != null) {
            pts.push({ x: toX(tr.t_minus_20.flow_z_5d), y: toY(tr.t_minus_20.iv_pctile_252d) });
          }
          if (tr?.t_minus_5 && tr.t_minus_5.flow_z_5d != null && tr.t_minus_5.iv_pctile_252d != null) {
            pts.push({ x: toX(tr.t_minus_5.flow_z_5d), y: toY(tr.t_minus_5.iv_pctile_252d) });
          }
          if (p.flow_z_5d != null && p.iv30_pctile != null) {
            pts.push({ x: toX(p.flow_z_5d), y: toY(p.iv30_pctile) });
          }
          if (pts.length < 2) return null;
          const poly = pts.map((pt) => `${pt.x},${pt.y}`).join(" ");
          return (
            <g key={`trail-${p.etf_ticker}`} opacity={0.55}>
              <polyline points={poly} fill="none" stroke={pairingDotColor(p.pairing_signal)} strokeWidth={1.5} strokeDasharray="3 3" />
              {pts.slice(0, -1).map((pt, idx) => (
                <circle key={idx} cx={pt.x} cy={pt.y} r={2.5} fill={pairingDotColor(p.pairing_signal)} />
              ))}
            </g>
          );
        })}

        {/* Current ETF Nodes */}
        {plottable.map((p, idx) => {
          const x = toX(p.flow_z_5d ?? 0);
          const yBase = p.iv30_pctile != null ? p.iv30_pctile : 50;
          // Subtle deterministic offset when multiple ETFs share sleeve Z-score
          const jitterX = ((idx % 5) - 2) * 8;
          const jitterY = (Math.floor(idx / 5) - 1) * 4;
          const cx = Math.max(padL + 14, Math.min(padL + plotW - 14, x + jitterX));
          const cy = Math.max(padT + 14, Math.min(padT + plotH - 14, toY(yBase) + jitterY));
          const color = pairingDotColor(p.pairing_signal);
          return (
            <g key={p.etf_ticker}>
              <title>
                {`${p.etf_ticker} (${p.sleeve}): Flow Z ${fmtSigned(p.flow_z_5d, 2)}σ | IV Pctile ${fmtNum(p.iv30_pctile, 0)} | 25D Skew ${fmtSigned(p.rr_25d_skew, 1)} | ${p.pairing_signal}`}
              </title>
              <circle cx={cx} cy={cy} r={6} fill={color} stroke="#0f172a" strokeWidth={1.5} />
              <text x={cx + 8} y={cy + 3.5} fill="#f8fafc" fontSize="10" fontWeight="700" fontFamily="ui-monospace, monospace">
                {p.etf_ticker}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
};

/* -------------------------------------------------------------------------- */
/* Main Page Component                                                        */
/* -------------------------------------------------------------------------- */
export default function CapitalFlowsPage() {
  const [data, setData] = useState<WorkstationPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [includeWeights, setIncludeWeights] = useState(false);
  const [refreshMessage, setRefreshMessage] = useState<string | null>(null);

  // Flow tape state
  const [tapeOpen, setTapeOpen] = useState(false);
  const [tapeSleeve, setTapeSleeve] = useState("ALL");
  const [tapeSearch, setTapeSearch] = useState("");

  // Sorting state for Band 5
  const [longSort, setLongSort] = useState<"pfe_5d_pct_adv" | "weight_drift_4w_bps" | "iv_dispersion_pts" | "pairing_score">("pairing_score");
  const [shortSort, setShortSort] = useState<"crowd_ratio_pct" | "pfe_5d_pct_adv" | "ibkr_borrow_fee_pct">("crowd_ratio_pct");

  // Log signal feedback
  const [loggedTickers, setLoggedTickers] = useState<Record<string, string>>({});

  const loadWorkstation = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(getApiUrl("/api/v1/capital-flows/workstation"), { cache: "no-store" });
      if (!res.ok) {
        const body = await res.text();
        throw new Error(`HTTP ${res.status}: ${body || res.statusText}`);
      }
      const json: WorkstationPayload = await res.json();
      setData(json);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadWorkstation();
    const onGlobalRefresh = () => loadWorkstation();
    window.addEventListener("macro-nowcast-global-refresh", onGlobalRefresh);
    return () => window.removeEventListener("macro-nowcast-global-refresh", onGlobalRefresh);
  }, [loadWorkstation]);

  const handleIncrementalRefresh = async () => {
    setRefreshing(true);
    setRefreshMessage(null);
    setError(null);
    try {
      const res = await fetch(getApiUrl("/api/v1/capital-flows/refresh"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sync_weights: includeWeights }),
      });
      const json = await res.json();
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}: ${json?.detail || res.statusText}`);
      }
      if (json.status === "cooldown") {
        setRefreshMessage(`Cooldown active — retry in ${json.retry_after_sec}s.`);
      } else {
        setRefreshMessage(
          `Synced today's flows & pairing (${json.ledgers?.pairing_history_rows_written ?? 0} pairing rows written${includeWeights ? ", weekly weights checked" : ""}).`
        );
        await loadWorkstation();
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setRefreshing(false);
    }
  };

  const handleLogSignal = async (row: StockPairingRow, direction: "LONG" | "SHORT") => {
    const rawPx = row.spot_price ?? row.spot ?? row.close_price;
    let entryPrice = rawPx != null && rawPx > 0 ? Number(rawPx) : NaN;
    if (Number.isNaN(entryPrice) || entryPrice <= 0) {
      const entered = typeof window !== "undefined"
        ? window.prompt(`Enter live IBKR entry price for $${row.ticker} (${direction}):`)
        : null;
      if (!entered) return;
      entryPrice = Number(entered);
      if (Number.isNaN(entryPrice) || entryPrice <= 0) {
        setLoggedTickers((prev) => ({ ...prev, [row.ticker]: "Invalid price" }));
        return;
      }
    }
    try {
      const res = await fetch(getApiUrl("/api/v1/capital-flows/log-signal"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ticker: row.ticker,
          direction,
          entry_price: entryPrice,
          ibkr_structure: row.ibkr_structure || undefined,
          engine_source: "CAPITAL_FLOWS_M6",
          regime_at_entry: data?.rotation_regime || undefined,
        }),
      });
      if (!res.ok) {
        const txt = await res.text();
        throw new Error(txt || res.statusText);
      }
      setLoggedTickers((prev) => ({ ...prev, [row.ticker]: "Logged" }));
    } catch (err) {
      setLoggedTickers((prev) => ({
        ...prev,
        [row.ticker]: err instanceof Error ? `Err: ${err.message.slice(0, 24)}` : "Err",
      }));
    }
  };

  const velocity60d = useMemo(
    () => (data?.velocity_history_120d || []).slice(-60),
    [data]
  );

  const filteredTape = useMemo(() => {
    const q = tapeSearch.trim().toUpperCase();
    return (data?.etf_flow_tape_78 || []).filter((r) => {
      if (tapeSleeve !== "ALL" && r.sleeve !== tapeSleeve) return false;
      if (q && !r.etf_ticker.includes(q) && !r.name.toUpperCase().includes(q)) return false;
      return true;
    });
  }, [data, tapeSleeve, tapeSearch]);

  const sortedLongs = useMemo(() => {
    const base = (data?.super_nodes && data.super_nodes.length > 0 ? data.super_nodes : data?.pfe_leaders) || [];
    return [...base].sort((a, b) => {
      const av = Number(a[longSort] ?? -99999);
      const bv = Number(b[longSort] ?? -99999);
      return longSort === "iv_dispersion_pts" ? av - bv : bv - av;
    });
  }, [data, longSort]);

  const sortedShorts = useMemo(() => {
    const base = data?.crowded_exits || [];
    return [...base].sort((a, b) => {
      const av = Number(a[shortSort] ?? (shortSort === "pfe_5d_pct_adv" ? 99999 : -99999));
      const bv = Number(b[shortSort] ?? (shortSort === "pfe_5d_pct_adv" ? 99999 : -99999));
      return shortSort === "pfe_5d_pct_adv" ? av - bv : bv - av;
    });
  }, [data, shortSort]);

  const conv = data?.convergence_matrix;
  const pillars = conv?.pillars || {};
  const optGate = (pillars.options_dual_clock || {}) as Record<string, unknown>;
  const plPillar = (pillars.funding_plumbing || {}) as Record<string, unknown>;
  const m42Pillar = (pillars.forty_two_macro || {}) as Record<string, unknown>;
  const bbPillar = (pillars.corporate_buybacks || {}) as Record<string, unknown>;
  const ctaPillar = (pillars.cta_and_cot || {}) as Record<string, unknown>;
  const vpPillar = (pillars.vp_radar || {}) as Record<string, unknown>;
  const playbook = data?.forward_rotation_playbook;

  const blackoutStatus = String(bbPillar.blackout_status || "DATA_UNAVAILABLE");

  return (
    <div className="min-h-screen bg-[#070b12] text-slate-100">
      <div className="max-w-7xl mx-auto px-4 md:px-6 py-6 space-y-6">
        {/* HEADER & INCREMENTAL UPDATE CONTROLS */}
        <header className="rounded-2xl border border-cyan-500/30 bg-gradient-to-br from-[#0e172a] via-[#0c121e] to-[#09121e] p-5 space-y-3 shadow-xl">
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div className="space-y-1.5">
              <div className="flex flex-wrap items-center gap-2.5">
                <span className="px-2 py-0.5 rounded bg-cyan-500/15 border border-cyan-500/40 text-cyan-300 text-[10px] font-mono font-bold uppercase">
                  Module 6 &bull; Hydraulic Workstation
                </span>
                <ExplainPageLink slug="capital-flows" />
              </div>
              <h1 className="text-2xl md:text-3xl font-bold text-white tracking-tight">
                Capital Flows &amp; Institutional Rotation Workstation
              </h1>
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs font-mono text-slate-400">
                <span>As of <strong className="text-slate-200">{data?.as_of_date || "DATA_UNAVAILABLE"}</strong></span>
                <span>&bull;</span>
                <span>
                  Flow Mode:{" "}
                  <strong className="text-cyan-300">{data?.flow_mode || "DATA_UNAVAILABLE"}</strong>
                  {(data?.warmup_days_remaining ?? 0) > 0 && (
                    <span className="ml-1.5 px-1.5 py-0.5 rounded bg-amber-950/70 border border-amber-500/50 text-amber-300 text-[10px]">
                      WARMING_UP ({data?.warmup_days_remaining} days remaining)
                    </span>
                  )}
                </span>
                <span>&bull;</span>
                <span>Last Synced: <strong className="text-slate-300">{data?.as_of_utc ? data.as_of_utc.slice(0, 19).replace("T", " ") + " UTC" : "—"}</strong></span>
              </div>
            </div>

            <div className="flex flex-col sm:items-end gap-2">
              <div className="flex flex-wrap items-center gap-2.5">
                <label
                  title="Issuer constituent holdings (SSGA/iShares/VanEck/N-PORT) change slowly and only need weekly updates."
                  className="inline-flex items-center gap-1.5 text-xs font-mono text-slate-300 cursor-pointer select-none"
                >
                  <input
                    type="checkbox"
                    checked={includeWeights}
                    onChange={(e) => setIncludeWeights(e.target.checked)}
                    className="rounded border-slate-600 bg-slate-900 accent-cyan-400"
                  />
                  <span>Include Weekly Weights</span>
                </label>
                <button
                  type="button"
                  onClick={handleIncrementalRefresh}
                  disabled={refreshing}
                  className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg border border-cyan-400/60 bg-cyan-600/25 hover:bg-cyan-600/40 text-white text-xs font-mono font-bold transition disabled:opacity-50"
                >
                  <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
                  <span>{refreshing ? "Updating..." : "Update Flows & Pairing"}</span>
                </button>
              </div>
              {refreshMessage && (
                <div className="text-[11px] font-mono text-emerald-300">{refreshMessage}</div>
              )}
            </div>
          </div>
          {error && (
            <div className="rounded-lg border border-rose-500/60 bg-rose-950/60 px-3 py-2 text-xs font-mono text-rose-200 flex items-center gap-2">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              <span>API Error: {error}</span>
            </div>
          )}
        </header>

        {loading && !data ? (
          <div className="rounded-2xl border border-slate-800 bg-[#0c121e] p-10 text-center font-mono text-sm text-cyan-300">
            Loading live Capital Flows Workstation from database...
          </div>
        ) : (
          <>
            {/* BAND 1: HYDRAULIC REGIME, VOL-GATE & 5-FRAMEWORK CONVERGENCE */}
            <section className="rounded-2xl border border-slate-800 bg-[#0c121e] p-5 space-y-4">
              <div>
                <h2 className="text-base font-bold text-white flex items-center gap-2">
                  <Activity className="h-4 w-4 text-cyan-400" />
                  <span>Band 1 &bull; Hydraulic Regime, Vol-Gate &amp; 5-Framework Convergence</span>
                </h2>
                <p className="text-xs text-slate-300 mt-1">
                  Combines passive ETF creation/redemption flows with options dealer gamma, credit plumbing, and corporate buyback windows to verify whether money flows agree with the macro cycle.
                </p>
              </div>

              <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
                {/* Left: Active 4-State Hydraulic Regime */}
                <div className="lg:col-span-6 rounded-xl border border-slate-800 bg-slate-950/75 p-4 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className={`px-2.5 py-1 rounded-lg border text-xs font-mono font-bold ${regimeBadgeClass(data?.rotation_regime || "")}`}>
                      {humanizeLabel(data?.rotation_regime)} ({data?.mode_code || "Mode 0"})
                    </span>
                    <span
                      className={`px-2 py-0.5 rounded border text-[11px] font-mono font-bold ${
                        blackoutStatus === "OPEN_BID"
                          ? "bg-emerald-950/60 border-emerald-500/50 text-emerald-300"
                          : blackoutStatus === "REOPENING"
                          ? "bg-cyan-950/60 border-cyan-500/50 text-cyan-300"
                          : "bg-amber-950/60 border-amber-500/50 text-amber-300"
                      }`}
                    >
                      <MetricTip term="BUYBACK BLACKOUT">Buybacks: {humanizeLabel(blackoutStatus)}</MetricTip>
                    </span>
                  </div>

                  <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5 font-mono text-xs">
                    <div className="p-2.5 rounded-lg bg-slate-900/90 border border-slate-800">
                      <div className="text-[10px] text-slate-400"><MetricTip term="NET GEX">SPY Net GEX</MetricTip></div>
                      <div className="font-bold text-white mt-0.5">
                        {optGate.spy_net_gex_m != null ? `$${fmtNum(optGate.spy_net_gex_m, 1)}M` : "DATA_UNAVAILABLE"}
                      </div>
                    </div>
                    <div className="p-2.5 rounded-lg bg-slate-900/90 border border-slate-800">
                      <div className="text-[10px] text-slate-400"><MetricTip term="VEX/CEX">VEX / CEX Sign</MetricTip></div>
                      <div className="font-bold text-cyan-300 mt-0.5">
                        {String(optGate.vex_sign || "—")} / {String(optGate.cex_sign || "—")}
                      </div>
                    </div>
                    <div className="p-2.5 rounded-lg bg-slate-900/90 border border-slate-800">
                      <div className="text-[10px] text-slate-400">VIX9D / VIX</div>
                      <div className={`font-bold mt-0.5 ${Number(optGate.vix9d_vix_ratio || 0) >= 1.05 ? "text-rose-300" : "text-emerald-300"}`}>
                        {optGate.vix9d_vix_ratio != null ? `${fmtNum(optGate.vix9d_vix_ratio, 3)}x` : "DATA_UNAVAILABLE"}
                      </div>
                    </div>
                    <div className="p-2.5 rounded-lg bg-slate-900/90 border border-slate-800">
                      <div className="text-[10px] text-slate-400"><MetricTip term="^COR1M">^COR1M</MetricTip></div>
                      <div className="font-bold text-white mt-0.5">
                        {optGate.cor1m != null ? fmtNum(optGate.cor1m, 1) : "DATA_UNAVAILABLE"}
                      </div>
                    </div>
                    <div className="p-2.5 rounded-lg bg-slate-900/90 border border-slate-800">
                      <div className="text-[10px] text-slate-400">Days to OPEX</div>
                      <div className="font-bold text-amber-300 mt-0.5">
                        {optGate.opex_days_to_expiry != null ? `${optGate.opex_days_to_expiry}D` : "DATA_UNAVAILABLE"}
                      </div>
                    </div>
                    <div className="p-2.5 rounded-lg bg-slate-900/90 border border-slate-800">
                      <div className="text-[10px] text-slate-400">^MOVE</div>
                      <div className="font-bold text-white mt-0.5">
                        {optGate.move_index != null ? fmtNum(optGate.move_index, 1) : "DATA_UNAVAILABLE"}
                      </div>
                    </div>
                  </div>
                </div>

                {/* Right: 5-Framework Convergence Strip */}
                <div className="lg:col-span-6 rounded-xl border border-slate-800 bg-slate-950/75 p-4 space-y-3">
                  <div className={`px-3 py-2 rounded-lg border text-xs font-mono font-bold flex items-center justify-between gap-2 ${convergenceClass(conv?.convergence_status || "")}`}>
                    <span>{humanizeLabel(conv?.convergence_status || "DATA_UNAVAILABLE")}</span>
                    <span>{conv ? `${conv.aligned_pillars_count} / ${conv.total_pillars} Aligned` : "DATA_UNAVAILABLE"}</span>
                  </div>
                  {conv?.convergence_status === "DANGEROUS_DIVERGENCE" && (
                    <p className="text-[11px] text-rose-300 leading-snug">
                      Warning: Passive flows remain Risk-On while underlying plumbing, volatility inversion, or buyback lockouts flash stress. Prioritize tighter stops and higher T-Bill collateral.
                    </p>
                  )}

                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-[11px] font-mono">
                    <div className="p-2.5 rounded-lg bg-slate-900/80 border border-slate-800 flex justify-between gap-2">
                      <span className="text-slate-400">1. Plumbing &amp; Credit</span>
                      <span className="font-bold text-white">{String(plPillar.circuit_breaker_level || "DATA_UNAVAILABLE")} &bull; {String(plPillar.global_cycle_bias || "—")}</span>
                    </div>
                    <div className="p-2.5 rounded-lg bg-slate-900/80 border border-slate-800 flex justify-between gap-2">
                      <span className="text-slate-400">2. 42 Macro / RORO</span>
                      <span className="font-bold text-cyan-300">{String(m42Pillar.macro_regime || "DATA_UNAVAILABLE")}</span>
                    </div>
                    <div className="p-2.5 rounded-lg bg-slate-900/80 border border-slate-800 flex justify-between gap-2">
                      <span className="text-slate-400">3. Options Dual-Clock</span>
                      <span className="font-bold text-white">{optGate.spy_net_gex_bn != null ? `${fmtNum(optGate.spy_net_gex_bn, 2)}B GEX` : "DATA_UNAVAILABLE"}</span>
                    </div>
                    <div className="p-2.5 rounded-lg bg-slate-900/80 border border-slate-800 flex justify-between gap-2">
                      <span className="text-slate-400">4. CTA &amp; 156w COT</span>
                      <span className="font-bold text-emerald-300">EQ: {String(ctaPillar.cta_equity_trend || "DATA_UNAVAILABLE")} ({String(ctaPillar.cot_extremes_count ?? 0)} ext)</span>
                    </div>
                    <div className="p-2.5 rounded-lg bg-slate-900/80 border border-slate-800 sm:col-span-2 flex justify-between gap-2">
                      <span className="text-slate-400">5. VP Capital Cycle Radar</span>
                      <span className="font-bold text-amber-300">
                        {String(vpPillar.macro_risk_regime || "DATA_UNAVAILABLE")} {vpPillar.macro_risk_score != null ? `(${fmtNum(vpPillar.macro_risk_score, 1)}/100)` : ""}
                      </span>
                    </div>
                  </div>
                </div>
              </div>
            </section>

            {/* BAND 2: 60D SLEEVE FLOW VELOCITY & LEVERAGED EOD ACCELERATOR */}
            <section className="rounded-2xl border border-slate-800 bg-[#0c121e] p-5 space-y-4">
              <div>
                <h2 className="text-base font-bold text-white flex items-center gap-2">
                  <Gauge className="h-4 w-4 text-emerald-400" />
                  <span>Band 2 &bull; 60-Day Sleeve Flow Velocity &amp; Leveraged EOD Rebalance Accelerator</span>
                </h2>
                <p className="text-xs text-slate-300 mt-1">
                  Measures whether institutional dollars are accelerating into Growth, Cyclical, or Safety sleeves relative to their 60-day norm — and estimates forced 4:00 PM ET buying/selling from leveraged ETFs.
                </p>
              </div>

              <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
                {/* Left 60%: Recharts Velocity Chart */}
                <div className="lg:col-span-7 rounded-xl border border-slate-800 bg-slate-950/75 p-4 space-y-3">
                  <div className="text-xs font-mono font-bold text-slate-300 uppercase">60-Day Rolling 5D Flow Z-Scores</div>
                  {velocity60d.length < 5 ? (
                    <div className="space-y-3 p-4 rounded-lg border border-amber-500/35 bg-amber-950/15">
                      <div className="text-xs font-mono text-amber-300 font-bold">
                        WARMING_UP ({velocity60d.length} / 5+ historical daily snapshots logged)
                      </div>
                      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 font-mono text-xs">
                        {(["GROWTH", "CYCLICAL", "SAFETY", "THEMATIC_ACTIVE"] as const).map((k) => {
                          const s = data?.sleeves?.[k];
                          return (
                            <div key={k} className="p-2.5 rounded bg-slate-900 border border-slate-800">
                              <div className="text-[10px] text-slate-400">{k.replace("_ACTIVE", "")}</div>
                              <div className="font-bold text-cyan-300 mt-0.5">{fmtSigned(s?.z_5d, 2, "σ")}</div>
                              <div className="text-[10px] text-slate-500">{s?.flow_5d_bn != null ? `${fmtSigned(s.flow_5d_bn, 2)}B` : "—"}</div>
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  ) : (
                    <div className="h-[270px] w-full">
                      <ResponsiveContainer width="100%" height="100%">
                        <LineChart data={velocity60d} margin={{ top: 8, right: 16, left: -12, bottom: 0 }}>
                          <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                          <XAxis dataKey="as_of_date" tick={{ fill: "#94a3b8", fontSize: 10 }} tickFormatter={(d: string) => String(d).slice(5)} />
                          <YAxis tick={{ fill: "#94a3b8", fontSize: 10 }} domain={["auto", "auto"]} />
                          <Tooltip
                            contentStyle={{ backgroundColor: "#090e1a", border: "1px solid #334155", borderRadius: 8, fontSize: 11 }}
                            formatter={(val: unknown) => (val == null ? "—" : `${Number(val).toFixed(2)}σ`)}
                          />
                          <Legend wrapperStyle={{ fontSize: 11 }} />
                          <ReferenceLine y={1} stroke="#475569" strokeDasharray="4 4" />
                          <ReferenceLine y={0} stroke="#64748b" />
                          <ReferenceLine y={-1} stroke="#475569" strokeDasharray="4 4" />
                          <Line type="monotone" dataKey="growth_flow_z_5d" name="Growth Z" stroke="#34d399" strokeWidth={2} dot={false} connectNulls />
                          <Line type="monotone" dataKey="cyclical_flow_z_5d" name="Cyclical Z" stroke="#38bdf8" strokeWidth={2} dot={false} connectNulls />
                          <Line type="monotone" dataKey="safety_flow_z_5d" name="Safety Z" stroke="#fbbf24" strokeWidth={2} dot={false} connectNulls />
                          <Line type="monotone" dataKey="thematic_vs_core_div_z" name="Thematic−Core Z" stroke="#c084fc" strokeWidth={1.5} strokeDasharray="3 3" dot={false} connectNulls />
                        </LineChart>
                      </ResponsiveContainer>
                    </div>
                  )}
                </div>

                {/* Right 40%: Leveraged & Inverse EOD Accelerator */}
                <div className="lg:col-span-5 rounded-xl border border-slate-800 bg-slate-950/75 p-4 space-y-3">
                  <div className="grid grid-cols-2 gap-2.5 font-mono">
                    <div className="p-2.5 rounded-lg bg-slate-900 border border-slate-800">
                      <div className="text-[10px] text-slate-400"><MetricTip term="EOD REBALANCE">Lev EOD Rebalance</MetricTip></div>
                      <div className={`text-lg font-bold mt-0.5 ${(velocity60d.at(-1)?.leveraged_eod_rebalance_bn ?? 0) >= 0 ? "text-emerald-300" : "text-rose-300"}`}>
                        {velocity60d.at(-1)?.leveraged_eod_rebalance_bn != null
                          ? `${fmtSigned(velocity60d.at(-1)?.leveraged_eod_rebalance_bn, 3)}B`
                          : "DATA_UNAVAILABLE"}
                      </div>
                    </div>
                    <div className="p-2.5 rounded-lg bg-slate-900 border border-slate-800">
                      <div className="text-[10px] text-slate-400"><MetricTip term="BEAR/BULL RATIO">Bear/Bull Ratio</MetricTip></div>
                      <div className={`text-lg font-bold mt-0.5 ${(velocity60d.at(-1)?.bear_bull_flow_ratio ?? 0) >= 2.0 ? "text-amber-300" : "text-cyan-300"}`}>
                        {velocity60d.at(-1)?.bear_bull_flow_ratio != null
                          ? `${fmtNum(velocity60d.at(-1)?.bear_bull_flow_ratio, 2)}x`
                          : "DATA_UNAVAILABLE"}
                      </div>
                    </div>
                  </div>

                  {(data?.leveraged_breakdown?.pair_ratios || []).length > 0 && (
                    <div className="flex flex-wrap gap-1.5 font-mono text-[10px]">
                      {data?.leveraged_breakdown.pair_ratios.map((pr) => (
                        <span key={pr.pair} className="px-2 py-0.5 rounded bg-slate-900 border border-slate-800 text-slate-300">
                          {pr.pair}: <strong className="text-cyan-300">{pr.aum_ratio != null ? `${pr.aum_ratio.toFixed(2)}x` : "—"}</strong>
                        </span>
                      ))}
                    </div>
                  )}

                  <div className="max-h-[190px] overflow-y-auto overflow-x-auto border border-slate-800 rounded-lg">
                    <table className="w-full text-left font-mono text-[11px]">
                      <thead className="bg-slate-900 text-slate-400 sticky top-0">
                        <tr>
                          <th className="py-1.5 px-2">ETF</th>
                          <th className="py-1.5 px-2">Lev</th>
                          <th className="py-1.5 px-2 text-right">AUM</th>
                          <th className="py-1.5 px-2 text-right">Flow</th>
                          <th className="py-1.5 px-2 text-right">EOD Rebal</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/60">
                        {(data?.leveraged_breakdown?.etfs || []).map((row) => (
                          <tr key={row.etf_ticker} className="hover:bg-slate-900/50">
                            <td className="py-1.5 px-2 font-bold text-white">${row.etf_ticker}</td>
                            <td className={`py-1.5 px-2 font-bold ${row.leverage_factor >= 0 ? "text-emerald-300" : "text-rose-300"}`}>
                              {row.leverage_factor > 0 ? `+${row.leverage_factor}x` : `${row.leverage_factor}x`}
                            </td>
                            <td className="py-1.5 px-2 text-right text-slate-300">{fmtAumB(row.aum_usd)}</td>
                            <td className={`py-1.5 px-2 text-right ${(row.net_flow_usd ?? 0) >= 0 ? "text-emerald-300" : "text-rose-300"}`}>
                              {fmtUsdM(row.net_flow_usd, 0)}
                            </td>
                            <td className={`py-1.5 px-2 text-right font-bold ${(row.eod_rebalance_usd ?? 0) >= 0 ? "text-emerald-300" : "text-rose-300"}`}>
                              {fmtUsdM(row.eod_rebalance_usd, 1)}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>
            </section>

            {/* BAND 3: 14-ETF OPTIONS x FLOW PAIRING QUADRANT & 78-ETF TAPE */}
            <section className="rounded-2xl border border-slate-800 bg-[#0c121e] p-5 space-y-4">
              <div>
                <h2 className="text-base font-bold text-white flex items-center gap-2">
                  <Compass className="h-4 w-4 text-cyan-400" />
                  <span>Band 3 &bull; 14+ ETF Options &times; Flow Pairing Quadrant &amp; Full 78-ETF Tape</span>
                </h2>
                <p className="text-xs text-slate-300 mt-1">
                  Plots real ETF flow velocity against options fear percentile to separate quiet institutional accumulation from overcrowded melt-ups or panic capitulation. Dashed arrows track T-20 &rarr; T-5 &rarr; Today migrations.
                </p>
              </div>

              <PairingQuadrantPlot
                pairings={data?.etf_options_pairings || []}
                trails={data?.etf_quadrant_trails || []}
              />

              {/* Collapsible Full 78-ETF Flow Tape */}
              <div className="rounded-xl border border-slate-800 bg-slate-950/60 overflow-hidden">
                <button
                  type="button"
                  onClick={() => setTapeOpen((v) => !v)}
                  className="w-full px-4 py-3 flex items-center justify-between text-xs font-mono font-bold text-cyan-200 hover:bg-slate-900/70 transition"
                >
                  <span>Full 78-ETF Institutional Flow Tape ({data?.etf_flow_tape_78?.length ?? 0} Tracked Vehicles)</span>
                  {tapeOpen ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
                </button>
                {tapeOpen && (
                  <div className="p-4 border-t border-slate-800 space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap gap-1.5 text-[10px] font-mono">
                        {["ALL", "CORE_INDEX", "GROWTH", "CYCLICAL", "SAFETY", "THEMATIC_ACTIVE", "LEVERAGED_BULL", "INVERSE_BEAR"].map((sl) => (
                          <button
                            key={sl}
                            type="button"
                            onClick={() => setTapeSleeve(sl)}
                            className={`px-2 py-1 rounded border transition ${
                              tapeSleeve === sl
                                ? "bg-cyan-600/30 border-cyan-400 text-white font-bold"
                                : "bg-slate-900 border-slate-800 text-slate-400 hover:text-white"
                            }`}
                          >
                            {sl.replace("_ACTIVE", "")}
                          </button>
                        ))}
                      </div>
                      <div className="relative">
                        <Search className="h-3.5 w-3.5 text-slate-500 absolute left-2.5 top-2" />
                        <input
                          type="text"
                          value={tapeSearch}
                          onChange={(e) => setTapeSearch(e.target.value)}
                          placeholder="Search ticker..."
                          className="pl-8 pr-3 py-1.5 rounded-lg bg-slate-900 border border-slate-700 text-xs font-mono text-white focus:border-cyan-400 outline-none"
                        />
                      </div>
                    </div>
                    <div className="overflow-x-auto max-h-[380px] overflow-y-auto border border-slate-800 rounded-lg">
                      <table className="w-full text-left font-mono text-xs">
                        <thead className="bg-slate-900 text-slate-400 sticky top-0">
                          <tr>
                            <th className="py-2 px-3">ETF</th>
                            <th className="py-2 px-3">Sleeve</th>
                            <th className="py-2 px-3 text-right">AUM ($B)</th>
                            <th className="py-2 px-3 text-right">5D Flow ($M)</th>
                            <th className="py-2 px-3 text-right">20D Flow ($M)</th>
                            <th className="py-2 px-3 text-right">Prem/Disc %</th>
                            <th className="py-2 px-3 text-right">EOD Rebal ($M)</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-800/60">
                          {filteredTape.map((r) => (
                            <tr key={r.etf_ticker} className="hover:bg-slate-900/50">
                              <td className="py-1.5 px-3 font-bold text-white">
                                ${r.etf_ticker} <span className="text-[10px] text-slate-500 font-normal ml-1">{r.name.slice(0, 26)}</span>
                              </td>
                              <td className="py-1.5 px-3 text-slate-300 text-[10px]">{r.sleeve}</td>
                              <td className="py-1.5 px-3 text-right text-slate-200">{fmtAumB(r.aum_usd)}</td>
                              <td className={`py-1.5 px-3 text-right ${(r.net_flow_5d_usd ?? 0) >= 0 ? "text-emerald-300" : "text-rose-300"}`}>{fmtUsdM(r.net_flow_5d_usd)}</td>
                              <td className={`py-1.5 px-3 text-right ${(r.net_flow_20d_usd ?? 0) >= 0 ? "text-emerald-300" : "text-rose-300"}`}>{fmtUsdM(r.net_flow_20d_usd)}</td>
                              <td className="py-1.5 px-3 text-right text-slate-300">{r.premium_discount_pct != null ? fmtSigned(r.premium_discount_pct, 2, "%") : "—"}</td>
                              <td className={`py-1.5 px-3 text-right ${(r.eod_rebalance_usd ?? 0) >= 0 ? "text-emerald-300" : "text-rose-300"}`}>{fmtUsdM(r.eod_rebalance_usd)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}
              </div>
            </section>

            {/* BAND 4: STEVE EISMAN INTRA-SECTOR ROTATION MATRIX */}
            <section className="rounded-2xl border border-slate-800 bg-[#0c121e] p-5 space-y-4">
              <div>
                <h2 className="text-base font-bold text-white flex items-center gap-2">
                  <span>Band 4 &bull; Steve Eisman Intra-Sector Rotation Matrix</span>
                  <MetricTip term="EISMAN SPREAD"><span className="text-xs font-mono text-cyan-300">(Spread ?)</span></MetricTip>
                </h2>
                <p className="text-xs text-slate-300 mt-1">
                  Tracks whether institutional managers are quietly rotating into Safety stocks inside each GICS sector before the headline sector ETF breaks down.
                </p>
              </div>

              {(data?.intra_sector_spreads || []).length === 0 ? (
                <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-5 text-xs font-mono text-slate-400">
                  DATA_UNAVAILABLE: Weekly constituent snapshots and 20D return spreads are warming up.
                </div>
              ) : (
                <div className="overflow-x-auto border border-slate-800 rounded-xl">
                  <table className="w-full text-left font-mono text-xs">
                    <thead className="bg-slate-900 text-slate-400">
                      <tr>
                        <th className="py-2.5 px-3">GICS Sector</th>
                        <th className="py-2.5 px-3 text-right">Safety 20D %</th>
                        <th className="py-2.5 px-3 text-right">Growth 20D %</th>
                        <th className="py-2.5 px-3 text-right">Cyclical 20D %</th>
                        <th className="py-2.5 px-3 text-right"><MetricTip term="EISMAN SPREAD">Safety &minus; Cyclical</MetricTip></th>
                        <th className="py-2.5 px-3 text-right">Safety &minus; Growth</th>
                        <th className="py-2.5 px-3 text-center">Internal Signal</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/70">
                      {(data?.intra_sector_spreads || []).map((row) => {
                        const sc = row.safety_vs_cyclical_20d_pct;
                        const signal =
                          sc != null && sc >= 2.0
                            ? "DEFENSIVE_ROTATION"
                            : sc != null && sc <= -2.0
                            ? "RISK_ON_LEADERSHIP"
                            : "NEUTRAL";
                        const scCell =
                          sc == null
                            ? "text-slate-500"
                            : sc >= 4.0
                            ? "bg-rose-950/60 text-rose-200 font-bold"
                            : sc >= 2.0
                            ? "bg-amber-950/50 text-amber-200 font-bold"
                            : sc <= -2.0
                            ? "bg-emerald-950/40 text-emerald-200 font-bold"
                            : "text-slate-200";
                        return (
                          <tr key={row.sector} className="hover:bg-slate-900/50">
                            <td className="py-2 px-3 font-bold text-white">{row.sector}</td>
                            <td className="py-2 px-3 text-right text-amber-200">{fmtSigned(row.safety_20d_pct, 2, "%")}</td>
                            <td className="py-2 px-3 text-right text-emerald-200">{fmtSigned(row.growth_20d_pct, 2, "%")}</td>
                            <td className="py-2 px-3 text-right text-cyan-200">{fmtSigned(row.cyclical_20d_pct, 2, "%")}</td>
                            <td className={`py-2 px-3 text-right ${scCell}`}>{fmtSigned(sc, 2, "%")}</td>
                            <td className="py-2 px-3 text-right text-slate-300">{fmtSigned(row.safety_vs_growth_20d_pct, 2, "%")}</td>
                            <td className="py-2 px-3 text-center">
                              <span
                                className={`px-2 py-0.5 rounded border text-[10px] font-bold ${
                                  signal === "DEFENSIVE_ROTATION"
                                    ? "bg-rose-950/60 border-rose-500/50 text-rose-200"
                                    : signal === "RISK_ON_LEADERSHIP"
                                    ? "bg-emerald-950/50 border-emerald-500/50 text-emerald-200"
                                    : "bg-slate-900 border-slate-700 text-slate-400"
                                }`}
                              >
                                {signal}
                              </span>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </section>

            {/* BAND 5: DUAL LEADERBOARD — SUPER-NODES VS CROWDED EXITS */}
            <section className="rounded-2xl border border-slate-800 bg-[#0c121e] p-5 space-y-4">
              <div>
                <h2 className="text-base font-bold text-white">
                  Band 5 &bull; Hydraulic Super-Nodes vs. Crowded Exits (Dual Leaderboard)
                </h2>
                <p className="text-xs text-slate-300 mt-1">
                  Highlights individual stocks receiving the strongest passive ETF tailwinds alongside crowded redemption traps guarded by live IBKR short borrow fees.
                </p>
              </div>

              <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
                {/* Left: Long Super-Nodes & PFE Leaders */}
                <div className="rounded-xl border border-emerald-500/30 bg-slate-950/70 p-4 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="text-xs font-mono font-bold text-emerald-300 uppercase flex items-center gap-1.5">
                      <ArrowUpRight className="h-4 w-4" />
                      <span><MetricTip term="HYDRAULIC SUPER-NODE">Top Super-Nodes &amp; PFE Longs</MetricTip></span>
                    </div>
                    <div className="flex items-center gap-1 text-[10px] font-mono text-slate-400">
                      <ArrowUpDown className="h-3 w-3" />
                      {(["pairing_score", "pfe_5d_pct_adv", "weight_drift_4w_bps", "iv_dispersion_pts"] as const).map((k) => (
                        <button
                          key={k}
                          type="button"
                          onClick={() => setLongSort(k)}
                          className={`px-1.5 py-0.5 rounded border ${longSort === k ? "border-emerald-400 text-emerald-200 bg-emerald-950/40" : "border-slate-800 text-slate-500 hover:text-slate-200"}`}
                        >
                          {k === "pairing_score" ? "Score" : k === "pfe_5d_pct_adv" ? "PFE" : k === "weight_drift_4w_bps" ? "Drift" : "IV Disp"}
                        </button>
                      ))}
                    </div>
                  </div>
                  <div className="overflow-x-auto max-h-[360px] overflow-y-auto border border-slate-800 rounded-lg">
                    <table className="w-full text-left font-mono text-[11px]">
                      <thead className="bg-slate-900 text-slate-400 sticky top-0">
                        <tr>
                          <th className="py-2 px-2">Ticker</th>
                          <th className="py-2 px-2">Bucket</th>
                          <th className="py-2 px-2 text-right">ETFs</th>
                          <th className="py-2 px-2 text-right"><MetricTip term="PFE">PFE 5D</MetricTip></th>
                          <th className="py-2 px-2 text-right"><MetricTip term="WEIGHT DRIFT">4W Drift</MetricTip></th>
                          <th className="py-2 px-2 text-right"><MetricTip term="IV DISPERSION">IV Disp</MetricTip></th>
                          <th className="py-2 px-2 text-right">Log</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/60">
                        {sortedLongs.length === 0 ? (
                          <tr>
                            <td colSpan={7} className="py-4 px-3 text-center text-slate-400">DATA_UNAVAILABLE</td>
                          </tr>
                        ) : (
                          sortedLongs.map((row) => (
                            <tr key={row.ticker} className="hover:bg-slate-900/50">
                              <td className="py-1.5 px-2 font-bold">
                                <Link href={`/stock-xray?symbol=${row.ticker}`} className="text-cyan-300 hover:underline">
                                  ${row.ticker}
                                </Link>
                              </td>
                              <td className="py-1.5 px-2 text-slate-300 text-[10px]">{row.eisman_bucket || "—"}</td>
                              <td className="py-1.5 px-2 text-right text-slate-300">{row.overlap_count_2pct ?? row.holding_etf_count ?? "—"}</td>
                              <td className="py-1.5 px-2 text-right text-emerald-300 font-bold">{fmtSigned(row.pfe_5d_pct_adv, 2, "%")}</td>
                              <td className="py-1.5 px-2 text-right text-cyan-200">
                                {row.weight_drift_4w_bps != null ? fmtSigned(row.weight_drift_4w_bps, 0, "bp") : <span className="text-amber-400 text-[10px]">WARMING_UP</span>}
                              </td>
                              <td className="py-1.5 px-2 text-right text-slate-200">{row.iv_dispersion_pts != null ? fmtSigned(row.iv_dispersion_pts, 1) : "—"}</td>
                              <td className="py-1.5 px-2 text-right">
                                <button
                                  type="button"
                                  onClick={() => handleLogSignal(row, "LONG")}
                                  className="px-2 py-0.5 rounded bg-emerald-600/25 hover:bg-emerald-600/45 border border-emerald-500/50 text-emerald-200 text-[10px] font-bold"
                                >
                                  {loggedTickers[row.ticker] || "Log"}
                                </button>
                              </td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  </div>
                </div>

                {/* Right: Crowded Exits & Short Traps */}
                <div className="rounded-xl border border-rose-500/30 bg-slate-950/70 p-4 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="text-xs font-mono font-bold text-rose-300 uppercase flex items-center gap-1.5">
                      <ArrowDownRight className="h-4 w-4" />
                      <span><MetricTip term="CROWDED EXIT">Top Crowded Exits (Short / Avoid)</MetricTip></span>
                    </div>
                    <div className="flex items-center gap-1 text-[10px] font-mono text-slate-400">
                      <ArrowUpDown className="h-3 w-3" />
                      {(["crowd_ratio_pct", "pfe_5d_pct_adv", "ibkr_borrow_fee_pct"] as const).map((k) => (
                        <button
                          key={k}
                          type="button"
                          onClick={() => setShortSort(k)}
                          className={`px-1.5 py-0.5 rounded border ${shortSort === k ? "border-rose-400 text-rose-200 bg-rose-950/40" : "border-slate-800 text-slate-500 hover:text-slate-200"}`}
                        >
                          {k === "crowd_ratio_pct" ? "Crowd" : k === "pfe_5d_pct_adv" ? "Outflow" : "Borrow"}
                        </button>
                      ))}
                    </div>
                  </div>
                  <div className="overflow-x-auto max-h-[360px] overflow-y-auto border border-slate-800 rounded-lg">
                    <table className="w-full text-left font-mono text-[11px]">
                      <thead className="bg-slate-900 text-slate-400 sticky top-0">
                        <tr>
                          <th className="py-2 px-2">Ticker</th>
                          <th className="py-2 px-2 text-right"><MetricTip term="CROWD RATIO">Crowd</MetricTip></th>
                          <th className="py-2 px-2 text-right"><MetricTip term="PFE">Outflow PFE</MetricTip></th>
                          <th className="py-2 px-2 text-right"><MetricTip term="WEIGHT DRIFT">4W Drift</MetricTip></th>
                          <th className="py-2 px-2 text-right"><MetricTip term="IV DISPERSION">IV Disp</MetricTip></th>
                          <th className="py-2 px-2 text-right">IBKR Borrow</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/60">
                        {sortedShorts.length === 0 ? (
                          <tr>
                            <td colSpan={6} className="py-4 px-3 text-center text-slate-400">DATA_UNAVAILABLE</td>
                          </tr>
                        ) : (
                          sortedShorts.map((row) => {
                            const blocked = Boolean(row.short_blocked_htb || (row.ibkr_borrow_fee_pct != null && row.ibkr_borrow_fee_pct >= 10.0));
                            return (
                              <tr key={row.ticker} className="hover:bg-slate-900/50">
                                <td className="py-1.5 px-2 font-bold">
                                  <Link href={`/stock-xray?symbol=${row.ticker}`} className="text-cyan-300 hover:underline">
                                    ${row.ticker}
                                  </Link>
                                </td>
                                <td className="py-1.5 px-2 text-right text-amber-300">{row.crowd_ratio_pct != null ? `${fmtNum(row.crowd_ratio_pct, 1)}%` : "—"}</td>
                                <td className="py-1.5 px-2 text-right text-rose-300 font-bold">{fmtSigned(row.pfe_5d_pct_adv, 2, "%")}</td>
                                <td className="py-1.5 px-2 text-right text-slate-300">
                                  {row.weight_drift_4w_bps != null ? fmtSigned(row.weight_drift_4w_bps, 0, "bp") : <span className="text-amber-400 text-[10px]">WARMING_UP</span>}
                                </td>
                                <td className="py-1.5 px-2 text-right text-slate-200">{row.iv_dispersion_pts != null ? fmtSigned(row.iv_dispersion_pts, 1) : "—"}</td>
                                <td className="py-1.5 px-2 text-right">
                                  {blocked ? (
                                    <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-rose-950/80 border border-rose-500/70 text-rose-200 text-[10px] font-bold">
                                      <ShieldAlert className="h-3 w-3" />
                                      SHORT BLOCKED &ge;10%
                                    </span>
                                  ) : row.ibkr_borrow_fee_pct != null ? (
                                    <span className="text-emerald-300">{fmtNum(row.ibkr_borrow_fee_pct, 2)}%</span>
                                  ) : (
                                    <span className="text-slate-500">—</span>
                                  )}
                                </td>
                              </tr>
                            );
                          })
                        )}
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>
            </section>

            {/* BAND 6: FORWARD ROTATION PREDICTIONS, TRIPWIRES & ACTIONABLE VERDICT */}
            <section className="rounded-2xl border border-cyan-500/35 bg-[#0c121e] p-5 space-y-5">
              <div>
                <h2 className="text-base font-bold text-white flex items-center gap-2">
                  <Target className="h-4 w-4 text-cyan-400" />
                  <span>Band 6 &bull; Forward Rotation Predictions, Tripwires &amp; Playbook</span>
                </h2>
                <p className="text-xs text-slate-300 mt-1">
                  Deterministic distance-to-tripwire gauges show how close the market is to flipping into the next tactical (1W&ndash;1M) or structural (3M&ndash;9M) capital rotation phase.
                </p>
              </div>

              {/* 5 Live Tripwires */}
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
                {(playbook?.tripwires || []).map((tw) => {
                  const pct = tw.triggered ? 100 : tw.distance_pct != null ? Math.max(5, Math.round(100 - tw.distance_pct)) : 0;
                  const valLabel =
                    tw.current_value == null
                      ? "DATA_UNAVAILABLE"
                      : typeof tw.current_value === "object"
                      ? Object.entries(tw.current_value).map(([k, v]) => `${k.replace("_5d", "")}: ${v ?? "—"}`).join(" | ")
                      : String(tw.current_value);
                  return (
                    <div
                      key={tw.name}
                      className={`p-3 rounded-xl border space-y-2 font-mono text-[11px] ${
                        tw.triggered ? "bg-rose-950/35 border-rose-500/60" : "bg-slate-950/75 border-slate-800"
                      }`}
                    >
                      <div className="flex items-start justify-between gap-1">
                        <span className="font-bold text-white leading-tight">{tw.name}</span>
                        {tw.triggered && (
                          <span className="px-1.5 py-0.5 rounded bg-rose-600/30 border border-rose-400 text-rose-200 text-[9px] shrink-0">
                            ACTIVE
                          </span>
                        )}
                      </div>
                      <div className="text-[10px] text-slate-300">{valLabel}</div>
                      <div className="text-[10px] text-slate-500">Trigger: {tw.threshold}</div>
                      <div className="h-1.5 rounded-full bg-slate-900 overflow-hidden">
                        <div
                          className={`h-full rounded-full ${tw.triggered ? "bg-rose-400" : pct >= 70 ? "bg-amber-400" : "bg-cyan-400"}`}
                          style={{ width: `${pct}%` }}
                        />
                      </div>
                      <div className="text-[10px] text-right text-cyan-300">
                        {tw.triggered ? "TRIGGERED" : tw.distance_pct != null ? `${tw.distance_pct}% away` : "—"}
                      </div>
                    </div>
                  );
                })}
              </div>

              {/* Tactical & Structural Cards */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div className="rounded-xl border border-cyan-500/30 bg-slate-950/75 p-4 space-y-3">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-mono font-bold text-cyan-300 uppercase">1W&ndash;1M Tactical Prediction</span>
                    <span className="px-2 py-0.5 rounded bg-cyan-950/70 border border-cyan-500/50 text-cyan-200 text-[10px] font-mono font-bold">
                      {humanizeLabel(playbook?.tactical_next_regime)}
                    </span>
                  </div>
                  <p className="text-xs text-slate-300">
                    Driven by Options Vol Gate, Leveraged EOD Rebalance, Buyback Blackout status, and 14-ETF Pairing Quadrant migrations.
                  </p>
                  <div className="space-y-1.5 text-xs font-mono">
                    <div className="text-[10px] text-slate-400 uppercase font-bold">Top 5 Forced-Flow Beneficiaries</div>
                    {(playbook?.top_5_beneficiaries || []).map((b) => (
                      <div key={b.ticker} className="flex items-center justify-between gap-2 py-1 border-b border-slate-800/60">
                        <Link href={`/stock-xray?symbol=${b.ticker}`} className="text-emerald-300 font-bold hover:underline">${b.ticker}</Link>
                        <span className="text-slate-300 text-[10px]">PFE {fmtSigned(b.pfe_5d_pct_adv, 2, "%")}</span>
                        <span className="text-slate-400 text-[10px] truncate max-w-[180px]">{b.ibkr_structure}</span>
                      </div>
                    ))}
                  </div>
                </div>

                <div className="rounded-xl border border-amber-500/30 bg-slate-950/75 p-4 space-y-3">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-mono font-bold text-amber-300 uppercase">3M&ndash;9M Structural Prediction</span>
                    <span className="px-2 py-0.5 rounded bg-amber-950/70 border border-amber-500/50 text-amber-200 text-[10px] font-mono font-bold">
                      {humanizeLabel(playbook?.structural_next_regime)}
                    </span>
                  </div>
                  <p className="text-xs text-slate-300">
                    Driven by Global Credit Impulse (US/China/Eurozone), 42 Macro Regime, CTA Trend &times; Carry, and 156w CFTC COT extremes.
                  </p>
                  <div className="space-y-1.5 text-xs font-mono">
                    <div className="text-[10px] text-slate-400 uppercase font-bold">Top 5 Crowded Liquidation Risks</div>
                    {(playbook?.top_5_victims || []).map((v) => (
                      <div key={v.ticker} className="flex items-center justify-between gap-2 py-1 border-b border-slate-800/60">
                        <Link href={`/stock-xray?symbol=${v.ticker}`} className="text-rose-300 font-bold hover:underline">${v.ticker}</Link>
                        <span className="text-slate-300 text-[10px]">Crowd {v.crowd_ratio_pct != null ? `${v.crowd_ratio_pct}%` : "—"}</span>
                        <span className={`text-[10px] ${v.short_blocked_htb ? "text-rose-400 font-bold" : "text-slate-400"}`}>
                          {v.short_blocked_htb ? "HTB >=10% BLOCKED" : v.ibkr_borrow_fee_pct != null ? `Fee ${v.ibkr_borrow_fee_pct}%` : "—"}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              </div>

              {/* Mandatory Closing Blocks: Actionable Verdict & Next Trade Advisor */}
              <div className="rounded-xl border border-emerald-500/40 bg-emerald-950/20 p-4 space-y-2">
                <div className="text-xs font-mono font-bold text-emerald-300 uppercase flex items-center gap-1.5">
                  <CheckCircle2 className="h-4 w-4" />
                  <span>Actionable Verdict</span>
                </div>
                <p className="text-sm text-emerald-100 leading-relaxed">
                  {playbook?.actionable_verdict || "DATA_UNAVAILABLE: Refresh flows and pairing to generate the actionable capital-flows verdict."}
                </p>
              </div>

              <div className="rounded-xl border border-cyan-500/35 bg-slate-950/80 p-4 space-y-3">
                <div className="text-xs font-mono font-bold text-cyan-300 uppercase">
                  Where &amp; What to Look Next (Next Trade Advisor)
                </div>
                <ul className="space-y-1.5 text-xs text-slate-200 list-disc list-inside">
                  {(playbook?.confirmation_assets_to_watch || []).map((item, i) => (
                    <li key={i}>{item}</li>
                  ))}
                </ul>
                <div className="flex flex-wrap gap-2 pt-1 font-mono text-xs">
                  <Link href="/options-lab" className="px-3 py-1.5 rounded-lg bg-slate-900 border border-slate-700 hover:border-cyan-400 text-cyan-200 transition">
                    Open Vol &amp; Payoff &rarr;
                  </Link>
                  <Link href="/trade-ideas-2" className="px-3 py-1.5 rounded-lg bg-slate-900 border border-slate-700 hover:border-cyan-400 text-cyan-200 transition">
                    Open Opportunities &rarr;
                  </Link>
                  <Link href="/risk-ledger" className="px-3 py-1.5 rounded-lg bg-slate-900 border border-slate-700 hover:border-emerald-400 text-emerald-200 transition">
                    Open Risk Ledger &rarr;
                  </Link>
                </div>
              </div>
            </section>
          </>
        )}
      </div>
    </div>
  );
}
