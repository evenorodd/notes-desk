"""Checks on the pricing maths (desk/pricing.py). No database needed.

The methods check each other: the exact integration against Black-Scholes,
Monte Carlo against the exact integration, and the spread solver against
the value it was solved from.
"""

import datetime
import math
import statistics
import unittest

from desk import pricing as P

D0 = datetime.date(2026, 1, 2)


def flat(rate):
    return P.Curve([(0.25, rate), (30, rate)])


def market(spot=100.0, vol=0.25, div=0.0, rate=0.04, date=D0):
    # Curve takes semi-annual par yields; this gives a continuous rate of `rate`.
    return P.Market(date, spot, vol, div, flat(2 * (math.exp(rate / 2) - 1)))


def note(**terms):
    n = {"note_type": "buffered", "initial_level": 100, "trade_date": D0,
         "maturity_date": D0 + datetime.timedelta(days=730), "participation": 1.0}
    n.update(terms)
    return n


def schedule_at_maturity(n):
    return [(n["maturity_date"], {"maturity"})]


def schedule_every(n, months, kinds_before=("coupon", "call")):
    """Check dates every `months` months to maturity, the last one the maturity."""
    out, d = [], n["trade_date"]
    while True:
        m = d.month - 1 + months
        d = d.replace(year=d.year + m // 12, month=m % 12 + 1)
        if d >= n["maturity_date"]:
            out.append((n["maturity_date"], {"coupon", "maturity"} if "coupon" in kinds_before else {"maturity"}))
            return out
        out.append((d, set(kinds_before)))


@unittest.skipUnless(P.available(), "numpy isn't installed")
class Exact(unittest.TestCase):
    def test_protected_note_is_a_bond_plus_a_call(self):
        # Full participation, no cap: $1,000 at maturity plus $10 per point above 100.
        n = note(note_type="protected")
        mkt = market(vol=0.30, div=0.01)
        t = 730 / P.YEAR
        expect = 1000 * math.exp(-0.04 * t) + 10 * P.bs_call(100, 100, t, 0.04, 0.01, 0.30)
        got, _ = P.value(n, schedule_at_maturity(n), mkt, spread=0.0)
        self.assertAlmostEqual(got, expect, places=6)

    def test_spread_discounts_the_whole_note(self):
        n = note(note_type="protected")
        a, _ = P.value(n, schedule_at_maturity(n), market(), 0.0)
        b, _ = P.value(n, schedule_at_maturity(n), market(), 0.01)
        self.assertAlmostEqual(b / a, math.exp(-0.01 * 730 / P.YEAR), places=9)

    def test_capped_buffer_note_against_options(self):
        # 1 + min(R, 20%) above the start; 0 down to -15%; then the loss past 15%.
        # = bond + call(100) - call(120) - put(85).
        n = note(buffer_pct=0.15, cap_pct=0.20)
        t, r, sig = 730 / P.YEAR, 0.04, 0.22
        call = lambda k: P.bs_call(100, k, t, r, 0, sig)
        put85 = call(85) - 100 + 85 * math.exp(-r * t)
        expect = 1000 * math.exp(-r * t) + 10 * (call(100) - call(120) - put85)
        got, _ = P.value(n, schedule_at_maturity(n), market(vol=sig), 0.0)
        self.assertAlmostEqual(got, expect, places=5)


@unittest.skipUnless(P.available(), "numpy isn't installed")
class MonteCarlo(unittest.TestCase):
    def test_agrees_with_exact_on_a_maturity_only_note(self):
        n = note(buffer_pct=0.10, cap_pct=0.35, participation=1.5)
        sched = schedule_at_maturity(n)
        exact, _ = P.value_exact(n, sched, market(), 0.005)
        mc, err = P.value_mc(n, sched, market(), 0.005, paths=200000)
        self.assertLess(abs(mc - exact), 4 * err + 0.05)

    def test_income_note_that_is_certain_to_be_called(self):
        # Almost no volatility and far above the start: called on the first call
        # date (after 3 coupons, the first two not callable), with that coupon.
        n = note(note_type="income", coupon_rate=0.12, barrier_pct=0.6, autocall_pct=1.0)
        sched = [(datetime.date(2026, 4, 2), {"coupon"}), (datetime.date(2026, 7, 2), {"coupon"}),
                 (datetime.date(2026, 10, 2), {"coupon", "call"}), (n["maturity_date"], {"coupon", "maturity"})]
        mkt = market(spot=150, vol=0.0001)
        got, _ = P.value_mc(n, sched, mkt, 0.0, paths=2000)
        disc = lambda d: math.exp(-0.04 * (d - D0).days / P.YEAR)
        per = P.coupon_per_period(n, sched)
        expect = sum(1000 * per * disc(d) for d, _ in sched[:3]) + 1000 * disc(sched[2][0])
        self.assertAlmostEqual(got, expect, places=4)

    def test_memory_coupon_pays_what_was_missed(self):
        n = note(note_type="income", coupon_rate=0.12, barrier_pct=0.6, memory_coupon=True)
        sched = [(D0 + datetime.timedelta(days=30), {"coupon"}), (n["maturity_date"], {"coupon", "maturity"})]
        mkt = market(spot=100, vol=0.0001)
        plain, _ = P.value_mc(n, sched, mkt, 0.0, missed=0, paths=2000)
        owed, _ = P.value_mc(n, sched, mkt, 0.0, missed=2, paths=2000)
        per = P.coupon_per_period(n, sched)
        t1 = 30 / P.YEAR
        self.assertAlmostEqual(owed - plain, 2 * 1000 * per * math.exp(-0.04 * t1), places=4)

    def test_same_inputs_same_value(self):
        n = note(note_type="income", coupon_rate=0.15, barrier_pct=0.6, autocall_pct=1.0, memory_coupon=True)
        n["maturity_date"] = D0 + datetime.timedelta(days=1095)
        sched = schedule_every(n, 3)
        self.assertEqual(P.value(n, sched, market(), 0.01), P.value(n, sched, market(), 0.01))

    def test_more_volatility_lowers_an_income_note(self):
        # The investor has sold a put (the barrier): more volatility hurts.
        n = note(note_type="income", coupon_rate=0.10, barrier_pct=0.7, autocall_pct=1.0)
        n["maturity_date"] = D0 + datetime.timedelta(days=1095)
        sched = schedule_every(n, 3)
        low, _ = P.value(n, sched, market(vol=0.15), 0.01)
        high, _ = P.value(n, sched, market(vol=0.45), 0.01)
        self.assertGreater(low, high)


def dual(**terms):
    return note(note_type="dual_directional", **terms)


def digital(**terms):
    terms.setdefault("participation", None)
    return note(note_type="digital", **terms)


# The new types, with the terms of real notes (start = 100).
DUAL_CAPPED = dict(participation=1.0, cap_pct=0.078, buffer_pct=0.15)                 # JPM 46660TKP4
DUAL_DIGITAL_BUFFER = dict(participation=None, digital_return=0.195, buffer_pct=0.15,
                           downside_rate=1.17647)                                     # JPM 46661MR55
DUAL_DIGITAL_BARRIER = dict(participation=None, digital_return=0.467, barrier_pct=0.75)  # RBC 78017UQG8
DIGITAL_TD = dict(digital_return=0.0931, digital_level_pct=0.90, buffer_pct=0.10,
                  downside_rate=1 / 0.9)                                               # TD 89115N5L4


@unittest.skipUnless(P.available(), "numpy isn't installed")
class NewTypePayouts(unittest.TestCase):
    """Payouts from the filings' own examples."""

    def pays(self, n, move):
        return round(float(P.payout_per_1000(n, 100 * (1 + move))), 2)

    def test_dual_directional_capped(self):
        n = dual(**DUAL_CAPPED)
        for move, want in ((0.03, 1030), (0.20, 1078), (0, 1000), (-0.05, 1050), (-0.15, 1150), (-0.20, 950)):
            self.assertEqual(self.pays(n, move), want, move)

    def test_dual_directional_digital_with_buffer(self):
        n = dual(**DUAL_DIGITAL_BUFFER)
        for move, want in ((0.01, 1195), (0.50, 1195), (-0.10, 1100), (-0.15, 1150), (-0.20, 941.18)):
            self.assertEqual(self.pays(n, move), want, move)

    def test_dual_directional_digital_with_barrier(self):
        n = dual(**DUAL_DIGITAL_BARRIER)
        for move, want in ((0.05, 1467), (-0.25, 1250), (-0.2501, 749.9), (-0.60, 400)):
            self.assertEqual(self.pays(n, move), want, move)

    def test_digital(self):
        n = digital(**DIGITAL_TD)
        for move, want in ((0.40, 1093.1), (0, 1093.1), (-0.10, 1093.1), (-0.1001, 999.89), (-0.50, 555.56)):
            self.assertEqual(self.pays(n, move), want, move)
        # Paid only at or above the start when no level is given; principal back down to the buffer.
        n = digital(digital_return=0.1175, buffer_pct=0.15)
        self.assertEqual(self.pays(n, 0), 1117.5)
        self.assertEqual(self.pays(n, -0.01), 1000)
        self.assertEqual(self.pays(n, -0.25), 900)

    def test_no_protection(self):
        # Morgan Stanley PLUS 61781EPH3: 3x the gain up to $1,163.20; the full loss below the start.
        n = note(buffer_pct=0.0, participation=3.0, cap_pct=0.1632)
        for move, want in ((0.03, 1090), (0.10, 1163.2), (0, 1000), (-0.0001, 999.9), (-0.20, 800)):
            self.assertEqual(self.pays(n, move), want, move)

    def test_kinks_cover_every_jump(self):
        self.assertEqual(P.kinks(digital(**DIGITAL_TD)), [0.9, 1.0])
        self.assertEqual(P.kinks(dual(**DUAL_CAPPED)), [0.85, 1.0, 1.078])
        self.assertEqual(P.kinks(dual(**DUAL_DIGITAL_BARRIER)), [0.75, 1.0])


@unittest.skipUnless(P.available(), "numpy isn't installed")
class BondPlusOptions(unittest.TestCase):
    """The note split into a bond and options (shown on each note's page)."""

    def total(self, n, sched, mkt, spread=0.004):
        pieces, static = P.replication(n, sched, mkt, spread)
        return sum(p["value"] for p in pieces), static, pieces

    def test_pieces_add_up_to_the_model_value(self):
        for n in [note(buffer_pct=0.15, cap_pct=0.20),
                  note(buffer_pct=0.10, cap_pct=0.35, participation=1.5),
                  note(buffer_pct=0.10, downside_rate=1 / 0.9),           # payout hits zero at the bottom
                  note(note_type="protected", cap_pct=0.30, participation=0.8),
                  note(note_type="protected"),
                  note(note_type="trigger_growth", barrier_pct=0.7, cap_pct=0.25),
                  dual(**DUAL_CAPPED), dual(**DUAL_DIGITAL_BUFFER), dual(**DUAL_DIGITAL_BARRIER),
                  dual(participation=1.0, buffer_pct=0.2, downside_rate=1.25),     # payout reaches zero
                  digital(**DIGITAL_TD), digital(digital_return=0.1175, buffer_pct=0.15),
                  digital(digital_return=0.2, barrier_pct=0.7),
                  note(buffer_pct=0.0, participation=3.0, cap_pct=0.1632)]:
            sched = schedule_at_maturity(n)
            for mkt in (market(vol=0.18, div=0.012), market(spot=80, vol=0.35), market(spot=125, vol=0.25)):
                got, static, _ = self.total(n, sched, mkt)
                self.assertTrue(static)
                self.assertAlmostEqual(got, P.value(n, sched, mkt, 0.004)[0], places=6, msg=str(n))

    def test_buffered_pieces(self):
        n = note(buffer_pct=0.15, cap_pct=0.20)
        _, _, pieces = self.total(n, schedule_at_maturity(n), market())
        self.assertEqual([(p["kind"], p["side"], p["strike"]) for p in pieces],
                         [("bond", 1, None), ("call", 1, 1.0), ("call", -1, 1.2), ("put", -1, 0.85)])

    def test_income_note_without_a_call_matches_the_simulation(self):
        # No call and no memory: the static pieces are the whole note.
        n = note(note_type="income", coupon_rate=0.10, barrier_pct=0.7)
        sched = schedule_every(n, 3, kinds_before=("coupon",))
        mkt = market(vol=0.25)
        got, static, pieces = self.total(n, sched, mkt)
        mc, err = P.value_mc(n, sched, mkt, 0.004, paths=200000)
        self.assertFalse(static)
        self.assertEqual(sum(p["kind"] == "digital call" for p in pieces), len(sched))
        self.assertLess(abs(got - mc), 4 * err + 0.05)


@unittest.skipUnless(P.available(), "numpy isn't installed")
class Calibration(unittest.TestCase):
    def test_spread_reproduces_the_estimated_value(self):
        for n, sched in [
            (note(buffer_pct=0.15, cap_pct=0.25), None),
            (note(note_type="income", coupon_rate=0.14, barrier_pct=0.6, autocall_pct=1.0, memory_coupon=True), "q"),
        ]:
            sched = schedule_every(n, 3) if sched else schedule_at_maturity(n)
            mkt = market(vol=0.3, div=0.01)
            s = P.solve_spread(n, sched, mkt, 965.0)
            got, _ = P.value(n, sched, mkt, s)
            self.assertAlmostEqual(got, 965.0, places=2)
            self.assertTrue(-0.1 < s < 0.5)

    def test_realized_vol(self):
        import numpy as np
        rng = np.random.default_rng(1)
        closes = 100 * np.exp(np.cumsum(rng.normal(0, 0.3 / math.sqrt(252), 253)))
        days = [D0 + datetime.timedelta(days=i) for i in range(253)]
        series = list(zip(days, closes))
        self.assertAlmostEqual(P.realized_vol(series), 0.30, delta=0.03)
        self.assertIsNone(P.realized_vol(series[:30]))
        # A month missing from the prices, with a big change across it, is left out.
        gap = series[:120] + [(d + datetime.timedelta(days=40), c * 3) for d, c in series[120:]]
        self.assertAlmostEqual(P.realized_vol(gap), P.realized_vol(series), delta=0.02)



class RateFiles(unittest.TestCase):
    """The two rate downloads' formats (samples written like the real files)."""

    def test_treasury_csv(self):
        from desk.rates import parse_treasury
        text = ('Date,"1 Mo","1.5 Month","2 Mo","3 Mo","4 Mo","6 Mo","1 Yr","2 Yr","3 Yr","5 Yr","7 Yr","10 Yr","20 Yr","30 Yr"\n'
                '11/25/2026,4.31,4.30,4.29,4.25,4.21,4.12,3.98,3.80,3.75,3.79,3.90,4.08,4.42,4.45\n'
                '11/24/2026,4.32,4.31,4.30,4.26,4.22,4.13,3.99,3.81,3.76,3.80,,4.09,4.43,4.46\n')
        rows = parse_treasury(text)
        self.assertIn((datetime.date(2026, 11, 25), 0.25, 0.0425), rows)
        self.assertIn((datetime.date(2026, 11, 25), 0.125, 0.043), rows)
        self.assertIn((datetime.date(2026, 11, 24), 30.0, 0.0446), rows)
        self.assertEqual(len(rows), 14 + 13)          # the blank 7-year rate is skipped

    def test_fred_csv(self):
        from desk.rates import parse_fred
        text = ("observation_date,DGS1MO,DGS3MO,DGS6MO,DGS1,DGS2,DGS3,DGS5,DGS7,DGS10,DGS20,DGS30\n"
                "2026-11-25,4.31,4.25,4.12,3.98,3.80,3.75,3.79,3.90,4.08,4.42,4.45\n"
                "2026-11-26,.,.,.,.,.,.,.,.,.,.,.\n")
        rows = parse_fred(text)
        self.assertEqual(len(rows), 11)
        self.assertIn((datetime.date(2026, 11, 25), 10, 0.0408), rows)

    def test_not_a_rates_file(self):
        from desk.rates import parse_treasury
        with self.assertRaises(ValueError):
            parse_treasury("<html>Access denied</html>")

    @unittest.skipUnless(P.available(), "numpy isn't installed")
    def test_curve_interpolates_and_converts(self):
        c = P.Curve([(1, 0.04), (2, 0.05)])
        self.assertAlmostEqual(c.rate(1), 2 * math.log(1.02))
        self.assertAlmostEqual(c.rate(1.5), (2 * math.log(1.02) + 2 * math.log(1.025)) / 2)
        self.assertAlmostEqual(c.rate(10), 2 * math.log(1.025))


@unittest.skipUnless(P.available(), "numpy isn't installed")
class IssuerCalibration(unittest.TestCase):
    """The calibration that LLM-Works proposed: bank spread + note volatility."""

    def income(self):
        n = note(note_type="income", coupon_rate=0.12, coupon_barrier_pct=0.7, barrier_pct=0.6,
                 autocall_pct=1.0, memory_coupon=True)
        return n, schedule_every(n, 3)

    def test_solve_vol_reproduces_the_estimated_value(self):
        for n, sched in [self.income(), (note(buffer_pct=0.15, cap_pct=0.25), None)]:
            sched = sched or schedule_at_maturity(n)
            mkt = market(vol=0.3)
            sig = P.solve_vol(n, sched, mkt, 0.006, 960.0)
            got, _ = P.value(n, sched, mkt.bumped(vol=sig - mkt.vol), 0.006)
            self.assertAlmostEqual(got, 960.0, places=1)

    def test_solve_vol_finds_the_volatility_that_was_used(self):
        n, sched = self.income()
        target, _ = P.value(n, sched, market(vol=0.54), 0.006)
        self.assertAlmostEqual(P.solve_vol(n, sched, market(vol=0.39), 0.006, target), 0.54, places=3)

    def test_insured_cds_are_not_anchors(self):
        # A market-linked CD's value says nothing about its bank's credit: FDIC insurance covers it.
        from desk import valuation as V
        cd = note(note_type="protected", cap_pct=0.48)
        self.assertTrue(V.is_anchor(cd, schedule_at_maturity(cd)))
        cd["fdic_insured"] = True
        self.assertFalse(V.is_anchor(cd, schedule_at_maturity(cd)))
        self.assertEqual(V.INSURED_SPREAD, 0.0)

    def test_value_that_rises_then_falls_with_volatility(self):
        # A capped buffered note gains value from 2% to ~10% volatility, then loses it.
        # Its estimated value can sit below its value at 2% and still have an answer,
        # and when two volatilities give it, the one nearer the market's is used.
        n = note(buffer_pct=0.15, cap_pct=0.25)
        sched = schedule_at_maturity(n)
        mkt = market(vol=0.20, div=0.012, rate=0.038)
        at = lambda sig: P.value(n, sched, mkt.bumped(vol=sig - mkt.vol), 0.004)[0]
        self.assertLess(at(0.02), at(0.10))                     # it does rise first
        target = at(0.21)
        self.assertLess(target, at(0.02))                       # below its value at 2%
        self.assertAlmostEqual(P.solve_vol(n, sched, mkt, 0.004, target), 0.21, places=5)
        both = at(0.05)                                         # reached at 5% and again higher up
        self.assertGreater(P.solve_vol(n, sched, mkt, 0.004, both), 0.10)

    def test_unreachable_value_says_so(self):
        n = note(note_type="protected", cap_pct=0.30)        # its value hardly moves with volatility
        with self.assertRaises(P.PricingError) as e:
            P.solve_vol(n, schedule_at_maturity(n), market(), 0.006, 1100.0)
        self.assertIn("no volatility", str(e.exception))

    def test_standard_error_counts_mirror_pairs_once(self):
        n, sched = self.income()
        times, cash = P.simulate_cashflows(n, sched, market(vol=0.4))
        pv = cash @ P._discounts(market().curve, times, 0.006)
        naive = pv.std(ddof=1) / math.sqrt(len(pv))
        _, paired = P.value_mc(n, sched, market(vol=0.4), 0.006)
        self.assertLess(paired, naive)
        # And it's honest: values from other random numbers fall within a few errors.
        import numpy as np
        rng_vals = []
        for seed in (1, 2, 3, 4, 5):
            t, c = P.simulate_cashflows(n, sched, market(vol=0.4), seed=seed)
            rng_vals.append(float((c @ P._discounts(market().curve, t, 0.006)).mean()))
        self.assertLess(float(np.std(rng_vals, ddof=1)), 3 * paired)

    def test_skew_raises_vol_below_the_start(self):
        buffered = note(buffer_pct=0.15)
        self.assertAlmostEqual(P.skewed_vol(buffered, 0.20, 100, is_index=True), 0.20 + 0.04 * 1.5)
        self.assertAlmostEqual(P.skewed_vol(buffered, 0.20, 100, is_index=False), 0.20 + 0.02 * 1.5)
        # Far above the start the protection is further away: more skew.
        self.assertGreater(P.skewed_vol(buffered, 0.20, 130, True), P.skewed_vol(buffered, 0.20, 100, True))
        self.assertEqual(P.skewed_vol(note(note_type="protected"), 0.20, 100, True), 0.20)

    def test_recent_weighted_vol_reacts_to_a_wild_month(self):
        import numpy as np
        rng = np.random.default_rng(2)
        calm = rng.normal(0, 0.15 / math.sqrt(252), 230)
        wild = rng.normal(0, 0.60 / math.sqrt(252), 22)
        closes = 100 * np.exp(np.cumsum(np.concatenate([calm, wild])))
        series = [(D0 + datetime.timedelta(days=i), c) for i, c in enumerate(closes)]
        self.assertGreater(P.ewma_vol(series), P.realized_vol(series) + 0.10)

    def test_volatility_index_file(self):
        from desk.rates import FRED_VOL_SERIES, parse_fred
        rows = parse_fred("observation_date,VIXCLS,VXNCLS,RVXCLS,VXDCLS\n2026-11-25,16.20,21.05,.,22.72\n", FRED_VOL_SERIES)
        d = datetime.date(2026, 11, 25)
        self.assertEqual(rows, [(d, "SPX", 0.162), (d, "NDX", 0.2105), (d, "INDU", 0.2272)])


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(P.available(), "numpy isn't installed")
class WorkedExample(unittest.TestCase):
    """The numbers in PRICING_WALKTHROUGH.md: two real notes, each with the Treasury
    rate for its own maturity. If this fails, the walkthrough needs updating."""

    def test_step_1_the_banks_spread(self):
        d = datetime.date(2026, 9, 16)
        a = note(note_type="protected", initial_level=7551.81, trade_date=d,
                 maturity_date=datetime.date(2032, 10, 5), cap_pct=0.6155)
        sched = [(datetime.date(2032, 9, 30), {"maturity"})]
        mkt = market(spot=7551.81, vol=0.1771, div=0.012, rate=0.04843, date=d)
        self.assertAlmostEqual(P.expected_final(a, mkt, (datetime.date(2032, 9, 30) - d).days / P.YEAR),
                               1236.87, places=2)
        spread = P.solve_spread(a, sched, mkt, 939.00)
        self.assertAlmostEqual(spread * 1e4, -29.45, places=2)
        for vol, worth in ((0.1371, 944.32), (0.2171, 932.58)):
            self.assertAlmostEqual(P.value(a, sched, mkt.bumped(vol=vol - 0.1771), spread)[0], worth, places=2)
        anchors = [-42.01, -29.57, -29.49, -27.58, -23.93, -22.79, -18.67, 0.27]
        self.assertAlmostEqual(statistics.median(anchors), -25.755, places=3)

    def test_step_2_the_notes_volatility(self):
        d = datetime.date(2026, 11, 13)
        b = note(note_type="trigger_growth", initial_level=7561.67, trade_date=d,
                 maturity_date=datetime.date(2032, 12, 3), participation=1.45, cap_pct=0.85, barrier_pct=0.85)
        sched = [(datetime.date(2032, 11, 30), {"maturity"})]
        mkt = market(spot=7561.67, vol=0.253, div=0.012, rate=0.04955, date=d)
        at = lambda sig: P.value(b, sched, mkt.bumped(vol=sig - 0.253), -0.002575)[0]
        for vol, worth in ((0.253, 868.86), (0.18, 942.77), (0.21, 912.80), (0.195, 927.89)):
            self.assertAlmostEqual(at(vol), worth, places=2)
        t_obs = (datetime.date(2032, 11, 30) - d).days / P.YEAR
        for vol, average in ((0.253, 1155.00), (0.180888, 1252.10)):
            self.assertAlmostEqual(P.expected_final(b, mkt.bumped(vol=vol - 0.253), t_obs), average, places=2)
        self.assertAlmostEqual(mkt.curve.discount(2212 / P.YEAR, -0.002575), 0.75225, places=5)
        self.assertAlmostEqual(P.solve_vol(b, sched, mkt, -0.002575, 941.90) * 100, 18.0888, places=4)

    def test_step_3_a_night_after(self):
        # November 30, 2026: S&P 500 7,344.73, VIX 23.81%, Treasury 4.739%; the app showed $891.47.
        d = datetime.date(2026, 11, 30)
        b = note(note_type="trigger_growth", initial_level=7561.67, trade_date=datetime.date(2026, 11, 13),
                 maturity_date=datetime.date(2032, 12, 3), participation=1.45, cap_pct=0.85, barrier_pct=0.85)
        sched = [(datetime.date(2032, 11, 30), {"maturity"})]
        market_vol = P.skewed_vol(b, 0.2381, 7344.73, True)
        self.assertAlmostEqual(market_vol * 100, 28.806, places=3)
        vol = market_vol + (0.18087 - 0.253)                      # the gap from step 2, as the app stored it
        mkt = market(spot=7344.73, vol=vol, div=0.012, rate=0.04739, date=d)
        self.assertAlmostEqual(P.expected_final(b, mkt, 2192 / P.YEAR), 1167.23, places=2)
        self.assertAlmostEqual(mkt.curve.discount(2195 / P.YEAR, -0.0025755), 0.76376, places=5)
        self.assertAlmostEqual(P.value(b, sched, mkt, -0.0025755)[0], 891.48, places=2)

    def test_checking_the_chances(self):
        from statistics import NormalDist
        z = NormalDist().cdf
        m, s = (0.04843 - 0.012 - 0.1771 ** 2 / 2) * (2206 / P.YEAR), 0.1771 * math.sqrt(2206 / P.YEAR)
        self.assertAlmostEqual(z((0 - m) / s), 0.3867, places=4)
        self.assertAlmostEqual(z((math.log(1.6155) - m) / s), 0.7921, places=4)
        zone = math.exp(m + s * s / 2) * (z((math.log(1.6155) - m) / s - s) - z((0 - m) / s - s))
        self.assertAlmostEqual(1000 * zone, 514.30, places=2)

    def test_the_centre_and_width(self):
        t = 2206 / P.YEAR
        self.assertAlmostEqual(math.exp((0.04843 - 0.012) * t), 1.2463, places=4)
        self.assertAlmostEqual(7551.81 * math.exp((0.04843 - 0.012) * t), 9411.8, places=1)
        s = 0.1771 * math.sqrt(t)
        self.assertAlmostEqual(s, 0.435, places=3)
        m = (0.04843 - 0.012 - 0.1771 ** 2 / 2) * t
        self.assertEqual([round(7551.81 * math.exp(m + k * s)) for k in (-1, 1, -2, 2)], [5539, 13231, 3584, 20449])
        self.assertEqual(round(7551.81 * math.exp(m)), 8561)
