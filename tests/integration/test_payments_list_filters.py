from datetime import datetime, timedelta

import base64
import uuid
import pytest
from httpx import AsyncClient
from nacl.signing import SigningKey
from sqlalchemy import select, update

from app.db.models.equivalent import Equivalent
from app.db.models.transaction import Transaction
from tests.integration.test_scenarios import (
    register_and_login,
    _sign_payment_request,
    _sign_trustline_create_request,
)
from tests.conftest import MODE_B


async def _seed_equivalent(db_session, code: str):
    result = await db_session.execute(select(Equivalent).where(Equivalent.code == code))
    eq = result.scalar_one_or_none()
    if not eq:
        eq = Equivalent(code=code, description=code, precision=2)
        db_session.add(eq)
        await db_session.commit()
        await db_session.refresh(eq)
    return eq


# MODE B (017 stage 2b, T1702). The filters below tell payments apart by `created_at`, which is
# `server_default=func.now()` (`app/db/models/transaction.py:18`), and PostgreSQL's `now()` is the
# start of the TRANSACTION. Mode A holds the whole test in one outer transaction, so every payment
# got the same `created_at` and `from_date = p2.created_at` also admitted `p1` (stage-2 catalogue
# 9.5, class TXTIME). In the application each request is its own transaction, as it is in mode B:
# an artefact of the fixture, not a defect of the model.
@MODE_B
@pytest.mark.asyncio
async def test_list_payments_filters(client: AsyncClient, db_session):
    await _seed_equivalent(db_session, "USD")
    await _seed_equivalent(db_session, "EUR")

    alice = await register_and_login(client, "Alice_List")
    bob = await register_and_login(client, "Bob_List")

    alice_tl_signing_key = SigningKey(base64.b64decode(alice["priv"]))
    bob_tl_signing_key = SigningKey(base64.b64decode(bob["priv"]))

    # Allow Alice -> Bob payments (Bob trusts Alice)
    resp = await client.post(
        "/api/v1/trustlines",
        json={
            "to": alice["pid"],
            "equivalent": "USD",
            "limit": "100.00",
            "signature": _sign_trustline_create_request(
                signing_key=bob_tl_signing_key,
                to_pid=alice["pid"],
                equivalent="USD",
                limit="100.00",
            ),
        },
        headers=bob["headers"],
    )
    assert resp.status_code == 201

    resp = await client.post(
        "/api/v1/trustlines",
        json={
            "to": alice["pid"],
            "equivalent": "EUR",
            "limit": "100.00",
            "signature": _sign_trustline_create_request(
                signing_key=bob_tl_signing_key,
                to_pid=alice["pid"],
                equivalent="EUR",
                limit="100.00",
            ),
        },
        headers=bob["headers"],
    )
    assert resp.status_code == 201

    # Allow Bob -> Alice payments (Alice trusts Bob)
    resp = await client.post(
        "/api/v1/trustlines",
        json={
            "to": bob["pid"],
            "equivalent": "USD",
            "limit": "100.00",
            "signature": _sign_trustline_create_request(
                signing_key=alice_tl_signing_key,
                to_pid=bob["pid"],
                equivalent="USD",
                limit="100.00",
            ),
        },
        headers=alice["headers"],
    )
    assert resp.status_code == 201

    alice_signing_key = SigningKey(base64.b64decode(alice["priv"]))
    bob_signing_key = SigningKey(base64.b64decode(bob["priv"]))

    # Payment 1: Alice -> Bob (USD)
    tx_id = str(uuid.uuid4())
    resp = await client.post(
        "/api/v1/payments",
        json={
            "tx_id": tx_id,
            "to": bob["pid"],
            "equivalent": "USD",
            "amount": "10.00",
            "signature": _sign_payment_request(
                signing_key=alice_signing_key,
                tx_id=tx_id,
                from_pid=alice["pid"],
                to_pid=bob["pid"],
                equivalent="USD",
                amount="10.00",
            ),
        },
        headers=alice["headers"],
    )
    assert resp.status_code == 200
    p1 = resp.json()
    assert p1["status"] == "COMMITTED"

    # Payment 2: Alice -> Bob (EUR)
    tx_id = str(uuid.uuid4())
    resp = await client.post(
        "/api/v1/payments",
        json={
            "tx_id": tx_id,
            "to": bob["pid"],
            "equivalent": "EUR",
            "amount": "2.00",
            "signature": _sign_payment_request(
                signing_key=alice_signing_key,
                tx_id=tx_id,
                from_pid=alice["pid"],
                to_pid=bob["pid"],
                equivalent="EUR",
                amount="2.00",
            ),
        },
        headers=alice["headers"],
    )
    assert resp.status_code == 200
    p2 = resp.json()
    assert p2["status"] == "COMMITTED"

    # Payment 3: Bob -> Alice (USD)
    tx_id = str(uuid.uuid4())
    resp = await client.post(
        "/api/v1/payments",
        json={
            "tx_id": tx_id,
            "to": alice["pid"],
            "equivalent": "USD",
            "amount": "5.00",
            "signature": _sign_payment_request(
                signing_key=bob_signing_key,
                tx_id=tx_id,
                from_pid=bob["pid"],
                to_pid=alice["pid"],
                equivalent="USD",
                amount="5.00",
            ),
        },
        headers=bob["headers"],
    )
    assert resp.status_code == 200
    p3 = resp.json()
    assert p3["status"] == "COMMITTED"

    # Deterministically order created_at for pagination (p2 newer than p1) and from_date=p2.
    p2_dt = datetime.fromisoformat(p2["created_at"])
    await db_session.execute(
        update(Transaction)
        .where(Transaction.tx_id == p1["tx_id"])
        .values(created_at=p2_dt - timedelta(seconds=10))
    )
    await db_session.execute(
        update(Transaction)
        .where(Transaction.tx_id == p3["tx_id"])
        .values(created_at=p2_dt + timedelta(seconds=10))
    )
    await db_session.commit()

    # Alice: sent USD only
    resp = await client.get(
        "/api/v1/payments",
        headers=alice["headers"],
        params={"direction": "sent", "equivalent": "USD"},
    )
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert {i["tx_id"] for i in items} == {p1["tx_id"]}

    # Alice: received USD only
    resp = await client.get(
        "/api/v1/payments",
        headers=alice["headers"],
        params={"direction": "received", "equivalent": "USD"},
    )
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert {i["tx_id"] for i in items} == {p3["tx_id"]}

    # Bob: received EUR only
    resp = await client.get(
        "/api/v1/payments",
        headers=bob["headers"],
        params={"direction": "received", "equivalent": "EUR"},
    )
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert {i["tx_id"] for i in items} == {p2["tx_id"]}

    # Pagination for Alice sent (2 items: p2 newest, then p1)
    resp = await client.get(
        "/api/v1/payments",
        headers=alice["headers"],
        params={"direction": "sent", "per_page": 1, "page": 1},
    )
    assert resp.status_code == 200
    page1 = resp.json()["items"]
    assert len(page1) == 1

    resp = await client.get(
        "/api/v1/payments",
        headers=alice["headers"],
        params={"direction": "sent", "per_page": 1, "page": 2},
    )
    assert resp.status_code == 200
    page2 = resp.json()["items"]
    assert len(page2) == 1

    assert {page1[0]["tx_id"], page2[0]["tx_id"]} == {p1["tx_id"], p2["tx_id"]}

    # from_date filter: should exclude p1 and include p2 for Alice sent
    from_date = datetime.fromisoformat(p2["created_at"]).isoformat()
    resp = await client.get(
        "/api/v1/payments",
        headers=alice["headers"],
        params={"direction": "sent", "from_date": from_date},
    )
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert {i["tx_id"] for i in items} == {p2["tx_id"]}
