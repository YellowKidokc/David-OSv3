"""semantic_family.py — finder #3: one paper finds its family by MEANING.

David's protocol (2026-11-27): three to four independent finders; agreement is
the evidence. This engine is deliberately blind to everything seed_scan and
link_family use — no markers, no filenames, no links, no ids. It embeds the
seed's text and every candidate's text and ranks by cosine similarity, so a
paper whose family signals were renamed away can still find home.

Provider: local Ollama (nomic-embed-text) — no paid API, per standing rule.
The hub's hub/workers/embedding_worker.py is a hash-based placeholder and is
NOT semantic; do not confuse the two.

If Ollama is unreachable the engine abstains (empty family, error recorded) —
a finder that cannot see must say so, not guess.

Cache: embeddings live in the corpus DB (apps/sort/build_index.py schema)
in a semantic_cache table keyed by path, invalidated on mtime/size change.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import urllib.request
from datetime import datetime, timezone

DEFAULT_MODEL = "nomic-embed-text"
DEFAULT_URL = "http://localhost:11434"
DEFAULT_THRESHOLD = 0.55
TEXT_CHARS = 6000  # nomic context is 8192 tokens; keep the sample modest


# ---------------------------------------------------------------- embeddings

def embed_ollama(text: str, *, model: str = DEFAULT_MODEL, url: str = DEFAULT_URL,
                 timeout: float = 30.0) -> list[float]:
    """Real embedding via local Ollama. Raises on any failure — callers abstain."""
    payload = json.dumps({"model": model, "input": text}).encode("utf-8")
    req = urllib.request.Request(f"{url}/api/embed", data=payload,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    vectors = data.get("embeddings") or []
    if not vectors or not vectors[0]:
        raise RuntimeError(f"ollama returned no embedding (model {model})")
    return vectors[0]


def ollama_available(*, model: str = DEFAULT_MODEL, url: str = DEFAULT_URL) -> bool:
    try:
        with urllib.request.urlopen(f"{url}/api/tags", timeout=3) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return any(m.get("name", "").startswith(model) for m in data.get("models", []))
    except Exception:
        return False


def cosine(left: list[float], right: list[float]) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    na = sum(a * a for a in left) ** 0.5
    nb = sum(b * b for b in right) ** 0.5
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


# --------------------------------------------------------------------- cache

def ensure_cache_table(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS semantic_cache (
            path TEXT PRIMARY KEY,
            mtime REAL,
            size INTEGER,
            model TEXT,
            vector TEXT,
            embedded_at TEXT
        )
    """)
    conn.commit()


def _cached_vector(conn, path: str, model: str) -> list[float] | None:
    row = conn.execute(
        "SELECT mtime, size, vector FROM semantic_cache WHERE path = ? AND model = ?",
        (path, model)).fetchone()
    if not row:
        return None
    try:
        st = os.stat(path)
    except OSError:
        return None
    if abs(st.st_mtime - row[0]) > 1e-6 or st.st_size != row[1]:
        return None  # file changed — embedding is stale
    return json.loads(row[2])


def _store_vector(conn, path: str, model: str, vector: list[float]) -> None:
    try:
        st = os.stat(path)
        mtime, size = st.st_mtime, st.st_size
    except OSError:
        mtime, size = 0.0, 0
    conn.execute(
        "INSERT OR REPLACE INTO semantic_cache (path, mtime, size, model, vector, embedded_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (path, mtime, size, model, json.dumps(vector),
         datetime.now(timezone.utc).isoformat()))
    conn.commit()


# ---------------------------------------------------------------------- text

def _read_text(path: str, limit: int = TEXT_CHARS) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            raw = f.read(limit * 2)
    except OSError:
        return ""
    if path.lower().endswith((".html", ".htm")):
        import re
        raw = re.sub(r"<script.*?</script>", " ", raw, flags=re.S | re.I)
        raw = re.sub(r"<style.*?</style>", " ", raw, flags=re.S | re.I)
        raw = re.sub(r"<[^>]+>", " ", raw)
    return " ".join(raw.split())[:limit]


# ---------------------------------------------------------------------- scan

def scan_seed_semantic(seed_path: str, db_path: str, *,
                       model: str = DEFAULT_MODEL,
                       threshold: float = DEFAULT_THRESHOLD,
                       top_k: int = 10,
                       embed_fn=None) -> dict:
    """One paper finds its family by meaning alone. Advisory; never touches files.

    embed_fn: injectable for tests — signature (text) -> list[float].
    """
    engine = f"semantic/0.1 ({model})"
    embed = embed_fn or (lambda t: embed_ollama(t, model=model))
    seed_abs = os.path.abspath(seed_path)
    seed_sha = ""
    try:
        with open(seed_abs, "rb") as f:
            seed_sha = hashlib.sha256(f.read()).hexdigest()
    except OSError:
        pass

    unknowns = [
        "semantic similarity is evidence, not identity",
        "this engine is blind to markers, filenames, links and ids by design",
        "embeddings are cached per file mtime/size in semantic_cache",
    ]

    seed_text = _read_text(seed_abs)
    if not seed_text:
        unknowns.append("seed text unreadable — abstaining")
        return _receipt(engine, seed_path, seed_sha, "", [], unknowns, status="abstain")

    try:
        seed_vec = embed(seed_text)
    except Exception as exc:  # provider down, model missing, timeout
        unknowns.append(f"embedding provider failed: {exc} — abstaining")
        return _receipt(engine, seed_path, seed_sha, "", [], unknowns, status="abstain")

    conn = sqlite3.connect(db_path)
    ensure_cache_table(conn)
    rows = conn.execute(
        "SELECT path, title FROM corpus WHERE path != ?", (seed_abs,)).fetchall()

    scored = []
    for path, title in rows:
        cand_abs = os.path.abspath(path)
        if cand_abs == seed_abs:
            continue
        vec = _cached_vector(conn, cand_abs, model)
        if vec is None:
            text = _read_text(cand_abs)
            if not text:
                continue
            try:
                vec = embed(text)
            except Exception as exc:
                conn.close()
                unknowns.append(f"embedding provider failed mid-corpus: {exc} — abstaining")
                return _receipt(engine, seed_path, seed_sha, "", [], unknowns, status="abstain")
            _store_vector(conn, cand_abs, model, vec)
        score = cosine(seed_vec, vec)
        if score >= threshold:
            scored.append({"path": cand_abs, "score": round(score, 4),
                           "reasons": [f"semantic similarity {score:.3f} (meaning only, "
                                       f"blind to markers/ids)"]})
    conn.close()

    scored.sort(key=lambda k: -k["score"])
    family = scored[:top_k]
    seed_title = seed_text.split(".")[0][:80]
    return _receipt(engine, seed_path, seed_sha, seed_title, family, unknowns)


def _receipt(engine: str, seed_path: str, seed_sha: str, seed_title: str,
             family: list, unknowns: list, *, status: str = "ok") -> dict:
    return {
        "engine": engine,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "advisory": True,
        "status": status,
        "actions_taken": "none — reading and matching only",
        "seed": {"path": os.path.abspath(seed_path), "sha256": seed_sha,
                 "title": seed_title},
        "family_size": len(family),
        "family": family,
        "unknowns": unknowns,
    }
