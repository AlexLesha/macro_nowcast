"use client";

import React, { useEffect } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowRight, Sparkles } from "lucide-react";

export default function LegacyTradeIdeasRedirectPage() {
  const router = useRouter();

  useEffect(() => {
    router.replace("/trade-ideas-2");
  }, [router]);

  return (
    <div className="min-h-screen bg-[#070b14] text-slate-100 flex items-center justify-center px-4">
      <div className="max-w-lg w-full rounded-2xl border border-cyan-500/40 bg-[#0d1424] p-6 space-y-4 text-center font-mono shadow-2xl">
        <div className="inline-flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-cyan-400">
          <Sparkles className="h-4 w-4" />
          <span>Legacy Scanner Consolidated</span>
        </div>
        <h1 className="text-lg font-bold text-white">
          Redirecting to Asymmetric Opportunity Ranker (/trade-ideas-2)
        </h1>
        <p className="text-xs text-slate-300 leading-relaxed">
          The legacy Trade Ideas scanner has been unified into the single Module 3 Asymmetric Opportunity Ranker
          combining CTA Trend+Carry, Cross-Asset Fair-Value Gaps, 156w CFTC COT extremes, Point-in-Time Revisions
          Breadth, IBKR Payoff Structures, and IBKR Borrow Guards.
        </p>
        <Link
          href="/trade-ideas-2"
          className="inline-flex items-center justify-center gap-2 px-5 py-2.5 rounded-xl bg-cyan-600 hover:bg-cyan-500 text-white text-xs font-bold transition"
        >
          <span>Continue to Opportunity Ranker</span>
          <ArrowRight className="h-4 w-4" />
        </Link>
      </div>
    </div>
  );
}
