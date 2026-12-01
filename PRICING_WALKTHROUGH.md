# Pricing a note, worked through

*Two real Morgan Stanley notes on the S&P 500, from the day each was sold to a night's price, with every number explained. For the method in brief, see README.md, "Model values".*

This walks through how the app prices a note, from start to finish, with two
real Morgan Stanley notes from the book on the S&P 500. Every number either
comes from a note's filing, comes from a data file the app downloads, or is
worked out from those, and each says which. You can check any of the
arithmetic with a calculator or a spreadsheet.

## The idea, in plain words

A structured note pays out years from now, and how much depends on where the
S&P 500 ends up, which nobody knows. To say what the note is worth *today*,
the app does three things:

1. **Considers every level the S&P 500 could end at, and how likely each is.** How spread out those levels are depends on the index's **volatility**: how much it tends to move.
2. **Works out what the note pays at each level, and averages those payouts,** weighting each by how likely it is.
3. **Turns that future average into today's dollars** ("discounting"). A dollar in six years is worth less than a dollar now, because today's dollar could earn interest meanwhile. The interest rate used is the US Treasury rate, adjusted by the bank's **spread**: how the bank's own borrowing cost differs from the US government's.

Two of those inputs can't be looked up: the bank's spread, and the volatility
the bank assumed. But each note's filing gives one clue: the bank's own
**estimated value** of the note on the day it was sold. The app uses those
clues to work out both (this is **calibration**), so that on day one its value
agrees with the bank's. After that, every night, it reprices the note with
that night's market.

There are three stages: **(A)** work out the bank's spread (Step 1), **(B)**
work out the volatility the bank used for a particular note (Step 2), and
**(C)** price that note on any night after (Step 3).

## Words used below

| Word | Meaning |
|---|---|
| Start level | The S&P 500's close on the day the note was priced. Every rule is measured from it |
| Estimated value | The bank's own figure for what $1,000 of the note was worth on its first day, from its filing. Below $1,000, because it leaves out the bank's fees and costs |
| Volatility | How much the index tends to move in a year, as a percentage. 18% means a typical year's move is up or down about 18% |
| VIX | The stock market's own forecast of the S&P 500's volatility over the next 30 days, from option prices. Published every day |
| Skew allowance | Extra volatility added for notes with protection that sits well below today's level, because the option market charges more for protection against large falls |
| Treasury rate | The interest rate the US government pays to borrow, for the note's length |
| Spread | The extra rate (positive or negative) a bank pays to borrow compared with the government |
| bp (basis point) | One hundredth of a percent: 25 bp = 0.25% |
| Discount factor | What $1 paid in the future is worth today. At 4.5% a year for 6 years it's about $0.76 |
| Median | The middle value when numbers are sorted (with an even count, the average of the middle two) |
| e and ln | e^x and its reverse, ln (the natural logarithm): the standard way to handle interest that builds up continuously. On a calculator: EXP and LN |

Throughout, "years" are calendar days ÷ 365, and the S&P 500's dividends are
taken as 1.2% a year (`real_notes/dividend_yields.csv`, approximate). Each note
is worked out with the market **on its own trade date**: the first note was
priced on September 16, 2026, when VIX closed at 17.71%; the second on
November 13, 2026, when VIX closed at 19.30%. That's why the steps below use
different VIX levels and Treasury rates.

## Step 1: Morgan Stanley's spread, from one of its principal-protected notes

A principal-protected note always pays back at least $1,000, so its value
hardly depends on volatility. That makes it the right note to read the bank's
spread from. The note, 61781DH43, from its filing (`real_notes/notes.csv` and
`estimated_values.csv`):

| Term | Value |
|---|---|
| Priced (trade date) | September 16, 2026 |
| Start level | 7,551.81, the S&P 500's close that day |
| Final valuation date | September 30, 2032: 2,206 days, 6.0438 years |
| Paid | October 5, 2032: 2,211 days, 6.0575 years |
| Pays | $1,000 plus the S&P 500's gain, capped at +61.55% (at most $1,615.50); never less than $1,000 |
| Bank's estimated value | $939.00 per $1,000 |

The market on September 16, 2026:

- **Volatility 17.71%:** VIX's close that day (`feeds/vols_2026.csv`, from FRED). No skew allowance, because the note has no barrier or buffer.
- **Treasury rate 4.843% a year:** that day's Treasury yield curve (`feeds/rates_2026.csv`), read at 6.06 years (between the 5- and 7-year yields) and converted to continuous compounding.
- **Dividends 1.2% a year.**

**1a. The possible endings.** The S&P 500's level on September 30, 2032 is
uncertain, so the model describes it as a bell curve of possible endings. Two
numbers set that curve: where it's centred, and how wide it is.

*Where it's centred: 1.2463 × the start, about 9,412.* The model assumes the
index grows, on average, at the Treasury rate minus the dividend yield:
4.843% − 1.2% = 3.643% a year. Over 6.0438 years, compounding continuously,
that's e^(0.03643 × 6.0438) = e^0.22018 = 1.2463 times the start, or
7,551.81 × 1.2463 = 9,411.8.

This isn't a forecast of how the market will do. It's the growth rate that
keeps the note's price consistent with what it costs the bank to hedge it: the
bank holds the index with borrowed money, which costs about the Treasury rate,
and collects dividends, which offset part of that. Any other rate would let
someone make a riskless profit by trading the note against the index. It's the
standard option-pricing assumption (the one Black–Scholes makes), and 1.2463×
is also the index's 6-year forward price. Dividends come off because the index
level doesn't include them: when companies pay out cash, the index itself grows
more slowly.

*How wide it is: 17.71% × √6.04 = 43.5%.* Volatility (17.71%) is a typical move
in one year. Over six years the moves don't add up to 6 × 17.71% = 106%, because
up years and down years partly cancel out: uncertainty grows with the square
root of time. √6.04 = 2.458, so a typical total move over the note's life is
17.71% × 2.458 = 43.5%. (The same reason a coin tossed 100 times usually lands
within about 10 heads of 50, not within 50: √100 = 10.)

Together they give ranges like these, starting from 7,551.81:

| How likely | S&P 500 ends between | As a share of the start |
|---|---|---|
| About 2 in 3 | 5,539 and 13,231 | 0.73× to 1.75× |
| About 19 in 20 | 3,584 and 20,449 | 0.47× to 2.71× |

The ranges stretch further up than down because the 43.5% applies to
*percentage* moves: a fall can't go below zero, but a rise has no limit. For
the same reason the average ending (9,412) sits above the median, the level
with an even chance of ending above or below it (8,561).

**1b. The average payout.** Split the possible endings into the note's three
zones, and weight what the note pays in each by how likely it is (the section
"Checking the chances and averages" below shows how each figure is
calculated):

| S&P 500 on Sep 30, 2032 | Chance | Average payout there | Chance × payout |
|---|---|---|---|
| Below the start (under 7,551.81) | 38.7% | $1,000.00 (protected) | $386.67 |
| From the start to the cap (7,551.81 to 12,199.95) | 40.5% | $1,268.60 | $514.30 |
| Above the cap | 20.8% | $1,615.50 | $335.90 |
| **Average payout** | | | **$1,236.87** |

**1c. In today's dollars, at the Treasury rate alone.** $1,236.87 paid in
6.0575 years: the discount factor is e^(−0.04843 × 6.0575) = 0.74575, so it's
worth 1,236.87 × 0.74575 = **$922.40** today.

**1d. The spread makes it match the bank.** Morgan Stanley says $939.00, more
than $922.40, so it must discount at slightly *less* than the Treasury rate:
its spread is negative. The spread is the number that makes
1,236.87 × e^(−(0.04843 + spread) × 6.0575) equal 939.00:

```
spread = ln(1,236.87 ÷ 939.00) ÷ 6.0575 − 0.04843
       = 0.27552 ÷ 6.0575 − 0.04843
       = 0.04548 − 0.04843
       = −0.00295, which is −29.5 bp (the app, on the whole Treasury curve: −29.49 bp)
```

A little below Treasuries is normal: banks fund and hedge off swap rates,
which sit below them.

**1e. Why volatility can't explain the gap.** This note's value barely changes
with volatility: at 13.71%, 17.71% and 21.71% it's worth $944.32, $939.00 and
$932.58, about $1.50 per point. So the difference between $922.40 and $939.00
has to be the spread.

**1f. One spread for the bank.** Each of Morgan Stanley's eight protected notes
is worked out the same way, on its own trade date:

| Note | Trade date | Its spread |
|---|---|---|
| 61781TCK7 | Oct 26, 2026 | −42.01 bp |
| 61781DLG1 | Aug 13, 2026 | −29.57 bp |
| 61781DH43 | Sep 16, 2026 | −29.49 bp |
| 61781TFS7 | Oct 28, 2026 | −27.58 bp |
| 61781L7M6 | Oct 27, 2026 | −23.93 bp |
| 61781LZY9 | Oct 27, 2026 | −22.79 bp |
| 61781L2Q2 | Oct 27, 2026 | −18.67 bp |
| 61781D3M8 | Aug 31, 2026 | +0.27 bp |

The median of eight is the average of the middle two:
(−27.58 + −23.93) ÷ 2 = **−25.75 bp**. That's Morgan Stanley's spread for its
other notes. The median is used, not the average, so one unusual note (like
the +0.27 bp) can't pull it.

## Step 2: another Morgan Stanley note's volatility, holding the spread at −25.75 bp

Most notes' values depend a lot on volatility. With the spread now known, the
volatility is the one thing left to find: the one that makes the model agree
with the bank's estimated value. The note, 61781TPV9 (a "Trigger PLUS"), from
its filing:

| Term | Value |
|---|---|
| Priced (trade date) | November 13, 2026 |
| Start level | 7,561.67, the S&P 500's close that day |
| Final valuation date | November 30, 2032: 2,209 days, 6.0521 years |
| Paid | December 3, 2032: 2,212 days, 6.0603 years |
| Above the start | $1,000 plus 1.45 × the gain, at most $1,850 (reached at 11,994.37, +58.62%) |
| From 85% of the start (6,427.42) up to the start | $1,000 |
| Below 85% of the start | the whole fall from the start: ending at 70% pays $700 |
| Bank's estimated value | $941.90 per $1,000 |

The market on November 13, 2026:

- **VIX's close: 19.30%.**
- **Skew allowance: +6.00 points.** This note's protection (its barrier) is 15% below the start: 6,427.42 is 15% below 7,561.67. The app adds 4 points for every 10% the barrier sits below the day's level: 4 × 1.5 = 6.00.
- **The market's volatility for this note: 19.30% + 6.00 = 25.30%.**
- **Treasury rate 4.955% a year** (that day's curve at 6.06 years); dividends 1.2%.
- **Spread: −25.75 bp,** Morgan Stanley's from Step 1. So the note is discounted at 4.955% − 0.2575% = 4.6975% a year: a discount factor of e^(−0.046975 × 6.0603) = 0.75225.

**2a. The value at the market's volatility (25.30%),** worked out as in 1a and 1b,
with this note's four zones:

| S&P 500 on Nov 30, 2032 | Chance | Average payout there | Chance × payout |
|---|---|---|---|
| Below the barrier (under 6,427.42) | 37.6% | $581.16 | $218.73 |
| From the barrier to the start | 10.2% | $1,000.00 | $102.13 |
| From the start to the cap level | 27.6% | $1,375.92 | $379.14 |
| Above the cap level | 24.6% | $1,850.00 | $455.00 |
| **Average payout** | | | **$1,155.00** |

In today's dollars: $1,155.00 × 0.75225 = **$868.86**, which is $73.04 below
the bank's $941.90.

**2b. A lower volatility gives the bank's number.** With less volatility, the
S&P 500 is less likely to end below the barrier, where the whole fall is lost.
The same table at 18.09%:

| S&P 500 on Nov 30, 2032 | Chance | Average payout there | Chance × payout |
|---|---|---|---|
| Below the barrier | 25.7% | $664.93 | $170.72 |
| From the barrier to the start | 13.0% | $1,000.00 | $129.85 |
| From the start to the cap level | 38.6% | $1,375.66 | $531.46 |
| Above the cap level | 22.7% | $1,850.00 | $420.07 |
| **Average payout** | | | **$1,252.10** |

In today's dollars: $1,252.10 × 0.75225 = **$941.90**, the bank's number. So
the bank priced this note as if the S&P 500's volatility were about 18.09%.

**2c. How the app finds 18.09%.** No formula gives the volatility directly, so
the app (`solve_vol`) searches. First, it works out the value at a range of
volatilities:

| Volatility | 2% | 10% | 15% | 18% | 21% | 25% | 30% |
|---|---|---|---|---|---|---|---|
| Value | $1,030.56 | $1,012.22 | $971.46 | $942.77 | $912.80 | $871.94 | $820.54 |

$941.90 lies between 18% ($942.77) and 21% ($912.80). Then it halves that
range again and again ("bisection"): try the middle, keep the half that still
contains $941.90, and repeat 30 times:

| Step | Try | Value | So |
|---|---|---|---|
| 1 | 19.5% | $927.89 | value too low: lower the volatility |
| 2 | 18.75% | $935.37 | too low |
| 3 | 18.375% | $939.08 | too low |
| 4 | 18.1875% | $940.93 | too low |
| 5 | 18.09375% | $941.85 | too low |
| 6 | 18.046875% | $942.31 | value too high: raise it |
| … | … | … | … |
| 30 | **18.0888%** | **$941.90** | matched (the app, on the whole curve: 18.087%) |

The note keeps one number from this: its **gap** to the market's volatility,
**18.09% − 25.30% = −7.21 points**. In words: Morgan Stanley priced this note
at 7.21 points less volatility than VIX plus the skew allowance gave that day.

## Step 3: pricing the note on any night after (here, November 30, 2026)

Each night the app takes that night's market, applies the note's gap to the
volatility, and works out the value exactly as in 2a. The real numbers for
November 30, 2026, the latest night (the note's page on the website shows the
same value):

| Input | Value | Where from |
|---|---|---|
| S&P 500 close | 7,344.73 | `feeds/closes_2026-11-30.csv` |
| VIX close | 23.81% | `feeds/vols_2026.csv` |
| Barrier vs. tonight's level | 6,427.42 is 12.49% below 7,344.73 | worked out |
| Skew allowance | 4 × 1.249 = 5.00 points | worked out |
| Market's volatility | 23.81% + 5.00 = 28.81% | worked out |
| **The note's volatility** | **28.81% − 7.21 = 21.59%** | the gap from Step 2 |
| Time left | 2,192 days to November 30, 2032 (6.0055 years); paid in 2,195 days (6.0137 years) | dates |
| Treasury rate | 4.739% a year (that night's curve at 6.01 years) | `feeds/rates_2026.csv` |
| Spread | −25.75 bp | Step 1 |
| Discount factor | e^(−(0.04739 − 0.002575) × 6.0137) = 0.76376 | worked out |

The zones are measured from the note's start (7,561.67), but tonight's
possible endings are centred on tonight's level (7,344.73):

| S&P 500 on Nov 30, 2032 | Chance | Average payout there | Chance × payout |
|---|---|---|---|
| Below the barrier (under 6,427.42) | 34.9% | $617.67 | $215.30 |
| From the barrier to the start | 11.9% | $1,000.00 | $118.73 |
| From the start to the cap level | 31.8% | $1,370.88 | $435.77 |
| Above the cap level | 21.5% | $1,850.00 | $397.42 |
| **Average payout** | | | **$1,167.23** |

**Value on November 30: $1,167.23 × 0.76376 = $891.48** per $1,000 (the app,
on the whole Treasury curve: $891.47).

Why it fell from $941.90 on the first day: the S&P 500 dropped 2.9% (from
7,561.67 to 7,344.73), so it's closer to the barrier, and VIX rose from 19.30%
to 23.81%, which makes a fall through the barrier more likely. Both lower this
note's value.

## Checking the chances and averages

Every "Chance" and "Average payout there" in the tables comes from the bell
curve the model uses for the S&P 500's percentage moves. In a spreadsheet,
for any note and night:

1. **The centre:** m = ln(today's level ÷ start) + (Treasury rate − dividends − volatility² ÷ 2) × years. On the trade date the first part is 0.
2. **The width:** s = volatility × √years.
3. **The chance of ending below a level** (written as a multiple of the start, k: the start is 1, the barrier 0.85): `=NORM.S.DIST((LN(k) - m) / s, TRUE)`.
4. **The chance of ending between two levels:** the chance below the higher one, minus the chance below the lower one.
5. **The average ending level within a zone, times its chance:** `=EXP(m + s^2/2) * (NORM.S.DIST((LN(high) - m)/s - s, TRUE) - NORM.S.DIST((LN(low) - m)/s - s, TRUE))`. Multiply by $1,000 to put it per $1,000 of the note.

Checking Step 1's first zone:

- m = (0.04843 − 0.012 − 0.1771² ÷ 2) × 6.0438 = 0.12540, and s = 0.1771 × √6.0438 = 0.43539.
- Chance below the start (k = 1, and ln 1 = 0): (0 − 0.12540) ÷ 0.43539 = −0.288, and `NORM.S.DIST(-0.288, TRUE)` = **38.7%**.
- Chance below the cap (k = 1.6155): (ln 1.6155 − 0.12540) ÷ 0.43539 = 0.814, and `NORM.S.DIST(0.814, TRUE)` = 79.2%. So the chance of ending between the start and the cap is 79.2% − 38.7% = **40.5%**, and above the cap 100% − 79.2% = **20.8%**.
- In the middle zone the note pays $1,000 × the ending level (1.20 × the start pays $1,200). Step 5's formula with low = 1 and high = 1.6155 gives 1.2463 × (0.6474 − 0.2347) = 0.51430, so that zone adds **$514.30**, and its average payout is $514.30 ÷ 0.4054 = **$1,268.60**.

Each zone uses the note's own payout rule: a fixed amount ($1,000, $1,615.50,
$1,850) is that amount × the zone's chance; a payout that grows with the
index uses step 5 (for the Trigger PLUS above the start: $1,000 × the chance,
plus $1,450 × (step 5's result − the chance)).

## Notes with coupons or calls

A note that pays coupons or can be called early depends on the path the index
takes, not only where it ends, so its zones can't be listed this way. The app
simulates instead: it makes 20,000 possible paths for the index, using the same
bell curve one check date at a time, applies the note's rules on each date
(pay a coupon, call the note, or carry on), puts each path's payments in
today's dollars, and averages. Calibration works the same way: the bank's
spread from Step 1, and the volatility searched for as in Step 2, with
simulated values in place of the zone tables. README.md's section "Simulation,
for notes with coupons or calls" walks through one, path by path.

**Why the search starts with a range of volatilities.** A note's value doesn't
always move one way as volatility rises. A capped buffered note can *gain*
value from 2% to about 10% volatility (the cap hardly matters and the buffer is
rarely reached) before it loses value. So one estimated value can be reached at
two volatilities. Every stretch of the range that crosses it holds an answer,
and the one nearest the market's volatility is used.

**What the gap says.** Morgan Stanley priced a 6-year note at about 18%
volatility, while VIX (which only looks 30 days ahead) plus the fixed skew
allowance gave 25.30%. Volatility over many years, and the extra charge for
protection, are usually lower than over the next month, so the allowance looks
too steep for long notes. The gap absorbs that, so the model matches the bank
on day one and then moves with the market.
