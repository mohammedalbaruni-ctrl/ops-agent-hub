"""Knowledge-base search: keyword, vector, or both combined (hybrid).

- keyword: counts query words found in the article. Needs nothing, deterministic.
- vector:  embeds articles and the query with an embedding model served by Ollama
           (nomic-embed-text by default) and stores the vectors in SQLite with the
           sqlite-vec extension, so the "vector database" is one file, no server.
- hybrid:  runs both and merges the two rankings with reciprocal rank fusion.

If the embedding model can't be reached, vector and hybrid fall back to keyword
search and say so in the result, rather than failing the agent's run.

Articles are re-embedded only when their text changes (a hash per article).
"""
import hashlib
import logging
import re
import sqlite3
from collections.abc import Callable
from pathlib import Path

# Imported here, at server start, on purpose. sqlite_vec imports numpy when numpy is
# installed, and on Windows that import stalled for 60 s when it first happened inside the
# MCP server's worker thread. In the main thread at start-up it takes 0.2 s.
import sqlite_vec
from sqlite_vec import serialize_float32

log = logging.getLogger(__name__)

Embedder = Callable[[list[str]], list[list[float]]]


def keyword_rank(articles: list[dict], query: str) -> list[str]:
    words = {w for w in re.findall(r"[a-z]+", query.lower()) if len(w) > 2}
    scored = []
    for a in articles:
        text = f"{a['title']} {a['body']}".lower()
        score = sum(1 for w in words if w in text or w.rstrip("s") in text)
        if score:
            scored.append((score, a["kb_id"]))
    scored.sort(key=lambda x: -x[0])
    return [kb_id for _, kb_id in scored]


def ollama_embedder(base_url: str, model: str, timeout: float = 120) -> Embedder:
    """timeout covers loading the model on first use (can take a minute on a busy GPU)."""
    import httpx

    def embed(texts: list[str]) -> list[list[float]]:
        r = httpx.post(f"{base_url}/api/embed", json={"model": model, "input": texts}, timeout=timeout)
        r.raise_for_status()
        return r.json()["embeddings"]

    return embed


def _connect_vec(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    conn.enable_load_extension(False)
    return conn


class VectorIndex:
    """Article embeddings in a sqlite-vec table, kept next to the systems DB."""

    def __init__(self, path: Path, embed: Embedder, doc_prefix: str = "search_document: ",
                 query_prefix: str = "search_query: "):
        self.path, self.embed = path, embed
        self.doc_prefix, self.query_prefix = doc_prefix, query_prefix

    def sync(self, articles: list[dict]) -> int:
        """Embed new or changed articles. Returns how many were (re)embedded."""
        def digest(a):
            return hashlib.sha256(f"{a['title']}\n{a['body']}".encode()).hexdigest()[:16]

        with _connect_vec(self.path) as c:
            c.execute("CREATE TABLE IF NOT EXISTS kb_vec_meta (rid INTEGER PRIMARY KEY, kb_id TEXT UNIQUE, hash TEXT)")
            known = {kb: (rid, h) for rid, kb, h in c.execute("SELECT rid, kb_id, hash FROM kb_vec_meta")}
            todo = [a for a in articles if known.get(a["kb_id"], (None, None))[1] != digest(a)]
            if not todo:
                return 0
            vectors = self.embed([f"{self.doc_prefix}{a['title']}. {a['body']}" for a in todo])
            dim = len(vectors[0])
            c.execute(f"CREATE VIRTUAL TABLE IF NOT EXISTS kb_vec USING vec0(embedding float[{dim}] distance_metric=cosine)")
            for a, v in zip(todo, vectors):
                if a["kb_id"] in known:
                    rid = known[a["kb_id"]][0]
                    c.execute("DELETE FROM kb_vec WHERE rowid = ?", (rid,))
                    c.execute("UPDATE kb_vec_meta SET hash = ? WHERE rid = ?", (digest(a), rid))
                else:
                    rid = c.execute("INSERT INTO kb_vec_meta (kb_id, hash) VALUES (?, ?)",
                                    (a["kb_id"], digest(a))).lastrowid
                c.execute("INSERT INTO kb_vec (rowid, embedding) VALUES (?, ?)", (rid, serialize_float32(v)))
        return len(todo)

    def rank(self, query: str, k: int = 5) -> list[str]:
        q = self.embed([f"{self.query_prefix}{query}"])[0]
        with _connect_vec(self.path) as c:
            rows = c.execute(
                "SELECT m.kb_id FROM kb_vec v JOIN kb_vec_meta m ON m.rid = v.rowid "
                "WHERE v.embedding MATCH ? AND k = ? ORDER BY v.distance", (serialize_float32(q), k)).fetchall()
        return [r[0] for r in rows]


def fuse(*rankings: list[str], k: int = 60) -> list[str]:
    """Reciprocal rank fusion: an article high in either list ends up high overall."""
    score: dict[str, float] = {}
    for ranking in rankings:
        for pos, kb_id in enumerate(ranking):
            score[kb_id] = score.get(kb_id, 0) + 1 / (k + pos + 1)
    return sorted(score, key=lambda x: -score[x])


def search(articles: list[dict], query: str, mode: str, index: VectorIndex | None, limit: int = 2) -> dict:
    by_id = {a["kb_id"]: a for a in articles}
    used, note = mode, None
    kw = keyword_rank(articles, query)
    ranking = kw
    if mode in ("vector", "hybrid") and index is not None:
        try:
            index.sync(articles)
            vec = index.rank(query, k=5)
            ranking = vec if mode == "vector" else fuse(vec, kw)
        except Exception as e:  # embedding model down: degrade, don't fail the agent
            log.warning("vector search unavailable, using keyword search: %s", type(e).__name__)
            used, note = "keyword", "vector search unavailable; fell back to keyword search"
    elif mode != "keyword":
        used = "keyword"
    result = {"mode": used, "articles": [by_id[i] for i in ranking[:limit]]}
    if note:
        result["note"] = note
    return result
