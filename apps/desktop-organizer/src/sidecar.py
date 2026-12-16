"""FIS sidecar documents (.fis.json) — the per-file records David searches.

A sidecar is an additive proposal document that lives next to its file. It is
never a source of truth about the file's content and never modifies the file.
Field names overlap with engine/sidecar_writer.py (proposed_name, rename_score,
rename_decision, rename_approved, tags, domain, admission) so the two writers
stay compatible.
"""
from __future__ import annotations

import json
import os
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SIDECAR_SUFFIX = ".fis.json"
FOLDER_DOC_NAME = "folder.fis.json"
SCHEMA_VERSION = "desktop-organizer/fis-doc/v1"
FOLDER_SCHEMA_VERSION = "desktop-organizer/fis-folder/v1"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sidecar_path_for(path: Path) -> Path:
    return Path(str(path) + SIDECAR_SUFFIX)


def build_record(path: Path, root: Path, proposal: dict[str, Any],
                 *, sha256: str = "", size: int = 0, mtime: float = 0.0,
                 content_preview: str = "", write_decision: str = "READY") -> dict[str, Any]:
    rel = ""
    try:
        rel = str(path.relative_to(root))
    except ValueError:
        rel = str(path)
    record = {
        "schema_version": SCHEMA_VERSION,
        "work_id": uuid.uuid4().hex[:12],
        "source": {
            "root": str(root),
            "path": str(path),
            "rel_path": rel,
            "name": path.name,
            "ext": path.suffix.lower(),
            "size_bytes": size,
            "sha256": sha256,
            "mtime": mtime,
        },
        "original_name": proposal.get("original", path.name),
        "normalized_name": proposal.get("normalized", ""),
        "smart_name": proposal.get("smart"),
        "proposed_name": proposal.get("proposed", path.name),
        "rename_decision": proposal.get("decision", "no_change"),
        "rename_score": proposal.get("score", 0.0),
        "rename_approved": proposal.get("approved", False),
        "rename_reason": proposal.get("reason", ""),
        "tags": proposal.get("tags", []),
        "domain": proposal.get("domain", ""),
        "law": proposal.get("law", ""),
        "chi_score": proposal.get("chi", {}) or {},
        "me_context": proposal.get("me", {}) or {},
        "classification": {
            "domain": proposal.get("domain", ""),
            "law": proposal.get("law", ""),
            "chi": proposal.get("chi", {}) or {},
            "engine": "fis_classifier + me_rename_bridge (lazy)",
        },
        "content_preview": content_preview[:500],
        "admission": {"lane": proposal.get("lane", write_decision)},
        "timestamp": utc_now(),
        "engine": {"app": "desktop-organizer", "schema": SCHEMA_VERSION},
    }
    return record


def write_sidecar(path: Path, record: dict[str, Any]) -> Path:
    """Atomically write the sidecar document for *path*."""
    sc = sidecar_path_for(path)
    fd, tmp = tempfile.mkstemp(prefix=sc.name, suffix=".tmp", dir=str(sc.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(record, f, indent=2, ensure_ascii=False, sort_keys=True)
            f.write("\n")
        os.replace(tmp, sc)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return sc


def read_sidecar(path_or_sidecar: Path) -> dict[str, Any] | None:
    p = Path(path_or_sidecar)
    sc = p if p.name.endswith(SIDECAR_SUFFIX) else sidecar_path_for(p)
    try:
        return json.loads(sc.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def merge_approval(path: Path, approved: bool) -> dict[str, Any] | None:
    """Set rename_approved on an existing sidecar; returns the record."""
    sc = sidecar_path_for(path)
    record = read_sidecar(sc)
    if record is None:
        return None
    record["rename_approved"] = bool(approved)
    record["timestamp"] = utc_now()
    write_sidecar(path, record)
    return record


def folder_doc_path(folder: Path) -> Path:
    return folder / FOLDER_DOC_NAME


def build_folder_record(folder: Path, root: Path, *,
                        files: list[dict[str, Any]],
                        subfolders: list[dict[str, Any]]) -> dict[str, Any]:
    """One FIS document per folder, holding every file record in it.

    This is the unit the SQLite harvester reads — regular scopes (Desktop,
    Documents, Downloads, OneDrive) get folder documents only; per-file
    sidecars are reserved for Obsidian scopes.
    """
    try:
        rel = str(folder.relative_to(root))
    except ValueError:
        rel = str(folder)
    return {
        "schema_version": FOLDER_SCHEMA_VERSION,
        "root": str(root),
        "folder": {
            "path": str(folder),
            "rel_path": rel,
            "name": folder.name,
            "file_count": len(files),
            "subfolder_count": len(subfolders),
        },
        "files": files,
        "subfolders": subfolders,
        "timestamp": utc_now(),
        "engine": {"app": "desktop-organizer", "schema": FOLDER_SCHEMA_VERSION},
    }


def write_folder_doc(folder: Path, record: dict[str, Any]) -> Path:
    fd = folder_doc_path(folder)
    fd.parent.mkdir(parents=True, exist_ok=True)
    fd.write_text(json.dumps(record, indent=2, ensure_ascii=False,
                             sort_keys=True) + "\n", encoding="utf-8")
    return fd


def read_folder_doc(folder_or_doc: Path) -> dict[str, Any] | None:
    p = Path(folder_or_doc)
    fd = p if p.name == FOLDER_DOC_NAME else folder_doc_path(p)
    try:
        return json.loads(fd.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
