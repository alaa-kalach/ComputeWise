"""How far past its budget can a team go between two syncs? (operating constraint, criterion 8)

ComputeWise reads spend on a schedule (every 5 minutes), so a team can keep spending between two
syncs. This runs the REAL sync and watchdog (app/jobs/sync.py, app/jobs/watchdog.py) against the
mock providers on a throwaway database, with a simulated clock, and measures the overspend:
what the providers actually charged minus the team's budget, at the end.

It varies the limiting condition (the sync interval: 1, 5, 15, 30 minutes) and the rule that
protects against it:

    pods  stop_at_100      the original rule: stop pods only once the budget is used up
          margin_5min      the shipped rule (D4, Dec 3): stop once less than 5 minutes of pods is left
          margin_interval  the margin matched to the interval (less than one interval left)
    keys  no_split         every key may use the team's whole remainder (the design's first formula)
          split_past_80    the shipped rule (D22): past 80%, the remainder is split between live keys

Each case is run at 12 phases (where the budget line falls between two sync ticks); the table
gives the mean and the worst. Storage of stopped pods is set to $0 so only the overrun is counted.

    cd backend
    TEST_DATABASE_URL=postgresql://... PYTHONPATH=.. python -m evaluation.overspend.run_overspend

TEST_DATABASE_URL must be a throwaway database: its schema is dropped and rebuilt (like the tests).
Writes evaluation/results/overspend.json and prints a markdown table. No model, no real provider, no cost.
"""
from __future__ import annotations

import json
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
if not TEST_DATABASE_URL:
    sys.exit("Set TEST_DATABASE_URL to a THROWAWAY Postgres database (its schema is rebuilt).")
if os.environ.get("DATABASE_URL") and os.environ["DATABASE_URL"].strip() == TEST_DATABASE_URL.strip():
    sys.exit("TEST_DATABASE_URL must not be the shared DATABASE_URL.")
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ.setdefault("SUPABASE_URL", "https://test-project.supabase.co")
os.environ.setdefault("SUPABASE_JWT_SECRET", "experiment-only-secret-at-least-32-characters!!")
os.environ.setdefault("FERNET_KEY", "Zm9yLXRlc3RzLW9ubHktMzItYnl0ZXMta2V5LTEyMzQ=")

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlmodel import Session, select  # noqa: E402

import app.adapters as adapters  # noqa: E402
import app.jobs.watchdog as watchdog  # noqa: E402
from app.adapters import ResourceState  # noqa: E402
from app.adapters.mock import WORLD, MockResource  # noqa: E402
from app.budget.ledger import key_share as shipped_key_share  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.jobs.sync import run_sync  # noqa: E402
from app.models import (  # noqa: E402
    Group, IssuedResource, LedgerEntry, LedgerType, Provider, ResourceStatus, ScopeType,
)
from scripts.seed import insert_seed, seed_id  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "results" / "overspend.json"
START = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)  # inside the seed's month
PERIOD = "2026-11"
BUDGET = D("2.00")          # the team's money this month, as in the real $2 test
INTERVALS = [1, 5, 15, 30]  # sync interval, minutes
PHASES = 12                 # where the budget line falls between two ticks
STEP_MIN = D("0.25")        # simulation step: 15 seconds

# Pods: one A100 ($1.64/h, seed price) and two RTX A4000 ($0.17/h): $1.98/h together.
PODS = [D("1.64"), D("0.17"), D("0.17")]
# Keys: three students, each spending $0.02 a minute ($1.20/h each) at the same time.
KEYS = [D("0.02"), D("0.02"), D("0.02")]

adapters.adapter_mode = lambda: "mock"  # never call a real provider
get_settings.cache_clear()


def build_db():
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    eng = create_engine(get_settings().database_url)
    with Session(eng) as s:
        insert_seed(s, now=datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc))
        s.commit()
    return eng


def one_run(eng, kind: str, interval_min: int, rule: str, phase: int) -> dict:
    """One team, one budget, run until nothing can spend any more. Rolled back afterwards."""
    conn = eng.connect()
    outer = conn.begin()
    s = Session(bind=conn, join_transaction_mode="create_savepoint")
    WORLD.reset()
    WORLD.lagging_billing = kind == "pods"  # like RunPod: the sync estimates from the hourly price
    try:
        # Only this team's resources take part: the seed's own keys and pods are set aside.
        for r in s.exec(select(IssuedResource)).all():
            r.status = ResourceStatus.terminated
            s.add(r)
        gid = uuid.uuid4()
        s.add(Group(id=gid, professor_id=seed_id("prof_a"), name=f"Overspend {kind}"))
        s.flush()
        s.add(LedgerEntry(scope_type=ScopeType.group, scope_id=gid, group_id=gid, period=PERIOD,
                          type=LedgerType.allocation, amount=BUDGET, created_at=START))
        s.flush()  # the group must exist before its keys and pods
        users = [seed_id("u_omar"), seed_id("u_sara"), seed_id("u_lina")]
        # The phase shifts the first sync tick relative to the start of spending.
        offset = D(interval_min) * D(phase) / D(PHASES)
        t0 = START - timedelta(minutes=float(offset))
        refs = []
        rates = PODS if kind == "pods" else KEYS
        for i, rate in enumerate(rates):
            ref = f"overspend-{kind}-{i}"
            if kind == "pods":
                s.add(IssuedResource(user_id=users[i], group_id=gid, provider=Provider.runpod,
                                     credential_id=seed_id("cred_dept_rp"), external_ref=ref,
                                     status=ResourceStatus.running, created_at=t0,
                                     details={"cost_per_hr": float(rate), "storage_cost_per_hr": 0}))
                WORLD.resources[ref] = MockResource(provider=Provider.runpod, name=ref, user_id=str(users[i]),
                                                    group_id=str(gid), cost_per_hr=rate)
            else:
                s.add(IssuedResource(user_id=users[i], group_id=gid, provider=Provider.openrouter,
                                     credential_id=seed_id("cred_dept_or"), external_ref=ref,
                                     status=ResourceStatus.active, current_limit=BUDGET, created_at=t0))
                WORLD.resources[ref] = MockResource(provider=Provider.openrouter, name=ref, user_id=str(users[i]),
                                                    group_id=str(gid), limit_usd=BUDGET)
            refs.append((ref, rate))
        s.flush()
        s.commit()

        WORLD.now = t0
        minutes = D(0)
        next_sync = offset if offset > 0 else D(interval_min)
        syncs = 0
        horizon = D(240)  # 4 hours: long past the point where everything is cut off
        while minutes < horizon:
            if kind == "keys":
                for ref, rate in refs:
                    WORLD.spend(ref, rate * STEP_MIN)
            WORLD.advance(minutes=float(STEP_MIN))
            minutes += STEP_MIN
            if minutes >= next_sync:
                run_sync(s, now=WORLD.now)
                syncs += 1
                next_sync += interval_min
            # Done when nothing can spend: every pod stopped / every key at its limit.
            res = [WORLD.resources[r] for r, _ in refs]
            if kind == "pods" and all(r.state is not ResourceState.active for r in res):
                break
            if kind == "keys" and all(r.limit_usd is not None and r.total_usd >= r.limit_usd for r in res) \
                    and sum((r.total_usd for r in res), D(0)) >= BUDGET:
                break
        actual = sum((WORLD.resources[r].total_usd for r, _ in refs), D(0))
        return {"kind": kind, "interval_min": interval_min, "rule": rule, "phase": phase,
                "charged_usd": float(round(actual, 4)), "overspend_usd": float(round(actual - BUDGET, 4)),
                "minutes": float(minutes), "syncs": syncs}
    finally:
        s.close()
        outer.rollback()
        conn.close()
        WORLD.reset()


def set_rule(rule: str, interval_min: int):
    watchdog.key_share = shipped_key_share
    if rule == "stop_at_100":
        watchdog.STOP_MARGIN_HOURS = D(0)
    elif rule == "margin_5min":
        watchdog.STOP_MARGIN_HOURS = D(5) / D(60)
    elif rule == "margin_interval":
        watchdog.STOP_MARGIN_HOURS = D(interval_min) / D(60)
    elif rule == "no_split":
        watchdog.key_share = lambda team, live: None
    elif rule == "split_past_80":
        pass


def main():
    eng = build_db()
    rows = []
    cases = [("pods", r) for r in ("stop_at_100", "margin_5min", "margin_interval")] + \
            [("keys", r) for r in ("no_split", "split_past_80")]
    for kind, rule in cases:
        for interval in INTERVALS:
            set_rule(rule, interval)
            for phase in range(PHASES):
                rows.append(one_run(eng, kind, interval, rule, phase))
    set_rule("margin_5min", 5)

    table = []
    for kind, rule in cases:
        for interval in INTERVALS:
            got = [r["overspend_usd"] for r in rows if r["kind"] == kind and r["rule"] == rule and r["interval_min"] == interval]
            table.append({"kind": kind, "rule": rule, "interval_min": interval,
                          "mean_overspend_usd": round(sum(got) / len(got), 4), "worst_overspend_usd": round(max(got), 4),
                          "best_overspend_usd": round(min(got), 4), "runs": len(got)})
    OUT.write_text(json.dumps({
        "what": "overspend vs sync interval, real sync and watchdog code on mock providers",
        "budget_usd": float(BUDGET), "pods_hourly_usd": [float(p) for p in PODS],
        "keys_usd_per_minute": [float(k) for k in KEYS], "phases": PHASES, "step_minutes": float(STEP_MIN),
        "summary": table, "rows": rows}, indent=1))
    print("| Resources | Rule | Sync every | Mean overspend | Worst overspend | Worst as % of the $2 budget |")
    print("|---|---|---|---|---|---|")
    for t in table:
        print(f"| {t['kind']} | {t['rule']} | {t['interval_min']} min | ${t['mean_overspend_usd']:.3f} | "
              f"${t['worst_overspend_usd']:.3f} | {100 * t['worst_overspend_usd'] / float(BUDGET):.1f}% |")
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()