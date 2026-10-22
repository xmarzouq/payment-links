"""Create unique btree index uq_payment_links_merchant_reference concurrently.

CREATE UNIQUE INDEX CONCURRENTLY takes SHARE UPDATE EXCLUSIVE. Ordinary DML
continues; this step is not lock-free. PostgreSQL unique indexes allow
multiple NULL reference values, so rows that predate the backfill do not
collide. If the build fails, the index may be INVALID. Drop it and rebuild.
Do not run revision 0005 while the index is invalid.

Section 7 of the payment-links plan describes the production deploy pause
after this revision: deploy the application that writes reference only after
0002 and 0003 are applied and this index is valid.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            """
            CREATE UNIQUE INDEX CONCURRENTLY uq_payment_links_merchant_reference
            ON payment_links (merchant_id, reference)
            """
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY uq_payment_links_merchant_reference")
