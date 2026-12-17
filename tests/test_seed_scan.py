"""Tests for engine.seed_scan — one paper finds its own family."""
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine.seed_scan import profile_seed, find_kin, family_receipt, scan_seed
from engine.fingerprint import sha256_file


def make_db(tmp_path, rows):
    db = tmp_path / "corpus.sqlite"
    conn = sqlite3.connect(db)
    conn.execute("""CREATE TABLE corpus (
        path TEXT PRIMARY KEY, filename TEXT, extension TEXT, size INTEGER,
        sha256 TEXT, title TEXT, series TEXT, section TEXT, indexed_at TEXT)""")
    for r in rows:
        conn.execute("INSERT INTO corpus VALUES (?,?,?,?,?,?,?,?,datetime('now'))", r)
    conn.commit()
    conn.close()
    return str(db)


def test_profile_seed_extracts_identity(tmp_path):
    seed = tmp_path / "GOD.01.ROOT.md"
    seed.write_text(
        "# God as Root\n\nPaper 1 of 20 in the GOD series.\n\n"
        "Coherence grace coherence grace coherence ledger ledger.\n"
        "See [[GOD.02.TRUTH]] for the sequel.\n",
        encoding="utf-8",
    )
    p = profile_seed(str(seed))
    assert p.title == "God as Root"
    assert "GOD.01.ROOT" in p.series_markers
    assert any("Paper 1" in m for m in p.series_markers)
    assert "coherence" in p.subjects
    assert "the" not in p.subjects
    assert "GOD.02.TRUTH" in p.refs
    assert len(p.sha256) == 64


def test_find_kin_ranks_hash_above_all(tmp_path):
    seed = tmp_path / "seed.md"
    seed.write_text("# Seed\n\nUnique zebra coherence content.\n", encoding="utf-8")
    digest = sha256_file(str(seed))
    db = make_db(tmp_path, [
        (str(tmp_path / "dup.md"), "dup.md", ".md", 10, digest, "Different Title", "a", "b"),
        (str(tmp_path / "same_name.md"), "seed.md", ".md", 10, "0" * 64, "Other", "a", "b"),
    ])
    kin = find_kin(profile_seed(str(seed)), db)
    assert kin[0].score == 1.0
    assert "hash_match" in kin[0].reasons
    reasons = [r for k in kin for r in k.reasons]
    assert "name_match" in reasons


def test_find_kin_series_marker_channel(tmp_path):
    seed = tmp_path / "paper.md"
    seed.write_text("# The Third Paper\n\nThis is GOD.03.SPEAKS in the series.\n",
                    encoding="utf-8")
    db = make_db(tmp_path, [
        (r"D:\vault\GOD\GOD.03.SPEAKS.full.md", "GOD.03.SPEAKS.full.md", ".md",
         10, "1" * 64, "Other", "GOD", ""),
    ])
    kin = find_kin(profile_seed(str(seed)), db)
    assert kin
    assert any(r.startswith("marker_match:") for r in kin[0].reasons)


def test_family_receipt_is_advisory(tmp_path):
    seed = tmp_path / "seed.md"
    seed.write_text("# Seed\n\nContent.\n", encoding="utf-8")
    db = make_db(tmp_path, [])
    receipt = scan_seed(str(seed), db)
    assert receipt["advisory"] is True
    assert receipt["actions_taken"].startswith("none")
    assert receipt["family_size"] == 0
    assert receipt["seed"]["title"] == "Seed"
    json.dumps(receipt)  # receipt must stay JSON-serializable


def test_seed_not_matched_against_itself(tmp_path):
    seed = tmp_path / "seed.md"
    seed.write_text("# Seed\n\nContent.\n", encoding="utf-8")
    digest = sha256_file(str(seed))
    db = make_db(tmp_path, [
        (str(seed), "seed.md", ".md", 10, digest, "Seed", "", ""),
    ])
    kin = find_kin(profile_seed(str(seed)), db)
    assert all(k.path != str(seed) for k in kin)
