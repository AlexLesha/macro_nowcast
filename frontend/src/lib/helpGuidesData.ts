import type { HelpSlug } from "@/components/ExplainPageLink";

export interface GuideItem {
  name: string;
  formula: string;
  meaning: string;
  thresholds: string;
  whenRising?: string;
  whenFalling?: string;
  action: string;
}

export interface GuideSection {
  title: string;
  plainEnglish: string;
  items: GuideItem[];
  howGroupWorksTogether: string;
  wholeCardOutcome: string;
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
  { slug: "capital-flows", shortTitle: "Capital Flows", liveHref: "/capital-flows" },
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
      "Think of this page as the weather radar and seatbelt light before you step outside. It blends two clocks: Clock A checks if the financial plumbing is breaking TODAY (short-term survival), and Clock B tracks where the economy and institutional money flows are heading over the next 6 to 12 months. Together they tell you how much cash vs. investments to hold right now and which asset classes deserve your next dollar.",
    primaryDecision:
      "Decide your portfolio split between safe T-Bills (SGOV/USFR) and core investments (VT/GLDM, 0% crypto), know whether selling options is allowed today, and pick which 1–2 asset classes or countries to favor over the next 3–12 months.",
    diagramCaption:
      "Read left to right: Clock A immediately sets your survival posture (IBKR Barbell), while Clock B plus the 4-State Rotation Strip steer where capital flows across Bands 2–5, producing the Top 5 ranked trade ideas in Band 6.",
    sections: [
      {
        title: "Band 0 · Plain-English Market Briefing & View Modes",
        plainEnglish:
          "Start your morning here — an 8-line, jargon-free 60-second summary translating all six technical bands below into plain English before you inspect any charts or tables.",
        items: [
          {
            name: "Posture Accent Bar, Engine Agreement & View Mode Toggle",
            formula: "5-Pillar Check = Macro/KISS-Lite + Funding Plumbing + Vol Gate + Capital Flows + CTA/Breadth",
            meaning:
              "Color-codes the entire market posture at a glance (Emerald = favorable risk-on, Cyan = selective rotation, Amber = defensive caution, Rose = high-stress alert) and shows how many of the 5 core engines agree.",
            thresholds:
              "Briefing + Key Cards (default, saved in localStorage) collapses heavy tables in Bands 3–6 into 1-line previews while keeping Band 0, Bands 1–2, and the bottom Actionable Verdict always visible. Click Expand All Details to open all tables at once.",
            action:
              "Read the left column (Current Market Conditions) first, then follow the right column (Action Plan & Top Ideas by Horizon) to verify sizing and next steps.",
          },
        ],
        howGroupWorksTogether:
          "Generated deterministically in under 10ms directly from the live DB-hydrated data inside Bands 1–6 — zero LLM latency and zero mock values.",
        wholeCardOutcome:
          "Tells any investor in 60 seconds whether to stay invested, rotate selectively, hold extra Treasury bills, or pause option selling before diving into technical detail.",
      },
      {
        title: "Band 1A · Clock A Early Risk-Off Circuit Breaker (4 Live Plumbing Alarms)",
        plainEnglish:
          "Clock A checks the pipes underneath the stock market. Stocks often look calm right up until bank cash, junk bonds, or short-term options suddenly snap. These four formulas act as early smoke detectors.",
        items: [
          {
            name: "SOFR − IORB Spread (Overnight Repo Cash Stress)",
            formula: "(SOFR − IORB) × 100  [in basis points, bps]  —  SOFR = Secured Overnight Financing Rate (Wall Street's overnight cost to borrow cash backed by US Treasuries); IORB = Interest on Reserve Balances (the interest rate the Fed pays banks on idle cash).",
            meaning:
              "Measures whether banks and dealers have plenty of overnight cash to lend to Wall Street, or whether cash is getting scarce and expensive. When cash is plentiful, SOFR sits slightly below or near IORB because banks happily earn IORB. When dealers scramble for cash to fund Treasury or stock positions, SOFR jumps above IORB.",
            thresholds:
              "< +5 bps = Calm / abundant overnight liquidity | +5 to +10 bps = Watch (quarter-end tax or settlement friction) | > +10 bps = REPO_STRESS (Circuit Breaker Trigger #1).",
            whenRising:
              "Cash is tightening inside the plumbing. Leveraged hedge funds and bond dealers face higher overnight funding bills, forcing them to shrink positions or dump Treasuries and stocks for cash — tightening financial conditions rapidly.",
            whenFalling:
              "Overnight funding stress is cooling back down. Cash is flowing freely between banks and dealers again, removing forced liquidation pressure and letting risk assets stabilize.",
            action:
              "Do not panic over a single quiet month-end bump alone, but if SOFR − IORB holds above +10 bps alongside rising credit spreads or VIX9D/VIX, expect sudden air-pockets and cut leveraged exposure immediately.",
          },
          {
            name: "WRESBAL / GDP (Bank Reserves Cushion vs. US Economy)",
            formula: "(Fed Bank Reserve Balances [WRESBAL] ÷ Nominal US GDP) × 100  [in %]",
            meaning:
              "Shows how much 'engine oil' (bank reserves parked at the Federal Reserve) is left inside the banking system compared to the size of the entire US economy. It tracks how close banks are to the Fed's LCLoR ('Lowest Comfortable Level of Reserves') — the point where banks stop lending excess cash freely.",
            thresholds:
              "> 11.0% = Abundant reserves (safe cushion) | 9.5% – 11.0% = Approaching LCLoR (fragile zone; watch Treasury tax days and QT closely) | < 9.5% = LCLoR Liquidity Stress (Circuit Breaker Trigger #2).",
            whenRising:
              "Liquidity cushion is growing (usually because the Fed pauses QT/adds reserves, the Treasury spends down its TGA cash account, or money leaves the Reverse Repo facility). Easier financial conditions support stocks, gold, and credit.",
            whenFalling:
              "Reserve cushion is shrinking (usually from Quantitative Tightening [QT] or Treasury tax-day drains filling the TGA). Once below 9.5%, the market becomes much more fragile to sudden repo spikes and selloffs.",
            action:
              "When WRESBAL/GDP drops into 9.5%–11.0% or below 9.5%, keep a higher T-Bill buffer and watch SOFR − IORB closely — tight reserves are the tinder that lets small shocks turn into funding accidents.",
          },
          {
            name: "HY OAS 20D Δ & Level (Junk Bond Credit Spread Shock)",
            formula: "HY OAS 20D Δ = (Today's ICE BofA High-Yield OAS − HY OAS 20 trading days ago) × 100  [bps]  —  OAS (Option-Adjusted Spread) = the extra annual interest weaker companies must pay above safe US Treasuries.",
            meaning:
              "Bond investors are paid to worry about bankruptcy first. This tracks how fast the cost of borrowing for risky ('high-yield / junk') companies is jumping over a single month. Credit spreads almost always widen before major stock corrections get obvious.",
            thresholds:
              "≤ +25 bps in 20 days = Contained / calm credit | +25 to +50 bps = Widening Watch | > +50 bps in 20 days OR absolute HY OAS level > 450 bps = CREDIT_STRESS (Circuit Breaker Trigger #3).",
            whenRising:
              "Credit conditions are tightening sharply. Lenders demand higher pay to lend to risky firms, refinancing slows, default fears climb, and equity investors usually follow by de-risking.",
            whenFalling:
              "Credit risk appetite is improving. Companies can borrow and refinance cheaply, financial conditions loosen, and pullbacks in equities are much more likely to be bought.",
            action:
              "Never treat a stock dip as an easy bargain while HY OAS 20D Δ is ripping above +50 bps or the spread level tops 450 bps. Wait for credit spreads to stop widening before adding beta.",
          },
          {
            name: "VIX9D / VIX Ratio (Immediate Panic vs. Normal 30-Day Fear)",
            formula: "CBOE 9-Day Implied Volatility (VIX9D) ÷ CBOE 30-Day Implied Volatility (VIX)",
            meaning:
              "Compares how scared options traders are about the NEXT 9 DAYS versus the NEXT 30 DAYS. In healthy markets, the next month feels slightly more uncertain than next week, so the ratio sits below 1.0 (contango). When right-now panic explodes above next month (> 1.0, backwardation), someone is urgently buying crash insurance TODAY.",
            thresholds:
              "< 0.94 = Calm contango (or post-flush cooling after a panic) | 0.94 – 1.05 = Normal to cautious | > 1.05x = BACKWARDATION stress (Circuit Breaker Trigger #4).",
            whenRising:
              "Acute short-term fear is surging. Institutions pay huge premiums for immediate downside puts, dealers hedge aggressively, and stocks across sectors start falling together (correlation spikes toward 1).",
            whenFalling:
              "Immediate panic is draining out faster than longer-term volatility. Falling back below 0.94 after a VIX spike (≥ 24) is one of the cleanest signs that peak forced selling has passed and a snapback rally is opening.",
            action:
              "Above 1.05x: stop selling short-vol options and respect tighter stops. Dropping back under 0.94 after a washout: start planning staged re-entry into high-conviction leaders.",
          },
        ],
        howGroupWorksTogether:
          "These four indicators trace the exact chain reaction of a liquidity accident from start to finish: (1) QT or Treasury drains pull WRESBAL/GDP down toward < 9.5% → (2) banks hoard cash and overnight repo tightens, pushing SOFR − IORB above +10 bps → (3) leveraged funds unwind risk, making junk-bond lenders panic so HY OAS 20D Δ jumps > +50 bps → (4) equity desks rush to buy emergency protection, driving VIX9D/VIX above 1.05x. Any single alarm can occasionally be temporary noise (like a tax date or minor headline); two or more firing together confirm systemic plumbing stress.",
        wholeCardOutcome:
          "This card counts how many of the 4 alarms are firing and outputs your single master safety light — which immediately locks in your IBKR Barbell split (KISS-Lite Core = VT global stocks + GLDM gold, 0% crypto; T-Bills = SGOV/USFR): 0 triggers = GREEN (PLUMBING_CLEAR) → 55% Core / 45% T-Bills; 1 trigger = AMBER (TIGHTEN_STOPS) → 35% Core / 65% T-Bills; ≥ 2 triggers = RED (HALT_SHORT_VOL_AND_CUT_BETA) → 10% Core / 90% T-Bills, automatically banning all short-volatility credit spreads and overriding slower economic optimism. In addition, the Proactive Stress Override steps GREEN down to AMBER whenever Capital Flows flash DANGEROUS_DIVERGENCE, CASSI hits ≥ 70, or DCFI ≥ 75 aligns with Credit-Vol Dislocation ≥ +1.25σ.",
      },
      {
        title: "Band 1 · 5 Zero-API Synthetic Leading Risk & Regime Gauges",
        plainEnglish:
          "Five fast, database-only forward gauges that catch tightening credit, equity-vs-credit disagreements, dealer air-pockets, bank-reserve scarcity, and systemic contagion weeks BEFORE lagging official prints move.",
        items: [
          {
            name: "SYNTH_FCI_G (Financial Conditions Impulse on Growth)",
            formula: "Weighted 63D impulses of Real 10Y (DFII10), HY/IG OAS, ln(UUP), −ln(SPY), and 13W Net Liquidity + Bank Credit acceleration — expressed as an approximate 1Y GDP impulse in bps, cross-checked against Chicago Fed NFCI.",
            meaning:
              "Translates live market prices into whether financial conditions are acting like a tailwind or a brake pedal on the real economy 2–4 quarters ahead.",
            thresholds:
              "≥ 60 = EXPANSIONARY_TAILWIND | 40–60 = NEUTRAL | ≤ 40 = RESTRICTIVE_DRAG.",
            whenRising:
              "Easier real yields, tighter spreads, or a softer dollar lift forward GDP/EPS expectations.",
            whenFalling:
              "Tighter financial conditions compress valuation multiples and slow corporate hiring/capex 2–4Q later.",
            action:
              "Pair with Clock B Credit Impulse to distinguish durable Q1/Q2 expansions from bear-market rallies.",
          },
          {
            name: "CREDIT_VOL_DISLOC (Credit-vs-Equity-Vol Dislocation Z-Spread)",
            formula: "0.40·Z(ln(HY OAS / VIX)) + 0.35·Z(20D OLS residual of ΔHY OAS on ΔVIX & ΔMOVE) + 0.25·[Z(CCC−HY) − Z(VIX/VIX3M)].",
            meaning:
              "Checks whether junk-bond lenders and equity options traders agree on risk. When credit spreads widen quietly while VIX stays asleep, bond desks are usually right.",
            thresholds:
              "Z ≥ +1.25σ = CREDIT_WARNING_VOL_COMPLACENT | −1.25σ to +1.25σ = ALIGNED | Z ≤ −1.25σ = VOL_PANIC_CREDIT_CALM.",
            whenRising:
              "Credit is pricing MORE danger than equity volatility — equity downside hedges become comparatively cheap.",
            whenFalling:
              "Equity volatility is panicking while credit remains calm — classic tactical dip-buy / vol-crush window once VIX9D/VIX rolls over.",
            action:
              "≥ +1.25σ: buy defined-risk hedges or trim high-beta. ≤ −1.25σ: prepare staged re-entry instead of panic-selling.",
          },
          {
            name: "DCFI (Dealer Convexity Fragility Index)",
            formula: "0.30·S_GEX_neg + 0.20·S_GammaDist + 0.15·S_FlowRebal + 0.15·S_VIX9D/VIX + 0.10·S_Blackout + 0.10·S_VX_COT  [0–100, strictly isolated from Options Replay].",
            meaning:
              "Scores how easily a small headline can turn into a 1–15 day air-pocket selloff when dealers are short gamma, corporate buybacks are locked out, and VIX futures specs are crowded short vol.",
            thresholds:
              "≥ 75 = AIR_POCKET_FRAGILE | 55–74 = ELEVATED_FRAGILITY | < 55 = PINNED_STABLE.",
            whenRising:
              "Mechanical shock absorbers are disappearing — dips accelerate faster than normal.",
            whenFalling:
              "Positive dealer gamma and open buybacks suppress volatility and pull price back toward sticky strike magnets.",
            action:
              "Above 75 alongside Credit-Vol Z ≥ +1.25σ automatically triggers the Proactive Stress Override (AMBER barbell).",
          },
          {
            name: "RESERVE_LCLOR (Nowcast-Adjusted Reserve Scarcity & Runway)",
            formula: "(WRESBAL ÷ Nowcasted Nominal GDP) − 9.5% LCLoR Floor + 13W Drain Runway Weeks.",
            meaning:
              "Projects BEA's lagged quarterly GDP forward using live real-GDP + CPI nowcasts so reserve scarcity is measured against TODAY's economy, not 5 months ago.",
            thresholds:
              "≤ +0.75pp OR runway ≤ 16w = SCARCITY_ALERT | ≤ +1.50pp = WATCH | > +1.50pp = AMPLE.",
            whenRising:
              "Ample liquidity cushion keeps overnight repo calm and Treasury auctions orderly.",
            whenFalling:
              "Approaching or dipping below 9.5% raises the risk of sudden SOFR−IORB spikes and forced Fed balance-sheet pivots.",
            action:
              "On SCARCITY_ALERT, watch SOFR−IORB daily and keep excess collateral in SGOV/USFR T-Bills.",
          },
          {
            name: "CASSI (Cross-Asset Stress Synchronization Index)",
            formula: "0.35·63D PCA Absorption Ratio Z (8 assets) + 0.35·8-Channel Stress Breadth % + 0.15·Diebold-Yilmaz Connectedness + 0.15·Z(Δ10D COR1M).",
            meaning:
              "Separates systemic contagion (everything falling together) from harmless single-sector noise.",
            thresholds:
              "≥ 70 = SYSTEMIC_CONTAGION | 36–69 = MIXED_TRANSITION | ≤ 35 = IDIOSYNCRATIC_NOISE_DIP_BUY.",
            whenRising:
              "Diversification shrinks as assets lock into one panic trade — hedge broad beta immediately.",
            whenFalling:
              "Stress stays isolated in one corner while cross-asset breadth holds up — favor selective stock-picking and buying dips.",
            action:
              "≥ 70 automatically activates the Proactive Stress Override and halts short-vol strategies.",
          },
        ],
        howGroupWorksTogether:
          "SYNTH_FCI_G tracks the 2–4Q structural tide, RESERVE_LCLOR watches the Fed plumbing floor, CREDIT_VOL_DISLOC catches smart-money bond warnings 2–8W early, DCFI spots 1–15D dealer air-pockets, and CASSI verifies whether a selloff is systemic contagion or buyable noise.",
        wholeCardOutcome:
          "Feeds directly into GlobalMacroStateManager's macro throttle cap (≤ 50% on stress) and the Risk Ledger's Proactive Stress Override so you de-risk before lagging macro data turns red.",
      },
      {
        title: "Band 1B · Clock B 6–12M Trajectory, Credit Impulse & Macro Quads",
        plainEnglish:
          "Once Clock A confirms the plumbing is safe (or tells you to stay defensive), Clock B looks 6 to 12 months down the road. It tracks the acceleration of new credit, global leading indicators, and the growth/inflation 'season.'",
        items: [
          {
            name: "13W US Bank Credit Impulse & Global Credit Impulse (US/China/EU)",
            formula: "13W US Credit Impulse = (Current YoY% Bank Credit Growth) − (YoY% Bank Credit Growth 13 weeks ago)  [the 2nd derivative: acceleration of lending]. Global bias blends US with BIS China & Eurozone credit impulse.",
            meaning:
              "Markets care less about whether total debt is big or small, and far more about whether NEW borrowing is speeding up or slowing down. New credit funds factories, hiring, home purchases, and stock buybacks roughly 6 to 9 months later.",
            thresholds:
              "> +0.5% = EXPANDING credit cycle | −0.5% to +0.5% = NEUTRAL / mixed | < −0.5% = CONTRACTING credit cycle.",
            whenRising:
              "Banks and borrowers are accelerating new credit creation. Forward economic growth, corporate revenues, cyclicals, commodities, and global equities gain a multi-quarter tailwind.",
            whenFalling:
              "New credit growth is stalling or shrinking even if today's headlines still look fine. Expect tighter corporate cash flows, softer earnings growth, and stronger relative demand for Treasuries and defensive assets 2–3 quarters out.",
            action:
              "Favor stocks, industrials, and commodities when Credit Impulse is > +0.5% and rising. Shift weight toward T-Bills, Sovereign Duration (IEF/TLT), and Gold when it slips below −0.5%.",
          },
          {
            name: "OECD G10 CLI Diffusion & Leading Alpha Pulse",
            formula: "OECD CLI Diffusion (%) = (Number of G10 economies with rising 6-month-ahead OECD Composite Leading Indicators ÷ 10) × 100. Leading Alpha Pulse blends forward-looking z-scores (ISM New Orders, Permits, Inverted Claims, Copper/Gold, Curve).",
            meaning:
              "Instead of staring in the rear-view mirror at last quarter's GDP or unemployment, this checks whether the MAJOR developed economies are turning up or down together 6 months ahead of time.",
            thresholds:
              "≥ 60% rising = Broad Global Expansion | 40% – 60% = Mixed / Rotating cycle | ≤ 40% rising = Synchronized Global Slowdown.",
            whenRising:
              "More countries are seeing forward orders and confidence improve at the same time — broadening equity rallies beyond a handful of mega-cap US tech names.",
            whenFalling:
              "Economic momentum is narrowing globally, leaving fewer countries able to grow earnings cleanly. Multi-national cyclicals and commodities usually lose momentum first.",
            action:
              "Rising diffusion above 60% supports global diversification (VT, international ETFs, cyclicals). Below 40%, concentrate in high-quality defensives, T-Bills, and selective macro hedges.",
          },
          {
            name: "Hedgeye Quads & 42 Macro GRID (Growth RoC × Inflation RoC)",
            formula: "Rate of Change (RoC) = acceleration/deceleration (2nd derivative) of Real GDP Growth and CPI/PCE Inflation. Combines into 4 regimes: Quad 1 (Growth ↑, Inflation ↓) | Quad 2 (Growth ↑, Inflation ↑) | Quad 3 (Growth ↓, Inflation ↑) | Quad 4 (Growth ↓, Inflation ↓).",
            meaning:
              "Divides the macro world into four weather seasons based on whether growth and inflation are speeding up or cooling off relative to recent quarters. Different assets win in each season.",
            thresholds:
              "Quad 1 Goldilocks: G↑ I↓ | Quad 2 Reflation: G↑ I↑ | Quad 3 Stagflation: G↓ I↑ | Quad 4 Deflation: G↓ I↓.",
            whenRising:
              "When Growth RoC accelerates (Quad 1 or 2), cyclical profits and risk appetite expand. When Inflation RoC accelerates (Quad 2 or 3), real assets, energy, and short-duration cash beat long-term fixed-rate bonds.",
            whenFalling:
              "When Growth RoC decelerates (Quad 3 or 4), speculative equities and junk credit suffer. When Inflation RoC decelerates (Quad 1 or 4), interest rates ease and bonds/growth multiples get valuation relief.",
            action:
              "Quad 1: Tech, Growth, quality stocks. Quad 2: Energy, commodities, industrials, small caps. Quad 3: Energy, Gold, T-Bills (avoid long bonds). Quad 4: T-Bills, long Treasuries (IEF/TLT), defensive staples.",
          },
        ],
        howGroupWorksTogether:
          "Credit Impulse moves first — accelerating or slowing lending shows up in OECD CLI Diffusion and the Leading Alpha Pulse roughly 1 to 2 quarters later. Those leading signals feed directly into Growth RoC and Inflation RoC, placing the economy into one of the 4 Hedgeye/42 Macro GRID Quads. Notice the hierarchy: Clock B tells you WHERE to drive over the next 6–12 months, while Clock A decides HOW FAST you are allowed to drive today.",
        wholeCardOutcome:
          "Outputs your 6–12M Strategic Regime (EXPANSION vs. NEUTRAL vs. CONTRACTION + active Quad 1–4) and Global Cycle Bias. This directly sets the tilt of your Band 3 3M–12M Swing bucket, Band 4 Macro Waterfall, and Band 5 Country rankings — unless Clock A flashes RED, which temporarily pauses risk-on tilts until plumbing heals.",
      },
      {
        title: "Band 2 · Options & Vol Gate, Permitted Posture & Next 10-Day Catalysts",
        plainEnglish:
          "Checks whether index and bond volatility are cheap, fair, or in acute backwardation — then turns those checks plus the early-warning Tail Lead into today's exact options execution permission and a 10-day event-risk calendar.",
        items: [
          {
            name: "VRP Z (252D) & 30D VRP Spread",
            formula: "VRP = VIX − 21-Day Realized Volatility  |  VRP Z = (VRP − 252D Mean VRP) ÷ 252D StdDev of VRP",
            meaning:
              "Variance Risk Premium (VRP) is the gap between 'expected fear' priced into options (VIX) and 'actual recent movement' of the S&P 500 (21D Realized Vol). The Z-Score tells you whether that insurance markup is unusually fat or unusually thin compared to the past year.",
            thresholds:
              "≥ +1.5σ (with CB GREEN & contango) = Rich / harvestable edge (defined-risk credit spreads favored) | +0.5σ to +1.5σ = Normal premium | ≤ −1.0σ to −1.5σ = Cheap options (buy convexity / debit spreads instead of selling).",
            whenRising:
              "Option sellers are getting paid more cushion above actual market moves. Provided Clock A is GREEN and VIX9D/VIX ≤ 1.0, defined-risk credit spreads carry a statistical tailwind.",
            whenFalling:
              "Option premiums are shrinking relative to actual market swings — selling options pays poorly for the risk taken, and buying protective or directional debit spreads becomes more attractive.",
            action:
              "Only harvest short-vol credit spreads when VRP Z is rich (≥ +1.5σ), VIX9D/VIX ≤ 1.0, and Clock A Circuit Breaker is GREEN. Below −1.0σ, favor debit structures or hedges.",
          },
          {
            name: "VIX9D / VIX Ratio & Term Structure State",
            formula: "CBOE 9-Day Implied Volatility (VIX9D) ÷ CBOE 30-Day Implied Volatility (VIX)",
            meaning:
              "Compares immediate 9-day options fear against standard 30-day fear. In healthy markets, the next 30 days carry slightly more uncertainty than the next 9 days (ratio ≤ 1.00x, CONTANGO). When right-now panic surges above next month (> 1.00x, BACKWARDATION), desks are urgently buying crash insurance today.",
            thresholds:
              "≤ 1.00x = CONTANGO (calm / sellable premium) | < 0.94x after a VIX ≥ 24 spike = post-flush cooling | > 1.00x = BACKWARDATION (acute short-term panic) | > 1.05x = Clock A Circuit Breaker stress trigger.",
            whenRising:
              "Near-term event or crash demand is accelerating faster than 30-day fear. Correlations tighten toward 1 and short-dated option selling faces elevated gap risk.",
            whenFalling:
              "Immediate panic is draining faster than 30-day volatility. Dropping back under 0.94x after a sharp VIX spike signals forced selling is exhausting and snapback odds are improving.",
            action:
              "Avoid short-vol selling in BACKWARDATION (> 1.00x). Use a drop back under 0.94x after a VIX ≥ 24 washout as a green light to stage rebound exposure.",
          },
          {
            name: "^MOVE Bond Vol & 1Y Percentile",
            formula: "ICE BofA 1-Month US Treasury Implied Volatility (^MOVE) + 252-Trading-Day Percentile Rank",
            meaning:
              "The bond market's 'VIX.' Because US Treasuries sit underneath global collateral and discount rates, sharp jumps in Treasury volatility typically lead equity volatility and compress stock multiples before equity traders react.",
            thresholds:
              "< 90 = Calm Treasury tape | 90 – 105 = Normal watch zone | > 105 (or > 75th–80th 1Y percentile) = Elevated rate-stress warning (tighten equity risk & avoid aggressive short vol).",
            whenRising:
              "Rates uncertainty is climbing — Treasury dealers widen spreads, repo collateral haircuts can tighten, and long-duration stocks/bonds face sudden valuation repricing.",
            whenFalling:
              "Rate volatility is calming down, easing pressure on bond collateral and giving equity multiples and carry strategies room to stabilize.",
            action:
              "When ^MOVE pushes above 105 (or top quartile 1Y percentile), cut equity beta and keep options defined-risk even if equity VIX still looks sleepy.",
          },
          {
            name: "20D Spot-Vol Correlation & 25Δ Put/Call Skew",
            formula: "20D Rolling Corr(ΔSPY, ΔVIX)  |  25Δ Skew = 30D 25-Delta Put IV − 30D 25-Delta Call IV",
            meaning:
              "Spot-Vol Correlation measures whether volatility rises normally when stocks fall (negative correlation) or rises INTO rallies (positive correlation — fragile melt-up / call-squeeze behavior). 25Δ Skew measures how expensive downside put protection is versus upside calls.",
            thresholds:
              "Corr −0.50 to −0.85 = Normal crash-put regime | Corr > 0 = UPSIDE_CALL_SQUEEZE (triggers BUY_CHEAP_CONVEXITY) | Steep 25Δ skew = puts rich (put credit spreads / collars pay more) | Flat skew = hedges cheap (debit put spreads favored).",
            whenRising:
              "Correlation moving toward or above 0 warns rallies are becoming chase-driven and fragile (vol climbing alongside price). Rising 25Δ skew means institutions are paying up aggressively for downside crash protection.",
            whenFalling:
              "Correlation returning into −0.50 to −0.85 restores normal hedging mechanics. Falling/flat 25Δ skew makes outright downside put spreads cheaper to own.",
            action:
              "When Corr > 0 (UPSIDE_CALL_SQUEEZE), stop chasing with short vol and favor defined-risk convexity/collars. Match skew: sell rich put skew inside spreads only when CB is GREEN; buy cheap put spreads when skew is flat.",
          },
          {
            name: "Permitted IBKR Options Posture & Tail Lead (VOL_TAIL_LEAD)",
            formula: "Posture Gate = Decision Tree(CB Status, VRP Z, VIX9D/VIX, RV 20D Pctile, Spot-Vol Regime)  |  Tail Lead (VOL_TAIL_LEAD) = 0–100 score of [VIX9D/VIX + VIX/VIX3M + 10D COR1M Δ + 20D ^MOVE Δ + 25Δ Skew] × 1.25x Fragility Multiplier (when VX COT ≤ 20th pctl & SPY near/below Gamma Flip)",
            meaning:
              "Posture is TODAY's execution permission; Tail Lead is the 5–20 trading-day early warning of a volatility regime shift. Together they stop you from collecting pennies in front of a steamroller.",
            thresholds:
              "5 Permitted Posture States: HALT_ALL_SHORT_VOL (CB RED — cash / long convexity only) | DEFENSIVE_DEFINED_RISK_ONLY (CB AMBER — tight defined-risk hedges/spreads only) | HARVEST_DEFINED_RISK_VRP (CB GREEN + VRP Z ≥ +1.5σ + VIX9D/VIX ≤ 1.0 — sell defined-risk credit spreads) | BUY_CHEAP_CONVEXITY (RV 20D pctile < 30%, UPSIDE_CALL_SQUEEZE, or VRP Z ≤ −1.0σ — buy debit spreads / hedges) | SELECTIVE_DIRECTIONAL_SPREADS (neutral tape — selective defined-risk verticals).  Tail Lead Zones: ≤ 35 CALM | 36–57 NEUTRAL | 58–69 WARNING | ≥ 70 STRESS.",
            action:
              "Always pair both signals: if Posture says HARVEST_DEFINED_RISK_VRP today but Tail Lead climbs into WARNING (58–69) or STRESS (≥ 70), reduce credit-spread sizing, widen protective wings, shorten exposure duration, or pre-stage hedges before VIX9D/VIX flips into backwardation.",
          },
          {
            name: "Next 10-Day Binary Catalysts",
            formula: "Trading-Day Countdown (T−N) to scheduled Tier-1 events: FOMC, CPI, NFP Payrolls, Treasury QRA, and monthly OPEX.",
            meaning:
              "Flags scheduled macro 'coin flips' that can gap prices overnight past normal technical stops or option strike buffers.",
            thresholds:
              "T−3 to T−0 trading days fires the amber EVENT VOL ≤ 3D warning badge; T−4 to T−10 gives advance planning time.",
            action:
              "Avoid opening fresh short-dated short-gamma or tight credit spreads inside the T−3 to T−0 window. Wait for post-release volatility normalization or trade strictly defined-risk structures sized inside your 1.0% NAV cap.",
          },
        ],
        howGroupWorksTogether:
          "Clock A approves or vetoes short-vol risk, VRP Z and VIX9D/VIX price today's insurance edge, ^MOVE and Spot-Vol/25Δ Skew catch cross-asset and squeeze fragility, Tail Lead warns 5–20 sessions ahead of regime breaks, and the 10-Day Catalyst calendar prevents stepping into binary overnight gaps.",
        wholeCardOutcome:
          "Outputs your exact Permitted IBKR Options Posture (one of 5 clear execution modes) plus an event-gap warning so you know immediately whether to harvest credit spreads, buy cheap convexity, trade selective directional verticals, or stand aside in T-Bills.",
      },
      {
        title: "Band 3 · 3-Horizon Unconstrained IBKR Allocation Matrix",
        plainEnglish:
          "Separates every trade into three distinct timeframes — tactical, cycle swing, and multi-year compounding — so a short-term headline or options expiration never sabotages long-term capital allocation.",
        items: [
          {
            name: "Short-Term Tactical Structure (1W – 3M)",
            formula: "Inputs: Clock A CB Status + Band 2 Permitted Posture + EVENT VOL ≤ 3D  |  Sizing Cap: max 1.0% NAV loss per trade",
            meaning:
              "Defines how to express near-term views without taking open-ended tail risk, keeping margin collateral parked in short-term T-Bills.",
            thresholds:
              "CB GREEN: defined-risk vertical/calendar spreads matching Band 2 Posture | CB AMBER or Event Vol ≤ 3D: reduce sizing, strictly defined-risk spreads only | CB RED: hard-halt ALL short-vol; long convexity debit put spreads or cash collateral only.",
            action:
              "Use liquid index/futures option wrappers (e.g., SPX/XSP or CME options) backed by T-Bill collateral. Enforce the 1.0% NAV risk cap and obey the CB RED short-vol kill-switch automatically.",
          },
          {
            name: "Mid-Term Cycle Structure (3M – 12M)",
            formula: "Inputs: CTA Trend×Carry (active when |trend_score| ≥ 0.35) + Clock B Global Credit Impulse + Top Band 5 Country ETFs  |  Stop: 3× ATR_20 Chandelier Trailing Stop",
            meaning:
              "Captures multi-month macro trends using volatility-normalized position sizing so calmer markets carry larger notional and choppy markets automatically shrink.",
            thresholds:
              "Active CTA filter: |trend_score| ≥ 0.35 | Per-trade stop budget: 1.0% NAV to the 3× ATR_20 Chandelier trailing stop | Correlated cluster ceiling: ≤ 25% of portfolio risk budget per asset cluster.",
            action:
              "Express directional cycle themes via vol-targeted Micro futures or top-ranked Country/Sector ETFs. Exit systematically on a daily close beyond the 3× ATR Chandelier stop or if cluster exposure crosses 25%.",
          },
          {
            name: "Long-Term Compounding Structure (1Y – 5Y)",
            formula: "Inputs: Capital Cycle 3.0 Scarce-Capex Sectors + KISS-Lite Core (global equities / gold, 0% crypto) + T-Bill Collateral Barbell",
            meaning:
              "Protects the slow-compounding wealth engine from over-trading while dynamically adjusting core equity vs. T-Bill ballast as macro safety shifts.",
            thresholds:
              "Barbell Split: GREEN = 55% Core / 45% T-Bills | AMBER (or Proactive Stress Override) = 35% Core / 65% T-Bills | RED = 10% Core / 90% T-Bills.",
            action:
              "Hold diversified core compounding exposure and scarce-capex supply-constrained sectors inside the Core sleeve, while keeping idle dry powder yielding in T-Bill collateral for future dislocations.",
          },
        ],
        howGroupWorksTogether:
          "Each row isolates its own inputs, preferred IBKR structure, sizing rule, and kill-switch: options gating rules Band 3's 1W–3M sleeve, systematic trend/credit/country ranks drive the 3M–12M sleeve, and Capital Cycle scarcity + the T-Bill Barbell anchor the 1Y–5Y sleeve.",
        wholeCardOutcome:
          "Gives you a clean, repeatable allocation template across all three horizons — separating risk budgets, instruments, and exit rules even as the specific tickers rotate week to week.",
      },
      {
        title: "Band 4 · Cross-Asset Waterfall, 'Who Is Lying?' PCA & 4-State Institutional Rotation",
        plainEnglish:
          "Maps how macro real yields rank the 5 major asset classes, flags statistically stretched cross-asset deviations, and classifies where real institutional ETF dollars are rotating right now.",
        items: [
          {
            name: "Macro Waterfall Allocation & DFII10 60D Δ Tilt",
            formula: "5-Asset-Class Rank = Matrix(Clock B Global Credit Impulse Bias × DFII10 60D Δ [bps])  —  Slots: #1–#2 OVERWEIGHT | #3 NEUTRAL | #4–#5 UNDERWEIGHT",
            meaning:
              "Combines the credit cycle (EXPANSION / MIXED / CONTRACTION) with the 60-trading-day move in 10Y real TIPS yields (DFII10) — the risk-free hurdle rate that reprices equities, bonds, gold, commodities, and the US Dollar.",
            thresholds:
              "DFII10 60D Δ ≥ +15 bps = Rising Real Yields (favors USD & T-Bills; penalizes Duration & long-duration Equities) | −15 to +15 bps = Range-Bound | ≤ −15 bps = Falling Real Yields (tailwind for Duration, Gold & Growth). Expansion + non-rising real yields → Equities & Commodities #1–#2; Contraction + falling real yields → Duration & Gold #1–#2.",
            action:
              "Tilt multi-quarter portfolio weight toward the top two OVERWEIGHT asset classes and away from the bottom two UNDERWEIGHT slots rather than chasing headline narratives.",
          },
          {
            name: "'Who Is Lying?' PCA Deviations & CTA Trend×Carry Weights",
            formula: "PCA Residual Z = (Actual 60D Return − Macro Predicted Return) ÷ Residual StdDev  |  CTA Score = 0.60 × Multi-Horizon Trend + 0.40 × Annualized Roll/Carry",
            meaning:
              "PCA tests how liquid asset classes normally move together and spotlights any asset drifting abnormally far from its macro-implied fair value. CTA Trend×Carry quantifies systematic futures positioning momentum blended with carry yield.",
            thresholds:
              "Actionable PCA deviation: |Residual Z| ≥ 1.5σ (confirmed by strong regression fit R²): negative Z = lagging catch-up long candidate, positive Z = stretched mean-reversion candidate. Active CTA directional weight threshold: |trend_score| ≥ 0.35.",
            action:
              "Treat |Z| ≥ 1.5σ as a deviation watchlist, not an automatic fade — check R² fit and confirm whether CTA trend weight is aligned or actively pushing against reversion before structuring a trade.",
          },
          {
            name: "4-State Institutional Rotation Modes (78-ETF Sleeve Flow Z-Scores)",
            formula: "Sleeve Flow Z = (5D or 20D Dollar Flow − 60D Mean Flow) ÷ 60D StdDev  across 5 sleeves: GROWTH, CYCLICAL, SAFETY, THEMATIC_ACTIVE, CORE_INDEX",
            meaning:
              "Classifies real institutional creation/redemption pressure into one of 4 active rotation modes (plus Mode 0 transition), telling you which equity sleeve holds passive mechanical tailwinds right now.",
            thresholds:
              "Mode 1A · PASSIVE_GROWTH_GRIND: CB GREEN, Net GEX > 0, VIX < 16.5, COR1M < 26 & Growth Z ≥ 0 (passive mega-cap/growth grind continues) | Mode 1B · CYCLICAL_BROADENING: CB ≠ RED, VIX < 20, SPY/RSP < 50DMA & (Cyclical Z ≥ +0.8 or Expanding Credit) (breadth expands into cyclicals/equal-weight) | Mode 2A · POST_FLUSH_SNAPBACK: 20D VIX peak ≥ 24, VIX9D/VIX < 0.94 & COR1M dropped ≥ 6 pts (dealer Vanna fuels aggressive Growth & Cyclical rebound) | Mode 2B · FORCED_SAFETY_STAMPEDE: CB RED OR HY OAS 20D Δ ≥ +40 bps OR (VIX9D/VIX > 1.05 & Neg GEX) + Safety Z > Growth Z (or COR1M ≥ 38) (forced hiding in defensive sleeves & T-Bills) | Mode 0 · TRANSITION_MIXED: none of the 4 rules fire — balanced sleeve weights while watching flip triggers.",
            action:
              "Rotate sleeve weights to match the active mode: lean into Growth in Mode 1A, broaden into Cyclicals/equal-weight in Mode 1B, deploy into rebounders in Mode 2A, and hide in Safety/T-Bills (shorting crowded exits only if borrow < 5–10%) in Mode 2B. Stay balanced in Mode 0.",
          },
          {
            name: "Leveraged EOD Rebalance ($B) & Bear/Bull Flow Ratio",
            formula: "Lev EOD Rebal ($) = Σ AUM × L × (L − 1) × Daily Return  (15 leveraged/inverse ETFs: +3x, −3x, +2x, −1x)  |  Bear/Bull Ratio = 5D Creations(Inverse 3x Bear ETFs) ÷ 5D Creations(Leveraged 3x Bull ETFs)",
            meaning:
              "Leveraged ETFs must mechanically buy into up-days and sell into down-days near the 4:00 PM close to keep their target leverage constant. Bear/Bull Flow Ratio compares 5-day inflows into 3x inverse crash bets versus 3x bullish leverage bets.",
            thresholds:
              "Large positive EOD Rebal ($B) = mechanical late-day buying pressure; large negative = mechanical late-day selling pressure. Bear/Bull Ratio ≥ 1.5x – 2.0x = elevated capitulation hedging (contrarian snapback fuel once VIX9D/VIX < 0.94) | < 0.7x = complacent 3x bull chasing.",
            action:
              "Avoid fading strong late-day drift when |Lev EOD Rebal| is elevated. When Bear/Bull Ratio surges above 1.5x–2.0x alongside a VIX spike (≥ 24), watch for VIX9D/VIX rolling below 0.94 to pivot from defense into rebound structures.",
          },
        ],
        howGroupWorksTogether:
          "DFII10 60D Δ and Clock B Credit Impulse set the strategic 5-asset-class Waterfall order, PCA Residual Z flags where individual assets deviate ≥ 1.5σ from macro fair value, and the 4-State Rotation engine + Leveraged EOD Rebalance / Bear-Bull Ratio confirm where actual institutional cash is flowing today.",
        wholeCardOutcome:
          "Translates macro theory into live portfolio rotation weights — defining OVERWEIGHT vs. UNDERWEIGHT asset classes, stretched fair-value deviations, and the active institutional sleeve regime.",
      },
      {
        title: "Band 5 · Global Countries 12M Composite Weights & Borrow Gate",
        plainEnglish:
          "Ranks the 35-country global ETF universe using a transparent 4-factor weighted score (35% / 30% / 20% / 15%) and applies a live IBKR short-borrow cost gate before surfacing any short candidates.",
        items: [
          {
            name: "4-Factor Country Composite Weighting (100% Total)",
            formula: "Composite = 0.35 × RelTrend_Pctl + 0.30 × MacroMom + 0.20 × FX_Carry + 0.15 × Breadth_RSI   [all sub-scores scaled 0–100]",
            meaning:
              "Blends volatility-adjusted relative price momentum with live leading macro cycles, interest-rate carry differentials, and trend-health confirmation so no single noisy input dominates the global ranking.",
            thresholds:
              "35% Relative Trend vs. Global Benchmark (VT, or 62% SPY / 27% EFA / 11% EEM): vol-adjusted 0.5×6M + 0.5×12M excess log-return ÷ 63D RV, ranked 0–100 percentile across 35 countries  |  30% Macro Momentum: equal average of OECD CLI phase (EXPANSION 78, RECOVERY 62, SLOWDOWN 38, CONTRACTION 22, adjusted by 20×3M Δ), BIS Central Bank stance (EASING 72, HOLD 52, TIGHTENING 34), and 63D commodity export Terms-of-Trade (50 + 2.2 × mean 63D%, clipped 5–95)  |  20% FX Real-Rate Carry vs. USD: 50 + 7.5 × (Local Policy Rate − US 3M Rate), clipped 5–95 (50 neutral fallback)  |  15% Breadth & RSI Confirmation: base 50, ±22 vs 200D SMA, ±15 vs 50D SMA, +10 if RSI-14 is 50–70, −20 blow-off penalty if RSI-14 > 78, −10 falling-knife penalty if RSI-14 < 30 below 200D SMA.",
            action:
              "Use the factor breakdown to verify WHY a country ranks high or low: strongest durable longs pair high Relative Trend with positive Macro Momentum and above-200D SMA breadth rather than carry alone.",
          },
          {
            name: "Top 5 Long / Bottom 5 Short Cutoffs & IBKR Borrow Gate",
            formula: "Top 5 = Highest 5 Composite Scores  |  Bottom 5 = Lowest 5 Composite Scores  |  Short Gate = Live IBKR Annualized Borrow Fee %",
            meaning:
              "Extracts the top and bottom tail of the 35-country distribution for 12-month macro allocation, then protects short sellers from expensive locate fees and squeeze traps.",
            thresholds:
              "Long Watchlist: Top 5 ranked countries (typically composite ≥ 65–70 and trading above 200D SMA). Short Watchlist: Bottom 5 ranked countries gated by live IBKR borrow fee: < 10%/yr = BORROW_OK (shortable / put spreads allowed) | ≥ 10%/yr = HIGH_BORROW_BLOCK (hard-blocked from direct shorting).",
            action:
              "Allocate 12M international tilts across Top 5 Longs when global credit supports risk. Never short a Bottom 5 country flagged HIGH_BORROW_BLOCK (≥ 10%/yr); skip it or express bearish views strictly with defined-risk puts/spreads.",
          },
        ],
        howGroupWorksTogether:
          "The 35% Trend + 30% Macro + 20% Carry + 15% Breadth weighting balances price reality, forward economic momentum, rate differentials, and technical exhaustion checks — then the live IBKR borrow fee gate filters out un-shortable or squeeze-prone Bottom 5 markets.",
        wholeCardOutcome:
          "Delivers an objective, repeatable global allocation shortlist of Top 5 Long countries and borrow-cleared Bottom 5 Short candidates sized inside your Band 3 3M–12M risk budget.",
      },
    ],
    scenarios: [
      {
        trigger: "Clock A Circuit Breaker flips GREEN → RED (≥ 2 alarms fire)",
        whatItMeans:
          "Bank funding, credit spreads, or short-term fear (VIX9D/VIX > 1.05) just cracked simultaneously. Correlations jump toward 1 and dip-buying fails more often.",
        nextMove:
          "Move IBKR Barbell to 10% Core / 90% T-Bills (SGOV/USFR). Halt ALL short-volatility credit spreads immediately; use defined-risk put spreads or cash only.",
      },
      {
        trigger: "Credit Impulse shifts CONTRACTION (< −0.5%) → EXPANSION (> +0.5%) while DFII10 falls (≤ −15 bps)",
        whatItMeans:
          "New money creation is accelerating and inflation-adjusted bond yields are easing — classic fuel for economic growth and stock multiples.",
        nextMove:
          "Shift Macro Waterfall toward OVERWEIGHT Equities (SPY/QQQ/VT) and Energy/Commodities, trimming excess long-duration Treasury exposure.",
      },
      {
        trigger: "Rotation Strip flips to FORCED_SAFETY_STAMPEDE",
        whatItMeans:
          "Big funds are actively dumping Growth/Cyclicals and hiding in Utilities, Staples, Healthcare, and T-Bills.",
        nextMove:
          "Tilt equity exposure to top-PFE Safety ETFs (XLP, XLV, XLU, USMV) plus SGOV. Only consider shorting crowded Growth names with IBKR borrow fee < 5%.",
      },
      {
        trigger: "PCA flags an asset |Z| ≥ 1.5σ away ('Who Is Lying?')",
        whatItMeans:
          "That asset is moving strongly against its own macro peers — either a lagging catch-up opportunity or a crowded overshoot.",
        nextMove:
          "Open Cross-Asset Gap Radar to confirm R² fit and check if fundamentals agree before trading mean reversion.",
      },
      {
        trigger: "Bear/Bull Flow Ratio spikes ≥ 2.0x after VIX ≥ 24, then VIX9D/VIX falls < 0.94",
        whatItMeans:
          "Traders panic-bought 3x inverse ETFs (SQQQ/SOXS/SPXU) near the highs of fear, and immediate panic is now draining — fuel for a sharp short-covering bounce.",
        nextMove:
          "Confirm cooling in Vol & Payoff (/options-lab), then redeploy SGOV cash selectively into high-PFE QQQ/SMH/IWM rebounders via defined-risk call spreads.",
      },
    ],
    checklist: [
      "Check Clock A Circuit Breaker color first (SOFR−IORB, WRESBAL/GDP, HY OAS 20D Δ, VIX9D/VIX) — it overrides every other signal on the platform.",
      "Align your actual account cash vs. invested balance to the IBKR Barbell split (55/45, 35/65, or 10/90).",
      "Read Band 2 Vol Gate (VRP Z-Score) and 10-day catalysts so you know whether to buy or sell options this week.",
      "Scan Band 4 DFII10 60D Δ, Macro Waterfall, and the 4-State Rotation Strip to pick the 1–2 favored asset classes and sleeves.",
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
      "Even a great macro call loses money if you enter at the wrong moment or pick the wrong options structure. This page looks under the hood of the options market using two clocks: Clock 1 maps the invisible magnet/bumper levels created by options dealers before expiration (OPEX), and Clock 2 measures whether volatility is cheap or expensive so you know whether to sell credit spreads, buy debit spreads, or stand aside.",
    primaryDecision:
      "Time your entries around dealer support/resistance (Put Wall, Call Wall, Gamma Flip) and select the highest-probability IBKR structure (Credit Spread, Debit Spread, Collar, or Futures/Shares).",
    diagramCaption:
      "Clock 1 tracks near-term dealer hedging flows around monthly OPEX, while Clock 2 prices market fear and correlation. Both feed the IBKR Payoff Router and Module 6 VRP scanner.",
    sections: [
      {
        title: "Module 1 · Clock 1: Event-Anchored Dealer Microstructure",
        plainEnglish:
          "Options market makers don't gamble on stock direction — they must constantly buy or sell stock to stay neutral. Their automatic hedging acts like shock absorbers (Positive GEX) or trend accelerators (Negative GEX).",
        items: [
          {
            name: "Net GEX ($M / 1% Move) & Gamma Flip Price",
            formula: "Net GEX = Σ [(Call OI × Γ − Put OI × Γ) × 100 × Spot² × 0.01] ÷ 1,000,000  [millions of $ hedged per 1% spot move]. Gamma Flip = the strike/price where Net GEX crosses zero.",
            meaning:
              "Estimates how many millions of dollars of stock options dealers must buy or sell whenever the index moves 1%. Above the Gamma Flip, dealers stabilize the market (dampen swings). Below it, dealers amplify swings.",
            thresholds:
              "Net GEX > 0 = Positive Gamma Cushion (mean-reverting, choppy, dip-buyers supported) | Net GEX < 0 = Negative Gamma Accelerator (fast, slippery trending moves in both directions).",
            whenRising:
              "More positive gamma builds up under prices — intraday dips get bought mechanically, volatility compresses, and markets drift slowly between strikes.",
            whenFalling:
              "Dealer cushion disappears (and flips negative below Gamma Flip) — dealers sell into drops and buy into rips, widening daily swings and making breakdowns accelerate.",
            action:
              "Above Gamma Flip: favor buying pullbacks near Put Wall and trimming near Call Wall (credit spreads work well if VRP is rich). Below Flip: cut size 30–50%, respect momentum, and use defined-risk debit spreads.",
          },
          {
            name: "Put Wall, Call Wall & Intraday vGEX",
            formula: "Put Wall = Strike with largest negative Put GEX  |  Call Wall = Strike with largest positive Call GEX  |  vGEX = Same GEX formula using TODAY's traded volume instead of old Open Interest.",
            meaning:
              "Strikes with massive open interest act like magnetic bumpers: Call Walls cap rallies as dealers sell stock into them, while Put Walls catch dips as dealers buy back hedges. Intraday vGEX reveals where fresh money is building NEW walls today.",
            thresholds:
              "Contextual price levels relative to Spot (e.g., Spot within ~0.5%–1.0% of Put Wall = near structural support; pinned right under Call Wall = heavy overhead resistance).",
            whenRising:
              "If Put/Call Walls roll upward and intraday vGEX concentrates higher, institutions are raising their floor and targeting higher prices.",
            whenFalling:
              "If a Put Wall cracks on heavy negative vGEX, the old floor turns into a trapdoor as dealers dump hedges downward.",
            action:
              "Never chase aggressive longs directly into a heavy Call Wall. Anchor stop-losses or short-put strikes safely outside the Put Wall.",
          },
          {
            name: "Vanna (VEX) & Charm (CEX)",
            formula: "Vanna (VEX) = ∂Delta ÷ ∂IV  (shares hedged per 1-vol-point change in Implied Volatility)  |  Charm (CEX) = ∂Delta ÷ ∂Time  (shares hedged per day as expiration approaches).",
            meaning:
              "Two 'silent tailwind' forces that move stocks without a single headline. Vanna forces dealers to BUY stock when fear (IV) drops. Charm slowly shifts option deltas as each trading day ticks away toward expiration.",
            thresholds:
              "Positive VEX + Positive CEX = Steady upward drift tailwind (especially post-catalyst / quiet weeks) | Negative VEX = Volatility spikes force extra dealer selling.",
            whenRising:
              "Strong positive VEX/CEX acts like an invisible escalator underneath the market — dips get bought rapidly whenever VIX ticks lower or time passes calmly.",
            whenFalling:
              "Negative VEX creates a 'volatility-up, stocks-down' feedback loop where rising VIX forces dealers to sell more stock, pushing VIX higher still.",
            action:
              "Strong positive VEX + CEX into quiet weeks supports holding trend longs or bull call spreads. When VEX is negative and VIX rises, avoid standing in front of falling knives.",
          },
          {
            name: "OPEX Gamma Share % (Unpin Risk) & Breeden-Litzenberger Density",
            formula: "OPEX Gamma Share % = (|OPEX Net GEX| ÷ Total |GEX|) × 100  |  Breeden-Litzenberger Density = ∂²C ÷ ∂K² (2nd derivative of option call prices across strikes).",
            meaning:
              "OPEX Gamma Share measures how much of the market's shock-absorbing gamma expires on the upcoming monthly Friday OPEX — showing how abruptly prices can 'unpin' once it vanishes. Breeden-Litzenberger turns live option prices into the crowd's true implied probability curve for future prices.",
            thresholds:
              "OPEX Gamma Share > 35% with DTE ≤ 5 = HIGH_PINNING_AND_POST_OPEX_UNPIN_RISK | > 25% = ELEVATED_OPEX_GRAVITY | ≤ 25% = Low pinning influence.",
            whenRising:
              "Rising OPEX concentration pulls price toward heavy open-interest strikes before Friday expiration, then releases more stored energy for sharp moves the week AFTER OPEX.",
            whenFalling:
              "Lower OPEX share means positioning is spread across later months, making sudden post-OPEX breakouts or air-pockets less violent.",
            action:
              "Avoid betting on giant breakouts during high-pin weeks (> 35% share, DTE ≤ 5); wait for the post-OPEX window to deploy fresh directional swings.",
          },
        ],
        howGroupWorksTogether:
          "Net GEX and Gamma Flip define the playing field (calm cushion vs. fast accelerator), Put/Call Walls mark the ceiling and floor, Vanna/Charm push prices gently between them as IV drops and time decays, and OPEX Gamma Share tells you exactly when those dealer chains unlock. Intraday vGEX spots shifts in real time before old OI updates overnight.",
        wholeCardOutcome:
          "Outputs your near-term Market Structure Map: Net GEX Regime (Positive Cushion vs. Negative Accelerator), exact Gamma Flip/Put Wall/Call Wall levels for stops and targets, and whether you are inside a pinned OPEX week or a green-light post-OPEX trend window.",
      },
      {
        title: "Module 2 · Clock 2: Macro-Vol Surface & IBKR Payoff Router",
        plainEnglish:
          "Once Clock 1 maps WHERE price is supported or resisted, Clock 2 checks HOW expensive options are and whether bond markets agree. It tells you which exact IBKR payoff shape gives you the best math.",
        items: [
          {
            name: "VIX / VIX3M Term Slope & ^MOVE Bond Volatility",
            formula: "Term Slope = VIX (30-day) ÷ VIX3M (3-month)  |  ^MOVE = ICE BofA MOVE Index (30-day implied volatility of US Treasury yields).",
            meaning:
              "Term Slope compares near-term 1-month stock fear against calmer 3-month fear. ^MOVE watches whether the giant US Treasury bond market — the foundation of all global pricing — is calm or panicking.",
            thresholds:
              "VIX/VIX3M < 0.90 = Steep Contango (bullish calm) | 0.90–0.98 = Normal Contango | 0.98–1.02 = Flat (caution) | > 1.02 = Backwardation Stress. ^MOVE > 110–120 signals elevated bond-market turbulence.",
            whenRising:
              "Rising VIX/VIX3M toward/above 1.02 means immediate stress is overtaking longer-term calm. Rising ^MOVE means interest-rate swings are destabilizing equity valuations and collateral.",
            whenFalling:
              "A falling term slope (< 0.90–0.95) and cooling ^MOVE signal cross-asset calm returning, letting institutional leverage gradually rebuild.",
            action:
              "When VIX/VIX3M > 1.02 alongside elevated ^MOVE, halt short-vol trades and favor hedges or T-Bills. Steep contango (< 0.90) supports patient risk-taking.",
          },
          {
            name: "30D VRP Z-Score (Rich vs. Cheap Volatility)",
            formula: "VRP Z = [(VIX − 21-Day Realized Volatility) − 252D Mean VRP] ÷ 252D StdDev",
            meaning:
              "Measures how much extra 'fear markup' is baked into 30-day option prices above what the market has actually been moving, standardized against the past year.",
            thresholds:
              "≥ +1.5σ = Rich sellable VRP (if CB GREEN, strong credit-spread edge) | +0.5 to +1.5σ = Healthy normal VRP | ≤ −1.5σ = Underpriced vol (favor debit structures / convexity).",
            whenRising:
              "Insurance buyers are overpaying compared to real price swings — shifting the odds in favor of option sellers (defined-risk credit spreads) when macro plumbing is healthy.",
            whenFalling:
              "Insurance is getting cheap compared to real swings — selling options gives poor reward, while buying debit spreads or protective puts becomes an attractive bargain.",
            action:
              "VRP Z ≥ +1.5σ + CB GREEN: harvest 30–45 DTE defined-risk credit spreads (15–20Δ short strikes). VRP Z ≤ −1.5σ: switch to debit spreads or outright hedges.",
          },
          {
            name: "25Δ Put/Call Skew",
            formula: "25Δ Skew = IV(25-Delta Put) − IV(25-Delta Call)  [in volatility points]",
            meaning:
              "Compares the price of downside crash insurance (25Δ puts) against upside lottery tickets (25Δ calls). It tells you which side of the boat everyone is nervously crowding.",
            thresholds:
              "≤ +4.0 vol pts = Flat / bullish complacency (upside calls relatively bid vs. puts) | +5.0 to +8.0+ vol pts = Steep downside protection bid (institutions hedging crashes).",
            whenRising:
              "Big money is paying aggressively more for downside puts than upside calls — warning of rising crash anxiety, but also making put credit spreads richer if panic fades.",
            whenFalling:
              "Downside hedging demand is dropping while upside calls catch bids — bullish sentiment, though very flat skew can leave traders under-hedged against surprise shocks.",
            action:
              "When skew is steep (+6 to +8+ pts), NEVER buy overpriced outright puts alone — use Put Debit Spreads (sell a lower put to offset the high skew) or sell wide Put Credit Spreads only when CB is GREEN.",
          },
          {
            name: "Zero-Mean RV Cones & 20D Spot-Vol Correlation",
            formula: "RV Cones = 15D–112D rolling annualized realized vol percentile bands  |  Spot-Vol Corr = 20-Day Correlation(Daily Spot Return, Daily ΔVIX)",
            meaning:
              "RV Cones show the realistic statistical price corridor over the next 3 to 16 weeks. Spot-Vol Correlation checks whether volatility falls on rallies (normal) or RISES on rallies (speculative 'call-chase' blow-off).",
            thresholds:
              "Spot-Vol Corr < 0 = Normal healthy regime | Spot-Vol Corr > 0 = Speculative call-chase blow-off (coupled with flow_z_20d ≥ +2.2 & IV pctile ≥ 75% → CROWDED_EXHAUSTION).",
            whenRising:
              "If Spot-Vol flips positive (> 0), traders are greedily buying upside calls so fast that volatility rises WITH price — a classic late-stage melt-up vulnerable to sudden reversals.",
            whenFalling:
              "Negative Spot-Vol (< 0) confirms orderly markets where rallies relax fear and dips raise hedges smoothly.",
            action:
              "When Spot-Vol flips positive (> 0), stop chasing naked breakouts — tighten stops or replace shares with defined-risk vertical call spreads.",
          },
        ],
        howGroupWorksTogether:
          "VIX/VIX3M and ^MOVE test whether macro/bond stress is flashing danger. VRP Z-Score decides whether to SELL or BUY volatility. 25Δ Skew tells you which wing (puts vs. calls) is overpriced so you pick spreads instead of overpaying for naked wings. Finally, RV Cones and Spot-Vol Correlation check whether price is inside its normal range or dangerously overheated.",
        wholeCardOutcome:
          "Drives the IBKR Payoff Router verdict: tells you the exact optimal structure for today — Defined-Risk Credit Spreads (VRP rich + contango + CB GREEN), Debit Spreads / Long Convexity (VRP cheap or Negative GEX), Collars / Put Spreads (steep skew / positive Spot-Vol blow-off), or Stand Aside in SGOV/USFR (backwardation + CB RED).",
      },
      {
        title: "Modules 3–6 · OPEX Cycle, ^COR1M Dispersion, Capitulation & VRP Scanner",
        plainEnglish:
          "Zooms out from a single chart to show the monthly expiration rhythm, whether stocks are moving together or apart, and systematic trade scans across liquid ETFs and equities.",
        items: [
          {
            name: "Module 3 · OPEX Hydraulic Valve Cycle",
            formula: "Calendar phase relative to 3rd-Friday monthly OPEX: Pre-OPEX Pin (T−5 to T−0) | OPEX Release (Friday expiry) | Post-OPEX Unpin Window (T+1 to T+7).",
            meaning:
              "Like opening a dam valve once a month, expiring options strip away dealer pinning forces and allow real macro trends to run freely for the next week or two.",
            thresholds:
              "Pre-OPEX T−5 to T−0 = Higher pinning/mean-reversion odds | Post-OPEX T+1 to T+7 = Highest breakout/trend release odds.",
            whenRising:
              "As OPEX Gamma approaches expiry, pinning gravity strengthens — intraday breakouts frequently snap back.",
            whenFalling:
              "Immediately after expiry clears out old OI, pinning pressure collapses and real directional flows take over.",
            action:
              "Save fresh swing breakout entries for post-OPEX T+1 to T+7 windows instead of chasing choppy pre-OPEX drifts.",
          },
          {
            name: "Module 4 · ^COR1M 1-Month Implied Correlation",
            formula: "CBOE ^COR1M ≈ Implied average pairwise correlation between top S&P 500 stocks (derived from SPX Index IV versus individual component IVs).",
            meaning:
              "Tells you whether individual stocks are marching to their own beat (good for stock-picking!) or panicking in lockstep like a herd (macro wave dominates everything).",
            thresholds:
              "< 26 = Dispersion / stock-picker's market (individual fundamentals & flows win) | 26 – 38 = Mixed / rotating | ≥ 38 = Macro correlation lockstep / liquidation risk.",
            whenRising:
              "Correlations jump toward 1 during panic or forced deleveraging — even great companies get dragged down with the index.",
            whenFalling:
              "Correlation cools below 26, meaning strong stocks rally while weak stocks fall — prime territory for single-stock longs, pairs trades, and ETF rotation.",
            action:
              "Below 26: hunt single-stock alpha in Opportunities (/trade-ideas-2) and Stock Desk (/stock-xray). At or above 38: stop picking isolated stocks and trade index hedges or T-Bills.",
          },
          {
            name: "Modules 5 & 6 · Capitulation Sweeps & VRP / Gamma Scanner",
            formula: "Aggregates liquid ticker VRP Z-Scores, Net GEX regimes, and leveraged Bear/Bull volume surges — automatically cross-checked against Clock A Circuit Breaker.",
            meaning:
              "Spots panic-selling extremes across inverse ETFs and lists the top liquid ETFs/equities with either rich sellable volatility or tight gamma squeeze setups right now.",
            thresholds:
              "VRP candidates require VRP Z ≥ +1.0 to +1.5σ AND CB GREEN. Gamma squeeze flags highlight tight spot near Call Wall with accelerating vGEX.",
            whenRising:
              "More capitulation sweeps warn of emotional flushes; rising numbers of rich-VRP green tickers widen your options-income opportunity set.",
            whenFalling:
              "Calm sweep volumes signal orderly digestion; fewer rich-VRP setups mean staying selective rather than forcing mediocre spreads.",
            action:
              "Treat Module 6 as a pre-filtered watchlist — always verify Clock A color and check the single-stock details in Stock Desk before placing a trade.",
          },
        ],
        howGroupWorksTogether:
          "Module 3 tells you WHEN the monthly dealer valve unlocks, Module 4 (^COR1M) tells you WHETHER to trade the index vs. individual stocks, and Modules 5–6 scan the market for immediate panic exhaustion or mispriced volatility matching those exact conditions.",
        wholeCardOutcome:
          "Locks in your tactical timing and scope: Index Macro vs. Single-Stock Dispersion, Pre-OPEX Mean-Reversion vs. Post-OPEX Breakout, plus a ready-to-vet shortlist of VRP and Gamma setups gated by Clock A.",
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
        trigger: "VIX / VIX3M climbs above 1.02 (or VIX9D/VIX > 1.05 backwardation)",
        whatItMeans:
          "Immediate panic is overtaking calmer longer-term expectations — typical during acute macro shocks or liquidity scares.",
        nextMove:
          "Stop opening short-volatility positions immediately. Wait for term slope to roll back into contango (< 0.98) and VIX9D/VIX < 0.94 to signal peak fear has passed.",
      },
      {
        trigger: "Post-OPEX Monday opens after > 35% OPEX Gamma expired, with positive VEX",
        whatItMeans:
          "Friday's pinning options just vanished, and any drop in VIX forces dealers to buy back short-stock hedges.",
        nextMove:
          "Look for clean breakouts above the prior Call Wall in SPY/QQQ/SMH using 30–60 DTE Bull Call Spreads.",
      },
      {
        trigger: "^COR1M spikes ≥ 38 vs. stays < 26",
        whatItMeans:
          "Above 38 = everything sells off together (macro wave). Below 26 = fundamentals and ETF flows cleanly separate winners from losers.",
        nextMove:
          "≥ 38: focus on index hedges and SGOV. < 26: hunt individual high-PFE leaders in Opportunities (/trade-ideas-2).",
      },
      {
        trigger: "VRP Z-Score ≥ +1.5σ while CB is GREEN vs. CB is RED",
        whatItMeans:
          "Options premiums are statistically rich — great income when plumbing is healthy, dangerous trap when liquidity is cracking.",
        nextMove:
          "CB GREEN: harvest defined-risk credit spreads (30–45 DTE, 15–20Δ short strikes). CB RED: stay strictly out of short-vol regardless of how high VRP looks.",
      },
    ],
    checklist: [
      "Start with SPY, then switch to your target ticker ($QQQ, $IWM, $NVDA, $GLD, $TLT) in the top selector.",
      "Read Module 1: Are we above or below Gamma Flip? Where are the Put Wall floor, Call Wall ceiling, and OPEX Gamma Share %?",
      "Read Module 2: Is VIX/VIX3M < 0.98 and ^MOVE calm? Check VRP Z, 25Δ Skew, and 20D Spot-Vol before accepting the IBKR Payoff Router pick.",
      "Check ^COR1M in Module 4 (< 26 vs. ≥ 38) to decide between single-stock picks vs. index trades.",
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

  "capital-flows": {
    slug: "capital-flows",
    shortTitle: "Capital Flows",
    title: "Capital Flows (/capital-flows): Tracking Passive ETF Hydraulics & Next Rotations",
    liveHref: "/capital-flows",
    oneMinuteSummary:
      "Modern markets are driven less by stock-pickers reading spreadsheets and more by huge passive ETF pipes moving billions every single day. This workstation tracks 78 institutional ETFs from a DB registry, pairs them with options dealer gamma, credit plumbing, corporate buybacks, CTA/COT positioning, and Steve Eisman's intra-sector taxonomy — so you see where forced money is flowing RIGHT NOW and what rotation is likely next.",
    primaryDecision:
      "Identify whether real institutional dollars confirm the macro regime (or create a dangerous divergence), ride high-PFE Super-Nodes with cheap IV dispersion, avoid overcrowded liquidation traps, and anticipate tactical (1W–1M) vs. structural (3M–9M) rotations.",
    diagramCaption:
      "Read Bands 1–6 top to bottom: Band 1 checks whether 5 macro/vol frameworks confirm the flow regime, Bands 2–4 reveal sleeve velocity, leveraged EOD pressure, quadrant migrations, and hidden intra-sector safety rotation, Band 5 ranks exact stock beneficiaries and crowded traps, and Band 6 watches 5 live tripwires for the next move.",
    sections: [
      {
        title: "Band 1 · Hydraulic Regime, Vol-Gate & 5-Framework Convergence",
        plainEnglish:
          "Checks whether passive ETF money flows are backed up by healthy financial plumbing, corporate buybacks, and options positioning — or dangerously fighting them.",
        items: [
          {
            name: "5-Framework Convergence Status",
            formula: "Aligned Count (0–5) across: (1) Funding Plumbing & Credit Impulse, (2) 42 Macro KISS-Lite / RORO, (3) Options Dual-Clock Gate, (4) Buyback Blackout Window, (5) CTA Trend × Carry & VP Radar.",
            meaning:
              "Prevents tunnel vision. Passive flows can stay positive for weeks even after bond plumbing cracks; this check tells you immediately when flows disagree with macro reality.",
            thresholds:
              "FULL_CONFIRMATION: ≥ 4/5 pillars aligned & no danger flag | DANGEROUS_DIVERGENCE: Risk-On flows while CB is AMBER/RED OR (Blackout + Neg GEX + VIX9D/VIX > 1.05) | MIXED_SIGNALS: everything else.",
            whenRising:
              "Higher pillar alignment (4/5 or 5/5) gives you permission to lean into the active rotation regime with normal risk sizing.",
            whenFalling:
              "Dropping into DANGEROUS_DIVERGENCE warns that passive buyers are marching toward a trapdoor while plumbing or volatility breaks beneath them.",
            action:
              "Ride FULL_CONFIRMATION smoothly. On DANGEROUS_DIVERGENCE, tighten stops immediately and hold extra SGOV/USFR T-Bill collateral.",
          },
          {
            name: "Corporate Buyback Blackout Status (Rule 10b-18)",
            formula: "Calendar blackout window: Mar/Jun/Sep/Dec days 15+ and Jan/Apr/Jul/Oct days 1–20 = BLACKOUT_LOCKOUT | Jan/Apr/Jul/Oct days 21–31 = REOPENING | Remaining days = OPEN_BID.",
            meaning:
              "Corporate share buybacks are one of the largest price-insensitive buyers of US stocks. During pre-earnings blackout weeks, that steady cushion disappears.",
            thresholds:
              "OPEN_BID = supportive buyback cushion active | REOPENING = bid returning post-earnings | BLACKOUT_LOCKOUT = thinner downside cushion (higher air-pocket risk).",
            whenRising:
              "When windows reopen alongside positive dealer gamma, dips get absorbed quickly.",
            whenFalling:
              "During BLACKOUT_LOCKOUT, negative gamma selloffs face far less corporate dip-buying.",
            action:
              "Be extra respectful of Negative GEX and VIX9D/VIX > 1.05 during BLACKOUT_LOCKOUT windows.",
          },
        ],
        howGroupWorksTogether:
          "The 4-State Hydraulic Regime names which sleeve is winning, the Vol-Gate checks dealer gamma/correlation beneath it, Buyback Blackout verifies whether corporate dip-buyers are awake, and the 5-Framework Convergence Strip checks if macro plumbing agrees.",
        wholeCardOutcome:
          "Outputs your master go/no-go signal for capital-flow trading: FULL_CONFIRMATION (press winners), MIXED_SIGNALS (stay balanced), or DANGEROUS_DIVERGENCE (defend capital — automatically triggers the Proactive Stress Override in Macro Command and Risk Ledger, stepping GREEN down to AMBER 35% KISS-Lite / 65% T-Bills and halting short-vol). Pillar inputs now read live nested SOFR−IORB, HY OAS 20D Δ, global credit impulse (US/China/Eurozone), KISS-Lite VT exposure, CTA trend markets, and 156W CFTC speculator percentiles.",
      },
      {
        title: "Band 2 · 60-Day Sleeve Velocity & Leveraged EOD Rebalance Accelerator",
        plainEnglish:
          "Shows how fast big money is pouring into Growth, Cyclical, or Safety ETFs compared to the past 60 days — plus the forced 4:00 PM ET buying or selling from 3x leveraged ETFs.",
        items: [
          {
            name: "Leveraged EOD Rebalance ($B)",
            formula: "EOD Rebalance ($) = AUM × L × (L − 1) × Daily Return  —  summed across active leveraged/inverse ETFs (+3x, −3x, +2x, −1x) in `etf_universe_registry`.",
            meaning:
              "Leveraged ETFs MUST trade in the SAME direction as today's move right before the market close to reset daily leverage. Notice L × (L − 1) is positive for BOTH +3x (6×) and −3x (12×) funds!",
            thresholds:
              "Positive $B = mechanical late-day buying pressure | Negative $B = mechanical late-day selling pressure. Larger magnitudes amplify final-30-minute momentum.",
            whenRising:
              "Big positive EOD rebalance estimates fuel strong 'ramp into the close' finishes on trend-up days.",
            whenFalling:
              "Large negative rebalance estimates deepen selloffs into 4:00 PM ET when markets break below support.",
            action:
              "Avoid fading big intraday moves right before 3:45 PM ET when leveraged rebalance dollars are huge in the same direction.",
          },
          {
            name: "Bear / Bull Leveraged Ratio",
            formula: "5D Creations (SQQQ + SOXS + SPXU + TZA) ÷ 5D Creations (TQQQ + SOXL + UPRO + TNA)  [AUM ratio fallback when flows warm up]",
            meaning:
              "Compares how aggressively traders are piling into inverse crash ETFs versus bullish 3x ETFs. Derived dynamically from `pair_counterpart_ticker` in Postgres.",
            thresholds:
              "≥ 1.5x – 2.0x = Elevated capitulation hedging (contrarian snapback watch once fear cools below VIX9D/VIX < 0.94).",
            whenRising:
              "Spiking inverse demand warns of acute fear — and builds short-covering rocket fuel for sharp rebound rallies.",
            whenFalling:
              "Low ratios show traders abandoning crash hedges and chasing leveraged upside, making pullbacks sharper.",
            action:
              "Watch for Bear/Bull ≥ 2.0x alongside COR1M ≥ 35 as your early Post-Flush Snapback setup.",
          },
        ],
        howGroupWorksTogether:
          "60D Sleeve Velocity reveals multi-week institutional rotation direction, while Leveraged EOD Rebalance and Bear/Bull Ratio explain intraday closing acceleration and retail hedging extremes.",
        wholeCardOutcome:
          "Tells you which sleeve (Growth, Cyclical, Safety, or Thematic) holds accelerating momentum and whether late-day leveraged flows are amplifying trends or nearing panic exhaustion.",
      },
      {
        title: "Band 3 & Band 4 · 14+ ETF Pairing Quadrant, 78-ETF Tape & Eisman Intra-Sector Matrix",
        plainEnglish:
          "Plots ETF flows against options fear to spot quiet accumulation vs. crowded tops, exposes the full 78-ETF flow tape, and reveals hidden defensive rotation INSIDE every GICS sector.",
        items: [
          {
            name: "14+ ETF Options × Flow Pairing Quadrant & Migration Trails",
            formula: "X-axis: 5D Sleeve Flow Z-Score (−2.5σ to +2.5σ) | Y-axis: 30D IV Percentile (0–100) + dashed T-20 → T-5 → T0 history arrows from `etf_options_pairing_history`.",
            meaning:
              "Separates calm smart-money inflows (STEALTH_ACCUMULATION) from hyped late-stage crowding (CROWDED_EXHAUSTION), steady selling (FORCED_DISTRIBUTION), and panic bottoms (HEDGED_CAPITULATION).",
            thresholds:
              "STEALTH_ACCUMULATION: Z ≥ +1.0, Skew ≤ 4, IV pctile < 65 | CROWDED_EXHAUSTION: Z_20d ≥ +2.2, IV pctile ≥ 75, Spot-Vol > 0.",
            whenRising:
              "Trails curving up-and-right signal healthy inflows maturing into crowded exhaustion.",
            whenFalling:
              "Trails dropping from top-left toward bottom-right signal panic fading into fresh stealth accumulation.",
            action:
              "Add on STEALTH_ACCUMULATION, trim/collar CROWDED_EXHAUSTION, and stalk HEDGED_CAPITULATION for snapbacks.",
          },
          {
            name: "Steve Eisman Intra-Sector Spread",
            formula: "Safety − Cyclical Spread = Mean 20D Return(SAFETY bucket) − Mean 20D Return(CYCLICAL bucket) within the same GICS sector.",
            meaning:
              "Often, big managers hide inside defensive 'Safety' names inside Tech, Industrials, or Financials weeks before the headline sector ETF rolls over. This matrix catches that stealth internal shift early.",
            thresholds:
              "≥ +2.0% = DEFENSIVE_ROTATION (≥ +4.0% strong internal warning) | ≤ −2.0% = RISK_ON_LEADERSHIP | −2.0% to +2.0% = NEUTRAL.",
            whenRising:
              "Rising positive spreads across multiple sectors show institutions quietly playing defense even while index prices look flat.",
            whenFalling:
              "Negative spreads show investors reaching confidently into higher-beta Cyclical and Growth leaders.",
            action:
              "When several GICS sectors flip to DEFENSIVE_ROTATION simultaneously, reduce aggressive beta and tilt toward Quality/Safety.",
          },
        ],
        howGroupWorksTogether:
          "Band 3 maps ETF-level rotation with historical migration trails and full 78-ETF transparency, while Band 4 looks *inside* each sector to detect stealth defensive rotation before headline charts break.",
        wholeCardOutcome:
          "Pinpoints exact ETF sleeves moving into accumulation or exhaustion and flags whether internal sector leadership is shifting defensively or risk-on.",
      },
      {
        title: "Band 5 · Hydraulic Super-Nodes vs. Crowded Exits (Dual Leaderboard)",
        plainEnglish:
          "Drills from ETF flows down into individual stocks absorbing the biggest passive tailwinds — and flags heavily owned exit traps protected by live IBKR borrow fees.",
        items: [
          {
            name: "Passive Flow Elasticity (PFE_5d) & 4W/12W Weight Drift",
            formula: "PFE_5d = [Σ (Weight_i,e ÷ 100 × 5D Flow_e)] ÷ (5 × 20D ADV_i) × 100  |  Weight Drift (bps) = AUM-weighted ΔWeight vs. 28d (4W) / 84d (12W) ago.",
            meaning:
              "PFE measures how hard recent ETF creations/redemptions push a stock relative to its normal trading volume. Weight Drift tracks whether the stock's index footprint is steadily growing or shrinking over weeks.",
            thresholds:
              "PFE ≥ +2.0% ADV = strong passive buying tailwind | ≤ −2.0% ADV = heavy redemption headwind. Weight Drift displays WARMING_UP until ≥ 28 days of weekly snapshots accumulate.",
            whenRising:
              "Rising positive PFE + positive Weight Drift creates a persistent, mechanical passive bid underneath pullbacks.",
            whenFalling:
              "Falling negative PFE on a crowded stock triggers mechanical selling regardless of cheap fundamentals.",
            action:
              "Sort Longs by Score, PFE, Drift, or low IV Dispersion (< +8 pts), click any ticker into Stock Desk (/stock-xray), and click Log to track real outcomes in SignalLedger.",
          },
          {
            name: "IBKR Short Borrow Guard on Crowded Exits",
            formula: "Annualized borrow fee (%) from live IBKR `usa.txt` checked on every Crowded Exit short candidate.",
            meaning:
              "Prevents getting run over in violent short squeezes on crowded, hard-to-borrow equities.",
            thresholds:
              "≥ 10.0% borrow fee triggers a red `SHORT BLOCKED >= 10%` badge (caps score ≤ 39).",
            whenRising:
              "Rising borrow fees mean short sellers are overcrowded and paying steep carry costs.",
            whenFalling:
              "Low borrow fees (< 1–3%) confirm clean, borrowable liquidity if macro conditions justify a defined-risk short.",
            action:
              "Never short shares when `SHORT BLOCKED >= 10%` appears — skip or use strictly small defined-risk Put Debit Spreads.",
          },
        ],
        howGroupWorksTogether:
          "Combines ETF overlap (Super-Node status), flow pressure (PFE_5d), structural footprint change (Weight Drift), options pricing (IV Dispersion), and short-squeeze protection (IBKR Borrow Fee) into a single ranked dual table.",
        wholeCardOutcome:
          "Delivers ready-to-vet Long Super-Nodes and Short/Avoid Crowded Exits — with 1-click logging straight into the append-only Signal Ledger (`CAPITAL_FLOWS_M6`).",
      },
      {
        title: "Band 6 · 5 Live Tripwires, Forward Playbook & Actionable Verdict",
        plainEnglish:
          "Shows exactly how close the market is to flipping into the next tactical (1W–1M) or structural (3M–9M) rotation regime, persisted daily in `rotation_transition_ledger`.",
        items: [
          {
            name: "5 Live Distance-to-Tripwire Gauges",
            formula: "Tracks: (1) Negative Gamma Flip (GEX ≤ 0), (2) Vol Term Inversion (VIX9D/VIX ≥ 1.05x), (3) Credit Velocity Shock (HY OAS 20D Δ ≥ +25 bps), (4) Safety Stampede (Safety Z ≥ +1.0 & Growth Z ≤ −0.5), (5) Capitulation (Bear/Bull ≥ 2.0x & COR1M ≥ 35).",
            meaning:
              "Replaces vague 'watch out for volatility' advice with exact numerical distances showing which regime-breaking trigger sits closest today.",
            thresholds:
              "0% away (ACTIVE / TRIGGERED) = threshold breached right now | Higher % = wider safety cushion remaining.",
            whenRising:
              "When multiple progress bars climb past 70–85% toward their trigger, prepare hedges proactively instead of reacting late.",
            whenFalling:
              "Receding bars confirm stress pressure is cooling back into calm conditions.",
            action:
              "Check the primary closest tripwire daily; if it triggers, pivot smoothly to the Tactical 1W–1M scenario playbook.",
          },
        ],
        howGroupWorksTogether:
          "Live tripwires drive the Tactical 1W–1M prediction (alongside Vol Gate, Buyback Blackout & Pairing Quadrant), while Global Credit Impulse + 42 Macro + CTA/COT steer the Structural 3M–9M prediction.",
        wholeCardOutcome:
          "Closes the entire workstation with a plain-English Actionable Verdict, Top 5 Forced-Flow Beneficiaries, Top 5 Liquidation Risks, and explicit confirmation assets to watch next.",
      },
    ],
    scenarios: [
      {
        trigger: "Convergence flips to DANGEROUS_DIVERGENCE (Risk-On flows + Circuit Breaker AMBER/RED)",
        whatItMeans:
          "Passive ETF inflows are still masking growing plumbing, credit, or volatility stress underneath the surface.",
        nextMove:
          "Tighten stops, avoid adding high-Crowd Super-Nodes, and increase SGOV/USFR T-Bill collateral until plumbing clears.",
      },
      {
        trigger: "Multiple GICS sectors show Eisman Safety − Cyclical Spread ≥ +2.0% to +4.0%",
        whatItMeans:
          "Institutions are quietly rotating into defensive stocks *inside* sectors before headline sector ETFs roll over.",
        nextMove:
          "Trim cyclical beta early and rotate toward high-quality Safety leaders (XLP/XLV/XLU/USMV) or defensive single-stock compounders.",
      },
      {
        trigger: "A Super-Node shows PFE_5d ≥ +2%, positive 4W Weight Drift, and IV Dispersion < +8 pts",
        whatItMeans:
          "Strong passive ETF buying is lifting a stock whose single-stock options are still cheap relative to its sector ETF.",
        nextMove:
          "Vet solvency in Stock Desk (/stock-xray), then favor 45–90 DTE Bull Call Spreads or 80Δ LEAPS and log to Signal Ledger.",
      },
      {
        trigger: "A Crowded Exit flashes SHORT BLOCKED >= 10% IBKR borrow fee",
        whatItMeans:
          "Too many traders already shorted this name; any surprise positive catalyst can trigger a violent short squeeze.",
        nextMove:
          "Do NOT short shares. Avoid the trap or stick strictly to small, defined-risk Put Debit Spreads.",
      },
    ],
    checklist: [
      "Check Band 1 Convergence Status and Buyback Blackout window before following any flow trend.",
      "Inspect Band 2 60D Velocity & Leveraged EOD Rebalance to see which sleeve leads and late-day flow pressure.",
      "Scan Band 3 Quadrant migration trails and Band 4 Eisman spreads for early stealth defensive rotation.",
      "Pick 1–2 top Super-Nodes in Band 5, check IV Dispersion and Weight Drift, and verify in Stock Desk (/stock-xray).",
      "Review Band 6 Tripwires & Actionable Verdict, then log any chosen trade with a hard stop in Risk Ledger (/risk-ledger).",
    ],
    connections: [
      {
        pageName: "Macro Command (/)",
        liveHref: "/",
        targetSlug: "macro-command",
        reason: "Feeds Clock A Circuit Breaker, Credit Impulse, and Global Macro State into Band 1 Convergence and Band 4.",
      },
      {
        pageName: "Vol & Payoff (/options-lab)",
        liveHref: "/options-lab",
        targetSlug: "options-lab",
        reason: "Supplies live SPY Net GEX, VEX/CEX, VIX9D/VIX, and ^COR1M driving Band 1 and Band 6 tripwires.",
      },
      {
        pageName: "Opportunities (/trade-ideas-2)",
        liveHref: "/trade-ideas-2",
        targetSlug: "trade-ideas",
        reason: "Cross-compares S8 Capital Flows & PFE ideas beside all 11 other autonomous trade scanners.",
      },
      {
        pageName: "Stock Desk (/stock-xray)",
        liveHref: "/stock-xray",
        targetSlug: "stock-xray",
        reason: "Opens any Band 5 Super-Node or Crowded Exit for full 8-module forensic solvency & options verification.",
      },
    ],
  },

  "trade-ideas": {
    slug: "trade-ideas",
    shortTitle: "Opportunities",
    title: "Opportunities (/trade-ideas-2): Finding Vetted Trades Across 12 Autonomous Scanners",
    liveHref: "/trade-ideas-2",
    oneMinuteSummary:
      "Instead of staring at 5,000 tickers guessing what to buy, this page runs 12 specialized hunting engines (S1–S8 for 1–3 month swings, L1–L4 for 6–12 month investments and spin-offs) and passes every idea through hard quality gates, live macro alignment, and IBKR short-borrow safety checks.",
    primaryDecision:
      "Surface a short list of high-conviction long, short, commodity, futures, and ETF-flow-driven setups ready to inspect in Stock Desk and size in Risk Ledger.",
    diagramCaption:
      "All 12 scanners (including S8 Capital Flows & PFE) run independently so one slow feed never blanks the page. Every idea is filtered by Hard Gates, Macro Regime, IBKR Borrow Fees, and Options Pairing before displaying in the 6 tabs.",
    sections: [
      {
        title: "Tabs 1 & 2 · Short-Horizon (S1–S7) & Long-Horizon (L1, L2, L4) Scanners",
        plainEnglish:
          "Separates 1–3 month tactical swings from 6–12 month structural themes so your holding period always matches the underlying signal.",
        items: [
          {
            name: "S1 Coiled Springs, S2 CFTC COT Extremes & S3 Bubble Shorts",
            formula: "S1: Bollinger/ATR compression ratio  |  S2: CFTC Speculator Net % of Open Interest (3-Year Percentile)  |  S3: Distance above 200DMA + parabolic return Z-score",
            meaning:
              "S1 hunts tightly compressed setups storing energy for a breakout. S2 tracks crowded futures bets where speculators are all leaning the same way. S3 flags vertical blow-offs disconnected from fundamentals.",
            thresholds:
              "S2 COT: ≥ 90th pctile = crowded bullish (reversal watch) | ≤ 10th pctile = washed-out bearish (squeeze/bottom watch). S3 Bubble: parabolic stretch Z ≥ +2.5σ.",
            whenRising:
              "Rising COT crowding past the 90th pctile means weak-handed buyers are running out of cash to push higher. Rising Bubble Z warns of unstable euphoria.",
            whenFalling:
              "Compression falling into tight bands (S1) signals coiled energy ready to break. Falling COT below the 10th pctile shows bearish capitulation fuel for rebounds.",
            action:
              "Use S1/S2 for defined-risk swings with tight stops. Only express S3 bubble shorts via capped Put Debit Spreads — never naked short shares.",
          },
          {
            name: "S5 Cross-Asset Gaps, S6 CTA Trend×Carry & S7 EPS Revisions",
            formula: "S5: PCA Residual Z = (Actual − Predicted) ÷ Residual StdDev  |  S6: 0.6 × Multi-Horizon Trend + 0.4 × Annualized Roll/Carry  |  S7: Net FY1 EPS Revision Breadth % (30D & 90D Upgrades − Downgrades)",
            meaning:
              "S5 hunts ≥ 1.5σ macro fair-value mispricings. S6 tracks systematic futures trend + yield across 12 IBKR micro contracts. S7 follows stocks where Wall Street analysts are actively raising or cutting next-year profit forecasts.",
            thresholds:
              "S5 Gap: |Z| ≥ 1.5σ with strong macro R² | S6 CTA: positive = Trend Long, negative = Trend Short | S7 Revisions: strongly positive breadth = earnings tailwind.",
            whenRising:
              "Rising S7 EPS revision breadth means analysts are forced to chase business momentum higher — one of the strongest equity alpha factors over 1–6 months.",
            whenFalling:
              "Falling EPS revisions mean earnings expectations are rolling over, often dragging valuations lower even before headline misses occur.",
            action:
              "Highest-probability swings line up when trend (S6) and analyst EPS revisions (S7) point in the same direction as the active Macro Quad.",
          },
          {
            name: "L1 Capital Cycle + Insiders, L2 Countries & L4 Commodities",
            formula: "L1: Industry CapEx ÷ Depreciation + 90D SEC Form 4 Code-P Insider Buys  |  L2: Country CLI + Policy Cycle + Terms-of-Trade  |  L4: Multi-year Base Breakout + Futures Roll Yield",
            meaning:
              "Classic supply-starvation investing: when an industry refuses to build new factories for years (low CapEx) and company executives start buying shares with personal cash, rising demand hits tight supply and profits explode.",
            thresholds:
              "Low CapEx/Depreciation (< ~1.0x) paired with open-market Form 4 Code-P cluster buys confirms supply discipline + insider conviction. Positive roll yield = backwardated tight commodity supply.",
            whenRising:
              "Rising Form 4 open-market buys or backwardated commodity roll yield confirm tight physical supply and rising real-world pricing power.",
            whenFalling:
              "Surging industry CapEx spending warns of future oversupply and falling margins 12–24 months down the road.",
            action:
              "Hold L1, L2, and L4 winners as 6–12 month core swing positions using shares or 80Δ LEAPS sized cleanly inside your 1.0% NAV stop rule.",
          },
        ],
        howGroupWorksTogether:
          "Short-horizon scanners (S1–S7) capture timing, positioning extremes, futures trends, and analyst upgrades, while long-horizon scanners (L1, L2, L4) anchor you to multi-quarter supply shortages and macro country cycles.",
        wholeCardOutcome:
          "Delivers separate, cleanly ranked short-horizon (1–3M) and long-horizon (6–12M) trade lists so you never accidentally trade a 2-week mean-reversion signal with a 1-year holding mindset.",
      },
      {
        title: "Tabs 3 & 4 · L3 Spin-Offs & S4 Supply-Chain Bottlenecks",
        plainEnglish:
          "Two specialized research desks designed to find hidden structural mispricings that generic stock screeners completely miss.",
        items: [
          {
            name: "L3 SEC Form 10 Spin-Offs & Anchored VWAP",
            formula: "Anchored VWAP = Σ(Typical Price × Volume) ÷ Σ(Volume)  anchored to Day 1 of spin-off separation  —  Stages: WATCH → FORCED_SELLING → FLASHING_ALARM.",
            meaning:
              "When a giant company spins off a smaller subsidiary, huge index funds are forced by rulebooks to blindly dump the tiny new stock regardless of value. Once that blind selling ends, the cheap business often re-rates sharply higher.",
            thresholds:
              "FLASHING_ALARM fires when forced selling exhausts, price reclaims its Day-1 Anchored VWAP, and fundamental/insider catalysts line up.",
            whenRising:
              "Price rising back above Anchored VWAP on cooling selling volume confirms the majority of forced index sellers are now underwater or finished.",
            whenFalling:
              "Price grinding below Anchored VWAP during FORCED_SELLING means passive dumpers are still supplying shares — stay patient and don't catch the falling knife early.",
            action:
              "Wait for FLASHING_ALARM above Anchored VWAP (ideally with insider buying), then scale in using the post-spin low as your hard invalidation stop.",
          },
          {
            name: "S4 Supply-Chain Bottleneck Composite & 10-Q Text Diff",
            formula: "Composite = BEA Input-Output Industry Linkages + FRED Capacity/Freight Gauges + ISM/GDELT News Surge + QoQ SEC 10-Q Shortage/Pricing-Power Keyword Delta.",
            meaning:
              "Combines official US supply-chain maps, economic capacity data, news flow, and quarter-over-quarter changes in management's own SEC 10-Q wording to catch industries gaining rare pricing power from real physical bottlenecks.",
            thresholds:
              "Higher composite scores indicate tightening physical/input capacity alongside accelerating mentions of lead times, backlog, or price increases in official filings.",
            whenRising:
              "Rising bottleneck scores mean suppliers have strong leverage to raise prices and expand gross margins even during sluggish macro growth.",
            whenFalling:
              "Falling scores indicate supply chains normalizing, backlogs clearing, and excess pricing power fading back toward competition.",
            action:
              "Click the built-in Finviz basket link next to every supplier list to compare relative chart strength across the whole bottleneck group at once.",
          },
        ],
        howGroupWorksTogether:
          "L3 isolates mechanical forced-selling bottoms from corporate separations, while S4 finds real-world pricing power from physical industry bottlenecks verified directly in SEC 10-Q text diffs.",
        wholeCardOutcome:
          "Outputs high-edge idiosyncratic long baskets (post-spin-off bargains and bottleneck suppliers) that often move independently of the broad S&P 500.",
      },
      {
        title: "Tab 6 · Institutional Capital Flows, 14-ETF Options Pairing & Super-Nodes (S8)",
        plainEnglish:
          "Follows the actual money pumping through 78 institutional ETFs (including 3x leveraged/inverse funds) down into individual 'Super-Node' stocks — then checks the options market to verify if you are early or late.",
        items: [
          {
            name: "14-ETF Options × Flow Pairing Matrix",
            formula: "Pairs 20D ETF Flow Z-Score + 30D IV Percentile + 25Δ Put/Call Skew + 20D Spot-Vol Correlation into 4 exact regime tags.",
            meaning:
              "Money flows alone don't tell you if you're early or chasing the top. Pairing ETF inflows/outflows with live options pricing reveals whether smart money is quietly sneaking in or dangerously crowded.",
            thresholds:
              "STEALTH_ACCUMULATION: Strong inflows + calm IV + flattening skew | CROWDED_EXHAUSTION: flow_z_20d ≥ +2.2 + IV pctile ≥ 75% + Spot-Vol > 0 | FORCED_DISTRIBUTION: Outflows + rising put skew | HEDGED_CAPITULATION: Panic outflows + extreme IV.",
            whenRising:
              "An ETF shifting from STEALTH_ACCUMULATION toward CROWDED_EXHAUSTION warns the easy institutional tailwind is maturing into speculative call-chasing.",
            whenFalling:
              "An ETF shifting from FORCED_DISTRIBUTION into HEDGED_CAPITULATION tells you panic selling is peaking — setting up high-reward rebound watches.",
            action:
              "Buy STEALTH_ACCUMULATION on dips; trim or cap CROWDED_EXHAUSTION; watch HEDGED_CAPITULATION for snapback entries once VIX9D/VIX drops below 0.94.",
          },
          {
            name: "PFE_5d (% of ADV — Passive Flow Effect)",
            formula: "PFE_5d = [Σ (Weight_i,e ÷ 100 × 5D Dollar Flow_e)] ÷ (5 × 20D Avg Daily Dollar Volume_i) × 100  [in % of normal trading volume]",
            meaning:
              "Measures how big recent ETF buying or selling IS compared to how much a single stock normally trades in 5 days. A giant ETF inflow pushes a medium-liquidity stock far harder than a mega-cap.",
            thresholds:
              "≥ +2.0% ADV = Strong passive institutional buying tailwind | −2.0% to +2.0% = Mild/normal flow | ≤ −2.0% ADV = Heavy forced passive liquidation headwind.",
            whenRising:
              "Increasing positive PFE means automatic ETF creations are absorbing a meaningful slice of daily trading volume, lifting bids underneath the stock.",
            whenFalling:
              "Deeply negative PFE warns passive funds are forced to dump shares regardless of valuation — fighting it early is painful.",
            action:
              "Prioritize stocks with strong positive PFE_5d backed by healthy fundamentals and calm options pricing.",
          },
          {
            name: "Crowd Ratio (% Free Float) & Super-Node Flag",
            formula: "Crowd Ratio = [Σ (Weight_i,e ÷ 100 × AUM_e)] ÷ Free Float Market Cap_i × 100  [in %]",
            meaning:
              "Shows how much of a stock's publicly tradable shares are locked inside tracked ETFs. 'Super-Nodes' sit heavily inside multiple ETFs at once, making them behave like leveraged amplifiers of ETF inflows and outflows.",
            thresholds:
              "SUPER-NODE flagged when: held by ≥ 3 ETFs at ≥ 2.0% weight each OR Crowd Ratio ≥ 20% across ≥ 2 sleeves.",
            whenRising:
              "High crowding acts as rocket fuel on the way up during Passive Growth Grind — everyone buys the same basket, forcing ETFs to keep bidding up the same names.",
            whenFalling:
              "During Forced Safety Stampede, high Crowd Ratio becomes a trapdoor: redemptions across 3–5 ETFs simultaneously hammer the exact same Super-Node stock.",
            action:
              "Ride Super-Nodes aggressively during calm/rising ETF inflows; cut them fast when their parent ETFs flip into FORCED_DISTRIBUTION.",
          },
          {
            name: "IV Dispersion vs. Primary Sector ETF",
            formula: "IV Dispersion = Stock 30D ATM IV − Primary Sector ETF 30D ATM IV  [in volatility points]",
            meaning:
              "Compares how expensive a single stock's options are relative to the sector ETF that owns it. Finds rare spots where the stock has huge flow momentum, but its options haven't been bid up yet.",
            thresholds:
              "< +8.0 vol pts = Cheap single-stock convexity (options bargain) | +8.0 to +25.0 pts = Fair/normal | > +25.0 vol pts = Expensive single-stock vol (earnings/hype priced in).",
            whenRising:
              "Stock volatility is getting expensive relative to its sector — option buyers risk paying up right before IV crushes lower.",
            whenFalling:
              "Stock options are priced nearly as cheaply as a diversified ETF — giving asymmetric leveraged upside with capped risk.",
            action:
              "< +8 pts + positive PFE: buy 45–90 DTE Bull Call Spreads or 80Δ LEAPS. > +25 pts: buy plain shares instead, or sell defined-risk put spreads if VRP Z > +1.0 & CB GREEN.",
          },
        ],
        howGroupWorksTogether:
          "First, the 14-ETF Pairing Matrix identifies which sector/theme sleeves have healthy STEALTH_ACCUMULATION (not CROWDED_EXHAUSTION). Next, PFE_5d and Crowd Ratio locate the exact Super-Node stocks absorbing the biggest share of that flow. Finally, IV Dispersion tells you whether to express the trade with cheap options or plain shares.",
        wholeCardOutcome:
          "Produces your highest-precision institutional flow trades (S8 Capital Flows & PFE) with exact structure recommendations — and automatically logs any S8 idea scoring ≥ 75 directly into Risk Ledger to prove real forward T+5/T+20/T+60 performance.",
      },
      {
        title: "Hard Quality Gates & Live IBKR Short-Borrow Squeeze Shield",
        plainEnglish:
          "Protects you from the #1 blow-up risk in retail trading: shorting heavily crowded stocks that suddenly rocket upward in a violent short squeeze.",
        items: [
          {
            name: "Live IBKR Short Borrow Fee & HTB Block",
            formula: "Annualized Borrow Fee (%) pulled live from interactivebrokers.com/usa.txt  +  available shortable share float check.",
            meaning:
              "When too many traders try to short the same stock, lenders charge sky-high annual interest fees to lend shares. Expensive borrow = dangerously crowded short.",
            thresholds:
              "< 1.0% = Easy Borrow (safe) | 1.0% – 5.0% = Normal | ≥ 5.0% = Hard-to-Borrow (HTB Caution) | ≥ 10.0% = Blocks ALL S8 Capital Flows shorts | ≥ 15.0% = Blocks ALL short scanners (CROWDED_SHORT_SQUEEZE_RISK).",
            whenRising:
              "Shares are drying up and borrow costs are exploding — even slightly less-bad news can ignite a brutal short-covering squeeze.",
            whenFalling:
              "Healthy share availability and falling fees mean shorting is orderly and won't bleed you dry with carry costs.",
            action:
              "If a short displays SHORT_BLOCKED_HTB or CROWDED_SHORT_SQUEEZE_RISK, NEVER short shares. Either skip it completely or use small, strictly defined-risk Put Debit Spreads.",
          },
        ],
        howGroupWorksTogether:
          "Every single scanner (S1–S8, L1–L4) passes through Clock A Macro Regime rules AND this live IBKR Short-Borrow Gate before reaching your screen — stripping out structurally dangerous setups automatically.",
        wholeCardOutcome:
          "Filters out high-squeeze-risk traps and guarantees that every short idea surfaced to your screen is borrowable at sensible cost (or explicitly flagged as option-spread-only).",
      },
    ],
    scenarios: [
      {
        trigger: "An ETF flips to STEALTH_ACCUMULATION while a top Super-Node has PFE_5d ≥ +2% & IV Dispersion < +8 pts",
        whatItMeans:
          "Institutional money is quietly flowing in before option traders price up volatility on the underlying leader.",
        nextMove:
          "Open the leader in Stock Desk (/stock-xray) to verify clean solvency; if solid, enter via 45–90 DTE Bull Call Spread or 80Δ LEAPS.",
      },
      {
        trigger: "An ETF hits CROWDED_EXHAUSTION (flow_z_20d ≥ +2.2, IV pctile ≥ 75%, Spot-Vol > 0)",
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
        trigger: "A high-conviction short candidate shows IBKR Borrow Fee ≥ 10% (or ≥ 15%)",
        whatItMeans:
          "Shares are hard to borrow and heavily crowded — a single positive headline can trigger a brutal short squeeze.",
        nextMove:
          "Walk away from shorting shares. Only consider small, defined-risk Put Debit Spreads if macro confirmation is overwhelming.",
      },
      {
        trigger: "Spin-off moves from FORCED_SELLING to FLASHING_ALARM above Anchored VWAP",
        whatItMeans:
          "Forced index-deletion selling has exhausted itself and smart money / insiders are stepping in.",
        nextMove:
          "Scale into shares using the post-spin low as your hard invalidation stop (max 1.0% NAV risk).",
      },
    ],
    checklist: [
      "Check the top Macro Regime ribbon first — never fight a RED Circuit Breaker.",
      "Open the Capital Flows & Super-Nodes tab to see which ETF sleeves show STEALTH_ACCUMULATION vs. CROWDED_EXHAUSTION.",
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
        title: "Header & Modules 1–2 · Live Positioning, ETF Footprint & News Reaction",
        plainEnglish:
          "Checks WHO owns the stock, whether insiders are risking their own money, how crowded ETFs are, and whether price is obeying or ignoring recent headlines.",
        items: [
          {
            name: "Form 4 Insider Net Flow, 10-Q Bottleneck Diff & IBKR Borrow Fee",
            formula: "Insider Net = 90D Open-Market Buys (Code P) − Sales (Code S)  |  10-Q Diff = QoQ change in shortage/pricing-power text  |  IBKR Borrow Fee = Annualized % fee from live usa.txt",
            meaning:
              "Executives sell stock for many personal reasons (taxes, houses), but they generally buy open-market shares with their own cash for only ONE reason — they believe it is undervalued. Pairing that with live IBKR borrow costs prevents short-squeeze traps.",
            thresholds:
              "Borrow Fee: < 1% Easy | ≥ 5% HTB Caution | ≥ 10% Blocks S8 shorts | ≥ 15% CROWDED_SHORT_SQUEEZE_RISK (all shorts blocked). Cluster Code-P buys confirm insider alignment.",
            whenRising:
              "Rising Code-P insider buying and accelerating 10-Q pricing-power language signal growing internal conviction. Rising borrow fees warn shorts are crowding in.",
            whenFalling:
              "Heavy insider selling alone isn't always fatal, but paired with weakening fundamentals or rising borrow fees it raises downside/volatility risk.",
            action:
              "Highest-conviction longs stack Code-P insider buys + positive EPS revisions + clean balance sheet. Never short a stock with borrow fee ≥ 10%.",
          },
          {
            name: "Stock-Level ETF Footprint (PFE_5d, Crowd Ratio & IV Dispersion)",
            formula: "PFE_5d = (Σ Weight × 5D Flow) ÷ (5 × 20D ADV)  |  Crowd = (Σ Weight × AUM) ÷ Free Float  |  IV Dispersion = Stock 30D ATM IV − Sector ETF 30D ATM IV",
            meaning:
              "Shows the exact ETFs owning this stock, how hard passive ETF buying/selling is pushing it around, and whether its single-stock options are cheap or expensive compared to its home sector.",
            thresholds:
              "Super-Node = ≥ 3 ETFs at ≥ 2% weight OR Crowd ≥ 20% | IV Dispersion < +8 pts = Cheap options | > +25 pts = Expensive options.",
            whenRising:
              "Rising PFE_5d provides passive buying lift; rising IV Dispersion (> +25 pts) warns options are getting pricey ahead of earnings or hype.",
            whenFalling:
              "Negative PFE_5d warns ETF redemptions are dumping shares; falling IV Dispersion (< +8 pts) opens cheap call-spread/LEAPS bargains.",
            action:
              "Positive PFE + IV Dispersion < +8 pts → Bull Call Spread / 80Δ LEAPS. IV Dispersion > +25 pts → plain shares (or short put spread if CB GREEN & VRP Z > +1.0).",
          },
          {
            name: "Module 2 · 2-Week Hot News vs. Price Reaction",
            formula: "Qualitative/event mapping of 14-day headlines directly onto daily return bars and volume.",
            meaning:
              "In real markets, HOW a stock reacts to news matters far more than the headline itself. Strong news that can't lift a stock exposes hidden institutional selling.",
            thresholds:
              "No fixed number — read the divergence: Good News + Falling Price = Distribution warning | Bad News + Holding/Rising Price = Seller Exhaustion.",
            whenRising:
              "Stock rallying smoothly on news (or shrugging off bad headlines) shows buyers are absorbing supply aggressively.",
            whenFalling:
              "Stock sinking immediately after upbeat news reveals big funds are using liquidity to exit.",
            action:
              "Be cautious entering longs if great news gets sold repeatedly; perk up when bad news stops pushing price lower near a Put Wall.",
          },
        ],
        howGroupWorksTogether:
          "Module 1 shows who is behind the stock (insiders, ETFs, short-sellers) and how expensive its options are, while Module 2 shows how the price reacts when fresh news hits. Together they tell you if you are fighting institutional distribution or riding genuine accumulation.",
        wholeCardOutcome:
          "Answers your first two gating questions: (1) Is positioning clean (not overcrowded short or exhausted long)? and (2) Are shares or options the smarter vehicle today?",
      },
      {
        title: "Modules 3–4 · Executive Quality Scorecard & 12-Quarter Forensic Financial Walk",
        plainEnglish:
          "Looks inside 3 full years of audited SEC filings to verify whether reported profits are real cash sitting in the bank — or paper accounting tricks hiding rising debt and stock dilution.",
        items: [
          {
            name: "Sloan Accrual Ratio & True FCF Conversion",
            formula: "Sloan Accruals (%) = (GAAP Net Income − Operating Cash Flow) ÷ Total Assets × 100  |  FCF Conversion (%) = (Free Cash Flow ÷ Net Income) × 100",
            meaning:
              "Checks the honesty of a company's earnings. Real businesses collect cash from customers that matches or beats reported profits. Lower Sloan Accruals and higher FCF Conversion mean 'clean, bankable earnings.'",
            thresholds:
              "Sloan ≤ +2.0% AND FCF Conv ≥ 75% = High Cash Quality (Green) | Sloan > +5.0% OR FCF Conv < 50% = Accounting / Receivable / SBC Dilution Warning (Amber/Red).",
            whenRising:
              "Rising Sloan Accruals (> +5%) means paper earnings are growing faster than real cash — often from piling up unpaid invoices, bloated inventory, or aggressive accounting.",
            whenFalling:
              "Falling/negative Sloan Accruals and rising FCF Conversion mean cash is pouring into the bank faster than headline EPS suggests — classic quality-compounder fuel.",
            action:
              "Avoid chasing rallies in stocks with Sloan > +5% and FCF Conv < 50%, especially into earnings. Reward high cash converters during tough macro Quads.",
          },
          {
            name: "Annualized ROIC (%) — Return on Invested Capital",
            formula: "Ann. ROIC (%) = (Quarterly Operating Income × 4 × 0.79) ÷ (Total Equity + Total Debt − Cash)  [21% statutory tax assumed; capped to −100% to +200% to prevent distorted tiny-denominator spikes]",
            meaning:
              "Measures how much after-tax operating profit a company earns for every dollar of real capital tied up in the business. High ROIC is the purest mathematical fingerprint of a durable moat.",
            thresholds:
              "≥ 15% = High-moat compounder | 8% – 15% = Solid / average business | < 8% = Struggling to beat cost of capital (destroys shareholder value when growing slowly).",
            whenRising:
              "Rising ROIC shows improving pricing power, better asset efficiency, or operating leverage kicking in — Wall Street usually awards higher P/E multiples.",
            whenFalling:
              "Falling ROIC warns competition is eating away margins or management is making expensive, low-return acquisitions.",
            action:
              "Anchor your long-term compounding holdings in businesses sustaining ROIC ≥ 15% with steady or expanding gross margins.",
          },
          {
            name: "Quick Ratio & Net Cash / Net Debt Solvency",
            formula: "Quick Ratio = (Cash + Accounts Receivable) ÷ Current Liabilities  |  Net Cash / (Debt) = Cash & Equivalents − Total Debt",
            meaning:
              "The bankruptcy and rate-shock stress test. Quick Ratio checks if the company can pay all bills due within 12 months WITHOUT having to panic-sell inventory. Net Cash vs. Net Debt shows who owns the balance sheet: shareholders or bondholders.",
            thresholds:
              "Quick Ratio ≥ 1.0x = Immediate liquidity covers short-term bills | Net Cash > 0 = Fortress Balance Sheet | Net Debt > 0 = Leveraged (sensitive to high interest rates).",
            whenRising:
              "Building Net Cash and Quick Ratio above 1.0x lowers refinancing risk, lets companies buy back shares during downturns, and earns extra interest income on cash.",
            whenFalling:
              "Slipping below 1.0x Quick Ratio or sinking deeper into Net Debt increases dilution/refinancing danger when interest rates stay elevated (Quad 3 / rising DFII10).",
            action:
              "In higher-for-longer or RED Circuit Breaker regimes, favor Net Cash fortresses and cut position size on heavily leveraged Net Debt firms.",
          },
        ],
        howGroupWorksTogether:
          "ROIC measures business quality, Sloan Accruals & FCF Conversion verify whether those profits are actually turning into cash, and Quick Ratio + Net Cash/Debt confirm the balance sheet can survive a recession or credit crunch without diluting shareholders.",
        wholeCardOutcome:
          "Feeds the Module 3 Green/Amber/Red Executive Scorecard, deciding whether a stock is investment-grade durable (eligible for core swing/compounding size) or a fragile trading-only vehicle requiring tight stops.",
      },
      {
        title: "Modules 5–6 · Hedgeye 3 Pods, Peer Multiples & Macro Transmission",
        plainEnglish:
          "Checks whether the business is speeding up or slowing down relative to its closest competitors — and stress-tests how much macro headwinds could compress its valuation.",
        items: [
          {
            name: "Hedgeye 3 Pods (Revenue RoC, Margins, Capital Allocation)",
            formula: "Pod 1: YoY/QoQ Revenue Growth Acceleration  |  Pod 2: Gross & Operating Margin Δ (bps)  |  Pod 3: ROIC vs. WACC + Reinvestment/Buyback Mix",
            meaning:
              "Wall Street prices stocks on RATE OF CHANGE (acceleration vs. deceleration). A great company slowing from 40% to 20% growth often gets punished, while a dull company accelerating from 2% to 12% rallies hard.",
            thresholds:
              "Best Long setup: Pod 1 accelerating ↑ + Pod 2 expanding ↑ + Pod 3 value-creative (ROIC > WACC). Avoid decelerating Pod 1 + compressing Pod 2.",
            whenRising:
              "Simultaneously accelerating sales and widening margins create explosive earnings beats that drive institutional upgrades.",
            whenFalling:
              "Decelerating sales growth with shrinking margins compresses BOTH earnings estimates and the valuation multiple at the same time (double hit).",
            action:
              "Verify Pods 1 and 2 are accelerating (or clearly troughing) before sizing up multi-quarter longs.",
          },
          {
            name: "Peer Multiples (EV/EBITDA, P/E, FCF Yield) & Macro Stress Matrix",
            formula: "EV = Market Cap + Total Debt − Cash  |  FCF Yield (%) = Free Cash Flow ÷ Market Cap × 100",
            meaning:
              "Keeps you from paying Ferrari prices for a sedan. Comparing EV/EBITDA, P/E, and FCF Yield directly against industry peers reveals whether optimism is already baked in, while the Macro Matrix tests sensitivity to real yields (DFII10) and slowdowns.",
            thresholds:
              "Relative comparison vs. direct peer median (e.g., high FCF Yield + lower EV/EBITDA with superior ROIC/margins = valuation cushion).",
            whenRising:
              "Rising multiples above peer norms leave very little room for error — even a minor earnings miss triggers sharp drops.",
            whenFalling:
              "Expanding FCF Yield and discounted multiples offer margin of safety once macro headwinds stabilize.",
            action:
              "Before buying, pre-write one clear Bear Vulnerability from Module 6 that would force you to exit if it comes true.",
          },
        ],
        howGroupWorksTogether:
          "Module 5 benchmarks operational momentum and valuation fairness against direct competitors, while Module 6 tests how active Macro Quads and real-yield shifts (DFII10) could re-rate that multiple.",
        wholeCardOutcome:
          "Determines if the stock's current price offers a favorable reward-to-risk ratio versus peers — separating undervalued compounders from priced-for-perfection traps.",
      },
      {
        title: "Modules 7–8 · Live Single-Stock Options Surface, 15D Range & Forensic Dossier",
        plainEnglish:
          "Turns live single-stock option chains into concrete stop-loss floors, profit ceilings, and a final plain-English research memo.",
        items: [
          {
            name: "Single-Stock Net GEX, Put/Call Walls & Liquidity-Guarded 25Δ Skew",
            formula: "Net GEX = Σ [(Call OI×Γ − Put OI×Γ) × 100 × Spot² × 0.01] ÷ 1e6  |  25Δ Skew = IV(25Δ Put) − IV(25Δ Call)  [liquidity-guarded to withhold thin-chain noise]",
            meaning:
              "Identifies the exact strikes where options dealers sit as floor (Put Wall) and ceiling (Call Wall) on this specific ticker, plus whether institutions are aggressively paying up for downside puts or upside calls. Thinly traded chains are automatically suppressed so bad quotes never mislead you.",
            thresholds:
              "25Δ Skew ≤ +4 pts = Bullish/flat | +5 to +8+ pts = Steep downside protection bid. Put Wall = near-term structural support; Call Wall = resistance.",
            whenRising:
              "Rising 25Δ Skew signals growing hedging demand for downside surprises; rising Net GEX dampens sudden stock swings.",
            whenFalling:
              "Flattening/negative skew shows call-side demand dominating; falling Net GEX lets post-catalyst moves run farther.",
            action:
              "Use Put Wall to place intelligent stops and Call Wall to scale partial profits. Run the ±5%/±10% Shock Simulator before sizing options.",
          },
          {
            name: "VAMS Stop & 15D Probable Range Corridor",
            formula: "15D Probable Range = Spot ± (1.2816 × Spot × Annualized IV/RV × √(15 ÷ 252))  [the ~80% statistical price corridor over 15 trading days]",
            meaning:
              "Uses live volatility (adjusted for normal trading days) to draw the realistic upper and lower walls where the stock has roughly an 80% statistical chance of staying over the next 3 weeks.",
            thresholds:
              "1.2816σ = 80% two-sided corridor (10% chance above top band, 10% chance below bottom band under normal distribution).",
            whenRising:
              "Higher volatility widens the 15D corridor — meaning normal daily noise is bigger, so your stop must sit wider and your share count must be smaller to hold risk at 1.0% NAV.",
            whenFalling:
              "Tightening volatility narrows the corridor — letting you place cleaner, closer invalidation stops with larger precision share counts (still capped at 1.0% NAV risk).",
            action:
              "Anchor swing targets inside/near the upper band and Put-Wall stops outside normal daily noise. Never set a razor-tight stop inside normal 15D noise.",
          },
          {
            name: "Module 8 · Multi-Horizon Dossier & SEC S-K Item 401(f) Audit",
            formula: "Structured synthesis: Option 1 (Concise Brief) / Option 2 (4-Section Deep Dive) + SEC S-K Item 401(f) executive legal/bankruptcy/regulatory check.",
            meaning:
              "Pulls every quantitative module together into one clear plain-English memo while verifying executives don't have red-flag legal, fraud, or bankruptcy histories disclosed in official SEC filings.",
            thresholds:
              "Clean Item 401(f) check = Governance clear | Any flagged enforcement/bankruptcy event = Governance penalty requiring manual reading before investing.",
            whenRising:
              "N/A — binary/categorical governance and thesis scorecard confirming alignment across 1W–3M, 3M–12M, and 1Y–3Y horizons.",
            whenFalling:
              "N/A — check for newly filed regulatory actions or executive departures that break the original investment thesis.",
            action:
              "Confirm a clean Item 401(f) check before committing meaningful capital to multi-year compounders.",
          },
        ],
        howGroupWorksTogether:
          "Live options walls (Put/Call Wall, Net GEX) combine with the statistical 15D Probable Range to map realistic price boundaries, while Module 8 fuses positioning, financials, peers, macro, and legal checks into one readable memo.",
        wholeCardOutcome:
          "Locks in your final ticker verdict (GO / WAIT / HEDGE / AVOID), recommended vehicle (shares vs. defined-risk options), exact VAMS stop and target corridor, and enables the 1-click '+ Log to Risk Ledger' button inside Module 1.",
      },
    ],
    scenarios: [
      {
        trigger: "GAAP earnings jump, but FCF falls and Sloan Accruals exceed +5.0% (FCF Conv < 50%)",
        whatItMeans:
          "Paper profits are running ahead of real cash collection (often receivables build-up, inventory stuffing, or heavy stock-based compensation).",
        nextMove:
          "Treat as an earnings-quality yellow/red flag. Avoid chasing rallies and consider trimming existing longs before the next earnings report.",
      },
      {
        trigger: "Positive PFE_5d with IV Dispersion < +8 pts (vs. > +25 pts)",
        whatItMeans:
          "Below +8 pts = single-stock options are cheap relative to its sector ETF. Above +25 pts = options are expensive (often near earnings or hype).",
        nextMove:
          "< +8 pts: favor Bull Call Spreads / 80Δ LEAPS. > +25 pts: buy plain shares instead, or sell defined-risk put spreads if CB is GREEN.",
      },
      {
        trigger: "Solvency Matrix shows Net Debt / Leveraged & Quick Ratio < 1.0x during Quad 3 (rising real yields)",
        whatItMeans:
          "Refinancing debt becomes costlier and short-term cash buffer is thin, squeezing future cash flows and multiples.",
        nextMove:
          "Check debt maturities closely. Keep size smaller than Net Cash peers during higher-for-longer rate regimes.",
      },
      {
        trigger: "Form 4 Code-P cluster buys align with accelerating 10-Q bottleneck language & ROIC ≥ 15%",
        whatItMeans:
          "Insiders are risking personal money inside a high-moat business just as industry pricing power tightens.",
        nextMove:
          "High-conviction accumulation setup — buy pullbacks toward the Put Wall or 15D Probable Range lower band.",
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
      "Scan Module 1 (Insiders, IBKR Borrow Fee, ETF Footprint & IV Dispersion) and Module 2 (news reaction vs. price).",
      "Verify Module 4: Sloan Accruals ≤ +2%, FCF Conv ≥ 75%, Ann. ROIC ≥ 15%, Quick Ratio ≥ 1.0x, and Net Cash/Debt status.",
      "Compare Module 5 valuation against direct peers, then check Module 7 for Put/Call Walls, 15D Range, and liquidity-guarded 25Δ Skew.",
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
      "Great ideas still blow up accounts without sizing rules. This page is your discipline desk: type in your real account size (NAV), and it automatically calculates exact dollars for safe T-Bills vs. core investing, caps every single trade at 1.0% max loss, watches sector concentration and IBKR margin limits, and tracks your real T+5, T+20, and T+60 win rate — zero fake backtests.",
    primaryDecision:
      "Calculate exact share/contract sizes so no single mistake hurts your account by more than 1%, prevent hidden cluster overload, and prove empirically which strategies actually make you money.",
    diagramCaption:
      "Start with your real NAV on the left. Clock A automatically sets the KISS-Lite vs. SGOV T-Bill Barbell, 3 hard risk caps guard every trade, and the append-only Signal Ledger measures real realized outcomes over 5, 20, and 60 days.",
    sections: [
      {
        title: "NAV Scaling & Clock A T-Bill Collateral Barbell",
        plainEnglish:
          "Translates macro regime percentages into exact dollar balances for YOUR real account while earning steady Treasury yield on idle margin collateral.",
        items: [
          {
            name: "Sizing NAV ($) & Clock A Barbell Split",
            formula: "Core Target ($) = NAV × Core%  |  T-Bills Target ($) = NAV × T-Bill%  —  Core = VT (global stocks) + GLDM (gold), strictly 0% crypto; T-Bills = SGOV / USFR.",
            meaning:
              "Removes guesswork from portfolio defense. Instead of leaving idle cash earning zero, your defensive slice sits inside ultra-short US T-Bills (SGOV/USFR) that pay interest and double as IBKR margin collateral.",
            thresholds:
              "GREEN (0 CB triggers): 55% Core / 45% T-Bills | AMBER (1 trigger): 35% Core / 65% T-Bills | RED (≥ 2 triggers): 10% Core / 90% T-Bills. Strictly 0% crypto.",
            whenRising:
              "When NAV grows, dollar risk budgets scale up proportionally while keeping percentage safety identical. When Clock A worsens (GREEN → RED), T-Bill % rises automatically to protect capital.",
            whenFalling:
              "During drawdowns, shrinking NAV automatically trims dollar risk sizes so losing streaks shrink geometrically instead of spiraling out of control.",
            action:
              "Update your actual IBKR account equity once a month and click Scale. Keep your core vs. SGOV/USFR balance aligned within a few percent of the live Clock A split.",
          },
        ],
        howGroupWorksTogether:
          "Your real-world NAV multiplies directly by the live Clock A Circuit Breaker percentages from Macro Command, keeping portfolio defense completely dynamic with zero emotional override.",
        wholeCardOutcome:
          "Locks in your exact dollar allocation between idle wealth compounding (VT/GLDM) and yielding crisis-ready collateral (SGOV/USFR) — plus your exact 1% dollar risk unit for every trade idea.",
      },
      {
        title: "The Three Hard Survival Caps",
        plainEnglish:
          "Three simple mathematical seatbelts engineered to make it nearly impossible for one bad call, one sector crash, or one volatility spike to cripple your account.",
        items: [
          {
            name: "1.0% NAV Per-Trade Stop-Loss Sizing",
            formula: "Max Dollar Loss ($) = NAV × 0.01  |  Position Size (Shares) = (NAV × 0.01) ÷ |Entry Price − Stop Price|",
            meaning:
              "Forces every trade — calm utility or volatile biotech — to carry the exact same worst-case account hit if stopped out. Wide stops automatically buy fewer shares; tight stops buy more shares, keeping risk flat at 1%.",
            thresholds:
              "1.0% NAV hard ceiling per trade (e.g., max $1,000 loss on a $100,000 account; max $250 loss on a $25,000 account).",
            whenRising:
              "If distance to your stop-loss (|Entry − Stop|) rises (more volatile stock), your share count MUST fall proportionally to hold max loss at 1.0%.",
            whenFalling:
              "If a stock compresses tightly near a Put Wall so |Entry − Stop| is small, you get higher precision upside while still risking only 1.0%.",
            action:
              "NEVER decide share count first and invent a stop later. Pick the logical invalidation price first (e.g., below Put Wall), then let the 1.0% formula tell you how many shares to buy.",
          },
          {
            name: "25% Correlated Cluster Cap",
            formula: "Cluster Allocation (%) = [Σ Open Risk / Notional inside Cluster ÷ NAV] × 100  —  5 Clusters: US Equities, Precious Metals, Energy, Duration/Rates, FX.",
            meaning:
              "Stops 'fake diversification.' Owning NVDA + QQQ + SMH + XLK looks like four different picks, but during a tech selloff they all drop together like ONE giant bet.",
            thresholds:
              "≤ 25% of NAV budget per correlated cluster (strict ceiling across each of the 5 macro asset clusters).",
            whenRising:
              "Stacking multiple winners inside one hot cluster silently drives portfolio correlation toward 1 and magnifies sudden drawdown shocks.",
            whenFalling:
              "Spreading positions across uncorrelated clusters (e.g., Equities + Gold + Energy or Duration) smooths your equity curve dramatically.",
            action:
              "If a new tech setup pushes US Equities past 25%, replace your weakest tech position instead of piling on a 4th correlated bet.",
          },
          {
            name: "35% IBKR Initial Margin Guardrail",
            formula: "Margin Utilization (%) = (Estimated Initial Margin $ ÷ T-Bill Collateral $) × 100",
            meaning:
              "During sudden crashes, brokers hike margin requirements rapidly right at the bottom. Keeping margin well below your liquid T-Bill collateral prevents panicked forced liquidations.",
            thresholds:
              "> 35% fires HARD WARNING  |  Safe operating zone: < 25% – 30% of SGOV/USFR T-Bill collateral.",
            whenRising:
              "Rising margin utilization reduces your shock buffer — a VIX spike can double margin requirements overnight and trigger margin calls.",
            whenFalling:
              "Lower margin utilization preserves buying power so you can calmly act on Post-Flush Snapbacks instead of being forced to sell.",
            action:
              "The moment margin crosses 35%, close your weakest leveraged futures/options position or move extra capital into T-Bills until it drops below 25–30%.",
          },
        ],
        howGroupWorksTogether:
          "The 1.0% stop rule caps INDIVIDUAL trade blow-ups, the 25% cluster cap prevents SECTOR/THEME correlation blow-ups, and the 35% margin cap prevents BROKERAGE LIQUIDATION blow-ups during volatility spikes.",
        wholeCardOutcome:
          "Outputs an instant GO / TRIM / BLOCK safety check on every new trade size so no single mistake, hidden correlation, or volatility spike can knock you out of the game. Cluster lookups now read dynamically from the DB (`etf_universe_registry` + `sec_company_metadata`) before falling back to static asset lists, and a Proactive Stress Override banner automatically steps GREEN down to AMBER (35% KISS-Lite / 65% T-Bills, short-vol halted) whenever Capital Flows show DANGEROUS_DIVERGENCE, CASSI ≥ 70, or DCFI ≥ 75 pairs with Credit-Vol Dislocation ≥ +1.25σ.",
      },
      {
        title: "Append-Only Signal Outcome Ledger & Empirical Expectancy",
        plainEnglish:
          "Your honest scientific scorecard. Every logged signal is locked forever and graded automatically against REAL forward closing prices — eliminating hindsight bias and fake backtest hype.",
        items: [
          {
            name: "T+5 / T+20 / T+60 Forward Settlement",
            formula: "Forward Return (%) = [(Close_{T+n} − Entry) ÷ Entry] × 100  (sign inverted for SHORT signals), stored permanently in append-only Postgres table (signal_outcomes).",
            meaning:
              "Records your entry (either manual, 1-click from Stock Desk, or auto-logged S8 ideas scoring ≥ 75) and grades real returns 1 week (T+5), 1 month (T+20), and 1 quarter (T+60) later — zero edits allowed.",
            thresholds:
              "Locked append-only history. Tracks open vs. settled counts at 5, 20, and 60 trading days.",
            whenRising:
              "Growing settled history across different macro Quads gives you objective proof of which setups actually pay off in real markets.",
            whenFalling:
              "Skipping logs during losing streaks destroys feedback — log every taken setup BEFORE clicking buy or sell.",
            action:
              "Click 'Settle Open Outcomes' once a week to fetch fresh closing prices and keep your forward track record up to date.",
          },
          {
            name: "Win Rate, Payoff Ratio, Expectancy & 300-Trade Calibration",
            formula: "Expectancy (%) = (Win Rate × Avg Win %) − [(1 − Win Rate) × |Avg Loss %|]  |  Payoff Ratio = Avg Win % ÷ |Avg Loss %|",
            meaning:
              "Win rate alone lies — winning 80% of the time still loses money if one blow-up wipes out 10 winners. Expectancy measures the true average % profit (or loss) per trade taken. Payoff Ratio shows how much bigger your winners are than your losers.",
            thresholds:
              "Expectancy > 0% = Proven positive mathematical edge | Payoff Ratio ≥ 1.5x – 2.0x = Strong asymmetry (profitable even at 45–50% win rate) | 300 settled real signals = Statistical calibration threshold.",
            whenRising:
              "Rising Expectancy and Payoff Ratio confirm your entries, regime filtering, and stop discipline are compounding real edge.",
            whenFalling:
              "Negative Expectancy on a specific engine or macro Quad reveals a leak — either fighting the wrong regime or holding losers past stops.",
            action:
              "Pause or shrink any strategy showing persistently negative Expectancy after 30–40+ settled trades; concentrate capital in engines and Quads proving positive Expectancy and Payoff ≥ 1.5–2.0x.",
          },
        ],
        howGroupWorksTogether:
          "Append-only logging locks your real entry before outcomes happen, T+5/T+20/T+60 settlement pulls honest market prices, and Expectancy + Payoff Ratio grade every engine source and macro regime objectively.",
        wholeCardOutcome:
          "Replaces gut feelings with hard empirical evidence — telling you which strategies deserve larger focus as you build toward 300 settled real trades, and which ones to cut.",
      },
    ],
    scenarios: [
      {
        trigger: "Clock A Circuit Breaker shifts GREEN → AMBER → RED",
        whatItMeans:
          "Market plumbing stress is escalating — your optimal defensive T-Bill cushion automatically expands from 45% → 65% → 90%.",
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
      "Verify your actual Core (VT/GLDM, 0% crypto) vs. SGOV/USFR T-Bill balance matches the recommended Barbell split.",
      "Before placing ANY order, calculate share/contract count with the 1.0% NAV stop-loss rule.",
      "Confirm no correlated cluster exceeds 25% and IBKR initial margin remains ≤ 35% of T-Bills.",
      "Log the trade before execution and click Settle weekly to grow your real T+5/T+20/T+60 performance dataset toward 300 settled trades.",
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
