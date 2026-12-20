"""Build the DuckDB warehouse (data/warehouse.duckdb) from the operations history.

    python -m scripts.build_warehouse

Run scripts.generate_history first if data/history.db doesn't exist.
"""
from ops_hub.config import ROOT
from ops_hub.systems import init_db
from ops_hub.warehouse import build


def main() -> None:
    """Build (or rebuild) the warehouse; also called by the evals when it is missing."""
    data = ROOT / "data"
    if not (data / "history.db").exists():
        from scripts.generate_history import generate

        generate(data / "history.db", 7)
    init_db(data / "systems.db")
    counts = build(data / "history.db", data / "systems.db", data / "warehouse.duckdb")
    for table, n in counts.items():
        print(f"{table:22s} {n:6d} rows")
    print("wrote data/warehouse.duckdb")


if __name__ == "__main__":
    main()
