"""056 T5604: registration signs effective type and only the supplied name."""

import base64

import pytest
from nacl.signing import SigningKey

from app.core.auth.canonical import canonical_json
from app.core.auth.crypto import get_pid_from_public_key
from app.core.participants.service import ParticipantService


def _signed(**fields):
    key = SigningKey.generate()
    public = base64.b64encode(bytes(key.verify_key)).decode()
    payload = {"public_key": public, "type": "person", **fields}
    signature = base64.b64encode(key.sign(canonical_json(payload)).signature).decode()
    return {"public_key": public, "signature": signature, **fields}


@pytest.mark.asyncio
async def test_omitted_name_and_type_use_the_signed_default_person(client):
    registration = _signed()
    url = "/api/v1/participants"
    pid = get_pid_from_public_key(registration["public_key"])
    changed = await client.post(
        url, json={**registration, "display_name": "Not signed"}
    )
    assert changed.status_code == 400, changed.text
    response = await client.post(url, json=registration)
    assert response.status_code == 201, response.text
    assert response.json()["display_name"] == f"user-{pid[:6]}"
    assert response.json()["type"] == "person"
    assert (await client.post(url, json=registration)).status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fields",
    [
        {"type": "hub", "display_name": "Hub"},
        {"display_name": None},
        {"display_name": ""},
        {"display_name": "x" * 256},
    ],
)
async def test_reject_invalid_public_registration(client, fields):
    response = await client.post("/api/v1/participants", json=_signed(**fields))
    assert response.status_code == 422, response.text


@pytest.mark.asyncio
async def test_trusted_hub_remains_readable(client, db_session, admin_headers):
    public = _signed()["public_key"]
    pid = get_pid_from_public_key(public)
    await ParticipantService(db_session).insert_participant(
        pid=pid,
        display_name="Internal hub",
        public_key=public,
        type="hub",
        profile=None,
    )
    await db_session.commit()
    response = await client.get(f"/api/v1/participants/{pid}", headers=admin_headers)
    assert response.status_code == 200, response.text
    assert response.json()["type"] == "hub"
