import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

from _load import load, ROOT, FIX

ticket = load("bharat-broker", "ticket")
check = load("bharat-risk", "check")
india = load("bharat-broker", "india")

CFG_PATH = os.path.join(ROOT, "bharat-budget", "config.example.json")
ORDERS_PATH = os.path.join(FIX, "bharat-risk", "orders-reliance.json")
PLAN_PATH = os.path.join(FIX, "bharat-budget", "plan-reliance.json")
NOW = "2026-10-19 09:51"
TODAY = "2026-10-19"
REL_CALL = {"symbol": "RELIANCE", "exchange": "NSE", "product": "MIS", "side": "buy", "qty": "73", "type": "market",
            "time_in_force": "day", "order_class": "bracket", "take_profit_limit_price": "1240.25",
            "stop_loss_stop_price": "1215.35"}
REL_PLAIN = ("BUY 73 RELIANCE, market, good for today / stop-loss 1215.35 / take-profit 1240.25 / max loss about "
             "Rs 987.73 with costs if the stop fills at 1215.35 (it can fill worse in a fast market or a band freeze)")
KITE_ENTRY = {"variety": "regular", "exchange": "NSE", "tradingsymbol": "RELIANCE", "product": "MIS",
              "validity": "DAY", "transaction_type": "BUY", "quantity": 73, "order_type": "MARKET",
              "market_protection": -1}
KITE_STOP = {"variety": "regular", "exchange": "NSE", "tradingsymbol": "RELIANCE", "product": "MIS",
             "validity": "DAY", "transaction_type": "SELL", "quantity": 73, "order_type": "SL-M",
             "trigger_price": 1215.35, "market_protection": -1}


def rel(**over):
    with open(ORDERS_PATH) as fh:
        o = json.load(fh)["orders"][0]
    o.update(over)
    return o


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = ticket.main(argv)
    return code, out.getvalue(), err.getvalue()


class ExplicitYes(unittest.TestCase):
    def yes(self, reply, order=None, batch=("RELIANCE", "TCS")):
        return ticket.parse_yes(reply, order or rel(), batch)[0]

    def test_plain_yes_counts(self):
        for r in ("yes", "Yes.", "YES", "y", "yes place it", "Yes, buy it", "yes RELIANCE", "yes 73 RELIANCE",
                  "yes 1215.35", "yes max loss 987.73", "yes target 1240.25"):
            self.assertTrue(self.yes(r), r)

    def test_anything_else_does_not(self):
        for r in ("", "sure", "ok", "okay", "go", "do it", "yeah", "haan", "theek hai", "send it",
                  "yes to all", "yes, all of them", "yes both", "yes TCS", "yes 74", "yes but stop at 1210",
                  "yes, stop 1215.35", "yes?", "no", "not yes", "yes, wait", "yes if it is under 1230"):
            self.assertFalse(self.yes(r), r)

    def test_every_number_in_the_yes_must_be_this_orders(self):
        # 73 is the qty, but 1300 is not the limit, stop, target or max loss
        for r in ("yes 73 at 1300", "yes 73 shares, and 5000 more", "yes 73 at 1227.85"):
            self.assertFalse(self.yes(r, order=rel(type="limit", limit_price="1227.80")), r)
        self.assertTrue(self.yes("yes 73 at 1227.80", order=rel(type="limit", limit_price="1227.80")))

    def test_a_yes_naming_a_stock_outside_the_batch(self):
        for r in ("yes TCS", "yes tcs", "yes buy INFY", "yes, go for HDFCBANK"):
            ok, why = ticket.parse_yes(r, rel(), ["RELIANCE"])
            self.assertFalse(ok, r)
        self.assertIn("tcs", ticket.parse_yes("yes tcs", rel(), ["RELIANCE"])[1].lower())

    def test_a_yes_for_the_other_side(self):
        self.assertFalse(self.yes("yes sell it"))                                # this order is a buy
        self.assertTrue(self.yes("yes sell 73", order=rel(side="sell")))

    def test_a_yes_naming_its_own_fno_contract(self):
        opt = {"symbol": "NIFTY26NOV24000CE", "exchange": "NFO", "side": "buy", "qty": "65", "type": "limit",
               "limit_price": "120.50", "time_in_force": "day"}
        for r in ("yes NIFTY26NOV24000CE", "yes 65 NIFTY26NOV24000CE at 120.50", "yes buy nifty26nov24000ce"):
            self.assertTrue(ticket.parse_yes(r, opt, ["NIFTY26NOV24000CE"])[0], r)
        self.assertFalse(ticket.parse_yes("yes NIFTY26NOV24100CE", opt, ["NIFTY26NOV24000CE"])[0])

    def test_a_count_in_words_is_a_number_too(self):
        # "one share" is 1, not this order's 73; "this one" points at the order
        for r in ("yes one share", "yes, one lot", "yes buy one"):
            self.assertFalse(self.yes(r), r)
        for r in ("yes this one", "yes, that one, place it"):
            self.assertTrue(self.yes(r), r)
        self.assertTrue(self.yes("yes one share", order=rel(qty="1")))
        self.assertTrue(self.yes("yes 360ONE", order=rel(symbol="360ONE"), batch=("360ONE",)))   # its own name

    def test_a_yes_for_another_order_type(self):
        lim = rel(type="limit", limit_price="1227.80")
        for r, o in (("yes at market", lim), ("yes, market order", lim), ("yes at limit", rel()),
                     ("yes limit price", rel())):
            ok, why = ticket.parse_yes(r, o, ["RELIANCE"])
            self.assertFalse(ok, (r, o["type"]))
            self.assertIn(o["type"], why)
        self.assertTrue(self.yes("yes at market", order=rel()))
        self.assertTrue(self.yes("yes limit 1227.80", order=lim))

    def test_every_number_the_ticket_shows_can_be_repeated(self):
        stop = rel(type="stop", stop_price="1250")
        stop.pop("order_class", None)
        for k in ("take_profit_limit_price", "stop_loss_stop_price"):
            stop.pop(k, None)
        self.assertIn("1,250", ticket.plain(stop))
        self.assertTrue(self.yes("yes 73 at 1250", order=stop))
        fut = {"symbol": "NIFTY26NOVFUT", "exchange": "NFO", "side": "buy", "qty": "150", "lot": 75, "lots": 2,
               "type": "limit", "limit_price": "24000.00", "time_in_force": "day"}
        self.assertTrue(ticket.parse_yes("yes 2 lots at 24000", fut, ["NIFTY26NOVFUT"])[0])
        for r in ("yes 3 lots", "yes 75"):          # a lot's size is not this order's amount: 75 of 150 units
            self.assertFalse(ticket.parse_yes(r, fut, ["NIFTY26NOVFUT"])[0], r)


class TicketShape(unittest.TestCase):
    def test_the_order_fields_leave_out_why_and_plan(self):
        self.assertEqual(ticket.tool_input(rel()), REL_CALL)
        self.assertEqual(ticket.fingerprint(rel()), ticket.fingerprint(REL_CALL))
        self.assertEqual(ticket.fingerprint(rel()), check.fingerprint(rel()))

    def test_kite_calls_are_the_entry_then_one_stop(self):
        calls = ticket.kite_calls(rel())
        self.assertEqual([(c["when"], c["tool"]) for c in calls],
                         [("now", "place_order"), ("after the entry fills", "place_order")])
        self.assertEqual((calls[0]["input"], calls[1]["input"]), (KITE_ENTRY, KITE_STOP))
        # the target is never sent as a second exit order: two exits could both fill and leave you short
        self.assertNotIn(1240.25, [c["input"].get("price") for c in calls])
        lim = ticket.kite_calls(rel(type="limit", limit_price="1227.80"))[0]["input"]
        self.assertEqual((lim["order_type"], lim["price"]), ("LIMIT", 1227.8))
        self.assertNotIn("market_protection", lim)  # a limit order has its own price protection
        flat = {"symbol": "RELIANCE", "exchange": "NSE", "product": "MIS", "side": "sell", "qty": "73",
                "type": "market", "time_in_force": "day"}
        self.assertEqual(len(ticket.kite_calls(flat)), 1)

    def test_plain_english_and_max_loss_with_costs(self):
        self.assertEqual(ticket.plain(rel()), REL_PLAIN)
        self.assertEqual(ticket.plain({"symbol": "TCS", "side": "sell", "qty": "1", "type": "limit",
                                       "limit_price": "2500", "time_in_force": "day"}),
                         "SELL 1 share of TCS, limit order at Rs 2,500, good for today")
        lim = rel(type="limit", limit_price="1227.00")
        cost = india.round_trip("eq_intraday", 73, 1227.0, 1215.35)["total"]
        self.assertEqual(ticket.max_loss(lim), (round(73 * 11.65 + cost, 2), 1215.35))
        no_plan = dict(REL_CALL)
        self.assertEqual(ticket.max_loss(no_plan), (None, 1215.35))


class KiteKeyFile(unittest.TestCase):
    def example(self):
        with open(os.path.join(ROOT, "bharat-broker", "kite-mcp-server.env.example")) as fh:
            lines = fh.read().splitlines()
        note = " ".join(x.lstrip("# ") for x in lines if x.startswith("#"))
        return note, dict(x.split("=", 1) for x in lines if x and not x.startswith("#"))

    def test_example_is_one_shared_self_hosted_kite_server_with_placeholder_keys(self):
        note, env = self.example()
        for k in ("KITE_API_KEY", "KITE_API_SECRET"):
            self.assertIn("NEVER_IN_CHAT", env[k])
        self.assertEqual(set(env["EXCLUDED_TOOLS"].split(",")),   # GTT orders are orders too
                         {"place_order", "modify_order", "cancel_order", "place_gtt_order", "modify_gtt_order",
                          "delete_gtt_order"})
        for words in ("self-hosted", "static IP", "Needs approval", "APP_MODE=http",
                      "http://127.0.0.1:8080/callback", "never stdio"):
            self.assertIn(words, note)

    def test_keys_go_in_the_key_file_never_in_the_example(self):
        # the example is tracked by git: a key typed into it ships with the next commit
        note, env = self.example()
        for k in ("KITE_API_KEY", "KITE_API_SECRET"):
            self.assertIn("NOT_HERE", env[k],
                          "a real key in the tracked example? put the placeholder back and regenerate the key")
        for words in ("Do not fill in this file", "~/.config/kite-mcp-server/env"):
            self.assertIn(words, note)
        with open(os.path.join(ROOT, ".gitignore")) as fh:
            ignored = fh.read().splitlines()
        for name in ("claude_desktop_config.json", ".env", ".mcp.json", "kite-mcp-server.env"):
            self.assertIn(name, ignored)


import example_values as EX  # noqa: E402
FUT = {"symbol": EX.FUT_CONTRACT, "exchange": "NFO", "product": "MIS", "side": "buy", "qty": "65", "type": "market",
       "time_in_force": "day", "order_class": "bracket", "take_profit_limit_price": "23203.60",
       "stop_loss_stop_price": "23040.30", "instrument": "fut", "underlying": "NIFTY", "lots": 1, "lot": 65,
       "expiry": EX.FUT_EXPIRY}


class Futures(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.pf = os.path.join(self.d, "portfolio.json")
        self.orders = os.path.join(self.d, "orders.json")

    def tearDown(self):
        shutil.rmtree(self.d)

    def test_the_two_kite_calls_on_nfo(self):
        calls = ticket.kite_calls(FUT)
        base = {"variety": "regular", "exchange": "NFO", "tradingsymbol": EX.FUT_CONTRACT, "product": "MIS",
                "validity": "DAY", "quantity": 65, "market_protection": -1}
        self.assertEqual(calls[0]["input"], dict(base, transaction_type="BUY", order_type="MARKET"))
        self.assertEqual(calls[1]["input"], dict(base, transaction_type="SELL", order_type="SL-M",
                                                 trigger_price=23040.3))

    def test_paper_round_trip_pays_futures_charges(self):
        pf = ticket.apply_fill(self.pf, {"budget": 200000}, EX.FUT_CONTRACT, "buy", 65, EX.FUT_PRICE, EX.FUT_DATE)
        self.assertEqual(pf["cash"], round(200000 - india.leg_costs("fut", "buy", 65, EX.FUT_PRICE)["total"], 2))
        pf = ticket.apply_fill(self.pf, {"budget": 200000}, EX.FUT_CONTRACT, "sell", 65, EX.FUT_TARGET, EX.FUT_DATE)
        legs = (india.leg_costs("fut", "buy", 65, EX.FUT_PRICE)["total"]
                + india.leg_costs("fut", "sell", 65, EX.FUT_TARGET)["total"])
        self.assertEqual(pf["cash"], round(200000 + 65 * (EX.FUT_TARGET - EX.FUT_PRICE) - legs, 2))
        self.assertEqual(pf["positions"], [])

    def test_flatten_a_futures_position(self):
        ticket.apply_fill(self.pf, {"budget": 200000}, EX.FUT_CONTRACT, "buy", 65, EX.FUT_PRICE, EX.FUT_DATE)
        plan = os.path.join(self.d, "plan.json")
        with open(plan, "w") as fh:
            json.dump({"symbol": "NIFTY", "contract": EX.FUT_CONTRACT, "lot": 65, "instrument": "fut",
                       "flat_by": "15:15"}, fh)
        code, text, err = run(["flatten", "--symbol", EX.FUT_CONTRACT, "--orders", self.orders, "--portfolio",
                               self.pf, "--plan", plan, "--now", "2026-10-21 15:15"])
        self.assertEqual(code, 0, err)
        with open(self.orders) as fh:
            o = json.load(fh)["orders"][0]
        self.assertEqual((o["exchange"], o["qty"], o["instrument"], o["lot"]), ("NFO", "65", "fut", 65))
        r = check.check([o], {"budget": 200000, "allow_fno": True}, now=check.parse_now("2026-10-21 15:15"),
                        portfolio={"cash": 50000, "positions": [{"ticker": EX.FUT_CONTRACT, "shares": 65}]})
        self.assertEqual(r["results"][0]["verdict"], "PASS", r["results"][0])

    def flatten(self, *extra):
        return run(["flatten", "--orders", self.orders, "--portfolio", self.pf, "--plan", os.path.join(self.d, "no"),
                    "--config", os.path.join(self.d, "no"), "--now", "2026-11-04 15:15"] + list(extra))

    def risk_on_the_exit(self, sym, qty):
        with open(self.orders) as fh:
            o = json.load(fh)["orders"][0]
        r = check.check([o], {"budget": 200000, "allow_fno": True}, now=check.parse_now("2026-11-04 15:15"),
                        portfolio={"cash": 50000, "positions": [{"ticker": sym, "shares": qty}]})
        return o, r["results"][0]

    def test_flatten_a_futures_name_with_digits(self):
        # bharat-risk reads NIFTYNXT50 and 360ONE futures (digits in the name): the flatten ticket must go to NFO
        for sym, qty in (("NIFTYNXT5026NOVFUT", "25"), ("360ONE26NOVFUT", "500")):
            code, _, err = self.flatten("--symbol", sym, "--qty", qty)
            self.assertEqual(code, 0, err)
            o, res = self.risk_on_the_exit(sym, float(qty))
            self.assertEqual((o["exchange"], o.get("instrument")), ("NFO", "fut"), sym)
            self.assertEqual((res["verdict"], res["kind"]), ("PASS", "exit"), res)

    def test_paper_fill_of_a_futures_name_with_digits_pays_only_the_charges(self):
        pf = ticket.apply_fill(self.pf, {"budget": 200000}, "360ONE26NOVFUT", "buy", 500, 1200.0, "2026-11-04")
        self.assertEqual(pf["cash"], round(200000 - india.leg_costs("fut", "buy", 500, 1200.0)["total"], 2))

    def test_flatten_an_option_name_with_digits_goes_to_nfo_at_a_limit(self):
        code, _, err = self.flatten("--symbol", "360ONE26NOV1200CE", "--qty", "500")
        self.assertEqual(code, 1)
        self.assertIn("--limit PRICE", err)
        code, _, err = self.flatten("--symbol", "360ONE26NOV1200CE", "--qty", "500", "--limit", "12.30")
        self.assertEqual(code, 0, err)
        o, res = self.risk_on_the_exit("360ONE26NOV1200CE", 500.0)
        self.assertEqual((o["exchange"], o.get("instrument"), o["type"], o["limit_price"]),
                         ("NFO", "opt", "limit", "12.30"))
        self.assertEqual((res["verdict"], res["kind"]), ("PASS", "exit"), res)


class Flow(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.orders = os.path.join(self.d, "orders.json")
        shutil.copy(ORDERS_PATH, self.orders)
        self.cfg = os.path.join(self.d, "config.json")
        shutil.copy(CFG_PATH, self.cfg)
        self.risk = os.path.join(self.d, "state", "risk.json")
        self.state = os.path.join(self.d, "state", "broker.json")
        self.pf = os.path.join(self.d, "portfolio.json")
        self.none = os.path.join(self.d, "none")

    def tearDown(self):
        shutil.rmtree(self.d)

    def args(self, *extra, **kw):
        return list(extra) + ["--orders", self.orders, "--config", self.cfg, "--risk", self.risk,
                              "--state", self.state, "--now", kw.get("now", NOW)]

    def run_risk(self, now=NOW):
        with redirect_stdout(io.StringIO()):
            return check.main(["--orders", self.orders, "--config", self.cfg, "--portfolio", self.pf,
                               "--prices", self.none, "--state", self.state, "--entry", self.none,
                               "--now", now, "--out", self.risk])

    def state_doc(self):
        with open(self.state) as fh:
            return json.load(fh)

    def set_cfg(self, **over):
        with open(self.cfg) as fh:
            c = json.load(fh)
        c.update(over)
        with open(self.cfg, "w") as fh:
            json.dump(c, fh)

    def test_nothing_is_ready_before_the_risk_check(self):
        code, text, _ = run(self.args("show"))
        self.assertEqual(code, 1)
        self.assertIn("NOT READY", text)
        self.assertNotIn("Reply \"yes\"", text)
        code, _, err = run(self.args("approve", "--index", "1", "--reply", "yes"))
        self.assertIn("not ready", err)

    def test_the_paper_flow(self):
        self.assertEqual(self.run_risk(), 0)
        code, text, _ = run(self.args("show", "--index", "1"))
        self.assertEqual(code, 0)
        self.assertIn("ORDER 1 of 1, PAPER ledger (no broker)", text)
        for part in REL_PLAIN.split(" / "):
            self.assertIn("  " + part + "\n", text)
        self.assertIn("costs (Zerodha, round trip): Rs 78.88 at the stop, Rs 79.94 at the target", text)
        self.assertIn("READY: bharat-risk PASS", text)
        self.assertNotIn("place_order", text)

        code, text, _ = run(self.args("approve", "--index", "1", "--reply", "sure"))
        self.assertEqual(code, 1)
        self.assertFalse(os.path.exists(self.state))
        code, text, _ = run(self.args("approve", "--index", "1", "--reply", "yes"))
        self.assertEqual(code, 0)
        self.assertIn("Paper: no broker call", text)
        self.assertIn("--filled-qty 73 --filled-price P", text)
        code, _, err = run(self.args("approve", "--index", "1", "--reply", "yes"))
        self.assertIn("APPROVED", err)

        code, text, _ = run(self.args("result", "--index", "1", "--status", "placed", "--filled-qty", "73",
                                      "--filled-price", "1228.10", "--portfolio", self.pf, now="2026-10-19 09:55"))
        self.assertEqual(code, 0)
        self.assertIn("charges Rs 29.95). Cash now Rs 1,10,318.75.", text)
        st = self.state_doc()
        self.assertEqual([r["status"] for r in st["orders"]], ["approved", "placed", "filled"])
        appr = st["orders"][0]
        self.assertEqual((appr["reply"], appr["kind"], appr["max_loss"], appr["date"], appr["broker"]),
                         ("yes", "entry", 987.73, TODAY, "paper ledger"))
        self.assertEqual(appr["at"], "2026-10-19T09:51:00+05:30")
        with open(self.pf) as fh:
            pf = json.load(fh)
        # 2,00,000 - 73 x 1228.10 - 29.95 charges on the buy
        self.assertEqual((pf["cash"], pf["positions"][0]["shares"], pf["charges"]), (110318.75, 73, {TODAY: 29.95}))
        code, text, _ = run(["log", "--state", self.state, "--now", NOW])
        self.assertIn("max loss Rs 987.73", text)
        res = check.check([rel()], {"budget": 200000}, state=st, now=check.parse_now("2026-10-19 10:30"))
        self.assertIn("already placed today", " ".join(res["results"][0]["reasons"]))

    def test_flatten_by_15_15(self):
        self.run_risk()
        run(self.args("approve", "--index", "1", "--reply", "yes"))
        run(self.args("result", "--index", "1", "--status", "placed", "--filled-qty", "73",
                      "--filled-price", "1228.10", "--portfolio", self.pf))
        late = "2026-10-19 15:15"
        code, text, _ = run(["flatten", "--symbol", "RELIANCE", "--orders", self.orders, "--portfolio", self.pf,
                             "--plan", PLAN_PATH, "--config", self.cfg, "--now", late])
        self.assertEqual(code, 0)
        self.assertIn("SELL 73 shares of RELIANCE, market order, good for today (flat by 15:15 IST)", text)
        self.assertIn("cancel it FIRST", text)
        with open(self.orders) as fh:
            self.assertEqual(ticket.tool_input(json.load(fh)["orders"][0]),
                             {"symbol": "RELIANCE", "exchange": "NSE", "product": "MIS", "side": "sell", "qty": "73",
                              "type": "market", "time_in_force": "day"})
        self.assertEqual(self.run_risk(now=late), 0)        # after the 14:45 entry cutoff: an exit still passes
        self.assertEqual(run(self.args("approve", "--index", "1", "--reply", "yes sell 73", now=late))[0], 0)
        code, _, _ = run(self.args("result", "--index", "1", "--status", "placed", "--filled-qty", "73",
                                   "--filled-price", "1225.00", "--portfolio", self.pf, now="2026-10-19 15:16"))
        with open(self.pf) as fh:
            pf = json.load(fh)
        sell_charges = india.leg_costs("eq_intraday", "sell", 73, 1225.0)["total"]
        self.assertEqual(sell_charges, 48.95)
        self.assertEqual((pf["cash"], pf["positions"]), (round(110318.75 + 73 * 1225.0 - 48.95, 2), []))
        code, _, err = run(["flatten", "--symbol", "RELIANCE", "--orders", self.orders, "--portfolio", self.pf,
                            "--now", late])
        self.assertIn("nothing to flatten", err)

    def test_live_needs_the_static_ip(self):
        # live refuses --now, so the real clock is pinned here instead
        self.set_cfg(paper=False)
        old_t, old_c = ticket.parse_now, check.parse_now
        ticket.parse_now = lambda text: old_t(text or NOW)
        check.parse_now = lambda text: old_c(text or NOW)
        self.addCleanup(setattr, ticket, "parse_now", old_t)
        self.addCleanup(setattr, check, "parse_now", old_c)
        self.args = lambda *extra, **kw: list(extra) + ["--orders", self.orders, "--config", self.cfg,
                                                        "--risk", self.risk, "--state", self.state]
        with redirect_stdout(io.StringIO()):
            check.main(["--orders", self.orders, "--config", self.cfg, "--portfolio", self.pf,
                        "--prices", self.none, "--state", self.state, "--entry", self.none, "--out", self.risk])
        code, text, _ = run(self.args("show", "--index", "1"))
        self.assertEqual(code, 1)
        self.assertIn("ORDER 1 of 1, LIVE ZERODHA ACCOUNT, REAL MONEY", text)
        self.assertIn("NOT READY: live API orders must come from a static IP registered in Kite", text)
        code, _, err = run(self.args("approve", "--index", "1", "--reply", "yes"))
        self.assertEqual(code, 1)
        self.set_cfg(paper=False, static_ip_registered=True)
        code, text, _ = run(self.args("show", "--index", "1"))
        self.assertEqual(code, 0)
        self.assertIn('"order_type": "SL-M"', text)
        self.assertIn("Allow once", text)
        code, text, _ = run(self.args("approve", "--index", "1", "--reply", "yes"))
        self.assertEqual(code, 0)
        self.assertIn("Now call the Kite MCP place_order with exactly:", text)
        self.assertIn('"trigger_price": 1215.35', text)
        msg = ticket.live_problem({"paper": False, "broker": "upstox", "static_ip_registered": True})
        for word in ("only", "Zerodha", "Dhan"):
            self.assertIn(word, msg)
        self.assertIsNone(ticket.live_problem({"paper": True}))

    def test_an_edited_order_is_not_ready(self):
        self.run_risk()
        with open(self.orders) as fh:
            doc = json.load(fh)
        doc["orders"][0]["qty"] = "74"
        with open(self.orders, "w") as fh:
            json.dump(doc, fh)
        code, text, _ = run(self.args("show", "--index", "1"))
        self.assertIn("was not in the last risk check", text)

    def test_yesterdays_check_does_not_count(self):
        self.run_risk(now="2026-10-16 09:51")
        code, text, _ = run(self.args("show", "--index", "1"))
        self.assertIn("not today", text)

    def test_blocked_orders_are_never_ready(self):
        self.assertEqual(self.run_risk(now="2026-10-19 09:20"), 1)
        code, text, _ = run(self.args("show", "--index", "1", now="2026-10-19 09:20"))
        self.assertIn("BLOCKED by bharat-risk: window: no new entries before 09:30", text)
        self.assertEqual(run(self.args("approve", "--index", "1", "--reply", "yes", now="2026-10-19 09:20"))[0], 1)

    def test_result_needs_an_approval_and_decline_is_logged(self):
        self.run_risk()
        code, _, err = run(self.args("result", "--index", "1", "--status", "placed"))
        self.assertIn("no yes recorded", err)
        run(self.args("decline", "--index", "1", "--reply", "no thanks"))
        code, text, _ = run(self.args("show", "--index", "1"))
        self.assertIn("DONE: declined", text)

    def test_fill_sell_relieves_the_oldest_lot_and_pays_charges(self):
        pf = {"cash": 0, "positions": [{"ticker": "ITC", "shares": 300, "lots": [
            {"id": "ITC-1", "date": "2026-10-16", "shares": 200, "cost": 54000.0},
            {"id": "ITC-2", "date": "2026-10-19", "shares": 100, "cost": 27500.0}]}]}
        with open(self.pf, "w") as fh:
            json.dump(pf, fh)
        code, text, _ = run(["fill", "--symbol", "ITC", "--side", "sell", "--qty", "250", "--price", "275",
                             "--date", TODAY, "--portfolio", self.pf, "--config", self.cfg, "--state", self.state])
        self.assertEqual(code, 0)
        with open(self.pf) as fh:
            pf = json.load(fh)
        charges = india.leg_costs("eq_intraday", "sell", 250, 275.0)["total"]
        self.assertEqual(pf["cash"], round(250 * 275.0 - charges, 2))
        self.assertEqual([(l["id"], l["shares"], l["cost"]) for l in pf["positions"][0]["lots"]],
                         [("ITC-2", 50, 13750.0)])
        code, _, err = run(["fill", "--symbol", "ITC", "--side", "sell", "--qty", "500", "--price", "275",
                            "--portfolio", self.pf, "--config", self.cfg, "--state", self.state])
        self.assertEqual(code, 1)
        self.assertNotIn("Traceback", err)


if __name__ == "__main__":
    unittest.main()


class ReviewFixes(unittest.TestCase):
    def setUp(self):
        Flow.setUp(self)

    def tearDown(self):
        Flow.tearDown(self)

    args = Flow.args
    run_risk = Flow.run_risk
    state_doc = Flow.state_doc
    set_cfg = Flow.set_cfg

    def test_the_log_keeps_the_loss_risk_checked(self):
        prices = os.path.join(self.d, "prices.json")
        with open(prices, "w") as fh:
            json.dump({"as_of": "2026-10-19T04:20:30Z", "prices": {"RELIANCE": 1229.0}}, fh)
        self.set_cfg(min_reward_risk=0.5, max_loss_per_trade_inr=1500)
        with redirect_stdout(io.StringIO()):
            check.main(["--orders", self.orders, "--config", self.cfg, "--portfolio", self.pf, "--prices", prices,
                        "--state", self.state, "--entry", self.none, "--now", NOW, "--out", self.risk])
        with open(self.risk) as fh:
            checked = json.load(fh)["results"][0]["max_loss"]
        self.assertGreater(checked, 987.73)                     # measured from the fresher, higher price
        run(self.args("approve", "--index", "1", "--reply", "yes"))
        self.assertEqual(self.state_doc()["orders"][0]["max_loss"], checked)

    def test_a_stale_pass_is_not_a_yes(self):
        self.run_risk()
        code, _, err = run(self.args("approve", "--index", "1", "--reply", "yes", now="2026-10-19 10:20"))
        self.assertEqual(code, 1)
        self.assertIn("the risk check is 29 minutes old", err)
        self.run_risk(now="2026-10-19 14:44")
        code, _, err = run(self.args("approve", "--index", "1", "--reply", "yes", now="2026-10-19 14:50"))
        self.assertEqual(code, 1)
        self.assertIn("no new entries after 14:45 IST", err)

    def test_live_refuses_a_pinned_clock(self):
        self.set_cfg(paper=False, static_ip_registered=True)
        code, _, err = run(self.args("show"))
        self.assertEqual(code, 1)
        self.assertIn("--now and --today are for tests and paper only", err)

    def test_a_yes_naming_another_symbol(self):
        o = rel()
        for r in ("yes HDFCBANK", "yes M&M", "yes BAJAJ-AUTO"):
            self.assertFalse(ticket.parse_yes(r, o, ["RELIANCE", "HDFCBANK", "M&M", "BAJAJ-AUTO"])[0], r)
        self.assertTrue(ticket.parse_yes("yes RELIANCE", o, ["RELIANCE", "HDFCBANK"])[0])

    def test_the_sl_m_step_says_what_to_do(self):
        self.set_cfg(paper=False, static_ip_registered=True)
        old = ticket.parse_now
        ticket.parse_now = lambda text: old(text or NOW)
        old_c = check.parse_now
        check.parse_now = lambda text: old_c(text or NOW)
        try:
            with redirect_stdout(io.StringIO()):
                check.main(["--orders", self.orders, "--config", self.cfg, "--portfolio", self.pf, "--prices",
                            self.none, "--state", self.state, "--entry", self.none, "--out", self.risk])
            code, text, err = run(["approve", "--index", "1", "--reply", "yes", "--orders", self.orders, "--config",
                                   self.cfg, "--risk", self.risk, "--state", self.state])
        finally:
            ticket.parse_now, check.parse_now = old, old_c
        self.assertEqual(code, 0, err)
        self.assertIn("quantity = the FILLED quantity", text)
        self.assertIn("If the stop is rejected or denied, the position has no stop: flatten it now", text)


def _opt_order(**over):
    size = load("bharat-budget", "size")
    import test_budget as TB
    o = size.bracket_order(size.size_trade(dict(TB.OPT_PLAN, premium_source="user"), TB.opt_cfg(),
                                           today=EX.OPT_DATE))
    o.update(over)
    return o


class Options(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.pf = os.path.join(self.d, "portfolio.json")
        self.orders = os.path.join(self.d, "orders.json")

    def tearDown(self):
        shutil.rmtree(self.d)

    def test_a_limit_buy_then_a_stop_limit(self):
        o = _opt_order()
        self.assertEqual(o["stop_loss_limit_price"], "122.85")        # 10 ticks under the 123.35 trigger
        calls = ticket.kite_calls(o)
        base = {"variety": "regular", "exchange": "NFO", "tradingsymbol": EX.OPT_CONTRACT, "product": "MIS",
                "validity": "DAY", "quantity": 65}
        self.assertEqual(calls[0]["input"], dict(base, transaction_type="BUY", order_type="LIMIT", price=162.95))
        self.assertEqual(calls[1]["input"], dict(base, transaction_type="SELL", order_type="SL", trigger_price=123.35,
                                                 price=122.85))

    def test_the_ticket_says_a_stop_limit_may_not_fill(self):
        self.assertIn("may not fill in a fast move", "\n".join(ticket.plain_parts(_opt_order())))

    def test_the_stop_limit_floor_is_one_tick(self):
        size = load("bharat-budget", "size")
        import test_budget as TB
        p = dict(TB.OPT_PLAN, premium_source="user", entry=3.0, stop=0.30, target=6.0)
        o = size.bracket_order(size.size_trade(p, TB.opt_cfg(min_reward_risk=None), today=EX.OPT_DATE))
        self.assertEqual(o["stop_loss_limit_price"], "0.05")

    def test_paper_round_trip_pays_the_premium_and_option_charges(self):
        pf = ticket.apply_fill(self.pf, {"budget": 200000}, EX.OPT_CONTRACT, "buy", 65, EX.OPT_PREMIUM, EX.OPT_DATE)
        buy = india.leg_costs("opt", "buy", 65, EX.OPT_PREMIUM)["total"]
        self.assertEqual(pf["cash"], round(200000 - 65 * EX.OPT_PREMIUM - buy, 2))
        pf = ticket.apply_fill(self.pf, {"budget": 200000}, EX.OPT_CONTRACT, "sell", 65, EX.OPT_TARGET, EX.OPT_DATE)
        sell = india.leg_costs("opt", "sell", 65, EX.OPT_TARGET)["total"]
        self.assertEqual(pf["cash"], round(200000 + 65 * (EX.OPT_TARGET - EX.OPT_PREMIUM) - buy - sell, 2))

    def test_the_max_loss_uses_option_costs(self):
        self.assertEqual(ticket.max_loss(_opt_order())[0], EX.OPT_MAX_LOSS)

    def test_flatten_rounds_the_limit_down_to_the_tick(self):
        ticket.apply_fill(self.pf, {"budget": 200000}, EX.OPT_CONTRACT, "buy", 65, EX.OPT_PREMIUM, EX.OPT_DATE)
        args = ["flatten", "--symbol", EX.OPT_CONTRACT, "--orders", self.orders, "--portfolio", self.pf,
                "--plan", os.path.join(self.d, "none.json"), "--now", "2026-10-21 15:15"]
        for given, sent, note in (("150.03", "150.00", True), ("150.00", "150.00", False)):
            code, out, err = run(args + ["--limit", given])
            self.assertEqual(code, 0, err)
            with open(self.orders) as fh:
                self.assertEqual(json.load(fh)["orders"][0]["limit_price"], sent)
            self.assertEqual("off NSE's 0.05 tick" in out, note, out)
            if note:
                self.assertIn("150.03", out)

    def test_flatten_refuses_a_limit_under_one_tick(self):
        ticket.apply_fill(self.pf, {"budget": 200000}, EX.OPT_CONTRACT, "buy", 65, EX.OPT_PREMIUM, EX.OPT_DATE)
        args = ["flatten", "--symbol", EX.OPT_CONTRACT, "--orders", self.orders, "--portfolio", self.pf,
                "--plan", os.path.join(self.d, "none.json"), "--now", "2026-10-21 15:15"]
        code, out, err = run(args + ["--limit", "0.04"])
        self.assertEqual(code, 1, out)
        self.assertIn("0.04", err)
        self.assertIn("0.05", err)
        self.assertFalse(os.path.exists(self.orders))
        code, out, err = run(args + ["--limit", "0.05"])
        self.assertEqual(code, 0, err)
        with open(self.orders) as fh:
            self.assertEqual(json.load(fh)["orders"][0]["limit_price"], "0.05")
        self.assertNotIn("off NSE's 0.05 tick", out)

    def test_flatten_refuses_a_limit_that_is_not_a_number(self):
        ticket.apply_fill(self.pf, {"budget": 200000}, EX.OPT_CONTRACT, "buy", 65, EX.OPT_PREMIUM, EX.OPT_DATE)
        args = ["flatten", "--symbol", EX.OPT_CONTRACT, "--orders", self.orders, "--portfolio", self.pf,
                "--plan", os.path.join(self.d, "none.json"), "--now", "2026-10-21 15:15"]
        for bad in ("nan", "inf", "abc"):
            code, out, err = run(args + ["--limit", bad])
            self.assertEqual(code, 1, (bad, out, err))
            self.assertIn("--limit", err, bad)
            self.assertFalse(os.path.exists(self.orders), bad)

    def test_flatten_an_option_needs_a_limit(self):
        ticket.apply_fill(self.pf, {"budget": 200000}, EX.OPT_CONTRACT, "buy", 65, EX.OPT_PREMIUM, EX.OPT_DATE)
        args = ["flatten", "--symbol", EX.OPT_CONTRACT, "--orders", self.orders, "--portfolio", self.pf,
                "--plan", os.path.join(self.d, "none.json"), "--now", "2026-10-21 15:15"]
        code, _, err = run(args)
        self.assertEqual(code, 1)
        self.assertIn("--limit", err)
        code, _, err = run(args + ["--limit", "150"])
        self.assertEqual(code, 0, err)
        with open(self.orders) as fh:
            o = json.load(fh)["orders"][0]
        self.assertEqual((o["exchange"], o["type"], o["limit_price"], o["instrument"]), ("NFO", "limit", "150.00", "opt"))


# ---------------------------------------------------------------- Dhan as a second live broker

import copy  # noqa: E402
from unittest import mock  # noqa: E402

DHAN_LIVE = {"paper": False, "broker": "dhan", "static_ip_registered": True}
SCRIP = os.path.join(FIX, "bharat-broker", "dhan-scrip-master.csv")
LOOKUP = "LOOK_UP_IN_SCRIP_MASTER"
SEARCH_RULE = "do not place the order if the trading symbol differs"
DHAN_ORDER = {"symbol": "RELIANCE", "exchange": "NSE", "product": "MIS", "side": "buy", "qty": "8",
              "type": "market", "time_in_force": "day"}
DHAN_BRACKET = dict(DHAN_ORDER, order_class="bracket", take_profit_limit_price="3050",
                    stop_loss_stop_price="2900")
DHAN_OPT = {"symbol": "NIFTY26OCT25000CE", "exchange": "NFO", "product": "MIS", "side": "buy", "qty": "75",
            "type": "limit", "limit_price": "150", "time_in_force": "day", "order_class": "bracket",
            "stop_loss_stop_price": "120", "stop_loss_limit_price": "118", "take_profit_limit_price": "190"}
DHAN_FUT = {"symbol": "NIFTY26OCTFUT", "exchange": "NFO", "product": "MIS", "side": "buy", "qty": "75",
            "type": "market"}


def dhan_body(**over):
    body = {"transactionType": "BUY", "exchangeSegment": "NSE_EQ", "productType": "INTRADAY",
            "orderType": "MARKET", "validity": "DAY", "securityId": "2885", "tradingSymbol": "RELIANCE",
            "quantity": 8, "price": 0, "triggerPrice": 0, "afterMarketOrder": False}
    body.update(over)
    return body


def gold(name):
    with open(os.path.join(FIX, "bharat-broker", "golden-render-%s.txt" % name)) as fh:
        return fh.read()


def with_flat_by(order, hhmm):
    o = copy.deepcopy(order)
    o["plan"] = dict(o.get("plan") or {}, flat_by=hhmm)
    return o


def risk_pass(order, kind="entry"):
    return {"date": TODAY, "results": [{"fingerprint": ticket.fingerprint(order), "verdict": "PASS",
                                        "kind": kind, "reasons": [], "max_loss": 100.0}]}


class DhanCalls(unittest.TestCase):
    def test_a_market_equity_order_is_the_exact_dhan_body(self):
        self.assertEqual(ticket.dhan_calls(DHAN_ORDER, security_id="2885"),
                         [{"when": "now", "tool": "trading_agent_tool", "input": dhan_body()}])
        i = ticket.dhan_calls(DHAN_ORDER, security_id="2885")[0]["input"]
        self.assertIs(type(i["quantity"]), int)
        self.assertIs(type(i["securityId"]), str)

    def test_limit_stop_and_stop_limit_types_and_prices(self):
        def inp(**over):
            return ticket.dhan_calls(dict(DHAN_ORDER, **over), "2885")[0]["input"]
        i = inp(type="limit", limit_price="2950.50")
        self.assertEqual((i["orderType"], i["price"], i["triggerPrice"]), ("LIMIT", 2950.5, 0))
        i = inp(type="stop", stop_price="2900")
        self.assertEqual((i["orderType"], i["price"], i["triggerPrice"]), ("STOP_LOSS_MARKET", 0, 2900.0))
        i = inp(type="stop_limit", stop_price="2900", limit_price="2950.50")
        self.assertEqual((i["orderType"], i["price"], i["triggerPrice"]), ("STOP_LOSS", 2950.5, 2900.0))
        self.assertEqual(inp(side="sell")["transactionType"], "SELL")

    def test_an_equity_bracket_is_the_entry_then_one_opposite_stop_loss_market(self):
        calls = ticket.dhan_calls(DHAN_BRACKET, "2885")
        self.assertEqual(len(calls), 2)
        self.assertEqual((calls[1]["when"], calls[1]["tool"]), ("after the entry fills", "trading_agent_tool"))
        self.assertEqual(calls[1]["input"], dhan_body(transactionType="SELL", orderType="STOP_LOSS_MARKET",
                                                      triggerPrice=2900.0))
        for c in calls:
            self.assertNotIn(3050.0, list(c["input"].values()))
            self.assertNotIn(3050, list(c["input"].values()))

    def test_an_option_bracket_stop_is_stop_loss_with_price_and_trigger(self):
        calls = ticket.dhan_calls(DHAN_OPT)
        self.assertEqual(len(calls), 2)
        i = calls[1]["input"]
        self.assertEqual((i["orderType"], i["triggerPrice"], i["price"], i["transactionType"]),
                         ("STOP_LOSS", 120.0, 118.0, "SELL"))
        self.assertEqual((i["exchangeSegment"], i["securityId"]), ("NSE_FNO", LOOKUP))

    def test_a_futures_order_goes_to_nse_fno_with_the_placeholder(self):
        calls = ticket.dhan_calls(DHAN_FUT)
        self.assertEqual(len(calls), 1)
        i = calls[0]["input"]
        self.assertEqual((i["exchangeSegment"], i["productType"], i["orderType"], i["securityId"],
                          i["tradingSymbol"], i["quantity"]),
                         ("NSE_FNO", "INTRADAY", "MARKET", LOOKUP, "NIFTY26OCTFUT", 75))

    def test_no_dhan_call_carries_market_protection_and_kite_keeps_it(self):
        for o in (DHAN_ORDER, DHAN_BRACKET, DHAN_OPT, DHAN_FUT, dict(DHAN_ORDER, type="stop", stop_price="2900")):
            for c in ticket.dhan_calls(o):
                self.assertNotIn("market_protection", c["input"])
        self.assertEqual(ticket.kite_calls(rel())[0]["input"]["market_protection"], -1)
        self.assertEqual(ticket.kite_calls(rel())[1]["input"]["market_protection"], -1)


class DhanSecurityId(unittest.TestCase):
    def csv(self):
        with open(SCRIP) as fh:
            return fh.read()

    def test_an_nse_equity_id_is_found_offline(self):
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("network")), \
                mock.patch.object(india, "nse_get", side_effect=AssertionError("network"), create=True):
            got = ticket.dhan_security_id(self.csv(), "RELIANCE", "NSE")
        self.assertEqual(got, "2885")
        self.assertIsInstance(got, str)
        self.assertEqual(ticket.dhan_security_id(self.csv(), "TCS", "NSE"), "11536")
        with open(os.path.join(ROOT, "bharat-broker", "ticket.py")) as fh:
            src = fh.read()
        import re
        self.assertIsNone(re.search(r"^\s*(import|from)\s+(urllib|http|socket)", src, re.M))

    def test_no_match_empty_and_fno_give_none(self):
        header = self.csv().splitlines()[0]
        for args in ((self.csv(), "RELIANC", "NSE"), (self.csv(), "INFY", "NSE"), ("", "RELIANCE", "NSE"),
                     (header + "\n", "RELIANCE", "NSE"), (self.csv(), "NIFTY26OCTFUT", "NFO"),
                     (self.csv(), "NIFTY", "NFO")):
            self.assertIsNone(ticket.dhan_security_id(*args), args)
        # and the lookups that do work prove the function exists and answers
        self.assertEqual(ticket.dhan_security_id(self.csv(), "RELIANCE", "NSE"), "2885")


class DhanLiveProblem(unittest.TestCase):
    def test_an_unknown_broker_gets_the_new_wording(self):
        self.assertEqual(ticket.live_problem({"paper": False, "broker": "upstox", "static_ip_registered": True}),
                         'this pack sends live orders to Zerodha ("broker": "zerodha") or Dhan '
                         '("broker": "dhan") only')
        self.assertIsNone(ticket.live_problem({"paper": True, "broker": "upstox"}))

    def test_dhan_needs_the_ip_flag_exactly_true_and_points_at_dhan(self):
        base = {"paper": False, "broker": "dhan"}
        for cfg in (base, dict(base, static_ip_registered="true"), dict(base, static_ip_registered=1),
                    dict(base, static_ip_registered=False)):
            msg = ticket.live_problem(cfg)
            self.assertIn("static_ip_registered", msg, cfg)
            self.assertIn("Dhan's web profile or POST /v2/ip/setIP", msg, cfg)
            self.assertNotIn("Kite", msg, cfg)
        self.assertIsNone(ticket.live_problem(dict(base, static_ip_registered=True)))
        self.assertIsNone(ticket.live_problem({"paper": False, "broker": "DHAN", "static_ip_registered": True}))
        self.assertEqual(ticket.live_problem({"paper": False, "broker": "zerodha"}),
                         'live API orders must come from a static IP registered in Kite (SEBI rule since 1 Apr '
                         '2026). Register it in Kite, then set "static_ip_registered": true in '
                         'trader/config.json, or stay on paper')


class DhanRender(unittest.TestCase):
    def test_live_dhan_names_dhan_its_tool_and_its_costs(self):
        o = with_flat_by(rel(), "15:05")
        text, ready = ticket.render(o, 1, 1, DHAN_LIVE, risk_pass(o), {}, TODAY)
        self.assertTrue(ready, text)
        self.assertTrue(text.startswith("ORDER 1 of 1, LIVE DHAN ACCOUNT, REAL MONEY"), text)
        self.assertIn("Now call the Dhan MCP trading_agent_tool with exactly:", text)
        self.assertIn('"orderType": "STOP_LOSS_MARKET"', text)
        # the fixture was sized under Zerodha (78.88 / 79.94): under Dhan the costs are re-figured too,
        # so the costs line and the max loss (73 x 12.45 + 79.09 = 987.94) agree
        self.assertIn("costs (Dhan, round trip): Rs 79.09 at the stop, Rs 80.15 at the target", text)
        self.assertIn("FILLED quantity", text)
        self.assertIn("flatten", text)
        for bad in ("LIVE ZERODHA", "Kite MCP", "market_protection"):
            self.assertNotIn(bad, text)
        self.assertIn("  READY: bharat-risk PASS", text)

    def test_paper_dhan_charges_dhans_rates_and_zerodha_paper_is_byte_identical(self):
        o = rel()
        r = risk_pass(o)
        for name, cfg in (("paper", {"paper": True}), ("paper-zerodha", {"paper": True, "broker": "zerodha"}),
                          ("live-zerodha", {"paper": False, "broker": "zerodha", "static_ip_registered": True})):
            self.assertEqual(ticket.render(o, 1, 1, cfg, r, {}, TODAY)[0], gold(name), name)
        text, ready = ticket.render(o, 1, 1, {"paper": True, "broker": "dhan"}, r, {}, TODAY)
        self.assertTrue(text.startswith("ORDER 1 of 1, PAPER ledger (no broker)"))
        self.assertIn("with Dhan's charges.", text)
        self.assertIn("costs (Dhan, round trip): ", text)
        self.assertNotIn("Zerodha's charges", text)
        self.assertNotIn("transactionType", text)
        self.assertNotIn("Now call", text)

    def not_ready_line(self, hhmm, cfg=DHAN_LIVE, order=None, **kw):
        o = with_flat_by(order or rel(), hhmm)
        text, ready = ticket.render(o, 1, 1, cfg, risk_pass(o), {}, TODAY)
        return text, ready

    def test_a_flat_by_at_or_after_dhans_equity_square_off_is_not_ready(self):
        text, ready = self.not_ready_line("15:15")
        self.assertIn("  NOT READY: flat_by 15:15 is not before Dhan's 15:10 equity auto square-off",
                      text.splitlines())
        self.assertFalse(ready)
        text, ready = self.not_ready_line("15:10")
        self.assertIn("  NOT READY: flat_by 15:10 is not before Dhan's 15:10 equity auto square-off",
                      text.splitlines())
        text, ready = self.not_ready_line("15:05")
        self.assertIn("  READY: bharat-risk PASS, waiting for your yes", text.splitlines())
        self.assertTrue(ready)
        text, ready = self.not_ready_line("15:15", cfg={"paper": False, "broker": "zerodha",
                                                        "static_ip_registered": True})
        self.assertTrue(ready)
        self.assertIn("READY:", text)

    def test_render_reads_the_order_flat_by_then_the_config_then_15_15(self):
        o = rel()
        o["plan"] = {k: v for k, v in o["plan"].items() if k != "flat_by"}
        for cfg, expect in ((dict(DHAN_LIVE, flat_by="15:05"), True), (dict(DHAN_LIVE), False),
                            (dict(DHAN_LIVE, flat_by="15:20"), False)):
            self.assertEqual(ticket.render(o, 1, 1, cfg, risk_pass(o), {}, TODAY)[1], expect, cfg)
        o2 = with_flat_by(rel(), "15:05")      # the order's own value wins over a later config value
        self.assertTrue(ticket.render(o2, 1, 1, dict(DHAN_LIVE, flat_by="15:15"), risk_pass(o2), {}, TODAY)[1])

    def test_fno_uses_the_f_and_o_word_and_1525(self):
        fut = with_flat_by(FUT, "15:25")
        text, ready = ticket.render(fut, 1, 1, DHAN_LIVE, risk_pass(fut), {}, TODAY)
        self.assertFalse(ready)
        self.assertIn("  NOT READY: flat_by 15:25 is not before Dhan's 15:25 F&O auto square-off",
                      text.splitlines())
        fut = with_flat_by(FUT, "15:15")
        self.assertTrue(ticket.render(fut, 1, 1, DHAN_LIVE, risk_pass(fut), {}, TODAY)[1])

    def test_ticket_json_carries_the_broker_its_calls_and_its_tool(self):
        o = with_flat_by(rel(), "15:05")
        r = risk_pass(o)
        j = ticket.ticket_json(o, 1, DHAN_LIVE, r, {}, TODAY)
        self.assertEqual((j["broker"], j["tool"], j["calls"]), ("dhan", "trading_agent_tool", ticket.dhan_calls(o)))
        j = ticket.ticket_json(o, 1, {"paper": True, "broker": "dhan"}, r, {}, TODAY)
        self.assertEqual((j["broker"], j["tool"], j["calls"]), ("paper ledger", None, []))
        j = ticket.ticket_json(o, 1, {"paper": False, "broker": "zerodha", "static_ip_registered": True}, r, {},
                               TODAY)
        self.assertEqual((j["broker"], j["tool"], j["calls"]), ("zerodha", "place_order", ticket.kite_calls(o)))


class DhanFlow(unittest.TestCase):
    def setUp(self):
        Flow.setUp(self)
        with open(self.orders) as fh:
            doc = json.load(fh)
        doc["orders"][0]["plan"]["flat_by"] = "15:05"      # before Dhan's 15:10, so risk can PASS it
        with open(self.orders, "w") as fh:
            json.dump(doc, fh)
        self.settings = os.path.join(self.d, ".claude", "settings.json")
        os.makedirs(os.path.dirname(self.settings))
        with open(self.settings, "w") as fh:
            json.dump({"permissions": {"deny": ["mcp__dhan__trading_agent_tool"]}}, fh)

    def tearDown(self):
        Flow.tearDown(self)

    state_doc = Flow.state_doc
    set_cfg = Flow.set_cfg
    run_risk = Flow.run_risk
    args = Flow.args

    def pin(self):
        self.now = NOW
        old_t, old_c = ticket.parse_now, check.parse_now
        ticket.parse_now = lambda text: old_t(text or self.now)
        check.parse_now = lambda text: old_c(text or self.now)
        self.addCleanup(setattr, ticket, "parse_now", old_t)
        self.addCleanup(setattr, check, "parse_now", old_c)

    def live(self, broker="dhan", **cfg):
        self.set_cfg(paper=False, broker=broker, static_ip_registered=True, flat_by="15:05"
                     if broker == "dhan" else "15:15", **cfg)
        self.pin()
        self.risk_at(NOW)

    def risk_at(self, clock):
        self.now = clock
        with redirect_stdout(io.StringIO()):
            check.main(["--orders", self.orders, "--config", self.cfg, "--portfolio", self.pf,
                        "--prices", self.none, "--state", self.state, "--entry", self.none,
                        "--out", self.risk])

    def lrun(self, *extra, scrip=None):
        argv = list(extra) + ["--orders", self.orders, "--config", self.cfg, "--risk", self.risk,
                              "--state", self.state]
        if scrip:
            argv += ["--scrip-master", scrip]
        try:
            return run(argv)
        except SystemExit as e:             # argparse refused an option the tool does not have yet
            return e.code, "", "argparse exit"

    def no_network(self):
        for target in ("urllib.request.urlopen",):
            p = mock.patch(target, side_effect=AssertionError("network call"))
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(india, "nse_get", side_effect=AssertionError("network call"), create=True)
        p.start()
        self.addCleanup(p.stop)

    def test_show_fills_the_id_from_the_scrip_master_or_says_how_to_look_it_up(self):
        self.live()
        code, text, err = self.lrun("show", "--index", "1", scrip=SCRIP)
        self.assertEqual(code, 0, err + text)
        self.assertIn('"securityId": "2885"', text)
        self.assertNotIn(LOOKUP, text)
        code, text, err = self.lrun("show", "--index", "1", scrip=os.path.join(self.d, "missing.csv"))
        self.assertEqual(code, 0, err + text)
        self.assertIn('"securityId": "%s"' % LOOKUP, text)
        self.assertIn("search_agent_tool", text)
        self.assertIn("RELIANCE", text)
        self.assertIn(SEARCH_RULE, text)

    def test_the_default_scrip_master_path_is_trader_state_dhan_scrip_master(self):
        self.live()
        work = os.path.join(self.d, "cwd")
        os.makedirs(os.path.join(work, "trader", "state"))
        shutil.copy(SCRIP, os.path.join(work, "trader", "state", "dhan-scrip-master.csv"))
        old = os.getcwd()
        os.chdir(work)
        self.addCleanup(os.chdir, old)
        code, text, err = self.lrun("show", "--index", "1")
        self.assertEqual(code, 0, err + text)
        self.assertIn('"securityId": "2885"', text)

    def test_approve_records_dhan_and_prints_the_dhan_calls(self):
        self.live()
        self.no_network()
        code, text, err = self.lrun("approve", "--index", "1", "--reply", "yes", scrip=SCRIP)
        self.assertEqual(code, 0, err)
        rec = self.state_doc()["orders"][-1]
        self.assertEqual((rec["broker"], rec["paper"]), ("dhan", False))
        self.assertIn("Now call the Dhan MCP trading_agent_tool with exactly:", text)
        for c in ticket.dhan_calls(rel(), "2885"):
            self.assertIn(json.dumps(c["input"], indent=2), text)
        self.assertIn("FILLED quantity", text)
        self.assertIn("flatten it now", text)
        self.assertNotIn("Kite", text)
        # the same yes on the other accounts records their own broker
        os.remove(self.state)
        self.set_cfg(paper=False, broker="zerodha", static_ip_registered=True, flat_by="15:15")
        self.risk_at(NOW)
        self.assertEqual(self.lrun("approve", "--index", "1", "--reply", "yes")[0], 0)
        self.assertEqual(self.state_doc()["orders"][-1]["broker"], "zerodha")
        os.remove(self.state)
        self.set_cfg(paper=True, broker="dhan")
        self.risk_at(NOW)
        self.assertEqual(run(["approve", "--index", "1", "--reply", "yes", "--orders", self.orders, "--config",
                              self.cfg, "--risk", self.risk, "--state", self.state, "--now", NOW])[0], 0)
        rec = self.state_doc()["orders"][-1]
        self.assertEqual((rec["broker"], rec["paper"]), ("paper ledger", True))

    def test_live_dhan_without_the_ip_flag_records_nothing(self):
        self.live()
        self.set_cfg(static_ip_registered=False)
        code, _, err = self.lrun("approve", "--index", "1", "--reply", "yes")
        self.assertEqual(code, 1)
        self.assertIn("cannot go live:", err)
        self.assertIn("Dhan's web profile", err)
        self.assertFalse(os.path.exists(self.state))

    def test_paper_fills_charge_the_configured_brokers_rates(self):
        fut_cfg = os.path.join(self.d, "fcfg.json")
        for broker, rates in (("dhan", india.DHAN_RATES), ("zerodha", india.RATES)):
            with open(fut_cfg, "w") as fh:
                json.dump({"paper": True, "broker": broker, "budget": 200000}, fh)
            if os.path.exists(self.pf):
                os.remove(self.pf)
            with open(self.pf, "w") as fh:
                json.dump({"cash": 200000.0, "positions": []}, fh)
            code, text, err = run(["fill", "--symbol", "NIFTY26OCTFUT", "--side", "buy", "--qty", "75",
                                   "--price", "100", "--date", TODAY, "--portfolio", self.pf, "--config", fut_cfg,
                                   "--state", self.state])
            self.assertEqual(code, 0, err)
            charges = india.leg_costs("fut", "buy", 75, 100.0, rates=rates)["total"]
            with open(self.pf) as fh:
                cash = json.load(fh)["cash"]
            self.assertAlmostEqual(200000.0 - cash, charges, places=2, msg=broker)
            self.assertIn("charges %s" % ticket._money(charges), text)

    def flatten_argv(self, orders, *extra):
        return ["flatten", "--symbol", "RELIANCE", "--qty", "8", "--orders", orders, "--portfolio", self.pf,
                "--plan", self.none, "--config", self.cfg] + list(extra)

    def test_flatten_for_dhan_names_dhans_tools_and_keeps_the_order(self):
        self.pin()
        outs = {}
        for broker in ("zerodha", "dhan"):
            self.set_cfg(paper=False, broker=broker, static_ip_registered=True)
            path = os.path.join(self.d, broker + "-orders.json")
            code, text, err = run(self.flatten_argv(path))
            self.assertEqual(code, 0, err)
            with open(path) as fh:
                outs[broker] = (text, json.load(fh))
        ztext, zdoc = outs["zerodha"]
        dtext, ddoc = outs["dhan"]
        self.assertIn("get_orders, then cancel_order", ztext)
        self.assertIn("before the broker's 15:20 square-off", zdoc["orders"][0]["why"])
        self.assertIn("portfolio_agent_tool", dtext)
        self.assertIn("trading_agent_tool", dtext)
        self.assertNotIn("get_orders, then cancel_order", dtext)
        self.assertNotIn("get_positions", dtext)
        self.assertIn("before Dhan's 15:10 auto square-off", ddoc["orders"][0]["why"])
        zo, do = dict(zdoc["orders"][0]), dict(ddoc["orders"][0])
        zo.pop("why"), do.pop("why")
        self.assertEqual(zo, do)
        zdoc["orders"], ddoc["orders"] = [], []
        zdoc.pop("created_at"), ddoc.pop("created_at")
        zdoc.pop("source"), ddoc.pop("source")
        self.assertEqual(zdoc, ddoc)

    def test_flatten_a_dhan_future_and_option(self):
        self.pin()
        self.set_cfg(paper=False, broker="dhan", static_ip_registered=True)
        path = os.path.join(self.d, "f.json")
        code, _, err = run(["flatten", "--symbol", EX.FUT_CONTRACT, "--qty", "65", "--orders", path,
                            "--portfolio", self.pf, "--plan", self.none, "--config", self.cfg])
        self.assertEqual(code, 0, err)
        with open(path) as fh:
            self.assertIn("before Dhan's 15:25 auto square-off", json.load(fh)["orders"][0]["why"])
        code, _, err = run(["flatten", "--symbol", EX.OPT_CONTRACT, "--qty", "65", "--orders", path,
                            "--portfolio", self.pf, "--plan", self.none, "--config", self.cfg])
        self.assertEqual(code, 1)
        self.assertIn("read the bid on Dhan", err)
        self.set_cfg(paper=False, broker="zerodha", static_ip_registered=True)
        code, _, err = run(["flatten", "--symbol", EX.OPT_CONTRACT, "--qty", "65", "--orders", path,
                            "--portfolio", self.pf, "--plan", self.none, "--config", self.cfg])
        self.assertIn("read the bid on Kite", err)

    def test_a_paper_dhan_config_never_renders_a_tool_call(self):
        self.set_cfg(paper=True, broker="dhan", static_ip_registered=True)
        self.assertEqual(self.run_risk(), 0)
        banned = ("trading_agent_tool", "transactionType", "securityId", LOOKUP, "Now call")
        runs = (("show",), ("show", "--json"), ("approve", "--index", "1", "--reply", "yes"))
        texts = []
        for argv in runs:
            code, out, err = run(self.args(*argv))
            self.assertIn(code, (0, 1), err)
            texts.append(out)
            for b in banned:
                self.assertNotIn(b, out, (argv, b))
        self.assertIn("with Dhan's charges.", texts[0])
        j = json.loads(texts[1])[0]  # show --json with no --index lists every ticket, as today
        self.assertEqual((j["calls"], j["tool"], j["broker"]), ([], None, "paper ledger"))
        self.assertIn("Paper: no broker call.", texts[2])
        rec = self.state_doc()["orders"][-1]
        self.assertEqual((rec["paper"], rec["broker"]), (True, "paper ledger"))
        code, out, err = run(["flatten", "--symbol", "RELIANCE", "--qty", "8", "--orders", self.orders,
                              "--portfolio", self.pf, "--plan", self.none, "--config", self.cfg, "--now", NOW])
        self.assertEqual(code, 0, err)
        for b in banned:
            self.assertNotIn(b, out, ("flatten", b))
        self.assertNotIn("portfolio_agent_tool", out)

    def test_decline_prints_and_records_the_dhan_max_loss(self):
        # 73 x 12.45 + Dhan's 79.09 costs = 987.94 (the fixture plan's 987.73 is Zerodha's figure)
        self.live()
        code, out, err = self.lrun("decline", "--index", "1", "--reply", "no")
        self.assertEqual(code, 0, err)
        self.assertIn("max loss about Rs 987.94", out)
        self.assertNotIn("987.73", out)
        self.assertIn("max loss about Rs 987.94", self.state_doc()["orders"][-1]["plain"])

    def test_a_broker_with_spaces_and_mixed_case_is_dhan(self):
        cfg = {"paper": False, "broker": " Dhan ", "static_ip_registered": True}
        self.assertIsNone(ticket.live_problem(cfg))
        o = with_flat_by(rel(), "15:05")
        text, ready = ticket.render(o, 1, 1, cfg, risk_pass(o), {}, TODAY)
        self.assertTrue(text.startswith("ORDER 1 of 1, LIVE DHAN ACCOUNT, REAL MONEY"), text)

    def test_a_live_dhan_yes_changes_no_permission_and_keeps_every_gate(self):
        self.live()
        self.no_network()
        with open(self.settings, "rb") as fh:
            before = fh.read()
        code, text, err = self.lrun("approve", "--index", "1", "--reply", "yes", scrip=SCRIP)
        self.assertEqual(code, 0, err)
        self.assertIn("Allow once", text)
        self.assertIn("Deny", text)
        self.assertIn("Dhan MCP trading_agent_tool", text)
        for word in ("remove the deny", "delete the deny", "edit settings", "settings.json"):
            self.assertNotIn(word, text)
        with open(self.settings, "rb") as fh:
            self.assertEqual(fh.read(), before)
        with open(os.path.join(ROOT, "bharat-broker", "ticket.py")) as fh:
            src = fh.read()
        self.assertNotIn("settings.json", src)
        self.assertNotIn("permissions", src)
        for reply in ("ok", "yes TCS", "yes?"):
            if os.path.exists(self.state):
                os.remove(self.state)
            code, text, _ = self.lrun("approve", "--index", "1", "--reply", reply)
            self.assertEqual(code, 1, reply)
            self.assertIn("Not recorded:", text)
            self.assertFalse(os.path.exists(self.state), reply)

    def test_stale_and_out_of_window_dhan_yes_keep_todays_messages(self):
        self.live()
        self.now = "2026-10-19 10:20"
        code, _, err = self.lrun("approve", "--index", "1", "--reply", "yes")
        self.assertEqual(code, 1)
        self.assertIn("the risk check is 29 minutes old", err)
        self.assertFalse(os.path.exists(self.state))
        self.risk_at("2026-10-19 14:44")
        self.now = "2026-10-19 14:50"
        code, _, err = self.lrun("approve", "--index", "1", "--reply", "yes")
        self.assertEqual(code, 1)
        self.assertIn("no new entries after 14:45 IST", err)
        self.assertFalse(os.path.exists(self.state))
        self.assertIn("Dhan", self.lrun("show", "--index", "1")[1])     # still a Dhan ticket, not Kite

    def approve_text(self, scrip, order=None):
        if order is not None:
            with open(self.orders) as fh:
                doc = json.load(fh)
            doc["orders"] = [order]
            with open(self.orders, "w") as fh:
                json.dump(doc, fh)
        self.risk_at(NOW)
        return self.lrun("approve", "--index", "1", "--reply", "yes", scrip=scrip)

    def check_lookup_step(self, text):
        self.assertEqual(text.count('"securityId": "%s"' % LOOKUP), 2, text)
        self.assertIn("search_agent_tool", text)
        self.assertIn(SEARCH_RULE, text)
        self.assertLess(text.index("search_agent_tool"),
                        text.index("Now call the Dhan MCP trading_agent_tool with exactly:"))

    def test_the_placeholder_never_reaches_a_live_instruction_without_the_look_up_step(self):
        self.live()
        tcs_only = os.path.join(self.d, "tcs.csv")
        with open(SCRIP) as fh:
            lines = fh.read().splitlines()
        with open(tcs_only, "w") as fh:
            fh.write("\n".join([lines[0]] + [l for l in lines if ",TCS," in l]) + "\n")
        for scrip in (os.path.join(self.d, "missing.csv"), tcs_only):
            os.path.exists(self.state) and os.remove(self.state)
            code, text, err = self.approve_text(scrip)
            self.assertEqual(code, 0, err)
            self.check_lookup_step(text)
            self.assertNotIn('"securityId": "2885"', text)
            self.assertNotIn('"securityId": "11536"', text)

    def test_a_futures_look_up_also_says_to_verify_expiry_strike_and_right(self):
        self.live()
        fut = {"symbol": "NIFTY26OCTFUT", "exchange": "NFO", "product": "MIS", "side": "buy", "qty": "75",
               "type": "limit", "limit_price": "23000.00", "time_in_force": "day", "instrument": "fut",
               "underlying": "NIFTY", "lots": 1, "lot": 75, "expiry": "2026-10-27",
               "order_class": "bracket", "take_profit_limit_price": "23200.00",
               "stop_loss_stop_price": "22900.00", "plan": {"flat_by": "15:20"}}
        self.set_cfg(allow_fno=True, margin_per_lot_inr={"NIFTY": 150000}, budget=400000, max_order_inr=400000,
                     max_position_pct=100, max_loss_per_trade_inr=20000, max_daily_loss_inr=60000)
        code, text, err = self.approve_text(SCRIP, order=fut)
        self.assertEqual(code, 0, err + text)
        self.check_lookup_step(text)
        for word in ("expiry", "strike", "right"):
            self.assertIn(word, text)
        self.assertNotIn('"securityId": "13"', text)
