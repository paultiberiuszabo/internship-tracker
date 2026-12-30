#!/usr/bin/env python3
"""The `myjobs` command.

In this file, in order:
  1. helpers: the lock, "is a check due?" and "is there internet?"
  2. one function for each command
  3. main(), which picks the command you typed
"""

import fcntl
import os
import socket
import subprocess
import sys
import time
from datetime import date, datetime, timedelta

import collect
import firm_search
import notify
import rank
from store import CLASHES, TO_APPLY

PAGE = os.environ.get("JOBS_PAGE", f"http://{socket.gethostname()}:8080")  # follows the Pi's name
CHECK_HOUR = 6  # a new check is due from this hour each day
MAX_RETRIES = 6  # extra tries a day for job sites that were too busy
ONLINE_TRIES = 30
ONLINE_WAIT = 10  # seconds between tries
BEST_COUNT = 20  # roles shown by plain "myjobs"

HELP = """myjobs            show your best undecided roles
myjobs all        show every undecided role
myjobs run        check all firms now, rank and notify
myjobs rank       let Claude rank what is waiting (add a number to limit it, or: all, to include long shots)
myjobs search     search the web now for 20 firms I cannot read (or add a number)
myjobs dates      look up missing closing dates of good roles now (or add a number)
myjobs telegram   connect Telegram
myjobs message    preview today's message without sending it
myjobs status     is everything working?"""


# ---------- helpers ----------
def problem(step):
    """Run a ranking step and print its result. Returns the reason if it had to stop, else None."""
    try:
        print(step())
        return None
    except rank.Stop as reason:
        print(reason)
        return str(reason)
    except Exception as error:  # one broken step must not stop the others or your message
        print("step failed:", error)
        return f"One step of the check failed: {error}"


def lock():
    """Make sure only one check or ranking runs at a time. The lock lasts while the file stays open."""
    file = open(os.path.join(collect.DATA, "lock"), "w")
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit("Already running, try again in a few minutes.")
    return file


def due(database, now=None):
    """True if no check has finished since the last 6:00. One check covers any number of missed days."""
    now = now or datetime.now()
    latest_six = now.replace(hour=CHECK_HOUR, minute=0, second=0, microsecond=0)
    if now < latest_six:
        latest_six -= timedelta(1)  # it is still night: use yesterday's 6:00
    last = database.execute("SELECT v FROM meta WHERE k='collected'").fetchone()
    return not last or last[0] < latest_six.strftime("%Y-%m-%d %H:%M")


def clock_is_set():
    """Has the Pi fetched the right time from the internet?"""
    answer = subprocess.run(
        ["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    return answer.stdout.strip() == "yes"


def on_mobile_data():
    """Is the Pi on a network marked as mobile data, such as your phone's hotspot?"""
    try:
        answer = subprocess.run(
            ["nmcli", "-g", "GENERAL.METERED", "device", "show", "wlan0"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        return answer.stdout.startswith("yes")
    except Exception:
        return False


def online(tries=ONLINE_TRIES):
    """After power-on the Pi has no internet and a wrong clock for a moment, so wait for both (up to 5 minutes)."""
    for attempt in range(tries):
        try:
            if clock_is_set():
                socket.create_connection(("api.telegram.org", 443), 5).close()
                return True
        except Exception:
            pass
        if attempt < tries - 1:
            time.sleep(ONLINE_WAIT)
    return False


# ---------- commands ----------
UNDECIDED = f"SELECT * FROM jobs WHERE open=1 AND ranked=1 AND {TO_APPLY} AND NOT {CLASHES} "
NOT_CLOSED = "AND (COALESCE(deadline,'')='' OR deadline>=?) "


def print_role(role):
    place = role["city"] or role["loc"]
    closes = " · closes " + role["deadline"] if role["deadline"] else ""
    visa = " · visa: " + role["visa"] if role["visa"] not in ("n/a", None) else ""
    print(
        f"\n{role['score']:>3}  {role['firm']}: {role['title']}\n     {place}{closes}{visa}\n     {role['why']}\n     {role['url']}"
    )


def show(limit):
    """With no limit: all decent roles, soonest closing first. Otherwise: the best ones."""
    database = collect.db()
    today = date.today().isoformat()
    if limit is None:
        order = "ORDER BY CASE WHEN COALESCE(deadline,'')='' THEN '9' ELSE deadline END, score DESC"
        query = UNDECIDED + "AND score>=45 " + NOT_CLOSED + order  # "9" sorts after every date
    else:
        query = UNDECIDED + "AND score>=65 " + NOT_CLOSED + f"ORDER BY score DESC LIMIT {BEST_COUNT}"
    roles = database.execute(query, (today,)).fetchall()
    for role in roles:
        print_role(role)
    print(f"\n{len(roles)} roles. Full page: {PAGE}")


def may_retry(database):
    """True if some job sites were too busy, for at most a few extra tries a day."""
    if not collect.unread_boards(database):
        return False
    today = date.today().isoformat()
    row = database.execute("SELECT v FROM meta WHERE k='retries'").fetchone()
    day, count = row[0].split() if row else ("", "0")
    count = int(count) if day == today else 0
    if count >= MAX_RETRIES:
        return False
    database.execute("INSERT OR REPLACE INTO meta VALUES('retries',?)", (f"{today} {count + 1}",))
    database.commit()
    return True


def search_dates_if_due():
    """Closing dates are looked up once after each Monday and Thursday search."""
    database, day = collect.db(), firm_search.last_search_day()
    if database.execute("SELECT 1 FROM meta WHERE k='dates_searched' AND v=?", (day,)).fetchone():
        return "closing dates already looked up"
    result = firm_search.search_dates()
    database.execute("INSERT OR REPLACE INTO meta VALUES('dates_searched',?)", (day,))
    database.commit()
    return result


def run_check(command):
    """The commands run, daily and catchup: collect, rank, notify."""
    # "with" keeps the lock file open until the end: closing it would let a second run start
    with lock():
        database = collect.db()
        if command != "run" and not online():
            print("No internet yet, trying again later")
            return
        if command != "run" and on_mobile_data():
            print("On your phone's hotspot: waiting for normal Wi-Fi, to save your mobile data")
            return
        if command == "run" or due(database):
            collect.main()
        elif may_retry(database):
            collect.main({"retry"})  # the job sites that were too busy earlier today
        # first the search, so that its roles are scored too
        search = [problem(firm_search.main), problem(rank.main)]
        reasons = search + [problem(search_dates_if_due)]
        # reaching the plan limit is normal, so it is not worth a warning on your phone
        reasons = [reason for reason in reasons if reason and "limit reached" not in reason]
        notify.main(PAGE, problem=reasons[0] if reasons else None)


def run_rank(options):
    """The rank command. "options" are the words typed after it."""

    def step():
        limit = int(options[0]) if options and options[0].isdigit() else None
        return rank.main(limit, everything="all" in options)

    with lock():  # held open for as long as ranking runs
        problem(step)


def run_search(options):
    """The search command: search some firms now, then score what was found."""
    limit = int(options[0]) if options and options[0].isdigit() else firm_search.FIRMS_PER_RUN
    with lock():
        if not problem(lambda: firm_search.main(limit)):
            problem(rank.main)


def run_dates(options):
    """The dates command: look up missing closing dates now."""
    limit = int(options[0]) if options and options[0].isdigit() else firm_search.DATES_PER_RUN
    with lock():
        problem(lambda: firm_search.search_dates(limit))


def status():
    database = collect.db()
    notes = dict(database.execute("SELECT k,v FROM meta").fetchall())
    sources, readable = database.execute("SELECT count(*),sum(ok) FROM boards").fetchone()
    open_roles, ranked = database.execute("SELECT count(*),sum(ranked) FROM jobs WHERE open=1").fetchone()
    telegram = "connected" if os.path.exists(notify.CONF) else "not connected (run: myjobs telegram)"
    print(
        f"Last check: {notes.get('collected', 'never')}\nSources readable: {readable or 0} of {sources}\nOpen roles: {open_roles}, ranked by Claude: {ranked or 0}\nTelegram: {telegram}"
    )
    searched, last = database.execute(
        "SELECT count(*),max(day) FROM firm_checks WHERE firm NOT LIKE '*%'"
    ).fetchone()
    print(f"Firm search: {searched} firms searched so far, last on {last or 'never'}")
    try:
        rank.check_plan()
        print("Claude: signed in with your plan, no API key")
    except rank.Stop as reason:
        print("Claude:", reason)
    subprocess.run(["systemctl", "--user", "list-timers", "jobs*", "--no-pager"])  # when it runs next


def main(args):
    os.makedirs(collect.DATA, mode=0o700, exist_ok=True)
    command = args[0] if args else ""
    if command == "":
        show(BEST_COUNT)
    elif command == "all":
        show(None)
    elif command in ("run", "daily", "catchup"):
        run_check(command)
    elif command == "rank":
        run_rank(args[1:])
    elif command == "search":
        run_search(args[1:])
    elif command == "dates":
        run_dates(args[1:])
    elif command == "telegram":
        notify.setup()
    elif command == "message":
        notify.main(PAGE, dry=True)
    elif command == "status":
        status()
    else:
        print(HELP)


if __name__ == "__main__":
    main(sys.argv[1:])
