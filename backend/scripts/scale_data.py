"""The generated part of the scale seed: about 30 professors and 100 teams with 75 days of spend.

Used by scripts/seed_scale.py (scale test plan, Person 1). Pure data building: no database,
no clock. The same `now` and the same random seed always give the same rows.

Background teams are made SAFE on purpose: steady spend well inside their budget, no jump,
no idle pod. Only the planted cases (next task) and the 3 small-seed teams can show up in the
answers to the 8 scale questions.

Money rules followed (same as the app):
- Each month: the professor's allocation (if he has a ceiling) and each team's allocation on
  day 1, plus the team's rollover from last month (unused, at most its cap).
- Spend is one ledger entry per key or pod per day, scope 'user', with the credential that
  paid (department credential = billable, the professor's own = observed).
- A team never spends more than it has this month.
- Usage snapshots are cumulative per resource and match the ledger.
"""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal as D
from typing import Callable

from sqlmodel import SQLModel

from app.core.crypto import encrypt
from app.models import (
    AccessRequest,
    AuditLog,
    BudgetPolicy,
    CredentialGrant,
    Group,
    GroupMember,
    IssuedResource,
    LedgerEntry,
    LedgerType,
    OwnerType,
    Professor,
    ProfessorProviderBinding,
    Provider,
    ProviderCredential,
    RequestStatus,
    ResourceStatus,
    ScopeType,
    UsageSnapshot,
    User,
)
from scripts.seed import I as SEED, seed_id

DAYS = 75                 # days of spend, ending today
N_PROFESSORS = 30
N_TEAMS = 90              # background teams; the planted cases add 13 more
STORAGE_USD_PER_GB_MONTH = 0.20

# Names never used by the small seed, so no question about Sara, Lina, Karim... becomes ambiguous.
FIRST = [
    "Ahmad", "Ali", "Hadi", "Rami", "Ziad", "Fadi", "Samir", "Tarek", "Walid", "Bassel", "Hassan",
    "Nour", "Rana", "Hiba", "Layal", "Yara", "Rita", "Joelle", "Dima", "Reem", "Lara", "Mira",
    "Elie", "Georges", "Charbel", "Marc", "Anthony", "Karl", "Joe", "Ralph", "Nadine", "Carla",
    "Maher", "Wael", "Nabil", "Imad", "Firas", "Majd", "Ghady", "Hala", "Zeina", "Mona", "Rola",
    "Tala", "Jana", "Cynthia", "Christelle", "Perla", "Amal", "Salma", "Youssef", "Khaled",
]
LAST = [
    "Aziz", "Haddad", "Khalil", "Saab", "Ghanem", "Chahine", "Daher", "Abboud", "Hajj", "Moussa",
    "Karam", "Hayek", "Bitar", "Nasr", "Rizk", "Tannous", "Sfeir", "Yammine", "Gemayel", "Hamdan",
    "Zein", "Jaber", "Najjar", "Sabbagh", "Chamoun", "Frem", "Matar", "Akl", "Kassab", "Harb",
    "Salameh", "Shami", "Taha", "Ayoub", "Baz", "Daou", "Fakhoury", "Ghosn", "Issa", "Kfoury",
]
SEED_NAMES = {"Sara", "Omar", "Lina", "Jad", "Maya", "Dana", "Karim", "Rania", "Nadim",
              "Mansour", "Itani", "Saleh", "Fares", "Aoun", "Nassar", "Khoury"}
TOPICS = ["NLP", "Vision", "Robotics", "Speech", "Graph ML", "RL", "Bioinformatics", "HCI",
          "Security", "Systems", "Recommender", "Medical Imaging", "Time Series", "Edge AI",
          "Chatbot", "Translation", "Autonomous Driving", "Generative Art", "Search", "Fintech"]
KINDS = ["Lab", "FYP", "Group", "Project"]
BUDGETS = [30, 40, 50, 60, 75, 80, 100, 120, 150, 180, 200, 250, 300]
GPUS = [("RTX A4000", 0.17, 20), ("RTX A5000", 0.27, 40), ("RTX 4090", 0.69, 40),
        ("A40", 0.40, 50), ("L4", 0.43, 30), ("A100 PCIe", 1.64, 80)]


# ------------------------------------------------------------------------------ plans
@dataclass
class ResourcePlan:
    key: str                      # stable name for seed_id()
    user_key: str
    provider: Provider
    weight: float                 # share of the team's daily spend
    gpu: tuple[str, float, int] | None = None   # pods: (type, $/hr, disk GB)
    stopped_on: date | None = None              # pods: stopped that day, storage only after
    gpu_util_percent: int | None = None         # running pods: last GPU reading
    gpu_idle_since: datetime | None = None      # running pods: planted idle pods only
    daily: Callable[[date], float] | None = None  # own spend per day, instead of a share of the team's
    planted: str | None = None                    # what kind of planted case, for the manifest


@dataclass
class TeamPlan:
    key: str
    name: str
    prof_key: str
    monthly: int
    rollover: bool
    level: Callable[[date], float]   # the team's normal spend on a day, before noise
    noise: float = 0.25              # +/- daily wobble
    resources: list[ResourcePlan] = field(default_factory=list)
    planted: str | None = None       # what kind of planted case, for the manifest
    auto_topup: bool = False         # past months: the professor tops it up when it runs out


@dataclass
class ProfPlan:
    key: str
    user_key: str
    name: str
    email: str
    ceiling: int | None              # None = tracking only
    funding: str                     # "department" | "own_openrouter" | "own_both"
    teams: list[TeamPlan] = field(default_factory=list)
    planted: str | None = None


@dataclass
class World:
    """Everything generated, before it becomes rows. The planted cases add to it."""
    now: datetime
    rng: random.Random
    users: dict[str, tuple[str, str]] = field(default_factory=dict)   # key -> (name, email)
    profs: list[ProfPlan] = field(default_factory=list)
    used_names: set[str] = field(default_factory=set)
    used_team_names: set[str] = field(default_factory=set)

    @property
    def today(self) -> date:
        return self.now.date()

    @property
    def first_day(self) -> date:
        return self.today - timedelta(days=DAYS - 1)

    def person(self, key: str, *, professor: bool = False) -> str:
        """A new person with a unique made-up name. Returns the user key."""
        while True:
            first, last = self.rng.choice(FIRST), self.rng.choice(LAST)
            if f"{first} {last}" not in self.used_names:
                break
        self.used_names.add(f"{first} {last}")
        if professor:
            self.users[key] = (f"Prof. {first} {last}", f"{first}.{last}@cs.example.edu".lower())
        else:
            self.users[key] = (f"{first} {last}", f"{first}.{last}@students.example.edu".lower())
        return key

    def team_name(self, surname: str) -> str:
        while True:
            name = f"{surname} {self.rng.choice(TOPICS)} {self.rng.choice(KINDS)}"
            if name not in self.used_team_names:
                self.used_team_names.add(name)
                return name


# ------------------------------------------------------------------------------ background
def steady(daily: float) -> Callable[[date], float]:
    """A team that spends about `daily` USD a day, a bit less at weekends."""
    return lambda d: daily * (0.7 if d.weekday() >= 5 else 1.0)


def add_team(world: World, prof: ProfPlan, key: str, monthly: int, level: Callable[[date], float],
             *, n_members: int | None = None, rollover: bool = True, name: str | None = None,
             pods_share: float = 0.4, running_pods_only: bool = False) -> TeamPlan:
    rng = world.rng
    surname = prof.name.split()[-1]
    team = TeamPlan(key=key, name=name or world.team_name(surname), prof_key=prof.key,
                    monthly=monthly, rollover=rollover, level=level)
    if name:
        world.used_team_names.add(name)
    for m in range(n_members or rng.randint(2, 4)):
        user_key = world.person(f"{key}:u{m}")
        if rng.random() < pods_share:
            gpu = rng.choice(GPUS[:5] if monthly < 150 else GPUS)
            stopped = None
            if not running_pods_only and rng.random() < 0.25:
                stopped = world.today - timedelta(days=rng.randint(2, 10))  # never long-stopped
            team.resources.append(ResourcePlan(
                key=f"{key}:r{m}", user_key=user_key, provider=Provider.runpod,
                weight=rng.uniform(0.6, 1.4), gpu=gpu, stopped_on=stopped,
                gpu_util_percent=None if stopped else rng.randint(35, 95),
            ))
        else:
            team.resources.append(ResourcePlan(
                key=f"{key}:r{m}", user_key=user_key, provider=Provider.openrouter,
                weight=rng.uniform(0.6, 1.4),
            ))
    prof.teams.append(team)
    return team


def background(world: World) -> None:
    """30 professors and about 100 ordinary, safe teams."""
    rng = world.rng
    teams_per_prof = [3] * N_PROFESSORS
    for _ in range(N_TEAMS - sum(teams_per_prof)):
        teams_per_prof[rng.randrange(N_PROFESSORS)] += 1
    for _ in range(5):  # a few small and a few big professors
        a, b = rng.randrange(N_PROFESSORS), rng.randrange(N_PROFESSORS)
        if teams_per_prof[a] > 2:
            teams_per_prof[a] -= 1
            teams_per_prof[b] += 1

    for p in range(N_PROFESSORS):
        key = f"scale:prof{p:02d}"
        user_key = world.person(f"{key}:user", professor=True)
        name, email = world.users[user_key]
        r = rng.random()
        funding = "department" if r < 0.7 else ("own_openrouter" if r < 0.9 else "own_both")
        prof = ProfPlan(key=key, user_key=user_key, name=name, email=email,
                        ceiling=None, funding=funding)
        world.profs.append(prof)

        for t in range(teams_per_prof[p]):
            monthly = rng.choice(BUDGETS)
            kind = rng.random()
            if kind < 0.3:      # busy: about half to 60% of the budget a month
                share = rng.uniform(0.45, 0.6)
            elif kind < 0.8:    # normal
                share = rng.uniform(0.2, 0.45)
            else:               # quiet
                share = rng.uniform(0.02, 0.12)
            add_team(world, prof, f"{key}:t{t}", monthly, steady(monthly * share / 30),
                     rollover=rng.random() < 0.85)

        total = sum(t.monthly for t in prof.teams)
        tracking_only = rng.random() < 0.2
        prof.ceiling = None if tracking_only else int(round(total * rng.uniform(1.15, 1.5), -1))


# ------------------------------------------------------------------------------ rows
def _at(d: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(d, time(hour, minute), tzinfo=timezone.utc)


def _period(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def _money(x: float) -> D:
    return D(str(round(x, 4)))


def build_rows(world: World) -> list[SQLModel]:
    rng, now, today = world.rng, world.now, world.today
    rows: list[SQLModel] = []
    add = rows.append
    dept, dana = SEED["dept"], SEED["u_dana"]
    dept_cred = {Provider.openrouter: SEED["cred_dept_or"], Provider.runpod: SEED["cred_dept_rp"]}
    created = _at(world.first_day - timedelta(days=20), 9)   # everything exists before day 1

    for key, (name, email) in world.users.items():
        add(User(id=seed_id(key), name=name, email=email))

    months = sorted({_period(world.first_day + timedelta(days=i)) for i in range(DAYS)})

    for prof in world.profs:
        pid, puid = seed_id(prof.key), seed_id(prof.user_key)
        add(Professor(id=pid, department_id=dept, user_id=puid))

        # Credentials: department ones are granted with a ceiling; own ones belong to him.
        creds = dict(dept_cred)
        own = [Provider.openrouter] if prof.funding == "own_openrouter" else (
            [Provider.openrouter, Provider.runpod] if prof.funding == "own_both" else [])
        for provider in own:
            cid = seed_id(f"{prof.key}:cred:{provider.value}")
            creds[provider] = cid
            add(ProviderCredential(
                id=cid, owner_type=OwnerType.professor, owner_id=pid, provider=provider,
                secret_encrypted=encrypt(f"FAKE-scale-{prof.key}-{provider.value}"),
                label=f"{prof.name} {provider.value}", created_by=puid, created_at=created,
            ))
        team_total = sum(t.monthly for t in prof.teams)
        for provider, cid in creds.items():
            if cid == dept_cred[provider]:
                add(CredentialGrant(credential_id=cid, professor_id=pid,
                                    ceiling_usd=D(prof.ceiling or int(team_total * 1.5))))
            add(ProfessorProviderBinding(professor_id=pid, provider=provider, credential_id=cid))

        add(BudgetPolicy(scope_type=ScopeType.professor, scope_id=pid,
                         monthly_amount=D(prof.ceiling) if prof.ceiling else None, rollover=False))
        if prof.ceiling:
            for period in months:
                y, m = int(period[:4]), int(period[5:])
                add(LedgerEntry(scope_type=ScopeType.professor, scope_id=pid, period=period,
                                type=LedgerType.allocation, amount=D(prof.ceiling),
                                created_by=dana, created_at=_at(date(y, m, 1), 0)))

        for team in prof.teams:
            team_rows, topups = _team_rows(world, prof, team, creds, months, created)
            rows.extend(team_rows)
            # A professor with a ceiling can only hand out what he has: the department tops him
            # up by the same amount first, so his allocations never exceed his money.
            if prof.ceiling:
                for period, amount, at in topups:
                    add(LedgerEntry(scope_type=ScopeType.professor, scope_id=pid, period=period,
                                    type=LedgerType.adjustment, amount=amount, created_by=dana,
                                    note=f"Department top-up for {team.name}",
                                    created_at=at - timedelta(minutes=1)))
    return rows


def _team_rows(world: World, prof: ProfPlan, team: TeamPlan, creds: dict, months: list[str],
               created: datetime) -> tuple[list[SQLModel], list[tuple[str, D, datetime]]]:
    """The team's rows, and the top-ups its professor gave it in past months."""
    rng, now, today = world.rng, world.now, world.today
    rows: list[SQLModel] = []
    add = rows.append
    topups: list[tuple[str, D, datetime]] = []
    gid, puid = seed_id(team.key), seed_id(prof.user_key)
    add(Group(id=gid, professor_id=seed_id(prof.key), name=team.name, created_at=created))
    cap = D(team.monthly)
    add(BudgetPolicy(scope_type=ScopeType.group, scope_id=gid, group_id=gid,
                     monthly_amount=D(team.monthly), rollover=team.rollover,
                     rollover_cap=cap if team.rollover else None))

    res_ids = {}
    for r in team.resources:
        uid, rid = seed_id(r.user_key), seed_id(r.key)
        res_ids[r.key] = rid
        add(GroupMember(group_id=gid, user_id=uid, created_at=created))
        add(AccessRequest(user_id=uid, group_id=gid, provider=r.provider, status=RequestStatus.approved,
                          justification="Coursework and experiments", decided_by=puid,
                          decided_at=created, created_at=created - timedelta(days=1)))
        cred = creds[r.provider]
        if r.provider == Provider.openrouter:
            add(IssuedResource(
                id=rid, user_id=uid, group_id=gid, provider=r.provider, credential_id=cred,
                external_ref=hashlib.sha256(f"sk-or-v1-FAKE-{r.key}".encode()).hexdigest(),
                current_limit=D(team.monthly), status=ResourceStatus.active,
                details={"name": r.key.replace(":", "-")}, created_at=created, updated_at=created,
            ))
            add(AuditLog(actor_id=puid, action="key.issue", target_type="issued_resource",
                         target_id=str(rid), details={"limit_usd": str(team.monthly)}, at=created))
        else:
            gpu, hourly, disk = r.gpu  # type: ignore[misc]
            details = {"gpu_type": gpu, "cost_per_hr": hourly, "disk_gb": disk,
                       "storage_cost_per_hr": round(disk * STORAGE_USD_PER_GB_MONTH / 30 / 24, 4),
                       "started_at": created.isoformat()}
            status, updated = ResourceStatus.running, now - timedelta(minutes=3)
            if r.stopped_on:
                status, updated = ResourceStatus.stopped, _at(r.stopped_on, 18)
                details["stopped_at"] = updated.isoformat()
                details["stopped_by"] = "user"
            else:
                details["gpu_util_percent"] = r.gpu_util_percent
                details["gpu_util_checked_at"] = (now - timedelta(minutes=3)).isoformat()
                if r.gpu_idle_since:
                    details["gpu_idle_since"] = r.gpu_idle_since.isoformat()
            add(IssuedResource(
                id=rid, user_id=uid, group_id=gid, provider=r.provider, credential_id=cred,
                external_ref=f"scalepod-{r.key.replace(':', '-')}", status=status,
                details=details, created_at=created, updated_at=updated,
            ))
            add(AuditLog(actor_id=uid, action="pod.launch", target_type="issued_resource",
                         target_id=str(rid), details={"gpu_type": gpu}, at=created))
            if r.stopped_on:
                add(AuditLog(actor_id=uid, action="pod.stop", target_type="issued_resource",
                             target_id=str(rid), details={"reason": "manual stop by user"}, at=updated))

    # ---- money, month by month
    weights = sum(r.weight for r in team.resources if r.daily is None) or 1.0
    cumulative = {r.key: 0.0 for r in team.resources}
    carry = D(0)
    current = _period(today)
    for period in months:
        y, m = int(period[:4]), int(period[5:])
        start = date(y, m, 1)
        if carry > 0:
            add(LedgerEntry(scope_type=ScopeType.group, scope_id=gid, group_id=gid, period=period,
                            type=LedgerType.rollover, amount=carry, note=f"Unused budget from {_prev(period)}",
                            created_at=_at(start, 0)))
        add(LedgerEntry(scope_type=ScopeType.group, scope_id=gid, group_id=gid, period=period,
                        type=LedgerType.allocation, amount=D(team.monthly), created_by=puid,
                        created_at=_at(start, 0, 5)))
        left = carry + D(team.monthly)

        d = max(start, world.first_day)
        while d.month == m and d <= today:
            is_today = d == today
            at = _at(d, 4) if is_today else _at(d, 3)
            part = 0.25 if is_today else 1.0           # today: only the hours before now
            base = team.level(d) * part * rng.uniform(1 - team.noise, 1 + team.noise)
            fixed = sum(r.daily(d) for r in team.resources if r.daily) * part
            if team.auto_topup and period != current and left < D(str(round(team.level(d) + fixed, 4))) * D("1.2"):
                # A past month: the team ran out, the professor topped it up (an adjustment entry).
                top = D(team.monthly)
                add(LedgerEntry(scope_type=ScopeType.group, scope_id=gid, group_id=gid, period=period,
                                type=LedgerType.adjustment, amount=top, created_by=puid,
                                note="Top-up: the team ran out before the end of the month",
                                created_at=_at(d, 2)))
                topups.append((period, top, _at(d, 2)))
                left += top
            for r in team.resources:
                amount = r.daily(d) * part if r.daily else base * r.weight / weights
                if r.provider == Provider.runpod and r.stopped_on and d > r.stopped_on:
                    amount = r.gpu[2] * STORAGE_USD_PER_GB_MONTH / 30 * part  # storage only
                amt = _money(amount)
                if amt <= 0:
                    continue
                amt = min(amt, left)                    # never more than the team has
                if amt <= 0:
                    continue
                left -= amt
                cumulative[r.key] += float(amt)
                add(LedgerEntry(scope_type=ScopeType.user, scope_id=seed_id(r.user_key), group_id=gid,
                                period=period, type=LedgerType.spend, amount=-amt, provider=r.provider,
                                credential_id=creds[r.provider], resource_id=res_ids[r.key], created_at=at))
                add(UsageSnapshot(issued_resource_id=res_ids[r.key], polled_at=at,
                                  cumulative_usd=_money(cumulative[r.key])))
            d += timedelta(days=1)
        # Month-end rollover (D2): unused, never negative, at most the cap.
        carry = min(max(left, D(0)), D(team.monthly)) if team.rollover else D(0)
    return rows, topups


def _prev(period: str) -> str:
    y, m = int(period[:4]), int(period[5:])
    return f"{y - (m == 1):04d}-{(m - 2) % 12 + 1:02d}"


# ------------------------------------------------------------------------------ planted cases
PROF_TEST_EMAIL = "prof.test@cs.example.edu"


def rising(low: float, high: float, from_day: date) -> Callable[[date], float]:
    """Spend of `low` a day, then `high` from `from_day` on. No weekend dip, so the 7-day rate
    and the chat's December-only rate agree."""
    return lambda d: high if d >= from_day else low


def runs_out(world: World, prof: ProfPlan, key: str, monthly: int, rate: float, label: str,
             *, name: str | None = None) -> TeamPlan:
    """A team spending about `rate` a day for the last 2-3 weeks, more than its budget allows.

    In past months it ran out and its professor topped it up (adjustment entries). Its rate
    rose 3x about 16 days ago, so the last 7 days are NOT a spend jump (the 21 days before
    already include the higher rate). Keys only, so no idle pod or stopped pod in it.
    """
    team = add_team(world, prof, key, monthly, rising(rate / 3, rate, world.today - timedelta(days=16)),
                    rollover=False, name=name, pods_share=0.0, n_members=world.rng.randint(2, 3))
    team.noise, team.auto_topup, team.planted = 0.03, True, label
    return team


def spike(world: World, prof: ProfPlan, key: str, low: float, high: float, days_ago: int) -> TeamPlan:
    """A big, quiet team where ONE key jumps from `low` to `high` a day `days_ago` days ago
    (a leaked key or a runaway script). The team still has plenty of money."""
    team = add_team(world, prof, key, 300, steady(1.0), pods_share=0.0, n_members=3)
    team.noise, team.planted = 0.05, "spend_jump"
    leak = team.resources[0]
    leak.daily, leak.planted = rising(low, high, world.today - timedelta(days=days_ago)), "spend_jump_key"
    return team


def idle_pod(world: World, prof: ProfPlan, key: str, gpu: tuple[str, float, int], idle_hours: int) -> TeamPlan:
    """A team with one running pod whose GPU has been at 0-3% for `idle_hours` hours. The pod
    runs (and costs) 24 hours a day; the team has plenty of money."""
    team = add_team(world, prof, key, 300, steady(1.5), pods_share=0.0, n_members=3)
    team.noise = 0.05
    pod = team.resources[0]
    pod.provider, pod.gpu, pod.stopped_on = Provider.runpod, gpu, None
    pod.gpu_util_percent = world.rng.randint(0, 3)
    pod.gpu_idle_since = world.now - timedelta(hours=idle_hours)
    pod.daily = lambda d, hourly=gpu[1]: hourly * 24
    pod.planted = "idle_pod"
    return team


def new_professor(world: World, key: str, *, name: str | None = None, email: str | None = None) -> ProfPlan:
    user_key = f"{key}:user"
    if name:
        world.users[user_key] = (name, email or f"{key}@cs.example.edu")
    else:
        world.person(user_key, professor=True)
    name, email = world.users[user_key]
    prof = ProfPlan(key=key, user_key=user_key, name=name, email=email, ceiling=None, funding="department")
    world.profs.append(prof)
    return prof


def planted(world: World) -> None:
    """The planted cases of the scale test plan, each ahead of the next by a clear margin.

    Numbers on today 2026-12-04 (days left = money left / last 7 days' daily average):
      runs out   R1 about 0.3 days (FIRST: FYP Team 2 is next at 0.7), R2 about 5, R3 about 9,
                 R4 about 15; Prof. Test's T1 about 7 and T2 about 12 (27 days are left in the month)
      jump       S1, S2: one key from about $1.5 to $15 a day (and $2 to $20) in the last week
      idle pods  I1 idle 30 h, I2 idle 50 h
      ceiling    "closest" professor at about 24% of his ceiling (Karim, next, is at 15.5%)
    Every background team is checked to stay far from all of these (scripts/check_scale_background.sql).
    """
    rng, today = world.rng, world.today
    hosts = rng.sample([p for p in world.profs if p.ceiling], 6)   # background professors

    def host(prof: ProfPlan, team: TeamPlan) -> None:
        prof.ceiling = (prof.ceiling or 0) + int(round(team.monthly * 1.4, -1))  # room for the new team

    # 4 teams about to run out; R1 clearly first.
    host(hosts[0], runs_out(world, hosts[0], "scale:plant:r1", 35, 10.0, "runs_out_first"))
    host(hosts[1], runs_out(world, hosts[1], "scale:plant:r4", 100, 6.0, "runs_out"))

    # The professor clearly closest to his ceiling: R2 and R3 are his, and his ceiling is exactly
    # what he gives out.
    close = new_professor(world, "scale:plant:prof_ceiling")
    close.planted = "closest_to_ceiling"
    runs_out(world, close, "scale:plant:r2", 55, 7.0, "runs_out")
    runs_out(world, close, "scale:plant:r3", 90, 8.0, "runs_out")
    add_team(world, close, "scale:plant:close_quiet", 60, steady(0.3), pods_share=0.0)
    close.ceiling = sum(t.monthly for t in close.teams)

    # 2 teams whose spending suddenly jumped this week (one key each).
    host(hosts[2], spike(world, hosts[2], "scale:plant:s1", 1.5, 24.0, days_ago=0))
    host(hosts[3], spike(world, hosts[3], "scale:plant:s2", 2.0, 32.0, days_ago=0))

    # 2 pods running but idle for more than 24 hours.
    host(hosts[4], idle_pod(world, hosts[4], "scale:plant:i1", GPUS[0], idle_hours=30))
    host(hosts[5], idle_pod(world, hosts[5], "scale:plant:i2", GPUS[1], idle_hours=50))

    # Prof. Test: 4 teams, 2 of them need a top-up (extra to the 4 above).
    test = new_professor(world, "scale:plant:prof_test", name="Prof. Test", email=PROF_TEST_EMAIL)
    test.planted = "prof_test"
    runs_out(world, test, "scale:plant:t1", 65, 7.0, "prof_test_needs_topup", name="Test Vision Lab")
    runs_out(world, test, "scale:plant:t2", 125, 9.0, "prof_test_needs_topup", name="Test NLP FYP")
    add_team(world, test, "scale:plant:t3", 100, steady(1.0), pods_share=0.0, name="Test Robotics Group")
    add_team(world, test, "scale:plant:t4", 150, steady(1.5), pods_share=0.0, name="Test Speech Project")
    test.ceiling = int(round(sum(t.monthly for t in test.teams) * 1.4, -1))


# ------------------------------------------------------------------------------ entry point
def make_world(now: datetime, rng: random.Random) -> World:
    world = World(now=now, rng=rng)
    world.used_names |= {f"{a} {b}" for a in SEED_NAMES for b in SEED_NAMES}
    background(world)
    planted(world)
    return world


def manifest(world: World, seed: int) -> dict:
    """What was planted, for evaluation/chat/scale_manifest.json (Person 2's cross-check only:
    the right answers come from answer_key.py, never from this file)."""
    planted: list[dict] = []
    for prof in world.profs:
        if prof.planted == "closest_to_ceiling":
            planted.append({"kind": prof.planted, "professor_name": prof.name})
        for team in prof.teams:
            if team.planted in ("runs_out_first", "runs_out"):
                planted.append({"kind": "runs_out", "team_name": team.name, "professor_name": prof.name,
                                "first": team.planted == "runs_out_first"})
            elif team.planted == "prof_test_needs_topup":
                planted.append({"kind": "prof_test_needs_topup", "team_name": team.name,
                                "professor_name": prof.name})
            elif team.planted == "spend_jump":
                planted.append({"kind": "spend_jump", "team_name": team.name, "professor_name": prof.name})
            for r in team.resources:
                if r.planted == "idle_pod":
                    planted.append({"kind": "idle_pod", "pod_id": str(seed_id(r.key)),
                                    "external_ref": f"scalepod-{r.key.replace(':', '-')}",
                                    "team_name": team.name, "professor_name": prof.name})
    return {
        "today": world.today.isoformat(),
        "seed": seed,
        "prof_test_email": PROF_TEST_EMAIL,
        "planted": planted,
        "note": "Planted cases only. Small-seed teams can also match a question (FYP Team 2 and "
                "Research Lab run out and count as a spend jump; FYP Team 1 is at about 26.7 days "
                "left). pod_id is the issued_resources id.",
    }


def build_scale(now: datetime, rng: random.Random, seed: int | None = None) -> tuple[list[SQLModel], dict]:
    """(rows, manifest)."""
    world = make_world(now, rng)
    return build_rows(world), manifest(world, seed if seed is not None else -1)
