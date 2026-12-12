"use client";

import React from "react";
import { ShieldCheck, Sparkles, Compass } from "lucide-react";

export interface SectionVerdictAdvisorProps {
  sectionTitle?: string;
  whatItMeans?: string;
  ifItChanges?: string;
  verdict: string;
  lookNext?: string[];
  tone?: "emerald" | "amber" | "rose" | "cyan";
}

export const SectionVerdictAdvisor: React.FC<SectionVerdictAdvisorProps> = ({
  sectionTitle,
  whatItMeans,
  ifItChanges,
  verdict,
  lookNext = [],
  tone = "cyan",
}) => {
  const borderAccent =
    tone === "emerald"
      ? "border-emerald-500/35"
      : tone === "amber"
        ? "border-amber-500/40"
        : tone === "rose"
          ? "border-rose-500/45"
          : "border-cyan-500/35";

  return (
    <div className={`rounded-xl bg-[#090e1a]/90 border ${borderAccent} p-4 space-y-3`}>
      {(sectionTitle || whatItMeans || ifItChanges) && (
        <div className="space-y-1 border-b border-slate-800/80 pb-2.5">
          {sectionTitle && (
            <div className="text-[11px] font-mono uppercase tracking-wider text-slate-400 font-bold flex items-center gap-1.5">
              <Compass className="h-3.5 w-3.5 text-cyan-400" />
              <span>{sectionTitle}</span>
            </div>
          )}
          {whatItMeans && (
            <p className="text-xs text-slate-300 leading-relaxed">
              <strong className="text-slate-100">Plain-English Takeaway:</strong> {whatItMeans}
            </p>
          )}
          {ifItChanges && (
            <p className="text-xs text-slate-400 leading-relaxed">
              <strong className="text-slate-200">What Flip / Change Means:</strong> {ifItChanges}
            </p>
          )}
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-3.5">
        <div className="rounded-lg bg-slate-950/75 border border-slate-800 p-3 space-y-1.5">
          <div className="flex items-center gap-1.5 text-[11px] font-mono font-bold text-cyan-300 uppercase">
            <ShieldCheck className="h-3.5 w-3.5" />
            <span>Actionable Verdict (Outcomes &amp; Positioning)</span>
          </div>
          <p className="text-xs text-slate-200 leading-relaxed">{verdict}</p>
        </div>

        <div className="rounded-lg bg-slate-950/75 border border-slate-800 p-3 space-y-1.5">
          <div className="flex items-center gap-1.5 text-[11px] font-mono font-bold text-emerald-300 uppercase">
            <Sparkles className="h-3.5 w-3.5" />
            <span>Where &amp; What to Look Next (Next Trade Advisor)</span>
          </div>
          {lookNext.length > 0 ? (
            <ul className="space-y-1 text-xs text-slate-200 leading-relaxed list-disc pl-4">
              {lookNext.map((item, idx) => (
                <li key={idx}>{item}</li>
              ))}
            </ul>
          ) : (
            <p className="text-xs text-slate-400">
              Monitor cross-asset credit spreads (`HYG`/`LQD`), real yields (`DFII10`), and VIX term structure (`VIX9D`/`VIX`) for confirmation.
            </p>
          )}
        </div>
      </div>
    </div>
  );
};
