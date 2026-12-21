/**
 * ============================================================================
 * CRITICAL ARCHITECTURE CONTRACT: TOP & BOTTOM MENUS (SINGLE SOURCE OF TRUTH)
 * ============================================================================
 * Phase 5C-2 Promotion (6 Decision Modules + Context & Archive):
 * Both Top Header Navigation (`Navigation.tsx`) and Bottom Footer (`Footer.tsx`)
 * render `MAIN_NAV_ITEMS` (6 Decision Modules) and `CONTEXT_ARCHIVE_NAV_ITEMS`
 * synchronously so zero legacy URLs break.
 * ============================================================================
 */

export interface NavItem {
  label: string;
  href: string;
  shortLabel?: string;
}

export const MAIN_NAV_ITEMS: NavItem[] = [
  { label: "Macro Command", href: "/" },
  { label: "Vol & Payoff", href: "/options-lab" },
  { label: "Capital Flows", href: "/capital-flows" },
  { label: "Opportunities", href: "/trade-ideas-2" },
  { label: "Stock Desk", href: "/stock-xray" },
  { label: "Risk Ledger", href: "/risk-ledger" },
];

export const CONTEXT_ARCHIVE_NAV_ITEMS: NavItem[] = [
  { label: "42 Macro Deep-Dive", href: "/42-macro" },
  { label: "Liquidity & Allocation", href: "/liquidity-allocation" },
  { label: "VP Bubble & Cycle Radar", href: "/vp-radar" },
  { label: "Cross-Asset Alpha", href: "/cross-asset-alpha" },
  { label: "Share Buybacks", href: "/buybacks" },
  { label: "Options Replay", href: "/options-replay" },
  { label: "Commodities & Alts", href: "/commodities-alternatives" },
  { label: "Global GRID Matrix", href: "/global-grid" },
  { label: "Policy Scenarios", href: "/scenarios" },
  { label: "Framework Synthesis", href: "/synthesis" },
  { label: "Pipeline Lab", href: "/sources-test" },
];
