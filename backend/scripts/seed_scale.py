"""Scale seed: a big, made-up department for the chat-vs-baseline scale test.

See "ComputeWise - Scale test plan (chat vs baseline)". This script owns the DATA side
(Person 1). It writes ONLY to the database given by SCALE_DATABASE_URL, never to the shared
DATABASE_URL or the tests' TEST_DATABASE_URL.

Run from backend/:
    export SCALE_DATABASE_URL=postgresql://postgres@localhost:5432/computewise_scale
    python -m scripts.seed_scale --reset                    # today 2026-12-04, seed 42
    python -m scripts.seed_scale --reset --today 2026-12-04 --seed 42

What it does, in order:
1. Refuses to run unless SCALE_DATABASE_URL is set and differs from DATABASE_URL and
   TEST_DATABASE_URL (environment or .env).
2. Brings the scale database's schema up to date with the real Alembic migrations.
3. Inserts the current seed UNCHANGED (scripts.seed.build), so Karim's and Rania's 3 teams
   are exactly as in the small seed and their questions keep their expected answers.
4. Adds the generated department (scripts/scale_data.py): about 30 professors, 100 teams,
   75 days of spend, and the planted cases.
5. Writes evaluation/chat/scale_manifest.json: today, seed, Prof. Test's email, planted cases.

The same --today and --seed always give the same data, so the right answers never move.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from dotenv import dotenv_values
from sqlalchemy import create_engine, text
from sqlmodel import Session, SQLModel

BACKEND = Path(__file__).resolve().parents[1]

DEFAULT_TODAY = date(2026, 12, 4)
DEFAULT_SEED = 42
# The seed's "now" on the fixed today. Early in the UTC day, so every row is already in the
# past whenever the evaluation runs that day (Beirut is UTC+2).
NOW_HOUR_UTC = 6


# ------------------------------------------------------------------------------ safety guard
class UnsafeDatabase(RuntimeError):
    """The scale seed was pointed at a database it must never touch."""


def _normalise(url: str | None) -> str:
    """Compare URLs the way the app uses them: trimmed, same driver prefix."""
    if not url:
        return ""
    url = url.strip()
    for prefix in ("postgresql+psycopg://", "postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql://" + url[len(prefix):].rstrip("/")
    return url.rstrip("/")


def check_scale_url(scale: str | None, shared: str | None, test: str | None) -> str:
    """Return the scale URL if it is safe to wipe and fill, else raise UnsafeDatabase."""
    if not scale or not scale.strip():
        raise UnsafeDatabase("SCALE_DATABASE_URL is not set. Point it at a separate local database "
                             "(for example computewise_scale).")
    s = _normalise(scale)
    if shared and s == _normalise(shared):
        raise UnsafeDatabase("SCALE_DATABASE_URL is the shared DATABASE_URL. Refusing to touch it.")
    if test and s == _normalise(test):
        raise UnsafeDatabase("SCALE_DATABASE_URL is the TEST_DATABASE_URL. Refusing to touch it.")
    return scale.strip()


def urls_from_environment() -> tuple[str | None, str | None, str | None]:
    """(scale, shared, test) from the environment, falling back to .env like the app does."""
    dotenv = {**dotenv_values(BACKEND.parent / ".env"), **dotenv_values(BACKEND / ".env")}

    def get(name: str) -> str | None:
        return os.environ.get(name) or dotenv.get(name)

    return get("SCALE_DATABASE_URL"), get("DATABASE_URL"), get("TEST_DATABASE_URL")


# ------------------------------------------------------------------------------ schema
def migrate(scale_url: str) -> None:
    """Run the real Alembic migrations on the scale database (same schema as everywhere)."""
    env = {**os.environ, "DATABASE_URL": scale_url}  # alembic/env.py reads DATABASE_URL
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND, env=env, check=True)


def engine_for(scale_url: str):
    return create_engine(_normalise(scale_url).replace("postgresql://", "postgresql+psycopg://", 1))


# ------------------------------------------------------------------------------ the data
MANIFEST = BACKEND.parent / "evaluation" / "chat" / "scale_manifest.json"


def build_scale(now: datetime, rng: random.Random, seed: int) -> tuple[list[SQLModel], dict]:
    """The generated department (professors, teams, keys, pods, policies, 75 days of spend)
    and the manifest of what was planted. Never touches the objects of the small seed.
    See scripts/scale_data.py."""
    from scripts.scale_data import build_scale as generate  # imports the app: after the guard

    return generate(now, rng, seed)


def insert_rows(session: Session, rows: list[SQLModel]) -> None:
    """Insert table by table in foreign-key order (the models have no relationships)."""
    for table in SQLModel.metadata.sorted_tables:
        batch = [r for r in rows if r.__tablename__ == table.name]  # type: ignore[attr-defined]
        if batch:
            session.add_all(batch)
            session.flush()


def counts(rows: list[SQLModel]) -> dict[str, int]:
    out: dict[str, int] = {}
    for r in rows:
        out[r.__tablename__] = out.get(r.__tablename__, 0) + 1  # type: ignore[attr-defined]
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fill the SCALE database with a big made-up department.")
    parser.add_argument("--today", type=date.fromisoformat, default=DEFAULT_TODAY,
                        help=f"the fixed 'today' of the data (default {DEFAULT_TODAY})")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help=f"random seed (default {DEFAULT_SEED})")
    parser.add_argument("--reset", action="store_true", help="wipe the scale database's tables first")
    args = parser.parse_args(argv)

    try:
        scale_url = check_scale_url(*urls_from_environment())
    except UnsafeDatabase as e:
        print(f"Refusing to run: {e}", file=sys.stderr)
        return 2

    migrate(scale_url)

    # Imported after the guard: importing the app reads settings, which need DATABASE_URL set
    # (any value; this script never uses the app's own engine).
    from scripts.seed import build, reset

    now = datetime(args.today.year, args.today.month, args.today.day, NOW_HOUR_UTC, tzinfo=timezone.utc)
    rng = random.Random(args.seed)

    with Session(engine_for(scale_url)) as session:
        has_rows = session.exec(text("SELECT EXISTS (SELECT 1 FROM departments)")).one()[0]  # type: ignore[call-overload]
        if has_rows and not args.reset:
            print("The scale database already has data. Use --reset to wipe and fill it again.")
            return 0
        if args.reset:
            reset(session)
        base = build(now)            # the small seed, unchanged
        generated, manifest = build_scale(now, rng, args.seed)
        insert_rows(session, base + generated)
        session.commit()

    MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n")

    print(f"Scale seed for today={args.today} seed={args.seed}")
    print("  small seed:", ", ".join(f"{n} {t}" for t, n in counts(base).items()))
    print("  generated: ", ", ".join(f"{n} {t}" for t, n in counts(generated).items()) or "nothing yet")
    print(f"  manifest:   {MANIFEST.relative_to(BACKEND.parent)} ({len(manifest['planted'])} planted cases)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
