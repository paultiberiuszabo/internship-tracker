"""Polite web access: says who it is, obeys robots.txt and waits between requests to the same site.

What happens in get(), in order:
  1. wait for our turn, so each site gets only one request at a time
  2. ask the site's robots.txt whether we may read the page
  3. leave a gap since the last request, then fetch (trying once more if the site says "slow down")
"""

import html
import http.cookiejar
import json
import re
import threading
import time
import urllib.error
import urllib.request
import urllib.robotparser
from urllib.parse import quote, urlsplit

UA = "internship-tracker/0.1 (personal use)"
GAP = 0.6  # seconds between requests to the same site
WORKDAY_GAP = 2.5  # Workday says "too busy" after about 25 quick requests, so go slowly there
MAX_BYTES = 45_000_000  # never read more than this from one page

PAGE_TIMEOUT = 25  # seconds
ROBOTS_TIMEOUT = 20
ROBOTS_BUSY_WAIT = 6  # seconds before the second try when a site says it is busy
ROBOTS_ERROR_WAIT = 2  # seconds before the second try when a site cannot be reached
DEFAULT_RETRY_WAIT = 8  # used when the site does not say how long to wait
LONGEST_RETRY_WAIT = 60  # if a site asks for longer than this, give up for now

_robots = {}  # site -> its robots.txt rules
_next = {}  # site -> the earliest time we may ask it again
_lock = threading.Lock()  # protects the two shared tables, because several threads fetch at once
_hostlocks = {}  # site -> a lock that lets only one thread talk to that site


class Blocked(Exception):
    """The site's rules do not allow reading this page."""


class Busy(Exception):
    """The site cannot answer now; try again another time."""


# Keeps cookies between requests, as some job sites need them
_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def _open(url, body=None, headers=None, timeout=PAGE_TIMEOUT):
    """Send one request and return the answer as text. A body turns it into a JSON POST."""
    all_headers = {
        "User-Agent": UA,
        "Accept": "application/json, text/html, application/xml;q=0.9, */*;q=0.5",
        "Accept-Language": "en",
    }
    all_headers.update(headers or {})
    if body is not None:
        all_headers["Content-Type"] = "application/json"
        body = json.dumps(body).encode()
    url = quote(url, safe="%/:=&?~#+!$,;'@()*[]|")  # letters such as "é" need another spelling in addresses
    request = urllib.request.Request(url, data=body, headers=all_headers)
    with _opener.open(request, timeout=timeout) as response:
        return response.read(MAX_BYTES).decode("utf-8", "ignore")


def _shared_site(host):
    """Many firms share the same few Workday servers (wd1, wd3, ...): treat each server as one site."""
    server = re.search(r"\.(wd\d+)\.myworkdayjobs\.com$", host)
    return "workday " + server[1] if server else host


def _load_robots(base):
    """Download and read a site's robots.txt, trying twice before giving up."""
    robots = urllib.robotparser.RobotFileParser()
    for last_try in (False, True):
        _wait_for_turn(_shared_site(urlsplit(base).netloc))
        try:
            robots.parse(_open(base + "/robots.txt", timeout=ROBOTS_TIMEOUT).splitlines())
            break
        except urllib.error.HTTPError as error:
            # RFC 9309: a missing/forbidden robots file means no rules; 429/5xx means stay away for now
            if error.code != 429 and error.code < 500:
                robots.allow_all = True
                break
            if last_try:
                raise Busy(f"site is busy (answered {error.code}), will try again next time")
            time.sleep(ROBOTS_BUSY_WAIT)
        except (OSError, ValueError) as error:
            if last_try:
                raise Busy(f"site could not be reached ({str(error)[:60]})")
            time.sleep(ROBOTS_ERROR_WAIT)
    robots.modified()  # mark the rules as read
    return robots


def _allowed(url):
    """May we read this address? Each site's robots.txt is downloaded only once per run."""
    parts = urlsplit(url)
    base = f"{parts.scheme}://{parts.netloc}"
    with _lock:
        robots = _robots.get(base)
    if robots is None:
        robots = _load_robots(base)
        with _lock:
            _robots[base] = robots
    return robots.can_fetch(UA, url)


def may_read(url):
    """The same check for browser.py, taking turns with the other requests to this site."""
    site = _shared_site(urlsplit(url).netloc)
    with _lock:
        site_lock = _hostlocks.setdefault(site, threading.Lock())
    with site_lock:
        allowed = _allowed(url)
        _wait_for_turn(site)
    return allowed


def _wait_for_turn(site):
    """Sleep until the gap since the last request to this site has passed."""
    wait = _next.get(site, 0) - time.time()
    if wait > 0:
        time.sleep(wait)
    _next[site] = time.time() + (WORKDAY_GAP if site.startswith("workday ") else GAP)


def _retry_wait(error):
    """How many seconds the site asks us to wait."""
    try:
        return float(error.headers.get("Retry-After") or DEFAULT_RETRY_WAIT)
    except ValueError:  # some sites send a date instead of a number
        return DEFAULT_RETRY_WAIT


def get(url, body=None, headers=None):
    """Politely fetch a page and return it as text."""
    site = _shared_site(urlsplit(url).netloc)
    with _lock:
        site_lock = _hostlocks.setdefault(site, threading.Lock())
    with site_lock:  # one request at a time per site
        if not _allowed(url):
            raise Blocked("site rules (robots.txt) do not allow this page")
        for attempt in (0, 1):
            _wait_for_turn(site)
            try:
                return _open(url, body, headers)
            except urllib.error.HTTPError as error:
                told_to_slow_down = error.code in (429, 503)
                if told_to_slow_down and attempt == 0:
                    wait = _retry_wait(error)
                    if wait <= LONGEST_RETRY_WAIT:
                        time.sleep(wait)
                        continue
                raise


def get_json(*args, **kwargs):
    """Like get(), for addresses that answer with JSON."""
    return json.loads(get(*args, **kwargs))


def text(markup):
    """Turn a piece of HTML into plain readable text."""
    markup = re.sub(r"(?s)<!--.*?-->", " ", markup or "")  # parts that are switched off
    markup = html.unescape(markup)  # some sites send their HTML escaped
    markup = re.sub(r"(?is)<(script|style|noscript|svg)\b.*?</\1>", " ", markup)  # not for reading
    markup = re.sub(r"(?i)<(br|/p|/li|/div|/h\d)[^>]*>", "\n", markup)  # keep the line breaks
    plain = html.unescape(re.sub(r"<[^>]+>", " ", markup))  # drop all other tags
    plain = re.sub(r"[ \t\xa0]+", " ", plain)
    return re.sub(r"\s*\n\s*", "\n", plain).strip()
