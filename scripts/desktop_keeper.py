"""The Keeper — always-on, low-priority desktop janitor for David-OS v3.

Looping, throttled, incremental passes over a root (default: the Desktop share):
  1. Enumerate new/changed files (SQLite state — full tree resumes, never rescans blind).
  2. Group exact-content duplicates by (size, sha256); keep the best-path original,
     QUARANTINE the rest — moves only, into __KEEPER_QUARANTINE\<month>\<rel-path>.
     Nothing is ever deleted. Receipts append-only (JSONL).
  3. Rename patterns (" (N)", "- Copy", "copy (...)") are filed as PROPOSALS only.
     The Keeper never renames unattended — David rules; proposals batch into the
     existing review gate.
  4. Every pass writes an HTML report (the FIS document) into 06_FIS_HTML\keeper\.

House law honored: observe-first, reversible-only, receipts for every action,
no touching .lnk/.exe/.bat/.msi, no re-moving already-archived material,
never the David-OSv3 repo tree itself.
"""
from __future__ import annotations
import argparse, ctypes, hashlib, json, os, re, sqlite3, sys, time
from datetime import datetime
from pathlib import Path

CHUNK_SLEEP = 0.015          # seconds between file stats — keeps CPU negligible
HASH_CAP = 512 * 1024 * 1024 # skip hashing above this size (report only)
MOVE_EXTS = {'.lnk', '.exe', '.bat', '.cmd', '.msi', '.ps1', '.dll', '.sys'}
KEEP_EXTS = {'.md', '.txt', '.html', '.htm', '.pdf', '.docx', '.xlsx', '.csv', '.json', '.png', '.jpg', '.jpeg', '.webp', '.zip', '.7z', '.mp3', '.mp4', '.js', '.css', '.ts'}
ARCHIVE_MARKERS = ('archive', 'dupe', 'duplicate', 'excess', 'copy', 'zzz', '99_', '_gsdata_', 'superseded', 'trash', 'recycle')
COPY_PAT = re.compile(r'(.*?)(?:\s*\((\d+)\)|\s+-\s*(?:copy|copy\s*\(\d+\))|[-_\s]copy(?:\s*\(\d+\))?)(\.[A-Za-z0-9]+)$', re.I)


def ext_unc(p: Path) -> str:
    s = str(p)
    if s.startswith('\\\\') and not s.startswith('\\\\?\\'):
        return '\\\\?\\UNC\\' + s.lstrip('\\')
    return s


def set_low_priority():
    try:
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x00004000)  # BELOW_NORMAL
    except Exception:
        pass


def sha256(path: str, cap: int) -> str | None:
    try:
        if os.path.getsize(path) > cap:
            return None
        h = hashlib.sha256()
        with open(path, 'rb') as f:
            for blk in iter(lambda: f.read(1024 * 1024), b''):
                h.update(blk)
        return h.hexdigest()
    except OSError:
        return None


def best_path(paths: list[str]) -> str:
    def score(p: str):
        low = p.lower()
        marks = sum(1 for m in ARCHIVE_MARKERS if m in low)
        return (marks, len(p), low)
    return sorted(paths, key=score)[0]


class Keeper:
    def __init__(self, root: Path, data: Path):
        self.root = root
        self.data = data
        data.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(data / 'keeper.sqlite')
        self.db.executescript('''
          CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, size INTEGER, mtime REAL, seen INTEGER, sha TEXT);
          CREATE TABLE IF NOT EXISTS quarantined(orig TEXT PRIMARY KEY, dest TEXT, sha TEXT, pass INTEGER, ts TEXT);
          CREATE TABLE IF NOT EXISTS proposals(path TEXT PRIMARY KEY, pattern TEXT, suggested TEXT, pass INTEGER, ts TEXT);
          CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
        ''')
        self.pass_no = int((self.db.execute("SELECT v FROM meta WHERE k='pass'").fetchone() or ['0'])[0]) + 1
        self.quar_root = root / '__KEEPER_QUARANTINE'
        self.receipts = open(data / 'receipts.jsonl', 'a', encoding='utf-8')
        self.stats = {'seen': 0, 'new': 0, 'hashed': 0, 'dupe_groups': 0, 'quarantined': 0, 'proposed': 0, 'skipped': 0, 'errors': 0}

    def receipt(self, action: str, **kw):
        self.receipts.write(json.dumps({'ts': datetime.now().isoformat(timespec='seconds'), 'pass': self.pass_no, 'action': action, **kw}) + '\n')
        self.receipts.flush()

    def candidates(self):
        """Yield (path, size, mtime) for files not yet in state, bounded per pass."""
        for dirpath, dirnames, filenames in os.walk(ext_unc(self.root)):
            d = dirpath.replace('\\\\?\\UNC\\', '\\\\').lower()
            parts = d.replace('/', '\\').split('\\')
            if any(m in parts for m in ('__keeper_quarantine', '.git', 'node_modules', '$recycle.bin')):
                dirnames[:] = []
                continue
            if 'david-osv3' in d:
                dirnames[:] = []
                continue
            for fn in filenames:
                yield os.path.join(dirpath, fn)

    def run_pass(self, max_files: int):
        cur = self.db.cursor()
        cur.execute('UPDATE files SET seen=0')
        done = 0
        for full in self.candidates():
            if done >= max_files:
                break
            done += 1
            self.stats['seen'] += 1
            rel = full.replace('\\\\?\\UNC\\', '\\\\')
            time.sleep(CHUNK_SLEEP)
            try:
                st = os.stat(full)
                size, mtime = st.st_size, st.st_mtime
            except OSError:
                self.stats['errors'] += 1
                continue
            row = cur.execute('SELECT size, mtime FROM files WHERE path=?', (rel,)).fetchone()
            if row and row[0] == size and row[1] == mtime:
                cur.execute('UPDATE files SET seen=? WHERE path=?', (self.pass_no, rel))
                continue
            ext = os.path.splitext(rel)[1].lower()
            if ext not in KEEP_EXTS:
                cur.execute('INSERT OR REPLACE INTO files VALUES(?,?,?,?,NULL)', (rel, size, mtime, self.pass_no))
                self.stats['skipped'] += 1
                continue
            sha = sha256(full, HASH_CAP)
            self.stats['hashed'] += 1
            self.stats['new'] += 1
            cur.execute('INSERT OR REPLACE INTO files VALUES(?,?,?,?,?)', (rel, size, mtime, self.pass_no, sha))
            m = COPY_PAT.match(os.path.basename(rel))
            if m and not cur.execute('SELECT 1 FROM proposals WHERE path=?', (rel,)).fetchone():
                suggested = os.path.join(os.path.dirname(rel), m.group(1).rstrip(' -_') + m.group(3))
                cur.execute('INSERT OR REPLACE INTO proposals VALUES(?,?,?,?,?)', (rel, 'copy-suffix', suggested, self.pass_no, datetime.now().isoformat(timespec='seconds')))
                self.stats['proposed'] += 1
        # duplicate quarantine: same sha, multiple paths, keep best
        groups = cur.execute('SELECT sha, COUNT(*) c FROM files WHERE sha IS NOT NULL GROUP BY sha HAVING c>1').fetchall()
        for sha, c in groups:
            paths = [r[0] for r in cur.execute('SELECT path FROM files WHERE sha=?', (sha,)).fetchall()]
            paths = [p for p in paths if Path(p).parent.name.lower() != '__keeper_quarantine']
            if len(paths) < 2:
                continue
            self.stats['dupe_groups'] += 1
            keep = best_path(paths)
            for p in paths:
                if p == keep:
                    continue
                if os.path.splitext(p)[1].lower() in MOVE_EXTS:
                    continue
                low = p.lower()
                if any(m in low for m in ARCHIVE_MARKERS):
                    continue  # already parked in an archive lane — leave it
                dest = self.quar_root / datetime.now().strftime('%Y-%m') / Path(p).relative_to(self.root)
                try:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    os.rename(ext_unc(p), ext_unc(dest))
                    cur.execute('INSERT OR REPLACE INTO quarantined VALUES(?,?,?,?,?)', (p, str(dest), sha, self.pass_no, datetime.now().isoformat(timespec='seconds')))
                    cur.execute('DELETE FROM files WHERE path=?', (p,))
                    self.stats['quarantined'] += 1
                    self.receipt('quarantine', kept=keep, moved=p, dest=str(dest), sha=sha)
                except OSError as e:
                    self.stats['errors'] += 1
                    self.receipt('quarantine-failed', path=p, error=str(e))
        cur.execute('DELETE FROM files WHERE seen=0')  # vanished files drop out of state
        cur.execute("INSERT OR REPLACE INTO meta VALUES('pass', ?)", (str(self.pass_no),))
        self.db.commit()

    def report(self, out_dir: Path):
        out_dir.mkdir(parents=True, exist_ok=True)
        cur = self.db.cursor()
        props = cur.execute('SELECT path, suggested FROM proposals ORDER BY pass DESC LIMIT 400').fetchall()
        quar = cur.execute('SELECT orig, dest, ts FROM quarantined ORDER BY pass DESC LIMIT 400').fetchall()
        total = (cur.execute('SELECT COUNT(*) FROM files').fetchone() or [0])[0]
        stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        rows = ''.join(f'<tr><td>{_e(p)}</td><td class="dim">{_e(s)}</td></tr>' for p, s in props[:200])
        qrows = ''.join(f'<tr><td>{_e(o)}</td><td class="dim">{_e(d)}</td></tr>' for o, d, _ in quar[:200])
        html = f'''<!doctype html><html><head><meta charset="utf-8"><title>Keeper pass {self.pass_no}</title><style>
body{{background:#0b0d12;color:#e9eef7;font:14px/1.6 system-ui;margin:0}}main{{max-width:1100px;margin:auto;padding:36px 24px 80px}}
h1{{font:30px Georgia,serif;margin:0 0 4px}}.k{{color:#d9a94a;font:600 10px ui-monospace;letter-spacing:.2em;text-transform:uppercase}}
.meta{{color:#8f9db2}}.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:20px 0}}
.card{{background:#141923;border:1px solid #2b3546;border-radius:10px;padding:14px}}.card b{{display:block;font:700 22px ui-monospace;color:#d9a94a}}
table{{width:100%;border-collapse:collapse;font-size:12px;margin-top:10px}}td{{padding:6px 10px;border-bottom:1px solid #232c36;vertical-align:top;word-break:break-all}}.dim{{color:#8f9db2}}
h2{{font:20px Georgia,serif;margin-top:30px}}</style></head><body><main>
<div class="k">David-OS v3 · The Keeper · pass {self.pass_no} · {datetime.now().isoformat(timespec='seconds')}</div>
<h1>Keeper pass {self.pass_no} — the Desktop, weighed</h1>
<p class="meta">Incremental state: {total:,} files on record · nothing deleted, ever — quarantine is a move with a receipt. Rename candidates are proposals; David rules.</p>
<div class="grid">
<div class="card"><b>{self.stats['seen']:,}</b>seen this pass</div>
<div class="card"><b>{self.stats['new']:,}</b>new/changed</div>
<div class="card"><b>{self.stats['hashed']:,}</b>hashed</div>
<div class="card"><b>{self.stats['dupe_groups']}</b>dupe groups</div>
<div class="card"><b>{self.stats['quarantined']}</b>quarantined</div>
<div class="card"><b>{self.stats['proposed']:,}</b>rename proposals</div>
<div class="card"><b>{self.stats['errors']}</b>errors</div>
</div>
<h2>Quarantined this index (latest 200)</h2>
<table>{qrows or '<tr><td class="dim">none yet</td></tr>'}</table>
<h2>Rename proposals pending ruling (latest 200)</h2>
<table>{rows or '<tr><td class="dim">none yet</td></tr>'}</table>
<p class="meta">Receipts: 04_ADAPT\\keeper-data\\receipts.jsonl · State: keeper.sqlite · Quarantine root: {self.quar_root}</p>
</main></body></html>'''
        f = out_dir / f'KEEPER_pass_{self.pass_no:04d}_{stamp}.html'
        f.write_text(html, encoding='utf-8')
        latest = out_dir / 'KEEPER_LATEST.html'
        latest.write_text(html, encoding='utf-8')
        return f


def _e(s) -> str:
    return str(s).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--root', default=r'\\192.168.2.50\h_hp\Desktop', type=Path)
    ap.add_argument('--data', default=Path(__file__).resolve().parents[1] / '04_ADAPT' / 'keeper-data', type=Path)
    ap.add_argument('--reports', default=Path(__file__).resolve().parents[1] / '06_FIS_HTML' / 'keeper', type=Path)
    ap.add_argument('--max-files', type=int, default=20000)
    ap.add_argument('--interval', type=int, default=900, help='seconds between passes in loop mode')
    ap.add_argument('--once', action='store_true')
    args = ap.parse_args()
    set_low_priority()
    k = Keeper(args.root, args.data)
    while True:
        t0 = time.time()
        k.run_pass(args.max_files)
        rep = k.report(args.reports)
        k.receipt('pass-complete', seconds=round(time.time() - t0, 1), report=str(rep), stats=k.stats)
        print(f"[keeper] pass {k.pass_no} done in {time.time()-t0:.0f}s -> {rep}", flush=True)
        if args.once:
            break
        k.pass_no += 1
        time.sleep(args.interval)


if __name__ == '__main__':
    main()
