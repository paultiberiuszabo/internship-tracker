#!/usr/bin/env python3
"""Step 1 of the daily check: collect internships from the firms' public job pages.

No AI and no logins. What happens, in order (see main() at the bottom):
  1. read every source in boards.json, several at a time
  2. save new roles, refresh known ones, close the ones that disappeared
  3. tidy up: categories, closing dates, unwanted and repeated roles

Run by hand:  python3 collect.py               every source
              python3 collect.py resume        only sources not read yet today
              python3 collect.py "citi" "ubs"  only these firms
"""
import json
import os
import sys
import time
import urllib.error
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date

from readers import LISTS, READERS
from report import add_report_roles
from rules import *  # noqa: F403  other files use these as collect.<name>
from rules import fingerprint, find_deadline, good_date, guess_cat, is_same_role, wanted
from store import DATA, HERE, db, merge_twins, role_id  # noqa: F401
from web_client import Blocked, Busy

LIST_TIME_LIMIT = 240  # seconds spent opening adverts found on other people's lists
MAX_ADVERT = 9000  # characters of advert text to keep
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
            if not wanted(role):
                continue
            role["firm"] = role["firm"] or firm
            role["id"] = role_id(role["firm"], role["url"])

            if is_list and role["more"]:
                already_read = (seen_by_firm or {}).get(role["firm"], [])
                if time.time() > give_up_at or find_twin(role, already_read):
                    role["desc"] = f"(Listed on {kind}; employer page not read yet.)"
                    role["more"] = None

            if role["id"] not in known and role["more"]:
                add_details(role)
                if not wanted(role):  # the details can reveal another city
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


def read_all(boards, known, seen_by_firm):
    """Read all sources and yield each result as soon as it is ready."""
    firm_boards = [b for b in boards if b["type"] not in LISTS]
    list_boards = [b for b in boards if b["type"] in LISTS]
    busy = []
    # Workday firms share the same servers, so they get their own slow lane
    with ThreadPoolExecutor(10) as normal_lane, ThreadPoolExecutor(2) as workday_lane:
        jobs = [
            (workday_lane if b["type"] == "workday" else normal_lane).submit(read_board, b, known)
            for b in firm_boards
        ]
        for job in as_completed(jobs):
            result = job.result()
            if result[3] and "site is busy" in result[3]:
                busy.append(result[0])
            else:
                yield result
        for board in [b for b in firm_boards if b in busy]:
            time.sleep(5)
            yield read_board(board, known)  # one calm second try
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


def close_missing(database, key, ids_seen):
    marks = ",".join("?" * len(ids_seen))
    database.execute(
        f"UPDATE jobs SET missed=missed+1 WHERE board=? AND open=1 AND id NOT IN ({marks})", (key, *ids_seen)
    )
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


def tidy_up(database):
    """Refresh categories and closing dates, and drop roles the current rules would not collect."""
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

    undecided = database.execute("SELECT id,title,loc FROM jobs WHERE board!='seed' AND state=''").fetchall()
    for role in undecided:
        if not wanted({"title": role["title"], "loc": role["loc"] or ""}):
            database.execute("DELETE FROM jobs WHERE id=?", (role["id"],))


# ---------- the whole step ----------
def choose_boards(boards, only, database, today):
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

    new = unreadable = 0
    for board, roles, listed, error in read_all(boards, known, seen_by_firm):
        save_board(database, board, len(roles), listed, error, today)
        if error:
            unreadable += 1
            print("  !", board["firm"], board["type"], error, file=sys.stderr)
        else:
            new += save_roles(database, board, roles, known, seen_by_firm, today)
        database.commit()

    tidy_up(database)
    if not only or only == {"resume"}:
        add_report_roles(database, today)
    merge_twins(database)
    now = time.strftime("%Y-%m-%d %H:%M")
    database.execute("INSERT OR REPLACE INTO meta VALUES('collected',?)", (now,))
    database.commit()
    seconds = round(time.time() - started)
    print(f"boards {len(boards)}, not readable {unreadable}, new roles {new}, {seconds}s")


if __name__ == "__main__":
    main({word.lower() for word in sys.argv[1:]} or None)
