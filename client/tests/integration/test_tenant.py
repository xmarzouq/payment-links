from uuid import UUID

import pytest
from support import (
    count_links,
    load_link,
    merchant_headers,
    post_link,
    prepare_merchant_api,
    upgrade_app_database,
)


@pytest.fixture(scope="module", autouse=True)
def _schema() -> None:
    upgrade_app_database()


@pytest.fixture(autouse=True)
async def _ready() -> None:
    await prepare_merchant_api()


async def test_get_other_merchant_is_404(client) -> None:
    created = await post_link(client, "a", "idem-tenant-get", "ref-tenant-get")
    assert created.status_code == 201
    link_id = created.json()["id"]
    fetched = await client.get(
        f"/payment-links/{link_id}",
        headers=merchant_headers("b"),
    )
    assert fetched.status_code == 404
    assert fetched.json()["detail"]["code"] == "not_found"
    assert fetched.json()["detail"]["message"] == "Payment link not found"
    stored = await load_link(UUID(link_id))
    assert stored is not None
    assert stored.status == "pending"
    assert stored.amount == 15000


async def test_list_hides_other_merchant(client) -> None:
    created = await post_link(client, "a", "idem-tenant-list", "ref-tenant-list")
    assert created.status_code == 201
    link_id = created.json()["id"]
    listed = await client.get("/payment-links", headers=merchant_headers("b"))
    assert listed.status_code == 200
    ids = [item["id"] for item in listed.json()["items"]]
    assert link_id not in ids


async def test_same_reference_on_two_merchants_both_201(client) -> None:
    first = await post_link(client, "a", "idem-shared-a", "shared-ref")
    second = await post_link(client, "b", "idem-shared-b", "shared-ref")
    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["id"] != second.json()["id"]
    assert await count_links() == 2
