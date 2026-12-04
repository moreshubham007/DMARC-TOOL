"""Alembic migrations: apply to an empty DB, downgrade, re-apply, and match the models."""

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import URL, create_engine, inspect

from app.database.models import Base

EXPECTED_TABLES = set(Base.metadata.tables)


def _tables(url: URL) -> set[str]:
    engine = create_engine(url)
    try:
        return set(inspect(engine).get_table_names()) - {"alembic_version"}
    finally:
        engine.dispose()


def test_single_migration_head(alembic_config: Config) -> None:
    heads = ScriptDirectory.from_config(alembic_config).get_heads()
    assert len(heads) == 1, f"multiple Alembic heads: {heads}"


def test_upgrade_downgrade_roundtrip(alembic_config: Config, database_url: URL) -> None:
    command.downgrade(alembic_config, "base")
    assert _tables(database_url) == set(), "downgrade to base must remove every table"

    command.upgrade(alembic_config, "head")  # from an empty database
    assert _tables(database_url) == EXPECTED_TABLES

    command.downgrade(alembic_config, "base")
    assert _tables(database_url) == set()

    command.upgrade(alembic_config, "head")  # leave the DB at head for other tests
    assert _tables(database_url) == EXPECTED_TABLES


def test_models_match_migrations(alembic_config: Config, database_url: URL) -> None:
    """Fails if a model was changed without a corresponding migration."""
    command.upgrade(alembic_config, "head")
    engine = create_engine(database_url)
    try:
        with engine.connect() as conn:
            ctx = MigrationContext.configure(conn, opts={"compare_type": True})
            diff = compare_metadata(ctx, Base.metadata)
    finally:
        engine.dispose()
    assert diff == [], f"models and migrations differ: {diff}"
