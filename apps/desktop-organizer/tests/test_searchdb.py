import sys
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))

from src import scanner, searchdb  # noqa: E402


@pytest.fixture()
def indexed(tmp_path):
    root = tmp_path / "h_desktop_scope"
    root.mkdir()
    (root / "gravity notes.md").write_text(
        "# gravity\n\nmaster equation notes about chi and gravity", encoding="utf-8")
    (root / "invoice_acme_july.pdf").write_bytes(b"%PDF fake")
    db = tmp_path / "inventory.sqlite"
    indexes = tmp_path / "indexes"
    summary = scanner.scan(root, db)
    stats = searchdb.harvest_scope(root, indexes)
    return root, indexes, summary, stats


def test_scope_db_per_root(indexed):
    root, indexes, _, stats = indexed
    slug = searchdb.scope_slug(root)
    assert stats["index"] == f"{slug}.sqlite"
    assert (indexes / f"{slug}.sqlite").exists()


def test_slug_real_paths():
    assert searchdb.scope_slug(Path("H:/Desktop")) == "h_desktop"
    assert searchdb.scope_slug(Path("C:/Users/David/Downloads")) == "c_downloads"
    assert searchdb.scope_slug(Path("C:/Users/David/OneDrive")) == "c_onedrive"


def test_harvest_counts(indexed):
    _, _, _, stats = indexed
    assert stats["added"] >= 3          # folder doc + 2 files
    assert stats["docs"] == 1


def test_search_by_content(indexed):
    root, indexes, _, _ = indexed
    out = searchdb.search(indexes, "gravity")
    assert out["count"] == 1
    assert out["results"][0]["name"] == "gravity notes.md"
    assert "<mark>" in out["results"][0]["snippet"]
    assert out["results"][0]["scope"] == searchdb.scope_slug(root)


def test_search_prefix(indexed):
    _, indexes, _, _ = indexed
    out = searchdb.search(indexes, "inv")
    assert out["count"] == 1


def test_search_unions_scopes(indexed, tmp_path):
    other = tmp_path / "c_downloads_x"
    other.mkdir()
    (other / "gravity well paper.txt").write_text("gravity well notes", encoding="utf-8")
    scanner.scan(other, tmp_path / "inventory2.sqlite")
    indexes = tmp_path / "indexes"
    searchdb.harvest_scope(other, indexes)
    out = searchdb.search(indexes, "gravity")
    assert out["count"] == 2
    assert len(out["scopes"]) == 2
    assert searchdb.scope_slug(other) in out["scopes"]


def test_search_stats(indexed):
    root, indexes, _, _ = indexed
    s = searchdb.stats(indexes)
    assert s["docs"] >= 3
    assert s["scopes"][0]["scope"] == searchdb.scope_slug(root)


def test_harvest_incremental_and_removal(indexed, tmp_path):
    root, indexes, _, _ = indexed
    stats2 = searchdb.harvest_scope(root, indexes)
    assert stats2["unchanged"] == 1          # whole folder doc untouched
    # rescan after deleting a file: folder doc rewritten -> rows replaced
    (root / "invoice_acme_july.pdf").unlink()
    scanner.scan(root, tmp_path / "inventory.sqlite")
    stats3 = searchdb.harvest_scope(root, indexes)
    assert stats3["added"] >= 2              # folder row + surviving file
    s = searchdb.stats(indexes)
    assert all(r["name"] != "invoice_acme_july.pdf"
               for r in _all_docs(indexes))


def _all_docs(indexes):
    import sqlite3
    docs = []
    for db in sorted(Path(indexes).glob("*.sqlite")):
        con = sqlite3.connect(str(db))
        docs.extend({"name": n} for (n,) in con.execute("SELECT name FROM docs"))
        con.close()
    return docs


def test_latency_small(indexed):
    _, indexes, _, _ = indexed
    out = searchdb.search(indexes, "master")
    assert out["ms"] < 500
