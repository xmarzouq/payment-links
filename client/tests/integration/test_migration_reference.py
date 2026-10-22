import asyncio
import os
from collections.abc import AsyncGenerator, Iterator
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool
from support import load_link, post_link, prepare_merchant_api, upgrade_app_database

from alembic import command
from app.core.config import get_settings
from app.db.session import close_database
from app.main import create_app

ROOT = Path(__file__).resolve().parents[2]
MIGRATION_DSN = os.environ.get(
    "MIGRATION_DATABASE_DSN",
    "postgresql+asyncpg://payment_links:payment_links@127.0.0.1:5432/payment_links_migration",
)
_MERCHANT_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1"
_MERCHANT_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1"
_KEPT_REFERENCE = "already-set"
_REQUEST_SHA = "0123456789abcdef" * 4

_INSERT_MERCHANT = text(
    """
    INSERT INTO merchants (id, display_name, api_key_id, api_key_sha256)
    VALUES (
        CAST(:id AS uuid),
        :name,
        CAST(:key_id AS uuid),
        :sha
    )
    """
)
_INSERT_LINK = text(
    """
    INSERT INTO payment_links (
        id,
        merchant_id,
        amount,
        currency,
        description,
        idempotency_key,
        request_sha256
    ) VALUES (
        CAST(:id AS uuid),
        CAST(:merchant_id AS uuid),
        :amount,
        :currency,
        :description,
        :idempotency_key,
        :request_sha256
    )
    """
)
_ASSIGN_REFERENCE = text(
    """
    UPDATE payment_links
    SET reference = :reference
    WHERE id = CAST(:id AS uuid)
      AND reference IS NULL
    RETURNING id
    """
)


@dataclass(frozen=True)
class InsertedLink:
    id: str
    merchant_id: str


@dataclass(frozen=True)
class StoredReference:
    id: str
    merchant_id: str
    reference: str | None


@dataclass(frozen=True)
class ReferenceColumn:
    is_nullable: str
    character_maximum_length: int | None
    column_default: str | None


@dataclass(frozen=True)
class UniqueReferenceIndex:
    is_valid: bool
    is_unique: bool
    index_def: str


def _require_migration_dsn(dsn: str) -> str:
    if "sqlite" in dsn.lower() or not dsn.startswith("postgresql"):
        raise RuntimeError("migration tests require PostgreSQL; refusing SQLite")
    database_name = dsn.rsplit("/", 1)[-1]
    if database_name != "payment_links_migration":
        raise RuntimeError("migration tests must use payment_links_migration")
    return dsn


def _require_test_dsn(dsn: str) -> str:
    if "sqlite" in dsn.lower() or not dsn.startswith("postgresql"):
        raise RuntimeError("Tests require PostgreSQL; refusing SQLite")
    database_name = dsn.rsplit("/", 1)[-1]
    if database_name != "payment_links_test":
        raise RuntimeError("app reference check must use payment_links_test")
    return dsn


async def _reset_public(dsn: str) -> None:
    engine = create_async_engine(dsn, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
            await connection.execute(text("CREATE SCHEMA public"))
            await connection.execute(
                text("GRANT ALL ON SCHEMA public TO payment_links")
            )
            await connection.execute(text("GRANT ALL ON SCHEMA public TO public"))
    finally:
        await engine.dispose()


def _sync_column_names(connection: Connection, table: str) -> set[str]:
    inspector = inspect(connection)
    return {column["name"] for column in inspector.get_columns(table)}


async def _column_names(dsn: str, table: str) -> set[str]:
    engine = create_async_engine(dsn, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return await connection.run_sync(_sync_column_names, table)
    finally:
        await engine.dispose()


async def _reference_column(dsn: str) -> ReferenceColumn | None:
    engine = create_async_engine(dsn, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(
                text(
                    """
                    SELECT is_nullable, character_maximum_length, column_default
                    FROM information_schema.columns
                    WHERE table_schema = 'public'
                      AND table_name = 'payment_links'
                      AND column_name = 'reference'
                    """
                )
            )
            row = result.one_or_none()
    finally:
        await engine.dispose()
    if row is None:
        return None
    return ReferenceColumn(
        is_nullable=str(row[0]),
        character_maximum_length=None if row[1] is None else int(row[1]),
        column_default=None if row[2] is None else str(row[2]),
    )


async def _unique_reference_index(dsn: str) -> UniqueReferenceIndex | None:
    engine = create_async_engine(dsn, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(
                text(
                    """
                    SELECT i.indisvalid, i.indisunique, pg_get_indexdef(i.indexrelid)
                    FROM pg_index AS i
                    JOIN pg_class AS index_rel ON index_rel.oid = i.indexrelid
                    JOIN pg_class AS table_rel ON table_rel.oid = i.indrelid
                    WHERE index_rel.relname = 'uq_payment_links_merchant_reference'
                      AND table_rel.relname = 'payment_links'
                    """
                )
            )
            row = result.one_or_none()
    finally:
        await engine.dispose()
    if row is None:
        return None
    return UniqueReferenceIndex(
        is_valid=bool(row[0]),
        is_unique=bool(row[1]),
        index_def=str(row[2]),
    )


async def _insert_links(dsn: str, count: int) -> list[InsertedLink]:
    if count < 2:
        raise RuntimeError("preexisting insert needs at least two merchants")
    engine = create_async_engine(dsn, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            columns = await connection.run_sync(_sync_column_names, "payment_links")
            if "reference" in columns:
                raise RuntimeError("preexisting insert requires revision 0001")
            await _insert_merchants(connection)
            inserted: list[InsertedLink] = []
            for index in range(count):
                merchant_id = _MERCHANT_A if index % 2 == 0 else _MERCHANT_B
                row_id = str(uuid4())
                await connection.execute(
                    _INSERT_LINK,
                    {
                        "id": row_id,
                        "merchant_id": merchant_id,
                        "amount": 100,
                        "currency": "EGP",
                        "description": "preexisting",
                        "idempotency_key": f"preexisting-{index}",
                        "request_sha256": _REQUEST_SHA,
                    },
                )
                inserted.append(InsertedLink(id=row_id, merchant_id=merchant_id))
            return inserted
    finally:
        await engine.dispose()


async def _insert_merchants(connection: AsyncConnection) -> None:
    await connection.execute(
        _INSERT_MERCHANT,
        {
            "id": _MERCHANT_A,
            "name": "Migration Merchant A",
            "key_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa2",
            "sha": "a" * 64,
        },
    )
    await connection.execute(
        _INSERT_MERCHANT,
        {
            "id": _MERCHANT_B,
            "name": "Migration Merchant B",
            "key_id": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb2",
            "sha": "b" * 64,
        },
    )


async def _assign_reference(dsn: str, row_id: str, reference: str) -> None:
    engine = create_async_engine(dsn, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            result = await connection.execute(
                _ASSIGN_REFERENCE,
                {"id": row_id, "reference": reference},
            )
            updated = result.fetchall()
    finally:
        await engine.dispose()
    if len(updated) != 1:
        raise RuntimeError(f"expected to set one reference for {row_id}")


async def _fetch_link_references(dsn: str) -> list[StoredReference]:
    engine = create_async_engine(dsn, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(
                text(
                    """
                    SELECT id::text, merchant_id::text, reference
                    FROM payment_links
                    ORDER BY id
                    """
                )
            )
            return [
                StoredReference(
                    id=str(row[0]),
                    merchant_id=str(row[1]),
                    reference=None if row[2] is None else str(row[2]),
                )
                for row in result.fetchall()
            ]
    finally:
        await engine.dispose()


async def _count_null_references(dsn: str) -> int:
    engine = create_async_engine(dsn, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            counted = await connection.scalar(
                text("SELECT count(*) FROM payment_links WHERE reference IS NULL")
            )
    finally:
        await engine.dispose()
    return int(counted or 0)


async def _count_duplicate_pairs(dsn: str) -> int:
    engine = create_async_engine(dsn, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            counted = await connection.scalar(
                text(
                    """
                    SELECT count(*) FROM (
                        SELECT merchant_id, reference
                        FROM payment_links
                        GROUP BY merchant_id, reference
                        HAVING count(*) > 1
                    ) AS d
                    """
                )
            )
    finally:
        await engine.dispose()
    return int(counted or 0)


@pytest.fixture(scope="module")
def migration_engine() -> Iterator[str]:
    dsn = _require_migration_dsn(MIGRATION_DSN)
    previous = os.environ.get("DATABASE_DSN")
    os.environ["DATABASE_DSN"] = dsn
    asyncio.run(_reset_public(dsn))
    try:
        yield dsn
    finally:
        if previous is None:
            os.environ.pop("DATABASE_DSN", None)
        else:
            os.environ["DATABASE_DSN"] = previous


@pytest.fixture
def app_database() -> Iterator[None]:
    previous = os.environ.get("DATABASE_DSN")
    os.environ["DATABASE_DSN"] = _require_test_dsn(os.environ["TEST_DATABASE_DSN"])
    get_settings.cache_clear()
    upgrade_app_database()
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("DATABASE_DSN", None)
        else:
            os.environ["DATABASE_DSN"] = previous
        get_settings.cache_clear()


@pytest.fixture
async def app_client(app_database: None) -> AsyncGenerator[AsyncClient, None]:
    await close_database()
    await prepare_merchant_api()
    application = create_app()
    async with application.router.lifespan_context(application):
        transport = ASGITransport(app=application)
        async with AsyncClient(transport=transport, base_url="http://test") as http:
            yield http


def reset_schema(dsn: str) -> None:
    _require_migration_dsn(dsn)
    asyncio.run(_reset_public(dsn))


def upgrade_to(revision: str) -> None:
    _require_migration_dsn(os.environ["DATABASE_DSN"])
    cfg = Config(str(ROOT / "alembic.ini"))
    command.upgrade(cfg, revision)


def downgrade_to(revision: str) -> None:
    _require_migration_dsn(os.environ["DATABASE_DSN"])
    cfg = Config(str(ROOT / "alembic.ini"))
    command.downgrade(cfg, revision)


def inspect_columns(engine: str, table: str) -> set[str]:
    return asyncio.run(_column_names(engine, table))


def reference_column(engine: str) -> ReferenceColumn | None:
    return asyncio.run(_reference_column(engine))


def unique_reference_index(engine: str) -> UniqueReferenceIndex | None:
    return asyncio.run(_unique_reference_index(engine))


def insert_links_without_reference(engine: str, count: int) -> list[InsertedLink]:
    return asyncio.run(_insert_links(engine, count))


def assign_reference(engine: str, row_id: str, reference: str) -> None:
    asyncio.run(_assign_reference(engine, row_id, reference))


def fetch_link_references(engine: str) -> list[StoredReference]:
    return asyncio.run(_fetch_link_references(engine))


def fetch_references(engine: str) -> list[str | None]:
    return [row.reference for row in fetch_link_references(engine)]


def count_null_references(engine: str) -> int:
    return asyncio.run(_count_null_references(engine))


def count_duplicate_reference_pairs(engine: str) -> int:
    return asyncio.run(_count_duplicate_pairs(engine))


def deterministic_reference(row_id: str) -> str:
    return "migref_" + row_id.replace("-", "")


def suffixed_reference(row_id: str) -> str:
    hex_id = row_id.replace("-", "")
    return f"migref_{hex_id}-r{hex_id[:8]}"


def assert_unique_per_merchant(rows: list[StoredReference]) -> None:
    grouped: dict[str, list[str]] = {}
    for row in rows:
        assert row.reference is not None
        grouped.setdefault(row.merchant_id, []).append(row.reference)
    assert set(grouped) == {_MERCHANT_A, _MERCHANT_B}
    for references in grouped.values():
        assert len(set(references)) == len(references)


def test_revision1_has_no_reference_column(migration_engine: str) -> None:
    reset_schema(migration_engine)
    upgrade_to("0001")
    columns = inspect_columns(migration_engine, "payment_links")
    assert "reference" not in columns
    assert "idempotency_key" in columns


def test_0002_adds_nullable_reference_only(migration_engine: str) -> None:
    reset_schema(migration_engine)
    upgrade_to("0001")
    assert "reference" not in inspect_columns(migration_engine, "payment_links")
    upgrade_to("0002")
    column = reference_column(migration_engine)
    assert column is not None
    assert column.is_nullable == "YES"
    assert column.character_maximum_length == 64
    assert column.column_default is None
    assert unique_reference_index(migration_engine) is None


def test_0003_adds_unique_index(migration_engine: str) -> None:
    reset_schema(migration_engine)
    upgrade_to("0002")
    assert unique_reference_index(migration_engine) is None
    upgrade_to("0003")
    index = unique_reference_index(migration_engine)
    assert index is not None
    assert index.is_valid is True
    assert index.is_unique is True
    assert "(merchant_id, reference)" in index.index_def


def test_0004_backfills_preexisting_rows(migration_engine: str) -> None:
    reset_schema(migration_engine)
    upgrade_to("0001")
    insert_links_without_reference(migration_engine, count=501)
    upgrade_to("0004")
    rows = fetch_link_references(migration_engine)
    assert len(rows) == 501
    assert all(row.reference is not None for row in rows)
    assert all(
        row.reference is not None and row.reference.startswith("migref_")
        for row in rows
    )
    assert all(row.reference == deterministic_reference(row.id) for row in rows)
    assert len({row.reference for row in rows}) == 501
    assert count_null_references(migration_engine) == 0
    assert count_duplicate_reference_pairs(migration_engine) == 0
    assert_unique_per_merchant(rows)
    column = reference_column(migration_engine)
    assert column is not None
    assert column.is_nullable == "YES"


def test_0005_sets_not_null_after_backfill(migration_engine: str) -> None:
    reset_schema(migration_engine)
    upgrade_to("0001")
    insert_links_without_reference(migration_engine, count=501)
    upgrade_to("0004")
    before = reference_column(migration_engine)
    assert before is not None
    assert before.is_nullable == "YES"
    upgrade_to("0005")
    column = reference_column(migration_engine)
    assert column is not None
    assert column.is_nullable == "NO"


def test_head_backfills_preexisting_rows(migration_engine: str) -> None:
    reset_schema(migration_engine)
    upgrade_to("0001")
    insert_links_without_reference(migration_engine, count=501)
    upgrade_to("0005")
    rows = fetch_references(migration_engine)
    assert len(rows) == 501
    assert all(reference is not None for reference in rows)
    assert all(reference.startswith("migref_") for reference in rows)
    assert len(set(rows)) == 501
    nulls = count_null_references(migration_engine)
    assert nulls == 0
    stored = fetch_link_references(migration_engine)
    assert all(row.reference == deterministic_reference(row.id) for row in stored)
    assert_unique_per_merchant(stored)
    column = reference_column(migration_engine)
    assert column is not None
    assert column.is_nullable == "NO"


def test_backfill_keeps_present_reference_and_resolves_collision(
    migration_engine: str,
) -> None:
    reset_schema(migration_engine)
    upgrade_to("0001")
    assert "reference" not in inspect_columns(migration_engine, "payment_links")
    inserted = insert_links_without_reference(migration_engine, count=501)
    upgrade_to("0002")
    added = reference_column(migration_engine)
    assert added is not None
    assert added.is_nullable == "YES"
    assert unique_reference_index(migration_engine) is None
    upgrade_to("0003")
    index = unique_reference_index(migration_engine)
    assert index is not None
    assert index.is_valid is True
    keeper, blocker, victim = _collision_trio(inserted)
    blocked = deterministic_reference(victim.id)
    assign_reference(migration_engine, keeper.id, _KEPT_REFERENCE)
    assign_reference(migration_engine, blocker.id, blocked)
    upgrade_to("0004")
    rows = fetch_link_references(migration_engine)
    _assert_collision_backfill(rows, keeper, blocker, victim, blocked)
    finished = [(row.id, row.reference) for row in rows]
    downgrade_to("0003")
    upgrade_to("0004")
    rerun = fetch_link_references(migration_engine)
    assert [(row.id, row.reference) for row in rerun] == finished
    still_nullable = reference_column(migration_engine)
    assert still_nullable is not None
    assert still_nullable.is_nullable == "YES"
    upgrade_to("0005")
    column = reference_column(migration_engine)
    assert column is not None
    assert column.is_nullable == "NO"
    after_not_null = fetch_link_references(migration_engine)
    assert [(row.id, row.reference) for row in after_not_null] == finished


def test_downgrade_from_head_drops_reference_column(migration_engine: str) -> None:
    reset_schema(migration_engine)
    upgrade_to("0005")
    column = reference_column(migration_engine)
    assert column is not None
    assert column.is_nullable == "NO"
    downgrade_to("0001")
    columns = inspect_columns(migration_engine, "payment_links")
    assert "reference" not in columns
    assert "idempotency_key" in columns


async def test_app_create_stores_client_reference(app_client: AsyncClient) -> None:
    response = await post_link(app_client, "a", "idem-mig-client-1", "ref-client-1")
    assert response.status_code == 201
    body = response.json()
    assert body["reference"] == "ref-client-1"
    stored = await load_link(UUID(body["id"]))
    assert stored is not None
    assert stored.reference == "ref-client-1"


def _collision_trio(
    inserted: list[InsertedLink],
) -> tuple[InsertedLink, InsertedLink, InsertedLink]:
    merchant_rows = sorted(
        (row for row in inserted if row.merchant_id == _MERCHANT_A),
        key=lambda row: row.id,
    )
    if len(merchant_rows) < 3:
        raise RuntimeError("collision setup needs three rows for one merchant")
    return merchant_rows[0], merchant_rows[1], merchant_rows[2]


def _assert_collision_backfill(
    rows: list[StoredReference],
    keeper: InsertedLink,
    blocker: InsertedLink,
    victim: InsertedLink,
    blocked: str,
) -> None:
    by_id = {row.id: row for row in rows}
    assert len(rows) == 501
    assert len(by_id) == 501
    assert count_duplicate_reference_pairs_from(rows) == 0
    assert_unique_per_merchant(rows)
    assert by_id[keeper.id].reference == _KEPT_REFERENCE
    assert by_id[blocker.id].reference == blocked
    expected_suffix = suffixed_reference(victim.id)
    assert len(expected_suffix) <= 64
    assert by_id[victim.id].reference == expected_suffix
    for row in rows:
        if row.id in {keeper.id, blocker.id, victim.id}:
            continue
        assert row.reference == deterministic_reference(row.id)


def count_duplicate_reference_pairs_from(rows: list[StoredReference]) -> int:
    seen: set[tuple[str, str]] = set()
    duplicates = 0
    for row in rows:
        assert row.reference is not None
        key = (row.merchant_id, row.reference)
        if key in seen:
            duplicates += 1
        seen.add(key)
    return duplicates
