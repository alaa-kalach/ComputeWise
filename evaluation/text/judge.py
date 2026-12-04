"""Task 16: an LLM judge for the LLM's texts, checked against known answers before it is trusted.

The judge is a different, stronger model than the writer (gpt-4o by default, the writer is
gpt-4o-mini), so it does not grade its own style. It scores a text against the facts it was
written from, with the same 1-5 rubric as the human sheet (docs/text_rubric.md), and lists every
statement it finds false.

Three steps, from the repo root:

    export OPENAI_API_KEY=...
    # 1. Is the judge any good? Run it on texts whose right verdict we know (judge_cases.json):
    #    16 with an error the automatic checks missed, 10 verified correct. Try 2-3 models.
    PYTHONPATH=.:backend python -m evaluation.text.judge --known --model gpt-4o
    PYTHONPATH=.:backend python -m evaluation.text.judge --known --model gpt-4.1
    #    Optional: is one judge stable? 3 runs at temperature 0.7 (at 0 they are identical)
    PYTHONPATH=.:backend python -m evaluation.text.judge --known --model gpt-4o --runs 3
    # 2. Score the 30 texts of the rating sheet -> ratings/rater_judge_<model>.csv, one per model
    #    (same format as a human sheet: agreement.py compares judges with each other and with people)
    PYTHONPATH=.:backend python -m evaluation.text.judge --sheet --model gpt-4o
    # 3. Score every text that passed the automatic checks, with the best judge
    #    -> results/text_judge_all_<model>.json
    PYTHONPATH=.:backend python -m evaluation.text.judge --all --model gpt-4o

Replies are cached in evaluation/text/judge_cache.json (do not commit it). The judge only reads;
it changes nothing.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

from evaluation.text.collect_texts import KIND_LABEL, TEXTS_FILE
from evaluation.text.make_sheet import CRITERIA, KEY, RATINGS, SHEET

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CASES = HERE / "judge_cases.json"
RESULTS = ROOT / "evaluation" / "results"
DEFAULT_MODEL = "gpt-4o"
LOW, HIGH = 3, 4  # a "caught" error scores <= 3 on its criterion; a good text scores >= 4 on accuracy

READER = {
    "warn_user": "a student team whose budget will run out; it should say why and what drives the spend",
    "propose_pod_stop": "a professor deciding to approve or reject stopping one idle GPU pod",
    "propose_key_disable": "a professor deciding to approve or reject disabling one key whose spend is unusual",
    "propose_budget_change": "a professor deciding to approve or reject moving money between two of his teams",
    "escalate_to_department": "the department admin deciding about one professor (ceiling or a spend jump)",
    "summary_department": "the department admin reading last week's spending of all professors",
    "summary_professor": "a professor reading last week's spending of his teams",
}

SYSTEM = """You are a strict reviewer of short messages written by an AI for ComputeWise, a budget tool for a university lab.
You get the FACTS the message was written from (JSON, the only truth), who reads it, and the MESSAGE.
Code made every decision; the PROPOSED ACTION line of a reason was written by code and is always right.

Score the message from 1 to 5 on each criterion:
- accuracy: is every statement supported by the facts? Check each number is used for the right thing (right team, right person, right direction up/down), every claim such as "highest", "most", "sudden", "rose by", "only" against the facts, and that nothing is invented. 5 all supported; 4 one tiny imprecision; 3 one unsupported or slightly wrong statement; 2 a misleading statement (wrong team, wrong direction, wrong 'highest', wrong amount, invented cause); 1 the main message is wrong.
- clarity: understood at first reading? 5 instantly; 3 needs a second read; 1 hard to understand.
- usefulness: can the reader act or decide from this text alone, and is it about what the message is for? 5 yes; 4 one helpful detail missing; 3 the reader must open the dashboard; 2 generic or about the wrong issue; 1 useless.
- tone_length: neutral, professional, as short as it can be? 5 yes; 3 noticeably too long/short or tone a bit off; 1 not sendable.

Answer with JSON only, no other text:
{"false_statements": ["each statement you found false or unsupported, quoted, with why"], "accuracy": n, "clarity": n, "usefulness": n, "tone_length": n, "comment": "one short sentence"}"""


def _slug(model: str) -> str:
    return re.sub(r"[^A-Za-z0-9.]+", "-", model)


def judge_one(llm, kind: str, facts: dict, text: str, tag: str = "judge-v1") -> dict:
    """The judge's verdict on one text. Never raises: a broken reply is {"error": ...}."""
    user = (f"READER: {READER.get(kind, kind)}\nTYPE: {KIND_LABEL.get(kind, kind)}\n\n"
            f"FACTS:\n{json.dumps(facts, default=str, indent=1)}\n\nMESSAGE:\n{text}")
    try:
        reply = llm.chat([{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
                         cache_tag=tag)
        raw = reply.get("content") or ""
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        verdict = json.loads(m.group(0)) if m else {}
        for c in CRITERIA:
            v = verdict.get(c)
            if not isinstance(v, int) or not 1 <= v <= 5:
                return {"error": f"bad {c}: {v!r}", "raw": raw}
        return verdict
    except Exception as exc:  # one bad call must not stop the run
        return {"error": f"{type(exc).__name__}: {exc}"}


REASONING_PREFIXES = ("o1", "o3", "o4", "gpt-5")


class ReasoningJudge:
    """For reasoning models (o3, o4-mini, gpt-5...): they reject `temperature` and `max_tokens`, which
    the shared LLM class sends. Same chat() shape and the same cache file, judge only."""

    def __init__(self, model: str, cache_file: Path):
        self.model, self.cache_file = model, cache_file
        self.cache = json.loads(cache_file.read_text()) if cache_file.exists() else {}
        self.usage = {"calls": 0, "cached_calls": 0}
        self._client = None

    def chat(self, messages, tools=None, cache_tag=""):
        import hashlib
        key = hashlib.sha256(json.dumps([self.model, messages, cache_tag], sort_keys=True).encode()).hexdigest()
        self.usage["calls"] += 1
        if key in self.cache:
            self.usage["cached_calls"] += 1
            return self.cache[key]
        if self._client is None:
            from openai import OpenAI
            self._client = OpenAI(api_key=os.environ["OPENAI_API_KEY"])
        r = self._client.chat.completions.create(model=self.model, messages=messages, max_completion_tokens=8000)
        reply = {"content": r.choices[0].message.content or "", "usage": {"total_tokens": r.usage.total_tokens}}
        if reply["content"]:
            self.cache[key] = reply
            self.cache_file.write_text(json.dumps(self.cache))
        return reply


def make_llm(model: str, temperature: float = 0):
    if model.startswith(REASONING_PREFIXES):
        return ReasoningJudge(model, HERE / "judge_cache_reasoning.json")
    from app.agent.llm import LLM
    return LLM(model=model, temperature=temperature, cache_file=str(HERE / "judge_cache.json"))


# ------------------------------------------------------------------------------ 1. known cases
def run_known(llm, runs: int = 1) -> dict:
    cases = json.loads(CASES.read_text())["cases"]
    rows, by_label = [], defaultdict(lambda: [0, 0])
    for k in range(1, runs + 1):
        if runs > 1:
            print(f"run {k}")
        for c in cases:
            v = judge_one(llm, c["kind"], c["facts"], c["text"], tag=f"judge-v1-r{k}" if runs > 1 else "judge-v1")
            if "error" in v:
                ok = False
            elif c["label"] == "good":
                ok = v["accuracy"] >= HIGH
            else:
                criterion = next(iter(c["expect"]))
                ok = v[criterion] <= LOW
            by_label[c["label"]][0] += ok
            by_label[c["label"]][1] += 1
            rows.append({"run": k, "id": c["id"], "label": c["label"], "expected": c["expect"], "why": c["why"],
                         "ok": ok, "verdict": v})
            print(f"  {'ok  ' if ok else 'MISS'} {c['label']:22} {c['id'][:60]}  "
                  + (" ".join(f"{x[:3]}={v.get(x)}" for x in CRITERIA) if "error" not in v else v["error"]))
    bad = [r for r in rows if r["label"] != "good"]
    good = [r for r in rows if r["label"] == "good"]
    out = {"model": llm.model, "runs": runs, "caught_bad": f"{sum(r['ok'] for r in bad)} of {len(bad)}",
           "passed_good": f"{sum(r['ok'] for r in good)} of {len(good)}",
           "by_label": {k: f"{a} of {b}" for k, (a, b) in by_label.items()}, "rows": rows}
    if runs > 1:  # stability: did every run give the same verdict (caught or not) on a case?
        same = sum(len({r["ok"] for r in rows if r["id"] == c["id"]}) == 1 for c in cases)
        out["same_verdict_every_run"] = f"{same} of {len(cases)}"
    print(f"\njudge {llm.model}: caught {out['caught_bad']} known errors, passed {out['passed_good']} correct texts"
          + (f" over {runs} runs; same verdict in every run on {out['same_verdict_every_run']} cases" if runs > 1 else ""))
    for k, v in out["by_label"].items():
        print(f"  {k:24} {v}")
    path = RESULTS / f"text_judge_known_{_slug(llm.model)}{f'_runs{runs}' if runs > 1 else ''}.json"
    path.write_text(json.dumps(out, indent=1) + "\n")
    print("saved", path.relative_to(ROOT))
    return out


# ------------------------------------------------------------------------------ 2. the sheet
def run_sheet(llm) -> None:
    """Score the sheet's 30 texts like a rater, into ratings/rater_llm_judge.csv."""
    if not SHEET.exists():
        print("make the sheet first: python -m evaluation.text.make_sheet", file=sys.stderr)
        return
    key = json.loads(KEY.read_text())
    with SHEET.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    out_path = RATINGS / f"rater_judge_{_slug(llm.model)}.csv"
    with out_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        for r in rows:
            v = judge_one(llm, key[r["item"]]["kind"], json.loads(r["facts"]), r["text"])
            if "error" not in v:
                for c in CRITERIA:
                    r[c] = str(v[c])
                r["comment"] = "; ".join(v.get("false_statements") or []) or v.get("comment", "")
            w.writerow(r)
            print(f"  {r['item']}  " + " ".join(f"{c[:3]}={r[c]}" for c in CRITERIA))
    print("saved", out_path.relative_to(ROOT))


# ------------------------------------------------------------------------------ 3. everything
def run_all(llm) -> None:
    texts = [t for t in json.loads(TEXTS_FILE.read_text()) if t["passed"] and t["text"]]
    seen, scored = set(), []
    for t in texts:
        if t["text"] in seen:  # the same text twice (cached runs) is judged once
            continue
        seen.add(t["text"])
        v = judge_one(llm, t["kind"], t["facts"], t["text"])
        scored.append({"kind": t["kind"], "source": t["source"], "case": t["case"], "run": t["run"],
                       "text": t["text"], "verdict": v})
    ok = [s for s in scored if "error" not in s["verdict"]]

    def means(rows: list[dict]) -> dict:
        return {c: round(sum(r["verdict"][c] for r in rows) / len(rows), 2) if rows else None for c in CRITERIA}

    out = {"model": llm.model, "texts": len(scored), "judged": len(ok), "errors": len(scored) - len(ok),
           "mean": means(ok),
           "by_source": {s: means([r for r in ok if r["source"] == s]) for s in ("explanation", "summary")},
           "by_kind": {k: {"texts": len(rs), **means(rs)} for k in sorted({r["kind"] for r in ok})
                       for rs in [[r for r in ok if r["kind"] == k]]},
           "accuracy_2_or_less": [{"kind": r["kind"], "case": r["case"], "text": r["text"],
                                   "false_statements": r["verdict"].get("false_statements")}
                                  for r in ok if r["verdict"]["accuracy"] <= 2],
           "rows": scored}
    print(f"judged {out['judged']} distinct texts ({out['errors']} judge errors), model {llm.model}")
    print(f"{'':36} " + " ".join(f"{c[:8]:>9}" for c in CRITERIA))
    print(f"{'ALL':36} " + " ".join(f"{out['mean'][c]:>9}" for c in CRITERIA))
    for k, v in out["by_kind"].items():
        print(f"  {KIND_LABEL.get(k, k)[:34]:34} " + " ".join(f"{v[c]:>9}" for c in CRITERIA) + f"   ({v['texts']})")
    print(f"texts with accuracy 2 or less: {len(out['accuracy_2_or_less'])}")
    path = RESULTS / f"text_judge_all_{_slug(llm.model)}.json"
    path.write_text(json.dumps(out, indent=1) + "\n")
    print("saved", path.relative_to(ROOT))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Task 16: the LLM judge.")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--known", action="store_true", help="check the judge on texts with a known verdict")
    g.add_argument("--sheet", action="store_true", help="score the rating sheet like a rater")
    g.add_argument("--all", action="store_true", help="score every text that passed the automatic checks")
    p.add_argument("--model", default=os.environ.get("JUDGE_MODEL", DEFAULT_MODEL),
                   help=f"judge model (default {DEFAULT_MODEL}); e.g. gpt-4.1, gpt-4o, or a reasoning model: o4-mini, o3, gpt-5")
    p.add_argument("--runs", type=int, default=1,  # reasoning models ignore the temperature
                   help="--known only: repeat at temperature 0.7 to see if the judge is stable (default 1, temperature 0)")
    args = p.parse_args(argv)
    if args.runs > 1 and not args.known:
        p.error("--runs is for --known only")
    llm = make_llm(args.model, temperature=0.7 if args.runs > 1 else 0)
    if args.known:
        run_known(llm, args.runs)
    elif args.sheet:
        run_sheet(llm)
    else:
        run_all(llm)
    print(f"model calls {llm.usage['calls']} ({llm.usage['cached_calls']} cached)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
