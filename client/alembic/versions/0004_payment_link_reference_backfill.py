"""Backfill payment_links.reference in committed batches of 500.

Only rows with reference IS NULL are updated. Rows that already have a
reference are skipped, so this revision is rerunnable. The value is
deterministic: migref_ plus the row id as 32 hex characters. migref_ is
reserved for this backfill. On unique violation of
uq_payment_links_merchant_reference, a stable suffix derived from that id
is appended and the row is retried until it fits in 64 characters.

Each batch commits on its own so row locks drop between batches. This
revision does not set NOT NULL. Section 7 of the payment-links plan
describes the production deploy pause after revision 0003, before this
backfill.

Downgrade is a no-op. Backfilled values stay in place. Nulling migref_%
rows is not done here; dropping the column is revision 0002's downgrade.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BATCH = 500
_REFERENCE_UNIQUE = "uq_payment_links_merchant_reference"

_BATCH_UPDATE = sa.text(
    """
    WITH todo AS (
        SELECT id
        FROM payment_links
        WHERE reference IS NULL
        ORDER BY id
        LIMIT :batch
        FOR UPDATE SKIP LOCKED
    )
    UPDATE payment_links AS p
    SET reference = 'migref_' || replace(p.id::text, '-', '')
    FROM todo
    WHERE p.id = todo.id
    RETURNING p.id
    """
)

_PENDING_IDS = sa.text(
    """
    SELECT id
    FROM payment_links
    WHERE reference IS NULL
    ORDER BY id
    LIMIT :batch
    FOR UPDATE SKIP LOCKED
    """
)

_UPDATE_ONE = sa.text(
    """
    UPDATE payment_links
    SET reference = :reference
    WHERE id = :id
      AND reference IS NULL
    RETURNING id
    """
)

_STILL_NULL = sa.text(
    """
    SELECT reference IS NULL
    FROM payment_links
    WHERE id = :id
    """
)


def upgrade() -> None:
    bind = op.get_bind()
    while True:
        try:
            with op.get_context().autocommit_block():
                rows = bind.execute(_BATCH_UPDATE, {"batch": BATCH}).fetchall()
        except IntegrityError as exc:
            if not _is_reference_unique_violation(exc):
                raise
            rows = _retry_batch_on_unique_conflict(bind)
        if not rows:
            break

    nulls = bind.execute(
        sa.text("SELECT count(*) FROM payment_links WHERE reference IS NULL")
    ).scalar_one()
    if nulls != 0:
        raise RuntimeError(f"reference backfill left {nulls} nulls")

    dupes = bind.execute(
        sa.text(
            """
            SELECT count(*) FROM (
                SELECT merchant_id, reference
                FROM payment_links
                GROUP BY merchant_id, reference
                HAVING count(*) > 1
            ) AS d
            """
        )
    ).scalar_one()
    if dupes != 0:
        raise RuntimeError(f"reference backfill produced {dupes} duplicate pairs")


def downgrade() -> None:
    # No-op. See the module docstring.
    pass


def _retry_batch_on_unique_conflict(bind: Connection) -> list[object]:
    with op.get_context().autocommit_block():
        pending = bind.execute(_PENDING_IDS, {"batch": BATCH}).fetchall()
    filled: list[object] = []
    for row in pending:
        row_id = row[0]
        if _fill_one(bind, row_id):
            filled.append(row_id)
    return filled


def _fill_one(bind: Connection, row_id: object) -> bool:
    for reference in _reference_candidates(row_id):
        try:
            with op.get_context().autocommit_block():
                updated = bind.execute(
                    _UPDATE_ONE,
                    {"id": row_id, "reference": reference},
                ).fetchall()
        except IntegrityError as exc:
            if not _is_reference_unique_violation(exc):
                raise
            continue
        if updated:
            return True
        with op.get_context().autocommit_block():
            still_null = bind.execute(_STILL_NULL, {"id": row_id}).scalar()
        if still_null is None or still_null is False:
            return False
    raise RuntimeError(
        f"reference backfill could not assign a unique reference for {row_id}"
    )


def _reference_candidates(row_id: object) -> tuple[str, ...]:
    hex_id = str(row_id).replace("-", "")
    if len(hex_id) != 32:
        raise RuntimeError(f"payment link id {row_id!r} is not a UUID")
    base = f"migref_{hex_id}"
    # Section 7: migref_<hex>-r<short_id>, then further stable suffixes.
    candidates = [base, f"{base}-r{hex_id[:8]}"]
    for attempt in range(2, 10):
        candidate = f"{base}-r{attempt}{hex_id[:8]}"
        if len(candidate) > 64:
            break
        candidates.append(candidate)
    return tuple(candidates)


def _is_reference_unique_violation(exc: IntegrityError) -> bool:
    current: BaseException | None = exc
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if getattr(current, "constraint_name", None) == _REFERENCE_UNIQUE:
            return True
        if _REFERENCE_UNIQUE in str(current):
            return True
        current = current.__cause__
    return False
