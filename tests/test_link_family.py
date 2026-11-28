"""Tests for engine.link_family — link-structure-only family finding."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine.link_family import kin_by_links, build_graph


def make_tree(tmp_path):
    (tmp_path / "a.md").write_text("# A\n\nSee [[b]] and [[shared]].\n", encoding="utf-8")
    (tmp_path / "b.md").write_text("# B\n\nAlso [[shared]].\n", encoding="utf-8")
    (tmp_path / "c.md").write_text("# C\n\nOnly [[shared]].\n", encoding="utf-8")
    (tmp_path / "shared.md").write_text("# Shared\n\nNo links.\n", encoding="utf-8")
    (tmp_path / "orphan.md").write_text("# Orphan\n\nNothing points here, points nowhere.\n",
                                       encoding="utf-8")
    return tmp_path


def test_direct_and_shared_channels(tmp_path):
    root = make_tree(tmp_path)
    idx = build_graph(str(root))
    out = kin_by_links(str(root / "a.md"), idx)
    fam = {Path(k["path"]).name: k for k in out["family"]}

    assert "b.md" in fam
    assert any(r.startswith("links_direct") for r in fam["b.md"]["reasons"])
    assert any(r.startswith("shared_target:") for r in fam["b.md"]["reasons"])

    assert "c.md" in fam
    assert all(not r.startswith("links_direct") for r in fam["c.md"]["reasons"])
    assert any(r.startswith("shared_target:") for r in fam["c.md"]["reasons"])

    assert "shared.md" in fam
    assert any("seed→candidate" in r for r in fam["shared.md"]["reasons"])

    assert "orphan.md" not in fam


def test_orphan_seed_reports_invisible(tmp_path):
    root = make_tree(tmp_path)
    idx = build_graph(str(root))
    out = kin_by_links(str(root / "orphan.md"), idx)
    assert out["family"] == []
    assert out["visible"] is False


def test_component_context_is_weak(tmp_path):
    root = make_tree(tmp_path)
    idx = build_graph(str(root))
    out = kin_by_links(str(root / "c.md"), idx)
    fam = {Path(k["path"]).name: k for k in out["family"]}
    # a and b are reachable from c only through the shared target
    assert "a.md" in fam and "b.md" in fam
    assert fam["a.md"]["score"] < fam["shared.md"]["score"]


def test_seed_never_matches_itself(tmp_path):
    root = make_tree(tmp_path)
    idx = build_graph(str(root))
    out = kin_by_links(str(root / "a.md"), idx)
    assert all(Path(k["path"]).name != "a.md" for k in out["family"])
