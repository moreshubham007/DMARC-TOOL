"""inbox search: To, Cc and attachment names, weights for ranking, and typos (pg_trgm)

Rebuilds both columns for the mail already stored: inbox_messages is rewritten, and locked
meanwhile.

Revision ID: 8e1f4c7a2b90
Revises: 5c139a4af9fd
Create Date: 2026-12-31 12:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "8e1f4c7a2b90"
down_revision: str | Sequence[str] | None = "5c139a4af9fd"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FILENAMES = "jsonb_path_query_array(attachments, '$[*].filename ? (@ != null)')"
SEARCH = (
    "setweight(to_tsvector('simple'::regconfig, coalesce(subject, '')), 'A') || "
    "setweight(to_tsvector('simple'::regconfig, "
    "coalesce(from_name, '') || ' ' || coalesce(from_address, '')), 'B') || "
    "setweight(jsonb_to_tsvector('simple'::regconfig, to_addresses, '[\"string\"]'), 'C') || "
    "setweight(jsonb_to_tsvector('simple'::regconfig, cc_addresses, '[\"string\"]'), 'C') || "
    f"setweight(jsonb_to_tsvector('simple'::regconfig, {_FILENAMES}, '[\"string\"]'), 'C') || "
    "setweight(to_tsvector('simple'::regconfig, "
    f"translate({_FILENAMES}::text, '._-', '   ')), 'C') || "
    "to_tsvector('simple'::regconfig, coalesce(body_text, ''))"
)
OLD_SEARCH = (
    "to_tsvector('simple'::regconfig, coalesce(subject, '') || ' ' || "
    "coalesce(from_name, '') || ' ' || coalesce(from_address, '') || ' ' || "
    "coalesce(body_text, ''))"
)
SEARCH_FUZZY = (
    "coalesce(subject, '') || ' ' || coalesce(from_name, '') || ' ' || coalesce(from_address, '')"
)


def _replace_search(expression: str, *more: str) -> None:
    # One ALTER TABLE, so the table is rewritten once. Dropping the column drops its index.
    changes = [
        "DROP COLUMN search",
        f"ADD COLUMN search tsvector GENERATED ALWAYS AS ({expression}) STORED NOT NULL",
        *more,
    ]
    op.execute(sa.text("ALTER TABLE inbox_messages " + ", ".join(changes)))
    op.create_index(
        "ix_inbox_messages_search", "inbox_messages", ["search"], postgresql_using="gin"
    )


def upgrade() -> None:
    """Upgrade schema."""
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    _replace_search(
        SEARCH,
        f"ADD COLUMN search_fuzzy text GENERATED ALWAYS AS ({SEARCH_FUZZY}) STORED NOT NULL",
    )
    op.create_index(
        "ix_inbox_messages_search_fuzzy",
        "inbox_messages",
        ["search_fuzzy"],
        postgresql_using="gin",
        postgresql_ops={"search_fuzzy": "gin_trgm_ops"},
    )


def downgrade() -> None:
    """Downgrade schema."""
    _replace_search(OLD_SEARCH, "DROP COLUMN search_fuzzy")
    op.execute("DROP EXTENSION IF EXISTS pg_trgm")
