"""Task 16, part 3: the hand scores, their averages, and how much the raters agree.

Reads every evaluation/text/ratings/rater_*.csv (at least 2; the plan has all 3 team members)
and writes evaluation/results/text_ratings.json:

  mean score per criterion (1-5), overall and for explanations vs summaries
  agreement per criterion:
    krippendorff_alpha  ordinal Krippendorff's alpha. 1 = perfect, 0 = no better than chance.
                        Usual reading: >= 0.8 reliable, 0.667-0.8 tentative, below that weak.
    exact               share of rater pairs giving the same score to an item
    within_1            share of rater pairs at most 1 point apart

    PYTHONPATH=.:backend python -m evaluation.text.agreement

The raters are the authors of the system; the report must say so (task 16).
"""
from __future__ import annotations

import csv
import json
import sys
from itertools import combinations
from pathlib import Path

from evaluation.text.make_sheet import CRITERIA, KEY, RATINGS

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "evaluation" / "results" / "text_ratings.json"
SCALE = (1, 2, 3, 4, 5)


# ------------------------------------------------------------------------------ Krippendorff
def krippendorff_alpha_ordinal(units: list[list[int]], values=SCALE) -> float | None:
    """Ordinal Krippendorff's alpha. `units`: per item, the scores it got (missing ones left out).

    Coincidence matrix o[c][k]: every ordered pair of scores within an item, weighted 1/(m-1).
    Ordinal distance between c and k: (sum of n_g for g from c to k - (n_c + n_k) / 2) ** 2.
    alpha = 1 - (n - 1) * sum(o * d) / sum(n_c * n_k * d).
    None when it is not defined (fewer than 2 paired scores, or every score the same).
    """
    idx = {v: i for i, v in enumerate(values)}
    size = len(values)
    o = [[0.0] * size for _ in range(size)]
    for scores in units:
        m = len(scores)
        if m < 2:
            continue
        for a in range(m):
            for b in range(m):
                if a != b:
                    o[idx[scores[a]]][idx[scores[b]]] += 1 / (m - 1)
    n_c = [sum(row) for row in o]
    n = sum(n_c)
    if n < 2:
        return None

    def dist(c: int, k: int) -> float:
        lo, hi = min(c, k), max(c, k)
        return (sum(n_c[lo:hi + 1]) - (n_c[c] + n_c[k]) / 2) ** 2

    observed = sum(o[c][k] * dist(c, k) for c in range(size) for k in range(size))
    expected = sum(n_c[c] * n_c[k] * dist(c, k) for c in range(size) for k in range(size))
    if expected == 0:
        return None  # every score identical: agreement is perfect but alpha is undefined
    return round(1 - (n - 1) * observed / expected, 3)


def pair_agreement(units: list[list[int]]) -> tuple[float | None, float | None]:
    pairs = [(a, b) for scores in units for a, b in combinations(scores, 2)]
    if not pairs:
        return None, None
    exact = sum(a == b for a, b in pairs) / len(pairs)
    within = sum(abs(a - b) <= 1 for a, b in pairs) / len(pairs)
    return round(exact, 3), round(within, 3)


# ------------------------------------------------------------------------------ reading sheets
def read_rater(path: Path) -> dict[str, dict[str, int]]:
    """{item: {criterion: score}}. Blank cells are skipped; anything else must be 1-5."""
    out: dict[str, dict[str, int]] = {}
    with path.open(newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            item = (row.get("item") or "").strip()
            if not item:
                continue
            scores = {}
            for c in CRITERIA:
                cell = (row.get(c) or "").strip()
                if not cell:
                    continue
                if cell not in {"1", "2", "3", "4", "5"}:
                    raise ValueError(f"{path.name} {item} {c}: '{cell}' is not a score from 1 to 5")
                scores[c] = int(cell)
            out[item] = scores
    return out


def mean(xs: list[int]) -> float | None:
    return round(sum(xs) / len(xs), 2) if xs else None


def main() -> int:
    files = sorted(RATINGS.glob("rater_*.csv"))
    if len(files) < 2:
        print(f"need at least 2 filled sheets in {RATINGS} (rater_<name>.csv), found {len(files)}", file=sys.stderr)
        return 2
    raters = {f.stem.removeprefix("rater_"): read_rater(f) for f in files}
    key = json.loads(KEY.read_text()) if KEY.exists() else {}
    items = sorted(set().union(*(r.keys() for r in raters.values())))

    def source(item: str) -> str:
        return key.get(item, {}).get("source", "unknown")

    result: dict = {"raters": list(raters), "items": len(items),
                    "note": "Raters named judge_* are LLM judges (checked on known cases first); any other rater is a team member, i.e. an author of the system.",
                    "criteria": {}}
    for c in CRITERIA:
        units = [[r[i][c] for r in raters.values() if i in r and c in r[i]] for i in items]
        scored = [s for u in units for s in u]
        alpha = krippendorff_alpha_ordinal(units)
        exact, within = pair_agreement(units)
        by_source = {}
        for src in ("explanation", "summary"):
            xs = [s for i, u in zip(items, units) if source(i) == src for s in u]
            by_source[src] = mean(xs)
        result["criteria"][c] = {"mean": mean(scored), "mean_by_source": by_source,
                                 "krippendorff_alpha": alpha, "exact": exact, "within_1": within,
                                 "scores": len(scored)}
        per_rater = {name: mean([r[i][c] for i in r if c in r[i]]) for name, r in raters.items()}
        result["criteria"][c]["mean_by_rater"] = per_rater

    # Items the raters disagree on most (max - min >= 2 on any criterion): worth discussing.
    spread = []
    for i in items:
        worst = max((max(v) - min(v) for c in CRITERIA
                     if len(v := [r[i][c] for r in raters.values() if i in r and c in r[i]]) >= 2), default=0)
        if worst >= 2:
            spread.append(i)
    result["items_with_2_point_disagreement"] = spread

    print(f"{len(raters)} raters ({', '.join(raters)}), {len(items)} items")
    print(f"{'criterion':12} {'mean':>5} {'expl.':>6} {'summ.':>6} {'alpha':>6} {'exact':>6} {'within1':>8}")
    for c, v in result["criteria"].items():
        fmt = lambda x: "-" if x is None else f"{x:.2f}"  # noqa: E731
        print(f"{c:12} {fmt(v['mean']):>5} {fmt(v['mean_by_source']['explanation']):>6} "
              f"{fmt(v['mean_by_source']['summary']):>6} {fmt(v['krippendorff_alpha']):>6} "
              f"{fmt(v['exact']):>6} {fmt(v['within_1']):>8}")
    if spread:
        print("items 2+ points apart on some criterion:", ", ".join(spread))
    print(result["note"])
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(result, indent=1) + "\n")
    print("saved", OUT.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
