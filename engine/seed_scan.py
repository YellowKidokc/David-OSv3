"""seed_scan.py — One paper scans the corpus to find its own family.

David's clarification of the one-file doctrine (2026-11-27, recorded in
03_CLASSIFY/04_SORT_PIPELINE/README.md): not just "where does THIS one go"
but "let that one paper scan all the rest to find ITS OWN". A seed pulls
its duplicates, versions, series siblings, and witnesses out of the pile;
routing decisions come after the family is visible.

Advisory only (Rule Brick): this module reads files and the corpus index,
and writes a family receipt. It never moves, renames, or deletes anything.

Channels (each candidate match names its evidence):
    hash_match     exact SHA-256 duplicate            score 1.00
    marker_match   seed series marker in path/title   score 0.85
    ref_match      seed links to this path            score 0.80
    name_match     identical filename, diff content   score 0.70
    title_match    identical extracted title          score 0.60
    subject_match  distinctive seed term in name/title score 0.40 + 0.05/term (cap 0.60)
    series_folder  same inferred series folder        score 0.30

The corpus index schema is the one built by apps/sort/build_index.py
(path, filename, extension, size, sha256, title, series, section).
"""
from __future__ import annotations

import html as html_mod
import json
import os
import re
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from engine.fingerprint import sha256_file

TEXT_EXTS = {".md", ".txt", ".html", ".htm", ".markdown"}

# SERIES.POSITION.SLUG (GOD.01.ROOT), MIM.06, pair IDs (FTP-OS-001),
# "Paper 3 of 7", "Part 12", "Chain 5"
MARKER_PATTERNS = (
    re.compile(r"\b[A-Z][A-Z0-9_]{1,15}\.\d{2}\.[A-Za-z][\w-]*\b"),
    re.compile(r"\b[A-Z]{2,6}\.\d{2}\b"),
    re.compile(r"\bFTP-[A-Z]+-\d{3}\b"),
    re.compile(r"\b(?:Paper|Part|Chain|Law|Chapter|Book)\s+(\d{1,2})(?:\s+of\s+\d{1,3})?", re.I),
)

STOPWORDS = set("""
about after again against all also and are because been before being between
both but can cannot could did does doing down during each few for from further
had has have having here hers herself him himself his how into its itself just
like more most not now off once only other our ours out over own same she
should so some such than that the their theirs them themselves then there
these they this those through too under until very was were what when where
which while who whom why will with you your yours yourself yourselves
shall would may might must upon every much many within without among
""".split())

LINK_PATTERNS = (
    re.compile(r"\[\[([^\]|#]+)(?:[|#][^\]]*)?\]\]"),                        # wikilinks
    re.compile(r"""\]\(\s*<?([^)\s>"']+)>?(?:\s+["'][^)]*["'])?\s*\)"""),    # markdown
    re.compile(r"""(?:href|src)\s*=\s*["']([^"'#?]+)["']""", re.I),          # html
)


@dataclass
class SeedProfile:
    path: str
    filename: str
    extension: str
    size: int
    sha256: str
    title: str = ""
    series_markers: list = field(default_factory=list)
    subjects: list = field(default_factory=list)
    refs: list = field(default_factory=list)


@dataclass
class KinMatch:
    path: str
    score: float
    reasons: list = field(default_factory=list)


def _read_text(path: str, limit: int = 400_000) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            raw = f.read(limit)
    except OSError:
        return ""
    if path.lower().endswith((".html", ".htm")):
        raw = re.sub(r"<script.*?</script>", " ", raw, flags=re.S | re.I)
        raw = re.sub(r"<style.*?</style>", " ", raw, flags=re.S | re.I)
        raw = re.sub(r"<[^>]+>", "\n", raw)
        raw = html_mod.unescape(raw)
    return raw


def extract_markers(text: str) -> list:
    """Series/identity markers found in a text (filename + early content)."""
    markers = []
    for pat in MARKER_PATTERNS:
        markers.extend(m.group(0) for m in pat.finditer(text))
    seen, uniq = set(), []
    for mk in markers:
        if mk.lower() not in seen:
            seen.add(mk.lower())
            uniq.append(mk)
    return uniq


def profile_seed(path: str) -> SeedProfile:
    """Extract the identity signals one paper carries about itself."""
    p = Path(path)
    size = p.stat().st_size if p.exists() else 0
    text = _read_text(path) if p.suffix.lower() in TEXT_EXTS else ""

    title = ""
    m = re.search(r"^# (?!#)(.+)$", text, flags=re.M)
    if m:
        title = m.group(1).strip()
    else:
        for line in text.splitlines():
            if line.strip():
                title = line.strip()[:200]
                break

    uniq_markers = extract_markers(p.name + "\n" + text[:40_000])

    freq = {}
    for word in re.findall(r"[A-Za-z][a-z]{4,}", text):
        w = word.lower()
        if w not in STOPWORDS:
            freq[w] = freq.get(w, 0) + 1
    subjects = [w for w, _ in sorted(freq.items(), key=lambda kv: -kv[1])[:15]]

    refs = []
    for pat in LINK_PATTERNS:
        refs.extend(m.group(1) for m in pat.finditer(text))

    return SeedProfile(
        path=str(p), filename=p.name, extension=p.suffix.lower(), size=size,
        sha256=sha256_file(str(p)) if p.exists() and size > 0 else "",
        title=title, series_markers=uniq_markers, subjects=subjects, refs=refs,
    )


def find_kin(profile: SeedProfile, index_db: str, limit: int = 25) -> list:
    """Ask the corpus index: who belongs to this paper? Ranked, evidence-named."""
    if not os.path.exists(index_db):
        return []
    conn = sqlite3.connect(index_db)
    cur = conn.cursor()
    kin = {}

    def add(path, score, reason):
        if path == profile.path:
            return
        if path in kin:
            k = kin[path]
            k.score = min(1.0, k.score + score * 0.5)
            if reason not in k.reasons:
                k.reasons.append(reason)
        else:
            kin[path] = KinMatch(path=path, score=score, reasons=[reason])

    if profile.sha256:
        cur.execute("SELECT path FROM corpus WHERE sha256 = ? AND sha256 != ''", (profile.sha256,))
        for (p,) in cur.fetchall():
            add(p, 1.0, "hash_match")

    cur.execute("SELECT path FROM corpus WHERE filename = ?", (profile.filename,))
    for (p,) in cur.fetchall():
        add(p, 0.7, "name_match")

    if profile.title:
        cur.execute("SELECT path FROM corpus WHERE title = ?", (profile.title,))
        for (p,) in cur.fetchall():
            add(p, 0.6, "title_match")

    marker_cols = {"path", "title"}
    try:
        cur.execute("SELECT markers FROM corpus LIMIT 1")
        marker_cols.add("markers")
    except sqlite3.OperationalError:
        pass  # older index without the markers column
    marker_where = " OR ".join(f"{c} LIKE ?" for c in sorted(marker_cols))
    for marker in profile.series_markers[:8]:
        like = f"%{marker}%"
        cur.execute(f"SELECT path FROM corpus WHERE {marker_where} LIMIT 50",
                    [like] * len(marker_cols))
        for (p,) in cur.fetchall():
            add(p, 0.85, f"marker_match:{marker}")

    ref_names = {Path(r).name for r in profile.refs if not re.match(r"^[a-z]+:", r)}
    for name in ref_names:
        if len(name) < 4:
            continue
        cur.execute("SELECT path FROM corpus WHERE filename = ? LIMIT 20", (name,))
        for (p,) in cur.fetchall():
            add(p, 0.8, f"ref_match:{name}")

    hit_terms = 0
    for term in profile.subjects[:8]:
        like = f"%{term}%"
        cur.execute("SELECT path FROM corpus WHERE filename LIKE ? OR title LIKE ? LIMIT 20",
                    (like, like))
        rows = cur.fetchall()
        if rows:
            hit_terms += 1
            for (p,) in rows:
                add(p, min(0.6, 0.4 + 0.05 * hit_terms), f"subject_match:{term}")

    parts = Path(profile.path).parts
    if len(parts) > 1:
        parent = parts[-2]
        if len(parent) > 3:
            cur.execute("SELECT path FROM corpus WHERE series = ? LIMIT 50", (parent,))
            for (p,) in cur.fetchall():
                add(p, 0.3, f"series_folder:{parent}")

    conn.close()
    return sorted(kin.values(), key=lambda k: k.score, reverse=True)[:limit]


def family_receipt(profile: SeedProfile, kin: list, engine: str = "seed_scan/0.1") -> dict:
    """The advisory output: one paper and the family it found. No actions."""
    return {
        "engine": engine,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "advisory": True,
        "actions_taken": "none — reading and matching only",
        "seed": {
            "path": profile.path,
            "sha256": profile.sha256,
            "title": profile.title,
            "series_markers": profile.series_markers,
            "subjects": profile.subjects,
        },
        "family_size": len(kin),
        "family": [asdict(k) for k in kin],
        "unknowns": [
            "kinship by shared markers/subjects is evidence, not identity",
            "candidates outside the indexed locations are invisible to this receipt",
        ],
    }


def scan_seed(seed_path: str, index_db: str, limit: int = 25) -> dict:
    profile = profile_seed(seed_path)
    kin = find_kin(profile, index_db, limit=limit)
    return family_receipt(profile, kin)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="One paper finds its family in the corpus index")
    parser.add_argument("--seed", required=True, help="Path to the seed paper")
    parser.add_argument("--index", default="corpus_index.sqlite", help="Corpus index DB")
    parser.add_argument("--limit", type=int, default=25)
    parser.add_argument("--out", help="Write receipt JSON here instead of stdout")
    args = parser.parse_args()

    receipt = scan_seed(args.seed, args.index, limit=args.limit)
    text = json.dumps(receipt, indent=2, ensure_ascii=False)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"Family receipt written: {args.out} ({receipt['family_size']} kin)")
    else:
        print(text)
