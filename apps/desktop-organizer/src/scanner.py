"""Observe-only scanner for Desktop Organizer.

Walks a scope, records every file and folder into the app SQLite inventory,
proposes renames (naming.py), writes .fis.json sidecars, and reports summary
counts. It never renames, moves, deletes, or edits anything it scans.

Hashing is lazy: files are grouped by (size, mtime) for duplicate detection,
and SHA-256 is only computed for files that share a size group.
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
try:
    from engine.fingerprint import sha256_file  # type: ignore
except Exception:  # fresh clone without engine on path
    def sha256_file(path: str, chunk: int = 1 << 20) -> str:
        import hashlib
        h = hashlib.sha256()
        with open(path, "rb") as f:
            while True:
                b = f.read(chunk)
                if not b:
                    break
                h.update(b)
        return h.hexdigest()

from . import classify
from . import naming, sidecar

TEXT_EXT = {"md", "txt", "html", "htm", "json", "py", "js", "ts", "yaml", "yml",
            "csv", "tex", "lean", "sh", "bat", "ps1", "toml", "ini", "xml",
            "rst", "sql", "css", "c", "cpp", "h"}

# Never descend into these (they are cataloged as protected folders, contents
# are not organization material and would swamp the proposals).
NO_DESCEND = {"node_modules", ".venv", "venv", "__pycache__", ".pytest_cache",
              ".mypy_cache", ".ruff_cache", ".idea", "$recycle.bin",
              "system volume information"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS scans(
  scan_id TEXT PRIMARY KEY,
  root TEXT NOT NULL,
  started_at TEXT, finished_at TEXT,
  files INTEGER DEFAULT 0, folders INTEGER DEFAULT 0, bytes INTEGER DEFAULT 0,
  duplicate_groups INTEGER DEFAULT 0, naming_anomalies INTEGER DEFAULT 0,
  protected_count INTEGER DEFAULT 0, changes_ready INTEGER DEFAULT 0,
  actions TEXT DEFAULT '',
  status TEXT DEFAULT 'running');
CREATE TABLE IF NOT EXISTS files(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  scan_id TEXT NOT NULL,
  path TEXT NOT NULL,
  dir TEXT, name TEXT, ext TEXT,
  size INTEGER DEFAULT 0, mtime REAL DEFAULT 0, sha256 TEXT DEFAULT '',
  is_dir INTEGER DEFAULT 0,
  protected INTEGER DEFAULT 0, protect_reason TEXT DEFAULT '',
  normalized_name TEXT DEFAULT '', smart_name TEXT DEFAULT '',
  proposed_name TEXT DEFAULT '', rename_score REAL DEFAULT 0,
  rename_decision TEXT DEFAULT '', rename_approved INTEGER DEFAULT 0,
  tags TEXT DEFAULT '', domain TEXT DEFAULT '',
  content_preview TEXT DEFAULT '',
  action TEXT DEFAULT '', target_dir TEXT DEFAULT '',
  sidecar TEXT DEFAULT '',
  UNIQUE(scan_id, path));
CREATE INDEX IF NOT EXISTS idx_files_scan ON files(scan_id);
CREATE INDEX IF NOT EXISTS idx_files_decision ON files(scan_id, rename_decision);
CREATE TABLE IF NOT EXISTS changesets(
  id TEXT PRIMARY KEY, scan_id TEXT, created_at TEXT, status TEXT,
  entries TEXT);
"""


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db_path))
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    cols = {r["name"] for r in con.execute("PRAGMA table_info(files)")}
    if "content_preview" not in cols:
        con.execute("ALTER TABLE files ADD COLUMN content_preview TEXT DEFAULT ''")
    if "action" not in cols:
        con.execute("ALTER TABLE files ADD COLUMN action TEXT DEFAULT ''")
    if "target_dir" not in cols:
        con.execute("ALTER TABLE files ADD COLUMN target_dir TEXT DEFAULT ''")
    if "law" not in cols:
        con.execute("ALTER TABLE files ADD COLUMN law TEXT DEFAULT ''")
    if "chi" not in cols:
        con.execute("ALTER TABLE files ADD COLUMN chi TEXT DEFAULT ''")
    if "me" not in cols:
        con.execute("ALTER TABLE files ADD COLUMN me TEXT DEFAULT ''")
    scan_cols = {r["name"] for r in con.execute("PRAGMA table_info(scans)")}
    if "actions" not in scan_cols:
        con.execute("ALTER TABLE scans ADD COLUMN actions TEXT DEFAULT ''")
    con.commit()
    return con


def read_text_preview(path: Path, cap: int = 2000) -> str:
    if path.suffix.lower().lstrip(".") not in TEXT_EXT:
        return ""
    try:
        if path.stat().st_size > 400_000:
            return ""
        return path.read_text(encoding="utf-8", errors="replace")[:cap]
    except OSError:
        return ""


def is_obsidian_scope(root: Path) -> bool:
    """Per David's ruling, per-file sidecars are reserved for Obsidian."""
    return "obsidian" in str(root).lower() or (Path(root) / ".obsidian").exists()


def resolve_sidecar_mode(root: Path, mode: str | None) -> str:
    """'folder' docs everywhere; per-file sidecars only in Obsidian scopes."""
    if mode in ("folder", "file", "both"):
        return mode
    return "both" if is_obsidian_scope(root) else "folder"


def organize_target(item: dict[str, Any]) -> str:
    """Organize action: move files into _by_type/<ext> beside their folder."""
    ext = (item.get("ext") or Path(item["name"]).suffix.lower().lstrip("."))
    group = ext if ext else "no_ext"
    return str(Path(item["dir"]) / "_by_type" / group)


def scan(root: Path, db_path: Path, *,
         write_sidecars: bool = True,
         sidecar_mode: str | None = None,
         smart: bool = True,
         hash_duplicates: bool = True,
         actions: list[str] | None = None,
         on_progress: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    root = Path(root)
    if not root.exists():
        raise FileNotFoundError(str(root))
    mode = resolve_sidecar_mode(root, sidecar_mode)
    actions = actions or ["rename"]
    con = connect(db_path)
    scan_id = uuid.uuid4().hex[:12]
    con.execute(
        "INSERT INTO scans(scan_id, root, started_at, actions, status) VALUES(?,?,?,?,?)",
        (scan_id, str(root), sidecar.utc_now(), ",".join(actions), "running"))
    con.commit()

    files: list[dict[str, Any]] = []
    folders: list[dict[str, Any]] = []
    total_bytes = 0
    seen = 0

    def emit(**kw: Any) -> None:
        if on_progress:
            on_progress(kw)

    emit(scan_id=scan_id, root=str(root), files_done=0)

    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = Path(dirpath).relative_to(root)
        parts = tuple(rel_dir.parts) if str(rel_dir) != "." else ()
        kept_dirs = []
        for d in sorted(dirnames):
            dparts = parts + (d,)
            reason = naming.protect_reason(dparts)
            full = Path(dirpath) / d
            folders.append({
                "path": str(full), "name": d, "dir": str(full.parent),
                "is_dir": 1, "size": 0, "mtime": full.stat().st_mtime
                if full.exists() else 0,
                "protected": 1 if reason else 0, "protect_reason": reason or "",
                "rel_parts": dparts,
            })
            if reason and d.lower() in NO_DESCEND:
                continue  # catalog the folder, do not descend
            kept_dirs.append(d)
        dirnames[:] = kept_dirs

        for fn in sorted(filenames):
            if fn.lower().endswith(sidecar.SIDECAR_SUFFIX):
                continue  # our own records are not organization material
            if fn.lower() == sidecar.FOLDER_DOC_NAME:
                continue
            full = Path(dirpath) / fn
            try:
                st = full.stat()
            except OSError:
                continue
            fparts = parts + (fn,)
            reason = naming.protect_reason(fparts)
            files.append({
                "path": str(full), "name": fn, "dir": str(full.parent),
                "is_dir": 0, "size": st.st_size, "mtime": st.st_mtime,
                "protected": 1 if reason else 0,
                "protect_reason": reason or "", "rel_parts": fparts,
            })
            total_bytes += st.st_size
            seen += 1
            if seen % 200 == 0:
                emit(files_done=seen, current_path=str(full))

    # Duplicate groups: same size, then hash to confirm.
    by_size: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for f in files:
        if f["size"] > 0:
            by_size[f["size"]].append(f)
    dup_groups = 0
    if hash_duplicates:
        for size, group in by_size.items():
            if len(group) < 2:
                continue
            hashes: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for f in group:
                try:
                    h = sha256_file(f["path"])
                except OSError:
                    continue
                f["sha256"] = h
                hashes[h].append(f)
            for h, members in hashes.items():
                if len(members) >= 2:
                    dup_groups += 1
                    for m in members:
                        m["tags"] = "duplicate"

    naming_anomalies = 0
    protected_count = 0
    changes_ready = 0

    def propose(item: dict[str, Any]) -> None:
        nonlocal naming_anomalies, protected_count, changes_ready
        if item["protected"]:
            protected_count += 1
            item.update(normalized_name=item["name"], proposed_name=item["name"],
                        rename_score=1.0, rename_decision="protected",
                        smart_name="", domain="", tags="", law="", chi="", me="")
            return
        sample = "" if item["is_dir"] else read_text_preview(Path(item["path"]))
        prop = naming.propose_name(item["name"], item["rel_parts"], sample,
                                   smart=smart)
        item["content_preview"] = sample
        # real FIS classification + Master Equation naming context
        cls = classify.classify_text(sample) if sample else {}
        law = cls.get("law", "")
        chi = cls.get("chi", {})
        me = classify.me_context(Path(item["path"])) if sample else {}
        domain = cls.get("domain") or prop.domain
        if me.get("me_primary") and prop.decision.startswith("propose"):
            prop = naming.Proposal(
                prop.original, prop.normalized, prop.smart,
                classify.me_enrich_name(prop.proposed, me["me_primary"]),
                prop.score, prop.decision, prop.reason + "; ME context",
                prop.tags, domain)
        item["law"] = law
        item["chi"] = json.dumps(chi) if chi else ""
        item["me"] = json.dumps(me) if me else ""
        existing = [t for t in (item.get("tags") or "").split(",") if t]
        extra = ([law] if law else []) + [f"chi_{k}" for k in chi]
        merged = sorted(set(prop.tags) | set(existing) | set(extra))
        item.update(
            normalized_name=prop.normalized, smart_name=prop.smart or "",
            proposed_name=prop.proposed, rename_score=prop.score,
            rename_decision=prop.decision, domain=domain,
            tags=",".join(merged),
        )
        if prop.decision in ("propose_normalize", "propose_smart"):
            naming_anomalies += 1
            changes_ready += 1

    for item in folders + files:
        propose(item)

    # requested actions become per-item defaults; the user refines in GUI
    for item in folders + files:
        item.setdefault("action", "")
        item.setdefault("target_dir", "")
        if item["protected"] or item["is_dir"]:
            continue
        if "delete" in actions:
            item["action"] = ""          # delete is always chosen per item
        if "organize" in actions:
            tgt = organize_target(item)
            if tgt.lower() != item["dir"].lower():
                item["action"] = "move"
                item["target_dir"] = tgt
                if "rename" not in actions:
                    item["proposed_name"] = item["name"]  # move only, keep names
        elif "rename" in actions and item["rename_decision"].startswith("propose_"):
            item["action"] = item.get("action") or "rename"

    for item in folders + files:
        sc = ""
        if write_sidecars and not item["is_dir"]:
            record = sidecar.build_record(
                Path(item["path"]), root, {
                    "original": item["name"], "normalized": item["normalized_name"],
                    "smart": item["smart_name"] or None,
                    "proposed": item["proposed_name"],
                    "decision": item["rename_decision"],
                    "score": item["rename_score"],
                    "reason": item["protect_reason"],
                    "tags": [t for t in item["tags"].split(",") if t],
                    "domain": item["domain"],
                    "law": item.get("law", ""),
                    "chi": json.loads(item["chi"]) if item.get("chi") else {},
                    "me": json.loads(item["me"]) if item.get("me") else {},
                    "lane": "HOLD" if item["protected"] else "READY",
                },
                sha256=item.get("sha256", ""), size=item["size"],
                mtime=item["mtime"], content_preview=item.get("content_preview", ""))
            item["record"] = record
            if mode in ("file", "both"):
                try:
                    sc = str(sidecar.write_sidecar(Path(item["path"]), record))
                except OSError:
                    sc = ""
        item["sidecar"] = sc

    if write_sidecars and mode in ("folder", "both"):
        write_folder_docs(root, folders, files, actions=actions)

    with con:
        for item in folders + files:
            con.execute(
                """INSERT OR REPLACE INTO files
                   (scan_id, path, dir, name, ext, size, mtime, sha256, is_dir,
                    protected, protect_reason, normalized_name, smart_name,
                    proposed_name, rename_score, rename_decision, tags, domain,
                    content_preview, action, target_dir, law, chi, me, sidecar)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (scan_id, item["path"], item["dir"],
                 item["name"], Path(item["name"]).suffix.lower(),
                 item["size"], item["mtime"], item.get("sha256", ""),
                 item["is_dir"], item["protected"], item["protect_reason"],
                 item["normalized_name"], item["smart_name"],
                 item["proposed_name"], item["rename_score"],
                 item["rename_decision"], item["tags"], item["domain"],
                 item.get("content_preview", ""), item.get("action", ""),
                 item.get("target_dir", ""), item.get("law", ""),
                 item.get("chi", ""), item.get("me", ""), item["sidecar"]))
        con.execute(
            """UPDATE scans SET finished_at=?, files=?, folders=?, bytes=?,
               duplicate_groups=?, naming_anomalies=?, protected_count=?,
               changes_ready=?, status='complete' WHERE scan_id=?""",
            (sidecar.utc_now(), len(files), len(folders), total_bytes,
             dup_groups, naming_anomalies, protected_count, changes_ready,
             scan_id))
    con.close()

    summary = {
        "scan_id": scan_id, "root": str(root),
        "files_scanned": len(files), "folders_scanned": len(folders),
        "bytes": total_bytes, "duplicate_groups": dup_groups,
        "naming_anomalies": naming_anomalies, "protected_count": protected_count,
        "changes_ready": changes_ready,
    }
    emit(files_done=seen, finished=True, **summary)
    return summary


def write_folder_docs(root: Path, folders: list[dict[str, Any]],
                      files: list[dict[str, Any]],
                      actions: list[str] | None = None,
                      outcome: dict[str, Any] | None = None) -> list[Path]:
    """Write one folder.fis.json per folder (plus the root) holding the file
    records and subfolder proposals for that folder. The document always
    records which actions were requested and, after an apply, the outcome."""
    by_dir_files: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_dir_subs: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for f in files:
        by_dir_files[f["dir"]].append(f)
    for d in folders:
        by_dir_subs[d["dir"]].append(d)
    written: list[Path] = []
    targets = [Path(root)] + [Path(d["path"]) for d in folders]
    for folder in targets:
        entries = by_dir_files.get(str(folder), [])
        subs = by_dir_subs.get(str(folder), [])
        sub_props = [{
            "name": s["name"], "proposed_name": s["proposed_name"],
            "rename_decision": s["rename_decision"],
            "rename_score": s["rename_score"],
            "protected": bool(s["protected"]),
            "reason": s["protect_reason"],
        } for s in subs]
        recs = []
        for e in entries:
            rec = e.get("record")
            if rec is None:
                rec = sidecar.build_record(
                    Path(e["path"]), root, {
                        "original": e["name"],
                        "normalized": e["normalized_name"],
                        "smart": e["smart_name"] or None,
                        "proposed": e["proposed_name"],
                        "decision": e["rename_decision"],
                        "score": e["rename_score"],
                        "reason": e["protect_reason"],
                        "tags": [t for t in e["tags"].split(",") if t],
                        "domain": e["domain"],
                        "law": e.get("law", ""),
                        "chi": json.loads(e["chi"]) if e.get("chi") else {},
                        "me": json.loads(e["me"]) if e.get("me") else {},
                        "lane": "HOLD" if e["protected"] else "READY",
                    },
                    sha256=e.get("sha256", ""), size=e["size"],
                    mtime=e["mtime"],
                    content_preview=e.get("content_preview", ""))
            recs.append(rec)
        doc = sidecar.build_folder_record(folder, root, files=recs,
                                          subfolders=sub_props)
        if actions is not None:
            doc["actions"] = {"requested": list(actions)}
        if outcome is not None:
            doc.setdefault("actions", {})["outcome"] = outcome
        if Path(folder) == Path(root):
            doc["lossless_summary"] = classify.build_lossless_summary(
                Path(root), files, folders, actions)
        try:
            written.append(sidecar.write_folder_doc(folder, doc))
        except OSError:
            pass
    return written


def refresh_folder_docs(root: Path, db_path: Path, scan_id: str,
                        outcome: dict[str, Any] | None = None) -> int:
    """Regenerate folder documents from the latest scan rows (post-apply).
    Records the requested actions and, when given, the apply outcome."""
    con = connect(db_path)
    rows = [dict(r) for r in con.execute(
        "SELECT * FROM files WHERE scan_id=?", (scan_id,))]
    scan = con.execute("SELECT actions FROM scans WHERE scan_id=?",
                       (scan_id,)).fetchone()
    con.close()
    actions = (scan["actions"] or "").split(",") if scan and scan["actions"] else []
    folders = [{**r} for r in rows if r["is_dir"]]
    files = [{**r} for r in rows if not r["is_dir"]]
    return len(write_folder_docs(Path(root), folders, files,
                                 actions=actions, outcome=outcome))


def list_scans(db_path: Path, limit: int = 20) -> list[dict[str, Any]]:
    if not Path(db_path).exists():
        return []
    con = connect(db_path)
    rows = con.execute(
        "SELECT * FROM scans ORDER BY started_at DESC LIMIT ?",
        (limit,)).fetchall()
    con.close()
    return [dict(r) for r in rows]


def get_scan(db_path: Path, scan_id: str) -> dict[str, Any] | None:
    con = connect(db_path)
    row = con.execute("SELECT * FROM scans WHERE scan_id=?",
                      (scan_id,)).fetchone()
    con.close()
    return dict(row) if row else None


def proposals(db_path: Path, scan_id: str, decision: str = "",
              approved: str = "") -> list[dict[str, Any]]:
    con = connect(db_path)
    q = "SELECT * FROM files WHERE scan_id=?"
    args: list[Any] = [scan_id]
    if decision:
        q += " AND rename_decision=?"
        args.append(decision)
    if approved == "yes":
        q += " AND rename_approved=1"
    elif approved == "no":
        q += " AND rename_approved=0"
    q += " ORDER BY path"
    rows = con.execute(q, args).fetchall()
    con.close()
    return [dict(r) for r in rows]
