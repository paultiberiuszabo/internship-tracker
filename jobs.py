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
import notify
import rank

PAGE = os.environ.get("JOBS_PAGE", "http://raspberrypi:8080")
CHECK_HOUR = 6  # a new check is due from this hour each day
ONLINE_TRIES = 30
ONLINE_WAIT = 10  # seconds between tries
BEST_COUNT = 20  # roles shown by plain "myjobs"

HELP = """myjobs            show your best undecided roles
myjobs all        show every undecided role
myjobs run        check all firms now, rank and notify
myjobs rank       let Claude rank what is waiting (add a number to limit it, or: all, to include long shots)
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
UNDECIDED = "SELECT * FROM jobs WHERE open=1 AND ranked=1 AND state='' "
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


def run_check(command):
    """The commands run, daily and catchup: collect, rank, notify."""
    # "with" keeps the lock file open until the end: closing it would let a second run start
    with lock():
        database = collect.db()
        if command != "run" and not online():
            print("No internet yet, trying again later")
            return
        if command == "run" or due(database):
            collect.main()
        elif command == "daily":
            print("Today's check is already done")
        reason = problem(rank.main)
        # reaching the plan limit is normal, so it is not worth a warning on your phone
        if reason and "limit reached" in reason:
            reason = None
        notify.main(PAGE, problem=reason)


def run_rank(options):
    """The rank command. "options" are the words typed after it."""

    def step():
        limit = int(options[0]) if options and options[0].isdigit() else None
        return rank.main(limit, everything="all" in options)

    with lock():  # held open for as long as ranking runs
        problem(step)


def status():
    database = collect.db()
    notes = dict(database.execute("SELECT k,v FROM meta").fetchall())
    sources, readable = database.execute("SELECT count(*),sum(ok) FROM boards").fetchone()
    open_roles, ranked = database.execute("SELECT count(*),sum(ranked) FROM jobs WHERE open=1").fetchone()
    telegram = "connected" if os.path.exists(notify.CONF) else "not connected (run: myjobs telegram)"
    print(
        f"Last check: {notes.get('collected', 'never')}\nSources readable: {readable or 0} of {sources}\nOpen roles: {open_roles}, ranked by Claude: {ranked or 0}\nTelegram: {telegram}"
    )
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
