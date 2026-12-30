import base64
import re
import secrets
from datetime import datetime, timedelta, timezone
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func, select, update

from app.db.models.auth_challenge import AuthChallenge
from app.db.models.participant import Participant
from app.core.auth.canonical import login_message_v2
from app.core.auth.crypto import verify_signature
from app.utils.security import (
    claim_jti,
    decode_token,
    create_access_token,
    create_refresh_token,
    refresh_store_id,
)
from app.utils.error_codes import ErrorCode
from app.utils.exceptions import (
    BadRequestException,
    CryptoException,
    ForbiddenException,
    GeoException,
    NotFoundException,
    UnauthorizedException,
)
from app.config import settings


def _invalid_login() -> GeoException:
    return GeoException("Invalid login", code=ErrorCode.E005, status_code=401)


def _require_active(participant: Participant) -> None:
    if participant.status != "active":
        raise ForbiddenException("Participant account is not active")


class AuthService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def create_challenge(self, pid: str) -> AuthChallenge:
        # Check if participant exists
        stmt = select(Participant).where(Participant.pid == pid)
        result = await self.db.execute(stmt)
        participant = result.scalar_one_or_none()

        if not participant:
            raise NotFoundException(f"Participant {pid} not found")

        # Generate random challenge (32 bytes, base64url without padding)
        challenge_bytes = secrets.token_bytes(32)
        challenge_str = (
            base64.urlsafe_b64encode(challenge_bytes).decode("ascii").rstrip("=")
        )

        expires_at = datetime.now(timezone.utc) + timedelta(
            seconds=settings.AUTH_CHALLENGE_EXPIRE_SECONDS
        )

        auth_challenge = AuthChallenge(
            pid=pid, challenge=challenge_str, expires_at=expires_at, used=False
        )
        self.db.add(auth_challenge)
        # 2026-08-22 / p009_t905 (`F-009-6`): read the server-generated values back INSIDE
        # the transaction, so a readback failure undoes the mutation instead of reporting
        # a mutation that already happened as failed. See `RT-009-5`.
        await self.db.flush()
        await self.db.refresh(auth_challenge)
        await self.db.commit()
        return auth_challenge

    async def login(
        self,
        pid: str,
        challenge: str,
        signature: str,
        device_info: dict | None = None,
        *,
        auth_version: int = 1,
    ) -> dict:
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", challenge):
            raise BadRequestException("Invalid challenge format")
        if auth_version == 2:
            message = login_message_v2(hub_id=settings.HUB_ID, challenge=challenge)
        elif auth_version == 1 and settings.AUTH_ALLOW_LEGACY_RAW_CHALLENGE:
            message = challenge.encode("utf-8")
        else:
            raise BadRequestException("Unsupported authentication version")

        # 1. Find valid challenge
        stmt = select(AuthChallenge).where(
            AuthChallenge.pid == pid,
            AuthChallenge.challenge == challenge,
            AuthChallenge.used.is_(False),
            AuthChallenge.expires_at > func.statement_timestamp(),
        )
        result = await self.db.execute(stmt)
        auth_challenge = result.scalar_one_or_none()

        if not auth_challenge:
            raise _invalid_login()

        # 2. Get participant public key
        stmt_p = select(Participant).where(Participant.pid == pid)
        result_p = await self.db.execute(stmt_p)
        participant = result_p.scalar_one_or_none()

        if not participant:
            raise _invalid_login()

        # 3. Verify signature
        try:
            verify_signature(participant.public_key, message, signature)
        except CryptoException as error:
            raise _invalid_login() from error
        _require_active(participant)

        # 4. Use the challenge - only if nobody has since step 1 (029 `F-029-1`): two logins presenting one
        # challenge and signature at once both pass the read above; exactly one of them wins this UPDATE.
        claimed = await self.db.execute(
            update(AuthChallenge)
            .where(
                AuthChallenge.id == auth_challenge.id,
                AuthChallenge.used.is_(False),
                AuthChallenge.expires_at > func.statement_timestamp(),
            )
            .execution_options(synchronize_session=False)
            .values(used=True)
            .returning(AuthChallenge.id)
        )
        if claimed.scalar_one_or_none() is None:
            raise _invalid_login()
        await self.db.commit()

        # 5. Issue tokens
        access_token = create_access_token(subject=pid)
        refresh_token = await create_refresh_token(subject=pid)

        expires_in = int(settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES) * 60

        return {
            "access_token": access_token,
            "refresh_token": refresh_token,
            "token_type": "Bearer",
            "expires_in": expires_in,
            "participant": {
                "pid": participant.pid,
                "display_name": participant.display_name,
                "status": participant.status,
            },
        }

    async def refresh_tokens(self, refresh_token: str) -> dict:
        payload = await decode_token(refresh_token, expected_type="refresh")
        if not payload:
            raise UnauthorizedException("Invalid refresh token")

        jti = payload.get("jti")
        if not isinstance(jti, str) or not jti:
            raise UnauthorizedException("Invalid refresh token")

        # 029 `F-029-31`: issued by another process, another Redis, the other kind of store or before 029 - the
        # store asked below cannot tell whether it was already used.
        if payload.get("rsm") != await refresh_store_id():
            raise UnauthorizedException("Invalid refresh token")

        pid = payload.get("sub")
        if not isinstance(pid, str) or not pid:
            raise UnauthorizedException("Invalid refresh token")

        stmt = select(Participant).where(Participant.pid == pid)
        result = await self.db.execute(stmt)
        participant = result.scalar_one_or_none()
        if not participant:
            raise UnauthorizedException("Invalid refresh token")

        _require_active(participant)

        # 028 `F-028-22`: the token is used once - a concurrent second use of it loses the claim.
        if not await claim_jti(jti, exp=payload.get("exp")):
            raise UnauthorizedException("Invalid refresh token")
        # 029 `T2991`: a claim can succeed for a second presenter only if the store lost the first claim since
        # the check above - and a store that lost its data has lost its id too. Ask again before issuing.
        if payload.get("rsm") != await refresh_store_id():
            raise UnauthorizedException("Invalid refresh token")

        access_token = create_access_token(subject=pid)
        new_refresh_token = await create_refresh_token(subject=pid)

        expires_in = int(settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES) * 60

        return {
            "access_token": access_token,
            "refresh_token": new_refresh_token,
            "token_type": "Bearer",
            "expires_in": expires_in,
            "participant": {
                "pid": participant.pid,
                "display_name": participant.display_name,
                "status": participant.status,
            },
        }
