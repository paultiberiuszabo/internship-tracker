"""How well each firm is followed: read directly, watched, on another list, or not readable by the Pi."""

import json
import os

from store import HERE


def read_json(name):
    with open(os.path.join(HERE, name)) as file:
        return json.load(file)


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
            "SELECT DISTINCT firm FROM jobs WHERE board LIKE 'veleta:%' OR board LIKE 'quantlist:%'"
        )
    }
    small_firms = {firm: city for city, names in read_json("contact.json").items() for firm in names}

    groups = dict(direct=[], watched=[], lists=[], manual=[], small=[])  # entries: (firm, roles, note)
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
            groups["lists"].append((firm, 0, note))
        elif working:
            groups["watched"].append((firm, 0, ""))
        else:
            groups["manual"].append((firm, 0, note or "no readable job page found"))
    return groups, sites
