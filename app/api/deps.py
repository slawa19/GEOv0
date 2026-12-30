import asyncio
import hashlib
import hmac
import re
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from ipaddress import IPv6Address, ip_address
from typing import AsyncGenerator, Literal, Optional

from fastapi import Depends, Header, Request
from app.utils.exceptions import (
    TooManyRequestsException,
    UnauthorizedException,
    ForbiddenException,
    GeoException,
)
from app.utils.error_codes import ErrorCode
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.db.session import get_db_session
from app.utils.security import decode_token
from app.db.models.participant import Participant
from app.config import canonicalize_http_origin, settings

reusable_oauth2 = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")
optional_oauth2 = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login", auto_error=False)


def _admin_token_matches(candidate: str) -> bool:
    return secrets.compare_digest(
        candidate.encode("utf-8"),
        settings.ADMIN_TOKEN.encode("utf-8"),
    )


_rate_limit_lock = asyncio.Lock()
_rate_limit_counters: dict[tuple[int, str], int] = {}
_RATE_LIMIT_MAX_ENTRIES = 10_000
_rate_limit_last_cleanup_bucket: int | None = None


# Paths that are explicitly exempt from rate-limiting.
# /session/ensure is called on every page reload by anonymous visitors; applying
# the standard rate-limit would cause false 429s for normal browsing behaviour.
_RATE_LIMIT_EXEMPT_PATHS: frozenset[str] = frozenset(
    {
        "/api/v1/simulator/session/ensure",
    }
)


def resolve_client_ip(request: Request) -> str:
    """Resolve the first untrusted address, walking from the actual socket peer."""
    peer = (request.client.host if request.client else None) or "unknown"

    def normalized(address: str):
        parsed = ip_address(address.strip())
        if isinstance(parsed, IPv6Address) and parsed.ipv4_mapped is not None:
            return parsed.ipv4_mapped
        return parsed

    try:
        current = normalized(peer)
    except ValueError:
        # Non-IP transports (including test clients) are untrusted peers.
        return peer

    trusted = settings.TRUSTED_PROXY_IPS
    forwarded = ",".join(request.headers.getlist("x-forwarded-for"))
    for hop in reversed(forwarded.split(",")):
        if not any(current in network for network in trusted):
            break
        try:
            current = normalized(hop)
        except ValueError:
            break
    return str(current)


def _rate_limit_identity(client_ip: str) -> str:
    if not settings.PRIVACY_REDACT_CLIENT_IP:
        return client_ip
    date = datetime.fromtimestamp(time.time(), timezone.utc).strftime("%Y-%m-%d")
    daily_salt = hmac.new(
        settings.JWT_SECRET.encode("utf-8"),
        ("geo-rl-salt-v1:" + date).encode("utf-8"),
        hashlib.sha256,
    ).digest()
    return (
        hmac.new(daily_salt, client_ip.encode("utf-8"), hashlib.sha256)
        .digest()[:16]
        .hex()
    )


async def rate_limit(request: Request) -> None:
    global _rate_limit_last_cleanup_bucket

    if not settings.RATE_LIMIT_ENABLED:
        return

    # Exempt well-known high-frequency endpoints that should never be throttled.
    request_path: str = request.url.path
    if request_path in _RATE_LIMIT_EXEMPT_PATHS:
        return

    client_host = _rate_limit_identity(resolve_client_ip(request))
    redis_client = getattr(getattr(request, "app", None), "state", None)
    redis_client = getattr(redis_client, "redis", None)
    if settings.REDIS_ENABLED and redis_client is not None:
        window_seconds = max(1, int(settings.RATE_LIMIT_WINDOW_SECONDS))
        limit = max(1, int(settings.RATE_LIMIT_REQUESTS_PER_WINDOW))
        bucket = int(time.time() // window_seconds)
        key = f"rl:{client_host}:{bucket}"

        current = await redis_client.incr(key)
        if current == 1:
            # Ensure key expires after the window.
            await redis_client.expire(key, window_seconds + 1)

        if current > limit:
            raise TooManyRequestsException(
                details={
                    "window_seconds": window_seconds,
                    "limit": limit,
                }
            )
        return

    window_seconds = max(1, int(settings.RATE_LIMIT_WINDOW_SECONDS))
    limit = max(1, int(settings.RATE_LIMIT_REQUESTS_PER_WINDOW))
    bucket = int(time.monotonic() // window_seconds)
    key = (bucket, client_host)

    async with _rate_limit_lock:
        if _rate_limit_last_cleanup_bucket != bucket:
            stale_keys = [
                stored_key
                for stored_key in _rate_limit_counters
                if stored_key[0] < bucket - 1
            ]
            for stale_key in stale_keys:
                _rate_limit_counters.pop(stale_key, None)
            _rate_limit_last_cleanup_bucket = bucket

        current = _rate_limit_counters.pop(key, 0) + 1
        _rate_limit_counters[key] = current

        max_entries = max(1, int(_RATE_LIMIT_MAX_ENTRIES))
        while len(_rate_limit_counters) > max_entries:
            oldest_key = next(iter(_rate_limit_counters))
            _rate_limit_counters.pop(oldest_key, None)

    if current > limit:
        raise TooManyRequestsException(
            details={
                "window_seconds": window_seconds,
                "limit": limit,
            }
        )


async def get_redis_client(request: Request):
    state = getattr(getattr(request, "app", None), "state", None)
    return getattr(state, "redis", None)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async for session in get_db_session():
        yield session


def get_payment_session_factory():
    """Where `POST /payments` opens its sessions: one per attempt of `PaymentService.pay` (019 stage 3).

    The payment is its own transaction - not the request's `get_db` session - because its owner retries
    it on a fresh snapshot. Read at call time, so an override of `app.db.session.AsyncSessionLocal`
    reaches it; tests override this dependency directly.
    """

    from app.db import session as db_session

    return db_session.AsyncSessionLocal


async def _active_participant_from_token(
    db: AsyncSession, token: str
) -> Participant | None:
    """The one chain "bearer token -> participant -> active" (024 `T2414.2`; it was copied three times).

    None when the token does not decode or names no subject - each caller decides what that means: the
    participant and participant-or-admin dependencies refuse, the simulator actor falls through to its cookie.
    A subject with no participant is 401, a participant who is not active is 403.
    """
    payload = await decode_token(token)
    pid: str | None = payload.get("sub") if payload else None
    if not pid:
        return None
    result = await db.execute(select(Participant).where(Participant.pid == pid))
    participant = result.scalar_one_or_none()
    if not participant:
        raise UnauthorizedException("Participant not found")
    if participant.status != "active":
        raise ForbiddenException("Participant account is not active")
    return participant


async def get_current_participant(
    db: AsyncSession = Depends(get_db), token: str = Depends(reusable_oauth2)
) -> Participant:
    participant = await _active_participant_from_token(db, token)
    if participant is None:
        raise UnauthorizedException("Could not validate credentials")
    return participant


async def require_participant_or_admin(
    db: AsyncSession = Depends(get_db),
    token: str | None = Depends(optional_oauth2),
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
) -> Participant | None:
    # Admin token allows calling protected endpoints without participant auth.
    if x_admin_token is not None:
        if not _admin_token_matches(x_admin_token):
            raise ForbiddenException("Admin token required")
        return None

    participant = await _active_participant_from_token(db, token) if token else None
    if participant is None:
        raise UnauthorizedException("Could not validate credentials")
    return participant


async def require_admin(
    request: Request,
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
) -> None:
    # Strict token path (preferred)
    if x_admin_token is not None:
        if not _admin_token_matches(x_admin_token):
            raise ForbiddenException("Admin token required")
        return

    # Dev-only convenience: allow missing token for trusted client IPs.
    if settings.ENV == "dev" and settings.ADMIN_DEV_MODE:
        client_host = (request.client.host if request.client else None) or ""
        allow_raw = settings.ADMIN_DEV_ALLOWLIST
        allow = {h.strip() for h in allow_raw.split(",") if h.strip()}
        if client_host and client_host in allow:
            return

    raise ForbiddenException("Admin token required")


# ---------------------------------------------------------------------------
# SimulatorActor — unified identity for simulator endpoints
# ---------------------------------------------------------------------------

_SIMULATOR_OWNER_HEADER_RE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")


@dataclass
class SimulatorActor:
    kind: Literal["admin", "participant", "anon"]
    owner_id: str  # "admin", "pid:<sub>", "anon:<sid>", "cli:<label>"
    is_admin: bool
    participant_pid: Optional[str] = None


def _check_csrf_origin(request: Request, actor: "SimulatorActor") -> None:
    """CSRF Origin check for cookie-auth (anon) actors on state-changing requests.

    Spec §11: For cookie-auth actors, POST/PUT/PATCH/DELETE requests must include
    an Origin header that is in SIMULATOR_CSRF_ORIGIN_ALLOWLIST.
    Empty allowlist = allow all (dev mode).

    Errors use GeoException (ForbiddenException) with code E006.
    """
    if actor.kind != "anon":
        return  # CSRF only applies to cookie-auth
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return  # Safe methods are exempt

    origin = request.headers.get("origin")
    if not origin:
        raise ForbiddenException(
            "Missing Origin header for cookie-auth request",
            details={"reason": "csrf_origin"},
        )

    allowlist_raw = (settings.SIMULATOR_CSRF_ORIGIN_ALLOWLIST or "").strip()
    if not allowlist_raw:
        return  # Empty allowlist = allow all (dev mode)

    allowed = {o.strip() for o in allowlist_raw.split(",") if o.strip()}
    canonical_origin = canonicalize_http_origin(origin)
    if canonical_origin is None or canonical_origin not in allowed:
        raise ForbiddenException(
            f"Origin {origin!r} not in CSRF allowlist",
            details={"reason": "csrf_origin", "origin": origin},
        )


async def require_simulator_actor(
    request: Request,
    db: AsyncSession = Depends(get_db),
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
    x_simulator_owner: str | None = Header(default=None, alias="X-Simulator-Owner"),
    token: str | None = Depends(optional_oauth2),
) -> SimulatorActor:
    """Resolve actor identity for simulator endpoints.

    Priority:
    1. X-Admin-Token → admin (check X-Simulator-Owner for override)
    2. Authorization: Bearer JWT → participant
    3. Cookie geo_sim_sid → anon
    4. → 401

    After resolving the actor, applies CSRF Origin check for cookie-auth (anon)
    actors on state-changing (non-safe) requests per spec §11.
    """
    from app.core.simulator.session import COOKIE_NAME, validate_session

    _actor: Optional[SimulatorActor] = None

    # 1. Admin token
    if x_admin_token is not None:
        if not _admin_token_matches(x_admin_token):
            raise ForbiddenException("Admin token required")
        if x_simulator_owner is not None:
            # FIX-7: trim whitespace before validation (§9)
            owner_override = x_simulator_owner.strip()
            if not owner_override or not _SIMULATOR_OWNER_HEADER_RE.match(
                owner_override
            ):
                raise GeoException(
                    "Invalid X-Simulator-Owner header",
                    code=ErrorCode.E009,
                    details={
                        "header": "X-Simulator-Owner",
                        "value": x_simulator_owner,
                    },
                    status_code=422,
                )
            _actor = SimulatorActor(
                kind="admin",
                owner_id=f"cli:{owner_override}",
                is_admin=True,
            )
        else:
            _actor = SimulatorActor(kind="admin", owner_id="admin", is_admin=True)

    # 2. Bearer JWT → participant
    if _actor is None and token:
        participant = await _active_participant_from_token(db, token)
        if participant is not None:
            _actor = SimulatorActor(
                kind="participant",
                owner_id=f"pid:{participant.pid}",
                is_admin=False,
                participant_pid=participant.pid,
            )

    # 3. Cookie geo_sim_sid → anon
    if _actor is None:
        cookie_value = request.cookies.get(COOKIE_NAME)
        if cookie_value:
            session_info = validate_session(
                cookie_value,
                settings.SIMULATOR_SESSION_SECRET,
                settings.SIMULATOR_SESSION_TTL_SEC,
                settings.SIMULATOR_SESSION_CLOCK_SKEW_SEC,
            )
            if session_info:
                _actor = SimulatorActor(
                    kind="anon",
                    owner_id=session_info.owner_id,
                    is_admin=False,
                )

    # 4. No valid credentials
    if _actor is None:
        raise UnauthorizedException("No valid credentials")

    # 5. CSRF Origin check for cookie-auth actors on state-changing requests (spec §11).
    _check_csrf_origin(request, _actor)

    return _actor
