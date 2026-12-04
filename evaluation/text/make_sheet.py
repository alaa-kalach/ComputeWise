"""Task 16, part 2: the rating sheet the 3 team members score by hand (rubric: docs/text_rubric.md).

Takes texts the LLM wrote AND that passed the number check (the ones users actually see) from
evaluation/results/text_texts.json, picks a fixed, mixed sample, shuffles it, and writes:

    evaluation/text/ratings/sheet.csv       the sheet to copy, one per rater (blank scores)
    evaluation/text/ratings/sheet_key.json  which run and case each item came from (not for raters)

Each rater copies sheet.csv to ratings/rater_<name>.csv, fills the four score columns with 1-5
(and an optional comment), WITHOUT looking at the others' sheets. Then run agreement.py.

    PYTHONPATH=.:backend python -m evaluation.text.make_sheet            # 30 texts, seed 16
    PYTHONPATH=.:backend python -m evaluation.text.make_sheet --n 30 --seed 16

The same texts file and seed always give the same sheet.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from pathlib import Path

from evaluation.text.collect_texts import KIND_LABEL, TEXTS_FILE

HERE = Path(__file__).resolve().parent
RATINGS = HERE / "ratings"
SHEET = RATINGS / "sheet.csv"
KEY = RATINGS / "sheet_key.json"
CRITERIA = ["accuracy", "clarity", "usefulness", "tone_length"]

# Share of the sheet per kind (explanations 60%, summaries 40%). Kinds with fewer passing texts
# give what they have; the rest of the sheet is filled from the other kinds.
SHARE = {
    "warn_user": 0.25,
    "propose_pod_stop": 0.10,
    "propose_key_disable": 0.10,
    "propose_budget_change": 0.08,
    "escalate_to_department": 0.07,
    "summary_professor": 0.25,
    "summary_department": 0.15,
}


def compact(facts: dict) -> str:
    """The facts as one line of JSON, so a rater can check every number."""
    return json.dumps(facts, separators=(", ", ": "), default=str)


def pick(texts: list[dict], n: int, rng: random.Random) -> list[dict]:
    pool: dict[str, list[dict]] = {}
    seen: set[str] = set()
    for t in texts:
        if t["passed"] and t["text"] and t["text"] not in seen:  # no exact duplicates on the sheet
            seen.add(t["text"])
            pool.setdefault(t["kind"], []).append(t)
    for rows in pool.values():
        rng.shuffle(rows)
    chosen: list[dict] = []
    for kind, share in SHARE.items():
        chosen += pool.get(kind, [])[: round(n * share)]
    rest = [t for kind in pool for t in pool[kind] if t not in chosen]
    rng.shuffle(rest)
    chosen += rest[: max(0, n - len(chosen))]
    chosen = chosen[:n]
    rng.shuffle(chosen)
    return chosen


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Task 16: make the blind rating sheet.")
    p.add_argument("--n", type=int, default=30)
    p.add_argument("--seed", type=int, default=16)
    args = p.parse_args(argv)

    if not TEXTS_FILE.exists():
        print(f"{TEXTS_FILE} is missing: run evaluation.text.collect_texts first.", file=sys.stderr)
        return 2
    texts = json.loads(TEXTS_FILE.read_text())
    chosen = pick(texts, args.n, random.Random(args.seed))
    if len(chosen) < args.n:
        print(f"only {len(chosen)} passing texts available (asked for {args.n})")

    RATINGS.mkdir(exist_ok=True)
    with SHEET.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["item", "type", "facts", "text", *CRITERIA, "comment"])
        for i, t in enumerate(chosen, 1):
            w.writerow([f"T{i:02d}", KIND_LABEL.get(t["kind"], t["kind"]), compact(t["facts"]), t["text"],
                        "", "", "", "", ""])
    KEY.write_text(json.dumps(
        {f"T{i:02d}": {"source": t["source"], "kind": t["kind"], "run": t["run"], "case": t["case"]}
         for i, t in enumerate(chosen, 1)}, indent=1) + "\n")

    counts: dict[str, int] = {}
    for t in chosen:
        counts[t["kind"]] = counts.get(t["kind"], 0) + 1
    print(f"wrote {SHEET.relative_to(HERE.parents[1])} with {len(chosen)} texts:")
    for kind, c in sorted(counts.items(), key=lambda kv: -kv[1]):
        print(f"  {c:>3}  {KIND_LABEL.get(kind, kind)}")
    print("Each rater: copy it to ratings/rater_<name>.csv and fill accuracy, clarity, usefulness,"
          " tone_length with 1-5 (docs/text_rubric.md).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
