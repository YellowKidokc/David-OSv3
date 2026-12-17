"""link_family.py — family finder #2: pure link-structure evidence.

Independent of seed_scan by design (David, 2026-11-27: "we really probably
would need like 3 or 4 different ways to find it"). This engine never reads
a word of content similarity: no subjects, no titles, no markers, no hashes.
It only sees who points at whom, via engine.reference_index (href/src,
markdown links, wiki links, CSS url()).

Channels (each names its evidence):
    links_direct      seed links to candidate (or reverse)   0.90 / 0.80
    shared_target     both cite the same target              0.35 each, cap 0.75
                         (unusual targets count double: a target linked by
                          only 2-3 files is stronger evidence than a hub)
    same_component    in one weakly-connected cluster        0.20 context only

A file with no links abstains: link structure cannot see it, and says so.
"""
from __future__ import annotations

from collections import defaultdict, deque
from pathlib import Path

from engine.reference_index import ReferenceIndex, build_index

DIRECT_OUT = 0.90
DIRECT_IN = 0.80
SHARED_TARGET_BASE = 0.35
COMPONENT_CONTEXT = 0.20


def build_graph(root: str) -> ReferenceIndex:
    return build_index(root)


def _build(root: str) -> ReferenceIndex:
    return build_index(root)


def _targets_of(idx: ReferenceIndex, path: Path) -> set:
    return {t for _, t in idx.outgoing.get(path, []) if t is not None}


def _components(idx: ReferenceIndex) -> dict:
    """Weakly-connected components over existing files only."""
    adj = defaultdict(set)
    nodes = set(idx.outgoing) | set(idx.incoming)
    for src, pairs in idx.outgoing.items():
        for _, tgt in pairs:
            if tgt is not None:
                adj[src].add(tgt)
                adj[tgt].add(src)
    comp, seen = {}, set()
    for start in nodes:
        if start in seen:
            continue
        cid = len(comp)
        queue = deque([start])
        while queue:
            node = queue.popleft()
            if node in seen:
                continue
            seen.add(node)
            comp[node] = cid
            queue.extend(adj[node])
    return comp


def kin_by_links(seed_path: str, idx: ReferenceIndex, limit: int = 25) -> list:
    """Rank candidates by link-structure evidence alone. Advisory."""
    seed = Path(seed_path).resolve()
    kin = {}

    def add(path, score, reason):
        if path == seed:
            return
        if path in kin:
            kin[path]["score"] = min(1.0, kin[path]["score"] + score * 0.5)
            if reason not in kin[path]["reasons"]:
                kin[path]["reasons"].append(reason)
        else:
            kin[path] = {"path": str(path), "score": score, "reasons": [reason]}

    seed_targets = _targets_of(idx, seed)
    for tgt in seed_targets:
        add(tgt, DIRECT_OUT, "links_direct:seed→candidate")
    for src in idx.incoming.get(seed, []):
        add(src, DIRECT_IN, "links_direct:candidate→seed")

    # shared targets, weighted by how unusual the target is
    for tgt in seed_targets:
        referrers = idx.incoming.get(tgt, [])
        rarity = 2.0 if len(referrers) <= 3 else 1.0
        for src in referrers:
            add(src, min(0.75, SHARED_TARGET_BASE * rarity),
                f"shared_target:{tgt.name}")

    comp = _components(idx)
    if seed in comp:
        for node, cid in comp.items():
            if cid == comp[seed]:
                add(node, COMPONENT_CONTEXT, "same_component")

    out = sorted(kin.values(), key=lambda k: k["score"], reverse=True)[:limit]
    return {
        "engine": "link_family/0.1",
        "advisory": True,
        "seed": str(seed),
        "visible": seed in idx.outgoing or seed in idx.incoming,
        "family_size": len(out),
        "family": out,
        "unknowns": [
            "link structure is blind to files that nothing links to and that link nowhere",
            "a shared hub target (index, readme) is weaker evidence than a rare shared target",
        ],
    }


if __name__ == "__main__":
    import argparse
    import json
    parser = argparse.ArgumentParser(description="Find a file's family by link structure alone")
    parser.add_argument("--seed", required=True)
    parser.add_argument("--root", required=True, help="Tree to build the link graph from")
    parser.add_argument("--limit", type=int, default=15)
    args = parser.parse_args()

    idx = _build(args.root)
    print(json.dumps(kin_by_links(args.seed, idx, limit=args.limit), indent=2, ensure_ascii=False))
