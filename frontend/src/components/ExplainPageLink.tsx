"use client";

import React from "react";
import { BookOpen, ExternalLink } from "lucide-react";

export type HelpSlug =
  | "macro-command"
  | "options-lab"
  | "capital-flows"
  | "trade-ideas"
  | "stock-xray"
  | "risk-ledger";

interface ExplainPageLinkProps {
  slug: HelpSlug;
  className?: string;
}

export const ExplainPageLink: React.FC<ExplainPageLinkProps> = ({ slug, className = "" }) => {
  return (
    <a
      href={`/help/${slug}`}
      target="_blank"
      rel="noopener noreferrer"
      title="Open plain-English tutorial, diagrams & asset-allocation playbook in a new window"
      className={`inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border border-cyan-500/50 bg-cyan-950/50 hover:bg-cyan-900/60 hover:border-cyan-400 text-cyan-200 hover:text-white text-xs font-mono font-semibold transition whitespace-nowrap shadow-sm ${className}`}
    >
      <BookOpen className="h-3.5 w-3.5 text-cyan-300 shrink-0" />
      <span>Explain this page</span>
      <ExternalLink className="h-3 w-3 text-cyan-400/80 shrink-0" />
    </a>
  );
};
