"""Vector search plumbing, tested with a tiny fake embedder (no model needed)."""
import hashlib
import math
import re

from ops_hub import tools as t
from ops_hub.kb import VectorIndex, fuse, search
from scripts.eval_kb import run


def fake_embed(texts):
    """Bag of words hashed into 64 dims: crude, but deterministic and offline."""
    out = []
    for text in texts:
        v = [0.0] * 64
        for w in re.findall(r"[a-z]+", text.lower()):
            v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 64] += 1
        norm = math.sqrt(sum(x * x for x in v)) or 1
        out.append([x / norm for x in v])
    return out


def test_index_only_reembeds_changed_articles(tmp_path, db):
    calls = []

    def counting(texts):
        calls.append(len(texts))
        return fake_embed(texts)

    idx = VectorIndex(tmp_path / "v.db", counting)
    arts = t.kb_search.__globals__["connect"](db).execute("SELECT * FROM kb_articles").fetchall()
    arts = [dict(a) for a in arts]
    assert idx.sync(arts) == 17
    assert idx.sync(arts) == 0                      # nothing changed
    arts[0]["body"] += " Also available as Excel."
    assert idx.sync(arts) == 1                      # only the edited one
    assert idx.rank("export the license report csv")[0] == "KB-01"


def test_vector_search_falls_back_when_the_model_is_down(tmp_path, db):
    def down(texts):
        raise ConnectionError("ollama not running")

    r = t.kb_search(db, "export license report", mode="vector", index=VectorIndex(tmp_path / "v.db", down))
    assert r["mode"] == "keyword" and "fell back" in r["note"]
    assert r["articles"][0]["kb_id"] == "KB-01"


def test_fusion_rewards_agreement():
    # B is 2nd in one list and 1st in the other, so it beats X and Y, each high in only one
    assert fuse(["X", "B"], ["B", "Y"])[0] == "B"


def test_retrieval_eval_runs_and_keyword_is_the_floor():
    res = run(["keyword", "vector", "hybrid"], embedder=fake_embed)
    assert set(res) == {"keyword", "vector", "hybrid"}
    assert res["keyword"]["hit@3"] >= 0.5     # CI floor for the no-model baseline
