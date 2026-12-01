# Notes desk: overview

The app does one job: **every night, take closing prices, value every note, and
write a report of what needs attention.** Everything else supports that. A
model value for every note, calibrated to each issuer's own estimate, comes
with it.
README.md has the full step-by-step guide, including getting and updating the
code from GitHub on Windows, Mac and Linux.
PRICING_WALKTHROUGH.md prices two real notes step by step, in plain language.

## How it works

```
  INPUTS (files)                   THE APP (Python + SQL)               OUTPUTS
  --------------                   ----------------------               -------
  real_notes/  the notes ────────► setup: loads the notes into the PostgreSQL database

  feeds/closes_DATE.csv ◄──── catch-up (the nightly timer), or nightly --fetch:
  (Yahoo closes)               downloads the closes, then runs each new night
                                     │
                                     ▼
                               the nightly job ──► values every note ──► reports/morning_DATE.txt
                               (cushion, calls,                          reports/notes_DATE.csv
                                coupons, events)
                                     │
                                     ▼
  feeds/rates_YEAR.csv ──────► pricing ─────────► a model value for every note
  feeds/vols_YEAR.csv
  real_notes/estimated_values.csv
                                     │
                     everything is stored in the database, which feeds:
                                     ├──► serve ──► the website (http://localhost:8000)
                                     └──► mcp   ──► an AI assistant (Claude) answering
                                                    questions about the book
```

## The folders

| Folder / file | What's in it | Do you edit it? |
|---|---|---|
| `real_notes/` | The 98 notes' terms from SEC filings (`notes.csv`), their check dates (`observation_dates.csv`), a template for adding notes, and two pricing inputs: each issuer's estimated value (`estimated_values.csv`) and dividend yields (`dividend_yields.csv`) | Notes only through `add-notes`; the pricing inputs by hand |
| `feeds/` | One price file per trading day since January 2, 2026 (`closes_DATE.csv`), the record of what was loaded; plus pricing inputs: Treasury rates (`rates_YEAR.csv`), VIX/VXN/RVX/VXD/VIX3M (`vols_YEAR.csv`), earlier closes (`history_YEAR.csv`), and any stock splits (`splits.csv`) | Only to fix a bad price, or to mark a split handled |
| `reports/` | The output: the morning report and the every-note CSV for each night | No, you read these |
| `export/` | A shareable copy of the website for one night (made by `export`) | No |
| `desk/` | The Python code, one file per command (`tools.py` and `mcp_server.py` are the AI assistant's tools) | No |
| `sql/` | Builds the database (the tables) and holds the nightly valuation logic | No |
| `tests/` | Checks the logic still works | No |
| `notes_desk.py` | The one file you run | No |
| `Dockerfile`, `compose.yaml`, `docker/` | Run everything, database included, with one command: `docker compose up --build`. `docker/systemd/` has the nightly timer for Linux | No |

## The commands

| Command | When |
|---|---|
| `setup` | Once, or to rebuild from scratch. It builds the database from `real_notes/`; then `backfill --no-download` reloads `feeds/`. |
| `catch-up` | Every weekday at 5 pm New York time (4 pm Central), run by the timer: every trading night since the last successful run, so missed nights and holidays take care of themselves. |
| `nightly DATE --fetch` | One night by hand: it gets the prices, values and prices the notes, and writes the reports. |
| `backfill START` | Downloads history and replays every night since START (e.g. `2026-01-01`), then checks each note's starting level against the close on its trade date. With `--no-download` it reruns every night from the files already in `feeds/` (after an update, or after `setup`). |
| `fetch-prices` / `price-template` | Get a night's prices on their own (downloaded, or a blank file to type in). |
| `add-notes FILE` | When new notes are bought. |
| `pricing-setup` | Once: downloads earlier prices, the Treasury rates and the volatility indexes, then calibrates and prices every night. After that, each nightly run prices itself. |
| `explain CUSIP` | Every number behind one note's model value, step by step: volatility, skew, each option, the calibration. |
| `price DATE` / `price --all` | Reprices one night or all of them (normally done by nightly). |
| `fetch-rates` / `fetch-vols` / `fetch-history` | Download one pricing input on its own (normally done by `pricing-setup` and each night). |
| `serve` | Opens the notes desk in your web browser at http://localhost:8000: dashboard, every note, one page per note, run history. |
| `mcp` | Lets an AI assistant (Claude Desktop, Claude Code) answer questions about the book, read-only. Add `--allow-runs` to let it run the nightly job too. Started by the assistant, not by you. |
| `export` | Saves the website for one night as plain HTML files in `export/`, to share. |
| `what-if` / `test` | To explore payouts or check the logic. They change nothing. |

Run `python3 notes_desk.py COMMAND -h` to see a command's options (for example,
`nightly -h` shows `--fetch`).

## The tables, in five groups

**1. Reference: who and what (rarely changes)**
- `indices`: the 16 underliers (SPX, NDX, RTY, the Dow, AAPL…)
- `issuers`: the banks (JPMorgan, Goldman…)
- `advisors` and `accounts`: who owns the notes (one example advisor and household for now)

**2. The notes and who owns them (changes when notes are added)**
- `notes`: each note's terms, such as type, start level, barrier, buffer, cap and coupon. This is the heart of the database.
- `observation_dates`: every coupon, call and final-valuation date for each note
- `holdings`: which account owns how much of which note

**3. Prices (one new set each night)**
- `market_data`: every close, for every underlier and date
- `feed_loads`: a record of each price file loaded

**4. Nightly results (written by the nightly job)**
- `note_daily_status`: each note's value each night, with cushion, distance to call and payout. **This is what the reports are built from.**
- `events`: every coupon, call and maturity check in the next 30 days with how it looks (likely call, coupon on track or at risk…), plus notes already below protection
- `concentration_breaches`: an advisor with too much money linked to one underlier
- `job_runs`: one row per run, saying whether it succeeded, failed or warned, and why

**5. Pricing (written after the nightly job; see README.md, "Model values")**
- `treasury_rates`: Treasury yields by maturity, each day
- `issuer_spreads`: each bank's spread over Treasuries, from its principal-protected notes
- `note_calibrations`: each note's spread and issuer-implied volatility, solved on its trade date to match the issuer's estimated value
- `index_vols`: VIX, VXN, RVX, VXD and VIX3M, each day
- `vol_fade`: how fast a volatility spike fades (the half-life, fitted to the VIX and VIX3M)
- `note_valuations`: each note's model value each night, with how it moves per 1% and per volatility point
- `pricing_input_files`: which rate, volatility and history files have been loaded

The first two groups describe what you own. The third is what the market did.
The fourth is what the job concluded, and the fifth what the notes are worth.

## How the notes are priced

Each night, every note gets a **model value**: what $1,000 of it is worth
today, before maturity. A note is a loan to the issuing bank with options built
into its payout, so its value is:

> **the average of what it might pay, across all the ways the underlier could
> move, discounted back to today at the Treasury rate plus a spread for the
> bank's risk**

1. **Imagine the possible futures.** How widely the underlier could move
   depends on its volatility: the option market's (VIX, VXN, RVX, VXD) for the
   four indexes, recent prices for single stocks.
2. **Apply the note's own rules** to each future: coupons, calls, buffer,
   barrier, cap.
3. **Average, then discount.** A dollar later is worth less than a dollar now.
4. **Match the bank's own numbers.** Each filing states the bank's estimated
   value on the trade date (e.g. $966.85 per $1,000). Each bank's spread is set
   from its notes that barely depend on volatility (principal-protected notes);
   then each other note is solved for the volatility that
   makes it match, and that gap to the market's volatility is kept. So the
   model agrees with the bank on day one, and moves each night the way the
   bank's own method would.

| Note type | Notes | Method | More volatility... |
|---|---|---|---|
| Buffered (2 with no buffer) | 50 | Exact: only the final price matters, so it's a bond plus calls and puts, each priced with Black–Scholes at its own strike's volatility | lowers the value |
| Principal-protected (1 a market-linked CD) | 22 | Exact formula: a bond plus a call (an insured deposit, for the CD) | raises the value |
| Income (coupons, calls) | 16 | Simulation: 20,000 possible paths, the rules applied on every check date, then averaged | lowers it, strongly |
| Dual directional | 3 | Exact formula | lowers the value |
| Trigger growth | 3 | Exact formula; simulation for the 2 with a call | lowers the value |
| Digital | 2 | Exact formula | lowers the value |
| Buffered with a call | 2 | Simulation, as above | lowers the value |

Each note also gets how its value moves per 1% move in the underlier and per
volatility point, and its page shows it as a bond plus options (README.md,
"Each note as a bond plus options"). PRICING_WALKTHROUGH.md works two real notes through from
start to finish. The website's **Pricing** page shows every input.

The market's volatility comes from VIX, VXN, RVX and VXD for the four indexes, and
from recent prices (recent weeks weighted most) for single stocks. A spike
fades back to the long-run level over the note's life, at a pace fitted to the
VIX against the 3-month VIX3M. Each option in a note is valued at its own
strike's volatility (the skew: protection against a fall costs more).

**Limits:** the skew line's slopes are conventions, with only its height
calibrated to each note; dividend yields are approximate. A model
value isn't a price a dealer would pay. README.md, "Model values", has the
details.

## The website (`serve`)

At http://localhost:8000. With Docker it's always running; without Docker,
start it with `python3 notes_desk.py serve` and leave that terminal open
(Ctrl+C stops it). It reads the database live, so it always shows the latest
run. Only your own computer can open it.

- **Dashboard:** one night at a glance. Prices to double-check, headline
  numbers (including the book's model value), the notes closest to losing
  principal, each underlier's close and exposure, and every check in the next
  30 days.
- **Notes:** every note in one table, with its model value. Filter by type or
  underlier, search, and click any column to sort.
- **One note** (click a CUSIP): its terms in plain English, a chart of the
  underlier against the note's start, barrier or buffer, call and cap levels, a
  payout calculator (drag to see what $1,000 pays at any move, with the cap and
  the buffer or barrier marked), its model value with a chart and every input,
  the note taken apart into a bond plus options (each with its strike and
  value), the schedule, and its history night by night.
- **Pricing:** how model values are worked out (with the formulas), and every
  input: each underlier's volatility and dividend yield, the Treasury curve,
  each bank's spread, and each note's calibration (its bank's volatility next
  to the market's).
- **Runs:** every nightly run and whether it worked, the price files loaded,
  and a button that runs the nightly job (with the price download if needed).

## The AI assistant (`mcp`)

`notes_desk.py mcp` is an MCP server: the standard way to give an AI assistant
tools. Once it's registered with Claude Code or Claude Desktop (README.md,
"Ask Claude about the book"), you can ask about the book in plain English.

- **Seven read-only tools:** a night's summary, finding notes, one note in
  full (with its model value), payouts at any move, upcoming events, price
  history and run history.
- **Every number comes from the app:** payouts use the same SQL function as
  the nightly job; Claude explains, it doesn't calculate.
- **Read-only by default:** PostgreSQL itself refuses writes on the tools'
  connection. With `--allow-runs`, one more tool, `run_nightly`, runs the
  ordinary nightly job, logged like any other run.
- **Framework-neutral:** the tools live in `desk/tools.py` as plain
  functions; `desk/mcp_server.py` just serves them.

## The two reports

- **`morning_DATE.txt`**: the one-page summary to read first. It has the book
  size, prices to double-check, notes closest to losing principal, upcoming
  events, likely calls, coupons at risk and concentration breaches.
- **`notes_DATE.csv`**: every note on one row, including its model value (the
  columns are explained in README.md), for sorting and filtering in a
  spreadsheet.

## If you only remember three things

Notes go in through `real_notes/`, prices go in through `feeds/`, and answers
come out in `reports/` and on the website. The database in the middle keeps the
history, and the files in `feeds/` can rebuild it.
