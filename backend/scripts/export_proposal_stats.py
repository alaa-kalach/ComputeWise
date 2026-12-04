"""Write evaluation/results/proposal_stats.json: how the review's proposals were received on the
database in DATABASE_URL (task 12), for evaluation/results/RESULTS.md.

From backend/, against the live database:
    python -m scripts.export_proposal_stats            # every department, all time

Reads only. The file holds counts per kind of proposal and the latest rejection notes, no ids.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

from sqlmodel import Session

from app.core.db import get_engine
from app.insight.proposal_stats import proposal_stats

OUT = Path(__file__).resolve().parents[2] / "evaluation" / "results" / "proposal_stats.json"


def main() -> int:
    with Session(get_engine()) as session:
        stats = proposal_stats(session)  # no department or professor: every proposal
    stats["exported_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    OUT.write_text(json.dumps(stats, indent=1) + "\n")
    print(f"{stats['decided']} of {stats['total']} decided, approval rate {stats['approval_rate']}; wrote {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
