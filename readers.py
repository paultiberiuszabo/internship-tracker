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

import browser
from rules import EUROPE, TITLE, is_internship
from store import HERE, LIST_TYPES, SHORT_ADVERT
from web_client import Blocked, Busy, get, get_json, text

WORKDAY_SEARCHES = ("internship", "intern", "summer analyst", "off-cycle")  # exact matches come first
WORKDAY_PAGE_SIZE = 20
STUDENT_FILTER = re.compile(
    r"\bintern(ship)?s?\b|early careers?|\bstudents?\b|campus|becari|est[aá]gi|\bstage\b|stagiair", re.I
)
INTERN_FILTER = re.compile(r"\bintern(ship)?s?\b|becari|est[aá]gi|\bstage\b|stagiair", re.I)
STAFF_FILTER = re.compile(r"non-?intern|campus recruit|student (loan|services)", re.I)
NOT_FOR_STUDENTS = re.compile(r"ausbildung|apprentice|referendar|\bph\.?d|duales studium", re.I)
MAX_STUDENT_FILTERS = 3
ORACLE_PAGE_SIZE = 50
GOLDMAN_PAGE_SIZE = 50
LANGUAGE = re.compile(r"[a-z]{2}([-_][a-z]{2})?", re.I)  # "en", "it_IT" or "pt-br"
MAX_BROWSER_PAGES = 3
MAX_JOB_PAGES = 3  # how many further pages of a firm's own site to open
SOCIAL_SITES = re.compile(r"(facebook|linkedin|twitter|//x|\.x|xing|whatsapp|youtube|instagram)\.com/", re.I)
STUDENT_PAGE = re.compile(
    r"\bintern(ship)?s?\b|student|graduate|early careers?|young talent|tirocini|\bstage\b|estudiantes|becas|pr[aá]cticas|est[aá]gio|praktik|studenti",
    re.I,
)
VACANCY_PAGE = re.compile(
    r"vacanc|open(ings| positions| roles)|current (jobs|roles|opportunit)|(view|see|search|all) (all )?(jobs|roles)|job (search|board|list|opening)|our openings|posizioni aperte|offerte di lavoro|lavora con noi|ofertas|stellenangebote|joburi|vagas|join us|work with us|\bcareers?\b",
    re.I,
)
NEWS_PAGE = re.compile(r"news|blog|press|article|stories|insights?/|privacy|cookie|login", re.I)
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
    source, end = get(url), ""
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
                advert = text(entry.get("description"))
                if len(advert) >= SHORT_ADVERT:  # some sites leave this part empty
                    return advert + end
    # Otherwise the main part of the page, or the whole page
    main_part = re.search(r"(?is)<main\b.*?</main>", source)
    return text(main_part[0] if main_part else source) + end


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
            deadline=(item.get("application_deadline") or "")[:10],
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
        # offices often have names such as "Madison Ave Corp", so add the country
        places.append((info.get("country") or {}).get("descriptor") or "")
        return dict(
            posted=info.get("startDate") or "",
            deadline=(info.get("endDate") or "")[:10],
            desc=text(info.get("jobDescription")) + end,
            loc="; ".join(place for place in places if place),
        )

    return more


def _student_filters(facets):
    """Workday's own filters for interns and early careers. They also find "Becario" or "Estágio"."""
    found = []
    for facet in facets or []:
        for value in facet.get("values") or []:
            name = value.get("descriptor") or ""
            if value.get("id") and STUDENT_FILTER.search(name) and not STAFF_FILTER.search(name):
                is_for_interns = bool(INTERN_FILTER.search(name))
                found.append(({facet["facetParameter"]: [value["id"]]}, is_for_interns))
    return found[:MAX_STUDENT_FILTERS]


def workday(board):
    company, server, site = board.split("/")
    host = f"https://{company}.{server}.myworkdayjobs.com"
    api = f"{host}/wday/cxs/{company}/{site}"
    seen = {}  # path -> role, because different searches find the same adverts

    def read(search="", filters=None, all_interns=False):
        """Read one search, page by page. Returns the filters that the site offers."""
        offset, facets = 0, []
        while offset < MAX_RESULTS:
            query = {
                "appliedFacets": filters or {},
                "limit": WORKDAY_PAGE_SIZE,
                "offset": offset,
                "searchText": search,
            }
            data = get_json(f"{api}/jobs", query)
            facets = facets or data.get("facets")
            postings = data.get("jobPostings") or []
            internships = 0
            for posting in postings:
                path = posting.get("externalPath")
                if not path:
                    continue
                loc = posting.get("locationsText") or ""
                if re.match(r"\d+ Locations", loc):
                    loc = ""  # several places: check in the details
                title = posting.get("title") or ""
                # count them all, because the European ones can be behind a page of American ones
                internships += is_internship(title)
                if all_interns and not is_internship(title) and not NOT_FOR_STUDENTS.search(title):
                    title += " (internship)"  # the firm says so, even if the title does not
                if path in seen and filters:
                    continue
                parts = path.split("/")
                seen[path] = make_role(
                    title,
                    # the address names the main place, if it has one
                    loc or (parts[2].replace("-", " ") if len(parts) > 3 else ""),
                    f"{host}/{site}{path}",
                    posted=_days_ago_to_date(posting.get("postedOn")),
                    more=_workday_details(api, path),
                )
            offset += WORKDAY_PAGE_SIZE
            # stop once a page is the last one, or no longer about internships
            if len(postings) < WORKDAY_PAGE_SIZE or not (internships or filters):
                break
        return facets

    filters = []
    for search in WORKDAY_SEARCHES:
        filters = filters or _student_filters(read(search))
    for chosen, for_interns in filters:
        read(filters=chosen, all_interns=for_interns)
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
                deadline=(item.get("PostingEndDate") or "")[:10],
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
            deadline=(item.get("close_at") or "")[:10],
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


def _links(source, base):
    """All links on a page as (address, text)."""
    for link, inside in re.findall(r'(?s)<a\b[^>]*?href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', source):
        try:
            address = urljoin(base, html.unescape(link)).split("#")[0]
        except ValueError:  # a broken address
            continue
        if address.startswith("http") and not SOCIAL_SITES.search(address):
            yield address, re.sub(r"\s+", " ", text(inside))


def _is_empty(source):
    """True if a page hardly has any text or links until its scripts have run."""
    return len(text(source)) < 1500 or len(re.findall(r"<a\b[^>]*href", source)) < 12


def _open_page(url, tries):
    """Returns (HTML, True if the page is only complete in a browser and could not be opened there)."""
    source = get(url)
    if not _is_empty(source):
        return source, False
    if not browser.program() or not tries:
        return source, False
    tries.pop()
    try:
        return browser.rendered(url), False
    except (Blocked, Busy):
        return source, True


def _same_firm(first, second):
    """True for two addresses of one site, such as www.firm.com and careers.firm.com."""
    ends = [urlsplit(address).netloc.lower().split(":")[0].split(".") for address in (first, second)]
    length = 3 if ends[0][-2:-1] in (["co"], ["com"]) else 2  # firm.co.uk
    return ends[0][-length:] == ends[1][-length:]


def _plain_address(address):
    """The address without its language, so that /en/jobs/1 and /it_IT/jobs/1 count as one."""
    parts = urlsplit(address)
    path = "/".join(part for part in parts.path.lower().split("/") if part and not LANGUAGE.fullmatch(part))
    return re.sub(r"^ww\w*\.", "", parts.netloc.lower()) + "/" + path + "?" + parts.query


def _job_pages(links, addresses):
    """The links that most likely lead to the job list, best ones first."""
    scores = {}
    for address, words in links:
        same_site = any(_same_firm(address, known) for known in addresses)
        if address in addresses or not same_site or is_internship(words) and len(words.split()) > 3:
            continue
        if re.search(r"\.(pdf|docx?|jpe?g|png|zip)$", address, re.I):
            continue
        place = words[:80] + " " + urlsplit(address).path.replace("-", " ").replace("_", " ")
        score = 3 * bool(STUDENT_PAGE.search(place)) + 2 * bool(VACANCY_PAGE.search(place))
        if score and not NEWS_PAGE.search(place):
            scores[address] = max(score, scores.get(address, 0))
    pages, seen = [], {_plain_address(address) for address in addresses}
    for address in sorted(scores, key=lambda address: -scores[address]):
        if _plain_address(address) not in seen:
            seen.add(_plain_address(address))
            pages.append(address)
    return pages[:MAX_JOB_PAGES]


def _boards_of_firms():
    """The job boards in boards.json: a partner's logo or link must not give us another firm's jobs."""
    with open(os.path.join(HERE, "boards.json")) as file:
        return {(board["type"], board["ref"].lower().removeprefix("eu:")) for board in json.load(file)}


def _job_systems(sources):
    """The job systems these pages point to, as {(reader, board)}."""
    found = set()
    for source in sources:
        for reader, pattern in JOB_SYSTEMS:
            for board in re.findall(pattern, html.unescape(source).replace("\\/", "/"), re.I):
                if board.lower() not in NOT_A_BOARD and not re.match(r"(static|images|assets)", board, re.I):
                    found.add((reader, board.lower() if reader is not ashby else board))
    return found


def _internship_links(links, addresses):
    """The links that look like one internship each, as {address: role}."""
    found = {}
    for link, title in links:
        if len(title.split()) < 4:  # links that only say "Learn more" or "Apply": use the address instead
            title = _title_from_address(link, title)
        if not (8 <= len(title) <= 220) or link in addresses:
            continue
        if is_internship(title) and len(title.split()) >= 3:
            found[link] = make_role(title[:160], "", link, more=_page_reader(link))
    return found


def page(board):
    """A firm's own careers page: read it, then the job pages and the job system it links to."""
    addresses = board.split(" ")
    found, sources, links = {}, [], []
    last_error, incomplete = None, False
    tries = [1] * MAX_BROWSER_PAGES  # the browser is slow, so each firm gets a few pages
    for address in addresses:
        try:
            source, unfinished = _open_page(address, tries)
        except (Blocked, Busy, OSError) as error:
            last_error = error
            continue  # one dead link must not hide the firm's other pages
        incomplete = incomplete or unfinished
        sources.append(source)
        links += _links(source, address)
    if not sources:
        raise last_error
    found.update(_internship_links(links, addresses))

    job_pages = _job_pages(links, addresses)
    for address in job_pages:  # the list is often one click deeper
        try:
            source, unfinished = _open_page(address, tries)
        except (Blocked, Busy, OSError):
            continue
        incomplete = incomplete or unfinished
        sources.append(source)
        found.update(_internship_links(list(_links(source, address)), addresses))

    taken = _boards_of_firms()
    systems = [
        (read, name) for read, name in _job_systems(sources) if (read.__name__, name.lower()) not in taken
    ]
    if len(systems) == 1:  # several different ones belong to other firms, such as the ones a fund owns
        reader, system = systems[0]
        try:
            found.update({role["url"]: role for role in reader(system)})
        except (Blocked, Busy, OSError, ValueError, KeyError):
            pass
    if not found and not systems and not incomplete and tries and browser.program():
        address = (job_pages or addresses)[0]  # last try: part of the page may need its scripts
        try:
            found.update(_internship_links(list(_links(browser.rendered(address), address)), addresses))
        except (Blocked, Busy):
            incomplete = True
    if not found and incomplete and browser.program():
        raise Busy("page could not be opened completely, will try again next time")
    different = {}  # one advert can be there in several languages: keep the first
    for address, role in found.items():
        different.setdefault(_plain_address(address), role)
    return list(different.values())


def bamboohr(board):
    roles = []
    for item in get_json(f"https://{board}.bamboohr.com/careers/list")["result"]:
        location, other = item.get("location") or {}, item.get("atsLocation") or {}
        places = [location.get("city"), location.get("state"), other.get("city"), other.get("country")]
        title, contract = item["jobOpeningName"], item.get("employmentStatusLabel") or ""
        if is_internship(contract) and not is_internship(title):
            title += " (internship)"
        url = f"https://{board}.bamboohr.com/careers/{item['id']}"
        roles.append(make_role(title, ", ".join(filter(None, places)), url, more=_bamboohr_details(url)))
    return roles


def _bamboohr_details(url):
    return lambda: text(get_json(url + "/detail")["result"]["jobOpening"].get("description"))


def intervieweb(board):
    """The job system of many Italian banks."""
    source = get(f"https://{board}.intervieweb.it/it/career")
    found = {}
    pattern = rf'(?s)<a\b[^>]*?href="(https://{re.escape(board)}\.intervieweb\.it/jobs/[^"]+)"[^>]*>(.*?)</a>'
    matches = list(re.finditer(pattern, source))
    for number, match in enumerate(matches):
        link, title = html.unescape(match[1]), text(match[2])
        if link in found or not title:  # the second link of each advert only says "Apply"
            continue
        end = matches[number + 1].start() if number + 1 < len(matches) else match.end() + 3000
        place = re.search(r"Sede\s*\n?\s*([^\n]+)", text(source[match.end() : end]))
        found[link] = make_role(title, place[1] if place else "Italy", link, more=_intervieweb_details(link))
    return list(found.values())


def _intervieweb_details(link):
    """The hidden description has the closing date, but only the page itself has the requirements."""

    def more():
        page_words = text(get(link))
        start = page_words.find("\nRequisiti")
        return page_text(link) + (page_words[start : start + 2500] if start > 0 else "")

    return more


def advert_text(url):
    """The text of an advert from any site, for adverts that were not read properly the first time."""
    workday_parts = re.match(r"(https://([\w-]+)\.wd\d+\.myworkdayjobs\.com)/([^/]+)(/job/.+)", url)
    if workday_parts:
        host, company, site, path = workday_parts.groups()
        return _workday_details(f"{host}/wday/cxs/{company}/{site}", path)()["desc"]
    if re.search(r"\.intervieweb\.it/jobs/", url):
        return _intervieweb_details(url)()
    return page_text(url)


# ---------- Santander's student programmes ----------
def santander(board):
    """Its programmes are on santander.com and say when they open, so a new opening date is a new role."""
    overview = (
        "https://www.santander.com/en/careers/where-you-want-to-create-an-impact/santander-future-talent"
    )
    addresses = {link for link, _ in _links(get(overview), overview) if overview + "/" in link}
    roles = []
    for link in sorted(addresses):
        if not re.search(r"summer|intern|trainee|insight|work-experience", link) or re.search(
            r"/us-|chile|brasil", link
        ):
            continue
        advert = text(get(link))
        opening = re.search(
            r"([^\n]+)\nApplication opening date: *([^\n]+)\n(.*?)(?=\nLegal\n|\Z)", advert, re.S
        )
        if not opening:
            continue
        title, opens, about = opening.groups()
        places = {
            place[0].title(): None for place in EUROPE.finditer(about.replace("Porto Alegre", ""))
        }  # a dict keeps their order
        if re.search(r"\bUK\b", about):
            places["London, UK"] = None
        if not places:  # only in Mexico, Brazil, ...
            continue
        status = re.sub(r"\W+", "-", opens.lower()).strip("-")
        about = f"{title}. Applications open: {opens}.\n{about}"
        roles.append(
            make_role(f"{title} (opens: {opens})", ", ".join(places), f"{link}?opens={status}", about)
        )
    return roles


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


def firm_name(name):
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
            firm=firm_name(item["firm"]),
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
            firm=firm_name(firm),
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


# The job systems that page() can go on to by itself, and how to find a firm's board in a link
JOB_SYSTEMS = (
    (greenhouse, r"(?:job-)?boards(?:\.eu)?\.greenhouse\.io/(?:embed/job_board(?:/js)?\?for=)?([\w-]+)"),
    (lever, r"jobs\.lever\.co/([\w-]+)"),
    (ashby, r"jobs\.ashbyhq\.com/([\w.-]+)"),
    (workable, r"apply\.workable\.com/([\w-]+)"),
    (teamtailor, r"//([\w-]+)\.teamtailor\.com"),
    (personio, r"//([\w-]+)\.jobs\.personio\.(?:de|com)"),
    (recruitee, r"//([\w-]+)\.recruitee\.com"),
    (breezy, r"//([\w-]+)\.breezy\.hr"),
    (bamboohr, r"//([\w-]+)\.bamboohr\.com"),
    (intervieweb, r"//([\w-]+)\.intervieweb\.it"),
)
NOT_A_BOARD = {
    "www",
    "embed",
    "api",
    "app",
    "j",
    "assets",
    "cdn",
    "static",
    "content",
    "resources",
    "help",
    "support",
    "images",
    "career",
}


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
    bamboohr,
    intervieweb,
    santander,
    page,
    ejobs,
    trackr,
    veleta,
    quantlist,
)
READERS = {reader.__name__: reader for reader in _ALL_READERS}  # the names are used in boards.json
LISTS = LIST_TYPES
