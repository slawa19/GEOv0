"""Simulator identity and cookie-origin policy for the development API."""

import re
from dataclasses import dataclass
from typing import Literal, Optional

from fastapi import Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import deps
from app.config import canonicalize_http_origin, settings
from app.utils.error_codes import ErrorCode
from app.utils.exceptions import ForbiddenException, GeoException, UnauthorizedException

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
    db: AsyncSession = Depends(deps.get_db),
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
    x_simulator_owner: str | None = Header(default=None, alias="X-Simulator-Owner"),
    token: str | None = Depends(deps.optional_oauth2),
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
        if not deps._admin_token_matches(x_admin_token):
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
        participant = await deps._active_participant_from_token(db, token)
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
