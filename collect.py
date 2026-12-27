#!/usr/bin/env python3
"""Collects internships from firms' public job boards. No AI, no logins.
Identifies itself honestly, obeys robots.txt, spaces out requests per site."""
import html, http.cookiejar, json, os, re, sqlite3, sys, threading, time, hashlib
import urllib.error, urllib.request, urllib.robotparser
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from urllib.parse import urljoin, urlsplit, quote
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get('JOBS_DATA', os.path.join(HERE, 'data'))
UA = 'internship-tracker/0.1 (personal use)'
GAP = 0.6          # seconds between requests to the same site
MAX_BYTES = 45_000_000

TITLE = re.compile(r"\b(intern|interns|internships?|off[- ]?cycle|summer (analyst|associate|programme?|scheme|student)|visiting associate|spring (week|insight|programme?)|insight (day|days|week|programme?)|industrial placement|placement (year|analyst|student)?|working student|werkstudent\w*|praktik\w*|stage|stages|stagiaire|stagist[ai]|tirocini\w*|alternan\w*|practic[aăi]\w*|stagiu|becari[oa]|pr[aá]cticas|trainee|vacation scheme|strategy cup|launch intern)\b", re.I)
US_STATE = re.compile(r',\s*(AL|AK|AZ|AR|CA|CO|CT|FL|GA|HI|IA|ID|IL|KS|KY|LA|MA|MD|MI|MN|MO|MS|NC|ND|NE|NH|NJ|NM|NV|NY|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VA|VT|WA|WI|WV|WY|DC)\b')
NOT = re.compile(r"\b(internal|international|early stage|late stage|growth stage|stage manager|multi[- ]stage|(status|company|funding|investment|deal|entry|initial|seed|current) stage|stage (location|sector|year|status|of|focus|agnostic))\b", re.I)
EUROPE = re.compile(r"""\b(europe|emea|eu|remote|uk|u\.k\.|united kingdom|england|scotland|london|edinburgh|glasgow|manchester|birmingham|leeds|bristol|cambridge, (uk|united|england)|oxford|belfast|dublin|ireland|
italy|italia|milan|milano|rome|roma|turin|torino|bologna|florence|firenze|trieste|romania|românia|bucharest|bucure[sș]ti|bucuresti|cluj(-napoca)?|ia[sș]i|timi[sș]oara|bra[sș]ov|sibiu|
spain|españa|barcelona|madrid|valencia|bilbao|france|paris|lyon|germany|deutschland|frankfurt|berlin|munich|münchen|hamburg|d[uü]sseldorf|cologne|köln|stuttgart|netherlands|amsterdam|rotterdam|the hague|
switzerland|zurich|zürich|geneva|genève|baar|zug|lausanne|austria|vienna|wien|belgium|brussels|bruxelles|luxembourg|poland|warsaw|warszawa|krak[oó]w|wroc[lł]aw|czech\w*|prague|hungary|budapest|slovakia|bratislava|
portugal|lisbon|lisboa|porto|sweden|stockholm|denmark|copenhagen|aarhus|norway|oslo|finland|helsinki|greece|athens|bulgaria|sofia|serbia|belgrade|croatia|zagreb|estonia|tallinn|latvia|riga|lithuania|vilnius|cyprus|limassol|nicosia|malta|monaco|jersey|guernsey|gibraltar|dubai|abu dhabi|uae|united arab emirates|difc|adgm)\b""", re.I | re.X)
ELSEWHERE = re.compile(r"\b(usa|u\.s\.|united states|new york|chicago|boston|san francisco|houston|dallas|austin|atlanta|charlotte|miami|seattle|los angeles|philadelphia|denver|washington|stamford|greenwich|canada|toronto|montr[eé]al|vancouver|calgary|mexico|brazil|brasil|s[aã]o paulo|argentina|chile|colombia|bogot[aá]|tunis|tunisia|india|mumbai|bangalore|bengaluru|pune|hyderabad|chennai|gurugram|gurgaon|noida|delhi|china|shanghai|beijing|shenzhen|hong kong|singapore|japan|tokyo|korea|seoul|taiwan|taipei|australia|sydney|melbourne|malaysia|kuala lumpur|philippines|manila|indonesia|jakarta|thailand|bangkok|vietnam|saudi|riyadh|qatar|doha|israel|tel aviv|egypt|cairo|kenya|nairobi|nigeria|lagos|south africa|johannesburg|cape town|sri lanka|colombo|pakistan|bangladesh|morocco|casablanca|algeria|ivory coast|bermuda|cayman|peru|lima|new zealand|auckland|minneapolis|milwaukee|salt lake city|phoenix|tampa|jersey city|new jersey|connecticut|california|texas|florida|illinois|massachusetts)\b", re.I)

# ---------- polite HTTP ----------
_robots, _next, _lock, _hostlocks = {}, {}, threading.Lock(), {}
class Blocked(Exception): pass
class Busy(Exception): pass
_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

def _open(url, body=None, headers=None, timeout=25):
    h = {'User-Agent': UA, 'Accept': 'application/json, text/html, application/xml;q=0.9, */*;q=0.5', 'Accept-Language': 'en'}
    h.update(headers or {})
    if body is not None:
        h['Content-Type'] = 'application/json'; body = json.dumps(body).encode()
    with _opener.open(urllib.request.Request(url, data=body, headers=h), timeout=timeout) as r:
        return r.read(MAX_BYTES).decode('utf-8', 'ignore')

def _allowed(url):
    p = urlsplit(url); base = f'{p.scheme}://{p.netloc}'
    with _lock: rp = _robots.get(base)
    if rp is None:
        rp = urllib.robotparser.RobotFileParser()
        for last in (False, True):
            try: rp.parse(_open(base + '/robots.txt', timeout=20).splitlines()); break
            except urllib.error.HTTPError as e:
                # RFC 9309: a missing/forbidden robots file means no rules; 429/5xx means stay away for now
                if e.code != 429 and e.code < 500: rp.allow_all = True; break
                if last: raise Busy(f'site is busy (answered {e.code}), will try again next time')
                time.sleep(6)
            except (OSError, ValueError) as e:
                if last: raise Busy(f'site could not be reached ({str(e)[:60]})')
                time.sleep(2)
        rp.modified()
        with _lock: _robots[base] = rp
    return rp.can_fetch(UA, url)

def get(url, body=None, headers=None):
    host = urlsplit(url).netloc
    if host.endswith('.myworkdayjobs.com'): host = 'workday'      # about 100 firms share these servers: treat them as one site
    with _lock: hl = _hostlocks.setdefault(host, threading.Lock())
    with hl:                                   # one request at a time per site
        if not _allowed(url): raise Blocked('site rules (robots.txt) do not allow this page')
        for attempt in (0, 1):
            wait = _next.get(host, 0) - time.time()
            if wait > 0: time.sleep(wait)
            _next[host] = time.time() + GAP
            try: return _open(url, body, headers)
            except urllib.error.HTTPError as e:
                if e.code in (429, 503) and attempt == 0:
                    try: ra = float(e.headers.get('Retry-After') or 8)
                    except ValueError: ra = 8
                    if ra <= 60: time.sleep(ra); continue
                raise
def getj(*a, **k): return json.loads(get(*a, **k))

def text(s):
    s = html.unescape(s or '')
    s = re.sub(r'(?is)<(script|style|noscript|svg)\b.*?</\1>', ' ', s)
    s = re.sub(r'(?i)<(br|/p|/li|/div|/h\d)[^>]*>', '\n', s)
    s = html.unescape(re.sub(r'<[^>]+>', ' ', s))
    return re.sub(r'\s*\n\s*', '\n', re.sub(r'[ \t\xa0]+', ' ', s)).strip()

def J(title, loc, url, desc='', posted='', more=None, deadline='', firm=''):
    return dict(deadline=deadline or '', firm=firm, title=re.sub(r'\s+', ' ', html.unescape(title or '')).strip(), loc=re.sub(r'\s+', ' ', html.unescape(loc or '')).strip(' ,'), url=url, desc=desc, posted=posted or '', more=more)

MONTHS = {m: i for i, m in enumerate('jan feb mar apr may jun jul aug sep oct nov dec'.split(), 1)}
_M = r'(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?'
_D = re.compile(rf'(?P<y1>20\d\d)-(?P<m1>\d\d)-(?P<d1>\d\d)|(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?(?: of)? {_M.replace("(jan", "(?P<m2>jan")},? ?(?P<y2>20\d\d)?|{_M.replace("(jan", "(?P<m3>jan")} (?P<d3>\d{{1,2}})(?:st|nd|rd|th)?,? ?(?P<y3>20\d\d)?|(?P<d4>\d{{1,2}})[/.](?P<m4>\d{{1,2}})[/.](?P<y4>20\d\d)', re.I)
_CUE = re.compile(r'(application deadline|application clos(?:e|es|ing)(?: date)?|deadline (?:for|to) (?:apply|appl\w+|submi\w+)|closing date|applications? (?:will )?(?:close[sd]?|closing|must be (?:received|submitted))|apply (?:by|before|until)|submit (?:your )?(?:application|cv)[^.\n]{0,40}? (?:by|before)|deadline\s*:|candidature entro|scadenza)', re.I)
def find_deadline(t):
    """A closing date stated in the advert, right after words such as 'closing date'. Ignores dates over 150 days old."""
    today, past = date.today(), ''
    for c in _CUE.finditer(t or ''):
        m = _D.search(t[c.end():c.end() + 70])
        if not m: continue
        g = {k: v for k, v in m.groupdict().items() if v}; mo = next(v for k, v in g.items() if k[0] == 'm'); da = int(next(v for k, v in g.items() if k[0] == 'd')); y = next((int(v) for k, v in g.items() if k[0] == 'y'), None)
        mo = int(mo) if mo.isdigit() else MONTHS[mo[:3].lower()]
        try:
            d = date(y or today.year, mo, da)
            if not y and (today - d).days > 150: d = date(today.year + 1, mo, da)      # "4 January" read in December means next year
        except ValueError: continue
        if today <= d <= today + timedelta(365): return d.isoformat()
        if 0 < (today - d).days <= 150: past = d.isoformat()      # recently passed: the role is over
    return past
def ago(s):                             # Workday: "Posted Today", "Posted 3 Days Ago"; "30+" is left empty
    s = (s or '').lower(); n = 0 if 'today' in s else 1 if 'yesterday' in s else next((int(x) for x in re.findall(r'(\d+) days? ago', s)), None)
    return '' if n is None else (date.today() - timedelta(n)).isoformat()

def wanted(j):
    t = NOT.sub(' ', j['title'])
    if not TITLE.search(t): return False
    where = j['loc'] + ' ' + j['title']
    if re.search(r'London, (ON|Ontario|KY|OH)\b|, CAN\b', where): return False      # the other Londons
    if EUROPE.search(where): return True
    return not (ELSEWHERE.search(where) or US_STATE.search(where))          # unknown place: keep, Claude decides

# ---------- one reader per job system: returns (jobs, complete?) ----------
def greenhouse(b):
    d = getj(f'https://boards-api.greenhouse.io/v1/boards/{b}/jobs')
    def more(i): return lambda: text(html.unescape(getj(f'https://boards-api.greenhouse.io/v1/boards/{b}/jobs/{i}').get('content', '')))
    return [J(x['title'], (x.get('location') or {}).get('name'), x['absolute_url'], posted=(x.get('first_published') or '')[:10], more=more(x['id'])) for x in d['jobs']]

def lever(b):
    host = 'api.lever.co'
    if b.startswith('eu:'): host, b = 'api.eu.lever.co', b[3:]
    return [J(x['text'], ', '.join((x.get('categories') or {}).get('allLocations') or [(x.get('categories') or {}).get('location') or '']), x['hostedUrl'], (x.get('descriptionPlain') or '') + '\n' + '\n'.join(text(l.get('text', '') + ' ' + l.get('content', '')) for l in x.get('lists', []))) for x in getj(f'https://{host}/v0/postings/{b}?mode=json')]

def ashby(b):
    d = getj(f'https://api.ashbyhq.com/posting-api/job-board/{quote(b)}')
    return [J(x['title'], ', '.join([x.get('location') or ''] + [s.get('location', '') for s in x.get('secondaryLocations') or []]), x['jobUrl'], x.get('descriptionPlain') or text(x.get('descriptionHtml')), (x.get('publishedAt') or '')[:10]) for x in d['jobs'] if x.get('isListed', True)]

def workable(b):
    d = getj(f'https://apply.workable.com/api/v1/widget/accounts/{b}?details=true')
    return [J(x['title'], ', '.join(filter(None, [x.get('city'), x.get('country')])), x['url'], text(x.get('description')), x.get('published_on')) for x in d['jobs']]

def workday(b):
    t, wd, s = b.split('/'); host = f'https://{t}.{wd}.myworkdayjobs.com'; api = f'{host}/wday/cxs/{t}/{s}'
    seen = {}
    for q in ('intern', 'internship', 'off-cycle', 'summer analyst', 'intern London', 'intern Milan'):
        off = 0
        while off < 200:
            d = getj(f'{api}/jobs', {'appliedFacets': {}, 'limit': 20, 'offset': off, 'searchText': q})
            ps = d.get('jobPostings') or []
            hits = 0
            for p in ps:
                if not p.get('externalPath'): continue
                path = p['externalPath']
                loc = p.get('locationsText') or ''
                if re.match(r'\d+ Locations', loc): loc = ''      # several places: check in the details
                if path not in seen and wanted(dict(title=p.get('title') or '', loc=loc)): hits += 1     # stop once a page has nothing new for us
                def more(path=path):
                    i = getj(api + path)['jobPostingInfo']
                    end = f"\nApplication deadline: {i['endDate']}" if i.get('endDate') else ''
                    return dict(posted=i.get('startDate') or '', deadline=(i.get('endDate') or '')[:10], desc=text(i.get('jobDescription')) + end, loc='; '.join([i.get('location') or ''] + (i.get('additionalLocations') or [])))
                seen[path] = J(p.get('title'), loc or path.split('/')[2].replace('-', ' ') if not loc else loc, f'{host}/{s}{path}', posted=ago(p.get('postedOn')), more=more)
            off += 20
            if len(ps) < 20 or hits == 0: break
    return list(seen.values())

def oracle(b):
    host, site = b.split('/')
    out, off = [], 0
    while off < 200:
        d = getj(f'https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true&expand=requisitionList.secondaryLocations&finder=findReqs;siteNumber={site},keyword=intern,limit=50,offset={off}')['items'][0]
        L = d.get('requisitionList') or []
        for x in L:
            locs = '; '.join([x.get('PrimaryLocation') or ''] + [s.get('Name', '') for s in x.get('secondaryLocations') or []])
            i = x['Id']
            def more(i=i):
                r = getj(f'https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails?onlyData=true&expand=all&finder=ById;Id=%22{i}%22,siteNumber={site}')['items'][0]
                return text(' \n'.join(str(r.get(k) or '') for k in ('ExternalDescriptionStr', 'ExternalResponsibilitiesStr', 'ExternalQualificationsStr')))
            out.append(J(x['Title'], locs, f'https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{i}', posted=x.get('PostedDate'), more=more))
        off += 50
        if len(L) < 50: break
    return out

def successfactors(b):
    base = 'https://' + b.rstrip('/'); out = {}
    for q in ('intern', 'internship', 'stage'):
        t = get(f'{base}/search/?q={q}&sortColumn=referencedate&sortDirection=desc')
        rows = re.findall(r'(?s)<tr class="data-row.*?</tr>', t) or re.findall(r'(?s)<li class="job-tile.*?</li>', t)
        for r in rows:
            m = re.search(r'(?s)<a[^>]*href="([^"]+)"[^>]*class="[^"]*jobTitle-link[^"]*"[^>]*>(.*?)</a>|<a[^>]*class="[^"]*jobTitle-link[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', r)
            if not m: continue
            u, ti = (m[1], m[2]) if m[1] else (m[3], m[4])
            l = re.search(r'(?s)class="jobLocation[^"]*"[^>]*>(.*?)</span>', r)
            u = urljoin(base + '/', html.unescape(u))
            out[u] = J(text(ti), text(l[1]) if l else '', u, more=lambda u=u: page_text(u))
    return list(out.values())

def smartrecruiters(b):              # the public pages, because the data feed asks robots to stay out
    out = {}
    t = get(f'https://careers.smartrecruiters.com/{b}?search=intern')
    for blk in re.split(r'(?=<h3[^>]*class="[^"]*opening-title)|(?=<section)', t):
        loc = re.search(r'(?s)<h3[^>]*>(.*?)</h3>', blk)
        for u, ti in re.findall(r'(?s)<a[^>]+href="(https://jobs\.smartrecruiters\.com/[^"]+)"[^>]*>(.*?)</a>', blk):
            h4 = re.search(r'(?s)<h4[^>]*>(.*?)</h4>', ti)
            out[u] = J(text(h4[1] if h4 else ti), text(loc[1]) if loc else '', u, more=lambda u=u: page_text(u))
    return list(out.values())

def breezy(b):
    return [J(x['name'], ', '.join(filter(None, [(x.get('location') or {}).get('name'), ((x.get('location') or {}).get('country') or {}).get('name')])), x['url'], posted=(x.get('published_date') or '')[:10], more=lambda u=x['url']: page_text(u)) for x in getj(f'https://{b}.breezy.hr/json')]
def pinpoint(b):
    return [J(x['title'], (x.get('location') or {}).get('name'), x['url'], text(' '.join(str(x.get(k) or '') for k in ('description', 'key_responsibilities', 'skills_knowledge_expertise'))) + (f"\nApplication deadline: {x['deadline_at']}" if x.get('deadline_at') else '')) for x in getj(f'https://{b}.pinpointhq.com/postings.json')['data']]
def recruitee(b):
    return [J(x['title'], x.get('location'), x['careers_url'], text((x.get('description') or '') + (x.get('requirements') or '')), (x.get('published_at') or '')[:10]) for x in getj(f'https://{b}.recruitee.com/api/offers/')['offers']]
def _xml(s):
    if re.search(r'<!(DOCTYPE|ENTITY)', s, re.I): raise ValueError('unexpected XML')
    return ET.fromstring(s)
def teamtailor(b):
    out = []
    for i in _xml(get(f'https://{b}.teamtailor.com/jobs.rss')).iter('item'):
        loc = ', '.join(e.text or '' for e in i.iter() if e.tag.split('}')[-1] in ('city', 'country'))
        out.append(J(i.findtext('title'), loc, i.findtext('link'), text(i.findtext('description'))))
    return out
def personio(b):
    out = []
    for p in _xml(get(f'https://{b}.jobs.personio.de/xml?language=en')).iter('position'):
        out.append(J(p.findtext('name'), p.findtext('office'), f"https://{b}.jobs.personio.de/job/{p.findtext('id')}", text(' '.join(e.text or '' for e in p.iter('value')))))
    return out

def talnet(b):
    host, brand = b.split('/'); t = get(f'https://{host}/vx/lang-en-GB/mobile-0/{brand}/candidate/jobboard/vacancy/1/adv/')
    out = {}
    for u, ti in re.findall(r'(?s)<a[^>]+href="(https://[^"]+/opp/[^"]+)"[^>]*>(.*?)</a>', t):
        if text(ti): out[re.sub(r'\?.*', '', u)] = J(text(ti), '', html.unescape(u), more=lambda u=u: page_text(html.unescape(u)))
    return list(out.values())

def goldman(b):
    q = '''query GetRoles($searchQueryInput: RoleSearchQueryInput!) { roleSearch(searchQueryInput: $searchQueryInput) { totalCount items { roleId corporateTitle jobTitle jobFunction locations { primary state country city } externalSource { sourceId } } } }'''
    out, n = [], 0
    while n < 15:
        d = getj('https://api-higher.gs.com/gateway/api/v1/graphql', {'operationName': 'GetRoles', 'query': q, 'variables': {'searchQueryInput': {'page': {'pageSize': 50, 'pageNumber': n}, 'sort': {'sortStrategy': 'RELEVANCE', 'sortOrder': 'DESC'}, 'filters': [], 'experiences': ['CAMPUS'], 'searchTerm': ''}}})
        if d.get('errors'): raise ValueError(str(d['errors'])[:150])
        it = d['data']['roleSearch']['items']
        for x in it:
            u = f"https://higher.gs.com/roles/{x['externalSource']['sourceId']}"
            out.append(J(x['jobTitle'], '; '.join(f"{l.get('city') or ''}, {l.get('country') or ''}" for l in x['locations'] or []), u, more=lambda u=u: page_text(u)))
        n += 1
        if len(it) < 50: break
    return out

def page_text(u):
    t = get(u); ld = re.findall(r'(?s)<script[^>]+application/ld\+json[^>]*>(.*?)</script>', t)
    for x in ld:
        try: d = json.loads(x)
        except ValueError: continue
        for o in (d if isinstance(d, list) else d.get('@graph', [d]) if isinstance(d, dict) else []):
            if isinstance(o, dict) and o.get('@type') == 'JobPosting':
                end = f"\nApplication deadline: {o['validThrough']}" if o.get('validThrough') else ''
                return text(o.get('description')) + end
    m = re.search(r'(?is)<main\b.*?</main>', t)
    return text(m[0] if m else t)

def page(b):                          # a firm's own careers page: any link that looks like an internship
    out = {}
    urls = b.split(' ')
    err, good = None, 0
    for base in urls:
        try: t = get(base); good += 1
        except (Blocked, Busy, OSError) as x: err = x; continue      # one dead link must not hide the firm's other pages
        for u, x in re.findall(r'(?s)<a\b[^>]*?href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', t):
            ti = re.sub(r'\s+', ' ', text(x)); u = urljoin(base, html.unescape(u)).split('#')[0]
            if len(ti.split()) < 4:          # links that only say "Learn more" or "Apply": use the address instead
                slug = urlsplit(u).path.rstrip('/').rsplit('/', 1)[-1]
                if len(re.findall(r'[a-z]{2,}', slug, re.I)) >= 3: ti = re.sub(r'\.\w{3,4}$', '', slug).replace('-', ' ').replace('_', ' ').strip().capitalize()
            if re.search(r'(facebook|linkedin|twitter|x|xing|whatsapp|youtube|instagram)\.com/', u): continue
            if not (8 <= len(ti) <= 220) or not u.startswith('http') or u in urls: continue
            if TITLE.search(NOT.sub(' ', ti)) and len(ti.split()) >= 3: out[u] = J(ti[:160], '', u, more=lambda u=u: page_text(u))
    if not good: raise err
    return list(out.values())

def ejobs(b):
    out = {}
    for c in ('bucuresti', 'cluj-napoca', 'iasi'):
        t = get(f'https://www.ejobs.ro/locuri-de-munca/{c}/internship')
        for u, x in re.findall(r'(?s)<a\b[^>]*href="(/user/locuri-de-munca/[^"]+/\d+)"[^>]*>(.*?)</a>', t):
            if text(x): out[u] = J(text(x), c + ', Romania', 'https://www.ejobs.ro' + u, more=lambda u=u: page_text('https://www.ejobs.ro' + u))
    return list(out.values())

def firm_name(n):
    names = {re.sub(r'[^a-z0-9]', '', f.lower()): f for f in json.load(open(os.path.join(HERE, 'firms.json')))}
    n = re.sub(r', (LLP|LLC|Inc\.?|Ltd\.?)$', '', n).strip()
    return names.get(re.sub(r'[^a-z0-9]', '', n.lower())) or n

def listed(url, meta):                  # a role found on someone else's list: read the employer's own page for the details
    def more():
        try: d = page_text(url)
        except Exception: d = ''
        return meta + ('\n\nEmployer page:\n' + d if len(d) > 400 else '\n(The employer page could not be read automatically.)')
    return more

def veleta(b):                          # veletafinance.com, free to use with a link back
    out, today = [], date.today().isoformat()
    for x in getj('https://veletafinance.com/data/internships.json')['programmes']:
        cl = (x.get('closes') or '')[:10]
        if x['status'] != 'Open' or x['type'] != 'Summer internship' or (cl and cl < today): continue
        t = x['programme'] if TITLE.search(x['programme']) else x['programme'] + ' (summer internship)'
        out.append(J(t, 'UK (see advert)', x['apply_link'], posted=(x.get('opens') or '')[:10], deadline=cl, firm=firm_name(x['firm']), more=listed(x['apply_link'], f"Listed on Veleta Finance as an open UK summer internship 2027. Sector: {x['sector']}. Reserved for: {x.get('eligibility') or 'nobody in particular'}.")))
    return out

def quantlist(b):                       # GitHub list of quant internships; can be weeks old, so the employer page must still answer
    t = get('https://raw.githubusercontent.com/jordan-belfort-ai/Quant-Internships-2027/HEAD/README.md')
    t = t.split('## Internships', 1)[1].split('## New grad', 1)[0]; upd = '; the list may be several weeks old'
    out = []
    for f, ti, u, loc, posted in re.findall(r'(?m)^\| ([^|]+) \| (?:🆕 )?\[((?:\\\||[^\]])+)\]\((https?://[^)\s]+)\) \| ([^|]*)\|[^|]*\| ([\d-]*)', t):
        if not EUROPE.search(loc): continue
        if not TITLE.search(ti): ti += ' internship'
        out.append(J(ti.replace('\\|', '|'), loc, u, posted=posted, firm=firm_name(f), more=listed(u, f'Listed on a public GitHub list of quant internships, posted {posted}{upd}.')))
    return out

def trackr(b):                         # public tracker of finance programmes, with opening and closing dates
    out, today = [], date.today().isoformat()
    names = {re.sub(r'[^a-z0-9]', '', f.lower()): f for f in json.load(open(os.path.join(HERE, 'firms.json')))}
    for ty in ('summer-internships', 'off-cycle-internships', 'industrial-placements'):
        for x in getj(f'https://api.the-trackr.com/programmes?region=UK&industry=Finance&season=2027&type={ty}')['programmes']:
            op, cl = (x.get('openingDate') or '')[:10], (x.get('closingDate') or '')[:10]
            if not op or op > today or (cl and cl < today) or not x.get('url'): continue
            co = x.get('company') or {}; firm = co.get('name') or x['companyId']
            firm = names.get(re.sub(r'[^a-z0-9]', '', firm.lower())) or names.get(x['companyId'].replace('-', '')) or firm
            url = re.sub(r'[?&]$', '', re.sub(r'(?<=[?&])(utm_\w+|gh_src|src|source)=[^&#]*&?', '', x['url']))
            meta = f"Listed on Trackr as: {ty.replace('-', ' ')} 2027, UK finance.\nDivisions: {', '.join(x.get('divisions') or [])}\nEligibility: {x.get('eligibility') or 'not stated'}\nRolling: {x.get('rolling')}\nStage reached by others: {x.get('currentStage') or 'unknown'}\nNotes: {x.get('notes') or '-'}"
            def more(url=url, meta=meta):
                try: d = page_text(url)
                except Exception: d = ''
                return meta + ('\n\nEmployer page:\n' + d if len(d) > 400 else '\n(The employer page could not be read automatically.)')
            j = J(x['name'], '; '.join(str(l) for l in x.get('locations') or []) or 'UK (see advert)', url, posted=op, more=more, deadline=cl, firm=firm)
            if not TITLE.search(j['title']): j['title'] += f" ({ty.replace('-', ' ').rstrip('s')} 2027)"
            out.append(j)
    return out

READERS = {f.__name__: f for f in (greenhouse, lever, ashby, workable, workday, oracle, successfactors, smartrecruiters, breezy, pinpoint, recruitee, teamtailor, personio, talnet, goldman, page, ejobs, trackr, veleta, quantlist)}
LISTS = ('trackr', 'veleta', 'quantlist')

# ---------- storage ----------
def db():
    os.makedirs(DATA, mode=0o700, exist_ok=True)
    c = sqlite3.connect(os.path.join(DATA, 'jobs.db'), timeout=30); c.row_factory = sqlite3.Row
    c.executescript('''PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, firm TEXT, title TEXT, loc TEXT, url TEXT, board TEXT, descr TEXT, posted TEXT,
      first_seen TEXT, last_seen TEXT, missed INTEGER DEFAULT 0, open INTEGER DEFAULT 1,
      ranked INTEGER DEFAULT 0, tries INTEGER DEFAULT 0, score INTEGER, why TEXT, watch TEXT, deadline TEXT, kind TEXT, starts TEXT, city TEXT, visa TEXT,
      state TEXT DEFAULT '', sent TEXT, cat TEXT);
    CREATE TABLE IF NOT EXISTS boards(board TEXT PRIMARY KEY, firm TEXT, ok INTEGER, found INTEGER, total INTEGER, note TEXT, checked TEXT);
    CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);''')
    if 'cat' not in {r[1] for r in c.execute('PRAGMA table_info(jobs)')}: c.execute('ALTER TABLE jobs ADD COLUMN cat TEXT')
    return c

def jid(firm, url): return hashlib.sha256(f"{firm}|{re.sub(r'[?#].*$', '', url) if 'gh_jid' not in url else url}".encode()).hexdigest()[:16]

CATS = [('Quant', r'quant|algorithm|systematic|machine learning research'), ('Private equity & VC', r'private equity|buy-?out|growth equity|venture|secondaries|private credit|private debt|direct lending|infrastructure (invest|intern|equity)|private markets|real estate|expansion intern'),
  ('Investment banking', r'investment bank|m\s?&\s?a\b|mergers|leveraged|capital markets|\b(ecm|dcm|ibd?|fig)\b|corporate finance|restructuring|global advisory|debt advisory|global banking|(?<!private )(?<!retail )\bbanking\b|financial sponsors'), ('Trading & markets', r'trad(ing|er)|sales (and|&) trading|global markets|\bmarkets\b|commodit|derivativ|structuring|equity sales|cross asset|\bfx\b|liquidity|market mak|\bficc\b|\bequities\b'),
  ('Crypto & digital assets', r'crypto|digital asset|blockchain|defi|web3|stablecoin|token'), ('Tech & data', r'software|engineer|developer|data scien|machine learning|\bit\b|cyber|devops|frontend|backend|full[- ]stack|\bai\b|data analy|cloud|technology'),
  ('Asset & wealth management', r'asset manag|investment manag|portfolio|wealth|private bank|equity research|fund|investment (analyst|research|intern)|gestion priv|global investment research'), ('Consulting', r'consult|strategy|associate consultant|advisory|transaction|valuation'),
  ('Risk, treasury & finance', r'risk|treasury|finance|financial|audit|accounting|\btax\b|controlling|compliance|actuar|credit'), ('Product, ops & business', r'product|operations|business|commercial|growth|partnership|sales|marketing|customer|founder|hr\b|human resources|recruit|people|legal')]
CATS = [(n, re.compile(p, re.I)) for n, p in CATS]
CRYPTO = {'Hercle', 'Wintermute', 'Keyrock', 'Flowdesk', 'B2C2', 'FalconX', 'GSR', 'Binance', 'Bybit', 'OKX', 'Crypto.com', 'Bitpanda', 'BVNK', 'Fireblocks', 'Kraken', 'Bitvavo', 'Galaxy', 'Coinbase', 'Ripple', 'Circle', 'Anchorage Digital', 'Copper', 'Wincent', 'Amber Group'}
def guess_cat(title, firm=''):          # first guess from the title; Claude corrects it when it reads the advert
    c = next((n for n, p in CATS if p.search(title)), 'Other')
    return 'Crypto & digital assets' if firm in CRYPTO and c in ('Quant', 'Trading & markets', 'Other', 'Risk, treasury & finance') else c

OFF = re.compile(r"\b(ph\.?d|doctoral|master'?s|mba|data scien\w*|machine learning|software|engineer\w*|developer|working student|werkstudent\w*)\b", re.I)
HOME = re.compile(r'london|milan|bucharest|bucure|cluj|ia[sș]i|barcelona|madrid|lisb|amsterdam|berlin|dubai|abu dhabi', re.I)
def first_look(title): return not OFF.search(title or '')
def good_first(j):                      # worth Claude's time: a finance category, a realistic title, and one of the chosen cities
    return first_look(j['title']) and (j['cat'] or 'Other') not in ('Tech & data', 'Product, ops & business', 'Other') and bool(HOME.search(f"{j['loc']} {j['title']}"))

def sig(j):
    nums = set(re.findall(r'\d{5,}', j['url'])); w = set(re.findall(r'[a-z]{3,}', j['title'].lower())) - {'intern', 'internship', 'internships', 'summer', 'london', 'programme', 'program', 'the', 'and', 'analyst', 'off', 'cycle'}
    return nums, w
def same(a, b): return bool(a[0] & b[0]) or (len(a[1] & b[1]) >= 2 and len(a[1] & b[1]) >= 0.8 * max(len(a[1]), len(b[1])))

def read_board(e, known, have=None):
    firm, kind, ref = e['firm'], e['type'], e['ref']
    try:
        jobs = READERS[kind](ref); keep = []; stop = time.time() + 240      # other people's lists: at most 4 minutes of detail pages
        for j in jobs:
            if not wanted(j): continue
            j['firm'] = j['firm'] or firm; j['id'] = jid(j['firm'], j['url'])
            if kind in LISTS and j['more'] and (time.time() > stop or any(same(sig(j), o) for _, o in (have or {}).get(j['firm'], []))):
                j['desc'] = f'(Listed on {kind}; employer page not read yet.)'; j['more'] = None
            if j['id'] not in known and j['more']:
                try:
                    m = j['more']()
                    if isinstance(m, dict): j['desc'], j['loc'] = m['desc'], m['loc'] or j['loc']; j['posted'] = m.get('posted') or j['posted']; j['deadline'] = j['deadline'] or m.get('deadline') or ''
                    else: j['desc'] = m
                except Exception as x: j['desc'] = j['desc'] or f'(details could not be read: {x})'
                if not wanted(j): continue
            j['more'] = None; keep.append(j)
        return e, keep, len(jobs), None
    except (Blocked, Busy) as x: return e, [], 0, str(x)
    except urllib.error.HTTPError as x: return e, [], 0, f'site answered {x.code}'
    except Exception as x: return e, [], 0, f'{type(x).__name__}: {str(x)[:120]}'

def seed(c, today):
    """Roles from the 26 Dec 2026 report: already seen, so never announced as new. Rechecked daily until they close."""
    p = os.path.join(HERE, 'seed.json')
    if not os.path.exists(p): return
    keys = lambda u: set(re.findall(r'\d{5,}|[0-9a-f]{14,}', u)) or {urlsplit(u).path.rstrip('/').rsplit('/', 1)[-1]}
    first = not c.execute("SELECT 1 FROM meta WHERE k='seeded'").fetchone()
    rows = c.execute("SELECT id,firm,url FROM jobs WHERE board!='seed'").fetchall(); idx = {}
    for r in rows:
        for k in keys(r['url']): idx.setdefault((r['firm'], k), r['id'])
    for x in json.load(open(p)):
        i = jid(x['firm'], x['url'] + '#' + x['title']); twin = next((idx[x['firm'], k] for k in keys(x['url']) if (x['firm'], k) in idx), None)
        if twin:
            if i != twin: c.execute("DELETE FROM jobs WHERE id=? AND board='seed' AND state=''", (i,))      # same address = same id: that one is the role itself
            if first: c.execute("UPDATE jobs SET sent=COALESCE(sent,?), deadline=CASE WHEN COALESCE(deadline,'')='' THEN ? ELSE deadline END, descr=? || descr WHERE id=? AND descr NOT LIKE 'Notes from an earlier check%'", (today, x['deadline'], f"Notes from an earlier check on 26 Dec 2026: {x['note']}\n\n", twin))
            continue
        old = c.execute('SELECT open FROM jobs WHERE id=?', (i,)).fetchone()
        if bool(first) == bool(old) or (old and not old['open']): continue      # first time: only add; later: only recheck open ones
        body, gone = '', False
        try: body = page_text(x['url'])
        except urllib.error.HTTPError as e: gone = e.code in (404, 410)
        except Exception: pass
        if old: c.execute('UPDATE jobs SET last_seen=?, missed=CASE WHEN ? THEN missed+1 ELSE 0 END, open=CASE WHEN ? AND missed>=1 THEN 0 ELSE 1 END WHERE id=?', (today, gone, gone, i)); c.commit(); continue
        d = f"Notes from an earlier check on 26 Dec 2026: {x['note']}\n" + ('The page now answers "not found", so the role may be closed.' if gone else 'Employer page today:\n' + body if len(body) > 300 else '(The employer page could not be read automatically today.)')
        c.execute('INSERT INTO jobs(id,firm,title,loc,url,board,descr,first_seen,last_seen,missed,deadline,sent,cat) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)', (i, x['firm'], x['title'], x['loc'], x['url'], 'seed', d[:9000], today, today, int(gone), x['deadline'], today, guess_cat(x['title'], x['firm']))); c.commit()
    c.execute("INSERT OR IGNORE INTO meta VALUES('seeded',?)", (today,)); c.commit()

def merge_twins(c):
    """One advert found twice (same address and title) is shown once: keep the decided, noted, scored copy, then the firm's own."""
    groups = {}; n = 0
    for r in c.execute('SELECT id,url,title,board,state,ranked,sent,descr FROM jobs WHERE open=1').fetchall():
        u = r['url'].lower(); u = u if 'gh_jid' in u else re.sub(r'[?#].*$', '', u).rstrip('/')
        groups.setdefault((u, re.sub(r'\W+', ' ', r['title'].lower()).strip()), []).append(r)
    for g in groups.values():
        if len(g) < 2: continue
        g.sort(key=lambda r: (not r['state'], not (r['descr'] or '').startswith('Notes from an earlier check'), not r['ranked'], r['board'].split(':')[0] in LISTS))
        sent = next((r['sent'] for r in g if r['sent']), None)
        if sent: c.execute('UPDATE jobs SET sent=COALESCE(sent,?) WHERE id=?', (sent, g[0]['id']))
        for r in g[1:]:
            if not r['state']: c.execute('UPDATE jobs SET open=0 WHERE id=?', (r['id'],)); n += 1
    c.commit(); return n

def main(only=None):
    boards = json.load(open(os.path.join(HERE, 'boards.json')))
    if only and only != {'resume'}: boards = [b for b in boards if b['firm'].lower() in only or b['type'] in only]
    c = db(); today = date.today().isoformat(); resume = only == {'resume'}
    if resume: only = None; done = {r[0] for r in c.execute('SELECT board FROM boards WHERE ok=1 AND checked=?', (today,))}; boards = [b for b in boards if f"{b['type']}:{b['ref']}|{b['firm']}" not in done]
    t0 = time.time(); new = 0; bad = 0
    known = {r[0] for r in c.execute('SELECT id FROM jobs')}
    have = {}                              # firm -> [(url number, title words)] so Trackr does not repeat a role read from the firm itself
    for r in c.execute('SELECT id,firm,title,url FROM jobs'): have.setdefault(r['firm'], []).append((r['id'], sig(r)))
    with ThreadPoolExecutor(10) as ex, ThreadPoolExecutor(2) as slow:      # Workday firms share servers, so they get their own slow lane
        busy = []
        def results():
            first = [b for b in boards if b['type'] not in LISTS]
            for f in as_completed([(slow if b['type'] == 'workday' else ex).submit(read_board, b, known) for b in first]):
                r = f.result()
                if r[3] and 'site is busy' in r[3]: busy.append(r[0])
                else: yield r
            for b in [b for b in first if b in busy]: time.sleep(5); yield read_board(b, known)      # one calm second try
            for b in boards:
                if b['type'] in LISTS: yield read_board(b, known, have)       # last, so it only adds what the firms' own pages did not show
        for e, jobs, total, err in results():
            key = e['type'] + ':' + e['ref'] + '|' + e['firm']
            c.execute('INSERT INTO boards VALUES(?,?,?,?,?,?,?) ON CONFLICT(board) DO UPDATE SET ok=excluded.ok,found=excluded.found,total=excluded.total,note=excluded.note,checked=excluded.checked', (key, e['firm'], int(not err), len(jobs), total, err or '', today))
            if err: bad += 1; print('  !', e['firm'], e['type'], err, file=sys.stderr); c.commit(); continue
            ids = []
            for j in jobs:
                ids.append(j['id']); s = sig(j)
                if e['type'] in LISTS and j['id'] not in known:
                    twin = next((i for i, o in have.get(j['firm'], []) if same(s, o)), None)
                    if twin:
                        if j['deadline']: c.execute("UPDATE jobs SET deadline=? WHERE id=? AND COALESCE(deadline,'')=''", (j['deadline'], twin))
                        continue
                if j['id'] in known:
                    c.execute("UPDATE jobs SET last_seen=?,missed=0,open=1,posted=COALESCE(NULLIF(posted,''),?),deadline=COALESCE(NULLIF(?,''),deadline) WHERE id=?", (today, j['posted'], j['deadline'], j['id']))
                else:
                    known.add(j['id']); new += 1; have.setdefault(j['firm'], []).append((j['id'], s))
                    c.execute('INSERT INTO jobs(id,firm,title,loc,url,board,descr,posted,first_seen,last_seen,deadline,cat) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)', (j['id'], j['firm'], j['title'], j['loc'], j['url'], key, j['desc'][:9000], j['posted'], today, today, j['deadline'], guess_cat(j['title'], j['firm'])))
            # a role is only marked closed after its board was read fine twice without it
            q = ','.join('?' * len(ids))
            c.execute(f'UPDATE jobs SET missed=missed+1 WHERE board=? AND open=1 AND id NOT IN ({q})', (key, *ids))
            c.execute('UPDATE jobs SET open=0 WHERE board=? AND missed>=2', (key,)); c.commit()
    for r in c.execute('SELECT id,title,firm FROM jobs WHERE cat IS NULL').fetchall(): c.execute('UPDATE jobs SET cat=? WHERE id=?', (guess_cat(r['title'], r['firm']), r['id']))
    for r in c.execute("SELECT id,descr FROM jobs WHERE open=1 AND COALESCE(deadline,'')=''").fetchall():
        d = find_deadline(r['descr'])
        if d: c.execute('UPDATE jobs SET deadline=? WHERE id=?', (d, r['id']))
    for r in c.execute("SELECT id,title,loc FROM jobs WHERE board!='seed' AND state=''").fetchall():      # drop roles the current rules would not collect
        if not wanted(dict(title=r['title'], loc=r['loc'] or '')) : c.execute('DELETE FROM jobs WHERE id=?', (r['id'],))
    if not only: seed(c, today)
    merge_twins(c)
    c.execute("INSERT OR REPLACE INTO meta VALUES('collected',?)", (time.strftime('%Y-%m-%d %H:%M'),)); c.commit()
    print(f'boards {len(boards)}, not readable {bad}, new roles {new}, {round(time.time()-t0)}s')

if __name__ == '__main__': main({a.lower() for a in sys.argv[1:]} or None)
