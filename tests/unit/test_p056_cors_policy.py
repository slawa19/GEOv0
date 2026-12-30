"""HTTP CORS contract, including the outer Starlette error path."""

import pytest
from fastapi.testclient import TestClient

from app.api.cors import HubAPI
from app.config import settings
from app.main import app
from app.application import unhandled_exception_handler, request_id_middleware

EXTERNAL = "https://client.example"


def preflight(
    client,
    path,
    method,
    headers="Authorization, Content-Type, X-Request-ID",
    origin=EXTERNAL,
):
    return client.options(
        "/api/v1/" + path,
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": method,
            "Access-Control-Request-Headers": headers,
        },
    )


@pytest.mark.parametrize(
    "path,method",
    [
        ("participants", "POST"),
        ("auth/login", "POST"),
        ("participants/me", "GET"),
        ("participants/me", "PATCH"),
        ("trustlines/id", "DELETE"),
        ("payments/max-flow", "GET"),
        ("integrity/summary", "GET"),
    ],
)
def test_public_preflight_and_bearer_enforcement(path, method):
    client = TestClient(app)
    r = preflight(client, path, method)
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == "*"
    assert "access-control-allow-credentials" not in r.headers
    r = client.request(method, "/api/v1/" + path, headers={"Origin": EXTERNAL})
    assert r.status_code == (422 if method == "POST" else 401)
    assert r.headers["access-control-allow-origin"] == "*"
    assert r.headers["access-control-expose-headers"] == "X-Request-ID"


@pytest.mark.parametrize(
    "path,method",
    [
        ("participants", "GET"),
        ("participants/search", "GET"),
        ("participants/id", "GET"),
        ("admin/participants", "GET"),
        ("simulator/runs", "POST"),
        ("clearing/cycles", "GET"),
    ],
)
def test_private_paths_do_not_grant_cors(path, method):
    client = TestClient(app)
    for r in (
        preflight(client, path, method),
        client.request(method, "/api/v1/" + path, headers={"Origin": EXTERNAL}),
    ):
        assert "access-control-allow-origin" not in r.headers


def test_admin_header_stays_local():
    client = TestClient(app)
    assert (
        preflight(client, "integrity/summary", "GET", "X-Admin-Token").status_code
        == 400
    )
    local = "http://localhost:15173"
    r = preflight(client, "integrity/summary", "GET", "X-Admin-Token", local)
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == local
    assert r.headers["access-control-allow-credentials"] == "true"


def test_origin_list_discovery_and_unhandled_error(monkeypatch):
    monkeypatch.setattr(settings, "CORS_PUBLIC_API_ORIGINS", [EXTERNAL])
    application = HubAPI()
    application.middleware("http")(request_id_middleware)
    application.add_exception_handler(Exception, unhandled_exception_handler)

    @application.get("/api/v1/health")
    async def fail():
        raise RuntimeError("probe")

    client = TestClient(application, raise_server_exceptions=False)
    for origin in [EXTERNAL, "http://localhost:3000"]:
        r = client.get("/api/v1/health", headers={"Origin": origin})
        assert r.status_code == 500
        assert r.json()["error"]["code"] == "E010"
        assert r.headers["access-control-allow-origin"] == origin
        assert "Origin" in r.headers["vary"]
        assert r.headers["access-control-expose-headers"] == "X-Request-ID"
        assert r.headers["x-request-id"] == r.json()["error"]["request_id"]
    other = "https://other.example"
    r = client.get("/api/v1/health", headers={"Origin": other})
    assert "access-control-allow-origin" not in r.headers
    assert (
        preflight(client, "hub-info", "GET", origin=other).headers[
            "access-control-allow-origin"
        ]
        == "*"
    )
