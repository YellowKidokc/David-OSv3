"""Keeper gates — the rule_brick principles, run as executable checks.

pre_gate(action)  must pass before any mutation; post_gate(action) re-checks after.
Failures block the action and write a gate receipt. Principle sources cited inline.
"""
from __future__ import annotations
import json
from pathlib import Path

PRINCIPLES_URL = 'rule_brick/PRINCIPLES.md'
CONSERVATIVE_PARTS = ('.git', 'node_modules', '.obsidian', 'david-osv3', '__keeper_quarantine',
                      'canon', 'lean 4', 'vault', '.apifiles', 'secrets', '.env')
MOVE_EXTS = {'.lnk', '.exe', '.bat', '.cmd', '.msi', '.ps1', '.dll', '.sys', '.py'}


def _violations(path: str, action: str):
    low = path.lower().replace('/', '\\')
    parts = [p for p in low.split('\\') if p]
    v = []
    if any(c in parts for c in CONSERVATIVE_PARTS):
        v.append('P8 conservative gate: project root / canonical / vault material is excluded')
    if low.endswith(tuple(MOVE_EXTS)):
        v.append('P6 path relationship: executable/script/shortcut names are load-bearing')
    if action == 'rename' and low.endswith(('.html', '.htm', '.md')):
        v.append('P6 check required: same-folder documents may link the old basename — post-gate scans siblings')
    return v


def pre_gate(action: str, path: str) -> tuple[bool, list]:
    v = _violations(path, action)
    return (len(v) == 0), v


def post_gate(action: str, old: str, new: str, siblings_have_reference) -> tuple[bool, list]:
    v = []
    if siblings_have_reference:
        v.append('P6 broken reference: a sibling document names the old basename — revert or fix links first')
    if action in ('rename', 'move') and Path(new).exists():
        v.append('collision: destination already exists')
    return (len(v) == 0), v


def sibling_reference(folder: Path, basename: str) -> bool:
    """Cheap P6 probe: does any sibling .md/.html/.txt contain the basename?"""
    try:
        for f in folder.iterdir():
            if f.suffix.lower() in ('.md', '.html', '.htm', '.txt') and f.is_file() and f.stat().st_size < 2_000_000:
                try:
                    if basename.encode('utf-8', 'ignore').lower() in f.read_bytes().lower():
                        return True
                except OSError:
                    continue
    except OSError:
        return False
    return False


def profile_gate(action: str, path: str):
    """David-OS folder profiles (engine.gate): allow wins; anything else blocks auto."""
    try:
        import json as _json
        from pathlib import Path as _P
        sys_path_added = False
        try:
            import engine.gate as _gate
        except Exception:
            root = _P(__file__).resolve().parents[1]
            import sys as _sys
            _sys.path.insert(0, str(root))
            import engine.gate as _gate
        profiles = {}
        pf = _P(__file__).resolve().parents[1] / 'config' / 'folder_profiles.json'
        if pf.exists():
            try:
                profiles = _json.loads(pf.read_text(encoding='utf-8'))
            except Exception:
                profiles = {}
        low = path.lower().replace('/', '\\')
        prof = {}
        best = 0
        for folder, pr in (profiles or {}).items():
            f = str(folder).lower().replace('/', '\\')
            if low.startswith(f) and len(f) > best:
                best, prof = len(f), pr or {}
        g = _gate.Gate.load(_P(__file__).resolve().parents[1] / 'config' / 'rules', prof)
        d = g.evaluate(action, [path])
        return d.verdict == 'allow', f"{getattr(d, 'verdict', '?')}: " + '; '.join(r.get('reason', '') for r in (d.reasons or []))[:200]
    except Exception:
        return True, 'gate unavailable — advisory only'
