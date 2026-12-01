export interface GlossaryEntry {
  title: string;
  whatItMeasures: string;
  statesAndShifts: string[];
  howToUse: string;
}

export const OPTIONS_LAB_GLOSSARY: Record<string, GlossaryEntry> = {
  "OPEX CALENDAR": {
    title: "Next Weekly & Monthly OPEX Window",
    whatItMeasures:
      "Counts exact calendar days until the next weekly settlement and the major 3rd-Friday Monthly/Quarterly Options Expiration (OPEX), where open interest peaks.",
    statesAndShifts: [
      "Pin Window (≤ 5 DTE): Time decay accelerates fast; dealer hedging around large strikes pins spot inside tight ranges.",
      "Mid-Cycle (6–15 DTE): Monthly hedges build up and shape support/resistance walls.",
      "Post-OPEX Reset (> 15 DTE / Post-OPEX): Yesterday's expiring gamma vanished, opening a window for bigger trend breakouts.",
    ],
    howToUse:
      "Fade extremes when approaching Monthly OPEX with high GEX, then prepare for range expansion once settlement clears.",
  },
  "NET GEX REGIME": {
    title: "Net Dealer Gamma Exposure (GEX)",
    whatItMeasures:
      "Estimates how many millions of dollars of stock options market-makers must mechanically buy or sell for every 1% market move.",
    statesAndShifts: [
      "Positive (+GEX Shock Absorber): Dealers buy dips and sell rallies, suppressing daily volatility.",
      "Negative (−GEX Vol Accelerator): Dealers sell into drops and chase rallies, amplifying sharp intraday swings.",
      "Strong Cash Volume Override (>125% ADV): Heavy institutional equity volume can punch straight through dealer walls.",
    ],
    howToUse:
      "Trade mean-reversion toward walls in Strong +GEX regimes; shrink position size and respect momentum breaks in −GEX.",
  },
  "DEALER GEX": {
    title: "Net Dealer Gamma Exposure (GEX)",
    whatItMeasures:
      "Estimates how many millions of dollars of stock options dealers must hedge for every 1% move in the underlying price.",
    statesAndShifts: [
      "Positive (+GEX): Dealers stabilize price by buying weakness and selling strength.",
      "Negative (−GEX): Dealers amplify swings by selling drops and buying rips.",
    ],
    howToUse:
      "Use Put Wall and Call Wall as corridor boundaries when GEX is positive and Strong relative to 20d ADV.",
  },
  VEX: {
    title: "Vanna Exposure (VEX — IV Sensitivity)",
    whatItMeasures:
      "Measures how many millions of dollars dealers must buy or sell when Implied Volatility (IV) drops by 1 point.",
    statesAndShifts: [
      "Positive (+Vanna): When fear drops (IV crush after CPI/FOMC/earnings), dealers mechanically buy stock.",
      "Negative (−Vanna): Rising volatility forces dealers to sell equity hedges, adding downward pressure.",
      "Event Catalyst Active (VIX9D > VIX): Front-month event premium sets up an immediate Vanna unwind once news passes.",
    ],
    howToUse:
      "Look for sharp upside squeezes when Spot sits near or below Gamma Flip with +Vanna right before an event IV crush.",
  },
  VANNA: {
    title: "Vanna Exposure (VEX)",
    whatItMeasures:
      "Tracks dealer delta hedging flows triggered by changes in Implied Volatility (dDelta / dVol).",
    statesAndShifts: [
      "Positive Vanna: Post-event IV crush releases a mechanical dealer buy bid.",
      "Negative Vanna: Spiking IV drains dealer liquidity and accelerates selling.",
    ],
    howToUse:
      "Pair +Vanna with a Front-End VIX9D kink to spot high-probability event-unwind bounces.",
  },
  CEX: {
    title: "Charm Exposure (CEX — Time Decay Flow)",
    whatItMeasures:
      "Measures the daily dollar delta flow dealers must hedge simply from 1 calendar day of time decay as options approach expiration.",
    statesAndShifts: [
      "Positive (+Charm): Decaying OTM puts force dealers to steadily buy stock into the close and OPEX.",
      "Negative (−Charm): Decaying calls release upside hedges, creating gentle afternoon supply.",
      "Faded Override: Strong −GEX or Strong Cash Volume (>125% ADV) drowns out slow Charm drift.",
    ],
    howToUse:
      "Treat +Charm as a quiet tailwind only during Weak/Usual volume and Positive GEX weeks near OPEX.",
  },
  CHARM: {
    title: "Charm Exposure (CEX)",
    whatItMeasures:
      "Calculates mechanical dealer hedging triggered purely by the passage of time toward expiration (dDelta / dt).",
    statesAndShifts: [
      "Strong near OPEX (≤5 DTE): Time decay flows peak right before Friday settlement.",
      "Overridden in −GEX / >125% Cash Vol: Fast momentum easily overwhelms passive time decay.",
    ],
    howToUse:
      "Favor slow melt-up / dip-buying strategies when Charm is Strong + Positive alongside +GEX.",
  },
  "OPEX UNPIN RISK": {
    title: "OPEX Gamma Concentration & Unpin Risk",
    whatItMeasures:
      "Shows what percentage of total open-interest Gamma sits specifically on the upcoming Monthly OPEX date.",
    statesAndShifts: [
      "Heavy Pinning (>35% & ≤5 DTE): High gravity holding price near big strikes today, followed by a large gamma cliff after OPEX.",
      "Distributed Gamma: Gamma is spread across multiple expirations, reducing sudden post-OPEX shocks.",
    ],
    howToUse:
      "Expect range expansion in the 1–3 sessions immediately following a >35% Monthly/Quarterly OPEX expiration.",
  },
  "VOLUME REGIME": {
    title: "Real-Money Cash Volume vs. 20d ADV",
    whatItMeasures:
      "Compares yesterday's and the past week's actual stock dollar trading volume ($M) against its trailing 20-day Average Daily Dollar Volume (ADV).",
    statesAndShifts: [
      "Weak (<80% ADV): Light equity flow lets options dealers easily pin price inside GEX walls.",
      "Usual (80–125% ADV): Balanced tug-of-war between cash investors and options market-makers.",
      "Strong (>125% ADV): Heavy institutional cash buying/selling overrides resting dealer GEX walls.",
    ],
    howToUse:
      "Never short a Call Wall or buy a Put Wall blindly when Volume Regime flashes Strong (>125% ADV).",
  },
  VGEX: {
    title: "Intraday Volume-Weighted GEX (vGEX)",
    whatItMeasures:
      "Computes Gamma Exposure using today's live traded contract volume instead of yesterday's settled Open Interest.",
    statesAndShifts: [
      "Repricing Higher: Today's fresh call volume targets strikes above the settled OI Call Wall before tomorrow's OI updates.",
      "Repricing Lower: Today's put volume migrates below the settled OI Put Wall.",
      "Walls Confirmed: Fresh option flow clusters inside existing OI boundaries.",
    ],
    howToUse:
      "Watch vGEX wall migration as an early real-time detector of breakout or breakdown shifts.",
  },
  "0DTE HEAT": {
    title: "Near-Term 0DTE Options Volume Share",
    whatItMeasures:
      "Percentage of today's total option contracts traded in zero-to-near-term expirations, driving intraday acceleration.",
    statesAndShifts: [
      "Elevated (>40%): High intraday momentum sensitivity around the Gamma Flip level.",
      "Subdued (<25%): Longer-dated institutional hedging dominates instead of short-term speculation.",
    ],
    howToUse:
      "Use tighter intraday profit targets around whole-dollar strikes when 0DTE Heat runs above 40%.",
  },
  "WALL CORRIDOR": {
    title: "OI Wall Corridor Position",
    whatItMeasures:
      "Where Spot currently sits (0% = at Put Wall floor, 100% = at Call Wall ceiling) inside the active dealer hedge band.",
    statesAndShifts: [
      "Near 80–100%: Approaching overhead Call Wall supply/resistance.",
      "Near 0–25%: Testing Put Wall support; bounces in +GEX or breaks lower if −GEX + Strong Volume.",
    ],
    howToUse:
      "Trim extended longs near 90%+ corridor position when Volume Regime is Weak or Usual.",
  },
  "GAMMA FLIP": {
    title: "Dealer Gamma Flip Level",
    whatItMeasures:
      "The inflection strike price where aggregate dealer Gamma switches from positive (stabilizing) to negative (accelerating).",
    statesAndShifts: [
      "Spot Above Flip: Dealers dampen volatility by fading moves.",
      "Spot Below Flip: Dealers hedge with trend direction, widening daily swings.",
    ],
    howToUse:
      "Use Gamma Flip as the line-in-the-sand dividing calm mean-reversion from volatile trend risk.",
  },
  "BREEDEN-LITZENBERGER": {
    title: "Breeden-Litzenberger Implied OPEX Density",
    whatItMeasures:
      "Extracts the market's exact probability distribution for Next Monthly OPEX prices directly from live option call prices.",
    statesAndShifts: [
      "Magnet (Mode): Highest-probability settlement price peak.",
      "1σ Cone (16th–84th): Core expected trading range into expiration.",
      "−5% / +5% Tail Probs: Asymmetry between crash fears and upside melt-up pricing.",
    ],
    howToUse:
      "Anchor Monthly OPEX price targets near the Magnet and avoid paying inflated wing premiums unless tails diverge sharply.",
  },
  DISPERSION: {
    title: "Pod-Shop Sector Correlation & Sharpe Dispersion",
    whatItMeasures:
      "Measures how tightly the 11 S&P sectors move together versus separating into strong winners and losers.",
    statesAndShifts: [
      "Low Correlation / High Dispersion: Classic stock-picker market rewarding sector rotation.",
      "Extreme Crowding (<18th pct) or Panic (>82nd pct): Multi-manager pod de-grossing or washout snapback risk.",
    ],
    howToUse:
      "Focus on single-stock leaders/laggards during low-correlation dispersion; hedge index beta when correlation spikes.",
  },
  "MOVE INDEX": {
    title: "Treasury Bond Volatility (^MOVE) vs. Equity VIX",
    whatItMeasures:
      "Compares US Treasury rate volatility (^MOVE) against equity implied volatility (^VIX) to verify whether rates co-sign equity stress.",
    statesAndShifts: [
      "Subdued MOVE + Elevated VIX: Healthy dip-buying signal—bond plumbing isn't broken.",
      "Elevated MOVE (>110 or >72nd pct) + Calm VIX: Bond market warns of an upcoming rate-driven equity air-pocket.",
    ],
    howToUse:
      "Treat falling ^MOVE as confirmation to buy equity pullbacks; stay defensive if ^MOVE surges above 110.",
  },
  "25D SKEW": {
    title: "True 25-Delta IV Skew & CBOE SKEW / VIX",
    whatItMeasures:
      "Measures how much extra Implied Volatility traders pay for 25-delta downside crash puts compared to upside 25-delta calls.",
    statesAndShifts: [
      "Smart-Money Hedging (Skew rises while Spot rises): Institutions are quietly buying crash protection into strength.",
      "Fragile FOMO Melt-Up (Skew falls while Spot rises): Upside chasing leaves tape vulnerable to sudden air-pockets.",
      "Normal Put Skew: Standard institutional hedging posture.",
    ],
    howToUse:
      "Favor call spreads or collars when 25Δ skew percentile is elevated (>70th); respect reversal risk during low-skew melt-ups.",
  },
  "TRUE 25D SKEW": {
    title: "True 25-Delta IV Skew (30d / 90d)",
    whatItMeasures:
      "Put IV minus Call IV at equal 25-delta distance from spot, plus its dynamic percentile rank against stored history.",
    statesAndShifts: [
      "Rising Skew + Rising Spot: Quiet institutional crash hedging.",
      "Falling Skew + Rising Spot: Fragile FOMO melt-up with thin downside protection.",
    ],
    howToUse:
      "Monetize rich downside put skew via put credit spreads or bullish risk reversals in constructive macro regimes.",
  },
  "VIX TERM": {
    title: "VIX / VIX3M Term Structure Ratio",
    whatItMeasures:
      "Compares 30-day expected volatility (^VIX) to 93-day volatility (^VIX3M) to detect acute near-term panic versus calm carry.",
    statesAndShifts: [
      "Steep Contango (<0.90x): Front risk is cheap relative to 3 months—healthy equity carry.",
      "Flattening (0.90–1.02x): Near-term event hedging is picking up.",
      "Backwardation (>1.02x): Acute market stress—front fear exceeds 3M risk.",
    ],
    howToUse:
      "Avoid aggressive dip-buying or short puts while VIX/VIX3M remains inverted above 1.02x.",
  },
  "TERM STRUCTURE CONTANGO": {
    title: "VIX Term Structure Slope",
    whatItMeasures:
      "Measures the slope between 9D, 30D, and 3M implied volatility across CBOE indexes.",
    statesAndShifts: [
      "Contango (VIX < VIX3M): Normal risk-on carry environment.",
      "Backwardation (VIX > VIX3M): Systemic deleveraging / crisis pricing.",
    ],
    howToUse:
      "Wait for backwardation to revert below 1.00x before scaling back into full beta risk.",
  },
  COR1M: {
    title: "CBOE 1-Month Implied Correlation (^COR1M)",
    whatItMeasures:
      "Tracks how strongly options price S&P 500 constituents to move in lockstep over the next 30 days.",
    statesAndShifts: [
      "Stock-Picker's Market (<30): Low correlation favors individual winners and sector dispersion.",
      "Moderate Rotation (30–50): Healthy two-way index and sector trading.",
      "Macro Panic Wave (>50): Macro liquidation forces stocks to correlate near 1.0.",
    ],
    howToUse:
      "Press idiosyncratic single-stock trades when COR1M < 30; tighten index hedges if COR1M spikes above 50.",
  },
  "INVERSE ETF": {
    title: "3Fourteen Inverse Leveraged ETF Share",
    whatItMeasures:
      "Tracks retail short-ETF trading share (SQQQ + SOXS + SPXS) out of total leveraged bull/bear ETF volume.",
    statesAndShifts: [
      "Retail Capitulation (>48%): Crowd panic in inverse ETFs historically marks durable tactical bottoms.",
      "Bullish Complacency (<19%): Heavy 3x long crowding warns of short-term air-pocket risk.",
      "Equilibrium (19–48%): Balanced speculative flows.",
    ],
    howToUse:
      "Look for contrarian long entries when Inverse ETF share surges >48% alongside calming bond vol.",
  },
  "IMPLIED 4W RANGE": {
    title: "4-Week Implied 1σ Expected Cone",
    whatItMeasures:
      "Translates 30-day At-The-Money IV into the 1-standard-deviation (~68% probability) dollar range over the next 30 calendar days.",
    statesAndShifts: [
      "Narrow Range (<3.5%): Low volatility regime favoring tight breakouts or iron condors.",
      "Wide Range (>6.5%): Elevated option pricing reflecting high macro or earnings uncertainty.",
    ],
    howToUse:
      "Align strike selection for 30-day credit spreads or covered calls just outside the 1σ upper/lower bounds.",
  },
  VRP: {
    title: "Volatility Risk Premium (VRP)",
    whatItMeasures:
      "Spread between forward 30-day Implied Volatility (^VIX / IV30) and trailing 21-day Realized Volatility.",
    statesAndShifts: [
      "Positive VRP: Option sellers earn a structural risk premium over actual movement.",
      "Negative VRP: Actual swings exceed implied pricing—dangerous for naked short options.",
    ],
    howToUse:
      "Harvest VRP via defined-risk spreads only when VRP spread and VIX term structure stay positive.",
  },
  "VRP ZSCORE": {
    title: "Dynamic 252-Day Rolling VRP Z-Score",
    whatItMeasures:
      "Standardizes today's IV-minus-RV spread against its trailing 1-year (252-day) history to prevent stale threshold bias.",
    statesAndShifts: [
      "Sweet Spot (+0.5σ to +1.8σ): Ideal bullish carry zone where protection is modestly overpriced without crowding.",
      "Overcrowded (> +2.0σ): Stretched short-vol complacency vulnerable to sudden spikes.",
      "Dislocation (< −1.5σ): Panic regime where actual market moves outpace option pricing.",
    ],
    howToUse:
      "Lean constructive in the +0.5σ to +1.8σ Sweet Spot; trim short-vol exposure above +2.0σ.",
  },
  "PEAK-VRP 13W-16W": {
    title: "13w–16w Empirical Peak-VRP Forecast",
    whatItMeasures:
      "Combines Dynamic VRP Z-Score, VIX Term Slope, 90d 25Δ Skew percentile, and DB Macro Alignment into a 90–112 day asymmetric return cone.",
    statesAndShifts: [
      "Constructive (Score ≥ +20): Positive carry + contango + supportive macro tilts 13w–16w drift higher.",
      "Two-Way Range (−19 to +19): Balanced forces favor rangebound or selective sector positioning.",
      "Defensive (Score ≤ −20): Steep skew, backwardation, or Quad 3/4 stress tilts asymmetry lower.",
    ],
    howToUse:
      "Use the 90d/112d low/mid/high cone boundaries to size medium-term equity allocation and hedge strikes.",
  },
  "CHART 1A": {
    title: "How to Read Chart 1A • Granular Strike Exposure Profile",
    whatItMeasures:
      "Visualizes dealer Gamma, Intraday Volume-GEX (vGEX), Open Interest vs. Volume, Vanna, and Charm across every active strike around Spot.",
    statesAndShifts: [
      "Split GEX / Net GEX: Green bars above zero act as cushions/ceilings (Call Wall); red bars below zero can pin or accelerate if broken (Put Wall).",
      "OI GEX vs. Intraday vGEX: Amber bars compare today's live option volume against blue overnight OI bars to spot wall repricing early.",
      "Vertical Reference Lines: Spot (white), Gamma Flip (amber), Call Wall (green), and Put Wall (red) frame the immediate battleground.",
    ],
    howToUse:
      "Check whether Spot sits between Put Wall and Call Wall, then switch to 'OI GEX vs. vGEX' to see if intraday traders are lifting or lowering those walls.",
  },
  "CHART 1B": {
    title: "How to Read Chart 1B • Breeden-Litzenberger OPEX Probability",
    whatItMeasures:
      "Shows where the options market prices Next Monthly OPEX settlement to land, derived from smoothed call option prices across strikes.",
    statesAndShifts: [
      "Tall Narrow Bell (Pinning, 1σ < 4.5%): High confidence that price pins tightly near the Cyan Magnet (Mode).",
      "Fat Left Tail (Down −5% >> Up +5%): Crash protection is heavily bid up compared to upside calls.",
      "Wide / Bimodal Curve (1σ > 8% or Two Peaks): Event uncertainty (FOMC/CPI/earnings) splits expectations into two distinct outcomes.",
    ],
    howToUse:
      "Compare the Cyan Magnet line to current Spot for expected expiration drift, and check −5% vs +5% tail odds before buying or selling wings.",
  },
  "CHART 2A": {
    title: "How to Read Chart 2A • VIX Term Structure vs. 1Y DB Median",
    whatItMeasures:
      "Plots current implied volatility across 9-day, 30-day, 93-day, and 180-day maturities (cyan) against its 1-year median curve (dashed gray).",
    statesAndShifts: [
      "Upward Sloping Contango (9D < 30D < 3M < 6M): Calm carry environment; near-term risk is cheaper than future uncertainty.",
      "Front-End Kink (VIX9D > VIX while VIX < VIX3M): Localized short-term event risk; watch for a Vanna rally once the event clears.",
      "Full Downward Slope / Backwardation (9D > 30D > 3M): Systemic stress & deleveraging; immediate fear exceeds 3-month risk.",
      "Flat / Flattening (VIX/VIX3M 0.95–1.02): Hedgers are quietly bidding up 30-day protection ahead of a transition.",
    ],
    howToUse:
      "Only trust aggressive dip-buying when the cyan curve slopes upward (Contango) or a post-event Front-End Kink resolves lower.",
  },
  "CHART 2B": {
    title: "How to Read Chart 2B • 252-Day Rolling VRP Z-Score",
    whatItMeasures:
      "Tracks 1 full year of whether 30-day Implied Volatility (^VIX) is cheap or expensive relative to 21-day actual market movement.",
    statesAndShifts: [
      "Sweet Spot (+0.5σ to +1.8σ): Healthy risk-on carry where options pay steady premium without dangerous crowding.",
      "Overcrowded (> +2.0σ, above red line): Too many traders are short volatility; small shocks can cause sharp vol spikes.",
      "Dislocation (< −1.5σ, below amber line): Actual market swings exceed option prices—avoid naked short-vol trades.",
    ],
    howToUse:
      "Use expanding Z-scores inside +0.5σ..+1.8σ for 13w–16w risk-on tilts; add cheap hedges above +2.0σ.",
  },
  "ZULAUF WEEKLY MACD": {
    title: "Zulauf Fast Weekly MACD (8 / 17 / 9)",
    whatItMeasures:
      "Tracks medium-term weekly momentum using faster 8w/17w EMAs smoothed over Friday closes to spot internal weakness before monthly trends roll over.",
    statesAndShifts: [
      "Bearish Non-Confirmation: Price makes a new 26-week high (or sits within 1.5%) while Weekly MACD peaks >=15% lower than its prior high.",
      "Turning Up (2 consecutive rising histogram bars): Selling pressure is exhausting; paired with oversold 20w stretch, flags a bounce.",
    ],
    howToUse:
      "When Weekly MACD stops confirming new highs, stop adding upside beta and begin trimming tactical positions on strength.",
  },
  "MONTHLY COPPOCK": {
    title: "Monthly Coppock Curve & Secular Turn",
    whatItMeasures:
      "WMA(10) of 14-month + 11-month price rates of change combined with Monthly MACD(12, 26, 9) to identify secular cyclical turns.",
    statesAndShifts: [
      "RISING from negative territory: Major cyclical bottoming confirmation.",
      "FALLING after extreme Monthly MACD (>90th pctile): Secular momentum deceleration — stay vigilant for climax reversals.",
    ],
    howToUse:
      "Use Monthly Coppock and Monthly MACD extremes to distinguish minor weekly dips from secular cycle tops requiring core portfolio hedges.",
  },
  "20W DEPARTURE Z": {
    title: "20-Week EMA Departure & 3Y Z-Score",
    whatItMeasures:
      "Percentage distance of price from its 20-week Exponential Moving Average standardized against its rolling 3-year volatility.",
    statesAndShifts: [
      "<= -2.0σ + Weekly MACD deceleration: Rubber-Band Liquidation extreme priming a sharp mean-reversion bounce.",
      ">= +2.2σ + >2x ATR reversal: Overextended climax stretch vulnerable to rapid air-pocket mean reversion.",
    ],
    howToUse:
      "Never chase when 20w Departure exceeds +2.0σ, and never panic-sell into -2.0σ liquidation flushes once weekly histogram turns higher.",
  },
  "RUBBER-BAND LIQUIDATION": {
    title: "Rubber-Band Liquidation Bottom Setup",
    whatItMeasures:
      "Identifies forced-liquidation extremes where 20w Departure drops <= -2.0σ and the Weekly MACD(8,17,9) histogram rises for two consecutive weeks.",
    statesAndShifts: [
      "Triggered: Price is maximally stretched downward while selling velocity slows.",
    ],
    howToUse:
      "Lift downside hedges on secular core holdings and prepare tactical dry powder for multi-week bounce setups.",
  },
  "BEARISH NON-CONFIRMATION": {
    title: "Zulauf Bearish Non-Confirmation",
    whatItMeasures:
      "Flags when index or bellwether price hits or sits within 1.5% of its 26-week high while Weekly MACD(8,17,9) momentum peaks >=15% lower.",
    statesAndShifts: [
      "Warning Active: Narrow leadership is masking internal exhaustion.",
    ],
    howToUse:
      "Tighten tactical stops, avoid aggressive new long-beta chases, and deploy core collar or put-spread hedges.",
  },
  "GLOBAL LIQUIDITY TAP": {
    title: "Zulauf Global Liquidity Tap (4-Pillar Flow)",
    whatItMeasures:
      "Integrates US Fed Net Liquidity, 2Y-vs-Fed Funds market-led tightening, USD/JPY carry unwind pressure, and High Yield OAS credit crowding.",
    statesAndShifts: [
      "GLOBAL_LIQUIDITY_OPEN: US liquidity stable, carry trade intact, credit calm.",
      "CAUTION_MIXED_TAPS / TIGHTENING_DRAIN: One or more global taps draining liquidity (rising 2Y, Yen surge, or HY OAS widening >50 bps).",
    ],
    howToUse:
      "Respect market-led liquidity drains early—Zulauf emphasizes bond yields, FX carry, and credit spreads move before central bank policy.",
  },
  "2Y VS FED FUNDS": {
    title: "Market-Led Tightening Spread (2Y UST − Fed Funds)",
    whatItMeasures:
      "Spread between the 2-Year Treasury Yield (DGS2) and Effective Fed Funds (DFF/EFFR) showing whether the bond market is tightening or forcing cuts ahead of the Fed.",
    statesAndShifts: [
      ">= +50 bps (Market Tightened): Bond market has already done the tightening; subsequent Fed hikes lag the cycle.",
      "<= -50 bps (Forcing Cuts): Bond market prices growth slowdown and forces future Fed easing.",
    ],
    howToUse:
      "When 2Y−Fed Funds flips deeply negative alongside rising HY spreads, shift out of cyclical beta into duration and cash.",
  },
  "YEN CARRY TAP": {
    title: "Yen Carry Unwind Tap (USD/JPY 20D/60D Flow)",
    whatItMeasures:
      "Tracks sharp Yen appreciation (falling USD/JPY over 20d/60d and 50d/200d MA cross) that forces global leveraged carry-trade deleveraging.",
    statesAndShifts: [
      "CARRY_UNWIND_ACTIVE (USD/JPY -4%+ in 20d): Acute global margin-call liquidity drain.",
      "CARRY_OPEN: Stable or weakening Yen leaves global carry funding open.",
    ],
    howToUse:
      "Treat a >-4% 20d drop in USD/JPY as a cross-asset risk-off warning across US mega-cap tech, EM, and high-beta cyclicals.",
  },
  "HY CREDIT STRESS": {
    title: "Real-Economy Credit Crowding-Out (HY OAS)",
    whatItMeasures:
      "Monitors ICE BofA US High Yield OAS 20-day widening (bps) and 1Y percentile to detect real-economy funding stress when Fed Net Liquidity is flat or draining.",
    statesAndShifts: [
      "REAL_ECONOMY_DRAIN (+50 bps 20d + flat/falling US Net Liq): Corporate borrowing stress compounding liquidity contraction.",
      "CALM (<+50 bps & benign percentile): Credit markets remain open for rollovers.",
    ],
    howToUse:
      "Credit spreads confirm whether equity volatility is merely dealer hedging (-GEX) or an authentic macro tightening cycle.",
  },
  "DEFENSIVE ROTATION": {
    title: "Zulauf Defensive Rotation (XLP/XLV/XLU vs. XLK/SMH)",
    whatItMeasures:
      "Normalized relative ratio of Defensive Staples/Healthcare/Utilities versus Technology/Semis, checking 50d SMA breakouts near 52w SPY highs.",
    statesAndShifts: [
      "WHISPERING_SLOWDOWN: Defensives beat its 50d SMA while SPY hovers within 5% of highs — smart money rotating quietly ahead of weakness.",
      "RISK_ON_LEADERSHIP: Tech/Semis lead decisively above trend.",
    ],
    howToUse:
      "When Defensives whisper slowdown near highs, reduce cyclical beta and raise cash/Treasuries on strength.",
  },
  "SPY/RSP CONCENTRATION": {
    title: "Index Concentration & Air-Pocket Proxy (SPY/RSP Z)",
    whatItMeasures:
      "252-day Z-score of cap-weighted SPY divided by equal-weight RSP alongside XLK/SPY leadership trend.",
    statesAndShifts: [
      "> +1.5σ + Defensive Breakout (LIQUIDITY_AIR_POCKET_RISK): Extreme passive crowding creates a 'buyers disappear' air-pocket risk if leaders stall.",
      "< -0.5σ: Healthy broad market participation.",
    ],
    howToUse:
      "Elevated SPY/RSP concentration warns that index pullbacks can accelerate sharply once mega-cap flows turn negative.",
  },
  "CYCLE MARGIN GAUGE": {
    title: "Zulauf Earnings-Bubble Margin-Peak Flag",
    whatItMeasures:
      "Compares SEC EDGAR/GAAP TTM Net Margin against the company's 5-year median & minimum net margin alongside Forward P/E.",
    statesAndShifts: [
      "Peak-Margin Earnings Trap (rose): TTM margin >= 2.0x 5Y median (or negative-to->30% swing) while P/E < 35x looks optically cheap on peak earnings.",
      "Trough-Margin Recovery (emerald): Margin < 0.7x median while revenue stabilizes — early operating-leverage inflection.",
    ],
    howToUse:
      "Never buy cyclical companies solely on low Forward P/E when net margins sit at 2x+ historical norms; normalize earnings power first.",
  },
  "CORE HEDGE OVERLAY": {
    title: "Zulauf Secular Core Hedge Overlay",
    whatItMeasures:
      "Determines whether long-horizon core holdings (e.g., Gold, structural compounders) should stay unhedged, add put/future hedges on climax tops, or lift hedges into washouts.",
    statesAndShifts: [
      "HOLD UNHEDGED: Normal secular environment without Monthly MACD climax.",
      "APPLY HEDGE OVERLAY: Monthly MACD extreme + reversal or bearish non-confirmation.",
      "LIFT HEDGES & ACCUMULATE: Rubber-Band -2σ washout with panic vol.",
    ],
    howToUse:
      "Separate core wealth from tactical trades—hedge core holdings via options/futures at climaxes instead of losing long-term tax/compounding positions.",
  },
  "SLEEPING POINT": {
    title: "Zulauf Tactical 'Sleeping Point' Sizing Rule",
    whatItMeasures:
      "Tactical cyclical equity sleeve sizing rule combining Weekly Divergence, Defensive Rotation, Liquidity Taps, and Dealer GEX.",
    statesAndShifts: [
      "TRIM TO SLEEPING POINT: Cut tactical equity risk on strength to a weight you can hold calmly through a 30–50% drawdown; park cash in 2Y Treasuries/T-Bills.",
      "DEPLOY DRY POWDER: Deploy T-Bill reserves when VIX spikes >=35 and Weekly MACD decelerates from a -2σ flush.",
    ],
    howToUse:
      "Avoid binary all-in/all-out whipsaws by scaling tactical equity exposure back to your psychological and risk-budget sleeping point ahead of macro air pockets.",
  },
};
