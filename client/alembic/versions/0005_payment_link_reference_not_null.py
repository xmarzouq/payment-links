"""Set payment_links.reference NOT NULL.

Runs only after revision 0004 has verified zero nulls and zero duplicate
(merchant_id, reference) pairs. SET NOT NULL takes ACCESS EXCLUSIVE and
scans to prove there are no nulls. Writes are blocked for this step. This
revision does not backfill.

Section 7 of the payment-links plan describes the production deploy pause
after revision 0003, before the application that writes reference is
deployed and before this constraint.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("payment_links", "reference", nullable=False)


def downgrade() -> None:
    op.alter_column("payment_links", "reference", nullable=True)
