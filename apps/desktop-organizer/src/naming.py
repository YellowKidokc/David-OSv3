"""Rename proposals for Desktop Organizer.

Two layers, both proposal-only:

1. Normalization (deterministic): lowercase, non-alphanumeric runs become
   underscores, junk suffixes ("copy", "final", " (2)") are stripped.
2. Smart name (best effort): date tokens and content/domain hints produce a
   more meaningful slug. Always carries a score; low scores are not proposed.

Protected names (system folders, dot-folders, venv/git/package roots, and
names already following the SERIES.POSITION.SLUG canon grammar) are never
proposed for change.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# Names / folders that must never be renamed or descended into.
PROTECTED_NAMES = {
    "$recycle.bin", "system volume information", "thumbs.db", "desktop.ini",
    ".git", ".hg", ".svn", ".venv", "venv", "node_modules", "__pycache__",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", ".idea", ".vscode",
    "$windows.~bt", "config.msi", "recycler", "pagefile.sys", "hiberfil.sys",
    "swapfile.sys", "boot", "recovery",
}

# A file/folder inside any of these directories inherits protection.
PROTECTED_DIR_NAMES = {
    ".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", ".idea", "$recycle.bin",
    "system volume information",
}

CANON_STEM = re.compile(
    r"^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+(__[A-Za-z0-9_-]+)?$"
)

_DATE_PATTERNS = [
    (re.compile(r"\b(19|20)(\d{2})[-_. ](0[1-9]|1[0-2])[-_. ](0[1-9]|[12]\d|3[01])\b"), "ymd"),
    (re.compile(r"\b(0[1-9]|1[0-2])[-_. ](0[1-9]|[12]\d|3[01])[-_. ](19|20)(\d{2})\b"), "mdy"),
    (re.compile(r"\b(19|20)(\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])\b"), "ymd_compact"),
]

_JUNK_SUFFIX = re.compile(
    r"(?P<base>.+?)[\s._-]*(?:\(\s*(?P<paren>\d{1,3})\s*\)|"
    r"\[\s*(?P<brack>\d{1,3})\s*\]|(?<![\d_.\-])[-\s](?P<dash>\d{1,3})(?!\d)|"
    r"(?P<word>copy\s*\d*|final\s*\d*|new|(?<![a-z])v\d{1,3}))$",
    re.IGNORECASE,
)

_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")

# Common file-name shorthands worth expanding when building a smart slug.
_ABBREV = {
    "img": "image", "imgz": "images", "pic": "picture", "pics": "pictures",
    "doc": "document", "docs": "documents", "vs": "versus", "misc": "miscellaneous",
    "tmp": "temp", "bkup": "backup", "recv": "received", "fwd": "forwarded",
}

_STOPWORDS = {
    "the", "a", "an", "of", "and", "or", "to", "for", "in", "on", "at", "by",
    "with", "from", "is", "are", "was", "new", "file", "document", "untitled",
}


@dataclass
class Proposal:
    original: str
    normalized: str
    smart: str | None
    proposed: str
    score: float
    decision: str          # propose_smart | propose_normalize | no_change | protected
    reason: str
    tags: list[str] = field(default_factory=list)
    domain: str = ""


def _split_stem(name: str) -> tuple[str, str]:
    """Split a file name into (stem, ext-with-dot). Folders pass through ext=''."""
    if "." in name and not name.startswith("."):
        stem, dot, ext = name.rpartition(".")
        # dots-only stems like 'archive.2023' keep their last part as ext only
        # when it looks like a real (<=12 chars, mostly letters) extension.
        if ext and len(ext) <= 12 and re.fullmatch(r"[A-Za-z0-9]{1,12}", ext) \
                and stem:
            return stem, "." + ext
    return name, ""


def protect_reason(rel_parts: tuple[str, ...]) -> str | None:
    """Why this path is protected, or None if it is eligible for proposals."""
    lowered = [p.lower() for p in rel_parts]
    for part in lowered:
        if part in PROTECTED_NAMES:
            return f"protected name: {part}"
    for part in lowered[:-1]:
        if part in PROTECTED_DIR_NAMES:
            return f"inside protected directory: {part}"
    name = rel_parts[-1]
    stem, _ = _split_stem(name)
    if stem and CANON_STEM.match(stem) and "." in stem:
        return "already follows SERIES.POSITION.SLUG naming grammar"
    return None


def _strip_junk(stem: str) -> tuple[str, str | None]:
    """Remove trailing 'copy' / 'final' / counter junk. Returns (stem, note)."""
    prev = None
    cur = stem
    note = None
    while cur != prev:
        prev = cur
        m = _JUNK_SUFFIX.match(cur)
        if not m:
            break
        base = m.group("base")
        if not base or len(base) < 2:
            break
        cur = base.rstrip(" ._-")
        note = "stripped junk suffix (copy/final/counter)"
    return cur, note


def normalize_name(name: str) -> tuple[str, str | None]:
    """Return (normalized_name, note). Lowercase + single underscores."""
    stem, ext = _split_stem(name)
    core, note = _strip_junk(stem)
    slug = re.sub(r"[^a-z0-9]+", "_", core.lower()).strip("_")
    slug = re.sub(r"_+", "_", slug)
    slug = slug.strip("._") or core.lower() or name.lower()
    if ext:
        return slug + ext.lower(), note
    return slug, note


def _camel_split(text: str) -> str:
    return _CAMEL.sub("_", text)


def _date_token(stem: str) -> tuple[str, str | None]:
    """Pull a YYYY-MM-DD date token out of the stem if one exists."""
    for pat, kind in _DATE_PATTERNS:
        m = pat.search(stem)
        if not m:
            continue
        g = m.groups()
        if kind == "ymd":
            return f"{g[0]}{g[1]}-{g[2]}-{g[3]}", m.group(0)
        if kind == "mdy":
            return f"{g[2]}{g[3]}-{g[0]}-{g[1]}", m.group(0)
        if kind == "ymd_compact":
            return f"{g[0]}{g[1]}-{g[2]}-{g[3]}", m.group(0)
    return stem, None


def smart_slug(stem: str, text_sample: str = "") -> tuple[str, float, str, list[str], str]:
    """Best-effort meaningful slug from the name (and content if provided).

    Returns (slug, score, reason, tags, domain).
    """
    core, _ = _strip_junk(stem)
    lowered_words = [w for w in re.split(r"[^a-z0-9]+", core.lower()) if w]
    domain = ""
    tags: list[str] = []
    score = 0.55
    reason = "normalized with token cleanup"

    # Date-first when a clear date is present.
    rest, matched = _date_token(core)
    date_prefix = ""
    if matched:
        d, _ = _date_token(core)
        date_prefix = d
        score += 0.15
        reason = f"date token {matched!r} recognized"
        tags.append("dated")

    # camelCase -> words, expand abbreviations, drop stopwords.
    words = [w for w in re.split(r"[^a-z0-9]+", _camel_split(rest).lower()) if w]
    words = [_ABBREV.get(w, w) for w in words]
    kept = [w for w in words if w not in _STOPWORDS]
    if kept and len(kept) < len(words):
        reason += "; stopwords removed"
        score += 0.05

    slug_words = [w for w in kept if w]
    slug = "_".join(slug_words) if slug_words else re.sub(
        r"[^a-z0-9]+", "_", core.lower()).strip("_")
    if date_prefix:
        slug = f"{date_prefix}_{slug}" if slug else date_prefix

    if text_sample:
        sample = text_sample[:4000].lower()
        hits = sum(1 for w in slug_words if w and w in sample)
        if slug_words and hits / len(slug_words) >= 0.5:
            score += 0.15
            reason += "; slug tokens corroborated by content"
            tags.append("content-verified")
        # crude domain sniff from content
        for key, dom in (("master equation", "theophysics"),
                         ("axiom", "theophysics"),
                         ("lean", "formal"), ("theorem", "formal"),
                         ("invoice", "finance"), ("receipt", "finance"),
                         ("transcript", "media"), ("lyrics", "media"),
                         ("#!/usr", "code"), ("def ", "code"), ("import ", "code")):
            if key in sample:
                domain = dom
                break

    slug = re.sub(r"_+", "_", slug).strip("_")
    return slug, min(score, 0.97), reason, tags, domain


def propose_name(name: str, rel_parts: tuple[str, ...] = (),
                 text_sample: str = "", *, smart: bool = True) -> Proposal:
    """Full two-layer proposal for a single file or folder name."""
    why = protect_reason(rel_parts or (name,))
    if why:
        return Proposal(name, name, None, name, 1.0, "protected", why)

    normalized, norm_note = normalize_name(name)
    smart_s = None
    score = 0.99
    decision = "propose_normalize"
    reason = norm_note or "lowercase + underscore normalization"
    tags: list[str] = []
    domain = ""

    if normalized == name:
        decision = "no_change"
        reason = "already lowercase with underscores"
        score = 1.0
        return Proposal(name, normalized, None, name, score, decision, reason)

    if smart:
        stem, ext = _split_stem(normalized)
        slug, s_score, s_reason, tags, domain = smart_slug(stem, text_sample)
        smart_s = slug + ext if ext else slug
        if smart_s != normalized and s_score >= 0.75 and smart_s != name:
            decision = "propose_smart"
            score = round(s_score, 2)
            reason = s_reason
        else:
            smart_s = None

    proposed = smart_s or normalized
    return Proposal(name, normalized, smart_s, proposed, score, decision,
                    reason, tags, domain)
