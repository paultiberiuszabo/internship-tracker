#!/usr/bin/env python3
"""Step 1 of the daily check: collect internships from the firms' public job pages.

No AI and no logins. What happens, in order (see main() at the bottom):
  1. read every source in boards.json, several at a time
  2. save new roles, refresh known ones, close the ones that disappeared
  3. tidy up: categories, closing dates and repeated roles

Run by hand:  python3 collect.py               every source
              python3 collect.py resume        only sources not read yet today
              python3 collect.py retry         only sources that were too busy
              python3 collect.py "citi" "ubs"  only these firms
"""
import json
import os
import re
import sys
import time
import urllib.error
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from urllib.parse import urlsplit

from readers import LISTS, READERS, advert_text
from report import add_report_roles
from rules import *  # noqa: F403  other files use these as collect.<name>
from rules import (
    fingerprint,
    find_deadline,
    good_date,
    guess_cat,
    is_not_an_advert,
    is_rolling,
    is_same_role,
    wanted,
)
from store import SHORT_ADVERT, TO_APPLY, DATA, HERE, db, merge_twins, role_id  # noqa: F401
from web_client import Blocked, Busy, get, get_json, text

LIST_TIME_LIMIT = 240  # seconds spent opening adverts found on other people's lists
MAX_ADVERT = 9000  # characters of advert text to keep
WORKDAY_REFUSALS = 2  # after this many "too busy" answers in a row, leave a Workday server alone
TRY_LATER = "will try again in an hour"
SHORT_ADVERTS_PER_RUN = 250
DATES_PER_RUN = 60  # adverts opened again around their closing date
DATE_WINDOW = (-10, 2)  # days before and after today
MISSES_BEFORE_CLOSED = 2  # a role is closed after its source was read fine this often without it


def load_home_cities():
    """Small firms often do not say where a role is, so remember where each firm is based."""
    try:
        with open(os.path.join(HERE, "contact.json")) as file:
            firms_by_city = json.load(file)
    except OSError:
        return {}
    return {firm: city for city, firms in firms_by_city.items() for firm in firms}


HOME_CITY = load_home_cities()


def board_key(board):
    return f"{board['type']}:{board['ref']}|{board['firm']}"


# ---------- reading one source ----------
def add_details(role):
    """Open the advert itself and fill in its text, and place and dates if the site gives them."""
    try:
        details = role["more"]()
    except Exception as error:
        role["desc"] = role["desc"] or f"(details could not be read: {error})"
        return
    if not isinstance(details, dict):
        role["desc"] = details
        return
    role["desc"] = details["desc"]
    role["loc"] = details["loc"] or role["loc"]
    role["posted"] = details.get("posted") or role["posted"]
    role["deadline"] = role["deadline"] or details.get("deadline") or ""


_too_short = set()  # ids of roles whose advert was not read properly, so it is worth reading again


def read_board(board, known, seen_by_firm=None):
    """Read one source. Returns (board, wanted roles, number of roles listed, error or None)."""
    firm, kind = board["firm"], board["type"]
    is_list = kind in LISTS
    give_up_at = time.time() + LIST_TIME_LIMIT
    kept = []
    try:
        roles = READERS[kind](board["ref"])
        for role in roles:
            if not role["loc"] and not is_list and firm in HOME_CITY:
                role["loc"] = "Firm based in " + HOME_CITY[firm]
            role["firm"] = role["firm"] or firm
            role["id"] = role_id(role["firm"], role["url"])
            # a role we already have stays, even if the rules became stricter since
            is_article = kind == "page" and is_not_an_advert(role["title"], role["url"])
            if (is_article or not wanted(role)) and role["id"] not in known:
                continue

            if is_list and role["more"]:
                already_read = (seen_by_firm or {}).get(role["firm"], [])
                if time.time() > give_up_at or find_twin(role, already_read):
                    role["desc"] = f"(Listed on {kind}; employer page not read yet.)"
                    role["more"] = None

            if role["more"] and (role["id"] not in known or role["id"] in _too_short):
                add_details(role)
                if not wanted(role) and role["id"] not in known:  # the details can reveal another city
                    continue
            role["more"] = None
            role["deadline"] = good_date(role["deadline"])  # sites sometimes send something else
            kept.append(role)
        return board, kept, len(roles), None
    except (Blocked, Busy) as error:
        return board, [], 0, str(error)
    except urllib.error.HTTPError as error:
        return board, [], 0, f"site answered {error.code}"
    except Exception as error:
        return board, [], 0, f"{type(error).__name__}: {str(error)[:120]}"


def find_twin(role, already_read):
    """The id of the same role read from another source, or None."""
    mine = fingerprint(role)
    return next((other_id for other_id, other in already_read if is_same_role(mine, other)), None)


def read_workday_server(boards, known):
    """Read the firms on one Workday server one after the other. Stops asking once it says "too busy"."""
    results, refusals = [], 0
    for board in boards:
        if refusals >= WORKDAY_REFUSALS:
            results.append((board, [], 0, f"site is busy, {TRY_LATER}"))
            continue
        result = read_board(board, known)
        refusals = refusals + 1 if is_busy(result[3]) else 0
        results.append(result)
    return results


def is_busy(error):
    return bool(error) and ("busy" in error or "429" in error)


def read_all(boards, known, seen_by_firm):
    """Read all sources and yield each result as soon as it is ready."""
    list_boards = [b for b in boards if b["type"] in LISTS]
    normal_boards = [b for b in boards if b["type"] not in (*LISTS, "workday")]
    normal_boards.sort(key=lambda board: board["type"] == "page")  # these can need the slow browser
    servers = {}  # Workday server -> its firms
    for board in boards:
        if board["type"] == "workday":
            servers.setdefault(board["ref"].split("/")[1], []).append(board)
    busy = []
    with ThreadPoolExecutor(10) as normal_lane, ThreadPoolExecutor(len(servers) or 1) as workday_lanes:
        slow_jobs = [workday_lanes.submit(read_workday_server, b, known) for b in servers.values()]
        for job in as_completed([normal_lane.submit(read_board, b, known) for b in normal_boards]):
            result = job.result()
            if is_busy(result[3]):
                busy.append(result[0])
            else:
                yield result
        for board in busy:
            time.sleep(5)
            yield read_board(board, known)  # one calm second try
        for job in as_completed(slow_jobs):
            yield from job.result()
        for board in list_boards:  # last, so they only add what the firms' own pages did not show
            yield read_board(board, known, seen_by_firm)


# ---------- saving ----------
def save_board(database, board, roles_found, listed, error, today):
    database.execute(
        """INSERT INTO boards VALUES(?,?,?,?,?,?,?)
           ON CONFLICT(board) DO UPDATE SET ok=excluded.ok, found=excluded.found, total=excluded.total,
                                            note=excluded.note, checked=excluded.checked""",
        (board_key(board), board["firm"], int(not error), roles_found, listed, error or "", today),
    )


def save_new_role(database, role, key, today):
    values = {
        "id": role["id"],
        "firm": role["firm"],
        "title": role["title"],
        "loc": role["loc"],
        "url": role["url"],
        "board": key,
        "descr": role["desc"][:MAX_ADVERT],
        "posted": role["posted"],
        "first_seen": today,
        "last_seen": today,
        "deadline": role["deadline"],
        "cat": guess_cat(role["title"], role["firm"]),
    }
    marks = ",".join("?" * len(values))
    database.execute(f"INSERT INTO jobs({','.join(values)}) VALUES({marks})", tuple(values.values()))


def refresh_role(database, role, today):
    database.execute(
        """UPDATE jobs SET last_seen=?, missed=0, open=1,
                  posted=COALESCE(NULLIF(posted,''),?), deadline=COALESCE(NULLIF(?,''),deadline)
           WHERE id=?""",
        (today, role["posted"], role["deadline"], role["id"]),
    )
    if (
        role["id"] in _too_short
        and len(role["desc"]) >= SHORT_ADVERT
        and "could not be read" not in role["desc"]
    ):
        save_advert(database, role["id"], role["desc"], role["loc"])


def still_online(url, title):
    """Open the advert's own page. When in doubt, the role stays."""
    try:
        words = text(get(url))
    except urllib.error.HTTPError as error:
        return error.code not in (404, 410)
    except Exception:
        return True
    if CLOSED.search(words):
        return False
    title_words = re.findall(r"\w{4,}", title.lower())
    present = sum(word in words.lower() for word in title_words)
    # a page that builds itself with scripts has little text, and then we cannot tell
    return len(words) < 500 or present * 2 >= len(title_words)


def still_listed(url):
    """Ask Workday for this one advert. When in doubt, the role stays."""
    parts = re.match(r"https://([\w-]+)(\.wd\d+\.myworkdayjobs\.com)/([^/]+)(/job/.+)", url)
    if not parts:
        return True
    company, server, site, path = parts.groups()
    try:
        advert = get_json(f"https://{company}{server}/wday/cxs/{company}/{site}{path}")
        return bool(advert.get("jobPostingInfo", {}).get("canApply", True))
    except urllib.error.HTTPError as error:
        return error.code not in (404, 410)
    except Exception:
        return True


def close_missing(database, key, ids_seen):
    marks = ",".join("?" * len(ids_seen))
    database.execute(
        f"UPDATE jobs SET missed=missed+1 WHERE board=? AND open=1 AND id NOT IN ({marks})", (key, *ids_seen)
    )
    if key.startswith(("workday:", "page:")):  # their lists do not always show everything, so ask first
        missing = database.execute(
            "SELECT id,url,title FROM jobs WHERE board=? AND open=1 AND missed>=?",
            (key, MISSES_BEFORE_CLOSED),
        ).fetchall()
        # save now: while we wait for a site, the page and Claude must be able to save too
        database.commit()
        found_again = [
            role["id"]
            for role in missing
            if (
                still_listed(role["url"])
                if key.startswith("workday:")
                else still_online(role["url"], role["title"])
            )
        ]
        database.executemany("UPDATE jobs SET missed=0 WHERE id=?", [(role_key,) for role_key in found_again])
    database.execute("UPDATE jobs SET open=0 WHERE board=? AND missed>=?", (key, MISSES_BEFORE_CLOSED))


def save_roles(database, board, roles, known, seen_by_firm, today):
    """Save what one source returned. Returns how many roles are new."""
    key, new = board_key(board), 0
    for role in roles:
        if role["id"] in known:
            refresh_role(database, role, today)
            continue
        already_read = seen_by_firm.setdefault(role["firm"], [])
        twin = find_twin(role, already_read) if board["type"] in LISTS else None
        if twin:  # we have it from the firm itself: only borrow the closing date
            if role["deadline"]:
                database.execute(
                    "UPDATE jobs SET deadline=? WHERE id=? AND COALESCE(deadline,'')=''",
                    (role["deadline"], twin),
                )
            continue
        save_new_role(database, role, key, today)
        known.add(role["id"])
        already_read.append((role["id"], fingerprint(role)))
        new += 1
    close_missing(database, key, [role["id"] for role in roles])
    return new


def read_short_adverts(database):
    """Open the adverts whose text is still missing, so that Claude does not judge by the title alone."""
    marks = ",".join("?" * len(_too_short))
    roles = database.execute(
        f"SELECT id,url FROM jobs WHERE id IN ({marks}) AND open=1 AND {TO_APPLY} AND length(descr)<?"
        " ORDER BY COALESCE(score,50) DESC LIMIT ?",
        (*_too_short, SHORT_ADVERT, SHORT_ADVERTS_PER_RUN),
    ).fetchall()

    failures = Counter()  # site -> how often it did not answer

    def read(role):
        site = urlsplit(role["url"]).netloc
        if failures[site] >= 2:  # leave it alone until tomorrow
            return role["id"], ""
        try:
            return role["id"], advert_text(role["url"])
        except Exception:
            failures[site] += 1
            return role["id"], ""

    with ThreadPoolExecutor(6) as pool:
        adverts = list(pool.map(read, roles))  # read them all before saving, as in close_missing
    for role_key, advert in adverts:
        if len(advert) >= SHORT_ADVERT:
            save_advert(database, role_key, advert)
    database.commit()


def save_advert(database, role_key, advert, loc=""):
    """Now that we have the text, let Claude judge the role again. The old score stays until then."""
    database.execute(
        "UPDATE jobs SET descr=?, loc=COALESCE(NULLIF(?,''),loc), begins=NULL, tries=0, date_checked=NULL WHERE id=?",
        (advert[:MAX_ADVERT], loc, role_key),
    )


def recheck_closing_dates(database):
    """Firms sometimes extend a deadline: open the adverts that close about now again."""
    first, last = [(date.today() + timedelta(days)).isoformat() for days in DATE_WINDOW]
    roles = database.execute(
        f"SELECT id,url,deadline FROM jobs WHERE open=1 AND {TO_APPLY} AND deadline>=? AND deadline<=?"
        " AND (score>=45 OR ranked=0 OR state='saved') ORDER BY state DESC, score DESC LIMIT ?",
        (first, last, DATES_PER_RUN),
    ).fetchall()

    def read(role):
        try:
            return role, advert_text(role["url"])
        except Exception:
            return role, ""

    with ThreadPoolExecutor(6) as pool:
        adverts = list(pool.map(read, roles))
    extended = 0
    for role, advert in adverts:
        deadline = find_deadline(advert)
        if deadline > role["deadline"]:  # dates as text sort in the right order
            save_advert(database, role["id"], advert)
            database.execute("UPDATE jobs SET deadline=? WHERE id=?", (deadline, role["id"]))
            if database.execute("SELECT 1 FROM sqlite_master WHERE name='reminders'").fetchone():
                database.execute("DELETE FROM reminders WHERE id=?", (role["id"],))  # remind again
            extended += 1
    database.commit()
    return extended


def tidy_up(database):
    """Refresh categories and closing dates. Roles are never deleted here."""
    unread = database.execute("SELECT id,title,firm,cat FROM jobs WHERE cat IS NULL OR ranked=0").fetchall()
    for role in unread:
        category = guess_cat(role["title"], role["firm"])
        if category != role["cat"]:
            database.execute("UPDATE jobs SET cat=? WHERE id=?", (category, role["id"]))

    undated = database.execute(
        "SELECT id,descr FROM jobs WHERE open=1 AND COALESCE(deadline,'')=''"
    ).fetchall()
    for role in undated:
        deadline = find_deadline(role["descr"])
        if deadline:
            database.execute("UPDATE jobs SET deadline=? WHERE id=?", (deadline, role["id"]))
        else:
            rolling = int(is_rolling(role["descr"]))
            database.execute("UPDATE jobs SET rolling=? WHERE id=?", (rolling, role["id"]))


# ---------- the whole step ----------
def unread_boards(database):
    """The sources that were busy or out of reach at the last try, so worth another try soon."""
    rows = database.execute(
        "SELECT board FROM boards WHERE ok=0 AND (note LIKE '%busy%' OR note LIKE '%429%'"
        " OR note LIKE '%could not be reached%' OR note LIKE '%timed out%')"
    )
    return {row["board"] for row in rows}


def choose_boards(boards, only, database, today):
    if only == {"retry"}:
        waiting = unread_boards(database)
        return [b for b in boards if board_key(b) in waiting]
    if only == {"resume"}:
        rows = database.execute("SELECT board FROM boards WHERE ok=1 AND checked=?", (today,))
        done = {row["board"] for row in rows}
        return [b for b in boards if board_key(b) not in done]
    if only:
        return [b for b in boards if b["firm"].lower() in only or b["type"] in only]
    return boards


def main(only=None):
    started, today, database = time.time(), date.today().isoformat(), db()
    with open(os.path.join(HERE, "boards.json")) as file:
        boards = choose_boards(json.load(file), only, database, today)

    known, seen_by_firm = set(), {}
    for role in database.execute("SELECT id,firm,title,url FROM jobs"):
        known.add(role["id"])
        seen_by_firm.setdefault(role["firm"], []).append((role["id"], fingerprint(role)))
    short = (
        "SELECT id FROM jobs WHERE open=1 AND (length(descr)<? OR descr LIKE '(details could not be read%')"
    )
    _too_short.update(row["id"] for row in database.execute(short, (SHORT_ADVERT,)))

    new = unreadable = 0
    for board, roles, listed, error in read_all(boards, known, seen_by_firm):
        save_board(database, board, len(roles), listed, error, today)
        if error:
            unreadable += 1
            print("  !", board["firm"], board["type"], error, file=sys.stderr)
        else:
            new += save_roles(database, board, roles, known, seen_by_firm, today)
        database.commit()

    read_short_adverts(database)
    print("closing dates extended:", recheck_closing_dates(database))
    tidy_up(database)
    if not only or only == {"resume"}:
        add_report_roles(database, today)
    merge_twins(database)
    if only != {"retry"}:  # a second try does not count as the check of the day
        now = time.strftime("%Y-%m-%d %H:%M")
        database.execute("INSERT OR REPLACE INTO meta VALUES('collected',?)", (now,))
    database.commit()
    seconds = round(time.time() - started)
    print(f"boards {len(boards)}, not readable {unreadable}, new roles {new}, {seconds}s")


if __name__ == "__main__":
    main({word.lower() for word in sys.argv[1:]} or None)
