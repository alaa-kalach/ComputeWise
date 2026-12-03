"""Make someone a platform admin (task 30). Run on the server, never exposed through the API.

From backend/:
    python -m scripts.platform_admin nadim.saleh@platform.example.edu --name "Nadim Saleh"

A new email gets a users row and a Supabase invite to set a password. Running it twice for the
same person changes nothing. The platform admin enrolls departments and invites their first
admin; he sees no department's professors, groups, budgets or spend.
"""

import argparse
import sys

from sqlalchemy import func
from sqlmodel import Session, select

from app.core.audit import write_audit
from app.core.db import get_engine
from app.core.invite import send_invite
from app.models import PlatformAdmin, User


def make_platform_admin(session: Session, email: str, name: str | None = None) -> tuple[User, bool, bool]:
    """Returns (user, added, invited). added is False if he already was one."""
    email = email.strip().lower()
    user = session.exec(select(User).where(func.lower(User.email) == email)).first()
    if user is None:
        user = User(name=(name or email.split("@")[0]).strip(), email=email)
        session.add(user)
        session.flush()
    if session.get(PlatformAdmin, user.id) is not None:
        return user, False, False
    session.add(PlatformAdmin(user_id=user.id))
    invited = send_invite(user.email) if user.auth_id is None else False
    write_audit(session, None, "platform_admin.add", "user", user.id, {"email": user.email, "invited": invited})
    session.flush()
    return user, True, invited


def main() -> int:
    parser = argparse.ArgumentParser(description="Make someone a ComputeWise platform admin.")
    parser.add_argument("email")
    parser.add_argument("--name", help="his name, if he has no account yet")
    args = parser.parse_args()
    if "@" not in args.email:
        print("Not an email address.", file=sys.stderr)
        return 2
    with Session(get_engine()) as session:
        user, added, invited = make_platform_admin(session, args.email, args.name)
        email = user.email  # read before commit: committing expires the row's attributes
        session.commit()
    if not added:
        print(f"{email} is already a platform admin.")
    else:
        print(f"{email} is now a platform admin." + (" Invite sent." if invited else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())