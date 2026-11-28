"""
build_index.py — Build the corpus index that sort_one.py matches against.

Scans all known locations and builds a SQLite index of:
- path, filename, extension, size, sha256, title, series, section

This is the "1000 documents" side. Built once, updated incrementally.
"""
import hashlib
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from engine.fingerprint import sha256_file

# Known corpus locations
LOCATIONS = [
    r"\\192.168.2.50\h_hp\Obsidian",
    r"C:\Users\David\Documents\faiththruphysics.com\B_series",
    r"C:\Users\David\Documents\faiththruphysics.com\10_ACTIVE_EFFORTS",
    r"\\192.168.2.50\h_hp\Obsidian\Cross-Domain Coherence Project",
]

SKIP_DIRS = {".obsidian", ".git", ".venv", "__pycache__", "node_modules",
             ".pytest_cache", "_TRASH", "OpenAI_DATA"}
INDEX_EXTS = {".md", ".txt", ".html", ".json", ".csv", ".py", ".xlsx"}

def create_db(db_path: str):
    conn = sqlite3.connect(db_path)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS corpus (
            path TEXT PRIMARY KEY,
            filename TEXT,
            extension TEXT,
            size INTEGER,
            sha256 TEXT,
            title TEXT,
            series TEXT,
            section TEXT,
            indexed_at TEXT
        )
    """)
    # 2026-11-27: markers column for seed_scan's series-marker channel.
    try:
        conn.execute("ALTER TABLE corpus ADD COLUMN markers TEXT")
    except sqlite3.OperationalError:
        pass  # column already exists
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sha256 ON corpus(sha256)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_filename ON corpus(filename)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_title ON corpus(title)")
    conn.commit()
    return conn


def extract_title(path: str) -> str:
    """Read first heading from a text file."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("# ") and not line.startswith("## "):                    return line[2:].strip()
    except (OSError, UnicodeDecodeError):
        pass
    return ""


def extract_markers_for_index(path: str, filename: str) -> str:
    """Series/identity markers from the filename and the first 40k chars."""
    from engine.seed_scan import extract_markers
    text = ""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read(40_000)
    except (OSError, UnicodeDecodeError):
        pass
    return " ".join(extract_markers(filename + "\n" + text))


def scan_location(conn: sqlite3.Connection, root: str):
    """Walk a location and index every file."""
    from datetime import datetime, timezone
    count = 0
    for dirpath, dirnames, filenames in os.walk(root):
        # Skip junk directories
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for f in filenames:
            ext = os.path.splitext(f)[1].lower()
            if ext not in INDEX_EXTS:
                continue
            fp = os.path.join(dirpath, f)
            try:
                size = os.path.getsize(fp)
                if size == 0:
                    continue
                h = sha256_file(fp) if size < 50_000_000 else ""
                title = extract_title(fp) if ext in (".md", ".txt", ".html") else ""
                markers = extract_markers_for_index(fp, f) if ext in (".md", ".txt", ".html") else ""
                # Infer series/section from path
                rel = os.path.relpath(fp, root)
                parts = rel.split(os.sep)
                series = parts[0] if len(parts) > 1 else ""
                section = parts[1] if len(parts) > 2 else ""
                conn.execute("""
                    INSERT OR REPLACE INTO corpus
                    (path, filename, extension, size, sha256, title, series, section, indexed_at, markers)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (fp, f, ext, size, h, title, series, section,
                      datetime.now(timezone.utc).isoformat(), markers))
                count += 1
                if count % 500 == 0:
                    print(f"  Indexed {count} files...")
                    conn.commit()
            except (OSError, PermissionError) as e:
                print(f"  Skip {fp}: {e}")
    conn.commit()
    return count


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Build corpus index")
    parser.add_argument("--db", default="corpus_index.sqlite", help="Output database")
    parser.add_argument("--locations", nargs="*", default=LOCATIONS, help="Paths to scan")
    args = parser.parse_args()

    conn = create_db(args.db)
    total = 0
    for loc in args.locations:
        print(f"Scanning: {loc}")
        if os.path.exists(loc):
            n = scan_location(conn, loc)
            print(f"  → {n} files indexed")
            total += n
        else:
            print(f"  → Location not accessible: {loc}")
    conn.close()
    print(f"\nDone. {total} files indexed in {args.db}")