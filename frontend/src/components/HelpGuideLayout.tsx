"use client";

import React from "react";
import Link from "next/link";
import {
  ArrowLeft,
  ArrowRight,
  BookOpen,
  CheckCircle2,
  Compass,
  Layers,
  Lightbulb,
  Zap,
} from "lucide-react";
import type { HelpGuide } from "@/lib/helpGuidesData";
import { HELP_GUIDE_ORDER } from "@/lib/helpGuidesData";
import { HelpDiagram } from "./HelpDiagrams";

export const HelpGuideLayout: React.FC<{ guide: HelpGuide }> = ({ guide }) => {
  return (
    <div className="min-h-screen bg-[#070b12] text-slate-100">
      <div className="max-w-5xl mx-auto px-4 md:px-6 py-6 space-y-6">
        {/* Top switcher across all 5 guides */}
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800 bg-[#0c121e] px-4 py-3">
          <div className="flex flex-wrap items-center gap-1.5 text-xs font-mono">
            <span className="inline-flex items-center gap-1.5 text-cyan-300 font-bold mr-2">
              <BookOpen className="h-4 w-4" />
              <span>User Guide</span>
            </span>
            {HELP_GUIDE_ORDER.map((item) => (
              <Link
                key={item.slug}
                href={`/help/${item.slug}`}
                className={`px-2.5 py-1 rounded-lg border transition ${
                  item.slug === guide.slug
                    ? "bg-cyan-600/30 border-cyan-400 text-white font-bold"
                    : "bg-slate-900 border-slate-800 text-slate-300 hover:bg-slate-800"
                }`}
              >
                {item.shortTitle}
              </Link>
            ))}
          </div>
          <Link
            href={guide.liveHref}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-emerald-600/20 hover:bg-emerald-600/35 border border-emerald-500/50 text-emerald-300 text-xs font-mono font-bold transition"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            <span>Open Live {guide.shortTitle}</span>
          </Link>
        </div>

        {/* Hero */}
        <header className="rounded-2xl border border-cyan-500/30 bg-gradient-to-br from-[#0e172a] via-[#0c121e] to-[#09121e] p-6 space-y-3 shadow-xl">
          <div className="flex flex-wrap items-center gap-2 text-xs font-mono">
            <span className="px-2 py-0.5 rounded bg-cyan-500/15 border border-cyan-500/40 text-cyan-300 font-bold uppercase">
              Plain-English Tutorial
            </span>
            <span className="text-slate-400">Live Page: {guide.liveHref}</span>
          </div>
          <h1 className="text-2xl md:text-3xl font-bold text-white tracking-tight">
            {guide.title}
          </h1>
          <p className="text-sm md:text-base text-slate-200 leading-relaxed">
            {guide.oneMinuteSummary}
          </p>
          <div className="rounded-xl bg-emerald-950/30 border border-emerald-500/40 px-4 py-3 text-sm text-emerald-200">
            <strong className="font-mono text-xs uppercase tracking-wider text-emerald-300 block mb-0.5">
              Main Job for Your Next Trade &amp; Portfolio
            </strong>
            {guide.primaryDecision}
          </div>

          <div className="flex flex-wrap gap-2 pt-2 text-xs font-mono">
            {[
              { href: "#diagram", label: "System Diagram" },
              { href: "#indicators", label: "Indicators & Algos" },
              { href: "#scenarios", label: "When Data Changes" },
              { href: "#checklist", label: "Allocation Playbook" },
              { href: "#connections", label: "How It Connects" },
            ].map((anc) => (
              <a
                key={anc.href}
                href={anc.href}
                className="px-2.5 py-1 rounded bg-slate-900/90 border border-slate-700 text-slate-300 hover:border-cyan-400 hover:text-white transition"
              >
                {anc.label}
              </a>
            ))}
          </div>
        </header>

        {/* Schematic Diagram */}
        <section id="diagram" className="rounded-2xl border border-slate-800 bg-[#0c121e] p-5 space-y-3">
          <div className="flex items-center gap-2 text-sm font-mono font-bold text-cyan-300 uppercase tracking-wide">
            <Layers className="h-4 w-4" />
            <span>How Everything Fits Together (Visual Schematic)</span>
          </div>
          <div className="overflow-x-auto">
            <div className="min-w-[680px]">
              <HelpDiagram slug={guide.slug} />
            </div>
          </div>
          <p className="text-xs text-slate-300 leading-relaxed">{guide.diagramCaption}</p>
        </section>

        {/* Sections / Indicators / Algos */}
        <section id="indicators" className="space-y-4">
          <div className="flex items-center gap-2 text-sm font-mono font-bold text-white uppercase tracking-wide">
            <Compass className="h-4 w-4 text-cyan-400" />
            <span>Indicators, Frameworks &amp; Algorithms Explained Simply</span>
          </div>
          <div className="grid grid-cols-1 gap-4">
            {guide.sections.map((sec) => (
              <article
                key={sec.title}
                className="rounded-2xl border border-slate-800 bg-[#0c121e] p-5 space-y-3"
              >
                <div>
                  <h2 className="text-base font-bold text-white">{sec.title}</h2>
                  <p className="text-sm text-slate-300 mt-1 leading-relaxed">{sec.plainEnglish}</p>
                </div>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  {sec.items.map((it) => (
                    <div
                      key={it.name}
                      className="rounded-xl border border-slate-800 bg-slate-950/70 p-3.5 space-y-1.5"
                    >
                      <div className="text-xs font-mono font-bold text-cyan-300">{it.name}</div>
                      <p className="text-xs text-slate-200 leading-relaxed">
                        <strong className="text-slate-400">What it is:</strong> {it.meaning}
                      </p>
                      <p className="text-xs text-emerald-200 leading-relaxed">
                        <strong className="text-emerald-400">How to act:</strong> {it.action}
                      </p>
                    </div>
                  ))}
                </div>
              </article>
            ))}
          </div>
        </section>

        {/* When Data Changes Scenarios */}
        <section id="scenarios" className="rounded-2xl border border-amber-500/30 bg-[#0c121e] p-5 space-y-4">
          <div className="flex items-center gap-2 text-sm font-mono font-bold text-amber-300 uppercase tracking-wide">
            <Zap className="h-4 w-4" />
            <span>&ldquo;When Data Changes&rdquo; — Real-World Decision Scenarios</span>
          </div>
          <div className="space-y-3">
            {guide.scenarios.map((sc, idx) => (
              <div
                key={sc.trigger}
                className="rounded-xl border border-slate-800 bg-slate-950/75 p-4 grid grid-cols-1 lg:grid-cols-3 gap-3 text-xs"
              >
                <div className="space-y-1">
                  <div className="font-mono font-bold text-amber-300 uppercase text-[11px]">
                    Scenario {idx + 1} · Trigger
                  </div>
                  <p className="text-white font-semibold leading-snug">{sc.trigger}</p>
                </div>
                <div className="space-y-1">
                  <div className="font-mono font-bold text-cyan-300 uppercase text-[11px]">
                    What It Means in Plain English
                  </div>
                  <p className="text-slate-300 leading-relaxed">{sc.whatItMeans}</p>
                </div>
                <div className="space-y-1">
                  <div className="font-mono font-bold text-emerald-300 uppercase text-[11px]">
                    Next Trade &amp; Asset Allocation Move
                  </div>
                  <p className="text-emerald-200 leading-relaxed">{sc.nextMove}</p>
                </div>
              </div>
            ))}
          </div>
        </section>

        {/* 3-Minute Allocation & Trade Checklist */}
        <section id="checklist" className="rounded-2xl border border-emerald-500/35 bg-emerald-950/15 p-5 space-y-3">
          <div className="flex items-center gap-2 text-sm font-mono font-bold text-emerald-300 uppercase tracking-wide">
            <Lightbulb className="h-4 w-4" />
            <span>3-Minute Asset Allocation &amp; Next-Trade Checklist</span>
          </div>
          <ol className="space-y-2.5">
            {guide.checklist.map((step, i) => (
              <li key={i} className="flex items-start gap-2.5 text-sm text-slate-200 leading-relaxed">
                <CheckCircle2 className="h-4 w-4 text-emerald-400 shrink-0 mt-0.5" />
                <span>
                  <strong className="font-mono text-emerald-300 mr-1.5">Step {i + 1}:</strong>
                  {step}
                </span>
              </li>
            ))}
          </ol>
        </section>

        {/* Cross-page connections */}
        <section id="connections" className="rounded-2xl border border-slate-800 bg-[#0c121e] p-5 space-y-3">
          <div className="text-sm font-mono font-bold text-cyan-300 uppercase tracking-wide">
            How This Page Connects to the Rest of MacroPulse Alpha
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {guide.connections.map((c) => (
              <div
                key={c.targetSlug}
                className="rounded-xl border border-slate-800 bg-slate-950/70 p-4 flex flex-col justify-between gap-2"
              >
                <div>
                  <div className="text-sm font-bold text-white">{c.pageName}</div>
                  <p className="text-xs text-slate-300 mt-1 leading-relaxed">{c.reason}</p>
                </div>
                <div className="flex items-center gap-3 text-xs font-mono pt-1">
                  <Link href={c.liveHref} className="text-cyan-300 hover:underline inline-flex items-center gap-1">
                    <span>Open page</span>
                    <ArrowRight className="h-3 w-3" />
                  </Link>
                  <Link href={`/help/${c.targetSlug}`} className="text-emerald-300 hover:underline">
                    Read its guide
                  </Link>
                </div>
              </div>
            ))}
          </div>
        </section>

        <footer className="text-center text-[11px] font-mono text-slate-500 pb-6">
          Maintenance Rule: Update this guide whenever indicators, frameworks, algorithms, or allocation rules on{" "}
          {guide.liveHref} meaningfully change.
        </footer>
      </div>
    </div>
  );
};
