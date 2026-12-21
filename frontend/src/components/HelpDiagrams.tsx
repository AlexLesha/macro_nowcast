"use client";

import React from "react";
import type { HelpSlug } from "./ExplainPageLink";

const Box: React.FC<{
  x: number;
  y: number;
  w: number;
  h: number;
  fill: string;
  stroke: string;
  title: string;
  sub?: string;
  sub2?: string;
}> = ({ x, y, w, h, fill, stroke, title, sub, sub2 }) => (
  <g>
    <rect x={x} y={y} width={w} height={h} rx={10} fill={fill} stroke={stroke} strokeWidth={1.5} />
    <text x={x + w / 2} y={y + (sub ? (sub2 ? 24 : 26) : h / 2 + 4)} textAnchor="middle" fill="#f8fafc" fontSize="13" fontWeight="700" fontFamily="ui-monospace, SFMono-Regular, monospace">
      {title}
    </text>
    {sub && (
      <text x={x + w / 2} y={y + (sub2 ? 44 : 46)} textAnchor="middle" fill="#cbd5e1" fontSize="11" fontFamily="system-ui, sans-serif">
        {sub}
      </text>
    )}
    {sub2 && (
      <text x={x + w / 2} y={y + 62} textAnchor="middle" fill="#94a3b8" fontSize="10.5" fontFamily="system-ui, sans-serif">
        {sub2}
      </text>
    )}
  </g>
);

const Arrow: React.FC<{ x1: number; y1: number; x2: number; y2: number; color?: string }> = ({
  x1,
  y1,
  x2,
  y2,
  color = "#38bdf8",
}) => (
  <line
    x1={x1}
    y1={y1}
    x2={x2}
    y2={y2}
    stroke={color}
    strokeWidth={2}
    markerEnd={`url(#arrow-${color.replace("#", "")})`}
  />
);

const Defs: React.FC = () => (
  <defs>
    {["38bdf8", "34d399", "fbbf24", "fb7185"].map((hex) => (
      <marker key={hex} id={`arrow-${hex}`} markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">
        <path d="M0,0 L8,4 L0,8 Z" fill={`#${hex}`} />
      </marker>
    ))}
  </defs>
);

export const MacroCommandDiagram: React.FC = () => (
  <svg viewBox="0 0 920 260" className="w-full h-auto" role="img" aria-label="Two-Clock Macro Command schematic">
    <Defs />
    <rect x="0" y="0" width="920" height="260" rx="14" fill="#070d18" stroke="#1e293b" />
    <text x="24" y="28" fill="#38bdf8" fontSize="12" fontWeight="700" fontFamily="ui-monospace, monospace">
      HOW MACRO COMMAND (/) TURNS ECONOMY &amp; PLUMBING DATA INTO ASSET ALLOCATION
    </text>

    <Box x={24} y={50} w={215} h={82} fill="#1f1215" stroke="#fb7185" title="CLOCK A · CIRCUIT BREAKER" sub="SOFR−IORB · Reserves/GDP" sub2="HY OAS 20D Δ · VIX9D/VIX" />
    <Box x={24} y={154} w={215} h={82} fill="#0c1b2a" stroke="#38bdf8" title="CLOCK B · 6–12M TRAJECTORY" sub="Credit Impulse · Leading Pulse" sub2="OECD CLI · Quads · 42M GRID" />

    <Arrow x1={239} y1={91} x2={292} y2={91} color="#fb7185" />
    <Arrow x1={239} y1={195} x2={292} y2={195} color="#38bdf8" />

    <Box x={294} y={50} w={220} h={82} fill="#0c2019" stroke="#34d399" title="IBKR BARBELL SPLIT" sub="GREEN: 55% Core / 45% T-Bills" sub2="RED: 10% Core / 90% SGOV" />
    <Box x={294} y={154} w={220} h={82} fill="#161b2e" stroke="#fbbf24" title="4-STATE ROTATION STRIP" sub="Growth / Cyclical / Safety Z" sub2="Lev EOD Rebal · Bear/Bull" />

    <Arrow x1={514} y1={91} x2={566} y2={116} color="#34d399" />
    <Arrow x1={514} y1={195} x2={566} y2={166} color="#fbbf24" />

    <Box x={568} y={48} w={175} h={58} fill="#0f172a" stroke="#38bdf8" title="BAND 2 · VOL GATE" sub="Credit vs Debit Rule" />
    <Box x={568} y={116} w={175} h={58} fill="#0f172a" stroke="#38bdf8" title="BAND 3 · 3 HORIZONS" sub="1W–3M | 3–12M | 1–5Y" />
    <Box x={568} y={184} w={175} h={58} fill="#0f172a" stroke="#38bdf8" title="BAND 4 &amp; 5 · FLOWS" sub="PCA Gaps · Top 5 Countries" />

    <Arrow x1={743} y1={145} x2={774} y2={145} color="#34d399" />

    <Box x={776} y={76} w={120} h={138} fill="#0c2019" stroke="#34d399" title="BAND 6" sub="Top 5 Ranked" sub2="Next Trades" />
  </svg>
);

export const OptionsLabDiagram: React.FC = () => (
  <svg viewBox="0 0 920 250" className="w-full h-auto" role="img" aria-label="Dual-Clock Options Hydraulic Valve schematic">
    <Defs />
    <rect x="0" y="0" width="920" height="250" rx="14" fill="#070d18" stroke="#1e293b" />
    <text x="24" y="28" fill="#38bdf8" fontSize="12" fontWeight="700" fontFamily="ui-monospace, monospace">
      DUAL-CLOCK OPTIONS LAB (/options-lab): TIMING ENTRY &amp; PICKING THE RIGHT PAYOFF
    </text>

    <Box x={24} y={50} w={250} h={82} fill="#0c2019" stroke="#34d399" title="CLOCK 1 · OPEX DEALER FLOWS" sub="Net GEX · Gamma Flip · OI Walls" sub2="Vanna (VEX) · Charm (CEX) · vGEX" />
    <Box x={24} y={150} w={250} h={82} fill="#1f1a0c" stroke="#fbbf24" title="CLOCK 2 · MACRO-VOL SURFACE" sub="VIX9D/VIX · VIX/VIX3M · ^MOVE" sub2="30D VRP Z · 25Δ Skew · RV Cones" />

    <Arrow x1={274} y1={91} x2={336} y2={91} color="#34d399" />
    <Arrow x1={274} y1={191} x2={336} y2={191} color="#fbbf24" />

    <Box x={338} y={50} w={230} h={82} fill="#0c1b2a" stroke="#38bdf8" title="MODULE 3 · HYDRAULIC VALVE" sub="Pre-OPEX Pin vs Post-OPEX Unpin" sub2="Determines timing window" />
    <Box x={338} y={150} w={230} h={82} fill="#0c1b2a" stroke="#38bdf8" title="MODULE 4 &amp; 5 · CORRELATION" sub="^COR1M Dispersion · Pod Risk" sub2="Inverse-ETF Capitulation" />

    <Arrow x1={568} y1={91} x2={624} y2={125} color="#34d399" />
    <Arrow x1={568} y1={191} x2={624} y2={155} color="#fbbf24" />

    <Box x={626} y={56} w={270} h={168} fill="#0f1e2e" stroke="#38bdf8" title="IBKR PAYOFF ROUTER" sub="CB GREEN + VRP Z > +1.0 → Credit Spreads" sub2="CB RED / Vol Cheap → Debit Spreads / Collars" />
    <text x={761} y={152} textAnchor="middle" fill="#34d399" fontSize="11" fontWeight="600" fontFamily="ui-monospace, monospace">
      Support: Put Wall / Lower Cone
    </text>
    <text x={761} y={174} textAnchor="middle" fill="#fbbf24" fontSize="11" fontWeight="600" fontFamily="ui-monospace, monospace">
      Resistance: Call Wall / Upper Cone
    </text>
    <text x={761} y={198} textAnchor="middle" fill="#94a3b8" fontSize="10.5" fontFamily="system-ui, sans-serif">
      Module 6 scans VRP &amp; gamma squeezes
    </text>
  </svg>
);

export const TradeIdeasDiagram: React.FC = () => (
  <svg viewBox="0 0 920 250" className="w-full h-auto" role="img" aria-label="Trade Ideas 2 Multi-Scanner Funnel schematic">
    <Defs />
    <rect x="0" y="0" width="920" height="250" rx="14" fill="#070d18" stroke="#1e293b" />
    <text x="24" y="28" fill="#38bdf8" fontSize="12" fontWeight="700" fontFamily="ui-monospace, monospace">
      OPPORTUNITIES ENGINE (/trade-ideas-2): 12 SCANNERS FILTERED THROUGH HARD GATES
    </text>

    <Box x={24} y={48} w={235} h={42} fill="#0c1b2a" stroke="#38bdf8" title="S1–S4 · Springs, COT, Bubbles, Bottlenecks" />
    <Box x={24} y={98} w={235} h={42} fill="#0c1b2a" stroke="#38bdf8" title="S5–S7 · Gaps, CTA Futures, Revisions" />
    <Box x={24} y={148} w={235} h={42} fill="#0c2019" stroke="#34d399" title="S8 · ETF Capital Flows &amp; Super-Nodes" />
    <Box x={24} y={198} w={235} h={42} fill="#1f1a0c" stroke="#fbbf24" title="L1–L4 · Capital Cycle, Countries, Spin-Offs" />

    <Arrow x1={259} y1={144} x2={314} y2={144} color="#38bdf8" />

    <Box x={316} y={56} w={215} h={172} fill="#1a1626" stroke="#fbbf24" title="QUALITY &amp; RISK GATES" sub="1. Two Hard Gates (Trend + Solvency)" sub2="2. Macro Regime Throttle" />
    <text x={423} y={150} textAnchor="middle" fill="#fb7185" fontSize="11" fontWeight="700" fontFamily="ui-monospace, monospace">
      3. IBKR Borrow Fee Gate
    </text>
    <text x={423} y={170} textAnchor="middle" fill="#cbd5e1" fontSize="10.5" fontFamily="system-ui, sans-serif">
      Blocks crowded shorts (&ge;10% / &ge;15%)
    </text>
    <text x={423} y={194} textAnchor="middle" fill="#34d399" fontSize="10.5" fontFamily="system-ui, sans-serif">
      4. Options IV Disp + 25Δ Skew Pairing
    </text>

    <Arrow x1={531} y1={144} x2={582} y2={112} color="#34d399" />
    <Arrow x1={531} y1={144} x2={582} y2={178} color="#38bdf8" />

    <Box x={584} y={56} w={155} h={92} fill="#0c2019" stroke="#34d399" title="6 DISCOVERY TABS" sub="Scorecards (0–100)" sub2="Finviz Basket Export" />
    <Box x={584} y={160} w={155} h={68} fill="#0f172a" stroke="#38bdf8" title="SIGNAL LEDGER" sub="Auto-logs S8 &ge; 75" />

    <Arrow x1={739} y1={102} x2={772} y2={102} color="#34d399" />
    <Arrow x1={739} y1={194} x2={772} y2={170} color="#38bdf8" />

    <Box x={774} y={56} w={122} h={172} fill="#0c1b2a" stroke="#38bdf8" title="NEXT STEP" sub="Deep-dive in" sub2="/stock-xray" />
    <text x={835} y={156} textAnchor="middle" fill="#34d399" fontSize="11" fontWeight="700" fontFamily="ui-monospace, monospace">
      Size in
    </text>
    <text x={835} y={176} textAnchor="middle" fill="#34d399" fontSize="11" fontWeight="700" fontFamily="ui-monospace, monospace">
      /risk-ledger
    </text>
  </svg>
);

export const StockXRayDiagram: React.FC = () => (
  <svg viewBox="0 0 920 245" className="w-full h-auto" role="img" aria-label="Stock X-Ray 8-module forensic pipeline schematic">
    <Defs />
    <rect x="0" y="0" width="920" height="245" rx="14" fill="#070d18" stroke="#1e293b" />
    <text x="24" y="28" fill="#38bdf8" fontSize="12" fontWeight="700" fontFamily="ui-monospace, monospace">
      STOCK DESK (/stock-xray): 8-MODULE FORENSIC CHECK BEFORE RISKING REAL CAPITAL
    </text>

    <Box x={24} y={52} w={200} h={70} fill="#0c1b2a" stroke="#38bdf8" title="1. CONVICTION &amp; ETF" sub="Form 4 · 10-Q · IBKR Borrow" sub2="PFE · Crowd · IV Disp" />
    <Box x={244} y={52} w={200} h={70} fill="#1f1a0c" stroke="#fbbf24" title="2. HOT NEWS (10D)" sub="Catalysts vs Price Action" sub2="Sentiment Shift" />
    <Box x={464} y={52} w={200} h={70} fill="#0c2019" stroke="#34d399" title="3. TRAFFIC LIGHT" sub="Moat · Cash · Solvency" sub2="Macro Fit Verdict" />
    <Box x={684} y={52} w={212} h={70} fill="#0f172a" stroke="#38bdf8" title="4. 12Q FORENSIC WALK" sub="Rev · Margin · FCF · ROIC" sub2="Sloan Accruals · Net Debt" />

    <Arrow x1={224} y1={87} x2={242} y2={87} color="#38bdf8" />
    <Arrow x1={444} y1={87} x2={462} y2={87} color="#fbbf24" />
    <Arrow x1={664} y1={87} x2={682} y2={87} color="#34d399" />

    <Box x={24} y={150} w={200} h={70} fill="#0f172a" stroke="#38bdf8" title="5. HEDGEYE 3 PODS" sub="Growth · Margins · CapAlloc" sub2="Peer Valuation Table" />
    <Box x={244} y={150} w={200} h={70} fill="#1f1215" stroke="#fb7185" title="6. MACRO SCENARIOS" sub="Bull Catalysts vs Bear" sub2="Rate &amp; Yield Shock" />
    <Box x={464} y={150} w={200} h={70} fill="#0c1b2a" stroke="#38bdf8" title="7. LIVE OPTIONS" sub="GEX · Flip · Put/Call Walls" sub2="Live 25Δ Skew · Simulator" />
    <Box x={684} y={150} w={212} h={70} fill="#0c2019" stroke="#34d399" title="8. DOSSIER &amp; ACTION" sub="Reg S-K 401(f) Audit" sub2="Buy / Spread / Hedge / Pass" />

    <Arrow x1={224} y1={185} x2={242} y2={185} color="#38bdf8" />
    <Arrow x1={444} y1={185} x2={462} y2={185} color="#fb7185" />
    <Arrow x1={664} y1={185} x2={682} y2={185} color="#34d399" />
  </svg>
);

export const RiskLedgerDiagram: React.FC = () => (
  <svg viewBox="0 0 920 230" className="w-full h-auto" role="img" aria-label="Risk Ledger Capital Architecture schematic">
    <Defs />
    <rect x="0" y="0" width="920" height="230" rx="14" fill="#070d18" stroke="#1e293b" />
    <text x="24" y="28" fill="#38bdf8" fontSize="12" fontWeight="700" fontFamily="ui-monospace, monospace">
      RISK LEDGER (/risk-ledger): SURVIVAL FIRST, COMPOUNDING SECOND
    </text>

    <Box x={24} y={62} w={155} h={118} fill="#0c1b2a" stroke="#38bdf8" title="YOUR NAV" sub="e.g. $100,000" sub2="Scaled live in header" />
    <Arrow x1={179} y1={121} x2={212} y2={121} color="#38bdf8" />

    <Box x={214} y={50} w={195} h={66} fill="#0c2019" stroke="#34d399" title="KISS-LITE CORE" sub="VT + GLDM (0% Crypto)" sub2="55% Green | 35% Amb | 10% Red" />
    <Box x={214} y={128} w={195} h={66} fill="#1f1a0c" stroke="#fbbf24" title="T-BILL COLLATERAL" sub="SGOV / USFR Yielding Cash" sub2="45% Green | 65% Amb | 90% Red" />

    <Arrow x1={409} y1={121} x2={446} y2={121} color="#fbbf24" />

    <Box x={448} y={52} w={215} h={142} fill="#1f1215" stroke="#fb7185" title="3 HARD RISK CAPS" sub="1.0% NAV Max Stop / Trade" sub2="25% Max Correlated Cluster" />
    <text x={555} y={154} textAnchor="middle" fill="#fbbf24" fontSize="10.5" fontWeight="700" fontFamily="ui-monospace, monospace">
      Margin &le; 35% of T-Bills
    </text>
    <text x={555} y={176} textAnchor="middle" fill="#cbd5e1" fontSize="10" fontFamily="system-ui, sans-serif">
      Shares = (NAV × 1%) ÷ |Entry − Stop|
    </text>

    <Arrow x1={663} y1={121} x2={700} y2={121} color="#34d399" />

    <Box x={702} y={52} w={194} h={142} fill="#0c1b2a" stroke="#38bdf8" title="SIGNAL LEDGER" sub="Append-only outcomes:" sub2="T+5 · T+20 · T+60" />
    <text x={799} y={154} textAnchor="middle" fill="#34d399" fontSize="10.5" fontWeight="700" fontFamily="ui-monospace, monospace">
      Real Win Rate &amp; Payoff
    </text>
    <text x={799} y={176} textAnchor="middle" fill="#cbd5e1" fontSize="10" fontFamily="system-ui, sans-serif">
      Calibrates to 300 real trades
    </text>
  </svg>
);

export const CapitalFlowsDiagram: React.FC = () => (
  <svg viewBox="0 0 920 245" className="w-full h-auto" role="img" aria-label="Capital Flows 6-Band Hydraulic Workstation schematic">
    <Defs />
    <rect x="0" y="0" width="920" height="245" rx="14" fill="#070d18" stroke="#1e293b" />
    <text x="24" y="28" fill="#38bdf8" fontSize="12" fontWeight="700" fontFamily="ui-monospace, monospace">
      CAPITAL FLOWS WORKSTATION (/capital-flows): FROM 78-ETF PLUMBING TO NEXT ROTATION
    </text>

    <Box x={24} y={50} w={195} h={80} fill="#0c1b2a" stroke="#38bdf8" title="BAND 1 · CONVERGENCE" sub="4-State Hydraulic Regime" sub2="5 Pillars + Buyback Blackout" />
    <Box x={24} y={148} w={195} h={76} fill="#1f1a0c" stroke="#fbbf24" title="BAND 2 · VELOCITY &amp; LEV" sub="60D Sleeve Z-Scores" sub2="EOD Rebal + Bear/Bull Ratio" />

    <Arrow x1={219} y1={90} x2={252} y2={90} color="#38bdf8" />
    <Arrow x1={219} y1={186} x2={252} y2={186} color="#fbbf24" />

    <Box x={254} y={50} w={215} h={80} fill="#0c2019" stroke="#34d399" title="BAND 3 · 14+ ETF QUADRANT" sub="Flow Z vs IV Pctile Trails" sub2="+ Full 78-ETF Flow Tape" />
    <Box x={254} y={148} w={215} h={76} fill="#1f1215" stroke="#fb7185" title="BAND 4 · EISMAN SPREADS" sub="Safety vs Cyclical / Growth" sub2="Across All 11 GICS Sectors" />

    <Arrow x1={469} y1={90} x2={502} y2={120} color="#34d399" />
    <Arrow x1={469} y1={186} x2={502} y2={156} color="#fb7185" />

    <Box x={504} y={56} w={188} h={162} fill="#0f172a" stroke="#38bdf8" title="BAND 5 · LEADERBOARD" sub="Super-Nodes vs Crowded Exits" sub2="PFE_5d · 4W Wt Drift · IV Disp" />
    <text x={598} y={154} textAnchor="middle" fill="#fb7185" fontSize="10.5" fontWeight="700" fontFamily="ui-monospace, monospace">
      IBKR Borrow Guard (&ge;10%)
    </text>
    <text x={598} y={178} textAnchor="middle" fill="#34d399" fontSize="10.5" fontFamily="ui-monospace, monospace">
      1-Click Log &rarr; SignalLedger
    </text>

    <Arrow x1={692} y1={137} x2={724} y2={137} color="#34d399" />

    <Box x={726} y={56} w={170} h={162} fill="#0c2019" stroke="#34d399" title="BAND 6 · PLAYBOOK" sub="5 Live Tripwire Gauges" sub2="1W–1M &amp; 3M–9M Paths" />
    <text x={811} y={154} textAnchor="middle" fill="#fbbf24" fontSize="10.5" fontWeight="700" fontFamily="ui-monospace, monospace">
      Actionable Verdict
    </text>
    <text x={811} y={178} textAnchor="middle" fill="#cbd5e1" fontSize="10.5" fontFamily="system-ui, sans-serif">
      Next Trade Advisor
    </text>
  </svg>
);

export const HelpDiagram: React.FC<{ slug: HelpSlug }> = ({ slug }) => {
  switch (slug) {
    case "macro-command":
      return <MacroCommandDiagram />;
    case "options-lab":
      return <OptionsLabDiagram />;
    case "capital-flows":
      return <CapitalFlowsDiagram />;
    case "trade-ideas":
      return <TradeIdeasDiagram />;
    case "stock-xray":
      return <StockXRayDiagram />;
    case "risk-ledger":
      return <RiskLedgerDiagram />;
  }
};
