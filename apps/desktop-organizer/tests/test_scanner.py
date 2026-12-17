import json
import sys
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))

from src import scanner, sidecar  # noqa: E402


@pytest.fixture()
def tree(tmp_path):
    root = tmp_path / "scope"
    root.mkdir()
    (root / "My File.txt").write_text("hello world", encoding="utf-8")
    (root / "Report FINAL 2026-07.docx").write_bytes(b"fake docx bytes")
    (root / "Report FINAL 2026-07 (1).docx").write_bytes(b"fake docx bytes")
    (root / "clean_name.md").write_text("# clean", encoding="utf-8")
    sub = root / "Sub Folder"
    sub.mkdir()
    (sub / "IMG_0001 copy.jpg").write_bytes(b"\xff\xd8\xff")
    (sub / ".git").mkdir()
    (sub / ".git" / "config").write_text("[core]", encoding="utf-8")
    return root


def test_scan_summary_and_folder_docs(tree, tmp_path):
    db = tmp_path / "inventory.sqlite"
    summary = scanner.scan(tree, db)
    assert summary["files_scanned"] == 6
    assert summary["protected_count"] >= 2
    assert summary["naming_anomalies"] >= 3
    assert summary["duplicate_groups"] == 1
    # regular scope: folder document, NO per-file sidecars
    doc = sidecar.read_folder_doc(tree)
    assert doc is not None
    names = {f["source"]["name"] for f in doc["files"]}
    assert "My File.txt" in names
    rec = next(f for f in doc["files"] if f["source"]["name"] == "My File.txt")
    assert rec["proposed_name"] == "my_file.txt"
    assert rec["rename_decision"] == "propose_normalize"
    per_file = [p for p in tree.glob("*.fis.json")
                if p.name != sidecar.FOLDER_DOC_NAME]
    assert not per_file  # no per-file sidecars in regular scopes
    # subfolder document too
    sub_doc = sidecar.read_folder_doc(tree / "Sub Folder")
    assert any(f["source"]["name"] == "IMG_0001 copy.jpg" for f in sub_doc["files"])


def test_obsidian_scope_writes_sidecars(tmp_path):
    root = tmp_path / "Obsidian"
    root.mkdir()
    (root / ".obsidian").mkdir()
    (root / "My Note.md").write_text("note", encoding="utf-8")
    db = tmp_path / "inventory.sqlite"
    scanner.scan(root, db)
    assert (root / "My Note.md.fis.json").exists()
    assert (root / "folder.fis.json").exists()


def test_scan_is_observe_only(tree, tmp_path):
    before = sorted(p.name for p in tree.rglob("*"))
    scanner.scan(tree, tmp_path / "inventory.sqlite")
    after = sorted(p.name for p in tree.rglob("*"))
    new_files = set(after) - set(before)
    assert all(n == "folder.fis.json" for n in new_files)


def test_git_contents_protected(tree, tmp_path):
    db = tmp_path / "inventory.sqlite"
    scanner.scan(tree, db)
    props = scanner.proposals(db, scanner.list_scans(db)[0]["scan_id"])
    git_conf = [p for p in props if p["name"] == "config" and ".git" in p["dir"]]
    assert git_conf and git_conf[0]["protected"] == 1


def test_duplicate_tagged(tree, tmp_path):
    db = tmp_path / "inventory.sqlite"
    summary = scanner.scan(tree, db)
    props = scanner.proposals(db, summary["scan_id"])
    dupes = [p for p in props if "duplicate" in (p["tags"] or "")]
    assert len(dupes) == 2


def test_rescan_replaces_rows(tree, tmp_path):
    db = tmp_path / "inventory.sqlite"
    s1 = scanner.scan(tree, db)
    s2 = scanner.scan(tree, db)
    con = scanner.connect(db)
    n1 = con.execute("SELECT COUNT(*) c FROM files WHERE scan_id=?",
                     (s1["scan_id"],)).fetchone()["c"]
    n2 = con.execute("SELECT COUNT(*) c FROM files WHERE scan_id=?",
                     (s2["scan_id"],)).fetchone()["c"]
    con.close()
    assert n1 == n2


def test_refresh_folder_docs_after_apply(tree, tmp_path):
    from src import applier
    db = tmp_path / "inventory.sqlite"
    summary = scanner.scan(tree, db)
    ids = [p["id"] for p in scanner.proposals(db, summary["scan_id"])
           if p["rename_decision"].startswith("propose_")]
    applier.decide(db, summary["scan_id"], ids=ids, approved=True)
    res = applier.apply(db, summary["scan_id"], confirm=True)
    assert res["applied"] == len(ids)
    n = scanner.refresh_folder_docs(tree, db, summary["scan_id"])
    assert n >= 2
    doc = sidecar.read_folder_doc(tree)
    names = {f["source"]["name"] for f in doc["files"]}
    assert "my_file.txt" in names  # renamed file reflected in folder doc
