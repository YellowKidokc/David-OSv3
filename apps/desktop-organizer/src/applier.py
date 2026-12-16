"""Approval-bound rename applier with simulate, changeset ledger, and undo.

Mirrors engine/rename_applier.py semantics: mutation requires an explicit
confirm, every rename is recorded, and undo restores the exact prior state.
Sidecars ride along with their files. Windows case-only renames go through a
two-step temporary rename because the filesystem is case-insensitive.
"""
from __future__ import annotations

import json
import os
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from . import sidecar

from .scanner import connect


def _collision_free(target: Path, reserved: set[str] | None = None) -> Path:
    """Return target, or target with _N counter if the name is taken —
    on disk, beside an existing sidecar, or in the reserved plan set."""
    reserved = reserved or set()

    def free(p: Path) -> bool:
        return (not p.exists()
                and not Path(str(p) + sidecar.SIDECAR_SUFFIX).exists()
                and str(p) not in reserved)

    if free(target):
        return target
    stem, suffix = target.stem, target.suffix
    n = 2
    while True:
        cand = target.with_name(f"{stem}_{n}{suffix}")
        if free(cand):
            return cand
        n += 1


def _rename(src: Path, dst: Path) -> None:
    if src.name.lower() == dst.name.lower() and src.name != dst.name:
        tmp = src.with_name(src.name + ".__river_tmp__")
        os.replace(src, tmp)
        os.replace(tmp, dst)
    else:
        os.replace(src, dst)


def _move_sidecar(src: Path, dst: Path) -> tuple[Path, Path] | None:
    sc_src = sidecar.sidecar_path_for(src)
    if not sc_src.exists():
        return None
    sc_dst = sidecar.sidecar_path_for(dst)
    _rename(sc_src, sc_dst)
    _fix_record_path(sc_dst, dst)
    return sc_src, sc_dst


def _fix_record_path(sc: Path, target: Path) -> None:
    """Point a sidecar's source at its file's real location."""
    rec = sidecar.read_sidecar(sc)
    if rec is None:
        try:
            os.utime(sc)
        except OSError:
            pass
        return
    src_info = rec.setdefault("source", {})
    if (src_info.get("path") != str(target)
            or src_info.get("name") != target.name):
        src_info["path"] = str(target)
        src_info["name"] = target.name
        rec["timestamp"] = sidecar.utc_now()
        sidecar.write_sidecar(target, rec)


def _reconcile_folder(dst: Path) -> None:
    """After a folder rename, fix every descendant sidecar's source.path."""
    for sc in dst.rglob(f"*{sidecar.SIDECAR_SUFFIX}"):
        _fix_record_path(sc, Path(str(sc)[: -len(sidecar.SIDECAR_SUFFIX)]))


def simulate(db_path: Path, scan_id: str) -> dict[str, Any]:
    """Dry-run of every approved, applicable action. No filesystem writes."""
    con = connect(db_path)
    rows = con.execute(
        """SELECT * FROM files WHERE scan_id=? AND rename_approved=1
           AND protected=0
           AND (action IN ('rename','move','delete')
                OR (action='' AND rename_decision IN ('propose_normalize','propose_smart')))
           ORDER BY path""",
        (scan_id,)).fetchall()
    con.close()
    ops = []
    planned: set[str] = set()
    # Deepest paths first so children are settled before their parent
    # folder changes shape underneath them.
    ordered = sorted(rows, key=lambda r: -len(Path(r["path"]).parts))
    for r in ordered:
        action = r["action"] or "rename"
        if r["is_dir"] and action in ("move", "delete"):
            action = "rename"   # folders are renamed only, never moved/deleted
        src = Path(r["path"])
        if not src.exists():
            ops.append({"src": str(src), "dst": "", "status": "missing",
                        "action": action, "reason": "source no longer exists"})
            continue
        if action == "delete":
            qdir = src.parent / "_fis_quarantine" / scan_id
            target = _collision_free(qdir / src.name, planned)
        elif action == "move":
            name = r["proposed_name"] or r["name"]
            target = _collision_free(Path(r["target_dir"]) / name, planned)
        else:
            target = _collision_free(src.with_name(r["proposed_name"]), planned)
        planned.add(str(target))
        sc = sidecar.sidecar_path_for(src)
        ops.append({
            "src": str(src), "dst": str(target),
            "src_sidecar": str(sc) if sc.exists() else "",
            "dst_sidecar": str(sidecar.sidecar_path_for(target)),
            "action": action, "decision": r["rename_decision"],
            "score": r["rename_score"], "is_dir": r["is_dir"],
            "status": "ready",
        })
    return {"scan_id": scan_id, "ops": ops,
            "ready": sum(1 for o in ops if o["status"] == "ready")}


def _rewrite_paths(con: sqlite3.Connection, scan_id: str,
                   entries: list[dict[str, Any]]) -> None:
    """Recompute scan rows' path/dir after renames, using applied mappings.

    Folder mappings apply shallowest-first so nested renames compose.
    """
    applied = [e for e in entries if e.get("applied")]
    file_maps = {e["src"]: e["dst"] for e in applied}
    folder_maps = sorted(((e["src"], e["dst"]) for e in applied
                          if e.get("is_dir")),
                         key=lambda t: len(Path(t[0]).parts))

    def remap(p: str) -> str:
        if p in file_maps:
            p = file_maps[p]
        for src, dst in folder_maps:
            if p == src or p.startswith(src + os.sep):
                p = dst + p[len(src):]
        return p

    rows = con.execute("SELECT id, path, dir FROM files WHERE scan_id=?",
                       (scan_id,)).fetchall()
    for r in rows:
        new_path, new_dir = remap(r["path"]), remap(r["dir"])
        if new_path != r["path"] or new_dir != r["dir"]:
            name = Path(new_path).name
            con.execute("UPDATE files SET path=?, dir=?, name=? WHERE id=?",
                        (new_path, new_dir, name, r["id"]))


def apply(db_path: Path, scan_id: str, *, confirm: bool = False,
          receipts_dir: Path | None = None) -> dict[str, Any]:
    """Apply approved renames. Requires confirm=True — this is the one
    function in the app that mutates the scanned tree, and only renames."""
    if not confirm:
        raise PermissionError("apply requires confirm=True (GUI confirm button)")
    plan = simulate(db_path, scan_id)
    cs_id = uuid.uuid4().hex[:12]
    entries: list[dict[str, Any]] = []
    for op in plan["ops"]:
        if op["status"] != "ready":
            entries.append({**op, "applied": False})
            continue
        src, dst = Path(op["src"]), Path(op["dst"])
        try:
            if op.get("action") in ("delete", "move"):
                dst.parent.mkdir(parents=True, exist_ok=True)
            was_dir = src.is_dir()
            sc_moved = _move_sidecar(src, dst)
            _rename(src, dst)
            if was_dir:
                _reconcile_folder(dst)
            entries.append({**op, "applied": True,
                            "sidecar_moved": bool(sc_moved)})
        except OSError as e:
            entries.append({**op, "applied": False, "error": str(e)})

    con = connect(db_path)
    with con:
        con.execute(
            "INSERT INTO changesets(id, scan_id, created_at, status, entries)"
            " VALUES(?,?,?,?,?)",
            (cs_id, scan_id, sidecar.utc_now(), "applied",
             json.dumps(entries, indent=1)))
        _rewrite_paths(con, scan_id, entries)
    con.close()

    if receipts_dir:
        receipts_dir = Path(receipts_dir)
        receipts_dir.mkdir(parents=True, exist_ok=True)
        (receipts_dir / f"changeset_{cs_id}.json").write_text(
            json.dumps({"changeset": cs_id, "scan_id": scan_id,
                        "entries": entries}, indent=1), encoding="utf-8")

    applied = [e for e in entries if e.get("applied")]
    return {"changeset": cs_id, "applied": len(applied),
            "failed": len(entries) - len(applied), "entries": entries}


def undo(db_path: Path, changeset_id: str) -> dict[str, Any]:
    """Reverse a changeset: rename everything back, sidecars included."""
    con = connect(db_path)
    row = con.execute("SELECT * FROM changesets WHERE id=?",
                      (changeset_id,)).fetchone()
    if not row:
        con.close()
        raise KeyError(f"changeset {changeset_id} not found")
    if row["status"] == "undone":
        con.close()
        return {"changeset": changeset_id, "restored": 0,
                "message": "changeset was already undone"}
    entries = json.loads(row["entries"])
    restored = 0
    errors: list[str] = []
    for e in reversed(entries):
        if not e.get("applied"):
            continue
        dst, src = Path(e["dst"]), Path(e["src"])
        try:
            if src.exists():
                raise OSError(f"original path occupied: {src}")
            _move_sidecar(dst, src) if e.get("dst_sidecar") else None
            _rename(dst, src)
            restored += 1
        except OSError as ex:
            errors.append(f"{dst}: {ex}")
    with con:
        con.execute("UPDATE changesets SET status=? WHERE id=?",
                    ("undone", changeset_id))
        # reverse the path mappings (dst -> src)
        reversed_entries = [{"src": e["dst"], "dst": e["src"],
                             "applied": e.get("applied"),
                             "is_dir": e.get("is_dir")} for e in entries]
        _rewrite_paths(con, row["scan_id"], reversed_entries)
    con.close()
    return {"changeset": changeset_id, "restored": restored, "errors": errors}


def set_action(db_path: Path, scan_id: str, ids: list[int], action: str,
               target_dir: str = "") -> int:
    """Set per-item action: '' | 'rename' | 'move' | 'delete'."""
    assert action in ("", "rename", "move", "delete")
    con = connect(db_path)
    n = 0
    with con:
        for i in ids:
            cur = con.execute(
                "UPDATE files SET action=?, target_dir=?,"
                " rename_approved = CASE WHEN ?='' THEN rename_approved ELSE 1 END"
                " WHERE scan_id=? AND id=?",
                (action, target_dir if action == "move" else "",
                 action, scan_id, i))
            n += cur.rowcount
    con.close()
    return n


def decide(db_path: Path, scan_id: str, ids: list[int] | None = None,
           paths: list[str] | None = None, *, approved: bool) -> int:
    """Mark proposals approved or hold (rename_approved 1/0)."""
    con = connect(db_path)
    n = 0
    with con:
        if ids is not None:
            for i in ids:
                cur = con.execute(
                    "UPDATE files SET rename_approved=? WHERE scan_id=? AND id=?",
                    (1 if approved else 0, scan_id, i))
                n += cur.rowcount
        elif paths is not None:
            for p in paths:
                cur = con.execute(
                    "UPDATE files SET rename_approved=? WHERE scan_id=? AND path=?",
                    (1 if approved else 0, scan_id, p))
                n += cur.rowcount
                sidecar.merge_approval(Path(p), approved)
    con.close()
    return n
