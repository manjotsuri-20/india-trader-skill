import json
import os
import sys
import unittest
from datetime import date, datetime, time, timezone

from _load import FIX, ROOT

sys.path.insert(0, os.path.join(ROOT, "india"))
sys.modules.pop("india", None)
import india  # noqa: E402


class Calendar(unittest.TestCase):
    def test_holiday(self):
        ok, why = india.trading_day(date(2026, 1, 26))
        self.assertFalse(ok)
        self.assertTrue(why.startswith("NSE holiday"), why)

    def test_weekend(self):
        self.assertEqual(india.trading_day(date(2026, 11, 7)), (False, "weekend"))

    def test_unknown_year(self):
        self.assertEqual(india.trading_day(date(2028, 3, 1))[1], "holiday list unknown for 2028")
        self.assertFalse(india.trading_day(date(2028, 3, 1))[0])

    def test_normal_day(self):
        self.assertEqual(india.trading_day(date(2026, 10, 19)), (True, ""))
        o, c = india.session(date(2026, 10, 19))
        self.assertEqual((o.time(), c.time()), (time(9, 15), time(15, 30)))

    def test_muhurat(self):
        self.assertTrue(india.trading_day(date(2026, 11, 8))[0])
        o, c = india.session(date(2026, 11, 8))
        self.assertEqual((o.time(), c.time()), (time(14, 20), time(15, 30)))

    def test_closed_day_has_no_session(self):
        self.assertIsNone(india.session(date(2026, 10, 20)))  # Dussehra

    def test_next_open_skips_holiday(self):
        self.assertEqual(india.next_open(date(2026, 10, 19)), datetime(2026, 10, 21, 9, 15, tzinfo=india.IST))


class Clock(unittest.TestCase):
    def test_to_ist(self):
        self.assertEqual(india.to_ist(datetime(2026, 11, 4, 3, 45, tzinfo=timezone.utc)).time(), time(9, 15))

    def test_naive_is_ist(self):
        self.assertEqual(india.ist_to_utc(datetime(2026, 11, 4, 9, 15)),
                         datetime(2026, 11, 4, 3, 45, tzinfo=timezone.utc))


class Symbols(unittest.TestCase):
    def test_yahoo(self):
        self.assertEqual(india.yahoo_symbol("M&M"), "M&M.NS")
        self.assertEqual(india.yahoo_symbol("BAJAJ-AUTO"), "BAJAJ-AUTO.NS")
        self.assertEqual(india.yahoo_symbol("NIFTY"), "^NSEI")
        self.assertEqual(india.yahoo_symbol("banknifty"), "^NSEBANK")
        self.assertEqual(india.yahoo_symbol("TCS.BO"), "TCS.BO")
        self.assertEqual(india.yahoo_symbol("^NSEI"), "^NSEI")
        self.assertEqual(india.yahoo_symbol(" reliance "), "RELIANCE.NS")


class Costs(unittest.TestCase):
    def test_matches_zerodha_calculator(self):
        with open(os.path.join(FIX, "p0", "zerodha-calc.json")) as fh:
            rows = json.load(fh)["rows"]
        for r in rows:
            got = india.round_trip(r["segment"], r["qty"], r["buy"], r["sell"])
            for k in ("brokerage", "stt", "exchange", "sebi", "stamp", "gst", "total"):
                self.assertAlmostEqual(got[k], r[k], delta=0.01, msg="%s %s" % (k, r))

    def test_leg_costs_sell_pays_stt_buy_pays_stamp(self):
        buy = india.leg_costs("eq_intraday", "buy", 100, 1400)
        sell = india.leg_costs("eq_intraday", "sell", 100, 1410)
        self.assertEqual(buy["stt"], 0)
        self.assertEqual(sell["stamp"], 0)
        self.assertEqual(buy["stamp"], 4)
        self.assertEqual(sell["stt"], 35)
        self.assertEqual(buy["brokerage"], 20)

    def test_unknown_segment(self):
        with self.assertRaises(ValueError):
            india.round_trip("mtf", 1, 1, 1)

    def test_rates_are_dated(self):
        self.assertEqual(india.RATES["checked"], "2026-11-04")


class Rupees(unittest.TestCase):
    def test_lakh_grouping(self):
        self.assertEqual(india.inr(200000), "Rs 2,00,000")
        self.assertEqual(india.inr(89629.4), "Rs 89,629.40")
        self.assertEqual(india.inr(12345678.5), "Rs 1,23,45,678.50")
        self.assertEqual(india.inr(987.73), "Rs 987.73")
        self.assertEqual(india.inr(-1000), "-Rs 1,000")
        self.assertEqual(india.inr(1227.8, paise=True), "Rs 1,227.80")


class Prices(unittest.TestCase):
    def test_tick_round(self):
        self.assertEqual(india.tick_round(1402.33), 1402.35)
        self.assertEqual(india.tick_round(1402.33, mode="down"), 1402.30)
        self.assertEqual(india.tick_round(1402.31, mode="up"), 1402.35)
        self.assertEqual(india.tick_round(1215.35), 1215.35)

    def test_band(self):
        self.assertTrue(india.band_ok(110.0, 100.0, 10))
        self.assertFalse(india.band_ok(110.05, 100.0, 10))
        self.assertTrue(india.band_ok(89.95, 100.0, None))  # "No Band"


class Fetch(unittest.TestCase):
    def test_html_is_an_error(self):
        class Resp:
            headers = {}
            def read(self):
                return b"<!DOCTYPE html><html>blocked</html>"
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        class Opener:
            def open(self, req, timeout=None):
                return Resp()

        with self.assertRaises(india.NSEError) as cm:
            india.nse_get("https://www.nseindia.com/api/x", opener=Opener(), warm=False)
        self.assertIn("api/x", str(cm.exception))

    def test_a_blocked_fetch_waits_only_between_its_three_tries(self):
        import io
        import urllib.error
        tries, slept = [], []

        class Blocked:
            def open(self, req, timeout=None):
                tries.append(req.full_url)
                raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, io.BytesIO(b""))

        saved, india.SLEEP = india.SLEEP, slept.append
        try:
            with self.assertRaises(india.NSEError) as cm:
                india.nse_get("https://www.nseindia.com/api/x", opener=Blocked(), warm=False)
        finally:
            india.SLEEP = saved
        self.assertIn("HTTP 403", str(cm.exception))
        self.assertEqual(len(tries), 3)
        self.assertEqual(slept, [1, 2])          # no wait after the last try: it gives up at once


P2 = os.path.join(FIX, "p2")


def _bhav(name, folder="p2"):
    with open(os.path.join(FIX, folder, name), "rb") as fh:
        return india.parse_bhavcopy(fh.read())


class Contracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = _bhav("fo-bhavcopy-20261103.csv.zip", "p0")

    def test_nifty_front_month(self):
        f = india.futures(self.rows, "NIFTY")[0]
        self.assertEqual(f["contract"], "NIFTY26NOVFUT")
        self.assertEqual(f["expiry"], date(2026, 11, 23))
        self.assertEqual((f["kind"], f["lot"], f["close"], f["underlying"]), ("fut", 65, 23780.50, 23810.85))
        self.assertEqual(f["date"], date(2026, 11, 3))
        self.assertEqual([x["expiry"] for x in india.futures(self.rows, "NIFTY")],
                         [date(2026, 11, 23), date(2026, 12, 29), date(2027, 1, 25)])

    def test_options_rows(self):
        o = [r for r in self.rows if r["contract"] == "NIFTY26N0924400PE"][0]
        self.assertEqual((o["kind"], o["strike"], o["right"]), ("opt", 24400.0, "PE"))

    def test_front_future_skips_expiry_day(self):
        self.assertEqual(india.front_future(self.rows, "NIFTY", date(2026, 11, 20))["contract"], "NIFTY26NOVFUT")
        self.assertEqual(india.front_future(self.rows, "NIFTY", date(2026, 11, 23))["contract"], "NIFTY26DECFUT")
        # roll 1 trading day early: 20 Nov is the day before the 23 Nov expiry
        self.assertEqual(india.front_future(self.rows, "NIFTY", date(2026, 11, 20), roll_days=1)["contract"],
                         "NIFTY26DECFUT")
        self.assertIsNone(india.front_future(self.rows, "NOSUCH", date(2026, 11, 20)))

    def test_expiry_day(self):
        self.assertTrue(india.is_expiry_day(self.rows, "NIFTY", date(2026, 11, 23)))
        self.assertFalse(india.is_expiry_day(self.rows, "NIFTY", date(2026, 11, 24)))  # holiday

    def test_prev_trading_day(self):
        self.assertEqual(india.prev_trading_day(date(2026, 10, 21)), date(2026, 10, 19))  # 20 Oct holiday
        self.assertEqual(india.prev_trading_day(date(2026, 10, 19)), date(2026, 10, 16))  # weekend

    def test_basis_ratio(self):
        f = india.futures(self.rows, "NIFTY")[0]
        self.assertEqual(india.basis_ratio(f), 23780.50 / 23810.85)

    def test_plain_csv_and_old_day(self):
        import io, zipfile
        with open(os.path.join(P2, "fo-bhavcopy-20261019.csv.zip"), "rb") as fh:
            z = zipfile.ZipFile(io.BytesIO(fh.read()))
            plain = z.read(z.namelist()[0])
        f = india.front_future(india.parse_bhavcopy(plain), "NIFTY", date(2026, 10, 21))
        self.assertEqual((f["contract"], f["close"], f["underlying"]), ("NIFTY26OCTFUT", 22895.20, 22888.95))

    def test_fut_costs_match_zerodha(self):
        with open(os.path.join(P2, "zerodha-calc-fut.json")) as fh:
            rows = json.load(fh)["rows"]
        for r in rows:
            c = india.round_trip("fut", r["qty"], r["buy"], r["sell"])
            for k in india.COST_KEYS:
                self.assertAlmostEqual(c[k], r[k], delta=0.01, msg="%s %s" % (k, r))


if __name__ == "__main__":
    unittest.main()


P2DIR = os.path.join(FIX, "p2")
P3DIR = os.path.join(FIX, "p3")


def _rows(day):
    with open(os.path.join(P2DIR, "fo-bhavcopy-%s.csv.zip" % day), "rb") as fh:
        return india.parse_bhavcopy(fh.read())


class OptionsMath(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r19, cls.r21 = _rows("20261019"), _rows("20261021")

    def test_textbook_call(self):
        self.assertEqual(round(india.bs_price("CE", 100, 100, 1, 0.2, 0.05), 4), 10.4506)

    def test_put_call_parity(self):
        import math
        for k in (90, 100, 115):
            c = india.bs_price("CE", 100, k, 0.3, 0.25, 0.06)
            p = india.bs_price("PE", 100, k, 0.3, 0.25, 0.06)
            self.assertAlmostEqual(c - p, 100 - k * math.exp(-0.06 * 0.3), places=6)

    def test_expired_option_is_its_intrinsic_value(self):
        self.assertEqual(india.bs_price("CE", 105, 100, 0, 0.2), 5.0)
        self.assertEqual(india.bs_price("PE", 105, 100, 0, 0.2), 0.0)

    def test_implied_vol_round_trips(self):
        p = india.bs_price("PE", 23000, 22900, 0.02, 0.137, 0.06)
        v = india.implied_vol("PE", p, 23000, 22900, 0.02, 0.06)
        self.assertAlmostEqual(india.bs_price("PE", 23000, 22900, 0.02, v, 0.06), p, delta=1e-6)
        self.assertAlmostEqual(v, 0.137, places=4)

    def test_no_implied_vol_below_intrinsic_or_above_the_spot(self):
        for args in (("CE", 4.0, 105, 100, 0.1), ("PE", 201.0, 105, 200, 0.1), ("CE", 106.0, 105, 100, 0.1)):
            with self.assertRaises(ValueError) as cm:
                india.implied_vol(*args)
            self.assertIn("no implied volatility", str(cm.exception))

    def test_years_to_expiry(self):
        ist = india.IST
        self.assertEqual(india.years_to_expiry(datetime(2026, 11, 3, 15, 30, tzinfo=ist), date(2026, 11, 9)), 6 / 365.0)
        self.assertEqual(india.years_to_expiry(datetime(2026, 11, 9, 15, 31, tzinfo=ist), date(2026, 11, 9)), 0.0)

    def test_our_iv_matches_nse(self):
        with open(os.path.join(P3DIR, "iv-check.json")) as fh:
            doc = json.load(fh)
        for r in doc["rows"]:
            v = india.implied_vol(r["right"], r["premium"], doc["spot"], r["strike"], 5 / 365.0, doc["rate"])
            self.assertLess(abs(v * 100 - r["nse_iv"]), 0.5, r)

    def test_option_symbols(self):
        self.assertEqual(india.parse_option_symbol("NIFTY26O1923100CE"),
                         {"symbol": "NIFTY", "expiry": date(2026, 10, 19), "month": "2026-10", "strike": 23100.0,
                          "right": "CE", "weekly": True})
        self.assertEqual(india.parse_option_symbol("BANKNIFTY26OCT55000PE")["expiry"], None)
        self.assertIsNone(india.parse_option_symbol("NIFTY26OCTFUT"))
        for s in ("NIFTY26N3123100CE", "NIFTY26O0023100CE", "NIFTY2623023100CE"):   # 31 Nov, day 00, 30 Feb
            self.assertIsNone(india.parse_option_symbol(s), s)
        n = 0
        for r in self.r19:
            if r["kind"] == "opt" and r["symbol"] in ("NIFTY", "BANKNIFTY"):
                p = india.parse_option_symbol(r["contract"])
                self.assertIsNotNone(p, r["contract"])
                self.assertEqual((p["symbol"], p["strike"], p["right"], p["month"]),
                                 (r["symbol"], r["strike"], r["right"], r["expiry"].strftime("%Y-%m")))
                self.assertIn(p["expiry"], (None, r["expiry"]))
                n += 1
        self.assertGreater(n, 1000)

    def test_freeze_limits(self):
        self.assertEqual(india.FREEZE_QTY["NIFTY"] // 65, 27)
        self.assertEqual(india.FREEZE_QTY["BANKNIFTY"], 900)

    def test_strikes(self):
        ks = india.strikes(self.r19, "NIFTY", date(2026, 10, 27))
        self.assertEqual(ks, sorted(ks))
        self.assertEqual(india.atm_strike(ks, 23115.65), 23100.0)
        self.assertEqual(india.pick_strike(ks, 23115.65, "CE", 2), 23200.0)
        self.assertEqual(india.pick_strike(ks, 23115.65, "PE", 2), 23000.0)
        self.assertEqual(india.pick_strike(ks, 23115.65, "CE", 0), 23100.0)
        self.assertEqual(india.option_expiries(self.r19, "NIFTY")[:3],
                         [date(2026, 10, 19), date(2026, 10, 27), date(2026, 11, 3)])

    def test_option_row(self):
        r = india.option_row(self.r19, "NIFTY", date(2026, 10, 27), 23100, "CE")
        self.assertEqual((r["contract"], r["close"], r["oi"], r["lot"]), ("NIFTY26OCT23100CE", 87.25, 4934930, 65))
        self.assertGreater(r["volume"], 0)
        self.assertIsNone(india.option_row(self.r19, "NIFTY", date(2026, 10, 27), 23101, "CE"))

    def test_parity_forward(self):
        ratio = india.forward_ratio(self.r19, "NIFTY", date(2026, 10, 27))
        self.assertAlmostEqual(ratio * 22888.95, 22897.25, delta=0.05)
        ratio = india.forward_ratio(self.r21, "NIFTY", date(2026, 10, 27))
        self.assertAlmostEqual(ratio * 22811.35, 22739.94, delta=0.05)

    def test_black76_gives_calls_and_puts_one_iv(self):
        # spot pricing splits them by 9 points on 21 Oct; on the forward they agree
        ratio = india.forward_ratio(self.r21, "NIFTY", date(2026, 10, 27))
        ivs = []
        for right in ("CE", "PE"):
            r = india.option_row(self.r21, "NIFTY", date(2026, 10, 27), 23100, right)
            ivs.append(india.option_iv(right, r["close"], r["underlying"], ratio, 23100, 6 / 365.0))
        self.assertLess(abs(ivs[0] - ivs[1]), 0.005, ivs)

    def test_the_example_premium(self):
        ratio = india.forward_ratio(self.r19, "NIFTY", date(2026, 10, 27))
        r = india.option_row(self.r19, "NIFTY", date(2026, 10, 27), 23100, "CE")
        v = india.option_iv("CE", r["close"], r["underlying"], ratio, 23100, 8 / 365.0)
        self.assertAlmostEqual(v, 0.1250, delta=0.0001)
        years = india.years_to_expiry(datetime(2026, 10, 21, 9, 35, tzinfo=india.IST), date(2026, 10, 27))
        p = india.option_price("CE", 23115.65, ratio, 23100, years, v)
        self.assertEqual(india.tick_round(p), 162.95)

    def test_opt_costs_match_zerodha(self):
        with open(os.path.join(P3DIR, "zerodha-calc-opt.json")) as fh:
            for r in json.load(fh)["rows"]:
                self.assertAlmostEqual(india.round_trip("opt", r["qty"], r["buy"], r["sell"])["total"], r["total"],
                                       delta=0.01)


ZERODHA_RATES_LITERAL = {
    "checked": "2026-11-04",
    "eq_intraday": {"brokerage_pct": 0.0003, "brokerage_cap": 20.0, "stt_sell_pct": 0.00025,
                    "exchange_pct": 0.0000297, "ipft_pct": 0.000001, "sebi_pct": 0.000001,
                    "stamp_buy_pct": 0.00003, "gst_pct": 0.18},
    "fut": {"brokerage_pct": 0.0003, "brokerage_cap": 20.0, "stt_sell_pct": 0.0005,
            "exchange_pct": 0.0000173, "ipft_pct": 0.000001, "sebi_pct": 0.000001,
            "stamp_buy_pct": 0.00002, "gst_pct": 0.18},
    "opt": {"brokerage_pct": None, "brokerage_cap": 20.0, "stt_sell_pct": 0.0015,
            "exchange_pct": 0.0003503, "ipft_pct": 0.000005, "sebi_pct": 0.000001,
            "stamp_buy_pct": 0.00003, "gst_pct": 0.18},
}
DHAN_EXPECTED = {
    "eq_intraday": {"brokerage_pct": 0.0003, "brokerage_cap": 20.0, "stt_sell_pct": 0.00025,
                    "exchange_pct": 0.000030699, "ipft_pct": 0.000001, "sebi_pct": 0.000001,
                    "stamp_buy_pct": 0.00003, "gst_pct": 0.18},
    "fut": {"brokerage_pct": None, "brokerage_cap": 20.0, "stt_sell_pct": 0.0005,
            "exchange_pct": 0.0000173, "ipft_pct": 0.000001, "sebi_pct": 0.000001,
            "stamp_buy_pct": 0.00002, "gst_pct": 0.18},
    "opt": {"brokerage_pct": None, "brokerage_cap": 20.0, "stt_sell_pct": 0.0015,
            "exchange_pct": 0.0003503, "ipft_pct": 0.000005, "sebi_pct": 0.000001,
            "stamp_buy_pct": 0.00003, "gst_pct": 0.18},
}


class DhanRates(unittest.TestCase):
    def test_the_dhan_table_holds_the_published_fractions(self):
        d = india.DHAN_RATES
        self.assertEqual(d["checked"], "2026-12-05")
        self.assertEqual(set(d), set(india.RATES))
        for seg, row in DHAN_EXPECTED.items():
            self.assertEqual(set(d[seg]), set(india.RATES[seg]), seg)
            for k, v in row.items():
                if v is None:
                    self.assertIsNone(d[seg][k], (seg, k))
                else:
                    self.assertAlmostEqual(d[seg][k], v, places=12, msg=(seg, k))

    def test_the_zerodha_table_and_clock_constants_stay_as_they_were(self):
        self.assertEqual(india.RATES, ZERODHA_RATES_LITERAL)
        self.assertEqual((india.SQUARE_OFF, india.FLAT_BY), (time(15, 20), time(15, 15)))
        import inspect
        self.assertEqual(list(inspect.signature(india.round_trip).parameters),
                         ["segment", "qty", "buy", "sell", "rates"])
        self.assertEqual(list(inspect.signature(india.leg_costs).parameters),
                         ["segment", "side", "qty", "price", "rates"])
        # a Dhan table has to exist beside it, not replace it
        self.assertIsNot(india.DHAN_RATES, india.RATES)

    def test_rates_for_resolves_a_broker_name(self):
        for b in ("zerodha", "ZERODHA", None, ""):
            self.assertIs(india.rates_for(b), india.RATES, b)
        for b in ("dhan", "Dhan"):
            self.assertIs(india.rates_for(b), india.DHAN_RATES, b)
        with self.assertRaisesRegex(ValueError, "upstox"):
            india.rates_for("upstox")
        self.assertEqual(india.BROKERS, ("zerodha", "dhan"))
        self.assertEqual(india.BROKER_RATES, {"zerodha": india.RATES, "dhan": india.DHAN_RATES})

    def test_broker_name_gives_the_display_name(self):
        self.assertEqual([india.broker_name(b) for b in ("dhan", "DHAN", "zerodha", None, "")],
                         ["Dhan", "Dhan", "Zerodha", "Zerodha", "Zerodha"])
        with self.assertRaisesRegex(ValueError, "upstox"):
            india.broker_name("upstox")
        self.assertEqual(india.BROKER_NAMES, {"zerodha": "Zerodha", "dhan": "Dhan"})

    def test_square_off_for_gives_each_brokers_time_per_segment(self):
        for seg in ("eq_intraday", "fut", "opt"):
            self.assertEqual(india.square_off_for("zerodha", seg), time(15, 20), seg)
            self.assertEqual(india.square_off_for(None, seg), time(15, 20), seg)
        self.assertEqual(india.square_off_for("dhan", "eq_intraday"), time(15, 10))
        self.assertEqual(india.square_off_for("dhan", "fut"), time(15, 25))
        self.assertEqual(india.square_off_for("dhan", "opt"), time(15, 25))
        with self.assertRaisesRegex(ValueError, "upstox"):
            india.square_off_for("upstox", "eq_intraday")
        self.assertEqual(india.SQUARE_OFF, time(15, 20))

    def test_dhan_futures_and_options_brokerage_is_a_flat_20_a_leg(self):
        d, z = india.DHAN_RATES, india.RATES
        fut_d = india.round_trip("fut", 75, 100.0, 100.0, rates=d)
        fut_z = india.round_trip("fut", 75, 100.0, 100.0, rates=z)
        self.assertEqual(fut_d["brokerage"], 40.0)
        self.assertEqual(fut_z["brokerage"], 4.5)
        self.assertEqual(india.round_trip("opt", 75, 100.0, 100.0, rates=d)["brokerage"], 40.0)
        self.assertEqual(india.round_trip("eq_intraday", 10, 1000.0, 1000.0, rates=d)["brokerage"], 6.0)
        self.assertAlmostEqual(fut_d["total"] - fut_z["total"], 41.89, delta=0.011)

    def test_dhan_cost_figures_by_hand(self):
        # fut 75 x 100 both ways: turnover 15,000; brokerage 20 + 20 = 40.00; STT 0.0005 x 7,500 = 3.75 -> 4;
        # NSE 15,000 x 0.0000173 = 0.2595 -> 0.26, IPFT 15,000 x 0.000001 = 0.015 -> 0.01 (the float is just
        # under, half-up on its exact value), exchange 0.27; SEBI 0.015 -> 0.01; GST 0.18 x (40 + 0.27 + 0.01)
        # = 7.2504 -> 7.25; stamp 0.00002 x 7,500 = 0.15 -> 0; total 40 + 4 + 0.27 + 7.25 + 0.01 + 0 = 51.53
        f = india.round_trip("fut", 75, 100.0, 100.0, rates=india.DHAN_RATES)
        self.assertEqual((f["brokerage"], f["stt"], f["exchange"], f["sebi"], f["gst"], f["stamp"], f["total"]),
                         (40.0, 4.0, 0.27, 0.01, 7.25, 0.0, 51.53))
        # opt 75 x 100 both ways: brokerage 40; STT 0.0015 x 7,500 = 11.25 -> 11; NSE 15,000 x 0.0003503 = 5.2545
        # -> 5.25, IPFT 15,000 x 0.000005 = 0.075 -> 0.08 (exchange 5.33); SEBI 0.01; GST 0.18 x (40 + 5.33 + 0.01)
        # = 8.1612 -> 8.16; stamp 0.00003 x 7,500 = 0.225 -> 0; total 40 + 11 + 5.33 + 8.16 + 0.01 = 64.50
        o = india.round_trip("opt", 75, 100.0, 100.0, rates=india.DHAN_RATES)
        self.assertEqual((o["brokerage"], o["stt"], o["exchange"], o["gst"], o["stamp"], o["total"]),
                         (40.0, 11.0, 5.33, 8.16, 0.0, 64.5))
        # equity 10 x 1,000 both ways: turnover 20,000; brokerage 0.0003 x 10,000 = 3.00 a leg = 6.00;
        # STT 0.00025 x 10,000 = 2.5 -> 3; NSE 20,000 x 0.000030699 = 0.61398 -> 0.61, IPFT 0.02 (exchange 0.63);
        # SEBI 0.02; GST 0.18 x (6 + 0.63 + 0.02) = 1.197 -> 1.20; stamp 0.00003 x 10,000 = 0.3 -> 0;
        # total 6 + 3 + 0.63 + 1.20 + 0.02 = 10.85
        e = india.round_trip("eq_intraday", 10, 1000.0, 1000.0, rates=india.DHAN_RATES)
        self.assertEqual((e["brokerage"], e["stt"], e["exchange"], e["sebi"], e["gst"], e["total"]),
                         (6.0, 3.0, 0.63, 0.02, 1.2, 10.85))
