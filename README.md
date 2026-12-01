# Notes desk

A working example of a nightly monitoring system for a book of structured
notes: a Python app on one PostgreSQL database, with a report and a website
that show which notes need attention.

It tracks **88 real notes** whose terms come from SEC-filed pricing
supplements (424B2), valued every night against real closing prices, with a
**model value** for each note calibrated to its issuer's own estimate.

**New here? Start with [OVERVIEW.md](OVERVIEW.md):** a one-page map of the
folders, commands, tables and reports, with a diagram.

## Quick start with Docker (Mac, Windows or Linux)

The easiest way to run it: nothing to install but Docker.

1. Install [Docker Desktop](https://www.docker.com/products/docker-desktop/) and start it.
2. Get the code (see [Getting and updating the code](#getting-and-updating-the-code)
   for Git on Windows, Mac and Linux), then start it from the project folder:
   ```bash
   git clone https://github.com/evenorodd/notes-desk.git
   cd notes-desk
   docker compose up --build
   ```
3. Open **http://localhost:8000**.

The first start takes a few minutes: it downloads PostgreSQL and Python,
builds the database, loads the 88 notes, and runs and prices every night from
the price files in `feeds/`. Later starts take seconds.

| To | Run |
|---|---|
| Stop it (the database is kept) | `Ctrl+C`, or `docker compose down` |
| Start it again | `docker compose up` |
| Fetch today's closes and run the nightly job | `docker compose exec app python3 notes_desk.py nightly --fetch` |
| Run every night missed since the last run (what the schedule runs) | `docker compose exec app python3 notes_desk.py catch-up` |
| Run any other command below | `docker compose exec app python3 notes_desk.py <command>` |
| Start over with a fresh database | `docker compose down -v`, then `docker compose up` |

The website is only reachable from your own computer. Reports and price files
appear in your `reports/` and `feeds/` folders as usual. The app starts again
by itself whenever Docker does (after a reboot, say), unless you stopped it
with `docker compose down`.

**Each trading night** (after 4:20 pm New York time), with Docker Desktop
running, open a terminal in the project folder (on Windows: type `powershell`
in File Explorer's address bar there) and run:

```bash
docker compose up -d                                           # start it, if it isn't running
docker compose exec app python3 notes_desk.py nightly --fetch  # today's closes, the job, the reports
```

Then refresh http://localhost:8000, or open the new file in `reports/`. "Today"
means today in New York, whatever your computer's time zone. To pick up new
code and price files from GitHub instead, see
[Updating](#3-updating-to-the-latest-version).

To have it run by itself every weekday, see [Scheduling](#scheduling).

## Getting and updating the code

The code lives at **https://github.com/evenorodd/notes-desk**. Git gets it
once and then updates it in place with one command. (The Docker app keeps its
database however you update: `compose.yaml` gives it a fixed name, so even a
copy in a new folder carries on with the same database.)

### 1. Install Git (once)

| System | How |
|---|---|
| **Windows** | In PowerShell: `winget install --id Git.Git -e`, or the installer from [git-scm.com](https://git-scm.com/download/win) with its default options. Then close and reopen PowerShell. |
| **Mac** | In Terminal, type `git --version`. If Git isn't there, macOS offers to install the Command Line Developer Tools, which include it. (Or `brew install git` if you use Homebrew.) |
| **Linux** | Fedora: `sudo dnf install git`. Ubuntu or Debian: `sudo apt install git`. |

Check with `git --version`.

Prefer buttons to commands? [GitHub Desktop](https://desktop.github.com/) (Windows
and Mac) does the same: **File → Clone repository → URL** to get the code, and
**Fetch origin**, then **Pull origin**, to update. The Docker commands below
still run in a terminal.

### 2. Get the code (once)

Open a terminal where you want the project (PowerShell on Windows, Terminal on
a Mac) and run:

```bash
git clone https://github.com/evenorodd/notes-desk.git
cd notes-desk
```

This makes a `notes-desk` folder. Run every other command from inside it. On
Windows, a quick way to open PowerShell there later is to type `powershell` in
File Explorer's address bar while in the folder.

### 3. Updating to the latest version

From the project folder:

```bash
git pull                                                        # new code and price files
docker compose up --build -d                                    # rebuild the app with the new code
docker compose exec app python3 notes_desk.py backfill --no-download   # rerun every night with the new code
```

- `git pull` downloads only what changed. Your database, reports and anything
  you've run locally are untouched.
- `--build` is needed because the container runs a copy of the code made when
  it was built; the database is kept.
- `backfill --no-download` reruns every night, oldest first, from the price
  files in `feeds/` (downloading nothing), and prices each one. So nights added
  on GitHub show up, and past results are redone with the new code. It takes
  about a minute and is safe to repeat. Only needed when an update changes how
  nights are worked out; the update's commit message says when.

**Without Docker,** it's `git pull`, then restart `serve` if it's running, and
`python3 notes_desk.py backfill --no-download` when the update changes how
nights are worked out (as above). The nightly job reloads its database logic
itself, so no setup is needed after an update.

**Without Git (downloading the ZIP).** This works too; Git just makes updating
quicker. On the GitHub page, click **Code → Download ZIP**, then:

| | Windows | Mac |
|---|---|---|
| Unzip | Right-click the ZIP in Downloads → **Extract All** | Safari usually unzips it for you; otherwise double-click it |
| Open a terminal in the folder | Open the `notes-desk-main` folder, type `powershell` in the address bar, press Enter | Open **Terminal**, type `cd ` (with a space), drag the `notes-desk-main` folder onto the window, press Enter |

Then, with Docker Desktop running, the same commands on both:

```
docker compose up --build -d
docker compose exec app python3 notes_desk.py backfill --no-download
```

and open http://localhost:8000. The second command is only needed for an
update; the first start builds the database by itself.

To update later, download the ZIP again and repeat. It's fine if the new copy
unzips into a differently named folder (`notes-desk-main (1)`,
`notes-desk-main 2`): `compose.yaml` gives the app a fixed name, so Docker
keeps using the same database. Any price files you fetched yourself are in the
old folder's `feeds/`, so copy them across, or run `catch-up` to download
them again.

If `git pull` says your local changes would be overwritten, you've edited a
file that the update also changes. `git stash` sets your edits aside, then
`git pull` again (`git stash pop` brings your edits back).

## Running it without Docker

Needs Python 3.9 or later, PostgreSQL, and the psycopg driver (setup on
Fedora is below). Then:

```bash
python3 notes_desk.py setup                       # build the database from real_notes/
python3 notes_desk.py backfill --no-download      # run and price every night in feeds/, oldest first
python3 notes_desk.py fetch-prices 2026-11-23     # download that day's closes into the price file
python3 notes_desk.py price-template 2026-11-23   # or: a blank price file to type in
python3 notes_desk.py nightly 2026-11-23          # load the prices, run the job, write the reports
python3 notes_desk.py nightly --fetch             # fetch today's closes and run, in one step
python3 notes_desk.py catch-up                    # run every night missed since the last run (for schedules)
python3 notes_desk.py backfill 2026-01-01         # download history and replay every night since then
python3 notes_desk.py pricing-setup               # once: earlier prices, rates and VIX/VXN/RVX, then price every night
python3 notes_desk.py price --all                 # reprice every night (each run prices itself normally)
python3 notes_desk.py fetch-rates 2026            # Treasury yields into feeds/rates_2026.csv
python3 notes_desk.py fetch-vols 2026             # VIX, VXN and RVX into feeds/vols_2026.csv
python3 notes_desk.py fetch-history 2025          # a year of closes into feeds/history_2025.csv
python3 notes_desk.py add-notes new_notes.csv     # add notes, building their check dates
python3 notes_desk.py serve                       # the website, at http://localhost:8000
python3 notes_desk.py export                      # save the website as files to share
python3 notes_desk.py mcp                         # tools for AI assistants (see "Ask Claude about the book")
python3 notes_desk.py mcp --allow-runs            # the same, plus a tool that runs the nightly job
python3 notes_desk.py what-if                     # example payouts and flags (changes nothing)
python3 notes_desk.py test                        # run the tests (changes nothing)
```

Run any command with `-h` for its options.

*A demonstration project, not investment advice. Note terms are from public
SEC filings; prices are from public sources and may contain errors.*

## The notes

| | Notes | Underliers |
|---|---|---|
| Buffered growth | 50 | S&P 500, Nasdaq-100, Russell 2000 |
| Leveraged, no protection (a 0% buffer: the full loss below the start) | 2 | S&P 500 |
| Income (contingent coupon, autocallable) | 16 | Nasdaq-100, AAPL, AMZN, COIN, DELL, GNRC, HPE, LRCX, MSFT, MU, NVDA, PLTR, SPOT |
| Principal protected | 11 | S&P 500, Nasdaq-100 |
| Market-linked CD (principal-protected, FDIC-insured) | 1 | S&P 500 |
| Trigger growth (protected down to a barrier) | 3 | S&P 500, Russell 2000 |
| Dual directional (a fall paid as a gain) | 3 | S&P 500 |
| Digital (a fixed return) | 2 | S&P 500 |

Issuers: JPMorgan, BofA, Barclays, UBS, Bank of Nova Scotia, Royal Bank of
Canada, Toronto-Dominion, Goldman Sachs and Morgan Stanley (the CD is a deposit at
Morgan Stanley Bank, N.A.).

**How the two newest types pay at maturity:**

- **Dual directional:** at or above the start, the gain (times the
  participation, up to the cap) or, on some notes, a fixed digital return.
  Below the start but no lower than the buffer or barrier, the fall is paid as
  a gain: down 8% pays +8%. Below that, losses past the buffer or, with a
  barrier, the whole fall from the start.
- **Digital:** a fixed return at or above the digital level (the start, unless
  the filing sets it lower: Toronto-Dominion's pay at 90% or 87.5% of the
  start), however much the underlier rises. Below it, principal back down to
  the buffer or barrier, then losses as above.

Two kinds share another type's payout and need no rule of their own:

- **Leveraged, no protection** (Morgan Stanley's and BofA's PLUS): a buffered
  note with `buffer_pct` 0, so the full fall is lost below the start. The note
  page says "no protection" and draws no buffer line.
- **Market-linked CDs:** principal-protected notes marked `fdic_insured`. A CD
  is a bank deposit insured by the FDIC up to its limits, not a bank's IOU, so
  it's discounted at the Treasury rate with no bank spread, and it's left out
  when each bank's spread is set (its price says nothing about the bank's
  credit). CDs aren't SEC-registered: their terms come from the bank's
  disclosure supplement. This one priced in June 2024, before the price
  history begins, so it's valued at the market's volatility (flagged on the
  Pricing page) and its chart starts with the history. Every note is linked to a single
index or stock; "worst-of" notes on several underliers aren't supported yet.

- **Terms** are in `real_notes/notes.csv`, one row per note, with a link to its
  filing in the `source_url` column.
- **Check dates** (every coupon, call and maturity date) are in
  `real_notes/observation_dates.csv`.
- **Holdings** are hypothetical: one example household holds $100,000 of each.

All notes were live on 2026-11-20. Autocallable notes were included only if
their first call date is after that, so none can already have been called.

## How it's organised

The database does the financial work; Python handles files, scheduling and reports.

| File | What it does |
|---|---|
| `notes_desk.py` | The command you run |
| `desk/cli.py` | Commands and their options |
| `desk/notes.py` | `setup` and `add-notes`: read the CSV files, stage them, load them |
| `desk/schedule.py` | Builds a note's check dates from its schedule |
| `desk/prices.py` | Checks and stores closing prices |
| `desk/nightly.py` | `nightly`, `catch-up` and `price-template`: locking, job log, alerts |
| `desk/backfill.py` | `backfill`: download history, replay nights in order, check starting levels |
| `desk/folder_owner.py` | In Docker, writes files as the project folder's owner rather than root |
| `desk/fetch.py` | `fetch-prices`: gets closes (and any stock splits) from Yahoo Finance's daily price feed |
| `desk/pricing.py` | The pricing maths: payout rules, exact integration, Monte Carlo, calibration |
| `desk/valuation.py` | `price` and `pricing-setup`: gathers the inputs, calibrates each note, stores the values |
| `desk/rates.py` | `fetch-rates`, `fetch-vols` and `fetch-history`: Treasury yields, VIX/VXN/RVX, a year of earlier closes |
| `desk/web.py` | `serve` and `export`: the website (dashboard, notes, one page per note, pricing, runs) |
| `desk/tools.py`, `desk/mcp_server.py` | `mcp`: the AI assistant's tools, and the server that offers them |
| `desk/report.py` | The morning report and the every-note CSV |
| `desk/whatif.py` | `what-if` and `test` |
| `desk/csvfiles.py`, `desk/db.py`, `desk/textable.py` | CSV reading, database connection, text tables |
| `sql/01_schema.sql` | Tables: notes and terms, check dates, holdings, prices, and the job's outputs |
| `sql/02_reference_data.sql` | The example advisor the household belongs to |
| `sql/03_nightly_job.sql` | `note_payout_per_1000()`: payout rules for every note type. `run_nightly(date)`: the nightly job |
| `sql/04_load_real_notes.sql` | Checks and loads notes (used by `setup` and `add-notes`) |
| `sql/05_pricing.sql` | The pricing tables: Treasury rates, volatility indexes, bank spreads, each note's calibration, nightly model values |
| `real_notes/` | The notes, their check dates, a template for new notes, and the pricing inputs taken from filings (estimated values) or set by hand (dividend yields) |
| `tests/` | Unit tests (`test_*.py`) and database tests (`test_nightly.sql`) |
| `Dockerfile`, `compose.yaml`, `docker/` | Running it in Docker; `docker/systemd/` has the nightly timer for Linux |

## Installing

### 1. Install PostgreSQL and the Python driver

Run these one line at a time.

- **Fedora:**
  ```bash
  sudo dnf install postgresql-server postgresql python3-psycopg3
  sudo postgresql-setup --initdb
  sudo systemctl enable --now postgresql
  ```
- **Ubuntu or Debian:** `sudo apt install postgresql python3-psycopg2`
- **Mac:** `brew install postgresql@16`, `brew services start postgresql@16`,
  then `python3 -m pip install "psycopg[binary]"`
- **Windows:** install WSL (`wsl --install` in PowerShell), open Ubuntu, then follow the Ubuntu steps

Python 3.9 or newer is needed (Fedora 43 has it). The app works with either
psycopg 3 or psycopg2; it uses whichever is installed. Model values (pricing)
also need numpy: `sudo dnf install python3-numpy` on Fedora,
`sudo apt install python3-numpy` on Ubuntu, `python3 -m pip install numpy` on a
Mac. Without it, everything else works and pricing is skipped. (Docker includes it.)

### 2. Give your own account access to PostgreSQL

On Linux (Fedora, Ubuntu, WSL), create a database user with your login name
(a "could not change directory" warning here is harmless):

```bash
sudo -u postgres createuser --superuser $USER
```

Mac with Homebrew already has a user with your login name, so skip that.

The app connects through the local socket as your login user, with no
password. If you've set `PGHOST` or `PGUSER` in your terminal, clear them with
`unset PGHOST PGUSER`: `PGHOST=localhost` switches to a network connection
that Fedora rejects by default. The database is called `notes_desk` unless you
set `PGDATABASE`.

### 3. Get the code

See [Getting and updating the code](#getting-and-updating-the-code) for
installing Git on your system. Then:

```bash
git clone https://github.com/evenorodd/notes-desk.git && cd notes-desk
python3 notes_desk.py test       # optional: unit tests run now; database tests need setup first
```

## Running it

All prices come from CSV files in this format, one row per underlier per date:

```csv
index_code,price_date,close
SPX,2026-11-20,6910.39
AAPL,2026-11-20,351.20
```

Rules: the header must be exactly `index_code,price_date,close`; codes in
capitals; dates as `YYYY-MM-DD`; prices as plain numbers (`6910.39`, not
`$6,910.39`). Use the index itself, not its futures (SPX, not ES). Files saved
from Excel or LibreOffice are fine.

### First run

`feeds/` already holds a price file for every trading day since January 2,
2026. Build the database, then replay those nights in order:

```bash
python3 notes_desk.py setup
python3 notes_desk.py backfill --no-download
```

Setup loads the notes from `real_notes/` (each note's starting level is part of
its terms, so no older prices are needed). The backfill loads each price file,
runs that night, applies every coupon, call and maturity check on its own date,
prices the notes, and writes the reports for the latest night. With Docker, the
first `docker compose up` does both of these for you.

To bring the history up to today, run `python3 notes_desk.py catch-up`: it
downloads and runs every trading day since the last one in `feeds/`.

### Each later day

After the market closes (closes are final from 4:20 pm New York time):

```bash
python3 notes_desk.py fetch-prices 2026-11-23      # writes feeds/closes_2026-11-23.csv
python3 notes_desk.py nightly 2026-11-23
```

or both in one step: `python3 notes_desk.py nightly 2026-11-23 --fetch`. To run
every night since the last successful one (after a few days away, say):
`python3 notes_desk.py catch-up`.

No need to rerun setup. A run stops, is marked failed in `job_runs`, and raises
an alert if the price file is missing, any price is blank, an underlier is
missing or unknown. A close more than 20% from the previous one doesn't stop the
run, since real moves that size happen: it's loaded, an alert lists it, and the
morning report opens with a "Prices to double-check" section. If one turns out
to be wrong, fix the price file and rerun the date. Rerunning a date is safe: it
replaces that date's results, including re-deciding any call or maturity that
night (so a corrected price can undo a call that a bad one triggered). Notes
called or matured on a later night still appear in an earlier night's results.
Rerunning an older night also replays every later night automatically, from
the prices already loaded, and rewrites their reports: a corrected price can
move a call to an earlier night, and the later nights are decided again on top
of it.

A check date with no close (a market holiday) is taken at the next night's
close, as the filings specify: each run applies every call and maturity check
dated since the previous run.

Setup rebuilds the database from scratch, so follow it with
`backfill --no-download` to reload every price file in `feeds/` and rerun the
nights. The price files are the record, so nothing is lost. If setup says the
database is open somewhere else, disconnect pgAdmin (right-click the server,
Disconnect) first.

### Fetching prices automatically

`fetch-prices` gets each underlier's close from Yahoo Finance's daily price
feed (free, no account or key) and writes `feeds/closes_<date>.csv`, then shows
what it got:

```
 underlier | yahoo_symbol |     close
-----------+--------------+-----------
 AAPL      | AAPL         |    342.56
 ...
 RTY       | ^RUT         |  2,581.79
 SPX       | ^GSPC        |  6,910.39
```

- **With no date** it uses the latest trading day that has closes.
- **Indices use Yahoo's symbols:** SPX is `^GSPC`, NDX is `^NDX`, RTY is
  `^RUT` (the index, not the futures). Stocks use their ticker. If you add
  notes on another index, add its Yahoo symbol to `YAHOO_SYMBOLS` at the top of
  `desk/fetch.py`.
- **Anything it can't get is left blank** and listed, so you can type it in.
  The nightly run refuses a blank price, so nothing is guessed.
- **On a weekend or holiday** it stops with "No closes for <date>".
- **It won't overwrite** a price file that already exists (so a file you've
  corrected by hand is safe); add `--force` to replace it.
- **Fetched prices get the same checks as typed ones**, including the flag for
  a move of more than 20% from the previous close.

`nightly --fetch` fetches first if the day's price file doesn't exist yet, then
runs. If the fetch fails, or leaves any price blank, the run is marked failed
and an alert is raised; fill in the blanks and run `nightly <date>` again.

Yahoo's feed isn't an official data service: Yahoo can change or block it
without notice, and its terms are for personal use. A desk in production would
use a licensed feed (the issuer's, Bloomberg, ICE, or a paid API). To switch,
replace `daily_closes()` in `desk/fetch.py`; it only has to return
`{date: close}` for one symbol.

Without the feed, `price-template <date>` writes a blank price file to fill in
by hand from any source (FRED's `SP500` series, or Yahoo or Nasdaq.com
historical data).

## The reports

Each run writes two files to `reports/`:

- **`morning_<date>.txt`**: the live book; notes by type; the 15 notes closest
  to losing principal; every check in the next 30 days (calls likely
  or not, coupons on track, at risk or missed, maturities) plus notes already below their buffer or barrier;
  and concentration breaches.
- **`notes_<date>.csv`**: every note's close, cushion, distance to its call
  trigger, value per $1,000 if it matured today, model value, next check date
  and filing link. Opens in any spreadsheet. Columns are explained below.

### The columns in `notes_<date>.csv`

One row per note, sorted with the notes closest to losing principal first (the
morning report's "closest to losing principal" table is the top 15 rows).
Percentages are decimals: `0.2019` means 20.19%.

| Column | What it is |
|---|---|
| `cusip` | The note's 9-character ID from its SEC filing |
| `issuer` | The bank that issued it and owes the money |
| `note_type` | `income` (contingent coupon), `buffered`, `trigger_growth`, `protected`, `dual_directional` or `digital` |
| `underlier` | What the note is linked to: SPX, NDX, RTY or a stock such as AAPL |
| `trade_date` | The day the note was priced and its starting level was set |
| `maturity_date` | The day it pays back (a few days after the final valuation date) |
| `initial_level` | The starting level from the filing; every percentage below is measured from it |
| `close` | The underlier's close that night, from `feeds/closes_<date>.csv` |
| `since_start` | close ÷ initial_level − 1: the plain move since the trade date |
| `cushion` | How much further the underlier can fall before principal is lost at maturity, measured to the barrier or the buffer. Positive is safe, negative is underwater. Blank for protected notes, which can't lose principal |
| `coupon_cushion` | Income notes only: how far above the coupon barrier. Negative on a coupon date means no coupon |
| `vs_call_trigger` | Callable notes only: distance to the autocall level. Zero or positive means it would be called on a call date. Blank if the note can't be called |
| `payout_per_1000` | What each $1,000 would pay if that night were the final valuation date: principal plus any upside, not counting coupons |
| `model_value` | What each $1,000 is worth that night under the pricing model (see "Model values"). Blank if the note wasn't priced |
| `next_check` | The next coupon, call or final valuation date |
| `source_url` | The SEC filing the terms came from |

Examples from the 2026-11-20 run:

- **46661MLN2** (JPM, buffered, NDX, 10% buffer): starts at 30,408.50 and
  closes at 25,028.98, so `since_start` is −0.1769. The buffer absorbs the
  first 10%, so `cushion` is −0.0855 (underwater). `payout_per_1000` is
  923.09, losing about the 7.69% beyond the buffer.
- **46661PYC5** (JPM, buffered, SPX, 10% buffer, downside rate 1.1111): starts
  at 7,704.13 and closes at 6,910.39, so `since_start` is −0.1030, just past
  the buffer, and `cushion` is −0.0034. The 0.30% past the buffer times 1.1111
  costs about 0.336%, so `payout_per_1000` is 996.64.
- **90266FEM4** (UBS, income, AAPL, 80% barrier): starts at 356.27 and closes
  at 342.56, so `since_start` is −0.0385. `cushion` and `coupon_cushion` are
  both 0.2019, since AAPL can fall another 20% before either barrier.
  `vs_call_trigger` is −0.0385: AAPL must get back to its starting level to
  be called at the next check, 2027-02-16. `payout_per_1000` is 1000.

## Adding new notes

1. **Make your file** from the template, which has only the heading row:

   ```bash
   cp real_notes/new_notes_template.csv my_new_notes.csv
   ```

   Or create a CSV any way you like with the same columns. Leaving out the
   copy step works too; the template just saves typing the headings.

2. **Fill in one row per note** in a spreadsheet or text editor, with the terms
   from the note's final filing (the 424B2 headed "Pricing supplement dated…").
   Save it as CSV.

3. **Add them:**

   ```bash
   python3 notes_desk.py add-notes my_new_notes.csv
   ```

   It checks every note the same way setup does and lists every problem with
   its CUSIP (nothing is added if any check fails), shows a preview of the
   check dates it built, and asks before adding. The notes go straight into the
   running database (every loaded price is kept) and into `real_notes/*.csv`,
   so a later setup keeps them.

A new-notes file has the `notes.csv` columns (below) plus four schedule columns
that describe the check dates instead of listing every one:

| Column | Meaning |
|---|---|
| `obs_frequency` | `monthly`, `quarterly`, `semiannual`, `annual`, or `none` |
| `first_obs_date` | The first coupon or call check |
| `first_call_date` | The first check that can call the note; blank means every check can |
| `final_valuation_date` | The date the payout is fixed (from the filing; a few days before maturity) |

How the dates are built: from `first_obs_date`, step by the frequency until
the final valuation date, keeping the same day of the month (month-end dates
stay at month-end) and moving weekend dates to the next Monday. Income notes
get a coupon check on every date; callable notes also get a call check from
`first_call_date` on. The final valuation date is the maturity check, and the
last coupon check for income notes.

| Note | `obs_frequency` | `first_obs_date` | `first_call_date` | `final_valuation_date` |
|---|---|---|---|---|
| Monthly income, callable after 3 months | `monthly` | `2026-12-13` | `2027-02-13` | `2029-11-13` |
| Quarterly income, callable from the 2nd check | `quarterly` | `2027-02-12` | `2027-05-12` | `2028-11-13` |
| Buffered note with one call date | `annual` | `2027-11-26` | | `2028-11-13` |
| Buffered or protected note, no calls | `none` | | | `2028-01-27` |

Market holidays aren't known, so always compare the preview's first and final
dates and check counts with the filing's schedule table before answering yes.

**Irregular schedules.** If a filing's dates don't follow a regular pattern,
set `obs_frequency` to `none` and list the coupon and call dates in a second
file with columns `cusip,obs_date,kind`, one row per check:

```bash
python3 notes_desk.py add-notes my_new_notes.csv my_extra_dates.csv
```

**New underliers.** A note on a new stock adds the stock automatically. The
next nightly price file needs its close (`fetch-prices` and `price-template`
include it). For pricing, add its dividend yield to
`real_notes/dividend_yields.csv` (otherwise it's taken as 0).

**Pricing a new note.** Add a row to `real_notes/estimated_values.csv` with the
CUSIP, the issuer's estimated value per $1,000 from the filing ("estimated
value of the notes… is $9xx.xx"), and the filing's own words. The next run
calibrates it. Without it the note is priced at the market's volatility and
marked **check**.

## Fixing notes

Edit the row in `real_notes/notes.csv` (or its dates in
`real_notes/observation_dates.csv`), then rebuild:

```bash
python3 notes_desk.py setup                    # rebuilds the database from real_notes/
python3 notes_desk.py backfill --no-download   # reruns and reprices every night from feeds/
```

Setup starts from an empty database, so the backfill is what brings the nights
back. With Docker, put `docker compose exec app` in front of each.

`notes.csv` columns (enter percentages as decimals, e.g. 10% as `0.10`):

| Column | Meaning |
|---|---|
| `cusip`, `issuer`, `source_url` | Identity and the filing the terms came from |
| `underlier`, `underlier_name` | Ticker (`SPX`, `AAPL`) and full name |
| `note_type` | `income`, `buffered`, `trigger_growth`, `protected`, `dual_directional` or `digital` |
| `trade_date`, `maturity_date` | Pricing date (or the strike date, when the filing sets the starting level a day earlier) and the date money is repaid |
| `initial_level` | Starting level, from the filing (required). For an index note this is usually the index's close on `trade_date` |
| `coupon_rate`, `coupon_barrier_pct`, `memory_coupon` | Income notes: annual coupon, the level it's paid above, and whether missed coupons are paid later |
| `barrier_pct` | Income and trigger-growth notes, and dual directional or digital notes with a barrier: the level below which principal is lost from the start |
| `autocall_pct`, `call_premium` | Automatic call level, and for growth notes the fixed return paid if called |
| `buffer_pct`, `downside_rate` | Buffered notes, and dual directional or digital notes with a buffer: loss absorbed by the bank, and any multiplier on losses past it |
| `participation`, `cap_pct` | Upside multiple and maximum total gain |
| `digital_return`, `digital_level_pct` | Digital notes (and dual directional notes with a fixed upside): the fixed return, and the level it's paid at or above (blank = the start) |
| `fdic_insured` | `true` for a market-linked CD (protected notes only); blank or `false` otherwise |

The last three columns are optional: a notes file without them still loads.

`observation_dates.csv` has one row per check: `cusip`, `obs_date`, `kind`
(`coupon`, `call` or `maturity`). A date that is both a coupon and a call
check gets two rows. Each note needs exactly one `maturity` row, on its final
valuation date.

## What-if scenarios and tests

```bash
python3 notes_desk.py what-if
python3 notes_desk.py test
```

Neither changes your data: each runs inside a transaction that is undone at the end.

`what-if` uses five of the notes:

- **A. Payout at maturity by move.** What $1,000 returns if the underlier
  finishes up 80%, up 20%, down 20%, down 46% and so on, using the same payout
  function as the nightly job. (Barclays HPE: principal only; its coupons are
  paid on top.)
- **B. What the nightly job flags for the Barclays HPE note** on Jan 4, 2027,
  25 days before its first call and coupon check, at HPE prices of $58, $50,
  $32 and $29.

`test` runs the unit tests in `tests/test_*.py` (schedules built from real
filings, CSV checks, the pricing maths against Black–Scholes; no database
needed) and the database tests in `tests/test_nightly.sql` (payouts against the
filings, calls, reruns, missing prices). Last, it checks that the pricing
code's copy of the payout rules matches the database's for every note, at
levels from 20% to 220% of the start and either side of every barrier, buffer
and cap. The unit tests also run on their own with `python3 -m unittest`.

## Scheduling

A schedule should run **`catch-up`**, not `nightly`. It downloads the closes
since the last night that ran successfully and runs each trading night in
order, so:

- **Weekends and holidays** need nothing special: the market was closed, so
  there are no closes, and there's nothing to run.
- **A night missed** because the computer was off or asleep is run the next
  time, in the right order.
- **A failed night** (a missing price, say) stops the catch-up, raises an
  alert, and is tried again next time; fix its price file in `feeds/` if
  needed. If one stock's download fails, no price file is written for that day
  (one without it would fail its night and never be downloaded again); the
  next catch-up downloads it again.

Today's closes are final from 4:20 pm New York time, so schedule it for 5 pm
New York time (4 pm Central) or later. Alerts go to the log. To post them to
Slack too, set `NOTES_DESK_SLACK_WEBHOOK` to a Slack incoming-webhook URL.

### Fedora and other Linux (systemd timer)

`docker/systemd/` has a timer that runs `catch-up` inside Docker at 5 pm New
York time every weekday, whatever your computer's time zone. If the computer
was off then, it runs as soon as it's back. Then a desktop notification says
how it went: which nights ran, any price to double-check, or why the run
failed. If you own the GitHub repo, it can also commit and push each night's
new price files (see below).

The timer runs `docker/systemd/nightly.sh`. Set it up once (in the project
folder; it assumes the project is in `~/Downloads/notes_desk`, so change that
path in the `.service` file, twice, if yours isn't):

```bash
mkdir -p ~/.config/systemd/user
cp docker/systemd/notes-desk-nightly.* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now notes-desk-nightly.timer
sudo loginctl enable-linger $USER     # keep running when you're logged out
sudo systemctl enable --now docker    # start Docker when the computer starts
```

| To | Run |
|---|---|
| See when it runs next | `systemctl --user list-timers notes-desk-nightly.timer` |
| Run it now (it's safe: nothing new means nothing to do) | `systemctl --user start notes-desk-nightly.service` |
| See what it did | `journalctl --user -u notes-desk-nightly -n 50` |
| Turn it off | `systemctl --user disable --now notes-desk-nightly.timer` |
| Push price files by hand | `sh docker/systemd/push-prices.sh` |

Notifications only show while you're logged in; a run while you're logged out
still happens, just silently.

**Pushing to GitHub (the repo's owner only).** It's off by default, since a
copy of someone else's repo can't push to it. To switch it on, remove the `#`
in front of `Environment=NOTES_DESK_PUSH=1` in
`~/.config/systemd/user/notes-desk-nightly.service`, then run
`systemctl --user daemon-reload`. After each successful run it then commits the
new price files in `feeds/` (only those: nothing else in the folder is ever
committed) and pushes them, so other copies get them with `git pull`, and the
notification says whether the push worked. Git must be able to sign in to
GitHub without asking, e.g. through GitHub's `gh` tool (`gh auth setup-git`).
If a push fails (no internet, or GitHub has changes you don't have), the
commit is kept and goes up with the next push.

After you copy updated code into the project folder, rebuild with
`docker compose up --build -d`; the timer uses whatever is running.

### Windows and Mac (Docker Desktop)

Docker Desktop must be running (in its settings, turn on starting it when you
sign in).

- **Windows:** in Task Scheduler, create a task for weekdays at 5 pm New York
  time in your computer's clock (4 pm Central, 3 pm Mountain, 2 pm Pacific),
  tick "Run task as soon as possible after a scheduled start is missed", and
  have it run `docker` with the arguments
  `compose -f C:\path\to\notes-desk\compose.yaml exec -T app python3 notes_desk.py catch-up`.
- **Mac:** run `crontab -e` and add (with your project's path):
  `0 17 * * 1-5 /usr/local/bin/docker compose -f /path/to/notes-desk/compose.yaml exec -T app python3 notes_desk.py catch-up >> /tmp/notes_desk.log 2>&1`
  (`0 17` is 5 pm on your Mac's clock; change it if you're not in New York time).

### Without Docker (cron)

```cron
CRON_TZ=America/New_York
0 17 * * 1-5  cd /opt/notes_desk && python3 notes_desk.py catch-up >> /var/log/notes_desk/nightly.log 2>&1
```

## Simplifications

- There's no holiday calendar: a check on a market holiday is applied at the
  next run, which is right as long as nights are run in order. Generated
  schedules (`add-notes`) roll weekends but not holidays, so compare them with
  the filing.
- Concentration limits use notional (the client money committed to each
  underlier), not market or model value.
- Notes on more than one underlier ("worst-of") aren't supported.
- Coupon payments, including memory coupons catching up, aren't tracked; the
  system flags coupon checks but doesn't record what was paid.
- Notes called for a fixed premium are marked called, but the premium isn't
  recorded as a payment.

## Stock splits

Ten of the underliers are single stocks, which can split. The price feed's
closes are split-adjusted (after a 4-for-1 split, every earlier close is
divided by 4), but each note's starting level, from its filing, isn't. Left
alone, the night after a split would load a fake −75% move and could record a
missed coupon or a barrier breach.

So every download asks the feed for splits too, and records any it reports in
`feeds/splits.csv`. A night that crosses a split on a stock in the book is
**refused**, with an alert naming the stock. To handle it:

1. Check the split in the issuer's notice: filings adjust the starting level
   (and so every barrier and trigger) by the split ratio.
2. In `real_notes/notes.csv`, divide `initial_level` by the ratio for that
   stock's notes that traded before the split (4-for-1: divide by 4).
3. In `feeds/splits.csv`, put `yes` in that split's `handled` column.
4. Rebuild with every price on the new basis (this replaces the price files
   with fresh downloads, so redo any hand corrections afterwards):
   ```bash
   python3 notes_desk.py setup
   python3 notes_desk.py fetch-history 2025
   python3 notes_desk.py backfill 2026-01-01 --force
   ```

## Model values (pricing)

Every night, after the job, each note in the book gets a **model value** per
$1,000: what it's worth today, before maturity. It shows on each note's page
(with a chart since the trade date), on the dashboard, on the **Pricing** page,
in the `model_value` column of the notes CSV, and in Claude's tools.

**How it works.** A structured note is a bond from the issuing bank with
options built into its payout. The model value is the expected payout under
standard option-pricing assumptions (the underlier moves randomly with a
constant volatility, drifting at the Treasury rate less dividends), discounted
at the bank's borrowing rate: the Treasury rate plus a spread.

- Notes paid only at maturity (buffered, protected, dual directional, digital,
  and trigger growth without a call) are valued exactly.
- Notes with coupons or calls (income notes, callable buffered and trigger
  growth notes) are valued
  by Monte Carlo: 20,000 simulated paths, checked on each coupon and call date.
- It's **calibrated** to the **estimated value** each issuer published in its
  filing (`real_notes/estimated_values.csv`, with each filing's own words): one
  spread per bank, and each note's volatility, so the model matches the issuer
  on the trade date. From then on it answers: what would the issuer's own
  method say today? (See "Calibration" below.)
- It also gives how the value moves per 1% move in the underlier (delta) and
  per volatility point (vega).

### The formula, for notes paid only at maturity

Only the final price matters, so the value is each possible payout times its
probability, added up, then discounted:

```
value          = discount × average payout
average payout = Σ  payout if the underlier ends at X  ×  probability it ends at X
discount       = e^−(Treasury rate + spread) × years
```

The probabilities come from the standard assumption that the underlier's
percentage moves follow a bell curve: centred on today's level grown at the
Treasury rate less dividends, with a width of volatility × √years. The app adds
the sum up exactly, over the whole curve (`expected_final` in `desk/pricing.py`).

**Example:** a buffered note, start 100, 15% buffer, gains capped at +20%, 2
years, on an index with 15% volatility and 1.2% dividends; Treasury rate 3.7%,
spread 0.5%.

| Index ends between | Probability | Average payout there | Contributes |
|---|---|---|---|
| 0–70 | 3.5% | $795.37 | $27.89 |
| 70–85 (loss past the buffer) | 15.0% | $937.29 | $140.71 |
| 85–100 (buffer protects) | 26.3% | $1,000.00 | $263.24 |
| 100–120 (the gain) | 31.9% | $1,092.74 | $348.40 |
| over 120 (capped) | 23.3% | $1,200.00 | $279.29 |
| **Average payout in 2 years** | | | **$1,059.53** |

Discount: e^−(3.7% + 0.5%) × 2 = 0.9194, so the value is $1,059.53 × 0.9194 =
**$974.16**. At 30% volatility it would be $916.76: a jumpier index makes a fall
through the buffer more likely, and the cap stops it benefiting from big rises.

The same answer comes from options: the note is a bond plus a call at 100,
minus a call at 120 (the cap), minus a put at 85 (the loss past the buffer),
each priced with Black–Scholes. The tests check the two methods agree.

### Each note as a bond plus options

Every note's page splits it into these pieces (`replication` in
`desk/pricing.py`), each with its strike, size and value per $1,000. Each
option uses the note's own volatility and is discounted at the bank's rate,
since the bank owes every piece. Levels are a share of the start:

| Note type | The investor owns | The investor has sold |
|---|---|---|
| Buffered | A bond paying $1,000; calls at 100% (× participation) | Calls at the cap; puts at the buffer (× the downside rate) |
| Principal-protected | A bond paying $1,000; calls at 100% | Calls at the cap, if there is one |
| Trigger growth | A bond paying $1,000; calls at 100% | Calls at the cap; a put at the barrier; a digital put at the barrier paying $1,000 × (1 − barrier) |
| Dual directional | A bond paying $1,000; calls at 100% (or a digital call paying the fixed return); a put at 100% (the fall paid as a gain) | Calls at the cap; puts at the buffer or barrier (ending that gain, plus the losses past it); a digital put there (the gain falling away, and with a barrier the protection too) |
| Digital | A bond paying $1,000; a digital call at the digital level paying the fixed return | Puts at the buffer (× the downside rate), or a put and a digital put at the barrier |
| Income | A bond paying $1,000; one digital call per coupon date, paying the coupon if at or above the coupon barrier | A put and a digital put at the barrier, as above |

The sold options pay for the bought ones. For notes paid only at maturity the
pieces add up exactly to the model value (the tests check it, and on the real
book every one agrees to within half a cent). An early call can end a note on
any call date, cancelling every piece after it, so it can't be written as fixed
options: the page shows the pieces as if there were no call, and the
simulation's value less their total is what the call (and any memory coupon)
adds or takes away.

### Simulation, for notes with coupons or calls

When coupons or calls are involved, the path matters, not just where it ends,
so the app simulates it (`simulate_cashflows` in `desk/pricing.py`):

1. **Make 20,000 paths.** Each is the underlier's level on every remaining check
   date, stepping from one date to the next with a random move drawn from the
   same bell curve. Half the paths are mirror images of the other half, which
   cuts the noise, and the random numbers are fixed, so the same inputs always
   give the same value.
2. **Apply the note's rules on each check date, in order:**
   - coupon date: pay the coupon if the level is at or above the coupon barrier
     (plus any missed coupons, for a memory coupon); otherwise count it missed;
   - call date: if the level is at or above the call trigger, pay $1,000 (plus
     the call premium, for a callable buffered note) and end the path;
   - final date: pay what the maturity rules give for that level.
3. **Discount each payment** from its date at the Treasury rate plus the spread,
   add up each path, and **average the 20,000 paths**.
4. **The ± figure** is the simulation's standard error: how far the average
   could be from the exact answer. Each path and its mirror image count as one
   sample. About $1–2 per $1,000 with 20,000 paths.

**Example:** an income note, start 100, coupons of 12% a year paid quarterly
($30) at or above 70%, with memory; callable quarterly from month 6 at 100%; 60%
barrier at maturity; 2 years, on a stock with 40% volatility.

| Path | Levels on the check dates | What happens | Worth today |
|---|---|---|---|
| A | 136, 170 | $30 coupon, then called at month 6 ($1,030) | $1,038.45 |
| B | 60, 70, 95, 88, 87, 140 | Misses the first coupon; at 70 pays $60 (memory); called at month 18 | $1,112.23 |
| C | 101, 74, 80, 60, 82, 60, 64, 62 | Some coupons missed; never called; ends at 62, above the barrier: $1,000 back | $1,064.39 |
| D | 77, 75, 65, 53 … 41 | Two coupons, then none; ends at 41, below the barrier: $411.50 | $437.34 |

| Across all 20,000 paths | Share | Average worth today |
|---|---|---|
| Called early | 69.8% | $1,051.67 |
| Reaches maturity, $1,000 back | 13.8% | $1,117.97 |
| Reaches maturity below the barrier | 16.5% | $484.18 |
| **Model value** | | **$967.24 (± $1.50)** |

Volatility matters a lot here: the same note is worth $1,040.57 at 25%
volatility and $899.19 at 55%.

### Calibration: the bank's spread and each note's volatility

Two inputs matter most and neither can be looked up: the bank's **spread**
(the extra rate for its credit) and the **volatility** the bank used. Each
filing gives one number to check against: the issuer's **estimated value** on
the trade date (below $1,000, because it includes the bank's fees and costs).
One number can't pin down two unknowns, so each is set by the notes that reveal
it (`calibrate` in `desk/valuation.py`):

1. **Each bank's spread, from its "anchor" notes:** its principal-protected
   notes. Their value barely depends on volatility (about $1 per volatility
   point), so the spread is what explains their estimated value. (Buffered
   notes looked like candidates, but on real data they move $4–5 per point, as
   much as income notes: they're short a put at the buffer.) Each is
   solved for the spread that matches it (at the market's volatility), and the
   bank's spread is the median. For a note paid only at maturity there's a
   formula:
   ```
   spread = ln(average payout × e^−(Treasury rate × years) / estimated value) / years
   ```
   The median, not the average, so one unusual note can't drag it. Each
   protected note keeps its own spread for its own valuation; the median is
   for the bank's other notes. Only notes already traded count, so when a bank
   issues another protected note its spread can shift, and its other notes are
   recalibrated at the new one. Market-linked CDs don't count: they're insured
   deposits, discounted at the Treasury rate. A bank with no protected notes takes the median
   across all of them (in this book only Morgan Stanley and Goldman issue
   them). A spread outside −50 to +250 bp is marked **check** on the Pricing
   page. (A little below Treasuries is normal: banks fund and hedge off swap
   rates, which sit below them.)
2. **Each other note's volatility:** with its bank's spread fixed, the note is
   solved for the volatility that makes the model match its estimated value
   (`solve_vol`): what the bank effectively used. Its **gap** to the market's
   volatility that day is kept, and every night after, the note's volatility
   is the market's volatility plus that gap. Anchor notes keep their own spread
   and use the market's volatility as it is. A note traded before the price
   history begins has nothing to match on its trade date, so it uses the
   market's volatility as it is, and is flagged.

   "Pricing a note, worked through" below follows two real notes through
   both steps and a night's pricing, with every number.

Why not solve one spread per note? Income notes are far more sensitive to
volatility than to the spread, so with a volatility that's off, a per-note
spread soaks up the error (we saw +554 and −345 bp) and freezes it for the
note's life. Splitting the two keeps each number meaningful: spreads that look
like bank credit, and volatilities you can compare with the market's.

**The market's volatility** for a note, on any date:

- **Indexes:** the option market's own, at the money: VIX for the S&P 500, VXN
  for the Nasdaq-100, RVX for the Russell 2000 (Cboe, from FRED).
- **Single stocks:** their own daily moves over the past year, with recent
  weeks weighted most (an exponentially weighted average; a weight of 0.97 on
  the day before, so about a month's half-life), so a calm year followed by a
  wild month counts as wild.
- **Plus skew:** protection far below today's level costs more volatility in
  the option market. These notes have effectively sold protection at their
  barrier or buffer, so 4 points are added per 10% that level sits below
  today's price for indexes, 2 for stocks. A fixed, simple assumption.

If no volatility between 2% and 200% matches a note's estimated value, or its
filing gives none, the note uses the market's volatility unadjusted and is
marked **check**, with the reason on its page.

**Inputs**, all plain files:

| File | What | Where from |
|---|---|---|
| `feeds/rates_YEAR.csv` | Treasury par yields, every maturity, every day | US Treasury (FRED as a fallback): `fetch-rates` |
| `feeds/history_YEAR.csv` | A year of closes before the book starts, for volatility on early trade dates | Yahoo: `fetch-history` |
| `feeds/vols_YEAR.csv` | VIX, VXN and RVX, every day | FRED: `fetch-vols` |
| `real_notes/dividend_yields.csv` | Expected dividend yield per underlier | Approximate; edit as needed |
| `real_notes/estimated_values.csv` | The issuer's estimated value on each trade date | Each note's 424B2 filing |

**First time** (once; it downloads the history, rates and volatility indexes,
then calibrates and prices every night that has run):

```bash
python3 notes_desk.py pricing-setup
```

With Docker: `docker compose exec app python3 notes_desk.py pricing-setup`.
Then commit the new files in `feeds/` so other copies get them too. After that,
`nightly`, `catch-up` and `backfill` price each night themselves, and update the
current year's rates and volatility indexes. To reprice by hand: `python3 notes_desk.py price` (the
latest night) or `price --all`.

**Limits, worth knowing:**

- One volatility per note, where an issuer uses a full surface that varies by
  level and maturity; the skew allowance is a fixed assumption, and VIX-style
  indexes are 30-day volatility, applied to notes of every length. The gap
  calibrated on the trade date absorbs most of the difference, but assumes the
  bank's volatility moves with the market's.
- Single stocks have no free implied-volatility source, so theirs comes from
  recent prices.
- Dividend yields are approximate.
- Smaller simplifications: coupons are discounted from their check date (the
  payment comes a few days later), Treasury par yields are used as zero rates
  (a few basis points), and each spread stays as it was on the trade date.
- 46661PYC5's estimated value is the midpoint of the range in its preliminary
  filing ($976.30 to $986.30); the final filing would have the exact figure.
- A model value is not a price anyone will pay: a dealer's bid is usually lower.
- One note, 06749LZG4, has no estimated value: its `source_url` points to a
  filing for a different CUSIP. It uses the market's volatility until fixed.

### Pricing a note, worked through: Morgan Stanley, on the S&P 500

This walks through how the app prices a note, from start to finish, with two
real Morgan Stanley notes from the book on the S&P 500. Every number either
comes from a note's filing, comes from a data file the app downloads, or is
worked out from those, and each says which. You can check any of the
arithmetic with a calculator or a spreadsheet.

#### The idea, in plain words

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

#### Words used below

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

#### Step 1: Morgan Stanley's spread, from one of its principal-protected notes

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

**1a. The average payout.** The S&P 500's level on September 30, 2032 is
uncertain. The model's spread of possible levels is centred on the start grown
at the Treasury rate less dividends (4.843% − 1.2% a year comes to 1.2463× the
start by then), and its width comes from the volatility (17.71% × √6.04 years).
Split into the note's three zones (the section "Checking the chances and
averages" below shows how each figure is calculated):

| S&P 500 on Sep 30, 2032 | Chance | Average payout there | Chance × payout |
|---|---|---|---|
| Below the start (under 7,551.81) | 38.7% | $1,000.00 (protected) | $386.67 |
| From the start to the cap (7,551.81 to 12,199.95) | 40.5% | $1,268.60 | $514.30 |
| Above the cap | 20.8% | $1,615.50 | $335.90 |
| **Average payout** | | | **$1,236.87** |

**1b. In today's dollars, at the Treasury rate alone.** $1,236.87 paid in
6.0575 years: the discount factor is e^(−0.04843 × 6.0575) = 0.74575, so it's
worth 1,236.87 × 0.74575 = **$922.40** today.

**1c. The spread makes it match the bank.** Morgan Stanley says $939.00, more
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

**1d. Why volatility can't explain the gap.** This note's value barely changes
with volatility: at 13.71%, 17.71% and 21.71% it's worth $944.32, $939.00 and
$932.58, about $1.50 per point. So the difference between $922.40 and $939.00
has to be the spread.

**1e. One spread for the bank.** Each of Morgan Stanley's eight protected notes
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

#### Step 2: another Morgan Stanley note's volatility, holding the spread at −25.75 bp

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

**2a. The value at the market's volatility (25.30%),** worked out as in 1a,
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

#### Step 3: pricing the note on any night after (here, November 30, 2026)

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

#### Checking the chances and averages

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

#### Notes with coupons or calls

A note that pays coupons or can be called early depends on the path the index
takes, not only where it ends, so its zones can't be listed this way. The app
simulates instead: it makes 20,000 possible paths for the index, using the same
bell curve one check date at a time, applies the note's rules on each date
(pay a coupon, call the note, or carry on), puts each path's payments in
today's dollars, and averages. Calibration works the same way: the bank's
spread from Step 1, and the volatility searched for as in Step 2, with
simulated values in place of the zone tables. The section "Simulation, for
notes with coupons or calls" above walks through one, path by path.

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

## Filling in history (`backfill`)

```bash
python3 notes_desk.py backfill 2026-01-01                  # up to today
python3 notes_desk.py backfill 2026-01-01 --end 2026-11-25
python3 notes_desk.py backfill --no-download               # replay the price files already in feeds/
```

1. **Downloads** every underlier's daily closes for the period, one request per
   underlier, and writes one price file per trading day in `feeds/`. Price
   files already there are kept as they are (they're the record of what was
   loaded); add `--force` to replace them.
2. **Replays** every night in date order, so each coupon, call and maturity
   check is applied on its own date, and prices each one. A note only counts
   from its trade date, and a night only needs prices for the notes in the book
   that night. Each night gets a run-log entry; only the last gets report files.
3. **Checks every note's starting level** against the downloaded close on its
   trade date. Some filings set it a few days earlier, on a "strike date"; a
   match with a close in the 10 days before is listed separately as normal.
   Anything else is flagged: a typo in `real_notes/notes.csv`, or a stock split
   (downloaded history is split-adjusted, filings aren't).
4. **Summarizes:** notes called or matured during the period and nights with
   moves over 20%. It **stops at the first night that fails** (each night
   applies the checks due since the last good one, so carrying on would take
   them at the wrong close), and before any day it couldn't get a close for a
   stock in the book. Fix that night's price file and run backfill again; it's
   safe to repeat.

A full year (about 230 nights) takes about a minute, most of it pricing. The
website's charts and the AI tools' price history then cover the whole period.
Docker's first start replays every price file in `feeds/` the same way.

## The website

```bash
python3 notes_desk.py serve            # then open http://localhost:8000
python3 notes_desk.py serve --port 8080
```

A small website on top of the same database: a dashboard for each night, every
note with filters and sorting, a page per note (terms in plain English, price
chart, payout calculator with the cap and buffer or barrier marked, model value
with its chart and inputs, the note as a bond plus options, schedule, nightly
history), the **Pricing** page (the method, every input, each bank's
spread and each note's calibration), and the run history with a button to run
the nightly job. It uses only Python's built-in web server, so there's nothing
extra to install. With Docker it's already running at http://localhost:8000.

It listens on 127.0.0.1, so only this computer can open it. The run button
carries a code that changes each time the server starts, so another website
can't trigger a run. If the button says "Form expired", reload the page.

It reads the database live, so it shows whatever the latest run wrote, whether
that run came from the timer, the command line, Claude or the button.

### Sharing a snapshot

```bash
python3 notes_desk.py export             # the latest night
python3 notes_desk.py export 2026-11-20  # a particular night
```

writes the dashboard, the notes table, the Pricing page and every note's page
to `export/` as plain HTML files, plus that night's two report files. Open `export/index.html`
in any browser: sorting, filters, charts and the payout calculator all work,
with no server or database. Zip the folder to share it. Each export replaces
the folder's contents. The code is in
`desk/web.py`.

## Ask Claude about the book (MCP)

`python3 notes_desk.py mcp` is an **MCP server**: it lets an AI assistant such
as Claude Desktop or Claude Code answer questions about the book in plain
English, using the app's own numbers. For example:

- "Which Nasdaq-100 notes are below their buffer, and how far?"
- "What does 46661MLN2 pay if the Nasdaq falls another 10% from here?"
- "Summarize last night for an advisor in three sentences."
- "Which notes have a coupon at risk in the next 30 days?"

**The tools** (in `desk/tools.py`): `book_summary`, `find_notes`, `get_note`
(including its model value and how it was calibrated), `payout_at_moves`,
`upcoming_events`, `price_history` and `run_history`, all read-only. One more, `run_nightly`, is off unless you turn it on (below).

**Guardrails:**

- **Read-only by default:** every tool runs on a database connection where
  PostgreSQL itself refuses writes. The assistant can't change notes, prices or
  results unless you start the server with `--allow-runs`.
- **No invented numbers:** payouts come from `note_payout_per_1000()`, the same
  function the nightly job uses, and the server tells the assistant to take
  every number from a tool.
- **Sources:** `get_note` returns the note's SEC filing link, so answers can
  cite it.

The server speaks MCP over standard input and output with Python's standard
library, so there's nothing to install. Your MCP client starts it; you don't
run it yourself.

### Claude Code

```bash
claude mcp add -s user --transport stdio notes-desk -- python3 /full/path/to/notes_desk/notes_desk.py mcp
claude mcp list        # should show notes-desk as connected
```

`-s user` makes the tools available whichever folder you start `claude` in.
Then start `claude` and ask away (`/mcp` shows the server and its tools).

### Claude Desktop (Mac, Windows; Linux beta on Ubuntu and Debian only)

On Fedora and other Linux distributions, use Claude Code instead (above).

In Claude Desktop: **Settings → Developer → Edit Config**, and add (with your
own full path):

```json
{
  "mcpServers": {
    "notes-desk": {
      "command": "python3",
      "args": ["/full/path/to/notes_desk/notes_desk.py", "mcp"]
    }
  }
}
```

Quit Claude Desktop completely and start it again. The tools appear under
**Connectors** in the chat box's "+" menu.

### Using the Docker copy instead

With `docker compose up` running, point the client at the container. The
`-T` matters: it gives the server plain input and output instead of a terminal.
For Claude Code: `claude mcp add -s user --transport stdio notes-desk -- docker compose -f /full/path/to/notes-desk/compose.yaml exec -T app python3 notes_desk.py mcp`.

```json
{
  "mcpServers": {
    "notes-desk": {
      "command": "docker",
      "args": ["compose", "-f", "/full/path/to/notes-desk/compose.yaml",
               "exec", "-T", "app", "python3", "notes_desk.py", "mcp"]
    }
  }
}
```

On a Mac, if Claude Desktop says it can't find `docker`, use its full path,
`/usr/local/bin/docker`.

### Letting Claude run the nightly job (`--allow-runs`)

Start the server with `--allow-runs` and it also offers **`run_nightly`**: it
fetches a day's closes if there's no price file yet, runs the nightly job and
returns its log plus that night's summary. Then you can say *"fetch today's
closes, run the job and tell me what changed"*.

It's the ordinary nightly job, with the same price checks, lock, run log and
reports as `nightly DATE --fetch`, so a run from Claude shows up on the Runs
page and in `run_history` like any other. Rerunning a day is safe. Clients see
it marked as a tool that changes data, and ask before using it unless you've
told them not to. The other tools stay read-only either way.

To switch an existing Claude Code setup over:

```bash
claude mcp remove -s user notes-desk
claude mcp add -s user --transport stdio notes-desk -- python3 /full/path/to/notes_desk/notes_desk.py mcp --allow-runs
```

For Claude Desktop, add `"--allow-runs"` after `"mcp"` in the `args` list.

### Other agent frameworks

The tools don't depend on MCP: `desk/tools.py` has each tool's name,
description, JSON Schema and Python function in `TOOLS`, and `tools.call(name,
arguments)` runs one. A framework with its own tool system needs only a thin
wrapper around those.
