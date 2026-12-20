import type { HelpSlug } from "@/components/ExplainPageLink";

export interface GuideItem {
  name: string;
  meaning: string;
  action: string;
}

export interface GuideSection {
  title: string;
  plainEnglish: string;
  items: GuideItem[];
}

export interface GuideScenario {
  trigger: string;
  whatItMeans: string;
  nextMove: string;
}

export interface GuideConnection {
  pageName: string;
  liveHref: string;
  targetSlug: HelpSlug;
  reason: string;
}

export interface HelpGuide {
  slug: HelpSlug;
  shortTitle: string;
  title: string;
  liveHref: string;
  oneMinuteSummary: string;
  primaryDecision: string;
  diagramCaption: string;
  sections: GuideSection[];
  scenarios: GuideScenario[];
  checklist: string[];
  connections: GuideConnection[];
}

export const HELP_GUIDE_ORDER: { slug: HelpSlug; shortTitle: string; liveHref: string }[] = [
  { slug: "macro-command", shortTitle: "Macro Command", liveHref: "/" },
  { slug: "options-lab", shortTitle: "Vol & Payoff", liveHref: "/options-lab" },
  { slug: "trade-ideas", shortTitle: "Opportunities", liveHref: "/trade-ideas-2" },
  { slug: "stock-xray", shortTitle: "Stock Desk", liveHref: "/stock-xray" },
  { slug: "risk-ledger", shortTitle: "Risk Ledger", liveHref: "/risk-ledger" },
];

export const HELP_GUIDES: Record<HelpSlug, HelpGuide> = {
  "macro-command": {
    slug: "macro-command",
    shortTitle: "Macro Command",
    title: "Macro Command (/): Your Morning Cockpit for Market Weather & Asset Allocation",
    liveHref: "/",
    oneMinuteSummary:
      "Think of this page as the weather radar and seatbelt light before you step outside. It blends two clocks: Clock A checks if the financial plumbing is breaking TODAY (short-term safety), and Clock B tracks where the economy and money flows are heading over the next 6 to 12 months. Together they tell you how much cash vs. investments to hold right now and which asset classes deserve your next dollar.",
    primaryDecision:
      "Decide your portfolio split between safe T-Bills (SGOV/USFR) and core investments (VT/GLDM, 0% crypto), know whether selling options is allowed today, and pick which 1–2 asset classes or countries to favor over the next 3–12 months.",
    diagramCaption:
      "Read left to right: Clock A immediately sets your survival posture (IBKR Barbell), while Clock B plus the 4-State Rotation Strip steer where capital flows across Bands 2–5, producing the Top 5 ranked trade ideas in Band 6.",
    sections: [
      {
        title: "Band 1 · Two-Clock Macro Command & IBKR Barbell",
        plainEnglish:
          "Separates urgent market stress (Clock A) from slower economic trends (Clock B) so you never confuse a one-week panic with a 12-month recession — or vice versa.",
        items: [
          {
            name: "Clock A · Circuit Breaker (GREEN / AMBER / RED)",
            meaning:
              "Watches 4 real-time stress alarms: SOFR−IORB (bank overnight cash tightness), Reserves/GDP (WRESBAL/GDP liquidity cushion), HY OAS 20D change (junk bond panic), and VIX9D/VIX (immediate fear vs. normal fear).",
            action:
              "GREEN = normal risk-taking. AMBER = tighten stops and shrink size. RED = stop selling options immediately, move up to 90% into T-Bills (SGOV/USFR), and wait for stress to cool.",
          },
          {
            name: "IBKR Barbell (KISS-Lite + T-Bills)",
            meaning:
              "Splits your account between an idle compounding core (VT global stocks + GLDM gold, 0% crypto) and yielding T-Bill collateral (SGOV/USFR) that backs options and futures trades.",
            action:
              "GREEN: 55% Core / 45% T-Bills. AMBER: 35% Core / 65% T-Bills. RED: 10% Core / 90% T-Bills.",
          },
          {
            name: "Clock B · 6–12M Trajectory & Credit Impulse",
            meaning:
              "Tracks whether new borrowing in the US (13-week Credit Impulse) and globally (China/Eurozone/US) is speeding up or slowing down, alongside OECD G10 CLI leading diffusion.",
            action:
              "Expanding credit favors stocks, industrials, and commodities. Contracting credit favors T-Bills, long government bonds (IEF/TLT), and gold.",
          },
          {
            name: "Leading Alpha Pulse, Hedgeye Quads & 42 Macro GRID",
            meaning:
              "Combines forward-looking growth and inflation indicators into 4 seasons: Quad 1 Goldilocks (growth up, inflation down), Quad 2 Reflation (both up), Quad 3 Stagflation (growth down, inflation up), Quad 4 Deflation (both down).",
            action:
              "Use the Quad season to pick winners (Quad 1: tech/growth; Quad 2: energy/cyclicals/metals; Quad 3: energy/gold/cash; Quad 4: T-Bills/bonds/defensive staples).",
          },
        ],
      },
      {
        title: "Band 2 · Options & Vol Gate + Next 10-Day Binary Catalysts",
        plainEnglish:
          "Acts as a traffic light for options traders. It tells you if options are expensive enough to sell for income, or cheap enough to buy for protection or upside.",
        items: [
          {
            name: "VRP Z-Score & VIX9D/VIX",
            meaning:
              "Compares 'expected fear' (VIX/IV) against 'actual recent price swings' (realized volatility). High positive VRP Z (> +1.0) means insurance is expensive.",
            action:
              "Only sell defined-risk credit spreads when CB is GREEN and VRP Z is positive. If VIX9D/VIX > 1.05 or CB is RED, switch to buying debit spreads or holding cash.",
          },
          {
            name: "10-Day Binary Catalysts",
            meaning:
              "Lists upcoming CPI, FOMC, payrolls, and Treasury events that can cause sudden overnight gaps.",
            action:
              "Reduce short-dated exposure 1–2 days before major events and never hold naked short options through them.",
          },
        ],
      },
      {
        title: "Band 3 · 3-Horizon Unconstrained IBKR Allocation Matrix",
        plainEnglish:
          "Maps your exact playbook across three timeframes so short-term swings do not wreck long-term investments.",
        items: [
          {
            name: "1W–3M Tactical | 3M–12M Swing | 1Y–5Y Compounding",
            meaning:
              "Each bucket lists the right IBKR vehicles (SPX/XSP options, Micro futures MES/MGC/MCL/ZN, or VT/GLDM/SGOV) matching the current macro climate.",
            action:
              "Keep tactical trades small (max 1% NAV risk per trade), swing themes aligned with Clock B, and long-term wealth anchored to KISS-Lite + T-Bills.",
          },
        ],
      },
      {
        title: "Band 4 · Cross-Asset Waterfall, 'Who Is Lying?' & 4-State Rotation Strip",
        plainEnglish:
          "Reveals where big institutional money is actually moving — and spots when one asset class is mispriced compared to everything else.",
        items: [
          {
            name: "Macro Waterfall (Credit Impulse × DFII10)",
            meaning:
              "Ranks 5 major asset classes (Equities, Energy/Commodities, Gold/Metals, Sovereign Duration, USD) using Credit Impulse and 60-day moves in 10Y real TIPS yields (DFII10).",
            action:
              "Favor the #1–#2 OVERWEIGHT buckets and avoid or hedge the #4–#5 UNDERWEIGHT buckets.",
          },
          {
            name: "'Who Is Lying?' PCA Gap & CTA Trend×Carry",
            meaning:
              "Uses statistical regression to find assets trading ≥1.5σ away from macro fair value, plus CTA futures trend and carry scores.",
            action:
              "A negative gap (spot below fair value) flags a potential catch-up LONG; a positive gap warns of an overextended SHORT/trim candidate.",
          },
          {
            name: "4-State Institutional Rotation Strip",
            meaning:
              "Combines 78-ETF flow Z-scores (Growth, Cyclical, Safety) with leveraged ETF EOD Rebalance ($B) and Bear/Bull Capitulation Ratio (SQQQ+SOXS vs TQQQ+SOXL).",
            action:
              "Follow the active mode: Passive Growth Grind (ride QQQ/SMH/Growth), Cyclical Broadening (rotate to RSP/XLI/PAVE), Forced Safety Stampede (XLP/XLV/SGOV), or Post-Flush Snapback (buy high-PFE rebounders). Click any of the Top 3 Beneficiaries to inspect it in Stock Desk.",
          },
        ],
      },
      {
        title: "Band 5 & Band 6 · Global Countries 12M & Top 5 Opportunities",
        plainEnglish:
          "Shows the strongest and weakest countries globally (filtering out expensive-to-borrow shorts) and surfaces the 5 best cross-engine trade ideas right now.",
        items: [
          {
            name: "Top 5 Longs / Bottom 5 Shorts Countries",
            meaning:
              "Ranks global ETFs by OECD leading indicators, central bank policy cycle, and macro tailwinds while checking live IBKR short borrow fees.",
            action:
              "Pair long top-ranked countries with selective shorts only when IBKR borrow fees are reasonable (< 10%/yr).",
          },
          {
            name: "Top 5 Asymmetric Opportunities & Economy Resync Button",
            meaning:
              "Pulls the highest-conviction setups from Trade Ideas 2, Cross-Asset Gaps, CTA, and Capital Flows PFE (respecting Circuit Breaker bans). The bottom maintenance button manually reloads slow Economy history (excludes Options Replay).",
            action:
              "Never click any Band 6 idea blindly — open it in Stock Desk (/stock-xray) to verify solvency and options skew, then size it in Risk Ledger (/risk-ledger). Only use the bottom Resync button rarely, as it consumes heavy DB bandwidth.",
          },
        ],
      },
    ],
    scenarios: [
      {
        trigger: "Clock A Circuit Breaker flips GREEN → RED",
        whatItMeans:
          "Bank funding, credit spreads, or short-term fear (VIX9D/VIX) just cracked simultaneously. Correlations jump toward 1 and dip-buying fails more often.",
        nextMove:
          "Move IBKR Barbell to 10% Core / 90% T-Bills (SGOV/USFR). Halt ALL short-volatility credit spreads immediately; use defined-risk put spreads or cash only.",
      },
      {
        trigger: "Credit Impulse shifts CONTRACTION → EXPANSION while DFII10 falls",
        whatItMeans:
          "Money creation is accelerating and inflation-adjusted bond yields are easing — classic fuel for economic growth and stock multiples.",
        nextMove:
          "Shift Macro Waterfall toward OVERWEIGHT Equities (SPY/QQQ/VT) and Energy/Commodities (CPER/USO), cutting excess long-duration Treasury exposure.",
      },
      {
        trigger: "Rotation Strip flips to FORCED SAFETY STAMPEDE",
        whatItMeans:
          "Big funds are actively dumping Growth/Cyclicals and hiding in Utilities, Staples, Healthcare, and T-Bills.",
        nextMove:
          "Tilt equity exposure to top-PFE Safety ETFs (XLP, XLV, XLU, USMV) plus SGOV. Only consider shorting crowded Growth names with IBKR borrow fee < 5%.",
      },
      {
        trigger: "PCA flags an asset ≥ 1.5σ away ('Who Is Lying?')",
        whatItMeans:
          "That asset is moving strongly against its own macro peers — either a lagging catch-up opportunity or a crowded overshoot.",
        nextMove:
          "Click Open Cross-Asset Gap Radar to confirm R² fit and check if fundamentals agree before trading mean reversion.",
      },
      {
        trigger: "Bear/Bull Flow Ratio spikes > 2.0x after VIX > 24",
        whatItMeans:
          "Traders are panic-buying 3x inverse ETFs (SQQQ/SOXS/SPXU) near the highs of fear — fuel for a violent short-covering bounce once fear cools.",
        nextMove:
          "Watch VIX9D/VIX drop below 0.94 in Vol & Payoff (/options-lab). When it does, redeploy SGOV cash into high-PFE QQQ/SMH/IWM rebounders via call spreads.",
      },
    ],
    checklist: [
      "Check Clock A Circuit Breaker color first — it overrides every other signal on the platform.",
      "Align your actual account cash vs. invested balance to the IBKR Barbell split (55/45, 35/65, or 10/90).",
      "Read Band 2 Vol Gate and 10-day catalysts so you know whether to buy or sell options this week.",
      "Scan Band 4 Macro Waterfall and the 4-State Rotation Strip to pick the 1–2 favored asset classes and sleeves.",
      "Click a Band 6 or Top 3 Beneficiary ticker into Stock Desk (/stock-xray) to verify company quality and size the risk in Risk Ledger (/risk-ledger).",
    ],
    connections: [
      {
        pageName: "Vol & Payoff (/options-lab)",
        liveHref: "/options-lab",
        targetSlug: "options-lab",
        reason: "Deep-dives into the Band 2 Vol Gate, SPY dealer GEX walls, and exact options payoff selection.",
      },
      {
        pageName: "Opportunities (/trade-ideas-2)",
        liveHref: "/trade-ideas-2",
        targetSlug: "trade-ideas",
        reason: "Expands the Band 4 Rotation Strip into the full 14-ETF Pairing Matrix and all 12 trade scanners.",
      },
      {
        pageName: "Stock Desk (/stock-xray)",
        liveHref: "/stock-xray",
        targetSlug: "stock-xray",
        reason: "Vets individual tickers surfaced in Band 4 Top 3 Beneficiaries and Band 6 Top 5 Opportunities.",
      },
      {
        pageName: "Risk Ledger (/risk-ledger)",
        liveHref: "/risk-ledger",
        targetSlug: "risk-ledger",
        reason: "Translates the Band 1 IBKR Barbell into exact dollar amounts, 1% stop-loss share counts, and outcome tracking.",
      },
    ],
  },

  "options-lab": {
    slug: "options-lab",
    shortTitle: "Vol & Payoff",
    title: "Vol & Payoff (/options-lab): Timing Entries & Choosing the Best IBKR Structure",
    liveHref: "/options-lab",
    oneMinuteSummary:
      "Even a great macro call loses money if you enter at the wrong moment or use the wrong options structure. This page looks under the hood of the options market using two clocks: Clock 1 maps the invisible magnet/bumper levels created by options dealers before expiration (OPEX), and Clock 2 tells you whether volatility is cheap or expensive so you know whether to buy spreads, sell spreads, or stand aside.",
    primaryDecision:
      "Time your entries around dealer support/resistance (Put Wall, Call Wall, Gamma Flip) and select the highest-probability IBKR structure (Credit Spread, Debit Spread, Collar, or Futures/Shares).",
    diagramCaption:
      "Clock 1 tracks near-term dealer hedging flows around monthly OPEX, while Clock 2 prices market fear and correlation. Both feed the IBKR Payoff Router and Module 6 VRP scanner.",
    sections: [
      {
        title: "Module 1 · Clock 1: Event-Anchored Dealer Microstructure",
        plainEnglish:
          "Options market makers must constantly buy or sell stock to stay hedged. Their mechanical hedging acts like shock absorbers (Positive GEX) or rocket boosters (Negative GEX).",
        items: [
          {
            name: "Net GEX Regime & Gamma Flip Price",
            meaning:
              "Positive GEX means dealers buy dips and sell rips (calm, choppy market). Negative GEX means dealers sell dips and buy rips (fast, trend-accelerating moves). Gamma Flip is the price border between the two.",
            action:
              "Above Gamma Flip (Positive GEX): favor mean-reversion, buying near Put Wall and trimming near Call Wall. Below Flip (Negative GEX): cut size, respect momentum, and use defined-risk debit spreads.",
          },
          {
            name: "Call Wall, Put Wall & Intraday vGEX Walls",
            meaning:
              "Strikes with the largest open interest act as ceiling (Call Wall) and floor (Put Wall). Intraday vGEX tracks today's fresh volume vs. old open interest to spot breakouts early.",
            action:
              "Do not chase longs right underneath a heavy Call Wall. Anchor stop-losses or short puts outside the Put Wall.",
          },
          {
            name: "Vanna (VEX) & Charm (CEX)",
            meaning:
              "Vanna buys stock automatically when fear (IV) drops. Charm buys or sells stock slowly as expiration approaches and time decays.",
            action:
              "Strong positive VEX + CEX into quiet weeks creates upward drift — ideal for holding trend longs or defined-risk bullish spreads.",
          },
          {
            name: "OPEX Unpin Risk & Breeden-Litzenberger Density",
            meaning:
              "Shows how tightly stock price is pinned to the monthly expiration strike — and the risk of a sudden snap once those options expire. The BL curve displays the market's true implied probability of future prices.",
            action:
              "Avoid betting on giant breakouts during high-pin weeks before Friday OPEX; watch the week AFTER OPEX for real directional moves.",
          },
        ],
      },
      {
        title: "Module 2 · Clock 2: Macro-Vol Surface & IBKR Payoff Router",
        plainEnglish:
          "Measures whether option prices are cheap or expensive relative to actual moves, bond market stress, and history.",
        items: [
          {
            name: "VIX9D/VIX, VIX/VIX3M & ^MOVE Bond Vol",
            meaning:
              "When short-term fear (VIX9D) jumps above normal 30-day fear (VIX), the curve inverts (> 1.0) — markets are pricing immediate panic. ^MOVE checks if Treasury bonds are panicking too.",
            action:
              "Backwardation (VIX9D/VIX > 1.05) + rising ^MOVE = danger. Switch from selling options to buying hedges or holding cash.",
          },
          {
            name: "30D VRP Z-Score & 25Δ Put/Call Skew",
            meaning:
              "VRP Z shows how overpriced options are compared to real volatility. 25Δ Skew compares crash insurance (puts) to upside lottery tickets (calls).",
            action:
              "VRP Z > +1.0 with CB GREEN = sell defined-risk credit spreads (you get paid rich premiums). Skew very steep = crash puts are expensive, so use put spreads instead of naked puts.",
          },
          {
            name: "Zero-Mean RV Cones & 20D Spot-Vol Correlation",
            meaning:
              "RV Cones draw the realistic trading corridor for the next 15–112 days. Spot-Vol correlation checks whether vol rises on selloffs (normal) or rises on rallies (speculative call-chase blow-off).",
            action:
              "If Spot-Vol correlation flips positive (> 0), avoid chasing breakouts — consider tightening stops or rolling into vertical spreads.",
          },
        ],
      },
      {
        title: "Modules 3–6 · OPEX Cycle, Dispersion, Sweeps & VRP Scanner",
        plainEnglish:
          "Add big-picture timing, single-stock dispersion, panic readings, and ready-to-trade systematic scans.",
        items: [
          {
            name: "Module 3 · OPEX Hydraulic Valve Cycle",
            meaning:
              "Tracks the monthly rhythm around expiration: pre-OPEX pinning, OPEX day release, and post-OPEX trend window (Cem Karsan / Noel Smith framework).",
            action:
              "Deploy fresh directional swing trades mainly during post-OPEX unpin windows when dealer chains loosen.",
          },
          {
            name: "Module 4 · ^COR1M Implied Correlation & Dispersion",
            meaning:
              "Measures if stocks are moving in lockstep. Low ^COR1M (< 26) means stock-picking works; high ^COR1M (≥ 38) means macro panic dominates everything.",
            action:
              "Low correlation = pick individual high-PFE leaders in Stock Desk. High correlation = trade index hedges or T-Bills.",
          },
          {
            name: "Module 5 & 6 · Capitulation & VRP / Gamma Scanner",
            meaning:
              "Tracks inverse-ETF panic volume and scans liquid ETFs/stocks for overpriced volatility (VRP harvesting) or tight gamma squeeze setups.",
            action:
              "Always cross-check Module 6 trades against Clock A Circuit Breaker before entering.",
          },
        ],
      },
    ],
    scenarios: [
      {
        trigger: "SPY breaks below Gamma Flip into Negative GEX",
        whatItMeans:
          "Dealers stop cushioning drops and start selling into weakness. Intraday swings grow larger and sharper in both directions.",
        nextMove:
          "Cut position sizes by 30–50%, pause dip-buying, and replace short-put spreads with defined-risk Put Debit Spreads or higher T-Bill weight.",
      },
      {
        trigger: "VIX9D/VIX jumps above 1.05 (inverted curve)",
        whatItMeans:
          "Immediate 9-day panic is higher than 30-day fear — typical during acute macro shocks or liquidity scares.",
        nextMove:
          "Stop opening short-volatility positions immediately. Wait for VIX9D/VIX to roll back under 0.94 to signal the fear peak has passed.",
      },
      {
        trigger: "Post-OPEX Monday opens with high positive Vanna (VEX)",
        whatItMeans:
          "Friday's pinning options just vanished, and any drop in VIX forces dealers to buy back short-stock hedges.",
        nextMove:
          "Look for breakouts above the prior Call Wall in SPY/QQQ/SMH using 30–60 DTE Bull Call Spreads.",
      },
      {
        trigger: "^COR1M spikes above 38 vs. stays below 26",
        whatItMeans:
          "Above 38 = everything sells off together (macro wave). Below 26 = fundamentals and ETF flows separate winners from losers.",
        nextMove:
          "Above 38: focus on macro hedges and SGOV. Below 26: hunt single-stock alpha in Opportunities (/trade-ideas-2).",
      },
      {
        trigger: "VRP Z-Score > +1.0 while CB is GREEN vs. CB is RED",
        whatItMeans:
          "Options premiums are statistically rich — great income when stress is contained, dangerous trap if plumbing is cracking.",
        nextMove:
          "CB GREEN: harvest defined-risk credit spreads (30–45 DTE, 15–20Δ short strikes). CB RED: stay out of short-vol regardless of how high VRP looks.",
      },
    ],
    checklist: [
      "Start with SPY, then switch to your target ticker ($QQQ, $IWM, $NVDA, $GLD, $TLT) in the top selector.",
      "Read Module 1: Are we above or below Gamma Flip? Where are the Put Wall floor and Call Wall ceiling?",
      "Read Module 2: Is VIX9D/VIX below 1.0 and ^MOVE calm? What does the IBKR Payoff Router recommend?",
      "Check ^COR1M in Module 4 to decide between index trades vs. single-stock picks.",
      "Never place a trade wider than 1.0% NAV max risk — log your exact spread in Risk Ledger (/risk-ledger).",
    ],
    connections: [
      {
        pageName: "Macro Command (/)",
        liveHref: "/",
        targetSlug: "macro-command",
        reason: "Provides the Clock A Circuit Breaker status that authorizes or bans short-volatility strategies.",
      },
      {
        pageName: "Opportunities (/trade-ideas-2)",
        liveHref: "/trade-ideas-2",
        targetSlug: "trade-ideas",
        reason: "Pairs these exact options signals with 78-ETF money flows across 14 rotation ETFs and top stocks.",
      },
      {
        pageName: "Stock Desk (/stock-xray)",
        liveHref: "/stock-xray",
        targetSlug: "stock-xray",
        reason: "Inspects live single-stock 25Δ skew, GEX, and strike walls for any individual equity.",
      },
      {
        pageName: "Risk Ledger (/risk-ledger)",
        liveHref: "/risk-ledger",
        targetSlug: "risk-ledger",
        reason: "Tracks whether your margin stays ≤ 35% of T-Bill collateral and logs realized option spread outcomes.",
      },
    ],
  },

  "trade-ideas": {
    slug: "trade-ideas",
    shortTitle: "Opportunities",
    title: "Opportunities (/trade-ideas-2): Finding Vetted Trades Across 12 Autonomous Scanners",
    liveHref: "/trade-ideas-2",
    oneMinuteSummary:
      "Instead of staring at 5,000 tickers guessing what to buy, this page runs 12 specialized hunting engines (S1–S8 for 1–3 month swings, L1–L4 for 6–12 month investments and spin-offs) and passes every idea through hard quality gates, macro alignment, and live IBKR short-borrow safety checks.",
    primaryDecision:
      "Surface a short list of high-conviction long, short, commodity, futures, and ETF-flow-driven setups ready to inspect in Stock Desk and size in Risk Ledger.",
    diagramCaption:
      "All 12 scanners (including S8 Capital Flows & PFE) run independently so one slow feed never blanks the page. Every idea is filtered by Hard Gates, Macro Regime, IBKR Borrow Fees, and Options Pairing before displaying in the 6 tabs.",
    sections: [
      {
        title: "Tabs 1 & 2 · Short Horizon (1–3M) & Long Horizon (6–12M)",
        plainEnglish:
          "Groups tactical swings separately from multi-quarter investments so you always match your holding period to the signal.",
        items: [
          {
            name: "S1 Coiled Springs · S2 COT Extremes · S3 Bubble Shorts",
            meaning:
              "S1 hunts compressed setups about to break out; S2 spots crowded futures positioning (CFTC COT) ready to unwind; S3 flags extreme parabolic blow-offs.",
            action:
              "Use S1/S2 for defined-risk swings with tight stops. Only trade S3 shorts via Put Debit Spreads — never naked shorts.",
          },
          {
            name: "S5 Cross-Asset Gaps · S6 CTA Trend+Carry · S7 Revisions",
            meaning:
              "S5 trades ≥1.5σ macro fair-value gaps; S6 rides 12 IBKR micro futures trends; S7 follows stocks where Wall Street analysts are actively raising or cutting FY1 EPS estimates.",
            action:
              "Highest hit rates happen when trend (S6) and estimate revisions (S7) point the same way as the macro Quad.",
          },
          {
            name: "L1 Capital Cycle + Insiders · L2 Countries · L4 Commodities",
            meaning:
              "L1 pairs starving-supply industries with real insider Form 4 buying; L2 finds countries with improving terms-of-trade; L4 catches multi-year commodity bases.",
            action:
              "Best suited for 6–12 month core swing positions held in shares or LEAPS.",
          },
        ],
      },
      {
        title: "Tabs 3, 4 & 5 · Spin-Offs, Bottlenecks & CTA/Revisions",
        plainEnglish:
          "Specialized research desks that uncover hidden catalysts normal screeners miss.",
        items: [
          {
            name: "L3 Spin-Off Watchlist (Alarms)",
            meaning:
              "Tracks SEC Form 10 spin-offs where index funds are forced to dump shares blindly after separation. Stages move WATCH → FORCED_SELLING → FLASHING_ALARM.",
            action:
              "Wait until forced-selling volume dries up and price reclaims its Spin-Off Anchored VWAP alongside insider buying.",
          },
          {
            name: "S4 Supply-Chain Bottlenecks",
            meaning:
              "Combines BEA industry linkages, FRED shortage gauges, ISM/GDELT news intensity, and 10-Q text diffs to spot firms gaining pricing power from shortages.",
            action:
              "Use the built-in Finviz link to inspect every supplier basket visually and compare relative strength.",
          },
        ],
      },
      {
        title: "Tab 6 · Capital Flows & Super-Nodes (Phase 5A/5B)",
        plainEnglish:
          "Tracks real money flowing through 78 institutional ETFs (including 3x leveraged/inverse funds) and pairs those flows with live options signals.",
        items: [
          {
            name: "14-ETF Options × Flow Pairing Matrix",
            meaning:
              "Tags each major ETF as STEALTH_ACCUMULATION (strong inflows + calm IV + flattening skew), CROWDED_EXHAUSTION (extreme inflows + upside call chase), FORCED_DISTRIBUTION (outflows + rising put skew), or HEDGED_CAPITULATION (panic outflows + extreme IV).",
            action:
              "Buy STEALTH_ACCUMULATION on dips; trim/hedge CROWDED_EXHAUSTION; watch HEDGED_CAPITULATION for snapbacks once VIX9D/VIX drops below 0.94.",
          },
          {
            name: "Hydraulic Super-Nodes, PFE_5d & Crowd Ratio",
            meaning:
              "Finds stocks held heavily (≥2%) by 3+ ETFs. PFE_5d measures implied 5-day ETF flow vs. normal trading volume; Crowd Ratio measures ETF ownership vs. free float.",
            action:
              "High PFE + low IV Dispersion (< +8 pts) favors cheap Bull Call Spreads / 80Δ LEAPS. High Crowd Ratio during outflows warns of forced selling. S8 ideas scoring ≥ 75 auto-log to Risk Ledger.",
          },
        ],
      },
      {
        title: "IBKR Borrow Fee Gate & Hard Quality Filters",
        plainEnglish:
          "Protects you from the #1 killer of retail traders: shorting crowded stocks that squeeze vertically.",
        items: [
          {
            name: "Automatic Short Squeeze Block (≥10% / ≥15% Fee)",
            meaning:
              "Checks live IBKR borrow rates from interactivebrokers.com/usa.txt before clearing any short setup.",
            action:
              "If a short is flagged SHORT_BLOCKED_HTB or CROWDED_SHORT_SQUEEZE_RISK, NEVER short shares — skip it or use strictly capped Put Debit Spreads.",
          },
        ],
      },
    ],
    scenarios: [
      {
        trigger: "An ETF flips to STEALTH_ACCUMULATION while its top Super-Node has IV Dispersion < +8 pts",
        whatItMeans:
          "Institutional money is quietly flowing in before option traders price up volatility on the underlying leader.",
        nextMove:
          "Open the leader in Stock Desk (/stock-xray) to confirm clean solvency; if solid, enter via 45–90 DTE Bull Call Spread or 80Δ LEAPS.",
      },
      {
        trigger: "An ETF hits CROWDED_EXHAUSTION with Spot-Vol correlation > 0",
        whatItMeans:
          "Everyone is already all-in and chasing calls; upside rewards shrink while sudden air-pocket pullbacks grow likely.",
        nextMove:
          "Do not add new shares here. Tighten trailing stops, take partial profits, or cap upside with vertical call spreads.",
      },
      {
        trigger: "10-Q Bottleneck Diff accelerates + Form 4 insiders buy Code P",
        whatItMeans:
          "Management is reporting tighter supply/pricing power in official filings and buying stock with their own personal cash.",
        nextMove:
          "Flag as a priority 6–12M long candidate; verify gross margin trajectory in Stock Desk Module 4.",
      },
      {
        trigger: "A high-conviction short candidate shows IBKR Borrow Fee ≥ 10%",
        whatItMeans:
          "Shares are hard to borrow and heavily crowded — a single positive headline can trigger a brutal short squeeze.",
        nextMove:
          "Walk away from shorting shares. Only consider small, defined-risk Put Debit Spreads if macro confirmation is overwhelming.",
      },
      {
        trigger: "Spin-off moves from WATCH to FLASHING_ALARM above Anchored VWAP",
        whatItMeans:
          "Forced index-deletion selling has exhausted itself and smart money / insiders are stepping in.",
        nextMove:
          "Scale into shares using the post-spin low as your hard invalidation stop (max 1% NAV risk).",
      },
    ],
    checklist: [
      "Check the top Macro Regime ribbon first — never fight a RED Circuit Breaker.",
      "Open the Capital Flows & Super-Nodes tab to see which ETF sleeves have real institutional tailwinds.",
      "Filter the active tab by Tier, Bucket (GROWTH / CYCLICAL / SAFETY), or Algorithm, and click Open Filtered in Finviz to inspect charts visually.",
      "Shortlist only 1–3 ideas and verify each one deeply inside Stock Desk (/stock-xray).",
      "Log your chosen trade with an exact stop price into Risk Ledger (/risk-ledger).",
    ],
    connections: [
      {
        pageName: "Macro Command (/)",
        liveHref: "/",
        targetSlug: "macro-command",
        reason: "Sets the macro throttle and shares Band 4 Rotation regime directly into S8 and Band 6.",
      },
      {
        pageName: "Vol & Payoff (/options-lab)",
        liveHref: "/options-lab",
        targetSlug: "options-lab",
        reason: "Confirms index GEX and VRP conditions before expressing any discovery idea with options.",
      },
      {
        pageName: "Stock Desk (/stock-xray)",
        liveHref: "/stock-xray",
        targetSlug: "stock-xray",
        reason: "Full 8-module forensic check on every single ticker discovered here before placing a trade.",
      },
      {
        pageName: "Risk Ledger (/risk-ledger)",
        liveHref: "/risk-ledger",
        targetSlug: "risk-ledger",
        reason: "Automatically records high-conviction S8 (score ≥ 75) signals to measure real T+5/T+20/T+60 performance.",
      },
    ],
  },

  "stock-xray": {
    slug: "stock-xray",
    shortTitle: "Stock Desk",
    title: "Stock Desk (/stock-xray): Your 8-Module Forensic X-Ray Before Buying or Shorting",
    liveHref: "/stock-xray",
    oneMinuteSummary:
      "Before putting hard-earned money into any single stock, run it through this 8-module medical scan. It pulls audited SEC 10-Q/10-K financials, insider trades, IBKR short borrow fees, institutional ETF ownership, news sentiment, peer valuations, and live options positioning into one continuous page — so you spot accounting red flags, crowding, or cheap options setups in under 3 minutes.",
    primaryDecision:
      "Decide GO / WAIT / HEDGE / AVOID on a specific ticker, pick shares vs. defined-risk options based on live IV dispersion and skew, and identify your exact stop and target corridor.",
    diagramCaption:
      "Modules 1–8 move cleanly from real-time institutional positioning and news (top row) through financial durability, macro sensitivity, live options structure, and final multi-horizon verdict (bottom row).",
    sections: [
      {
        title: "Header Cockpit & Modules 1–2 · Live Positioning, ETF Footprint & News",
        plainEnglish:
          "Shows who owns the stock, whether insiders are buying, how crowded it is across ETFs, and what headlines actually moved the price.",
        items: [
          {
            name: "Module 1 · 6 Live Conviction Pillars",
            meaning:
              "Combines 90D SEC Form 4 open-market insider buys/sells, 10-Q/10-K bottleneck keyword diffs, live IBKR Borrow Fee & float availability, EPS revisions breadth, Capital Cycle 3.0 discipline, and IBKR structuring advice.",
            action:
              "Best longs stack Form 4 buys + positive revisions + easy borrow. Best shorts avoid high borrow fees (≥10%).",
          },
          {
            name: "ETF Flow & Options Footprint Card (inside Module 1)",
            meaning:
              "Lists every tracked institutional ETF holding this ticker, its weight %, Eisman bucket (GROWTH/CYCLICAL/SAFETY), PFE 5D (% ADV), Crowd Ratio (% Float), and IV Dispersion vs. its primary sector ETF.",
            action:
              "High PFE + low IV Dispersion (< +8 pts) favors cheap call spreads/LEAPS; high Crowd Ratio warns of ETF-driven drawdowns.",
          },
          {
            name: "Module 2 · 2-Week Hot News Intelligence",
            meaning:
              "Maps real news headlines directly onto daily price bars to distinguish meaningful fundamental news from empty noise.",
            action:
              "Bullish news that fails to lift price is a warning sign of distribution; bad news shrugged off often signals bottoming.",
          },
        ],
      },
      {
        title: "Modules 3–4 · Traffic-Light Quality & 12-Quarter Forensic Walk",
        plainEnglish:
          "Checks if reported profits are backed by real cash in the bank — not accounting tricks or rising debt.",
        items: [
          {
            name: "Module 3 · Executive Cockpit Scorecard",
            meaning:
              "Green/Amber/Red dashboard summarizing moat, cash conversion, balance sheet strength, valuation, and fit with the active macro regime.",
            action:
              "Avoid sizing large into any stock showing multiple RED lights during Quad 3 or Quad 4.",
          },
          {
            name: "Module 4 · 12Q Walk, Sloan Accruals & Solvency Matrix",
            meaning:
              "Charts 12 quarters of revenue, gross margin, operating income, FCF, SBC dilution, Quick Ratio, Net Cash/Debt, and capped annualized ROIC from audited SEC XBRL/Alpha Vantage filings.",
            action:
              "Look for expanding gross margins, rising FCF, Net Cash (or manageable Net Debt/EBITDA), and Sloan Accruals ≤ +2%. Beware GAAP profits soaring while FCF lags.",
          },
        ],
      },
      {
        title: "Modules 5–6 · Hedgeye 3 Pods, Peers & Macro Scenarios",
        plainEnglish:
          "Benchmarks growth acceleration, margins, and capital returns against direct competitors and macro shocks.",
        items: [
          {
            name: "Module 5 · Hedgeye 3 Pods & Peer Scorecard",
            meaning:
              "Evaluates Revenue Acceleration (Pod 1), Margins/Operating Leverage (Pod 2), and Capital Allocation (Pod 3) beside industry peers (EV/EBITDA, P/E, FCF conv, ROE, Gross Margin).",
            action:
              "Prioritize leaders accelerating both Pod 1 and Pod 2 while trading at reasonable multiples vs. peers.",
          },
          {
            name: "Module 6 · Macro Transmission & Bull vs. Bear Matrix",
            meaning:
              "Stress-tests how sticky real yields, inflation, or slowdown scenarios hit earnings and valuation multiples.",
            action:
              "Use the Bear vulnerabilities list to pre-write what would make you exit the position.",
          },
        ],
      },
      {
        title: "Modules 7–8 · Live Options Surface & Forensic Dossier",
        plainEnglish:
          "Turns live single-stock option chains into concrete strikes, support/resistance, and a final plain-English investment memo.",
        items: [
          {
            name: "Module 7 · Live GEX, 25Δ Skew, Walls & Shock Simulator",
            meaning:
              "Pulls live strike-level Yahoo/Massive chains to compute real Dealer Net GEX, Gamma Flip, Put/Call OI Walls, 0DTE/front expiry activity, ATM IV, and liquidity-guarded 25Δ Put/Call Skew (withholding thin-chain noise).",
            action:
              "Use Put Wall / 15D Probable Range floor to anchor stops, Call Wall to scale profits, and the Shock Simulator to test ±5%/±10% moves.",
          },
          {
            name: "Module 8 · Multi-Horizon Dossier & SEC S-K Item 401(f)",
            meaning:
              "Switch between Option 1 (concise brief) and Option 2 (4-section deep-dive) covering moat, solvency, growth catalysts, Item 401(f) executive legal check, and multi-horizon structuring.",
            action:
              "Confirm a clean Item 401(f) audit before putting meaningful capital in 1–3Y compounders.",
          },
        ],
      },
    ],
    scenarios: [
      {
        trigger: "GAAP earnings jump, but FCF falls and Sloan Accruals exceed +5%",
        whatItMeans:
          "Paper profits are running ahead of real cash collection (often receivables build-up, inventory stuffing, or heavy stock-based compensation).",
        nextMove:
          "Treat as an earnings-quality yellow/red flag. Avoid chasing rallies and consider trimming existing longs before the next earnings report.",
      },
      {
        trigger: "Positive PFE 5D with IV Dispersion < +8 pts (vs. > +25 pts)",
        whatItMeans:
          "Below +8 pts = single-stock options are cheap relative to its sector ETF. Above +25 pts = options are expensive (often near earnings or hype).",
        nextMove:
          "< +8 pts: favor Bull Call Spreads / 80Δ LEAPS. > +25 pts: buy plain shares instead, or sell defined-risk put spreads if CB is GREEN.",
      },
      {
        trigger: "Solvency Matrix shows Net Debt / Leveraged in Quad 3 (rising real yields)",
        whatItMeans:
          "Refinancing debt becomes costlier, squeezing future cash flows and equity multiples.",
        nextMove:
          "Check EBIT interest coverage and debt maturities. Keep size smaller than Net Cash peers during higher-for-longer rate regimes.",
      },
      {
        trigger: "Form 4 Code-P cluster buys align with accelerating 10-Q bottleneck language",
        whatItMeans:
          "Insiders are risking personal money right as industry pricing power tightens.",
        nextMove:
          "High-conviction accumulation setup — buy on pullbacks toward the Put Wall or 15D Probable Range lower band.",
      },
      {
        trigger: "Spot breaks below Put Wall & 15D Probable Range Floor on rising volume",
        whatItMeans:
          "Dealer put support failed and negative gamma acceleration may kick in.",
        nextMove:
          "Respect your stop-loss immediately — never double down blindly below failed structural support.",
      },
    ],
    checklist: [
      "Enter any ticker (leading $ optional) and wait for the live badge + header metrics (Price, Mkt Cap, Beta, Short Float, Insider %).",
      "Scan Module 1 (Insiders, Borrow Fee, ETF Footprint) and Module 2 (recent catalysts vs. price reaction).",
      "Verify Module 4: positive/growing revenue, healthy margins, positive FCF, and realistic Net Cash/Debt + ROIC.",
      "Compare Module 5 valuation against direct peers, then check Module 7 for Put/Call Walls and live 25Δ Skew.",
      "Click '+ Log to Risk Ledger' inside Module 1 once your stop and structure are confirmed.",
    ],
    connections: [
      {
        pageName: "Macro Command (/)",
        liveHref: "/",
        targetSlug: "macro-command",
        reason: "Supplies the live Macro Regime & Circuit Breaker status displayed in the header and Module 3/6/7.",
      },
      {
        pageName: "Vol & Payoff (/options-lab)",
        liveHref: "/options-lab",
        targetSlug: "options-lab",
        reason: "Provides index-level SPY GEX and ^COR1M context (beta multiplies index short-gamma selloffs).",
      },
      {
        pageName: "Opportunities (/trade-ideas-2)",
        liveHref: "/trade-ideas-2",
        targetSlug: "trade-ideas",
        reason: "Source of curated high-PFE, bottleneck, spin-off, and revision tickers to vet here.",
      },
      {
        pageName: "Risk Ledger (/risk-ledger)",
        liveHref: "/risk-ledger",
        targetSlug: "risk-ledger",
        reason: "One-click '+ Log to Risk Ledger' saves your entry, stop, and 1% NAV risk budget for outcome tracking.",
      },
    ],
  },

  "risk-ledger": {
    slug: "risk-ledger",
    shortTitle: "Risk Ledger",
    title: "Risk Ledger (/risk-ledger): Position Sizing, Survival Caps & Real Track Record",
    liveHref: "/risk-ledger",
    oneMinuteSummary:
      "Great ideas still blow up accounts without sizing rules. This page is your discipline desk: type in your real account size (NAV), and it automatically calculates how much goes in safe T-Bills vs. core investing, caps every single trade at 1.0% max loss, watches sector concentration and IBKR margin limits, and tracks your real T+5, T+20, and T+60 win rate — zero fake backtests.",
    primaryDecision:
      "Calculate exact share/contract sizes so no single mistake hurts your account by more than 1%, prevent hidden cluster overload, and prove empirically which strategies actually make you money.",
    diagramCaption:
      "Start with your real NAV on the left. Clock A automatically sets the KISS-Lite vs. SGOV T-Bill Barbell, 3 hard risk caps guard every trade, and the append-only Signal Ledger measures real realized outcomes over 5, 20, and 60 days.",
    sections: [
      {
        title: "NAV Scaling & Clock A T-Bill Collateral Barbell",
        plainEnglish:
          "Translates macro percentages into exact dollars for YOUR account while paying you Treasury interest on idle margin collateral.",
        items: [
          {
            name: "Sizing NAV ($) Input + Scale",
            meaning:
              "Sets your total account value (e.g., $100,000) so every barbell dollar target and 1% risk budget updates live.",
            action:
              "Re-enter your updated account equity once a month so risk scales smoothly as your account grows or draws down.",
          },
          {
            name: "Barbell Split (VT/GLDM Core vs. SGOV/USFR T-Bills)",
            meaning:
              "GREEN: 55% Core / 45% T-Bills. AMBER: 35% Core / 65% T-Bills. RED: 10% Core / 90% T-Bills. Strictly 0% crypto.",
            action:
              "Keep margin-backing cash inside SGOV/USFR T-Bills so it earns steady yield while remaining ready for opportunistic dips.",
          },
        ],
      },
      {
        title: "Three Hard Survival Caps",
        plainEnglish:
          "Simple guardrails that keep you alive through surprise crashes, gap-downs, and losing streaks.",
        items: [
          {
            name: "1.0% NAV Per-Trade Stop-Loss Cap",
            meaning:
              "Even if a stock hits your stop immediately, you lose at most 1% of your total account. Formula: Shares = (NAV × 0.01) ÷ |Entry Price − Stop Price|.",
            action:
              "On a $100,000 account, max loss per idea is $1,000. Wide stops = fewer shares; tight stops = more shares (still $1,000 risk).",
          },
          {
            name: "25% Correlated Cluster Cap",
            meaning:
              "Groups similar bets together (US Equities, Precious Metals, Energy, Duration/Rates, FX) because owning NVDA + QQQ + XLK + SMH is really ONE big tech bet.",
            action:
              "Never let any single correlated cluster exceed 25% of NAV risk budget — diversify across uncorrelated themes instead.",
          },
          {
            name: "35% IBKR Initial Margin Guardrail",
            meaning:
              "Warns if total estimated margin usage across open options/futures exceeds 35% of your SGOV/USFR T-Bill collateral.",
            action:
              "If margin crosses 35%, close your weakest position or move more funds into T-Bills so you never face a forced margin call.",
          },
        ],
      },
      {
        title: "Append-Only Signal Outcome Ledger & Empirical Expectancy",
        plainEnglish:
          "Your honest scorecard. Once logged, signals are locked and automatically graded after 5, 20, and 60 trading days.",
        items: [
          {
            name: "Quick Signal Entry & Settle Open Outcomes",
            meaning:
              "Manually log any trade (or receive auto-logged S8 ideas scoring ≥ 75). Clicking Settle fetches real forward closing prices and fills T+5, T+20, and T+60 returns permanently.",
            action:
              "Log setups BEFORE entering so hindsight bias cannot rewrite your record.",
          },
          {
            name: "Win Rate, Payoff Ratio, Expectancy & 300-Trade Calibration",
            meaning:
              "Expectancy = (Win Rate × Avg Win %) − (Loss Rate × Avg Loss %). Shows which engine sources and macro regimes actually deliver positive edge. Marks progress toward 300 settled real trades.",
            action:
              "Cut or shrink strategies showing persistently negative expectancy; concentrate size on engines and regimes where your real payoff ratio exceeds 1.5–2.0x.",
          },
        ],
      },
    ],
    scenarios: [
      {
        trigger: "Clock A Circuit Breaker shifts GREEN → AMBER → RED",
        whatItMeans:
          "Market plumbing stress is escalating — your optimal defensive cash cushion automatically expands from 45% → 65% → 90%.",
        nextMove:
          "Rebalance excess Core holdings into SGOV/USFR, cancel pending aggressive limit orders, and cut open tactical sizes.",
      },
      {
        trigger: "Adding a 4th US Tech stock pushes the US Equities cluster past 25%",
        whatItMeans:
          "Your portfolio looks diversified by ticker count, but behaves like one concentrated bet during a tech pullback.",
        nextMove:
          "Replace the weakest tech holding instead of stacking a 4th, or allocate the next trade to an uncorrelated cluster (Metals, Energy, Duration, or FX).",
      },
      {
        trigger: "Estimated Initial Margin exceeds 35% of T-Bill Collateral",
        whatItMeans:
          "A volatility spike can rapidly expand IBKR margin requirements and trigger forced liquidation near market lows.",
        nextMove:
          "Trim futures/short options immediately until margin falls safely below 25–30% of T-Bill collateral.",
      },
      {
        trigger: "After 40+ settled trades, one engine shows negative Expectancy",
        whatItMeans:
          "That specific strategy either clashes with the current macro regime or has poor stop/target placement.",
        nextMove:
          "Pause allocating to that engine until you diagnose whether losses came from wrong regime timing or oversized stops.",
      },
    ],
    checklist: [
      "Enter your real IBKR account NAV and click Scale.",
      "Verify your actual account Core vs. SGOV/USFR T-Bill balance matches the recommended Barbell split.",
      "Before placing ANY order, calculate share/contract count with the 1.0% NAV stop-loss rule.",
      "Confirm no correlated cluster exceeds 25% and IBKR margin remains ≤ 35% of T-Bills.",
      "Log the trade before execution and click Settle weekly to grow your real T+5/T+20/T+60 performance dataset.",
    ],
    connections: [
      {
        pageName: "Macro Command (/)",
        liveHref: "/",
        targetSlug: "macro-command",
        reason: "Drives the exact Clock A Circuit Breaker color controlling your Barbell percentages.",
      },
      {
        pageName: "Vol & Payoff (/options-lab)",
        liveHref: "/options-lab",
        targetSlug: "options-lab",
        reason: "Supplies defined-risk spread structures so your max loss fits cleanly inside 1.0% NAV.",
      },
      {
        pageName: "Opportunities (/trade-ideas-2)",
        liveHref: "/trade-ideas-2",
        targetSlug: "trade-ideas",
        reason: "Feeds high-conviction setups (including auto-logged S8 Capital Flows PFE ideas) straight into the ledger.",
      },
      {
        pageName: "Stock Desk (/stock-xray)",
        liveHref: "/stock-xray",
        targetSlug: "stock-xray",
        reason: "Provides one-click '+ Log to Risk Ledger' with live price and VAMS stop pre-filled.",
      },
    ],
  },
};
