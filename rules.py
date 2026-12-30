"""The rules that decide which roles are kept, how they are sorted, and when they close. No internet here."""

import re
from datetime import date

TITLE = re.compile(
    r"\b(intern|interns|internships?|off[- ]?cycle|summer (analyst|associate|programme?|scheme|student)|visiting associate|spring (week|insight|programme?)|insight (day|days|week|programme?)|industrial placement|placement (year|analyst|student)?|working student|werkstudent\w*|praktik\w*|stage|stages|stagiair\w*|early careers? program\w*|emerging talent|campus programme|connect(?= 20\d\d)|coffee chats?|chess academy|(digital|case|trading|student) (competition|challenge)|hackathon|datathon|discovery (day|days|program\w*)|stagist[ai]|tirocini\w*|alternan\w*|practic[aăi]\w*|stagiu|stagiari?|est[aá]gios?|estagi[aá]ri[oa]s?|becari[oa]|pr[aá]cticas|trainee|vacation scheme|strategy cup|launch intern|work placement|student(en)?[- ]?jobs?|summer (20\d\d|undergrad\w*)|discover(?= \w+ -)|(?<!\w )explore(?= (?!further)\w+$)|(first|second|penultimate)[- ]year (programme?|student\w*)|borsa di (stage|studio)|lavoro studente)\b",
    re.I,
)
US_STATE = re.compile(
    r",\s*(AL|AK|AZ|AR|CA|CO|CT|FL|GA|HI|IA|ID|IL|KS|KY|LA|MA|MD|MI|MN|MO|MS|NC|ND|NE|NH|NJ|NM|NV|NY|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VA|VT|WA|WI|WV|WY|DC)\b"
)
NOT = re.compile(
    r"\b(internal|international|early stage|late stage|growth stage|stage manager|multi[- ]stage|(status|company|funding|investment|deal|entry|initial|seed|current) stage|stage (location|sector|year|status|of|focus|agnostic))\b",
    re.I,
)
EUROPE = re.compile(
    r"""\b(europe|emea|eu|remote|uk|u\.k\.|united kingdom|england|scotland|london|edinburgh|glasgow|manchester|birmingham|leeds|bristol|cambridge, (uk|united|england)|oxford|belfast|dublin|ireland|
italy|italia|milan|milano|rome|roma|turin|torino|bologna|florence|firenze|trieste|romania|românia|bucharest|bucure[sș]ti|bucuresti|cluj(-napoca)?|ia[sș]i|timi[sș]oara|bra[sș]ov|sibiu|
spain|españa|barcelona|madrid|valencia|bilbao|france|paris|lyon|germany|deutschland|frankfurt|berlin|munich|münchen|hamburg|d[uü]sseldorf|cologne|köln|stuttgart|netherlands|amsterdam|rotterdam|the hague|
switzerland|zurich|zürich|geneva|genève|baar|zug|lausanne|austria|vienna|wien|belgium|brussels|bruxelles|luxembourg|poland|warsaw|warszawa|krak[oó]w|wroc[lł]aw|czech\w*|prague|hungary|budapest|slovakia|bratislava|
portugal|lisbon|lisboa|porto|sweden|stockholm|denmark|copenhagen|aarhus|norway|oslo|finland|helsinki|greece|athens|bulgaria|sofia|serbia|belgrade|croatia|zagreb|estonia|tallinn|latvia|riga|lithuania|vilnius|cyprus|limassol|nicosia|malta|monaco|jersey|guernsey|gibraltar|dubai|abu dhabi|uae|united arab emirates|difc|adgm)\b""",
    re.I | re.X,
)
ELSEWHERE = re.compile(
    r"\b(usa|u\.s\.|united states|madison ave|ucm - |new york|chicago|boston|san francisco|houston|dallas|austin|atlanta|charlotte|miami|seattle|los angeles|philadelphia|denver|washington|stamford|greenwich|canada|toronto|montr[eé]al|vancouver|calgary|mexico|brazil|brasil|s[aã]o paulo|argentina|chile|colombia|bogot[aá]|tunis|tunisia|india|mumbai|bangalore|bengaluru|pune|hyderabad|chennai|gurugram|gurgaon|noida|delhi|china|shanghai|beijing|shenzhen|hong kong|singapore|japan|tokyo|korea|seoul|taiwan|taipei|australia|sydney|melbourne|malaysia|kuala lumpur|philippines|manila|indonesia|jakarta|thailand|bangkok|vietnam|saudi|riyadh|qatar|doha|israel|tel aviv|egypt|cairo|kenya|nairobi|nigeria|lagos|south africa|johannesburg|cape town|sri lanka|colombo|pakistan|bangladesh|morocco|casablanca|algeria|ivory coast|bermuda|cayman|peru|lima|new zealand|auckland|minneapolis|milwaukee|salt lake city|phoenix|tampa|jersey city|new jersey|connecticut|california|texas|florida|illinois|massachusetts)\b",
    re.I,
)


OTHER_LONDONS = re.compile(r"London, (ON|Ontario|KY|OH)\b|, CAN\b")


def is_internship(title):
    return bool(TITLE.search(NOT.sub(" ", title)))


def wanted(role):
    """Is it an internship, in a place that could fit? An unknown place is kept, so that Claude decides."""
    if not is_internship(role["title"]):
        return False
    return place_fits(role["loc"], role["title"])


# What a page says once an advert has ended
CLOSED = re.compile(
    r"no longer (available|accepting|open|active)|(position|vacancy|role|job) (has been|is|was) (filled|closed)"
    r"|applications? (are|is|have|has)( now)? closed|job (has )?expired|posizione chiusa|annuncio scaduto",
    re.I,
)
ARTICLE = re.compile(
    r"/(story|faq)-|-faq$|/(news|newsroom|news-and-insights|blog|blogs|articles?|stories|press|podcasts?)/",
    re.I,
)
GENERAL_LINK = re.compile(
    r"^((view|see|discover|explore|find|browse) (all|our|more)|all|read (more )?about|faq|does|how to)\b"
    r"|\?$|from intern to|^(watch|application tips|start your career|search|find) ",
    re.I,
)


def is_not_an_advert(title, url):
    """News articles and links such as "View all internships"."""
    return bool(ARTICLE.search(url) or GENERAL_LINK.search(title))


def place_fits(loc, title):
    """False only if the place is clearly outside Europe, Dubai and Abu Dhabi."""
    place = f"{loc or ''} {title}"
    if OTHER_LONDONS.search(place):
        return False
    if EUROPE.search(place):
        return True
    return not (ELSEWHERE.search(place) or US_STATE.search(place))


# English, German, Italian, French, Spanish, Portuguese and Romanian month names start with one of these
MONTH_STARTS = {
    1: "jan gen ene ian",
    2: "feb fev fév",
    3: "mar mär mrz",
    4: "apr avr abr",
    5: "may mai mag",
    6: "jun giu juin iun",
    7: "jul lug juil iul",
    8: "aug ago aoû aou",
    9: "sep set",
    10: "oct okt ott out",
    11: "nov noi",
    12: "dec dez dic déc",
}
MONTHS = {start: number for number, starts in MONTH_STARTS.items() for start in starts.split()}
MONTH_NAME = rf"(?:{'|'.join(sorted(MONTHS, key=len, reverse=True))})[a-zéûç]*\.?"
DATE = re.compile(
    rf"(?P<y1>20\d\d)-(?P<m1>\d\d)-(?P<d1>\d\d)"
    rf"|\b(?P<d2>\d{{1,2}})(?:st|nd|rd|th|\.|º)?(?: of| de)? (?P<m2>{MONTH_NAME})(?:,? (?:de )?(?P<y2>20\d\d))?"
    rf"|\b(?P<m3>{MONTH_NAME}) (?P<d3>\d{{1,2}})(?!\d)(?:st|nd|rd|th)?(?:,? (?P<y3>20\d\d))?"
    rf"|\b(?P<d4>\d{{1,2}})[/.](?P<m4>\d{{1,2}})[/.](?P<y4>20\d\d)",
    re.I,
)
# Words that only ever announce a closing date
CLOSING_WORDS = re.compile(
    r"application deadline|deadline (?:for|to) (?:apply|appl\w+|submi\w+)|deadline\s*(?:is|:)|deadline\b"
    r"|application clos(?:e|es|ing)(?: date)?|closing date|clos(?:e|es|ing) (?:on|by|at)\b"
    r"|applications? (?:will )?(?:be )?(?:close[sd]?|closing|must be (?:received|submitted)|accepted until)"
    r"|apply (?:by|before|until|no later than)|(?:application|cv)[^.\n]{0,40}? (?:by|before|no later than)\b"
    r"|open (?:for applications )?until|candidat\w+ entro|entro (?:e non oltre )?il|scadenza|termine (?:ultimo|per)"
    r"|bewerbungs(?:frist|schluss)|bewirb dich bis|date limite|postule[rz] avant|fecha l[ií]mite|plazo[^.\n]{0,30} hasta"
    r"|data limite|candidaturas? at[ée]|termen(?:ul)? limit[ăa]|p[âa]n[ăa] (?:la|pe)(?: data de)?",
    re.I,
)
SHORT_CLOSING_WORDS = re.compile(r"\bcloses\b:?", re.I)  # only counts if the date follows at once
ROLLING = re.compile(
    r"\brolling\s+(?:basis|recruit\w*|applications?|admissions?|deadline|process)|applications?[^.\n]{0,40}\bongoing basis"
    r"|until (?:the )?(?:position|role|vacanc\w+|programme)s? (?:is|are|has been|have been) filled"
    r"|positions? (?:may|might|can|will) be filled before",
    re.I,
)


def is_rolling(advert):
    """Does the firm say it takes applications until it has found someone?"""
    return bool(ROLLING.search(advert or ""))


def join_split_numbers(advert):
    """Some sites break numbers up: "3 0 October 202 6" becomes "30 October 2026"."""
    advert = re.sub(rf"\b([0-3]) (\d) (?={MONTH_NAME})", r"\1\2 ", advert, flags=re.I)
    return re.sub(r"\b(20\d) (\d)\b", r"\1\2", advert)


def month_number(name):
    """ "juil." gives 7. Four letters are tried first, because "juin" and "juil" start the same."""
    return MONTHS.get(name[:4]) or MONTHS[name[:3]]


def read_date(match, today):
    """Turn a match of DATE into a date. Raises ValueError for impossible ones such as 31 February."""
    parts = {name[0]: value for name, value in match.groupdict().items() if value}  # d, m and maybe y
    month = int(parts["m"]) if parts["m"].isdigit() else month_number(parts["m"].lower())
    day = int(parts["d"])
    if "y" in parts:
        return date(int(parts["y"]), month, day)
    found = date(today.year, month, day)
    if (today - found).days > 150:  # "4 January" read in December means next year
        found = date(today.year + 1, month, day)
    return found


def good_date(value):
    """The date as YYYY-MM-DD, or "" if it is not a real date."""
    try:
        return date.fromisoformat((value or "")[:10]).isoformat()
    except ValueError:
        return ""


def find_deadline(advert):
    """The closing date stated right after words such as "closing date", or "".

    A date that passed in the last 150 days is returned too: it means the role is over."""
    today, passed = date.today(), ""
    advert = join_split_numbers(advert or "")
    cues = [(cue, 70) for cue in CLOSING_WORDS.finditer(advert)]
    cues += [(cue, 25) for cue in SHORT_CLOSING_WORDS.finditer(advert)]
    for cue, reach in cues:
        match = DATE.search(advert[cue.end() : cue.end() + reach])
        if not match:
            continue
        try:
            found = read_date(match, today)
        except ValueError:
            continue
        days_left = (found - today).days
        if 0 <= days_left <= 365:
            return found.isoformat()
        if -150 <= days_left < 0:
            passed = found.isoformat()
    return passed


def dates_in(page):
    """Every date written on a page, as a set of YYYY-MM-DD."""
    found = set()
    for match in DATE.finditer(join_split_numbers(page or "")):
        try:
            found.add(read_date(match, date.today()).isoformat())
        except ValueError:
            pass
    return found


CATS = [
    ("Quant", r"quant|algorithm|systematic|machine learning research"),
    (
        "Private equity & VC",
        r"private equity|\binvesting\b|visiting analyst|investor relations|fundraising|search fund|buy-?out|growth equity|venture|secondaries|private credit|private debt|direct lending|infrastructure (invest|intern|equity)|private markets|real estate|expansion intern",
    ),
    (
        "Investment banking",
        r"investment bank|m\s?&\s?a\b|mergers|leveraged|capital markets|\b(ecm|dcm|ibd?|fig)\b|corporate finance|restructuring|global advisory|debt advisory|global banking|(?<!private )(?<!retail )\bbanking\b|financial sponsors",
    ),
    (
        "Trading & markets",
        r"trad(ing|er)|sales (and|&) trading|global markets|\bmarkets\b|commodit|derivativ|structuring|equity sales|cross asset|\bfx\b|liquidity|market mak|\bficc\b|\bequities\b",
    ),
    ("Crypto & digital assets", r"crypto|digital asset|blockchain|defi|web3|stablecoin|token"),
    (
        "Tech & data",
        r"software|engineer|developer|data scien|machine learning|\bit\b|cyber|devops|frontend|backend|full[- ]stack|\bai\b|data analy|cloud|technology",
    ),
    (
        "Asset & wealth management",
        r"asset manag|investment manag|portfolio|wealth|private bank|equity research|fund|investment (analyst|research|intern)|gestion priv|global investment research",
    ),
    ("Consulting", r"consult|strategy|associate consultant|advisory|transaction|valuation"),
    (
        "Risk, treasury & finance",
        r"risk|treasury|finance|financial|audit|accounting|\btax\b|controlling|compliance|actuar|credit",
    ),
    (
        "Product, ops & business",
        r"product|operations|business|commercial|growth|partnership|sales|marketing|customer|founder|hr\b|human resources|recruit|people|legal",
    ),
]
CATS = [(n, re.compile(p, re.I)) for n, p in CATS]
CRYPTO_FIRMS = {
    "Hercle",
    "Wintermute",
    "Keyrock",
    "Flowdesk",
    "B2C2",
    "FalconX",
    "GSR",
    "Binance",
    "Bybit",
    "OKX",
    "Crypto.com",
    "Bitpanda",
    "BVNK",
    "Fireblocks",
    "Kraken",
    "Bitvavo",
    "Galaxy",
    "Coinbase",
    "Ripple",
    "Circle",
    "Anchorage Digital",
    "Copper",
    "Wincent",
    "Amber Group",
}


FINANCE_FIRST = re.compile(
    r"\baudit|\brisk|treasury|tesoreria|controlling|compliance|financial crime", re.I
)  # "Audit AI" is audit
COULD_BE_CRYPTO = ("Quant", "Trading & markets", "Other", "Risk, treasury & finance")


def guess_cat(title, firm=""):
    """First guess of the category, from the title. Claude corrects it when it reads the advert."""
    category = next((name for name, words in CATS if words.search(title)), "Other")
    if category == "Tech & data" and FINANCE_FIRST.search(title):
        category = "Risk, treasury & finance"
    if firm in CRYPTO_FIRMS and category in COULD_BE_CRYPTO:
        return "Crypto & digital assets"
    return category


OUT_OF_REACH = re.compile(
    r"\b(ph\.?d|doctoral|master'?s|mba|data scien\w*|machine learning|software|engineer\w*|developer|working student|werkstudent\w*)\b",
    re.I,
)
HOME = re.compile(
    r"london|united kingdom|\buk\b|milan|bucharest|bucure|cluj|ia[sș]i|barcelona|madrid|lisb|amsterdam|berlin|dubai|abu dhabi",
    re.I,
)


def first_look(title):
    """False for titles that are out of reach, such as PhD or software roles."""
    return not OUT_OF_REACH.search(title or "")


WIDE_SIGNALS = [
    re.compile(p, re.I)
    for p in (
        r"\brotat(e|ion|ional|ing)\b|(different|multiple|several|all) (teams|departments|functions|areas of)",
        r"board (meeting|pack|paper|material|member|presentation|report)",
        r"fundrais|capital raising|investor relations|limited partners",
        r"portfolio compan|value creation|portfolio (support|monitoring|management of our)|post-investment|post-deal",
        r"(deal|investment) sourcing|sourcing (new|and|of|deals)|(entire|whole|full|complete|end-to-end) (deal|investment|transaction|m&a)|all (stages|phases|aspects|steps) of|investment committee",
    )
]


def wide(role):
    """Does the advert mention at least three different parts of the firm's work?"""
    return sum(bool(signal.search(role["descr"] or "")) for signal in WIDE_SIGNALS) >= 3


STRONG_CATEGORIES = (
    "Trading & markets",
    "Investment banking",
    "Private equity & VC",
    "Crypto & digital assets",
)
OFF_CYCLE = re.compile(r"off[- ]?cycle|seasonal", re.I)
UNLIKELY_CATEGORIES = ("Tech & data", "Product, ops & business")
BROAD_TITLES = re.compile(r"founder|chief of staff|venture", re.I)


def good_first(role):
    """Is this role worth Claude's time? The others wait under "Low match"."""
    if not first_look(role["title"]):
        return False
    category = role["cat"] or "Other"
    place = f"{role['loc']} {role['title']}"
    if MILAN.search(place):  # the one city that also works in term time, so read them all
        return True
    if category not in UNLIKELY_CATEGORIES:
        # in your cities, or the site does not say where: then only the advert can tell
        if HOME.search(place) or not (EUROPE.search(place) or ELSEWHERE.search(place)):
            return True
        if category in STRONG_CATEGORIES and OFF_CYCLE.search(role["title"]):
            return True
    could_be_broad = category not in UNLIKELY_CATEGORIES or BROAD_TITLES.search(role["title"])
    return bool(could_be_broad and EUROPE.search(place) and wide(role))


COMMON_WORDS = set(
    "intern internship internships summer london programme program the and analyst off cycle".split()
)


def fingerprint(role):
    """The numbers in the address and the telling words in the title, to recognise the same role elsewhere."""
    numbers = set(re.findall(r"\d{5,}", role["url"]))
    words = set(re.findall(r"[a-z]{3,}", role["title"].lower())) - COMMON_WORDS
    return numbers, words


def is_same_role(one, other):
    """Compare two fingerprints: a shared job number, or nearly the same words."""
    (numbers, words), (other_numbers, other_words) = one, other
    if numbers & other_numbers:
        return True
    shared = len(words & other_words)
    return shared >= 2 and shared >= 0.8 * max(len(words), len(other_words))


# ---------- does it fit around university? ----------
# From the official 2026-27 calendar of the 3-year programmes. Update these once a year.
FIRST_START = "2027-02"  # you can start from February (lessons run from 3 February to 15 May)
SUMMER_START = "2027-06"  # the first exam session ends on 1 June, the last one on 10 July
SUMMER_END = "2027-08"  # lessons normally start again at the beginning of September
GRADUATION = "2028-05"
GREAT_ANYWAY = 65  # an off-cycle role with this score is worth showing even if it clashes
MILAN = re.compile(r"\bmilano?\b", re.I)

FITS = {
    "summer": "Fits your summer",
    "term": "Milan or remote in term time",
    "unclear": "Dates not stated",
    "clash": "Clashes with uni",
}


def add_months(month, count):
    """add_months("2027-11", 3) gives "2028-02"."""
    year, number = map(int, month.split("-"))
    total = year * 12 + number - 1 + count
    return f"{total // 12}-{total % 12 + 1:02d}"


def timing(kind, begins, months, place, remote):
    """One of the names in FITS. "begins" is YYYY-MM or empty, "months" the length or 0 if unknown."""
    near_or_remote = bool(MILAN.search(place or "")) or remote == "yes"
    if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", begins or ""):
        return "summer" if kind == "summer" else "unclear"
    if begins < FIRST_START:
        return "clash"
    if begins > GRADUATION:
        return "unclear"
    if SUMMER_START <= begins <= SUMMER_END:
        if not months:
            return "summer" if kind == "summer" else "unclear"
        last_month = add_months(begins, months - 1)
        if last_month <= add_months(SUMMER_END, 1):  # a few days into September are fine
            return "summer"
    return "term" if near_or_remote else "clash"


OPENS_IN_TITLE = re.compile(r"\(opens: (?:(\w+) (20\d\d)|[^)]*)\)")
OPENS_IN_NOTE = re.compile(r"\bopen(?:s|ing)? (?:in |around |from )?(?:\d+ )?([A-Z][a-z]+) (20\d\d)")


def opening_month(role):
    """When applications open: "2027-02", "" if not announced yet, or None if you can already apply."""
    found = OPENS_IN_TITLE.search(role["title"])
    if found and not found[1]:
        return ""
    found = found or OPENS_IN_NOTE.search(role["watch"] or "")
    if not found or found[1].lower()[:3] not in MONTHS:
        return None
    month = f"{found[2]}-{month_number(found[1].lower()):02}"
    return month if month > f"{date.today():%Y-%m}" else None


def role_timing(role):
    place = f"{role['city'] or ''} {role['loc'] or ''} {role['title']}"
    return timing(role["kind"], role["begins"], role["months"], place, role["remote"])


def is_hidden_clash(kind, begins, months, place, remote, score):
    """Clashing roles only stay in the main list if they are really good. Events never clash."""
    if kind == "event" or (score or 0) >= GREAT_ANYWAY:
        return False
    return timing(kind, begins, months, place, remote) == "clash"


def is_useful(role):
    """A finance internship in one of your cities: what a well-read firm should give us."""
    return bool(
        wanted(role)
        and first_look(role["title"])
        and role["cat"] not in (*UNLIKELY_CATEGORIES, "Other")
        and HOME.search(f"{role['loc']} {role['title']}")
    )
