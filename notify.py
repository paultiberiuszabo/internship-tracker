#!/usr/bin/env python3
"""Short Telegram message: new matches, deadlines in 7 and 2 days, weekly nudge. Silent when there is nothing to say.

In this file, in order:
  1. call(), one request to Telegram
  2. setup(), which connects your own bot (run once: myjobs telegram)
  3. build(), which writes the daily message
  4. main(), which sends it and remembers what was sent
"""

import getpass
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.request
from datetime import date, timedelta
from html import escape as E

import collect
from store import CLASHES

CONF = os.path.join(collect.DATA, "telegram.json")  # holds the bot code: only you may read it
GOOD = 65  # scores from here are worth a message
GREAT = 75  # scores from here are worth a reminder
MONDAY = 0

PAIRING_SECONDS = 300  # time to send the number to the bot
TOKEN_TRIES = 6
SOON_DAYS = 7  # first reminder before a closing date
LAST_DAYS = 2  # second reminder
MAX_SOON = 8  # lines in each part of the message
MAX_FRESH = 6
MAX_NUDGE = 5
MAX_LENGTH = 3900  # characters; Telegram's own limit is a little higher


def call(token, method, **params):
    """Send one request to Telegram and return its result."""
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/{method}",
        data=json.dumps(params).encode(),
        headers={"Content-Type": "application/json"},
    )
    # "from None" keeps the original error, which contains the bot code, out of the output
    try:
        with urllib.request.urlopen(request, timeout=40) as response:
            return json.load(response)["result"]
    except urllib.error.HTTPError as error:
        answer = error.read().decode()[:150]
        raise RuntimeError(f"Telegram answered {error.code}: " + answer) from None
    except urllib.error.URLError:
        raise RuntimeError("Telegram could not be reached") from None


# ---------- connecting the bot ----------
def paste_token():
    """Ask for the bot code without showing it on screen."""
    pasted = getpass.getpass("Paste the bot code from @BotFather (it stays hidden), then press Enter: ")
    pasted = re.sub(r"\s", "", pasted)
    # copied over two lines: the rest arrives as the next line
    if re.fullmatch(r"\d{6,}:[A-Za-z0-9_-]{1,34}", pasted):
        rest = getpass.getpass(
            "Got the first part. If the rest was not pasted too, paste it now, then press Enter: "
        )
        pasted += re.sub(r"\s", "", rest)
    return pasted


def ask_for_bot():
    """Ask until Telegram accepts a bot code. Returns (code, bot details); stops after a few tries."""
    for _ in range(TOKEN_TRIES):
        pasted = paste_token()
        match = re.fullmatch(r"\d{6,}:[A-Za-z0-9_-]{35}", pasted)
        if not match or not pasted.isascii():
            print(
                "That does not look like a bot code. It should be numbers, a colon, then about 35 letters and digits. Copy it again from BotFather.\n"
            )
            continue
        token = match[0]
        try:
            return token, call(token, "getMe")
        except RuntimeError as error:
            if " 401" in str(error) or " 404" in str(error):
                print("Telegram did not accept that code. Copy the newest one from BotFather.\n")
            else:
                print(f"{error}. Try again.\n")
    print("Stopping here. Run the command again when you are ready.")
    sys.exit(1)


def save_settings(token, chat):
    """Write the settings file so that only the owner can read it (0o600)."""
    descriptor = os.open(CONF, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as file:
        json.dump(dict(token=token, chat=chat), file)


def wait_for_code(token, code):
    """Wait for a private message with our number. Returns its chat id, or None if time runs out."""
    offset, end = 0, time.time() + PAIRING_SECONDS
    while time.time() < end:
        for update in call(token, "getUpdates", offset=offset, timeout=20):
            offset = update["update_id"] + 1  # do not receive this one again
            message = update.get("message") or {}
            if (message.get("text") or "").strip() == code and message["chat"]["type"] == "private":
                return message["chat"]["id"]
    return None


def setup():
    """Connect your bot: check its code, then prove the chat is yours with a random number."""
    token, bot = ask_for_bot()
    code = f"{secrets.randbelow(10**6):06d}"
    print(
        f"\nFound your bot. On your phone open  https://t.me/{bot['username']}\nPress Start, then send it this number:  {code}\nWaiting (up to 5 minutes)..."
    )
    chat = wait_for_code(token, code)
    if chat is None:
        print("No message arrived. Run the command again when you are ready.")
        sys.exit(1)
    save_settings(token, chat)
    send("✅ Connected. Your internship alerts will arrive here.")
    print("Connected. Check Telegram for a test message.")


def send(msg):
    """Send a message to your own chat."""
    with open(CONF) as file:
        settings = json.load(file)
    call(
        settings["token"],
        "sendMessage",
        chat_id=settings["chat"],
        text=msg[:4000],
        parse_mode="HTML",
        link_preview_options={"is_disabled": True},
    )


# ---------- writing the message ----------
def nice(day):
    """ "2027-01-05" -> "5 Jan"."""
    parsed = date.fromisoformat(day)
    return f"{parsed.day} {parsed:%b}"


def line(role, closing_soon=False):
    """One role in the message. "Closing soon" lines start with the date and skip the reason."""
    start = "<b>" + nice(role["deadline"]) + "</b> " if closing_soon else ""
    link = f"<a href=\"{E(role['url'], True)}\">{E(role['firm'])}, {E(role['title'][:80])}</a>"
    place = E((role["city"] or role["loc"] or "?")[:40])
    result = f"• {start}{link}, {place}"
    if not closing_soon and role["deadline"]:
        result += f" · closes {nice(role['deadline'])}"
    if role["visa"] == "unclear":
        result += " · ⚠️ check visa"
    elif role["visa"] == "sponsors":
        result += " · sponsors visa"
    if role["unconfirmed"]:
        result += " · to confirm"
    fit = collect.role_timing(role)
    if role["kind"] != "event" and fit == "clash":
        result += " · clashes with uni"
    elif fit == "term":
        result += " · Milan or remote, from February"
    if not closing_soon:
        result += f"\n<i>{E(role['why'] or '')}</i>"
    return result


# Roles that can still be suggested; the "?" is filled with today's date
CANDIDATES = f"SELECT * FROM jobs WHERE open=1 AND ranked=1 AND state='' AND NOT {CLASHES} AND kind!='not an internship' AND (COALESCE(deadline,'')='' OR deadline>=?) "


def closing_soon_roles(database, today):
    """Good roles close to their deadline that were not yet reminded. Returns (roles, reminders to save)."""
    day = today.isoformat()
    last_day = (today + timedelta(SOON_DAYS)).isoformat()
    closing = database.execute(
        CANDIDATES + "AND score>=? AND deadline!='' AND deadline<=?", (day, GOOD, last_day)
    ).fetchall()
    # what you saved yourself is always worth a reminder, whatever its score
    closing += database.execute(
        "SELECT * FROM jobs WHERE state='saved' AND open=1 AND deadline>=? AND deadline<=?", (day, last_day)
    ).fetchall()
    closing.sort(key=lambda role: role["deadline"])
    roles, marks = [], []
    for role in closing:
        days_left = (date.fromisoformat(role["deadline"]) - today).days
        kind = "2d" if days_left <= LAST_DAYS else "7d"
        reminded = database.execute("SELECT 1 FROM reminders WHERE id=? AND kind=?", (role["id"], kind))
        if not reminded.fetchone():
            roles.append(role)
            marks.append((role["id"], kind, day))
    return roles, marks


def message_part(title, roles, limit, more_note="", closing_soon=False):
    """A heading followed by up to "limit" roles, and how many more there are."""
    lines = ["", title] + [line(role, closing_soon) for role in roles[:limit]]
    if len(roles) > limit:
        lines.append(f"…and {len(roles)-limit} more{more_note}")
    return lines


def build(database, today, page):
    """Returns (message or None, reminders to save, ids of the new roles)."""
    database.execute(
        "CREATE TABLE IF NOT EXISTS reminders(id TEXT, kind TEXT, day TEXT, PRIMARY KEY(id,kind))"
    )
    day = today.isoformat()
    first = not database.execute("SELECT 1 FROM jobs WHERE sent IS NOT NULL").fetchone()
    new = database.execute(
        CANDIDATES + "AND sent IS NULL AND score>=? ORDER BY score DESC", (day, GOOD)
    ).fetchall()
    soon, marks = closing_soon_roles(database, today)
    nudge = []
    nudged = database.execute("SELECT 1 FROM meta WHERE k='nudged' AND v=?", (day,)).fetchone()
    if today.weekday() == MONDAY and not first and not nudged:  # once, not after every check that day
        nudge = database.execute(
            CANDIDATES
            + f"AND sent IS NOT NULL AND sent<? AND score>=? AND COALESCE(deadline,'')='' ORDER BY score DESC LIMIT {MAX_NUDGE}",
            (day, day, GREAT),
        ).fetchall()
    if not (new or soon or nudge):
        return None, [], []

    soon_ids = {role["id"] for role in soon}
    fresh = [role for role in new if role["id"] not in soon_ids]  # do not list a role twice
    scan = "First scan: " if first else ""
    out = [f"<b>{scan}{len(new)} new · {len(soon)} closing soon</b> · {today:%a} {nice(day)}"]
    if soon:
        out += message_part("⏰ <b>Closing soon</b>", soon, MAX_SOON, closing_soon=True)
    if fresh:
        out += message_part("🆕 <b>Best new matches</b>", fresh, MAX_FRESH, more_note=" on your page")
    if nudge:
        out += ["", "👀 <b>Still undecided, no closing date</b>"] + [line(role) for role in nudge]
    out += ["", f'📋 <a href="{page}">Full list</a> (Tailscale on)']
    while len("\n".join(out)) > MAX_LENGTH:
        out.pop(-3)  # remove the last role, keeping the blank line and the link at the end
    return "\n".join(out), marks, [role["id"] for role in new]


# ---------- sending ----------
def report_problem(database, today, problem):
    """Tell the user about a problem, but only once a day for the same one."""
    key = today.isoformat() + problem[:40]
    last = database.execute("SELECT v FROM meta WHERE k='problem'").fetchone()
    if not last or last[0] != key:
        send("⚠️ " + E(problem[:400]))
        database.execute("INSERT OR REPLACE INTO meta VALUES('problem',?)", (key,))
        database.commit()


def main(page, dry=False, problem=None):
    """Send today's message. With dry=True only print it."""
    database = collect.db()
    today = date.today()
    msg, marks, ids = build(database, today, page)
    if dry:
        print(msg or "(nothing to send)")
        return
    if not os.path.exists(CONF):
        print("Telegram is not set up; run: myjobs telegram")
        return
    if problem:
        report_problem(database, today, problem)
    if not msg:
        print("nothing to send")
        return
    send(msg)
    # only after sending succeeded, so that a failed message is tried again
    day = today.isoformat()
    database.executemany("UPDATE jobs SET sent=? WHERE id=?", [(day, role_id) for role_id in ids])
    database.executemany("INSERT OR REPLACE INTO reminders VALUES(?,?,?)", marks)
    if today.weekday() == MONDAY:
        database.execute("INSERT OR REPLACE INTO meta VALUES('nudged',?)", (day,))
    database.commit()
    print("sent")
