"""The dashboard reads the trader/ folder and shows it in a browser. It is a reader: it never
writes a state file, never leaves the loopback address and never calls anything outside localhost.
Every test here is offline (a loopback HTTP server in a thread is the only socket)."""
import ast
import collections.abc
import copy
import hashlib
import importlib.util
import json
import os
import re
import shutil
import sysconfig
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

from _load import ROOT, load

dashboard = load("tools", "dashboard")

HTML_PATH = os.path.join(ROOT, "tools", "dashboard.html")
PY_PATH = os.path.join(ROOT, "tools", "dashboard.py")

# the README's worked example: RELIANCE, Monday 19 Oct 2026
WATCHLIST = {"created_by": "bharat-scanner", "created_at": "2026-12-05T16:23:23Z", "mode": "daily",
             "as_of": "2026-12-04 close", "universe": 2429, "scanned": 913, "failed": 0, "source": "yahoo",
             "filters": {"min_price": 50.0, "min_turnover_crore": 5.0},
             "note": "A scan is a list of charts that match a rule, not a list of stocks to buy.",
             "hits": [{"symbol": "PARAS", "setups": ["breakout_20d"], "price": 1533.5,
                       "close_date": "2026-12-04", "rsi": 74.8, "volume": 21806645},
                      {"symbol": "APLAPOLLO", "setups": ["oversold", "oversold_bounce"], "price": 1587.7,
                       "close_date": "2026-12-04", "rsi": 29.1, "volume": 1000000}] + [
                 {"symbol": "S%03d" % i, "setups": ["bull_flag"], "price": 100.0, "close_date": "2026-12-04",
                  "rsi": 55.0, "volume": 10} for i in range(197)]}

ENTRY = {"created_by": "bharat-entry", "symbol": "RELIANCE", "setup": "orb", "side": "buy",
         "date": "2026-10-19", "status": "triggered", "time": "9:50 AM", "bar_start": "09:45", "bar_index": 6,
         "price": 1227.8, "level": 1223.4, "interval": "5m",
         "opening_range": {"high": 1223.4, "low": 1207.3, "minutes": 15}, "source": "yahoo",
         "checked_at": "2026-10-19T04:21:00Z", "reason": "the 9:45 bar closed above the range high",
         "prev_close": 1210.0, "band": None, "near_band": None, "instrument": "eq", "future": None,
         "index_side": "up", "option": None}

PLAN = {"created_by": "bharat-exit", "symbol": "RELIANCE", "side": "buy", "date": "2026-10-19",
        "setup": "orb", "entry": 1227.8, "entry_time": "9:50 AM", "entry_bar": 6, "interval": "5m",
        "opening_range": {"high": 1223.4, "low": 1207.3, "minutes": 15},
        "stop": 1215.35, "stop_rule": "or-mid", "stop_label": "opening-range midpoint",
        "target": 1252.7, "target_r": 2.0, "target_label": "2R (two times the risk)",
        "risk_per_share": 12.45, "reward_risk": 2.0, "flat_by": "15:15",
        "stop_detail": "midpoint of 1207.30 and 1223.40", "created_at": "2026-10-19T04:22:00Z",
        "note": "A plan, not advice."}

TIMEMACHINE = {"created_by": "bharat-timemachine", "plan": PLAN,
               "mc": {"replays": 10000, "p_target": 0.3812, "p_stop": 0.4471, "p_neither": 0.1717,
                      "p_green": 0.49, "avg_R": 0.112, "median_close": 1229.1},
               "history": {"sessions": 60, "fired": 14},
               "verdict": "Close to a coin flip: the stop is hit a little more often than the target.",
               "verdict_notes": ["R leaves out costs."], "warnings": []}

ORDERS = {"created_by": "bharat-budget", "created_at": "2026-10-19T04:23:00Z", "status": "proposed",
          "paper": True, "note": "Proposals only.", "source": "plan",
          "orders": [{"symbol": "RELIANCE", "side": "buy", "setup": "orb", "date": "2026-10-19",
                      "entry_time": "9:50 AM", "entry_plan": 1227.8, "entry": 1227.8, "entry_from": "plan",
                      "stop": 1215.35, "target": 1252.7, "risk_per_share": 12.45, "reward_risk": 2.0,
                      "stop_label": "opening-range midpoint", "target_label": "2R (two times the risk)",
                      "budget": 200000, "cash_buffer_pct": 10, "cash_buffer": 20000, "cash_available": 180000,
                      "mis_leverage": 1, "max_loss_per_trade_inr": 1000, "limits": {}, "qty": 76,
                      "bound_by": "max loss per trade", "value": 93312.8, "costs_at_stop": 41.2,
                      "costs_at_target": 44.1, "max_loss": 987.4, "gain_at_target": 1848.3,
                      "flat_by": "15:15", "order_type": "market", "refusal": None}]}

RISK = {"date": "2026-10-19", "now_ist": "2026-10-19 09:55", "paper": True,
        "results": [{"index": 0, "symbol": "RELIANCE", "side": "buy", "kind": "bracket", "amount": "76 shares",
                     "value_inr": 93312.8, "entry_ref": 1227.8, "entry_ref_from": "plan", "stop": 1215.35,
                     "target": 1252.7, "risk_per_share": 12.45, "max_loss": 987.4, "reward_risk": 2.0,
                     "fingerprint": "abc", "verdict": "BLOCK", "reasons": ["the stop plus costs is over the max loss"],
                     "warnings": [], "info": []}],
        "pass": 0, "block": 1, "warnings": [], "cash_after": 180000.0, "checked_at": "2026-10-19T04:25:00Z",
        "orders_file": "trader/orders.json"}

BROKER = {"orders": [{"status": "placed", "symbol": "RELIANCE", "qty": 76, "max_loss": 987.4, "date": "2026-10-19"},
                     {"status": "denied", "symbol": "TCS", "qty": 10, "date": "2026-10-19"}]}

PORTFOLIO = {"cash": 150000.0, "positions": [{"ticker": "RELIANCE", "shares": 76.0,
                                               "lots": [{"id": "RELIANCE-1", "date": "2026-10-19",
                                                         "shares": 76.0, "cost": 93312.8}]}],
             "charges": {"2026-10-19": 41.2}}

PRICES = {"as_of": "2026-10-19T04:51:00Z", "source": "yahoo", "note": "Delayed quotes.",
          "prices": {"RELIANCE": 1230.1},
          "detail": {"RELIANCE": {"prev_close": 1210.0, "time": "10:21 IST", "source": "yahoo",
                                  "fetched": "2026-10-19T04:51:00Z"}}}

ALERTS = {"rules": [{"id": "reliance-plan-stop", "symbol": "RELIANCE", "type": "stop", "price": 1215.35},
                    {"id": "reliance-flat-by", "symbol": "RELIANCE", "type": "time", "at": "15:15"}]}

CONFIG_PATH = os.path.join(ROOT, "bharat-budget", "config.example.json")
with open(CONFIG_PATH, encoding="utf-8") as fh:
    CONFIG = json.load(fh)

FILES = {"watchlist.json": WATCHLIST, "entry.json": ENTRY, "plan.json": PLAN, "timemachine.json": TIMEMACHINE,
         "orders.json": ORDERS, "portfolio.json": PORTFOLIO, "prices.json": PRICES, "alerts.json": ALERTS,
         "config.json": CONFIG, os.path.join("state", "risk.json"): RISK,
         os.path.join("state", "broker.json"): BROKER}

KEYS = ["config", "watchlist", "entry", "plan", "timemachine", "orders", "risk", "broker", "portfolio",
        "prices", "alerts"]


def write(d, name, obj):
    path = os.path.join(d, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        if isinstance(obj, str):
            fh.write(obj)
        else:
            json.dump(obj, fh)


def digest(d):
    out = {}
    for base, dirs, files in os.walk(d):
        for f in files:
            p = os.path.join(base, f)
            with open(p, "rb") as fh:
                out[os.path.relpath(p, d)] = hashlib.sha256(fh.read()).hexdigest()
    return out


class Snapshot(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d)

    def test_every_pipeline_file_is_listed_and_a_missing_one_names_its_writer(self):  # AC-1
        write(self.d, "watchlist.json", WATCHLIST)
        snap = dashboard.snapshot(self.d)
        self.assertEqual(sorted(snap["files"]), sorted(KEYS))
        w = snap["files"]["watchlist"]
        self.assertTrue(w["exists"])
        self.assertEqual(w["doc"]["scanned"], 913)
        p = snap["files"]["plan"]
        self.assertFalse(p["exists"])
        self.assertIsNone(p["doc"])
        self.assertTrue(p["summary"].startswith("not written yet"), p["summary"])
        self.assertIn("bharat-exit", p["summary"])
        self.assertEqual(snap["files"]["risk"]["path"], os.path.join("state", "risk.json"))
        self.assertEqual(snap["files"]["broker"]["path"], os.path.join("state", "broker.json"))
        for k in KEYS:
            self.assertTrue(snap["files"][k]["summary"], k)

    def test_broken_json_and_a_wrong_shape_are_reported_not_raised(self):  # AC-2
        write(self.d, "plan.json", "{not json")
        write(self.d, "orders.json", [1, 2])
        write(self.d, "watchlist.json", "null")
        snap = dashboard.snapshot(self.d)
        p = snap["files"]["plan"]
        self.assertTrue(p["error"])
        self.assertTrue(p["summary"].startswith("unreadable"), p["summary"])
        self.assertTrue(snap["files"]["orders"]["summary"].startswith("unexpected shape"))
        self.assertTrue(snap["files"]["watchlist"]["summary"].startswith("unexpected shape"))
        write(self.d, "timemachine.json", '{"verdict": "x", "mc": {"p_target": NaN, "avg_R": Infinity, "replays": 10}}')
        snap = dashboard.snapshot(self.d)
        body = json.dumps(snap)   # what the server sends: must be strict JSON the browser can parse
        self.assertNotIn("NaN", body)
        self.assertNotIn("Infinity", body)
        self.assertIn("?", snap["files"]["timemachine"]["summary"])

    def test_a_dated_file_from_another_day_is_stale(self):  # AC-4
        for name, obj in FILES.items():
            write(self.d, name, obj)
        snap = dashboard.snapshot(self.d, today="2026-12-07")
        f = snap["files"]
        self.assertTrue(f["entry"]["stale"])
        self.assertTrue(f["entry"]["summary"].startswith("From 2026-10-19, not today."), f["entry"]["summary"])
        self.assertTrue(f["plan"]["stale"])
        self.assertTrue(f["orders"]["stale"])
        self.assertTrue(f["risk"]["stale"])
        self.assertTrue(f["watchlist"]["stale"])
        for k in ("config", "prices", "portfolio", "alerts", "broker"):
            self.assertFalse(f[k]["stale"], k)
        fresh = dashboard.snapshot(self.d, today="2026-10-19")
        self.assertFalse(fresh["files"]["entry"]["stale"])
        self.assertFalse(fresh["files"]["entry"]["summary"].startswith("From"))
        write(self.d, "entry.json", {"symbol": "X", "status": "waiting"})  # no date at all
        self.assertFalse(dashboard.snapshot(self.d, today="2026-12-07")["files"]["entry"]["stale"])


class Summaries(unittest.TestCase):  # AC-3
    T = "2026-10-19"

    def test_watchlist_counts_and_setup_names(self):
        s = dashboard.summarize("watchlist", WATCHLIST, self.T)
        self.assertIn("199", s)
        self.assertIn("913", s)
        self.assertIn("20-day closing-high breakout", s)
        self.assertNotIn("breakout_20d", s)
        self.assertIn("2026-12-04", s)
        orb = dict(WATCHLIST, mode="orb", as_of="2026-10-19 10:15 IST",
                   hits=[{"symbol": "RELIANCE", "setups": ["orb"], "price": 1227.8, "at": "9:50 AM",
                          "bar_start": "09:45", "bar_index": 6, "or_high": 1223.4, "or_low": 1207.3,
                          "pct_over": 0.36, "band": None, "fno_ban": False}])
        s = dashboard.summarize("watchlist", orb, self.T)
        self.assertIn("opening range", s)
        self.assertIn("1", s)

    def test_plan_entry_orders_and_timemachine_lines(self):
        s = dashboard.summarize("plan", PLAN, self.T)
        for want in ("RELIANCE", "Rs 1,227.80", "Rs 1,215.35", "Rs 1,252.70", "12.45", "15:15",
                     "opening-range midpoint"):
            self.assertIn(want, s)
        self.assertNotIn("or-mid", s)
        s = dashboard.summarize("entry", ENTRY, self.T)
        for want in ("RELIANCE", "TRIGGERED", "9:50 AM", "Rs 1,227.80", "1,207.30", "1,223.40"):
            self.assertIn(want, s)
        waiting = dict(ENTRY, status="waiting", time=None, price=None, reason="0.4 % under the range high")
        s = dashboard.summarize("entry", waiting, self.T)
        self.assertIn("WAITING", s)
        self.assertIn("0.4 % under", s)
        self.assertIn("Opening range Rs 1,207.30 to Rs 1,223.40", s)
        self.assertNotIn(" ,", s)
        self.assertNotIn("Openingrange", s)
        s = dashboard.summarize("risk", dict(RISK, results=[dict(RISK["results"][0], reasons="one reason")]), self.T)
        self.assertIn("one reason", s)
        self.assertNotIn("o; n; e", s)
        s = dashboard.summarize("orders", ORDERS, self.T)
        for want in ("Paper", "76", "RELIANCE", "max loss", "Rs 987.40", "max loss per trade"):
            self.assertIn(want, s)
        refused = dict(ORDERS, orders=[dict(ORDERS["orders"][0], qty=0, refusal="the stop is too far for Rs 1,000")])
        self.assertIn("refused", dashboard.summarize("orders", refused, self.T))
        s = dashboard.summarize("timemachine", TIMEMACHINE, self.T)
        for want in ("coin flip", "38.1 %", "44.7 %", "17.2 %", "10,000", "0.11"):
            self.assertIn(want, s)
        self.assertNotIn("p_target", s)

    def test_risk_broker_portfolio_prices_alerts_and_config_lines(self):
        s = dashboard.summarize("risk", RISK, self.T)
        for want in ("0 PASS", "1 BLOCK", "RELIANCE", "over the max loss"):
            self.assertIn(want, s)
        s = dashboard.summarize("broker", BROKER, self.T)
        self.assertIn("1 placed", s)
        self.assertIn("1 denied", s)
        s = dashboard.summarize("portfolio", PORTFOLIO, self.T)
        self.assertIn("Rs 1,50,000", s)
        self.assertIn("RELIANCE", s)
        self.assertIn("76", s)
        self.assertIn("no open positions", dashboard.summarize("portfolio", {"cash": 5, "positions": []}, self.T))
        s = dashboard.summarize("prices", PRICES, self.T)
        self.assertIn("RELIANCE", s)
        self.assertIn("Rs 1,230.10", s)
        s = dashboard.summarize("alerts", ALERTS, self.T)
        self.assertIn("2 alert", s)
        self.assertIn("Rs 1,215.35", s)
        s = dashboard.summarize("config", CONFIG, self.T)
        self.assertIn("Paper trading on", s)
        self.assertIn("Rs 2,00,000", s)
        self.assertIn("Rs 1,000", s)
        self.assertIn("Rs 3,000", s)
        self.assertNotIn("200000", s)
        self.assertIn("LIVE", dashboard.summarize("config", dict(CONFIG, paper=False), self.T))

    def test_summaries_survive_missing_optional_keys_and_never_advise(self):
        for name in KEYS:
            for doc in ({}, {"symbol": "X"}, {"orders": [{}]}, {"results": [{}]}, {"hits": [{}]},
                        {"positions": [{}]}, {"rules": [{}]}, {"mc": {}}):
                s = dashboard.summarize(name, doc, self.T)
                self.assertIsInstance(s, str, name)
                self.assertTrue(s, name)
        all_lines = " ".join(dashboard.summarize(k, FILES[p], self.T) for k, p in
                             (("watchlist", "watchlist.json"), ("plan", "plan.json"), ("orders", "orders.json"),
                              ("timemachine", "timemachine.json"), ("portfolio", "portfolio.json")))
        for banned in ("buy it", "profit", "P&L", "return of", "winner", "good trade"):
            self.assertNotIn(banned, all_lines)


class Server(unittest.TestCase):  # AC-5
    def setUp(self):
        self.d = tempfile.mkdtemp()
        for name, obj in FILES.items():
            write(self.d, name, obj)
        self.before = digest(self.d)
        self.srv = dashboard.serve(self.d, port=0)
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.t.start()
        self.base = "http://127.0.0.1:%d" % self.srv.server_address[1]

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        shutil.rmtree(self.d)

    def get(self, path, method="GET"):
        req = urllib.request.Request(self.base + path, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.headers.get("Content-Type", ""), r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers.get("Content-Type", ""), e.read()

    def test_page_state_404_405_loopback_and_no_writes(self):
        self.assertEqual(self.srv.server_address[0], "127.0.0.1")
        code, ctype, body = self.get("/")
        self.assertEqual(code, 200)
        self.assertIn("text/html", ctype)
        self.assertIn(b"<title>", body)
        self.assertIn(b"/api/state", body)
        code, ctype, body = self.get("/api/state")
        self.assertEqual(code, 200)
        self.assertIn("application/json", ctype)
        state = json.loads(body.decode("utf-8"))
        self.assertEqual(sorted(state["files"]), sorted(KEYS))
        self.assertEqual(state["files"]["plan"]["doc"]["stop"], 1215.35)
        self.assertIn("as_of", state)
        self.assertEqual(self.get("/missing")[0], 404)
        self.assertEqual(self.get("/../tools/dashboard.py")[0], 404)
        self.assertEqual(self.get("/api/state", method="POST")[0], 405)
        req = urllib.request.Request(self.base + "/api/state", headers={"Host": "evil.example:80"})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                code = r.status
        except urllib.error.HTTPError as e:
            code = e.code
        self.assertEqual(code, 403)
        for host in ("localhost:%d" % self.srv.server_address[1], "127.0.0.1:%d" % self.srv.server_address[1]):
            req = urllib.request.Request(self.base + "/api/state", headers={"Host": host})
            with urllib.request.urlopen(req, timeout=5) as r:
                self.assertEqual(r.status, 200, host)
        self.assertEqual(digest(self.d), self.before)


class Page(unittest.TestCase):  # AC-6
    def test_the_page_is_offline_polls_and_sorts(self):
        with open(HTML_PATH, encoding="utf-8") as fh:
            html = fh.read()
        self.assertTrue('fetch("/api/state")' in html or "fetch('/api/state')" in html)
        self.assertTrue("setInterval" in html or "setTimeout" in html)
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)
        self.assertIn("not financial advice", html)
        self.assertTrue("data-sort" in html or "sortBy" in html)
        self.assertNotIn(chr(0x2014), html)
        with open(PY_PATH, encoding="utf-8") as fh:
            src = fh.read()
        self.assertNotIn(chr(0x2014), src)
        for bad in ("zone" + "info", ".remove" + "prefix(", ".remove" + "suffix(", "list" + "[", "dict" + "[",
                    "tuple" + "["):
            self.assertNotIn(bad, src)
        self.assertNotRegex(src, r"(?m)^\s+match \w+.*:$")


# ======================================================================== wave 2: running the tools

PLACEHOLDER = "__DASHBOARD_TOKEN__"
DEFAULT = object()
LINES3 = ["line 1", "line 2", "line 3"]
STAMP = r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} IST$"

FAKE_SRC = '''\
import argparse
import os
import sys
import time

p = argparse.ArgumentParser()
p.add_argument("--sleep", type=float, default=0.0)
p.add_argument("--code", type=int, default=0)
p.add_argument("--say", action="append")
p.add_argument("--err")
p.add_argument("--lines", type=int)
p.add_argument("--pid", action="store_true")
p.add_argument("--tick", action="store_true")
p.add_argument("--echo", action="store_true")
p.add_argument("--cwd", action="store_true")
a, _rest = p.parse_known_args()


def out(text, stream=sys.stdout):
    print(text, file=stream, flush=True)


if a.echo:
    out("argv: " + " ".join(sys.argv[1:]))
if a.pid:
    out("pid %d" % os.getpid())
if a.cwd:
    out("cwd " + os.getcwd())
if a.lines is not None:
    for i in range(a.lines):
        out("n %d" % i)
else:
    for s in (a.say or ["line 1", "line 2", "line 3"]):
        out(s)
if a.err:
    out(a.err, sys.stderr)
end = time.time() + a.sleep
while time.time() < end:
    if a.tick:
        out("tick")
    time.sleep(0.1 if a.tick else max(0.0, min(0.05, end - time.time())))
sys.exit(a.code)
'''

FAKE_DIR = tempfile.mkdtemp(prefix="dash-fake-")
FAKE_PY = os.path.join(FAKE_DIR, "fake.py")
with open(FAKE_PY, "w", encoding="utf-8") as _fh:
    _fh.write(FAKE_SRC)


def tearDownModule():
    shutil.rmtree(FAKE_DIR, ignore_errors=True)


def fake(label, base, params=None):
    return {"label": label, "group": "Scan", "tool": FAKE_PY, "base": list(base), "params": params or [],
            "writes": None, "about": "test"}


FAKE_COMMANDS = collections.OrderedDict([
    ("fake.ok", fake("Fake ok", ["--sleep", "0", "--code", "0"])),
    ("fake.slow", fake("Fake slow", ["--sleep", "3"])),
    ("fake.exit1", fake("Fake exit1", ["--code", "1"])),
    ("fake.exit3", fake("Fake exit3", ["--code", "3"])),
    ("fake.sleep30", fake("Fake sleep30", ["--sleep", "30", "--pid", "--tick"])),
    ("fake.merged", fake("Fake merged", ["--say", "out 1", "--err", "err 1"])),
    ("fake.many", fake("Fake many", ["--lines", "5100"])),
    ("fake.cwd", fake("Fake cwd", ["--cwd"])),
    ("fake.echo", fake("Fake echo", ["--echo"], [{"name": "sym", "kind": "symbol", "required": True,
                                                  "default": None, "flag": None, "label": "Symbol"}])),
])

IDS18 = ["scanner.universe", "scanner.daily", "scanner.orb", "news.check", "entry.check", "entry.watchlist",
         "exit.plan", "exit.show", "timemachine.run", "budget.size", "risk.check", "alerts.from_plan",
         "alerts.check", "alerts.quote", "alerts.clock", "analyst.results", "insider.new", "insider.flows"]

TOOLS = {"scanner.universe": "bharat-scanner/scan.py", "scanner.daily": "bharat-scanner/scan.py",
         "scanner.orb": "bharat-scanner/scan.py", "news.check": "bharat-news/news.py",
         "entry.check": "bharat-entry/entry.py", "entry.watchlist": "bharat-entry/entry.py",
         "exit.plan": "bharat-exit/exit.py", "exit.show": "bharat-exit/exit.py",
         "timemachine.run": "bharat-timemachine/timemachine.py", "budget.size": "bharat-budget/size.py",
         "risk.check": "bharat-risk/check.py", "alerts.from_plan": "bharat-alerts/alerts.py",
         "alerts.check": "bharat-alerts/alerts.py", "alerts.quote": "bharat-alerts/alerts.py",
         "alerts.clock": "bharat-alerts/alerts.py", "analyst.results": "bharat-analyst/results.py",
         "insider.new": "bharat-insider/insider.py", "insider.flows": "bharat-insider/insider.py"}

WRITES = {"scanner.universe": "trader/universe.txt", "scanner.daily": "trader/watchlist.json",
          "scanner.orb": "trader/watchlist.json", "news.check": "trader/state/news.json",
          "entry.check": "trader/entry.json", "entry.watchlist": None, "exit.plan": "trader/plan.json",
          "exit.show": None, "timemachine.run": "trader/timemachine.json", "budget.size": "trader/orders.json",
          "risk.check": "trader/state/risk.json", "alerts.from_plan": "trader/alerts.json",
          "alerts.quote": "trader/prices.json", "alerts.clock": None, "analyst.results": None,
          "insider.new": "trader/state/insider.json", "insider.flows": None}

# name, kind, required, default
PARAMS = {"scanner.daily": [("symbols", "symbols", False, None), ("limit", "int", False, None)],
          "scanner.orb": [("at", "hhmm", False, None), ("from_watchlist", "flag", False, False)],
          "news.check": [("tickers", "symbols", False, None), ("hours", "int", False, 48)],
          "entry.check": [("symbol", "symbol", True, None), ("setup", "choice", False, "orb"),
                          ("level", "price", False, None)],
          "exit.plan": [("stop", "stop_rule", False, "or-mid"), ("target", "target_rule", False, "2R")],
          "timemachine.run": [("replays", "int", False, 10000)],
          "alerts.quote": [(None, "symbols", True, None)],
          "analyst.results": [("symbol", "symbol", True, None), ("quarters", "int", False, 5)]}

ORDER_WORDS = {"approve", "decline", "result", "fill", "flatten"}
FORBIDDEN_FLAGS = {"--now", "--today", "--offline", "--out", "--config", "--plan", "--state", "--portfolio",
                   "--orders", "--prices", "--rules", "--universe", "--bhavcopy", "--nse-files", "--from"}
SAMPLE = {"symbols": "reliance, tcs", "tickers": "infy tcs", "limit": 200, "at": "09:30", "from_watchlist": True,
          "hours": 24, "symbol": "reliance", "setup": "level", "level": "1227.8", "stop": "price:1215.35",
          "target": "price:1252.7", "replays": 1000, "quarters": 4}


def quote_name():
    return dashboard.COMMANDS["alerts.quote"]["params"][0]["name"]


def sample_for(p):
    return SAMPLE.get(p["name"], "RELIANCE, TCS")


def required_only(cid):
    return dict((p["name"], sample_for(p)) for p in dashboard.COMMANDS[cid]["params"] if p["required"])


def all_set(cid):
    return dict((p["name"], sample_for(p)) for p in dashboard.COMMANDS[cid]["params"])


def with_required(cid, extra):
    out = required_only(cid)
    out.update(extra)
    return out


class Resp(object):
    def __init__(self, status, ctype, body, headers=None):
        self.status, self.ctype, self.body = status, ctype, body
        self.headers = headers or {}

    def json(self):
        return json.loads(self.body.decode("utf-8"))


class Http(object):
    """Loopback requests against a dashboard server started by boot()."""
    base = None

    def request(self, method, path, body=None, headers=None, base=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        req = urllib.request.Request((base or self.base) + path, data=body, method=method,
                                     headers=dict(headers or {}))
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return Resp(r.status, r.headers.get("Content-Type", ""), r.read(), dict(r.headers))
        except urllib.error.HTTPError as e:
            return Resp(e.code, e.headers.get("Content-Type", ""), e.read(), dict(e.headers))

    def get(self, path, headers=None, base=None):
        return self.request("GET", path, None, headers, base)

    def get_json(self, path):
        r = self.get(path)
        self.assertEqual(r.status, 200, "%s answered %s: %r" % (path, r.status, r.body[:200]))
        return r.json()

    def boot(self, commands):
        if commands is None:
            srv = dashboard.serve(self.d, 0, True)
        else:
            srv = dashboard.serve(self.d, 0, True, commands=commands)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        self.srv = srv
        self.addCleanup(self._close, srv)
        return "http://127.0.0.1:%d" % srv.server_address[1]

    @staticmethod
    def _close(srv):
        srv.shutdown()
        srv.server_close()

    def token_from(self, base):
        with open(HTML_PATH, encoding="utf-8") as fh:
            template = fh.read()
        parts = template.split(PLACEHOLDER)
        self.assertEqual(len(parts), 2, "dashboard.html must carry %s exactly once" % PLACEHOLDER)
        r = self.get("/", base=base)
        self.assertEqual(r.status, 200)
        page = r.body.decode("utf-8")
        self.assertTrue(page.startswith(parts[0]) and page.endswith(parts[1]), "the page is the template")
        return page[len(parts[0]):len(page) - len(parts[1])]


class Live(Http, unittest.TestCase):
    """A server whose commands are the fakes, a token read back from the page, and job clean-up."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        for name, obj in FILES.items():
            write(self.d, name, obj)
        self.base = self.boot(FAKE_COMMANDS)
        self.token = self.token_from(self.base)
        self.addCleanup(self._stop_running)

    def _stop_running(self):
        try:
            running = self.get("/api/jobs").json().get("running")
            if running:
                self.post("/api/jobs/%s/stop" % running["id"])
                end = time.time() + 5
                while time.time() < end and self.get("/api/jobs").json().get("running"):
                    time.sleep(0.05)
        except Exception:
            pass

    def post(self, path, body=b"", token=DEFAULT, headers=None, base=None):
        h = dict(headers or {})
        if token is DEFAULT:
            token = self.token
        if token is not None:
            h["X-Dashboard-Token"] = token
        return self.request("POST", path, body, h, base)

    def run_raw(self, cid, params=None, **kw):
        body = {"id": cid} if params is None else {"id": cid, "params": params}
        return self.post("/api/run", body, **kw)

    def start(self, cid, params=None):
        r = self.run_raw(cid, params if params is not None else {})
        self.assertEqual(r.status, 200, r.body[:300])
        return r.json()["job"]

    def wait(self, job_id, timeout=10.0, until=None):
        end = time.time() + timeout
        while True:
            r = self.get("/api/jobs/%s?from=0" % job_id)
            self.assertEqual(r.status, 200, r.body[:300])
            doc = r.json()
            if until(doc) if until else doc["status"] != "running":
                return doc
            if time.time() > end:
                self.fail("job %s is still %s after %s s" % (job_id, doc["status"], timeout))
            time.sleep(0.05)

    def no_jobs(self):
        self.assertEqual(self.get_json("/api/jobs"), {"running": None, "jobs": []})


# ---------------------------------------------------------------- AC-7: the allowlist

class Allowlist(Http, unittest.TestCase):  # AC-7
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_the_eighteen_commands_in_order_with_their_tools_writes_and_groups(self):
        cmds = dashboard.COMMANDS
        self.assertIsInstance(cmds, collections.abc.Mapping)
        self.assertEqual(list(cmds), IDS18)
        for cid, spec in cmds.items():
            self.assertEqual(sorted(spec), sorted(["label", "group", "tool", "base", "params", "writes", "about"]),
                             cid)
            self.assertEqual(spec["tool"], TOOLS[cid], cid)
            self.assertTrue(os.path.isfile(os.path.join(dashboard.ROOT, spec["tool"])), cid)
            self.assertIsInstance(spec["base"], list)
            self.assertTrue(all(isinstance(b, str) for b in spec["base"]), cid)
            self.assertTrue(spec["label"] and spec["about"], cid)
            if cid == "alerts.check":
                self.assertIn("alerts.json", spec["writes"] or "")
            else:
                self.assertEqual(spec["writes"], WRITES[cid], cid)
        self.assertEqual(set(s["group"] for s in cmds.values()),
                         {"Scan", "News", "Entry", "Exit", "Replay", "Size", "Risk", "Alerts", "Research"})

    def test_params_names_kinds_required_and_defaults(self):
        for cid, spec in dashboard.COMMANDS.items():
            want = PARAMS.get(cid, [])
            self.assertEqual(len(spec["params"]), len(want), cid)
            for got, (name, kind, required, default) in zip(spec["params"], want):
                if name is not None:
                    self.assertEqual(got["name"], name, cid)
                self.assertEqual(got["kind"], kind, cid)
                self.assertIs(got["required"], required, cid)
                if cid == "scanner.orb" and name == "from_watchlist":
                    self.assertIn(got["default"], (False, None))
                else:
                    self.assertEqual(got["default"], default, "%s %s" % (cid, got["name"]))
                for key in ("name", "kind", "required", "default", "flag", "label"):
                    self.assertIn(key, got, cid)

    def test_commands_endpoint_serves_the_mapping_with_display_strings(self):
        self.base = self.boot(None)
        doc = self.get_json("/api/commands")
        items = doc["commands"]
        self.assertEqual([c["id"] for c in items], IDS18)
        for c in items:
            for key in ("id", "label", "group", "about", "writes", "params", "command"):
                self.assertIn(key, c, c.get("id"))
        by = dict((c["id"], c) for c in items)
        self.assertEqual(by["scanner.universe"]["command"], "python3 bharat-scanner/scan.py universe")
        self.assertEqual(by["timemachine.run"]["command"], "python3 bharat-timemachine/timemachine.py run --write")
        self.assertEqual(by["alerts.from_plan"]["command"], "python3 bharat-alerts/alerts.py add --from-plan")

    def test_commands_endpoint_lists_only_the_mapping_it_was_given(self):
        self.base = self.boot(FAKE_COMMANDS)
        ids = [c["id"] for c in self.get_json("/api/commands")["commands"]]
        self.assertEqual(ids, list(FAKE_COMMANDS))
        self.assertFalse(set(ids) & set(IDS18))


# ---------------------------------------------------------------- AC-8: nothing on the order path

class Safety(unittest.TestCase):  # AC-8
    def test_no_broker_command_and_no_order_word_or_test_flag_in_any_spec(self):
        for cid, spec in dashboard.COMMANDS.items():
            self.assertNotIn("broker", cid)
            self.assertNotIn("bharat-broker", spec["tool"])
            self.assertNotIn("ticket.py", spec["tool"])
            self.assertFalse(set(spec["base"]) & (ORDER_WORDS | FORBIDDEN_FLAGS), cid)
            for p in spec["params"]:
                self.assertNotIn(p["flag"], ORDER_WORDS | FORBIDDEN_FLAGS, cid)

    def test_every_built_argv_is_a_list_of_strings_with_only_known_dash_tokens(self):
        for cid, spec in dashboard.COMMANDS.items():
            known = set(spec["base"]) | set(p["flag"] for p in spec["params"] if p["flag"]) | {
                "--write", "--show", "--watchlist"}
            for argv in (dashboard.build_argv(cid, required_only(cid)), dashboard.build_argv(cid, all_set(cid))):
                self.assertIsInstance(argv, list, cid)
                self.assertTrue(all(isinstance(a, str) for a in argv), (cid, argv))
                self.assertFalse(set(argv) & (ORDER_WORDS | FORBIDDEN_FLAGS), (cid, argv))
                for a in argv:
                    if a.startswith("-"):
                        self.assertIn(a, known, (cid, argv))
                if "--write" in argv:
                    i = argv.index("--write")
                    self.assertTrue(i == len(argv) - 1 or argv[i + 1].startswith("--"), (cid, argv))
                if "--watchlist" in argv:
                    self.assertEqual(argv[argv.index("--watchlist") + 1], "trader/watchlist.json", cid)

    def test_a_broker_id_is_refused(self):
        for cid in ("broker.approve", "broker.ticket", "bharat-broker", "ticket"):
            with self.assertRaises(ValueError, msg=cid):
                dashboard.build_argv(cid, {})


# ---------------------------------------------------------------- AC-9 and AC-10: build_argv

class BuildArgv(unittest.TestCase):  # AC-9
    def test_exact_lists_for_every_kind(self):
        q = quote_name()
        cases = [
            ("scanner.daily", {"symbols": "reliance, tcs", "limit": 200},
             ["daily", "--symbols", "RELIANCE,TCS", "--limit", "200", "--show", "30"]),
            ("scanner.daily", {"symbols": "reliance tcs", "limit": "200"},
             ["daily", "--symbols", "RELIANCE,TCS", "--limit", "200", "--show", "30"]),
            ("scanner.daily", {}, ["daily", "--show", "30"]),
            ("entry.check", {"symbol": " reliance "}, ["check", "RELIANCE", "--setup", "orb", "--write"]),
            ("entry.check", {"symbol": "RELIANCE", "setup": "level", "level": "1227.8"},
             ["check", "RELIANCE", "--setup", "level", "--level", "1227.8", "--write"]),
            ("scanner.orb", {"at": "09:30", "from_watchlist": True},
             ["orb", "--at", "09:30", "--watchlist", "trader/watchlist.json", "--show", "30"]),
            ("scanner.orb", {"from_watchlist": False}, ["orb", "--show", "30"]),
            ("news.check", {"tickers": "infy tcs", "hours": 168}, ["--tickers", "INFY", "TCS", "--hours", "168"]),
            ("news.check", {}, ["--hours", "48"]),
            ("alerts.quote", {q: "reliance, tcs"}, ["quote", "RELIANCE", "TCS", "--write"]),
            ("timemachine.run", {}, ["run", "--write", "--replays", "10000"]),
            ("analyst.results", {"symbol": "infy"}, ["INFY", "--quarters", "5"]),
            ("exit.plan", {}, ["plan", "--stop", "or-mid", "--target", "2R", "--write"]),
            ("scanner.universe", {}, ["universe"]),
            ("budget.size", {}, ["--write"]),
            ("risk.check", {}, []),
            ("alerts.from_plan", {}, ["add", "--from-plan"]),
            ("insider.new", {}, ["new"]),
        ]
        for cid, params, want in cases:
            self.assertEqual(dashboard.build_argv(cid, params), want, (cid, params))

    def test_symbols_are_upper_cased_and_kept_whole(self):
        for sym in ("M&M", "BAJAJ-AUTO", "3MINDIA", "A" * 20):
            self.assertEqual(dashboard.build_argv("entry.check", {"symbol": sym.lower()})[1], sym)

    def test_level_prices_appear_unchanged(self):
        for level in ("1227.80", "1234567"):
            argv = dashboard.build_argv("entry.check", {"symbol": "RELIANCE", "setup": "level", "level": level})
            self.assertEqual(argv[argv.index("--level") + 1], level)

    def test_times_and_the_fifty_symbol_limit(self):
        for hhmm in ("00:00", "23:59"):
            self.assertEqual(dashboard.build_argv("scanner.orb", {"at": hhmm})[:3], ["orb", "--at", hhmm])
        syms = ["S%d" % i for i in range(50)]
        argv = dashboard.build_argv("scanner.daily", {"symbols": ",".join(syms)})
        self.assertEqual(argv[argv.index("--symbols") + 1].split(","), syms)
        argv = dashboard.build_argv("news.check", {"tickers": " ".join(syms)})
        self.assertEqual(argv[argv.index("--tickers") + 1:argv.index("--hours")], syms)
        argv = dashboard.build_argv("alerts.quote", {quote_name(): ",".join(syms)})
        self.assertEqual(argv[1:51], syms)

    def test_int_bounds_are_accepted_as_decimal_strings(self):
        for cid, name, flag, values in (("scanner.daily", "limit", "--limit", (1, 5000)),
                                        ("news.check", "hours", "--hours", (1, 168)),
                                        ("timemachine.run", "replays", "--replays", (1000, 50000)),
                                        ("analyst.results", "quarters", "--quarters", (1, 12))):
            for v in values:
                argv = dashboard.build_argv(cid, with_required(cid, {name: v}))
                self.assertEqual(argv[argv.index(flag) + 1], str(v), (cid, v))

    def test_stop_and_target_rules_pass_through_unchanged(self):
        for stop in ("or-low", "price:1215.35", "pct:1.5", "atr:2"):
            for target in ("1R", "1.5R", "3R", "price:1252.7"):
                self.assertEqual(dashboard.build_argv("exit.plan", {"stop": stop, "target": target}),
                                 ["plan", "--stop", stop, "--target", target, "--write"])

    def test_settled_value_forms(self):
        for yes in (True, "true", "TRUE", "1", "on", "On"):
            self.assertIn("--watchlist", dashboard.build_argv("scanner.orb", {"from_watchlist": yes}), yes)
        for no in (False, "false", "False", "0", "off", "OFF"):
            self.assertNotIn("--watchlist", dashboard.build_argv("scanner.orb", {"from_watchlist": no}), no)
        argv = dashboard.build_argv("scanner.daily", {"symbols": "RELIANCE,,TCS"})
        self.assertEqual(argv[argv.index("--symbols") + 1], "RELIANCE,TCS")
        self.assertEqual(dashboard.build_argv("scanner.daily", {"symbols": " , "}), ["daily", "--show", "30"])

    def test_it_is_pure(self):
        params = {"symbols": "reliance, tcs", "limit": "200"}
        before = copy.deepcopy(params)
        first = dashboard.build_argv("scanner.daily", params)
        second = dashboard.build_argv("scanner.daily", params)
        self.assertEqual(first, second)
        self.assertEqual(params, before)


class BuildArgvRefusals(unittest.TestCase):  # AC-10
    GOOD = ("exit.plan", {}, ["plan", "--stop", "or-mid", "--target", "2R", "--write"])

    def refuse(self, cid, params, name):
        before = copy.deepcopy(params)
        with self.assertRaisesRegex(ValueError, r"\b%s\b" % re.escape(name), msg=repr((cid, params))):
            dashboard.build_argv(cid, params)
        self.assertEqual(params, before)
        self.assertEqual(dashboard.build_argv(self.GOOD[0], self.GOOD[1]), self.GOOD[2])

    def test_unknown_id_unknown_param_and_missing_required(self):
        with self.assertRaisesRegex(ValueError, "nope.cmd"):
            dashboard.build_argv("nope.cmd", {})
        self.refuse("scanner.daily", {"now": "x"}, "now")
        self.refuse("entry.check", {}, "symbol")
        self.refuse("analyst.results", {}, "symbol")
        self.refuse("alerts.quote", {}, quote_name())
        self.refuse("alerts.quote", {quote_name(): " , "}, quote_name())

    def test_bad_symbols(self):
        for bad in ("-NOW", "--now", " -now", ".NS", "&M", "RELI ANCE", "RELIANCE;rm", "$(id)", "", "A" * 21,
                    ["RELIANCE"], None):
            self.refuse("entry.check", {"symbol": bad}, "symbol")

    def test_bad_symbol_lists(self):
        too_many = ",".join("S%d" % i for i in range(51))
        for cid, name in (("scanner.daily", "symbols"), ("news.check", "tickers")):
            for bad in (too_many, "RELIANCE,TC S;", "-NOW"):
                self.refuse(cid, {name: bad}, name)

    def test_bad_times(self):
        for bad in ("24:00", "9:30", "09:60", "0930"):
            self.refuse("scanner.orb", {"at": bad}, "at")
        try:
            argv = dashboard.build_argv("scanner.orb", {"at": "09:30\n"})
        except ValueError as e:
            self.assertRegex(str(e), r"\bat\b")
        else:
            self.assertEqual(argv[argv.index("--at") + 1], "09:30")

    def test_bad_ints(self):
        for cid, name, values in (("scanner.daily", "limit", (0, 5001, "abc", "", "200.5", 200.5, "1e3", True)),
                                  ("news.check", "hours", (0, 169)),
                                  ("timemachine.run", "replays", (999, 50001)),
                                  ("analyst.results", "quarters", (0, 13))):
            for bad in values:
                self.refuse(cid, with_required(cid, {name: bad}), name)

    def test_bad_flag_choice_and_level(self):
        self.refuse("scanner.orb", {"from_watchlist": "yes"}, "from_watchlist")
        self.refuse("entry.check", {"symbol": "RELIANCE", "setup": "gap"}, "setup")
        self.refuse("entry.check", {"symbol": "RELIANCE", "setup": "ORB"}, "setup")
        for bad in ("1227.805", "12345678", "-5", "1e3", "0"):
            self.refuse("entry.check", {"symbol": "RELIANCE", "setup": "level", "level": bad}, "level")

    def test_bad_stop_and_target_rules(self):
        for bad in ("or-high", "price:", "price:0", "price:1215.355", "pct:1.25", "atr:-1", "atr:2.55", "pct:abc"):
            self.refuse("exit.plan", {"stop": bad}, "stop")
        for bad in ("4R", "2.5R", "0R", "price:abc", "price:-1"):
            self.refuse("exit.plan", {"target": bad}, "target")

    def test_start_job_validates_before_it_runs_anything(self):
        for cid in ("nope.cmd", "broker.approve"):
            with self.assertRaises(ValueError, msg=cid):
                dashboard.start_job(cid, {})
        with self.assertRaises(ValueError):
            dashboard.start_job("fake.echo", {"sym": "-NOW"}, commands=FAKE_COMMANDS)


# ---------------------------------------------------------------- AC-11: the token and the run endpoint

class RunEndpoint(Live):  # AC-11
    def test_the_page_carries_a_fresh_token_once_and_no_json_endpoint_leaks_it(self):
        page = self.get("/").body.decode("utf-8")
        self.assertNotIn(PLACEHOLDER, page)
        self.assertEqual(page.count(self.token), 1)
        self.assertRegex(self.token, r"^[A-Za-z0-9_-]{43}$")
        other = self.boot(FAKE_COMMANDS)
        self.assertNotEqual(self.token_from(other), self.token)
        job = self.start("fake.ok")
        self.wait(job["id"])
        for path in ("/api/state", "/api/commands", "/api/jobs", "/api/jobs/%s?from=0" % job["id"]):
            self.assertNotIn(self.token.encode("utf-8"), self.get(path).body, path)

    def test_a_missing_or_wrong_token_is_403_before_anything_else_and_starts_nothing(self):
        t = self.token
        flipped = t[:-1] + ("A" if t[-1] != "A" else "B")
        variants = [None, "", flipped, t[:-1], t + "x", t.swapcase()]
        for tok in variants:
            r = self.run_raw("fake.ok", {}, token=tok)
            self.assertEqual(r.status, 403, repr(tok))
        r = self.post("/api/run?token=" + t, {"id": "fake.ok", "params": {}}, token=None)
        self.assertEqual(r.status, 403)
        r = self.post("/api/run", {"id": "fake.ok", "params": {}}, token=None,
                      headers={"Cookie": "X-Dashboard-Token=%s; token=%s" % (t, t)})
        self.assertEqual(r.status, 403)
        self.assertEqual(self.post("/api/run", b"{not json", token=None).status, 403)
        self.assertEqual(self.post("/api/run", b"{not json", token=flipped).status, 403)
        self.no_jobs()

    def test_a_bad_request_with_the_token_is_400_json_and_starts_nothing(self):
        for body in (b"{not json", b"[1, 2]", {"id": "nope.cmd", "params": {}},
                     {"id": "fake.echo", "params": {"sym": "-NOW"}}):
            r = self.post("/api/run", body)
            self.assertEqual(r.status, 400, body)
            self.assertIn("application/json", r.ctype)
            self.assertTrue(r.json()["error"])
        self.no_jobs()

    def test_a_valid_run_answers_with_the_job(self):
        r = self.run_raw("fake.ok", {})
        self.assertEqual(r.status, 200)
        self.assertIn("application/json", r.ctype)
        job = r.json()["job"]
        self.assertRegex(job["id"], r"^[0-9a-f]{8}$")
        self.assertEqual(job["command"], "fake.ok")
        self.assertEqual(job["label"], "Fake ok")
        self.assertEqual(job["argv"][-4:], ["--sleep", "0", "--code", "0"])
        self.assertTrue(all(isinstance(a, str) for a in job["argv"]))
        self.assertRegex(job["started"], STAMP)
        self.wait(job["id"])
        slow = self.start("fake.slow")
        self.assertEqual((slow["status"], slow["ended"], slow["exit_code"]), ("running", None, None))

    def test_the_subprocess_gets_the_validated_argv_not_the_raw_value(self):
        job = self.start("fake.echo", {"sym": " reliance "})
        self.assertEqual(job["argv"][-2:], ["--echo", "RELIANCE"])
        doc = self.wait(job["id"])
        self.assertEqual(doc["lines"][0], "argv: --echo RELIANCE")

    def test_other_posts_are_405_unknown_gets_404_and_a_foreign_host_is_403(self):
        r = self.post("/api/other", {})
        self.assertEqual(r.status, 405)
        self.assertIn(b"not a dashboard action", r.body)
        self.assertNotIn(b"read only", r.body)
        self.assertEqual(self.get("/api/nothing").status, 404)
        r = self.run_raw("fake.ok", {}, headers={"Host": "evil.example:80"})
        self.assertEqual(r.status, 403)
        self.no_jobs()


# ---------------------------------------------------------------- AC-12: one job, streamed output

class Streaming(Live):  # AC-12
    def test_a_second_run_is_409_and_output_arrives_while_the_job_runs(self):
        t0 = time.time()
        job = self.start("fake.slow")
        r = self.run_raw("fake.ok", {})
        self.assertEqual(r.status, 409)
        body = r.json()
        self.assertTrue(body["error"])
        self.assertEqual(body["job"]["id"], job["id"])
        listing = self.get_json("/api/jobs")
        self.assertEqual(listing["running"]["id"], job["id"])
        self.assertEqual(listing["running"]["status"], "running")
        self.assertNotIn("lines", listing["running"])
        self.assertEqual([j["id"] for j in listing["jobs"]], [job["id"]])
        for j in listing["jobs"]:
            self.assertNotIn("lines", j)
        seen = None
        while time.time() < t0 + 1.5:
            doc = self.get_json("/api/jobs/%s?from=0" % job["id"])
            if len(doc["lines"]) == 3:
                seen = doc
                break
            time.sleep(0.05)
        self.assertIsNotNone(seen, "three lines were not visible 1.5 s after the POST")
        self.assertEqual(seen["lines"], LINES3)
        self.assertEqual(seen["status"], "running")

    def test_from_indexes_next_and_bad_from(self):
        job = self.start("fake.slow")
        self.wait(job["id"], timeout=10)
        path = "/api/jobs/%s?from=" % job["id"]
        full = self.get_json(path + "0")
        self.assertEqual((full["lines"], full["next"], full["status"]), (LINES3, 3, "done"))
        two = self.get_json(path + "2")
        self.assertEqual((two["lines"], two["next"]), (["line 3"], 3))
        for n in ("3", "99"):
            r = self.get(path + n)
            self.assertEqual(r.status, 200, n)
            self.assertEqual(r.json()["lines"], [], n)
        for bad in ("-1", "abc"):
            r = self.get(path + bad)
            self.assertLess(r.status, 500, bad)
            if r.status != 400:
                self.assertEqual(r.status, 200, bad)
                self.assertEqual(r.json()["lines"], LINES3, bad)
        self.assertEqual(self.get("/api/jobs/deadbeef?from=0").status, 404)

    def test_only_the_newest_twenty_jobs_are_kept_newest_first(self):
        ids = []
        for _ in range(21):
            job = self.start("fake.ok")
            ids.append(job["id"])
            self.wait(job["id"])
        listing = self.get_json("/api/jobs")
        self.assertIsNone(listing["running"])
        self.assertEqual([j["id"] for j in listing["jobs"]], list(reversed(ids[1:])))
        started = [j["started"] for j in listing["jobs"]]
        self.assertEqual(started, sorted(started, reverse=True))
        newest = self.get_json("/api/jobs/%s?from=0" % ids[-1])
        self.assertEqual((newest["lines"], newest["status"]), (LINES3, "done"))
        self.assertEqual(self.get("/api/jobs/%s?from=0" % ids[0]).status, 404)
        self.wait(self.start("fake.ok")["id"])


# ---------------------------------------------------------------- AC-13: how a job ends

class Ending(Live):  # AC-13
    def setUp(self):
        Live.setUp(self)
        self.addCleanup(setattr, dashboard, "JOB_TIMEOUT", getattr(dashboard, "JOB_TIMEOUT", None))

    @staticmethod
    def pid_of(doc):
        for line in doc["lines"]:
            if line.startswith("pid "):
                return int(line.split()[1])
        return None

    def assert_gone(self, pid):
        if os.name != "posix":
            return
        end = time.time() + 1.0
        while time.time() < end:
            try:
                os.kill(pid, 0)
            except OSError:
                return
            time.sleep(0.05)
        with self.assertRaises(OSError):
            os.kill(pid, 0)

    def assert_quiet(self, job_id):
        n1 = len(self.get_json("/api/jobs/%s?from=0" % job_id)["lines"])
        time.sleep(0.5)
        self.assertEqual(len(self.get_json("/api/jobs/%s?from=0" % job_id)["lines"]), n1)

    def test_exit_codes_map_to_done_and_failed(self):
        for cid, status, code in (("fake.ok", "done", 0), ("fake.exit1", "failed", 1), ("fake.exit3", "failed", 3)):
            doc = self.wait(self.start(cid)["id"])
            self.assertEqual((doc["status"], doc["exit_code"]), (status, code), cid)
            self.assertRegex(doc["ended"], STAMP)

    def test_stop_needs_the_token_then_kills_and_reaps_the_process(self):
        job = self.start("fake.sleep30")
        doc = self.wait(job["id"], timeout=5, until=lambda d: self.pid_of(d) is not None)
        pid = self.pid_of(doc)
        r = self.post("/api/jobs/%s/stop" % job["id"], token=None)
        self.assertEqual(r.status, 403)
        self.assertEqual(self.get_json("/api/jobs/%s?from=0" % job["id"])["status"], "running")
        r = self.post("/api/jobs/%s/stop" % job["id"])
        self.assertEqual(r.status, 200)
        body = r.json()
        self.assertEqual(body.get("job", body)["id"], job["id"])
        doc = self.wait(job["id"], timeout=5)
        self.assertEqual(doc["status"], "stopped")
        self.assertIsNotNone(doc["ended"])
        self.assert_quiet(job["id"])
        self.assert_gone(pid)
        self.assertEqual(self.post("/api/jobs/%s/stop" % job["id"]).status, 409)
        self.assertEqual(self.post("/api/jobs/deadbeef/stop").status, 404)

    def test_stop_of_an_ended_job_is_409_and_keeps_its_status(self):
        job = self.start("fake.ok")
        self.wait(job["id"])
        self.assertEqual(self.post("/api/jobs/%s/stop" % job["id"]).status, 409)
        self.assertEqual(self.get_json("/api/jobs/%s?from=0" % job["id"])["status"], "done")

    def test_the_timeout_is_twenty_minutes_and_is_read_when_a_job_starts(self):
        self.assertEqual(dashboard.JOB_TIMEOUT, 1200)
        dashboard.JOB_TIMEOUT = 1
        job = self.start("fake.sleep30")
        doc = self.wait(job["id"], timeout=5, until=lambda d: d["status"] != "running" or self.pid_of(d))
        pid = self.pid_of(doc)
        doc = self.wait(job["id"], timeout=5)
        self.assertEqual(doc["status"], "timed out")
        self.assertIsNotNone(doc["ended"])
        self.assert_quiet(job["id"])
        if pid:
            self.assert_gone(pid)


# ---------------------------------------------------------------- AC-14: merged output, the cap, no disk

class Output(Live):  # AC-14
    def listings(self):
        return (sorted(os.listdir(dashboard.ROOT)), sorted(os.listdir(os.path.join(dashboard.ROOT, "tools"))),
                sorted(os.listdir(FAKE_DIR)))

    def test_stdout_and_stderr_are_merged_without_tags(self):
        doc = self.wait(self.start("fake.merged")["id"])
        self.assertEqual(sorted(doc["lines"]), ["err 1", "out 1"])

    def test_output_is_capped_at_5000_lines_dropping_the_oldest_and_nothing_hits_the_disk(self):
        before = (digest(self.d), self.listings())
        self.wait(self.start("fake.merged")["id"])
        job = self.start("fake.many")
        self.wait(job["id"], timeout=20)
        r = self.get_json("/api/jobs/%s?from=0" % job["id"])
        lines = r["lines"]
        self.assertEqual(len(lines), 5000)
        self.assertEqual((lines[0], lines[1], lines[-1]), ("... earlier output dropped ...", "n 101", "n 5099"))
        self.assertNotIn("n 100", lines)
        self.assertNotIn("n 0", lines)
        self.assertEqual(r["dropped"], 101)
        self.assertEqual(r["next"], 5100)   # absolute: the index after the last line sent
        tail = self.get_json("/api/jobs/%s?from=5099" % job["id"])
        self.assertEqual((tail["lines"], tail["next"]), (["n 5099"], 5100))
        self.assertEqual(self.get_json("/api/jobs/%s?from=5100" % job["id"])["lines"], [])
        mid = self.get_json("/api/jobs/%s?from=101" % job["id"])["lines"]
        self.assertEqual(mid[:2], ["... earlier output dropped ...", "n 101"])
        self.assertEqual(self.get_json("/api/jobs/%s?from=102" % job["id"])["lines"][0], "n 102")
        self.assertEqual((digest(self.d), self.listings()), before)
        self.assertEqual(sorted(os.listdir(FAKE_DIR)), ["fake.py"])
        names = [f for _, _, files in os.walk(self.d) for f in files] + self.listings()[0] + self.listings()[1]
        self.assertEqual([n for n in names if "job" in n.lower()], [])


# ---------------------------------------------------------------- AC-15: the page and the file rules

class Rules(unittest.TestCase):  # AC-15
    def read(self, path):
        with open(path, encoding="utf-8") as fh:
            return fh.read()

    def test_the_page_has_the_run_controls_and_the_design(self):
        html = self.read(HTML_PATH)
        low = html.lower()
        self.assertEqual(html.count(PLACEHOLDER), 1)
        for s in ('fetch("/api/state")', "/api/commands", "/api/run", "/api/jobs", "/stop", "X-Dashboard-Token",
                  "setTimeout", "esc(", "arr(", "sticky"):
            self.assertIn(s, html)
        self.assertTrue("data-sort" in html or "sortBy" in html)
        for s in ("scanner", "entry", "exit", "time machine", "budget", "risk", "broker", "trader dashboard",
                  "console", "history", "stop", "paper", "live trading", "not financial advice"):
            self.assertIn(s, low)
        self.assertRegex(html, r"\bRun\b")
        self.assertRegex(low, r"<input[^>]*filter")
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)
        for s in ("buy it", "winner", "profit", "p&l"):
            self.assertNotIn(s, low)

    def test_the_three_files_keep_the_repo_rules(self):
        paths = [HTML_PATH, PY_PATH, os.path.abspath(__file__)]
        for path in paths:
            self.assertNotIn(chr(0x2014), self.read(path), path)
        for path in (PY_PATH, os.path.abspath(__file__)):
            src = self.read(path)
            tree = ast.parse(src, feature_version=(3, 8))
            names = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names.update(a.name.split(".")[0] for a in node.names)
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    names.add(node.module.split(".")[0])
            self.assertFalse(names & {"zoneinfo", "graphlib"}, path)
            for pat in (r"\blist\[", r"\bdict\[", r"\.removeprefix\(", r"(?m)^\s*match\s.*:\s*$"):
                self.assertIsNone(re.search(pat, src), (path, pat))
            if path == PY_PATH:
                self.assertTrue({"subprocess", "secrets"} <= names, "the tool must run jobs and mint a token")
                stdlib = os.path.realpath(sysconfig.get_paths()["stdlib"])
                for name in sorted(names - {"india"}):
                    spec = importlib.util.find_spec(name)
                    self.assertIsNotNone(spec, name)
                    ok = spec.origin in ("built-in", "frozen") or (
                        spec.origin and os.path.realpath(spec.origin).startswith(stdlib))
                    self.assertTrue(ok, "%s is not standard library" % name)


# ---------------------------------------------------------------- AC-16 and AC-17

class Malformed(Live):  # AC-16
    BODIES = [b"", b"null", b'"fake.ok"', b"5", b"[]", b"{}", b'{"id": 5, "params": {}}',
              b'{"id": ["fake.ok"], "params": {}}', b'{"id": "fake.ok", "params": []}',
              b'{"id": "fake.ok", "params": "x"}', b'{"id": "fake.echo", "params": {"sym": 5}}', b"\xff\xfe"]

    def test_every_malformed_body_is_a_400_and_the_server_carries_on(self):
        for body in self.BODIES:
            r = self.post("/api/run", body, headers={"Content-Type": "application/json"})
            self.assertEqual(r.status, 400, body)
            self.assertIn("application/json", r.ctype, body)
            err = r.json()["error"]
            self.assertTrue(isinstance(err, str) and err, body)
        self.no_jobs()
        r = self.run_raw("fake.slow", {})
        self.assertEqual(r.status, 200)
        self.assertEqual(r.json()["job"]["status"], "running")

    def test_params_missing_or_null_mean_none(self):
        for body in ({"id": "fake.ok"}, {"id": "fake.ok", "params": None}):
            r = self.post("/api/run", body)
            self.assertEqual(r.status, 200, body)
            self.wait(r.json()["job"]["id"])


class Concurrent(Live):  # AC-17
    def test_eight_simultaneous_runs_start_exactly_one_job(self):
        barrier = threading.Barrier(8, timeout=10)
        results, errors = [], []

        def worker():
            try:
                barrier.wait()
                results.append(self.run_raw("fake.slow", {}))
            except Exception as e:  # reported below
                errors.append(e)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(15)
        self.assertEqual(errors, [])
        self.assertEqual(sorted(r.status for r in results), [200] + [409] * 7)
        winner = [r for r in results if r.status == 200][0].json()["job"]
        for r in results:
            if r.status == 409:
                self.assertEqual(r.json()["job"]["id"], winner["id"])
        self.assertEqual(len(self.get_json("/api/jobs")["jobs"]), 1)
        doc = self.wait(winner["id"], timeout=5, until=lambda d: len(d["lines"]) >= 3)
        self.assertEqual(doc["lines"], LINES3)


if __name__ == "__main__":
    unittest.main()


class ReviewFixes(Live):
    """Findings of the wave 2 review: where a job runs, what happens to it when the server closes, framing."""

    def test_a_job_runs_from_the_folder_that_holds_the_trader_dir(self):
        # the tools read and write "trader/..." relative to their cwd, so the cwd must be the trader folder's parent
        doc = self.wait(self.start("fake.cwd")["id"])
        self.assertIn("cwd " + os.path.dirname(os.path.abspath(self.d)), doc["lines"])
        state = self.get_json("/api/state")
        self.assertEqual(state["jobs_cwd"], os.path.dirname(os.path.abspath(self.d)))
        self.assertIn("warning", state)   # the temp dir is not named trader: the page must be told

    def test_closing_the_server_kills_a_running_job(self):
        job = self.start("fake.sleep30")
        doc = self.wait(job["id"], until=lambda d: any(l.startswith("pid ") for l in d["lines"]))
        pid = int([l for l in doc["lines"] if l.startswith("pid ")][0][4:])
        self.srv.shutdown()
        self.srv.server_close()
        end = time.time() + 5
        alive = True
        while time.time() < end and alive:
            try:
                os.kill(pid, 0)
                time.sleep(0.1)
            except OSError:
                alive = False
        self.assertFalse(alive, "the job outlived the server")

    def test_a_sigterm_to_the_server_is_turned_into_a_clean_stop(self):
        # pkill or systemd send SIGTERM; main() must reach its finally so server_close kills the running job
        import signal as _signal
        with self.assertRaises(KeyboardInterrupt):
            dashboard._term(_signal.SIGTERM, None)
        self.assertIs(dashboard.install_term_handler(), dashboard._term)
        self.assertIs(_signal.getsignal(_signal.SIGTERM), dashboard._term)

    def test_the_page_cannot_be_framed_by_another_site(self):
        r = self.get("/")
        self.assertEqual(r.headers.get("X-Frame-Options"), "DENY")
        self.assertIn("frame-ancestors 'none'", r.headers.get("Content-Security-Policy", ""))
