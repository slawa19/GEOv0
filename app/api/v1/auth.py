import logging

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import deps
from app.api.audit import add_audit_entry
from app.core.auth.service import AuthService
from app.schemas.auth import (
    ChallengeRequest,
    ChallengeResponse,
    LoginRequest,
    RefreshRequest,
    TokenPair,
)
from app.schemas.common import ErrorEnvelope
from app.utils.exceptions import GeoException
from app.utils.request_id import request_id_var

router = APIRouter()

logger = logging.getLogger(__name__)


@router.post(
    "/challenge",
    response_model=ChallengeResponse,
    # 054-E-1: declared here as in api/openapi.yaml.
    responses={
        404: {
            "model": ErrorEnvelope,
            "description": "No participant has this pid (E009)",
        }
    },
)
async def create_challenge(
    request: ChallengeRequest,
    db: AsyncSession = Depends(deps.get_db),
):
    service = AuthService(db)
    result = await service.create_challenge(request.pid)
    logger.info("auth.challenge created for pid=%s", request.pid)
    return result


_TOKEN_ERRORS = {
    400: {"model": ErrorEnvelope, "description": "Invalid request"},
    401: {"model": ErrorEnvelope, "description": "Authentication failed"},
    403: {"model": ErrorEnvelope, "description": "Inactive participant"},
}


@router.post("/login", response_model=TokenPair, responses=_TOKEN_ERRORS)
async def login(
    request: LoginRequest,
    http_request: Request,
    db: AsyncSession = Depends(deps.get_db),
):
    service = AuthService(db)
    try:
        tokens = await service.login(
            pid=request.pid,
            challenge=request.challenge,
            signature=request.signature,
            auth_version=request.auth_version,
        )
    except GeoException:
        logger.warning(
            "auth.login failed pid=%s request_id=%s",
            request.pid,
            request_id_var.get(),
        )
        raise
    except Exception:
        logger.exception(
            "auth.login crashed pid=%s request_id=%s",
            request.pid,
            request_id_var.get(),
        )
        raise

    logger.info(
        "auth.login success pid=%s request_id=%s",
        request.pid,
        request_id_var.get(),
    )

    # Best-effort login event; the one audit writer applies request metadata privacy.
    # Best-effort is the login's choice: the tokens are already issued.
    try:
        add_audit_entry(
            db,
            request=http_request,
            action="auth.login",
            actor_role=None,
            object_type="participant",
            object_id=request.pid,
        )
        await db.commit()
    except Exception:
        logger.warning(
            "auth.login audit_failed pid=%s request_id=%s",
            request.pid,
            request_id_var.get(),
            exc_info=True,
        )
        await db.rollback()

    return tokens


@router.post("/refresh", response_model=TokenPair, responses=_TOKEN_ERRORS)
async def refresh(
    request: RefreshRequest,
    http_request: Request,
    db: AsyncSession = Depends(deps.get_db),
):
    service = AuthService(db)
    try:
        tokens = await service.refresh_tokens(request.refresh_token)
    except GeoException:
        logger.warning("auth.refresh failed request_id=%s", request_id_var.get())
        raise
    except Exception:
        logger.exception("auth.refresh crashed request_id=%s", request_id_var.get())
        raise

    logger.info("auth.refresh success request_id=%s", request_id_var.get())
    return tokens
