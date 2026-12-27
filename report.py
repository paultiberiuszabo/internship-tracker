"""Optional: roles from an earlier hand-made report (seed.json), added once and rechecked daily."""

import json
import os
import re
import urllib.error
from urllib.parse import urlsplit

from readers import page_text
from rules import guess_cat
from store import HERE, REPORT_NOTE, role_id

REPORT_FILE = os.path.join(HERE, "seed.json")
REPORT_DAY = "26 Dec 2026"


def url_keys(url):
    """The job numbers in an address, or its last part when there are none."""
    return set(re.findall(r"\d{5,}|[0-9a-f]{14,}", url)) or {
        urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1]
    }


def read_page(url):
    """Returns (page text, True if the page no longer exists)."""
    try:
        return page_text(url), False
    except urllib.error.HTTPError as error:
        return "", error.code in (404, 410)
    except Exception:
        return "", False


def add_note_to_twin(database, twin, role, note, today):
    database.execute(
        f"""UPDATE jobs SET sent=COALESCE(sent,?), descr=? || descr,
                   deadline=CASE WHEN COALESCE(deadline,'')='' THEN ? ELSE deadline END
            WHERE id=? AND descr NOT LIKE '{REPORT_NOTE}%'""",
        (today, note + "\n\n", role["deadline"], twin),
    )


def recheck(database, own_id, url, today):
    """Close a report role once its page was missing twice."""
    _, gone = read_page(url)
    database.execute(
        """UPDATE jobs SET last_seen=?, missed=CASE WHEN ? THEN missed+1 ELSE 0 END,
                  open=CASE WHEN ? AND missed>=1 THEN 0 ELSE 1 END WHERE id=?""",
        (today, gone, gone, own_id),
    )
    database.commit()


def add_role(database, own_id, role, note, today):
    body, gone = read_page(role["url"])
    if gone:
        advert = 'The page now answers "not found", so the role may be closed.'
    elif len(body) > 300:
        advert = "Employer page today:\n" + body
    else:
        advert = "(The employer page could not be read automatically today.)"
    database.execute(
        """INSERT INTO jobs(id,firm,title,loc,url,board,descr,first_seen,last_seen,missed,deadline,sent,cat)
           VALUES(?,?,?,?,?,'seed',?,?,?,?,?,?,?)""",
        (
            *(own_id, role["firm"], role["title"], role["loc"], role["url"]),
            *(f"{note}\n{advert}"[:9000], today, today, int(gone), role["deadline"], today),
            guess_cat(role["title"], role["firm"]),
        ),
    )
    database.commit()


def add_report_roles(database, today):
    """Report roles count as already seen, so they are never announced as new."""
    if not os.path.exists(REPORT_FILE):
        return
    with open(REPORT_FILE) as file:
        report = json.load(file)
    first_time = not database.execute("SELECT 1 FROM meta WHERE k='seeded'").fetchone()
    collected = {}  # (firm, job number) -> id of the role read from the firm itself
    for row in database.execute("SELECT id,firm,url FROM jobs WHERE board!='seed'"):
        for key in url_keys(row["url"]):
            collected.setdefault((row["firm"], key), row["id"])

    for role in report:
        note = f"{REPORT_NOTE} on {REPORT_DAY}: {role['note']}"
        own_id = role_id(role["firm"], role["url"] + "#" + role["title"])
        twins = (collected.get((role["firm"], key)) for key in url_keys(role["url"]))
        twin = next((found for found in twins if found), None)
        if twin:
            if own_id != twin:  # equal ids mean it is the same row, which must stay
                database.execute("DELETE FROM jobs WHERE id=? AND board='seed' AND state=''", (own_id,))
            if first_time:
                add_note_to_twin(database, twin, role, note, today)
            continue
        saved = database.execute("SELECT open FROM jobs WHERE id=?", (own_id,)).fetchone()
        if first_time and not saved:
            add_role(database, own_id, role, note, today)
        elif not first_time and saved and saved["open"]:
            recheck(database, own_id, role["url"], today)
    database.execute("INSERT OR IGNORE INTO meta VALUES('seeded',?)", (today,))
    database.commit()
