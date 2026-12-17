"""semantic_family: finder #3 — meaning-only kinship, abstains when blind."""
import json
import os
import sqlite3

from engine.semantic_family import cosine, scan_seed_semantic
from engine.family_gate import gate_convergence


def _unit(key: str):
    """Deterministic fake embedder: one-hot-ish vectors by keyword."""
    table = {
        "grace": [1.0, 0.0, 0.0],
        "mercy": [0.9, 0.1, 0.0],
        "entropy": [0.0, 1.0, 0.0],
        "quantum": [0.0, 0.0, 1.0],
    }
    def embed(text: str):
        vec = [0.0, 0.0, 0.0]
        for word, v in table.items():
            if word in text.lower():
                vec = [a + b for a, b in zip(vec, v)]
        return vec
    return embed


def _make_db(tmp_path, files):
    db = tmp_path / "corpus.sqlite"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE corpus (path TEXT PRIMARY KEY, title TEXT)")
    for p in files:
        conn.execute("INSERT INTO corpus (path, title) VALUES (?, '')", (str(p),))
    conn.commit()
    conn.close()
    return str(db)


def _write(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def test_cosine_sanity():
    assert cosine([1, 0], [1, 0]) == 1.0
    assert cosine([1, 0], [0, 1]) == 0.0
    assert cosine([], [1, 0]) == 0.0
    assert cosine([0, 0], [1, 0]) == 0.0


def test_abstains_when_provider_fails(tmp_path):
    seed = _write(tmp_path, "seed.md", "grace and mercy")
    db = _make_db(tmp_path, [])

    def boom(_text):
        raise RuntimeError("ollama down")

    r = scan_seed_semantic(str(seed), db, embed_fn=boom)
    assert r["status"] == "abstain"
    assert r["family"] == []
    assert any("ollama down" in u for u in r["unknowns"])


def test_abstains_on_unreadable_seed(tmp_path):
    db = _make_db(tmp_path, [])
    r = scan_seed_semantic(str(tmp_path / "nope.md"), db, embed_fn=_unit("x"))
    assert r["status"] == "abstain"
    assert r["family_size"] == 0


def test_finds_family_by_meaning(tmp_path):
    seed = _write(tmp_path, "seed.md", "grace restores what entropy breaks")
    kin = _write(tmp_path, "kin.md", "mercy and grace together")
    other = _write(tmp_path, "other.md", "quantum decoherence only")
    db = _make_db(tmp_path, [kin, other])

    r = scan_seed_semantic(str(seed), db, embed_fn=_unit("x"))
    assert r["status"] == "ok"
    assert [k["path"] for k in r["family"]] == [str(kin)]
    assert r["family"][0]["score"] > 0.5
    assert "meaning only" in r["family"][0]["reasons"][0]


def test_embedding_cache_and_invalidation(tmp_path):
    seed = _write(tmp_path, "seed.md", "grace")
    kin = _write(tmp_path, "kin.md", "grace mercy")
    db = _make_db(tmp_path, [kin])

    r1 = scan_seed_semantic(str(seed), db, embed_fn=_unit("x"))
    assert r1["family_size"] == 1
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT COUNT(*) FROM semantic_cache").fetchone()[0] == 1
    conn.close()

    # Provider dies — cached candidate still ranks.
    def boom(_text):
        raise RuntimeError("down")
    r2 = scan_seed_semantic(str(seed), db, embed_fn=lambda t: _unit("x")(t) if "grace restores" not in t else boom(t))
    # seed itself is embedded fresh; candidate must come from cache
    def picky(text):
        if text == "grace":
            return [1.0, 0.0, 0.0]
        raise RuntimeError("candidate fetched live — cache missed")
    r2 = scan_seed_semantic(str(seed), db, embed_fn=picky)
    assert r2["status"] == "ok"
    assert r2["family_size"] == 1

    # Touch the candidate — cache must invalidate and provider failure must surface.
    kin.write_text("grace mercy changed", encoding="utf-8")
    os.utime(kin, (kin.stat().st_atime, kin.stat().st_mtime + 5))
    r3 = scan_seed_semantic(str(seed), db, embed_fn=picky)
    assert r3["status"] == "abstain"


def test_receipt_feeds_convergence_with_second_engine(tmp_path):
    seed = _write(tmp_path, "seed.md", "grace")
    kin = _write(tmp_path, "kin.md", "grace mercy")
    db = _make_db(tmp_path, [kin])
    r_sem = scan_seed_semantic(str(seed), db, embed_fn=_unit("x"))

    r_lex = {  # stand-in for a seed_scan receipt from a different engine
        "engine": "seed_scan/0.1",
        "family": [{"path": str(kin), "score": 0.85, "reasons": ["marker"]}],
    }
    vote = gate_convergence([r_sem, r_lex], min_engines=2)
    assert str(kin) in vote["converged"]
    assert set(vote["converged"][str(kin)]) == {"seed_scan/0.1", r_sem["engine"]}
    assert vote["decision"]["answer"] == "YES"
