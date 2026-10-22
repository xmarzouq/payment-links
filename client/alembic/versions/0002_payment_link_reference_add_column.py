"""Expand-only: add nullable payment_links.reference.

No backfill, no unique index, and no NOT NULL. On PostgreSQL 11+ this is a
catalog change under a brief ACCESS EXCLUSIVE lock and does not rewrite the
table, because the column is nullable and has no default.

Production and Compose both run this revision before any application build
that sends reference on insert. Section 7 of the payment-links plan describes
the production deploy pause after revision 0003.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "payment_links",
        sa.Column("reference", sa.String(length=64), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("payment_links", "reference")
