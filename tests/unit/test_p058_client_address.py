from __future__ import annotations

from ipaddress import ip_network

import pytest
from pydantic import ValidationError
from starlette.requests import Request

from app.api import deps
from app.config import Settings, settings


def _request(peer: str | None, forwarded: str | None = None) -> Request:
    headers = [] if forwarded is None else [(b"x-forwarded-for", forwarded.encode())]
    return Request(
        {
            "type": "http",
            "client": None if peer is None else (peer, 12345),
            "headers": headers,
        }
    )


@pytest.mark.parametrize(
    ("peer", "trusted", "forwarded", "expected"),
    [
        (None, ["10.0.0.0/8"], "198.51.100.1", "unknown"),
        ("testclient", [], "198.51.100.1", "testclient"),
        ("198.51.100.2", [], "198.51.100.1", "198.51.100.2"),
        ("::ffff:198.51.100.2", [], None, "198.51.100.2"),
        ("2001:db8::2", [], "198.51.100.1", "2001:db8::2"),
        ("10.0.0.2", ["10.0.0.0/8"], None, "10.0.0.2"),
        ("10.0.0.2", ["10.0.0.0/8"], "198.51.100.1", "198.51.100.1"),
        (
            "::ffff:10.0.0.2",
            ["10.0.0.0/8"],
            "::ffff:198.51.100.1, ::ffff:10.0.0.3",
            "198.51.100.1",
        ),
        (
            "10.0.0.2",
            ["10.0.0.0/8"],
            "203.0.113.99, 198.51.100.1, 10.0.0.3",
            "198.51.100.1",
        ),
        ("10.0.0.2", ["10.0.0.0/8"], "10.0.0.4, 10.0.0.3", "10.0.0.4"),
        ("10.0.0.2", ["10.0.0.0/8"], "198.51.100.1, invalid, 10.0.0.3", "10.0.0.3"),
        ("10.0.0.2", ["10.0.0.0/8"], "198.51.100.1, invalid", "10.0.0.2"),
        (
            "2001:db8::2",
            ["2001:db8::/32"],
            "198.51.100.1, 2001:db8::3",
            "198.51.100.1",
        ),
    ],
)
def test_resolve_client_ip(peer, trusted, forwarded, expected, monkeypatch) -> None:
    monkeypatch.setattr(
        settings, "TRUSTED_PROXY_IPS", [ip_network(value) for value in trusted]
    )
    assert deps.resolve_client_ip(_request(peer, forwarded)) == expected


def test_repeated_forwarding_headers_form_one_ordered_chain(monkeypatch) -> None:
    monkeypatch.setattr(settings, "TRUSTED_PROXY_IPS", [ip_network("10.0.0.0/8")])
    request = _request("10.0.0.2")
    request.scope["headers"] = [
        (b"x-forwarded-for", b"198.51.100.1"),
        (b"x-forwarded-for", b"10.0.0.3"),
    ]
    assert deps.resolve_client_ip(request) == "198.51.100.1"


@pytest.fixture
def settings_kwargs(monkeypatch):
    for name in (
        "ENVIRONMENT",
        "PRIVACY_REDACT_CLIENT_IP",
        "TRUSTED_PROXY_IPS",
        "DEBUG",
    ):
        monkeypatch.delenv(name, raising=False)
    return {
        "_env_file": None,
        "HUB_ID": "privacy-settings-test",
        "JWT_SECRET": "jwt-7f12a6c90de34b58a1c772dc3405f011",
        "ADMIN_TOKEN": "admin-92cbe2405db74a09baf03a9086e110d8",
        "SIMULATOR_SESSION_SECRET": "session-287be5604a1f45fd889014d0016a5c71",
        "SIMULATOR_CSRF_ORIGIN_ALLOWLIST": "https://simulator.example.com",
    }


@pytest.mark.parametrize(
    ("env", "override"),
    [
        ("dev", None),
        ("test", None),
        ("staging", None),
        ("prod", None),
        ("dev", True),
        ("prod", False),
    ],
)
def test_privacy_defaults_and_explicit_overrides(
    settings_kwargs, env, override
) -> None:
    configured = Settings(ENV=env, PRIVACY_REDACT_CLIENT_IP=override, **settings_kwargs)
    expected = env in {"staging", "prod"} if override is None else override
    assert configured.PRIVACY_REDACT_CLIENT_IP is expected
    assert configured.TRUSTED_PROXY_IPS == []


def test_compose_empty_proxy_list_ignores_forwarding(settings_kwargs, monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "")
    assert Settings(ENV="prod", **settings_kwargs).TRUSTED_PROXY_IPS == []


def test_trusted_proxy_csv_from_environment_and_privacy_override(
    settings_kwargs, monkeypatch
):
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "10.0.0.2, 10.2.0.0/16, 2001:db8::/32")
    monkeypatch.setenv("PRIVACY_REDACT_CLIENT_IP", "false")
    configured = Settings(ENV="prod", **settings_kwargs)
    assert [str(network) for network in configured.TRUSTED_PROXY_IPS] == [
        "10.0.0.2/32",
        "10.2.0.0/16",
        "2001:db8::/32",
    ]
    assert configured.PRIVACY_REDACT_CLIENT_IP is False


@pytest.mark.parametrize(
    "value",
    ["*", "proxy.example", "10.0.0.0/99", "0.0.0.0/0", "::/0", "::ffff:0.0.0.0/96"],
)
def test_trusted_proxies_require_ip_or_cidr(settings_kwargs, value):
    with pytest.raises(ValidationError, match="TRUSTED_PROXY_IPS"):
        Settings(ENV="test", TRUSTED_PROXY_IPS=value, **settings_kwargs)


def test_mapped_ipv6_proxy_configuration_matches_normalized_peer(
    settings_kwargs, monkeypatch
):
    configured = Settings(
        ENV="test", TRUSTED_PROXY_IPS="::ffff:10.0.0.0/104", **settings_kwargs
    )
    assert [str(network) for network in configured.TRUSTED_PROXY_IPS] == ["10.0.0.0/8"]
    monkeypatch.setattr(settings, "TRUSTED_PROXY_IPS", configured.TRUSTED_PROXY_IPS)
    assert (
        deps.resolve_client_ip(_request("::ffff:10.0.0.2", "198.51.100.1"))
        == "198.51.100.1"
    )
