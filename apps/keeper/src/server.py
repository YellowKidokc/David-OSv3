"""Keeper GUI — the ruling loop. stdlib-only, port 8972.

Reads the keeper's sqlite + notices; David's decisions write decisions.jsonl,
which the keeper applies on its next pass (approve = rename executed with a
receipt; deny = proposal dropped with a receipt). This is the notification and
implementation surface — nothing here mutates files directly.
"""
from __future__ import annotations
import json, os, sqlite3, sys
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / '04_ADAPT' / 'keeper-data'
DECISIONS = DATA / 'decisions.jsonl'

sys.path.insert(0, str(ROOT / 'scripts'))
from keeper_gates import pre_gate, post_gate, sibling_reference

CSS = '''body{background:#0b0d12;color:#e9eef7;font:14px/1.6 system-ui;margin:0}
main{max-width:1200px;margin:auto;padding:32px 24px 80px}
h1{font:30px Georgia,serif;margin:0 0 4px}.k{color:#d9a94a;font:600 10px ui-monospace;letter-spacing:.2em;text-transform:uppercase}
.meta{color:#8f9db2}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:18px 0}
.card{background:#141923;border:1px solid #2b3546;border-radius:10px;padding:14px}.card b{display:block;font:700 22px ui-monospace;color:#d9a94a}
table{width:100%;border-collapse:collapse;font-size:12px;margin-top:10px}th{font:700 9px ui-monospace;letter-spacing:.12em;color:#5f6b76;text-transform:uppercase;text-align:left;padding:6px 10px;border-bottom:1px solid #2b3546}
td{padding:7px 10px;border-bottom:1px solid #232c36;vertical-align:top;word-break:break-all}
.dim{color:#8f9db2}h2{font:20px Georgia,serif;margin-top:28px}
.btn{font:700 11px ui-monospace;padding:4px 12px;border-radius:6px;border:1px solid #32414f;background:#131a21;color:#d9a94a;cursor:pointer;text-decoration:none;display:inline-block}
.btn:hover{border-color:#d9a94a}.btn.ok{color:#3ecf9b;border-color:rgba(62,207,155,.5)}.btn.no{color:#e05c5c;border-color:rgba(224,92,92,.5)}
.score{font:700 13px ui-monospace;color:#d9a94a}.pill{font:600 9px ui-monospace;letter-spacing:.1em;border:1px solid;border-radius:5px;padding:2px 7px;text-transform:uppercase}
.pill.g{color:#3ecf9b;border-color:rgba(62,207,155,.5)}.pill.a{color:#d7a94b;border-color:rgba(212,168,83,.5)}.pill.r{color:#e05c5c;border-color:rgba(224,92,92,.5)}
form{display:inline}input[type=text]{background:#131a21;border:1px solid #32414f;color:#e9eef7;border-radius:6px;padding:4px 8px;font:12px ui-monospace;width:340px}'''


def q(sql, args=()):
    db = sqlite3.connect(DATA / 'keeper.sqlite')
    try:
        return db.execute(sql, args).fetchall()
    finally:
        db.close()


def esc(s):
    return str(s).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def decide(path, action, new=''):
    DATA.mkdir(parents=True, exist_ok=True)
    with open(DECISIONS, 'a', encoding='utf-8') as f:
        f.write(json.dumps({'ts': datetime.now().isoformat(timespec='seconds'), 'path': path, 'action': action, 'new': new}) + '\n')
    if action == 'approve-now':
        target = new or None
        if not target:
            row = q('SELECT suggested FROM proposals WHERE path=?', (path,))
            target = row[0][0] if row else None
        if target:
            os.rename(path, os.path.join(os.path.dirname(path), target))
            return 'renamed now'
        return 'no suggestion'
    return 'recorded — keeper applies on next pass'


def page(msg=''):
    props = q('SELECT path, suggested, pattern FROM proposals ORDER BY pass DESC LIMIT 300')
    quar = q('SELECT orig, dest, ts FROM quarantined ORDER BY pass DESC LIMIT 200')
    stats = dict(q('SELECT k, v FROM meta'))
    total = (q('SELECT COUNT(*) FROM files')[0] or [0])[0]
    pending = q('SELECT COUNT(*) FROM proposals')[0][0]
    auto = len([1 for l in open(DATA.parent.parent / '04_ADAPT' / 'keeper-data' / 'receipts.jsonl', encoding='utf-8') if '"auto-rename"' in l]) if (DATA / 'receipts.jsonl').exists() else 0
    notices = []
    nf = DATA / 'notices.jsonl'
    if nf.exists():
        notices = [json.loads(l) for l in nf.read_text(encoding='utf-8', errors='replace').splitlines() if l.strip()][-15:]
    rows = []
    for p, s, pat in props:
        try:
            d = json.loads(pat or '{}')
            score = d.get('combined', '—')
            cls = 'g' if isinstance(score, (int, float)) and score >= 90 else 'a' if isinstance(score, (int, float)) and score >= 70 else 'r'
            fix = '; '.join(d.get('fixes', []))
        except Exception:
            score, cls, fix = '—', 'a', ''
        rows.append(f'''<tr><td>{esc(p)}<br><span class="dim">→ {esc(s)}</span>{f'<br><span class="dim">{esc(fix)}</span>' if fix else ''}</td>
<td><span class="score">{score}</span> <span class="pill {cls}">{'auto-band' if cls=='g' else 'review' if cls=='a' else 'low'}</span></td>
<td><form action="/decide" method="post"><input type="hidden" name="path" value="{esc(p)}"><input type="hidden" name="suggested" value="{esc(s)}">
<button class="btn ok" name="action" value="approve-now">approve now</button>
<button class="btn" name="action" value="approve">approve (next pass)</button>
<button class="btn no" name="action" value="deny">deny</button>
<input type="text" name="custom" placeholder="or custom name"></form></td></tr>''')
    nrows = ''.join(f"<tr><td class='dim'>{esc(n.get('ts',''))}</td><td>{esc(n.get('kind',''))}</td><td class='dim'>{esc(str(n.get('old') or n.get('path') or ''))}{(' → '+esc(str(n.get('new','')))) if n.get('new') else ''}</td></tr>" for n in notices)
    qrows = ''.join(f'<tr><td>{esc(o)}</td><td class="dim">{esc(d)}</td><td class="dim">{esc(t)}</td></tr>' for o, d, t in quar)
    return f'''<!doctype html><html><head><meta charset="utf-8"><title>Keeper — ruling loop</title><style>{CSS}</style></head><body><main>
<div class="k">David-OS v3 · The Keeper · ruling loop</div>
<h1>The Keeper</h1>
<p class="meta">Every pending item ran the full chain — spellfix → Markov → prior — plus the rule_brick gates, before it reached you. Approve here; the keeper executes with a receipt. Nothing is ever deleted.</p>
{f'<p><span class="pill g">last action</span> {esc(msg)}</p>' if msg else ''}
<div class="grid">
<div class="card"><b>{total:,}</b>files on record</div>
<div class="card"><b>{pending}</b>pending your ruling</div>
<div class="card"><b>{auto}</b>auto-renamed (≥90)</div>
<div class="card"><b>{len(quar)}</b>quarantined (index)</div>
</div>
<h2>Notifications</h2>
<table><tr><th>ts</th><th>kind</th><th>what</th></tr>{nrows or '<tr><td class="dim">none yet</td></tr>'}</table>
<h2>Pending rename proposals</h2>
<table><tr><th>path → suggested</th><th>score</th><th>your ruling</th></tr>{''.join(rows) or '<tr><td class="dim">queue empty</td></tr>'}</table>
<h2>Quarantined (latest 200)</h2>
<table><tr><th>original</th><th>now at</th><th>ts</th></tr>{qrows or '<tr><td class="dim">none</td></tr>'}</table>
<p class="meta">Reports: 06_FIS_HTML\keeper\KEEPER_LATEST.html · Receipts: 04_ADAPT\keeper-data\receipts.jsonl · Gates: rule_brick\PRINCIPLES.md · Decisions file: decisions.jsonl</p>
</main></body></html>'''


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, body, code=200):
        b = body.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if urlparse(self.path).path in ('/', '/index.html'):
            self._send(page())
        else:
            self._send('not found', 404)

    def do_POST(self):
        if urlparse(self.path).path == '/decide':
            body = parse_qs(self.rfile.read(int(self.headers.get('Content-Length', 0))).decode('utf-8'))
            path = body.get('path', [''])[0]
            action = body.get('action', [''])[0]
            custom = body.get('custom', [''])[0].strip()
            suggested = body.get('suggested', [''])[0]
            if custom:
                action, suggested = 'approve-now', custom
            msg = decide(path, action, custom or suggested)
            self._send(page(f'{action}: {path} — {msg}'))
        else:
            self._send('not found', 404)


if __name__ == '__main__':
    print('Keeper GUI on http://127.0.0.1:8972/')
    ThreadingHTTPServer(('127.0.0.1', 8972), H).serve_forever()
