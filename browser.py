"""Opens a page in a small Chromium without a window, for sites that build their job list with JavaScript.

It follows the same manners as web_client.py: it says who it is, obeys robots.txt and opens at most two pages at a time.
Install it on the Pi with:  sudo apt install --no-install-recommends chromium-headless-shell
"""

import contextlib
import os
import shutil
import signal
import subprocess
import tempfile
import threading

from web_client import UA, Blocked, Busy, may_read

PROGRAMS = ("chromium-headless-shell", "chromium")
TIME_LIMIT = 20  # seconds for one page
PAGE_SECONDS = 9  # how long a page may take to build itself
# job systems whose rules keep robots out: the browser must not fetch from them in the background either
KEEP_OUT = ("api.smartrecruiters.com", "the-trackr.com", "*.the-trackr.com", "l3vlup.com", "lucidtrack.dev")

_two_at_a_time = threading.Semaphore(2)  # one page needs a few hundred MB of memory


def program():
    """The installed browser, or None."""
    return next((path for path in map(shutil.which, PROGRAMS) if path), None)


def _run(url, waiting):
    """Start the browser once and return the HTML, or "" if it took too long or failed."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        command = [
            program(),
            "--headless",
            "--disable-gpu",
            "--mute-audio",
            "--no-first-run",
            "--blink-settings=imagesEnabled=false",
            "--host-resolver-rules=" + ",".join(f"MAP {host} ~NOTFOUND" for host in KEEP_OUT),
            f"--user-agent={UA}",
            f"--user-data-dir={profile}",
            waiting,
            "--dump-dom",
            url,
        ]
        # the browser starts helper programs, so give them a group of their own and stop them all together
        process = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True
        )
        try:
            source, _ = process.communicate(timeout=TIME_LIMIT)
        except subprocess.TimeoutExpired:
            return ""
        finally:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()
    return "" if process.returncode else source.decode("utf-8", "ignore")


def rendered(url):
    """The page's HTML after its scripts have run."""
    if not may_read(url):
        raise Blocked("site rules (robots.txt) do not allow this page")
    with _two_at_a_time:
        milliseconds = PAGE_SECONDS * 1000
        # the first way is quick, but some pages never report that they are ready
        source = _run(url, f"--virtual-time-budget={milliseconds}") or _run(url, f"--timeout={milliseconds}")
    if len(source) < 100:
        raise Busy("page could not be opened in the browser, will try again next time")
    return source
