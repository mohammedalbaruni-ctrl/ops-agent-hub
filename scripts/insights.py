"""Run the cross-department analysis and write the report and proposals.

    python -m scripts.insights               # generates the synthetic history if missing
    python -m scripts.insights --regenerate  # fresh history first
"""
import argparse
import sys

import yaml

from ops_hub.config import ROOT
from ops_hub.insights import analyse, render_markdown
from scripts.generate_history import generate


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--regenerate", action="store_true")
    args = ap.parse_args()
    db = ROOT / "data" / "history.db"
    if args.regenerate or not db.exists():
        print("synthetic history:", generate(db))
    result = analyse(db)
    out = ROOT / "reports"
    out.mkdir(exist_ok=True)
    (out / "insights.md").write_text(render_markdown(result), encoding="utf-8")
    proposals = [p for sec in result.values() for p in sec["proposals"]]
    (out / "proposals.yaml").write_text(yaml.safe_dump(proposals, sort_keys=False, allow_unicode=True),
                                        encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    for p in proposals:
        print(f"- [{p['team']}] {p['title']}: {p['impact']}")
    print(f"\nwrote reports/insights.md and reports/proposals.yaml ({len(proposals)} proposals)")


if __name__ == "__main__":
    main()
