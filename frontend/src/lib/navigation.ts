/**
 * ============================================================================
 * CRITICAL ARCHITECTURE CONTRACT: TOP & BOTTOM MENUS (SINGLE SOURCE OF TRUTH)
 * ============================================================================
 * NOTE TO DEVELOPERS:
 * This file defines the canonical list of navigation routes for MacroPulse Alpha.
 * Both the Top Header Navigation (Navigation.tsx) and Bottom Footer Navigation
 * (Footer.tsx) use this list to render text-based single-row navigation with
 * pipe separators.
 *
 * Whenever a new page or route is added, renamed, or modified:
 * ALWAYS UPDATE BOTH SIDES (TOP AND BOTTOM) BY KEEPING THIS LIST SYNCHRONIZED!
 * ============================================================================
 */

export interface NavItem {
  label: string;
  href: string;
  shortLabel?: string;
}

export const MAIN_NAV_ITEMS: NavItem[] = [
  { label: "Summary", href: "/" },
  { label: "Framework Synthesis", href: "/synthesis" },
  { label: "Liquidity & Allocation", href: "/liquidity-allocation" },
  { label: "Trade Ideas", href: "/trade-ideas" },
  { label: "Trade Ideas 2", href: "/trade-ideas-2" },
  { label: "Stock Analysis", href: "/stock-analysis" },
  { label: "Policy Scenarios", href: "/scenarios" },
  { label: "42 Macro Deep-Dive", href: "/42-macro" },
  { label: "Global GRID Matrix", href: "/global-grid" },
  { label: "Commodities & Alts", href: "/commodities-alternatives" },
  { label: "Options & Vol Lab", href: "/options-lab" },
  { label: "Options Replay", href: "/options-replay" },
  { label: "Share Buybacks", href: "/buybacks" },
  { label: "VP Bubble & Cycle Radar", href: "/vp-radar" },
  { label: "Cross-Asset Alpha", href: "/cross-asset-alpha" },
];

