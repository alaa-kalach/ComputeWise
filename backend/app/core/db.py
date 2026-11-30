"""Database engine and session dependency."""

import os
from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine
from sqlalchemy.pool import NullPool
from sqlmodel import Session, create_engine

from app.core.config import get_settings


@lru_cache
def get_engine() -> Engine:
    url = get_settings().database_url
    if os.environ.get("VERCEL"):
        # Serverless: many short-lived copies of the app. A pool in each one fills
        # Supabase's session pooler ("max clients reached"), so on Vercel every request
        # opens its own connection and closes it at the end.
        return create_engine(url, poolclass=NullPool)
    # pool_pre_ping: Supabase's pooler drops idle connections, so check before use.
    return create_engine(url, pool_pre_ping=True)


def get_session() -> Iterator[Session]:
    """FastAPI dependency: `session: Session = Depends(get_session)`."""
    with Session(get_engine()) as session:
        yield session