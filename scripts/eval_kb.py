"""Knowledge-base retrieval eval: keyword vs vector vs hybrid.

    python -m scripts.eval_kb                  # all modes (vector needs Ollama + nomic-embed-text)
    python -m scripts.eval_kb --modes keyword  # no model needed

Each question in evals/kb_retrieval.yaml is labelled with the article that answers it.
hit@1 = the right article came first; hit@3 = in the top 3; MRR = mean of 1/rank.
"""
import argparse
import tempfile
from pathlib import Path

import yaml

from ops_hub.config import ROOT, get_settings
from ops_hub.kb import VectorIndex, fuse, keyword_rank, ollama_embedder
from ops_hub.systems import connect, init_db


def score(rankings: dict[str, list[str]], cases: list[dict]) -> dict:
    hit1 = hit3 = rr = 0.0
    misses = []
    for c in cases:
        ranked = rankings[c["q"]]
        pos = ranked.index(c["answer"]) + 1 if c["answer"] in ranked else None
        hit1 += pos == 1
        hit3 += bool(pos and pos <= 3)
        rr += 1 / pos if pos else 0
        if pos != 1:
            misses.append(f"{c['q']!r} -> {ranked[:3]} (want {c['answer']})")
    n = len(cases)
    return {"hit@1": round(hit1 / n, 2), "hit@3": round(hit3 / n, 2), "mrr": round(rr / n, 3), "misses": misses}


def articles() -> list[dict]:
    db = Path(tempfile.mkdtemp()) / "s.db"
    init_db(db, reset=True)
    with connect(db) as c:
        return [dict(r) for r in c.execute("SELECT * FROM kb_articles")]


def run(modes: list[str], embedder=None) -> dict:
    cases = yaml.safe_load((ROOT / "evals" / "kb_retrieval.yaml").read_text())
    arts = articles()
    kw = {c["q"]: keyword_rank(arts, c["q"]) for c in cases}
    results = {"keyword": score(kw, cases)} if "keyword" in modes else {}
    if {"vector", "hybrid"} & set(modes):
        s = get_settings()
        index = VectorIndex(Path(tempfile.mkdtemp()) / "v.db", embedder or ollama_embedder(s.ollama_base_url, s.embedding_model))
        index.sync(arts)
        vec = {c["q"]: index.rank(c["q"], k=5) for c in cases}
        if "vector" in modes:
            results["vector"] = score(vec, cases)
        if "hybrid" in modes:
            results["hybrid"] = score({q: fuse(vec[q], kw[q]) for q in vec}, cases)
    return results


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--modes", default="keyword,vector,hybrid")
    res = run(ap.parse_args().modes.split(","))
    print(f"{'mode':8} hit@1  hit@3  MRR")
    for mode, r in res.items():
        print(f"{mode:8} {r['hit@1']:.2f}   {r['hit@3']:.2f}   {r['mrr']:.3f}")
    for mode, r in res.items():
        for m in r["misses"]:
            print(f"  [{mode}] {m}")
