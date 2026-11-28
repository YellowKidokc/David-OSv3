# 04_SORT_PIPELINE
## One File at a Time Against the Whole Corpus

**The lesson:** scanning 1000 documents and asking "which ones are close" doesn't work.
Scanning ONE file against those 1000 and asking "where does THIS one go" works.

---

## Architecture

```
INPUT: one file (or one series/folder unit)
  │
  ├─ Step 1: SCAN — read file, extract: title, first 30 lines, 
  │          type, subject, any series markers, any parent refs
  │
  ├─ Step 2: RULES — run R01-R26 as coded checks
  │          Output: { matches: [], violations: [], bin: null }
  │          If rules produce a clear bin → skip to Step 5
  │
  ├─ Step 3: MATCH — compare this file against the corpus index
  │          "Does this file already have a home?"
  │          "Is there a duplicate?"
  │          "Does it belong to a known series?"
  │          Uses: filename, content hash, subject keywords, 
  │          series markers, parent refs
  │          Output: { candidates: [{path, score, reason}] }
  │
  ├─ Step 4: ESCALATION (only if Steps 2+3 don't resolve)
  │   │
  │   ├─ 4a: JEB (cheap binary) — "Is this a series? Y/N" 
  │   │       confidence > 0.8 → accept, move on
  │   │       1-3 failures → escalate
  │   │
  │   ├─ 4b: DEEPSEEK — fuller reasoning, structured JSON out
  │   │       resolves → new rule candidate logged
  │   │       can't resolve → HOLD
  │   │
  │   └─ 4c: HOLD — stays for David or crew AI
  │          marked with reason, what was tried, what failed
  │
  ├─ Step 5: ROUTE — produce the move instruction
  │          { source, destination, bin, rule_ids, evidence }
  │
  └─ Step 6: VERIFY — second pass on the proposed move
             Pre-check: does this violate any rule?
             Post-check: after move, is anything broken?
             Every HOLD that gets resolved → new rule (R27+)
```

## The Corpus Index

Before the pipeline runs, we need an index of what exists WHERE.This is the "1000 documents" side. It gets built once and updated incrementally.

```json
{
  "path": "\\\\192.168.2.50\\h_hp\\Obsidian\\Cross-Domain Coherence Project\\05_Theological_Engineering\\05-01_PROOF_Physics_of_Resurrection.md",
  "title": "Physics of Resurrection",
  "sha256": "abc123...",
  "subjects": ["resurrection", "physics", "theological engineering"],
  "series": "Cross-Domain",
  "section": "05_Theological_Engineering",
  "type": "paper"
}
```

One row per file. SQLite or JSON. The pipeline reads this to answer
"does this file already have a home?" in milliseconds.

## Files in this folder

| File | What it does |
|------|-------------|
| `README.md` | This file — architecture and rules |
| `sort_one.py` | The main pipeline — takes one file, runs all steps |
| `build_index.py` | Builds the corpus index from all known locations |
| `rules.py` | R01-R26+ as executable Python checks |
| `escalate.py` | Jeb → DeepSeek → HOLD escalation chain |
| `verify.py` | Pre/post check matrix |
| `_CREW_SORT_RULES.md` | → pointer to `10_ACTIVE_EFFORTS\_CREW_SORT_RULES.md` |

## Key principle

The pipeline SORTS. It does not EDIT, REWRITE, or PROMOTE.
It proposes a destination and a rule ID. A second pass verifies.
David executes. Every resolution that required a stop becomes 
a new coded rule so that stop never happens again.

## What already exists in David-OS

These modules wire into the pipeline:
- `engine/routing_predicates.py` — routing decision logic
- `engine/decision_loop.py` — the loop structure
- `engine/gate.py` — gate checks (pre/post matrix)
- `engine/reviewed_folder_cleanup.py` — cleanup after review
- `engine/sort_line_verify.py` — sort line verification
- `engine/fingerprint.py` — file hashing/matching
- `rule_brick/` — rule engine with questions.json
- `fis/gate.py`, `fis/gate_rules.py` — FIS gate rules
- `docs/ESCALATION_LOOP_SPEC_v0_1.md` — escalation spec

The pipeline doesn't replace these. It wires them together
in the right order with the one-file-at-a-time constraint.
---

## David's clarification, 2026-11-27 (recorded by Kimi)

The one-file doctrine has two halves, and the second half is the point:
not just "where does THIS one go" (routing), but "let that one paper scan
all the rest to find ITS OWN" (family gathering). A seed paper pulls its
duplicates, versions, series siblings, and witnesses out of the pile;
routing decisions come after the family is visible. Repeat seed by seed.
The failure mode this kills: scanning everything at once and asking the
machine to connect everything to everything.
