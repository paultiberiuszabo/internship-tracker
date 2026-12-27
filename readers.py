"""One reader per job system. Each takes a board address and returns a list of roles made with make_role().

In this file, in order:
  1. make_role() and page_text(), used by all readers
  2. one reader for each job system that firms use (greenhouse, lever, workday, ...)
  3. page(), for a firm's own careers page, and ejobs
  4. the readers of other people's lists (veleta, quantlist, trackr)
  5. READERS, the table that finds a reader by its name

A role's "more" is a function that opens the advert itself. It is only called for new roles.
"""

import html
import json
import os
import re
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from urllib.parse import quote, urljoin, urlsplit

from rules import EUROPE, NOT, TITLE, wanted
from store import HERE, LIST_TYPES
from web_client import Blocked, Busy, get, get_json, text

WORKDAY_SEARCHES = ("intern", "internship", "off-cycle", "summer analyst", "intern London", "intern Milan")
WORKDAY_PAGE_SIZE = 20
ORACLE_PAGE_SIZE = 50
GOLDMAN_PAGE_SIZE = 50
GOLDMAN_MAX_PAGES = 15
MAX_RESULTS = 200  # per search, so that one huge site cannot keep us busy forever
EJOBS_CITIES = ("bucuresti", "cluj-napoca", "iasi")
EMPLOYER_PAGE_MIN = 400  # a shorter page is most likely an error message or a cookie notice


# ---------- shared by all readers ----------
def make_role(title, loc, url, desc="", posted="", more=None, deadline="", firm=""):
    """One role, in the same shape whatever site it came from."""
    return dict(
        deadline=deadline or "",
        firm=firm,
        title=re.sub(r"\s+", " ", html.unescape(title or "")).strip(),
        loc=re.sub(r"\s+", " ", html.unescape(loc or "")).strip(" ,"),
        url=url,
        desc=desc,
        posted=posted or "",
        more=more,
    )


def _json_ld_objects(data):
    """The objects inside one block of machine-readable page data."""
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        return data.get("@graph", [data])
    return []


def page_text(url):
    """The text of one advert page."""
    source = get(url)
    # Best source: the hidden job description that many sites add for search engines
    blocks = re.findall(r"(?s)<script[^>]+application/ld\+json[^>]*>(.*?)</script>", source)
    for block in blocks:
        try:
            data = json.loads(block)
        except ValueError:
            continue
        for entry in _json_ld_objects(data):
            if isinstance(entry, dict) and entry.get("@type") == "JobPosting":
                closing = entry.get("validThrough")
                end = f"\nApplication deadline: {closing}" if closing else ""
                return text(entry.get("description")) + end
    # Otherwise the main part of the page, or the whole page
    main_part = re.search(r"(?is)<main\b.*?</main>", source)
    return text(main_part[0] if main_part else source)


def _page_reader(url):
    """A "more" function that reads the advert page later, only if needed."""
    return lambda: page_text(url)


# ---------- one reader per job system ----------
def greenhouse(board):
    data = get_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs")

    def details_of(job_id):
        def more():
            job = get_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}")
            return text(html.unescape(job.get("content", "")))

        return more

    roles = []
    for item in data["jobs"]:
        role = make_role(
            item["title"],
            (item.get("location") or {}).get("name"),
            item["absolute_url"],
            posted=(item.get("first_published") or "")[:10],
            more=details_of(item["id"]),
        )
        roles.append(role)
    return roles


def lever(board):
    host = "api.lever.co"
    if board.startswith("eu:"):
        host, board = "api.eu.lever.co", board[3:]
    roles = []
    for item in get_json(f"https://{host}/v0/postings/{board}?mode=json"):
        categories = item.get("categories") or {}
        places = categories.get("allLocations") or [categories.get("location") or ""]
        intro = item.get("descriptionPlain") or ""
        sections = [
            text(part.get("text", "") + " " + part.get("content", "")) for part in item.get("lists", [])
        ]
        advert = intro + "\n" + "\n".join(sections)
        roles.append(make_role(item["text"], ", ".join(places), item["hostedUrl"], advert))
    return roles


def ashby(board):
    data = get_json(f"https://api.ashbyhq.com/posting-api/job-board/{quote(board)}")
    roles = []
    for item in data["jobs"]:
        if not item.get("isListed", True):
            continue
        places = [item.get("location") or ""]
        places += [other.get("location", "") for other in item.get("secondaryLocations") or []]
        role = make_role(
            item["title"],
            ", ".join(places),
            item["jobUrl"],
            item.get("descriptionPlain") or text(item.get("descriptionHtml")),
            (item.get("publishedAt") or "")[:10],
        )
        roles.append(role)
    return roles


def workable(board):
    data = get_json(f"https://apply.workable.com/api/v1/widget/accounts/{board}?details=true")
    roles = []
    for item in data["jobs"]:
        place = ", ".join(filter(None, [item.get("city"), item.get("country")]))
        role = make_role(
            item["title"], place, item["url"], text(item.get("description")), item.get("published_on")
        )
        roles.append(role)
    return roles


def _days_ago_to_date(posted_on):
    """Workday writes "Posted Today" or "Posted 3 Days Ago". "30+ Days Ago" is left empty."""
    words = (posted_on or "").lower()
    if "today" in words:
        days = 0
    elif "yesterday" in words:
        days = 1
    else:
        numbers = re.findall(r"(\d+) days? ago", words)
        if not numbers:
            return ""
        days = int(numbers[0])
    return (date.today() - timedelta(days)).isoformat()


def _workday_details(api, path):
    """A "more" function for one Workday advert."""

    def more():
        info = get_json(api + path)["jobPostingInfo"]
        end = f"\nApplication deadline: {info['endDate']}" if info.get("endDate") else ""
        places = [info.get("location") or ""] + (info.get("additionalLocations") or [])
        return dict(
            posted=info.get("startDate") or "",
            deadline=(info.get("endDate") or "")[:10],
            desc=text(info.get("jobDescription")) + end,
            loc="; ".join(places),
        )

    return more


def workday(board):
    company, server, site = board.split("/")
    host = f"https://{company}.{server}.myworkdayjobs.com"
    api = f"{host}/wday/cxs/{company}/{site}"
    seen = {}  # path -> role, because different searches find the same adverts
    for search in WORKDAY_SEARCHES:
        offset = 0
        while offset < MAX_RESULTS:
            query = {"appliedFacets": {}, "limit": WORKDAY_PAGE_SIZE, "offset": offset, "searchText": search}
            data = get_json(f"{api}/jobs", query)
            postings = data.get("jobPostings") or []
            new_and_wanted = 0
            for posting in postings:
                path = posting.get("externalPath")
                if not path:
                    continue
                loc = posting.get("locationsText") or ""
                if re.match(r"\d+ Locations", loc):
                    loc = ""  # several places: check in the details
                if path not in seen and wanted({"title": posting.get("title") or "", "loc": loc}):
                    new_and_wanted += 1

                seen[path] = make_role(
                    posting.get("title"),
                    loc or path.split("/")[2].replace("-", " "),  # the address names the main place
                    f"{host}/{site}{path}",
                    posted=_days_ago_to_date(posting.get("postedOn")),
                    more=_workday_details(api, path),
                )
            offset += WORKDAY_PAGE_SIZE
            # stop once a page is the last one, or has nothing new for us
            if len(postings) < WORKDAY_PAGE_SIZE or new_and_wanted == 0:
                break
    return list(seen.values())


def _oracle_details(host, site, job_id):
    """A "more" function for one Oracle advert."""

    def more():
        url = f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails?onlyData=true&expand=all&finder=ById;Id=%22{job_id}%22,siteNumber={site}"
        details = get_json(url)["items"][0]
        fields = ("ExternalDescriptionStr", "ExternalResponsibilitiesStr", "ExternalQualificationsStr")
        return text(" \n".join(str(details.get(field) or "") for field in fields))

    return more


def oracle(board):
    host, site = board.split("/")
    roles, offset = [], 0
    while offset < MAX_RESULTS:
        url = f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true&expand=requisitionList.secondaryLocations&finder=findReqs;siteNumber={site},keyword=intern,limit={ORACLE_PAGE_SIZE},offset={offset}"
        data = get_json(url)["items"][0]
        found = data.get("requisitionList") or []
        for item in found:
            places = [item.get("PrimaryLocation") or ""]
            places += [other.get("Name", "") for other in item.get("secondaryLocations") or []]
            job_id = item["Id"]
            role = make_role(
                item["Title"],
                "; ".join(places),
                f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{job_id}",
                posted=item.get("PostedDate"),
                more=_oracle_details(host, site, job_id),
            )
            roles.append(role)
        offset += ORACLE_PAGE_SIZE
        if len(found) < ORACLE_PAGE_SIZE:
            break
    return roles


# The title link on a SuccessFactors page: the two halves cover both orders of href and class
SUCCESSFACTORS_LINK = (
    r'(?s)<a[^>]*href="([^"]+)"[^>]*class="[^"]*jobTitle-link[^"]*"[^>]*>(.*?)</a>'
    r'|<a[^>]*class="[^"]*jobTitle-link[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>'
)


def successfactors(board):
    base = "https://" + board.rstrip("/")
    found = {}  # link -> role
    for search in ("intern", "internship", "stage"):
        source = get(f"{base}/search/?q={search}&sortColumn=referencedate&sortDirection=desc")
        # sites use either a table or a list
        rows = re.findall(r'(?s)<tr class="data-row.*?</tr>', source)
        if not rows:
            rows = re.findall(r'(?s)<li class="job-tile.*?</li>', source)
        for row in rows:
            match = re.search(SUCCESSFACTORS_LINK, row)
            if not match:
                continue
            link, title = (match[1], match[2]) if match[1] else (match[3], match[4])
            place = re.search(r'(?s)class="jobLocation[^"]*"[^>]*>(.*?)</span>', row)
            link = urljoin(base + "/", html.unescape(link))
            found[link] = make_role(
                text(title), text(place[1]) if place else "", link, more=_page_reader(link)
            )
    return list(found.values())


def smartrecruiters(board):
    """Reads the public pages, because the data feed asks robots to stay out."""
    found = {}
    source = get(f"https://careers.smartrecruiters.com/{board}?search=intern")
    # cut the page into one block per place heading
    for block in re.split(r'(?=<h3[^>]*class="[^"]*opening-title)|(?=<section)', source):
        place = re.search(r"(?s)<h3[^>]*>(.*?)</h3>", block)
        links = re.findall(
            r'(?s)<a[^>]+href="(https://jobs\.smartrecruiters\.com/[^"]+)"[^>]*>(.*?)</a>', block
        )
        for link, inside in links:
            heading = re.search(r"(?s)<h4[^>]*>(.*?)</h4>", inside)
            found[link] = make_role(
                text(heading[1] if heading else inside),
                text(place[1]) if place else "",
                link,
                more=_page_reader(link),
            )
    return list(found.values())


def breezy(board):
    roles = []
    for item in get_json(f"https://{board}.breezy.hr/json"):
        location = item.get("location") or {}
        country = location.get("country") or {}
        place = ", ".join(filter(None, [location.get("name"), country.get("name")]))
        role = make_role(
            item["name"],
            place,
            item["url"],
            posted=(item.get("published_date") or "")[:10],
            more=_page_reader(item["url"]),
        )
        roles.append(role)
    return roles


def pinpoint(board):
    roles = []
    for item in get_json(f"https://{board}.pinpointhq.com/postings.json")["data"]:
        fields = ("description", "key_responsibilities", "skills_knowledge_expertise")
        advert = text(" ".join(str(item.get(field) or "") for field in fields))
        if item.get("deadline_at"):
            advert += f"\nApplication deadline: {item['deadline_at']}"
        place = (item.get("location") or {}).get("name")
        roles.append(make_role(item["title"], place, item["url"], advert))
    return roles


def recruitee(board):
    roles = []
    for item in get_json(f"https://{board}.recruitee.com/api/offers/")["offers"]:
        role = make_role(
            item["title"],
            item.get("location"),
            item["careers_url"],
            text((item.get("description") or "") + (item.get("requirements") or "")),
            (item.get("published_at") or "")[:10],
        )
        roles.append(role)
    return roles


def _xml(source):
    """Read XML, refusing definitions that could be used to attack the parser."""
    if re.search(r"<!(DOCTYPE|ENTITY)", source, re.I):
        raise ValueError("unexpected XML")
    return ET.fromstring(source)


def teamtailor(board):
    roles = []
    for item in _xml(get(f"https://{board}.teamtailor.com/jobs.rss")).iter("item"):
        places = []
        for element in item.iter():
            tag = element.tag.split("}")[-1]  # ignore the "{namespace}" in front of the name
            if tag in ("city", "country"):
                places.append(element.text or "")
        advert = text(item.findtext("description"))
        roles.append(make_role(item.findtext("title"), ", ".join(places), item.findtext("link"), advert))
    return roles


def personio(board):
    roles = []
    for posting in _xml(get(f"https://{board}.jobs.personio.de/xml?language=en")).iter("position"):
        advert = text(" ".join(element.text or "" for element in posting.iter("value")))
        role = make_role(
            posting.findtext("name"),
            posting.findtext("office"),
            f"https://{board}.jobs.personio.de/job/{posting.findtext('id')}",
            advert,
        )
        roles.append(role)
    return roles


def talnet(board):
    host, brand = board.split("/")
    source = get(f"https://{host}/vx/lang-en-GB/mobile-0/{brand}/candidate/jobboard/vacancy/1/adv/")
    found = {}
    for link, inside in re.findall(r'(?s)<a[^>]+href="(https://[^"]+/opp/[^"]+)"[^>]*>(.*?)</a>', source):
        if text(inside):
            key = re.sub(r"\?.*", "", link)  # the same advert with another ?query is one role
            found[key] = make_role(
                text(inside), "", html.unescape(link), more=_page_reader(html.unescape(link))
            )
    return list(found.values())


GOLDMAN_QUERY = """query GetRoles($searchQueryInput: RoleSearchQueryInput!) { roleSearch(searchQueryInput: $searchQueryInput) { totalCount items { roleId corporateTitle jobTitle jobFunction locations { primary state country city } externalSource { sourceId } } } }"""


def _goldman_request(page_number):
    """What to send to get one page of student roles."""
    return {
        "operationName": "GetRoles",
        "query": GOLDMAN_QUERY,
        "variables": {
            "searchQueryInput": {
                "page": {"pageSize": GOLDMAN_PAGE_SIZE, "pageNumber": page_number},
                "sort": {"sortStrategy": "RELEVANCE", "sortOrder": "DESC"},
                "filters": [],
                "experiences": ["CAMPUS"],
                "searchTerm": "",
            }
        },
    }


def goldman(board):
    roles = []
    for page_number in range(GOLDMAN_MAX_PAGES):
        data = get_json("https://api-higher.gs.com/gateway/api/v1/graphql", _goldman_request(page_number))
        if data.get("errors"):
            raise ValueError(str(data["errors"])[:150])
        items = data["data"]["roleSearch"]["items"]
        for item in items:
            link = f"https://higher.gs.com/roles/{item['externalSource']['sourceId']}"
            places = [
                f"{place.get('city') or ''}, {place.get('country') or ''}"
                for place in item["locations"] or []
            ]
            roles.append(make_role(item["jobTitle"], "; ".join(places), link, more=_page_reader(link)))
        if len(items) < GOLDMAN_PAGE_SIZE:
            break
    return roles


# ---------- careers pages without a job system ----------
def _title_from_address(link, title):
    """Make a title from the last part of the address, if it has at least three words."""
    slug = urlsplit(link).path.rstrip("/").rsplit("/", 1)[-1]
    if len(re.findall(r"[a-z]{2,}", slug, re.I)) < 3:
        return title
    slug = re.sub(r"\.\w{3,4}$", "", slug)  # drop ".html" and the like
    return slug.replace("-", " ").replace("_", " ").strip().capitalize()


def page(board):
    """A firm's own careers page: any link that looks like an internship."""
    found = {}
    addresses = board.split(" ")
    last_error, pages_read = None, 0
    for base in addresses:
        try:
            source = get(base)
            pages_read += 1
        except (Blocked, Busy, OSError) as error:
            last_error = error
            continue  # one dead link must not hide the firm's other pages
        for link, inside in re.findall(r'(?s)<a\b[^>]*?href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', source):
            title = re.sub(r"\s+", " ", text(inside))
            link = urljoin(base, html.unescape(link)).split("#")[0]
            if len(title.split()) < 4:  # links that only say "Learn more" or "Apply": use the address instead
                title = _title_from_address(link, title)
            if re.search(r"(facebook|linkedin|twitter|x|xing|whatsapp|youtube|instagram)\.com/", link):
                continue  # share buttons
            if not (8 <= len(title) <= 220) or not link.startswith("http") or link in addresses:
                continue
            if TITLE.search(NOT.sub(" ", title)) and len(title.split()) >= 3:
                found[link] = make_role(title[:160], "", link, more=_page_reader(link))
    if not pages_read:
        raise last_error
    return list(found.values())


def ejobs(board):
    found = {}
    for city in EJOBS_CITIES:
        source = get(f"https://www.ejobs.ro/locuri-de-munca/{city}/internship")
        links = re.findall(r'(?s)<a\b[^>]*href="(/user/locuri-de-munca/[^"]+/\d+)"[^>]*>(.*?)</a>', source)
        for link, inside in links:
            if text(inside):
                found[link] = make_role(
                    text(inside),
                    city + ", Romania",
                    "https://www.ejobs.ro" + link,
                    more=_page_reader("https://www.ejobs.ro" + link),
                )
    return list(found.values())


# ---------- other people's lists ----------
def _simple_name(name):
    """Lower case letters and digits only, so that small spelling differences do not matter."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _our_firms():
    """Simple name -> the way we write that firm, for every firm in firms.json."""
    with open(os.path.join(HERE, "firms.json")) as file:
        return {_simple_name(firm): firm for firm in json.load(file)}


def _firm_name(name):
    """Our spelling of a firm from someone else's list."""
    names = _our_firms()
    name = re.sub(r", (LLP|LLC|Inc\.?|Ltd\.?)$", "", name).strip()
    return names.get(_simple_name(name)) or name


def _listed(url, meta):
    """A role found on someone else's list: read the employer's own page for the details."""

    def more():
        try:
            advert = page_text(url)
        except Exception:
            advert = ""
        if len(advert) > EMPLOYER_PAGE_MIN:
            return meta + "\n\nEmployer page:\n" + advert
        return meta + "\n(The employer page could not be read automatically.)"

    return more


def veleta(board):
    """veletafinance.com, free to use with a link back."""
    roles, today = [], date.today().isoformat()
    for item in get_json("https://veletafinance.com/data/internships.json")["programmes"]:
        closes = (item.get("closes") or "")[:10]
        already_closed = closes and closes < today
        if item["status"] != "Open" or item["type"] != "Summer internship" or already_closed:
            continue
        title = item["programme"]
        if not TITLE.search(title):
            title += " (summer internship)"
        meta = f"Listed on Veleta Finance as an open UK summer internship 2027. Sector: {item['sector']}. Reserved for: {item.get('eligibility') or 'nobody in particular'}."
        role = make_role(
            title,
            "UK (see advert)",
            item["apply_link"],
            posted=(item.get("opens") or "")[:10],
            deadline=closes,
            firm=_firm_name(item["firm"]),
            more=_listed(item["apply_link"], meta),
        )
        roles.append(role)
    return roles


# One table row of the quant list: | firm | [title](address) | place | ... | date posted
QUANT_ROW = (
    r"(?m)^\| ([^|]+) \| (?:🆕 )?\[((?:\\\||[^\]])+)\]\((https?://[^)\s]+)\) \| ([^|]*)\|[^|]*\| ([\d-]*)"
)


def quantlist(board):
    """GitHub list of quant internships; can be weeks old, so the employer page must still answer."""
    readme = get("https://raw.githubusercontent.com/jordan-belfort-ai/Quant-Internships-2027/HEAD/README.md")
    internships = readme.split("## Internships", 1)[1].split("## New grad", 1)[0]
    roles = []
    for firm, title, url, loc, posted in re.findall(QUANT_ROW, internships):
        if not EUROPE.search(loc):
            continue
        if not TITLE.search(title):
            title += " internship"
        meta = f"Listed on a public GitHub list of quant internships, posted {posted}; the list may be several weeks old."
        role = make_role(
            title.replace("\\|", "|"),
            loc,
            url,
            posted=posted,
            firm=_firm_name(firm),
            more=_listed(url, meta),
        )
        roles.append(role)
    return roles


def _trackr_firm(item, names):
    """Our spelling of the firm of one Trackr programme."""
    company = item.get("company") or {}
    firm = company.get("name") or item["companyId"]
    return names.get(_simple_name(firm)) or names.get(item["companyId"].replace("-", "")) or firm


def _without_tracking(url):
    """Remove the parts of an address that only tell the firm where the visitor came from."""
    url = re.sub(r"(?<=[?&])(utm_\w+|gh_src|src|source)=[^&#]*&?", "", url)
    return re.sub(r"[?&]$", "", url)


def _trackr_notes(item, programme):
    """What Trackr knows about a programme, as text for Claude to read."""
    lines = [
        f"Listed on Trackr as: {programme.replace('-', ' ')} 2027, UK finance.",
        f"Divisions: {', '.join(item.get('divisions') or [])}",
        f"Eligibility: {item.get('eligibility') or 'not stated'}",
        f"Rolling: {item.get('rolling')}",
        f"Stage reached by others: {item.get('currentStage') or 'unknown'}",
        f"Notes: {item.get('notes') or '-'}",
    ]
    return "\n".join(lines)


def trackr(board):
    """Public tracker of finance programmes, with opening and closing dates."""
    roles, today = [], date.today().isoformat()
    names = _our_firms()
    for programme in ("summer-internships", "off-cycle-internships", "industrial-placements"):
        url = f"https://api.the-trackr.com/programmes?region=UK&industry=Finance&season=2027&type={programme}"
        for item in get_json(url)["programmes"]:
            opens = (item.get("openingDate") or "")[:10]
            closes = (item.get("closingDate") or "")[:10]
            not_open_yet = not opens or opens > today
            already_closed = closes and closes < today
            if not_open_yet or already_closed or not item.get("url"):
                continue
            advert_url = _without_tracking(item["url"])
            places = "; ".join(str(place) for place in item.get("locations") or [])
            role = make_role(
                item["name"],
                places or "UK (see advert)",
                advert_url,
                posted=opens,
                more=_listed(advert_url, _trackr_notes(item, programme)),
                deadline=closes,
                firm=_trackr_firm(item, names),
            )
            if not TITLE.search(role["title"]):
                kind = programme.replace("-", " ").rstrip("s")
                role["title"] += f" ({kind} 2027)"
            roles.append(role)
    return roles


# ---------- the table of readers ----------
_ALL_READERS = (
    greenhouse,
    lever,
    ashby,
    workable,
    workday,
    oracle,
    successfactors,
    smartrecruiters,
    breezy,
    pinpoint,
    recruitee,
    teamtailor,
    personio,
    talnet,
    goldman,
    page,
    ejobs,
    trackr,
    veleta,
    quantlist,
)
READERS = {reader.__name__: reader for reader in _ALL_READERS}  # the names are used in boards.json
LISTS = LIST_TYPES
