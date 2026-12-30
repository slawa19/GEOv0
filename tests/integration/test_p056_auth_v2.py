"""Hub-bound login and maintenance on the actual PostgreSQL-backed auth flow."""

import asyncio
import base64
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from nacl.signing import SigningKey
from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError

from app.config import settings
from app.core.auth.canonical import canonical_json
from app.core.auth.crypto import get_pid_from_public_key
from app.core.maintenance_jobs import _auth_cleanup_loop
from app.db.models.auth_challenge import AuthChallenge
from app.db.models.participant import Participant
from tests.conftest import MODE_B

AUTH = "/api/v1/auth"
pytestmark = pytest.mark.asyncio


def _sign(key, data):
    return base64.b64encode(key.sign(data).signature).decode()


async def _register(client):
    key = SigningKey.generate()
    public = base64.b64encode(bytes(key.verify_key)).decode()
    pid = get_pid_from_public_key(public)
    unknown = await client.post(f"{AUTH}/challenge", json={"pid": pid})
    assert unknown.status_code == 404
    data = {"public_key": public, "display_name": "First login", "type": "person", "profile": {}}
    data["signature"] = _sign(key, canonical_json(data))
    registered = await client.post("/api/v1/participants", json=data)
    assert registered.status_code == 201 and registered.json()["pid"] == pid
    return key, pid


async def _challenge(client, pid):
    response = await client.post(f"{AUTH}/challenge", json={"pid": pid})
    assert response.status_code == 200
    return response.json()["challenge"]


def _login(key, pid, challenge, *, hub=None, domain="geo-auth-v1"):
    message = canonical_json({"domain": domain, "hub_id": hub or settings.HUB_ID, "challenge": challenge})
    return {"pid": pid, "challenge": challenge, "signature": _sign(key, message), "auth_version": 2}


async def _denied(client, data, status, code, action="login"):
    response = await client.post(f"{AUTH}/{action}", json=data)
    assert response.status_code == status
    assert response.json()["error"]["code"] == code


async def test_v2_checks_hub_and_domain_without_consuming_challenge(client, monkeypatch):
    monkeypatch.setattr(settings, "AUTH_ALLOW_LEGACY_RAW_CHALLENGE", False)
    key, pid = await _register(client)
    ch = await _challenge(client, pid)
    data = _login(key, pid, ch)
    legacy = {"pid": pid, "challenge": ch, "signature": _sign(key, ch.encode())}
    await _denied(client, legacy, 400, "E009")
    await _denied(client, dict(legacy, auth_version=1), 400, "E009")
    await _denied(client, dict(data, challenge=ch[:-1]), 400, "E009")
    for version in ("2", True, 2.0, None, 3):
        response = await client.post(f"{AUTH}/login", json=dict(data, auth_version=version))
        assert response.status_code == 422
    for bad in (_login(key, pid, ch, hub="other-hub"), _login(key, pid, ch, domain="other"),
                dict(data, pid="unknown"), dict(legacy, auth_version=2)):
        await _denied(client, bad, 401, "E005")
    result = await client.post(f"{AUTH}/login", json=data)
    assert result.status_code == 200 and result.json()["participant"]["pid"] == pid
    await _denied(client, data, 401, "E005")
    monkeypatch.setattr(settings, "AUTH_ALLOW_LEGACY_RAW_CHALLENGE", True)
    ch = await _challenge(client, pid)
    data = dict(legacy, challenge=ch, signature=_sign(key, ch.encode()))
    await _denied(client, dict(data, auth_version=2), 401, "E005")
    assert (await client.post(f"{AUTH}/login", json=data)).status_code == 200


@pytest.mark.parametrize("status", ["suspended", "left", "deleted"])
async def test_inactive_login_and_refresh_are_denied_before_claim(client, db_session, status):
    key, pid = await _register(client)
    first = _login(key, pid, await _challenge(client, pid))
    tokens = (await client.post(f"{AUTH}/login", json=first)).json()
    second = _login(key, pid, await _challenge(client, pid))
    refresh = {"refresh_token": tokens["refresh_token"]}

    async def transition(action):
        resp = await client.post(f"/api/v1/admin/participants/{pid}/{action}",
                                 headers={"X-Admin-Token": settings.ADMIN_TOKEN}, json={"reason": "auth test"})
        assert resp.status_code == 200

    if status == "suspended":
        await transition("freeze")
    else:
        await db_session.execute(update(Participant).where(Participant.pid == pid).values(status=status))
        await db_session.commit()
    await _denied(client, second, 403, "E006")
    await _denied(client, refresh, 403, "E006", "refresh")
    response = await client.patch("/api/v1/participants/me", json={"display_name": "Refused"},
                                  headers={"Authorization": f"Bearer {tokens['access_token']}"})
    assert response.status_code == 403
    if status == "suspended":
        await transition("unfreeze")
        assert (await client.post(f"{AUTH}/login", json=second)).status_code == 200
        assert (await client.post(f"{AUTH}/refresh", json=refresh)).status_code == 200


async def test_expiry_is_rechecked_at_the_update(client, db_session, monkeypatch):
    key, pid = await _register(client)
    data = _login(key, pid, await _challenge(client, pid))
    execute = db_session.execute
    claims = []

    async def expire_between_read_and_claim(statement, *args, **kwargs):
        if statement.is_update and statement.table.name == AuthChallenge.__tablename__:
            claims.append(statement)
            await execute(update(AuthChallenge).where(AuthChallenge.pid == pid).values(
                expires_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
        return await execute(statement, *args, **kwargs)

    monkeypatch.setattr(db_session, "execute", expire_between_read_and_claim)
    await _denied(client, data, 401, "E005")
    assert len(claims) == 1 and await db_session.scalar(
        select(AuthChallenge.used).where(AuthChallenge.pid == pid)) is False


@MODE_B
async def test_cleanup_rolls_back_errors_then_expires_only_old_rows(client, db_session, monkeypatch):
    key, pid = await _register(client)
    old = await _challenge(client, pid)
    await db_session.execute(update(AuthChallenge).where(AuthChallenge.challenge == old).values(
        expires_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
    await db_session.commit()
    live = await _challenge(client, pid)
    await _denied(client, _login(key, pid, old), 401, "E005")

    async def stored():
        async with db_session.info["geo_committed_database"].sessionmaker() as session:
            return set(await session.scalars(select(AuthChallenge.challenge).where(AuthChallenge.pid == pid)))

    assert await stored() == {old, live}
    stop = asyncio.Event()
    app = SimpleNamespace(state=SimpleNamespace(_bg_stop_event=stop, background_jobs={}))
    real_execute = type(db_session).execute
    passes = []

    async def fail_after_delete(session, statement, *args, **kwargs):
        result = await real_execute(session, statement, *args, **kwargs)
        if statement.is_delete and not passes:
            raise SQLAlchemyError("cleanup fault")
        return result

    async def advance(wait, *, timeout):
        wait.close()
        assert timeout == 3600
        passes.append(app.state.background_jobs["auth_cleanup"]["status"])
        if len(passes) == 1:
            assert await stored() == {old, live}
            raise TimeoutError
        stop.set()

    with monkeypatch.context() as patch:
        patch.setattr(type(db_session), "execute", fail_after_delete)
        patch.setattr("app.core.maintenance_jobs.asyncio", SimpleNamespace(wait_for=advance))
        await _auth_cleanup_loop(app)
    assert passes == ["failed", "running"]
    assert await stored() == {live}
    assert (await client.post(f"{AUTH}/login", json=_login(key, pid, live))).status_code == 200
