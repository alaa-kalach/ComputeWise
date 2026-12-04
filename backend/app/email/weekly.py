"""The weekly emails, in plain text and HTML: the professor's (task 8) and the department's (task 9).

    email = professor_weekly(session, professor_id, week_start)     # None = nothing to report
    emails = department_weekly(session, department_id, week_start)  # one per admin; [] = nothing

The department's email holds the department's summary, the total and each professor's spend
against the week before, how many warnings each professor's teams got and how many proposals
wait for him, and the proposals waiting for the department itself.

The professor's email holds, for the week (Monday to Sunday):
  * the LLM's summary, the same stored one the page shows (task 7), when there is one;
  * his teams' spend against the week before, from the same weekly report as the page;
  * the warnings sent to his teams that week;
  * the proposals waiting for his decision (all of them, not only that week's), with their
    ISSUE line, and a link to the dashboard (APP_URL) where he decides;
  * up to 3 questions for the chat analyst about the week (app/insight/questions.py), each a link
    that opens the dashboard and asks it, so the agent finds out why.
Every number comes from code; only the summary is written by the model, and it passed the
number check. A week with no spend, no warning and nothing waiting gives no email, for the
professor and for the department alike.
"""
from __future__ import annotations

import html
import uuid
from urllib.parse import quote
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from sqlalchemy import func
from sqlmodel import Session, select

from app.core.config import get_settings
from app.email.unsubscribe import unsubscribe_link
from app.insight import models as m
from app.insight.questions import suggested_questions
from app.insight.summary_store import report_for, weekly_summary_for
from app.insight.wiring import escalation_service
from app.models import Department, DepartmentAdmin, Group, Notification, Professor, User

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


def _ask_links(questions: list[str], app_url: str) -> tuple[list[str], str]:
    """The week's questions for the analyst as links: each opens the dashboard and asks it
    (the app keeps the question while the reader signs in). Text lines and HTML; none without APP_URL."""
    if not app_url or not questions:
        return [], ""
    links = [(q, f"{app_url}/?ask={quote(q)}") for q in questions]
    text = ["Ask the analyst why:"] + [f"  - {q}\n    {url}" for q, url in links] + [""]
    html_ = ("<h3 style=\"margin-bottom:4px\">Ask the analyst why</h3><ul>"
             + "".join(f'<li><a href="{html.escape(url)}" style="color:#840132">{html.escape(q)}</a></li>'
                       for q, url in links) + "</ul>")
    return text, html_


def _footer(user_id: uuid.UUID, kind: str) -> tuple[str, str]:
    """The last lines of an email, text and HTML: how often it comes, and how to stop it."""
    link = unsubscribe_link(user_id, kind)
    text = "You get this email every Monday from ComputeWise."
    html_ = '<p style="font-size:12px;color:#6a5f65">You get this email every Monday from ComputeWise.'
    if link:
        text += f"\nDon't want it anymore? Unsubscribe: {link}"
        html_ += (f' Don\'t want it anymore? <a href="{html.escape(link)}" style="color:#6a5f65">Unsubscribe</a>. '
                  "You can turn it back on from your dashboard.")
    return text, html_ + "</p></div>"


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
    ask_text, ask_html = _ask_links(suggested_questions(report, "professor", team_names), app_url)
    lines += ask_text
    if app_url:
        lines.append(f"Open your dashboard: {app_url}")
    foot_text, foot_html = _footer(user.id, "weekly_professor")
    lines.append(foot_text)
    text = "\n".join(lines)

    # ---------------------------------------------------------------- HTML
    e = html.escape
    parts = [f'<div style="font-family:Arial,sans-serif;font-size:14px;color:#1f1a1d;max-width:600px">',
             f"<p>Hello {e(user.name)},</p>"]
    if summary:
        parts.append(f'<p style="background:#f6e6ec;border-left:4px solid #e3bccb;padding:10px 14px">{e(summary)}'
                     '<br><span style="font-size:12px;color:#6a5f65">Written by AI. Its numbers come from the '
                     "figures below, filled in by code, never by the AI.</span></p>")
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
    parts.append(ask_html)
    if app_url:
        parts.append(f'<p><a href="{e(app_url)}" style="color:#840132;font-weight:bold">Open your dashboard</a></p>')
    parts.append(foot_html)

    return WeeklyEmail(to=user.email, user_id=user.id, subject=f"ComputeWise: your teams' week, {label}",
                       text=text, html="".join(parts))


# ---------------------------------------------------------------------------- the department
def _waiting_line(e, prof_names: dict[str, str], team_of) -> str:
    """One waiting proposal: what, about whom, and its ISSUE line."""
    about = ""
    if e.kind == "escalate_to_department":
        about = prof_names.get(str(e.target), "")
    elif e.team_id:
        about = team_of(uuid.UUID(e.team_id))
    return f"{KIND_TEXT.get(e.kind, e.kind)}" + (f", {about}" if about else "") + f": {_issue(e.reason)}"


def department_weekly(session: Session, department_id: uuid.UUID, week_start: date, *, llm: Any = None,
                      now: datetime | None = None) -> list[WeeklyEmail]:
    """One email per admin of the department, or [] when the week has nothing to report."""
    dept = session.get(Department, department_id)
    if dept is None:
        raise ValueError(f"unknown department: {department_id}")
    admins = session.exec(
        select(User).join(DepartmentAdmin, DepartmentAdmin.user_id == User.id)
        .where(DepartmentAdmin.department_id == department_id).order_by(User.name)
    ).all()
    if not admins:
        return []

    report, team_names = report_for(session, week_start, "department", department_id)
    rows = [r for r in report["rows"] if r["this_week_usd"] or r["last_week_usd"]]
    profs = session.exec(select(Professor).where(Professor.department_id == department_id)).all()
    prof_names = {str(r["professor_id"]): r["professor_name"] for r in report["rows"]}
    teams_of = {str(p.id): [g.id for g in session.exec(select(Group).where(Group.professor_id == p.id)).all()]
                for p in profs}

    start, end = _week_bounds(week_start)
    warned: dict[str, int] = {}
    waiting_on: dict[str, int] = {}
    service = escalation_service(session)
    for p in profs:
        pid = str(p.id)
        if teams_of[pid]:
            warned[pid] = session.exec(
                select(func.count()).select_from(Notification)
                .where(Notification.group_id.in_(teams_of[pid]))  # type: ignore[attr-defined]
                .where(Notification.created_at >= start, Notification.created_at < end)
            ).one()
        actor = m.Actor(user_id="system", role=m.ROLE_PROFESSOR, professor_id=pid)
        waiting_on[pid] = len(service.list_for(actor, status=m.PENDING))

    dept_actor = m.Actor(user_id="system", role=m.ROLE_DEPARTMENT_ADMIN, department_id=str(department_id))
    waiting = sorted(service.list_for(dept_actor, status=m.PENDING), key=lambda e: e.created_at)

    if not rows and not waiting and not any(warned.values()) and not any(waiting_on.values()):
        return []

    summary = weekly_summary_for(session, week_start, "department", department_id, llm=llm, now=now).text
    label = week_label(week_start)
    app_url = get_settings().app_url
    team_of = lambda tid: team_names.get(str(tid)) or "a team"  # noqa: E731
    total = report["totals"]
    shown = [r for r in report["rows"]
             if r["this_week_usd"] or r["last_week_usd"]
             or warned.get(str(r["professor_id"])) or waiting_on.get(str(r["professor_id"]))]

    def prof_notes(pid: str) -> str:
        notes = []
        if warned.get(pid):
            notes.append(f"{warned[pid]} warning{'s' if warned[pid] != 1 else ''} to his teams")
        if waiting_on.get(pid):
            notes.append(f"{waiting_on[pid]} proposal{'s' if waiting_on[pid] != 1 else ''} waiting for him")
        return "; ".join(notes)

    # ---------------------------------------------------------------- plain text (after the greeting)
    body = []
    if summary:
        body += [summary, ""]
    body.append(f"{dept.name} spend last week ({label}): {_usd(total['this_week_usd'])}, {_change(total['change_pct'])}.")
    for r in shown:
        pid = str(r["professor_id"])
        notes = prof_notes(pid)
        body.append(f"  - {r['professor_name']}: {_usd(r['this_week_usd'])}, {_change(r['change_pct'])}"
                    f" (billed {_usd(r['billable_usd'])}, own account {_usd(r['observed_usd'])})"
                    + (f"; {notes}" if notes else ""))
    body.append("")
    if waiting:
        body.append(f"Waiting for the department's decision ({len(waiting)}):")
        body += [f"  - {_waiting_line(e, prof_names, team_of)}" for e in waiting]
    else:
        body.append("Nothing is waiting for the department's decision.")
    body.append("")
    ask_text, ask_html = _ask_links(suggested_questions(report, "department", team_names), app_url)
    body += ask_text
    if app_url:
        body.append(f"Open the department dashboard: {app_url}")

    # ---------------------------------------------------------------- HTML (after the greeting)
    e = html.escape
    parts = []
    if summary:
        parts.append(f'<p style="background:#f6e6ec;border-left:4px solid #e3bccb;padding:10px 14px">{e(summary)}'
                     '<br><span style="font-size:12px;color:#6a5f65">Written by AI. Its numbers come from the '
                     "figures below, filled in by code, never by the AI.</span></p>")
    parts.append(f"<h3 style=\"margin-bottom:4px\">{e(dept.name)} spend last week ({e(label)})</h3>"
                 f"<p style=\"margin-top:0\"><b>{_usd(total['this_week_usd'])}</b>, {e(_change(total['change_pct']))}</p>")
    if shown:
        cell = 'style="padding:3px 12px 3px 0;vertical-align:top"'
        parts.append('<table style="border-collapse:collapse"><tr style="color:#6a5f65;font-size:12px;text-align:left">'
                     f"<th {cell}>Professor</th><th {cell}>Spend</th><th {cell}>Change</th>"
                     f"<th {cell}>Billed</th><th {cell}>Own account</th><th {cell}></th></tr>" + "".join(
            f"<tr><td {cell}>{e(r['professor_name'])}</td><td {cell}>{_usd(r['this_week_usd'])}</td>"
            f"<td {cell}>{e(_change(r['change_pct']))}</td><td {cell}>{_usd(r['billable_usd'])}</td>"
            f"<td {cell}>{_usd(r['observed_usd'])}</td><td {cell}>{e(prof_notes(str(r['professor_id'])))}</td></tr>"
            for r in shown) + "</table>")
    if waiting:
        parts.append(f"<h3 style=\"margin-bottom:4px\">Waiting for the department's decision ({len(waiting)})</h3><ul>"
                     + "".join(f"<li>{e(_waiting_line(x, prof_names, team_of))}</li>" for x in waiting) + "</ul>")
    else:
        parts.append("<p>Nothing is waiting for the department's decision.</p>")
    parts.append(ask_html)
    if app_url:
        parts.append(f'<p><a href="{e(app_url)}" style="color:#840132;font-weight:bold">Open the department dashboard</a></p>')
    subject = f"ComputeWise: {dept.name}'s week, {label}"
    emails = []
    for a in admins:
        foot_text, foot_html = _footer(a.id, "weekly_department")
        emails.append(WeeklyEmail(
            to=a.email, user_id=a.id, subject=subject,
            text="\n".join([f"Hello {a.name},", "", *body, foot_text]),
            html=('<div style="font-family:Arial,sans-serif;font-size:14px;color:#1f1a1d;max-width:640px">'
                  f"<p>Hello {e(a.name)},</p>" + "".join(parts) + foot_html),
        ))
    return emails
