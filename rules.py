"""The rules that decide which roles are kept, how they are sorted, and when they close. No internet here."""

import re
from datetime import date

TITLE = re.compile(
    r"\b(intern|interns|internships?|off[- ]?cycle|summer (analyst|associate|programme?|scheme|student)|visiting associate|spring (week|insight|programme?)|insight (day|days|week|programme?)|industrial placement|placement (year|analyst|student)?|working student|werkstudent\w*|praktik\w*|stage|stages|stagiaire|stagist[ai]|tirocini\w*|alternan\w*|practic[aăi]\w*|stagiu|becari[oa]|pr[aá]cticas|trainee|vacation scheme|strategy cup|launch intern)\b",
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
    r"\b(usa|u\.s\.|united states|new york|chicago|boston|san francisco|houston|dallas|austin|atlanta|charlotte|miami|seattle|los angeles|philadelphia|denver|washington|stamford|greenwich|canada|toronto|montr[eé]al|vancouver|calgary|mexico|brazil|brasil|s[aã]o paulo|argentina|chile|colombia|bogot[aá]|tunis|tunisia|india|mumbai|bangalore|bengaluru|pune|hyderabad|chennai|gurugram|gurgaon|noida|delhi|china|shanghai|beijing|shenzhen|hong kong|singapore|japan|tokyo|korea|seoul|taiwan|taipei|australia|sydney|melbourne|malaysia|kuala lumpur|philippines|manila|indonesia|jakarta|thailand|bangkok|vietnam|saudi|riyadh|qatar|doha|israel|tel aviv|egypt|cairo|kenya|nairobi|nigeria|lagos|south africa|johannesburg|cape town|sri lanka|colombo|pakistan|bangladesh|morocco|casablanca|algeria|ivory coast|bermuda|cayman|peru|lima|new zealand|auckland|minneapolis|milwaukee|salt lake city|phoenix|tampa|jersey city|new jersey|connecticut|california|texas|florida|illinois|massachusetts)\b",
    re.I,
)


OTHER_LONDONS = re.compile(r"London, (ON|Ontario|KY|OH)\b|, CAN\b")


def wanted(role):
    """Is it an internship, in a place that could fit? An unknown place is kept, so that Claude decides."""
    if not TITLE.search(NOT.sub(" ", role["title"])):
        return False
    place = role["loc"] + " " + role["title"]
    if OTHER_LONDONS.search(place):
        return False
    if EUROPE.search(place):
        return True
    return not (ELSEWHERE.search(place) or US_STATE.search(place))


MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
MONTH_NAME = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
DATE = re.compile(
    rf'(?P<y1>20\d\d)-(?P<m1>\d\d)-(?P<d1>\d\d)|(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?(?: of)? {MONTH_NAME.replace("(jan", "(?P<m2>jan")},? ?(?P<y2>20\d\d)?|{MONTH_NAME.replace("(jan", "(?P<m3>jan")} (?P<d3>\d{{1,2}})(?:st|nd|rd|th)?,? ?(?P<y3>20\d\d)?|(?P<d4>\d{{1,2}})[/.](?P<m4>\d{{1,2}})[/.](?P<y4>20\d\d)',
    re.I,
)
CLOSING_WORDS = re.compile(
    r"(application deadline|application clos(?:e|es|ing)(?: date)?|deadline (?:for|to) (?:apply|appl\w+|submi\w+)|closing date|applications? (?:will )?(?:close[sd]?|closing|must be (?:received|submitted))|apply (?:by|before|until)|submit (?:your )?(?:application|cv)[^.\n]{0,40}? (?:by|before)|deadline\s*:|candidature entro|scadenza)",
    re.I,
)


def read_date(match, today):
    """Turn a match of DATE into a date. Raises ValueError for impossible ones such as 31 February."""
    parts = {name[0]: value for name, value in match.groupdict().items() if value}  # d, m and maybe y
    month = int(parts["m"]) if parts["m"].isdigit() else MONTHS[parts["m"][:3].lower()]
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
    for cue in CLOSING_WORDS.finditer(advert or ""):
        match = DATE.search(advert[cue.end() : cue.end() + 70])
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


COULD_BE_CRYPTO = ("Quant", "Trading & markets", "Other", "Risk, treasury & finance")


def guess_cat(title, firm=""):
    """First guess of the category, from the title. Claude corrects it when it reads the advert."""
    category = next((name for name, words in CATS if words.search(title)), "Other")
    if firm in CRYPTO_FIRMS and category in COULD_BE_CRYPTO:
        return "Crypto & digital assets"
    return category


OUT_OF_REACH = re.compile(
    r"\b(ph\.?d|doctoral|master'?s|mba|data scien\w*|machine learning|software|engineer\w*|developer|working student|werkstudent\w*)\b",
    re.I,
)
HOME = re.compile(
    r"london|milan|bucharest|bucure|cluj|ia[sș]i|barcelona|madrid|lisb|amsterdam|berlin|dubai|abu dhabi", re.I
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


UNLIKELY_CATEGORIES = ("Tech & data", "Product, ops & business")
BROAD_TITLES = re.compile(r"founder|chief of staff|venture", re.I)


def good_first(role):
    """Is this role worth Claude's time? The others wait under "Low match"."""
    if not first_look(role["title"]):
        return False
    category = role["cat"] or "Other"
    place = f"{role['loc']} {role['title']}"
    if category not in (*UNLIKELY_CATEGORIES, "Other") and HOME.search(place):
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
