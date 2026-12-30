from __future__ import annotations

import hashlib
import hmac
from collections import defaultdict
from datetime import datetime, timezone
from ipaddress import ip_network

import pytest
from httpx import AsyncClient
from starlette.requests import Request

from app.api import deps
from app.config import settings
from app.main import app


class _RedisCounter:
    """Async Redis command fake; records the exact INCR and EXPIRE arguments."""

    def __init__(self) -> None:
        self.counts: defaultdict[str, int] = defaultdict(int)
        self.expirations: list[tuple[str, int]] = []

    async def incr(self, key: str) -> int:
        self.counts[key] += 1
        return self.counts[key]

    async def expire(self, key: str, seconds: int) -> None:
        self.expirations.append((key, seconds))


@pytest.fixture
def limiter(monkeypatch: pytest.MonkeyPatch):
    clock = {
        "wall": datetime(2026, 12, 30, 12, tzinfo=timezone.utc).timestamp(),
        "monotonic": 600.0,
    }
    deps._rate_limit_counters.clear()
    monkeypatch.setattr(deps, "_rate_limit_last_cleanup_bucket", None)
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "RATE_LIMIT_WINDOW_SECONDS", 10)
    monkeypatch.setattr(settings, "RATE_LIMIT_REQUESTS_PER_WINDOW", 2)
    monkeypatch.setattr(settings, "JWT_SECRET", "p058-independent-rate-key-test-secret")
    monkeypatch.setitem(settings.__dict__, "PRIVACY_REDACT_CLIENT_IP", True)
    monkeypatch.setitem(settings.__dict__, "TRUSTED_PROXY_IPS", [])
    monkeypatch.setattr(deps.time, "time", lambda: clock["wall"])
    monkeypatch.setattr(deps.time, "monotonic", lambda: clock["monotonic"])
    monkeypatch.setattr(app.state, "redis", None, raising=False)
    yield clock
    deps._rate_limit_counters.clear()


def _expected_identity(ip: str, date: str = "2026-12-30") -> str:
    salt = hmac.new(
        settings.JWT_SECRET.encode(),
        ("geo-rl-salt-v1:" + date).encode(),
        hashlib.sha256,
    ).digest()
    return hmac.new(salt, ip.encode(), hashlib.sha256).digest()[:16].hex()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "backend", ["memory", "redis-command-fake", "redis-unavailable-memory"]
)
async def test_private_rate_keys_and_http_429(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, limiter, backend: str
) -> None:
    redis = _RedisCounter()
    redis_enabled = backend == "redis-command-fake"
    monkeypatch.setattr(settings, "REDIS_ENABLED", backend != "memory")
    monkeypatch.setattr(app.state, "redis", redis if redis_enabled else None)

    responses = [
        await client.get(
            "/api/v1/healthz", headers={"X-Forwarded-For": f"198.51.100.{index}"}
        )
        for index in range(3)
    ]

    assert [response.status_code for response in responses] == [200, 200, 429]
    limited = responses[-1]
    assert limited.json() == {
        "error": {
            "code": "E009",
            "message": "Too many requests",
            "details": {"window_seconds": 10, "limit": 2},
            "request_id": limited.headers["X-Request-ID"],
        }
    }
    identity = _expected_identity("127.0.0.1")
    if redis_enabled:
        key = f"rl:{identity}:{int(limiter['wall'] // 10)}"
        assert dict(redis.counts) == {key: 3}
        assert redis.expirations == [(key, 11)]
        assert deps._rate_limit_counters == {}
    else:
        assert deps._rate_limit_counters == {(60, identity): 3}


@pytest.mark.asyncio
@pytest.mark.parametrize("redis_enabled", [False, True])
@pytest.mark.parametrize("private", [False, True])
async def test_trusted_forwarded_clients_keep_separate_limits(
    client: AsyncClient, monkeypatch, limiter, redis_enabled, private
):
    redis = _RedisCounter()
    monkeypatch.setattr(settings, "REDIS_ENABLED", redis_enabled)
    monkeypatch.setattr(settings, "PRIVACY_REDACT_CLIENT_IP", private)
    monkeypatch.setattr(settings, "TRUSTED_PROXY_IPS", [ip_network("127.0.0.1/32")])
    monkeypatch.setattr(app.state, "redis", redis if redis_enabled else None)
    responses = [
        await client.get("/api/v1/healthz", headers={"X-Forwarded-For": address})
        for address in [
            "198.51.100.1",
            "::ffff:198.51.100.1",
            "198.51.100.1",
            "198.51.100.2",
        ]
    ]
    assert [response.status_code for response in responses] == [200, 200, 429, 200]
    identities = {
        _expected_identity(address) if private else address
        for address in ["198.51.100.1", "198.51.100.2"]
    }
    actual = (
        {key.split(":")[1] for key in redis.counts}
        if redis_enabled
        else {identity for _, identity in deps._rate_limit_counters}
    )
    assert actual == identities


@pytest.mark.asyncio
@pytest.mark.parametrize("redis_enabled", [False, True])
async def test_daily_utc_rotation_and_window_reset(
    client: AsyncClient, monkeypatch, limiter, redis_enabled
):
    redis = _RedisCounter()
    monkeypatch.setattr(settings, "REDIS_ENABLED", redis_enabled)
    monkeypatch.setattr(app.state, "redis", redis if redis_enabled else None)
    limiter["wall"] = datetime(
        2026, 12, 30, 23, 59, 59, tzinfo=timezone.utc
    ).timestamp()
    assert (await client.get("/api/v1/healthz")).status_code == 200
    limiter["wall"] += 1
    assert (await client.get("/api/v1/healthz")).status_code == 200
    expected = {
        _expected_identity("127.0.0.1", date) for date in ["2026-12-30", "2026-12-31"]
    }
    actual = (
        {key.split(":")[1] for key in redis.counts}
        if redis_enabled
        else {identity for _, identity in deps._rate_limit_counters}
    )
    assert actual == expected
    assert (await client.get("/api/v1/healthz")).status_code == 200
    assert (await client.get("/api/v1/healthz")).status_code == 429
    limiter["wall"] += 10
    limiter["monotonic"] += 10
    assert (await client.get("/api/v1/healthz")).status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("redis_enabled", [False, True])
@pytest.mark.parametrize("bypass", ["disabled", "exempt"])
async def test_disabled_and_exempt_requests_do_not_create_rate_keys(
    monkeypatch, limiter, redis_enabled, bypass
):
    redis = _RedisCounter()
    monkeypatch.setattr(settings, "REDIS_ENABLED", redis_enabled)
    monkeypatch.setattr(app.state, "redis", redis if redis_enabled else None)
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", bypass != "disabled")
    path = (
        "/api/v1/simulator/session/ensure" if bypass == "exempt" else "/api/v1/healthz"
    )
    request = Request(
        {
            "type": "http",
            "path": path,
            "headers": [],
            "client": ("127.0.0.1", 12345),
            "app": app,
        }
    )
    await deps.rate_limit(request)
    assert not redis.counts
    assert not deps._rate_limit_counters
