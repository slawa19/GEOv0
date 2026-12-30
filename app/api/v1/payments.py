import uuid
from datetime import datetime
from typing import Optional, Literal

from fastapi import APIRouter, Depends, Query
from fastapi import Header
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import deps
from app.schemas.common import ErrorEnvelope
from app.core.payments.router import PaymentRouter
from app.core.payments.service import (
    PaymentService,
    public_payment_result,
    public_refusal_details,
)
from app.utils.distributed_lock import redis_distributed_lock
from app.schemas.payment import (
    CapacityResponse,
    MaxFlowResponse,
    PaymentCreateRequest,
    PaymentResult,
    PaymentsList,
)
from app.db.models.participant import Participant
from app.utils.exceptions import BadRequestException, ForbiddenException, GeoException
from app.utils.validation import parse_money_amount, require_money_step

router = APIRouter()


@router.get(
    "/capacity",
    response_model=CapacityResponse,
    # 054-E-6: declared here as in api/openapi.yaml.
    responses={
        504: {
            "model": ErrorEnvelope,
            "description": "Routing ran past ROUTING_PATH_FINDING_TIMEOUT_MS (E007)",
        }
    },
)
async def check_capacity(
    to: str,
    equivalent: str,
    amount: str,  # Decimal string
    session: AsyncSession = Depends(deps.get_db),
    current_participant: Participant = Depends(deps.get_current_participant),
):
    """
    Check capacity for a concrete payment amount from current user to recipient.
    """
    payment_router = PaymentRouter(session)
    await payment_router.build_graph(equivalent)

    # The capacity answer must be given for an amount the payment path would actually
    # accept: otherwise capacity says 'yes' to a value POST /payments then refuses.
    amount_decimal = parse_money_amount(amount, field="amount", require_positive=True)
    if (
        payment_router.precision is not None
    ):  # 028 `F-028-23`: and in the equivalent's step, as the payment
        require_money_step(
            amount_decimal, precision=payment_router.precision, equivalent=equivalent
        )

    return payment_router.check_capacity(current_participant.pid, to, amount_decimal)


@router.get(
    "/max-flow",
    response_model=MaxFlowResponse,
    responses={400: {"model": ErrorEnvelope}, 403: {"model": ErrorEnvelope}},
)
async def get_max_flow(
    equivalent: str,
    to: Optional[str] = None,
    from_: Optional[str] = Query(default=None, alias="from"),
    session: AsyncSession = Depends(deps.get_db),
    current_participant: Participant = Depends(deps.get_current_participant),
):
    """Estimate a transfer to or from the authenticated participant."""
    if from_ is None and to is None:
        raise BadRequestException("Specify from or to")

    caller = current_participant.pid
    payer = caller if from_ is None else from_
    payee = caller if to is None else to
    if caller not in (payer, payee):
        raise ForbiddenException("You must be a party to the transfer")
    if payer == payee:
        raise BadRequestException("Cannot pay to yourself")

    payment_router = PaymentRouter(session)
    await payment_router.build_graph(equivalent)
    return payment_router.calculate_max_flow(payer, payee)


@router.post("", response_model=PaymentResult)
async def create_payment(
    payment_in: dict,
    session: AsyncSession = Depends(deps.get_db),
    current_participant: Participant = Depends(deps.get_current_participant),
    redis_client=Depends(deps.get_redis_client),
    # Legacy header: declared by the canon as deprecated and accepted but ignored - `tx_id` is
    # mandatory and signed, and is the only idempotency identity. Kept so the operation still
    # accepts it; nothing below reads it.
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
    payment_sessions=Depends(deps.get_payment_session_factory),
):
    """
    Create and execute a payment.

    028 `F-028-42`: every refusal - the error envelope here, the stored `ABORTED` result - carries `details.reason`.
    """
    # 035 A9 (F-035-8, 2026-10-09): THE REQUEST SESSION IS GIVEN BACK BEFORE THE PAYMENT RUNS. It only authenticated
    # the caller (one SELECT), and the payment opens sessions of its own, one per attempt. Left open, it kept a
    # pool connection `idle in transaction` for the whole payment: two connections per payment, and with as many
    # simultaneous payments as the pool has connections every one held one and waited for a second - none
    # committed (measured: `scripts/measure_payment_pool_usage.py`).
    # The id is taken FIRST, and nothing below touches `current_participant` or `session` again. `close()`, not
    # `rollback()` (a rollback expires the loaded participant, and a later attribute read would do IO) and not
    # `commit()` (there is nothing of this request to commit). Whether the payer is still active is not decided
    # by that SELECT: the payment checks it under the participant lock
    # (`MoneyBoundary.refuse_suspended_participants`).
    payer_id: uuid.UUID = current_participant.id
    await session.close()
    try:
        return public_payment_result(
            await _create_payment(payment_in, payer_id, redis_client, payment_sessions)
        )
    except GeoException as exc:
        # A copy: the raised exception may be held elsewhere (a stored refusal is written from it unfiltered).
        raise GeoException(
            exc.message,
            code=exc.code,
            details=public_refusal_details(exc.details, exc.code),
            status_code=exc.status_code,
        ) from exc


async def _create_payment(
    payment_in: dict, payer_id: uuid.UUID, redis_client, payment_sessions
):
    try:
        payment_req = PaymentCreateRequest.model_validate(payment_in)
    except ValidationError as exc:
        raise BadRequestException(
            "Validation error",
            details={"validation": exc.errors()},
        )

    lock_key = f"dlock:payment:{payer_id}:{payment_req.equivalent}"
    async with redis_distributed_lock(
        redis_client,
        lock_key,
        ttl_seconds=15,
        wait_timeout_seconds=2.0,
    ):
        # 019 stage 3: the payment is ONE transaction on sessions of its own, one per attempt; the
        # request's session only authenticated the caller and is closed by now (035 A9).
        return await PaymentService.pay(
            payment_sessions,
            payer_id,
            payment_req,
        )


@router.get("/{tx_id}", response_model=PaymentResult)
async def get_payment(
    tx_id: str,
    session: AsyncSession = Depends(deps.get_db),
    current_participant: Participant = Depends(deps.get_current_participant),
):
    """
    Get payment details by Transaction ID.
    """
    service = PaymentService(session)
    return public_payment_result(
        await service.get_payment_for_participant(
            tx_id,
            requester_participant_id=current_participant.id,
            requester_pid=current_participant.pid,
        )
    )


@router.get("", response_model=PaymentsList)
async def list_payments(
    direction: Literal["sent", "received", "all"] = Query("all"),
    equivalent: Optional[str] = Query(None),
    status: Literal["COMMITTED", "ABORTED", "all"] = Query("all"),
    from_date: Optional[datetime] = Query(None),
    to_date: Optional[datetime] = Query(None),
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=200),
    session: AsyncSession = Depends(deps.get_db),
    current_participant: Participant = Depends(deps.get_current_participant),
):
    """
    List payments for current user.
    """
    service = PaymentService(session)
    items = await service.list_payments(
        requester_participant_id=current_participant.id,
        requester_pid=current_participant.pid,
        direction=direction,
        equivalent=equivalent,
        status=status,
        from_date=from_date,
        to_date=to_date,
        page=page,
        per_page=per_page,
    )
    return PaymentsList(items=[public_payment_result(item) for item in items])
