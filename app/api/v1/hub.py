from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import deps
from app.config import settings
from app.db.models.equivalent import Equivalent
from app.schemas.hub import HubInfo

router = APIRouter()


@router.get("/hub-info")
async def hub_info(
    request: Request, response: Response, db: AsyncSession = Depends(deps.get_db)
) -> HubInfo:
    codes = await db.scalars(
        select(Equivalent.code)
        .where(Equivalent.is_active.is_(True))
        .order_by(Equivalent.code)
    )
    response.headers["Cache-Control"] = "no-store"
    return HubInfo(
        api_version="1",
        hub_id=settings.HUB_ID,
        display_name=settings.HUB_DISPLAY_NAME,
        active_equivalents=list(codes),
        auth_v2_required=not settings.AUTH_ALLOW_LEGACY_RAW_CHALLENGE,
        ledger_epoch=settings.HUB_LEDGER_EPOCH,
        hub_descriptor=request.app.state.hub_descriptor,
    )
