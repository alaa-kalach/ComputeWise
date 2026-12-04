"""The professor's weekly email (task 8): what his teams did last week, in plain text and HTML.

    email = professor_weekly(session, professor_id, week_start)   # None = nothing to report

It holds, for the week (Monday to Sunday):
  * the LLM's summary, the same stored one the page shows (task 7), when there is one;
  * his teams' spend against the week before, from the same weekly report as the page;
  * the warnings sent to his teams that week;
  * the proposals waiting for his decision (all of them, not only that week's), with their
    ISSUE line, and a link to the dashboard (APP_URL) where he decides.
Every number comes from code; only the summary is written by the model, and it passed the
number check. A week with no spend, no warning and nothing waiting gives no email.
"""
from __future__ import annotations

import html
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from sqlmodel import Session, select

from app.core.config import get_settings
from app.insight import models as m
from app.insight.summary_store import report_for, weekly_summary_for
from app.insight.wiring import escalation_service
from app.models import Group, Notification, Professor, User

KIND_TEXT = {
    "propose_pod_stop": "Stop a pod",
    "propose_key_disable": "Disable a key",
    "propose_budget_change": "Move budget between teams",
    "propose_pod_terminate": "Delete a long-stopped pod",
    "escalate_to_department": "Raised to the department",
}


@dataclass(frozen=True)
class WeeklyEmail:
    to: str
    user_id: uuid.UUID
    subject: str
    text: str
    html: str


def _day(d: date) -> str:
    return f"{d.strftime('%b')} {d.day}"


def week_label(week_start: date) -> str:
    return f"{_day(week_start)} to {_day(week_start + timedelta(days=6))}"


def _usd(value: float) -> str:
    return f"${value:,.2f}"


def _change(pct: float | None) -> str:
    if pct is None:
        return "no spend the week before"
    return f"{'+' if pct > 0 else ''}{pct:g}% vs the week before"


def _issue(reason: str) -> str:
    """The ISSUE line of a four-line reason, without its label."""
    for line in reason.splitlines():
        if line.strip().upper().startswith("ISSUE:"):
            return line.split(":", 1)[1].strip()
    return reason.strip().splitlines()[0] if reason.strip() else ""


def _week_bounds(week_start: date) -> tuple[datetime, datetime]:
    start = datetime.combine(week_start, time.min, tzinfo=timezone.utc)
    return start, start + timedelta(days=7)


def professor_weekly(session: Session, professor_id: uuid.UUID, week_start: date, *, llm: Any = None,
                     now: datetime | None = None) -> WeeklyEmail | None:
    """The email for one professor, or None when the week has nothing to report."""
    prof = session.get(Professor, professor_id)
    if prof is None:
        raise ValueError(f"unknown professor: {professor_id}")
    user = session.get(User, prof.user_id)
    teams = {g.id: g.name for g in session.exec(select(Group).where(Group.professor_id == professor_id)).all()}

    report, team_names = report_for(session, week_start, "professor", professor_id)
    row = report["rows"][0] if report["rows"] else None
    spent = [t for t in (row["teams"] if row else []) if t["this_week_usd"] or t["last_week_usd"]]

    start, end = _week_bounds(week_start)
    warnings = session.exec(
        select(Notification)
        .where(Notification.group_id.in_(list(teams)))  # type: ignore[attr-defined]
        .where(Notification.created_at >= start, Notification.created_at < end)
        .order_by(Notification.created_at)  # type: ignore[arg-type]
    ).all() if teams else []

    actor = m.Actor(user_id=str(user.id), role=m.ROLE_PROFESSOR, professor_id=str(professor_id))
    waiting = sorted(escalation_service(session).list_for(actor, status=m.PENDING), key=lambda e: e.created_at)

    if not spent and not warnings and not waiting:
        return None

    summary = weekly_summary_for(session, week_start, "professor", professor_id, llm=llm, now=now).text
    label = week_label(week_start)
    app_url = get_settings().app_url
    team_of = lambda tid: team_names.get(str(tid)) or teams.get(tid) or "a team"  # noqa: E731

    # ---------------------------------------------------------------- plain text
    lines = [f"Hello {user.name},", ""]
    if summary:
        lines += [summary, ""]
    total = report["totals"]
    lines.append(f"Spend last week ({label}): {_usd(total['this_week_usd'])}, {_change(total['change_pct'])}.")
    for t in spent:
        lines.append(f"  - {team_names.get(str(t['team_id']), 'Unassigned')}: {_usd(t['this_week_usd'])}, {_change(t['change_pct'])}")
    lines.append("")
    if warnings:
        lines.append(f"Warnings sent to your teams ({len(warnings)}):")
        lines += [f"  - {_day(w.created_at.date())}, {team_of(w.group_id)}: {w.message}" for w in warnings]
    else:
        lines.append("No warnings were sent to your teams.")
    lines.append("")
    if waiting:
        lines.append(f"Waiting for your decision ({len(waiting)}):")
        lines += [f"  - {KIND_TEXT.get(e.kind, e.kind)}"
                  + (f", {team_of(uuid.UUID(e.team_id))}" if e.team_id else "") + f": {_issue(e.reason)}"
                  for e in waiting]
    else:
        lines.append("Nothing is waiting for your decision.")
    lines.append("")
    if app_url:
        lines.append(f"Open your dashboard: {app_url}")
    lines.append("You get this email every Monday from ComputeWise.")
    text = "\n".join(lines)

    # ---------------------------------------------------------------- HTML
    e = html.escape
    parts = [f'<div style="font-family:Arial,sans-serif;font-size:14px;color:#1f1a1d;max-width:600px">',
             f"<p>Hello {e(user.name)},</p>"]
    if summary:
        parts.append(f'<p style="background:#f6e6ec;border-left:4px solid #e3bccb;padding:10px 14px">{e(summary)}'
                     '<br><span style="font-size:12px;color:#6a5f65">Written by AI from the numbers below. '
                     "Every number in it was checked against them.</span></p>")
    parts.append(f"<h3 style=\"margin-bottom:4px\">Spend last week ({e(label)})</h3>"
                 f"<p style=\"margin-top:0\"><b>{_usd(total['this_week_usd'])}</b>, {e(_change(total['change_pct']))}</p>")
    if spent:
        parts.append('<table style="border-collapse:collapse">' + "".join(
            f'<tr><td style="padding:2px 12px 2px 0">{e(team_names.get(str(t["team_id"]), "Unassigned"))}</td>'
            f'<td style="padding:2px 12px 2px 0;text-align:right">{_usd(t["this_week_usd"])}</td>'
            f'<td style="padding:2px 0;color:#6a5f65">{e(_change(t["change_pct"]))}</td></tr>' for t in spent) + "</table>")
    if warnings:
        parts.append(f"<h3 style=\"margin-bottom:4px\">Warnings sent to your teams ({len(warnings)})</h3><ul>" + "".join(
            f"<li>{e(_day(w.created_at.date()))}, {e(team_of(w.group_id))}: {e(w.message)}</li>" for w in warnings) + "</ul>")
    else:
        parts.append("<p>No warnings were sent to your teams.</p>")
    if waiting:
        parts.append(f"<h3 style=\"margin-bottom:4px\">Waiting for your decision ({len(waiting)})</h3><ul>" + "".join(
            f"<li><b>{e(KIND_TEXT.get(x.kind, x.kind))}</b>"
            + (f", {e(team_of(uuid.UUID(x.team_id)))}" if x.team_id else "") + f": {e(_issue(x.reason))}</li>"
            for x in waiting) + "</ul>")
    else:
        parts.append("<p>Nothing is waiting for your decision.</p>")
    if app_url:
        parts.append(f'<p><a href="{e(app_url)}" style="color:#840132;font-weight:bold">Open your dashboard</a></p>')
    parts.append('<p style="font-size:12px;color:#6a5f65">You get this email every Monday from ComputeWise.</p></div>')

    return WeeklyEmail(to=user.email, user_id=user.id, subject=f"ComputeWise: your teams' week, {label}",
                       text=text, html="".join(parts))
