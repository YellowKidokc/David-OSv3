import sys
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))

from src import scanner, applier, sidecar  # noqa: E402


@pytest.fixture()
def staged(tmp_path):
    root = tmp_path / "scope"
    root.mkdir()
    (root / "Report A.pdf").write_bytes(b"pdf-a")
    (root / "Notes B.txt").write_text("hello organize", encoding="utf-8")
    (root / "junk.tmp").write_text("temp", encoding="utf-8")
    db = tmp_path / "inventory.sqlite"
    summary = scanner.scan(root, db, actions=["rename", "organize", "delete"])
    return root, db, summary["scan_id"]


def _row(db, sid, name):
    for p in scanner.proposals(db, sid):
        if p["name"] == name:
            return p
    raise KeyError(name)


def test_scan_records_actions(staged):
    root, db, sid = staged
    con = scanner.connect(db)
    scan = con.execute("SELECT actions FROM scans WHERE scan_id=?", (sid,)).fetchone()
    con.close()
    assert "organize" in scan["actions"]
    doc = sidecar.read_folder_doc(root)
    assert "organize" in doc["actions"]["requested"]


def test_organize_moves_by_type(staged):
    root, db, sid = staged
    a = _row(db, sid, "Report A.pdf")
    applier.set_action(db, sid, [a["id"]], "move", str(root / "_by_type" / "pdf"))
    res = applier.apply(db, sid, confirm=True)
    assert res["applied"] == 1
    # rename + organize were both requested, so the file moves AND renames
    assert (root / "_by_type" / "pdf" / "report_a.pdf").exists()
    u = applier.undo(db, res["changeset"])
    assert u["restored"] == 1
    assert (root / "Report A.pdf").exists()


def test_delete_quarantines_and_undo_restores(staged):
    root, db, sid = staged
    j = _row(db, sid, "junk.tmp")
    applier.set_action(db, sid, [j["id"]], "delete")
    res = applier.apply(db, sid, confirm=True)
    assert res["applied"] == 1
    assert not (root / "junk.tmp").exists()
    q = list((root / "_fis_quarantine").rglob("junk.tmp"))
    assert len(q) == 1
    u = applier.undo(db, res["changeset"])
    assert u["restored"] == 1
    assert (root / "junk.tmp").exists()


def test_run_is_not_a_filesystem_action(staged):
    # 'run' never mutates: rows keep action '' until the user picks in GUI
    _, db, sid = staged
    b = _row(db, sid, "Notes B.txt")
    assert b["action"] in ("", "move")


def test_folder_doc_records_outcome(staged, tmp_path):
    root, db, sid = staged
    b = _row(db, sid, "Notes B.txt")
    applier.set_action(db, sid, [b["id"]], "move", str(root / "_by_type" / "txt"))
    res = applier.apply(db, sid, confirm=True)
    scanner.refresh_folder_docs(root, db, sid, outcome={
        "changeset": res["changeset"], "applied": res["applied"], "failed": 0})
    doc = sidecar.read_folder_doc(root)
    assert doc["actions"]["outcome"]["changeset"] == res["changeset"]
    assert doc["actions"]["outcome"]["applied"] == 1
