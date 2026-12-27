#!/usr/bin/env python3
"""Private page. Listens only on this Pi and its Tailscale address, never on the open internet."""
import hmac, json, os, re, secrets, subprocess, sys, threading
from datetime import date, timedelta
from html import escape as E
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
import collect as C
PORT = int(os.environ.get('JOBS_PORT', 8080)); TOKEN = secrets.token_urlsafe(24); HOSTS = set()
CSS = """:root{--bg:#f4f5f3;--card:#fff;--ink:#18211c;--mute:#5c6961;--line:#e1e5e1;--head:#eceeeb;--acc:#0b6b4f;--accbg:#e2f1eb;--warn:#8f4700;--warnbg:#fff0dc;--red:#a4261d;--redbg:#fde8e5}
@media(prefers-color-scheme:dark){:root{--bg:#111512;--card:#181d19;--ink:#e7ece8;--mute:#9caaa1;--line:#2a322c;--head:#1f2621;--acc:#74d4b0;--accbg:#173329;--warn:#ffc07d;--warnbg:#35260f;--red:#ff9d92;--redbg:#3d1b17}}
*{box-sizing:border-box}body{margin:0;min-width:1180px;background:var(--bg);color:var(--ink);font:14px/1.4 system-ui,sans-serif}a{color:var(--acc)}.mute{color:var(--mute)}
main{max-width:1560px;margin:auto;padding:0 28px 60px}header{display:flex;align-items:baseline;gap:16px;padding:20px 0 12px}h1{font-size:22px;margin:0}h2{font-size:16px;margin:28px 0 4px}
nav{display:flex;gap:26px;border-bottom:1px solid var(--line)}nav a{padding:9px 0;color:var(--mute);text-decoration:none;border-bottom:2px solid transparent;margin-bottom:-1px}nav a.on{color:var(--ink);font-weight:650;border-color:var(--acc)}
#views{display:flex;gap:10px;padding:18px 0 2px}#views button{width:auto;margin:0;padding:9px 16px;font-size:15px;font-weight:600}#views button[aria-pressed=true]{background:var(--ink);border-color:var(--ink);color:var(--bg)}#views button[data-v=week] span{color:var(--red)}#views button[aria-pressed=true] span{color:inherit}.sub2{margin-top:4px;font-size:12px}#cats{display:flex;flex-wrap:wrap;gap:8px;padding:16px 0 0}#cats button{width:auto;margin:0;padding:6px 12px;border-radius:16px}#cats span{color:var(--mute);margin-left:3px}#cats button[aria-pressed=true]{background:var(--acc);border-color:var(--acc);color:var(--bg);font-weight:600}#cats button[aria-pressed=true] span{color:inherit}.f{display:flex;gap:10px;align-items:center;padding:14px 0}.f input,.f select,button{font:inherit;color:var(--ink);background:var(--card);border:1px solid var(--line);border-radius:6px;padding:7px 10px}.f input{width:280px}#n{margin-left:auto;color:var(--mute)}
table{width:100%;border-collapse:separate;border-spacing:0;background:var(--card);border:1px solid var(--line);border-radius:8px}td,th{text-align:left;vertical-align:top;padding:10px 12px;border-bottom:1px solid var(--line)}tr:last-child td{border-bottom:0}
.r{table-layout:fixed}.r thead th{position:sticky;top:0;z-index:2;background:var(--head);font-size:12px;font-weight:600;color:var(--mute);padding:8px 12px}.r thead th:first-child{border-top-left-radius:8px}.r thead th:last-child{border-top-right-radius:8px}
.g td{background:var(--bg);font-weight:650;padding:16px 12px 8px}.g span{font-weight:400;color:var(--mute);margin-left:6px}.j:hover td{background:var(--accbg)}td{overflow-wrap:break-word}.firm .sub{font-weight:400}
.s{font-weight:700;font-size:16px;font-variant-numeric:tabular-nums}.hi{color:var(--acc)}.firm{font-weight:650}.role a{font-weight:600;text-decoration:none}.role a:hover{text-decoration:underline}.role p{margin:2px 0 0;color:var(--mute);font-size:13px}
.c{display:inline-block;border-radius:5px;padding:1px 7px;font-weight:600;font-size:13px}.soon,.sub2{white-space:nowrap}.soon{background:var(--redbg);color:var(--red)}.warn{background:var(--warnbg);color:var(--warn)}.ok{background:var(--accbg);color:var(--acc)}.sub{display:block;color:var(--mute);font-size:12.5px;margin-top:2px}.wt{color:var(--warn)}
button{cursor:pointer;display:block;width:100%;padding:3px 8px;font-size:13px;margin-bottom:4px;white-space:nowrap}button.y{border-color:var(--acc);color:var(--acc);font-weight:600}button:focus-visible,a:focus-visible,input:focus-visible,select:focus-visible{outline:2px solid var(--acc);outline-offset:2px}
#u{position:fixed;left:50%;bottom:24px;transform:translateX(-50%);display:flex;gap:14px;align-items:center;background:var(--ink);color:var(--bg);border-radius:8px;padding:10px 16px}#u button{width:auto;margin:0;background:none;border-color:currentColor;color:inherit}[hidden]{display:none!important}
@media(max-width:950px){body{min-width:0;font-size:15px;-webkit-text-size-adjust:100%}main{padding:0 14px calc(90px + env(safe-area-inset-bottom))}header{display:block;padding:16px 0 6px}header .mute{font-size:13px}
nav,#cats{flex-wrap:nowrap;overflow-x:auto;scrollbar-width:none;margin:0 -14px;padding-left:14px;padding-right:14px}nav::-webkit-scrollbar,#cats::-webkit-scrollbar{display:none}nav{gap:22px}nav a{flex:none;padding:12px 0;margin:0}
#views{display:grid;grid-template-columns:1fr 1fr;gap:8px;padding-top:14px}#views button{padding:11px 6px;font-size:14px;min-height:44px}#cats{padding-top:12px}#cats button{flex:none;min-height:40px;padding:6px 14px;border-radius:20px;font-size:14px}
.f{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;padding:12px 0}.f input,.f select{width:100%;min-height:44px;font-size:16px}.f input,#m,#n{grid-column:1/-1}#n{margin:0;font-size:13px}
.r,.r tbody{display:block;border:0;background:none}.r thead,.r colgroup{display:none}.r td{border:0;padding:0}.r .g{display:block}.g td{display:block;padding:14px 2px 8px}
.r .j{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px 14px;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px;margin-bottom:12px}.j:hover td{background:none}
.j .firm{order:1;grid-column:1/-1;padding-right:52px}.j .s{position:absolute;right:14px;top:12px;font-size:20px}.r .j{position:relative}.j .role{order:2;grid-column:1/-1}.role a{display:block;font-size:16px;line-height:1.35}.role p{font-size:14px;margin-top:4px}
.j td:nth-child(n+4):nth-child(-n+7){order:3;font-size:14px}.j td:nth-child(n+4):nth-child(-n+7)::before{display:block;color:var(--mute);font-size:12px;margin-bottom:1px}.j td:nth-child(4)::before{content:"Place"}.j td:nth-child(5)::before{content:"Type"}.j td:nth-child(6)::before{content:"Closes"}.j td:nth-child(7)::before{content:"Visa"}
.j .wt{order:4;grid-column:1/-1;font-size:14px}.j .wt:empty{display:none}.j td:last-child{order:5;grid-column:1/-1;display:flex;gap:8px}.j td:last-child button{margin:0;min-height:44px;font-size:15px;border-radius:8px}
#u{left:14px;right:14px;bottom:calc(14px + env(safe-area-inset-bottom));transform:none;justify-content:space-between}#u button{min-height:40px}.w{overflow-x:auto}}"""
JS = """const $=i=>document.getElementById(i),tb=$('rows');
if(tb){let rows=[...tb.querySelectorAll('.j')],last=null,timer,cat='';const chips=[...document.querySelectorAll('#cats button')];
const G=['Closing in the next 7 days','Closing later','No closing date stated (can close any day)'],vb=[...document.querySelectorAll('#views button')];let view=document.body.dataset.tab||location.search.includes('low')?'all':'best';
const fit=(a,b)=>b.dataset.s-a.dataset.s||(a.dataset.d||'9').localeCompare(b.dataset.d||'9')||a.dataset.f.localeCompare(b.dataset.f),end=(a,b)=>(a.dataset.d||'9').localeCompare(b.dataset.d||'9')||fit(a,b);
const V={best:[()=>1,fit],all:[()=>1,fit],week:[e=>e.dataset.g==='0',end],close:[()=>1,end],new:[e=>+e.dataset.a<=3,(a,b)=>a.dataset.a-b.dataset.a||fit(a,b)]};
function draw(){const q=$('q').value.toLowerCase(),c=$('c').value,k=$('k').value,urgent=view==='week'||view==='new',m=urgent?0:+$('m').value;$('m').disabled=urgent;
const f=rows.filter(e=>e.dataset.t.includes(q)&&(!c||c.split('|').some(x=>e.dataset.p.includes(x)))&&(!k||e.dataset.k===k)),w=f.filter(e=>+e.dataset.s>=m&&V[view][0](e)),v=w.filter(e=>!cat||e.dataset.c===cat).sort(V[view][1]);
chips.forEach(b=>{b.setAttribute('aria-pressed',b.dataset.c===cat);b.lastElementChild.textContent=w.filter(e=>!b.dataset.c||e.dataset.c===b.dataset.c).length});
vb.forEach(b=>{b.setAttribute('aria-pressed',b.dataset.v===view);const s=b.querySelector('span');if(s)s.textContent=f.filter(V[b.dataset.v][0]).length});
const out=[];let g=null;for(const e of v){if(view==='close'&&e.dataset.g!==g){g=e.dataset.g;const r=document.createElement('tr'),d=r.insertCell(),n=document.createElement('span');r.className='g';d.colSpan=9;d.textContent=G[g];n.textContent=v.filter(x=>x.dataset.g===g).length;d.append(n);out.push(r)}out.push(e)}
if(!v.length){const r=document.createElement('tr'),d=r.insertCell();d.colSpan=9;d.textContent='No roles here right now.';out.push(r)}
tb.replaceChildren(...out);$('n').textContent=v.length+' of '+rows.length+' roles'}
const save=(id,state)=>fetch('/state',{method:'POST',headers:{'Content-Type':'application/json','X-Token':document.body.dataset.x},body:JSON.stringify({id,state})}).then(r=>{if(!r.ok)throw 0});
chips.forEach(b=>b.addEventListener('click',()=>{cat=b.dataset.c;draw()}));vb.forEach(b=>b.addEventListener('click',()=>{view=b.dataset.v;draw()}));['q','c','k','m'].forEach(i=>$(i).addEventListener('input',draw));
tb.addEventListener('click',async e=>{const b=e.target.closest('button');if(!b)return;const j=b.closest('.j');b.disabled=true;try{await save(j.dataset.id,b.dataset.s);rows=rows.filter(x=>x!==j);last=j;draw();$('um').textContent=j.dataset.f+': '+(b.dataset.s==='applied'?'marked as applied':b.dataset.s==='no'?'moved to Not interested':'moved back to Undecided');$('u').hidden=false;clearTimeout(timer);timer=setTimeout(()=>$('u').hidden=true,8000)}catch(_){alert('Not saved. Reload the page and try again.')}b.disabled=false});
$('ub').addEventListener('click',async()=>{try{await save(last.dataset.id,document.body.dataset.tab);rows.push(last);$('u').hidden=true;draw()}catch(_){alert('Not saved. Reload the page and try again.')}});draw()}"""
LOWCAT = "('Tech & data','Product, ops & business')"      # before Claude has read a role, these wait under Low match
HOME, first_look = C.HOME, C.first_look
TABS = [('', 'Undecided'), ('applied', 'Applied'), ('no', 'Not interested'), ('low', 'Low match'), ('sources', 'Sources')]

def nice(d):
    try: x = date.fromisoformat(d); return f'{x.day} {x:%b %Y}'
    except (ValueError, TypeError): return ''
def safe(u): return u if urlsplit(u).scheme in ('http', 'https') else '#'
def opened(j, base):                   # the firm's own date; without one, the day it first appeared after the very first scan
    p = (j['posted'] or '')[:10]
    return p if nice(p) else j['first_seen'] if j['first_seen'] > base else ''
def row(j, tab, base):
    left = (date.fromisoformat(j['deadline']) - date.today()).days if nice(j['deadline']) else None
    if left is None: close = '<span class="mute">Not stated</span>'; g = 2
    else:
        g = 0 if left <= 7 else 1; when = 'closed' if left < 0 else 'today' if left == 0 else 'tomorrow' if left == 1 else f'in {left} days'
        close = f'<span class="{"c soon" if 0 <= left <= 7 else ""}">{nice(j["deadline"])}</span><span class="sub">{when}</span>'
    v = {'unclear': '<span class="c warn">Check</span>', 'refuses': '<span class="c soon">Refuses</span>', 'sponsors': '<span class="c ok">Sponsors</span>', 'EU, no visa': 'Not needed'}.get(j['visa'], '<span class="mute">Unknown</span>')
    btn = [('applied', 'Applied', 'y'), ('no', 'Not interested', '')] if tab in ('', 'low') else [('', 'Undo', '')]
    sc = j['score'] if j['ranked'] else None; place = j['city'] or j['loc'] or 'Not stated'
    s = sc if sc is not None else 65 if j['cat'] != 'Other' and HOME.search(f"{j['loc']} {j['title']}") else 50
    op = opened(j, base); age = (date.today() - date.fromisoformat(op)).days if op else None
    if age is not None and age <= 3: close += f'<span class="c ok sub2">opened {"today" if age <= 0 else "yesterday" if age == 1 else f"{age} days ago"}</span>'
    d = dict(id=j['id'], c=j['cat'] or 'Other', k=j['kind'] or '', s=s, g=g, d=j['deadline'] or '', f=j['firm'], n=op, a=999 if age is None else age, p=f"{j['city'] or ''} {j['loc'] or ''} {j['title']}".lower(), t=f"{j['firm']} {j['title']} {place} {j['why'] or ''} {j['cat'] or ''}".lower())
    return f'''<tr class="j" {' '.join(f'data-{k}="{E(str(x), True)}"' for k, x in d.items())}><td class="s {'hi' if (sc or 0) >= 75 else ''}">{'<span class="sub" title="Claude has not read this one yet">not read</span>' if sc is None else sc}</td><td class="firm">{E(j['firm'])}<span class="sub">{E(j['cat'] or 'Other')}</span></td><td class="role"><a href="{E(safe(j['url']), True)}" target="_blank" rel="noopener noreferrer">{E(j['title'])}</a>{f"<p>{E(j['why'])}</p>" if j['why'] else ''}</td><td>{E(place[:70])}</td><td>{E((j['kind'] or 'Unknown').capitalize())}{f'<span class="sub">{E(j["starts"])}</span>' if j['starts'] else ''}</td><td>{close}{'' if j['open'] else '<span class="sub">no longer listed</span>'}</td><td>{v}</td><td class="wt">{E(j['watch'] or '')}</td><td>{''.join(f'<button class="{k}" data-s="{x}">{n}</button>' for x, n, k in btn)}</td></tr>'''

def coverage(c):
    firms = json.load(open(os.path.join(C.HERE, 'firms.json'))); sites = json.load(open(os.path.join(C.HERE, 'sites.json')))
    B = {}
    also = {f"{b['type']}:{b['ref']}|{b['firm']}": b.get('also', []) for b in json.load(open(os.path.join(C.HERE, 'boards.json')))}
    for r in c.execute('SELECT * FROM boards'):
        if r['board'] not in also: continue           # a source that is no longer used
        for f in [r['firm'], *also[r['board']]]: B.setdefault(f, []).append(r)
    tr = {r[0] for r in c.execute("SELECT DISTINCT firm FROM jobs WHERE board LIKE 'trackr:%' OR board LIKE 'veleta:%' OR board LIKE 'quantlist:%'")}; g = dict(direct=[], watched=[], trackr=[], manual=[])
    for f in firms:
        ok = [r for r in B.get(f, []) if r['ok']]; note = '; '.join(sorted({r['note'] for r in B.get(f, []) if not r['ok']}))
        real = [r for r in ok if not r['board'].startswith('page:') or r['found']]
        if real: g['direct'].append((f, sum(r['found'] for r in real), ''))
        elif f in tr: g['trackr'].append((f, 0, note))
        elif ok: g['watched'].append((f, 0, ''))
        else: g['manual'].append((f, 0, note or 'no readable job page found'))
    return g, sites

def render(tab):
    c = C.db(); c.create_function('first_look', 1, first_look); t = date.today().isoformat(); m = dict(c.execute('SELECT k,v FROM meta').fetchall())
    live = "open=1 AND (COALESCE(deadline,'')='' OR deadline>=?) AND state=''"
    n = {'': f"{live} AND ((ranked=1 AND score>=45) OR (ranked=0 AND first_look(title) AND COALESCE(cat,'Other') NOT IN {LOWCAT}))", 'low': f"{live} AND ((ranked=1 AND score<45) OR (ranked=0 AND NOT (first_look(title) AND COALESCE(cat,'Other') NOT IN {LOWCAT})))", 'applied': "state='applied' AND ?!=''", 'no': "state='no' AND ?!=''"}
    cnt = {k: c.execute(f"SELECT count(DISTINCT firm||'|'||title||'|'||COALESCE(loc,'')) FROM jobs WHERE {w}", (t,)).fetchone()[0] for k, w in n.items()}
    nav = ''.join(f'<a href="/{"?tab=" + k if k else ""}" class="{"on" if k == tab else ""}">{v}{f" ({cnt[k]})" if k in cnt else ""}</a>' for k, v in TABS)
    wait = c.execute('SELECT count(*) FROM jobs WHERE ranked=0 AND open=1 AND tries<3').fetchone()[0]
    head = f'<header><h1>Internships</h1><span class="mute">Last checked {E(m.get("collected", "never"))}{f" · {wait} waiting for Claude" if wait else ""}</span></header><nav>{nav}</nav>'
    if tab == 'sources':
        g, sites = coverage(c); body = ''
        for k, ti, ex in (('manual', 'Check these yourself', 'I could not read these automatically. Set up a job alert on their site, or look now and then.'), ('watched', 'Careers page watched', 'I read the page but saw no internship links. Some of these pages may hide their job list from me.'), ('trackr', 'Covered through other lists', 'Not readable directly, but some of their roles come from Trackr, Veleta or the quant list.'), ('direct', 'Read directly', 'Internships in Europe found today.')):
            rows = ''.join(f'<tr><td>{"<a target=_blank rel=noreferrer href=" + chr(34) + "https://" + E(sites[f], True) + chr(34) + ">" + E(f) + "</a>" if f in sites else E(f)}</td><td>{x if k == "direct" else E(note)}</td></tr>' for f, x, note in g[k])
            body += f'<h2>{ti} ({len(g[k])})</h2><p class="mute">{ex}</p><div class="w"><table>{rows}</table></div>'
        body += '<p class="mute">UK dates and extra roles come from <a href="https://app.the-trackr.com/uk-finance">Trackr</a> and <a href="https://veletafinance.com/">Veleta Finance</a>; extra quant roles from <a href="https://github.com/jordan-belfort-ai/Quant-Internships-2027">Quant-Internships-2027</a>. Some job board addresses come from the career-ops registry by Santiago Fernández de Valderrama (CC BY 4.0).</p>'
    else:
        rows = c.execute(f"SELECT * FROM jobs WHERE {n[tab]} ORDER BY score DESC, firm", (t,)).fetchall()
        rows = list({(j['firm'], j['title'], j['loc']): j for j in reversed(rows)}.values())[::-1]      # the same role is sometimes listed twice
        opt = lambda x, on='': ''.join(f'<option value="{v}"{" selected" if v == on else ""}>{n}</option>' for v, n in x)
        cities = [('', 'All cities'), ('milan', 'Milan'), ('london', 'London'), ('bucharest|bucure', 'Bucharest'), ('cluj', 'Cluj'), ('iasi|iași', 'Iași'), ('barcelona', 'Barcelona'), ('madrid', 'Madrid'), ('lisbon|lisboa', 'Lisbon'), ('amsterdam', 'Amsterdam'), ('berlin', 'Berlin'), ('dubai', 'Dubai'), ('abu dhabi', 'Abu Dhabi'), ('paris', 'Paris'), ('frankfurt', 'Frankfurt')]
        flt = f'''<div class="f"><input id="q" type="search" placeholder="Search firm or role" aria-label="Search"><select id="c" aria-label="City">{opt(cities)}</select><select id="k" aria-label="Type">{opt([('', 'All types'), ('summer', 'Summer'), ('off-cycle', 'Off-cycle'), ('placement', 'Placement'), ('event', 'Event'), ('other', 'Other')])}</select><select id="m" aria-label="Match" {"" if tab == "" else "hidden"}>{opt([('75', 'Best matches (75+)'), ('65', 'Good matches (65+)'), ('0', 'All, including long shots')], '65' if tab == '' else '0')}</select><span id="n" role="status"></span></div>'''
        base = c.execute('SELECT min(first_seen) FROM jobs').fetchone()[0] or ''
        views = '<div id="views" role="group" aria-label="View">' + ''.join(f'<button data-v="{v}" aria-pressed="false">{n}</button>' for v, n in (('best', 'Best fit for me'), ('week', 'Closing this week <span></span>'), ('close', 'By closing date'), ('new', 'Just opened (3 days) <span></span>'))) + '</div>'
        cats = [n for n, _ in C.CATS] + ['Other']; have = {j['cat'] or 'Other' for j in rows}
        bar = '<div id="cats" role="group" aria-label="Category"><button data-c="" aria-pressed="true">All <span></span></button>' + ''.join(f'<button data-c="{E(n, True)}" aria-pressed="false">{E(n)} <span></span></button>' for n in cats if n in have) + '</div>'
        cols = ''.join(f'<col style="width:{w}">' for w in ('58px', '12%', '26%', '11%', '8%', '11%', '8%', '15%', '136px'))
        body = views + bar + flt + f'<table class="r"><colgroup>{cols}</colgroup><thead><tr>{"".join(f"<th>{h}</th>" for h in ("Score", "Firm", "Role and why it fits", "Place", "Type", "Closes", "Visa", "Watch out", "Decision"))}</tr></thead><tbody id="rows">{"".join(row(j, tab, base) for j in rows)}</tbody></table><div id="u" hidden><span id="um"></span><button id="ub">Undo</button></div>'
    state = tab if tab in ('applied', 'no') else ''
    return f'<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Internships</title><style>{CSS}</style><body data-x="{TOKEN}" data-tab="{state}"><main>{head}{body}</main><script nonce="{TOKEN}">{JS}</script></body></html>'

class H(BaseHTTPRequestHandler):
    server_version = 'jobs'; sys_version = ''; timeout = 20
    def log_message(self, *a): pass
    def out(self, code, body, ct='text/html; charset=utf-8'):
        b = body.encode(); self.send_response(code)
        for k, v in (('Content-Type', ct), ('Content-Length', str(len(b))), ('Cache-Control', 'no-store'), ('X-Content-Type-Options', 'nosniff'), ('Referrer-Policy', 'no-referrer'), ('Content-Security-Policy', f"default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-{TOKEN}'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")): self.send_header(k, v)
        self.end_headers(); self.wfile.write(b)
    def ok_host(self): return (self.headers.get('Host') or '').lower().rsplit(':', 1)[0] in HOSTS
    def do_GET(self):
        if not self.ok_host(): return self.out(403, 'Unknown address')
        u = urlsplit(self.path); tab = parse_qs(u.query).get('tab', [''])[0]
        if u.path != '/' or tab not in dict(TABS): return self.out(404, 'Not found')
        self.out(200, render(tab))
    def do_POST(self):
        if not self.ok_host() or self.path != '/state' or not hmac.compare_digest(self.headers.get('X-Token') or '', TOKEN): return self.out(403, 'Not allowed')
        try:
            n = int(self.headers.get('Content-Length') or 0)
            if not 0 < n < 1000: raise ValueError
            d = json.loads(self.rfile.read(n)); assert d['state'] in ('', 'applied', 'no') and isinstance(d['id'], str)
        except Exception: return self.out(400, 'Bad request')
        c = C.db(); r = c.execute('UPDATE jobs SET state=? WHERE EXISTS (SELECT 1 FROM jobs k WHERE k.id=? AND k.firm=jobs.firm AND k.title=jobs.title AND k.loc=jobs.loc)', (d['state'], d['id'])); c.commit(); self.out(200 if r.rowcount else 404, 'ok')

def tailscale():
    import time
    for _ in range(30):                       # Tailscale may need a moment after a restart
        try:
            s = json.loads(subprocess.run(['tailscale', 'status', '--json', '--peers=false'], capture_output=True, text=True, timeout=10).stdout)['Self']
            ip = next(i for i in s['TailscaleIPs'] if '.' in i); return ip, s['DNSName'].rstrip('.').lower(), s['HostName'].lower()
        except Exception: time.sleep(4)
    return None

if __name__ == '__main__':
    HOSTS |= {'127.0.0.1', 'localhost'}; t = None if '--local' in sys.argv else tailscale()
    if t:
        HOSTS |= set(t) | {t[1].split('.')[0]}; threading.Thread(target=ThreadingHTTPServer((t[0], PORT), H).serve_forever, daemon=True).start(); print(f'http://{t[1].split(".")[0]}:{PORT}', flush=True)
    elif '--local' not in sys.argv: sys.exit('Tailscale is not ready')
    ThreadingHTTPServer(('127.0.0.1', PORT), H).serve_forever()
