# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Eleven Claude skills (`bharat-*/`) for intraday trading on NSE, the India port of
the Day Trader skill. Each skill folder is self-contained: a `SKILL.md`, one
standard-library Python tool, and its own copy of `india.py`. No pip
dependencies, no API keys. Python 3.8 is the floor (the README promises it).

## Commands

```bash
python3 -m unittest discover -s tests -v          # whole suite, offline, ~20 s (run from repo root;
                                                  # tests/test_X.py imports _load, so plain tests.test_X fails)
python3 -m unittest discover -s tests -p test_entry.py -v        # one skill's tests
python3 -m unittest discover -s tests -p test_entry.py -k name_part  # one test (3.7+ -k)
python3 tools/sync_india.py                       # copy india/india.py into every bharat-*/india.py
python3 tools/probe.py [--p2|--p3]                # dev only: refetch raw fixtures into tests/fixtures/p*/
python3 tools/dashboard.py [--port 8765]          # browser dashboard: shows trader/*.json, runs the tools from buttons
                                                  # (allowlist in COMMANDS; never bharat-broker), loopback only
```

Tools run from the project root and read/write a local `trader/` folder
(gitignored), e.g. `python3 bharat-entry/entry.py check RELIANCE --setup orb`.
The README's "The tools" section lists one line per tool.

## Architecture

**Pipeline, joined by JSON files in `trader/`.** Each tool reads what the one
before wrote and writes one file for the next:

```
scanner -> news -> entry -> exit -> timemachine -> budget -> risk -> broker
watchlist.json  entry.json  plan.json  orders.json  portfolio.json
alerts: reads plan.json         analyst / insider: standalone, keep their own state files
```

`trader/config.json` (shape in `bharat-budget/config.example.json`) holds the
account, limits and `paper`/`allow_fno` flags; `bharat-budget`, `bharat-risk`
and `bharat-broker` read it.

**`india/india.py` is the master shared module.** It owns the IST clock,
NSE hours (9:15 open, 15:15 flat-by, 15:20 MIS square-off), holidays by
year, Yahoo symbol mapping, Zerodha charge rates and cost maths, the Rs 0.05
tick, price bands, F&O bhavcopy parsing, option symbol parsing and
Black-76 pricing, `nse_get` (cookie-warmed NSE fetch) and the atomic
`write_json` / `read_state` helpers every tool writes through. Edit it only
in `india/`, then run `tools/sync_india.py`; `tests/test_repo.py` fails if any
skill's copy differs byte for byte.

**Tests load tools by path.** Folder names have hyphens, so `tests/_load.py`
`load("bharat-entry", "entry")` imports a tool and points `import india` at
that folder's copy. Tests are offline: they overwrite the loaded module's fetch
and sleep attributes (named per tool: `_open_url`, `http_get`, `_sleep`,
`SLEEP`) and feed fixtures from
`tests/fixtures/<skill>/` and `tests/fixtures/p0|p2|p3/` (raw responses cut
from real data, kept as published). `tests/example_values.py` pins the
README's worked example (RELIANCE, 2026-10-19); `test_repo.py` checks every
number appears in the README.

**`tests/test_repo.py` enforces repo-wide rules.** Read it before touching
structure or docs: exactly eleven skill folders; frontmatter name and
description per `SKILL.md`; the safety block on every skill on the order
path; `.claude-plugin/plugin.json` and `marketplace.json` shape; README
install lines and example numbers; no em-dashes in any text file outside
fixtures; no Python 3.9+ syntax or modules in tools (no `zoneinfo`, `match`,
`list[...]`, `removeprefix`); paper trading and day-trading limits as the
shipped defaults.

## Conventions

- **Nothing places an order on its own.** `ticket.py` never talks to a
  broker; live orders go through the user's Kite MCP server after an
  explicit yes for that exact order plus Claude's Allow/Deny card. Keep that
  invariant in any change to budget, risk or broker.
- Long side only; options are bought, never written.
- Money is rounded to paise with `india.inr`; prices to the tick with
  `india.tick_round`; expiry dates come from the bhavcopy, never weekday rules.
- Every state file write goes through `india.write_json` (temp file, then
  rename); `tests/test_writes.py` checks an interrupted write keeps the old file.
- A state file of the wrong shape starts fresh rather than crashing.
- Prose style across code, docs and commits: plain words, no em-dashes;
  commit subjects read like `fix(bharat-entry): an unknown last session flags the bhavcopy`.
- Test-first is the house rule: write the failing test in `tests/test_<skill>.py`
  before the source change.
