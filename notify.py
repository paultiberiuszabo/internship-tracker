#!/usr/bin/env python3
"""Short Telegram message: new matches, deadlines in 7 and 2 days, weekly nudge. Silent when there is nothing to say."""
import getpass, json, os, re, secrets, sys, time, urllib.request, urllib.error
from datetime import date, timedelta
from html import escape as E
import collect as C
CONF = os.path.join(C.DATA, 'telegram.json'); GOOD = 65; GREAT = 75

def call(token, method, **p):
    try:
        with urllib.request.urlopen(urllib.request.Request(f'https://api.telegram.org/bot{token}/{method}', data=json.dumps(p).encode(), headers={'Content-Type': 'application/json'}), timeout=40) as r: return json.load(r)['result']
    except urllib.error.HTTPError as e: raise RuntimeError(f'Telegram answered {e.code}: ' + e.read().decode()[:150]) from None
    except urllib.error.URLError: raise RuntimeError('Telegram could not be reached') from None

def setup():
    for _ in range(6):
        raw = getpass.getpass('Paste the bot code from @BotFather (it stays hidden), then press Enter: ')
        raw = re.sub(r'\s', '', raw)
        if re.fullmatch(r'\d{6,}:[A-Za-z0-9_-]{1,34}', raw):      # copied over two lines: the rest arrives as the next line
            raw += re.sub(r'\s', '', getpass.getpass('Got the first part. If the rest was not pasted too, paste it now, then press Enter: '))
        m = re.fullmatch(r'\d{6,}:[A-Za-z0-9_-]{35}', raw)
        if not m or not raw.isascii(): print('That does not look like a bot code. It should be numbers, a colon, then about 35 letters and digits. Copy it again from BotFather.\n'); continue
        token = m[0]
        try: me = call(token, 'getMe'); break
        except RuntimeError as x: print('Telegram did not accept that code. Copy the newest one from BotFather.\n' if ' 401' in str(x) or ' 404' in str(x) else f'{x}. Try again.\n')
    else: print('Stopping here. Run the command again when you are ready.'); sys.exit(1)
    code = f'{secrets.randbelow(10**6):06d}'
    print(f"\nFound your bot. On your phone open  https://t.me/{me['username']}\nPress Start, then send it this number:  {code}\nWaiting (up to 5 minutes)...")
    off, end = 0, time.time() + 300
    while time.time() < end:
        for u in call(token, 'getUpdates', offset=off, timeout=20):
            off = u['update_id'] + 1; m = u.get('message') or {}
            if (m.get('text') or '').strip() == code and m['chat']['type'] == 'private':
                fd = os.open(CONF, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, 'w') as f: json.dump(dict(token=token, chat=m['chat']['id']), f)
                send('✅ Connected. Your internship alerts will arrive here.'); print('Connected. Check Telegram for a test message.'); return
    print('No message arrived. Run the command again when you are ready.'); sys.exit(1)

def send(msg):
    c = json.load(open(CONF)); call(c['token'], 'sendMessage', chat_id=c['chat'], text=msg[:4000], parse_mode='HTML', link_preview_options={'is_disabled': True})

def nice(d): x = date.fromisoformat(d); return f'{x.day} {x:%b}'
def line(j, dl=False):
    l = f"• {'<b>' + nice(j['deadline']) + '</b> ' if dl else ''}<a href=\"{E(j['url'], True)}\">{E(j['firm'])}, {E(j['title'][:80])}</a>, {E((j['city'] or j['loc'] or '?')[:40])}"
    if not dl and j['deadline']: l += f" · closes {nice(j['deadline'])}"
    if j['visa'] == 'unclear': l += ' · ⚠️ check visa'
    elif j['visa'] == 'sponsors': l += ' · sponsors visa'
    return l + ('' if dl else f"\n<i>{E(j['why'] or '')}</i>")

def build(c, today, page):
    c.execute('CREATE TABLE IF NOT EXISTS reminders(id TEXT, kind TEXT, day TEXT, PRIMARY KEY(id,kind))')
    base = "SELECT * FROM jobs WHERE open=1 AND ranked=1 AND state='' AND kind!='not an internship' AND (COALESCE(deadline,'')='' OR deadline>=?) "
    t = today.isoformat(); first = not c.execute('SELECT 1 FROM jobs WHERE sent IS NOT NULL').fetchone()
    new = c.execute(base + 'AND sent IS NULL AND score>=? ORDER BY score DESC', (t, GOOD)).fetchall(); marks = []
    soon = []
    for j in c.execute(base + "AND score>=? AND deadline!='' AND deadline<=? ORDER BY deadline", (t, GOOD, (today + timedelta(7)).isoformat())).fetchall():
        k = '2d' if (date.fromisoformat(j['deadline']) - today).days <= 2 else '7d'
        if not c.execute('SELECT 1 FROM reminders WHERE id=? AND kind=?', (j['id'], k)).fetchone(): soon.append(j); marks.append((j['id'], k, t))
    nudge = []
    if today.weekday() == 0 and not first:
        nudge = c.execute(base + "AND sent IS NOT NULL AND sent<? AND score>=? AND COALESCE(deadline,'')='' ORDER BY score DESC LIMIT 5", (t, t, GREAT)).fetchall()
    if not (new or soon or nudge): return None, [], []
    soon_ids = {j['id'] for j in soon}; fresh = [j for j in new if j['id'] not in soon_ids]
    out = [f"<b>{'First scan: ' if first else ''}{len(new)} new · {len(soon)} closing soon</b> · {today:%a} {nice(t)}"]
    if soon: out += ['', '⏰ <b>Closing soon</b>'] + [line(j, True) for j in soon[:8]] + ([f'…and {len(soon)-8} more'] if len(soon) > 8 else [])
    if fresh: out += ['', '🆕 <b>Best new matches</b>'] + [line(j) for j in fresh[:6]] + ([f'…and {len(fresh)-6} more on your page'] if len(fresh) > 6 else [])
    if nudge: out += ['', '👀 <b>Still undecided, no closing date</b>'] + [line(j) for j in nudge]
    out += ['', f'📋 <a href="{page}">Full list</a> (Tailscale on)']
    while len('\n'.join(out)) > 3900: out.pop(-3)
    return '\n'.join(out), marks, [j['id'] for j in new]

def main(page, dry=False, problem=None):
    c = C.db(); today = date.today(); msg, marks, ids = build(c, today, page)
    if dry: print(msg or '(nothing to send)'); return
    if not os.path.exists(CONF): print('Telegram is not set up; run: myjobs telegram'); return
    if problem:
        last = c.execute("SELECT v FROM meta WHERE k='problem'").fetchone()
        if not last or last[0] != today.isoformat() + problem[:40]:
            send('⚠️ ' + E(problem[:400])); c.execute("INSERT OR REPLACE INTO meta VALUES('problem',?)", (today.isoformat() + problem[:40],)); c.commit()
    if msg:
        send(msg); t = today.isoformat()
        c.executemany('UPDATE jobs SET sent=? WHERE id=?', [(t, i) for i in ids]); c.executemany('INSERT OR REPLACE INTO reminders VALUES(?,?,?)', marks); c.commit(); print('sent')
    else: print('nothing to send')
