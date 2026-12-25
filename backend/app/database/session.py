import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import Engine, create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings


@lru_cache
def get_engine() -> Engine:
    settings = get_settings()
    return create_engine(
        settings.database_url.get_secret_value(),
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=10,
        # PostgreSQL JIT-compiles the analytics aggregates (high estimated cost) and spends
        # 1-2 s doing so on a query that runs in ~150 ms without it (Phase 8 load test).
        connect_args={"options": "-c jit=off"},
    )


@lru_cache
def get_sessionmaker() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request, always closed.

    Services commit explicitly; anything uncommitted is rolled back on close.
    """
    session = get_sessionmaker()()
    try:
        yield session
    finally:
        session.close()


@contextmanager
def session_scope() -> Iterator[Session]:
    """Transactional scope for workers/scripts: commit on success, roll back on error."""
    session = get_sessionmaker()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@contextmanager
def one_run(sessions: sessionmaker[Session], run_id: uuid.UUID) -> Iterator[Session | None]:
    """A session for one run of the job `run_id` names (a mailbox's sync, say), or None
    while another run has it.

    Leases can't promise that alone: in a slow queue a lease runs out before its run starts,
    and the job is queued again. This lock lives on the run's own connection, so it ends
    with the run, even one whose worker died.
    """
    # shortcut: session-level lock, so it needs direct connections to PostgreSQL; behind a
    # pooler in transaction mode (PgBouncer), switch to a claim token checked at the start.
    key = int.from_bytes(run_id.bytes[:8], "big", signed=True)
    with sessions.kw["bind"].connect() as conn:
        with conn.begin():
            locked = conn.scalar(select(func.pg_try_advisory_lock(key)))
        if not locked:
            yield None
            return
        try:
            with sessions(bind=conn) as db:
                yield db
        finally:
            with conn.begin():
                conn.execute(select(func.pg_advisory_unlock(key)))
