from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.debt import Debt
from app.db.models.equivalent import Equivalent
from app.db.models.integrity_checkpoint import IntegrityCheckpoint
from app.db.models.trustline import TrustLine
from app.schemas.integrity import ZERO_SUM_WITHDRAWN

logger = logging.getLogger(__name__)

# 029 `F-029-2`: how long a checkpoint row is kept. Readers take the latest row of an equivalent; older rows are
# history for a person. The rows written by the current run are never deleted, whatever the term.
INTEGRITY_CHECKPOINT_TTL = timedelta(days=7)


async def compute_integrity_checkpoint_for_equivalent(
    session: AsyncSession,
    *,
    equivalent_id,
    verdict: dict[str, Any] | None = None,
) -> IntegrityCheckpoint:
    debts = (
        await session.execute(
            select(Debt.debtor_id, Debt.creditor_id, Debt.amount)
            .where(Debt.equivalent_id == equivalent_id)
            .order_by(Debt.debtor_id.asc(), Debt.creditor_id.asc())
        )
    ).all()

    trustlines = (
        await session.execute(
            select(
                TrustLine.from_participant_id,
                TrustLine.to_participant_id,
                TrustLine.limit,
                TrustLine.status,
            ).where(TrustLine.equivalent_id == equivalent_id)
            # `id` is a tie-breaker, not decoration: since migration 019 a closed
            # incarnation may share (from, to) with the live one, and ordering by the pair
            # alone leaves their relative position -- and therefore the checksum -- up to
            # the planner.  A non-deterministic integrity checksum is worse than no
            # checksum: it turns a stable state into a false alarm.
            .order_by(
                TrustLine.from_participant_id.asc(),
                TrustLine.to_participant_id.asc(),
                TrustLine.id.asc(),
            )
        )
    ).all()

    sha = hashlib.sha256()
    debt_negative = 0
    for debtor_id, creditor_id, amount in debts:
        if amount is not None and amount < 0:
            debt_negative += 1
        sha.update(f"debt|{debtor_id}|{creditor_id}|{amount}\n".encode("utf-8"))

    for from_id, to_id, limit, status in trustlines:
        sha.update(f"trustline|{from_id}|{to_id}|{limit}|{status}\n".encode("utf-8"))

    invariants_status = {
        "computed_at": datetime.now(timezone.utc).isoformat(),
        "debts_count": len(debts),
        "trustlines_count": len(trustlines),
        "debts_non_negative": debt_negative == 0,
        "debts_negative_count": debt_negative,
    }

    # Not given (the periodic job): evaluated here. Given (`POST /integrity/verify`): the caller's, not run again.
    if verdict is None:
        verdict = await evaluate_invariants(session, equivalent_id=equivalent_id)
    invariants_status.update(verdict)

    return IntegrityCheckpoint(
        equivalent_id=equivalent_id,
        checksum=sha.hexdigest(),
        invariants_status=invariants_status,
    )


async def evaluate_invariants(
    session: AsyncSession, *, equivalent_id
) -> dict[str, Any]:
    """The one evaluation of an equivalent's invariants: every check runs once, and its severity is decided here.

    The verdict - `status`, `checks`, `alerts` (names of the failed checks, in the order they ran), `passed`,
    `unverified` - is stored in a checkpoint as it is; the admin API (`app/api/v1/integrity.py`) shapes its answers from it.
    """

    # FIX-010: protocol-aligned invariant checks.
    # Expected invariant violations are recorded for operators. An unavailable
    # checker is not a successful verification and must fail the owning UoW.
    from app.core.invariants import GROWTH_NOT_VERIFIED_BY_SNAPSHOT, InvariantChecker
    from app.utils.exceptions import IntegrityViolationException

    checker = InvariantChecker(session)
    checks: dict[str, dict] = {}
    alerts: list[str] = []

    overall_status = "healthy"

    # zero-sum: WITHDRAWN by T1402 of programme 014, not evaluated.
    #
    # `check_zero_sum` (removed 2026-09-28, 024 `T2411`) summed the same `Debt` rows twice -
    # grouped by creditor and grouped by debtor - and returned the difference, so it telescoped
    # to zero for any row set. It could not fail on data corruption, and the `passed: True`
    # written here was a claim about integrity that the call could not support. It is not
    # evaluated, and does not contribute to
    # `overall_status`, to `alerts` or to `passed`: an unverified check must not be able to make
    # the summary healthier, and must not be able to make it worse either.
    #
    # No real zero-sum check has replaced it (programme 015 closed without one: the book's integrity is
    # established by the reconciliation of `app/core/ledger/reconciliation.py`, not by this summary).
    # The key stays, and says what it is.
    checks["zero_sum"] = dict(ZERO_SUM_WITHDRAWN)
    unverified = ["zero_sum"]

    # trust limits (critical only for a structural violation). 026 `T2601`: a debt above a lowered
    # limit is an allowed state, listed and not alerted; growth is not verified by a snapshot.
    growth = dict(GROWTH_NOT_VERIFIED_BY_SNAPSHOT)
    try:
        allowed = await checker.check_trust_limits(equivalent_id=equivalent_id)
        checks["trust_limits"] = {
            "passed": True,
            "violations": 0,
            "over_limit_allowed": allowed,
            "growth": growth,
        }
    except IntegrityViolationException as exc:
        violations = (exc.details or {}).get("violations") or []
        checks["trust_limits"] = {
            "passed": False,
            "violations": len(violations),
            "details": exc.details,
            "over_limit_allowed": getattr(exc, "over_limit_allowed", []),
            "growth": growth,
        }
        overall_status = "critical"
        alerts.append("trust_limits")

    # debt symmetry (warning)
    try:
        await checker.check_debt_symmetry(equivalent_id=equivalent_id)
        checks["debt_symmetry"] = {"passed": True, "violations": 0}
    except IntegrityViolationException as exc:
        violations = (exc.details or {}).get("violations") or []
        checks["debt_symmetry"] = {
            "passed": False,
            "violations": len(violations),
            "details": exc.details,
        }
        if overall_status == "healthy":
            overall_status = "warning"
        alerts.append("debt_symmetry")

    return {
        "status": overall_status,
        "checks": checks,
        "alerts": alerts,
        # Scoped to the checks that were actually evaluated. `unverified` is what keeps that scoping
        # visible to a reader instead of implied by absence.
        "passed": overall_status == "healthy",
        "unverified": unverified,
    }


async def compute_and_store_integrity_checkpoints(session: AsyncSession) -> int:
    equivalents = (await session.execute(select(Equivalent.id))).scalars().all()
    if not equivalents:
        return 0

    try:
        written = []
        for eq_id in equivalents:
            cp = await compute_integrity_checkpoint_for_equivalent(
                session, equivalent_id=eq_id
            )
            session.add(cp)
            written.append(cp)
        await session.flush()
        try:  # a failed cleanup must not undo the checkpoints just written (AGENTS.md section 12): own savepoint
            async with session.begin_nested():
                await session.execute(
                    delete(IntegrityCheckpoint).where(
                        IntegrityCheckpoint.created_at
                        < datetime.now(timezone.utc) - INTEGRITY_CHECKPOINT_TTL,
                        IntegrityCheckpoint.id.notin_([cp.id for cp in written]),
                    )
                )
        except SQLAlchemyError:
            logger.error("integrity.checkpoint_cleanup_failed", exc_info=True)
        await session.commit()
        return len(written)
    except BaseException:
        await session.rollback()
        raise
