# Desktop Organizer (River FIS skin)

Organizes a folder the way David asked: **lowercase + underscore names**,
smarter content-informed names where possible, **one FIS document per folder**
holding every file's record, and **one SQLite FTS5 DB per scope** (Desktop,
Documents, Downloads, OneDrive, …) built from those folder documents.
Browser UI styled after the River FIS prototypes (`river-fis-1-scan-pick.html`,
`river-fis-2-intelligence-mode.html`, `post-scan-executive-report.html` —
their CSS tokens live in `web/*.css`).

**Proposal-only until you approve.** The scanner never renames, moves, deletes
or edits anything it scans. Renames apply only after the explicit
*Approve & Run* click, and every change lands in a changeset ledger with
**Undo**.

## FIS documents (David's ruling, 2026-12-16)

- **Every folder gets one `folder.fis.json`** — the folder's own record plus a
  full record for every file in it (proposed name, tags, domain, fingerprint,
  content preview). This is what the harvester reads.
- **Per-file `.fis.json` sidecars only in Obsidian scopes** — regular scopes
  (Desktop, Documents, Downloads, OneDrive) get folder documents only.
- **One SQLite DB per scope** — `data/indexes/<scope>.sqlite`
  (e.g. `h_desktop.sqlite`, `c_downloads.sqlite`, `c_onedrive.sqlite`):
  `h:/desktop` → `h_desktop`, `C:/Users/David/Downloads` → `c_downloads`.
  Search unions all scope DBs.

## Run

```bat
START.bat
```

or `python -m src.server --port 8420` from this folder. Opens
http://127.0.0.1:8420/ — Scan & Pick page.

## Pages

| Page | What it does |
|---|---|
| `/` Scan & Pick | Pick a folder, scan it, see summary stats. |
| `/intel` Intelligence Mode | Review every rename proposal, approve/hold per file, apply the batch, undo. |
| `/report` | Executive report (plain-language outcome, evidence map, predicted actions, review gates). |
| `/search` | Search Everything — one box over every scope's SQLite (bm25 + snippets). |

## Pipeline

1. `scanner.py` — observe-only walk → `data/inventory.sqlite`; groups
   same-size files and SHA-256s them to find exact duplicates; writes
   `folder.fis.json` in every folder (plus per-file sidecars in Obsidian).
2. `naming.py` — deterministic lowercase/underscore normalization, plus a
   scored smart-name layer (dates, token cleanup, content corroboration).
   Protected: system folders, `.git` / `.venv` / `node_modules`, and names
   already following the SERIES.POSITION.SLUG naming grammar.
3. `applier.py` — simulate → confirm → apply → undo (case-only renames go
   through a temp name; folder documents ride along and are regenerated;
   receipts in `data/receipts/`).
4. `report.py` — executive report HTML per scan (`data/reports/`).
5. `searchdb.py` — harvests every folder document into that scope's SQLite
   (FTS5, porter tokenizer, bm25 ranking).

## Rules honored

- No AI moves David's originals — apply requires the GUI confirm.
- Every destructive-ish action is gated, logged, and undoable.
- Stdlib only (`http.server` + `sqlite3`) — portable after a fresh clone.
- Duplicate groups are flagged, never deleted.

## Tests

```bash
cd D:\GitHub\David-OSv3
python -m pytest apps/desktop-organizer/tests -q
```
