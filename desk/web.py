"""A small local website for the notes desk: python3 notes_desk.py serve

Uses only Python's built-in web server and reads straight from the database,
so it always shows the latest nightly results. It listens on 127.0.0.1 only:
it can be opened from this computer and nowhere else.

Pages
    /                 dashboard for a night (pick the night with ?date=YYYY-MM-DD)
    /notes            every note, with filters and sortable columns
    /note/CUSIP       one note: terms in plain English, price chart, payout
                      calculator, schedule, nightly history, holdings
    /runs             nightly run history, and a form to run the nightly job
    /reports/NAME     the report files in reports/
"""

import contextlib
import datetime
import html
import io
import json
import re
import secrets
import traceback
import urllib.parse
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import REPORTS_DIR, DeskError, db, market_today

TOKEN = secrets.token_urlsafe(16)
STATIC = {"on": False, "date": None}   # set by export(): pages rendered as files   # guards the run form against other websites posting to it

FLAG_LABELS = {
    "likely_call": "Likely call",
    "call_unlikely": "Call date, not called at today's price",
    "coupon_on_track": "Coupon on track",
    "coupon_missed_if_today": "Coupon would be missed",
    "coupon_at_risk": "Coupon at risk",
    "maturing": "Maturing",
    "maturing_with_loss": "Maturing with a loss",
    "below_protection": "Below protection",
}
FLAG_TONE = {"likely_call": "good", "call_unlikely": "neutral", "coupon_on_track": "good", "coupon_missed_if_today": "bad", "coupon_at_risk": "warn",
             "maturing": "neutral", "maturing_with_loss": "bad", "below_protection": "bad"}
TYPE_LABELS = {"income": "Income", "buffered": "Buffered", "trigger_growth": "Trigger growth",
               "protected": "Principal-protected", "dual_directional": "Dual directional",
               "digital": "Digital"}


# --- formatting --------------------------------------------------------------

# Dates without a leading zero ("Feb 8"). strftime's %-d isn't available on
# Windows, so the day is put in by hand.
LONG_DATE, SHORT_DATE, DAY_DATE, FULL_DATE = "%B %-d, %Y", "%b %-d, %Y", "%a %b %-d, %Y", "%A, %B %-d, %Y"


def has_pricing(conn):
    """True once the pricing tables exist (pricing-setup, or any priced night)."""
    return bool(db.scalar(conn, "select to_regclass('note_valuations') is not null"))


def dfmt(d, fmt):
    return d.strftime(fmt.replace("%-d", str(d.day)))


def esc(v):
    return html.escape("" if v is None else str(v))


def pct(v, signed=False, places=1):
    if v is None:
        return "—"
    return f"{float(v) * 100:{'+' if signed else ''}.{places}f}%"


def pct_short(v):
    """A percentage with no trailing zeros: 0.9 -> 90%, 0.875 -> 87.5%, 0.0931 -> 9.31%."""
    return f"{float(v) * 100:.2f}".rstrip("0").rstrip(".") + "%"


def money(v, cents=False):
    if v is None:
        return "—"
    x = float(v)
    text = f"${abs(x):,.2f}" if cents else f"${abs(x):,.0f}"
    return ("−" + text) if x < 0 and text.strip("$0.,") else text


def num(v, places=2):
    if v is None:
        return "—"
    return f"{float(v):,.{places}f}"


def tone(cushion, warn=0.10):
    if cushion is None:
        return "neutral"
    return "bad" if cushion < 0 else "warn" if cushion < warn else "good"


def chip(text, kind="neutral"):
    return f'<span class="chip {kind}">{esc(text)}</span>'


def sort_value(v):
    if isinstance(v, (int, float, Decimal)):
        return str(v)
    if isinstance(v, datetime.date):
        return v.isoformat()
    return esc(v)


def cell(text, value=None, cls=""):
    """A table cell; value is what the column sorts by."""
    v = sort_value(value) if value is not None else ""
    return f'<td class="{cls}" data-v="{v}">{text}</td>'


def date_param(query, conn):
    """The night to show: ?date=, else the latest night with results."""
    raw = (query.get("date") or [""])[0]
    nights = [r[0] for r in db.rows(conn, "select distinct run_date from note_daily_status order by 1 desc")]
    if raw:
        try:
            d = datetime.date.fromisoformat(raw)
        except ValueError:
            raise DeskError(f"'{raw}' isn't a date. Use YYYY-MM-DD.")
        return d, nights
    return (nights[0] if nights else None), nights


# --- layout ------------------------------------------------------------------

CSS = """
:root {
  --bg: #f6f7f9; --panel: #ffffff; --text: #1b1f24; --muted: #5d6673; --line: #e2e5ea;
  --accent: #2459c9; --accent-soft: #e8eefb;
  --good: #1d7a46; --good-soft: #e5f4ec; --warn: #9a6200; --warn-soft: #fdf1dc;
  --bad: #b42318; --bad-soft: #fde8e6; --neutral-soft: #eef0f3;
  --chart-line: #2459c9; --chart-grid: #e8eaee;
}
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    --bg: #111418; --panel: #191d23; --text: #e6e8eb; --muted: #9aa3ae; --line: #2b313a;
    --accent: #7aa2ff; --accent-soft: #1f2a44;
    --good: #5cc98a; --good-soft: #15291f; --warn: #f0b44c; --warn-soft: #2e2413;
    --bad: #ff8a7a; --bad-soft: #341a18; --neutral-soft: #242931;
    --chart-line: #7aa2ff; --chart-grid: #262c34; color-scheme: dark;
  }
}
:root[data-theme="dark"] {
    --bg: #111418; --panel: #191d23; --text: #e6e8eb; --muted: #9aa3ae; --line: #2b313a;
    --accent: #7aa2ff; --accent-soft: #1f2a44;
    --good: #5cc98a; --good-soft: #15291f; --warn: #f0b44c; --warn-soft: #2e2413;
    --bad: #ff8a7a; --bad-soft: #341a18; --neutral-soft: #242931;
    --chart-line: #7aa2ff; --chart-grid: #262c34; color-scheme: dark;
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text);
  font: 14px/1.45 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
header.top { background: var(--panel); border-bottom: 1px solid var(--line); }
header.top .wrap { display: flex; align-items: center; gap: 24px; height: 52px; }
.brand { font-weight: 650; letter-spacing: -0.01em; color: var(--text); }
nav a { color: var(--muted); padding: 15px 2px; margin-right: 14px; border-bottom: 2px solid transparent; }
nav a.on { color: var(--text); border-bottom-color: var(--accent); }
nav a:hover { text-decoration: none; color: var(--text); }
.wrap { max-width: 1320px; margin: 0 auto; padding: 0 20px; }
main.wrap { padding-top: 22px; padding-bottom: 60px; }
#notes th, #notes td { padding: 6px 7px; font-size: 13px; }
#notes th { white-space: normal; vertical-align: bottom; }
h1 { font-size: 22px; margin: 0 0 4px; letter-spacing: -0.01em; }
h2 { font-size: 15px; margin: 0 0 10px; }
.sub { color: var(--muted); margin: 0 0 18px; }
.row { display: flex; gap: 16px; flex-wrap: wrap; align-items: flex-start; }
.grow { flex: 1 1 420px; min-width: 0; }
.panel { background: var(--panel); border: 1px solid var(--line); border-radius: 10px;
  padding: 16px 18px; margin-bottom: 16px; }
.panel > h2:first-child { margin-top: 0; }
.note { color: var(--muted); font-size: 13px; margin: -4px 0 10px; }
.tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; margin-bottom: 16px; }
.tile { background: var(--panel); border: 1px solid var(--line); border-radius: 10px; padding: 12px 14px; }
.tile .k { color: var(--muted); font-size: 12px; }
.tile .v { font-size: 22px; font-weight: 650; font-variant-numeric: tabular-nums; margin-top: 2px; }
.tile .s { color: var(--muted); font-size: 12px; }
.tile.bad .v { color: var(--bad); } .tile.warn .v { color: var(--warn); } .tile.good .v { color: var(--good); }
.scroll { overflow-x: auto; }
table { border-collapse: collapse; width: 100%; }
th, td { padding: 6px 10px; border-bottom: 1px solid var(--line); text-align: left; white-space: nowrap; }
table.wrap td { white-space: normal; }
th { color: var(--muted); font-weight: 550; font-size: 12px; background: var(--panel); position: sticky; top: 0; }
th.sortable { cursor: pointer; user-select: none; }
th.sortable:hover { color: var(--text); }
th.asc::after { content: " ▲"; font-size: 9px; } th.desc::after { content: " ▼"; font-size: 9px; }
td.n, th.n { text-align: right; font-variant-numeric: tabular-nums; }
tr:last-child td { border-bottom: none; }
tbody tr:hover td { background: var(--neutral-soft); }
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 13px; }
.chip { display: inline-block; padding: 1px 8px; border-radius: 99px; font-size: 12px; font-weight: 550;
  background: var(--neutral-soft); color: var(--muted); }
.chip.good { background: var(--good-soft); color: var(--good); }
.chip.warn { background: var(--warn-soft); color: var(--warn); }
.chip.bad { background: var(--bad-soft); color: var(--bad); }
.t-good { color: var(--good); } .t-warn { color: var(--warn); } .t-bad { color: var(--bad); }
.bar { position: relative; height: 8px; width: 120px; background: var(--neutral-soft); border-radius: 4px;
  display: inline-block; vertical-align: middle; margin-left: 8px; overflow: hidden; }
.bar i { position: absolute; top: 0; bottom: 0; }
.banner { border-radius: 10px; padding: 12px 16px; margin-bottom: 16px; border: 1px solid; }
.banner.warn { background: var(--warn-soft); border-color: var(--warn); }
.banner.bad { background: var(--bad-soft); border-color: var(--bad); }
.banner.good { background: var(--good-soft); border-color: var(--good); }
.banner b { display: block; margin-bottom: 4px; }
.snap { background: var(--accent-soft); color: var(--text); font-size: 13px; padding: 7px 0; }
.controls { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; margin-bottom: 12px; }
select, input[type=text], input[type=date], input[type=search] {
  font: inherit; color: var(--text); background: var(--panel); border: 1px solid var(--line);
  border-radius: 7px; padding: 6px 9px; }
button { font: inherit; background: var(--accent); color: #fff; border: 0; border-radius: 7px;
  padding: 7px 14px; cursor: pointer; font-weight: 550; }
button:hover { filter: brightness(1.08); }
label.check { display: inline-flex; gap: 6px; align-items: center; color: var(--muted); }
dl.terms { display: grid; grid-template-columns: max-content 1fr; gap: 6px 18px; margin: 0; }
dl.formula { background: var(--panel2, rgba(127,127,127,.08)); padding: 10px 12px; border-radius: 6px; white-space: pre; overflow-x: auto; font-size: 13px; }
.terms dt { color: var(--muted); } dl.terms dd { margin: 0; font-variant-numeric: tabular-nums; }
.plain { background: var(--accent-soft); border-radius: 8px; padding: 10px 12px; margin: 0 0 14px; }
.plain p { margin: 0 0 6px; } .plain p:last-child { margin: 0; }
pre.log { background: var(--neutral-soft); border-radius: 8px; padding: 12px; overflow-x: auto;
  font-size: 12.5px; white-space: pre; margin: 0; }
svg text { fill: var(--muted); font-size: 11px; font-family: inherit; }
svg .grid { stroke: var(--chart-grid); }
svg .price { stroke: var(--chart-line); fill: none; stroke-width: 2; }
svg .dot { fill: var(--chart-line); }
svg .lvl { stroke-width: 1.2; stroke-dasharray: 5 4; }
svg .lvl.start { stroke: var(--muted); } svg .lvl.prot { stroke: var(--bad); }
svg .lvl.call { stroke: var(--good); } svg .lvl.coupon { stroke: var(--warn); }
svg text.lvl-start { fill: var(--muted); } svg text.lvl-prot { fill: var(--bad); }
svg text.lvl-call { fill: var(--good); } svg text.lvl-coupon { fill: var(--warn); }
svg .lvl.cap { stroke: var(--accent); } svg text.lvl-cap { fill: var(--accent); }
svg .payoff { stroke: var(--chart-line); fill: none; stroke-width: 2.2; }
svg .par { stroke: var(--muted); stroke-dasharray: 3 3; }
svg .marker { stroke: var(--text); stroke-width: 1; stroke-dasharray: 2 3; }
svg .marker-dot { fill: var(--text); }
svg .today { stroke: var(--accent); stroke-width: 1; }
.calc { display: flex; gap: 14px; align-items: center; flex-wrap: wrap; margin-top: 8px; }
.calc input[type=range] { width: 260px; }
.calc .out { font-size: 18px; font-weight: 650; font-variant-numeric: tabular-nums; }
.empty { color: var(--muted); padding: 8px 0; }
@media (max-width: 640px) {
  header.top .wrap { gap: 12px; } nav a { margin-right: 8px; } .wrap { padding: 0 16px; }
  .calc input[type=range] { width: 100%; }
}
"""

SORT_JS = """
document.querySelectorAll('table.sortable').forEach(function (t) {
  t.querySelectorAll('th').forEach(function (th, i) {
    th.classList.add('sortable');
    th.addEventListener('click', function () {
      var asc = !th.classList.contains('asc');
      t.querySelectorAll('th').forEach(function (h) { h.classList.remove('asc', 'desc'); });
      th.classList.add(asc ? 'asc' : 'desc');
      var body = t.tBodies[0], rows = Array.prototype.slice.call(body.rows);
      rows.sort(function (a, b) {
        var x = a.cells[i].dataset.v, y = b.cells[i].dataset.v;
        if (x === '' && y === '') return 0; if (x === '') return 1; if (y === '') return -1;
        var nx = parseFloat(x), ny = parseFloat(y), c;
        var isNum = /^[-+]?(\\d+\\.?\\d*|\\.\\d+)([eE][-+]?\\d+)?$/;   // a real number, not a date like 2026-09-30
        if (isNum.test(x) && isNum.test(y)) c = nx - ny;
        else c = x < y ? -1 : x > y ? 1 : 0;
        return asc ? c : -c;
      });
      rows.forEach(function (r) { body.appendChild(r); });
    });
  });
});
"""


def page(title, body, active="", script="", wide=False):
    links = [("/", "Dashboard", "dash"), ("/notes", "Notes", "notes"), ("/pricing", "Pricing", "pricing"),
             ("/runs", "Runs", "runs")]
    nav = "".join(f'<a href="{h}" class="{"on" if k == active else ""}">{t}</a>' for h, t, k in links)
    snap = (f'<div class="snap"><div class="wrap">Read-only snapshot of the notes desk app, from the nightly run '
            f'for {dfmt(STATIC["date"], LONG_DATE)}. Click any CUSIP for its page.</div></div>') if STATIC["on"] else ""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)} · Notes desk</title>
<style>{CSS}</style></head>
<body>
<header class="top"><div class="wrap"><a class="brand" href="/">Notes desk</a><nav>{nav}</nav></div></header>{snap}
<main class="wrap{" wide" if wide else ""}">{body}</main>
<script>{SORT_JS}{script}</script>
</body></html>"""


def night_picker(path, d, nights, extra=""):
    if not nights or STATIC["on"]:
        return ""
    opts = "".join(f'<option value="{n}"{" selected" if n == d else ""}>{dfmt(n, DAY_DATE)}</option>'
                   for n in nights)
    return (f'<form method="get" action="{path}" class="controls">{extra}'
            f'<label class="check">Night <select name="date" onchange="this.form.submit()">{opts}</select></label>'
            f'</form>')


def table_html(headers, rows_html, cls="sortable", numeric=()):
    th = "".join(f'<th class="{"n" if i in numeric else ""}">{esc(h)}</th>' for i, h in enumerate(headers))
    if not rows_html:
        return '<p class="empty">None.</p>'
    return f'<div class="scroll"><table class="{cls}"><thead><tr>{th}</tr></thead><tbody>{"".join(rows_html)}</tbody></table></div>'


def cushion_bar(c):
    """A small bar: the fill shows the cushion from -30% to +60%, zero marked."""
    if c is None:
        return ""
    lo, hi = -0.30, 0.60
    zero = (0 - lo) / (hi - lo) * 100
    x = (min(max(float(c), lo), hi) - lo) / (hi - lo) * 100
    left, width = (x, zero - x) if x < zero else (zero, x - zero)
    color = {"bad": "var(--bad)", "warn": "var(--warn)", "good": "var(--good)"}[tone(c)]
    return (f'<span class="bar"><i style="left:{left:.1f}%;width:{width:.1f}%;background:{color}"></i>'
            f'<i style="left:{zero:.1f}%;width:1px;background:var(--muted)"></i></span>')


# --- dashboard ---------------------------------------------------------------

def dashboard(conn, query):
    d, nights = date_param(query, conn)
    if d is None:
        return page("Dashboard", """<h1>Dashboard</h1>
<div class="panel"><p>No nightly runs yet.</p>
<p>Run one from the <a href="/runs">Runs</a> page, or with <span class="mono">python3 notes_desk.py nightly DATE --fetch</span>.</p></div>""", "dash")

    run = db.rows(conn, """select status, message, finished_at from job_runs
                           where run_date = %s order by run_id desc limit 1""", (d,))
    out = [f'<h1>Night of {dfmt(d, FULL_DATE)}</h1>',
           f'<p class="sub">From the nightly run for {d}. '
           f'<a href="/reports/morning_{d}.txt">Morning report</a> · '
           f'<a href="/reports/notes_{d}.csv">Every-note CSV</a></p>',
           night_picker("/", d, nights)]

    if run and run[0][0] == "failed":
        out.append(f'<div class="banner bad"><b>The latest run for this night failed.</b>'
                   f'<pre class="log">{esc(run[0][1])}</pre>The figures below are from an earlier successful run.</div>')

    big = db.rows(conn, """
        select m.index_code, p.close, m.close, m.close / p.close - 1
        from market_data m
        cross join lateral (select close from market_data x where x.index_code = m.index_code
                            and x.price_date < m.price_date order by x.price_date desc limit 1) p
        where m.price_date = %s and abs(m.close / p.close - 1) > 0.20
        order by abs(m.close / p.close - 1) desc""", (d,))
    if big:
        items = ", ".join(f"<b style='display:inline'>{esc(u)}</b> {pct(m, True)} ({num(a)} → {num(b)})"
                          for u, a, b, m in big)
        out.append(f'<div class="banner warn"><b>Prices to double-check</b>These moved more than 20% in a day: '
                   f'{items}. Real moves this size happen, but so do bad prices. If one is wrong, fix '
                   f'<span class="mono">feeds/closes_{d}.csv</span> and rerun this night.</div>')

    k = db.rows(conn, """
        select count(*), sum(h.notional),
               count(*) filter (where s.cushion < 0), coalesce(sum(h.notional) filter (where s.cushion < 0), 0),
               count(*) filter (where s.cushion >= 0 and s.cushion < 0.10),
               sum(s.payout_per_1000 * h.notional / 1000)
        from note_daily_status s join holdings h using (note_id)
        where s.run_date = %s""", (d,))[0]
    ev = db.rows(conn, """select count(*) filter (where flag = 'likely_call'),
                                 count(*) filter (where flag in ('coupon_at_risk', 'coupon_missed_if_today')),
                                 count(*) filter (where flag not in ('below_protection'))
                          from events where run_date = %s""", (d,))[0]
    model_tile = ""
    if has_pricing(conn):
        mv = db.rows(conn, """select sum(v.model_value * h.notional / 1000), sum(h.notional), count(distinct v.note_id)
                              from note_valuations v join holdings h using (note_id) where v.run_date = %s""", (d,))[0]
        if mv[0] is not None:
            model_tile = (f'<div class="tile"><div class="k">Model value of the book</div><div class="v">{money(mv[0])}</div>'
                          f'<div class="s">{pct(mv[0] / mv[1] - 1, True)} vs notional ({mv[2]} notes); '
                          f'<a href="/pricing?date={d}">how it\'s priced</a></div></div>')
    out.append(f"""<div class="tiles">
<div class="tile"><div class="k">Notes valued</div><div class="v">{k[0]}</div><div class="s">{money(k[1])} notional</div></div>
<div class="tile {'bad' if k[2] else 'good'}"><div class="k">Below protection</div><div class="v">{k[2]}</div><div class="s">{money(k[3])} notional</div></div>
<div class="tile {'warn' if k[4] else ''}"><div class="k">Within 10% of protection</div><div class="v">{k[4]}</div><div class="s">could slip below on a bad day</div></div>
<div class="tile"><div class="k">Value if all matured today</div><div class="v">{money(k[5])}</div><div class="s">{pct((k[5] or 0) / k[1] - 1 if k[1] else None, True)} vs notional, excl. coupons</div></div>
{model_tile}
<div class="tile {'good' if ev[0] else ''}"><div class="k">Likely calls, next 30 days</div><div class="v">{ev[0]}</div><div class="s">cash coming back early</div></div>
<div class="tile {'warn' if ev[1] else ''}"><div class="k">Coupons at risk</div><div class="v">{ev[1]}</div><div class="s">next 30 days</div></div>
</div>""")

    # Underliers
    rows = db.rows(conn, """
        select i.index_code, i.name, m.close, p.close,
               (select count(*) from notes n where n.index_code = i.index_code and n.status = 'live'),
               (select coalesce(sum(h.notional), 0) from notes n join holdings h using (note_id)
                 where n.index_code = i.index_code and n.status = 'live'),
               (select count(*) from notes n join note_daily_status s on s.note_id = n.note_id and s.run_date = %s
                 where n.index_code = i.index_code and s.cushion < 0)
        from indices i
        left join market_data m on m.index_code = i.index_code and m.price_date = %s
        left join lateral (select close from market_data x where x.index_code = i.index_code
                           and x.price_date < %s order by x.price_date desc limit 1) p on true
        order by 6 desc, 1""", (d, d, d))
    urows = []
    for code, name, close, prev, n, notional, below in rows:
        chg = (close / prev - 1) if close and prev else None
        urows.append("<tr>" + cell(f'<a href="/notes?u={esc(code)}&date={d}" title="{esc(name)}"><b>{esc(code)}</b></a>', code)
                     + cell(num(close), close, "n")
                     + cell(f'<span class="{"t-bad" if chg is not None and chg < 0 else "t-good"}">{pct(chg, True, 2)}</span>', chg, "n")
                     + cell(str(n), n, "n") + cell(money(notional), notional, "n")
                     + cell(chip(str(below), "bad") if below else "0", below, "n") + "</tr>")
    underliers = table_html(["Underlier", "Close", "Day", "Notes", "Notional", "Below protection"],
                            urows, numeric={1, 2, 3, 4, 5})

    # Closest to losing principal
    rows = db.rows(conn, """
        select n.cusip, n.note_type, n.index_code, s.perf, s.cushion, s.payout_per_1000, n.maturity_date
        from notes n join note_daily_status s on s.note_id = n.note_id and s.run_date = %s
        where s.cushion is not null order by s.cushion limit 15""", (d,))
    crows = ["<tr>" + cell(f'<a class="mono" href="/note/{esc(c)}?date={d}">{esc(c)}</a>', c)
             + cell(esc(TYPE_LABELS.get(t, t)), t) + cell(esc(u), u)
             + cell(pct(p, True), p, "n")
             + cell(f'<span class="t-{tone(cu)}">{pct(cu, True)}</span>{cushion_bar(cu)}', cu, "n")
             + cell(money(v, True), v, "n") + cell(str(m), m) + "</tr>"
             for c, t, u, p, cu, v, m in rows]
    closest = table_html(["CUSIP", "Type", "Linked to", "Since start", "Cushion", "Per $1,000 today", "Matures"],
                         crows, numeric={3, 4, 5})

    # Events
    rows = db.rows(conn, """
        select e.obs_date, n.cusip, n.index_code, e.kind, e.flag, e.notional,
               s.cushion, s.coupon_cushion, s.dist_to_call
        from events e join notes n using (note_id)
        join note_daily_status s on s.note_id = e.note_id and s.run_date = e.run_date
        where e.run_date = %s and e.flag <> 'below_protection'
        order by e.obs_date, e.notional desc""", (d,))
    erows = []
    for od, c, u, kind, flag, notional, cu, ccu, dc in rows:
        measure = {"likely_call": ("above call trigger", dc), "call_unlikely": ("vs call trigger", dc),
                   "coupon_on_track": ("above coupon barrier", ccu), "coupon_at_risk": ("above coupon barrier", ccu),
                   "coupon_missed_if_today": ("above coupon barrier", ccu)}.get(flag, ("cushion", cu))
        erows.append("<tr>" + cell(str(od), od) + cell(f'<a class="mono" href="/note/{esc(c)}?date={d}">{esc(c)}</a>', c)
                     + cell(esc(u), u) + cell(chip(FLAG_LABELS.get(flag, flag), FLAG_TONE.get(flag, "neutral")), flag)
                     + cell(f'{pct(measure[1], True)} <span class="note">{measure[0]}</span>', measure[1], "n")
                     + cell(money(notional), notional, "n") + "</tr>")
    events = table_html(["Date", "CUSIP", "Linked to", "What", "Distance", "Notional"], erows, numeric={4, 5})

    rows = db.rows(conn, """select a.name, c.index_code, c.exposure, c.pct, c.limit_pct
                            from concentration_breaches c join advisors a using (advisor_id)
                            where c.run_date = %s order by c.pct desc""", (d,))
    conc = table_html(["Advisor", "Linked to", "Exposure", "Share of book", "Limit"],
                      ["<tr>" + cell(esc(a), a) + cell(esc(u), u) + cell(money(e), e, "n")
                       + cell(f'<span class="t-bad">{pct(p, places=0)}</span>', p, "n")
                       + cell(pct(l, places=0), l, "n") + "</tr>" for a, u, e, p, l in rows], numeric={2, 3, 4})

    out.append(f"""<div class="panel"><h2>Closest to losing principal</h2>
<p class="note">Cushion: how much further the underlier can fall before principal is lost at maturity. Negative means it's already past that point. <a href="/notes?date={d}">All notes →</a></p>{closest}</div>
<div class="row">
<div class="grow"><div class="panel"><h2>Underliers</h2>
<p class="note">Click one to see the notes linked to it.</p>{underliers}</div></div>
<div class="grow"><div class="panel"><h2>Coming up in the next 30 days</h2>
<p class="note">Every coupon, call and final-valuation date, and how each looks at this night's close.</p>{events}</div>
<div class="panel"><h2>Concentration breaches</h2>{conc}</div></div>
</div>""")
    return page(f"Night of {d}", "".join(out), "dash")


# --- all notes ---------------------------------------------------------------

NOTES_FILTER_JS = """
(function () {
  var f = document.getElementById('filters'); if (!f) return;
  var rows = Array.prototype.slice.call(document.querySelectorAll('#notes tbody tr'));
  function apply() {
    var t = f.type.value, u = f.u.value, q = f.q.value.trim().toLowerCase(), below = f.below.checked, shown = 0;
    rows.forEach(function (r) {
      var ok = (!t || r.dataset.type === t) && (!u || r.dataset.u === u) &&
               (!q || r.dataset.text.indexOf(q) >= 0) && (!below || r.dataset.below === '1');
      r.style.display = ok ? '' : 'none'; if (ok) shown++;
    });
    document.getElementById('count').textContent = shown + ' of ' + rows.length + ' notes';
  }
  var h = location.hash.slice(1);   // notes.html#NDX opens filtered to one underlier
  if (h && f.u.querySelector('option[value="' + h + '"]')) f.u.value = h;
  ['change', 'input'].forEach(function (ev) { f.addEventListener(ev, apply); });
  f.addEventListener('submit', function (e) { e.preventDefault(); });
  apply();
})();
"""


def notes_page(conn, query):
    d, nights = date_param(query, conn)
    rows = db.rows(conn, """
        select n.cusip, i.name, n.note_type, n.index_code, n.trade_date, n.maturity_date, n.initial_level,
               s.index_level, s.perf, s.cushion, s.coupon_cushion, s.dist_to_call, s.payout_per_1000,
               (select min(o.obs_date) from observation_dates o where o.note_id = n.note_id and o.obs_date > %s),
               n.status,
               (select string_agg(o.kind, ' + ' order by o.kind) from observation_dates o
                where o.note_id = n.note_id and o.obs_date = (select min(x.obs_date) from observation_dates x
                                                              where x.note_id = n.note_id and x.obs_date > %s)),
               {model}
        from notes n join issuers i using (issuer_id)
        left join note_daily_status s on s.note_id = n.note_id and s.run_date = %s
        where %s::date is null or n.trade_date <= %s::date   -- only notes in the book that night
        order by s.cushion nulls last, n.cusip""".replace("{model}",
            "(select v.model_value from note_valuations v where v.note_id = n.note_id and v.run_date = s.run_date)"
            if has_pricing(conn) else "null::numeric"), (d, d, d, d, d))
    pick_u = (query.get("u") or [""])[0]
    pick_t = (query.get("type") or [""])[0]
    underliers = sorted({r[3] for r in rows})
    types = sorted({r[2] for r in rows})

    trs = []
    for (c, issuer, t, u, td, md, init, close, perf, cu, ccu, dc, pay, nxt, status, nxt_kind, model) in rows:
        text = " ".join(str(x) for x in (c, issuer, t, u)).lower()
        trs.append(f'<tr data-type="{esc(t)}" data-u="{esc(u)}" data-text="{esc(text)}" '
                   f'data-below="{1 if cu is not None and cu < 0 else 0}">'
                   + cell(f'<a class="mono" href="/note/{esc(c)}?date={d or ""}">{esc(c)}</a>'
                          + ("" if status == "live" else " " + chip(status, "good")), c)
                   + cell(esc(issuer.replace(" Financial Company LLC", "").replace(", Inc.", "")), issuer)
                   + cell(esc(TYPE_LABELS.get(t, t)), t) + cell(esc(u), u)
                   + cell(str(td), td)
                   + cell(num(init), init, "n") + cell(num(close), close, "n")
                   + cell(pct(perf, True), perf, "n")
                   + cell(f'<span class="t-{tone(cu)}">{pct(cu, True)}</span>' if cu is not None else "—", cu, "n")
                   + cell(pct(ccu, True) if ccu is not None else "—", ccu, "n")
                   + cell(pct(dc, True) if dc is not None else "—", dc, "n")
                   + cell(money(pay, True), pay, "n")
                   + cell(money(model, True) if model is not None else "—", model, "n")
                   + cell(f'{nxt} <span class="note">{esc(nxt_kind)}</span>' if nxt else "—", nxt)
                   + cell(str(md), md) + "</tr>")

    topts = '<option value="">All types</option>' + "".join(
        f'<option value="{esc(t)}"{" selected" if t == pick_t else ""}>{esc(TYPE_LABELS.get(t, t))}</option>' for t in types)
    uopts = '<option value="">All underliers</option>' + "".join(
        f'<option value="{esc(u)}"{" selected" if u == pick_u else ""}>{esc(u)}</option>' for u in underliers)
    head = ["CUSIP", "Issuer", "Type", "Linked to", "Start date", "Start level", "Close", "Since start", "Cushion",
            "Coupon cushion", "Vs call", "Per $1,000 at maturity", "Model value", "Next check", "Matures"]
    body = f"""<h1>Notes</h1>
<p class="sub">{f"Values from the night of {d}." if d else "No nightly runs yet, so values are blank."}
Click a column to sort. Click a CUSIP for the full picture.</p>
{night_picker("/notes", d, nights)}
<div class="panel">
<form id="filters" class="controls">
  <select name="type">{topts}</select>
  <select name="u">{uopts}</select>
  <input type="search" name="q" placeholder="Search CUSIP or issuer" aria-label="Search">
  <label class="check"><input type="checkbox" name="below"> Below protection only</label>
  <span id="count" class="note" style="margin:0 0 0 auto"></span>
</form>
<div class="scroll"><table id="notes" class="sortable"><thead><tr>
{"".join(f'<th class="{"n" if 5 <= i <= 12 else ""}">{h}</th>' for i, h in enumerate(head))}
</tr></thead><tbody>{"".join(trs)}</tbody></table></div></div>"""
    return page("Notes", body, "notes", NOTES_FILTER_JS)


# --- one note ----------------------------------------------------------------

def type_label(n):
    """The note's type, naming the two kinds that share another type's payout."""
    if n.get("fdic_insured"):
        return "Principal-protected (market-linked CD)"
    if n["note_type"] == "buffered" and n.get("buffer_pct") is not None and not n["buffer_pct"]:
        return "Leveraged, no protection"
    return TYPE_LABELS.get(n["note_type"], n["note_type"])


def plain_terms(n):
    """The note's payout in plain English."""
    u = esc(n["index_code"])
    p = []
    if n["note_type"] == "income":
        cb = n["coupon_barrier_pct"] or n["barrier_pct"]
        p.append(f"<b>Coupons:</b> {pct(n['coupon_rate'], places=2)} a year, paid on each coupon date that {u} "
                 f"closes at or above {pct_short(cb)} of its start "
                 f"({num(n['initial_level'] * cb)})."
                 + (" Missed coupons are paid later if it gets back above (memory coupon)." if n["memory_coupon"] else ""))
    elif n["note_type"] == "digital":
        dl = n["digital_level_pct"] or 1
        where = ("at or above its start" if dl == 1
                 else f"at or above {pct_short(dl)} of its start ({num(n['initial_level'] * dl)})")
        p.append(f"<b>Upside:</b> a fixed {pct(n['digital_return'], places=2)} return "
                 f"({money(1000 * (1 + n['digital_return']), True)} per $1,000) if {u} ends {where}, "
                 f"however much it rises.")
    elif n["note_type"] == "dual_directional" and n["digital_return"] is not None:
        p.append(f"<b>Upside:</b> a fixed {pct(n['digital_return'], places=2)} return "
                 f"({money(1000 * (1 + n['digital_return']), True)} per $1,000) if {u} ends at or above its start, "
                 f"however much it rises.")
    else:
        cap = f", capped at a {pct(n['cap_pct'], places=2)} total gain" if n["cap_pct"] is not None else ", with no cap"
        part = float(n["participation"])
        p.append(f"<b>Upside:</b> {'the same as' if part == 1 else f'{part:g}× '} the gain in {u}{cap}.")
    if n["note_type"] == "dual_directional":
        p.append(f"<b>A fall paid as a gain:</b> if {u} ends below its start but no lower than "
                 f"{pct_short(n['protection_pct'])} of it ({num(n['initial_level'] * n['protection_pct'])}), "
                 f"you gain what it fell: down 8% pays +8%, up to {pct_short(1 - n['protection_pct'])}.")
    if n["autocall_pct"] is not None:
        prem = f", paying a {pct(n['call_premium'], places=2)} return" if n["call_premium"] else ""
        p.append(f"<b>Early call:</b> repaid early{prem} if {u} closes at or above {pct_short(n['autocall_pct'])} "
                 f"of its start ({num(n['initial_level'] * n['autocall_pct'])}) on a call date.")
    if n["note_type"] in ("income", "trigger_growth") or (
            n["note_type"] in ("dual_directional", "digital") and n["barrier_pct"] is not None):
        p.append(f"<b>At maturity:</b> all your money back if {u} is at or above {pct_short(n['barrier_pct'])} "
                 f"of its start ({num(n['initial_level'] * n['barrier_pct'])}). Below that, the protection is gone "
                 f"and you lose the full fall from the start (a barrier).")
    elif n["buffer_pct"] is not None and not n["buffer_pct"]:
        p.append(f"<b>Downside:</b> no protection. Below the start you lose the full fall, one for one "
                 f"(down 20% pays $800).")
    elif n["buffer_pct"] is not None:
        rate = float(n["downside_rate"] or 1)
        more = f", each 1% costing {rate:.4g}%" if rate != 1 else ", one for one"
        p.append(f"<b>Downside:</b> the first {pct_short(n['buffer_pct'])} of a fall costs nothing (a buffer). "
                 f"Beyond {num(n['initial_level'] * (1 - n['buffer_pct']))} you lose the further fall{more}.")
    elif n["note_type"] == "protected":
        p.append("<b>Downside:</b> none at maturity. You get at least $1,000 per $1,000 back, whatever happens"
                 + ("." if n.get("fdic_insured") else " (as long as the issuer can pay)."))
    if n.get("fdic_insured"):
        p.append(f"<b>A market-linked CD:</b> a deposit at <b>{esc(n['issuer'])}</b>, insured by the FDIC up to "
                 f"its limits ($250,000 per depositor, per bank, counting all their deposits there). Any amount "
                 f"above the limit, and the market-linked gain, depend on the bank being able to pay.")
    else:
        p.append(f"All of this depends on <b>{esc(n['issuer'])}</b> being able to pay.")
    return "".join(f"<p>{x}</p>" for x in p)


def svg_price_chart(points, levels, width=640, height=260):
    """Line chart of closes, with dashed lines at the note's key levels."""
    if not points:
        return '<p class="empty">No prices yet.</p>'
    pad_l, pad_r, pad_t, pad_b = 58, 120, 12, 26
    xs = [p[0].toordinal() for p in points]
    vals = [float(p[1]) for p in points] + [float(v) for _, v, _ in levels]
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or hi * 0.1
    lo, hi = lo - span * 0.08, hi + span * 0.08
    x0, x1 = min(xs), max(xs) if max(xs) > min(xs) else min(xs) + 1
    W, H = width - pad_l - pad_r, height - pad_t - pad_b

    def X(o): return pad_l + (o - x0) / (x1 - x0) * W
    def Y(v): return pad_t + (hi - float(v)) / (hi - lo) * H

    out = [f'<svg viewBox="0 0 {width} {height}" width="100%" role="img" aria-label="Price chart">']
    for i in range(5):
        v = lo + (hi - lo) * i / 4
        out.append(f'<line class="grid" x1="{pad_l}" x2="{pad_l + W}" y1="{Y(v):.1f}" y2="{Y(v):.1f}"/>'
                   f'<text x="{pad_l - 6}" y="{Y(v) + 4:.1f}" text-anchor="end">{v:,.0f}</text>')
    for o, anchor in ((x0, "start"), (x1, "end")):
        out.append(f'<text x="{X(o):.1f}" y="{height - 6}" text-anchor="{anchor}">'
                   f'{dfmt(datetime.date.fromordinal(o), SHORT_DATE)}</text>')
    for label, v, cls in levels:
        out.append(f'<line class="lvl {cls}" x1="{pad_l}" x2="{pad_l + W}" y1="{Y(v):.1f}" y2="{Y(v):.1f}"/>'
                   f'<text class="lvl-{cls}" x="{pad_l + W + 6}" y="{Y(v) + 4:.1f}">{esc(label)} {float(v):,.0f}</text>')
    path = " ".join(f"{'M' if i == 0 else 'L'}{X(x):.1f},{Y(v):.1f}" for i, (x, (_, v)) in enumerate(zip(xs, points)))
    out.append(f'<path class="price" d="{path}"/>')
    if len(points) <= 40:   # dots only while there are few enough to see
        for x, (_, v) in zip(xs, points):
            out.append(f'<circle class="dot" cx="{X(x):.1f}" cy="{Y(v):.1f}" r="3"/>')
    out.append("</svg>")
    return "".join(out)


def payoff_marks(n):
    """The payout chart's labelled levels: [(move in %, label, css class)]."""
    marks = []
    part = float(n["participation"]) if n.get("participation") is not None else 0.0
    if n.get("digital_return") is not None:
        dr = float(n["digital_return"])
        dl = float(n.get("digital_level_pct") or 1)
        marks.append(((dl - 1) * 100 if dl != 1 else 0.0001,
                      f"Fixed {pct(dr, True, 2)}, ${1000 * (1 + dr):,.2f}", "cap"))
    elif n["note_type"] != "income":
        if n.get("cap_pct") is not None and part:
            cap = float(n["cap_pct"])
            marks.append((cap / part * 100, f"Cap: {pct(cap, True, 2)} max, ${1000 * (1 + cap):,.2f}", "cap"))
        else:
            marks.append((None, "No cap", "cap"))
    if n.get("buffer_pct") is not None and float(n["buffer_pct"]) > 0:
        marks.append((-float(n["buffer_pct"]) * 100, f"Buffer -{pct_short(n['buffer_pct'])}", "prot"))
    elif n.get("barrier_pct") is not None:
        marks.append(((float(n["barrier_pct"]) - 1) * 100, f"Barrier -{pct_short(1 - float(n['barrier_pct']))}", "prot"))
    return marks


def svg_payoff(curve, today_move, width=640, height=260, marks=()):
    """Payout per $1,000 at maturity against the underlier's move from its start,
    with dashed lines at the cap and the buffer or barrier."""
    pad_l, pad_r, pad_t, pad_b = 58, 16, 12, 28
    W, H = width - pad_l - pad_r, height - pad_t - pad_b
    mlo, mhi = curve[0][0], curve[-1][0]
    vals = [float(v) for _, v in curve]
    lo, hi = min(min(vals), 900) * 0.95, max(max(vals), 1100) * 1.03

    def X(m): return pad_l + (m - mlo) / (mhi - mlo) * W
    def Y(v): return pad_t + (hi - v) / (hi - lo) * H

    out = [f'<svg id="payoff" viewBox="0 0 {width} {height}" width="100%" role="img" aria-label="Payout chart" '
           f'data-mlo="{mlo}" data-mhi="{mhi}" data-lo="{lo}" data-hi="{hi}" data-padl="{pad_l}" '
           f'data-padt="{pad_t}" data-w="{W}" data-h="{H}">']
    for v in range(0, 3001, 200):
        if lo <= v <= hi:
            out.append(f'<line class="grid" x1="{pad_l}" x2="{pad_l + W}" y1="{Y(v):.1f}" y2="{Y(v):.1f}"/>'
                       f'<text x="{pad_l - 6}" y="{Y(v) + 4:.1f}" text-anchor="end">${v:,}</text>')
    for m in range(-80, 101, 20):
        if mlo <= m <= mhi:
            out.append(f'<text x="{X(m):.1f}" y="{height - 8}" text-anchor="middle">{m:+d}%</text>')
    out.append(f'<line class="par" x1="{pad_l}" x2="{pad_l + W}" y1="{Y(1000):.1f}" y2="{Y(1000):.1f}"/>')
    row = 0
    for m, label, cls in marks:
        if m is None:            # no level to draw, just say so
            out.append(f'<text class="lvl-{cls}" x="{pad_l + W - 4}" y="{pad_t + H - 8}" text-anchor="end">{esc(label)}</text>')
            continue
        if not mlo <= m <= mhi:
            continue
        anchor = "end" if X(m) > pad_l + W * 0.6 else "start"
        dx = -4 if anchor == "end" else 4
        out.append(f'<line class="lvl {cls}" x1="{X(m):.1f}" x2="{X(m):.1f}" y1="{pad_t}" y2="{pad_t + H}"/>'
                   f'<text class="lvl-{cls}" x="{X(m) + dx:.1f}" y="{pad_t + H - 8 - 14 * row}" '
                   f'text-anchor="{anchor}">{esc(label)}</text>')
        row += 1
    path = " ".join(f"{'M' if i == 0 else 'L'}{X(m):.1f},{Y(float(v)):.1f}" for i, (m, v) in enumerate(curve))
    out.append(f'<path class="payoff" d="{path}"/>')
    if today_move is not None and mlo <= today_move <= mhi:
        out.append(f'<line class="today" x1="{X(today_move):.1f}" x2="{X(today_move):.1f}" '
                   f'y1="{pad_t}" y2="{pad_t + H}"/>'
                   f'<text x="{X(today_move) + 4:.1f}" y="{pad_t + 10}" style="fill:var(--accent)">today</text>')
    out.append(f'<line id="pm-line" class="marker" x1="0" x2="0" y1="{pad_t}" y2="{pad_t + H}"/>'
               f'<circle id="pm-dot" class="marker-dot" r="4.5" cx="0" cy="0"/></svg>')
    return "".join(out)


PAYOFF_JS = """
(function () {
  var s = document.getElementById('payoff'); if (!s) return;
  var curve = JSON.parse(document.getElementById('curve').textContent);
  var r = document.getElementById('move'), lbl = document.getElementById('move-lbl'),
      out = document.getElementById('pay-out'), lvl = document.getElementById('lvl-out');
  var d = s.dataset, mlo = +d.mlo, mhi = +d.mhi, lo = +d.lo, hi = +d.hi,
      pl = +d.padl, pt = +d.padt, w = +d.w, h = +d.h, start = +r.dataset.start;
  function X(m) { return pl + (m - mlo) / (mhi - mlo) * w; }
  function Y(v) { return pt + (hi - v) / (hi - lo) * h; }
  function show() {
    var m = +r.value, v = curve[m - mlo][1];
    lbl.textContent = (m > 0 ? '+' : '') + m + '%';
    out.textContent = '$' + v.toLocaleString(undefined, {minimumFractionDigits: 2, maximumFractionDigits: 2});
    lvl.textContent = (start * (1 + m / 100)).toLocaleString(undefined, {maximumFractionDigits: 2});
    var pl_ = document.getElementById('pm-line'), dot = document.getElementById('pm-dot');
    pl_.setAttribute('x1', X(m)); pl_.setAttribute('x2', X(m));
    dot.setAttribute('cx', X(m)); dot.setAttribute('cy', Y(v));
  }
  r.addEventListener('input', show); show();
})();
"""


def model_value_tile(val, cal):
    if not val:
        return ""
    mv, err = val[0], val[1]
    est = f"issuer's estimate at issue {money(cal[0], True)}" if cal and cal[0] is not None else "no estimate in the filing"
    return (f'<div class="tile"><div class="k">Model value per $1,000</div><div class="v">{money(mv, True)}</div>'
            f'<div class="s">{est}{f" · ±{float(err):.2f} (simulation)" if err else ""}</div></div>')


def model_value_panel(n, val, vhist, cal, d):
    if not val and not vhist:
        return ""
    parts = ['<div class="panel"><h2>Model value since the trade date</h2>'
             '<p class="note">What the issuer\'s own pricing method would say each night, given the inputs below: '
             'the note\'s expected payout, discounted at the issuer\'s rate. Not a price a dealer would pay. '
             '<a href="/pricing">How it\'s priced</a></p>']
    if vhist:
        lv = [("Principal", 1000, "start")]
        if cal and cal[0] is not None:
            lv.append(("At issue", float(cal[0]), "call"))
        parts.append(svg_price_chart([(r, v) for r, v in vhist], lv))
    if val:
        mv, err, delta, vega, vol, div, rate, spread, method, market_vol = val
        source = cal[2] if cal else ""
        gap = float(cal[5] or 0) if cal else 0.0
        bank = esc(cal[8]) if cal else "the issuer"
        if source == "anchor":
            vol_text = f"{pct(vol, places=1)}: the market's, as this note's value hardly depends on it"
            spread_text = (f"{float(spread) * 10000:,.0f} bp, its own: solved so the model matches the issuer's "
                           f"estimated value on the trade date (it helps set {bank}'s spread)")
        else:
            vol_text = (f"{pct(vol, places=1)} = the market's {pct(market_vol, places=1)} "
                        f"{'+' if gap >= 0 else '−'} {abs(gap) * 100:.1f} points from {bank}'s own pricing"
                        if market_vol is not None else pct(vol, places=1))
            spread_text = f"{float(spread) * 10000:,.0f} bp, {bank}'s (from protected notes, which barely depend on volatility)"
        if cal and cal[6]:
            vol_text += f' {chip("check", "warn")} <span class="note">{esc(cal[6])}</span>'
        rows = [("Moves per 1% in " + esc(n["index_code"]), f"{money(delta, True)} per $1,000" if delta is not None else "—"),
                ("Moves per volatility point", f"{money(vega, True)} per $1,000" if vega is not None else "—"),
                ("Volatility used", vol_text),
                ("Dividend yield", pct(div, places=2)),
                ("Treasury rate to maturity", pct(rate, places=2)),
                ("Spread over Treasuries", spread_text),
                ("Method", "exact (paid only at maturity)" if method == "exact" else
                 f"Monte Carlo, {pricing_paths():,} paths (±{float(err):.2f})")]
        parts.append('<dl class="terms">' + "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in rows) + "</dl>")
    parts.append("</div>")
    return "".join(parts)


def replication_pieces(conn, n, d, level):
    """This note as a bond plus options on night d: (pieces, static, vol), or
    None when it can't be priced (no calibration, no market inputs)."""
    from . import pricing
    from .valuation import Inputs
    if not pricing.available():
        return None
    cal = db.rows(conn, "select spread, vol_offset from note_calibrations where note_id = %s", (n["note_id"],))
    if not cal or level is None:
        return None
    spread, offset = float(cal[0][0]), float(cal[0][1] or 0)
    inputs = Inputs(conn)
    note = inputs.notes[n["note_id"]]
    mkt, _ = inputs.market(note, d, level, offset)
    if mkt is None:
        return None
    try:
        pieces, static = pricing.replication(note, inputs.schedule.get(n["note_id"], []), mkt, spread)
    except pricing.PricingError:
        return None
    return pieces, static, mkt.vol


def replication_panel(n, rep, val):
    """'What it's made of': the bond and options, with what each is worth."""
    if not rep:
        return ""
    pieces, static, vol = rep
    u, start = esc(n["index_code"]), float(n["initial_level"])
    prot = "buffer" if n["buffer_pct"] is not None else "barrier"
    dual = n["note_type"] == "dual_directional"

    def strike(k):
        places = 0 if abs(k * 100 - round(k * 100)) < 1e-6 else 1
        return f"{num(start * k)} <span class=\"note\">({pct(k, places=places)} of start)</span>"

    income = n["note_type"] == "income"
    rows, coupons = [], [p for p in pieces if p["kind"] == "digital call" and income]
    for p in pieces:
        k, side, amt = p["strike"], p["side"], p["amount"]
        if p["kind"] == "bond":
            what = (f"<b>Insured deposit</b> at {esc(n['issuer'])}: pays $1,000 on {p['date']}"
                    if n.get("fdic_insured") else f"<b>Bond</b> from {esc(n['issuer'])}: pays $1,000 on {p['date']}")
            rows.append((what, "—", money(amt), p["value"]))
        elif p["kind"] == "call":
            what = ("<b>Buy a call</b>: the gain above the start" if side > 0
                    else "<b>Sell a call</b>: gives up gains past the cap")
            rows.append((what, strike(k), f"on {money(amt)} of {u}", p["value"]))
        elif p["kind"] == "put":
            if side < 0:
                what = (f"<b>Sell puts</b>: end the gain on a fall at the {prot}, and the losses below it" if dual
                        else "<b>Sell a put</b>: every loss below the start" if k == 1
                        else f"<b>Sell a put</b>: the losses below the {prot}")
            else:
                what = ("<b>Buy a put</b> at the start: pays the fall as a gain" if dual and k == 1
                        else "<b>Buy a put</b>: losses stop at $0")
            rows.append((what, strike(k), f"on {money(amt)} of {u}", p["value"]))
        elif p["kind"] == "digital put":
            what = (f"<b>Sell a digital put</b>: the gain on a fall disappears below the {prot}"
                    + (" (and the protection with it)" if prot == "barrier" else "") if dual
                    else f"<b>Sell a digital put</b>: the protection disappears below the {prot}")
            rows.append((what, strike(k), f"pays {money(amt, True)} if below", p["value"]))
        elif p["kind"] == "digital call" and not income:
            what = f"<b>Buy a digital call</b>: the fixed return, if {u} ends at or above the strike"
            rows.append((what, strike(k), f"pays {money(amt, True)} if above", p["value"]))
    if coupons:
        c = coupons[0]
        rows.append((f"<b>Buy {len(coupons)} digital calls</b>: one per coupon date left, each paying the coupon "
                     f"if {u} is at or above the coupon barrier",
                     strike(c["strike"]), f"{money(c['amount'], True)} each", sum(p["value"] for p in coupons)))
    total = sum(p["value"] for p in pieces)
    body = "".join(f"<tr><td>{w}</td><td class=\"n\">{s}</td><td class=\"n\">{z}</td>"
                   f"<td class=\"n\">{money(v, True)}</td></tr>" for w, s, z, v in rows)
    if static:
        foot = (f'<tr><td><b>Total: the model value</b></td><td></td><td></td>'
                f'<td class="n"><b>{money(total, True)}</b></td></tr>')
        lead = "Paid only at maturity, so these pieces are the whole note: they add up exactly to its model value."
    else:
        mv = float(val[0]) if val else None
        feats = [x for x, on in (("the early call", n["autocall_pct"] is not None),
                                 ("memory coupons", n["note_type"] == "income" and n["memory_coupon"])) if on]
        foot = f'<tr><td>Total of these pieces</td><td></td><td></td><td class="n">{money(total, True)}</td></tr>'
        if mv is not None and feats:
            foot += (f'<tr><td>{esc(" and ".join(feats)).capitalize()}: the rest of the model value</td><td></td><td></td>'
                     f'<td class="n">{money(mv - total, True)}</td></tr>'
                     f'<tr><td><b>Model value</b> (from the simulation)</td><td></td><td></td>'
                     f'<td class="n"><b>{money(mv, True)}</b></td></tr>')
        lead = (f"These pieces are the note as if {' and '.join(feats) or 'nothing'} didn't exist. "
                + ("A call can end the note on any call date, which cancels every piece that comes after it, so it "
                   "can't be written as fixed options; the simulation values it, and the difference is shown below."
                   if feats else "With no call or memory, they're the whole note."))
    return (f'<div class="panel"><h2>What it\'s made of: a bond plus options</h2>'
            f'<p class="note">{lead} Each option is valued with Black–Scholes at the note\'s volatility '
            f'({pct(vol, places=1)}) and '
            + ('discounted at the Treasury rate, since the deposit is FDIC-insured. ' if n.get("fdic_insured")
               else f'discounted at {esc(n["issuer"])}\'s rate, since the bank owes every piece. ')
            + f'<b>Buy</b> = the investor owns it; <b>sell</b> = the investor has sold it to the bank, which is how the '
            f'note pays for its gains or coupons. Values per $1,000 of the note.</p>'
            f'<div class="scroll"><table class="wrap"><thead><tr><th>Piece</th><th class="n">Strike</th><th class="n">Size</th>'
            f'<th class="n">Value</th></tr></thead><tbody>{body}{foot}</tbody></table></div></div>')


def pricing_paths():
    from .pricing import PATHS
    return PATHS


def note_page(conn, cusip, query):
    d, nights = date_param(query, conn)
    headers, found = db.query(conn, """
        select n.*, i.name as issuer, x.name as underlier_name
        from notes n join issuers i using (issuer_id) join indices x using (index_code)
        where n.cusip = %s""", (cusip,))
    if not found:
        return None
    n = dict(zip(headers, found[0]))

    st = db.rows(conn, """select index_level, perf, cushion, coupon_cushion, dist_to_call, payout_per_1000
                          from note_daily_status where note_id = %s and run_date = %s""", (n["note_id"], d))
    st = st[0] if st else None

    prices = db.rows(conn, """select price_date, close from market_data
                              where index_code = %s and price_date > %s order by price_date""",
                     (n["index_code"], n["trade_date"]))
    # The start joins the line only when prices begin soon after it; a note traded
    # before the price history (an older CD, say) starts at the first close instead.
    near = prices and (prices[0][0] - n["trade_date"]).days <= 10
    points = ([(n["trade_date"], n["initial_level"])] if near or not prices else []) + list(prices)
    init = n["initial_level"]
    levels = [("Start", init, "start")]
    if n["protection_pct"] is not None and n["protection_pct"] < 1:
        levels.append(("Buffer" if n["buffer_pct"] is not None else "Barrier", init * n["protection_pct"], "prot"))
    if n["note_type"] == "digital" and (n["digital_level_pct"] or 1) != n["protection_pct"]:
        levels.append(("Digital", init * (n["digital_level_pct"] or 1), "cap"))
    if n["autocall_pct"] is not None:
        levels.append(("Call", init * n["autocall_pct"], "call"))
    if n["note_type"] != "income" and n["cap_pct"] is not None and n["participation"] and n["digital_return"] is None:
        # Where the gain stops: the underlier's level at which the cap is reached.
        levels.append(("Cap", init * (1 + n["cap_pct"] / n["participation"]), "cap"))
    cb = n["coupon_barrier_pct"]
    if n["note_type"] == "income" and cb is not None and cb != n["barrier_pct"]:
        levels.append(("Coupon", init * cb, "coupon"))
    levels = [(lbl, v, cls) for lbl, v, cls in levels if not (cls == "call" and n["autocall_pct"] == 1)]

    marks = payoff_marks(n)
    top = max([100] + [min(300, int(m) // 10 * 10 + 30) for m, _, _ in marks if m is not None])
    curve = [(int(m), float(v)) for m, v in db.rows(conn, """
        select m, note_payout_per_1000(n, n.initial_level * (1 + m / 100.0))
        from notes n, generate_series(-80, %s) m where n.cusip = %s order by m""", (top, cusip))]
    today_move = round(float(st[1]) * 100) if st else None
    start_move = max(-80, min(100, today_move if today_move is not None else 0))

    obs = db.rows(conn, """select obs_date, string_agg(kind, ' + ' order by kind) from observation_dates
                           where note_id = %s group by obs_date order by obs_date""", (n["note_id"],))
    today = d or datetime.date.today()
    next_d = next((od for od, _ in obs if od > today), None)
    next_call = db.scalar(conn, """select min(obs_date) from observation_dates
                                   where note_id = %s and kind = 'call' and obs_date > %s""", (n["note_id"], today))
    if next_call is None:
        call_text, call_soon = "no call dates left", False
    else:
        call_soon = (next_call - today).days <= 30
        call_text = (f"would be called if it closes here on {dfmt(next_call, SHORT_DATE)}" if st and st[4] is not None and st[4] >= 0
                     else f"below the call level; next call date {dfmt(next_call, SHORT_DATE)}")
        if not call_soon:
            call_text += f" ({(next_call - today).days} days away)"
    obs_rows = []
    for od, kinds in obs:
        cls = "t-good" if od == next_d else ("" if od > today else "note")
        tag = chip("next", "good") if od == next_d else ""
        obs_rows.append(f'<tr><td class="{cls}">{od}</td><td class="{cls}">{esc(kinds)}</td><td>{tag}</td></tr>')

    hist = db.rows(conn, """select run_date, index_level, perf, cushion, payout_per_1000
                            from note_daily_status where note_id = %s order by run_date desc limit 30""", (n["note_id"],))
    hist_rows = ["<tr>" + cell(f'<a href="/?date={r}">{r}</a>', r) + cell(num(lv), lv, "n")
                 + cell(pct(p, True), p, "n")
                 + cell(f'<span class="t-{tone(cu)}">{pct(cu, True)}</span>' if cu is not None else "—", cu, "n")
                 + cell(money(v, True), v, "n") + "</tr>" for r, lv, p, cu, v in hist]

    val = vhist = cal = None
    if has_pricing(conn):
        val = db.rows(conn, """select model_value, std_error, delta_1pct, vega_1pt, vol, div_yield, rate, spread, method,
                                      market_vol
                               from note_valuations where note_id = %s and run_date = %s""", (n["note_id"], d))
        val = val[0] if val else None
        vhist = db.rows(conn, """select run_date, model_value from note_valuations where note_id = %s
                                 order by run_date""", (n["note_id"],))
        cal = db.rows(conn, """select c.estimated_value, c.spread, c.source, c.vol, c.market_vol, c.vol_offset, c.flag,
                                      s.spread, i.name
                               from note_calibrations c join notes n using (note_id) join issuers i using (issuer_id)
                               left join issuer_spreads s using (issuer_id)
                               where c.note_id = %s""",
                      (n["note_id"],))
        cal = cal[0] if cal else None
    rep = replication_pieces(conn, n, d, st[0]) if val and st else None

    hold = db.rows(conn, """select a.household, v.name, h.notional from holdings h
                            join accounts a using (account_id) join advisors v using (advisor_id)
                            where h.note_id = %s order by h.notional desc""", (n["note_id"],))
    hold_rows = ["<tr>" + cell(esc(hh), hh) + cell(esc(adv), adv) + cell(money(x), x, "n") + "</tr>"
                 for hh, adv, x in hold]

    terms = [("Issuer", esc(n["issuer"])), ("Linked to", f'{esc(n["index_code"])} · {esc(n["underlier_name"])}'),
             ("Type", esc(type_label(n))),
             ("Trade date", n["trade_date"]), ("Maturity date", n["maturity_date"]),
             ("Start level", num(init))]
    for key, label, fmt in (("coupon_rate", "Coupon (a year)", lambda v: pct(v, places=2)),
                            ("coupon_barrier_pct", "Coupon barrier", pct_short),
                            ("barrier_pct", "Barrier", pct_short),
                            ("buffer_pct", "Buffer", pct_short),
                            ("downside_rate", "Downside rate", lambda v: f"{float(v):.5g}×"),
                            ("participation", "Participation", lambda v: f"{float(v):g}×"),
                            ("cap_pct", "Cap", lambda v: pct(v, places=2)),
                            ("digital_return", "Digital return", lambda v: pct(v, places=2)),
                            ("digital_level_pct", "Digital level", pct_short),
                            ("autocall_pct", "Call trigger", pct_short),
                            ("call_premium", "Call premium", lambda v: pct(v, places=2))):
        if n[key] is not None:
            terms.append((label, fmt(n[key])))
    if n["note_type"] == "income":
        terms.append(("Memory coupon", "yes" if n["memory_coupon"] else "no"))
    if n.get("fdic_insured"):
        terms.append(("FDIC insured", "yes (a market-linked CD)"))
    terms.append(("Status", esc(n["status"]) + (f" ({n['closed_date']})" if n["closed_date"] else "")))
    if n["source_url"]:
        terms.append(("Filing", f'<a href="{esc(n["source_url"])}" target="_blank" rel="noopener">SEC filing ↗</a>'))
    dl = "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in terms)

    if st:
        lv, perf, cu, ccu, dc, pay = st
        tiles = f"""<div class="tiles">
<div class="tile"><div class="k">{esc(n["index_code"])} close</div><div class="v">{num(lv)}</div><div class="s">{pct(perf, True)} since start</div></div>
<div class="tile {tone(cu)}"><div class="k">Cushion</div><div class="v">{pct(cu, True) if cu is not None else "None needed"}</div><div class="s">{"principal can't be lost at maturity" if cu is None else "room before principal is lost" if cu >= 0 else "past the protection level"}</div></div>
<div class="tile"><div class="k">Per $1,000 if it matured today</div><div class="v">{money(pay, True)}</div><div class="s">{"principal only, coupons extra" if n["note_type"] == "income" else "principal plus any gain"}</div></div>
{model_value_tile(val, cal)}
{f'<div class="tile {tone(ccu)}"><div class="k">Above coupon barrier</div><div class="v">{pct(ccu, True)}</div><div class="s">negative on a coupon date: no coupon</div></div>' if ccu is not None else ""}
{f'<div class="tile {"good" if dc >= 0 and call_soon else ""}"><div class="k">Vs call trigger</div><div class="v">{pct(dc, True)}</div><div class="s">{call_text}</div></div>' if dc is not None else ""}
</div>"""
    elif d and d < n["trade_date"]:
        tiles = (f'<div class="panel"><p class="empty">This note was priced on {dfmt(n["trade_date"], LONG_DATE)}, '
                 f'so it has no results for {dfmt(d, LONG_DATE)}. Pick a later night.</p></div>')
    else:
        tiles = f'<div class="panel"><p class="empty">No nightly result for this note on {d}.</p></div>'

    body = f"""<p class="sub" style="margin-bottom:6px"><a href="/notes?date={d or ""}">← All notes</a></p>
<h1><span class="mono" style="font-size:20px">{esc(cusip)}</span> · {esc(n["index_code"])} {esc(TYPE_LABELS.get(n["note_type"], n["note_type"]).lower())} note</h1>
<p class="sub">{esc(n["issuer"])} · matures {dfmt(n["maturity_date"], LONG_DATE)}{f" · values from the night of {d}" if d else ""}</p>
{night_picker(f"/note/{esc(cusip)}", d, nights)}
{tiles}
<div class="row">
<div class="grow">
<div class="panel"><h2>How it pays</h2><div class="plain">{plain_terms(n)}</div><dl class="terms">{dl}</dl></div>
<div class="panel"><h2>Schedule</h2><p class="note">Coupon, call and final valuation dates. The note is paid on the maturity date, a few days after the final check.</p>
<div class="scroll" style="max-height:340px;overflow-y:auto"><table><thead><tr><th>Date</th><th>Check</th><th></th></tr></thead><tbody>{"".join(obs_rows)}</tbody></table></div></div>
</div>
<div class="grow">
<div class="panel"><h2>{esc(n["index_code"])} since {"the trade date" if not points or points[0][0] == n["trade_date"] else points[0][0].strftime("%b %-d, %Y") + " (the start of the price history)"}</h2>{svg_price_chart(points, levels)}</div>
{model_value_panel(n, val, vhist, cal, d)}
<div class="panel"><h2>Payout calculator</h2>
<p class="note">What $1,000 pays at maturity for a given move in {esc(n["index_code"])} from its start{" (principal only; coupons are paid on top)" if n["note_type"] == "income" else ""}. Drag to try a move.</p>
{svg_payoff(curve, today_move, marks=marks)}
<div class="calc"><input type="range" id="move" min="{curve[0][0]}" max="{curve[-1][0]}" step="1" value="{start_move}" data-start="{float(init)}" aria-label="Move from start">
<span>Move <b id="move-lbl"></b> → level <b id="lvl-out"></b></span><span class="out" id="pay-out"></span></div>
<script type="application/json" id="curve">{json.dumps(curve)}</script></div>
<div class="panel"><h2>Nightly history</h2><p class="note">The latest 30 nights.</p>{table_html(["Night", "Close", "Since start", "Cushion", "Per $1,000"], hist_rows, numeric={1, 2, 3, 4})}</div>
<div class="panel"><h2>Holdings</h2>{table_html(["Household", "Advisor", "Notional"], hold_rows, numeric={2})}</div>
</div></div>
{replication_panel(n, rep, val)}"""
    return page(cusip, body, "notes", PAYOFF_JS)


# --- pricing -----------------------------------------------------------------

def pricing_page(conn, query):
    d, nights = date_param(query, conn)
    intro = """<h1>Pricing</h1>
<p class="sub">How the model values are worked out, and every input, so each number can be checked.</p>
<div class="panel"><h2>The method</h2><div class="plain">
<p>A structured note is a bond from the issuing bank with options built into its payout. Its <b>model value</b>
is the expected payout under standard option-pricing assumptions (the underlier moves randomly with a constant
volatility, drifting at the Treasury rate less dividends), discounted at the bank's own borrowing rate: the
Treasury rate plus a <b>spread</b>.</p>
<p>Notes paid only at maturity are valued exactly. Notes with coupons or calls are valued by simulating
thousands of price paths and applying the note's rules on each check date.</p>
<p><b>Calibrated to each issuer's own numbers, in two steps.</b> Every filing states the issuer's
<b>estimated value</b> on the trade date. (1) Each bank's <b>spread</b> comes from its notes whose value barely
depends on volatility, its principal-protected notes: each is solved for the spread that matches its
estimated value, and the bank's spread is their median (a bank with none takes the median of all of them;
market-linked CDs don't count, being FDIC-insured). (2) Every other note takes its bank's spread
and is solved for the <b>volatility</b> that matches its estimated value: what the bank effectively used. Its gap
to the market's volatility that day is kept and added to the market's volatility every night after.</p>
<p><b>Market volatility:</b> VIX, VXN and RVX (the option market's own, from Cboe via FRED) for the S&amp;P 500,
Nasdaq-100 and Russell 2000; for single stocks, their own recent prices, with recent weeks weighted most. Plus a
fixed allowance for skew: protection far below today's level costs more volatility (4 points per 10% below for
indexes, 2 for stocks).</p>
<p><b>Limits:</b> one volatility per note, where an issuer uses a full surface; the skew allowance is a fixed
assumption; dividend yields are approximate. The value is not a price a dealer would pay: bids are usually lower.</p></div></div>
<div class="row"><div class="grow"><div class="panel"><h2>Notes paid only at maturity: the formula</h2><div class="plain">
<pre class="mono formula">value          = discount × average payout
average payout = Σ payout if it ends at X × probability it ends at X
discount       = e^−(Treasury rate + spread) × years</pre>
<p>The probabilities form a bell curve of percentage moves, centred on today's level grown at the Treasury rate
less dividends, as wide as volatility × √years. Example: a 2-year note with a 15% buffer and gains capped at
+20%, on an index with 15% volatility:</p>
<table><thead><tr><th>Index ends</th><th class="n">Probability</th><th class="n">Average payout</th></tr></thead><tbody>
<tr><td>below 85 (loss past the buffer)</td><td class="n">18.5%</td><td class="n">$911</td></tr>
<tr><td>85 to 100 (buffer protects)</td><td class="n">26.3%</td><td class="n">$1,000</td></tr>
<tr><td>100 to 120 (the gain)</td><td class="n">31.9%</td><td class="n">$1,093</td></tr>
<tr><td>above 120 (capped)</td><td class="n">23.3%</td><td class="n">$1,200</td></tr></tbody></table>
<p>Average payout $1,059.53 × discount 0.9194 (3.7% + 0.5% for 2 years) = <b>$974.16</b>. The same as a bond plus
a call at 100, less a call at 120 and a put at 85, priced with Black–Scholes.</p></div></div></div>
<div class="grow"><div class="panel"><h2>Notes with coupons or calls: simulation</h2><div class="plain">
<ol><li><b>Make 20,000 paths</b> of the underlier's level on each check date, each step a random draw from the
same bell curve.</li>
<li><b>Apply the note's rules on each date:</b> pay the coupon if at or above the coupon barrier (with any missed
ones, for memory coupons); if at or above the call trigger on a call date, pay $1,000 and stop; at maturity, pay
what the rules give.</li>
<li><b>Discount</b> each payment at the Treasury rate plus the spread, and <b>average</b> the paths.</li></ol>
<p>Example, a 2-year income note on a stock with 40% volatility: 69.8% of paths are called early (worth
$1,052 on average), 13.8% reach maturity and repay $1,000 ($1,118 with coupons), and 16.5% end below the
barrier ($484). Average: <b>$967.24, ± $1.50</b>, the simulation's margin of error.</p>
<p>The bank's spread and each note's volatility come from the calibration above (worked through, with real notes, below).
README.md, "Model values", has the full working.</p></div></div></div></div>
<div class="panel"><h2>Pricing a note, worked through: Morgan Stanley, on the S&amp;P 500</h2><div class="plain">
<p>This walks through how the app prices a note, from start to finish, with two real Morgan Stanley notes from the book on the S&amp;P 500. Every number either comes from a note's filing, comes from a data file the app downloads, or is worked out from those, and each says which. You can check any of the arithmetic with a calculator or a spreadsheet.</p>
<h3>The idea, in plain words</h3>
<p>A structured note pays out years from now, and how much depends on where the S&amp;P 500 ends up, which nobody knows. To say what the note is worth <i>today</i>, the app does three things:</p>
<ol><li><b>Considers every level the S&amp;P 500 could end at, and how likely each is.</b> How spread out those levels are depends on the index's <b>volatility</b>: how much it tends to move.</li><li><b>Works out what the note pays at each level, and averages those payouts,</b> weighting each by how likely it is.</li><li><b>Turns that future average into today's dollars</b> ("discounting"). A dollar in six years is worth less than a dollar now, because today's dollar could earn interest meanwhile. The interest rate used is the US Treasury rate, adjusted by the bank's <b>spread</b>: how the bank's own borrowing cost differs from the US government's.</li></ol>
<p>Two of those inputs can't be looked up: the bank's spread, and the volatility the bank assumed. But each note's filing gives one clue: the bank's own <b>estimated value</b> of the note on the day it was sold. The app uses those clues to work out both (this is <b>calibration</b>), so that on day one its value agrees with the bank's. After that, every night, it reprices the note with that night's market.</p>
<p>There are three stages: <b>(A)</b> work out the bank's spread (Step 1), <b>(B)</b> work out the volatility the bank used for a particular note (Step 2), and <b>(C)</b> price that note on any night after (Step 3).</p>
<h3>Words used below</h3>
<table class="wrap"><thead><tr><th>Word</th><th>Meaning</th></tr></thead><tbody><tr><td>Start level</td><td>The S&amp;P 500's close on the day the note was priced. Every rule is measured from it</td></tr><tr><td>Estimated value</td><td>The bank's own figure for what $1,000 of the note was worth on its first day, from its filing. Below $1,000, because it leaves out the bank's fees and costs</td></tr><tr><td>Volatility</td><td>How much the index tends to move in a year, as a percentage. 18% means a typical year's move is up or down about 18%</td></tr><tr><td>VIX</td><td>The stock market's own forecast of the S&amp;P 500's volatility over the next 30 days, from option prices. Published every day</td></tr><tr><td>Skew allowance</td><td>Extra volatility added for notes with protection that sits well below today's level, because the option market charges more for protection against large falls</td></tr><tr><td>Treasury rate</td><td>The interest rate the US government pays to borrow, for the note's length</td></tr><tr><td>Spread</td><td>The extra rate (positive or negative) a bank pays to borrow compared with the government</td></tr><tr><td>bp (basis point)</td><td>One hundredth of a percent: 25 bp = 0.25%</td></tr><tr><td>Discount factor</td><td>What $1 paid in the future is worth today. At 4.5% a year for 6 years it's about $0.76</td></tr><tr><td>Median</td><td>The middle value when numbers are sorted (with an even count, the average of the middle two)</td></tr><tr><td>e and ln</td><td>e^x and its reverse, ln (the natural logarithm): the standard way to handle interest that builds up continuously. On a calculator: EXP and LN</td></tr></tbody></table>
<p>Throughout, "years" are calendar days ÷ 365, and the S&amp;P 500's dividends are taken as 1.2% a year (<code>real_notes/dividend_yields.csv</code>, approximate). Each note is worked out with the market <b>on its own trade date</b>: the first note was priced on September 16, 2026, when VIX closed at 17.71%; the second on November 13, 2026, when VIX closed at 19.30%. That's why the steps below use different VIX levels and Treasury rates.</p>
<h3>Step 1: Morgan Stanley's spread, from one of its principal-protected notes</h3>
<p>A principal-protected note always pays back at least $1,000, so its value hardly depends on volatility. That makes it the right note to read the bank's spread from. The note, 61781DH43, from its filing (<code>real_notes/notes.csv</code> and <code>estimated_values.csv</code>):</p>
<table class="wrap"><thead><tr><th>Term</th><th>Value</th></tr></thead><tbody><tr><td>Priced (trade date)</td><td>September 16, 2026</td></tr><tr><td>Start level</td><td>7,551.81, the S&amp;P 500's close that day</td></tr><tr><td>Final valuation date</td><td>September 30, 2032: 2,206 days, 6.0438 years</td></tr><tr><td>Paid</td><td>October 5, 2032: 2,211 days, 6.0575 years</td></tr><tr><td>Pays</td><td>$1,000 plus the S&amp;P 500's gain, capped at +61.55% (at most $1,615.50); never less than $1,000</td></tr><tr><td>Bank's estimated value</td><td>$939.00 per $1,000</td></tr></tbody></table>
<p>The market on September 16, 2026:</p>
<ul><li><b>Volatility 17.71%:</b> VIX's close that day (<code>feeds/vols_2026.csv</code>, from FRED). No skew allowance, because the note has no barrier or buffer.</li><li><b>Treasury rate 4.843% a year:</b> that day's Treasury yield curve (<code>feeds/rates_2026.csv</code>), read at 6.06 years (between the 5- and 7-year yields) and converted to continuous compounding.</li><li><b>Dividends 1.2% a year.</b></li></ul>
<p><b>1a. The average payout.</b> The S&amp;P 500's level on September 30, 2032 is uncertain. The model's spread of possible levels is centred on the start grown at the Treasury rate less dividends (4.843% − 1.2% a year comes to 1.2463× the start by then), and its width comes from the volatility (17.71% × √6.04 years). Split into the note's three zones (the section "Checking the chances and averages" below shows how each figure is calculated):</p>
<table class="wrap"><thead><tr><th>S&amp;P 500 on Sep 30, 2032</th><th class="n">Chance</th><th>Average payout there</th><th class="n">Chance × payout</th></tr></thead><tbody><tr><td>Below the start (under 7,551.81)</td><td class="n">38.7%</td><td>$1,000.00 (protected)</td><td class="n">$386.67</td></tr><tr><td>From the start to the cap (7,551.81 to 12,199.95)</td><td class="n">40.5%</td><td>$1,268.60</td><td class="n">$514.30</td></tr><tr><td>Above the cap</td><td class="n">20.8%</td><td>$1,615.50</td><td class="n">$335.90</td></tr><tr><td><b>Average payout</b></td><td class="n"></td><td></td><td class="n"><b>$1,236.87</b></td></tr></tbody></table>
<p><b>1b. In today's dollars, at the Treasury rate alone.</b> $1,236.87 paid in 6.0575 years: the discount factor is e^(−0.04843 × 6.0575) = 0.74575, so it's worth 1,236.87 × 0.74575 = <b>$922.40</b> today.</p>
<p><b>1c. The spread makes it match the bank.</b> Morgan Stanley says $939.00, more than $922.40, so it must discount at slightly <i>less</i> than the Treasury rate: its spread is negative. The spread is the number that makes 1,236.87 × e^(−(0.04843 + spread) × 6.0575) equal 939.00:</p>
<pre class="mono formula">spread = ln(1,236.87 ÷ 939.00) ÷ 6.0575 − 0.04843
       = 0.27552 ÷ 6.0575 − 0.04843
       = 0.04548 − 0.04843
       = −0.00295, which is −29.5 bp (the app, on the whole Treasury curve: −29.49 bp)</pre>
<p>A little below Treasuries is normal: banks fund and hedge off swap rates, which sit below them.</p>
<p><b>1d. Why volatility can't explain the gap.</b> This note's value barely changes with volatility: at 13.71%, 17.71% and 21.71% it's worth $944.32, $939.00 and $932.58, about $1.50 per point. So the difference between $922.40 and $939.00 has to be the spread.</p>
<p><b>1e. One spread for the bank.</b> Each of Morgan Stanley's eight protected notes is worked out the same way, on its own trade date:</p>
<table class="wrap"><thead><tr><th>Note</th><th>Trade date</th><th class="n">Its spread</th></tr></thead><tbody><tr><td>61781TCK7</td><td>Oct 26, 2026</td><td class="n">−42.01 bp</td></tr><tr><td>61781DLG1</td><td>Aug 13, 2026</td><td class="n">−29.57 bp</td></tr><tr><td>61781DH43</td><td>Sep 16, 2026</td><td class="n">−29.49 bp</td></tr><tr><td>61781TFS7</td><td>Oct 28, 2026</td><td class="n">−27.58 bp</td></tr><tr><td>61781L7M6</td><td>Oct 27, 2026</td><td class="n">−23.93 bp</td></tr><tr><td>61781LZY9</td><td>Oct 27, 2026</td><td class="n">−22.79 bp</td></tr><tr><td>61781L2Q2</td><td>Oct 27, 2026</td><td class="n">−18.67 bp</td></tr><tr><td>61781D3M8</td><td>Aug 31, 2026</td><td class="n">+0.27 bp</td></tr></tbody></table>
<p>The median of eight is the average of the middle two: (−27.58 + −23.93) ÷ 2 = <b>−25.75 bp</b>. That's Morgan Stanley's spread for its other notes. The median is used, not the average, so one unusual note (like the +0.27 bp) can't pull it.</p>
<h3>Step 2: another Morgan Stanley note's volatility, holding the spread at −25.75 bp</h3>
<p>Most notes' values depend a lot on volatility. With the spread now known, the volatility is the one thing left to find: the one that makes the model agree with the bank's estimated value. The note, 61781TPV9 (a "Trigger PLUS"), from its filing:</p>
<table class="wrap"><thead><tr><th>Term</th><th>Value</th></tr></thead><tbody><tr><td>Priced (trade date)</td><td>November 13, 2026</td></tr><tr><td>Start level</td><td>7,561.67, the S&amp;P 500's close that day</td></tr><tr><td>Final valuation date</td><td>November 30, 2032: 2,209 days, 6.0521 years</td></tr><tr><td>Paid</td><td>December 3, 2032: 2,212 days, 6.0603 years</td></tr><tr><td>Above the start</td><td>$1,000 plus 1.45 × the gain, at most $1,850 (reached at 11,994.37, +58.62%)</td></tr><tr><td>From 85% of the start (6,427.42) up to the start</td><td>$1,000</td></tr><tr><td>Below 85% of the start</td><td>the whole fall from the start: ending at 70% pays $700</td></tr><tr><td>Bank's estimated value</td><td>$941.90 per $1,000</td></tr></tbody></table>
<p>The market on November 13, 2026:</p>
<ul><li><b>VIX's close: 19.30%.</b></li><li><b>Skew allowance: +6.00 points.</b> This note's protection (its barrier) is 15% below the start: 6,427.42 is 15% below 7,561.67. The app adds 4 points for every 10% the barrier sits below the day's level: 4 × 1.5 = 6.00.</li><li><b>The market's volatility for this note: 19.30% + 6.00 = 25.30%.</b></li><li><b>Treasury rate 4.955% a year</b> (that day's curve at 6.06 years); dividends 1.2%.</li><li><b>Spread: −25.75 bp,</b> Morgan Stanley's from Step 1. So the note is discounted at 4.955% − 0.2575% = 4.6975% a year: a discount factor of e^(−0.046975 × 6.0603) = 0.75225.</li></ul>
<p><b>2a. The value at the market's volatility (25.30%),</b> worked out as in 1a, with this note's four zones:</p>
<table class="wrap"><thead><tr><th>S&amp;P 500 on Nov 30, 2032</th><th class="n">Chance</th><th class="n">Average payout there</th><th class="n">Chance × payout</th></tr></thead><tbody><tr><td>Below the barrier (under 6,427.42)</td><td class="n">37.6%</td><td class="n">$581.16</td><td class="n">$218.73</td></tr><tr><td>From the barrier to the start</td><td class="n">10.2%</td><td class="n">$1,000.00</td><td class="n">$102.13</td></tr><tr><td>From the start to the cap level</td><td class="n">27.6%</td><td class="n">$1,375.92</td><td class="n">$379.14</td></tr><tr><td>Above the cap level</td><td class="n">24.6%</td><td class="n">$1,850.00</td><td class="n">$455.00</td></tr><tr><td><b>Average payout</b></td><td class="n"></td><td class="n"></td><td class="n"><b>$1,155.00</b></td></tr></tbody></table>
<p>In today's dollars: $1,155.00 × 0.75225 = <b>$868.86</b>, which is $73.04 below the bank's $941.90.</p>
<p><b>2b. A lower volatility gives the bank's number.</b> With less volatility, the S&amp;P 500 is less likely to end below the barrier, where the whole fall is lost. The same table at 18.09%:</p>
<table class="wrap"><thead><tr><th>S&amp;P 500 on Nov 30, 2032</th><th class="n">Chance</th><th class="n">Average payout there</th><th class="n">Chance × payout</th></tr></thead><tbody><tr><td>Below the barrier</td><td class="n">25.7%</td><td class="n">$664.93</td><td class="n">$170.72</td></tr><tr><td>From the barrier to the start</td><td class="n">13.0%</td><td class="n">$1,000.00</td><td class="n">$129.85</td></tr><tr><td>From the start to the cap level</td><td class="n">38.6%</td><td class="n">$1,375.66</td><td class="n">$531.46</td></tr><tr><td>Above the cap level</td><td class="n">22.7%</td><td class="n">$1,850.00</td><td class="n">$420.07</td></tr><tr><td><b>Average payout</b></td><td class="n"></td><td class="n"></td><td class="n"><b>$1,252.10</b></td></tr></tbody></table>
<p>In today's dollars: $1,252.10 × 0.75225 = <b>$941.90</b>, the bank's number. So the bank priced this note as if the S&amp;P 500's volatility were about 18.09%.</p>
<p><b>2c. How the app finds 18.09%.</b> No formula gives the volatility directly, so the app (<code>solve_vol</code>) searches. First, it works out the value at a range of volatilities:</p>
<table class="wrap"><thead><tr><th>Volatility</th><th class="n">2%</th><th class="n">10%</th><th class="n">15%</th><th class="n">18%</th><th class="n">21%</th><th class="n">25%</th><th class="n">30%</th></tr></thead><tbody><tr><td>Value</td><td class="n">$1,030.56</td><td class="n">$1,012.22</td><td class="n">$971.46</td><td class="n">$942.77</td><td class="n">$912.80</td><td class="n">$871.94</td><td class="n">$820.54</td></tr></tbody></table>
<p>$941.90 lies between 18% ($942.77) and 21% ($912.80). Then it halves that range again and again ("bisection"): try the middle, keep the half that still contains $941.90, and repeat 30 times:</p>
<table class="wrap"><thead><tr><th>Step</th><th class="n">Try</th><th class="n">Value</th><th>So</th></tr></thead><tbody><tr><td>1</td><td class="n">19.5%</td><td class="n">$927.89</td><td>value too low: lower the volatility</td></tr><tr><td>2</td><td class="n">18.75%</td><td class="n">$935.37</td><td>too low</td></tr><tr><td>3</td><td class="n">18.375%</td><td class="n">$939.08</td><td>too low</td></tr><tr><td>4</td><td class="n">18.1875%</td><td class="n">$940.93</td><td>too low</td></tr><tr><td>5</td><td class="n">18.09375%</td><td class="n">$941.85</td><td>too low</td></tr><tr><td>6</td><td class="n">18.046875%</td><td class="n">$942.31</td><td>value too high: raise it</td></tr><tr><td>…</td><td class="n">…</td><td class="n">…</td><td>…</td></tr><tr><td>30</td><td class="n"><b>18.0888%</b></td><td class="n"><b>$941.90</b></td><td>matched (the app, on the whole curve: 18.087%)</td></tr></tbody></table>
<p>The note keeps one number from this: its <b>gap</b> to the market's volatility, <b>18.09% − 25.30% = −7.21 points</b>. In words: Morgan Stanley priced this note at 7.21 points less volatility than VIX plus the skew allowance gave that day.</p>
<h3>Step 3: pricing the note on any night after (here, November 30, 2026)</h3>
<p>Each night the app takes that night's market, applies the note's gap to the volatility, and works out the value exactly as in 2a. The real numbers for November 30, 2026, the latest night (the note's page on the website shows the same value):</p>
<table class="wrap"><thead><tr><th>Input</th><th>Value</th><th>Where from</th></tr></thead><tbody><tr><td>S&amp;P 500 close</td><td>7,344.73</td><td><code>feeds/closes_2026-11-30.csv</code></td></tr><tr><td>VIX close</td><td>23.81%</td><td><code>feeds/vols_2026.csv</code></td></tr><tr><td>Barrier vs. tonight's level</td><td>6,427.42 is 12.49% below 7,344.73</td><td>worked out</td></tr><tr><td>Skew allowance</td><td>4 × 1.249 = 5.00 points</td><td>worked out</td></tr><tr><td>Market's volatility</td><td>23.81% + 5.00 = 28.81%</td><td>worked out</td></tr><tr><td><b>The note's volatility</b></td><td><b>28.81% − 7.21 = 21.59%</b></td><td>the gap from Step 2</td></tr><tr><td>Time left</td><td>2,192 days to November 30, 2032 (6.0055 years); paid in 2,195 days (6.0137 years)</td><td>dates</td></tr><tr><td>Treasury rate</td><td>4.739% a year (that night's curve at 6.01 years)</td><td><code>feeds/rates_2026.csv</code></td></tr><tr><td>Spread</td><td>−25.75 bp</td><td>Step 1</td></tr><tr><td>Discount factor</td><td>e^(−(0.04739 − 0.002575) × 6.0137) = 0.76376</td><td>worked out</td></tr></tbody></table>
<p>The zones are measured from the note's start (7,561.67), but tonight's possible endings are centred on tonight's level (7,344.73):</p>
<table class="wrap"><thead><tr><th>S&amp;P 500 on Nov 30, 2032</th><th class="n">Chance</th><th class="n">Average payout there</th><th class="n">Chance × payout</th></tr></thead><tbody><tr><td>Below the barrier (under 6,427.42)</td><td class="n">34.9%</td><td class="n">$617.67</td><td class="n">$215.30</td></tr><tr><td>From the barrier to the start</td><td class="n">11.9%</td><td class="n">$1,000.00</td><td class="n">$118.73</td></tr><tr><td>From the start to the cap level</td><td class="n">31.8%</td><td class="n">$1,370.88</td><td class="n">$435.77</td></tr><tr><td>Above the cap level</td><td class="n">21.5%</td><td class="n">$1,850.00</td><td class="n">$397.42</td></tr><tr><td><b>Average payout</b></td><td class="n"></td><td class="n"></td><td class="n"><b>$1,167.23</b></td></tr></tbody></table>
<p><b>Value on November 30: $1,167.23 × 0.76376 = $891.48</b> per $1,000 (the app, on the whole Treasury curve: $891.47).</p>
<p>Why it fell from $941.90 on the first day: the S&amp;P 500 dropped 2.9% (from 7,561.67 to 7,344.73), so it's closer to the barrier, and VIX rose from 19.30% to 23.81%, which makes a fall through the barrier more likely. Both lower this note's value.</p>
<h3>Checking the chances and averages</h3>
<p>Every "Chance" and "Average payout there" in the tables comes from the bell curve the model uses for the S&amp;P 500's percentage moves. In a spreadsheet, for any note and night:</p>
<ol><li><b>The centre:</b> m = ln(today's level ÷ start) + (Treasury rate − dividends − volatility² ÷ 2) × years. On the trade date the first part is 0.</li><li><b>The width:</b> s = volatility × √years.</li><li><b>The chance of ending below a level</b> (written as a multiple of the start, k: the start is 1, the barrier 0.85): <code>=NORM.S.DIST((LN(k) - m) / s, TRUE)</code>.</li><li><b>The chance of ending between two levels:</b> the chance below the higher one, minus the chance below the lower one.</li><li><b>The average ending level within a zone, times its chance:</b> <code>=EXP(m + s^2/2) * (NORM.S.DIST((LN(high) - m)/s - s, TRUE) - NORM.S.DIST((LN(low) - m)/s - s, TRUE))</code>. Multiply by $1,000 to put it per $1,000 of the note.</li></ol>
<p>Checking Step 1's first zone:</p>
<ul><li>m = (0.04843 − 0.012 − 0.1771² ÷ 2) × 6.0438 = 0.12540, and s = 0.1771 × √6.0438 = 0.43539.</li><li>Chance below the start (k = 1, and ln 1 = 0): (0 − 0.12540) ÷ 0.43539 = −0.288, and <code>NORM.S.DIST(-0.288, TRUE)</code> = <b>38.7%</b>.</li><li>Chance below the cap (k = 1.6155): (ln 1.6155 − 0.12540) ÷ 0.43539 = 0.814, and <code>NORM.S.DIST(0.814, TRUE)</code> = 79.2%. So the chance of ending between the start and the cap is 79.2% − 38.7% = <b>40.5%</b>, and above the cap 100% − 79.2% = <b>20.8%</b>.</li><li>In the middle zone the note pays $1,000 × the ending level (1.20 × the start pays $1,200). Step 5's formula with low = 1 and high = 1.6155 gives 1.2463 × (0.6474 − 0.2347) = 0.51430, so that zone adds <b>$514.30</b>, and its average payout is $514.30 ÷ 0.4054 = <b>$1,268.60</b>.</li></ul>
<p>Each zone uses the note's own payout rule: a fixed amount ($1,000, $1,615.50, $1,850) is that amount × the zone's chance; a payout that grows with the index uses step 5 (for the Trigger PLUS above the start: $1,000 × the chance, plus $1,450 × (step 5's result − the chance)).</p>
<h3>Notes with coupons or calls</h3>
<p>A note that pays coupons or can be called early depends on the path the index takes, not only where it ends, so its zones can't be listed this way. The app simulates instead: it makes 20,000 possible paths for the index, using the same bell curve one check date at a time, applies the note's rules on each date (pay a coupon, call the note, or carry on), puts each path's payments in today's dollars, and averages. Calibration works the same way: the bank's spread from Step 1, and the volatility searched for as in Step 2, with simulated values in place of the zone tables. The panel "Notes with coupons or calls: simulation" above shows one.</p>
<p><b>Why the search starts with a range of volatilities.</b> A note's value doesn't always move one way as volatility rises. A capped buffered note can <i>gain</i> value from 2% to about 10% volatility (the cap hardly matters and the buffer is rarely reached) before it loses value. So one estimated value can be reached at two volatilities. Every stretch of the range that crosses it holds an answer, and the one nearest the market's volatility is used.</p>
<p><b>What the gap says.</b> Morgan Stanley priced a 6-year note at about 18% volatility, while VIX (which only looks 30 days ahead) plus the fixed skew allowance gave 25.30%. Volatility over many years, and the extra charge for protection, are usually lower than over the next month, so the allowance looks too steep for long notes. The gap absorbs that, so the model matches the bank on day one and then moves with the market.</p>
</div></div>
<div class="panel"><h2>Each note as a bond plus options</h2><div class="plain">
<p>Every note can be taken apart into a bond from the bank and a set of options on the underlier. Each note's page
shows its own pieces, with strikes, sizes and what each is worth. The recipes, with levels as a share of the start:</p>
<table class="wrap"><thead><tr><th>Note type</th><th>The investor owns</th><th>The investor has sold</th></tr></thead><tbody>
<tr><td>Buffered (e.g. 15% buffer, +20% cap)</td><td>A bond paying $1,000; a call at 100%</td><td>A call at 120% (the cap); a put at 85% (losses past the buffer)</td></tr>
<tr><td>Principal-protected</td><td>A bond paying $1,000; a call at 100%</td><td>A call at the cap, if there is one</td></tr>
<tr><td>Trigger growth (e.g. 70% barrier)</td><td>A bond paying $1,000; a call at 100%</td><td>A call at the cap; a put at 70%; a digital put at 70% paying $300 (the protection disappearing)</td></tr>
<tr><td>Income (e.g. 70% barrier)</td><td>A bond paying $1,000; a digital call for each coupon (pays the coupon if at or above the coupon barrier)</td><td>A put and a digital put at the barrier, as above</td></tr>
<tr><td>Dual directional (e.g. 15% buffer)</td><td>A bond paying $1,000; a call at 100% (or a digital call paying the fixed return); a put at 100% (the fall paid as a gain)</td><td>A call at the cap; two puts at 85% (ending that gain, and the losses past the buffer); a digital put at 85% paying $150 (the gain falling away)</td></tr>
<tr><td>Digital (e.g. 10% buffer)</td><td>A bond paying $1,000; a digital call paying the fixed return</td><td>A put at 90% (losses past the buffer)</td></tr></tbody></table>
<p>The sold options pay for the bought ones: that's how a note offers a buffer, a cap or a high coupon. For notes paid
only at maturity the pieces add up exactly to the model value. An <b>early call</b> can end a note on any call date,
cancelling every piece after it, so it can't be written as fixed options: the simulation values it, and each note's
page shows what it adds or takes away. Memory coupons work the same way.</p></div></div>"""
    if not has_pricing(conn) or d is None:
        return page("Pricing", intro + '<div class="panel"><p class="empty">No model values yet. Run '
                    '<span class="mono">python3 notes_desk.py pricing-setup</span> once.</p></div>', "pricing")

    book = db.rows(conn, """select count(*), sum(v.model_value * h.notional / 1000), sum(h.notional)
                            from note_valuations v join holdings h using (note_id) where v.run_date = %s""", (d,))[0]
    live = db.scalar(conn, """select count(*) from note_daily_status s join notes n using (note_id)
                              where s.run_date = %s and (n.closed_date is null or n.closed_date > %s)""", (d, d))
    head = f"""<div class="tiles">
<div class="tile"><div class="k">Model value of the book</div><div class="v">{money(book[1])}</div><div class="s">{pct((book[1] or 0) / book[2] - 1 if book[2] else None, True)} vs {money(book[2])} notional</div></div>
<div class="tile {'warn' if book[0] < live else 'good'}"><div class="k">Notes priced</div><div class="v">{book[0]} of {live}</div><div class="s">{"some couldn't be priced: see the run log" if book[0] < live else "every note in the book"}</div></div>
</div>"""

    from .valuation import Inputs
    inputs = Inputs(conn)
    und = db.rows(conn, """select distinct n.index_code, s.index_level, v.div_yield
                           from note_valuations v join notes n using (note_id)
                           join note_daily_status s on s.note_id = v.note_id and s.run_date = v.run_date
                           where v.run_date = %s order by 1""", (d,))
    urows = []
    for code, close, div in und:
        atm, src = inputs.atm_vol(code, d)
        urows.append("<tr>" + cell(esc(code), code) + cell(num(close), close, "n") + cell(pct(atm, places=1), atm, "n")
                     + cell(esc(src), src) + cell(pct(div, places=2), div, "n") + "</tr>")
    banks = db.rows(conn, """select i.name, s.spread, s.anchors, s.source, s.flag
                             from issuer_spreads s join issuers i using (issuer_id) order by i.name""")
    brows = ["<tr>" + cell(esc(name), name) + cell(f"{float(sp) * 10000:,.0f}" + (f' {chip("check", "warn")}' if fl else ""), sp, "n")
             + cell(str(k) if k else "none", k, "n")
             + cell(esc("its own notes" if src == "own notes" else "the book's median (no notes of its own to use)"), src)
             + cell(esc(fl or ""), fl or "") + "</tr>" for name, sp, k, src, fl in banks]
    curve_day = db.scalar(conn, "select max(rate_date) from treasury_rates where rate_date <= %s", (d,))
    crows = []
    if curve_day:
        for t, y in db.rows(conn, "select tenor_years, yield from treasury_rates where rate_date = %s order by 1",
                            (curve_day,)):
            label = f"{round(float(t) * 12)} mo" if float(t) < 1 else f"{float(t):g} yr"
            crows.append("<tr>" + cell(label, float(t)) + cell(pct(y, places=2), y, "n") + "</tr>")

    cal = db.rows(conn, """
        select n.cusip, i.name, n.note_type, n.index_code, c.estimated_value, c.spread, c.source,
               c.market_vol, c.vol, c.vol_offset, c.flag, v.model_value, v.delta_1pct, v.vega_1pt
        from note_calibrations c join notes n using (note_id) join issuers i using (issuer_id)
        left join note_valuations v on v.note_id = c.note_id and v.run_date = %s
        where n.trade_date <= %s order by c.source <> 'anchor', c.vol_offset desc""", (d, d))
    odd = 0
    crow2 = []
    role = {"anchor": "sets its bank's spread", "filing": "bank spread; volatility solved",
            "no estimate": "no estimated value", "no match": "no volatility matches"}
    for cusip, issuer, t, u, ev, sp, src, mvol, ivol, gap, fl, mv, delta, vega in cal:
        odd += bool(fl)
        gap_text = "—" if src == "anchor" else f"{float(gap or 0) * 100:+.1f}"
        crow2.append("<tr>" + cell(f'<a class="mono" href="/note/{esc(cusip)}?date={d}">{esc(cusip)}</a>', cusip)
                     + cell(esc(issuer.replace("The Bank of Nova Scotia", "Scotiabank").split()[0]), issuer)
                     + cell(esc(TYPE_LABELS.get(t, t)), t) + cell(esc(u), u)
                     + cell(money(ev, True) if ev is not None else "—", ev, "n")
                     + cell(f'{float(sp) * 10000:,.0f}', sp, "n")
                     + cell(esc(role.get(src, src)) + (f' {chip("check", "warn")}' if fl else ""), src)
                     + cell(pct(mvol, places=1), mvol, "n") + cell(pct(ivol, places=1), ivol, "n")
                     + cell(gap_text, float(gap or 0), "n")
                     + cell(money(mv, True) if mv is not None else "—", mv, "n")
                     + cell(money(delta, True) if delta is not None else "—", delta, "n")
                     + cell(money(vega, True) if vega is not None else "—", vega, "n") + "</tr>")

    body = intro + f"""{night_picker("/pricing", d, nights)}{head}
<div class="row"><div class="grow">
<div class="panel"><h2>Underliers on {d}</h2><p class="note">The market's at-the-money volatility (before skew and each note's adjustment). Dividend yields: approximate, in <span class="mono">real_notes/dividend_yields.csv</span>.</p>
{table_html(["Underlier", "Close", "Volatility", "From", "Dividend yield"], urows, numeric={1, 2, 4})}</div>
</div><div class="grow">
<div class="panel"><h2>Treasury curve</h2><p class="note">Par yields{f" on {curve_day}" if curve_day else ""}, from the US Treasury (<span class="mono">feeds/rates_YEAR.csv</span>).</p>
{table_html(["Maturity", "Yield"], crows, numeric={1}) if crows else '<p class="empty">No rates on file.</p>'}</div>
</div></div>
<div class="panel"><h2>Each bank's spread</h2>
<p class="note">Over Treasuries, in basis points (100 bp = 1% a year): the median of the spreads that make the bank's
protected notes match their estimated values (the median, so one unusual note can't drag it; each protected note
keeps its own); a bank with none takes the median of all of them. Outside −50 to
+250 bp is marked <b>check</b> (a little below Treasuries is normal: banks fund and hedge off swap rates).</p>
{table_html(["Bank", "Spread (bp)", "Notes used", "From", "Check"], brows, numeric={1, 2}) if brows else '<p class="empty">Not calibrated yet.</p>'}</div>
<div class="panel"><h2>Each note</h2>
<p class="note">On the trade date: the market's volatility for the note (with skew), and the volatility at which the
model matches the issuer's estimated value at the bank's spread. The gap, in points, is carried forward every
night. Notes that set their bank's spread use the market's volatility as it is. <b>check</b> marks a note whose
calibration needs a look{f" ({odd} here)" if odd else ""}; its page says why. Delta and vega: how the value per
$1,000 moves for a 1% move in the underlier and for one volatility point.</p>
<div class="scroll">{table_html(["CUSIP", "Bank", "Type", "Linked to", "Estimated value at issue", "Spread (bp)",
                                  "Role", "Market vol at issue", "Bank's vol", "Gap (points)", "Model value",
                                  "Per 1% move", "Per vol point"], crow2,
                                 numeric={4, 5, 7, 8, 9, 10, 11, 12})}</div></div>"""
    return page("Pricing", body, "pricing")


# --- runs --------------------------------------------------------------------

def runs_page(conn, result=None):
    # One row per night: its latest run, and how many times it has run.
    rows = db.rows(conn, """
        select distinct on (run_date) run_date, run_id, to_char(started_at, 'YYYY-MM-DD HH24:MI'),
               extract(epoch from finished_at - started_at)::float, status, message,
               count(*) over (partition by run_date)
        from job_runs order by run_date desc, run_id desc""")
    trs = []
    for rd, rid, started, took, status, msg, attempts in rows:
        kind = {"ok": "warn" if msg else "good", "failed": "bad"}.get(status, "neutral")
        label = "ok, with warnings" if status == "ok" and msg else status
        trs.append("<tr>" + cell(f'<a href="/?date={rd}">{rd}</a>', rd)
                   + cell(chip(label, kind), status)
                   + cell(esc(started), started)
                   + cell(f"{float(took):.1f}s" if took is not None else "", took, "n")
                   + cell(str(attempts), attempts, "n") + cell(str(rid), rid, "n")
                   + f'<td style="white-space:pre-wrap;max-width:520px">{esc(msg)}</td></tr>')
    counts = db.rows(conn, """
        select count(distinct run_date),
               count(distinct run_date) filter (where status = 'failed' and not exists (
                   select 1 from job_runs j2 where j2.run_date = job_runs.run_date and j2.run_id > job_runs.run_id)),
               min(run_date), max(run_date)
        from job_runs""")[0]
    # One row per night: the latest price file loaded, and how many times.
    loads = db.rows(conn, """
        select distinct on (run_date) run_date, filename, row_count,
               to_char(loaded_at, 'YYYY-MM-DD HH24:MI'), count(*) over (partition by run_date)
        from feed_loads order by run_date desc, load_id desc""")
    n_underliers = db.scalar(conn, "select count(*) from indices")
    lrows, short = [], 0
    for r, f, c, t, times in loads:
        if c < n_underliers:
            short += 1
        rows_cell = (cell(chip(str(c), "warn"), c, "n") if c < n_underliers else cell(str(c), c, "n"))
        lrows.append("<tr>" + cell(str(r), r) + cell(f'<span class="mono">{esc(str(f).split("/")[-1])}</span>', f)
                     + rows_cell + cell(esc(t), t) + cell(str(times), times, "n") + "</tr>")
    loads_note = (f"{len(loads)} nights. Each night's latest price file; \"Rows\" is how many closes it had "
                  f"(one per underlier, {n_underliers} in all) and \"Loads\" how many times it has been loaded."
                  + (f" {short} night(s) had fewer than {n_underliers} closes." if short else ""))

    today = market_today()
    res = ""
    if result:
        ok, d, log_text = result
        res = (f'<div class="banner {"good" if ok else "bad"}"><b>{"Run finished" if ok else "Run failed"} for {d}</b>'
               f'<pre class="log">{esc(log_text)}</pre>'
               + (f'<p style="margin:8px 0 0"><a href="/?date={d}">Open the dashboard for {d} →</a></p>' if ok else "")
               + "</div>")
    run_form = "" if STATIC["on"] else f"""<div class="panel"><h2>Run the nightly job</h2>
<p class="note">Same as <span class="mono">python3 notes_desk.py nightly DATE [--fetch]</span>. Rerunning a night is safe: it replaces that night's results.</p>
<form method="post" action="/run" class="controls">
<input type="hidden" name="token" value="{TOKEN}">
<input type="date" name="date" value="{today}" required aria-label="Night">
<label class="check"><input type="checkbox" name="fetch" checked> Download closes first if there's no price file yet</label>
<button type="submit">Run nightly</button></form></div>"""
    body = f"""<h1>Runs</h1>
<p class="sub">{"Every nightly run in the database when this snapshot was made." if STATIC["on"] else "Every nightly run, whether it came from cron, the command line or this page."}</p>
{res}
{run_form}
<div class="panel"><h2>Run history</h2>
<p class="note">{counts[0]} nights{f", {counts[2]} to {counts[3]}" if counts[0] else ""}. Each night's latest run; "Runs" counts how many times it has been run (backfills and reruns add to it).{f" {counts[1]} night(s) whose latest run failed." if counts[1] else ""}</p>
<div style="max-height:560px;overflow:auto">{table_html(["Night", "Status", "Last run", "Took", "Runs", "Run #", "Message"], trs, numeric={3, 4, 5})}</div></div>
<div class="panel"><h2>Price files loaded</h2>
<p class="note">{loads_note}</p>
<div style="max-height:560px;overflow:auto">{table_html(["Night", "File", "Rows", "Last loaded", "Loads"], lrows, numeric={2, 4})}</div></div>"""
    return page("Runs", body, "runs")


def run_nightly(d, fetch):
    from .nightly import run
    buf = io.StringIO()
    ok = True
    with contextlib.redirect_stdout(buf):
        try:
            run(d, fetch)
        except DeskError as e:
            ok = False
            print(str(e))
            for p in e.problems:
                print(f"  {p}")
    return ok, buf.getvalue()


# --- export: the website as static files -----------------------------------------

def static_links(text, d):
    """Rewrites the website's links so the pages work as plain files."""
    text = re.sub(r'href="/note/([A-Z0-9]+)(\?[^"]*)?"', r'href="note_\1.html"', text)
    text = re.sub(r'href="/notes\?u=([^"&]+)[^"]*"', r'href="notes.html#\1"', text)
    text = re.sub(r'href="/notes(\?[^"]*)?"', 'href="notes.html"', text)
    text = re.sub(r'href="/reports/([^"]+)"', r'href="\1"', text)
    text = text.replace('href="/runs"', 'href="runs.html"')
    text = re.sub(r'href="/pricing(\?[^"]*)?"', 'href="pricing.html"', text)
    text = text.replace(f'href="/?date={d}"', 'href="index.html"').replace('href="/"', 'href="index.html"')
    # Other nights aren't in the snapshot: show their dates without a link.
    return re.sub(r'<a href="/\?date=([0-9-]+)">([^<]*)</a>', r'\2', text)


def export(run_date=None, out_dir=None):
    """Writes the dashboard, the notes table and every note's page as plain HTML
    files, for sharing: they open in any browser with no server or database."""
    from . import PROJECT_DIR
    out = out_dir or PROJECT_DIR / "export"
    conn = db.connect(autocommit=True)
    try:
        d, nights = date_param({"date": [str(run_date)]} if run_date else {}, conn)
        if d is None or d not in nights:
            raise DeskError(f"There are no nightly results for {run_date or 'any night'} to export. "
                            "Run the nightly job first.")
        STATIC.update(on=True, date=d)
        q = {"date": [str(d)]}
        out.mkdir(parents=True, exist_ok=True)
        for old in out.glob("*"):
            if old.is_file():
                old.unlink()
        pages = {"index.html": re.sub(r"<title>[^<]*</title>", "<title>Notes Desk Snapshot</title>", dashboard(conn, q), count=1),
                 "notes.html": notes_page(conn, q), "pricing.html": pricing_page(conn, q), "runs.html": runs_page(conn)}
        for (cusip,) in db.rows(conn, "select cusip from notes order by cusip"):
            pages[f"note_{cusip}.html"] = note_page(conn, cusip, q)
        for name, text in pages.items():
            (out / name).write_text(static_links(text, d), encoding="utf-8")
        copied = []
        for name in (f"morning_{d}.txt", f"notes_{d}.csv"):
            if (REPORTS_DIR / name).exists():
                (out / name).write_bytes((REPORTS_DIR / name).read_bytes())
                copied.append(name)
    finally:
        STATIC.update(on=False, date=None)
        conn.close()
    print(f"Wrote {len(pages)} pages{' and the two report files' if len(copied) == 2 else ''} "
          f"for the night of {d} to {out}/")
    print(f"Open {out / 'index.html'} in a browser, or zip the folder to share it.")
    return out


# --- server ------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "NotesDesk"

    def log_message(self, fmt, *args):
        pass   # keep the terminal quiet; errors are still printed

    def send(self, status, body, ctype="text/html; charset=utf-8", extra=()):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def error_page(self, status, title, message):
        self.send(status, page(title, f'<h1>{esc(title)}</h1><div class="panel"><pre class="log">{esc(message)}</pre></div>'))

    def handle_safely(self, fn):
        try:
            fn()
        except DeskError as e:
            self.error_page(500, "Something needs fixing", str(e) + "".join(f"\n  {p}" for p in e.problems))
        except Exception as e:
            traceback.print_exc()
            self.error_page(500, "Unexpected error", f"{type(e).__name__}: {e}\n\n(Details are in the terminal running serve.)")

    def do_GET(self):
        self.handle_safely(self._get)

    def do_POST(self):
        self.handle_safely(self._post)

    def _get(self):
        url = urllib.parse.urlsplit(self.path)
        query = urllib.parse.parse_qs(url.query)
        path = urllib.parse.unquote(url.path)

        if path.startswith("/reports/"):
            name = path.split("/", 2)[2]
            f = REPORTS_DIR / name
            if not re.fullmatch(r"(morning|notes)_\d{4}-\d{2}-\d{2}\.(txt|csv)", name) or not f.exists():
                return self.error_page(404, "Report not found",
                                       f"There's no reports/{name}. Reports are written by each nightly run.")
            ctype = "text/plain; charset=utf-8"
            extra = [("Content-Disposition", f'attachment; filename="{name}"')] if name.endswith(".csv") else []
            return self.send(200, f.read_bytes(), ctype, extra)
        if path == "/favicon.ico":
            return self.send(204, b"", "image/x-icon")

        conn = db.connect(autocommit=True)
        try:
            if path == "/":
                body = dashboard(conn, query)
            elif path == "/notes":
                body = notes_page(conn, query)
            elif path.startswith("/note/"):
                cusip = path[len("/note/"):].strip("/").upper()
                body = note_page(conn, cusip, query)
                if body is None:
                    return self.error_page(404, "Note not found", f"There's no note with CUSIP {cusip}.")
            elif path == "/pricing":
                body = pricing_page(conn, query)
            elif path == "/runs":
                body = runs_page(conn)
            else:
                return self.error_page(404, "Page not found", f"There's no page at {path}.")
        finally:
            conn.close()
        self.send(200, body)

    def _post(self):
        if self.path != "/run":
            return self.error_page(404, "Page not found", self.path)
        length = int(self.headers.get("Content-Length") or 0)
        form = urllib.parse.parse_qs(self.rfile.read(length).decode())
        if (form.get("token") or [""])[0] != TOKEN:
            return self.error_page(403, "Form expired",
                                   "This form is from before the server restarted. Reload the Runs page and try again.")
        try:
            d = datetime.date.fromisoformat((form.get("date") or [""])[0])
        except ValueError:
            return self.error_page(400, "Bad date", "Pick a date for the run.")
        ok, log_text = run_nightly(d, "fetch" in form)
        print(f"[serve] nightly {d}: {'finished' if ok else 'failed'}", flush=True)
        conn = db.connect(autocommit=True)
        try:
            self.send(200, runs_page(conn, (ok, d, log_text)))
        finally:
            conn.close()


def serve(port=8000, host="127.0.0.1"):
    conn = db.connect()   # fail early, with the usual friendly message, if the database isn't there
    conn.close()
    try:
        server = ThreadingHTTPServer((host, port), Handler)
    except OSError as e:
        raise DeskError(f"Couldn't start on port {port} ({e.strerror}). Try another: "
                        f"python3 notes_desk.py serve --port {port + 1}")
    where = "(only on this computer)" if host == "127.0.0.1" else "(see compose.yaml for who can reach it)"
    print(f"Notes desk is running at http://localhost:{port}  {where}")
    print("Leave this window open while you use it. Press Ctrl+C to stop.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
