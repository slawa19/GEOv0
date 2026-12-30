"""058: private audit metadata and correlated auth outcomes on real HTTP paths."""

import logging

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.api.v1 import auth
from app.config import settings
from app.db.models.audit_log import AuditLog
from app.main import app
from tests.integration.test_p056_auth_v2 import _challenge, _login, _register

RID = "p058-auth-request"
DEVICE = "p058-private-device"
UA = "p058-private-user-agent"
HEADERS = {"X-Request-ID": RID, "User-Agent": UA}
BODY = {
    "pid": "p058-participant",
    "challenge": "p058-private-challenge",
    "signature": "p058-private-signature",
    "device_info": {"platform": DEVICE},
}
TOKENS = {
    "access_token": "p058-private-access",
    "refresh_token": "p058-private-refresh",
    "expires_in": 300,
    "participant": {"pid": BODY["pid"], "display_name": "Tester", "status": "active"},
}
pytestmark = pytest.mark.asyncio


def _configure(monkeypatch, caplog, redacted):
    monkeypatch.setattr(settings, "PRIVACY_REDACT_CLIENT_IP", redacted)
    caplog.set_level(logging.INFO, logger=auth.__name__)


def _assert_log(caplog, endpoint, outcome):
    records = [
        r
        for r in caplog.records
        if r.name == auth.__name__ and r.getMessage().startswith(f"auth.{endpoint} ")
    ]
    assert any(f"auth.{endpoint} {outcome}" in r.getMessage() for r in records)
    for record in records:
        rendered = logging.Formatter().format(record)
        assert RID in rendered
        for private in (
            "127.0.0.1",
            DEVICE,
            UA,
            BODY["signature"],
            BODY["challenge"],
            TOKENS["access_token"],
            TOKENS["refresh_token"],
            "ip=",
            "device=",
        ):
            assert private not in rendered


async def _rows(db):
    return (await db.scalars(select(AuditLog).where(AuditLog.request_id == RID))).all()


@pytest.mark.parametrize("redacted", [True, False])
async def test_real_login_refresh_and_rejections_keep_private_audit_and_correlated_logs(
    client,
    db_session,
    monkeypatch,
    caplog,
    redacted,
):
    _configure(monkeypatch, caplog, redacted)
    key, pid = await _register(client)
    body = _login(key, pid, await _challenge(client, pid))
    body["device_info"] = {"platform": DEVICE}
    response = await client.post("/api/v1/auth/login", json=body, headers=HEADERS)
    assert response.status_code == 200, response.text
    tokens = response.json()
    assert response.headers["X-Request-ID"] == RID
    response = await client.post("/api/v1/auth/login", json=body, headers=HEADERS)
    assert response.status_code == 401, response.text
    refresh = {"refresh_token": tokens["refresh_token"]}
    response = await client.post("/api/v1/auth/refresh", json=refresh, headers=HEADERS)
    assert response.status_code == 200, response.text
    assert response.json()["refresh_token"] != tokens["refresh_token"]
    response = await client.post("/api/v1/auth/refresh", json=refresh, headers=HEADERS)
    assert response.status_code == 401, response.text
    assert response.json()["error"]["request_id"] == RID
    (saved,) = await _rows(db_session)
    assert saved.action == "auth.login" and saved.object_id == pid
    assert saved.ip_address == (None if redacted else "127.0.0.1")
    assert saved.user_agent == (None if redacted else UA)
    assert not saved.after_state or "device_info" not in saved.after_state
    for endpoint in ("login", "refresh"):
        for outcome in ("success", "failed"):
            _assert_log(caplog, endpoint, outcome)
    rendered = "\n".join(logging.Formatter().format(r) for r in caplog.records)
    for private in (
        tokens["access_token"],
        tokens["refresh_token"],
        body["signature"],
        body["challenge"],
    ):
        assert private not in rendered


@pytest.mark.parametrize("redacted", [True, False])
@pytest.mark.parametrize("endpoint", ["login", "refresh"])
async def test_auth_crash_messages_do_not_copy_private_request_fields(
    client,
    db_session,
    monkeypatch,
    caplog,
    redacted,
    endpoint,
):
    _configure(monkeypatch, caplog, redacted)

    async def fail(self, *args, **kwargs):
        raise RuntimeError("Authentication service unavailable")

    monkeypatch.setattr(
        auth.AuthService, "login" if endpoint == "login" else "refresh_tokens", fail
    )
    body = BODY if endpoint == "login" else {"refresh_token": TOKENS["refresh_token"]}
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
    ) as http:
        response = await http.post(
            f"/api/v1/auth/{endpoint}", json=body, headers=HEADERS
        )
    assert response.status_code == 500, response.text
    assert response.json()["error"]["request_id"] == RID
    _assert_log(caplog, endpoint, "crashed")
    assert await _rows(db_session) == []


@pytest.mark.parametrize("redacted", [True, False])
async def test_login_audit_failure_keeps_tokens_and_correlated_outcome(
    client,
    db_session,
    monkeypatch,
    caplog,
    redacted,
):
    _configure(monkeypatch, caplog, redacted)

    async def issue_tokens(self, *args, **kwargs):
        return TOKENS

    async def fail_commit():
        raise RuntimeError("Audit storage unavailable")

    monkeypatch.setattr(auth.AuthService, "login", issue_tokens)
    monkeypatch.setattr(db_session, "commit", fail_commit)
    response = await client.post("/api/v1/auth/login", json=BODY, headers=HEADERS)
    assert response.status_code == 200, response.text
    assert response.json()["refresh_token"] == TOKENS["refresh_token"]
    _assert_log(caplog, "login", "success")
    _assert_log(caplog, "login", "audit_failed")
    assert await _rows(db_session) == []
