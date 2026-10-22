"""Create merchants, payment_links, and provider_events.

Do not autogenerate this file from the model.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "CREATE TYPE payment_link_status AS ENUM "
        "('pending', 'paid', 'failed', 'cancelled', 'expired')"
    )
    op.create_table(
        "merchants",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("display_name", sa.String(120), nullable=False),
        sa.Column("api_key_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("api_key_sha256", sa.String(64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "char_length(api_key_sha256) = 64",
            name=op.f("ck_merchants_api_key_sha256_len"),
        ),
        sa.CheckConstraint(
            "api_key_sha256 ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_merchants_api_key_sha256_hex"),
        ),
        sa.PrimaryKeyConstraint("id", name="merchants_pkey"),
        sa.UniqueConstraint("api_key_id", name="uq_merchants_api_key_id"),
        sa.UniqueConstraint("api_key_sha256", name="uq_merchants_api_key_sha256"),
    )
    op.create_table(
        "payment_links",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("merchant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("amount", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column(
            "status",
            postgresql.ENUM(name="payment_link_status", create_type=False),
            nullable=False,
            server_default=sa.text("'pending'"),
        ),
        sa.Column("description", sa.String(500), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("idempotency_key", sa.String(255), nullable=False),
        sa.Column("request_sha256", sa.String(64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "amount > 0 AND amount <= 2147483647",
            name=op.f("ck_payment_links_amount"),
        ),
        sa.CheckConstraint("currency = 'EGP'", name=op.f("ck_payment_links_currency")),
        sa.CheckConstraint(
            "char_length(description) >= 1",
            name=op.f("ck_payment_links_description"),
        ),
        sa.CheckConstraint(
            "char_length(idempotency_key) BETWEEN 1 AND 255",
            name=op.f("ck_payment_links_idempotency_key"),
        ),
        sa.CheckConstraint(
            "request_sha256 ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_payment_links_request_sha256"),
        ),
        sa.PrimaryKeyConstraint("id", name="payment_links_pkey"),
        sa.ForeignKeyConstraint(
            ["merchant_id"],
            ["merchants.id"],
            name="fk_payment_links_merchant_id_merchants",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "merchant_id",
            "idempotency_key",
            name="uq_payment_links_merchant_idempotency",
        ),
    )
    op.create_index(
        "ix_payment_links_merchant_created",
        "payment_links",
        [sa.text("merchant_id"), sa.text("created_at DESC"), sa.text("id DESC")],
    )
    op.create_index(
        "ix_payment_links_merchant_status_created",
        "payment_links",
        [
            sa.text("merchant_id"),
            sa.text("status"),
            sa.text("created_at DESC"),
            sa.text("id DESC"),
        ],
    )
    op.create_table(
        "provider_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_id", sa.String(128), nullable=False),
        sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column("provider_payment_link_id", sa.String(128), nullable=False),
        sa.Column("payment_link_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("amount", sa.Integer(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("outcome", sa.String(32), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "event_type IN ('payment.succeeded', 'payment.failed')",
            name=op.f("ck_provider_events_event_type"),
        ),
        sa.CheckConstraint(
            "outcome IN ('applied', 'ignored_terminal', 'amount_mismatch', 'unknown_link')",
            name=op.f("ck_provider_events_outcome"),
        ),
        sa.CheckConstraint(
            "amount >= 0 AND amount <= 2147483647",
            name=op.f("ck_provider_events_amount"),
        ),
        sa.CheckConstraint(
            "payload_sha256 ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_provider_events_payload_sha256"),
        ),
        sa.PrimaryKeyConstraint("id", name="provider_events_pkey"),
        sa.ForeignKeyConstraint(
            ["payment_link_id"],
            ["payment_links.id"],
            name="fk_provider_events_payment_link_id_payment_links",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("event_id", name="uq_provider_events_event_id"),
    )


def downgrade() -> None:
    op.drop_table("provider_events")
    op.drop_table("payment_links")
    op.drop_table("merchants")
    op.execute("DROP TYPE payment_link_status")
