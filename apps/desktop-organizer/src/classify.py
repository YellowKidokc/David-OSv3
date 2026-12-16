"""Classification + Lossless Summary for the FIS Organizer.

Three of David's requirements live here:
- classify text with the repo's real FIS classifier (domain / law / CHI factor)
- Master Equation naming: enrich proposals with ME variable context when the
  observe-only ME intake knows the file (engine.me_rename_bridge)
- emit the Lossless Summary artifact (ULSMP shape from
  _LOSSLESS_SUMMARY/UNIVERSAL_LOSSLESS_SUMMARY_META_PROMPT.md) so the FIS
  document is a dense, reconstructable record of the folder.

All engine imports are lazy and fall back gracefully — the app must run from a
fresh clone and in tests without the heavy engines.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[3]
ME_INTAKE_DB = REPO / "_data" / "registry.sqlite"

_engines_tried = False
_fis_classifier = None
_me_bridge = None


def _load_engines() -> None:
    global _engines_tried, _fis_classifier, _me_bridge
    if _engines_tried:
        return
    _engines_tried = True
    fis_dir = REPO / "file-intelligence-system"
    for p in (str(REPO), str(fis_dir)):
        if p not in sys.path:
            sys.path.insert(0, p)
    try:
        import fis_classifier  # type: ignore
        _fis_classifier = fis_classifier
    except Exception:
        _fis_classifier = None
    try:
        from engine import me_rename_bridge  # type: ignore
        _me_bridge = me_rename_bridge
    except Exception:
        try:
            import me_rename_bridge  # type: ignore
            _me_bridge = me_rename_bridge
        except Exception:
            _me_bridge = None


def classify_text(text: str) -> dict[str, Any]:
    """Real FIS classification: domain, law, CHI factor (0-3 each)."""
    _load_engines()
    out: dict[str, Any] = {"domain": "", "domain_score": 0,
                           "law": "", "law_score": 0, "chi": {}}
    if not text or _fis_classifier is None:
        return out
    low = text[:200_000]
    try:
        dom, ds = _fis_classifier.score_domain(low)
        out["domain"] = "" if dom == "unknown" else dom
        out["domain_score"] = ds
        law, ls = _fis_classifier.score_law(low)
        out["law"] = law
        out["law_score"] = ls
        for key in ("grad_chi", "curl_chi", "div_chi", "lap_chi"):
            try:
                s = _fis_classifier.score_chi_factor(low, key)
            except Exception:
                s = 0
            if s:
                out["chi"][key] = s
    except Exception:
        pass
    return out


def me_context(path: Path, intake_db: Path | None = None) -> dict[str, Any]:
    """ME intake context for a file, if the observe-only intake knows it."""
    _load_engines()
    if _me_bridge is None:
        return {}
    db = Path(intake_db) if intake_db else ME_INTAKE_DB
    try:
        info = _me_bridge.read_intake(db, path)
    except Exception:
        return {}
    return info or {}


def me_enrich_name(proposed_name: str | None, me_primary: int | None) -> str | None:
    _load_engines()
    if _me_bridge is None or not proposed_name:
        return proposed_name
    try:
        return _me_bridge.add_name_context(proposed_name, me_primary)
    except Exception:
        return proposed_name


LOSSLESS_VERSION = "ULSMP/Noetrix-Hybrid/v1"

STATUS_CODES = {"D": "decided", "P": "proposed", "U": "uncertain/unverified",
                "I": "implemented"}
EVIDENCE_CODES = {"V": "verified by classifier/content",
                  "A": "assistant inference", "Q": "user-supplied"}
DOMAIN_CODES = {"TECH": "code/systems", "THEO": "theology/faith",
                "PHYS": "physics/science", "OPS": "filesystem/workflow",
                "GEN": "general"}


def _domain_code(domain: str, law: str) -> str:
    d = (domain or "").lower()
    if any(k in d for k in ("theo", "faith", "spirit")) or "chi" in (law or ""):
        return "THEO" if "chi" not in (law or "") else "PHYS"
    if any(k in d for k in ("phys", "math", "formal")) or law:
        return "PHYS"
    if any(k in d for k in ("code", "tech", "dev")):
        return "TECH"
    return "GEN"


def build_lossless_summary(root: Path, files: list[dict[str, Any]],
                           folders: list[dict[str, Any]],
                           actions: list[str] | None = None) -> dict[str, Any]:
    """Lossless Summary artifact for the scope — the FIS document's dense map."""
    by_domain: dict[str, int] = {}
    segments = []
    for f in files:
        dom = f.get("domain", "") or "unknown"
        by_domain[dom] = by_domain.get(dom, 0) + 1
        act = f.get("action", "")
        segments.append({
            "id": Path(f["path"]).name,
            "st": "P" if act or f.get("rename_decision", "").startswith("propose")
                  else "D",
            "ev": "V" if f.get("content_preview") or f.get("domain") else "A",
            "dom": _domain_code(f.get("domain", ""), f.get("law", "")),
            "domain": dom, "law": f.get("law", "") or None,
            "chi": f.get("chi", {}) or None,
            "bytes": f.get("size", 0),
            "sha256": (f.get("sha256") or "")[:16] or None,
            "decision": act or f.get("rename_decision", "") or None,
            "proposed": f.get("proposed_name") or None,
        })
    for d in folders:
        segments.append({"id": Path(d["path"]).name, "st": "D", "ev": "A",
                         "dom": "OPS", "dir": True,
                         "decision": d.get("rename_decision") or None,
                         "proposed": d.get("proposed_name") or None})
    thesis = (f"{len(files)} files across {len(folders)} folders under {root}; "
              f"highest-gravity domains: "
              + (", ".join(f"{k}×{v}" for k, v in
                           sorted(by_domain.items(), key=lambda kv: -kv[1])[:4])
                 or "none classified"))
    return {
        "version": LOSSLESS_VERSION,
        "claim": "High-fidelity compression of this folder scan; every file "
                 "represented with status/evidence/domain codes; expand via "
                 "the folder.fis.json files list.",
        "scope": {
            "corpus_bounds": str(root),
            "exclusions": "protected system/package/canon-grammar names skipped",
            "fidelity_limits": "content previews capped; classification is "
                               "keyword-evidence based (see evidence codes)",
        },
        "legend": {"status_codes": STATUS_CODES,
                   "evidence_codes": EVIDENCE_CODES,
                   "domain_codes": DOMAIN_CODES},
        "root_thesis": thesis,
        "actions_requested": list(actions or []),
        "segments": segments,
    }
