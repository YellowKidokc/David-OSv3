"""Tests for engine.family_gate — seed receipts into the escalation loop."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine.family_gate import gate_family, STOP_DUPLICATE_AUTHORITY, STOP_FAMILY_UNKNOWN


def receipt(family, seed_path="seed.md"):
    return {
        "seed": {"path": seed_path},
        "family": family,
        "unknowns": ["kinship is evidence, not identity"],
    }


def test_hash_duplicate_skips_ladder_to_david():
    r = receipt([{"path": "dup.md", "score": 1.0, "reasons": ["hash_match"]}])
    out = gate_family(r)
    assert out["stop_code"] == STOP_DUPLICATE_AUTHORITY
    assert out["decision"]["next_step"] == "HOLD"
    assert "rung 4" in out["decision"]["stop_reason"]
    assert out["question_id"] == "exact_duplicate_probability"


def test_strong_kin_proposes_and_asks_jev():
    r = receipt([
        {"path": "manifest.md", "score": 0.95, "reasons": ["marker_match:FTP-OS-015"]},
        {"path": "neighbor.md", "score": 0.6, "reasons": ["subject_match:mercy"]},
    ])
    out = gate_family(r)
    assert out["stop_code"] is None
    assert out["decision"]["answer"] == "YES"
    assert out["decision"]["next_step"] == "ASK_JEV"
    assert "manifest.md" in out["proposition"]


def test_weak_kin_abstains_and_climbs():
    r = receipt([{"path": "maybe.md", "score": 0.45, "reasons": ["subject_match:cross"]}])
    out = gate_family(r)
    assert out["stop_code"] == STOP_FAMILY_UNKNOWN
    assert out["decision"]["answer"] == "UNKNOWN"
    assert out["decision"]["next_step"] == "ASK_JEV"


def test_empty_family_abstains():
    out = gate_family(receipt([]))
    assert out["stop_code"] == STOP_FAMILY_UNKNOWN
    assert out["decision"]["next_step"] == "ASK_JEV"


def test_prediction_recorded_when_brick_provided(tmp_path):
    from rule_brick.core import RuleBrick
    brick = RuleBrick(str(tmp_path / "rb"))
    session = brick.before_work(agent_id="test", intent="gate check", roots=["."])
    r = receipt([{"path": "manifest.md", "score": 0.9, "reasons": ["marker_match:X.01"]}])
    out = gate_family(r, brick=brick, session_id=session["session_id"])
    assert out["prediction"] is not None
    assert out["prediction"]["authority"] == "advisory_only"
    assert 0 <= out["prediction"]["score"] <= 1
    brick.after_work(session_id=session["session_id"], status="complete", outcome="test")
    brick.close()


def test_convergence_requires_distinct_engines():
    from engine.family_gate import gate_convergence
    lexical = {"engine": "seed_scan/0.1", "family": [
        {"path": "manifest.md", "score": 0.95, "reasons": ["marker_match:X"]},
        {"path": "other.md", "score": 0.5, "reasons": ["subject_match:y"]},
    ]}
    links = {"engine": "link_family/0.1", "family": [
        {"path": "manifest.md", "score": 0.9, "reasons": ["links_direct"]},
    ]}
    out = gate_convergence([lexical, links])
    assert "manifest.md" in out["converged"]
    assert out["decision"]["answer"] == "YES"
    assert out["decision"]["next_step"] == "ASK_JEV"
    assert "other.md" in out["solo"]


def test_convergence_abstains_on_split():
    from engine.family_gate import gate_convergence
    a = {"engine": "seed_scan/0.1", "family": [{"path": "x.md", "score": 0.9, "reasons": []}]}
    b = {"engine": "link_family/0.1", "family": [{"path": "y.md", "score": 0.9, "reasons": []}]}
    out = gate_convergence([a, b])
    assert out["converged"] == {}
    assert out["decision"]["answer"] == "UNKNOWN"
    assert out["decision"]["next_step"] == "ASK_JEV"
