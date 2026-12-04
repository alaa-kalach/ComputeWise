"""The LLM writes the text (Person 2, task 4). Code decides; the model only words it.

LLMWriter is a drop-in for the `write` argument of review_team / review_professor:

    write(kind, facts) -> text

For each decided action it gets the facts and NO tools, so it cannot change the action, the
target or a number. v2 (Dec 4): the model never writes a number either. It writes placeholders
such as {forecast.spent_usd}, and code fills in the values (app/workflow/placeholders.py). Its
raw text must pass check_raw (no digit or number word of its own, no unknown placeholder, no
change described in the wrong direction); the filled text must then pass the format checks:
  * a reason has the four lines, and its PROPOSED ACTION line is the one the template wrote
    (the model writes {proposed_action}, so it cannot change what is proposed);
  * a warning names the top spender.
If a check fails, the model is down, or it answers nothing, the template text from
templates.py is used instead, so a review never fails because of the model.

Every call is logged in `writer.log` (source "llm" or "template", why, the model's raw reply,
tokens, seconds), which is what the text evaluation (task 16) counts.
"""
from __future__ import annotations

import json
import re
import time
from typing import Any

from app.agent.gates import reason_missing
from app.workflow import placeholders, templates

NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
TOLERANCE = 0.005
ACTION_LINE = re.compile(r"^PROPOSED ACTION:.*$", re.MULTILINE | re.IGNORECASE)

SYSTEM = (
    "You write short messages for ComputeWise, a budget tool for a university lab. You get FACTS as JSON, "
    "a list of PLACEHOLDERS and one instruction. Use only the facts. " + placeholders.RULES + " Never make "
    "up names, causes or numbers. Do not change the decision, and do not promise anything. Plain words, no "
    "markdown, no greeting."
)
WARNING_INSTRUCTION = (
    "Write a warning to the team in 2 or 3 sentences. Say that its budget is projected to run out, when, "
    "and name the biggest spenders from top_drivers."
)
REASON_INSTRUCTION = (
    "Write the reason as exactly four lines that start with ISSUE:, EVIDENCE:, PROPOSED ACTION: and "
    "IF IGNORED:. The third line must be exactly: PROPOSED ACTION: {proposed_action}"
)
# What each proposal is ABOUT. Without this the model wrote idle-pod reasons about the team's
# budget and never mentioned the pod (task 16, Dec 4). format_problems checks it.
FOCUS = {
    "propose_pod_stop": "The ISSUE is the idle pod, not the budget: say whose pod it is, that its GPU has been "
                        "unused for {pod.idle_hours} hours, and what that idle time cost. The budget is only background.",
    "propose_key_disable": "The ISSUE is the unusual spend on one key: name the key ({key.label}), its latest day "
                           "against its usual day, and how much higher it is. If anomaly.kind is spike, say it jumped "
                           "suddenly; if it is climb, say it rose every day for {anomaly.rising_days} days, never "
                           "'sudden'. Mention the team's budget running out only when the forecast in FACTS says it will.",
    "propose_budget_change": "The ISSUE is that the team will run out of money; the proposal moves money from "
                             "another team that will not need it.",
    "escalate_to_department": "Write to the department admin about the professor named in professor_name: name him, "
                              "and for a spend jump name the key or pod (its label) and its team.",
}


# ------------------------------------------------------------------------------ the checks
def _numbers_in(value: Any, out: set[float]) -> None:
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, (int, float)):
        out.add(float(value))
        out.add(round(float(value), 2))
        # A drop is written in words without its sign ("fell by 1.2%" for change_pct -1.2).
        out.add(abs(float(value)))
        out.add(round(abs(float(value)), 2))
    elif isinstance(value, str):
        out.update(float(n.replace(",", "")) for n in NUMBER.findall(UUID.sub(" ", value)))
    elif isinstance(value, dict):
        for v in value.values():
            _numbers_in(v, out)
    elif isinstance(value, (list, tuple)):
        for v in value:
            _numbers_in(v, out)


def check_text(kind: str, facts: dict, text: str, expected_action: str | None = None) -> list[str]:
    """What is wrong with the text, as short messages. An empty list means it passes."""
    problems: list[str] = []
    if not (text or "").strip():
        return ["empty text"]
    allowed: set[float] = set()
    _numbers_in(facts, allowed)
    for n in NUMBER.findall(UUID.sub(" ", text)):
        value = float(n.replace(",", ""))
        if not any(abs(value - a) <= TOLERANCE for a in allowed):
            problems.append(f"number not in the facts: {n}")
    facts_text = json.dumps(facts, default=str)
    for u in UUID.findall(text):
        if u.lower() not in facts_text.lower():
            problems.append(f"id not in the facts: {u}")
    return problems + format_problems(kind, facts, text, expected_action)


def format_problems(kind: str, facts: dict, text: str, expected_action: str | None = None) -> list[str]:
    """The checks on the shape of the text: the warning names the top spender; a reason has its
    four lines and the exact PROPOSED ACTION line, and talks about what the proposal is about
    (the idle pod, the key, the professor and the key or pod that jumped)."""
    problems: list[str] = []
    low = text.lower()
    if kind == "warn_user":
        drivers = facts.get("top_drivers") or []
        if drivers and drivers[0]["label"].lower() not in low:
            problems.append(f"the top spender is not named: {drivers[0]['label']}")
    if kind == "propose_pod_stop":
        pod = facts.get("pod") or {}
        hours = placeholders.fmt("idle_hours", pod.get("idle_hours"))
        if hours and (hours not in text or not ("idle" in low or "unused" in low)):
            problems.append("the reason does not say how long the pod has been idle")
    if kind == "propose_key_disable":
        label = (facts.get("key") or {}).get("label")
        if label and label.lower() not in low:
            problems.append(f"the key is not named: {label}")
        if (facts.get("anomaly") or {}).get("kind") == "climb" and "sudden" in low:
            problems.append("a slow climb is called sudden")
    if kind == "escalate_to_department":
        name = facts.get("professor_name")
        if name and name.lower() not in low:
            problems.append(f"the professor is not named: {name}")
        for j in facts.get("jumps") or []:
            if j.get("label") and j["label"].lower() not in low:
                problems.append(f"the key or pod that jumped is not named: {j['label']}")
    if kind != "warn_user":
        missing = reason_missing(text)
        if missing:
            problems.append(f"missing lines: {', '.join(missing)}")
        elif expected_action is not None:
            m = ACTION_LINE.search(text)
            if not m or " ".join(m.group(0).split()) != " ".join(expected_action.split()):
                problems.append("the PROPOSED ACTION line was changed")
    return problems


# ------------------------------------------------------------------------------ the writer
class LLMWriter:
    def __init__(self, llm: Any = None, fallback=templates.write):
        self._llm = llm
        self.fallback = fallback
        self.log: list[dict] = []

    @property
    def llm(self):
        if self._llm is None:
            from app.agent.llm import LLM

            self._llm = LLM(use_cache=False)  # a live run never reuses an old reply
        return self._llm

    def __call__(self, kind: str, facts: dict) -> str:
        template = self.fallback(kind, facts)
        expected = None
        model_facts = placeholders.add_differences(facts)  # the model's copy; `facts` is untouched
        if kind == "warn_user":
            instruction = WARNING_INSTRUCTION
        else:
            m = ACTION_LINE.search(template)
            expected = m.group(0) if m else None
            action = expected.split(":", 1)[1].strip() if expected else ""
            model_facts = {**model_facts, "proposed_action": action}
            instruction = REASON_INSTRUCTION + (" " + FOCUS[kind] if kind in FOCUS else "")
        entry = {"kind": kind, "source": "template", "why": None, "raw": None, "tokens": 0, "seconds": 0.0,
                 "text": template}
        start = time.time()
        try:
            reply = self.llm.chat(
                [{"role": "system", "content": SYSTEM},
                 {"role": "user", "content": f"{instruction}\n\nFACTS:\n{json.dumps(model_facts, default=str, indent=1)}"
                                             f"\n\nPLACEHOLDERS:\n{placeholders.placeholder_list(model_facts)}"}])
            raw = (reply.get("content") or "").strip()
            entry["raw"] = raw
            entry["tokens"] = (reply.get("usage") or {}).get("total_tokens", 0)
            if not raw:
                problems, why = ["empty text"], "format_check"
            else:
                problems = placeholders.check_raw(model_facts, raw)
                why = "placeholder_check"
                if not problems:
                    text = placeholders.fill(model_facts, raw)
                    problems, why = format_problems(kind, facts, text, expected), "format_check"
            if problems:
                entry["why"], entry["problems"] = why, problems
            else:
                entry.update(source="llm", text=text)
        except Exception as exc:  # the model being down must never stop a review
            entry["why"] = f"llm_error: {type(exc).__name__}"
        entry["seconds"] = round(time.time() - start, 2)
        self.log.append(entry)
        return entry["text"]

    def stats(self) -> dict:
        """How often the model's text was used, and why the template was used otherwise."""
        total = len(self.log)
        used = sum(1 for e in self.log if e["source"] == "llm")
        why: dict[str, int] = {}
        for e in self.log:
            if e["why"]:
                why[e["why"]] = why.get(e["why"], 0) + 1
        return {"calls": total, "llm_used": used, "template_used": total - used,
                "llm_pass_rate": round(used / total, 3) if total else None, "fallback_reasons": why,
                "tokens": sum(e["tokens"] for e in self.log)}
