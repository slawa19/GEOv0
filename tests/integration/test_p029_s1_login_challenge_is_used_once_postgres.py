"""029 S1, F-029-1 (BACKLOG № 237): a login challenge is used once, also by two logins presenting it together.

REAL SCHEDULE on PostgreSQL, no injection and no stand-in session: two `AuthService.login` calls on two real sessions
of a mode-B clone, each held right after its participant read - past the `used = false` read, before the write.
"""

import asyncio
import base64
import uuid

from nacl.signing import SigningKey
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.auth.canonical import canonical_json
from app.core.auth.crypto import generate_keypair
from app.core.auth.service import AuthService
from app.db.models.participant import Participant
from app.utils.exceptions import GeoException


async def _signed_challenge(sessionmaker) -> tuple[str, str, str]:
    public_key, private_key = generate_keypair()
    pid = "p029" + uuid.uuid4().hex[:12]
    async with sessionmaker() as session:
        session.add(Participant(pid=pid, display_name="P", public_key=public_key, type="person", status="active"))
        await session.commit()
        challenge = (await AuthService(session).create_challenge(pid)).challenge
    message = canonical_json({"domain": "geo-auth-v1", "hub_id": settings.HUB_ID, "challenge": challenge})
    signature = SigningKey(base64.b64decode(private_key)).sign(message).signature
    return pid, challenge, base64.b64encode(signature).decode("utf-8")


async def _login(sessionmaker, pid: str, challenge: str, signature: str) -> dict | None:
    async with sessionmaker() as session:
        try:
            return await AuthService(session).login(pid, challenge, signature, auth_version=2)
        except GeoException as exc:
            assert (exc.status_code, exc.code) == (401, "E005")
            return None


async def test_two_simultaneous_logins_with_one_challenge_yield_one_session(committed_database, monkeypatch) -> None:
    sessionmaker = committed_database.sessionmaker
    pid, challenge, signature = await _signed_challenge(sessionmaker)
    held, both_past_the_read, execute = [], asyncio.Event(), AsyncSession.execute

    async def held_after_the_participant_read(self, statement, *args, **kwargs):
        result = await execute(self, statement, *args, **kwargs)
        entities = [d.get("entity") for d in getattr(statement, "column_descriptions", [])]
        if getattr(statement, "is_select", False) and entities == [Participant]:
            held.append(self)
            if len(held) >= 2:
                both_past_the_read.set()
            await asyncio.wait_for(both_past_the_read.wait(), timeout=20)
        return result

    monkeypatch.setattr(AsyncSession, "execute", held_after_the_participant_read)
    results = await asyncio.wait_for(
        asyncio.gather(*(_login(sessionmaker, pid, challenge, signature) for _ in range(2))), timeout=60
    )
    assert len(held) == 2 and held[0] is not held[1], held  # control: both were past the read before either wrote
    assert sum(r is not None for r in results) == 1, results
    assert await _login(sessionmaker, pid, challenge, signature) is None  # and the used challenge stays refused
