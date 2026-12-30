"""Read the isolation marker in the caller's transaction on the shared schema."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def has_real_runs(session: AsyncSession) -> bool:
    # Migration 037 restricts mode to real. Only this persisted marker
    # matters to hub clearing, independently of the runtime recording it.
    return await session.scalar(
        text("SELECT EXISTS (SELECT 1 FROM simulator_runs WHERE mode = 'real')")
    )
