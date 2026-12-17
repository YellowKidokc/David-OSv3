"""Keeper classifier — routing proposals, not just renames.

A lot of weighed files do not belong in the folder they sit in. The classifier
scores each file against the top-level destination folders by token overlap
(folder names + tokens harvested from each folder's own readme/index files),
and files a MOVE proposal when the match is confident and the file is not
already there. David rules in the GUI; the profile gate (engine.gate) is
consulted before any auto-move.
"""
from __future__ import annotations
import re
from pathlib import Path

WORD = re.compile(r'[a-z0-9]{3,}')
STOP = {'the', 'and', 'for', 'with', 'this', 'that', 'from', 'into', 'your', 'are', 'was', 'html', 'file', 'files', 'copy', 'ver'}
INDEX_FILES = ('readme.md', 'index.md', '00_start_here.md', '00_start_here.txt', '_overview.md')


def _tokens(text: str):
    return {w for w in WORD.findall(text.lower()) if w not in STOP and not w.isdigit()}


class FolderIndex:
    """Top-level destination folders with token profiles harvested read-only."""

    def __init__(self, root: Path, max_folders: int = 40):
        self.root = root
        self.folders: dict[str, set] = {}
        for child in sorted(root.iterdir()):
            if not child.is_dir() or child.name.startswith(('#', '$', '__', '.')):
                continue
            toks = _tokens(child.name.replace('_', ' ').replace('-', ' '))
            for idx in INDEX_FILES:
                f = child / idx
                if f.is_file() and f.stat().st_size < 400_000:
                    try:
                        toks |= _tokens(f.read_text(encoding='utf-8', errors='replace')[:20000])
                    except OSError:
                        pass
                    break
            if toks:
                self.folders[child.name] = toks
            if len(self.folders) >= max_folders:
                break

    def route(self, rel_path: str, name: str, current_folder: str):
        """Return (dest_folder, score 0-100, matched) or None."""
        name_toks = _tokens(Path(name).stem.replace('_', ' ').replace('-', ' '))
        if not name_toks:
            return None
        best, best_score = None, 0.0
        for folder, ftoks in self.folders.items():
            if folder.lower() == current_folder.lower():
                continue
            hits = name_toks & ftoks
            if not hits:
                continue
            score = 100.0 * len(hits) / max(1, min(len(name_toks), 6))
            if len(hits) >= 2 and score > best_score:
                best, best_score = folder, min(score, 99.0)
        if best and best_score >= 60.0:
            return best, round(best_score, 1), sorted(name_toks & self.folders[best])
        return None
