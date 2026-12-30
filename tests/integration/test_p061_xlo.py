"""061: XLO v1.3 public fixture -> independent client -> ordinary hub API.

Source: XLO prototypes/fixtures/v1/crypto-vectors.json. The two buyer
signatures were generated with client/src/core/crypto.ts signCanonical.
These are synthetic public test inputs. No XLO installation is required.
"""

import asyncio
import hmac
import json
from base64 import b64decode, b64encode
from decimal import Decimal
from hashlib import sha256

import base58
import httpx
import pytest
from nacl.signing import SigningKey, VerifyKey
from sqlalchemy import select

from app.config import settings
from app.core.payments.service import PaymentService
from app.db.models.equivalent import Equivalent
from app.db.models.participant import Participant
from app.main import app
from tests.conftest import MODE_B, sessionmaker_of
from tests.integration.test_p054_F_router_regressions import _debts, _http_pay, _line

HUB = "hub-ua-main"
BUYER = "7mbebZYkXT18ezkHP1Za8i32CpWzYMMR53cJVWQq7yG6"
SELLER = "G2ZEgWuPqSm2XBhNAWVGKR9u7EtsyaQk7Yhk9fncRUV4"
BUYER_ENTROPY = bytes(range(16, 48))
TX = "xlo:d20261229ab12:2529ee6d:1"
PAYMENTS = "/api/v1/payments"
AUTH = "/api/v1/auth"
AUTHOR_KEY = "WIf/e5Z+zoNx6bln5yPRzM+iq3ufnWHtN8x94umk5bc="
OFFER_SIG = "5eK+R/WqilneT9FNWRC3j6EP0hHaKPqRq0jxdosy/VQdIulMKshOY7SNY1rssAFueqDCxUWyP0PEf5OiV4+zBQ=="
LOGIN_SIG = "O0RKM4s14ffnLZGMZOYza0hcYOECV416TOvil4tIwL0cCF6V3HRv4G7nk+/bBs0tUtz+Ad6uEVyuc5VXkyLcCw=="
PAYMENT_SIG = "eq/rBc4gVWtPePYB8Y3sVGHK+zPY/JAMzKnWS4g3iJRrtMlaH2lC+2tD9v5lIwRgJrdWNVmEUrrvRG+vBKEeAw=="
OFFER = {
    "domain": "xlo-geo-offer-v1",
    "deal_id": "d20261229ab12",
    "listing_entity_id": "lst:makita-01",
    "hub_id": HUB,
    "seller_author_id": "3gnCZLMLXrUBKsmYqLHe6B4Ea7Aaiby7YXsDBkqneKMU",
    "payer_pid": BUYER,
    "payee_pid": SELLER,
    "currency": "UAH",
    "geo_amount": "500",
    "expires_at": 1798653600,
}


def _key(entropy, hub=HUB):
    # RFC 5869, one 32-byte block. Input is BIP39 entropy, not mnemonicToSeed.
    prk = hmac.digest(b"xlo-master-v1", entropy, "sha256")
    info = f"geo-ed25519-v1:{hub}".encode()
    return SigningKey(hmac.digest(prk, info + b"\x01", "sha256"))


def _pid(public):
    return base58.b58encode(sha256(bytes(public)).digest()).decode()


def _canonical(data):
    return json.dumps(
        data, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode()


def _signed(key, data):
    return {
        **data,
        "signature": b64encode(key.sign(_canonical(data)).signature).decode(),
    }


def _purchase(now, attempt=1):
    # The vector supplies the verified listing author, not a key from the QR.
    author = VerifyKey(b64decode(AUTHOR_KEY))
    assert _pid(author) == OFFER["seller_author_id"]
    raw = _canonical(OFFER)
    author.verify(raw, b64decode(OFFER_SIG))
    if now >= OFFER["expires_at"]:
        raise ValueError("expired offer")
    return {
        "to": OFFER["payee_pid"],
        "amount": OFFER["geo_amount"],
        "equivalent": OFFER["currency"],
        "tx_id": f"xlo:{OFFER['deal_id']}:{sha256(raw).hexdigest()[:8]}:{attempt}",
    }


def test_xlo_typescript_vector():
    key = _key(BUYER_ENTROPY)
    assert _pid(key.verify_key) == BUYER
    assert _pid(_key(BUYER_ENTROPY, "hub-ua-other").verify_key) != BUYER
    login = {
        "domain": "geo-auth-v1",
        "challenge": "compatibility-vector-061",
        "hub_id": HUB,
    }
    assert _signed(key, login)["signature"] == LOGIN_SIG
    purchase = _purchase(1798650100)
    assert purchase["tx_id"] == TX
    assert _signed(key, purchase)["signature"] == PAYMENT_SIG
    with pytest.raises(ValueError, match="expired offer"):
        _purchase(OFFER["expires_at"])


async def _login(client, key):
    pid = _pid(key.verify_key)
    result = await client.post(f"{AUTH}/challenge", json={"pid": pid})
    assert result.status_code == 200, result.text
    challenge = result.json()["challenge"]
    proof = _signed(
        key, {"domain": "geo-auth-v1", "hub_id": HUB, "challenge": challenge}
    )
    response = await client.post(
        f"{AUTH}/login",
        json={
            "pid": pid,
            "challenge": challenge,
            "auth_version": 2,
            "signature": proof["signature"],
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["participant"]["pid"] == pid
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def _register(client, db_session, key, name):
    pid = _pid(key.verify_key)
    data = {
        "public_key": b64encode(bytes(key.verify_key)).decode(),
        "display_name": name,
        "type": "person",
        "profile": {},
    }
    registered = await client.post("/api/v1/participants", json=_signed(key, data))
    assert registered.status_code == 201, registered.text
    assert registered.json()["pid"] == pid
    return {
        "id": await db_session.scalar(
            select(Participant.id).where(Participant.pid == pid)
        ),
        "pid": pid,
        "priv": b64encode(bytes(key)).decode(),
        "headers": await _login(client, key),
    }


def _receipt(response, tx_id):
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["status"] == "COMMITTED"
    assert data["tx_id"] == tx_id
    assert data["from"] == BUYER and data["to"] == SELLER
    assert data["equivalent"] == "UAH" and Decimal(data["amount"]) == Decimal("500")


async def _resolve_committed(client, headers, now):
    # Each reader has the signed offer, but neither the outbox nor an attempt hint.
    for number in (1, 2):
        candidate = _purchase(now, number)
        tx = candidate["tx_id"]
        response = await client.get(f"{PAYMENTS}/{tx}", headers=headers)
        assert response.status_code == 200, response.text
        row = response.json()
        if row["status"] != "ABORTED":
            _receipt(response, tx)
            return candidate
        assert row["tx_id"] == tx and row["error"]["code"] == "E007"
        assert row["from"] == BUYER and row["to"] == SELLER
        assert row["equivalent"] == "UAH" and Decimal(row["amount"]) == 500
    pytest.fail("No committed attempt found in the two-attempt scenario")


async def _confirmed_abort(client, headers):
    response = await client.get(f"{PAYMENTS}/{TX}", headers=headers)
    assert response.status_code == 200, response.text
    row = response.json()
    assert row["tx_id"] == TX and row["status"] == "ABORTED"
    assert row["error"]["code"] == "E007"


@MODE_B
@pytest.mark.asyncio
@pytest.mark.parametrize("abort_first", [False, True], ids=["first", "after-abort"])
async def test_xlo_purchase_and_recovery(
    client, db_session, monkeypatch, admin_headers, abort_first
):
    monkeypatch.setattr(settings, "HUB_ID", HUB)
    monkeypatch.setattr(settings, "AUTH_ALLOW_LEGACY_RAW_CHALLENGE", False)
    for code in ("UAH", "HOUR"):
        if not await db_session.scalar(
            select(Equivalent.id).where(Equivalent.code == code)
        ):
            db_session.add(Equivalent(code=code, precision=2))
    await db_session.commit()

    missing = await client.post(f"{AUTH}/challenge", json={"pid": BUYER})
    assert missing.status_code == 404
    assert (
        await db_session.scalar(select(Participant.id).where(Participant.pid == BUYER))
        is None
    )
    buyer = await _register(client, db_session, _key(BUYER_ENTROPY), "Buyer")
    via = await _register(client, db_session, SigningKey.generate(), "Transit")
    seller = await _register(client, db_session, _key(bytes(range(32))), "Seller")
    assert buyer["pid"] == BUYER and seller["pid"] == SELLER
    people = {"B": buyer, "M": via, "S": seller}
    factory = sessionmaker_of(db_session)
    await _line(client, via, buyer, "HOUR", "10.00")
    _, status, body = await _http_pay(client, buyer, via, "HOUR", "3")
    assert status == 200 and body["status"] == "COMMITTED", body
    hours = {"B->M": "3.00"}
    assert await _debts(factory, "HOUR", people) == hours
    attempt = 1
    purchase = _purchase(1798650100)
    signed = {**purchase, "signature": PAYMENT_SIG}
    if not abort_first:
        # Refused before admission. Opening the route permits the same attempt.
        rejected = await client.post(PAYMENTS, headers=buyer["headers"], json=signed)
        assert rejected.status_code == 400, rejected.text
        assert rejected.json()["error"]["code"] == "E001"
        absent = await client.get(f"{PAYMENTS}/{TX}", headers=buyer["headers"])
        assert absent.status_code == 404, absent.text
        assert await _debts(factory, "UAH", people) == {}
        assert await _debts(factory, "HOUR", people) == hours

    await _line(client, via, buyer, "UAH", "1500.00")
    await _line(client, seller, via, "UAH", "1500.00")
    if abort_first:
        # Inject only the binding timeout. The hub persists the terminal outcome.
        async def timeout_at_bind(self, tx_id, *args, **kwargs):
            assert tx_id == TX
            raise asyncio.TimeoutError

        with monkeypatch.context() as fault:
            fault.setattr(PaymentService, "_bind_payment", timeout_at_bind)
            aborted = await client.post(PAYMENTS, headers=buyer["headers"], json=signed)
        assert aborted.status_code == 504, aborted.text
        assert aborted.json()["error"]["code"] == "E007"
        await _confirmed_abort(client, buyer["headers"])
        assert await _debts(factory, "UAH", people) == {}
        assert await _debts(factory, "HOUR", people) == hours
        attempt += 1
        purchase = _purchase(1798650101, attempt)
        assert purchase["tx_id"] == TX.removesuffix(":1") + ":2"
        signed = _signed(_key(BUYER_ENTROPY), purchase)

    # Only the test observes the HTTP status. Recovery has no response or cookies.
    assert (
        await client.get(f"{PAYMENTS}/{purchase['tx_id']}", headers=buyer["headers"])
    ).status_code == 404
    sent = await client.post(PAYMENTS, headers=buyer["headers"], json=signed)
    assert sent.status_code == 200, sent.text
    expected = {"B->M": "500.00", "M->S": "500.00"}
    assert await _debts(factory, "UAH", people) == expected
    assert await _debts(factory, "HOUR", people) == hours
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=client.base_url
    ) as other:
        restored = _key(BUYER_ENTROPY)
        headers = await _login(other, restored)
        recovered = await _resolve_committed(other, headers, 1798650102)
        tx_id = recovered["tx_id"]
        me = await other.get("/api/v1/participants/me", headers=headers)
        assert me.status_code == 200 and me.json()["pid"] == BUYER, me.text
        balances = {
            row["equivalent"]: Decimal(row["net_balance"])
            for row in me.json()["stats"]["per_equivalent"]
        }
        assert balances["UAH"] == -500 and balances["HOUR"] == -3
    seller_receipt = await _resolve_committed(client, seller["headers"], 1798650103)
    assert seller_receipt == recovered == purchase

    # Explicit hub idempotency probe, not an automatic re-send on recovery.
    _receipt(
        await client.post(PAYMENTS, headers=headers, json=_signed(restored, purchase)),
        tx_id,
    )
    changed = _signed(restored, {**purchase, "amount": "501"})
    conflict = await client.post(PAYMENTS, headers=headers, json=changed)
    assert conflict.status_code == 409, conflict.text
    assert await _debts(factory, "UAH", people) == expected

    direct = {
        "to": via["pid"],
        "amount": "12",
        "equivalent": "UAH",
        "tx_id": "standalone-061",
    }
    result = await client.post(
        PAYMENTS, headers=headers, json=_signed(restored, direct)
    )
    assert (
        result.status_code == 200 and result.json()["status"] == "COMMITTED"
    ), result.text
    assert await _debts(factory, "UAH", people) == {"B->M": "512.00", "M->S": "500.00"}
    await _line(client, buyer, seller, "UAH", "1500.00")
    _, status, body = await _http_pay(client, seller, buyer, "UAH", "500")
    assert status == 200 and body["status"] == "COMMITTED", body
    assert await _debts(factory, "UAH", people) == {
        "B->M": "512.00",
        "M->S": "500.00",
        "S->B": "500.00",
    }
    assert await _debts(factory, "HOUR", people) == hours
    cleared = await client.post(
        "/api/v1/clearing/auto", headers=admin_headers, params={"equivalent": "UAH"}
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["cleared_cycles"] == 1
    assert cleared.json()["status"] == "complete"
    assert await _debts(factory, "UAH", people) == {"B->M": "12.00"}
    assert await _debts(factory, "HOUR", people) == hours
