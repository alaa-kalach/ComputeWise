"""People who were removed and are added again (re-add bug).

Removing someone from a team, or removing an admin or a department, deletes only his role. His
users row stays (and so does his Supabase login), so adding the same email again used to find
the old row and keep the old name. This helper gives such a person a fresh start."""

from sqlmodel import Session, select

from app.models import DepartmentAdmin, GroupMember, PlatformAdmin, Professor, User


def refresh_unused_account(session: Session, user: User, name: str | None) -> bool:
    """If `user` is an old row nobody uses (in no team, and no professor, department admin or
    platform admin), the typed name replaces the old one. Anyone else keeps his name: one
    person has one name across departments and teams.

    Returns True when he also needs a new invite: the row was unused and he never signed in."""
    if session.exec(select(GroupMember.user_id).where(GroupMember.user_id == user.id)).first() is not None:
        return False
    for role in (Professor, DepartmentAdmin, PlatformAdmin):
        if session.exec(select(role.user_id).where(role.user_id == user.id)).first() is not None:
            return False
    name = (name or "").strip()
    if name and name != user.name:
        user.name = name
        session.add(user)
    return user.auth_id is None
