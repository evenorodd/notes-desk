"""Model values for the notes: what each note is worth today, before maturity.

A structured note is a bond from the issuing bank with options built into its
payout. Its model value per $1,000 is the expected payout under the standard
option-pricing assumptions (the underlier moves randomly around the
risk-free rate, less dividends), discounted at the bank's own borrowing rate:
the Treasury rate plus a spread.

Volatility (valuation.Inputs.market builds it each night for each note):
  * the market's at-the-money volatility over the note's remaining life:
    today's (a 30-day volatility index, or a stock's recent moves) fading
    back to its long-run level (horizon_vol);
  * a skew line through it, so each strike has its own volatility (vol_at):
    protection against a fall costs more than upside.

Two methods:
  * Notes paid only at maturity (buffered, protected, trigger growth without a
    call, dual directional, digital): the bond plus the options they're made
    of (replication), each option at its own strike's volatility. With one
    volatility for every strike this equals the average payout over the final
    level, integrated exactly (value_integrated); the tests check that.
  * Notes with coupons or calls: Monte Carlo at one volatility, the skew
    line's value at the barrier. Only the check dates matter, so each path is
    simulated straight from one check date to the next.

Calibration (valuation.py): each bank's spread from its principal-protected
notes, then each other note's at-the-money volatility (the height of the
whole line) so the model matches the issuer's estimated value on the trade
date. The gap to the market's volatility is carried forward.

This is a model value, not a price anyone will pay: a dealer's bid is usually
lower, and the inputs (the skew line's slopes, approximate dividend yields)
are simplifications.
"""

import datetime
import math

try:
    import numpy as np
except ImportError:          # pricing is optional; everything else works without it
    np = None

PATHS = 20000                # Monte Carlo paths (half antithetic)
SEED = 20260101              # fixed, so the same inputs always give the same value
YEAR = 365.0


class PricingError(Exception):
    pass


def available():
    return np is not None


# ---------------------------------------------------------------------------
# The payout rules (the same as note_payout_per_1000 in sql/03_nightly_job.sql)

def payout_per_1000(n, level):
    """What $1,000 returns at maturity (coupons aside) if the underlier finishes
    at `level`: a number or a numpy array of levels."""
    x = np.asarray(level, dtype=float) / float(n["initial_level"])
    x = np.where(np.abs(x - np.round(x, 9)) < 1e-12, np.round(x, 9), x)   # 0.5499999999 -> 0.55, as in SQL
    cap = float(n["cap_pct"]) if n.get("cap_pct") is not None else 1e9
    part = float(n["participation"]) if n.get("participation") is not None else 0.0
    t = n["note_type"]
    if t == "income":
        r = np.where(x >= float(n["barrier_pct"]), 1.0, x)
    elif t == "buffered":
        buf = float(n["buffer_pct"])
        down = float(n["downside_rate"]) if n.get("downside_rate") is not None else 1.0
        r = np.where(x >= 1, 1 + np.minimum(part * (x - 1), cap),
                     np.where(x >= 1 - buf, 1.0, 1 + (x - 1 + buf) * down))
    elif t == "trigger_growth":
        r = np.where(x >= 1, 1 + np.minimum(part * (x - 1), cap),
                     np.where(x >= float(n["barrier_pct"]), 1.0, x))
    elif t == "protected":
        r = 1 + np.minimum(part * np.maximum(x - 1, 0), cap)
    elif t in ("dual_directional", "digital"):
        prot = protection_pct(n)
        if n.get("buffer_pct") is not None:
            down = float(n["downside_rate"]) if n.get("downside_rate") is not None else 1.0
            below = 1 + (x - 1 + float(n["buffer_pct"])) * down
        else:
            below = x                                 # a barrier: the full loss from the start
        if t == "dual_directional":
            up = (1 + float(n["digital_return"]) if n.get("digital_return") is not None
                  else 1 + np.minimum(part * (x - 1), cap))
            r = np.where(x >= 1, up, np.where(x >= prot, 1 + (1 - x), below))
        else:
            r = np.where(x >= digital_level(n), 1 + float(n["digital_return"]),
                         np.where(x >= prot, 1.0, below))
    else:
        raise PricingError(f"no payout rule for note type {t!r}")
    return 1000 * np.maximum(r, 0)


def protection_pct(n):
    """Where the downside starts, as a fraction of the start (None for protected
    notes): the barrier, or the start less the buffer."""
    if n["note_type"] == "protected":
        return None
    if n["note_type"] == "buffered" or (n["note_type"] in ("dual_directional", "digital")
                                        and n.get("buffer_pct") is not None):
        return 1 - float(n["buffer_pct"])
    return float(n["barrier_pct"]) if n.get("barrier_pct") is not None else None


def digital_level(n):
    """Digital notes: the level (fraction of the start) at or above which the
    fixed return is paid."""
    return float(n["digital_level_pct"]) if n.get("digital_level_pct") is not None else 1.0


def kinks(n):
    """Levels (as a fraction of the start) where the payout bends or jumps."""
    t, k = n["note_type"], [1.0]
    if protection_pct(n) is not None:
        k.append(protection_pct(n))
    if t == "digital":
        k.append(digital_level(n))
    if n.get("cap_pct") is not None and n.get("participation") and n.get("digital_return") is None:
        k.append(1 + float(n["cap_pct"]) / float(n["participation"]))
    return sorted(set(x for x in k if x > 0))


def coupon_per_period(n, schedule):
    """Each coupon, as a fraction of principal: the annual rate divided by the
    number of coupon dates a year (monthly, quarterly...)."""
    coupons = [d for d, kinds in schedule if "coupon" in kinds]
    if not coupons or n.get("coupon_rate") is None:
        return 0.0
    years = (n["maturity_date"] - n["trade_date"]).days / YEAR
    per_year = max(1, round(len(coupons) / years))
    return float(n["coupon_rate"]) / per_year


# ---------------------------------------------------------------------------
# Market inputs

class Curve:
    """Treasury par yields by maturity (years), used as continuously
    compounded zero rates, interpolated linearly and flat beyond the ends."""

    def __init__(self, points):
        pts = sorted((float(t), float(y)) for t, y in points if y is not None)
        if not pts:
            raise PricingError("no interest rates")
        self.t = [p[0] for p in pts]
        # Treasury par yields are semi-annual bond yields; convert to continuous.
        self.r = [2 * math.log(1 + p[1] / 2) for p in pts]

    def rate(self, t):
        if t <= self.t[0]:
            return self.r[0]
        if t >= self.t[-1]:
            return self.r[-1]
        for i in range(1, len(self.t)):
            if t <= self.t[i]:
                w = (t - self.t[i - 1]) / (self.t[i] - self.t[i - 1])
                return self.r[i - 1] + w * (self.r[i] - self.r[i - 1])

    def discount(self, t, spread=0.0):
        return math.exp(-(self.rate(t) + spread) * t)


class Market:
    """One night's inputs for one note: underlier level, volatility, dividend
    yield and the Treasury curve.

    `vol` is the at-the-money volatility (a strike at the forward level).
    `skew` is how many volatility points (as a fraction: 0.02 = 2 points) are
    added per 10% a strike sits below the forward, and taken off (half as
    many) per 10% above it: the volatility for each strike lies on that line
    (vol_at)."""

    def __init__(self, date, spot, vol, div, curve, skew=0.0):
        self.date, self.spot, self.vol, self.div, self.curve = date, float(spot), float(vol), float(div), curve
        self.skew = float(skew)

    def bumped(self, spot=1.0, vol=0.0):
        m = Market(self.date, self.spot * spot, self.vol + vol, self.div, self.curve, self.skew)
        for attr in ("market_vol", "short_vol", "long_vol", "vol_source"):
            if hasattr(self, attr):
                setattr(m, attr, getattr(self, attr))
        return m

    def flat(self):
        """The same market with no skew: one volatility for every strike."""
        m = self.bumped()
        m.skew = 0.0
        return m

    def forward(self, t):
        """The underlier's expected level t years out (rates less dividends)."""
        return self.spot * math.exp((self.curve.rate(t) - self.div) * t)

    def vol_at(self, level, t):
        """The volatility for an option struck at `level`, t years out."""
        return _smile(self.vol, self.skew, level / self.forward(t))[0]


# ---------------------------------------------------------------------------
# Cash flows

def remaining_schedule(n, schedule, date):
    """The check dates still ahead: [(date, {"coupon", "call", "maturity"})]."""
    return [(d, kinds) for d, kinds in schedule if d > date]


def _times(dates, date):
    return [(d - date).days / YEAR for d in dates]


def simulate_cashflows(n, schedule, mkt, missed=0, paths=PATHS, seed=SEED):
    """Monte Carlo: for each path, the cash flows (per $1,000) on each remaining
    check date. Returns (times, cash) with cash shaped (paths, dates); the
    discounting is left to the caller, so a spread can be solved for cheaply.
    `missed` = coupons already missed that a memory coupon would still pay."""
    ahead = remaining_schedule(n, schedule, mkt.date)
    if not ahead:
        raise PricingError("no check dates left")
    times = _times([d for d, _ in ahead], mkt.date)
    pay_times = list(times)
    final_pay = (n["maturity_date"] - mkt.date).days / YEAR
    pay_times[-1] = max(final_pay, times[-1])        # the final payout is paid on the maturity date

    # Log-levels on the check dates, simulated exactly from date to date.
    rng = np.random.default_rng(seed)
    half = paths // 2
    z = rng.standard_normal((half, len(times)))
    z = np.concatenate([z, -z])                      # antithetic pairs
    s0, sig, q = mkt.spot, path_vol(n, mkt, times[-1]), mkt.div
    logs, prev_t, prev_drift = np.full(len(z), math.log(s0)), 0.0, 0.0
    levels = np.empty_like(z)
    for i, t in enumerate(times):
        dt = t - prev_t
        drift = mkt.curve.rate(t) * t - q * t        # log of the forward, less log spot
        logs = logs + (drift - prev_drift) - 0.5 * sig * sig * dt + sig * math.sqrt(max(dt, 0)) * z[:, i]
        levels[:, i] = np.exp(logs)
        prev_t, prev_drift = t, drift

    start = float(n["initial_level"])
    coupon = coupon_per_period(n, schedule)
    cb = float(n["coupon_barrier_pct"] if n.get("coupon_barrier_pct") is not None
               else (n.get("barrier_pct") or 0)) * start
    call_at = float(n["autocall_pct"]) * start if n.get("autocall_pct") is not None else None
    premium = float(n["call_premium"]) if n.get("call_premium") is not None else 0.0
    memory = bool(n.get("memory_coupon"))

    cash = np.zeros_like(levels)
    alive = np.ones(len(z), dtype=bool)
    owed = np.full(len(z), float(missed if memory else 0))
    for i, (d, kinds) in enumerate(ahead):
        s = levels[:, i]
        if "coupon" in kinds and coupon:
            paid = alive & (s >= cb)
            cash[:, i] += np.where(paid, 1000 * coupon * (1 + owed), 0.0)
            if memory:
                owed = np.where(paid, 0.0, np.where(alive, owed + 1, owed))
        if "maturity" in kinds:
            cash[:, i] += np.where(alive, payout_per_1000(n, s), 0.0)
            alive[:] = False
        elif "call" in kinds and call_at is not None:
            called = alive & (s >= call_at)
            cash[:, i] += np.where(called, 1000 * (1 + premium), 0.0)
            alive &= ~called
    return np.array(pay_times), cash


def _discounts(curve, times, spread):
    return np.array([curve.discount(t, spread) for t in times])


def value_mc(n, schedule, mkt, spread, missed=0, paths=PATHS):
    times, cash = simulate_cashflows(n, schedule, mkt, missed, paths)
    pv = cash @ _discounts(mkt.curve, times, spread)
    # Each path and its mirror image are one sample, not two: average each pair
    # before measuring the spread, or the error is overstated.
    half = len(pv) // 2
    pairs = (pv[:half] + pv[half:2 * half]) / 2
    return float(pv.mean()), float(pairs.std(ddof=1) / math.sqrt(half))


def maturity_only(n, schedule):
    """True when nothing can happen before maturity: no coupons, no calls."""
    return n.get("autocall_pct") is None and not any(
        "coupon" in k or "call" in k for _, k in schedule)


_GL = None


def _gauss_legendre():
    global _GL
    if _GL is None:
        _GL = np.polynomial.legendre.leggauss(64)
    return _GL


def expected_final(n, mkt, t_obs):
    """E[payout at maturity] under the model, integrated exactly over the final
    level: Gauss-Legendre on each stretch between the payout's kinks."""
    s0, sig = mkt.spot, mkt.vol
    if t_obs <= 0:
        return float(payout_per_1000(n, s0))
    m = math.log(s0) + (mkt.curve.rate(t_obs) - mkt.div - 0.5 * sig * sig) * t_obs
    sd = sig * math.sqrt(t_obs)
    start = float(n["initial_level"])
    breaks = sorted({(math.log(k * start) - m) / sd for k in kinks(n)} | {-12.0, 12.0})
    breaks = [b for b in breaks if -12 <= b <= 12]
    x, w = _gauss_legendre()
    total = 0.0
    for a, b in zip(breaks, breaks[1:]):
        zz = (b - a) / 2 * x + (a + b) / 2
        dens = np.exp(-0.5 * zz * zz) / math.sqrt(2 * math.pi)
        total += (b - a) / 2 * float(np.sum(w * dens * payout_per_1000(n, np.exp(m + sd * zz))))
    return total


def value_exact(n, schedule, mkt, spread):
    """Notes paid only at maturity: the bond plus options they're made of,
    each option at its own strike's volatility (replication). With no skew
    this is exactly the average payout over the final level (expected_final),
    discounted; the tests check that."""
    pieces, _ = replication(n, schedule, mkt, spread)
    return sum(p["value"] for p in pieces), 0.0


def value_integrated(n, schedule, mkt, spread):
    """The same value the long way, at one volatility (mkt.vol for every
    level): the average payout over the final level, discounted."""
    ahead = remaining_schedule(n, schedule, mkt.date)
    final = next((d for d, k in ahead if "maturity" in k), None)
    if final is None:
        raise PricingError("no final valuation date left")
    t_obs = (final - mkt.date).days / YEAR
    t_pay = max((n["maturity_date"] - mkt.date).days / YEAR, t_obs)
    return expected_final(n, mkt, t_obs) * mkt.curve.discount(t_pay, spread)


def value(n, schedule, mkt, spread, missed=0):
    """(model value per $1,000, Monte Carlo standard error; 0 when exact)."""
    if maturity_only(n, schedule):
        return value_exact(n, schedule, mkt, spread)
    return value_mc(n, schedule, mkt, spread, missed)


def greeks(n, schedule, mkt, spread, missed=0):
    """How the value moves: per 1% move in the underlier (delta) and per
    volatility point (vega), both per $1,000. Bumps reuse the same random
    numbers, so Monte Carlo noise mostly cancels."""
    up = value(n, schedule, mkt.bumped(spot=1.01), spread, missed)[0]
    dn = value(n, schedule, mkt.bumped(spot=0.99), spread, missed)[0]
    vu = value(n, schedule, mkt.bumped(vol=0.01), spread, missed)[0]
    vd = value(n, schedule, mkt.bumped(vol=-0.01), spread, missed)[0]
    return (up - dn) / 2, (vu - vd) / 2


def solve_spread(n, schedule, mkt, target, missed=0):
    """The spread over Treasuries at which the model value equals `target`
    (the issuer's estimated value). The value falls as the spread rises, so
    bisection is safe; Monte Carlo cash flows are simulated once."""
    if maturity_only(n, schedule):
        ahead = remaining_schedule(n, schedule, mkt.date)
        final = next(d for d, k in ahead if "maturity" in k)
        t_obs = (final - mkt.date).days / YEAR
        t_pay = max((n["maturity_date"] - mkt.date).days / YEAR, t_obs)
        # Every piece is paid on the maturity date, so the value at spread s is
        # the value at no spread times exp(-s t):  s = ln(v0 / target) / t.
        v0 = value_exact(n, schedule, mkt, 0.0)[0]
        return math.log(v0 / float(target)) / t_pay
    times, cash = simulate_cashflows(n, schedule, mkt, missed)

    def pv(s):
        return float((cash @ _discounts(mkt.curve, times, s)).mean())
    lo, hi = -0.10, 0.50
    if not pv(hi) <= float(target) <= pv(lo):
        raise PricingError(f"no spread between {lo:.0%} and {hi:.0%} matches the estimated value {target}")
    for _ in range(60):
        mid = (lo + hi) / 2
        if pv(mid) > float(target):
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


MAX_GAP_DAYS = 7            # a return across a longer gap in the prices isn't a daily move


def realized_vol(closes, window=252, minimum=60):
    """Annualized volatility of daily log returns over the last `window`
    closes, given as (date, close) pairs, oldest first. Returns across a gap
    of more than a week (missing prices) are left out. None if fewer than
    `minimum` returns remain."""
    recent = closes[-(window + 1):]
    r = [math.log(float(b) / float(a)) for (da, a), (db_, b) in zip(recent, recent[1:])
         if (db_ - da).days <= MAX_GAP_DAYS]
    if len(r) < minimum:
        return None
    return float(np.std(r, ddof=1) * math.sqrt(252))


EWMA_LAMBDA = 0.97            # weight on yesterday's variance: recent weeks count most (half-life ~23 days)


def ewma_vol(closes, lam=EWMA_LAMBDA, window=252, minimum=60):
    """Annualized volatility with recent days weighted more (exponentially
    weighted moving average), from (date, close) pairs, oldest first. Returns
    across a gap of more than a week are left out. None if too few."""
    recent = closes[-(window + 1):]
    r = [math.log(float(b) / float(a)) for (da, a), (db_, b) in zip(recent, recent[1:])
         if (db_ - da).days <= MAX_GAP_DAYS]
    if len(r) < minimum:
        return None
    var = float(np.var(r[:20], ddof=1))          # start from the first month's variance
    for x in r[20:]:
        var = lam * var + (1 - lam) * x * x
    return math.sqrt(var * 252)


# ---------------------------------------------------------------------------
# Volatility over a note's life: today's level fades back to the long-run level
#
# Volatility comes in bursts that die away: after a spike the market expects
# it to drift back to its usual level, halfway in about HALF_LIFE_DAYS. A note
# lives for years, so what matters is the average variance over its remaining
# life, not today's. With variance v0 now, long-run variance vL and fading
# speed k = ln 2 / half-life, the average over the next T years is
#     vL + (v0 - vL) * (1 - exp(-k T)) / (k T)
# (the GARCH variance term structure). A volatility index such as the VIX is
# itself an average over its own 30 days, so it's first scaled to "now" by
# the same formula at 30 days.

HALF_LIFE_DAYS = 61          # used until it's fitted from VIX and VIX3M (fit_half_life)
VIX_DAYS = 30                # the VIX, VXN, RVX and VXD look 30 days ahead
VIX3M_DAYS = 91              # the VIX3M looks three months ahead


def fade(t, half_life_days):
    """Average over the next t years of a gap that halves every
    half_life_days: (1 - exp(-k t)) / (k t). 1 for t = 0; falls toward 0."""
    k = math.log(2) / (half_life_days / YEAR)
    kt = k * max(t, 0.0)
    return 1.0 if kt < 1e-9 else (1 - math.exp(-kt)) / kt


def horizon_vol(short_vol, long_vol, t, half_life_days, short_days=0):
    """The average volatility over the next t years. `short_vol` is today's
    (a 30-day index has short_days = 30, a recent-weighted average of daily
    moves 0); `long_vol` is the level it fades back to. Without a long-run
    level, today's volatility is used for the whole life."""
    if long_vol is None or short_vol is None:
        return short_vol
    vL, vs = long_vol ** 2, short_vol ** 2
    now = vL + (vs - vL) / fade(short_days / YEAR, half_life_days)      # variance today
    v = vL + (now - vL) * fade(t, half_life_days)
    return math.sqrt(max(v, 0.0001))


def fit_half_life(rows, low=10, high=365):
    """The half-life (whole days) that best turns the 30-day index into the
    3-month one: rows of (VIX, VIX3M, long-run vol) on the same days. Returns
    (half-life, rows used), or (None, 0) with too few rows."""
    rows = [r for r in rows if None not in r]
    if len(rows) < 60:
        return None, 0
    v1, v3, lr = (np.array(c, dtype=float) for c in zip(*rows))
    vL = lr * lr
    best = None
    for h in range(low, high + 1):
        # horizon_vol(v1, lr, 3 months, h, 30 days) for every row at once
        ratio = fade(VIX3M_DAYS / YEAR, h) / fade(VIX_DAYS / YEAR, h)
        pred = np.sqrt(np.maximum(vL + (v1 * v1 - vL) * ratio, 0.0001))
        err = float(np.sum((pred - v3) ** 2))
        if best is None or err < best[0]:
            best = (err, h)
    return best[1], len(rows)


# The option market charges more volatility for protection far below the
# market than for upside far above it (the "skew"). The volatility for each
# strike lies on a line through the at-the-money volatility (a strike at the
# forward, the level the market is expected to reach by then): rising this
# much per 10% below the forward for an option a year out, and falling half
# as fast above it (the upside is flatter). The line flattens for longer
# options, roughly with the square root of time: half as steep at 4 years.
# Conventions, not data: the issuer's estimated value then sets the height of
# the line for each note.
SKEW_1Y_PER_10PCT = {"index": 0.035, "stock": 0.02}
UPSIDE_SKEW = 0.5                   # above the forward, this fraction of the slope
SKEW_SHORTEST_YEARS = 0.25          # no steeper than at 3 months
MONEYNESS_RANGE = (0.4, 1.6)        # the line is flat beyond 40% and 160% of the forward
VOL_FLOOR = 0.03


def skew_slope(t, is_index):
    """Volatility points (as a fraction) per 10% of moneyness, for t years."""
    return SKEW_1Y_PER_10PCT["index" if is_index else "stock"] / math.sqrt(max(t, SKEW_SHORTEST_YEARS))


def _smile(atm, skew, moneyness):
    """(volatility, its slope per unit of moneyness) at moneyness = strike /
    forward: atm + skew * 10 * (1 - moneyness) below the forward, half as
    steep above, flat outside MONEYNESS_RANGE and never below VOL_FLOOR."""
    m = min(max(moneyness, MONEYNESS_RANGE[0]), MONEYNESS_RANGE[1])
    slope = skew * 10 * (1 if m < 1 else UPSIDE_SKEW)
    v = atm + slope * (1 - m)
    if v <= VOL_FLOOR:
        return VOL_FLOOR, 0.0
    inside = MONEYNESS_RANGE[0] < moneyness < MONEYNESS_RANGE[1]
    return v, (-slope if inside else 0.0)


def protection_level(n):
    """Where the note's downside starts, as a level, or None (protected notes)."""
    p = protection_pct(n)
    return None if p is None else float(n["initial_level"]) * p


def path_vol(n, mkt, t):
    """The one volatility a simulated note (coupons or calls) runs at: the
    line's value at its barrier or buffer on the final valuation date (t
    years out), where the investor's risk sits; at-the-money for notes with
    no downside."""
    k = protection_level(n)
    return mkt.vol if k is None else mkt.vol_at(k, t)


# Volatilities tried first when solving, to find where the answer lies.
VOL_GRID = (0.02, 0.03, 0.04, 0.05, 0.06, 0.08, 0.10, 0.12, 0.15, 0.18, 0.21, 0.25, 0.30, 0.35,
            0.40, 0.50, 0.60, 0.75, 0.90, 1.10, 1.35, 1.65, 2.0)


def solve_vol(n, schedule, mkt, spread, target, missed=0):
    """The volatility at which the model value equals `target` (the issuer's
    estimated value), holding the spread.

    A note's value doesn't always move one way with volatility: a capped
    buffered note gains value from 2% to about 10% (the cap hardly bites, the
    buffer is rarely reached) and loses it above. So the value is first worked
    out on a grid from 2% to 200%; every stretch where it crosses the target
    holds an answer, and the one nearest the market's volatility is used.
    Then bisection narrows that stretch down. Monte Carlo uses the same random
    numbers at every step, so the value is smooth in volatility."""
    def v(sig):
        return value(n, schedule, mkt.bumped(vol=sig - mkt.vol), spread, missed)[0]
    target = float(target)
    grid = [(s, v(s)) for s in VOL_GRID]
    found = [(a, b, fa, fb) for (a, fa), (b, fb) in zip(grid, grid[1:])
             if min(fa, fb) <= target <= max(fa, fb)]
    if not found:
        low, high = min(f for _, f in grid), max(f for _, f in grid)
        raise PricingError(f"no volatility between {VOL_GRID[0]:.0%} and {VOL_GRID[-1]:.0%} gives {target:,.2f} "
                           f"(the model ranges from {low:,.2f} to {high:,.2f})")
    lo, hi, f_lo, f_hi = min(found, key=lambda x: abs((x[0] + x[1]) / 2 - mkt.vol))
    rising = f_hi > f_lo
    for _ in range(30):              # to within 0.0000002 of a volatility point
        mid = (lo + hi) / 2
        if (v(mid) < float(target)) == rising:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


# ---------------------------------------------------------------------------
# The note as a bond plus options

def _nd(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def _undiscounted(kind, f, k, sig, t, dsig_dk=0.0):
    """Expected payoff (per unit of the underlier's move x = level / start) of
    a call, put, digital call or digital put struck at k, when x's forward is
    f: Black's formula, before discounting.

    A digital is the limit of a tight call spread, so when the volatility
    changes with the strike (dsig_dk, per unit of k) it picks up the call's
    sensitivity to volatility times that slope: with the usual skew (falling
    with the strike) a digital call is worth more than N(d2) says."""
    sd = sig * math.sqrt(t)
    d1 = (math.log(f / k) + 0.5 * sd * sd) / sd
    d2 = d1 - sd
    if kind in ("digital call", "digital put"):
        vega = f * math.exp(-0.5 * d1 * d1) / math.sqrt(2 * math.pi) * math.sqrt(t)
        up = min(max(_nd(d2) - vega * dsig_dk, 0.0), 1.0)       # pays if x finishes above k
        return up if kind == "digital call" else 1 - up
    return {"call": f * _nd(d1) - k * _nd(d2),
            "put": k * _nd(-d2) - f * _nd(-d1)}[kind]


def replication(n, schedule, mkt, spread):
    """The note split into a bond and options, each valued with Black-Scholes
    and discounted at the issuer's rate (the bank owes every piece). Returns
    (pieces, static): each piece a dict with kind ('bond', 'call', 'put',
    'digital call', 'digital put'), side (+1 bought by the investor, -1
    sold), strike (a fraction of the start, None for the bond), amount
    (dollars per $1,000: the size of an option, or what a digital or the bond
    pays), date it settles, vol (the volatility it's valued at) and value per
    $1,000.

    For notes paid only at maturity (static=True) each option is valued at its
    own strike's volatility (Market.vol_at) and the pieces are the model value.
    For notes with coupons or calls they're the note as if it were never
    called and coupons had no memory, at the one volatility the simulation
    uses (path_vol); the simulation's value less their total is what the call
    and memory features are worth."""
    ahead = remaining_schedule(n, schedule, mkt.date)
    final = next((d for d, k in ahead if "maturity" in k), None)
    if final is None:
        raise PricingError("no final valuation date left")
    start = float(n["initial_level"])
    x0 = mkt.spot / start
    static = maturity_only(n, schedule)
    one_vol = None if static else path_vol(n, mkt, (final - mkt.date).days / YEAR)

    def piece(kind, side, strike, amount, obs, pay=None):
        t = max((obs - mkt.date).days / YEAR, 1e-6)
        tp = max(((pay or obs) - mkt.date).days / YEAR, t)
        df = mkt.curve.discount(tp, spread)
        sig = None
        if kind == "bond":
            v = amount * df
        else:
            f = x0 * math.exp((mkt.curve.rate(t) - mkt.div) * t)
            if one_vol is not None:
                sig, slope = one_vol, 0.0
            else:
                sig, slope = _smile(mkt.vol, mkt.skew, strike / f)
                slope /= f                     # per unit of the strike (a fraction of the start)
            v = amount * df * _undiscounted(kind, f, strike, sig, t, slope)
        return {"kind": kind, "side": side, "strike": strike, "amount": amount,
                "date": pay or obs, "vol": sig, "value": side * v}

    mat, t = n["maturity_date"], n["note_type"]
    out = [piece("bond", 1, None, 1000.0, final, mat)]
    part = float(n["participation"]) if n.get("participation") is not None else 0.0
    if t in ("buffered", "trigger_growth", "protected") and part:
        out.append(piece("call", 1, 1.0, 1000 * part, final, mat))
        if n.get("cap_pct") is not None:
            out.append(piece("call", -1, 1 + float(n["cap_pct"]) / part, 1000 * part, final, mat))
    if t == "buffered":
        buf = float(n["buffer_pct"])
        down = float(n["downside_rate"]) if n.get("downside_rate") is not None else 1.0
        out.append(piece("put", -1, 1 - buf, 1000 * down, final, mat))
        floor = 1 - buf - 1 / down          # where the loss would pass $1,000; the payout stops at zero
        if floor > 0:
            out.append(piece("put", 1, floor, 1000 * down, final, mat))
    elif t in ("income", "trigger_growth"):
        b = float(n["barrier_pct"])
        # Below the barrier the investor gets the level itself: lose the put's
        # (barrier - level) and the jump (1 - barrier) at the barrier.
        out.append(piece("put", -1, b, 1000.0, final, mat))
        out.append(piece("digital put", -1, b, 1000 * (1 - b), final, mat))
    elif t in ("dual_directional", "digital"):
        prot = protection_pct(n)
        buffered = n.get("buffer_pct") is not None
        down = (float(n["downside_rate"]) if n.get("downside_rate") is not None else 1.0) if buffered else 1.0
        # With a barrier, everything from the start down is lost below it: the
        # extra jump (1 - barrier) on top of the losses past it.
        jump = 0.0 if buffered else 1 - prot
        if t == "dual_directional":
            dr = n.get("digital_return")
            if dr is not None:
                out.append(piece("digital call", 1, 1.0, 1000 * float(dr), final, mat))
            elif part:
                out.append(piece("call", 1, 1.0, 1000 * part, final, mat))
                if n.get("cap_pct") is not None:
                    out.append(piece("call", -1, 1 + float(n["cap_pct"]) / part, 1000 * part, final, mat))
            # The fall paid as a gain down to the buffer or barrier: a put at the
            # start, less a put at the protection level (which also pays for the
            # losses past it), less the gain falling away below it.
            out.append(piece("put", 1, 1.0, 1000.0, final, mat))
            out.append(piece("put", -1, prot, 1000 * (1 + down), final, mat))
            out.append(piece("digital put", -1, prot, 1000 * ((1 - prot) + jump), final, mat))
        else:
            out.append(piece("digital call", 1, digital_level(n), 1000 * float(n["digital_return"]), final, mat))
            out.append(piece("put", -1, prot, 1000 * down, final, mat))
            if jump:
                out.append(piece("digital put", -1, prot, 1000 * jump, final, mat))
        floor = prot - 1 / down if buffered else 0     # where the payout would pass zero
        if floor > 0:
            out.append(piece("put", 1, floor, 1000 * down, final, mat))
    coupon = coupon_per_period(n, schedule)
    if t == "income" and coupon:
        cb = float(n["coupon_barrier_pct"] if n.get("coupon_barrier_pct") is not None else n["barrier_pct"])
        for d, kinds in ahead:
            if "coupon" in kinds:
                out.append(piece("digital call", 1, cb, 1000 * coupon, d, mat if d == final else None))
    return out, static


def bs_call(s, k, t, r, q, sig):
    """Black-Scholes call, for the tests."""
    d1 = (math.log(s / k) + (r - q + 0.5 * sig * sig) * t) / (sig * math.sqrt(t))
    d2 = d1 - sig * math.sqrt(t)
    nd = lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))
    return s * math.exp(-q * t) * nd(d1) - k * math.exp(-r * t) * nd(d2)


def years_between(a, b):
    return (b - a).days / YEAR


def as_date(d):
    return d if isinstance(d, datetime.date) else datetime.date.fromisoformat(str(d))
