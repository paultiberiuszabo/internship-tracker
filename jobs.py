#!/usr/bin/env python3
"""The `myjobs` command."""
import fcntl, os, socket, subprocess, sys, time
from datetime import date, datetime, timedelta
import collect as C
PAGE = os.environ.get('JOBS_PAGE', 'http://raspberrypi:8080')
HELP = """myjobs            show your best undecided roles
myjobs all        show every undecided role
myjobs run        check all firms now, rank and notify
myjobs rank       let Claude rank what is waiting (add a number to limit it, or: all, to include long shots)
myjobs telegram   connect Telegram
myjobs message    preview today's message without sending it
myjobs status     is everything working?"""
def problem(f):
    import rank
    try: print(f()); return None
    except rank.Stop as x: print(x); return str(x)
def lock():
    f = open(os.path.join(C.DATA, 'lock'), 'w')
    try: fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError: sys.exit('Already running, try again in a few minutes.')
    return f
def due(c, now=None):
    """True if no check has finished since the last 6:00. One check covers any number of missed days."""
    now = now or datetime.now(); six = now.replace(hour=6, minute=0, second=0, microsecond=0)
    if now < six: six -= timedelta(1)
    r = c.execute("SELECT v FROM meta WHERE k='collected'").fetchone()
    return not r or r[0] < six.strftime('%Y-%m-%d %H:%M')
def online(tries=30):
    """After power-on the Pi has no internet and a wrong clock for a moment, so wait for both (up to 5 minutes)."""
    for i in range(tries):
        try:
            ok = subprocess.run(['timedatectl', 'show', '-p', 'NTPSynchronized', '--value'], capture_output=True, text=True, timeout=10).stdout.strip() == 'yes'
            if ok: socket.create_connection(('api.telegram.org', 443), 5).close(); return True
        except Exception: pass
        if i < tries - 1: time.sleep(10)
    return False
def show(limit):
    c = C.db(); t = date.today().isoformat()
    rows = c.execute("SELECT * FROM jobs WHERE open=1 AND ranked=1 AND state='' AND score>=45 AND (COALESCE(deadline,'')='' OR deadline>=?) ORDER BY CASE WHEN COALESCE(deadline,'')='' THEN '9' ELSE deadline END, score DESC" if limit is None else "SELECT * FROM jobs WHERE open=1 AND ranked=1 AND state='' AND score>=65 AND (COALESCE(deadline,'')='' OR deadline>=?) ORDER BY score DESC LIMIT 20", (t,)).fetchall()
    for j in rows: print(f"\n{j['score']:>3}  {j['firm']}: {j['title']}\n     {j['city'] or j['loc']}{' · closes ' + j['deadline'] if j['deadline'] else ''}{' · visa: ' + j['visa'] if j['visa'] not in ('n/a', None) else ''}\n     {j['why']}\n     {j['url']}")
    print(f'\n{len(rows)} roles. Full page: {PAGE}')
def main(a):
    os.makedirs(C.DATA, mode=0o700, exist_ok=True); cmd = a[0] if a else ''
    import notify, rank
    if cmd in ('', 'all'): show(None if cmd else 20)
    elif cmd in ('run', 'daily', 'catchup'):
        L = lock(); c = C.db()
        if cmd != 'run' and not online(): print('No internet yet, trying again later'); return
        if cmd == 'run' or due(c): C.main()
        elif cmd == 'daily': print("Today's check is already done")
        p = problem(rank.main); notify.main(PAGE, problem=None if p and 'limit reached' in p else p)
    elif cmd == 'rank': L = lock(); problem(lambda: rank.main(int(a[1]) if len(a) > 1 and a[1].isdigit() else None, everything='all' in a[1:]))
    elif cmd == 'telegram': notify.setup()
    elif cmd == 'message': notify.main(PAGE, dry=True)
    elif cmd == 'status':
        c = C.db(); m = dict(c.execute('SELECT k,v FROM meta').fetchall()); b = c.execute('SELECT count(*),sum(ok) FROM boards').fetchone(); j = c.execute('SELECT count(*),sum(ranked) FROM jobs WHERE open=1').fetchone()
        print(f"Last check: {m.get('collected', 'never')}\nSources readable: {b[1] or 0} of {b[0]}\nOpen roles: {j[0]}, ranked by Claude: {j[1] or 0}\nTelegram: {'connected' if os.path.exists(notify.CONF) else 'not connected (run: myjobs telegram)'}")
        try: rank.check_plan(); print('Claude: signed in with your plan, no API key')
        except rank.Stop as x: print('Claude:', x)
        subprocess.run(['systemctl', '--user', 'list-timers', 'jobs*', '--no-pager'])
    else: print(HELP)
if __name__ == '__main__': main(sys.argv[1:])
