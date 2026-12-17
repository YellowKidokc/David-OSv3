import sys
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))

from src import applier, scanner, sidecar  # noqa: E402


@pytest.fixture()
def scanned(tmp_path):
    root = tmp_path / "scope"
    root.mkdir()
    (root / "My File.txt").write_text("hello", encoding="utf-8")
    (root / "UPPER CASE.md").write_text("# x", encoding="utf-8")
    (root / "keep.txt").write_text("clean", encoding="utf-8")
    db = tmp_path / "inventory.sqlite"
    summary = scanner.scan(root, db)
    return root, db, summary["scan_id"]


def _ids_of_props(db, scan_id):
    return [p["id"] for p in scanner.proposals(db, scan_id)
            if p["rename_decision"].startswith("propose_")]


def test_apply_requires_confirm(scanned):
    _, db, sid = scanned
    with pytest.raises(PermissionError):
        applier.apply(db, sid)


def test_apply_and_undo(scanned, tmp_path):
    root, db, sid = scanned
    ids = _ids_of_props(db, sid)
    assert ids
    applier.decide(db, sid, ids=ids, approved=True)
    plan = applier.simulate(db, sid)
    assert plan["ready"] == len(ids)
    result = applier.apply(db, sid, confirm=True,
                           receipts_dir=tmp_path / "receipts")
    assert result["applied"] == len(ids)
    assert (root / "my_file.txt").exists()
    assert (root / "upper_case.md").exists()
    assert (root / "keep.txt").exists()
    assert not (root / "My File.txt").exists()
    # folder document rides along; server refreshes it after apply
    scanner.refresh_folder_docs(root, db, sid)
    doc = sidecar.read_folder_doc(root)
    names = {f["source"]["name"] for f in doc["files"]}
    assert "my_file.txt" in names and "upper_case.md" in names
    per_file = [p for p in root.glob("*.fis.json")
                if p.name != sidecar.FOLDER_DOC_NAME]
    assert not per_file  # no per-file sidecars in regular scopes
    assert (tmp_path / "receipts" / f"changeset_{result['changeset']}.json").exists()

    undo = applier.undo(db, result["changeset"])
    assert undo["restored"] == len(ids)
    assert (root / "My File.txt").exists()


def test_case_only_rename_roundtrip(scanned, tmp_path):
    root, db, sid = scanned
    target = root / "my file.txt"          # differs only by case from My File.txt
    (root / "My File.txt").rename(target)
    applier.decide(db, sid,
                   paths=[str(root / "My File.txt")], approved=True)
    # path in DB is stale now; decide by re-scan path instead — update row
    con = scanner.connect(db)
    con.execute("UPDATE files SET path=? WHERE scan_id=? AND name=?",
                (str(target), sid, "My File.txt"))
    con.commit()
    con.close()
    result = applier.apply(db, sid, confirm=True)
    assert result["applied"] >= 1
    assert (root / "my_file.txt").exists()
    applier.undo(db, result["changeset"])
    assert target.exists()


def test_collision_counter(scanned):
    root, db, sid = scanned
    # an occupied target: another my_file.txt already exists
    (root / "my_file.txt").write_text("other", encoding="utf-8")
    ids = _ids_of_props(db, sid)
    applier.decide(db, sid, ids=ids, approved=True)
    result = applier.apply(db, sid, confirm=True)
    names = sorted(p.name for p in root.glob("*.txt"))
    assert "my_file_2.txt" in names
    applier.undo(db, result["changeset"])


def test_hold_is_not_applied(scanned):
    root, db, sid = scanned
    result = applier.apply(db, sid, confirm=True)
    assert result["applied"] == 0
    assert (root / "My File.txt").exists()
