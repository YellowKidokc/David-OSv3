"""SQLite FTS5 search indexes — one DB per scope, fed by folder documents.

Per David's architecture: every scope (Desktop, Documents, Downloads,
OneDrive, ...) gets its own SQLite DB built from that scope's folder.fis.json
documents. Each file record inside a folder document becomes a search doc, so
"search everything" reads one DB per scope and unions the results.

Index files live in <indexes_dir>/<scope-slug>.sqlite.
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

from . import sidecar

FOLDER_DOC = sidecar.FOLDER_DOC_NAME

SCHEMA = """
CREATE TABLE IF NOT EXISTS docs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  path TEXT UNIQUE,
  sidecar_path TEXT,
  name TEXT, dir TEXT, ext TEXT,
  proposed_name TEXT, rename_decision TEXT,
  tags TEXT, domain TEXT,
  content_preview TEXT,
  sidecar_mtime REAL DEFAULT 0,
  size INTEGER DEFAULT 0, mtime REAL DEFAULT 0,
  sha256 TEXT DEFAULT '');
CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5(
  name, path, tags, domain, content,
  tokenize='porter');
"""

TEXT_EXT = {"md", "txt", "html", "htm", "json", "py", "js", "ts", "yaml",
            "yml", "csv", "tex", "lean", "sh", "bat", "ps1", "toml", "ini",
            "xml", "rst", "sql", "css"}

DROP_PARTS = {"users", "david", "this pc", ""}


def scope_slug(root: Path) -> str:
    """h:/desktop -> h_desktop ; C:/Users/David/Downloads -> c_downloads.

    Long paths are truncated with a short path hash appended so two deep
    scopes can never collide (e.g. two temp dirs under the same tree)."""
    p = Path(root)
    parts = [p.drive.rstrip(":").lower()] if p.drive else []
    for part in p.parts[1:] if p.drive else p.parts:
        low = part.lower().strip()
        if low in DROP_PARTS or low.endswith(":"):
            continue
        parts.append(re.sub(r"[^a-z0-9]+", "_", low).strip("_"))
    slug = "_".join(x for x in parts if x)
    if len(slug) > 48:
        import hashlib
        slug = slug[:40].strip("_") + "_" + hashlib.sha1(
            str(p).lower().encode()).hexdigest()[:6]
    return slug or "scope"


def index_db_for(indexes_dir: Path, root: Path) -> Path:
    return Path(indexes_dir) / f"{scope_slug(Path(root))}.sqlite"


def connect(index_db: Path) -> sqlite3.Connection:
    index_db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(index_db))
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def _read_preview(path: Path, cap: int = 1500) -> str:
    if path.suffix.lower().lstrip(".") not in TEXT_EXT:
        return ""
    try:
        if path.stat().st_size > 300_000:
            return ""
        return path.read_text(encoding="utf-8", errors="replace")[:cap]
    except OSError:
        return ""


def _doc_row(record: dict[str, Any], sc: Path) -> tuple | None:
    src = record.get("source", {})
    fpath = src.get("path", "")
    if not fpath:
        return None
    f = Path(fpath)
    try:
        mtime = f.stat().st_mtime
        size = f.stat().st_size
    except OSError:
        mtime, size = 0, 0
    try:
        sc_mtime = sc.stat().st_mtime
    except OSError:
        sc_mtime = 0
    return (fpath, str(sc), f.name, str(f.parent), f.suffix.lower(),
            record.get("proposed_name", ""),
            record.get("rename_decision", ""),
            ",".join(record.get("tags", []) or []),
            record.get("domain", ""),
            record.get("content_preview", "") or _read_preview(f),
            sc_mtime, size, mtime, src.get("sha256", ""))


def _folder_row(doc: dict[str, Any], sc: Path) -> tuple:
    folder = doc.get("folder", {})
    fpath = folder.get("path", str(sc.parent))
    f = Path(fpath)
    return (fpath, str(sc), f.name, str(f.parent), "",
            "", "folder_doc", "",
            "", f"folder document · {folder.get('file_count', 0)} files",
            sc.stat().st_mtime if sc.exists() else 0, 0, 0, "")


def harvest_scope(root: Path, indexes_dir: Path,
                  on_progress=None) -> dict[str, Any]:
    """Walk *root*, upsert every folder.fis.json document into the scope DB.

    A folder document is the unit of indexing: if its mtime is unchanged its
    rows are left alone; otherwise all its rows are replaced atomically.
    """
    root = Path(root)
    index_db = index_db_for(indexes_dir, root)
    con = connect(index_db)
    known_mtime = {r["sidecar_path"]: r["sidecar_mtime"]
                   for r in con.execute(
                       "SELECT sidecar_path, MAX(sidecar_mtime) sidecar_mtime"
                       " FROM docs GROUP BY sidecar_path")}
    seen: set[str] = set()
    counts = {"added": 0, "updated": 0, "unchanged": 0, "docs": 0}
    removed = 0
    t0 = time.time()
    with con:
        for sc in root.rglob(FOLDER_DOC):
            sp = str(sc)
            seen.add(sp)
            try:
                mtime = sc.stat().st_mtime
                doc = json.loads(sc.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            rows = [_folder_row(doc, sc)]
            for record in doc.get("files", []):
                row = _doc_row(record, sc)
                if row:
                    rows.append(row)
            if known_mtime.get(sp) is not None and abs(known_mtime[sp] - mtime) < 1e-6:
                counts["unchanged"] += 1
                continue
            # replace all rows for this folder document
            ids = [r["id"] for r in con.execute(
                "SELECT id FROM docs WHERE sidecar_path=?", (sp,))]
            for rid in ids:
                con.execute("DELETE FROM docs_fts WHERE rowid=?", (rid,))
            con.execute("DELETE FROM docs WHERE sidecar_path=?", (sp,))
            for row in rows:
                cur = con.execute(
                    """INSERT INTO docs(path, sidecar_path, name, dir, ext,
                       proposed_name, rename_decision, tags, domain,
                       content_preview, sidecar_mtime, size, mtime, sha256)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", row)
                rid = cur.lastrowid
                con.execute(
                    "INSERT INTO docs_fts(rowid, name, path, tags, domain, content)"
                    " VALUES(?,?,?,?,?,?)", (rid, row[2], row[0], row[7], row[8], row[9]))
                counts["added"] += 1
            counts["docs"] += 1
            if counts["docs"] % 200 == 0 and on_progress:
                on_progress(docs=counts["docs"])
        for sp in known_mtime:
            if sp not in seen:
                ids = [r["id"] for r in con.execute(
                    "SELECT id FROM docs WHERE sidecar_path=?", (sp,))]
                for rid in ids:
                    con.execute("DELETE FROM docs_fts WHERE rowid=?", (rid,))
                con.execute("DELETE FROM docs WHERE sidecar_path=?", (sp,))
                removed += 1
    con.close()
    return {"index": index_db.name, "removed": removed,
            "seconds": round(time.time() - t0, 2), **counts}


def _fts_query(query: str) -> str:
    return " ".join(t + "*" for t in query.split() if t)


def _search_db(index_db: Path, fts_q: str, limit: int) -> list[dict[str, Any]]:
    if not Path(index_db).exists():
        return []
    con = connect(index_db)
    rows = con.execute(
        """SELECT d.*, bm25(docs_fts, 8.0, 4.0, 6.0, 3.0, 1.0) AS rank,
                  snippet(docs_fts, 4, '<mark>', '</mark>', ' … ', 12) AS snippet
           FROM docs_fts JOIN docs d ON d.id = docs_fts.rowid
           WHERE docs_fts MATCH ?
           ORDER BY rank LIMIT ?""", (fts_q, limit)).fetchall()
    con.close()
    return [dict(r) for r in rows]


def search(indexes_dir: Path, query: str, limit: int = 50) -> dict[str, Any]:
    """bm25-ranked search across every scope DB, best results first."""
    t0 = time.time()
    fts_q = _fts_query(query)
    if not fts_q:
        return {"results": [], "count": 0, "ms": 0, "scopes": []}
    results: list[dict[str, Any]] = []
    count = 0
    scopes: list[str] = []
    for db in sorted(Path(indexes_dir).glob("*.sqlite")):
        hits = _search_db(db, fts_q, limit)
        if not hits:
            continue
        scopes.append(db.stem)
        for h in hits:
            h["scope"] = db.stem
        count += len(hits)
        results.extend(hits)
    results.sort(key=lambda r: r["rank"])
    results = results[:limit]
    return {"results": results, "count": count,
            "ms": round((time.time() - t0) * 1000, 1),
            "scopes": scopes}


def stats(indexes_dir: Path) -> dict[str, Any]:
    out: dict[str, Any] = {"scopes": [], "docs": 0}
    for db in sorted(Path(indexes_dir).glob("*.sqlite")):
        con = connect(db)
        docs = con.execute("SELECT COUNT(*) c FROM docs").fetchone()["c"]
        exts = con.execute(
            "SELECT ext, COUNT(*) c FROM docs WHERE ext != ''"
            " GROUP BY ext ORDER BY c DESC LIMIT 8").fetchall()
        con.close()
        out["scopes"].append({
            "scope": db.stem, "docs": docs,
            "extensions": [{"ext": r["ext"] or "(none)", "count": r["c"]}
                           for r in exts]})
        out["docs"] += docs
    return out
