#!/usr/bin/env python3
"""Private page. Listens only on this Pi and its Tailscale address, never on the open internet.

In this file, in order:
  1. small helpers for dates and links
  2. one row of the table of roles
  3. the "Sources" tab
  4. render(), which puts a whole page together
  5. the web server, which shows pages and saves "Applied" / "Not interested"
  6. the start: find the Tailscale address and listen
"""

import gzip
import hmac
import json
import os
import secrets
import subprocess
import sys
import threading
import time
from datetime import date
from html import escape as E
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import collect

PORT = int(os.environ.get("JOBS_PORT", 8080))
TOKEN = secrets.token_urlsafe(24)  # new at every start; proves a request came from our own page
HOSTS = set()  # the only names this server answers to

GOOD_SCORE = 65  # shown under "Good matches"
BEST_SCORE = 75  # highlighted
LOW_SCORE = 45  # below this a role goes under "Low match"
URGENT_DAYS = 7  # closing this soon is marked
NEW_DAYS = 3  # opened this recently is marked
MAX_PLACE = 70  # characters of the place to show
MAX_BODY = 1000  # bytes; a real "save" request is far smaller
GZIP_LEVEL = 6  # a good balance of size and speed on a Pi
TAILSCALE_TRIES = 30


def read_file(name):
    """Read a text file that lives next to the code."""
    with open(os.path.join(collect.HERE, name)) as file:
        return file.read()


def read_json(name):
    with open(os.path.join(collect.HERE, name)) as file:
        return json.load(file)


CSS = read_file("page.css")
JS = read_file("page.js")

# Before Claude has read a role, these categories wait under Low match
LOWCAT = "('Tech & data','Product, ops & business')"

TABS = [
    ("", "Undecided"),
    ("applied", "Applied"),
    ("no", "Not interested"),
    ("low", "Low match"),
    ("sources", "Sources"),
]


# ---------- small helpers ----------
def nice(day):
    """ "2027-01-05" -> "5 Jan 2027". Returns "" if it is not a date."""
    try:
        parsed = date.fromisoformat(day)
        return f"{parsed.day} {parsed:%b %Y}"
    except (ValueError, TypeError):
        return ""


def safe(url):
    """Only web addresses become links, never "javascript:" and the like."""
    return url if urlsplit(url).scheme in ("http", "https") else "#"


def opened(role, first_scan):
    """The firm's own date; without one, the day it first appeared after the very first scan."""
    posted = (role["posted"] or "")[:10]
    if nice(posted):
        return posted
    if role["first_seen"] > first_scan:
        return role["first_seen"]
    return ""


# ---------- one row of the table ----------
def closing_cell(deadline):
    """Returns (HTML for the closing date, group number used for sorting by closing date)."""
    if not nice(deadline):
        return '<span class="mute">Not stated</span>', 2
    days_left = (date.fromisoformat(deadline) - date.today()).days
    if days_left < 0:
        when = "closed"
    elif days_left == 0:
        when = "today"
    elif days_left == 1:
        when = "tomorrow"
    else:
        when = f"in {days_left} days"
    style = "c soon" if 0 <= days_left <= URGENT_DAYS else ""
    group = 0 if days_left <= URGENT_DAYS else 1
    cell = f'<span class="{style}">{nice(deadline)}</span><span class="sub">{when}</span>'
    return cell, group


def new_label(age):
    """The small "opened ... ago" label, for roles that opened in the last few days."""
    if age is None or age > NEW_DAYS:
        return ""
    if age <= 0:
        when = "today"
    elif age == 1:
        when = "yesterday"
    else:
        when = f"{age} days ago"
    return f'<span class="c ok sub2">opened {when}</span>'


def visa_cell(visa):
    cells = {
        "unclear": '<span class="c warn">Check</span>',
        "refuses": '<span class="c soon">Refuses</span>',
        "sponsors": '<span class="c ok">Sponsors</span>',
        "EU, no visa": "Not needed",
    }
    return cells.get(visa, '<span class="mute">Unknown</span>')


def buttons_cell(tab):
    """On the undecided tabs you decide; on the others you can undo."""
    if tab in ("", "low"):
        buttons = [("applied", "Applied", "y"), ("no", "Not interested", "")]
    else:
        buttons = [("", "Undo", "")]
    return "".join(
        f'<button class="{style}" data-s="{state}">{label}</button>' for state, label, style in buttons
    )


def sort_score(role, score):
    """The score used for sorting. Unread roles get a guess, higher near home."""
    if score is not None:
        return score
    near_home = collect.HOME.search(f"{role['loc']} {role['title']}")
    if role["cat"] != "Other" and near_home:
        return GOOD_SCORE
    return 50


def data_attributes(role, score, group, place, opened_on, age):
    """Hidden values on the row, which page.js uses to filter and sort."""
    values = dict(
        id=role["id"],
        c=role["cat"] or "Other",  # category
        k=role["kind"] or "",  # kind of internship
        s=sort_score(role, score),
        g=group,  # closing group
        w=int(bool(role["broad"])),  # wide exposure
        d=role["deadline"] or "",
        f=role["firm"],
        n=opened_on,
        a=999 if age is None else age,  # age in days
        p=f"{role['city'] or ''} {role['loc'] or ''} {role['title']}".lower(),  # for the city filter
        t=f"{role['firm']} {role['title']} {place} {role['why'] or ''} {role['cat'] or ''}".lower(),  # search
    )
    return " ".join(f'data-{name}="{E(str(value), True)}"' for name, value in values.items())


def score_cell(score):
    style = "hi" if (score or 0) >= BEST_SCORE else ""
    if score is None:
        shown = '<span class="sub" title="Claude has not read this one yet">not read</span>'
    else:
        shown = score
    return f'<td class="s {style}">{shown}</td>'


def role_cell(role):
    """The title with its link, the wide exposure label and Claude's reason."""
    link = f'<a href="{E(safe(role["url"]), True)}" target="_blank" rel="noopener noreferrer">{E(role["title"])}</a>'
    wide_label = ""
    if role["broad"]:
        wide_label = ' <span class="c ok wide" title="The advert offers more than modelling: for example board meetings, portfolio companies or fundraising">Wide exposure</span>'
    why = f"<p>{E(role['why'])}</p>" if role["why"] else ""
    return f'<td class="role">{link}{wide_label}{why}</td>'


def kind_cell(role):
    kind = E((role["kind"] or "Unknown").capitalize())
    starts = f'<span class="sub">{E(role["starts"])}</span>' if role["starts"] else ""
    return f"<td>{kind}{starts}</td>"


def row(role, tab, first_scan):
    """One role as a table row."""
    close, group = closing_cell(role["deadline"])
    score = role["score"] if role["ranked"] else None
    place = role["city"] or role["loc"] or "Not stated"
    opened_on = opened(role, first_scan)
    age = (date.today() - date.fromisoformat(opened_on)).days if opened_on else None
    close += new_label(age)
    gone = "" if role["open"] else '<span class="sub">no longer listed</span>'
    attributes = data_attributes(role, score, group, place, opened_on, age)
    cells = [
        score_cell(score),
        f'<td class="firm">{E(role["firm"])}<span class="sub">{E(role["cat"] or "Other")}</span></td>',
        role_cell(role),
        f"<td>{E(place[:MAX_PLACE])}</td>",
        kind_cell(role),
        f"<td>{close}{gone}</td>",
        f"<td>{visa_cell(role['visa'])}</td>",
        f'<td class="wt">{E(role["watch"] or "")}</td>',
        f"<td>{buttons_cell(tab)}</td>",
    ]
    return f'<tr class="j" {attributes}>{"".join(cells)}</tr>'


# ---------- the Sources tab ----------
def coverage(database):
    """Sort every firm by how well we can follow it. Returns (groups, firm websites)."""
    firms = read_json("firms.json")
    sites = read_json("sites.json")
    # one source can cover several firms: the others are listed under "also"
    also = {
        f"{board['type']}:{board['ref']}|{board['firm']}": board.get("also", [])
        for board in read_json("boards.json")
    }
    sources = {}  # firm -> its sources
    for source in database.execute("SELECT * FROM boards"):
        if source["board"] not in also:
            continue  # a source that is no longer used
        for firm in [source["firm"], *also[source["board"]]]:
            sources.setdefault(firm, []).append(source)

    on_lists = {
        found[0]
        for found in database.execute(
            "SELECT DISTINCT firm FROM jobs WHERE board LIKE 'trackr:%' OR board LIKE 'veleta:%' OR board LIKE 'quantlist:%'"
        )
    }
    small_firms = {firm: city for city, names in read_json("contact.json").items() for firm in names}

    groups = dict(direct=[], watched=[], trackr=[], manual=[], small=[])  # entries: (firm, roles, note)
    for firm in firms:
        mine = sources.get(firm, [])
        working = [source for source in mine if source["ok"]]
        note = "; ".join(sorted({source["note"] for source in mine if not source["ok"]}))
        # a plain careers page only counts if something was found on it
        real = [s for s in working if not s["board"].startswith("page:") or s["found"]]
        if real:
            groups["direct"].append((firm, sum(source["found"] for source in real), ""))
        elif firm in small_firms:
            groups["small"].append((firm, 0, small_firms[firm]))
        elif firm in on_lists:
            groups["trackr"].append((firm, 0, note))
        elif working:
            groups["watched"].append((firm, 0, ""))
        else:
            groups["manual"].append((firm, 0, note or "no readable job page found"))
    return groups, sites


# (group, heading, explanation) in the order they are shown
SOURCE_SECTIONS = (
    (
        "small",
        "Small firms: write to them directly",
        "These rarely post internships, but interns there can see more of the business. Send a short email with your CV and ask about wider exposure. Many expect the local language.",
    ),
    (
        "manual",
        "Check these yourself",
        "I could not read these automatically. Set up a job alert on their site, or look now and then.",
    ),
    (
        "watched",
        "Careers page watched",
        "I read the page but saw no internship links. Some of these pages may hide their job list from me.",
    ),
    (
        "trackr",
        "Covered through other lists",
        "Not readable directly, but some of their roles come from Trackr, Veleta or the quant list.",
    ),
    ("direct", "Read directly", "Internships in Europe found today."),
)
CREDITS = '<p class="mute">UK dates and extra roles come from <a href="https://app.the-trackr.com/uk-finance">Trackr</a> and <a href="https://veletafinance.com/">Veleta Finance</a>; extra quant roles from <a href="https://github.com/jordan-belfort-ai/Quant-Internships-2027">Quant-Internships-2027</a>. Some job board addresses come from the career-ops registry by Santiago Fernández de Valderrama (CC BY 4.0).</p>'


def firm_link(firm, sites):
    """The firm's name, linked to its website if we know it."""
    if firm not in sites:
        return E(firm)
    return f'<a target=_blank rel=noreferrer href="https://{E(sites[firm], True)}">{E(firm)}</a>'


def sources_body(database):
    groups, sites = coverage(database)
    body = ""
    for group, heading, explanation in SOURCE_SECTIONS:
        rows = ""
        for firm, found, note in groups[group]:
            second_column = found if group == "direct" else E(note)
            rows += f"<tr><td>{firm_link(firm, sites)}</td><td>{second_column}</td></tr>"
        body += f'<h2>{heading} ({len(groups[group])})</h2><p class="mute">{explanation}</p><div class="w"><table>{rows}</table></div>'
    return body + CREDITS


# ---------- the tabs with roles ----------
CITIES = [
    ("", "All cities"),
    ("milan", "Milan"),
    ("london", "London"),
    ("bucharest|bucure", "Bucharest"),
    ("cluj", "Cluj"),
    ("iasi|iași", "Iași"),
    ("barcelona", "Barcelona"),
    ("madrid", "Madrid"),
    ("lisbon|lisboa", "Lisbon"),
    ("amsterdam", "Amsterdam"),
    ("berlin", "Berlin"),
    ("dubai", "Dubai"),
    ("abu dhabi", "Abu Dhabi"),
    ("paris", "Paris"),
    ("frankfurt", "Frankfurt"),
]
KINDS = [
    ("", "All types"),
    ("summer", "Summer"),
    ("off-cycle", "Off-cycle"),
    ("placement", "Placement"),
    ("event", "Event"),
    ("other", "Other"),
]
MATCHES = [("75", "Best matches (75+)"), ("65", "Good matches (65+)"), ("0", "All, including long shots")]
VIEWS = (
    ("best", "Best fit for me"),
    ("week", "Closing this week <span></span>"),
    ("close", "By closing date"),
    ("new", "Just opened (3 days) <span></span>"),
    ("wide", "Wide exposure <span></span>"),
)
COLUMN_WIDTHS = ("58px", "12%", "26%", "11%", "8%", "11%", "8%", "15%", "136px")
COLUMN_HEADINGS = (
    "Score",
    "Firm",
    "Role and why it fits",
    "Place",
    "Type",
    "Closes",
    "Visa",
    "Watch out",
    "Decision",
)


def options(choices, selected=""):
    """The <option> list of a drop-down menu."""
    return "".join(
        f'<option value="{value}"{" selected" if value == selected else ""}>{label}</option>'
        for value, label in choices
    )


def filter_bar(tab):
    """The search box and drop-down menus. The match menu only shows on the first tab."""
    match_hidden = "" if tab == "" else "hidden"
    match_selected = str(GOOD_SCORE) if tab == "" else "0"
    return f"""<div class="f"><input id="q" type="search" placeholder="Search firm or role" aria-label="Search"><select id="c" aria-label="City">{options(CITIES)}</select><select id="k" aria-label="Type">{options(KINDS)}</select><select id="m" aria-label="Match" {match_hidden}>{options(MATCHES, match_selected)}</select><span id="n" role="status"></span></div>"""


def view_buttons():
    buttons = "".join(
        f'<button data-v="{view}" aria-pressed="false">{label}</button>' for view, label in VIEWS
    )
    return f'<div id="views" role="group" aria-label="View">{buttons}</div>'


def category_buttons(roles):
    """One button for each category that has at least one role here."""
    present = {role["cat"] or "Other" for role in roles}
    everything = '<button data-c="" aria-pressed="true">All <span></span></button>'
    buttons = ""
    for name in [category for category, _ in collect.CATS] + ["Other"]:
        if name in present:
            buttons += (
                f'<button data-c="{E(name, True)}" aria-pressed="false">{E(name)} <span></span></button>'
            )
    return f'<div id="cats" role="group" aria-label="Category">{everything}{buttons}</div>'


def roles_table(roles, tab, first_scan):
    columns = "".join(f'<col style="width:{width}">' for width in COLUMN_WIDTHS)
    headings = "".join(f"<th>{heading}</th>" for heading in COLUMN_HEADINGS)
    rows = "".join(row(role, tab, first_scan) for role in roles)
    return f'<table class="r"><colgroup>{columns}</colgroup><thead><tr>{headings}</tr></thead><tbody id="rows">{rows}</tbody></table><div id="u" hidden><span id="um"></span><button id="ub">Undo</button></div>'


def without_repeats(roles):
    """The same role is sometimes listed twice: keep the first copy, at the place of the last one."""
    unique = {}
    for role in reversed(roles):
        unique[(role["firm"], role["title"], role["loc"])] = role
    return list(unique.values())[::-1]


def roles_body(database, tab, condition, today):
    found = database.execute(f"SELECT * FROM jobs WHERE {condition} ORDER BY score DESC, firm", (today,))
    roles = without_repeats(found.fetchall())
    first_scan = database.execute("SELECT min(first_seen) FROM jobs").fetchone()[0] or ""
    return view_buttons() + category_buttons(roles) + filter_bar(tab) + roles_table(roles, tab, first_scan)


# ---------- the whole page ----------
def tab_conditions():
    """For each tab with roles, the SQL that picks them. Each has one "?", filled with today's date."""
    live = "open=1 AND (COALESCE(deadline,'')='' OR deadline>=?) AND state=''"
    # worth showing before Claude has read it
    promising = f"first_look(title) AND COALESCE(cat,'Other') NOT IN {LOWCAT}"
    return {
        "": f"{live} AND ((ranked=1 AND score>={LOW_SCORE}) OR (ranked=0 AND {promising}))",
        "low": f"{live} AND ((ranked=1 AND score<{LOW_SCORE}) OR (ranked=0 AND NOT ({promising})))",
        # "?!=''" is always true: it is only there so that these also use the one "?"
        "applied": "state='applied' AND ?!=''",
        "no": "state='no' AND ?!=''",
    }


def tab_counts(database, conditions, today):
    """How many different roles each tab holds."""
    counts = {}
    for tab, condition in conditions.items():
        query = f"SELECT count(DISTINCT firm||'|'||title||'|'||COALESCE(loc,'')) FROM jobs WHERE {condition}"
        counts[tab] = database.execute(query, (today,)).fetchone()[0]
    return counts


def nav_links(current, counts):
    links = ""
    for tab, label in TABS:
        address = "?tab=" + tab if tab else ""
        style = "on" if tab == current else ""
        number = f" ({counts[tab]})" if tab in counts else ""
        links += f'<a href="/{address}" class="{style}">{label}{number}</a>'
    return links


def page_header(database, current, counts):
    """The title, when the last check ran, and the tabs."""
    notes = dict(database.execute("SELECT k,v FROM meta").fetchall())
    waiting = database.execute("SELECT count(*) FROM jobs WHERE ranked=0 AND open=1 AND tries<3").fetchone()[
        0
    ]
    queue = f" · {waiting} waiting for Claude" if waiting else ""
    checked = E(notes.get("collected", "never"))
    return f'<header><h1>Internships</h1><span class="mute">Last checked {checked}{queue}</span></header><nav>{nav_links(current, counts)}</nav>'


def render(tab):
    """The complete HTML page for one tab."""
    database = collect.db()
    database.create_function("first_look", 1, collect.first_look)  # so that SQL can call it
    today = date.today().isoformat()
    conditions = tab_conditions()
    counts = tab_counts(database, conditions, today)
    head = page_header(database, tab, counts)
    if tab == "sources":
        body = sources_body(database)
    else:
        body = roles_body(database, tab, conditions[tab], today)
    state = tab if tab in ("applied", "no") else ""
    return f'<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Internships</title><style>{CSS}</style><body data-x="{TOKEN}" data-tab="{state}"><main>{head}{body}</main><script nonce="{TOKEN}">{JS}</script></body></html>'


# ---------- the web server ----------
def security_policy():
    """Only our own style and script may run, and no other site may show this page inside its own."""
    return f"default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-{TOKEN}'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"


class H(BaseHTTPRequestHandler):
    """Answers one request."""

    server_version = "jobs"
    sys_version = ""  # do not tell visitors which Python runs here
    timeout = 20

    def log_message(self, *args):
        pass  # keep no access log

    def out(self, code, body, content_type="text/html; charset=utf-8", may_compress=False):
        """Send an answer, compressed if asked for and the browser accepts it."""
        data = body.encode()
        compress = may_compress and "gzip" in (self.headers.get("Accept-Encoding") or "")
        if compress:
            data = gzip.compress(data, GZIP_LEVEL)
        headers = [
            ("Content-Type", content_type),
            ("Content-Length", str(len(data))),
            ("Cache-Control", "no-store"),
            ("X-Content-Type-Options", "nosniff"),
            ("Referrer-Policy", "no-referrer"),
            ("Content-Security-Policy", security_policy()),
        ]
        if compress:
            headers += [("Content-Encoding", "gzip"), ("Vary", "Accept-Encoding")]
        self.send_response(code)
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def ok_host(self):
        """Refuse other host names, so that a web site cannot reach this server through your browser."""
        host = (self.headers.get("Host") or "").lower()
        return host.rsplit(":", 1)[0] in HOSTS  # without the port number

    def do_GET(self):
        if not self.ok_host():
            return self.out(403, "Unknown address")
        address = urlsplit(self.path)
        tab = parse_qs(address.query).get("tab", [""])[0]
        if address.path != "/" or tab not in dict(TABS):
            return self.out(404, "Not found")
        self.out(200, render(tab), may_compress=True)

    def token_ok(self):
        sent = self.headers.get("X-Token") or ""
        return hmac.compare_digest(sent, TOKEN)  # takes the same time however wrong the guess is

    def read_change(self):
        """The role id and new state sent by page.js. Raises an error for anything else."""
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 < length < MAX_BODY:
            raise ValueError
        change = json.loads(self.rfile.read(length))
        assert change["state"] in ("", "applied", "no") and isinstance(change["id"], str)
        return change

    def do_POST(self):
        if not self.ok_host() or self.path != "/state" or not self.token_ok():
            return self.out(403, "Not allowed")
        try:
            change = self.read_change()
        except Exception:
            return self.out(400, "Bad request")
        database = collect.db()
        # also update the copies of this role that are listed twice
        result = database.execute(
            "UPDATE jobs SET state=? WHERE EXISTS (SELECT 1 FROM jobs k WHERE k.id=? AND k.firm=jobs.firm AND k.title=jobs.title AND k.loc=jobs.loc)",
            (change["state"], change["id"]),
        )
        database.commit()
        self.out(200 if result.rowcount else 404, "ok")


# ---------- starting ----------
def tailscale():
    """Returns (IP address, full name, short name) of this Pi on Tailscale, or None."""
    for _ in range(TAILSCALE_TRIES):  # Tailscale may need a moment after a restart
        try:
            answer = subprocess.run(
                ["tailscale", "status", "--json", "--peers=false"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            me = json.loads(answer.stdout)["Self"]
            ip = next(address for address in me["TailscaleIPs"] if "." in address)  # the IPv4 one
            return ip, me["DNSName"].rstrip(".").lower(), me["HostName"].lower()
        except Exception:
            time.sleep(4)
    return None


def main():
    HOSTS.update({"127.0.0.1", "localhost"})
    local_only = "--local" in sys.argv
    found = None if local_only else tailscale()
    if found:
        ip, full_name, host_name = found
        short_name = full_name.split(".")[0]
        HOSTS.update({ip, full_name, host_name, short_name})
        server = ThreadingHTTPServer((ip, PORT), H)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        print(f"http://{short_name}:{PORT}", flush=True)
    elif not local_only:
        sys.exit("Tailscale is not ready")
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()


if __name__ == "__main__":
    main()
