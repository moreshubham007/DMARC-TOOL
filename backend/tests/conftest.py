"""Shared fixtures.

Database tests run against a throwaway database named `<DATABASE_URL db>_test`
on the same server. It is dropped and recreated per test session, so the
development database is never touched. Tests are skipped if PostgreSQL is
not reachable (start it with `docker compose up -d`).
"""

import os
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import URL, Connection, Engine, create_engine, make_url, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.rate_limit import InMemoryRateLimiter
from app.services.email import OutgoingEmail
from tests.helpers import FakeResolver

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
        message = "PostgreSQL is not reachable; run `docker compose up -d`"
        if os.environ.get("REQUIRE_DATABASE") == "1":  # CI / verification runs
            pytest.fail(message)
        pytest.skip(message)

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

    # Same settings as app.database.session.get_sessionmaker(), so tests behave like production.
    yield sessionmaker(bind=migrated_engine, autoflush=False, expire_on_commit=False)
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
    session = Session(
        bind=conn, join_transaction_mode="create_savepoint", autoflush=False, expire_on_commit=False
    )
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        conn.close()


# --------------------------------------------------------------------------- API harness


class CapturingSender:
    def __init__(self) -> None:
        self.sent: list[OutgoingEmail] = []

    def send(self, email: OutgoingEmail) -> None:
        self.sent.append(email)

    def to(self, address: str) -> list[OutgoingEmail]:
        return [m for m in self.sent if m.to == address]

    def token_for(self, address: str) -> str:
        """Token from the most recent email with a link sent to `address`."""
        for message in reversed(self.to(address)):
            match = re.search(r"token=([A-Za-z0-9_-]+)", message.body)
            if match:
                return match.group(1)
        raise AssertionError(f"no email with a token sent to {address}")


PASSWORD = "correct horse battery staple"


class ApiHarness:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        from app.main import app

        self.app = app
        self.sessions = sessions
        self.mailer = CapturingSender()
        self.limiter = InMemoryRateLimiter()
        self.resolver = FakeResolver()

    def client(self) -> TestClient:
        return TestClient(self.app)

    def signup(
        self, email: str, organization: str | None = "Acme", *, verify: bool = True
    ) -> TestClient:
        """Register, (optionally) verify, log in and create an organization.

        Registration no longer creates one (the user names it after verifying), so this
        helper does both steps. Pass organization=None to stop after logging in.
        """
        client = self.client()
        body = {"email": email, "password": PASSWORD}
        assert client.post("/api/v1/auth/register", json=body).status_code == 202
        if verify:
            token = self.mailer.token_for(email)
            assert (
                client.post("/api/v1/auth/verify-email", json={"token": token}).status_code == 200
            )
        self.login(client, email)
        if verify and organization is not None:
            resp = client.post("/api/v1/organizations", json={"name": organization})
            assert resp.status_code == 201, resp.text
        return client

    def login(self, client: TestClient, email: str, password: str = PASSWORD) -> TestClient:
        resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert resp.status_code == 200, resp.text
        client.headers["X-CSRF-Token"] = resp.json()["csrf_token"]
        return client


@pytest.fixture
def api(session_factory: sessionmaker[Session]) -> Iterator[ApiHarness]:
    from app.api.v1.domains import get_resolver
    from app.core.rate_limit import get_rate_limiter
    from app.database.session import get_db
    from app.services.email import get_email_sender

    harness = ApiHarness(session_factory)

    def _db() -> Iterator[Session]:
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    harness.app.dependency_overrides[get_db] = _db
    harness.app.dependency_overrides[get_email_sender] = lambda: harness.mailer
    harness.app.dependency_overrides[get_rate_limiter] = lambda: harness.limiter
    harness.app.dependency_overrides[get_resolver] = lambda: harness.resolver
    yield harness
    harness.app.dependency_overrides.clear()
