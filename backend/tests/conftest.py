"""Shared fixtures.

Database tests run against a throwaway database named `<DATABASE_URL db>_test`
on the same server. It is dropped and recreated per test session, so the
development database is never touched. Tests are skipped if PostgreSQL is
not reachable (start it with `docker compose up -d`).
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import URL, Connection, Engine, create_engine, make_url, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _test_database_url() -> URL:
    base = make_url(get_settings().database_url.get_secret_value())
    return base.set(database=f"{base.database}_test")


@pytest.fixture(scope="session")
def database_url() -> Iterator[URL]:
    """Create an empty test database for this session; drop it afterwards."""
    test_url = _test_database_url()
    admin = create_engine(
        test_url.set(database="postgres"),
        isolation_level="AUTOCOMMIT",
        connect_args={"connect_timeout": 5},
    )
    quoted = f'"{test_url.database}"'
    try:
        with admin.connect() as conn:
            conn.execute(text(f"DROP DATABASE IF EXISTS {quoted} WITH (FORCE)"))
            conn.execute(text(f"CREATE DATABASE {quoted}"))
    except OperationalError:
        admin.dispose()
        pytest.skip("PostgreSQL is not reachable; run `docker compose up -d`")

    yield test_url

    with admin.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {quoted} WITH (FORCE)"))
    admin.dispose()


def make_alembic_config(url: URL) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    # ConfigParser interpolation: escape % in the URL (e.g. URL-encoded passwords).
    cfg.set_main_option(
        "sqlalchemy.url", url.render_as_string(hide_password=False).replace("%", "%%")
    )
    cfg.attributes["configure_logger"] = False
    return cfg


@pytest.fixture(scope="session")
def alembic_config(database_url: URL) -> Config:
    return make_alembic_config(database_url)


@pytest.fixture(scope="session")
def migrated_engine(database_url: URL, alembic_config: Config) -> Iterator[Engine]:
    """Engine on a test database upgraded to the latest migration."""
    command.upgrade(alembic_config, "head")
    engine = create_engine(database_url)
    yield engine
    engine.dispose()


@pytest.fixture
def session_factory(migrated_engine: Engine) -> Iterator[sessionmaker[Session]]:
    """For code that commits its own transactions (collector, job dispatch).

    All tables are truncated after the test.
    """
    from app.database.models import Base

    yield sessionmaker(bind=migrated_engine, expire_on_commit=False)
    tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    with migrated_engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} CASCADE"))


@pytest.fixture
def db(migrated_engine: Engine) -> Iterator[Session]:
    """Session inside a transaction that is always rolled back.

    Expected IntegrityErrors should be wrapped in `db.begin_nested()` so the
    outer transaction stays usable.
    """
    conn: Connection = migrated_engine.connect()
    outer = conn.begin()
    session = Session(bind=conn, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        conn.close()
