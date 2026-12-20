"""The warehouse is built correctly and the BI agent's SQL access is read-only and bounded."""
import pytest

from ops_hub import warehouse as wh
from ops_hub.systems import init_db
from ops_hub.tools import ToolError
from scripts.generate_history import generate


@pytest.fixture(scope="module")
def w(tmp_path_factory):
    d = tmp_path_factory.mktemp("wh")
    generate(d / "history.db", seed=7)
    init_db(d / "systems.db")
    counts = wh.build(d / "history.db", d / "systems.db", d / "warehouse.duckdb")
    assert counts["fact_tickets"] == 900 and counts["dim_date"] == 184
    return wh.Warehouse(d / "warehouse.duckdb")


def test_schema_is_described_for_the_agent(w):
    tables = {t["table"]: t for t in w.list_tables()}
    assert set(tables) == set(wh.DESCRIPTIONS)
    assert "has_kb_article" in tables["fact_tickets"]["columns"]


def test_figures_used_by_the_evals(w):
    # if the history generator changes, these and evals/cases.yaml must change together
    assert w.query("SELECT ROUND(100.0 * AVG(CASE WHEN outcome = 'escalated' THEN 1 ELSE 0 END), 1) "
                   "FROM fact_tickets")["rows"] == [[59.8]]
    top = w.query("SELECT v.vendor_name, COUNT(*) n FROM fact_invoices i JOIN dim_vendor v USING (vendor_id) "
                  "WHERE decision = 'rejected' GROUP BY 1 ORDER BY n DESC LIMIT 1")["rows"]
    assert top == [["Brightdesk Furniture", 60]]
    gap = w.query("WITH x AS (SELECT topic, COUNT(*) n FROM fact_tickets WHERE outcome = 'escalated' "
                  "AND NOT has_kb_article GROUP BY topic) SELECT * FROM x ORDER BY n DESC LIMIT 1")["rows"]
    assert gap == [["PowerShell module install error", 83]]


@pytest.mark.parametrize("sql, why", [
    ("DELETE FROM fact_tickets", "only SELECT"),
    ("DROP TABLE dim_date", "only SELECT"),
    ("SELECT 1; DROP TABLE dim_date", "one statement"),
    ("SELECT * FROM read_csv('/etc/passwd')", "disabled"),
    ("SELECT * FROM 'https://example.com/x.parquet'", "disabled"),
    ("SELECT * FROM no_such_table", "SQL error"),
])
def test_refuses_writes_files_and_bad_sql(w, sql, why):
    with pytest.raises(ToolError, match=why):
        w.query(sql)
    assert w.query("SELECT COUNT(*) FROM fact_tickets")["rows"] == [[900]]


def test_results_are_capped(w):
    r = w.query("SELECT * FROM fact_tickets")
    assert r["row_count"] == wh.MAX_ROWS and r["truncated"] is True


def test_slow_queries_are_stopped(w, monkeypatch):
    monkeypatch.setattr(wh, "TIMEOUT_S", 0.2)
    with pytest.raises(ToolError, match="longer than"):
        w.query("SELECT COUNT(*) FROM range(10000000000) a")
