"""056 T5604: authenticated users cannot read the directory or run global clearing."""

import pytest

from app.config import settings


@pytest.mark.asyncio
async def test_directory_and_clearing_are_admin_only(
    client, auth_user, auth_headers, admin_headers, monkeypatch
):
    monkeypatch.setattr(settings, "ADMIN_DEV_MODE", False)
    # auth_headers and auth_user register two distinct participants.
    for path in ("", "/search", "/" + auth_user["pid"]):
        url = "/api/v1/participants" + path
        denied = await client.get(url, headers=auth_headers)
        assert (
            denied.status_code == 403 and denied.json()["error"]["code"] == "E006"
        ), denied.text
        response = await client.get(
            url, headers=admin_headers, params={"q": "Test User"}
        )
        assert response.status_code == 200, response.text
        rows = (
            response.json()["items"] if path in ("", "/search") else [response.json()]
        )
        assert auth_user["pid"] in {row["pid"] for row in rows}

    for method, route in (("GET", "cycles"), ("POST", "auto")):
        response = await client.request(
            method,
            "/api/v1/clearing/" + route,
            params={"equivalent": "UAH"},
            headers=auth_user["headers"],
        )
        assert (
            response.status_code == 403 and response.json()["error"]["code"] == "E006"
        ), response.text

    own = await client.get("/api/v1/participants/me", headers=auth_user["headers"])
    assert own.status_code == 200 and own.json()["pid"] == auth_user["pid"]
    assert (
        await client.get("/api/v1/participants/me", headers=admin_headers)
    ).status_code == 401
