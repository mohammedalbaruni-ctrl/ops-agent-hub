"""The analysis must find the patterns planted in the synthetic history, and only those."""
import sqlite3

import pytest

from ops_hub.insights import analyse, render_markdown
from scripts.generate_history import generate


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    db = tmp_path_factory.mktemp("hist") / "history.db"
    generate(db, seed=7)
    return analyse(db)


def test_history_is_deterministic(tmp_path):
    a, b = tmp_path / "a.db", tmp_path / "b.db"
    generate(a, 7), generate(b, 7)
    q = "SELECT COUNT(*), SUM(amount_eur) FROM hist_invoices"
    assert sqlite3.connect(a).execute(q).fetchone() == sqlite3.connect(b).execute(q).fetchone()


def test_finds_every_kb_gap_and_no_false_ones(result):
    gaps = {d.split(" (")[0] for p in result["support"]["proposals"] for d in p["details"]}
    assert gaps == {"PowerShell module install error", "Intune device not syncing",
                    "sensitivity labels missing in report", "bulk license reassignment", "Teams guest access report"}


def test_finance_flags_overruled_rules(result):
    titles = " ".join(p["title"] for p in result["finance"]["proposals"])
    assert "clean, at or above EUR 5,000" in titles          # reviewers approve almost all
    assert "quantity short" in titles                          # reviewers reject almost all
    assert any("AUTO_POST_LIMIT_EUR" in p["change"] for p in result["finance"]["proposals"])


def test_borderline_band_is_watched_not_changed(result):
    band = next(t for t in result["finance"]["table"] if t["band"] == "price 2-3% above PO")
    assert 0.8 <= band["approval_rate"] < 0.9 and "close to the line" in band["note"]
    assert not any("price 2-3%" in p["title"] for p in result["finance"]["proposals"])


def test_hr_never_proposes_admin_and_skips_tiny_samples(result):
    titles = [p["title"] for p in result["hr"]["proposals"]]
    assert titles == ["Add crm:standard to the Support Engineer profile"]   # knowledge_base:read has n=5


def test_report_renders(result):
    md = render_markdown(result)
    assert md.startswith("# Operations insights") and "synthetic" in md and "| topic |" in md
