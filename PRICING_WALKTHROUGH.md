# Pricing a note, worked through

*Two real Morgan Stanley notes on the S&P 500, from the day each was sold to a night's price, with every number explained. For the method in brief, see README.md, "Model values".*

This walks through how the app prices a note, from start to finish, with two
real Morgan Stanley notes from the book. Every number either comes from a
note's filing, comes from a data file the app downloads, or is worked out from
those, and each says which. You can check all of the arithmetic with a
calculator or a spreadsheet (the section "Checking Black–Scholes in a
spreadsheet" shows how).

To see the same numbers for any note, on any night, run:

```
python3 notes_desk.py explain 61781DH43
python3 notes_desk.py explain 61781TPV9 2026-11-30
```

## The idea, in plain words

A structured note pays out years from now, and how much depends on where the
S&P 500 ends up, which nobody knows. But every note can be taken apart into
simpler things that each have a standard price:

- **a bond** from the bank, which pays $1,000 at maturity, and
- **options** on the S&P 500: contracts that pay if the index ends above or
  below a chosen level (the **strike**).

So the app (1) works out how much the S&P 500 is likely to move: its
**volatility**, (2) prices each option with the standard formula
(**Black–Scholes**), at the volatility that suits its strike, and (3) adds the
pieces up. Every piece is turned into today's dollars at the US Treasury rate
plus the bank's **spread**: how the bank's own borrowing cost differs from the
government's.

Two inputs can't be looked up: the bank's spread, and the volatility the bank
assumed. But each note's filing gives one clue: the bank's own **estimated
value** of the note on the day it was sold. The app uses those clues to work
out both (this is **calibration**), so that on day one its value agrees with
the bank's. After that, every night, it reprices the note with that night's
market.

The steps:

1. The market's volatility over a note's life (from the VIX).
2. A volatility for each strike (the skew line).
3. The note as a bond plus options, priced.
4. The bank's spread, from a principal-protected note.
5. Another note's volatility, solved to match the bank.
6. That note priced on a later night.

## Words used below

| Word | Meaning |
|---|---|
| Start level | The S&P 500's close on the day the note was priced. Every rule is measured from it |
| Estimated value | The bank's own figure for what $1,000 of the note was worth on its first day, from its filing. Below $1,000, because it leaves out the bank's fees and costs |
| Volatility | How much the index tends to move in a year, as a percentage. 20% means a typical year's move is up or down about 20% |
| VIX | The option market's forecast of the S&P 500's volatility over the next 30 days. Published every day |
| VIX3M | The same forecast over the next 3 months |
| Long-run volatility | The level volatility tends to return to: here, the VIX's average over the last 10 years |
| Half-life | How long a volatility spike takes to fade halfway back to the long-run level |
| Forward | Where the index is expected to be on a future date, for pricing purposes: today's level grown at the Treasury rate less dividends (Step 2 explains why) |
| Call / put | An option paying the amount the index ends above (call) or below (put) the strike |
| Digital put | An option paying a fixed amount if the index ends below the strike |
| Skew | Options far below the market are charged a higher volatility than options far above it. Plotting each strike's volatility gives a sloping line |
| Treasury rate | The interest rate the US government pays to borrow, for the note's length |
| Spread | The extra rate a bank pays to borrow compared with the government |
| bp (basis point) | One hundredth of a percent: 25 bp = 0.25% |
| Discount factor | What $1 paid in the future is worth today. At 5% a year for 6 years it's about $0.74 |
| Median | The middle value when numbers are sorted (with an even count, the average of the middle two) |
| e, ln, N | e^x and its reverse, ln (the natural logarithm): the standard way to handle interest that builds up continuously (EXP and LN on a calculator). N(x) is the chance that a standard bell-curve draw is below x (`NORM.S.DIST(x, TRUE)` in a spreadsheet) |

Throughout, "years" are calendar days ÷ 365, and the S&P 500's dividends are
taken as 1.2% a year (`real_notes/dividend_yields.csv`, approximate). Each note
is worked out with the market **on its own trade date**: the first note was
priced on September 16, 2026, when the VIX closed at 17.71%; the second on
November 13, 2026, when it closed at 19.30%. That's why the steps use
different VIX levels and Treasury rates.

The two notes, from their filings (`real_notes/notes.csv` and
`estimated_values.csv`):

| | 61781DH43 (principal-protected) | 61781TPV9 (Trigger PLUS) |
|---|---|---|
| Priced (trade date) | September 16, 2026 | November 13, 2026 |
| Start level | 7,551.81 | 7,561.67 |
| Final valuation date | September 30, 2032: 2,206 days, 6.0438 years | November 30, 2032: 2,209 days, 6.0521 years |
| Paid | October 5, 2032: 2,211 days, 6.0575 years | December 3, 2032: 2,212 days, 6.0603 years |
| Pays | $1,000 plus the S&P 500's gain, capped at +61.55% (at most $1,615.50); never less than $1,000 | Above the start: $1,000 plus 1.45 × the gain, at most $1,850 (reached at 11,994.37, +58.62%). From 85% of the start (6,427.42) up to the start: $1,000. Below 85%: the whole fall (ending at 70% pays $700) |
| Bank's estimated value | $939.00 | $941.90 |

## Step 1: the market's volatility over the note's life

Using 61781DH43 on September 16, 2026.

**Today's level: 17.71%,** the VIX's close that day (`feeds/vols_2026.csv`,
from FRED). But the VIX only looks 30 days ahead, and this note lasts six
years. Volatility comes in bursts that die away: when it's high, the market
expects it to drift back down to its usual level, and when it's low, back up.
So for a six-year note, what matters is the *average* over the six years.

**Two more inputs:**

- **Long-run volatility: 19.98%.** The VIX's average over the 10 years to
  September 16, 2026 (`feeds/vols_*.csv`), averaged as squares ("in
  variance"), as volatilities combine that way.
- **Half-life: 81 days.** How long a spike takes to fade halfway back. The app
  fits it to the market: on every one of 2,624 days with both a VIX (30 days)
  and a VIX3M (3 months), it finds the half-life that best turns one into the
  other. Each pricing run fits it again.

**The fading factor.** A gap from the long-run level that halves every 81 days,
averaged over T years, is (1 − e^(−kT)) ÷ (kT) of its starting size, where
k = ln 2 ÷ (81 ÷ 365) = 3.1234 a year:

| Over | kT | Fading factor |
|---|---|---|
| The VIX's own 30 days (0.0822 years) | 0.2567 | (1 − e^−0.2567) ÷ 0.2567 = **0.8820** |
| The note's life (6.0438 years) | 18.877 | (1 − e^−18.877) ÷ 18.877 = **0.0530** |

**The arithmetic, in variances (volatility squared):**

| | Working | Variance | Volatility |
|---|---|---|---|
| Long run | 0.1998² | 0.039920 | 19.98% |
| VIX | 0.1771² | 0.031364 | 17.71% |
| Today's level | The VIX is already an average over its 30 days, so undo that: 0.039920 + (0.031364 − 0.039920) ÷ 0.8820 | 0.030219 | 17.38% |
| **Over the note's life** | 0.039920 + (0.030219 − 0.039920) × 0.0530 | 0.039406 | **19.85%** |

So for a 6-year note, a VIX of 17.71% (calmer than usual) means about 19.85%:
the calm isn't expected to last. A VIX above the long run works the other way:
it's pulled down.

## Step 2: a volatility for each strike (the skew line)

The option market charges more volatility for protection against a big fall
than for a big rise. If you quote each option's price as the volatility that
gives it, and plot those against the strike, you get a line sloping down from
left to right: "the skew". The app uses a straight line through the
volatility from Step 1:

- **Where the line is centred: the forward.** On a level of 1.2463 × the
  start, about 9,412. The model assumes the index grows, on average, at the
  Treasury rate minus dividends: 4.843% − 1.2% = 3.643% a year, and
  e^(0.03643 × 6.0438) = 1.2463. This isn't a forecast. It's the growth rate
  that keeps the price consistent with what it costs the bank to hedge: it
  holds the index with borrowed money (about the Treasury rate) and collects
  the dividends. Any other rate would let someone make a riskless profit
  trading the note against the index.
  - The Treasury rate, **4.843%**, is that day's yield curve
    (`feeds/rates_2026.csv`) read at 6.04 years and converted to continuous
    compounding.
- **How steep: 1.42 points per 10% below the forward.** For an index option a
  year out the app uses 3.5 points per 10%, flattening with the square root of
  time: 3.5 ÷ √6.0438 = 3.5 ÷ 2.4584 = **1.4237**. Above the forward it falls
  half as fast: **0.7119** per 10%. These slopes are conventions, not market
  data (see "What the numbers say" at the end).

The two options in this note:

| Strike | As a share of the forward | Distance | Volatility |
|---|---|---|---|
| The start (7,551.81) | 1 ÷ 1.2463 = 80.24% | 19.76% below: 1.976 × 1.4237 = +2.81 points | 19.85% + 2.81 = **22.66%** |
| The cap (1.6155 × the start, 12,199.95) | 1.6155 ÷ 1.2463 = 129.62% | 29.62% above: 2.962 × 0.7119 = −2.11 points | 19.85% − 2.11 = **17.74%** |

The start is *below* the forward, because the index is expected to grow, so
the call at the start gets a higher volatility than the forward's.

## Step 3: the note as a bond plus options

61781DH43 pays $1,000, plus the gain above the start, minus any gain past the
cap. So it is:

- **a bond** paying $1,000 on October 5, 2032,
- **plus a call** at the start, on $1,000 of the index (pays the gain),
- **minus a call** at the cap, on $1,000 of the index (gives up gains past +61.55%).

Each option is priced with Black's formula (Black–Scholes written for a
forward), per $1 of the start:

```
d1 = (ln(forward ÷ strike) + volatility² × years ÷ 2) ÷ (volatility × √years)
d2 = d1 − volatility × √years
call = forward × N(d1) − strike × N(d2)        (paid at maturity, before discounting)
```

with the forward and strike as multiples of the start (1.2463 and 1, then
1.6155), and years = 6.0438:

| Option | Volatility | d1 | d2 | N(d1) | N(d2) | Value at maturity, per $1 |
|---|---|---|---|---|---|---|
| Call at the start | 22.66% | 0.6738 | 0.1166 | 0.7498 | 0.5464 | 1.2463 × 0.7498 − 0.5464 = **0.38804** |
| Call at the cap | 17.74% | −0.3768 | −0.8130 | 0.3532 | 0.2081 | 1.2463 × 0.3532 − 1.6155 × 0.2081 = **0.10393** |

The note pays on October 5, 2032, 6.0575 years away. At the Treasury rate
alone, the discount factor is e^(−0.04843 × 6.0575) = **0.74575**:

| Piece | Working | Value per $1,000 |
|---|---|---|
| Bond | 1,000 × 0.74575 | $745.75 |
| Call at the start | 1,000 × 0.38804 × 0.74575 | +$289.38 |
| Call at the cap (sold) | −1,000 × 0.10393 × 0.74575 | −$77.51 |
| **Total, at the Treasury rate** | | **$957.62** |

## Step 4: Morgan Stanley's spread, from this principal-protected note

Morgan Stanley says $939.00, less than $957.62, so it must discount at a little
*more* than the Treasury rate: a positive spread. Every piece is paid on the same
day, so the spread is the number that makes 957.62 × e^(−spread × 6.0575)
equal 939.00:

```
spread = ln(957.62 ÷ 939.00) ÷ 6.0575
       = 0.019636 ÷ 6.0575
       = 0.003242, which is +32.4 bp (the app, on the whole Treasury curve: +32.37 bp)
```

At that spread the discount factor is e^(−(0.04843 + 0.003242) × 6.0575) =
0.73125, and the pieces are $731.25 + $283.75 − $76.00 = **$939.00**.

**Why volatility can't explain the gap instead.** This note's value barely
changes with volatility: with the whole skew line 4 points lower, as it is, and
4 points higher, it's worth $942.60, $939.00 and $933.41, about $1 a point. (The
call it owns gains from more volatility; the call it sold at the cap loses
about as much.) So the difference between $957.62 and $939.00 has to be the
spread.

**One spread for the bank.** Each of Morgan Stanley's eight protected notes is
worked out the same way, on its own trade date. The median of the eight is
**+38.6 bp**: Morgan Stanley's spread for its other notes. The median, not
the average, so one unusual note can't pull it. (The Pricing page lists each
protected note's own spread.)

## Step 5: the second note's volatility, holding the spread at +38.6 bp

Most notes' values depend a lot on volatility. With the spread known, the
volatility is the one thing left to find. The note is 61781TPV9, priced on
November 13, 2026.

**The market that day,** worked out as in Steps 1 and 2:

| Input | Value |
|---|---|
| VIX | 19.30% |
| Long-run volatility | 20.01% (the 10 years to November 13) |
| Over the note's life (6.0521 years) | 0.040040 + (0.036876 − 0.040040) × 0.0529 = 0.039873, so **19.97%** |
| Treasury rate | 4.955% (that day's curve at 6.05 years) |
| Forward | e^((0.04955 − 0.012) × 6.0521) = **1.2552** × the start |
| Skew | 3.5 ÷ √6.0521 = **1.4227** points per 10% below the forward, 0.7114 above |
| Discount factor | e^(−(0.04955 + 0.00386) × 6.0603) = **0.72348** |

**The pieces.** Above the start it pays 1.45 times the gain, up to $1,850; at or
above the barrier (85%) it repays $1,000; below the barrier it loses the whole
fall from the start. So it's:

- a bond paying $1,000,
- plus a call at the start on $1,450 (1.45 × the gain),
- minus a call at 158.62% on $1,450 (where 1.45 × the gain reaches +85%: 0.85 ÷ 1.45 = 0.5862),
- minus a put at 85% on $1,000 (the loss below the barrier),
- minus a digital put at 85% paying $150 (below the barrier, the 15% the
  barrier protected disappears too).

**At the market's volatility (19.97% at the forward):**

| Piece | Strike ÷ forward | Volatility | Value per $1,000 |
|---|---|---|---|
| Bond | | | $723.48 |
| Call at the start | 79.67% | 19.97 + 2.033 × 1.4227 = 22.86% | +$416.20 |
| Call at 158.62% (sold) | 126.38% | 19.97 − 2.638 × 0.7114 = 18.09% | −$123.52 |
| Put at 85% (sold) | 67.72% | 19.97 + 3.228 × 1.4227 = 24.56% | −$68.98 |
| Digital put at 85% (sold) | 67.72% | 24.56% | −$30.02 |
| **Total** | | | **$917.17** (the app: $917.12) |

That's $24.73 below the bank's $941.90.

**A lower volatility gives the bank's number.** With less volatility the index
is less likely to end below the barrier, where the whole fall is lost. The app
moves the whole skew line up or down, keeping its slope, until the total is
$941.90 (`solve_vol`). No formula gives that level directly, so it searches.
First it prices the note at a range of levels (each the volatility at the
forward):

| Volatility at the forward | 2% | 10% | 15% | 17% | 18% | 20% | 25% | 30% |
|---|---|---|---|---|---|---|---|---|
| Value | $992.00 | $993.30 | $960.59 | $943.86 | $935.07 | $916.87 | $869.23 | $820.26 |

$941.90 lies between 17% ($943.86) and 18% ($935.07). Then it halves that
range again and again ("bisection"): try the middle, keep the half that still
contains $941.90, and repeat 30 times:

| Step | Try | Value | So |
|---|---|---|---|
| 1 | 17.5% | $939.50 | value too low: lower the volatility |
| 2 | 17.25% | $941.69 | too low |
| 3 | 17.125% | $942.78 | value too high: raise it |
| 4 | 17.1875% | $942.23 | too high |
| 5 | 17.21875% | $941.96 | too high |
| 6 | 17.234375% | $941.82 | too low |
| … | … | … | … |
| 30 | **17.2257%** | **$941.90** | matched (the app, on the whole curve: 17.2209%) |

At 17.23% the pieces are $723.48 + $388.36 − $90.38 − $53.70 − $25.87 =
**$941.89**: the put now at 21.82%, the calls at 20.12% and 15.35%.

The note keeps one number from this: its **gap** to the market's volatility,
**17.23% − 19.97% = −2.74 points** (the app: −2.75). In words: Morgan Stanley
priced this note at 2.74 points less volatility than the market gave for six
years that day.

## Step 6: pricing the note on a later night (here, November 30, 2026)

Each night the app takes that night's market, applies the note's gap, and
prices the pieces again.

| Input | Value | Where from |
|---|---|---|
| S&P 500 close | 7,344.73 | `feeds/closes_2026-11-30.csv` |
| VIX | 21.96% | `feeds/vols_2026.csv` |
| Long-run volatility | 20.07% | the 10 years to November 30 |
| Time left | 2,192 days to November 30, 2032 (6.0055 years); paid in 2,195 days (6.0137 years) | dates |
| Over the note's life | 0.040280 + (0.048224 − 0.040280) ÷ 0.8820 × 0.0533 = 0.040760, so **20.19%** | Step 1's method |
| **The note's volatility at the forward** | **20.19% − 2.74 = 17.45%** | the gap from Step 5 |
| Treasury rate | 4.739% (that night's curve at 6.01 years) | `feeds/rates_2026.csv` |
| Forward | 7,344.73 × e^((0.04739 − 0.012) × 6.0055) = 9,084 | worked out |
| Skew | 3.5 ÷ √6.0055 = 1.4282 points per 10% below the forward | worked out |
| Spread | +38.6 bp | Step 4 |

The strikes stay where they were (measured from the start, 7,561.67), but the
forward is now lower, so they sit in different places on the line:

| Piece | Strike ÷ forward | Volatility | Value per $1,000 |
|---|---|---|---|
| Bond | | | $734.77 |
| Call at the start | 83.2% | 19.84% | +$347.96 |
| Call at 158.62% (sold) | 132.0% | 15.16% | −$71.18 |
| Put at 85% (sold) | 70.7% | 21.62% | −$59.68 |
| Digital put at 85% (sold) | 70.7% | 21.62% | −$28.37 |
| **Value on November 30** | | | **$923.50** (the app: $923.51) |

Why it fell from $941.90 on the first day: the S&P 500 dropped 2.9% (from
7,561.67 to 7,344.73), so the call at the start is worth less and the barrier
is closer, and the VIX rose from 19.30% to 21.96%, which makes a fall through
the barrier more likely. The rise in the VIX counts for little, though: over
six years most of it is expected to fade (20.19% against 19.97% on the first
day).

## Checking Black–Scholes in a spreadsheet

For any option in the tables, with the forward f and strike k as multiples of
the start, volatility v and years t:

1. `d1 = (LN(f/k) + v^2*t/2) / (v*SQRT(t))`
2. `d2 = d1 - v*SQRT(t)`
3. Call: `= f*NORM.S.DIST(d1, TRUE) - k*NORM.S.DIST(d2, TRUE)`
4. Put: `= k*NORM.S.DIST(-d2, TRUE) - f*NORM.S.DIST(-d1, TRUE)`
5. Multiply by the size ($1,000 or $1,450) and the discount factor.

Checking Step 3's first call: f = 1.2463, k = 1, v = 0.2266, t = 6.0438.
v × √t = 0.5572, so d1 = (0 + 0.1552) ÷ 0.5572 = 0.6738 and d2 = 0.1166, giving
1.2463 × 0.7498 − 1 × 0.5464 = 0.38804; × $1,000 × 0.74575 = **$289.38**.

**Digitals need one more term.** A digital put paying $1 below k is the limit of
a very tight put spread. On a sloped skew line the two puts in that spread have
slightly different volatilities, which changes its price. In a bell curve with
one volatility it would be N(−d2); on the line it's

```
N(−d2) + f × φ(d1) × √t × slope        φ(d1) = e^(−d1²/2) ÷ √(2π)
slope = the line's change in volatility per unit of strike = −(points per 10% × 10) ÷ f
```

For Step 5's digital put at 85% (f = 1.2552, v = 24.56%, t = 6.0521): d1 =
0.9472, d2 = 0.3430, N(−d2) = 0.3658; f × φ(d1) × √t = 0.7866; slope = −0.14227
÷ 1.2552 = −0.1133; so 0.3658 − 0.7866 × 0.1133 = **0.2766**. × $150 × 0.72348
= **$30.02**. So on the skew line, ending below 85% is *less* likely than one
bell curve says (27.7% against 36.6%), even though big falls are *more* likely.
The skew's distribution of endings has more weight far below the start
(crashes) and just above the forward, and less in between. That's why the
put, which pays more the further the fall, is priced higher, while the
digital put, which pays the same for any fall past 85%, is priced lower.

## Notes with coupons or calls

A note that pays coupons or can be called early depends on the path the index
takes, not only where it ends, so it can't be written as fixed options. The
app simulates instead: it makes 20,000 possible paths for the index, one check
date at a time, applies the note's rules on each date (pay a coupon, call the
note, or carry on), puts each path's payments in today's dollars, and averages.
A simulation runs at one volatility, so these notes use the skew line's value
at their barrier, where the investor's risk sits. Calibration works the same
way: the bank's spread from Step 4, and the volatility searched for as in
Step 5. README.md's section "Simulation, for notes with coupons or calls" walks
through one, path by path.

**Why the search starts with a range of volatilities.** A note's value doesn't
always move one way as volatility rises. In Step 5's table, the value rises
from 2% to 10% before it falls: at very low volatility the index almost
certainly ends near the forward, above the start, but the cap limits that, so a
little more volatility helps at first. So one estimated value can be reached at
two volatilities. Every stretch of the range that crosses it holds an answer,
and the one nearest the market's volatility is used.

## What the numbers say

- **The gap shrank from −7.21 to −2.74 points.** Before December 2026 the app
  used the VIX (30 days) for the note's whole life, plus 4 points of skew per
  10% at every maturity: 25.30% for this note against the bank's 18.09%. Most of
  that gap was the app, not the bank: six-year volatility and six-year skew are
  both lower than over the next month. Now that the app accounts for both, what's
  left, −2.74 points, is closer to how Morgan Stanley actually prices.
- **Morgan Stanley's spread is now +38.6 bp instead of −25.75 bp.** The call at
  the start sits 20% below the forward on a six-year note, so the skew line gives
  it a higher volatility (22.66% rather than 19.85%), which makes protected
  notes worth more, and a higher spread is needed to bring them back to the
  bank's figure. A spread slightly above Treasuries is also the more natural
  answer for a bank's borrowing cost.
- **The skew line's slopes are conventions,** not market data: 3.5 points per
  10% a year out, flattening with √years, half as steep above the forward.
  Each note's calibration sets the line's height, not its slope, and the bank's
  spread depends on the slope through the call at the start. A different slope
  would shift every bank's spread together and the gaps with it.
