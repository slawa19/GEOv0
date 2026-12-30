"""056 discovery through the actual startup boundary and the HTTP API."""

import base64
import json
from unittest.mock import AsyncMock

import httpx
import pytest
from nacl.signing import SigningKey

import app.application as main
from app.main import app as development_app
from app.config import settings
from app.core import hub
from app.core.auth.canonical import canonical_json
from app.db.models.equivalent import Equivalent


@pytest.fixture(autouse=True)
def isolated_lifespan(monkeypatch):
    # Keep database recovery and scheduled jobs out of the per-test transaction.
    monkeypatch.setattr(main, "_start_configured_background_tasks", lambda app: None)
    monkeypatch.setattr(
        "app.core.simulator.storage.reconcile_stale_runs", AsyncMock(return_value=0)
    )
    monkeypatch.setattr(development_app.state, "hub_descriptor", None, raising=False)
    monkeypatch.setattr(settings, "REDIS_ENABLED", False)
    monkeypatch.setattr(settings, "HUB_DESCRIPTOR_PATH", None)
    monkeypatch.setattr(settings, "HUB_ROOT_PUBKEY_B64", None)
    monkeypatch.setattr(settings, "HUB_ID", "hub-test")
    monkeypatch.setattr(settings, "HUB_DISPLAY_NAME", "Local hub")
    monkeypatch.setattr(settings, "HUB_LEDGER_EPOCH", 2)
    monkeypatch.setattr(settings, "AUTH_ALLOW_LEGACY_RAW_CHALLENGE", True)
    monkeypatch.setattr(hub, "time", lambda: 1000)


@pytest.fixture
def issue_descriptor(tmp_path, monkeypatch):
    key = SigningKey.generate()
    path = tmp_path / "hub.json"
    monkeypatch.setattr(settings, "ENV", "prod")
    monkeypatch.setattr(settings, "AUTH_ALLOW_LEGACY_RAW_CHALLENGE", False)
    monkeypatch.setattr(settings, "HUB_DESCRIPTOR_PATH", str(path))
    monkeypatch.setattr(
        settings,
        "HUB_ROOT_PUBKEY_B64",
        base64.b64encode(bytes(key.verify_key)).decode(),
    )

    def issue(**updates):
        descriptor = {
            "domain": "geo-hub-descriptor-v1",
            "hub_id": "hub-test",
            "revision": 3,
            "ledger_epoch": 2,
            "api_endpoints": ["https://one.example", "https://two.example"],
            "issued_at": 1300,
            "expires_at": 2000,
            **updates,
        }
        sig = key.sign(canonical_json(descriptor)).signature
        signed = {
            "descriptor": descriptor,
            "root_sig_b64": base64.b64encode(sig).decode(),
        }
        path.write_text(json.dumps(signed), encoding="utf-8")
        return signed

    return issue


@pytest.mark.asyncio
async def test_public_discovery_reads_active_codes_each_time(client, db_session):
    first = Equivalent(code="BBB", precision=2)
    second = Equivalent(code="AAA", precision=2)
    db_session.add_all([first, second])
    await db_session.flush()
    async with main.lifespan(development_app):
        response = await client.get("/api/v1/hub-info")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.json() == {
            "hub_id": "hub-test",
            "display_name": "Local hub",
            "ledger_epoch": 2,
            "api_version": "1",
            "active_equivalents": ["AAA", "BBB"],
            "hub_descriptor": None,
            "auth_v2_required": False,
        }
        second.is_active = False
        await db_session.flush()
        assert (await client.get("/api/v1/hub-info")).json()["active_equivalents"] == [
            "BBB"
        ]


@pytest.mark.asyncio
async def test_discovery_rejects_db_failure(client, db_session, monkeypatch):
    failed = AsyncMock(side_effect=RuntimeError("database offline"))
    monkeypatch.setattr(db_session, "scalars", failed)
    async with (
        main.lifespan(development_app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=development_app, raise_app_exceptions=False),
            base_url="http://test",
        ) as http,
    ):
        response = await http.get("/api/v1/hub-info")
        failed.assert_awaited_once()
        assert response.status_code == 500
        assert response.json()["error"]["code"] == "E010"


@pytest.mark.asyncio
async def test_signed_discovery_changes_only_on_restart(client, issue_descriptor):
    first = issue_descriptor()
    async with main.lifespan(development_app):
        second = issue_descriptor(revision=4)
        response = await client.get("/api/v1/hub-info")
        assert response.status_code == 200
        assert response.json()["hub_descriptor"] == first
        assert response.json()["auth_v2_required"] is True
    async with main.lifespan(development_app):
        assert (await client.get("/api/v1/hub-info")).json()["hub_descriptor"] == second


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "env, key, path",
    [
        ("prod", None, None),
        ("staging", None, "hub.json"),
        ("prod", "key", None),
        ("dev", None, "hub.json"),
        ("test", "key", None),
    ],
)
async def test_missing_descriptor_configuration(monkeypatch, env, key, path):
    monkeypatch.setattr(settings, "ENV", env)
    monkeypatch.setattr(settings, "HUB_ROOT_PUBKEY_B64", key)
    monkeypatch.setattr(settings, "HUB_DESCRIPTOR_PATH", path)
    with pytest.raises(RuntimeError, match="Configure both"):
        async with main.lifespan(development_app):
            pytest.fail("missing descriptor configuration accepted")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "updates",
    [
        {"domain": "geo-auth-v1"},
        {"hub_id": "wrong-hub"},
        {"ledger_epoch": 3},
        {"issued_at": 1301},
        {"issued_at": 900, "expires_at": 1000},
        {"api_endpoints": ["https://one.example", "https://one.example:8443"]},
        {"api_endpoints": ["https://one.example", "https://127.0.0.1"]},
        {"api_endpoints": ["https://one.example", "http://two.example"]},
    ],
)
async def test_invalid_signed_descriptor_prevents_startup(issue_descriptor, updates):
    issue_descriptor(**updates)
    with pytest.raises(RuntimeError, match="hub|Hub"):
        async with main.lifespan(development_app):
            pytest.fail("invalid descriptor accepted")


@pytest.mark.asyncio
async def test_invalid_signature_refuses_without_disclosing_configuration(
    issue_descriptor, monkeypatch
):
    issue_descriptor()
    wrong_key = base64.b64encode(bytes(SigningKey.generate().verify_key)).decode()
    monkeypatch.setattr(settings, "HUB_ROOT_PUBKEY_B64", wrong_key)
    with pytest.raises(RuntimeError, match="verify") as error:
        async with main.lifespan(development_app):
            pytest.fail("incorrect signature accepted")
    assert wrong_key not in str(error.value)
    assert settings.HUB_DESCRIPTOR_PATH not in str(error.value)
