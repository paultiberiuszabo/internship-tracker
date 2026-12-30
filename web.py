#!/usr/bin/env python3
"""Private page. Listens only on this Pi and its Tailscale address, never on the open internet.

In this file, in order:
  1. small helpers for dates and links
  2. one role: title, labels and buttons
  3. the three parts: "For you", "All roles" and "My applications"
  4. the "Sources" page
  5. render(), which puts a whole page together
  6. the web server, which shows pages and saves your choices
  7. the start: find the Tailscale address and listen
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
import rank
from coverage import coverage
from store import CLASHES

PORT = int(os.environ.get("JOBS_PORT", 8080))
TOKEN = secrets.token_urlsafe(24)  # new at every start; proves a request came from our own page
HOSTS = set()  # the only names this server answers to

GOOD_SCORE = 50  # below this a role only shows with "Show long shots too"
GREAT_SCORE = 65  # good enough for "Best to apply to now"
BEST_SCORE = 75  # highlighted
URGENT_DAYS = 7  # closing this soon is marked
NEW_DAYS = 3  # opened this recently is marked
MAX_PLACE = 70  # characters of the place to show
SHOWN_FOR_YOU = 8  # roles in each part of "For you" before "Show more"
MOST_FOR_YOU = 40
SHOWN_IN_LIST = 50  # the same for "All roles"
MAX_BODY = 1000  # bytes; a real "save" request is far smaller
GZIP_LEVEL = 6  # a good balance of size and speed on a Pi
TAILSCALE_TRIES = 30


def read_file(name):
    """Read a text file that lives next to the code."""
    with open(os.path.join(collect.HERE, name)) as file:
        return file.read()


CSS = read_file("page.css")
JS = read_file("page.js")

# Before Claude has read a role, these categories count as long shots
LOWCAT = "('Tech & data','Product, ops & business')"

TABS = [("", "For you"), ("all", "All roles"), ("mine", "My applications")]
# addresses from before the page had three parts, so that old bookmarks keep working
OLD_TABS = {"applied": "mine", "no": "mine", "events": "all", "low": "all"}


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


# ---------- one role ----------
def tag(words, style="", hint=""):
    """A small coloured label. style: "ok" (green), "warn" (orange), "soon" (red) or "" (grey)."""
    title = f' title="{E(hint, True)}"' if hint else ""
    return f'<span class="c {style}"{title}>{E(words)}</span>'


def closing_tag(role):
    deadline = role["deadline"]
    if not nice(deadline):
        return tag("Rolling, can close any day") if role["rolling"] else tag("No closing date given")
    days_left = (date.fromisoformat(deadline) - date.today()).days
    if days_left < 0:
        return tag(f"Closed {nice(deadline)}")
    when = {0: "today", 1: "tomorrow"}.get(days_left, f"in {days_left} days")
    return tag(f"Closes {nice(deadline)}, {when}", "soon" if days_left <= URGENT_DAYS else "")


def new_tag(age):
    """For roles that opened in the last few days."""
    if age is None or age > NEW_DAYS:
        return ""
    when = {0: "today", 1: "yesterday"}.get(max(age, 0), f"{age} days ago")
    return tag(f"Opened {when}", "ok")


def month_name(month):
    """ "2027-02" -> "February 2027"."""
    return f"{date.fromisoformat(month + '-01'):%B %Y}"


VISA_TAGS = {
    "unclear": ("Check visa", "warn"),
    "refuses": ("No visa sponsorship", "soon"),
    "sponsors": ("Sponsors visa", "ok"),
}
FIT_STYLES = {"term": "ok", "clash": "warn"}


def role_tags(role, age):
    """All the labels under the title."""
    tags = []
    opens = collect.opening_month(role)
    if opens is not None:
        tags.append(tag(f"Opens {month_name(opens)}" if opens else "Opening date not announced", "warn"))
    else:
        tags.append(closing_tag(role))
    fit = collect.role_timing(role)
    if role["kind"] == "event":
        tags.append(tag("Event"))
    else:
        tags.append(tag(collect.FITS[fit], FIT_STYLES.get(fit, "")))
    if role["visa"] in VISA_TAGS:
        tags.append(tag(*VISA_TAGS[role["visa"]]))
    if role["broad"]:
        hint = "The advert offers more than modelling: for example board meetings, portfolio companies or fundraising"
        tags.append(tag("Wide exposure", "ok", hint))
    if role["unconfirmed"]:
        hint = "Found by a web search. Check on the firm's own site that it is still open"
        tags.append(tag("To confirm", "warn", hint))
    tags.append(new_tag(age))
    if not role["open"]:
        tags.append(tag("No longer listed", "warn"))
    return "".join(tags)


def role_link(role):
    address = E(safe(role["url"]), True)
    return f'<a href="{address}" target="_blank" rel="noopener noreferrer">{E(role["title"])}</a>'


def role_details(role):
    """What folds out: why it fits, the catch and the facts."""
    facts = [(role["kind"] or "Type unknown").capitalize(), role["cat"] or "Other", role["starts"]]
    facts += [f"{role['months']} months" if (role["months"] or 0) > 1 else "", role["hours"]]
    if role["visa"] == "EU, no visa":
        facts.append("No visa needed")
    facts = " · ".join(E(fact) for fact in facts if fact and fact != "unclear")
    why = E(role["why"] or "Claude has not read this one yet.")
    watch = f'<p class="wt">Watch out: {E(role["watch"])}</p>' if role["watch"] else ""
    return f"<p>{why}</p>{watch}<p>{facts}</p>"


def sort_score(role):
    """The score used for sorting. Unread roles get a guess in the middle."""
    return role["score"] if role["ranked"] and role["score"] is not None else GOOD_SCORE


def is_long_shot(role):
    """Only shown after ticking "Show long shots too"."""
    return not role["good"] or sort_score(role) < GOOD_SCORE


def data_attributes(role, place, opened_on, age):
    """Hidden values on the role, which page.js uses to filter and sort."""
    area = "Events" if role["kind"] == "event" else role["cat"] or "Other"
    when = [collect.role_timing(role)]
    if near_home_in_term(role):
        when.append("home")
    if collect.opening_month(role) is not None:
        when.append("opens")
    values = dict(
        id=role["id"],
        area=area,
        kind=role["kind"] or "",
        score=sort_score(role),
        long=int(is_long_shot(role)),
        wide=int(bool(role["broad"])),
        closes=role["deadline"] or "",
        firm=role["firm"],
        age=999 if age is None else age,  # in days
        place=f"{role['city'] or ''} {role['loc'] or ''} {role['title']}".lower(),
        when=" ".join(when),
        text=f"{role['firm']} {role['title']} {place} {role['why'] or ''} {area}".lower(),
    )
    return " ".join(f'data-{name}="{E(str(value), True)}"' for name, value in values.items())


def role_item(role, first_scan):
    """One role in "For you" or "All roles"."""
    score = role["score"] if role["ranked"] else None
    place = (role["city"] or role["loc"] or "Place not stated")[:MAX_PLACE]
    opened_on = opened(role, first_scan)
    age = (date.today() - date.fromisoformat(opened_on)).days if opened_on else None
    best = "hi" if (score or 0) >= BEST_SCORE else ""
    shown = '<small title="Claude has not read this one yet">not scored</small>' if score is None else score
    return f"""<article class="j" {data_attributes(role, place, opened_on, age)}><div class="s {best}">{shown}</div>
<div class="i"><h3>{role_link(role)}</h3><p class="m"><b>{E(role["firm"])}</b> · {E(place)}</p><p class="tags">{role_tags(role, age)}</p>
<details><summary>Why, and what to watch</summary>{role_details(role)}<button data-s="applied">I already applied</button></details></div>
<div class="a"><button class="y" data-s="saved">Save</button><button data-s="no">Skip</button></div></article>"""


def role_list(roles, first_scan, shown, empty):
    """A list that shows a few roles first; page.js adds the "Show more" button when needed."""
    items = "".join(role_item(role, first_scan) for role in roles)
    return f'<div class="list" data-shown="{shown}">{items}</div><p class="mute" hidden>{empty}</p><button class="more" hidden>Show more</button>'


# ---------- the Sources page ----------
# (group, heading, explanation) in the order they are shown
SOURCE_SECTIONS = (
    (
        "small",
        "Small firms: write to them directly",
        "These rarely post internships, but interns there can see more of the business. Send a short email with your CV and ask about wider exposure. Many expect the local language.",
    ),
    (
        "manual",
        "Searched twice a week",
        "I cannot read these job pages automatically. Every Monday and Thursday Claude searches the web for 20 firms from this list, the next one, and the readable firms that show no suitable internship. For your favourites, also set up a job alert on their site.",
    ),
    (
        "watched",
        "Careers page watched",
        "I read the page but saw no internship links. Some of these pages hide their job list from me, so Claude searches the web for them too.",
    ),
    (
        "lists",
        "Covered through other lists",
        "Not readable directly, but some of their roles come from Veleta or the quant list.",
    ),
    ("direct", "Read directly", "Internships in Europe found today."),
)
CREDITS = '<p class="mute">Extra UK roles come from <a href="https://veletafinance.com/">Veleta Finance</a>; Competitions come partly from <a href="https://www.alphanova.tech/blog/top-quant-hackathons-data-science-competitions">AlphaNova</a>; extra quant roles from <a href="https://github.com/jordan-belfort-ai/Quant-Internships-2027">Quant-Internships-2027</a>. Some job board addresses come from the career-ops registry by Santiago Fernández de Valderrama (CC BY 4.0).</p>'


def firm_link(firm, sites):
    """The firm's name, linked to its website if we know it."""
    if firm not in sites:
        return E(firm)
    return f'<a target=_blank rel=noreferrer href="https://{E(sites[firm], True)}">{E(firm)}</a>'


def search_note(check, note):
    """When this firm was last searched, and what that gave."""
    if not check:
        return "not searched yet" if "robots.txt" not in note else E(note)
    found = check["found"]
    result = "nothing found" if not found else f"{found} role" + ("s" if found > 1 else "")
    return f"searched {nice(check['day'])}: {result}"


def sources_body(database):
    groups, sites = coverage(database)
    searched = {row["firm"]: row for row in database.execute("SELECT * FROM firm_checks")}
    body = ""
    for group, heading, explanation in SOURCE_SECTIONS:
        rows = ""
        for firm, found, note in groups[group]:
            second_column = found if group == "direct" else E(note)
            if group == "manual":
                second_column = search_note(searched.get(firm), note)
            rows += f"<tr><td>{firm_link(firm, sites)}</td><td>{second_column}</td></tr>"
        body += f'<h2>{heading} ({len(groups[group])})</h2><p class="mute">{explanation}</p><div class="w"><table>{rows}</table></div>'
    return body + CREDITS


# ---------- which roles are shown ----------
def undecided_roles(database):
    """Every open role you have not decided on, best first. Nothing is left out: "good" only marks it."""
    # worth showing before Claude has read it
    promising = f"first_look(title) AND COALESCE(cat,'Other') NOT IN {LOWCAT} AND place_fits(loc,title)"
    good = f"COALESCE((ranked=1 AND NOT {CLASHES}) OR (ranked=0 AND {promising}), 0)"
    found = database.execute(
        f"SELECT *, {good} AS good FROM jobs WHERE state='' AND open=1"
        " AND (COALESCE(deadline,'')='' OR deadline>=?) ORDER BY score DESC, firm",
        (date.today().isoformat(),),
    )
    return without_repeats(found.fetchall())


def without_repeats(roles):
    """The same role is sometimes listed twice: keep the first copy, at the place of the last one."""
    unique = {}
    for role in reversed(roles):
        unique[(role["firm"], role["title"], role["loc"])] = role
    return list(unique.values())[::-1]


def first_seen_day(database):
    return database.execute("SELECT min(first_seen) FROM jobs").fetchone()[0] or ""


# ---------- part 1: For you ----------
def near_home_in_term(role):
    """In Milan or remote, and either from February or without a stated start."""
    fit = collect.role_timing(role)
    if fit != "unclear":
        return fit == "term"
    place = f"{role['city'] or ''} {role['loc'] or ''} {role['title']}"
    return bool(collect.MILAN.search(place)) or role["remote"] == "yes"


def for_you(roles):
    """Three short lists; a role is only in the first one that suits it."""
    best, term, opening = [], [], []
    for role in roles:
        if role["kind"] == "event":
            continue
        if collect.opening_month(role) is not None:
            if sort_score(role) >= GOOD_SCORE:
                opening.append(role)
        elif is_long_shot(role):
            continue
        elif role["ranked"] and role["score"] >= GREAT_SCORE:
            best.append(role)
        elif near_home_in_term(role):
            term.append(role)
    term.sort(key=lambda role: (not role["ranked"], -sort_score(role)))
    opening.sort(key=lambda role: collect.opening_month(role) or "9")  # without a date: last
    return best, term, opening


def for_you_body(database, roles):
    best, term, opening = for_you(roles)
    first_scan = first_seen_day(database)
    parts = (
        ("Best to apply to now", "", "/?tab=all", best, "Nothing here right now."),
        (
            "From February, Milan or remote",
            "These fit next to your lessons. If the dates are not stated, check them first.",
            "/?tab=all&amp;when=home",
            term,
            "Nothing here right now.",
        ),
        ("Opening soon", "You cannot apply yet.", "/?tab=all&amp;when=opens", opening, "Nothing announced."),
    )
    body = ""
    for heading, note, link, chosen, empty in parts:
        note = f'<p class="mute">{note}</p>' if note else ""
        body += f'<section><h2>{heading} <a href="{link}">See all</a></h2>{note}{role_list(chosen[:MOST_FOR_YOU], first_scan, SHOWN_FOR_YOU, empty)}</section>'
    return body


# ---------- part 2: All roles ----------
CITIES = [
    ("", "All places"),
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
    ("other", "Other"),
]
WHEN = [
    ("", "Any dates"),
    ("home", "From February, Milan or remote"),
    ("summer", "Summer 2027"),
    ("opens", "Opening later"),
    ("unclear", "Dates not stated"),
    ("clash", "Clashes with uni"),
]
ORDERS = [
    ("fit", "Best fit first"),
    ("closes", "Closing soonest first"),
    ("new", "Just opened (3 days)"),
    ("wide", "Wide exposure only"),
]


def options(choices, selected=""):
    """The <option> list of a drop-down menu."""
    return "".join(
        f'<option value="{value}"{" selected" if value == selected else ""}>{label}</option>'
        for value, label in choices
    )


def menu(name, label, choices):
    return f'<select id="{name}" aria-label="{label}">{options(choices)}</select>'


def filter_bar(roles):
    present = {role["cat"] or "Other" for role in roles if role["kind"] != "event"}
    areas = [name for name in [category for category, _ in collect.CATS] + ["Other"] if name in present]
    areas = [("", "All areas")] + [(E(name, True), E(name)) for name in areas] + [("Events", "Events")]
    menus = menu("when", "When", WHEN) + menu("where", "Where", CITIES) + menu("area", "Area", areas)
    menus += menu("kind", "Type", KINDS)
    return f"""<div class="f"><input id="q" type="search" placeholder="Search firm or role" aria-label="Search">{menus}</div>
<div class="f2"><label><input id="long" type="checkbox"> Show long shots too</label>{menu("order", "Order", ORDERS)}<span id="n" class="mute" role="status"></span></div>"""


def all_roles_body(database, roles):
    empty = "No roles match. Clear a filter or tick “Show long shots too”."
    return filter_bar(roles) + role_list(roles, first_seen_day(database), SHOWN_IN_LIST, empty)


# ---------- part 3: My applications ----------
STATES = {
    "saved": "To apply",
    "applied": "Applied",
    "interview": "Interview",
    "offer": "Offer",
    "rejected": "Rejected",
    "no": "Skipped",
    "": "Undecided",
}
COLUMNS = (
    ("To apply", ("saved",), "Press Save on a role and it waits here."),
    ("Applied", ("applied",), "Move a role here once you have sent it."),
    ("Interview", ("interview",), "Nothing yet."),
    ("Result", ("offer", "rejected"), "Nothing yet."),
)


def decided_roles(database):
    """The roles you saved, applied to or skipped. They stay here even after they close."""
    found = database.execute(
        "SELECT * FROM jobs WHERE state!='' ORDER BY CASE WHEN COALESCE(deadline,'')='' THEN '9' ELSE deadline END, firm"
    )
    return without_repeats(found.fetchall())


def application_card(role):
    """One role with a menu to move it on."""
    choices = "".join(
        f'<option value="{state}"{" selected" if state == role["state"] else ""}>{label}</option>'
        for state, label in STATES.items()
    )
    tags = ""
    if role["state"] == "saved":
        tags = role_tags(role, None)
    elif role["state"] in ("offer", "rejected"):
        tags = tag(STATES[role["state"]], "ok" if role["state"] == "offer" else "")
    since = f" · since {nice(role['decided'])}" if nice(role["decided"]) else ""
    place = (role["city"] or role["loc"] or "Place not stated")[:MAX_PLACE]
    return f"""<article class="card" data-id="{E(role["id"], True)}"><h3>{role_link(role)}</h3><p class="m"><b>{E(role["firm"])}</b> · {E(place)}{since}</p>
<p class="tags">{tags}</p><details><summary>Why, and what to watch</summary>{role_details(role)}</details>
<label class="move">Move to <select data-was="{role["state"]}">{choices}</select></label></article>"""


def my_applications_body(roles):
    body = ""
    for heading, states, empty in COLUMNS:
        chosen = [role for role in roles if role["state"] in states]
        cards = "".join(application_card(role) for role in chosen) or f'<p class="mute">{empty}</p>'
        body += f"<section><h2>{heading} <span>{len(chosen)}</span></h2>{cards}</section>"
    skipped = [role for role in roles if role["state"] == "no"]
    cards = "".join(application_card(role) for role in skipped) or '<p class="mute">Nothing skipped yet.</p>'
    return f'<div class="k">{body}</div><details class="skipped"><summary>Skipped ({len(skipped)})</summary><div class="k">{cards}</div></details>'


# ---------- the whole page ----------
def nav_links(current, counts):
    links = ""
    for tab, label in TABS:
        address = "?tab=" + tab if tab else ""
        here = ' class="on" aria-current="page"' if tab == current else ""
        number = f" <span>{counts[tab]}</span>" if tab in counts else ""
        links += f'<a href="/{address}"{here}>{label}{number}</a>'
    return links


def page_header(database, current, counts):
    """The title, when the last check ran, and the tabs."""
    notes = dict(database.execute("SELECT k,v FROM meta").fetchall())
    # long shots are not counted: Claude leaves them out on purpose
    waiting = sum(not role["ranked"] for role in rank.waiting_roles(database, None, False))
    queue = f" · {waiting} waiting for a score" if waiting else ""
    checked = E(notes.get("collected", "never"))
    return f'<header><h1>Internships</h1><span class="mute">Last checked {checked}{queue} · <a href="/?tab=sources">Sources</a></span></header><nav>{nav_links(current, counts)}</nav>'


def render(tab):
    """The complete HTML page for one tab."""
    tab = OLD_TABS.get(tab, tab)
    database = collect.db()
    undecided, decided = undecided_roles(database), decided_roles(database)
    counts = {"all": len(undecided), "mine": sum(role["state"] != "no" for role in decided)}
    head = page_header(database, tab, counts)
    if tab == "sources":
        body = sources_body(database)
    elif tab == "mine":
        body = my_applications_body(decided)
    elif tab == "all":
        body = all_roles_body(database, undecided)
    else:
        body = for_you_body(database, undecided)
    undo = '<div id="u" role="status" hidden><span id="um"></span><button id="ub">Undo</button></div>'
    return f'<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Internships</title><style>{CSS}</style><body data-x="{TOKEN}"><main>{head}{body}</main>{undo}<script nonce="{TOKEN}">{JS}</script></body></html>'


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
        if address.path != "/" or tab not in (*dict(TABS), *OLD_TABS, "sources"):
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
        assert change["state"] in STATES and isinstance(change["id"], str)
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
            "UPDATE jobs SET state=?, decided=? WHERE EXISTS (SELECT 1 FROM jobs k WHERE k.id=? AND k.firm=jobs.firm AND k.title=jobs.title AND k.loc IS jobs.loc)",
            (change["state"], date.today().isoformat(), change["id"]),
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
    threading.Thread(target=render, args=("",), daemon=True).start()  # so that your first visit is quick too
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
