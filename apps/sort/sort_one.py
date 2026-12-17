"""
sort_one.py — Sort ONE file at a time against the whole corpus.

The core insight: match, don't cluster. Take one file, compare it
against everything that already has a home, and decide where it goes.

Imports from engine/ — never duplicates shared functions.
Reads the VERIFY lane's pre-check receipt before starting.
Writes a routing receipt for the CLASSIFY lane.

Usage:
    python sort_one.py --file "path/to/file.md" --index corpus_index.sqlite
    python sort_one.py --folder "path/to/folder" --index corpus_index.sqlite
    python sort_one.py --gui
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, List

# Add parent paths for imports
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from engine.fingerprint import sha256_file
from engine.gate import Gate, ALLOW, ASK, BLOCK
from engine.routing_predicates import RoutingCheck
from engine.decision_loop import Answer, NextStep


# ── Data structures ──────────────────────────────────────────

@dataclass
class FileProfile:
    """What we know about one file before routing."""
    path: str
    filename: str
    extension: str
    size: int
    sha256: str
    first_lines: List[str] = field(default_factory=list)
    title: Optional[str] = None
    series_markers: List[str] = field(default_factory=list)
    parent_refs: List[str] = field(default_factory=list)
    subjects: List[str] = field(default_factory=list)


@dataclass
class CorpusMatch:
    """A candidate match from the corpus index."""
    path: str
    score: float
    reason: str  # "hash_match", "name_match", "subject_match", "series_match"

@dataclass
class RoutingDecision:
    """The pipeline's output for one file."""
    source: str
    destination: str
    bin: str  # OBSIDIAN, B_SERIES, BACKSIDE, DELETE, ACTIVE_EFFORTS, HOLD
    rule_ids: List[str] = field(default_factory=list)
    evidence: str = ""
    matches: List[CorpusMatch] = field(default_factory=list)
    hold_reason: Optional[str] = None
    escalation_path: Optional[str] = None  # JEB, DEEPSEEK, DAVID

    def to_receipt(self) -> dict:
        return {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "source": self.source,
            "destination": self.destination,
            "bin": self.bin,
            "rule_ids": self.rule_ids,
            "evidence": self.evidence,
            "matches": [asdict(m) for m in self.matches],
            "hold_reason": self.hold_reason,
            "escalation_path": self.escalation_path,
        }


# ── Rules as executable checks ───────────────────────────────

RULES = {}
def rule(rule_id):
    """Decorator to register a rule check."""
    def decorator(fn):
        RULES[rule_id] = fn
        return fn
    return decorator


@rule("R01")
def check_a3_archive(profile: FileProfile) -> Optional[RoutingDecision]:
    """A3_ARCHIVE always goes to DELETE."""
    if "A3_ARCHIVE" in profile.path:
        return RoutingDecision(
            source=profile.path, destination="DELETE",
            bin="DELETE", rule_ids=["R01"],
            evidence="Path contains A3_ARCHIVE"
        )
    return None


@rule("R02")
def check_empty_folder(profile: FileProfile) -> Optional[RoutingDecision]:
    """Empty folders go to DELETE (checked after contents routed)."""
    return None  # Handled at folder level, not file level


@rule("R03")
def check_openai_data(profile: FileProfile) -> Optional[RoutingDecision]:
    """Obsolete OpenAI folders and API-data dumps go to DELETE."""
    if "OpenAI_DATA" in profile.path:
        return RoutingDecision(
            source=profile.path, destination="DELETE",
            bin="DELETE", rule_ids=["R03"],
            evidence="OpenAI_DATA folder"
        )
    return None


@rule("R10")
def check_zero_byte(profile: FileProfile) -> Optional[RoutingDecision]:
    """Zero-byte files go to DELETE."""
    if profile.size == 0:
        return RoutingDecision(
            source=profile.path, destination="DELETE",
            bin="DELETE", rule_ids=["R10"],
            evidence=f"Zero-byte file: {profile.filename}"
        )
    return None


@rule("R11")
def check_fis_artifact(profile: FileProfile) -> Optional[RoutingDecision]:
    """FIS HTML/Markdown/text artifacts go to DELETE."""
    fn = profile.filename.lower()
    if fn.startswith("fis") and fn.endswith((".html", ".md", ".txt")):
        return RoutingDecision(
            source=profile.path, destination="DELETE",            bin="DELETE", rule_ids=["R11"],
            evidence=f"FIS artifact: {profile.filename}"
        )
    return None


@rule("R17")
def check_pipeline_scaffold(profile: FileProfile) -> Optional[RoutingDecision]:
    """Old pipeline scaffolding with only READMEs goes to DELETE."""
    # This checks individual files; folder-level check done separately
    junk_names = {
        "BROWSEROS_CAMPAIGN_OPS.md", "PIPELINE_BOARD.md",
        "RELEASE_STRATEGY_MARCH_2026.md",
    }
    if profile.filename in junk_names:
        return RoutingDecision(
            source=profile.path, destination="DELETE",
            bin="DELETE", rule_ids=["R17"],
            evidence=f"Pipeline scaffolding: {profile.filename}"
        )
    return None


# ── Core pipeline ────────────────────────────────────────────

def profile_file(path: str) -> FileProfile:
    """Read enough of a file to make routing decisions."""
    p = Path(path)
    first_lines = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for i, line in enumerate(f):
                if i >= 30:
                    break
                first_lines.append(line.rstrip())
    except (OSError, UnicodeDecodeError):
        pass

    # Extract title from first heading
    title = None
    for line in first_lines:
        if line.startswith("# ") and not line.startswith("## "):
            title = line[2:].strip()
            break

    # Extract series markers (e.g., "Paper 3 of 7", "MIM.06")
    series_markers = []
    for line in first_lines:
        if "paper" in line.lower() and "of" in line.lower():
            series_markers.append(line.strip())
        # SERIES.POSITION pattern
        import re
        m = re.search(r'[A-Z][\w-]*\.\d{2}\.\w+', line)
        if m:
            series_markers.append(m.group())

    return FileProfile(
        path=str(p),        filename=p.name,
        extension=p.suffix.lower(),
        size=p.stat().st_size if p.exists() else 0,
        sha256=sha256_file(str(p)) if p.exists() and p.stat().st_size > 0 else "",
        first_lines=first_lines,
        title=title,
        series_markers=series_markers,
    )


def match_against_corpus(profile: FileProfile, index_db: str) -> List[CorpusMatch]:
    """Compare one file against the corpus index. Returns ranked matches.

    Delegates to engine.seed_scan (2026-11-27): the paper finds its own
    family — hash, name, title, series markers, refs, and subjects.
    The CorpusMatch contract is unchanged; reasons may now also be
    marker_match:*, ref_match:*, subject_match:*, series_folder:*.
    """
    from engine.seed_scan import profile_seed, find_kin
    seed = profile_seed(profile.path)
    kin = find_kin(seed, index_db)
    return [CorpusMatch(path=k.path, score=k.score, reason=k.reasons[0]) for k in kin]


def run_rules(profile: FileProfile) -> Optional[RoutingDecision]:
    """Run all registered rules against a file profile.
    Returns the first matching rule's decision, or None."""
    for rule_id, check_fn in RULES.items():
        result = check_fn(profile)
        if result is not None:
            return result
    return None


def sort_one_file(path: str, index_db: str,
                  verify_receipt: Optional[dict] = None) -> RoutingDecision:
    """The main pipeline: take ONE file, decide where it goes.

    Steps:
    1. Profile the file (read first 30 lines, hash, extract metadata)
    2. Run coded rules (R01-R26+) — if any match, return immediately
    3. Match against corpus index — look for existing home or duplicate
    4. If no match, return HOLD for escalation (Jeb → DeepSeek → human)
    """
    # Step 1: Profile
    profile = profile_file(path)

    # Step 2: Check VERIFY pre-receipt if provided
    if verify_receipt:
        blocked = verify_receipt.get("blocked_paths", [])
        if profile.path in blocked:
            return RoutingDecision(
                source=profile.path, destination="HOLD",
                bin="HOLD", rule_ids=["VERIFY_BLOCK"],
                evidence="Blocked by VERIFY pre-check",
                hold_reason=verify_receipt.get("block_reasons", {}).get(profile.path, "unknown")
            )

    # Step 3: Run rules
    rule_result = run_rules(profile)
    if rule_result is not None:
        return rule_result

    # Step 4: Match against corpus
    matches = match_against_corpus(profile, index_db)
    strong = [m for m in matches if m.score >= 0.6]

    if strong:
        top = strong[0]
        if top.reason == "hash_match":
            # Exact duplicate — route to DELETE, keep the existing copy
            return RoutingDecision(
                source=profile.path,
                destination="DELETE",
                bin="DELETE",
                rule_ids=["R13"],
                evidence=f"Hash-identical to {top.path}",
                matches=matches,
            )
        elif top.reason in ("name_match", "title_match"):
            # Same name but different hash — needs comparison
            return RoutingDecision(
                source=profile.path,
                destination="HOLD",
                bin="HOLD",
                rule_ids=["R13"],
                evidence=f"Name matches {top.path} but content differs",
                matches=matches,
                hold_reason="Semantic duplicate — needs diff comparison",
                escalation_path="SECOND_AI",
            )
        else:
            # Family evidence (series markers, refs, subjects, series folder)
            return RoutingDecision(
                source=profile.path,
                destination="HOLD",
                bin="HOLD",
                rule_ids=["R13"],
                evidence=f"Possible family via {top.reason}: {top.path}",
                matches=matches,
                hold_reason="Family candidates found — needs series decision",
                escalation_path="SECOND_AI",
            )

    # Step 5: No rule matched, no strong corpus match — HOLD for escalation
    # Weak kin (subject/series-folder only) rides along as context on the receipt.
    return RoutingDecision(        source=profile.path,
        destination="HOLD",
        bin="HOLD",
        rule_ids=[],
        evidence="No rule matched, no strong corpus match",
        matches=matches,
        hold_reason="Unmatched file — needs escalation",
        escalation_path="JEB",
    )


# ── Batch runner ─────────────────────────────────────────────

def sort_folder(folder: str, index_db: str,
                verify_receipt: Optional[dict] = None) -> List[RoutingDecision]:
    """Sort every file in a folder, one at a time."""
    decisions = []
    for root, dirs, files in os.walk(folder):
        for f in files:
            path = os.path.join(root, f)
            decision = sort_one_file(path, index_db, verify_receipt)
            decisions.append(decision)
    return decisions


def write_receipt(decisions: List[RoutingDecision], output_path: str):
    """Write the SORT lane receipt for CLASSIFY to read."""
    receipt = {
        "lane": "SORT",
        "timestamp": datetime.now(timezone.utc).isoformat(),        "total_files": len(decisions),
        "by_bin": {},
        "decisions": [d.to_receipt() for d in decisions],
    }
    # Count by bin
    for d in decisions:
        receipt["by_bin"][d.bin] = receipt["by_bin"].get(d.bin, 0) + 1

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(receipt, f, indent=2, ensure_ascii=False)
    print(f"Receipt written: {output_path}")
    print(f"  Total: {len(decisions)}")
    for bin_name, count in sorted(receipt["by_bin"].items()):
        print(f"  {bin_name}: {count}")


# ── CLI ──────────────────────────────────────────────────────

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Sort one file or folder")
    parser.add_argument("--file", help="Single file to sort")
    parser.add_argument("--folder", help="Folder to sort (all files)")
    parser.add_argument("--index", default="corpus_index.sqlite",
                        help="Corpus index database")
    parser.add_argument("--verify-receipt", help="VERIFY pre-check receipt JSON")
    parser.add_argument("--output", default="sort_receipt.json",
                        help="Output receipt path")
    parser.add_argument("--gui", action="store_true", help="Launch GUI")
    args = parser.parse_args()

    # Load verify receipt if provided
    verify = None
    if args.verify_receipt and os.path.exists(args.verify_receipt):
        with open(args.verify_receipt) as f:
            verify = json.load(f)

    if args.gui:
        # GUI import deferred so CLI works without tkinter
        from sort_gui import launch_gui
        launch_gui()
    elif args.file:
        decision = sort_one_file(args.file, args.index, verify)
        print(json.dumps(decision.to_receipt(), indent=2))
    elif args.folder:
        decisions = sort_folder(args.folder, args.index, verify)
        write_receipt(decisions, args.output)
    else:
        parser.print_help()