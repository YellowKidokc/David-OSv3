"""fingerprint_registry.py — the reverse direction: papers that can find home.

seed_scan answers "given a home, find the family". This module answers the
reverse, David 2026-11-27: fingerprint a series now, while it is known, so
that if a paper is ever lost — renamed, moved, stripped out of context — it
can find its way back by hash, markers, or subject shape.

A registry is one JSON document holding, per paper: path, sha256, title,
series markers, and subjects. `find_home` profiles a lost file and ranks
registry entries against it. Advisory only; reads and writes one JSON file,
never touches the papers themselves.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from engine.seed_scan import profile_seed

REGISTRY_SCHEMA = "david-os.fingerprint-registry.v1"


def build_registry(root: str, pattern: str = "*.md", recursive: bool = True) -> dict:
    """Profile every matching paper under root into one fingerprint registry."""
    root_path = Path(root)
    it = root_path.rglob(pattern) if recursive else root_path.glob(pattern)
    papers = []
    for p in sorted(it):
        if not p.is_file() or p.stat().st_size == 0:
            continue
        prof = profile_seed(str(p))
        papers.append({
            "path": prof.path,
            "filename": prof.filename,
            "sha256": prof.sha256,
            "title": prof.title,
            "series_markers": prof.series_markers,
            "subjects": prof.subjects[:8],
        })
    return {
        "schema": REGISTRY_SCHEMA,
        "created": datetime.now(timezone.utc).isoformat(),
        "root": str(root_path),
        "pattern": pattern,
        "paper_count": len(papers),
        "papers": papers,
    }


def save_registry(registry: dict, out_path: str) -> None:
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(registry, f, indent=2, ensure_ascii=False)


def find_home(lost_path: str, registry: dict, limit: int = 5) -> list:
    """Rank registry entries against a lost file. Reasons are named per hit."""
    prof = profile_seed(lost_path)
    results = []
    for paper in registry.get("papers", []):
        score, reasons = 0.0, []
        if prof.sha256 and prof.sha256 == paper.get("sha256"):
            score, reasons = 1.0, ["hash_match"]
        else:
            seed_markers = {m.lower() for m in prof.series_markers}
            reg_markers = {m.lower() for m in paper.get("series_markers", [])}
            shared = seed_markers & reg_markers
            if shared:
                score += 0.6
                reasons.append("marker_match:" + sorted(shared)[0])
            if prof.title and prof.title.lower() == paper.get("title", "").lower():
                score += 0.4
                reasons.append("title_match")
            overlap = set(prof.subjects[:8]) & set(paper.get("subjects", []))
            if len(overlap) >= 3:
                score += min(0.3, 0.1 * len(overlap))
                reasons.append(f"subject_overlap:{len(overlap)}")
        if score > 0:
            results.append({"path": paper["path"], "score": round(min(score, 1.0), 3),
                            "reasons": reasons})
    return sorted(results, key=lambda r: r["score"], reverse=True)[:limit]


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Fingerprint a series; find a lost paper's home")
    sub = parser.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--root", required=True)
    b.add_argument("--pattern", default="*.md")
    b.add_argument("--out", required=True)
    f = sub.add_parser("find")
    f.add_argument("--lost", required=True)
    f.add_argument("--registry", required=True)
    args = parser.parse_args()

    if args.cmd == "build":
        reg = build_registry(args.root, args.pattern)
        save_registry(reg, args.out)
        print(f"Registry: {reg['paper_count']} papers -> {args.out}")
    else:
        reg = json.load(open(args.registry, encoding="utf-8"))
        for hit in find_home(args.lost, reg):
            print(hit["score"], hit["reasons"], hit["path"])
