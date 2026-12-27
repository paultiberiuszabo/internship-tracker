"""The database: one SQLite file with the roles (jobs), the sources (boards) and a few notes (meta)."""

import hashlib
import os
import re
import sqlite3

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("JOBS_DATA", os.path.join(HERE, "data"))
REPORT_NOTE = "Notes from an earlier check"
LIST_TYPES = ("trackr", "veleta", "quantlist")  # sources that are other people's lists

TABLES = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS jobs(
    id TEXT PRIMARY KEY, firm TEXT, title TEXT, loc TEXT, url TEXT, board TEXT, descr TEXT, posted TEXT,
    first_seen TEXT, last_seen TEXT, missed INTEGER DEFAULT 0, open INTEGER DEFAULT 1,
    ranked INTEGER DEFAULT 0, tries INTEGER DEFAULT 0, score INTEGER, why TEXT, watch TEXT, deadline TEXT,
    kind TEXT, starts TEXT, city TEXT, visa TEXT, state TEXT DEFAULT '', sent TEXT, cat TEXT, broad INTEGER);
CREATE TABLE IF NOT EXISTS boards(
    board TEXT PRIMARY KEY, firm TEXT, ok INTEGER, found INTEGER, total INTEGER, note TEXT, checked TEXT);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""


def db():
    """Open the database, creating it or adding newer columns if needed."""
    os.makedirs(DATA, mode=0o700, exist_ok=True)
    database = sqlite3.connect(os.path.join(DATA, "jobs.db"), timeout=30)
    database.row_factory = sqlite3.Row  # so that row["title"] works
    database.executescript(TABLES)
    columns = {row["name"] for row in database.execute("PRAGMA table_info(jobs)")}
    for name, kind in (("cat", "TEXT"), ("broad", "INTEGER")):  # added after the first version
        if name not in columns:
            database.execute(f"ALTER TABLE jobs ADD COLUMN {name} {kind}")
    return database


def plain_url(url):
    """The address without its ?query and #fragment, unless the query holds the job number."""
    return url if "gh_jid" in url else re.sub(r"[?#].*$", "", url)


def role_id(firm, url):
    """The same firm and address always give the same short id."""
    return hashlib.sha256(f"{firm}|{plain_url(url)}".encode()).hexdigest()[:16]


def merge_twins(database):
    """Show an advert found twice (same address and title) only once. Returns how many were hidden."""

    def least_useful_last(role):
        has_note = (role["descr"] or "").startswith(REPORT_NOTE)
        from_list = role["board"].split(":")[0] in LIST_TYPES
        return (not role["state"], not has_note, not role["ranked"], from_list)

    groups, hidden = {}, 0
    for role in database.execute(
        "SELECT id,url,title,board,state,ranked,sent,descr FROM jobs WHERE open=1"
    ).fetchall():
        title = re.sub(r"\W+", " ", role["title"].lower()).strip()
        groups.setdefault((plain_url(role["url"].lower()).rstrip("/"), title), []).append(role)

    for copies in groups.values():
        if len(copies) < 2:
            continue
        best, *others = sorted(copies, key=least_useful_last)
        sent = next((role["sent"] for role in copies if role["sent"]), None)
        if sent:
            database.execute("UPDATE jobs SET sent=COALESCE(sent,?) WHERE id=?", (sent, best["id"]))
        for role in others:
            if not role["state"]:  # never hide something the user decided on
                database.execute("UPDATE jobs SET open=0 WHERE id=?", (role["id"],))
                hidden += 1
    database.commit()
    return hidden
