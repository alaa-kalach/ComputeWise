"""Placeholders: the model never writes a number, code does (task 4 and task 7, v2).

The model writes `{forecast.spent_usd}` where a number goes; fill() replaces it with the value
from the facts, formatted by code. So a number in the final text can only be a number from the
facts, written the way code writes it: no rounding, no sign mistakes, no arithmetic by the model.

check_raw() rejects the model's raw text when:
  * a placeholder names no field of the facts, or a field with no usable value;
  * the model wrote a digit itself (digits inside names and labels copied from the facts are fine);
  * it wrote a count or a multiple in words ("two teams", "doubled"), which no check could verify;
  * a change is described in the wrong direction ("rose by {x.change_pct}" when it is negative).

Formatting, by the field's name:
    *_usd          money, "$1,234.50"
    *change_pct    a change in percent, without its sign ("1.2%"); the words say up or down
    pct_*, share_* a ratio from 0 to 1, as a percent ("64%")
    anything else  the number as given ("4.2", "30"); text as given
"""
from __future__ import annotations

import re
from typing import Any

PLACEHOLDER = re.compile(r"\{\s*([A-Za-z_]\w*(?:\.[A-Za-z_]\w*|\[\d+\])*)\s*\}")
_TOKEN = re.compile(r"([A-Za-z_]\w*)|\[(\d+)\]")
DIGIT = re.compile(r"\d[\d,]*(?:\.\d+)?")
UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
# "one" is left out on purpose: "one key", "no one" are normal words, not counts.
NUMBER_WORDS = re.compile(
    r"\b(two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|twenty|hundred|thousand|"
    r"half|twice|double|doubled|triple|tripled|quadrupled)\b", re.IGNORECASE)
RISE = {"rose", "rise", "rising", "increased", "increase", "increasing", "up", "grew", "growth", "higher",
        "more", "jumped", "climbed", "gained"}
FALL = {"fell", "fall", "falling", "dropped", "drop", "decreased", "decrease", "decreasing", "down", "lower",
        "less", "declined", "decline", "shrank", "reduced"}
_MISSING = object()


def lookup(facts: Any, path: str) -> Any:
    """The value at `forecast.spent_usd` or `teams[0].name`, or _MISSING."""
    value = facts
    for name, index in _TOKEN.findall(path):
        if name:
            if not isinstance(value, dict) or name not in value:
                return _MISSING
            value = value[name]
        else:
            i = int(index)
            if not isinstance(value, list) or i >= len(value):
                return _MISSING
            value = value[i]
    return value


def _field(path: str) -> str:
    names = [n for n, _ in _TOKEN.findall(path) if n]
    return names[-1] if names else path


def fmt(path: str, value: Any) -> str | None:
    """The value as the reader sees it, or None if it cannot go in a text."""
    if isinstance(value, bool) or value is None or isinstance(value, (dict, list)):
        return None
    if isinstance(value, str):
        return value
    field = _field(path)
    v = float(value)
    if field.endswith("_usd"):
        return f"-${abs(v):,.2f}" if v < 0 else f"${v:,.2f}"
    if field.endswith("change_pct"):
        return f"{abs(v):.1f}%"
    if field.startswith(("pct_", "share_")):
        return f"{v * 100:.0f}%"
    return f"{v:g}"


def leaves(facts: Any, prefix: str = "") -> list[tuple[str, str]]:
    """Every placeholder the model may use, with what it will show: [(path, shown)]."""
    out: list[tuple[str, str]] = []
    if isinstance(facts, dict):
        for k, v in facts.items():
            out += leaves(v, f"{prefix}.{k}" if prefix else k)
    elif isinstance(facts, list):
        for i, v in enumerate(facts):
            out += leaves(v, f"{prefix}[{i}]")
    else:
        shown = fmt(prefix, facts)
        if shown is not None:
            out.append((prefix, shown))
    return out


def placeholder_list(facts: dict) -> str:
    """The lines given to the model: `{path} = what it shows`."""
    return "\n".join(f"{{{p}}} = {s}" for p, s in leaves(facts))


def _strings(value: Any, out: list[str]) -> None:
    if isinstance(value, str):
        out.append(value)
    elif isinstance(value, dict):
        for v in value.values():
            _strings(v, out)
    elif isinstance(value, list):
        for v in value:
            _strings(v, out)


def check_raw(facts: dict, raw: str) -> list[str]:
    """What is wrong with the model's raw text (before filling). Empty list = it passes."""
    problems: list[str] = []
    for m in PLACEHOLDER.finditer(raw):
        path = m.group(1)
        value = lookup(facts, path)
        if value is _MISSING:
            problems.append(f"unknown placeholder: {{{path}}}")
        elif fmt(path, value) is None:
            problems.append(f"placeholder with no value: {{{path}}}")
        elif _field(path).endswith("change_pct") and isinstance(value, (int, float)) and value != 0:
            # The nearest up/down word in the 5 words before the placeholder says the direction.
            window = PLACEHOLDER.sub(" ", raw[max(0, m.start() - 80):m.start()]).lower()
            said = next((w for w in reversed(re.findall(r"[a-z]+", window)[-5:]) if w in RISE | FALL), None)
            if value < 0 and said in RISE:
                problems.append(f"wrong direction: {{{path}}} is a drop")
            if value > 0 and said in FALL:
                problems.append(f"wrong direction: {{{path}}} is a rise")
    # Digits the model wrote itself: remove placeholders and names copied from the facts first.
    rest = PLACEHOLDER.sub(" ", raw)
    names: list[str] = []
    _strings(facts, names)
    for name in sorted({n for n in names if n and any(c.isdigit() for c in n)}, key=len, reverse=True):
        rest = rest.replace(name, " ")
    for u in UUID.findall(rest):
        problems.append(f"id in the text: {u}")
    for n in DIGIT.findall(UUID.sub(" ", rest)):
        problems.append(f"digit in the text: {n}")
    for w in NUMBER_WORDS.findall(rest):
        problems.append(f"number in words: {w}")
    return problems


def fill(facts: dict, raw: str) -> str:
    """The text with every placeholder replaced. Call check_raw() first."""
    def one(m: re.Match) -> str:
        path = m.group(1)
        shown = fmt(path, lookup(facts, path))
        return shown if shown is not None else m.group(0)
    text = PLACEHOLDER.sub(one, raw)
    # The model sometimes adds the $ or % the value already has.
    return text.replace("$$", "$").replace("%%", "%").replace("% percent", "%")


def add_differences(facts: Any) -> Any:
    """A copy of the facts with the differences a text naturally says, worked out by code:

        jump_usd                    latest_usd - baseline_usd (a spike: "rose BY $8.00")
        projected_over_budget_usd   projected_total_usd - balance_usd, when over
        projected_over_ceiling_usd  projected_demand_usd - grant_ceiling_usd, when over

    Without them the model, which may not write a number itself, put the nearest number after
    "rose by" ("rose by $9.00" for a rise from $1.00 to $9.00; task 16, Dec 4)."""
    if isinstance(facts, list):
        return [add_differences(v) for v in facts]
    if not isinstance(facts, dict):
        return facts
    out = {k: add_differences(v) for k, v in facts.items()}

    def num(key: str) -> float | None:
        v = out.get(key)
        return float(v) if isinstance(v, (int, float, str)) and not isinstance(v, bool) and _is_num(v) else None

    latest, baseline = num("latest_usd"), num("baseline_usd")
    if latest is not None and baseline is not None:
        out["jump_usd"] = round(latest - baseline, 2)
    projected, balance = num("projected_total_usd"), num("balance_usd")
    if projected is not None and balance is not None and projected > balance:
        out["projected_over_budget_usd"] = round(projected - balance, 2)
    demand, ceiling = num("projected_demand_usd"), num("grant_ceiling_usd")
    if demand is not None and ceiling is not None and demand > ceiling:
        out["projected_over_ceiling_usd"] = round(demand - ceiling, 2)
    return out


def _is_num(v: Any) -> bool:
    try:
        float(v)
        return True
    except (TypeError, ValueError):
        return False


RULES = (
    "Never write a digit or a number in words (no 'two', 'half', 'doubled'). Every amount, number, "
    "percent, date and count must be a placeholder from the PLACEHOLDERS list, written exactly as listed, "
    "for example {forecast.spent_usd}. Code replaces each placeholder with its value (shown after '=' in "
    "the list), already formatted: do not add $ or % yourself. Changes are shown without a sign: write "
    "'rose by' or 'fell by' according to the sign of the value in FACTS. Names may be written as "
    "placeholders or copied exactly."
)
