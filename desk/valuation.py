"""Model values in the database: loads the inputs, calibrates, and values every
note in the book for a night. The maths is in pricing.py; this file only
gathers inputs and stores results.

Calibration, in two steps (README.md, "Model values"):
  1. One credit spread per bank, from its notes that barely depend on
     volatility: principal-protected notes ("anchors"). Each anchor's spread is solved so it matches its
     estimated value; the bank's spread is their median.
  2. With the bank's spread fixed, each note is solved for the at-the-money
     volatility (the height of its skew line) that matches its estimated
     value on the trade date: the issuer-implied volatility. Its gap to the
     market's volatility that day is kept, and added to the market's
     volatility every night after.

The market's volatility for a note is its average over the note's remaining
life: today's (VIX, VXN, RVX, VXD, or a stock's recent moves) fading back to
the long-run level, at a half-life fitted to the VIX against the VIX3M.

    python3 notes_desk.py explain 61781TPV9      every number behind one note's value

    python3 notes_desk.py price 2026-11-25     value one night (normally done by nightly)
    python3 notes_desk.py price --all          value every night that has run

Inputs, all plain files you can check:
  feeds/rates_YEAR.csv              Treasury par yields (fetch-rates)
  feeds/history_YEAR.csv            closes before the book starts (fetch-history), for volatility
  feeds/vols_YEAR.csv               VIX, VXN, RVX and VXD: the market's volatility for SPX, NDX, RTY, INDU;
                                    VIX3M for how fast it fades (fetch-vols; ten years for the long run)
  real_notes/dividend_yields.csv    expected dividend yield per underlier (approximate)
  real_notes/estimated_values.csv   each issuer's estimated value on the trade date, from its filing
"""

import collections
import csv
import datetime
import statistics

from . import FEEDS_DIR, NOTES_DIR, SQL_DIR, DeskError, csvfiles, db, pricing
from .textable import table

DIVIDENDS_CSV = NOTES_DIR / "dividend_yields.csv"
ESTIMATES_CSV = NOTES_DIR / "estimated_values.csv"
RATES_STALE_DAYS = 10        # use the latest Treasury curve within this many days
# Market-linked CDs are FDIC-insured deposits: discounted at the Treasury rate,
# with no bank spread (the insurance covers up to $250,000 per depositor).
INSURED_SPREAD = 0.0
MODEL = "issuer spread (protected notes) + implied vol level, horizon vol and skew"
INDEXES = {"SPX", "NDX", "RTY", "INDU"}
VOL_INDEX = {"SPX": "VIX", "NDX": "VXN", "RTY": "RVX", "INDU": "VXD"}
# How far back the long-run volatility looks: years of a volatility index,
# years of an underlier's own closes.
LONG_RUN_YEARS = (10, 3)
# A bank spread outside this range isn't believable. A little below Treasuries
# is normal: banks fund and hedge off swap rates, which sit below them.
SPREAD_BAND = (-0.005, 0.025)


def ensure_tables(conn):
    db.run_file(conn, SQL_DIR / "05_pricing.sql")


def _changed(conn, path):
    """True (and remembered) if this file is new or has changed since it was loaded."""
    st = path.stat()
    sig = f"{st.st_size}:{int(st.st_mtime)}"
    if db.scalar(conn, "select signature from pricing_input_files where filename = %s", (path.name,)) == sig:
        return False
    db.run(conn, """insert into pricing_input_files (filename, signature) values (%s, %s)
                    on conflict (filename) do update set signature = excluded.signature""", (path.name, sig))
    return True


def load_inputs(conn):
    """Rate files into treasury_rates; history files into market_data (never
    over a close that a nightly price file already loaded). Each file is
    loaded only when it's new or has changed."""
    from .rates import read_rate_file
    for path in sorted(FEEDS_DIR.glob("rates_*.csv")):
        if _changed(conn, path):
            db.run_many(conn, """insert into treasury_rates (rate_date, tenor_years, yield) values (%s, %s, %s)
                                 on conflict (rate_date, tenor_years) do update set yield = excluded.yield""",
                        read_rate_file(path))
    from .rates import read_vol_file
    for path in sorted(FEEDS_DIR.glob("vols_*.csv")):
        if _changed(conn, path):
            db.run_many(conn, """insert into index_vols (vol_date, index_code, vol) values (%s, %s, %s)
                                 on conflict (vol_date, index_code) do update set vol = excluded.vol""",
                        read_vol_file(path))
    known = {r[0] for r in db.rows(conn, "select index_code from indices")}
    for path in sorted(FEEDS_DIR.glob("history_*.csv")):
        if _changed(conn, path):
            rows = [r for r in csvfiles.read_prices(path) if r["index_code"] in known]
            db.run_many(conn, """insert into market_data (index_code, price_date, close) values (%s, %s, %s)
                                 on conflict (index_code, price_date) do nothing""",
                        [(r["index_code"], r["price_date"], r["close"]) for r in rows])
    conn.commit()


def _read_csv(path, key, value):
    if not path.exists():
        return {}
    with open(path, newline="", encoding="utf-8") as fh:
        return {r[key].strip(): float(r[value]) for r in csv.DictReader(fh) if r.get(value, "").strip()}


class Inputs:
    """Everything pricing needs from the database, read once and cached."""

    def __init__(self, conn):
        self.conn = conn
        self.dividends = _read_csv(DIVIDENDS_CSV, "index_code", "dividend_yield")
        self.estimates = _read_csv(ESTIMATES_CSV, "cusip", "estimated_value")
        cols = [r[0] for r in db.rows(conn, """select column_name from information_schema.columns
                                                where table_name = 'notes' order by ordinal_position""")]
        self.notes = {r[0]: dict(zip(cols, r)) for r in db.rows(conn, f"select {', '.join(cols)} from notes")}
        self.issuer = dict(db.rows(conn, "select n.note_id, i.name from notes n join issuers i using (issuer_id)"))
        ivols = collections.defaultdict(list)
        for d, code, v in db.rows(conn, "select vol_date, index_code, vol from index_vols order by 1"):
            ivols[code].append((d, float(v)))
        self.index_vols = ivols
        sched = collections.defaultdict(lambda: collections.defaultdict(set))
        for nid, d, kind in db.rows(conn, "select note_id, obs_date, kind from observation_dates"):
            sched[nid][d].add(kind)
        self.schedule = {nid: sorted((d, k) for d, k in by.items()) for nid, by in sched.items()}
        closes = collections.defaultdict(list)
        for code, d, c in db.rows(conn, "select index_code, price_date, close from market_data order by 1, 2"):
            closes[code].append((d, float(c)))
        self.closes = closes
        curves = collections.defaultdict(list)
        for d, t, y in db.rows(conn, "select rate_date, tenor_years, yield from treasury_rates order by 1, 2"):
            curves[d].append((float(t), float(y)))
        self.curve_dates = sorted(curves)
        self.curves = curves
        self._built, self._long_run, self._half_life, self._squares = {}, {}, None, {}

    def first_close(self, code):
        """The first date with a close for this underlier (the start of the history)."""
        series = self.closes.get(code)
        return series[0][0] if series else datetime.date.max

    def curve(self, d):
        """The latest Treasury curve on or before d (within RATES_STALE_DAYS)."""
        import bisect
        i = bisect.bisect_right(self.curve_dates, d) - 1
        if i < 0 or (d - self.curve_dates[i]).days > RATES_STALE_DAYS:
            return None
        day = self.curve_dates[i]
        if day not in self._built:
            self._built[day] = pricing.Curve(self.curves[day])
        return self._built[day]

    def closes_upto(self, code, d):
        import bisect
        series = self.closes.get(code, [])
        i = bisect.bisect_right(series, (d, float("inf")))
        return series[:i]

    def close_on(self, code, d):
        s = self.closes_upto(code, d)
        return s[-1][1] if s and s[-1][0] == d else None

    def _index_vol(self, code, d):
        import bisect
        s = self.index_vols.get(code, [])
        i = bisect.bisect_right(s, (d, float("inf"))) - 1
        return s[i][1] if i >= 0 and (d - s[i][0]).days <= 7 else None

    def atm_vol(self, code, d):
        """The market's at-the-money volatility for an underlier on date d, and
        where it came from: the volatility index (VIX, VXN, RVX, VXD) for the four
        indexes when there's one within a week, otherwise the recent-weighted
        volatility of its own prices. Both describe the next few weeks."""
        if code in INDEXES:
            v = self._index_vol(code, d)
            if v is not None:
                return v, VOL_INDEX[code]
        v = pricing.ewma_vol(self.closes_upto(code, d))
        return v, "recent prices"

    def long_run_vol(self, code, d, source=None):
        """The level volatility fades back to, from what's on file up to d: a
        volatility index's average (in variance) over up to LONG_RUN_YEARS[0]
        years, or the underlier's own volatility over up to LONG_RUN_YEARS[1]
        years of closes. None with too little history."""
        source = source or self.atm_vol(code, d)[1]
        key = (code, d, source)
        if key not in self._long_run:
            if source in VOL_INDEX.values():
                import bisect
                series = self.index_vols.get(code, [])
                if code not in self._squares:              # running totals of the squares, for speed
                    total, sums = 0.0, [0.0]
                    for _, v in series:
                        total += v * v
                        sums.append(total)
                    self._squares[code] = sums
                since = d - datetime.timedelta(days=round(LONG_RUN_YEARS[0] * 365.25))
                i = bisect.bisect_left(series, (since, -1.0))
                j = bisect.bisect_right(series, (d, float("inf")))
                sums = self._squares[code]
                lr = ((sums[j] - sums[i]) / (j - i)) ** 0.5 if j - i >= 120 else None
            else:
                lr = pricing.realized_vol(self.closes_upto(code, d), window=252 * LONG_RUN_YEARS[1],
                                          minimum=120)
            self._long_run[key] = lr
        return self._long_run[key]

    @property
    def half_life(self):
        return self.fade(refit=False)

    def fade(self, refit=False):
        """(half-life in days, how it was set): fitted to the VIX against the
        VIX3M on every day both are on file, or pricing.HALF_LIFE_DAYS without
        them. Each pricing run fits it again and saves it (vol_fade); pages
        read the saved one."""
        if self._half_life is None and not refit:
            row = db.rows(self.conn, "select half_life_days, source from vol_fade")
            if row:
                self._half_life = (int(row[0][0]), row[0][1])
        if self._half_life is None or refit:
            three = dict(self.index_vols.get("SPX_3M", []))
            rows = [(v, three[vd], self.long_run_vol("SPX", vd, "VIX"))
                    for vd, v in self.index_vols.get("SPX", []) if vd in three]
            h, used = pricing.fit_half_life(rows)
            self._half_life = (h, f"fitted to the VIX and VIX3M on {used:,} days") if h else (
                pricing.HALF_LIFE_DAYS, "the default: no VIX3M on file, so run fetch-vols")
            if refit:
                db.run(self.conn, """insert into vol_fade (id, half_life_days, source) values (1, %s, %s)
                                     on conflict (id) do update set half_life_days = excluded.half_life_days,
                                         source = excluded.source, fitted_at = now()""", self._half_life)
        return self._half_life

    def final_years(self, note, d):
        """Years from d to the note's final valuation date."""
        sched = self.schedule.get(note["note_id"], [])
        final = max((od for od, k in sched if "maturity" in k), default=note["maturity_date"])
        return max(pricing.years_between(d, final), 0.0)

    def market(self, note, d, spot, offset=0.0):
        """A Market for this note on date d, or the reason there isn't one.

        Its at-the-money volatility is the market's average over the note's
        remaining life (today's, fading back to the long-run level), plus the
        note's issuer-implied gap (offset). The skew line through it is as
        steep as suits the note's remaining life."""
        curve = self.curve(d)
        if curve is None:
            return None, f"no Treasury rates within {RATES_STALE_DAYS} days of {d} (run fetch-rates)"
        code = note["index_code"]
        short, source = self.atm_vol(code, d)
        if short is None:
            return None, f"not enough {code} price history before {d} for volatility (run fetch-history)"
        t = self.final_years(note, d)
        long = self.long_run_vol(code, d, source)
        days = pricing.VIX_DAYS if source in VOL_INDEX.values() else 0
        market_vol = pricing.horizon_vol(short, long, t, self.half_life[0], days)
        skew = pricing.skew_slope(t, code in INDEXES)
        mkt = pricing.Market(d, spot, max(0.01, market_vol + offset), self.dividends.get(code, 0.0), curve, skew)
        mkt.market_vol, mkt.short_vol, mkt.long_vol, mkt.vol_source = market_vol, short, long, source
        return mkt, None

    def missed_coupons(self, note, d):
        """Memory notes: coupons missed since the last one paid, as of date d."""
        if not note.get("memory_coupon"):
            return 0
        start = float(note["initial_level"])
        cb = float(note["coupon_barrier_pct"] if note.get("coupon_barrier_pct") is not None
                   else note["barrier_pct"]) * start
        owed = 0
        series = self.closes.get(note["index_code"], [])
        for od, kinds in self.schedule.get(note["note_id"], []):
            if od > d or "coupon" not in kinds:
                continue
            # The level on the check date, or the next close if it fell on a holiday.
            level = next((c for cd, c in series if od <= cd <= d), None)
            if level is None:
                continue
            owed = 0 if level >= cb else owed + 1
        return owed


def is_anchor(n, schedule):
    """Notes whose value barely depends on volatility, so their estimated value
    pins down the bank's spread: principal-protected notes. (Buffered notes are
    short a put at the buffer: on real data they move $4-5 per volatility
    point, as much as income notes, so they can't separate the two.)"""
    return (n["note_type"] == "protected" and not n.get("fdic_insured")
            and pricing.maturity_only(n, schedule))


def issuer_spreads(conn, inputs, traded):
    """Step 1: one spread per bank, the median of its anchors' spreads (each
    solved to match its estimated value on its trade date). A bank with no
    anchors gets the book's median. A spread outside SPREAD_BAND is kept but
    flagged: it usually means the volatility inputs are off for those notes."""
    problems, per_bank, own_spread = [], collections.defaultdict(list), {}
    for n in traded:
        sched = inputs.schedule.get(n["note_id"], [])
        ev = inputs.estimates.get(n["cusip"])
        if ev is None or not is_anchor(n, sched):
            continue
        mkt, why = inputs.market(n, n["trade_date"], n["initial_level"])
        if mkt is None:
            problems.append(f"{n['cusip']}: can't use it for its bank's spread: {why}")
            continue
        try:
            own_spread[n["note_id"]] = pricing.solve_spread(n, sched, mkt, ev)
            per_bank[n["issuer_id"]].append(own_spread[n["note_id"]])
        except pricing.PricingError as e:
            problems.append(f"{n['cusip']}: can't use it for its bank's spread: {e}")
    everyone = [s for v in per_bank.values() for s in v]
    book = statistics.median(everyone) if everyone else 0.0
    out = {}
    for iid in sorted({n["issuer_id"] for n in traded}):
        own = per_bank.get(iid)
        spread, source, flag = (statistics.median(own), "own notes", None) if own else (book, "book median", None)
        if not SPREAD_BAND[0] <= spread <= SPREAD_BAND[1]:
            flag = (f"outside the believable range ({SPREAD_BAND[0] * 10000:,.0f} to "
                    f"{SPREAD_BAND[1] * 10000:,.0f} bp): the volatility inputs are probably off for these notes")
            problems.append(f"{source} spread for issuer {iid}: {spread * 10000:,.0f} bp, {flag}")
        out[iid] = (spread, len(own or []), source, flag)
    db.run(conn, "delete from issuer_spreads")
    db.run_many(conn, "insert into issuer_spreads (issuer_id, spread, anchors, source, flag) values (%s, %s, %s, %s, %s)",
                [(iid, s, k, src, f) for iid, (s, k, src, f) in out.items()])
    return {iid: v[0] for iid, v in out.items()}, own_spread, problems


def calibrate(conn, inputs, upto):
    """Calibrates every note traded by `upto` (each needs the closes up to its
    trade date). Step 1 sets each bank's spread. Step 2: the anchors keep
    their own solved spread at the market's volatility (their value hardly
    moves with volatility, so volatility can't explain them); every other note
    takes its bank's spread and is solved for the volatility that matches its
    estimated value, keeping the gap to the market's volatility. A note is
    solved again only when its spread changes (as more of its bank's notes
    trade) or its estimated value does. Returns problems, one line per note."""
    db.run(conn, "delete from note_calibrations where model is distinct from %s", (MODEL,))
    traded = [n for n in inputs.notes.values() if n["trade_date"] <= upto]
    spreads, own_spread, problems = issuer_spreads(conn, inputs, traded)
    done = {nid: (sp, ev) for nid, sp, ev in
            db.rows(conn, "select note_id, spread, estimated_value from note_calibrations")}
    for n in sorted(traded, key=lambda n: n["trade_date"]):
        nid = n["note_id"]
        anchor = nid in own_spread
        insured = bool(n.get("fdic_insured"))
        spread = INSURED_SPREAD if insured else own_spread[nid] if anchor else spreads[n["issuer_id"]]
        ev_now = inputs.estimates.get(n["cusip"])
        if (nid in done and abs(float(done[nid][0]) - spread) < 1e-7
                and (None if done[nid][1] is None else float(done[nid][1])) == ev_now):
            # Solved before with the same spread and the same estimated value.
            continue
        db.run(conn, "delete from note_calibrations where note_id = %s", (nid,))
        mkt, why = inputs.market(n, n["trade_date"], n["initial_level"])
        sched = inputs.schedule.get(nid, [])
        ev = inputs.estimates.get(n["cusip"])
        if mkt is None:
            if n["trade_date"] < inputs.first_close(n["index_code"]):
                # Priced before the price history begins (an older note still in
                # the book): no trade-date inputs to match, so it's valued at the
                # market's volatility with its bank's spread, and flagged.
                db.run(conn, """insert into note_calibrations (note_id, estimated_value, spread, source,
                                    vol_offset, model, flag)
                                values (%s, %s, %s, 'before the history', 0, %s, %s)""",
                       (nid, ev, spread, MODEL, "traded before the price history begins: the market's "
                                                 "volatility, unadjusted"))
            else:
                problems.append(f"{n['cusip']}: can't calibrate: {why}")
            continue
        implied, source, flag = mkt.vol, "filing", None
        if insured:
            source = "insured"
            if ev is not None:
                try:
                    implied = pricing.solve_vol(n, sched, mkt, spread, ev)
                except pricing.PricingError as e:
                    source, flag = "no match", f"{e}; the market's volatility is used, unadjusted"
        elif anchor:
            source = "anchor"
            if not SPREAD_BAND[0] <= spread <= SPREAD_BAND[1]:
                flag = (f"its own spread, {spread * 10000:,.0f} bp, is outside the believable range "
                        f"({SPREAD_BAND[0] * 10000:,.0f} to {SPREAD_BAND[1] * 10000:,.0f} bp)")
        elif ev is None:
            source, flag = "no estimate", "no estimated value in its filing: the market's volatility, unadjusted"
        else:
            try:
                implied = pricing.solve_vol(n, sched, mkt, spread, ev)
            except pricing.PricingError as e:
                source, flag = "no match", f"{e}; the market's volatility is used, unadjusted"
                problems.append(f"{n['cusip']}: {flag}")
        t = pricing.years_between(n["trade_date"], n["maturity_date"])
        db.run(conn, """insert into note_calibrations (note_id, estimated_value, spread, source, vol, market_vol,
                            vol_offset, rate, model, flag, short_vol, long_vol, skew)
                        values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
               (nid, ev, spread, source, implied, mkt.vol, implied - mkt.vol, mkt.curve.rate(t), MODEL, flag,
                mkt.short_vol, mkt.long_vol, mkt.skew))
    conn.commit()
    return problems


def price_night(conn, inputs, d, greeks=True):
    """Values every note in the book on date d. Returns (priced, problems)."""
    cal = {nid: (float(s), float(o or 0)) for nid, s, o in
           db.rows(conn, "select note_id, spread, vol_offset from note_calibrations")}
    live = db.rows(conn, """select s.note_id, s.index_level from note_daily_status s
                            join notes n using (note_id)
                            where s.run_date = %s and (n.closed_date is null or n.closed_date > %s)""", (d, d))
    db.run(conn, "delete from note_valuations where run_date = %s", (d,))
    rows, problems = [], []
    for nid, level in live:
        n = inputs.notes[nid]
        if nid not in cal:
            problems.append(f"{n['cusip']}: not calibrated")
            continue
        spread, offset = cal[nid]
        mkt, why = inputs.market(n, d, level, offset)
        if mkt is None:
            problems.append(f"{n['cusip']}: {why}")
            continue
        sched = inputs.schedule.get(nid, [])
        missed = inputs.missed_coupons(n, d)
        try:
            v, err = pricing.value(n, sched, mkt, spread, missed)
            delta, vega = pricing.greeks(n, sched, mkt, spread, missed) if greeks else (None, None)
        except pricing.PricingError as e:
            problems.append(f"{n['cusip']}: {e}")
            continue
        t = pricing.years_between(d, n["maturity_date"])
        method = "exact" if pricing.maturity_only(n, sched) else "monte carlo"
        rows.append((d, nid, round(v, 2), round(err, 2), _r(delta), _r(vega), round(mkt.vol, 4),
                     round(mkt.market_vol, 4), mkt.div, round(mkt.curve.rate(t), 5), round(spread, 5), method,
                     round(mkt.short_vol, 4), None if mkt.long_vol is None else round(mkt.long_vol, 4),
                     round(mkt.skew, 5)))
    db.run_many(conn, """insert into note_valuations (run_date, note_id, model_value, std_error, delta_1pct,
                             vega_1pt, vol, market_vol, div_yield, rate, spread, method, short_vol, long_vol, skew)
                         values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""", rows)
    conn.commit()
    return len(rows), problems


def _r(x):
    return None if x is None else round(x, 2)


def price(nights, quiet=False, greeks=True):
    """Calibrates any new notes, then values each night. Returns a short
    summary line and the problems; never raises for a single note."""
    if not pricing.available():
        return "not priced: numpy isn't installed (pip install numpy)", []
    conn = db.connect()
    try:
        ensure_tables(conn)
        load_inputs(conn)
        if not db.scalar(conn, "select exists (select 1 from treasury_rates)"):
            return "not priced yet: no Treasury rates on file (run pricing-setup once)", []
        inputs = Inputs(conn)
        inputs.fade(refit=True)
        problems = calibrate(conn, inputs, max(nights))
        priced = 0
        for d in nights:
            n, p = price_night(conn, inputs, d, greeks)
            priced += n
            problems += [f"{d} {x}" for x in p] if len(nights) > 1 else p
        return f"priced {priced} note-night(s)" if len(nights) > 1 else f"priced {priced} notes", problems
    finally:
        conn.close()


def price_command(run_date=None, all_nights=False):
    """`price DATE` / `price --all`."""
    conn = db.connect()
    try:
        if all_nights:
            nights = [r[0] for r in db.rows(conn, "select distinct run_date from note_daily_status order by 1")]
        else:
            nights = [run_date or db.scalar(conn, "select max(run_date) from note_daily_status")]
    finally:
        conn.close()
    if not nights or nights[0] is None:
        raise DeskError("No nights have run yet, so there's nothing to price.")
    print(f"Pricing {len(nights)} night(s), {nights[0]} to {nights[-1]} ...", flush=True)
    summary, problems = price(nights, greeks=True)
    print(summary + ".")
    if problems:
        print(f"{len(problems)} problem(s):")
        for p in problems[:40]:
            print("  " + p)
        if len(problems) > 40:
            print(f"  ... and {len(problems) - 40} more")
    conn = db.connect()
    try:
        last = nights[-1]
        rows = db.rows(conn, """
            select n.cusip, n.index_code, n.note_type, c.estimated_value, v.model_value, v.delta_1pct,
                   v.vega_1pt, round(v.market_vol * 100, 1), round(v.vol * 100, 1), round(v.spread * 10000), v.method
            from note_valuations v join notes n using (note_id) left join note_calibrations c using (note_id)
            where v.run_date = %s order by v.model_value""", (last,))
        if rows:
            print(f"\nModel values on {last}, per $1,000 (lowest first; the bank's spread in basis points):")
            print(table(["cusip", "underlier", "type", "est_value_at_issue", "model_value", "per_1pct_move",
                         "per_vol_point", "market_vol_%", "vol_used_%", "spread_bp", "method"],
                        [list(r) for r in rows[:15]]))
        fade = db.rows(conn, "select half_life_days, source from vol_fade")
        if fade:
            print(f"\nVolatility spikes fade halfway back to their long-run level in {fade[0][0]} days "
                  f"({fade[0][1]}).")
        banks = db.rows(conn, """select i.name, round(s.spread * 10000), s.anchors, s.source, coalesce(s.flag, '')
                                 from issuer_spreads s join issuers i using (issuer_id) order by 1""")
        if banks:
            print("\nEach bank's spread (from its protected notes; banks with none take their median):")
            print(table(["bank", "spread_bp", "notes_used", "from", "check"], [list(r) for r in banks]))
            if len(rows) > 15:
                print(f"... and {len(rows) - 15} more (all of them are on the website and in the notes CSV).")
    finally:
        conn.close()


def setup_inputs(history_year=None):
    """`pricing-setup`: the price history before the nightly price files (for
    volatility on early trade dates, and each stock's long-run level), the
    Treasury rates since the first trade date, ten years of volatility
    indexes, then values every night that has run."""
    from . import market_today
    from .rates import fetch_history, fetch_rates, fetch_vols
    conn = db.connect()
    try:
        first = db.scalar(conn, "select min(trade_date) from notes")
        first_night = db.scalar(conn, "select min(run_date) from note_daily_status")
    finally:
        conn.close()
    if first is None:
        raise DeskError("No notes in the database yet. Run setup first.")
    today = market_today()
    first_night = first_night or today
    # Closes before the nightly files begin, back far enough for a long-run
    # level on the earliest trade date.
    start = history_year or min(first.year, first_night.year) - LONG_RUN_YEARS[1]
    back = list(range(start, first_night.year))
    print(f"1. Price history for {back[0]}-{back[-1]} (volatility needs closes before each trade date, "
          f"back {LONG_RUN_YEARS[1]} years for the long-run level) ...", flush=True)
    for y in back:
        fetch_history(y)
    years = list(range(min(first.year, first_night.year), today.year + 1))
    print(f"\n2. Treasury rates for {', '.join(map(str, years))} ...", flush=True)
    fetch_rates(years)
    vol_years = list(range(today.year - LONG_RUN_YEARS[0], today.year + 1))
    print(f"\n3. Volatility indexes (VIX, VXN, RVX, VXD, VIX3M) for {vol_years[0]}-{vol_years[-1]} ...", flush=True)
    fetch_vols(vol_years)
    print("\n4. Model values for every night that has run ...", flush=True)
    price_command(all_nights=True)


def _explain_night(inputs, n, d, spot, spread, offset, issuer, missed=0, trade_day=False, anchor=False):
    """Lines showing every number behind a note's value on night d."""
    code = n["index_code"]
    mkt, why = inputs.market(n, d, spot, offset)
    if mkt is None:
        return [f"  can't value it on {d}: {why}"], None
    sched = inputs.schedule.get(n["note_id"], [])
    t = inputs.final_years(n, d)
    h, h_how = inputs.half_life
    days = pricing.VIX_DAYS if mkt.vol_source in VOL_INDEX.values() else 0
    lines = [f"  {code + ' close':<35}{spot:,.2f}",
             f"  {'Today' + chr(39) + 's volatility (' + mkt.vol_source + ')':<35}{mkt.short_vol * 100:.2f}%   "
             + ("the option market's, for the next 30 days" if days else
                "recent daily moves, recent weeks weighted most")]
    if mkt.long_vol is None:
        lines.append("  Long-run volatility                (not enough history: today's is used for the whole life)")
    else:
        what = (f"the {mkt.vol_source}'s average (in variance) over up to {LONG_RUN_YEARS[0]} years on file"
                if days else f"{code}'s own daily moves over up to {LONG_RUN_YEARS[1]} years on file")
        lines.append(f"  Long-run volatility                {mkt.long_vol * 100:.2f}%   {what}")
    lines += [f"  Half-life of a volatility spike    {h} days  ({h_how})",
              f"  Years to the final valuation       {t:.2f}",
              f"  Fading factor over that time       {pricing.fade(t, h):.4f}"
              + (f"  (and {pricing.fade(days / pricing.YEAR, h):.4f} over the index's own 30 days)" if days else ""),
              f"  Market volatility over the life    {mkt.market_vol * 100:.2f}%   "
              "= sqrt(long-run^2 + (today^2 - long-run^2) x fading factor"
              + (" / the 30-day factor)" if days else ")"),
              f"  The note's gap                     {offset * 100:+.2f} points"
              + ("   (none: it sets its bank's spread instead)" if anchor else
                 "   (solved below)" if trade_day else "   (from its trade date, carried forward)"),
              f"  At-the-money volatility used       {mkt.vol * 100:.2f}%",
              f"  Skew                               {mkt.skew * 100:.2f} points per 10% below the forward, "
              f"{mkt.skew * pricing.UPSIDE_SKEW * 100:.2f} per 10% above",
              f"  Forward at the final valuation     {mkt.forward(t):,.2f}   "
              f"(= close x exp((rate - dividends) x years))",
              f"  Treasury rate over those years     {mkt.curve.rate(t) * 100:.3f}%   (continuously compounded)",
              f"  Dividend yield                     {mkt.div * 100:.2f}%",
              f"  Bank's spread                      {spread * 10000:+.1f} bp   ({issuer})"]
    pieces, static = pricing.replication(n, sched, mkt, spread)
    start = float(n["initial_level"])
    lines.append("")
    lines.append("  The note as a bond plus options" + (", each at its own strike's volatility:" if static else
                 f", at the one volatility the simulation uses ({pricing.path_vol(n, mkt, t) * 100:.2f}%, "
                 "the line at its barrier or buffer):"))
    rows = []
    for p in pieces:
        k = p["strike"]
        rows.append([("bought " if p["side"] > 0 else "sold ") + p["kind"],
                     "" if k is None else f"{k * 100:.2f}%", "" if k is None else f"{k * start:,.2f}",
                     "" if k is None else f"{k * start / mkt.forward(pricing.years_between(d, p['date'])) * 100:.1f}%",
                     f"{p['amount']:,.2f}", "" if p["vol"] is None else f"{p['vol'] * 100:.2f}%",
                     f"{p['value']:,.2f}"])
    total = sum(p["value"] for p in pieces)
    rows.append(["total", "", "", "", "", "", f"{total:,.2f}"])
    lines += ["  " + x for x in table(["piece", "strike_of_start", "strike_level", "of_forward", "size_$",
                                         "vol", "value_$"], rows).splitlines()]
    value = total
    if not static:
        value, err = pricing.value(n, sched, mkt, spread, missed)
        lines.append(f"  Simulation value {value:,.2f} (+/- {err:,.2f}); less the pieces: {value - total:+,.2f} "
                     "= what the call and memory features are worth")
    return lines, (mkt, value)


def explain_command(cusip, d=None):
    """`explain CUSIP [DATE]`: every number behind one note's model value."""
    conn = db.connect()
    try:
        ensure_tables(conn)
        inputs = Inputs(conn)
        n = next((x for x in inputs.notes.values() if x["cusip"].upper() == cusip.upper()), None)
        if n is None:
            raise DeskError(f"No note with CUSIP {cusip}.")
        cal = db.rows(conn, "select spread, vol_offset, source, estimated_value, vol, market_vol "
                            "from note_calibrations where note_id = %s", (n["note_id"],))
        if not cal:
            raise DeskError(f"{cusip} isn't calibrated yet: run price first.")
        spread, offset, source, ev, vol, mvol = cal[0]
        spread, offset = float(spread), float(offset or 0)
        bank = db.rows(conn, """select i.name, s.anchors, s.source from issuer_spreads s join issuers i using (issuer_id)
                                where s.issuer_id = %s""", (n["issuer_id"],))
        name, anchors, bsrc = bank[0] if bank else (inputs.issuer.get(n["note_id"], "?"), 0, "")
        issuer = (f"{name}: this note's own, solved below" if source == "anchor" else
                  "FDIC-insured: no bank spread" if source == "insured" else
                  f"{name}, median of its {anchors} protected note(s)" if bsrc == "own notes" else
                  f"{name} has no protected notes: the median of every bank's")
        d = d or db.scalar(conn, "select max(run_date) from note_valuations where note_id = %s", (n["note_id"],))
        level = db.scalar(conn, "select index_level from note_daily_status where note_id = %s and run_date = %s",
                          (n["note_id"], d)) if d else None
        print(f"{n['cusip']}  {name}  {n['note_type']} on {n['index_code']}, priced {n['trade_date']}, "
              f"matures {n['maturity_date']}")
        print(f"\n1. ON THE TRADE DATE, {n['trade_date']}: matching the bank's estimated value "
              f"(${float(ev):,.2f})" if ev is not None else f"\n1. ON THE TRADE DATE, {n['trade_date']}")
        if source == "before the history":
            print("  Traded before the price history begins: no calibration (the market's volatility, unadjusted).")
        else:
            lines, got = _explain_night(inputs, n, n["trade_date"], float(n["initial_level"]), spread, 0.0, issuer,
                                        trade_day=True, anchor=source == "anchor")
            print("\n".join(lines))
            if got and ev is not None:
                if source == "anchor":
                    print(f"  A protected note sets its bank's spread: {spread * 10000:+.2f} bp is the spread at "
                          f"which the pieces add up to ${float(ev):,.2f}.")
                elif source in ("filing", "insured") and vol is not None:
                    print(f"  At {float(mvol) * 100:.2f}% the pieces add up to ${got[1]:,.2f}; the bank says "
                          f"${float(ev):,.2f}. Moving the whole volatility line up or down until they match: "
                          f"{float(vol) * 100:.4f}% at the money, a gap of {offset * 100:+.4f} points.")
                else:
                    print(f"  Not matched ({source}): the market's volatility is used, unadjusted.")
        if d and level is not None and d != n["trade_date"]:
            print(f"\n2. ON {d}: the same steps with that night's inputs and the gap carried forward")
            later = issuer.replace("solved below", "solved on its trade date")
            lines, got = _explain_night(inputs, n, d, float(level), spread, offset, later,
                                        inputs.missed_coupons(n, d), anchor=source == "anchor")
            print("\n".join(lines))
            stored = db.scalar(conn, "select model_value from note_valuations where note_id = %s and run_date = %s",
                               (n["note_id"], d))
            if got and stored is not None:
                print(f"  Model value: ${got[1]:,.2f} (the app stored ${float(stored):,.2f}).")
    finally:
        conn.close()
