#!/usr/bin/env python3
"""A local browser dashboard for the trader/ folder.

Serves one page on the loopback address that polls the pipeline's state files
(watchlist, entry, plan, time machine, orders, risk verdicts, broker log,
portfolio, prices, alerts, config) and shows each with a plain-English line.
It reads the state files and never writes one itself. Its Run panel starts an
allowlisted command of the pipeline (scan, news, entry, exit, replay, size, risk,
alerts, research) as a subprocess and streams the output; there is no way to place,
approve or record an order from the page. It never leaves localhost. Standard library only, Python 3.8 and up.

    python3 tools/dashboard.py                  # http://127.0.0.1:8765 reading ./trader
    python3 tools/dashboard.py --port 9000 --trader /path/to/trader
"""
import argparse
import collections
import datetime
import hmac
import http.server
import json
import math
import os
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "india"))
import india  # noqa: E402  (the master copy; the skills carry byte-identical copies)

HTML_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dashboard.html")
DEFAULT_PORT = 8765
HOST = "127.0.0.1"   # loopback only: the page shows plans, orders and a ledger

# key, path under trader/, what to do when it is missing
FILES = [
    ("config", "config.json", "copy bharat-budget/config.example.json to trader/config.json and edit it"),
    ("watchlist", "watchlist.json", "run bharat-scanner (scan.py daily or orb)"),
    ("entry", "entry.json", "run bharat-entry (entry.py check SYMBOL --write, or watch)"),
    ("plan", "plan.json", "run bharat-exit (exit.py plan --write)"),
    ("timemachine", "timemachine.json", "run bharat-timemachine (timemachine.py run --write)"),
    ("orders", "orders.json", "run bharat-budget (size.py --write)"),
    ("risk", os.path.join("state", "risk.json"), "run bharat-risk (check.py)"),
    ("broker", os.path.join("state", "broker.json"), "run bharat-broker (ticket.py)"),
    ("portfolio", "portfolio.json", "record a fill with bharat-broker (the paper ledger)"),
    ("prices", "prices.json", "run bharat-alerts (alerts.py quote SYMBOL --write)"),
    ("alerts", "alerts.json", "run bharat-alerts (alerts.py add --from-plan)"),
]

SETUP_NAMES = {
    "breakout_20d": "20-day closing-high breakout",
    "bull_flag": "bull flag",
    "reclaim_ma20": "reclaimed the 20-day average",
    "oversold": "oversold (RSI under 30)",
    "oversold_bounce": "oversold bounce",
    "orb": "opening-range breakout",
}

NOTE = ("Education and tooling, not financial advice. A chart that matched a rule is not a stock to buy. "
        "Nothing on this page places an order.")


# ---------------------------------------------------------------- helpers

def _f(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _list(v):
    """A list as written, a lone value as a one-item list, anything else as nothing."""
    if isinstance(v, list):
        return v
    return [v] if isinstance(v, (str, int, float, dict)) and v != "" else []


def clean(x):
    """JSON from a file may hold NaN or Infinity (json.load accepts them); a browser's JSON parser
    does not, so they become null before the snapshot is sent."""
    if isinstance(x, float) and not math.isfinite(x):
        return None
    if isinstance(x, dict):
        return dict((k, clean(v)) for k, v in x.items())
    if isinstance(x, list):
        return [clean(v) for v in x]
    return x


def _i(v):
    f = _f(v)
    return int(round(f)) if f is not None else None


def rs(v, paise=True):
    f = _f(v)
    return india.inr(f, paise=paise) if f is not None else "?"


def pc(v):
    f = _f(v)
    return "%.1f %%" % (100.0 * f) if f is not None else "?"


def count(n):
    i = _i(n)
    return "{:,}".format(i) if i is not None else "?"


def plural(n, word, words=None):
    i = _i(n) or 0
    return "%s %s" % (count(i), word if i == 1 else (words or word + "s"))


def setup_words(keys):
    if isinstance(keys, str):
        keys = [keys]
    return ", ".join(SETUP_NAMES.get(str(k), str(k).replace("_", " ")) for k in (keys or [])) or "a rule"


def ist(stamp):
    """A UTC stamp like 2026-10-19T04:51:00Z as 2026-10-19 10:21 IST; anything else as given."""
    try:
        dt = datetime.datetime.strptime(str(stamp), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    except (TypeError, ValueError):
        return str(stamp) if stamp else "?"
    return dt.astimezone(india.IST).strftime("%Y-%m-%d %H:%M IST")


def today_ist():
    return datetime.datetime.now(india.IST).date().isoformat()


# ---------------------------------------------------------------- summaries

def _watchlist(d):
    hits = d.get("hits") if isinstance(d.get("hits"), list) else []
    tally = {}
    for h in hits:
        for s in (h.get("setups") or []) if isinstance(h, dict) else []:
            tally[s] = tally.get(s, 0) + 1
    tail = " (%s in the universe, %s failed)" % (count(d.get("universe")), count(d.get("failed", 0)))
    if d.get("mode") == "orb":
        head = "Opening-range scan as of %s: %s of %s usable charts closed above their opening range%s." % (
            d.get("as_of", "?"), count(len(hits)), count(d.get("scanned")), tail)
        if hits:
            first = hits[0] if isinstance(hits[0], dict) else {}
            head += " First: %s at %s." % (first.get("symbol", "?"), first.get("at", "?"))
        return head
    when = str(d.get("as_of", "?")).replace(" close", "")
    head = "Daily scan of closes through %s: %s of %s charts matched a rule%s." % (
        when, count(len(hits)), count(d.get("scanned")), tail)
    if tally:
        head += " " + ", ".join("%s %s" % (count(n), setup_words(k))
                                for k, n in sorted(tally.items(), key=lambda kv: -kv[1])) + "."
    return head


def _entry(d):
    sym = d.get("symbol", "?")
    status = str(d.get("status", "unknown")).upper().replace("-", " ")
    orr = d.get("opening_range") if isinstance(d.get("opening_range"), dict) else {}
    rng = None
    if _f(orr.get("low")) is not None and _f(orr.get("high")) is not None:
        rng = "%s to %s" % (rs(orr["low"]), rs(orr["high"]))
    if status == "TRIGGERED":
        parts = ["%s %s at %s at %s" % (sym, status, d.get("time", "?"), rs(d.get("price")))]
        if rng and _f(d.get("price")) and _f(orr.get("high")):
            parts.append("%.2f %% over the opening range %s" % ((_f(d["price"]) / _f(orr["high"]) - 1) * 100, rng))
        elif rng:
            parts.append("opening range " + rng)
        return "%s (%s)." % (", ".join(parts), setup_words(d.get("setup")))
    line = "%s %s: %s." % (sym, status, d.get("reason") or "no reason given")
    return line + (" Opening range %s." % rng if rng else "")


def _plan(d):
    return ("%s: entry %s at %s, stop %s (%s), target %s (%s), risk %s a share, reward:risk %s, flat by %s."
            % (d.get("symbol", "?"), rs(d.get("entry")), d.get("entry_time") or "?", rs(d.get("stop")),
               d.get("stop_label") or d.get("stop_rule") or "?", rs(d.get("target")),
               d.get("target_label") or "?", rs(d.get("risk_per_share")),
               "%.1f" % _f(d.get("reward_risk")) if _f(d.get("reward_risk")) is not None else "?",
               d.get("flat_by") or "15:15"))


def _timemachine(d):
    mc = d.get("mc") if isinstance(d.get("mc"), dict) else {}
    verdict = d.get("verdict") or "No verdict yet."
    if not mc:
        return verdict
    avg = _f(mc.get("avg_R"))
    return ("%s Target first %s, stop first %s, neither by the flat-by %s, average %s R over %s replays."
            % (verdict, pc(mc.get("p_target")), pc(mc.get("p_stop")), pc(mc.get("p_neither")),
               "%.2f" % avg if avg is not None else "?", count(mc.get("replays"))))


def _orders(d):
    orders = d.get("orders") if isinstance(d.get("orders"), list) else []
    mode = "Paper." if d.get("paper", True) else "LIVE."
    if not orders:
        return "%s No proposed orders." % mode
    parts = []
    for o in orders:
        if not isinstance(o, dict):
            continue
        sym = o.get("symbol", "?")
        if o.get("refusal"):
            parts.append("%s refused: %s" % (sym, o["refusal"]))
            continue
        unit = "lots" if o.get("lots") else "shares"
        parts.append("%s, %s %s at %s (%s), stop %s, target %s, max loss %s at the stop with costs, decided by %s"
                     % (sym, count(o.get("lots") or o.get("qty")), unit, rs(o.get("entry")),
                        o.get("order_type") or "market", rs(o.get("stop")), rs(o.get("target")),
                        rs(o.get("max_loss")), o.get("bound_by") or "?"))
    return "%s %s: %s." % (mode, plural(len(orders), "proposed order"), "; ".join(parts) or "nothing readable")


def _risk(d):
    results = d.get("results") if isinstance(d.get("results"), list) else []
    head = "%s IST: %s PASS, %s BLOCK." % (d.get("now_ist", "?"), count(d.get("pass", 0)), count(d.get("block", 0)))
    parts = []
    for r in results:
        if not isinstance(r, dict):
            continue
        why = "; ".join(str(x) for x in _list(r.get("reasons"))) if r.get("verdict") == "BLOCK" else ""
        parts.append("%s %s%s" % (r.get("symbol", "?"), r.get("verdict", "?"), (": " + why) if why else ""))
    return head + (" " + ". ".join(parts) + "." if parts else "")


def _broker(d):
    rows = d.get("orders") if isinstance(d.get("orders"), list) else []
    rows = [r for r in rows if isinstance(r, dict)]
    n = {k: sum(1 for r in rows if r.get("status") == k) for k in ("placed", "denied", "failed")}
    line = "%s logged: %s placed, %s denied, %s failed." % (plural(len(rows), "order"), n["placed"], n["denied"],
                                                             n["failed"])
    risked = sum(_f(r.get("max_loss")) or 0 for r in rows if r.get("status") == "placed")
    if risked:
        line += " Max loss across what was placed: %s." % rs(risked)
    return line


def _portfolio(d):
    pos = d.get("positions") if isinstance(d.get("positions"), list) else []
    pos = [p for p in pos if isinstance(p, dict)]
    cash = "Cash %s" % rs(d.get("cash"), paise=None)
    if not pos:
        return cash + ", no open positions."
    held = ", ".join("%s %s shares (cost %s)" % (p.get("ticker", "?"), count(p.get("shares")),
                                                 rs(sum(_f(l.get("cost")) or 0 for l in _list(p.get("lots"))
                                                        if isinstance(l, dict))))
                     for p in pos)
    return "%s. %s: %s." % (cash, plural(len(pos), "open position"), held)


def _prices(d):
    prices = d.get("prices") if isinstance(d.get("prices"), dict) else {}
    detail = d.get("detail") if isinstance(d.get("detail"), dict) else {}
    if not prices:
        return "No quotes yet."
    parts = []
    for s in sorted(prices):
        t = detail.get(s, {}).get("time") if isinstance(detail.get(s), dict) else None
        parts.append("%s %s%s" % (s, rs(prices[s]), (" (%s)" % t) if t else ""))
    return "%s as of %s: %s. Delayed; the broker's price is the one that fills." % (
        plural(len(prices), "quote"), ist(d.get("as_of")), ", ".join(parts))


def _alerts(d):
    rules = d.get("rules") if isinstance(d.get("rules"), list) else []
    rules = [r for r in rules if isinstance(r, dict)]
    if not rules:
        return "No alert rules."
    parts = []
    for r in rules:
        typ = str(r.get("type", "?")).replace("_", " ")
        at = rs(r["price"]) if r.get("price") is not None else (r.get("at") or
                                                                 ("%s %%" % r["pct"] if r.get("pct") is not None else ""))
        parts.append(" ".join(x for x in (r.get("symbol"), typ, ("at " + str(at)) if at else "") if x))
    return "%s: %s." % (plural(len(rules), "alert rule"), "; ".join(parts))


def _config(d):
    mode = "Paper trading on." if d.get("paper", True) else "LIVE TRADING: paper is off."
    return ("%s Budget %s, max loss per trade %s, daily loss limit %s, up to %s trades a day, entries %s to %s, "
            "flat by %s, broker %s, MIS leverage %sx." % (
                mode, rs(d.get("budget"), paise=None), rs(d.get("max_loss_per_trade_inr"), paise=None),
                rs(d.get("max_daily_loss_inr"), paise=None), count(d.get("max_trades_per_day")),
                d.get("no_entries_before") or "?", d.get("no_entries_after") or "?", d.get("flat_by") or "?",
                d.get("broker") or "zerodha", d.get("mis_leverage", 1)))


SUMMARIES = {"watchlist": _watchlist, "entry": _entry, "plan": _plan, "timemachine": _timemachine,
             "orders": _orders, "risk": _risk, "broker": _broker, "portfolio": _portfolio,
             "prices": _prices, "alerts": _alerts, "config": _config}


def summarize(name, doc, today=None):
    """One plain-English line for a state file. Never raises: a strange file gets a strange-file line.
    today is accepted for symmetry with snapshot; staleness is snapshot's job, so the line itself ignores it."""
    if not isinstance(doc, dict):
        return "unexpected shape: expected a JSON object, found %s." % type(doc).__name__
    fn = SUMMARIES.get(name)
    if fn is None:
        return "no summary for %s." % name
    try:
        return fn(doc)
    except Exception as e:  # a reader must not fall over on one odd file
        return "could not read this file's numbers (%s: %s)." % (type(e).__name__, e)


def file_date(name, doc):
    """The trading day a file is about, or None for files that are not about one day."""
    if not isinstance(doc, dict):
        return None
    if name in ("entry", "plan", "risk"):
        d = doc.get("date")
    elif name == "watchlist":
        d = str(doc.get("as_of") or "")[:10]
    elif name == "timemachine":
        d = (doc.get("plan") or {}).get("date") if isinstance(doc.get("plan"), dict) else None
    elif name == "orders":
        rows = doc.get("orders") if isinstance(doc.get("orders"), list) else []
        d = rows[0].get("date") if rows and isinstance(rows[0], dict) else None
    else:
        d = None
    try:
        return datetime.date.fromisoformat(str(d)).isoformat() if d else None
    except ValueError:
        return None


# ---------------------------------------------------------------- snapshot

def snapshot(trader_dir, today=None):
    """Everything the page shows, in one dict. Reads only."""
    today = today or today_ist()
    files = {}
    for key, rel, writer in FILES:
        path = os.path.join(trader_dir, rel)
        entry = {"path": rel, "writer": writer, "exists": False, "updated": None, "error": None,
                 "stale": False, "date": None, "doc": None, "summary": ""}
        if not os.path.isfile(path):
            entry["summary"] = "not written yet: %s." % writer
            files[key] = entry
            continue
        entry["exists"] = True
        try:
            entry["updated"] = datetime.datetime.fromtimestamp(
                os.path.getmtime(path), india.IST).strftime("%Y-%m-%d %H:%M:%S IST")
            with open(path, encoding="utf-8") as fh:
                doc = json.load(fh)
        except (OSError, ValueError) as e:
            entry["error"] = str(e)
            entry["summary"] = "unreadable (not valid JSON): %s" % e
            files[key] = entry
            continue
        doc = clean(doc)
        entry["doc"] = doc
        entry["date"] = file_date(key, doc)
        entry["stale"] = bool(entry["date"] and entry["date"] != today)
        line = summarize(key, doc, today)
        if entry["stale"]:
            line = "From %s, not today. %s" % (entry["date"], line)
        entry["summary"] = line
        files[key] = entry
    cfg = files["config"]["doc"] if isinstance(files["config"]["doc"], dict) else None
    return {"as_of": datetime.datetime.now(india.IST).strftime("%Y-%m-%d %H:%M:%S IST"), "today": today,
            "trader_dir": os.path.abspath(trader_dir), "paper": (cfg.get("paper", True) if cfg else None),
            "order": [k for k, _, _ in FILES], "note": NOTE, "files": files}


# ---------------------------------------------------------------- the allowlist

def _p(name, kind, required, default, flag, label, **extra):
    spec = {"name": name, "kind": kind, "required": required, "default": default, "flag": flag, "label": label}
    spec.update(extra)
    return spec


def _cmd(label, group, tool, base, params, writes, about):
    return {"label": label, "group": group, "tool": tool, "base": base, "params": params, "writes": writes,
            "about": about}


SCAN, NEWS, ENTRY = "bharat-scanner/scan.py", "bharat-news/news.py", "bharat-entry/entry.py"
EXIT, ALERTS = "bharat-exit/exit.py", "bharat-alerts/alerts.py"

# No bharat-broker entry, ever: nothing here places, approves, declines or records an order.
COMMANDS = collections.OrderedDict([
    ("scanner.universe", _cmd("Refresh universe", "Scan", SCAN, ["universe"], [], "trader/universe.txt",
                              "Download NSE's equity list.")),
    ("scanner.daily", _cmd("Daily scan", "Scan", SCAN, ["daily"], [
        _p("symbols", "symbols", False, None, "--symbols", "Symbols (blank: whole universe)", join=True),
        _p("limit", "int", False, None, "--limit", "First N symbols", min=1, max=5000)],
        "trader/watchlist.json", "Setups from daily closes.")),
    ("scanner.orb", _cmd("Opening-range scan", "Scan", SCAN, ["orb"], [
        _p("at", "hhmm", False, None, "--at", "Cut the clock at (HH:MM)"),
        _p("from_watchlist", "flag", False, False, "--watchlist", "Only the current watchlist",
           value="trader/watchlist.json")],
        "trader/watchlist.json", "Opening-range breakouts so far today.")),
    ("news.check", _cmd("News check", "News", NEWS, [], [
        _p("tickers", "symbols", False, None, "--tickers", "Symbols (blank: watchlist, plan, portfolio)"),
        _p("hours", "int", False, 48, "--hours", "Hours back", min=1, max=168)],
        "trader/state/news.json", "Recent headlines and filings for your symbols.")),
    ("entry.check", _cmd("Check entry", "Entry", ENTRY, ["check"], [
        _p("symbol", "symbol", True, None, None, "Symbol"),
        _p("setup", "choice", False, "orb", "--setup", "Setup", choices=["orb", "level"]),
        _p("level", "price", False, None, "--level", "Level (setup level)")],
        "trader/entry.json", "Whether the setup has triggered right now.")),
    ("entry.watchlist", _cmd("Check watchlist", "Entry", ENTRY, ["watchlist"], [], None,
                             "Entry status of every watchlist symbol.")),
    ("exit.plan", _cmd("Plan stop and target", "Exit", EXIT, ["plan"], [
        _p("stop", "stop_rule", False, "or-mid", "--stop", "Stop"),
        _p("target", "target_rule", False, "2R", "--target", "Target")],
        "trader/plan.json", "Set the stop and target from the entry.")),
    ("exit.show", _cmd("Show plan", "Exit", EXIT, ["show"], [], None, "Print the current plan.")),
    ("timemachine.run", _cmd("Replay the plan", "Replay", "bharat-timemachine/timemachine.py", ["run", "--write"], [
        _p("replays", "int", False, 10000, "--replays", "Replays", min=1000, max=50000)],
        "trader/timemachine.json", "Simulated sessions plus the history.")),
    ("budget.size", _cmd("Size the order", "Size", "bharat-budget/size.py", ["--write"], [],
                         "trader/orders.json", "Quantity from your budget and loss limits (a proposal only).")),
    ("risk.check", _cmd("Check the rules", "Risk", "bharat-risk/check.py", [], [], "trader/state/risk.json",
                        "PASS or BLOCK against your limits.")),
    ("alerts.from_plan", _cmd("Alerts from plan", "Alerts", ALERTS, ["add", "--from-plan"], [],
                              "trader/alerts.json", "Stop, target and flat-by alerts.")),
    ("alerts.check", _cmd("Check alerts", "Alerts", ALERTS, ["check"], [],
                          "trader/state/alerts.json and trader/prices.json", "Ring every rule that hit.")),
    ("alerts.quote", _cmd("Quote", "Alerts", ALERTS, ["quote"], [
        _p("symbols", "symbols", True, None, None, "Symbols")],
        "trader/prices.json", "Latest delayed quotes.")),
    ("alerts.clock", _cmd("Is NSE open?", "Alerts", ALERTS, ["clock"], [], None, "The market clock.")),
    ("analyst.results", _cmd("Results", "Research", "bharat-analyst/results.py", [], [
        _p("symbol", "symbol", True, None, None, "Symbol"),
        _p("quarters", "int", False, 5, "--quarters", "Quarters", min=1, max=12)],
        None, "Quarterly results for one company.")),
    ("insider.new", _cmd("New filings", "Research", "bharat-insider/insider.py", ["new"], [],
                         "trader/state/insider.json", "Filings new since the last run.")),
    ("insider.flows", _cmd("FII/DII flows", "Research", "bharat-insider/insider.py", ["flows"], [], None,
                           "The latest day's cash-market flows.")),
])

# fixed args added after the user's values; --write is always last so no value can become its path
ALWAYS = {"scanner.daily": ["--show", "30"], "scanner.orb": ["--show", "30"], "entry.check": ["--write"],
          "exit.plan": ["--write"], "alerts.quote": ["--write"]}

JOB_TIMEOUT = 1200          # seconds; read when a job starts
MAX_LINES = 5000            # per job, the "earlier output dropped" marker included
DROP_MARK = "... earlier output dropped ..."
MAX_JOBS = 20
MAX_LINE_CHARS = 4000
MAX_BODY = 65536

_SYMBOL = re.compile(r"[A-Z0-9][A-Z0-9&.\-]{0,19}")
_HHMM = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
_PRICE = re.compile(r"[0-9]{1,7}(?:\.[0-9]{1,2})?")
_SMALL = r"[0-9]{1,4}(?:\.[0-9])?"
_STOP = re.compile(r"or-mid|or-low|price:(?P<price>%s)|pct:(?P<pct>%s)|atr:(?P<atr>%s)"
                   % (_PRICE.pattern, _SMALL, _SMALL))
_TARGET = re.compile(r"1R|1\.5R|2R|3R|price:(?P<price>%s)" % _PRICE.pattern)
_INT = re.compile(r"[0-9]{1,9}")
_FLAGS = {"true": True, "1": True, "on": True, "false": False, "0": False, "off": False}


def _bad(name, why):
    return ValueError("%s: %s" % (name, why))


def _positive(text):
    try:
        return float(text) > 0
    except ValueError:
        return False


def _symbol(name, v):
    if not isinstance(v, str):
        raise _bad(name, "must be a symbol such as RELIANCE")
    s = v.strip().upper()
    if not _SYMBOL.fullmatch(s):
        raise _bad(name, "%r is not a symbol (letters, digits, & . - only, up to 20, not starting with -)" % v)
    return s


def _symbols(name, v):
    if isinstance(v, str):
        parts = re.split(r"[,\s]+", v)
    elif isinstance(v, list):
        parts = []
        for item in v:
            if not isinstance(item, str):
                raise _bad(name, "must be a list of symbols")
            parts.extend(re.split(r"[,\s]+", item))
    else:
        raise _bad(name, "must be symbols separated by commas or spaces")
    parts = [x for x in parts if x]
    if len(parts) > 50:
        raise _bad(name, "at most 50 symbols")
    return [_symbol(name, x) for x in parts]


def _int(name, v, spec):
    if isinstance(v, bool):
        raise _bad(name, "must be a whole number")
    if isinstance(v, int):
        n = v
    elif isinstance(v, str) and _INT.fullmatch(v.strip()):
        n = int(v.strip())
    else:
        raise _bad(name, "must be a whole number")
    if n < spec["min"] or n > spec["max"]:
        raise _bad(name, "must be between %d and %d" % (spec["min"], spec["max"]))
    return str(n)


def _value(spec, v):
    """The validated text of one non-flag value, or None when a symbol list came out empty."""
    name, kind = spec["name"], spec["kind"]
    if kind == "symbol":
        return _symbol(name, v)
    if kind == "symbols":
        return _symbols(name, v) or None
    if kind == "hhmm":
        if not isinstance(v, str) or not _HHMM.fullmatch(v):
            raise _bad(name, "must be a time like 09:30")
        return v
    if kind == "int":
        return _int(name, v, spec)
    if kind == "choice":
        s = v.strip() if isinstance(v, str) else None
        if s not in spec["choices"]:
            raise _bad(name, "must be one of %s" % ", ".join(spec["choices"]))
        return s
    if kind == "price":
        s = str(v).strip() if isinstance(v, (str, int, float)) and not isinstance(v, bool) else ""
        if not _PRICE.fullmatch(s) or not _positive(s):
            raise _bad(name, "must be a price above zero with at most 2 decimals")
        return s
    if kind in ("stop_rule", "target_rule"):
        s = v.strip() if isinstance(v, str) else ""
        m = (_STOP if kind == "stop_rule" else _TARGET).fullmatch(s)
        if not m or any(x is not None and not _positive(x) for x in m.groupdict().values()):
            raise _bad(name, "not an accepted %s" % ("stop (or-mid, or-low, price:N, pct:N, atr:N)"
                                                      if kind == "stop_rule" else
                                                      "target (1R, 1.5R, 2R, 3R, price:N)"))
        return s
    raise _bad(name, "has an unknown kind")


def _flag(name, v):
    if isinstance(v, bool):
        return v
    if isinstance(v, str) and v.strip().lower() in _FLAGS:
        return _FLAGS[v.strip().lower()]
    raise _bad(name, "must be true or false")


def build_argv(cmd_id, params, commands=None):
    """The argument list for one allowlisted command: base, then each param in its listed order (defaults
    written out), then the always-added args. Pure. A ValueError names the parameter that is wrong."""
    cmds = COMMANDS if commands is None else commands
    spec = cmds.get(cmd_id) if isinstance(cmd_id, str) else None
    if spec is None:
        raise ValueError("unknown command %r" % (cmd_id,))
    if not isinstance(params, dict):
        raise ValueError("params must be an object")
    known = [p["name"] for p in spec["params"]]
    for key in params:
        if key not in known:
            raise _bad(str(key), "is not a parameter of %s" % cmd_id)
    argv = list(spec["base"])
    for p in spec["params"]:
        name = p["name"]
        v = params.get(name)
        if v is None:
            v = p["default"]
        if p["kind"] == "flag":
            if _flag(name, v if v is not None else False) and p["flag"]:
                argv.extend([p["flag"]] + ([p["value"]] if "value" in p else []))
            continue
        text = None if v is None else _value(p, v)
        if text is None:
            if p["required"]:
                raise _bad(name, "is required")
            continue
        if p["kind"] == "symbols":
            if p["flag"]:
                argv.extend([p["flag"]] + ([",".join(text)] if p.get("join") else text))
            else:
                argv.extend(text)
        elif p["flag"]:
            argv.extend([p["flag"], text])
        else:
            argv.append(text)
    if cmds is COMMANDS:
        argv.extend(ALWAYS.get(cmd_id, []))
    return argv


def command_line(cmd_id, spec):
    return " ".join(["python3", spec["tool"]] + list(spec["base"]))


def commands_doc(commands):
    out = []
    for cid, spec in commands.items():
        item = dict(spec)
        item.update({"id": cid, "command": command_line(cid, spec),
                     "always": list(ALWAYS.get(cid, [])) if commands is COMMANDS else []})
        out.append(item)
    return {"commands": out}


# ---------------------------------------------------------------- jobs

def _stamp():
    return datetime.datetime.now(india.IST).strftime("%Y-%m-%d %H:%M:%S IST")


class Busy(Exception):
    def __init__(self, job):
        Exception.__init__(self, "a job is already running")
        self.job = job


class Job(object):
    def __init__(self, cmd_id, spec, argv):
        self.id = secrets.token_hex(4)
        self.command, self.label, self.argv = cmd_id, spec["label"], argv
        self.started, self.ended = _stamp(), None
        self.status, self.exit_code = "running", None
        self.kept, self.dropped = [], 0      # kept lines; how many early lines were dropped
        self.proc = None
        self.stop_flag = False


class Jobs(object):
    """The jobs of one server: at most one running, the newest MAX_JOBS remembered, all in memory."""

    def __init__(self, cwd=None):
        self.lock = threading.Lock()
        self.jobs = collections.OrderedDict()
        self.cwd = cwd or ROOT      # the tools read and write "trader/..." relative to this

    def stop_all(self):
        """Server going away: no job may outlive it and keep writing trader/ files."""
        with self.lock:
            running = [j for j in self.jobs.values() if j.status == "running" and j.proc is not None]
        for j in running:
            j.stop_flag = True
            self._signal(j.proc, getattr(signal, "SIGKILL", signal.SIGTERM))

    def _running(self):
        for j in self.jobs.values():
            if j.status == "running":
                return j
        return None

    @staticmethod
    def _head(j):
        return {"id": j.id, "command": j.command, "label": j.label, "argv": list(j.argv), "started": j.started,
                "ended": j.ended, "status": j.status, "exit_code": j.exit_code}

    def head(self, j):
        with self.lock:
            return self._head(j)

    def start(self, cmd_id, params, commands=None):
        cmds = COMMANDS if commands is None else commands
        argv = build_argv(cmd_id, params, cmds)          # nothing runs unless this passes
        spec = cmds[cmd_id]
        timeout = JOB_TIMEOUT
        with self.lock:
            running = self._running()
            if running is not None:
                raise Busy(self._head(running))
            job = Job(cmd_id, spec, argv)
            self.jobs[job.id] = job
            while len(self.jobs) > MAX_JOBS:
                self.jobs.popitem(last=False)
            kw = {"start_new_session": True} if os.name == "posix" else {}
            env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
            try:
                job.proc = subprocess.Popen([sys.executable, os.path.join(ROOT, spec["tool"])] + argv, cwd=self.cwd,
                                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                            stderr=subprocess.STDOUT, env=env, **kw)
            except OSError as e:
                job.kept.append("could not start: %s" % e)
                job.status, job.ended = "failed", _stamp()
                return self._head(job)
            head = self._head(job)
        threading.Thread(target=self._supervise, args=(job, timeout), daemon=True).start()
        return head

    def _add(self, job, line):
        with self.lock:
            job.kept.append(line)
            if len(job.kept) > (MAX_LINES if job.dropped == 0 else MAX_LINES - 1):
                n = len(job.kept) - (MAX_LINES - 1)      # room for the marker line
                del job.kept[:n]
                job.dropped += n

    def _read(self, job):
        for raw in iter(lambda: job.proc.stdout.readline(MAX_LINE_CHARS * 4), b""):
            self._add(job, raw.decode("utf-8", "replace").rstrip("\r\n")[:MAX_LINE_CHARS])

    @staticmethod
    def _signal(proc, sig):
        try:
            if os.name == "posix":
                os.killpg(proc.pid, sig)
            elif sig == signal.SIGTERM:
                proc.terminate()
            else:
                proc.kill()
        except (OSError, ValueError):
            pass

    def _supervise(self, job, timeout):
        proc = job.proc
        reader = threading.Thread(target=self._read, args=(job,), daemon=True)
        reader.start()
        kill = getattr(signal, "SIGKILL", signal.SIGTERM)
        deadline, term_at, timed_out = time.monotonic() + timeout, None, False
        while True:
            try:
                code = proc.wait(timeout=0.1)
                break
            except subprocess.TimeoutExpired:
                pass
            now = time.monotonic()
            if term_at is None and (job.stop_flag or now > deadline):
                timed_out = not job.stop_flag
                self._signal(proc, signal.SIGTERM)
                term_at = now
            elif term_at is not None and now > term_at + 3:
                self._signal(proc, kill)
        if term_at is not None:
            self._signal(proc, kill)       # anything a signalled tool left running in its group
        reader.join(5)
        with self.lock:
            job.exit_code = code
            job.ended = _stamp()
            job.status = ("stopped" if job.stop_flag else "timed out" if timed_out
                          else "done" if code == 0 else "failed")
        try:
            proc.stdout.close()
        except (OSError, ValueError):
            pass

    def listing(self):
        with self.lock:
            running = self._running()
            return {"running": self._head(running) if running else None,
                    "jobs": [self._head(j) for j in reversed(list(self.jobs.values()))]}

    def detail(self, job_id, start):
        """The job with its lines whose absolute index is at least start, or None if unknown."""
        with self.lock:
            j = self.jobs.get(job_id)
            if j is None:
                return None
            out = self._head(j)
            if j.dropped and start <= j.dropped:
                lines = [DROP_MARK] + list(j.kept)
            else:
                lines = j.kept[max(0, start - j.dropped):]
            out.update({"lines": lines, "next": j.dropped + len(j.kept), "dropped": j.dropped})
            return out

    def stop(self, job_id):
        """(status code, body): 200 with the job, 404 unknown, 409 already ended."""
        with self.lock:
            j = self.jobs.get(job_id)
            if j is None:
                return 404, {"error": "no such job"}
            if j.status != "running":
                return 409, {"error": "that job has already ended", "job": self._head(j)}
            j.stop_flag = True
            return 200, {"job": self._head(j)}


_default_jobs = Jobs()


def start_job(cmd_id, params, commands=None, jobs=None):
    """Validate, then run one command as a subprocess; returns the job (without lines).
    ValueError for a bad id or value; Busy if a job is already running."""
    return (jobs or _default_jobs).start(cmd_id, params, commands)


# ---------------------------------------------------------------- server

class DashboardHandler(http.server.BaseHTTPRequestHandler):
    trader_dir = "trader"
    quiet = True
    commands = COMMANDS
    jobs = None
    token = ""

    def _send(self, code, ctype, body):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code, doc):
        self._send(code, "application/json; charset=utf-8", json.dumps(doc, allow_nan=False).encode("utf-8"))

    def _text(self, code, text):
        self._send(code, "text/plain; charset=utf-8", text.encode("utf-8"))

    def _local(self):
        """Only a page served from this machine may read the state: a Host header from anywhere else
        (DNS rebinding points a public name at 127.0.0.1) is refused."""
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
        return host in ("127.0.0.1", "localhost", "::1")

    def _token_ok(self):
        sent = (self.headers.get("X-Dashboard-Token") or "").encode("utf-8")
        return hmac.compare_digest(sent, self.token.encode("utf-8"))

    def _page(self):
        with open(HTML_PATH, encoding="utf-8") as fh:
            return fh.read().replace("__DASHBOARD_TOKEN__", self.token).encode("utf-8")

    def do_GET(self):
        parts = urllib.parse.urlsplit(self.path)
        path = parts.path
        if not self._local():
            return self._text(403, "refused: the dashboard answers localhost only\n")
        if path in ("/", "/index.html"):
            return self._send(200, "text/html; charset=utf-8", self._page())
        if path == "/api/state":
            state = snapshot(self.trader_dir)
            state["jobs_cwd"] = self.jobs.cwd
            if os.path.basename(os.path.abspath(self.trader_dir)) != "trader":
                state["warning"] = ("the Run buttons write to %s, not to %s: the tools only know a folder named "
                                    "trader beside them" % (os.path.join(self.jobs.cwd, "trader"), self.trader_dir))
            body = json.dumps(state, allow_nan=False).encode("utf-8")
            return self._send(200, "application/json; charset=utf-8", body)
        if path == "/api/commands":
            return self._json(200, commands_doc(self.commands))
        if path == "/api/jobs":
            return self._json(200, self.jobs.listing())
        m = re.fullmatch(r"/api/jobs/([0-9a-f]{1,32})", path)
        if m:
            start = urllib.parse.parse_qs(parts.query).get("from", ["0"])[0]
            if not _INT.fullmatch(start):
                return self._json(400, {"error": "from must be a whole number, 0 or more"})
            doc = self.jobs.detail(m.group(1), int(start))
            return self._json(200, doc) if doc else self._json(404, {"error": "no such job"})
        self._text(404, "not found: no such page\n")

    def _read_body(self):
        """The request body, always read in full (up to a cap) so a refusal never leaves bytes unread."""
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0 or n > MAX_BODY:
            self.close_connection = True
            return None
        return self.rfile.read(n) if n else b""

    def do_POST(self):
        path = urllib.parse.urlsplit(self.path).path
        body = self._read_body()
        if not self._local():
            return self._text(403, "refused: the dashboard answers localhost only\n")
        stop = re.fullmatch(r"/api/jobs/([0-9a-f]{1,32})/stop", path)
        if path != "/api/run" and not stop:
            return self._text(405, "not a dashboard action: the dashboard only runs its own commands\n")
        if not self._token_ok():     # before the body is looked at
            return self._text(403, "refused: missing or wrong X-Dashboard-Token\n")
        if stop:
            code, doc = self.jobs.stop(stop.group(1))
            return self._json(code, doc)
        if body is None:
            return self._json(400, {"error": "the request body is too large"})
        try:
            req = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            return self._json(400, {"error": "the body must be a JSON object"})
        if not isinstance(req, dict):
            return self._json(400, {"error": "the body must be a JSON object"})
        cmd_id, params = req.get("id"), req.get("params")
        if not isinstance(cmd_id, str):
            return self._json(400, {"error": "id must be a command id"})
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return self._json(400, {"error": "params must be an object"})
        try:
            job = start_job(cmd_id, params, self.commands, self.jobs)
        except ValueError as e:
            return self._json(400, {"error": str(e)})
        except Busy as e:
            return self._json(409, {"error": "a job is already running: wait or stop it", "job": e.job})
        self._json(200, {"job": job})

    def _refuse(self):
        self._read_body()
        self._text(405, "not a dashboard action: the dashboard only runs its own commands\n")

    do_PUT = do_DELETE = do_PATCH = _refuse

    def log_message(self, fmt, *args):
        if not self.quiet:
            http.server.BaseHTTPRequestHandler.log_message(self, fmt, *args)


def serve(trader_dir, port=DEFAULT_PORT, quiet=True, commands=None):
    """A loopback-only server reading trader_dir. Call serve_forever() on it (or run it in a thread).
    Its jobs and its token belong to this server alone."""
    handler = type("Handler", (DashboardHandler,), {
        "trader_dir": trader_dir, "quiet": quiet, "commands": COMMANDS if commands is None else commands,
        "jobs": Jobs(cwd=os.path.dirname(os.path.abspath(trader_dir))), "token": secrets.token_urlsafe(32)})

    class Server(http.server.ThreadingHTTPServer):
        def server_close(self):
            handler.jobs.stop_all()
            http.server.ThreadingHTTPServer.server_close(self)

    return Server((HOST, port), handler)


def _term(signum, frame):
    """SIGTERM (pkill, systemd) becomes the same clean stop as Ctrl-C, so a running job is killed too."""
    raise KeyboardInterrupt


def install_term_handler():
    signal.signal(signal.SIGTERM, _term)
    return _term


def main(argv=None):
    p = argparse.ArgumentParser(description="A local browser dashboard for the trader/ folder.")
    p.add_argument("--trader", default="trader", help="the trader folder (default: ./trader)")
    p.add_argument("--port", type=int, default=DEFAULT_PORT)
    p.add_argument("--verbose", action="store_true", help="log each request")
    a = p.parse_args(argv)
    srv = serve(a.trader, a.port, quiet=not a.verbose)
    install_term_handler()
    print("Trader dashboard: http://%s:%d  reading %s  (Ctrl-C to stop)"
          % (HOST, srv.server_address[1], os.path.abspath(a.trader)))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        srv.server_close()     # also kills a running job: nothing outlives the server
    return 0


if __name__ == "__main__":
    sys.exit(main())
